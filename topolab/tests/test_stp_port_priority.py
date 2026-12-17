"""STP port priority (tie-break between equal-cost parallel links), loop guard and UDLD."""
import pytest
from pydantic import ValidationError

from conftest import build, sw, trunk
from topolab import nativecfg
from topolab.checks import validate
from topolab.loader import load
from topolab.model import StpConfig
from topolab.stp import run_stp


def pair(root_stp=None, acc_stp=None):
    a = sw("R", [trunk("d1"), trunk("d2"), {"name": "h", "mode": "access", "vlan": 1}], prio=4096)
    b = sw("S", [trunk("u1"), trunk("u2"), {"name": "h", "mode": "access", "vlan": 1}], prio=32768)
    a["stp"].update(root_stp or {})
    b["stp"].update(acc_stp or {})
    return build([a, b], [{"id": "L1", "a": "R:d1", "b": "S:u1"}, {"id": "L2", "a": "R:d2", "b": "S:u2"}])


def codes(net):
    return {d.code for d in validate(net.t)}


def blocked(net):
    return [b[0] for b in run_stp(net).blocked]


def test_default_tie_goes_to_the_lower_link_id():
    assert blocked(pair()) == [["L2"]]


def test_lower_port_priority_on_the_upstream_bridge_wins():
    assert blocked(pair({"port_priority": {"d2": 64}})) == [["L1"]]
    assert blocked(pair({"port_priority": {"d1": 64}})) == [["L2"]]
    assert blocked(pair({"port_priority": {"d1": 240, "d2": 240}})) == [["L2"]]       # equal again: link id decides


def test_priority_on_the_downstream_bridge_does_not_decide():
    assert blocked(pair(acc_stp={"port_priority": {"u2": 0}})) == [["L2"]]


def test_cost_still_beats_priority():
    r = blocked(pair({"port_priority": {"d2": 0}}, {"port_cost": {"u2": 30000}}))
    assert r == [["L2"]]                                                                  # u2 costs more, so L1 wins whatever the priority


def test_priority_must_be_a_multiple_of_16():
    for bad in (-16, 241, 100):
        with pytest.raises(ValidationError):
            StpConfig(port_priority={"p": bad})
    assert StpConfig(port_priority={"p": 0, "q": 240}).port_priority == {"p": 0, "q": 240}


def test_checks_for_the_new_settings():
    n = pair({"port_priority": {"nope": 64}, "udld": ["d1"]}, {"loop_guard": ["u1", "u2"], "root_guard": ["u1"]})
    c = codes(n)
    assert "STP-PORT-UNKNOWN" in c                      # port_priority names a port that does not exist
    assert "STP-GUARD-CONFLICT" in c                    # root guard and loop guard on u1
    # loop guard on a port that is neither root nor alternate does nothing: on R (the root) every port is designated
    r = pair({"loop_guard": ["d1"]})
    assert "STP-LOOP-GUARD-DESIGNATED" in codes(r)
    ok = pair(acc_stp={"loop_guard": ["u1", "u2"]})     # u1 is S's root port, u2 its alternate port
    assert "STP-LOOP-GUARD-DESIGNATED" not in codes(ok)
    assert "STP-PORT-NO-STP" in codes(build([{"name": "X", "role": "switch", "stp": {"udld": ["p"]}, "interfaces": [trunk("p")]}], []))


def test_generated_config():
    n = pair({"port_priority": {"d2": 64}, "udld": ["d1"]}, {"loop_guard": ["u1"]})
    cisco_r = nativecfg.generate(n.t, "R", "cisco").text()
    assert "spanning-tree port-priority 64" in cisco_r and "udld port aggressive" in cisco_r
    assert "spanning-tree guard loop" in nativecfg.generate(n.t, "S", "cisco").text()
    assert "other_config:rstp-port-priority=64" in nativecfg.generate(n.t, "R", "ovs").text()
    assert "priority 16" in nativecfg.generate(n.t, "R", "linux").text()           # 64 / 4: the kernel's 0-63 scale
    assert "priority=0x40" in nativecfg.generate(n.t, "R", "routeros").text()
    assert "priority 16" in nativecfg.generate(n.t, "R", "vyos").text()
    note = nativecfg.generate(n.t, "S", "ovs")
    assert any("loop_guard is not generated" in x for x in note.notes)


def test_shipped_example():
    import os
    from topolab.net import Net
    t = load(os.path.join(os.path.dirname(__file__), "..", "examples", "stp-port-priority.topology.yaml"))
    assert blocked(Net(t)) == [["fibre-a"]]
    assert not [d for d in validate(t) if d.level in ("error", "warning")]
