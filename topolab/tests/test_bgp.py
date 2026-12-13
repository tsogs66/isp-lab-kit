"""BGP-lite: eBGP sessions, path-vector propagation, filters, relationships and the design diagnostics."""
import pytest

from conftest import build
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.routing import Router


def host(name, ip, gw):
    return {"name": name, "role": "server", "gateway": gw, "interfaces": [{"name": "e", "addresses": [ip]}]}


def router(name, ifaces, bgp=None, **kw):
    d = {"name": name, "role": "router", "interfaces": [{"name": n, "addresses": [a]} for n, a in ifaces], **kw}
    if bgp is not None:
        d["bgp"] = bgp
    return d


def two_as(**over):
    """h1 -- r1(AS65001) -- r2(AS65002) -- h2, eBGP over 10.2.0.0/30."""
    r1 = {"asn": 65001, "networks": ["10.1.0.0/24"], "neighbors": [{"peer": "10.2.0.2", "remote_as": 65002}]}
    r2 = {"asn": 65002, "networks": ["10.3.0.0/24"], "neighbors": [{"peer": "10.2.0.1", "remote_as": 65001}]}
    r1.update(over.get("r1", {}))
    r2.update(over.get("r2", {}))
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.3.0.2/24", "10.3.0.1"),
             router("r1", [("a", "10.1.0.1/24"), ("b", "10.2.0.1/30")], r1),
             router("r2", [("a", "10.2.0.2/30"), ("b", "10.3.0.1/24")], r2)]
    links = [{"a": "h1:e", "b": "r1:a"}, {"a": "r1:b", "b": "r2:a"}, {"a": "r2:b", "b": "h2:e"}]
    return nodes, links


def codes(nodes, links):
    return {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}


def test_ebgp_session_exchanges_prefixes_both_ways():
    net = build(*two_as())
    v = net.state().probe("h1", "h2")
    assert v.ok and v.path == ["h1", "r1", "r2", "h2"]
    rib = Router(net.state()).rib["r1"]
    assert any(str(r.net) == "10.3.0.0/24" and r.src == "bgp" and r.distance == 20 for r in rib)


def test_session_needs_the_other_side_configured():
    nodes, links = two_as()
    nodes[3]["bgp"]["neighbors"] = []
    assert not build(nodes, links).state().probe("h1", "h2").ok
    assert "BGP-ONE-SIDED" in codes(nodes, links)


def test_wrong_remote_as_keeps_the_session_down():
    nodes, links = two_as(r1={"neighbors": [{"peer": "10.2.0.2", "remote_as": 65099}]})
    assert not build(nodes, links).state().probe("h1", "h2").ok
    assert "BGP-ASN-MISMATCH" in codes(nodes, links)


def test_peer_address_that_nobody_owns_is_an_error():
    nodes, links = two_as(r1={"neighbors": [{"peer": "10.2.0.9", "remote_as": 65002}]})
    assert "BGP-PEER-DOWN" in codes(nodes, links)


def test_link_or_node_failure_withdraws_the_routes():
    net = build(*two_as())
    assert net.state().probe("h1", "h2").ok
    assert not net.state(failed_nodes=["r2"]).probe("h1", "h2").ok
    assert not net.state(failed_links=[net.links[1].id]).probe("h1", "h2").ok


def test_import_deny_refuses_a_prefix():
    nodes, links = two_as(r1={"neighbors": [{"peer": "10.2.0.2", "remote_as": 65002, "import_deny": ["10.3.0.0/16"]}]})
    v = build(nodes, links).state().probe("h1", "h2")
    assert not v.ok


def test_export_deny_hides_a_prefix():
    nodes, links = two_as(r2={"neighbors": [{"peer": "10.2.0.1", "remote_as": 65001, "export_deny": ["10.3.0.0/24"]}]})
    assert not build(nodes, links).state().probe("h1", "h2").ok


def test_network_not_in_the_rib_is_not_originated():
    nodes, links = two_as(r2={"networks": ["10.77.0.0/24"]})
    assert "BGP-NET-NOT-IN-RIB" in codes(nodes, links)
    assert not build(nodes, links).state().probe("h1", "h2").ok


def test_default_originate_gives_a_default_route():
    nodes, links = two_as(r2={"networks": [], "neighbors": [{"peer": "10.2.0.1", "remote_as": 65001, "default_originate": True}]})
    rib = Router(build(nodes, links).state()).rib["r1"]
    assert any(r.net.prefixlen == 0 and r.src == "bgp" for r in rib)


def test_same_asn_neighbor_is_rejected_because_ibgp_is_not_modelled():
    nodes, links = two_as(r1={"neighbors": [{"peer": "10.2.0.2", "remote_as": 65001}]})
    with pytest.raises(Exception, match="iBGP"):
        from_dict({"nodes": nodes, "links": links})


def transit_triangle(rel):
    """P1(AS65010) -- C(AS65001) -- P2(AS65020). P1 owns 10.50.0.0/24. C is the multi-homed customer in the middle."""
    def nb(peer, asn, r):
        d = {"peer": peer, "remote_as": asn}
        if rel:
            d["relationship"] = r
        return d
    p1 = router("p1", [("a", "10.0.1.1/30"), ("lan", "10.50.0.1/24")],
                {"asn": 65010, "networks": ["10.50.0.0/24"], "neighbors": [{"peer": "10.0.1.2", "remote_as": 65001}]})
    c = router("c", [("a", "10.0.1.2/30"), ("b", "10.0.2.2/30")],
               {"asn": 65001, "neighbors": [nb("10.0.1.1", 65010, "provider"), nb("10.0.2.1", 65020, "provider")]})
    p2 = router("p2", [("a", "10.0.2.1/30")], {"asn": 65020, "neighbors": [{"peer": "10.0.2.2", "remote_as": 65001}]})
    nodes = [p1, c, p2, host("h50", "10.50.0.2/24", "10.50.0.1")]
    links = [{"a": "p1:a", "b": "c:a"}, {"a": "c:b", "b": "p2:a"}, {"a": "p1:lan", "b": "h50:e"}]
    return nodes, links


def test_without_relationships_a_multihomed_customer_leaks_transit():
    nodes, links = transit_triangle(rel=False)
    rib = Router(build(nodes, links).state()).rib["p2"]
    assert any(str(r.net) == "10.50.0.0/24" and r.src == "bgp" for r in rib), "P2 learned P1's prefix through the customer"
    assert "BGP-LEAK-RISK" in codes(nodes, links)


def test_provider_relationships_stop_the_leak():
    nodes, links = transit_triangle(rel=True)
    rib = Router(build(nodes, links).state()).rib["p2"]
    assert not any(str(r.net) == "10.50.0.0/24" for r in rib)
    assert "BGP-LEAK-RISK" not in codes(nodes, links)


def test_shortest_as_path_wins():
    """A -- B -- C and A -- C: A prefers the one-hop path to C's prefix."""
    def r(name, ifs, asn, nets, nbs):
        return router(name, ifs, {"asn": asn, "networks": nets, "neighbors": nbs})
    a = r("a", [("ab", "10.0.1.1/30"), ("ac", "10.0.3.1/30")], 65001, [],
          [{"peer": "10.0.1.2", "remote_as": 65002}, {"peer": "10.0.3.2", "remote_as": 65003}])
    b = r("b", [("ba", "10.0.1.2/30"), ("bc", "10.0.2.1/30")], 65002, [],
          [{"peer": "10.0.1.1", "remote_as": 65001}, {"peer": "10.0.2.2", "remote_as": 65003}])
    c = r("c", [("cb", "10.0.2.2/30"), ("ca", "10.0.3.2/30"), ("lan", "10.9.0.1/24")], 65003, ["10.9.0.0/24"],
          [{"peer": "10.0.2.1", "remote_as": 65002}, {"peer": "10.0.3.1", "remote_as": 65001}])
    nodes = [a, b, c, host("hc", "10.9.0.2/24", "10.9.0.1")]
    links = [{"a": "a:ab", "b": "b:ba"}, {"a": "b:bc", "b": "c:cb"}, {"a": "a:ac", "b": "c:ca"}, {"a": "c:lan", "b": "hc:e"}]
    rib = Router(build(nodes, links).state()).rib["a"]
    best = [x for x in rib if str(x.net) == "10.9.0.0/24"]
    assert best and best[0].via == "10.0.3.2" and best[0].metric == 1
    # cut the direct a--c link: the two-AS path via b takes over
    net = build(nodes, links)
    cut = net.state(failed_links=[net.links[2].id])
    rib2 = Router(cut).rib["a"]
    alt = [x for x in rib2 if str(x.net) == "10.9.0.0/24"]
    assert alt and alt[0].via == "10.0.1.2" and alt[0].metric == 2
