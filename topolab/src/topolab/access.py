"""ISP access planning: what a subscriber base asks of the BNG, the uplink, the CGNAT and the VLAN space.

All figures come from the plan in `access:`; nothing is measured. The method is the usual back-of-envelope one:
  - committed bandwidth = sum of plan speeds; busy-hour demand = committed x busy_hour_use x online
  - oversubscription = committed / uplink
  - CGNAT: a public address has 65535 - port_range_start + 1 usable ports; each subscriber gets a fixed block (deterministic NAT)
  - QinQ: one outer VLAN per access node, one inner VLAN per subscriber (or per service)
"""
from __future__ import annotations

import ipaddress
import math
from dataclasses import dataclass, field

from .net import Net


@dataclass
class Plan:
    rows: dict = field(default_factory=dict)       # profile name -> {"subscribers", "down_mbps", "up_mbps"}
    bandwidth: dict = field(default_factory=dict)
    sessions: dict = field(default_factory=dict)
    cgnat: dict = field(default_factory=dict)
    vlans: list = field(default_factory=list)      # one row per access node
    option82: list = field(default_factory=list)   # a few example circuit ids
    notes: list = field(default_factory=list)
    config: list = field(default_factory=list)     # RouterOS starting point

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("rows", "bandwidth", "sessions", "cgnat", "vlans", "option82", "notes", "config")}


def split_profiles(a) -> dict:
    """Subscribers per profile: shares of the total, the rounding remainder goes to the largest share."""
    total = sum(p.share for p in a.profiles) or 1
    counts = {p.name: int(a.subscribers * p.share / total) for p in a.profiles}
    big = max(a.profiles, key=lambda p: p.share).name
    counts[big] += a.subscribers - sum(counts.values())
    return counts


def split_nodes(a) -> dict:
    """Subscribers per access node: the stated counts, the rest split evenly over the nodes that did not state one."""
    out = {n.node: n.subscribers for n in a.access_nodes if n.subscribers is not None}
    free = [n.node for n in a.access_nodes if n.subscribers is None]
    rest = max(0, a.subscribers - sum(out.values()))
    for i, name in enumerate(free):
        out[name] = rest // len(free) + (1 if i < rest % len(free) else 0)
    return out


def uplink_mbps(net: Net, a):
    if a.uplink_mbps:
        return a.uplink_mbps
    caps = [li.link.bandwidth_mbps for li in net.links if li.resolved and a.bng in (li.a_node, li.b_node)
            and (li.link.role or "") in ("isp", "uplink") and li.link.bandwidth_mbps]
    return sum(caps) or None


def pool_size(p: str) -> int:
    return ipaddress.ip_network(p).num_addresses


def cgnat_numbers(a) -> dict:
    c = a.cgnat
    ports = 65535 - c.port_range_start + 1
    per_ip = max(0, ports // c.ports_per_subscriber)
    pub = sum(pool_size(p) for p in c.public_pools)
    need = math.ceil(a.subscribers / per_ip) if per_ip else None
    return {"usable_ports_per_ip": ports, "subscribers_per_ip": per_ip, "public_addresses": pub, "addresses_needed": need,
            "subscribers_capacity": pub * per_ip, "private_addresses": pool_size(c.private_pool),
            "headroom_pct": round(100 * (pub * per_ip - a.subscribers) / max(1, pub * per_ip), 1) if per_ip else None}


def plan(net: Net) -> Plan:
    a = net.t.access
    out = Plan()
    if a is None:
        return out
    counts = split_profiles(a)
    for p in a.profiles:
        out.rows[p.name] = {"subscribers": counts[p.name], "down_mbps": p.down_mbps, "up_mbps": p.up_mbps, "auth": p.auth}
    down = sum(counts[p.name] * p.down_mbps for p in a.profiles)
    up = sum(counts[p.name] * p.up_mbps for p in a.profiles)
    up_cap = uplink_mbps(net, a)
    bh_down, bh_up = down * a.busy_hour_use * a.online, up * a.busy_hour_use * a.online
    out.bandwidth = {"committed_down_mbps": round(down, 1), "committed_up_mbps": round(up, 1),
                     "busy_hour_down_mbps": round(bh_down, 1), "busy_hour_up_mbps": round(bh_up, 1), "uplink_mbps": up_cap,
                     "oversubscription": round(down / up_cap, 1) if up_cap else None,
                     "busy_hour_utilisation_pct": round(100 * bh_down / up_cap, 1) if up_cap else None}
    pppoe = sum(counts[p.name] for p in a.profiles if p.auth == "pppoe")
    ipoe = a.subscribers - pppoe
    sess = math.ceil(a.subscribers * a.online)
    out.sessions = {"pppoe": math.ceil(pppoe * a.online), "ipoe": math.ceil(ipoe * a.online), "total": sess, "limit": a.max_sessions,
                    "used_pct": round(100 * sess / a.max_sessions, 1) if a.max_sessions else None}
    if a.cgnat:
        out.cgnat = cgnat_numbers(a)
    nodes = split_nodes(a)
    if a.qinq:
        q = a.qinq
        for i, (name, n) in enumerate(nodes.items()):
            s = q.s_vlan_start + i
            if q.c_vlan_mode == "subscriber":
                out.vlans.append({"node": name, "subscribers": n, "s_vlan": s, "c_vlan_first": q.c_vlan_start, "c_vlan_last": q.c_vlan_start + max(0, n - 1)})
            else:
                out.vlans.append({"node": name, "subscribers": n, "s_vlan": s, "services": dict(q.services)})
    if a.option82:
        for i, (name, n) in enumerate(list(nodes.items())[:3] or [(a.bng, 0)]):
            row = next((v for v in out.vlans if v["node"] == name), {})
            fields = {"node": name, "port": f"pon0/{i + 1}", "svlan": row.get("s_vlan", 0), "cvlan": row.get("c_vlan_first", 0), "n": i + 1}
            out.option82.append({"node": name, "circuit_id": a.option82.circuit_id.format(**fields), "remote_id": a.option82.remote_id.format(**fields)})
    out.notes = [
        "Committed bandwidth and busy-hour demand come from the plan speeds and busy_hour_use; they are planning figures, not measurements.",
        "CGNAT: deterministic port blocks make logging easy (subscriber -> address and port range), but a subscriber that needs more concurrent flows than its block holds will see failures.",
    ]
    if a.qinq:
        out.notes.append("QinQ adds a 4-byte outer tag; PPPoE takes 8 bytes of the payload. Carry 1522-byte frames (or more) across the access network and set the PPPoE MTU to 1492.")
    for p in a.profiles:
        if p.auth == "pppoe":
            out.config.append(f"/ppp profile add name={p.name} rate-limit={p.up_mbps:g}M/{p.down_mbps:g}M    # rx/tx as the BNG sees it: subscriber upload / download")
    if any(p.auth == "pppoe" for p in a.profiles):
        out.config.append(f"/interface pppoe-server server add service-name=isp interface=<access-facing interface> default-profile={a.profiles[0].name} "
                          + (f"max-sessions={a.max_sessions} " if a.max_sessions else "") + "disabled=no")
    if a.qinq:
        for v in out.vlans:
            out.config.append(f"/interface vlan add name=s{v['s_vlan']} vlan-id={v['s_vlan']} interface=<port towards {v['node']}> use-service-tag=yes")
            if "c_vlan_first" in v:
                out.config.append(f"/interface vlan add name=s{v['s_vlan']}-c{v['c_vlan_first']} vlan-id={v['c_vlan_first']} interface=s{v['s_vlan']}    # repeat per subscriber to c{v['c_vlan_last']}")
    out.config.append("# starting point only: pools, secrets and RADIUS are not generated, and it has never run on a real BNG")
    return out


def render(p: Plan, net: Net) -> str:
    a = net.t.access
    L = [f"access plan: {a.subscribers} subscribers on {a.bng}"]
    L.append("  profiles: " + ", ".join(f"{k} x{v['subscribers']} ({v['down_mbps']:g}/{v['up_mbps']:g} Mbit/s, {v['auth']})" for k, v in p.rows.items()))
    b = p.bandwidth
    L.append(f"  bandwidth: committed {b['committed_down_mbps']:g} down / {b['committed_up_mbps']:g} up Mbit/s; busy hour {b['busy_hour_down_mbps']:g} down"
             + (f"; uplink {b['uplink_mbps']:g} Mbit/s: {b['oversubscription']:g}:1 oversubscribed, busy hour {b['busy_hour_utilisation_pct']:g}% full" if b["uplink_mbps"] else "; uplink unknown (set uplink_mbps)"))
    s = p.sessions
    L.append(f"  sessions: {s['total']} ({s['pppoe']} PPPoE, {s['ipoe']} IPoE)" + (f" of {s['limit']} ({s['used_pct']}%)" if s["limit"] else ""))
    if p.cgnat:
        c = p.cgnat
        L.append(f"  cgnat: {c['subscribers_per_ip']} subscribers per public address ({c['usable_ports_per_ip']} ports / {a.cgnat.ports_per_subscriber}); need {c['addresses_needed']}, "
                 f"have {c['public_addresses']} ({c['headroom_pct']}% headroom); private pool {c['private_addresses']} addresses")
    for v in p.vlans:
        L.append(f"  qinq: {v['node']}: S-VLAN {v['s_vlan']}, " + (f"C-VLAN {v['c_vlan_first']}-{v['c_vlan_last']}" if "c_vlan_first" in v else "services " + ", ".join(f"{k}={x}" for k, x in v["services"].items())))
    for o in p.option82:
        L.append(f"  option 82: {o['node']}: circuit-id {o['circuit_id']!r}, remote-id {o['remote_id']!r}")
    return "\n".join(L)
