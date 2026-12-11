#!/bin/sh
# /etc/ppp/ip-up.d/90-lab: give the Linux PPPoE subscriber its own routing table so probes can use it
# without changing the VM default route (which stays on the setup network for apt).
[ "$PPP_IFACE" = "ppp0" ] || exit 0
echo "$PPP_LOCAL" > /run/lab-ppp.ip
ip rule del table 120 2>/dev/null
ip rule add from "$PPP_LOCAL" table 120 priority 120
ip route replace default dev "$PPP_IFACE" table 120
