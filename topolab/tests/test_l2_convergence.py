"""LACP and spanning-tree failover estimates, the checks around them, and the config they produce."""
import copy

import pytest
import yaml
from pydantic import ValidationError

from conftest import build, sw, trunk
from topolab import convergence, nativecfg
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict
from topolab.model import StpConfig


def ring(mode="rstp", hello=2, fd=15, age=20):
    stp = {"enabled": True, "mode": mode, "hello_time": hello, "forward_delay": fd, "max_age": age}
    nodes = [{"name": n, "role": "switch", "stp": {**stp, "priority": p},
              "interfaces": [trunk("p1", [10]), trunk("p2", [10])] + ([{"name": "h", "mode": "access", "vlan": 10}] if n != "B" else [])}
             for n, p in (("A", 4096), ("B", 8192), ("C", 32768))]
    nodes += [{"name": "h1", "role": "host", "interfaces": [{"name": "eth0", "addresses": ["10.0.10.2/24"]}]},
              {"name": "h2", "role": "host", "interfaces": [{"name": "eth0", "addresses": ["10.0.10.3/24"]}]}]
    links = [{"id": "AB", "a": "A:p1", "b": "B:p1"}, {"id": "BC", "a": "B:p2", "b": "C:p1"}, {"id": "CA", "a": "C:p2", "b": "A:p2"},
             {"id": "h1", "a": "h1:eth0", "b": "A:h"}, {"id": "h2", "a": "h2:eth0", "b": "C:h"}]
    return build(nodes, links, intents=[{"name": "h1-h2", "from": "h1", "to": "h2"}])


def one(net, links=(), carrier=True):
    return convergence.estimate(net, [], list(links), carrier=carrier)[0]


def test_rstp_recovers_in_about_a_second_with_carrier():
    o = one(ring(), ["CA"])
    assert o.affected and o.recovered and o.outage_ms == 1050 and "RSTP" in o.mechanism


def test_rstp_without_carrier_waits_for_three_hellos():
    assert one(ring(), ["CA"], carrier=False).outage_ms == 3 * 2000 + 1000
    assert one(ring(hello=1), ["CA"], carrier=False).outage_ms == 3 * 1000 + 1000


def test_classic_stp_is_slow():
    assert one(ring("stp"), ["CA"]).outage_ms == 30000
    assert one(ring("stp"), ["CA"], carrier=False).outage_ms == 50000
    assert one(ring("stp", fd=10, age=10), ["CA"]).outage_ms == 20000


def test_cutting_a_blocked_link_costs_nothing():
    o = one(ring(), ["BC"])
    assert not o.affected and o.outage_ms == 0


def test_spanning_tree_off_means_no_standby_path():
    net = ring()
    for n in net.t.nodes:
        n.stp.enabled = False
    o = one(net, ["CA"])
    assert not o.recovered or "spanning tree is off" in o.mechanism


def test_both_cuts_partition_the_ring():
    o = one(ring(), ["CA", "AB"])
    assert o.affected and not o.recovered


def test_scenario_limit_uses_the_stp_estimate():
    from topolab.reach import run_scenarios
    net = ring()
    net = build([n.model_dump(exclude_none=True) for n in net.t.nodes], [li.model_dump(exclude_none=True) for li in net.t.links],
                intents=[{"name": "h1-h2", "from": "h1", "to": "h2"}],
                scenarios=[{"name": "ca", "fail": ["link:CA"], "expect": [{"intent": "h1-h2", "max_outage_ms": 500}]}])
    r = run_scenarios(net)[0]
    assert not r.passed and any("limit 500 ms" in t for t, _ in r.checks)


def test_model_rules():
    assert StpConfig().mode == "rstp" and StpConfig(mode="stp").forward_delay == 15
    for bad in ({"hello_time": 0}, {"hello_time": 11}, {"forward_delay": 3}, {"max_age": 5}):
        with pytest.raises(ValidationError):
            StpConfig(**bad)


def lag_net(rate_a="slow", rate_b="slow", mode="lacp", speed=1000):
    def mem(name, lag):
        return {"name": name, "lag": lag, "speed": speed}
    nodes = [{"name": "A", "role": "switch", "interfaces": [{"name": "bond0", "type": "lag", "lag_mode": mode, "lacp_rate": rate_a, "mode": "trunk"},
                                                            mem("e1", "bond0"), mem("e2", "bond0")]},
             {"name": "B", "role": "switch", "interfaces": [{"name": "bond0", "type": "lag", "lag_mode": mode, "lacp_rate": rate_b, "mode": "trunk"},
                                                            mem("e1", "bond0"), mem("e2", "bond0")]}]
    links = [{"id": "L1", "a": "A:e1", "b": "B:e1"}, {"id": "L2", "a": "A:e2", "b": "B:e2"}]
    return build(nodes, links)


def test_lag_member_loss_is_not_an_outage():
    r = convergence.lag_impacts(lag_net(), [], ["L1"])
    assert {x["node"] for x in r} == {"A"} or len(r) == 1
    x = r[0]
    assert x["up"] == 1 and x["members"] == 2 and x["mbit_before"] == 2000 and x["mbit_after"] == 1000
    assert x["detect_ms"] == 50 and "keeps running" in x["outage"]


def test_lacp_rate_sets_the_timeout_without_carrier():
    assert convergence.lag_impacts(lag_net("fast", "fast"), [], ["L1"], carrier=False)[0]["detect_ms"] == 3000
    assert convergence.lag_impacts(lag_net("slow", "slow"), [], ["L1"], carrier=False)[0]["detect_ms"] == 90000


def test_static_lag_never_notices_without_carrier():
    r = convergence.lag_impacts(lag_net(mode="static"), [], ["L1"], carrier=False)[0]
    assert r["detect_ms"] is None and "not noticed" in r["mechanism"]


def test_lag_down_and_untouched():
    r = convergence.lag_impacts(lag_net(), [], ["L1", "L2"])[0]
    assert r["up"] == 0 and "down" in r["outage"]
    assert convergence.lag_impacts(lag_net(), [], []) == []


def codes(net):
    return {d.code for d in validate(net.t)}


def test_lacp_rate_mismatch_is_flagged_once():
    net = lag_net("fast", "slow")
    ds = [d for d in validate(net.t) if d.code == "L2-LAG-LACP-RATE"]
    assert len(ds) == 1
    assert "L2-LAG-LACP-RATE" not in codes(lag_net("fast", "fast"))


def test_stp_mode_mismatch_and_classic_info():
    net = ring()
    net.t.nodes[2].stp.mode = "stp"
    assert "STP-MODE-MISMATCH" in codes(net) and "STP-CLASSIC" in codes(net)
    assert "STP-MODE-MISMATCH" not in codes(ring()) and "STP-CLASSIC" not in codes(ring())


def test_config_carries_lacp_rate_and_stp_timers():
    t = lag_net("fast", "fast").t
    t.nodes[0].kind = "vyos"
    assert "lacp-rate fast" in nativecfg.generate(t, "A", "vyos").text()
    assert "lacp_rate fast" in nativecfg.generate(t, "A", "linux").text()
    assert "lacp-rate=1sec" in nativecfg.generate(t, "A", "routeros").text()
    assert "lacp rate fast" in nativecfg.generate(t, "A", "cisco").text()
    assert "lacp-rate" not in nativecfg.generate(lag_net().t, "A", "vyos").text()
    r = ring("stp", hello=1, fd=10, age=12).t
    assert "hello-time 1" in nativecfg.generate(r, "A", "vyos").text() and "forwarding-delay 10" in nativecfg.generate(r, "A", "vyos").text()
    assert "hello_time 100 forward_delay 1000 max_age 1200" in nativecfg.generate(r, "A", "linux").text()
    assert "forward-time 10" in nativecfg.generate(r, "A", "cisco").text()
    assert "forward-delay=10s" in nativecfg.generate(r, "A", "routeros").text()
    d = ring().t
    assert "hello-time" not in nativecfg.generate(d, "A", "vyos").text() and "hello_time" not in nativecfg.generate(d, "A", "linux").text()


def test_cli_prints_lag_lines(tmp_path, capsys):
    f = tmp_path / "l.yaml"
    f.write_text(yaml.safe_dump({"nodes": [n.model_dump(exclude_none=True) for n in lag_net().t.nodes],
                                 "links": [li.model_dump(exclude_none=True) for li in lag_net().t.links]}))
    main(["convergence", str(f), "--fail-link", "L1"])
    out = capsys.readouterr().out
    assert "LAG A:bond0" in out and "1/2 members up" in out and "2000 -> 1000 Mbit/s" in out


def test_web_api_has_lag_rows_only_with_a_failure():
    from topolab import webapi
    net = lag_net()
    text = yaml.safe_dump({"nodes": [n.model_dump(exclude_none=True) for n in net.t.nodes], "links": [li.model_dump(exclude_none=True) for li in net.t.links]})
    assert "lags" not in webapi.analyze(text)
    assert webapi.analyze(text, ["link:L1"])["lags"][0]["up"] == 1
