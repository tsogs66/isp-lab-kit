"""Network Builder backend (FastAPI): part 1 + v2 phases 0-4 (catalog, login, terminal, command center, quick actions).
Lab only: every read and write is limited to lab-* guests (VMID 9000-9799) and the lab bridges from lab.conf.
Proxmox is reached with a dedicated API token; the token, the lab secrets and the SSH key never leave this process.

Run (dev):  NB_MODE=mock uvicorn app:app --app-dir netbuilder/backend --port 8090
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import threading
import time

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import auth as AU
import cabinet as CAB
import catalog as CAT
import links as LK
import live as LIVE
import qos as Q
import quick as QU
import terminal as TERM
from adapters import AdapterError, MockAdapter, ProxmoxAPI, parse_net, parse_kv, set_net_fields
from fwmodel import FlowEngine
from labmodel import LabModel, mac_for, port_media
from planner import Planner, plan_to_scenario
from simulator import DEVICE_TYPES, Simulator
import office as OFF

HERE = os.path.dirname(os.path.abspath(__file__))
NB_DIR = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB_DIR)
MODE = os.environ.get("NB_MODE", "mock")
STATE = os.environ.get("NB_STATE_DIR") or os.path.join(NB_DIR, ".state-dev")
ACTION_LOG = os.environ.get("NB_ACTION_LOG") or os.path.join(STATE, "netbuilder-actions.log")
ALLOW_EDIT = os.environ.get("NB_ALLOW_EDIT", "1") == "1"
POWER = os.environ.get("NB_POWER", "0") == "1"
CHECK_CMD = os.environ.get("NB_CHECK_CMD", "sudo -n /usr/local/sbin/netbuilder-check").split()
PUBLIC_HOST = os.environ.get("NB_PUBLIC_HOST", "192.168.100.2")
PORT = int(os.environ.get("NB_PORT", "8090"))
os.makedirs(os.path.join(STATE, "plans"), exist_ok=True)
AUTH_FILE = os.environ.get("NB_AUTH_FILE") or (os.path.join(STATE, "auth.json") if MODE == "mock" else "/etc/netbuilder/auth.json")
AUDIT_LOG = os.environ.get("NB_AUDIT_LOG") or os.path.join(STATE, "netbuilder-audit.log")
TERMINAL = os.environ.get("NB_TERMINAL", "1") == "1"
TERMINAL_ROOT = os.environ.get("NB_TERMINAL_ROOT", "1") == "1"
SSH_KEY = os.environ.get("NB_SSH_KEY") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/etc/netbuilder"), "lab-ssh-key")
CONSOLE_CMD = (os.environ.get("NB_CONSOLE_CMD") or "sudo -n /usr/local/sbin/netbuilder-console").split()

M = LabModel(KIT)
E = FlowEngine(M)
P = Planner(M, E)
S = Simulator(M, E, P)
LOCK = threading.Lock()
CATALOG = CAT.Catalog(NB_DIR, STATE)
TOPO = CAT.Topology(NB_DIR, STATE, CATALOG)
AUDIT_LOCK = threading.Lock()


def audit(entry):
    """Login and terminal audit log (JSON lines). Never contains a password, key or terminal keystrokes."""
    e = dict(time=time.strftime("%Y-%m-%d %H:%M:%S %z"), **entry)
    with AUDIT_LOCK:
        os.makedirs(os.path.dirname(AUDIT_LOG) or ".", exist_ok=True)
        with open(AUDIT_LOG, "a") as f:
            f.write(json.dumps(e) + "\n")
    if "CC" in globals():
        if e["event"].startswith("term_"):
            CC.event("info", "terminal", "%s %s %s" % (e.get("user", ""), "opened" if e["event"] == "term_open" else "closed", e.get("target", "")))
        elif e["event"] in ("login_ok", "login_fail", "login_locked", "logout"):
            CC.event("warn" if e["event"] != "login_ok" and e["event"] != "logout" else "info", "login", "%s %s" % (e["event"], e.get("user", "")))
        elif e["event"] == "cc_power":
            CC.event("warn" if e.get("action") in ("stop", "shutdown") else "info", e.get("guest") or "power",
                     "%s (%s)" % (e.get("action"), e.get("command")))
        elif e["event"] == "cc_port":
            CC.event("warn" if e.get("action") == "unplug" else "ok", e.get("guest") or "port",
                     "%s %s" % (e.get("key"), "shut (link_down=1)" if e.get("action") == "unplug" else "no-shut (link_down=0)"))
        elif e["event"] == "cc_run":
            CC.event("info", "command", "ran on %s" % ", ".join(e.get("targets") or []))
        elif e["event"] == "cc_config":
            CC.event("info", e.get("target") or "config", "config %s (backup %s)" % (
                "rolled back" if e.get("rollback") else "applied", e.get("backup") or ""))
        elif e["event"] == "cc_refuse":
            CC.event("warn", "command", e.get("reason") or "refused")


AUTH = AU.Auth(AUTH_FILE, audit)
if MODE == "mock" and not AUTH.configured() and os.environ.get("NB_DEV_PASSWORD"):
    AU.write_auth_file(AUTH_FILE, "admin", os.environ["NB_DEV_PASSWORD"])


def make_adapter():
    if MODE == "mock":
        return MockAdapter(os.environ.get("NB_MOCK_DIR") or os.path.join(NB_DIR, "mock"), os.path.join(STATE, "mock-state.json"))
    tf = os.environ.get("NB_TOKEN_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/etc/netbuilder"), "pve-token")
    token = open(tf).read().strip()
    return ProxmoxAPI(os.environ.get("NB_PVE_URL", "https://127.0.0.1:8006"), token, os.environ.get("NB_NODE") or os.uname().nodename,
                      ca_file=os.environ.get("NB_PVE_CA", "/etc/netbuilder/pve-root-ca.pem"), verify=os.environ.get("NB_PVE_VERIFY", "1") == "1")


A = make_adapter()
app = FastAPI(title="ISP Lab Network Builder", version="2.0-phase4", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
PUBLIC = {"/login", "/api/login", "/api/session", "/api/health", "/favicon.ico"}


def _session_of(req_or_ws):
    return AUTH.session(req_or_ws.cookies.get(AU.COOKIE))


def _same_origin(headers):
    o = headers.get("origin")
    if not o:
        return True
    host = headers.get("host", "")
    return re.sub(r"^https?://", "", o).rstrip("/") == host


@app.middleware("http")
async def require_login(request: Request, call_next):
    """Every /api route (and the app page) needs a session; POSTs also need the CSRF header."""
    path = request.url.path
    if path.startswith("/static/") or path in PUBLIC:
        return await call_next(request)
    s = _session_of(request)
    if not s:
        if path.startswith("/api/") or path.startswith("/ws/"):
            return JSONResponse(status_code=401, content=dict(error="login required", login="/login"))
        return RedirectResponse("/login", status_code=303)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if not _same_origin(request.headers) or request.headers.get("x-nb-csrf") != s["csrf"]:
            return JSONResponse(status_code=403, content=dict(error="CSRF check failed: reload the page"))
    request.state.user = s["user"]
    return await call_next(request)


@app.exception_handler(AdapterError)
def _adapter_err(request, exc):
    return JSONResponse(status_code=502, content=dict(error=str(exc)))


@app.exception_handler(QU.QuickError)
def _quick_err(request, exc):
    return JSONResponse(status_code=exc.status, content=dict(detail=exc.detail))


# ----------------------------------------------------------------------------- inventory
def _yn(v):
    return "down (link_down=1)" if v else "up"


def detail_rows(g, pn, live, kind, cfg):
    """Port details: each field with planned (kit) and live (Proxmox now) value and a state."""
    rows = []

    def row(field, planned, livev, src_p, src_l="Proxmox"):
        p = "" if planned in (None, "") else str(planned)
        lv = "" if livev in (None, "") else str(livev)
        if p and lv:
            st = "match" if p.lower() == lv.lower() else "mismatch"
        else:
            st = "planned" if p else ("live" if lv else "none")
        rows.append(dict(field=field, planned=p, live=lv, state=st, src_planned=src_p, src_live=src_l if lv else ""))
    vlan_p = ("tag %s" % pn["tag"]) if pn and pn.get("tag") else (("trunk %s" % pn["trunks"]) if pn and pn.get("trunks") else ("untagged" if pn else ""))
    vlan_l = ("tag %s" % live["tag"]) if live.get("tag") else (("trunk %s" % live["trunks"]) if live.get("trunks") else "untagged")
    row("Interface (in guest)", pn and pn["ifname"], live.get("name") if kind == "ct" else "", "kit templates", "pct config")
    row("MAC", pn and pn.get("mac"), live.get("mac"), "mac_for()")
    row("Bridge", pn and pn["bridge"], live.get("bridge"), "common.sh vm_nics / 04-create-cts.sh")
    row("VLAN", vlan_p, vlan_l, "lab.conf TRUNK_* / tags")
    row("Link", "up" if pn else "", _yn(live.get("link_down")), "kit (cable plugged)")
    if pn:
        addrs = "; ".join("%s (%s)" % (a["ip"], a.get("label", "")) for a in pn["addrs"])
    else:
        addrs = ""
    row("IP / prefix", addrs, (live.get("ip") or "") if kind == "ct" else "", "IP plan + configs/*", "pct config")
    if kind == "ct" and pn and pn["addrs"] and live.get("ip"):
        p0 = pn["addrs"][0]["ip"]
        if not (live["ip"] == p0 or (live["ip"] == "dhcp" and p0.startswith("DHCP"))):
            rows[-1]["state"] = "mismatch"
        else:
            rows[-1]["state"] = "match"
    gwp = pn and pn.get("gw")
    row("Gateway", gwp, live.get("gw") if kind == "ct" else "", "IP plan", "pct config")
    if kind == "ct" and gwp and live.get("gw"):
        rows[-1]["state"] = "match" if gwp.split(" ")[0] == live["gw"] else "mismatch"
    if kind == "ct" and pn and pn.get("dhcp") == "client" and not live.get("gw"):
        rows[-1]["state"] = "planned"
    row("DNS", pn and pn.get("dns"), cfg.get("nameserver") if kind == "ct" and pn and pn["idx"] == 0 else "", "kit", "pct config")
    if kind == "ct" and pn and pn.get("dns") and cfg.get("nameserver"):
        rows[-1]["state"] = "match" if pn["dns"].split(" ")[0] == cfg["nameserver"] else "mismatch"
    row("DHCP", pn and pn.get("dhcp"), "", "kit configs")
    row("MTU", pn and pn.get("mtu"), live.get("mtu") or ("1500 (default)" if live else ""), "kit")
    if pn and live and not live.get("mtu") and str(pn.get("mtu")) == "1500":
        rows[-1]["state"] = "match"
    row("Role", pn and pn.get("role"), "", "design")
    row("Cable / switch port", pn and ("%s %s -> %s" % (pn.get("cable") or "-", pn.get("port") or "", pn.get("peer") or "")), "", "design cable list C01-C40")
    rows.append(dict(field="Device-side state", planned="", live="not read yet (part 2: SSH/API to the device)", state="none", src_planned="", src_live=""))
    return rows


def inventory():
    guests = A.list_guests()
    out, hidden = [], 0
    for lg in sorted(guests, key=lambda x: x["vmid"]):
        if not M.is_lab_guest(lg["vmid"], lg["name"]):
            hidden += 1
            continue
        cfg = A.config(lg["kind"], lg["vmid"])
        pg = M.by_id.get(lg["vmid"])
        nics = []
        keys = sorted([k for k in cfg if re.match(r"^net\d+$", k)], key=lambda k: int(k[3:]))
        for k in keys:
            idx = int(k[3:])
            live = parse_net(lg["kind"], cfg[k])
            pn = next((n for n in pg["nics"] if n["idx"] == idx), None) if pg else None
            rows = detail_rows(pg, pn, live, lg["kind"], cfg)
            nics.append(dict(key=k, idx=idx, live=live, planned=pn, details=rows,
                             mismatches=[r["field"] for r in rows if r["state"] == "mismatch"]))
        planned_missing = [n["key"] for n in (pg["nics"] if pg else []) if n["key"] not in keys]
        out.append(dict(vmid=lg["vmid"], kind=lg["kind"], name=lg["name"], status=lg["status"], cpu=lg.get("cpu", 0), cpus=lg.get("cpus", 0),
                        mem=lg.get("mem", 0), maxmem=lg.get("maxmem", 0), uptime=lg.get("uptime", 0),
                        role=pg["role"] if pg else "(not in the kit plan)", dtype=pg["dtype"] if pg else "unknown",
                        gui=[dict(label=a, url=b, target=c) for a, b, c in (pg["gui"] if pg else [])], nics=nics, planned_missing=planned_missing,
                        digest=cfg.get("digest", ""), serial=str(cfg.get("serial0", "")).startswith("socket")))
    seen = {g["vmid"] for g in out}
    missing = [dict(vmid=g["vmid"], name=g["name"], kind=g["kind"]) for g in M.guests if g["vmid"] not in seen and not g.get("optional")]
    return dict(mode=A.mode, guests=out, hidden_non_lab=hidden, planned_missing=missing)


@app.get("/api/meta")
def meta():
    return dict(mode=A.mode, edit_allowed=ALLOW_EDIT, kit=KIT, port=PORT, public_host=PUBLIC_HOST,
                tunnel="ssh -L %d:127.0.0.1:%d root@%s" % (PORT, PORT, PUBLIC_HOST), lab_bridges=M.lab_bridges,
                flags=dict(NB_ALLOW_EDIT=ALLOW_EDIT, NB_TERMINAL=TERMINAL, NB_TERMINAL_ROOT=TERMINAL_ROOT, NB_POWER=POWER,
                           provisioning=False, quick_actions=True),
                catalog=dict(models=len(CATALOG.models), library_commit=(CATALOG.meta.get("commit") or "")[:12], imported=CATALOG.meta.get("imported", "")))


@app.get("/api/inventory")
def api_inventory():
    return inventory()


@app.get("/api/office")
def api_office():
    """Virtual Office: rooms, custom devices, free ports, and live rates. Read-only."""
    return _office_view()


# ----------------------------------------------------------------------------- ports, rack, topology
def _ports_state():
    """Cable-drag memory. Missing or unreadable files (and a non-object, such as a list left by an older build) are ignored."""
    p = os.path.join(STATE, "ports.json")
    if not os.path.exists(p):
        return {}
    try:
        d = json.load(open(p))
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}


def _save_ports_state(d):
    json.dump(d, open(os.path.join(STATE, "ports.json"), "w"), indent=1)


def assign_ports(inv):
    """bridge -> {port_name: occupant}. Planned port when the NIC is still on its planned bridge, else the port the
    user dragged it to (ports.json), else the first free port of that bridge."""
    over = _ports_state()
    occ = {s["bridge"]: {} for s in M.switches}
    pending = []
    for g in inv["guests"]:
        for n in g["nics"]:
            br = n["live"]["bridge"]
            sw = M.switch(br)
            occupant = dict(vmid=g["vmid"], name=g["name"], kind=g["kind"], idx=n["idx"], key=n["key"], status=g["status"],
                            link_down=n["live"]["link_down"], tag=n["live"]["tag"], trunks=n["live"]["trunks"],
                            ifname=(n["planned"] or {}).get("ifname") or n["live"].get("name") or n["key"],
                            cable=(n["planned"] or {}).get("cable", "") if (n["planned"] or {}).get("bridge") == br else "",
                            mismatches=n["mismatches"])
            if not sw:
                continue
            o = over.get("%s:%s" % (g["vmid"], n["idx"]))
            want = None
            if isinstance(o, dict) and o.get("bridge") == br:
                want = o["port"]
            elif n["planned"] and n["planned"]["bridge"] == br and n["planned"].get("port"):
                want = n["planned"]["port"]
            if want and want not in occ[br] and any(p["name"] == want for p in sw["ports"]):
                occ[br][want] = occupant
            else:
                pending.append((br, occupant))
    for br, occupant in pending:
        sw = M.switch(br)
        free = [p["name"] for p in sw["ports"] if p["name"] not in occ[br] and p["mode"] in ("free", "any", "untagged") and not p.get("host")]
        if free:
            occ[br][free[0]] = occupant
    return occ


def port_is_used(port, occupant):
    """A faceplate port is taken when a guest is plugged in, a host cable lands on it (ISL, bond member),
    or the kit plan already names a cable for it."""
    return bool(occupant) or bool(port.get("host")) or port.get("mode") == "isl" or bool(port.get("cable"))


def switch_port_choices(inv=None):
    """Every lab switch with each port marked used or free. Pickers show only the free ones."""
    inv = inv or inventory()
    occ = assign_ports(inv)
    out = []
    for s in M.switches:
        ports, free = [], 0
        for p in s["ports"]:
            o = (occ.get(s["bridge"]) or {}).get(p["name"])
            used = port_is_used(p, o)
            if not used:
                free += 1
            ports.append(dict(name=p["name"], mode=p["mode"], vlan=p["vlan"] or "", cable=p.get("cable") or "",
                              host=p.get("host") or "", used=used, occupant=(o or {}).get("name") or ""))
        out.append(dict(bridge=s["bridge"], label=s["label"], model=s["model"], free=free, ports=ports))
    return out


OFFICE_LOCK = threading.Lock()


def _office_live():
    """Guest status from inventory, interface rates from the command center when it has polled."""
    inv = inventory()
    guests = [dict(vmid=g["vmid"], status=g["status"], name=g["name"]) for g in inv["guests"]]
    nics = []
    if CC.state.get("updated") and CC.state.get("nics"):
        nics = list(CC.state["nics"].values())
    return guests, nics


def _office_view():
    guests, nics = _office_live()
    with OFFICE_LOCK:
        return OFF.payload(M, os.path.join(STATE, "office.json"), guests, nics, switch_port_choices(), mock=(A.mode == "mock"))


def _office_body(request_json):
    if not isinstance(request_json, dict):
        raise HTTPException(400, "device is required")
    return request_json


@app.post("/api/office/devices")
async def api_office_add(request: Request):
    body = _office_body(await request.json())
    with OFFICE_LOCK:
        try:
            dev = OFF.create_device(os.path.join(STATE, "office.json"), M, body, switch_port_choices())
        except ValueError as e:
            raise HTTPException(400, str(e))
    return dict(device=dev, office=_office_view())


@app.put("/api/office/devices/{dev_id}")
async def api_office_update(dev_id: str, request: Request):
    body = _office_body(await request.json())
    with OFFICE_LOCK:
        try:
            dev = OFF.update_device(os.path.join(STATE, "office.json"), M, dev_id, body, switch_port_choices())
        except KeyError:
            raise HTTPException(404, "no such device")
        except ValueError as e:
            raise HTTPException(400, str(e))
    return dict(device=dev, office=_office_view())


@app.delete("/api/office/devices/{dev_id}")
def api_office_delete(dev_id: str):
    with OFFICE_LOCK:
        try:
            done = OFF.delete_device(os.path.join(STATE, "office.json"), dev_id)
        except KeyError:
            raise HTTPException(404, "no such device")
    return dict(device=done, office=_office_view())


@app.put("/api/office/rooms/{room_id}")
async def api_office_room(room_id: str, request: Request):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "room access is required")
    with OFFICE_LOCK:
        try:
            reaches = OFF.set_room_access(os.path.join(STATE, "office.json"), room_id, body.get("reaches") or [], reset=bool(body.get("reset")))
        except ValueError as e:
            raise HTTPException(400, str(e))
    return dict(room=room_id, reaches=reaches, office=_office_view())


@app.get("/api/rack")
def api_rack():
    inv = inventory()
    occ = assign_ports(inv)
    sw = []
    for s in M.switches:
        info, cports, conf = TOPO.bridge_ports(s["bridge"], [p["name"] for p in s["ports"]], lambda n, b=s["bridge"]: port_media(b, n))
        ports = []
        for p in s["ports"]:
            o = occ[s["bridge"]].get(p["name"])
            q = dict(p, occupant=o)
            cp = cports.get(p["name"])
            if cp:
                q.update(media=cp["media"], speed=cp["speed"], poe=cp["poe"], model_port=cp["model_port"], catalog=True,
                         overridden=cp["overridden"], corrected=cp["corrected"])
            ports.append(q)
        extra = dict(catalog=info, conflicts=conf) if info else dict(catalog=None, conflicts=[])
        if info:
            extra["model"] = "%s (%s)" % (info["model"], s["model"].split("(", 1)[1].rstrip(")")) if "(" in s["model"] else info["model"]
        sw.append(dict(s, ports=ports, **extra))
    guests = [dict(vmid=g["vmid"], name=g["name"], kind=g["kind"], status=g["status"], role=g["role"], dtype=g["dtype"],
                   nics=[dict(key=n["key"], idx=n["idx"], ifname=(n["planned"] or {}).get("ifname") or n["live"].get("name") or n["key"],
                              bridge=n["live"]["bridge"], tag=n["live"]["tag"], trunks=n["live"]["trunks"], link_down=n["live"]["link_down"],
                              mac=n["live"]["mac"], cable=(n["planned"] or {}).get("cable", ""), mismatches=n["mismatches"],
                              lab_bridge=M.is_lab_bridge(n["live"]["bridge"])) for n in g["nics"]]) for g in inv["guests"]]
    host_links = [dict(id="C17", a=("labswa", "P27"), b=("labswb", "P27"), label="ISL C17 (LACP isl1a/isl1b)", role="isl"),
                  dict(id="C18", a=("labswa", "P28"), b=("labswb", "P28"), label="ISL C18 (LACP isl2a/isl2b)", role="isl"),
                  dict(id="C24", a=("labswa", "P4"), b=("labsvc", "nic0"), label="C24 nic0 · bond0 (active-backup) primary → SW-A P4", role="trunk"),
                  dict(id="C25", a=("labswb", "P4"), b=("labsvc", "nic1"), label="C25 nic1 · bond0 (active-backup) backup → SW-B P4", role="trunk")]
    for hl in host_links:
        meta = LK.ROLE[hl["role"]]
        hl["role_label"], hl["color"] = meta["label"], meta["color"]
    _annotate_rack(inv, sw, guests, host_links)
    return dict(mode=A.mode, switches=sw, guests=guests, host_links=host_links, edit_allowed=ALLOW_EDIT)


@app.get("/api/cabinet")
def api_cabinet():
    return CAB.check()


@app.get("/api/port/{vmid}/{idx}")
def api_port(vmid: int, idx: int):
    inv = inventory()
    g = next((x for x in inv["guests"] if x["vmid"] == vmid), None)
    if not g:
        raise HTTPException(404, "not a lab guest")
    n = next((x for x in g["nics"] if x["idx"] == idx), None)
    if not n:
        raise HTTPException(404, "no net%d" % idx)
    return dict(guest=dict(vmid=g["vmid"], name=g["name"], kind=g["kind"], status=g["status"], role=g["role"]), nic=n)


POS = {}


def _pos():
    if POS:
        return POS
    for i in range(5):
        POS["labisp%d" % (i + 1)] = (150 + i * 250, 200)
        POS[9011 + i] = (150 + i * 250, 110)
    POS.update({"internet": (650, -60), "labinet": (650, 20), 9021: (420, 330), 9022: (880, 330), "labsync1": (650, 300), "labsync2": (650, 360),
                "labswa": (400, 480), "labswb": (900, 480), "labsvc": (1250, 560), 9799: (1150, 420), 9031: (80, 620), 9041: (420, 640), 9051: (720, 640),
                "labpon": (40, 760), "labolt": (200, 760), 9033: (40, 880), 9032: (200, 880), "labhome": (360, 780), "labcctv": (560, 780),
                9740: (260, 900), 9744: (360, 940), 9745: (460, 900), 9746: (360, 1010), 9742: (560, 900), "lablan": (760, 780), 9750: (760, 900),
                "labjump": (1250, 1010)})
    svc = [9631, 9632, 9636, 9637, 9638, 9640, 9641]
    for i, v in enumerate(svc):
        POS[v] = (1000 + (i % 4) * 140, 700 + (i // 4) * 110)
    return POS


def _bare_topology(inv):
    """Nodes and edges for the real cable plan plus wherever each live NIC is plugged. Positions are hints;
    the page lays the tiers out. Missing ends (a lab NIC on vmbr1, …) are filled by _link_topology."""
    pos = _pos()
    nodes, edges = [], []
    nodes.append(dict(id="internet", label="Internet", type="cloud", x=pos["internet"][0], y=pos["internet"][1]))
    for s in M.switches:
        x, y = pos.get(s["bridge"], (1200, 1000))
        nodes.append(dict(id="br:" + s["bridge"], label="%s\n%s" % (s["label"], s["bridge"]), type="switch", kind=s["kind"], x=x, y=y, note=s["note"]))
    for g in inv["guests"]:
        x, y = pos.get(g["vmid"], (1200, 900))
        ips = []
        for n in g["nics"]:
            for a in (n["planned"] or {}).get("addrs", [])[:1]:
                if n["live"]["bridge"] != "labjump":
                    ips.append(a["ip"])
        nodes.append(dict(id="g:%d" % g["vmid"], label="%s\n%s %d" % (g["name"], g["kind"].upper(), g["vmid"]), type=g["dtype"], status=g["status"],
                          x=x, y=y, vmid=g["vmid"], ips=ips[:3], mism=sum(len(n["mismatches"]) for n in g["nics"])))
        for n in g["nics"]:
            pn = n["planned"] or {}
            live = n["live"]
            vl = ("VLAN %s" % live["tag"]) if live["tag"] else (("trunk %s" % live["trunks"]) if live["trunks"] else "untagged")
            ip = (pn.get("addrs") or [{}])[0].get("ip", "") if pn.get("bridge") == live["bridge"] else ""
            cab = pn.get("cable", "") if pn.get("bridge") == live["bridge"] else ""
            edges.append(dict(id="e:%d:%d" % (g["vmid"], n["idx"]), source="g:%d" % g["vmid"], target="br:" + live["bridge"],
                              label=" · ".join(x for x in (cab, vl, ip) if x), vmid=g["vmid"], idx=n["idx"], setup=live["bridge"] == "labjump",
                              state="down" if live["link_down"] else ("off" if g["status"] != "running" else "up"),
                              mism=len(n["mismatches"]), trunk=bool(live["trunks"])))
    edges += [dict(id="isl", source="br:labswa", target="br:labswb", label="ISL C17+C18 LACP · all VLANs", state="up", host=True),
              dict(id="svca", source="br:labswa", target="br:labsvc", label="C24 nic0 · trunk 60,99", state="up", host=True),
              dict(id="svcb", source="br:labswb", target="br:labsvc", label="C25 nic1 · trunk 60,99", state="up", host=True),
              dict(id="inet", source="br:labinet", target="internet", label="host NAT", state="up", host=True)]
    _link_topology(nodes, edges)
    return nodes, edges


def _annotate_rack(inv, sw, guests, host_links):
    """Copy link roles and the access story onto the cabling payload, and add read-only faceplates for host bridges."""
    nodes, edges = _bare_topology(inv)
    LK.decorate(nodes, edges, inv, M)
    acc = {n["id"]: n.get("access") for n in nodes}
    by_e = {e["id"]: e for e in edges}
    for g in guests:
        g["access"] = acc.get("g:%d" % g["vmid"])
        for n in g["nics"]:
            e = by_e.get("e:%d:%d" % (g["vmid"], n["idx"]))
            if e:
                n["role"], n["role_label"], n["color"] = e["role"], e["role_label"], e["color"]
    sw.extend(LK.external_switches(inv, M))
    for s in sw:
        s["access"] = acc.get("br:" + s["bridge"])
        for p in s.get("ports") or []:
            o = p.get("occupant")
            if not o:
                continue
            e = by_e.get("e:%s:%s" % (o.get("vmid"), o.get("idx")))
            if e and not o.get("role"):
                o["role"], o["role_label"], o["color"] = e["role"], e["role_label"], e["color"]


@app.get("/api/topology")
def api_topology():
    inv = inventory()
    nodes, edges = _bare_topology(inv)
    LK.decorate(nodes, edges, inv, M)
    return dict(nodes=nodes, edges=edges, legend=LK.legend(), mode=A.mode)


def _link_topology(nodes, edges):
    """Every edge endpoint must be a node. A lab-* guest NIC on a host bridge (vmbr0, vmbr1, …) has no lab-switch
    node; without one, cytoscape throws and the Topology tab stays blank. The added node is read-only: it is not a
    lab bridge, and cable edits still refuse vmbr*."""
    ids = {n["id"] for n in nodes}
    for e in edges:
        for end in (e.get("source"), e.get("target")):
            if not end or end in ids:
                continue
            br = end[3:] if str(end).startswith("br:") else ""
            name = br or "(no bridge)"
            nodes.append(dict(id=end, label="%s\nexternal host" % name, type="switch", external=True,
                              x=1680, y=200, note="Read-only host bridge %s. Not a lab switch: Network Builder does not edit it." % name))
            ids.add(end)


# ----------------------------------------------------------------------------- cable edits
def _effect(g, pn, action, new_bridge=None, new_tag=None):
    if not pn:
        return "This NIC is not in the kit plan."
    cab = pn.get("cable") or pn["key"]
    name = g["name"]
    mem = pn.get("member_of")
    if action == "unplug":
        if mem == "lagg0" and "SFP1" in pn.get("role", ""):
            return "%s SFP1 (%s) down: lagg0 fails over to SFP2 on SW-B within ~1-3 s (failover-test lagg_member_down, limit %ss). Both down = this edge unit loses all internal VLANs and CARP should move to the other unit." % (name, cab, M.c.get("MAX_OUT_LAGG", "3"))
        if mem == "lagg0":
            return "%s %s (%s) down: %s keeps running on the other lagg0 member; you lose the redundancy until it is plugged back." % (name, pn["ifname"], cab, name)
        if mem == "lagg1":
            return "One SYNC cable (%s) down: lagg1 keeps pfsync/XMLRPC on the other one. Both down = no state sync (a failover would drop sessions)." % cab
        if mem == "bond-up":
            return "MikroTik %s (%s) down: bond-up (active-backup) moves to the other member; PPPoE sessions stay up." % (pn["ifname"], cab)
        if mem == "bond-olt":
            return "MikroTik %s (%s) down: bond-olt moves to the other OLT uplink; subscribers should not notice." % (pn["ifname"], cab)
        if g["dtype"] == "vyos" and pn["idx"] == 0:
            return "VyOS WAN1 (C31) down: VyOS fails over to WAN2, but the edge still routes 10.50/10.55 to 10.51.0.4 -> the lab loses internet (known design gap, lab_wan1_down)."
        if pn["bridge"] == "labjump":
            return "Only the LAB-ONLY setup port goes down: production traffic is unaffected, but the host loses SSH/GUI access to %s (health checks and all-in-one.sh fail for it)." % name
        if pn["bridge"].startswith("labisp"):
            return "%s WAN %s (%s) down: dpinger marks this ISP gateway down on %s; gateway groups move traffic to the next tier. On MAIN a CARP interface link-down also demotes CARP: BACKUP may take over all VIPs." % (name, pn["ifname"], cab, name)
        if pn["bridge"] == "labpon":
            return "%s %s on the PON side down: the subscribers/ONUs behind it lose their path." % (name, pn["ifname"])
        return "%s %s (%s) down: everything %s does on %s stops (%s)." % (name, pn["ifname"], cab, name, pn["bridge"], pn.get("role", ""))
    if action == "plug":
        return "Cable %s plugged back: the link comes up; bonds/laggs re-add the member, DHCP clients renew." % cab
    old = "%s %s" % (pn["bridge"], ("tag %s" % pn["tag"]) if pn.get("tag") else ("trunk %s" % pn["trunks"]) if pn.get("trunks") else "untagged")
    new = "%s %s" % (new_bridge, ("tag %s" % new_tag) if new_tag else "")
    z = E.zone_for_vlan(int(new_tag)) if new_tag and str(new_tag).isdigit() else None
    msg = "%s %s moves from %s to %s. It leaves its current broadcast domain" % (name, pn["ifname"], old, new)
    msg += (" and joins %s (%s): its configured address only works if it is in %s." % (z.name, z.cidr, z.cidr)) if z else "; check that the guest's address fits the new network."
    return msg


def _validate(vmid, idx):
    inv_g = next((g for g in A.list_guests() if g["vmid"] == vmid), None)
    if not inv_g or not M.is_lab_guest(vmid, inv_g["name"]):
        raise HTTPException(403, "refused: %s is not a lab-* guest in 9000-9799" % vmid)
    cfg = A.config(inv_g["kind"], vmid)
    key = "net%d" % idx
    if key not in cfg:
        raise HTTPException(404, "%s has no %s" % (inv_g["name"], key))
    cur = parse_net(inv_g["kind"], cfg[key])
    if not M.is_lab_bridge(cur["bridge"]):
        raise HTTPException(403, "refused: %s is on %s, which is not a lab bridge" % (key, cur["bridge"]))
    return inv_g, cfg, key, cur


def _preview(req):
    vmid, idx, action = int(req["vmid"]), int(req["idx"]), req["action"]
    g, cfg, key, cur = _validate(vmid, idx)
    old = cfg[key]
    pg = M.by_id.get(vmid)
    pn = next((n for n in pg["nics"] if n["idx"] == idx), None) if pg else None
    port = req.get("port")
    if action == "unplug":
        new = set_net_fields(old, link_down=True)
    elif action == "plug":
        new = set_net_fields(old, link_down=False)
    elif action == "move":
        br = req.get("bridge")
        if not br or not M.is_lab_bridge(br):
            raise HTTPException(403, "refused: target bridge %s is not a lab bridge" % br)
        sw = M.switch(br)
        pp = next((p for p in sw["ports"] if p["name"] == port), None) if port else None
        if port and not pp:
            raise HTTPException(400, "%s has no port %s" % (sw["label"], port))
        if pp and (pp["mode"] == "isl" or pp.get("host")):
            raise HTTPException(400, "%s %s is a host link (%s), not a guest port" % (sw["label"], port, pp.get("host") or "ISL"))
        tag, trunks = "keep", "keep"
        if "tag" in req and req["tag"] not in (None, ""):
            tag, trunks = int(req["tag"]), None
        elif pp and pp["mode"] == "access":
            tag, trunks = int(pp["vlan"]), None
        elif pp and pp["mode"] == "trunk":
            tag, trunks = None, pp["vlan"].replace(",", ";")
        elif pp and pp["mode"] == "untagged" and not sw["vlan_aware"]:
            tag, trunks = None, None
        new = set_net_fields(old, bridge=br, tag=tag, trunks=trunks)
    else:
        raise HTTPException(400, "action must be unplug, plug or move")
    if new == old:
        raise HTTPException(400, "nothing would change")
    tool = "qm" if g["kind"] == "vm" else "pct"
    nd = parse_net(g["kind"], new)
    eff = _effect(g, pn, action, nd["bridge"], nd["tag"])
    warn = []
    if g["status"] != "running":
        warn.append("Guest is %s: the change is stored and takes effect at the next start." % g["status"])
    if g["kind"] == "ct" and action in ("unplug", "plug"):
        warn.append("Containers: link_down needs a Proxmox VE version whose pct supports it (verify: pct set %d --%s ...,link_down=1)." % (vmid, key))
    token = hashlib.sha256(("%s|%s|%s|%s" % (vmid, key, old, new)).encode()).hexdigest()[:16]
    return dict(vmid=vmid, idx=idx, key=key, guest=g["name"], kind=g["kind"], action=action, old=old, new=new, port=port,
                command="%s set %d --%s '%s'" % (tool, vmid, key, new), undo_command="%s set %d --%s '%s'" % (tool, vmid, key, old),
                api="PUT /nodes/<node>/%s/%d/config  %s=%s" % ("qemu" if g["kind"] == "vm" else "lxc", vmid, key, new),
                effect=eff, warnings=warn, token=token, digest=cfg.get("digest", ""))


@app.post("/api/cable/preview")
async def cable_preview(request: Request):
    return _preview(await request.json())


def _log(entry):
    os.makedirs(os.path.dirname(ACTION_LOG) or ".", exist_ok=True)
    with open(ACTION_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


def _actions():
    if not os.path.exists(ACTION_LOG):
        return []
    out = []
    for line in open(ACTION_LOG):
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def _apply_cable(req):
    """Apply a previewed cable change. Digest is sent to Proxmox; a stale preview token is refused."""
    if not ALLOW_EDIT:
        raise HTTPException(403, "edits are disabled (NB_ALLOW_EDIT=0)")
    with LOCK:
        pv = _preview(req)
        if req.get("token") != pv["token"]:
            raise HTTPException(409, "the NIC changed since the preview; preview again")
        A.set_net(pv["kind"], pv["vmid"], pv["key"], pv["new"], pv["digest"] or None)
        aid = "a%d" % int(time.time() * 1000)
        entry = dict(id=aid, time=time.strftime("%Y-%m-%d %H:%M:%S %z"), mode=A.mode, action=pv["action"], vmid=pv["vmid"], guest=pv["guest"],
                     key=pv["key"], old=pv["old"], new=pv["new"], command=pv["command"], undo_command=pv["undo_command"], effect=pv["effect"],
                     digest=pv.get("digest") or "")
        _log(entry)
        if pv["action"] == "move" and pv.get("port"):
            st = _ports_state()
            st["%s:%s" % (pv["vmid"], pv["idx"])] = dict(bridge=parse_net(pv["kind"], pv["new"])["bridge"], port=pv["port"])
            _save_ports_state(st)
    return entry


@app.post("/api/cable/apply")
async def cable_apply(request: Request):
    return _apply_cable(await request.json())


@app.post("/api/cable/undo/{aid}")
def cable_undo(aid: str):
    if not ALLOW_EDIT:
        raise HTTPException(403, "edits are disabled")
    with LOCK:
        e = next((x for x in _actions() if x.get("id") == aid), None)
        if not e:
            raise HTTPException(404, "no such action")
        g, cfg, key, cur = _validate(e["vmid"], int(e["key"][3:]))
        if cfg[key] != e["new"]:
            raise HTTPException(409, "%s %s changed after that action; undo would overwrite a newer change (now: %s)" % (e["guest"], key, cfg[key]))
        A.set_net(g["kind"], e["vmid"], key, e["old"], cfg.get("digest") or None)
        u = dict(id="u%d" % int(time.time() * 1000), time=time.strftime("%Y-%m-%d %H:%M:%S %z"), mode=A.mode, action="undo", undoes=aid,
                 vmid=e["vmid"], guest=e["guest"], key=key, old=e["new"], new=e["old"], command=e["undo_command"], undo_command=e["command"], effect="undo of %s" % aid)
        _log(u)
        st = _ports_state()
        st.pop("%s:%s" % (e["vmid"], key[3:]), None)
        _save_ports_state(st)
    return u


@app.get("/api/actions")
def api_actions():
    return list(reversed(_actions()))[:100]


# ----------------------------------------------------------------------------- health checks
CHECKS = [dict(id="failover_check", label="failover-test.sh --check", expect="all probes work", timeout=180),
          dict(id="panel_paths", label="panel test-paths.sh", expect="8 passed, 0 failed", timeout=120),
          dict(id="mt_ppp", label="MikroTik PPPoE sessions", expect=">= %d" % (int(M.c.get("BNG_PPPOE_SESSIONS", "200")) + 1), timeout=30),
          dict(id="bng_count", label="BNG Blaster established", expect=">= %s" % M.c.get("BNG_PPPOE_SESSIONS", "200"), timeout=30),
          dict(id="acs_devices", label="GenieACS devices", expect=">= %s" % M.c.get("CPE_SIM_COUNT", "5"), timeout=30)]
LAST = {}
REDACT = re.compile(r"(?i)(secret|password|passwd|token|_PASS)\s*[=:]\s*\S+")


def _judge(cid, out, rc):
    num = re.sub(r"\D", "", out.strip().splitlines()[-1]) if out.strip() else ""
    if cid == "failover_check":
        return "ok" if rc == 0 and "[warn]" not in out else "fail"
    if cid == "panel_paths":
        return "ok" if "8 passed, 0 failed" in out else "fail"
    lim = {"mt_ppp": int(M.c.get("BNG_PPPOE_SESSIONS", "200")) + 1, "bng_count": int(M.c.get("BNG_PPPOE_SESSIONS", "200")),
           "acs_devices": int(M.c.get("CPE_SIM_COUNT", "5"))}[cid]
    return "ok" if num and int(num) >= lim else "fail"


@app.get("/api/checks")
def api_checks():
    return [dict(c, last=LAST.get(c["id"])) for c in CHECKS]


@app.post("/api/checks/{cid}")
def api_run_check(cid: str):
    c = next((x for x in CHECKS if x["id"] == cid), None)
    if not c:
        raise HTTPException(404, "unknown check")
    t0 = time.time()
    if A.mode == "mock":
        out = open(os.path.join(NB_DIR, "mock", "checks", cid + ".txt")).read()
        rc = 0
        time.sleep(0.3)
    else:
        try:
            p = subprocess.run(CHECK_CMD + [cid], capture_output=True, text=True, timeout=c["timeout"])
            out, rc = (p.stdout + p.stderr), p.returncode
        except subprocess.TimeoutExpired:
            out, rc = "timeout after %ss" % c["timeout"], 124
    out = REDACT.sub(r"\1=<hidden>", re.sub(r"\x1b\[[0-9;]*m", "", out))[-6000:]
    res = dict(status=_judge(cid, out, rc), rc=rc, output=out, seconds=round(time.time() - t0, 1), time=time.strftime("%H:%M:%S"))
    LAST[cid] = res
    return res


# ----------------------------------------------------------------------------- links
def _lnms_note(ids):
    if 9632 not in ids:
        return "not installed. On the Proxmox host: bash ./scripts/all-in-one.sh librenms"
    return "installed: CT 9632 lab-librenms on 10.60.0.32 (VLAN 60) and 172.31.254.32 (labjump). Login is in /var/lib/isp-lab/secrets.env."


def _lqos_note(ids):
    if 9034 not in ids:
        return "not installed. On the Proxmox host: bash ./scripts/all-in-one.sh libreqos"
    nic = _live_nic(9031, 0)
    qos_br = M.c.get("BR_QOS") or "labqos"
    if nic and nic.get("bridge") == qos_br and not nic.get("link_down"):
        return "inline on TR_MT (MikroTik ether1 is on %s). Bypass: bash ./scripts/all-in-one.sh libreqos off" % qos_br
    return "VM 9034 is installed and the direct MikroTik to SW-A link is in place. Insert: bash ./scripts/all-in-one.sh libreqos"


@app.get("/api/links")
def api_links():
    inv_ids = {g["vmid"] for g in A.list_guests()}
    h = PUBLIC_HOST
    L = [dict(label="Network Builder (this app)", url="http://localhost:%d" % PORT, via="ssh -L %d:127.0.0.1:%d root@%s" % (PORT, PORT, h), installed=True),
         dict(label="Proxmox VE", url="https://%s:8006" % h, via="direct", installed=True),
         dict(label="pfSense MAIN", url="https://localhost:8443", via="ssh -L 8443:172.31.254.2:443 root@%s" % h, installed=9021 in inv_ids),
         dict(label="pfSense BACKUP", url="https://localhost:8444", via="ssh -L 8444:172.31.254.3:443 root@%s" % h, installed=9022 in inv_ids),
         dict(label="pfSense HOME", url="https://localhost:8445", via="ssh -L 8445:172.31.254.41:443 root@%s" % h, installed=9041 in inv_ids),
         dict(label="GenieACS UI", url="http://localhost:3000", via="ssh -J root@%s -L 3000:10.60.0.41:3000 root@172.31.254.100" % h, installed=9641 in inv_ids),
         dict(label="Uptime Kuma", url="http://localhost:3001", via="ssh -J root@%s -L 3001:10.60.0.38:3001 root@172.31.254.100" % h, installed=9638 in inv_ids),
         dict(label="SmokePing", url="http://localhost:8080/smokeping/", via="ssh -J root@%s -L 8080:10.60.0.37:80 root@172.31.254.100" % h, installed=9637 in inv_ids),
         dict(label="LibreQoS UI", url="http://localhost:9123", via="ssh -L 9123:172.31.254.34:9123 root@%s" % h, installed=9034 in inv_ids,
              note=_lqos_note(inv_ids)),
         dict(label="LibreNMS", url="http://localhost:8000", via="ssh -L 8000:172.31.254.32:8000 root@%s" % h, installed=9632 in inv_ids,
              note=_lnms_note(inv_ids)),
         dict(label="MikroTik (WinBox / SSH)", url="", via="ssh -L 8291:172.31.254.4:8291 root@%s  then WinBox localhost" % h, installed=9031 in inv_ids)]
    return L


# ----------------------------------------------------------------------------- planner, simulator, QoS, scenarios
def _live_nic(vmid, idx):
    for g in A.list_guests():
        if g["vmid"] == vmid and M.is_lab_guest(vmid, g["name"]):
            cfg = A.config(g["kind"], vmid)
            if "net%d" % idx in cfg:
                d = parse_net(g["kind"], cfg["net%d" % idx])
                return d
    return None


@app.post("/api/plan")
async def api_plan(request: Request):
    req = await request.json()
    return P.plan(req, live_nic=_live_nic(int(req["vmid"]), int(req.get("idx", 0))))


@app.post("/api/plan/save")
async def api_plan_save(request: Request):
    import yaml
    plan = await request.json()
    sc = plan_to_scenario(plan)
    fn = re.sub(r"[^A-Za-z0-9_.-]", "-", sc["id"]) + ".yaml"
    p = os.path.join(STATE, "plans", fn)
    with open(p, "w") as f:
        yaml.safe_dump(sc, f, sort_keys=False, allow_unicode=True, width=140)
    return dict(saved=p, id=sc["id"], file=fn)


def _live_nics():
    out = []
    inv = inventory()
    for g in inv["guests"]:
        for n in g["nics"]:
            out.append(dict(guest=g["name"], vmid=g["vmid"], idx=n["idx"], bridge=n["live"]["bridge"], tag=n["live"]["tag"], trunks=n["live"]["trunks"],
                            ifname=(n["planned"] or {}).get("ifname") or n["key"], cable=(n["planned"] or {}).get("cable", "")))
    return out


@app.get("/api/sim/meta")
def sim_meta():
    return dict(device_types=[dict(id=k, label=v["label"]) for k, v in DEVICE_TYPES.items()],
                switches=switch_port_choices())


@app.post("/api/sim")
async def api_sim(request: Request):
    req = await request.json()
    if not M.switch(req.get("bridge", "")):
        raise HTTPException(400, "unknown lab bridge")
    try:
        return S.analyse(req, _live_nics())
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/qos")
def api_qos():
    f = Q.kit_state(M)
    ids = {g["vmid"] for g in A.list_guests()}
    nic = _live_nic(9031, 0)
    qos_br = M.c.get("BR_QOS") or "labqos"
    f["libreqos"] = 9034 in ids
    f["libreqos_inline"] = bool(f["libreqos"] and nic and nic.get("bridge") == qos_br and not nic.get("link_down"))
    f["librenms"] = 9632 in ids
    return dict(facts=f, state=Q.state_rows(f), hints=Q.hints(f), grades=Q.grade_table(),
                grade_note="Approximate, Waveform-style grades from added latency under load. The real A+ must be measured on the real ISP line.",
                runner="bash ./netbuilder/tools/bufferbloat-test.sh 9750 5 20",
                scenarios=[s for s in _scenarios() if s["id"].startswith(("qos-", "monitoring-"))])


@app.post("/api/qos/grade")
async def api_grade(request: Request):
    req = await request.json()
    if "added_ms" in req:
        return dict(grade=Q.grade(req["added_ms"]))
    return Q.added_latency(Q.parse_ping(req.get("idle", "")), Q.parse_ping(req.get("loaded", "")))


def _scenarios():
    import yaml
    out = []
    for d, origin in ((os.path.join(NB_DIR, "scenarios"), "kit"), (os.path.join(STATE, "plans"), "saved plan")):
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.endswith((".yaml", ".yml")):
                try:
                    sc = yaml.safe_load(open(os.path.join(d, fn)))
                    sc["_file"] = fn
                    sc["_origin"] = origin
                    out.append(sc)
                except Exception as e:  # noqa
                    out.append(dict(id=fn, title=fn, error=str(e), _origin=origin))
    return out


@app.get("/api/scenarios")
def api_scenarios():
    return _scenarios()


# ----------------------------------------------------------------------------- v2 phase 1: login
def _client(request):
    return request.client.host if request.client else ""


@app.post("/api/login")
async def api_login(request: Request):
    if not _same_origin(request.headers):
        raise HTTPException(403, "bad origin")
    try:
        req = await request.json()
    except Exception:
        req = {}
    tok, err = await asyncio.get_running_loop().run_in_executor(None, AUTH.login, str(req.get("user", "admin")), str(req.get("password", "")), _client(request))
    if not tok:
        return JSONResponse(status_code=503 if "not set" in (err or "") else (429 if "too many" in (err or "") else 401), content=dict(error=err))
    r = JSONResponse(dict(ok=True))
    r.set_cookie(AU.COOKIE, tok, max_age=AU.MAX_AGE, httponly=True, samesite="strict", path="/")
    return r


@app.get("/api/health")
def api_health():
    """Public liveness check for the installer (no lab data)."""
    return dict(ok=True, version=app.version, mode=A.mode, login_configured=AUTH.configured(), terminal=TERMINAL)


@app.post("/api/logout")
def api_logout(request: Request):
    AUTH.logout(request.cookies.get(AU.COOKIE))
    r = JSONResponse(dict(ok=True))
    r.delete_cookie(AU.COOKIE, path="/")
    return r


@app.get("/api/session")
def api_session(request: Request):
    s = _session_of(request)
    if not s:
        return JSONResponse(status_code=401, content=dict(error="login required", configured=AUTH.configured()))
    return dict(user=s["user"], csrf=s["csrf"], expires_in=int(AU.MAX_AGE - (time.time() - s["created"])), idle_limit=AU.IDLE)


# ----------------------------------------------------------------------------- v2 phase 0: catalog + topology
@app.get("/api/catalog/meta")
def api_catalog_meta():
    return dict(vendors=CATALOG.vendors(), classes=CAT.CLASSES, media=CAT.MEDIA, total=len(CATALOG.models), meta=CATALOG.meta,
                corrected=CATALOG.conflicts(), license="NetBox devicetype-library data: CC0-1.0 (public domain). Custom models: kit data.")


@app.get("/api/catalog")
def api_catalog(q: str = "", cls: str = "", vendor: str = "", media: str = "", source: str = "", limit: int = 60, offset: int = 0):
    total, items = CATALOG.search(q, cls, vendor, media, source, max(1, min(limit, 200)), max(0, offset))
    return dict(total=total, items=items)


@app.get("/api/catalog/model/{mid}")
def api_catalog_model(mid: str):
    m = CATALOG.get(mid)
    if not m:
        raise HTTPException(404, "unknown model")
    rows = [[dict(port=p.get("label") or p["name"], name=p["name"], nic=None, badge="", media=p["media"], speed=p.get("speed", ""),
                  poe=p.get("poe", ""), mgmt=bool(p.get("mgmt")), corrected=bool(p.get("corrected"))) for p in r] for r in CAT.layout_rows(m, m["ports"])]
    used_by = [d for d, e in list(TOPO.kit.items()) + list(TOPO.user().items()) if (TOPO.entry(d).get("model") == mid)]
    return dict(model=m, rows=rows, brand=m.get("brand") or CAT.BRAND.get(m["vendor"], "#26364d"), used_by=sorted(set(used_by)))


def _peers(inv, occ):
    """nic -> (media, speed, 'SW-A P25') of the switch port each guest NIC is plugged into."""
    out = {}
    for s in M.switches:
        info, cports, _ = TOPO.bridge_ports(s["bridge"], [p["name"] for p in s["ports"]], lambda n, b=s["bridge"]: port_media(b, n))
        for pname, o in occ.get(s["bridge"], {}).items():
            m, sp = (cports[pname]["media"], cports[pname]["speed"]) if pname in cports else port_media(s["bridge"], pname)
            out.setdefault(o["vmid"], {})[o["idx"]] = (m, sp, "%s %s" % (s["label"], pname))
    return out


@app.get("/api/faceplates")
def api_faceplates():
    inv = inventory()
    occ = assign_ports(inv)
    peers = _peers(inv, occ)
    out = {}
    for g in inv["guests"]:
        fp = TOPO.faceplate(g["vmid"], [dict(idx=n["idx"], key=n["key"]) for n in g["nics"]], peers.get(g["vmid"]))
        if fp:
            out[str(g["vmid"])] = fp
    return out


def _devices(inv=None):
    inv = inv or inventory()
    out = []
    for g in inv["guests"]:
        e = TOPO.entry(g["vmid"])
        out.append(dict(device=str(g["vmid"]), kind="guest", name=g["name"], role=g["role"], nics=len(g["nics"]), model=e.get("model", ""),
                        source=e.get("_source", "")))
    for s in M.switches:
        e = TOPO.entry(s["bridge"])
        out.append(dict(device=s["bridge"], kind="bridge", name=s["label"], role=s["model"], nics=len(s["ports"]), model=e.get("model", ""),
                        source=e.get("_source", "")))
    return out


@app.get("/api/topology/devices")
def api_topo_devices():
    return _devices()


def _resolve(dev):
    inv = inventory()
    if dev.isdigit():
        g = next((x for x in inv["guests"] if str(x["vmid"]) == dev), None)
        if not g:
            raise HTTPException(404, "not a lab guest")
        occ = assign_ports(inv)
        return dict(device=dev, kind="guest", name=g["name"], faceplate=TOPO.faceplate(g["vmid"], [dict(idx=n["idx"], key=n["key"]) for n in g["nics"]],
                                                                                         _peers(inv, occ).get(g["vmid"])), entry=_clean(TOPO.entry(dev)))
    s = M.switch(dev)
    if not s:
        raise HTTPException(404, "unknown device")
    info, cports, conf = TOPO.bridge_ports(dev, [p["name"] for p in s["ports"]], lambda n: port_media(dev, n))
    return dict(device=dev, kind="bridge", name=s["label"], catalog=info, ports=cports, conflicts=conf, entry=_clean(TOPO.entry(dev)))


def _clean(e):
    return {k: v for k, v in e.items() if k not in ("kit_ports",)}


@app.get("/api/topology/device/{dev}")
def api_topo_device(dev: str):
    return _resolve(dev)


def _valid_dev(dev):
    if not (str(dev).isdigit() and M.is_lab_guest(int(dev), next((g["name"] for g in A.list_guests() if str(g["vmid"]) == str(dev)), ""))) and not M.switch(str(dev)):
        raise HTTPException(400, "not a lab device")
    return str(dev)


@app.post("/api/topology/assign")
async def api_topo_assign(request: Request):
    req = await request.json()
    dev = _valid_dev(req.get("device", ""))
    try:
        TOPO.assign(dev, str(req.get("model", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    _log(dict(id="t%d" % int(time.time() * 1000), time=time.strftime("%Y-%m-%d %H:%M:%S %z"), mode=A.mode, action="model", vmid=dev, guest=dev,
              key="", old="", new=req.get("model"), command="topology.yaml: %s -> %s" % (dev, req.get("model")), undo_command="Catalog tab: reset to kit",
              effect="drawing/checks only, no Proxmox change"))
    return _resolve(dev)


@app.post("/api/topology/override")
async def api_topo_override(request: Request):
    req = await request.json()
    dev = _valid_dev(req.get("device", ""))
    try:
        TOPO.override(dev, port=req.get("port"), change=req.get("change"), add=req.get("add"), remove=req.get("remove"), clear=req.get("clear"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _resolve(dev)


@app.post("/api/topology/reset")
async def api_topo_reset(request: Request):
    req = await request.json()
    dev = _valid_dev(req.get("device", ""))
    TOPO.reset(dev)
    return _resolve(dev)


# ----------------------------------------------------------------------------- v2 phase 1: terminal
BROKER = TERM.Broker(STATE, audit, A.mode, NB_DIR, key_file=SSH_KEY, console_cmd=CONSOLE_CMD)


def term_targets():
    inv = inventory()
    guests = [dict(vmid=g["vmid"], name=g["name"], kind=g["kind"], status=g["status"]) for g in inv["guests"]]
    serial = {g["vmid"] for g in inv["guests"] if g.get("serial")}
    return TERM.build_targets(M.c, guests, serial, TERMINAL_ROOT)


@app.get("/api/term/targets")
def api_term_targets():
    if not TERMINAL:
        return dict(enabled=False, targets=[], why="terminal is off (NB_TERMINAL=0)")
    return dict(enabled=True, root=TERMINAL_ROOT, targets=term_targets(), active=list(BROKER.active.values()),
                note="SSH uses the lab key from the server; passwords are typed into the terminal only and never stored.")


@app.get("/api/term/recordings")
def api_term_recordings():
    return BROKER.recordings()


@app.get("/api/term/recording/{rid}")
def api_term_recording(rid: str):
    try:
        return BROKER.recording(rid)
    except (ValueError, OSError):
        raise HTTPException(404, "no such recording")


@app.get("/api/audit")
def api_audit():
    if not os.path.exists(AUDIT_LOG):
        return []
    out = []
    for line in open(AUDIT_LOG):
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return list(reversed(out))[:200]


@app.websocket("/ws/term")
async def ws_term(ws: WebSocket):
    s = _session_of(ws)
    if not s or not _same_origin(ws.headers) or ws.query_params.get("csrf") != s["csrf"]:
        await ws.close(code=4401)
        return
    if not TERMINAL:
        await ws.close(code=4403)
        return
    await ws.accept()
    try:
        first = json.loads(await ws.receive_text())
        t = TERM.find_target(first.get("target"), await asyncio.get_running_loop().run_in_executor(None, term_targets))
        cols, rows = max(20, min(500, int(first.get("cols", 100)))), max(5, min(200, int(first.get("rows", 30))))
    except Exception as e:  # noqa
        await ws.send_text(json.dumps(dict(t="err", d="refused: %s" % e)))
        await ws.close()
        return
    await BROKER.run(ws, s["user"], t, cols, rows)
    try:
        await ws.close()
    except Exception:
        pass


# ----------------------------------------------------------------------------- v2 phase 2 + 4: command center and quick actions
def _ping_targets():
    return [(tid, vmid, ip) for tid, vmid, _u, ip, _l, _o in TERM.ssh_target_table(M.c)]


def _cc_flags():
    return dict(power=POWER, allow_edit=ALLOW_EDIT, terminal=TERMINAL)


def _pve_node():
    return getattr(A, "node", None) or os.environ.get("NB_NODE") or ("mock" if A.mode == "mock" else "pve")


def _user(request):
    return getattr(request.state, "user", "") or ""


def _choices():
    return QU.ssh_choices(M.c, A.list_guests(), M)


def _one_target(tid):
    row = next((c for c in _choices() if c["id"] == tid), None)
    if not row:
        raise QU.QuickError(403, "refused: %s is not an allowed lab SSH target" % tid)
    return row


def _port_preview(req):
    shut = req.get("shut", req.get("action"))
    if shut in (True, 1, "1", "true", "shut", "unplug"):
        action, shutting = "unplug", True
    elif shut in (False, 0, "0", "false", "noshut", "no-shut", "plug"):
        action, shutting = "plug", False
    else:
        raise QU.QuickError(400, "shut must be true (link_down=1) or false (link_down=0)")
    pv = dict(_preview(dict(vmid=req.get("vmid"), idx=req.get("idx"), action=action)))
    br = parse_net(pv["kind"], pv["old"]).get("bridge")
    QU.assert_lab_bridge(M, br)
    pv["shut"] = shutting
    pv["before_link"] = "up (link_down=0)" if shutting else "down (link_down=1)"
    pv["after_link"] = "down (link_down=1)" if shutting else "up (link_down=0)"
    return pv


def _config_text(target, req, allow_empty=False):
    text = req.get("text")
    if req.get("preset") and not (isinstance(text, str) and text.strip()):
        text = QU.preset_by_id(target, _scenarios(), req.get("preset"))["text"]
    return QU.assert_config(text, allow_empty=allow_empty)


async def _push_config(target, text):
    kind = QU.push_kind(target.get("os"), text)
    if A.mode == "mock":
        return dict(ok=True, mode="mock", kind=kind, rc=0,
                    note="MOCK: snapshot saved locally; no device was contacted")
    try:
        return await QU.push_remote(target, text, SSH_KEY, BROKER.known)
    except QU.QuickError as e:
        return dict(ok=False, mode="live", kind=kind, rc=1, note=e.detail)
    except Exception as e:  # noqa: BLE001 — the local snapshot is already saved; surface why the push failed
        return dict(ok=False, mode="live", kind=kind, rc=1, note=type(e).__name__)


CC = LIVE.CommandCenter(A, M, inventory, _ping_targets(), A.mode == "mock", flags_fn=_cc_flags)
CFG = QU.ConfigStore(STATE)


@app.on_event("startup")
async def _start_cc():
    CC.start()


@app.get("/api/cc/snapshot")
async def api_cc_snapshot(since: int = 0):
    if not CC.state["updated"]:
        await CC.poll()
    return CC.snapshot(since)


@app.get("/api/cc/stream")
async def api_cc_stream(request: Request):
    """Server-Sent Events: a snapshot every 5 s (events only since the last one)."""
    async def gen():
        last = 0
        sent = 0
        while True:
            if await request.is_disconnected():
                return
            if CC.state["updated"] != sent:
                snap = CC.snapshot(last)
                sent = CC.state["updated"]
                if snap["events"]:
                    last = snap["events"][-1]["id"]
                yield "event: snapshot\ndata: %s\n\n" % json.dumps(snap)
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/cc/targets")
def api_cc_targets():
    return dict(targets=_choices())


@app.post("/api/cc/power/preview")
async def api_cc_power_preview(request: Request):
    req = await request.json()
    g = QU.lab_guest(A, M, req.get("vmid"))
    return QU.power_preview(g, req.get("action"), _pve_node(), POWER, A.mode == "mock")


@app.post("/api/cc/power/apply")
async def api_cc_power_apply(request: Request):
    req = await request.json()
    g = QU.lab_guest(A, M, req.get("vmid"))
    pv = QU.power_apply(A, g, req.get("action"), req.get("token"), _pve_node(), POWER, A.mode == "mock")
    audit(dict(event="cc_power", user=_user(request), guest=pv["guest"], vmid=pv["vmid"], action=pv["action"],
               command=pv["command"], api=pv["api"], mock=pv["mock"]))
    return pv


@app.post("/api/cc/port/preview")
async def api_cc_port_preview(request: Request):
    return _port_preview(await request.json())


@app.post("/api/cc/port/apply")
async def api_cc_port_apply(request: Request):
    req = await request.json()
    pv = _port_preview(req)
    entry = _apply_cable(dict(vmid=pv["vmid"], idx=pv["idx"], action=pv["action"], token=req.get("token")))
    audit(dict(event="cc_port", user=_user(request), guest=entry["guest"], vmid=entry["vmid"], key=entry["key"],
               action=entry["action"], command=entry["command"]))
    entry["before_link"] = pv["before_link"]
    entry["after_link"] = pv["after_link"]
    entry["api"] = pv["api"]
    return entry


@app.post("/api/cc/run")
async def api_cc_run(request: Request):
    if not TERMINAL:
        raise QU.QuickError(403, "Device commands are off because the terminal is off (NB_TERMINAL=0).")
    req = await request.json()
    try:
        targets = QU.resolve_targets(req.get("targets"), _choices())
        timeout = QU.clamp_timeout(req.get("timeout"))
        runner = QU.make_runner(A.mode == "mock", SSH_KEY, BROKER.known, timeout)
        command, timeout, results = await QU.run_targets(targets, req.get("command"), timeout, runner)
    except QU.QuickError as e:
        if e.status == 403 and "secret" in e.detail:
            audit(dict(event="cc_refuse", user=_user(request), reason="refused a command that would read lab secrets"))
        raise
    audit(dict(event="cc_run", user=_user(request), targets=[t["id"] for t in targets], command=command, mock=A.mode == "mock",
               results=[dict(id=r["id"], rc=r["rc"], seconds=r["seconds"]) for r in results]))
    return dict(command=command, timeout=timeout, mock=A.mode == "mock", results=results)


@app.get("/api/cc/config/presets")
def api_cc_presets(target: str):
    t = _one_target(target)
    return [dict(id=p["id"], title=p["title"], origin=p["origin"]) for p in QU.presets_for(t, _scenarios())]


@app.get("/api/cc/config/preset")
def api_cc_preset(target: str, id: str):
    t = _one_target(target)
    p = QU.preset_by_id(t, _scenarios(), id)
    return dict(id=p["id"], title=p["title"], origin=p["origin"], text=p["text"])


@app.get("/api/cc/config/backups")
def api_cc_backups(target: str):
    t = _one_target(target)
    return CFG.backups(t["id"])


@app.post("/api/cc/config/preview")
async def api_cc_config_preview(request: Request):
    req = await request.json()
    t = _one_target(req.get("target"))
    text = _config_text(t, req)
    pv = CFG.preview(t["id"], text)
    pv["guest"] = t["guest"]
    pv["os"] = t["os"]
    pv["kind"] = QU.push_kind(t["os"], text)
    return pv


@app.post("/api/cc/config/apply")
async def api_cc_config_apply(request: Request):
    req = await request.json()
    t = _one_target(req.get("target"))
    allow_empty = bool(req.get("allow_empty"))
    text = _config_text(t, req, allow_empty=allow_empty)
    pv = CFG.apply(t["id"], text, req.get("token"), _user(request), allow_empty=allow_empty)
    remote = await _push_config(t, pv["after"])
    pv["remote"] = remote
    pv["guest"] = t["guest"]
    audit(dict(event="cc_config", user=_user(request), target=t["id"], guest=t["guest"], backup=pv["backup"],
               bytes=pv["bytes"], rollback=False, remote=remote.get("mode"), remote_ok=bool(remote.get("ok")), kind=remote.get("kind")))
    return pv


@app.post("/api/cc/config/rollback/preview")
async def api_cc_rollback_preview(request: Request):
    req = await request.json()
    t = _one_target(req.get("target"))
    text = CFG.read_backup(t["id"], req.get("backup"))
    pv = CFG.preview(t["id"], text, allow_empty=True)
    pv["guest"] = t["guest"]
    pv["rollback_of"] = req.get("backup")
    pv["kind"] = QU.push_kind(t["os"], text)
    return pv


@app.post("/api/cc/config/rollback")
async def api_cc_rollback(request: Request):
    req = await request.json()
    t = _one_target(req.get("target"))
    text = CFG.read_backup(t["id"], req.get("backup"))
    pv = CFG.apply(t["id"], text, req.get("token"), _user(request), allow_empty=True)
    remote = await _push_config(t, pv["after"])
    pv["remote"] = remote
    pv["guest"] = t["guest"]
    pv["rollback_of"] = req.get("backup")
    audit(dict(event="cc_config", user=_user(request), target=t["id"], guest=t["guest"], backup=pv["backup"],
               bytes=pv["bytes"], rollback=True, of=req.get("backup"), remote=remote.get("mode"),
               remote_ok=bool(remote.get("ok")), kind=remote.get("kind")))
    return pv


# ----------------------------------------------------------------------------- static frontend
WEB = os.path.join(NB_DIR, "web-static")


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"), headers={"Cache-Control": "no-store"})


@app.get("/login")
def login_page():
    return FileResponse(os.path.join(WEB, "login.html"), headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=WEB), name="static")
