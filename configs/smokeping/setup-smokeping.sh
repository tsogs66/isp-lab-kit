#!/bin/bash
# Runs INSIDE lab-smokeping (10.60.0.37).
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq smokeping fping apache2 libapache2-mod-fcgid >/dev/null
install -m 0644 /root/Targets /etc/smokeping/config.d/Targets
a2enmod -q cgid >/dev/null 2>&1 || true
a2enconf -q smokeping >/dev/null 2>&1 || true   # verify: conf name on your Debian release
systemctl restart smokeping apache2
echo "Smokeping ready: http://10.60.0.37/smokeping/  (verify the exact path on Debian 12: /smokeping/smokeping.cgi)"
