"""Intents can require a maximum round-trip latency and a minimum bandwidth."""
from conftest import build
from test_ecmp import diamond
from test_pathmetrics import sized
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.reach import blast


def topo(**intent):
    nodes, links = sized()          # both paths: via b = 12 ms one way, 1000 Mbit/s; via c = 42 ms, 100 Mbit/s
    return {"nodes": nodes, "links": links, "intents": [{"name": "app", "from": "h1", "to": "h2", **intent}]}


def codes(d):
    return {x.code for x in validate(from_dict(d))}


def test_met_target_is_clean():
    assert "INT-SLA" not in codes(topo(max_rtt_ms=30, min_bandwidth_mbps=500))


def test_latency_and_bandwidth_misses_are_errors():
    assert "INT-SLA" in codes(topo(max_rtt_ms=10))
    assert "INT-SLA" in codes(topo(min_bandwidth_mbps=5000))


def test_unset_figures_never_fail_an_intent():
    nodes, links = diamond()
    d = {"nodes": nodes, "links": links, "intents": [{"name": "app", "from": "h1", "to": "h2", "max_rtt_ms": 1, "min_bandwidth_mbps": 100000}]}
    assert "INT-SLA" not in codes(d)          # no link sets latency or bandwidth: nothing to measure


def test_a_failure_that_forces_the_slow_path_breaks_the_target():
    net = build(**topo(max_rtt_ms=30))
    spof = {i.failed[0] for i in blast(net).spofs}
    assert "node:b" in spof                      # without the SLA, losing b would not matter: c still carries traffic
    # failing b leaves only the 42 ms path: reachable, but over budget
    from topolab.reach import _eval
    ok_now = _eval(net, net.t.intents, (), ())
    ok_failed = _eval(net, net.t.intents, ("b",), ())
    assert ok_now == {"app": True} and ok_failed == {"app": False}


def test_plain_unreachable_intents_ignore_targets():
    d = topo(expect="unreachable", max_rtt_ms=1)
    assert "INT-SLA" not in codes(d)


def test_duplicate_intent_names_are_an_error():
    d = topo()
    d["intents"] = [{"name": "app", "from": "h1", "to": "h2"}, {"name": "app", "from": "h2", "to": "h1"}]
    hits = [x for x in validate(from_dict(d)) if x.code == "INT-DUP-NAME"]
    assert len(hits) == 1 and hits[0].level == "error"
    assert "INT-DUP-NAME" not in codes(topo())


def test_an_intent_port_needs_tcp_or_udp_and_a_valid_number():
    import pytest
    assert "INT-PORT-PROTO" in codes(topo(port=443))
    assert "INT-PORT-PROTO" in codes(topo(proto="icmp", port=8))
    assert "INT-PORT-PROTO" not in codes(topo(proto="tcp", port=443))
    with pytest.raises(Exception):
        from_dict(topo(proto="tcp", port=99999))
