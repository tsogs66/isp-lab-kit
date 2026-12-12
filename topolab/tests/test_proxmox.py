import shlex
from pathlib import Path

import pytest

from topolab import proxmox
from topolab.loader import load
from topolab.net import Net
from topolab.proxmox import (DeployError, PveSettings, ProxmoxLab, SshRunner, build_plan, down, format_plan,
                             prepare_steps, preflight, up)
from topolab.runtime import Runner, run_scenarios

EXAMPLE = Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml"


class Host(Runner):
    """A fake Proxmox host: tracks which guests exist and what their description says."""
    def __init__(self, existing=None, fail_on=None):
        self.cmds = []
        self.guests = dict(existing or {})      # vmid -> description
        self.fail_on = fail_on or []

    def run(self, cmd):
        self.cmds.append(cmd)
        if any(f in " ".join(cmd) for f in self.fail_on):
            return 1, "boom"
        if cmd[:2] in (["pct", "config"], ["qm", "config"]):
            v = int(cmd[2])
            return (0, f"description: {self.guests[v]}") if v in self.guests else (2, "does not exist")
        if cmd[:2] == ["pct", "clone"]:
            self.guests[int(cmd[3])] = cmd[cmd.index("--description") + 1]
        if cmd[:2] in (["pct", "destroy"], ["qm", "destroy"]):
            self.guests.pop(int(cmd[2]), None)
        if "ping" in cmd:
            return 0, ""
        return 0, ""


def mk():
    net = Net(load(EXAMPLE))
    pve = PveSettings(node="pve")
    return net, pve, build_plan(net, pve)


def test_plan_shape_and_unique_ids():
    net, pve, plan = mk()
    assert len(plan.guests) == 13 and len(plan.bridges) == 21
    ids = [g.vmid for g in plan.guests.values()]
    assert len(set(ids)) == 13 and min(ids) == 9800 and max(ids) < 9900
    brs = list(plan.bridges.values())
    assert len(set(brs)) == 21 and all(len(b) <= 15 for b in brs)


def test_each_bridge_is_a_two_port_cable_with_no_host_ip():
    net, pve, plan = mk()
    users = {}
    for g in plan.guests.values():
        for _, ifn, br, lid, port in g.nics:
            users.setdefault(br, []).append((g.node, port))
    assert all(len(v) == 2 for v in users.values())
    text = " ".join(" ".join(s.cmd) for s in plan.steps if s.group == "bridge")
    assert "addr add" not in text and "master" not in text and "stp_state 0" in text


def test_in_guest_config_matches_the_model():
    net, pve, plan = mk()
    cfg = [" ".join(c) for c in plan.config["pf-main"]]
    vm = plan.guests["pf-main"].vmid
    assert any("ip addr add 10.21.0.2/29 dev lagg0.21" in c for c in cfg)
    assert any("iptables -t nat -A POSTROUTING -o eth1 -j MASQUERADE" in c for c in cfg)
    assert all(c.startswith(f"pct exec {vm} -- sh -c") for c in cfg)
    assert any("bond mode balance-xor" in c for c in [" ".join(x) for x in plan.config["sw-a"]])   # LACP -> static
    assert not any("802.3ad" in " ".join(x) for c in plan.config.values() for x in c)
    assert not any("#" in x[-1] for c in plan.config.values() for x in c)                           # VIP comments stripped


def test_unlinked_declared_interface_is_not_configured():
    from conftest import build, sw
    n = build([sw("a", [{"name": "p1", "mode": "access", "vlan": 10}, {"name": "p2", "mode": "access", "vlan": 10}]),
               {"name": "h", "role": "server", "interfaces": [{"name": "e", "addresses": ["10.0.0.5/24"]}]}],
              [{"a": "a:p1", "b": "h:e"}])
    plan = build_plan(n, PveSettings())
    cmds = " ".join(" ".join(c) for c in plan.config["a"])
    assert "eth1" in cmds and "eth2" not in cmds


def test_notes_are_honest_about_lab_limits():
    net, pve, plan = mk()
    t = "\n".join(plan.notes)
    assert "stand-in" in t and "LACP" in t and "monitor" in t and "CARP" in t


def test_vm_kind_uses_template_and_is_not_configured():
    net = Net(load(EXAMPLE))
    plan = build_plan(net, PveSettings(vm_templates={"pfsense": 9000}))
    g = plan.guests["pf-main"]
    assert g.type == "vm" and "pf-main" not in {s.desc.split(":")[0] for s in plan.steps if s.group == "config"}
    assert any(s.cmd[:3] == ["qm", "clone", "9000"] for s in plan.steps)
    assert plan.guests["sw-a"].type == "ct"


def test_up_refuses_foreign_guest_and_missing_template():
    net, pve, plan = mk()
    host = Host(existing={pve.template_vmid: "topolab:base", 9805: "my important VM"})
    with pytest.raises(DeployError, match="9805.*refusing"):
        up(host, plan, pve)
    assert not any(c[:2] == ["pct", "clone"] for c in host.cmds)                          # nothing was created
    with pytest.raises(DeployError, match="prepare"):
        up(Host(), plan, pve)


def test_up_creates_everything_in_order_and_rebuilds_own_guests():
    net, pve, plan = mk()
    host = Host(existing={pve.template_vmid: "topolab:base", 9801: "topolab:isp-lab"})   # one of ours exists
    sleeps = []
    up(host, plan, pve, sleep=sleeps.append)
    kinds = [c[0] + " " + c[1] for c in host.cmds]
    assert kinds.index("pct destroy") < kinds.index("pct clone")                         # old copy removed first
    first_cfg = next(i for i, c in enumerate(host.cmds) if c[:2] == ["pct", "exec"])
    last_start = max(i for i, c in enumerate(host.cmds) if c[:2] == ["pct", "start"])
    assert last_start < first_cfg and sleeps                                              # configure only after all are started
    assert len([c for c in host.cmds if c[:2] == ["pct", "clone"]]) == 13
    assert all(v.startswith("topolab:isp-lab") for k, v in host.guests.items() if k != pve.template_vmid)


def test_up_stops_on_a_critical_failure_but_tolerates_noncritical():
    net, pve, plan = mk()
    host = Host(existing={pve.template_vmid: "topolab:base"}, fail_on=["sysctl -w net.ipv4.ip_forward"])
    with pytest.raises(DeployError, match="ip_forward"):
        up(host, plan, pve, sleep=lambda s: None)
    host = Host(existing={pve.template_vmid: "topolab:base"}, fail_on=["bridge vlan del"])
    warns = up(host, plan, pve, sleep=lambda s: None)
    assert warns


def test_down_only_removes_marked_guests_and_all_bridges():
    net, pve, plan = mk()
    host = Host(existing={9800: "topolab:isp-lab", 9801: "topolab:isp-lab"})
    done = down(host, plan, pve)
    assert len(done) == 2 and not host.guests
    assert len([c for c in host.cmds if c[:3] == ["ip", "link", "del"]]) == 21
    with pytest.raises(DeployError, match="refusing to destroy"):
        down(Host(existing={9800: "topolab:other-lab"}), plan, pve)


def test_prepare_requires_mgmt_bridge_and_builds_a_template():
    with pytest.raises(DeployError, match="mgmt_bridge"):
        prepare_steps(PveSettings())
    steps = prepare_steps(PveSettings(mgmt_bridge="vmbr0"))
    flat = [" ".join(s.cmd) for s in steps]
    assert any("pct create 9899" in c and "vmbr0" in c for c in flat)
    assert flat[-1] == "pct template 9899" and any("apt-get install" in c and "frr" in c for c in flat)


def test_lab_failures_use_host_side_devices_and_node_restart_reapplies_config():
    net, pve, plan = mk()
    lab = ProxmoxLab(net, plan)
    host = Host()
    undo = lab.fail(host, "link:C19")                       # sw-a:p1 <-> mt-bng:ether1
    sw, bng = plan.guests["sw-a"], plan.guests["mt-bng"]
    assert [c for c in host.cmds] == [["ip", "link", "set", f"veth{sw.vmid}i0", "down"], ["ip", "link", "set", f"veth{bng.vmid}i0", "down"]]
    assert all(u[-1] == "up" for u in undo)
    host.cmds.clear()
    undo = lab.fail(host, "node:pf-main")
    pf = plan.guests["pf-main"]
    assert host.cmds == [["pct", "stop", str(pf.vmid)]]
    assert undo[0] == ["pct", "start", str(pf.vmid)] and undo[1][0] == "sleep" and len(undo) > 10   # config re-applied


def test_run_scenarios_via_proxmox_lab_probes_from_containers():
    net, pve, plan = mk()
    host = Host()
    res = run_scenarios(net, host, lab=ProxmoxLab(net, plan), settle=0, sleep=lambda s: None)
    assert res and all(o.observed is True for o in res)
    probes = [c for c in host.cmds if "ping" in c]
    assert probes and all(c[:2] == ["pct", "exec"] for c in probes)
    assert any(o.diff for o in res)                          # healthy lab vs model predicting outages = mismatches are reported


def test_vm_source_cannot_be_probed_and_is_not_a_mismatch():
    net = Net(load(EXAMPLE))
    plan = build_plan(net, PveSettings(vm_templates={"routeros": 9001}))
    lab = ProxmoxLab(net, plan)
    assert lab.probe(Host(), "mt-bng", "radius", None, None) is None


def test_ssh_runner_quotes_the_whole_command(monkeypatch):
    seen = {}

    class P:
        returncode, stdout, stderr = 0, "ok", ""

    def fake(cmd, **kw):
        seen["cmd"] = cmd
        return P()
    monkeypatch.setattr(proxmox.subprocess, "run", fake)
    SshRunner("root@pve").run(["pct", "exec", "9800", "--", "sh", "-c", "echo 'a b'; ip link"])
    assert seen["cmd"][:4] == ["ssh", "-o", "BatchMode=yes", "-o"] and seen["cmd"][-2] == "root@pve"
    assert shlex.split(seen["cmd"][-1]) == ["pct", "exec", "9800", "--", "sh", "-c", "echo 'a b'; ip link"]


def test_format_plan_lists_problems():
    net, pve, plan = mk()
    plan.problems.append("x")
    assert "PROBLEM: x" in format_plan(plan)
