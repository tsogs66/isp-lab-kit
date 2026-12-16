"""NPTv6: stateless one-to-one IPv6 prefix translation."""
import pytest

from conftest import build
from topolab.checks import validate
from topolab.loader import TopologyError, from_dict
from topolab.nativecfg import generate
from topolab.routing import Router

N66 = {"iface": "wan", "inside": "fd00:1::/64", "outside": "2001:db8:1::/64"}


def topo(n66=N66, route_back=True):
    """h (fd00:1::10) -- fw (lan fd00:1::1, wan 2001:db8:ff::1) -- net (2001:db8:ff::2); net routes 2001:db8:1::/64 to fw."""
    fw = {"name": "fw", "role": "firewall", "nat66": [n66] if n66 else [], "routes": [{"prefix": "::/0", "via": "2001:db8:ff::2"}],
          "interfaces": [{"name": "wan", "addresses": ["2001:db8:ff::1/64"]}, {"name": "lan", "addresses": ["fd00:1::1/64"]}]}
    h = {"name": "h", "role": "client", "gateway6": "fd00:1::1", "interfaces": [{"name": "e", "addresses": ["fd00:1::10/64"]}]}
    net = {"name": "net", "role": "isp", "routes": [{"prefix": "2001:db8:1::/64", "via": "2001:db8:ff::1"}] if route_back else [],
           "interfaces": [{"name": "e", "addresses": ["2001:db8:ff::2/64"]}]}
    return {"nodes": [fw, h, net], "links": [{"a": "h:e", "b": "fw:lan"}, {"a": "fw:wan", "b": "net:e"}]}


def codes(d):
    return {x.code for x in validate(from_dict(d))}


def test_mapping_keeps_the_host_bits():
    f = Router._nat66_map
    assert f("fd00:1::10", "fd00:1::/64", "2001:db8:1::/64") == "2001:db8:1::10"
    assert f("2001:db8:1::abcd", "2001:db8:1::/64", "fd00:1::/64") == "fd00:1::abcd"
    assert f("fd00:2::10", "fd00:1::/64", "2001:db8:1::/64") is None
    assert f("10.0.0.1", "fd00:1::/64", "2001:db8:1::/64") is None


def test_inside_host_leaves_with_the_translated_address():
    st = build(**topo()).state()
    t = Router(st).forward("h", None, "2001:db8:ff::2")
    assert t.ok and t.src_ip == "2001:db8:1::10"
    assert st.probe("h", "net").ok


def test_without_nat66_the_private_address_is_not_routable_back():
    d = topo(n66=None)
    assert not build(**d).state().probe("h", "net").ok


def test_outside_prefix_reaches_the_inside_host():
    st = build(**topo()).state()
    v = st.probe("net", "h")
    assert v.ok and v.dst_ip == "2001:db8:1::10" and v.path == ["net", "fw", "h"]
    assert not build(**topo(route_back=False)).state().probe("net", "h").ok


def test_other_prefixes_are_untouched():
    d = topo()
    d["nodes"][0]["interfaces"].append({"name": "lan2", "addresses": ["fd00:2::1/64"]})
    d["nodes"].append({"name": "h2", "role": "client", "gateway6": "fd00:2::1", "interfaces": [{"name": "e", "addresses": ["fd00:2::10/64"]}]})
    d["links"].append({"a": "h2:e", "b": "fw:lan2"})
    assert Router(build(**d).state()).forward("h2", None, "2001:db8:ff::2").src_ip == "fd00:2::10"


@pytest.mark.parametrize("bad", [dict(N66, outside="2001:db8:1::/48"), dict(N66, inside="10.0.0.0/24"), dict(N66, outside="fd00:1::/64"),
                                 dict(N66, inside="fd00:1::/96", outside="2001:db8:1::/96"), dict(N66, inside="nope")])
def test_bad_prefixes_are_rejected(bad):
    with pytest.raises(TopologyError):
        from_dict(topo(n66=bad))


def test_checks():
    assert not codes(topo()) & {"NAT66-IFACE", "NAT66-DUP", "NAT66-NO-ROUTE"}
    assert "NAT66-IFACE" in codes(topo(n66=dict(N66, iface="nope")))
    d = topo()
    d["nodes"][0]["nat66"].append(dict(N66, outside="2001:db8:2::/64"))
    assert "NAT66-DUP" in codes(d)
    assert "NAT66-NO-ROUTE" in codes(topo(route_back=False))


def cfg(vendor):
    return generate(from_dict(topo()), "fw", vendor).text()


def test_generated_config():
    t = cfg("linux")
    assert "table ip6 topolab_nptv6" in t and "fd00:1::/64" in t and "2001:db8:1::/64" in t
    assert "set nat66 source rule" in cfg("vyos") and "translation address 2001:db8:1::/64" in cfg("vyos")
    r = cfg("routeros")
    assert "/ipv6 firewall nat add chain=srcnat" in r and "action=netmap" in r and "chain=dstnat" in r
    assert "NPt" in cfg("pfsense")
    assert "nptv6" not in generate(from_dict(topo(n66=None)), "fw", "linux").text().lower()


def test_example_validates_and_translates_both_ways():
    from pathlib import Path
    from topolab.loader import load
    from topolab.net import Net
    t = load(Path(__file__).parent.parent / "examples" / "nat66.topology.yaml")
    assert not [d for d in validate(t) if d.level in ("error", "warning")]
    st = Net(t).state()
    assert st.probe("pc", "internet").ok
    v = st.probe("internet", "pc")
    assert v.ok and v.dst_ip == "2001:db8:1::10"
