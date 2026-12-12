"""Proxmox VE backend: deploy a topology.yaml as LXC containers / VMs wired with one isolated bridge per cable.

Design (mirrors how the ISP Lab Kit isolates its lab, but generic and driven by topology.yaml):
  * Every link in `links:` becomes one Linux bridge `<prefix>b<N>` with exactly two guest ports, no host IP and no
    physical port: a virtual cable. Tagged VLANs and STP BPDUs cross it unchanged (host bridge STP is off).
  * Every node becomes an LXC container cloned from a prepared template (see `prepare`) and configured inside with
    the same commands the Containerlab exporter uses (bridges, VLANs, bonds, addresses, routes, NAT, ACLs).
    A node `kind` listed in `vm_templates` becomes a VM cloned from your template instead; VM guests are wired but
    NOT configured (pfSense/RouterOS/VyOS need their own config; the kit's scripts do that).
  * Safety: guests use VMIDs `vmid_base .. vmid_base+99` and are marked `topolab:<lab>` in their description. `down`
    refuses to touch a guest that lacks the marker. The bridges are created with `ip link` (not persisted into
    /etc/network/interfaces), so nothing about the host's own network configuration changes.
  * LACP: Linux bridges cannot forward LACP PDUs (kernel restriction), so `lacp` LAGs become static `balance-xor`
    bonds in the lab. The model still treats them as LACP; the difference is reported in the plan notes.

Everything is expressed as commands run through a Runner (local on the Proxmox host, over ssh, or a dry-run/fake), so the
whole backend is unit-testable without Proxmox. It has not been run on a real Proxmox host yet.
"""
from __future__ import annotations

import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from typing import Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .export import _linux_exec, _slug
from .net import Net
from .runtime import Lab, Runner, _target_ip, probe_cmd

MARKER = "topolab:"
VM_KINDS = {"pfsense", "opnsense", "routeros", "vyos"}


class PveSettings(BaseModel):
    """Infrastructure settings (kept out of topology.yaml: the design must stay portable)."""
    model_config = ConfigDict(extra="forbid")
    node: str = Field("pve", description="Proxmox node name (`hostname` of the host)")
    vmid_base: int = Field(9800, description="first guest id; the lab may use vmid_base .. vmid_base+99")
    prefix: str = Field("tl", description="guest name prefix and bridge prefix (keep short: bridge names are <=15 chars)")
    storage: str = "local-lvm"
    template_vmid: int = Field(9899, description="VMID of the prepared base container template (created by `prepare`)")
    ostemplate: str = "local:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst"
    mgmt_bridge: Optional[str] = Field(None, description="bridge with DHCP+internet, used only by `prepare` and optionally as eth0 of every CT")
    mgmt_in_lab: bool = Field(False, description="also attach mgmt_bridge as eth0 of every lab CT (handy for ssh; breaks isolation)")
    vm_templates: dict[str, int] = Field(default_factory=dict, description="node kind -> template VMID, e.g. {pfsense: 9000}")
    memory: int = 256
    cores: int = 1
    ssh: Optional[str] = Field(None, description="run commands on the Proxmox host over ssh, e.g. root@192.168.100.2")
    lxc_features: str = "nesting=1"
    unprivileged: bool = Field(True, description="template CT mode; set false if bonds/iptables fail inside unprivileged containers")

    @classmethod
    def load(cls, path) -> "PveSettings":
        return cls.model_validate(yaml.safe_load(open(path, encoding="utf-8")) or {})


class SshRunner(Runner):
    """Runs commands on the Proxmox host over ssh (key auth, no prompts). Local execution = plain Runner."""

    def __init__(self, target: str):
        self.target = target

    def run(self, cmd):
        p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", self.target, shlex.join(cmd)],
                           capture_output=True, text=True, timeout=300)
        return p.returncode, (p.stdout + p.stderr).strip()


@dataclass
class Guest:
    node: str
    vmid: int
    type: str                   # ct | vm
    name: str
    nics: list = field(default_factory=list)    # (net index, guest ifname, bridge, link id, port)


@dataclass
class Step:
    group: str                  # bridge | guest | start | config | note
    desc: str
    cmd: Optional[list] = None
    critical: bool = True


@dataclass
class Plan:
    lab: str
    steps: list = field(default_factory=list)
    guests: dict = field(default_factory=dict)      # node -> Guest
    bridges: dict = field(default_factory=dict)     # link id -> bridge name
    notes: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    config: dict = field(default_factory=dict)      # node -> in-guest commands (re-applied after a restart)


def _bridge_name(pve: PveSettings, idx: int) -> str:
    return f"{pve.prefix}b{idx}"


def linux_ifmap(net: Net) -> dict:
    out = {}
    for n in net.t.nodes:
        for idx, i in enumerate(i for i in n.interfaces if i.type == "physical"):
            out[(n.name, i.name)] = f"eth{idx + 1}"
    return out


def build_plan(net: Net, pve: PveSettings) -> Plan:
    lab = _slug(net.t.meta.name)
    plan = Plan(lab)
    n_nodes = len(net.t.nodes)
    if n_nodes > 100:
        plan.problems.append(f"{n_nodes} nodes do not fit the 100-guest VMID window starting at {pve.vmid_base}")
    if len(f"{pve.prefix}b{len(net.links)}") > 15:
        plan.problems.append("bridge names would exceed 15 characters; shorten `prefix`")
    ifmap = linux_ifmap(net)

    # --- bridges (virtual cables)
    for idx, li in enumerate(net.links, 1):
        if not li.resolved:
            continue
        br = _bridge_name(pve, idx)
        plan.bridges[li.id] = br
        plan.steps.append(Step("bridge", f"cable {li.id}: {li.a_node}:{li.a_if} <-> {li.b_node}:{li.b_if}",
                               ["sh", "-c", f"ip link show {br} >/dev/null 2>&1 || ip link add {br} type bridge stp_state 0; ip link set {br} up"]))

    # --- guests
    for gi, n in enumerate(net.t.nodes):
        vmid = pve.vmid_base + gi
        kind = n.kind or "linux"
        is_vm = kind in pve.vm_templates
        g = Guest(n.name, vmid, "vm" if is_vm else "ct", f"{pve.prefix}-{n.name}")
        phys = [i for i in n.interfaces if i.type == "physical"]
        mgmt = 1 if (pve.mgmt_in_lab and not is_vm) else 0
        for idx, i in enumerate(phys):
            lid = next((li for li in net.links if li.resolved and
                        ((li.a_node == n.name and li.a_if == i.name) or (li.b_node == n.name and li.b_if == i.name))), None)
            if lid is None:
                continue
            g.nics.append((idx + mgmt, f"eth{idx + 1}", plan.bridges[lid.id], lid.id, i.name))
        plan.guests[n.name] = g
        marker = f"{MARKER}{lab}"
        if is_vm:
            tpl = pve.vm_templates[kind]
            plan.steps.append(Step("guest", f"VM {vmid} {g.name}: clone template {tpl} ({kind})",
                                   ["qm", "clone", str(tpl), str(vmid), "--name", g.name, "--full", "0", "--description", marker]))
            for netn, _, br, _, _ in g.nics:
                plan.steps.append(Step("guest", f"VM {vmid}: net{netn} on {br}",
                                       ["qm", "set", str(vmid), f"--net{netn}", f"virtio,bridge={br},firewall=0"]))
            plan.steps.append(Step("start", f"start VM {vmid}", ["qm", "start", str(vmid)]))
            plan.notes.append(f"{n.name}: VM from template {tpl}; wired but not configured (apply its {kind} config yourself)")
        else:
            plan.steps.append(Step("guest", f"CT {vmid} {g.name}: clone base template {pve.template_vmid}",
                                   ["pct", "clone", str(pve.template_vmid), str(vmid), "--hostname", g.name,
                                    "--description", marker, "--full", "0", "--storage", pve.storage]))
            plan.steps.append(Step("guest", f"CT {vmid}: size and features",
                                   ["pct", "set", str(vmid), "--memory", str(pve.memory), "--cores", str(pve.cores),
                                    "--features", pve.lxc_features, "--onboot", "0", "--tags", f"topolab;{lab}"]))
            if mgmt:
                plan.steps.append(Step("guest", f"CT {vmid}: eth0 on mgmt bridge",
                                       ["pct", "set", str(vmid), "--net0", f"name=eth0,bridge={pve.mgmt_bridge},ip=dhcp"]))
            for netn, ifn, br, _, _ in g.nics:
                plan.steps.append(Step("guest", f"CT {vmid}: {ifn} on {br}",
                                       ["pct", "set", str(vmid), f"--net{netn}", f"name={ifn},bridge={br},firewall=0"]))
            if kind in VM_KINDS or kind == "pfsense":
                plan.notes.append(f"{n.name}: kind {kind} runs as a Linux container stand-in (no vendor OS). Map `vm_templates.{kind}` to use a real VM")
            plan.steps.append(Step("start", f"start CT {vmid}", ["pct", "start", str(vmid)]))
        for lag in (i for i in n.interfaces if i.type == "lag" and i.lag_mode == "lacp"):
            plan.notes.append(f"{n.name}:{lag.name}: LACP PDUs cannot cross a Linux bridge; the lab uses a static balance-xor bond instead")
        if any(r.monitor for r in n.routes):
            plan.notes.append(f"{n.name}: route `monitor:` (gateway tracking) is not emulated in the lab")
    for g in net.t.ha_groups:
        if any(i.vips for m in g.members if m in net.nodes for i in net.nodes[m].interfaces) or any(
                s.vips for m in g.members if m in net.nodes for i in net.nodes[m].interfaces for s in i.subinterfaces):
            plan.notes.append(f"ha_group {g.name}: VIPs are plain secondary addresses in the lab (no CARP/VRRP failover)")

    # --- in-guest configuration (containers only)
    for n in net.t.nodes:
        g = plan.guests[n.name]
        if g.type != "ct":
            continue
        plan.config[n.name] = []
        for c in _linux_exec(net, n, ifmap, lacp="balance-xor"):
            c = re.sub(r"\s+#.*$", "", c)
            plan.config[n.name].append(["pct", "exec", str(g.vmid), "--", "sh", "-c", c])
            plan.steps.append(Step("config", f"{n.name}: {c}", ["pct", "exec", str(g.vmid), "--", "sh", "-c", c],
                                   critical=not c.startswith("bridge vlan del")))
    return plan


def format_plan(plan: Plan) -> str:
    lines = [f"lab '{plan.lab}': {len(plan.guests)} guests, {len(plan.bridges)} bridges, {len(plan.steps)} steps"]
    for p in plan.problems:
        lines.append(f"PROBLEM: {p}")
    for n in plan.notes:
        lines.append(f"note: {n}")
    for i, s in enumerate(plan.steps, 1):
        lines.append(f"{i:4}. [{s.group:6}] {s.desc}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- execution
class DeployError(Exception):
    pass


def _exists(runner: Runner, g: Guest) -> tuple[bool, str]:
    rc, out = runner.run(["pct" if g.type == "ct" else "qm", "config", str(g.vmid)])
    return rc == 0, out


def preflight(runner: Runner, plan: Plan, pve: PveSettings, force_marker: Optional[str] = None) -> list[str]:
    """Refuse to overwrite guests we do not own. Returns problems."""
    problems = list(plan.problems)
    marker = f"{MARKER}{plan.lab}"
    rc, _ = runner.run(["pct", "config", str(pve.template_vmid)])
    if rc != 0:
        problems.append(f"base template CT {pve.template_vmid} not found: run `topolab proxmox prepare` first")
    for g in plan.guests.values():
        ex, out = _exists(runner, g)
        if ex and marker not in out:
            problems.append(f"VMID {g.vmid} already exists and is not part of lab '{plan.lab}': refusing to touch it")
    return problems


def up(runner: Runner, plan: Plan, pve: PveSettings, dry_run: bool = False, sleep=time.sleep) -> list[str]:
    """Execute the plan. Existing guests of this lab are recreated. Returns warnings."""
    warns: list[str] = []
    if not dry_run:
        probs = preflight(runner, plan, pve)
        if probs:
            raise DeployError("; ".join(probs))
        for g in plan.guests.values():            # rebuild: remove our own previous guests first
            if _exists(runner, g)[0]:
                _destroy_guest(runner, g)
    waited = False
    for s in plan.steps:
        if s.group == "config" and not waited:
            sleep(5)                               # let containers finish booting
            waited = True
        rc, out = runner.run(s.cmd)
        if rc != 0:
            msg = f"{s.desc}: {out[-300:]}"
            if s.critical:
                raise DeployError(msg)
            warns.append(msg)
    return warns


def _destroy_guest(runner: Runner, g: Guest):
    tool = "pct" if g.type == "ct" else "qm"
    runner.run([tool, "stop", str(g.vmid)])
    runner.run([tool, "destroy", str(g.vmid), "--purge"])


def down(runner: Runner, plan: Plan, pve: PveSettings) -> list[str]:
    """Destroy only guests that carry this lab's marker, then its bridges."""
    done, marker = [], f"{MARKER}{plan.lab}"
    for g in plan.guests.values():
        ex, out = _exists(runner, g)
        if not ex:
            continue
        if marker not in out:
            raise DeployError(f"VMID {g.vmid} does not carry the marker '{marker}': refusing to destroy it")
        _destroy_guest(runner, g)
        done.append(f"{g.type} {g.vmid} {g.name}")
    for br in plan.bridges.values():
        runner.run(["ip", "link", "del", br])
    return done


def prepare_steps(pve: PveSettings, packages=("iproute2", "iputils-ping", "netcat-openbsd", "iptables", "bridge-utils",
                                              "ifenslave", "tcpdump", "frr", "procps")) -> list[Step]:
    """Build the base template: debian CT with the tools the lab configuration needs, converted to a template."""
    if not pve.mgmt_bridge:
        raise DeployError("`prepare` needs `mgmt_bridge` (a bridge with DHCP and internet) in the settings file")
    t = str(pve.template_vmid)
    name = ostemplate_file = pve.ostemplate.split("/")[-1]
    return [
        Step("prepare", "refresh template list", ["pveam", "update"], critical=False),
        Step("prepare", f"download {ostemplate_file}", ["sh", "-c", f"pveam list local | grep -q {shlex.quote(ostemplate_file)} || pveam download local {shlex.quote(ostemplate_file)}"]),
        Step("prepare", f"create CT {t} {pve.prefix}-base",
             ["pct", "create", t, pve.ostemplate, "--hostname", f"{pve.prefix}-base", "--storage", pve.storage, "--unprivileged", "1" if pve.unprivileged else "0",
              "--features", pve.lxc_features, "--memory", "512", "--cores", "1", "--description", f"{MARKER}base",
              "--net0", f"name=eth0,bridge={pve.mgmt_bridge},ip=dhcp"]),
        Step("prepare", f"start CT {t}", ["pct", "start", t]),
        Step("prepare", "wait for network", ["pct", "exec", t, "--", "sh", "-c", "for i in $(seq 1 30); do getent hosts deb.debian.org >/dev/null && exit 0; sleep 2; done; exit 1"]),
        Step("prepare", "install packages", ["pct", "exec", t, "--", "sh", "-c",
                                              "DEBIAN_FRONTEND=noninteractive apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends " + " ".join(packages)]),
        Step("prepare", "remove mgmt NIC and stop", ["sh", "-c", f"pct stop {t}; pct set {t} --delete net0"]),
        Step("prepare", f"convert CT {t} to a template", ["pct", "template", t]),
    ]


# ---------------------------------------------------------------------------- failures and probes
class ProxmoxLab(Lab):
    """Break things from the host (stop guests, down their host-side veth/tap) and probe from inside containers."""

    def __init__(self, net: Net, plan: Plan):
        self.net, self.plan = net, plan
        self.by_if = {}
        for g in plan.guests.values():
            for netn, ifn, br, lid, port in g.nics:
                self.by_if[(g.node, port)] = (g, netn)

    def _hostdev(self, node, port) -> str:
        g, netn = self.by_if[(node, port)]
        return f"{'veth' if g.type == 'ct' else 'tap'}{g.vmid}i{netn}"

    def fail(self, runner, failure):
        kind, _, name = failure.partition(":")
        if kind == "node":
            g = self.plan.guests[name]
            tool = "pct" if g.type == "ct" else "qm"
            runner.run([tool, "stop", str(g.vmid)])
            # in-guest config is runtime state: a restarted container needs it applied again
            return [[tool, "start", str(g.vmid)]] + ([["sleep", "4"]] + self.plan.config.get(name, []) if g.type == "ct" else [])
        li = self.net.by_id[name]
        undo = []
        for node, port in ((li.a_node, li.a_if), (li.b_node, li.b_if)):
            dev = self._hostdev(node, port)
            runner.run(["ip", "link", "set", dev, "down"])
            undo.append(["ip", "link", "set", dev, "up"])
        return undo

    def probe(self, runner, src, dst, proto, port):
        g = self.plan.guests[src]
        if g.type != "ct":
            return None
        ip = _target_ip(self.net, dst)
        if ip is None:
            return False
        return runner.run(["pct", "exec", str(g.vmid), "--"] + probe_cmd(ip, proto, port))[0] == 0
