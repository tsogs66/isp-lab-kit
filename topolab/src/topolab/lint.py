"""Second-line design lint: duplicates, dead settings and things that can never match. Everything here is derived from the model."""
from __future__ import annotations

import ipaddress

from .net import Net
from .routing import Router


def D(level, code, message, where=""):
    from .checks import D as _D
    return _D(level, code, message, where)


def _nets(n):
    """Every address network configured on a node (interfaces, subinterfaces, SVIs)."""
    out = []
    for i in n.interfaces:
        out += [ipaddress.ip_interface(a).network for a in i.addresses]
        for s in i.subinterfaces:
            out += [ipaddress.ip_interface(a).network for a in s.addresses]
    for s in n.svis:
        out += [ipaddress.ip_interface(a).network for a in s.addresses]
    return out


def _dups(items):
    seen, out = set(), []
    for x in items:
        if x in seen and x not in out:
            out.append(x)
        seen.add(x)
    return out


def check_lint(net: Net) -> list:
    out = []
    t = net.t
    rt = Router(net.state())
    all_nets = [r.net for rib in rt.rib.values() for r in rib if r.net.prefixlen > 0]   # a default route overlaps everything
    used_vlans = {l.vlan for l in t.links if l.vlan is not None}
    for n in net.nodes.values():
        for i in n.interfaces:
            used_vlans |= {v for v in (i.vlan, i.native) if v is not None}
            used_vlans |= set(i.allowed) if isinstance(i.allowed, list) else set()
            used_vlans |= {s.vlan for s in i.subinterfaces}
        used_vlans |= {s.vlan for s in n.svis}
        o = n.ospf if n.ospf and n.ospf.enabled else None
        b = n.bgp if n.bgp and n.bgp.enabled else None
        local_static = any(r.src == "static" for r in rt.rib.get(n.name, []))
        for who, c in (("OSPF", o), ("BGP", b)):
            if not c:
                continue
            for x in c.redistribute_deny:
                p = ipaddress.ip_network(x, strict=False)
                if not any(p.version == q.version and p.overlaps(q) for q in all_nets):
                    out.append(D("warning", "REDIST-DENY-UNUSED", f"{n.name}: {who} redistribute_deny {x} overlaps no route anywhere in the topology (a typo?)", n.name))
            if "static" in c.redistribute and not local_static:
                out.append(D("warning", "REDIST-EMPTY", f"{n.name}: {who} redistributes static routes but the node has none", n.name))
        if o:
            mine = _nets(n)
            for a in o.areas:
                nets = [ipaddress.ip_network(x, strict=False) for x in a.networks]
                if not any(m.version == q.version and m.subnet_of(q) for m in mine for q in nets):
                    out.append(D("warning", "OSPF-AREA-NO-IF", f"{n.name}: OSPF area {a.id} lists networks that none of the node's interfaces is in, so the area is empty here", n.name))
        if b:
            if not b.neighbors:
                out.append(D("warning", "BGP-NO-NEIGHBORS", f"{n.name}: BGP is enabled but has no neighbors, so it exchanges nothing", n.name))
            for p in _dups(b.networks):
                out.append(D("warning", "BGP-NETWORK-DUP", f"{n.name}: bgp network {p} is listed more than once", n.name))
            for p in _dups([a.prefix for a in b.aggregates]):
                out.append(D("warning", "BGP-AGGREGATE-DUP", f"{n.name}: bgp aggregate {p} is listed more than once", n.name))
        if n.acl and not net.forwards(n.name):
            out.append(D("warning", "ACL-NOFORWARD", f"{n.name}: has an ACL but does not forward traffic (ACLs filter transit traffic only), so it has no effect", n.name))
        if (n.management_allow or n.antispoof) and n.role not in ("router", "firewall", "bng"):
            out.append(D("warning", "MGMT-ON-HOST", f"{n.name}: management_allow/antispoof only produce config for a router, firewall or bng; this {n.role} gets none", n.name))
        has6 = any(ipaddress.ip_interface(a).version == 6 for i in n.interfaces for a in list(i.addresses) + [x for s in i.subinterfaces for x in s.addresses]) \
            or any(ipaddress.ip_interface(a).version == 6 for s in n.svis for a in s.addresses)
        for m in n.management_allow:
            if m.src != "any" and ipaddress.ip_network(m.src, strict=False).version == 6 and not has6:
                out.append(D("warning", "MGMT-V6-NO-ADDR", f"{n.name}: management_allow {m.proto}/{m.port} from {m.src} is IPv6, but {n.name} has no IPv6 address: the rule never matches and is left out of the generated config", n.name))
            if m.src == "any" and m.port in (22, 23, 80, 443, 8291, 8728, 8729, 8080):
                out.append(D("warning", "MGMT-ANY-SOURCE", f"{n.name}: management port {m.proto}/{m.port} is open to any source: restrict src to an admin network", n.name))
        if net.forwards(n.name) and n.acl_default == "deny" and not any(r.action == "permit" for r in n.acl):
            out.append(D("warning", "ACL-DEFAULT-DENY-EMPTY", f"{n.name}: acl_default is deny and no rule permits anything, so all transit traffic is blocked", n.name))
        for x in n.nat:
            i = next((q for q in n.interfaces if q.name == x), None)
            if i is not None and not i.addresses and not any(s.addresses for s in i.subinterfaces):
                out.append(D("warning", "NAT-NO-ADDR", f"{n.name}: nat interface {x} has no address to masquerade to", n.name))
        for fam, net0 in (("IPv4", "0.0.0.0/0"), ("IPv6", "::/0")):
            d = [r for r in n.routes if not r.discard and ipaddress.ip_network(r.prefix, strict=False) == ipaddress.ip_network(net0)]
            for k in {(r.distance, r.metric) for r in d}:
                vias = {r.via for r in d if (r.distance, r.metric) == k}
                if len(vias) > 1:
                    out.append(D("warning", "ROUTE-DEFAULT-TIE", f"{n.name}: {len(vias)} {fam} default routes tie on distance {k[0]} and metric {k[1]}: "
                                 "set different metrics to make one primary and the others backups", n.name))
    for v in t.vlans:
        if v.id not in used_vlans:
            out.append(D("info", "VLAN-UNUSED", f"VLAN {v.id} ({v.name}) is defined but no port, subinterface or SVI uses it", f"vlan {v.id}"))
    pairs = {}
    for it in t.intents:
        if it.from_ == it.to:
            out.append(D("error", "INT-SELF", f"intent {it.name}: from and to are the same node ({it.from_})", it.name))
        key = (it.from_, it.to, it.proto, it.port, it.expect)
        if key in pairs and pairs[key] != it.name:
            out.append(D("warning", "INT-DUP-PAIR", f"intents {pairs[key]} and {it.name} test the same thing ({it.from_} -> {it.to})", it.name))
        pairs.setdefault(key, it.name)
    for sc in t.scenarios:
        if sc.fail and not sc.expect:
            out.append(D("warning", "SCENARIO-NO-EXPECT", f"scenario {sc.name} fails {', '.join(sc.fail)} but has no expect: it tests nothing", sc.name))
    return out
