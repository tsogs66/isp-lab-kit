"""JSON-in/JSON-out analysis used by the web UI (and usable on its own): one call, everything the UI needs."""
from __future__ import annotations

import re

import yaml

from .checks import validate
from .export import dump_containerlab, to_mermaid
from .loader import TopologyError, from_dict
from .net import Net
from . import pathmetrics
from .reach import blast, resolve_intents, run_scenarios
from .pathmetrics import sla_problem
from .routing import Router
from .stp import run_stp

MAX_BLAST_ELEMENTS = 400


def _parse(text: str):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise TopologyError(f"YAML: {e}") from e
    return from_dict(data, source="topology")


def analyze(text: str, fail=()) -> dict:
    try:
        net = Net(_parse(text))
    except TopologyError as e:
        return {"ok": False, "error": str(e)}
    fn = [f.split(":", 1)[1] for f in fail if f.startswith("node:") and f.split(":", 1)[1] in net.nodes]
    fl = [f.split(":", 1)[1] for f in fail if f.startswith("link:") and f.split(":", 1)[1] in net.by_id]
    diags = validate(net.t)
    st = net.state(fn, fl)
    names = set(net.nodes)
    sev = {}
    for d in diags:
        if d.level == "info":
            continue
        for tok in set(re.split(r"[^A-Za-z0-9_.-]+", d.where + " " + d.message)):
            if tok in names:
                sev[tok] = "error" if d.level == "error" or sev.get(tok) == "error" else "warning"
    stp = run_stp(net)
    blocked = {tuple(ids) for ids, _, _ in stp.blocked}
    links = []
    for li in net.links:
        if not li.resolved:
            continue
        c = net.carry(li)
        links.append({"id": li.id, "a": li.a_node, "a_if": li.a_if, "b": li.b_node, "b_if": li.b_if, "role": li.link.role or "",
                      "alive": net.link_alive(li, frozenset(fn), frozenset(fl)), "vlans": [str(v) for v in c.vids],
                      "stp_blocked": any(li.id in b for b in blocked)})
    intents = []
    for it in resolve_intents(net):
        if it.from_ not in names or it.to not in names:
            continue
        v = st.probe(it.from_, it.to, it.proto, it.port)
        sla = sla_problem(net, st, it, v)
        m = None
        if v.ok and len(v.path) > 1:
            mm = pathmetrics.measure(net, v.path, st.failed_links, st.failed_nodes)
            if mm["rtt_ms"] or mm["bottleneck_mbps"] is not None:      # only when some link on the path has a figure
                m = {"rtt_ms": mm["rtt_ms"], "bottleneck_mbps": mm["bottleneck_mbps"], "bottleneck": mm["bottleneck"]}
        intents.append({"name": it.name, "from": it.from_, "to": it.to, "expect": it.expect, "proto": it.proto, "port": it.port, "reachable": v.ok,
                        "ok": v.ok == (it.expect == "reachable") and sla is None, "path": v.path, "reason": v.reason or (sla or ""), "sla": sla,
                        "metrics": m, "dst_ip": v.dst_ip})
    out = {
        "ok": True, "name": net.t.meta.name,
        "nodes": [{"name": n.name, "role": n.role, "kind": n.kind or "", "model": n.model or "", "alive": n.name not in fn,
                   "severity": sev.get(n.name, ""), "ha": net.ha_of.get(n.name, ""), "stp": n.stp.enabled, "nat": bool(n.nat), "position": n.position, "interfaces": [{"name": i.name, "type": i.type, "mode": i.mode, "vlan": i.vlan, "addresses": list(i.addresses), "shutdown": i.shutdown, "mtu": i.mtu,
                                                                                       "ospf_cost": i.ospf_cost, "description": i.description or ""} for i in n.interfaces]}
                  for n in net.t.nodes],
        "links": links,
        "diagnostics": [d.as_dict() for d in diags],
        "intents": intents,
        "stp": {"roots": list(stp.roots.values()), "blocked": [{"links": ids, "node": node, "port": port} for ids, node, port in stp.blocked],
                "instances": [{"vlans": [v for v in i.vlans if isinstance(v, int)], "roots": i.roots,
                               "blocked": [{"links": ids, "node": node, "port": port} for ids, node, port in i.blocked]} for i in stp.instances] if len(stp.instances) > 1 else []},
        "scenarios": [{"name": r.name, "passed": r.passed, "checks": [{"text": t, "ok": ok} for t, ok in r.checks]} for r in run_scenarios(net)],
        "failed": {"nodes": fn, "links": fl},
    }
    from .checkcatalog import catalog as _cat
    from .cli import _explain
    help_ = {e["code"]: e["message"] for e in _cat()}
    for d_ in out["diagnostics"]:
        d_["help"] = help_.get(d_["code"], "")
        d_["area"] = d_["code"].split("-")[0]
    out["by_area"] = {}
    for d_ in out["diagnostics"]:
        if d_["level"] != "info":
            out["by_area"][d_["area"]] = out["by_area"].get(d_["area"], 0) + 1
    if fn or fl:
        from . import convergence
        out["failover"] = [o.as_dict() for o in convergence.estimate(net, fn, fl)]
        out["lags"] = convergence.lag_impacts(net, fn, fl)
    zoned = [n.name for n in net.t.nodes if n.zones]
    if zoned:
        from . import firewall
        out["zones"] = [firewall.matrix(net, nm) for nm in zoned]
    if net.t.access is not None:
        from . import access
        out["access"] = access.plan(net).as_dict()
    out["suppressed"] = [{"code": s.code, "where": s.where, "reason": s.reason} for s in net.t.suppress]
    rt = Router(st)
    for it_ in out["intents"]:
        it_["explain"] = _explain(rt, it_["path"], it_["dst_ip"]) if it_["reachable"] and it_["dst_ip"] and len(it_["path"]) > 1 else []
    out["routes"] = {n: {"routes": rt.table(n), "bgp": rt.bgp_summary(n)}
                     for n in sorted(rt.rib) if rt.rib[n] and net.forwards(n)}
    if len(net.nodes) + len(net.links) <= MAX_BLAST_ELEMENTS:
        rep = blast(net)
        out["blast"] = {"impacts": [{"failed": i.failed, "lost": i.lost} for i in rep.impacts if i.lost],
                        "spofs": [i.failed[0] for i in rep.spofs]}
    else:
        out["blast"] = {"skipped": f"more than {MAX_BLAST_ELEMENTS} elements; run `topolab blast` on the command line"}
    return out


def export(text: str, fmt: str) -> dict:
    try:
        net = Net(_parse(text))
    except TopologyError as e:
        return {"ok": False, "error": str(e)}
    if fmt == "containerlab":
        body, notes = dump_containerlab(net)
        return {"ok": True, "text": body, "notes": notes}
    if fmt == "mermaid":
        return {"ok": True, "text": to_mermaid(net), "notes": []}
    if fmt == "report":
        from .report import build
        return {"ok": True, "text": build(net), "notes": []}
    if fmt == "report-html":
        from .report import build, to_html
        return {"ok": True, "text": to_html(build(net)), "notes": []}
    return {"ok": False, "error": f"unknown format {fmt!r}"}


def catalog(text: str) -> dict:
    """Templates plus what the topology offers to attach to (switches, free ports, VLANs, possible targets)."""
    from .addplan import describe_topology
    from .catalog import listing
    try:
        info = describe_topology(text)
    except TopologyError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "templates": listing(), **info}


def plan_add(text: str, spec: dict) -> dict:
    from .addplan import AddSpec, PlanError, plan_add as _plan
    try:
        return {"ok": True, **_plan(text, AddSpec.from_dict(spec)).as_dict()}
    except (PlanError, TopologyError) as e:
        return {"ok": False, "error": str(e)}


def edit(text: str, op: dict) -> dict:
    """One validated edit of the topology text (add or remove a device or cable, set an interface or device field): the new YAML, a one-line summary and
    the diagnostics the edit adds or clears. An edit that would make the topology invalid is refused with the reason."""
    from .edit import EditError, apply_edit
    try:
        r = apply_edit(text, op)
    except EditError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "yaml": r.new_yaml, "summary": r.summary, "added": [list(x) for x in r.added], "removed": [list(x) for x in r.removed]}


def new_topology(template: str = "", size=None) -> dict:
    """The list of starter templates (no `template`), or the topology.yaml text of one at a size."""
    from . import templates
    if not template:
        return {"ok": True, "templates": templates.listing()}
    try:
        return {"ok": True, "yaml": templates.build(template, size if size in (None, "") else int(size))}
    except (templates.TemplateError, TypeError, ValueError) as e:
        return {"ok": False, "error": str(e)}


def fixes(text: str) -> dict:
    """Suggested fixes for some of the problems in the topology, each as an edit for /api/edit that has been tried and clears its problem."""
    from .edit import EditError
    from .fix import suggest_fixes
    try:
        fx = suggest_fixes(text)
    except EditError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "fixes": [{"code": f.code, "title": f.title, "op": f.op, "clears": f.clears, "adds": f.adds} for f in fx]}


def config(text: str, node: str = "", vendor: str = "") -> dict:
    """Native router/firewall config for one node (first router/firewall/bng when node is empty), plus the choices for the UI."""
    from . import nativecfg
    try:
        topo = _parse(text)
    except TopologyError as e:
        return {"ok": False, "error": str(e)}
    cand = [n for n in topo.nodes if n.role in nativecfg.CONFIG_ROLES]
    out = {"ok": True, "nodes": [{"name": n.name, "vendor": nativecfg.vendor_of(n)} for n in cand], "vendors": list(nativecfg.VENDORS)}
    pick = node or (cand[0].name if cand else "")
    if not pick:
        return {**out, "text": "", "notes": ["no router, firewall or bng node in this topology"]}
    try:
        c = nativecfg.generate(topo, pick, vendor or None)
    except (KeyError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    return {**out, "node": c.node, "vendor": c.vendor, "text": c.text(), "notes": c.notes}


# ---- Proxmox lab builder (the /labs page) ---------------------------------------------------------------------------

def labs_catalog() -> dict:
    from . import stackplan, stacks
    return {"ok": True,
            "labs": [{"id": k, "title": t, "description": d, "services": ids, "gpu": any(stacks.SERVICES[i].gpu for i in ids),
                      "hardware": stackplan.HARDWARE.get(k, "")} for k, (t, d, ids) in stackplan.PROFILES.items()],
            "categories": stacks.CATEGORIES,
            "services": [s.as_dict() for s in stacks.SERVICES.values()]}


def _num(v, lo, hi, default):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return min(max(x, lo), hi)


def labs_build(req: dict) -> dict:
    """Combine labs, add and remove services; return the plan, the bill of materials and the three generated files."""
    from . import blueprint, design, pvescript, stackplan, stacks
    labs = [str(x) for x in req.get("labs", []) if isinstance(x, str)]
    add = [str(x) for x in req.get("add", []) if isinstance(x, str)]
    rem = [str(x) for x in req.get("remove", []) if isinstance(x, str)]
    cores = int(_num(req.get("cores"), 0, 1024, 0))
    ram = _num(req.get("ram_gb"), 0, 16384, 0)
    disk = _num(req.get("disk_gb"), 0, 1_000_000, 0)
    try:
        if labs:
            ids = stackplan.resolve(labs, None, add, rem)
        else:                                   # no lab type picked: the chosen services stand alone
            ids = stackplan.resolve(None, ",".join(a for a in add if a.strip()), [], rem) if any(a.strip() for a in add) else []
        if not ids:
            return {"ok": False, "error": "no services selected"}
        pl = stackplan.plan(ids, cores, ram, disk)
    except KeyError as e:
        return {"ok": False, "error": str(e.args[0])}
    bom = []
    for cid, title in stacks.CATEGORIES.items():
        rows = [stacks.SERVICES[i] for i in ids if stacks.SERVICES[i].category == cid]
        if rows:
            bom.append({"category": cid, "title": title, "services": [s.as_dict() for s in rows]})
    try:
        topo_text, design_notes = design.build(ids)
    except Exception as e:            # a design failure must not hide the plan
        topo_text, design_notes = "", [f"design failed: {type(e).__name__}: {e}"]
    return {"ok": True, "services": ids, "plan": pl.as_dict(), "bom": bom, "fits_all": all(v for k, v in pl.fits.items() if k in ("cpu", "ram", "disk")),
            "hardware": [{"lab": stackplan.PROFILES[n][0], "text": stackplan.HARDWARE[n]} for n in labs if n in stackplan.HARDWARE],
            "compose": stackplan.compose(ids), "design": topo_text, "design_notes": design_notes,
            "blueprint": blueprint.build(ids, ram or 64, cores or 16, disk or 4000), "script": pvescript.build(ids),
            "host_script": blueprint.host_script(ids, ram or 64, cores or 16)}
