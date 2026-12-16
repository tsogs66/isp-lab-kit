"""Exporters: Containerlab (real nodes) and Mermaid (diagram).

Containerlab export status: generates a valid-looking `.clab.yml` and per-node `exec` setup (bridges, VLANs, bonds,
addresses, routes) for Linux-family nodes. RouterOS/VyOS nodes get the right kind and links but need native
config (labelled TODO). pfSense/OPNsense have no container image: they become Linux stand-ins (flagged).
It has NOT been run against a live containerlab in this repo yet; treat it as a tested generator, not a tested lab.
"""
from __future__ import annotations

import re

import yaml

from .net import Net

SWITCH_IMAGE = "ghcr.io/srl-labs/network-multitool"
FRR_IMAGE = "quay.io/frrouting/frr:10.2.1"
DEFAULTS = {  # kind -> (clab kind, image)
    "linux": ("linux", SWITCH_IMAGE),
    "ovs": ("linux", SWITCH_IMAGE),
    "frr": ("linux", FRR_IMAGE),
    "vyos": ("vyosnetworks_vyos", "vyos:latest"),
    "routeros": ("mikrotik_ros", "vrnetlab/mikrotik_routeros:latest"),
    "pfsense": ("linux", SWITCH_IMAGE),
    "opnsense": ("linux", SWITCH_IMAGE),
    "generic": ("linux", SWITCH_IMAGE),
}
STAND_IN = {"pfsense", "opnsense"}


def _kind(n) -> str:
    if n.kind:
        return n.kind
    return {"router": "frr", "isp": "frr", "internet": "frr", "bng": "routeros"}.get(n.role, "linux")


def _ifname(kind: str, idx: int) -> str:
    return f"ether{idx + 2}" if kind == "routeros" else f"eth{idx + 1}"


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9-]", "-", s.lower()).strip("-") or "lab"


def to_containerlab(net: Net) -> tuple[dict, list[str]]:
    notes: list[str] = []
    ifmap: dict = {}
    physical: dict = {}
    for n in net.t.nodes:
        k = _kind(n)
        phys = [i for i in n.interfaces if i.type == "physical"]
        physical[n.name] = phys
        for idx, i in enumerate(phys):
            ifmap[(n.name, i.name)] = _ifname(k, idx)
    nodes = {}
    for n in net.t.nodes:
        k = _kind(n)
        ckind, image = DEFAULTS[k]
        if n.image:
            image = n.image
        if k in STAND_IN:
            notes.append(f"{n.name}: no container image for {k}; exported as a Linux stand-in (VIPs/firewall not configured)")
        exec_ = _linux_exec(net, n, ifmap) if ckind == "linux" else []
        d = {"kind": ckind, "image": image}
        if exec_:
            d["exec"] = exec_
        d["labels"] = {"topolab.role": n.role, **({"topolab.todo": "native-config"} if ckind != "linux" else {})}
        if ckind != "linux":
            notes.append(f"{n.name}: {k} needs native configuration (only links are generated)")
        if k == "frr" and n.role in ("router", "isp", "internet"):
            d["binds"] = []
        nodes[n.name] = d
    links = []
    for li in net.links:
        if not li.resolved:
            continue
        links.append({"endpoints": [f"{li.a_node}:{ifmap[(li.a_node, li.a_if)]}", f"{li.b_node}:{ifmap[(li.b_node, li.b_if)]}"]})
    for d in nodes.values():
        if d.get("binds") == []:
            d.pop("binds")
    return {"name": _slug(net.t.meta.name), "topology": {"nodes": nodes, "links": links}}, notes


def _dev(net: Net, node, eff, ifmap) -> str:
    return eff.name if eff.type == "lag" else ifmap[(node.name, eff.name)]


def _linux_exec(net: Net, n, ifmap, lacp: str = "802.3ad") -> list[str]:
    cmds: list[str] = []
    linked = {(li.a_node, li.a_if) for li in net.links if li.resolved} | {(li.b_node, li.b_if) for li in net.links if li.resolved}
    ports = [i for i in n.interfaces if i.type == "physical" and (n.name, i.name) in linked and (n.name, i.name) in ifmap]
    for lag in (i for i in n.interfaces if i.type == "lag"):
        mode = {"lacp": lacp, "active-backup": "active-backup", "static": "balance-xor"}[lag.lag_mode]
        cmds.append(f"ip link add {lag.name} type bond mode {mode} miimon 100")
        for m in net.members(n.name, lag.name):
            if (n.name, m.name) in linked and (n.name, m.name) in ifmap:
                d = ifmap[(n.name, m.name)]
                cmds += [f"ip link set {d} down", f"ip link set {d} master {lag.name}"]
        cmds.append(f"ip link set {lag.name} up")
    for p in ports:
        if not p.lag:
            cmds.append(f"ip link set {ifmap[(n.name, p.name)]} up")
    logical = [i for i in n.interfaces if (i.type == "lag" or not i.lag) and (i.type == "lag" or (n.name, i.name) in linked)]
    bridged = [i for i in logical if i.mode in ("access", "trunk")]
    if bridged or n.svis:
        cmds += ["ip link add br0 type bridge vlan_filtering 1 vlan_default_pvid 0", "ip link set br0 up"]
        for i in bridged:
            dev = _dev(net, n, i, ifmap)
            cmds.append(f"ip link set {dev} master br0")
            cmds.append(f"bridge vlan del dev {dev} vid 1 2>/dev/null || true")
            if i.mode == "access":
                cmds.append(f"bridge vlan add dev {dev} vid {i.vlan} pvid untagged")
            else:
                vids = sorted(net.universe) if i.allowed == "all" else sorted(i.allowed)
                for v in vids:
                    if v != i.native:
                        cmds.append(f"bridge vlan add dev {dev} vid {v}")
                if i.native:
                    cmds.append(f"bridge vlan add dev {dev} vid {i.native} pvid untagged")
        for s in n.svis:
            cmds += [f"bridge vlan add dev br0 vid {s.vlan} self",
                     f"ip link add link br0 name br0.{s.vlan} type vlan id {s.vlan}",
                     f"ip link set br0.{s.vlan} up"]
            cmds += [f"ip addr add {a} dev br0.{s.vlan}" for a in s.addresses]
            cmds += [f"ip addr add {v}/32 dev br0.{s.vlan}  # VIP: needs keepalived/VRRP for failover" for v in s.vips]
    for i in logical:
        if i.mode != "routed":
            continue
        dev = _dev(net, n, i, ifmap)
        cmds += [f"ip addr add {a} dev {dev}" for a in i.addresses]
        cmds += [f"ip addr add {v}/32 dev {dev}  # VIP: needs keepalived/VRRP for failover" for v in i.vips]
        for s in i.subinterfaces:
            sd = f"{dev}.{s.vlan}"
            cmds += [f"ip link add link {dev} name {sd} type vlan id {s.vlan}", f"ip link set {sd} up"]
            cmds += [f"ip addr add {a} dev {sd}" for a in s.addresses]
            cmds += [f"ip addr add {v}/32 dev {sd}  # VIP: needs keepalived/VRRP for failover" for v in s.vips]
    if net.forwards(n.name):
        cmds.append("sysctl -w net.ipv4.ip_forward=1")
    if n.gateway:
        cmds.append(f"ip route replace default via {n.gateway}")
    if n.gateway6:
        cmds.append(f"ip -6 route replace default via {n.gateway6}")
    cmds += [f"ip route replace blackhole {r.prefix} metric {r.metric or 1}" if r.discard else f"ip route replace {r.prefix} via {r.via} metric {r.metric or 1}"
             for r in n.routes]
    for x in n.nat:
        eff = next((i for i in n.interfaces if i.name == x), None)
        if eff is not None:
            cmds.append(f"iptables -t nat -A POSTROUTING -o {_dev(net, n, eff, ifmap)} -j MASQUERADE")
    if n.acl or n.acl_default == "deny":
        cmds.append("iptables -A FORWARD -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT")
        for r in n.acl:
            c = "iptables -A FORWARD"
            if r.src != "any":
                c += f" -s {r.src}"
            if r.dst != "any":
                c += f" -d {r.dst}"
            if r.proto:
                c += f" -p {r.proto}"
            if r.port is not None:
                c += f" -p {r.proto or 'tcp'} --dport {r.port}" if not r.proto else f" --dport {r.port}"
            cmds.append(c + f" -j {'ACCEPT' if r.action == 'permit' else 'DROP'}")
        if n.acl_default == "deny":
            cmds.append("iptables -P FORWARD DROP")
    return cmds


def dump_containerlab(net: Net) -> tuple[str, list[str]]:
    d, notes = to_containerlab(net)
    return yaml.safe_dump(d, sort_keys=False, width=120), notes


ROLE_SHAPE = {"switch": "([{}])", "olt": "([{}])", "router": "{{{{{}}}}}", "firewall": "{{{{{}}}}}", "bng": "{{{{{}}}}}", "isp": "[/{}/]",
              "internet": "((({})))", "server": "[({})]", "host": "[{}]", "client": "[{}]", "cpe": "[{}]"}
LINK_STYLE = {"isp": "==>", "ha": "-.-", "isl": "===", "trunk": "===", "pon": "-.->"}


def to_mermaid(net: Net) -> str:
    lines = ["graph LR"]
    for n in net.t.nodes:
        nid = re.sub(r"[^A-Za-z0-9]", "_", n.name)
        lines.append(f"  {nid}{ROLE_SHAPE.get(n.role, '[{}]').format(chr(34) + n.name + chr(34))}")
    for li in net.links:
        if not li.resolved:
            continue
        a, b = (re.sub(r"[^A-Za-z0-9]", "_", x) for x in (li.a_node, li.b_node))
        arrow = LINK_STYLE.get(li.link.role or "", "---")
        label = f"{li.id} {li.link.role or ''}".strip()
        lines.append(f'  {a} {arrow}|"{label}"| {b}')
    return "\n".join(lines)
