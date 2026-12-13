# Home pfSense (VM 9041, lab-pf-home) - step list

| NIC | MAC | Lab bridge | Production port | Use |
|---|---|---|---|---|
| vtnet0 | 02:1A:90:41:00:00 | labswa tag 41 | LAN1 -> SW-A P2 (C29) | lagg member (primary) |
| vtnet1 | 02:1A:90:41:00:01 | labswb tag 41 | LAN2 -> SW-B P2 (C30) | lagg member |
| vtnet2 | 02:1A:90:41:00:02 | labhome trunk 40,43,44,45,46 | LAN3 -> TL-SG2210MP P1 (C33) | VLANs 40/43/44/45/46 |
| vtnet3 | 02:1A:90:41:00:03 | labcctv | LAN4 -> Hikvision G1 (C34) | CCTV untagged 42 |
| vtnet4 | 02:1A:90:41:00:04 | labjump | none, LAB ONLY | SETUP 172.31.254.41 |

1. Install as MAIN step A (installer download: temporarily put vtnet0 on labisp4 with `qm set 9041 --net0 virtio=02:1A:90:41:00:00,bridge=labisp4,firewall=0`, install, then put it back with `qm set 9041 --net0 virtio=02:1A:90:41:00:00,bridge=labswa,tag=41,firewall=0`).
2. Console: WAN = vtnet3 for now (anything), LAN = vtnet4 -> `172.31.254.41/24`. GUI via `ssh -L 8445:172.31.254.41:443 root@<proxmox-ip>`.
3. Disable hardware checksum offload. Hostname `pf-home`.
4. LAGG `lagg0` = vtnet0 + vtnet1, protocol **FAILOVER**. Reassign **WAN = lagg0**, static **10.41.0.4/29**, gateway **10.41.0.1** (the edge CARP VIP). Uncheck Block private/bogon on WAN.
5. VLANs on vtnet2: 40 TRUSTED `10.40.0.1/24`, 43 POE_LAN `10.43.0.1/24`, 44 IOT `10.44.0.1/24`, 45 GUEST `10.45.0.1/24`, 46 AUTOMATION `10.46.0.1/24`. vtnet3 = CCTV `10.42.0.1/24`.
6. DHCP: 40 -> .100-.250, 42 -> .100-.250, 43 -> .100-.250, 44 -> .100-.250, 45 -> .100-.250 with lease 7200 s, 46 -> .100-.250. Production only: POE_LAN static mappings .11-.14 for the APs and DHCP option 138 = 10.60.0.51; AUTOMATION static mapping 10.46.0.10 for the ESP32.
7. **Outbound NAT = Disabled** (NAT only on the edge). The edge has static routes to 10.40-46 via 10.41.0.4.
8. Rules (top to bottom), mirroring the home security matrix:
   - Aliases first: PRIVATE_NETS, HA_IP 10.60.0.50, OMADA_IP 10.60.0.51, MON_IPS 10.60.0.32 10.60.0.38, HOME_WATCH 10.43.0.2 10.43.0.11-10.43.0.14 10.46.0.10, LAB_NETS 10.50.0.0/24 10.55.0.0/24.
   - TRUSTED: pass to IOT net; pass to CCTV NVR 10.42.0.10 TCP 80,443,554,8000 (viewing ports, verify for your NVR); pass TCP 8123 to HA_IP; block to PRIVATE_NETS; pass any (internet).
   - IOT: pass DNS/NTP to 10.44.0.1; pass TCP 8123,1883,8883 to HA_IP; block PRIVATE_NETS; pass any.
   - AUTOMATION: pass DNS/NTP to 10.46.0.1; pass TCP 1883,8883 to HA_IP (DISABLED until MQTT is used); block This Firewall; block any (no internet).
   - GUEST: pass DNS to 10.45.0.1; block PRIVATE_NETS; pass any. (Client isolation is on the AP, not testable here.)
   - CCTV: pass NTP UDP 123 to 10.42.0.1; block any (no internet).
   - POE_LAN: pass DNS/NTP to 10.43.0.1; pass UDP 29810 and TCP 29811-29817,8043,8044 to OMADA_IP; block This Firewall; block PRIVATE_NETS; then pass TCP 80,443 to any (updates). The block must be ABOVE the 80/443 pass (fixed 7 Dec 2026: the old order let APs reach internal web pages).
   - WAN (lagg0): W0 pass UDP 161 from 10.60.0.32 to this firewall (LibreNMS SNMP); W1 pass from LAB_NETS and 10.99.0.0/24 to any; W2 pass from HA_IP to IOT net; W3 pass TCP 80,502,3232,6053 and ICMP from HA_IP to AUTOMATION net; W4 pass ICMP, TCP 80,443,6053, UDP 161 from MON_IPS to HOME_WATCH and the CCTV net; default block for the rest. `all-in-one.sh librenms` adds W0 on a home firewall that is already built.
> **Fast path for steps 6 and 8:** `python3 tools/make-pfsense-home.py home-config.xml --outdir out` adds the DHCP servers, the aliases and all rules (data: `home-aliases.txt`, `home-rules.csv`) to an exported HOME config. It writes `pf-home-with-rules.xml`; restore it with Diagnostics > Backup & Restore > Restore (area All), then reboot. Two EXTRA rules are not in step 8: T0 (TRUSTED may use DNS/NTP on 10.40.0.1, otherwise the 10.0.0.0/8 block stops DNS) and A1b (AUTOMATION may ping 10.46.0.1, which check 9 needs). The `WAN` rules are split per destination and protocol (W1a/b, W3a/b, W4a-f).

9. Checks (production guide): home-pc gets 10.40.x and `traceroute -n 208.67.222.222` shows 10.40.0.1, 10.41.0.1, 192.168.14.1 (ISP4). IoT/Guest cannot ping 10.40.0.1, 10.43.0.2 or 10.99.0.10. Camera has no internet. lab-ot (9746) gets 10.46.x, pings 10.46.0.1, and cannot reach 1.1.1.1, 10.40.0.1 or 10.60.0.40.
