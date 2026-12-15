"""Per-flow ECMP: a flow hashes onto one equal-cost next hop; many flows spread over the paths."""
from conftest import build
from test_ecmp import diamond
from topolab.cli import main
from topolab.routing import Router


def test_default_is_still_the_first_next_hop():
    rt = Router(build(*diamond()).state())
    first = rt.probe("h1", "h2").path
    assert all(rt.probe("h1", "h2").path == first for _ in range(5))


def test_a_flow_is_stable_and_flows_spread_over_both_paths():
    rt = Router(build(*diamond()).state())
    sp = rt.spread("h1", "h2", flows=64)
    assert sp["failed"] == 0 and sum(sp["paths"].values()) == 64
    assert set(sp["paths"]) == {"h1 > a > b > d > h2", "h1 > a > c > d > h2"}
    assert all(n >= 10 for n in sp["paths"].values())          # neither path starved
    assert rt.spread("h1", "h2", flows=64) == sp                # deterministic


def test_spread_with_one_path_and_after_a_failure():
    sp = Router(build(*diamond()).state(failed_nodes=["b"])).spread("h1", "h2", flows=16)
    assert sp["paths"] == {"h1 > a > c > d > h2": 16}


def test_reply_still_works_with_flow_hashing():
    rt = Router(build(*diamond()).state())
    rt.flow = 7
    assert rt.probe("h1", "h2").ok and rt.probe("h2", "h1").ok


def test_cli_flows(tmp_path, capsys):
    import yaml
    nodes, links = diamond()
    f = tmp_path / "t.yaml"
    f.write_text(yaml.safe_dump({"nodes": nodes, "links": links}))
    assert main(["trace", str(f), "h1", "h2", "--flows", "32"]) == 0
    out = capsys.readouterr().out
    assert "32 flows h1 -> h2: 2 paths used" in out
