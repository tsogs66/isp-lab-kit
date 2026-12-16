"""Compare two topologies: what a change does to the design, the routes, the intents and the single points of failure."""
from __future__ import annotations

from .checks import validate
from .net import Net
from .pathmetrics import measure, sla_problem
from .reach import blast, resolve_intents
from .routing import Router


def _links(net: Net) -> set:
    return {tuple(sorted((f"{li.a_node}:{li.a_if}", f"{li.b_node}:{li.b_if}"))) for li in net.links if li.resolved}


def _routes(net: Net) -> dict:
    rt = Router(net.state())
    return {n: {(r["prefix"], r["protocol"], r["via"] or "") for r in rt.table(n)} for n in rt.rib if net.forwards(n)}


def _intents(net: Net) -> dict:
    st = net.state()
    out = {}
    for it in resolve_intents(net):
        if it.from_ not in net.nodes or it.to not in net.nodes:
            continue
        v = st.probe(it.from_, it.to, it.proto, it.port)
        sla = sla_problem(net, st, it, v)
        rtt = measure(net, v.path, st.failed_links, st.failed_nodes)["rtt_ms"] if v.ok and v.path else None
        out[it.name] = {"ok": v.ok == (it.expect == "reachable") and sla is None, "reachable": v.ok, "path": list(v.path),
                        "reason": v.reason or sla or "", "rtt": rtt}
    return out


def _diags(net: Net) -> set:
    return {(d.level, d.code, d.where, d.message) for d in validate(net.t) if d.level != "info"}


def diff(old: Net, new: Net) -> dict:
    on, nn = set(old.nodes), set(new.nodes)
    ol, nl = _links(old), _links(new)
    orr, nr = _routes(old), _routes(new)
    routes = {}
    for n in sorted(set(orr) & set(nr)):
        add, rem = sorted(nr[n] - orr[n]), sorted(orr[n] - nr[n])
        if add or rem:
            routes[n] = {"added": [list(x) for x in add], "removed": [list(x) for x in rem]}
    oi, ni = _intents(old), _intents(new)
    intents = {"added": sorted(set(ni) - set(oi)), "removed": sorted(set(oi) - set(ni)), "broken": [], "fixed": [], "rerouted": [], "latency": []}
    for name in sorted(set(oi) & set(ni)):
        a, b = oi[name], ni[name]
        if a["ok"] and not b["ok"]:
            intents["broken"].append({"name": name, "reason": b["reason"]})
        elif not a["ok"] and b["ok"]:
            intents["fixed"].append(name)
        elif a["ok"] and b["ok"] and a["path"] != b["path"]:
            intents["rerouted"].append({"name": name, "old": a["path"], "new": b["path"]})
        if b["ok"] and a["rtt"] is not None and b["rtt"] is not None and a["rtt"] != b["rtt"]:
            intents["latency"].append({"name": name, "old_ms": a["rtt"], "new_ms": b["rtt"]})
    od, nd = _diags(old), _diags(new)
    osp, nsp = set(i.failed[0] for i in blast(old).spofs), set(i.failed[0] for i in blast(new).spofs)
    d = {
        "nodes": {"added": sorted(nn - on), "removed": sorted(on - nn)},
        "links": {"added": [list(x) for x in sorted(nl - ol)], "removed": [list(x) for x in sorted(ol - nl)]},
        "routes": routes,
        "intents": intents,
        "diagnostics": {"new": [dict(zip(("level", "code", "where", "message"), x)) for x in sorted(nd - od)],
                        "resolved": [dict(zip(("level", "code", "where", "message"), x)) for x in sorted(od - nd)]},
        "spofs": {"new": sorted(nsp - osp), "resolved": sorted(osp - nsp)},
    }
    d["regressions"] = (
        [f"intent {x['name']} no longer holds: {x['reason'] or 'expectation changed'}" for x in intents["broken"]]
        + [f"new {x['level']} {x['code']}: {x['message']}" for x in d["diagnostics"]["new"] if x["level"] == "error"]
        + [f"new single point of failure: {x}" for x in d["spofs"]["new"]]
    )
    return d


def render(d: dict) -> str:
    out = []

    def sec(title, lines):
        if lines:
            out.append(title)
            out.extend("  " + x for x in lines)

    sec("nodes", [f"+ {x}" for x in d["nodes"]["added"]] + [f"- {x}" for x in d["nodes"]["removed"]])
    sec("links", [f"+ {a} <-> {b}" for a, b in d["links"]["added"]] + [f"- {a} <-> {b}" for a, b in d["links"]["removed"]])
    rl = []
    for n, r in d["routes"].items():
        rl += [f"{n}: + {p} ({proto}{' via ' + v if v else ''})" for p, proto, v in r["added"]]
        rl += [f"{n}: - {p} ({proto}{' via ' + v if v else ''})" for p, proto, v in r["removed"]]
    sec("routes (nodes present in both)", rl)
    i = d["intents"]
    sec("intents", [f"+ {x} (new)" for x in i["added"]] + [f"- {x} (gone)" for x in i["removed"]]
        + [f"BROKEN {x['name']}: {x['reason']}" for x in i["broken"]] + [f"fixed  {x}" for x in i["fixed"]]
        + [f"rtt    {x['name']}: {x['old_ms']:g} ms => {x['new_ms']:g} ms round trip ({'slower' if x['new_ms'] > x['old_ms'] else 'faster'})" for x in i["latency"]]
        + [f"path   {x['name']}: {' > '.join(x['old'])}  =>  {' > '.join(x['new'])}" for x in i["rerouted"]])
    sec("diagnostics", [f"+ {x['level']} {x['code']}: {x['message']}" for x in d["diagnostics"]["new"]]
        + [f"- {x['level']} {x['code']}: {x['message']}" for x in d["diagnostics"]["resolved"]])
    sec("single points of failure", [f"+ {x}" for x in d["spofs"]["new"]] + [f"- {x}" for x in d["spofs"]["resolved"]])
    if not out:
        return "no differences in nodes, links, routes, intents, diagnostics or single points of failure"
    out.append("")
    out.append(f"regressions: {len(d['regressions'])}" + "".join(f"\n  ! {x}" for x in d["regressions"]))
    return "\n".join(out)
