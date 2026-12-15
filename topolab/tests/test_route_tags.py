"""Route tags: a static route can be kept out of redistribution by its tag."""
from conftest import build
from test_ecmp import diamond
from topolab.nativecfg import generate
from topolab.routing import Router


def make(tags, deny=()):
    nodes, links = diamond()
    a = next(n for n in nodes if n["name"] == "a")
    a["routes"] = [{"prefix": "172.16.0.0/16", "via": "10.0.1.2", "tag": 100},
                   {"prefix": "172.17.0.0/16", "via": "10.0.1.2", "tag": 200},
                   {"prefix": "172.18.0.0/16", "via": "10.0.1.2"}]
    a["ospf"]["redistribute"] = ["static"]
    a["ospf"]["redistribute_deny_tags"] = list(tags)
    return nodes, links


def seen(nodes, links):
    rib = Router(build(nodes, links).state()).rib["d"]
    return {str(r.net) for r in rib if r.src == "ospf"}


def test_without_a_deny_tag_every_static_route_is_redistributed():
    s = seen(*make([]))
    assert {"172.16.0.0/16", "172.17.0.0/16", "172.18.0.0/16"} <= s


def test_a_denied_tag_keeps_only_those_routes_out():
    s = seen(*make([100]))
    assert "172.16.0.0/16" not in s
    assert {"172.17.0.0/16", "172.18.0.0/16"} <= s


def test_untagged_routes_are_never_matched_by_a_tag_filter():
    s = seen(*make([0]))
    assert "172.18.0.0/16" in s


def test_native_configs_carry_the_tag_and_the_route_map():
    nodes, links = make([100])
    net = build(nodes, links)
    txt = generate(net.t, "a", "vyos").text() if hasattr(generate(net.t, "a", "vyos"), "text") else str(generate(net.t, "a", "vyos"))
    assert "static route 172.16.0.0/16 tag 100" in txt
    assert "route-map REDIS-OSPF rule 1 match tag 100" in txt
    assert "redistribute static route-map REDIS-OSPF" in txt
