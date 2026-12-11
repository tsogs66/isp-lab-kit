"""Command center: live status of every lab guest, NIC link and cable counters, reachability,
host capacity and an event feed. Phase 4 turns on the four quick actions (power, link_down, multi-command, config push).

Sources (no new Proxmox rights needed):
- Proxmox guest list (VM.Audit): status, CPU, RAM, uptime                       every 5 s
- guest configs (VM.Audit): link_down per NIC                                     every 15 s
- host counters /sys/class/net/tap<vmid>i<n> (VMs), veth<vmid>i<n> (CTs)         every 5 s (world-readable, no root)
- ping to each device's setup address (labjump 172.31.254.0/24)                  every 10 s
- host /proc/meminfo, /proc/loadavg, /proc/cpuinfo                                every 5 s
In NB_MODE=mock all of these are simulated so the page can be developed without Proxmox.
"""
import asyncio
import math
import os
import re
import time

# Host defaults: the user's Proxmox host (Dec 2026). The real values are read from /proc on the host.
HOST_DEFAULT = dict(cpu="AMD Ryzen 7 H255 (8 cores / 16 threads)", cores=8, threads=16, ram_gb=64)
# Capacity rules (shown on the Host tile now; phase 3 provisioning will enforce them before any create/clone).
CAPACITY = dict(ram_warn_pct=80, ram_block_free_gb=4, vcpu_warn_ratio=3, disk_warn_pct=85,
                note="64 GB host: keep at least 4 GB free after a change; warn at 80% of RAM committed or more than 3 vCPUs per thread (48 on 16 threads).")
QUICK_ACTIONS = [dict(id="reboot", label="Reboot guest", needs="VM.PowerMgmt (NB_POWER=1) or NB_MODE=mock"),
                 dict(id="shut_port", label="Shut / no-shut a port (link_down)", needs="VM.Config.Network (NB_ALLOW_EDIT=1)"),
                 dict(id="run_cmd", label="Run a command on many devices", needs="lab SSH allowlist + confirm"),
                 dict(id="push_config", label="Push config with diff and rollback", needs="staged snapshot + confirm")]


def quick_action_view(mock, power, allow_edit, terminal=True):
    """Button state for the Command Center. Mock mode can reboot guests without VM.PowerMgmt."""
    power_ok = bool(mock or power)
    specs = {
        "reboot": (power_ok,
                   "Start, stop, reboot or shutdown one lab guest. Confirm shows the guest, the qm/pct command and the Proxmox API call."
                   if power_ok else
                   "Power actions are off in live mode (the token has no VM.PowerMgmt). Enable them with: NB_POWER=1 bash ./scripts/20-netbuilder.sh"),
        "shut_port": (bool(allow_edit),
                      "Shut or no-shut one lab-bridge NIC (link_down). vmbr* and other non-lab bridges are refused."
                      if allow_edit else
                      "Port changes are off (NB_ALLOW_EDIT=0). The token has no VM.Config.Network."),
        "run_cmd": (bool(terminal),
                    "Run one command on the lab SSH allowlist, concurrently, with a per-device timeout."
                    if terminal else
                    "Device commands are off because the terminal is off (NB_TERMINAL=0)."),
        "push_config": (True,
                        "Preview a unified diff, then apply. A timestamped backup under the state dir can be rolled back."),
    }
    out = []
    for a in QUICK_ACTIONS:
        enabled, why = specs[a["id"]]
        out.append(dict(a, enabled=bool(enabled), why=why))
    return out


def host_info(mock=False):
    if mock:
        return dict(cpu=HOST_DEFAULT["cpu"], threads=HOST_DEFAULT["threads"], mem_total=HOST_DEFAULT["ram_gb"] * 1073741824,
                    mem_avail=int(HOST_DEFAULT["ram_gb"] * 1073741824 * 0.58), load=[1.21, 1.05, 0.98], mock=True)
    cpu, threads = HOST_DEFAULT["cpu"], os.cpu_count() or HOST_DEFAULT["threads"]
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except Exception:
        pass
    mem = {}
    try:
        for line in open("/proc/meminfo"):
            k, v = line.split(":", 1)
            mem[k] = int(v.split()[0]) * 1024
    except Exception:
        pass
    try:
        load = [float(x) for x in open("/proc/loadavg").read().split()[:3]]
    except Exception:
        load = []
    return dict(cpu=cpu, threads=threads, mem_total=mem.get("MemTotal", 0), mem_avail=mem.get("MemAvailable", 0), load=load, mock=False)


def capacity(host, guests):
    total = host.get("mem_total") or HOST_DEFAULT["ram_gb"] * 1073741824
    running = [g for g in guests if g["status"] == "running"]
    committed_run = sum(g.get("maxmem", 0) for g in running)
    committed_all = sum(g.get("maxmem", 0) for g in guests)
    vcpus = sum(g.get("cpus", 0) for g in running)
    pct = round(100.0 * committed_run / total, 1) if total else 0
    free_gb = round((host.get("mem_avail") or 0) / 1073741824, 1)
    st = "ok"
    msgs = []
    if pct >= CAPACITY["ram_warn_pct"]:
        st = "warn"
        msgs.append("running guests commit %s%% of RAM (warn at %d%%)" % (pct, CAPACITY["ram_warn_pct"]))
    if host.get("mem_avail") and free_gb < CAPACITY["ram_block_free_gb"]:
        st = "bad"
        msgs.append("only %s GB RAM available (keep %d GB free)" % (free_gb, CAPACITY["ram_block_free_gb"]))
    thr = host.get("threads") or HOST_DEFAULT["threads"]
    if vcpus > thr * CAPACITY["vcpu_warn_ratio"]:
        st = "warn" if st == "ok" else st
        msgs.append("%d vCPUs on %d threads" % (vcpus, thr))
    return dict(state=st, committed_running_gb=round(committed_run / 1073741824, 1), committed_all_gb=round(committed_all / 1073741824, 1),
                total_gb=round(total / 1073741824, 1), committed_pct=pct, free_gb=free_gb, vcpus_running=vcpus, threads=thr,
                rules=CAPACITY, messages=msgs)


def read_counters(dev):
    base = "/sys/class/net/%s" % dev
    try:
        rx = int(open(base + "/statistics/rx_bytes").read())
        tx = int(open(base + "/statistics/tx_bytes").read())
        op = open(base + "/operstate").read().strip()
        return rx, tx, op
    except Exception:
        return None


def nic_dev(kind, vmid, idx):
    return ("tap%di%d" if kind == "vm" else "veth%di%d") % (vmid, idx)


async def ping(ip, timeout=1):
    try:
        p = await asyncio.create_subprocess_exec("ping", "-n", "-c", "1", "-W", str(timeout), ip,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout + 2)
        m = re.search(rb"time[=<]([\d.]+)", out or b"")
        return float(m.group(1)) if (p.returncode == 0 and m) else None
    except Exception:
        return None


class CommandCenter:
    def __init__(self, adapter, model, inventory_fn, ping_targets, mock, flags_fn=None):
        self.A, self.M, self.inventory_fn = adapter, model, inventory_fn
        self.ping_targets = ping_targets   # [(name, vmid, ip)]
        self.mock = mock
        self.flags_fn = flags_fn or (lambda: dict(power=False, allow_edit=True, terminal=True))
        self.events = []
        self.seq = 0
        self.state = dict(guests={}, nics={}, pings={}, host={}, capacity={}, updated=0, errors=[])
        self.prev_counters = {}
        self.last_inv = 0
        self.last_ping = 0
        self.task = None
        self.t0 = time.time()

    def event(self, level, source, text):
        self.seq += 1
        self.events.append(dict(id=self.seq, time=time.strftime("%H:%M:%S"), ts=time.time(), level=level, source=source, text=text))
        self.events = self.events[-300:]

    def start(self):
        if not self.task:
            self.task = asyncio.ensure_future(self.loop())

    async def loop(self):
        self.event("info", "netbuilder", "command center started%s" % (" (MOCK data)" if self.mock else ""))
        while True:
            try:
                await self.poll()
            except Exception as e:  # noqa
                self.state["errors"] = ["poll failed: %s" % e]
            await asyncio.sleep(5)

    async def poll(self):
        now = time.time()
        loop = asyncio.get_running_loop()
        guests = await loop.run_in_executor(None, self.A.list_guests)
        lab = [g for g in guests if self.M.is_lab_guest(g["vmid"], g["name"])]
        old = self.state["guests"]
        cur = {}
        for g in lab:
            g = dict(g)
            if self.mock and g["status"] == "running":
                g["cpu"] = round(0.02 + 0.05 * (1 + math.sin((now + g["vmid"]) / 17.0)), 3)
                g["mem"] = int(g.get("maxmem", 0) * (0.35 + 0.1 * math.sin((now + g["vmid"]) / 29.0)))
            cur[g["vmid"]] = g
            o = old.get(g["vmid"])
            if o and o["status"] != g["status"]:
                self.event("warn" if g["status"] != "running" else "ok", g["name"], "guest %s -> %s" % (o["status"], g["status"]))
        for v, o in old.items():
            if v not in cur:
                self.event("warn", o["name"], "guest disappeared from Proxmox")
        self.state["guests"] = cur
        if now - self.last_inv > 15 or not self.state["nics"]:
            self.last_inv = now
            inv = await loop.run_in_executor(None, self.inventory_fn)
            nics = {}
            for g in inv["guests"]:
                for n in g["nics"]:
                    key = "%d:%d" % (g["vmid"], n["idx"])
                    pl = n.get("planned") or {}
                    nics[key] = dict(vmid=g["vmid"], guest=g["name"], kind=g["kind"], idx=n["idx"], key=n["key"], bridge=n["live"]["bridge"],
                                     tag=n["live"]["tag"], trunks=n["live"]["trunks"], link_down=n["live"]["link_down"],
                                     cable=pl.get("cable", ""), port=pl.get("port", ""), peer=pl.get("peer", ""))
                    on = self.state["nics"].get(key)
                    if on and on["link_down"] != nics[key]["link_down"]:
                        self.event("warn" if nics[key]["link_down"] else "ok", g["name"], "%s %s (%s)" % (
                            n["key"], "unplugged (link_down=1)" if nics[key]["link_down"] else "plugged in", nics[key]["bridge"]))
                    if on and on["bridge"] != nics[key]["bridge"]:
                        self.event("info", g["name"], "%s moved %s -> %s" % (n["key"], on["bridge"], nics[key]["bridge"]))
            for key, n in nics.items():
                old_rate = self.state["nics"].get(key, {})
                for k in ("rx_bps", "tx_bps", "oper", "counters"):
                    if k in old_rate:
                        n[k] = old_rate[k]
            self.state["nics"] = nics
        dt = None
        for key, n in self.state["nics"].items():
            g = cur.get(n["vmid"])
            up = bool(g and g["status"] == "running" and not n["link_down"])
            if self.mock:
                base = 0 if not up else (2e6 if n["bridge"] in ("labswa", "labswb") else 3e5) * (1.2 + math.sin((now + n["vmid"] * 7 + n["idx"]) / 11.0))
                n["rx_bps"], n["tx_bps"] = int(base * 0.4), int(base)
                n["oper"] = "up" if up else ("down" if g and g["status"] == "running" else "absent")
                n["counters"] = "mock"
                continue
            c = read_counters(nic_dev(n["kind"], n["vmid"], n["idx"]))
            if not c:
                n["oper"], n["rx_bps"], n["tx_bps"], n["counters"] = "absent", None, None, "none"
                continue
            rx, tx, op = c
            p = self.prev_counters.get(key)
            self.prev_counters[key] = (now, rx, tx)
            n["oper"] = op
            n["counters"] = "host"
            if p and now > p[0]:
                dt = now - p[0]
                # tap/veth rx = what the guest SENT; tx = what the guest RECEIVED. Shown from the guest's side.
                n["tx_bps"] = int(max(0, rx - p[1]) * 8 / dt)
                n["rx_bps"] = int(max(0, tx - p[2]) * 8 / dt)
        if now - self.last_ping > 10 or not self.state["pings"]:
            self.last_ping = now
            res = {}
            if self.mock:
                for name, vmid, ip in self.ping_targets:
                    g = cur.get(vmid)
                    res[name] = dict(ip=ip, vmid=vmid, rtt=(round(0.3 + 0.2 * abs(math.sin(now / 7 + vmid)), 2) if g and g["status"] == "running" else None))
            else:
                rtts = await asyncio.gather(*[ping(ip) for _, _, ip in self.ping_targets])
                for (name, vmid, ip), rtt in zip(self.ping_targets, rtts):
                    res[name] = dict(ip=ip, vmid=vmid, rtt=rtt)
            for name, r in res.items():
                o = self.state["pings"].get(name)
                if o and (o["rtt"] is None) != (r["rtt"] is None):
                    self.event("ok" if r["rtt"] is not None else "bad", name, "ping %s %s" % (r["ip"], "answers again" if r["rtt"] is not None else "lost"))
            self.state["pings"] = res
        host = host_info(self.mock)
        cap = capacity(host, list(cur.values()))
        oc = self.state.get("capacity") or {}
        if oc and oc.get("state") != cap["state"]:
            self.event("warn" if cap["state"] != "ok" else "ok", "host", "capacity %s: %s" % (cap["state"], "; ".join(cap["messages"]) or "back to normal"))
        self.state.update(host=host, capacity=cap, updated=now, errors=[])

    def snapshot(self, since=0):
        s = self.state
        g = list(s["guests"].values())
        up = sum(1 for x in g if x["status"] == "running")
        nics = list(s["nics"].values())
        fl = dict(power=False, allow_edit=True, terminal=True)
        fl.update(self.flags_fn() or {})
        return dict(updated=s["updated"], mock=self.mock, errors=s["errors"],
                    summary=dict(guests=len(g), running=up, stopped=len(g) - up, nics=len(nics),
                                 links_down=sum(1 for n in nics if n["link_down"]),
                                 ping_ok=sum(1 for p in s["pings"].values() if p["rtt"] is not None), ping_total=len(s["pings"])),
                    guests=sorted(g, key=lambda x: x["vmid"]), nics=nics, pings=s["pings"], host=s["host"], capacity=s["capacity"],
                    events=[e for e in self.events if e["id"] > since][-100:],
                    quick_actions=quick_action_view(self.mock, fl["power"], fl["allow_edit"], fl.get("terminal", True)),
                    capabilities=dict(power=bool(self.mock or fl["power"]), edit=bool(fl["allow_edit"]),
                                      terminal=bool(fl.get("terminal", True)), mock=self.mock))
