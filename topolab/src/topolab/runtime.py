"""Run the same intents/scenarios against a live Containerlab lab and diff reality against the model.

    topolab run FILE [SCENARIO] [--deploy] [--dry-run]

For each scenario: apply the failures (stop a container / set an interface down), wait, probe every expectation
from inside the source container, then restore. Each result shows the model's prediction next to what happened;
a mismatch is either a bug in the design file, a limit of the model, or a limit of the lab (see "known gaps").

Known gaps between model and lab (exporter limits): VIPs are plain secondary addresses (no CARP/VRRP failover),
route `monitor:` is not emulated (no gateway tracking), pfSense/RouterOS/VyOS nodes are Linux stand-ins or
unconfigured, so expect mismatches on HA and gateway-group scenarios until those are implemented natively.
Nothing here has been run against a real containerlab yet; the logic is unit-tested with a fake command runner.
"""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field

from .export import _ifname, _kind, _slug
from .net import Net
from .reach import resolve_intents


class Runner:
    """Executes shell commands. Subclass/replace for tests or --dry-run."""

    def run(self, cmd: list[str]) -> tuple[int, str]:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return p.returncode, (p.stdout + p.stderr).strip()


class DryRunner(Runner):
    def __init__(self):
        self.log: list[list[str]] = []

    def run(self, cmd):
        self.log.append(cmd)
        print("  $ " + " ".join(cmd))
        return 0, ""


@dataclass
class Outcome:
    scenario: str
    description: str
    predicted: bool
    observed: bool
    expected: bool

    @property
    def model_ok(self):      # model agrees with the scenario's expectation
        return self.predicted == self.expected

    @property
    def lab_ok(self):        # lab agrees with the scenario's expectation
        return self.observed == self.expected

    @property
    def diff(self):          # model and lab disagree
        return self.predicted != self.observed


@dataclass
class LabNames:
    net: Net

    def container(self, node: str) -> str:
        return f"clab-{_slug(self.net.t.meta.name)}-{node}"

    def devname(self, node: str, phys: str) -> str:
        n = self.net.nodes[node]
        k = _kind(n)
        phys_list = [i for i in n.interfaces if i.type == "physical"]
        idx = next(i for i, x in enumerate(phys_list) if x.name == phys)
        return _ifname(k, idx)


def deploy(runner: Runner, topo_file: str) -> bool:
    rc, out = runner.run(["containerlab", "deploy", "--reconfigure", "-t", topo_file])
    return rc == 0


def destroy(runner: Runner, topo_file: str) -> None:
    runner.run(["containerlab", "destroy", "--cleanup", "-t", topo_file])


def _apply(runner: Runner, names: LabNames, failure: str) -> list:
    """Apply one failure, return the undo commands."""
    kind, _, name = failure.partition(":")
    if kind == "node":
        c = names.container(name)
        runner.run(["docker", "pause", c])
        return [["docker", "unpause", c]]
    li = names.net.by_id[name]
    undo = []
    for node, ifn in ((li.a_node, li.a_if), (li.b_node, li.b_if)):
        c, dev = names.container(node), names.devname(node, ifn)
        runner.run(["docker", "exec", c, "ip", "link", "set", dev, "down"])
        undo.append(["docker", "exec", c, "ip", "link", "set", dev, "up"])
    return undo


def _target_ip(net: Net, dst: str) -> str | None:
    st = net.state()
    ips = sorted({o.ip for owned in st.owned.values() for o in owned if o.node == dst and not o.vip})
    return ips[0] if ips else None


def _probe(runner: Runner, names: LabNames, src: str, dst: str, proto, port) -> bool:
    ip = _target_ip(names.net, dst)
    if ip is None:
        return False
    c = names.container(src)
    if proto in ("tcp", "udp") and port:
        cmd = ["docker", "exec", c, "nc", "-z", "-w", "2"] + (["-u"] if proto == "udp" else []) + [ip, str(port)]
    else:
        cmd = ["docker", "exec", c, "ping", "-c", "2", "-W", "2", ip]
    return runner.run(cmd)[0] == 0


def run_scenarios(net: Net, runner: Runner, only: str | None = None, settle: float = 5.0, sleep=time.sleep) -> list[Outcome]:
    names = LabNames(net)
    intents = {i.name: i for i in resolve_intents(net)}
    out: list[Outcome] = []
    for sc in net.t.scenarios:
        if only and sc.name != only:
            continue
        st = net.state([f.split(":", 1)[1] for f in sc.fail if f.startswith("node:")],
                       [f.split(":", 1)[1] for f in sc.fail if f.startswith("link:")])
        undo: list = []
        for f in sc.fail:
            undo += _apply(runner, names, f)
        if sc.fail:
            sleep(settle)
        for ex in sc.expect:
            it = intents.get(ex.intent) if ex.intent else None
            src, dst = (it.from_, it.to) if it else (ex.from_, ex.to)
            proto, port = (it.proto, it.port) if it else (None, None)
            predicted = st.reachable(src, dst, proto, port)
            observed = _probe(runner, names, src, dst, proto, port)
            out.append(Outcome(sc.name, f"{src} -> {dst}", predicted, observed, ex.reachable))
        for cmd in reversed(undo):
            runner.run(cmd)
        if undo:
            sleep(settle)
    return out
