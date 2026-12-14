"""Dual-stack default gateways: `gateway` (v4 or v6) plus `gateway6`."""
import pytest
from topolab.loader import TopologyError

from conftest import build
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def r(name, ifs):
    return {"name": name, "role": "router", "interfaces": [{"name": n, "addresses": a} for n, a in ifs]}


def topo(h1, h2=None):
    h1 = {"name": "h1", "role": "server", "interfaces": [{"name": "e", "addresses": ["10.1.0.2/24", "2001:db8:1::2/64"]}], **h1}
    h2 = {"name": "h2", "role": "server", "gateway6": "2001:db8:2::1", "gateway": "10.2.0.1",
          "interfaces": [{"name": "e", "addresses": ["10.2.0.2/24", "2001:db8:2::2/64"]}], **(h2 or {})}
    rt = r("r", [("a", ["10.1.0.1/24", "2001:db8:1::1/64"]), ("b", ["10.2.0.1/24", "2001:db8:2::1/64"])])
    return {"nodes": [h1, h2, rt], "links": [{"a": "h1:e", "b": "r:a"}, {"a": "r:b", "b": "h2:e"}]}


def codes(d):
    return {x.code for x in validate(from_dict(d))}


def test_dual_stack_host_reaches_v6_through_gateway6():
    net = build(**topo({"gateway": "10.1.0.1", "gateway6": "2001:db8:1::1"}))
    st = net.state()
    assert st.probe("h1", "h2").ok
    rib = {(str(x.net), x.via) for x in Router(st).rib["h1"]}
    assert ("0.0.0.0/0", "10.1.0.1") in rib and ("::/0", "2001:db8:1::1") in rib


def test_ipv4_only_gateway_flags_missing_v6_default():
    assert "L3-GW-FAMILY" in codes(topo({"gateway": "10.1.0.1"}))


def test_both_families_have_a_gateway_no_family_note():
    assert "L3-GW-FAMILY" not in codes(topo({"gateway": "10.1.0.1", "gateway6": "2001:db8:1::1"}))


def test_unowned_gateway6_is_an_error():
    assert "L3-GW-UNOWNED" in codes(topo({"gateway": "10.1.0.1", "gateway6": "2001:db8:1::99"}))


def test_gateway6_must_be_ipv6_and_not_duplicate_a_v6_gateway():
    with pytest.raises(TopologyError):
        from_dict(topo({"gateway6": "10.1.0.1"}))
    with pytest.raises(TopologyError):
        from_dict(topo({"gateway": "2001:db8:1::1", "gateway6": "2001:db8:1::1"}))


def test_native_config_emits_a_v6_default():
    t = from_dict(topo({"gateway": "10.1.0.1", "gateway6": "2001:db8:1::1"}))
    for vendor, text in (("linux", "ip -6 route replace default via 2001:db8:1::1"),
                         ("vyos", "static route6 ::/0 next-hop 2001:db8:1::1"),
                         ("routeros", "/ipv6 route add dst-address=::/0 gateway=2001:db8:1::1")):
        assert text in str(generate(t, "h1", vendor).__dict__), vendor
