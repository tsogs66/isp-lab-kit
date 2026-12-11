#!/bin/bash
# Run inside lab-isp-panel: tests every path the real panel needs (design 'Required flows').
pass=0; fail=0
t() { if eval "$2" >/dev/null 2>&1; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }
t "1  RouterOS API 8728 -> 10.21.0.4"      "/opt/panel/test-routeros-api.py 8728"
t "1b RouterOS API-SSL 8729 -> 10.21.0.4"  "/opt/panel/test-routeros-api.py 8729"
t "2  SSH 22 -> MikroTik"                   "nc -z -w3 10.21.0.4 22"
t "8  OLT web 80 -> 10.22.0.2"              "curl -fsS -m4 http://10.22.0.2/"
t "8b OLT SNMP 161 -> 10.22.0.2"            "snmpget -v2c -c lab-olt-ro -t2 10.22.0.2 1.3.6.1.2.1.1.5.0"
t "10 GenieACS NBI 7557 -> 10.60.0.41"      "curl -fsS -m4 'http://10.60.0.41:7557/devices/?projection=_id'"
t "17 PayMongo API 443 (internet)"          "curl -sS -m6 -o /dev/null https://api.paymongo.com/"
t "--  must FAIL: Proxmox/MGMT 10.99.0.2:443 (S10 block)" "! nc -z -w3 10.99.0.2 443"
echo "panel paths: $pass passed, $fail failed"
