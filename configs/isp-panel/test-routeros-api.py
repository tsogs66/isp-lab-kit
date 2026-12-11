#!/opt/panel/venv/bin/python
"""Checks the panel -> MikroTik path the real panel uses (design flow 1, pfSense rule S1).
Usage: test-routeros-api.py [8728|8729]"""
import ssl, sys
from librouteros import connect
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8728
pw = open("/opt/panel/api.pass").read().strip()
kw = dict(host="10.21.0.4", username="ispanel", password=pw, port=port, timeout=5)
if port == 8729:
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE  # lab: self-signed
    kw["ssl_wrapper"] = ctx.wrap_socket
api = connect(**kw)
active = list(api.path("ppp", "active"))
leases = list(api.path("ip", "dhcp-server", "lease"))
print("RouterOS API on %d OK: %d PPPoE sessions, %d DHCP leases" % (port, len(active), len(leases)))
