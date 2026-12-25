#!/usr/bin/env bash
# =====================================================================
#  Failover test runner (runs on the Proxmox host while the whole lab is up)
#
#  failover-test.sh --list                 list scenarios
#  failover-test.sh                        run every scenario
#  failover-test.sh isp1_down swa_down     run only these
#  failover-test.sh --check                only check that all probes work (no failures injected)
#
#  For every scenario: start continuous probes -> wait T_PRE -> inject the failure ->
#  hold T_HOLD -> restore -> wait T_POST -> measure the longest outage per probe ->
#  PASS/FAIL against the limit. Report: $STATE_DIR/reports/<time>/report.md and .csv
#
#  Probes (0.2 s pings to PROBE_IP, plus HTTP and session counters):
#   home  lab-home-pc  VLAN 40 -> home pfSense -> TR_HOME -> GW_HOME (ISP4 first)
#   lab   lab-lab-pc   VLAN 50 -> VyOS -> TR_LAB1 -> GW_LAB (ISP5 first)
#   svc   lab-isp-panel VLAN 60 -> edge -> GW_HOME
#   sub   Linux PPPoE subscriber (subsim ppp0) -> MikroTik -> TR_MT -> GW_SUBS (ISP1-3)
#         Short pings that re-resolve ppp0 each time (configs/subsim/ppp-probe.sh). A single
#         long `ping -I ppp0` stays bound to the old interface after pppd recreates it.
#   web   lab-lab-pc -> http://10.60.0.40/ (internal routed path through the edge)
#   sess  PPPoE sessions on the MikroTik (/ppp active) and BNG Blaster established sessions
# =====================================================================
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve; ensure_secrets

MT="admin@$MT_SETUP_IP"
SUB="$SUBSIM_USER@$SUBSIM_SETUP_IP"
TS="$(date +%Y%m%d-%H%M%S)"
REPORT_DIR="$STATE_DIR/reports/$TS"

declare -A DESC LIMIT POST SESS GAP
add() { DESC[$1]="$2"; LIMIT[$1]="$3"; SESS[$1]="$4"; POST[$1]="${5:-$T_POST}"; GAP[$1]="${6:-0}"; ORDER+=("$1"); }
ORDER=()
#   name              description                                                              limit(s)          sessions  post  known-gap
add isp1_down        "ISP1 upstream dies (modem LAN stays up). GW_SUBS loses its biggest member"  "$MAX_OUT_ISP"    stable
add isp4_down        "ISP4 upstream dies. GW_HOME tier 1 lost: home and services move to tier 2"   "$MAX_OUT_ISP"    stable
add isp5_down        "ISP5 upstream dies. GW_LAB tier 1 lost: lab moves to tier 2"                 "$MAX_OUT_ISP"    stable
add all_but_isp5     "ISP1-ISP4 upstream die together. Everything must leave via ISP5"            "$MAX_OUT_ISP"    stable
add main_killed      "pfSense MAIN powered off hard. CARP -> BACKUP, pfsync keeps states"         "$MAX_OUT_CARP"   stable    200
add lagg_member_down "MAIN SFP1 (C13, lagg0 primary) unplugged. lagg0 fails over to SFP2"         "$MAX_OUT_LAGG"   stable
add swa_down         "SW-A loses power: every port on SW-A down, incl. ISL and Proxmox nic0"      "$MAX_OUT_SWITCH" stable    "" 1  # lab WAN1 is on SW-A: same known gap as lab_wan1_down
add isl_member_down  "One ISL member (C17) unplugged. LACP keeps the other"                       "$MAX_OUT_ISL"    stable
add isl_down         "Both ISL cables (C17+C18) unplugged. Switches split; all actives on SW-A"   "$MAX_OUT_ISL"    stable
add mikrotik_reboot  "MikroTik BNG hard reset. Sessions drop and must come back"                  "$MAX_MT_RECOVER" recover   "$MAX_MT_RECOVER"
add lab_wan1_down    "ER7206 WAN1 (C31) unplugged. Lab router fails over to WAN2"                 "$MAX_OUT_SWITCH" none      "" 1
add radius_down      "FreeRADIUS container stopped. Existing sessions must stay up"              "$MAX_OUT_LAGG"   stable
add genieacs_down    "GenieACS container stopped. Subscribers must not notice"                   "$MAX_OUT_LAGG"   stable

# ---------- failure injection / restore ----------
STOPPED=()
isp() { ct_exec $((CT_ISP_BASE+$1)) /usr/local/sbin/isp-ctl "$2" >/dev/null; }
host_links() { local st="$1"; shift; local l; for l in "$@"; do ip link set "$l" "$st"; done; }
swa_ports() { vm_nics_on_bridge "$BR_SWA"; }

inject() {
  case "$1" in
    isp1_down) isp 1 down;; isp4_down) isp 4 down;; isp5_down) isp 5 down;;
    all_but_isp5) isp 1 down; isp 2 down; isp 3 down; isp 4 down;;
    main_killed) qm stop "$VM_PF_MAIN" --skiplock 1 >/dev/null; STOPPED+=("vm:$VM_PF_MAIN");;
    lagg_member_down) vm_link "$VM_PF_MAIN" 7 down;;
    swa_down) while read -r id idx; do vm_link "$id" "$idx" down; done < <(swa_ports)
              host_links down isl1a isl2a svca1;;
    isl_member_down) host_links down isl1a;;
    isl_down) host_links down isl1a isl2a;;
    mikrotik_reboot) qm reset "$VM_MT" >/dev/null;;
    lab_wan1_down) vm_link "$VM_VYOS" 0 down;;
    radius_down) pct stop "$CT_RADIUS" >/dev/null; STOPPED+=("ct:$CT_RADIUS");;
    genieacs_down) pct stop "$CT_GENIEACS" >/dev/null; STOPPED+=("ct:$CT_GENIEACS");;
  esac
}
restore() {
  case "$1" in
    isp1_down) isp 1 up;; isp4_down) isp 4 up;; isp5_down) isp 5 up;;
    all_but_isp5) isp 1 up; isp 2 up; isp 3 up; isp 4 up;;
    main_killed) qm start "$VM_PF_MAIN" >/dev/null;;
    lagg_member_down) vm_link "$VM_PF_MAIN" 7 up;;
    swa_down) while read -r id idx; do vm_link "$id" "$idx" up; done < <(swa_ports)
              host_links up isl1a isl2a svca1;;
    isl_member_down) host_links up isl1a;;
    isl_down) host_links up isl1a isl2a;;
    mikrotik_reboot) :;;
    lab_wan1_down) vm_link "$VM_VYOS" 0 up;;
    radius_down) pct start "$CT_RADIUS" >/dev/null;;
    genieacs_down) pct start "$CT_GENIEACS" >/dev/null;;
  esac
}
restore_everything() { # safety net on exit / Ctrl-C
  local n id idx g
  for n in 1 2 3 4 5; do isp "$n" up 2>/dev/null || true; done
  host_links up isl1a isl2a svca1 svcb1 2>/dev/null || true
  for id in $(ALL_VMS); do
    guest_exists_vm "$id" || continue
    for idx in $(qm config "$id" | awk -F: '/^net[0-9]+:.*link_down=1/{sub("net","",$1); print $1}'); do vm_link "$id" "$idx" up; done
  done
  for g in "${STOPPED[@]}"; do
    case "$g" in vm:*) qm status "${g#vm:}" | grep -q running || qm start "${g#vm:}";;
                 ct:*) ct_running "${g#ct:}" || pct start "${g#ct:}";; esac
  done
}
trap 'echo; warn "interrupted: restoring the lab"; restore_everything; exit 130' INT TERM

# ---------- probes ----------
PIDS=()
sub_ip() { ssh_lab "$SUB" "cat /run/lab-ppp.ip 2>/dev/null"; }
start_probes() { # dir duration
  local d="$1" dur="$2" sip
  PIDS=()
  ( pct exec "$CT_HOMEPC" -- ping -n -i "$PING_INTERVAL" -w "$dur" "$PROBE_IP" > "$d/home.ping" 2>&1 ) & PIDS+=($!)
  ( pct exec "$CT_LABPC"  -- ping -n -i "$PING_INTERVAL" -w "$dur" "$PROBE_IP" > "$d/lab.ping" 2>&1 ) & PIDS+=($!)
  ( pct exec "$CT_PANEL"  -- ping -n -i "$PING_INTERVAL" -w "$dur" "$PROBE_IP" > "$d/svc.ping" 2>&1 ) & PIDS+=($!)
  sip="$(sub_ip)"
  if [ -n "$sip" ]; then
    # Re-resolve ppp0 every slot. One long ping -I ppp0 stays on the dead ifindex after a
    # MikroTik reboot recreates ppp0, so the probe looks "still down" after sessions recover.
    ( ssh_lab "$SUB" bash -s -- "$dur" "$PING_INTERVAL" "$PROBE_IP" < "$KIT_DIR/configs/subsim/ppp-probe.sh" > "$d/sub.ping" 2>&1 ) & PIDS+=($!)
  else echo "no ppp0 address" > "$d/sub.ping"; fi
  ( pct exec "$CT_LABPC" -- bash -c "end=\$((SECONDS+$dur)); while [ \$SECONDS -lt \$end ]; do t=\$(date +%s.%N); if curl -fs -o /dev/null -m 2 http://$IP_PANEL/; then echo \"\$t 1\"; else echo \"\$t 0\"; fi; sleep 0.5; done" > "$d/web.http" 2>&1 ) & PIDS+=($!)
  ( end=$((SECONDS+dur)); while [ $SECONDS -lt $end ]; do
      m="$(ssh_lab "$MT" ':put [/ppp active print count-only]' 2>/dev/null | tr -dc 0-9)"
      b="$(ssh_lab "$SUB" 'sudo /usr/local/sbin/bng count' 2>/dev/null | tr -dc 0-9)"
      echo "$(date +%s) ${m:-NA} ${b:-NA}"; sleep 2; done > "$d/sessions.log" ) & PIDS+=($!)
}
wait_probes() { local p; for p in "${PIDS[@]}"; do wait "$p" 2>/dev/null; done; }

# ping file -> "tx rx max_outage_s still_down"
ana_ping() {
  awk -v iv="$PING_INTERVAL" '
    /bytes from/ && match($0,/icmp_seq=[0-9]+/) { s=substr($0,RSTART+9,RLENGTH-9)+0; got[s]=1; if (s>mx) mx=s }
    /packets transmitted/ { tx=$1+0 }
    END { if (!tx) tx=mx; best=0; run=0; rx=0
          for (i=1;i<=tx;i++) { if (i in got) { run=0; rx++ } else { run++; if (run>best) best=run } }
          down = (tx>0 && !((tx) in got) && !((tx-1) in got)) ? 1 : 0
          printf "%d %d %.1f %d\n", tx, rx, best*iv, down }' "$1"
}
# http file -> "n ok max_gap_s still_down"
ana_http() {
  awk '{ n++; if ($2==1) { ok++; if (fail && last) { g=$1-last; if (g>best) best=g }; fail=0; last=$1 } else { fail=1; if (!last) last=$1 } }
       END { printf "%d %d %.1f %d\n", n, ok, best, fail }' "$1"
}
# sessions file + inject epoch -> "base min final recover_s"
ana_sess() {
  awk -v t0="$2" 'NR==1 { base=$2 } { if ($2!="NA") { v=$2+0; if (min=="" || v<min) min=v; fin=v
         if ($1>t0 && rec=="" && dropped && v>=base*0.95) rec=$1-t0; if ($1>t0 && v<base*0.95) dropped=1 } }
       END { if (rec=="") rec=(dropped?"never":"0"); printf "%s %s %s %s\n", base, min, fin, rec }' "$1"
}
egress() { # ctid -> ISPn seen as 2nd/3rd hop 192.168.1X.1
  local hop; hop="$(pct exec "$1" -- traceroute -n -q1 -w1 -m4 "$PROBE_IP" 2>/dev/null | grep -o '192\.168\.1[1-5]\.1' | head -1)"
  [ -n "$hop" ] && echo "ISP$(( ${hop:8:2} - 10 ))" || echo "?"
}

# ---------- preflight ----------
check_probes() {
  local bad=0 sip
  for p in "home:$CT_HOMEPC" "lab:$CT_LABPC" "svc:$CT_PANEL"; do
    if pct exec "${p##*:}" -- ping -c2 -W2 "$PROBE_IP" >/dev/null 2>&1; then ok "probe ${p%%:*} works"; else warn "probe ${p%%:*} (CT ${p##*:}) cannot ping $PROBE_IP"; bad=1; fi
  done
  sip="$(sub_ip)"
  if [ -n "$sip" ] && ssh_lab "$SUB" "ping -c2 -W2 -I ppp0 $PROBE_IP" >/dev/null 2>&1; then ok "probe sub works (ppp0 $sip)"
  else warn "probe sub: Linux PPPoE client has no working ppp0 (subsim: sudo systemctl start lab-pppoe)"; bad=1; fi
  pct exec "$CT_LABPC" -- curl -fs -m3 -o /dev/null "http://$IP_PANEL/" && ok "probe web works" || { warn "probe web: lab-pc cannot open http://$IP_PANEL/"; bad=1; }
  m="$(ssh_lab "$MT" ':put [/ppp active print count-only]' 2>/dev/null | tr -dc 0-9)"
  [ -n "$m" ] && ok "MikroTik reachable, $m PPPoE sessions" || { warn "cannot read /ppp active over SSH ($MT)"; bad=1; }
  printf '  egress now: home=%s lab=%s\n' "$(egress "$CT_HOMEPC")" "$(egress "$CT_LABPC")"
  return $bad
}

run_one() {
  local sc="$1"; local d="$REPORT_DIR/$sc" post="${POST[$sc]}" dur t0 e1 e2 res="PASS" p
  mkdir -p "$d"; dur=$((T_PRE + T_HOLD + post))
  log "=== $sc: ${DESC[$sc]}  (pre ${T_PRE}s, hold ${T_HOLD}s, post ${post}s)"
  e1="home=$(egress "$CT_HOMEPC") lab=$(egress "$CT_LABPC")"
  start_probes "$d" "$dur"
  sleep "$T_PRE"; t0=$(date +%s); inject "$sc"; log "failure injected"
  sleep $((T_HOLD/2)); e2="home=$(egress "$CT_HOMEPC") lab=$(egress "$CT_LABPC")"; sleep $((T_HOLD - T_HOLD/2))
  restore "$sc"; log "restored, watching recovery for ${post}s"
  wait_probes
  {
    echo "### $sc"; echo; echo "${DESC[$sc]}"; echo
    echo "Egress before: $e1 · during: $e2"; echo
    echo "| Probe | sent | ok | longest outage (s) | limit (s) | result |"; echo "|---|---|---|---|---|---|"
  } > "$d/section.md"
  for p in home lab svc sub; do
    read -r tx rx out down < <(ana_ping "$d/$p.ping")
    r=PASS
    if [ "$tx" = 0 ]; then r=NODATA
    elif [ "$down" = 1 ] || awk -v o="$out" -v l="${LIMIT[$sc]}" 'BEGIN{exit !(o>l)}'; then r=FAIL; fi
    [ "$r" = FAIL ] && [ "${GAP[$sc]}" = 1 ] && [ "$p" = lab ] && r="FAIL (known design gap)"
    [ "$r" = FAIL ] && res=FAIL; [ "$r" = NODATA ] && [ "$res" = PASS ] && res=INCOMPLETE
    echo "| $p | $tx | $rx | $out$([ "$down" = 1 ] && echo ' (still down)') | ${LIMIT[$sc]} | $r |" >> "$d/section.md"
    echo "$TS,$sc,$p,$tx,$rx,$out,$down,${LIMIT[$sc]},$r" >> "$REPORT_DIR/report.csv"
  done
  read -r n okc gap down < <(ana_http "$d/web.http")
  r=PASS; awk -v o="$gap" -v l="${LIMIT[$sc]}" 'BEGIN{exit !(o>l)}' && r=FAIL; [ "$down" = 1 ] && r=FAIL; [ "$n" = 0 ] && r=NODATA
  [ "$r" = FAIL ] && [ "${GAP[$sc]}" = 1 ] && r="FAIL (known design gap)"
  [ "$r" = FAIL ] && res=FAIL
  echo "| web (lab-pc -> panel) | $n | $okc | $gap | ${LIMIT[$sc]} | $r |" >> "$d/section.md"
  echo "$TS,$sc,web,$n,$okc,$gap,$down,${LIMIT[$sc]},$r" >> "$REPORT_DIR/report.csv"
  read -r base min fin rec < <(ana_sess "$d/sessions.log" "$t0")
  r=PASS
  case "${SESS[$sc]}" in
    stable)  awk -v m="$min" -v b="$base" 'BEGIN{exit !(m!="NA" && b!="NA" && m<b*0.95)}' && r=FAIL;;
    recover) { [ "$rec" = never ] || awk -v x="$rec" -v l="$MAX_MT_RECOVER" 'BEGIN{exit !(x>l)}'; } && r=FAIL;;
    none)    r="n/a";;
  esac
  [ "$r" = FAIL ] && res=FAIL
  { echo; echo "PPPoE sessions on MikroTik: start $base, lowest $min, end $fin, back to 95% after $rec s (rule: ${SESS[$sc]}) -> **$r**"; echo
    echo "**Scenario result: $res**"; echo; } >> "$d/section.md"
  echo "$TS,$sc,sessions,$base,$min,$fin,$rec,${SESS[$sc]},$r" >> "$REPORT_DIR/report.csv"
  cat "$d/section.md" >> "$REPORT_DIR/report.md"
  RESULTS+=("$sc:$res")
  [ "$res" = PASS ] && ok "$sc PASS" || warn "$sc $res (details: $d/section.md)"
  log "settling 20 s before the next scenario"; sleep 20
}

# ---------- main ----------
case "${1:-}" in
  --list) for s in "${ORDER[@]}"; do printf '  %-17s limit %4ss  %s\n' "$s" "${LIMIT[$s]}" "${DESC[$s]}"; done; exit 0;;
  --check) check_probes; exit $?;;
esac
list=("$@"); [ ${#list[@]} = 0 ] && list=("${ORDER[@]}")
for s in "${list[@]}"; do [ -n "${DESC[$s]:-}" ] || die "unknown scenario $s (see --list)"; done
mkdir -p "$REPORT_DIR"
echo "run,scenario,probe,sent,ok,outage_s,still_down,limit,result" > "$REPORT_DIR/report.csv"
{ echo "# ISP lab failover report $TS"; echo
  echo "Host: $(hostname) · Probe target $PROBE_IP · ping every ${PING_INTERVAL}s · hold ${T_HOLD}s"; echo
  echo "Limits: CARP ${MAX_OUT_CARP}s, lagg ${MAX_OUT_LAGG}s, switch ${MAX_OUT_SWITCH}s, ISL ${MAX_OUT_ISL}s, ISP ${MAX_OUT_ISP}s, MikroTik recovery ${MAX_MT_RECOVER}s"; echo; } > "$REPORT_DIR/report.md"
check_probes || warn "Some probes do not work; their rows will show FAIL/NODATA. Fix them first for a clean report."
RESULTS=()
for s in "${list[@]}"; do run_one "$s"; done
restore_everything
{ echo "## Summary"; echo; echo "| Scenario | Result |"; echo "|---|---|"
  for r in "${RESULTS[@]}"; do echo "| ${r%%:*} | ${r#*:} |"; done; } >> "$REPORT_DIR/report.md"
echo; log "Report: $REPORT_DIR/report.md  (CSV: report.csv)"
printf "%s\n" "${RESULTS[@]}" | (column -t -s: 2>/dev/null || cat)
