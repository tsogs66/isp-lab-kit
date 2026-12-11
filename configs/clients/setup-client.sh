#!/bin/bash
# Runs INSIDE a lab client CT (home-pc, iot, guest, camera, lab-pc, admin): test tools only.
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends iputils-ping curl traceroute nmap dnsutils netcat-openbsd mtr-tiny ca-certificates openssh-client >/dev/null
echo "client tools installed"
