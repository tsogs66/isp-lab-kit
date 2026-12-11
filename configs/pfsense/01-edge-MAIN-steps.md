# pfSense MAIN (VM 9021, lab-pf-main) - step list

pfSense settings live in one big `config.xml` that changes between versions, so the kit gives you
exact **step lists** instead of an XML file. Every value is the production value from the design.
After MAIN is done, save `Diagnostics > Backup & Restore > Download configuration` as your lab golden copy.

## Interface map (lab NIC -> production port)

| pfSense NIC | MAC | Lab bridge | Production port | Name in pfSense |
|---|---|---|---|---|
| vtnet0 | 02:1A:90:21:00:00 | labisp1 | LAN1 (C01, ISP1 modem LAN1) | ISP1 |
| vtnet1 | 02:1A:90:21:00:01 | labisp2 | LAN2 | ISP2 |
| vtnet2 | 02:1A:90:21:00:02 | labisp3 | LAN3 | ISP3 |
| vtnet3 | 02:1A:90:21:00:03 | labisp4 | LAN4 | ISP4 |
| vtnet4 | 02:1A:90:21:00:04 | labisp5 | LAN5 | ISP5 |
| vtnet5 + vtnet6 | ...:05 / ...:06 | labsync1 / labsync2 | LAN6 + LAN7 | lagg1 -> SYNC |
| vtnet7 | ...:07 | labswa trunk 21,41,51,52,60,99 | SFP1 -> SW-A P25 (C13) | lagg0 member (primary) |
| vtnet8 | ...:08 | labswb trunk 21,41,51,52,60,99 | SFP2 -> SW-B P25 (C14) | lagg0 member |
| vtnet9 | ...:09 | labjump | (none) LAB ONLY setup port | SETUP |

BACKUP (9022) uses the same order with MACs 02:1A:90:22:00:0X.

## A. Install (console: Proxmox > 9021 > Console)
1. Start the VM. The Netgate Installer boots. Choose to install **pfSense CE** (no subscription needed for CE - verify the menu wording on your installer version).
2. When it asks for the network for the download, choose **vtnet0, DHCP**. ISP1's simulator gives 192.168.11.100-200 with internet.
3. Disk: ZFS or UFS on the single 16 GB disk (production uses mirrored disks). Reboot, remove the ISO: `qm set 9021 --ide2 none`.

## B. Console assignment
4. Menu `1) Assign Interfaces`: VLANs now? **n**. WAN = **vtnet0**, LAN = **vtnet9**, no OPT for now.
5. Menu `2) Set interface IP`: LAN -> `172.31.254.2/24`, no gateway, no DHCP, HTTPS GUI = yes.
6. From your PC: `ssh -L 8443:172.31.254.2:443 root@<proxmox-ip>` and open `https://localhost:8443` (admin / pfsense). Change the password at once.

## C. Wizard and basics
7. Wizard: hostname `pf-main`, domain `lab.local`, DNS 1.1.1.1 + 9.9.9.9, time zone Asia/Manila.
   WAN: Static `192.168.11.3/24`, upstream gateway `192.168.11.1`. **Uncheck** "Block RFC1918 private networks" and "Block bogon networks" (ISP modems in router mode use 192.168.x).
8. Rename: Interfaces > WAN -> description **ISP1**; Interfaces > LAN -> description **SETUP**.
9. System > Advanced > Networking: tick **Disable hardware checksum offload** (needed with virtio NICs), save, reboot.
10. System > Advanced > Miscellaneous: tick **Use sticky connections**. Under Gateway Monitoring set **State Killing on Gateway Failure** to "Kill states for all gateways which are down" (without it, flows stay on a dead ISP until it returns; failover tests isp*_down fail at about 60 s). (config key <system><gw_down_kill_states>down; the value "down" is this option, "none" and "all" are the other two.) This page does not sync: set it on BACKUP too. bash ./scripts/all-in-one.sh does both units over SSH.

## D. Interfaces
11. Interfaces > Assignments: add vtnet1-vtnet4, enable each as **ISP2..ISP5**: static `192.168.12.3/24` ... `192.168.15.3/24`, gateway = the modem `.1` (create gateway ISP2_GW ... ISP5_GW). Uncheck the two Block options on each.
12. Interfaces > LAGGs > Add: members **vtnet5, vtnet6**, protocol **FAILOVER** (production: LACP on LAN6+LAN7 - a Linux bridge cannot pass LACP). Assign `lagg1` -> description **SYNC**, static `10.100.0.1/29`.
13. Interfaces > LAGGs > Add: members **vtnet7, vtnet8**, protocol **FAILOVER** (vtnet7 first = master). This is `lagg0` = SFP1/SFP2.
14. Interfaces > VLANs on parent `lagg0`: tags **21, 41, 51, 52, 60, 99**. Assign and enable:

| VLAN | Description | IPv4 (MAIN) | IPv4 (BACKUP) | CARP VIP | VHID |
|---|---|---|---|---|---|
| lagg0.21 | TR_MT | 10.21.0.2/29 | 10.21.0.3/29 | 10.21.0.1 | 21 |
| lagg0.41 | TR_HOME | 10.41.0.2/29 | 10.41.0.3/29 | 10.41.0.1 | 41 |
| lagg0.51 | TR_LAB1 | 10.51.0.2/29 | 10.51.0.3/29 | 10.51.0.1 | 51 |
| lagg0.52 | TR_LAB2 | 10.52.0.2/29 | 10.52.0.3/29 | 10.52.0.1 | 52 |
| lagg0.60 | SERVICES | 10.60.0.2/24 | 10.60.0.3/24 | 10.60.0.1 | 60 |
| lagg0.99 | MGMT | 10.99.0.2/24 | 10.99.0.3/24 | 10.99.0.1 | 99 |
| vtnet0-4 | ISP1-ISP5 | 192.168.1X.3/24 | 192.168.1X.4/24 | 192.168.1X.2 | 11-15 |

## E. Gateways (System > Routing > Gateways)
15. Edit ISP1_GW..ISP5_GW: **Monitor IP** and **Weight** exactly:

| Gateway | Gateway IP | Monitor IP | Weight |
|---|---|---|---|
| ISP1_GW | 192.168.11.1 | 1.1.1.1 | 5 |
| ISP2_GW | 192.168.12.1 | 8.8.8.8 | 3 |
| ISP3_GW | 192.168.13.1 | 9.9.9.9 | 2 |
| ISP4_GW | 192.168.14.1 | 1.0.0.1 | 1 |
| ISP5_GW | 192.168.15.1 | 8.8.4.4 | 1 |

16. Add gateways (no default): **TR_MT_GW** 10.21.0.4 on TR_MT, **TR_HOME_GW** 10.41.0.4 on TR_HOME, **TR_LAB1_GW** 10.51.0.4 on TR_LAB1, **TR_LAB2_GW** 10.52.0.4 on TR_LAB2.
17. Gateway Groups (trigger: **Member down** first; try "Packet loss or high latency" later):
    - **GW_SUBS**: ISP1 tier 1, ISP2 tier 1, ISP3 tier 1, ISP4 tier 2, ISP5 tier 2
    - **GW_HOME**: ISP4 tier 1, ISP1/2/3/5 tier 2
    - **GW_LAB**: ISP5 tier 1, ISP1/2/3/4 tier 2
18. System > Routing > Gateways: Default gateway IPv4 = **GW_HOME** (firewall's own traffic, VLAN 60 and 99 follow it).
19. Faster failover for testing (optional, do it after the first test run so you can compare): each ISP gateway > Advanced: Probe interval 500 ms, Loss interval 2000 ms, **Time period 10000 ms**, Alert interval 1000 ms. Record before/after in the test report.

## F. Static routes (System > Routing > Static Routes) - from ipplan.py
| Network | Gateway |
|---|---|
| 100.64.0.0/17 | TR_MT_GW (10.21.0.4) |
| 100.64.128.0/18 | TR_MT_GW |
| 10.22.0.0/29 | TR_MT_GW |
| 10.23.0.0/20 | TR_MT_GW |
| 10.24.0.0/29 | TR_MT_GW (test bench switch management, production only) |
| 10.40.0.0/24, 10.42.0.0/24, 10.43.0.0/24, 10.44.0.0/24, 10.45.0.0/24, 10.46.0.0/24 | TR_HOME_GW (10.41.0.4) |
| 10.50.0.0/24, 10.55.0.0/24 | TR_LAB1_GW (10.51.0.4) - see the known gap test `lab_wan1_down` |

## G. Virtual IPs (Firewall > Virtual IPs) - CARP
20. One CARP VIP per row of the table in step 14. Same **password** on both units (lab: `CARP_PASS` in /var/lib/isp-lab/secrets.env), **VHID = VLAN number** (11-15 for the ISPs), base 1, **skew 0** on MAIN.

## H. Outbound NAT (Firewall > NAT > Outbound -> Hybrid)
21. For each ISP1..ISP5 add a mapping: Interface ISPn, Source **10.0.0.0/8** -> Translation address **the ISPn CARP VIP** (192.168.1n.2). Repeat with Source **100.64.0.0/10**. Then disable the automatic rules for these sources if any were created (Manual mode is also fine). NAT to the VIP is what lets sessions survive a MAIN->BACKUP failover.
    Never NAT between internal networks (no rule with an internal interface).

## I. Aliases (Firewall > Aliases) - copy from `aliases.txt`

> **Fast path for I and J: `apply-rules.php`.** It creates all aliases (plus the `DNS_NTP` port alias and helper aliases such as `S2_SRC`, `S4_PORTS`) and all 46 firewall rules (43 CSV rows; TCP/ICMP rows and H4 split into two) in one go. Do sections D-H first (interfaces, gateways incl. `GW_HOME/GW_SUBS/GW_LAB`, CARP, NAT), then:
> 1. Windows: Download `apply-rules.php` from `configs/pfsense/`. In the pfSense GUI open **Diagnostics > Command Prompt**, under *Upload File* choose it and click **Upload** (it lands in `/tmp/apply-rules.php`).
> 2. In *Execute Shell Command* run `php /tmp/apply-rules.php` - a **dry run**: it prints the interface mapping, aliases, rules it would remove and the rules it would add, then "Validation: ... OK". Nothing is written.
> 3. If the plan looks right, run `php /tmp/apply-rules.php apply`. Before saving it serializes the new config with pfSense's own XML code and parses it back; if that fails it stops and writes nothing. Then it saves (old version stays in Diagnostics > Backup & Restore > Config History) and reloads the filter. `apply dns` also creates the DNS Resolver access list `LAB_INTERNAL` and turns on forwarding mode (section K); if you already made the list by hand it is left as it is, and forwarding mode is still turned on.
> 4. Take a snapshot: `qm snapshot 9021 rules`. Check Firewall > Rules per tab.
>
> It matches interfaces by their description (SERVICES, TR_MT, TR_HOME, TR_LAB1, TR_LAB2, MGMT, SYNC) and aborts before changing anything if one is missing. It is safe to run again: it removes its own `[KIT ...]` rules and re-adds them, and it removes hand-typed duplicates of Y1 and G1-G3 only when interface and description match exactly. Other rules, the ISP/WAN and SETUP rules are never touched. Regenerate after editing the CSV: `python3 tools/make-pfsense-php.py`. Tested only against a mock that uses pfSense's real XML code and a real MAIN export (`python3 tools/pfsense-mock/run-tests.py`), not on a live pfSense.
>
> **Offline alternative (no shell on pfSense):** export MAIN's config (Diagnostics > Backup & Restore > Backup, area All), then on a PC run `python3 tools/make-pfsense-config.py main-config.xml --outdir out`. It writes `pf-main-with-rules.xml` (MAIN + aliases + rules; restore it on MAIN with Backup & Restore > Restore, area All) and `pf-backup.xml` (the same config converted for BACKUP: hostname pf-backup, ISP/SETUP/SYNC/VLAN addresses .4/.3/10.100.0.2, CARP skew 100, pfsync peer 10.100.0.1, XMLRPC sync empty), plus `CHANGES.txt` listing every changed value. Both files re-parse byte-for-byte with pfSense's own XML code. Restoring a file replaces the whole config of that unit (including the admin password and the IPs).

## J. Firewall rules - copy from `firewall-rules.csv` (top to bottom per interface)
(Skip the manual steps below if you used `apply-rules.php`.)
22. Rules with a gateway column use **Advanced > Gateway**. Put the "pass to PRIVATE_NETS (default gateway)" line ABOVE any policy-routing line on the same interface, otherwise internal traffic is sent to an ISP.
23. Rule M10 above M8 (captive helper). S12 and S11b above S10 (S11b sits right after S12).
    - S7 (panel 10.60.0.40 to 10.99.0.2/.3:443) is **disabled** by default. Enable it only if you install a pfSense REST API package. With S7 enabled, the "must FAIL: Proxmox/MGMT 10.99.0.2:443" line in `configs/isp-panel/test-paths.sh` is expected to fail.

> **H2/H3 fix (10 Dec 2026).** H2 and H3 used the sources `10.40.0.0/22, 10.44.0.0/22, 10.41.0.4`. A /22 changes the third octet, so those two blocks only cover 10.40.0-3.x and 10.44.0-3.x, and home VLANs 42, 43, 45 and 46 fell through to the edge default deny. Both rules now use the source **`HOME_NETS, 10.41.0.4`**. The new alias `HOME_NETS` (Network) lists exactly the home VLAN subnets: `10.40.0.0/24 10.42.0.0/24 10.43.0.0/24 10.44.0.0/24 10.45.0.0/24 10.46.0.0/24` (VLANs 40, 42, 43, 44, 45, 46). `apply-rules.php` creates `HOME_NETS` and updates the helper aliases `H2_SRC` / `H3_SRC` to `HOME_NETS 10.41.0.4/32`. VLAN 46 still gets no internet because H8 (above H3) blocks it.
> **Edge already configured?** On the Proxmox host: `bash ./scripts/all-in-one.sh rules`. It backs up the MAIN and BACKUP `config.xml`, does a dry run, applies `apply-rules.php` on MAIN only if something differs, then pushes to BACKUP with XMLRPC sync and checks both units. By hand: Firewall > Aliases > add `HOME_NETS` (Network) with the six /24s, then Firewall > Aliases > `H2_SRC` and `H3_SRC`: replace `10.40.0.0/22` and `10.44.0.0/22` with `HOME_NETS`, keep `10.41.0.4`, Save, Apply Changes.

## K. DNS Resolver
24. Services > DNS Resolver: listen on all; Access Lists > add `LAB_INTERNAL` Allow: 10.0.0.0/8, 100.64.0.0/10 (networks behind static routes are not in the automatic list).
    Also tick **Enable Forwarding Mode** (DNS Query Forwarding), Save, Apply Changes. In the lab, Unbound in full-recursion mode
    answered SERVFAIL for every name (even `drill @127.0.0.1 google.com` on MAIN), while 1.1.1.1 and 9.9.9.9 answered fine.
    Forwarding sends the queries to the System > General Setup DNS servers (wizard step 7: 1.1.1.1 + 9.9.9.9). Leave DNSSEC as it is.
    `php /tmp/apply-rules.php apply dns` does both: the access list and forwarding mode (it prints "unchanged" if already set).
    Do the same on BACKUP if XMLRPC did not copy it (Services > DNS Resolver on BACKUP, `127.0.0.1:8444`).

## L. High availability (System > High Avail. Sync)
25. Synchronize states: on, interface **SYNC**, pfsync peer **10.100.0.2**.
26. Config sync (XMLRPC): sync to **10.100.0.2**, user admin + BACKUP's admin password, tick: users, auth servers, certificates, rules, schedules, aliases, NAT, DHCP, Virtual IPs, static routes/gateways, DNS resolver.
27. SYNC rules: Firewall > Rules > SYNC: pass any from SYNC subnets to any (pfsync + XMLRPC 443).

## M. Checks (same as the production guide)
- Status > CARP: all VIPs MASTER on MAIN, BACKUP on BACKUP
- Status > Gateways: ISP1-ISP5 Online
- From lab-admin: `pct exec 9799 -- ping -c3 1.1.1.1` and `traceroute -n 208.67.222.222` -> 2nd hop **192.168.14.1** (ISP4 = GW_HOME)
- Persistent CARP maintenance mode on MAIN: BACKUP becomes MASTER and a ping from lab-home-pc loses <= 5 packets at 0.2 s.
