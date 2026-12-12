# Adding equipment: plan, prediction, setup guide

`topolab add` (CLI) and **+ Add device** (web UI, `topolab serve`) answer: *"I want to plug this thing in here and let it
reach that — what do I configure, and what will happen?"*

You choose: a device type (`topolab catalog`), the switch (and optionally the port), the network (VLAN, or the tagged VLANs
for an access point / downstream switch), an address (auto or fixed), what it **can reach** and what it **must not reach**
(`internet`, a node, `node:tcp/443`, `vlan:ID`).

The planner edits a copy of your topology (comments are kept) and then **re-runs the routing-aware analysis**:

| Output | What it is |
|---|---|
| Changes | the new node, cable and switch port; VLAN allowed on the trunks that must carry it; VLAN gateway interface created on the routers (and their HA peer) when the VLAN is new; ACL permits/denies (on every HA peer); a static route when a router has no path |
| Prediction | per wish: reachable or not, the hop path, why not, and whether it survives losing each node on the path or the switch it hangs from |
| Regressions / new problems | existing intents that would break, validation errors/warnings the change introduces |
| Setup guide | ordered steps with copy-paste commands per vendor (pfSense, RouterOS, VyOS, Linux/OVS, generic Cisco-style) |
| `new_yaml` | the updated topology; `--apply` / "Apply to topology" writes it |

```bash
topolab add examples/isp-lab.topology.yaml --template nas --name nas1 --switch sw-a --vlan 60 \
    --reach internet --reach radius:udp/1812 --deny vlan:99            # dry run: prints the plan
topolab add FILE ... --apply -o new.yaml                                 # also write the result
```

## Limits (read these)

- It plans against the *model*. Nothing is pushed to real devices; the guide is what *you* type. Commands for pfSense/RouterOS/VyOS
  are templates: check them against your versions.
- A port that is not declared in the topology is proposed as a *new* port and flagged; verify it exists physically.
- Rules are generated at the front of the existing list on the nearest firewall/forwarder; review them (security-relevant ones are flagged).
- If something cannot be done automatically it is listed under "unresolved" instead of being guessed.
- Round-tripping through ruamel.yaml keeps comments but may re-space column-aligned flow mappings.
