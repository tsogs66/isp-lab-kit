#!/usr/bin/env python3
"""ISP panel PLACEHOLDER for the lab (10.60.0.40). It is NOT your real panel.
It only opens the same ports so firewall paths can be tested:
  :80   admin UI stand-in + POST /webhook/paymongo (logs the request, like a webhook receiver)
  :9080 captive helper stand-in (what locked subscribers may reach)
Replace it with your real panel (same IP) once the lab works."""
import http.server, json, sys, threading, time, os

LOG = "/var/log/panel-stub.log"

def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")

class Admin(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<h1>ISP panel placeholder (LAB)</h1><p>10.60.0.40 port 80</p>"
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        data = self.rfile.read(n)[:4096]
        if self.path.startswith("/webhook/"):
            log("WEBHOOK %s from %s sig=%s body=%r" % (self.path, self.client_address[0],
                self.headers.get("Paymongo-Signature", "-"), data[:200]))
            self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok":true}')
        else:
            self.send_response(404); self.end_headers()
    def log_message(self, *a): log("ADMIN " + (a[0] % a[1:]))

class Captive(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<h1>Account locked (LAB captive helper)</h1><p>Please pay to restore service.</p>"
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): log("CAPTIVE %s " % self.client_address[0] + (a[0] % a[1:]))

def serve(port, h):
    http.server.ThreadingHTTPServer(("0.0.0.0", port), h).serve_forever()

if __name__ == "__main__":
    threading.Thread(target=serve, args=(9080, Captive), daemon=True).start()
    serve(80, Admin)
