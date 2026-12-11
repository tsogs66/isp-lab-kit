#!/usr/bin/env bash
# Step 5: configure the ISP simulators, the OLT stub and the test clients. Safe to run again.
#   05-configure-base.sh [isp|olt|clients|all]
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve; ensure_secrets
what="${1:-all}"

do_isp() {
  local n id
  for n in 1 2 3 4 5; do
    id=$((CT_ISP_BASE+n))
    guest_exists_ct "$id" || die "CT $id missing; run 04-create-cts.sh"
    ct_running "$id" || pct start "$id"
    wait_ct_net "$id" "$LAB_DNS_BOOT" 60 || die "lab-isp$n has no internet. Check: 01-host-network.sh status, and the host's own firewall FORWARD policy."
    ct_push "$id" "$KIT_DIR/configs/isp-sim/setup-isp.sh" /root/setup-isp.sh 0755
    ct_exec "$id" /root/setup-isp.sh "$n" "$ISP_SHAPE" "${ISP_SHAPE_MBIT[$n]}"
    ok "ISP$n simulator configured (192.168.$((10+n)).1, monitor IP via this ISP: ${ISP_MONITOR[$n]})"
  done
}

do_olt() {
  ct_push_and_run() { ct_push "$CT_OLT" "$KIT_DIR/configs/olt-stub/setup-olt.sh" /root/setup-olt.sh 0755 && ct_exec "$CT_OLT" /root/setup-olt.sh; }
  ct_with_internet "$CT_OLT" ct_push_and_run && ok "OLT stub configured (10.22.0.2)"
}

do_clients() {
  local id
  for id in "$CT_HOMEPC" "$CT_IOT" "$CT_GUEST" "$CT_OT" "$CT_CAM" "$CT_LABPC" "$CT_ADMIN"; do
    guest_exists_ct "$id" || { warn "CT $id missing"; continue; }
    _c() { ct_push "$id" "$KIT_DIR/configs/clients/setup-client.sh" /root/setup-client.sh 0755 && ct_exec "$id" /root/setup-client.sh; }
    ct_with_internet "$id" _c && ok "client $id tools installed"
  done
  # admin CT: lab SSH key so you can jump through it to the VLAN 99 GUIs
  ct_exec "$CT_ADMIN" mkdir -p /root/.ssh
  ct_push "$CT_ADMIN" "$LAB_KEY" /root/.ssh/id_rsa 0600
  ok "admin CT ($IP_ADMIN on VLAN 99, $ADMIN_SETUP_IP on $BR_JUMP) ready"
}

case "$what" in
  isp) do_isp;; olt) do_olt;; clients) do_clients;;
  all) do_isp; do_olt; do_clients;;
  *) echo "usage: $0 [isp|olt|clients|all]"; exit 2;;
esac
