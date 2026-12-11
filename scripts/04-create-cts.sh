#!/usr/bin/env bash
# Step 4: create the lab containers (unprivileged LXC, Debian 12). Safe to run again.
#   lab-ispN      ISP modem/upstream simulators (NAT to the real internet through the host)
#   lab-olt       OLT management stub on 10.22.0.2 (the real OLT cannot be emulated)
#   services      FreeRADIUS, GenieACS, ISP panel placeholder, Smokeping, Uptime Kuma, cloudflared (VLAN 60)
#   clients       home PC (40), IoT (44), guest (45), camera (42), lab PC (50), admin laptop (99)
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve; ensure_secrets
TPL="$(cat "$STATE_DIR/ct-template" 2>/dev/null)"; [ -n "$TPL" ] || die "Run 02-download-images.sh first."

ctmac() { mac_for "$1" "$2"; }
create_ct() { # id hostname cores mem disk_gb features nameserver  netargs...
  local id="$1" hn="$2" cores="$3" mem="$4" disk="$5" feat="$6" ns="$7"; shift 7
  if guest_exists_ct "$id"; then ok "CT $id ($hn) exists, skipped"; return; fi
  log "Creating CT $id $hn"
  run pct create "$id" "$TPL" --hostname "$hn" --cores "$cores" --memory "$mem" --swap 256 \
      --rootfs "$STORAGE:$disk" --unprivileged 1 --features "$feat" --onboot 0 --tags isp-lab \
      --nameserver "$ns" --searchdomain lab.local --ssh-public-keys "$LAB_KEY.pub" --password "$CT_ROOT_PASS" "$@"
}

GW_INET="${INET_CIDR%/*}"
for n in 1 2 3 4 5; do
  id=$((CT_ISP_BASE+n)); x=$((10+n))
  create_ct "$id" "lab-isp$n" 1 256 2 nesting=1 "$LAB_DNS_BOOT" \
    --net0 "name=eth0,bridge=$BR_INET,ip=${ISP_INET_IP_BASE}${n}/24,gw=$GW_INET,hwaddr=$(ctmac "$id" 0),firewall=0" \
    --net1 "name=eth1,bridge=$(isp_br "$n"),ip=192.168.$x.1/24,hwaddr=$(ctmac "$id" 1),firewall=0"
done

create_ct "$CT_OLT" lab-olt 1 128 2 nesting=1 "$MT_OLT_IP" \
  --net0 "name=eth0,bridge=$BR_OLT,ip=$OLT_IP/29,gw=$MT_OLT_IP,hwaddr=$(ctmac "$CT_OLT" 0),firewall=0"

for s in $SERVICES; do
  id="$(svc_ct "$s")"; ip="$(svc_ip "$s")"
  case "$s" in
    genieacs)  c=2; m=2048; d=8;  f="nesting=1" ;;
    kuma)      c=1; m=1024; d=8;  f="nesting=1,keyctl=1" ;;   # runs Docker
    librenms)  c=2; m=2048; d=16; f="nesting=1,keyctl=1" ;;   # Docker; scenario monitoring-librenms
    smokeping) c=1; m=512;  d=4;  f="nesting=1" ;;
    *)         c=1; m=512;  d=4;  f="nesting=1" ;;
  esac
  name="lab-$s"; [ "$s" = panel ] && name="lab-isp-panel"
  nets=(--net0 "name=eth0,bridge=$BR_SVC,tag=60,ip=$ip/24,gw=$SVC_GW,hwaddr=$(ctmac "$id" 0),firewall=0")
  # LibreNMS also sits on labjump so it can poll the Proxmox host (scenario monitoring-librenms).
  if [ "$s" = librenms ]; then
    nets+=(--net1 "name=eth1,bridge=$BR_JUMP,ip=${IP_LIBRENMS_SETUP}/24,hwaddr=$(ctmac "$id" 1),firewall=0")
  fi
  create_ct "$id" "$name" "$c" "$m" "$d" "$f" "$SVC_GW" "${nets[@]}"
done

create_ct "$CT_HOMEPC" lab-home-pc 1 256 2 nesting=1 10.40.0.1 --net0 "name=eth0,bridge=$BR_HOME,tag=40,ip=dhcp,hwaddr=$(ctmac "$CT_HOMEPC" 0),firewall=0"
create_ct "$CT_IOT"    lab-iot     1 256 2 nesting=1 10.44.0.1 --net0 "name=eth0,bridge=$BR_HOME,tag=44,ip=dhcp,hwaddr=$(ctmac "$CT_IOT" 0),firewall=0"
create_ct "$CT_OT"     lab-ot      1 256 2 nesting=1 10.46.0.1 --net0 "name=eth0,bridge=$BR_HOME,tag=46,ip=dhcp,hwaddr=$(ctmac "$CT_OT" 0),firewall=0"
create_ct "$CT_GUEST"  lab-guest   1 256 2 nesting=1 10.45.0.1 --net0 "name=eth0,bridge=$BR_HOME,tag=45,ip=dhcp,hwaddr=$(ctmac "$CT_GUEST" 0),firewall=0"
create_ct "$CT_CAM"    lab-camera  1 256 2 nesting=1 10.42.0.1 --net0 "name=eth0,bridge=$BR_CCTV,ip=dhcp,hwaddr=$(ctmac "$CT_CAM" 0),firewall=0"
create_ct "$CT_LABPC"  lab-lab-pc  1 256 2 nesting=1 10.51.0.1 --net0 "name=eth0,bridge=$BR_LABLAN,ip=dhcp,hwaddr=$(ctmac "$CT_LABPC" 0),firewall=0"
create_ct "$CT_ADMIN"  lab-admin   1 512 4 nesting=1 "$MGMT_GW" \
  --net0 "name=eth0,bridge=$BR_SWB,tag=99,ip=$IP_ADMIN/24,gw=$MGMT_GW,hwaddr=$(ctmac "$CT_ADMIN" 0),firewall=0" \
  --net1 "name=eth1,bridge=$BR_JUMP,ip=$ADMIN_SETUP_IP/24,hwaddr=$(ctmac "$CT_ADMIN" 1),firewall=0"

ok "Containers created (stopped). Root password for all lab CTs is CT_ROOT_PASS in $SECRETS"
