"""Static route lint: duplicates and routes hidden behind a connected network."""
from test_ecmp import diamond
from topolab.checks import validate
from topolab.loader import from_dict


def codes(extra):
    nodes, links = diamond()
    a = next(n for n in nodes if n["name"] == "a")
    a["routes"] = extra
    return [d.code for d in validate(from_dict({"nodes": nodes, "links": links}))]


def test_a_duplicate_route_is_flagged_once():
    r = {"prefix": "172.16.0.0/16", "via": "10.0.1.2"}
    assert codes([r, dict(r)]).count("ROUTE-DUP") == 1
    assert "ROUTE-DUP" not in codes([r])


def test_same_prefix_with_a_different_next_hop_is_a_valid_backup():
    assert "ROUTE-DUP" not in codes([{"prefix": "172.16.0.0/16", "via": "10.0.1.2"},
                                     {"prefix": "172.16.0.0/16", "via": "10.0.2.2", "distance": 200}])


def test_a_static_route_for_a_connected_network_is_never_used():
    hit = codes([{"prefix": "10.1.0.0/24", "via": "10.0.1.2"}])     # a's own LAN
    assert "ROUTE-SHADOWED" in hit
    assert "ROUTE-SHADOWED" not in codes([{"prefix": "172.16.0.0/16", "via": "10.0.1.2"}])
