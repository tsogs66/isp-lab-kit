# Changelog

The package version in `pyproject.toml` has not been bumped for any of this; pick a version when you cut a release.
Everything below is verified by the test suite only. The generated native device configs, and the Containerlab, Proxmox,
adopt and provision backends, have never been run against real devices or infrastructure.

## Unreleased: routing and tooling (PRs #39 to #50)

### Examples
- `examples/ospf-areas.topology.yaml`: backbone plus two branch areas joined by ABRs, a default route from the core, and scenarios showing each ABR as a single point of failure. Covered by a test.

### Proxmox lab planning
- `topolab export FILE alerts`: Prometheus alerting rules (device down, network device down, interface down, and one latency alert per intent with `max_rtt_ms`) that match the scrape config. Latency is measured from the blackbox host, so it is a stand-in for the intent's own source.
- Labs page: download `host-prep.sh` (ZFS ARC cap, bridges, datasets; printed text, never run) and save or load your selection as a JSON file. Unknown ids in a loaded file are ignored.
- **Monitoring and automation exports**: `topolab export FILE prometheus|smokeping|oxidized|librenms|ansible` turns the topology into config for the tools in the catalog, so they know every device from day one. Prometheus gets ICMP (blackbox), SNMP (network devices) and node_exporter (servers) scrape jobs with the standard relabelling; SmokePing a Targets tree; Oxidized a `router.db` (only devices it has a model for: VyOS, RouterOS, pfSense, OPNsense); LibreNMS a `lnms device:add` script; Ansible a YAML inventory with `ansible_network_os` for VyOS and RouterOS. The `internet` node is never monitored. Not tested against running instances of these tools.
- **`topolab stack script LAB`**: a reviewable shell script with one `pct create` per container and one `qm create` per VM, sized from the catalog, numbered like the blueprint, tagged with the VLAN and addressed like the generated design. It skips IDs that already exist, leaves routers and firewalls out (they need several interfaces), attaches an installer ISO only if you set its variable, and gives GPU VMs UEFI/q35 plus a passthrough hint. Also a download on the Labs page. Tested by running it against stub `pct`/`qm` commands that log their arguments; never run against a real Proxmox host, and topolab never runs it.
- **Open in simulator**: the Labs page has an "Open in simulator" button that loads the generated topology into the main page (handed over once through localStorage on the same origin, then removed), so a freshly designed lab can be validated, traced and broken straight away.
- The Labs and Academy header links on the main page were default link blue on a dark bar; they now match the other buttons.
- **Labs page in the web UI** (`/labs`, linked from the main page): pick lab types, set your host size, add or remove individual services, and see guests to create, capacity fit bars, hardware advice, notes, port conflicts and the bill of materials, with downloads for `docker-compose.yml`, `lab.topology.yaml` and the blueprint. Backed by `GET /api/labs/catalog` and `POST /api/labs/build` (no topology needed; same host-header and size limits as the rest). The page builds its DOM from text only, never from HTML.
- **Lab categories and builder**: ten lab types (`homelab`, `smarthome`, `media`, `ai`, `dev`, `netlab`, `cyberlab`, `voip`, `privacy`, `gaming`) next to the infrastructure profiles, backed by 50 new catalog services (Jellyfin and the media automation tools, Immich, Ollama, Open WebUI, vLLM, ComfyUI, Qdrant, n8n, Vaultwarden, Nextcloud, Paperless, Frigate, MQTT/Zigbee, k3s, GitLab, registry, MinIO, Kali and practice targets, Security Onion, Asterisk and more). `stack build media,ai --add X --remove Y` combines labs and prints a bill of materials, hardware advice and a capacity plan; the same names (and `--add`/`--remove`) work for `plan`, `compose`, `design` and `blueprint`.
- Services that need a GPU are flagged; the compose output reserves an NVIDIA GPU for them and the plan explains the passthrough.
- Docker services now carry host-port mappings, so the built-in profiles no longer clash (several wanted port 80, 3000 or 8080). Deliberately vulnerable practice containers get their own `docker-lab` host, and `design` puts the practice VLAN behind rules that stop it reaching management, services, users and storage.
- A custom mix can still clash (for example Pi-hole with AdGuard both want port 53); `plan` reports it.
- **Name records**: `topolab export FILE hosts|zone|unbound|dnsmasq [--domain lab.test]` gives every node a DNS name: the bare node name, plus `node-iface`, `node-iface-vlanN`, `node-vlanN` and `-vip` names for each address (IPv4 and IPv6). Labels are valid DNS labels and unique. Load the output into Pi-hole/dnsmasq, Unbound, BIND or `/etc/hosts` so traces and monitoring show names, not addresses. Text only.
- **`topolab stack design PROFILE -o lab.yaml`**: turns a profile into a topology you can validate, trace and edit. VLANs per role (LAN, MGMT, SERVICES, STORAGE, DMZ, ...), one firewall with inter-VLAN rules (storage starts no connections elsewhere, DMZ cannot reach management or storage, users cannot reach management), a switch, a node per Proxmox guest, one Docker host holding the Docker services, a test PC, a WireGuard port forward when WireGuard is in the profile, and intents that prove each rule. Every profile validates clean and its intents hold. Routers and firewalls from the catalog are not placed (the design has its own firewall node). Addresses are examples.
- **`topolab stack`**: catalog of about 50 services for a complete Proxmox networking lab (routing, monitoring, flows, DNS/IPAM, security, NAS and backup, remote access, identity, automation), each with how to run it (LXC, VM or Docker), footprint, ports and usual VLAN. Seven profiles (`minimal`, `isp-lab`, `noc`, `nas`, `remote`, `security`, `ultimate`). `stack plan` totals vCPU, RAM and disk against your host and reports Docker port conflicts; `stack compose` writes a docker-compose starting point; `stack toolbox` lists (and can script) the network tools grouped by purpose.
- **`add` templates for every Proxmox guest** in the catalog (NAS, NetBox, LibreNMS, PBS, ...), with the guest type and size in the notes.
- **`DNAT-RISKY-PORT`** warning when a port forward publishes SSH, SMB, NFS, RDP, VNC, databases, the Proxmox UI or similar to the outside.
- **`topolab blueprint`**: a written plan for the host (ZFS layout and ARC cap, VLAN-aware bridges and mirrors, NAS datasets and 3-2-1 backups, remote-access choices, monitoring, hardening checklist), plus a host-prep script that is printed and never run.
- Not verified on a real Proxmox host; image names and sizes are estimates to check against each project's documentation.

### Routing engine
- **Routing batch.** OSPF: `redistribute_metric_type` (`e1` adds the SPF cost to the external metric, `e2` is the default), `maximum_paths` (caps the ECMP set) and `distance`. BGP: per-neighbour `weight` (wins before local-pref) and `max_prefix` (the session drops when the neighbour offers more, state `Idle (max-prefix exceeded)`, check `BGP-MAXPREFIX-HIT`), `always_compare_med`, `ebgp_distance` / `ibgp_distance`, and `as_set` on an aggregate. Static routes: `discard: true` (blackhole, check `ROUTE-DISCARD-DEFAULT` for a /0) and next hops that resolve recursively through another route. VyOS, FRR, RouterOS and Linux config and notes cover the new fields. CLI: `routes --protocol/--prefix` and `trace --explain` (the route each hop used).
- **Display change:** the default OSPF type is E2, so a redistributed route now shows the external metric alone (20 by default) instead of metric plus SPF cost (before: 30). Set `redistribute_metric_type: e1` for the old cumulative figure. Route selection between several exits can change accordingly.
- Not run on real devices: the generated config for these fields is untested on VyOS, FRR or RouterOS.
- BGP lint: `BGP-DUP-PEER` (error: the same neighbour twice on one router) and `BGP-COMMUNITY-UNUSED` (warning: a `community_local_pref` community that no neighbour in the topology attaches).
- Reference checks: `REF-DUP-NAME` (two `ha_groups` or two `scenarios` with one name) and `REF-HA-DUP-MEMBER` (a node listed twice in one HA group).
- SVI lint: `L3-SVI-NO-PORT` (warning: an SVI whose VLAN no access or trunk port of the node carries) and `L3-SVI-DUP` (error: two SVIs for one VLAN).
- Static route lint: `ROUTE-DUP` (the same prefix, next hop, distance and metric twice) and `ROUTE-SHADOWED` (a static route for a directly connected network, which always wins).
- Check `L2-BW-SPEED` (warning): a link's `bandwidth_mbps` above the `speed` of its slower port, so the bottleneck figure and OSPF auto-cost would be too optimistic.
- Check `DNAT-DUP` (error): the same interface, protocol and port forwarded twice (the second rule never applies); a node service port is validated as 1-65535.
- Intent checks: `INT-DUP-NAME` (error: two intents with one name, which scenarios, diff and the report look up by name) and `INT-PORT-PROTO` (warning: a port without tcp/udp); the intent port is validated as 1-65535.
- ACL: check `ACL-PORT-PROTO` (a rule with a port but no tcp/udp proto), and the rule port is validated as 1-65535 when the file loads.
- `topolab diff` now counts a missed latency or bandwidth target as a broken intent (a regression), and lists intents whose round-trip time changed (`rtt  app: 24 ms => 30 ms round trip (slower)`).
- Check `BGP-RR-EBGP` (warning): `route_reflector_client` set on an eBGP neighbour, where it has no effect.
- Check `REDIST-TAG-UNUSED` (warning): a `redistribute_deny_tags` entry that matches no static route on the node, or is set while static routes are not redistributed.
- Route tags: a static route can carry a `tag`, and `redistribute_deny_tags` on OSPF or BGP keeps tagged static routes out of redistribution (the standard loop-prevention and policy tool). VyOS and FRR get the tag plus a route-map `match tag`; RouterOS gets a note.
- ACL lint: `ACL-SHADOWED` (a rule an earlier rule already covers: redundant if the action matches, never effective if it does not) and `ACL-PERMIT-ALL` (a permit-everything rule under a default deny).
- BGP custom communities: a neighbour's `community` accepts `ASN:value` tags next to no-export / no-advertise, and `bgp.community_local_pref` maps a tag to a local-pref on the receiving router (a customer tags its backup link, the provider ranks it lower). VyOS community-list and route-map are generated, other platforms get a note.
- Fix: two routers with parallel BGP sessions (two links between the same pair) now pair each session with its own reverse neighbour. Before, both used the first one, so per-link settings such as local-pref were ignored and the next hop was the same for both.
- BGP aggregation: `bgp.aggregates` (`prefix`, `summary_only`). A summary is originated while a more-specific route is in the router's BGP table and withdrawn when the last one goes; `summary_only` keeps the specifics inside. Check `BGP-AGGREGATE-INACTIVE`; VyOS `aggregate-address` is generated, other platforms get a note. No as-set or atomic-aggregate.
- OSPF passive interfaces: `ospf.passive_interfaces` advertises an interface's subnet without forming an adjacency (the usual setting for user LANs; passive on one end of a router-to-router link blocks it). New checks `OSPF-PASSIVE-UNKNOWN` and `OSPF-PASSIVE-NEIGHBOR`; VyOS `passive-interface` is generated, RouterOS gets a note.
- Web UI: a Report button shows the Markdown design report of the open topology (the export API accepts `report`).
- `topolab report FILE [-o report.md]`: a one-document Markdown design report (devices, VLANs, cables, address plan, routing, intents with path, latency and bandwidth, single points of failure, scenarios, open problems), all from the model.
- Web UI: the Intents tab shows round-trip latency and the bottleneck bandwidth of each reachable path when links set `latency_ms` / `bandwidth_mbps` (the analyze API adds `metrics` per intent).
- OSPF auto-cost: `ospf.reference_bandwidth_mbps` derives an interface's cost from its link's `bandwidth_mbps` (minimum 1) when you did not set `ospf_cost`; links without a bandwidth and SVIs keep 10. The VyOS and RouterOS configs carry the computed costs.
- Intent targets: `max_rtt_ms` and `min_bandwidth_mbps` on an intent. A reachable path that is too slow or too narrow fails the intent: new check `INT-SLA`, the blast radius and scenarios count it, so a failure that pushes traffic onto a slow backup shows as lost. Unset link figures are never counted as a failure. The add-device planner and `diff` still compare plain reachability only.
- Per-flow ECMP illustration: `trace --flows N` hashes N flows over the equal-cost paths and prints how many take each path. A plain trace is unchanged.
- OSPF inter-area summarisation: `ospf.ranges` on an ABR (`area`, `prefix`). Routers outside the area see one summary at the highest component cost instead of the specifics, unless another ABR of the area does not summarise them. New check `OSPF-RANGE-NOT-ABR`; VyOS `area range` is generated, RouterOS gets a note.
- Link `latency_ms` and `bandwidth_mbps`; `trace` reports one-way and round-trip latency and the bottleneck link for the path (and per path with `--all`). Figures you leave unset are reported as unknown, not guessed.
- **Port forwarding (destination NAT)**: `port_forwards[]` on a node publishes an inside host on the node's address. `trace` and `probe` show the rewrite, ACLs evaluate the translated port, and `DNAT-IFACE` / `DNAT-TARGET` catch bad rules. VyOS, RouterOS, FRR/nft configs and the pfSense checklist carry it. The simulator does not distinguish public from private address routing, so the outside host in a demo should only know the public address. Not modelled: hairpin NAT, port ranges, source NAT rules.
- **OSPF stub areas**: `ospf.stub_areas`. Routers inside a stub area learn no external routes (`O E2`); their ABR injects a default route instead (`O IA 0.0.0.0/0`, cost +1). Routers must agree on the flag or they do not become neighbours; `OSPF-STUB-MISMATCH` warns. Area 0 cannot be a stub. VyOS, FRR and RouterOS configs and the pfSense checklist carry it. Not modelled: NSSA, totally-stubby, summarisation.
- **OSPF route types in `routes`**: the table and `--json` now mark OSPF routes `O` (intra-area), `O IA` (inter-area) or `O E2` (external, e.g. a default or redistributed route), with a `kind` field in the JSON. The code column is wider, so output that parsed the old two-space layout needs updating.
- **OSPF areas**: `ospf.area` and `ospf.areas[]`. Neighbours need the same area on their shared subnet; a router with interfaces in two areas is an ABR and inter-area traffic must cross area 0. Route preference is intra-area, then inter-area, then external, whatever the cost. New checks `OSPF-AREA-MISMATCH` and `OSPF-AREA-NO-ABR`. VyOS, FRR, RouterOS and the pfSense checklist use the area. Not modelled: stub/NSSA areas, summarisation, virtual links, DR/BDR.
- **BGP well-known communities**: `community: [no-export | no-advertise]` per neighbour. The receiver keeps the route but never re-advertises it to eBGP peers (no-export) or to anyone (no-advertise); no-export still crosses iBGP. No other communities, no matching on them. Emitted as a community route-map in VyOS, FRR and RouterOS configs.
- **Floating static routes**: `routes[].distance` (1-255, default 1) sets the administrative distance, so a static route can back up OSPF (110) or BGP (20/200) and takes over when they withdraw. VyOS and RouterOS configs write it as `distance` (before, they wrote `metric` there; that is kept when `distance` is left at 1). The Linux config adds a note, since the kernel route has no distance.
- **BGP multipath**: `maximum_paths` (default 1) installs up to N equal paths (same local-pref, AS-path length and type; MED-equal inside one neighbouring AS), so `trace --all` shows both. Emitted as `maximum-paths` in the VyOS and FRR configs, with a note for RouterOS and pfSense.
- **Dual-stack gateways**: `gateway6` gives a host an IPv6 default next to its IPv4 `gateway`. The gateway checks run per family, `L3-GW-FAMILY` (info) flags a family with addresses but no default, and the Linux, VyOS and RouterOS configs and the `export` script emit the v6 default. A v6 `gateway` now produces a v6 default in native configs (it used to write `0.0.0.0/0`). Switch configs still only emit `gateway`.
- **BGP MED**: `med` per neighbour (sent on eBGP export). Best path is now local-pref, AS-path length, MED (only between routes from the same neighbouring AS), eBGP over iBGP, lowest neighbour address. MED is not carried across iBGP. VyOS, FRR and RouterOS configs set it with the outbound route-map or filter.
- **OSPF external metric**: `redistribute_metric` (default 20) is added to the SPF distance of redistributed routes and `0.0.0.0/0`/`::/0` from `default_originate`, so a lower metric wins between two redistributing routers. Emitted into the VyOS and FRR configs when not 20 (a note for RouterOS). The default changes displayed metrics of redistributed routes from the bare SPF cost to cost + 20.
- **BGP over IPv6**: eBGP sessions over v6 addresses and v6 prefixes were already handled; `default_originate` now originates `::/0` for a v6 peer (it always sent `0.0.0.0/0`). Native config for v6 BGP is not generated. Tests in `tests/test_bgp_v6.py`.
- **IPv6 OSPF**: OSPF runs as separate v4 and v6 instances. v6 prefixes get v6 next hops, v6-only links form adjacencies, v4-only links carry no v6 routes, and `default_originate` also originates `::/0`.
- **BGP-lite (eBGP)**: sessions need both ends configured with matching AS numbers; shortest AS path, AS-path loop
  prevention, `import_deny` / `export_deny` prefix lists, `default_originate`, customer / provider / peer export policy
  (no transit leak between providers). Admin distance 20. (#39)
- **BGP policy**: `local_pref` (higher wins, checked first) and `prepend` on export. (#41)
- **iBGP**: a same-AS neighbour is iBGP, with the full-mesh rule, next-hop-self, eBGP preferred over iBGP, distance 200,
  and the `BGP-IBGP-NOT-FULL-MESH` check. (#47) **Route reflectors**: `route_reflector_client`, one level, no clusters. (#48)
- **Redistribution** between connected, static, OSPF and BGP (`redistribute`), with `redistribute_deny` prefix filters and
  the `REDIST-NO-PROTOCOL` and `REDIST-LOOP` checks. (#40, #43)
- **OSPF**: every equal-cost next hop is installed (ECMP), and `ospf_cost` per interface (default 10). (#49, #50)

### Checks
- Batch of 20 design-quality improvements (one PR): second-line lint in `lint.py` with `REDIST-DENY-UNUSED`, `REDIST-EMPTY`, `OSPF-AREA-NO-IF`, `BGP-NO-NEIGHBORS`, `BGP-NETWORK-DUP`, `BGP-AGGREGATE-DUP`, `ACL-NOFORWARD`, `ACL-DEFAULT-DENY-EMPTY`, `NAT-NO-ADDR`, `ROUTE-DEFAULT-TIE`, `VLAN-UNUSED`, `INT-SELF`, `INT-DUP-PAIR`, `SCENARIO-NO-EXPECT`.
- A topology can accept known findings with `suppress: [{code, where, reason}]` (warnings and info only; a stale entry is reported as `SUPPRESS-UNUSED`, and an entry that matches an error as `SUPPRESS-ERROR`).
- `topolab validate --ignore CODE` (repeatable) and `--group` (findings grouped by area); `topolab checks [--prefix X] [--json|--markdown]` lists every check code, and `docs/CHECKS.md` is generated from it and kept in sync by a test.
- `topolab report` shows a per-area count above the problems table.
`BGP-PEER-DOWN`, `BGP-PEER-NO-BGP`, `BGP-ASN-MISMATCH`, `BGP-ONE-SIDED`, `BGP-NET-NOT-IN-RIB`, `BGP-LEAK-RISK`,
`BGP-IBGP-NOT-FULL-MESH`, `REDIST-NO-PROTOCOL`, `REDIST-LOOP`.

### Commands and UI
- **Web UI and report batch.** Problems tab: filter by level, area and text, hover a code for its message shape, and a count of accepted (suppressed) findings. Routes tab: filter by protocol and prefix, and discard routes are labelled. Intents tab: "why this path" lists the route each hop used. The report dialog can save the text or a self-contained HTML page (no scripts, no network).
- Report: a contents list, a routing-table summary per router (connected/static/OSPF/BGP/discard counts and BGP sessions up), a Redundancy section for HA groups and an Accepted findings section. `topolab report` gains `--format html`, `--section NAMES`, `--list-sections` and `--no-toc`.
- API: diagnostics carry `area` and `help`, the analysis has `by_area` and `suppressed`, intents have `explain` and `dst_ip`, `/api/export` accepts `report-html`, and `GET /api/checks` returns the check catalog.
- Checked in a headless browser (filters, details, downloads, no console errors) on one machine; not tested on other browsers.
- `topolab routes`: routing table per router plus BGP sessions, with `--fail-node` / `--fail-link` / `--json`. (#42)
- `topolab trace`: hop-by-hop path, exit 1 if unreachable; `--all` lists every equal-cost path. (#42, #49)
- `topolab diff OLD NEW`: links, routes, intents, diagnostics and single points of failure; exit 1 on a regression. (#46)
- Web UI **Routes** tab: the routing tables and BGP sessions under the failures you click. (#45)

### Native config
- **Config generation batch.** `management_allow` builds a local (input) firewall for a router, firewall or bng: default drop, with replies, ping, the OSPF/BGP/VRRP traffic the node itself needs and your management rules allowed (VyOS, RouterOS, Linux nftables, pfSense checklist). `antispoof: true` asks for a reverse-path filter on each vendor. `acl[].log` turns on logging for a rule. New checks `MGMT-ANY-SOURCE` (admin port open to any source) and `MGMT-ON-HOST` (these settings on a node that gets no config).
- `topolab config --check` reads the generated text and reports route-maps, prefix-lists and community-lists that are used but undefined (error) or defined but unused (warning), and duplicate VyOS firewall rule numbers. `topolab config-diff OLD NEW` shows a unified diff of each device's generated config (exit 1 if any differ).
- 14 new tests, including FRR/vtysh structure checks and a consistency run over every shipped example.
- Not run on real devices. `--check` only reads the text; it cannot tell whether VyOS, RouterOS or FRR accepts a statement (e.g. the VyOS `source-validation` option name differs between releases).
BGP (neighbours, networks, filters, local-pref, prepend, next-hop-self, route-reflector-client), redistribution and OSPF
interface costs for VyOS, FRR (the `linux` kind), RouterOS 7 and the pfSense / OPNsense checklist. RouterOS 7 route
reflection and a few filter hooks are notes to apply by hand, not generated commands.

### Examples
`examples/bgp-multihome.topology.yaml`: primary / backup ISPs with local-pref, prepending and relationships. (#44)

### Still not modelled
OSPF areas, BGP MED / communities / multipath / aggregation / loopback peering / reflector clusters, route tags and
metrics on redistribution, per-flow load sharing, IPv6 BGP and native OSPFv3 config, convergence timing.

## Earlier work
The static analysis engine, Containerlab / Proxmox / adopt / provision backends, web UI (lab, office and city views),
add-device planner, native router / firewall / switch config generation, and the Academy (a tiered networking course
with exams, flashcards, cheat sheet, tools and troubleshooting cases) predate this log. See `docs/ROADMAP.md`.
