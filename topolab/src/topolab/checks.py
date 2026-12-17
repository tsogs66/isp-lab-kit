"""Static design checks. Each returns Diagnostics; `validate()` runs them all.

Codes are stable (L2-*, L3-*, HA-*, STP-*, REF-*, INT-*) so CI can gate on specific ones.
"""
from __future__ import annotations

import ipaddress
from collections import defaultdict

from .diag import Diagnostic as D
from .net import Net, split_end
from .stp import bridge_edges, bridge_priority, find_loops, run_stp
from .routing import Router
from .lint import check_lint
from .model import Topology


def validate(topo: Topology) -> list[D]:
    net = Net(topo)
    out: list[D] = []
    for fn in (check_refs, check_links, check_lags, check_vlans, check_l3, check_ha, check_loops, check_stp, check_routes, check_intents, check_access, check_zones, check_lint):
        out.extend(fn(net))
    order = {"error": 0, "warning": 1, "info": 2}
    out = list(dict.fromkeys(out))   # a LAG with 2 members would report the same finding twice
    for sp in topo.suppress:
        hit = [d for d in out if d.code == sp.code and (sp.where is None or sp.where in d.where)]
        gone = [d for d in hit if d.level != "error"]
        if not hit:
            out.append(D("warning", "SUPPRESS-UNUSED", f"suppress {sp.code}{' at ' + sp.where if sp.where else ''} matched no finding: remove it", sp.code))
        elif len(gone) < len(hit):
            out.append(D("warning", "SUPPRESS-ERROR", f"suppress {sp.code}: errors cannot be suppressed, fix the cause", sp.code))
        out = [d for d in out if d not in gone]
    return sorted(out, key=lambda d: (order[d.level], d.code, d.where))


# ---------------------------------------------------------------- references
def check_refs(net: Net) -> list[D]:
    out = [D("error", "REF-DUP-NODE", f"node name used twice: {n}", n) for n in net.dup_nodes]
    seen_ids, used_ends = {}, {}
    for li in net.links:
        if li.id in seen_ids:
            out.append(D("error", "REF-DUP-LINK", f"link id {li.id} used twice", li.id))
        seen_ids[li.id] = True
        for node, ifn in ((li.a_node, li.a_if), (li.b_node, li.b_if)):
            if node not in net.nodes:
                out.append(D("error", "REF-NODE", f"link {li.id}: unknown node {node!r}", li.id))
            elif net.iface(node, ifn) is None:
                out.append(D("error", "REF-IFACE", f"link {li.id}: node {node} has no interface {ifn!r}", li.id))
            else:
                if net.iface(node, ifn).type == "lag":
                    out.append(D("error", "REF-LAG-LINK", f"link {li.id}: {node}:{ifn} is a LAG; cable its member ports", li.id))
                if (node, ifn) in used_ends:
                    out.append(D("error", "REF-PORT-REUSED", f"{node}:{ifn} is on both {used_ends[(node, ifn)]} and {li.id}", li.id))
                used_ends[(node, ifn)] = li.id
        if li.a_node == li.b_node and li.a_if == li.b_if:
            out.append(D("error", "REF-SELF-LINK", f"link {li.id} connects a port to itself", li.id))
    for kind, items in (("ha_group", net.t.ha_groups), ("scenario", net.t.scenarios)):
        names = [x.name for x in items]
        for d in sorted({x for x in names if names.count(x) > 1}):
            out.append(D("error", "REF-DUP-NAME", f"{kind} name {d!r} is used more than once", d))
    for g in net.t.ha_groups:
        for m in sorted({x for x in g.members if g.members.count(x) > 1}):
            out.append(D("error", "REF-HA-DUP-MEMBER", f"ha_group {g.name}: {m} is listed more than once", g.name))
        for m in g.members:
            if m not in net.nodes:
                out.append(D("error", "REF-HA-MEMBER", f"ha_group {g.name}: unknown node {m!r}", g.name))
    for n in net.nodes.values():
        if n.ha_group and n.ha_group not in {g.name for g in net.t.ha_groups}:
            out.append(D("error", "REF-HA-GROUP", f"node {n.name}: unknown ha_group {n.ha_group!r}", n.name))
        names = [i.name for i in n.interfaces]
        for d in {x for x in names if names.count(x) > 1}:
            out.append(D("error", "REF-DUP-IFACE", f"node {n.name}: interface {d} declared twice", n.name))
        for i in n.interfaces:
            if i.lag and (net.iface(n.name, i.lag) is None or net.iface(n.name, i.lag).type != "lag"):
                out.append(D("error", "REF-LAG", f"{n.name}:{i.name}: lag {i.lag!r} is not a LAG interface of this node", n.name))
    for sc in net.t.scenarios:
        for f in sc.fail:
            kind, _, name = f.partition(":")
            if (kind == "node" and name not in net.nodes) or (kind == "link" and name not in net.by_id):
                out.append(D("error", "REF-SCENARIO", f"scenario {sc.name}: unknown {kind} {name!r}", sc.name))
    return out


# ---------------------------------------------------------------- L2 per link
def check_links(net: Net) -> list[D]:
    out = []
    for li in net.links:
        if not li.resolved:
            continue
        ia, ib = net.iface(li.a_node, li.a_if), net.iface(li.b_node, li.b_if)
        where = f"{li.id} {li.a_node}:{li.a_if} <-> {li.b_node}:{li.b_if}"
        if ia.speed and ib.speed and ia.speed != ib.speed:
            out.append(D("warning", "L2-SPEED", f"speed mismatch {ia.speed} vs {ib.speed} Mbit/s (will negotiate down or stay down)", where))
        sp = [x for x in (ia.speed, ib.speed) if x]
        if li.link.bandwidth_mbps is not None and sp and li.link.bandwidth_mbps > min(sp):
            out.append(D("warning", "L2-BW-SPEED", f"link bandwidth_mbps {li.link.bandwidth_mbps:g} is above the {min(sp)} Mbit/s speed of its slower port: "
                         "the cable cannot carry more than its ports run at, so the bottleneck and OSPF auto-cost use too high a figure", where))
        if ia.media and ib.media and (ia.media == "rj45") != (ib.media == "rj45") and "pon" not in (ia.media, ib.media):
            out.append(D("error", "L2-MEDIA", f"media mismatch {ia.media} vs {ib.media}: copper and fibre ports cannot be cabled together", where))
        ea, eb = net.eff(li.a_node, li.a_if), net.eff(li.b_node, li.b_if)
        if ea.mtu != eb.mtu:
            out.append(D("error", "L2-MTU", f"MTU mismatch {ea.mtu} vs {eb.mtu} (large frames silently dropped)", where))
        if ia.shutdown or ib.shutdown:
            out.append(D("warning", "L2-SHUTDOWN", "one end is administratively shut down: link never comes up", where))
        c = net.carry(li)
        for code, level, msg in c.issues:
            out.append(D(level, code, msg, where))
        if not c.vids and not any(code in ("L2-NATIVE-MISMATCH", "L2-UNTAGGED-DROPPED") for code, _, _ in c.issues):
            out.append(D("warning", "L2-NO-VLAN", "link carries no common VLAN: nothing can cross it", where))
        for v in c.vids:
            if isinstance(v, int) and net.vlans and v not in net.vlans:
                out.append(D("warning", "L2-VLAN-UNDEFINED", f"VLAN {v} is used but not defined under 'vlans'", where))
    return out


# ---------------------------------------------------------------- zones and direction-aware ACLs
def _ifnames(n) -> set:
    return {i.name for i in n.interfaces} | {f"svi{s.vlan}" for s in n.svis}


def _covers(a, b) -> bool:
    """Does match a (src, dst, proto, port) contain every packet b matches?"""
    def net_in(x, y):                                  # x contains y
        return x == "any" or (y != "any" and ipaddress.ip_network(y, strict=False).version == ipaddress.ip_network(x, strict=False).version
                              and ipaddress.ip_network(y, strict=False).subnet_of(ipaddress.ip_network(x, strict=False)))
    return net_in(a.src, b.src) and net_in(a.dst, b.dst) and (a.proto is None or a.proto == b.proto) and (a.port is None or a.port == b.port)


def check_zones(net: Net) -> list[D]:
    out = []
    for n in net.nodes.values():
        names = _ifnames(n)
        for r in n.acl:
            for f, v in (("in_if", r.in_if), ("out_if", r.out_if)):
                if v is not None and v not in names:
                    out.append(D("error", "ACL-IF-MISSING", f"{n.name}: acl rule {f} {v!r} is not an interface of the node", n.name))
        if not (n.zones or n.zone_policy):
            continue
        zn = [z.name for z in n.zones]
        for d in sorted({x for x in zn if zn.count(x) > 1}):
            out.append(D("error", "ZONE-DUP", f"{n.name}: zone {d} is defined more than once", n.name))
        seen = {}
        for z in n.zones:
            if not z.interfaces:
                out.append(D("info", "ZONE-EMPTY", f"{n.name}: zone {z.name} has no interfaces", n.name))
            for i in z.interfaces:
                if i not in names:
                    out.append(D("error", "ZONE-IF-MISSING", f"{n.name}: zone {z.name} lists interface {i!r}, which the node does not have", n.name))
                elif i in seen and seen[i] != z.name:
                    out.append(D("error", "ZONE-IF-DUP", f"{n.name}: interface {i} is in zones {seen[i]} and {z.name}; an interface belongs to one zone", n.name))
                seen[i] = z.name
        if not net.forwards(n.name):
            out.append(D("warning", "ZONE-NOFORWARD", f"{n.name}: has zones but does not forward traffic (zones filter transit traffic only), so they have no effect", n.name))
        for i in sorted(names - set(seen)):
            ifc = next((x for x in n.interfaces if x.name == i), None)
            if ifc is not None and (ifc.addresses or ifc.subinterfaces or ifc.mode != "routed") and not ifc.lag and ifc.type != "loopback":
                out.append(D("warning", "ZONE-UNZONED-IF", f"{n.name}: interface {i} is in no zone, so the zone policy does not apply to traffic on it", n.name))
        for k, r in enumerate(n.zone_policy):
            bad = [z for z in (r.from_, r.to) if z not in zn]
            if bad:
                out.append(D("error", "ZONE-REF-UNKNOWN", f"{n.name}: zone_policy rule {k + 1} names unknown zone {', '.join(bad)}", n.name))
                continue
            if r.from_ == r.to:
                out.append(D("warning", "ZONE-RULE-INTRA", f"{n.name}: zone_policy rule {k + 1} is {r.from_} -> {r.to}: use intra_zone for traffic inside a zone", n.name))
            if r.action == "permit" and r.src == "any" and r.dst == "any" and r.proto is None:
                out.append(D("warning", "ZONE-RULE-WIDE", f"{n.name}: zone_policy rule {k + 1} permits everything from {r.from_} to {r.to}", n.name))
            for e in n.zone_policy[:k]:
                if e.from_ == r.from_ and e.to == r.to and _covers(e, r):
                    out.append(D("warning", "ZONE-SHADOWED", f"{n.name}: zone_policy rule {k + 1} ({r.from_} -> {r.to}) can never match: an earlier rule covers it", n.name))
                    break
        if n.zone_policy == [] and len(zn) > 1 and n.zone_default == "deny":
            out.append(D("info", "ZONE-NO-POLICY", f"{n.name}: zones but no zone_policy and zone_default deny: all traffic between zones is dropped", n.name))
    return out


# ---------------------------------------------------------------- ISP access plan
def check_access(net: Net) -> list[D]:
    a = net.t.access
    if a is None:
        return []
    from . import access
    out = []
    if a.bng not in net.nodes:
        return [D("error", "ACCESS-BNG-MISSING", f"access.bng {a.bng!r} is not a node", "access")]
    for an in a.access_nodes:
        if an.node not in net.nodes:
            out.append(D("error", "ACCESS-NODE-MISSING", f"access_nodes: {an.node!r} is not a node", "access"))
    if abs(sum(p.share for p in a.profiles) - 1) > 0.01:
        out.append(D("warning", "ACCESS-SHARE-SUM", f"profile shares add up to {sum(p.share for p in a.profiles):g}, not 1: they are scaled to fit", "access"))
    stated = sum(n.subscribers for n in a.access_nodes if n.subscribers is not None)
    if a.access_nodes and stated > a.subscribers:
        out.append(D("error", "ACCESS-SUBS-MISMATCH", f"access nodes state {stated} subscribers but the plan has {a.subscribers}", "access"))
    p = access.plan(net)
    b = p.bandwidth
    if b["uplink_mbps"] is None:
        out.append(D("info", "ACCESS-NO-UPLINK", "the BNG's uplink capacity is unknown: set access.uplink_mbps or bandwidth_mbps on its isp/uplink links", "access"))
    else:
        if b["busy_hour_utilisation_pct"] > 100:
            out.append(D("error", "ACCESS-BUSY-HOUR", f"busy-hour demand {b['busy_hour_down_mbps']:g} Mbit/s is above the {b['uplink_mbps']:g} Mbit/s uplink", "access"))
        elif b["busy_hour_utilisation_pct"] > 70:
            out.append(D("warning", "ACCESS-BUSY-HOUR", f"busy-hour demand fills {b['busy_hour_utilisation_pct']:g}% of the uplink: little room to grow or to lose a link", "access"))
        if b["oversubscription"] > 20:
            out.append(D("warning", "ACCESS-OVERSUB", f"{b['oversubscription']:g}:1 oversubscription of the uplink (committed {b['committed_down_mbps']:g} Mbit/s over {b['uplink_mbps']:g}); "
                                                     "residential networks are usually planned at 20:1 or less", "access"))
    s = p.sessions
    if s["limit"]:
        if s["total"] > s["limit"]:
            out.append(D("error", "ACCESS-BNG-SESSIONS", f"{s['total']} sessions against a limit of {s['limit']}", "access"))
        elif s["used_pct"] > 80:
            out.append(D("warning", "ACCESS-BNG-SESSIONS", f"{s['used_pct']:g}% of the BNG's session limit is used; keep headroom for reconnect storms after an outage", "access"))
    elif any(r["auth"] == "pppoe" for r in p.rows.values()):
        out.append(D("info", "ACCESS-NO-SESSION-LIMIT", "max_sessions is not set: check the BNG's PPPoE session limit against the subscriber count", "access"))
    if a.cgnat:
        c = p.cgnat
        if c["subscribers_per_ip"] == 0:
            out.append(D("error", "CGNAT-BLOCK-TOO-BIG", "ports_per_subscriber does not fit in the usable port range", "access"))
        else:
            if c["subscribers_capacity"] < a.subscribers:
                out.append(D("error", "CGNAT-POOL-SMALL", f"the public pools hold {c['public_addresses']} addresses = {c['subscribers_capacity']} subscribers at "
                                                           f"{a.cgnat.ports_per_subscriber} ports each; {a.subscribers} need {c['addresses_needed']} addresses", "access"))
            elif c["headroom_pct"] < 10:
                out.append(D("warning", "CGNAT-POOL-TIGHT", f"only {c['headroom_pct']}% headroom in the CGNAT pool", "access"))
        if a.cgnat.ports_per_subscriber < 512:
            out.append(D("warning", "CGNAT-PORTS-LOW", f"{a.cgnat.ports_per_subscriber} ports per subscriber: a browser tab or a phone app can open dozens of flows; expect failures", "access"))
        if c["private_addresses"] < a.subscribers:
            out.append(D("error", "CGNAT-PRIVATE-SMALL", f"private_pool {a.cgnat.private_pool} has {c['private_addresses']} addresses for {a.subscribers} subscribers", "access"))
        if not ipaddress.ip_network(a.cgnat.private_pool).subnet_of(ipaddress.ip_network("100.64.0.0/10")):
            out.append(D("info", "CGNAT-NOT-SHARED-SPACE", f"{a.cgnat.private_pool} is outside 100.64.0.0/10 (RFC 6598): it can clash with subscribers' own LAN ranges", "access"))
    if a.qinq:
        q = a.qinq
        used = {v.id for v in net.t.vlans}
        for v in p.vlans:
            if v["s_vlan"] > 4094:
                out.append(D("error", "QINQ-SVLAN-RANGE", f"S-VLAN {v['s_vlan']} for {v['node']} is above 4094: lower s_vlan_start or use fewer access nodes", "access"))
            if "c_vlan_last" in v and v["c_vlan_last"] > 4094:
                out.append(D("error", "QINQ-CVLAN-EXHAUSTED", f"{v['node']} needs C-VLANs up to {v['c_vlan_last']} for {v['subscribers']} subscribers (max 4094): "
                                                               "split the node's subscribers across more S-VLANs", v["node"]))
            if v["s_vlan"] in used:
                out.append(D("warning", "QINQ-VLAN-CLASH", f"S-VLAN {v['s_vlan']} is also a VLAN defined under vlans", v["node"]))
        if q.c_vlan_mode == "service" and not q.services:
            out.append(D("warning", "QINQ-NO-SERVICES", "c_vlan_mode is service but no services are listed", "access"))
        out.append(D("info", "QINQ-MTU", "QinQ adds 4 bytes to every frame and PPPoE takes 8 of the payload: carry 1522-byte frames or more on the access network and use PPPoE MTU 1492", "access"))
    if a.ipv6:
        i = p.ipv6
        pool = ipaddress.ip_network(a.ipv6.pool)
        if a.ipv6.pd_length < pool.prefixlen:
            out.append(D("error", "IPV6-PD-BIGGER-THAN-POOL", f"pd_length /{a.ipv6.pd_length} is shorter than the pool {a.ipv6.pool}", "access"))
        elif i["capacity"] < i["subscribers"]:
            out.append(D("error", "IPV6-POOL-SMALL", f"{a.ipv6.pool} holds {i['capacity']} /{a.ipv6.pd_length} prefixes for {i['subscribers']} subscribers", "access"))
        elif i["used_pct"] > 80:
            out.append(D("warning", "IPV6-POOL-TIGHT", f"{i['used_pct']:g}% of the IPv6 pool is used by delegated prefixes: no room to grow", "access"))
        for b in i["blocks"]:
            if b["block"] is None and i["capacity"] >= i["subscribers"]:
                out.append(D("error", "IPV6-NODE-BLOCK", f"{b['node']}: {b['subscribers']} subscribers do not fit as an aligned block in {a.ipv6.pool}", b["node"]))
        if a.ipv6.pd_length == 64:
            out.append(D("warning", "IPV6-PD-64", "a /64 per subscriber cannot be subnetted: a home router with guest or IoT networks needs a /60 or /56", "access"))
        elif a.ipv6.pd_length % 4:
            out.append(D("info", "IPV6-PD-NIBBLE", f"/{a.ipv6.pd_length} is not on a hex-digit (4 bit) boundary: /48, /52, /56, /60 and /64 are easier to read, route and delegate in reverse DNS", "access"))
        if pool.version == 6 and not (pool.subnet_of(ipaddress.ip_network("2000::/3")) or pool.subnet_of(ipaddress.ip_network("fc00::/7"))):
            out.append(D("warning", "IPV6-POOL-NOT-GLOBAL", f"{a.ipv6.pool} is not global unicast (2000::/3) or ULA (fc00::/7)", "access"))
        elif pool.subnet_of(ipaddress.ip_network("fc00::/7")):
            out.append(D("info", "IPV6-POOL-ULA", "the pool is ULA: it is not routable on the Internet, subscribers will not reach it", "access"))
        if a.ipv6.wan != "none" and not a.ipv6.wan_pool:
            out.append(D("info", "IPV6-NO-WAN-POOL", "no wan_pool: the WAN link of each subscriber uses link-local addressing only", "access"))
        if a.ipv6.wan_pool and i.get("wan_links", 0) < i["subscribers"]:
            out.append(D("error", "IPV6-WAN-POOL-SMALL", f"wan_pool {a.ipv6.wan_pool} holds {i.get('wan_links', 0)} /64 links for {i['subscribers']} subscribers", "access"))
        if a.ipv6.enabled_share < 1 and not a.cgnat:
            out.append(D("info", "IPV6-NO-CGNAT", "some subscribers are IPv4-only and there is no cgnat plan: they need public IPv4 addresses", "access"))
    if a.radius:
        r = p.radius
        for s in a.radius.servers:
            if s not in net.nodes:
                out.append(D("error", "RADIUS-SERVER-MISSING", f"radius server {s!r} is not a node", "access"))
        if len(a.radius.servers) == 1:
            out.append(D("warning", "RADIUS-SINGLE", "a single RADIUS server: if it is down nobody can log in, and the BNG cannot start sessions", "access"))
        if r["capacity_rps"]:
            if r["login_storm_per_s"] > r["capacity_all_up"]:
                out.append(D("error", "RADIUS-STORM", f"after a BNG restart {r['sessions']} sessions return in {a.radius.reconnect_window_s} s = {r['login_storm_per_s']:g}/s, "
                                                      f"above the {r['capacity_all_up']:g}/s the servers can take", "access"))
            elif len(a.radius.servers) > 1 and r["login_storm_per_s"] > r["capacity_one_down"]:
                out.append(D("warning", "RADIUS-STORM", f"the login storm of {r['login_storm_per_s']:g}/s is more than the {r['capacity_one_down']:g}/s left when one RADIUS server is down", "access"))
        else:
            out.append(D("info", "RADIUS-NO-CAPACITY", f"capacity_rps is not set: the login storm after a restart is {r['login_storm_per_s']:g}/s, check it against the server", "access"))
        if not a.radius.coa:
            out.append(D("info", "RADIUS-NO-COA", "CoA is off: a speed change, a fair-use throttle or a kick takes effect only at the next login", "access"))
        if a.radius.interim_update_s < 60:
            out.append(D("info", "RADIUS-INTERIM-FAST", f"interim updates every {a.radius.interim_update_s} s = {r['accounting_per_s']:g} accounting packets per second: heavy for a large base", "access"))
    if a.option82 and not any(r["auth"] == "ipoe" for r in p.rows.values()):
        out.append(D("info", "DHCP82-NO-IPOE", "option 82 is set but no profile uses ipoe; PPPoE identifies subscribers by login, not by option 82", "access"))
    return out


# ---------------------------------------------------------------- LAG
def check_lags(net: Net) -> list[D]:
    out = []
    for n in net.nodes.values():
        for lag in (i for i in n.interfaces if i.type == "lag"):
            mem = net.members(n.name, lag.name)
            if not mem:
                out.append(D("warning", "L2-LAG-EMPTY", f"{n.name}:{lag.name} has no member ports", n.name))
                continue
            peers = {}
            for m in mem:
                for li in net.links:
                    for (node, ifn, pn, pi) in ((li.a_node, li.a_if, li.b_node, li.b_if), (li.b_node, li.b_if, li.a_node, li.a_if)):
                        if node == n.name and ifn == m.name:
                            peers[m.name] = (pn, net.eff(pn, pi))
            if not peers:
                continue
            for m in mem:
                if m.name not in peers:
                    out.append(D("warning", "L2-LAG-UNCABLED", f"{n.name}:{m.name} is in {lag.name} but has no cable", n.name))
            peer_nodes = {p for p, _ in peers.values()}
            if len(peer_nodes) > 1 and lag.lag_mode in ("lacp", "static"):
                out.append(D("error", "L2-LAG-MULTI-CHASSIS",
                             f"{n.name}:{lag.name} is {lag.lag_mode} but its members go to different switches {sorted(peer_nodes)}; "
                             "that needs MLAG/stack on the peers, otherwise use active-backup", n.name))
            for pn, pe in peers.values():
                if pe is not None and pe.type == "lag" and pe.lag_mode != lag.lag_mode:
                    out.append(D("error", "L2-LAG-MODE", f"{n.name}:{lag.name} is {lag.lag_mode} but {pn}:{pe.name} is {pe.lag_mode}", n.name))
                if pe is not None and pe.type == "lag" and pe.lag_mode == "lacp" == lag.lag_mode and pe.lacp_rate != lag.lacp_rate and n.name < pn:
                    out.append(D("warning", "L2-LAG-LACP-RATE", f"{n.name}:{lag.name} sends LACPDUs {lag.lacp_rate} but {pn}:{pe.name} sends them {pe.lacp_rate}: "
                                 "the bond works, but each end times the other out at a different speed. Set the same rate on both", n.name))
                if pe is not None and pe.type != "lag" and lag.lag_mode in ("lacp", "static"):
                    out.append(D("error", "L2-LAG-PEER", f"{n.name}:{lag.name} is {lag.lag_mode} but the peer port {pn}:{pe.name} is not a LAG", n.name))
            speeds = {m.speed for m in mem if m.speed}
            if len(speeds) > 1:
                out.append(D("error", "L2-LAG-SPEED", f"{n.name}:{lag.name} members have different speeds {sorted(speeds)}", n.name))
        for i in n.interfaces:
            if i.lag and (i.mode != "routed" or i.addresses or i.subinterfaces):
                out.append(D("warning", "L2-LAG-MEMBER-CONFIG", f"{n.name}:{i.name} is a LAG member; its own L2/L3 config is ignored", n.name))
    return out


# ---------------------------------------------------------------- VLAN table
def check_vlans(net: Net) -> list[D]:
    out = []
    nets = [(v, ipaddress.ip_network(v.subnet)) for v in net.t.vlans if v.subnet]
    for i, (va, na) in enumerate(nets):
        for vb, nb in nets[i + 1:]:
            if na.version == nb.version and na.overlaps(nb):
                out.append(D("error", "L3-SUBNET-OVERLAP", f"VLAN {va.id} ({va.subnet}) overlaps VLAN {vb.id} ({vb.subnet})", f"vlan {va.id}/{vb.id}"))
    ids = [v.id for v in net.t.vlans]
    for d in {x for x in ids if ids.count(x) > 1}:
        out.append(D("error", "REF-DUP-VLAN", f"VLAN id {d} defined twice", f"vlan {d}"))
    for v in net.t.vlans:
        if v.gateway and v.subnet and ipaddress.ip_address(v.gateway) not in ipaddress.ip_network(v.subnet):
            out.append(D("error", "L3-VLAN-GW", f"VLAN {v.id} gateway {v.gateway} is outside {v.subnet}", f"vlan {v.id}"))
    return out


# ---------------------------------------------------------------- L3
def check_l3(net: Net) -> list[D]:
    out = []
    st = net.state()
    # address inside its VLAN subnet; duplicates inside one L2 segment; VIP in interface subnet
    for seg, owned in st.owned.items():
        by_ip = defaultdict(list)
        for o in owned:
            by_ip[o.ip].append(o)
            v = net.vlans.get(o.vid) if isinstance(o.vid, int) else None
            if v and v.subnet and ipaddress.ip_address(o.ip) not in ipaddress.ip_network(v.subnet):
                out.append(D("error", "L3-OUT-OF-SUBNET", f"{o.ip} on {o.where} is outside VLAN {v.id} subnet {v.subnet}", o.node))
        for ip, os_ in by_ip.items():
            nodes = {o.node for o in os_}
            if len(nodes) > 1:
                groups = {net.ha_of.get(n) for n in nodes}
                vip_all = all(o.vip for o in os_)
                if not (vip_all and len(groups) == 1 and None not in groups):
                    out.append(D("error", "L3-DUP-IP", f"{ip} is configured on {sorted(nodes)} in the same L2 segment", ",".join(sorted(nodes))))
    for n in net.nodes.values():
        for i in n.interfaces:
            if i.vips:
                nets_ = [ipaddress.ip_interface(a).network for a in i.addresses]
                for v in i.vips:
                    if not any(ipaddress.ip_address(v) in x for x in nets_):
                        out.append(D("error", "L3-VIP-SUBNET", f"{n.name}:{i.name} VIP {v} is not in any address subnet of the interface", n.name))
            for s in i.subinterfaces:
                nets_ = [ipaddress.ip_interface(a).network for a in s.addresses]
                for v in s.vips:
                    if not any(ipaddress.ip_address(v) in x for x in nets_):
                        out.append(D("error", "L3-VIP-SUBNET", f"{n.name}:{i.name}.{s.vlan} VIP {v} is not in any address subnet", n.name))
        seen_svi = set()
        for s in n.svis:
            if s.vlan in seen_svi:
                out.append(D("error", "L3-SVI-DUP", f"{n.name}: svi for VLAN {s.vlan} is defined twice", n.name))
            seen_svi.add(s.vlan)
            if not any(not i.shutdown and ((i.mode == "access" and i.vlan == s.vlan)
                                           or (i.mode == "trunk" and (i.native == s.vlan or i.allowed == "all" or s.vlan in i.allowed)))
                       for i in n.interfaces):
                out.append(D("warning", "L3-SVI-NO-PORT", f"{n.name}: svi {s.vlan} has no port that carries VLAN {s.vlan} (access or trunk), "
                             "so nothing can reach its address", n.name))
            nets_ = [ipaddress.ip_interface(a).network for a in s.addresses]
            for v in s.vips:
                if not any(ipaddress.ip_address(v) in x for x in nets_):
                    out.append(D("error", "L3-VIP-SUBNET", f"{n.name} svi {s.vlan}: VIP {v} is not in any address subnet", n.name))
        # gateway (one per address family)
        for gw in [g for g in (n.gateway, n.gateway6) if g]:
            segs = st.attach.get(n.name, set())
            on_link = [o for s in segs for o in st.owned.get(s, ()) if o.ip == gw and o.node != n.name]
            if not segs:
                out.append(D("warning", "L3-GW-NOLINK", f"{n.name} has a gateway but no cabled L3 interface", n.name))
            elif not on_link:
                out.append(D("error", "L3-GW-UNOWNED", f"{n.name}: gateway {gw} is not configured on any node in the same L2 segment", n.name))
            elif not any(net.forwards(o.node) for o in on_link):
                out.append(D("error", "L3-GW-NOFORWARD", f"{n.name}: gateway {gw} is on a node that does not forward", n.name))
        if net.forwards(n.name) is False and n.role in ("server", "host", "client", "cpe") and not (n.gateway or n.gateway6):
            out.append(D("warning", "L3-NO-GATEWAY", f"{n.name} ({n.role}) has no default gateway: it can only talk inside its own segment", n.name))
        if net.forwards(n.name) is False and n.role in ("server", "host", "client", "cpe") and (n.gateway or n.gateway6):
            have = {ipaddress.ip_address(g).version for g in (n.gateway, n.gateway6) if g}
            addr = {ipaddress.ip_interface(a).version for i in n.interfaces for a in i.addresses}
            for ver in sorted(addr - have):
                out.append(D("info", "L3-GW-FAMILY", f"{n.name} has IPv{ver} addresses but no IPv{ver} default gateway ({'gateway6' if ver == 6 else 'gateway'}): "
                                                    f"it can only talk to IPv{ver} hosts in its own segment", n.name))
        if not n.interfaces and n.name not in {x for li in net.links for x in (li.a_node, li.b_node)}:
            out.append(D("info", "REF-ISOLATED", f"{n.name} has no interfaces or links", n.name))
    return out


# ---------------------------------------------------------------- HA
def check_ha(net: Net) -> list[D]:
    out = []
    for g in net.t.ha_groups:
        mem = [net.nodes[m] for m in g.members if m in net.nodes]
        if len(mem) < 2:
            out.append(D("warning", "HA-SINGLE", f"ha_group {g.name} has fewer than two members: no redundancy", g.name))
        if g.protocol in ("carp", "vrrp"):
            vip_sets = []
            for m in mem:
                s = set()
                for i in m.interfaces:
                    s |= {(0, v) for v in i.vips}
                    s |= {(sub.vlan, v) for sub in i.subinterfaces for v in sub.vips}
                s |= {(sv.vlan, v) for sv in m.svis for v in sv.vips}
                vip_sets.append((m.name, s))
            if mem and not any(s for _, s in vip_sets):
                out.append(D("warning", "HA-NO-VIP", f"ha_group {g.name} is {g.protocol.upper()} but no member declares a VIP", g.name))
            ref = vip_sets[0][1] if vip_sets else set()
            for name, s in vip_sets[1:]:
                if {v for _, v in s} != {v for _, v in ref}:
                    out.append(D("error", "HA-VIP-MISMATCH",
                                 f"{name} has different VIPs than {vip_sets[0][0]}: {sorted({v for _, v in s} ^ {v for _, v in ref})}", g.name))
        for m in mem:
            if m.ha_group not in (None, g.name):
                out.append(D("error", "HA-GROUP-CONFLICT", f"{m.name} says ha_group {m.ha_group!r} but is listed in {g.name}", m.name))
        roles = {m.role for m in mem}
        if len(roles) > 1:
            out.append(D("warning", "HA-ROLE-MIX", f"ha_group {g.name} mixes roles {sorted(roles)}", g.name))
    return out


# ---------------------------------------------------------------- loops / STP
def check_loops(net: Net) -> list[D]:
    out = []
    for lp in find_loops(net):
        vids = ",".join(str(v) for v in lp.vids)
        where = "links " + ",".join(lp.edges)
        if lp.unprotected:
            out.append(D("error", "STP-LOOP", f"L2 loop through {lp.nodes} on VLAN(s) {vids}; no spanning tree on {lp.unprotected} "
                                              "(broadcast storm). Enable STP or remove a link", where))
        else:
            out.append(D("info", "STP-LOOP-PROTECTED", f"redundant L2 path through {lp.nodes} on VLAN(s) {vids}, protected by STP", where))
    return out


def _vlan_range(vids) -> str:
    """[10, 11, 12, 20] -> "10-12,20" (non-numeric ids are listed as they are)."""
    nums = sorted(v for v in vids if isinstance(v, int))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ",".join(out + [str(v) for v in vids if not isinstance(v, int)])


def _check_stp_ports(net: Net, res) -> list[D]:
    """Per-port STP settings: unknown ports, guards on switch-facing ports, root guard on a root port, settings with STP off."""
    out = []
    peers = defaultdict(list)       # (node, logical port) -> peer nodes
    for li in net.links:
        if not li.resolved:
            continue
        for x, xi, y in ((li.a_node, li.a_if, li.b_node), (li.b_node, li.b_if, li.a_node)):
            e = net.eff(x, xi)
            if e is not None:
                peers[(x, e.name)].append(y)
    on_edge = set()
    for e in bridge_edges(net):
        on_edge |= {(e.a, e.a_port), (e.b, e.b_port)}
    for n in net.nodes.values():
        s = n.stp
        named = [(k, p) for k, lst in (("port_cost", list(s.port_cost)), ("root_guard", s.root_guard), ("bpdu_guard", s.bpdu_guard), ("edge_ports", s.edge_ports),
                                          ("port_priority", list(s.port_priority)), ("loop_guard", s.loop_guard), ("udld", s.udld)) for p in lst]
        if not named:
            continue
        if not (s.enabled and net.bridging(n.name)):
            out.append(D("warning", "STP-PORT-NO-STP", f"{n.name}: per-port STP settings (port_cost, port_priority, root_guard, loop_guard, bpdu_guard, udld, edge_ports) are set but STP is not enabled on this bridge, so they do nothing", n.name))
            continue
        for kind, port in named:
            i = net.iface(n.name, port)
            if i is None or i.mode not in ("access", "trunk") or i.lag:
                why = "is a member of a LAG: name the LAG instead" if i is not None and i.lag else "is not a bridged port of this node"
                out.append(D("error", "STP-PORT-UNKNOWN", f"{n.name}: stp.{kind} names {port}, which {why}", n.name))
                continue
            toward = [y for y in peers.get((n.name, port), []) if net.nodes[y].stp.enabled and net.bridging(y)]
            if kind == "bpdu_guard" and toward:
                out.append(D("error", "STP-GUARD-ON-BRIDGE", f"{n.name}:{port} has BPDU guard but faces STP bridge {', '.join(toward)}: its first BPDU shuts the port down", n.name))
            if kind == "edge_ports" and toward:
                out.append(D("warning", "STP-EDGE-ON-BRIDGE", f"{n.name}:{port} is an edge (portfast) port but faces STP bridge {', '.join(toward)}: it skips the STP checks and can form a loop. "
                             "Use it only toward hosts", n.name))
            if kind == "root_guard" and any(inst.root_ports and inst.root_ports.get(n.name) == port for inst in res.instances):
                out.append(D("error", "STP-ROOT-GUARD-ROOT-PORT", f"{n.name}:{port} has root guard but is this bridge's path to the root: root guard would block it and cut {n.name} off. "
                             "Put root guard on the ports that face away from the root", n.name))
            if kind == "loop_guard":
                if port in s.root_guard:
                    out.append(D("error", "STP-GUARD-CONFLICT", f"{n.name}:{port} has both root guard and loop guard: they exclude each other (root guard is for ports facing away from the root, "
                                 "loop guard for the port toward it)", n.name))
                useful = any((inst.root_ports and inst.root_ports.get(n.name) == port) or any(b[1] == n.name and b[2] == port for b in inst.blocked) for inst in res.instances)
                if not useful and (n.name, port) in on_edge:
                    out.append(D("info", "STP-LOOP-GUARD-DESIGNATED", f"{n.name}:{port} has loop guard but is neither this bridge's root port nor a blocked (alternate) port, so it does nothing today. "
                                 "Loop guard protects the ports a bridge would use to reach the root", n.name))
            if kind == "udld" and peers.get((n.name, port)) and not toward:
                out.append(D("info", "STP-UDLD-HOST-PORT", f"{n.name}:{port} runs UDLD but faces no STP bridge ({', '.join(sorted(set(peers[(n.name, port)])))}): UDLD only helps on links between switches", n.name))
            if kind in ("port_cost", "port_priority") and (n.name, port) not in on_edge:
                out.append(D("info", "STP-PORT-COST-UNUSED", f"{n.name}:{port} has a {kind} but is not on a link between two bridges, so it never changes the tree", n.name))
    return out


def _check_stp_instances(net: Net, res) -> list[D]:
    """MSTP/PVST instances: ignored in the wrong mode, unused VLANs, region mismatches and instances that all share one root."""
    out = []
    bridges = [n for n in net.nodes.values() if n.stp.enabled and net.bridging(n.name)]
    carried = {v for inst in res.instances for v in inst.vlans}
    for n in bridges:
        if n.stp.instances and n.stp.mode not in ("mstp", "pvst"):
            out.append(D("warning", "STP-INSTANCE-IGNORED", f"{n.name}: stp.instances is set but the mode is {n.stp.mode}: one tree is used for every VLAN. "
                         "Set mode: mstp or pvst", n.name))
        if n.stp.mode in ("mstp", "pvst"):
            for inst in n.stp.instances:
                gone = [v for v in inst.vlans if v not in carried]
                if gone and carried:
                    out.append(D("warning", "STP-INSTANCE-VLAN-UNUSED", f"{n.name}: instance lists VLAN(s) {_vlan_range(gone)} that no link between STP bridges carries: "
                                 "the instance has nothing to separate", n.name))
    seen = set()
    for li in net.links:
        if not li.resolved:
            continue
        a, b = net.nodes[li.a_node], net.nodes[li.b_node]
        if a in bridges and b in bridges and a.stp.mode == b.stp.mode == "mstp" and (a.name, b.name) not in seen:
            seen.add((a.name, b.name))
            ma = {frozenset(i.vlans) for i in a.stp.instances}
            mb = {frozenset(i.vlans) for i in b.stp.instances}
            if ma != mb:
                out.append(D("warning", "STP-MST-REGION-MISMATCH", f"{a.name} and {b.name} map VLANs to MST instances differently: they are in different MST regions, "
                             "so the link between them is a region boundary and the instances do not line up. Give every switch of the region the same VLAN-to-instance map", li.id))
    declared = max((len(n.stp.instances) for n in bridges if n.stp.mode in ("mstp", "pvst")), default=0)
    if declared >= 2 and (len(res.instances) == 1 or (len({tuple(i.roots) for i in res.instances}) == 1
                                                      and all(i.blocked == res.instances[0].blocked for i in res.instances))):
        out.append(D("info", "STP-NO-BALANCE", f"{declared} instances are configured but they all have the same root and the same blocked ports: nothing is shared "
                     "between the redundant links. Give each instance a different root with its own priority", ""))
    return out


def check_stp(net: Net) -> list[D]:
    out = []
    res = run_stp(net)
    multi = len(res.instances) > 1
    for inst in res.instances:
        for root in inst.roots:
            vl = _vlan_range(inst.vlans) if multi else ""
            out.append(D("info", "STP-ROOT", f"root bridge{' for VLANs ' + vl if vl else ''}: {root} (priority "
                         f"{bridge_priority(net, root, next((v for v in inst.vlans if isinstance(v, int)), None))})", root))
    prios = [(n.stp.priority, n.name) for n in net.nodes.values() if n.stp.enabled and net.bridging(n.name)]
    if len(prios) > 1 and len({p for p, _ in prios}) == 1 and not any(n.stp.instances and n.stp.mode in ("mstp", "pvst") for n in net.nodes.values() if n.stp.enabled):
        out.append(D("warning", "STP-DEFAULT-PRIO", "all STP bridges use the same priority; the root is picked by MAC address. Set a deliberate root and backup root", ""))
    bridges = [n for n in net.nodes.values() if n.stp.enabled and net.bridging(n.name)]
    for n in bridges:
        if n.stp.mode == "stp":
            out.append(D("info", "STP-CLASSIC", f"{n.name} runs classic 802.1D: a topology change takes {2 * n.stp.forward_delay} s to {n.stp.max_age + 2 * n.stp.forward_delay} s to recover. "
                                                "RSTP recovers in about a second", n.name))
    seen = set()
    for li in net.links:
        if not li.resolved:
            continue
        a, b = net.nodes[li.a_node], net.nodes[li.b_node]
        if a in bridges and b in bridges and a.stp.mode != b.stp.mode and (a.name, b.name) not in seen:
            seen.add((a.name, b.name))
            out.append(D("warning", "STP-MODE-MISMATCH", f"{a.name} runs {a.stp.mode} and {b.name} runs {b.stp.mode}: RSTP falls back to the slow classic timers on that link "
                                                         "and MST/PVST+ regions do not interoperate cleanly. Use one mode", li.id))
    out.extend(_check_stp_instances(net, res))
    out.extend(_check_stp_ports(net, res))
    for ids, node, port in res.blocked:
        out.append(D("info", "STP-BLOCKED", f"STP blocks {node}:{port} (link {','.join(ids)})", node))
    for v, msg in res.partitioned:
        out.append(D("error", "STP-VLAN-PARTITION", msg, f"vlan {v}"))
    return out


# Ports that should not face the internet. A VPN or tunnel is the normal way to reach them from outside.
RISKY_PORTS = {
    ("tcp", 21): "FTP, clear text", ("tcp", 22): "SSH", ("tcp", 23): "Telnet, clear text", ("tcp", 111): "RPC portmapper",
    ("udp", 111): "RPC portmapper", ("tcp", 135): "Windows RPC", ("tcp", 139): "NetBIOS/SMB", ("tcp", 445): "SMB file sharing",
    ("tcp", 2049): "NFS", ("udp", 2049): "NFS", ("tcp", 3389): "Remote Desktop", ("tcp", 5900): "VNC", ("tcp", 8006): "Proxmox web UI",
    ("tcp", 8007): "Proxmox Backup Server UI", ("tcp", 3306): "MySQL", ("tcp", 5432): "PostgreSQL", ("tcp", 6379): "Redis",
    ("tcp", 27017): "MongoDB", ("tcp", 9200): "Elasticsearch/OpenSearch", ("tcp", 1433): "SQL Server", ("tcp", 3260): "iSCSI",
    ("tcp", 8291): "MikroTik Winbox", ("tcp", 161): "SNMP", ("udp", 161): "SNMP", ("tcp", 8080): "alternate web admin",
}

def check_routes(net: Net) -> list[D]:
    out = []
    st = net.state()
    rt = Router(st)
    for n in net.nodes.values():
        seen_r = set()
        connected = {x.net for x in rt.rib.get(n.name, []) if x.src == "connected"}
        for r in n.routes:
            key = (ipaddress.ip_network(r.prefix, strict=False), r.via, r.distance, r.metric)
            what = "discard" if r.discard else f"via {r.via}"
            if key in seen_r:
                out.append(D("warning", "ROUTE-DUP", f"{n.name}: static route {r.prefix} {what} is listed more than once", n.name))
            seen_r.add(key)
            if key[0] in connected and r.distance > 0:
                out.append(D("warning", "ROUTE-SHADOWED", f"{n.name}: static route {r.prefix} {what} is for a directly connected network, "
                             "which always wins (distance 0), so the route is never used", n.name))
            if r.discard:
                if key[0].prefixlen == 0:
                    out.append(D("info", "ROUTE-DISCARD-DEFAULT", f"{n.name}: a discard route for {r.prefix} drops everything no more specific route matches", n.name))
                continue
            nh = rt.resolve_via(n.name, r.via)
            if nh[1] is None:
                out.append(D("error", "ROUTE-NEXTHOP", f"{n.name}: static route {r.prefix} via {r.via}: nobody on an attached segment owns {r.via}, "
                             "and no other route leads to it", n.name))
            elif nh[1] == n.name:
                out.append(D("error", "ROUTE-SELF", f"{n.name}: route {r.prefix} points at one of its own addresses", n.name))
        for x in n.nat:
            names = {i.name for i in n.interfaces} | {f"svi{s.vlan}" for s in n.svis}
            if x not in names:
                out.append(D("error", "NAT-IFACE", f"{n.name}: nat interface {x!r} does not exist", n.name))
        for k in n.nat_sources:
            if k not in n.nat:
                out.append(D("warning", "NAT-SOURCES-NO-NAT", f"{n.name}: nat_sources lists {k!r}, which is not in nat: nothing is masqueraded there, so the list does nothing", n.name))
        if n.nat_exempt and not n.nat:
            out.append(D("warning", "NAT-EXEMPT-NO-NAT", f"{n.name}: nat_exempt is set but nothing is masqueraded (nat is empty): the exemption does nothing", n.name))
        for e in n.nat_exempt:
            if e.src == "any" and e.dst == "any":
                out.append(D("warning", "NAT-EXEMPT-ALL", f"{n.name}: a nat_exempt entry matches all traffic, which turns the masquerade off", n.name))
        for r in list(n.acl) + list(n.zone_policy):
            vs = {ipaddress.ip_network(v, strict=False).version for v in (r.src, r.dst) if v != "any"}
            if len(vs) > 1:
                where = f"{r.from_}->{r.to}" if hasattr(r, "from_") else "acl"
                out.append(D("warning", "ACL-FAMILY-MIX", f"{n.name}: {where} rule has an IPv4 and an IPv6 address (src {r.src}, dst {r.dst}): "
                             "no packet can match, so the rule never fires and is left out of the generated config. Write one rule per family", n.name))
        seen66 = []
        for x in n.nat66:
            if not any(i.name == x.iface for i in n.interfaces):
                out.append(D("error", "NAT66-IFACE", f"{n.name}: nat66 interface {x.iface!r} does not exist", n.name))
            for k in ("inside", "outside"):
                p = ipaddress.ip_network(getattr(x, k), strict=False)
                if any(p.overlaps(q) for kk, q in seen66 if kk == k):
                    out.append(D("error", "NAT66-DUP", f"{n.name}: nat66 {k} prefix {p} overlaps another entry: a translation must map each prefix once", n.name))
                seen66.append((k, p))
            op = ipaddress.ip_network(x.outside, strict=False)
            if not any(m != n.name and any(r.net.version == 6 and r.net.prefixlen > 0 and op.subnet_of(r.net) for r in rows)
                       for m, rows in rt.rib.items()):
                out.append(D("warning", "NAT66-NO-ROUTE", f"{n.name}: no other router has a route for the outside prefix {op}: inbound traffic and replies cannot find their way "
                             f"back to {n.name}. The upstream must route {op} to it", n.name))
        seen_sn = set()
        for sn in n.nat_static:
            i = next((x for x in n.interfaces if x.name == sn.iface), None)
            if i is None:
                out.append(D("error", "NAT-STATIC-IFACE", f"{n.name}: static NAT {sn.outside} <-> {sn.inside}: interface {sn.iface!r} does not exist", n.name))
            elif not any(a.split("/")[0] == sn.outside for a in list(i.addresses) + [x for s in i.subinterfaces for x in s.addresses]):
                out.append(D("error", "NAT-STATIC-OUTSIDE", f"{n.name}: static NAT public address {sn.outside} is not an address of {sn.iface}: add it there (a second address is fine), "
                             "or nothing answers for it", n.name))
            if not any(sn.inside in ips for ips in rt.ips.values()):
                out.append(D("warning", "NAT-STATIC-INSIDE", f"{n.name}: static NAT inside address {sn.inside} is not owned by any node", n.name))
            for key in (("out", sn.outside), ("in", sn.inside)):
                if key in seen_sn:
                    out.append(D("error", "NAT-STATIC-DUP", f"{n.name}: static NAT {key[0]}side address {key[1]} is used twice: a 1:1 mapping is one to one", n.name))
            seen_sn |= {("out", sn.outside), ("in", sn.inside)}
        seen_pf = set()
        for pf in n.port_forwards:
            key = (pf.iface, pf.proto, pf.port)
            if key in seen_pf:
                out.append(D("error", "DNAT-DUP", f"{n.name}: {pf.proto}/{pf.port} is forwarded twice on {pf.iface}: only one rule can own a port, "
                             "so the second never applies", n.name))
            seen_pf.add(key)
            if not any(i.name == pf.iface for i in n.interfaces):
                out.append(D("error", "DNAT-IFACE", f"{n.name}: port forward {pf.proto}/{pf.port}: interface {pf.iface!r} does not exist", n.name))
            if not any(pf.to in ips for ips in rt.ips.values()):
                out.append(D("error", "DNAT-TARGET", f"{n.name}: port forward {pf.proto}/{pf.port} goes to {pf.to}, which no node owns", n.name))
            risky = RISKY_PORTS.get((pf.proto, pf.port))
            if risky:
                out.append(D("warning", "DNAT-RISKY-PORT", f"{n.name}: {pf.proto}/{pf.port} ({risky}) is published to the outside; "
                             f"reach it through a VPN (WireGuard or similar) instead of forwarding it", n.name))
        if n.ospf and n.ospf.enabled and not any(rt.rib.get(n.name, [])):
            out.append(D("warning", "OSPF-NOIF", f"{n.name}: OSPF enabled but the node has no live L3 interface", n.name))
        if n.bgp and n.bgp.enabled and n.name in rt.rib:
            out.extend(_check_bgp(net, rt, n))
        out.extend(_check_redistribute(n, net))
        out.extend(_check_acl(n))
        if net.forwards(n.name) and n.name in rt.rib and n.role in ("router", "firewall", "bng", "isp"):
            if not any(r.net.prefixlen == 0 for r in rt.rib[n.name]):
                out.append(D("info", "ROUTE-NO-DEFAULT", f"{n.name} has no default route (only its connected/static/OSPF prefixes are reachable)", n.name))
    out.extend(_check_ospf_areas(net, rt, st))
    return out


def _check_ospf_network_types(net: Net, rt: Router) -> list[D]:
    """DR/BDR election and network types on the subnets where OSPF routers meet."""
    out = []
    for s in rt.ospf_segments():
        rs, names = s["routers"], ", ".join(r["node"] for r in s["routers"])
        where = ",".join(r["node"] for r in rs)
        kinds = {r["network"] for r in rs}
        if len(kinds) > 1:
            out.append(D("warning", "OSPF-NETWORK-MISMATCH", f"{s['net']}: {', '.join(r['node'] + ' ' + r['network'] for r in rs)}: the ends disagree on the OSPF network type. "
                         "A point-to-point end sends no DR and a broadcast end waits for one, so adjacencies can stall or flap; set the same type on every router", where))
            continue
        if kinds == {"point-to-point"}:
            if len(rs) > 2:
                out.append(D("warning", "OSPF-P2P-MULTIACCESS", f"{s['net']} has {len(rs)} OSPF routers ({names}) but is configured point-to-point: that type supports one neighbour per interface, "
                             "so use broadcast on a shared subnet", where))
            continue
        dr, bdr = rt.ospf_election(rs)
        if dr is None:
            out.append(D("error", "OSPF-NO-DR", f"{s['net']}: every OSPF router on it ({names}) has priority 0, so nobody can become DR: they stay 2-way and exchange no routes. "
                         "Give at least one interface a priority above 0", where))
        elif len(rs) >= 3:
            out.append(D("info", "OSPF-DR", f"{s['net']}: DR {dr}" + (f", BDR {bdr}" if bdr else ", no BDR (only one router can be DR/BDR)")
                         + f" (priority, then router id, among {names}). The DR carries the flooding load: pick a stable router with a high priority", where))
        elif len(rs) == 2:
            out.append(D("info", "OSPF-P2P-HINT", f"{s['net']} joins exactly two OSPF routers ({names}) as broadcast: point-to-point skips the DR election and the 40 s wait timer, "
                         "so it comes up and converges faster (`ospf_network: point-to-point` on both ends)", where))
    return out


def _check_ospf_areas(net: Net, rt: Router, st) -> list[D]:
    out = []
    ospf = [n for n in net.nodes if net.nodes[n].ospf and net.nodes[n].ospf.enabled and n in rt.rib]
    areas = {n: {rt._ospf_area(n, str(r.net)) for r in rt.rib[n] if r.src == "connected"} for n in ospf}
    for seg, members in st.members.items():          # two OSPF routers on one subnet but in different areas never become neighbours
        for a in members:
            for b in members:
                if a < b and a in areas and b in areas:
                    na = {o.net for o in st.owned.get(seg, ()) if o.node == a and o.net}
                    for o in st.owned.get(seg, ()):
                        if o.node == b and o.net in na and rt._ospf_area(a, o.net) != rt._ospf_area(b, o.net):
                            out.append(D("warning", "OSPF-AREA-MISMATCH", f"{a} and {b} share {o.net} but it is area {rt._ospf_area(a, o.net)} on {a} and area "
                                         f"{rt._ospf_area(b, o.net)} on {b}: they will not form an OSPF adjacency", f"{a},{b}"))
    for n in sorted(ospf):                           # passive interfaces: valid names, and a passive port that has an OSPF neighbour blocks the adjacency
        nd = net.nodes[n]
        known = {i.name for i in nd.interfaces} | {f"{i.name}.{sb.vlan}" for i in nd.interfaces for sb in i.subinterfaces} | {f"svi{v.vlan}" for v in nd.svis}
        for name in nd.ospf.passive_interfaces:
            if name not in known:
                out.append(D("warning", "OSPF-PASSIVE-UNKNOWN", f"{n}: passive interface {name!r} does not exist", n))
                continue
            for seg, members in st.members.items():
                mine = {o.net for o in st.owned.get(seg, ()) if o.node == n and o.iface == name and o.net}
                for o in st.owned.get(seg, ()):
                    if o.node != n and o.node in areas and o.net in mine and not o.vip:
                        out.append(D("warning", "OSPF-PASSIVE-NEIGHBOR", f"{n}: {name} is passive but {o.node} runs OSPF on {o.net}: they will not form an adjacency "
                                     "(fine for a user LAN, a break on a link between routers)", f"{n},{o.node}"))
    pairs = set()
    for seg, members in st.members.items():
        ms = sorted(m for m in members if m in areas)
        for i_, a_ in enumerate(ms):
            for b_ in ms[i_ + 1:]:
                if {o.net for o in st.owned.get(seg, ()) if o.node == a_ and o.net} & {o.net for o in st.owned.get(seg, ()) if o.node == b_ and o.net and not o.vip}:
                    pairs.add((a_, b_))
    for a_, b_ in sorted(pairs):
        ta, tb = rt._ospf_timers(a_), rt._ospf_timers(b_)
        if ta != tb:
            out.append(D("warning", "OSPF-TIMER-MISMATCH", f"{a_} (hello {ta[0]}s, dead {ta[1]}s) and {b_} (hello {tb[0]}s, dead {tb[1]}s) share a network but use different OSPF timers: "
                         "they never become neighbours", f"{a_},{b_}"))
        elif net.nodes[a_].ospf.auth_key != net.nodes[b_].ospf.auth_key:
            have = lambda x: "an auth_key" if net.nodes[x].ospf.auth_key else "no auth_key"
            out.append(D("warning", "OSPF-AUTH-MISMATCH", f"{a_} has {have(a_)} and {b_} has {have(b_)}"
                         + (" (different keys)" if net.nodes[a_].ospf.auth_key and net.nodes[b_].ospf.auth_key else "")
                         + " on a shared network: OSPF authentication must match, so they never become neighbours", f"{a_},{b_}"))
        elif net.nodes[a_].ospf.bfd != net.nodes[b_].ospf.bfd:
            on, off = (a_, b_) if net.nodes[a_].ospf.bfd else (b_, a_)
            out.append(D("warning", "BFD-ONE-SIDED", f"{on} runs BFD for OSPF but {off} does not: no BFD session forms, so failures are still found by the dead interval", f"{a_},{b_}"))
    out.extend(_check_ospf_network_types(net, rt))
    used = set().union(*areas.values()) if areas else set()
    for area in sorted(used):
        flags = {n: rt._ospf_flavor(n, area) for n, s in areas.items() if area in s}
        if len(set(flags.values())) > 1:
            kinds = {n: f or "normal" for n, f in flags.items()}
            out.append(D("warning", "OSPF-STUB-MISMATCH", f"OSPF area {area} is configured differently: " + "; ".join(
                f"{k} on {', '.join(sorted(n for n, v in kinds.items() if v == k))}" for k in sorted(set(kinds.values())))
                + ": routers must agree (normal, stub or NSSA), so they will not become neighbours", ",".join(sorted(flags))))
    for n_, s_ in sorted(areas.items()):
        for a_ in net.nodes[n_].ospf.no_summary_areas:
            if not (a_ in s_ and "0" in s_):
                out.append(D("warning", "OSPF-NO-SUMMARY-NOT-ABR", f"{n_}: no_summary_areas lists area {a_} but {n_} is not an ABR for it (it needs interfaces in area {a_} and in area 0): nothing happens", n_))
    for area in sorted(used - {"0"}):
        abrs = [n for n, s in areas.items() if area in s and "0" in s]
        if abrs and all(rt._ospf_flavor(n, area) == "nssa" for n in areas if area in areas[n]) \
                and not any(nd.ospf.nssa_default_originate or area in nd.ospf.no_summary_areas for nd in (net.nodes[x] for x in abrs)):
            out.append(D("info", "OSPF-NSSA-NO-DEFAULT", f"OSPF area {area} is an NSSA and no ABR sets nssa_default_originate: routers inside know only the area's own routes "
                         "and the inter-area routes, nothing for the rest of the world", ",".join(sorted(abrs))))
        ns = [n for n in abrs if area in net.nodes[n].ospf.no_summary_areas]
        if ns and len(ns) < len(abrs):
            out.append(D("warning", "OSPF-NO-SUMMARY-MIXED", f"OSPF area {area}: {', '.join(sorted(ns))} send only a default route (no-summary) but "
                         f"{', '.join(sorted(set(abrs) - set(ns)))} still send inter-area routes, so the routers inside learn them anyway. Set it on every ABR of the area", ",".join(sorted(abrs))))
        if abrs and all(rt._ospf_flavor(n, area) == "nssa" for n in areas if area in areas[n]):
            tr = rt.nssa_translators(areas).get(area, set())
            nssa_abrs = [n for n in abrs if area in net.nodes[n].ospf.nssa_areas]
            if nssa_abrs and not tr:
                out.append(D("warning", "OSPF-NSSA-NO-TRANSLATOR", f"every ABR of NSSA {area} has nssa_translator: never: the area's external routes (type-7) are never turned into "
                             "type-5, so the rest of the network never sees them", ",".join(sorted(nssa_abrs))))
            elif len(nssa_abrs) > 1:
                out.append(D("info", "OSPF-NSSA-TRANSLATOR", f"NSSA {area} has {len(nssa_abrs)} ABRs; {', '.join(sorted(tr))} translate{'s' if len(tr) == 1 else ''} its external routes "
                             "(type-7 to type-5), so they leave the area through " + ("it" if len(tr) == 1 else "them") + " only. If it fails, another ABR is elected after the dead interval. "
                             "Set router_id or nssa_translator to choose", ",".join(sorted(nssa_abrs))))
        if not abrs:
            out.append(D("warning", "OSPF-AREA-NO-ABR", f"OSPF area {area} has no router that is also in area 0 (no ABR): its networks cannot be "
                         "reached from other areas, and other areas' networks cannot be reached from it", ",".join(sorted(n for n, s in areas.items() if area in s))))
    for n in sorted(areas):
        o = rt.net.nodes[n].ospf
        for sa in o.summary_address:
            pfx = ipaddress.ip_network(sa, strict=False)
            ext = set(rt._redistributed(n, o.redistribute, o.redistribute_deny, o.redistribute_deny_tags))
            if o.default_originate:
                ext |= {ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0")}
            inside = [p for p in ext if p.version == pfx.version and p.subnet_of(pfx)]
            if not o.redistribute and not o.default_originate:
                out.append(D("warning", "OSPF-SUMMARY-NO-REDISTRIBUTE", f"{n}: summary_address {sa} summarises external routes, but this router redistributes nothing into OSPF, so it does nothing", n))
            elif not inside:
                out.append(D("warning", "OSPF-SUMMARY-UNUSED", f"{n}: summary_address {sa} covers none of the external routes this router originates, so it is never advertised", n))
            elif len(inside) == 1 and inside[0] == pfx:
                out.append(D("info", "OSPF-SUMMARY-SAME", f"{n}: summary_address {sa} equals the one external route it covers, so it summarises nothing", n))
    for n, s in sorted(areas.items()):
        for rg in rt.net.nodes[n].ospf.ranges:
            if not (rg.area in s and "0" in s):
                out.append(D("warning", "OSPF-RANGE-NOT-ABR", f"{n} has an OSPF range for area {rg.area} ({rg.prefix}) but is not an ABR for it "
                             "(it needs interfaces in area 0 and in that area): the range does nothing", n))
    return out


def _net_covers(a: str, b: str) -> bool:
    """True when every address matched by b is also matched by a (a, b are 'any' or a prefix)."""
    if a == "any":
        return True
    if b == "any":
        return False
    na, nb = ipaddress.ip_network(a, strict=False), ipaddress.ip_network(b, strict=False)
    return na.version == nb.version and nb.subnet_of(na)


def _rule_text(i, r) -> str:
    what = f"{r.proto or 'any'}" + (f"/{r.port}" if r.port is not None else "")
    return f"#{i + 1} {r.action} {r.src} -> {r.dst} {what}" + (f" ({r.comment})" if r.comment else "")


def _check_acl(n) -> list[D]:
    """Lint the ACL: a rule that an earlier rule already covers never matches (first match wins), and a permit-everything rule defeats a default-deny."""
    out = []
    for j, r in enumerate(n.acl):
        for i in range(j):
            e = n.acl[i]
            covers = (_net_covers(e.src, r.src) and _net_covers(e.dst, r.dst)
                      and (e.proto is None or e.proto == r.proto)
                      and (e.port is None or (r.port is not None and e.port == r.port)))
            if covers:
                kind = "is redundant (same action)" if e.action == r.action else "never takes effect (the earlier rule has the opposite action)"
                out.append(D("warning", "ACL-SHADOWED", f"{n.name}: rule {_rule_text(j, r)} {kind}: rule {_rule_text(i, e)} already matches everything it would", n.name))
                break
        if r.port is not None and r.proto not in ("tcp", "udp"):
            out.append(D("warning", "ACL-PORT-PROTO", f"{n.name}: rule {_rule_text(j, r)} has a port but "
                         + ("no proto" if r.proto is None else f"proto {r.proto}")
                         + ": a port only makes sense with tcp or udp, so set proto", n.name))
        if r.action == "permit" and r.src == "any" and r.dst == "any" and r.proto is None and r.port is None and n.acl_default == "deny":
            out.append(D("warning", "ACL-PERMIT-ALL", f"{n.name}: rule {_rule_text(j, r)} permits all transit traffic, so the default deny never applies "
                         "and the rules after it do nothing", n.name))
    return out


def _check_redistribute(n, net) -> list[D]:
    out = []
    o = n.ospf if n.ospf and n.ospf.enabled else None
    b = n.bgp if n.bgp and n.bgp.enabled else None
    if o and "bgp" in o.redistribute and not b:
        out.append(D("error", "REDIST-NO-PROTOCOL", f"{n.name}: OSPF redistributes bgp but BGP is not enabled on this node", n.name))
    if b and "ospf" in b.redistribute and not o:
        out.append(D("error", "REDIST-NO-PROTOCOL", f"{n.name}: BGP redistributes ospf but OSPF is not enabled on this node", n.name))
    if o and b and "bgp" in o.redistribute and "ospf" in b.redistribute and not (o.redistribute_deny and b.redistribute_deny):
        out.append(D("warning", "REDIST-LOOP", f"{n.name} redistributes BGP into OSPF and OSPF into BGP and does not filter both directions: "
                     "routes can be fed back and forth. Redistribute one way, or set redistribute_deny on both sides "
                     "(deny what came from the other protocol)", n.name))
    have = {r.tag for r in n.routes if r.tag is not None}
    anywhere = {r.tag for x in net.nodes.values() for r in x.routes if r.tag is not None} | \
        {x.ospf.redistribute_tag for x in net.nodes.values() if x.ospf and x.ospf.redistribute_tag is not None}
    for who, c in (("OSPF", o), ("BGP", b)):
        if not c or not c.redistribute_deny_tags:
            continue
        if "static" not in c.redistribute and "ospf" not in c.redistribute:
            out.append(D("warning", "REDIST-TAG-UNUSED", f"{n.name}: {who} redistribute_deny_tags is set but {who} redistributes neither static nor OSPF routes, "
                         "so the tags filter nothing (tags ride on static routes and on OSPF external routes)", n.name))
            continue
        miss = [t for t in c.redistribute_deny_tags if t not in have and not ("ospf" in c.redistribute and t in anywhere)]
        if miss:
            out.append(D("warning", "REDIST-TAG-UNUSED", f"{n.name}: {who} redistribute_deny_tags {', '.join(map(str, miss))} match no static route on this node "
                         "(a typo in the tag, or the route was removed)", n.name))
    return out


def _check_bgp(net: Net, rt: Router, n) -> list[D]:
    out = []
    b = n.bgp
    have = {r.net for r in rt.rib[n.name] if r.src != "bgp"}
    for p in b.networks:
        if ipaddress.ip_network(p) not in have:
            out.append(D("warning", "BGP-NET-NOT-IN-RIB", f"{n.name}: bgp network {p} is not in the routing table (connected or static), so it is not originated", n.name))
    held = getattr(rt, "bgp_best", {}).get(n.name, {})
    for ag in b.aggregates:
        agn = ipaddress.ip_network(ag.prefix)
        if not any(p != agn and p.version == agn.version and p.subnet_of(agn) for p in held):
            out.append(D("warning", "BGP-AGGREGATE-INACTIVE", f"{n.name}: aggregate {ag.prefix} is not originated: no more-specific route is in its BGP table", n.name))
    sessions = rt.bgp_sessions.get(n.name, [])
    for (who_, peer_), got in sorted(getattr(rt, "bgp_maxprefix", {}).items()):
        if who_ == n.name:
            lim = next((x.max_prefix for x in b.neighbors if x.peer == peer_), None)
            out.append(D("error", "BGP-MAXPREFIX-HIT", f"{n.name}: neighbor {peer_} offers {got} prefixes, over max_prefix {lim}: the session is torn down and none of its routes are used", n.name))
    peers = [nb.peer for nb in b.neighbors]
    for p_ in sorted({x for x in peers if peers.count(x) > 1}):
        out.append(D("error", "BGP-DUP-PEER", f"{n.name}: neighbor {p_} is configured more than once", n.name))
    sent = {c for x in net.nodes.values() if x.bgp for nb in x.bgp.neighbors for c in nb.community}
    for c in b.community_local_pref:
        if c not in sent:
            out.append(D("warning", "BGP-COMMUNITY-UNUSED", f"{n.name}: community_local_pref {c} matches nothing: no neighbor in the topology attaches the community {c}", n.name))
    for c in b.community_prepend:
        if c not in sent:
            out.append(D("warning", "BGP-COMMUNITY-UNUSED", f"{n.name}: community_prepend {c} matches nothing: no neighbor in the topology attaches the community {c}", n.name))
    if "65535:666" in sent and not any(x.bgp and x.bgp.accept_blackhole for x in net.nodes.values()):
        out.append(D("warning", "BGP-BLACKHOLE-NOT-ACCEPTED", "a neighbor attaches the blackhole community 65535:666 but no router has accept_blackhole: nothing will drop that traffic", n.name))
    for nb in b.neighbors:
        if nb.remote_as == b.asn and (nb.remove_private_as or nb.allow_as_in or nb.as_override):
            what = "remove_private_as" if nb.remove_private_as else "allow_as_in" if nb.allow_as_in else "as_override"
            out.append(D("warning", "BGP-EBGP-ONLY-OPTION", f"{n.name}: {what} on iBGP neighbor {nb.peer} does nothing: the AS path is not changed or checked inside an AS", n.name))
    for nb in b.neighbors:
        if nb.local_as and nb.remote_as == b.asn:
            out.append(D("warning", "BGP-LOCAL-AS-IBGP", f"{n.name}: local_as {nb.local_as} on neighbor {nb.peer}, which is in our own AS{b.asn}: local_as only applies to eBGP and the session is not paired", n.name))
        elif nb.local_as == b.asn:
            out.append(D("warning", "BGP-LOCAL-AS-SAME", f"{n.name}: local_as {nb.local_as} on neighbor {nb.peer} is our own AS: it changes nothing", n.name))
        if (nb.local_as_replace or nb.local_as_no_prepend) and not nb.local_as:
            out.append(D("warning", "BGP-LOCAL-AS-OPTION", f"{n.name}: neighbor {nb.peer} sets local_as_replace or local_as_no_prepend without local_as: they do nothing", n.name))
    if b.cluster_id is not None and not any(x.route_reflector_client for x in b.neighbors):
        out.append(D("warning", "BGP-CLUSTER-NO-RR", f"{n.name}: cluster_id is set but no neighbor is a route_reflector_client, so this router is not a reflector", n.name))
    for nb in b.neighbors:
        if nb.route_reflector_client and nb.remote_as != b.asn:
            out.append(D("warning", "BGP-RR-EBGP", f"{n.name}: neighbor {nb.peer} is AS{nb.remote_as}, a different AS from AS{b.asn}: route_reflector_client "
                         "only applies to iBGP and is ignored here", n.name))
        _, who = rt.resolve(n.name, nb.peer)
        if who is None:
            who, _direct = rt.peer_node(n.name, nb)
        if nb.bfd and who is not None and who != n.name:
            pb_ = net.nodes[who].bgp
            if pb_ and pb_.enabled and not any(x.bfd for x in pb_.neighbors if x.remote_as == (nb.local_as or b.asn)):
                out.append(D("warning", "BFD-ONE-SIDED", f"{n.name}: BGP neighbor {nb.peer} has bfd on but {who} does not: no BFD session forms, so a failure waits for the hold time", n.name))
        if who is None or who == n.name:
            far = rt.ip_owner(nb.peer)
            if far and far != n.name:
                why = ("set update_source (the interface the session is sourced from, usually a loopback)" if not nb.update_source
                       else f"update_source {nb.update_source!r} is not an interface of {n.name} with an address" if rt.iface_ip(n.name, nb.update_source) is None
                       else f"{n.name} has no route to {nb.peer}: advertise the loopback in the IGP or add a static route")
                out.append(D("error", "BGP-LOOPBACK-DOWN", f"{n.name}: neighbor {nb.peer} is {far}, not on a shared segment: {why}", n.name))
            else:
                out.append(D("error", "BGP-PEER-DOWN", f"{n.name}: neighbor {nb.peer} (AS{nb.remote_as}): nobody alive owns that address", n.name))
            continue
        if rt.resolve(n.name, nb.peer)[1] is None and nb.remote_as != b.asn and not nb.multihop:
            out.append(D("error", "BGP-MULTIHOP", f"{n.name}: eBGP neighbor {nb.peer} is not on a shared segment: set multihop: true on both ends (and use update_source)", n.name))
        pb = net.nodes[who].bgp
        if not pb or not pb.enabled:
            out.append(D("error", "BGP-PEER-NO-BGP", f"{n.name}: neighbor {nb.peer} is {who}, which does not run BGP", n.name))
        elif pb.asn != nb.remote_as and not any(x.local_as == nb.remote_as for x in pb.neighbors):
            out.append(D("error", "BGP-ASN-MISMATCH", f"{n.name}: neighbor {nb.peer} is configured as AS{nb.remote_as} but {who} is AS{pb.asn}", n.name))
        elif (who, nb.peer) not in sessions:
            out.append(D("error", "BGP-ONE-SIDED", f"{n.name}: {who} has no matching neighbor back to AS{nb.local_as or b.asn}, so the session never comes up", n.name))
    if len(sessions) >= 2:
        loose = [nb.peer for nb in b.neighbors if nb.relationship is None and not nb.export_deny and nb.remote_as != b.asn]
        if loose:
            out.append(D("warning", "BGP-LEAK-RISK", f"{n.name} has {len(sessions)} BGP sessions and no relationship or export filter on {', '.join(loose)}: "
                         "it may re-advertise one neighbour's routes to another and become an unintended transit", n.name))
    out.extend(_check_ibgp_mesh(net, rt, n))
    return out


def _check_ibgp_mesh(net: Net, rt: Router, n) -> list[D]:
    """iBGP does not re-advertise what it learned from an iBGP peer, so every router of an AS that shares routes over iBGP
    needs a session to every other one, or a route reflector between them."""
    asn = n.bgp.asn
    up = {a: {b for b, _ in rt.bgp_sessions.get(a, []) if net.nodes[b].bgp.asn == asn}
          for a in rt.bgp_sessions if net.nodes[a].bgp.asn == asn}
    seen, stack = {n.name}, [n.name]
    while stack:                                   # the iBGP component n belongs to
        for m in up.get(stack.pop(), ()):
            if m not in seen:
                seen.add(m)
                stack.append(m)
    clients = {}                                   # reflector -> its clients
    for r in seen:
        clients[r] = {(rt.resolve(r, nb.peer)[1] or rt.peer_node(r, nb)[0]) for nb in net.nodes[r].bgp.neighbors if nb.route_reflector_client}

    def reflected(x, y):                           # a reflector peered with both, with at least one of them as its client, carries every route between them
        return any(r not in (x, y) and {x, y} <= up.get(r, set()) and (x in c or y in c) for r, c in clients.items())

    out = []
    for m in sorted(seen):
        if m > n.name and m not in up.get(n.name, ()) and not reflected(n.name, m):
            out.append(D("warning", "BGP-IBGP-NOT-FULL-MESH",
                         f"{n.name} and {m} are in the same iBGP group (AS{asn}) but have no session between them: routes one learns over iBGP "
                         "are not passed to the other. Peer them directly (full mesh) or make a router between them a route reflector", n.name))
    return out


def check_intents(net: Net) -> list[D]:
    from .pathmetrics import sla_problem
    from .reach import resolve_intents
    out = []
    st = net.state()
    seen = set()
    for it in net.t.intents:
        if it.name in seen:
            out.append(D("error", "INT-DUP-NAME", f"intent name {it.name!r} is used more than once: scenarios, diff and the report refer to intents by name", it.name))
        seen.add(it.name)
        if it.port is not None and it.proto not in ("tcp", "udp"):
            out.append(D("warning", "INT-PORT-PROTO", f"intent {it.name}: has a port but "
                         + ("no proto" if it.proto is None else f"proto {it.proto}") + ": set proto tcp or udp, otherwise the port is not what is tested", it.name))
    for it in resolve_intents(net):
        for ep in (it.from_, it.to):
            if ep not in net.nodes:
                out.append(D("error", "INT-NODE", f"intent {it.name}: unknown node {ep!r}", it.name))
                break
        else:
            v = st.probe(it.from_, it.to, it.proto, it.port)
            if v.ok != (it.expect == "reachable"):
                if it.expect == "reachable" and st.connected(it.from_, it.to):
                    out.append(D("error", "INT-NO-ROUTE",
                                 f"intent '{it.name}' ({it.from_} -> {it.to}): physically connected but not routable: {v.reason}", it.name))
                elif it.expect == "reachable":
                    out.append(D("error", "INT-BASELINE", f"intent '{it.name}' ({it.from_} -> {it.to}) is not connected: {v.reason}", it.name))
                else:
                    out.append(D("error", "INT-BASELINE", f"intent '{it.name}' ({it.from_} -> {it.to}) should be blocked but is reachable via {' > '.join(v.path)}", it.name))
            else:
                why = sla_problem(net, st, it, v)
                if why:
                    out.append(D("error", "INT-SLA", f"intent '{it.name}' ({it.from_} -> {it.to}) is reachable but misses its target: {why}", it.name))
    return out
