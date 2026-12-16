"""OSPF external metric on redistributed routes: it adds to the SPF distance and can steer path choice."""
from conftest import build
from test_bgp import host, router
from test_redistribute import topo
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def metric(net, node, pfx):
    return next(r.metric for r in Router(net.state()).rib[node] if str(r.net) == pfx and r.src == "ospf")


def with_metric(m, typ=None):
    nodes, links = topo(edge_ospf_redis=["bgp"])
    edge = next(n for n in nodes if n["name"] == "edge")
    if m is not None:
        edge["ospf"]["redistribute_metric"] = m
    if typ:
        edge["ospf"]["redistribute_metric_type"] = typ
    return build(nodes, links)


def test_default_external_metric_is_20_and_type_e2_ignores_the_spf_cost():
    # E2 (the default): the table shows the external metric alone; the cost to the edge (10) only breaks ties
    assert metric(with_metric(None), "core", "10.9.0.0/24") == 20
    assert metric(with_metric(100), "core", "10.9.0.0/24") == 100


def test_type_e1_adds_the_spf_cost_to_the_external_metric():
    # core -> edge is one hop (10), so E1 shows 10 + 20 and 10 + 100
    assert metric(with_metric(None, "e1"), "core", "10.9.0.0/24") == 30
    assert metric(with_metric(100, "e1"), "core", "10.9.0.0/24") == 110


def test_lower_external_metric_wins_between_two_redistributors():
    # two edges redistribute the same BGP prefix into OSPF; the one with the smaller metric is chosen
    core = router("core", [("lan", "10.1.0.1/24"), ("u1", "10.0.1.1/30"), ("u2", "10.0.2.1/30")])
    core["ospf"] = {}

    def edge(name, i, wan_a, wan_b, m):
        e = router(name, [("down", f"10.0.{i}.2/30"), ("wan", wan_a)],
                   {"asn": 65001, "networks": [], "neighbors": [{"peer": wan_b, "remote_as": 65002}]})
        e["ospf"] = {"networks": [f"10.0.{i}.0/30"], "redistribute": ["bgp"], "redistribute_metric": m}
        return e
    e1 = edge("e1", 1, "10.2.1.1/30", "10.2.1.2", 50)
    e2 = edge("e2", 2, "10.2.2.1/30", "10.2.2.2", 5)
    isp = router("isp", [("w1", "10.2.1.2/30"), ("w2", "10.2.2.2/30"), ("lan", "10.9.0.1/24")],
                 {"asn": 65002, "networks": ["10.9.0.0/24"], "neighbors": [
                     {"peer": "10.2.1.1", "remote_as": 65001}, {"peer": "10.2.2.1", "remote_as": 65001}]})
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.9.0.2/24", "10.9.0.1"), core, e1, e2, isp]
    links = [{"a": "h1:e", "b": "core:lan"}, {"a": "core:u1", "b": "e1:down"}, {"a": "core:u2", "b": "e2:down"},
             {"a": "e1:wan", "b": "isp:w1"}, {"a": "e2:wan", "b": "isp:w2"}, {"a": "isp:lan", "b": "h2:e"}]
    net = build(nodes, links)
    vias = {r.via for r in Router(net.state()).rib["core"] if str(r.net) == "10.9.0.0/24" and r.src == "ospf"}
    assert vias == {"10.0.2.2"}


def test_native_config_carries_a_non_default_metric():
    nodes, links = topo(edge_ospf_redis=["bgp"])
    next(n for n in nodes if n["name"] == "edge")["ospf"]["redistribute_metric"] = 100
    topo_ = from_dict({"nodes": nodes, "links": links})
    for vendor in ("vyos", "linux"):
        cfg = generate(topo_, "edge", vendor)
        assert "redistribute bgp metric 100" in str(cfg.__dict__), vendor
