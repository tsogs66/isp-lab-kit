#!/usr/bin/env bash
# Step 1: build the isolated lab "cabling" on the Proxmox host.
#   up       create bridges, Open vSwitch switches, ISL bond, host NAT   (safe to run again)
#   down     remove everything this script created (guests should be stopped)
#   status   show what exists
#   persist  install a systemd unit so 'up' runs at boot before the guests
#   unpersist remove that unit
#   --install  (with up) apt install openvswitch-switch nftables if missing
#
# Nothing here touches your real bridges (vmbr*) or real NICs. The only path out of the
# lab is NAT from $BR_INET / $BR_JUMP, and that NAT drops any packet aimed at a private range.
. "$(dirname "$0")/lib/common.sh"
need_root

LINUX_BRIDGES=("$BR_INET" "$BR_JUMP" "$BR_SYNC1" "$BR_SYNC2" "$BR_PON" "$BR_OLT" "$BR_HOME" "$BR_CCTV" "$BR_LABLAN" "$BR_QOS")
for n in 1 2 3 4 5; do LINUX_BRIDGES+=("$(isp_br "$n")"); done
VLAN_AWARE=("$BR_HOME")           # tagged client CTs need a VLAN-aware bridge
OVS_BRIDGES=("$BR_SWA" "$BR_SWB" "$BR_SVC")
# veth pairs: ISL member 1 and 2 (SW-A P27/P28 <-> SW-B P27/P28) and Proxmox nic0/nic1 uplinks
VETHS=("isl1a:isl1b" "isl2a:isl2b" "svca0:svca1" "svcb0:svcb1")

mk_linux_br() {
  local br="$1" vaware="$2"
  if ! ip link show "$br" >/dev/null 2>&1; then
    run ip link add "$br" type bridge
  fi
  # no STP delay, no IGMP snooping (CARP/VRRP multicast must always flood)
  run ip link set "$br" type bridge stp_state 0 forward_delay 0 mcast_snooping 0
  [ "$vaware" = 1 ] && run ip link set "$br" type bridge vlan_filtering 1
  run ip link set "$br" up
}

mk_veth() {
  local a="${1%%:*}" b="${1##*:}"
  ip link show "$a" >/dev/null 2>&1 || run ip link add "$a" type veth peer name "$b"
  run ip link set "$a" mtu 1600; run ip link set "$b" mtu 1600
  run ip link set "$a" up; run ip link set "$b" up
}

nat_rules() {
  local inet_net jump_net
  inet_net="$(python3 -c "import ipaddress,sys;print(ipaddress.ip_interface('$INET_CIDR').network)" 2>/dev/null || echo "${INET_CIDR%.*}.0/24")"
  jump_net="$(python3 -c "import ipaddress,sys;print(ipaddress.ip_interface('$JUMP_CIDR').network)" 2>/dev/null || echo "${JUMP_CIDR%.*}.0/24")"
  run nft -f - <<NFT
table ip isp_lab
delete table ip isp_lab
table ip isp_lab {
  set private { type ipv4_addr; flags interval;
    elements = { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16 } }
  chain lab_fwd {
    type filter hook forward priority -5; policy accept;
    # the lab may never reach your real LAN or the Proxmox management network
    iifname { "$BR_INET", "$BR_JUMP" } ip daddr @private counter drop
    # nothing from outside may start a connection into the lab
    oifname { "$BR_INET", "$BR_JUMP" } ct state established,related accept
    oifname { "$BR_INET", "$BR_JUMP" } counter drop
  }
  chain lab_post {
    type nat hook postrouting priority 100; policy accept;
    ip saddr { $inet_net, $jump_net } oifname != { "$BR_INET", "$BR_JUMP" } masquerade
  }
}
NFT
}

do_up() {
  if [ "${1:-}" = "--install" ]; then
    command -v ovs-vsctl >/dev/null || run apt-get install -y openvswitch-switch
    command -v nft >/dev/null || run apt-get install -y nftables
  fi
  command -v ovs-vsctl >/dev/null || die "Open vSwitch missing: apt install openvswitch-switch (or run: $0 up --install)"
  command -v nft >/dev/null || die "nftables missing: apt install nftables"

  local br va
  for br in "${LINUX_BRIDGES[@]}"; do
    va=0; [[ " ${VLAN_AWARE[*]} " == *" $br "* ]] && va=1
    mk_linux_br "$br" "$va"
  done
  ip addr show dev "$BR_INET" | grep -q "${INET_CIDR%/*}/" || run ip addr add "$INET_CIDR" dev "$BR_INET"
  ip addr show dev "$BR_JUMP" | grep -q "${JUMP_CIDR%/*}/" || run ip addr add "$JUMP_CIDR" dev "$BR_JUMP"

  for br in "${OVS_BRIDGES[@]}"; do
    run ovs-vsctl --may-exist add-br "$br"
    run ovs-vsctl set bridge "$br" other_config:mac-aging-time=300
    if [ "$LAB_RSTP" = 1 ]; then run ovs-vsctl set bridge "$br" rstp_enable=true; else run ovs-vsctl set bridge "$br" rstp_enable=false; fi
    run ip link set "$br" up
  done
  local v; for v in "${VETHS[@]}"; do mk_veth "$v"; done

  # ISL: 2 x veth bonded with LACP on both switches = the 2 x 10G SFP+ DAC LACP (C17/C18)
  run ovs-vsctl --may-exist add-bond "$BR_SWA" isl-a isl1a isl2a lacp=active bond_mode=balance-tcp other_config:lacp-time=fast
  run ovs-vsctl --may-exist add-bond "$BR_SWB" isl-b isl1b isl2b lacp=active bond_mode=balance-tcp other_config:lacp-time=fast
  # Proxmox bond0: nic0 -> SW-A P4, nic1 -> SW-B P4 (trunk 60,99), active-backup, primary nic0
  run ovs-vsctl --may-exist add-port "$BR_SWA" svca1 trunks="$TRUNK_PVE"
  run ovs-vsctl --may-exist add-port "$BR_SWB" svcb1 trunks="$TRUNK_PVE"
  run ovs-vsctl --may-exist add-bond "$BR_SVC" pvebond0 svca0 svcb0 bond_mode=active-backup other_config:bond-primary=svca0 other_config:bond-detect-mode=carrier
  run ovs-vsctl set port pvebond0 trunks="$TRUNK_PVE"

  sysctl -q -w net.ipv4.ip_forward=1 >/dev/null
  nat_rules
  ok "Lab network is up. Host IPs: $BR_INET=$INET_CIDR (ISP upstream), $BR_JUMP=$JUMP_CIDR (setup/OOB). No host IP on any other lab bridge."
}

do_down() {
  local br v
  for v in "${VETHS[@]}"; do ip link del "${v%%:*}" 2>/dev/null || true; done
  for br in "${OVS_BRIDGES[@]}"; do run ovs-vsctl --if-exists del-br "$br"; done
  for br in "${LINUX_BRIDGES[@]}"; do
    if [ -d "/sys/class/net/$br/brif" ] && [ -n "$(ls -A "/sys/class/net/$br/brif" 2>/dev/null)" ]; then
      warn "$br still has guests attached ($(ls "/sys/class/net/$br/brif" | tr '\n' ' ')); stop the lab first. Skipped."
    else
      ip link del "$br" 2>/dev/null || true
    fi
  done
  nft delete table ip isp_lab 2>/dev/null || true
  ok "Lab network removed (ip_forward left as it was)."
}

do_status() {
  local br
  echo "== Linux bridges"; for br in "${LINUX_BRIDGES[@]}"; do
    printf '  %-10s %s  ports: %s\n' "$br" "$(cat /sys/class/net/$br/operstate 2>/dev/null || echo MISSING)" "$(ls /sys/class/net/$br/brif 2>/dev/null | tr '\n' ' ')"; done
  echo "== Open vSwitch"; ovs-vsctl show 2>/dev/null | sed 's/^/  /' || echo "  ovs not running"
  echo "== ISL LACP";  ovs-appctl bond/show isl-a 2>/dev/null | sed -n '1,20p' | sed 's/^/  /'
  echo "== Proxmox bond0 (svc)"; ovs-appctl bond/show pvebond0 2>/dev/null | sed -n '1,14p' | sed 's/^/  /'
  echo "== NAT"; nft list table ip isp_lab 2>/dev/null | grep -E 'counter|masquerade' | sed 's/^/  /' || echo "  missing"
}

do_persist() {
  local unit=/etc/systemd/system/isp-lab-net.service
  cat > "$unit" <<UNIT
[Unit]
Description=ISP lab kit - isolated lab bridges, OVS switches and NAT
After=network-online.target openvswitch-switch.service
Wants=network-online.target
Before=pve-guests.service

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=LAB_CONF=$CONF
ExecStart=/bin/bash $KIT_DIR/scripts/01-host-network.sh up

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload && systemctl enable isp-lab-net.service
  ok "Installed $unit (runs 'up' at every boot)."
}

case "${1:-status}" in
  up) shift; do_up "$@";; down) do_down;; status) do_status;; persist) do_persist;;
  unpersist) systemctl disable --now isp-lab-net.service 2>/dev/null; rm -f /etc/systemd/system/isp-lab-net.service; systemctl daemon-reload; ok "removed";;
  *) echo "usage: $0 up [--install] | down | status | persist | unpersist"; exit 2;;
esac
