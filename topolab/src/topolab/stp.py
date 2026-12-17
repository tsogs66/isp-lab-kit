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
class StpInstanceResult:
    vlans: list            # VLAN ids that share this tree
    roots: list            # root bridges (one per connected group of bridges)
    root_of: dict          # node -> root node
    blocked: list          # (link ids, blocked node, blocked port)
    forwarding: list       # Edges that carry this instance's traffic
    root_ports: dict = None  # node -> its root port (the port toward the root bridge); the root itself has none


@dataclass
class StpResult:
    roots: dict        # component index -> root node (every instance, without repeats)
    root_of: dict      # node -> root node of the first instance
    blocked: list      # (link ids, blocked node, blocked port): ports blocked in every instance that uses the link
    partitioned: list  # (vid, message)
    forwarding: list = None  # Edges that carry traffic in at least one instance
    instances: list = None   # StpInstanceResult, one per distinct tree (a single one unless MSTP/PVST instances give VLANs different priorities)


def bridge_priority(net: Net, node: str, vid) -> int:
    """The priority `node` uses for VLAN `vid`: its instance's priority in mstp/pvst mode, otherwise the bridge priority."""
    s = net.nodes[node].stp
    if s.mode in ("mstp", "pvst") and isinstance(vid, int):
        for inst in s.instances:
            if vid in inst.vlans:
                return inst.priority
    return s.priority


def _solve(edges, stp_nodes, bid, cost_over=None, port_prio=None):
    """Spanning tree over `edges`: (roots, root_of, ids of the tree links, blocked ports, root ports).

    `cost_over` maps (node, port) to a path cost that replaces the speed-based default when a frame enters `node` through `port`.
    `port_prio` maps (node, port) to a port priority (default 128): between equal-cost parallel links the one whose port on the upstream bridge has the lower number wins."""
    cost_over = cost_over or {}
    port_prio = port_prio or {}
    root_ports = {}
    adj = defaultdict(list)
    for e in edges:
        if e.a in stp_nodes and e.b in stp_nodes:
            adj[e.a].append((e.b, e))
            adj[e.b].append((e.a, e))
    seen, root_of, roots, tree = set(), {}, [], set()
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
        roots.append(root)
        dist = {root: 0}
        pq = [(0, bid(root), 0, (), root, None)]
        best = {}
        done = set()
        while pq:
            d, _, _, _, n, via = heapq.heappop(pq)
            if n in done:
                continue
            done.add(n)
            root_of[n] = root
            if via is not None:
                tree.add(via.link_ids)
                root_ports[n] = via.a_port if via.a == n else via.b_port
            for m, e in sorted(adj[n], key=lambda t: (t[0], t[1].link_ids)):
                nd = d + cost_over.get((m, e.a_port if e.a == m else e.b_port), e.cost)
                key = (nd, bid(n), port_prio.get((n, e.a_port if e.a == n else e.b_port), 128), e.link_ids)
                if m not in done and (m not in best or key < best[m][2]):
                    dist[m] = nd
                    best[m] = (n, e, key)
                    heapq.heappush(pq, (*key, m, e))
    blocked = []
    for e in edges:
        if e.a in stp_nodes and e.b in stp_nodes and e.link_ids not in tree:
            loser = max((e.a, e.b), key=bid)
            blocked.append((list(e.link_ids), loser, e.a_port if loser == e.a else e.b_port))
    return roots, root_of, tree, blocked, root_ports


def run_stp(net: Net, failed_nodes=frozenset(), failed_links=frozenset()) -> StpResult:
    edges = [e for e in bridge_edges(net, failed_nodes, failed_links)]
    stp_nodes = {n for n in net.nodes if net.nodes[n].stp.enabled and net.bridging(n)}
    order = sorted(stp_nodes)
    cost_over = {(n, port): c for n in stp_nodes for port, c in net.nodes[n].stp.port_cost.items()}
    port_prio = {(n, port): c for n in stp_nodes for port, c in net.nodes[n].stp.port_priority.items()}
    all_vids = sorted({v for e in edges for v in e.vids}, key=str)
    # VLANs whose bridges all have the same priorities share one tree; without instances that is every VLAN
    groups: dict = defaultdict(list)
    for v in all_vids:
        groups[tuple(bridge_priority(net, n, v) for n in order)].append(v)
    insts, member = [], defaultdict(int)
    blocked_in = defaultdict(int)
    group_blocked = {}
    for vec, vids in groups.items():
        prio = dict(zip(order, vec))
        gv = set(vids)
        ge = [e for e in edges if e.vids & gv]
        roots, root_of, tree, blocked, rports = _solve(ge, stp_nodes, lambda n, prio=prio: (prio[n], n), cost_over, port_prio)
        bset = {tuple(b[0]) for b in blocked}
        for e in ge:
            member[e.link_ids] += 1
            if e.link_ids in bset:
                blocked_in[e.link_ids] += 1
        for v in vids:
            group_blocked[v] = bset
        insts.append(StpInstanceResult(vids, roots, root_of, blocked, [e for e in ge if e.link_ids not in bset], rports))
    if not insts:                      # no bridged links at all: still report the bridges that exist
        prio = {n: net.nodes[n].stp.priority for n in order}
        roots, root_of, _t, _b, _r = _solve([], stp_nodes, lambda n: (prio[n], n))
        insts.append(StpInstanceResult([], roots, root_of, [], [], {}))
    blocked, seen_b = [], set()
    for inst in insts:
        for ids, node, port in inst.blocked:
            if blocked_in[tuple(ids)] == member[tuple(ids)] and tuple(ids) not in seen_b:
                seen_b.add(tuple(ids))
                blocked.append((ids, node, port))
    roots_all = []
    for inst in insts:
        for r in inst.roots:
            if r not in roots_all:
                roots_all.append(r)
    # VLAN partition check: does blocking cut a VLAN that has no other path?
    partitioned = []
    for v in all_vids:
        ev = [e for e in edges if v in e.vids]
        nodes = {x for e in ev for x in (e.a, e.b)}
        before = _components(ev, nodes)
        after = _components([e for e in ev if e.link_ids not in group_blocked[v]], nodes)
        if after > before:
            partitioned.append((v, f"STP blocks the only VLAN {v} path between some bridges ({before} -> {after} islands); "
                                   "use MSTP/PVST or carry VLAN %s on the tree links" % v))
    fwd, seen_f = [], set()
    for e in edges:
        if blocked_in[e.link_ids] < member[e.link_ids] or member[e.link_ids] == 0:
            if e.link_ids not in seen_f:
                seen_f.add(e.link_ids)
                fwd.append(e)
    return StpResult(dict(enumerate(roots_all)), insts[0].root_of, blocked, partitioned, fwd, insts)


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
