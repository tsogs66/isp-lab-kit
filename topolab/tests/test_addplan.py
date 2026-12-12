import json
from pathlib import Path

import pytest

from topolab import webapi
from topolab.addplan import AddSpec, PlanError, plan_add
from topolab.catalog import TEMPLATES
from topolab.checks import validate
from topolab.net import Net
from topolab.webapi import _parse

EX = (Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml").read_text()


def spec(**kw):
    d = {"template": "nas", "name": "nas1", "switch": "sw-a", "vlan": 60}
    d.update(kw)
    return AddSpec.from_dict(d)


def test_nas_with_permit_and_deny():
    p = plan_add(EX, spec(reach=["internet", "radius:udp/1812"], deny=["vlan:99"]))
    assert p.ok and p.address == "10.60.0.11/24" and p.gateway == "10.60.0.1" and p.new_port
    assert not p.regressions and not p.new_problems
    assert {a["mode"] for a in p.access} == {"reach", "deny"}
    assert all(a["satisfied"] for a in p.access)
    # deny rules land on both HA firewalls
    denied = {c.node for c in p.changes if c.kind == "acl" and "deny" in c.text}
    assert {"pf-main", "pf-backup"} <= denied
    assert any(s.title.startswith("Configure port") for s in p.steps)


def test_new_yaml_is_valid_and_reachable():
    p = plan_add(EX, spec(reach=["internet"]))
    net = Net(_parse(p.new_yaml))
    assert "nas1" in net.nodes
    assert net.state().probe("nas1", "internet").ok
    assert not [d for d in validate(net.t) if d.level == "error"]


def test_new_yaml_keeps_comments():
    p = plan_add(EX, spec())
    comments = [l for l in EX.splitlines() if l.strip().startswith("#")]
    assert comments and all(c.strip() in p.new_yaml for c in comments[:5])


def test_new_vlan_creates_router_interfaces_on_ha_pair():
    t = EX.replace("  - {id: 250,", "  - {id: 70, name: CCTV, subnet: 10.70.0.0/24, gateway: 10.70.0.1}\n  - {id: 250,")
    p = plan_add(t, AddSpec.from_dict({"template": "ip-camera", "name": "cam1", "switch": "sw-b", "deny": ["internet"]}))
    assert p.ok and p.vlan == 70 and not p.unresolved
    ifs = {c.node for c in p.changes if c.kind == "vlan-if"}
    assert ifs == {"pf-main", "pf-backup"}
    assert any("Create the VLAN 70 interface" in s.title for s in p.steps)
    net = Net(_parse(p.new_yaml))
    assert not net.state().probe("cam1", "internet").ok          # denied
    assert not [d for d in validate(net.t) if d.level == "error"]


def test_access_point_trunk():
    p = plan_add(EX, AddSpec.from_dict({"template": "access-point", "name": "ap1", "switch": "sw-a", "vlans": [99, 60]}))
    assert p.ok and p.vlan == 99 and p.address.startswith("10.99.")


@pytest.mark.parametrize("kw,msg", [
    ({"name": "sw-a"}, "already exists"),
    ({"switch": "nope"}, "unknown switch"),
    ({"vlan": 4000}, "not defined"),
    ({"port": "p1"}, "already cabled"),
    ({"ip": "10.99.0.5"}, "outside"),
    ({"name": "bad name"}, "name must be"),
    ({"reach": ["internet"], "deny": ["internet"]}, "both"),
    ({"reach": ["nonexistent"]}, "unknown target"),
])
def test_input_errors(kw, msg):
    with pytest.raises(PlanError, match=msg):
        plan_add(EX, spec(**kw))


def test_duplicate_ip_rejected():
    p = plan_add(EX, spec())
    with pytest.raises(PlanError, match="in use"):
        plan_add(p.new_yaml, spec(name="nas2", ip=p.address))


def test_second_device_gets_next_address():
    p = plan_add(EX, spec())
    q = plan_add(p.new_yaml, spec(name="nas2"))
    assert q.address != p.address


def test_all_templates_plan():
    for tid, t in TEMPLATES.items():
        d = {"template": tid, "name": f"d-{tid}", "switch": "sw-a", "vlan": 60}
        if t.attach == "trunk":
            d = {"template": tid, "name": f"d-{tid}", "switch": "sw-a", "vlans": [60]}
        assert plan_add(EX, AddSpec.from_dict(d)).new_yaml


def test_web_api_json():
    c = webapi.catalog(EX)
    assert c["ok"] and c["templates"] and any(s["name"] == "sw-a" for s in c["switches"])
    r = webapi.plan_add(EX, {"template": "pc", "name": "pc1", "switch": "sw-a", "vlan": 60, "reach": ["internet"]})
    json.dumps(r)
    assert r["ok"] and r["markdown"] and r["new_yaml"]
    bad = webapi.plan_add(EX, {"template": "pc", "name": "pc1", "switch": "zzz"})
    assert not bad["ok"] and "unknown switch" in bad["error"]
    assert not webapi.plan_add(EX, {"name": "x"})["ok"]


def test_cli_add_apply(tmp_path, capsys):
    from topolab.cli import main
    f = tmp_path / "t.yaml"
    f.write_text(EX)
    out = tmp_path / "o.yaml"
    assert main(["add", str(f), "--template", "nas", "--name", "nas1", "--switch", "sw-a", "--vlan", "60",
                 "--reach", "internet", "--apply", "-o", str(out)]) == 0
    assert "nas1" in out.read_text() and f.read_text() == EX
    assert main(["add", str(f), "--template", "nas", "--name", "sw-a", "--switch", "sw-a", "--vlan", "60"]) == 2
    assert main(["catalog"]) == 0
