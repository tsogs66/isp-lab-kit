#!/bin/bash
# Runs INSIDE lab-uptime-kuma (10.60.0.38) or lab-librenms (10.60.0.32).
# Usage: setup-docker-app.sh kuma TAG | librenms
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends docker.io ca-certificates curl git >/dev/null
systemctl enable -q --now docker
case "$1" in
  kuma)
    docker rm -f uptime-kuma >/dev/null 2>&1 || true
    docker run -d --restart=unless-stopped -p 3001:3001 -v uptime-kuma:/app/data --name uptime-kuma "louislam/uptime-kuma:${2:-2}"
    echo "Uptime Kuma ready: http://10.60.0.38:3001 (create the admin user on first visit)";;
  librenms)
    apt-get install -y -qq docker-compose >/dev/null 2>&1 || true
    if ! docker compose version >/dev/null 2>&1 && ! command -v docker-compose >/dev/null 2>&1; then
      apt-get install -y -qq docker-compose-v2 >/dev/null 2>&1 || apt-get install -y -qq docker-compose >/dev/null
    fi
    [ -d /opt/librenms-docker/.git ] || git clone -q --depth 1 https://github.com/librenms/docker.git /opt/librenms-docker
    cd /opt/librenms-docker/examples/compose
    # The example .env ships a published password. Replace it once, before the database is created.
    if [ -f .env ] && grep -q '^MYSQL_PASSWORD=asupersecretpassword$' .env; then
      pw=$(openssl rand -hex 16)
      sed -i "s/^MYSQL_PASSWORD=.*/MYSQL_PASSWORD=${pw}/" .env
    fi
    if [ -f /root/librenms-admin.env ] && [ -f librenms.env ]; then
      # shellcheck disable=SC1091
      . /root/librenms-admin.env
      if [ -n "${SNMP_RO:-}" ]; then
        if grep -q '^LIBRENMS_SNMP_COMMUNITY=' librenms.env; then
          sed -i "s/^LIBRENMS_SNMP_COMMUNITY=.*/LIBRENMS_SNMP_COMMUNITY=${SNMP_RO}/" librenms.env
        else
          echo "LIBRENMS_SNMP_COMMUNITY=${SNMP_RO}" >> librenms.env
        fi
      fi
    fi
    chmod 600 .env librenms.env msmtpd.env /root/librenms-admin.env 2>/dev/null || true
    if docker compose version >/dev/null 2>&1; then docker compose up -d
    else docker-compose up -d; fi
    ok=0
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24; do
      if curl -fsS -o /dev/null --max-time 3 http://127.0.0.1:8000/login; then ok=1; break; fi
      sleep 5
    done
    [ "$ok" = 1 ] || { echo "LibreNMS web UI did not answer on port 8000 yet"; exit 1; }
    if [ -f /root/librenms-admin.env ]; then
      # shellcheck disable=SC1091
      . /root/librenms-admin.env
      dc() { if docker compose version >/dev/null 2>&1; then docker compose exec -T --user librenms librenms "$@"; else docker-compose exec -T --user librenms librenms "$@"; fi; }
      if ! dc lnms user:add "$LIBRENMS_ADMIN_USER" --password="$LIBRENMS_ADMIN_PASS" --role=admin --email=admin@lab.local >/tmp/lnms-user.log 2>&1; then
        if ! grep -qiE 'already|unique|taken' /tmp/lnms-user.log; then
          echo "LibreNMS admin user was not created (see the CT log /tmp/lnms-user.log; it is not copied here)"
          exit 1
        fi
      fi
      rm -f /tmp/lnms-user.log
      if [ ! -s /root/librenms-api.token ]; then
        dc lnms api:token-create "$LIBRENMS_ADMIN_USER" --name=lab-kit > /tmp/lnms-token.out 2>/tmp/lnms-token.err || true
        tok=$(grep -E '^[0-9]+\|.+' /tmp/lnms-token.out | head -1)
        if [ -z "$tok" ]; then
          echo "LibreNMS API token was not created"
          rm -f /tmp/lnms-token.out /tmp/lnms-token.err
          exit 1
        fi
        umask 077
        printf '%s\n' "$tok" > /root/librenms-api.token
        rm -f /tmp/lnms-token.out /tmp/lnms-token.err
        unset tok
      fi
      rm -f /root/librenms-admin.env
    fi
    echo "LibreNMS containers are up on port 8000";;
esac
