#!/bin/bash
# Runs INSIDE lab-freeradius (10.60.0.36). Installs FreeRADIUS 3 and the lab users/client.
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends freeradius freeradius-utils >/dev/null
R=/etc/freeradius/3.0
install -m 0640 -o freerad -g freerad /root/clients-lab.conf $R/clients-lab.conf
grep -q 'clients-lab.conf' $R/radiusd.conf || sed -i '/^\$INCLUDE clients.conf/a $INCLUDE clients-lab.conf' $R/radiusd.conf
A=$R/mods-config/files/authorize
sed -i '/---- ISP LAB KIT/,/---- end ISP LAB KIT ----/d' $A
cat /root/authorize-lab $A > /tmp/authorize.new && install -m 0640 -o freerad -g freerad /tmp/authorize.new $A
# LAB: usernames are subN@lab; the stock filter_username policy rejects realms without a dot
sed -i 's/^\(\s*\)filter_username\s*$/\1#filter_username  # LAB: realm "lab" has no dot/' $R/sites-available/default
freeradius -XC >/tmp/radius-check.log 2>&1 || { tail -30 /tmp/radius-check.log; exit 1; }
systemctl enable -q freeradius && systemctl restart freeradius
echo "FreeRADIUS ready on 10.60.0.36 (auth 1812, acct 1813). Test: radtest sub1@lab <pass> 127.0.0.1 0 testing123"
