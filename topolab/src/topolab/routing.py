"""Hop-by-hop forwarding over the failure-adjusted segments.

Per node RIB, best first: longest prefix, then administrative distance, then metric.
  connected 0 | static / default `gateway` 1 | OSPF-lite 110

Semantics worth knowing (also in docs/SCHEMA.md):
  * A static route whose next hop is currently unresolvable (nobody alive owns it on an attached segment) is skipped
    and the next best route is used: this models gateway-group tracking (pfSense dpinger, MikroTik check-gateway).
  * A *connected* route never falls back: if the on-link destination does not answer, the packet is dropped (ARP failure).
  * A VIP is owned by the first living member of its HA group, in `ha_groups[].members` order (that order = CARP priority).
    With `track_links: true` a member with a dead cable is demoted below healthy members.
  * `nat: [iface]` masquerades traffic leaving through that interface to the interface address. Replies are followed
    back through the NAT chain (stateful), so a missing route *back* is still detected.
  * `acl` rules apply to transit traffic on forwarding nodes. Replies of a permitted flow pass.
"""
from __future__ import annotations

import heapq
import ipaddress
from dataclasses import dataclass, field
from typing import Optional

TTL = 32
DIST = {"connected": 0, "static": 1, "ospf": 110}


@dataclass(frozen=True)
class Rt:
    net: object
    via: Optional[str]
    seg: object
    distance: int
    metric: int
    src: str
    monitor: Optional[str] = None


@dataclass
class Trace:
    ok: bool
    reason: str = ""
    hops: list = field(default_factory=list)
    delivered_to: Optional[str] = None
    src_ip: Optional[str] = None       # source address as seen by the destination
    nats: list = field(default_factory=list)       # (node, original src ip) in forward order
    acl_nodes: set = field(default_factory=set)
    fail: Optional[dict] = None        # {node, kind: no-route|nexthop|arp|acl|not-forwarder|loop, dst, src, proto, port}


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    path: list = field(default_factory=list)
    dst_ip: Optional[str] = None
    fail: Optional[dict] = None        # same shape as Trace.fail plus leg: forward | reply (what a fixer needs to act)


class Router:
    def __init__(self, state):
        self.st = state
        self.net = state.net
        self.alive = {n for n in self.net.nodes if n not in state.failed_nodes}
        self.ha_rank = {}
        for g in self.net.t.ha_groups:
            for i, m in enumerate(g.members):
                self.ha_rank[m] = i
        self.track = {m for g in self.net.t.ha_groups if g.track_links for m in g.members}
        self.degraded = set()
        for li in self.net.links:
            if li.resolved and not self.net.link_alive(li, state.failed_nodes, state.failed_links):
                for n in (li.a_node, li.b_node):
                    if n in self.track:
                        self.degraded.add(n)
        self.ips: dict[str, set] = {}
        for seg, owned in state.owned.items():
            for o in owned:
                self.ips.setdefault(o.node, set()).add(o.ip)
        self.rib = {n: self._base_rib(n) for n in self.alive}
        self._ospf()
        for n in self.rib:
            self.rib[n].sort(key=lambda r: (-r.net.prefixlen, r.distance, r.metric))

    # ------------------------------------------------------------ ownership
    def owner(self, seg, ip) -> Optional[str]:
        c = [o for o in self.st.owned.get(seg, ()) if o.ip == ip and o.node in self.alive]
        if not c:
            return None
        if any(o.vip for o in c):
            c.sort(key=lambda o: (o.node in self.degraded, self.ha_rank.get(o.node, 99)))
        return c[0].node

    def own_addr(self, node, seg) -> Optional[str]:
        for o in self.st.owned.get(seg, ()):
            if o.node == node and not o.vip:
                return o.ip
        return None

    def resolve(self, node, ip):
        """(segment, owner node) of `ip` on a segment `node` is attached to."""
        for seg in sorted(self.st.attach.get(node, ()), key=str):
            who = self.owner(seg, ip)
            if who is not None:
                return seg, who
        return None, None

    # ------------------------------------------------------------ RIB
    def _base_rib(self, n):
        rib = []
        for seg in self.st.attach[n]:
            for o in self.st.owned.get(seg, ()):
                if o.node == n and not o.vip and o.net:
                    rib.append(Rt(ipaddress.ip_network(o.net), None, seg, 0, 0, "connected"))
        node = self.net.nodes[n]
        for r in node.routes:
            rib.append(Rt(ipaddress.ip_network(r.prefix, strict=False), r.via, None, 1, r.metric, "static", r.monitor))
        if node.gateway:
            v6 = ":" in node.gateway
            rib.append(Rt(ipaddress.ip_network("::/0" if v6 else "0.0.0.0/0"), node.gateway, None, 1, 0, "static"))
        return rib

    def _ospf(self):
        nodes = [n for n in self.alive if self.net.nodes[n].ospf and self.net.nodes[n].ospf.enabled]
        if not nodes:
            return
        adj = {n: [] for n in nodes}   # n -> (neighbour, neighbour ip on shared segment)
        for seg, members in self.st.members.items():
            ms = [m for m in members if m in adj]
            for a in ms:
                for b in ms:
                    if a == b:
                        continue
                    nets_a = {o.net for o in self.st.owned.get(seg, ()) if o.node == a and o.net}
                    for o in self.st.owned.get(seg, ()):
                        if o.node == b and not o.vip and o.net in nets_a:
                            adj[a].append((b, o.ip))
                            break
        advertise = {}
        for n in nodes:
            cfg = self.net.nodes[n].ospf
            conn = {str(r.net) for r in self.rib[n] if r.src == "connected"}
            nets = {x for x in cfg.networks if x in conn} if cfg.networks else conn
            nets = {ipaddress.ip_network(x) for x in nets}
            if cfg.default_originate:
                nets.add(ipaddress.ip_network("0.0.0.0/0"))
            advertise[n] = nets
        for src in nodes:
            dist, first = {src: 0}, {}
            pq = [(0, src, None)]
            seen = set()
            while pq:
                d, n, fh = heapq.heappop(pq)
                if n in seen:
                    continue
                seen.add(n)
                if fh:
                    first[n] = fh
                for m, ip in adj[n]:
                    nd = d + 10
                    if m not in seen and (m not in dist or nd < dist[m]):
                        dist[m] = nd
                        heapq.heappush(pq, (nd, m, fh or ip))
            have = {r.net for r in self.rib[src] if r.src == "connected"}
            best = {}
            for o, nets in advertise.items():
                if o == src or o not in first:
                    continue
                for pfx in nets:
                    if pfx in have:
                        continue
                    if pfx not in best or dist[o] < best[pfx][0]:
                        best[pfx] = (dist[o], first[o])
            for pfx, (cost, via) in best.items():
                self.rib[src].append(Rt(pfx, via, None, DIST["ospf"], cost, "ospf"))

    def lookup(self, node, dst_ip):
        """First usable route for dst: ((Rt, segment, next-hop owner node), "", "") or (None, reason, kind)."""
        d = ipaddress.ip_address(dst_ip)
        dead_via = None
        for r in self.rib[node]:
            if d.version != r.net.version or d not in r.net:
                continue
            if r.src == "connected":
                who = self.owner(r.seg, dst_ip)
                if who is None:
                    return None, f"{node}: no answer for {dst_ip} on connected {r.net} (host down or ARP fails)", "arp"
                return (r, r.seg, who), "", ""
            seg, who = self.resolve(node, r.via)
            if who is None or who == node:
                dead_via = r.via
                continue
            if r.monitor and not self.forward(who, None, r.monitor).ok:
                dead_via = f"{r.via} (monitor {r.monitor} not answering)"
                continue
            return (r, seg, who), "", ""
        if dead_via:
            return None, f"{node}: next hop {dead_via} for {dst_ip} is down/unreachable and no other route matches", "nexthop"
        return None, f"{node}: no route to {dst_ip}", "no-route"

    # ------------------------------------------------------------ ACL
    def acl_permits(self, node, src, dst, proto, port) -> bool:
        n = self.net.nodes[node]
        s, d = ipaddress.ip_address(src), ipaddress.ip_address(dst)
        for r in n.acl:
            if r.src != "any" and s not in ipaddress.ip_network(r.src, strict=False):
                continue
            if r.dst != "any" and d not in ipaddress.ip_network(r.dst, strict=False):
                continue
            if r.proto and r.proto != (proto or "icmp"):
                continue
            if r.port is not None and r.port != port:
                continue
            return r.action == "permit"
        return n.acl_default == "permit"

    # ------------------------------------------------------------ forwarding
    def forward(self, node, src_ip, dst_ip, proto=None, port=None, skip_acl=frozenset()) -> Trace:
        t = Trace(False, hops=[node], src_ip=src_ip)
        cur = node
        for _ in range(TTL):
            if dst_ip in self.ips.get(cur, ()) and (cur == node or self._is_master(cur, dst_ip)):
                t.ok, t.delivered_to = True, cur
                return t
            found, why, kind = self.lookup(cur, dst_ip)
            if found is None:
                t.reason = why
                t.fail = {"node": cur, "kind": kind, "dst": dst_ip, "src": t.src_ip}
                return t
            r, seg, nxt = found
            if t.src_ip is None:
                t.src_ip = self.own_addr(cur, seg) or t.src_ip
            if cur != node:
                if not self.net.forwards(cur):
                    t.reason = f"{cur} received a packet for {dst_ip} but does not forward"
                    t.fail = {"node": cur, "kind": "not-forwarder", "dst": dst_ip, "src": t.src_ip}
                    return t
                nd = self.net.nodes[cur]
                if cur not in skip_acl and (nd.acl or nd.acl_default == "deny"):
                    if not self.acl_permits(cur, t.src_ip, dst_ip, proto, port):
                        t.reason = f"{cur}: ACL denies {t.src_ip} -> {dst_ip}" + (f" {proto or 'tcp'}/{port}" if port else "")
                        t.fail = {"node": cur, "kind": "acl", "dst": dst_ip, "src": t.src_ip, "proto": proto, "port": port}
                        return t
                    t.acl_nodes.add(cur)
            egress = next((o for o in self.st.owned.get(seg, ()) if o.node == cur and not o.vip), None)
            if egress and egress.iface in self.net.nodes[cur].nat and t.src_ip != egress.ip:
                t.nats.append((cur, t.src_ip))
                t.src_ip = egress.ip
            if nxt == cur:
                t.reason = f"{cur}: forwarding loop to itself"
                t.fail = {"node": cur, "kind": "loop", "dst": dst_ip, "src": t.src_ip}
                return t
            cur = nxt
            t.hops.append(cur)
        t.reason = f"TTL exceeded (routing loop?) via {' > '.join(t.hops[:8])}..."
        t.fail = {"node": cur, "kind": "loop", "dst": dst_ip, "src": t.src_ip}
        return t

    def _is_master(self, node, ip) -> bool:
        for seg in self.st.attach.get(node, ()):
            if self.owner(seg, ip) == node:
                return True
        return False

    # ------------------------------------------------------------ end to end
    def probe(self, src, dst, proto=None, port=None) -> Verdict:
        if src not in self.alive or dst not in self.alive:
            return Verdict(False, f"{src if src not in self.alive else dst} is down")
        if src == dst:
            return Verdict(True)
        if not self.ips.get(dst):
            return Verdict(False, f"{dst} has no L3 address attached to any live link")
        reason, fail = "", None
        for dst_ip in sorted(self.ips[dst]):
            f = self.forward(src, None, dst_ip, proto, port)
            if not f.ok or f.delivered_to != dst:
                if not reason:
                    reason = f.reason or f"delivered to {f.delivered_to}, not {dst}"
                    fail = dict(f.fail, leg="forward", proto=proto, port=port) if f.fail else None
                continue
            ok, why, back, rfail = self.reply(src, dst, dst_ip, f)
            if ok:
                return Verdict(True, path=f.hops, dst_ip=dst_ip)
            if not reason:
                reason, fail = why, rfail
        return Verdict(False, reason or "no route", fail=fail)

    def reply(self, src, dst, dst_ip, fwd: Trace):
        cur_node, target = dst, fwd.src_ip
        nats = list(fwd.nats)
        for _ in range(len(nats) + 1):
            if target is None:
                return False, "source has no address on the egress interface", [], None
            t = self.forward(cur_node, dst_ip, target, skip_acl=frozenset(fwd.acl_nodes))
            if not t.ok:
                return False, f"reply path: {t.reason}", t.hops, (dict(t.fail, leg="reply") if t.fail else None)
            if nats and t.delivered_to == nats[-1][0]:
                n, orig = nats.pop()
                cur_node, target = n, orig
                continue
            if not nats and t.delivered_to == src:
                return True, "", t.hops, None
            return False, f"reply path: delivered to {t.delivered_to}, expected {nats[-1][0] if nats else src}", t.hops, None
        return False, "reply path: NAT chain did not resolve", [], None
