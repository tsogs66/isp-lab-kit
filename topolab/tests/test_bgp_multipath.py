"""BGP multipath: equal paths are all installed up to maximum_paths."""
from conftest import build
from test_bgp import dual_homed
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def vias(nodes, links, node="c", pfx="10.9.0.0/24"):
    net = build(nodes, links)
    return sorted(r.via for r in Router(net.state()).rib[node] if str(r.net) == pfx and r.src == "bgp"), net


def multi(n, **kw):
    nodes, links = dual_homed(**kw)
    next(x for x in nodes if x["name"] == "c")["bgp"]["maximum_paths"] = n
    return nodes, links


def test_default_installs_a_single_path():
    assert vias(*dual_homed())[0] == ["10.0.1.1"]


def test_two_equal_paths_are_both_installed():
    v, net = vias(*multi(2))
    assert v == ["10.0.1.1", "10.0.2.1"]
    paths = Router(net.state()).paths("cust", "srv")
    assert any("pa" in p for p in paths) and any("pb" in p for p in paths)


def test_a_worse_path_is_not_added():
    assert vias(*multi(2, pref_a=200))[0] == ["10.0.1.1"]          # local-pref makes pa strictly better
    nodes, links = multi(2)
    up = next(x for x in nodes if x["name"] == "up")
    next(x for x in up["bgp"]["neighbors"] if x["peer"] == "10.0.4.1")["prepend"] = 2    # the route via pb gets a longer AS path
    assert vias(nodes, links)[0] == ["10.0.1.1"]


def test_maximum_paths_caps_the_count():
    assert len(vias(*multi(1))[0]) == 1


def test_native_config_has_maximum_paths():
    nodes, links = multi(2)
    t = from_dict({"nodes": nodes, "links": links})
    assert "maximum-paths 2" in str(generate(t, "c", "linux").__dict__)
    assert "maximum-paths ebgp 2" in str(generate(t, "c", "vyos").__dict__)
