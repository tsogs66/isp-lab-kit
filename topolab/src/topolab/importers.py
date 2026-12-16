"""Import existing kit data into a topology skeleton."""
from __future__ import annotations

import json


def vlans_from_ipplan(path: str) -> list[dict]:
    """reference/ipplan.json (the kit's VLAN table) -> `vlans:` entries."""
    data = json.load(open(path, encoding="utf-8"))
    out = []
    for v in data.get("V", []):
        try:
            vid = int(v["id"])
        except (KeyError, ValueError):
            continue
        e = {"id": vid, "name": v.get("name") or f"VLAN{vid}"}
        sub = v.get("sub")
        if sub and "/" in sub:
            e["subnet"] = sub.split()[0]
        gw = (v.get("gw") or "").split(" ")[0]
        if gw and gw[0].isdigit():
            e["gateway"] = gw
        if v.get("purpose"):
            e["purpose"] = v["purpose"]
        out.append(e)
    return out


# ====================================================================== lab and inventory importers
# Containerlab YAML, NetBox API dumps and CML lab files become a topology.yaml skeleton plus a report of what could not be mapped.
# The result is validated by the caller; nothing here has been tried against a live containerlab, NetBox or CML beyond the files in the tests.
import ipaddress
import re
from dataclasses import dataclass, field

import yaml

_NODE_OK = re.compile(r"[^A-Za-z0-9_.-]")
_IF_OK = re.compile(r"[^A-Za-z0-9_./-]")


@dataclass
class Imported:
    topology: dict
    notes: list = field(default_factory=list)

    def yaml(self) -> str:
        return yaml.safe_dump(self.topology, sort_keys=False, width=120)


def _clean(s: str, bad, fallback: str) -> str:
    s = bad.sub("-", str(s)).strip("-_./")
    return s if s and s[0].isalnum() else (fallback if not s else "x" + s)


class _Builder:
    """Collects nodes, interfaces and links under their source names and hands out valid, unique topology names."""

    def __init__(self, notes: list):
        self.notes = notes
        self.nodes: dict = {}          # source key -> node dict
        self.ifaces: dict = {}         # (source key, source interface) -> interface dict
        self.links: list = []
        self.used_nodes: set = set()

    def node(self, key, name, role="host", **kw) -> dict:
        if key in self.nodes:
            return self.nodes[key]
        base = _clean(name, _NODE_OK, "node")
        final, k = base, 2
        while final in self.used_nodes:
            final, k = f"{base}-{k}", k + 1
        if final != str(name):
            self.notes.append(f"node {name!r} is called {final!r}")
        self.used_nodes.add(final)
        d = {"name": final, "role": role, **{a: b for a, b in kw.items() if b is not None}, "interfaces": []}
        self.nodes[key] = d
        return d

    def iface(self, key, raw, **kw) -> dict:
        if (key, raw) in self.ifaces:
            d = self.ifaces[(key, raw)]
        else:
            n = self.nodes[key]
            base = _clean(raw, _IF_OK, "if")
            final, k = base, 2
            while any(i["name"] == final for i in n["interfaces"]):
                final, k = f"{base}-{k}", k + 1
            if final != raw:
                self.notes.append(f"{n['name']}: interface {raw!r} is called {final!r}")
            d = {"name": final}
            n["interfaces"].append(d)
            self.ifaces[(key, raw)] = d
        d.update({a: b for a, b in kw.items() if b is not None})
        return d

    def link(self, ka, ra, kb, rb, **kw):
        a, b = self.iface(ka, ra), self.iface(kb, rb)
        self.links.append({"a": f"{self.nodes[ka]['name']}:{a['name']}", "b": f"{self.nodes[kb]['name']}:{b['name']}", **{x: y for x, y in kw.items() if y is not None}})

    def build(self, meta: dict, **extra) -> dict:
        for n in self.nodes.values():
            for i in n["interfaces"]:
                if i.get("addresses") == []:
                    i.pop("addresses")
        return {"schema_version": 1, "meta": meta, "nodes": list(self.nodes.values()), "links": self.links, **extra}


def _prefix_of_mask(mask: str) -> int:
    return ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen


# ---------------------------------------------------------------- Containerlab
_ROLES = {"switch", "router", "firewall", "bng", "isp", "internet", "olt", "server", "host", "client", "cpe"}


def from_containerlab(text: str) -> Imported:
    """A `.clab.yml` (the shape topolab exports and the common hand-written ones) -> topology skeleton.
    Reads node kinds, the `topolab.role` label, links, and, from `exec`, addresses, default and static routes, ip_forward and Linux bridge VLANs."""
    notes: list = []
    doc = yaml.safe_load(text) or {}
    topo = doc.get("topology") or {}
    cl_nodes = topo.get("nodes") or {}
    if not cl_nodes:
        raise ValueError("no topology.nodes in this Containerlab file")
    defaults = topo.get("defaults") or {}
    kinds_def = topo.get("kinds") or {}
    b = _Builder(notes)
    parsed: dict = {}
    for name, spec in cl_nodes.items():
        spec = {**defaults, **(kinds_def.get(((spec or {}).get("kind") or defaults.get("kind") or "linux"), {}) or {}), **(spec or {})}
        kind, image = str(spec.get("kind") or "linux"), str(spec.get("image") or "")
        ex = _parse_exec(spec.get("exec") or [])
        role = (spec.get("labels") or {}).get("topolab.role")
        if role not in _ROLES:
            role = ("switch" if kind in ("bridge", "ovs-bridge") or ex["bridge"] else "router" if (ex["forwards"] or kind not in ("linux", "bridge", "ovs-bridge", "ext-container", "host")
                                                                                                    or "frr" in image) else "host")
        tkind = ("vyos" if "vyos" in kind or "vyos" in image else "routeros" if "ros" in kind or "mikrotik" in image else "frr" if "frr" in image
                 else "ovs" if kind == "ovs-bridge" else None)
        d = b.node(name, name, role, **({"kind": tkind} if tkind else {}))
        parsed[name] = ex
        for ignored in ("binds", "env", "startup-config", "ports", "cmd", "license"):
            if spec.get(ignored):
                notes.append(f"{name}: {ignored} is not imported")
        if kind not in ("linux", "bridge", "ovs-bridge") and tkind is None:
            notes.append(f"{name}: kind {kind!r} has no topolab kind; imported as a {role} with no kind")
    for ln in topo.get("links") or []:
        eps = ln.get("endpoints") or []
        if len(eps) != 2:
            notes.append(f"link {ln}: only point-to-point links with two endpoints are imported")
            continue
        pair = []
        for e in eps:
            if isinstance(e, dict):
                pair.append((str(e.get("node")), str(e.get("interface"))))
            else:
                n, _, i = str(e).partition(":")
                pair.append((n, i or "eth0"))
        if any(n not in cl_nodes for n, _ in pair):
            notes.append(f"link {eps}: an endpoint is not a node of this file (host or macvlan links are skipped)")
            continue
        b.link(pair[0][0], pair[0][1], pair[1][0], pair[1][1])
    for name, ex in parsed.items():
        node = b.nodes[name]
        for dev, addrs in ex["addrs"].items():
            m = re.fullmatch(r"br0\.(\d+)", dev)
            if m:
                node.setdefault("svis", []).append({"vlan": int(m.group(1)), "addresses": addrs["addresses"], **({"vips": addrs["vips"]} if addrs["vips"] else {})})
                continue
            if (name, dev) not in b.ifaces:
                notes.append(f"{name}: address on {dev}, which no link uses; skipped")
                continue
            b.iface(name, dev, addresses=addrs["addresses"], **({"vips": addrs["vips"]} if addrs["vips"] else {}))
        for dev, v in ex["vlans"].items():
            if (name, dev) in b.ifaces:
                if v["pvid"] is not None and not v["tagged"]:
                    b.iface(name, dev, mode="access", vlan=v["pvid"])
                else:
                    b.iface(name, dev, mode="trunk", allowed=sorted(v["tagged"] | ({v["pvid"]} if v["pvid"] is not None else set())), native=v["pvid"])
        if node["role"] == "switch":
            for i in node["interfaces"]:
                i.setdefault("mode", "trunk")
        routes = []
        for pfx, via, metric in ex["routes"]:
            if pfx == "default" and node["role"] in ("host", "server", "client", "cpe") and not ex["forwards"]:
                node["gateway"] = via
            else:
                routes.append({"prefix": "0.0.0.0/0" if pfx == "default" else pfx, "via": via, **({"metric": metric} if metric else {})})
        routes += [{"prefix": p, "discard": True} for p in ex["blackholes"]]
        if routes:
            node["routes"] = routes
    return Imported(b.build({"name": str(doc.get("name") or "imported-clab"), "description": "imported from a Containerlab file"}), notes)


def _parse_exec(cmds) -> dict:
    out = {"addrs": {}, "routes": [], "blackholes": [], "forwards": False, "bridge": False, "vlans": {}}
    for raw in cmds:
        c = str(raw).split("#")[0].strip()
        vip = "VIP" in str(raw)
        m = re.match(r"ip addr(?:ess)? add (\S+) dev (\S+)", c)
        if m:
            a = out["addrs"].setdefault(m.group(2), {"addresses": [], "vips": []})
            (a["vips"].append(m.group(1).split("/")[0]) if vip else a["addresses"].append(m.group(1)))
            continue
        m = re.match(r"ip route (?:replace|add) blackhole (\S+)", c)
        if m:
            out["blackholes"].append(m.group(1))
            continue
        m = re.match(r"ip route (?:replace|add) (default|\S+) via (\S+)(?: metric (\d+))?", c)
        if m:
            out["routes"].append((m.group(1), m.group(2), int(m.group(3)) if m.group(3) else 0))
            continue
        if re.search(r"net\.ipv4\.ip_forward=1", c):
            out["forwards"] = True
        if re.match(r"ip link add \S+ type bridge", c):
            out["bridge"] = True
        m = re.match(r"bridge vlan add dev (\S+) vid (\d+)( pvid)?( untagged)?", c)
        if m and not m.group(1).startswith("br0"):
            v = out["vlans"].setdefault(m.group(1), {"pvid": None, "tagged": set()})
            if m.group(3):
                v["pvid"] = int(m.group(2))
            else:
                v["tagged"].add(int(m.group(2)))
    return out


# ---------------------------------------------------------------- NetBox
def _rows(x):
    """A NetBox API response: a page {"results": [...]}, a bare list, or None."""
    if x is None:
        return []
    if isinstance(x, dict):
        return list(x.get("results") or [])
    return list(x)


def _slug(o) -> str:
    if isinstance(o, dict):
        return str(o.get("slug") or o.get("name") or o.get("value") or "").lower()
    return str(o or "").lower()


def _netbox_role(dev) -> str:
    r = " ".join([_slug(dev.get("role") or dev.get("device_role")), _slug((dev.get("device_type") or {}).get("model") if isinstance(dev.get("device_type"), dict) else "")])
    for words, role in ((("firewall",), "firewall"), (("bng", "broadband"), "bng"), (("olt",), "olt"), (("router", "gateway"), "router"), (("switch",), "switch"),
                        (("cpe", "ont", "onu"), "cpe"), (("server", "hypervisor", "vm"), "server"), (("client", "workstation", "desktop"), "client")):
        if any(w in r for w in words):
            return role
    return "host"


def from_netbox(devices, interfaces, cables, ip_addresses=None, vlans=None) -> Imported:
    """NetBox REST responses (parsed JSON, pages or lists) -> topology skeleton.
    Devices, interfaces (mode, VLANs, LAG membership, MTU, description), cables between interfaces, interface IP addresses and VLANs are imported."""
    notes: list = []
    b = _Builder(notes)
    for d in _rows(devices):
        plat = _slug(d.get("platform"))
        kind = next((k for k in ("vyos", "routeros", "pfsense", "opnsense", "frr") if k in plat), None)
        b.node(d["id"], d.get("name") or f"device-{d['id']}", _netbox_role(d), **({"kind": kind} if kind else {}))
    by_id = {}                                    # NetBox interface id -> (device id, interface name)
    for i in _rows(interfaces):
        dev = (i.get("device") or {}).get("id")
        if dev not in b.nodes:
            notes.append(f"interface {i.get('name')!r}: its device is not in the devices file; skipped")
            continue
        by_id[i["id"]] = (dev, i["name"])
        t = _slug(i.get("type"))
        kw: dict = {}
        if t == "lag":
            kw.update(type="lag", lag_mode="lacp")
        elif t in ("virtual", "loopback") and re.match(r"(?i)^(lo|loopback)\d*$", i["name"]):
            kw.update(type="loopback")
        if i.get("mtu") and i["mtu"] != 1500:
            kw["mtu"] = i["mtu"]
        if i.get("description"):
            kw["description"] = i["description"]
        if i.get("enabled") is False:
            kw["shutdown"] = True
        mode = _slug(i.get("mode"))
        untagged = (i.get("untagged_vlan") or {}).get("vid")
        tagged = [v["vid"] for v in i.get("tagged_vlans") or [] if "vid" in v]
        if mode == "access" and untagged:
            kw.update(mode="access", vlan=untagged)
        elif mode == "tagged":
            kw.update(mode="trunk", allowed=sorted(tagged) or "all", **({"native": untagged} if untagged else {}))
        elif mode in ("tagged-all", "tagged_all"):
            kw.update(mode="trunk", allowed="all", **({"native": untagged} if untagged else {}))
        b.iface(dev, i["name"], **kw)
    for i in _rows(interfaces):                     # LAG membership once every interface exists
        lag = i.get("lag")
        if lag and i["id"] in by_id and lag.get("id") in by_id:
            b.iface(by_id[i["id"]][0], i["name"], lag=b.ifaces[(by_id[lag["id"]][0], by_id[lag["id"]][1])]["name"])
        elif lag:
            notes.append(f"{i.get('name')!r}: its LAG interface is not in the interfaces file")
    for a in _rows(ip_addresses):
        ao = a.get("assigned_object") or {}
        iid = ao.get("id") or a.get("assigned_object_id")
        if iid not in by_id:
            notes.append(f"address {a.get('address')}: not assigned to an imported interface; skipped")
            continue
        key, raw = by_id[iid]
        m = re.match(r"(?i)^(?:vlan|irb\.|svi)(\d+)$", raw)
        node = b.nodes[key]
        if m:
            s = next((x for x in node.setdefault("svis", []) if x["vlan"] == int(m.group(1))), None)
            if s is None:
                s = {"vlan": int(m.group(1)), "addresses": []}
                node["svis"].append(s)
            s["addresses"].append(a["address"])
            node["interfaces"] = [i for i in node["interfaces"] if i is not b.ifaces.get((key, raw))]
            continue
        i = b.iface(key, raw)
        i.setdefault("addresses", []).append(a["address"])
    for c in _rows(cables):
        ends = []
        for side in ("a_terminations", "b_terminations"):
            ts = c.get(side)
            if ts is None:                              # NetBox before 3.3
                t = c.get("termination_a" if side[0] == "a" else "termination_b")
                ts = [{"object": t}] if t else []
            ts = [t for t in ts if (t.get("object_type") or "dcim.interface") == "dcim.interface"]
            ends.append([t["object"] for t in ts if t.get("object", {}).get("id") in by_id])
        if not ends[0] or not ends[1]:
            notes.append(f"cable {c.get('id')}: not between two imported interfaces (front/rear ports and circuits are not imported); skipped")
            continue
        if len(ends[0]) > 1 or len(ends[1]) > 1:
            notes.append(f"cable {c.get('id')}: has several terminations on one side; only the first pair is imported")
        (ka, ra), (kb, rb) = by_id[ends[0][0]["id"]], by_id[ends[1][0]["id"]]
        b.link(ka, ra, kb, rb, id=f"C{c['id']}" if c.get("id") is not None else None, description=c.get("label") or None)
    for n in b.nodes.values():                       # leave out interfaces that carry nothing
        n["interfaces"] = [i for i in n["interfaces"] if len(i) > 1 or any(n["name"] + ":" + i["name"] in (l["a"], l["b"]) for l in b.links)]
    vl = [{"id": v["vid"], "name": _clean(v.get("name") or f"VLAN{v['vid']}", re.compile(r"[^A-Za-z0-9_. -]"), f"VLAN{v['vid']}")}
          for v in _rows(vlans) if isinstance(v.get("vid"), int) and 1 <= v["vid"] <= 4094]
    return Imported(b.build({"name": "imported-netbox", "description": "imported from NetBox API data"}, **({"vlans": vl} if vl else {})), notes)


# ---------------------------------------------------------------- CML 2
def _cml_role(defn: str, label: str) -> tuple:
    d = (defn or "").lower()
    if "switch" in d or "l2" in d or "nxosv9000" == d or d.startswith("ioll2") or d == "iosvl2":
        return "switch", None
    if "asav" in d or "firewall" in d or "ftd" in d:
        return "firewall", None
    if "external" in d or "bridge" in d:
        return "internet", None
    if any(x in d for x in ("ubuntu", "alpine", "server", "desktop", "linux", "tinycore", "docker", "trex", "wan_emulator")):
        return ("client" if "desktop" in d else "server"), "linux"
    if "frr" in d:
        return "router", "frr"
    if "vyos" in d:
        return "router", "vyos"
    return "router", None


def from_cml(text: str) -> Imported:
    """A CML 2 lab export (YAML) -> topology skeleton. Reads nodes, interface labels, links, and from IOS-style `configuration`: hostname, `ip address`,
    `shutdown`, `switchport` access/trunk lines and `ip route`."""
    notes: list = []
    doc = yaml.safe_load(text) or {}
    if not doc.get("nodes"):
        raise ValueError("no nodes in this CML file")
    b = _Builder(notes)
    cfgs: dict = {}
    for n in doc["nodes"]:
        role, kind = _cml_role(n.get("node_definition"), n.get("label"))
        b.node(n["id"], n.get("label") or n["id"], role, **({"kind": kind} if kind else {}))
        cfgs[n["id"]] = str(n.get("configuration") or "")
        for itf in n.get("interfaces") or []:
            if itf.get("type", "physical") == "physical":
                b.iface(n["id"], str(itf.get("label") or itf["id"]))
        if n.get("node_definition") and role == "router" and kind is None and not re.search(r"ios|csr|xr|nxos|iol", n["node_definition"].lower()):
            notes.append(f"{n.get('label')}: node definition {n['node_definition']!r} is unknown; imported as a router")
    labels = {(n["id"], i["id"]): str(i.get("label") or i["id"]) for n in doc["nodes"] for i in n.get("interfaces") or []}
    for ln in doc.get("links") or []:
        try:
            b.link(ln["n1"], labels[(ln["n1"], ln["i1"])], ln["n2"], labels[(ln["n2"], ln["i2"])])
        except KeyError:
            notes.append(f"link {ln.get('id')}: refers to an interface or node that is not in the file; skipped")
    for key, cfg in cfgs.items():
        node = b.nodes[key]
        cur = None
        for raw in cfg.splitlines():
            line = raw.strip()
            m = re.match(r"interface (\S+)$", line)
            if m:
                cur = m.group(1)
                continue
            if line == "!" or not line:
                cur = None if line == "!" else cur
                continue
            if cur and (key, cur) in b.ifaces:
                m = re.match(r"ip address (\S+) (\S+)$", line)
                if m:
                    b.iface(key, cur).setdefault("addresses", []).append(f"{m.group(1)}/{_prefix_of_mask(m.group(2))}")
                elif line == "shutdown":
                    b.iface(key, cur, shutdown=True)
                elif line == "switchport mode access":
                    b.iface(key, cur, mode="access")
                elif line == "switchport mode trunk":
                    b.iface(key, cur, mode="trunk", allowed="all")
                elif (m := re.match(r"switchport access vlan (\d+)$", line)):
                    b.iface(key, cur, mode="access", vlan=int(m.group(1)))
                elif (m := re.match(r"switchport trunk allowed vlan (?:add )?([\d,\-]+)$", line)):
                    vs = sorted({v for p in m.group(1).split(",") for v in (range(int(p.split("-")[0]), int(p.split("-")[-1]) + 1) if "-" in p else [int(p)])})
                    b.iface(key, cur, mode="trunk", allowed=vs)
                elif (m := re.match(r"switchport trunk native vlan (\d+)$", line)):
                    b.iface(key, cur, mode="trunk", native=int(m.group(1)))
                continue
            m = re.match(r"ip route (\S+) (\S+) (\S+)$", line)
            if m and m.group(3)[0].isdigit():
                try:
                    pfx = f"{m.group(1)}/{_prefix_of_mask(m.group(2))}"
                    if pfx == "0.0.0.0/0" and node["role"] in ("server", "client", "host"):
                        node["gateway"] = m.group(3)
                    else:
                        node.setdefault("routes", []).append({"prefix": pfx, "via": m.group(3)})
                except ValueError:
                    notes.append(f"{node['name']}: route {line!r} has a mask this importer does not read")
            elif (m := re.match(r"ip default-gateway (\S+)$", line)):
                node["gateway"] = m.group(1)
        for i in node["interfaces"]:
            if node["role"] == "switch" and "mode" not in i and "addresses" not in i:
                i.update(mode="access", vlan=1)          # an IOS switchport with no configuration is an access port in VLAN 1
            elif i.get("mode") == "access" and "vlan" not in i:
                i["vlan"] = 1
    return Imported(b.build({"name": _clean((doc.get("lab") or {}).get("title") or "imported-cml", re.compile(r"[^A-Za-z0-9_. -]"), "imported-cml"),
                             "description": "imported from a CML lab file"}), notes)
