#!/usr/bin/env bash
# Bufferbloat grade runner (STUB for part 1). It only runs iperf3 and ping inside lab CTs; nothing is configured.
#   bash netbuilder/tools/bufferbloat-test.sh [client_ct] [isp_n] [seconds]
# Default: client lab-lab-pc (9750) -> lab-isp5 (9015, 192.168.15.1, the lab's tier-1 ISP), 20 s of load.
# Why lab-pc: edge rule L1 lets LAB_NETS reach PRIVATE_NETS, so it can reach the ISP sim's LAN address;
# the home VLANs cannot (H2 blocks private destinations).
# Needs: ISP_SHAPE=1 (otherwise there is no bottleneck) and iperf3 in both CTs.
# Output: added latency under load (download and upload) and the grade from netbuilder/backend/qos.py.
# Grades are approximate (Waveform-style). The real A+ has to be measured on the real ISP line.
. "$(dirname "$0")/../../scripts/lib/common.sh"
need_root; need_pve
CL="${1:-$CT_LABPC}"; N="${2:-5}"; T="${3:-20}"; SRV=$((CT_ISP_BASE+N)); IP="192.168.$((10+N)).1"
TMP="$(mktemp -d /tmp/bufferbloat.XXXXXX)"
[ "$ISP_SHAPE" = 1 ] || warn "ISP_SHAPE=0 in lab.conf: the ISP sims are not rate-limited, so there is no queue to measure"
for id in "$SRV" "$CL"; do
  pct exec "$id" -- sh -c 'command -v iperf3 >/dev/null' || { warn "CT $id has no iperf3 (install: apt-get install -y iperf3 inside it)"; exit 2; }
done
pct exec "$SRV" -- pkill iperf3 2>/dev/null; pct exec "$SRV" -- iperf3 -s -D
log "idle latency 10 s from CT $CL to $IP"
pct exec "$CL" -- ping -n -i 0.2 -w 10 "$IP" > "$TMP/idle.txt"
log "download load ${T}s (iperf3 -R -P4) while pinging"
pct exec "$CL" -- ping -n -i 0.2 -w "$T" "$IP" > "$TMP/load-down.txt" & P=$!
pct exec "$CL" -- iperf3 -c "$IP" -R -P 4 -t "$T" > "$TMP/iperf-down.txt" 2>&1; wait $P
log "upload load ${T}s (iperf3 -P4) while pinging"
pct exec "$CL" -- ping -n -i 0.2 -w "$T" "$IP" > "$TMP/load-up.txt" & P=$!
pct exec "$CL" -- iperf3 -c "$IP" -P 4 -t "$T" > "$TMP/iperf-up.txt" 2>&1; wait $P
pct exec "$SRV" -- pkill iperf3 2>/dev/null
python3 - "$TMP" "$KIT_DIR/netbuilder/backend" <<'PY'
import sys, json
sys.path.insert(0, sys.argv[2])
from qos import parse_ping, added_latency
d = sys.argv[1]
idle = parse_ping(open(d + "/idle.txt").read())
for k in ("down", "up"):
    print(k, json.dumps(added_latency(idle, parse_ping(open(d + "/load-%s.txt" % k).read()))))
PY
log "raw files: $TMP"
