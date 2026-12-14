"""BGP MED: compared only between routes from the same neighbouring AS, after local-pref and AS-path length."""
from conftest import build
from test_bgp import host, router, dual_homed, best_via
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def same_as_exits(med1, med2):
    """C (AS65001) has two eBGP links into AS65010: pa1 (owns 10.9.0.0/24) and pa2 (iBGP with pa1). Each sends C its own MED."""
    c = router("c", [("lan", "10.1.0.1/24"), ("a", "10.0.1.2/30"), ("b", "10.0.2.2/30")],
               {"asn": 65001, "networks": ["10.1.0.0/24"],
                "neighbors": [{"peer": "10.0.1.1", "remote_as": 65010}, {"peer": "10.0.2.1", "remote_as": 65010}]})
    pa1 = router("pa1", [("c", "10.0.1.1/30"), ("x", "10.0.3.1/30"), ("lan", "10.9.0.1/24")],
                 {"asn": 65010, "networks": ["10.9.0.0/24"],
                  "neighbors": [{"peer": "10.0.1.2", "remote_as": 65001, "med": med1}, {"peer": "10.0.3.2", "remote_as": 65010}]})
    pa2 = router("pa2", [("c", "10.0.2.1/30"), ("x", "10.0.3.2/30")],
                 {"asn": 65010, "neighbors": [{"peer": "10.0.2.2", "remote_as": 65001, "med": med2}, {"peer": "10.0.3.1", "remote_as": 65010}]})
    nodes = [c, pa1, pa2, host("srv", "10.9.0.2/24", "10.9.0.1"), host("cust", "10.1.0.2/24", "10.1.0.1")]
    links = [{"a": "c:lan", "b": "cust:e"}, {"a": "c:a", "b": "pa1:c"}, {"a": "c:b", "b": "pa2:c"}, {"a": "pa1:x", "b": "pa2:x"}, {"a": "pa1:lan", "b": "srv:e"}]
    return nodes, links


def test_equal_med_falls_back_to_the_lowest_neighbor_address():
    assert best_via(*same_as_exits(0, 0)) == "10.0.1.1"


def test_lower_med_from_the_same_as_wins_over_the_address_tie_break():
    assert best_via(*same_as_exits(50, 10)) == "10.0.2.1"


def test_med_between_different_neighbouring_ases_is_ignored():
    nodes, links = dual_homed()
    pa = next(n for n in nodes if n["name"] == "pa")
    next(x for x in pa["bgp"]["neighbors"] if x["peer"] == "10.0.1.2")["med"] = 500
    assert best_via(nodes, links) == "10.0.1.1"          # pa still wins on the address tie-break despite its worse MED


def test_native_config_sets_the_metric():
    nodes, links = same_as_exits(50, 10)
    topo = from_dict({"nodes": nodes, "links": links})
    for vendor, text in (("vyos", "set metric 50"), ("linux", "set metric 50"), ("routeros", "set bgp-med 50")):
        assert text in str(generate(topo, "pa1", vendor).__dict__), vendor
