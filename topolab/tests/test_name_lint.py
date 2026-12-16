"""Duplicate HA group / scenario names and repeated HA members."""
from test_ecmp import diamond
from topolab.checks import validate
from topolab.loader import from_dict


def codes(**extra):
    nodes, links = diamond()
    return [d.code for d in validate(from_dict({"nodes": nodes, "links": links, **extra}))]


def test_duplicate_ha_group_names_are_an_error():
    g = {"name": "g", "protocol": "none", "members": ["b", "c"]}
    assert codes(ha_groups=[g, {**g, "members": ["a", "d"]}]).count("REF-DUP-NAME") == 1
    assert "REF-DUP-NAME" not in codes(ha_groups=[g, {**g, "name": "g2", "members": ["a", "d"]}])


def test_duplicate_scenario_names_are_an_error():
    s = {"name": "lose-b", "fail": ["node:b"]}
    assert codes(scenarios=[s, dict(s)]).count("REF-DUP-NAME") == 1
    assert "REF-DUP-NAME" not in codes(scenarios=[s])


def test_a_member_listed_twice_in_an_ha_group():
    assert codes(ha_groups=[{"name": "g", "protocol": "none", "members": ["b", "b", "c"]}]).count("REF-HA-DUP-MEMBER") == 1
    assert "REF-HA-DUP-MEMBER" not in codes(ha_groups=[{"name": "g", "protocol": "none", "members": ["b", "c"]}])
