# Scenario format (netbuilder/scenarios/*.yaml)

Saved port plans use the same shape (/var/lib/netbuilder/plans/*.yaml), so the part-2 runner can load both.

    id: captive-portal-wifi-with-limiter        # file name without .yaml
    kind: scenario | plan
    version: 1
    status: plan | draft (not applied) | ...
    title: one line
    summary: one or two sentences
    briefer: |                                   # plain-language explanation: what, why, caveats
      ...
    requirements: [ ... ]                        # optional
    inputs: { ... }                              # optional: VLAN, subnet, rates, VMIDs ...
    steps:
      - id: short-id
        title: what this step does
        device: which guest / host
        plan: (optional) longer description
        why: why this step is needed (always filled)
        apply:
          method: qm set | pct set | pfSense GUI | kit csv + php | VyOS | RouterOS | shell ...
          commands: [ exact commands, in order ]
          gui: (optional) menu path for GUI steps
        verify: [ how to check this step ]
        rollback: [ how to undo this step ]
    verify: [ end-to-end checks ]
    rollback: [ full rollback, in order ]

Rules: every step has a why, every change has a rollback, and secrets are never written in a scenario. Use placeholders such as <SNMP_RO>.
