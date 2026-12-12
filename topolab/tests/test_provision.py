from pathlib import Path

import pytest

from topolab import provision
from topolab.adopt import AdoptMap
from topolab.addplan import AddSpec, plan_add
from topolab.loader import load
from topolab.net import Net
from topolab.runtime import DryRunner, Runner
from topolab.webapi import _parse

EXD = Path(__file__).parent.parent / "examples"
AM = AdoptMap.load(EXD / "isp-lab.adopt.yaml")
BASE = (EXD / "isp-lab.topology.yaml").read_text().replace(
    "  - {id: 250,", "  - {id: 70, name: CCTV, subnet: 10.70.0.0/24, gateway: 10.70.0.1}\n  - {id: 250,")
PLAN = plan_add(BASE, AddSpec.from_dict({"template": "server", "name": "nvr", "switch": "sw-b", "vlan": 70, "reach": ["internet"]}))
OLD, NEW = Net(_parse(BASE)), Net(_parse(PLAN.new_yaml))


class Host(Runner):
    def __init__(self, existing=()):
        self.log, self.existing = [], set(existing)

    def run(self, cmd):
        self.log.append(cmd)
        if cmd[:2] == ["pct", "config"]:
            return (0, "hostname: lab-x") if int(cmd[2]) in self.existing else (2, "")
        if cmd[:2] == ["qm", "config"]:
            return 0, "name: lab-vm\n" + "\n".join(f"net{k}: virtio=AA,bridge=labswb,firewall=0,trunks=21;41;51;52;60;99" for k in (7, 8))
        if cmd[:4] == ["ovs-vsctl", "get", "port", "svca1"] or cmd[:3] == ["ovs-vsctl", "get", "port"]:
            return 0, "[60, 99]"
        return 0, ""


def test_build_new_container_and_trunks():
    pv = provision.build(OLD, NEW, AM, ct_template="local:vztmpl/x.tar.zst")
    create = next(a.cmd for a in pv.actions if a.cmd and a.cmd[:2] == ["pct", "create"])
    assert "lab-nvr" in create and create[2] == "9760"
    net0 = create[create.index("--net0") + 1]
    assert "bridge=labswb" in net0 and "tag=70" in net0 and "gw=10.70.0.1" in net0 and "hwaddr=02:1A:97:60:00:00" in net0
    kinds = [a.dynamic for a in pv.actions if a.dynamic]
    assert kinds.count("vm-trunk") == 4 and kinds.count("ovs-trunk") == 2
    assert any("VLAN interfaces" in m for m in pv.manual) and any("adopt map" in m for m in pv.manual)


def test_apply_merges_existing_trunks_and_never_overwrites():
    pv = provision.build(OLD, NEW, AM, ct_template="t")
    h = Host()
    provision.apply(h, pv, AM, do=True)
    sets = [c for c in h.log if c[:2] == ["qm", "set"]]
    assert sets and all("trunks=21;41;51;52;60;70;99" in c[4] for c in sets)
    assert ["ovs-vsctl", "set", "port", "svca1", "trunks=60,70,99"] in h.log
    h2 = Host(existing=[9760])
    with pytest.raises(RuntimeError, match="already exists"):
        provision.apply(h2, pv, AM, do=True)
    assert not any(c[:2] == ["pct", "create"] for c in h2.log)


def test_plan_only_runs_nothing():
    pv = provision.build(OLD, NEW, AM, ct_template="t")
    h = Host()
    log = provision.apply(h, pv, AM, do=False)
    assert log and all(l.startswith("PLAN") for l in log) and not h.log


def test_vmid_skips_taken_and_mapped():
    pv = provision.build(OLD, NEW, AM, vmid_base=9021, ct_template="t")
    assert next(a.cmd for a in pv.actions if a.cmd and a.cmd[1] == "create")[2] not in {"9021", "9022"}


def test_non_container_device_is_manual():
    p = plan_add(BASE, AddSpec.from_dict({"template": "access-point", "name": "ap1", "switch": "sw-a", "vlans": [60]}))
    pv = provision.build(OLD, Net(_parse(p.new_yaml)), AM)
    assert not [a for a in pv.actions if a.cmd and a.cmd[1] == "create"] and any("ap1" in m for m in pv.manual)


def test_cli_plan_and_dry_run(capsys, tmp_path):
    from topolab.cli import main
    o, n = tmp_path / "o.yaml", tmp_path / "n.yaml"
    o.write_text(BASE)
    n.write_text(PLAN.new_yaml)
    mp = str(EXD / "isp-lab.adopt.yaml")
    assert main(["proxmox", "provision", str(o), str(n), "--map", mp, "--dry-run"]) == 0
    assert "plan only" in capsys.readouterr().out
    assert main(["proxmox", "provision", str(o), "--map", mp]) == 2
