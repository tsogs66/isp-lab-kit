{
  "interfaces": {
    "access": [
      { "__comment__": "ISP lab: N IPoE (DHCP) subscribers on VLAN 30 against MT-BNG dhcp-ipoe", "interface": "@@BNG_IF@@", "type": "ipoe", "vlan-mode": "N:1", "outer-vlan": 30, "ipv6": false, "icmp-client-group-id": 1 }
    ]
  },
  "sessions": { "count": @@BNG_IPOE_SESSIONS@@, "start-rate": 20, "max-outstanding": 50, "reconnect": true },
  "dhcp": { "enable": true, "broadcast": false },
  "dhcpv6": { "enable": false },
  "icmp-client": [ { "icmp-client-group-id": 1, "destination-address": "@@PROBE_IP@@", "interval": 5 } ]
}
