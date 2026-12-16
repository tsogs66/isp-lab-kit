"""BGP policy: private-AS removal, allowas-in, community deny/scrub/prepend, remote-triggered blackhole."""
import pytest
from pydantic import ValidationError

from conftest import build
from test_bgp import host, router
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.model import Bgp, BgpNeighbor
from topolab.nativecfg import generate
from topolab.routing import Router

PFX = "10.1.0.0/24"


def chain(cust=None, isp=None, up=None, cust_as=65001, isp_as=100, up_as=200):
    """cust (private AS, owns 10.1.0.0/24) -- isp -- up. Every change goes in through the three neighbour dicts."""
    cn = {"peer": "10.0.1.1", "remote_as": isp_as, **(cust or {})}
    in_ = {"peer": "10.0.1.2", "remote_as": cust_as}
    iu = {"peer": "10.0.2.2", "remote_as": up_as}
    un = {"peer": "10.0.2.1", "remote_as": isp_as, **(up or {})}
    in_.update((isp or {}).get("down", {}))
    iu.update((isp or {}).get("up", {}))
    nodes = [router("cust", [("lan", "10.1.0.1/24"), ("x", "10.0.1.2/30")], {"asn": cust_as, "networks": [PFX], "neighbors": [cn]}),
             router("isp", [("a", "10.0.1.1/30"), ("b", "10.0.2.1/30")], {"asn": isp_as, "neighbors": [in_, iu]}),
             router("up", [("x", "10.0.2.2/30"), ("lan", "10.9.0.1/24")], {"asn": up_as, "neighbors": [un]}),
             host("h", "10.1.0.2/24", "10.1.0.1"), host("s", "10.9.0.2/24", "10.9.0.1")]
    links = [{"a": "cust:lan", "b": "h:e"}, {"a": "cust:x", "b": "isp:a"}, {"a": "isp:b", "b": "up:x"}, {"a": "up:lan", "b": "s:e"}]
    return nodes, links


def seen(nodes, links, node="up", pfx=PFX):
    r = Router(build(nodes, links).state())
    return r.bgp_best.get(node, {}).get(__import__("ipaddress").ip_network(pfx))


def test_baseline_path_shows_the_private_as():
    assert seen(*chain())[0] == (100, 65001)


def test_remove_private_as_hides_it():
    assert seen(*chain(isp={"up": {"remove_private_as": True}}))[0] == (100,)


def test_remove_private_as_keeps_a_path_that_is_not_all_private():
    # the customer is behind another public AS: the path is not private-only, so nothing is stripped (FRR/IOS default)
    nodes, links = chain(isp={"up": {"remove_private_as": True}}, cust_as=300)
    assert seen(nodes, links)[0] == (100, 300)


def spokes(allow=0):
    """A (65001) -- P (100) -- B (65001): B sees A's route with its own AS in the path."""
    a = router("a", [("lan", "10.1.0.1/24"), ("x", "10.0.1.2/30")], {"asn": 65001, "networks": [PFX], "neighbors": [{"peer": "10.0.1.1", "remote_as": 100}]})
    p = router("p", [("a", "10.0.1.1/30"), ("b", "10.0.2.1/30")], {"asn": 100, "neighbors": [{"peer": "10.0.1.2", "remote_as": 65001}, {"peer": "10.0.2.2", "remote_as": 65001}]})
    b = router("b", [("x", "10.0.2.2/30"), ("lan", "10.8.0.1/24")], {"asn": 65001, "neighbors": [{"peer": "10.0.2.1", "remote_as": 100, "allow_as_in": allow}]})
    return [a, p, b, host("h", "10.1.0.2/24", "10.1.0.1")], [{"a": "a:lan", "b": "h:e"}, {"a": "a:x", "b": "p:a"}, {"a": "p:b", "b": "b:x"}]


def test_own_as_in_the_path_is_rejected_unless_allowed():
    assert seen(*spokes(0), node="b") is None
    assert seen(*spokes(1), node="b")[0] == (100, 65001)


def tagged(c="100:80", **kw):
    return chain(cust={"community": [c]}, **kw)


def test_export_deny_communities_stops_the_route():
    assert seen(*tagged(isp={"up": {"export_deny_communities": ["100:80"]}})) is None
    assert seen(*tagged(isp={"up": {"export_deny_communities": ["100:81"]}})) is not None


def test_import_deny_communities_stops_the_route():
    assert seen(*tagged(up={"import_deny_communities": ["100:80"]})) is None
    assert seen(*tagged(up={"import_deny_communities": ["100:80"]}), node="isp") is not None


def test_community_scrub_removes_the_tags():
    assert set(Router(build(*tagged()).state()).bgp_summary("up")["prefixes"][PFX]["communities"]) == {"100:80"}
    nodes, links = tagged(isp={"up": {"community_scrub": True}})
    assert Router(build(nodes, links).state()).bgp_summary("up")["prefixes"][PFX]["communities"] == []
    nodes, links = tagged(isp={"up": {"community_scrub": True, "community": ["100:1"]}})
    assert Router(build(nodes, links).state()).bgp_summary("up")["prefixes"][PFX]["communities"] == ["100:1"]


def test_community_prepend_is_a_service_the_provider_offers():
    nodes, links = tagged("100:3")
    nodes[1]["bgp"]["community_prepend"] = {"100:3": 3}
    assert seen(nodes, links)[0] == (100, 100, 100, 100, 65001)
    nodes, links = tagged("100:9")
    nodes[1]["bgp"]["community_prepend"] = {"100:3": 3}
    assert seen(nodes, links)[0] == (100, 65001)


def test_community_prepend_does_not_apply_inside_the_as():
    nodes, links = tagged("100:3")
    nodes[1]["bgp"]["community_prepend"] = {"100:3": 3}
    assert seen(nodes, links, node="isp")[0] == (65001,)


def test_blackhole_community_installs_a_discard_route():
    nodes, links = chain(cust={"community": ["65535:666"]})
    nodes[1]["bgp"]["accept_blackhole"] = True
    rib = Router(build(nodes, links).state()).rib["isp"]
    assert any(str(r.net) == PFX and r.kind == "discard" for r in rib)
    v = build(nodes, links).state().probe("s", "h")
    assert not v.ok and v.fail["kind"] == "blackhole" and v.fail["node"] == "isp"
    nodes[1]["bgp"]["accept_blackhole"] = False
    rib = Router(build(nodes, links).state()).rib["isp"]
    assert not any(r.kind == "discard" for r in rib)


def test_blackhole_needs_the_community():
    nodes, links = chain()
    nodes[1]["bgp"]["accept_blackhole"] = True
    assert not any(r.kind == "discard" for r in Router(build(nodes, links).state()).rib["isp"])


def test_model_rules():
    with pytest.raises(ValidationError):
        BgpNeighbor(peer="10.0.0.1", remote_as=1, import_deny_communities=["bogus"])
    with pytest.raises(ValidationError):
        BgpNeighbor(peer="10.0.0.1", remote_as=1, allow_as_in=11)
    with pytest.raises(ValidationError):
        Bgp(asn=1, community_prepend={"1:1": 0})
    with pytest.raises(ValidationError):
        Bgp(asn=1, community_prepend={"nope": 2})


def codes(nodes, links):
    return {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}


def test_checks():
    nodes, links = chain()
    nodes[1]["bgp"]["community_prepend"] = {"100:3": 3}
    assert "BGP-COMMUNITY-UNUSED" in codes(nodes, links)
    nodes, links = chain(cust={"community": ["65535:666"]})
    assert "BGP-BLACKHOLE-NOT-ACCEPTED" in codes(nodes, links)
    nodes[1]["bgp"]["accept_blackhole"] = True
    assert "BGP-BLACKHOLE-NOT-ACCEPTED" not in codes(nodes, links)
    nodes, links = chain()
    nodes[1]["bgp"]["neighbors"][0].update(remote_as=100)           # nonsense iBGP session with an option set
    nodes[1]["bgp"]["neighbors"][0]["remove_private_as"] = True
    nodes[0]["bgp"]["asn"] = 100
    assert "BGP-EBGP-ONLY-OPTION" in codes(nodes, links)


def cfg(nodes, links, node, vendor):
    return generate(from_dict({"nodes": nodes, "links": links}), node, vendor).text()


def test_config_lines():
    nodes, links = chain(isp={"up": {"remove_private_as": True, "community_scrub": True, "export_deny_communities": ["100:80"]},
                              "down": {"allow_as_in": 2, "import_deny_communities": ["65001:9"]}})
    v, f = cfg(nodes, links, "isp", "vyos"), cfg(nodes, links, "isp", "linux")
    assert "remove-private-as" in v and "remove-private-AS" in f
    assert "allowas-in number 2" in v and "allowas-in 2" in f
    assert "set community none" in v and "set community none" in f
    assert "100:80" in v and "100:80" in f and "65001:9" in v and "65001:9" in f
    nodes, links = chain()
    assert "remove-private" not in cfg(nodes, links, "isp", "vyos") and "allowas" not in cfg(nodes, links, "isp", "linux")


def test_notes_for_what_is_not_generated():
    nodes, links = chain()
    nodes[1]["bgp"]["community_prepend"] = {"100:3": 3}
    nodes[1]["bgp"]["accept_blackhole"] = True
    t = generate(from_dict({"nodes": nodes, "links": links}), "isp", "vyos")
    text = " ".join(t.notes)
    assert "community_prepend" in text and "accept_blackhole" in text


def test_example_shows_policy_at_work():
    from pathlib import Path
    from topolab.loader import load
    from topolab.net import Net
    p = Path(__file__).resolve().parent.parent / "examples" / "bgp-policy.topology.yaml"
    net = Net(load(str(p)))
    assert [d for d in validate(net.t) if d.level != "info"] == []
    r = Router(net.state())
    assert r.bgp_summary("upstream")["prefixes"]["10.1.0.0/24"]["as_path"] == [100, 100, 100, 100]      # 3 extra by community, private AS gone
    assert r.bgp_summary("upstream")["prefixes"]["10.1.0.0/24"]["communities"] == []                      # scrubbed
    assert r.bgp_summary("provider")["prefixes"]["10.1.0.0/24"]["communities"] == ["100:3"]
    assert net.state().probe("pc", "web").ok
