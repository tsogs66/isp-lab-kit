"""Per-port STP settings: path cost, root guard, BPDU guard and edge ports."""
import pytest
from pydantic import ValidationError

from conftest import build, sw, trunk
from topolab import nativecfg
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.model import StpConfig
from topolab.stp import run_stp


def ring(**stp_by_node):
    """A is root (priority 4096). Without overrides C blocks its port toward B."""
    nodes = []
    for name, prio in (("A", 4096), ("B", 32768), ("C", 32768)):
        d = sw(name, [trunk("p1"), trunk("p2"), {"name": "h", "mode": "access", "vlan": 1}], prio=prio)
        d["stp"].update(stp_by_node.get(name, {}))
        nodes.append(d)
    links = [{"id": "AB", "a": "A:p1", "b": "B:p1"}, {"id": "BC", "a": "B:p2", "b": "C:p1"}, {"id": "CA", "a": "C:p2", "b": "A:p2"}]
    return build(nodes, links)


def codes(net):
    return {d.code for d in validate(net.t)}


def test_default_tree_has_a_root_port_per_bridge():
    r = run_stp(ring())
    assert r.instances[0].root_ports == {"B": "p1", "C": "p2"}
    assert [b[0] for b in r.blocked] == [["BC"]]


def test_port_cost_moves_the_root_port_and_the_blocked_link():
    r = run_stp(ring(C={"port_cost": {"p2": 100000}}))
    assert r.instances[0].root_ports["C"] == "p1"
    assert [b[0] for b in r.blocked] == [["CA"]]


def test_port_cost_only_counts_on_the_receiving_side():
    # a cost on the root's own port is paid by nobody: C still reaches A over CA
    r = run_stp(ring(A={"port_cost": {"p2": 100000}}))
    assert r.instances[0].root_ports["C"] == "p2"
    assert [b[0] for b in r.blocked] == [["BC"]]


def test_port_cost_range_is_validated():
    with pytest.raises(ValidationError):
        StpConfig(port_cost={"p1": 0})
    with pytest.raises(ValidationError):
        StpConfig(port_cost={"p1": 200_000_001})


def test_unknown_port_is_an_error():
    assert "STP-PORT-UNKNOWN" in codes(ring(B={"root_guard": ["nope"]}))


def test_root_guard_on_the_root_port_is_an_error():
    assert "STP-ROOT-GUARD-ROOT-PORT" in codes(ring(B={"root_guard": ["p1"]}))
    assert "STP-ROOT-GUARD-ROOT-PORT" not in codes(ring(B={"root_guard": ["p2"]}))
    assert "STP-ROOT-GUARD-ROOT-PORT" not in codes(ring(B={"root_guard": ["h"]}))


def test_bpdu_guard_and_edge_toward_a_bridge():
    c = codes(ring(B={"bpdu_guard": ["p2"], "edge_ports": ["p1"]}))
    assert "STP-GUARD-ON-BRIDGE" in c and "STP-EDGE-ON-BRIDGE" in c
    c = codes(ring(B={"bpdu_guard": ["h"], "edge_ports": ["h"]}))
    assert not c & {"STP-GUARD-ON-BRIDGE", "STP-EDGE-ON-BRIDGE", "STP-PORT-UNKNOWN"}


def test_settings_without_stp_warn():
    net = build([sw("A", [trunk("p1")], stp=False), sw("B", [trunk("p1")])], [{"id": "L", "a": "A:p1", "b": "B:p1"}])
    net.nodes["A"].stp.bpdu_guard.append("p1")
    assert "STP-PORT-NO-STP" in {d.code for d in validate(net.t)}


def test_unused_port_cost_is_info():
    assert "STP-PORT-COST-UNUSED" in codes(ring(B={"port_cost": {"h": 5000}}))
    assert "STP-PORT-COST-UNUSED" not in codes(ring(B={"port_cost": {"p2": 5000}}))


def cfg(net, node, vendor):
    return nativecfg.generate(net.t, node, vendor).text()


SET = {"port_cost": {"p2": 5000}, "root_guard": ["p2"], "bpdu_guard": ["h"], "edge_ports": ["h", "p1"]}


def test_cisco_port_commands():
    t = cfg(ring(B=SET), "B", "cisco")
    assert " spanning-tree cost 5000" in t and " spanning-tree guard root" in t
    assert " spanning-tree bpduguard enable" in t and " spanning-tree portfast trunk" in t
    assert "spanning-tree cost" not in cfg(ring(), "B", "cisco")


def test_routeros_port_options():
    t = cfg(ring(B=SET), "B", "routeros")
    assert "path-cost=5000" in t and "bpdu-guard=yes" in t and "edge=yes" in t
    assert "stp.root_guard is not generated" in t


def test_vyos_port_options():
    t = cfg(ring(B=SET), "B", "vyos")
    assert "cost 5000" in t and "root-guard" in t
    assert "root-guard" in t and "bpdu-guard" in t


def test_linux_and_ovs_port_options():
    assert "cost 5000 root_block on" in cfg(ring(B=SET), "B", "linux")
    assert "guard on" in cfg(ring(B=SET), "B", "linux")
    t = cfg(ring(B=SET), "B", "ovs")
    assert "rstp-path-cost=5000" in t and "rstp-admin-edge=true" in t
    assert "not generated" in t           # OVS has no root or BPDU guard


def test_nothing_is_generated_when_stp_is_off():
    net = ring(B=dict(SET, enabled=False))
    assert "spanning-tree cost" not in cfg(net, "B", "cisco")


def test_example_validates_and_cost_steers_the_tree():
    from pathlib import Path
    from topolab.loader import load
    topo = load(Path(__file__).parent.parent / "examples" / "stp-guards.topology.yaml")
    from topolab.net import Net
    net = Net(topo)
    assert not [d for d in validate(topo) if d.level in ("error", "warning")]
    r = run_stp(net)
    assert r.instances[0].roots == ["sw-core"]
    assert r.instances[0].root_ports["sw-acc"] == "to-core"
    assert [b[0] for b in r.blocked] == [["dist-acc"]]
