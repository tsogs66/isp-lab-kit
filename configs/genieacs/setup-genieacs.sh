#!/bin/bash
# Runs INSIDE lab-genieacs (10.60.0.41). Follows docs.genieacs.com installation guide.
# Usage: setup-genieacs.sh GENIEACS_VERSION
set -e
VER="${1:-1.2.16}"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends curl gnupg ca-certificates nodejs npm nftables logrotate >/dev/null
grep -q ' avx' /proc/cpuinfo || echo "WARNING: CPU has no AVX; MongoDB 5+ will not start. Use a host CPU with AVX."
if ! command -v mongod >/dev/null; then
  curl -fsSL https://www.mongodb.org/static/pgp/server-8.0.asc | gpg --dearmor -o /usr/share/keyrings/mongodb-server-8.0.gpg
  echo "deb [ signed-by=/usr/share/keyrings/mongodb-server-8.0.gpg ] http://repo.mongodb.org/apt/debian bookworm/mongodb-org/8.0 main" > /etc/apt/sources.list.d/mongodb-org-8.0.list
  apt-get update -qq && apt-get install -y -qq mongodb-org >/dev/null
fi
systemctl enable -q --now mongod
npm install -g --no-fund --no-audit "genieacs@$VER"
id genieacs >/dev/null 2>&1 || useradd --system --no-create-home --user-group genieacs
mkdir -p /opt/genieacs/ext /var/log/genieacs
chown genieacs:genieacs /opt/genieacs/ext /var/log/genieacs
install -m 0600 -o genieacs -g genieacs /root/genieacs.env /opt/genieacs/genieacs.env
grep -q GENIEACS_UI_JWT_SECRET /opt/genieacs/genieacs.env || \
  node -e "console.log('GENIEACS_UI_JWT_SECRET=' + require('crypto').randomBytes(64).toString('hex'))" >> /opt/genieacs/genieacs.env
BIN="$(npm prefix -g)/bin"
[ -x "$BIN/genieacs-cwmp" ] || { echo "ERROR: $BIN/genieacs-cwmp not found; npm install of genieacs failed (see npm output above)"; exit 1; }
for s in cwmp nbi fs ui; do
cat > /etc/systemd/system/genieacs-$s.service <<UNIT
[Unit]
Description=GenieACS $s
After=network.target mongod.service

[Service]
User=genieacs
EnvironmentFile=/opt/genieacs/genieacs.env
ExecStart=$BIN/genieacs-$s
Restart=always

[Install]
WantedBy=default.target
UNIT
done
cat > /etc/logrotate.d/genieacs <<'LR'
/var/log/genieacs/*.log /var/log/genieacs/*.yaml {
daily
rotate 30
compress
delaycompress
dateext
}
LR
install -m 0755 /root/nftables-acs.conf /etc/nftables.conf
systemctl enable -q nftables && systemctl restart nftables
systemctl daemon-reload
for s in cwmp nbi fs ui; do systemctl enable -q --now genieacs-$s; done
sleep 3
for s in cwmp nbi fs ui; do printf '%-14s %s\n' "genieacs-$s" "$(systemctl is-active genieacs-$s)"; done
echo "GenieACS $VER ready: CWMP :7547, NBI 10.60.0.41:7557 (panel .40 only), FS :7567, UI :3000"
