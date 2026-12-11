{
  "interfaces": {
    "access": [
      {
        "__comment__": "ISP lab: N PPPoE subscribers on VLAN 20 (single tag, all on one VLAN = N:1) against MT-BNG via RADIUS",
        "interface": "@@BNG_IF@@",
        "type": "pppoe",
        "vlan-mode": "N:1",
        "outer-vlan": 20,
        "ipv6": false,
        "icmp-client-group-id": 1
      }
    ]
  },
  "sessions": { "count": @@BNG_PPPOE_SESSIONS@@, "start-rate": 20, "stop-rate": 50, "max-outstanding": 50, "reconnect": true },
  "pppoe": { "service-name": "@@PPPOE_SERVICE@@", "reconnect": true, "discovery-timeout": 3, "discovery-retry": 10 },
  "ppp": {
    "mru": 1480,
    "authentication": { "username": "@@PPPOE_USER_FMT@@", "password": "@@SUB_PASS@@", "protocol": "PAP" },
    "ipcp": { "enable": true }, "ip6cp": { "enable": false }
  },
  "dhcpv6": { "enable": false },
  "icmp-client": [ { "icmp-client-group-id": 1, "destination-address": "@@PROBE_IP@@", "interval": 5 } ]
}
