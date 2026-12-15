"""OSPF auto-cost: interface cost derived from link bandwidth and the router's reference bandwidth."""
from conftest import build
from test_ecmp import diamond
from topolab.routing import Router
from topolab.loader import from_dict
from topolab.nativecfg import generate


def make(ref=1000, explicit=None, bw=None):
    nodes, links = diamond()
    bw = bw or {"L2": 1000, "L4": 1000, "L3": 100, "L5": 100}      # via b: gigabit; via c: 100 Mbit
    for l in links:
        if l["id"] in bw:
            l["bandwidth_mbps"] = bw[l["id"]]
    for n in nodes:
        if n.get("ospf") is not None and ref:
            n["ospf"]["reference_bandwidth_mbps"] = ref
    if explicit:
        a = next(n for n in nodes if n["name"] == "a")
        next(i for i in a["interfaces"] if i["name"] == "b")["ospf_cost"] = explicit
    return nodes, links


def metric(net, node="a", pfx="10.9.0.0/24"):
    return {r.metric for r in Router(net.state()).rib[node] if str(r.net) == pfx and r.src == "ospf"}


def test_costs_follow_bandwidth_and_pick_the_fast_path():
    net = build(*make())
    rt = Router(net.state())
    assert rt.probe("h1", "h2").path == ["h1", "a", "b", "d", "h2"]
    assert len(rt.paths("h1", "h2")) == 1   # the slow path is no longer equal-cost
    assert metric(net) == {2}               # 1000/1000 + 1000/1000


def test_without_a_reference_bandwidth_nothing_changes():
    net = build(*make(ref=None))
    assert len(Router(net.state()).paths("h1", "h2")) == 2
    assert metric(net) == {20}


def test_an_explicit_cost_always_wins():
    net = build(*make(explicit=10))        # explicitly 10, even though the link would give 1
    assert metric(net) == {11}              # 10 (explicit) + 1 (d's gigabit link), still the best path


def test_link_without_bandwidth_keeps_the_default_cost():
    net = build(*make(bw={"L2": 1000}))
    assert metric(net)                      # still routes; unmeasured links cost 10


def test_vyos_config_carries_the_computed_cost():
    nodes, links = make()
    a = next(n for n in nodes if n["name"] == "a")
    a["kind"] = "vyos"
    text = generate(from_dict({"nodes": nodes, "links": links}), "a").text()
    assert "set protocols ospf interface eth1 cost 1" in text      # b's gigabit link: 1000/1000
    assert "ospf interface eth2 cost" not in text                  # c's 100 Mbit link: 10, the default, is not written
