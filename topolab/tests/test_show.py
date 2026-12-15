"""`topolab routes` and `topolab trace`."""
import json

import yaml

from conftest import build
from test_bgp import two_as
from topolab.cli import main
from topolab.routing import Router


def write(tmp_path):
    nodes, links = two_as()
    f = tmp_path / "t.yaml"
    f.write_text(yaml.safe_dump({"nodes": nodes, "links": links}))
    return str(f)


def test_routes_shows_connected_and_bgp(tmp_path, capsys):
    assert main(["routes", write(tmp_path), "--node", "r1"]) == 0
    out = capsys.readouterr().out
    assert "C    10.1.0.0/24" in out and "directly connected" in out
    assert "B    10.3.0.0/24" in out and "[20/1] via 10.2.0.2" in out
    assert "neighbor 10.2.0.2" in out and "Established" in out and "path 65002" in out


def test_routes_json_and_failed_peer(tmp_path, capsys):
    assert main(["routes", write(tmp_path), "--node", "r1", "--fail-node", "r2", "--json"]) == 0
    d = json.loads(capsys.readouterr().out)["r1"]
    assert d["bgp"]["peers"][0]["state"] == "Idle"
    assert not any(r["protocol"] == "bgp" for r in d["routes"])


def test_routes_without_a_node_lists_only_forwarding_nodes(tmp_path, capsys):
    main(["routes", write(tmp_path)])
    out = capsys.readouterr().out
    assert "r1:" in out and "r2:" in out and "h1:" not in out


def test_trace_ok_and_fail_exit_codes(tmp_path, capsys):
    f = write(tmp_path)
    assert main(["trace", f, "h1", "h2"]) == 0
    assert "h1 > r1 > r2 > h2" in capsys.readouterr().out
    assert main(["trace", f, "h1", "h2", "--fail-node", "r2"]) == 1
    assert capsys.readouterr().out.startswith("FAIL")


def test_unknown_node_or_link_is_a_usage_error(tmp_path, capsys):
    f = write(tmp_path)
    assert main(["trace", f, "h1", "nope"]) == 2
    assert main(["routes", f, "--node", "nope"]) == 2
    try:
        main(["routes", f, "--fail-link", "zzz"])
    except SystemExit as e:
        assert e.code == 2


def test_table_dedupes_and_flags_dead_next_hop():
    net = build(*two_as())
    rows = Router(net.state(failed_nodes=["r2"])).table("r1")
    assert all(r["protocol"] != "bgp" for r in rows)
    keys = [(r["prefix"], r["protocol"], r["via"]) for r in rows]
    assert len(keys) == len(set(keys))
