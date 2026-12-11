# Lab test checklist

Tick each line. "From X" = `pct exec <CT> -- <command>` on the Proxmox host (or `ssh` for the subsim/MikroTik).
Record the result next to it; the same checks are in the production build guide, so the lab results become your baseline.

## A. Edge pair (pfSense MAIN 9021 / BACKUP 9022)
- [ ] Status > CARP: MAIN = MASTER for VHID 11-15, 21, 41, 51, 52, 60, 99; BACKUP = BACKUP for all
- [ ] Status > Gateways: ISP1-ISP5 online on both units, monitor IPs 1.1.1.1 / 8.8.8.8 / 9.9.9.9 / 1.0.0.1 / 8.8.4.4
- [ ] Gateway groups: GW_SUBS (ISP1-3 tier 1, 5/3/2), GW_HOME (ISP4 tier 1), GW_LAB (ISP5 tier 1)
- [ ] Status > Interfaces: lagg0 active port vtnet7 (SFP1), lagg1 (SYNC) up
- [ ] Diagnostics > States on BACKUP shows states from MAIN (pfsync works)
- [ ] XMLRPC: change an alias description on MAIN, it appears on BACKUP
- [ ] From lab-admin (9799): `ping -c3 1.1.1.1` and `traceroute -n 208.67.222.222` -> hop 2 = 192.168.14.1 (ISP4, GW_HOME)
- [ ] CARP maintenance mode on MAIN: home-pc ping (0.2 s) loses <= 25 packets (5 s); leave maintenance: MAIN is MASTER again

## B. MikroTik BNG (9031)
- [ ] `/interface bonding monitor bond-up once`: active-ports ether1
- [ ] `/ping 10.22.0.2 count=3` (OLT stub) replies
- [ ] `/ping 1.1.1.1 src-address=100.64.128.1 count=10` -> 10/10 (subscriber-side internet through the edge). Not a plain `ping 1.1.1.1`: the MikroTik's own 10.21.0.4 is not allowed to the internet by TR_MT, and pinging 10.21.0.1 is blocked, both by design
- [ ] `:put [:resolve google.com server=10.21.0.1]` -> an IP address
- [ ] Unplug C19 (`qm set 9031 --net0 ...,link_down=1` or failover-test `swa_down`): bond moves to ether2, ping continues
- [ ] `/ip service print`: api 8728 and api-ssl 8729 limited to 10.60.0.40; ssh to 10.60.0.0/24, 10.99.0.0/24 (+ lab jump)
- [ ] `/user print`: ispanel in group panel-api
- [ ] From isp-panel (9640): `/opt/panel/test-paths.sh` -> rows 1, 1b, 2, 8, 8b, 10, 17 PASS and the MGMT row PASS (blocked)
- [ ] SERVICES rule S7 is disabled (the MGMT row expects 10.99.0.2:443 to be blocked). Enable S7 only with a pfSense REST API package; then the MGMT row is expected to FAIL

## C. Subscribers (subsim 9033)
- [ ] Linux PPPoE: `ip -4 addr show ppp0` = 100.64.x.x; `ping -I $(cat /run/lab-ppp.ip) 208.67.222.222` works
- [ ] MikroTik `/ppp active print` shows linuxsub1@lab; FreeRADIUS accounting logs it (`/var/log/freeradius/radacct/10.21.0.4/`)
- [ ] BNG Blaster PPPoE: `sudo bng status` -> sessions-established = BNG_PPPOE_SESSIONS (start with 200)
- [ ] BNG Blaster IPoE: `sudo bng stop; sudo bng start ipoe` -> established = BNG_IPOE_SESSIONS; leases on dhcp-ipoe
- [ ] RADIUS CoA: from FreeRADIUS CT `echo 'User-Name=sub1@lab' | radclient -x 10.21.0.4:3799 disconnect <RADIUS_SECRET>` -> session dropped and re-dialled
- [ ] Locked subscriber: set the pppd user to locked1@lab, reconnect: `curl http://10.60.0.40:9080` works, `curl https://1.1.1.1` is blocked, `curl https://api.paymongo.com` works (walled garden)
- [ ] Subscriber isolation: from ppp0, `ping 10.40.0.1`, `ping 10.99.0.10`, `ping 10.60.0.36` all fail (M8)
- [ ] Traceroute from ppp0 shows 100.64.0.1 -> 10.21.0.1 -> 192.168.11/12/13.1 (GW_SUBS)

## D. ONTs / GenieACS (VLAN 23)
- [ ] `sudo cpe-sim start 5`: each cpe gets 10.23.x.x (MikroTik `/ip dhcp-server lease print where server=dhcp-onu`)
- [ ] GenieACS UI Devices: 5 x HG8145X6-10, last inform < 5 min
- [ ] From a cpe namespace: `sudo ip netns exec cpe1 ping -c2 8.8.8.8` FAILS (ONU-MGMT has no internet, M7 + MikroTik drop)
- [ ] `sudo ip netns exec cpe1 curl -m3 http://10.60.0.40` FAILS (only 7547/7567 to .41)
- [ ] NBI: from isp-panel `curl http://10.60.0.41:7557/devices/?projection=_id` works; from lab-admin it FAILS (bound + nft)
- [ ] (Optional) Connection request: GenieACS "Refresh" on a device -> `cpe-sim status` log shows "got connection request"

## E. Home (pf-home 9041)
- [ ] home-pc gets 10.40.0.1xx; traceroute: 10.40.0.1 -> 10.41.0.1 -> 192.168.14.1
- [ ] iot gets 10.44.x, guest 10.45.x, camera 10.42.x, lab-ot (9746) 10.46.x
- [ ] From iot and guest: `ping 10.40.0.1`, `ping 10.43.0.2`, `nmap -Pn -p 22,8006 10.99.0.10` -> no reply / filtered; internet works
- [ ] From home-pc: `nmap -Pn -p 22,8006 10.99.0.10 10.60.0.0/24` -> filtered (servers only through the tunnel)
- [ ] From camera: `curl -m4 https://1.1.1.1` FAILS (CCTV: NTP only)
- [ ] From lab-ot: `ping -c2 10.46.0.1` works; `curl -m4 https://1.1.1.1`, `ping -c2 10.40.0.1` and `curl -m4 http://10.60.0.40` FAIL (automation: no internet, no internal)
- [ ] Edge log shows H8 hits for 10.46.x to the internet, and home pfSense AUTOMATION block hits
- [ ] From iot: `nc -vz -w3 10.60.0.40 80` FAILS (only 10.60.0.50 on 8123/1883/8883 is allowed by H5; no HA in the lab, so that port just times out)
- [ ] Unplug C29 (`qm set 9041 --net0 ...,link_down=1`): home internet continues via LAN2

## F. Lab (VyOS 9051, lab-pc 9750)
- [ ] VLAN 55: `pct exec 9750 -- sh -c "ip link add link eth0 name eth0.55 type vlan id 55 && ip link set eth0.55 up && dhclient -v eth0.55"` gets 10.55.0.1xx (if the CT has no dhclient, install isc-dhcp-client or set 10.55.0.99/24 by hand); from lab-admin `ping 10.55.0.1` works (edge route 10.55.0.0/24 via 10.51.0.4, LAB_NETS rules). Remove it after: `ip link del eth0.55`
- [ ] lab-pc gets 10.50.0.1xx; `traceroute -n 208.67.222.222` -> hop 3 = 192.168.15.1 (ISP5)
- [ ] lab-pc reaches 10.60.0.40, 10.40.0.1, 10.99.0.2 (lab can reach every network)
- [ ] Unplug C31 (scenario lab_wan1_down): record what happens (known design gap, README section 8 item 1)

## G. Services and monitoring
- [ ] Smokeping shows the 5 ISP monitor IPs and the core targets
- [ ] Uptime Kuma: add monitors for 10.21.0.4, 10.22.0.2, 10.41.0.4, 10.51.0.4, genieacs :7547
- [ ] Quick tunnel: webhook POST reaches the placeholder (panel-stub.log); stop the tunnel afterwards

## H. Failover run
- [ ] `bash ./scripts/failover-test.sh --check` all ok
- [ ] The svc probe (panel CT 10.60.0.40 pings 208.67.222.222) needs SERVICES rule S11b (ICMP echo, gateway GW_HOME, right after S12, above S10)
- [ ] Full run, report saved: date ______ , PASS ___ / 13, FAIL ___ (list) ______
- [ ] Gateway monitoring tuned (MAIN step 19) and ISP scenarios re-run: before ___ s, after ___ s
