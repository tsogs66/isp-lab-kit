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
    apt-get install -y -qq docker-compose >/dev/null || true
    [ -d /opt/librenms-docker ] || git clone -q --depth 1 https://github.com/librenms/docker.git /opt/librenms-docker
    cd /opt/librenms-docker/examples/compose
    docker-compose up -d || docker compose up -d
    echo "LibreNMS (official docker example, verify) on http://10.60.0.32:8000";;
esac
