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
    ipv6: dict = field(default_factory=dict)
    radius: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    config: list = field(default_factory=list)     # RouterOS starting point

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("rows", "bandwidth", "sessions", "cgnat", "vlans", "option82", "ipv6", "radius", "notes", "config")}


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


def ipv6_numbers(a, nodes: dict) -> dict:
    """Prefix delegation maths: how many /pd_length prefixes the pool holds, and an aligned block per access node."""
    v = a.ipv6
    pool = ipaddress.ip_network(v.pool)
    subs = math.ceil(a.subscribers * v.enabled_share)
    cap = 2 ** (v.pd_length - pool.prefixlen) if v.pd_length >= pool.prefixlen else 0
    out = {"pool": str(pool), "pd_length": v.pd_length, "subscribers": subs, "capacity": cap, "used_pct": round(100 * subs / cap, 2) if cap else None,
           "networks_per_subscriber": 2 ** (64 - v.pd_length), "blocks": []}
    cursor = int(pool.network_address)
    end = int(pool.broadcast_address)
    scale = {name: math.ceil(n * v.enabled_share) for name, n in nodes.items()}
    for name, n in sorted(scale.items(), key=lambda kv: -kv[1]):          # biggest first keeps the alignment tight
        bits = math.ceil(math.log2(n)) if n > 1 else 0
        plen = v.pd_length - bits
        size = 2 ** (128 - plen)
        start = -(-cursor // size) * size                                    # align up to the block size
        if plen < pool.prefixlen or start + size - 1 > end:
            out["blocks"].append({"node": name, "subscribers": n, "block": None})
            continue
        out["blocks"].append({"node": name, "subscribers": n, "block": str(ipaddress.ip_network((start, plen)))})
        cursor = start + size
    if v.wan_pool:
        wp = ipaddress.ip_network(v.wan_pool)
        out["wan_links"] = 2 ** (64 - wp.prefixlen) if wp.prefixlen <= 64 else 0
    return out


def radius_numbers(a, sessions: int) -> dict:
    r = a.radius
    storm = sessions / r.reconnect_window_s
    d = {"servers": list(r.servers), "sessions": sessions, "coa": r.coa, "accounting_per_s": round(sessions / r.interim_update_s, 1),
         "login_storm_per_s": round(storm, 1), "capacity_rps": r.capacity_rps}
    if r.capacity_rps:
        d["capacity_all_up"] = r.capacity_rps * len(r.servers)
        d["capacity_one_down"] = r.capacity_rps * (len(r.servers) - 1)
    return d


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
    if a.ipv6:
        out.ipv6 = ipv6_numbers(a, nodes if a.access_nodes else {a.bng: a.subscribers})
    if a.radius:
        out.radius = radius_numbers(a, sess)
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
    if a.ipv6:
        v = a.ipv6
        out.config += [f"/ipv6 pool add name=pd-pool prefix={v.pool} prefix-length={v.pd_length}",
                       "/ipv6 dhcp-server add name=pd-server address-pool=pd-pool interface=<access-facing interface> disabled=no"]
        if v.wan == "slaac":
            out.config.append("/ipv6 nd add interface=<access-facing interface> advertise-dns=yes ra-lifetime=30m    # the WAN /64 is advertised by router advertisements")
    if a.radius:
        out.config.append("/radius add service=ppp address=<radius server address> secret=<secret>" )
        if a.radius.coa:
            out.config.append("/radius incoming set accept=yes    # RADIUS CoA / Disconnect-Message")
        out.config.append(f"/ppp aaa set use-radius=yes accounting=yes interim-update={a.radius.interim_update_s}s")
    out.config.append("# starting point only: IPv4 pools, secrets and server addresses are placeholders, and it has never run on a real BNG")
    return out


def _errors_at(net: Net, subscribers: int) -> list:
    """Error codes of the access plan when the base is `subscribers` (the rest of the plan unchanged)."""
    from .checks import validate
    t = net.t.model_copy(deep=True)
    t.access.subscribers = subscribers
    if t.access.access_nodes:                       # stated node counts do not grow with the base: scale them too
        scale = subscribers / net.t.access.subscribers
        for n in t.access.access_nodes:
            if n.subscribers is not None:
                n.subscribers = max(0, int(n.subscribers * scale))
    return sorted({d.code for d in validate(t) if d.level == "error" and d.code.startswith(("ACCESS-", "CGNAT-", "QINQ-", "IPV6-", "RADIUS-"))})


def limits(net: Net, ceiling: int = 5_000_000) -> dict:
    """The largest subscriber base the plan survives without an access error, and what fails first.
    Binary search: every error here only gets worse as the base grows."""
    a = net.t.access
    if _errors_at(net, a.subscribers):
        return {"max_subscribers": None, "current": a.subscribers, "first_limit": _errors_at(net, a.subscribers),
                "note": "the plan already has errors at its own size"}
    lo, hi = a.subscribers, ceiling
    if not _errors_at(net, hi):
        return {"max_subscribers": None, "current": a.subscribers, "first_limit": [], "note": f"no access limit is reached up to {ceiling} subscribers"}
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _errors_at(net, mid):
            hi = mid
        else:
            lo = mid
    return {"max_subscribers": lo, "current": a.subscribers, "headroom_pct": round(100 * (lo - a.subscribers) / a.subscribers, 1),
            "first_limit": _errors_at(net, hi), "note": ""}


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
    if p.ipv6:
        i = p.ipv6
        L.append(f"  ipv6: {i['subscribers']} subscribers x /{i['pd_length']} ({i['networks_per_subscriber']} networks each) from {i['pool']}: "
                 f"{i['used_pct']}% of {i['capacity']} prefixes; " + ", ".join(f"{b['node']} {b['block'] or 'does not fit'}" for b in i["blocks"]))
    if p.radius:
        r = p.radius
        L.append(f"  radius: {len(r['servers'])} server(s); {r['accounting_per_s']}/s accounting, login storm {r['login_storm_per_s']}/s"
                 + (f" against {r['capacity_all_up']:g}/s ({r['capacity_one_down']:g}/s with one down)" if r["capacity_rps"] else "")
                 + f"; CoA {'on' if r['coa'] else 'off'}")
    for o in p.option82:
        L.append(f"  option 82: {o['node']}: circuit-id {o['circuit_id']!r}, remote-id {o['remote_id']!r}")
    return "\n".join(L)
