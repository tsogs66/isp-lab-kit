# topolab: network topology as code

One `topology.yaml` drives **two engines**:

| Engine | What it does | Needs | Speed |
|---|---|---|---|
| **Analysis** (built, this repo) | Checks the design before anything runs: VLAN/trunk/native mismatches, LAG rules, L2 loops and STP, IP plan, gateways, HA/VIP consistency, **blast radius** (what breaks when X fails) and failover **scenarios** with assertions | Python only | milliseconds |
| **Runtime** (first exporter built) | Turns the same file into a [Containerlab](https://containerlab.dev) topology with per-node setup commands (bridges, VLANs, bonds, addresses, routes) | Docker + containerlab | minutes |

The existing kit (Proxmox + pfSense/MikroTik/VyOS VMs) stays the *high-fidelity* runtime for your exact production
design. `topolab` is the generic, portable layer in front of it.

```
pip install -e topolab[dev]
topolab validate  examples/isp-lab.topology.yaml          # design checks (-v shows info, --strict fails on warnings)
topolab blast     examples/isp-lab.topology.yaml          # single points of failure (--depth 2 = pairs)
topolab scenario  examples/isp-lab.topology.yaml          # run the file's failover scenarios against the model
topolab stp       examples/isp-lab.topology.yaml          # root bridge, blocked ports
topolab export    examples/isp-lab.topology.yaml containerlab -o isp-lab.clab.yml
topolab export    examples/isp-lab.topology.yaml mermaid        # paste into a GitHub README
topolab schema -o schema/topology.schema.json             # JSON Schema for editor completion
topolab import-ipplan ../reference/ipplan.json            # bring in the kit's VLAN table
```

Exit codes make it CI-friendly: `validate` exits 1 on errors, `blast` exits 1 when a single point of failure exists
(declare the ones you accept as scenarios with `reachable: false`), `scenario` exits 1 on a failed assertion.

## What the example shows

`examples/isp-lab.topology.yaml` is the kit's design, reduced: 2 ISPs, pfSense MAIN/BACKUP (CARP, active-backup
LAGG across both switches), 2 core switches with an LACP ISL and RSTP, a MikroTik BNG, an OLT + CPE, and Proxmox
service containers. Running `blast` on it honestly reports the real single points of failure of that design: the lone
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
src/topolab/export.py   containerlab, mermaid
docs/SCHEMA.md         field reference and modelling rules
docs/ROADMAP.md        what is deliberately not done yet
```

## Honest limitations (v0.1)

* Reachability is **L2/L3 connectivity**, not routing or policy: forwarding nodes (routers/firewalls/ISP/BNG) are
  assumed to have full routes, and **firewall rules are not evaluated**. A "reachable" can still be blocked by a rule.
* STP is a single-instance RSTP model (no MSTP/PVST instances, no timers, no convergence time).
* IPv4 is the tested path; addresses parse as IPv6 but IPv6-specific checks do not exist yet.
* The Containerlab exporter is covered by structure tests only; **it has not been run against a live containerlab**.
  pfSense/OPNsense have no container image and are exported as Linux stand-ins; RouterOS/VyOS get kind + links, not config.
* OLT/PON is only a trunk-like L2 device. Nothing models optics, ONU registration or OMCI.
