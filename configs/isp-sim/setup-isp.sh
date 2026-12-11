#!/bin/bash
# Runs INSIDE lab-ispN. Turns the container into "ISP N modem in router mode":
#   eth1 192.168.(10+N).1/24 = modem LAN (to pfSense MAIN LAN N and BACKUP LAN N)
#   eth0 172.31.255.1N       = upstream, NAT to the real internet through the Proxmox host
# Usage: setup-isp.sh N SHAPE(0|1) MBIT
set -e
N="$1"; SHAPE="${2:-0}"; MBIT="${3:-100}"; X=$((10+N))
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends nftables dnsmasq tcpdump iputils-ping iproute2 ethtool >/dev/null

echo 'net.ipv4.ip_forward=1' > /etc/sysctl.d/90-isp.conf
sysctl -q -p /etc/sysctl.d/90-isp.conf

cat > /etc/nftables.conf <<NFT
#!/usr/sbin/nft -f
flush ruleset
table ip isp_nat {
  chain post { type nat hook postrouting priority 100; policy accept; oifname "eth0" masquerade; }
}
NFT
systemctl enable -q nftables && systemctl restart nftables

# Modem DHCP pool .100-.200 (the design allows this; pfSense uses static .3/.4/.2).
# Needed in the lab so the Netgate installer gets internet on ISP1.
cat > /etc/dnsmasq.d/isp.conf <<DNS
interface=eth1
bind-interfaces
no-resolv
server=1.1.1.1
server=8.8.8.8
dhcp-range=192.168.$X.100,192.168.$X.200,12h
dhcp-option=3,192.168.$X.1
dhcp-option=6,192.168.$X.1
DNS
systemctl enable -q dnsmasq && systemctl restart dnsmasq

# veth checksum offload: packets leave the container with partial checksums, and FreeBSD (pfSense)
# drops them (seen as DHCP replies that never arrive). Fill checksums in software on the modem LAN.
cat > /etc/systemd/system/isp-offload.service <<'UNIT'
[Unit]
Description=Disable TX checksum offload on the modem LAN (pfSense/FreeBSD guests)
After=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/ethtool -K eth1 tx off
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable -q --now isp-offload.service

cat > /usr/local/sbin/isp-ctl <<'CTL'
#!/bin/bash
# isp-ctl down|up|loss PCT|latency MS|clear|status   (simulates upstream trouble; modem LAN stays up)
case "$1" in
  down)    nft list table ip isp_outage >/dev/null 2>&1 || {
             nft add table ip isp_outage
             nft 'add chain ip isp_outage outage { type filter hook forward priority -10; policy drop; }'; }
           echo "upstream DOWN" ;;
  up)      nft delete table ip isp_outage 2>/dev/null; echo "upstream UP" ;;
  loss)    tc qdisc replace dev eth0 root netem loss "${2:-30}%"; echo "loss ${2:-30}%";;
  latency) tc qdisc replace dev eth0 root netem delay "${2:-150}ms"; echo "latency ${2:-150}ms";;
  clear)   tc qdisc del dev eth0 root 2>/dev/null; nft delete table ip isp_outage 2>/dev/null; echo "cleared";;
  status)  if nft list table ip isp_outage >/dev/null 2>&1; then echo DOWN; else echo UP; fi; tc qdisc show dev eth0 | head -1;;
  *) echo "usage: isp-ctl down|up|loss PCT|latency MS|clear|status"; exit 2;;
esac
CTL
chmod 755 /usr/local/sbin/isp-ctl

if [ "$SHAPE" = 1 ]; then
  # download direction (towards pfSense) shaped to MBIT; persistent via a tiny unit
  cat > /etc/systemd/system/isp-shape.service <<UNIT
[Unit]
Description=ISP speed shaping
After=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/tc qdisc replace dev eth1 root tbf rate ${MBIT}mbit burst 256k latency 50ms
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload && systemctl enable -q --now isp-shape.service
fi
echo "ISP$N simulator ready: LAN 192.168.$X.1/24, DHCP .100-.200, NAT out eth0"
