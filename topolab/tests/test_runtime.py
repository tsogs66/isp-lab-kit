from pathlib import Path

from topolab.loader import load
from topolab.net import Net
from topolab.runtime import LabNames, Runner, run_scenarios, _apply
from topolab.export import dump_containerlab
import yaml

EXAMPLE = Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml"


class Fake(Runner):
    """Pretends to be the lab: a probe succeeds unless one of `down` is a substring of the target container/ip."""
    def __init__(self, lab_up=True):
        self.cmds, self.lab_up = [], lab_up

    def run(self, cmd):
        self.cmds.append(cmd)
        if "ping" in cmd or "nc" in cmd:
            return (0 if self.lab_up else 1), ""
        return 0, ""


def net():
    return Net(load(EXAMPLE))


def test_node_failure_pauses_container_and_restores_it():
    n, r = net(), Fake()
    undo = _apply(r, LabNames(n), "node:pf-main")
    assert r.cmds == [["docker", "pause", "clab-isp-lab-pf-main"]]
    assert undo == [["docker", "unpause", "clab-isp-lab-pf-main"]]


def test_link_failure_sets_both_ends_down_with_clab_interface_names():
    n, r = net(), Fake()
    undo = _apply(r, LabNames(n), "link:C19")        # sw-a:p1 <-> mt-bng:ether1
    downs = [c for c in r.cmds if "down" in c]
    assert len(downs) == 2 and len(undo) == 2 and all(u[-1] == "up" for u in undo)
    # command = docker exec <container> ip link set <dev> down
    assert any(c[2] == "clab-isp-lab-mt-bng" and c[6] == "ether2" for c in downs)   # RouterOS: ether1 is mgmt, first data port = ether2
    assert any(c[2] == "clab-isp-lab-sw-a" and c[6] == "eth1" for c in downs)       # Linux: first declared physical = eth1


def test_run_scenarios_compares_model_to_lab_and_restores_everything():
    n = net()
    r = Fake(lab_up=True)
    slept = []
    res = run_scenarios(n, r, settle=1, sleep=slept.append)
    assert res
    by = {(o.scenario, o.description): o for o in res}
    # bng-dies: model says cpe1->internet is down, a lab that still answers is a MISMATCH
    o = by[("bng-dies", "cpe1 -> internet")]
    assert o.predicted is False and o.observed is True and o.diff and o.expected is False
    # a healthy scenario agrees with a healthy lab
    assert by[("pf-main-dies", "radius -> internet")].diff is False
    # every failure is undone
    pauses = sum(1 for c in r.cmds if c[:2] == ["docker", "pause"])
    unpauses = sum(1 for c in r.cmds if c[:2] == ["docker", "unpause"])
    assert pauses == unpauses > 0
    assert slept       # it waited for convergence


def test_lab_down_everywhere_shows_up_as_mismatch_on_healthy_expectations():
    res = run_scenarios(net(), Fake(lab_up=False), settle=0, sleep=lambda s: None)
    assert any(o.predicted and not o.observed for o in res)


def test_exported_nat_acl_and_metric_commands():
    d = yaml.safe_load(dump_containerlab(net())[0])
    pf = d["topology"]["nodes"]["pf-main"]["exec"]
    assert "iptables -t nat -A POSTROUTING -o eth1 -j MASQUERADE" in pf
    assert "ip route replace 0.0.0.0/0 via 192.168.11.1 metric 10" in pf
    assert "ip route replace 0.0.0.0/0 via 192.168.12.1 metric 20" in pf
