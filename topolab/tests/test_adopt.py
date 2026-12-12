from pathlib import Path

import pytest

from topolab import adopt
from topolab.adopt import AdoptError, AdoptLab, AdoptMap, NodeMap
from topolab.loader import load
from topolab.net import Net
from topolab.runtime import Runner

EXD = Path(__file__).parent.parent / "examples"
NET = Net(load(str(EXD / "isp-lab.topology.yaml")))
AM = AdoptMap.load(EXD / "isp-lab.adopt.yaml")


class Fake(Runner):
    """Pretends to be a Proxmox host built by the ISP Lab Kit."""

    def __init__(self, name_of=None, missing=(), bridge_of=None):
        self.log = []
        self.name_of = name_of or {}
        self.missing = set(missing)
        self.bridge_of = bridge_of or {}

    def run(self, cmd):
        self.log.append(cmd)
        if cmd[0] in ("qm", "pct") and cmd[1] == "config":
            vmid = int(cmd[2])
            if vmid in self.missing:
                return 2, "no such guest"
            n = self.name_of.get(vmid, f"lab-{vmid}")
            lines = [f"{'hostname' if cmd[0] == 'pct' else 'name'}: {n}"]
            for nm in AM.nodes.values():
                if nm.vmid == vmid:
                    for nic in nm.nics.values():
                        br = self.bridge_of.get((vmid, nic.net), nic.bridge)
                        lines.append(f"net{nic.net}: virtio=02:1A:00:00:00:0{nic.net},bridge={br},firewall=0")
                    for dev in nm.ports.values():
                        pass
            for nm in AM.nodes.values():
                for dev in nm.ports.values():
                    if dev.startswith(f"vm:{vmid}:"):
                        k = dev.split(":")[2]
                        if not any(l.startswith(f"net{k}:") for l in lines):
                            lines.append(f"net{k}: virtio=02:1A:00:00:00:0{k},bridge=labsw,firewall=0")
            return 0, "\n".join(lines)
        if cmd[:2] == ["ovs-vsctl", "br-exists"] or cmd[:3] == ["ip", "link", "show"]:
            return 0, ""
        return 0, ""


def test_example_map_matches_topology():
    assert adopt.check_static(NET, AM) == []


def test_static_problems():
    am = AdoptMap.model_validate({"nodes": {"nope": {"kind": "ct", "vmid": 1}}})
    p = adopt.check_static(NET, am)
    assert any("not in the topology" in x for x in p) and any("pf-main is not in the map" in x for x in p)


def test_live_check_ok_and_failures():
    assert adopt.check_live(Fake(), AM) == []
    p = adopt.check_live(Fake(missing=[9021]), AM)
    assert any("pf-main" in x and "does not exist" in x for x in p)
    p = adopt.check_live(Fake(name_of={9021: "prod-firewall"}), AM)
    assert any("refusing to manage" in x for x in p)
    p = adopt.check_live(Fake(bridge_of={(9031, 0): "vmbr0"}), AM)
    assert any("mt-bng" in x and "not on bridge labswa" in x for x in p)


def test_node_failure_stops_lab_guest_only():
    lab, r = AdoptLab(NET, AM), Fake()
    undo = lab.fail(r, "node:pf-main")
    assert ["qm", "stop", "9021"] in r.log and undo == [["qm", "start", "9021"]]
    r2 = Fake(name_of={9021: "prod-firewall"})
    with pytest.raises(AdoptError, match="refusing"):
        lab.fail(r2, "node:pf-main")
    assert ["qm", "stop", "9021"] not in r2.log


def test_vm_cable_pull_uses_link_down_and_restores():
    lab, r = AdoptLab(NET, AM), Fake()
    undo = lab.fail(r, "link:C13")             # sw-a:p25 <-> pf-main:sfp1
    sets = [c for c in r.log if c[:2] == ["qm", "set"]]
    assert sets and all(c[-1].endswith("link_down=1") for c in sets)
    assert all("link_down" not in " ".join(u) for u in undo)
    assert any(u[:3] == ["qm", "set", "9021"] for u in undo)


def test_bridge_node_failure_downs_all_ports():
    lab, r = AdoptLab(NET, AM), Fake()
    undo = lab.fail(r, "node:sw-a")
    assert ["ip", "link", "set", "svca1", "down"] in r.log and ["ip", "link", "set", "isl1a", "down"] in r.log
    assert ["ip", "link", "set", "isl1a", "up"] in undo


def test_container_link_uses_host_veth():
    lab, r = AdoptLab(NET, AM), Fake()
    undo = lab.fail(r, "link:C01")             # isp1:wan <-> internet (external)
    assert r.log[-1] == ["ip", "link", "set", "veth9011i0", "down"] and undo == [["ip", "link", "set", "veth9011i0", "up"]]


def test_shared_and_external_nodes_not_stopped():
    lab = AdoptLab(NET, AM)
    assert "shares a guest" in lab.unsupported("node:cpe1")
    assert "outside the lab" in lab.unsupported("node:internet")
    ok, skipped = adopt.runnable_scenarios(NET, AM)
    assert "pf-main-dies" in ok and not skipped


def test_probe_only_from_containers():
    lab, r = AdoptLab(NET, AM), Fake()
    assert lab.probe(r, "pf-main", "internet", None, None) is None
    assert lab.probe(r, "radius", "internet", None, None) is True
    assert r.log[-1][:4] == ["pct", "exec", "9636", "--"]


def test_cli_dry_run(capsys):
    from topolab.cli import main
    ex = str(EXD / "isp-lab.topology.yaml")
    mp = str(EXD / "isp-lab.adopt.yaml")
    assert main(["proxmox", "adopt-check", ex, "--map", mp, "--dry-run"]) == 0
    assert main(["proxmox", "adopt-run", ex, "--map", mp, "--dry-run", "--settle", "0"]) in (0, 1)   # dry run: probes always "up"
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "qm stop 9021" in out
    assert main(["proxmox", "adopt-run", ex, "--dry-run"]) == 2          # needs --map
