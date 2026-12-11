#!/usr/bin/env bash
# Masquerade a laptop subnet out an uplink bridge so a Windows PC can use the Proxmox host as its gateway.
#
#   sudo ./scripts/laptop-nat.sh            # install (default)
#   sudo ./scripts/laptop-nat.sh status
#   sudo ./scripts/laptop-nat.sh remove
#
# Only table ip laptop_nat is created. This script never runs `flush ruleset` and never
# touches table ip isp_lab (the lab NAT from 01-host-network.sh). Safe to run again:
# install rewrites the same files and reloads the table.
#
# Override with LAPTOP_SUBNET and UPLINK_BR. On the Windows PC, set IPv4 gateway
# 192.168.100.2 and DNS 1.1.1.1.
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "Run as root"; exit 1; }

LAPTOP_SUBNET="${LAPTOP_SUBNET:-192.168.100.0/24}"
UPLINK_BR="${UPLINK_BR:-vmbr1}"

SYSCTL_CONF=/etc/sysctl.d/99-laptop-nat.conf
NFT_FILE=/etc/nftables-laptop.nft
UNIT=/etc/systemd/system/laptop-nat.service

write_0644() {
  local dest="$1"
  cat > "$dest"
  chmod 0644 "$dest"
}

install_nat() {
  command -v nft >/dev/null || { echo "nftables missing: apt install nftables"; exit 1; }

  write_0644 "$SYSCTL_CONF" <<'EOF'
net.ipv4.ip_forward=1
EOF
  sysctl -q -w net.ipv4.ip_forward=1

  # Create, delete, then create: `nft -f` succeeds whether or not the table already exists.
  write_0644 "$NFT_FILE" <<EOF
table ip laptop_nat
delete table ip laptop_nat
table ip laptop_nat {
  chain post {
    type nat hook postrouting priority 100; policy accept;
    ip saddr ${LAPTOP_SUBNET} oifname "${UPLINK_BR}" masquerade
  }
}
EOF

  write_0644 "$UNIT" <<'EOF'
[Unit]
Description=Masquerade the laptop subnet out the uplink bridge
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/nftables-laptop.nft

[Install]
WantedBy=multi-user.target
EOF

  systemctl daemon-reload
  systemctl enable --now laptop-nat.service
  # enable --now does not re-run an already active oneshot, so reload the file directly.
  nft -f "$NFT_FILE"
  echo "Installed laptop NAT (${LAPTOP_SUBNET} via ${UPLINK_BR}). On Windows set IPv4 gateway 192.168.100.2 and DNS 1.1.1.1."
}

show_status() {
  echo "== sysctl net.ipv4.ip_forward"
  sysctl net.ipv4.ip_forward
  echo "== systemctl is-enabled laptop-nat.service"
  systemctl is-enabled laptop-nat.service || true
  echo "== nft list table ip laptop_nat"
  nft list table ip laptop_nat || true
}

remove_nat() {
  systemctl disable --now laptop-nat.service >/dev/null 2>&1 || true
  rm -f "$UNIT" "$NFT_FILE" "$SYSCTL_CONF"
  # Leave the live ip_forward value alone: the lab NAT may still need it.
  if command -v nft >/dev/null && nft list table ip laptop_nat >/dev/null 2>&1; then
    nft delete table ip laptop_nat
  fi
  systemctl daemon-reload
  echo "Removed laptop NAT."
}

case "${1:-install}" in
  install) install_nat ;;
  status) show_status ;;
  remove) remove_nat ;;
  *) echo "usage: $0 [install|status|remove]" >&2; exit 2 ;;
esac
