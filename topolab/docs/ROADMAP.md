# Roadmap: what is not done on purpose

Ordered by value for an ISP-style design.

1. **Routing-aware reachability.** Read `routes`, add `ospf`/`bgp` blocks (FRR-style), compute real next hops, and
   report prefix leaks and missing default routes. Today forwarders are assumed fully routed.
2. **Firewall policy.** Import the kit's `netbuilder/backend/fwmodel.py` flow engine so "reachable" means *permitted*.
3. **Runtime backends.** Run the Containerlab export for real and add `tc netem` failure injection that executes the
   *same* `scenarios:` and compares against the model's prediction (model vs reality diff = the core feature).
   Then libvirt (vendor VMs) and a Proxmox target that wraps the existing kit.
4. **ISP module.** QinQ (S/C-VLAN), PPPoE/IPoE subscriber profiles, RADIUS CoA, CGNAT, DHCP option 82, IPv6 (PD, SLAAC).
5. **Telemetry.** Prometheus + Grafana, flow export; convergence timings (CARP, LACP, BFD) per scenario.
6. **Canvas UI.** Drag-and-drop editor that writes this YAML and overlays check results and blast radius.
7. **Importers/exporters.** NetBox, Containerlab YAML (reverse), EVE-NG/CML.
8. **MSTP/PVST instances** and STP convergence-time estimates.
