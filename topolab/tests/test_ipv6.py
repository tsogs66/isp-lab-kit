"""IPv6 runs as its own OSPF instance: v6 next hops, v6-only links, no v4 leakage."""
from conftest import build
from topolab.routing import Router


def r(name, ifs, **kw):
    return {"name": name, "role": "router", "interfaces": [{"name": n, "addresses": a} for n, a in ifs], **kw}


def host(name, addr, gw):
    return {"name": name, "role": "server", "gateway": gw, "interfaces": [{"name": "e", "addresses": [addr]}]}


LINKS = [{"a": "h1:e", "b": "r1:lan"}, {"a": "r1:up", "b": "r2:up"}, {"a": "r2:lan", "b": "h2:e"}]


def chain(up1, up2, **kw):
    r1 = r("r1", [("lan", ["2001:db8:1::1/64"]), ("up", up1)], ospf={})
    r2 = r("r2", [("lan", ["2001:db8:2::1/64"]), ("up", up2)], ospf={**kw})
    nodes = [host("h1", "2001:db8:1::2/64", "2001:db8:1::1"), host("h2", "2001:db8:2::2/64", "2001:db8:2::1"), r1, r2]
    return build(nodes, LINKS)


def rib(net, node):
    return {(str(x.net), x.src): x.via for x in Router(net.state()).rib[node]}


def test_v6_prefix_uses_v6_next_hop_on_dual_stack_link():
    net = chain(["10.0.0.1/30", "2001:db8:ff::1/126"], ["10.0.0.2/30", "2001:db8:ff::2/126"])
    assert rib(net, "r1")[("2001:db8:2::/64", "ospf")] == "2001:db8:ff::2"


def test_v6_only_link_forms_adjacency():
    net = chain(["2001:db8:ff::1/126"], ["2001:db8:ff::2/126"])
    assert rib(net, "r1")[("2001:db8:2::/64", "ospf")] == "2001:db8:ff::2"
    assert net.state().probe("h1", "h2").ok


def test_v4_only_link_does_not_carry_v6_routes():
    net = chain(["10.0.0.1/30"], ["10.0.0.2/30"])
    assert ("2001:db8:2::/64", "ospf") not in rib(net, "r1")


def test_v6_default_originate():
    net = chain(["2001:db8:ff::1/126"], ["2001:db8:ff::2/126"], default_originate=True)
    assert rib(net, "r1")[("::/0", "ospf")] == "2001:db8:ff::2"
