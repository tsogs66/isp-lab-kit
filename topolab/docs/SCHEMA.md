# topology.yaml reference (schema_version 1)

Authoritative definition: `src/topolab/model.py` (exported as `schema/topology.schema.json`). Unknown keys are errors.

## Top level
| key | |
|---|---|
| `schema_version` | `1` |
| `meta` | `name`, `description` |
| `vlans[]` | `id` (1-4094), `name`, `subnet`, `gateway`, `purpose` |
| `nodes[]` | devices, see below |
| `links[]` | cables: `id`, `a`, `b` as `node:interface`, `role`, `vlan`, `description` |
| `ha_groups[]` | `name`, `protocol` (carp, vrrp, mlag, stack, none), `members[]` (order = priority), `track_links`, `advert_interval_ms` (VRRP/CARP advertisement interval, default 1000; failover takes about three of them) |
| `intents[]` | `name`, `from`, `to`, `expect` (reachable/unreachable), `proto`, `port`, `max_rtt_ms`, `min_bandwidth_mbps` (a reachable intent also fails when the path is slower or narrower; links without `latency_ms` / `bandwidth_mbps` are not counted). Default: every server/host/client/cpe must reach every `internet` node |
| `scenarios[]` | `name`, `fail: [node:x, link:ID]`, `expect: [{intent|from+to, reachable, max_outage_ms}]` (`max_outage_ms`: the estimated failover time from `topolab convergence` must not exceed it) |
| `suppress[]` | `code`, `where` (optional: only findings whose location contains this), `reason` (required): accept a warning or info finding so `validate` stops reporting it. Errors cannot be suppressed, and a suppress that matches nothing is reported (`SUPPRESS-UNUSED`). The full list of check codes is in [CHECKS.md](CHECKS.md) |
| `access` | ISP subscriber plan, read by `topolab access`: `bng` (node), `subscribers`, `profiles[]` (`name`, `down_mbps`, `up_mbps`, `auth` pppoe/ipoe, `share`), `access_nodes[]` (`node`, optional `subscribers`; the rest split evenly), `online` (fraction with a session up, 1), `busy_hour_use` (average busy-hour throughput as a fraction of plan speed, 0.1), `uplink_mbps` (default: the BNG's isp/uplink links' `bandwidth_mbps`), `max_sessions`, `cgnat {public_pools, private_pool (100.64.0.0/10), ports_per_subscriber (2000), port_range_start (1024)}`, `qinq {s_vlan_start, c_vlan_start, c_vlan_mode subscriber/service, services}`, `option82 {circuit_id, remote_id}` (fields `{node} {port} {svlan} {cvlan} {n}`), `ipv6 {pool, pd_length (56), enabled_share, wan slaac/dhcpv6/none, wan_pool}` (delegated-prefix maths and an aligned block per access node), `radius {servers[], coa, interim_update_s (300), reconnect_window_s (120), capacity_rps}` (accounting rate and the login storm after a BNG restart). Planning figures, not measurements |

## Node
`name`, `role` (switch router firewall bng isp internet olt server host client cpe), `kind` (runtime family: linux frr
vyos routeros pfsense ovs opnsense generic), `model`, `image`, `forwards` (default: true for router/firewall/bng/isp/internet),
`gateway` (= default route, IPv4 or IPv6), `gateway6` (IPv6 default for a dual-stack node with an IPv4 `gateway`), `ha_group`, `stp {enabled, priority, mode, hello_time, forward_delay, max_age}`, `interfaces[]`, `svis[]`, `routes[]`, `ospf`, `bgp`, `nat`, `port_forwards[]`, `acl`/`acl_default`, `services[]`, `tags`.

## Interface
| field | meaning |
|---|---|
| `mode: access` + `vlan` | bridged port, untagged in one VLAN |
| `mode: trunk` + `native`, `allowed` (`all` or list) | bridged tagged port; no `native` = untagged frames dropped |
| `mode: routed` (default) | L3 port: `addresses` (untagged) and/or `subinterfaces[{vlan, addresses, vips}]` (tagged) |
| `vips` | shared HA addresses (CARP/VRRP), no prefix; must sit in one of the interface's subnets |
| `type: lag` + `lag_mode` (lacp, static, active-backup) | logical port; carries the L2/L3 config. `lacp_rate: fast` (LACPDU every 1 s, a dead member noticed in 3 s) or `slow` (30 s, 90 s); set the same on both ends |
| `stp.mode` (`stp`, `rstp`, `mstp`, `pvst`) | `stp` is classic 802.1D (30 s to 50 s to recover, using `hello_time` 2, `forward_delay` 15, `max_age` 20); the others recover in about a second |
| `type: loopback` | a virtual interface on no cable, always up: only `addresses` (use a /32). It is a connected route, goes into OSPF like any network, and is what iBGP sessions peer between (`update_source`) |
| `lag: <name>` on a physical port | makes it a member; its own L2/L3 config is ignored |
| `ospf_cost` (default 10; also on `svis`) | OSPF cost of sending out of this interface; subinterfaces use their parent's. Costs add up along a path and the cheapest total wins |
| `speed` (Mbit/s), `mtu`, `media` (rj45 sfp sfp+ sfp28 qsfp pon), `shutdown` | physical attributes, compared across each cable |

Bridged ports carry no L3; put the management/SVI address in node `svis[{vlan, addresses, vips}]`.

## Modelling rules (the part to be sure about)
1. A node **bridges** a VLAN between its access/trunk ports. Routed ports never bridge.
2. A node **forwards** at L3 between all segments it is attached to. Non-forwarding nodes leave their segment only through `gateway`, and that address must be owned by a forwarding node in the same segment (a VIP counts while any member of the HA group is alive).
3. A direct routed-to-routed cable is an untagged point-to-point segment; give it `vlan:` on the link to name it (e.g. pfsync = 250), otherwise it gets an internal id.
4. A routed port with untagged addresses joins whatever untagged VLAN its peer provides (access VLAN or trunk native).
5. LACP/static LAG members must go to **one** peer (MLAG/stack aside); active-backup may span two switches. In loop analysis only the first member of an active-backup bond forwards; for failure analysis all members are redundancy.
6. Failures: `node:NAME` kills the node and its cables; `link:ID` one cable. A LAG survives while any member cable lives.

## Check codes
`REF-*` references and duplicates, `L2-*` per-cable and LAG problems (native/untagged mismatch, pruned trunks, MTU, media,
speed, LAG mode, multi-chassis LACP), `L3-*` addressing (duplicate IP in a segment, outside VLAN subnet, VIP subnet,
gateway not owned/not forwarding, subnet overlap), `HA-*` (VIP mismatch, single member), `STP-*` (unprotected loop,
protected redundancy info, root, blocked ports, VLAN partitioned by STP, default priorities), `INT-*` (intent broken in baseline).

## Routing, NAT and policy (v0.2)
| field | meaning |
|---|---|
| `routes[]` | `prefix`, `via` (next-hop IP, must be owned on an attached segment), `metric` (lower wins), `distance` (administrative distance, default 1; use e.g. 200 for a floating static route behind OSPF or BGP), `monitor` (address beyond the next hop that must answer, like dpinger/check-gateway) |
| `gateway` | default route via that IP (the only routing config a host needs) |
| `bgp` | `enabled`, `asn`, `networks` (originated only if already in the RIB), `community_local_pref` ({"ASN:value": local-pref}: routes carrying that community get that local-pref on this router), `aggregates[]` (`prefix`, `summary_only`: a summary is originated while a more-specific is in the BGP table), `redistribute` (`connected`, `static`, `ospf`), `redistribute_deny`, `redistribute_deny_tags` (static routes with these tags are not redistributed), `maximum_paths` (1-16, default 1: install that many equal-cost paths), `neighbors[] {peer, remote_as, relationship (customer/provider/peer), import_deny[], export_deny[], default_originate, local_pref (default 100, higher wins), prepend (0-10 extra copies of our AS on export), community (`no-export` / `no-advertise`: attached to routes we send; the receiver will not pass them out of its AS / at all), med (MED we send, default 0; lower wins, only between routes from the same neighbouring AS), weight (0-65535, local to this router, beats local_pref), max_prefix (the session drops if the neighbour offers more prefixes), bfd (run BFD for this session when the neighbour does too), update_source (interface the session is sourced from), multihop (eBGP to a non-adjacent address)}`. A neighbour that is not on a shared segment (a loopback) is up when this side has `update_source`, both sides have a route to the other's address and each neighbour entry points at the other's source address; the route to it is not checked hop by hop. Policy on a neighbour: `remove_private_as` (strip private AS numbers from what we send when the path holds only private ones), `allow_as_in` (0-10: accept our own AS in a received path that many times), `import_deny_communities` / `export_deny_communities` (refuse or never send routes carrying them), `community_scrub` (drop every community from what we send, then add `community`). Router-wide policy: `community_prepend` ({"ASN:value": n}: routes carrying that community are sent to eBGP neighbours with n extra copies of our AS: a service the customer triggers with a tag), `accept_blackhole` (a route carrying the blackhole community 65535:666 becomes a discard route here, RFC 7999). Router-wide: `cluster_id` (reflector cluster, default the node name; reflectors for the same clients share one, and a route that already carries a reflector's own id is dropped). Router-wide: `keepalive` (60) and `holdtime` (180: how long a silent failure takes to notice), `always_compare_med` (compare MED between different neighbouring ASes), `ebgp_distance` (20) and `ibgp_distance` (200); an aggregate may set `as_set`. A neighbour with the same AS is **iBGP**: routes learned over iBGP are not passed to other iBGP peers (so peer every router of the AS directly, or make one a **route reflector**: `route_reflector_client: true` on its neighbour entry for each client. A reflector passes client routes to everyone and other iBGP routes to its clients. One level only: no clusters, originator-id or confederations), the AS path is not extended inside the AS, next-hop-self is assumed, eBGP beats iBGP at equal path length, and iBGP routes show distance 200. Peers are direct addresses, not loopbacks. A session is up only if **both** ends configure each other with the right AS and the peer address is reachable. Best path: highest `local_pref`, then shortest AS path (prepends count), then lowest neighbour address; AS-path loops are dropped, and `relationship` applies the usual rule: routes learned from a provider or peer are not re-exported to another provider or peer |
| `ospf` | `enabled`, `networks` (empty = all connected), `area` (default `0`; every interface not matched by `areas`), `reference_bandwidth_mbps` (auto-cost from link `bandwidth_mbps`; an `ospf_cost` you set always wins), `passive_interfaces[]` (advertised, no adjacency), `ranges[]` (`area`, `prefix`: ABR inter-area summary), `stub_areas[]` (areas this router treats as stub: no external routes, the ABR injects a default; every router in the area must agree; not area 0), `nssa_areas[]` (like a stub, but a router inside may redistribute externals; routers outside see them, externals of the rest do not enter; the ABR sends a default only with `nssa_default_originate`), `redistribute_tag` (tag stamped on the externals this router originates; carried through OSPF and refusable with `redistribute_deny_tags`), `areas[] {id, networks[]}` (interfaces whose subnet lies in one of these prefixes are in that area; a router in two areas is an ABR; `0.0.0.0` means 0), `default_originate`, `redistribute` (`connected`, `static`, `bgp`), `hello_interval` (10) and `dead_interval` (40): neighbours must agree or they never form an adjacency; the dead interval is also how long a silent failure takes to notice; `bfd` (detect failures with BFD instead), `redistribute_metric` (external metric of redistributed routes, default 20), `redistribute_metric_type` (`e2` default: the metric alone is compared; `e1`: the SPF cost is added), `maximum_paths` (1-64: cap on equal-cost next hops), `distance` (default 110), `redistribute_deny` (prefixes and their more-specifics never redistributed), `redistribute_deny_tags` (static routes carrying these `tag`s are not redistributed). Neighbours = OSPF nodes sharing a segment *and* subnet; the cost of a path is the sum of the sending interfaces' `ospf_cost` (default 10 per hop); every equal-cost next hop is installed (ECMP) |
| `nat` | interface names whose egress traffic is masqueraded to the interface address; replies are traced back through the NAT |
| `port_forwards[]` | destination NAT: `{iface, port, proto (tcp), to, to_port}`. Traffic to the node's address on `iface` at `port` is rewritten to `to` (an address owned by an inside node). ACLs see the translated address and port. Checks `DNAT-IFACE`, `DNAT-TARGET` |
| `acl[]` + `acl_default` | `action`, `src`, `dst`, `proto`, `port`, `log` (generated config logs the match; the simulation ignores it); first match wins on transit traffic; replies of permitted flows pass; a rule with a port never matches a plain ping |
| `management_allow[]` | `src` (address, prefix or `any`), `proto`, `port` (default tcp/22), `comment`. Protects the device itself: the generated local (input) firewall drops everything except replies, ping, the routing and HA protocols this node runs (OSPF, BGP neighbours on tcp/179, VRRP) and these rules. Config only: the simulation does not model traffic to a router |
| `antispoof` | `true` asks the generated config for a reverse-path filter (VyOS `source-validation strict`, RouterOS `rp-filter=strict`, Linux `rp_filter=1`, a bogon note for pfSense). Config only |
| `ha_groups[].track_links` | demote a member that has any dead cable so the VIP moves to a healthy member (off = plain CARP: a master with a dead uplink black-holes) |
| `bfd {interval_ms, multiplier}` (node) | timers of this node's BFD sessions (default 300 ms x 3). A session's detection time is the slower end's interval times the multiplier; it only exists when both ends turn BFD on (OSPF `bfd`, BGP neighbour `bfd`) |

Route selection: longest prefix, then distance (connected 0, static 1, eBGP 20, OSPF 110), then metric. A static route whose next hop
is unresolvable (or whose `monitor` is silent) is skipped; a *connected* route never falls back. A VIP is served by the first
living member of its HA group (members order).

New codes: `INT-NO-ROUTE` (connected but not routable, with the failing hop), `ROUTE-NEXTHOP`, `ROUTE-SELF`, `NAT-IFACE`,
`ROUTE-NO-DEFAULT` (info), `REF-DUP-NAME`, `REF-HA-DUP-MEMBER`, `L3-SVI-NO-PORT`, `L3-SVI-DUP`, `ROUTE-DUP`, `ROUTE-SHADOWED` (static route lint), `OSPF-NOIF`, `BGP-PEER-DOWN`, `BGP-PEER-NO-BGP`, `BGP-ASN-MISMATCH`, `BGP-ONE-SIDED`, `BGP-NET-NOT-IN-RIB`, `REDIST-NO-PROTOCOL`, `L2-BW-SPEED` (link bandwidth above its port speed), `DNAT-DUP`, `INT-DUP-NAME`, `INT-PORT-PROTO`, `ACL-SHADOWED` / `ACL-PERMIT-ALL` / `ACL-PORT-PROTO` (ACL lint), `REDIST-TAG-UNUSED` (a deny tag that filters nothing), `REDIST-LOOP` (BGP and OSPF redistributed into each other on one node without `redistribute_deny` on both sides), `BGP-DUP-PEER`, `BGP-COMMUNITY-UNUSED`, `BGP-RR-EBGP` (reflector-client flag on an eBGP neighbour), `BGP-IBGP-NOT-FULL-MESH` (a reflector with a client satisfies it), `BGP-LEAK-RISK` (a multi-homed node whose neighbours have no `relationship` and no `export_deny`: it may become a transit between its providers).

## Live lab diff
`topolab run FILE [SCENARIO] [--deploy] [--destroy] [--dry-run]` applies each scenario's `fail:` to a running Containerlab lab
(`docker pause` for nodes, `ip link set down` on both ends for cables), probes from inside the source container
(`ping`, or `nc -z` when the intent has proto/port), restores, and prints model vs lab per expectation. Exit 1 on any mismatch.
