"""ACL lint: shadowed and redundant rules, permit-all."""
from conftest import build
from test_bgp import host
from topolab.checks import validate
from topolab.loader import from_dict


def fw(rules, default="deny"):
    f = {"name": "fw", "role": "firewall", "acl": rules, "acl_default": default,
         "interfaces": [{"name": "a", "addresses": ["10.0.0.1/24"]}, {"name": "b", "addresses": ["10.1.0.1/24"]}]}
    nodes = [host("h1", "10.0.0.2/24", "10.0.0.1"), host("h2", "10.1.0.2/24", "10.1.0.1"), f]
    links = [{"a": "h1:e", "b": "fw:a"}, {"a": "fw:b", "b": "h2:e"}]
    return {"nodes": nodes, "links": links}


def found(rules, **kw):
    return [d for d in validate(from_dict(fw(rules, **kw))) if d.code.startswith("ACL-")]


def test_a_later_rule_inside_an_earlier_one_is_shadowed():
    d = found([{"action": "deny", "src": "10.0.0.0/24", "dst": "any"},
               {"action": "permit", "src": "10.0.0.2/32", "dst": "10.1.0.2/32", "proto": "tcp", "port": 22}])
    assert [x.code for x in d] == ["ACL-SHADOWED"] and "never takes effect" in d[0].message


def test_same_action_is_called_redundant():
    d = found([{"action": "permit", "src": "any", "dst": "10.1.0.0/24", "proto": "tcp"},
               {"action": "permit", "src": "10.0.0.0/24", "dst": "10.1.0.2/32", "proto": "tcp", "port": 80}])
    assert len(d) == 1 and "redundant" in d[0].message


def test_narrower_first_rule_does_not_shadow_a_broader_one():
    assert not found([{"action": "permit", "src": "10.0.0.2/32", "dst": "10.1.0.2/32", "proto": "tcp", "port": 22},
                      {"action": "deny", "src": "10.0.0.0/24", "dst": "any"}])
    # a port rule does not cover a plain ping, and a different port is not covered
    assert not found([{"action": "permit", "proto": "tcp", "port": 80}, {"action": "deny", "proto": "tcp", "port": 443}])
    assert not found([{"action": "permit", "proto": "tcp", "port": 80}, {"action": "deny", "proto": "icmp"}])


def test_permit_all_defeats_default_deny_but_not_default_permit():
    d = found([{"action": "permit"}, {"action": "deny", "dst": "10.1.0.0/24"}])
    assert {x.code for x in d} == {"ACL-PERMIT-ALL", "ACL-SHADOWED"}
    assert "ACL-PERMIT-ALL" not in {x.code for x in found([{"action": "permit"}], default="permit")}


def test_clean_acl_has_no_findings_and_example_is_unchanged():
    assert not found([{"action": "permit", "src": "10.0.0.0/24", "dst": "10.1.0.0/24", "proto": "tcp", "port": 443}])
    from topolab.loader import load
    assert not [x for x in validate(load("examples/isp-lab.topology.yaml")) if x.code.startswith("ACL-")]


def test_a_port_needs_tcp_or_udp():
    d = found([{"action": "permit", "port": 22}])
    assert [x.code for x in d] == ["ACL-PORT-PROTO"] and "no proto" in d[0].message
    d = found([{"action": "permit", "proto": "icmp", "port": 8}])
    assert [x.code for x in d] == ["ACL-PORT-PROTO"] and "icmp" in d[0].message
    assert not found([{"action": "permit", "proto": "tcp", "port": 22}, {"action": "permit", "proto": "udp", "port": 53}])


def test_an_out_of_range_port_is_refused_when_loading():
    import pytest
    with pytest.raises(Exception):
        from_dict(fw([{"action": "permit", "proto": "tcp", "port": 70000}]))
    with pytest.raises(Exception):
        from_dict(fw([{"action": "permit", "proto": "tcp", "port": 0}]))
