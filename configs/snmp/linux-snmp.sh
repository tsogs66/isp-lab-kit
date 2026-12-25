#!/bin/bash
# SNMPv2c + SNMPv3 on a Debian host or CT. Reads /root/snmp.env (mode 600) and deletes it.
# Usage: linux-snmp.sh LISTEN_IP ALLOW_IP [ALLOW_IP...]
# LISTEN_IP is the only address the agent binds (plus it does not listen on other NICs).
set -euo pipefail
ENV=/root/snmp.env
[ -f "$ENV" ] || { echo "linux-snmp: $ENV missing" >&2; exit 1; }
# shellcheck disable=SC1090
. "$ENV"
listen="${1:?listen ip}"
shift
[ $# -ge 1 ] || { echo "linux-snmp: need at least one allowed poller IP" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive
if ! command -v snmpd >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends snmpd snmp >/dev/null
fi
systemctl stop snmpd >/dev/null 2>&1 || true
{
  echo "agentAddress udp:${listen}:161"
  for ip in "$@"; do
    echo "rocommunity ${SNMP_RO} ${ip}"
  done
  echo "rouser ${SNMP_V3_USER} priv"
  echo "sysLocation lab"
  echo "sysContact isp-lab"
} > /etc/snmp/snmpd.conf
touch /var/lib/snmp/snmpd.conf
if ! grep -q "createUser ${SNMP_V3_USER} " /var/lib/snmp/snmpd.conf 2>/dev/null \
   && ! grep -q "usmUser.*\"${SNMP_V3_USER}\"" /var/lib/snmp/snmpd.conf 2>/dev/null; then
  printf 'createUser %s SHA "%s" AES "%s"\n' "$SNMP_V3_USER" "$SNMP_V3_AUTH" "$SNMP_V3_PRIV" >> /var/lib/snmp/snmpd.conf
fi
chmod 600 /etc/snmp/snmpd.conf /var/lib/snmp/snmpd.conf "$ENV"
rm -f "$ENV"
systemctl enable snmpd >/dev/null 2>&1 || true
systemctl restart snmpd
systemctl is-active --quiet snmpd && echo "snmpd active on ${listen}"
