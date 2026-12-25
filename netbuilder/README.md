# Network Builder (part 1 + v2 phases 0-4)

A small web app on the Proxmox host that shows the ISP lab as a dashboard, a topology map and a cable/rack view.
It also lets you re-plug virtual cables (in edit mode, after a confirm step) and plan changes read-only:
port planner, "plug in a device" simulator, QoS tab and scenarios.

v2 adds (10 Dec 2026):

- **Login** for every page and API route (phase 1).
- **Catalog tab** with 1,051 real device models (NetBox devicetype-library + kit generics). Faceplates are drawn from the
  model, you can assign a model to a device and edit single ports, and catalog or cable mismatches are flagged (phase 0).
- **Terminal**: a drawer at the bottom of every tab plus a full Terminal tab. It offers SSH to the lab devices and root
  consoles (`qm terminal` on serial0, `pct enter`), with an audit log and output recordings (phase 1).
- **Command center**: live status of guests, links, ping, interface counters, host capacity and events (phase 2), plus four Quick Actions (phase 4): reboot a lab guest, shut/no-shut a port, run one command on many devices, and push a config with a diff and rollback.

**Lab only.** It reads and changes only guests with VMID 9000-9799 **and** a name starting with lab-,
and only the lab bridges (labswa, labswb, labsvc, labisp1-5, ...). It never touches vmbr0 or non-lab guests.
Proxmox enforces this too: the API token has ACLs only on lab guests and lab bridges. No secret ever reaches the browser.

## Install / update (on the Proxmox host)

    cd /root/lab && bash ./scripts/20-netbuilder.sh

all-in-one.sh runs this step at the end of finish (skip it with --no-netbuilder). Re-run it after a kit update or after you add lab guests,
so the new guests get ACLs.

Open it from Windows PowerShell, and keep the window open:

    ssh -L 8090:127.0.0.1:8090 root@192.168.100.2

Then browse to http://localhost:8090. On a phone, use an SSH app with the same port forward (for example Termius), then the same URL.

Other commands: bash ./scripts/20-netbuilder.sh status, bash ./scripts/20-netbuilder.sh remove, and
bash ./scripts/20-netbuilder.sh passwd (set or change the web login password).
Set NB_ALLOW_EDIT=0 for view only. The token then has no VM.Config.Network and the edit toggle is off.

| Option (re-run the installer with it) | Default | Effect |
|---|---|---|
| NB_TERMINAL=0 | 1 | No web terminal at all |
| NB_TERMINAL_ROOT=0 | 1 | SSH only: no root consoles, and no console sudoers line |
| NB_POOL=1 | 0 | Create the Proxmox pool `isplab` and put the lab guests in it (ACLs stay per guest) |
| NB_POWER=1 | 0 | Grant VM.PowerMgmt on lab guests and allow Command Center start/stop/reboot/shutdown. Mock mode does this without the flag. |
| NB_AUDIT_LOG=path | /var/log/netbuilder-audit.log | Login, terminal and quick-action audit log |

## Login (v2 phase 1)

- One local account (`admin`). The installer asks for its password on the first run. You can change it any time:
  `cd /root/lab && bash ./scripts/20-netbuilder.sh passwd`. The password must be at least 10 characters and is asked twice, never echoed.
- Only a scrypt hash is stored, in /etc/netbuilder/auth.json (root:netbuilder 0640). The password itself is never stored or printed.
- The session cookie is random, HttpOnly and SameSite=Strict. Sessions end after 2 hours idle or 12 hours. Every POST
  also needs the X-NB-CSRF header and a same-origin request. After 5 wrong passwords in 60 s, login is locked for 60 s.
- Every API route returns 401 without a session. The installer health check uses the public /api/health, which returns no lab data.
- Logins, logouts, failures and lockouts are written to the audit log as JSON lines.

## Catalog (v2 phase 0)

- `catalog/netbox/*.yaml` holds 1,039 models in one bundle per vendor. They come from the NetBox devicetype-library
  (CC0-1.0, public domain), commit 87795f828bec, imported by `tools/catalog-import.py` at kit build time, so no internet
  is needed at runtime. Vendors appear in this order: MikroTik, TP-Link, Generic, then Netgate, Deciso/OPNsense, Ubiquiti,
  Cisco (curated), Juniper, HPE Aruba, Hikvision, Ruijie, Huawei, ZTE, V-SOL, BDCOM, FS, Edgecore, Qotom.
  To refresh: `python3 netbuilder/tools/catalog-import.py --library /path/to/devicetype-library`. The list of vendors and filters is in `catalog/import.yaml`.
- `catalog/custom/*.yaml` holds the kit's own models:
  - the generic 1U firewall with 10×RJ45 + 4×SFP+ (reference: Partaker R13)
  - generic mini PCs with 4 or 6 ports
  - generic L2 switches with 8, 16, 24 or 48 ports
  - the kit's Hikvision DS-3E1326P-E, the Wolck OLT and an ISP modem
- `catalog/corrections.yaml` holds datasheet fixes on top of NetBox data, each with its source. Changes to media or
  speed are flagged in the app. Examples:
  - Netgate 8200 and 4100 WAN1/WAN2 are RJ-45/SFP combo ports, but NetBox lists them as SFP.
  - The TP-Link ER7206 has 6 ports, but NetBox lists 5.
- `topology/kit-default.yaml` gives each device its model and maps each VM NIC to a real port with a role badge.
  Catalog tab changes go to `$NB_STATE_DIR/topology.yaml` (/var/lib/netbuilder/topology.yaml). **Proxmox is never changed** by the Catalog tab.
- If a model has fewer ports than the VM has NICs, the extra NICs are drawn in a dashed "lab-only" strip.
  Per-device port overrides can change a port's media, speed, label or PoE, or add and remove ports.
- The app flags:
  - catalog corrections
  - differences from the old kit drawing
  - cables whose two ends don't match, for example a copper port cabled to an SFP+ cage, or a 2.5G port on a 1G switch port

## Terminal (v2 phase 1)

- **Where:** the bar at the bottom of every tab opens a drawer. The ⤢ button, or the Terminal tab, gives the full-size
  view with the allowed targets, recordings and the audit log. xterm.js 6.0.0 is vendored in web-static/vendor (MIT).
- **SSH** goes to the lab devices on the SETUP net (labjump 172.31.254.0/24) only:
  - pf-main, pf-backup, pf-home
  - mt-bng
  - vyos
  - subsim
  - admin

  It uses asyncssh. The lab key `/var/lib/isp-lab/isp-lab_rsa` is handed to the service by systemd
  `LoadCredential=lab-ssh-key`, so the key file stays root-only and never reaches the browser. If the key is refused, the
  terminal asks for a password. The password is not echoed, stored, logged or recorded. Host keys are trusted on first
  use (`/var/lib/netbuilder/ssh-known-hosts.json`). If a key changes later, the session is refused.
- **Root consoles** go through one wrapper, `/usr/local/sbin/netbuilder-console`:
  - `qm <vmid>` runs `qm terminal <vmid> -iface serial0`. Leave it with Ctrl+O.
  - `pct <vmid>` runs `pct enter <vmid>`.

  The wrapper accepts exactly 2 arguments, VMID 9000-9799 only, and guests named lab-* only. For qm, the VM also needs
  `serial0: socket`. Sudoers allows only `netbuilder-console qm *` and `netbuilder-console pct *`. Anything else exits with code 2.
- **Audit:**
  - Every session open and close goes to the audit log: user, target, duration and bytes.
  - Terminal output, not keystrokes, is recorded as asciicast in /var/lib/netbuilder/sessions (0600). You can view it in the Terminal tab.
  - At most 8 sessions run at once.

## Command center (v2 phase 2)

- Live updates over Server-Sent Events (/api/cc/stream) every few seconds:
  - Proxmox guest status, CPU and RAM
  - NIC link state (link_down)
  - ping to each device's SETUP address
  - per-cable in/out rate, from the host's tap<vmid>i<n> / veth<vmid>i<n> counters, which are world-readable and need no new rights
- Host capacity for the AMD Ryzen 7 H255 (8 cores / 16 threads, 64 GB):
  - warn when running guests commit 80% of RAM
  - stop if a change would leave less than 4 GB free
  - warn above 48 vCPUs (3 per thread)
- An event feed shows guest state changes, plug and unplug, bridge moves, ping lost or back, logins, terminal sessions and quick actions.

## Quick actions (v2 phase 4)

Each button opens a confirm panel. Nothing is sent until you press the button on that panel. Every POST needs the session cookie and the `X-NB-CSRF` header. Only lab guests (VMID 9000–9799 and a name starting with `lab-`) and the lab SSH allowlist can be selected.

1. **Reboot guest** — start, stop, reboot or shutdown. The panel shows the guest, the action, the `qm`/`pct` command and the Proxmox API call (`POST /api2/json/nodes/<node>/qemu|lxc/<vmid>/status/<action>`). In live mode this needs `VM.PowerMgmt`. The installer grants that only when you run `NB_POWER=1 bash ./scripts/20-netbuilder.sh`. If power is off, the panel explains that command and does not call Proxmox. `NB_MODE=mock` performs the same actions on the mock inventory with no token. Every action is written to the audit log and to the Command Center event feed.
2. **Shut / no-shut a port** — pick a lab guest and one NIC whose bridge is a lab bridge. `vmbr*` and any other non-lab bridge are refused. Shut sets `link_down=1`, no-shut sets `link_down=0`. The panel shows before and after, the exact `qm set` / `pct set` command, the API call and the undo command. Apply sends the config digest, so a NIC that changed since the preview is refused. The change is appended to `/var/log/netbuilder-actions.log` (`NB_ACTION_LOG`) and can be undone from the Log tab. `NB_ALLOW_EDIT=0` blocks the apply.
3. **Run a command on many devices** — pick one or more of `pf-main`, `pf-backup`, `pf-home`, `mt-bng`, `vyos`, `subsim`, `admin`. The command runs concurrently over asyncssh with the systemd-loaded lab key (`LoadCredential=lab-ssh-key`), with a per-device timeout (1–60 s, default 15). The panel shows each device's exit code, stdout and stderr. In mock mode the output is simulated and no socket is opened. The audit log records the command and the exit codes, not the output. A command that mentions `/var/lib/isp-lab/secrets.env`, the API token or a private key is refused, and secret-looking assignments in the output are replaced with `<hidden>`.
4. **Push config with diff and rollback** — pick a lab device, paste a snippet or load a builtin preset or a staged plan/scenario whose steps name that guest. Preview shows a unified diff. Apply writes the previous text to `$NB_STATE_DIR/config-backups/<device>-YYYYmmdd-HHMMSS.conf` and then stores the new text under `$NB_STATE_DIR/device-config/`. **Rollback** opens its own diff and confirm step, then restores that snapshot (and keeps a backup of what it replaced). Mock mode saves the snapshot only. Live mode also uploads `netbuilder-staged.conf` to the device; VyOS `set`/`delete` lines and RouterOS `/` lines are applied, and anything else stays a file (pfSense is not loaded into `config.xml`). The audit log records the device, the backup name and the byte count, not the config text.

## Why a host service and not a CT

The health checks need the host: pct exec, the lab SSH key in /var/lib/isp-lab, and failover-test.sh. The Proxmox API is local too.
A CT would need root SSH back into the host, which is worse. So the app runs as a systemd service (netbuilder.service):

- User netbuilder (no shell), listening on 127.0.0.1:8090 only. It is not reachable from the LAN without the SSH tunnel.
- Debian packages only: python3-fastapi, python3-uvicorn, python3-yaml, python3-websockets, python3-asyncssh. No pip and no build step. The frontend is static files with Cytoscape and xterm.js vendored.
- Proxmox API token netbuilder@pve!app. The secret is in /etc/netbuilder/pve-token (root, 0600) and is passed to the service by systemd LoadCredential.
- Health checks run through ONE root wrapper, /usr/local/sbin/netbuilder-check, which sudoers allows with 5 fixed names only.
  The wrapper runs the kit's own commands and hides anything that looks like a password, secret or token.
- Root consoles (v2) run through a second fixed wrapper, /usr/local/sbin/netbuilder-console (see Terminal).

## API token permissions (least privilege)

| Role | Privileges | Granted on |
|---|---|---|
| NetBuilderAudit | VM.Audit | /vms/<id> of each lab guest (no propagation) |
| NetBuilderCable | VM.Config.Network (+ VM.PowerMgmt only with NB_POWER=1) | the same lab guests; not granted when NB_ALLOW_EDIT=0 |
| NetBuilderBridge | SDN.Use | /sdn/zones/localnetwork/<lab bridge> for the 17 lab bridges, never vmbr0 |

Not granted: Sys.*, Datastore.*, VM.Allocate, VM.Console, VM.PowerMgmt (unless `NB_POWER=1`), and anything on non-lab guests.
`NB_POWER=1` adds VM.PowerMgmt to NetBuilderCable so Command Center can start, stop, reboot and shutdown lab guests. It is off by default.

## Cabinet (Cables page)

Cables opens on Cabinet. It is a dressed elevation of two 12U racks: steel rails, 24-port patch panels, brush covers, and the vertical managers. Front, Rear, Left manager, and Right manager are the four sides. U1 is the bottom. ISP routers (Huawei HG8145X6-10) and every end-user device stay outside. Their cables enter through a brush and land on a patch panel. A short patch cord inside the rack continues to the firewall or switch. Click "Lab and physical steps" for both wordings.

## Cable edits

**Router and firewall faceplates** (added 10 Dec 2026, All equipment and the per-group views): lab-mt-bng (MikroTik RB5009-style: ether1-ether8 + SFP+),
lab-pf-main and lab-pf-backup (Netgate 8200-style: WAN1-WAN5 for ISP1-5, SYNC1/SYNC2, SFP1/SFP2 trunk to SW-A/SW-B, SETUP),
lab-pf-home (Netgate 4100-style) and lab-vyos-er7206 (TP-Link ER7206-style: SFP WAN, WAN, WAN/LAN1-4) are drawn as hardware faceplates.
Each VM NIC is mapped to one faceplate port (the VM netN is printed under the port), with a role badge (ISP1-5, WAN1/2, UPLINK, SYNC, TRUNK, LAN, OLT, CCTV, MGMT, SETUP).
Unused hardware ports are shown empty. Port colours follow the switches (up / unplugged / guest off / mismatch). Cables end on the faceplate port of the mapped NIC.
Clicking a faceplate port opens the port details with a line "Faceplate port X = VM NIC netN", and the planner button there still works. Edit mode is unchanged (drag the cable end at the switch).
The ISP modems (labisp1-5) and the OLT (labpon, labolt) were already switch-style faceplates.

**Show > All equipment** (added 10 Dec 2026) draws every switch/bridge faceplate, every VM/CT and every cable at once, in tiers:
internet, ISP modems, edge pfSense HA + SYNC cables, core (SW-A, SW-B, Proxmox vmbr0 + services), routers (MikroTik, home pfSense, VyOS),
distribution/home switches + OLT, then subscribers and clients. Rows are left-aligned and, the first time you pick it, the view zooms so its whole width fits the screen (on a phone about 0.25-0.3);
use the -/+ buttons to zoom, and scroll. Port click, port details and edit mode work as in the per-group views. The older options
(All switches, Core: SW-A/SW-B/vmbr0, one switch) are unchanged, and Core stays the default. SETUP net (labjump) appears only with the SETUP checkbox.

Edit mode is off by default. To change a cable, drag its round end at the switch to another port, or click a cable and pick Unplug or Plug.
Nothing happens until you press Apply in the confirm panel. The panel shows:

- the exact command, for example: qm set 9021 --net7 'virtio=...,bridge=labswa,link_down=1,...'
- the API call it makes
- before and after
- a plain explanation of the effect
- the undo command

Applying uses the Proxmox API with the config digest, so a config that changed in between is refused.
Each change is logged to /var/log/netbuilder-actions.log and can be undone from the Log tab. Undo refuses if someone changed that NIC since.

## Planned vs live

Every port shows these fields: interface name in the guest, MAC, bridge, VLAN tag/trunks, link, IP/prefix, gateway, DNS, DHCP, MTU, role and cable.
Each value is either planned (from the kit: lab.conf, scripts, configs, the design cable list) or live (from Proxmox now).
A difference is highlighted as MISMATCH. Device-side values, such as the addresses inside pfSense, VyOS or RouterOS, come in part 2.

## Planner, simulator, QoS, scenarios (all read-only)

- **Port planner.** Checks a change before you make it: subnet overlap, IP in use, gateway outside the subnet, VLAN not carried on the path (OVS trunks, lagg, ISL, bond0), missing route, firewall rule or NAT, and known design gaps.
  It then writes ordered steps, each with its method per device: qm/pct set, the pfSense GUI path or the kit csv + apply-rules.php, VyOS set, RouterOS. Each step has a why, plus verify and rollback.
  A plan can be saved as scenario YAML (in /var/lib/netbuilder/plans).
- **Plug in a device.** Pick a switch port and a device type. It shows:
  - what the device gets: VLAN, DHCP/IP, gateway, DNS, 802.1X
  - an access matrix: what it reaches, what is blocked, and who reaches it, with the rule path per row
  - egress ISP and NAT, limits and risks
  - what-ifs: move it to another VLAN or make the port a trunk, with the planner's steps
- **QoS.** Shows what the kit has today: pfSense limiters, shapers and gateway groups, MikroTik queues and profiles, RADIUS rate limits, isp-sim tc, VyOS. It also shows optimizer hints with a why, and the bufferbloat grade.
  The grade is approximate: A+ <5 ms added latency, A <30, B <60, C <200, D <400, else F.
  - Lab test: bash ./netbuilder/tools/bufferbloat-test.sh 9750 5 20. It needs ISP_SHAPE=1 and iperf3.
  - The real A+ has to be measured on the real ISP line.
- **Scenarios** (netbuilder/scenarios/*.yaml, format in scenarios/FORMAT.md):
  - captive-portal Wi-Fi with limiter
  - RADIUS speed plans
  - FQ-CoDel bufferbloat fix
  - MikroTik CAKE
  - DSCP classes
  - per-zone fair share
  - policy routing by class
  - measurement plan
  - congestion simulation
  - LibreQoS inline (VM 9034)
  - LibreNMS (CT 9632)

  LibreNMS and the LibreQoS inline bridge are installed by the kit, not by this web app:
  `bash ./scripts/all-in-one.sh librenms` and `bash ./scripts/all-in-one.sh libreqos`
  (`libreqos off` puts the direct cable back). The dashboard tile stays "not installed" until that guest exists. The note under the tile comes from the API (`/api/links`), which reads the live guest list and, for LibreQoS, whether MikroTik ether1 is on labqos.

## Developing without Proxmox (mock mode)

    python3 netbuilder/tools/make-mock.py                     # regenerate netbuilder/mock from the kit
    printf 'devpassword123\n' | python3 netbuilder/tools/nb-passwd.py --file /tmp/nbdev/auth.json --stdin
    NB_MODE=mock NB_STATE_DIR=/tmp/nbdev python3 -m uvicorn app:app --app-dir netbuilder/backend --port 8090
    python3 -m unittest discover -s netbuilder/tests           # 110 tests (HTTP ones need fastapi + httpx, SSH ones asyncssh)

In mock mode, the terminal runs `tools/mock-console.py`, a fake shell, instead of SSH or the wrapper. The command center uses synthetic counters, and the four Quick Actions run against the mock inventory (power, link_down, simulated command output, and config snapshots under `$NB_STATE_DIR/config-backups`).

The mock includes a stopped lab-cloudflared and a hand-moved lab-iot on VLAN 45, which shows as a MISMATCH.
It also includes two non-lab guests (VM 100, CT 101 on vmbr0) that must stay hidden.

## Kit findings the app reports

- **Fixed 10 Dec 2026:** edge rules H2/H3 used 10.40.0.0/22 and 10.44.0.0/22. A /22 varies the third octet, so those only covered
  10.40.0-3.x and 10.44.0-3.x and home VLANs 42, 43, 45 and 46 fell to the edge default deny. H2/H3 now use the alias
  **HOME_NETS** = 10.40.0.0/24, 10.42.0.0/24, 10.43.0.0/24, 10.44.0.0/24, 10.45.0.0/24, 10.46.0.0/24 (plus the home pfSense
  uplink 10.41.0.4). Apply it to an already-configured edge with the all-in-one.sh rules mode (see README).
- S11b allows ICMP from the panel (10.60.0.40) to any, above S10, so the panel can ping every internal network.
- IP_LIBRENMS 10.60.0.32 and rule S2 exist. CT 9632 is not in the default SERVICES list; `all-in-one.sh librenms` creates it. S2 also passes SNMP to the edge units 10.60.0.2 and 10.60.0.3.
