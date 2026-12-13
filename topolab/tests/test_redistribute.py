"""Redistribution between OSPF, BGP, connected and static routes."""
from conftest import build
from test_bgp import host, router
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.routing import Router


def topo(edge_ospf_redis=(), edge_bgp_redis=(), core_ospf=True):
    """h1 - core(OSPF) -- edge(OSPF + BGP, AS65001) -- isp(AS65002) - h2.  core has LAN 10.1.0.0/24, isp has LAN 10.9.0.0/24."""
    core = router("core", [("lan", "10.1.0.1/24"), ("up", "10.0.0.1/30")])
    core["ospf"] = {"networks": ["10.1.0.0/24", "10.0.0.0/30"]}
    edge = router("edge", [("down", "10.0.0.2/30"), ("wan", "10.2.0.1/30")],
                  {"asn": 65001, "networks": [], "neighbors": [{"peer": "10.2.0.2", "remote_as": 65002}],
                   "redistribute": list(edge_bgp_redis)})
    edge["ospf"] = {"networks": ["10.0.0.0/30"], "redistribute": list(edge_ospf_redis)}
    isp = router("isp", [("wan", "10.2.0.2/30"), ("lan", "10.9.0.1/24")],
                 {"asn": 65002, "networks": ["10.9.0.0/24"], "neighbors": [{"peer": "10.2.0.1", "remote_as": 65001}]})
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.9.0.2/24", "10.9.0.1"), core, edge, isp]
    links = [{"a": "h1:e", "b": "core:lan"}, {"a": "core:up", "b": "edge:down"}, {"a": "edge:wan", "b": "isp:wan"}, {"a": "isp:lan", "b": "h2:e"}]
    return nodes, links


def nets(net, node, src):
    return {str(r.net) for r in Router(net.state()).rib[node] if r.src == src}


def test_without_redistribution_the_protocols_stay_apart():
    net = build(*topo())
    assert "10.9.0.0/24" not in nets(net, "core", "ospf")
    assert "10.1.0.0/24" not in nets(net, "isp", "bgp")


def test_bgp_into_ospf_gives_the_core_the_isp_prefix():
    net = build(*topo(edge_ospf_redis=["bgp"]))
    assert "10.9.0.0/24" in nets(net, "core", "ospf")


def test_ospf_into_bgp_announces_the_core_lan_to_the_isp():
    net = build(*topo(edge_bgp_redis=["ospf"]))
    assert "10.1.0.0/24" in nets(net, "isp", "bgp")


def test_two_way_redistribution_gives_end_to_end_reachability():
    nodes, links = topo(edge_ospf_redis=["bgp"], edge_bgp_redis=["ospf"])
    net = build(nodes, links)
    v = net.state().probe("h1", "h2")
    assert v.ok, v
    assert v.path[0] == "h1" and v.path[-1] == "h2"
    assert net.state().probe("h2", "h1").ok
    codes = {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}
    assert "REDIST-LOOP" in codes


def test_connected_into_bgp():
    nodes, links = topo(edge_bgp_redis=["connected"])
    assert "10.0.0.0/30" in nets(build(nodes, links), "isp", "bgp")


def test_failing_the_edge_withdraws_everything():
    net = build(*topo(edge_ospf_redis=["bgp"], edge_bgp_redis=["ospf"]))
    assert not net.state(failed_nodes=["edge"]).probe("h1", "h2").ok


def test_redistributing_a_protocol_that_is_not_running_is_an_error():
    nodes, links = topo(edge_ospf_redis=["bgp"])
    nodes[3]["bgp"]["enabled"] = False
    codes = {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}
    assert "REDIST-NO-PROTOCOL" in codes


def test_redistribute_deny_keeps_a_prefix_out():
    nodes, links = topo(edge_ospf_redis=["bgp"])
    nodes[3]["ospf"]["redistribute_deny"] = ["10.9.0.0/16"]
    assert "10.9.0.0/24" not in nets(build(nodes, links), "core", "ospf")


def test_filters_on_both_sides_silence_the_loop_warning_and_still_converge():
    nodes, links = topo(edge_ospf_redis=["bgp"], edge_bgp_redis=["ospf"])
    nodes[3]["ospf"]["redistribute_deny"] = ["10.1.0.0/16"]      # never feed core's own prefixes back (illustrative)
    nodes[3]["bgp"]["redistribute_deny"] = ["10.9.0.0/16"]
    codes = {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}
    assert "REDIST-LOOP" not in codes
    net = build(nodes, links)
    assert "10.1.0.0/24" in nets(net, "isp", "bgp")             # ospf->bgp was not blocked (only bgp->ospf side blocks 10.1)
    assert "10.9.0.0/24" in nets(net, "core", "ospf")           # bgp->ospf is not blocked (only ospf->bgp blocks 10.9)
