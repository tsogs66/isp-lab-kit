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
| `ha_groups[]` | `name`, `protocol` (carp, vrrp, mlag, stack, none), `members[]` |
| `intents[]` | `name`, `from`, `to`, `expect` (reachable/unreachable). Default: every server/host/client/cpe must reach every `internet` node |
| `scenarios[]` | `name`, `fail: [node:x, link:ID]`, `expect: [{intent|from+to, reachable}]` |

## Node
`name`, `role` (switch router firewall bng isp internet olt server host client cpe), `kind` (runtime family: linux frr
vyos routeros pfsense ovs opnsense generic), `model`, `image`, `forwards` (default: true for router/firewall/bng/isp/internet),
`gateway`, `ha_group`, `stp {enabled, priority, mode}`, `interfaces[]`, `svis[]`, `routes[]`, `services[]`, `tags`.

## Interface
| field | meaning |
|---|---|
| `mode: access` + `vlan` | bridged port, untagged in one VLAN |
| `mode: trunk` + `native`, `allowed` (`all` or list) | bridged tagged port; no `native` = untagged frames dropped |
| `mode: routed` (default) | L3 port: `addresses` (untagged) and/or `subinterfaces[{vlan, addresses, vips}]` (tagged) |
| `vips` | shared HA addresses (CARP/VRRP), no prefix; must sit in one of the interface's subnets |
| `type: lag` + `lag_mode` (lacp, static, active-backup) | logical port; carries the L2/L3 config |
| `lag: <name>` on a physical port | makes it a member; its own L2/L3 config is ignored |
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
