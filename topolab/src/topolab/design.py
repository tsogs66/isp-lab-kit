"""Turn a service profile into a starting topology.yaml: VLANs per role, a firewall with inter-VLAN rules, a switch, one node
per Proxmox guest (and one for the Docker host), a test PC, a WireGuard port forward, and the intents that prove the rules work.

It is a reference design to edit, not a recommendation for your network. The addresses are examples.
"""
from __future__ import annotations

import yaml

from .stacks import SERVICES, get, endpoints

# word used by the catalog -> (vlan id, name, subnet third octet)
VLANS = {
    "lan": (10, "LAN", 10), "service": (60, "SERVICES", 60), "storage": (70, "STORAGE", 70), "dmz": (80, "DMZ", 80),
    "subscriber": (90, "SUBSCRIBERS", 90), "automation": (100, "AUTOMATION", 100), "mgmt": (99, "MGMT", 99),
    "voice": (30, "VOICE", 30), "lab": (110, "LAB", 110),
}
CORE = {"pfsense", "opnsense", "vyos", "routeros-chr", "frr"}      # routers and firewalls: the design has its own firewall node
FILE_SERVERS = ("truenas", "omv", "samba")
SKIPPED_NOTE = "routers and firewalls from the catalog ({}) are not placed as hosts: the design has one firewall node you replace with yours"


def _subnet(word: str) -> str:
    return f"10.{VLANS[word][2]}.0"


def layout(ids: list[str]):
    """Where each service goes: (placed [(node, vlan word, services)], vlan words in use, node -> address, notes, non-lab docker ids)."""
    for i in ids:
        get(i)
    notes: list[str] = []
    placed: list[tuple[str, str, list]] = []          # (node name, vlan word, services)
    docker_all = [i for i in ids if SERVICES[i].kind == "docker"]
    docker = [i for i in docker_all if SERVICES[i].category != "lab"]
    docker_lab = [i for i in docker_all if SERVICES[i].category == "lab"]
    skipped = [i for i in ids if i in CORE]
    for i in ids:
        s = SERVICES[i]
        if i in CORE or s.kind == "docker" or i == "docker-host":
            continue
        word = s.vlan if s.vlan in VLANS else "service"
        placed.append((i, word, list(s.ports)))
    if docker or "docker-host" in ids:
        ports = []
        for i in docker:
            for _, p, pr in endpoints(SERVICES[i]):
                if (p, pr) not in {(x[1], x[2]) for x in ports}:
                    ports.append((i, p, pr))
        placed.append(("docker-host", "service", ports))
    if docker_lab:
        ports = []
        for i in docker_lab:
            for _, p, pr in endpoints(SERVICES[i]):
                if (p, pr) not in {(x[1], x[2]) for x in ports}:
                    ports.append((i, p, pr))
        placed.append(("docker-lab", "lab", ports))
        notes.append("docker-lab holds the deliberately vulnerable containers on the isolated LAB VLAN.")
    if skipped:
        notes.append(SKIPPED_NOTE.format(", ".join(skipped)))

    used = ["lan", "mgmt", "service"] + [w for w in VLANS if w not in ("lan", "mgmt", "service") and any(p[1] == w for p in placed)]
    host_n = {w: 9 for w in used}
    addr: dict[str, str] = {}
    for n, w, _ in placed:
        host_n[w] += 1
        addr[n] = f"{_subnet(w)}.{host_n[w]}"
    addr["pc1"] = f"{_subnet('lan')}.10"
    return placed, used, addr, notes, docker


def build(ids: list[str], name: str = "proxmox-lab") -> tuple[str, list[str]]:
    for i in ids:
        get(i)
    placed, used, addr, notes, docker = layout(ids)

    vlans = [{"id": VLANS[w][0], "name": VLANS[w][1], "subnet": f"{_subnet(w)}.0/24", "gateway": f"{_subnet(w)}.1"} for w in used]
    ids_used = [VLANS[w][0] for w in used]
    nodes = [
        {"name": "internet", "role": "internet", "interfaces": [{"name": "to-fw", "addresses": ["203.0.113.1/30"]}]},
        {"name": "fw", "role": "firewall", "kind": "pfsense", "nat": ["wan"], "acl_default": "permit",
         "routes": [{"prefix": "0.0.0.0/0", "via": "203.0.113.1"}],
         "interfaces": [{"name": "wan", "addresses": ["203.0.113.2/30"]},
                        {"name": "lan", "mode": "routed", "subinterfaces": [{"vlan": VLANS[w][0], "addresses": [f"{_subnet(w)}.1/24"]} for w in used]}]},
        {"name": "sw", "role": "switch", "kind": "ovs", "gateway": f"{_subnet('mgmt')}.1",
         "interfaces": [{"name": "p1", "mode": "trunk", "allowed": ids_used}],
         "svis": [{"vlan": 99, "addresses": [f"{_subnet('mgmt')}.2/24"]}]},
    ]
    links = [{"id": "C1", "a": "internet:to-fw", "b": "fw:wan", "role": "isp"},
             {"id": "C2", "a": "fw:lan", "b": "sw:p1", "role": "trunk"}]
    port = 1
    guests = [(n, w, svc) for n, w, svc in placed] + [("pc1", "lan", [])]
    for n, w, svc in guests:
        port += 1
        nodes[2]["interfaces"].append({"name": f"p{port}", "mode": "access", "vlan": VLANS[w][0]})
        node = {"name": n, "role": "client" if n == "pc1" else "server", "gateway": f"{_subnet(w)}.1",
                "interfaces": [{"name": "eth0", "addresses": [f"{addr[n]}/24"]}]}
        if svc:
            seen, out = set(), []
            for sname, p, pr in svc:
                if (p, pr) not in seen:
                    seen.add((p, pr))
                    out.append({"name": str(sname), "port": p, "proto": pr})
            node["services"] = out
        nodes.append(node)
        links.append({"id": f"C{port + 1}", "a": f"sw:p{port}", "b": f"{n}:eth0"})

    # inter-VLAN rules (first match wins; replies of permitted flows pass)
    rules = []
    if "storage" in used:
        rules += [{"action": "permit", "src": f"{_subnet('storage')}.0/24", "dst": f"{_subnet('service')}.0/24", "proto": "udp", "port": 53, "comment": "NAS asks DNS"},
                  {"action": "permit", "src": f"{_subnet('storage')}.0/24", "dst": f"{_subnet('service')}.0/24", "proto": "udp", "port": 123, "comment": "NAS asks time"},
                  {"action": "deny", "src": f"{_subnet('storage')}.0/24", "dst": "any", "comment": "storage starts no connections elsewhere"}]
    if "dmz" in used:
        rules += [{"action": "deny", "src": f"{_subnet('dmz')}.0/24", "dst": f"{_subnet('mgmt')}.0/24", "comment": "DMZ must not reach management"},
                  {"action": "deny", "src": f"{_subnet('dmz')}.0/24", "dst": f"{_subnet('storage')}.0/24" if "storage" in used else f"{_subnet('mgmt')}.0/24"}]
    if "lab" in used:
        for w in ("mgmt", "service", "storage", "lan", "dmz", "voice", "automation"):
            if w in used:
                rules.append({"action": "deny", "src": f"{_subnet('lab')}.0/24", "dst": f"{_subnet(w)}.0/24", "comment": f"practice lab must not reach {w}"})
    rules.append({"action": "deny", "src": f"{_subnet('lan')}.0/24", "dst": f"{_subnet('mgmt')}.0/24", "comment": "users do not manage the infrastructure"})
    nodes[1]["acl"] = rules

    intents = [{"name": "users-internet", "from": "pc1", "to": "internet"},
               {"name": "users-not-mgmt", "from": "pc1", "to": "sw", "expect": "unreachable"}]
    fs = next((n for n in FILE_SERVERS if n in addr), None)
    if fs:
        intents += [{"name": "users-file-share", "from": "pc1", "to": fs, "proto": "tcp", "port": 445},
                    {"name": "nas-no-internet", "from": fs, "to": "internet", "expect": "unreachable"}]
    if "toolbox" in addr:
        intents.append({"name": "toolbox-manages-switch", "from": "toolbox", "to": "sw"})
    if any(w == "dmz" for _, w, _ in placed):
        d = next(n for n, w, _ in placed if w == "dmz")
        intents.append({"name": "dmz-not-mgmt", "from": d, "to": "sw", "expect": "unreachable"})
    lab_nodes = [n for n, w, _ in placed if w == "lab"]
    if lab_nodes:
        intents.append({"name": "lab-not-mgmt", "from": lab_nodes[0], "to": "sw", "expect": "unreachable"})
        intents.append({"name": "lab-not-users", "from": lab_nodes[0], "to": "pc1", "expect": "unreachable"})
    if "wireguard" in docker:
        nodes[1]["port_forwards"] = [{"iface": "wan", "port": 51820, "proto": "udp", "to": addr["docker-host"]}]
        intents.append({"name": "vpn-reachable-from-internet", "from": "internet", "to": "docker-host", "proto": "udp", "port": 51820})
        notes.append("WireGuard UDP 51820 is forwarded to the Docker host; every other port stays closed.")
    doc = {"schema_version": 1, "meta": {"name": name, "description": "Generated by `topolab stack design`: a starting point for a Proxmox networking lab"},
           "vlans": vlans, "nodes": nodes, "links": links, "intents": intents}
    text = "# yaml-language-server: $schema=../schema/topology.schema.json\n# Generated by topolab. Example addresses; edit to match your network.\n" + \
        yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)
    return text, notes
