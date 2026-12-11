#!/bin/bash
# Subscriber probe for failover-test.sh. Runs ON the subsim VM.
#
# A single `ping -I ppp0` for the whole scenario stays bound to the ifindex it
# opened. After a MikroTik reboot, pppd deletes ppp0 and creates a new one, and
# that ping keeps failing on the dead interface (mikrotik_reboot: "still down")
# even though the session is back. This loop sends one short ping per slot and
# resolves ppp0 again each time.
#
# A slow timeout (ping -W 1) covers several 0.2 s slots. Those extra slots are
# counted as losses so ana_ping's (longest gap * PING_INTERVAL) stays the real
# outage, not "one sample per second".
#
# Usage: ppp-probe.sh DURATION_SECONDS INTERVAL_SECONDS TARGET
# Output matches the lines ana_ping() already scores (icmp_seq + a summary).
set +e
dur="${1:?duration}"
iv="${2:?interval}"
target="${3:?target}"
iv_ns=$(awk -v v="$iv" 'BEGIN{printf "%d", (v * 1000000000)}')
dur_ns=$(awk -v v="$dur" 'BEGIN{printf "%d", (v * 1000000000)}')
[ "${iv_ns:-0}" -gt 0 ] || iv_ns=200000000
[ "${dur_ns:-0}" -gt 0 ] || dur_ns=1000000000
start_ns=$(date +%s%N)
end_ns=$((start_ns + dur_ns))
seqn=0
trap 'printf "%d packets transmitted, 0 received, 0%% packet loss, time 0ms\n" "$seqn"' EXIT
while [ "$(date +%s%N)" -lt "$end_ns" ]; do
  seqn=$((seqn + 1))
  t0=$(date +%s%N)
  if ip link show ppp0 >/dev/null 2>&1 && ping -n -c 1 -W 1 -I ppp0 "$target" >/dev/null 2>&1; then
    printf '64 bytes from %s: icmp_seq=%s ttl=64 time=1.00 ms\n' "$target" "$seqn"
  fi
  t1=$(date +%s%N)
  elapsed=$((t1 - t0))
  [ "$elapsed" -lt 0 ] && elapsed=0
  slots=$((elapsed / iv_ns))
  if [ "$slots" -gt 1 ]; then
    seqn=$((seqn + slots - 1))
  fi
  now=$(date +%s%N)
  used=$((elapsed % iv_ns))
  rem=$((iv_ns - used))
  if [ "$rem" -gt 20000000 ] && [ $((now + rem)) -lt "$end_ns" ]; then
    sec=$(awk -v n="$rem" 'BEGIN{printf "%.3f", n/1000000000}')
    sleep "$sec"
  fi
done
