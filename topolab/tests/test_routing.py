import pytest

from conftest import build, sw
from topolab.checks import validate
from topolab.reach import run_scenarios


def host(name, ip, gw=None, **kw):
    d = {"name": name, "role": "server", "interfaces": [{"name": "e", "addresses": [ip]}]}
    if gw:
        d["gateway"] = gw
    d.update(kw)
    return d


def router(name, ifaces, **kw):
    return {"name": name, "role": "router", "interfaces": [{"name": n, "addresses": [a]} for n, a in ifaces], **kw}


def chain():
    """h1 -- r1 -- r2 -- h2, point-to-point links, no switches."""
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.3.0.2/24", "10.3.0.1"),
             router("r1", [("a", "10.1.0.1/24"), ("b", "10.2.0.1/30")]),
             router("r2", [("a", "10.2.0.2/30"), ("b", "10.3.0.1/24")])]
    links = [{"a": "h1:e", "b": "r1:a"}, {"a": "r1:b", "b": "r2:a"}, {"a": "r2:b", "b": "h2:e"}]
    return nodes, links


def test_connected_but_not_routed_is_diagnosed():
    nodes, links = chain()
    net = build(nodes, links, intents=[{"name": "x", "from": "h1", "to": "h2"}])
    st = net.state()
    assert not st.reachable("h1", "h2") and st.connected("h1", "h2")
    assert any(d.code == "INT-NO-ROUTE" and "no route" in d.message for d in validate(net.t))


def test_static_routes_both_ways_make_it_work():
    nodes, links = chain()
    nodes[2]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.2.0.2"}]
    nodes[3]["routes"] = [{"prefix": "10.1.0.0/24", "via": "10.2.0.1"}]
    net = build(nodes, links)
    v = net.state().probe("h1", "h2")
    assert v.ok and v.path == ["h1", "r1", "r2", "h2"]


def test_missing_return_route_is_detected():
    nodes, links = chain()
    nodes[2]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.2.0.2"}]     # r2 has no way back
    v = build(nodes, links).state().probe("h1", "h2")
    assert not v.ok and "reply path" in v.reason


def test_ospf_learns_remote_prefixes():
    nodes, links = chain()
    for n in nodes[2:]:
        n["ospf"] = {}
    net = build(nodes, links)
    assert net.state().probe("h1", "h2").ok
    assert not net.state(failed_nodes=["r2"]).probe("h1", "h2").ok


def test_ospf_networks_filter_limits_advertisements():
    nodes, links = chain()
    nodes[2]["ospf"] = {"networks": ["10.2.0.0/30"]}      # r1 does not advertise 10.1.0.0/24
    nodes[3]["ospf"] = {}
    v = build(nodes, links).state().probe("h1", "h2")
    assert not v.ok and "reply path" in v.reason


def test_routing_loop_is_caught_by_ttl():
    nodes, links = chain()
    nodes[2]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.2.0.2"}]
    nodes[3]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.2.0.1"}]  # r2 sends it back
    nodes[3]["interfaces"][1]["shutdown"] = True
    nodes[3]["interfaces"][1]["addresses"] = ["10.9.9.1/24"]
    v = build(nodes, links).state().probe("h1", "h2")
    assert not v.ok


def test_floating_static_fails_over_when_next_hop_dies():
    """Two upstream routers, metric 10 then 20: killing the first moves traffic to the second."""
    h = host("h", "10.0.0.5/24", "10.0.0.1")
    r = router("r", [("lan", "10.0.0.1/24"), ("u1", "10.1.0.1/30"), ("u2", "10.2.0.1/30")],
               routes=[{"prefix": "0.0.0.0/0", "via": "10.1.0.2", "metric": 10},
                       {"prefix": "0.0.0.0/0", "via": "10.2.0.2", "metric": 20}], nat=["u1", "u2"])
    u1 = router("u1", [("d", "10.1.0.2/30"), ("w", "9.9.9.1/30")])
    u2 = router("u2", [("d", "10.2.0.2/30"), ("w", "9.9.9.5/30")])
    out = {"name": "out", "role": "internet", "interfaces": [{"name": "a", "addresses": ["9.9.9.2/30"]}, {"name": "b", "addresses": ["9.9.9.6/30"]}]}
    u1["nat"], u2["nat"] = ["w"], ["w"]
    u1["routes"] = [{"prefix": "0.0.0.0/0", "via": "9.9.9.2"}]
    u2["routes"] = [{"prefix": "0.0.0.0/0", "via": "9.9.9.6"}]
    links = [{"a": "h:e", "b": "r:lan"}, {"a": "r:u1", "b": "u1:d"}, {"a": "r:u2", "b": "u2:d"},
             {"a": "u1:w", "b": "out:a"}, {"a": "u2:w", "b": "out:b"}]
    net = build([h, r, u1, u2, out], links)
    assert net.state().probe("h", "out").path[2] == "u1"
    assert net.state(failed_nodes=["u1"]).probe("h", "out").path[2] == "u2"
    assert not net.state(failed_nodes=["u1", "u2"]).probe("h", "out").ok


def test_nat_is_required_when_the_far_side_has_no_route_back():
    nodes, links = chain()
    nodes[2]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.2.0.2"}]
    nodes[3]["routes"] = [{"prefix": "10.1.0.0/24", "via": "10.2.0.1"}]
    del nodes[3]["routes"]                                  # r2 now only knows its connected nets
    assert not build(nodes, links).state().probe("h1", "h2").ok
    nodes[2]["nat"] = ["b"]                                 # r1 masquerades towards r2
    assert build(nodes, links).state().probe("h1", "h2").ok


def test_vip_master_follows_ha_member_order():
    def fw(n, ip):
        return {"name": n, "role": "firewall", "ha_group": "g", "interfaces": [{"name": "e", "addresses": [ip], "vips": ["10.0.0.1"]}]}
    s = sw("s", [{"name": f"p{i}", "mode": "access", "vlan": 10} for i in (1, 2, 3)])
    net = build([fw("f1", "10.0.0.2/24"), fw("f2", "10.0.0.3/24"), host("h", "10.0.0.9/24", "10.0.0.1"), s,
                 {"name": "far", "role": "server", "interfaces": [{"name": "e", "addresses": ["10.5.0.2/24"]}]}],
                [{"a": "f1:e", "b": "s:p1"}, {"a": "f2:e", "b": "s:p2"}, {"a": "h:e", "b": "s:p3"}],
                ha_groups=[{"name": "g", "members": ["f2", "f1"]}])       # f2 has priority
    rt = net.state().probe("h", "f2")
    assert rt.ok
    from topolab.routing import Router
    r = Router(net.state())
    seg, who = r.resolve("h", "10.0.0.1")
    assert who == "f2"
    seg, who = Router(net.state(failed_nodes=["f2"])).resolve("h", "10.0.0.1")
    assert who == "f1"


def _fw_net(acl, default="permit"):
    nodes, links = chain()
    nodes[2]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.2.0.2"}]
    nodes[3]["routes"] = [{"prefix": "10.1.0.0/24", "via": "10.2.0.1"}]
    nodes[2]["acl"], nodes[2]["acl_default"] = acl, default
    return build(nodes, links)


def test_acl_blocks_specific_port_but_not_ping():
    net = _fw_net([{"action": "deny", "dst": "10.3.0.0/24", "proto": "tcp", "port": 22}])
    st = net.state()
    assert st.probe("h1", "h2").ok
    assert st.probe("h1", "h2", "tcp", 443).ok
    v = st.probe("h1", "h2", "tcp", 22)
    assert not v.ok and "ACL denies" in v.reason


def test_default_deny_with_allow_rule_and_stateful_reply():
    net = _fw_net([{"action": "permit", "src": "10.1.0.0/24", "dst": "10.3.0.0/24", "proto": "tcp", "port": 443}], "deny")
    st = net.state()
    assert st.probe("h1", "h2", "tcp", 443).ok          # reply path is not blocked by default-deny
    assert not st.probe("h1", "h2", "tcp", 80).ok
    assert not st.probe("h2", "h1", "tcp", 443).ok      # reverse direction is a new flow: denied


def test_intent_with_port_and_scenario_expect_unreachable():
    nodes, links = chain()
    nodes[2]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.2.0.2"}]
    nodes[3]["routes"] = [{"prefix": "10.1.0.0/24", "via": "10.2.0.1"}]
    nodes[2]["acl"] = [{"action": "deny", "proto": "tcp", "port": 22}]
    net = build(nodes, links, intents=[{"name": "ssh", "from": "h1", "to": "h2", "proto": "tcp", "port": 22, "expect": "unreachable"},
                                       {"name": "web", "from": "h1", "to": "h2", "proto": "tcp", "port": 443}])
    assert not [d for d in validate(net.t) if d.level == "error"]


def test_bad_static_route_nexthop_and_nat_iface_are_errors():
    nodes, links = chain()
    nodes[2]["routes"] = [{"prefix": "10.3.0.0/24", "via": "10.77.0.2"}]
    nodes[2]["nat"] = ["nope"]
    codes = {d.code for d in validate(build(nodes, links).t)}
    assert {"ROUTE-NEXTHOP", "NAT-IFACE"} <= codes


def test_route_monitor_catches_an_upstream_outage_behind_a_live_next_hop():
    def build_it(monitor):
        h = host("h", "10.0.0.5/24", "10.0.0.1")
        mon = {"monitor": "9.9.9.2"} if monitor else {}
        r = router("r", [("lan", "10.0.0.1/24"), ("u1", "10.1.0.1/30"), ("u2", "10.2.0.1/30")], nat=["u1", "u2"],
                   routes=[{"prefix": "0.0.0.0/0", "via": "10.1.0.2", "metric": 10, **mon},
                           {"prefix": "0.0.0.0/0", "via": "10.2.0.2", "metric": 20}])
        u1 = router("u1", [("d", "10.1.0.2/30"), ("w", "9.9.9.1/30")], nat=["w"], routes=[{"prefix": "0.0.0.0/0", "via": "9.9.9.2"}])
        u2 = router("u2", [("d", "10.2.0.2/30"), ("w", "9.9.9.5/30")], nat=["w"], routes=[{"prefix": "0.0.0.0/0", "via": "9.9.9.6"}])
        out = {"name": "out", "role": "internet", "interfaces": [{"name": "a", "addresses": ["9.9.9.2/30"]}, {"name": "b", "addresses": ["9.9.9.6/30"]}]}
        links = [{"id": "H", "a": "h:e", "b": "r:lan"}, {"a": "r:u1", "b": "u1:d"}, {"a": "r:u2", "b": "u2:d"},
                 {"id": "UP1", "a": "u1:w", "b": "out:a"}, {"a": "u2:w", "b": "out:b"}]
        return build([h, r, u1, u2, out], links)
    assert not build_it(False).state(failed_links=["UP1"]).probe("h", "out").ok      # next hop alive, upstream dead: black hole
    v = build_it(True).state(failed_links=["UP1"]).probe("h", "out")
    assert v.ok and "u2" in v.path
