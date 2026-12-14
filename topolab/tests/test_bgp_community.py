"""Well-known BGP communities: no-export stops a route at the AS border, no-advertise stops it at the receiver."""
from conftest import build
from test_bgp import dual_homed, best_via, ibgp_chain
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def tagged(community):
    """UP (owner of 10.9.0.0/24) tags what it sends to PA (10.0.3.1). PA would normally pass it on to C."""
    nodes, links = dual_homed()
    up = next(x for x in nodes if x["name"] == "up")
    next(x for x in up["bgp"]["neighbors"] if x["peer"] == "10.0.3.1")["community"] = community
    return nodes, links


def has_route(nodes, links, node, pfx="10.9.0.0/24"):
    return any(str(r.net) == pfx and r.src == "bgp" for r in Router(build(nodes, links).state()).rib[node])


def test_without_a_community_pa_passes_the_route_to_c():
    nodes, links = dual_homed()
    assert has_route(nodes, links, "pa")
    # c hears it from both providers; the tie-break picks pa (lowest neighbour address)
    assert best_via(nodes, links) == "10.0.1.1"


def test_no_export_keeps_the_route_from_going_on_to_the_customer():
    nodes, links = tagged(["no-export"])
    assert has_route(nodes, links, "pa")                     # pa still has it ...
    assert best_via(nodes, links) == "10.0.2.1"              # ... but c only hears it from pb


def test_no_advertise_also_stops_it():
    nodes, links = tagged(["no-advertise"])
    assert has_route(nodes, links, "pa")
    assert best_via(nodes, links) == "10.0.2.1"


def test_no_export_still_crosses_ibgp():
    # ext tags what it sends to c with no-export: c keeps it and shares it over iBGP, so a and b still learn it
    nodes, links = ibgp_chain(mesh=True)
    ext = next(x for x in nodes if x["name"] == "ext")
    ext["bgp"]["neighbors"][0]["community"] = ["no-export"]
    for name in ("a", "b", "c"):
        assert has_route(nodes, links, name, "10.9.0.0/24"), name


def test_native_config_sets_the_community():
    nodes, links = tagged(["no-export"])
    t = from_dict({"nodes": nodes, "links": links})
    assert "set community no-export" in str(generate(t, "up", "linux").__dict__)
    assert "set community 'no-export'" in str(generate(t, "up", "vyos").__dict__)
    assert "set bgp-communities no-export" in str(generate(t, "up", "routeros").__dict__)
