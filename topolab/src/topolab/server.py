"""Local web UI server (stdlib only). Binds to 127.0.0.1 by default; it has no login, so do not expose it.

Safety: request bodies are capped, the Host header must be a local name (blocks DNS-rebinding from a web page),
the API takes the topology text inline and never reads or writes files on the server.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from . import webapi

MAX_BODY = 2 * 1024 * 1024
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


_ACADEMY_JS = {f"/academy-{n}.js" for n in ("viz", "gloss", "lessons", "bank", "bank2", "bank3", "bank4", "bank5", "cases", "checks", "core")}


def _asset(name: str) -> bytes:
    return resources.files("topolab").joinpath(name).read_bytes()


def make_server(host="127.0.0.1", port=8080, preload: str | None = None) -> ThreadingHTTPServer:
    initial = preload if preload is not None else _asset("data/isp-lab.topology.yaml").decode()
    allowed = LOCAL_HOSTS | {host}

    class H(BaseHTTPRequestHandler):
        server_version = "topolab"

        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            h = self.headers.get("Host") or ""
            name = h[:h.index("]") + 1] if h.startswith("[") else h.rsplit(":", 1)[0] if ":" in h else h
            return name in allowed

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, b'{"error":"bad host"}')
            if self.path in ("/", "/index.html"):
                return self._send(200, _asset("web/index.html"), "text/html; charset=utf-8")
            if self.path in ("/academy", "/academy/"):
                return self._send(200, _asset("web/academy.html"), "text/html; charset=utf-8")
            if self.path in ("/labs", "/labs/"):
                return self._send(200, _asset("web/labs.html"), "text/html; charset=utf-8")
            if self.path == "/api/checks":
                from .checkcatalog import catalog as _checks
                return self._send(200, json.dumps({"checks": _checks()}).encode())
            if self.path == "/api/labs/catalog":
                return self._send(200, json.dumps(webapi.labs_catalog()).encode())
            if self.path in _ACADEMY_JS:
                return self._send(200, _asset("web" + self.path), "application/javascript; charset=utf-8")
            if self.path == "/api/initial":
                return self._send(200, json.dumps({"yaml": initial}).encode())
            self._send(404, b'{"error":"not found"}')

        def do_POST(self):
            if not self._host_ok():
                return self._send(403, b'{"error":"bad host"}')
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                self.close_connection = True      # we will not read the body
                return self._send(413, b'{"error":"too large"}')
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._send(415, b'{"error":"json only"}')
            if self.path in ("/api/labs/build", "/api/new"):        # need no topology
                try:
                    req = json.loads(self.rfile.read(n) or b"{}")
                    if not isinstance(req, dict):
                        raise TypeError
                except (ValueError, TypeError):
                    return self._send(400, b'{"error":"body must be a JSON object"}')
                try:
                    res = webapi.labs_build(req) if self.path == "/api/labs/build" else webapi.new_topology(str(req.get("template") or ""), req.get("size"))
                except Exception as e:
                    res = {"ok": False, "error": f"internal error: {type(e).__name__}: {e}"}
                return self._send(200, json.dumps(res).encode())
            try:
                req = json.loads(self.rfile.read(n) or b"{}")
                text = req["yaml"]
                if not isinstance(text, str):
                    raise TypeError
            except (ValueError, KeyError, TypeError):
                return self._send(400, b'{"error":"body must be JSON with a string field yaml"}')
            try:
                if self.path == "/api/analyze":
                    res = webapi.analyze(text, [str(x) for x in req.get("fail", [])])
                elif self.path == "/api/catalog":
                    res = webapi.catalog(text)
                elif self.path == "/api/plan-add":
                    spec = req.get("spec")
                    if not isinstance(spec, dict):
                        return self._send(400, b'{"error":"spec must be an object"}')
                    res = webapi.plan_add(text, spec)
                elif self.path == "/api/fixes":
                    res = webapi.fixes(text)
                elif self.path == "/api/edit":
                    op = req.get("op")
                    if not isinstance(op, dict):
                        return self._send(400, b'{"error":"op must be an object"}')
                    res = webapi.edit(text, op)
                elif self.path == "/api/config":
                    res = webapi.config(text, str(req.get("node", "")), str(req.get("vendor", "")))
                elif self.path == "/api/export":
                    res = webapi.export(text, str(req.get("format", "")))
                else:
                    return self._send(404, b'{"error":"not found"}')
            except Exception as e:      # never leak a traceback to the page
                res = {"ok": False, "error": f"internal error: {type(e).__name__}: {e}"}
            self._send(200, json.dumps(res).encode())

    return ThreadingHTTPServer((host, port), H)


def serve(host="127.0.0.1", port=8080, preload=None):
    srv = make_server(host, port, preload)
    print(f"topolab UI on http://{host}:{srv.server_address[1]}  (Ctrl+C to stop; no login, keep it on localhost)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
