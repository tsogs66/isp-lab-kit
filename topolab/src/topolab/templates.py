"""Starter topologies for `topolab new`: a small office, a dual-WAN edge, a redundant campus and a leaf-spine fabric.

Each one is a reference design to edit, not a recommendation for your network: the addresses are examples (documentation ranges and
10.0.0.0/8), and every template is checked by the tests to load with no error or warning and to satisfy its own intents and failure scenarios.
"""
from __future__ import annotations

import textwrap
from dataclasses import dataclass
from typing import Callable

import yaml


class TemplateError(ValueError):
    pass


@dataclass(frozen=True)
class Template:
    name: str
    summary: str
    size_label: str          # what `size` counts
    size_min: int
    size_max: int
    size_default: int
    build: Callable[[int], tuple]      # size -> (document dict, header comment)


def _emit(doc: dict, header: str) -> str:
    body = yaml.safe_dump(doc, sort_keys=False, default_flow_style=None, width=1000, allow_unicode=True)
    # a blank line before each top-level section keeps a generated file readable
    out, first = [], True
    for line in body.splitlines():
        if line and not line[0].isspace() and not line.startswith("-") and not first:
            out.append("")
        first = False
        out.append(line)
    lines = []
    for x in header.strip().splitlines():
        lines += textwrap.wrap(x, 110) or [""]
    return "".join(f"# {x}\n" if x else "#\n" for x in lines) + "\n".join(out) + "\n"


def _host(name, role, ip, gw, port="eth0"):
    return {"name": name, "role": role, "gateway": gw, "interfaces": [{"name": port, "addresses": [ip]}]}


# ---------------------------------------------------------------------------- small office
def small_office(hosts: int):
    vlans = [(10, "users", "10.10.10"), (20, "servers", "10.10.20"), (30, "guest", "10.10.30")]
    sw_ports = [{"name": "up", "mode": "trunk", "allowed": [10, 20, 30]}]
    nodes, links, n = [], [], 0
    nodes.append({"name": "internet", "role": "internet", "gateway": "203.0.113.2", "interfaces": [{"name": "eth0", "addresses": ["203.0.113.1/30"]}]})
    nodes.append({
        "name": "fw", "role": "firewall",
        "interfaces": [{"name": "wan", "addresses": ["203.0.113.2/30"]},
                       {"name": "lan", "mode": "routed", "subinterfaces": [{"vlan": v, "addresses": [f"{p}.1/24"]} for v, _, p in vlans]}],
        "routes": [{"prefix": "0.0.0.0/0", "via": "203.0.113.1"}],
        "nat": ["wan"],
        "acl": [{"action": "deny", "src": "10.10.30.0/24", "dst": "10.10.10.0/24", "comment": "guests cannot reach the office"},
                {"action": "deny", "src": "10.10.30.0/24", "dst": "10.10.20.0/24", "comment": "guests cannot reach the servers"}],
    })
    nodes.append({"name": "sw", "role": "switch", "interfaces": sw_ports})
    links += [{"id": "wan", "a": "fw:wan", "b": "internet:eth0", "role": "isp"}, {"id": "uplink", "a": "fw:lan", "b": "sw:up", "role": "trunk"}]
    first = {}
    for v, label, p in vlans:
        for k in range(1, hosts + 1):
            host = {10: f"pc{k}", 20: f"srv{k}", 30: f"guest{k}"}[v]
            port = {10: f"u{k}", 20: f"s{k}", 30: f"g{k}"}[v]
            sw_ports.append({"name": port, "mode": "access", "vlan": v})
            nodes.append(_host(host, "server" if v == 20 else "client", f"{p}.{10 + k}/24", f"{p}.1"))
            links.append({"id": f"c{n}", "a": f"{host}:eth0", "b": f"sw:{port}"})
            first.setdefault(v, host)
            n += 1
    doc = {"meta": {"name": "small-office", "description": f"Small office: one firewall, one switch, three VLANs, {hosts} host(s) in each"},
           "vlans": [{"id": v, "name": name, "subnet": f"{p}.0/24", "gateway": f"{p}.1"} for v, name, p in vlans],
           "nodes": nodes, "links": links,
           "intents": [{"name": "office reaches the internet", "from": "pc1", "to": "internet", "proto": "tcp", "port": 443},
                       {"name": "office reaches the servers", "from": "pc1", "to": "srv1"},
                       {"name": "guests reach the internet", "from": "guest1", "to": "internet", "proto": "tcp", "port": 443},
                       {"name": "guests are kept off the servers", "from": "guest1", "to": "srv1", "expect": "unreachable"},
                       {"name": "guests are kept off the office", "from": "guest1", "to": "pc1", "expect": "unreachable"}]}
    return doc, ("Small office: a firewall with NAT to the internet, router-on-a-stick to one switch, three VLANs (users, servers, guest) "
                 "and guests blocked from the other two.\nTry: topolab validate, topolab trace guest1 srv1, topolab config fw --vendor vyos")


# ---------------------------------------------------------------------------- dual WAN
def dual_wan(hosts: int):
    nodes = [
        {"name": "internet", "role": "internet", "interfaces": [{"name": "a", "addresses": ["192.0.2.2/30"]}, {"name": "b", "addresses": ["192.0.2.6/30"]}],
         "routes": [{"prefix": "198.51.100.0/30", "via": "192.0.2.1"}, {"prefix": "198.51.100.4/30", "via": "192.0.2.5"}]},
        {"name": "isp-a", "role": "router", "interfaces": [{"name": "up", "addresses": ["192.0.2.1/30"]}, {"name": "cust", "addresses": ["198.51.100.1/30"]}],
         "routes": [{"prefix": "0.0.0.0/0", "via": "192.0.2.2"}]},
        {"name": "isp-b", "role": "router", "interfaces": [{"name": "up", "addresses": ["192.0.2.5/30"]}, {"name": "cust", "addresses": ["198.51.100.5/30"]}],
         "routes": [{"prefix": "0.0.0.0/0", "via": "192.0.2.6"}]},
        {"name": "edge", "role": "router",
         "interfaces": [{"name": "wan1", "addresses": ["198.51.100.2/30"]}, {"name": "wan2", "addresses": ["198.51.100.6/30"]}, {"name": "lan", "addresses": ["10.20.0.1/24"]}],
         "routes": [{"prefix": "0.0.0.0/0", "via": "198.51.100.1", "distance": 1, "monitor": "192.0.2.2"},
                    {"prefix": "0.0.0.0/0", "via": "198.51.100.5", "distance": 10, "monitor": "192.0.2.6"}],
         "nat": ["wan1", "wan2"]},
        {"name": "sw", "role": "switch", "interfaces": [{"name": "up", "mode": "access", "vlan": 1}] + [{"name": f"p{k}", "mode": "access", "vlan": 1} for k in range(1, hosts + 1)]},
    ]
    links = [{"id": "a-up", "a": "isp-a:up", "b": "internet:a", "role": "uplink"}, {"id": "b-up", "a": "isp-b:up", "b": "internet:b", "role": "uplink"},
             {"id": "wan1", "a": "edge:wan1", "b": "isp-a:cust", "role": "isp"}, {"id": "wan2", "a": "edge:wan2", "b": "isp-b:cust", "role": "isp"},
             {"id": "lan", "a": "edge:lan", "b": "sw:up"}]
    for k in range(1, hosts + 1):
        nodes.append(_host(f"pc{k}", "client", f"10.20.0.{10 + k}/24", "10.20.0.1"))
        links.append({"id": f"c{k}", "a": f"pc{k}:eth0", "b": f"sw:p{k}"})
    doc = {"meta": {"name": "dual-wan", "description": f"Dual-WAN edge: primary and floating backup default route, {hosts} host(s)"},
           "nodes": nodes, "links": links,
           "intents": [{"name": "pc1 reaches the internet", "from": "pc1", "to": "internet", "proto": "tcp", "port": 443}],
           "scenarios": [{"name": "primary ISP down", "description": "traffic moves to the backup WAN", "fail": ["node:isp-a"], "expect": [{"intent": "pc1 reaches the internet", "max_outage_ms": 5000}]},
                         {"name": "backup ISP down", "fail": ["node:isp-b"], "expect": [{"intent": "pc1 reaches the internet"}]},
                         {"name": "primary WAN cable cut", "fail": ["link:wan1"], "expect": [{"intent": "pc1 reaches the internet"}]}]}
    return doc, ("Dual-WAN edge: two ISPs, a primary default route and a floating backup (higher distance) that monitors the far side, masquerade on both WANs.\n"
                 "Try: topolab scenario, topolab convergence, topolab trace pc1 internet --fail-node isp-a")


# ---------------------------------------------------------------------------- campus
def campus(access: int):
    acc_names = [f"acc{k}" for k in range(1, access + 1)]
    nodes = [
        {"name": "core1", "role": "switch", "forwards": True, "ha_group": "core", "stp": {"enabled": True, "priority": 4096},
         "svis": [{"vlan": 10, "addresses": ["10.30.10.2/24"], "vips": ["10.30.10.1"]}],
         "interfaces": [{"name": "x", "mode": "trunk", "allowed": [10]}] + [{"name": f"d{k}", "mode": "trunk", "allowed": [10]} for k in range(1, access + 1)]},
        {"name": "core2", "role": "switch", "forwards": True, "ha_group": "core", "stp": {"enabled": True, "priority": 8192},
         "svis": [{"vlan": 10, "addresses": ["10.30.10.3/24"], "vips": ["10.30.10.1"]}],
         "interfaces": [{"name": "x", "mode": "trunk", "allowed": [10]}] + [{"name": f"d{k}", "mode": "trunk", "allowed": [10]} for k in range(1, access + 1)]},
    ]
    links = [{"id": "core-x", "a": "core1:x", "b": "core2:x", "role": "isl"}]
    for k, a in enumerate(acc_names, 1):
        nodes.append({"name": a, "role": "switch", "stp": {"enabled": True, "priority": 32768, "bpdu_guard": ["host"], "edge_ports": ["host"]},
                      "interfaces": [{"name": "up1", "mode": "trunk", "allowed": [10]}, {"name": "up2", "mode": "trunk", "allowed": [10]}, {"name": "host", "mode": "access", "vlan": 10}]})
        nodes.append(_host(f"pc{k}", "client", f"10.30.10.{10 + k}/24", "10.30.10.1"))
        links += [{"id": f"{a}-1", "a": f"{a}:up1", "b": f"core1:d{k}", "role": "trunk"}, {"id": f"{a}-2", "a": f"{a}:up2", "b": f"core2:d{k}", "role": "trunk"},
                  {"id": f"{a}-pc", "a": f"pc{k}:eth0", "b": f"{a}:host"}]
    intents = [{"name": f"pc{k} reaches pc1", "from": f"pc{k}", "to": "pc1"} for k in range(2, access + 1)]
    doc = {"meta": {"name": "campus", "description": f"Campus: two core switches (VRRP gateway), {access} access switches with two uplinks each, RSTP"},
           "vlans": [{"id": 10, "name": "users", "subnet": "10.30.10.0/24", "gateway": "10.30.10.1"}],
           "ha_groups": [{"name": "core", "protocol": "vrrp", "members": ["core1", "core2"], "track_links": True}],
           "nodes": nodes, "links": links, "intents": intents,
           "scenarios": [{"name": "core1 fails", "fail": ["node:core1"], "expect": [{"intent": i["name"]} for i in intents]},
                         {"name": "core2 fails", "fail": ["node:core2"], "expect": [{"intent": i["name"]} for i in intents]}]}
    return doc, ("Campus: two core switches share the user gateway (VRRP) and carry the spanning-tree root, every access switch has an uplink to each, "
                 "host ports are edge ports with BPDU guard.\nTry: topolab stp, topolab scenario, topolab blast")


# ---------------------------------------------------------------------------- leaf-spine
def leaf_spine(leaves: int):
    spines = 2
    nodes, links, intents = [], [], []
    for j in range(1, spines + 1):
        nodes.append({"name": f"spine{j}", "role": "router",
                      "interfaces": [{"name": f"l{i}", "addresses": [f"10.0.{j}.{4 * i - 3}/30"]} for i in range(1, leaves + 1)],
                      "bgp": {"asn": 65000, "maximum_paths": 2,
                              "neighbors": [{"peer": f"10.0.{j}.{4 * i - 2}", "remote_as": 65000 + i, "relationship": "customer"} for i in range(1, leaves + 1)]}})
    for i in range(1, leaves + 1):
        nodes.append({"name": f"leaf{i}", "role": "router",
                      "interfaces": [{"name": f"s{j}", "addresses": [f"10.0.{j}.{4 * i - 2}/30"]} for j in range(1, spines + 1)] + [{"name": "lan", "addresses": [f"10.1.{i}.1/24"]}],
                      "bgp": {"asn": 65000 + i, "networks": [f"10.1.{i}.0/24"], "maximum_paths": 2,
                              "neighbors": [{"peer": f"10.0.{j}.{4 * i - 3}", "remote_as": 65000, "relationship": "provider"} for j in range(1, spines + 1)]}})
        nodes.append(_host(f"host{i}", "server", f"10.1.{i}.10/24", f"10.1.{i}.1"))
        links.append({"id": f"h{i}", "a": f"leaf{i}:lan", "b": f"host{i}:eth0"})
        for j in range(1, spines + 1):
            links.append({"id": f"l{i}s{j}", "a": f"leaf{i}:s{j}", "b": f"spine{j}:l{i}", "role": "uplink"})
    for i in range(2, leaves + 1):
        intents.append({"name": f"host1 reaches host{i}", "from": "host1", "to": f"host{i}"})
    doc = {"meta": {"name": "leaf-spine", "description": f"Leaf-spine fabric: 2 spines (AS 65000), {leaves} leaves (AS 65001...), eBGP on every link, ECMP"},
           "nodes": nodes, "links": links, "intents": intents,
           "scenarios": [{"name": "spine1 fails", "fail": ["node:spine1"], "expect": [{"intent": i["name"]} for i in intents]},
                         {"name": "spine2 fails", "fail": ["node:spine2"], "expect": [{"intent": i["name"]} for i in intents]}]}
    return doc, ("Leaf-spine: every leaf peers eBGP with both spines (one AS per leaf, one shared spine AS), a /24 behind each leaf, ECMP across the spines.\n"
                 "Try: topolab routes, topolab trace host1 host2 --all, topolab scenario")


TEMPLATES = {t.name: t for t in (
    Template("small-office", "firewall, one switch, three VLANs, guests blocked from the office and servers", "hosts per VLAN", 1, 10, 2, small_office),
    Template("dual-wan", "edge router with a primary and a floating backup default route over two ISPs", "LAN hosts", 1, 20, 2, dual_wan),
    Template("campus", "two core switches with a shared (VRRP) gateway and dual-homed access switches running RSTP", "access switches", 2, 12, 3, campus),
    Template("leaf-spine", "two spines and N leaves, eBGP on every link, ECMP", "leaves", 2, 12, 4, leaf_spine),
)}


def names() -> list:
    return list(TEMPLATES)


def build(name: str, size: int | None = None) -> str:
    """The topology.yaml text of a template at the given size (its default when omitted)."""
    t = TEMPLATES.get(name)
    if t is None:
        raise TemplateError(f"unknown template {name!r}; use one of {', '.join(TEMPLATES)}")
    size = t.size_default if size is None else size
    if not isinstance(size, int) or isinstance(size, bool) or not t.size_min <= size <= t.size_max:
        raise TemplateError(f"{name}: size is the number of {t.size_label}, from {t.size_min} to {t.size_max}")
    doc, header = t.build(size)
    return _emit(doc, header)


def listing() -> list:
    return [{"name": t.name, "summary": t.summary, "size_label": t.size_label, "size_min": t.size_min, "size_max": t.size_max, "size_default": t.size_default}
            for t in TEMPLATES.values()]
