"""SVI lint: an SVI needs a port that carries its VLAN, and one per VLAN."""
from topolab.checks import validate
from topolab.loader import from_dict


def topo(ports, svis):
    sw = {"name": "sw", "role": "switch", "svis": svis, "interfaces": ports}
    h = {"name": "h", "role": "host", "interfaces": [{"name": "e", "addresses": ["10.10.0.2/24"]}], "gateway": "10.10.0.1"}
    return {"vlans": [{"id": 10, "name": "lan"}], "nodes": [sw, h], "links": [{"a": "h:e", "b": "sw:p1"}]}


def codes(ports, svis):
    return [d.code for d in validate(from_dict(topo(ports, svis)))]


SVI = [{"vlan": 10, "addresses": ["10.10.0.1/24"]}]


def test_an_svi_with_an_access_port_in_its_vlan_is_fine():
    assert "L3-SVI-NO-PORT" not in codes([{"name": "p1", "mode": "access", "vlan": 10}], SVI)


def test_a_trunk_carrying_the_vlan_counts():
    assert "L3-SVI-NO-PORT" not in codes([{"name": "p1", "mode": "trunk", "allowed": "all"}], SVI)
    assert "L3-SVI-NO-PORT" not in codes([{"name": "p1", "mode": "trunk", "allowed": [10, 20]}], SVI)


def test_an_svi_with_no_port_in_its_vlan_is_flagged():
    assert "L3-SVI-NO-PORT" in codes([{"name": "p1", "mode": "access", "vlan": 20}], SVI)
    assert "L3-SVI-NO-PORT" in codes([{"name": "p1", "mode": "trunk", "allowed": [20]}], SVI)
    assert "L3-SVI-NO-PORT" in codes([{"name": "p1", "mode": "access", "vlan": 10, "shutdown": True}], SVI)


def test_two_svis_for_one_vlan_are_an_error():
    c = codes([{"name": "p1", "mode": "access", "vlan": 10}], SVI + [{"vlan": 10, "addresses": ["10.10.0.3/24"]}])
    assert c.count("L3-SVI-DUP") == 1
