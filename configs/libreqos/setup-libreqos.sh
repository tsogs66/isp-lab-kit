#!/bin/bash
# Inside VM 9034 (Ubuntu 24.04). Install the LibreQoS .deb, name the two bridge
# NICs, and write /etc/lqos.conf. The .deb is already in /tmp/libreqos.deb.
# Args: WAN_MAC LAN_MAC MGMT_MAC MGMT_IP DOWN_MBPS UP_MBPS
# XDP bridge first (scenario qos-libreqos-inline). If lqosd will not stay up,
# fall back to a Linux bridge so the TR_MT cable still passes traffic.
set -euo pipefail
wan_mac=$(printf '%s' "$1" | tr 'A-F' 'a-f')
lan_mac=$(printf '%s' "$2" | tr 'A-F' 'a-f')
mgmt_mac=$(printf '%s' "$3" | tr 'A-F' 'a-f')
mgmt_ip="$4"
down="$5"
up="$6"
export DEBIAN_FRONTEND=noninteractive

write_netplan() { # linux_bridge=yes|no
  local br="$1"
  umask 077
  {
    echo "network:"
    echo "  version: 2"
    echo "  ethernets:"
    echo "    lqos-wan:"
    echo "      match: {macaddress: \"${wan_mac}\"}"
    echo "      set-name: lqos-wan"
    echo "      dhcp4: false"
    echo "      dhcp6: false"
    echo "      optional: true"
    echo "    lqos-lan:"
    echo "      match: {macaddress: \"${lan_mac}\"}"
    echo "      set-name: lqos-lan"
    echo "      dhcp4: false"
    echo "      dhcp6: false"
    echo "      optional: true"
    echo "    lqos-mgmt:"
    echo "      match: {macaddress: \"${mgmt_mac}\"}"
    echo "      set-name: lqos-mgmt"
    echo "      dhcp4: false"
    echo "      dhcp6: false"
    echo "      optional: true"
    echo "      addresses: [${mgmt_ip}/24]"
    echo "      routes:"
    echo "        - to: default"
    echo "          via: 172.31.254.1"
    echo "      nameservers:"
    echo "        addresses: [1.1.1.1]"
    if [ "$br" = yes ]; then
      echo "  bridges:"
      echo "    lqosbr0:"
      echo "      interfaces: [lqos-wan, lqos-lan]"
      echo "      dhcp4: false"
      echo "      dhcp6: false"
      echo "      parameters:"
      echo "        stp: false"
      echo "        forward-delay: 0"
    fi
  } > /etc/netplan/60-libreqos.yaml
  chmod 600 /etc/netplan/60-libreqos.yaml
  rm -f /etc/netplan/50-cloud-init.yaml
  mkdir -p /etc/cloud/cloud.cfg.d
  printf 'network: {config: disabled}\n' > /etc/cloud/cloud.cfg.d/99-disable-network.cfg
  netplan apply
}

write_lqos() { # use_xdp true|false
  local xdp="$1"
  python3 - "$xdp" "$down" "$up" <<'PY'
import sys
xdp, down, up = sys.argv[1], sys.argv[2], sys.argv[3]
path = "/etc/lqos.conf"
try:
    lines = open(path, encoding="utf-8").read().splitlines()
except FileNotFoundError:
    lines = []
want = {
    "bridge": {
        "use_xdp_bridge": "true" if xdp == "true" else "false",
        "to_internet": '"lqos-wan"',
        "to_network": '"lqos-lan"',
    },
    "queues": {
        "default_sqm": '"cake diffserv4"',
        "uplink_bandwidth_mbps": up,
        "downlink_bandwidth_mbps": down,
        "queue_mode": '"shape"',
    },
    "topology": {"compile_mode": '"full"'},
}

def header(line):
    s = line.strip()
    if s.startswith("[") and s.endswith("]") and "." not in s:
        return s[1:-1].strip()
    return None

seen = {s: set() for s in want}
out = []
section = None
for line in lines:
    h = header(line)
    if h is not None:
        section = h
        out.append(line)
        continue
    if section in want and "=" in line and not line.strip().startswith("#"):
        key = line.split("=", 1)[0].strip()
        if key in want[section]:
            out.append("%s = %s" % (key, want[section][key]))
            seen[section].add(key)
            continue
    out.append(line)

def insert_missing(section, keys):
    missing = [k for k in keys if k not in seen[section]]
    if not missing:
        return
    block = ["%s = %s" % (k, keys[k]) for k in missing]
    for i, line in enumerate(out):
        if header(line) == section:
            out[i+1:i+1] = block
            return
    if out and out[-1] != "":
        out.append("")
    out.append("[%s]" % section)
    out.extend(block)

for section, keys in want.items():
    insert_missing(section, keys)
open(path, "w", encoding="utf-8").write("\n".join(out).rstrip() + "\n")
PY
}

if ! dpkg -s libreqos >/dev/null 2>&1; then
  apt-get update -qq || true
  if ! apt-get install -y /tmp/libreqos.deb; then
    if [ -x /opt/libreqos/src/systemd_hotfix.sh ]; then
      /opt/libreqos/src/systemd_hotfix.sh install || true
      apt-get install -y /tmp/libreqos.deb
    else
      echo "libreqos .deb install failed and no systemd hotfix script is present" >&2
      exit 1
    fi
  fi
fi

write_netplan no
write_lqos true
systemctl enable lqosd lqos_scheduler >/dev/null 2>&1 || true
systemctl restart lqosd lqos_scheduler || true
sleep 4
if ! systemctl is-active --quiet lqosd; then
  echo "lqosd did not stay up with the XDP bridge; using a Linux bridge so the cable still forwards"
  write_netplan yes
  write_lqos false
  systemctl restart lqosd lqos_scheduler || true
  sleep 4
fi
if systemctl is-active --quiet lqosd; then echo "lqosd active"; else echo "lqosd NOT active" >&2; exit 1; fi
systemctl is-active --quiet lqos_scheduler && echo "lqos_scheduler active" || echo "lqos_scheduler not active yet"
ip -br link show lqos-wan lqos-lan lqos-mgmt
