"""Derived network graph: resolves links, port profiles, VLAN carriage and L2 segments.

Modelling rules (kept deliberately simple, documented in docs/SCHEMA.md):
  * A node *bridges* a VLAN between its access/trunk ports. Routed ports never bridge.
  * A node *forwards* at L3 between every segment it is attached to (default by role). Routing tables are not
    interpreted yet, so a forwarding node is assumed to have full routing. Non-forwarding nodes need a working
    `gateway` to leave their own segment.
  * A LAG is one logical port. Its members are the physical ports that name it in `lag:`.
  * Reachability assumes symmetric paths and ignores firewall rules (planned: import the kit's fwmodel).
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Iterable, Optional, Union

from .model import FORWARDING_ROLES, Interface, Link, Node, Topology

Vid = Union[int, str]  # int = real VLAN id, str = pseudo id of an untagged point-to-point link


def split_end(s: str) -> tuple[str, str]:
    n, _, i = s.partition(":")
    return n, i


@dataclass(frozen=True)
class LinkInfo:
    id: str
    link: Link
    a_node: str
    a_if: str
    b_node: str
    b_if: str
    resolved: bool


@dataclass
class Profile:
    kind: str                       # access | trunk | routed
    untagged: Optional[Union[int, str]]   # int vid, "U" (= whatever the peer provides), or None
    tagged: Optional[set]           # None = every VLAN ("all")


@dataclass
class Carry:
    untagged: Optional[Vid]
    tagged: set
    issues: list = field(default_factory=list)   # (code, level, message)
    ua: Optional[Vid] = None
    ub: Optional[Vid] = None

    @property
    def vids(self) -> list:
        return ([self.untagged] if self.untagged is not None else []) + sorted(self.tagged, key=str)


@dataclass(frozen=True)
class Owned:
    node: str
    ip: str
    vip: bool
    where: str       # interface / svi label
    vid: Vid
    net: Optional[str] = None     # connected network (None for VIPs)
    iface: str = ""               # logical interface name (for NAT matching)


class UnionFind:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        r = x
        while self.p[r] != r:
            r = self.p[r]
        while self.p[x] != r:
            self.p[x], x = r, self.p[x]
        return r

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


class Net:
    def __init__(self, topo: Topology):
        self.t = topo
        self.nodes: dict[str, Node] = {}
        self.dup_nodes: list[str] = []
        for n in topo.nodes:
            if n.name in self.nodes:
                self.dup_nodes.append(n.name)
            self.nodes[n.name] = n
        self.vlans = {v.id: v for v in topo.vlans}
        self.links: list[LinkInfo] = []
        used = set()
        for i, l in enumerate(topo.links, 1):
            lid = l.id or f"L{i}"
            an, ai = split_end(l.a)
            bn, bi = split_end(l.b)
            ok = self.iface(an, ai) is not None and self.iface(bn, bi) is not None
            self.links.append(LinkInfo(lid, l, an, ai, bn, bi, ok))
            used.add(lid)
        self.by_id = {li.id: li for li in self.links}
        self.universe = self._universe()
        self.ha_of = {}
        for g in topo.ha_groups:
            for m in g.members:
                self.ha_of.setdefault(m, g.name)

    # ---- lookups
    def iface(self, node: str, name: str) -> Optional[Interface]:
        n = self.nodes.get(node)
        if not n:
            return None
        for i in n.interfaces:
            if i.name == name:
                return i
        return None

    def eff(self, node: str, name: str) -> Optional[Interface]:
        """Logical interface of a physical port: its LAG if it has one."""
        i = self.iface(node, name)
        if i is not None and i.lag:
            return self.iface(node, i.lag) or i
        return i

    def members(self, node: str, lag: str) -> list[Interface]:
        n = self.nodes[node]
        return [i for i in n.interfaces if i.lag == lag]

    def forwards(self, node: str) -> bool:
        n = self.nodes[node]
        return n.forwards if n.forwards is not None else n.role in FORWARDING_ROLES

    def bridging(self, node: str) -> bool:
        n = self.nodes[node]
        return any(i.mode in ("access", "trunk") and not i.lag for i in n.interfaces)

    def _universe(self) -> set:
        u = set(self.vlans)
        for n in self.nodes.values():
            for i in n.interfaces:
                if i.vlan:
                    u.add(i.vlan)
                if i.native:
                    u.add(i.native)
                if isinstance(i.allowed, list):
                    u.update(i.allowed)
                u.update(s.vlan for s in i.subinterfaces)
            u.update(s.vlan for s in n.svis)
        return u

    # ---- L2 profile of a port
    def profile(self, eff: Interface) -> Profile:
        if eff.mode == "access":
            return Profile("access", eff.vlan, set())
        if eff.mode == "trunk":
            if eff.allowed == "all":
                return Profile("trunk", eff.native, None)
            t = set(eff.allowed) - ({eff.native} if eff.native else set())
            return Profile("trunk", eff.native, t)
        tagged = {s.vlan for s in eff.subinterfaces}
        return Profile("routed", "U" if eff.addresses or eff.vips else None, tagged)

    def carry(self, li: LinkInfo) -> Carry:
        ea, eb = self.eff(li.a_node, li.a_if), self.eff(li.b_node, li.b_if)
        pa, pb = self.profile(ea), self.profile(eb)
        key = li.link.vlan or f"link:{li.id}"

        def res(mine, other):
            if mine != "U":
                return mine
            if isinstance(other, int):
                return other
            if other == "U":
                return key
            return None

        ua, ub = res(pa.untagged, pb.untagged), res(pb.untagged, pa.untagged)
        issues = []
        a, b = f"{li.a_node}:{li.a_if}", f"{li.b_node}:{li.b_if}"
        if ua is not None and ub is not None and ua != ub:
            issues.append(("L2-NATIVE-MISMATCH", "error",
                           f"untagged VLAN mismatch: {a} sends {ua}, {b} expects {ub} (frames end up in different VLANs)"))
        elif ua is not None and ub is None:
            issues.append(("L2-UNTAGGED-DROPPED", "error",
                           f"{a} sends untagged VLAN {ua} but {b} has no native/access VLAN: frames are dropped"))
        elif ub is not None and ua is None:
            issues.append(("L2-UNTAGGED-DROPPED", "error",
                           f"{b} sends untagged VLAN {ub} but {a} has no native/access VLAN: frames are dropped"))
        untag = ua if (ua is not None and ua == ub) else None
        ta = set(self.universe) if pa.tagged is None else set(pa.tagged)
        tb = set(self.universe) if pb.tagged is None else set(pb.tagged)
        both_bridged = pa.kind != "routed" and pb.kind != "routed"
        if both_bridged:
            for v in sorted(ta - tb):
                if pa.tagged is not None:
                    issues.append(("L2-TRUNK-PRUNED", "warning", f"VLAN {v} is allowed on {a} but not on {b}"))
            for v in sorted(tb - ta):
                if pb.tagged is not None:
                    issues.append(("L2-TRUNK-PRUNED", "warning", f"VLAN {v} is allowed on {b} but not on {a}"))
        for x, y, nm in ((ua, tb, b), (ub, ta, a)):
            if isinstance(x, int) and x in y and x != untag:
                issues.append(("L2-NATIVE-TAGGED", "error",
                               f"VLAN {x} is untagged on one end and tagged on {nm} (native VLAN mismatch)"))
        tagged = (ta & tb) - {x for x in (ua, ub) if isinstance(x, int)}
        return Carry(untag, tagged, issues, ua, ub)

    # ---- liveness + segments
    def link_alive(self, li: LinkInfo, failed_nodes=frozenset(), failed_links=frozenset()) -> bool:
        if not li.resolved or li.id in failed_links:
            return False
        if li.a_node in failed_nodes or li.b_node in failed_nodes:
            return False
        return not (self.iface(li.a_node, li.a_if).shutdown or self.iface(li.b_node, li.b_if).shutdown)

    def state(self, failed_nodes: Iterable[str] = (), failed_links: Iterable[str] = ()) -> "State":
        return State(self, frozenset(failed_nodes), frozenset(failed_links))


class State:
    """Segments and L3 attachments for one failure set."""

    def __init__(self, net: Net, failed_nodes: frozenset, failed_links: frozenset):
        self.net, self.failed_nodes, self.failed_links = net, failed_nodes, failed_links
        uf = UnionFind()
        self.attach: dict[str, set] = {n: set() for n in net.nodes}
        self.owned: dict = {}
        self.carried: dict[str, Carry] = {}
        l3_items: list = []   # (item, node, label, vid, addresses, vips, iface name)
        for li in net.links:
            if not net.link_alive(li, failed_nodes, failed_links):
                continue
            c = net.carry(li)
            self.carried[li.id] = c
            for vid in c.vids:
                for node, phys, other_end in ((li.a_node, li.a_if, li.b_node), (li.b_node, li.b_if, li.a_node)):
                    item = (node, phys, vid)
                    e = net.eff(node, phys)
                    uf.find(item)
                    if e.mode in ("access", "trunk"):
                        uf.union(item, (node, "*bd*", vid))
                    else:
                        is_untag = vid == c.untagged
                        if is_untag:
                            adds, vips = e.addresses, e.vips
                        else:
                            sub = next((s for s in e.subinterfaces if s.vlan == vid), None)
                            adds, vips = (sub.addresses, sub.vips) if sub else ([], [])
                        label = f"{node}:{e.name}" + ("" if is_untag else f".{vid}")
                        l3_items.append((item, node, label, vid, adds, vips, e.name))
            for v in c.vids:
                uf.union((li.a_node, li.a_if, v), (li.b_node, li.b_if, v))
        for n in net.nodes.values():
            if n.name in failed_nodes:
                continue
            for s in n.svis:
                item = (n.name, "svi", s.vlan)
                uf.union(item, (n.name, "*bd*", s.vlan))
                l3_items.append((item, n.name, f"{n.name}:svi{s.vlan}", s.vlan, s.addresses, s.vips, f"svi{s.vlan}"))
        for n in net.nodes.values():             # a loopback is its own one-member segment: always up, on no cable
            if n.name in failed_nodes:
                continue
            for i in n.interfaces:
                if i.type == "loopback" and not i.shutdown and i.addresses:
                    l3_items.append(((n.name, i.name, "lo"), n.name, f"{n.name}:{i.name}", 0, i.addresses, [], i.name))
        for item, node, label, vid, adds, vips, ifn in l3_items:
            if node in failed_nodes:
                continue
            seg = uf.find(item)
            self.attach[node].add(seg)
            for a in adds:
                ii = ipaddress.ip_interface(a)
                self.owned.setdefault(seg, []).append(Owned(node, str(ii.ip), False, label, vid, str(ii.network), ifn))
            for v in vips:
                self.owned.setdefault(seg, []).append(Owned(node, v, True, label, vid, None, ifn))
        self.uf = uf
        self.members: dict = {}
        for node, segs in self.attach.items():
            for s in segs:
                self.members.setdefault(s, set()).add(node)

    # ---- reachability
    def reachable(self, src: str, dst: str, proto=None, port=None) -> bool:
        return self.probe(src, dst, proto, port).ok

    def probe(self, src: str, dst: str, proto=None, port=None):
        from .routing import Router
        if not hasattr(self, "_router"):
            self._router = Router(self)
        return self._router.probe(src, dst, proto, port)

    def connected(self, src: str, dst: str) -> bool:
        """Physical/logical L2+L3 connectivity ignoring routing tables (every forwarder assumed fully routed)."""
        net = self.net
        if src in self.failed_nodes or dst in self.failed_nodes:
            return False
        if src == dst:
            return True
        start = set(self.attach.get(src, ()))
        if not start:
            return False
        if not net.forwards(src):
            if any(dst in self.members.get(s, ()) for s in start):
                return True
            gw = {g for g in (net.nodes[src].gateway, net.nodes[src].gateway6) if g}
            if not gw:
                return False
            gws = {o.node for s in start for o in self.owned.get(s, ()) if o.ip in gw and o.node != src and net.forwards(o.node)}
            if not gws:
                return False
            start = set().union(*(self.attach[g] for g in gws))
        seen, queue = set(), list(start)
        while queue:
            s = queue.pop()
            if s in seen:
                continue
            seen.add(s)
            mem = self.members.get(s, ())
            if dst in mem:
                return True
            for n in mem:
                if n != src and net.forwards(n):
                    queue.extend(self.attach[n] - seen)
        return False
