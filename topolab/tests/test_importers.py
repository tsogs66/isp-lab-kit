import json

import yaml

from topolab.cli import main
from topolab.export import dump_containerlab
from topolab.importers import from_cml, from_containerlab, from_netbox
from topolab.loader import from_dict, load
from topolab.net import Net

CLAB = """
name: demo
topology:
  nodes:
    r1:
      kind: linux
      image: frrouting/frr:latest
      exec:
        - ip addr add 10.0.0.1/30 dev eth1
        - ip addr add 192.168.1.1/24 dev eth2
        - sysctl -w net.ipv4.ip_forward=1
    h1:
      kind: linux
      labels: {topolab.role: server}
      exec:
        - ip addr add 192.168.1.10/24 dev eth1
        - ip route replace default via 192.168.1.1
      binds: [/tmp:/tmp]
    "weird name":
      kind: ceos
  links:
    - endpoints: ["r1:eth2", "h1:eth1"]
    - endpoints: ["r1:eth1", "weird name:Ethernet1"]
    - endpoints: ["r1:eth9", "host:eth0"]
"""


def test_clab_nodes_roles_addresses():
    r = from_containerlab(CLAB)
    t = from_dict(r.topology)
    n = {x.name: x for x in t.nodes}
    assert n["r1"].role == "router" and n["h1"].role == "server" and n["h1"].gateway == "192.168.1.1"
    assert "weird-name" in n
    assert any("host:eth0" in x or "not a node" in x for x in r.notes)
    assert any("binds" in x for x in r.notes)
    assert len(t.links) == 2
    assert {a for i in n["r1"].interfaces for a in i.addresses} == {"10.0.0.1/30", "192.168.1.1/24"}


def test_clab_round_trip_of_the_exporter():
    topo = load("examples/ospf-areas.topology.yaml")
    text, _ = dump_containerlab(Net(topo))
    t = from_dict(from_containerlab(text).topology)
    assert len(t.nodes) == len(topo.nodes) and len(t.links) == len(topo.links)
    assert {n.name for n in t.nodes} == {n.name for n in topo.nodes}


def test_clab_without_nodes_is_an_error():
    try:
        from_containerlab("name: x\n")
    except ValueError as e:
        assert "no topology.nodes" in str(e)
    else:
        raise AssertionError


DEV = [{"id": 1, "name": "core-sw", "role": {"slug": "switch"}}, {"id": 2, "name": "edge rtr", "role": {"slug": "router"}, "platform": {"slug": "vyos"}},
       {"id": 3, "name": "pdu", "role": {"slug": "pdu"}}]
IFS = [
    {"id": 10, "name": "Gi1", "device": {"id": 1}, "type": {"value": "1000base-t"}, "mode": {"value": "tagged"}, "untagged_vlan": {"vid": 1},
     "tagged_vlans": [{"vid": 10}, {"vid": 20}], "mtu": 9000, "description": "to edge", "lag": None, "enabled": True},
    {"id": 11, "name": "Gi2", "device": {"id": 1}, "mode": {"value": "access"}, "untagged_vlan": {"vid": 10}, "enabled": False},
    {"id": 20, "name": "eth0", "device": {"id": 2}, "type": {"value": "1000base-t"}},
    {"id": 30, "name": "x", "device": {"id": 99}},
]
CABLES_NEW = [{"id": 5, "label": "patch-5", "a_terminations": [{"object_type": "dcim.interface", "object": {"id": 10}}],
               "b_terminations": [{"object_type": "dcim.interface", "object": {"id": 20}}]},
              {"id": 6, "a_terminations": [{"object_type": "dcim.frontport", "object": {"id": 1}}], "b_terminations": []}]
CABLES_OLD = [{"id": 5, "termination_a": {"id": 10}, "termination_b": {"id": 20}}]
IPS = [{"address": "10.9.9.2/30", "assigned_object": {"id": 20}}, {"address": "1.1.1.1/32", "assigned_object": {"id": 777}}]


def test_netbox_pages_and_new_cables():
    r = from_netbox({"results": DEV}, {"results": IFS}, {"results": CABLES_NEW}, IPS, [{"vid": 10, "name": "users"}])
    t = from_dict(r.topology)
    n = {x.name: x for x in t.nodes}
    assert set(n) == {"core-sw", "edge-rtr", "pdu"} and n["edge-rtr"].kind == "vyos" and n["core-sw"].role == "switch"
    g1 = n["core-sw"].interfaces[0]
    assert g1.mode == "trunk" and g1.allowed == [10, 20] and g1.native == 1 and g1.mtu == 9000
    g2 = next(i for i in n["core-sw"].interfaces if i.name == "Gi2")
    assert g2.mode == "access" and g2.vlan == 10 and g2.shutdown
    assert n["edge-rtr"].interfaces[0].addresses == ["10.9.9.2/30"]
    assert len(t.links) == 1 and t.links[0].id == "C5"
    assert any("skipped" in x for x in r.notes)
    assert t.vlans[0].id == 10


def test_netbox_old_cable_format_and_lists():
    t = from_dict(from_netbox(DEV, IFS, CABLES_OLD).topology)
    assert len(t.links) == 1


def test_netbox_lag_membership():
    ifs = [{"id": 1, "name": "ae0", "device": {"id": 1}, "type": {"value": "lag"}},
           {"id": 2, "name": "Gi1", "device": {"id": 1}, "lag": {"id": 1}}]
    r = from_netbox(DEV[:1], ifs, [])
    members = [i for i in r.topology["nodes"][0]["interfaces"] if i["name"] == "Gi1"]
    assert members and members[0]["lag"] == "ae0"


CML = """
lab: {title: Branch lab, version: 0.2.0}
nodes:
  - id: n0
    label: R1
    node_definition: iosv
    interfaces:
      - {id: i0, label: Loopback0, type: loopback}
      - {id: i1, label: GigabitEthernet0/0, type: physical}
      - {id: i2, label: GigabitEthernet0/1, type: physical}
    configuration: |
      hostname R1
      interface GigabitEthernet0/0
       ip address 10.1.1.1 255.255.255.252
      !
      interface GigabitEthernet0/1
       ip address 192.168.5.1 255.255.255.0
       shutdown
      !
      ip route 10.9.0.0 255.255.0.0 10.1.1.2
  - id: n1
    label: SW1
    node_definition: iosvl2
    interfaces:
      - {id: i0, label: Gi0/0, type: physical}
      - {id: i1, label: Gi0/1, type: physical}
    configuration: |
      interface Gi0/0
       switchport mode trunk
       switchport trunk allowed vlan 10,20-22
      !
      interface Gi0/1
       switchport access vlan 10
  - id: n2
    label: PC1
    node_definition: ubuntu
    interfaces: [{id: i0, label: ens2, type: physical}]
    configuration: ip route 0.0.0.0 0.0.0.0 192.168.5.1
links:
  - {id: l0, n1: n0, i1: i2, n2: n1, i2: i0}
  - {id: l1, n1: n1, i1: i1, n2: n2, i2: i0}
  - {id: l2, n1: n1, i1: i1, n2: n9, i2: i0}
"""


def test_cml_roles_addresses_vlans():
    r = from_cml(CML)
    t = from_dict(r.topology)
    n = {x.name: x for x in t.nodes}
    assert n["R1"].role == "router" and n["SW1"].role == "switch" and n["PC1"].role == "server" and n["PC1"].gateway == "192.168.5.1"
    gi0 = next(i for i in n["R1"].interfaces if i.addresses and "10.1.1.1/30" in i.addresses)
    assert gi0.name.startswith("GigabitEthernet0")
    sw0 = next(i for i in n["SW1"].interfaces if i.name == "Gi0/0")
    assert sw0.mode == "trunk" and sw0.allowed == [10, 20, 21, 22]
    assert next(i for i in n["SW1"].interfaces if i.name == "Gi0/1").vlan == 10
    assert n["R1"].routes[0].prefix == "10.9.0.0/16"
    assert len(t.links) == 2 and any("skipped" in x for x in r.notes)
    assert t.meta.name == "Branch lab"


def test_cli_import_and_check(tmp_path, capsys):
    f = tmp_path / "a.clab.yml"
    f.write_text(CLAB)
    out = tmp_path / "out.yaml"
    assert main(["import-clab", str(f), "-o", str(out)]) == 0
    assert load(str(out)).nodes
    c = tmp_path / "lab.yaml"
    c.write_text(CML)
    assert main(["import-cml", str(c)]) == 0
    assert "R1" in capsys.readouterr().out
    d, i, k = (tmp_path / x for x in ("d.json", "i.json", "c.json"))
    d.write_text(json.dumps({"results": DEV}))
    i.write_text(json.dumps({"results": IFS}))
    k.write_text(json.dumps({"results": CABLES_NEW}))
    assert main(["import-netbox", "--devices", str(d), "--interfaces", str(i), "--cables", str(k)]) in (0,)
    assert main(["import-clab", str(tmp_path / "nope.yml")]) == 2
    yaml.safe_load(capsys.readouterr().out.split("\n\n")[0] or "{}")
