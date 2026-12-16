"""A one-document design report (Markdown) generated from a topology: devices, VLANs, cables, the address plan, routing, intents with
their measured path, single points of failure, scenarios and open problems. Everything comes from the model; nothing is run anywhere."""
from __future__ import annotations

import html as _html
import re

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


def _toc(text: str) -> list[str]:
    heads = [m.group(1) for m in re.finditer(r"^## (.+)$", text, re.M)]
    return ["## Contents", ""] + [f"{i}. [{h}](#{_anchor(h)})" for i, h in enumerate(heads, 1)] + [""]


def _anchor(h: str) -> str:
    return re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-")


def build(net: Net, sections=None, toc: bool = True) -> str:
    """The Markdown report. `sections` (a set of lower-case headings) keeps only those sections; `toc` adds a contents list."""
    text = _build(net)
    if sections:
        want = {s.lower() for s in sections}
        parts = re.split(r"(?m)^(?=## )", text)
        head, rest = parts[0], parts[1:]
        keep = [p for p in rest if p.splitlines()[0][3:].strip().lower() in want]
        text = head + "".join(keep)
    if toc:
        parts = text.split("\n## ", 1)
        if len(parts) == 2:
            text = parts[0] + "\n" + "\n".join(_toc("## " + parts[1])) + "\n## " + parts[1]
    return text


def section_names(net: Net) -> list[str]:
    return re.findall(r"^## (.+)$", _build(net), re.M)


def to_html(md: str) -> str:
    """A small self-contained HTML page from the report's own Markdown (headings, tables, lists, paragraphs, code). No scripts, no network."""
    out, tab = [], []

    def flush():
        if not tab:
            return
        rows = [[c.strip() for c in re.split(r"(?<!\\)\|", r.strip().strip("|"))] for r in tab if not re.match(r"^\|[-| ]+\|$", r.strip())]
        h = "<table>"
        for i, r in enumerate(rows):
            tag = "th" if i == 0 else "td"
            h += "<tr>" + "".join(f"<{tag}>{_inline(c.replace(chr(92) + '|', '|'))}</{tag}>" for c in r) + "</tr>"
        out.append(h + "</table>")
        tab.clear()

    for line in md.splitlines():
        if line.startswith("|"):
            tab.append(line)
            continue
        flush()
        m = re.match(r"^(#{1,3}) (.+)$", line)
        if m:
            n = len(m.group(1))
            out.append(f'<h{n} id="{_anchor(m.group(2))}">{_inline(m.group(2))}</h{n}>')
        elif re.match(r"^\d+\. ", line):
            out.append("<p>" + _inline(line) + "</p>")
        elif line.strip():
            out.append("<p>" + _inline(line) + "</p>")
    flush()
    title = _html.escape(next((re.sub(r"^# ", "", l) for l in md.splitlines() if l.startswith("# ")), "Design report"))
    css = ("body{font:14px/1.5 system-ui,sans-serif;max-width:980px;margin:24px auto;padding:0 16px;color:#1b2430}"
           "table{border-collapse:collapse;margin:8px 0 16px;width:100%}th,td{border:1px solid #ccd3dc;padding:4px 8px;text-align:left;vertical-align:top}"
           "th{background:#eef2f6}h2{border-bottom:1px solid #ccd3dc;padding-bottom:4px;margin-top:28px}code{background:#eef2f6;padding:1px 4px;border-radius:3px}")
    return f"<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{title}</title><style>{css}</style></head><body>\n" + "\n".join(out) + "\n</body></html>\n"


def _inline(s: str) -> str:
    s = _html.escape(s)
    s = re.sub(r"\[([^\]]+)\]\((#[a-z0-9-]*)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    return re.sub(r"(?<![\w])_([^_]+)_(?![\w])", r"<i>\1</i>", s)


def _build(net: Net) -> str:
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

    from .routing import Router
    rt = Router(net.state())
    tabs = []
    for n in t.nodes:
        if not (net.forwards(n.name) and rt.rib.get(n.name)):
            continue
        rows_ = rt.table(n.name)
        count = {p: sum(1 for r in rows_ if r["protocol"] == p) for p in ("connected", "static", "ospf", "bgp")}
        bgp = rt.bgp_summary(n.name)
        up = f"{sum(1 for p in bgp['peers'] if p['state'] == 'Established')}/{len(bgp['peers'])}" if bgp and bgp.get("asn") else ""
        tabs.append((n.name, count["connected"], count["static"], count["ospf"], count["bgp"],
                     sum(1 for r in rows_ if r["via"] == "discard"), up))
    L += ["### Routing tables (as computed, no failures)", ""]
    L += _table(["router", "connected", "static", "OSPF", "BGP", "discard", "BGP sessions up"], tabs)

    if t.ha_groups:
        L += ["## Redundancy", ""]
        L += _table(["group", "protocol", "members (priority order)", "track links"],
                    [(g.name, g.protocol, ", ".join(g.members), "yes" if g.track_links else "no") for g in t.ha_groups])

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

    L += ["## Failover estimates", "",
          "How long each intent is down if one cable or one router fails, from the configured timers (carrier loss, BFD, OSPF dead interval, BGP hold time, VRRP/CARP). "
          "These are estimates from textbook figures, not measurements.", ""]
    if len(t.nodes) + len(t.links) > 80:
        L += ["_skipped: more than 80 elements; run `topolab convergence` with --fail-link / --fail-node_", ""]
    else:
        from . import convergence
        rows = []
        for kind, name in [("link", li.id) for li in net.links if li.resolved] + [("node", n.name) for n in t.nodes if net.forwards(n.name)]:
            res = [o for o in convergence.estimate(net, [name] if kind == "node" else [], [name] if kind == "link" else []) if o.affected]
            if not res:
                continue
            lost = [o for o in res if not o.recovered]
            worst = max((o for o in res if o.recovered), key=lambda o: o.outage_ms, default=None)
            rows.append((f"{kind} {name}", f"{worst.outage_ms / 1000:g} s ({worst.name})" if worst else "-", worst.mechanism if worst else "",
                         ", ".join(o.name for o in lost) or "-"))
        L += _table(["if this fails", "worst recovered outage", "detected by", "intents that stay down"], rows)

    zoned = [n.name for n in t.nodes if n.zones]
    if zoned:
        from . import firewall
        L += ["## Firewall zones", "", "What each zone may send to each other zone, from `zones`, `zone_policy` and `zone_default`.", ""]
        for nm in zoned:
            m = firewall.matrix(net, nm)
            L += [f"**{nm}**", ""] + _table(["from", "to", "policy"], [(r["from"], r["to"], r["summary"]) for r in m["rows"]])
            if m["unzoned"]:
                L += [f"Not in any zone: {', '.join(m['unzoned'])}.", ""]
    if t.access is not None:
        from . import access
        p = access.plan(net)
        b, s = p.bandwidth, p.sessions
        L += ["## Access plan", "", f"{t.access.subscribers} subscribers on {t.access.bng}. Planning figures from the `access:` section, not measurements.", ""]
        L += _table(["profile", "subscribers", "down / up Mbit/s", "auth"], [(k, v["subscribers"], f"{v['down_mbps']:g} / {v['up_mbps']:g}", v["auth"]) for k, v in p.rows.items()])
        L += _table(["measure", "value"], [("committed down / up", f"{b['committed_down_mbps']:g} / {b['committed_up_mbps']:g} Mbit/s"),
                                           ("busy-hour down", f"{b['busy_hour_down_mbps']:g} Mbit/s"),
                                           ("uplink", f"{b['uplink_mbps']:g} Mbit/s" if b["uplink_mbps"] else "unknown"),
                                           ("oversubscription", f"{b['oversubscription']:g}:1" if b["oversubscription"] else "-"),
                                           ("sessions", f"{s['total']}" + (f" of {s['limit']}" if s["limit"] else ""))])
        if p.cgnat:
            c = p.cgnat
            L += _table(["CGNAT", "value"], [("subscribers per public address", c["subscribers_per_ip"]), ("addresses needed / available", f"{c['addresses_needed']} / {c['public_addresses']}"),
                                             ("private pool", f"{c['private_addresses']} addresses")])
        if p.ipv6:
            i = p.ipv6
            L += _table(["IPv6", "value"], [("pool", i["pool"]), ("delegated", f"/{i['pd_length']} x {i['subscribers']}"), ("used", f"{i['used_pct']}% of {i['capacity']} prefixes")]
                        + [(f"block for {b['node']}", b["block"] or "does not fit") for b in i["blocks"]])
        if p.radius:
            r = p.radius
            L += _table(["RADIUS", "value"], [("servers", ", ".join(r["servers"])), ("accounting", f"{r['accounting_per_s']}/s"), ("login storm after a restart", f"{r['login_storm_per_s']}/s"),
                                              ("CoA", "on" if r["coa"] else "off")])
        if p.vlans:
            L += _table(["access node", "subscribers", "S-VLAN", "C-VLAN"], [(v["node"], v["subscribers"], v["s_vlan"], f"{v['c_vlan_first']}-{v['c_vlan_last']}" if "c_vlan_first" in v else ", ".join(f"{k}={x}" for k, x in v["services"].items())) for v in p.vlans])

    sc = run_scenarios(net)
    if sc:
        L += ["## Scenarios", ""] + _table(["scenario", "result"], [(r.name, "pass" if r.passed else "FAIL") for r in sc])

    if t.suppress:
        L += ["## Accepted findings", "", "These findings are listed under `suppress:` and are not counted as open problems.", ""]
        L += _table(["code", "where", "reason"], [(s.code, s.where, s.reason) for s in t.suppress])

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
