# Proxmox backend

Deploys `topology.yaml` onto a Proxmox VE host as LXC containers (and optionally VMs) with **one isolated Linux bridge per
cable**, configures each container inside (bridges, VLANs, bonds, addresses, routes, NAT, ACLs: the same commands the
Containerlab exporter produces), and runs your scenarios against it, printing model vs lab per check.

> Status: unit-tested against a fake Proxmox host (command order, safety guards, failure injection, quoting). **Not yet run on
> a real Proxmox host.** Start with `plan` and `--dry-run`, and use a lab node, not production.

## Where it runs
`topolab` runs **on the Proxmox host** (needs `pct`, `qm`, `ip`) or **on your laptop with `--ssh root@host`** (key auth). The
topology file and your settings stay on the machine you run it from.

## Steps
```
cp examples/proxmox.example.yaml pve.yaml            # edit node, storage, mgmt_bridge
topolab proxmox plan   examples/isp-lab.topology.yaml --pve pve.yaml      # read the plan and notes first
topolab proxmox prepare --pve pve.yaml                                    # once: builds base CT template 9899 (needs internet via mgmt_bridge)
topolab proxmox up     examples/isp-lab.topology.yaml --pve pve.yaml      # create + start + configure
topolab proxmox run    examples/isp-lab.topology.yaml --pve pve.yaml      # failures + probes + model-vs-lab table
topolab proxmox down   examples/isp-lab.topology.yaml --pve pve.yaml      # remove this lab's guests and bridges
```
Add `--ssh root@pve` to drive a remote host and `--dry-run` to print every command without running it.

## How it maps
| topology | Proxmox |
|---|---|
| `links[]` entry | bridge `<prefix>b<N>` created with `ip link` (no port, no IP, STP off), exactly two guest NICs |
| node | CT `vmid_base + index`, cloned from the base template, name `<prefix>-<node>` |
| interface (physical, declared order) | guest `eth1..ethN` (only cabled ones exist) |
| node `kind` listed in `vm_templates` | VM cloned from that template (wired, **not configured**) |
| `fail: node:X` | `pct stop` / `qm stop`, restored with start **and the node's config re-applied** |
| `fail: link:ID` | `ip link set veth<vmid>i<n> down` (or `tap...` for VMs) on both host-side ports |
| probe | `pct exec <vmid> -- ping ...` / `nc -z` (VM sources cannot be probed: reported `n/a`) |

## Safety
* Guests use VMIDs `vmid_base..vmid_base+99` and are marked `topolab:<lab>` in their description. `up` refuses to run if
  any of those VMIDs holds something else; `down` refuses to destroy a guest without this lab's marker.
* Bridges are made with `ip link` and are **not** written to `/etc/network/interfaces`: your host network config is never edited,
  and a host reboot removes them (run `up` again).
* Nothing is ever attached to your real bridges; `mgmt_bridge` is used only by `prepare` and, if you opt in, `mgmt_in_lab`.
* `prepare` needs internet through `mgmt_bridge`; the lab itself has none (no route out), by design.

## Known differences from the model (printed as plan notes)
* **LACP becomes static `balance-xor`**: the Linux bridge between two containers cannot forward LACP PDUs (kernel restriction).
* **VIPs are plain secondary addresses**: no CARP/VRRP, so HA failover scenarios will mismatch until keepalived config is added.
* Route `monitor:` (gateway tracking) is not emulated.
* pfSense/RouterOS/VyOS nodes are Linux stand-ins unless mapped to VM templates (and VMs are not configured).
* Unprivileged containers: if `bond`/`iptables` commands fail, set `unprivileged: false` in the settings and re-run `prepare`.
  `modprobe bonding` on the host is required for bonds.
