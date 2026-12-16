"""The router's own (input) policy in both IP families: management_allow, BGP peers and ICMPv6."""
from pathlib import Path

from topolab.checks import validate
from topolab.loader import from_dict
from topolab.nativecfg import _local_rules, generate

MG = [{"src": "10.9.0.0/24", "port": 22, "comment": "v4 admin"}, {"src": "fd00:9::/64", "port": 22, "comment": "v6 admin"},
      {"src": "any", "proto": "udp", "port": 161, "comment": "snmp"}]


def topo(v6=True, mgmt=MG, peer="192.0.2.2"):
    addrs = ["192.0.2.1/30"] + (["2001:db8::1/64"] if v6 else [])
    r = {"name": "r", "role": "router", "management_allow": mgmt, "interfaces": [{"name": "up", "addresses": addrs}],
         "bgp": {"enabled": True, "asn": 65001, "neighbors": [{"peer": peer, "remote_as": 65000}]}}
    return from_dict({"nodes": [r, {"name": "p", "role": "isp", "bgp": {"enabled": True, "asn": 65000, "neighbors": [{"peer": "192.0.2.1", "remote_as": 65001}]},
                                    "interfaces": [{"name": "d", "addresses": ["192.0.2.2/30"]}]}], "links": [{"a": "r:up", "b": "p:d"}]})


def test_rules_are_split_by_family():
    n = next(x for x in topo().nodes if x.name == "r")
    v4 = [(w, s) for w, p, pt, s, c in _local_rules(n, 4)]
    v6 = [(w, s) for w, p, pt, s, c in _local_rules(n, 6)]
    assert ("mgmt", "10.9.0.0/24") in v4 and ("mgmt", "fd00:9::/64") not in v4
    assert ("mgmt", "fd00:9::/64") in v6 and ("mgmt", "10.9.0.0/24") not in v6
    assert ("mgmt", None) in v4 and ("mgmt", None) in v6                 # `any` applies to both
    assert ("bgp", "192.0.2.2") in v4 and not any(w == "bgp" for w, _ in v6)
    assert ("ospf", None) not in v6
    icmp6 = [p for w, p, *_ in _local_rules(n, 6) if w == "icmp"]
    assert icmp6 == ["icmpv6"]


def cfg(vendor, t=None):
    return generate(t or topo(), "r", vendor).text()


def test_nftables_has_two_input_tables():
    t = cfg("linux")
    assert "table ip topolab_in {" in t and "table ip6 topolab_in6 {" in t
    v6 = t.split("table ip6 topolab_in6")[1]
    assert "ip6 saddr fd00:9::/64 tcp dport 22" in v6 and "meta l4proto icmpv6 accept" in v6 and "192.0.2.2" not in v6 and "10.9.0.0" not in v6
    v4 = t.split("table ip topolab_in")[1].split("table ip6")[0]
    assert "ip saddr 10.9.0.0/24" in v4 and "fd00:9" not in v4


def test_vyos_routeros_pfsense():
    v = cfg("vyos")
    assert "set firewall ipv6 input filter default-action drop" in v and "protocol ipv6-icmp" in v and "source address fd00:9::/64" in v
    assert "source address fd00:9::/64" not in v.split("firewall ipv6 input")[0]
    r = cfg("routeros")
    assert "/ipv6 firewall filter add chain=input" in r and "protocol=icmpv6" in r and "src-address=fd00:9::/64" in r
    p = cfg("pfsense")
    assert "from fd00:9::/64" in p and "[Address Family: IPv6]" in p


def test_ipv4_only_node_gets_no_ipv6_input_table():
    t = topo(v6=False, mgmt=[MG[0], MG[2]])
    assert "topolab_in6" not in cfg("linux", t) and "ipv6 input" not in cfg("vyos", t) and "/ipv6 firewall" not in cfg("routeros", t)


def test_ipv6_source_without_ipv6_address_is_warned():
    codes = {d.code for d in validate(topo(v6=False))}
    assert "MGMT-V6-NO-ADDR" in codes
    assert "MGMT-V6-NO-ADDR" not in {d.code for d in validate(topo())}
    assert "fd00:9" not in cfg("linux", topo(v6=False))


def test_example_validates_and_has_both_halves():
    from topolab.loader import load
    t = load(Path(__file__).parent.parent / "examples" / "ipv6-management.topology.yaml")
    assert not [d for d in validate(t) if d.level in ("error", "warning")]
    out = generate(t, "edge", "linux").text()
    assert "topolab_in6" in out and "SSH from admin IPv6" in out
