"""Hop-by-hop forwarding over the failure-adjusted segments.

Per node RIB, best first: longest prefix, then administrative distance, then metric.
  connected 0 | static / default `gateway` 1 | eBGP-lite 20 | OSPF-lite 110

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
import zlib
from dataclasses import dataclass, field
from typing import Optional

TTL = 32
DIST = {"connected": 0, "static": 1, "bgp": 20, "ibgp": 200, "ospf": 110}


@dataclass(frozen=True)
class Rt:
    net: object
    via: Optional[str]
    seg: object
    distance: int
    metric: int
    src: str
    monitor: Optional[str] = None
    kind: Optional[str] = None          # OSPF only: intra, inter or external
    tag: Optional[int] = None           # static routes: the route tag


BLACKHOLE = "65535:666"        # RFC 7999


@dataclass
class Trace:
    ok: bool
    reason: str = ""
    hops: list = field(default_factory=list)
    delivered_to: Optional[str] = None
    src_ip: Optional[str] = None       # source address as seen by the destination
    nats: list = field(default_factory=list)       # (node, original src ip) in forward order
    acl_nodes: set = field(default_factory=set)
    dnats: list = field(default_factory=list)      # (node, public ip, inside ip) in forward order
    fail: Optional[dict] = None        # {node, kind: no-route|nexthop|arp|acl|not-forwarder|loop, dst, src, proto, port}


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    path: list = field(default_factory=list)
    dst_ip: Optional[str] = None
    fail: Optional[dict] = None        # same shape as Trace.fail plus leg: forward | reply (what a fixer needs to act)


def s_ok(p, s) -> bool:
    """True when prefix `p` lies inside summary `s` (same address family)."""
    return p.version == s.version and p.subnet_of(s)


def _spf_local(adj, src, area):
    """Costs from src inside one area only: {(node, area): cost}."""
    dist, pq, done = {(src, area): 0}, [(0, src)], set()
    while pq:
        d, n = heapq.heappop(pq)
        if n in done:
            continue
        done.add(n)
        for m, _ip, c in adj.get(area, {}).get(n, ()):
            if (m, area) not in dist or d + c < dist[(m, area)]:
                dist[(m, area)] = d + c
                heapq.heappush(pq, (d + c, m))
    return dist, None


class Router:
    def __init__(self, state):
        self.st = state
        self.net = state.net
        self.alive = {n for n in self.net.nodes if n not in state.failed_nodes}
        self.flow = None               # None: always the first equal-cost next hop. A value: hash the flow over the equal-cost next hops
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
        self.published: dict[str, list] = {}      # inside node -> [(public ip, proto, port)] reachable through a port forward
        for n, nd in self.net.nodes.items():
            for pf in nd.port_forwards:
                tgt = next((m for m, ips in self.ips.items() if pf.to in ips), None)
                if tgt is None:
                    continue
                for seg in state.attach.get(n, ()):
                    for o in state.owned.get(seg, ()):
                        if o.node == n and o.iface == pf.iface:
                            self.published.setdefault(tgt, []).append((o.ip, pf.proto, pf.port))
        for n, nd in self.net.nodes.items():
            for sn in nd.nat_static:
                tgt = next((m for m, ips in self.ips.items() if sn.inside in ips), None)
                if tgt is not None and self._static_in(n, sn.outside) is not None:
                    self.published.setdefault(tgt, []).append((sn.outside, None, None))
        for n, nd in self.net.nodes.items():
            for x in nd.nat66:
                for m, ips in self.ips.items():
                    for ip in ips:
                        out = self._nat66_map(ip, x.inside, x.outside)
                        if out is not None and m != n:
                            self.published.setdefault(m, []).append((out, None, None))
        base = {n: self._base_rib(n) for n in self.alive}
        self.bgp_sessions, self.bgp_best, self.bgp_maxprefix = {}, {}, {}
        self._learned = {}                 # (node, protocol) -> prefixes learned last round, for redistribution
        self._learned_tags = {}            # (node, protocol) -> {prefix: tag} of those routes
        for _ in range(4):                 # mutual redistribution needs a few rounds to settle
            self.rib = {n: list(base[n]) for n in self.alive}
            self._ospf()
            self._bgp()
            now = {(n, p): frozenset(r.net for r in self.rib[n] if r.src == p) for n in self.rib for p in ("ospf", "bgp")}
            nowt = {(n, p): {r.net: r.tag for r in self.rib[n] if r.src == p and r.tag is not None} for n in self.rib for p in ("ospf", "bgp")}
            if now == self._learned and nowt == self._learned_tags:
                break
            self._learned, self._learned_tags = now, nowt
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

    def ip_owner(self, ip) -> Optional[str]:
        """The living node that owns `ip` as a real (non-VIP) address on any segment, loopbacks included."""
        for owned in self.st.owned.values():
            for o in owned:
                if o.ip == ip and not o.vip and o.node in self.alive:
                    return o.node
        return None

    def iface_ip(self, node, iface) -> Optional[str]:
        for owned in self.st.owned.values():
            for o in owned:
                if o.node == node and o.iface == iface and not o.vip:
                    return o.ip
        return None

    def routed_to(self, node, ip) -> bool:
        """True when `node` has a usable non-BGP route to `ip` (longest match, a default route counts): what a loopback BGP session needs."""
        d = ipaddress.ip_address(ip)
        best = None
        for r in self.rib[node]:
            if r.src == "bgp" or d.version != r.net.version or d not in r.net:
                continue
            if best is None or (r.net.prefixlen, -r.distance) > (best.net.prefixlen, -best.distance):
                best = r
        if best is None or best.kind == "discard":
            return False
        if best.src == "connected":
            return self.owner(best.seg, ip) is not None
        _, who = self.resolve_via(node, best.via, best)
        return who is not None and who != node

    def peer_node(self, a, nb):
        """(neighbour node, directly connected) for neighbour config `nb` of node `a`, or (None, False). A peer address that is not on a shared segment
        counts only when `a` sources the session from an interface (update_source) and has a route to it; eBGP also needs `multihop`."""
        _, b = self.resolve(a, nb.peer)
        if b is not None:
            return b, True
        b = self.ip_owner(nb.peer)
        if b is None or b == a or not nb.update_source or self.iface_ip(a, nb.update_source) is None or not self.routed_to(a, nb.peer):
            return None, False
        return b, False

    # ------------------------------------------------------------ RIB
    def resolve_via(self, node, via, skip=None, depth=3):
        """Like resolve(), but a next hop that is not on an attached segment is looked up in the node's own routes (a recursive static route):
        the longest non-default match decides the real neighbour. Never recurses through a connected network, a discard route or `skip`."""
        seg, who = self.resolve(node, via)
        if who is not None or depth == 0:
            return seg, who
        ip = ipaddress.ip_address(via)
        if any(r.src == "connected" and ip.version == r.net.version and ip in r.net for r in self.rib[node]):
            return seg, who                      # on a directly connected network: its owner is simply not there
        best = None
        for r in self.rib[node]:
            if r is skip or r.kind == "discard" or r.src == "connected" or r.net.prefixlen == 0 or ip.version != r.net.version or ip not in r.net:
                continue
            if best is None or r.net.prefixlen > best.net.prefixlen:
                best = r
        if best is None:
            return None, None
        return self.resolve_via(node, best.via, best, depth - 1)

    def _base_rib(self, n):
        rib = []
        for seg in self.st.attach[n]:
            for o in self.st.owned.get(seg, ()):
                if o.node == n and not o.vip and o.net:
                    rib.append(Rt(ipaddress.ip_network(o.net), None, seg, 0, 0, "connected"))
        node = self.net.nodes[n]
        for r in node.routes:
            rib.append(Rt(ipaddress.ip_network(r.prefix, strict=False), r.via, None, r.distance, r.metric, "static", r.monitor,
                          "discard" if r.discard else None, r.tag))
        if node.gateway:
            v6 = ":" in node.gateway
            rib.append(Rt(ipaddress.ip_network("::/0" if v6 else "0.0.0.0/0"), node.gateway, None, 1, 0, "static"))
        if node.gateway6:
            rib.append(Rt(ipaddress.ip_network("::/0"), node.gateway6, None, 1, 0, "static"))
        return rib

    def _route_tag(self, n, prefix):
        """Tag of the node's own static route for `prefix`, or the tag an OSPF route for it carried in last round."""
        for r in self.net.nodes[n].routes:
            if r.tag is not None and ipaddress.ip_network(r.prefix, strict=False) == prefix:
                return r.tag
        return self._learned_tags.get((n, "ospf"), {}).get(prefix)

    def _redistributed(self, n, protos, deny=(), deny_tags=()):
        """Prefixes this node injects into another protocol: connected/static from its own config, ospf/bgp as learned last round."""
        out = set()
        for p in protos:
            if p in ("connected", "static"):
                out |= {r.net for r in self.rib[n] if r.src == p and not (p == "static" and r.tag is not None and r.tag in deny_tags)}
            else:
                tags = self._learned_tags.get((n, p), {})
                out |= {x for x in self._learned.get((n, p), ()) if tags.get(x) is None or tags[x] not in deny_tags}
        blocked = [ipaddress.ip_network(x, strict=False) for x in deny]
        return {p for p in out if not any(p.version == d.version and p.subnet_of(d) for d in blocked)}

    def _ospf_cost(self, node, iface):
        n = self.net.nodes[node]
        if iface.startswith("svi") and iface[3:].isdigit():
            s = next((x for x in n.svis if x.vlan == int(iface[3:])), None)
            return s.ospf_cost if s else 10
        from .pathmetrics import ospf_cost
        i = next((x for x in n.interfaces if x.name == iface), None)
        if i is None and "." in iface:               # a subinterface uses its parent's cost
            i = next((x for x in n.interfaces if x.name == iface.rsplit(".", 1)[0]), None)
        return ospf_cost(self.net.t, node, iface, i)

    def _ospf(self):
        nodes = [n for n in self.alive if self.net.nodes[n].ospf and self.net.nodes[n].ospf.enabled]
        if not nodes:
            return
        for ver in (4, 6):
            self._ospf_family(nodes, ver)

    def _ospf_area(self, node, net):
        """Area (a string, '0' = backbone) of the interface holding `net` on `node`: the first matching `areas` entry, else the node's default."""
        cfg = self.net.nodes[node].ospf
        p = ipaddress.ip_network(net, strict=False)
        for a in cfg.areas:
            if any(p.version == q.version and p.subnet_of(q) for q in (ipaddress.ip_network(x, strict=False) for x in a.networks)):
                return a.id
        return cfg.area

    def ospf_router_id(self, node):
        """The router id of `node`: the configured one, else the highest loopback address, else the highest interface address."""
        n = self.net.nodes[node]
        if n.ospf and n.ospf.router_id:
            return ipaddress.IPv4Address(n.ospf.router_id)
        loop, anyx = [], []
        for i in n.interfaces:
            for a in list(i.addresses) + [x for s in i.subinterfaces for x in s.addresses]:
                ip = ipaddress.ip_interface(a)
                if ip.version == 4:
                    (loop if i.type == "loopback" else anyx).append(ip.ip)
        for s in n.svis:
            anyx += [ipaddress.ip_interface(a).ip for a in s.addresses if ipaddress.ip_interface(a).version == 4]
        pool = loop or anyx
        return max(pool) if pool else ipaddress.IPv4Address(0)

    def nssa_translators(self, areas_of):
        """NSSA area -> the set of its ABRs that translate type-7 to type-5: the `always` ones, else the candidate with the highest router id."""
        out = {}
        for a in {x for s in areas_of.values() for x in s} - {"0"}:
            abrs = [n for n, s in areas_of.items() if "0" in s and a in s and a in self.net.nodes[n].ospf.nssa_areas]
            if not abrs:
                continue
            always = {n for n in abrs if self.net.nodes[n].ospf.nssa_translator == "always"}
            cand = [n for n in abrs if self.net.nodes[n].ospf.nssa_translator != "never"]
            out[a] = always or ({max(cand, key=lambda n: (self.ospf_router_id(n), n))} if cand else set())
        return out

    def _ospf_stub(self, node, area):
        return area in self.net.nodes[node].ospf.stub_areas

    def _ospf_if(self, node, iface):
        """(network type, priority) of `iface` on `node`."""
        from .pathmetrics import ospf_iface
        return ospf_iface(self.net.nodes[node], iface)

    def ospf_segments(self):
        """Every IPv4 subnet where two or more live OSPF routers meet, with each router's interface, network type, priority and router id."""
        out = []
        ospf = {n for n in self.alive if self.net.nodes[n].ospf and self.net.nodes[n].ospf.enabled}
        for seg, members in self.st.members.items():
            nets = {}
            for o in self.st.owned.get(seg, ()):
                if o.node in ospf and o.net and not o.vip and ipaddress.ip_network(o.net).version == 4:
                    nets.setdefault(o.net, {})[o.node] = o.iface
            for net, who in sorted(nets.items()):
                if len(who) < 2:
                    continue
                rows = []
                for node, iface in sorted(who.items()):
                    kind, prio = self._ospf_if(node, iface)
                    rows.append({"node": node, "iface": iface, "network": kind, "priority": prio, "router_id": str(self.ospf_router_id(node))})
                out.append({"net": net, "routers": rows})
        return out

    @staticmethod
    def ospf_election(routers):
        """(DR, BDR) node names among the broadcast routers of one subnet: highest priority, then highest router id; priority 0 never qualifies."""
        cand = sorted((r for r in routers if r["network"] == "broadcast" and r["priority"] > 0),
                      key=lambda r: (-r["priority"], [-int(x) for x in r["router_id"].split(".")]))
        return (cand[0]["node"] if cand else None, cand[1]["node"] if len(cand) > 1 else None)

    def _dr_possible(self, seg, net) -> bool:
        """On a broadcast subnet at least one router must be eligible for DR, or the routers stay at 2-way and never exchange routes."""
        key = (seg, net)
        memo = self.__dict__.setdefault("_dr_memo", {})
        if key not in memo:
            rs = [(o.node, o.iface) for o in self.st.owned.get(seg, ()) if o.net == net and not o.vip and o.node in self.net.nodes
                  and self.net.nodes[o.node].ospf and self.net.nodes[o.node].ospf.enabled]
            kinds = [self._ospf_if(n, i) for n, i in rs]
            memo[key] = len(rs) < 2 or any(k == "point-to-point" for k, _ in kinds) or any(p > 0 for _, p in kinds)
        return memo[key]

    def _ospf_timers(self, node):
        cfg = self.net.nodes[node].ospf
        return cfg.hello_interval, cfg.dead_interval

    def _ospf_flavor(self, node, area):
        """'stub', 'nssa' or '' for `area` on `node`: neighbours must agree on it."""
        cfg = self.net.nodes[node].ospf
        return "stub" if area in cfg.stub_areas else "nssa" if area in cfg.nssa_areas else ""

    def _ospf_family(self, nodes, ver):
        """OSPFv2 (ver 4) and OSPFv3-style (ver 6) run as separate instances: adjacency, cost and next hops are per family.
        Areas: neighbours need the same area on the shared subnet. A router in two areas is an ABR; inter-area traffic must cross area 0.
        Preference is intra-area, then inter-area, then external, whatever the cost."""
        adj = {}                       # area -> node -> [(neighbour, neighbour ip on shared segment, cost out of node's interface)]
        areas_of = {n: set() for n in nodes}
        for n in nodes:
            for r in self.rib[n]:
                if r.src == "connected" and r.net.version == ver:
                    areas_of[n].add(self._ospf_area(n, str(r.net)))
        for seg, members in self.st.members.items():
            ms = [m for m in members if m in areas_of]
            for a in ms:
                for b in ms:
                    if a == b:
                        continue
                    nets_a = {o.net: o.iface for o in self.st.owned.get(seg, ()) if o.node == a and o.net and ipaddress.ip_network(o.net).version == ver}
                    for o in self.st.owned.get(seg, ()):
                        if o.node == b and not o.vip and o.net in nets_a and self._ospf_area(a, o.net) == self._ospf_area(b, o.net) \
                                and nets_a[o.net] not in self.net.nodes[a].ospf.passive_interfaces and o.iface not in self.net.nodes[b].ospf.passive_interfaces \
                                and self._ospf_flavor(a, self._ospf_area(a, o.net)) == self._ospf_flavor(b, self._ospf_area(a, o.net)) \
                                and self._ospf_timers(a) == self._ospf_timers(b) \
                                and self.net.nodes[a].ospf.auth_key == self.net.nodes[b].ospf.auth_key \
                                and self._dr_possible(seg, o.net):
                            adj.setdefault(self._ospf_area(a, o.net), {}).setdefault(a, []).append((b, o.ip, self._ospf_cost(a, nets_a[o.net])))
                            break
        if not adj:
            return
        otag = {}                      # (originating node, prefix) -> tag carried by that external route
        origins = []                   # (node, prefix, area or None for external, metric, injected by an ABR into a stub area, summarised area or None)
        for n in nodes:
            cfg = self.net.nodes[n].ospf
            conn = {str(r.net) for r in self.rib[n] if r.src == "connected"}
            nets = {x for x in cfg.networks if x in conn} if cfg.networks else conn
            nets = {ipaddress.ip_network(x) for x in nets}
            ext = set(self._redistributed(n, cfg.redistribute, cfg.redistribute_deny, cfg.redistribute_deny_tags))
            if cfg.default_originate:
                ext |= {ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0")}
            for p in nets - ext:
                if p.version == ver:
                    origins.append((n, p, self._ospf_area(n, str(p)), 0, False, None))
            summ_ext = [ipaddress.ip_network(x, strict=False) for x in cfg.summary_address]
            out_ext, folded = set(), set()
            for p in ext:
                s = next((s for s in sorted(summ_ext, key=lambda z: z.prefixlen) if s_ok(p, s)), None)
                if s is None:
                    out_ext.add(p)
                else:
                    folded.add(s)                              # the summary replaces every external route inside it
            out_ext |= folded
            for p in out_ext:
                if p.version == ver:
                    origins.append((n, p, None, cfg.redistribute_metric, False, None))
                    tg = cfg.redistribute_tag if cfg.redistribute_tag is not None else (None if p in folded else self._route_tag(n, p))
                    if tg is not None:
                        otag[(n, p)] = tg
            if "0" in areas_of[n]:                       # an ABR of a stub area sends it a default route instead of the externals
                dflt = ipaddress.ip_network("0.0.0.0/0" if ver == 4 else "::/0")
                for s in sorted(areas_of[n] - {"0"}):
                    if self._ospf_stub(n, s) or (s in cfg.nssa_areas and (cfg.nssa_default_originate or s in cfg.no_summary_areas)):
                        origins.append((n, dflt, s, 1, True, None))

        # inter-area summaries: an ABR with `ranges` advertises one prefix for an area's routes inside the range, at the highest component cost
        covers = {}                    # (area, component prefix) -> True when every ABR of that area summarises it
        abrs = {a: [n for n in nodes if "0" in areas_of[n] and a in areas_of[n]] for a in {x for n in nodes for x in areas_of[n]} - {"0"}}
        summ = []
        for n in nodes:
            for rg in self.net.nodes[n].ospf.ranges:
                net = ipaddress.ip_network(rg.prefix)
                if net.version != ver or n not in abrs.get(rg.area, ()):
                    continue
                costs = []
                dst, _ = _spf_local(adj, n, rg.area)
                for o, p, a, m, inj, sm in origins:
                    if a == rg.area and not inj and o in nodes and p.version == ver and p.subnet_of(net) and (o, rg.area) in dst:
                        costs.append(dst[(o, rg.area)])
                if costs:
                    summ.append((n, net, rg.area, max(costs)))
        for n, net, a, m in summ:
            origins.append((n, net, "0", m, False, a))
        covered = {}
        for a, group in abrs.items():
            for o, p, oa, m, inj, sm in list(origins):
                if oa == a and not inj and sm is None and p.version == ver:
                    covered[(a, p)] = bool(group) and all(any(r.area == a and p.subnet_of(ipaddress.ip_network(r.prefix))
                                                              for r in self.net.nodes[g].ospf.ranges) for g in group)

        nosum = {a: bool(g) and all(a in self.net.nodes[x].ospf.no_summary_areas for x in g) for a, g in abrs.items()}
        nssa_tr = self.nssa_translators(areas_of)
        deny = {(n, a) for a, trs in nssa_tr.items() for n in nodes if "0" in areas_of[n] and a in areas_of[n]
                and a in self.net.nodes[n].ospf.nssa_areas and n not in trs}       # an ABR that does not translate cannot carry the area's externals out

        def spf(src, starts, switch, deny=frozenset()):
            """Dijkstra over (node, area) states. Area switches happen only at an ABR and only into or out of area 0."""
            dist, fh = {}, {}
            pq = []
            for a in starts:
                dist[(src, a)] = 0
                fh[(src, a)] = set()
                heapq.heappush(pq, (0, src, a))
            done = set()
            while pq:
                d, n, a = heapq.heappop(pq)
                if (n, a) in done:
                    continue
                done.add((n, a))
                moves = [((m, a), c, {ip} if n == src else fh[(n, a)]) for m, ip, c in adj.get(a, {}).get(n, ())]
                if switch and len(areas_of[n]) > 1:
                    moves += [((n, b), 0, fh[(n, a)]) for b in areas_of[n] if b != a and ("0" in (a, b)) and not (a == "0" and (n, b) in deny)]
                for st, c, hops in moves:
                    nd = d + c
                    if st not in dist or nd < dist[st]:
                        dist[st], fh[st] = nd, set(hops)
                        heapq.heappush(pq, (nd, st[0], st[1]))
                    elif nd == dist[st]:
                        fh[st] |= hops
            return dist, fh

        for src in nodes:
            if not areas_of[src]:
                continue
            full = spf(src, areas_of[src], True)
            full_ext = spf(src, areas_of[src], True, deny) if deny else full         # the view used for type-7 externals that must be translated
            nosum_internal = "0" not in areas_of[src] and all(nosum.get(a) for a in areas_of[src])
            intra = {a: spf(src, [a], False) for a in areas_of[src]}
            have = {r.net for r in self.rib[src] if r.src == "connected"}
            best = {}                                   # prefix -> (class, cost, set of first hops); class 0 intra, 1 inter, 2 external
            stub_internal = all(self._ospf_stub(src, a) for a in areas_of[src])      # no area 0 and every area a stub: no externals
            nssa_here = {a for a in areas_of[src] if a in self.net.nodes[src].ospf.nssa_areas}
            nssa_internal = bool(nssa_here) and all(self._ospf_flavor(src, a) for a in areas_of[src])      # inside an NSSA: only that area's own externals
            btag = {}
            for o, pfx, area, metric, injected, sarea in origins:
                if o == src or pfx in have or (area is None and stub_internal):
                    continue
                if nosum_internal and (sarea is not None or (area is not None and not injected and area not in areas_of[src])):
                    continue                           # totally stubby: only the default route comes in from the ABR
                if area is None and nssa_internal and not (nssa_here & {a for a in areas_of[o] if a in self.net.nodes[o].ospf.nssa_areas}):
                    continue                           # a type-5 external does not enter an NSSA; only type-7 routes of this area are known here
                if sarea is not None:                  # a summary: only routers outside the summarised area see it
                    if sarea in areas_of[src] or (o, "0") not in full[0]:
                        continue
                    cand = (1, full[0][(o, "0")] + metric, full[1][(o, "0")])
                    cur = best.get(pfx)
                    if cur is None or cand[:2] < cur[:2]:
                        best[pfx] = (cand[0], cand[1], set(cand[2]))
                        btag.pop(pfx, None)
                    elif cand[:2] == cur[:2]:
                        cur[2].update(cand[2])
                    continue
                if area is not None and not injected and covered.get((area, pfx)) and area not in areas_of[src]:
                    continue                          # replaced by the summary outside its own area
                if injected:
                    if area not in areas_of[src] or "0" in areas_of[src]:
                        continue                     # only routers inside the stub area get the injected default
                    if area in intra and (o, area) in intra[area][0]:
                        cand = (1, intra[area][0][(o, area)] + metric, intra[area][1][(o, area)])
                    elif (o, area) in full[0]:
                        cand = (1, full[0][(o, area)] + metric, full[1][(o, area)])
                    else:
                        continue
                elif area is not None:
                    if area in intra and (o, area) in intra[area][0]:
                        cand = (0, intra[area][0][(o, area)], intra[area][1][(o, area)])
                    elif (o, area) in full[0]:
                        cand = (1, full[0][(o, area)], full[1][(o, area)])
                    else:
                        continue
                else:
                    fx = full_ext if "0" not in areas_of[o] and areas_of[o] & set(nssa_tr) else full
                    sts = [(o, a) for a in areas_of[o] if (o, a) in fx[0]]
                    if not sts:
                        continue
                    m = min(fx[0][s] for s in sts)
                    hops = set().union(*(fx[1][s] for s in sts if fx[0][s] == m))
                    if self.net.nodes[o].ospf.redistribute_metric_type == "e1":
                        cand = (2, m + metric, hops)                    # E1: the internal cost is added to the external metric
                    else:
                        cand = (3, (metric << 32) + m, hops)           # E2: the external metric decides, the internal cost only breaks ties
                cur = best.get(pfx)
                tg = otag.get((o, pfx)) if area is None else None
                if cur is None or cand[:2] < cur[:2]:
                    best[pfx] = (cand[0], cand[1], set(cand[2]))
                    btag.pop(pfx, None)
                    if tg is not None:
                        btag[pfx] = tg
                elif cand[:2] == cur[:2]:
                    cur[2].update(cand[2])
                    if tg is not None and (pfx not in btag or tg < btag[pfx]):
                        btag[pfx] = tg
            cap = self.net.nodes[src].ospf.maximum_paths
            dist = self.net.nodes[src].ospf.distance
            for pfx, (cls, cost, vias) in best.items():
                for via in sorted(vias, key=ipaddress.ip_address)[:cap]:
                    self.rib[src].append(Rt(pfx, via, None, dist, cost >> 32 if cls == 3 else cost, "ospf", None,
                                            ("intra", "inter", "external1", "external")[cls], btag.get(pfx)))

    @staticmethod
    def _private_as(asn: int) -> bool:
        return 64512 <= asn <= 65534 or 4200000000 <= asn <= 4294967294

    @staticmethod
    def _bgp_better(k, cur, always_med=False):
        """Weight, local-pref, AS-path length, then MED (only between routes from the same neighbouring AS, or always with always_compare_med),
        then eBGP over iBGP, then lowest address. k = (-weight, -local_pref, path length, internal, address, med, neighbouring AS)."""
        if k[:3] != cur[:3]:
            return k[:3] < cur[:3]
        if (always_med or (k[6] is not None and k[6] == cur[6])) and k[5] != cur[5]:
            return k[5] < cur[5]
        return k[3:5] < cur[3:5]

    def _bgp(self):
        """BGP-lite. Sessions need both ends configured, the right remote AS, a live shared segment and living nodes.
        Then path-vector propagation to a fixed point."""
        nodes = [n for n in self.alive if self.net.nodes[n].bgp and self.net.nodes[n].bgp.enabled]
        if not nodes:
            return
        cfg = {n: self.net.nodes[n].bgp for n in nodes}
        sessions = {n: [] for n in nodes}      # n -> [(neighbour node, neighbour address, my config for it, its config for me)]
        for a in nodes:
            for nb in cfg[a].neighbors:
                seg_a, b = self.resolve(a, nb.peer)
                if b is None and nb.update_source:        # loopback peering: routed, sourced from an interface of ours
                    b, _direct = self.peer_node(a, nb)
                    seg_a = None
                if b is None or b == a or b not in cfg:
                    continue
                if seg_a is None and nb.remote_as != (nb.local_as or cfg[a].asn) and not nb.multihop:
                    continue                              # eBGP to a non-adjacent address needs multihop
                if seg_a is None:                         # the neighbour must source from the address we expect and point back at ours
                    mine = self.iface_ip(a, nb.update_source)
                    back = next((x for x in cfg[b].neighbors if x.remote_as == (nb.local_as or cfg[a].asn) and nb.remote_as == (x.local_as or cfg[b].asn) and x.peer == mine and x.update_source
                                 and self.iface_ip(b, x.update_source) == nb.peer and (cfg[a].asn == cfg[b].asn or x.multihop)
                                 and self.routed_to(b, mine)), None)
                else:
                    # the reverse neighbour on the same segment: with parallel links between two routers each session pairs with its own
                    back = next((x for x in cfg[b].neighbors if x.remote_as == (nb.local_as or cfg[a].asn) and nb.remote_as == (x.local_as or cfg[b].asn) and self.owner(seg_a, x.peer) == a), None)
                if back is not None:
                    sessions[a].append((b, nb.peer, nb, back))
        self.bgp_sessions = {a: [(b, ip) for b, ip, _, _ in s] for a, s in sessions.items()}

        def covered(pfx, deny):
            return any(pfx.version == d.version and pfx.subnet_of(d) for d in (ipaddress.ip_network(x, strict=False) for x in deny))

        local = {}                              # node -> prefixes originated here (must already be in its RIB)
        for n in nodes:
            have = {r.net for r in self.rib[n]}
            local[n] = {ipaddress.ip_network(p) for p in cfg[n].networks if ipaddress.ip_network(p) in have}
            local[n] |= self._redistributed(n, cfg[n].redistribute, cfg[n].redistribute_deny, cfg[n].redistribute_deny_tags)
        # node -> {prefix: (as_path, via, relationship learned from, node, learned over iBGP, learned from a route-reflector client)}
        best = {n: {p: ((), None, None, None, False, False, frozenset(), frozenset()) for p in local[n]} for n in nodes}
        for _ in range(32):
            changed = False
            self.bgp_maxprefix = {}
            cand = {n: {} for n in nodes}
            allc = {n: {} for n in nodes}      # every offered path per prefix, for multipath
            for a in nodes:
                for b, ip_b, nb_a, nb_b in sessions[a]:
                    # a exports to b
                    out = dict(best[a])
                    if nb_a.default_originate:
                        out[ipaddress.ip_network("::/0" if ":" in ip_b else "0.0.0.0/0")] = ((), None, None, None, False, False, frozenset(), frozenset())
                    internal = cfg[a].asn == cfg[b].asn and not nb_a.local_as and not nb_b.local_as
                    batch = []
                    cid_a = cfg[a].cluster_id or a
                    cid_b = cfg[b].cluster_id or b
                    for pfx, (path, _via, rel_from, frm, from_ibgp, from_client, comms, clist) in out.items():
                        if "no-advertise" in comms or ("no-export" in comms and not internal):
                            continue                     # well-known communities stop the route here / at the AS border
                        if internal and from_ibgp and not (from_client or nb_a.route_reflector_client):
                            continue                     # iBGP rule: an iBGP-learned route goes on only if we are a route reflector for it
                        if internal and from_ibgp and frm == b:
                            continue
                        newcl = (clist | {cid_a}) if internal and from_ibgp else (clist if internal else frozenset())
                        if internal and cid_b in newcl:
                            continue                     # reflection loop: this route already passed through our cluster
                        if covered(pfx, nb_a.export_deny) or (comms & set(nb_a.export_deny_communities)):
                            continue
                        if any(ag.summary_only and pfx != ipaddress.ip_network(ag.prefix) and pfx.version == ipaddress.ip_network(ag.prefix).version
                               and pfx.subnet_of(ipaddress.ip_network(ag.prefix)) for ag in cfg[a].aggregates):
                            continue                     # summary-only: the more-specifics stay inside
                        if rel_from in ("provider", "peer") and nb_a.relationship in ("provider", "peer"):
                            continue
                        if internal:
                            newpath = path
                        else:
                            base = () if (nb_a.remove_private_as and path and all(self._private_as(x) for x in path)) else path
                            extra = max((cfg[a].community_prepend.get(c, 0) for c in comms), default=0)
                            if nb_a.as_override:
                                base = tuple(cfg[a].asn if x == nb_a.remote_as else x for x in base)
                            if nb_a.local_as:
                                newpath = (nb_a.local_as,) * (1 + nb_a.prepend + extra) + (() if nb_a.local_as_replace else (cfg[a].asn,)) + base
                            else:
                                newpath = (cfg[a].asn,) * (1 + nb_a.prepend + extra) + base
                        newcomms = (frozenset() if nb_a.community_scrub else comms) | frozenset(nb_a.community)
                        if (not internal and newpath.count(cfg[b].asn) > nb_b.allow_as_in) or covered(pfx, nb_b.import_deny) \
                                or (newcomms & set(nb_b.import_deny_communities)):
                            continue
                        if nb_b.local_as and not internal and not nb_b.local_as_no_prepend:
                            newpath = (nb_b.local_as,) + newpath         # b presents local_as to a, so what it learns from a starts with it
                        via = nb_b.peer                  # b reaches a at the address b configured for it (next-hop-self)
                        lp = next((cfg[b].community_local_pref[c] for c in sorted(newcomms) if c in cfg[b].community_local_pref), nb_b.local_pref)
                        k = (-nb_b.weight, -lp, len(newpath), int(internal), ipaddress.ip_address(via),
                             0 if internal else nb_a.med, None if internal else newpath[0])
                        rel = (rel_from if nb_b.relationship is None else nb_b.relationship) if internal else nb_b.relationship
                        batch.append((pfx, k, newpath, via, rel, internal, newcomms, newcl))
                    if nb_b.max_prefix is not None and len(batch) > nb_b.max_prefix:
                        self.bgp_maxprefix[(b, nb_b.peer)] = len(batch)      # too many prefixes: the session is torn down, nothing is used
                        continue
                    for pfx, k, newpath, via, rel, internal, newcomms, newcl in batch:
                        allc[b].setdefault(pfx, []).append((k, via))
                        cur = cand[b].get(pfx)
                        if cur is None or self._bgp_better(k, cur[0], cfg[b].always_compare_med):
                            cand[b][pfx] = (k, newpath, via, rel, a, internal, internal and nb_b.route_reflector_client, newcomms, newcl)
            new = {}
            for n in nodes:
                cur = {p: ((), None, None, None, False, False, frozenset(), frozenset()) for p in local[n]}
                for pfx, (_k, path, via, rel, frm, ib, fc, cm, cl) in cand[n].items():
                    if pfx not in cur:
                        cur[pfx] = (path, via, rel, frm, ib, fc, cm, cl)
                for ag in cfg[n].aggregates:              # a summary exists while some more-specific route is in the table
                    agn = ipaddress.ip_network(ag.prefix)
                    more = [p for p in cur if p != agn and p.version == agn.version and p.subnet_of(agn)]
                    if more:
                        path = tuple(sorted({asn for p in more for asn in cur[p][0]})) if ag.as_set else ()
                        cur[agn] = (path, None, None, None, False, False, frozenset(), frozenset())
                new[n] = cur
            if new != best:
                best, changed = new, True
            if not changed:
                break
        self.bgp_best = best
        for n in nodes:
            for pfx, (path, via, _rel, _frm, ib, _fc, cm, _cl) in best[n].items():
                if via is None:
                    continue
                dist = self.net.nodes[n].bgp.ibgp_distance if ib else self.net.nodes[n].bgp.ebgp_distance
                if self.net.nodes[n].bgp.accept_blackhole and BLACKHOLE in cm:
                    self.rib[n].append(Rt(pfx, None, None, dist, len(path), "bgp", None, "discard"))      # remote-triggered blackhole
                    continue
                self.rib[n].append(Rt(pfx, via, None, dist, len(path), "bgp"))
                extra = self.net.nodes[n].bgp.maximum_paths - 1
                if extra > 0:
                    offers = allc[n].get(pfx, [])
                    bk = next((k for k, v in offers if v == via), None)
                    if bk is not None:
                        always = self.net.nodes[n].bgp.always_compare_med
                        ties = sorted({v for k, v in offers if v != via and k[:4] == bk[:4] and (k[5] == bk[5] if always else (k[6] != bk[6] or k[5] == bk[5]))},
                                      key=ipaddress.ip_address)
                        for v in ties[:extra]:
                            self.rib[n].append(Rt(pfx, v, None, dist, len(path), "bgp"))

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
            if r.kind == "discard":
                return None, f"{node}: {dst_ip} matches the discard (blackhole) route {r.net}: the packet is dropped", "blackhole"
            seg, who = self.resolve_via(node, r.via, r)
            if who is None or who == node:
                dead_via = r.via
                continue
            if r.monitor and not self.forward(who, None, r.monitor).ok:
                dead_via = f"{r.via} (monitor {r.monitor} not answering)"
                continue
            if self.flow is not None:
                alts = self.lookup_all(node, dst_ip)
                if len(alts) > 1:
                    return alts[zlib.crc32(f"{self.flow}|{node}|{dst_ip}".encode()) % len(alts)], "", ""
            return (r, seg, who), "", ""
        if dead_via:
            return None, f"{node}: next hop {dead_via} for {dst_ip} is down/unreachable and no other route matches", "nexthop"
        return None, f"{node}: no route to {dst_ip}", "no-route"

    def lookup_all(self, node, dst_ip):
        """Every usable route of the best tier (same prefix length, distance and metric): the equal-cost choices at this node."""
        d = ipaddress.ip_address(dst_ip)
        tier, found = None, []
        for r in self.rib[node]:
            if d.version != r.net.version or d not in r.net:
                continue
            key = (r.net.prefixlen, r.distance, r.metric)
            if tier is not None and key != tier:
                if found:
                    break
                continue
            if r.src == "connected":
                who = self.owner(r.seg, dst_ip)
                if who is None:
                    continue
                found.append((r, r.seg, who))
            elif r.kind == "discard":
                break                            # nothing below a blackhole of the same tier applies
            else:
                seg, who = self.resolve_via(node, r.via, r)
                if who is None or who == node:
                    continue
                if r.monitor and not self.forward(who, None, r.monitor).ok:
                    continue
                found.append((r, seg, who))
            tier = key
        return found

    def spread(self, src, dst, proto=None, port=None, flows=64) -> dict:
        """Send `flows` distinct flows (think source ports) and count how many take each path: shows how well equal-cost paths are used.
        Each router hashes the flow on its own, as real per-flow ECMP does; there is no real packet hashing here, so the split is an
        illustration, not a prediction of the exact share a router would give."""
        counts, failed = {}, 0
        old = self.flow
        try:
            for i in range(flows):
                self.flow = i
                v = self.probe(src, dst, proto, port)
                if v.ok:
                    k = " > ".join(v.path)
                    counts[k] = counts.get(k, 0) + 1
                else:
                    failed += 1
        finally:
            self.flow = old
        return {"flows": flows, "failed": failed, "paths": counts}

    def paths(self, src, dst, limit=16):
        """Every equal-cost path from src to a live address of dst (topology only: ACLs and NAT are not applied)."""
        out = []
        for ip in sorted(self.ips.get(dst, ())):
            def walk(cur, hops):
                if len(out) >= limit or len(hops) > TTL:
                    return
                if ip in self.ips.get(cur, ()):
                    out.append(list(hops))
                    return
                for _r, _seg, nxt in self.lookup_all(cur, ip):
                    if nxt not in hops:
                        walk(nxt, hops + [nxt])
            if src in self.alive:
                walk(src, [src])
            if out:
                break
        return out

    # ------------------------------------------------------------ ACL
    def _ifaces_on(self, node, seg) -> set:
        return {o.iface for o in self.st.owned.get(seg, ()) if o.node == node and not o.vip}

    @staticmethod
    def _match(r, s, d, proto, port) -> bool:
        if r.src != "any" and s not in ipaddress.ip_network(r.src, strict=False):
            return False
        if r.dst != "any" and d not in ipaddress.ip_network(r.dst, strict=False):
            return False
        if r.proto and r.proto != (proto or "icmp"):
            return False
        return r.port is None or r.port == port

    def zone_verdict(self, node, in_ifs, out_ifs, src, dst, proto, port):
        """(decision, text): True/False when the zone policy settles it, None when the acl decides. Needs zones on the node and both interfaces in one."""
        n = self.net.nodes[node]
        if not n.zones or not in_ifs or not out_ifs:
            return None, ""
        zin = sorted(z.name for z in n.zones if in_ifs & set(z.interfaces))
        zout = sorted(z.name for z in n.zones if out_ifs & set(z.interfaces))
        if not zin or not zout:
            return None, ""                                       # an interface in no zone is outside the zone policy
        if set(zin) & set(zout):
            return (False, f"{node}: traffic inside zone {zin[0]} is denied (intra_zone: deny)") if n.intra_zone == "deny" else (None, "")
        s, d = ipaddress.ip_address(src), ipaddress.ip_address(dst)
        for r in n.zone_policy:
            if r.from_ in zin and r.to in zout and self._match(r, s, d, proto, port):
                return r.action == "permit", f"{node}: zone policy {r.action}s {r.from_} -> {r.to}" + (f" ({r.comment})" if r.comment else "")
        if n.zone_default == "deny":
            return False, f"{node}: zone policy has no rule that lets {zin[0]} reach {zout[0]} (zone_default: deny)"
        return None, ""

    def acl_permits(self, node, src, dst, proto, port, in_ifs=None, out_ifs=None) -> bool:
        n = self.net.nodes[node]
        s, d = ipaddress.ip_address(src), ipaddress.ip_address(dst)
        for r in n.acl:
            if r.in_if is not None and (in_ifs is None or r.in_if not in in_ifs):
                continue
            if r.out_if is not None and (out_ifs is None or r.out_if not in out_ifs):
                continue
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
    def forward(self, node, src_ip, dst_ip, proto=None, port=None, skip_acl=frozenset(), reply=False) -> Trace:
        t = Trace(False, hops=[node], src_ip=src_ip)
        cur = node
        in_seg = None
        for _ in range(TTL):
            pf = self._dnat(cur, dst_ip, proto, port) if cur != node else None
            if pf is not None:
                t.dnats.append((cur, dst_ip, pf.to))
                dst_ip, port = pf.to, pf.to_port or port
            elif cur != node and not reply and (sn := self._static_in(cur, dst_ip)) is not None:
                t.dnats.append((cur, dst_ip, sn.inside))
                dst_ip = sn.inside
            elif cur != node and (n66 := self._nat66_in(cur, dst_ip)) is not None:
                if reply:                              # the reply of a translated flow reaches the translator, which then restores the inside address
                    t.ok, t.delivered_to = True, cur
                    return t
                new = self._nat66_map(dst_ip, n66.outside, n66.inside)
                t.dnats.append((cur, dst_ip, new))
                dst_ip = new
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
                if cur not in skip_acl and (nd.acl or nd.acl_default == "deny" or nd.zones):
                    in_ifs, out_ifs = self._ifaces_on(cur, in_seg), self._ifaces_on(cur, seg)
                    verdict, why = self.zone_verdict(cur, in_ifs, out_ifs, t.src_ip, dst_ip, proto, port)
                    if verdict is False:
                        t.reason = f"{why}: {t.src_ip} -> {dst_ip}" + (f" {proto or 'tcp'}/{port}" if port else "")
                        t.fail = {"node": cur, "kind": "acl", "dst": dst_ip, "src": t.src_ip, "proto": proto, "port": port}
                        return t
                    if verdict is None and not self.acl_permits(cur, t.src_ip, dst_ip, proto, port, in_ifs, out_ifs):
                        t.reason = f"{cur}: ACL denies {t.src_ip} -> {dst_ip}" + (f" {proto or 'tcp'}/{port}" if port else "")
                        t.fail = {"node": cur, "kind": "acl", "dst": dst_ip, "src": t.src_ip, "proto": proto, "port": port}
                        return t
                    t.acl_nodes.add(cur)
            egress = next((o for o in self.st.owned.get(seg, ()) if o.node == cur and not o.vip), None)
            sn = next((x for x in self.net.nodes[cur].nat_static if egress and x.iface == egress.iface and x.inside == t.src_ip), None) if cur != node else None
            if sn is not None and self._static_in(cur, sn.outside) is not None:
                t.nats.append((cur, t.src_ip))
                t.src_ip = sn.outside
            elif (n66o := next((x for x in self.net.nodes[cur].nat66 if cur != node and egress and x.iface == egress.iface and t.src_ip
                                and self._nat66_map(t.src_ip, x.inside, x.outside) is not None), None)) is not None:
                t.nats.append((cur, t.src_ip))
                t.src_ip = self._nat66_map(t.src_ip, n66o.inside, n66o.outside)
            elif egress and egress.iface in self.net.nodes[cur].nat and t.src_ip != egress.ip and self._nat_applies(cur, egress.iface, t.src_ip, dst_ip):
                t.nats.append((cur, t.src_ip))
                t.src_ip = egress.ip
            if nxt == cur:
                t.reason = f"{cur}: forwarding loop to itself"
                t.fail = {"node": cur, "kind": "loop", "dst": dst_ip, "src": t.src_ip}
                return t
            cur = nxt
            in_seg = seg
            t.hops.append(cur)
        t.reason = f"TTL exceeded (routing loop?) via {' > '.join(t.hops[:8])}..."
        t.fail = {"node": cur, "kind": "loop", "dst": dst_ip, "src": t.src_ip}
        return t

    def _nat_applies(self, node, iface, src_ip, dst_ip) -> bool:
        """Masquerade on `iface`: only for the `nat_sources` of that interface, and never for `nat_exempt` traffic."""
        n = self.net.nodes[node]
        if src_ip is None:
            return True
        s, d = ipaddress.ip_address(src_ip), ipaddress.ip_address(dst_ip)
        only = n.nat_sources.get(iface)
        if only and not any(s.version == q.version and s in q for q in (ipaddress.ip_network(x, strict=False) for x in only)):
            return False
        for e in n.nat_exempt:
            if (e.src == "any" or s in ipaddress.ip_network(e.src, strict=False)) and (e.dst == "any" or d in ipaddress.ip_network(e.dst, strict=False)):
                return False
        return True

    @staticmethod
    def _nat66_map(ip, src_prefix, dst_prefix):
        """`ip` moved from `src_prefix` to `dst_prefix` with the host bits kept (stateless NPTv6), or None when `ip` is not in `src_prefix`."""
        a, b = ipaddress.ip_network(src_prefix, strict=False), ipaddress.ip_network(dst_prefix, strict=False)
        try:
            x = ipaddress.ip_address(ip)
        except ValueError:
            return None
        if x.version != 6 or x not in a:
            return None
        return str(ipaddress.IPv6Address(int(b.network_address) + (int(x) - int(a.network_address))))

    def _nat66_in(self, node, dst_ip):
        """The nat66 entry of `node` whose outside prefix holds `dst_ip` (and which is not one of the node's own addresses), if any."""
        if dst_ip in self.ips.get(node, ()):
            return None
        return next((x for x in self.net.nodes[node].nat66 if self._nat66_map(dst_ip, x.outside, x.inside) is not None), None)

    def _static_in(self, node, dst_ip):
        """The static 1:1 NAT entry of `node` whose public address is `dst_ip` (and is really one of its addresses on that interface), if any."""
        for sn in self.net.nodes[node].nat_static:
            if sn.outside == dst_ip and any(o.node == node and o.iface == sn.iface and o.ip == dst_ip
                                            for seg in self.st.attach.get(node, ()) for o in self.st.owned.get(seg, ())):
                return sn
        return None

    def _dnat(self, node, dst_ip, proto, port):
        """The port-forward rule of `node` that matches a packet for dst_ip:port, if any."""
        for pf in self.net.nodes[node].port_forwards:
            if port == pf.port and (proto or "tcp") == pf.proto and any(
                    o.node == node and o.iface == pf.iface and o.ip == dst_ip
                    for seg in self.st.attach.get(node, ()) for o in self.st.owned.get(seg, ())):
                return pf
        return None

    def _is_master(self, node, ip) -> bool:
        for seg in self.st.attach.get(node, ()):
            if self.owner(seg, ip) == node:
                return True
        return False

    # ------------------------------------------------------------ show commands
    def table(self, node) -> list[dict]:
        """The node's routing table as plain rows, best first, like `show ip route`."""
        code = {"connected": "C", "static": "S", "bgp": "B", "ospf": "O"}
        rows, seen = [], set()
        for r in self.rib.get(node, []):
            row = {"code": code.get(r.src, "?") + {"inter": " IA", "external": " E2", "external1": " E1"}.get(r.kind, ""), "prefix": str(r.net), "protocol": r.src, "distance": r.distance, "metric": r.metric,
                   "via": r.via, "usable": True}
            if r.kind:
                row["kind"] = r.kind
            if r.src == "connected":
                row["segment"] = str(r.seg)
                row["interface"] = f"{r.seg[1]}" + (f" (vlan {r.seg[2]})" if isinstance(r.seg[2], int) else "")
            elif r.kind == "discard":
                row["via"] = "discard"
                row["next_hop_node"] = None
            else:
                _, who = self.resolve_via(node, r.via, r)
                row["usable"] = who is not None and who != node
                row["next_hop_node"] = who
            key = (row["prefix"], row["protocol"], row["via"], row.get("segment"))
            if key not in seen:
                seen.add(key)
                rows.append(row)
        return rows

    def bgp_summary(self, node) -> dict:
        """Configured vs established BGP sessions of a node, and the prefixes it holds with their AS path."""
        n = self.net.nodes[node]
        if not (n.bgp and n.bgp.enabled):
            return {}
        up = {ip for _, ip in self.bgp_sessions.get(node, [])}
        peers = [{"peer": nb.peer, "remote_as": nb.remote_as,
                  "state": "Idle (max-prefix exceeded)" if (node, nb.peer) in self.bgp_maxprefix else "Established" if nb.peer in up else "Idle"}
                 for nb in n.bgp.neighbors]
        paths = {str(p): {"as_path": list(v[0]), "via": v[1], "communities": sorted(v[6])} for p, v in self.bgp_best.get(node, {}).items()}
        return {"asn": n.bgp.asn, "peers": peers, "prefixes": paths}

    # ------------------------------------------------------------ end to end
    def probe(self, src, dst, proto=None, port=None) -> Verdict:
        if src not in self.alive or dst not in self.alive:
            return Verdict(False, f"{src if src not in self.alive else dst} is down")
        if src == dst:
            return Verdict(True)
        if not self.ips.get(dst):
            return Verdict(False, f"{dst} has no L3 address attached to any live link")
        reason, fail = "", None
        pub = [ip for ip, p, pt in self.published.get(dst, ()) if p is None or (port == pt and (proto or "tcp") == p)]
        for dst_ip in sorted(self.ips[dst]) + sorted(set(pub)):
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
            t = self.forward(cur_node, dst_ip, target, skip_acl=frozenset(fwd.acl_nodes), reply=True)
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
