"""Guided "add equipment" planner.

    plan_add(yaml_text, AddSpec) -> AddPlan

Given a device template, where it plugs in (switch + port), which network it joins and what it may / may not reach, the
planner edits the topology (comments and layout preserved), then asks the routing model whether the wish actually works and
repairs what it can: it carries the VLAN across the switch trunks, allocates an address, adds the permit rules and static
routes that are missing (on every HA peer), and adds deny rules for what must stay unreachable. It then produces:

  * the changes it made (each one reviewable),
  * an ordered setup guide with per-vendor commands (RouterOS, Linux, VyOS, pfSense GUI, Cisco-style),
  * predictions: the route each wish will take, what else the device can reach, what happens when a device on the path
    fails, what existing intents changed, and which new design problems appeared,
  * the new topology.yaml.

Nothing is applied to real equipment; the output is a plan. Limits are the routing model's limits (docs/SCHEMA.md).
"""
from __future__ import annotations

import io
import ipaddress
import re
from dataclasses import dataclass, field
from typing import Optional

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from . import catalog
from .checks import validate
from .loader import TopologyError, from_dict
from .net import Net
from .reach import resolve_intents

MAX_FIX_ROUNDS = 6


class PlanError(Exception):
    """The request cannot be planned (bad input); the message says what to change."""


# ---------------------------------------------------------------------------- spec
@dataclass
class Target:
    to: str                            # node name, "internet" or "vlan:<id>"
    proto: Optional[str] = None
    port: Optional[int] = None

    @classmethod
    def parse(cls, x) -> "Target":
        if isinstance(x, Target):
            return x
        if isinstance(x, dict):
            return cls(str(x["to"]), x.get("proto") or None, int(x["port"]) if x.get("port") else None)
        m = re.match(r"^([^:/]+(?::\d+)?)(?::(tcp|udp|icmp)(?:/(\d+))?)?$", str(x).strip()) if not str(x).startswith("vlan:") else \
            re.match(r"^(vlan:\d+)(?::(tcp|udp|icmp)(?:/(\d+))?)?$", str(x).strip())
        if not m:
            raise PlanError(f"cannot read target {x!r}; use name, name:tcp/443, internet or vlan:60")
        return cls(m.group(1), m.group(2), int(m.group(3)) if m.group(3) else None)

    def label(self) -> str:
        return self.to + (f" {self.proto or 'tcp'}/{self.port}" if self.port else "")


@dataclass
class AddSpec:
    template: str
    name: str
    switch: str
    port: Optional[str] = None
    vlan: Optional[int] = None                    # access devices: the network it joins
    vlans: list = field(default_factory=list)     # trunk devices (AP, switch): tagged VLANs; first = management
    native: Optional[int] = None
    ip: str = "auto"                              # auto | 10.0.0.5 | 10.0.0.5/24
    reach: list = field(default_factory=list)
    deny: list = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "AddSpec":
        try:
            return cls(template=str(d["template"]), name=str(d["name"]).strip(), switch=str(d["switch"]),
                       port=(d.get("port") or None), vlan=int(d["vlan"]) if d.get("vlan") not in (None, "") else None,
                       vlans=[int(v) for v in d.get("vlans", [])], native=int(d["native"]) if d.get("native") else None,
                       ip=str(d.get("ip") or "auto"),
                       reach=[Target.parse(x) for x in d.get("reach", [])], deny=[Target.parse(x) for x in d.get("deny", [])])
        except (KeyError, ValueError, TypeError) as e:
            raise PlanError(f"bad request: {e}") from e


# ---------------------------------------------------------------------------- result
@dataclass
class Change:
    node: str
    kind: str            # node | link | port | trunk | acl | route
    text: str
    security: bool = False

    def as_dict(self):
        return self.__dict__.copy()


@dataclass
class Step:
    where: str
    title: str
    detail: list = field(default_factory=list)
    commands: list = field(default_factory=list)       # {label, text}

    def as_dict(self):
        return {"where": self.where, "title": self.title, "detail": self.detail, "commands": self.commands}


@dataclass
class AddPlan:
    ok: bool = True
    name: str = ""
    address: str = ""
    gateway: str = ""
    vlan: Optional[int] = None
    switch: str = ""
    port: str = ""
    new_port: bool = False
    changes: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    access: list = field(default_factory=list)          # one entry per reach/deny wish
    summary: dict = field(default_factory=dict)         # {reachable: [...], blocked: [...]}
    resilience: list = field(default_factory=list)
    regressions: list = field(default_factory=list)
    new_problems: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    unresolved: list = field(default_factory=list)
    new_yaml: str = ""

    def as_dict(self):
        d = {k: v for k, v in self.__dict__.items() if k not in ("changes", "steps")}
        d["changes"] = [c.as_dict() for c in self.changes]
        d["steps"] = [s.as_dict() for s in self.steps]
        d["markdown"] = to_markdown(self)
        return d


# ---------------------------------------------------------------------------- yaml helpers
def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def _dump(doc) -> str:
    b = io.StringIO()
    _yaml().dump(doc, b)
    return b.getvalue()


def _flow(x):
    if isinstance(x, dict):
        m = CommentedMap()
        for k, v in x.items():
            m[k] = _flow(v)
        m.fa.set_flow_style()
        return m
    if isinstance(x, (list, tuple)):
        s = CommentedSeq(_flow(v) for v in x)
        s.fa.set_flow_style()
        return s
    return x


def _load(text: str):
    try:
        doc = _yaml().load(text)
    except Exception as e:
        raise PlanError(f"topology is not valid YAML: {e}") from e
    if not isinstance(doc, dict) or "nodes" not in doc:
        raise PlanError("topology has no `nodes:` list")
    return doc


def _net(doc) -> Net:
    try:
        from .webapi import _parse
        return Net(_parse(_dump(doc)))
    except TopologyError as e:
        raise PlanError(f"the edited topology is invalid: {e}") from e


def _node(doc, name):
    return next((n for n in doc["nodes"] if n["name"] == name), None)


def _iface(node, name):
    return next((i for i in node.get("interfaces", []) if i["name"] == name), None)


def _ensure_list(node, key):
    if key not in node or node[key] is None:
        node[key] = CommentedSeq()
    return node[key]


# ---------------------------------------------------------------------------- addressing
def _vlan(net: Net, vid: int):
    v = net.vlans.get(vid)
    if v is None:
        raise PlanError(f"VLAN {vid} is not defined under `vlans:`; defined: {sorted(net.vlans)}")
    return v


def _free_ip(net: Net, vid: int, want: str) -> tuple[str, int, str]:
    v = _vlan(net, vid)
    if not v.subnet:
        raise PlanError(f"VLAN {vid} has no `subnet:`; add one so an address can be allocated")
    sub = ipaddress.ip_network(v.subnet)
    used = {o.ip for owned in net.state().owned.values() for o in owned}
    if v.gateway:
        used.add(v.gateway)
    if want != "auto":
        try:
            ip = ipaddress.ip_interface(want if "/" in want else f"{want}/{sub.prefixlen}").ip
        except ValueError:
            raise PlanError(f"bad address {want!r}") from None
        if ip not in sub:
            raise PlanError(f"{ip} is outside VLAN {vid} ({sub})")
        if str(ip) in used:
            raise PlanError(f"{ip} is already in use in this topology")
        return str(ip), sub.prefixlen, v.gateway or ""
    hosts = list(sub.hosts())
    start = 10 if len(hosts) > 40 else 0
    for h in hosts[start:] + hosts[:start]:
        if str(h) not in used:
            return str(h), sub.prefixlen, v.gateway or ""
    raise PlanError(f"VLAN {vid} ({sub}) has no free addresses")


# ---------------------------------------------------------------------------- port + names
def _next_link_id(doc) -> str:
    nums = [int(m.group(1)) for l in doc.get("links", []) if (m := re.match(r"^C(\d+)$", str(l.get("id", ""))))]
    return f"C{(max(nums) + 1) if nums else 1:02d}"


def _pick_port(doc, net: Net, switch: str, want: Optional[str], attach: str):
    node = _node(doc, switch)
    linked = {(li.a_node, li.a_if) for li in net.links} | {(li.b_node, li.b_if) for li in net.links}
    names = [i["name"] for i in node.get("interfaces", [])]
    if want:
        if (switch, want) in linked:
            li = next(l for l in net.links if (l.a_node, l.a_if) == (switch, want) or (l.b_node, l.b_if) == (switch, want))
            raise PlanError(f"{switch}:{want} is already cabled (link {li.id}); pick another port")
        return want, want not in names
    for i in node.get("interfaces", []):
        e = net.iface(switch, i["name"])
        if e and e.type == "physical" and not e.lag and (switch, e.name) not in linked and not e.shutdown:
            return e.name, False
    pref = {}
    for n in names:
        m = re.match(r"^([A-Za-z]+)(\d+)$", n)
        if m:
            pref.setdefault(m.group(1), set()).add(int(m.group(2)))
    prefix = max(pref, key=lambda k: len(pref[k])) if pref else "p"
    used = pref.get(prefix, set())
    k = 1
    while k in used:
        k += 1
    return f"{prefix}{k}", True


# ---------------------------------------------------------------------------- targets
def _targets_nodes(net: Net, t: Target, dev: str) -> list[str]:
    if t.to == "internet":
        out = [n.name for n in net.t.nodes if n.role == "internet"]
        if not out:
            raise PlanError("no `internet` node in this topology: add one or target a specific node")
        return out
    if t.to.startswith("vlan:"):
        vid = int(t.to[5:])
        _vlan(net, vid)
        st = net.state()
        out = sorted({o.node for owned in st.owned.values() for o in owned
                      if o.vid == vid and o.node != dev and not o.vip and not net.forwards(o.node)})      # devices in the network, not its routers
        if not out:
            raise PlanError(f"no (non-router) device with an address in VLAN {vid}")
        return out
    if t.to not in net.nodes:
        raise PlanError(f"unknown target {t.to!r}; use a node name, internet or vlan:ID")
    if t.to == dev:
        raise PlanError("a device cannot target itself")
    return [t.to]


def _addr_of(net: Net, node: str) -> list[tuple[str, str]]:
    st = net.state()
    return sorted({(o.ip, o.net) for owned in st.owned.values() for o in owned if o.node == node and not o.vip and o.net})


def _subnet_for(net: Net, ip: str) -> str:
    a = ipaddress.ip_address(ip)
    for v in net.t.vlans:
        if v.subnet and a in ipaddress.ip_network(v.subnet):
            return v.subnet
    return f"{ip}/{32 if a.version == 4 else 128}"


# ---------------------------------------------------------------------------- vlan propagation
def _create_vlan_interfaces(doc, net: Net, missing: set, vid: int, plan: AddPlan):
    """Create the gateway interface for `vid` on routers that lack it (HA group: member addresses + the gateway as VIP)."""
    v = net.vlans[vid]
    nodes = sorted({n for n, _ in missing})
    if not v.gateway or not v.subnet:
        plan.unresolved.append(f"{', '.join(nodes)} need an interface for VLAN {vid}, but the VLAN has no gateway/subnet to build it from")
        return
    sub = ipaddress.ip_network(v.subnet)
    used = {o.ip for owned in net.state().owned.values() for o in owned} | {v.gateway}
    groups = {net.ha_of.get(n) for n in nodes}
    if len(nodes) == 1:
        addrs = {nodes[0]: ([f"{v.gateway}/{sub.prefixlen}"], [])}
    elif len(groups) == 1 and None not in groups:
        order = [m for m in _ha_peers(net, nodes[0]) if m in nodes]
        free = (str(h) for h in sub.hosts() if str(h) not in used)
        addrs = {m: ([f"{next(free)}/{sub.prefixlen}"], [v.gateway]) for m in order}
    else:
        plan.unresolved.append(f"VLAN {vid} must be created on {', '.join(nodes)}, but it is unclear which one owns the gateway {v.gateway}: create it on the right one")
        return
    for node, ifn in sorted(missing):
        ent = _iface(_node(doc, node), ifn)
        adds, vips = addrs[node]
        sub_e = {"vlan": vid, "addresses": adds}
        if vips:
            sub_e["vips"] = vips
        _ensure_list(ent, "subinterfaces").append(_flow(sub_e))
        plan.changes.append(Change(node, "vlan-if", f"create VLAN {vid} interface on {node}:{ifn}: {adds[0]}" + (f", shared gateway (CARP) {vips[0]}" if vips else " (gateway)")))


def _propagate(doc, net: Net, start: str, vid: int, dev: str, plan: AddPlan):
    """Allow `vid` on every explicit-trunk cable of the switch fabric around `start`; report routers lacking the VLAN."""
    seen, queue, links = {start}, [start], []
    while queue:
        cur = queue.pop()
        for li in net.links:
            if not li.resolved or dev in (li.a_node, li.b_node):
                continue
            if cur not in (li.a_node, li.b_node):
                continue
            other = li.b_node if li.a_node == cur else li.a_node
            e_cur = net.eff(cur, li.a_if if li.a_node == cur else li.b_if)
            e_oth = net.eff(other, li.b_if if li.a_node == cur else li.a_if)
            if e_cur.mode != "trunk":
                continue
            if e_oth.mode == "trunk" and net.bridging(other):
                links.append((li, True))
                if other not in seen:
                    seen.add(other)
                    queue.append(other)
            elif e_oth.mode == "routed":
                links.append((li, False))
    done, missing = set(), set()
    for li, bridged in links:
        for node, ifn in ((li.a_node, li.a_if), (li.b_node, li.b_if)):
            e = net.eff(node, ifn)
            if e.mode == "trunk" and e.allowed != "all" and vid not in e.allowed and (node, e.name) not in done:
                ent = _iface(_node(doc, node), e.name)
                lst = ent["allowed"]
                lst.append(vid)
                lst.sort()
                done.add((node, e.name))
                plan.changes.append(Change(node, "trunk", f"allow VLAN {vid} on trunk {node}:{e.name}"))
            elif e.mode == "routed" and net.forwards(node) and vid not in {s.vlan for s in e.subinterfaces}:
                missing.add((node, e.name))
    return missing


# ---------------------------------------------------------------------------- fixing wishes
def _ha_peers(net: Net, node: str) -> list[str]:
    g = net.ha_of.get(node)
    if not g:
        return [node]
    members = next(x.members for x in net.t.ha_groups if x.name == g)
    return [m for m in members if m in net.nodes]


def _add_rule(doc, net: Net, node: str, rule: dict, plan: AddPlan, counters: dict, security: bool, label: str, at_front: bool):
    for peer in _ha_peers(net, node):
        n = _node(doc, peer)
        acl = _ensure_list(n, "acl")
        idx = 0 if at_front else counters.get(peer, 0)
        acl.insert(idx, _flow(rule))
        counters[peer] = counters.get(peer, 0) + 1
        plan.changes.append(Change(peer, "acl", label, security))


def _add_route(doc, node: str, prefix: str, via: str, plan: AddPlan, net: Net, label: str):
    for peer in _ha_peers(net, node):
        n = _node(doc, peer)
        _ensure_list(n, "routes").append(_flow({"prefix": prefix, "via": via}))
        plan.changes.append(Change(peer, "route", f"{label} (static route {prefix} via {via})"))


def _candidates_for(net: Net, node: str) -> list[str]:
    """Next-hop addresses of forwarding neighbours of `node` (HA VIPs preferred)."""
    st = net.state()
    out, seen = [], set()
    for seg in st.attach.get(node, ()):
        owned = st.owned.get(seg, [])
        for o in sorted(owned, key=lambda o: (not o.vip, o.ip)):
            if o.node != node and net.forwards(o.node) and o.ip not in seen:
                seen.add(o.ip)
                out.append(o.ip)
    return out


def _satisfy(doc, spec: AddSpec, plan: AddPlan, tgt: Target, dst_node: str, counters: dict) -> tuple[Net, object]:
    """Make dev -> dst_node work (adding ACL permits / routes). Returns the final (Net, Verdict)."""
    for _ in range(MAX_FIX_ROUNDS):
        net = _net(doc)
        v = net.state().probe(spec.name, dst_node, tgt.proto, tgt.port)
        if v.ok:
            return net, v
        f = v.fail or {}
        kind, node = f.get("kind"), f.get("node")
        if kind == "acl":
            src, dst = f.get("src"), f.get("dst")
            rule = {"action": "permit", "src": f"{src}/32", "dst": f"{dst}/32"}
            if tgt.port:
                rule.update({"proto": tgt.proto or "tcp", "port": tgt.port})
            elif tgt.proto:
                rule["proto"] = tgt.proto
            rule["comment"] = f"topolab: allow {spec.name} to {tgt.label()}"
            _add_rule(doc, net, node, rule, plan, counters, True, f"permit {src} -> {dst}" + (f" {rule.get('proto', '')}/{tgt.port}" if tgt.port else "") +
                      f" (was blocked by {node}'s ACL)", at_front=True)
            continue
        if kind in ("no-route", "nexthop"):
            dst = f["dst"]
            prefix = _subnet_for(net, dst)
            fixed = False
            for cand in _candidates_for(net, node):
                trial = f"{'return route' if f.get('leg') == 'reply' else 'route'} for {tgt.label()}"
                n = _node(doc, node)
                routes = _ensure_list(n, "routes")
                routes.append(_flow({"prefix": prefix, "via": cand}))
                try:
                    v2 = _net(doc).state().probe(spec.name, dst_node, tgt.proto, tgt.port)
                except PlanError:
                    v2 = None
                routes.pop()
                if v2 is not None and (v2.ok or (v2.fail and (v2.fail.get("node"), v2.fail.get("kind")) != (node, kind))):
                    _add_route(doc, node, prefix, cand, plan, net, trial)
                    fixed = True
                    break
            if fixed:
                continue
        plan.unresolved.append(f"{spec.name} -> {tgt.label()}: {v.reason}")
        return net, v
    plan.unresolved.append(f"{spec.name} -> {tgt.label()}: still failing after {MAX_FIX_ROUNDS} automatic fixes")
    return _net(doc), net.state().probe(spec.name, dst_node, tgt.proto, tgt.port)


def _block(doc, spec: AddSpec, plan: AddPlan, tgt: Target, dst_nodes: list, counters: dict) -> None:
    """Make dev -> each of dst_nodes fail, with deny rules on the nearest firewall/router (and its HA peers)."""
    made = set()
    for _ in range(len(dst_nodes) + 3):
        net = _net(doc)
        st = net.state()
        open_ = [(d, st.probe(spec.name, d, tgt.proto, tgt.port)) for d in dst_nodes]
        open_ = [(d, v) for d, v in open_ if v.ok]
        if not open_:
            return
        dst_node, v = open_[0]
        hops = v.path[1:-1]
        enforce = next((h for h in hops if net.nodes[h].role == "firewall"), None) or next((h for h in hops if net.forwards(h)), None)
        if enforce is None:
            plan.unresolved.append(f"{spec.name} must not reach {dst_node}, but they share one network (no router in between). "
                                   f"Put the device in a different VLAN or enable port isolation / private VLAN on the switch.")
            dst_nodes = [d for d in dst_nodes if d != dst_node]
            continue
        me = _addr_of(net, spec.name)[0][0]
        if tgt.to.startswith("vlan:"):
            dst = net.vlans[int(tgt.to[5:])].subnet
        else:
            dst = f"{v.dst_ip or _addr_of(net, dst_node)[0][0]}/32"
        key = (enforce, dst)
        if key in made:
            plan.unresolved.append(f"{spec.name} -> {dst_node} is still reachable after the deny rule on {enforce}: another path bypasses it")
            return
        made.add(key)
        rule = {"action": "deny", "src": f"{me}/32", "dst": dst, "comment": f"topolab: {spec.name} must not reach {tgt.label()}"}
        if tgt.port:
            rule.update({"proto": tgt.proto or "tcp", "port": tgt.port})
        _add_rule(doc, net, enforce, rule, plan, counters, False,
                  f"deny {me} -> {dst.split('/')[0]}" + (f" {tgt.proto or 'tcp'}/{tgt.port}" if tgt.port else "") + (f" ({dst})" if "/32" not in dst else ""), at_front=False)


# ---------------------------------------------------------------------------- main
def describe_topology(text: str) -> dict:
    """What the UI/CLI can offer: switches with free ports, VLANs, and nodes that can be targets."""
    net = _net(_load(text))
    linked = {(li.a_node, li.a_if) for li in net.links} | {(li.b_node, li.b_if) for li in net.links}
    switches = []
    for n in net.t.nodes:
        if n.role in ("switch", "olt") or (net.bridging(n.name) and not net.forwards(n.name)):
            free = [i.name for i in n.interfaces if i.type == "physical" and not i.lag and (n.name, i.name) not in linked and not i.shutdown]
            switches.append({"name": n.name, "role": n.role, "free_ports": free})
    vlans = [{"id": v.id, "name": v.name, "subnet": v.subnet or "", "gateway": v.gateway or ""} for v in net.t.vlans]
    targets = [{"name": n.name, "role": n.role} for n in net.t.nodes if not net.bridging(n.name) or net.forwards(n.name)]
    return {"switches": switches, "vlans": vlans, "targets": targets}


def plan_add(text: str, spec: AddSpec) -> AddPlan:
    tpl = catalog.get(spec.template)
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", spec.name or ""):
        raise PlanError("name must be letters, digits, '-', '_' or '.' and start with a letter or digit")
    doc = _load(text)
    net0 = _net(doc)
    if spec.name in net0.nodes:
        raise PlanError(f"a node called {spec.name!r} already exists")
    if spec.switch not in net0.nodes:
        raise PlanError(f"unknown switch {spec.switch!r}; nodes: {', '.join(sorted(net0.nodes))}")
    if not net0.bridging(spec.switch) and net0.nodes[spec.switch].role not in ("switch", "olt"):
        raise PlanError(f"{spec.switch} is not a switch; a device must plug into a bridging node")
    overlap = {t.to for t in spec.reach} & {t.to for t in spec.deny}
    if overlap:
        raise PlanError(f"{sorted(overlap)} appear in both 'can reach' and 'must not reach'")

    plan = AddPlan(name=spec.name, switch=spec.switch)
    trunk = tpl.attach == "trunk"
    if trunk:
        vids = list(dict.fromkeys(spec.vlans or ([spec.vlan] if spec.vlan else [])))
        if not vids:
            raise PlanError(f"{tpl.label} needs VLANs: pass `vlans` (first one = management)")
        mgmt = vids[0]
    else:
        if spec.vlan is None:
            hint = next((v.id for v in net0.t.vlans for h in tpl.vlan_hints if h in v.name.lower()), None)
            if hint is None:
                raise PlanError(f"choose a network: VLAN ids defined are {sorted(net0.vlans)}")
            spec.vlan = hint
        vids, mgmt = [spec.vlan], spec.vlan
    for v in vids:
        _vlan(net0, v)
    plan.vlan = mgmt

    ip, plen, gw = _free_ip(net0, mgmt, spec.ip)
    plan.address, plan.gateway = f"{ip}/{plen}", gw
    if not gw:
        plan.warnings.append(f"VLAN {mgmt} has no `gateway:`; the device will only reach its own network")

    port, new_port = _pick_port(doc, net0, spec.switch, spec.port, tpl.attach)
    plan.port, plan.new_port = port, new_port

    # --- switch port
    sw = _node(doc, spec.switch)
    pdesc = {"name": port, "mode": tpl.attach, "media": tpl.media}
    if trunk:
        pdesc.update({"allowed": vids})
        if spec.native:
            pdesc["native"] = spec.native
    else:
        pdesc["vlan"] = mgmt
    if new_port:
        _ensure_list(sw, "interfaces").append(_flow(pdesc))
        plan.changes.append(Change(spec.switch, "port", f"new port {port}: {tpl.attach} " + (f"VLANs {vids}" if trunk else f"access VLAN {mgmt}")))
        plan.warnings.append(f"{spec.switch}:{port} is a NEW port in the model: confirm that physical port exists and is free")
    else:
        ent = _iface(sw, port)
        for k in ("mode", "vlan", "allowed", "native"):
            if k in ent:
                del ent[k]
        for k, val in pdesc.items():
            if k != "name":
                ent[k] = _flow(val)
        plan.changes.append(Change(spec.switch, "port", f"reconfigure free port {port}: {tpl.attach} " + (f"VLANs {vids}" if trunk else f"access VLAN {mgmt}")))

    # --- the device
    if trunk:
        node = {"name": spec.name, "role": tpl.role, "description": f"{tpl.label} (added with topolab)",
                "interfaces": [_flow({"name": "uplink", "mode": "trunk", "allowed": vids, **({"native": spec.native} if spec.native else {})})],
                "svis": [_flow({"vlan": mgmt, "addresses": [f"{ip}/{plen}"]})]}
        far_if = "uplink"
    else:
        node = {"name": spec.name, "role": tpl.role, "description": f"{tpl.label} (added with topolab)",
                "interfaces": [_flow({"name": "eth0", "addresses": [f"{ip}/{plen}"]})]}
        far_if = "eth0"
    if gw:
        node["gateway"] = gw
    if tpl.services:
        node["services"] = [_flow({"name": n, "port": p, "proto": pr}) for n, p, pr in tpl.services]
    doc["nodes"].append(_flow_node(node))
    plan.changes.append(Change(spec.name, "node", f"new {tpl.label} {spec.name}: {ip}/{plen}" + (f", gateway {gw}" if gw else "")))
    lid = _next_link_id(doc)
    _ensure_list(doc, "links").append(_flow({"id": lid, "a": f"{spec.switch}:{port}", "b": f"{spec.name}:{far_if}", "role": "trunk" if trunk else "access"}))
    plan.changes.append(Change(spec.name, "link", f"cable {lid}: {spec.switch}:{port} <-> {spec.name}:{far_if}"))

    # --- carry the VLANs across the switch fabric
    net1 = _net(doc)
    for v in vids:
        missing = _propagate(doc, net1, spec.switch, v, spec.name, plan)
        if missing:
            _create_vlan_interfaces(doc, net1, missing, v, plan)
    plan.changes.sort(key=lambda c: {"node": 0, "link": 1, "port": 2, "trunk": 3, "vlan-if": 4}.get(c.kind, 5))

    # --- wishes
    counters: dict = {}
    results = []
    for t in spec.reach:
        for dst in _targets_nodes(_net(doc), t, spec.name):
            net, v = _satisfy(doc, spec, plan, t, dst, counters)
            results.append(("reach", t, dst, v))
    for t in spec.deny:
        dsts = _targets_nodes(_net(doc), t, spec.name)
        _block(doc, spec, plan, t, dsts, counters)
        results += [("deny", t, d, None) for d in dsts]

    # --- evaluate
    netf = _net(doc)
    st = netf.state()
    for mode, t, dst, _ in results:
        v = st.probe(spec.name, dst, t.proto, t.port)
        entry = {"mode": mode, "target": t.label(), "node": dst, "satisfied": v.ok == (mode == "reach"),
                 "reachable": v.ok, "path": v.path, "reason": v.reason if not v.ok else ""}
        if v.ok and mode == "reach":
            entry["resilience"] = _resilience(netf, spec.name, dst, v.path, spec.switch, t)
        plan.access.append(entry)
    reach_ok, blocked = [], []
    for n in netf.t.nodes:
        if n.name == spec.name or (not _addr_of(netf, n.name)):
            continue
        (reach_ok if st.probe(spec.name, n.name).ok else blocked).append(n.name)
    plan.summary = {"reachable": reach_ok, "blocked": blocked}

    # --- regressions and new problems
    before = {i.name: net0.state().probe(i.from_, i.to, i.proto, i.port).ok == (i.expect == "reachable") for i in resolve_intents(net0)}
    after = {i.name: st.probe(i.from_, i.to, i.proto, i.port).ok == (i.expect == "reachable") for i in resolve_intents(netf) if i.name in before}
    plan.regressions = [n for n, ok in before.items() if ok and not after.get(n, True)]
    old = {(d.code, d.where, d.message) for d in validate(net0.t)}
    plan.new_problems = [d.as_dict() for d in validate(netf.t) if (d.code, d.where, d.message) not in old and d.level != "info"]
    if plan.regressions:
        plan.warnings.append(f"this change breaks existing intents: {', '.join(plan.regressions)}")
    plan.ok = not plan.unresolved and not plan.regressions and all(a["satisfied"] for a in plan.access) and not any(p["level"] == "error" for p in plan.new_problems)

    plan.new_yaml = _dump(doc)
    from .guide import build_steps
    plan.steps = build_steps(plan, netf, spec, tpl)
    return plan


def _flow_node(d: dict):
    m = CommentedMap()
    for k, v in d.items():
        m[k] = CommentedSeq(v) if isinstance(v, list) else v
    return m


def _resilience(net: Net, dev: str, dst: str, path: list, switch: str, t: Target) -> list:
    out = []
    for f in dict.fromkeys([switch] + list(path[1:-1])):
        v = net.state(failed_nodes=[f]).probe(dev, dst, t.proto, t.port)
        out.append({"if_fails": f, "still_works": v.ok, "via": v.path if v.ok else [], "reason": "" if v.ok else v.reason})
    return out


def to_markdown(p: AddPlan) -> str:
    L = [f"# Add {p.name}", "",
         f"**{p.name}** -> `{p.switch}:{p.port}`{' (new port)' if p.new_port else ''}, VLAN {p.vlan}, address `{p.address}`"
         + (f", gateway `{p.gateway}`" if p.gateway else ""), ""]
    L.append("**Verdict:** " + ("everything requested works" if p.ok else "needs attention (see below)"))
    for w in p.warnings:
        L.append(f"- warning: {w}")
    for u in p.unresolved:
        L.append(f"- NOT RESOLVED: {u}")
    if p.new_problems:
        L += ["", "## New design problems"] + [f"- {d['level']} {d['code']}: {d['message']}" for d in p.new_problems]
    L += ["", "## Setup guide"]
    for i, s in enumerate(p.steps, 1):
        L += ["", f"### {i}. {s.where}: {s.title}"] + [f"- {x}" for x in s.detail]
        for c in s.commands:
            L += ["", f"{c['label']}:", "```", c["text"], "```"]
    L += ["", "## What the device will be able to reach"]
    for a in p.access:
        mark = "OK" if a["satisfied"] else "FAIL"
        L.append(f"- [{mark}] {'can reach' if a['mode'] == 'reach' else 'must not reach'} {a['target']}: "
                 + (" -> ".join(a["path"]) if a["reachable"] else f"unreachable ({a['reason']})"))
        for r in a.get("resilience", []):
            L.append(f"    - if {r['if_fails']} fails: " + ("still works via " + " -> ".join(r["via"]) if r["still_works"] else "OUTAGE"))
    L += ["", f"Reachable: {', '.join(p.summary.get('reachable', [])) or 'none'}", f"Not reachable: {', '.join(p.summary.get('blocked', [])) or 'none'}"]
    L += ["", "## Changes made to the topology"] + [f"- {c.node}: {c.text}" + (" **(opens access: review)**" if c.security else "") for c in p.changes]
    return "\n".join(L) + "\n"
