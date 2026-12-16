"""Timers, BFD and failover estimates: model rules, OSPF timer mismatch, the convergence estimator, scenarios with max_outage_ms, checks, config and report."""
import copy
import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from conftest import build
from test_ecmp import diamond
from topolab import convergence, nativecfg, webapi
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict, load
from topolab.model import BfdConfig, Bgp, HaGroup, Ospf
from topolab.net import Net
from topolab.reach import run_scenarios
from topolab.report import build as report_build
from topolab.routing import Router

EX = Path(__file__).parent.parent / "examples"


def node(nodes, name):
    return next(n for n in nodes if n["name"] == name)


def outage(net, fail_node=None, fail_link=None, carrier=True, name=None):
    res = convergence.estimate(net, [fail_node] if fail_node else [], [fail_link] if fail_link else [], carrier=carrier)
    return next(o for o in res if name is None or o.name == name)


def diamond_net(**ospf):
    nodes, links = diamond()
    for n in nodes:
        if "ospf" in n:
            n["ospf"].update(ospf)
    nodes += []
    return nodes, links


def with_intent(nodes, links):
    return build(nodes, links, intents=[{"name": "h1-h2", "from": "h1", "to": "h2"}])


def middle(net):
    return net.state().probe("h1", "h2").path[2]


# ---------------------------------------------------------------- model
def test_model_timer_rules():
    with pytest.raises(ValidationError):
        Ospf(hello_interval=10, dead_interval=10)
    with pytest.raises(ValidationError):
        Bgp(asn=1, holdtime=2)
    assert BfdConfig().interval_ms == 300 and BfdConfig().multiplier == 3
    assert HaGroup(name="g", members=["a"]).advert_interval_ms == 1000


# ---------------------------------------------------------------- OSPF timers
def test_ospf_neighbours_must_agree_on_the_timers():
    nodes, links = diamond_net()
    node(nodes, "b")["ospf"].update({"hello_interval": 3, "dead_interval": 12})
    net = build(nodes, links)
    assert not any(r.via == "10.0.1.2" for r in Router(net.state()).rib["a"] if r.src == "ospf")      # no adjacency with b
    assert "OSPF-TIMER-MISMATCH" in {d.code for d in validate(net.t)}
    assert net.state().probe("h1", "h2").path[2] == "c"                                                  # traffic uses the other branch


# ---------------------------------------------------------------- estimator
def test_carrier_loss_is_fast_and_virtual_ports_fall_back_to_the_dead_interval():
    net = with_intent(*diamond_net())
    mid = middle(net)
    fast = outage(net, fail_node=mid)
    assert fast.affected and fast.recovered and fast.outage_ms == 50 + 300 and "carrier" in fast.mechanism
    slow = outage(net, fail_node=mid, carrier=False)
    assert slow.outage_ms == 40 * 1000 + 300 and "dead interval" in slow.mechanism


def test_dead_interval_and_bfd_change_the_estimate():
    net = with_intent(*diamond_net(hello_interval=3, dead_interval=12))
    assert outage(net, fail_node=middle(net), carrier=False).outage_ms == 12300
    nodes, links = diamond_net(bfd=True)
    net = with_intent(nodes, links)
    o = outage(net, fail_node=middle(net), carrier=False)
    assert o.outage_ms == 3 * 300 + 300 and "BFD" in o.mechanism
    node(nodes, "a")["bfd"] = {"interval_ms": 100, "multiplier": 4}
    net = with_intent(nodes, links)
    assert outage(net, fail_node=middle(net), carrier=False).outage_ms == 4 * 300 + 300            # the slower end's interval, a's multiplier


def test_unaffected_and_unrecovered_intents():
    net = with_intent(*diamond_net())
    other = "b" if middle(net) == "c" else "c"
    assert not outage(net, fail_node=other).affected
    nodes, links = diamond()
    net = with_intent(nodes, links)
    o = outage(net, fail_node="d")
    assert o.affected and not o.recovered and o.outage_ms == 0 and "no alternative" in o.mechanism


def bgp_multihome(bfd=False, hold=None):
    d = yaml.safe_load((EX / "bgp-multihome.topology.yaml").read_text())
    for n in d["nodes"]:
        if n.get("bgp"):
            if bfd:
                for nb in n["bgp"]["neighbors"]:
                    nb["bfd"] = True
            if hold:
                n["bgp"]["keepalive"], n["bgp"]["holdtime"] = hold // 3, hold
    return Net(from_dict(d))


def test_bgp_hold_time_bfd_and_carrier():
    base = bgp_multihome()
    assert outage(base, fail_node="isp-a", name="pc-web").outage_ms == 50 + 1000                      # the cable drops
    slow = outage(base, fail_node="isp-a", carrier=False, name="pc-web")
    assert slow.outage_ms == 180 * 1000 + 1000 and "hold time" in slow.mechanism
    assert outage(bgp_multihome(hold=30), fail_node="isp-a", carrier=False, name="pc-web").outage_ms == 31000
    fast = outage(bgp_multihome(bfd=True), fail_node="isp-a", carrier=False, name="pc-web")
    assert fast.outage_ms == 900 + 1000 and "BFD" in fast.mechanism


def test_vrrp_carp_failover_uses_the_advert_interval():
    d = yaml.safe_load((EX / "isp-lab.topology.yaml").read_text())
    net = Net(from_dict(d))
    o = outage(net, fail_node="pf-main", name="cpe-internet")
    assert o.outage_ms == 3000 and "CARP" in o.mechanism
    next(g for g in d["ha_groups"] if g["name"] == "edge")["advert_interval_ms"] = 200
    assert outage(Net(from_dict(d)), fail_node="pf-main", name="cpe-internet").outage_ms == 600


def test_the_estimate_survives_a_loopback_bgp_session():
    net = Net(load(EX / "ibgp-loopback.topology.yaml"))
    o = outage(net, fail_link="L1", name="pc1-pc2")
    assert o.affected and not o.recovered


# ---------------------------------------------------------------- scenarios
def scenario_net(limit):
    d = yaml.safe_load((EX / "bgp-multihome.topology.yaml").read_text())
    d["scenarios"] = [{"name": "isp-a-down", "fail": ["node:isp-a"], "expect": [{"intent": "pc-web", "max_outage_ms": limit}]}]
    return Net(from_dict(d))


def test_scenario_max_outage_passes_and_fails():
    assert run_scenarios(scenario_net(2000))[0].passed
    r = run_scenarios(scenario_net(500))[0]
    assert not r.passed and any("estimated outage 1050 ms, limit 500 ms" in t for t, _ in r.checks)


# ---------------------------------------------------------------- checks
def test_bfd_on_one_side_only_is_flagged():
    nodes, links = diamond_net()
    node(nodes, "a")["ospf"]["bfd"] = True
    assert "BFD-ONE-SIDED" in {d.code for d in validate(build(nodes, links).t)}
    d = yaml.safe_load((EX / "bgp-multihome.topology.yaml").read_text())
    next(n for n in d["nodes"] if n["name"] == "site-gw")["bgp"]["neighbors"][0]["bfd"] = True
    assert "BFD-ONE-SIDED" in {x.code for x in validate(from_dict(d))}
    d2 = bgp_multihome(bfd=True).t
    assert "BFD-ONE-SIDED" not in {x.code for x in validate(d2)}


# ---------------------------------------------------------------- config
def cfg(nodes, links, name, vendor):
    return nativecfg.generate(build(nodes, links).t, name, vendor).text()


def test_config_has_timers_and_bfd():
    nodes, links = diamond_net(hello_interval=3, dead_interval=12, bfd=True)
    node(nodes, "a")["bfd"] = {"interval_ms": 150, "multiplier": 4}
    f = cfg(nodes, links, "a", "linux")
    assert " ip ospf hello-interval 3" in f and " ip ospf dead-interval 12" in f and " ip ospf bfd profile topolab" in f
    assert "transmit-interval 150" in f and "detect-multiplier 4" in f
    v = cfg(nodes, links, "a", "vyos")
    assert "hello-interval 3" in v and "dead-interval 12" in v and "set protocols bfd profile topolab interval transmit 150" in v and "multiplier 4" in v
    d = yaml.safe_load((EX / "bgp-multihome.topology.yaml").read_text())
    gw = next(n for n in d["nodes"] if n["name"] == "site-gw")
    gw["bgp"].update({"keepalive": 10, "holdtime": 30})
    gw["bgp"]["neighbors"][0]["bfd"] = True
    t = from_dict(d)
    assert " timers 10 30" in nativecfg.generate(t, "site-gw", "linux").text() and "bfd profile topolab" in nativecfg.generate(t, "site-gw", "vyos").text()
    assert "timers keepalive 10" in nativecfg.generate(t, "site-gw", "vyos").text()


def test_default_timers_add_nothing_to_the_config():
    nodes, links = diamond()
    t = cfg(nodes, links, "a", "linux")
    assert "hello-interval" not in t and "bfd" not in t


def test_vrrp_advert_interval_in_config():
    d = yaml.safe_load((EX / "isp-lab.topology.yaml").read_text())
    next(g for g in d["ha_groups"] if g["name"] == "edge")["advert_interval_ms"] = 3000
    t = from_dict(d)
    assert "advert_int 3" in nativecfg.generate(t, "pf-main", "linux").text()
    assert "advertise-interval 3" in nativecfg.generate(t, "pf-main", "vyos").text()
    assert "advert_int 1" in nativecfg.generate(from_dict(yaml.safe_load((EX / "isp-lab.topology.yaml").read_text())), "pf-main", "linux").text()


# ---------------------------------------------------------------- CLI, report, web
def test_cli_convergence(tmp_path, capsys):
    f = EX / "bgp-multihome.topology.yaml"
    assert main(["convergence", str(f), "--fail-node", "isp-a"]) == 0
    assert "1.05 s" in capsys.readouterr().out
    assert main(["convergence", str(f), "--fail-node", "isp-a", "--no-carrier", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["outage_ms"] == 181000
    assert main(["convergence", str(f), "--fail-node", "transit"]) == 1                  # nothing recovers
    with pytest.raises(SystemExit) as e:
        main(["convergence", str(f), "--fail-node", "ghost"])
    assert e.value.code == 2


def test_report_and_web_api():
    md = report_build(Net(load(EX / "bgp-multihome.topology.yaml")))
    assert "## Failover estimates" in md and "carrier loss" in md
    text = (EX / "bgp-multihome.topology.yaml").read_text()
    assert "failover" not in webapi.analyze(text)
    d = webapi.analyze(text, ["node:isp-a"])
    assert {f["intent"] for f in d["failover"]} == {"pc-web", "web-pc"} and all(f["recovered"] for f in d["failover"])
