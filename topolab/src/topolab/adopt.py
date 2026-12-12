"""Drive an ALREADY BUILT ISP Lab Kit (scripts/03-create-vms.sh, 04-create-cts.sh, 01-host-network.sh) from a topology.

`topolab proxmox adopt-check|adopt-status|adopt-run` never creates, clones or deletes anything. It maps topology nodes to the
guests the kit already made (VMIDs from lab.conf) and the host devices of its Open vSwitch bridges, then:
  check   confirms each guest exists, is named lab-*, and that each mapped NIC sits on the expected bridge
  status  shows what is running
  run     runs the topology's scenarios against the real lab (stop a guest / pull a cable / down an OVS port) and
          compares the prediction with a probe from inside a container

Safety: only guests whose name starts with `lab-` are ever stopped; anything else is refused.
"""
from __future__ import annotations

import re
from typing import Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .net import Net
from .runtime import DryRunner, Lab, Runner, _target_ip, probe_cmd

SAFE_PREFIX = "lab-"


class AdoptError(Exception):
    pass


class NicMap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    net: int = Field(description="NIC index of the guest (qm/pct `netN`)")
    bridge: Optional[str] = Field(None, description="bridge it must be attached to (verified by adopt-check)")


class NodeMap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field("vm", description="vm | ct | bridge (an Open vSwitch bridge on the host: a switch)")
    vmid: Optional[int] = None
    nics: dict[str, NicMap] = Field(default_factory=dict, description="topology interface -> guest NIC")
    ports: dict[str, str] = Field(default_factory=dict, description="bridge nodes: topology interface -> host device (veth) or `vm:<vmid>:<net>` for a VM's NIC")
    bridge: Optional[str] = Field(None, description="bridge nodes: OVS bridge name")
    shared: bool = Field(False, description="guest also hosts other nodes: never stopped as a node failure")
    probe: bool = Field(True, description="containers only: may be used as the source of reachability probes")
    external: bool = Field(False, description="not part of the lab (e.g. the real internet): nothing to map")
    note: str = ""


class AdoptMap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nodes: dict[str, NodeMap]

    @classmethod
    def load(cls, path) -> "AdoptMap":
        return cls.model_validate(yaml.safe_load(open(path, encoding="utf-8")) or {})


def _tool(n: NodeMap) -> str:
    return "pct" if n.kind == "ct" else "qm"


def hostdev(n: NodeMap, nic: NicMap) -> str:
    return f"{'veth' if n.kind == 'ct' else 'tap'}{n.vmid}i{nic.net}"


def check_static(net: Net, am: AdoptMap) -> list[str]:
    """Problems that need no Proxmox: map vs topology."""
    out = []
    for name in am.nodes:
        if name not in net.nodes:
            out.append(f"map names node {name!r} that is not in the topology")
    for n in net.t.nodes:
        m = am.nodes.get(n.name)
        if m is None:
            out.append(f"node {n.name} is not in the map (add it, or `external: true`)")
            continue
        if m.external:
            continue
        if m.kind in ("vm", "ct") and m.vmid is None:
            out.append(f"{n.name}: kind {m.kind} needs vmid")
        if m.kind == "bridge" and not (m.bridge and m.ports):
            out.append(f"{n.name}: a bridge node needs `bridge` and `ports`")
        have = {i.name for i in n.interfaces}
        for ifn in list(m.nics) + list(m.ports):
            if ifn not in have:
                out.append(f"{n.name}: map mentions interface {ifn!r} that the topology does not have")
    return out


def check_live(runner: Runner, am: AdoptMap) -> list[str]:
    """Problems found by looking at the real host (read-only commands)."""
    out = []
    for name, m in am.nodes.items():
        if m.external or m.kind == "bridge":
            if m.kind == "bridge":
                rc, _ = runner.run(["ovs-vsctl", "br-exists", m.bridge])
                if rc != 0:
                    out.append(f"{name}: OVS bridge {m.bridge} does not exist (run scripts/01-host-network.sh up)")
                for ifn, dev in m.ports.items():
                    if dev.startswith("vm:"):
                        continue
                    if runner.run(["ip", "link", "show", dev])[0] != 0:
                        out.append(f"{name}: host device {dev} ({ifn}) not found")
            continue
        rc, cfg = runner.run([_tool(m), "config", str(m.vmid)])
        if rc != 0:
            out.append(f"{name}: {m.kind} {m.vmid} does not exist (run scripts/03-create-vms.sh / 04-create-cts.sh)")
            continue
        gname = (re.search(r"^(?:name|hostname):\s*(\S+)", cfg, re.M) or [None, ""])[1]
        if not gname.startswith(SAFE_PREFIX):
            out.append(f"{name}: guest {m.vmid} is called {gname!r}, not {SAFE_PREFIX}*: refusing to manage it")
            continue
        for ifn, nic in m.nics.items():
            line = re.search(rf"^net{nic.net}:\s*(.*)$", cfg, re.M)
            if not line:
                out.append(f"{name}: {ifn} -> net{nic.net} missing on {m.vmid}")
            elif nic.bridge and f"bridge={nic.bridge}" not in line.group(1):
                out.append(f"{name}: {ifn} -> net{nic.net} is not on bridge {nic.bridge} ({line.group(1)})")
    return out


def status(runner: Runner, am: AdoptMap) -> list[tuple]:
    rows = []
    for name, m in am.nodes.items():
        if m.kind in ("vm", "ct") and not m.external:
            rc, o = runner.run([_tool(m), "status", str(m.vmid)])
            rows.append((name, f"{m.kind} {m.vmid}", o.split()[-1] if rc == 0 and o else "missing"))
        elif m.kind == "bridge":
            rc, _ = runner.run(["ovs-vsctl", "br-exists", m.bridge])
            rows.append((name, f"ovs {m.bridge}", "present" if rc == 0 else "missing"))
    return rows


class AdoptLab(Lab):
    def __init__(self, net: Net, am: AdoptMap):
        self.net, self.am = net, am

    # --- what can be done
    def unsupported(self, failure: str) -> Optional[str]:
        kind, _, name = failure.partition(":")
        if kind == "node":
            m = self.am.nodes.get(name)
            if m is None or m.external:
                return f"{name} is outside the lab"
            if m.shared:
                return f"{name} shares a guest with other nodes; stopping it would break more than it models"
            return None
        li = self.net.by_id[name]
        if not self._ends(li):
            return f"{name}: none of its ends is mapped to a NIC/port"
        return None

    def _ends(self, li):
        res = []
        for node, ifn in ((li.a_node, li.a_if), (li.b_node, li.b_if)):
            m = self.am.nodes.get(node)
            if not m or m.external:
                continue
            if m.kind == "bridge" and ifn in m.ports:
                res.append(("dev", m.ports[ifn], None))
            elif ifn in m.nics:
                res.append(("nic", m, m.nics[ifn]))
        return res

    def fail(self, runner, failure):
        why = self.unsupported(failure)
        if why:
            raise AdoptError(why)
        kind, _, name = failure.partition(":")
        if kind == "node":
            m = self.am.nodes[name]
            if m.kind == "bridge":                        # a switch: down every port it has
                undo = []
                for d in m.ports.values():
                    if d.startswith("vm:"):
                        _, vmid, nn = d.split(":")
                        undo += self._pull(runner, NodeMap(kind="vm", vmid=int(vmid)), int(nn))
                    else:
                        runner.run(["ip", "link", "set", d, "down"])
                        undo.append(["ip", "link", "set", d, "up"])
                return undo
            tool = _tool(m)
            self._guard(runner, m)
            runner.run([tool, "stop", str(m.vmid)])
            return [[tool, "start", str(m.vmid)]]
        undo = []
        for what, a, b in self._ends(self.net.by_id[name]):
            if what == "dev" and a.startswith("vm:"):         # "vm:<vmid>:<net>" = a VM NIC seen from a bridge node
                _, vmid, nn = a.split(":")
                undo += self._pull(runner, NodeMap(kind="vm", vmid=int(vmid)), int(nn))
            elif what == "dev":
                runner.run(["ip", "link", "set", a, "down"])
                undo.append(["ip", "link", "set", a, "up"])
            elif a.kind == "ct":
                d = hostdev(a, b)
                runner.run(["ip", "link", "set", d, "down"])
                undo.append(["ip", "link", "set", d, "up"])
            else:
                undo += self._pull(runner, a, b.net)
        return undo

    def _pull(self, runner, m: NodeMap, nn: int) -> list:
        """Pull a VM's virtual cable the way scripts/lib/common.sh vm_link does (guest sees carrier loss)."""
        self._guard(runner, m)
        rc, cfg = runner.run(["qm", "config", str(m.vmid)])
        cur = (re.search(rf"^net{nn}:\s*(.*)$", cfg or "", re.M) or [None, ""])[1]
        if not cur and isinstance(runner, DryRunner):
            cur = "<current net config>"
        if not cur:
            raise AdoptError(f"VM {m.vmid} has no net{nn}")
        clean = re.sub(r",link_down=[01]", "", cur)
        runner.run(["qm", "set", str(m.vmid), f"--net{nn}", clean + ",link_down=1"])
        return [["qm", "set", str(m.vmid), f"--net{nn}", clean]]

    def _guard(self, runner, m: NodeMap):
        rc, cfg = runner.run([_tool(m), "config", str(m.vmid)])
        gname = (re.search(r"^(?:name|hostname):\s*(\S+)", cfg or "", re.M) or [None, ""])[1]
        if rc == 0 and cfg and not gname.startswith(SAFE_PREFIX):
            raise AdoptError(f"guest {m.vmid} is called {gname!r}: refusing to touch a guest that is not {SAFE_PREFIX}*")

    def probe(self, runner, src, dst, proto, port):
        m = self.am.nodes.get(src)
        if not m or m.kind != "ct" or not m.probe:
            return None
        ip = _target_ip(self.net, dst)
        if ip is None:
            return False
        rc, out = runner.run(["pct", "exec", str(m.vmid), "--"] + probe_cmd(ip, proto, port))
        return None if rc == 127 else rc == 0


def runnable_scenarios(net: Net, am: AdoptMap) -> tuple[list[str], list[tuple[str, str]]]:
    lab = AdoptLab(net, am)
    ok, skipped = [], []
    for sc in net.t.scenarios:
        bad = next((lab.unsupported(f) for f in sc.fail if lab.unsupported(f)), None)
        (skipped.append((sc.name, bad)) if bad else ok.append(sc.name))
    return ok, skipped
