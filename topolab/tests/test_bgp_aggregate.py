"""BGP route aggregation: a summary is originated while a more-specific exists; summary-only hides the specifics."""
from conftest import build
from test_bgp import codes, two_as
from topolab.routing import Router


def agg(summary_only=False, networks=("10.1.0.0/24", "10.1.1.0/24")):
    nodes, links = two_as(r1={"networks": list(networks), "aggregates": [{"prefix": "10.1.0.0/16", "summary_only": summary_only}]})
    r1 = next(n for n in nodes if n["name"] == "r1")
    r1["interfaces"].append({"name": "c", "addresses": ["10.1.1.1/24"]})          # a second connected prefix inside the aggregate
    nodes.append({"name": "h3", "role": "server", "gateway": "10.1.1.1", "interfaces": [{"name": "e", "addresses": ["10.1.1.2/24"]}]})
    links.append({"a": "r1:c", "b": "h3:e"})
    return nodes, links


def bgp(net, node="r2"):
    return {str(r.net) for r in Router(net.state()).rib[node] if r.src == "bgp"}


def test_summary_is_advertised_alongside_the_specifics():
    got = bgp(build(*agg()))
    assert {"10.1.0.0/16", "10.1.0.0/24", "10.1.1.0/24"} <= got


def test_summary_only_hides_the_specifics():
    got = bgp(build(*agg(summary_only=True)))
    assert "10.1.0.0/16" in got and not ({"10.1.0.0/24", "10.1.1.0/24"} & got)
    assert build(*agg(summary_only=True)).state().probe("h2", "h1").ok            # the summary still covers h1


def test_no_specifics_means_no_summary_and_a_warning():
    nodes, links = two_as(r1={"networks": [], "aggregates": [{"prefix": "10.1.0.0/16"}]})
    assert "10.1.0.0/16" not in bgp(build(nodes, links))
    assert "BGP-AGGREGATE-INACTIVE" in codes(nodes, links)
    assert "BGP-AGGREGATE-INACTIVE" not in codes(*agg())


def test_summary_goes_away_when_the_last_specific_does():
    net = build(*agg(networks=("10.1.0.0/24",)))
    assert "10.1.0.0/16" in bgp(net)
    nodes, links = agg(networks=())
    assert "10.1.0.0/16" not in bgp(build(nodes, links))


def test_vyos_config():
    from topolab.loader import from_dict
    from topolab.nativecfg import generate
    nodes, links = agg(summary_only=True)
    next(n for n in nodes if n["name"] == "r1")["kind"] = "vyos"
    text = generate(from_dict({"nodes": nodes, "links": links}), "r1").text()
    assert "aggregate-address 10.1.0.0/16 summary-only" in text
