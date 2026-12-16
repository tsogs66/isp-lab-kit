"""Failover time estimates: for each intent that a failure breaks or re-routes, how long traffic is lost, from the timers in the topology.

Estimated outage = detection time + re-route delay.
  detection: how the first router before the break learns about it
    - carrier loss on a direct cable (50 ms; assumes physical ports: set carrier=False for virtual bridges, where nothing drops the link),
    - BFD (the slower end's interval x multiplier) when both ends run it,
    - the protocol's own timer: OSPF dead interval, the lower of the two BGP hold times,
    - VRRP/CARP: three advertisement intervals when the next hop is a shared address whose owner failed.
  re-route: a fixed allowance for the protocol to recompute (OSPF SPF 300 ms, BGP 1 s).
  L2: when the cut hop is between two bridges, spanning tree has to re-converge. RSTP/MSTP/PVST+: about a second after the carrier drops (proposal/agreement),
      or three hello times plus that second when nothing drops the carrier. Classic STP: two forward delays (30 s), plus max age (20 s) without carrier.
  LAG: losing one member of a LAG is not an outage; `lag_impacts` reports the capacity left and how long a dead member takes to notice (LACP: 3 x the rate, 1 s fast or 30 s slow).
These are textbook figures from configured values. They are not measurements, and they ignore queueing, MAC relearning and FIB programming."""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Optional

from .net import Net
from .reach import resolve_intents
from .routing import Router
from .stp import run_stp

CARRIER_MS = 50
OSPF_SPF_MS = 300
BGP_REROUTE_MS = 1000
STP_RAPID_MS = 1000        # RSTP proposal/agreement over a point-to-point link: typically well under a second to a couple of seconds
MONITOR_MS = 3000          # gateway monitoring (dpinger / check-gateway) has no timer in the model: a typical three-second probe window


@dataclass
class Outage:
    name: str
    src: str
    dst: str
    affected: bool = False
    recovered: bool = True
    outage_ms: int = 0
    mechanism: str = ""
    before: list = None
    after: list = None

    def as_dict(self) -> dict:
        return {"intent": self.name, "from": self.src, "to": self.dst, "affected": self.affected, "recovered": self.recovered,
                "outage_ms": self.outage_ms if self.affected and self.recovered else None, "mechanism": self.mechanism,
                "path_before": self.before, "path_after": self.after}


def _bfd_ms(net: Net, x: str, y: str) -> int:
    bx, by = net.nodes[x].bfd, net.nodes[y].bfd
    return max(bx.interval_ms, by.interval_ms) * bx.multiplier


def _stp_detection(net: Net, x: str, y: str, st_f, carrier: bool) -> tuple[Optional[int], int, str]:
    """A cut between two bridges: spanning tree recovers it, if it is on."""
    direct = [li for li in net.links if li.resolved and {li.a_node, li.b_node} == {x, y}]
    cfg = net.nodes[x].stp if net.nodes[x].stp.enabled else net.nodes[y].stp
    if not (net.nodes[x].stp.enabled or net.nodes[y].stp.enabled):
        return None, 0, f"{x}-{y}: spanning tree is off, so the standby L2 path is not used"
    classic = cfg.mode == "stp"
    sees_carrier = carrier and bool(direct) and (y in st_f.failed_nodes or all(li.id in st_f.failed_links for li in direct))
    if classic:
        ms = 2 * cfg.forward_delay * 1000 + (0 if sees_carrier else cfg.max_age * 1000)
        return ms, 0, f"classic STP re-converges ({'2 x forward delay' if sees_carrier else 'max age + 2 x forward delay'} = {ms / 1000:g} s) after {x}-{y} is lost"
    if sees_carrier:
        return CARRIER_MS, STP_RAPID_MS, f"{cfg.mode.upper()} re-converges after the carrier drops on {x}-{y} (about {STP_RAPID_MS} ms)"
    ms = 3 * cfg.hello_time * 1000
    return ms, STP_RAPID_MS, f"{cfg.mode.upper()} notices {x}-{y} after three missed hellos ({3 * cfg.hello_time} s), then re-converges"


def _hop_detection(net: Net, rt0: Router, x: str, y: str, dst_ip: str, st_f, carrier: bool, depth: int = 3) -> tuple[Optional[int], int, str]:
    """(detection ms or None when nothing detects it, re-route ms, mechanism) for x losing its way to y on the way to dst_ip."""
    failed_nodes, failed_links = st_f.failed_nodes, st_f.failed_links
    if net.bridging(x) and net.bridging(y):
        return _stp_detection(net, x, y, st_f, carrier)
    direct = [li for li in net.links if li.resolved and {li.a_node, li.b_node} == {x, y}]
    found = rt0.lookup(x, dst_ip)[0]
    if found is None:
        return None, 0, "no route"
    r = found[0]
    if carrier and direct and (y in failed_nodes or all(li.id in failed_links for li in direct)):
        return CARRIER_MS, {"ospf": OSPF_SPF_MS, "bgp": BGP_REROUTE_MS}.get(r.src, 0), f"carrier loss on the cable {x}-{y} ({r.src} route)"
    for g in net.t.ha_groups:                                        # a shared address whose owner has failed
        if y in g.members and y in failed_nodes and r.via and any(r.via == v for n in g.members for i in net.nodes[n].interfaces
                                                                    for v in i.vips + [v for s in i.subinterfaces for v in s.vips]):
            return 3 * g.advert_interval_ms, 0, f"{g.protocol.upper()} failover of {g.name} (3 x {g.advert_interval_ms} ms advertisements)"
    if r.src == "ospf":
        cx, cy = net.nodes[x].ospf, net.nodes[y].ospf
        if cx.bfd and cy and cy.bfd:
            return _bfd_ms(net, x, y), OSPF_SPF_MS, f"OSPF BFD between {x} and {y}"
        return cx.dead_interval * 1000, OSPF_SPF_MS, f"OSPF dead interval ({cx.dead_interval} s) between {x} and {y}"
    if r.src == "bgp":
        bx = net.nodes[x].bgp
        nb = next((n for n in bx.neighbors if n.peer == r.via), None) if bx else None
        if nb is None:                                               # the next hop is a loopback: the IGP underneath notices first
            if depth and r.via:
                return _hop_detection(net, rt0, x, y, r.via, st_f, carrier, depth - 1)
            return None, 0, "BGP next hop not resolved"
        by = net.nodes[y].bgp
        nby = next((n for n in by.neighbors if n.remote_as == bx.asn), None) if by else None
        if nb.bfd and nby is not None and nby.bfd:
            return _bfd_ms(net, x, y), BGP_REROUTE_MS, f"BGP BFD between {x} and {y}"
        hold = min(bx.holdtime, by.holdtime if by else bx.holdtime)
        return hold * 1000, BGP_REROUTE_MS, f"BGP hold time ({hold} s) between {x} and {y}"
    if r.src == "static":
        sr = next((s for s in net.nodes[x].routes if s.monitor and ipaddress.ip_address(s.via or "0.0.0.0") == ipaddress.ip_address(r.via or "0.0.0.0")), None) \
            if r.via else None
        if sr is not None:
            return MONITOR_MS, 0, f"gateway monitor on the static route via {r.via} (about {MONITOR_MS // 1000} s assumed)"
        return None, 0, f"static route via {r.via} on {x}: nothing detects the failure"
    return None, 0, "directly connected"


def _bridges_of(net: Net, x: str) -> set:
    if net.bridging(x):
        return {x}
    return {o for li in net.links if li.resolved for a, o in ((li.a_node, li.b_node), (li.b_node, li.a_node)) if a == x and net.bridging(o)}


def _tree_path(edges, src: set, dst: set):
    """Link ids on a path between two bridge sets over forwarding edges, or None."""
    adj: dict = {}
    for e in edges:
        adj.setdefault(e.a, []).append((e.b, e.link_ids))
        adj.setdefault(e.b, []).append((e.a, e.link_ids))
    seen = {n: () for n in src}
    todo = list(src)
    while todo:
        n = todo.pop(0)
        if n in dst:
            return [i for ids in seen[n] for i in ids]
        for m, ids in adj.get(n, []):
            if m not in seen:
                seen[m] = seen[n] + (ids,)
                todo.append(m)
    return None


def _stp_hop(net: Net, st0, stf, x: str, y: str, carrier: bool):
    """For the hop x-y across bridges: (outage ms, mechanism, recovered) when a failure cuts the spanning tree between them, else None."""
    bx, by = _bridges_of(net, x), _bridges_of(net, y)
    if not bx or not by or bx & by == bx | by and len(bx) == 1:
        return None
    r0 = run_stp(net)
    rf = run_stp(net, stf.failed_nodes, stf.failed_links)
    before = _tree_path(r0.forwarding, bx, by)
    if not before or not (set(before) & (set(stf.failed_links) | {li.id for li in net.links if li.a_node in stf.failed_nodes or li.b_node in stf.failed_nodes})):
        return None
    bx2, by2 = {b for b in bx if b not in stf.failed_nodes}, {b for b in by if b not in stf.failed_nodes}
    after = _tree_path(rf.forwarding, bx2, by2) if bx2 and by2 else None
    li = next(l for l in net.links if l.id in before and not net.link_alive(l, stf.failed_nodes, stf.failed_links))
    det, rer, why = _stp_detection(net, li.a_node, li.b_node, stf, carrier)
    if after is None:
        return 0, f"{x}-{y}: the spanning tree has no other path after {li.id} is lost", False
    if det is None:
        return 0, why, False
    return det + rer, why, True


def estimate(net: Net, fail_nodes=(), fail_links=(), carrier: bool = True) -> list[Outage]:
    """One Outage per intent that is expected to be reachable."""
    st0, stf = net.state(), net.state(list(fail_nodes), list(fail_links))
    rt0 = Router(st0)
    out = []
    for it in resolve_intents(net):
        if it.from_ not in net.nodes or it.to not in net.nodes or it.expect != "reachable":
            continue
        o = Outage(it.name, it.from_, it.to)
        v0 = st0.probe(it.from_, it.to, it.proto, it.port)
        vf = stf.probe(it.from_, it.to, it.proto, it.port)
        o.before, o.after = v0.path if v0.ok else None, vf.path if vf.ok else None
        if not v0.ok or (vf.ok and vf.path == v0.path):
            if v0.ok and vf.ok:                                      # same L3 path, but a bridged hop may still have to re-converge
                for x, y in zip(v0.path, v0.path[1:]):
                    hit = _stp_hop(net, st0, stf, x, y, carrier)
                    if hit:
                        o.affected, o.outage_ms, o.mechanism, o.recovered = True, hit[0], hit[1], hit[2]
                        break
            out.append(o)
            continue
        o.affected, o.recovered = True, vf.ok
        # the first hop of the old path that the failure cut
        for x, y in zip(v0.path, v0.path[1:]):
            cut = x in stf.failed_nodes or y in stf.failed_nodes or not (stf.attach.get(x, set()) & stf.attach.get(y, set()))
            if not cut:
                continue
            if x in stf.failed_nodes:
                o.mechanism = f"{x} itself failed: the traffic's source side is lost"
                break
            det, rer, why = _hop_detection(net, rt0, x, y, v0.dst_ip, stf, carrier)
            o.mechanism = why if vf.ok else f"no alternative path after {x}-{y} is lost"
            if det is None:
                o.recovered = False
            else:
                o.outage_ms = det + rer if vf.ok else 0
            break
        out.append(o)
    return out


def render(res: list[Outage], carrier: bool = True) -> str:
    L = []
    for o in res:
        if not o.affected:
            L.append(f"  ok        {o.name} ({o.src} -> {o.dst}): not affected")
        elif not o.recovered:
            L.append(f"  DOWN      {o.name} ({o.src} -> {o.dst}): not recovered. {o.mechanism}")
        else:
            ms = o.outage_ms
            L.append(f"  {ms / 1000:>6.2f} s  {o.name} ({o.src} -> {o.dst}): {o.mechanism}; now " + " > ".join(o.after or []))
    L.append("  (estimate from configured timers: carrier loss 50 ms" + ("" if carrier else " (switched off)")
             + ", OSPF SPF 300 ms, BGP 1 s, RSTP about 1 s, classic STP 30 s; not measured, ignores MAC relearning and FIB programming)")
    return "\n".join(L)


LACP_RATE_S = {"fast": 1, "slow": 30}


def lag_impacts(net: Net, fail_nodes=(), fail_links=(), carrier: bool = True) -> list[dict]:
    """Every LAG that loses a member to the failure: capacity left and how long the dead member takes to be noticed."""
    st = net.state(list(fail_nodes), list(fail_links))
    out, seen = [], set()
    for n in net.nodes.values():
        if n.name in st.failed_nodes:
            continue
        for lag in (i for i in n.interfaces if i.type == "lag"):
            rows = []
            for m in net.members(n.name, lag.name):
                for li in net.links:
                    if li.resolved and ((li.a_node == n.name and li.a_if == m.name) or (li.b_node == n.name and li.b_if == m.name)):
                        rows.append((li, m))
            if not rows:
                continue
            key = frozenset(li.id for li, _ in rows)
            if key in seen:
                continue
            seen.add(key)
            alive = [(li, m) for li, m in rows if net.link_alive(li, st.failed_nodes, st.failed_links)]
            if len(alive) == len(rows):
                continue
            speed = lambda ms: sum(m.speed or 0 for _, m in ms)
            row = {"node": n.name, "lag": lag.name, "mode": lag.lag_mode, "members": len(rows), "up": len(alive),
                   "mbit_before": speed(rows) or None, "mbit_after": speed(alive) or None}
            lost = [li.id for li, _ in rows if (li, _) not in alive]
            if carrier:
                det, why = CARRIER_MS, "carrier loss on the member port"
            elif lag.lag_mode == "lacp":
                t = 3 * LACP_RATE_S[lag.lacp_rate]
                det, why = t * 1000, f"LACP timeout (3 x {LACP_RATE_S[lag.lacp_rate]} s, {lag.lacp_rate} rate)"
            else:
                det, why = None, f"{lag.lag_mode} bonding has no keepalive here: a dead member is not noticed"
            row.update({"lost": lost, "detect_ms": det, "mechanism": why,
                        "outage": "none: the LAG keeps running on the other members" if alive else "the whole LAG is down"})
            out.append(row)
    return out
