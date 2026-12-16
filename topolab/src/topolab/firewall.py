"""Zone matrix: what each zone may send to each other zone on a node, read from `zones`, `zone_policy`, `zone_default` and `intra_zone`."""
from __future__ import annotations

from .net import Net


def _rule_text(r) -> str:
    what = (r.proto or "any") + (f"/{r.port}" if r.port else "")
    return (f"{r.action} {what}" + ("" if r.src == "any" else f" from {r.src}") + ("" if r.dst == "any" else f" to {r.dst}")
            + (f" ({r.comment})" if r.comment else ""))


def matrix(net: Net, node: str) -> dict:
    n = net.nodes[node]
    zones = [z.name for z in n.zones]
    rows = []
    for a in zones:
        for b in zones:
            if a == b:
                rows.append({"from": a, "to": b, "default": n.intra_zone, "rules": [], "summary": f"{n.intra_zone} (intra_zone)"})
                continue
            rules = [_rule_text(r) for r in n.zone_policy if r.from_ == a and r.to == b]
            default = "deny" if n.zone_default == "deny" else "acl"
            if not rules:
                s = "deny (zone_default)" if default == "deny" else "decided by the acl"
            else:
                s = "; ".join(rules) + ("; else deny" if default == "deny" else "; else the acl decides")
            rows.append({"from": a, "to": b, "default": default, "rules": rules, "summary": s})
    unzoned = sorted({i.name for i in n.interfaces if not any(i.name in z.interfaces for z in n.zones) and (i.addresses or i.mode != "routed") and not i.lag})
    return {"node": node, "zones": {z.name: z.interfaces for z in n.zones}, "rows": rows, "unzoned": unzoned,
            "acl_rules": len(n.acl), "acl_default": n.acl_default}


def render(m: dict) -> str:
    L = [f"{m['node']}: zones " + ", ".join(f"{k} [{', '.join(v) or '-'}]" for k, v in m["zones"].items())]
    w = max((len(z) for z in m["zones"]), default=4)
    for r in m["rows"]:
        L.append(f"  {r['from']:<{w}} -> {r['to']:<{w}}  {r['summary']}")
    if m["unzoned"]:
        L.append("  not in any zone (outside the zone policy; the acl applies): " + ", ".join(m["unzoned"]))
    if m["acl_rules"] or m["acl_default"] == "deny":
        L.append(f"  acl: {m['acl_rules']} rule(s), default {m['acl_default']} (applies to unzoned, intra-zone and 'else the acl decides' traffic)")
    return "\n".join(L)
