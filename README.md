# ISP Lab Kit: test your redundant ISP network on Proxmox before you build it

This kit builds a **copy of your production network** (the design pages: 5 ISPs, pfSense MAIN + BACKUP,
2 x TL-SG3428X, MikroTik BNG, OLT, home pfSense, ER7206 lab, Proxmox services) as **plain Proxmox VMs
and containers**. It uses the **same VLANs, IPs and firewall rules** as production, so anything that works
in the lab should work on the real hardware, and you can practise every step first.

It also has an **automatic failover test**: it pulls virtual cables, kills ISPs, powers off pfSense MAIN,
turns off a switch, reboots the MikroTik, measures how long each probe was down, and writes a
**PASS/FAIL report**.

> Written for a first-time network trainee. Do the steps in order. Every step says what to type,
> what you should see, and what to do if you don't see it.

---

## One command (start here)

Everything in this kit can be driven by **one script**, `scripts/all-in-one.sh`. Scripts in the zip lose their "run" permission, so always start them with `bash`.

**Your lab is already built** (the normal case): copy the new zip from your Windows PC, then paste one line on the host.

PowerShell on Windows:
```
scp isp-lab-kit.zip root@192.168.100.2:/root/
```
On the Proxmox host (`ssh root@192.168.100.2`), one line:
```
cd /root && unzip -oq isp-lab-kit.zip -d /tmp/kitnew && bash /tmp/kitnew/isp-lab-kit/scripts/all-in-one.sh update /root/isp-lab-kit.zip && cd /root/lab && bash ./scripts/all-in-one.sh
```
`update` unpacks the zip over `/root/lab` and keeps your `lab.conf`; the last command is `finish`. The zip has a top-level `isp-lab-kit/` folder, so the path above is right. First time on a new host (nothing in `/root/lab` yet): the same line works, `update` creates the folder.

### Updating from GitHub (no zip needed)

The kit lives in the public repo **https://github.com/tsogs66/isp-lab-kit**. `pull` downloads it with git and
installs it into `/root/lab` the same way `update <zip>` does: your `lab.conf` is kept (a backup
`lab.conf.bak-<date-time>` is written, new settings are appended), the scripts are made executable and checked
with `bash -n`. The git checkout is kept in `/root/isp-lab-kit-src`. Secrets stay on the host in
`/var/lib/isp-lab/secrets.env` and are never in the repo.

**First switch to git updates** (once, on the Proxmox host as root):
```
cd /root/lab && bash ./scripts/all-in-one.sh pull
```
If the kit on the host is older and does not know `pull` yet, use the bootstrap line instead (it downloads the
newest script first):
```
bash <(curl -fsSL https://raw.githubusercontent.com/tsogs66/isp-lab-kit/main/scripts/all-in-one.sh) pull
```

**Every future update:**
```
cd /root/lab && bash ./scripts/all-in-one.sh pull && bash ./scripts/all-in-one.sh --no-failover
```
(drop `--no-failover` to also run the 35 min failover tests). If you use the Network Builder, update it too:
```
cd /root/lab && bash ./scripts/20-netbuilder.sh
```

**Fresh host** (nothing in `/root/lab` yet): the bootstrap line above installs the kit into `/root/lab`.
It installs `git` with apt if it is missing.

Options: `pull <branch>` uses another branch (default `main`), `--dest DIR` changes the target folder,
`--src DIR` the checkout folder. At the end it prints the commit (short hash and date) that was installed.

The PDF guide `ISP-Lab-Kit-Guide.pdf` is in the zip; the repo may not include it.

| Command | What it does |
|---|---|
| `bash ./scripts/all-in-one.sh` (or `finish`) | Applies every live fix that is still needed (VyOS hw-id case, MikroTik RADIUS `require-message-auth=no`, FreeRADIUS `filter_username`, pfSense State Killing + DNS forwarding on MAIN **and** BACKUP, rules S11b/S7, failover-test fixes, subsim: pppd, BNG Blaster, cpe-sim). Then runs the checks (`failover-test.sh --check`, panel `test-paths.sh`, 201 PPP sessions, 5 GenieACS devices), the failover tests (about 35 min), the Cloudflare quick tunnel + webhook test (a 429 is only a warning), the snapshots `built` (skips guests that already have one) and the pfSense `config.xml` backups in `/var/lib/isp-lab/backups/<date-time>/`. Ends with ok / fixed / warnings / FAILED counts. Safe to run again. |
| `bash ./scripts/all-in-one.sh --no-failover` | Same without the 35 min failover run. Other options: `--scenarios "main_killed isp1_down"`, `--no-tunnel`, `--no-snapshots`, `--snap-name NAME`, `--no-backup`, `--check-only` (look only, change nothing), `--yes` (never wait for input), `--help` |
| `bash ./scripts/all-in-one.sh build` | From scratch: preflight, host network, images, VMs, CTs, base, services, then the pfSense / MikroTik / VyOS / subsim steps, then `finish`. Manual GUI steps (pfSense installer, CHR and VyOS console prep) stop with a message and wait for Enter. Finished steps are remembered in `/var/lib/isp-lab/build-done/` and skipped (`--redo` repeats them). |
| `bash ./scripts/all-in-one.sh update <zip>` | Unzips a new kit over `/root/lab` (`--dest DIR` to change), keeps `lab.conf` (new settings are appended, a backup is kept), makes the scripts executable, runs `bash -n` on them. Then run `finish`. |
| `bash ./scripts/all-in-one.sh pull [branch]` | Downloads the kit from GitHub (tsogs66/isp-lab-kit) and installs it into `/root/lab` like `update`. See **Updating from GitHub**. |
| `bash ./scripts/all-in-one.sh librenms` | Creates CT 9632 if it is missing, installs LibreNMS (official Docker compose), stores the admin login in `/var/lib/isp-lab/secrets.env`, turns on SNMP, and adds the lab devices. Safe to run again. `finish` reconciles it only after the CT exists (`--no-librenms` skips that). |
| `bash ./scripts/all-in-one.sh libreqos` | Creates VM 9034 (Ubuntu 24.04 cloud image) and inserts it as a transparent bridge on the MikroTik-to-edge cable (TR_MT, VLAN 21). |
| `bash ./scripts/all-in-one.sh libreqos off` | Puts MikroTik ether1 straight back on SW-A and sets bond-up to mii again. The VM stays installed. |

**pfSense needs SSH once.** The script talks to MAIN (172.31.254.2) and BACKUP (172.31.254.3) as `root` over SSH with the lab key. If it cannot connect it tells you what to do: on each pfSense console choose menu option **14 (Enable Secure Shell)** (or GUI System > Advanced > Admin Access > Secure Shell Server), run the script again, and type the pfSense admin password **once** when it asks (it installs the lab key). It never prints secrets.

---

## 1. What is real and what is simulated

| Production device | In the lab | How close |
|---|---|---|
| ISP 1-5 modems (router mode) | `lab-isp1..5` Debian CTs: 192.168.1X.1, DHCP .100-.200, NAT to the real internet through the Proxmox host | Good. Can fake an upstream outage, loss, latency, speed |
| pfSense MAIN + BACKUP | 2 x pfSense CE VMs, same interfaces, CARP, pfsync, XMLRPC, gateway groups 5/3/2/1/1 | Same software. LAGGs use FAILOVER (see section 8) |
| TL-SG3428X SW-A / SW-B | 2 Open vSwitch bridges, ISL = LACP bond of 2 veth pairs | Same L2 behaviour (VLANs, LACP). Not TP-Link firmware |
| Core switch option 2: CRS328 SW-A / SW-B | The same labswa / labswb OVS bridges | **OVS models either core switch option.** Both options use the same cabling, port numbers, VLANs and management IPs (P1 = ether1, ... P24 = ether24, P25-28 = sfp-sfpplus1-4), so no lab change is needed. OVS does not run RouterOS or SwOS, so the CRS328 .rsc configs and the MLAG idea are not tested in this lab (verify on real hardware) |
| MikroTik BNG (6 ports) | MikroTik CHR (RouterOS 7), 6 NICs in the same order | Same RouterOS. Free licence = 1 Mbit/s upload per interface |
| WK-OLT-8PE + PON + ONUs | `labpon` plain trunk (VLAN 20/30/23 tagged) + `lab-olt` stub on 10.22.0.2 | **Not emulated**: only the management IP answers |
| Huawei HG8145X6-10 ONTs | genieacs-sim processes with a "HG8145X6-10" identity on VLAN 23 | TR-069 sessions only, not the real data model |
| PPPoE / IPoE subscribers | BNG Blaster (hundreds of sessions) + one Linux pppd subscriber | Good for logins, RADIUS, failover |
| Home pfSense | pfSense CE VM, VLANs 40/42/43/44/45 | Same software |
| TL-SG2210MP / DS-3E1326P | Linux bridges (`labhome` VLAN-aware, `labcctv` untagged 42) | Plain L2; no PoE, no switch GUI |
| ER7206 | VyOS VM (WAN1/WAN2 failover, LAN DHCP, no NAT) | Different software, same addressing and behaviour |
| TL-SG2008P | `lablan` bridge, VLAN 50 untagged | Plain L2 |
| Proxmox services | Unprivileged LXCs on VLAN 60 with the production IPs | Real FreeRADIUS, GenieACS, Smokeping, Uptime Kuma, cloudflared. **ISP panel = placeholder** |

**Cannot be emulated at all:** EPON optics, ONU registration/OMCI, optical power, the WK-OLT-8PE CLI/web/SNMP
MIBs, Huawei ONT firmware and its exact TR-069 tree, TP-Link and Hikvision switch firmware (PoE budget, VIP
ports, storm control, DHCP snooping), the ER7206 Omada firmware, real ISP behaviour (PPPoE/DHCP handoff,
CGNAT upstream), SFP+/DAC link speeds, and your real ISP panel code. These still need the hardware checks
in the build guide.

## 2. Before you start

**Hardware for the lab Proxmox:** 8+ CPU threads with VT-x/AMD-V **and AVX** (MongoDB for GenieACS needs AVX),
**24-32 GB RAM** (lab guests allocate about 18 GB; 32 GB if this Proxmox is itself a VM), **120 GB free** on the VM storage, internet access.

**Where to run it (pick one):**

- **Best:** a spare PC or a second Proxmox node used only for the lab.
- **OK:** your PVE-MON server, if it has the free RAM/CPU. The lab never touches `vmbr0`/real NICs and uses guest
  IDs 9011-9799, so it does not clash with your CTs 101-112. It does share CPU: stop the lab when not testing.
- **On a Windows PC:** VMware Workstation Pro, with Proxmox VE as one nested VM. This is the supported path if you
  do not have a spare Proxmox box. Short summary in 2.3; full click-by-click steps in [docs/WINDOWS.md](docs/WINDOWS.md)
  (also a chapter in the PDF guide).
- **Nested on Linux / another hypervisor:** Proxmox inside a VM. See 2.1.

### 2.1 Nested virtualisation (only if the lab Proxmox is itself a VM)
If the outer host is **Windows**, skip this subsection and use 2.3 / [docs/WINDOWS.md](docs/WINDOWS.md).

On an outer **Linux / Proxmox** host: `cat /sys/module/kvm_intel/parameters/nested` (Intel) or
`.../kvm_amd/parameters/nested` (AMD). If it says `N`/`0`: `echo "options kvm-intel nested=Y" > /etc/modprobe.d/kvm-intel.conf`
(AMD: `options kvm-amd nested=1` in `kvm-amd.conf`), reboot. Give the lab-Proxmox VM **CPU type = host**.
Plain VMs on a normal (bare-metal) Proxmox do not need nesting.

### 2.2 How the lab stays isolated
- Every lab "cable" is a bridge with **no physical port** and **no host IP**, except two:
  `labinet` 172.31.255.1/24 (the ISP simulators' upstream) and `labjump` 172.31.254.1/24 (setup/OOB network).
- The host NAT for those two drops **every packet to 10/8, 172.16/12, 192.168/16, 100.64/10, 169.254/16**,
  so the lab can reach the internet but never your real LAN, and nothing outside can start a connection into the lab.
- The production 10.x addresses exist only inside the lab bridges. Your real network can use the same numbers
  at the same time: they never meet. **Never** add a host IP on a lab bridge, and never attach a lab guest to `vmbr0`.
- If `172.31.254.0/24` or `172.31.255.0/24` is used in your real network, change `INET_CIDR`/`JUMP_CIDR` in `lab.conf`.

### 2.3 Run on Windows (VMware Workstation Pro)
You cannot run this kit on Windows itself, or in WSL/WSL2. The path is: install **VMware Workstation Pro** (free for
personal / educational / commercial use as of the Broadcom FAQ checked on 7 Dec 2026 — **verify** current terms; no
licence key on current versions), create **one** Proxmox VE VM, then run the kit *inside* that VM.

**Recommended size** (from the kit's real guest allocations of about 17.6 GB RAM, plus Proxmox and nesting headroom):

| | Minimum | Recommended |
|---|---|---|
| Windows PC | 32 GB RAM, 8 CPU threads, 200 GB free SSD, VT-x/AMD-V + AVX | **48 GB RAM**, 12–16 threads, 250 GB SSD |
| Proxmox VM inside VMware | 8 vCPU, 24 GB RAM, 200 GB disk | **12 vCPU, 32 GB RAM, 250 GB disk** |

On the Windows PC you must turn off features that force VMware into **Host VBS mode**, where Broadcom documents that
**nested VMs are not supported**: Hyper-V, Windows Hypervisor Platform, Virtual Machine Platform, WSL2, Windows
Sandbox, Memory Integrity (Core isolation), and `bcdedit /set hypervisorlaunchtype off`, then reboot. Confirm with
`msinfo32` that "A hypervisor has been detected" is absent. This also disables WSL2 and some Windows security
features; use a spare PC if you can.

Give the VM **one** NIC only (NAT or Bridged) for Proxmox management and internet. All lab bridges stay inside
Proxmox; you do not add VMware nics for the lab switches. Promiscuous mode / MAC spoofing is normally **not** needed
for the default kit (CARP and VLANs never leave Proxmox) — **verify** if something misbehaves.

Then open `https://<proxmox-ip>:8006` from a Windows browser, copy `isp-lab-kit.zip` in with WinSCP or `scp`, and
continue from Step 0. Full download, Windows-feature, NIC, Hyper-V-alternative and troubleshooting steps:
[docs/WINDOWS.md](docs/WINDOWS.md). VirtualBox is not recommended; WSL cannot run the lab.

`00-preflight.sh` detects when Proxmox is nested in VMware or Hyper-V and warns if VT-x was not passed through or RAM is tight.

## 3. Lab map

![Lab topology](docs/topology.svg)

### 3.1 Bridges (the "cables" and "switches")
| Bridge | Type | Stands for | VLANs |
|---|---|---|---|
| labisp1..5 | Linux | ISP N modem LAN (LAN1 to MAIN, LAN2 to BACKUP) | untagged 192.168.1N.0/24 |
| labsync1 / labsync2 | Linux | pfSense LAN6 / LAN7 direct cables | SYNC 10.100.0.0/29 |
| labswa / labswb | Open vSwitch | SW-A / SW-B: option 1 TL-SG3428X or option 2 CRS328 (same wiring and VLANs) | P1 access 21, P2 access 41, P3 access 51 (A) / 52 (B), P4 trunk 60+99, P25/26 trunk 21,41,51,52,60,99 |
| ISL (isl-a/isl-b) | OVS LACP bond, 2 veth | C17/C18 SFP+ DAC 2 x 10G LACP | all |
| labsvc | Open vSwitch | Proxmox vmbr0 + bond0 (nic0 SW-A P4, nic1 SW-B P4, active-backup) | 60, 99 |
| labpon | Linux | OLT uplinks + PON + ONUs | 20, 30, 23 tagged |
| labolt | Linux | MikroTik ether5 to OLT MGMT (C23) | 22 untagged |
| labhome | Linux VLAN-aware | TL-SG2210MP | 40, 43, 44, 45 |
| labcctv | Linux | Hikvision DS-3E1326P | 42 untagged |
| lablan | Linux | TL-SG2008P | 50 untagged |
| labinet | Linux + host NAT | the internet behind the ISPs | lab-only 172.31.255.0/24 |
| labjump | Linux, host-only | OOB laptop / ether6 "setup only" ports | lab-only 172.31.254.0/24 |

### 3.2 Guests
| ID | Name | Role | Lab NICs -> bridges | Production IPs |
|---|---|---|---|---|
| 9011-9015 | lab-isp1..5 | ISP modem simulators | eth0 labinet, eth1 labispN | 192.168.1N.1 |
| 9021 / 9022 | lab-pf-main / lab-pf-backup | edge pair | net0-4 labisp1-5, net5-6 sync, net7 SW-A, net8 SW-B, net9 labjump | .3/.4 per ISP, .2/.3 per VLAN, VIPs |
| 9031 | lab-mt-bng | MikroTik CHR | ether1 SW-A(21), ether2 SW-B(21), ether3-4 labpon, ether5 labolt, ether6 labjump | 10.21.0.4, 10.22.0.1, 10.23.0.1, 100.64.0.1, 100.64.128.1 |
| 9032 | lab-olt | OLT management stub | labolt | 10.22.0.2 |
| 9033 | lab-subsim | BNG Blaster, pppd, genieacs-sim | net0 labjump, net1+2 labpon | 100.64.x / 10.23.x via DHCP/PPPoE |
| 9034 | lab-libreqos (optional) | LibreQoS inline bridge on TR_MT | net0 labswa tag 21, net1 labqos, net2 labjump | 172.31.254.34 (management). Not created until `all-in-one.sh libreqos` |
| 9041 | lab-pf-home | home pfSense | net0 SW-A(41), net1 SW-B(41), net2 labhome, net3 labcctv, net4 labjump | 10.41.0.4, 10.40-45.0.1 |
| 9051 | lab-vyos-er7206 | ER7206 stand-in | eth0 SW-A(51), eth1 SW-B(52), eth2 lablan, eth3 labjump | 10.51.0.4, 10.52.0.4, 10.50.0.1 |
| 9631 | lab-cloudflared | Cloudflare tunnel (test) | labsvc tag 60 | 10.60.0.31 |
| 9636 | lab-freeradius | RADIUS | labsvc tag 60 | 10.60.0.36 |
| 9637 | lab-smokeping | latency graphs | labsvc tag 60 | 10.60.0.37 |
| 9638 | lab-kuma | Uptime Kuma | labsvc tag 60 | 10.60.0.38 |
| 9640 | lab-isp-panel | panel placeholder (80, 9080) | labsvc tag 60 | 10.60.0.40 |
| 9641 | lab-genieacs | GenieACS + MongoDB | labsvc tag 60 | 10.60.0.41 |
| 9632 | lab-librenms (optional) | LibreNMS (Docker) | labsvc tag 60 + labjump | 10.60.0.32 and 172.31.254.32. Not created until `all-in-one.sh librenms` |
| 9740/9744/9745 | lab-home-pc / lab-iot / lab-guest | test clients | labhome tag 40/44/45 | DHCP |
| 9746 | lab-ot | stands in for the ESP32 Deye reader (automation VLAN) | labhome tag 46 | DHCP 10.46.0.x |
| 9742 | lab-camera | CCTV test client | labcctv | DHCP 10.42.0.x |
| 9750 | lab-lab-pc | lab test client | lablan | DHCP 10.50.0.x |
| 9799 | lab-admin | OOB admin laptop | SW-B tag 99 + labjump | 10.99.0.100 |

Every lab NIC has a fixed MAC: `02:1A:<first 2 digits of ID>:<last 2>:00:<NIC>`, e.g. MikroTik ether3 (net2) = `02:1A:90:31:00:02`.

## 4. How long it takes
| Part | Time (first time) |
|---|---|
| Windows only: Broadcom account approval (first time) | hours to (quoted) several weeks — start this first, **verify** current wait |
| Windows only: VMware + Proxmox VM install (after the download is approved) | about 1–2 h, plus a reboot to turn Hyper-V/VBS off |
| Downloads (CHR, VyOS, Debian, LXC template, pfSense installer) | 20-40 min (depends on internet) |
| Steps 1-6 (scripts) | 30-45 min, mostly waiting |
| pfSense MAIN + BACKUP by hand (step 7) | 1.5-2.5 h |
| MikroTik + VyOS + home pfSense (steps 8-10) | 1-1.5 h |
| Subscriber simulator + checks (steps 11-13) | 30-45 min |
| One full failover test run (13 scenarios) | about 35 min, unattended |
| LibreNMS (`all-in-one.sh librenms`), after the lab is up | about 15-25 min, mostly the container pull |
| LibreQoS (`all-in-one.sh libreqos`), after the lab is up | about 15-20 min, plus the Ubuntu cloud image if it is not cached |
| **Total first build** | **about 4-6 h** (second time, from a backup: under 1 h) |

### Internet data

Roughly what a new install pulls from the internet. The LibreNMS and LibreQoS rows are only for those commands; a normal `finish` does not download them.

| Step | What crosses the internet |
|---|---|
| `02-download-images.sh` | Debian 12 LXC template, MikroTik CHR image, VyOS rolling ISO, Debian 12 cloud image. The pfSense installer ISO is a manual download. |
| `05-configure-base.sh` and `06-install-services.sh` | apt packages inside the CTs (via `ct_with_internet`), plus the GenieACS, Uptime Kuma and cloudflared downloads those scripts already do. |
| `all-in-one.sh librenms` | Official compose images, sizes checked 11 Dec 2026: `librenms/librenms` 192 MB, `mariadb:12` 108 MB, `redis:7.2-alpine` 16 MB, `crazymax/msmtpd` 19 MB (about 320 MB of images, each image once), plus `docker.io` from Debian. |
| `all-in-one.sh libreqos` | Ubuntu 24.04 cloud image from cloud-images.ubuntu.com (the script prints the byte size it saved) and the LibreQoS 2.2 .deb `libreqos_2.2.202608181534-1_amd64.deb` (44,756,816 bytes, about 43 MB) from download.libreqos.com, plus apt dependencies inside the VM. |

## 5. Build it, step by step

All commands run **as root on the lab Proxmox host** unless it says otherwise.

### Step 0. Copy the kit and check the plan
```bash
scp isp-lab-kit.zip root@<proxmox-ip>:/root/        # from your PC
ssh root@<proxmox-ip>
apt install -y unzip && unzip isp-lab-kit.zip -d /root && cd /root/isp-lab-kit
nano lab.conf                                       # only STORAGE / ISO_STORAGE usually need a change
python3 scripts/validate-addressing.py              # must end with: OK: lab addressing matches ipplan.py
```

### Step 1. Preflight (changes nothing)
```bash
bash ./scripts/00-preflight.sh
```
You should see green `[ ok]` lines. Fix every `[warn]` that says FAIL-worthy things (no VT-x, no AVX, storage missing, ID clash).

### Step 2. Lab network (bridges, switches, ISL, NAT)
```bash
bash ./scripts/01-host-network.sh up --install     # installs openvswitch-switch + nftables if missing
bash ./scripts/01-host-network.sh persist          # re-create it automatically at every boot
bash ./scripts/01-host-network.sh status
```
Check: all bridges `UP`, `ovs-vsctl show` lists labswa, labswb, labsvc with `isl-a`, `isl-b`, `pvebond0`.
If you use the Proxmox host firewall, make sure its FORWARD policy allows the lab bridges (or keep it off on the lab host).

### Step 3. Download images
```bash
bash ./scripts/02-download-images.sh
```
It downloads the Debian 12 LXC template, **MikroTik CHR 7.x** (newest stable, 7.25.2 on 7 Dec 2026), the **VyOS rolling ISO**
and the **Debian 12 cloud image**, and prints how to get the **pfSense CE Netgate Installer** (free Netgate store account,
"AMD64 ISO"). Upload that ISO as `/var/lib/vz/template/iso/netgate-installer-amd64.iso` (or change `PFSENSE_ISO`).

### Step 4. Create the guests
```bash
bash ./scripts/03-create-vms.sh        # prints every VM NIC with its MAC and bridge: keep this output
bash ./scripts/04-create-cts.sh
bash ./scripts/lab-ctl.sh status       # everything listed, all stopped
```

### Step 5. ISP simulators, OLT stub, test clients
```bash
bash ./scripts/05-configure-base.sh
pct exec 9011 -- isp-ctl status          # UP
pct exec 9011 -- ping -c2 1.1.1.1        # the ISP has internet
```
`isp-ctl down|up|loss 30|latency 150|clear` fakes trouble on that ISP (the failover test uses it).

### Step 6. Services on VLAN 60
```bash
bash ./scripts/06-install-services.sh         # radius genieacs panel smokeping kuma cloudflared
```
Each service ends on VLAN 60 with its production IP. They cannot reach anything until pfSense is up (that is correct).

### Step 6b. LibreNMS (optional, one command)

CT **9632** `lab-librenms` at **10.60.0.32** (VLAN 60) plus **172.31.254.32** on labjump, so it can poll the Proxmox host. Rule **S2** already allowed SNMP from 10.60.0.32; it now also includes the edge units' own addresses 10.60.0.2 and 10.60.0.3. Home pfSense gets rule **W0** (UDP 161 from 10.60.0.32 to itself).

```bash
cd /root/lab && bash ./scripts/all-in-one.sh librenms
```

The admin username and password, the SNMP community, and the SNMPv3 passphrases are written to `/var/lib/isp-lab/secrets.env`. The script does not print them. pfSense CE only speaks SNMPv2c. MikroTik, VyOS, the host and the Linux service CTs get v2c and v3. Devices are added through the LibreNMS API.

From the Windows PC **192.168.100.3**, in PowerShell (leave it open):

```bash
ssh -L 8000:172.31.254.32:8000 root@192.168.100.2
```

Then open http://localhost:8000 . In the UI, enable the device-down, port-down and high-utilisation alert rules (Alerts > Alert Rules). Running `finish` again refreshes SNMP and the device list once the CT exists. It does not create the CT.

### Step 7. Edge pfSense MAIN and BACKUP (by hand, the most important practice)
Follow **`configs/pfsense/01-edge-MAIN-steps.md`**, then **`02-edge-BACKUP-steps.md`**. Values to copy are in
`aliases.txt` and `firewall-rules.csv`. Open the GUI from your PC through the Proxmox host:
```bash
ssh -L 8443:172.31.254.2:443 -L 8444:172.31.254.3:443 -L 8445:172.31.254.41:443 root@<proxmox-ip>
# then https://localhost:8443 (MAIN), :8444 (BACKUP), :8445 (home)
```
Install order: start `lab-isp1` first (the Netgate installer downloads pfSense through ISP1's DHCP).

> **Two notes from the real laptop build (8-9 Dec 2026). Details: chapter "Real install notes" in the PDF guide.**
>
> 1. **Installer fallback.** If the Netgate installer fails with "Cannot try eligibility of the system"
>    (seen with an old installer build, `24.06-beta-7`), use the full **offline** pfSense CE 2.7.2 ISO
>    instead. It installs without any check-in with Netgate.
> 2. **Checksum offload, two places.** The ISP simulators must not send packets with unfinished
>    checksums, or pfSense (FreeBSD) drops them: the installer never gets its DHCP lease although ISP1
>    answers. `setup-isp.sh` now turns this off for good (`isp-offload.service`); after updating the kit,
>    rerun `bash ./scripts/05-configure-base.sh isp`. Inside each pfSense, also tick **System > Advanced >
>    Networking > Disable hardware checksum offload**, save and reboot (MAIN step 9). Virtual NICs need this.

Offline ISO, if you need it (the download is a `.gz` file, so unpack it first):
```bash
cd /var/lib/vz/template/iso
wget https://atxfiles.netgate.com/mirror/downloads/pfSense-CE-2.7.2-RELEASE-amd64.iso.gz
gunzip pfSense-CE-2.7.2-RELEASE-amd64.iso.gz
qm stop 9021
qm set 9021 --ide2 local:iso/pfSense-CE-2.7.2-RELEASE-amd64.iso,media=cdrom
qm set 9022 --ide2 local:iso/pfSense-CE-2.7.2-RELEASE-amd64.iso,media=cdrom   # BACKUP too
```
If `wget` says "Temporary failure in name resolution", download the file on your Windows PC and copy it
with `scp`. Install, remove the ISO (`qm set 9021 --ide2 none`), reboot, then upgrade later under
**System > Update** to the current CE version.

Done when: **Status > CARP** shows all VIPs MASTER on MAIN / BACKUP on BACKUP, **Status > Gateways** shows 5 ISPs online,
and `pct exec 9799 -- ping -c3 1.1.1.1` works from the admin CT.
Then save the config: **Diagnostics > Backup & Restore > Download** (and `qm snapshot 9021 built` / `9022 built`).

### Step 8. MikroTik CHR
8.1 Console prep (Proxmox > 9031 > Console). Login `admin`, no password, set a new password. Then:
```
/interface ethernet print                          # find the port with MAC 02:1A:90:31:00:05 (normally ether6)
/ip address add address=172.31.254.4/24 interface=ether6
```
8.2 (Optional) **60-day trial licence** for full speed: the free CHR is limited to **1 Mbit/s upload per interface**
(fine for logins and failover tests; not for speed tests). For P1 trial (1 Gbit/s) with your mikrotik.com account:
```
/ip route add gateway=172.31.254.1 comment=LAB-TEMP
/ip dns set servers=1.1.1.1
/system license renew level=p1                     # asks for your mikrotik.com login
/ip route remove [find comment=LAB-TEMP]
```
8.3 Push the config from the host:
```bash
bash ./scripts/07-push-configs.sh mikrotik
ssh -i /var/lib/isp-lab/isp-lab_rsa admin@172.31.254.4 '/interface bonding monitor bond-up once'
```
Checks (build guide): bond-up active on ether1, `ping 10.22.0.2` (OLT stub) works. Internet and DNS from the subscriber side:
```
ssh -i /var/lib/isp-lab/isp-lab_rsa admin@172.31.254.4 '/ping 1.1.1.1 src-address=100.64.128.1 count=10'
ssh -i /var/lib/isp-lab/isp-lab_rsa admin@172.31.254.4 ':put [:resolve google.com server=10.21.0.1]'
```
### Step 8b. LibreQoS inline (optional, one command)

VM **9034** `lab-libreqos` is an Ubuntu 24.04 cloud-init guest (2 vCPU, 4 GB RAM, 16 GB disk). It sits on the MikroTik ether1 to SW-A P1 cable: VLAN **21**, subnet **10.21.0.0/29**. The MikroTik side is a new bridge **labqos** (no IP). The edge side stays on **labswa** tag 21. Management is **172.31.254.34** on labjump, web UI port **9123**.

```bash
cd /root/lab && bash ./scripts/all-in-one.sh libreqos
```

That installs the LibreQoS 2.2 .deb, writes the two bridge interfaces, and builds `network.json` and `ShapedDevices.csv` from the FreeRADIUS plans plus the MikroTik `/ppp active` list (`netbuilder/tools/libreqos-gen.py`). `LQOS_MAX_DEVICES` in `lab.conf` (default 1000) caps the CSV, because BNG Blaster can run about 200,000 sessions and a 4 GB VM cannot shape one CAKE queue per session. The parent cap defaults to 93% of ISP1+ISP2+ISP3. bond-up switches to ARP monitoring so a dead shaper fails over to ether2. If the subscriber path does not pass traffic after the cut, the script puts the direct cable back.

```bash
bash ./scripts/all-in-one.sh libreqos off
```

`off` moves MikroTik ether1 back to SW-A VLAN 21 and sets bond-up to mii. The VM stays. `failover-test.sh` reads the live bridge of each NIC, so with the shaper inline `swa_down` pulls the LibreQoS edge leg (the port that is actually on SW-A), not the MikroTik NIC that moved to labqos.

From the Windows PC **192.168.100.3**:

```bash
ssh -L 9123:172.31.254.34:9123 root@192.168.100.2
```

Then open http://localhost:9123 . The first visit creates the WebUI admin. If the page says Setup Required, choose Manual files.

Do **not** test with a plain `ping 10.21.0.1` or `ping 1.1.1.1` from the MikroTik. Its own address 10.21.0.4 is only allowed
RADIUS, syslog, flow and DNS/NTP by the TR_MT rules (M1, M2, M3, M6), and pinging 10.21.0.1 is blocked, all by design.
The `src-address=100.64.128.1` ping uses the subscriber gateway address, which M9 lets out to the internet through GW_SUBS.

Step 8 troubleshooting (found on the real laptop build):
- **(a) CHR default DHCP client:** a fresh CHR runs a DHCP client on ether1, which sits inside bond-up and can take traffic
  meant for bond-up (log: "ether1 no longer handles master port"). `configs/mikrotik/bng-lab.rsc.tpl` now removes it
  (`/ip dhcp-client remove [find interface=ether1]`) before building the bond. On a MikroTik configured before that change:
  `/ip dhcp-client print`, then remove it.
- **(b) bond-up link monitoring:** the kit uses `link-monitoring=mii mii-interval=100ms`. With `link-monitoring=arp` the ARP
  probes went out on both ether1 and ether2 with the same MAC; because the lab switches labswa and labswb are linked (ISL),
  they kept relearning the MikroTik's MAC on different ports (MAC flaps), so replies sometimes arrived on the standby
  ether2 and were dropped. Symptom: MAIN sends all replies, the MikroTik counts only some. **Production:** the production
  MikroTik plan (design page, MikroTik section) still says `link-monitoring=arp arp-ip-targets=10.21.0.1`; that config is not
  in this kit. Verify it on the real TL-SG3428X pair before using ARP monitoring; use `link-monitoring=mii` if the same
  MAC flaps show up.
- **(c) DNS SERVFAIL:** if `:put [:resolve google.com server=10.21.0.1]` fails while 1.1.1.1 answers by IP, the edge's
  Unbound cannot recurse. On MAIN (and BACKUP): Services > DNS Resolver > tick **Enable Forwarding Mode**, Save, Apply
  Changes. `php /tmp/apply-rules.php apply dns` sets it too (MAIN edge steps, section K).

### Step 9. Home pfSense
Follow **`configs/pfsense/03-home-steps.md`**. Then `pct start 9740 9744 9745 9746 9742` and check:
`pct exec 9740 -- traceroute -n 208.67.222.222` shows 10.40.0.1 -> 10.41.0.1 -> 192.168.14.1 (ISP4).

### Step 10. VyOS (ER7206 stand-in)
10.1 Console (9051): login `vyos`/`vyos`, `install image` (accept defaults, set a password), remove the ISO
(`qm set 9051 --ide2 none`), reboot, then:
```
configure
set interfaces ethernet eth3 address 172.31.254.51/24
set service ssh
commit ; save ; exit
```
10.2 From the host: `bash ./scripts/07-push-configs.sh vyos` (asks for the vyos password once; it adds the lab key).
Check: `pct start 9750; pct exec 9750 -- ping -c3 10.60.0.40` (lab reaches the services) and
`pct exec 9750 -- traceroute -n 208.67.222.222` (2nd ISP hop = 192.168.15.1 = ISP5).

### Step 11. Subscribers and ONTs
```bash
bash ./scripts/07-push-configs.sh subsim
S="ssh -i /var/lib/isp-lab/isp-lab_rsa lab@172.31.254.33"
$S sudo systemctl start lab-pppoe          # one Linux PPPoE subscriber (linuxsub1@lab)
$S ip -4 addr show ppp0                    # 100.64.x.x
$S sudo bng start pppoe                    # BNG Blaster: BNG_PPPOE_SESSIONS sessions sub1@lab ...
$S sudo bng status                         # "sessions-established" grows to the target
$S sudo cpe-sim start 5                    # 5 "HG8145X6-10" ONTs on VLAN 23 -> GenieACS
```
MikroTik: `/ppp active print count-only`, `/ip dhcp-server lease print where server=dhcp-onu`.
GenieACS UI: add your laptop key to the admin CT once
(`pct exec 9799 -- bash -c 'echo "ssh-ed25519 AAAA... you@pc" >> /root/.ssh/authorized_keys'`), then
`ssh -J root@<proxmox-ip> -L 3000:10.60.0.41:3000 -L 3001:10.60.0.38:3001 -L 8080:10.60.0.37:80 root@172.31.254.100`
and open http://localhost:3000 (GenieACS: 5 devices, IDs like `202BC1-HG8145X6%2D10-000001`; GenieACS escapes the dash), :3001 (Uptime Kuma), :8080/smokeping/.
IPoE test instead of PPPoE: `$S sudo bng stop; $S sudo bng start ipoe`.

### Step 12. Cloudflare tunnel (test only)
- **Quick tunnel** (no account, random `*.trycloudflare.com` URL, **no login in front**): `pct exec 9631 -- lab-quick-tunnel`.
  It only publishes the **placeholder panel** 10.60.0.40:80. Test the webhook path from any phone:
  `curl -X POST https://<random>.trycloudflare.com/webhook/paymongo -d '{}'` and see it in `pct exec 9640 -- tail /var/log/panel-stub.log`. Stop with Ctrl-C.
- **Named tunnel with Access** (mirrors production): in Cloudflare Zero Trust create a **separate test tunnel** and a test
  hostname, add an Access application + Allow policy (your email, MFA) **before** the route, Bypass only `/webhook/*`
  with a POST-only WAF rule, then `pct exec 9631 -- cloudflared service install <TEST-TOKEN>`. **Never use the production
  tunnel token in the lab**, and never route GenieACS 7547/7557, the MikroTik API or Proxmox through a quick tunnel.

### Step 13. Functional checks
Run `docs/TEST-CHECKLIST.md` top to bottom (also in the PDF). Quick automated part:
```bash
bash ./scripts/failover-test.sh --check
pct exec 9640 -- /opt/panel/test-paths.sh    # panel paths: RouterOS API, OLT, NBI, PayMongo, MGMT blocked
```

### Step 14. Failover tests
```bash
bash ./scripts/failover-test.sh --list
bash ./scripts/failover-test.sh                   # all scenarios, ~35 min
bash ./scripts/failover-test.sh main_killed swa_down
```
The report is `/var/lib/isp-lab/reports/<date-time>/report.md` (+ `report.csv`, raw ping logs per scenario).

| Scenario | What it does | Pass if |
|---|---|---|
| isp1_down | ISP1 upstream dies, modem LAN stays up | every probe back within MAX_OUT_ISP (45 s default); sessions stay |
| isp4_down | GW_HOME tier 1 dies | home + services move to tier 2 |
| isp5_down | GW_LAB tier 1 dies | lab moves to tier 2 |
| all_but_isp5 | ISP1-4 die together | everything leaves via ISP5 |
| main_killed | pfSense MAIN hard power-off, then power-on | <= 5 s outage (CARP), sessions stay; also measures preemption when MAIN returns |
| lagg_member_down | MAIN SFP1 (C13) unplugged | <= 3 s |
| swa_down | every SW-A port down (incl. ISL, Proxmox nic0) | <= 10 s, sessions stay. The lab and web probes are **expected to fail** (ER7206 WAN1 is on SW-A, same gap as section 8, item 1) |
| isl_member_down | C17 unplugged | <= 3 s |
| isl_down | C17 + C18 unplugged | <= 3 s, and check by hand: CARP is not MASTER on both units |
| mikrotik_reboot | MikroTik hard reset | PPPoE sessions back to 95 % within 180 s |
| lab_wan1_down | ER7206 WAN1 (C31) unplugged | lab back within 10 s. **Expected to fail** (see section 8, item 1) |
| radius_down | FreeRADIUS stopped | existing sessions stay up |
| genieacs_down | GenieACS stopped | subscribers do not notice |

Reading a result: `longest outage` is the longest run of lost pings x 0.2 s. `still down` means the probe never came
back: something did not fail back. The "Egress" line shows which ISP the home and lab traffic used before/during.
**Tune and retest:** after the first run, lower the pfSense gateway monitoring time period (MAIN step 19) and compare
the ISP rows. Write the numbers into your build-guide test log.

### Step 15. Save, reset, remove
- Golden state: `bash ./scripts/all-in-one.sh` does it (snapshot `built` of every `lab-*` VM and CT, skipping ones that have it; `--snap-name` for another name) and saves the pfSense `config.xml` files. By hand: `qm snapshot <id> built` / `pct snapshot <id> built`; roll back after experiments. A VM whose QEMU guest agent is not running (the subsim VM) still gets its snapshot; Proxmox only prints a warning.
- `bash ./scripts/lab-ctl.sh stop|start|status`
- `bash ./scripts/lab-ctl.sh destroy` removes every `lab-*` guest, the lab bridges and the boot unit (asks for `DESTROY`).

## 6. Secrets used by the lab
`/var/lib/isp-lab/secrets.env` (root only) is created on first run: RADIUS secret, CARP password, panel API password,
CT root password, test subscriber password `lab123`, and (when you install them) the SNMP community, SNMPv3 passphrases
and the LibreNMS admin login. `/var/lib/isp-lab/isp-lab_rsa` is the lab SSH key. Scripts never print those values.
These are **lab-only**. Never copy production secrets into the lab, and never reuse the lab ones in production.

## 7. Files
| Path | What it does |
|---|---|
| `lab.conf` | The only file you edit: storage, IDs, bridges, IPs (production values), test limits |
| `scripts/00-preflight.sh` | Checks CPU (VT-x, AVX), RAM, storage, tools, ID clashes; warns if Proxmox is nested in VMware/Hyper-V. Changes nothing |
| `scripts/01-host-network.sh` | Creates/removes the isolated bridges, OVS switches, ISL LACP, Proxmox bond, host NAT; boot unit |
| `scripts/02-download-images.sh` | LXC template, CHR, VyOS, Debian cloud image; pfSense download instructions |
| `scripts/03-create-vms.sh` | qm create for pfSense x3, CHR, VyOS, subsim (fixed MACs, firewall off) |
| `scripts/04-create-cts.sh` | pct create for ISP sims, OLT stub, services, clients |
| `scripts/05-configure-base.sh` | ISP simulators (NAT, DHCP, isp-ctl), OLT stub, client tools |
| `scripts/06-install-services.sh` | FreeRADIUS, GenieACS 1.2.16 + MongoDB 8, panel placeholder, Smokeping, Uptime Kuma, cloudflared, (LibreNMS if it is in SERVICES) |
| `scripts/08-librenms.sh` | `all-in-one.sh librenms`: CT 9632, Docker LibreNMS, SNMP, API device add |
| `scripts/09-libreqos.sh` | `all-in-one.sh libreqos` / `libreqos off`: VM 9034 inline on TR_MT, or the direct cable again |
| `scripts/07-push-configs.sh` | Renders and pushes the MikroTik .rsc, VyOS config, subsim setup (BNG Blaster, pppd, genieacs-sim) |
| `scripts/failover-test.sh` | 13 failure scenarios, continuous probes, outage times, PASS/FAIL report |
| `scripts/all-in-one.sh` | ONE command: `finish` (live fixes, checks, failover, tunnel, snapshots, backups; reconciles LibreNMS and LibreQoS only if those guests already exist), `build`, `update <zip>`, `pull [branch]`, `librenms`, `libreqos` / `libreqos off` |
| `bash ./scripts/all-in-one.sh rules` | Re-apply the kit aliases + firewall rules to edge MAIN over SSH (BACKUP by XMLRPC sync). Backs up both `config.xml` first, dry run, writes only if MAIN differs. Use it for the H2/H3 HOME_NETS fix. `--check-only` = look only |
| `configs/pfsense/kit-sysopts.php` | Run on a pfSense by all-in-one.sh: sets State Killing on Gateway Failure and DNS Resolver forwarding (per unit, not XMLRPC-synced); checks rules S11b/S7 |
| `scripts/20-netbuilder.sh` | Optional: installs/updates the Network Builder web app (host service, 127.0.0.1:8090, least-privilege API token, web login); `status`, `remove`, `passwd` |
| `netbuilder/` | The web app: backend (FastAPI), web-static (no build step), catalog (device models), topology, scenarios/*.yaml, tools (mock, catalog importer, LibreQoS generator, bufferbloat test), sbin wrappers, tests; see netbuilder/README.md |
| `scripts/lab-ctl.sh` | start / stop / status / destroy in the right order |
| `scripts/validate-addressing.py` | Proves the kit uses exactly the addressing in `reference/ipplan.py` |
| `scripts/lib/common.sh` | Shared helpers (inventory, MACs, link up/down, CT bootstrap, templating) |
| `configs/pfsense/*` | Step lists for MAIN, BACKUP, home; aliases; full rule table (S1-S15 incl. S11b, M1-M10, home, lab, MGMT) |
| `configs/mikrotik/bng-lab.rsc.tpl` | RouterOS 7 config: bonds, VLANs, PPPoE/IPoE, RADIUS, API user, API-SSL, firewall |
| `configs/vyos/lab-router.vbash.tpl` | VyOS: WAN1/WAN2 failover routes, LAN DHCP, no NAT |
| `configs/isp-sim/setup-isp.sh` | Inside each ISP CT |
| `configs/freeradius/*` | NAS client 10.21.0.4, test users (sub*@lab, linuxsub1@lab, locked1@lab) |
| `configs/genieacs/*` | env file (NBI bound to .41), nftables (NBI only from .40), install script |
| `configs/bngblaster/*.json.tpl` | PPPoE (VLAN 20) and IPoE (VLAN 30) session tests |
| `configs/subsim/*` | VLAN setup, pppd peer, BNG wrapper, CPE simulator, HG8145X6-10 model maker |
| `configs/isp-panel/*` | Placeholder panel (80, 9080, /webhook/), RouterOS API test, path tests |
| `configs/smokeping/Targets`, `configs/cloudflared/*`, `configs/olt-stub/*`, `configs/clients/*` | the rest |
| `reference/ipplan.py`, `ipplan.json` | Copy of the production IP plan (source of truth) |
| `docs/TEST-CHECKLIST.md`, `docs/VERIFY.md`, `docs/WINDOWS.md`, `docs/topology.svg` | Checklist, verify items, Windows host guide, diagram |
| `ISP-Lab-Kit-Guide.pdf` | The complete PDF guide: this README, Run on Windows, the three pfSense step lists, aliases, firewall rules, checklist, verify items, topology, and the real install notes |

## 8. Lab vs production: differences you must know
1. **Known design gap (lab finds it):** the edge has **one** static route `10.50.0.0/24 via 10.51.0.4`. When ER7206 WAN1 dies,
   the ER7206 sends out WAN2 but replies still go to 10.51.0.4, so the lab loses most traffic. Scenario `lab_wan1_down`
   is marked "known design gap". Fix options to test: (A) source-NAT on WAN2 only (commented lines in the VyOS file;
   check that the ER7206 can NAT per WAN), (B) a routing protocol (verify ER7206 support), or (C) accept a manual switch.
2. **Subscriber DNS:** rule M8 blocks 100.64.0.0/10 -> private networks, so subscribers cannot use 10.21.0.1 as DNS. The lab
   gives 1.1.1.1/8.8.8.8 in the PPP profile and IPoE DHCP. Decide for production (public resolvers, or a pass rule for
   DNS to 10.21.0.1 above M8).
3. **LAGG/bond modes:** pfSense lagg0, lagg1 and the home lagg are **FAILOVER** in the lab; MikroTik bond-olt is active-backup.
   Linux bridges cannot pass LACP frames. The ISL is real LACP (OVS). lagg0 is FAILOVER in production too.
4. **No speeds:** veth/virtio links are not 1G/10G; CHR free licence caps upload at 1 Mbit/s per interface. Do throughput tests on
   real hardware (or with the CHR trial).
5. **Setup network:** `labjump` and the extra NICs on it (pfSense vtnet9, MikroTik ether6 IP, VyOS eth3, admin CT eth1) are lab-only.
6. **genieacs-sim** is a 2021 tool with a generic Huawei TR-098 tree renamed to HG8145X6-10; real parameter names/paths
   must be read from a real ONT. The kit patches it so connection requests use port 7547 like a real ONT.
7. **ISP panel** is a placeholder with the same ports; put your real panel on 10.60.0.40 to test it for real.
8. **CWMP auth** (cwmp.auth) is not set in the lab because genieacs-sim cannot send credentials. Production must set it.

## 9. Troubleshooting
| Symptom | Check |
|---|---|
| A CT install step says "no internet via labinet" | `bash ./scripts/01-host-network.sh status` (NAT counters), host firewall FORWARD policy, host has internet |
| Both pfSense show MASTER | SW-A/SW-B trunks: `ovs-vsctl list port <tap>` shows `trunks`; same VHID/password; `ovs-appctl bond/show isl-a` |
| Gateway offline in pfSense | `pct exec 901N -- isp-ctl status` must be UP; ISP CT running; monitor IP pingable from that ISP CT |
| MikroTik bond-up flaps, or replies reach the MikroTik but it counts only some of them | bond-up link monitoring: the kit uses `link-monitoring=mii` (see the Step 8 note below) |
| MikroTik: no ARP entry / traffic for 10.21.0.1 | CHR's default DHCP client on ether1 must be removed: `/ip dhcp-client remove [find interface=ether1]` (the kit's `bng-lab.rsc.tpl` does it before building the bond) |
| MikroTik DNS `:resolve ... server=10.21.0.1` gives "server failure" (SERVFAIL) | pfSense DNS Resolver: enable forwarding mode (see the Step 8 note below) |
| PPPoE: no PADO | `bond-olt` active slave; subsim `ip -d link show pon2.20`; MikroTik `/interface pppoe-server server print` |
| PPPoE: auth failed | FreeRADIUS: `pct exec 9636 -- freeradius -X` (stop the service first); pfSense rule M1; secret in secrets.env |
| CPE sims get no lease | MikroTik `dhcp-onu` on vlan23-onu; `cpe-sim status` |
| GenieACS shows no devices | pfSense M4 + MikroTik forward 7547 to .41; `pct exec 9641 -- systemctl status genieacs-cwmp`; MongoDB needs AVX |
| Failover test rows say NODATA | the probe could not run (CT stopped, no ppp0); fix and rerun `--check` |
| `--check`: "probe svc cannot ping 208.67.222.222" | edge pfSense SERVICES tab needs rule S11b (ICMP echo, 10.60.0.40 to any, gateway GW_HOME, right after S12, above S10) |
| Panel test-paths: the MGMT row (10.99.0.2:443 must FAIL) says FAIL | SERVICES rule S7 is enabled. It is disabled by default; enable it only with a pfSense REST API package |
| A test left something broken | `bash ./scripts/failover-test.sh --check` and the restore runs on Ctrl-C; or `qm config <id> | grep link_down` |
| Preflight: no vmx/svm, or "hypervisor detected" on Windows | Nested VM did not get VT-x. VMware: enable "Virtualize Intel VT-x/EPT or AMD-V/RVI" and turn off Hyper-V/VBS (docs/WINDOWS.md 2.2). Hyper-V: `Set-VMProcessor -ExposeVirtualizationExtensions $true` |
| Problems from the real laptop build (no top folder, permission denied, DNS in containers, snmpd, "Nexthop has invalid gateway", GenieACS unit file, no DHCP lease for pfSense, installer eligibility, offline use, small hardware) | See the chapter **"Real install notes (laptop build, 8-9 Dec 2026)"** in the PDF guide |

## 9b. Added on 7 Dec 2026: home Wi-Fi, IoT, automation and test benches

The production design now has VLAN 46 AUTOMATION (10.46.0.0/24, TL-SG1008P and the ESP32 Deye reader, no internet), VLAN 55 LAB-TEST (10.55.0.0/24, tagged on the lab test bench), VLAN 24 SUBTEST-MGMT (10.24.0.0/29, subscriber test bench switch on MikroTik ether6), Home Assistant OS (VM 120, 10.60.0.50) and the Omada controller (CT 113, 10.60.0.51). What the lab covers:

- VLAN 46 is on the home trunk and `lab-ot` (9746) tests the AUTOMATION rules: DHCP and DNS work, internet and every internal network are blocked.
- VLAN 55 is on the VyOS LAN port (`eth2.55`, DHCP .100-.250). Test it from lab-pc with a VLAN sub-interface (see docs/TEST-CHECKLIST.md, section F).
- Firewall rules H4-H8 and S13-S15 and the new aliases are in `configs/pfsense/`. Home Assistant, Omada, the APs, the TL-SG105E benches and the inverter are real hardware and are not simulated; follow the build guide phases 8b, 9c, 9d and 9e for them.
- In the lab, MikroTik ether6 stays the setup port (labjump). The ether6 test bench config (design page, MikroTik section 9) is production only.

## 10. Versions checked on 7 Dec 2026 (re-check before you build)
pfSense CE **2.9.2** (Netgate Installer) · RouterOS/CHR **7.25.2** stable · VyOS **rolling** 2026.12.07 · BNG Blaster **1.2.0**
(bookworm/trixie .deb) · GenieACS **1.2.16** · genieacs-sim (last commit Feb 2021, works on Node 18-24) · Uptime Kuma **2.5.13** ·
cloudflared **2026.12.0** · MongoDB **8.0** (Debian bookworm repo) · LibreNMS Docker image **26.11.0** (tag `latest` on 11 Dec 2026) · LibreQoS **2.2** .deb `libreqos_2.2.202608181534-1` (v2 XDP/Linux bridge; v3 is DPDK and does not fit a 4 GB VM) · VMware Workstation Pro **26H1u1** (build 25688693; download
the latest from the Broadcom portal) · Proxmox VE ISO **9.3-1** (25 Nov 2026, re-check). See `docs/VERIFY.md` and
`docs/WINDOWS.md` section 6 for everything that still needs checking.

## 11. Network Builder web app (optional, part 1 + v2)

A dashboard, topology map and cable/rack view of this lab, with a safe cable re-plug (confirm step, log, undo).
It also has read-only planners: port planner, "plug in a device" simulator, QoS with bufferbloat grade, and scenarios such as LibreQoS and LibreNMS plans.
v2 adds:

- a login
- a Catalog tab with 1,051 real device models, faceplates drawn from them and mismatch checks
- a Terminal (a drawer on every tab plus a full tab) for SSH and root consoles (qm terminal serial0 / pct enter)
- a read-only Command center with live status

It touches only lab-* guests (VMID 9000-9799) and lab bridges, never vmbr0, and no secrets reach the browser.

    cd /root/lab && bash ./scripts/20-netbuilder.sh        # also runs at the end of all-in-one.sh (skip: --no-netbuilder)
    cd /root/lab && bash ./scripts/20-netbuilder.sh passwd # set or change the web login password (the first install asks)
    # Windows PowerShell, keep it open:
    ssh -L 8090:127.0.0.1:8090 root@192.168.100.2
    # browser: http://localhost:8090

It runs as a host systemd service (user netbuilder, 127.0.0.1 only) with a least-privilege Proxmox API token: VM.Audit, plus VM.Config.Network on lab guests only, and SDN.Use on lab bridges only.
The terminal adds one sudo wrapper, `netbuilder-console`, which runs only `qm terminal <lab VMID> -iface serial0` or `pct enter <lab VMID>`. Turn it off with `NB_TERMINAL=0`, or keep SSH only with `NB_TERMINAL_ROOT=0`.
Details, the token permissions, the catalog, the terminal security, the scenario format and mock mode are in netbuilder/README.md.
