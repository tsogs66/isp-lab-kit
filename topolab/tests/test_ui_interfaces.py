"""The UI analysis carries each interface's current settings, so the Edit dialog can show them and send only what changed."""
from topolab import webapi
import pytest

from topolab.edit import EditError, apply_edit

LAB = """meta: {name: ui}
vlans:
  - {id: 10, name: users}
nodes:
  - {name: sw, role: switch, interfaces: [{name: p1, mode: access, vlan: 10, description: "desk 1", mtu: 9000}, {name: p2, mode: trunk, shutdown: true}]}
  - {name: r1, role: router, forwards: true, interfaces: [{name: a, addresses: [10.0.0.1/24, "2001:db8::1/64"], ospf_cost: 5}]}
"""


def ifaces(text):
    return {n["name"]: {i["name"]: i for i in n["interfaces"]} for n in webapi.analyze(text, [])["nodes"]}


def test_interface_settings_exposed():
    d = ifaces(LAB)
    assert d["sw"]["p1"] == {"name": "p1", "type": "physical", "mode": "access", "vlan": 10, "addresses": [], "shutdown": False, "mtu": 9000, "ospf_cost": 10, "description": "desk 1"}
    assert d["sw"]["p2"]["shutdown"] is True and d["sw"]["p2"]["mode"] == "trunk" and d["sw"]["p2"]["vlan"] is None
    assert d["r1"]["a"]["addresses"] == ["10.0.0.1/24", "2001:db8::1/64"] and d["r1"]["a"]["ospf_cost"] == 5


def test_dialog_edit_shapes_work():
    # what the dialog sends: only the changed fields, and `unset` for a box that was emptied
    r = apply_edit(LAB, {"op": "set_interface", "node": "sw", "name": "p1", "set": {"shutdown": True, "mtu": 1500, "mode": "routed"}, "unset": ["vlan", "description"]})
    d = ifaces(r.new_yaml)["sw"]["p1"]
    assert d["shutdown"] is True and d["mtu"] == 1500 and d["vlan"] is None and d["description"] == ""
    r = apply_edit(LAB, {"op": "set_interface", "node": "r1", "name": "a", "set": {"addresses": []}, "unset": []})
    assert ifaces(r.new_yaml)["r1"]["a"]["addresses"] == []


def test_clearing_the_vlan_of_an_access_port_is_refused_with_the_reason():
    with pytest.raises(EditError, match="needs 'vlan'"):
        apply_edit(LAB, {"op": "set_interface", "node": "sw", "name": "p1", "set": {}, "unset": ["vlan"]})
