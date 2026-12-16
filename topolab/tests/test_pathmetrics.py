"""Per-link latency / bandwidth and the path report."""
import json

import yaml

from conftest import build
from test_ecmp import diamond
from topolab import pathmetrics
from topolab.cli import main
from topolab.routing import Router


def sized():
    nodes, links = diamond()
    spec = {"L1": (1, 1000), "L2": (5, 1000), "L3": (20, 100), "L4": (5, 10000), "L5": (20, 100), "L6": (1, 1000)}
    for l in links:
        l["latency_ms"], l["bandwidth_mbps"] = spec[l["id"]]
    return nodes, links


def test_latency_sums_and_bottleneck_is_narrowest_link():
    net = build(*sized())
    m = pathmetrics.measure(net, ["h1", "a", "b", "d", "h2"])
    assert m["one_way_ms"] == 12 and m["rtt_ms"] == 24
    assert m["bottleneck_mbps"] == 1000
    m2 = pathmetrics.measure(net, ["h1", "a", "c", "d", "h2"])
    assert m2["one_way_ms"] == 42 and m2["bottleneck_mbps"] == 100 and m2["bottleneck"] in ("a-c", "c-d")


def test_unset_figures_are_reported_not_invented():
    nodes, links = diamond()
    m = pathmetrics.measure(build(nodes, links), ["h1", "a", "b", "d", "h2"])
    assert m["one_way_ms"] == 0 and m["bottleneck_mbps"] is None
    assert len(m["unmeasured"]) == 4
    assert "unknown" in pathmetrics.render(m)


def test_failed_cable_is_not_used_for_the_hop():
    nodes, links = sized()
    net = build(nodes, links)
    hs = pathmetrics.hops(net, ["a", "b"], failed_links=frozenset({"L2"}))
    assert hs[0]["links"] == [] and hs[0]["latency_ms"] is None


def test_trace_prints_and_json_carries_metrics(tmp_path, capsys):
    nodes, links = sized()
    f = tmp_path / "t.yaml"
    f.write_text(yaml.safe_dump({"nodes": nodes, "links": links}))
    assert main(["trace", str(f), "h1", "h2", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["metrics"]["one_way_ms"] in (12, 42)
    assert main(["trace", str(f), "h1", "h2", "--all"]) == 0
    txt = capsys.readouterr().out
    assert "[12 ms, 1000 Mbit/s]" in txt and "[42 ms, 100 Mbit/s]" in txt


def test_link_bandwidth_above_the_port_speed_is_flagged():
    from topolab.checks import validate
    from topolab.loader import from_dict
    nodes, links = sized()
    for n in nodes:
        if n["name"] == "a":
            for i in n["interfaces"]:
                if i["name"] == "b":
                    i["speed"] = 1000          # L2 is 1000 Mbit/s on a:b, but the link claims more below
    for l in links:
        if l["id"] == "L2":
            l["bandwidth_mbps"] = 10000
    codes = [(d.code, d.where) for d in validate(from_dict({"nodes": nodes, "links": links}))]
    assert [w for c, w in codes if c == "L2-BW-SPEED"] and all("L2" in w for c, w in codes if c == "L2-BW-SPEED")
    for l in links:
        if l["id"] == "L2":
            l["bandwidth_mbps"] = 1000
    assert "L2-BW-SPEED" not in {d.code for d in validate(from_dict({"nodes": nodes, "links": links}))}
