"""OSPF inter-area summarisation on an ABR (`ospf.ranges`)."""
from conftest import build
from test_ospf_areas import chain, rib
from topolab.routing import Router


def summarised(prefix="10.1.0.0/16", area="1"):
    d = chain()
    a = next(n for n in d["nodes"] if n["name"] == "a")
    a["interfaces"].append({"name": "lan2", "addresses": ["10.1.1.1/24"]})
    a["interfaces"].append({"name": "deep", "addresses": ["10.1.9.1/30"], "ospf_cost": 30})
    d["nodes"].append({"name": "b", "role": "router", "ospf": {"area": "1"},
                       "interfaces": [{"name": "up", "addresses": ["10.1.9.2/30"]}, {"name": "lan", "addresses": ["10.1.2.1/24"]}]})
    d["links"].append({"a": "a:deep", "b": "b:up"})
    next(n for n in d["nodes"] if n["name"] == "abr")["ospf"]["ranges"] = [{"area": area, "prefix": prefix}]
    return d


def test_outside_the_area_only_the_summary_is_seen():
    net = build(**summarised())
    c = rib(net, "c")
    assert ("10.1.0.0/16", "10.0.2.1") in c
    assert not any(p in ("10.1.0.0/24", "10.1.1.0/24", "10.1.2.0/24") for p, _ in c)


def test_summary_carries_the_highest_component_cost():
    net = build(**summarised())
    # abr->a costs 10 and a->b costs 30, so the furthest component is 40 away; c pays 10 more to reach the ABR
    assert rib(net, "c")[("10.1.0.0/16", "10.0.2.1")] == 50


def test_inside_the_area_the_specifics_stay_and_traffic_still_flows():
    net = build(**summarised())
    assert ("10.2.0.0/24", "10.0.1.2") in rib(net, "a")
    assert not any(p == "10.1.0.0/16" for p, _ in rib(net, "a"))
    assert net.state().probe("h1", "h2").ok and net.state().probe("h2", "h1").ok


def test_without_ranges_nothing_changes():
    c = rib(build(**chain()), "c")
    assert ("10.1.0.0/24", "10.0.2.1") in c


def test_range_on_a_router_that_is_not_the_abr_does_nothing():
    d = summarised()
    next(n for n in d["nodes"] if n["name"] == "abr")["ospf"].pop("ranges")
    next(n for n in d["nodes"] if n["name"] == "a")["ospf"]["ranges"] = [{"area": "1", "prefix": "10.1.0.0/16"}]
    assert ("10.1.0.0/24", "10.0.2.1") in rib(build(**d), "c")


def test_check_and_vyos_config():
    from test_ospf_areas import codes
    from topolab.loader import from_dict
    from topolab.nativecfg import generate
    assert "OSPF-RANGE-NOT-ABR" not in codes(summarised())
    d = summarised()
    next(n for n in d["nodes"] if n["name"] == "abr")["ospf"]["ranges"] = [{"area": "7", "prefix": "10.7.0.0/16"}]
    assert "OSPF-RANGE-NOT-ABR" in codes(d)
    d = summarised()
    abr = next(n for n in d["nodes"] if n["name"] == "abr")
    abr["kind"] = "vyos"
    out = generate(from_dict(d), "abr")
    assert "set protocols ospf area 1 range 10.1.0.0/16" in str(out)
