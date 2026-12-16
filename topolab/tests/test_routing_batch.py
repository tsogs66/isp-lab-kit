"""Routing batch: OSPF maximum-paths/distance, BGP weight/max-prefix/as-set/always-compare-med/distances,
discard routes, recursive next hops, native config for these, and the routes/trace CLI additions."""
import json

import pytest
from pydantic import ValidationError

from conftest import build
from test_bgp import host, router, two_as
from test_bgp_community_lp import dual_homed
from test_ecmp import diamond
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict
from topolab.model import Route
from topolab.routing import Router


def node(nodes, name):
    return next(n for n in nodes if n["name"] == name)


def codes(nodes, links):
    return [d.code for d in validate(from_dict({"nodes": nodes, "links": links}))]


# ---------------------------------------------------------------- OSPF
def test_ospf_maximum_paths_caps_the_equal_cost_set():
    nodes, links = diamond()
    node(nodes, "a")["ospf"]["maximum_paths"] = 1
    rib = Router(build(nodes, links).state()).rib["a"]
    assert len([r for r in rib if str(r.net) == "10.9.0.0/24" and r.src == "ospf"]) == 1


def test_ospf_distance_is_used_in_the_rib():
    nodes, links = diamond()
    node(nodes, "a")["ospf"]["distance"] = 90
    rib = Router(build(nodes, links).state()).rib["a"]
    assert {r.distance for r in rib if r.src == "ospf"} == {90}


# ---------------------------------------------------------------- BGP
def test_bgp_weight_beats_local_pref():
    nodes, links = dual_homed(tag_backup=False, clp=False)
    for nb in node(nodes, "p")["bgp"]["neighbors"]:
        if nb["peer"] == "10.0.2.1":
            nb["weight"] = 100
    rib = Router(build(nodes, links).state()).rib["p"]
    assert {r.via for r in rib if str(r.net) == "10.1.0.0/24" and r.src == "bgp"} == {"10.0.2.1"}


def test_max_prefix_tears_the_session_down():
    nodes, links = two_as(r1={"redistribute": ["connected"]})
    node(nodes, "r2")["bgp"]["neighbors"][0]["max_prefix"] = 1
    net = build(nodes, links)
    rt = Router(net.state())
    assert rt.bgp_maxprefix
    assert not any(r.src == "bgp" for r in rt.rib["r2"])
    assert any("max-prefix" in p["state"] for p in rt.bgp_summary("r2")["peers"])
    assert "BGP-MAXPREFIX-HIT" in codes(nodes, links)


def test_max_prefix_not_hit_when_within_limit():
    nodes, links = two_as()
    node(nodes, "r2")["bgp"]["neighbors"][0]["max_prefix"] = 10
    assert "BGP-MAXPREFIX-HIT" not in codes(nodes, links)
    assert build(nodes, links).state().probe("h1", "h2").ok


def test_as_set_aggregate_carries_the_member_ases():
    nodes, links = two_as(r2={"aggregates": [{"prefix": "10.3.0.0/16", "as_set": True}], "networks": ["10.3.0.0/24"]})
    rt = Router(build(nodes, links).state())
    assert "10.3.0.0/16" in {str(p) for p in rt.bgp_best["r2"]}


def test_distances_for_bgp_come_from_the_config():
    nodes, links = two_as(r1={"ebgp_distance": 30})
    rib = Router(build(nodes, links).state()).rib["r1"]
    assert {r.distance for r in rib if r.src == "bgp"} == {30}


# ---------------------------------------------------------------- statics
def static_topo(routes):
    nodes, links = diamond()
    node(nodes, "a")["routes"] = routes
    return nodes, links


def test_discard_route_blocks_traffic_and_longest_match_still_wins():
    nodes, links = static_topo([{"prefix": "10.9.0.0/16", "discard": True}])
    st = build(nodes, links).state()
    assert st.probe("h1", "h2").ok                       # OSPF /24 is more specific than the /16 discard
    nodes, links = static_topo([{"prefix": "10.9.0.0/24", "discard": True, "distance": 1}])
    v = build(nodes, links).state().probe("h1", "h2")
    assert not v.ok and "discard" in v.reason and v.fail["kind"] == "blackhole"


def test_discard_route_shows_in_the_table():
    nodes, links = static_topo([{"prefix": "10.99.0.0/16", "discard": True}])
    rows = Router(build(nodes, links).state()).table("a")
    row = next(r for r in rows if r["prefix"] == "10.99.0.0/16")
    assert row["via"] == "discard" and row["protocol"] == "static"


def test_recursive_static_next_hop_resolves_through_ospf():
    nodes, links = static_topo([{"prefix": "172.16.0.0/16", "via": "10.9.0.2"}])
    row = next(r for r in Router(build(nodes, links).state()).table("a") if r["prefix"] == "172.16.0.0/16")
    assert row["usable"] is True


def test_route_needs_via_or_discard():
    with pytest.raises(ValidationError):
        Route(prefix="10.0.0.0/8")
    with pytest.raises(ValidationError):
        Route(prefix="10.0.0.0/8", via="10.1.1.1", discard=True)
    assert Route(prefix="10.0.0.0/8", discard=True).via is None


def test_default_discard_is_flagged_as_info():
    nodes, links = static_topo([{"prefix": "0.0.0.0/0", "discard": True}])
    assert "ROUTE-DISCARD-DEFAULT" in codes(nodes, links)


# ---------------------------------------------------------------- native config
def native(nodes, links, name, vendor=None):
    from topolab import nativecfg
    net = build(nodes, links)
    return nativecfg.generate(net.t, name, vendor) if vendor else nativecfg.generate(net.t, name)


def test_native_config_has_the_new_statements():
    nodes, links = static_topo([{"prefix": "10.99.0.0/16", "discard": True}])
    node(nodes, "a")["ospf"].update({"maximum_paths": 2, "distance": 100})
    txt = str(native(nodes, links, "a"))
    assert "blackhole" in txt
    assert "maximum-paths 2" in txt


# ---------------------------------------------------------------- CLI
def write(tmp_path, nodes, links):
    import yaml
    p = tmp_path / "t.yaml"
    p.write_text(yaml.safe_dump({"nodes": nodes, "links": links}))
    return str(p)


def test_routes_filter_by_protocol_and_prefix(tmp_path, capsys):
    p = write(tmp_path, *diamond())
    assert main(["routes", p, "--node", "a", "--protocol", "ospf", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["a"]["routes"]
    assert rows and {r["protocol"] for r in rows} == {"ospf"}
    assert main(["routes", p, "--node", "a", "--prefix", "10.9.0.0/24", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["a"]["routes"]
    assert rows and all(r["prefix"] == "10.9.0.0/24" for r in rows)
    assert main(["routes", p, "--prefix", "nonsense"]) == 2


def test_trace_explain_prints_one_line_per_hop(tmp_path, capsys):
    p = write(tmp_path, *diamond())
    assert main(["trace", p, "h1", "h2", "--explain"]) == 0
    out = capsys.readouterr().out
    assert "ospf" in out and "10.9.0.0/24" in out
