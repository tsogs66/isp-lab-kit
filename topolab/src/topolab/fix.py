"""Suggested fixes for some of the problems `validate` reports, as edits for `topolab edit` / the Edit dialog.

A fix is only offered when applying it really clears a problem of the code it targets and adds no new error: each candidate is run through
`apply_edit` first, so a suggestion is never worse than the file it started from. Nothing is written here; the caller applies the edit it picks.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

import yaml

from .checks import _ifnames, validate
from .edit import EditError, apply_edit
from .loader import TopologyError, from_dict
from .net import Net
from .reach import resolve_intents


@dataclass
class Fix:
    code: str              # the problem this clears
    title: str             # what the fix does, in one line
    op: dict               # the edit to apply (an `apply_edit` operation)
    clears: list = field(default_factory=list)    # problems the edit removes: (level, code, message)
    adds: list = field(default_factory=list)      # problems it adds (never an error)


def _plain(text: str) -> dict:
    import yaml
    return yaml.safe_load(text)


def combine(ops: list) -> dict:
    """One edit that applies the given ones in order, all or nothing (a fix that is itself a batch is flattened)."""
    flat = []
    for o in ops:
        flat.extend(o["ops"] if o.get("op") == "batch" else [o])
    return flat[0] if len(flat) == 1 else {"op": "batch", "ops": flat}


def _candidates(text: str, topo, diags) -> list:
    """(code, title, op) for every fix that might clear a reported problem."""
    out, codes = [], {d.code for d in diags}
    net = Net(topo)
    if "L2-VLAN-UNDEFINED" in codes:
        seen = set()
        for d in diags:
            m = re.match(r"VLAN (\d+) is used but not defined", d.message) if d.code == "L2-VLAN-UNDEFINED" else None
            if m and int(m.group(1)) not in seen:
                seen.add(int(m.group(1)))
                v = int(m.group(1))
                out.append(("L2-VLAN-UNDEFINED", f"define VLAN {v} (name vlan{v})", {"op": "add_vlan", "id": v, "name": f"vlan{v}"}))
    for li in net.links:
        if not li.resolved:
            continue
        ea, eb = net.eff(li.a_node, li.a_if), net.eff(li.b_node, li.b_if)
        if "L2-MTU" in codes and ea.mtu != eb.mtu and net.iface(li.a_node, li.a_if) and net.iface(li.b_node, li.b_if):
            low, hi = ((li.a_node, li.a_if, ea.mtu), (li.b_node, li.b_if, eb.mtu)) if ea.mtu < eb.mtu else ((li.b_node, li.b_if, eb.mtu), (li.a_node, li.a_if, ea.mtu))
            out.append(("L2-MTU", f"raise the MTU of {low[0]}:{low[1]} from {low[2]} to {hi[2]} to match {hi[0]}:{hi[1]}",
                        {"op": "set_interface", "node": low[0], "name": low[1], "set": {"mtu": hi[2]}}))
        if "L2-BW-SPEED" in codes and li.link.bandwidth_mbps is not None:
            sp = [x for x in (net.iface(li.a_node, li.a_if).speed, net.iface(li.b_node, li.b_if).speed) if x]
            if sp and li.link.bandwidth_mbps > min(sp):
                out.append(("L2-BW-SPEED", f"set the bandwidth of {li.id} to the {min(sp)} Mbit/s its slower port runs at",
                            {"op": "set_link", "id": li.id, "set": {"bandwidth_mbps": min(sp)}}))
    seen_pairs = set()
    for d in diags:
        if d.code == "L2-LAG-MODE":
            m = re.match(r"(\S+):(\S+) is (\S+) but (\S+):(\S+) is (\S+)$", d.message)
            if m and frozenset(((m[1], m[2]), (m[4], m[5]))) not in seen_pairs:
                seen_pairs.add(frozenset(((m[1], m[2]), (m[4], m[5]))))
                out.append(("L2-LAG-MODE", f"make {m[4]}:{m[5]} {m[3]} like {m[1]}:{m[2]}", {"op": "set_interface", "node": m[4], "name": m[5], "set": {"lag_mode": m[3]}}))
        elif d.code == "L2-LAG-LACP-RATE":
            m = re.match(r"(\S+):(\S+) sends LACPDUs (\S+) but (\S+):(\S+) sends them (\S+):", d.message)
            if m:
                slow = (m[1], m[2]) if m[3] == "slow" else (m[4], m[5])
                out.append(("L2-LAG-LACP-RATE", f"set {slow[0]}:{slow[1]} to fast LACPDUs like its peer", {"op": "set_interface", "node": slow[0], "name": slow[1], "set": {"lacp_rate": "fast"}}))
        elif d.code == "INT-SELF":
            m = re.match(r"intent (.+?): from and to are the same", d.message)
            if m:
                out.append(("INT-SELF", f"remove intent {m[1]} (it tests a device against itself)", {"op": "remove_intent", "name": m[1]}))
        elif d.code == "INT-DUP-PAIR":
            m = re.match(r"intents (.+?) and (.+?) test the same thing", d.message)
            if m:
                out.append(("INT-DUP-PAIR", f"remove intent {m[2]} (it repeats {m[1]})", {"op": "remove_intent", "name": m[2]}))
    for d in diags:
        if d.code == "VLAN-UNUSED":
            m = re.match(r"VLAN (\d+) \((.*)\) is defined but", d.message)
            if m:
                out.append(("VLAN-UNUSED", f"remove VLAN {m[1]} ({m[2]}), which nothing uses", {"op": "remove_vlan", "id": int(m[1])}))
        elif d.code == "INT-NODE":
            m = re.match(r"intent (.+?): unknown node", d.message)
            if m and not any(c[0] == "INT-NODE" and c[2]["name"] == m[1] for c in out):
                out.append(("INT-NODE", f"remove intent {m[1]}, which names a device that does not exist", {"op": "remove_intent", "name": m[1]}))
    if "INT-PORT-PROTO" in codes:
        for it in topo.intents:
            if it.port is not None and it.proto not in ("tcp", "udp"):
                spec = {k: v for k, v in (("name", it.name), ("from", it.from_), ("to", it.to), ("expect", it.expect), ("port", it.port),
                                         ("max_rtt_ms", it.max_rtt_ms), ("min_bandwidth_mbps", it.min_bandwidth_mbps)) if v is not None}
                out.append(("INT-PORT-PROTO", f"intent {it.name}: has port {it.port} but no tcp/udp protocol: make it tcp (the intent moves to the end of the list)",
                            {"op": "batch", "ops": [{"op": "remove_intent", "name": it.name}, {"op": "add_intent", **spec, "proto": "tcp"}]}))
    if "SCENARIO-NO-EXPECT" in codes:
        its = resolve_intents(net)
        for sc in topo.scenarios:
            if sc.expect or not sc.fail:
                continue
            st = net.state([f.split(":", 1)[1] for f in sc.fail if f.startswith("node:")], [f.split(":", 1)[1] for f in sc.fail if f.startswith("link:")])
            keep = [i for i in its if i.from_ in net.nodes and i.to in net.nodes and st.reachable(i.from_, i.to) == (i.expect == "reachable")]
            if keep:
                new = {"op": "add_scenario", "name": sc.name, "fail": list(sc.fail), "expect": [{"intent": i.name, **({} if i.expect == "reachable" else {"reachable": False})} for i in keep]}
                if sc.description:
                    new["description"] = sc.description
                out.append(("SCENARIO-NO-EXPECT", f"scenario {sc.name}: expect the {len(keep)} intent(s) that still hold with {', '.join(sc.fail)} failed (of {len(its)})",
                            {"op": "batch", "ops": [{"op": "remove_scenario", "name": sc.name}, new]}))
    dead = []
    if "ACL-IF-MISSING" in codes or "ACL-FAMILY-MIX" in codes:
        for n in topo.nodes:
            names = _ifnames(n)
            for i, r in enumerate(n.acl):
                if any(v is not None and v not in names for v in (r.in_if, r.out_if)):
                    dead.append((n.name, i, "names an interface the device does not have", "ACL-IF-MISSING"))
                elif len({ipaddress.ip_network(v, strict=False).version for v in (r.src, r.dst) if v != "any"}) > 1:
                    dead.append((n.name, i, "mixes IPv4 and IPv6 addresses", "ACL-FAMILY-MIX"))
    for node, idx, why, code in sorted(dead, key=lambda t: (t[0], -t[1])):
        out.append((code, f"{node}: remove ACL rule #{idx + 1}, which {why} and so can never match", {"op": "remove_acl", "node": node, "index": idx}))
    shadow = []
    for d in diags:
        m = re.match(r"(\S+): rule #(\d+) .*already matches everything it would", d.message) if d.code == "ACL-SHADOWED" else None
        if m:
            shadow.append((m[1], int(m[2]) - 1))
    for node, idx in sorted(shadow, key=lambda t: (t[0], -t[1])):      # highest index first, so removing one never shifts the next
        out.append(("ACL-SHADOWED", f"{node}: remove ACL rule #{idx + 1}, which an earlier rule already covers", {"op": "remove_acl", "node": node, "index": idx}))
    if "ACL-PORT-PROTO" in codes:
        for n in topo.nodes:
            for i, r in enumerate(n.acl):
                if r.port is not None and r.proto is None:
                    rule = {k: v for k, v in r.model_dump(exclude_none=True).items() if k not in ("proto",) and not (k == "log" and not v)
                            and not (k in ("src", "dst") and v == "any")}
                    out.append(("ACL-PORT-PROTO", f"{n.name}: rule #{i + 1} has port {r.port} but no protocol: make it tcp",
                                {"op": "batch", "ops": [{"op": "remove_acl", "node": n.name, "index": i},
                                                        {"op": "add_acl", "node": n.name, "position": i, **rule, "proto": "tcp"}]}))
    return out


def suggest_fixes(text: str) -> list[Fix]:
    """Fixes for the problems in `text` that this module knows how to clear. Raises EditError when the text is not a valid topology."""
    try:
        topo = from_dict(_plain(text))
    except (TopologyError, TypeError, AttributeError, ValueError, yaml.YAMLError) as e:
        raise EditError(f"the topology is not valid, so no fixes can be suggested: {e}") from e
    diags = validate(topo)
    fixes = []
    for code, title, op in _candidates(text, topo, diags):
        try:
            r = apply_edit(text, op)
        except EditError:
            continue
        if not any(x[1] == code for x in r.removed) or any(x[0] == "error" for x in r.added):
            continue
        fixes.append(Fix(code, title, op, [list(x) for x in r.removed], [list(x) for x in r.added]))
    return fixes
