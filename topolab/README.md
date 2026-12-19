# topolab: network topology as code

One `topology.yaml` drives **two engines**:

| Engine | What it does | Needs | Speed |
|---|---|---|---|
| **Analysis** (built, this repo) | Checks the design before anything runs: VLAN/trunk/native mismatches, LAG rules, L2 loops and STP, IP plan, gateways, HA/VIP consistency, **blast radius** (what breaks when X fails) and failover **scenarios** with assertions | Python only | milliseconds |
| **Runtime** (built, **not yet run on a real lab**) | Turns the same file into a [Containerlab](https://containerlab.dev) topology **or a Proxmox VE lab** (LXC containers, one isolated bridge per cable) with per-node setup commands (bridges, VLANs, bonds, addresses, routes, NAT, ACLs). `topolab run` then applies the scenarios' failures to the live lab and **diffs what happened against the model's prediction** | Docker + containerlab | minutes |

The existing kit (Proxmox + pfSense/MikroTik/VyOS VMs) stays the *high-fidelity* runtime for your exact production
design. `topolab` is the generic, portable layer in front of it, and it also has its own Proxmox backend that does not
use the kit's scripts.

## Install (standalone: needs only Python 3.10+, nothing from the rest of this repo)

```
pipx install "git+https://github.com/tsogs66/isp-lab-kit@main#subdirectory=topolab"   # or: pip install ./topolab
# update a Proxmox host (kit scripts, Network Builder if installed, topolab) straight from GitHub, as root:
#   bash <(curl -fsSL https://raw.githubusercontent.com/tsogs66/isp-lab-kit/main/scripts/update-proxmox.sh)
# or without Python: docker build -t topolab topolab/ && docker run --rm -p 127.0.0.1:8080:8080 topolab
```

## Use

```
topolab serve                                              # web UI on http://127.0.0.1:8080 (editor, diagram, problems, intents, blast radius, per-router routing tables and BGP sessions, click-to-fail)
topolab validate  examples/isp-lab.topology.yaml          # design checks (-v shows info, --strict fails on warnings, --ignore CODE skips one, --group groups by area)
topolab checks    [--prefix BGP] [--markdown]               # every check code with its severity and message (docs/CHECKS.md)
topolab blast     examples/isp-lab.topology.yaml          # single points of failure (--depth 2 = pairs)
topolab scenario  examples/isp-lab.topology.yaml          # run the file's failover scenarios against the model
topolab convergence examples/bgp-multihome.topology.yaml --fail-node isp-a   # how long each intent is down, from carrier / BFD / OSPF dead / BGP hold / VRRP timers (--no-carrier for virtual ports)
topolab access    examples/isp-access.topology.yaml       # ISP plan: BNG sessions, uplink oversubscription, CGNAT sizing, QinQ VLAN plan, option 82, IPv6 prefix delegation, RADIUS load (--config adds a RouterOS starting point, --limits finds the subscriber count where the first limit is hit)
topolab firewall examples/zone-firewall.topology.yaml    # zone matrix: what each zone may send to each other zone (the intents in the file prove it)
topolab routes    examples/ospf-summary-address.topology.yaml    # OSPF external summarisation (summary-address): one E2 route for two customer blocks
topolab validate  examples/ospf-dr.topology.yaml                # OSPF DR/BDR election, priorities, point-to-point links
topolab stp       examples/isp-lab.topology.yaml          # root bridge, blocked ports (one tree per MSTP/PVST instance: examples/stp-instances.topology.yaml; port cost, root guard, BPDU guard: examples/stp-guards.topology.yaml; port priority, loop guard, UDLD: examples/stp-port-priority.topology.yaml)
topolab trace     examples/bgp-multihome.topology.yaml pc web   # BGP example: primary/backup ISPs, local-pref, prepending
topolab routes    examples/bgp-policy.topology.yaml --node upstream   # BGP policy: community-triggered prepend, private-AS removal, community scrub, blackhole community
topolab trace     examples/ibgp-loopback.topology.yaml pc1 pc2 --explain   # iBGP between loopbacks, route reflector with a cluster id, an NSSA area
topolab config    examples/ipv6-management.topology.yaml --node edge --vendor linux   # the router's own input policy in IPv4 and IPv6
topolab trace     examples/nat66.topology.yaml internet pc    # NPTv6: IPv6 prefix translation, fd00:1::/64 <-> 2001:db8:1::/64
topolab validate  examples/dual-stack-nat.topology.yaml       # IPv4+IPv6 firewall rules, masquerade limited to one LAN, NAT exemption
topolab trace     examples/static-nat.topology.yaml internet mail --proto tcp --port 25   # static 1:1 NAT: one public address for the mail server
topolab trace     examples/ospf-areas.topology.yaml pc1 pc2     # OSPF example: backbone plus two branch areas, ABRs, default originate
topolab routes    examples/ospf-nssa.topology.yaml --node core  # totally-NSSA branch, translator election, OSPF authentication
topolab diff      old.topology.yaml new.topology.yaml       # what a change does: links, routes, intents (incl. latency and bandwidth targets and round-trip changes), diagnostics, SPOFs (exit 1 on a regression; good for review)
topolab routes    examples/isp-lab.topology.yaml          # routing table per router + BGP sessions (--node, --fail-node, --fail-link, --json)
topolab trace     examples/isp-lab.topology.yaml mt-bng internet   # hop-by-hop path, exit 1 if unreachable (same failure flags; --all lists every equal-cost path; with link latency_ms / bandwidth_mbps set it also reports round-trip time and the bottleneck)
topolab report    examples/isp-lab.topology.yaml -o report.md   # add --format html, --section routing,intents, --list-sections   # one design report: devices, VLANs, cables, address plan, routing, intents with latency/bandwidth, single points of failure, open problems
topolab export    examples/isp-lab.topology.yaml containerlab -o isp-lab.clab.yml
topolab export    examples/isp-lab.topology.yaml mermaid        # paste into a GitHub README
topolab run       examples/isp-lab.topology.yaml --deploy --destroy   # Containerlab: apply failures, probe, diff vs model
topolab proxmox plan|prepare|up|run|down examples/isp-lab.topology.yaml --pve pve.yaml   # Proxmox VE backend, see docs/PROXMOX.md
topolab config    examples/isp-lab.topology.yaml --check        # are the generated route-maps/prefix-lists defined, rule numbers unique; `topolab config-diff old.yaml new.yaml` shows what changes per device
topolab config    examples/isp-lab.topology.yaml -o cfg/        # native VyOS / RouterOS / pfSense checklist / Linux config per router and firewall (text only, docs/NATIVECONFIG.md)
topolab schema -o schema/topology.schema.json             # JSON Schema for editor completion
topolab import-ipplan ../reference/ipplan.json            # bring in the kit's VLAN table
topolab import-clab lab.clab.yml -o topology.yaml --check # Containerlab file -> skeleton (+ what could not be mapped)
topolab import-cml lab.yaml -o topology.yaml              # CML 2 lab export -> skeleton (IOS-style config parsed)
topolab import-eve lab.unl -o topology.yaml                 # EVE-NG lab -> skeleton (nodes, cables, shared networks as switches)
topolab new     leaf-spine --size 4 -o fabric.yaml   # a starter topology: small-office, dual-wan, campus or leaf-spine (no name lists them); checked, with intents and failure scenarios
topolab edit    topology.yaml --op '{"op":"add_link","a":"pc:eth0","b":"sw"}' -w   # one validated edit (comments kept; refused if it would break the topology; prints the problems it adds or clears)
topolab edit    topology.yaml --op '{"op":"add_acl","node":"fw","action":"deny","dst":"10.0.0.0/24","proto":"tcp","port":23}' -w   # also add_intent/remove_intent, remove_acl, set_acl_default, add_vlan/remove_vlan, add_scenario/remove_scenario (remove_node and remove_link accept "tidy": true to also drop intents, scenario entries and HA places that refer to them)
topolab fix     topology.yaml [--apply 1,2|all] [-w]   # fixes for problems that have one (undefined VLAN, MTU/bandwidth mismatch, LAG mode/LACP rate mismatch, shadowed ACL rule, ACL port without protocol, duplicate intent, unused VLAN, intent on an unknown device, intent port without protocol, ACL rule that can never match, scenario with no expectations); each is tried before it is offered
topolab import-drawio diagram.drawio -o topology.yaml      # draw.io diagram -> skeleton (boxes, connectors, interface names from edge labels)
topolab import-netbox --devices d.json --interfaces i.json --cables c.json [--ip-addresses a.json] [--vlans v.json]
topolab import-netbox --bundle netbox.json                # the single file `export netbox` writes
topolab export FILE cml -o lab.yaml                       # CML 2 lab (IOS-style config per node; never loaded into CML)
topolab export FILE netbox -o netbox.json                 # NetBox-shaped devices/interfaces/cables/addresses/VLANs
topolab export FILE csv-ip|csv-vlans|csv-cables|csv-inventory   # tables for spreadsheets
topolab export FILE drawio|dot|eve                         # draw.io diagram, Graphviz DOT, EVE-NG lab (none opened in those tools)
```

The web UI is a single local page with no external resources and **no login**: it binds to 127.0.0.1 and refuses foreign
`Host` headers. Do not expose it to a network. It never reads or writes files on the server; Open/Save use your browser.

Exit codes make it CI-friendly: `validate` exits 1 on errors, `blast` exits 1 when a single point of failure exists
(declare the ones you accept as scenarios with `reachable: false`), `scenario` exits 1 on a failed assertion.

## What the example shows

`examples/isp-lab.topology.yaml` is the kit's design, reduced: 2 ISPs, pfSense MAIN/BACKUP (CARP, active-backup
LAGG across both switches), 2 core switches with an LACP ISL and RSTP, a MikroTik BNG, an OLT + CPE, and Proxmox
service containers. Reachability is **routing-aware**: hop-by-hop over per-node routing tables (connected, static/default, OSPF-lite),
NAT (masquerade and port forwards) with replies followed back through the NAT chain, stateful ACLs, CARP-style VIP mastership and monitored
gateway-group failover. A design that is cabled correctly but missing a route (or a NAT, or a return route) is reported as
`INT-NO-ROUTE` with the failing hop, instead of being passed as "connected". Running `blast` on it honestly reports the real single points of failure of that design: the lone
BNG, the OLT, the CPE link and the single-homed RADIUS container. The firewalls, ISPs, switches and ISL members are
redundant, and the scenarios assert it.

## Editor support

The first line of the example (`# yaml-language-server: $schema=...`) gives VS Code (YAML extension) completion and
inline errors from `schema/topology.schema.json`. The schema is generated from `src/topolab/model.py`; a test fails
if the committed file is stale.

## Layout

```
src/topolab/model.py    schema (pydantic) = source of truth
src/topolab/net.py      links -> port profiles -> VLAN carriage -> L2 segments -> reachability
src/topolab/checks.py   design checks with stable codes (L2-*, L3-*, HA-*, STP-*, REF-*, INT-*)
src/topolab/stp.py      loop detection + single-instance RSTP model
src/topolab/reach.py    intents, blast radius, scenarios
src/topolab/diffing.py  compare two topologies (the `diff` command)
src/topolab/export.py   containerlab, mermaid
src/topolab/runtime.py  Lab abstraction + scenario runner (model vs lab diff)
src/topolab/proxmox.py  Proxmox VE backend: plan, prepare, up, down, failure injection, probes
src/topolab/nativecfg.py native router/firewall config text (VyOS, RouterOS, pfSense checklist, Linux)
src/topolab/webapi.py   one-call analysis for the UI;  server.py = stdlib HTTP server;  web/index.html = the UI
docs/SCHEMA.md         field reference and modelling rules
docs/PROXMOX.md        Proxmox backend: steps, mapping, safety, known differences
docs/ROADMAP.md        what is deliberately not done yet
CHANGELOG.md           what changed recently (routing, commands, UI)
```

## Honest limitations

* **Routing is modelled, not emulated.** Static, default (`gateway`) and OSPF-lite (shortest path by per-interface `ospf_cost`, default 10, connected-prefix
  advertisement, optional `default_originate`, areas: neighbours need the same area, inter-area traffic crosses area 0 through an ABR, intra-area beats inter-area, inter-area summarisation on an ABR via `ranges` (the summary carries the highest component cost and replaces the specifics outside the area), stub areas via `stub_areas` (no externals, the ABR sends a default); no NSSA, summarisation or virtual links) and **BGP-lite** (eBGP, plus iBGP as a full mesh or with a route reflector, next-hop-self: both ends must be configured, local-pref, shortest AS path
  (with prepending), AS-path loop prevention, prefix deny lists, `default_originate`, customer/provider/peer export policy; MED sent per neighbour (`med`, compared only between routes from the same neighbouring AS, not carried over iBGP); only the well-known `no-export` / `no-advertise` communities (`community` per neighbour, no other
  communities) or timers. Redistribution is per source with a prefix deny list (`redistribute_deny`); OSPF redistributed routes carry an external metric (`redistribute_metric`, default 20) and static routes can carry a `tag` that `redistribute_deny_tags` filters on (OSPF carries the tag on its external routes, `redistribute_tag` stamps one, and another router can refuse it), and mutual redistribution is iterated up to 4 rounds. Also: loopback interfaces and BGP between loopbacks (`update_source`, `multihop`), route-reflector `cluster_id` with cluster-list loop prevention, NSSA areas. Routing details: OSPF E1/E2, `maximum_paths`, `distance`; BGP `weight`, `max_prefix`, `always_compare_med`, aggregate `as_set`, protocol distances; static `discard` (blackhole) routes and recursive next hops; `routes --protocol/--prefix` and `trace --explain`. OSPF installs every equal-cost next hop (ECMP) and `trace --all` lists the paths; BGP installs equal-cost paths only when `maximum_paths` is above 1 (default 1). `trace --flows N` sends N flows, each hashed over the equal-cost next hops at every router, and counts the path each takes (an illustration of the split, not real packet hashing); a plain trace always takes the first next hop. OSPF runs as separate IPv4 and IPv6 instances (v6 next hops, v6-only links, `::/0` default), BGP sessions, prefixes and `default_originate` also work over IPv6, but v6 checks and native v6 config (BGP address families, OSPFv3) are not generated. No policy routing or
  convergence timing. A static route with a dead next hop is skipped (assumes gateway tracking); `monitor:` models checking
  an address beyond the next hop.
* **ACLs are simple:** first-match on src/dst/proto/dst-port at forwarding nodes, replies of permitted flows pass. No zones,
  interface direction, or NAT-before-filter ordering. The kit's `netbuilder/backend/fwmodel.py` is richer and not yet imported.
* STP is a single-instance model (no MSTP/PVST instances). Its convergence time is an estimate from the mode and timers, not a simulation of BPDUs.
* IPv4 is the tested path. IPv6 has OSPF-style and BGP routing, a `gateway6` default for dual-stack hosts and an `L3-GW-FAMILY` hint, but no other v6-specific checks and no native OSPFv3 or v6 BGP config.
* **The Containerlab and Proxmox backends have never been run against a live containerlab / Proxmox host** (the sandbox
  has neither). They are covered by structure tests and a fake command runner; the web UI was exercised in a real browser. pfSense/OPNsense are exported as Linux
  stand-ins, RouterOS/VyOS get kind + links but no config, VIPs are plain secondary addresses (no CARP/VRRP failover); on Proxmox LACP LAGs become static bonds and
  route `monitor:` is not emulated, so expect model-vs-lab mismatches on HA/gateway-group scenarios until those are done.
* OLT/PON is only a trunk-like L2 device. Nothing models optics, ONU registration or OMCI.

## Add equipment (guided)

`topolab add` / the **+ Add device** button: pick a device, where it plugs in and what it may or may not reach; get the
topology changes, a route/ACL **prediction** (paths, failure survival, regressions) and an ordered **setup guide**.
See [docs/ADD-DEVICE.md](docs/ADD-DEVICE.md).

## Complete Proxmox lab: services, NAS, remote access

`topolab stack` is a catalog of the services a full lab runs (about 100, grouped into lab types such as home lab, multimedia, AI, development, cyber range, network training, voice and privacy; infrastructure services: routers and firewalls, LibreNMS, Prometheus, Grafana, ntopng, NetBox, Pi-hole, TrueNAS, Proxmox Backup Server, WireGuard, Tailscale, Cloudflare Tunnel and more) with how to run each one (LXC, VM, or Docker inside a Docker host VM), its footprint, ports and VLAN.

```
topolab stack list [--category nas] [--kind vm]       # the catalog
topolab stack show truenas                            # one service: footprint, ports, notes
topolab stack labs                                    # lab types: homelab, smarthome, media, ai, dev, netlab, cyberlab, voip, privacy, gaming + the infrastructure profiles
topolab stack build media,ai --add kali --remove vllm --cores 32 --ram-gb 256 --disk-gb 8000   # combine labs: bill of materials, hardware advice, does it fit?
topolab stack plan ultimate --cores 32 --ram-gb 128 --disk-gb 4000   # does it fit? exit 1 if not
topolab stack compose remote > docker-compose.yml     # starting point for the Docker services
topolab stack toolbox [--script]                      # the network tools worth installing, grouped
topolab export lab.yaml prometheus|alerts|smokeping|oxidized|librenms|ansible   # monitoring, alert rules and automation config for every device in the topology
topolab export lab.yaml zone --domain lab.test        # DNS names for every node address: hosts | zone | unbound | dnsmasq
topolab stack design ultimate -o lab.yaml             # a ready topology: VLANs, firewall rules, a node per guest, intents that prove the rules
topolab stack script homelab -o create.sh            # Proxmox pct/qm commands for every guest: sized, numbered, VLAN-tagged, addressed (review, then run it yourself)
topolab blueprint ultimate --ram-gb 128               # written host plan: storage, network, NAS, backup, remote access, hardening
topolab add topo.yaml --template truenas --name nas1 --switch sw1 --vlan 60   # place a catalog guest in your design
```

The web UI has a **Labs** page (`topolab serve`, then the Labs button, or `/labs`): tick lab types, enter your host size, fine-tune the service list, and see the guests to create, the capacity fit, hardware advice and the bill of materials, with downloads for the compose file, a ready topology and the Proxmox blueprint.

`validate` also warns when a port forward publishes an admin, storage or database port (`DNAT-RISKY-PORT`). Everything here is text and estimates: nothing has been deployed to a Proxmox host, and service sizes are planning figures, not vendor guidance.

## Office view

In `topolab serve`, **Office view** shows the network as a pixel-art office: every device is a worker at a desk (servers are robots,
switches are racks, ISPs are clouds), cables are glowing lines, packets run along the real hop paths of your intents, and status bubbles
show online / busy / idle / offline / "?" (an intent from that device is broken). Click a worker or a cable to fail it and watch the traffic move. Workers speak (`SEND` / `ROUTE` / `RECEIVE <intent>` as a packet passes, `NO ROUTE!`, `HELP! OFFLINE`), a device you add gets a `NEW HIRE!` popup, and **Floor plan** groups the desks into team rooms (edge, access, switching, services, outside world).

The office view routes every cable as a tidy right-angle corridor with flowing lights (white one way, orange the other) and sends
**mail**, **images** and **bits** along the real paths: a request goes out, is processed, and the reply comes back (web = mail out, image back;
RADIUS = mail both ways; ping/DNS = bits). Each worker shows simulated `TX`/`RX` byte counters. These numbers are derived from your intents,
not measured on a real network. Mouse wheel / pinch zooms, drag pans, and the buttons offer *Fit width* and *Fit all*.

Floor plan rooms are joined by a tiled corridor; cables between rooms run through doorways in the walls and along the corridor, and each
door slides open when mail, an image or bits pass through it (its lamp turns red if a cable through it is down). In the layered view the
hallways between the rows work the same way.

### City view (isometric)

The **City view** button renders the topology as an isometric city: routers are roundabouts, switches sorting yards with VLAN-coloured doors, firewalls checkpoint gatehouses with a barrier, the internet a lighthouse, ISPs harbours, HA pairs share a golden key that flies to the new master on failover. Links are roads, packets are cars carrying mail/image/bit parcels; denied intents drive to the blocking node and get stamped. Zoom/pan/click-to-fail work as in the office view. Traffic is simulated from your intents, not measured.

## Academy (learn networking, Layer 1 to Layer 3)

`topolab serve` also serves a self-contained course at **/academy** (linked from the Lab header). It is built to take a complete beginner to a working network technician:

- **6 tiers**: Foundations, Layer 1, Layer 2, Layer 3 addressing, Layer 3 routing and services, Design and troubleshooting. Each tier has 4–11 lessons (46 in total, including operations and recovery, Layer 2 security, Wi-Fi security, IPv6 in practice, TCP and ports, monitoring, QoS and VPNs, TLS, WAN and broadband access, and DNS in depth) that explain what, how and why, with an animation or simulator for each key idea (packet walks for ARP, DHCP, STP, VLAN trunks, NAT, OSPF, VRRP, TCP, DNS, traceroute; a signal/noise lab; a switch MAC-learning lab; a subnet visualiser; longest-prefix lookup; fibre and cable pin-out visuals), the commands to run, common mistakes and takeaways. Terms are linked to a glossary. A searchable, printable **Cheat sheet** (`/academy#/cheat`) collects every lesson's key points and commands on one page. **Flashcards** (`/academy#/flash`) drill the glossary terms and remember the ones you know. A failed exam lists the topics you missed, with a one-click practice set for them. The home page has a "Continue" button that jumps to your next unread lesson, your exam, or the certificate. Accessibility: keyboard focus outlines, a skip link, screen-reader labels on questions and feedback, and reduced-motion support for animations. Once every tier is passed, a mixed **Final review** (`/academy#/final`) draws 5 questions from each tier and shows where to revise. A **Tools** page (`/academy#/tools`) has a subnet calculator and a decimal/hex/binary converter for checking your own working. Three guided **Troubleshooting cases** (`/academy#/cases`: DNS outage, a PC with no address, a duplex mismatch) let you choose each next diagnostic step, read the output, and name the root cause.
- **Practice and drills**: unlimited random questions with explanations, plus applied drills with freshly generated numbers (subnetting, VLSM, summarisation, PoE and fibre budgets, switch learning, root-bridge election, routing lookups, ACLs, PAT, fault diagnosis from command output).
- **Read-the-output exercises**: realistic, freshly randomised terminal output (interface counters, MAC table, trunk, ping and traceroute, IP config, routing table, OSPF neighbours, DNS lookups, switch logs) to interpret, the way a technician reads a screen.
- **Gated exams**: each tier exam draws 20 random questions and 5 practical exercises; you need 80 % on both to unlock the next tier. Every tier's bank holds at least 100 distinct questions (checked by a test), and the drills are generated, so exams differ every time.
- **Real-world lessons, program-based exercises**: lessons, topics, quick checks and questions teach general networking (vendor- and program-neutral); a test enforces that. The running program appears only in clearly marked **"In the program"** examples and exercises: the sample-network exercises on `/academy#/lab` ("Program exercises") and, in Tier 5, an optional exam exercise where the analyser grades your outage prediction.
- **Weak areas**: per-topic accuracy is tracked on your device, and a drill practises only the topics you miss.
- Progress is stored in the browser only; a printable certificate is issued after tier 5. It is a self-assessment, not an industry certification.
