"""Static 1:1 NAT: one public address per inside host, both directions, ahead of masquerade."""
import pytest

from conftest import build
from topolab.checks import validate
from topolab.loader import TopologyError, from_dict
from topolab.nativecfg import generate
from topolab.routing import Router

SN = {"iface": "wan", "outside": "203.0.113.60", "inside": "10.0.0.10"}


def topo(sn=SN, nat=True, acl=None, wan=("203.0.113.1/24", "203.0.113.60/24")):
    """out (203.0.113.50) -- fw (wan, lan 10.0.0.1/24) -- web (10.0.0.10). `out` has no route to the private LAN."""
    fw = {"name": "fw", "role": "firewall", "nat": ["wan"] if nat else [], "nat_static": [sn] if sn else [],
          "interfaces": [{"name": "wan", "addresses": list(wan)}, {"name": "lan", "addresses": ["10.0.0.1/24"]}], "acl": acl or []}
    web = {"name": "web", "role": "server", "gateway": "10.0.0.1", "interfaces": [{"name": "e", "addresses": ["10.0.0.10/24"]}]}
    out = {"name": "out", "role": "client", "interfaces": [{"name": "e", "addresses": ["203.0.113.50/24"]}]}
    return {"nodes": [fw, web, out], "links": [{"a": "out:e", "b": "fw:wan"}, {"a": "fw:lan", "b": "web:e"}]}


def codes(d):
    return {x.code for x in validate(from_dict(d))}


def test_without_it_the_inside_host_is_not_reachable():
    assert not build(**topo(sn=None)).state().probe("out", "web").ok


def test_the_public_address_reaches_the_host_on_every_port():
    st = build(**topo()).state()
    v = st.probe("out", "web")
    assert v.ok and v.path == ["out", "fw", "web"] and v.dst_ip == "203.0.113.60"
    assert st.probe("out", "web", "tcp", 22).ok and st.probe("out", "web", "udp", 5060).ok


def test_the_host_leaves_with_its_public_address_not_the_masquerade_address():
    st = build(**topo()).state()
    t = Router(st).forward("web", None, "203.0.113.50")
    assert t.ok and t.src_ip == "203.0.113.60"
    assert st.probe("web", "out").ok
    other = topo(sn=None)                                  # without static NAT the masquerade address is used
    assert Router(build(**other).state()).forward("web", None, "203.0.113.50").src_ip == "203.0.113.1"


def test_other_inside_hosts_still_use_masquerade():
    d = topo()
    d["nodes"][0]["interfaces"].append({"name": "lan2", "addresses": ["10.0.1.1/24"]})
    d["nodes"].append({"name": "pc", "role": "client", "gateway": "10.0.1.1", "interfaces": [{"name": "e", "addresses": ["10.0.1.20/24"]}]})
    d["links"].append({"a": "fw:lan2", "b": "pc:e"})
    assert Router(build(**d).state()).forward("pc", None, "203.0.113.50").src_ip == "203.0.113.1"


def test_acl_sees_the_translated_address():
    acl = [{"action": "permit", "dst": "10.0.0.10"}]
    d = topo(acl=acl)
    d["nodes"][0]["acl_default"] = "deny"
    assert build(**d).state().probe("out", "web").ok
    d2 = topo(acl=[{"action": "permit", "dst": "203.0.113.60"}])
    d2["nodes"][0]["acl_default"] = "deny"
    assert not build(**d2).state().probe("out", "web").ok


def test_checks():
    assert not codes(topo()) & {"NAT-STATIC-IFACE", "NAT-STATIC-OUTSIDE", "NAT-STATIC-INSIDE", "NAT-STATIC-DUP"}
    assert "NAT-STATIC-IFACE" in codes(topo(sn=dict(SN, iface="nope")))
    assert "NAT-STATIC-OUTSIDE" in codes(topo(wan=("203.0.113.1/24",)))
    assert "NAT-STATIC-INSIDE" in codes(topo(sn=dict(SN, inside="10.0.0.99")))
    d = topo()
    d["nodes"][0]["nat_static"].append(dict(SN, inside="10.0.0.11"))
    assert "NAT-STATIC-DUP" in codes(d)


@pytest.mark.parametrize("bad", [dict(SN, outside="2001:db8::1"), dict(SN, inside="nope"), dict(SN, outside="10.0.0.10")])
def test_bad_entries_are_rejected(bad):
    with pytest.raises(TopologyError):
        from_dict(topo(sn=bad))


def cfg(vendor, d=None):
    return generate(from_dict(d or topo()), "fw", vendor).text()


def test_generated_config():
    t = cfg("linux")
    assert "ip daddr 203.0.113.60 dnat to 10.0.0.10" in t and "ip saddr 10.0.0.10 snat to 203.0.113.60" in t
    t = cfg("vyos")
    assert "destination address 203.0.113.60" in t and "translation address 10.0.0.10" in t and "source address 10.0.0.10" in t
    t = cfg("routeros")
    assert "dst-address=203.0.113.60 action=dst-nat to-addresses=10.0.0.10" in t and "src-address=10.0.0.10" in t and "action=src-nat to-addresses=203.0.113.60" in t
    t = cfg("pfsense")
    assert "NAT > 1:1" in t and "203.0.113.60" in t
    assert "1:1" not in cfg("pfsense", topo(sn=None)) and "static" not in cfg("vyos", topo(sn=None)).lower().replace("static route", "")


def test_static_rules_come_before_masquerade_on_routeros():
    t = cfg("routeros")
    assert t.index("action=src-nat") < t.index("action=masquerade")


def test_example_validates_and_publishes_only_smtp():
    from pathlib import Path
    from topolab.loader import load
    from topolab.net import Net
    topo_ = load(Path(__file__).parent.parent / "examples" / "static-nat.topology.yaml")
    assert not [d for d in validate(topo_) if d.level in ("error", "warning")]
    st = Net(topo_).state()
    assert st.probe("internet", "mail", "tcp", 25).ok
    assert not st.probe("internet", "mail", "tcp", 80).ok
    assert st.probe("mail", "internet").ok
