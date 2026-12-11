# pfSense BACKUP (VM 9022, lab-pf-backup) - step list

Do MAIN steps A-D on BACKUP with these differences. **Interface names and order must be identical** or XMLRPC sync breaks.

1. Console LAN (SETUP) = `172.31.254.3/24`. GUI: `ssh -L 8444:172.31.254.3:443 root@<proxmox-ip>` -> `https://localhost:8444`.
2. Hostname `pf-backup`. ISP addresses **.4** (192.168.11.4/24 ... 192.168.15.4/24), gateways the same modem `.1`.
3. SYNC `10.100.0.2/29`. VLAN addresses **.3** (10.21.0.3/29, 10.41.0.3/29, 10.51.0.3/29, 10.52.0.3/29, 10.60.0.3/24, 10.99.0.3/24).
4. Disable hardware checksum offload, reboot. Do NOT create VIPs, aliases, rules, NAT, gateway groups or routes by hand: they arrive by XMLRPC from MAIN.
5. System > High Avail. Sync: Synchronize states ON, interface SYNC, pfsync peer **10.100.0.1**. Leave XMLRPC sync EMPTY on BACKUP.
6. SYNC interface rule: pass any (needed before MAIN can push).
7. On MAIN: save any page (or Status > Filter Reload) to push. On BACKUP check Firewall > Virtual IPs: every VIP present with **skew 100** (pfSense adds the offset when syncing - verify on your version; if not, edit skew to 100 on BACKUP).

8. DNS Resolver forwarding mode: MAIN's Services > DNS Resolver settings reach BACKUP only if "DNS Resolver" is ticked in MAIN's
   System > High Avail. Sync (step 26 of the MAIN list). Check on BACKUP (Services > DNS Resolver): **Enable Forwarding Mode**
   must be ticked, otherwise tick it, Save, Apply Changes. Or upload `apply-rules.php` to BACKUP and run
   `php /tmp/apply-rules.php apply dns` there (it also leaves the existing LAB_INTERNAL access list as it is).

9. **State Killing on Gateway Failure** (System > Advanced > Miscellaneous > Gateway Monitoring) = "Kill states for all gateways which are down" - set it on BACKUP too, it does **not** sync (config key `<system><gw_down_kill_states>down</gw_down_kill_states>`). Without it the isp1/isp4/isp5/all_but_isp5 failover tests stay down for the whole hold time on whichever unit is MASTER. `bash ./scripts/all-in-one.sh` sets this and the DNS forwarding on both units over SSH (`configs/pfsense/kit-sysopts.php`).

Checks: Status > CARP on BACKUP shows every VIP as BACKUP. Status > Gateways shows all 5 ISPs online on BACKUP too (each unit probes the monitor IPs itself).
