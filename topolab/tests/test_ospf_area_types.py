"""OSPF: totally stubby areas (no-summary), NSSA translator election, router id, and MD5 authentication."""
import pytest
from pydantic import ValidationError

from conftest import build
from test_bgp import host, router
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.model import Ospf
from topolab.nativecfg import generate
from topolab.routing import Router


def routes(net, node, **kw):
    return {str(r.net): r for r in Router(net.state(**kw)).rib[node] if r.src == "ospf"}


# ---------------------------------------------------------------- totally stubby
def stub_chain(stub=True, nosum=False, nosum_other=None):
    """a (area 1) -- abr (area 1 | area 0) -- c (area 0, owns 10.2.0.0/24)."""
    kw = {"stub_areas": ["1"]} if stub else {}
    a = router("a", [("up", "10.0.1.1/30")], ospf={"area": "1", **kw})
    abr = router("abr", [("d", "10.0.1.2/30"), ("u", "10.0.2.1/30")],
                 ospf={"areas": [{"id": "0", "networks": ["10.0.2.0/30"]}], "area": "1", **kw, **({"no_summary_areas": ["1"]} if nosum else {})})
    c = router("c", [("d", "10.0.2.2/30"), ("lan", "10.2.0.1/24")], ospf={})
    return [a, abr, c, host("h", "10.2.0.2/24", "10.2.0.1")], [{"a": "a:up", "b": "abr:d"}, {"a": "abr:u", "b": "c:d"}, {"a": "c:lan", "b": "h:e"}]


def test_a_stub_area_still_learns_inter_area_routes():
    r = routes(build(*stub_chain()), "a")
    assert "10.2.0.0/24" in r and "0.0.0.0/0" in r


def test_totally_stubby_gets_only_a_default():
    r = routes(build(*stub_chain(nosum=True)), "a")
    assert set(r) == {"0.0.0.0/0"}


def test_totally_stubby_still_reaches_everything_through_the_default():
    n = build(*stub_chain(nosum=True))
    assert Router(n.state()).forward("a", None, "10.2.0.2").delivered_to == "h"
    assert n.state().probe("a", "h").ok


def test_totally_nssa_gets_a_default_without_nssa_default_originate():
    nodes, links = stub_chain(stub=False)
    for x in nodes[:2]:
        x["ospf"]["nssa_areas"] = ["1"]
    nodes[1]["ospf"]["no_summary_areas"] = ["1"]
    r = routes(build(nodes, links), "a")
    assert "0.0.0.0/0" in r and "10.2.0.0/24" not in r


def test_no_summary_validation_and_checks():
    with pytest.raises(ValidationError):
        Ospf(no_summary_areas=["1"])                                   # neither stub nor NSSA
    nodes, links = stub_chain(nosum=True)
    nodes[0]["ospf"]["no_summary_areas"] = ["1"]                        # an internal router is not an ABR
    assert "OSPF-NO-SUMMARY-NOT-ABR" in {d.code for d in validate(build(nodes, links).t)}
    nodes, links = stub_chain(nosum=False)
    nodes[1]["ospf"]["no_summary_areas"] = ["1"]
    assert "OSPF-NO-SUMMARY-MIXED" not in {d.code for d in validate(build(nodes, links).t)}      # one ABR only: nothing to mix


def two_abrs():
    """core -- abr1 / abr2 -- inner, with inner (NSSA area 1) redistributing 192.168.50.0/24. abr2 has the higher router id by default."""
    core = router("core", [("a", "10.0.1.1/30"), ("b", "10.0.2.1/30")], ospf={})
    abr1 = router("abr1", [("c", "10.0.1.2/30"), ("i", "10.1.1.1/30")], ospf={"areas": [{"id": "0", "networks": ["10.0.1.0/30"]}, {"id": "1", "networks": ["10.1.1.0/30"]}],
                                                                              "nssa_areas": ["1"]})
    abr2 = router("abr2", [("c", "10.0.2.2/30"), ("i", "10.1.2.1/30")], ospf={"areas": [{"id": "0", "networks": ["10.0.2.0/30"]}, {"id": "1", "networks": ["10.1.2.0/30"]}],
                                                                              "nssa_areas": ["1"]})
    inner = router("inner", [("a", "10.1.1.2/30"), ("b", "10.1.2.2/30")], ospf={"area": "1", "nssa_areas": ["1"], "redistribute": ["static"]},
                   routes=[{"prefix": "192.168.50.0/24", "discard": True}])
    links = [{"a": "core:a", "b": "abr1:c"}, {"a": "core:b", "b": "abr2:c"}, {"a": "abr1:i", "b": "inner:a"}, {"a": "abr2:i", "b": "inner:b"}]
    return [core, abr1, abr2, inner], links


def hops(nodes, links, **fail):
    rib = Router(build(nodes, links).state(**fail)).rib["core"]
    return {str(r.via) for r in rib if str(r.net) == "192.168.50.0/24" and r.src == "ospf"}


def test_highest_router_id_translates_by_default():
    nodes, links = two_abrs()
    assert hops(nodes, links) == {"10.0.2.2"}                           # abr2: highest address
    nodes[1]["ospf"]["router_id"] = "99.9.9.9"
    assert hops(nodes, links) == {"10.0.1.2"}                           # a configured router id wins over addresses


def test_always_and_never():
    nodes, links = two_abrs()
    nodes[1]["ospf"]["nssa_translator"] = "always"
    assert hops(nodes, links) == {"10.0.1.2"}
    nodes[2]["ospf"]["nssa_translator"] = "always"
    assert hops(nodes, links) == {"10.0.1.2", "10.0.2.2"}
    nodes, links = two_abrs()
    nodes[2]["ospf"]["nssa_translator"] = "never"
    assert hops(nodes, links) == {"10.0.1.2"}


def test_translator_failover_and_no_translator():
    nodes, links = two_abrs()
    assert hops(nodes, links, failed_nodes=["abr2"]) == {"10.0.1.2"}      # abr2 down: abr1 is elected
    for n in nodes[1:3]:
        n["ospf"]["nssa_translator"] = "never"
    assert hops(nodes, links) == set()
    codes = {d.code for d in validate(build(nodes, links).t)}
    assert "OSPF-NSSA-NO-TRANSLATOR" in codes


def test_translator_info_and_a_single_abr_is_quiet():
    nodes, links = two_abrs()
    d = [x for x in validate(build(nodes, links).t) if x.code == "OSPF-NSSA-TRANSLATOR"]
    assert d and "abr2" in d[0].message
    n2, l2 = two_abrs()
    n2, l2 = n2[:2] + n2[3:], [l for l in l2 if "abr2" not in l["a"] + l["b"]]
    assert "OSPF-NSSA-TRANSLATOR" not in {x.code for x in validate(build(n2, l2).t)}


def test_router_id_validation():
    with pytest.raises(ValidationError):
        Ospf(router_id="not-an-ip")
    assert Ospf(router_id="1.2.3.4").router_id == "1.2.3.4"


# ---------------------------------------------------------------- authentication
def pair(ka, kb):
    a = router("a", [("x", "10.0.0.1/30"), ("lan", "10.1.0.1/24")], ospf={**({"auth_key": ka} if ka else {})})
    b = router("b", [("x", "10.0.0.2/30")], ospf={**({"auth_key": kb} if kb else {})})
    return [a, b, host("h", "10.1.0.2/24", "10.1.0.1")], [{"a": "a:x", "b": "b:x"}, {"a": "a:lan", "b": "h:e"}]


def test_matching_keys_form_an_adjacency():
    assert "10.1.0.0/24" in routes(build(*pair("s3cret", "s3cret")), "b")
    assert "10.1.0.0/24" in routes(build(*pair(None, None)), "b")


@pytest.mark.parametrize("ka,kb", [("one", "two"), ("one", None), (None, "two")])
def test_mismatched_keys_do_not(ka, kb):
    n = build(*pair(ka, kb))
    assert "10.1.0.0/24" not in routes(n, "b")
    assert "OSPF-AUTH-MISMATCH" in {d.code for d in validate(n.t)}


def test_key_validation():
    for bad in ("", "x" * 17, "has space"):
        with pytest.raises(ValidationError):
            Ospf(auth_key=bad)


# ---------------------------------------------------------------- config
def cfg(nodes, links, node, vendor):
    return generate(from_dict({"nodes": nodes, "links": links}), node, vendor)


def test_config_for_area_types_authentication_and_router_id():
    nodes, links = stub_chain(stub=False)
    for x in nodes[:2]:
        x["ospf"]["nssa_areas"] = ["1"]
        x["ospf"]["auth_key"] = "k3y"
    nodes[1]["ospf"].update(no_summary_areas=["1"], nssa_translator="always", router_id="1.1.1.1")
    v, f = cfg(nodes, links, "abr", "vyos").text(), cfg(nodes, links, "abr", "linux").text()
    assert "area 1 area-type nssa no-summary" in v and "area 1 area-type nssa translate always" in v
    assert "authentication md5 key-id 1 md5-key k3y" in v and "router-id 1.1.1.1" in v
    assert "area 1 nssa translate-always no-summary" in f and "ip ospf message-digest-key 1 md5 k3y" in f and "ospf router-id 1.1.1.1" in f
    r = cfg(nodes, links, "abr", "routeros")
    assert "auth=md5 auth-id=1 auth-key=k3y" in r.text() and "no_summary_areas" in " ".join(r.notes)
    assert "clear text" in " ".join(cfg(nodes, links, "abr", "vyos").notes)
    plain = cfg(*stub_chain(), "abr", "vyos").text()
    assert "no-summary" not in plain and "md5" not in plain and "translate" not in plain


def test_example_demonstrates_it():
    from topolab.loader import load
    from topolab.net import Net
    net = Net(load("examples/ospf-nssa.topology.yaml"))
    assert not [d for d in validate(net.t) if d.level in ("error", "warning")]
    core = {str(r.via) for r in Router(net.state()).rib["core"] if str(r.net) == "192.168.50.0/24" and r.src == "ospf"}
    assert core == {"10.0.2.2"}                                       # abr2 translates
    branch = {str(r.net) for r in Router(net.state()).rib["branch"] if r.src == "ospf"}
    assert branch == {"0.0.0.0/0"}                                    # totally NSSA: just the default
    assert core and {str(r.via) for r in Router(net.state(failed_nodes=["abr2"])).rib["core"] if str(r.net) == "192.168.50.0/24"} == {"10.0.1.2"}
