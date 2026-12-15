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

PROFILES.update({
    "homelab": ("Home lab", "The household basics: DNS filtering, passwords, files, documents, dashboard, automation, VPN and backups.",
                ["pihole", "unbound", "vaultwarden", "nextcloud", "paperless", "homepage", "homeassistant", "uptime-kuma", "wireguard", "samba",
                 "syncthing", "pbs", "toolbox", "docker-host"]),
    "smarthome": ("Smart home", "Home Assistant with MQTT, Zigbee, ESP devices, camera recording and local DNS.",
                  ["homeassistant", "mosquitto", "zigbee2mqtt", "nodered", "esphome", "frigate", "pihole", "uptime-kuma", "docker-host"]),
    "media": ("Multimedia lab", "Stream video, music, books and photos from a NAS, with request and library automation.",
              ["truenas", "jellyfin", "jellyseerr", "sonarr", "radarr", "prowlarr", "navidrome", "audiobookshelf", "kavita", "immich", "npm", "pbs",
               "docker-host"]),
    "ai": ("AI lab", "A GPU VM running local models, a chat UI, a vector database, image generation, speech-to-text and workflow automation.",
           ["gpu-vm", "ollama", "open-webui", "vllm", "comfyui", "whisper", "qdrant", "n8n", "jupyter", "minio", "prometheus", "grafana",
            "truenas", "docker-host"]),
    "dev": ("Development and CI", "Git, CI, a container registry, Kubernetes, object storage, a database and a browser IDE.",
            ["gitea", "woodpecker", "registry", "code-server", "minio", "postgres", "k3s", "gitlab", "prometheus", "grafana", "loki", "portainer",
             "docker-host"]),
    "netlab": ("Network training lab", "Emulators and tools for CCNA/CCNP-style practice: GNS3, containerlab, routers, monitoring and an IPAM.",
               ["containerlab", "gns3", "frr", "vyos", "routeros-chr", "toolbox", "netbox", "librenms", "smokeping", "iperf3", "netshoot", "chrony",
                "docker-host"]),
    "cyberlab": ("Cyber range", "An isolated attack-and-defend lab: practice targets, a testing workstation, detection and central logs.",
                 ["kali", "juice-shop", "dvwa", "metasploitable", "security-onion", "suricata", "zeek", "wazuh", "graylog", "docker-host"]),
    "voip": ("Voice lab", "A phone system with the DHCP, DNS, time and monitoring that VoIP needs.",
             ["asterisk", "kea", "unbound", "chrony", "toolbox", "prometheus", "grafana", "docker-host"]),
    "privacy": ("Privacy and self-hosting", "Replace cloud services: files, passwords, sync and DNS blocking, behind a VPN and single sign-on.",
                ["wireguard", "tailscale", "pihole", "unbound", "vaultwarden", "authelia", "npm", "crowdsec", "nextcloud", "syncthing", "pbs", "docker-host"]),
    "gaming": ("Game server", "A Minecraft server with a VPN for friends and basic monitoring.",
               ["minecraft", "wireguard", "uptime-kuma", "docker-host"]),
})

# What to buy or set up for each lab, beyond the services themselves.
HARDWARE = {
    "homelab": "Any 8-16 GB machine works. A UPS is worth more than extra RAM. Keep backups on a different disk.",
    "smarthome": "A USB Zigbee radio passed through to the Docker host VM; cameras on their own VLAN with no internet; a UPS for the hub.",
    "media": "Disks for the NAS (RAIDZ or mirrors) and a CPU with an iGPU (Intel Quick Sync) or a GPU for transcoding; 1 Gbit LAN is plenty, 2.5 Gbit helps.",
    "ai": "A GPU with as much VRAM as you can afford (12 GB runs 7-13B models; 24 GB more), a motherboard and CPU that support IOMMU/VFIO, 64 GB RAM, fast NVMe for models.",
    "dev": "Plenty of RAM and fast SSD storage; 8-10 vCPU for CI runners and Kubernetes together.",
    "netlab": "Nested virtualisation enabled in the BIOS and on the host; RAM is the limit (vendor images need 2-8 GB each).",
    "cyberlab": "A dedicated isolated VLAN or bridge with no route to the real network; snapshots before every exercise.",
    "voip": "Real or soft phones on a voice VLAN; QoS on the switches; a small UPS.",
    "privacy": "A reliable always-on host, a UPS, and a domain name if you publish anything.",
    "gaming": "Fast single-core CPU and 4-8 GB RAM per server; forward only the game port, or use the VPN.",
}


def resolve(names=None, services: str | None = None, add=(), remove=()) -> list[str]:
    """Combine profiles, then add and remove services. `services` (comma list) replaces the profiles. Unknown ids raise KeyError."""
    ids: list[str] = []
    if services:
        ids = [x.strip() for x in services.split(",") if x.strip()]
    else:
        for n in (names or ["ultimate"]):
            for part in (n.split(",") if isinstance(n, str) else [n]):
                if part.strip():
                    ids += profile_services(part.strip())
    for x in add:
        ids += [y.strip() for y in x.split(",") if y.strip()]
    drop = {y.strip() for x in remove for y in x.split(",") if y.strip()}
    for i in list(ids) + list(drop):
        get(i)
    out, seen = [], set()
    for i in ids:
        if i not in seen and i not in drop:
            seen.add(i)
            out.append(i)
    return out


def bill_of_materials(ids: list[str]) -> str:
    from .stacks import CATEGORIES
    o = []
    for cid, title in CATEGORIES.items():
        rows = [SERVICES[i] for i in ids if SERVICES[i].category == cid]
        if not rows:
            continue
        o.append(f"\n{title}")
        for s in rows:
            o.append(f"  {s.id:16} {s.kind:6} {s.cores}c {s.ram_mb:>6}MB {s.disk_gb:>4}GB  {s.label}: {s.purpose}" + ("  [GPU]" if s.gpu else ""))
    return "\n".join(o) + "\n"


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


def _host_ports(s: Service) -> list[tuple[int, str]]:
    """The host-side (port, proto) pairs a Docker service publishes."""
    if s.publish:
        out = []
        for m in s.publish:
            hp, rest = m.split(":", 1)
            out.append((int(hp), rest.split("/")[1] if "/" in rest else "tcp"))
        return out
    return [(p, pr) for _, p, pr in s.ports]


def docker_conflicts(ids: list[str]) -> list[str]:
    """Docker services share the host's address, so two that publish the same port cannot both start."""
    seen: dict[tuple, str] = {}
    out = []
    for i in ids:
        s = SERVICES[i]
        if s.kind != "docker" or s.host_network:
            continue
        for port, proto in _host_ports(s):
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
    docker_all = [i for i in ordered if SERVICES[i].kind == "docker"]
    # containers from the practice-lab category (deliberately vulnerable apps) never share a Docker host with real services
    groups = {"docker-host": [i for i in docker_all if SERVICES[i].category != "lab"],
              "docker-lab": [i for i in docker_all if SERVICES[i].category == "lab"]}
    docker = docker_all
    for i in ordered:
        s = SERVICES[i]
        if s.kind == "docker" or i == "docker-host":
            continue
        guests.append(Guest(s.id, s.kind, s.cores, s.ram_mb, s.disk_gb))
    notes = []
    for gname, members in groups.items():
        if members:
            c, r, d = DOCKER_OVERHEAD
            guests.append(Guest(gname, "vm", c + sum(SERVICES[i].cores for i in members), r + sum(SERVICES[i].ram_mb for i in members),
                                d + sum(SERVICES[i].disk_gb for i in members), holds=members))
    if docker_all:
        notes.append(f"{len(docker_all)} Docker service(s) run inside Docker host VM(s) (not in LXC), each sized as the sum of its services plus overhead.")
        if groups["docker-lab"]:
            notes.append("docker-lab is a separate Docker host for the deliberately vulnerable practice containers; keep it on the isolated lab VLAN.")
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
    gpu = [i for i in ordered if SERVICES[i].gpu]
    if gpu:
        notes.append(f"GPU: {', '.join(gpu)} want a GPU. Pass the card through to one VM (IOMMU/VFIO), install the NVIDIA driver and container toolkit there, "
                     "and run those containers in that VM; CPU-only works for most but is slow.")
    if "pbs" in seen:
        notes.append("Keep the backup datastore on a different disk or machine than the guests it protects.")
    if {"wireguard", "tailscale", "cloudflared"} & seen:
        notes.append("Remote access: expose at most one entry (a VPN port or a tunnel). Never forward admin ports such as SSH, 8006 or SMB.")
    return StackPlan(ordered, guests, totals, docker_conflicts(groups["docker-host"]) + docker_conflicts(groups["docker-lab"]), notes, fits)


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
        elif s.publish:
            out.append("    ports:")
            out += [f"      - {_q(m)}" for m in s.publish]
        elif s.ports:
            out.append("    ports:")
            for _, port, proto in s.ports:
                out.append(f"      - {_q(f'{port}:{port}/{proto}')}")
        if s.gpu:
            out += ["    # GPU: needs the NVIDIA driver and container toolkit on the Docker host; remove this block to run on CPU",
                    "    deploy:", "      resources:", "        reservations:", "          devices:",
                    "            - driver: nvidia", "              count: all", "              capabilities: [gpu]"]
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
