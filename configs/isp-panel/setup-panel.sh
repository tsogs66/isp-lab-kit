#!/bin/bash
# Runs INSIDE lab-isp-panel (10.60.0.40). Installs the placeholder + test tools.
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends python3 python3-venv netcat-openbsd curl snmp ca-certificates >/dev/null
mkdir -p /opt/panel
python3 -m venv /opt/panel/venv && /opt/panel/venv/bin/pip -q install librouteros
install -m 0755 /root/panel_stub.py /opt/panel/panel_stub.py
install -m 0755 /root/test-routeros-api.py /opt/panel/test-routeros-api.py
install -m 0755 /root/test-paths.sh /opt/panel/test-paths.sh
install -m 0600 /root/api.pass /opt/panel/api.pass
cat > /etc/systemd/system/panel-stub.service <<'UNIT'
[Unit]
Description=ISP panel placeholder (ports 80 and 9080)
After=network-online.target
[Service]
ExecStart=/usr/bin/python3 /opt/panel/panel_stub.py
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable -q --now panel-stub
echo "Panel placeholder ready on 10.60.0.40:80 and :9080. Path tests: /opt/panel/test-paths.sh"
