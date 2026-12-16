"""L2 loop detection and a single-instance RSTP model.

Edges are *links between bridging nodes*. LACP/static LAG members between the same two logical ports collapse
into one edge. In an active-backup bond only the first declared member forwards, so the others are not part of
the forwarding graph (they are still redundancy for reachability).
"""
from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass

from .net import Net, LinkInfo

COST_BASE = 20_000_000  # IEEE 802.1D-2004 long path cost: 20 Tbit/s / speed(Mbit/s) -> 1G = 20000, 10G = 2000


@dataclass(frozen=True)
class Edge:
    a: str
    b: str
    a_port: str       # logical port (LAG name or physical)
    b_port: str
    link_ids: tuple
    vids: frozenset
    speed: int

    @property
    def cost(self) -> int:
        return max(1, COST_BASE // max(1, self.speed))


def _is_active(net: Net, node: str, phys: str) -> bool:
    i = net.iface(node, phys)
    if not i or not i.lag:
        return True
    lag = net.iface(node, i.lag)
    if lag and lag.lag_mode == "active-backup":
        linked = [m.name for m in net.members(node, lag.name)
                  if any((li.a_node == node and li.a_if == m.name) or (li.b_node == node and li.b_if == m.name) for li in net.links)]
        return bool(linked) and linked[0] == phys
    return True


def bridge_edges(net: Net, failed_nodes=frozenset(), failed_links=frozenset()) -> list[Edge]:
    groups: dict = defaultdict(list)
    for li in net.links:
        if not li.resolved or not net.link_alive(li, failed_nodes, failed_links):
            continue
        if not (net.bridging(li.a_node) and net.bridging(li.b_node)):
            continue
        ea, eb = net.eff(li.a_node, li.a_if), net.eff(li.b_node, li.b_if)
        if ea.mode == "routed" or eb.mode == "routed":
            continue
        if not (_is_active(net, li.a_node, li.a_if) and _is_active(net, li.b_node, li.b_if)):
            continue
        c = net.carry(li)
        if not c.vids:
            continue
        key = (li.a_node, ea.name, li.b_node, eb.name)
        groups[key].append((li, c))
    out = []
    for (an, ap, bn, bp), items in groups.items():
        vids = frozenset(v for _, c in items for v in c.vids)
        speed = sum((net.iface(li.a_node, li.a_if).speed or net.iface(li.b_node, li.b_if).speed or 1000) for li, _ in items)
        out.append(Edge(an, bn, ap, bp, tuple(li.id for li, _ in items), vids, speed))
    return out


@dataclass
class Loop:
    vids: list
    nodes: list
    unprotected: list     # nodes in the loop without STP
    edges: list           # link ids


def _two_core(edges: list[Edge]):
    deg = defaultdict(int)
    for e in edges:
        deg[e.a] += 1
        deg[e.b] += 1
    alive = list(edges)
    changed = True
    while changed:
        changed = False
        deg = defaultdict(int)
        for e in alive:
            deg[e.a] += 1
            deg[e.b] += 1
        nxt = [e for e in alive if deg[e.a] > 1 and deg[e.b] > 1]
        if len(nxt) != len(alive):
            changed = True
            alive = nxt
    return alive


def find_loops(net: Net) -> list[Loop]:
    edges = bridge_edges(net)
    all_vids = sorted({v for e in edges for v in e.vids}, key=str)
    groups: dict = defaultdict(list)
    for v in all_vids:
        core = _two_core([e for e in edges if v in e.vids])
        if core:
            groups[frozenset(tuple(sorted(e.link_ids)) for e in core)].append((v, core))
    loops = []
    for _, items in groups.items():
        core = items[0][1]
        nodes = sorted({e.a for e in core} | {e.b for e in core})
        loops.append(Loop([v for v, _ in items], nodes,
                          [n for n in nodes if not net.nodes[n].stp.enabled],
                          sorted({i for e in core for i in e.link_ids})))
    return loops


@dataclass
class StpResult:
    roots: dict        # component index -> root node
    root_of: dict      # node -> root node
    blocked: list      # (link ids, blocked node, blocked port)
    partitioned: list  # (vid, message)
    forwarding: list = None  # Edges that carry traffic (everything except the blocked ones)


def run_stp(net: Net, failed_nodes=frozenset(), failed_links=frozenset()) -> StpResult:
    edges = [e for e in bridge_edges(net, failed_nodes, failed_links)]
    stp_nodes = {n for n in net.nodes if net.nodes[n].stp.enabled and net.bridging(n)}
    adj = defaultdict(list)
    for e in edges:
        if e.a in stp_nodes and e.b in stp_nodes:
            adj[e.a].append((e.b, e))
            adj[e.b].append((e.a, e))
    bid = lambda n: (net.nodes[n].stp.priority, n)
    seen, root_of, roots, tree = set(), {}, {}, set()
    for start in sorted(stp_nodes, key=bid):
        if start in seen:
            continue
        # component by BFS, then root = best bridge id
        comp, stack = set(), [start]
        while stack:
            x = stack.pop()
            if x in comp:
                continue
            comp.add(x)
            stack.extend(y for y, _ in adj[x])
        seen |= comp
        root = min(comp, key=bid)
        roots[len(roots)] = root
        dist = {root: 0}
        pq = [(0, bid(root), root, None)]
        best = {}
        done = set()
        while pq:
            d, _, n, via = heapq.heappop(pq)
            if n in done:
                continue
            done.add(n)
            root_of[n] = root
            if via is not None:
                tree.add(via.link_ids)
            for m, e in sorted(adj[n], key=lambda t: (t[0], t[1].link_ids)):
                nd = d + e.cost
                if m not in done and (m not in dist or nd < dist[m] or (nd == dist[m] and bid(n) < bid(best[m][0]))):
                    dist[m] = nd
                    best[m] = (n, e)
                    heapq.heappush(pq, (nd, bid(n), m, e))
    blocked = []
    for e in edges:
        if e.a in stp_nodes and e.b in stp_nodes and e.link_ids not in tree:
            loser = max((e.a, e.b), key=bid)
            blocked.append((list(e.link_ids), loser, e.a_port if loser == e.a else e.b_port))
    # VLAN partition check: does blocking cut a VLAN that has no other path?
    blocked_ids = {tuple(b[0]) for b in blocked}
    partitioned = []
    for v in sorted({v for e in edges for v in e.vids}, key=str):
        ev = [e for e in edges if v in e.vids]
        nodes = {x for e in ev for x in (e.a, e.b)}
        before = _components(ev, nodes)
        after = _components([e for e in ev if e.link_ids not in blocked_ids], nodes)
        if after > before:
            partitioned.append((v, f"STP blocks the only VLAN {v} path between some bridges ({before} -> {after} islands); "
                                   "use MSTP/PVST or carry VLAN %s on the tree links" % v))
    blocked_set = {tuple(b[0]) for b in blocked}
    return StpResult(roots, root_of, blocked, partitioned, [e for e in edges if e.link_ids not in blocked_set])


def _components(edges: list[Edge], nodes: set) -> int:
    parent = {n: n for n in nodes}

    def f(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in edges:
        parent[f(e.a)] = f(e.b)
    return len({f(x) for x in list(parent)})
