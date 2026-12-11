#!/bin/sh
# Fetch the real pfSense 2.7.2 sources the mock reuses, then extract the helper functions.
set -e
D=${1:-/tmp/pf-src}
mkdir -p "$D"
for f in config.lib.inc xmlparse.inc util.inc globals.inc; do
  curl -sfL -o "$D/$f" "https://raw.githubusercontent.com/pfsense/pfsense/RELENG_2_7_2/src/etc/inc/$f"
done
python3 "$(dirname "$0")/extract-real.py" "$D"
