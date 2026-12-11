#!/bin/bash
# Runs INSIDE lab-olt (10.22.0.2/29, gateway 10.22.0.1 = MikroTik ether5).
# A stand-in for the WK-OLT-8PE management port ONLY: answers ping, SSH (22) and a web page (80).
# It does NOT emulate EPON, ONU registration, optics or the vendor CLI/SNMP MIBs.
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends python3 snmpd >/dev/null
mkdir -p /srv/olt
cat > /srv/olt/index.html <<'HTML'
<html><body><h1>WK-OLT-8PE (LAB STUB)</h1><p>Management stub at 10.22.0.2. Real EPON functions are not emulated.</p></body></html>
HTML
cat > /etc/systemd/system/olt-web.service <<'UNIT'
[Unit]
Description=OLT stub web page on port 80
After=network-online.target
[Service]
ExecStart=/usr/bin/python3 -m http.server 80 --bind 10.22.0.2 --directory /srv/olt
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
# SNMP v2c read-only, only for LibreNMS (.32) and the ISP panel (.40), like flow 4/8 in the design
cat > /etc/snmp/snmpd.conf <<'SNMP'
agentAddress udp:10.22.0.2:161
rocommunity lab-olt-ro 10.60.0.32
rocommunity lab-olt-ro 10.60.0.40
sysLocation ISP lab rack (stub)
sysName WK-OLT-8PE-stub
SNMP
systemctl daemon-reload
systemctl enable -q --now olt-web.service
systemctl enable -q snmpd
# 10.22.0.2 only exists after the lab NIC is restored, so a failure here is expected during setup
systemctl restart snmpd 2>/dev/null || echo "snmpd will start once 10.22.0.2 is back (pct reboot or systemctl restart snmpd)"
echo "OLT stub ready on 10.22.0.2 (ping, ssh 22, http 80, snmp 161 community lab-olt-ro)"
