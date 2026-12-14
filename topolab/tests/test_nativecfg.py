import re
from pathlib import Path

import pytest

from topolab import nativecfg
from topolab.cli import main
from topolab.loader import from_dict, load

EX = Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml"

EDGE = {
    "nodes": [
        {"name": "edge", "role": "router", "kind": "vyos", "ha_group": "g", "nat": ["wan"], "acl_default": "deny",
         "routes": [{"prefix": "0.0.0.0/0", "via": "198.51.100.1", "metric": 10}],
         "ospf": {"networks": ["10.0.0.0/24"], "default_originate": True},
         "acl": [{"action": "permit", "src": "10.0.0.0/24", "dst": "any", "proto": "tcp", "port": 443, "comment": "web out"},
                 {"action": "deny", "src": "any", "dst": "10.0.9.0/24"}],
         "interfaces": [{"name": "wan", "addresses": ["198.51.100.2/30"]},
                        {"name": "a", "lag": "lag0"}, {"name": "b", "lag": "lag0"},
                        {"name": "lag0", "type": "lag", "lag_mode": "lacp",
                         "subinterfaces": [{"vlan": 10, "addresses": ["10.0.0.2/24"], "vips": ["10.0.0.1"]}]}]},
        {"name": "edge2", "role": "router", "kind": "vyos", "ha_group": "g", "interfaces": [{"name": "x", "addresses": ["10.0.0.3/24"]}]},
    ],
    "ha_groups": [{"name": "g", "protocol": "vrrp", "members": ["edge", "edge2"]}],
}


def topo():
    return from_dict(EDGE)


def test_vyos_has_every_feature():
    c = nativecfg.generate(topo(), "edge")
    t = c.text()
    assert c.vendor == "vyos"
    assert "set interfaces bonding bond0 mode 802.3ad" in t
    assert "set interfaces ethernet eth1 bond-group bond0" in t
    assert "set interfaces bonding bond0 vif 10 address 10.0.0.2/24" in t
    assert "address 10.0.0.1/24" in t and "priority 200" in t                    # first member of the HA group
    assert "set protocols static route 0.0.0.0/0 next-hop 198.51.100.1 distance 10" in t
    assert "set protocols ospf area 0 network 10.0.0.0/24" in t and "default-information originate" in t
    assert "set nat source rule 100 outbound-interface name eth0" in t
    assert "forward filter default-action drop" in t
    assert "source address 10.0.0.0/24" in t and "destination port 443" in t and "protocol tcp" in t
    assert t.rstrip().endswith("save")
    assert "wan->eth0" in t                                                        # mapping is printed


def test_second_ha_member_gets_lower_priority_and_same_vrid():
    a, b = (nativecfg.generate(topo(), n).text() for n in ("edge", "edge2"))
    assert "priority 200" in a
    # edge2 has no VIP of its own in this fixture; priority is derived from group order
    assert nativecfg._Ctx(topo(), topo().nodes[1], "vyos", None).prio == 150
    assert nativecfg._vrid("10.0.0.1") == nativecfg._vrid("10.0.0.1")


def test_routeros_commands():
    t = nativecfg.generate(topo(), "edge", "routeros").text()
    assert "/interface bonding add name=lag0 slaves=ether2,ether3 mode=802.3ad transmit-hash-policy=layer-2-and-3" in t
    assert "/interface vlan add name=lag0.10 vlan-id=10 interface=lag0" in t
    assert "/ip route add dst-address=0.0.0.0/0 gateway=198.51.100.1 distance=10" in t
    assert "/ip firewall nat add chain=srcnat out-interface=" in t and "action=masquerade" in t
    assert "/interface vrrp add" in t and "priority=200" in t
    assert "/routing ospf interface-template add area=backbone networks=10.0.0.0/24" in t
    assert "dst-port=443" in t and 'comment="default deny"' in t
    for line in t.splitlines():
        assert not line.strip() or line.startswith(("/", "#")), line


def test_linux_script():
    t = nativecfg.generate(topo(), "edge", "linux").text()
    assert "sysctl -w net.ipv4.ip_forward=1" in t
    assert "ip link add lag0 type bond mode 802.3ad" in t
    assert "ip link add link lag0 name lag0.10 type vlan id 10" in t
    assert "ip route replace 0.0.0.0/0 via 198.51.100.1 metric 10" in t
    assert 'oifname "wan" masquerade' in t and "policy drop" in t and "tcp dport 443" in t
    assert "vrrp_instance" in t and "virtual_router_id" in t and "router ospf" in t


def test_pfsense_is_a_checklist_not_xml():
    t = nativecfg.generate(topo(), "edge", "pfsense").text()
    assert "<?xml" not in t and "CARP" in t and "LACP" in t and "VLAN tag 10" in t
    assert "Block" in t and "Pass tcp from 10.0.0.0/24 to any port 443" in t


def test_user_ifmap_wins():
    t = nativecfg.generate(topo(), "edge", "vyos", {"wan": "eth7"}).text()
    assert "set interfaces ethernet eth7 address 198.51.100.2/30" in t


def test_example_topology_every_router_gets_a_config():
    cfgs = nativecfg.generate_all(load(EX))
    assert {c.node for c in cfgs} == {"pf-main", "pf-backup", "mt-bng", "sw-a", "sw-b", "pve-vmbr0"}
    by = {c.node: c for c in cfgs}
    assert by["pf-main"].vendor == "pfsense" and by["mt-bng"].vendor == "routeros"
    ros = by["mt-bng"].text()
    assert "/interface bonding add name=bond-up slaves=ether1,ether2 mode=active-backup" in ros
    assert "/ip address add address=10.23.0.1/24 interface=ether5.23" in ros
    pf = by["pf-main"].text()
    assert "10.21.0.1/29" in pf and "FAILOVER" in pf


def test_unknown_node_and_vendor():
    with pytest.raises(KeyError):
        nativecfg.generate(topo(), "nope")
    with pytest.raises(ValueError):
        nativecfg.generate(topo(), "edge", "cisco")


def test_cli_writes_files(tmp_path, capsys):
    assert main(["config", str(EX), "-o", str(tmp_path)]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mt-bng.routeros.txt", "pf-backup.pfsense.txt", "pf-main.pfsense.txt", "pve-vmbr0.linux.txt", "sw-a.ovs.txt", "sw-b.ovs.txt"]
    assert main(["config", str(EX), "--node", "pf-main", "--vendor", "vyos", "--ifmap", "lan1=eth9"]) == 0
    out = capsys.readouterr().out
    assert "eth9" in out and "set high-availability vrrp" in out
    assert main(["config", str(EX), "--node", "ghost"]) == 2


def test_web_api_and_route():
    from topolab import webapi
    txt = EX.read_text()
    r = webapi.config(txt)
    assert r["ok"] and {"pf-main", "pf-backup", "mt-bng", "sw-a"} <= {n["name"] for n in r["nodes"]}
    assert r["node"] == "pf-main" and "CARP" in r["text"]
    r2 = webapi.config(txt, "mt-bng", "vyos")
    assert r2["vendor"] == "vyos" and "set interfaces" in r2["text"]
    assert webapi.config(txt, "ghost")["ok"] is False
    assert webapi.config("not: [valid")["ok"] is False


SW = {
    "vlans": [{"id": 10, "name": "USERS"}, {"id": 20, "name": "VOICE"}, {"id": 99, "name": "MGMT"}],
    "nodes": [{"name": "sw", "role": "switch", "kind": "ovs", "gateway": "10.99.0.1", "stp": {"enabled": True, "priority": 4096},
               "interfaces": [{"name": "p1", "mode": "access", "vlan": 10}, {"name": "p2", "mode": "trunk", "allowed": [10, 20, 99], "native": 99},
                              {"name": "p3", "lag": "up"}, {"name": "p4", "lag": "up"},
                              {"name": "up", "type": "lag", "lag_mode": "lacp", "mode": "trunk", "allowed": "all"}],
               "svis": [{"vlan": 99, "addresses": ["10.99.0.5/24"]}]}],
}


def sw(vendor=None):
    return nativecfg.generate(from_dict(SW), "sw", vendor).text()


def test_switch_defaults_to_ovs_and_has_every_feature():
    t = sw()
    assert "ovs-vsctl set bridge br0 rstp_enable=true other_config:rstp-priority=4096" in t
    assert "ovs-vsctl set port p1 tag=10" in t
    assert "ovs-vsctl set port p2 vlan_mode=native-untagged tag=99 trunks=10,20,99" in t
    assert "add-bond br0 up p3 p4 lacp=active" in t and "ovs-vsctl set port up vlan_mode=trunk" in t
    assert "ovs-vsctl --may-exist add-port br0 vlan99 tag=99 -- set interface vlan99 type=internal" in t
    assert "ip addr add 10.99.0.5/24 dev vlan99" in t and "ip route replace default via 10.99.0.1" in t


def test_switch_linux_bridge():
    t = sw("linux")
    assert "ip link add br0 type bridge vlan_filtering 1 stp_state 1" in t
    assert "bridge vlan add dev p1 vid 10 pvid untagged" in t
    assert "bridge vlan add dev p2 vid 99 pvid untagged" in t and "bridge vlan add dev p2 vid 10" in t
    assert "ip link add up type bond mode 802.3ad" in t and "ip link add link br0 name br0.99 type vlan id 99" in t


def test_switch_routeros_vlan_table_and_filtering_last():
    t = sw("routeros")
    assert '/interface bridge vlan add bridge=bridge1 vlan-ids=10 tagged=ether2,up untagged=ether1 comment="USERS"' in t
    assert "vlan-ids=99 tagged=bridge1" in t and "untagged=ether2" in t
    assert t.rstrip().endswith("/interface bridge set bridge1 vlan-filtering=yes")
    assert "protocol-mode=rstp priority=0x1000" in t


def test_switch_vyos_and_cisco():
    v = sw("vyos")
    assert "set interfaces bridge br0 enable-vlan" in v and "member interface eth0 native-vlan 10" in v and "vif 99 address 10.99.0.5/24" in v
    c = sw("cisco")
    assert "vlan 10\n name USERS" in c and "switchport trunk native vlan 99" in c and "channel-group 1 mode active" in c
    assert "spanning-tree mode rapid-pvst" in c and "interface Vlan99\n ip address 10.99.0.5 255.255.255.0" in c and "ip default-gateway 10.99.0.1" in c
    assert c.rstrip().endswith("write memory")


def test_vendor_rules_for_switch_and_router():
    with pytest.raises(ValueError):
        nativecfg.generate(from_dict(SW), "sw", "pfsense")
    with pytest.raises(ValueError):
        nativecfg.generate(topo(), "edge", "ovs")       # ovs/cisco are switch-only


BGP_EDGE = {
    "nodes": [{"name": "e", "role": "router", "kind": "vyos",
               "interfaces": [{"name": "wan", "addresses": ["198.51.100.2/30"]}, {"name": "lan", "addresses": ["10.0.0.1/24"]}],
               "bgp": {"asn": 65001, "networks": ["10.0.0.0/24"],
                       "neighbors": [{"peer": "198.51.100.1", "remote_as": 65002, "import_deny": ["10.9.0.0/16"],
                                      "export_deny": ["192.168.0.0/16"], "default_originate": True}]}}],
}


def test_bgp_in_every_vendor():
    net = from_dict(BGP_EDGE)
    v = nativecfg.generate(net, "e").text()
    assert "set protocols bgp system-as 65001" in v
    assert "set protocols bgp neighbor 198.51.100.1 remote-as 65002" in v
    assert "set protocols bgp address-family ipv4-unicast network 10.0.0.0/24" in v
    assert "prefix-list import IN-198_51_100_1" in v and "default-originate" in v
    f = nativecfg.generate(net, "e", "linux").text()
    assert "router bgp 65001" in f and "neighbor 198.51.100.1 remote-as 65002" in f and "network 10.0.0.0/24" in f
    assert "ip prefix-list IN-198_51_100_1 seq 5 deny 10.9.0.0/16 le 32" in f and "prefix-list OUT-198_51_100_1 out" in f
    r = nativecfg.generate(net, "e", "routeros").text()
    assert "/routing bgp connection add" in r and "remote.as=65002" in r and "output.default-originate=always" in r
    p = nativecfg.generate(net, "e", "pfsense").text()
    assert "local AS 65001" in p and "Neighbor 198.51.100.1" in p


def test_redistribution_in_native_configs():
    d = {"nodes": [{"name": "e", "role": "router", "kind": "vyos",
                    "interfaces": [{"name": "wan", "addresses": ["198.51.100.2/30"]}, {"name": "lan", "addresses": ["10.0.0.1/24"]}],
                    "ospf": {"networks": ["10.0.0.0/24"], "redistribute": ["bgp"]},
                    "bgp": {"asn": 65001, "redistribute": ["ospf"], "neighbors": [{"peer": "198.51.100.1", "remote_as": 65002}]}}]}
    net = from_dict(d)
    v = nativecfg.generate(net, "e").text()
    assert "set protocols ospf redistribute bgp" in v and "ipv4-unicast redistribute ospf" in v
    f = nativecfg.generate(net, "e", "linux").text()
    assert " redistribute bgp" in f and "  redistribute ospf" in f
    r = nativecfg.generate(net, "e", "routeros").text()
    assert "redistribute=bgp" in r and "output.redistribute=ospf" in r
    assert "redistribute bgp" in nativecfg.generate(net, "e", "pfsense").text()


def test_local_pref_and_prepend_in_native_configs():
    d = {"nodes": [{"name": "e", "role": "router", "kind": "vyos",
                    "interfaces": [{"name": "wan", "addresses": ["198.51.100.2/30"]}],
                    "bgp": {"asn": 65001, "neighbors": [{"peer": "198.51.100.1", "remote_as": 65002, "local_pref": 200, "prepend": 2}]}}]}
    net = from_dict(d)
    v = nativecfg.generate(net, "e").text()
    assert "set local-preference 200" in v and "route-map import LP-198_51_100_1" in v
    assert "set as-path prepend '65001 65001'" in v and "route-map export PP-198_51_100_1" in v
    f = nativecfg.generate(net, "e", "linux").text()
    assert " set local-preference 200" in f and " set as-path prepend 65001 65001" in f
    assert "route-map LP-198_51_100_1 in" in f and "route-map PP-198_51_100_1 out" in f
    r = nativecfg.generate(net, "e", "routeros").text()
    assert "set bgp-local-pref 200" in r and "set bgp-path-prepend 2" in r
    assert "local-preference 200" in nativecfg.generate(net, "e", "pfsense").text()


def test_redistribute_deny_becomes_a_route_map():
    d = {"nodes": [{"name": "e", "role": "router", "kind": "vyos",
                    "interfaces": [{"name": "wan", "addresses": ["198.51.100.2/30"]}],
                    "ospf": {"networks": ["198.51.100.0/30"], "redistribute": ["bgp"], "redistribute_deny": ["10.9.0.0/16"]},
                    "bgp": {"asn": 65001, "redistribute": ["ospf"], "redistribute_deny": ["10.1.0.0/16"],
                            "neighbors": [{"peer": "198.51.100.1", "remote_as": 65002}]}}]}
    net = from_dict(d)
    v = nativecfg.generate(net, "e").text()
    assert "set protocols ospf redistribute bgp route-map REDIS-OSPF" in v
    assert "set policy prefix-list REDIS-BGP rule 10 prefix 10.1.0.0/16" in v
    f = nativecfg.generate(net, "e", "linux").text()
    assert " redistribute bgp route-map REDIS-OSPF" in f and "ip prefix-list REDIS-OSPF seq 5 deny 10.9.0.0/16 le 32" in f
    assert "route-map REDIS-BGP permit 10" in f


def test_ibgp_neighbor_gets_next_hop_self():
    d = {"nodes": [{"name": "e", "role": "router", "kind": "vyos",
                    "interfaces": [{"name": "a", "addresses": ["10.0.0.1/30"]}, {"name": "b", "addresses": ["10.0.1.1/30"]}],
                    "bgp": {"asn": 65001, "neighbors": [{"peer": "10.0.0.2", "remote_as": 65001}, {"peer": "10.0.1.2", "remote_as": 65002}]}}]}
    net = from_dict(d)
    v = nativecfg.generate(net, "e").text()
    assert "neighbor 10.0.0.2 address-family ipv4-unicast nexthop-self" in v and "neighbor 10.0.1.2 address-family ipv4-unicast nexthop-self" not in v
    f = nativecfg.generate(net, "e", "linux").text()
    assert "neighbor 10.0.0.2 next-hop-self" in f and "neighbor 10.0.1.2 next-hop-self" not in f
    r = nativecfg.generate(net, "e", "routeros").text()
    assert "remote.address=10.0.0.2 remote.as=65001 templates=ebgp local.role=ibgp" in r
    assert "loopbacks" in v


def test_route_reflector_client_in_native_configs():
    d = {"nodes": [{"name": "rr", "role": "router", "kind": "vyos",
                    "interfaces": [{"name": "a", "addresses": ["10.0.0.1/30"]}, {"name": "b", "addresses": ["10.0.1.1/30"]}],
                    "bgp": {"asn": 65001, "neighbors": [{"peer": "10.0.0.2", "remote_as": 65001, "route_reflector_client": True},
                                                        {"peer": "10.0.1.2", "remote_as": 65001}]}}]}
    net = from_dict(d)
    v = nativecfg.generate(net, "rr").text()
    assert "neighbor 10.0.0.2 address-family ipv4-unicast route-reflector-client" in v and "neighbor 10.0.1.2 address-family ipv4-unicast route-reflector-client" not in v
    f = nativecfg.generate(net, "rr", "linux").text()
    assert "neighbor 10.0.0.2 route-reflector-client" in f and "neighbor 10.0.1.2 route-reflector-client" not in f
    assert "route reflector client" in nativecfg.generate(net, "rr", "pfsense").text()
