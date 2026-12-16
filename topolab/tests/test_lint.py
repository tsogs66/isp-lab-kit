"""The second-line lint (lint.py): duplicates, dead settings, things that never match."""
import copy

from test_ecmp import diamond
from topolab.checks import validate
from topolab.loader import from_dict


def run(mut=None, **extra):
    nodes, links = diamond()
    d = {"nodes": nodes, "links": links, **extra}
    if mut:
        mut(d)
    return validate(from_dict(d))


def codes(mut=None, **extra):
    return [x.code for x in run(mut, **extra)]


def node(d, name):
    return next(n for n in d["nodes"] if n["name"] == name)


def test_redistribute_deny_matching_nothing():
    def m(d):
        a = node(d, "a")
        a["ospf"]["redistribute"] = ["connected"]
        a["ospf"]["redistribute_deny"] = ["192.0.2.0/24"]
    assert "REDIST-DENY-UNUSED" in codes(m)
    def ok(d):
        m(d)
        node(d, "a")["ospf"]["redistribute_deny"] = ["10.9.0.0/24"]
    assert "REDIST-DENY-UNUSED" not in codes(ok)


def test_redistribute_static_with_no_static_routes():
    def m(d):
        node(d, "a")["ospf"]["redistribute"] = ["static"]
    assert "REDIST-EMPTY" in codes(m)


def test_ospf_area_listing_networks_the_node_has_no_interface_in():
    def m(d):
        node(d, "a")["ospf"]["areas"] = [{"id": 5, "networks": ["172.31.0.0/16"]}]
    assert "OSPF-AREA-NO-IF" in codes(m)
    def ok(d):
        node(d, "a")["ospf"]["areas"] = [{"id": 5, "networks": ["10.1.0.0/24"]}]
    assert "OSPF-AREA-NO-IF" not in codes(ok)


def bgp_node(d, **bgp):
    n = node(d, "a")
    n["bgp"] = {"asn": 65001, **bgp}


def test_bgp_without_neighbors_and_duplicate_lists():
    assert "BGP-NO-NEIGHBORS" in codes(lambda d: bgp_node(d))
    c = codes(lambda d: bgp_node(d, networks=["10.1.0.0/24", "10.1.0.0/24"],
                                 aggregates=[{"prefix": "10.0.0.0/8"}, {"prefix": "10.0.0.0/8"}]))
    assert "BGP-NETWORK-DUP" in c and "BGP-AGGREGATE-DUP" in c
    assert "BGP-NETWORK-DUP" not in codes(lambda d: bgp_node(d, networks=["10.1.0.0/24"]))


def test_acl_on_a_host_and_default_deny_without_permits():
    assert "ACL-NOFORWARD" in codes(lambda d: node(d, "h1").update(acl=[{"action": "deny"}]))
    assert "ACL-NOFORWARD" not in codes(lambda d: node(d, "a").update(acl=[{"action": "deny"}]))
    assert "ACL-DEFAULT-DENY-EMPTY" in codes(lambda d: node(d, "a").update(acl_default="deny"))
    assert "ACL-DEFAULT-DENY-EMPTY" not in codes(lambda d: node(d, "a").update(acl_default="deny", acl=[{"action": "permit", "proto": "icmp"}]))


def test_nat_interface_without_an_address():
    def m(d):
        n = node(d, "a")
        n["nat"] = ["b"]
        next(i for i in n["interfaces"] if i["name"] == "b")["addresses"] = []
    assert "NAT-NO-ADDR" in codes(m)


def test_two_default_routes_tie():
    r = lambda via, **k: {"prefix": "0.0.0.0/0", "via": via, **k}
    assert "ROUTE-DEFAULT-TIE" in codes(lambda d: node(d, "a").update(routes=[r("10.0.1.2"), r("10.0.2.2")]))
    assert "ROUTE-DEFAULT-TIE" not in codes(lambda d: node(d, "a").update(routes=[r("10.0.1.2"), r("10.0.2.2", metric=10)]))


def test_unused_vlan_is_info():
    d = run(vlans=[{"id": 77, "name": "spare"}])
    hit = [x for x in d if x.code == "VLAN-UNUSED"]
    assert len(hit) == 1 and hit[0].level == "info"


def test_intent_lint():
    i = lambda name, a, b: {"name": name, "from": a, "to": b}
    assert "INT-SELF" in codes(intents=[i("x", "h1", "h1")])
    assert "INT-DUP-PAIR" in codes(intents=[i("x", "h1", "h2"), i("y", "h1", "h2")])
    assert "INT-DUP-PAIR" not in codes(intents=[i("x", "h1", "h2"), i("y", "h2", "h1")])


def test_scenario_without_expect():
    assert "SCENARIO-NO-EXPECT" in codes(scenarios=[{"name": "s", "fail": ["node:b"]}])
    assert "SCENARIO-NO-EXPECT" not in codes(scenarios=[{"name": "s", "fail": ["node:b"], "expect": [{"from": "h1", "to": "h2"}]}])
