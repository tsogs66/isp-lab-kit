#!/usr/bin/env bash
# Step 20 (optional): install the Network Builder web app on this Proxmox host. Safe to run again.
#   bash ./scripts/20-netbuilder.sh            install or update (keeps the API token)
#   bash ./scripts/20-netbuilder.sh status     show service, token and ACLs
#   bash ./scripts/20-netbuilder.sh remove     stop and remove the service, token, roles and ACLs (keeps the logs)
#   bash ./scripts/20-netbuilder.sh passwd     set or change the web login password (asks twice, never echoed)
#
# Why a host systemd service (not a CT): the health checks need the host itself (pct exec, the lab SSH key in
# /var/lib/isp-lab, failover-test.sh) and the Proxmox API is local. A CT would need root SSH back into the host.
# The service runs as the unprivileged user "netbuilder", listens on 127.0.0.1:8090 only (reach it with an SSH
# tunnel, like the pfSense GUIs), talks to Proxmox with a least-privilege API token that only sees lab guests
# and lab bridges, and runs health checks through one sudo-whitelisted wrapper.
#
# Options (environment):
#   NB_PORT=8090        listen port (127.0.0.1 only)
#   NB_ALLOW_EDIT=1     0 = view only: the app never changes a cable, and the token gets no VM.Config.Network
#   NB_POWER=0          1 = grant VM.PowerMgmt on lab guests so Command Center can start/stop/reboot/shutdown them
#   NB_PVE_VERIFY=1     0 = do not verify the Proxmox API certificate (only if the CA check fails)
#   NB_TERMINAL=1       0 = no web terminal at all (no SSH, no consoles)
#   NB_TERMINAL_ROOT=1  0 = SSH only: no root consoles (qm terminal / pct enter) and no console sudoers line
#   NB_POOL=0           1 = create the Proxmox pool "isplab" and put the lab guests in it (opt-in; ACLs stay per guest)
#   NB_AUDIT_LOG=/var/log/netbuilder-audit.log   login + terminal audit log (JSON lines, no secrets, no keystrokes)
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve

NB_PORT="${NB_PORT:-8090}"; NB_ALLOW_EDIT="${NB_ALLOW_EDIT:-1}"; NB_POWER="${NB_POWER:-0}"; NB_PVE_VERIFY="${NB_PVE_VERIFY:-1}"
NB_TERMINAL="${NB_TERMINAL:-1}"; NB_TERMINAL_ROOT="${NB_TERMINAL_ROOT:-1}"; NB_POOL="${NB_POOL:-0}"; NB_AUDIT_LOG="${NB_AUDIT_LOG:-/var/log/netbuilder-audit.log}"
NB_USER=netbuilder; PVE_USER="netbuilder@pve"; TOKEN_ID=app
APP=/opt/netbuilder; ETC=/etc/netbuilder; VAR=/var/lib/netbuilder; LOGF=/var/log/netbuilder-actions.log
TOKEN_FILE="$ETC/pve-token"; UNIT=/etc/systemd/system/netbuilder.service; AUTH_FILE="$ETC/auth.json"; POOL=isplab
LAB_BRIDGES=("$BR_INET" "$BR_JUMP" "$BR_SWA" "$BR_SWB" "$BR_SVC" "$BR_SYNC1" "$BR_SYNC2" "$BR_PON" "$BR_OLT" "$BR_HOME" "$BR_CCTV" "$BR_LABLAN")
for n in 1 2 3 4 5; do LAB_BRIDGES+=("$(isp_br "$n")"); done
# lab guests = VMID 9000-9799 AND name lab-*  (the same rule the app enforces)
lab_guests() { { qm list 2>/dev/null | awk 'NR>1{print $1, $2}'; pct list 2>/dev/null | awk 'NR>1{print $1, $NF}'; } |
  awk '$1>=9000 && $1<=9799 && $2 ~ /^lab-/ {print $1}' | sort -n; }

do_status() {
  systemctl --no-pager status netbuilder 2>/dev/null | head -5 || true
  if [ -f "$AUTH_FILE" ]; then echo "web login: set ($AUTH_FILE, scrypt hash)"; else echo "web login: NOT SET -> bash ./scripts/20-netbuilder.sh passwd"; fi
  grep -E '^NB_(TERMINAL|TERMINAL_ROOT|ALLOW_EDIT|AUDIT_LOG|POWER)=' "$ETC/netbuilder.env" 2>/dev/null || true
  [ -f /etc/sudoers.d/netbuilder ] && sed -n 's/^\(netbuilder.*\)$/sudoers: \1/p' /etc/sudoers.d/netbuilder
  [ -f "$NB_AUDIT_LOG" ] && echo "audit log: $NB_AUDIT_LOG ($(wc -l < "$NB_AUDIT_LOG") events)"
  pveum pool list 2>/dev/null | grep -qw "$POOL" && echo "pool $POOL: present" || echo "pool $POOL: not created (NB_POOL=1 to create)"
  pveum user token list "$PVE_USER" 2>/dev/null || echo "no token"
  pveum acl list 2>/dev/null | grep -F "$PVE_USER" || echo "no ACLs"
  [ -f "$TOKEN_FILE" ] && ls -l "$TOKEN_FILE"
}

do_remove() {
  systemctl disable --now netbuilder 2>/dev/null || true
  rm -f "$UNIT" /etc/sudoers.d/netbuilder /usr/local/sbin/netbuilder-check /usr/local/sbin/netbuilder-console; systemctl daemon-reload
  pveum user delete "$PVE_USER" 2>/dev/null && ok "removed $PVE_USER (its token and ACLs go with it)"
  for r in NetBuilderAudit NetBuilderCable NetBuilderBridge; do pveum role delete "$r" 2>/dev/null || true; done
  rm -rf "$APP" "$TOKEN_FILE"
  ok "Network Builder removed. Kept: $LOGF, $NB_AUDIT_LOG, $VAR (topology, recordings), $ETC/netbuilder.env, $AUTH_FILE"
  pveum pool list 2>/dev/null | grep -qw "$POOL" && echo "  Pool $POOL was kept (it holds lab guests). To delete it: remove its members in the GUI, then: pveum pool delete $POOL"
  true
}

do_passwd() {
  [ -f "$APP/tools/nb-passwd.py" ] || die "Network Builder is not installed yet: run bash ./scripts/20-netbuilder.sh first"
  install -d -m 0750 -o root -g "$NB_USER" "$ETC"
  python3 "$APP/tools/nb-passwd.py" --file "$AUTH_FILE" --user "${NB_LOGIN_USER:-admin}" || die "password not changed"
  chown root:"$NB_USER" "$AUTH_FILE"; chmod 0640 "$AUTH_FILE"
  ok "web login password set (scrypt hash in $AUTH_FILE; the password itself is not stored or printed)"
  echo "  Open sessions stay valid until they expire. To log everyone out now: systemctl restart netbuilder"
}

do_pool() {
  pveum pool list 2>/dev/null | grep -qw "$POOL" || pveum pool add "$POOL" --comment "ISP lab guests (VMID 9000-9799, name lab-*)" || { warn "could not create pool $POOL"; return 0; }
  local ids; ids="$(lab_guests | paste -sd, -)"
  [ -n "$ids" ] && pveum pool modify "$POOL" --vms "$ids" >/dev/null 2>&1 && ok "pool $POOL: lab guests $ids" || warn "pool $POOL: could not add guests ($ids)"
}

role_set() { # name privs
  if pveum role list --output-format json 2>/dev/null | grep -q "\"roleid\":\"$1\""; then pveum role modify "$1" -privs "$2"
  else pveum role add "$1" -privs "$2"; fi
}

do_install() {
  log "Network Builder: packages"
  local pk=() p
  for p in python3-fastapi python3-uvicorn python3-yaml python3-websockets python3-asyncssh sudo curl; do dpkg -s "$p" >/dev/null 2>&1 || pk+=("$p"); done
  if [ "${#pk[@]}" -gt 0 ]; then
    DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${pk[@]}" >/dev/null || die "apt install ${pk[*]} failed"
    ok "installed ${pk[*]}"
  else ok "packages present (python3-fastapi python3-uvicorn python3-yaml python3-websockets python3-asyncssh sudo)"; fi

  id "$NB_USER" >/dev/null 2>&1 || useradd --system --home-dir "$VAR" --shell /usr/sbin/nologin "$NB_USER"
  install -d -m 0750 -o "$NB_USER" -g "$NB_USER" "$VAR" "$VAR/plans" "$VAR/sessions" "$VAR/config-backups" "$VAR/device-config"
  [ -f "$NB_AUDIT_LOG" ] || install -m 0640 -o "$NB_USER" -g "$NB_USER" /dev/null "$NB_AUDIT_LOG"
  chown "$NB_USER:$NB_USER" "$NB_AUDIT_LOG"; chmod 0640 "$NB_AUDIT_LOG"
  install -d -m 0750 -o root -g "$NB_USER" "$ETC"
  [ -f "$LOGF" ] || install -m 0640 -o "$NB_USER" -g "$NB_USER" /dev/null "$LOGF"
  chown "$NB_USER:$NB_USER" "$LOGF"; chmod 0640 "$LOGF"

  log "Network Builder: app files -> $APP (a read-only copy of the kit; no secrets are in the kit)"
  rm -rf "$APP.new"; install -d "$APP.new"
  cp -a "$KIT_DIR/netbuilder/backend" "$KIT_DIR/netbuilder/web-static" "$KIT_DIR/netbuilder/scenarios" "$KIT_DIR/netbuilder/tools" \
        "$KIT_DIR/netbuilder/catalog" "$KIT_DIR/netbuilder/topology" "$APP.new/"
  install -d "$APP.new/kit"
  (cd "$KIT_DIR" && cp -a lab.conf configs reference scripts "$APP.new/kit/" 2>/dev/null; true)
  [ -d "$KIT_DIR/reference" ] || warn "reference/ missing in the kit: the planner uses its built-in IP plan only"
  find "$APP.new" -name '__pycache__' -prune -exec rm -rf {} +
  chown -R root:root "$APP.new"; chmod -R a+rX,go-w "$APP.new"
  rm -rf "$APP.old"; [ -d "$APP" ] && mv "$APP" "$APP.old"; mv "$APP.new" "$APP"; rm -rf "$APP.old"
  ok "app files updated"

  log "Network Builder: Proxmox API user, roles and token (least privilege)"
  local cable="VM.Config.Network"; [ "$NB_POWER" = 1 ] && cable="$cable,VM.PowerMgmt"
  role_set NetBuilderAudit "VM.Audit"
  role_set NetBuilderCable "$cable"
  if ! role_set NetBuilderBridge "SDN.Use" 2>/dev/null; then warn "this Proxmox has no SDN.Use privilege (PVE 7?): bridge ACLs skipped"; fi
  pveum user list --output-format json 2>/dev/null | grep -q "\"userid\":\"$PVE_USER\"" || pveum user add "$PVE_USER" --comment "ISP lab Network Builder (API token only, no password)"
  local have_token=0
  pveum user token list "$PVE_USER" --output-format json 2>/dev/null | grep -q "\"tokenid\":\"$TOKEN_ID\"" && have_token=1
  if [ "$have_token" = 1 ] && [ ! -s "$TOKEN_FILE" ]; then pveum user token remove "$PVE_USER" "$TOKEN_ID"; have_token=0; fi
  if [ "$have_token" = 0 ]; then
    local js val
    js="$(pveum user token add "$PVE_USER" "$TOKEN_ID" --privsep 0 --comment "Network Builder" --output-format json)" || die "token create failed"
    val="$(printf '%s' "$js" | python3 -c 'import json,sys; print(json.load(sys.stdin)["value"])')"
    ( umask 077; printf '%s!%s=%s\n' "$PVE_USER" "$TOKEN_ID" "$val" > "$TOKEN_FILE" )
    unset js val
    ok "API token $PVE_USER!$TOKEN_ID created; secret stored root-only in $TOKEN_FILE (never printed)"
  else ok "API token $PVE_USER!$TOKEN_ID kept"; fi
  chown root:root "$TOKEN_FILE"; chmod 600 "$TOKEN_FILE"

  # ACLs: drop the old ones, then grant only on lab guests and lab bridges
  pveum acl list --output-format json 2>/dev/null | python3 -c '
import json,sys
for a in json.load(sys.stdin):
    if a.get("ugid")=="'"$PVE_USER"'": print(a["path"], a["roleid"])' | while read -r path role; do
    pveum acl delete "$path" --users "$PVE_USER" --roles "$role" >/dev/null 2>&1 || true
  done
  local roles="NetBuilderAudit" id n=0 br
  [ "$NB_ALLOW_EDIT" = 1 ] && roles="NetBuilderAudit,NetBuilderCable"
  for id in $(lab_guests); do pveum acl modify "/vms/$id" --users "$PVE_USER" --roles "$roles" --propagate 0; n=$((n+1)); done
  if [ "$NB_ALLOW_EDIT" = 1 ]; then
    for br in "${LAB_BRIDGES[@]}"; do pveum acl modify "/sdn/zones/localnetwork/$br" --users "$PVE_USER" --roles NetBuilderBridge --propagate 0 >/dev/null 2>&1 || true; done
  fi
  ok "ACLs: $n lab guests ($roles)$([ "$NB_ALLOW_EDIT" = 1 ] && echo ", SDN.Use on ${#LAB_BRIDGES[@]} lab bridges only (never vmbr0)")"
  [ "$n" = 0 ] && warn "no lab guests found yet: re-run this script after the guests exist"

  [ -f /etc/pve/pve-root-ca.pem ] && install -m 0644 /etc/pve/pve-root-ca.pem "$ETC/pve-root-ca.pem"

  [ "$NB_POOL" = 1 ] && { log "Network Builder: pool $POOL (NB_POOL=1)"; do_pool; }

  log "Network Builder: health-check wrapper, console wrapper + sudoers"
  sed "s#@KIT_DIR@#$KIT_DIR#" "$KIT_DIR/netbuilder/sbin/netbuilder-check" > /usr/local/sbin/netbuilder-check
  chown root:root /usr/local/sbin/netbuilder-check; chmod 0755 /usr/local/sbin/netbuilder-check
  local sud c; sud="$(mktemp)"
  { echo "# Network Builder: the service user may run ONLY these kit health checks as root"
    printf '%s ALL=(root) NOPASSWD:' "$NB_USER"
    for c in failover_check panel_paths mt_ppp bng_count acs_devices; do printf ' /usr/local/sbin/netbuilder-check %s,' "$c"; done | sed 's/,$//'
    echo
    if [ "$NB_TERMINAL" = 1 ] && [ "$NB_TERMINAL_ROOT" = 1 ]; then
      echo "# Web terminal root consoles: the wrapper accepts only 'qm|pct <VMID 9000-9799>' for guests named lab-* (qm needs serial0: socket)"
      echo "$NB_USER ALL=(root) NOPASSWD: /usr/local/sbin/netbuilder-console qm *, /usr/local/sbin/netbuilder-console pct *"
    fi; } > "$sud"
  visudo -cqf "$sud" || die "sudoers syntax check failed"
  install -m 0440 -o root -g root "$sud" /etc/sudoers.d/netbuilder; rm -f "$sud"
  if [ "$NB_TERMINAL" = 1 ] && [ "$NB_TERMINAL_ROOT" = 1 ]; then
    install -m 0755 -o root -g root "$KIT_DIR/netbuilder/sbin/netbuilder-console" /usr/local/sbin/netbuilder-console
    ok "sudoers: netbuilder-check (5 fixed names) + netbuilder-console qm|pct <lab VMID> (root consoles)"
  else
    rm -f /usr/local/sbin/netbuilder-console
    ok "sudoers: netbuilder may run /usr/local/sbin/netbuilder-check with 5 fixed names (root consoles off)"
  fi

  log "Network Builder: config + systemd unit"
  cat > "$ETC/netbuilder.env" <<EOF
# Network Builder settings (no secrets here; the API token is in $TOKEN_FILE, root-only, passed via LoadCredential)
NB_MODE=proxmox
NB_KIT_DIR=$APP/kit
NB_STATE_DIR=$VAR
NB_ACTION_LOG=$LOGF
NB_ALLOW_EDIT=$NB_ALLOW_EDIT
NB_POWER=$NB_POWER
NB_PORT=$NB_PORT
NB_PUBLIC_HOST=$(hostname -I | awk '{print $1}')
NB_NODE=$(hostname)
NB_PVE_URL=https://127.0.0.1:8006
NB_PVE_CA=$ETC/pve-root-ca.pem
NB_PVE_VERIFY=$NB_PVE_VERIFY
NB_CHECK_CMD=sudo -n /usr/local/sbin/netbuilder-check
NB_AUTH_FILE=$AUTH_FILE
NB_AUDIT_LOG=$NB_AUDIT_LOG
NB_TERMINAL=$NB_TERMINAL
NB_TERMINAL_ROOT=$NB_TERMINAL_ROOT
NB_CONSOLE_CMD=sudo -n /usr/local/sbin/netbuilder-console
EOF
  chown root:"$NB_USER" "$ETC/netbuilder.env"; chmod 0640 "$ETC/netbuilder.env"
  # the lab SSH key (root-only in $STATE_DIR) is handed to the service the same way, for the web terminal's SSH sessions
  local KEYCRED="# no lab SSH key at $LAB_KEY yet: web terminal SSH will ask for a password"
  [ "$NB_TERMINAL" = 1 ] && [ -f "$LAB_KEY" ] && KEYCRED="LoadCredential=lab-ssh-key:$LAB_KEY"
  [ "$NB_TERMINAL" = 1 ] || KEYCRED="# web terminal off (NB_TERMINAL=0)"
  cat > "$UNIT" <<EOF
[Unit]
Description=ISP lab Network Builder (lab-only web UI, 127.0.0.1:$NB_PORT)
After=network-online.target pveproxy.service
Wants=network-online.target

[Service]
User=$NB_USER
Group=$NB_USER
EnvironmentFile=$ETC/netbuilder.env
# the token file stays root-only; systemd hands a private copy to the service
LoadCredential=pve-token:$TOKEN_FILE
$KEYCRED
WorkingDirectory=$APP/backend
ExecStart=/usr/bin/python3 -m uvicorn app:app --app-dir $APP/backend --host 127.0.0.1 --port $NB_PORT --no-access-log
Restart=on-failure
RestartSec=3
# Light hardening only: the sudo'd health checks run in this service's namespace and need pct, /root/lab and /var/lib/isp-lab.
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
UMask=0027

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable netbuilder >/dev/null 2>&1
  systemctl restart netbuilder
  local i; for i in $(seq 1 25); do curl -fsS "http://127.0.0.1:$NB_PORT/api/health" >/dev/null 2>&1 && break; sleep 1; done
  if curl -fsS "http://127.0.0.1:$NB_PORT/api/health" >/dev/null 2>&1; then
    ok "netbuilder is running on 127.0.0.1:$NB_PORT (every page and API route needs the web login)"
  else
    warn "netbuilder did not answer. Look at: journalctl -u netbuilder -n 50"
    warn "If it is a certificate error: NB_PVE_VERIFY=0 bash ./scripts/20-netbuilder.sh"
    return 1
  fi
  if [ ! -f "$AUTH_FILE" ]; then
    if [ -t 0 ]; then log "Network Builder: first run, set the web login password (user admin)"; do_passwd || warn "password not set yet"
    else warn "web login password not set: run  bash ./scripts/20-netbuilder.sh passwd"; fi
  else ok "web login password already set (change it: bash ./scripts/20-netbuilder.sh passwd)"; fi
  local ip; ip="$(hostname -I | awk '{print $1}')"
  echo
  echo "  Open it from Windows (PowerShell), keep the window open:"
  echo "    ssh -L $NB_PORT:127.0.0.1:$NB_PORT root@$ip"
  echo "  then browse to:  http://localhost:$NB_PORT"
  echo "  Phone on the same network: use an SSH app with the same port forward (e.g. Termius), then http://localhost:$NB_PORT"
  echo "  Cable edits and port shut/no-shut are logged to $LOGF. View only: NB_ALLOW_EDIT=0 bash ./scripts/20-netbuilder.sh"
  echo "  Guest power (start/stop/reboot/shutdown) is $([ "$NB_POWER" = 1 ] && echo ON || echo OFF). To allow it: NB_POWER=1 bash ./scripts/20-netbuilder.sh"
  echo "  Config push backups: $VAR/config-backups"
  echo "  Logins and terminal sessions are logged to $NB_AUDIT_LOG; terminal output recordings are in $VAR/sessions."
  echo "  Web terminal is $([ "$NB_TERMINAL" = 1 ] && echo ON || echo OFF)$([ "$NB_TERMINAL" = 1 ] && [ "$NB_TERMINAL_ROOT" = 1 ] && echo " (SSH + root consoles)")$([ "$NB_TERMINAL" = 1 ] && [ "$NB_TERMINAL_ROOT" != 1 ] && echo " (SSH only)"). To change it, re-run with:"
  echo "    NB_TERMINAL=0 bash ./scripts/20-netbuilder.sh        # no terminal at all"
  echo "    NB_TERMINAL_ROOT=0 bash ./scripts/20-netbuilder.sh   # SSH only, no qm terminal / pct enter"
  echo "    NB_TERMINAL=1 NB_TERMINAL_ROOT=1 bash ./scripts/20-netbuilder.sh   # both (default)"
}

case "${1:-install}" in
  install|"") do_install;;
  status) do_status;;
  remove) do_remove;;
  passwd) do_passwd;;
  *) echo "usage: $0 [install|status|remove|passwd]"; exit 2;;
esac
