"""BGP-lite: eBGP sessions, path-vector propagation, filters, relationships and the design diagnostics."""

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


def dual_homed(pref_a=100, pref_b=100, prepend_a=0, prepend_b=0):
    """Customer C (AS65001, owns 10.1.0.0/24) with providers PA (65010) and PB (65020), both connected to UP (65030),
    which owns the server prefix 10.9.0.0/24. C chooses which provider to use towards the server."""
    c = router("c", [("lan", "10.1.0.1/24"), ("a", "10.0.1.2/30"), ("b", "10.0.2.2/30")],
               {"asn": 65001, "networks": ["10.1.0.0/24"],
                "neighbors": [{"peer": "10.0.1.1", "remote_as": 65010, "local_pref": pref_a, "prepend": prepend_a},
                              {"peer": "10.0.2.1", "remote_as": 65020, "local_pref": pref_b, "prepend": prepend_b}]})
    pa = router("pa", [("c", "10.0.1.1/30"), ("x", "10.0.3.1/30")],
                {"asn": 65010, "neighbors": [{"peer": "10.0.1.2", "remote_as": 65001}, {"peer": "10.0.3.2", "remote_as": 65030}]})
    pb = router("pb", [("c", "10.0.2.1/30"), ("x", "10.0.4.1/30")],
                {"asn": 65020, "neighbors": [{"peer": "10.0.2.2", "remote_as": 65001}, {"peer": "10.0.4.2", "remote_as": 65030}]})
    up = router("up", [("a", "10.0.3.2/30"), ("b", "10.0.4.2/30"), ("lan", "10.9.0.1/24")],
                {"asn": 65030, "networks": ["10.9.0.0/24"],
                 "neighbors": [{"peer": "10.0.3.1", "remote_as": 65010}, {"peer": "10.0.4.1", "remote_as": 65020}]})
    nodes = [c, pa, pb, up, host("srv", "10.9.0.2/24", "10.9.0.1"), host("cust", "10.1.0.2/24", "10.1.0.1")]
    links = [{"a": "c:lan", "b": "cust:e"}, {"a": "c:a", "b": "pa:c"}, {"a": "c:b", "b": "pb:c"}, {"a": "pa:x", "b": "up:a"}, {"a": "pb:x", "b": "up:b"}, {"a": "up:lan", "b": "srv:e"}]
    return nodes, links


def best_via(nodes, links, node="c", pfx="10.9.0.0/24"):
    rib = Router(build(nodes, links).state()).rib[node]
    return next(r.via for r in rib if str(r.net) == pfx and r.src == "bgp")


def test_equal_paths_tie_break_on_the_lowest_neighbor_address():
    assert best_via(*dual_homed()) == "10.0.1.1"


def test_local_pref_overrides_the_tie_break_and_path_length():
    assert best_via(*dual_homed(pref_b=200)) == "10.0.2.1"


def test_local_pref_beats_a_shorter_path():
    nodes, links = dual_homed(pref_a=200)
    nodes[1]["bgp"]["neighbors"][1]["prepend"] = 3         # PA prepends towards UP, so the path via PA is much longer
    assert best_via(nodes, links) == "10.0.1.1"            # still PA: local-pref is checked first


def test_prepend_makes_a_path_less_attractive():
    nodes, links = dual_homed()
    nodes[3]["bgp"]["neighbors"][0]["prepend"] = 2         # UP prepends towards PA
    assert best_via(nodes, links) == "10.0.2.1"            # C now prefers PB


def test_prepend_on_the_customer_steers_the_providers_return_traffic():
    nodes, links = dual_homed(prepend_a=3)
    rib = Router(build(nodes, links).state()).rib["up"]
    via = next(r.via for r in rib if str(r.net) == "10.1.0.0/24" and r.src == "bgp")
    assert via == "10.0.4.1"                               # UP goes back through PB, because C's announcement to PA is long


def test_bgp_multihome_example():
    from pathlib import Path

    import jsonschema
    import yaml

    from topolab.loader import load
    from topolab.model import json_schema
    from topolab.net import Net
    from topolab.reach import run_scenarios

    f = Path(__file__).parent.parent / "examples" / "bgp-multihome.topology.yaml"
    jsonschema.validate(yaml.safe_load(f.read_text()), json_schema())
    t = load(f)
    assert [str(d) for d in validate(t) if d.level != "info"] == []
    net = Net(t)
    assert net.state().probe("pc", "web").path == ["pc", "site-gw", "isp-a", "transit", "web"]       # local-pref: ISP A is primary
    assert net.state().probe("web", "pc").path == ["web", "transit", "isp-a", "site-gw", "pc"]       # prepending: the return path agrees
    assert net.state(failed_nodes=["isp-a"]).probe("pc", "web").path == ["pc", "site-gw", "isp-b", "transit", "web"]
    assert all(r.passed for r in run_scenarios(net))


def ibgp_chain(mesh=False):
    """h1 - a - b - c - ext - hx.  a, b, c are AS65001 (iBGP); c has the eBGP session to ext (AS65002) and ext owns 10.9.0.0/24."""
    def nb(peer, asn):
        return {"peer": peer, "remote_as": asn}
    a = router("a", [("lan", "10.1.0.1/24"), ("ab", "10.0.1.1/30")] + ([("ac", "10.0.9.1/30")] if mesh else []),
               {"asn": 65001, "networks": ["10.1.0.0/24"],
                "neighbors": [nb("10.0.1.2", 65001)] + ([nb("10.0.9.2", 65001)] if mesh else [])})
    b = router("b", [("ba", "10.0.1.2/30"), ("bc", "10.0.2.1/30")], {"asn": 65001, "neighbors": [nb("10.0.1.1", 65001), nb("10.0.2.2", 65001)]})
    c = router("c", [("cb", "10.0.2.2/30"), ("ce", "10.0.3.1/30")] + ([("ca", "10.0.9.2/30")] if mesh else []),
               {"asn": 65001, "neighbors": [nb("10.0.2.1", 65001), nb("10.0.3.2", 65002)] + ([nb("10.0.9.1", 65001)] if mesh else [])})
    ext = router("ext", [("ec", "10.0.3.2/30"), ("lan", "10.9.0.1/24")],
                 {"asn": 65002, "networks": ["10.9.0.0/24"], "neighbors": [nb("10.0.3.1", 65001)]})
    nodes = [a, b, c, ext, host("h1", "10.1.0.2/24", "10.1.0.1"), host("hx", "10.9.0.2/24", "10.9.0.1")]
    links = [{"a": "h1:e", "b": "a:lan"}, {"a": "a:ab", "b": "b:ba"}, {"a": "b:bc", "b": "c:cb"}, {"a": "c:ce", "b": "ext:ec"}, {"a": "ext:lan", "b": "hx:e"}]
    if mesh:
        links.append({"a": "a:ac", "b": "c:ca"})
    return nodes, links


def test_ibgp_carries_an_external_route_to_the_border_router_next_door():
    nodes, links = ibgp_chain()
    rib = Router(build(nodes, links).state()).rib["b"]
    r = next(x for x in rib if str(x.net) == "10.9.0.0/24")
    assert r.src == "bgp" and r.distance == 200 and r.via == "10.0.2.2"
    rib_c = Router(build(nodes, links).state()).rib["c"]
    assert next(x for x in rib_c if str(x.net) == "10.9.0.0/24").distance == 20          # eBGP stays at 20


def test_ibgp_does_not_readvertise_so_a_partial_mesh_leaves_a_router_blind():
    nodes, links = ibgp_chain(mesh=False)
    net = build(nodes, links)
    assert not any(str(x.net) == "10.9.0.0/24" for x in Router(net.state()).rib["a"])
    assert not net.state().probe("h1", "hx").ok
    assert "BGP-IBGP-NOT-FULL-MESH" in codes(nodes, links)


def test_full_mesh_fixes_it():
    nodes, links = ibgp_chain(mesh=True)
    net = build(nodes, links)
    v = net.state().probe("h1", "hx")
    assert v.ok and v.path[:3] == ["h1", "a", "c"]
    assert "BGP-IBGP-NOT-FULL-MESH" not in codes(nodes, links)


def test_as_path_is_not_extended_inside_the_as():
    nodes, links = ibgp_chain(mesh=True)
    best = Router(build(nodes, links).state()).bgp_best["a"]
    path = next(v[0] for p, v in best.items() if str(p) == "10.9.0.0/24")
    assert path == (65002,)


def with_reflector(nodes, clients=("10.0.1.1", "10.0.2.2")):
    for nb in next(n for n in nodes if n["name"] == "b")["bgp"]["neighbors"]:
        nb["route_reflector_client"] = nb["peer"] in clients
    return nodes


def test_route_reflector_replaces_the_full_mesh():
    nodes, links = ibgp_chain(mesh=False)                 # a - b - c, no a-c session
    with_reflector(nodes)                                 # b reflects between its clients a and c
    net = build(nodes, links)
    v = net.state().probe("h1", "hx")
    assert v.ok and v.path == ["h1", "a", "b", "c", "ext", "hx"]
    assert net.state().probe("hx", "h1").ok
    assert "BGP-IBGP-NOT-FULL-MESH" not in codes(nodes, links)


def test_one_client_is_enough_but_no_client_is_not():
    nodes, links = ibgp_chain(mesh=False)
    with_reflector(nodes, clients=("10.0.1.1",))           # only a is a client; c is an ordinary iBGP peer of b
    assert build(nodes, links).state().probe("h1", "hx").ok
    assert "BGP-IBGP-NOT-FULL-MESH" not in codes(nodes, links)
    nodes, links = ibgp_chain(mesh=False)
    with_reflector(nodes, clients=())
    assert not build(nodes, links).state().probe("h1", "hx").ok
    assert "BGP-IBGP-NOT-FULL-MESH" in codes(nodes, links)


def test_reflection_keeps_the_as_path_and_does_not_loop_back():
    nodes, links = ibgp_chain(mesh=False)
    with_reflector(nodes)
    best = Router(build(nodes, links).state()).bgp_best
    assert next(v[0] for p, v in best["a"].items() if str(p) == "10.9.0.0/24") == (65002,)
    assert next(v[3] for p, v in best["c"].items() if str(p) == "10.1.0.0/24") == "b"        # learned from the reflector


def test_reflector_client_on_an_ebgp_neighbour_is_flagged():
    nodes, links = two_as()
    for n in nodes:
        if n.get("bgp"):
            n["bgp"]["neighbors"][0]["route_reflector_client"] = True
    assert "BGP-RR-EBGP" in codes(nodes, links)
    nodes, links = two_as()
    assert "BGP-RR-EBGP" not in codes(nodes, links)


def test_a_real_reflector_setup_raises_no_rr_ebgp_warning():
    nodes, links = ibgp_chain(mesh=False)
    with_reflector(nodes)
    assert "BGP-RR-EBGP" not in codes(nodes, links)
