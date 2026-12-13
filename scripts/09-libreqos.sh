#!/usr/bin/env bash
# LibreQoS inline bridge VM 9034 on the MikroTik -> edge transit (TR_MT, VLAN 21).
#   09-libreqos.sh on       install if needed and insert the VM on the cable (idempotent)
#   09-libreqos.sh off      restore MikroTik ether1 straight to SW-A (the VM stays)
#   09-libreqos.sh ensure   if the VM exists, refresh ShapedDevices; do not move cables
# Scenario: netbuilder/scenarios/qos-libreqos-inline.yaml
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve; ensure_secrets
ACTION="${1:-on}"
case "$ACTION" in
  on|off|ensure) ;;
  *) die "usage: $0 on|off|ensure" ;;
esac
[ "${CHECK_ONLY:-0}" = 1 ] && { log "CHECK ONLY: would run LibreQoS '$ACTION'"; exit 0; }
MODE_FILE="$STATE_DIR/libreqos-mode"
LQOS_SSH="lqos@${IP_LQOS_SETUP}"
MT="admin@$MT_SETUP_IP"

mbps() {
  local auto
  auto=$(( (${ISP_SHAPE_MBIT[1]:-100} + ${ISP_SHAPE_MBIT[2]:-60} + ${ISP_SHAPE_MBIT[3]:-40}) * 93 / 100 ))
  [ "$auto" -lt 1 ] && auto=1
  DOWN="${LQOS_DOWN_MBPS:-$auto}"
  UP="${LQOS_UP_MBPS:-$DOWN}"
  [ -n "$DOWN" ] || DOWN="$auto"
  [ -n "$UP" ] || UP="$DOWN"
}

mt_direct() { echo "virtio=$(mac_for "$VM_MT" 0),bridge=$BR_SWA,tag=21,firewall=0"; }
mt_inline() { echo "virtio=$(mac_for "$VM_MT" 0),bridge=$BR_QOS,firewall=0"; }
lq_edge() { # up|down
  local s
  s="virtio=$(mac_for "$VM_LQOS" 0),bridge=$BR_SWA,tag=21,queues=2,firewall=0"
  [ "$1" = down ] && s="$s,link_down=1"
  printf '%s' "$s"
}
is_inline() {
  guest_exists_vm "$VM_MT" || return 1
  qm config "$VM_MT" | awk '/^net0:/{print $2}' | grep -qE "bridge=${BR_QOS}(,|$)"
}

mt_path_ok() {
  local out
  out="$(ssh_lab "$MT" "/ping 1.1.1.1 src-address=${MT_IPOE_GW} count=3" 2>/dev/null || true)"
  printf '%s\n' "$out" | grep -qE 'received=[1-3]|packet-loss=0%'
}

bond_mii() {
  ssh_lab "$MT" '/interface bonding set bond-up link-monitoring=mii mii-interval=100ms' >/dev/null 2>&1 || true
}
bond_arp() {
  ssh_lab "$MT" '/interface bonding set bond-up link-monitoring=arp arp-ip-targets=10.21.0.1 arp-interval=100ms' >/dev/null 2>&1
}

do_off() {
  log "Restoring the direct TR_MT link (MikroTik ether1 -> $BR_SWA VLAN 21)"
  if guest_exists_vm "$VM_MT"; then
    qm set "$VM_MT" --net0 "$(mt_direct)" >/dev/null
  fi
  if guest_exists_vm "$VM_LQOS"; then
    qm set "$VM_LQOS" --net0 "$(lq_edge down)" >/dev/null
  fi
  bond_mii
  printf 'off\n' > "$MODE_FILE"
  if guest_exists_vm "$VM_MT" && ssh_lab "$MT" true 2>/dev/null; then
    if mt_path_ok; then ok "direct link is up (subscriber-side ping from ${MT_IPOE_GW})"
    else warn "NIC is back on $BR_SWA, but the subscriber-side ping did not answer. Check the edge and bond-up."; fi
  fi
  ok "LibreQoS is off the cable. The VM is still there. Insert again with: bash ./scripts/all-in-one.sh libreqos"
}

ensure_bridge() {
  if ! ip link show "$BR_QOS" >/dev/null 2>&1; then
    log "Creating bridge $BR_QOS (MikroTik side of the inline VM, no IP)"
    bash "$KIT_DIR/scripts/01-host-network.sh" up
  fi
  ip link show "$BR_QOS" >/dev/null 2>&1 || die "bridge $BR_QOS is missing"
}

download_bits() {
  local img deb
  mkdir -p "$IMG_DIR"
  img="$IMG_DIR/$(basename "$UBUNTU_CLOUD_URL")"
  if [ ! -s "$img" ]; then
    log "Downloading Ubuntu 24.04 cloud image"
    curl -fL --max-time 1800 -o "$img.part" "$UBUNTU_CLOUD_URL" || die "Ubuntu cloud image download failed"
    mv "$img.part" "$img"
  fi
  ok "Ubuntu cloud image: $img ($(wc -c < "$img") bytes)"
  deb="$IMG_DIR/$(basename "$LQOS_DEB_URL")"
  if [ ! -s "$deb" ]; then
    log "Downloading LibreQoS .deb"
    curl -fL --max-time 600 -o "$deb.part" "$LQOS_DEB_URL" || die "LibreQoS .deb download failed ($LQOS_DEB_URL)"
    mv "$deb.part" "$deb"
  fi
  ok "LibreQoS package: $deb ($(wc -c < "$deb") bytes)"
  IMG="$img"
  DEB="$deb"
}

create_vm_if_needed() {
  if guest_exists_vm "$VM_LQOS"; then ok "VM $VM_LQOS already exists"; return 0; fi
  log "Creating VM $VM_LQOS lab-libreqos (${LQOS_CORES} vCPU, ${LQOS_MEM} MB, ${LQOS_DISK} GB)"
  qm create "$VM_LQOS" --name lab-libreqos --memory "$LQOS_MEM" --cores "$LQOS_CORES" --cpu host --balloon 0 \
    --scsihw virtio-scsi-single --scsi0 "$STORAGE:0,import-from=$IMG" --ostype l26 \
    --boot order=scsi0 --serial0 socket --vga serial0 --agent 1 --onboot 0 --tags isp-lab \
    --net0 "$(lq_edge down)" \
    --net1 "virtio=$(mac_for "$VM_LQOS" 1),bridge=$BR_QOS,queues=2,firewall=0" \
    --net2 "virtio=$(mac_for "$VM_LQOS" 2),bridge=$BR_JUMP,firewall=0" \
    --ide2 "$STORAGE:cloudinit" --ciuser lqos --sshkeys "$LAB_KEY.pub" \
    --ipconfig2 "ip=${IP_LQOS_SETUP}/24,gw=${JUMP_CIDR%/*}" --nameserver "$LAB_DNS_BOOT"
  qm resize "$VM_LQOS" scsi0 "${LQOS_DISK}G" >/dev/null
  ok "VM $VM_LQOS created (not on the traffic path yet: edge NIC is link_down)"
}

wait_ssh() {
  qm status "$VM_LQOS" | grep -q running || qm start "$VM_LQOS"
  for _ in $(seq 1 40); do ssh_lab "$LQOS_SSH" true 2>/dev/null && return 0; sleep 5; done
  die "no SSH to $LQOS_SSH (cloud-init still booting, or labjump has no path)"
}

give_apt_internet() {
  local mac dev
  if ssh_lab "$LQOS_SSH" "ping -c1 -W3 1.1.1.1" >/dev/null 2>&1; then
    ok "LibreQoS VM can reach the internet via labjump"
    return 0
  fi
  log "labjump did not reach the internet; adding a temporary NIC on $BR_INET for apt"
  mac="$(mac_for "$VM_LQOS" 3)"
  qm set "$VM_LQOS" --net3 "virtio=${mac},bridge=$BR_INET,firewall=0" >/dev/null
  sleep 3
  mac="$(printf '%s' "$mac" | tr 'A-F' 'a-f')"
  dev="$(ssh_lab "$LQOS_SSH" "ip -o link | awk 'BEGIN{IGNORECASE=1} /${mac}/ {print \$2}' | head -1 | tr -d :" || true)"
  [ -n "$dev" ] || die "temporary labinet NIC did not appear in the VM"
  ssh_lab "$LQOS_SSH" "sudo ip addr add 172.31.255.34/24 dev '$dev' && sudo ip route add default via ${INET_CIDR%/*} metric 50" \
    || die "could not address the temporary labinet NIC"
  ssh_lab "$LQOS_SSH" "ping -c1 -W3 1.1.1.1" >/dev/null 2>&1 || die "still no internet from the LibreQoS VM"
  TEMP_NET=1
  ok "temporary internet NIC is up (removed after install)"
}

drop_temp_net() {
  [ "${TEMP_NET:-0}" = 1 ] || return 0
  qm set "$VM_LQOS" --delete net3 >/dev/null 2>&1 || true
  TEMP_NET=0
}

install_pkg() {
  wait_ssh
  give_apt_internet
  scp "${SSH_OPTS[@]}" "$DEB" "$LQOS_SSH:/tmp/libreqos.deb" || die "could not copy the .deb into the VM"
  scp "${SSH_OPTS[@]}" "$KIT_DIR/configs/libreqos/setup-libreqos.sh" "$LQOS_SSH:/tmp/setup-libreqos.sh" || die "could not copy the setup script"
  ssh_lab "$LQOS_SSH" "sudo bash /tmp/setup-libreqos.sh $(mac_for "$VM_LQOS" 0) $(mac_for "$VM_LQOS" 1) $(mac_for "$VM_LQOS" 2) $IP_LQOS_SETUP $DOWN $UP" \
    || { drop_temp_net; die "LibreQoS install inside the VM failed"; }
  drop_temp_net
  ok "LibreQoS package configured (bridge NICs lqos-wan / lqos-lan, management $IP_LQOS_SETUP)"
}

refresh_shaping() {
  local act="$STATE_DIR/ppp-active.txt" out="$STATE_DIR/libreqos"
  mbps
  if ssh_lab "$MT" '/ppp active print terse without-paging' > "$act" 2>/dev/null; then
    log "Using live PPPoE addresses from the MikroTik (capped at $LQOS_MAX_DEVICES circuits)"
  else
    : > "$act"
    warn "could not read /ppp active; ShapedDevices.csv will use assumed pool addresses"
  fi
  python3 "$KIT_DIR/netbuilder/tools/libreqos-gen.py" --kit "$KIT_DIR" --out "$out" \
    --active "$act" --max-devices "$LQOS_MAX_DEVICES" --down-mbps "$DOWN" --up-mbps "$UP" \
    || die "libreqos-gen.py failed"
  if ! ssh_lab "$LQOS_SSH" true 2>/dev/null; then
    warn "LibreQoS VM SSH is down; shaping files are in $out but were not copied"
    return 0
  fi
  scp "${SSH_OPTS[@]}" "$out/ShapedDevices.csv" "$out/network.json" "$LQOS_SSH:/tmp/" || die "could not copy shaping files"
  ssh_lab "$LQOS_SSH" "sudo mkdir -p /opt/libreqos/src && sudo cp /tmp/ShapedDevices.csv /tmp/network.json /opt/libreqos/src/ && sudo systemctl restart lqos_scheduler" \
    || warn "files copied but lqos_scheduler did not restart cleanly"
  ok "ShapedDevices.csv and network.json updated (parent cap ${DOWN}/${UP} Mbit, max $LQOS_MAX_DEVICES circuits)"
}

cutover() {
  if is_inline; then
    ok "MikroTik ether1 is already on $BR_QOS (inline)"
    printf 'inline\n' > "$MODE_FILE"
    return 0
  fi
  log "bond-up -> ARP monitoring (a dead shaper fails over to ether2; mii cannot see it)"
  bond_arp || warn "could not set ARP monitoring (SSH to the MikroTik failed)"
  log "Inserting LibreQoS: MikroTik ether1 moves to $BR_QOS, LibreQoS edge NIC comes up on $BR_SWA VLAN 21"
  qm set "$VM_MT" --net0 "$(mt_inline)" >/dev/null
  qm set "$VM_LQOS" --net0 "$(lq_edge up)" >/dev/null
  sleep 8
  if mt_path_ok; then
    printf 'inline\n' > "$MODE_FILE"
    ok "TR_MT still passes traffic with LibreQoS inline"
  else
    warn "subscriber-side ping failed after the cutover; putting the direct cable back"
    do_off
    die "cutover rolled back because the TR_MT path did not pass traffic"
  fi
  local port
  port="$(ssh_lab "$MT" '/interface bonding monitor bond-up once' 2>/dev/null | tr -d '\r' || true)"
  if printf '%s\n' "$port" | grep -q 'active-ports: ether1'; then
    ok "bond-up active port is ether1 (traffic is on the shaper)"
  else
    warn "bond-up is not on ether1, so traffic may be using the unshaped ether2 backup. ARP to 10.21.0.1 can flap when SW-A and SW-B are linked by the ISL (README step 8). The cable is still inline. bash ./scripts/all-in-one.sh libreqos off restores mii and the direct link."
  fi
}

print_how() {
  cat <<EOF

LibreQoS web UI, from the Windows PC 192.168.100.3. In PowerShell, keep this window open:
  ssh -L ${LQOS_WEB_PORT}:${IP_LQOS_SETUP}:${LQOS_WEB_PORT} root@192.168.100.2
Then open http://localhost:${LQOS_WEB_PORT}
The first visit asks you to create the WebUI admin (that password stays in the VM, not in this repo).
If Scheduler Status says Setup Required, choose Manual files (network.json and ShapedDevices.csv are already in /opt/libreqos/src).

Bypass (direct MikroTik ether1 -> SW-A, bond-up back to mii):
  bash ./scripts/all-in-one.sh libreqos off
EOF
}

mbps
case "$ACTION" in
  off)
    do_off
    exit 0
    ;;
  ensure)
    if ! guest_exists_vm "$VM_LQOS"; then
      log "LibreQoS VM $VM_LQOS is not installed (bash ./scripts/all-in-one.sh libreqos)"
      exit 0
    fi
    refresh_shaping
    if [ -f "$MODE_FILE" ] && grep -qx inline "$MODE_FILE" && ! is_inline; then
      warn "state file says inline, but MikroTik ether1 is not on $BR_QOS. Run: bash ./scripts/all-in-one.sh libreqos"
    fi
    exit 0
    ;;
  on)
    trap drop_temp_net EXIT
    ensure_bridge
    download_bits
    create_vm_if_needed
    install_pkg
    refresh_shaping
    cutover
    print_how
    ;;
esac
