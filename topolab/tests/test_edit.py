"""Validated edits of a topology.yaml that keep comments and refuse anything that would make the topology invalid."""
import pytest

from topolab.edit import EditError, apply_edit
from topolab.loader import from_dict
import yaml

BASE = """# the office
meta: {name: office}
nodes:
  - name: fw          # edge firewall
    role: firewall
    interfaces:
      - {name: wan, addresses: [10.0.0.1/24]}
      - {name: lan, addresses: [10.1.0.1/24]}
  - name: sw
    role: switch
    interfaces:
      - {name: p1, mode: access, vlan: 1}
  - name: pc
    role: client
    interfaces:
      - {name: eth0}
links:
  - {id: L1, a: "fw:lan", b: "sw:p1"}
"""


def load(text):
    return from_dict(yaml.safe_load(text))


def test_add_node_keeps_comments():
    r = apply_edit(BASE, {"op": "add_node", "name": "srv", "role": "server"})
    assert "# the office" in r.new_yaml and "# edge firewall" in r.new_yaml
    assert [n.name for n in load(r.new_yaml).nodes][-1] == "srv" and "added server srv" in r.summary


def test_add_link_names_interfaces_and_uses_a_free_one():
    r = apply_edit(BASE, {"op": "add_link", "a": "pc:eth0", "b": "sw"})
    t = load(r.new_yaml)
    assert len(t.links) == 2
    sw = next(n for n in t.nodes if n.name == "sw")
    new = [i for i in sw.interfaces if i.name != "p1"][0]
    assert new.name == "eth0" and new.mode == "access" and new.vlan == 1        # a switch port defaults to access VLAN 1
    assert "new interfaces: sw:eth0" in r.summary


def test_add_link_creates_a_missing_interface_on_a_router():
    r = apply_edit(BASE, {"op": "add_link", "a": "fw:dmz", "b": "pc", "role": "mgmt"})
    t = load(r.new_yaml)
    assert any(i.name == "dmz" for i in next(n for n in t.nodes if n.name == "fw").interfaces)
    assert t.links[-1].role == "mgmt"


@pytest.mark.parametrize("op,msg", [
    ({"op": "add_link", "a": "fw:lan", "b": "pc"}, "already has a cable"),
    ({"op": "add_link", "a": "fw:wan", "b": "fw:wan"}, "itself"),
    ({"op": "add_link", "a": "nope", "b": "pc"}, "no device"),
    ({"op": "add_node", "name": "fw", "role": "router"}, "already a device"),
    ({"op": "add_node", "name": "x y", "role": "router"}, "invalid"),
    ({"op": "add_node", "name": "x", "role": "wizard"}, "invalid"),
    ({"op": "remove_node", "node": "ghost"}, "no device"),
    ({"op": "remove_link", "id": "L9"}, "no such cable"),
    ({"op": "set_interface", "node": "fw", "name": "nope", "set": {}}, "no interface"),
    ({"op": "set_interface", "node": "fw", "name": "wan", "set": {"name": "x"}}, "cannot be set"),
    ({"op": "set_interface", "node": "fw", "name": "wan", "set": {"addresses": ["not-an-ip"]}}, "invalid"),
    ({"op": "set_node", "node": "fw", "set": {"ha_group": "x"}}, "cannot be set"),
    ({"op": "frobnicate"}, "unknown edit"),
    ({"op": "add_link", "a": "fw"}, "needs"),
])
def test_refused_edits_say_why_and_change_nothing(op, msg):
    with pytest.raises(EditError, match=msg):
        apply_edit(BASE, op)


def test_remove_node_removes_its_cables():
    r = apply_edit(BASE, {"op": "remove_node", "node": "sw"})
    t = load(r.new_yaml)
    assert [n.name for n in t.nodes] == ["fw", "pc"] and not t.links and "1 cable" in r.summary


def test_remove_link_by_id_or_ends():
    assert not load(apply_edit(BASE, {"op": "remove_link", "id": "L1"}).new_yaml).links
    assert not load(apply_edit(BASE, {"op": "remove_link", "a": "sw:p1", "b": "fw:lan"}).new_yaml).links


def test_set_interface_and_unset():
    r = apply_edit(BASE, {"op": "set_interface", "node": "fw", "name": "wan", "set": {"addresses": ["10.0.0.9/24"], "ospf_cost": 5}})
    wan = next(i for n in load(r.new_yaml).nodes if n.name == "fw" for i in n.interfaces if i.name == "wan")
    assert wan.addresses == ["10.0.0.9/24"] and wan.ospf_cost == 5
    r2 = apply_edit(r.new_yaml, {"op": "set_interface", "node": "fw", "name": "wan", "unset": ["ospf_cost"]})
    assert "ospf_cost" not in r2.new_yaml


def test_set_node_and_diagnostics_delta():
    r = apply_edit(BASE, {"op": "set_node", "node": "pc", "set": {"gateway": "10.1.0.1"}})
    assert next(n for n in load(r.new_yaml).nodes if n.name == "pc").gateway == "10.1.0.1"
    # cabling pc to the switch with no address is reported as a new diagnostic, the edit still goes through
    r = apply_edit(BASE, {"op": "add_link", "a": "pc:eth0", "b": "sw:p2"})
    assert [x[1] for x in r.added] == ["L2-UNTAGGED-DROPPED"] and r.removed == []


def test_edit_in_webapi_cli_and_server(tmp_path, capsys):
    import json
    from topolab import webapi
    from topolab.cli import main
    from topolab.server import make_server  # noqa: F401  (import check: the route exists in do_POST)
    base = BASE
    r = webapi.edit(base, {"op": "add_link", "a": "pc:eth0", "b": "sw:p2"})
    assert r["ok"] and "L2-UNTAGGED-DROPPED" in [x[1] for x in r["added"]]
    bad = webapi.edit(base, {"op": "add_link", "a": "pc:eth0", "b": "ghost"})
    assert not bad["ok"] and bad["error"]
    a = webapi.analyze(r["yaml"], [])
    assert {"name": "eth0"} in next(n for n in a["nodes"] if n["name"] == "pc")["interfaces"]
    f = tmp_path / "t.yaml"
    f.write_text(base)
    op = json.dumps({"op": "set_interface", "node": "fw", "name": "lan", "set": {"addresses": ["10.1.0.9/24"]}})
    assert main(["edit", str(f), "--op", op]) == 0 and f.read_text() == base          # no -w: file untouched
    assert main(["edit", str(f), "--op", op, "-w"]) == 0 and "10.1.0.9/24" in f.read_text()
    assert main(["edit", str(f), "--op", "[1]"]) == 2


def _names(y, key):
    return [x for x in (yaml.safe_load(y).get(key) or [])]


def test_intent_edits():
    r = apply_edit(BASE, {"op": "add_intent", "name": "lan-wan", "from": "fw", "to": "pc", "expect": "unreachable", "proto": "tcp", "port": 22})
    it = _names(r.new_yaml, "intents")[0]
    assert it["from"] == "fw" and it["expect"] == "unreachable" and it["port"] == 22
    with pytest.raises(EditError):
        apply_edit(r.new_yaml, {"op": "add_intent", "name": "lan-wan", "from": "fw", "to": "pc"})      # duplicate name
    bad = apply_edit(BASE, {"op": "add_intent", "name": "x", "from": "fw", "to": "ghost"})              # unknown device: allowed, reported
    assert [x[1] for x in bad.added] == ["INT-NODE"]
    r2 = apply_edit(r.new_yaml, {"op": "remove_intent", "name": "lan-wan"})
    assert not _names(r2.new_yaml, "intents")
    assert "# the office" in r2.new_yaml and "# edge firewall" in r2.new_yaml
    with pytest.raises(EditError):
        apply_edit(BASE, {"op": "remove_intent", "name": "nope"})


def test_acl_edits():
    r = apply_edit(BASE, {"op": "add_acl", "node": "fw", "action": "deny", "src": "10.1.0.0/24", "dst": "10.0.0.0/24", "proto": "tcp", "port": 23, "comment": "no telnet"})
    r = apply_edit(r.new_yaml, {"op": "add_acl", "node": "fw", "action": "permit", "position": 0, "dst": "10.0.0.0/24"})
    acl = next(n for n in _names(r.new_yaml, "nodes") if n["name"] == "fw")["acl"]
    assert [a["action"] for a in acl] == ["permit", "deny"] and acl[1]["port"] == 23
    r = apply_edit(r.new_yaml, {"op": "set_acl_default", "node": "fw", "default": "deny"})
    assert next(n for n in _names(r.new_yaml, "nodes") if n["name"] == "fw")["acl_default"] == "deny"
    r = apply_edit(r.new_yaml, {"op": "remove_acl", "node": "fw", "index": 0})
    assert len(next(n for n in _names(r.new_yaml, "nodes") if n["name"] == "fw")["acl"]) == 1
    with pytest.raises(EditError):
        apply_edit(r.new_yaml, {"op": "remove_acl", "node": "fw", "index": 5})
    with pytest.raises(EditError):
        apply_edit(BASE, {"op": "add_acl", "node": "fw", "action": "deny", "src": "not-an-ip"})
    warn = apply_edit(BASE, {"op": "add_acl", "node": "fw", "action": "deny", "port": 80})             # a port needs a protocol: reported
    assert [x[1] for x in warn.added] == ["ACL-PORT-PROTO"]


def test_vlan_edits():
    r = apply_edit(BASE, {"op": "add_vlan", "id": 20, "name": "guests", "subnet": "10.20.0.0/24"})
    assert _names(r.new_yaml, "vlans")[0]["id"] == 20
    with pytest.raises(EditError):
        apply_edit(r.new_yaml, {"op": "add_vlan", "id": 20, "name": "again"})
    with pytest.raises(EditError):
        apply_edit(BASE, {"op": "add_vlan", "id": 5000, "name": "bad"})
    r2 = apply_edit(r.new_yaml, {"op": "remove_vlan", "id": 20})
    assert not _names(r2.new_yaml, "vlans")
    with pytest.raises(EditError):
        apply_edit(BASE, {"op": "remove_vlan", "id": 99})
