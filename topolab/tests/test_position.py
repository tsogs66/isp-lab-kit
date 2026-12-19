"""Node.position: where the web UI diagram draws a device. Set by an edit, exposed to the UI, and invisible to every check."""
import pytest
import yaml

from topolab import webapi
from topolab.checks import validate
from topolab.edit import EditError, apply_edit
from topolab.loader import from_dict

LAB = """meta: {name: pos}
nodes:
  - {name: r1, role: router, forwards: true, interfaces: [{name: a, addresses: [10.0.0.1/24]}]}
  - {name: h1, role: client, gateway: 10.0.0.1, interfaces: [{name: eth0, addresses: [10.0.0.10/24]}]}
links:
  - {id: l1, a: "r1:a", b: "h1:eth0"}
intents:
  - {name: ping, from: h1, to: r1}
"""


def node(text, name):
    return [n for n in yaml.safe_load(text)["nodes"] if n["name"] == name][0]


def test_set_and_clear_position():
    r = apply_edit(LAB, {"op": "set_node", "node": "h1", "set": {"position": [300, 120]}})
    assert node(r.new_yaml, "h1")["position"] == [300, 120] and r.added == [] and r.removed == []
    r2 = apply_edit(r.new_yaml, {"op": "set_node", "node": "h1", "unset": ["position"]})
    assert "position" not in node(r2.new_yaml, "h1")


@pytest.mark.parametrize("bad", [[1], [1, 2, 3], [-5, 10], [10, 99999], ["a", "b"]])
def test_bad_position_refused(bad):
    with pytest.raises(EditError):
        apply_edit(LAB, {"op": "set_node", "node": "h1", "set": {"position": bad}})


def test_position_changes_no_diagnostic():
    placed = apply_edit(LAB, {"op": "set_node", "node": "r1", "set": {"position": [10, 20]}}).new_yaml
    a = [(d.level, d.code, d.message) for d in validate(from_dict(yaml.safe_load(LAB)))]
    b = [(d.level, d.code, d.message) for d in validate(from_dict(yaml.safe_load(placed)))]
    assert a == b


def test_ui_analysis_carries_position():
    placed = apply_edit(LAB, {"op": "set_node", "node": "r1", "set": {"position": [10, 20]}}).new_yaml
    out = webapi.analyze(placed, [])
    pos = {n["name"]: n["position"] for n in out["nodes"]}
    assert pos == {"r1": [10, 20], "h1": None}


def test_batch_reset():
    t = LAB
    for n in ("r1", "h1"):
        t = apply_edit(t, {"op": "set_node", "node": n, "set": {"position": [50, 60]}}).new_yaml
    r = apply_edit(t, {"op": "batch", "ops": [{"op": "set_node", "node": n, "unset": ["position"]} for n in ("r1", "h1")]})
    assert "position" not in r.new_yaml
