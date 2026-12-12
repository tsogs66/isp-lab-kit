# Roadmap: what is not done on purpose

Ordered by value for an ISP-style design.

Done in v0.2: static/default/OSPF-lite routing, NAT, simple ACLs, VIP mastership, gateway monitoring, and the `run`
command (live diff). Next:

1. **Run it for real.** Execute `topolab run --deploy` on a host with containerlab, fix what breaks, then add native
   config for the node kinds that are only stand-ins today (CARP/keepalived VIPs, FRR gateway tracking, VyOS, RouterOS)
   and `tc netem` loss/latency/flap injection.
2. **BGP** (eBGP peering, prefix filters, route-leak checks), redistribution, ECMP, and the rest of routing.
3. **Richer firewall policy.** Import the kit's `netbuilder/backend/fwmodel.py` flow engine (zones, interface direction).
4. **More runtime backends.** libvirt (vendor VMs) and a Proxmox target that wraps the existing kit.
4. **ISP module.** QinQ (S/C-VLAN), PPPoE/IPoE subscriber profiles, RADIUS CoA, CGNAT, DHCP option 82, IPv6 (PD, SLAAC).
5. **Telemetry.** Prometheus + Grafana, flow export; convergence timings (CARP, LACP, BFD) per scenario.
6. **Canvas UI.** Drag-and-drop editor that writes this YAML and overlays check results and blast radius.
7. **Importers/exporters.** NetBox, Containerlab YAML (reverse), EVE-NG/CML.
8. **MSTP/PVST instances** and STP convergence-time estimates.
