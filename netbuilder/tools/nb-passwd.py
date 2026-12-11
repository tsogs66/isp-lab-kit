#!/usr/bin/env python3
"""Set the Network Builder login password (stores only a scrypt hash).

  python3 nb-passwd.py --file /etc/netbuilder/auth.json [--user admin]      # asks twice, nothing is echoed
  printf '%s\n' "$PW" | python3 nb-passwd.py --file F --stdin               # for scripts and tests
Run on the Proxmox host through:  bash ./scripts/20-netbuilder.sh passwd
"""
import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))
from auth import MIN_LEN, write_auth_file  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--file", required=True)
ap.add_argument("--user", default="admin")
ap.add_argument("--stdin", action="store_true", help="read the password from the first line of stdin")
a = ap.parse_args()
if a.stdin:
    pw = sys.stdin.readline().rstrip("\n")
else:
    pw = getpass.getpass("New Network Builder password for '%s' (min %d characters): " % (a.user, MIN_LEN))
    if getpass.getpass("Type it again: ") != pw:
        sys.exit("passwords do not match; nothing changed")
try:
    write_auth_file(a.file, a.user, pw)
except ValueError as e:
    sys.exit(str(e) + "; nothing changed")
print("Password set for user '%s' (scrypt hash in %s)." % (a.user, a.file))
