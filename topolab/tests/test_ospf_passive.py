"""OSPF passive interfaces: the subnet is advertised, no adjacency forms."""
from conftest import build
from test_ecmp import diamond
from test_ospf_areas import codes
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def make(**passive):
    nodes, links = diamond()
    for n in nodes:
        if n["name"] in passive:
            n["ospf"]["passive_interfaces"] = passive[n["name"]]
    return nodes, links


def test_a_passive_lan_is_still_advertised():
    nodes, links = make(a=["lan"], d=["lan"])
    net = build(nodes, links)
    rt = Router(net.state())
    assert any(str(r.net) == "10.9.0.0/24" and r.src == "ospf" for r in rt.rib["a"])    # d advertises its passive LAN
    assert net.state().probe("h1", "h2").ok


def test_a_passive_transit_link_breaks_the_adjacency():
    nodes, links = make(b=["a"], c=["a"])           # b and c are passive towards a: no adjacency to either
    net = build(nodes, links)
    assert not net.state().probe("h1", "h2").ok
    assert not any(str(r.net) == "10.9.0.0/24" and r.src == "ospf" for r in Router(net.state()).rib["a"])


def test_one_side_passive_is_enough_to_block():
    nodes, links = make(b=["a"])
    rt = Router(build(nodes, links).state())
    vias = {r.via for r in rt.rib["a"] if str(r.net) == "10.9.0.0/24" and r.src == "ospf"}
    assert vias == {"10.0.2.2"}                     # only the path through c remains


def test_checks_flag_unknown_names_and_blocked_neighbours():
    d = lambda **p: dict(zip(("nodes", "links"), make(**p)))
    assert "OSPF-PASSIVE-UNKNOWN" in codes(d(a=["nope"]))
    assert "OSPF-PASSIVE-NEIGHBOR" in codes(d(b=["a"]))
    assert not {"OSPF-PASSIVE-UNKNOWN", "OSPF-PASSIVE-NEIGHBOR"} & codes(d(a=["lan"]))


def test_vyos_config_lists_passive_interfaces():
    nodes, links = make(a=["lan"])
    next(n for n in nodes if n["name"] == "a")["kind"] = "vyos"
    text = generate(from_dict({"nodes": nodes, "links": links}), "a").text()
    assert "set protocols ospf passive-interface eth0" in text
