#!/usr/bin/env bash
# =====================================================================
#  all-in-one.sh - ONE script for the whole ISP lab kit (run on the Proxmox host, as root)
#
#    bash ./scripts/all-in-one.sh                 same as "finish": the lab is built; apply every live fix,
#                                                 check it, (optionally) run the failover tests, retry the
#                                                 Cloudflare quick tunnel, snapshot everything, save backups
#    bash ./scripts/all-in-one.sh finish [opts]
#    bash ./scripts/all-in-one.sh build  [opts]   from scratch: 00-preflight ... 07-push-configs, then finish.
#                                                 Manual GUI steps (pfSense installer, CHR/VyOS console) pause
#                                                 with a prompt and wait for Enter. Finished steps are skipped.
#    bash ./scripts/all-in-one.sh update <zip>    unzip a new kit over /root/lab (keeps lab.conf), chmod +x
#    bash ./scripts/all-in-one.sh pull [branch]   download the kit from GitHub (github.com/tsogs66/isp-lab-kit,
#                                                 default branch: main) into /root/isp-lab-kit-src and install it
#                                                 into /root/lab exactly like "update" does (keeps lab.conf).
#                                                 Works on a fresh host too:
#      bash <(curl -fsSL https://raw.githubusercontent.com/tsogs66/isp-lab-kit/main/scripts/all-in-one.sh) pull
#    bash ./scripts/all-in-one.sh rules [opts]    re-apply the kit firewall aliases + rules (apply-rules.php) to
#                                                 edge MAIN over SSH; BACKUP gets them by XMLRPC sync from MAIN.
#                                                 Backs up both config.xml files first, dry run before writing,
#                                                 skips the write when MAIN already matches the kit. --check-only = look only
#    bash ./scripts/all-in-one.sh librenms       CT 9632 LibreNMS: install, SNMP, add devices (idempotent)
#    bash ./scripts/all-in-one.sh libreqos       VM 9034 LibreQoS inline on the MikroTik-edge cable (idempotent)
#    bash ./scripts/all-in-one.sh libreqos off   move MikroTik ether1 back to SW-A (direct link, bond-up mii)
#
#  Options (finish / build):
#    --no-failover        skip the ~35 min failover test run
#    --scenarios "a b"    run only these failover scenarios (see failover-test.sh --list)
#    --no-tunnel          skip the Cloudflare quick tunnel test
#    --no-snapshots       skip the snapshots
#    --snap-name NAME     snapshot name (default: built). Guests that already have it are skipped
#    --force-snapshots    snapshot even if an earlier step FAILED
#    --no-backup          skip the pfSense config.xml backups
#    --no-netbuilder      skip installing/updating the Network Builder web app (scripts/20-netbuilder.sh)
#    --no-librenms        finish: do not reconcile LibreNMS even if CT 9632 exists
#    --no-libreqos        finish: do not refresh LibreQoS shaping files even if VM 9034 exists
#    --check-only         only look: report what would be fixed, change nothing (no snapshots/tunnel/failover)
#    --yes                never ask or wait (build: stops at the first manual step instead of waiting)
#    --redo               build: ignore the "step done" markers
#    --dest DIR           update / pull: target folder (default /root/lab)
#    --src DIR            pull: git checkout folder (default /root/isp-lab-kit-src)
#    --repo URL           pull: git repository (default https://github.com/tsogs66/isp-lab-kit.git)
#
#  Safe to rerun: every fix first checks whether it is still needed. Secrets are never printed.
# =====================================================================
# When started outside the kit (the curl bootstrap: bash <(curl ...) pull), lib/common.sh is not next to
# this script. Then only "pull" works: it downloads the kit and continues with the downloaded copy.
AIO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
if [ -n "$AIO_DIR" ] && [ -r "$AIO_DIR/lib/common.sh" ] && [ -r "$AIO_DIR/../lab.conf" ]; then
  # shellcheck source=lib/common.sh
  . "$AIO_DIR/lib/common.sh"
  STANDALONE=0
else
  STANDALONE=1
  set -o pipefail
  KIT_DIR=""
  C_RED=$'\e[31m'; C_GRN=$'\e[32m'; C_YEL=$'\e[33m'; C_BLU=$'\e[36m'; C_OFF=$'\e[0m'
  log()  { printf '%s[lab]%s %s\n' "$C_BLU" "$C_OFF" "$*"; }
  ok()   { printf '%s[ ok]%s %s\n' "$C_GRN" "$C_OFF" "$*"; }
  warn() { printf '%s[warn]%s %s\n' "$C_YEL" "$C_OFF" "$*" >&2; }
  die()  { printf '%s[FAIL]%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; exit 1; }
fi

# ---------------------------------------------------------------- options
MODE=""; UPDATE_ZIP=""; DEST="/root/lab"; PULL_BRANCH=""; PULL_ARGS=()
KIT_REPO="${KIT_REPO:-https://github.com/tsogs66/isp-lab-kit.git}"; KIT_SRC="${KIT_SRC:-/root/isp-lab-kit-src}"
NO_FAILOVER=0; SCENARIOS=""; NO_TUNNEL=0; NO_SNAP=0; SNAP_NAME="built"; FORCE_SNAP=0; NO_BACKUP=0
CHECK_ONLY=0; ASSUME_YES=0; REDO=0; NO_NETBUILDER=0; NO_LIBRENMS=0; NO_LIBREQOS=0
LQOS_ACTION=""
usage() { sed -n '2,/^# ====/p' "$0" | sed 's/^# \{0,1\}//' | sed '$d'; }
while [ $# -gt 0 ]; do
  case "$1" in
    finish|build|update|rules|pull|librenms|libreqos) MODE="$1";;
    --no-failover) NO_FAILOVER=1;;
    --scenarios) SCENARIOS="$2"; shift;;
    --no-tunnel) NO_TUNNEL=1;;
    --no-snapshots) NO_SNAP=1;;
    --snap-name) SNAP_NAME="$2"; shift;;
    --force-snapshots) FORCE_SNAP=1;;
    --no-backup) NO_BACKUP=1;;
    --no-netbuilder) NO_NETBUILDER=1;;
    --no-librenms) NO_LIBRENMS=1;;
    --no-libreqos) NO_LIBREQOS=1;;
    --check-only) CHECK_ONLY=1;;
    --yes|-y) ASSUME_YES=1;;
    --redo) REDO=1;;
    --dest) DEST="$2"; PULL_ARGS+=(--dest "$2"); shift;;
    --src) KIT_SRC="$2"; PULL_ARGS+=(--src "$2"); shift;;
    --repo) KIT_REPO="$2"; PULL_ARGS+=(--repo "$2"); shift;;
    -h|--help) usage; exit 0;;
    *.zip) UPDATE_ZIP="$1";;
    *) if [ "$MODE" = pull ] && [ -z "$PULL_BRANCH" ]; then PULL_BRANCH="$1"
       elif [ "$MODE" = libreqos ] && [ -z "$LQOS_ACTION" ]; then LQOS_ACTION="$1"
       else echo "unknown option: $1"; usage; exit 2; fi;;
  esac
  shift
done
MODE="${MODE:-finish}"
PULL_BRANCH="${PULL_BRANCH:-main}"
if [ "$STANDALONE" = 1 ] && [ "$MODE" != pull ]; then
  echo "This script was started outside the kit folder, so only 'pull' works here." >&2
  echo "Run:  bash <(curl -fsSL https://raw.githubusercontent.com/tsogs66/isp-lab-kit/main/scripts/all-in-one.sh) pull" >&2
  exit 2
fi
[[ "$SNAP_NAME" =~ ^[A-Za-z][A-Za-z0-9_-]*$ ]] || die "--snap-name must start with a letter and use only letters, digits, - and _"
if [ -n "$LQOS_ACTION" ] && [ "$LQOS_ACTION" != off ] && [ "$LQOS_ACTION" != on ]; then die "usage: all-in-one.sh libreqos [on|off]"; fi

# ---------------------------------------------------------------- result lines
N_OK=0; N_FIX=0; N_SKIP=0; FAILS=(); WARNS=()
r_ok()   { N_OK=$((N_OK+1));   printf '%s[ ok ]%s %s\n' "$C_GRN" "$C_OFF" "$*"; }
r_fix()  { N_FIX=$((N_FIX+1)); printf '%s[ fix]%s %s\n' "$C_GRN" "$C_OFF" "$*"; }
r_skip() { N_SKIP=$((N_SKIP+1)); printf '[skip] %s\n' "$*"; }
r_warn() { WARNS+=("$*");      printf '%s[warn]%s %s\n' "$C_YEL" "$C_OFF" "$*"; }
r_fail() { FAILS+=("$*");      printf '%s[FAIL]%s %s\n' "$C_RED" "$C_OFF" "$*"; }
r_need() { WARNS+=("needs fix: $*"); printf '%s[todo]%s %s (--check-only: not changed)\n' "$C_YEL" "$C_OFF" "$*"; }
hdr()    { printf '\n%s== %s%s\n' "$C_BLU" "$*" "$C_OFF"; }
# poll: wait_until SECONDS cmd args...   (every 3 s)
wait_until() { local t="$1" i; shift; for ((i=0;i<t;i+=3)); do "$@" >/dev/null 2>&1 && return 0; sleep 3; done; return 1; }
# pause for a manual step; with --yes (or no terminal) stop here instead of waiting
pause() {
  echo; printf '%s=== MANUAL STEP ===%s\n' "$C_YEL" "$C_OFF"; printf '  %s\n' "$@"
  if [ "$ASSUME_YES" = 1 ] || [ ! -t 0 ]; then
    echo; warn "Not interactive: do the step above, then run this command again (finished steps are skipped)."; exit 3
  fi
  read -r -p "  Press Enter when done (Ctrl-C to stop; run again later, finished steps are skipped) " _
}

SUB="$SUBSIM_USER@$SUBSIM_SETUP_IP"; MT="admin@$MT_SETUP_IP"; VY="vyos@$VYOS_SETUP_IP"
RUN_TS="$(date +%Y%m%d-%H%M%S)"
SUBCMD="sudo /usr/local/sbin"
PF_UNITS=("MAIN|$PF_MAIN_SETUP_IP|$VM_PF_MAIN" "BACKUP|$PF_BKP_SETUP_IP|$VM_PF_BKP")

# ---------------------------------------------------------------- update <zip> / pull [branch]
# install_kit SRC LABEL: copy the kit in SRC over DEST. Keeps the existing lab.conf (a backup is kept,
# and settings that exist only in the new lab.conf are appended). Used by both "update" and "pull".
install_kit() {
  local src="$1" label="$2" tmp f n old new
  [ -f "$src/lab.conf" ] && [ -d "$src/scripts" ] || die "$label does not look like the ISP lab kit (no lab.conf / scripts/)"
  tmp="$(mktemp -d /tmp/kit-update.XXXXXX)"
  mkdir -p "$DEST"
  old="$DEST/lab.conf"; new="$src/lab.conf"
  if [ -f "$old" ]; then cp -a "$old" "$tmp/lab.conf.keep"; cp -a "$old" "$DEST/lab.conf.bak-$RUN_TS"; fi
  cp -a "$src"/. "$DEST"/ || die "copy to $DEST failed"
  rm -rf "${DEST:?}/.git"   # a git checkout may carry its .git folder; the installed kit does not need it
  if [ -f "$tmp/lab.conf.keep" ]; then
    cp -a "$tmp/lab.conf.keep" "$old"
    # settings that exist only in the new lab.conf are appended, so new scripts find their variables
    while IFS= read -r f; do
      n="${f%%=*}"
      grep -q "^$n=" "$old" || { [ -n "$(tail -c1 "$old")" ] && echo >> "$old"; echo "$f   # added by all-in-one.sh $label $RUN_TS" >> "$old"; log "lab.conf: added new setting $n"; }
    done < <(grep -E '^[A-Z][A-Z0-9_]*=' "$new")
    ok "kept your lab.conf (backup: $DEST/lab.conf.bak-$RUN_TS)"
  fi
  chmod +x "$DEST"/scripts/*.sh "$DEST"/scripts/*.py "$DEST"/configs/*/*.sh "$DEST"/configs/*/*.py "$DEST"/tools/*.py "$DEST"/netbuilder/tools/*.py "$DEST"/netbuilder/tools/*.sh "$DEST"/netbuilder/sbin/* 2>/dev/null
  for f in "$DEST"/scripts/*.sh; do bash -n "$f" || die "syntax error in $f (bad download?)"; done
  rm -rf "$tmp"
  ok "kit updated in $DEST (scripts are executable and pass bash -n)"
}

# running_inside_dest: true when this script file lives in DEST (it would be overwritten by the copy)
running_inside_dest() {
  [ -n "$KIT_DIR" ] && [ -d "$DEST" ] && [ "$(cd "$KIT_DIR" && pwd -P)" = "$(cd "$DEST" && pwd -P)" ] && [ -z "$KIT_UPDATE_REEXEC" ]
}

do_update() {
  [ -n "$UPDATE_ZIP" ] || die "usage: all-in-one.sh update <isp-lab-kit.zip>   (optional: --dest /root/lab)"
  [ -f "$UPDATE_ZIP" ] || die "zip not found: $UPDATE_ZIP"
  command -v unzip >/dev/null || die "unzip missing: apt install -y unzip"
  local tmp src
  tmp="$(mktemp -d /tmp/kit-unzip.XXXXXX)"
  unzip -oq "$UPDATE_ZIP" -d "$tmp" || die "cannot unzip $UPDATE_ZIP"
  if [ -f "$tmp/isp-lab-kit/lab.conf" ]; then src="$tmp/isp-lab-kit"
  elif [ -f "$tmp/lab.conf" ]; then src="$tmp"
  else src="$(dirname "$(find "$tmp" -maxdepth 3 -name lab.conf | head -1)")"; fi
  [ -f "$src/lab.conf" ] && [ -d "$src/scripts" ] || die "that zip does not look like the ISP lab kit (no lab.conf / scripts/)"
  if running_inside_dest; then
    # we are the script being replaced: continue from the new copy so bash never reads a half-written file
    export KIT_UPDATE_REEXEC=1
    exec bash "$src/scripts/all-in-one.sh" update "$UPDATE_ZIP" --dest "$DEST"
  fi
  install_kit "$src" update
  rm -rf "$tmp"
  echo
  echo "Next:  cd $DEST && bash ./scripts/all-in-one.sh"
  exit 0
}

do_pull() {
  [[ "$PULL_BRANCH" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || die "bad branch name: $PULL_BRANCH"
  [ "$(id -u)" = 0 ] || die "Run as root on the Proxmox host."
  if ! command -v git >/dev/null; then
    log "git is not installed: installing it (apt)"
    DEBIAN_FRONTEND=noninteractive apt-get update -qq >/dev/null 2>&1 || warn "apt-get update failed, trying the install anyway"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git >/dev/null || die "could not install git: apt-get install -y git"
  fi
  local src="$KIT_SRC"
  if [ -d "$src/.git" ]; then
    log "updating $src from $KIT_REPO (branch $PULL_BRANCH)"
    git -C "$src" remote set-url origin "$KIT_REPO"
    git -C "$src" fetch --quiet --prune origin "$PULL_BRANCH" || die "git fetch failed (no internet, or branch '$PULL_BRANCH' does not exist?)"
    git -C "$src" checkout --quiet -B "$PULL_BRANCH" "origin/$PULL_BRANCH" || die "git checkout $PULL_BRANCH failed"
    git -C "$src" reset --quiet --hard "origin/$PULL_BRANCH" || die "git reset failed"
    git -C "$src" clean -qfdx
  else
    if [ -e "$src" ] && [ -n "$(ls -A "$src" 2>/dev/null)" ]; then die "$src exists and is not a git checkout: move it away or use --src DIR"; fi
    log "cloning $KIT_REPO (branch $PULL_BRANCH) into $src"
    git clone --quiet --branch "$PULL_BRANCH" "$KIT_REPO" "$src" || die "git clone failed (no internet?)"
  fi
  [ -f "$src/lab.conf" ] && [ -f "$src/scripts/all-in-one.sh" ] || die "$src does not look like the ISP lab kit"
  if running_inside_dest; then
    # we are the script being replaced: continue from the downloaded copy
    export KIT_UPDATE_REEXEC=1
    exec bash "$src/scripts/all-in-one.sh" pull "$PULL_BRANCH" "${PULL_ARGS[@]}"
  fi
  install_kit "$src" pull
  ok "installed commit $(git -C "$src" log -1 --format='%h  %cd' --date=iso)  $PULL_BRANCH  $(git -C "$src" log -1 --format='%s')"
  echo
  echo "Next:  cd $DEST && bash ./scripts/all-in-one.sh"
  [ -x "$DEST/scripts/20-netbuilder.sh" ] && echo "       (Network Builder: cd $DEST && bash ./scripts/20-netbuilder.sh   updates the web app)"
  exit 0
}
if [ "$MODE" = update ]; then do_update; fi
if [ "$MODE" = pull ]; then do_pull; fi

need_root; need_pve; ensure_secrets
chmod +x "$KIT_DIR"/scripts/*.sh "$KIT_DIR"/scripts/*.py "$KIT_DIR"/configs/*/*.sh 2>/dev/null
mkdir -p "$STATE_DIR/logs"; chmod 700 "$STATE_DIR/logs"
exec 200>"${LAB_LOCK:-/var/lock/isp-lab-all-in-one.lock}"; flock -n 200 || die "another all-in-one.sh is already running"
LOGF="$STATE_DIR/logs/all-in-one-$RUN_TS.log"
exec > >(tee -a "$LOGF") 2>&1
log "all-in-one $MODE   $(date '+%F %T %Z')   kit $KIT_DIR   log $LOGF"
[ "$CHECK_ONLY" = 1 ] && log "CHECK ONLY: nothing will be changed"

# ---------------------------------------------------------------- helpers: guests, ssh
guest_running_vm() { qm status "$1" 2>/dev/null | grep -q running; }
ensure_guests() {
  hdr "Guests (VMs and containers) running"
  local id missing=0 stopped=0 total=0
  for id in $(ALL_VMS); do
    total=$((total+1))
    guest_exists_vm "$id" || { r_fail "VM $id does not exist (build it: bash ./scripts/all-in-one.sh build)"; missing=1; continue; }
    guest_running_vm "$id" || stopped=1
  done
  for id in $(ALL_CTS); do
    total=$((total+1))
    guest_exists_ct "$id" || { r_fail "CT $id does not exist (bash ./scripts/04-create-cts.sh)"; missing=1; continue; }
    ct_running "$id" || stopped=1
  done
  if [ "$stopped" = 1 ]; then
    if [ "$CHECK_ONLY" = 1 ]; then r_need "some guests are stopped (bash ./scripts/lab-ctl.sh start)"; return; fi
    log "Some guests are stopped: starting the lab in the right order (lab-ctl.sh start), then waiting 120 s for the VMs to boot"
    bash "$KIT_DIR/scripts/lab-ctl.sh" start
    sleep 120
    r_fix "started the stopped guests"
  elif [ "$missing" = 0 ]; then r_ok "all $total guests are running"; fi
}

# pfSense over the labjump net (172.31.254.2 MAIN / .3 BACKUP): ssh root@<ip> with the lab key
pf_ssh() { local ip="$1"; shift; ssh_lab "root@$ip" "$@"; }
pf_push() { local ip="$1" src="$2" dst="$3"; pf_ssh "$ip" "cat > $dst" < "$src"; }
pf_help() {
  warn "pfSense $1: SSH is not usable yet. One-time setup per unit (MAIN and BACKUP):"
  warn "  Proxmox console of the VM > menu option 14 (Enable Secure Shell) > y"
  warn "  or GUI: System > Advanced > Admin Access > Secure Shell Server = Enable, Save"
  warn "  then run this script again; it asks for the pfSense admin password ONCE and installs the lab key."
}
pf_connect() {
  local ip="$1" k
  ssh_lab "root@$ip" true 2>/dev/null && return 0
  ping -c1 -W2 "$ip" >/dev/null 2>&1 || { warn "pfSense $ip does not answer ping (VM stopped, or SETUP IP not set)"; return 1; }
  timeout 4 bash -c "echo > /dev/tcp/$ip/22" 2>/dev/null || { pf_help "$ip"; return 1; }
  if [ -t 0 ] && [ "$CHECK_ONLY" != 1 ]; then
    log "pfSense $ip: the lab key is not installed. Type the pfSense admin password when asked (once)."
    k="$(cat "$LAB_KEY.pub")"
    ssh -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$KNOWN" -o ConnectTimeout=8 -o LogLevel=ERROR \
        -o NumberOfPasswordPrompts=3 "root@$ip" \
        "umask 077; mkdir -p /root/.ssh; grep -qF '$k' /root/.ssh/authorized_keys 2>/dev/null || echo '$k' >> /root/.ssh/authorized_keys" </dev/null \
      && ssh_lab "root@$ip" true 2>/dev/null && { r_fix "pfSense $ip: lab SSH key installed"; return 0; }
  fi
  pf_help "$ip"; return 1
}
kvget() { printf '%s\n' "$1" | sed -n "s/^$2=//p" | head -1; }

# ---------------------------------------------------------------- live fix 1: VyOS (VM 9051)
fix_vyos() {
  hdr "VyOS $VM_VYOS ($VYOS_SETUP_IP): lowercase hw-id, NTP, interfaces"
  grep -q "^set service ntp server" "$KIT_DIR/configs/vyos/lab-router.vbash.tpl" \
    && r_ok "kit template uses 'set service ntp server'" || r_fail "kit template lacks 'set service ntp server' (configs/vyos/lab-router.vbash.tpl)"
  grep -q 'tr A-F a-f' "$KIT_DIR/scripts/07-push-configs.sh" \
    && r_ok "07-push-configs.sh writes the VyOS hw-id MACs in lowercase" || r_fail "07-push-configs.sh does not lowercase the VyOS MACs (tr A-F a-f)"
  if ! ssh_lab "$VY" true 2>/dev/null; then r_fail "cannot ssh to $VY (VM stopped, or lab key missing: bash ./scripts/07-push-configs.sh vyos)"; return; fi
  local up sedcmd='/hw-id/ s/.*/\L&/' n4 nbad
  up="$(ssh_lab "$VY" "sudo grep -cE 'hw-id [0-9a-fA-F:]*[A-F]' /config/config.boot" 2>/dev/null | tr -dc 0-9)"
  if [ "${up:-0}" -gt 0 ]; then
    if [ "$CHECK_ONLY" = 1 ]; then r_need "VyOS config.boot has uppercase hw-id MACs: lowercase them and reboot VM $VM_VYOS"
    else
      log "VyOS: $up uppercase hw-id line(s) in /config/config.boot: lowercasing and rebooting (VyOS renames NICs to eth4..eth7 otherwise)"
      ssh_lab "$VY" "sudo cp -n /config/config.boot /config/config.boot.pre-lowercase; sudo sed -i '$sedcmd' /config/config.boot" 2>/dev/null
      up="$(ssh_lab "$VY" "sudo grep -cE 'hw-id [0-9a-fA-F:]*[A-F]' /config/config.boot" 2>/dev/null | tr -dc 0-9)"
      if [ "${up:-1}" -ne 0 ]; then r_fail "VyOS: lowercasing hw-id did not work (still $up uppercase lines)"; return; fi
      ssh_lab "$VY" "sudo reboot" </dev/null >/dev/null 2>&1; sleep 25
      if wait_until 240 ssh_lab "$VY" true; then r_fix "VyOS hw-id lowercased, VM rebooted"; sleep 10
      else r_fail "VyOS did not come back within 240 s after the reboot (check the console of VM $VM_VYOS)"; return; fi
    fi
  else r_ok "VyOS hw-id MACs are already lowercase"; fi
  n4="$(ssh_lab "$VY" 'ip -o link | grep -cE "^[0-9]+: eth[0-3]:"' 2>/dev/null | tr -dc 0-9)"
  nbad="$(ssh_lab "$VY" 'ip -o link | grep -cE "^[0-9]+: eth[4-9]:"' 2>/dev/null | tr -dc 0-9)"
  if [ "${n4:-0}" = 4 ] && [ "${nbad:-0}" = 0 ]; then r_ok "VyOS NICs are eth0-eth3 (no renamed eth4+)"
  else r_fail "VyOS NIC names are wrong (eth0-3 found: ${n4:-0}, eth4+ found: ${nbad:-0}). Fix hw-id case, reboot; else re-push: bash ./scripts/07-push-configs.sh vyos"; fi
  local a addrs
  addrs="$(ssh_lab "$VY" 'ip -4 -o addr show' 2>/dev/null)"
  for a in "$LAB_WAN1_IP" "$LAB_WAN2_IP" "$LAB_LAN_GW" "$VYOS_SETUP_IP"; do
    printf '%s\n' "$addrs" | grep -q "inet $a/" && r_ok "VyOS has $a" || r_fail "VyOS lacks address $a (re-push: bash ./scripts/07-push-configs.sh vyos)"
  done
  ssh_lab "$VY" "ping -c1 -W2 $LAB_GW1" >/dev/null 2>&1 && r_ok "VyOS reaches the edge at $LAB_GW1" || r_warn "VyOS cannot ping $LAB_GW1 (edge pfSense down or VLAN 51 broken)"
  ssh_lab "$VY" "sudo grep -q 'server $LAB_GW1' /config/config.boot" 2>/dev/null \
    && r_ok "VyOS has the NTP server $LAB_GW1" || r_warn "VyOS config has no NTP server $LAB_GW1 (re-push with bash ./scripts/07-push-configs.sh vyos)"
}

# ---------------------------------------------------------------- live fix 2: MikroTik RADIUS
mt_radius_values() { ssh_lab "$MT" ':foreach r in=[/radius find] do={:put [/radius get $r require-message-auth]}' 2>/dev/null | tr -d '\r' | grep -v '^$'; }
fix_mikrotik() {
  hdr "MikroTik CHR ($MT_SETUP_IP): RADIUS require-message-auth=no"
  grep -q 'require-message-auth=no' "$KIT_DIR/configs/mikrotik/bng-lab.rsc.tpl" \
    && r_ok "kit template has require-message-auth=no" || r_fail "configs/mikrotik/bng-lab.rsc.tpl lacks require-message-auth=no"
  local vals
  vals="$(mt_radius_values)"
  if [ -z "$vals" ]; then r_fail "cannot read /radius on $MT (VM stopped, key missing, or no RADIUS entry: bash ./scripts/07-push-configs.sh mikrotik)"; return; fi
  if [ "$(printf '%s\n' "$vals" | grep -vc '^no$')" -gt 0 ]; then
    if [ "$CHECK_ONLY" = 1 ]; then r_need "MikroTik /radius require-message-auth is not 'no'"
    else
      ssh_lab "$MT" '/radius set [find] require-message-auth=no' >/dev/null 2>&1
      if [ "$(mt_radius_values | grep -vc '^no$')" = 0 ]; then r_fix "MikroTik: /radius set [find] require-message-auth=no"; else r_fail "MikroTik: could not set require-message-auth=no"; fi
    fi
  else r_ok "MikroTik /radius require-message-auth=no"; fi
  # the RADIUS secret must be the one in secrets.env (compared here, never printed)
  local s
  s="$(ssh_lab "$MT" ':foreach r in=[/radius find] do={:put [/radius get $r secret]}' 2>/dev/null | tr -d '\r' | head -1)"
  [ -n "$s" ] && { [ "$s" = "$RADIUS_SECRET" ] && r_ok "MikroTik RADIUS secret matches secrets.env" || r_fail "MikroTik RADIUS secret differs from secrets.env (re-push: bash ./scripts/07-push-configs.sh mikrotik)"; }
}

# ---------------------------------------------------------------- live fix 3: FreeRADIUS CT 9636
fix_freeradius() {
  hdr "FreeRADIUS CT $CT_RADIUS: filter_username off, radtest"
  grep -q 'filter_username' "$KIT_DIR/configs/freeradius/setup-radius.sh" \
    && r_ok "kit setup-radius.sh comments out filter_username" || r_fail "configs/freeradius/setup-radius.sh does not handle filter_username"
  ct_running "$CT_RADIUS" || { r_fail "CT $CT_RADIUS is not running"; return; }
  local F=/etc/freeradius/3.0/sites-available/default n chk
  n="$(pct exec "$CT_RADIUS" -- grep -cE '^[[:space:]]*filter_username[[:space:]]*$' "$F" 2>/dev/null | tr -dc 0-9)"
  if [ "${n:-0}" -gt 0 ]; then
    if [ "$CHECK_ONLY" = 1 ]; then r_need "FreeRADIUS: filter_username is active (rejects the realm 'lab')"
    else
      pct exec "$CT_RADIUS" -- sed -i 's/^\(\s*\)filter_username\s*$/\1#filter_username  # LAB: realm "lab" has no dot/' "$F"
      chk="$(pct exec "$CT_RADIUS" -- sh -c 'freeradius -XC >/tmp/radius-check.log 2>&1; echo $?' | tr -dc 0-9)"
      if [ "$chk" != 0 ]; then r_fail "FreeRADIUS config check (freeradius -XC) failed after the edit: pct exec $CT_RADIUS -- tail /tmp/radius-check.log"; return; fi
      pct exec "$CT_RADIUS" -- systemctl restart freeradius && r_fix "FreeRADIUS: filter_username commented out, service restarted" || r_fail "freeradius restart failed"
      sleep 3
    fi
  else r_ok "FreeRADIUS filter_username is already commented out"; fi
  pct exec "$CT_RADIUS" -- systemctl is-active --quiet freeradius && r_ok "freeradius service is active" || r_fail "freeradius is not active: pct exec $CT_RADIUS -- systemctl status freeradius"
  local out
  out="$(pct exec "$CT_RADIUS" -- radtest "sub1@lab" "$SUB_PASS" 127.0.0.1 0 testing123 2>&1)"
  if printf '%s' "$out" | grep -q 'Access-Accept'; then r_ok "radtest sub1@lab -> Access-Accept"
  else r_fail "radtest sub1@lab did not get Access-Accept ($(printf '%s' "$out" | grep -oE 'Access-[A-Za-z]+|Realm[^"]*|no response[^"]*|Received[^"]*' | head -2 | tr '\n' ';'))"; fi
  [ "$(pct exec "$CT_RADIUS" -- grep -cF -- "$RADIUS_SECRET" /etc/freeradius/3.0/clients-lab.conf 2>/dev/null | tr -dc 0-9)" -ge 1 ] \
    && r_ok "FreeRADIUS client secret matches secrets.env" || r_warn "FreeRADIUS clients-lab.conf does not contain the secrets.env RADIUS secret"
}

# ---------------------------------------------------------------- live fix 4: pfSense MAIN + BACKUP
pf_state() { pf_push "$1" "$KIT_DIR/configs/pfsense/kit-sysopts.php" /tmp/kit-sysopts.php && pf_ssh "$1" "php /tmp/kit-sysopts.php $2" 2>/dev/null | grep -E '^[A-Za-z0-9_]+='; }
fix_pf_unit() { # NAME IP VMID
  local name="$1" ip="$2" vm="$3" st gk dns s11 s7 mode out
  hdr "pfSense $name (VM $vm, $ip): State Killing, DNS forwarding, rules S11b/S7"
  guest_running_vm "$vm" || { r_fail "VM $vm ($name) is not running"; return; }
  pf_connect "$ip" || { r_fail "pfSense $name: no SSH to root@$ip (see the one-time setup above)"; return; }
  st="$(pf_state "$ip" check)"
  [ -n "$st" ] || { r_fail "pfSense $name: kit-sysopts.php check printed nothing (php/config.inc problem?)"; return; }
  gk="$(kvget "$st" gw_down_kill_states)"; dns="$(kvget "$st" dns_forwarding)"; s11="$(kvget "$st" rule_S11b)"; s7="$(kvget "$st" rule_S7)"
  # 1. per-unit system options (they do NOT sync over XMLRPC): MAIN and BACKUP both need them
  if [ "$gk" != down ] || [ "$dns" != on ] || { [ "$name" = MAIN ] && [ "$s7" = enabled ]; }; then
    if [ "$CHECK_ONLY" = 1 ]; then r_need "pfSense $name: gw_down_kill_states=$gk (want down), DNS forwarding=$dns (want on), S7=$s7"
    else
      mode=apply-sys; [ "$name" = MAIN ] && mode=apply
      out="$(pf_push "$ip" "$KIT_DIR/configs/pfsense/kit-sysopts.php" /tmp/kit-sysopts.php && pf_ssh "$ip" "php /tmp/kit-sysopts.php $mode" 2>&1)"
      if printf '%s' "$out" | grep -q '^changed='; then r_fix "pfSense $name: $(printf '%s' "$out" | sed -n 's/^changed=//p' | head -1)"
      else r_fail "pfSense $name: kit-sysopts.php $mode failed: $(printf '%s' "$out" | tail -2 | tr '\n' ' ')"; return; fi
    fi
  else r_ok "pfSense $name: State Killing = 'Kill states for all gateways which are down', DNS Resolver forwarding on"; fi
  if [ "$CHECK_ONLY" != 1 ]; then
    [ "$(pf_ssh "$ip" "grep -c '<gw_down_kill_states>down</gw_down_kill_states>' /cf/conf/config.xml" 2>/dev/null | tr -dc 0-9)" -ge 1 ] \
      && r_ok "pfSense $name: /cf/conf/config.xml has <gw_down_kill_states>down" || r_fail "pfSense $name: config.xml has no <gw_down_kill_states>down after the change"
  fi
  # 2. rules (MAIN writes them, BACKUP gets them by XMLRPC sync)
  if [ "$name" = MAIN ]; then
    if [ "$s11" != present ]; then
      if [ "$CHECK_ONLY" = 1 ]; then r_need "pfSense MAIN: rule S11b missing"
      else
        log "pfSense MAIN: S11b missing: running apply-rules.php apply dns (idempotent, validates before writing)"
        pf_push "$ip" "$KIT_DIR/configs/pfsense/apply-rules.php" /tmp/apply-rules.php
        out="$(pf_ssh "$ip" 'php /tmp/apply-rules.php apply dns' 2>&1)"
        if printf '%s' "$out" | grep -q 'Config written'; then r_fix "pfSense MAIN: apply-rules.php apply dns written ($(printf '%s' "$out" | grep -o 'total rules added: [0-9]*'))"
        else r_fail "pfSense MAIN: apply-rules.php failed: $(printf '%s' "$out" | grep -iE 'error|abort|not found' | head -2 | tr '\n' ' ')"; fi
      fi
    else r_ok "pfSense MAIN: SERVICES rule S11b present"; fi
    if [ "$CHECK_ONLY" != 1 ]; then
      pf_ssh "$ip" '/etc/rc.filter_synchronize' >/dev/null 2>&1 || true   # push rules/aliases to BACKUP now
      st="$(pf_state "$ip" check)"; s11="$(kvget "$st" rule_S11b)"; s7="$(kvget "$st" rule_S7)"
    fi
  else
    if { [ "$s11" != present ] || [ "$s7" = enabled ]; } && [ "$CHECK_ONLY" != 1 ]; then
      log "pfSense BACKUP: rules not synced yet; waiting up to 60 s for XMLRPC sync from MAIN"
      local i
      for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
        sleep 5; st="$(pf_state "$ip" check)"; s11="$(kvget "$st" rule_S11b)"; s7="$(kvget "$st" rule_S7)"
        [ "$s11" = present ] && [ "$s7" != enabled ] && break
      done
    fi
  fi
  [ "$s11" = present ] && r_ok "pfSense $name: S11b (10.60.0.40 icmp echo -> any via GW_HOME) active" || r_fail "pfSense $name: S11b missing$([ "$name" = BACKUP ] && echo ' (MAIN: Status > Filter Reload pushes it; check System > High Avail. Sync has Rules ticked)')"
  [ "$s7" != enabled ] && r_ok "pfSense $name: S7 (panel -> 10.99.0.2/.3:443) is disabled" || r_fail "pfSense $name: S7 is still enabled"
}
fix_pfsense() {
  local u n ip vm
  for u in "${PF_UNITS[@]}"; do IFS='|' read -r n ip vm <<< "$u"; fix_pf_unit "$n" "$ip" "$vm"; done
  # the two units must agree on CARP roles (MAIN = master); informational
  local m
  m="$(pf_ssh "$PF_MAIN_SETUP_IP" "ifconfig | grep -c 'carp: MASTER'" 2>/dev/null | tr -dc 0-9)"
  [ -n "$m" ] && { [ "$m" -ge 1 ] && r_ok "pfSense MAIN is CARP MASTER on $m interface(s)" || r_warn "pfSense MAIN is not CARP MASTER anywhere (BACKUP active after a failover test? preempt: MAIN > Status > CARP)"; }
}

# ---------------------------------------------------------------- live fix 5: failover-test.sh
fix_failover_script() {
  hdr "failover-test.sh fixes (sub probe re-resolves ppp0, swa_down known gap)"
  local f="$KIT_DIR/scripts/failover-test.sh"
  # A long `ping -I ppp0` stays bound to the dead ifindex after pppd recreates ppp0.
  # The probe must be configs/subsim/ppp-probe.sh (short pings, ppp0 resolved each slot).
  if grep -q 'configs/subsim/ppp-probe.sh' "$f"; then r_ok "sub probe re-resolves ppp0 on every ping"
  elif [ "$CHECK_ONLY" = 1 ]; then r_need "failover-test.sh sub probe is still one long ping -I ppp0"
  else r_fail "failover-test.sh is missing configs/subsim/ppp-probe.sh (update the kit)"; fi
  if grep -E '^add swa_down' "$f" | grep -q '"" 1'; then r_ok "swa_down is flagged 'known design gap'"
  elif [ "$CHECK_ONLY" = 1 ]; then r_need "swa_down lacks the known-gap flag"
  else sed -i '/^add swa_down/s/stable$/stable    "" 1/' "$f"; grep -E '^add swa_down' "$f" | grep -q '"" 1' && r_fix "failover-test.sh: swa_down flagged as known design gap" || r_fail "could not patch swa_down in failover-test.sh"; fi
}

# ---------------------------------------------------------------- live fix 6: subsim (BNG Blaster, cpe-sim, pppd)
bng_count() { ssh_lab "$SUB" "$SUBCMD/bng count" 2>/dev/null | tr -dc 0-9; }
fix_subsim() {
  hdr "subsim ($SUBSIM_SETUP_IP): lab-pppoe, BNG Blaster, cpe-sim"
  guest_running_vm "$VM_SUBSIM" || { r_fail "VM $VM_SUBSIM (subsim) is not running"; return; }
  wait_until 60 ssh_lab "$SUB" true || { r_fail "cannot ssh to $SUB (lab key / cloud-init: bash ./scripts/07-push-configs.sh subsim)"; return; }
  ssh_lab "$SUB" "test -x /usr/local/sbin/bng && test -x /usr/local/sbin/cpe-sim" || { r_fail "subsim is not set up (bash ./scripts/07-push-configs.sh subsim)"; return; }
  # Linux PPPoE subscriber
  if ssh_lab "$SUB" 'systemctl is-active --quiet lab-pppoe'; then r_ok "lab-pppoe service is active"
  elif [ "$CHECK_ONLY" = 1 ]; then r_need "lab-pppoe is not active"
  else ssh_lab "$SUB" 'sudo systemctl start lab-pppoe' </dev/null; r_fix "started lab-pppoe"; fi
  if wait_until 45 ssh_lab "$SUB" 'ip -4 -o addr show ppp0 | grep -q inet'; then
    r_ok "ppp0 is up ($(ssh_lab "$SUB" "ip -4 -o addr show ppp0 | awk '{print \$4}'" 2>/dev/null))"
  else r_fail "ppp0 has no address (sudo journalctl -u lab-pppoe on subsim; RADIUS/MikroTik fixes above come first)"; fi
  # BNG Blaster
  if ssh_lab "$SUB" 'pgrep -x bngblaster >/dev/null'; then r_ok "BNG Blaster is running"
  elif [ "$CHECK_ONLY" = 1 ]; then r_need "BNG Blaster is not running"
  else ssh_lab "$SUB" "$SUBCMD/bng start pppoe" </dev/null >/dev/null 2>&1; r_fix "started BNG Blaster (bng start pppoe)"; fi
  local i b=0; for ((i=0;i<120;i+=4)); do b="$(bng_count)"; [ "${b:-0}" -ge "$BNG_PPPOE_SESSIONS" ] && break; sleep 4; done
  [ "${b:-0}" -ge "$BNG_PPPOE_SESSIONS" ] && r_ok "BNG Blaster: $b PPPoE sessions established (target $BNG_PPPOE_SESSIONS)" \
    || r_fail "BNG Blaster: only ${b:-0} of $BNG_PPPOE_SESSIONS sessions established (RADIUS or MikroTik?)"
  # cpe-sim
  local c g
  c="$(ssh_lab "$SUB" "$SUBCMD/cpe-sim status" 2>/dev/null | grep -c '^cpe')"; g="$(ssh_lab "$SUB" 'pgrep -fc genieacs-sim' 2>/dev/null | tr -dc 0-9)"
  if [ "${c:-0}" -ge "$CPE_SIM_COUNT" ] && [ "${g:-0}" -ge "$CPE_SIM_COUNT" ]; then r_ok "cpe-sim: $c ONT simulators running"
  elif [ "$CHECK_ONLY" = 1 ]; then r_need "cpe-sim not running ($c namespaces, ${g:-0} processes)"
  else
    log "cpe-sim not fully running ($c namespaces, ${g:-0} processes): stop, then start $CPE_SIM_COUNT"
    ssh_lab "$SUB" "$SUBCMD/cpe-sim stop" </dev/null >/dev/null 2>&1
    timeout 240 ssh_lab "$SUB" "$SUBCMD/cpe-sim start $CPE_SIM_COUNT" </dev/null 2>&1 | sed 's/^/        /'
    c="$(ssh_lab "$SUB" "$SUBCMD/cpe-sim status" 2>/dev/null | grep -c '^cpe')"
    [ "${c:-0}" -ge "$CPE_SIM_COUNT" ] && r_fix "cpe-sim restarted: $c ONT simulators" || r_fail "cpe-sim: only ${c:-0} of $CPE_SIM_COUNT simulators have a DHCP lease on VLAN 23"
  fi
}

# ---------------------------------------------------------------- checks: --check, test-paths, sessions, GenieACS
mt_sessions() { ssh_lab "$MT" ':put [/ppp active print count-only]' 2>/dev/null | tr -dc 0-9; }
acs_devices() { pct exec "$CT_GENIEACS" -- curl -s -m 8 "http://$IP_GENIEACS:7557/devices/?projection=_id" 2>/dev/null | grep -o '"_id"' | wc -l; }
run_checks() {
  hdr "Health checks"
  local out line m b d i
  out="$(bash "$KIT_DIR/scripts/failover-test.sh" --check 2>&1)"; local rc=$?
  printf '%s\n' "$out" | sed 's/^/        /'
  [ "$rc" = 0 ] && r_ok "failover-test.sh --check: all probes work" || r_fail "failover-test.sh --check reported a problem (probes above marked [warn])"
  line="$(printf '%s\n' "$out" | grep 'egress now:' | head -1)"
  case "$line" in
    *home=ISP4*lab=ISP5*) r_ok "egress: home=ISP4 lab=ISP5 (as designed)";;
    *) r_warn "egress is not home=ISP4 lab=ISP5 ($(printf '%s' "$line" | sed 's/^ *//')): an ISP down, or CARP not on MAIN";;
  esac
  out="$(pct exec "$CT_PANEL" -- /opt/panel/test-paths.sh 2>&1)"
  if printf '%s' "$out" | grep -q 'panel paths: 8 passed, 0 failed'; then r_ok "panel test-paths: 8/8 pass"
  else r_fail "panel test-paths: $(printf '%s' "$out" | grep 'panel paths' | tail -1) (failing: $(printf '%s' "$out" | grep '^FAIL' | cut -c7-40 | tr '\n' ';'))"; fi
  # sessions: MikroTik counts the BNG Blaster sessions plus the Linux subscriber
  for ((i=0;i<60;i+=4)); do m="$(mt_sessions)"; b="$(bng_count)"; [ "${m:-0}" -ge $((BNG_PPPOE_SESSIONS+1)) ] && [ "${b:-0}" -ge "$BNG_PPPOE_SESSIONS" ] && break; sleep 4; done
  [ "${m:-0}" -ge $((BNG_PPPOE_SESSIONS+1)) ] && r_ok "MikroTik: $m PPPoE sessions active (expected $((BNG_PPPOE_SESSIONS+1)))" || r_fail "MikroTik: ${m:-?} PPPoE sessions (expected $((BNG_PPPOE_SESSIONS+1)))"
  [ "${b:-0}" -ge "$BNG_PPPOE_SESSIONS" ] && r_ok "BNG Blaster: $b established" || r_fail "BNG Blaster: ${b:-?} established (expected $BNG_PPPOE_SESSIONS)"
  for ((i=0;i<60;i+=6)); do d="$(acs_devices)"; [ "${d:-0}" -ge "$CPE_SIM_COUNT" ] && break; sleep 6; done
  [ "${d:-0}" -ge "$CPE_SIM_COUNT" ] && r_ok "GenieACS: $d devices (expected $CPE_SIM_COUNT)" || r_fail "GenieACS: ${d:-0} devices (expected $CPE_SIM_COUNT; cpe-sim / pfSense rule M4)"
}

# ---------------------------------------------------------------- failover tests (optional, ~35 min)
run_failover() {
  hdr "Failover tests"
  [ "$NO_FAILOVER" = 1 ] && { r_skip "failover tests (--no-failover)"; return; }
  [ "$CHECK_ONLY" = 1 ] && { r_skip "failover tests (--check-only)"; return; }
  if [ "${#FAILS[@]}" -gt 0 ]; then r_skip "failover tests: earlier steps FAILED, fix those first (or use --no-failover)"; return; fi
  if [ "$ASSUME_YES" != 1 ] && [ -t 0 ]; then
    log "Failover tests start in 10 s. They power off pfSense MAIN, reboot the MikroTik, unplug virtual cables (~35 min for all). Ctrl-C now to stop; --no-failover skips them."
    sleep 10
  fi
  local out="$STATE_DIR/logs/failover-$RUN_TS.log" dir sc res
  bash "$KIT_DIR/scripts/failover-test.sh" $SCENARIOS 2>&1 | tee "$out"
  dir="$(sed -n 's/.*Report: \([^ ]*\)\/report.md.*/\1/p' "$out" | tail -1)"
  if [ -z "$dir" ] || [ ! -f "$dir/report.md" ]; then r_fail "failover run produced no report (see $out)"; return; fi
  while IFS='|' read -r _ sc res _; do
    sc="$(echo "$sc" | tr -d ' ')"; res="$(echo "$res" | tr -d ' ')"
    case "$sc" in ""|Scenario|---) continue;; esac
    case "$res" in
      PASS) if grep -q 'known design gap' "$dir/$sc/section.md" 2>/dev/null; then r_ok "failover $sc: PASS (only the known design gap failed, expected)"; else r_ok "failover $sc: PASS"; fi;;
      *) r_fail "failover $sc: $res (details: $dir/$sc/section.md)";;
    esac
  done < <(sed -n '/^## Summary/,$p' "$dir/report.md" | grep '^|')
  log "Report: $dir/report.md"
  log "letting the lab settle for 60 s"; sleep 60
}

# ---------------------------------------------------------------- Cloudflare quick tunnel (a 429 is only a warning)
tunnel_test() {
  hdr "Cloudflare quick tunnel -> panel webhook"
  [ "$NO_TUNNEL" = 1 ] && { r_skip "tunnel (--no-tunnel)"; return; }
  [ "$CHECK_ONLY" = 1 ] && { r_skip "tunnel (--check-only)"; return; }
  ct_running "$CT_CLOUDFLARED" || { r_warn "CT $CT_CLOUDFLARED is not running: tunnel not tested"; return; }
  pct exec "$CT_CLOUDFLARED" -- test -x /usr/local/bin/lab-quick-tunnel || { r_warn "lab-quick-tunnel is not installed (bash ./scripts/06-install-services.sh cloudflared)"; return; }
  local tl url="" i before after pid code hit=0
  tl="$(mktemp /tmp/quick-tunnel.XXXXXX)"
  before="$(pct exec "$CT_PANEL" -- sh -c 'wc -l < /var/log/panel-stub.log 2>/dev/null || echo 0' | tr -dc 0-9)"
  pct exec "$CT_CLOUDFLARED" -- /usr/local/bin/lab-quick-tunnel </dev/null >"$tl" 2>&1 &
  pid=$!
  for ((i=0;i<60;i+=2)); do
    url="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$tl" | grep -vE '//(api|www)\.trycloudflare\.com' | head -1)"
    [ -n "$url" ] && break
    grep -qE '429|Too Many Requests' "$tl" && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 2
  done
  if [ -z "$url" ]; then
    if grep -qE '429|Too Many Requests' "$tl"; then r_warn "Cloudflare quick tunnel: HTTP 429 (rate limit). Not fatal; retry later: bash ./scripts/all-in-one.sh finish --no-failover --no-snapshots --no-backup"
    else r_warn "Cloudflare quick tunnel gave no URL within 60 s ($(grep -iE 'error|ERR' "$tl" | head -1 | cut -c1-120))"; fi
  else
    log "tunnel URL: $url (public for a few seconds; it only reaches the placeholder panel)"
    for i in 1 2 3 4 5 6 7 8; do
      sleep 5
      code="$(curl -s -m 15 -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{"source":"all-in-one.sh","test":true}' "$url/webhook/paymongo" 2>/dev/null)"
      case "$code" in 2*) hit=1; break;; esac
    done
    if [ "$hit" = 1 ]; then
      after="$(pct exec "$CT_PANEL" -- sh -c 'wc -l < /var/log/panel-stub.log 2>/dev/null || echo 0' | tr -dc 0-9)"
      if [ "${after:-0}" -gt "${before:-0}" ] && pct exec "$CT_PANEL" -- tail -n 5 /var/log/panel-stub.log 2>/dev/null | grep -qi 'paymongo'; then
        r_ok "POST $url/webhook/paymongo -> HTTP $code and the panel stub logged it"
      else r_fail "webhook POST returned HTTP $code but panel-stub.log did not grow (pct exec $CT_PANEL -- tail /var/log/panel-stub.log)"; fi
    else r_warn "tunnel URL found but the webhook POST failed (last HTTP code: ${code:-none}; DNS for a new trycloudflare name can take a minute)"; fi
  fi
  kill "$pid" 2>/dev/null; pct exec "$CT_CLOUDFLARED" -- pkill -f 'cloudflared tunnel --no-autoupdate' >/dev/null 2>&1; wait "$pid" 2>/dev/null
  rm -f "$tl"
}

# ---------------------------------------------------------------- snapshots of every lab-* VM and CT
snap_exists_vm() { qm listsnapshot "$1" 2>/dev/null | awk -v n="$SNAP_NAME" '$1 ~ /->/ && $2==n {f=1} END{exit !f}'; }
snap_exists_ct() { pct listsnapshot "$1" 2>/dev/null | awk -v n="$SNAP_NAME" '$1 ~ /->/ && $2==n {f=1} END{exit !f}'; }
snapshot_all() {
  hdr "Snapshots '$SNAP_NAME' (VMs and CTs named lab-*)"
  [ "$NO_SNAP" = 1 ] && { r_skip "snapshots (--no-snapshots)"; return; }
  [ "$CHECK_ONLY" = 1 ] && { r_skip "snapshots (--check-only)"; return; }
  if [ "${#FAILS[@]}" -gt 0 ] && [ "$FORCE_SNAP" != 1 ]; then r_skip "snapshots: an earlier step FAILED, so no snapshot of a broken state (use --force-snapshots)"; return; fi
  local id kind name out made=0 had=0 bad=0
  while read -r kind id name; do
    [ -n "$id" ] || continue
    if "snap_exists_$kind" "$id"; then had=$((had+1)); r_skip "$kind $id $name already has snapshot $SNAP_NAME"; continue; fi
    if [ "$kind" = vm ]; then out="$(qm snapshot "$id" "$SNAP_NAME" --description "ISP lab kit all-in-one $RUN_TS" 2>&1)"
    else out="$(pct snapshot "$id" "$SNAP_NAME" --description "ISP lab kit all-in-one $RUN_TS" 2>&1)"; fi
    if "snap_exists_$kind" "$id"; then
      made=$((made+1))
      if printf '%s' "$out" | grep -qiE 'guest agent|guest-ping'; then r_warn "$kind $id $name: snapshot '$SNAP_NAME' created, but the QEMU guest agent is not running (not consistent with the guest's filesystem; harmless for a lab)"
      else r_fix "$kind $id $name: snapshot '$SNAP_NAME' created"; fi
    else
      bad=$((bad+1)); r_fail "$kind $id $name: snapshot failed: $(printf '%s' "$out" | tail -1 | cut -c1-140) (storage '$STORAGE' must support snapshots, e.g. local-lvm thin / ZFS)"
    fi
  done < <({ qm list 2>/dev/null | awk 'NR>1 && $2 ~ /^lab-/ {print "vm", $1, $2}'; pct list 2>/dev/null | awk 'NR>1 && $NF ~ /^lab-/ {print "ct", $1, $NF}'; })
  log "snapshots: $made created, $had already existed, $bad failed"
}

# ---------------------------------------------------------------- pfSense config backups
backup_pf() {
  hdr "pfSense config backups"
  [ "$NO_BACKUP" = 1 ] && { r_skip "backups (--no-backup)"; return; }
  [ "$CHECK_ONLY" = 1 ] && { r_skip "backups (--check-only)"; return; }
  local dir="$STATE_DIR/backups/$RUN_TS" u n ip vm f
  mkdir -p "$dir"; chmod 700 "$STATE_DIR/backups" "$dir"
  for u in "${PF_UNITS[@]}"; do
    IFS='|' read -r n ip vm <<< "$u"
    f="$dir/pf-$(echo "$n" | tr A-Z a-z)-config.xml"
    if pf_ssh "$ip" 'cat /cf/conf/config.xml' > "$f" 2>/dev/null && [ "$(wc -c < "$f")" -gt 2000 ] && tail -3 "$f" | grep -q '</pfsense>'; then
      chmod 600 "$f"; r_ok "pfSense $n config.xml saved: $f ($(wc -c < "$f") bytes)"
    else rm -f "$f"; r_fail "pfSense $n: could not copy /cf/conf/config.xml over SSH (see the SSH setup note above)"; fi
  done
  log "Backups contain password hashes: they stay root-only in $dir. Copy them off the box too:  scp -r root@192.168.100.2:$dir ."
}

# ---------------------------------------------------------------- Network Builder (optional web app)
netbuilder_step() {
  hdr "Network Builder web app"
  [ "$NO_NETBUILDER" = 1 ] && { r_skip "Network Builder (--no-netbuilder)"; return; }
  [ -f "$KIT_DIR/scripts/20-netbuilder.sh" ] || { r_skip "Network Builder: scripts/20-netbuilder.sh not in this kit"; return; }
  if [ "$CHECK_ONLY" = 1 ]; then
    systemctl is-active --quiet netbuilder && r_ok "Network Builder is running (127.0.0.1:8090)" || r_need "Network Builder not installed/running (bash ./scripts/20-netbuilder.sh)"
    return
  fi
  if   bash "$KIT_DIR/scripts/20-netbuilder.sh" 2>&1 | sed 's/^/        /'; [ "${PIPESTATUS[0]}" = 0 ]; then
    r_ok "Network Builder installed/updated: ssh -L 8090:127.0.0.1:8090 root@$(hostname -I | awk '{print $1}')  then http://localhost:8090"
  else r_warn "Network Builder did not start (journalctl -u netbuilder -n 50). The lab itself is not affected."; fi
}

# LibreNMS / LibreQoS are optional. finish only touches them once the guest exists.
optional_monitors() {
  hdr "LibreNMS and LibreQoS (only if already installed)"
  if [ "$NO_LIBRENMS" = 1 ]; then r_skip "LibreNMS (--no-librenms)"
  elif guest_exists_ct "$CT_LIBRENMS"; then
    if bash "$KIT_DIR/scripts/08-librenms.sh" ensure; then r_ok "LibreNMS CT $CT_LIBRENMS reconciled"
    else r_warn "LibreNMS reconcile had a problem (bash ./scripts/all-in-one.sh librenms)"; fi
  else r_skip "LibreNMS not installed (bash ./scripts/all-in-one.sh librenms)"; fi
  if [ "$NO_LIBREQOS" = 1 ]; then r_skip "LibreQoS (--no-libreqos)"
  elif guest_exists_vm "$VM_LQOS"; then
    if bash "$KIT_DIR/scripts/09-libreqos.sh" ensure; then r_ok "LibreQoS VM $VM_LQOS shaping files refreshed"
    else r_warn "LibreQoS refresh had a problem (bash ./scripts/all-in-one.sh libreqos)"; fi
  else r_skip "LibreQoS not installed (bash ./scripts/all-in-one.sh libreqos)"; fi
}

# ---------------------------------------------------------------- finish
finish() {
  ensure_guests
  fix_failover_script
  fix_vyos
  fix_mikrotik
  fix_freeradius
  fix_pfsense
  fix_subsim
  run_checks
  run_failover
  tunnel_test
  snapshot_all
  backup_pf
  optional_monitors
  netbuilder_step
}

# ---------------------------------------------------------------- build (from scratch)
BDONE="$STATE_DIR/build-done"; mkdir -p "$BDONE"
bstep() { # name description command...   (skipped when its marker exists; --redo repeats)
  local name="$1" desc="$2"; shift 2
  if [ -f "$BDONE/$name" ] && [ "$REDO" != 1 ]; then r_skip "$desc (done before; --redo repeats it)"; return 0; fi
  hdr "build: $desc"
  if "$@"; then touch "$BDONE/$name"; r_ok "$desc"; else r_fail "$desc"; summary; exit 1; fi
}
b_network() { bash "$KIT_DIR/scripts/01-host-network.sh" up --install && bash "$KIT_DIR/scripts/01-host-network.sh" persist; }
b_isos() {
  [ -f "$ISO_DIR/$PFSENSE_ISO" ] && return 0
  pause "The pfSense installer ISO is missing: $ISO_DIR/$PFSENSE_ISO" \
        "Download it (free Netgate store account, 'AMD64 ISO') or the offline pfSense CE 2.7.2 ISO (README step 7)," \
        "copy it to $ISO_DIR/ on this host (rename to $PFSENSE_ISO or set PFSENSE_ISO in lab.conf)."
  [ -f "$ISO_DIR/$PFSENSE_ISO" ] || { warn "still no $ISO_DIR/$PFSENSE_ISO"; return 1; }
}
b_pfsense() {
  local id n ip
  pct status $((CT_ISP_BASE+1)) | grep -q running || pct start $((CT_ISP_BASE+1))
  for id in "$VM_PF_MAIN" "$VM_PF_BKP"; do guest_running_vm "$id" || qm start "$id"; done
  if ! { ping -c1 -W2 "$PF_MAIN_SETUP_IP" >/dev/null 2>&1 && ping -c1 -W2 "$PF_BKP_SETUP_IP" >/dev/null 2>&1; }; then
    pause "Install and set up pfSense on BOTH edge VMs (about 1.5-2.5 h, README step 7)." \
          "  MAIN   : Proxmox > $VM_PF_MAIN > Console, follow configs/pfsense/01-edge-MAIN-steps.md (sections A-H and L)" \
          "  BACKUP : Proxmox > $VM_PF_BKP > Console, follow configs/pfsense/02-edge-BACKUP-steps.md" \
          "  SETUP IPs: MAIN $PF_MAIN_SETUP_IP/24, BACKUP $PF_BKP_SETUP_IP/24 (console menu option 2)." \
          "  Also enable SSH on both: console menu option 14 (Enable Secure Shell)." \
          "  Aliases, firewall rules, DNS forwarding and State Killing are applied for you afterwards (finish)."
  fi
  ping -c1 -W2 "$PF_MAIN_SETUP_IP" >/dev/null 2>&1 && ping -c1 -W2 "$PF_BKP_SETUP_IP" >/dev/null 2>&1 || { warn "MAIN/BACKUP do not answer ping on the SETUP IPs"; return 1; }
}
b_pfhome() {
  guest_running_vm "$VM_PF_HOME" || qm start "$VM_PF_HOME"
  ping -c1 -W2 "$PF_HOME_SETUP_IP" >/dev/null 2>&1 && return 0
  pause "Install and set up the HOME pfSense (VM $VM_PF_HOME): follow configs/pfsense/03-home-steps.md" \
        "  SETUP IP $PF_HOME_SETUP_IP/24 (console menu option 2), or restore the generated pf-home-with-rules.xml."
  ping -c1 -W2 "$PF_HOME_SETUP_IP" >/dev/null 2>&1
}
b_mikrotik() {
  guest_running_vm "$VM_MT" || qm start "$VM_MT"
  if ! ping -c1 -W2 "$MT_SETUP_IP" >/dev/null 2>&1; then
    wait_until 90 ping -c1 -W2 "$MT_SETUP_IP" || pause "MikroTik CHR console prep (README 8.1): Proxmox > $VM_MT > Console, login admin (no password), set a password, then:" \
        "  /ip address add address=$MT_SETUP_IP/24 interface=ether6      (the port with MAC $(mac_for "$VM_MT" 5))"
  fi
  bash "$KIT_DIR/scripts/07-push-configs.sh" render
  if [ -n "$(mt_radius_values)" ]; then log "MikroTik already has the lab config (/radius entry exists): not pushing again"; return 0; fi
  bash "$KIT_DIR/scripts/07-push-configs.sh" mikrotik
}
b_vyos() {
  guest_running_vm "$VM_VYOS" || qm start "$VM_VYOS"
  if ssh_lab "$VY" "sudo grep -q lab-er7206 /config/config.boot" 2>/dev/null; then log "VyOS already has the lab config: not pushing again"; return 0; fi
  if ! ping -c1 -W2 "$VYOS_SETUP_IP" >/dev/null 2>&1; then
    pause "VyOS console prep (README 10.1): Proxmox > $VM_VYOS > Console, login vyos/vyos, 'install image' (defaults), then" \
          "  'qm set $VM_VYOS --ide2 none' on this host, reboot the VM, and in VyOS:" \
          "    configure ; set interfaces ethernet eth3 address $VYOS_SETUP_IP/24 ; set service ssh ; commit ; save ; exit"
  fi
  bash "$KIT_DIR/scripts/07-push-configs.sh" vyos
}
b_subsim() { bash "$KIT_DIR/scripts/07-push-configs.sh" subsim; }
build() {
  hdr "build: preflight (changes nothing)"
  bash "$KIT_DIR/scripts/00-preflight.sh" || { r_fail "preflight reported problems (fix them, then run again)"; summary; exit 1; }
  bstep network   "host network (bridges, OVS, NAT)"       b_network
  bstep images    "download images"                          bash "$KIT_DIR/scripts/02-download-images.sh"
  bstep isos      "pfSense installer ISO present"            b_isos
  bstep vms       "create VMs"                               bash "$KIT_DIR/scripts/03-create-vms.sh"
  bstep cts       "create containers"                        bash "$KIT_DIR/scripts/04-create-cts.sh"
  bstep base      "ISP simulators, OLT stub, clients"        bash "$KIT_DIR/scripts/05-configure-base.sh"
  bstep services  "RADIUS, GenieACS, panel, Smokeping, Kuma, cloudflared" bash "$KIT_DIR/scripts/06-install-services.sh"
  bstep pfedge    "pfSense MAIN + BACKUP (manual install, then SSH)" b_pfsense
  bstep pfhome    "home pfSense (manual install)"            b_pfhome
  bstep mikrotik  "MikroTik CHR config"                      b_mikrotik
  bstep vyos      "VyOS config"                              b_vyos
  log "starting every remaining guest (lab-ctl.sh start)"; bash "$KIT_DIR/scripts/lab-ctl.sh" start
  bstep subsim    "subscriber simulator (BNG Blaster, pppd, cpe-sim)" b_subsim
  hdr "build done: now the same as 'finish' (live fixes, checks, failover, tunnel, snapshots, backups)"
  finish
}

# ---------------------------------------------------------------- rules: re-apply kit aliases + rules to edge MAIN (BACKUP by XMLRPC)
pf_home_state() { # IP -> prints "home_nets_alias h2_src h3_src" (ok|old|missing each)
  local st; st="$(pf_state "$1" check)"
  echo "$(kvget "$st" home_nets_alias) $(kvget "$st" h2_src) $(kvget "$st" h3_src)"
}
rules_apply() {
  local u n ip vm hs out dir f ok_all=1 todo i
  hdr "pfSense edge: re-apply kit aliases + firewall rules (HOME_NETS fix for H2/H3)"
  # 1. backup both units first
  dir="$STATE_DIR/backups/rules-$RUN_TS"; mkdir -p "$dir"; chmod 700 "$STATE_DIR/backups" "$dir"
  for u in "${PF_UNITS[@]}"; do
    IFS='|' read -r n ip vm <<< "$u"
    f="$dir/pf-$(echo "$n" | tr A-Z a-z)-config.xml"
    guest_running_vm "$vm" || { r_fail "VM $vm ($n) is not running"; ok_all=0; continue; }
    pf_connect "$ip" || { r_fail "pfSense $n: no SSH to root@$ip"; ok_all=0; continue; }
    if pf_ssh "$ip" 'cat /cf/conf/config.xml' > "$f" 2>/dev/null && [ "$(wc -c < "$f")" -gt 2000 ] && tail -3 "$f" | grep -q '</pfsense>'; then
      chmod 600 "$f"; r_ok "pfSense $n config.xml backup: $f ($(wc -c < "$f") bytes)"
    else rm -f "$f"; r_fail "pfSense $n: could not copy /cf/conf/config.xml (no backup = no change)"; ok_all=0; fi
  done
  [ "$ok_all" = 1 ] || { r_fail "stopping: both edge units must be reachable and backed up first"; return; }

  # 2. MAIN: dry run, then apply only if MAIN differs from the kit
  hs="$(pf_home_state "$PF_MAIN_SETUP_IP")"
  log "MAIN before: home_nets_alias/h2_src/h3_src = ${hs:-?}"
  pf_push "$PF_MAIN_SETUP_IP" "$KIT_DIR/configs/pfsense/apply-rules.php" /tmp/apply-rules.php || { r_fail "MAIN: could not upload apply-rules.php"; return; }
  out="$(pf_ssh "$PF_MAIN_SETUP_IP" 'php /tmp/apply-rules.php' 2>&1)"
  if ! printf '%s' "$out" | grep -q 'Validation: .*OK'; then
    r_fail "MAIN: apply-rules.php dry run did not validate: $(printf '%s' "$out" | grep -iE 'error|not found|ambiguous' | head -3 | tr '\n' ' ')"; return
  fi
  printf '%s\n' "$out" | grep -E '^(Aliases:|  (create|set)  +(HOME_NETS|H2_SRC|H3_SRC) |  changed existing: (HOME_NETS|H2_SRC|H3_SRC))' | sed 's/^/        /'
  todo="$(printf '%s\n' "$out" | sed -n 's/^Aliases: \([0-9]*\) to create, \([0-9]*\) to update.*/\1 \2/p')"
  if [ "$CHECK_ONLY" = 1 ]; then
    if [ "$hs" = "ok ok ok" ]; then r_ok "check-only: MAIN already has the HOME_NETS fix for H2/H3"
    else r_need "MAIN: H2/H3 not yet on HOME_NETS ($hs); run: bash ./scripts/all-in-one.sh rules"; fi
  elif [ "$hs" = "ok ok ok" ] && [ "${todo:-x}" = "0 0" ]; then
    r_skip "MAIN: kit aliases + rules already applied, config not written"
  else
    out="$(pf_ssh "$PF_MAIN_SETUP_IP" 'php /tmp/apply-rules.php apply' 2>&1)"
    if printf '%s' "$out" | grep -q 'Config written'; then r_fix "MAIN: kit aliases + rules written (previous version: Diagnostics > Backup & Restore > Config History; host backup: $dir)"
    else r_fail "MAIN: apply-rules.php apply failed: $(printf '%s' "$out" | grep -iE 'error|abort' | head -2 | tr '\n' ' ')"; return; fi
    hs="$(pf_home_state "$PF_MAIN_SETUP_IP")"
    if [ "$hs" = "ok ok ok" ]; then r_ok "MAIN: HOME_NETS = home VLANs 40,42,43,44,45,46 (/24); H2_SRC and H3_SRC = HOME_NETS + 10.41.0.4"
    else r_fail "MAIN: after apply, home_nets_alias/h2_src/h3_src = $hs"; fi
  fi

  # 3. BACKUP: rules/aliases are synced from MAIN (XMLRPC). Never edit BACKUP's rules by hand.
  if [ "$CHECK_ONLY" != 1 ]; then
    pf_ssh "$PF_MAIN_SETUP_IP" '/etc/rc.filter_synchronize' >/dev/null 2>&1 || true
  fi
  hs="$(pf_home_state "$PF_BKP_SETUP_IP")"
  if [ "$hs" != "ok ok ok" ] && [ "$CHECK_ONLY" != 1 ]; then
    log "BACKUP: waiting up to 60 s for XMLRPC sync from MAIN"
    for i in 1 2 3 4 5 6 7 8 9 10 11 12; do sleep 5; hs="$(pf_home_state "$PF_BKP_SETUP_IP")"; [ "$hs" = "ok ok ok" ] && break; done
  fi
  if [ "$hs" = "ok ok ok" ]; then r_ok "BACKUP: HOME_NETS / H2_SRC / H3_SRC match the kit (synced from MAIN)"
  elif [ "$CHECK_ONLY" = 1 ]; then r_need "BACKUP: home_nets_alias/h2_src/h3_src = ${hs:-?}"
  else r_warn "BACKUP: home_nets_alias/h2_src/h3_src = ${hs:-?} - on MAIN check System > High Avail. Sync (Synchronize Rules and Aliases ticked), then Status > Filter Reload"; fi
}
# ---------------------------------------------------------------- summary
summary() {
  local w f
  echo; printf '%s================ SUMMARY (%s) ================%s\n' "$C_BLU" "$MODE" "$C_OFF"
  printf '  ok: %s   fixed now: %s   skipped: %s   warnings: %s   FAILED: %s\n' "$N_OK" "$N_FIX" "$N_SKIP" "${#WARNS[@]}" "${#FAILS[@]}"
  for w in "${WARNS[@]}"; do printf '  %s[warn]%s %s\n' "$C_YEL" "$C_OFF" "$w"; done
  for f in "${FAILS[@]}"; do printf '  %s[FAIL]%s %s\n' "$C_RED" "$C_OFF" "$f"; done
  echo "  log: $LOGF"
  if [ "${#FAILS[@]}" = 0 ]; then printf '  %sALL GOOD%s\n' "$C_GRN" "$C_OFF"; else printf '  %sFix the [FAIL] lines above and run this script again (it only repeats what is still needed).%s\n' "$C_RED" "$C_OFF"; fi
}

case "$MODE" in
  finish) finish;;
  build)  build;;
  rules)  rules_apply;;
  librenms)
    if bash "$KIT_DIR/scripts/08-librenms.sh" install; then r_ok "LibreNMS"; else r_fail "LibreNMS (see the lines above)"; fi
    ;;
  libreqos)
    if bash "$KIT_DIR/scripts/09-libreqos.sh" "${LQOS_ACTION:-on}"; then r_ok "LibreQoS ${LQOS_ACTION:-on}"; else r_fail "LibreQoS ${LQOS_ACTION:-on} (see the lines above)"; fi
    ;;
esac
summary
[ "${#FAILS[@]}" = 0 ]
