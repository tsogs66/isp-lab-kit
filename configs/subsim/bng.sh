#!/bin/bash
# BNG Blaster wrapper:  bng.sh start pppoe|ipoe | stop | status | report
CFG=/opt/lab/bngblaster
SOCK=/run/bngblaster.sock
case "${1:-status}" in
  start)
    t="${2:-pppoe}"
    pgrep -x bngblaster >/dev/null && { echo "already running"; exit 0; }
    nohup bngblaster -C "$CFG/$t.json" -S "$SOCK" -L "/var/log/bngblaster-$t.log" -J "/var/log/bngblaster-$t-report.json" \
          -j sessions >/var/log/bngblaster-$t.out 2>&1 &
    sleep 2; echo "BNG Blaster $t started (log /var/log/bngblaster-$t.log)";;
  stop)   pkill -INT -x bngblaster; sleep 2; echo stopped;;
  status) bngblaster-cli "$SOCK" session-counters 2>/dev/null || echo '{"status":"not running"}';;
  count)  bngblaster-cli "$SOCK" session-counters 2>/dev/null | grep -o '"sessions-established": *[0-9]*' | grep -o '[0-9]*$' || echo 0;;
  report) ls -1 /var/log/bngblaster-*-report.json 2>/dev/null;;
esac
