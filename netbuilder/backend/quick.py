"""Command Center quick actions (phase 4).

Every action is limited to lab guests (VMID 9000-9799, name lab-*) or the lab SSH allowlist
(pf-main, pf-backup, pf-home, mt-bng, vyos, subsim, admin on labjump). Nothing here reads
/var/lib/isp-lab/secrets.env, the API token, or the lab SSH private key into a response or a log.

Power (start/stop/reboot/shutdown) runs in NB_MODE=mock always. In live mode it needs NB_POWER=1,
which is what grants VM.PowerMgmt on lab guests.

Port shut/no-shut is link_down on a lab bridge only (never vmbr*). Config push stores a snapshot
under $NB_STATE_DIR and keeps a timestamped backup for rollback. Multi-device commands run over
asyncssh with the systemd-loaded lab key, or return simulated output in mock mode.
"""
import asyncio
import difflib
import hashlib
import json
import os
import re
import threading
import time

import terminal as TERM

POWER_ACTIONS = ("start", "stop", "reboot", "shutdown")
POWER_HELP = ("Power actions are off in live mode because the API token has no VM.PowerMgmt. "
              "Enable them with: NB_POWER=1 bash ./scripts/20-netbuilder.sh")
CMD_MAX = 400
CFG_MAX = 65536
TIMEOUT_MAX = 60
# Paths and blobs that must never be read or copied into a response or the audit log.
SECRET_RE = re.compile(
    r"(?i)(/var/lib/isp-lab/secrets\.env|\bsecrets\.env\b|/etc/netbuilder/pve-token|"
    r"/etc/netbuilder/auth\.json|isp-lab_rsa|BEGIN [A-Z0-9 ]*PRIVATE KEY|PVEAPIToken=)")
ASSIGN_RE = re.compile(r"(?i)(secret|password|passwd|token|_PASS)\s*[=:]\s*\S+")
ID_RE = re.compile(r"^[a-z0-9-]{1,24}$")
# CLI lines we are willing to run on the device. Anything else is uploaded as a file only.
VYOS_LINE = re.compile(r"(?:set|delete)(?: +[A-Za-z0-9_.:/=+-]+)+$")
ROS_LINE = re.compile(r"/[A-Za-z0-9]+(?: +[A-Za-z0-9_.:/=+-]+)*$")

BUILTIN_PRESETS = [
    dict(id="note", title="Lab note (comment only)", targets=None,
         text="# netbuilder staged config\n# Command Center snapshot. Rollback restores the previous file.\n"),
    dict(id="vyos-hostname", title="VyOS: set host-name", targets=["vyos"],
         text="set system host-name lab-vyos-er7206\n"),
    dict(id="ros-identity", title="RouterOS: set identity", targets=["mt-bng"],
         text="/system identity set name=lab-mt-bng\n"),
    dict(id="pf-note", title="pfSense: staged banner", targets=["pf-main", "pf-backup", "pf-home"],
         text="# pfSense staged note from Network Builder\n# This file is not loaded into config.xml automatically.\n"),
]


class QuickError(Exception):
    def __init__(self, status, detail):
        self.status = int(status)
        self.detail = detail
        super().__init__(detail)


def _token(*parts):
    raw = "|".join("" if p is None else str(p) for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _sha(text):
    return hashlib.sha256((text or "").encode()).hexdigest()


def scrub(text, limit=8000):
    """Hide secret-looking assignments and the lab secret paths. Used on output and on audit text."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    text = SECRET_RE.sub("<redacted>", text)
    text = ASSIGN_RE.sub(lambda m: m.group(1) + "=<hidden>", text)
    if len(text) > limit:
        text = text[:limit] + "\n…truncated"
    return text


def lab_guest(adapter, model, vmid):
    try:
        vmid = int(vmid)
    except (TypeError, ValueError):
        raise QuickError(400, "vmid must be an integer")
    g = next((x for x in adapter.list_guests() if int(x["vmid"]) == vmid), None)
    if not g or not model.is_lab_guest(vmid, g.get("name")):
        raise QuickError(403, "refused: %s is not a lab-* guest in 9000-9799" % vmid)
    return g


def assert_lab_bridge(model, bridge):
    br = bridge or ""
    if br.startswith("vmbr") or not model.is_lab_bridge(br):
        raise QuickError(403, "refused: %s is not a lab bridge (vmbr* and non-lab bridges are never changed)" % (br or "(none)"))
    return br


# ----------------------------------------------------------------------------- power
def power_preview(guest, action, node, power_on, mock):
    action = str(action or "")
    if action not in POWER_ACTIONS:
        raise QuickError(400, "action must be start, stop, reboot or shutdown")
    if not mock and not power_on:
        raise QuickError(403, POWER_HELP)
    st = guest.get("status") or "unknown"
    if action == "start" and st == "running":
        raise QuickError(400, "%s is already running" % guest["name"])
    if action in ("stop", "shutdown", "reboot") and st != "running":
        raise QuickError(400, "%s is %s; %s needs a running guest" % (guest["name"], st, action))
    kind = guest["kind"]
    tool = "qm" if kind == "vm" else "pct"
    ep = "qemu" if kind == "vm" else "lxc"
    command = "%s %s %d" % (tool, action, int(guest["vmid"]))
    api = "POST /api2/json/nodes/%s/%s/%d/status/%s" % (node, ep, int(guest["vmid"]), action)
    return dict(vmid=int(guest["vmid"]), guest=guest["name"], kind=kind, status=st, action=action,
                command=command, api=api, node=node, mock=bool(mock),
                effect="%s %s (VMID %d, currently %s)." % (action, guest["name"], int(guest["vmid"]), st),
                token=_token("power", guest["vmid"], guest["name"], action, st))


def power_apply(adapter, guest, action, token, node, power_on, mock):
    pv = power_preview(guest, action, node, power_on, mock)
    if token != pv["token"]:
        raise QuickError(409, "the guest changed since the preview; preview again")
    adapter.power(guest["kind"], guest["vmid"], action)
    fresh = next((x for x in adapter.list_guests() if int(x["vmid"]) == int(guest["vmid"])), None)
    pv["result"] = dict(status=(fresh or {}).get("status"), uptime=(fresh or {}).get("uptime"))
    return pv


# ----------------------------------------------------------------------------- multi-device command
def assert_command(command):
    if not isinstance(command, str) or not command.strip():
        raise QuickError(400, "command is empty")
    if "\x00" in command or len(command) > CMD_MAX:
        raise QuickError(400, "command must be at most %d characters and contain no null" % CMD_MAX)
    if SECRET_RE.search(command):
        raise QuickError(403, "refused: that command would read lab secrets (secrets.env, the API token, or a private key)")
    return command.strip()


def clamp_timeout(timeout):
    try:
        timeout = int(timeout if timeout is not None else 15)
    except (TypeError, ValueError):
        raise QuickError(400, "timeout must be a number of seconds")
    if timeout < 1 or timeout > TIMEOUT_MAX:
        raise QuickError(400, "timeout must be 1-%d seconds" % TIMEOUT_MAX)
    return timeout


def ssh_choices(conf, guests, model):
    """Lab SSH allowlist rows whose guest exists and is lab-*."""
    import ipaddress
    jump = ipaddress.ip_network(conf.get("JUMP_CIDR", "172.31.254.1/24"), strict=False)
    by = {int(g["vmid"]): g for g in guests if model.is_lab_guest(g["vmid"], g.get("name"))}
    out = []
    for tid, vmid, user, ip, label, osname in TERM.ssh_target_table(conf):
        g = by.get(int(vmid))
        if not g:
            continue
        try:
            if ipaddress.ip_address(ip) not in jump:
                continue
        except ValueError:
            continue
        out.append(dict(id=tid, vmid=int(vmid), guest=g["name"], user=user, host=ip, os=osname,
                        label=label, status=g.get("status")))
    return out


def resolve_targets(ids, choices):
    if not isinstance(ids, list) or not ids:
        raise QuickError(400, "pick one or more lab SSH targets")
    if len(ids) > 7:
        raise QuickError(400, "too many targets")
    by = {c["id"]: c for c in choices}
    seen, out = [], []
    for i in ids:
        if not isinstance(i, str) or i not in by:
            raise QuickError(403, "refused: %s is not an allowed lab SSH target" % i)
        if i not in seen:
            seen.append(i)
            out.append(by[i])
    return out


def mock_exec(target, command):
    """Simulated device output. Never opens a socket and never reads a secret file."""
    m = re.fullmatch(r"exit\s+(\d{1,3})", command.strip())
    if m:
        return int(m.group(1)) % 256, "", "mock exit %s" % m.group(1)
    banner = {"routeros": "RouterOS", "vyos": "VyOS", "pfsense": "pfSense"}.get(target.get("os"), "Debian")
    stdout = "[mock %s] %s (%s)\n%s\nok\n" % (banner, target.get("guest"), target.get("id"), command)
    return 0, stdout, ""


async def run_targets(targets, command, timeout, runner):
    """Run one command on each target concurrently. runner(target, command) -> (rc, stdout, stderr)."""
    command = assert_command(command)
    timeout = clamp_timeout(timeout)

    async def one(t):
        t0 = time.time()
        try:
            rc, out, err = await asyncio.wait_for(runner(t, command), timeout)
            rc = 1 if rc is None else int(rc)
        except asyncio.TimeoutError:
            rc, out, err = 124, "", "timeout after %ss" % timeout
        except QuickError as e:
            rc, out, err = 1, "", e.detail
        except Exception as e:  # noqa: BLE001 — one device must not fail the others
            rc, out, err = 1, "", type(e).__name__
        return dict(id=t["id"], guest=t["guest"], host=t["host"], os=t.get("os"), rc=rc,
                    stdout=scrub(out), stderr=scrub(err), seconds=round(time.time() - t0, 2))

    results = await asyncio.gather(*[one(t) for t in targets])
    return scrub(command), timeout, list(results)


def load_known(path):
    try:
        return json.load(open(path))
    except Exception:
        return {}


async def connect_lab(target, key_file, known_path):
    """asyncssh to one allowlisted lab device. Host key must already be pinned by the Terminal tab."""
    import asyncssh
    if not key_file or not os.path.isfile(key_file):
        raise QuickError(403, "lab SSH key is not loaded (systemd LoadCredential=lab-ssh-key). The key stays on the server.")
    hk = "%s:22" % target["host"]
    known = load_known(known_path)
    if hk not in known:
        raise QuickError(403, "no stored host key for %s. Open this device once in the Terminal tab so the key is pinned." % target["host"])
    conn = await asyncssh.connect(target["host"], port=22, username=target["user"], client_keys=[key_file],
                                  password=None, kbdint_auth=False, known_hosts=None, connect_timeout=8)
    try:
        key = conn.get_server_host_key()
        fp = key.get_fingerprint("sha256") if key else ""
        if known.get(hk) != fp:
            raise QuickError(403, "HOST KEY CHANGED for %s. Refusing." % target["host"])
        return conn
    except Exception:
        conn.close()
        raise


async def live_exec(target, command, key_file, known_path, timeout):
    conn = await connect_lab(target, key_file, known_path)
    try:
        r = await conn.run(command, check=False, timeout=timeout)
        out = r.stdout if isinstance(r.stdout, str) else (r.stdout or b"").decode("utf-8", "replace")
        err = r.stderr if isinstance(r.stderr, str) else (r.stderr or b"").decode("utf-8", "replace")
        return 1 if r.exit_status is None else int(r.exit_status), out, err
    finally:
        conn.close()


def make_runner(mock, key_file, known_path, timeout):
    async def runner(target, command):
        if mock:
            return mock_exec(target, command)
        return await live_exec(target, command, key_file, known_path, timeout)
    return runner


# ----------------------------------------------------------------------------- config push / rollback
def assert_config(text, allow_empty=False):
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise QuickError(400, "config must be text")
    if "\x00" in text:
        raise QuickError(400, "config contains a null")
    if len(text.encode()) > CFG_MAX:
        raise QuickError(400, "config is larger than 64 KB")
    if SECRET_RE.search(text):
        raise QuickError(403, "refused: config mentions lab secrets (secrets.env, the API token, or a private key)")
    if text.strip() == "":
        if allow_empty:
            return ""
        raise QuickError(400, "config is empty")
    if not text.endswith("\n"):
        text += "\n"
    return text


def cli_lines(text):
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip() and not ln.strip().startswith("#")]


def push_kind(osname, text):
    """How a live push treats this text: native CLI, or a staged file only."""
    lines = cli_lines(text)
    if not lines:
        return "file"
    if osname == "routeros" and all(ROS_LINE.fullmatch(ln) for ln in lines):
        return "routeros"
    if osname == "vyos" and all(VYOS_LINE.fullmatch(ln) for ln in lines):
        return "vyos"
    return "file"


def plan_presets(target, scenarios):
    guest, vmid, tid = target["guest"], str(target["vmid"]), target["id"]
    out = []
    for sc in scenarios or []:
        if not isinstance(sc, dict) or sc.get("error"):
            continue
        for st in sc.get("steps") or []:
            if not isinstance(st, dict):
                continue
            dev = str(st.get("device") or "")
            if guest not in dev and vmid not in dev and tid not in dev:
                continue
            cmds = ((st.get("apply") or {}).get("commands")) or []
            if not cmds:
                continue
            text = "\n".join(str(c) for c in cmds).strip() + "\n"
            if SECRET_RE.search(text):
                continue
            sid = "%s:%s" % (sc.get("id") or sc.get("_file") or "plan", st.get("id") or "step")
            out.append(dict(id="plan:" + sid, title="%s — %s" % (sc.get("title") or sc.get("id"), st.get("title") or st.get("id")),
                            origin=sc.get("_origin") or "plan", text=text))
    return out


def presets_for(target, scenarios):
    tid = target["id"]
    out = []
    for p in BUILTIN_PRESETS:
        if p["targets"] is None or tid in p["targets"]:
            out.append(dict(id=p["id"], title=p["title"], origin="builtin", text=p["text"]))
    out.extend(plan_presets(target, scenarios))
    return out


def preset_by_id(target, scenarios, pid):
    if not isinstance(pid, str) or not pid or len(pid) > 160:
        raise QuickError(400, "bad preset id")
    for p in presets_for(target, scenarios):
        if p["id"] == pid:
            return p
    raise QuickError(404, "no such preset for this device")


def _diff(tid, old, new):
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        fromfile="%s.conf (current)" % tid, tofile="%s.conf (new)" % tid, n=3))


class ConfigStore:
    def __init__(self, state_dir):
        self.cur = os.path.join(state_dir, "device-config")
        self.bak = os.path.join(state_dir, "config-backups")
        os.makedirs(self.cur, exist_ok=True)
        os.makedirs(self.bak, exist_ok=True)
        self.lock = threading.Lock()

    def _check_id(self, tid):
        if not isinstance(tid, str) or not ID_RE.match(tid):
            raise QuickError(400, "bad target")
        return tid

    def _cur_path(self, tid):
        self._check_id(tid)
        path = os.path.realpath(os.path.join(self.cur, tid + ".conf"))
        root = os.path.realpath(self.cur)
        if not path.startswith(root + os.sep):
            raise QuickError(400, "bad target")
        return path

    def current(self, tid):
        path = self._cur_path(tid)
        if not os.path.isfile(path):
            return ""
        return open(path).read()

    def preview(self, tid, new_text, allow_empty=False):
        self._check_id(tid)
        new_text = assert_config(new_text, allow_empty=allow_empty)
        old = self.current(tid)
        if old == new_text:
            raise QuickError(400, "nothing would change")
        diff = _diff(tid, old, new_text)
        return dict(target=tid, before=old, after=new_text, diff=diff,
                    bytes=len(new_text.encode()), before_bytes=len(old.encode()),
                    token=_token("cfg", tid, _sha(old), _sha(new_text)))

    def _write(self, path, text):
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)

    def apply(self, tid, new_text, token, user, allow_empty=False):
        with self.lock:
            pv = self.preview(tid, new_text, allow_empty=allow_empty)
            if token != pv["token"]:
                raise QuickError(409, "the staged config changed since the preview; preview again")
            ts = time.strftime("%Y%m%d-%H%M%S")
            name = "%s-%s.conf" % (tid, ts)
            dest = os.path.join(self.bak, name)
            n = 0
            while os.path.exists(dest):
                n += 1
                name = "%s-%s-%d.conf" % (tid, ts, n)
                dest = os.path.join(self.bak, name)
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
            with os.fdopen(fd, "w") as f:
                f.write(pv["before"])
            meta = dict(id=name, target=tid, time=time.strftime("%Y-%m-%d %H:%M:%S %z"), user=user or "",
                        bytes=len(pv["before"].encode()), sha256=_sha(pv["before"]))
            self._write(dest + ".json", json.dumps(meta) + "\n")
            self._write(self._cur_path(tid), pv["after"])
            pv["backup"] = name
            pv["user"] = user or ""
            return pv

    def backups(self, tid):
        self._check_id(tid)
        out = []
        if not os.path.isdir(self.bak):
            return out
        prefix = tid + "-"
        for fn in sorted(os.listdir(self.bak)):
            if not (fn.startswith(prefix) and fn.endswith(".conf")):
                continue
            meta = {}
            try:
                meta = json.loads(open(os.path.join(self.bak, fn + ".json")).read())
            except Exception:
                pass
            out.append(dict(id=fn, target=tid, time=meta.get("time", ""), user=meta.get("user", ""),
                            bytes=os.path.getsize(os.path.join(self.bak, fn))))
        return list(reversed(out))

    def read_backup(self, tid, bid):
        self._check_id(tid)
        if not isinstance(bid, str) or not re.fullmatch(re.escape(tid) + r"-\d{8}-\d{6}(?:-\d+)?\.conf", bid):
            raise QuickError(400, "bad backup id")
        root = os.path.realpath(self.bak)
        path = os.path.realpath(os.path.join(self.bak, bid))
        if not path.startswith(root + os.sep) or not os.path.isfile(path):
            raise QuickError(404, "no such backup")
        return open(path).read()


async def push_remote(target, text, key_file, known_path, timeout=20):
    """Upload the staged config to the device. Run it only when every line is native CLI for that OS."""
    text = assert_config(text, allow_empty=True)
    kind = push_kind(target.get("os"), text)
    if not key_file or not os.path.isfile(key_file):
        return dict(ok=False, mode="skipped", kind=kind, rc=0,
                    note="No lab SSH key is loaded, so only the local snapshot was saved. The key never leaves the server.")
    conn = await connect_lab(target, key_file, known_path)
    remote = "netbuilder-staged.conf"
    chunks = []
    try:
        async with conn.start_sftp_client() as sftp:
            async with sftp.open(remote, "w") as fh:
                await fh.write(text)
            try:
                await sftp.chmod(remote, 0o600)
            except Exception:
                pass
        chunks.append("uploaded %s (%d bytes)" % (remote, len(text.encode())))
        rc = 0
        if kind == "routeros":
            for ln in cli_lines(text):
                r = await conn.run(ln, check=False, timeout=timeout)
                rc = rc or int(r.exit_status or 0)
                if r.stderr:
                    err = r.stderr if isinstance(r.stderr, str) else r.stderr.decode("utf-8", "replace")
                    chunks.append(err)
            chunks.append("ran %d RouterOS command(s)" % len(cli_lines(text)))
        elif kind == "vyos":
            wrapper = "/opt/vyatta/bin/vyatta-cfg-cmd-wrapper"
            steps = (["begin"],) + tuple(ln.split() for ln in cli_lines(text)) + (["commit"], ["save"], ["end"])
            for step in steps:
                r = await conn.run([wrapper, *step], check=False, timeout=timeout)
                code = int(r.exit_status or 0)
                rc = rc or code
                if r.stderr:
                    err = r.stderr if isinstance(r.stderr, str) else r.stderr.decode("utf-8", "replace")
                    chunks.append(err)
                if code != 0:
                    break
            chunks.append("VyOS configure/commit/save (%d line(s))" % len(cli_lines(text)))
        else:
            chunks.append("staged as a file only (this OS is not auto-committed)")
        note = scrub("\n".join(c for c in chunks if c))
        return dict(ok=rc == 0, mode="live", kind=kind, rc=rc, path=remote, note=note)
    finally:
        conn.close()
