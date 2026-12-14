"""OSPF equal-cost multipath and `trace --all`."""
import yaml

from conftest import build
from test_bgp import host, router
from topolab.cli import main
from topolab.reach import blast
from topolab.routing import Router


def diamond():
    """h1 - a - (b | c) - d - h2.  Both middle routers give the same cost."""
    def r(name, ifs):
        x = router(name, ifs)
        x["ospf"] = {}
        return x
    a = r("a", [("lan", "10.1.0.1/24"), ("b", "10.0.1.1/30"), ("c", "10.0.2.1/30")])
    b = r("b", [("a", "10.0.1.2/30"), ("d", "10.0.3.1/30")])
    c = r("c", [("a", "10.0.2.2/30"), ("d", "10.0.4.1/30")])
    d = r("d", [("b", "10.0.3.2/30"), ("c", "10.0.4.2/30"), ("lan", "10.9.0.1/24")])
    nodes = [a, b, c, d, host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.9.0.2/24", "10.9.0.1")]
    links = [{"id": "L1", "a": "h1:e", "b": "a:lan"}, {"id": "L2", "a": "a:b", "b": "b:a"}, {"id": "L3", "a": "a:c", "b": "c:a"},
             {"id": "L4", "a": "b:d", "b": "d:b"}, {"id": "L5", "a": "c:d", "b": "d:c"}, {"id": "L6", "a": "d:lan", "b": "h2:e"}]
    return nodes, links


def test_both_equal_cost_next_hops_are_installed():
    rib = Router(build(*diamond()).state()).rib["a"]
    vias = sorted(r.via for r in rib if str(r.net) == "10.9.0.0/24" and r.src == "ospf")
    assert vias == ["10.0.1.2", "10.0.2.2"]
    assert {r.metric for r in rib if str(r.net) == "10.9.0.0/24"} == {20}


def test_paths_lists_every_equal_cost_path_and_failure_removes_one():
    net = build(*diamond())
    ps = Router(net.state()).paths("h1", "h2")
    assert sorted(ps) == [["h1", "a", "b", "d", "h2"], ["h1", "a", "c", "d", "h2"]]
    one = Router(net.state(failed_nodes=["b"])).paths("h1", "h2")
    assert one == [["h1", "a", "c", "d", "h2"]]
    assert net.state(failed_nodes=["b"]).probe("h1", "h2").ok


def test_no_single_point_of_failure_in_the_middle():
    net = build(*diamond())
    assert not {"node:b", "node:c"} & {i.failed[0] for i in blast(net).spofs}


def test_unequal_costs_keep_a_single_path():
    nodes, links = diamond()
    links = [x for x in links if x["id"] != "L4"]                                    # b-d is gone: b can only reach d through e (one hop longer)
    nodes[1]["interfaces"].append({"name": "x", "addresses": ["10.0.8.1/30"]})
    nodes.append(router("e", [("b", "10.0.8.2/30"), ("d", "10.0.9.1/30")]))
    nodes[-1]["ospf"] = {}
    nodes[3]["interfaces"].append({"name": "e", "addresses": ["10.0.9.2/30"]})
    links += [{"id": "L7", "a": "b:x", "b": "e:b"}, {"id": "L8", "a": "e:d", "b": "d:e"}]
    net = build(nodes, links)
    rib = Router(net.state()).rib["a"]
    assert [r.via for r in rib if str(r.net) == "10.9.0.0/24" and r.src == "ospf"] == ["10.0.2.2"]     # only the shorter side via c
    assert Router(net.state()).paths("h1", "h2") == [["h1", "a", "c", "d", "h2"]]


def test_trace_all_cli(tmp_path, capsys):
    nodes, links = diamond()
    f = tmp_path / "d.yaml"
    f.write_text(yaml.safe_dump({"nodes": nodes, "links": links}))
    assert main(["trace", str(f), "h1", "h2", "--all"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("2 paths h1 -> h2") and "h1 > a > b > d > h2" in out and "h1 > a > c > d > h2" in out
    assert main(["trace", str(f), "h1", "h2", "--all", "--fail-node", "b", "--fail-node", "c"]) == 1
    assert capsys.readouterr().out.startswith("FAIL")
