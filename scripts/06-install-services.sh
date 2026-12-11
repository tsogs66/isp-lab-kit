#!/usr/bin/env bash
# Step 6: install the Proxmox-hosted services into their CTs (VLAN 60). Safe to run again.
#   06-install-services.sh [radius|genieacs|panel|smokeping|kuma|cloudflared|librenms|all]
# Packages are installed through the host NAT (ct_with_internet), so this works even before
# pfSense is built. Afterwards each CT is back on VLAN 60 with its production IP.
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve; ensure_secrets
mkdir -p "$RENDER_DIR"; chmod 700 "$RENDER_DIR"
C="$KIT_DIR/configs"

inst_radius() {
  render "$C/freeradius/clients.conf.tpl" "$RENDER_DIR/clients-lab.conf"
  render "$C/freeradius/authorize.tpl"    "$RENDER_DIR/authorize-lab"
  _r() { ct_push "$CT_RADIUS" "$RENDER_DIR/clients-lab.conf" /root/clients-lab.conf 0600
         ct_push "$CT_RADIUS" "$RENDER_DIR/authorize-lab" /root/authorize-lab 0600
         ct_push "$CT_RADIUS" "$C/freeradius/setup-radius.sh" /root/setup-radius.sh 0755
         ct_exec "$CT_RADIUS" /root/setup-radius.sh; }
  ct_with_internet "$CT_RADIUS" _r
}
inst_genieacs() {
  _g() { ct_push "$CT_GENIEACS" "$C/genieacs/genieacs.env.tpl" /root/genieacs.env 0600
         ct_push "$CT_GENIEACS" "$C/genieacs/nftables.conf" /root/nftables-acs.conf 0644
         ct_push "$CT_GENIEACS" "$C/genieacs/setup-genieacs.sh" /root/setup-genieacs.sh 0755
         ct_exec "$CT_GENIEACS" /root/setup-genieacs.sh "$GENIEACS_VERSION"; }
  ct_with_internet "$CT_GENIEACS" _g
}
inst_panel() {
  printf '%s\n' "$PANEL_API_PASS" > "$RENDER_DIR/api.pass"
  _p() { local f; for f in panel_stub.py test-routeros-api.py test-paths.sh setup-panel.sh; do
           ct_push "$CT_PANEL" "$C/isp-panel/$f" "/root/$f" 0755; done
         ct_push "$CT_PANEL" "$RENDER_DIR/api.pass" /root/api.pass 0600
         ct_exec "$CT_PANEL" /root/setup-panel.sh; }
  ct_with_internet "$CT_PANEL" _p
}
inst_smokeping() {
  _s() { ct_push "$CT_SMOKEPING" "$C/smokeping/Targets" /root/Targets 0644
         ct_push "$CT_SMOKEPING" "$C/smokeping/setup-smokeping.sh" /root/setup-smokeping.sh 0755
         ct_exec "$CT_SMOKEPING" /root/setup-smokeping.sh; }
  ct_with_internet "$CT_SMOKEPING" _s
}
inst_kuma() {
  _k() { ct_push "$CT_KUMA" "$C/clients/setup-docker-app.sh" /root/setup-docker-app.sh 0755
         ct_exec "$CT_KUMA" /root/setup-docker-app.sh kuma "$UPTIME_KUMA_TAG"; }
  ct_with_internet "$CT_KUMA" _k
}
inst_librenms() {
  _l() { ct_push "$CT_LIBRENMS" "$C/clients/setup-docker-app.sh" /root/setup-docker-app.sh 0755
         ct_exec "$CT_LIBRENMS" /root/setup-docker-app.sh librenms; }
  ct_with_internet "$CT_LIBRENMS" _l
}
inst_cloudflared() {
  _c() { ct_push "$CT_CLOUDFLARED" "$C/cloudflared/setup-cloudflared.sh" /root/setup-cloudflared.sh 0755
         ct_exec "$CT_CLOUDFLARED" /root/setup-cloudflared.sh; }
  ct_with_internet "$CT_CLOUDFLARED" _c
}

what="${1:-all}"
if [ "$what" = all ]; then list="$SERVICES"; else list="$what"; fi
for s in $list; do
  id="$(svc_ct "$s")"; [ -n "$id" ] || die "unknown service $s"
  guest_exists_ct "$id" || { warn "CT $id for $s missing (04-create-cts.sh)"; continue; }
  log "Installing $s in CT $id"
  if "inst_$s"; then ok "$s installed"; else warn "$s install failed - see the output above"; fi
done
