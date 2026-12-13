# Native router, firewall and switch config

`topolab config` turns the topology into the configuration you would otherwise type by hand on each router, firewall or switch.

```
topolab config topology.yaml                       # every router, firewall and bng, printed
topolab config topology.yaml --node pf-main        # one node
topolab config topology.yaml -o cfg/               # one file per node: cfg/<node>.<vendor>.txt
topolab config topology.yaml --node edge --vendor vyos --ifmap wan=eth3
```

The same text is in the web UI (`topolab serve`, tab **Device config**): pick a node and a vendor, then Copy.

The vendor comes from the node's `kind` / `model` (`pfsense`/`opnsense` -> pfSense, `routeros`/MikroTik -> RouterOS,
`vyos` -> VyOS, anything else -> Linux). `--vendor` overrides it, so the same node can be previewed for another platform.

## What is generated

| From the topology | VyOS 1.4 | RouterOS 7 | pfSense / OPNsense | Linux |
|---|---|---|---|---|
| host name | `set system host-name` | `/system identity` | (not generated) | |
| addresses, MTU, shutdown | `set interfaces ...` | `/ip address add` | GUI step | `ip addr add` |
| VLAN sub-interfaces | `vif N` | `/interface vlan add` | VLAN step | `ip link add ... type vlan` |
| LAGs (`lacp` / `active-backup` / `static`) | `bonding` (802.3ad / active-backup / xor-hash) | `/interface bonding add` | LAGG (LACP / FAILOVER / LOADBALANCE) | `type bond` |
| VIPs in an `ha_group` | VRRP group | `/interface vrrp` | CARP virtual IP + skew | keepalived snippet |
| `routes` (metric = distance) | `protocols static route` | `/ip route add` | gateways, static routes, gateway group | `ip route replace` |
| `ospf` | `protocols ospf` | `/routing ospf` (v7) | FRR package steps | FRR `vtysh` snippet |
| `nat` (masquerade) | `nat source rule` | `/ip firewall nat` | Outbound NAT steps | nftables `masquerade` |
| `acl` + `acl_default` | `firewall ipv4 forward filter` | `/ip firewall filter` | Firewall > Rules steps | nftables forward chain |

The first member of an `ha_group` gets VRRP priority 200, then 150, 100, 50; CARP skew grows by 100 per member. The
VRID/VHID is derived from the shared address, so both members of a pair always agree.

## Switches

A node with `role: switch` gets L2 config: VLANs (with names from `vlans:`), access ports, trunks (`allowed`, `native`),
LAGs (`lacp` / `active-backup` / `static`), spanning tree (mode and priority) and SVIs with a management gateway.
The vendor follows `kind`: `ovs` -> Open vSwitch (`ovs-vsctl`), `linux` -> Linux bridge with VLAN filtering,
`routeros`, `vyos`; anything else (e.g. a TP-Link or Cisco model) -> Cisco IOS-style CLI. `--vendor ovs|linux|routeros|vyos|cisco` overrides.

* `ovs` and `cisco` are switch-only. pfSense cannot be a switch.
* RouterOS: VLAN filtering is switched on **last**, as in MikroTik's own guidance, so a half-applied config does not lock you out.
* Linux bridge has classic STP only; Open vSwitch does RSTP. `cisco` active-backup LAGs have no channel-group equivalent (noted).
* Port names for `ovs`, `linux` and `cisco` are the topology's own; replace them with the real ones (Cisco: `GigabitEthernet1/0/1`).
* SVI `vips` (shared gateway addresses) are not generated for switches: put them on the router/firewall pair.

## Read this before using it

* **Text only, never run on real equipment.** Nothing logs in to a device. The output has not been loaded onto a real
  VyOS, RouterOS or pfSense box; syntax follows the vendors' documented CLI as I know it and can be off for your exact
  version. Paste into a lab device first.
* **Interface names.** Topology ports are logical (`lan1`, `sfp1`). For VyOS and RouterOS they are mapped to `eth0..` /
  `ether1..` in declaration order and the mapping is printed at the top; names that already fit are kept. Fix the
  mapping with `--ifmap topo=device` to match your real cabling. pfSense assignments (`igb0`...) are yours to pick.
* **pfSense / OPNsense** get a numbered GUI checklist. Their configuration is an XML export that this tool does not forge.
* **CARP only exists on pfSense/OPNsense (and BSD).** A `carp` HA group becomes VRRP on VyOS, RouterOS and Linux, with a
  note. Both members of a pair must run the same protocol, so do not mix.
* **Gateway monitoring** (`monitor:` on a route) has no direct equivalent on VyOS or RouterOS: a note says what to use instead.
* **Not covered:** per-port security, DHCP snooping, storm control, QoS, PoE, IPv6 routing, BGP, DHCP, DNS, VPNs,
  users/SSH keys, anything the topology cannot express. ACLs are applied to **transit** traffic only.
