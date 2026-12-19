#!/usr/bin/env bash
# Update this Proxmox host to the latest isp-lab-kit (branch main):
#   1. the kit scripts in /root/lab        (the kit's own "all-in-one.sh pull": keeps lab.conf, touches no guest)
#   2. the Network Builder web app          (only if it is already installed here; keeps its API token and login)
#   3. the topolab program                  (pipx, from the same branch)
# Safe to run again. It never creates, stops, restarts or changes a VM or container of the lab.
#
# Run it straight from GitHub (nothing to upload), as root on the Proxmox host:
#   bash <(curl -fsSL https://raw.githubusercontent.com/tsogs66/isp-lab-kit/main/scripts/update-proxmox.sh)            update everything
#   bash <(curl -fsSL https://raw.githubusercontent.com/tsogs66/isp-lab-kit/main/scripts/update-proxmox.sh) --check    only show what is installed and what main has
# or, from a checkout of the kit:  bash scripts/update-proxmox.sh [--check]
#   BRANCH=some-branch bash ...      use another branch instead of main
set -euo pipefail

REPO="${REPO:-tsogs66/isp-lab-kit}"
BRANCH="${BRANCH:-main}"
DEST="${DEST:-/root/lab}"
SRC="${SRC:-/root/isp-lab-kit-src}"
CHECK=0; [ "${1:-}" = "--check" ] && CHECK=1

say()  { printf '\n\033[36m== %s\033[0m\n' "$*"; }
ok()   { printf '\033[32m[ ok]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[warn]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run as root on the Proxmox host"
command -v git  >/dev/null || { [ $CHECK = 1 ] && warn "git is missing" || { apt-get update -qq && apt-get install -y -qq git; }; }
command -v curl >/dev/null || die "curl is missing (apt-get install curl)"

say "What is installed now"
[ -d "$SRC/.git" ] && echo "kit checkout : $(git -C "$SRC" log -1 --format='%h %s' 2>/dev/null)" || echo "kit checkout : none at $SRC (first pull will create it)"
[ -d "$DEST/scripts" ] && echo "kit in use   : $DEST" || echo "kit in use   : none at $DEST"
systemctl is-active --quiet netbuilder 2>/dev/null && echo "netbuilder   : running" || echo "netbuilder   : not installed or not running"
command -v topolab >/dev/null && echo "topolab      : $(topolab --version 2>/dev/null)" || echo "topolab      : not installed"
latest="$(git ls-remote "https://github.com/$REPO.git" "refs/heads/$BRANCH" 2>/dev/null | cut -c1-7 || true)"
echo "latest on $BRANCH: ${latest:-unknown (cannot reach GitHub, or the repository needs a login)}"
[ $CHECK = 1 ] && exit 0

say "1/3  Kit scripts ($DEST)"
if [ -r "$DEST/scripts/all-in-one.sh" ]; then
  bash "$DEST/scripts/all-in-one.sh" pull "$BRANCH" --dest "$DEST" --src "$SRC"
else
  bash <(curl -fsSL "https://raw.githubusercontent.com/$REPO/$BRANCH/scripts/all-in-one.sh") pull "$BRANCH" --dest "$DEST" --src "$SRC"
fi
ok "kit scripts are now at $(git -C "$SRC" log -1 --format='%h %s')"

say "2/3  Network Builder"
if systemctl cat netbuilder >/dev/null 2>&1; then
  ( cd "$DEST" && bash ./scripts/20-netbuilder.sh )
  systemctl is-active --quiet netbuilder && ok "Network Builder is running (127.0.0.1:8090)" || warn "Network Builder did not start: journalctl -u netbuilder -n 50"
else
  echo "not installed here, skipped (install it with: cd $DEST && bash ./scripts/20-netbuilder.sh)"
fi

say "3/3  topolab"
command -v python3 >/dev/null || die "python3 is missing"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || die "topolab needs Python 3.10 or newer (this host has $(python3 -V))"
command -v pipx >/dev/null || { apt-get update -qq && apt-get install -y -qq pipx; }
PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install --force "git+https://github.com/$REPO@$BRANCH#subdirectory=topolab"
ok "topolab $(topolab --version)"

say "Done"
echo "Start the topolab web UI when you want it:   topolab serve        (http://127.0.0.1:8080, reach it with an SSH tunnel)"
echo "Check the install again any time:            re-run this script with --check"
