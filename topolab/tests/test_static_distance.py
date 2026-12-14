"""Floating static routes: a static route with a higher administrative distance backs up a dynamic protocol."""
from conftest import build
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def r(name, ifs, **kw):
    return {"name": name, "role": "router", "interfaces": [{"name": n, "addresses": a} for n, a in ifs], **kw}


def host(name, ip, gw):
    return {"name": name, "role": "server", "gateway": gw, "interfaces": [{"name": "e", "addresses": [ip]}]}


def topo(distance):
    """a --(10.0.1.0/30, OSPF)-- b, and a backup path a -- c -- b (c is static-only). b owns the LAN 10.9.0.0/24.
    a also has a static route to the LAN via c with the given distance."""
    a = r("a", [("lan", ["10.1.0.1/24"]), ("p", ["10.0.1.1/30"]), ("q", ["10.0.2.1/30"])], ospf={"networks": ["10.1.0.0/24", "10.0.1.0/30"]},
          routes=[{"prefix": "10.9.0.0/24", "via": "10.0.2.2", "distance": distance}])
    b = r("b", [("lan", ["10.9.0.1/24"]), ("p", ["10.0.1.2/30"]), ("r", ["10.0.3.2/30"])], ospf={"networks": ["10.9.0.0/24", "10.0.1.0/30"]},
          routes=[{"prefix": "10.1.0.0/24", "via": "10.0.3.1", "distance": 200}])
    c = r("c", [("x", ["10.0.2.2/30"]), ("y", ["10.0.3.1/30"])], routes=[{"prefix": "10.9.0.0/24", "via": "10.0.3.2"}, {"prefix": "10.1.0.0/24", "via": "10.0.2.1"}])
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("srv", "10.9.0.2/24", "10.9.0.1"), a, b, c]
    links = [{"a": "h1:e", "b": "a:lan"}, {"id": "PRIMARY", "a": "a:p", "b": "b:p"}, {"a": "a:q", "b": "c:x"}, {"a": "c:y", "b": "b:r"},
             {"a": "b:lan", "b": "srv:e"}]
    return nodes, links


def best(net, node="a", pfx="10.9.0.0/24", **fail):
    return next((x.src, x.via) for x in Router(net.state(**fail)).rib[node] if str(x.net) == pfx)


def test_floating_static_stays_behind_ospf():
    assert best(build(*topo(200))) == ("ospf", "10.0.1.2")


def test_default_distance_static_beats_ospf():
    assert best(build(*topo(1))) == ("static", "10.0.2.2")


def test_floating_static_takes_over_when_the_ospf_path_dies():
    net = build(*topo(200))
    assert best(net, failed_links={"PRIMARY"}) == ("static", "10.0.2.2")
    assert net.state(failed_links={"PRIMARY"}).probe("h1", "srv").ok


def test_distance_is_validated():
    import pytest
    from topolab.loader import TopologyError
    nodes, links = topo(0)
    with pytest.raises(TopologyError):
        from_dict({"nodes": nodes, "links": links})


def test_native_config_carries_the_distance():
    nodes, links = topo(200)
    t = from_dict({"nodes": nodes, "links": links})
    assert "next-hop 10.0.2.2 distance 200" in str(generate(t, "a", "vyos").__dict__)
    assert "distance=200" in str(generate(t, "a", "routeros").__dict__)
