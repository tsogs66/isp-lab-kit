"""Create NEW containers (and widen trunks) in the lab built by the ISP Lab Kit, from the difference between two topologies.

    topolab proxmox provision OLD.yaml NEW.yaml --map examples/isp-lab.adopt.yaml [--apply]

Scope, on purpose small:
  * a new host/client/server node plugged into a mapped OVS switch -> `pct create` + `pct start` of `lab-<name>` (same options as
    scripts/04-create-cts.sh), with the bridge, VLAN tag, address and gateway taken from the topology
  * a VLAN newly allowed on a trunk of a mapped switch -> the VM NIC `trunks=` list (qm) or the OVS port `trunks` (ovs-vsctl) is widened
Everything else (pfSense/RouterOS/VyOS config, ACLs, routes, access points) is NOT touched: the plan lists it as a manual step.
Existing guests are never stopped, recreated or reconfigured beyond the trunk widening. Dry run unless apply=True.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .adopt import SAFE_PREFIX, AdoptMap
from .net import Net
from .runtime import DryRunner, Runner

HOST_ROLES = ("host", "client", "server")


@dataclass
class Action:
    desc: str
    cmd: Optional[list] = None
    dynamic: Optional[str] = None          # "vm-trunk" | "ovs-trunk": computed at apply time from the live config
    args: dict = field(default_factory=dict)
    critical: bool = True


@dataclass
class Provision:
    actions: list = field(default_factory=list)
    manual: list = field(default_factory=list)
    problems: list = field(default_factory=list)


def mac_for(vmid: int, idx: int) -> str:
    s = str(vmid)
    return f"02:1A:{s[:2]}:{s[2:4]}:00:{idx:02d}"


def _vid_of(net: Net, sw: str, port: str) -> Optional[int]:
    e = net.eff(sw, port)
    return e.vlan if e and e.mode == "access" else None


def build(old: Net, new: Net, am: AdoptMap, vmid_base: int = 9760, storage: str = "local-lvm",
          ct_template: str = "<CT_TEMPLATE>", taken: set = frozenset()) -> Provision:
    pv = Provision()
    used = set(taken) | {m.vmid for m in am.nodes.values() if m.vmid}
    vmid = vmid_base
    added = [n for n in new.t.nodes if n.name not in old.nodes]
    for n in added:
        link = next((li for li in new.links if li.resolved and n.name in (li.a_node, li.b_node)), None)
        if link is None:
            pv.problems.append(f"{n.name}: not cabled to anything")
            continue
        sw, port, far = (link.a_node, link.a_if, link.b_if) if link.b_node == n.name else (link.b_node, link.b_if, link.a_if)
        m = am.nodes.get(sw)
        if n.role not in HOST_ROLES:
            pv.manual.append(f"{n.name} ({n.role}) is not a container-type device: set it up by hand following the setup guide")
            continue
        if not m or m.kind != "bridge":
            pv.problems.append(f"{n.name}: it plugs into {sw}, which is not a mapped OVS bridge in the map")
            continue
        vid = _vid_of(new, sw, port)
        iface = next((i for i in n.interfaces if i.name == far), None)
        if iface is None or not iface.addresses:
            pv.problems.append(f"{n.name}: needs an address on {far} in the topology")
            continue
        while vmid in used:
            vmid += 1
        used.add(vmid)
        ip = iface.addresses[0]
        gw = n.gateway or ""
        net0 = f"name=eth0,bridge={m.bridge}" + (f",tag={vid}" if vid else "") + f",ip={ip}" + (f",gw={gw}" if gw else "") + \
               f",hwaddr={mac_for(vmid, 0)},firewall=0"
        pv.actions += [
            Action(f"create CT {vmid} lab-{n.name} on {m.bridge}" + (f" VLAN {vid}" if vid else ""),
                   ["pct", "create", str(vmid), ct_template, "--hostname", f"{SAFE_PREFIX}{n.name}", "--cores", "1", "--memory", "256",
                    "--swap", "256", "--rootfs", f"{storage}:2", "--unprivileged", "1", "--features", "nesting=1", "--onboot", "0",
                    "--tags", "isp-lab", "--searchdomain", "lab.local", *(["--nameserver", gw] if gw else []), "--net0", net0]),
            Action(f"start CT {vmid}", ["pct", "start", str(vmid)], critical=False),
        ]
        pv.manual.append(f"{n.name}: add `{n.name}` to your adopt map with vmid {vmid} (kind ct, nics eth0 -> net0 bridge {m.bridge}) so topolab can probe/fail it")
    # trunks widened on mapped switches
    for node in new.t.nodes:
        if node.name not in old.nodes or node.name not in am.nodes:
            continue
        m = am.nodes[node.name]
        if m.kind != "bridge":
            continue
        for i in node.interfaces:
            oi = old.iface(node.name, i.name)
            if not oi or i.mode != "trunk" or oi.mode != "trunk" or i.allowed == "all" or oi.allowed == "all":
                continue
            add = sorted(set(i.allowed) - set(oi.allowed))
            dev = m.ports.get(i.name)
            if not add:
                continue
            if not dev:
                pv.manual.append(f"{node.name}:{i.name}: allow VLAN {add} (port has no host device in the map)")
            elif dev.startswith("vm:"):
                _, vm, nn = dev.split(":")
                pv.actions.append(Action(f"VM {vm} net{nn}: add VLAN {add} to trunks", dynamic="vm-trunk", args={"vmid": int(vm), "net": int(nn), "add": add}))
            else:
                pv.actions.append(Action(f"OVS port {dev}: add VLAN {add} to trunks", dynamic="ovs-trunk", args={"dev": dev, "add": add}))
    # things we never do
    for a in (set(new.nodes) & set(old.nodes)):
        o, nw = old.nodes[a], new.nodes[a]
        if o.acl != nw.acl or o.routes != nw.routes:
            pv.manual.append(f"{a}: ACL/route changes are not pushed to real devices: follow the setup guide")
        if [i.model_dump() for i in o.interfaces if i.subinterfaces] != [i.model_dump() for i in nw.interfaces if i.subinterfaces]:
            pv.manual.append(f"{a}: new VLAN interfaces/VIPs must be created by hand (pfSense/RouterOS GUI or CLI)")
    return pv


def _fmt(cmd):
    return " ".join(cmd)


def apply(runner: Runner, pv: Provision, am: AdoptMap, do: bool) -> list[str]:
    """Run the actions. do=False prints only. Aborts on the first critical failure. Returns log lines."""
    log = []
    live = do and not isinstance(runner, DryRunner)
    for a in pv.actions:
        cmd = a.cmd
        if a.dynamic == "vm-trunk":
            rc, cfg = runner.run(["qm", "config", str(a.args["vmid"])]) if live else (0, "")
            line = (re.search(rf"^net{a.args['net']}:\s*(.*)$", cfg, re.M) or [None, ""])[1]
            m = re.search(r"trunks=([0-9;]+)", line)
            if live and not m:
                log.append(f"skip: {a.desc}: NIC has no trunks= (carries all VLANs already)")
                continue
            cur = sorted({int(x) for x in m.group(1).split(";")} | set(a.args["add"])) if m else a.args["add"]
            new = re.sub(r"trunks=[0-9;]+", "trunks=" + ";".join(map(str, cur)), line) if (m and live) else \
                f"<current net config, trunks=<existing>;{';'.join(map(str, a.args['add']))}>"
            cmd = ["qm", "set", str(a.args["vmid"]), f"--net{a.args['net']}", new]
        elif a.dynamic == "ovs-trunk":
            rc, out = runner.run(["ovs-vsctl", "get", "port", a.args["dev"], "trunks"]) if live else (0, "[]")
            cur = {int(x) for x in re.findall(r"\d+", out)}
            if live and not cur:
                log.append(f"skip: {a.desc}: port has no trunks restriction")
                continue
            allv = sorted(cur | set(a.args["add"]))
            cmd = ["ovs-vsctl", "set", "port", a.args["dev"], "trunks=" + (",".join(map(str, allv)) if live else f"<existing>,{','.join(map(str, a.args['add']))}")]
        log.append(f"{'RUN ' if do else 'PLAN'} {a.desc}: {_fmt(cmd)}")
        if do:
            if cmd[:2] == ["pct", "create"]:                       # never overwrite an existing guest
                rc, _ = runner.run(["pct", "config", cmd[2]])
                if rc == 0 and live:
                    raise RuntimeError(f"guest {cmd[2]} already exists: not touching it")
            rc, out = runner.run(cmd)
            if rc != 0 and a.critical:
                raise RuntimeError(f"failed: {_fmt(cmd)}\n{out[-400:]}")
    return log
