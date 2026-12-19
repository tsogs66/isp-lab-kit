"""remove_node / remove_link with tidy: also remove what still points at the removed thing."""
import yaml

from topolab.checks import validate
from topolab.edit import apply_edit
from topolab.loader import from_dict

LAB = """meta: {name: tidy}
nodes:
  - {name: r1, role: router, forwards: true, interfaces: [{name: a, addresses: [10.0.0.1/24]}, {name: b, addresses: [10.0.1.1/24]}]}
  - {name: r2, role: router, forwards: true, interfaces: [{name: a, addresses: [10.0.0.2/24]}]}
  - {name: h1, role: client, gateway: 10.0.1.1, interfaces: [{name: eth0, addresses: [10.0.1.10/24]}]}
links:
  - {id: l1, a: "r1:a", b: "r2:a"}
  - {id: l2, a: "r1:b", b: "h1:eth0"}
ha_groups:
  - {name: g, protocol: vrrp, members: [r1, r2]}
intents:
  - {name: h-r2, from: h1, to: r2}
  - {name: h-r1, from: h1, to: r1}
scenarios:
  - {name: s1, fail: ["node:r2", "link:l2"], expect: [{intent: h-r2, reachable: false}, {intent: h-r1}]}
  - {name: s2, fail: ["link:l1"], expect: [{from: r1, to: r2, reachable: false}]}
"""


def codes(text):
    return {d.code for d in validate(from_dict(yaml.safe_load(text)))}


def test_without_tidy_references_dangle_and_are_reported():
    r = apply_edit(LAB, {"op": "remove_node", "node": "r2"})
    assert {"REF-HA-MEMBER", "REF-SCENARIO", "INT-NODE"} <= {a[1] for a in r.added}


def test_tidy_node_removes_intents_scenario_refs_and_ha_membership():
    r = apply_edit(LAB, {"op": "remove_node", "node": "r2", "tidy": True})
    d = yaml.safe_load(r.new_yaml)
    assert [i["name"] for i in d["intents"]] == ["h-r1"]
    s = {x["name"]: x for x in d["scenarios"]}
    assert s["s1"]["fail"] == ["link:l2"] and s["s1"]["expect"] == [{"intent": "h-r1"}]
    assert s["s2"]["fail"] == ["link:l1"] or s["s2"]["fail"] == []      # l1 went with r2 only if the cable is removed with it
    assert d["ha_groups"][0]["members"] == ["r1"]
    assert not {"REF-HA-MEMBER", "INT-NODE"} & {a[1] for a in r.added}
    assert "also removed" in r.summary


def test_tidy_node_also_clears_link_references_of_its_cables():
    r = apply_edit(LAB, {"op": "remove_node", "node": "r2", "tidy": True})
    d = yaml.safe_load(r.new_yaml)
    assert all("link:l1" not in (x.get("fail") or []) for x in d["scenarios"])
    assert [a for a in r.added if a[1] == "REF-SCENARIO"] == []


def test_tidy_link_removes_scenario_failure_entries():
    r = apply_edit(LAB, {"op": "remove_link", "id": "l2", "tidy": True})
    s = {x["name"]: x for x in yaml.safe_load(r.new_yaml)["scenarios"]}
    assert s["s1"]["fail"] == ["node:r2"] and s["s2"]["fail"] == ["link:l1"]
    assert not [a for a in r.added if a[1] == "REF-SCENARIO"]


def test_tidy_summary_says_what_went_or_that_nothing_did():
    r = apply_edit(LAB, {"op": "remove_node", "node": "h1", "tidy": True})
    assert "also removed" in r.summary
    t = apply_edit(LAB, {"op": "add_node", "name": "x", "role": "server"}).new_yaml
    r2 = apply_edit(t, {"op": "remove_node", "node": "x", "tidy": True})
    assert "nothing else referred to it" in r2.summary


def test_tidy_in_batch():
    r = apply_edit(LAB, {"op": "batch", "ops": [{"op": "remove_node", "node": "r2", "tidy": True}, {"op": "remove_link", "id": "l2", "tidy": True}]})
    assert "REF-SCENARIO" not in {a[1] for a in r.added}
