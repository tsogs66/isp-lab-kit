#!/usr/bin/env bash
# Shared helpers for the ISP lab kit. Sourced, not run.
# shellcheck disable=SC2034  # many variables are used by the scripts that source this file
set -o pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CONF="${LAB_CONF:-$KIT_DIR/lab.conf}"
# shellcheck source=../../lab.conf
. "$CONF"
# Defaults for settings added after a host's lab.conf was first written (pull/update appends them).
: "${BR_QOS:=labqos}"
: "${VM_LQOS:=9034}"
: "${IP_LQOS_SETUP:=172.31.254.34}"
: "${IP_LIBRENMS_SETUP:=172.31.254.32}"
: "${LQOS_CORES:=2}"
: "${LQOS_MEM:=4096}"
: "${LQOS_DISK:=16}"
: "${LQOS_MAX_DEVICES:=1000}"
: "${LQOS_WEB_PORT:=9123}"
: "${LIBRENMS_WEB_PORT:=8000}"
: "${UBUNTU_CLOUD_URL:=https://cloud-images.ubuntu.com/releases/24.04/release/ubuntu-24.04-server-cloudimg-amd64.img}"
: "${LQOS_DEB_URL:=https://download.libreqos.com/libreqos_2.2.202608181534-1_amd64.deb}"

C_RED=$'\e[31m'; C_GRN=$'\e[32m'; C_YEL=$'\e[33m'; C_BLU=$'\e[36m'; C_OFF=$'\e[0m'
log()  { printf '%s[lab]%s %s\n' "$C_BLU" "$C_OFF" "$*"; }
ok()   { printf '%s[ ok]%s %s\n' "$C_GRN" "$C_OFF" "$*"; }
warn() { printf '%s[warn]%s %s\n' "$C_YEL" "$C_OFF" "$*" >&2; }
die()  { printf '%s[FAIL]%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; exit 1; }

DRY_RUN="${DRY_RUN:-0}"
run() { if [ "$DRY_RUN" = 1 ]; then echo "DRY: $*"; else "$@"; fi; }

need_root() { [ "$(id -u)" = 0 ] || die "Run as root on the Proxmox host."; }
need_pve()  { command -v qm >/dev/null && command -v pct >/dev/null || die "qm/pct not found: this must run on a Proxmox VE host."; }

mkdir -p "$STATE_DIR" 2>/dev/null || true
SECRETS="$STATE_DIR/secrets.env"
LAB_KEY="$STATE_DIR/isp-lab_rsa"
KNOWN="$STATE_DIR/known_hosts"
SSH_OPTS=(-i "$LAB_KEY" -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$KNOWN" -o ConnectTimeout=4 -o BatchMode=yes -o LogLevel=ERROR)

# Lab secrets are generated once and kept in $STATE_DIR (root only). Never reuse production secrets here.
ensure_secrets() {
  if [ ! -f "$SECRETS" ]; then
    umask 077
    {
      echo "RADIUS_SECRET=$(openssl rand -hex 12)"
      echo "CARP_PASS=$(openssl rand -hex 12)"
      echo "PANEL_API_PASS=$(openssl rand -hex 12)"
      echo "ACS_CWMP_PASS=$(openssl rand -hex 12)"
      echo "CT_ROOT_PASS=$(openssl rand -hex 10)"
      echo "SUB_PASS=lab123"
    } > "$SECRETS"
    log "Created lab secrets in $SECRETS"
  fi
  # Keys added after the first install. Values are written once and never printed.
  _lab_secret() {
    local k="$1" v="$2"
    grep -q "^${k}=" "$SECRETS" && return 0
    [ -s "$SECRETS" ] && [ -n "$(tail -c1 "$SECRETS" 2>/dev/null)" ] && echo >> "$SECRETS"
    printf '%s=%s\n' "$k" "$v" >> "$SECRETS"
  }
  _lab_secret SNMP_RO "$(openssl rand -hex 8)"
  _lab_secret SNMP_V3_USER librenms
  _lab_secret SNMP_V3_AUTH "$(openssl rand -hex 12)"
  _lab_secret SNMP_V3_PRIV "$(openssl rand -hex 12)"
  _lab_secret LIBRENMS_ADMIN_USER admin
  _lab_secret LIBRENMS_ADMIN_PASS "$(openssl rand -hex 12)"
  unset -f _lab_secret
  # shellcheck disable=SC1090
  . "$SECRETS"
  if [ ! -f "$LAB_KEY" ]; then
    ssh-keygen -q -t rsa -b 4096 -N '' -C isp-lab -f "$LAB_KEY"
    log "Created lab SSH key $LAB_KEY (RSA, accepted by RouterOS, VyOS and Debian)"
  fi
}

# Deterministic MAC per guest NIC: 02:1A:<vmid digits>:00:<nic>, e.g. 9031 net2 -> 02:1A:90:31:00:02
mac_for() { local id="$1" idx="$2"; printf '02:1A:%s:%s:00:%02d' "${id:0:2}" "${id:2:2}" "$idx"; }

isp_br()  { echo "${BR_ISP_PREFIX}$1"; }

# ---- NIC inventory: "index|bridge|extra qm options" ----------------------
vm_nics() {
  case "$1" in
    "$VM_PF_MAIN"|"$VM_PF_BKP")
      local n; for n in 1 2 3 4 5; do echo "$((n-1))|$(isp_br "$n")|"; done
      echo "5|$BR_SYNC1|"; echo "6|$BR_SYNC2|"
      echo "7|$BR_SWA|trunks=$TRUNK_PF"; echo "8|$BR_SWB|trunks=$TRUNK_PF"
      echo "9|$BR_JUMP|" ;;
    "$VM_PF_HOME")
      echo "0|$BR_SWA|tag=41"; echo "1|$BR_SWB|tag=41"
      echo "2|$BR_HOME|trunks=$TRUNK_HOME"; echo "3|$BR_CCTV|"; echo "4|$BR_JUMP|" ;;
    "$VM_MT")
      echo "0|$BR_SWA|tag=21"; echo "1|$BR_SWB|tag=21"
      echo "2|$BR_PON|"; echo "3|$BR_PON|"; echo "4|$BR_OLT|"; echo "5|$BR_JUMP|" ;;
    "$VM_VYOS")
      echo "0|$BR_SWA|tag=51"; echo "1|$BR_SWB|tag=52"; echo "2|$BR_LABLAN|"; echo "3|$BR_JUMP|" ;;
    "$VM_SUBSIM")
      echo "0|$BR_JUMP|"; echo "1|$BR_PON|"; echo "2|$BR_PON|" ;;
  esac
}
ALL_VMS() { echo "$VM_PF_MAIN $VM_PF_BKP $VM_MT $VM_SUBSIM $VM_PF_HOME $VM_VYOS"; }
svc_ct() { case "$1" in radius) echo "$CT_RADIUS";; genieacs) echo "$CT_GENIEACS";; panel) echo "$CT_PANEL";;
  smokeping) echo "$CT_SMOKEPING";; kuma) echo "$CT_KUMA";; cloudflared) echo "$CT_CLOUDFLARED";; librenms) echo "$CT_LIBRENMS";; esac; }
svc_ip() { case "$1" in radius) echo "$IP_RADIUS";; genieacs) echo "$IP_GENIEACS";; panel) echo "$IP_PANEL";;
  smokeping) echo "$IP_SMOKEPING";; kuma) echo "$IP_KUMA";; cloudflared) echo "$IP_CLOUDFLARED";; librenms) echo "$IP_LIBRENMS";; esac; }
ALL_CTS() {
  local n s out=""
  for n in 1 2 3 4 5; do out+="$((CT_ISP_BASE+n)) "; done
  out+="$CT_OLT "
  for s in $SERVICES; do out+="$(svc_ct "$s") "; done
  out+="$CT_HOMEPC $CT_CAM $CT_IOT $CT_GUEST $CT_OT $CT_LABPC $CT_ADMIN"
  echo "$out"
}

guest_exists_vm() { qm status "$1" >/dev/null 2>&1; }
guest_exists_ct() { pct status "$1" >/dev/null 2>&1; }

# Set link up/down on a VM NIC (like pulling a cable) and keep the rest of the netX string.
vm_link() {
  local id="$1" idx="$2" state="$3" cur
  cur="$(qm config "$id" | awk -v k="net$idx:" '$1==k{print $2}')"
  [ -n "$cur" ] || { warn "VM $id has no net$idx"; return 1; }
  cur="$(echo "$cur" | sed -E 's/,link_down=[01]//')"
  [ "$state" = down ] && cur="$cur,link_down=1"
  run qm set "$id" --"net$idx" "$cur" >/dev/null
}
# Every VM NIC whose *live* qm config sits on a given bridge.
# Live, not the planned map: LibreQoS moves MikroTik ether1 from labswa onto labqos,
# and swa_down must pull the NIC that is actually on SW-A (the LibreQoS edge leg).
_vm_nics_on_bridge_one() {
  local id="$1" br="$2" line idx rest b
  qm config "$id" 2>/dev/null | while IFS= read -r line; do
    case "$line" in
      net[0-9]:*|net[0-9][0-9]:*) ;;
      *) continue ;;
    esac
    idx="${line%%:*}"; idx="${idx#net}"
    rest="${line#*: }"
    b="$(printf '%s\n' "$rest" | tr ',' '\n' | sed -n 's/^bridge=//p' | head -1)"
    [ "$b" = "$br" ] && echo "$id $idx"
  done
}
vm_nics_on_bridge() {
  local br="$1" id
  for id in $(ALL_VMS); do
    guest_exists_vm "$id" || continue
    _vm_nics_on_bridge_one "$id" "$br"
  done
  if [ -n "${VM_LQOS:-}" ] && guest_exists_vm "$VM_LQOS"; then
    _vm_nics_on_bridge_one "$VM_LQOS" "$br"
  fi
}

ct_running() { pct status "$1" 2>/dev/null | grep -q running; }
ct_exec() { local id="$1"; shift; pct exec "$id" -- "$@"; }
wait_ct_net() { # wait until a CT can reach an IP
  local id="$1" ip="$2" t="${3:-60}" i
  for ((i=0;i<t;i++)); do ct_exec "$id" ping -c1 -W1 "$ip" >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}
ssh_lab() { local host="$1"; shift; ssh "${SSH_OPTS[@]}" "$host" "$@"; }

# Run a command inside a CT while its eth0 is temporarily moved to the host NAT bridge
# (used to apt-get install packages before the lab routing exists). The original NIC is restored after.
ct_with_internet() {
  local id="$1"; shift
  local orig ns mac rc=0 gw="${INET_CIDR%/*}"
  local saved="$STATE_DIR/ct-net0-$id"
  orig="$(pct config "$id" | awk '/^net0:/{print $2}')"
  ns="$(pct config "$id" | awk '/^nameserver:/{print $2}')"
  # remember the real NIC once; if an earlier run died while on $BR_INET, restore from that copy
  if [[ "$orig" == *"bridge=$BR_INET,"* ]]; then
    [ -s "$saved" ] || die "CT $id net0 is still on $BR_INET and no saved original exists; fix it with pct set $id --net0 ..."
    orig="$(sed -n 1p "$saved")"; ns="$(sed -n 2p "$saved")"
  else
    mkdir -p "$STATE_DIR"; printf '%s\n%s\n' "$orig" "$ns" > "$saved"
  fi
  mac="$(echo "$orig" | grep -o 'hwaddr=[^,]*' | cut -d= -f2)"
  # stop first: hot-swapping a running DHCP NIC to static can fail with "Nexthop has invalid gateway"
  ct_running "$id" && pct stop "$id"
  pct set "$id" --net0 "name=eth0,bridge=$BR_INET,ip=$LAB_BOOT_IP,gw=$gw,hwaddr=$mac,firewall=0" --nameserver "$LAB_DNS_BOOT"
  pct start "$id"
  wait_ct_net "$id" "$LAB_DNS_BOOT" 60 || { warn "CT $id has no internet via $BR_INET"; rc=1; }
  ct_exec "$id" sh -c "echo nameserver $LAB_DNS_BOOT > /etc/resolv.conf"   # running CTs keep their old resolv.conf
  [ $rc = 0 ] && { "$@" || rc=$?; }
  # stop before restoring: a hot-swap on a running CT can leave the boot IP and route live
  pct stop "$id"
  pct set "$id" --net0 "$orig" ${ns:+--nameserver "$ns"}
  pct start "$id"
  return $rc
}
# copy a file into a CT and set its mode
ct_push() { local id="$1" src="$2" dst="$3" mode="${4:-0644}"; pct push "$id" "$src" "$dst" --perms "$mode"; }
apt_in() { local id="$1"; shift; ct_exec "$id" bash -c "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends $* >/dev/null"; }

# Render a template: replaces @@NAME@@ with the value of shell variable NAME
render() {
  local src="$1" dst="$2" line out var
  out="$(cat "$src")"
  for var in $(grep -o '@@[A-Z0-9_]*@@' "$src" | sort -u | tr -d @); do
    [ -n "${!var+x}" ] || die "render: variable $var used in $src is not set"
    out="${out//@@${var}@@/${!var}}"
  done
  printf '%s\n' "$out" > "$dst"
}
RENDER_DIR="$STATE_DIR/rendered"
