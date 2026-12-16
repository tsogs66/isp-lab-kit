"""`topolab diff`: what a change does to links, routes, intents, diagnostics and single points of failure."""
import copy
import json
from pathlib import Path

import yaml

from topolab.cli import main
from topolab.diffing import diff

EX = Path(__file__).parent.parent / "examples" / "bgp-multihome.topology.yaml"


def nets(mutate):
    from topolab.loader import from_dict
    from topolab.net import Net
    base = yaml.safe_load(EX.read_text())
    new = copy.deepcopy(base)
    mutate(new)
    return Net(from_dict(base)), Net(from_dict(new))


def test_identical_topologies_have_no_differences():
    a, b = nets(lambda d: None)
    d = diff(a, b)
    assert d["regressions"] == [] and d["links"] == {"added": [], "removed": []} and d["routes"] == {}


def test_removing_the_backup_link_creates_spofs_and_diagnostics():
    a, b = nets(lambda d: d.update(links=[x for x in d["links"] if x["id"] != "L3"]))
    r = diff(a, b)
    assert r["links"]["removed"] == [["isp-b:cust", "site-gw:to-b"]]
    assert {"node:isp-a", "link:L2"} <= set(r["spofs"]["new"])
    assert any(x["code"] == "BGP-PEER-DOWN" for x in r["diagnostics"]["new"])
    assert r["regressions"] and not r["intents"]["broken"]          # still reachable through ISP A, just no longer redundant


def test_a_broken_intent_is_a_regression():
    def cut(d):
        d["links"] = [x for x in d["links"] if x["id"] not in ("L2", "L3")]
    r = diff(*nets(cut))
    assert [x["name"] for x in r["intents"]["broken"]] == ["pc-web", "web-pc"]
    assert any("pc-web" in x for x in r["regressions"])


def test_a_changed_preference_is_reported_as_a_reroute():
    def prefer_b(d):
        gw = next(n for n in d["nodes"] if n["name"] == "site-gw")
        gw["bgp"]["neighbors"][0]["local_pref"] = 100
        gw["bgp"]["neighbors"][1]["local_pref"] = 300
        gw["bgp"]["neighbors"][1]["prepend"] = 0
    r = diff(*nets(prefer_b))
    p = next(x for x in r["intents"]["rerouted"] if x["name"] == "pc-web")
    assert "isp-a" in p["old"] and "isp-b" in p["new"]
    assert r["routes"]["site-gw"]["added"] and r["regressions"] == []


def test_added_node_is_listed():
    def add(d):
        d["nodes"].append({"name": "pc2", "role": "client", "gateway": "10.10.0.1", "interfaces": [{"name": "eth0", "addresses": ["10.10.0.3/24"]}]})
        d["links"].append({"id": "L7", "a": "pc2:eth0", "b": "site-gw:lan"})
    assert diff(*nets(add))["nodes"]["added"] == ["pc2"]


def test_cli_exit_codes_and_json(tmp_path, capsys):
    old = tmp_path / "old.yaml"
    new = tmp_path / "new.yaml"
    old.write_text(EX.read_text())
    d = yaml.safe_load(EX.read_text())
    d["links"] = [x for x in d["links"] if x["id"] != "L2"]
    new.write_text(yaml.safe_dump(d, sort_keys=False))
    assert main(["diff", str(old), str(old)]) == 0
    assert "no differences" in capsys.readouterr().out
    assert main(["diff", str(old), str(new), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["links"]["removed"]
    assert main(["diff", str(old), str(new)]) == 1
    assert "regressions:" in capsys.readouterr().out


def _sized_pair(old_lat, new_lat, **intent):
    import copy as _c
    from conftest import build
    from test_pathmetrics import sized
    nodes, links = sized()
    d = {"nodes": nodes, "links": links, "intents": [{"name": "app", "from": "h1", "to": "h2", **intent}]}
    new = _c.deepcopy(d)
    for lk in d["links"]:
        if lk.get("latency_ms") is not None and lk["id"] == "L2":
            lk["latency_ms"] = old_lat
    for lk in new["links"]:
        if lk["id"] == "L2":
            lk["latency_ms"] = new_lat
    return build(**d), build(**new)


def test_diff_reports_a_round_trip_change_on_an_unchanged_path():
    a, b = _sized_pair(5, 8)
    r = diff(a, b)
    x = next(i for i in r["intents"]["latency"] if i["name"] == "app")
    assert x["new_ms"] > x["old_ms"]
    from topolab.diffing import render
    assert "slower" in render(r)


def test_diff_flags_a_latency_target_that_a_change_now_misses():
    a, b = _sized_pair(5, 50, max_rtt_ms=30)
    r = diff(a, b)
    assert [i["name"] for i in r["intents"]["broken"]] == ["app"]
    assert "above the 30 ms limit" in r["intents"]["broken"][0]["reason"]
    assert any("app" in x for x in r["regressions"])
    assert not diff(a, a)["intents"]["latency"]
