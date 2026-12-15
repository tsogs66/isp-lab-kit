"""Profiles, capacity planning and docker-compose output for the service catalog.

`plan` answers: if I run these services, how many guests is that, how much CPU/RAM/disk, does it fit my host, which
Docker services fight over a host port, and which VLAN does each belong in. Estimates only.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .stacks import SERVICES, Service, get

PROFILES = {
    "minimal": ("Routing lab only", "Firewall, a router, a toolbox and a monitor: enough to learn on a small host.",
                ["pfsense", "vyos", "toolbox", "uptime-kuma", "docker-host"]),
    "isp-lab": ("ISP lab", "Edge routers, subscriber simulation, RADIUS/DHCP and the monitoring an ISP lab needs.",
                ["pfsense", "vyos", "routeros-chr", "frr", "bngblaster", "freeradius", "kea", "unbound", "librenms", "smokeping",
                 "uptime-kuma", "toolbox", "docker-host"]),
    "noc": ("Monitoring and NOC", "Everything for seeing the network: metrics, flows, logs, latency and config backup.",
            ["librenms", "prometheus", "grafana", "loki", "ntopng", "pmacct", "smokeping", "uptime-kuma", "oxidized", "graylog",
             "chrony", "toolbox", "docker-host"]),
    "nas": ("NAS and backup", "A ZFS NAS, a light file server, backups and sync.",
            ["truenas", "samba", "pbs", "syncthing", "docker-host"]),
    "remote": ("Remote access", "VPN in, publish services safely, browser access to every guest.",
               ["wireguard", "tailscale", "cloudflared", "npm", "guacamole", "authelia", "crowdsec", "docker-host"]),
    "security": ("Security", "Detection on mirrored traffic plus central logs.",
                 ["suricata", "zeek", "wazuh", "crowdsec", "graylog", "arkime"]),
    "ultimate": ("The complete lab", "Routing, ISP simulation, monitoring, flows, DNS/IPAM, NAS, backup, remote access, security, "
                 "identity and automation. Needs a serious host.",
                 ["pfsense", "opnsense", "vyos", "routeros-chr", "frr", "bngblaster",
                  "librenms", "zabbix", "prometheus", "grafana", "loki", "uptime-kuma", "smokeping",
                  "ntopng", "pmacct", "toolbox", "iperf3", "speedtest-tracker", "netshoot",
                  "pihole", "unbound", "kea", "netbox", "chrony",
                  "suricata", "crowdsec",
                  "truenas", "samba", "pbs", "syncthing",
                  "wireguard", "tailscale", "cloudflared", "npm", "guacamole", "authelia",
                  "freeradius", "tacacs", "graylog",
                  "docker-host", "portainer", "oxidized", "awx", "gitea", "homeassistant", "ups-nut"]),
}

DOCKER_OVERHEAD = (1, 1024, 16)   # cores, MB, GB added to the Docker host VM on top of its services
CORE_OVERCOMMIT = 3.0             # vCPU : physical thread ratio treated as comfortable for a lab


def profile_services(name: str) -> list[str]:
    try:
        return list(PROFILES[name][2])
    except KeyError:
        raise KeyError(f"unknown profile {name!r}; choose one of: {', '.join(PROFILES)}") from None


@dataclass
class Guest:
    name: str
    kind: str          # lxc | vm
    cores: int
    ram_mb: int
    disk_gb: int
    holds: list = field(default_factory=list)   # docker service ids inside a docker host


@dataclass
class StackPlan:
    services: list
    guests: list
    totals: dict
    conflicts: list
    notes: list
    fits: dict

    def as_dict(self) -> dict:
        return {"services": self.services, "guests": [g.__dict__ for g in self.guests], "totals": self.totals,
                "conflicts": self.conflicts, "notes": self.notes, "fits": self.fits}


def docker_conflicts(ids: list[str]) -> list[str]:
    """Docker services share the host's address, so two that publish the same port cannot both start."""
    seen: dict[tuple, str] = {}
    out = []
    for i in ids:
        s = SERVICES[i]
        if s.kind != "docker" or s.host_network:
            continue
        for _, port, proto in s.ports:
            k = (port, proto)
            if k in seen:
                out.append(f"{s.id} and {seen[k]} both publish {port}/{proto}: give one its own address, remap a port, or put them behind the reverse proxy")
            else:
                seen[k] = s.id
    return out


def plan(ids: list[str], host_cores: int = 0, host_ram_gb: float = 0, host_disk_gb: float = 0) -> StackPlan:
    seen, ordered = set(), []
    for i in ids:
        get(i)
        if i not in seen:
            seen.add(i)
            ordered.append(i)
    guests: list[Guest] = []
    docker = [i for i in ordered if SERVICES[i].kind == "docker"]
    for i in ordered:
        s = SERVICES[i]
        if s.kind == "docker" or i == "docker-host":
            continue
        guests.append(Guest(s.id, s.kind, s.cores, s.ram_mb, s.disk_gb))
    notes = []
    if docker:
        c, r, d = DOCKER_OVERHEAD
        guests.append(Guest("docker-host", "vm", c + sum(SERVICES[i].cores for i in docker), r + sum(SERVICES[i].ram_mb for i in docker),
                            d + sum(SERVICES[i].disk_gb for i in docker), holds=docker))
        notes.append(f"{len(docker)} Docker service(s) run inside one Docker host VM (not in LXC), sized as their sum plus overhead.")
    elif "docker-host" in seen:
        guests.append(Guest("docker-host", "vm", SERVICES["docker-host"].cores, SERVICES["docker-host"].ram_mb, SERVICES["docker-host"].disk_gb))
    cores = sum(g.cores for g in guests)
    ram = sum(g.ram_mb for g in guests)
    disk = sum(g.disk_gb for g in guests)
    totals = {"guests": len(guests), "vm": sum(g.kind == "vm" for g in guests), "lxc": sum(g.kind == "lxc" for g in guests),
              "docker_services": len(docker), "vcpu": cores, "ram_gb": round(ram / 1024, 1), "disk_gb": disk}
    fits = {}
    if host_cores:
        fits["cpu"] = cores <= host_cores * CORE_OVERCOMMIT
        fits["cpu_ratio"] = round(cores / host_cores, 2)
    if host_ram_gb:
        # leave 2 GB for Proxmox itself; RAM is not overcommitted here
        fits["ram"] = ram / 1024 <= host_ram_gb - 2
    if host_disk_gb:
        fits["disk"] = disk <= host_disk_gb * 0.8
    for k in ("truenas",):
        if k in seen:
            notes.append("TrueNAS wants whole data disks (or an HBA) passed through; the disk figure here is only its boot disk.")
    if "arkime" in seen or "suricata" in seen or "zeek" in seen:
        notes.append("Capture and IDS guests need a port-mirror NIC; budget the disk for your retention window.")
    if "pbs" in seen:
        notes.append("Keep the backup datastore on a different disk or machine than the guests it protects.")
    if {"wireguard", "tailscale", "cloudflared"} & seen:
        notes.append("Remote access: expose at most one entry (a VPN port or a tunnel). Never forward admin ports such as SSH, 8006 or SMB.")
    return StackPlan(ordered, guests, totals, docker_conflicts(ordered), notes, fits)


def to_markdown(p: StackPlan, host: dict | None = None) -> str:
    t = p.totals
    o = ["# Capacity plan", "",
         f"{len(p.services)} services in {t['guests']} guests ({t['vm']} VM, {t['lxc']} LXC; {t['docker_services']} Docker services inside the Docker host VM).",
         f"Total: **{t['vcpu']} vCPU, {t['ram_gb']} GB RAM, {t['disk_gb']} GB disk** (estimates).", ""]
    if p.fits:
        o.append("## Does it fit?")
        h = host or {}
        if "cpu" in p.fits:
            o.append(f"- CPU: {'ok' if p.fits['cpu'] else 'TOO MUCH'} ({p.fits['cpu_ratio']} vCPU per host thread; up to about {CORE_OVERCOMMIT:g} is comfortable for a lab)")
        if "ram" in p.fits:
            o.append(f"- RAM: {'ok' if p.fits['ram'] else 'TOO MUCH'} ({t['ram_gb']} GB of {h.get('ram_gb')} GB, 2 GB kept for Proxmox)")
        if "disk" in p.fits:
            o.append(f"- Disk: {'ok' if p.fits['disk'] else 'TOO MUCH'} ({t['disk_gb']} GB of {h.get('disk_gb')} GB, 20% kept free)")
        o.append("")
    o += ["## Guests", "", "| guest | type | vCPU | RAM MB | disk GB | holds |", "|---|---|---|---|---|---|"]
    for g in p.guests:
        o.append(f"| {g.name} | {g.kind} | {g.cores} | {g.ram_mb} | {g.disk_gb} | {', '.join(g.holds)} |")
    if p.conflicts:
        o += ["", "## Port conflicts"] + [f"- {c}" for c in p.conflicts]
    if p.notes:
        o += ["", "## Notes"] + [f"- {n}" for n in p.notes]
    return "\n".join(o) + "\n"


def _q(s: str) -> str:
    return '"' + s.replace('"', '\\"') + '"'


def compose(ids: list[str]) -> str:
    """docker-compose.yml for the single-container Docker services. A starting point, never run by topolab."""
    out = ["# Generated by topolab. A starting point: review ports, secrets and volumes, then `docker compose up -d`.",
           "# Not run by topolab. Replace every placeholder value before use.", "services:"]
    named: list[str] = []
    skipped = []
    n = 0
    for i in ids:
        s = get(i)
        if s.kind != "docker":
            continue
        if not s.compose:
            skipped.append(s)
            continue
        n += 1
        out.append(f"  {s.id}:")
        out.append(f"    image: {s.image}")
        out.append("    restart: unless-stopped")
        if s.command:
            out.append(f"    command: {s.command}")
        if s.host_network:
            out.append("    network_mode: host")
        elif s.ports:
            out.append("    ports:")
            for _, port, proto in s.ports:
                out.append(f"      - {_q(f'{port}:{port}/{proto}')}")
        if s.caps:
            out.append("    cap_add:")
            out += [f"      - {c}" for c in s.caps]
        if s.devices:
            out.append("    devices:")
            out += [f"      - {_q(d)}" for d in s.devices]
        if s.env:
            out.append("    environment:")
            out += [f"      - {_q(e)}" for e in s.env]
        if s.volumes:
            out.append("    volumes:")
            for v in s.volumes:
                out.append(f"      - {_q(v)}")
                src = v.split(":")[0]
                if not src.startswith((".", "/")) and src not in named:
                    named.append(src)
        if s.notes:
            out.append(f"    # {s.notes}")
    if not n:
        out.append("  {}")
    if named:
        out.append("volumes:")
        out += [f"  {v}:" for v in named]
    if skipped:
        out.append("")
        out.append("# Not generated (need several containers or a config file first; use the project's own compose files):")
        out += [f"#   {s.id}: {s.notes}" for s in skipped]
    return "\n".join(out) + "\n"
