"""Generate a complete NATIVE configuration for each router / firewall / switch node of a topology (switches: see switchcfg.py).

    topolab config topology.yaml --node pf-main            # one node, vendor from the node's kind/model
    topolab config topology.yaml -o out/                   # every router/firewall/bng, one file each

Targets (what the text is written for):
  * VyOS 1.4 (sagitta)  `set ...` commands, paste in configure mode, then commit/save
  * RouterOS 7          terminal commands (`/ip address add ...`)
  * pfSense / OPNsense  a numbered GUI checklist with the exact values (their config is an XML export, which we do NOT forge)
  * Linux               iproute2 + nftables script, a keepalived snippet for VIPs and an FRR snippet for OSPF

Everything is derived from the topology (addresses, VLAN sub-interfaces, LAGs, VIPs, static/default routes, OSPF, NAT, ACL).
It is **text generation only**: nothing here logs in to a device, and the output has never been loaded onto real
hardware or a real VM; read it before you paste it. Interface names in a topology are logical, so physical ports are
mapped to the vendor's names (eth0.., ether1..) and the mapping is printed at the top; override it with `ifmap`.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from typing import Optional

from .model import Node, Topology

CONFIG_ROLES = ("router", "firewall", "bng", "switch")
VENDORS = ("vyos", "routeros", "pfsense", "linux", "ovs", "cisco")


def vendor_of(node: Node) -> str:
    k, m = (node.kind or ""), (node.model or "").lower()
    if k in ("pfsense", "opnsense") or "netgate" in m or "opnsense" in m or "pfsense" in m:
        return "pfsense"
    if k == "routeros" or "mikrotik" in m:
        return "routeros"
    if k == "vyos":
        return "vyos"
    return "linux"          # linux, frr, ovs, generic: the most portable text


@dataclass
class Config:
    node: str
    vendor: str
    sections: list = field(default_factory=list)     # (title, [lines])
    notes: list = field(default_factory=list)
    mapping: dict = field(default_factory=dict)      # topology name -> device name

    def text(self) -> str:
        c = "" if self.vendor == "pfsense" else "# "
        out = [f"{c}topolab native config for {self.node} ({self.vendor}). Generated, NOT tested on a real device: review before applying."]
        if self.mapping:
            diff = ", ".join(f"{a}->{b}" for a, b in self.mapping.items() if a != b)
            if diff:
                out.append(f"{c}interface mapping (topology -> device): {diff}")
        for n in self.notes:
            out.append(f"{c}NOTE: {n}")
        k = 0
        for title, lines in self.sections:
            if not lines:
                continue
            k += 1
            out.append("")
            out.append(f"{c}--- {title}" if c else f"== Part {k}: {title}")
            out.extend(lines)
        return "\n".join(out) + "\n"


@dataclass
class L3:
    name: str                      # topology name, e.g. "lagg0.21"
    parent: str
    vlan: Optional[int]
    addrs: list
    vips: list
    mtu: int = 1500
    desc: Optional[str] = None
    shutdown: bool = False
    loop: bool = False             # a loopback interface


def _vrid(vip: str) -> int:
    """Same on every member of the pair (derived from the shared address), 1..255."""
    return int(ipaddress.ip_address(vip)) % 255 or 1


def _plen(vip: str, addrs: list, notes: list) -> int:
    for a in addrs:
        n = ipaddress.ip_interface(a).network
        if ipaddress.ip_address(vip) in n:
            return n.prefixlen
    notes.append(f"VIP {vip} is not inside any address of its interface; /32 assumed")
    return 32


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", s)


class _Ctx:
    def __init__(self, topo: Topology, node: Node, vendor: str, ifmap: Optional[dict]):
        self.topo, self.node, self.vendor = topo, node, vendor
        self.notes: list = []
        self.l3: list[L3] = []
        self.lags = {i.name: i for i in node.interfaces if i.type == "lag"}
        self.members: dict = {}
        for i in node.interfaces:
            if i.type == "physical" and i.lag:
                self.members.setdefault(i.lag, []).append(i.name)
        self.map = self._build_map(ifmap or {})
        for i in node.interfaces:
            if i.lag:
                continue
            if i.mode != "routed":
                self.notes.append(f"{i.name} is a bridged ({i.mode}) port: bridge/VLAN setup is not generated here (this tool covers L3 devices)")
                continue
            if i.addresses or i.vips or i.type == "lag":
                self.l3.append(L3(i.name, i.name, None, i.addresses, i.vips, i.mtu, i.description, i.shutdown, i.type == "loopback"))
            for s in i.subinterfaces:
                self.l3.append(L3(f"{i.name}.{s.vlan}", i.name, s.vlan, s.addresses, s.vips, i.mtu, s.description, i.shutdown))
        hg = next((g for g in topo.ha_groups if node.name in g.members), None)
        self.ha = hg
        self.idx = hg.members.index(node.name) if hg else 0
        self.prio = max(50, 200 - 50 * self.idx) if hg else 100
        if hg and hg.protocol == "carp" and vendor in ("vyos", "routeros", "linux"):
            self.notes.append(f"HA group {hg.name} is CARP in the topology; {vendor} has no CARP, so VRRP is generated (both members of a pair must use the same protocol)")

    # -- naming ----------------------------------------------------------------
    def _build_map(self, user: dict) -> dict:
        m = dict(user)
        if self.vendor in ("vyos", "routeros"):
            used = set(m.values())
            pat, tmpl = (r"^eth\d+$", "eth{}") if self.vendor == "vyos" else (r"^(ether|sfp|sfp-sfpplus|qsfp|qsfpplus|combo)\d*$", "ether{}")
            k = 0
            for i in self.node.interfaces:
                if i.type != "physical" or i.name in m:
                    continue
                if re.match(pat, i.name):
                    m[i.name] = i.name
                    used.add(i.name)
            for i in self.node.interfaces:
                if i.type != "physical" or i.name in m:
                    continue
                while tmpl.format(k + (1 if self.vendor == "routeros" else 0)) in used:
                    k += 1
                m[i.name] = tmpl.format(k + (1 if self.vendor == "routeros" else 0))
                used.add(m[i.name])
            if self.vendor == "vyos":
                used = {v for v in m.values()}
                n = 0
                for name, i in self.lags.items():
                    if name in m:
                        continue
                    if re.match(r"^bond\d+$", name):
                        m[name] = name
                        continue
                    while f"bond{n}" in used:
                        n += 1
                    m[name] = f"bond{n}"
                    used.add(m[name])
        loops = [i.name for i in self.node.interfaces if i.type == "loopback"]
        for k, name in enumerate(loops):                    # the first loopback is the device's own `lo`; more are dummy interfaces
            if name in m:
                continue
            if self.vendor == "vyos":
                m[name] = "lo" if k == 0 else f"dum{k - 1}"
            elif self.vendor == "linux":
                m[name] = "lo" if k == 0 else name
        return m

    def rn(self, name: str) -> str:
        """device name of a topology interface name (sub-interfaces: parent.vid)."""
        if "." in name and name.rsplit(".", 1)[1].isdigit() and name not in self.map:
            p, v = name.rsplit(".", 1)
            return f"{self.map.get(p, p)}.{v}"
        return self.map.get(name, name)

    def is_lag(self, name: str) -> bool:
        return name in self.lags

    def networks(self) -> list:
        out = []
        for x in self.l3:
            for a in x.addrs:
                n = str(ipaddress.ip_interface(a).network)
                if n not in out:
                    out.append(n)
        return out


# ---------------------------------------------------------------------------- helpers shared by the generators
@dataclass
class FlatRule:
    """One firewall rule after zones are expanded: a single in/out interface (or None) so every vendor can print it the same way."""
    action: str
    src: str = "any"
    dst: str = "any"
    proto: Optional[str] = None
    port: Optional[int] = None
    comment: Optional[str] = None
    log: bool = False
    in_if: Optional[str] = None
    out_if: Optional[str] = None


def _fw_rules(n) -> list:
    """The forward policy as one ordered list, in the order the simulator decides it: zone rules (first match decides), the default drop between
    zones and any intra-zone drop, then the plain acl. A zone rule that permits is final, like the simulation: it skips the acl."""
    z = {x.name: list(x.interfaces) for x in n.zones}
    out = []
    for r in n.zone_policy:
        if r.from_ not in z or r.to not in z or r.from_ == r.to:
            continue
        for i in z[r.from_]:
            for o in z[r.to]:
                out.append(FlatRule(r.action, r.src, r.dst, r.proto, r.port, r.comment or f"zone {r.from_} to {r.to}", r.log, i, o))
    if n.zone_default == "deny":
        for a in z:
            for b in z:
                if a != b:
                    out += [FlatRule("deny", comment=f"zone {a} to {b}: default deny", in_if=i, out_if=o) for i in z[a] for o in z[b]]
    if n.intra_zone == "deny":
        for a, ifs in z.items():
            out += [FlatRule("deny", comment=f"inside zone {a}", in_if=i, out_if=o) for i in ifs for o in ifs if i != o]
    out += [FlatRule(r.action, r.src, r.dst, r.proto, r.port, r.comment, r.log, r.in_if, r.out_if) for r in n.acl]
    return out


def _acl_fields(r):
    """(action, src, dst, proto, port) with None for 'any'."""
    return r.action, None if r.src == "any" else r.src, None if r.dst == "any" else r.dst, r.proto, (r.port if r.proto in ("tcp", "udp") else None)


def _rule_families(r) -> set:
    """Address families a firewall rule can match: its src/dst decide; `any` on both sides means both. A rule that mixes IPv4 and IPv6 matches nothing."""
    fs = {ipaddress.ip_network(v, strict=False).version for v in (r.src, r.dst) if v != "any"}
    return {4, 6} if not fs else fs if len(fs) == 1 else set()


def _rules_fam(n, fam: int) -> list:
    return [r for r in _fw_rules(n) if fam in _rule_families(r)]


def _has_v6(n) -> bool:
    for i in n.interfaces:
        if any(ipaddress.ip_interface(a).version == 6 for a in list(i.addresses) + [x for s in i.subinterfaces for x in s.addresses]):
            return True
    return any(ipaddress.ip_interface(a).version == 6 for s in n.svis for a in s.addresses) or any(_rule_families(r) == {6} for r in _fw_rules(n))


def _nat_plan(n):
    """IPv4 NAT as ordered rows (kind, interface, src, dst): the exemptions of each interface first, then its masquerade (one row per source prefix)."""
    rows, skipped = [], 0
    v4 = lambda x: x is None or x == "any" or ipaddress.ip_network(x, strict=False).version == 4
    for nm in n.nat:
        for e in n.nat_exempt:
            if v4(e.src) and v4(e.dst):
                rows.append(("exempt", nm, None if e.src == "any" else e.src, None if e.dst == "any" else e.dst))
            else:
                skipped += 1
        srcs = n.nat_sources.get(nm)
        if srcs:
            keep = [x for x in srcs if v4(x)]
            skipped += len(srcs) - len(keep)
            rows += [("masq", nm, x, None) for x in keep]
        else:
            rows.append(("masq", nm, None, None))
    return rows, skipped


def _nat_notes(cx):
    n = cx.node
    if n.nat and _nat_plan(n)[1]:
        cx.notes.append("NAT: IPv6 prefixes in nat_sources / nat_exempt are left out: masquerade here is IPv4 only (IPv6 normally needs no NAT)")


def _local_rules(n, fam: int = 4) -> list:
    """The local (input) policy for one address family as (what, proto, port, src, comment): replies, ping, the routing/HA protocols this node runs,
    then management_allow. A rule whose source is an address of the other family is left out; `any` applies to both."""
    def keep(src):
        return src is None or ipaddress.ip_network(src, strict=False).version == fam
    out = [("established", None, None, None, "replies"), ("icmp", "icmp" if fam == 4 else "icmpv6", None, None, "ping" if fam == 4 else "ping and neighbour discovery")]
    if fam == 4 and n.ospf and n.ospf.enabled:
        out.append(("ospf", "ospf", None, None, "OSPF"))
    if n.bgp and n.bgp.enabled:
        out += [("bgp", "tcp", 179, nb.peer, f"BGP {nb.peer}") for nb in n.bgp.neighbors if keep(nb.peer)]
    if fam == 4 and n.ha_group:
        out.append(("vrrp", "vrrp", None, None, "VRRP"))
    out += [("mgmt", m.proto, m.port, None if m.src == "any" else m.src, m.comment or f"management {m.proto}/{m.port}") for m in n.management_allow
            if keep(None if m.src == "any" else m.src)]
    return out


def _redis_filter_frr(name, deny, tags=(), set_tag=None):
    ln = [f"ip prefix-list {name} seq {5 * (i + 1)} deny {x} le 32" for i, x in enumerate(deny)]
    ln += [f"ip prefix-list {name} seq 999 permit 0.0.0.0/0 le 32"]
    ln += [f"route-map {name} deny {5 + i}\n match tag {t}" for i, t in enumerate(tags)]
    ln += [f"route-map {name} permit 10", f" match ip address prefix-list {name}"]
    if set_tag is not None:
        ln.append(f" set tag {set_tag}")
    return ln


def _redis_filter_vyos(name, deny, tags=(), set_tag=None):
    ln = []
    for i, x in enumerate(deny):
        r = 10 * (i + 1)
        ln += [f"set policy prefix-list {name} rule {r} action deny", f"set policy prefix-list {name} rule {r} prefix {x}", f"set policy prefix-list {name} rule {r} le 32"]
    ln += [f"set policy prefix-list {name} rule 999 action permit", f"set policy prefix-list {name} rule 999 prefix 0.0.0.0/0",
           f"set policy prefix-list {name} rule 999 le 32"]
    for i, t in enumerate(tags):
        ln += [f"set policy route-map {name} rule {1 + i} action deny", f"set policy route-map {name} rule {1 + i} match tag {t}"]
    ln += [f"set policy route-map {name} rule 10 action permit",
           f"set policy route-map {name} rule 10 match ip address prefix-list {name}"]
    if set_tag is not None:
        ln.append(f"set policy route-map {name} rule 10 set tag {set_tag}")
    return ln


def _area_of(n, prefix):
    """OSPF area of a network on node n: the first `areas` entry containing it, else the node's default area."""
    p = ipaddress.ip_network(prefix, strict=False)
    for a in n.ospf.areas:
        if any(p.version == q.version and p.subnet_of(q) for q in (ipaddress.ip_network(x, strict=False) for x in a.networks)):
            return a.id
    return n.ospf.area


def _stub_areas(n):
    return [a for a in n.ospf.stub_areas]


def _dotted(area):
    return str(ipaddress.IPv4Address(int(area)))


def _ospf_notes(cx, native):
    o = cx.node.ospf
    if o.auth_key:
        cx.notes.append("OSPF auth_key is written into the config in clear text (key id 1, MD5): keep real keys out of version control and replace this one")
    if not native and (o.no_summary_areas or o.nssa_translator != "candidate"):
        cx.notes.append("OSPF no_summary_areas and nssa_translator: not generated for this platform; set the area to totally stubby (no-summary) and the NSSA translator role "
                        "(always / candidate / never) in its OSPF area settings")


def _ospf_costs(cx):
    from .pathmetrics import ospf_cost
    """(device interface name, network, cost) for every L3 interface whose OSPF cost is not the default 10."""
    out = []
    by = {i.name: i for i in cx.node.interfaces}
    for x in cx.l3:
        c = ospf_cost(cx.topo, cx.node.name, x.parent, by.get(x.parent))
        if c != 10 and x.addrs:
            out.append((cx.rn(x.name), str(ipaddress.ip_interface(x.addrs[0]).network), c))
    return out


def _bgp_plists(b):
    """(name, prefixes, direction) for every neighbour filter: 'IN-<peer>' / 'OUT-<peer>'."""
    out = []
    for nb in b.neighbors:
        tag = nb.peer.replace(".", "_")
        if nb.import_deny:
            out.append((f"IN-{tag}", nb.import_deny, nb, "in"))
        if nb.export_deny:
            out.append((f"OUT-{tag}", nb.export_deny, nb, "out"))
    return out


_WELL_KNOWN = {"no-export": "65535:65281", "no-advertise": "65535:65282"}


def _is_large(c):
    return c.count(":") == 2


def _vyos_deny_lists(ln, tag, comms, kind, rm):
    """VyOS: one community-list (or large-community-list) per denied community and a deny rule for each, ahead of the permit rule 10 of route-map `rm`."""
    for k, c in enumerate(comms, 1):
        lg = "large-" if _is_large(c) else ""
        ln += [f"set policy {lg}community-list DC{kind}-{tag}-{k} rule 10 action permit", f"set policy {lg}community-list DC{kind}-{tag}-{k} rule 10 regex '{_WELL_KNOWN.get(c, c)}'",
               f"set policy route-map {rm} rule {k} action deny", f"set policy route-map {rm} rule {k} match {lg}community {lg}community-list DC{kind}-{tag}-{k}"]


def _frr_deny_lists(ln, tag, comms, kind, rm):
    for k, c in enumerate(comms, 1):
        lg = "large-" if _is_large(c) else ""
        ln += [f"bgp {lg}community-list standard DC{kind}-{tag}-{k} permit {c}", f"route-map {rm} deny {k}", f" match {lg}community DC{kind}-{tag}-{k}"]


def _bgp_notes(cx, b):
    if b.community_prepend:
        cx.notes.append("BGP community_prepend " + ", ".join(f"{c} x{n}" for c, n in sorted(b.community_prepend.items()))
                        + ": not generated. Add an outbound route-map that matches the community and sets as-path prepend, and attach it to the eBGP neighbours")
    if b.accept_blackhole:
        cx.notes.append("BGP accept_blackhole (65535:666): not generated. Match the community on routes received, set their next hop to a blackhole address "
                        "and add a static blackhole route for that address (RFC 7999), or install the matched prefixes as blackhole routes")
    if any(nb.as_override or nb.local_as for nb in b.neighbors):
        cx.notes.append("BGP as_override and local_as: VyOS and FRR get them (as-override, local-as [no-prepend] [replace-as]); RouterOS 7: use the connection's "
                        "output.as-override / local.role options or an `append-path`/`set-bgp-prepend-path` filter by hand; pfSense: set them in the FRR package")
    if any(nb.remove_private_as or nb.allow_as_in or nb.import_deny_communities or nb.export_deny_communities or nb.community_scrub for nb in b.neighbors):
        cx.notes.append("BGP remove_private_as, allow_as_in, community deny lists and community_scrub: VyOS and FRR get them; RouterOS 7: use the "
                        "connection's remove-private-as / input.allow-as-in options and a routing filter for communities; pfSense: set them in the FRR package")
    if b.community_local_pref:
        cx.notes.append("BGP community_local_pref: generated for VyOS only; elsewhere match the community in an inbound route map and set local-preference")
    if b.aggregates:
        cx.notes.append("BGP aggregates " + ", ".join(a.prefix + (" (summary-only)" if a.summary_only else "") for a in b.aggregates)
                        + ": generated for VyOS only; configure aggregate-address on the other platforms (RouterOS 7: a /routing bgp network entry with synchronize=no plus a blackhole route)")
    if any(nb.bfd for nb in b.neighbors):
        cx.notes.append("BGP bfd: VyOS and FRR get a BFD profile and `bfd profile`; RouterOS 7: add /routing bfd configuration and set use-bfd=yes on the connection by hand")
    cx.notes.append("BGP: only eBGP is modelled. 'relationship' (customer/provider/peer) has no one-line native equivalent: "
                    "implement it with communities or as-path filters on your platform")
    if b.maximum_paths > 1:
        cx.notes.append(f"BGP: maximum_paths {b.maximum_paths}: VyOS and FRR get maximum-paths; on RouterOS 7 enable ECMP for BGP routes by hand; "
                        "pfSense/OPNsense FRR: set 'Maximum paths' in the BGP settings")
    bits = []
    if any(nb.weight for nb in b.neighbors):
        bits.append("weight (VyOS: route-map set weight; FRR: neighbor weight; RouterOS has no weight: use local-pref)")
    if any(nb.max_prefix for nb in b.neighbors):
        bits.append("max_prefix (VyOS/FRR: maximum-prefix; RouterOS 7: input.limit-process-routes-ipv4)")
    if b.always_compare_med:
        bits.append("always_compare_med (VyOS/FRR: always-compare-med; RouterOS: not available)")
    if (b.ebgp_distance, b.ibgp_distance) != (20, 200):
        bits.append(f"distance eBGP {b.ebgp_distance} / iBGP {b.ibgp_distance} (VyOS/FRR: distance bgp; RouterOS: distance on the BGP connection)")
    if any(a.as_set for a in b.aggregates):
        bits.append("aggregate as-set (VyOS/FRR: aggregate-address ... as-set; RouterOS: no equivalent)")
    if bits:
        cx.notes.append("BGP settings set in this topology: " + "; ".join(bits))
    if any(nb.route_reflector_client for nb in b.neighbors):
        cx.notes.append("BGP: route_reflector_client is set on " + ", ".join(nb.peer for nb in b.neighbors if nb.route_reflector_client)
                        + ". RouterOS 7: set the connection's route reflection option for these peers by hand (not generated)")
    if any(nb.remote_as == b.asn and not nb.update_source for nb in b.neighbors):
        cx.notes.append("BGP: iBGP sessions without update_source use next-hop-self and direct addresses, as modelled. Real networks usually peer iBGP between loopbacks "
                        "(set update_source on both ends and advertise the loopbacks in the IGP)")


def _ospf_ifaces(cx) -> dict:
    """device name -> OSPF settings that differ from the defaults, for every routed interface that is in OSPF: cost, hello, dead, bfd."""
    n = cx.node
    nets = {ipaddress.ip_network(p, strict=False) for p in (n.ospf.networks or cx.networks())}
    costs = {d: c for d, _net, c in _ospf_costs(cx)}
    out = {}
    for x in cx.l3:
        if x.loop or not x.addrs:
            continue
        if not any(ipaddress.ip_interface(a).network.subnet_of(q) for a in x.addrs for q in nets if q.version == ipaddress.ip_interface(a).version):
            continue
        d = cx.rn(x.name)
        s = {}
        if d in costs:
            s["cost"] = costs[d]
        if n.ospf.hello_interval != 10:
            s["hello"] = n.ospf.hello_interval
        if n.ospf.dead_interval != 40:
            s["dead"] = n.ospf.dead_interval
        if n.ospf.auth_key:
            s["auth"] = n.ospf.auth_key
        if n.ospf.bfd:
            s["bfd"] = True
        from .pathmetrics import ospf_iface
        kind, prio = ospf_iface(n, x.parent)
        if kind != "broadcast":
            s["network"] = kind
        if prio != 1:
            s["priority"] = prio
        if s:
            out[d] = s
    return out


def _uses_bfd(n) -> bool:
    return bool((n.ospf and n.ospf.enabled and n.ospf.bfd) or (n.bgp and n.bgp.enabled and any(nb.bfd for nb in n.bgp.neighbors)))


def _router_id(cx: _Ctx) -> Optional[str]:
    if cx.node.ospf and cx.node.ospf.router_id:
        return cx.node.ospf.router_id
    for x in sorted(cx.l3, key=lambda y: not y.loop):
        if x.addrs:
            return str(ipaddress.ip_interface(x.addrs[0]).ip)
    return None


# ---------------------------------------------------------------------------- VyOS 1.4
def _vyos(cx: _Ctx) -> Config:
    n = cx.node
    cfg = Config(n.name, "vyos", mapping=dict(cx.map))
    cfg.notes = cx.notes
    S = lambda title, lines: cfg.sections.append((title, lines))
    S("system", [f"set system host-name {_safe(n.name)}"])
    ln = []
    for name, lag in cx.lags.items():
        b = cx.map[name]
        mode = {"lacp": "802.3ad", "active-backup": "active-backup", "static": "xor-hash"}[lag.lag_mode]
        ln.append(f"set interfaces bonding {b} mode {mode}")
        if lag.lag_mode == "lacp":
            ln.append(f"set interfaces bonding {b} hash-policy layer2+3")
            if lag.lacp_rate == "fast":
                ln.append(f"set interfaces bonding {b} lacp-rate fast")
        for m in cx.members.get(name, []):
            ln.append(f"set interfaces ethernet {cx.map[m]} bond-group {b}")
    S("link aggregation", ln)
    ln = []
    for x in cx.l3:
        par = cx.map.get(x.parent, x.parent)
        kind = ("loopback" if par == "lo" else "dummy") if x.loop else "bonding" if cx.is_lag(x.parent) else "ethernet"
        base = f"set interfaces {kind} {par}" + (f" vif {x.vlan}" if x.vlan else "")
        if x.desc:
            ln.append(f"{base} description '{x.desc}'")
        for a in x.addrs:
            ln.append(f"{base} address {a}")
        if x.mtu != 1500 and not x.vlan:
            ln.append(f"{base} mtu {x.mtu}")
        if x.shutdown:
            ln.append(f"{base} disable")
        if not x.addrs and not x.vips:
            ln.append(base)
    S("interfaces and VLAN sub-interfaces", ln)
    ln = []
    for x in cx.l3:
        for v in x.vips:
            vr = _vrid(v)
            g = f"set high-availability vrrp group {_safe(cx.rn(x.name))}_{vr}"
            ln += [f"{g} vrid {vr}", f"{g} interface {cx.rn(x.name)}", f"{g} address {v}/{_plen(v, x.addrs, cx.notes)}", f"{g} priority {cx.prio}"]
            if cx.ha and cx.ha.advert_interval_ms != 1000:
                ln.append(f"{g} advertise-interval {max(1, -(-cx.ha.advert_interval_ms // 1000))}")
                if cx.ha.advert_interval_ms % 1000:
                    cx.notes.append(f"HA group {cx.ha.name}: advert_interval_ms {cx.ha.advert_interval_ms} is rounded up to whole seconds here; sub-second VRRP needs VRRPv3 centisecond timers")
    S("shared (virtual) addresses via VRRP", ln)
    ln = []
    for r in n.routes:
        dist = f" distance {r.distance if r.distance != 1 else r.metric}" if (r.distance != 1 or r.metric) else ""
        ln.append(f"set protocols static route {r.prefix} blackhole{dist}" if r.discard else f"set protocols static route {r.prefix} next-hop {r.via}{dist}")
        if r.tag is not None:
            ln.append(f"set protocols static route {r.prefix} tag {r.tag}")
        if r.monitor:
            cx.notes.append(f"route {r.prefix} via {r.via}: monitor {r.monitor} (gateway failover) has no plain static-route equivalent in VyOS; use `set load-balancing wan` health checks")
    if n.gateway and not any(r.prefix in ("0.0.0.0/0", "::/0") for r in n.routes):
        ln.append(f"set protocols static route{'6' if ':' in n.gateway else ''} {'::/0' if ':' in n.gateway else '0.0.0.0/0'} next-hop {n.gateway}")
    if n.gateway6 and not any(r.prefix == "::/0" for r in n.routes):
        ln.append(f"set protocols static route6 ::/0 next-hop {n.gateway6}")
    S("static and default routes", ln)
    if _uses_bfd(n):
        S("BFD profile", [f"set protocols bfd profile topolab interval receive {n.bfd.interval_ms}", f"set protocols bfd profile topolab interval transmit {n.bfd.interval_ms}",
                          f"set protocols bfd profile topolab multiplier {n.bfd.multiplier}"])
    if n.ospf and n.ospf.enabled:
        _ospf_notes(cx, True)
        ln = [f"set protocols ospf area {_area_of(n, p)} network {p}" for p in (n.ospf.networks or cx.networks())]
        ln += [f"set protocols ospf area {a} area-type stub" + (" no-summary" if a in n.ospf.no_summary_areas else "") for a in _stub_areas(n)]
        ln += [f"set protocols ospf area {a} area-type nssa" + (" no-summary" if a in n.ospf.no_summary_areas else "") for a in n.ospf.nssa_areas]
        if n.ospf.nssa_translator != "candidate":
            ln += [f"set protocols ospf area {a} area-type nssa translate {n.ospf.nssa_translator}" for a in n.ospf.nssa_areas]
        if n.ospf.nssa_default_originate and n.ospf.nssa_areas:
            cx.notes.append("nssa_default_originate: VyOS has no per-area default-information-originate switch for an NSSA; an ABR of an NSSA sends type-7 default only if "
                            "the platform does so by default. Check `show ip ospf database nssa-external`, or originate a default with a static route and `default-information originate`")
        ln += [f"set protocols ospf area {r.area} range {r.prefix}" for r in n.ospf.ranges]
        if n.ospf.summary_address:
            cx.notes.append("OSPF summary_address " + ", ".join(n.ospf.summary_address) + ": not generated for VyOS (the command differs between releases); on the FRR underneath it is "
                            "`summary-address <prefix>` in `router ospf`, so add it with `vtysh` or check the VyOS documentation for your version")
        ln += [f"set protocols ospf passive-interface {cx.rn(x)}" for x in n.ospf.passive_interfaces]
        rid = _router_id(cx)
        if rid:
            ln.append(f"set protocols ospf parameters router-id {rid}")
        if n.ospf.default_originate:
            ln.append("set protocols ospf default-information originate")
        rm = " route-map REDIS-OSPF" if n.ospf.redistribute_deny or n.ospf.redistribute_deny_tags or n.ospf.redistribute_tag is not None else ""
        mt = (f" metric {n.ospf.redistribute_metric}" if n.ospf.redistribute_metric != 20 else "") + (" metric-type 1" if n.ospf.redistribute_metric_type == "e1" else "")
        ln += [f"set protocols ospf redistribute {x}{mt}{rm}" for x in n.ospf.redistribute]
        if n.ospf.maximum_paths is not None:
            ln.append(f"set protocols ospf maximum-paths {n.ospf.maximum_paths}")
        if n.ospf.distance != 110:
            ln.append(f"set protocols ospf distance global {n.ospf.distance}")
        for d, s in _ospf_ifaces(cx).items():
            if "cost" in s:
                ln.append(f"set protocols ospf interface {d} cost {s['cost']}")
            if "network" in s:
                ln.append(f"set protocols ospf interface {d} network point-to-point")
            if "priority" in s:
                ln.append(f"set protocols ospf interface {d} priority {s['priority']}")
            if "hello" in s:
                ln.append(f"set protocols ospf interface {d} hello-interval {s['hello']}")
            if "dead" in s:
                ln.append(f"set protocols ospf interface {d} dead-interval {s['dead']}")
            if "auth" in s:
                ln.append(f"set protocols ospf interface {d} authentication md5 key-id 1 md5-key {s['auth']}")
            if s.get("bfd"):
                ln.append(f"set protocols ospf interface {d} bfd profile topolab")
        if n.ospf.redistribute_deny or n.ospf.redistribute_deny_tags or n.ospf.redistribute_tag is not None:
            ln += _redis_filter_vyos("REDIS-OSPF", n.ospf.redistribute_deny, n.ospf.redistribute_deny_tags, n.ospf.redistribute_tag)
    S("OSPF", ln)
    ln = []
    if n.bgp and n.bgp.enabled:
        b = n.bgp
        ln.append(f"set protocols bgp system-as {b.asn}")
        if b.maximum_paths > 1:
            ln += [f"set protocols bgp address-family ipv4-unicast maximum-paths ebgp {b.maximum_paths}",
                   f"set protocols bgp address-family ipv4-unicast maximum-paths ibgp {b.maximum_paths}"]
        rid = _router_id(cx)
        if rid:
            ln.append(f"set protocols bgp parameters router-id {rid}")
        for p in b.networks:
            ln.append(f"set protocols bgp address-family ipv4-unicast network {p}")
        ln += [f"set protocols bgp address-family {'ipv6' if ':' in a.prefix else 'ipv4'}-unicast aggregate-address {a.prefix}" + (" as-set" if a.as_set else "") + (" summary-only" if a.summary_only else "")
               for a in b.aggregates]
        rm = " route-map REDIS-BGP" if b.redistribute_deny or b.redistribute_deny_tags else ""
        if b.always_compare_med:
            ln.append("set protocols bgp parameters always-compare-med")
        if b.cluster_id:
            ln.append(f"set protocols bgp parameters cluster-id {b.cluster_id}")
        if (b.ebgp_distance, b.ibgp_distance) != (20, 200):
            ln += [f"set protocols bgp parameters distance global external {b.ebgp_distance}", f"set protocols bgp parameters distance global internal {b.ibgp_distance}"]
        ln += [f"set protocols bgp address-family ipv4-unicast redistribute {x}{rm}" for x in b.redistribute]
        if b.redistribute_deny or b.redistribute_deny_tags:
            ln += _redis_filter_vyos("REDIS-BGP", b.redistribute_deny, b.redistribute_deny_tags)
        for pl, pfx, nb, d in _bgp_plists(b):
            for i, x in enumerate(pfx):
                ln.append(f"set policy prefix-list {pl} rule {10 * (i + 1)} action deny\nset policy prefix-list {pl} rule {10 * (i + 1)} prefix {x}\nset policy prefix-list {pl} rule {10 * (i + 1)} le 32")
            ln.append(f"set policy prefix-list {pl} rule 999 action permit\nset policy prefix-list {pl} rule 999 prefix 0.0.0.0/0\nset policy prefix-list {pl} rule 999 le 32")
        for nb in b.neighbors:
            t = f"set protocols bgp neighbor {nb.peer}"
            tag = nb.peer.replace(".", "_")
            ln += [f"{t} remote-as {nb.remote_as}", f"{t} address-family ipv4-unicast"]
            if nb.update_source:
                ln.append(f"{t} update-source {cx.rn(nb.update_source)}")
            if nb.multihop:
                ln.append(f"{t} ebgp-multihop 2")
            if (b.keepalive, b.holdtime) != (60, 180):
                ln += [f"{t} timers keepalive {b.keepalive}", f"{t} timers holdtime {b.holdtime}"]
            if nb.bfd:
                ln.append(f"{t} bfd profile topolab")
            if nb.import_deny:
                ln.append(f"{t} address-family ipv4-unicast prefix-list import IN-{tag}")
            if nb.export_deny:
                ln.append(f"{t} address-family ipv4-unicast prefix-list export OUT-{tag}")
            if nb.default_originate:
                ln.append(f"{t} address-family ipv4-unicast default-originate")
            if nb.remote_as == b.asn:
                ln.append(f"{t} address-family ipv4-unicast nexthop-self")
            if nb.route_reflector_client:
                ln.append(f"{t} address-family ipv4-unicast route-reflector-client")
            if nb.remove_private_as:
                ln.append(f"{t} address-family ipv4-unicast remove-private-as")
            if nb.allow_as_in:
                ln.append(f"{t} address-family ipv4-unicast allowas-in number {nb.allow_as_in}")
            if nb.as_override:
                ln.append(f"{t} address-family ipv4-unicast as-override")
            if nb.local_as:
                ln.append(f"{t} local-as {nb.local_as}" + (" no-prepend" if nb.local_as_no_prepend else "") + (" replace-as" if nb.local_as_replace else ""))
            if nb.local_pref != 100 or nb.weight or nb.import_deny_communities:
                _vyos_deny_lists(ln, tag, nb.import_deny_communities, "I", f"LP-{tag}")
                ln += [f"set policy route-map LP-{tag} rule 10 action permit"]
                if nb.local_pref != 100:
                    ln.append(f"set policy route-map LP-{tag} rule 10 set local-preference {nb.local_pref}")
                if nb.weight:
                    ln.append(f"set policy route-map LP-{tag} rule 10 set weight {nb.weight}")
                ln.append(f"{t} address-family ipv4-unicast route-map import LP-{tag}")
            if nb.max_prefix:
                ln.append(f"{t} address-family ipv4-unicast maximum-prefix {nb.max_prefix}")
            if nb.prepend or nb.med or nb.community or nb.export_deny_communities or nb.community_scrub:
                _vyos_deny_lists(ln, tag, nb.export_deny_communities, "O", f"PP-{tag}")
                ln.append(f"set policy route-map PP-{tag} rule 10 action permit")
                std = [c for c in nb.community if not _is_large(c)]
                big = [c for c in nb.community if _is_large(c)]
                if std:
                    ln.append(f"set policy route-map PP-{tag} rule 10 set community '{' '.join(std)}'")
                if big:
                    ln.append(f"set policy route-map PP-{tag} rule 10 set large-community '{' '.join(big)}'")
                if not nb.community and nb.community_scrub:
                    ln.append(f"set policy route-map PP-{tag} rule 10 set community none")
                if nb.prepend:
                    ln.append(f"set policy route-map PP-{tag} rule 10 set as-path prepend '{' '.join([str(b.asn)] * nb.prepend)}'")
                if nb.med:
                    ln.append(f"set policy route-map PP-{tag} rule 10 set metric {nb.med}")
                ln.append(f"{t} address-family ipv4-unicast route-map export PP-{tag}")
        if b.community_local_pref:
            for i, (c, lp) in enumerate(sorted(b.community_local_pref.items()), 1):
                ln += [f"set policy community-list CL{i} rule 10 action permit", f"set policy community-list CL{i} rule 10 regex '{c}'",
                       f"set policy route-map CLP-IN rule {10 * i} action permit", f"set policy route-map CLP-IN rule {10 * i} match community community-list CL{i}",
                       f"set policy route-map CLP-IN rule {10 * i} set local-preference {lp}"]
            ln.append(f"set policy route-map CLP-IN rule {10 * (len(b.community_local_pref) + 1)} action permit")
            plain = [nb for nb in b.neighbors if nb.local_pref == 100]
            ln += [f"set protocols bgp neighbor {nb.peer} address-family ipv4-unicast route-map import CLP-IN" for nb in plain]
            if len(plain) != len(b.neighbors):
                cx.notes.append("BGP community_local_pref: route-map CLP-IN is attached only to neighbours without their own local_pref route-map; "
                                "merge its rules into LP-<peer> for the others")
        _bgp_notes(cx, b)
    S("BGP (VyOS 1.4)", ln)
    S("NPTv6 (IPv6 prefix translation)", [
        f"set nat66 source rule {10 + 10 * i} outbound-interface name {cx.rn(x.iface)}\n"
        f"set nat66 source rule {10 + 10 * i} source prefix {x.inside}\n"
        f"set nat66 source rule {10 + 10 * i} translation address {x.outside}\n"
        f"set nat66 destination rule {10 + 10 * i} inbound-interface name {cx.rn(x.iface)}\n"
        f"set nat66 destination rule {10 + 10 * i} destination address {x.outside}\n"
        f"set nat66 destination rule {10 + 10 * i} translation address {x.inside}"
        for i, x in enumerate(n.nat66)])
    S("Static 1:1 NAT", [
        f"set nat destination rule {200 + 10 * i} inbound-interface name {cx.rn(sn.iface)}\n"
        f"set nat destination rule {200 + 10 * i} destination address {sn.outside}\n"
        f"set nat destination rule {200 + 10 * i} translation address {sn.inside}\n"
        f"set nat source rule {10 + 10 * i} outbound-interface name {cx.rn(sn.iface)}\n"
        f"set nat source rule {10 + 10 * i} source address {sn.inside}\n"
        f"set nat source rule {10 + 10 * i} translation address {sn.outside}"
        for i, sn in enumerate(n.nat_static)])
    S("Port forwarding (destination NAT)", [
        f"set nat destination rule {10 + 10 * i} inbound-interface name {cx.rn(pf.iface)}\n"
        f"set nat destination rule {10 + 10 * i} protocol {pf.proto}\n"
        f"set nat destination rule {10 + 10 * i} destination port {pf.port}\n"
        f"set nat destination rule {10 + 10 * i} translation address {pf.to}"
        + (f"\nset nat destination rule {10 + 10 * i} translation port {pf.to_port}" if pf.to_port else "")
        for i, pf in enumerate(n.port_forwards)])
    _nat_notes(cx)
    ln = []
    for i, (kind, nm, src, dst) in enumerate(_nat_plan(n)[0]):
        b = f"set nat source rule {100 + 10 * i}"
        ln.append(f"{b} outbound-interface name {cx.rn(nm)}")
        if src:
            ln.append(f"{b} source address {src}")
        if dst:
            ln.append(f"{b} destination address {dst}")
        ln.append(f"{b} exclude" if kind == "exempt" else f"{b} translation address masquerade")
    S("NAT (masquerade out of these interfaces; exemptions first)", ln)
    for fam, fname in ((4, "ipv4"), (6, "ipv6")):
        ln = []
        if (n.acl or n.acl_default == "deny" or n.zones) and (fam == 4 or _has_v6(n)):
            ln = [f"set firewall {fname} forward filter default-action {'drop' if n.acl_default == 'deny' else 'accept'}",
                  f"set firewall {fname} forward filter rule 5 action accept", f"set firewall {fname} forward filter rule 5 state established",
                  f"set firewall {fname} forward filter rule 5 state related"]
            for i, r in enumerate(_rules_fam(n, fam)):
                act, src, dst, proto, port = _acl_fields(r)
                b = f"set firewall {fname} forward filter rule {10 + 10 * i}"
                ln.append(f"{b} action {'accept' if act == 'permit' else 'drop'}")
                if r.in_if:
                    ln.append(f"{b} inbound-interface name {cx.rn(r.in_if)}")
                if r.out_if:
                    ln.append(f"{b} outbound-interface name {cx.rn(r.out_if)}")
                if src:
                    ln.append(f"{b} source address {src}")
                if dst:
                    ln.append(f"{b} destination address {dst}")
                if proto:
                    ln.append(f"{b} protocol {'icmpv6' if proto == 'icmp' and fam == 6 else proto}")
                if port:
                    ln.append(f"{b} destination port {port}")
                if r.comment:
                    ln.append(f"{b} description '{r.comment}'")
                if r.log:
                    ln.append(f"{b} log")
        S("firewall (transit traffic, first match wins, replies of allowed flows pass)" if fam == 4 else "firewall, IPv6 (transit traffic)", ln)
    ln = []
    for fam, fname in ((4, "ipv4"), (6, "ipv6")):
        ln = []
        if n.management_allow and (fam == 4 or _has_v6(n)):
            ln = [f"set firewall {fname} input filter default-action drop"]
            for i, (what, proto, port, src, cm) in enumerate(_local_rules(n, fam)):
                b = f"set firewall {fname} input filter rule {5 + 5 * i}"
                ln.append(f"{b} action accept")
                if what == "established":
                    ln += [f"{b} state established", f"{b} state related"]
                    continue
                ln.append(f"{b} protocol {'ipv6-icmp' if proto == 'icmpv6' else proto}")
                if port:
                    ln.append(f"{b} destination port {port}")
                if src:
                    ln.append(f"{b} source address {src}")
                ln.append(f"{b} description '{cm}'")
        S("local firewall (traffic to this router, default drop)" if fam == 4 else "local firewall, IPv6 (traffic to this router, default drop)", ln)
    if n.antispoof:
        S("anti-spoofing", ["set firewall global-options source-validation strict"])
        cfg.notes.append("antispoof: VyOS source-validation strict drops packets that fail the reverse-path check; with asymmetric routing use loose")
    S("apply", ["commit", "save"])
    return cfg


# ---------------------------------------------------------------------------- RouterOS 7
def _ros(cx: _Ctx) -> Config:
    n = cx.node
    cfg = Config(n.name, "routeros", mapping=dict(cx.map))
    cfg.notes = cx.notes
    S = lambda title, lines: cfg.sections.append((title, lines))
    S("system", [f'/system identity set name={_safe(n.name)}'])
    ln = []
    for name, lag in cx.lags.items():
        mode = {"lacp": "802.3ad", "active-backup": "active-backup", "static": "balance-xor"}[lag.lag_mode]
        ln.append(f"/interface bonding add name={name} slaves={','.join(cx.map[m] for m in cx.members.get(name, []))} mode={mode}"
                  + (" transmit-hash-policy=layer-2-and-3" if lag.lag_mode == "lacp" else "")
                  + (" lacp-rate=1sec" if lag.lag_mode == "lacp" and lag.lacp_rate == "fast" else "") + (f" mtu={lag.mtu}" if lag.mtu != 1500 else ""))
    for i in n.interfaces:
        if i.type == "physical" and i.mtu != 1500:
            ln.append(f"/interface ethernet set [find default-name={cx.map[i.name]}] mtu={i.mtu}")
    for x in cx.l3:
        if x.loop:
            ln.append(f"/interface bridge add name={cx.rn(x.name)} comment=loopback")
        if x.vlan:
            ln.append(f"/interface vlan add name={cx.rn(x.name)} vlan-id={x.vlan} interface={cx.map.get(x.parent, x.parent)}")
        if x.shutdown:
            ln.append(f"/interface disable {cx.rn(x.name)}")
    S("link aggregation and VLAN interfaces", ln)
    ln = []
    for x in cx.l3:
        for a in x.addrs:
            ln.append(f"/ip address add address={a} interface={cx.rn(x.name)}" + (f' comment="{x.desc}"' if x.desc else ""))
    S("addresses", ln)
    ln = []
    for x in cx.l3:
        for v in x.vips:
            vr = _vrid(v)
            ln += [f"/interface vrrp add name=vrrp{vr}-{_safe(cx.rn(x.name))} interface={cx.rn(x.name)} vrid={vr} priority={cx.prio} preemption-mode=yes",
                   f"/ip address add address={v}/{_plen(v, x.addrs, cx.notes)} interface=vrrp{vr}-{_safe(cx.rn(x.name))}"]
    S("shared (virtual) addresses via VRRP", ln)
    ln = []
    for r in n.routes:
        dist = f" distance={r.distance if r.distance != 1 else r.metric}" if (r.distance != 1 or r.metric) else ""
        if r.discard:
            ln.append(f"/ip route add dst-address={r.prefix} blackhole{dist}")
        else:
            ln.append(f"/ip route add dst-address={r.prefix} gateway={r.via}{dist}" + (" check-gateway=ping" if r.monitor else ""))
        if r.tag is not None:
            cx.notes.append(f"static route {r.prefix} has tag {r.tag}: RouterOS has no route tag; match the prefix in the redistribution filter instead")
        if r.monitor:
            cx.notes.append(f"route {r.prefix} via {r.via}: check-gateway=ping tests the next hop only; the monitor address {r.monitor} is not pinged (use a recursive route or Netwatch for that)")
    if n.gateway and not any(r.prefix in ("0.0.0.0/0", "::/0") for r in n.routes):
        ln.append(f"/{'ipv6' if ':' in n.gateway else 'ip'} route add dst-address={'::/0' if ':' in n.gateway else '0.0.0.0/0'} gateway={n.gateway}")
    if n.gateway6 and not any(r.prefix == "::/0" for r in n.routes):
        ln.append(f"/ipv6 route add dst-address=::/0 gateway={n.gateway6}")
    S("static and default routes", ln)
    if n.ospf and n.ospf.enabled:
        rid = _router_id(cx)
        _ospf_notes(cx, False)
        ln = [f"/routing ospf instance add name=ospf1 version=2" + (f" router-id={rid}" if rid else "") + (" originate-default=if-installed" if n.ospf.default_originate else "")
              + (f" redistribute={','.join(n.ospf.redistribute)}" if n.ospf.redistribute else ""),
              ]
        nets = n.ospf.networks or cx.networks()
        for a in sorted({_area_of(n, p) for p in nets}):
            ln.append(f"/routing ospf area add name={'backbone' if a == '0' else 'area' + a} area-id={_dotted(a)} instance=ospf1"
                      + (" type=stub" if a in n.ospf.stub_areas else " type=nssa" if a in n.ospf.nssa_areas else ""))
        costs = {net: c for _d, net, c in _ospf_costs(cx)}
        from .pathmetrics import ospf_iface
        types = {}
        for x in cx.l3:
            if x.addrs:
                kind, prio = ospf_iface(n, x.parent)
                if (kind, prio) != ("broadcast", 1):
                    types[str(ipaddress.ip_interface(x.addrs[0]).network)] = (kind, prio)
        ln += [f"/routing ospf interface-template add area={'backbone' if _area_of(n, p) == '0' else 'area' + _area_of(n, p)} networks={p}"
               + (f" cost={costs[p]}" if p in costs else "")
               + (" type=ptp" if types.get(p, ("",))[0] == "point-to-point" else "")
               + (f" priority={types[p][1]}" if p in types and types[p][1] != 1 else "")
               + (f" auth=md5 auth-id=1 auth-key={n.ospf.auth_key}" if n.ospf.auth_key else "") for p in nets]
    if n.ospf and n.ospf.enabled and n.ospf.redistribute_deny:
        cx.notes.append("OSPF redistribute_deny " + ", ".join(n.ospf.redistribute_deny) + ": add reject rules for these prefixes to the redistribution filter chain of the OSPF instance")
    if n.ospf and n.ospf.enabled and n.ospf.redistribute and n.ospf.redistribute_metric != 20:
        cx.notes.append(f"OSPF redistribute_metric {n.ospf.redistribute_metric}: set it on the redistribute entries of the OSPF instance (RouterOS default is 20)")
    if n.ospf and n.ospf.enabled and n.ospf.summary_address:
        cx.notes.append("OSPF summary_address " + ", ".join(n.ospf.summary_address) + ": RouterOS has no direct equivalent; advertise the summary with a static route (or blackhole) "
                        "and redistribute it, and do not redistribute the more-specifics")
    if n.ospf and n.ospf.enabled and n.ospf.ranges:
        cx.notes.append("OSPF ranges " + ", ".join(f"area {r.area} {r.prefix}" for r in n.ospf.ranges)
                        + ": add an area range for each on this ABR (RouterOS 7: /routing ospf area range); not generated, check the syntax on your version")
    if n.ospf and n.ospf.enabled and n.ospf.passive_interfaces:
        cx.notes.append("OSPF passive interfaces " + ", ".join(cx.rn(x) for x in n.ospf.passive_interfaces)
                        + ": set passive=yes on the matching interface templates (RouterOS 7: /routing ospf interface-template); not generated")
    S("OSPF (RouterOS 7 syntax)", ln)
    ln = []
    if n.bgp and n.bgp.enabled:
        b = n.bgp
        rid = _router_id(cx)
        ln.append(f"/routing bgp template add name=ebgp as={b.asn}" + (f" router-id={rid}" if rid else "") + " output.network=bgp-nets")
        if b.redistribute:
            ln[-1] += f" output.redistribute={','.join(b.redistribute)}"
        if b.redistribute_deny:
            cx.notes.append("BGP redistribute_deny " + ", ".join(b.redistribute_deny) + ": add reject rules for these prefixes to the output.filter-chain of the BGP template")
        if b.networks:
            ln.append("/ip firewall address-list add list=bgp-nets address=" + "\n/ip firewall address-list add list=bgp-nets address=".join(b.networks))
        for nb in b.neighbors:
            tag = nb.peer.replace(".", "_")
            ln.append(f"/routing bgp connection add name=peer-{tag} remote.address={nb.peer} remote.as={nb.remote_as} templates=ebgp local.role={'ibgp' if nb.remote_as == b.asn else 'ebgp'}"
                      + (" output.default-originate=always" if nb.default_originate else "")
                      + (f" local.address={next((a_.split('/')[0] for i_ in n.interfaces if i_.name == nb.update_source for a_ in i_.addresses), '')}" if nb.update_source else "")
                      + (" multihop=yes" if nb.multihop else ""))
            for kind, pfx in (("in", nb.import_deny), ("out", nb.export_deny)):
                for x in pfx:
                    ln.append(f"/routing filter rule add chain=bgp-{kind}-{tag} rule=\"if (dst in {x}) {{ reject }}\"")
            if nb.local_pref != 100:
                ln.append(f'/routing filter rule add chain=bgp-in-{tag} rule="set bgp-local-pref {nb.local_pref}; accept"')
            if nb.prepend or nb.med or nb.community:
                acts = ([f"set bgp-path-prepend {nb.prepend}"] if nb.prepend else []) + ([f"set bgp-med {nb.med}"] if nb.med else []) \
                    + ([f"set bgp-communities {','.join(nb.community)}"] if nb.community else [])
                ln.append(f'/routing filter rule add chain=bgp-out-{tag} rule="{"; ".join(acts)}; accept"')
            if nb.import_deny or nb.local_pref != 100:
                ln.append(f"# then set input.filter=bgp-in-{tag} on connection peer-{tag}, ending the chain with an accept rule")
            if nb.export_deny or nb.prepend or nb.med or nb.community:
                ln.append(f"# then set output.filter-chain=bgp-out-{tag} on connection peer-{tag}, ending the chain with an accept rule")
        _bgp_notes(cx, b)
    S("BGP (RouterOS 7 syntax)", ln)
    S("NPTv6 (IPv6 prefix translation, netmap)", [
        f"/ipv6 firewall nat add chain=srcnat src-address={x.inside} out-interface={cx.rn(x.iface)} action=netmap to-address={x.outside}\n"
        f"/ipv6 firewall nat add chain=dstnat dst-address={x.outside} in-interface={cx.rn(x.iface)} action=netmap to-address={x.inside}"
        for x in n.nat66])
    S("Static 1:1 NAT (first, so it wins over masquerade)", [
        f"/ip firewall nat add chain=dstnat in-interface={cx.rn(sn.iface)} dst-address={sn.outside} action=dst-nat to-addresses={sn.inside}\n"
        f"/ip firewall nat add chain=srcnat out-interface={cx.rn(sn.iface)} src-address={sn.inside} action=src-nat to-addresses={sn.outside}"
        for sn in n.nat_static])
    S("Port forwarding (destination NAT)", [
        f"/ip firewall nat add chain=dstnat in-interface={cx.rn(pf.iface)} protocol={pf.proto} dst-port={pf.port} action=dst-nat to-addresses={pf.to}"
        + (f" to-ports={pf.to_port}" if pf.to_port else "") for pf in n.port_forwards])
    _nat_notes(cx)
    S("NAT (masquerade out of these interfaces; exemptions first)",
      [f"/ip firewall nat add chain=srcnat out-interface={cx.rn(nm)}" + (f" src-address={src}" if src else "") + (f" dst-address={dst}" if dst else "")
       + (' action=accept comment="no NAT"' if kind == "exempt" else " action=masquerade") for kind, nm, src, dst in _nat_plan(n)[0]])
    for fam, tbl in ((4, "ip"), (6, "ipv6")):
        ln = []
        if (n.acl or n.acl_default == "deny" or n.zones) and (fam == 4 or _has_v6(n)):
            ln = [f'/{tbl} firewall filter add chain=forward connection-state=established,related action=accept comment="replies of allowed flows"',
                  f"/{tbl} firewall filter add chain=forward connection-state=invalid action=drop"]
            for r in _rules_fam(n, fam):
                act, src, dst, proto, port = _acl_fields(r)
                ln.append(f"/{tbl} firewall filter add chain=forward action={'accept' if act == 'permit' else 'drop'}"
                          + (f" in-interface={cx.rn(r.in_if)}" if r.in_if else "") + (f" out-interface={cx.rn(r.out_if)}" if r.out_if else "")
                          + (f" src-address={src}" if src else "") + (f" dst-address={dst}" if dst else "")
                          + (f" protocol={'icmpv6' if proto == 'icmp' and fam == 6 else proto}" if proto else "")
                          + (f" dst-port={port}" if port else "") + (' log=yes log-prefix="acl"' if r.log else "") + (f' comment="{r.comment}"' if r.comment else ""))
            if n.acl_default == "deny":
                ln.append(f'/{tbl} firewall filter add chain=forward action=drop comment="default deny"')
        S("firewall (transit traffic, rules are evaluated top to bottom)" if fam == 4 else "firewall, IPv6 (transit traffic)", ln)
    ln = []
    for fam, tbl in ((4, "ip"), (6, "ipv6")):
        ln = []
        if n.management_allow and (fam == 4 or _has_v6(n)):
            ln = [f'/{tbl} firewall filter add chain=input connection-state=established,related action=accept comment="replies"']
            for what, proto, port, src, cm in _local_rules(n, fam)[1:]:
                ln.append(f"/{tbl} firewall filter add chain=input action=accept" + (f" protocol={proto}" if proto else "") + (f" dst-port={port}" if port else "")
                          + (f" src-address={src}" if src else "") + f' comment="{cm}"')
            ln.append(f'/{tbl} firewall filter add chain=input action=drop comment="default deny to this router"')
        S("local firewall (traffic to this router; place above any other input rule)" if fam == 4 else "local firewall, IPv6 (place above any other input rule)", ln)
    if n.antispoof:
        S("anti-spoofing", ["/ip settings set rp-filter=strict"])
    return cfg


# ---------------------------------------------------------------------------- pfSense / OPNsense checklist
def _pf(cx: _Ctx) -> Config:
    n = cx.node
    cfg = Config(n.name, "pfsense", mapping={})
    cfg.notes = cx.notes
    cfg.notes.append("pfSense/OPNsense keep their configuration in an XML file that this tool does not write; follow the checklist in the GUI")
    S = lambda title, lines: cfg.sections.append((title, lines))
    k = 1
    ln = []
    for i in n.interfaces:
        if i.type == "physical" and not i.lag and i.mode == "routed":
            ln.append(f"{k}. Interfaces > Assignments: assign the physical port you cabled as '{i.name}' (e.g. igb{k - 1}) and enable it"
                      + (f"; set MTU {i.mtu}" if i.mtu != 1500 else ""))
            k += 1
    S("port assignment", ln)
    ln = []
    for name, lag in cx.lags.items():
        proto = {"lacp": "LACP", "active-backup": "FAILOVER", "static": "LOADBALANCE"}[lag.lag_mode]
        ln.append(f"Interfaces > Assignments > LAGGs > Add: members {', '.join(cx.members.get(name, []))}, protocol {proto}" + (", LACP timeout Fast" if lag.lag_mode == "lacp" and lag.lacp_rate == "fast" else "") + f", description {name}")
    for x in cx.l3:
        if x.vlan:
            ln.append(f"Interfaces > Assignments > VLANs > Add: parent {x.parent}, VLAN tag {x.vlan}, description {x.desc or x.name}")
    S("LAGG and VLANs", ln)
    ln = []
    for x in cx.l3:
        for a in x.addrs:
            if x.loop:
                ln.append(f"Firewall > Virtual IPs > Add: type IP Alias, interface Localhost, address {a} (loopback {x.name})")
                continue
            ln.append(f"Interfaces > {x.name}: IPv4 type Static, address {a}" + (" (interface disabled)" if x.shutdown else ""))
    S("interface addresses", ln)
    ln = []
    for x in cx.l3:
        for v in x.vips:
            vr = _vrid(v)
            ln.append(f"Firewall > Virtual IPs > Add: type CARP, interface {x.name}, address {v}/{_plen(v, x.addrs, cx.notes)}, VHID group {vr}, "
                      f"advertising frequency base 1 skew {min(240, 100 * cx.idx)}, set a shared password")
    if ln:
        ln.append("System > High Avail Sync: enable pfsync on the sync interface and XMLRPC config sync from the primary")
    S("shared (virtual) addresses via CARP", ln)
    ln = []
    gws = {}
    for r in n.routes:
        if r.discard:
            cx.notes.append(f"static route {r.prefix} is a discard (blackhole) route: pfSense/OPNsense have no blackhole static route; add a floating block rule or an unused-gateway route by hand")
            continue
        gws.setdefault(r.via, r)
    for via, r in gws.items():
        ln.append(f"System > Routing > Gateways > Add: gateway {via}" + (f", monitor IP {r.monitor}" if r.monitor else "") + f", name GW_{via.replace('.', '_')}")
    for r in n.routes:
        if r.prefix in ("0.0.0.0/0", "::/0") or r.discard:
            continue
        ln.append(f"System > Routing > Static Routes > Add: network {r.prefix}, gateway GW_{r.via.replace('.', '_')}")
    defaults = sorted([r for r in n.routes if r.prefix == "0.0.0.0/0" and not r.discard], key=lambda r: r.metric)
    if len(defaults) > 1:
        ln.append("System > Routing > Gateway Groups > Add: " + ", ".join(f"GW_{r.via.replace('.', '_')} = tier {i + 1}" for i, r in enumerate(defaults))
                  + "; trigger level 'Member Down'. Use this group as the gateway in the LAN firewall rules (policy routing) for failover")
    elif defaults:
        ln.append(f"System > Routing > Gateways: make GW_{defaults[0].via.replace('.', '_')} the default gateway")
    S("gateways and routes", ln)
    if n.ospf and n.ospf.enabled:
        _ospf_notes(cx, False)
        S("OSPF", ["System > Package Manager: install 'frr' (pfSense) or os-frr (OPNsense); Services > FRR > OSPF: enable, router ID "
                      f"{_router_id(cx)}, " + ", ".join(f"{p} in area {_dotted(_area_of(n, p))}" for p in (n.ospf.networks or cx.networks()))
                      + (f"; area type Stub for area {', '.join(_dotted(a) for a in n.ospf.stub_areas)}" if n.ospf.stub_areas else "")
                      + (f"; area type NSSA for area {', '.join(_dotted(a) for a in n.ospf.nssa_areas)}" if n.ospf.nssa_areas else "")
                      + ("; enable 'Redistribute default'" if n.ospf.default_originate else "")
                      + (f"; redistribute {', '.join(n.ospf.redistribute)}" if n.ospf.redistribute else "")
                      + (f" (deny {', '.join(n.ospf.redistribute_deny)} with a route map)" if n.ospf.redistribute_deny else "")
                      + ("; interface costs: " + ", ".join(f"{d}={c}" for d, _net, c in _ospf_costs(cx)) if _ospf_costs(cx) else "")])
    if n.bgp and n.bgp.enabled:
        b = n.bgp
        lines = [f"Services > FRR > BGP: enable, local AS {b.asn}, router ID {_router_id(cx)}"]
        lines += [f"Networks to advertise: {', '.join(b.networks)}"] if b.networks else []
        lines += [f"Redistribute: {', '.join(b.redistribute)}" + (f" (deny {', '.join(b.redistribute_deny)} with a route map)" if b.redistribute_deny else "")] if b.redistribute else []
        for nb in b.neighbors:
            lines.append(f"Neighbor {nb.peer}: remote AS {nb.remote_as}"
                         + (f"; prefix-list deny (inbound) {', '.join(nb.import_deny)}" if nb.import_deny else "")
                         + (f"; prefix-list deny (outbound) {', '.join(nb.export_deny)}" if nb.export_deny else "")
                         + ("; enable 'Default originate'" if nb.default_originate else "")
                         + ("; iBGP: enable 'Next hop self'" if nb.remote_as == b.asn else "")
                         + ("; route reflector client" if nb.route_reflector_client else "")
                         + (f"; route-map in: set local-preference {nb.local_pref}" if nb.local_pref != 100 else "")
                         + (f"; route-map out: prepend AS {b.asn} x{nb.prepend}" if nb.prepend else "")
                         + (f"; route-map out: set metric (MED) {nb.med}" if nb.med else "")
                         + (f"; route-map out: set community {' '.join(nb.community)} (send community)" if nb.community else ""))
        _bgp_notes(cx, b)
        S("BGP", ["System > Package Manager: install 'frr' (pfSense) or os-frr (OPNsense); " + "; ".join(lines)])
    S("NPTv6", [f"Firewall > NAT > NPt > Add: interface {cx.rn(x.iface)}, internal IPv6 prefix {x.inside}, destination (external) IPv6 prefix {x.outside}" for x in n.nat66])
    S("static 1:1 NAT", [f"Firewall > NAT > 1:1 > Add: interface {cx.rn(sn.iface)}, external subnet IP {sn.outside}, internal IP {sn.inside}, "
                         f"NAT reflection per your need (let it create the linked firewall rule)" for sn in n.nat_static])
    S("port forwards", [f"Firewall > NAT > Port Forward > Add: interface {cx.rn(pf.iface)}, protocol {pf.proto}, destination port {pf.port}, "
                        f"redirect target IP {pf.to}, redirect target port {pf.to_port or pf.port} (let it create the linked firewall rule)"
                        for pf in n.port_forwards])
    _nat_notes(cx)
    ln = []
    if n.nat:
        ln.append("Firewall > NAT > Outbound: set mode Hybrid (or Manual), add a rule per interface: " + ", ".join(n.nat)
                  + " (source: " + ("; ".join(f"{k}: {', '.join(v)}" for k, v in n.nat_sources.items()) if n.nat_sources else "your internal networks") + ", translation: Interface address)")
        for e in n.nat_exempt:
            ln.append(f"  above them: a rule with 'Do not NAT' ticked, source {e.src}, destination {e.dst}" + (f"   ({e.comment})" if e.comment else ""))
    S("outbound NAT", ln)
    ln = []
    if n.acl or n.acl_default == "deny" or n.zones:
        ln.append("Firewall > Rules > Floating (or on each internal interface, direction 'in'), rules from top to bottom, state tracking 'keep state':")
        for i, r in enumerate(_fw_rules(n), 1):
            act, src, dst, proto, port = _acl_fields(r)
            fam = _rule_families(r)
            ln.append(f"  {i}. {'Pass' if act == 'permit' else 'Block'} {'icmp' if proto == 'icmp' and fam == {6} else proto or 'any'} from {src or 'any'} to {dst or 'any'}"
                      + (f" port {port}" if port else "")
                      + (f" [in on {r.in_if}]" if r.in_if else "") + (f" [out on {r.out_if}]" if r.out_if else "")
                      + (f"   ({r.comment})" if r.comment else "") + ("   [tick: Log packets that are handled by this rule]" if r.log else "")
                      + ("   [Address Family: IPv6]" if fam == {6} else ""))
        ln.append("  last: " + ("Block any (default deny)" if n.acl_default == "deny" else "Pass any (default permit)"))
    S("firewall rules", ln)
    ln = []
    if n.management_allow:
        ln.append("Firewall > Rules > each interface that faces users or the internet: allow traffic to 'This Firewall (self)' only as listed, then block the rest:")
        for fam in (4, 6) if _has_v6(n) else (4,):
            for what, proto, port, src, cm in _local_rules(n, fam)[1:]:
                ln.append(f"  Pass {proto or 'any'} from {src or 'any'} to This Firewall" + (f" port {port}" if port else "") + f"   ({cm})"
                          + ("   [Address Family: IPv6]" if fam == 6 else ""))
        ln.append("  last: Block any to This Firewall (anti-lockout rule: keep a rule for your own admin address above it)")
    S("local firewall (traffic to the firewall itself)", ln)
    if n.antispoof:
        S("anti-spoofing", ["Interfaces > WAN: tick 'Block private networks and loopback addresses' and 'Block bogon networks' (pfSense/OPNsense already do reverse-path checks per interface)"])
    return cfg


# ---------------------------------------------------------------------------- Linux
def _linux(cx: _Ctx) -> Config:
    n = cx.node
    cfg = Config(n.name, "linux", mapping={})
    cfg.notes = cx.notes
    S = lambda title, lines: cfg.sections.append((title, lines))
    S("forwarding", ["sysctl -w net.ipv4.ip_forward=1       # persist in /etc/sysctl.d/"])
    ln = []
    for name, lag in cx.lags.items():
        mode = {"lacp": "802.3ad", "active-backup": "active-backup", "static": "balance-xor"}[lag.lag_mode]
        ln.append(f"ip link add {name} type bond mode {mode}" + (" lacp_rate fast" if lag.lag_mode == "lacp" and lag.lacp_rate == "fast" else ""))
        for m in cx.members.get(name, []):
            ln += [f"ip link set {m} down", f"ip link set {m} master {name}"]
        ln.append(f"ip link set {name} up")
    for x in cx.l3:
        dev = cx.rn(x.name) if x.loop else x.name
        if x.loop and dev != "lo":
            ln.append(f"ip link add {dev} type dummy")
        if x.vlan:
            ln.append(f"ip link add link {x.parent} name {x.name} type vlan id {x.vlan}")
        ln.append(f"ip link set {dev} {'down' if x.shutdown else 'up'}" + (f" mtu {x.mtu}" if x.mtu != 1500 and not x.vlan else ""))
    S("bonds and VLAN interfaces", ln)
    S("addresses", [f"ip addr add {a} dev {cx.rn(x.name) if x.loop else x.name}" for x in cx.l3 for a in x.addrs])
    ln = []
    for r in n.routes:
        if r.discard:
            ln.append(f"ip route replace blackhole {r.prefix}" + (f" metric {r.metric}" if r.metric else ""))
            continue
        ln.append(f"ip route replace {r.prefix} via {r.via}" + (f" metric {r.metric}" if r.metric else ""))
        if r.distance != 1:
            cx.notes.append(f"route {r.prefix} via {r.via}: administrative distance {r.distance} is an FRR concept; configure it in vtysh as "
                            f"'ip route {r.prefix} {r.via} {r.distance}' instead of the kernel route above")
    if n.gateway and not any(r.prefix in ("0.0.0.0/0", "::/0") for r in n.routes):
        ln.append(f"ip route replace default via {n.gateway}")
    if n.gateway6 and not any(r.prefix == "::/0" for r in n.routes):
        ln.append(f"ip -6 route replace default via {n.gateway6}")
    S("static and default routes (persist them in your network config)", ln)
    if _uses_bfd(n):
        S("BFD profile: vtysh (FRR, needs bfdd)", ["bfd", " profile topolab", f"  transmit-interval {n.bfd.interval_ms}", f"  receive-interval {n.bfd.interval_ms}",
                                                    f"  detect-multiplier {n.bfd.multiplier}", " exit", "exit"])
    ln = []
    for x in cx.l3:
        if not x.vips:
            continue
        for v in x.vips:
            vr = _vrid(v)
            ln += [f"vrrp_instance VI_{_safe(x.name)}_{vr} {{", f"    state {'MASTER' if cx.prio >= 200 else 'BACKUP'}", f"    interface {x.name}",
                   f"    virtual_router_id {vr}", f"    priority {cx.prio}", f"    advert_int {max(1, -(-cx.ha.advert_interval_ms // 1000))}",
                   "    virtual_ipaddress {", f"        {v}/{_plen(v, x.addrs, cx.notes)}", "    }", "}"]
    S("shared (virtual) addresses: /etc/keepalived/keepalived.conf", ln)
    if n.ospf and n.ospf.enabled:
        _ospf_notes(cx, True)
        ln = ["router ospf", f" ospf router-id {_router_id(cx)}"] if _router_id(cx) else ["router ospf"]
        ln += [f" network {p} area {_area_of(n, p)}" for p in (n.ospf.networks or cx.networks())]
        ln += [f" area {r.area} range {r.prefix}" for r in n.ospf.ranges]
        ln += [f" summary-address {x}" for x in n.ospf.summary_address]
        ln += [f" area {a} stub" + (" no-summary" if a in n.ospf.no_summary_areas else "") for a in _stub_areas(n)]
        ln += [f" area {a} nssa" + (f" translate-{n.ospf.nssa_translator}" if n.ospf.nssa_translator != "candidate" else "") + (" no-summary" if a in n.ospf.no_summary_areas else "")
               + (" default-information-originate" if n.ospf.nssa_default_originate else "") for a in n.ospf.nssa_areas]
        if n.ospf.default_originate:
            ln.append(" default-information originate")
        rm = " route-map REDIS-OSPF" if n.ospf.redistribute_deny or n.ospf.redistribute_deny_tags or n.ospf.redistribute_tag is not None else ""
        mt = (f" metric {n.ospf.redistribute_metric}" if n.ospf.redistribute_metric != 20 else "") + (" metric-type 1" if n.ospf.redistribute_metric_type == "e1" else "")
        ln += [f" redistribute {x}{mt}{rm}" for x in n.ospf.redistribute]
        if n.ospf.maximum_paths is not None:
            ln.append(f" maximum-paths {n.ospf.maximum_paths}")
        if n.ospf.distance != 110:
            ln.append(f" distance {n.ospf.distance}")
        for d, s in _ospf_ifaces(cx).items():
            ln.append(f"interface {d}")
            if "cost" in s:
                ln.append(f" ip ospf cost {s['cost']}")
            if "network" in s:
                ln.append(" ip ospf network point-to-point")
            if "priority" in s:
                ln.append(f" ip ospf priority {s['priority']}")
            if "hello" in s:
                ln.append(f" ip ospf hello-interval {s['hello']}")
            if "dead" in s:
                ln.append(f" ip ospf dead-interval {s['dead']}")
            if "auth" in s:
                ln += [" ip ospf authentication message-digest", f" ip ospf message-digest-key 1 md5 {s['auth']}"]
            if s.get("bfd"):
                ln.append(" ip ospf bfd profile topolab")
            ln.append("exit")
        if n.ospf.redistribute_deny or n.ospf.redistribute_deny_tags or n.ospf.redistribute_tag is not None:
            ln += _redis_filter_frr("REDIS-OSPF", n.ospf.redistribute_deny, n.ospf.redistribute_deny_tags, n.ospf.redistribute_tag)
    S("OSPF: vtysh (FRR)", ln)
    ln = []
    if n.bgp and n.bgp.enabled:
        b = n.bgp
        for pl, pfx, nb, d in _bgp_plists(b):
            ln += [f"ip prefix-list {pl} seq {5 * (i + 1)} deny {x} le 32" for i, x in enumerate(pfx)]
            ln.append(f"ip prefix-list {pl} seq 999 permit 0.0.0.0/0 le 32")
        for nb in b.neighbors:
            tag = nb.peer.replace(".", "_")
            if nb.local_pref != 100 or nb.import_deny_communities:
                _frr_deny_lists(ln, tag, nb.import_deny_communities, "I", f"LP-{tag}")
                ln += [f"route-map LP-{tag} permit 10"] + ([f" set local-preference {nb.local_pref}"] if nb.local_pref != 100 else [])
            if nb.prepend or nb.med or nb.community or nb.export_deny_communities or nb.community_scrub:
                _frr_deny_lists(ln, tag, nb.export_deny_communities, "O", f"PP-{tag}")
                ln.append(f"route-map PP-{tag} permit 10")
                std = [c for c in nb.community if not _is_large(c)]
                big = [c for c in nb.community if _is_large(c)]
                if std:
                    ln.append(f" set community {' '.join(std)}")
                if big:
                    ln.append(f" set large-community {' '.join(big)}")
                if not nb.community and nb.community_scrub:
                    ln.append(" set community none")
                if nb.prepend:
                    ln.append(f" set as-path prepend {' '.join([str(b.asn)] * nb.prepend)}")
                if nb.med:
                    ln.append(f" set metric {nb.med}")
        ln += [f"router bgp {b.asn}", " no bgp ebgp-requires-policy"]
        rid = _router_id(cx)
        if rid:
            ln.append(f" bgp router-id {rid}")
        if b.always_compare_med:
            ln.append(" bgp always-compare-med")
        if b.cluster_id:
            ln.append(f" bgp cluster-id {b.cluster_id}")
        for nb in b.neighbors:
            ln.append(f" neighbor {nb.peer} remote-as {nb.remote_as}")
            if nb.update_source:
                ln.append(f" neighbor {nb.peer} update-source {cx.rn(nb.update_source)}")
            if nb.multihop:
                ln.append(f" neighbor {nb.peer} ebgp-multihop 2")
            if (b.keepalive, b.holdtime) != (60, 180):
                ln.append(f" neighbor {nb.peer} timers {b.keepalive} {b.holdtime}")
            if nb.bfd:
                ln.append(f" neighbor {nb.peer} bfd profile topolab")
        ln.append(" address-family ipv4 unicast")
        if (b.ebgp_distance, b.ibgp_distance) != (20, 200):
            ln.append(f"  distance bgp {b.ebgp_distance} {b.ibgp_distance} {b.ibgp_distance}")
        ln += [f"  aggregate-address {a.prefix}" + (" as-set" if a.as_set else "") + (" summary-only" if a.summary_only else "") for a in b.aggregates]
        ln += [f"  network {p}" for p in b.networks]
        if b.maximum_paths > 1:
            ln += [f"  maximum-paths {b.maximum_paths}", f"  maximum-paths ibgp {b.maximum_paths}"]
        rm = " route-map REDIS-BGP" if b.redistribute_deny or b.redistribute_deny_tags else ""
        ln += [f"  redistribute {x}{rm}" for x in b.redistribute]
        if b.redistribute_deny or b.redistribute_deny_tags:
            ln += _redis_filter_frr("REDIS-BGP", b.redistribute_deny, b.redistribute_deny_tags)
        for nb in b.neighbors:
            tag = nb.peer.replace(".", "_")
            if nb.import_deny:
                ln.append(f"  neighbor {nb.peer} prefix-list IN-{tag} in")
            if nb.export_deny:
                ln.append(f"  neighbor {nb.peer} prefix-list OUT-{tag} out")
            if nb.default_originate:
                ln.append(f"  neighbor {nb.peer} default-originate")
            if nb.remote_as == b.asn:
                ln.append(f"  neighbor {nb.peer} next-hop-self")
            if nb.route_reflector_client:
                ln.append(f"  neighbor {nb.peer} route-reflector-client")
            if nb.remove_private_as:
                ln.append(f"  neighbor {nb.peer} remove-private-AS")
            if nb.allow_as_in:
                ln.append(f"  neighbor {nb.peer} allowas-in {nb.allow_as_in}")
            if nb.as_override:
                ln.append(f"  neighbor {nb.peer} as-override")
            if nb.local_as:
                ln.append(f"  neighbor {nb.peer} local-as {nb.local_as}" + (" no-prepend" if nb.local_as_no_prepend else "") + (" replace-as" if nb.local_as_replace else ""))
            if nb.local_pref != 100 or nb.import_deny_communities:
                ln.append(f"  neighbor {nb.peer} route-map LP-{tag} in")
            if nb.weight:
                ln.append(f"  neighbor {nb.peer} weight {nb.weight}")
            if nb.max_prefix:
                ln.append(f"  neighbor {nb.peer} maximum-prefix {nb.max_prefix}")
            if nb.prepend or nb.med or nb.community or nb.export_deny_communities or nb.community_scrub:
                if nb.community:
                    ln.append(f"  neighbor {nb.peer} send-community")
                ln.append(f"  neighbor {nb.peer} route-map PP-{tag} out")
        ln.append(" exit-address-family")
        _bgp_notes(cx, b)
    S("BGP: vtysh (FRR)", ln)
    ln = []
    if n.acl or n.acl_default == "deny" or n.nat or n.zones:
        _nat_notes(cx)
        ln += ["nft -f - <<'EOF'"]
        for fam, kw, tbl in ((4, "ip", "topolab"), (6, "ip6", "topolab6")):
            if fam == 6 and not ((n.acl or n.acl_default == "deny" or n.zones) and _has_v6(n)):
                continue
            ln += [f"table {kw} {tbl} {{", "  chain forward {", f"    type filter hook forward priority 0; policy {'drop' if n.acl_default == 'deny' else 'accept'};",
                   "    ct state established,related accept"]
            for r in _rules_fam(n, fam):
                act, src, dst, proto, port = _acl_fields(r)
                m = (f' iifname "{r.in_if}"' if r.in_if else "") + (f' oifname "{r.out_if}"' if r.out_if else "") + (f" {kw} saddr {src}" if src else "") + (f" {kw} daddr {dst}" if dst else "")
                if proto == "icmp":
                    m += " meta l4proto icmp" if fam == 4 else " meta l4proto icmpv6"
                elif proto:
                    m += f" {proto}" + (f" dport {port}" if port else " dport 1-65535")
                lg = ' log prefix "acl "' if r.log else ""
                ln.append(f"   {m}{lg} {'accept' if act == 'permit' else 'drop'}" + (f"   # {r.comment}" if r.comment else ""))
            ln += ["  }", "}"]
        if n.nat:
            ln += ["table ip topolab_nat {", "  chain post {", "    type nat hook postrouting priority 100;"]
            for kind, nm, src, dst in _nat_plan(n)[0]:
                m = f'    oifname "{nm}"' + (f" ip saddr {src}" if src else "") + (f" ip daddr {dst}" if dst else "")
                ln.append(m + (" accept   # no NAT" if kind == "exempt" else " masquerade"))
            ln += ["  }", "}"]
        ln.append("EOF")
    S("firewall and NAT (nftables)", ln)
    if n.management_allow:
        ln = ["nft -f - <<'EOF'"]
        for fam, kw, tbl in ((4, "ip", "topolab_in"), (6, "ip6", "topolab_in6")):
            if fam == 6 and not _has_v6(n):
                continue
            ln += [f"table {kw} {tbl} {{", "  chain input {", "    type filter hook input priority 0; policy drop;", '    iifname "lo" accept']
            for what, proto, port, src, cm in _local_rules(n, fam):
                m = (f" {kw} saddr {src}" if src else "")
                if what == "established":
                    ln.append("    ct state established,related accept")
                elif proto in ("icmp", "icmpv6"):
                    ln.append(f"    meta l4proto {proto} accept")
                elif port:
                    ln.append(f"   {m} {proto} dport {port} accept   # {cm}")
                else:
                    ln.append(f"    {kw} {'protocol' if fam == 4 else 'nexthdr'} {proto} accept   # {cm}")
            ln += ["  }", "}"]
        ln.append("EOF")
        S("local firewall (traffic to this host, default drop)", ln)
    if n.antispoof:
        S("anti-spoofing (reverse-path filter)", ["sysctl -w net.ipv4.conf.all.rp_filter=1", "sysctl -w net.ipv4.conf.default.rp_filter=1"])
    if n.nat66:
        ln = ["nft -f - <<'EOF'", "table ip6 topolab_nptv6 {", "  chain pre {", "    type nat hook prerouting priority -100;"]
        ln += [f'    iifname "{cx.rn(x.iface)}" ip6 daddr {x.outside} dnat ip6 prefix to ip6 daddr map {{ {x.outside} : {x.inside} }}' for x in n.nat66]
        ln += ["  }", "  chain post {", "    type nat hook postrouting priority 100;"]
        ln += [f'    oifname "{cx.rn(x.iface)}" ip6 saddr {x.inside} snat ip6 prefix to ip6 saddr map {{ {x.inside} : {x.outside} }}' for x in n.nat66]
        ln += ["  }", "}", "EOF"]
        cx.notes.append("nat66: stateless prefix translation uses nftables 'ip6 prefix to ... map' (needs a recent nft); check the syntax on your version, "
                        "and the forward chain must allow the translated traffic")
        S("NPTv6 (nftables)", ln)
    if n.nat_static:
        ln = ["nft -f - <<'EOF'", "table ip topolab_static {", "  chain pre {", "    type nat hook prerouting priority -100;"]
        ln += [f'    iifname "{cx.rn(sn.iface)}" ip daddr {sn.outside} dnat to {sn.inside}' for sn in n.nat_static]
        ln += ["  }", "  chain post {", "    type nat hook postrouting priority 90;"]
        ln += [f'    oifname "{cx.rn(sn.iface)}" ip saddr {sn.inside} snat to {sn.outside}' for sn in n.nat_static]
        ln += ["  }", "}", "EOF"]
        cx.notes.append("nat_static: the forward chain must also allow traffic to the inside address (an acl permit rule for it)")
        S("static 1:1 NAT (nftables)", ln)
    if n.port_forwards:
        ln = ["nft -f - <<'EOF'", "table ip topolab_dnat {", "  chain pre {", "    type nat hook prerouting priority -100;"]
        ln += [f'    iifname "{cx.rn(pf.iface)}" {pf.proto} dport {pf.port} dnat to {pf.to}' + (f":{pf.to_port}" if pf.to_port else "") for pf in n.port_forwards]
        ln += ["  }", "}", "EOF"]
        cx.notes.append("port_forwards: the forward chain must also allow the translated traffic to the inside host (an acl permit rule for the inside address and port)")
        S("port forwarding (nftables destination NAT)", ln)
    return cfg


_GEN = {"vyos": _vyos, "routeros": _ros, "pfsense": _pf, "linux": _linux}


def generate(topo: Topology, node: str, vendor: Optional[str] = None, ifmap: Optional[dict] = None) -> Config:
    n = next((x for x in topo.nodes if x.name == node), None)
    if n is None:
        raise KeyError(f"no node named {node!r}")
    if n.role == "switch":
        from . import switchcfg
        v = vendor or switchcfg.vendor_of_switch(n)
        if v not in switchcfg.SWITCH_VENDORS:
            raise ValueError(f"a switch can be generated for {', '.join(switchcfg.SWITCH_VENDORS)}, not {v}")
        return switchcfg.generate_switch(_Ctx(topo, n, v, ifmap))
    v = vendor or vendor_of(n)
    if v not in VENDORS:
        raise ValueError(f"vendor must be one of {', '.join(VENDORS)}")
    if v not in _GEN:
        raise ValueError(f"{v} is only available for switch nodes; for {n.name} use vyos, routeros, pfsense or linux")
    return _GEN[v](_Ctx(topo, n, v, ifmap))


def generate_all(topo: Topology, vendor: Optional[str] = None) -> list:
    return [generate(topo, n.name, vendor) for n in topo.nodes if n.role in CONFIG_ROLES]
