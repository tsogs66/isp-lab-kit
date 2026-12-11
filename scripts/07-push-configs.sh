#!/usr/bin/env bash
# shellcheck disable=SC2034  # MAC_*, JUMP_NET, BNG_IF... are read by render() through ${!var}
# Step 7: push the generated configs into the router VMs and the subscriber simulator.
#   07-push-configs.sh mikrotik   (after the console prep in README 7.1)
#   07-push-configs.sh vyos       (after the console prep in README 7.2)
#   07-push-configs.sh subsim     (fully automatic; VM must be started)
#   07-push-configs.sh render     (only write the rendered files to $STATE_DIR/rendered)
. "$(dirname "$0")/lib/common.sh"
need_root; ensure_secrets
mkdir -p "$RENDER_DIR"; chmod 700 "$RENDER_DIR"
C="$KIT_DIR/configs"
JUMP_NET="${JUMP_CIDR%.*}.0/24"
SSH_PW_OPTS=(-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$KNOWN" -o ConnectTimeout=5 -o LogLevel=ERROR)

render_all() {
  MAC_E1=$(mac_for "$VM_MT" 0); MAC_E2=$(mac_for "$VM_MT" 1); MAC_E3=$(mac_for "$VM_MT" 2)
  MAC_E4=$(mac_for "$VM_MT" 3); MAC_E5=$(mac_for "$VM_MT" 4); MAC_E6=$(mac_for "$VM_MT" 5)
  MAC_V0=$(mac_for "$VM_VYOS" 0 | tr A-F a-f); MAC_V1=$(mac_for "$VM_VYOS" 1 | tr A-F a-f); MAC_V2=$(mac_for "$VM_VYOS" 2 | tr A-F a-f); MAC_V3=$(mac_for "$VM_VYOS" 3 | tr A-F a-f)  # VyOS hw-id must be lowercase
  LAB_PUBKEY_B64="$(awk '{print $2}' "$LAB_KEY.pub")"
  BNG_IF=pon1
  render "$C/mikrotik/bng-lab.rsc.tpl" "$RENDER_DIR/bng-lab.rsc"
  render "$C/vyos/lab-router.vbash.tpl" "$RENDER_DIR/lab-router.vbash"
  render "$C/bngblaster/pppoe.json.tpl" "$RENDER_DIR/pppoe.json"
  render "$C/bngblaster/ipoe.json.tpl" "$RENDER_DIR/ipoe.json"
  ok "Rendered configs in $RENDER_DIR (contain lab secrets; root only)"
}

push_mikrotik() {
  local h="admin@$MT_SETUP_IP"
  ping -c1 -W2 "$MT_SETUP_IP" >/dev/null || die "No ping to $MT_SETUP_IP. Do the CHR console prep first (README 7.1)."
  log "Copying the lab key and config to the CHR (you may be asked for the admin password you set)"
  scp -O "${SSH_PW_OPTS[@]}" "$LAB_KEY.pub" "$h:isp-lab.pub"
  # Import the key first: once admin has a key, RouterOS refuses admin's password over SSH.
  ssh "${SSH_PW_OPTS[@]}" "$h" "/user ssh-keys import public-key-file=isp-lab.pub user=admin" || warn "key import failed (already imported?)"
  scp -O "${SSH_OPTS[@]}" "$RENDER_DIR/bng-lab.rsc" "$h:bng-lab.rsc"
  log "Importing bng-lab.rsc (takes ~20 s)"
  ssh_lab "$h" "/import file-name=bng-lab.rsc verbose=no" || warn "import reported errors: check /log print on the CHR"
  ssh_lab "$h" "/interface bonding monitor bond-up once" || true
  ok "MikroTik configured. Test: ssh -i $LAB_KEY $h '/ppp active print'"
}

push_vyos() {
  local h="vyos@$VYOS_SETUP_IP"
  ping -c1 -W2 "$VYOS_SETUP_IP" >/dev/null || die "No ping to $VYOS_SETUP_IP. Do the VyOS console prep first (README 7.2)."
  scp "${SSH_PW_OPTS[@]}" "$RENDER_DIR/lab-router.vbash" "$h:/tmp/lab-router.vbash"
  ssh "${SSH_PW_OPTS[@]}" "$h" "vbash /tmp/lab-router.vbash" || warn "VyOS commit reported errors (check the syntax notes in README)"
  ok "VyOS configured. Test from lab-pc: pct exec $CT_LABPC -- ping -c3 10.51.0.1"
}

push_subsim() {
  local h="$SUBSIM_USER@$SUBSIM_SETUP_IP"
  qm status "$VM_SUBSIM" | grep -q running || qm start "$VM_SUBSIM"
  log "Waiting for SSH on the subsim VM"
  for _ in $(seq 1 60); do ssh_lab "$h" true 2>/dev/null && break; sleep 3; done
  ssh_lab "$h" true || die "subsim SSH not reachable on $SUBSIM_SETUP_IP"
  ssh_lab "$h" "mkdir -p /tmp/lab"
  scp "${SSH_OPTS[@]}" "$C"/subsim/*.sh "$C"/subsim/*.py "$RENDER_DIR/pppoe.json" "$RENDER_DIR/ipoe.json" "$h:/tmp/lab/"
  ssh_lab "$h" "sudo bash /tmp/lab/setup-subsim.sh $(mac_for "$VM_SUBSIM" 1) $(mac_for "$VM_SUBSIM" 2) $BNGBLASTER_VERSION '$PPPOE_TEST_USER' '$SUB_PASS'"
  ok "subsim configured."
}

render_all
case "${1:-render}" in
  render) ;; mikrotik) push_mikrotik;; vyos) push_vyos;; subsim) push_subsim;;
  *) echo "usage: $0 render|mikrotik|vyos|subsim"; exit 2;;
esac
