"""Routing batch 2: loopback interfaces and loopback BGP sessions, route-reflector clusters, OSPF tags carried through the protocol, NSSA areas,
and the generated config for them."""
import copy

import pytest
from pydantic import ValidationError

from conftest import build
from test_bgp import host, router
from topolab import cfgcheck, nativecfg
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.model import Interface, Ospf
from topolab.routing import Router


def rib(net, node, **fail):
    return Router(net.state(**fail)).rib[node]


def prefixes(net, node, src=None):
    return {str(r.net) for r in rib(net, node) if src is None or r.src == src}


# ---------------------------------------------------------------- loopback interfaces and loopback BGP
def lo_pair(ibgp_src=True, ospf=True, remote_as=65001, asn2=65001, multihop=False):
    def nb(peer, ras, src):
        d = {"peer": peer, "remote_as": ras}
        if src:
            d["update_source"] = "lo0"
        if multihop:
            d["multihop"] = True
        return d
    r1 = router("r1", [("lo0", "1.1.1.1/32"), ("a", "10.0.0.1/30"), ("lan", "10.1.0.1/24")],
                {"asn": 65001, "networks": ["10.1.0.0/24"], "neighbors": [nb("2.2.2.2", remote_as, ibgp_src)]}, **({"ospf": {}} if ospf else {}))
    r2 = router("r2", [("lo0", "2.2.2.2/32"), ("a", "10.0.0.2/30"), ("lan", "10.2.0.1/24")],
                {"asn": asn2, "networks": ["10.2.0.0/24"], "neighbors": [nb("1.1.1.1", 65001, ibgp_src)]}, **({"ospf": {}} if ospf else {}))
    for r in (r1, r2):
        r["interfaces"][0]["type"] = "loopback"
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.2.0.2/24", "10.2.0.1"), r1, r2]
    links = [{"a": "r1:a", "b": "r2:a"}, {"a": "h1:e", "b": "r1:lan"}, {"a": "h2:e", "b": "r2:lan"}]
    return nodes, links


def test_loopback_interface_is_a_connected_route_and_goes_into_ospf():
    net = build(*lo_pair())
    assert "1.1.1.1/32" in prefixes(net, "r1", "connected")
    assert "1.1.1.1/32" in prefixes(net, "r2", "ospf")


def test_ibgp_session_between_loopbacks_comes_up_over_ospf():
    net = build(*lo_pair())
    rt = Router(net.state())
    assert rt.bgp_sessions["r1"] == [("r2", "2.2.2.2")]
    bgp = [r for r in rt.rib["r1"] if r.src == "bgp"]
    assert [str(r.net) for r in bgp] == ["10.2.0.0/24"] and bgp[0].via == "2.2.2.2"
    assert net.state().probe("h1", "h2").ok                      # forwarding follows the recursive next hop


def test_loopback_session_needs_update_source_and_a_route():
    assert not Router(build(*lo_pair(ibgp_src=False)).state()).bgp_sessions["r1"]
    assert not Router(build(*lo_pair(ospf=False)).state()).bgp_sessions["r1"]            # loopbacks not reachable
    assert "BGP-LOOPBACK-DOWN" in {d.code for d in validate(from_dict({"nodes": lo_pair(ibgp_src=False)[0], "links": lo_pair()[1]}))}


def test_ebgp_between_loopbacks_needs_multihop():
    nodes, links = lo_pair(asn2=65002)
    nodes[2]["bgp"]["neighbors"][0]["remote_as"] = 65002
    nodes[3]["bgp"]["asn"] = 65002
    assert not Router(build(nodes, links).state()).bgp_sessions["r1"]
    assert "BGP-MULTIHOP" in {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}
    nodes, links = lo_pair(asn2=65002, multihop=True)
    nodes[2]["bgp"]["neighbors"][0]["remote_as"] = 65002
    nodes[3]["bgp"]["asn"] = 65002
    assert Router(build(nodes, links).state()).bgp_sessions["r1"]


def test_loopback_survives_link_failure_but_session_follows_the_route():
    net = build(*lo_pair())
    assert prefixes(net, "r1", "connected") >= {"1.1.1.1/32"}
    assert not Router(net.state(failed_links=["L1"])).bgp_sessions["r1"]


def test_loopback_interface_model_rules():
    with pytest.raises(ValidationError):
        Interface(name="lo0", type="loopback", addresses=["1.1.1.1/32"], vips=["1.1.1.2"])
    with pytest.raises(ValidationError):
        Interface(name="lo0", type="loopback", mode="access", vlan=5)
    assert Interface(name="lo0", type="loopback", addresses=["1.1.1.1/32"]).type == "loopback"


# ---------------------------------------------------------------- route-reflector clusters
def rr_net(cid1=None, cid2=None, mutual_clients=False):
    """c1 originates 10.1.0.0/24; rr1 and rr2 reflect it to c2. Optionally rr1 and rr2 are (wrongly) clients of each other."""
    def nbr(peer, client=False):
        return {"peer": peer, "remote_as": 65000, **({"route_reflector_client": True} if client else {})}
    c1 = router("c1", [("lan", "10.1.0.1/24"), ("r1", "10.0.1.1/30"), ("r2", "10.0.2.1/30")],
                {"asn": 65000, "networks": ["10.1.0.0/24"], "neighbors": [nbr("10.0.1.2"), nbr("10.0.2.2")]})
    c2 = router("c2", [("r1", "10.0.3.1/30"), ("r2", "10.0.4.1/30")], {"asn": 65000, "neighbors": [nbr("10.0.3.2"), nbr("10.0.4.2")]})
    rr1 = router("rr1", [("c1", "10.0.1.2/30"), ("c2", "10.0.3.2/30"), ("rr", "10.0.5.1/30")],
                 {"asn": 65000, "neighbors": [nbr("10.0.1.1", True), nbr("10.0.3.1", True), nbr("10.0.5.2", mutual_clients)],
                  **({"cluster_id": cid1} if cid1 else {})})
    rr2 = router("rr2", [("c1", "10.0.2.2/30"), ("c2", "10.0.4.2/30"), ("rr", "10.0.5.2/30")],
                 {"asn": 65000, "neighbors": [nbr("10.0.2.1", True), nbr("10.0.4.1", True), nbr("10.0.5.1", mutual_clients)],
                  **({"cluster_id": cid2} if cid2 else {})})
    links = [{"a": "c1:r1", "b": "rr1:c1"}, {"a": "c1:r2", "b": "rr2:c1"}, {"a": "c2:r1", "b": "rr1:c2"}, {"a": "c2:r2", "b": "rr2:c2"}, {"a": "rr1:rr", "b": "rr2:rr"}]
    return [c1, c2, rr1, rr2, host("h1", "10.1.0.2/24", "10.1.0.1")], links + [{"a": "h1:e", "b": "c1:lan"}]


def test_two_reflectors_in_one_cluster_still_deliver_the_route_to_dual_homed_clients():
    net = build(*rr_net(cid1="1.1.1.1", cid2="1.1.1.1"))
    assert "10.1.0.0/24" in prefixes(net, "c2", "bgp")


def test_reflectors_in_different_clusters_peering_as_non_clients_also_deliver():
    assert "10.1.0.0/24" in prefixes(build(*rr_net()), "c2", "bgp")


def ring_net():
    """c1 (originates 10.1.0.0/24) is a client of rr1; rr1 reflects to rr2, rr2 to rr3, rr3 back to rr1: a reflection loop."""
    def nb(peer, client=False):
        return {"peer": peer, "remote_as": 65000, **({"route_reflector_client": True} if client else {})}
    c1 = router("c1", [("lan", "10.1.0.1/24"), ("r", "10.200.1.1/30")], {"asn": 65000, "networks": ["10.1.0.0/24"], "neighbors": [nb("10.200.1.2")]})
    rr1 = router("rr1", [("c", "10.200.1.2/30"), ("n", "10.0.2.1/30"), ("p", "10.0.4.2/30")],
                 {"asn": 65000, "neighbors": [nb("10.200.1.1", True), nb("10.0.2.2", True), nb("10.0.4.1")]})
    rr2 = router("rr2", [("p", "10.0.2.2/30"), ("n", "10.0.3.1/30")], {"asn": 65000, "neighbors": [nb("10.0.2.1"), nb("10.0.3.2", True)]})
    rr3 = router("rr3", [("p", "10.0.3.2/30"), ("n", "10.0.4.1/30")], {"asn": 65000, "neighbors": [nb("10.0.3.1"), nb("10.0.4.2", True)]})
    links = [{"a": "c1:r", "b": "rr1:c"}, {"a": "rr1:n", "b": "rr2:p"}, {"a": "rr2:n", "b": "rr3:p"}, {"a": "rr3:n", "b": "rr1:p"}, {"a": "h1:e", "b": "c1:lan"}]
    return [c1, rr1, rr2, rr3, host("h1", "10.1.0.2/24", "10.1.0.1")], links


def test_a_reflection_loop_is_not_used_instead_of_the_direct_route():
    """The copy that comes round the ring has a lower next-hop address than the direct one, so without the cluster list rr1 would prefer it and loop."""
    net = build(*ring_net())
    rr1 = [r for r in rib(net, "rr1") if r.src == "bgp" and str(r.net) == "10.1.0.0/24"]
    assert [r.via for r in rr1] == ["10.200.1.1"]
    assert net.state().probe("rr1", "h1").ok
    dead = Router(net.state(failed_nodes=["c1"]))
    for n in ("rr1", "rr2", "rr3"):
        assert not any(r.src == "bgp" and str(r.net) == "10.1.0.0/24" for r in dead.rib[n]), n


def test_cluster_id_without_clients_is_flagged():
    nodes, links = rr_net(cid1="9.9.9.9")
    nodes[2]["bgp"]["neighbors"] = [{"peer": "10.0.5.2", "remote_as": 65000}]
    assert "BGP-CLUSTER-NO-RR" in {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}


# ---------------------------------------------------------------- OSPF tags through the protocol
def tag_net(tag_on_static=7, stamp=None, deny_on_c=None):
    """a (static route, tagged) --OSPF-- b --OSPF-- c; c redistributes OSPF into BGP towards d, optionally refusing the tag."""
    a = router("a", [("b", "10.0.1.1/30")], ospf={"redistribute": ["static"], **({"redistribute_tag": stamp} if stamp is not None else {})},
               routes=[{"prefix": "192.168.7.0/24", "discard": True, **({"tag": tag_on_static} if tag_on_static is not None else {})}])
    b = router("b", [("a", "10.0.1.2/30"), ("c", "10.0.2.1/30")], ospf={})
    c = router("c", [("b", "10.0.2.2/30"), ("d", "10.0.3.1/30")], ospf={"redistribute": []},
               bgp={"asn": 65001, "redistribute": ["ospf"], **({"redistribute_deny_tags": deny_on_c} if deny_on_c else {}),
                    "neighbors": [{"peer": "10.0.3.2", "remote_as": 65002}]})
    d = router("d", [("c", "10.0.3.2/30")], bgp={"asn": 65002, "neighbors": [{"peer": "10.0.3.1", "remote_as": 65001}]})
    links = [{"a": "a:b", "b": "b:a"}, {"a": "b:c", "b": "c:b"}, {"a": "c:d", "b": "d:c"}]
    return [a, b, c, d], links


def test_an_ospf_external_route_carries_the_static_routes_tag():
    r = next(x for x in rib(build(*tag_net()), "c") if str(x.net) == "192.168.7.0/24")
    assert r.src == "ospf" and r.tag == 7


def test_redistribute_tag_stamps_externals_and_overrides_the_static_tag():
    r = next(x for x in rib(build(*tag_net(stamp=42)), "c") if str(x.net) == "192.168.7.0/24")
    assert r.tag == 42


def test_an_ospf_tag_can_be_refused_when_redistributing_into_bgp():
    assert "192.168.7.0/24" in prefixes(build(*tag_net()), "d", "bgp")
    assert "192.168.7.0/24" not in prefixes(build(*tag_net(deny_on_c=[7])), "d", "bgp")
    assert "192.168.7.0/24" in prefixes(build(*tag_net(deny_on_c=[8])), "d", "bgp")


def test_untagged_routes_are_not_filtered_by_tag():
    assert "192.168.7.0/24" in prefixes(build(*tag_net(tag_on_static=None, deny_on_c=[7])), "d", "bgp")


# ---------------------------------------------------------------- NSSA
def nssa_net(nssa_on_inner=True, default=False, nssa_on_abr=True):
    core = router("core", [("a", "10.0.0.1/30")], ospf={"redistribute": ["static"]}, routes=[{"prefix": "172.31.0.0/16", "discard": True}])
    abr = router("abr", [("c", "10.0.0.2/30"), ("i", "10.1.0.1/30")],
                 ospf={"areas": [{"id": "0", "networks": ["10.0.0.0/30"]}, {"id": "1", "networks": ["10.1.0.0/30"]}],
                       **({"nssa_areas": ["1"], "nssa_default_originate": default} if nssa_on_abr else {})})
    inner = router("inner", [("a", "10.1.0.2/30")], ospf={"area": "1", "redistribute": ["static"], **({"nssa_areas": ["1"]} if nssa_on_inner else {})},
                   routes=[{"prefix": "192.168.50.0/24", "discard": True}])
    return [core, abr, inner], [{"a": "core:a", "b": "abr:c"}, {"a": "abr:i", "b": "inner:a"}]


def test_an_nssa_external_is_visible_in_the_backbone():
    r = next(x for x in rib(build(*nssa_net()), "core") if str(x.net) == "192.168.50.0/24")
    assert r.src == "ospf" and r.kind == "external"


def test_a_backbone_external_does_not_enter_the_nssa():
    assert "172.31.0.0/16" not in prefixes(build(*nssa_net()), "inner", "ospf")
    assert "172.31.0.0/16" in prefixes(build(*nssa_net()), "abr", "ospf")                 # the ABR is also in area 0, so it knows it


def test_nssa_default_originate_gives_the_area_a_default():
    assert "0.0.0.0/0" not in prefixes(build(*nssa_net(default=False)), "inner", "ospf")
    assert "0.0.0.0/0" in prefixes(build(*nssa_net(default=True)), "inner", "ospf")


def test_nssa_mismatch_stops_the_adjacency():
    net = build(*nssa_net(nssa_on_inner=False))
    assert "192.168.50.0/24" not in prefixes(net, "core", "ospf")
    nodes, links = nssa_net(nssa_on_inner=False)
    assert "OSPF-STUB-MISMATCH" in {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}


def test_nssa_with_no_default_is_noted():
    nodes, links = nssa_net(default=False)
    assert "OSPF-NSSA-NO-DEFAULT" in {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}
    nodes, links = nssa_net(default=True)
    assert "OSPF-NSSA-NO-DEFAULT" not in {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}


def test_nssa_model_rules():
    with pytest.raises(ValidationError):
        Ospf(nssa_areas=["0"])
    with pytest.raises(ValidationError):
        Ospf(stub_areas=["1"], nssa_areas=["1"])
    assert Ospf(nssa_areas=["1"]).nssa_areas == ["1"]


# ---------------------------------------------------------------- generated config
def cfg(nodes, links, node, vendor):
    return nativecfg.generate(build(nodes, links).t, node, vendor).text()


def test_config_for_loopback_peering():
    nodes, links = lo_pair()
    v = cfg(nodes, links, "r1", "vyos")
    assert "set interfaces loopback lo address 1.1.1.1/32" in v and "neighbor 2.2.2.2 update-source lo" in v
    assert "router-id 1.1.1.1" in v                                    # the loopback is the router id
    f = cfg(nodes, links, "r1", "linux")
    assert "ip addr add 1.1.1.1/32 dev lo" in f and "neighbor 2.2.2.2 update-source lo" in f
    r = cfg(nodes, links, "r1", "routeros")
    assert "/interface bridge add name=lo0" in r and "local.address=1.1.1.1" in r
    assert "Virtual IPs" in cfg(nodes, links, "r1", "pfsense")


def test_config_for_clusters_nssa_and_tags():
    nodes, links = rr_net(cid1="1.1.1.1", cid2="1.1.1.1")
    assert "bgp cluster-id 1.1.1.1" in cfg(nodes, links, "rr1", "linux")
    assert "parameters cluster-id 1.1.1.1" in cfg(nodes, links, "rr1", "vyos")
    nodes, links = nssa_net(default=True)
    assert "area 1 nssa default-information-originate" in cfg(nodes, links, "abr", "linux")
    assert "area 1 area-type nssa" in cfg(nodes, links, "abr", "vyos")
    nodes, links = tag_net(stamp=42)
    f = cfg(nodes, links, "a", "linux")
    assert "set tag 42" in f and "redistribute static route-map REDIS-OSPF" in f
    assert "set policy route-map REDIS-OSPF rule 10 set tag 42" in cfg(nodes, links, "a", "vyos")


def test_generated_config_stays_self_consistent_for_the_new_features():
    for nodes, links in (lo_pair(), rr_net(cid1="1.1.1.1"), nssa_net(default=True), tag_net(stamp=42)):
        t = build(nodes, links).t
        for c in nativecfg.generate_all(t):
            assert not [p for p in cfgcheck.check(c) if p[0] == "error"], (c.node, cfgcheck.check(c))


def test_no_firewall_section_repeats_the_previous_section(tmp_path):
    """Regression: a router with BGP/OSPF and no ACL used to repeat that section's lines under 'firewall' (VyOS and RouterOS)."""
    for vendor in ("vyos", "routeros"):
        nodes, links = lo_pair()
        t = build(nodes, links).t
        c = nativecfg.generate(t, "r1", vendor)
        lines = [l for _, ls in c.sections for l in ls]
        assert len(lines) == len(set(lines)), vendor


# ---------------------------------------------------------------- the shipped example
def test_ibgp_loopback_example_is_clean_and_forwards_over_bgp():
    from pathlib import Path
    from topolab.loader import load
    from topolab.net import Net
    t = load(Path(__file__).parent.parent / "examples" / "ibgp-loopback.topology.yaml")
    assert not [d for d in validate(t) if d.level != "info"]
    net = Net(t)
    v = net.state().probe("pc1", "pc2")
    assert v.ok and v.path == ["pc1", "edge1", "rr", "edge2", "pc2"]
    assert next(r for r in Router(net.state()).rib["edge1"] if str(r.net) == "10.20.0.0/24").src == "bgp"
    assert not net.state(failed_links=["L1"]).probe("pc1", "pc2").ok          # the loopback session dies with the IGP path
    assert "192.0.2.0/24" in {str(r.net) for r in Router(net.state()).rib["edge1"] if r.tag == 100}      # the NSSA external carries its tag
