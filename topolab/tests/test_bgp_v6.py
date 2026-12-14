"""BGP over IPv6: sessions over v6 addresses, v6 prefixes, v6 default, and no cross-family leakage."""
from test_bgp import host, router, codes
from conftest import build
from topolab.routing import Router


def two_as_v6(**over):
    r1 = {"asn": 65001, "networks": ["2001:db8:1::/64"], "neighbors": [{"peer": "2001:db8:ff::2", "remote_as": 65002}]}
    r2 = {"asn": 65002, "networks": ["2001:db8:3::/64"], "neighbors": [{"peer": "2001:db8:ff::1", "remote_as": 65001}]}
    r1.update(over.get("r1", {}))
    r2.update(over.get("r2", {}))
    nodes = [host("h1", "2001:db8:1::2/64", "2001:db8:1::1"), host("h2", "2001:db8:3::2/64", "2001:db8:3::1"),
             router("r1", [("a", "2001:db8:1::1/64"), ("b", "2001:db8:ff::1/126")], r1),
             router("r2", [("a", "2001:db8:ff::2/126"), ("b", "2001:db8:3::1/64")], r2)]
    links = [{"a": "h1:e", "b": "r1:a"}, {"a": "r1:b", "b": "r2:a"}, {"a": "r2:b", "b": "h2:e"}]
    return nodes, links


def rib(net, node):
    return {(str(x.net), x.src): x.via for x in Router(net.state()).rib[node]}


def test_ebgp_over_v6_exchanges_v6_prefixes():
    net = build(*two_as_v6())
    assert rib(net, "r1")[("2001:db8:3::/64", "bgp")] == "2001:db8:ff::2"
    assert net.state().probe("h1", "h2").ok


def test_v6_default_originate_gives_a_v6_default_only():
    net = build(*two_as_v6(r2={"neighbors": [{"peer": "2001:db8:ff::1", "remote_as": 65001, "default_originate": True}]}))
    r = rib(net, "r1")
    assert ("::/0", "bgp") in r and ("0.0.0.0/0", "bgp") not in r


def test_v6_export_deny_hides_a_v6_prefix():
    net = build(*two_as_v6(r2={"neighbors": [{"peer": "2001:db8:ff::1", "remote_as": 65001, "export_deny": ["2001:db8:3::/48"]}]}))
    assert ("2001:db8:3::/64", "bgp") not in rib(net, "r1")


def test_v6_session_with_wrong_asn_is_flagged():
    nodes, links = two_as_v6(r1={"neighbors": [{"peer": "2001:db8:ff::2", "remote_as": 65099}]})
    assert "BGP-ASN-MISMATCH" in codes(nodes, links)
