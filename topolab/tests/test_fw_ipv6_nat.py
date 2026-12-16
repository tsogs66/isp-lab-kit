"""IPv6-aware firewall rules in the generated config, and NAT policy: nat_sources and nat_exempt."""
import pytest
from pydantic import ValidationError

from conftest import build
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.model import Node
from topolab.nativecfg import generate
from topolab.routing import Router


def lab(acl=None, acl_default="permit", nat=("wan",), nat_sources=None, nat_exempt=None, zones=False):
    r = {"name": "r", "role": "router", "acl": acl or [], "acl_default": acl_default, "nat": list(nat),
         "interfaces": [{"name": "lan", "addresses": ["10.0.1.1/24", "fd00:1::1/64"]}, {"name": "wan", "addresses": ["203.0.113.2/30", "fd00:2::1/64"]}]}
    if nat_sources:
        r["nat_sources"] = nat_sources
    if nat_exempt:
        r["nat_exempt"] = nat_exempt
    h = {"name": "h", "role": "host", "gateway": "10.0.1.1", "gateway6": "fd00:1::1",
         "interfaces": [{"name": "e", "addresses": ["10.0.1.10/24", "fd00:1::10/64"]}]}
    s = {"name": "s", "role": "server", "gateway": "203.0.113.2", "gateway6": "fd00:2::1",
         "interfaces": [{"name": "e", "addresses": ["203.0.113.1/30", "fd00:2::2/64"]}]}
    return [r, h, s], [{"a": "h:e", "b": "r:lan"}, {"a": "r:wan", "b": "s:e"}]


def trace(nodes, links, src_ip, dst_ip, proto=None, port=None):
    return Router(build(nodes, links).state()).forward("h", src_ip, dst_ip, proto, port)


# ---------------------------------------------------------------- simulation
def test_ipv6_rules_apply_to_ipv6_traffic_only():
    acl = [{"action": "deny", "src": "fd00:1::/64", "proto": "tcp", "port": 22}]
    assert not trace(*lab(acl), "fd00:1::10", "fd00:2::2", "tcp", 22).ok
    assert trace(*lab(acl), "fd00:1::10", "fd00:2::2", "tcp", 443).ok
    assert trace(*lab(acl), "10.0.1.10", "203.0.113.1", "tcp", 22).ok          # the IPv4 side is untouched
    acl4 = [{"action": "deny", "src": "10.0.1.0/24", "proto": "tcp", "port": 22}]
    assert not trace(*lab(acl4), "10.0.1.10", "203.0.113.1", "tcp", 22).ok
    assert trace(*lab(acl4), "fd00:1::10", "fd00:2::2", "tcp", 22).ok


# ---------------------------------------------------------------- generated firewall config
V6 = [{"action": "permit", "src": "fd00:1::/64", "proto": "tcp", "port": 443, "comment": "v6 web"},
      {"action": "permit", "src": "10.0.1.0/24", "proto": "tcp", "port": 443, "comment": "v4 web"},
      {"action": "permit", "proto": "icmp", "comment": "ping both"}]


def text(vendor, **kw):
    nodes, links = lab(**kw)
    return generate(from_dict({"nodes": nodes, "links": links}), "r", vendor)


def test_nftables_gets_one_table_per_family():
    t = text("linux", acl=V6, acl_default="deny").text()
    v4, v6 = t.split("table ip6 topolab6")[0], t.split("table ip6 topolab6")[1]
    assert "ip saddr 10.0.1.0/24" in v4 and "ip6 saddr" not in v4 and "ip saddr fd00" not in t
    assert "ip6 saddr fd00:1::/64" in v6 and "10.0.1.0/24" not in v6.split("table ip topolab_nat")[0]
    assert "meta l4proto icmp accept" in v4 and "meta l4proto icmpv6 accept" in v6      # an any/any rule lands in both


def test_vyos_and_routeros_split_the_families():
    v = text("vyos", acl=V6, acl_default="deny").text()
    assert "set firewall ipv6 forward filter" in v and "set firewall ipv6 forward filter rule 10 source address fd00:1::/64" in v
    assert "protocol icmpv6" in v and "set firewall ipv4 forward filter rule 10 source address 10.0.1.0/24" in v
    assert "source address fd00" not in v.split("firewall ipv6")[0]
    r = text("routeros", acl=V6, acl_default="deny").text()
    assert "/ipv6 firewall filter add chain=forward action=accept src-address=fd00:1::/64" in r
    assert "/ip firewall filter add chain=forward action=accept src-address=10.0.1.0/24" in r and "protocol=icmpv6" in r


def test_pfsense_marks_ipv6_rules():
    t = text("pfsense", acl=V6).text()
    assert "from fd00:1::/64" in t and "[Address Family: IPv6]" in t
    assert "from 10.0.1.0/24 to any port 443   (v4 web)" in t


def test_no_ipv6_table_for_an_ipv4_only_node():
    nodes, links = lab(acl=[{"action": "deny", "src": "10.0.1.0/24", "proto": "tcp", "port": 22}])
    for n in nodes:
        for i in n["interfaces"]:
            i["addresses"] = [a for a in i["addresses"] if ":" not in a]
        n.pop("gateway6", None)
    t = generate(from_dict({"nodes": nodes, "links": links}), "r", "linux").text()
    assert "ip6" not in t
    assert "ipv6" not in generate(from_dict({"nodes": nodes, "links": links}), "r", "vyos").text()


def test_mixed_family_rule_is_flagged_and_left_out():
    acl = [{"action": "deny", "src": "10.0.1.0/24", "dst": "fd00:2::/64"}]
    nodes, links = lab(acl)
    assert "ACL-FAMILY-MIX" in {d.code for d in validate(build(nodes, links).t)}
    assert "10.0.1.0/24" not in generate(from_dict({"nodes": nodes, "links": links}), "r", "linux").text().split("topolab_nat")[0]


# ---------------------------------------------------------------- NAT policy
def test_masquerade_everything_by_default():
    assert trace(*lab(), "10.0.1.10", "203.0.113.1").nats


def test_nat_sources_limits_the_masquerade():
    assert trace(*lab(nat_sources={"wan": ["10.0.1.0/24"]}), "10.0.1.10", "203.0.113.1").nats
    t = trace(*lab(nat_sources={"wan": ["10.0.9.0/24"]}), "10.0.1.10", "203.0.113.1")
    assert not t.nats and t.src_ip == "10.0.1.10"


def test_nat_exempt_keeps_the_real_address():
    ex = [{"dst": "203.0.113.0/30", "comment": "partner"}]
    t = trace(*lab(nat_exempt=ex), "10.0.1.10", "203.0.113.1")
    assert not t.nats and t.src_ip == "10.0.1.10"
    ex = [{"src": "10.0.7.0/24"}]                                         # a different source: still masqueraded
    assert trace(*lab(nat_exempt=ex), "10.0.1.10", "203.0.113.1").nats


def test_nat_config_for_each_platform():
    kw = dict(nat_sources={"wan": ["10.0.1.0/24", "fd00:1::/64"]}, nat_exempt=[{"src": "10.0.1.0/24", "dst": "192.0.2.0/24"}])
    n = text("linux", **kw)
    t = n.text()
    assert 'oifname "wan" ip saddr 10.0.1.0/24 ip daddr 192.0.2.0/24 accept   # no NAT' in t
    assert 'oifname "wan" ip saddr 10.0.1.0/24 masquerade' in t and "fd00:1::/64 masquerade" not in t
    assert t.index("accept   # no NAT") < t.index("ip saddr 10.0.1.0/24 masquerade")        # the exemption comes first
    assert "IPv4 only" in " ".join(n.notes)
    v = text("vyos", **kw).text()
    assert "source address 10.0.1.0/24" in v and "destination address 192.0.2.0/24" in v and "set nat source rule 100 exclude" in v
    assert "set nat source rule 110 translation address masquerade" in v
    r = text("routeros", **kw).text()
    assert "src-address=10.0.1.0/24 dst-address=192.0.2.0/24 action=accept" in r and "src-address=10.0.1.0/24 action=masquerade" in r
    p = text("pfsense", **kw).text()
    assert "Do not NAT" in p and "wan: 10.0.1.0/24, fd00:1::/64" in p
    plain = text("vyos").text()
    assert "exclude" not in plain and "set nat source rule 100 translation address masquerade" in plain


def test_nat_checks_and_validation():
    d = {x.code for x in validate(build(*lab(nat=("wan",), nat_sources={"lan": ["10.0.1.0/24"]})).t)}
    assert "NAT-SOURCES-NO-NAT" in d
    d = {x.code for x in validate(build(*lab(nat=(), nat_exempt=[{"dst": "192.0.2.0/24"}])).t)}
    assert "NAT-EXEMPT-NO-NAT" in d
    d = {x.code for x in validate(build(*lab(nat_exempt=[{}])).t)}
    assert "NAT-EXEMPT-ALL" in d
    assert not {x.code for x in validate(build(*lab(nat_sources={"wan": ["10.0.1.0/24"]}, nat_exempt=[{"dst": "192.0.2.0/24"}])).t) if x.code.startswith("NAT-")}
    with pytest.raises(ValidationError):
        Node(name="x", role="router", nat=["wan"], nat_sources={"wan": []})
    with pytest.raises(ValidationError):
        Node(name="x", role="router", nat=["wan"], nat_sources={"wan": ["not-a-net"]})
    with pytest.raises(ValidationError):
        Node(name="x", role="router", nat=["wan"], nat_exempt=[{"dst": "nope"}])


def test_example_is_clean_and_generates_both_families():
    from topolab.loader import load
    t = load("examples/dual-stack-nat.topology.yaml")
    assert not [d for d in validate(t) if d.level in ("error", "warning")]
    nft = generate(t, "edge", "linux").text()
    assert "table ip6 topolab6" in nft and "ip6 saddr fd00:1::/64" in nft and 'oifname "wan" ip saddr 10.0.1.0/24 masquerade' in nft
    assert 'oifname "partner" ip daddr 192.0.2.0/30 accept   # no NAT' in nft
