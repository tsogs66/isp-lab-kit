"""On-page terminal (phase 1): SSH to lab devices (asyncssh) and root consoles (qm terminal serial0 / pct enter).

Security model
- Only targets from the lab inventory: SSH targets are the kit's setup addresses (172.31.254.0/24 labjump) of lab
  guests; consoles are lab guests (VMID 9000-9799, name lab-*). The browser sends a target id, never a host or a command.
- Credentials stay in this process: the lab SSH key comes from systemd LoadCredential (lab-ssh-key). When a device
  refuses the key, the terminal asks for the password inside the terminal, uses it for that one connection, and
  never echoes, records, logs or stores it.
- Consoles run 'sudo -n /usr/local/sbin/netbuilder-console qm|pct <vmid>': a fixed-verb root wrapper that re-checks
  the VMID range and the lab- name. sudoers allows only that wrapper.
- Audit: every session start/end (user, target, mode, bytes, seconds) goes to the audit log. The terminal OUTPUT is
  recorded as an asciicast file in $NB_STATE_DIR/sessions (0600); keystrokes are not recorded.
"""
import asyncio
import codecs
import fcntl
import ipaddress
import json
import os
import pty
import re
import secrets
import shlex
import signal
import struct
import sys
import termios
import time

VMID_MIN, VMID_MAX = 9000, 9799
ID_RE = re.compile(r"^(ssh|serial|ct):([a-z0-9-]{1,24})$")


def validate_console_args(kind, vmid):
    """Mirror of sbin/netbuilder-console's checks (the wrapper checks again as root)."""
    if kind not in ("qm", "pct"):
        raise ValueError("kind must be qm or pct")
    s = str(vmid)
    if not re.fullmatch(r"9[0-7][0-9]{2}", s):
        raise ValueError("VMID must be 9000-9799")
    v = int(s)
    if not VMID_MIN <= v <= VMID_MAX:
        raise ValueError("VMID must be 9000-9799")
    return kind, v


def ssh_target_table(c):
    """(id, vmid, user, ip, label, os) from lab.conf. Only setup-net (labjump) addresses."""
    g = lambda k, d: c.get(k, d)
    return [("pf-main", 9021, "root", g("PF_MAIN_SETUP_IP", "172.31.254.2"), "pfSense MAIN", "pfsense"),
            ("pf-backup", 9022, "root", g("PF_BKP_SETUP_IP", "172.31.254.3"), "pfSense BACKUP", "pfsense"),
            ("pf-home", 9041, "root", g("PF_HOME_SETUP_IP", "172.31.254.41"), "pfSense HOME", "pfsense"),
            ("mt-bng", 9031, "admin", g("MT_SETUP_IP", "172.31.254.4"), "MikroTik BNG (RouterOS)", "routeros"),
            ("vyos", 9051, "vyos", g("VYOS_SETUP_IP", "172.31.254.51"), "VyOS router", "vyos"),
            ("subsim", 9033, g("SUBSIM_USER", "lab"), g("SUBSIM_SETUP_IP", "172.31.254.33"), "Subscriber simulator", "debian"),
            ("admin", 9799, "root", g("ADMIN_SETUP_IP", "172.31.254.100"), "Admin CT", "debian")]


def build_targets(conf, guests, serial_ok, allow_root):
    """guests = [{vmid, name, kind, status}] (lab only). serial_ok = set of VMIDs whose config has serial0: socket."""
    jump = ipaddress.ip_network(conf.get("JUMP_CIDR", "172.31.254.1/24"), strict=False)
    by = {g["vmid"]: g for g in guests}
    out = []
    for tid, vmid, user, ip, label, osname in ssh_target_table(conf):
        g = by.get(vmid)
        if not g:
            continue
        try:
            if ipaddress.ip_address(ip) not in jump:
                continue
        except ValueError:
            continue
        out.append(dict(id="ssh:" + tid, mode="ssh", vmid=vmid, guest=g["name"], label="%s · ssh %s@%s" % (label, user, ip),
                        user=user, host=ip, os=osname, status=g["status"]))
    if allow_root:
        for g in sorted(guests, key=lambda x: x["vmid"]):
            if g["kind"] == "vm" and g["vmid"] in serial_ok:
                out.append(dict(id="serial:%d" % g["vmid"], mode="serial", vmid=g["vmid"], guest=g["name"],
                                label="%s · serial console (qm terminal, Ctrl+O to leave)" % g["name"], status=g["status"]))
            elif g["kind"] == "ct":
                out.append(dict(id="ct:%d" % g["vmid"], mode="ct", vmid=g["vmid"], guest=g["name"],
                                label="%s · root shell (pct enter)" % g["name"], status=g["status"]))
    return out


def find_target(tid, targets):
    if not isinstance(tid, str) or not ID_RE.match(tid):
        raise ValueError("bad target id")
    t = next((x for x in targets if x["id"] == tid), None)
    if not t:
        raise ValueError("target is not in the lab allowlist")
    if t["mode"] in ("serial", "ct"):
        validate_console_args("qm" if t["mode"] == "serial" else "pct", t["vmid"])
    return t


class Recorder:
    def __init__(self, path, cols, rows, title):
        self.t0 = time.time()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        self.f = os.fdopen(fd, "w", encoding="utf-8", buffering=1)   # line-buffered: readable while the session is open
        self.f.write(json.dumps(dict(version=2, width=cols, height=rows, timestamp=int(self.t0), title=title)) + "\n")

    def out(self, text):
        self.f.write(json.dumps([round(time.time() - self.t0, 3), "o", text]) + "\n")

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass


class Broker:
    def __init__(self, state_dir, audit, mode, nb_dir, key_file=None, console_cmd=None, max_sessions=8):
        self.dir = os.path.join(state_dir, "sessions")
        os.makedirs(self.dir, exist_ok=True)
        self.audit = audit
        self.mode = mode
        self.nb_dir = nb_dir
        self.key_file = key_file
        self.known = os.path.join(state_dir, "ssh-known-hosts.json")
        self.console_cmd = console_cmd or ["sudo", "-n", "/usr/local/sbin/netbuilder-console"]
        self.max = max_sessions
        self.active = {}

    def recordings(self, limit=50):
        out = []
        for fn in sorted(os.listdir(self.dir), reverse=True):
            if fn.endswith(".cast"):
                p = os.path.join(self.dir, fn)
                try:
                    hdr = json.loads(open(p, encoding="utf-8").readline())
                except Exception:
                    hdr = {}
                ts = hdr.get("timestamp") or int(os.path.getmtime(p))
                out.append(dict(id=fn[:-5], title=hdr.get("title", ""), ts=ts, time=time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)), bytes=os.path.getsize(p)))
            if len(out) >= limit:
                break
        return out

    def recording(self, rid):
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-z0-9]{6}", rid or ""):
            raise ValueError("bad recording id")
        p = os.path.join(self.dir, rid + ".cast")
        lines = open(p, encoding="utf-8").read().splitlines()
        hdr = json.loads(lines[0])
        text = "".join(json.loads(x)[2] for x in lines[1:] if x)
        return dict(header=hdr, text=text[-400000:])

    # ------------------------------------------------------------------ session
    async def run(self, ws, user, target, cols, rows):
        if len(self.active) >= self.max:
            await ws.send_text(json.dumps(dict(t="err", d="too many terminal sessions open (max %d)" % self.max)))
            return
        sid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        title = "%s %s" % (target["id"], target["guest"])
        rec = Recorder(os.path.join(self.dir, sid + ".cast"), cols, rows, title)
        st = dict(id=sid, user=user, target=target["id"], guest=target["guest"], mode=target["mode"], start=time.time(), bytes_in=0, bytes_out=0)
        self.active[sid] = st
        self.audit(dict(event="term_open", session=sid, user=user, target=target["id"], guest=target["guest"], mode=target["mode"]))
        dec = codecs.getincrementaldecoder("utf-8")("replace")

        async def send_out(b):
            st["bytes_out"] += len(b)
            txt = dec.decode(b)
            if txt:
                rec.out(txt)
                await ws.send_text(json.dumps(dict(t="out", d=txt)))
        reason = "closed"
        try:
            await ws.send_text(json.dumps(dict(t="status", d="connecting", session=sid, target=target["id"], mode=target["mode"])))
            if target["mode"] == "ssh" and self.mode != "mock":
                reason = await self._ssh(ws, target, cols, rows, send_out, st)
            else:
                reason = await self._pty(ws, target, cols, rows, send_out, st)
        except Exception as e:  # noqa
            reason = "error: %s" % type(e).__name__
            try:
                await ws.send_text(json.dumps(dict(t="err", d=str(e)[:300])))
            except Exception:
                pass
        finally:
            rec.close()
            self.active.pop(sid, None)
            self.audit(dict(event="term_close", session=sid, user=user, target=target["id"], mode=target["mode"], reason=reason,
                            seconds=round(time.time() - st["start"], 1), bytes_in=st["bytes_in"], bytes_out=st["bytes_out"]))
            try:
                await ws.send_text(json.dumps(dict(t="exit", d=reason)))
            except Exception:
                pass

    async def _inputs(self, ws):
        """Yield ('in', bytes) / ('resize', (cols, rows)) / ('close', None) from the browser."""
        from starlette.websockets import WebSocketDisconnect
        while True:
            try:
                msg = await ws.receive_text()
            except WebSocketDisconnect:
                yield "close", None
                return
            try:
                m = json.loads(msg)
            except Exception:
                continue
            if m.get("t") == "in" and isinstance(m.get("d"), str):
                yield "in", m["d"].encode("utf-8")[:65536]
            elif m.get("t") == "resize":
                try:
                    yield "resize", (max(10, min(500, int(m["cols"]))), max(3, min(200, int(m["rows"]))))
                except Exception:
                    pass
            elif m.get("t") == "close":
                yield "close", None
                return

    # ---- console via the root wrapper (and the mock console), in a pseudo terminal
    async def _pty(self, ws, target, cols, rows, send_out, st):
        if self.mode == "mock":
            argv = [sys.executable, os.path.join(self.nb_dir, "tools", "mock-console.py"), target["mode"], str(target["vmid"]), target["guest"]]
        else:
            kind, vmid = validate_console_args("qm" if target["mode"] == "serial" else "pct", target["vmid"])
            argv = list(self.console_cmd) + [kind, str(vmid)]
        master, slave = pty.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

        def _ctty():
            try:
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            except Exception:
                pass
        env = {"TERM": "xterm-256color", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
        proc = await asyncio.create_subprocess_exec(*argv, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                                    preexec_fn=_ctty, env=env, close_fds=True)
        os.close(slave)
        loop = asyncio.get_running_loop()
        q = asyncio.Queue()

        def readable():
            try:
                data = os.read(master, 65536)
            except OSError:
                data = b""
            q.put_nowait(data)
            if not data:
                loop.remove_reader(master)
        loop.add_reader(master, readable)
        await ws.send_text(json.dumps(dict(t="status", d="connected")))

        async def pump_out():
            while True:
                data = await q.get()
                if not data:
                    return
                await send_out(data)

        async def pump_in():
            async for kind, v in self._inputs(ws):
                if kind == "in":
                    st["bytes_in"] += len(v)
                    os.write(master, v)
                elif kind == "resize":
                    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", v[1], v[0], 0, 0))
                    try:
                        os.killpg(proc.pid, signal.SIGWINCH)
                    except Exception:
                        pass
                else:
                    return
        t_out = asyncio.ensure_future(pump_out())
        t_in = asyncio.ensure_future(pump_in())
        t_proc = asyncio.ensure_future(proc.wait())
        done, _ = await asyncio.wait([t_out, t_in, t_proc], return_when=asyncio.FIRST_COMPLETED)
        reason = "process ended (%s)" % proc.returncode if t_proc in done or t_out in done else "browser closed"
        await asyncio.sleep(0.2)
        while not q.empty():
            d = q.get_nowait()
            if d:
                await send_out(d)
        for t in (t_out, t_in):
            t.cancel()
        try:
            loop.remove_reader(master)
        except Exception:
            pass
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGHUP)
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except asyncio.TimeoutError:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    pass
        os.close(master)
        return reason

    # ---- SSH with asyncssh
    def _known(self):
        try:
            return json.load(open(self.known))
        except Exception:
            return {}

    async def _ask_password(self, ws, prompt):
        await ws.send_text(json.dumps(dict(t="out", d=prompt)))
        buf = []
        async for kind, v in self._inputs(ws):
            if kind != "in":
                if kind == "close":
                    return None
                continue
            for ch in v.decode("utf-8", "ignore"):
                if ch in "\r\n":
                    await ws.send_text(json.dumps(dict(t="out", d="\r\n")))
                    return "".join(buf)
                if ch == "\x03":
                    await ws.send_text(json.dumps(dict(t="out", d="^C\r\n")))
                    return None
                if ch in "\x7f\b":
                    if buf:
                        buf.pop()
                elif ch >= " ":
                    buf.append(ch)
        return None

    async def _ssh(self, ws, target, cols, rows, send_out, st, port=22):
        import asyncssh
        host, user = target["host"], target["user"]
        keys = [self.key_file] if self.key_file and os.path.exists(self.key_file) else []
        base = dict(username=user, known_hosts=None, connect_timeout=8, port=target.get("port", port))
        conn, pw = None, None
        try:
            try:
                if not keys:
                    raise asyncssh.PermissionDenied("no lab key")
                conn = await asyncssh.connect(host, client_keys=keys, password=None, kbdint_auth=False, **base)
            except asyncssh.PermissionDenied:
                pw = await self._ask_password(ws, "\r\nThe lab key was not accepted. Password for %s@%s (not shown, not stored): " % (user, host))
                if pw is None:
                    return "cancelled"
                conn = await asyncssh.connect(host, client_keys=None, password=pw, **base)
            finally:
                pw = None
            key = conn.get_server_host_key()
            fp = key.get_fingerprint("sha256") if key else ""
            kn = self._known()
            hk = "%s:%s" % (host, base["port"])
            if kn.get(hk) and kn[hk] != fp:
                await ws.send_text(json.dumps(dict(t="err", d="HOST KEY CHANGED for %s (stored %s, now %s). Refusing. If the guest was rebuilt, delete it under Terminal > Known hosts." % (hk, kn[hk], fp))))
                return "host key mismatch"
            if not kn.get(hk):
                kn[hk] = fp
                tmp = self.known + ".tmp"
                json.dump(kn, open(tmp, "w"), indent=1)
                os.replace(tmp, self.known)
                await send_out(("\r\n[netbuilder] new host key for %s stored: %s\r\n" % (hk, fp)).encode())
            proc = await conn.create_process(term_type="xterm-256color", term_size=(cols, rows), encoding=None, stderr=asyncssh.STDOUT)
            await ws.send_text(json.dumps(dict(t="status", d="connected")))

            async def pump_out():
                while True:
                    data = await proc.stdout.read(65536)
                    if not data:
                        return
                    await send_out(data)

            async def pump_in():
                async for kind, v in self._inputs(ws):
                    if kind == "in":
                        st["bytes_in"] += len(v)
                        proc.stdin.write(v)
                    elif kind == "resize":
                        proc.change_terminal_size(v[0], v[1])
                    else:
                        return
            t_out, t_in = asyncio.ensure_future(pump_out()), asyncio.ensure_future(pump_in())
            done, _ = await asyncio.wait([t_out, t_in], return_when=asyncio.FIRST_COMPLETED)
            for t in (t_out, t_in):
                t.cancel()
            return "remote closed" if t_out in done else "browser closed"
        except (OSError, asyncio.TimeoutError) as e:
            await ws.send_text(json.dumps(dict(t="err", d="cannot reach %s: %s" % (host, type(e).__name__))))
            return "unreachable"
        except asyncssh.Error as e:
            await ws.send_text(json.dumps(dict(t="err", d="ssh: %s" % getattr(e, "reason", type(e).__name__))))
            return "ssh error"
        finally:
            if conn:
                conn.close()

    def forget_host(self, hk):
        kn = self._known()
        if hk in kn:
            kn.pop(hk)
            json.dump(kn, open(self.known, "w"), indent=1)
            return True
        return False
