#!/bin/bash
# Finds the subsim NICs by MAC (deterministic lab MACs) and creates the "subscriber side" VLANs.
#   pon1 = BNG Blaster NIC (raw, no IP)   pon2 = Linux clients NIC with pon2.20 (PPPoE) and pon2.23 (ONU-MGMT)
set -e
MAC1="$1"; MAC2="$2"
rename() { local mac="$1" new="$2" cur; cur=$(ip -o link | awk -v m="$mac" 'tolower($0) ~ tolower(m) {sub(":","",$2); print $2; exit}')
  [ -z "$cur" ] && { echo "no NIC with MAC $mac"; exit 1; }
  [ "$cur" = "$new" ] || { ip link set "$cur" down; ip link set "$cur" name "$new"; }
  ip link set "$new" up mtu 1500; }
rename "$MAC1" pon1
rename "$MAC2" pon2
ip link show pon2.20 >/dev/null 2>&1 || ip link add link pon2 name pon2.20 type vlan id 20
ip link show pon2.23 >/dev/null 2>&1 || ip link add link pon2 name pon2.23 type vlan id 23
ip link set pon2.20 up; ip link set pon2.23 up
echo "pon1 (BNG Blaster), pon2.20 (pppd), pon2.23 (CPE sims) ready"
