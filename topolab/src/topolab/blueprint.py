"""A written blueprint for the Proxmox host that runs a complete networking lab: storage, network, guests, NAS, backup, remote
access, monitoring and hardening. Text only. topolab never runs any of it; every command is for you to read first."""
from __future__ import annotations

from . import stackplan
from .stacks import CATEGORIES, SERVICES

VMID_START = 800     # leaves the kit's lab range (9000-9899) alone


def vmids(ids: list[str]) -> dict[str, int]:
    out, cat_i = {}, {c: n for n, c in enumerate(CATEGORIES)}
    count: dict[str, int] = {}
    for i in ids:
        s = SERVICES[i]
        if s.kind == "docker":
            continue
        c = s.category
        out[i] = VMID_START + cat_i[c] * 20 + count.get(c, 0)
        count[c] = count.get(c, 0) + 1
    if any(SERVICES[i].kind == "docker" and SERVICES[i].category != "lab" for i in ids) and "docker-host" not in out:
        out["docker-host"] = VMID_START + cat_i["platform"] * 20 + count.get("platform", 0)
        count["platform"] = count.get("platform", 0) + 1
    if any(SERVICES[i].kind == "docker" and SERVICES[i].category == "lab" for i in ids):
        out["docker-lab"] = VMID_START + cat_i["lab"] * 20 + count.get("lab", 0)
    return out


def arc_limit_gb(host_ram_gb: float, guest_ram_gb: float) -> float:
    """ZFS ARC cap: what is left after guests and 2 GB for Proxmox, never more than half the RAM and never below 2 GB."""
    return round(max(2.0, min(host_ram_gb / 2, host_ram_gb - guest_ram_gb - 2)), 1)


def build(ids: list[str], host_ram_gb: float = 64, host_cores: int = 16, host_disk_gb: float = 4000) -> str:
    pl = stackplan.plan(ids, host_cores, host_ram_gb, host_disk_gb)
    t = pl.totals
    have = set(pl.services)
    ids_map = vmids(pl.services)
    arc = arc_limit_gb(host_ram_gb, t["ram_gb"])
    o = ["# Proxmox blueprint", "",
         f"For {len(pl.services)} services in {t['guests']} guests on a host with {host_cores} threads, {host_ram_gb:g} GB RAM and about {host_disk_gb:g} GB of disk. "
         "Estimates and suggestions, not a tested build: read each step, and run nothing you do not understand.", ""]
    if not all(v for k, v in pl.fits.items() if k in ("cpu", "ram", "disk")):
        o += ["> **The services do not fit this host** (see the capacity plan). Drop services or add RAM/disk before building.", ""]
    o += ["## 1. Host and storage", "",
          "- Boot Proxmox from a **mirrored pair** of small SSDs (ZFS RAID1), kept separate from guest and NAS data.",
          "- A fast pool (NVMe or SSD mirror) for VM and container disks; this is where routers and databases live.",
          "- A bulk pool for the NAS: hard disks in RAIDZ2 (or mirrors), never on a RAID card that hides the disks from ZFS.",
          f"- Cap the ZFS ARC so guests keep their RAM: about **{arc:g} GB** here (guests need {t['ram_gb']} GB).",
          "- Use ECC RAM if the NAS holds data you cannot lose. Turn on SMART monitoring and a scrub schedule.",
          "- Snapshots are not backups: the backup copy must live on another disk, another machine or offsite.", ""]
    if "truenas" in have or "samba" in have or "pbs" in have:
        o += ["## 2. NAS and backup", "",
              "Suggested dataset layout on the bulk pool (compression on, one dataset per purpose so snapshots and quotas are per purpose):", "",
              "```", "tank/nas/home        per-user folders          SMB", "tank/nas/media       large files               SMB + NFS",
              "tank/nas/labshare    ISOs, images, configs     NFS to Proxmox (ISO/template storage)",
              "tank/backup/pbs      Proxmox Backup datastore  local to PBS only", "tank/vmdata          optional NFS/iSCSI for guest disks", "```", ""]
        if "truenas" in have:
            o.append("- TrueNAS runs as a VM with the data disks (or an HBA) **passed through**. Do not give it virtual disks that sit on ZFS you already run: that stacks two copy-on-write layers.")
        if "samba" in have:
            o.append("- The Samba container is for a small share: bind-mount a host dataset into it. Unprivileged containers need uid/gid mapping for write access.")
        if "pbs" in have:
            o += ["- Proxmox Backup Server: nightly backups of every guest, prune to keep 7 daily / 4 weekly / 6 monthly, verify jobs weekly, and **test a restore** after the first run.",
                  "- Follow 3-2-1: three copies, two kinds of media, one offsite (a second PBS, or an encrypted sync to a cloud bucket)."]
        o += ["- Snapshot the NAS datasets hourly and daily with a retention you can explain, and replicate to a second box if you have one.",
              "- Give the NAS its own storage VLAN; only the clients that need shares can reach SMB (445) or NFS (2049). Never forward these to the internet.", ""]
    o += ["## 3. Network on the host", "",
          "- A **VLAN-aware bridge** (`vmbr0`) on a bond of two NICs (LACP if the switch supports it). Guests choose their VLAN with a tag on the virtual NIC.",
          "- A separate management bridge or VLAN for the Proxmox web UI (8006), SSH and PBS; nothing from the internet reaches it.",
          "- Out-of-band access (a second NIC or a serial console) so a bad network change does not lock you out.",
          "- For the lab itself keep one isolated bridge per cable (what `topolab proxmox up` builds) so test traffic never touches production.",
          "- For IDS and capture guests: an Open vSwitch **mirror** of the VLANs you want to inspect onto a dedicated capture NIC.",
          "- Use jumbo frames (MTU 9000) only on the storage VLAN and only if every device on that path agrees.", ""]
    o += ["## 4. Guests, IDs and VLANs", "",
          f"IDs start at {VMID_START} in blocks per category so you can read the category from the number. Keep topolab-managed lab guests (9000 to 9899) outside this range.", "",
          "| id | guest | type | vCPU | RAM MB | disk GB | VLAN |", "|---|---|---|---|---|---|---|"]
    gmap = {g.name: g for g in pl.guests}
    for name, vmid in sorted(ids_map.items(), key=lambda kv: kv[1]):
        g = gmap.get(name)
        if not g:
            continue
        v = SERVICES[name].vlan
        o.append(f"| {vmid} | {name} | {g.kind} | {g.cores} | {g.ram_mb} | {g.disk_gb} | {v} |")
    if any(SERVICES[i].kind == "docker" for i in pl.services):
        o += ["", "Docker services (inside `docker-host`): " + ", ".join(i for i in pl.services if SERVICES[i].kind == "docker") + ". "
              "Generate a starting compose file with `topolab stack compose`."]
    if pl.conflicts:
        o += ["", "Port conflicts to resolve:"] + [f"- {c}" for c in pl.conflicts]
    o += ["", "Suggested VLANs: **mgmt** (hypervisor, switches, jump host), **service** (monitoring, DNS, IPAM, RADIUS, logs), **storage** (NAS, backups), "
          "**dmz** (reverse proxy, VPN), **subscriber / lab** (test traffic), and one per user group in the real network.", ""]
    remote = {"wireguard", "tailscale", "cloudflared", "openvpn", "npm", "guacamole", "authelia"} & have
    o += ["## 5. Remote access", ""]
    if remote:
        o += ["Choose **one or two** entry points and keep everything else closed:", ""]
        if "wireguard" in have:
            o.append("- WireGuard: forward one UDP port (51820) from the firewall to the VPN guest. Clients get a route to the service and management VLANs only. Keep the admin UI off the internet.")
        if "tailscale" in have:
            o.append("- Tailscale subnet router: no inbound port at all; approve the advertised routes, and use ACLs so a phone cannot reach the hypervisor.")
        if "cloudflared" in have:
            o.append("- Cloudflare Tunnel: publishes selected web apps with no public IP; pair it with Authelia or Cloudflare Access so apps are not open to everyone.")
        if "npm" in have:
            o.append("- Reverse proxy: terminate TLS here with automatic certificates; put CrowdSec in front if the proxy faces the internet.")
        if "guacamole" in have:
            o.append("- Guacamole: one browser page for SSH/RDP/VNC to every guest; enable two-factor on it.")
    else:
        o.append("Add a VPN (WireGuard or Tailscale) before you want access from outside: it is the one safe way in.")
    o += ["- **Never** forward the Proxmox UI (8006), SSH (22), SMB (445), NFS (2049) or any database to the internet; `topolab validate` warns about these (`DNAT-RISKY-PORT`).",
          "- Turn on two-factor for Proxmox users, use API tokens instead of the root password for tools, and keep a break-glass local account.", ""]
    o += ["## 6. Monitoring and alerts", "",
          "- Proxmox host: send metrics to the external metrics server (Prometheus via `pve-exporter`, or InfluxDB) and set the notification target so failed backups and disk alerts reach you.",
          "- Watch the things that fail quietly: ZFS pool health and scrub results, SMART, backup job age, certificate expiry, free disk."]
    if "ups-nut" in have:
        o.append("- UPS: run NUT on the **host**, not in a guest, so the host can shut everything down cleanly when the battery runs low.")
    o += ["- Keep the network model honest: `topolab diff` the design against what you changed, and commit `topology.yaml` to git.", ""]
    o += ["## 7. Hardening checklist", "",
          "- [ ] Proxmox updated, using the right repository for your subscription status",
          "- [ ] Host firewall enabled with management allowed only from the management VLAN or VPN",
          "- [ ] Two-factor on every human login; API tokens scoped to what each tool needs",
          "- [ ] SSH keys only, root login disabled or restricted",
          "- [ ] Guests: unprivileged containers by default; privileged only where a note above says so",
          "- [ ] Backups run, are encrypted, and a restore has been tested",
          "- [ ] No admin or storage port is published to the internet",
          "- [ ] Time sync works everywhere (certificates, logs and 802.1X depend on it)", ""]
    if pl.notes:
        o += ["## Notes from the capacity plan", ""] + [f"- {n}" for n in pl.notes] + [""]
    o += ["## Honest status", "",
          "Nothing in this blueprint has been run by topolab, and the service sizes are estimates. Treat it as a checklist to review with the "
          "upstream documentation for each product, and start with a few services rather than all of them."]
    return "\n".join(o) + "\n"


def host_script(ids: list[str], host_ram_gb: float = 64, host_cores: int = 16) -> str:
    """Host-prep commands. Printed, never run: review each line."""
    pl = stackplan.plan(ids)
    arc = arc_limit_gb(host_ram_gb, pl.totals["ram_gb"])
    arc_bytes = int(arc * 1024 ** 3)
    have = set(pl.services)
    s = ["#!/bin/sh",
         "# Proxmox host preparation suggested by topolab. NOT RUN BY topolab. Read every line; adapt pool and disk names first.",
         "set -eu", "",
         "# Limit the ZFS ARC so guests keep their RAM",
         f"echo \"options zfs zfs_arc_max={arc_bytes}\" > /etc/modprobe.d/zfs.conf",
         "update-initramfs -u -k all", ""]
    if {"truenas", "samba", "pbs"} & have:
        s += ["# Datasets on an existing pool named 'tank' (create the pool yourself first: zpool create ...)",
              "zfs create -o compression=lz4 tank/nas", "zfs create tank/nas/home", "zfs create tank/nas/media", "zfs create tank/nas/labshare",
              "zfs create -o compression=lz4 tank/backup", ""]
    s += ["# Keep the pool healthy: monthly scrub is already scheduled by Debian's zfsutils; check with `zpool status`",
          "# Metrics: install the exporter that Prometheus scrapes (package name varies by release; check apt-cache search pve-exporter)", ""]
    s += ["# Resource pools make the guest list readable in the UI"]
    for cid, title in CATEGORIES.items():
        if any(SERVICES[i].category == cid and SERVICES[i].kind != "docker" for i in pl.services):
            s.append(f"pvesh create /pools --poolid {cid} --comment \"{title}\"")
    return "\n".join(s) + "\n"
