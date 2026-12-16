"""Custom BGP communities (ASN:value) and community-driven local-pref."""
import pytest
from pydantic import ValidationError

from conftest import build
from test_bgp import codes, host, router
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def dual_homed(tag_backup=True, clp=True):
    """Customer c (AS65001, 10.1.0.0/24) buys from provider p (AS65000) over two links; primary a, backup b.
    c tags routes sent over the backup link with 65001:80, and p ranks 65001:80 below the default 100."""
    c = router("c", [("lan", "10.1.0.1/24"), ("pa", "10.0.1.1/30"), ("pb", "10.0.2.1/30")],
               {"asn": 65001, "networks": ["10.1.0.0/24"], "neighbors": [
                   {"peer": "10.0.1.2", "remote_as": 65000},
                   {"peer": "10.0.2.2", "remote_as": 65000, **({"community": ["65001:80"]} if tag_backup else {})}]})
    p = router("p", [("ca", "10.0.1.2/30"), ("cb", "10.0.2.2/30"), ("lan", "10.9.0.1/24")],
               {"asn": 65000, "networks": ["10.9.0.0/24"], "neighbors": [
                   {"peer": "10.0.1.1", "remote_as": 65001}, {"peer": "10.0.2.1", "remote_as": 65001}],
                **({"community_local_pref": {"65001:80": 80}} if clp else {})})
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.9.0.2/24", "10.9.0.1"), c, p]
    links = [{"a": "h1:e", "b": "c:lan"}, {"id": "A", "a": "c:pa", "b": "p:ca"}, {"id": "B", "a": "c:pb", "b": "p:cb"}, {"a": "p:lan", "b": "h2:e"}]
    return nodes, links


def via(net):
    return {r.via for r in Router(net.state()).rib["p"] if str(r.net) == "10.1.0.0/24" and r.src == "bgp"}


def test_tagged_backup_link_is_not_preferred():
    assert via(build(*dual_homed())) == {"10.0.1.1"}                 # primary link wins


def test_the_backup_takes_over_when_the_primary_fails():
    nodes, links = dual_homed()
    net = build(nodes, links)
    st = net.state(failed_links=["A"])
    assert {r.via for r in Router(st).rib["p"] if str(r.net) == "10.1.0.0/24" and r.src == "bgp"} == {"10.0.2.1"}
    assert st.probe("h2", "h1").ok


def test_without_the_policy_both_links_tie_and_the_lower_address_wins():
    assert via(build(*dual_homed(clp=False))) == {"10.0.1.1"}
    # tag the primary instead: now the backup should win only when the policy exists
    nodes, links = dual_homed(tag_backup=False)
    c = next(n for n in nodes if n["name"] == "c")
    c["bgp"]["neighbors"][0]["community"] = ["65001:80"]
    assert via(build(nodes, links)) == {"10.0.2.1"}


def test_community_syntax_is_validated():
    for bad in ("65001", "x:1", "65001:80:1:2", "65001:x:1"):
        nodes, links = dual_homed()
        next(n for n in nodes if n["name"] == "c")["bgp"]["neighbors"][1]["community"] = [bad]
        with pytest.raises(Exception):
            from_dict({"nodes": nodes, "links": links})
    nodes, links = dual_homed()
    next(n for n in nodes if n["name"] == "p")["bgp"]["community_local_pref"] = {"bogus": 50}
    with pytest.raises(Exception):
        from_dict({"nodes": nodes, "links": links})


def test_well_known_communities_still_work_next_to_custom_ones():
    nodes, links = dual_homed()
    next(n for n in nodes if n["name"] == "c")["bgp"]["neighbors"][1]["community"] = ["65001:80", "no-export"]
    assert build(nodes, links).state().probe("h2", "h1").ok


def test_vyos_config():
    nodes, links = dual_homed()
    next(n for n in nodes if n["name"] == "p")["kind"] = "vyos"
    text = generate(from_dict({"nodes": nodes, "links": links}), "p").text()
    assert "community-list CL1 rule 10 regex '65001:80'" in text and "set local-preference 80" in text
    assert "neighbor 10.0.1.1 address-family ipv4-unicast route-map import CLP-IN" in text


def test_parallel_sessions_between_two_routers_keep_their_own_settings():
    """Regression: both sessions used to pair with the first reverse neighbour, so per-link local-pref was ignored."""
    nodes, links = dual_homed(tag_backup=False, clp=False)
    p = next(n for n in nodes if n["name"] == "p")
    p["bgp"]["neighbors"][1]["local_pref"] = 200                     # prefer the second link
    assert via(build(nodes, links)) == {"10.0.2.1"}


def test_a_community_nobody_attaches_is_flagged():
    assert "BGP-COMMUNITY-UNUSED" in codes(*dual_homed(tag_backup=False))
    assert "BGP-COMMUNITY-UNUSED" not in codes(*dual_homed())


def test_the_same_bgp_peer_twice_is_an_error():
    nodes, links = dual_homed()
    p = next(n for n in nodes if n["name"] == "p")
    p["bgp"]["neighbors"].append(dict(p["bgp"]["neighbors"][0]))
    from topolab.checks import validate
    assert [d.code for d in validate(from_dict({"nodes": nodes, "links": links}))].count("BGP-DUP-PEER") == 1
    assert "BGP-DUP-PEER" not in codes(*dual_homed())
