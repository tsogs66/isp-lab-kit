# Roadmap: what is not done on purpose

Ordered by value for an ISP-style design.

Done since: service catalog, capacity planner, compose output, host blueprint (`topolab stack`, `topolab blueprint`); these generate text only and have not been run on a real host.
Done in v0.3: web UI (`topolab serve`), Proxmox VE backend (LXC + per-cable bridges, safety markers, failure injection), Docker image, CI workflow.
Done in v0.2: static/default/OSPF-lite routing, NAT, simple ACLs, VIP mastership, gateway monitoring, and the `run`
command (live diff). Next:

1. **Run it for real.** Execute `topolab proxmox up/run` on a Proxmox host and `topolab run --deploy` on a containerlab host, fix what breaks, then add native
   config for the node kinds that are only stand-ins today (CARP/keepalived VIPs, FRR gateway tracking, VyOS, RouterOS)
   and `tc netem` loss/latency/flap injection.
2. **BGP** (done in v0.3 as eBGP-lite: sessions, prefix filters, relationships, route-leak check). Redistribution between connected/static/OSPF/BGP is in too, with prefix deny lists. Local-pref and AS-path prepending are in. iBGP is in as a full mesh with next-hop-self. Route reflectors (one level) are in too. OSPF ECMP is in (all equal-cost next hops, `trace --all`). Per-interface OSPF costs are in. OSPF areas (ABRs, area 0, intra before inter before external), BGP multipath, MED, the well-known communities, floating statics and dual-stack gateways are in too. Stub areas are in too. Also in: OSPF E1/E2, maximum-paths and distance, BGP weight, max-prefix, always-compare-med, as-set aggregates and distances, discard routes. Also in: loopback interfaces and loopback BGP sessions, reflector clusters, NSSA areas, route tags through OSPF. Also in: BGP policy (private-AS removal, allowas-in, community deny/scrub, community-triggered prepend, blackhole community), BFD and timers. Large communities, `as_override` and `local_as` (with replace-as and no-prepend) are in too. Still open: NSSA summarisation and translator election, extended communities.
3. **Richer firewall policy.** Zones, zone policy and direction-aware rules are in (`zones`, `zone_policy`, `in_if`/`out_if`, `topolab firewall`). Still open: importing the kit's `netbuilder/backend/fwmodel.py` flow engine, application-level (L7) rules, IPv6 rules, NAT per zone.
4. **Vendor VMs on Proxmox.** Configure pfSense/RouterOS/VyOS guests (today they are wired only); libvirt backend.
5. **UI editing.** The page edits YAML text; add drag-to-connect on the diagram, an interface editor and per-node config view.
4. **ISP module.** Planning is in (`topolab access`: subscriber profiles, BNG sessions, oversubscription, CGNAT sizing, QinQ VLAN plan, DHCP option 82 text). IPv6 prefix delegation / SLAAC planning and RADIUS load and CoA planning are in too. Still open: QinQ in the L2 model itself (the simulator does not stack tags), IPv6 in the routing simulation of subscribers, generating full BNG config (pools, secrets).
5. **Telemetry.** Prometheus + Grafana, flow export. Convergence estimates (carrier, BFD, OSPF/BGP timers, VRRP/CARP) are in (`topolab convergence`); LACP and STP (RSTP about 1 s, classic 30 s to 50 s) timing too.
6. **Canvas UI.** Drag-and-drop editor that writes this YAML and overlays check results and blast radius.
7. **Importers/exporters.** Containerlab YAML (reverse), NetBox API dumps and CML 2 labs are in as `import-clab`, `import-netbox`, `import-cml`: heuristic skeletons with a list of what was skipped, never run against a live NetBox, CML or Containerlab. Exporters for a CML 2 lab, a NetBox data bundle and CSV tables (IP plan, VLANs, cables, inventory) are in too, with round-trip tests. Still open: EVE-NG `.unl` import and export, live NetBox API pull and push, draw.io/Visio export.
8. **MSTP/PVST instances** are in (`stp.instances`: a spanning tree per group of VLANs, so redundant links are shared; checks for ignored instances, region mismatch and no load balance; Cisco, RouterOS config). STP convergence-time estimates are in too. Still open: per-instance failover estimates, per-port path cost and root guard, BPDU guard, UDLD/loop guard, MST regions with different names or revisions.
