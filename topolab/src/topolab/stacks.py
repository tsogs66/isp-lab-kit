"""Catalog of services a complete Proxmox networking lab usually runs, and the command-line tools worth having.

Each entry says what the service is, how to run it on Proxmox (LXC container, VM, or a Docker container inside a Docker
host VM), a rough resource footprint, the ports it listens on and the VLAN it normally belongs in. The numbers are
planning estimates for a lab, not vendor sizing guidance. Image names are the commonly used public ones; check them
before relying on them, and nothing here has been deployed by topolab.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

KINDS = ("lxc", "vm", "docker")
CATEGORIES = {
    "core": "Routing, firewall and edge",
    "monitoring": "Monitoring and observability",
    "traffic": "Flow, capture and testing",
    "dns": "DNS, DHCP and IP management",
    "security": "Security and detection",
    "nas": "NAS, storage and backup",
    "remote": "Remote access and publishing",
    "aaa": "Identity, RADIUS and logging",
    "platform": "Platform, automation and management",
}


@dataclass(frozen=True)
class Service:
    id: str
    label: str
    category: str
    kind: str                      # lxc | vm | docker
    purpose: str
    cores: int
    ram_mb: int
    disk_gb: int
    ports: tuple = ()              # (name, port, proto)
    vlan: str = "service"          # word matched against VLAN names to place it
    image: str = ""                # docker image, or the OS / ISO a vm or lxc is built from
    notes: str = ""
    compose: bool = True           # a single-container docker service that has a compose block
    volumes: tuple = ()            # docker: host-relative volume mounts "name:/path"
    env: tuple = ()                # docker: "KEY=value"
    command: str = ""
    caps: tuple = ()               # docker: added capabilities
    devices: tuple = ()
    host_network: bool = False

    def as_dict(self) -> dict:
        d = asdict(self)
        d["ports"] = [{"name": n, "port": p, "proto": pr} for n, p, pr in self.ports]
        for k in ("volumes", "env", "caps", "devices"):
            d[k] = list(d[k])
        return d


def _s(**kw) -> Service:
    return Service(**kw)


SERVICES: dict[str, Service] = {s.id: s for s in [
    # ---- core ---------------------------------------------------------------------------------------------------
    _s(id="pfsense", label="pfSense firewall", category="core", kind="vm", purpose="Stateful firewall, NAT, multi-WAN, CARP pair",
       cores=2, ram_mb=2048, disk_gb=16, vlan="mgmt", image="pfSense CE ISO",
       ports=(("https", 443, "tcp"),), notes="Give it virtio NICs; one per VLAN trunk or per WAN. Run a CARP pair on two Proxmox nodes if you have them."),
    _s(id="opnsense", label="OPNsense firewall", category="core", kind="vm", purpose="Alternative firewall with IDS and plugin ecosystem",
       cores=2, ram_mb=2048, disk_gb=16, vlan="mgmt", image="OPNsense ISO", ports=(("https", 443, "tcp"),)),
    _s(id="vyos", label="VyOS router", category="core", kind="vm", purpose="CLI router with OSPF, BGP, VRRP, WireGuard and VRF",
       cores=1, ram_mb=1024, disk_gb=8, vlan="mgmt", image="VyOS rolling ISO", ports=(("ssh", 22, "tcp"),)),
    _s(id="routeros-chr", label="MikroTik CHR", category="core", kind="vm", purpose="RouterOS 7 router: PPPoE server, queues, BGP",
       cores=1, ram_mb=512, disk_gb=2, vlan="mgmt", image="RouterOS CHR image", ports=(("winbox", 8291, "tcp"), ("ssh", 22, "tcp")),
       notes="The free licence caps upload at 1 Mbit/s per interface; fine for control-plane work."),
    _s(id="frr", label="FRRouting router", category="core", kind="lxc", purpose="Lightweight OSPF/BGP/BFD router in a container",
       cores=1, ram_mb=256, disk_gb=2, vlan="mgmt", image="debian-12 + frr", ports=(("ssh", 22, "tcp"), ("bgp", 179, "tcp")),
       notes="Needs a privileged container or nesting for some kernel features (VRF, MPLS)."),
    _s(id="bngblaster", label="BNG Blaster", category="core", kind="lxc", purpose="Simulates thousands of PPPoE/IPoE subscribers",
       cores=2, ram_mb=1024, disk_gb=4, vlan="subscriber", image="debian-12 + bngblaster", ports=(("ctrl", 8001, "tcp"),),
       notes="Needs raw sockets; run privileged or give the container the right capabilities."),
    # ---- monitoring ---------------------------------------------------------------------------------------------
    _s(id="librenms", label="LibreNMS", category="monitoring", kind="lxc", purpose="SNMP auto-discovery, alerting and network maps",
       cores=2, ram_mb=2048, disk_gb=20, vlan="service", image="debian-12 + librenms", ports=(("http", 80, "tcp"), ("snmptrap", 162, "udp"), ("syslog", 514, "udp"))),
    _s(id="zabbix", label="Zabbix", category="monitoring", kind="lxc", purpose="Agent and SNMP monitoring with triggers and templates",
       cores=2, ram_mb=2048, disk_gb=20, vlan="service", image="debian-12 + zabbix", ports=(("http", 80, "tcp"), ("agent", 10051, "tcp"))),
    _s(id="prometheus", label="Prometheus", category="monitoring", kind="docker", purpose="Metrics database; scrapes node, snmp and blackbox exporters",
       cores=1, ram_mb=1024, disk_gb=20, image="prom/prometheus", ports=(("http", 9090, "tcp"),),
       volumes=("prometheus-data:/prometheus", "./prometheus.yml:/etc/prometheus/prometheus.yml:ro"),
       notes="Create prometheus.yml with your scrape targets first."),
    _s(id="grafana", label="Grafana", category="monitoring", kind="docker", purpose="Dashboards for Prometheus, Loki and flow data",
       cores=1, ram_mb=512, disk_gb=5, image="grafana/grafana", ports=(("http", 3000, "tcp"),), volumes=("grafana-data:/var/lib/grafana",)),
    _s(id="loki", label="Grafana Loki", category="monitoring", kind="docker", purpose="Log store for syslog and container logs",
       cores=1, ram_mb=512, disk_gb=20, image="grafana/loki", ports=(("http", 3100, "tcp"),), volumes=("loki-data:/loki",)),
    _s(id="uptime-kuma", label="Uptime Kuma", category="monitoring", kind="docker", purpose="Simple up/down checks and status page",
       cores=1, ram_mb=256, disk_gb=2, image="louislam/uptime-kuma:1", ports=(("http", 3001, "tcp"),), volumes=("kuma-data:/app/data",)),
    _s(id="smokeping", label="SmokePing", category="monitoring", kind="docker", purpose="Latency and loss graphs per path (compare ISPs)",
       cores=1, ram_mb=256, disk_gb=5, image="lscr.io/linuxserver/smokeping", ports=(("http", 80, "tcp"),),
       volumes=("smokeping-config:/config", "smokeping-data:/data")),
    _s(id="netdata", label="Netdata (per host)", category="monitoring", kind="docker", purpose="Per-second host and container metrics, zero setup",
       cores=1, ram_mb=512, disk_gb=2, image="netdata/netdata", ports=(("http", 19999, "tcp"),), compose=False,
       notes="Install the agent on the Proxmox host and in each guest you care about instead of one container."),
    # ---- flow, capture and testing -----------------------------------------------------------------------------
    _s(id="ntopng", label="ntopng", category="traffic", kind="lxc", purpose="Live traffic analysis and NetFlow/sFlow collector",
       cores=2, ram_mb=2048, disk_gb=20, vlan="service", image="debian-12 + ntopng + redis", ports=(("http", 3000, "tcp"), ("netflow", 2055, "udp"))),
    _s(id="pmacct", label="pmacct / nfdump collector", category="traffic", kind="lxc", purpose="Stores NetFlow/IPFIX/sFlow for later queries",
       cores=1, ram_mb=1024, disk_gb=50, vlan="service", image="debian-12 + nfdump", ports=(("netflow", 2055, "udp"), ("sflow", 6343, "udp"))),
    _s(id="arkime", label="Arkime", category="traffic", kind="vm", purpose="Full packet capture and search",
       cores=4, ram_mb=8192, disk_gb=500, vlan="service", image="Ubuntu 22.04 + arkime + opensearch", ports=(("http", 8005, "tcp"),),
       notes="Capture is disk hungry: size the disk for your retention. Mirror ports to the capture NIC with an OVS mirror."),
    _s(id="toolbox", label="Network toolbox", category="traffic", kind="lxc", purpose="Jump host with the usual diagnostic tools installed (see `topolab stack toolbox`)",
       cores=1, ram_mb=512, disk_gb=8, vlan="mgmt", image="debian-12 + toolbox packages", ports=(("ssh", 22, "tcp"),)),
    _s(id="iperf3", label="iperf3 server", category="traffic", kind="docker", purpose="Throughput tests between VLANs and across the WAN",
       cores=1, ram_mb=128, disk_gb=1, image="networkstatic/iperf3", ports=(("iperf3", 5201, "tcp"),), command="-s"),
    _s(id="speedtest-tracker", label="Speedtest Tracker", category="traffic", kind="docker", purpose="Scheduled internet speed tests with history",
       cores=1, ram_mb=256, disk_gb=2, image="lscr.io/linuxserver/speedtest-tracker", ports=(("http", 80, "tcp"),), volumes=("speedtest-config:/config",),
       env=("APP_KEY=generate-with-php-artisan-key-generate", "DB_CONNECTION=sqlite"),
       notes="Needs a real APP_KEY: see the project's docs."),
    _s(id="netshoot", label="netshoot", category="traffic", kind="docker", purpose="Container full of network tools to attach to any Docker network",
       cores=1, ram_mb=128, disk_gb=1, image="nicolaka/netshoot", command="sleep infinity", caps=("NET_ADMIN", "NET_RAW")),
    # ---- dns, dhcp, ipam ----------------------------------------------------------------------------------------
    _s(id="pihole", label="Pi-hole", category="dns", kind="docker", purpose="DNS sinkhole and resolver with a web UI",
       cores=1, ram_mb=256, disk_gb=2, image="pihole/pihole", ports=(("dns", 53, "udp"), ("dns-tcp", 53, "tcp"), ("http", 80, "tcp")),
       volumes=("pihole-etc:/etc/pihole",), caps=("NET_ADMIN",)),
    _s(id="adguard", label="AdGuard Home", category="dns", kind="docker", purpose="DNS filtering with DoH/DoT and a built-in DHCP server",
       cores=1, ram_mb=256, disk_gb=2, image="adguard/adguardhome", ports=(("dns", 53, "udp"), ("dns-tcp", 53, "tcp"), ("setup", 3000, "tcp")),
       volumes=("adguard-work:/opt/adguardhome/work", "adguard-conf:/opt/adguardhome/conf")),
    _s(id="unbound", label="Unbound resolver", category="dns", kind="lxc", purpose="Validating recursive DNS with DNSSEC",
       cores=1, ram_mb=256, disk_gb=2, vlan="service", image="debian-12 + unbound", ports=(("dns", 53, "udp"), ("dns-tcp", 53, "tcp"))),
    _s(id="kea", label="Kea DHCP", category="dns", kind="lxc", purpose="ISC Kea DHCPv4/v6 server with option 82 and lease database",
       cores=1, ram_mb=256, disk_gb=2, vlan="service", image="debian-12 + kea", ports=(("dhcp", 67, "udp"),)),
    _s(id="netbox", label="NetBox", category="dns", kind="lxc", purpose="IPAM and DCIM: the source of truth for addresses, VLANs and cabling",
       cores=2, ram_mb=2048, disk_gb=20, vlan="service", image="debian-12 + netbox (postgres, redis)", ports=(("http", 8000, "tcp"),),
       notes="Can feed topology.yaml: export VLANs and prefixes, then `topolab import-ipplan`-style conversion."),
    _s(id="phpipam", label="phpIPAM", category="dns", kind="docker", purpose="Lighter IPAM with subnet scanning",
       cores=1, ram_mb=512, disk_gb=5, image="phpipam/phpipam-www", ports=(("http", 80, "tcp"),), compose=False,
       notes="Needs a MariaDB container; use the project's own compose file."),
    _s(id="chrony", label="Chrony NTP server", category="dns", kind="lxc", purpose="Local time source so logs, certificates and 802.1X agree",
       cores=1, ram_mb=128, disk_gb=1, vlan="service", image="debian-12 + chrony", ports=(("ntp", 123, "udp"),)),
    # ---- security -----------------------------------------------------------------------------------------------
    _s(id="suricata", label="Suricata IDS", category="security", kind="vm", purpose="Intrusion detection on a mirrored port",
       cores=4, ram_mb=4096, disk_gb=40, vlan="service", image="Debian 12 + suricata", ports=(("ssh", 22, "tcp"),),
       notes="Needs a NIC fed by a port mirror (OVS mirror or a bridge with a mirror)."),
    _s(id="zeek", label="Zeek", category="security", kind="vm", purpose="Protocol logs (DNS, HTTP, TLS) from mirrored traffic",
       cores=4, ram_mb=4096, disk_gb=100, vlan="service", image="Debian 12 + zeek", ports=(("ssh", 22, "tcp"),)),
    _s(id="crowdsec", label="CrowdSec", category="security", kind="docker", purpose="Behaviour-based blocking of abusive IPs at the reverse proxy and firewall",
       cores=1, ram_mb=256, disk_gb=2, image="crowdsecurity/crowdsec", ports=(("api", 8080, "tcp"),), volumes=("crowdsec-data:/var/lib/crowdsec/data",)),
    _s(id="wazuh", label="Wazuh", category="security", kind="vm", purpose="Host-based detection and log analysis across the lab",
       cores=4, ram_mb=8192, disk_gb=100, vlan="service", image="Wazuh OVA / Ubuntu", ports=(("https", 443, "tcp"), ("agents", 1514, "tcp"))),
    # ---- nas, storage, backup -----------------------------------------------------------------------------------
    _s(id="truenas", label="TrueNAS SCALE", category="nas", kind="vm", purpose="ZFS NAS: SMB, NFS, iSCSI, snapshots, replication",
       cores=2, ram_mb=8192, disk_gb=32, vlan="storage", image="TrueNAS SCALE ISO",
       ports=(("https", 443, "tcp"), ("smb", 445, "tcp"), ("nfs", 2049, "tcp"), ("iscsi", 3260, "tcp")),
       notes="Pass the data disks or an HBA through to the VM so ZFS sees real disks; do not put ZFS on a virtual disk on ZFS. Boot disk stays virtual."),
    _s(id="omv", label="OpenMediaVault", category="nas", kind="vm", purpose="Simple Debian-based NAS: SMB, NFS, rsync, SMART",
       cores=2, ram_mb=2048, disk_gb=16, vlan="storage", image="OpenMediaVault ISO", ports=(("http", 80, "tcp"), ("smb", 445, "tcp"), ("nfs", 2049, "tcp"))),
    _s(id="samba", label="Samba file server", category="nas", kind="lxc", purpose="Small SMB share backed by a bind-mounted host dataset",
       cores=1, ram_mb=512, disk_gb=8, vlan="storage", image="debian-12 + samba", ports=(("smb", 445, "tcp"), ("netbios", 139, "tcp")),
       notes="Bind-mount a host ZFS dataset into the container; unprivileged containers need uid/gid mapping."),
    _s(id="pbs", label="Proxmox Backup Server", category="nas", kind="vm", purpose="Deduplicated, encrypted backups of every guest",
       cores=2, ram_mb=4096, disk_gb=32, vlan="storage", image="Proxmox Backup Server ISO", ports=(("https", 8007, "tcp"),),
       notes="Put the datastore on a different disk or machine than the guests it protects."),
    _s(id="syncthing", label="Syncthing", category="nas", kind="docker", purpose="Continuous folder sync between the NAS and laptops",
       cores=1, ram_mb=256, disk_gb=2, image="syncthing/syncthing", ports=(("http", 8384, "tcp"), ("sync", 22000, "tcp")), volumes=("syncthing-data:/var/syncthing",)),
    # ---- remote access ------------------------------------------------------------------------------------------
    _s(id="wireguard", label="WireGuard (wg-easy)", category="remote", kind="docker", purpose="Road-warrior and site-to-site VPN with a small admin UI",
       cores=1, ram_mb=128, disk_gb=1, image="ghcr.io/wg-easy/wg-easy", ports=(("wireguard", 51820, "udp"), ("http", 51821, "tcp")),
       volumes=("wg-data:/etc/wireguard",), caps=("NET_ADMIN", "SYS_MODULE"), env=("WG_HOST=vpn.example.net",),
       notes="Forward UDP 51820 to it from the firewall; keep the admin UI off the internet."),
    _s(id="tailscale", label="Tailscale subnet router", category="remote", kind="docker", purpose="Reach lab subnets from anywhere without opening a port",
       cores=1, ram_mb=128, disk_gb=1, image="tailscale/tailscale", host_network=True, caps=("NET_ADMIN", "NET_RAW"), devices=("/dev/net/tun:/dev/net/tun",),
       env=("TS_AUTHKEY=tskey-replace-me", "TS_ROUTES=10.60.0.0/24", "TS_STATE_DIR=/var/lib/tailscale"), volumes=("tailscale-state:/var/lib/tailscale",),
       notes="Approve the advertised routes in the Tailscale admin console."),
    _s(id="cloudflared", label="Cloudflare Tunnel", category="remote", kind="docker", purpose="Publish web apps without a public IP or port forward",
       cores=1, ram_mb=128, disk_gb=1, image="cloudflare/cloudflared", command="tunnel --no-autoupdate run", env=("TUNNEL_TOKEN=replace-me",)),
    _s(id="openvpn", label="OpenVPN server", category="remote", kind="lxc", purpose="VPN for clients that cannot run WireGuard",
       cores=1, ram_mb=256, disk_gb=2, vlan="dmz", image="debian-12 + openvpn", ports=(("openvpn", 1194, "udp"),)),
    _s(id="guacamole", label="Apache Guacamole", category="remote", kind="docker", purpose="Browser-based SSH, RDP and VNC to every guest",
       cores=2, ram_mb=1024, disk_gb=5, image="guacamole/guacamole", ports=(("http", 8080, "tcp"),), compose=False,
       notes="Needs guacd and a database; use the project's compose example."),
    _s(id="npm", label="Nginx Proxy Manager", category="remote", kind="docker", purpose="Reverse proxy with Let's Encrypt certificates",
       cores=1, ram_mb=256, disk_gb=2, vlan="dmz", image="jc21/nginx-proxy-manager", ports=(("http", 80, "tcp"), ("https", 443, "tcp"), ("admin", 81, "tcp")),
       volumes=("npm-data:/data", "npm-letsencrypt:/etc/letsencrypt")),
    _s(id="authelia", label="Authelia", category="remote", kind="docker", purpose="Single sign-on and two-factor in front of web apps",
       cores=1, ram_mb=256, disk_gb=1, image="authelia/authelia", ports=(("http", 9091, "tcp"),), compose=False,
       notes="Needs a configuration file and a user database before it starts."),
    # ---- aaa ----------------------------------------------------------------------------------------------------
    _s(id="freeradius", label="FreeRADIUS", category="aaa", kind="lxc", purpose="RADIUS for PPPoE, 802.1X and Wi-Fi, with CoA",
       cores=1, ram_mb=512, disk_gb=4, vlan="service", image="debian-12 + freeradius", ports=(("auth", 1812, "udp"), ("acct", 1813, "udp"), ("coa", 3799, "udp"))),
    _s(id="tacacs", label="TACACS+", category="aaa", kind="lxc", purpose="Per-command authorisation and audit for network devices",
       cores=1, ram_mb=256, disk_gb=2, vlan="mgmt", image="debian-12 + tac_plus", ports=(("tacacs", 49, "tcp"),)),
    _s(id="graylog", label="Graylog", category="aaa", kind="vm", purpose="Central syslog with search and alerts",
       cores=2, ram_mb=6144, disk_gb=100, vlan="service", image="Debian 12 + graylog + opensearch", ports=(("http", 9000, "tcp"), ("syslog", 514, "udp"))),
    # ---- platform -----------------------------------------------------------------------------------------------
    _s(id="docker-host", label="Docker host", category="platform", kind="vm", purpose="One VM that runs every Docker service below (keeps Docker out of LXC)",
       cores=2, ram_mb=1024, disk_gb=16, vlan="service", image="Debian 12 cloud image + docker", ports=(("ssh", 22, "tcp"),),
       notes="Used automatically by `stack plan` for the docker-kind services; its size is the sum of the services plus overhead."),
    _s(id="portainer", label="Portainer", category="platform", kind="docker", purpose="Web UI for the Docker host",
       cores=1, ram_mb=256, disk_gb=2, image="portainer/portainer-ce", ports=(("https", 9443, "tcp"),),
       volumes=("portainer-data:/data", "/var/run/docker.sock:/var/run/docker.sock")),
    _s(id="oxidized", label="Oxidized", category="platform", kind="docker", purpose="Nightly config backup of routers and switches into git",
       cores=1, ram_mb=256, disk_gb=5, image="oxidized/oxidized", ports=(("http", 8888, "tcp"),), volumes=("oxidized-config:/home/oxidized/.config/oxidized",),
       command="oxidized", notes="Needs a device list and credentials in its config before it does anything."),
    _s(id="awx", label="Ansible / AWX", category="platform", kind="vm", purpose="Push the generated configs to devices and enforce them",
       cores=4, ram_mb=8192, disk_gb=60, vlan="mgmt", image="Debian 12 + k3s + AWX", ports=(("https", 443, "tcp"),)),
    _s(id="gitea", label="Gitea", category="platform", kind="docker", purpose="Git server for topology.yaml and device configs",
       cores=1, ram_mb=512, disk_gb=10, image="gitea/gitea", ports=(("http", 3000, "tcp"), ("ssh", 2222, "tcp")), volumes=("gitea-data:/data",)),
    _s(id="homeassistant", label="Home Assistant OS", category="platform", kind="vm", purpose="Automation hub for the IoT VLAN",
       cores=2, ram_mb=4096, disk_gb=32, vlan="automation", image="Home Assistant OS qcow2", ports=(("http", 8123, "tcp"),)),
    _s(id="ups-nut", label="NUT (UPS monitor)", category="platform", kind="lxc", purpose="Shuts the host and guests down cleanly on power loss",
       cores=1, ram_mb=128, disk_gb=1, vlan="mgmt", image="debian-12 + nut", ports=(("nut", 3493, "tcp"),),
       notes="Better run on the Proxmox host itself, so shutdown does not depend on a guest."),
]}

for _sv in SERVICES.values():
    assert _sv.kind in KINDS and _sv.category in CATEGORIES, _sv.id


def get(sid: str) -> Service:
    try:
        return SERVICES[sid]
    except KeyError:
        raise KeyError(f"unknown service {sid!r}; run `topolab stack list` for the ids") from None


def listing(category: str | None = None, kind: str | None = None) -> list[Service]:
    return [s for s in SERVICES.values() if (not category or s.category == category) and (not kind or s.kind == kind)]


# ---- command-line tools for the toolbox container -------------------------------------------------------------------

TOOLS = {
    "Reachability and path": [
        ("iputils-ping", "ping"), ("traceroute", "traceroute"), ("mtr-tiny", "mtr: ping and traceroute combined"),
        ("fping", "ping many hosts at once"), ("hping3", "craft TCP/UDP/ICMP probes"), ("arping", "ARP-level reachability"),
        ("netcat-openbsd", "nc: open ports, simple listeners"), ("socat", "relay and test any socket"),
    ],
    "Packets and captures": [
        ("tcpdump", "capture on any interface"), ("tshark", "Wireshark CLI: decode and filter captures"), ("ngrep", "grep for packet payloads"),
        ("scapy", "build and send custom packets (python3-scapy)"), ("termshark", "terminal packet viewer"),
    ],
    "Scanning and discovery": [
        ("nmap", "port and service scan, plus ncat and nping"), ("masscan", "very fast port scan (lab ranges only)"),
        ("lldpd", "LLDP neighbour discovery"), ("arp-scan", "who is on this segment"),
    ],
    "Throughput and shaping": [
        ("iperf3", "TCP/UDP throughput"), ("netperf", "latency and throughput benchmarks"), ("speedtest-cli", "internet speed test"),
        ("iproute2", "ip, ss, tc: addresses, sockets, shaping and netem"), ("ethtool", "NIC speed, offloads, counters"),
    ],
    "Live traffic views": [
        ("iftop", "bandwidth per connection"), ("nload", "bandwidth per interface"), ("bmon", "per-interface rates"),
        ("vnstat", "traffic history per interface"), ("nethogs", "bandwidth per process"),
    ],
    "DNS and web": [
        ("dnsutils", "dig, nslookup"), ("bind9-host", "host"), ("whois", "registry lookups"), ("curl", "HTTP(S) requests"),
        ("wget", "downloads"), ("openssl", "inspect certificates and TLS handshakes"),
    ],
    "Firewall and kernel": [
        ("nftables", "nft"), ("iptables", "legacy rules"), ("conntrack", "NAT and state table"), ("ipset", "address sets"),
        ("bridge-utils", "brctl"), ("vlan", "802.1Q helpers"), ("ifenslave", "bonding helpers"),
    ],
    "Management protocols": [
        ("snmp", "snmpwalk, snmpget"), ("snmp-mibs-downloader", "MIBs for readable output"), ("openssh-client", "ssh, scp"),
        ("telnet", "telnet to old gear"), ("tftp-hpa", "tftp client for firmware and configs"), ("minicom", "serial console"),
        ("freeradius-utils", "radtest, radclient (RADIUS and CoA)"), ("ldap-utils", "ldapsearch"),
    ],
    "VPN and tunnels": [
        ("wireguard-tools", "wg, wg-quick"), ("openvpn", "OpenVPN client"), ("pppoe", "PPPoE client (rp-pppoe)"), ("ppp", "pppd"),
    ],
    "Lab quality of life": [
        ("tmux", "keep sessions alive"), ("jq", "parse JSON"), ("git", "version the configs"), ("python3-pip", "install more tools"),
        ("vim-tiny", "edit files"), ("less", "pager"), ("dnsmasq", "throw-away DHCP and DNS for a test VLAN"),
    ],
}


def toolbox_packages() -> list[str]:
    seen, out = set(), []
    for rows in TOOLS.values():
        for pkg, _ in rows:
            if pkg not in seen:
                seen.add(pkg)
                out.append(pkg)
    return out


def toolbox_script() -> str:
    pk = " ".join(toolbox_packages())
    return ("#!/bin/sh\n# Installs the network toolbox into a Debian 12 container or VM. Not run by topolab; review it first.\n"
            "# Some package names differ by release (termshark, masscan, netperf may need backports or a manual install).\n"
            "set -u\napt-get update\n"
            f"for p in {pk}; do\n  apt-get install -y \"$p\" || echo \"skipped: $p\" >&2\ndone\n")
