#!/bin/bash
# Simulated Huawei HG8145X6-10 ONTs on VLAN 23 (ONU-MGMT), each in its own network namespace with its
# own MAC and its own DHCP lease from the MikroTik (10.23.0.10-10.23.15.250), informing GenieACS
# at http://10.60.0.41:7547 - the same path a real ONT uses (MikroTik forward + pfSense M4).
#   cpe-sim.sh start [N] | stop | status
set -u
PARENT="${LAB_CLI_IF:-pon2}.23"
ACS="${ACS_URL:-http://10.60.0.41:7547/}"
MODEL=/opt/genieacs-sim/hg8145x6-10.csv
N="${2:-5}"
case "${1:-status}" in
  start)
    ip link show "$PARENT" >/dev/null 2>&1 || { echo "$PARENT missing (lab-vlans service)"; exit 1; }
    for i in $(seq 1 "$N"); do
      ns=cpe$i
      ip netns list | grep -qw "$ns" && continue
      ip netns add "$ns"
      ip link add "mv$i" link "$PARENT" type macvlan mode bridge
      ip link set "mv$i" address "$(printf '02:1A:23:00:%02X:%02X' $((i/256)) $((i%256)))"
      ip link set "mv$i" netns "$ns"
      ip netns exec "$ns" ip link set lo up
      ip netns exec "$ns" ip link set "mv$i" up
      ip netns exec "$ns" dhclient -1 -pf "/run/dhclient-$ns.pid" -lf "/var/lib/dhcp/dhclient-$ns.leases" "mv$i" || { echo "cpe$i: no DHCP lease on VLAN 23"; continue; }
      ipaddr=$(ip netns exec "$ns" ip -4 -o addr show "mv$i" | awk '{print $4}')
      # serial offset i -> serial 00000i; CR_PORT=7547 like a real ONT (patched simulator)
      ip netns exec "$ns" env CR_PORT=7547 nohup /opt/genieacs-sim/genieacs-sim -u "$ACS" -m "$MODEL" -p 1 -s "$i" \
          > "/var/log/cpe$i.log" 2>&1 &
      echo "cpe$i started ($ipaddr)"
    done ;;
  stop)
    pkill -f genieacs-sim || true
    for ns in $(ip netns list | awk '/^cpe/{print $1}'); do
      [ -f "/run/dhclient-$ns.pid" ] && ip netns exec "$ns" dhclient -r -pf "/run/dhclient-$ns.pid" >/dev/null 2>&1
      ip netns del "$ns"
    done
    echo stopped ;;
  status)
    for ns in $(ip netns list | awk '/^cpe/{print $1}'); do
      printf '%-6s %s  %s\n' "$ns" "$(ip netns exec "$ns" ip -4 -o addr | awk '/mv/{print $4}')" "$(tail -1 /var/log/$ns.log 2>/dev/null)"
    done ;;
esac
