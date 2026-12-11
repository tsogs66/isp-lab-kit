#!/usr/bin/env python3
"""Mock console for NB_MODE=mock: behaves like a tiny shell on a pseudo terminal, so the Terminal tab can be
developed and tested without Proxmox. Usage: mock-console.py <serial|ct|ssh> <vmid> <name>"""
import sys
import time

mode, vmid, name = (sys.argv[1:4] + ["ct", "0", "lab-guest"])[:3]
os_ = "RouterOS" if "mt-" in name else ("pfSense" if "pf-" in name else ("VyOS" if "vyos" in name else "Debian"))
how = {"serial": "qm terminal %s -iface serial0 (Ctrl+O leaves)" % vmid, "ct": "pct enter %s" % vmid, "ssh": "ssh (asyncssh)"}[mode]
print("[mock] %s  %s  via %s" % (name, os_, how))
print("[mock] this is sample output; nothing runs on a real device\n")
prompt = {"RouterOS": "[admin@%s] > " % name, "pfSense": "[2.7.2-RELEASE][root@%s]/root: " % name,
          "VyOS": "vyos@%s:~$ " % name}.get(os_, "root@%s:~# " % name)
ANS = {"uptime": " 12:00:01 up 3 days,  2:14,  1 user,  load average: 0.08, 0.05, 0.01",
       "hostname": name, "whoami": "root", "/interface print": "Flags: R - RUNNING\n 0  R  ether1   ether  1500\n 1  R  ether2   ether  1500",
       "ip -br a": "lo    UNKNOWN  127.0.0.1/8\neth0  UP       10.60.0.40/24", "show interfaces": "eth0  10.50.0.1/24  u/u\neth1  172.31.254.51/24  u/u"}
while True:
    try:
        line = input(prompt)
    except EOFError:
        break
    c = line.strip()
    if c in ("exit", "logout", "quit", "\x0f"):
        break
    if c == "sleep":
        time.sleep(1)
    print(ANS.get(c, ("%s: command not found (mock)" % c) if c else ""))
print("[mock] session closed")
