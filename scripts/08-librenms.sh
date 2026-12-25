#!/usr/bin/env bash
# LibreNMS on CT 9632 (scenario monitoring-librenms). Idempotent.
#   08-librenms.sh           create the CT if needed, install, SNMP, add devices
#   08-librenms.sh ensure    same, but if the CT does not exist, exit 0 (used by finish)
# Secrets stay in /var/lib/isp-lab/secrets.env. This script does not print them.
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve; ensure_secrets
mkdir -p "$RENDER_DIR"; chmod 700 "$RENDER_DIR" "$STATE_DIR"
MODE="${1:-install}"
[ "$MODE" = install ] || [ "$MODE" = ensure ] || die "usage: $0 [install|ensure]"
if [ "$MODE" = ensure ] && ! guest_exists_ct "$CT_LIBRENMS"; then
  log "LibreNMS CT $CT_LIBRENMS is not installed (bash ./scripts/all-in-one.sh librenms)"
  exit 0
fi
[ "${CHECK_ONLY:-0}" = 1 ] && { log "CHECK ONLY: would install/reconcile LibreNMS CT $CT_LIBRENMS"; exit 0; }

PROBLEMS=0
note_fail() { warn "$*"; PROBLEMS=$((PROBLEMS + 1)); }
MT="admin@$MT_SETUP_IP"
VY="vyos@$VYOS_SETUP_IP"

redact_file() {
  sed -e "s/${SNMP_RO}/<hidden>/g" -e "s/${SNMP_V3_AUTH}/<hidden>/g" -e "s/${SNMP_V3_PRIV}/<hidden>/g" \
      -e "s#${LIBRENMS_API_TOKEN:-}#<hidden>#g" -e "s/${LIBRENMS_ADMIN_PASS}/<hidden>/g" "$1" 2>/dev/null | tr '\n' ' ' | cut -c1-220
}

create_ct_if_needed() {
  local id="$CT_LIBRENMS" tpl
  tpl="$(cat "$STATE_DIR/ct-template" 2>/dev/null || true)"
  [ -n "$tpl" ] || die "No CT template recorded. Run bash ./scripts/02-download-images.sh first."
  if ! guest_exists_ct "$id"; then
    log "Creating CT $id lab-librenms"
    pct create "$id" "$tpl" --hostname lab-librenms --cores 2 --memory 2048 --swap 256 \
      --rootfs "$STORAGE:16" --unprivileged 1 --features nesting=1,keyctl=1 --onboot 0 --tags isp-lab \
      --nameserver "$SVC_GW" --searchdomain lab.local --ssh-public-keys "$LAB_KEY.pub" --password "$CT_ROOT_PASS" \
      --net0 "name=eth0,bridge=$BR_SVC,tag=60,ip=${IP_LIBRENMS}/24,gw=$SVC_GW,hwaddr=$(mac_for "$id" 0),firewall=0" \
      --net1 "name=eth1,bridge=$BR_JUMP,ip=${IP_LIBRENMS_SETUP}/24,hwaddr=$(mac_for "$id" 1),firewall=0"
    ok "CT $id created (2 GB RAM, 16 GB disk, VLAN 60 + labjump)"
  else
    ok "CT $id already exists"
  fi
  if ! pct config "$id" | grep -q '^net1:'; then
    log "Adding labjump NIC (net1) on $IP_LIBRENMS_SETUP"
    ct_running "$id" && pct stop "$id"
    pct set "$id" --net1 "name=eth1,bridge=$BR_JUMP,ip=${IP_LIBRENMS_SETUP}/24,hwaddr=$(mac_for "$id" 1),firewall=0"
  fi
  ct_running "$id" || pct start "$id"
}

push_admin_env() {
  umask 077
  local f="$RENDER_DIR/librenms-admin.env"
  printf 'SNMP_RO=%s\nLIBRENMS_ADMIN_USER=%s\nLIBRENMS_ADMIN_PASS=%s\n' \
    "$SNMP_RO" "$LIBRENMS_ADMIN_USER" "$LIBRENMS_ADMIN_PASS" > "$f"
  ct_push "$CT_LIBRENMS" "$f" /root/librenms-admin.env 0600
  rm -f "$f"
}

install_app() {
  ct_push "$CT_LIBRENMS" "$KIT_DIR/configs/clients/setup-docker-app.sh" /root/setup-docker-app.sh 0755
  push_admin_env
  if ct_exec "$CT_LIBRENMS" /root/setup-docker-app.sh librenms; then
    ok "LibreNMS docker compose is up"
    return 0
  fi
  warn "Install on VLAN 60 did not finish (no route to the internet yet?). Retrying through labinet."
  push_admin_env
  _l() { ct_exec "$CT_LIBRENMS" /root/setup-docker-app.sh librenms; }
  ct_with_internet "$CT_LIBRENMS" _l
}

save_token() {
  local tok
  if [ -n "${LIBRENMS_API_TOKEN:-}" ]; then return 0; fi
  tok="$(pct exec "$CT_LIBRENMS" -- cat /root/librenms-api.token 2>/dev/null | tr -d '\r\n' || true)"
  if [ -z "$tok" ]; then note_fail "LibreNMS API token file is missing in the CT"; return 0; fi
  [ -s "$SECRETS" ] && [ -n "$(tail -c1 "$SECRETS")" ] && echo >> "$SECRETS"
  printf 'LIBRENMS_API_TOKEN=%s\n' "$tok" >> "$SECRETS"
  LIBRENMS_API_TOKEN="$tok"
  unset tok
  ok "API token stored in $SECRETS (not printed)"
}

pf_snmp() { # ip role apply_filter
  local ip="$1" role="$2" filt="$3" f out
  if ! ssh_lab "root@$ip" true 2>/dev/null; then
    note_fail "pfSense $ip: no SSH (console menu 14, then re-run). SNMP not set there."
    return 0
  fi
  umask 077
  f="$RENDER_DIR/kit-snmp.env"
  printf 'SNMP_RO=%s\nROLE=%s\nAPPLY_FILTER=%s\n' "$SNMP_RO" "$role" "$filt" > "$f"
  ssh_lab "root@$ip" "cat > /tmp/kit-snmp.env && chmod 600 /tmp/kit-snmp.env" < "$f"
  ssh_lab "root@$ip" "cat > /tmp/kit-snmp.php" < "$KIT_DIR/configs/pfsense/kit-snmp.php"
  rm -f "$f"
  out="$(ssh_lab "root@$ip" "php /tmp/kit-snmp.php apply" 2>&1)" || { note_fail "pfSense $ip SNMP apply failed"; return 0; }
  printf '%s\n' "$out" | sed -n 's/^changed=/pfSense '"$ip"' SNMP: /p' | while read -r line; do ok "$line"; done
  printf '%s\n' "$out" | grep -q '^changed=' || note_fail "pfSense $ip: kit-snmp.php did not report a result"
}

mt_snmp() {
  local f="$RENDER_DIR/snmp-lab.rsc"
  if ! ssh_lab "$MT" true 2>/dev/null; then note_fail "MikroTik SSH failed; SNMP not set"; return 0; fi
  umask 077
  cat > "$f" <<EOF
/snmp set enabled=yes
:if ([:len [/snmp community find where name="${SNMP_RO}"]] = 0) do={ /snmp community add name="${SNMP_RO}" addresses=10.60.0.32/32,10.60.0.40/32 security=none read-access=yes comment="LAB v2c" }
:if ([:len [/snmp community find where name="${SNMP_V3_USER}"]] = 0) do={ /snmp community add name="${SNMP_V3_USER}" addresses=10.60.0.32/32 security=private authentication-protocol=SHA1 encryption-protocol=AES authentication-password="${SNMP_V3_AUTH}" encryption-password="${SNMP_V3_PRIV}" read-access=yes comment="LAB v3" }
EOF
  scp -O "${SSH_OPTS[@]}" "$f" "$MT:snmp-lab.rsc" >/dev/null || { note_fail "could not copy SNMP script to the MikroTik"; rm -f "$f"; return 0; }
  rm -f "$f"
  if ssh_lab "$MT" '/import file-name=snmp-lab.rsc' >/tmp/mt-snmp.out 2>&1; then
    ok "MikroTik SNMP v2c + v3 enabled for $IP_LIBRENMS"
  else
    note_fail "MikroTik SNMP import reported an error (v2c may still be set). Re-run this command."
  fi
  ssh_lab "$MT" ':do { /file remove snmp-lab.rsc } on-error={}' >/dev/null 2>&1 || true
  rm -f /tmp/mt-snmp.out
}

vyos_snmp() {
  local f="$RENDER_DIR/vyos-snmp.vbash" logf="$STATE_DIR/vyos-snmp.log"
  if ! ssh_lab "$VY" true 2>/dev/null; then note_fail "VyOS SSH failed; SNMP not set"; return 0; fi
  umask 077
  cat > "$f" <<EOF
#!/bin/vbash
source /opt/vyatta/etc/functions/script-template
configure
set service snmp community '${SNMP_RO}' authorization 'ro'
set service snmp community '${SNMP_RO}' client '10.60.0.32'
set service snmp community '${SNMP_RO}' client '172.31.254.32'
commit
save
exit
configure
set service snmp v3 user '${SNMP_V3_USER}' auth plaintext-password '${SNMP_V3_AUTH}'
set service snmp v3 user '${SNMP_V3_USER}' auth type 'sha'
set service snmp v3 user '${SNMP_V3_USER}' privacy plaintext-password '${SNMP_V3_PRIV}'
set service snmp v3 user '${SNMP_V3_USER}' privacy type 'aes'
set service snmp v3 user '${SNMP_V3_USER}' mode 'ro'
if ! commit; then
  echo V3_FAILED
  discard
  exit
fi
save
exit
EOF
  scp "${SSH_OPTS[@]}" "$f" "$VY:/tmp/lab-snmp.vbash" >/dev/null || { note_fail "could not copy the VyOS SNMP script"; rm -f "$f"; return 0; }
  rm -f "$f"
  ssh_lab "$VY" "sudo vbash /tmp/lab-snmp.vbash; sudo rm -f /tmp/lab-snmp.vbash" > "$logf" 2>&1 || true
  sed -i -e "s/${SNMP_RO}/<hidden>/g" -e "s/${SNMP_V3_AUTH}/<hidden>/g" -e "s/${SNMP_V3_PRIV}/<hidden>/g" "$logf" 2>/dev/null || true
  if grep -q V3_FAILED "$logf"; then note_fail "VyOS SNMPv3 was not accepted (v2c community was still committed). See $logf"
  elif grep -qiE 'failed|invalid' "$logf"; then note_fail "VyOS SNMP commit had an error. See $logf (secrets removed)"
  else ok "VyOS SNMP v2c + v3 committed"; fi
}

linux_env_push() { # id
  umask 077
  local f="$RENDER_DIR/snmp.env"
  printf 'SNMP_RO=%s\nSNMP_V3_USER=%s\nSNMP_V3_AUTH=%s\nSNMP_V3_PRIV=%s\n' \
    "$SNMP_RO" "$SNMP_V3_USER" "$SNMP_V3_AUTH" "$SNMP_V3_PRIV" > "$f"
  ct_push "$1" "$f" /root/snmp.env 0600
  ct_push "$1" "$KIT_DIR/configs/snmp/linux-snmp.sh" /root/linux-snmp.sh 0755
  rm -f "$f"
}

linux_ct() { # id listen-ip allow-ips...
  local id="$1" listen="$2"
  shift 2
  local -a allow=("$@")
  guest_exists_ct "$id" || return 0
  ct_running "$id" || pct start "$id"
  linux_env_push "$id"
  if ct_exec "$id" /root/linux-snmp.sh "$listen" "${allow[@]}"; then ok "snmpd on CT $id ($listen)"; return 0; fi
  warn "CT $id: snmpd install failed on its normal network; retrying via labinet"
  linux_env_push "$id"
  _s() { ct_exec "$id" /root/linux-snmp.sh "$listen" "${allow[@]}"; }
  if ct_with_internet "$id" _s; then ok "snmpd on CT $id ($listen)"; else note_fail "snmpd failed on CT $id"; fi
}

host_snmp() {
  umask 077
  printf 'SNMP_RO=%s\nSNMP_V3_USER=%s\nSNMP_V3_AUTH=%s\nSNMP_V3_PRIV=%s\n' \
    "$SNMP_RO" "$SNMP_V3_USER" "$SNMP_V3_AUTH" "$SNMP_V3_PRIV" > /root/snmp.env
  chmod 600 /root/snmp.env
  if bash "$KIT_DIR/configs/snmp/linux-snmp.sh" "${JUMP_CIDR%/*}" "$IP_LIBRENMS_SETUP"; then
    ok "host snmpd listens on ${JUMP_CIDR%/*} for $IP_LIBRENMS_SETUP only"
  else
    note_fail "host snmpd was not configured"
  fi
}

add_one() { # hostname display version(v2c|v3)
  local host="$1" name="$2" ver="$3" code data
  [ -n "${LIBRENMS_API_TOKEN:-}" ] || return 0
  code="$(curl -sS -o /tmp/lnms-one -w '%{http_code}' --max-time 20 \
    -H "Authorization: Bearer ${LIBRENMS_API_TOKEN}" \
    "http://${IP_LIBRENMS_SETUP}:${LIBRENMS_WEB_PORT}/api/v0/devices/${host}" || true)"
  if [ "$code" = 200 ]; then ok "$name ($host) already in LibreNMS"; rm -f /tmp/lnms-one; return 0; fi
  if [ "$ver" = v3 ]; then
    data="$(SNMP_V3_USER="$SNMP_V3_USER" SNMP_V3_AUTH="$SNMP_V3_AUTH" SNMP_V3_PRIV="$SNMP_V3_PRIV" \
      python3 -c 'import json,os,sys; print(json.dumps({"hostname":sys.argv[1],"display":sys.argv[2],"version":"v3","authlevel":"authPriv","authname":os.environ["SNMP_V3_USER"],"authpass":os.environ["SNMP_V3_AUTH"],"authalgo":"SHA","cryptopass":os.environ["SNMP_V3_PRIV"],"cryptoalgo":"AES"}))' "$host" "$name")"
  else
    data="$(SNMP_RO="$SNMP_RO" python3 -c 'import json,os,sys; print(json.dumps({"hostname":sys.argv[1],"display":sys.argv[2],"version":"v2c","community":os.environ["SNMP_RO"]}))' "$host" "$name")"
  fi
  code="$(curl -sS -o /tmp/lnms-one -w '%{http_code}' --max-time 60 -X POST \
    -H "Authorization: Bearer ${LIBRENMS_API_TOKEN}" -H 'Content-Type: application/json' \
    --data "$data" "http://${IP_LIBRENMS_SETUP}:${LIBRENMS_WEB_PORT}/api/v0/devices" || true)"
  if [ "$code" = 200 ] || [ "$code" = 201 ]; then ok "added $name ($host) to LibreNMS ($ver)"
  elif [ "$ver" = v3 ]; then
    rm -f /tmp/lnms-one
    unset data
    add_one "$host" "$name" v2c
    return 0
  else note_fail "LibreNMS did not add $name ($host): HTTP ${code:-none} $(redact_file /tmp/lnms-one)"; fi
  rm -f /tmp/lnms-one
  unset data
}

print_how() {
  cat <<EOF

LibreNMS web UI, from the Windows PC 192.168.100.3. In PowerShell, keep this window open:
  ssh -L ${LIBRENMS_WEB_PORT}:${IP_LIBRENMS_SETUP}:${LIBRENMS_WEB_PORT} root@192.168.100.2
Then open http://localhost:${LIBRENMS_WEB_PORT}
Username: ${LIBRENMS_ADMIN_USER}
Password: LIBRENMS_ADMIN_PASS in /var/lib/isp-lab/secrets.env (not printed here).

pfSense CE speaks SNMPv2c only (its SNMP service has no v3). MikroTik, VyOS, the Proxmox host and the Linux service CTs also have SNMPv3 user ${SNMP_V3_USER}. Passphrases are SNMP_V3_AUTH and SNMP_V3_PRIV in the same file.
One GUI step is left: Alerts > Alert Rules, enable Devices up/down, Port status up/down, and port utilisation over 90%.
EOF
}

create_ct_if_needed
install_app || note_fail "LibreNMS install did not finish"
save_token

log "SNMP on the lab devices (community and v3 passphrases stay in $SECRETS)"
pf_snmp "$PF_MAIN_SETUP_IP" edge yes
pf_snmp "$PF_BKP_SETUP_IP" edge no
ssh_lab "root@$PF_MAIN_SETUP_IP" '/etc/rc.filter_synchronize' >/dev/null 2>&1 || true
if guest_exists_vm "$VM_PF_HOME" && ssh_lab "root@$PF_HOME_SETUP_IP" true 2>/dev/null; then
  pf_snmp "$PF_HOME_SETUP_IP" home no
else
  note_fail "home pfSense SSH not available; SNMP rule W0 was not applied there"
fi
mt_snmp
vyos_snmp
host_snmp
for pair in "$CT_RADIUS:$IP_RADIUS" "$CT_GENIEACS:$IP_GENIEACS" "$CT_PANEL:$IP_PANEL" \
            "$CT_SMOKEPING:$IP_SMOKEPING" "$CT_KUMA:$IP_KUMA" "$CT_CLOUDFLARED:$IP_CLOUDFLARED"; do
  linux_ct "${pair%%:*}" "${pair##*:}" "$IP_LIBRENMS"
done
linux_ct "$CT_OLT" "$OLT_IP" "$IP_LIBRENMS"

if [ -n "${LIBRENMS_API_TOKEN:-}" ]; then
  add_one "$MT_UPLINK_IP" "lab-mt-bng" v3
  add_one "10.60.0.2" "pfSense MAIN" v2c
  add_one "10.60.0.3" "pfSense BACKUP" v2c
  add_one "$HOME_UPLINK_IP" "pfSense home" v2c
  add_one "$LAB_WAN1_IP" "VyOS ER7206" v3
  add_one "$OLT_IP" "lab-olt" v2c
  add_one "${JUMP_CIDR%/*}" "proxmox host" v3
  for pair in "$CT_RADIUS:$IP_RADIUS:lab-radius" "$CT_GENIEACS:$IP_GENIEACS:lab-genieacs" \
              "$CT_PANEL:$IP_PANEL:lab-isp-panel" "$CT_SMOKEPING:$IP_SMOKEPING:lab-smokeping" \
              "$CT_KUMA:$IP_KUMA:lab-kuma" "$CT_CLOUDFLARED:$IP_CLOUDFLARED:lab-cloudflared"; do
    IFS=: read -r id ip name <<< "$pair"
    guest_exists_ct "$id" || continue
    add_one "$ip" "$name" v3
  done
else
  note_fail "skipping device add: no API token"
fi

print_how
if [ "$PROBLEMS" = 0 ]; then ok "LibreNMS step finished"; exit 0; fi
warn "$PROBLEMS item(s) still need a re-run of: bash ./scripts/all-in-one.sh librenms"
[ "$MODE" = ensure ] && exit 0
exit 1
