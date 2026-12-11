"""Login for Network Builder (phase 1).

- One local account. The password hash (scrypt, stdlib hashlib) is in NB_AUTH_FILE (default /etc/netbuilder/auth.json,
  root:netbuilder 0640), written by 'bash ./scripts/20-netbuilder.sh passwd' (tools/nb-passwd.py). No plain password is ever stored.
- Sessions: random 256-bit token in an HttpOnly, SameSite=Strict cookie, kept in memory (a restart logs everyone out).
  12 h maximum, 2 h idle. Every POST also needs the X-NB-CSRF header that /api/session returns.
- Failed logins: after 5 within 60 s, logins are refused for 60 s. Every login, logout and failure goes to the audit log.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

COOKIE = "nb_session"
MAX_AGE = 12 * 3600
IDLE = 2 * 3600
N, R, P = 2 ** 14, 8, 1
MIN_LEN = 10


def hash_password(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=N, r=R, p=P, dklen=32, maxmem=64 * 1024 * 1024)
    return "scrypt$%d$%d$%d$%s$%s" % (N, R, P, base64.b64encode(salt).decode(), base64.b64encode(h).decode())


def verify_password(pw, stored):
    try:
        alg, n, r, p, salt, h = stored.split("$")
        if alg != "scrypt":
            return False
        got = hashlib.scrypt(pw.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32,
                             maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(got, base64.b64decode(h))
    except Exception:
        return False


def write_auth_file(path, user, pw):
    if len(pw) < MIN_LEN:
        raise ValueError("password must be at least %d characters" % MIN_LEN)
    d = dict(user=user, hash=hash_password(pw), set=time.strftime("%Y-%m-%d %H:%M:%S %z"))
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)
    os.replace(tmp, path)


class Auth:
    def __init__(self, auth_file, audit):
        self.file = auth_file
        self.audit = audit
        self.sessions = {}
        self.fails = []
        self.locked_until = 0
        self.lock = threading.Lock()

    def account(self):
        try:
            d = json.load(open(self.file))
            if d.get("user") and d.get("hash"):
                return d
        except Exception:
            pass
        return None

    def configured(self):
        return self.account() is not None

    def login(self, user, pw, client=""):
        now = time.time()
        with self.lock:
            if now < self.locked_until:
                return None, "too many failed logins; wait %d s" % int(self.locked_until - now + 1)
            acc = self.account()
            if not acc:
                return None, "no login password is set yet: on the Proxmox host run  bash ./scripts/20-netbuilder.sh passwd"
            ok = hmac.compare_digest((user or "").encode(), acc["user"].encode()) & verify_password(pw or "", acc["hash"])
            if not ok:
                self.fails = [t for t in self.fails if now - t < 60] + [now]
                self.audit(dict(event="login_fail", user=(user or "")[:40], client=client))
                if len(self.fails) >= 5:
                    self.locked_until = now + 60
                    self.fails = []
                    self.audit(dict(event="login_locked", seconds=60, client=client))
                return None, "wrong user or password"
            tok = secrets.token_urlsafe(32)
            self.sessions[tok] = dict(user=acc["user"], csrf=secrets.token_urlsafe(24), created=now, last=now, client=client)
            self.audit(dict(event="login_ok", user=acc["user"], client=client))
            return tok, None

    def session(self, tok):
        if not tok:
            return None
        with self.lock:
            s = self.sessions.get(tok)
            now = time.time()
            if not s:
                return None
            if now - s["created"] > MAX_AGE or now - s["last"] > IDLE:
                self.sessions.pop(tok, None)
                self.audit(dict(event="session_expired", user=s["user"]))
                return None
            s["last"] = now
            return s

    def logout(self, tok):
        with self.lock:
            s = self.sessions.pop(tok, None)
        if s:
            self.audit(dict(event="logout", user=s["user"]))

    def logout_all(self):
        with self.lock:
            self.sessions.clear()
