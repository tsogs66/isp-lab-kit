"""Destination NAT: an inside server published on the firewall's public address."""
import pytest

from conftest import build
from topolab.checks import validate
from topolab.loader import TopologyError, from_dict
from topolab.nativecfg import generate


def topo(pf=None, acl=None):
    """out -- fw (wan 203.0.113.1/24, lan 10.0.0.1/24) -- web (10.0.0.10). `out` has no route to the private LAN, only the public address."""
    fw = {"name": "fw", "role": "firewall", "nat": ["wan"],
          "interfaces": [{"name": "wan", "addresses": ["203.0.113.1/24"]}, {"name": "lan", "addresses": ["10.0.0.1/24"]}],
          "port_forwards": [pf] if pf else [], "acl": acl or []}
    web = {"name": "web", "role": "server", "gateway": "10.0.0.1", "interfaces": [{"name": "e", "addresses": ["10.0.0.10/24"]}]}
    out = {"name": "out", "role": "client", "interfaces": [{"name": "e", "addresses": ["203.0.113.50/24"]}]}
    return {"nodes": [fw, web, out], "links": [{"a": "out:e", "b": "fw:wan"}, {"a": "fw:lan", "b": "web:e"}]}


PF = {"iface": "wan", "port": 443, "to": "10.0.0.10"}


def test_without_a_forward_the_inside_server_is_unreachable_from_outside():
    assert not build(**topo()).state().probe("out", "web", "tcp", 443).ok


def test_forwarded_port_reaches_the_inside_server():
    v = build(**topo(PF)).state().probe("out", "web", "tcp", 443)
    assert v.ok and v.path == ["out", "fw", "web"] and v.dst_ip == "203.0.113.1"


def test_other_ports_and_protocols_are_not_forwarded():
    net = build(**topo(PF))
    assert not net.state().probe("out", "web", "tcp", 80).ok
    assert not net.state().probe("out", "web", "udp", 443).ok
    assert not net.state().probe("out", "web").ok            # a plain ping to the server still has no route


def test_to_port_translation_and_acl_after_translation():
    acl = [{"action": "permit", "dst": "10.0.0.10", "proto": "tcp", "port": 8443}]
    d = topo({"iface": "wan", "port": 443, "to": "10.0.0.10", "to_port": 8443}, acl=acl)
    d["nodes"][0]["acl_default"] = "deny"
    assert build(**d).state().probe("out", "web", "tcp", 443).ok       # the firewall rule sees the translated port
    d2 = topo({"iface": "wan", "port": 443, "to": "10.0.0.10", "to_port": 8443}, acl=[{"action": "permit", "dst": "10.0.0.10", "proto": "tcp", "port": 443}])
    d2["nodes"][0]["acl_default"] = "deny"
    assert not build(**d2).state().probe("out", "web", "tcp", 443).ok


def test_checks_catch_a_bad_interface_or_target():
    codes = lambda d: {x.code for x in validate(from_dict(d))}
    assert "DNAT-IFACE" in codes(topo({"iface": "nope", "port": 443, "to": "10.0.0.10"}))
    assert "DNAT-TARGET" in codes(topo({"iface": "wan", "port": 443, "to": "10.0.0.99"}))
    assert not {"DNAT-IFACE", "DNAT-TARGET"} & codes(topo(PF))


def test_bad_port_is_rejected():
    with pytest.raises(TopologyError):
        from_dict(topo({"iface": "wan", "port": 70000, "to": "10.0.0.10"}))


def test_native_config():
    t = from_dict(topo(PF))
    assert "set nat destination rule 10 translation address 10.0.0.10" in str(generate(t, "fw", "vyos").__dict__)
    assert "action=dst-nat to-addresses=10.0.0.10" in str(generate(t, "fw", "routeros").__dict__)
    assert 'tcp dport 443 dnat to 10.0.0.10' in str(generate(t, "fw", "linux").__dict__)
    assert "Port Forward" in str(generate(t, "fw", "pfsense").__dict__)


def test_the_same_port_forwarded_twice_is_an_error():
    d = topo(PF)
    d["nodes"][0]["port_forwards"].append({"iface": "wan", "port": 443, "to": "10.0.0.11"})
    hits = [x for x in validate(from_dict(d)) if x.code == "DNAT-DUP"]
    assert len(hits) == 1 and hits[0].level == "error"
    d2 = topo(PF)
    d2["nodes"][0]["port_forwards"].append({"iface": "wan", "port": 443, "proto": "udp", "to": "10.0.0.10"})   # other protocol: fine
    assert not [x for x in validate(from_dict(d2)) if x.code == "DNAT-DUP"]


def test_a_service_port_must_be_a_real_port():
    d = topo()
    d["nodes"][1]["services"] = [{"name": "web", "port": 70000}]
    with pytest.raises(Exception):
        from_dict(d)
