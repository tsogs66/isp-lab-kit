# Items to verify (not confirmed by the kit author)

Marked "verify" in the files. None of these were tested on a real Proxmox host while writing the kit:
the scripts were checked with `bash -n`, ShellCheck 0.11 (no warnings), nft syntax checks, JSON validation,
a local genieacs-sim run against a fake ACS, and the addressing validator.

## Proxmox / host
- Open vSwitch bond on veth pairs: `bond-primary` and `bond-detect-mode=carrier` failover timing on your OVS version.
- RSTP on OVS with bond ports (kit leaves RSTP off, `LAB_RSTP=0`; no loop exists in the lab topology).
- Runtime-created bridges survive `ifreload -a` (Apply in the Proxmox network GUI). If they disappear, run `01-host-network.sh up`.
- `qm set ... link_down=1` takes effect live on your PVE version (used to "unplug" cables).
- `import-from=` for the CHR and Debian disks (PVE 7.2+).
- nftables inside unprivileged LXC (ISP sims, GenieACS) and Docker inside unprivileged LXC (Uptime Kuma, LibreNMS) with `nesting=1,keyctl=1`.
- Proxmox host firewall: if enabled, its FORWARD policy must allow `labinet`/`labjump` traffic.
- Debian cloud-init user `lab` has passwordless sudo (Debian cloud image default).

## pfSense CE 2.9.x
- Netgate Installer menu wording for installing CE, and whether it needs a sign-in for CE.
- Console has no LAGG option (the kit builds laggs in the GUI through the SETUP interface).
- BACKUP VIP skew becomes 100 automatically with XMLRPC sync.
- Default dpinger timings (failover time for the ISP scenarios); "Member down" vs "Packet loss" trigger.
- NVR viewing ports for the home TRUSTED -> CCTV rule.

## MikroTik CHR / RouterOS 7.25
- Port order ether1..ether6 = Proxmox net0..net5 (the .rsc renames by MAC anyway).
- `/import` of the rename block (the block is wrapped in `{ }` so `:local` works).
- `ppp profile interface-list=SUBS` and RADIUS `Mikrotik-Address-List` add the subscriber to `lab-locked`.
- `/certificate sign` timing (the script waits 5 s).
- DHCP option 43 hex value for the ACS URL (copied from the design; many ONTs ignore it).
- RouterOS SSH key import for RSA keys (`/user ssh-keys import`).
- 60-day trial: `/system license renew level=p1` needs internet from the CHR (temporary route in README step 8.2).

## VyOS rolling
- `protocols failover route` syntax and `service dhcp-server ... subnet-id` (current VyOS docs; rolling changes often).
- `hw-id` pinning of eth0..eth3 to the lab MACs.

## Subscriber simulation
- BNG Blaster 1.2.0 `vlan-mode: N:1` with a single outer VLAN 20/30 against RouterOS PPPoE and DHCP.
- pppd plugin file name on Debian 12 (`pppoe.so` or `rp-pppoe.so`; the script picks whichever exists).
- genieacs-sim: Huawei OUI `202BC1`, software/hardware versions and the TR-098 tree are placeholders, NOT the real
  HG8145X6-10. Read the real values from GenieACS after a real ONT informs, then edit `make-hg8145x6-model.py`.
- Real ONT connection-request port (7547 expected, some firmware 30005).

## Services
- GenieACS 1.2.16 environment variable names `GENIEACS_NBI_INTERFACE`, `GENIEACS_FS_HOSTNAME`; first-login
  initialisation wizard in the UI (creates default presets/provisions).
- MongoDB 8.0 needs AVX; inside LXC it uses the host CPU.
- Smokeping Apache path on Debian 12 (`/smokeping/smokeping.cgi`).
- LibreNMS docker example compose path (`examples/compose` in github.com/librenms/docker).

## Design questions the lab raised (decide for production)
- Return route for 10.50.0.0/24 when ER7206 WAN1 fails (README section 8, item 1).
- Subscriber DNS server (M8 blocks 10.21.0.1 for 100.64.0.0/10) (README section 8, item 2).
- ER7206: can NAT be enabled per WAN only, and does it support any routing protocol?

## Windows host / nested Proxmox (docs/WINDOWS.md)

Checked against public Broadcom, Microsoft and Proxmox documentation on 7 December 2026, not on a live Windows PC:

- Broadcom Support Portal menu wording (`My Downloads` → `Free Software Downloads available HERE`), Trade Compliance flow, and how long export-compliance approval takes (the article said "several weeks").
- Current VMware Workstation Pro version and installer name (26H1u1 / build 25688693 on 7 Dec 2026) and whether it is still free for personal, educational and commercial use with no licence key (FAQ and portal).
- Whether Virtual Network Editor on Windows Workstation still exposes a Promiscuous Mode control, and whether the default isolated lab ever needs it (expected: no, because CARP and lab VLANs never leave the Proxmox VM).
- VMware NAT (VMnet8) default subnet on the installed version, if a static management IP is used.
- Guest OS list entry for "Debian 12" in the installed Workstation version.
- `open-vm-tools` package name on the installed Proxmox version.
- Current Proxmox VE ISO version (9.3-1 on 25 Nov 2026) and no-subscription repository file names.
- Hyper-V availability on Windows Home; Secure Boot with the current Proxmox ISO on a Generation 2 VM; Dynamic Memory vs nested virtualisation (the kit says leave Dynamic Memory off).
- Current Windows 11 labels for Memory Integrity / Core isolation, and whether a domain-joined PC can actually turn VBS off.
- `Set-VMProcessor -ExposeVirtualizationExtensions $true` and `Set-VMNetworkAdapter -MacAddressSpoofing On` behaviour on current Windows 11 / Hyper-V (Microsoft docs, 7 Dec 2026).

## Home Wi-Fi, IoT, automation and test benches (added 7 Dec 2026, production hardware, not testable in the lab)

- EAP225 and EAP610 hardware versions and Omada controller support; Omada v6 menu paths (Wireless Networks > WLAN, VLAN by ID, Guest Network, Services > SNMP, device account, backup).
- Omada Guest Network with the private guest gateway 10.45.0.1 for DNS (it blocks private ranges).
- pfSense DHCP option 138 field on the DHCP backend in use (ISC or Kea).
- Ruijie RG-RAP52-OD exact model, PoE start-up on the TL-SG2210MP, eWeb menus for SSID VLAN, isolation and management IP, SNMP.
- TL-SG105E: Save Config button, reset time, whether the web page answers on tagged VLAN 24 (TB-SUB).
- ER7206 VLAN 55 menu (Network > LAN / VLAN) and VLAN 55 tagged on P3.
- Whether the ISP panel stores the IPoE interface name (must become br-ipoe after MikroTik section 9).
- Deye 8 kW port type (RS485 or RS232), RJ45 pinout, Modbus address 1 and 9600 8N1, and the register map for the exact model and firmware.
- Olimex ESP32-POE-ISO pins (LAN8720, clock GPIO17 out, power GPIO12, PHY 0, UEXT TX GPIO4, RX GPIO36).
- HAOS `network update` flags; Omada log path; host CPU AVX for MongoDB.
- VyOS VLAN 55 vif and DHCP syntax on the installed rolling image.
