"""Latency and bandwidth along a traced path.

Each cable may carry ``latency_ms`` (one way) and ``bandwidth_mbps``. For a path (a list of node names) this finds the
cable between every pair of neighbours and sums the delay and picks the narrowest link. Where two live cables join the
same pair of nodes (a LAG or a redundant pair) the faster one is used for latency and the widest for bandwidth. A
cable with no figure counts as 0 ms and is left out of the bottleneck search, and the report says so.
"""
from __future__ import annotations


def hops(net, path, failed_links=frozenset(), failed_nodes=frozenset()):
    out = []
    for a, b in zip(path, path[1:]):
        cands = [li for li in net.links
                 if {li.a_node, li.b_node} == {a, b} and net.link_alive(li, failed_nodes, failed_links)]
        lat = [li.link.latency_ms for li in cands if li.link.latency_ms is not None]
        bw = [li.link.bandwidth_mbps for li in cands if li.link.bandwidth_mbps is not None]
        out.append({"from": a, "to": b, "links": [li.id for li in cands],
                    "latency_ms": min(lat) if lat else None, "bandwidth_mbps": max(bw) if bw else None})
    return out


def measure(net, path, failed_links=frozenset(), failed_nodes=frozenset()) -> dict:
    hs = hops(net, path, failed_links, failed_nodes)
    one_way = round(sum(h["latency_ms"] or 0 for h in hs), 3)
    known = [h for h in hs if h["bandwidth_mbps"] is not None]
    bott = min(known, key=lambda h: h["bandwidth_mbps"]) if known else None
    return {"hops": hs, "one_way_ms": one_way, "rtt_ms": round(one_way * 2, 3),
            "bottleneck_mbps": bott["bandwidth_mbps"] if bott else None,
            "bottleneck": f"{bott['from']}-{bott['to']}" if bott else None,
            "unmeasured": [f"{h['from']}-{h['to']}" for h in hs if h["latency_ms"] is None]}


def render(m) -> str:
    lines = [f"latency  {m['one_way_ms']:g} ms one way, {m['rtt_ms']:g} ms round trip (reply assumed to use the same cables)"]
    if m["bottleneck_mbps"] is not None:
        lines.append(f"bandwidth  {m['bottleneck_mbps']:g} Mbit/s, limited by {m['bottleneck']}")
    else:
        lines.append("bandwidth  unknown (no link on the path sets bandwidth_mbps)")
    if m["unmeasured"]:
        lines.append("no latency set on: " + ", ".join(m["unmeasured"]) + " (counted as 0 ms)")
    return "\n".join(lines)


def auto_ospf_cost(topo, node, iface):
    """OSPF cost from the link's bandwidth when the router has a reference bandwidth, else None. `iface` may be a subinterface (parent's link is used)."""
    n = next((x for x in topo.nodes if x.name == node), None)
    if n is None or not n.ospf or n.ospf.reference_bandwidth_mbps is None:
        return None
    for name in (iface, iface.rsplit(".", 1)[0]):
        for l in topo.links:
            if node + ":" + name in (l.a, l.b) and l.bandwidth_mbps:
                return max(1, round(n.ospf.reference_bandwidth_mbps / l.bandwidth_mbps))
    return None


def ospf_iface(node, iface):
    """(network type, DR priority) of an interface of `node` (a Node object): an SVI is `svi<vlan>`, a subinterface uses its parent's settings."""
    if iface.startswith("svi") and iface[3:].isdigit():
        s = next((x for x in node.svis if x.vlan == int(iface[3:])), None)
    else:
        s = next((x for x in node.interfaces if x.name == iface or x.name == iface.rsplit(".", 1)[0]), None)
    return (s.ospf_network, s.ospf_priority) if s is not None else ("broadcast", 1)


def ospf_cost(topo, node, iface, obj):
    """Effective cost of an interface object: what the user set, else the auto-cost, else 10."""
    if obj is None:
        return 10
    if "ospf_cost" in obj.model_fields_set:
        return obj.ospf_cost
    a = auto_ospf_cost(topo, node, iface)
    return a if a is not None else obj.ospf_cost
def sla_problem(net, st, intent, verdict):
    """Why a reachable intent's path misses its latency or bandwidth target, or None. Only links with a figure count: unset is not a failure."""
    if intent.expect != "reachable" or not verdict.ok or not verdict.path:
        return None
    if intent.max_rtt_ms is None and intent.min_bandwidth_mbps is None:
        return None
    m = measure(net, verdict.path, st.failed_links, st.failed_nodes)
    if intent.max_rtt_ms is not None and m["rtt_ms"] > intent.max_rtt_ms:
        return f"round trip {m['rtt_ms']:g} ms is above the {intent.max_rtt_ms:g} ms limit"
    if intent.min_bandwidth_mbps is not None and m["bottleneck_mbps"] is not None and m["bottleneck_mbps"] < intent.min_bandwidth_mbps:
        return f"bottleneck {m['bottleneck']} is {m['bottleneck_mbps']:g} Mbit/s, below the {intent.min_bandwidth_mbps:g} Mbit/s needed"
    return None
