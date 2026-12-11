"""Data adapters: where live guest data comes from.

  ProxmoxAPI  - the real thing: https://127.0.0.1:8006/api2/json with a dedicated API token (read: VM.Audit,
                cable edits: VM.Config.Network + SDN.Use on the lab bridges only, guest power: VM.PowerMgmt
                only when NB_POWER=1).
  MockAdapter - reads sample 'qm list' / 'pct list' / 'qm config' / 'pct config' text (netbuilder/mock/) and keeps
                edits in a JSON state file. Used for development and tests; the UI shows a MOCK badge.

Both return the same shapes, so the rest of the app never knows which one is in use.
"""
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request


def parse_kv(s):
    """'virtio=02:..,bridge=labswa,tag=21' -> ordered list of (key, value)."""
    out = []
    for part in (s or "").split(","):
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
        else:
            k, v = part, ""
        out.append((k.strip(), v.strip()))
    return out


def join_kv(items):
    return ",".join("%s=%s" % (k, v) if v != "" else k for k, v in items)


MODELS = ("virtio", "e1000", "e1000e", "rtl8139", "vmxnet3")


def parse_net(kind, value):
    """netX value -> dict(bridge, tag, trunks, mac, link_down, mtu, model, ip, gw, name, firewall)."""
    d = dict(raw=value, bridge="", tag=None, trunks=None, mac="", link_down=False, mtu=None, model="", ip="", gw="", name="", firewall=None)
    for k, v in parse_kv(value):
        if kind == "vm" and k in MODELS:
            d["model"], d["mac"] = k, v.upper()
        elif k == "hwaddr":
            d["mac"] = v.upper()
        elif k == "bridge":
            d["bridge"] = v
        elif k == "tag":
            d["tag"] = int(v) if v.isdigit() else v
        elif k == "trunks":
            d["trunks"] = v
        elif k == "link_down":
            d["link_down"] = v == "1"
        elif k == "mtu":
            d["mtu"] = int(v) if v.isdigit() else v
        elif k in ("ip", "gw", "name", "firewall"):
            d[k] = v
    return d


def set_net_fields(value, bridge=None, tag="keep", trunks="keep", link_down=None):
    """Return a new netX string with only the given fields changed (everything else kept in order)."""
    items = parse_kv(value)
    keys = [k for k, _ in items]

    def put(key, val):
        nonlocal items
        if val is None:
            items = [(k, v) for k, v in items if k != key]
        elif key in [k for k, _ in items]:
            items = [(k, (str(val) if k == key else v)) for k, v in items]
        else:
            # insert after bridge for readability
            pos = next((i + 1 for i, (k, _) in enumerate(items) if k == "bridge"), len(items))
            items.insert(pos, (key, str(val)))

    if bridge is not None:
        put("bridge", bridge)
    if tag != "keep":
        put("tag", tag)
    if trunks != "keep":
        put("trunks", trunks)
    if link_down is not None:
        put("link_down", 1 if link_down else None)
    return join_kv(items)


def parse_config_text(text):
    cfg = {}
    for line in text.splitlines():
        if line.startswith("[") :  # snapshot sections: stop at the first one (current config only)
            break
        m = re.match(r"^([a-z0-9_]+):\s?(.*)$", line)
        if m:
            cfg[m.group(1)] = m.group(2)
    return cfg


class AdapterError(Exception):
    pass


# ----------------------------------------------------------------------------- real Proxmox API
class ProxmoxAPI:
    mode = "proxmox"

    def __init__(self, url, token, node, ca_file=None, verify=True, timeout=10):
        self.url = url.rstrip("/") + "/api2/json"
        self.token = token.strip()
        if not self.token.startswith("PVEAPIToken="):
            self.token = "PVEAPIToken=" + self.token
        self.node = node
        self.timeout = timeout
        if not verify:
            self.ctx = ssl._create_unverified_context()
        else:
            self.ctx = ssl.create_default_context(cafile=ca_file) if ca_file and os.path.exists(ca_file) else ssl.create_default_context()

    def _req(self, method, path, data=None):
        body = None
        headers = {"Authorization": self.token}
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(self.url + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=self.timeout) as r:
                return json.loads(r.read().decode()).get("data")
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:300]
            raise AdapterError("Proxmox API %s %s -> HTTP %s %s" % (method, path, e.code, msg))
        except Exception as e:  # noqa
            raise AdapterError("Proxmox API %s %s failed: %s" % (method, path, e))

    def list_guests(self):
        out = []
        for kind, ep in (("vm", "qemu"), ("ct", "lxc")):
            for g in self._req("GET", "/nodes/%s/%s" % (self.node, ep)) or []:
                out.append(dict(vmid=int(g["vmid"]), kind=kind, name=g.get("name", ""), status=g.get("status", "unknown"),
                                cpu=g.get("cpu", 0), cpus=g.get("cpus", 0), mem=g.get("mem", 0), maxmem=g.get("maxmem", 0),
                                uptime=g.get("uptime", 0), tags=g.get("tags", ""),
                                netin=g.get("netin", 0), netout=g.get("netout", 0)))
        return out

    def config(self, kind, vmid):
        return self._req("GET", "/nodes/%s/%s/%d/config" % (self.node, "qemu" if kind == "vm" else "lxc", int(vmid))) or {}

    def set_net(self, kind, vmid, key, value, digest=None):
        data = {key: value}
        if digest:
            data["digest"] = digest
        self._req("PUT", "/nodes/%s/%s/%d/config" % (self.node, "qemu" if kind == "vm" else "lxc", int(vmid)), data)

    def power(self, kind, vmid, action):
        """start / stop / reboot / shutdown. Caller must already have proved this is a lab guest."""
        if action not in ("start", "stop", "reboot", "shutdown"):
            raise AdapterError("unknown power action %s" % action)
        ep = "qemu" if kind == "vm" else "lxc"
        self._req("POST", "/nodes/%s/%s/%d/status/%s" % (self.node, ep, int(vmid), action), {})

    def bridges(self):
        return None  # not readable without Sys.Audit; the lab bridges come from lab.conf


# ----------------------------------------------------------------------------- mock (sample CLI output)
class MockAdapter:
    mode = "mock"

    def __init__(self, mock_dir, state_file):
        self.mock_dir = mock_dir
        self.state_file = state_file
        if not os.path.exists(state_file):
            self.reset()
        self.state = json.load(open(state_file))

    def reset(self):
        guests = {}
        status = json.load(open(os.path.join(self.mock_dir, "status.json")))
        for kind, listf, sub, namecol in (("vm", "qm-list.txt", "qemu", 1), ("ct", "pct-list.txt", "lxc", -1)):
            for line in open(os.path.join(self.mock_dir, listf)).read().splitlines()[1:]:
                cols = line.split()
                if not cols:
                    continue
                vmid = int(cols[0])
                cfg = parse_config_text(open(os.path.join(self.mock_dir, sub, "%d.conf" % vmid)).read())
                st = cols[2] if kind == "vm" else cols[1]
                extra = status.get(str(vmid), {})
                name = cols[namecol]
                guests[str(vmid)] = dict(vmid=vmid, kind=kind, name=name, status=st, cpu=extra.get("cpu", 0.02),
                                         cpus=int(cfg.get("cores", 1)), mem=extra.get("mem", 0), maxmem=int(cfg.get("memory", 512)) * 1048576,
                                         uptime=extra.get("uptime", 0 if st != "running" else 86400), tags=cfg.get("tags", ""), config=cfg)
        os.makedirs(os.path.dirname(self.state_file) or ".", exist_ok=True)
        json.dump(dict(guests=guests), open(self.state_file, "w"), indent=1)
        self.state = dict(guests=guests)

    def _save(self):
        json.dump(self.state, open(self.state_file, "w"), indent=1)

    def list_guests(self):
        return [{k: v for k, v in g.items() if k != "config"} for g in self.state["guests"].values()]

    def config(self, kind, vmid):
        g = self.state["guests"].get(str(vmid))
        if not g or g["kind"] != kind:
            raise AdapterError("no %s %s" % (kind, vmid))
        cfg = dict(g["config"])
        cfg["digest"] = "mock%08x" % (abs(hash(json.dumps(cfg, sort_keys=True))) % (1 << 32))
        return cfg

    def set_net(self, kind, vmid, key, value, digest=None):
        g = self.state["guests"].get(str(vmid))
        if not g:
            raise AdapterError("no guest %s" % vmid)
        if digest and digest != self.config(kind, vmid)["digest"]:
            raise AdapterError("config changed since it was read (digest mismatch); reload and try again")
        time.sleep(0.05)
        g["config"][key] = value
        self._save()

    def power(self, kind, vmid, action):
        """Mock start / stop / reboot / shutdown. Same guest record the UI reads back."""
        if action not in ("start", "stop", "reboot", "shutdown"):
            raise AdapterError("unknown power action %s" % action)
        g = self.state["guests"].get(str(vmid))
        if not g or g["kind"] != kind:
            raise AdapterError("no %s %s" % (kind, vmid))
        st = g.get("status")
        if action == "start":
            if st == "running":
                raise AdapterError("%s is already running" % g["name"])
            g["status"] = "running"
            g["uptime"] = 0
        elif action in ("stop", "shutdown"):
            if st != "running":
                raise AdapterError("%s is not running" % g["name"])
            g["status"] = "stopped"
            g["uptime"] = 0
            g["cpu"] = 0
            g["mem"] = 0
        elif action == "reboot":
            if st != "running":
                raise AdapterError("%s is not running" % g["name"])
            g["status"] = "running"
            g["uptime"] = 0
        self._save()

    def bridges(self):
        return None
