"""MSTP/PVST instances: one spanning tree per group of VLANs, so redundant links are shared and a VLAN is not cut off."""
import pytest
from pydantic import ValidationError

from conftest import build, sw, trunk
from topolab import nativecfg
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict
from topolab.model import StpConfig
from topolab.stp import run_stp
from topolab.webapi import analyze


def ring(mode="mstp", inst_a=None, inst_b=None, inst_c=None, vlans=(10, 20), links=None):
    def node(name, inst, prio=32768):
        d = sw(name, [trunk("p1", list(vlans)), trunk("p2", list(vlans))], prio=prio)
        d["stp"].update(mode=mode, instances=inst or [])
        return d
    nodes = [node("A", inst_a), node("B", inst_b), node("C", inst_c)]
    return nodes, links or [{"id": "AB", "a": "A:p1", "b": "B:p1"}, {"id": "BC", "a": "B:p2", "b": "C:p1"}, {"id": "CA", "a": "C:p2", "b": "A:p2"}]


def shared(mode="mstp"):
    """A is root for VLAN 10, B for VLAN 20."""
    ia = lambda a, b: [{"vlans": [10], "priority": a}, {"vlans": [20], "priority": b}]
    return ring(mode, ia(4096, 8192), ia(8192, 4096), ia(32768, 32768))


def test_without_instances_it_is_one_tree():
    r = run_stp(build(*ring("rstp")))
    assert len(r.instances) == 1 and len(r.blocked) == 1 and r.instances[0].vlans == [10, 20]


@pytest.mark.parametrize("mode", ["mstp", "pvst"])
def test_instances_give_each_vlan_its_own_root_and_blocked_link(mode):
    r = run_stp(build(*shared(mode)))
    assert len(r.instances) == 2
    by = {tuple(i.vlans): i for i in r.instances}
    assert by[(10,)].roots == ["A"] and by[(20,)].roots == ["B"]
    assert [b[0] for b in by[(10,)].blocked] != [b[0] for b in by[(20,)].blocked]
    assert r.blocked == []                                     # every cable forwards for some VLAN: the load is shared
    assert len(r.forwarding) == 3
    assert set(r.roots.values()) == {"A", "B"}


def test_instances_are_ignored_in_rstp_mode():
    nodes, links = shared("rstp")
    net = build(nodes, links)
    assert len(run_stp(net).instances) == 1
    assert "STP-INSTANCE-IGNORED" in {d.code for d in validate(net.t)}


def test_root_messages_name_the_vlans_and_instance_priority():
    msgs = [d.message for d in validate(build(*shared()).t) if d.code == "STP-ROOT"]
    assert any("VLANs 10" in m and "A" in m and "4096" in m for m in msgs)
    assert any("VLANs 20" in m and "B" in m and "4096" in m for m in msgs)


def uneven():
    """AB carries both VLANs, BC only 10, CA only 20: one tree must cut VLAN 10 or 20 off."""
    nodes = [sw(n, [trunk("p1", [10, 20]), trunk("p2", [10, 20])], prio=p) for n, p in (("A", 4096), ("B", 8192), ("C", 32768))]
    nodes[1]["interfaces"][1]["allowed"] = [10]
    nodes[2]["interfaces"][0]["allowed"] = [10]
    nodes[2]["interfaces"][1]["allowed"] = [20]
    nodes[0]["interfaces"][1]["allowed"] = [20]
    return nodes, [{"id": "AB", "a": "A:p1", "b": "B:p1"}, {"id": "BC", "a": "B:p2", "b": "C:p1"}, {"id": "CA", "a": "C:p2", "b": "A:p2"}]


def test_instances_remove_a_vlan_partition():
    nodes, links = uneven()
    assert "STP-VLAN-PARTITION" in {d.code for d in validate(build(nodes, links).t)}
    for n in nodes:
        n["stp"].update(mode="mstp", instances=[{"vlans": [10], "priority": n["stp"]["priority"]}, {"vlans": [20], "priority": n["stp"]["priority"] + 4096}])
    assert "STP-VLAN-PARTITION" not in {d.code for d in validate(build(nodes, links).t)}


def test_no_balance_when_instances_share_a_root():
    ia = [{"vlans": [10], "priority": 4096}, {"vlans": [20], "priority": 4096}]
    assert "STP-NO-BALANCE" in {d.code for d in validate(build(*ring("mstp", ia, ia, ia)).t)}
    assert "STP-NO-BALANCE" not in {d.code for d in validate(build(*shared()).t)}


def test_unused_vlan_and_region_mismatch():
    ia = [{"vlans": [10, 99], "priority": 4096}]
    d = {x.code for x in validate(build(*ring("mstp", ia, None, None)).t)}
    assert "STP-INSTANCE-VLAN-UNUSED" in d and "STP-MST-REGION-MISMATCH" in d
    assert "STP-MST-REGION-MISMATCH" not in {x.code for x in validate(build(*shared()).t)}


def test_model_validation():
    with pytest.raises(ValidationError):
        StpConfig(instances=[{"vlans": [10], "priority": 4096}, {"vlans": [10, 20], "priority": 8192}])
    with pytest.raises(ValidationError):
        StpConfig(instances=[{"vlans": [10], "priority": 5000}])
    with pytest.raises(ValidationError):
        StpConfig(instances=[{"vlans": [], "priority": 4096}])
    with pytest.raises(ValidationError):
        StpConfig(instances=[{"vlans": [5000], "priority": 4096}])
    assert StpConfig(instances=[{"vlans": [10, 11], "priority": 0}]).instances[0].priority == 0


def with_kind(kind, mode="mstp"):
    nodes, links = shared(mode)
    for n in nodes:
        n["kind"] = kind
    return from_dict({"nodes": nodes, "links": links})


def test_cisco_config():
    t = nativecfg.generate(with_kind("generic", "mstp"), "A", "cisco").text()
    assert "spanning-tree mst configuration" in t and "instance 1 vlan 10" in t and "instance 2 vlan 20" in t
    assert "spanning-tree mst 1 priority 4096" in t and "spanning-tree mst 2 priority 8192" in t
    p = nativecfg.generate(with_kind("generic", "pvst"), "A", "cisco").text()
    assert "spanning-tree vlan 10 priority 4096" in p and "spanning-tree vlan 20 priority 8192" in p


def test_routeros_and_others():
    r = nativecfg.generate(with_kind("routeros"), "A", "routeros").text()
    assert "/interface bridge msti add bridge=bridge1 identifier=1 vlan-mapping=10 priority=0x1000" in r and "region-name=topolab" in r
    for vendor, kind in (("ovs", "ovs"), ("linux", "linux"), ("vyos", "vyos")):
        out = nativecfg.generate(with_kind(kind), "A", vendor)
        assert "stp.instances" in " ".join(out.notes), vendor


def test_cli_and_web_show_instances(capsys, tmp_path):
    import yaml
    nodes, links = shared()
    f = tmp_path / "t.yaml"
    f.write_text(yaml.safe_dump({"nodes": nodes, "links": links}))
    assert main(["stp", str(f)]) == 0
    out = capsys.readouterr().out
    assert "VLANs 10: root A" in out and "VLANs 20: root B" in out
    data = analyze(f.read_text(), [])
    assert [i["roots"] for i in data["stp"]["instances"]] == [["A"], ["B"]]
    nodes, links = ring("rstp")
    assert analyze(yaml.safe_dump({"nodes": nodes, "links": links}), [])["stp"]["instances"] == []


def test_example_is_clean_and_shares_the_ring():
    from topolab.loader import load
    from topolab.net import Net
    net = Net(load("examples/stp-instances.topology.yaml"))
    assert not [d for d in validate(net.t) if d.level in ("error", "warning")]
    r = run_stp(net)
    assert len(r.instances) == 2 and r.blocked == [] and {tuple(i.roots) for i in r.instances} == {("sw-a",), ("sw-b",)}
