"""add_scenario / remove_scenario edits and the fix for a scenario that expects nothing."""
import pytest
import yaml

from topolab.checks import validate
from topolab.edit import EditError, apply_edit
from topolab.fix import suggest_fixes
from topolab.loader import from_dict
from topolab.net import Net
from topolab.reach import run_scenarios

LAB = """meta: {name: sc}
vlans:
  - {id: 10, name: users}
nodes:
  - {name: r1, role: router, forwards: true, interfaces: [{name: a, addresses: [10.0.0.1/24]}, {name: b, addresses: [10.0.1.1/24]}]}
  - {name: h1, role: client, gateway: 10.0.0.1, interfaces: [{name: eth0, addresses: [10.0.0.10/24]}]}
  - {name: h2, role: client, gateway: 10.0.1.1, interfaces: [{name: eth0, addresses: [10.0.1.10/24]}]}
  - {name: h3, role: client, gateway: 10.0.1.1, interfaces: [{name: eth0, addresses: [10.0.1.11/24]}]}
  - {name: sw, role: switch, interfaces: [{name: p1, mode: access, vlan: 10}, {name: p2, mode: access, vlan: 10}]}
links:
  - {id: l1, a: "r1:a", b: "h1:eth0"}
  - {id: l2, a: "r1:b", b: "sw:p1"}
  - {id: l2b, a: "h2:eth0", b: "sw:p2"}
  - {id: l3, a: "h3:eth0", b: "sw:p2"}
intents:
  - {name: h1-h2, from: h1, to: h2}
  - {name: h2-h1, from: h2, to: h1}
scenarios:
  - {name: cut, fail: [link:l1]}
  - {name: h3-down, fail: [node:h3]}
"""


def test_add_scenario_validates_and_appends():
    r = apply_edit(LAB, {"op": "add_scenario", "name": "r1-down", "description": "core dies", "fail": ["node:r1"], "expect": [{"intent": "h1-h2", "reachable": False}]})
    sc = yaml.safe_load(r.new_yaml)["scenarios"]
    assert [s["name"] for s in sc] == ["cut", "h3-down", "r1-down"] and sc[2]["expect"] == [{"intent": "h1-h2", "reachable": False}]
    res = run_scenarios(Net(from_dict(yaml.safe_load(r.new_yaml))), "r1-down")
    assert res and all(ok for _, ok in res[0].checks)


def test_unknown_device_is_reported_not_refused():
    r = apply_edit(LAB, {"op": "add_scenario", "name": "x", "fail": ["node:ghost"]})
    assert any(a[1] == "REF-SCENARIO" for a in r.added)


def test_bad_input_refused():
    with pytest.raises(EditError):
        apply_edit(LAB, {"op": "add_scenario", "name": "cut", "fail": []})          # duplicate name
    with pytest.raises(EditError):
        apply_edit(LAB, {"op": "add_scenario", "name": "y", "fail": "node:r1"})     # not a list
    with pytest.raises(EditError):
        apply_edit(LAB, {"op": "add_scenario", "name": "y", "fail": [], "expect": [{"intent": "h1-h2", "bogus": 1}]})
    with pytest.raises(EditError):
        apply_edit(LAB, {"op": "add_scenario", "name": "y", "fail": ["fw"]})        # pydantic: fail entries are node:/link:


def test_remove_scenario_and_drop_empty_key():
    r = apply_edit(LAB, {"op": "remove_scenario", "name": "cut"})
    assert [x["name"] for x in yaml.safe_load(r.new_yaml)["scenarios"]] == ["h3-down"]
    r = apply_edit(r.new_yaml, {"op": "remove_scenario", "name": "h3-down"})
    assert "scenarios" not in yaml.safe_load(r.new_yaml)
    with pytest.raises(EditError):
        apply_edit(LAB, {"op": "remove_scenario", "name": "nope"})


def test_fix_adds_the_expectations_that_hold():
    fx = {f.title.split(":")[0]: f for f in suggest_fixes(LAB) if f.code == "SCENARIO-NO-EXPECT"}
    assert "scenario h3-down" in fx
    r = apply_edit(LAB, fx["scenario h3-down"].op)
    sc = {s["name"]: s for s in yaml.safe_load(r.new_yaml)["scenarios"]}
    assert sc["h3-down"]["fail"] == ["node:h3"] and sc["h3-down"]["expect"]
    res = run_scenarios(Net(from_dict(yaml.safe_load(r.new_yaml))), "h3-down")
    assert all(ok for _, ok in res[0].checks)


def test_no_fix_when_nothing_would_hold():
    # cutting l1 isolates h1, so no intent holds under it: nothing honest to expect, so no fix is offered
    assert "scenario cut" not in {f.title.split(":")[0] for f in suggest_fixes(LAB) if f.code == "SCENARIO-NO-EXPECT"}
