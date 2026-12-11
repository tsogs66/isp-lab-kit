#!/usr/bin/env bash
# Start / stop / status / destroy the whole lab in the right order.
#   lab-ctl.sh start | stop | status | destroy (asks for confirmation; only removes guests named lab-*)
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve
START_ORDER_CT_FIRST() { local n; for n in 1 2 3 4 5; do echo $((CT_ISP_BASE+n)); done; }
case "${1:-status}" in
  start)
    bash "$KIT_DIR/scripts/01-host-network.sh" up
    for id in $(START_ORDER_CT_FIRST); do guest_exists_ct "$id" && { ct_running "$id" || pct start "$id"; }; done
    for id in "$VM_PF_MAIN" "$VM_PF_BKP"; do guest_exists_vm "$id" && qm start "$id" 2>/dev/null; done
    log "waiting 60 s for the edge pair"; sleep 60
    # LibreQoS (if installed) before the MikroTik, so an inline ether1 has its bridge peer up.
    guest_exists_vm "$VM_LQOS" && qm start "$VM_LQOS" 2>/dev/null
    for id in "$VM_MT" "$VM_PF_HOME" "$VM_VYOS"; do guest_exists_vm "$id" && qm start "$id" 2>/dev/null; done
    for id in $(ALL_CTS) $CT_LIBRENMS; do guest_exists_ct "$id" && { ct_running "$id" || pct start "$id"; }; done
    guest_exists_vm "$VM_SUBSIM" && qm start "$VM_SUBSIM" 2>/dev/null
    ok "lab started";;
  stop)
    for id in $(ALL_CTS) $CT_LIBRENMS; do guest_exists_ct "$id" && ct_running "$id" && pct shutdown "$id" --timeout 30 --forceStop 1; done
    for id in $(ALL_VMS); do guest_exists_vm "$id" && qm shutdown "$id" --timeout 60 --forceStop 1 2>/dev/null; done
    guest_exists_vm "$VM_LQOS" && qm shutdown "$VM_LQOS" --timeout 60 --forceStop 1 2>/dev/null
    ok "lab stopped";;
  status)
    printf '%-6s %-4s %-18s %s\n' ID TYPE NAME STATUS
    for id in $(ALL_VMS) $VM_LQOS; do guest_exists_vm "$id" && printf '%-6s %-4s %-18s %s\n' "$id" VM "$(qm config "$id" | awk '/^name:/{print $2}')" "$(qm status "$id" | awk '{print $2}')"; done
    for id in $(ALL_CTS) $CT_LIBRENMS; do guest_exists_ct "$id" && printf '%-6s %-4s %-18s %s\n' "$id" CT "$(pct config "$id" | awk '/^hostname:/{print $2}')" "$(pct status "$id" | awk '{print $2}')"; done;;
  destroy)
    read -r -p "This deletes every lab-* guest (IDs from lab.conf) and their disks. Type DESTROY: " a
    [ "$a" = DESTROY ] || die "cancelled"
    for id in $(ALL_CTS) $CT_LIBRENMS; do guest_exists_ct "$id" || continue
      n="$(pct config "$id" | awk '/^hostname:/{print $2}')"; [[ "$n" == lab-* ]] || { warn "skip $id ($n): not a lab guest"; continue; }
      pct stop "$id" >/dev/null 2>&1; pct destroy "$id" --purge 1 && ok "CT $id $n removed"; done
    for id in $(ALL_VMS) $VM_LQOS; do guest_exists_vm "$id" || continue
      n="$(qm config "$id" | awk '/^name:/{print $2}')"; [[ "$n" == lab-* ]] || { warn "skip $id ($n): not a lab guest"; continue; }
      qm stop "$id" >/dev/null 2>&1; qm destroy "$id" --purge 1 && ok "VM $id $n removed"; done
    bash "$KIT_DIR/scripts/01-host-network.sh" down
    bash "$KIT_DIR/scripts/01-host-network.sh" unpersist;;
  *) echo "usage: $0 start|stop|status|destroy"; exit 2;;
esac
