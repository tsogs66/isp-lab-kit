"""Intents, blast radius (single/double failure analysis) and model-mode scenarios."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .model import ENDPOINT_ROLES, Intent
from .net import Net


def resolve_intents(net: Net) -> list[Intent]:
    """Declared intents, or by default: every endpoint (server/host/client/cpe) must reach every `internet` node."""
    if net.t.intents:
        return list(net.t.intents)
    inet = [n.name for n in net.nodes.values() if n.role == "internet"]
    ends = [n.name for n in net.nodes.values() if n.role in ENDPOINT_ROLES]
    return [Intent.model_validate({"name": f"{e}->{i}", "from": e, "to": i}) for e in ends for i in inet]


@dataclass
class Impact:
    failed: list           # ["node:pf-main", ...]
    lost: list             # intent names that were OK in baseline and are now broken
    kind: str = "node"

    @property
    def size(self):
        return len(self.lost)


@dataclass
class BlastReport:
    intents: list
    baseline_ok: list
    impacts: list = field(default_factory=list)

    @property
    def spofs(self):
        return [i for i in self.impacts if len(i.failed) == 1 and i.lost]


def _eval(net: Net, intents, nodes, links):
    st = net.state(nodes, links)
    from .pathmetrics import sla_problem
    out = {}
    for i in intents:
        v = st.probe(i.from_, i.to, i.proto, i.port)
        out[i.name] = v.ok == (i.expect == "reachable") and sla_problem(net, st, i, v) is None
    return out


def blast(net: Net, depth: int = 1) -> BlastReport:
    intents = [i for i in resolve_intents(net) if i.from_ in net.nodes and i.to in net.nodes]
    base = _eval(net, intents, (), ())
    ok_names = [n for n, v in base.items() if v]
    rep = BlastReport(intents, ok_names)
    elements = [("node", n) for n in net.nodes] + [("link", li.id) for li in net.links if li.resolved]
    for d in range(1, depth + 1):
        for combo in itertools.combinations(elements, d):
            fn = [n for k, n in combo if k == "node"]
            fl = [n for k, n in combo if k == "link"]
            res = _eval(net, intents, fn, fl)
            byname = {i.name: i for i in intents}
            lost = [n for n in ok_names if not res[n] and byname[n].from_ not in fn and byname[n].to not in fn]
            if lost or d == 1:
                rep.impacts.append(Impact([f"{k}:{n}" for k, n in combo], lost))
    # for depth>1 keep only *new* damage that the single failures do not already explain
    if depth > 1:
        singles = {i.failed[0]: set(i.lost) for i in rep.impacts if len(i.failed) == 1}
        keep = []
        for i in rep.impacts:
            if len(i.failed) == 1:
                keep.append(i)
            else:
                explained = set().union(*(singles.get(f, set()) for f in i.failed))
                if set(i.lost) - explained:
                    keep.append(i)
        rep.impacts = keep
    rep.impacts.sort(key=lambda i: (-i.size, i.failed))
    return rep


@dataclass
class ScenarioResult:
    name: str
    passed: bool
    checks: list   # (description, ok)


def run_scenarios(net: Net, only: str | None = None) -> list[ScenarioResult]:
    intents = {i.name: i for i in resolve_intents(net)}
    out = []
    for sc in net.t.scenarios:
        if only and sc.name != only:
            continue
        nodes = [f.split(":", 1)[1] for f in sc.fail if f.startswith("node:")]
        links = [f.split(":", 1)[1] for f in sc.fail if f.startswith("link:")]
        st = net.state(nodes, links)
        checks = []
        for ex in sc.expect:
            if ex.intent:
                it = intents.get(ex.intent)
                if it is None:
                    checks.append((f"unknown intent {ex.intent}", False))
                    continue
                src, dst = it.from_, it.to
            else:
                src, dst = ex.from_, ex.to
            got = st.reachable(src, dst) if src in net.nodes and dst in net.nodes else None
            checks.append((f"{src} -> {dst} should be {'reachable' if ex.reachable else 'unreachable'}", got == ex.reachable))
            if ex.max_outage_ms is not None and src in net.nodes and dst in net.nodes:
                from . import convergence
                o = next((x for x in convergence.estimate(net, nodes, links) if (x.src, x.dst) == (src, dst)), None)
                if o is None:
                    checks.append((f"{src} -> {dst}: no failover estimate (the flow is not an intent that should be reachable)", False))
                elif not o.affected:
                    checks.append((f"{src} -> {dst}: estimated outage 0 ms (not affected), limit {ex.max_outage_ms} ms", True))
                elif not o.recovered:
                    checks.append((f"{src} -> {dst}: estimated outage within {ex.max_outage_ms} ms, but the flow does not recover ({o.mechanism})", False))
                else:
                    checks.append((f"{src} -> {dst}: estimated outage {o.outage_ms} ms, limit {ex.max_outage_ms} ms ({o.mechanism})", o.outage_ms <= ex.max_outage_ms))
        out.append(ScenarioResult(sc.name, all(ok for _, ok in checks), checks))
    return out
