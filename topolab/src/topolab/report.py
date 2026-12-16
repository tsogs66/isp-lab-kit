"""A one-document design report (Markdown) generated from a topology: devices, VLANs, cables, the address plan, routing, intents with
their measured path, single points of failure, scenarios and open problems. Everything comes from the model; nothing is run anywhere."""
from __future__ import annotations

from . import pathmetrics
from .checks import validate
from .net import Net
from .reach import blast, resolve_intents, run_scenarios


def _cell(x) -> str:
    return str(x if x not in (None, "") else "-").replace("|", "\\|").replace("\n", " ")


def _table(head, rows) -> list[str]:
    if not rows:
        return ["_none_", ""]
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows]
    return out + [""]


def build(net: Net) -> str:
    t = net.t
    diags = validate(t)
    errs, warns = [d for d in diags if d.level == "error"], [d for d in diags if d.level == "warning"]
    L = [f"# {t.meta.name}", ""]
    if t.meta.description:
        L += [t.meta.description, ""]
    L += [f"{len(t.nodes)} devices, {len(t.links)} cables, {len(t.vlans)} VLANs, {len(resolve_intents(net))} intents. "
          f"{len(errs)} errors and {len(warns)} warnings.", ""]

    L += ["## Devices", ""]
    L += _table(["name", "role", "kind", "interfaces", "HA"],
                [(n.name, n.role, n.kind, len(n.interfaces), net.ha_of.get(n.name, "")) for n in t.nodes])

    if t.vlans:
        L += ["## VLANs", ""]
        L += _table(["id", "name", "subnet", "gateway", "purpose"], [(v.id, v.name, v.subnet, v.gateway, v.purpose) for v in t.vlans])

    L += ["## Cables", ""]
    L += _table(["id", "a", "b", "role", "latency ms", "Mbit/s"],
                [(li.id, f"{li.a_node}:{li.a_if}", f"{li.b_node}:{li.b_if}", li.link.role, li.link.latency_ms, li.link.bandwidth_mbps)
                 for li in net.links])

    plan = []
    for n in t.nodes:
        for i in n.interfaces:
            plan += [(a, n.name, i.name, "address") for a in i.addresses] + [(a, n.name, i.name, "VIP") for a in i.vips]
            for s in i.subinterfaces:
                plan += [(a, n.name, f"{i.name}.{s.vlan}", "address") for a in s.addresses] + [(a, n.name, f"{i.name}.{s.vlan}", "VIP") for a in s.vips]
        for s in n.svis:
            plan += [(a, n.name, f"svi{s.vlan}", "address") for a in s.addresses] + [(a, n.name, f"svi{s.vlan}", "VIP") for a in s.vips]
    L += ["## Address plan", ""]
    L += _table(["address", "device", "interface", "kind"], sorted(plan, key=lambda r: (":" in r[0], r[0])))

    routing = []
    for n in t.nodes:
        bits = []
        if n.ospf and n.ospf.enabled:
            ar = sorted({n.ospf.area, *[a.id for a in n.ospf.areas]})
            bits.append("OSPF areas " + ", ".join(ar) + (f" (stub {', '.join(n.ospf.stub_areas)})" if n.ospf.stub_areas else ""))
        if n.bgp and n.bgp.enabled:
            bits.append(f"BGP AS{n.bgp.asn}, {len(n.bgp.neighbors)} neighbours")
        if n.routes:
            bits.append(f"{len(n.routes)} static")
        if n.gateway or n.gateway6:
            bits.append("default via " + ", ".join(x for x in (n.gateway, n.gateway6) if x))
        if n.port_forwards:
            bits.append(f"{len(n.port_forwards)} port forwards")
        if bits:
            routing.append((n.name, "; ".join(bits)))
    L += ["## Routing", ""] + _table(["device", "configuration"], routing)

    st = net.state()
    rows = []
    for it in resolve_intents(net):
        if it.from_ not in net.nodes or it.to not in net.nodes:
            rows.append((it.name, f"{it.from_} -> {it.to}", "unknown node", "", ""))
            continue
        v = st.probe(it.from_, it.to, it.proto, it.port)
        sla = pathmetrics.sla_problem(net, st, it, v)
        ok = v.ok == (it.expect == "reachable") and sla is None
        m = pathmetrics.measure(net, v.path) if v.ok and len(v.path) > 1 else None
        extra = ""
        if m and (m["rtt_ms"] or m["bottleneck_mbps"] is not None):
            extra = (f"{m['rtt_ms']:g} ms RTT" if m["rtt_ms"] else "") + (f" {m['bottleneck_mbps']:g} Mbit/s" if m["bottleneck_mbps"] is not None else "")
        rows.append((it.name, f"{it.from_} -> {it.to}" + (f" {it.proto or ''}/{it.port}" if it.port else ""),
                     "OK" if ok else "BROKEN", " > ".join(v.path) if v.ok else (v.reason or sla), extra.strip()))
    L += ["## Intents", ""] + _table(["intent", "flow", "status", "path / reason", "latency, bandwidth"], rows)

    rep = blast(net)
    spofs = [(" + ".join(i.failed), ", ".join(i.lost)) for i in rep.spofs]
    L += ["## Single points of failure", "",
          "Elements whose loss alone breaks at least one intent (counting latency and bandwidth targets).", ""]
    L += _table(["if this fails", "these intents break"], spofs)

    sc = run_scenarios(net)
    if sc:
        L += ["## Scenarios", ""] + _table(["scenario", "result"], [(r.name, "pass" if r.passed else "FAIL") for r in sc])

    L += ["## Open problems", ""]
    areas = {}
    for d in diags:
        if d.level != "info":
            areas[d.code.split("-")[0]] = areas.get(d.code.split("-")[0], 0) + 1
    if areas:
        L += ["By area: " + ", ".join(f"{k} {v}" for k, v in sorted(areas.items())), ""]
    L += _table(["level", "code", "where", "message"], [(d.level, d.code, d.where, d.message) for d in diags if d.level != "info"])
    L += ["_Generated by topolab from the topology model. Nothing here was measured on real equipment._", ""]
    return "\n".join(L)
