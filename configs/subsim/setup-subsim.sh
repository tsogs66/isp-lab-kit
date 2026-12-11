#!/bin/bash
# Runs INSIDE the subsim VM as root. Args: MAC_net1 MAC_net2 BNGBLASTER_VERSION PPP_USER PPP_PASS
set -e
MAC1="$1"; MAC2="$2"; BV="$3"; PU="$4"; PP="$5"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends ppp isc-dhcp-client iproute2 iputils-ping curl jq git nodejs npm \
    libssl3 libncurses6 libjansson4 tcpdump >/dev/null
# BNG Blaster (rtbrick) Debian bookworm package
if ! command -v bngblaster >/dev/null; then
  curl -fsSL -o /tmp/bngb.deb "https://github.com/rtbrick/bngblaster/releases/download/$BV/bngblaster-$BV-bookworm_amd64.deb"
  dpkg -i /tmp/bngb.deb >/dev/null || apt-get -f install -y -qq >/dev/null
fi
bngblaster -v | head -2 || true
mkdir -p /opt/lab/bngblaster
install -m 0755 /tmp/lab/lab-vlans.sh /usr/local/sbin/lab-vlans
install -m 0755 /tmp/lab/bng.sh /usr/local/sbin/bng
install -m 0755 /tmp/lab/cpe-sim.sh /usr/local/sbin/cpe-sim
install -m 0644 /tmp/lab/pppoe.json /tmp/lab/ipoe.json /opt/lab/bngblaster/
cat > /etc/systemd/system/lab-vlans.service <<UNIT
[Unit]
Description=ISP lab subscriber-side NICs and VLANs
After=network.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/lab-vlans $MAC1 $MAC2
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable -q --now lab-vlans.service

# Linux PPPoE client (one "real" subscriber) on VLAN 20
PLUG=$(ls /usr/lib/pppd/*/pppoe.so /usr/lib/pppd/*/rp-pppoe.so 2>/dev/null | head -1)
cat > /etc/ppp/peers/lab-pppoe <<PEER
plugin $PLUG
nic-pon2.20
user "$PU"
noauth
hide-password
nodefaultroute
noipdefault
persist
maxfail 0
holdoff 3
lcp-echo-interval 5
lcp-echo-failure 3
mtu 1480
mru 1480
unit 0
PEER
grep -q "^\"$PU\"" /etc/ppp/pap-secrets 2>/dev/null || echo "\"$PU\" * \"$PP\" *" >> /etc/ppp/pap-secrets
grep -q "^\"$PU\"" /etc/ppp/chap-secrets 2>/dev/null || echo "\"$PU\" * \"$PP\" *" >> /etc/ppp/chap-secrets
chmod 600 /etc/ppp/pap-secrets /etc/ppp/chap-secrets
install -m 0755 /tmp/lab/ppp-lab-up.sh /etc/ppp/ip-up.d/90-lab
cat > /etc/systemd/system/lab-pppoe.service <<'UNIT'
[Unit]
Description=ISP lab Linux PPPoE subscriber (pppd on pon2.20)
After=lab-vlans.service
Requires=lab-vlans.service
[Service]
ExecStart=/usr/sbin/pppd call lab-pppoe nodetach
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable -q lab-pppoe.service

# genieacs-sim (last upstream commit 2021; runs on current Node). Patch: optional fixed
# connection-request port via CR_PORT (a real ONT listens on 7547).
if [ ! -d /opt/genieacs-sim ]; then
  git clone -q --depth 1 https://github.com/genieacs/genieacs-sim.git /opt/genieacs-sim
  (cd /opt/genieacs-sim && npm install --silent --no-audit --no-fund)
fi
grep -q CR_PORT /opt/genieacs-sim/simulator.js || \
  sed -i 's/port = socket.address().port + 1;/port = process.env.CR_PORT ? parseInt(process.env.CR_PORT) : socket.address().port + 1;/' /opt/genieacs-sim/simulator.js
grep -q CR_PORT /opt/genieacs-sim/simulator.js || echo "WARNING: CR_PORT patch did not apply (simulator.js changed upstream)"
python3 /tmp/lab/make-hg8145x6-model.py /opt/genieacs-sim/data_model_202BC1-BM632w-8KA8WA1151100043.csv /opt/genieacs-sim/hg8145x6-10.csv
echo "subsim ready: bng start pppoe | systemctl start lab-pppoe | cpe-sim start 5"
