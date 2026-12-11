"""Lab model: everything the kit *plans* (lab.conf, common.sh vm_nics, 04-create-cts.sh, configs/*,
reference/ipplan.*, the design cable schedule C01-C40). Values here are "planned"; adapters add "live" values.

Nothing in this module talks to Proxmox or changes anything.
"""
import ast
import ipaddress
import json
import os
import re
import subprocess

LAB_VMID_MIN, LAB_VMID_MAX = 9000, 9799


# ----------------------------------------------------------------------------- lab.conf
def load_conf(kit_dir):
    """Source lab.conf with bash (exactly like the kit scripts) and return the scalar variables."""
    path = os.environ.get("LAB_CONF") or os.path.join(kit_dir, "lab.conf")
    env = {}
    try:
        out = subprocess.run(["bash", "-c", 'set -a; . "$1" >/dev/null 2>&1; env -0', "_", path],
                             capture_output=True, timeout=10, env={"PATH": "/usr/bin:/bin"}).stdout
        for item in out.split(b"\0"):
            if b"=" in item:
                k, v = item.split(b"=", 1)
                env[k.decode()] = v.decode(errors="replace")
    except Exception:
        pass
    if "VM_PF_MAIN" not in env:  # fallback: simple KEY="value" parser
        for line in open(path, encoding="utf-8"):
            for m in re.finditer(r'([A-Z][A-Z0-9_]*)=("([^"]*)"|[^\s;#]*)', line.split("#", 1)[0]):
                env[m.group(1)] = m.group(3) if m.group(3) is not None else m.group(2)
    return env


def mac_for(vmid, idx):
    s = str(vmid)
    return "02:1A:%s:%s:00:%02d" % (s[0:2], s[2:4], idx)


def net(cidr):
    return ipaddress.ip_network(cidr, strict=False)


# ----------------------------------------------------------------------------- the model
# Front-panel connector of each modelled switch port, from the vendor spec sheets (media, max speed).
PORT_MEDIA = {
    # TP-Link TL-SG3428X: 24x 1G RJ45 + 4x 10G SFP+ (ports 25-28)
    "core": lambda n: ("sfp+", "10G SFP+") if n in ("P25", "P26", "P27", "P28") else ("rj45", "1G RJ45"),
    # TP-Link TL-SG2210MP: 8x 1G RJ45 PoE+ + 2x 100/1000M SFP (ports 9-10)
    "home": lambda n: ("sfp", "1G SFP") if n in ("P9", "P10") else ("rj45", "1G RJ45"),
    # Hikvision DS-3E1326P-E: 24x 10/100M RJ45 PoE + 2x gigabit uplinks, each RJ45/SFP multiplex (combo)
    "cctv": lambda n: ("combo", "1G RJ45/SFP combo") if n in ("G1", "G2") else ("rj45", "100M RJ45"),
    # TP-Link TL-SG2008P: 8x 1G RJ45, no SFP
    "lab": lambda n: ("rj45", "1G RJ45"),
}


def port_media(bridge, name):
    if bridge in ("labswa", "labswb"):
        return PORT_MEDIA["core"](name)
    if bridge == "labhome":
        return PORT_MEDIA["home"](name)
    if bridge == "labcctv":
        return PORT_MEDIA["cctv"](name)
    if bridge == "lablan":
        return PORT_MEDIA["lab"](name)
    if bridge == "labpon":   # Wolck WK-OLT-8PE (EPON): 8 EPON (SFP), uplinks 4 GE + 4 GE SFP + 2 10GE SFP+
        if name.startswith("PON"):
            return ("pon", "EPON SFP (1.25G)")
        if name in ("GE1", "GE2") or name.startswith("XS"):
            return ("sfp+", "10G SFP+")
        if name.startswith("SFP"):
            return ("sfp", "1G SFP")
        return ("rj45", "1G RJ45")
    if bridge == "labolt":
        return ("rj45", "100M/1G RJ45 (OOB)")
    if bridge.startswith("labisp"):
        return ("internal", "internal") if name == "CPU" else ("rj45", "1G RJ45")
    if bridge == "labsvc" and name in ("nic0", "nic1"):
        return ("rj45", "1G RJ45")
    return ("virtual", "virtual bridge port")


class LabModel:
    def __init__(self, kit_dir):
        self.kit_dir = kit_dir
        self.c = c = load_conf(kit_dir)
        g = lambda k, d="": c.get(k, d)
        self.services = g("SERVICES", "radius genieacs panel smokeping kuma cloudflared").split()
        self.lab_bridges = [g("BR_INET", "labinet"), g("BR_JUMP", "labjump"), g("BR_SWA", "labswa"), g("BR_SWB", "labswb"),
                            g("BR_SVC", "labsvc"), g("BR_SYNC1", "labsync1"), g("BR_SYNC2", "labsync2"), g("BR_PON", "labpon"),
                            g("BR_OLT", "labolt"), g("BR_HOME", "labhome"), g("BR_CCTV", "labcctv"), g("BR_LABLAN", "lablan"),
                            g("BR_QOS", "labqos")]
        self.lab_bridges += [g("BR_ISP_PREFIX", "labisp") + str(n) for n in range(1, 6)]
        self.ipplan = self._load_ipplan()
        self.edge_routes = self._load_edge_routes()
        self.aliases = self._load_aliases("configs/pfsense/aliases.txt")
        self.home_aliases = self._load_aliases("configs/pfsense/home-aliases.txt")
        self.edge_rules = self._load_rules("configs/pfsense/firewall-rules.csv")
        self.switches = self._switches()
        self.guests = self._guests()
        self.by_id = {gu["vmid"]: gu for gu in self.guests}

    # ---------------- kit reference data
    def _path(self, rel):
        return os.path.join(self.kit_dir, rel)

    def _load_ipplan(self):
        try:
            return json.load(open(self._path("reference/ipplan.json"), encoding="utf-8"))
        except Exception:
            return {"V": [], "D": []}

    def _load_edge_routes(self):
        try:
            src = open(self._path("reference/ipplan.py"), encoding="utf-8").read()
            m = re.search(r"edge_routes=(\{[^}]*\})", src)
            return ast.literal_eval(m.group(1))
        except Exception:
            return {}

    def _load_aliases(self, rel):
        out = {}
        try:
            for line in open(self._path(rel), encoding="utf-8"):
                line = line.split("(range", 1)[0]
                m = re.match(r"^([A-Z][A-Z0-9_]+)\s+\((\w+)\)\s+(.*)$", line.strip())
                if m:
                    vals = re.sub(r"\(.*?\)", "", m.group(3)).split()
                    out[m.group(1)] = vals
        except Exception:
            pass
        return out

    def _load_rules(self, rel):
        import csv
        try:
            return list(csv.DictReader(open(self._path(rel), encoding="utf-8")))
        except Exception:
            return []

    # ---------------- switches (bridges) with their front-panel ports
    def _switches(self):
        c = self.c
        tpf = c.get("TRUNK_PF", "21;41;51;52;60;99")
        tpve = c.get("TRUNK_PVE", "60,99").replace(",", ";")
        thome = c.get("TRUNK_HOME", "40;43;44;45;46")
        S = []

        def sw(bridge, label, kind, model, ports, rows=1, vlan_aware=True, note=""):
            S.append(dict(bridge=bridge, label=label, kind=kind, model=model, rows=rows, vlan_aware=vlan_aware, note=note,
                          ports=[dict(name=p[0], mode=p[1], vlan=p[2], cable=p[3] if len(p) > 3 else "",
                                      host=p[4] if len(p) > 4 else "") for p in ports]))
            for pt in S[-1]["ports"]:
                pt["media"], pt["speed"] = port_media(bridge, pt["name"])

        for side, br, p3, cab in (("A", c.get("BR_SWA", "labswa"), "51", dict(p1="C19", p2="C29", p3="C31", p4="C24", p25="C13", p26="C15")),
                                  ("B", c.get("BR_SWB", "labswb"), "52", dict(p1="C20", p2="C30", p3="C32", p4="C25", p25="C14", p26="C16"))):
            ports = [("P1", "access", "21", cab["p1"]), ("P2", "access", "41", cab["p2"]), ("P3", "access", p3, cab["p3"]),
                     ("P4", "trunk", tpve, cab["p4"], "Proxmox nic%s (host veth svc%s1)" % ("0" if side == "A" else "1", side.lower()))]
            for n in range(5, 25):
                if side == "B" and n == 5:
                    ports.append(("P5", "access", "99", "C28"))
                elif n == 8 and side == "A":
                    ports.append(("P8", "access", "99", "C27", "Proxmox nic3 backup GUI (production only)"))
                else:
                    ports.append(("P%d" % n, "free", "", ""))
            ports += [("P25", "trunk", tpf, cab["p25"]), ("P26", "trunk", tpf, cab["p26"]),
                      ("P27", "isl", "all", "C17", "ISL LACP member isl1%s" % side.lower()),
                      ("P28", "isl", "all", "C18", "ISL LACP member isl2%s" % side.lower())]
            sw(br, "SW-%s" % side, "ovs", "TL-SG3428X (OVS %s)" % br, ports, rows=2,
               note="Open vSwitch. ISL = LACP bond isl-%s (C17/C18) to SW-%s." % (side.lower(), "B" if side == "A" else "A"))
        svc = [("nic0", "trunk", tpve, "C24", "bond0 (active-backup) primary: nic0, cable C24 to SW-A P4"),
               ("nic1", "trunk", tpve, "C25", "bond0 (active-backup) backup: nic1, cable C25 to SW-B P4")]
        svc += [("v%d" % n, "any", "", "") for n in range(1, 11)]
        sw(c.get("BR_SVC", "labsvc"), "Proxmox vmbr0", "ovs", "Proxmox bridge (OVS labsvc)", svc,
           note="Stands for the production vmbr0 + bond0. Service CTs use tag 60.")
        for n in range(1, 6):
            x = 10 + n
            sw(c.get("BR_ISP_PREFIX", "labisp") + str(n), "ISP%d modem" % n, "linux", "Modem LAN switch (labisp%d)" % n,
               [("LAN1", "untagged", "", "C%02d" % n), ("LAN2", "untagged", "", "C%02d" % (n + 5)),
                ("LAN3", "untagged", ""), ("LAN4", "untagged", ""), ("CPU", "untagged", "")],
               vlan_aware=False, note="192.168.%d.0/24 untagged. LAN1 -> MAIN, LAN2 -> BACKUP." % x)
        for i, br in ((1, c.get("BR_SYNC1", "labsync1")), (2, c.get("BR_SYNC2", "labsync2"))):
            sw(br, "SYNC cable C1%d" % i, "linux", "Direct cable LAN%d <-> LAN%d" % (5 + i, 5 + i),
               [("MAIN", "untagged", "", "C1%d" % i), ("BACKUP", "untagged", "", "C1%d" % i)], vlan_aware=False,
               note="pfsync + XMLRPC (lagg1 10.100.0.0/29)")
        sw(c.get("BR_PON", "labpon"), "OLT + PON", "linux", "WK-OLT-8PE stand-in (labpon)",
           [("GE1", "untagged", "", "C21"), ("GE2", "untagged", "", "C22")] +
           [("SFP%d" % n, "free", "") for n in range(1, 5)] + [("GE%d" % n, "free", "") for n in range(3, 7)] +
           [("PON%d" % n, "untagged", "") for n in range(1, 9)], vlan_aware=False,
           note="Plain trunk: VLAN 20/30/23 pass tagged end to end (guests tag inside).")
        sw(c.get("BR_OLT", "labolt"), "OLT MGMT", "linux", "OLT out-of-band port (labolt)",
           [("OOB", "untagged", "", "C23"), ("OLT-CPU", "untagged", "")], vlan_aware=False, note="VLAN 22 untagged, 10.22.0.0/29")
        home = [("P1", "trunk", thome, "C33")] + [("P%d" % n, "any", "") for n in (2, 3, 4, 5)] + \
               [("P6", "access", "40", ""), ("P7", "access", "46", "C36"), ("P8", "access", "40", ""), ("P9", "any", ""), ("P10", "any", "")]
        sw(c.get("BR_HOME", "labhome"), "SW-HOME", "linux-vlan", "TL-SG2210MP (VLAN-aware labhome)", home,
           note="P2-P5 = AP ports (SSIDs map to VLAN 40/44/45), P7 -> TL-SG1008P (OT, VLAN 46)")
        sw(c.get("BR_CCTV", "labcctv"), "SW-CCTV", "linux", "Hikvision DS-3E1326P (labcctv)",
           [("P%d" % n, "untagged", "") for n in range(1, 25)] + [("G1", "untagged", "", "C34"), ("G2", "untagged", "")],
           vlan_aware=False, note="All ports PVID 42 (untagged)")
        sw(c.get("BR_LABLAN", "lablan"), "SW-LAB", "linux", "TL-SG2008P (lablan)",
           [("P%d" % n, "untagged", "", "C35" if n == 8 else ("C39" if n == 7 else "")) for n in range(1, 9)], vlan_aware=False,
           note="VLAN 50 untagged; 55 tagged passes through (Linux bridge without VLAN filtering)")
        sw(c.get("BR_INET", "labinet"), "Internet", "linux", "Host NAT bridge (labinet %s)" % c.get("INET_CIDR", "172.31.255.1/24"),
           [("isp%d" % n, "untagged", "") for n in range(1, 6)] + [("host", "untagged", "", "", "Proxmox host NAT 172.31.255.1")],
           vlan_aware=False, note="The only way out of the lab: host NAT that drops any private destination")
        sw(c.get("BR_JUMP", "labjump"), "SETUP net", "linux", "Host-only setup / OOB (labjump %s)" % c.get("JUMP_CIDR", "172.31.254.1/24"),
           [("s%d" % n, "untagged", "") for n in range(1, 13)] + [("host", "untagged", "", "", "Proxmox host 172.31.254.1")],
           vlan_aware=False, note="LAB ONLY. Does not exist in production.")
        return S

    def switch(self, bridge):
        for s in self.switches:
            if s["bridge"] == bridge:
                return s
        return None

    # ---------------- guests with their planned NICs and addressing
    def _guests(self):
        c = self.c
        G = []
        gi = lambda k, d: int(c.get(k, d))
        jump = c.get("BR_JUMP", "labjump")
        jgw = c.get("JUMP_CIDR", "172.31.254.1/24").split("/")[0]
        swa, swb = c.get("BR_SWA", "labswa"), c.get("BR_SWB", "labswb")
        tpf = c.get("TRUNK_PF", "21;41;51;52;60;99")

        def nic(idx, bridge, ifname, port="", tag=None, trunks=None, cable="", peer="", addrs=None, gw="", dns="", dhcp="static",
                role="", mtu=1500, member_of="", name=None):
            return dict(idx=idx, key="net%d" % idx, bridge=bridge, tag=tag, trunks=trunks, ifname=ifname, port=port, cable=cable,
                        peer=peer, addrs=addrs or [], gw=gw, dns=dns, dhcp=dhcp, role=role, mtu=mtu, member_of=member_of, ct_name=name)

        def guest(vmid, kind, name, dtype, role, nics, gui=None, cores=1, mem=512, optional=False):
            for n in nics:
                n["mac"] = mac_for(vmid, n["idx"])
            G.append(dict(vmid=vmid, kind=kind, name=name, dtype=dtype, role=role, nics=nics, gui=gui or [], cores=cores, mem=mem, optional=optional))

        # ---- edge pfSense pair
        for vmid, unit, last, setup, wan_c, sfp in ((gi("VM_PF_MAIN", 9021), "MAIN", 3, c.get("PF_MAIN_SETUP_IP", "172.31.254.2"), 1, ("C13", "P25", "C14")),
                                                    (gi("VM_PF_BKP", 9022), "BACKUP", 4, c.get("PF_BKP_SETUP_IP", "172.31.254.3"), 6, ("C15", "P26", "C16"))):
            vl = 2 if unit == "MAIN" else 3
            nics = []
            for n in range(1, 6):
                x = 10 + n
                nics.append(nic(n - 1, "labisp%d" % n, "vtnet%d" % (n - 1), "LAN%d" % (1 if unit == "MAIN" else 2),
                                cable="C%02d" % (wan_c + n - 1), peer="ISP%d modem LAN%d" % (n, 1 if unit == "MAIN" else 2),
                                addrs=[dict(ip="192.168.%d.%d/24" % (x, last), vlan=None, label="ISP%d" % n),
                                       dict(ip="192.168.%d.2/24" % x, vlan=None, label="CARP VIP (VHID %d)" % x, vip=True)],
                                gw="192.168.%d.1 (GW_ISP%d, monitor %s)" % (x, n, ["1.1.1.1", "8.8.8.8", "9.9.9.9", "1.0.0.1", "8.8.4.4"][n - 1]),
                                dns="1.1.1.1 / ISP", role="WAN ISP%d (LAN%d)" % (n, n)))
            for i, br in ((5, c.get("BR_SYNC1", "labsync1")), (6, c.get("BR_SYNC2", "labsync2"))):
                nics.append(nic(i, br, "vtnet%d" % i, unit, cable="C1%d" % (i - 4), peer="%s LAN%d" % ("BACKUP" if unit == "MAIN" else "MAIN", i + 1),
                                addrs=[dict(ip="10.100.0.%d/29" % (1 if unit == "MAIN" else 2), vlan=None, label="SYNC (lagg1)")],
                                role="lagg1 member LAN%d: pfsync + XMLRPC" % (i + 1), member_of="lagg1"))
            vaddrs = []
            for vid, nm in (("21", "TR_MT"), ("41", "TR_HOME"), ("51", "TR_LAB1"), ("52", "TR_LAB2"), ("60", "SERVICES"), ("99", "MGMT")):
                pre = int(vid) if vid not in ("60", "99") else int(vid)
                plen = 29 if vid in ("21", "41", "51", "52") else 24
                vaddrs.append(dict(ip="10.%s.0.%d/%d" % (vid, vl, plen), vlan=int(vid), label="lagg0.%s %s" % (vid, nm), iface="lagg0.%s" % vid))
                vaddrs.append(dict(ip="10.%s.0.1/%d" % (vid, plen), vlan=int(vid), label="CARP VIP %s (VHID %s)" % (nm, vid), iface="lagg0.%s" % vid, vip=True))
            nics.append(nic(7, swa, "vtnet7", sfp[1], trunks=tpf, cable=sfp[0], peer="SW-A %s" % sfp[1], addrs=vaddrs,
                            role="lagg0 member SFP1 (FAILOVER primary)", member_of="lagg0"))
            nics.append(nic(8, swb, "vtnet8", sfp[1], trunks=tpf, cable=sfp[2], peer="SW-B %s" % sfp[1], addrs=vaddrs,
                            role="lagg0 member SFP2 (standby)", member_of="lagg0"))
            nics.append(nic(9, jump, "vtnet9", "", peer="SETUP net", addrs=[dict(ip="%s/24" % setup, vlan=None, label="SETUP")],
                            role="LAB ONLY setup port (GUI/SSH from the host)"))
            guest(vmid, "vm", "lab-pf-main" if unit == "MAIN" else "lab-pf-backup", "pfsense",
                  "Edge pfSense %s (CARP %s)" % (unit, "MASTER" if unit == "MAIN" else "BACKUP"), nics,
                  gui=[("pfSense %s GUI" % unit, "https://localhost:%d" % (8443 if unit == "MAIN" else 8444), "%s:443" % setup)], cores=2, mem=2048)

        # ---- MikroTik BNG
        mt = gi("VM_MT", 9031)
        guest(mt, "vm", "lab-mt-bng", "routeros", "MikroTik CHR BNG (PPPoE/IPoE, RADIUS client)", [
            nic(0, swa, "ether1", "P1", tag=21, cable="C19", peer="SW-A P1", member_of="bond-up",
                addrs=[dict(ip="%s/29" % c.get("MT_UPLINK_IP", "10.21.0.4"), vlan=21, label="TR-MT on bond-up", iface="bond-up")],
                gw="%s (edge CARP VIP)" % c.get("TR_MT_VIP", "10.21.0.1"), dns="10.21.0.1", role="bond-up member (active-backup primary)"),
            nic(1, swb, "ether2", "P1", tag=21, cable="C20", peer="SW-B P1", member_of="bond-up",
                addrs=[dict(ip="%s/29" % c.get("MT_UPLINK_IP", "10.21.0.4"), vlan=21, label="TR-MT on bond-up", iface="bond-up")],
                gw="10.21.0.1", role="bond-up member (standby)"),
            nic(2, c.get("BR_PON", "labpon"), "ether3", "GE1", cable="C21", peer="OLT GE1", member_of="bond-olt", trunks=None,
                addrs=[dict(ip="10.23.0.1/20", vlan=23, label="vlan23-onu (ONU-MGMT)", iface="vlan23-onu"),
                       dict(ip="100.64.128.1/18", vlan=30, label="vlan30-ipoe (IPoE GW)", iface="vlan30-ipoe"),
                       dict(ip="100.64.0.1/32", vlan=20, label="PPPoE server on vlan20-pppoe (local address)", iface="vlan20-pppoe")],
                dhcp="server: dhcp-ipoe 100.64.128.10-191.254 (1 h), dhcp-onu 10.23.0.10-15.250 (1 d); PPPoE pool 100.64.0.2-127.254",
                role="bond-olt member (VLAN 20/30/23 tagged)", mtu=1500),
            nic(3, c.get("BR_PON", "labpon"), "ether4", "GE2", cable="C22", peer="OLT GE2", member_of="bond-olt",
                role="bond-olt member (standby)", dhcp="(bond-olt)"),
            nic(4, c.get("BR_OLT", "labolt"), "ether5", "OOB", cable="C23", peer="OLT MGMT",
                addrs=[dict(ip="%s/29" % c.get("MT_OLT_IP", "10.22.0.1"), vlan=None, label="OLT-MGMT")], role="OLT out-of-band management"),
            nic(5, jump, "ether6", "", peer="SETUP net", addrs=[dict(ip="%s/24" % c.get("MT_SETUP_IP", "172.31.254.4"), vlan=None, label="SETUP")],
                role="LAB ONLY setup (production: C40 to TB-SUB)"),
        ], gui=[("WinBox / SSH", "", "%s:8291" % c.get("MT_SETUP_IP", "172.31.254.4"))], cores=2, mem=1024)

        # ---- subsim
        ss = gi("VM_SUBSIM", 9033)
        guest(ss, "vm", "lab-subsim", "linux-vm", "Subscriber simulator: BNG Blaster, pppd (ppp0), genieacs-sim", [
            nic(0, jump, "eth0 (cloud-init)", "", peer="SETUP net", addrs=[dict(ip="%s/24" % c.get("SUBSIM_SETUP_IP", "172.31.254.33"), vlan=None, label="SETUP")],
                gw=jgw, dns=c.get("LAB_DNS_BOOT", "1.1.1.1"), role="SSH from the host (lab key)"),
            nic(1, c.get("BR_PON", "labpon"), "pon1", "PON1", peer="OLT PON1", role="BNG Blaster raw NIC: %s PPPoE / %s IPoE subscribers"
                % (c.get("BNG_PPPOE_SESSIONS", "200"), c.get("BNG_IPOE_SESSIONS", "100")), dhcp="client (BNG Blaster)"),
            nic(2, c.get("BR_PON", "labpon"), "pon2", "PON2", peer="OLT PON2",
                addrs=[dict(ip="100.64.x.x/32 (ppp0, PPPoE)", vlan=20, label="ppp0 on pon2.20 (%s)" % c.get("PPPOE_TEST_USER", "linuxsub1@lab"), iface="ppp0"),
                       dict(ip="10.23.x.x/20 (DHCP)", vlan=23, label="cpe1..%s namespaces on pon2.23" % c.get("CPE_SIM_COUNT", "5"), iface="pon2.23")],
                dhcp="client (pppd / cpe-sim DHCP)", role="Linux subscriber + CPE simulators", mtu=1500),
        ], cores=2, mem=2048)

        # ---- home pfSense
        ph = gi("VM_PF_HOME", 9041)
        thome = c.get("TRUNK_HOME", "40;43;44;45;46")
        hv = [dict(ip="10.%s.0.1/24" % v, vlan=int(v), label="vtnet2.%s %s" % (v, nm), iface="vtnet2.%s" % v)
              for v, nm in (("40", "TRUSTED"), ("43", "POE_LAN"), ("44", "IOT"), ("45", "GUEST"), ("46", "AUTOMATION"))]
        guest(ph, "vm", "lab-pf-home", "pfsense", "Home pfSense (lagg0 uplink, VLAN 40-46, CCTV)", [
            nic(0, swa, "vtnet0", "P2", tag=41, cable="C29", peer="SW-A P2", member_of="lagg0",
                addrs=[dict(ip="%s/29" % c.get("HOME_UPLINK_IP", "10.41.0.4"), vlan=41, label="WAN = lagg0", iface="lagg0")],
                gw="%s (edge CARP VIP)" % c.get("TR_HOME_VIP", "10.41.0.1"), dns="10.41.0.1", role="lagg0 member LAN1 (FAILOVER primary)"),
            nic(1, swb, "vtnet1", "P2", tag=41, cable="C30", peer="SW-B P2", member_of="lagg0",
                addrs=[dict(ip="10.41.0.4/29", vlan=41, label="WAN = lagg0", iface="lagg0")], gw="10.41.0.1", role="lagg0 member LAN2 (standby)"),
            nic(2, c.get("BR_HOME", "labhome"), "vtnet2", "P1", trunks=thome, cable="C33", peer="SW-HOME P1", addrs=hv,
                dhcp="server per VLAN .100-.250 (GUEST 45: 2 h leases)", role="LAN3 trunk to TL-SG2210MP"),
            nic(3, c.get("BR_CCTV", "labcctv"), "vtnet3", "G1", cable="C34", peer="SW-CCTV G1",
                addrs=[dict(ip="10.42.0.1/24", vlan=None, label="CCTV (VLAN 42 untagged)")], dhcp="server .100-.250", role="LAN4 CCTV"),
            nic(4, jump, "vtnet4", "", peer="SETUP net", addrs=[dict(ip="%s/24" % c.get("PF_HOME_SETUP_IP", "172.31.254.41"), vlan=None, label="SETUP")],
                role="LAB ONLY setup port"),
        ], gui=[("pfSense HOME GUI", "https://localhost:8445", "%s:443" % c.get("PF_HOME_SETUP_IP", "172.31.254.41"))], cores=1, mem=1536)

        # ---- VyOS
        vy = gi("VM_VYOS", 9051)
        guest(vy, "vm", "lab-vyos-er7206", "vyos", "VyOS = ER7206 lab router (WAN1/WAN2, LAN 50/55)", [
            nic(0, swa, "eth0", "P3", tag=51, cable="C31", peer="SW-A P3", addrs=[dict(ip="%s/29" % c.get("LAB_WAN1_IP", "10.51.0.4"), vlan=51, label="WAN1")],
                gw="%s (edge CARP VIP)" % c.get("LAB_GW1", "10.51.0.1"), dns="10.51.0.1", role="WAN1 (edge routes 10.50/10.55 here)"),
            nic(1, swb, "eth1", "P3", tag=52, cable="C32", peer="SW-B P3", addrs=[dict(ip="%s/29" % c.get("LAB_WAN2_IP", "10.52.0.4"), vlan=52, label="WAN2")],
                gw="%s (backup default)" % c.get("LAB_GW2", "10.52.0.1"), role="WAN2 (no return route: known design gap)"),
            nic(2, c.get("BR_LABLAN", "lablan"), "eth2", "P8", cable="C35", peer="SW-LAB P8",
                addrs=[dict(ip="%s/24" % c.get("LAB_LAN_GW", "10.50.0.1"), vlan=None, label="LAN 50 untagged"),
                       dict(ip="10.55.0.1/24", vlan=55, label="eth2.55 LAB-TEST", iface="eth2 vif 55")],
                dhcp="server 10.50.0.100-250, 10.55.0.100-250 (DNS 10.51.0.1)", role="LAN to TL-SG2008P"),
            nic(3, jump, "eth3", "", peer="SETUP net", addrs=[dict(ip="%s/24" % c.get("VYOS_SETUP_IP", "172.31.254.51"), vlan=None, label="SETUP")],
                role="LAB ONLY setup port"),
        ], gui=[("VyOS SSH", "", "vyos@%s" % c.get("VYOS_SETUP_IP", "172.31.254.51"))], cores=1, mem=1024)

        # ---- containers (mirrors 04-create-cts.sh)
        base = gi("CT_ISP_BASE", 9010)
        mon = ["1.1.1.1", "8.8.8.8", "9.9.9.9", "1.0.0.1", "8.8.4.4"]
        for n in range(1, 6):
            x = 10 + n
            guest(base + n, "ct", "lab-isp%d" % n, "linux-ct", "ISP%d modem + upstream simulator (monitor %s)" % (n, mon[n - 1]), [
                nic(0, c.get("BR_INET", "labinet"), "eth0", "isp%d" % n, peer="Internet (host NAT)", name="eth0",
                    addrs=[dict(ip="%s%d/24" % (c.get("ISP_INET_IP_BASE", "172.31.255.1"), n), vlan=None, label="upstream")],
                    gw=c.get("INET_CIDR", "172.31.255.1/24").split("/")[0], dns=c.get("LAB_DNS_BOOT", "1.1.1.1"), role="ISP upstream (NAT to the real internet)"),
                nic(1, "labisp%d" % n, "eth1", "CPU", peer="modem LAN switch", name="eth1",
                    addrs=[dict(ip="192.168.%d.1/24" % x, vlan=None, label="modem LAN")], dhcp="server (dnsmasq .100-.200, installer only)",
                    role="modem LAN1/LAN2 (isp-ctl up/down)"),
            ], cores=1, mem=256)
        olt = gi("CT_OLT", 9032)
        guest(olt, "ct", "lab-olt", "linux-ct", "OLT management stub", [
            nic(0, c.get("BR_OLT", "labolt"), "eth0", "OLT-CPU", peer="OLT MGMT", name="eth0",
                addrs=[dict(ip="%s/29" % c.get("OLT_IP", "10.22.0.2"), vlan=None, label="OLT-MGMT")], gw=c.get("MT_OLT_IP", "10.22.0.1"),
                dns=c.get("MT_OLT_IP", "10.22.0.1"), role="OLT management (stub)")], mem=128)
        svcinfo = dict(radius=("CT_RADIUS", 9636, "IP_RADIUS", "10.60.0.36", "lab-radius", "FreeRADIUS 1812/1813, CoA 3799"),
                       genieacs=("CT_GENIEACS", 9641, "IP_GENIEACS", "10.60.0.41", "lab-genieacs", "GenieACS CWMP 7547, NBI 7557, UI 3000"),
                       panel=("CT_PANEL", 9640, "IP_PANEL", "10.60.0.40", "lab-isp-panel", "ISP panel placeholder :80 :9080"),
                       smokeping=("CT_SMOKEPING", 9637, "IP_SMOKEPING", "10.60.0.37", "lab-smokeping", "SmokePing latency graphs"),
                       kuma=("CT_KUMA", 9638, "IP_KUMA", "10.60.0.38", "lab-kuma", "Uptime Kuma :3001"),
                       cloudflared=("CT_CLOUDFLARED", 9631, "IP_CLOUDFLARED", "10.60.0.31", "lab-cloudflared", "Cloudflare quick tunnel (test)"),
                       librenms=("CT_LIBRENMS", 9632, "IP_LIBRENMS", "10.60.0.32", "lab-librenms", "LibreNMS (optional)"))
        for i, s in enumerate(self.services):
            if s not in svcinfo or s == "librenms":
                continue
            k, d, ik, ipd, nm, role = svcinfo[s]
            guest(gi(k, d), "ct", nm, "linux-ct", role, [
                nic(0, c.get("BR_SVC", "labsvc"), "eth0", "v%d" % (i + 1), tag=60, peer="Proxmox vmbr0 (VLAN 60)", name="eth0",
                    addrs=[dict(ip="%s/24" % c.get(ik, ipd), vlan=60, label="SERVICES")], gw=c.get("SVC_GW", "10.60.0.1"),
                    dns=c.get("SVC_GW", "10.60.0.1"), role=role)], mem=512)
        # LibreNMS is optional (not in SERVICES by default). Still describe it so a live CT is not "not in the kit plan".
        ln = gi("CT_LIBRENMS", 9632)
        guest(ln, "ct", "lab-librenms", "linux-ct", "LibreNMS (Docker) on VLAN 60 + labjump", [
            nic(0, c.get("BR_SVC", "labsvc"), "eth0", "v-lnms", tag=60, peer="Proxmox vmbr0 (VLAN 60)", name="eth0",
                addrs=[dict(ip="%s/24" % c.get("IP_LIBRENMS", "10.60.0.32"), vlan=60, label="SERVICES")],
                gw=c.get("SVC_GW", "10.60.0.1"), dns=c.get("SVC_GW", "10.60.0.1"), role="LibreNMS web :8000"),
            nic(1, jump, "eth1", "", peer="SETUP net", name="eth1",
                addrs=[dict(ip="%s/24" % c.get("IP_LIBRENMS_SETUP", "172.31.254.32"), vlan=None, label="SETUP")],
                role="poll the Proxmox host"),
        ], mem=2048, optional=("librenms" not in self.services))
        lq = gi("VM_LQOS", 9034)
        guest(lq, "vm", "lab-libreqos", "linux-vm", "LibreQoS inline bridge on TR_MT (VLAN 21)", [
            nic(0, swa, "lqos-wan", "P1", tag=21, cable="C19", peer="SW-A P1 (edge side)", role="to_internet"),
            nic(1, c.get("BR_QOS", "labqos"), "lqos-lan", "", peer="MikroTik ether1", role="to_network"),
            nic(2, jump, "lqos-mgmt", "", peer="SETUP net",
                addrs=[dict(ip="%s/24" % c.get("IP_LQOS_SETUP", "172.31.254.34"), vlan=None, label="SETUP")],
                role="management UI :9123"),
        ], cores=int(c.get("LQOS_CORES", "2") or 2), mem=int(c.get("LQOS_MEM", "4096") or 4096), optional=True)
        homebr, cctv, lablan = c.get("BR_HOME", "labhome"), c.get("BR_CCTV", "labcctv"), c.get("BR_LABLAN", "lablan")
        for k, d, nm, br, tag, port, role in (("CT_HOMEPC", 9740, "lab-home-pc", homebr, 40, "P6", "home PC (TRUSTED 40)"),
                                              ("CT_CAM", 9742, "lab-camera", cctv, None, "P1", "camera (CCTV 42)"),
                                              ("CT_IOT", 9744, "lab-iot", homebr, 44, "P2", "IoT client (44, via AP-1 SSID)"),
                                              ("CT_GUEST", 9745, "lab-guest", homebr, 45, "P3", "guest Wi-Fi client (45, via AP-2 SSID)"),
                                              ("CT_OT", 9746, "lab-ot", homebr, 46, "P7", "automation / ESP32 stand-in (46, via TL-SG1008P C36)"),
                                              ("CT_LABPC", 9750, "lab-lab-pc", lablan, None, "P1", "lab PC (LAB 50)")):
            vid = tag or (42 if br == cctv else 50)
            guest(gi(k, d), "ct", nm, "linux-ct", role, [
                nic(0, br, "eth0", port, tag=tag, peer="%s %s" % (self.switch(br)["label"] if self.switch(br) else br, port), name="eth0",
                    addrs=[dict(ip="DHCP 10.%d.0.100-250/24" % vid, vlan=vid, label="DHCP client")], gw="10.%d.0.1" % vid,
                    dns="10.%d.0.1" % vid if vid != 50 else "10.51.0.1", dhcp="client", role=role)], mem=256)
        ad = gi("CT_ADMIN", 9799)
        guest(ad, "ct", "lab-admin", "linux-ct", "OOB admin laptop (MGMT 99)", [
            nic(0, swb, "eth0", "P5", tag=99, cable="C28", peer="SW-B P5", name="eth0",
                addrs=[dict(ip="%s/24" % c.get("IP_ADMIN", "10.99.0.100"), vlan=99, label="MGMT")], gw=c.get("MGMT_GW", "10.99.0.1"),
                dns=c.get("MGMT_GW", "10.99.0.1"), role="admin hosts .100-.109"),
            nic(1, jump, "eth1", "", peer="SETUP net", name="eth1", addrs=[dict(ip="%s/24" % c.get("ADMIN_SETUP_IP", "172.31.254.100"), vlan=None, label="SETUP")],
                role="jump host for service GUIs (ssh -J)"),
        ], mem=512)
        return G

    # ---------------- helpers used by the planner
    def vlan_plan(self):
        out = {}
        for v in self.ipplan.get("V", []):
            out[v["id"]] = v
        return out

    def used_ips(self):
        """ip -> who, from the IP plan device list and every planned NIC address."""
        used = {}
        for d in self.ipplan.get("D", []):
            used[d["ip"]] = "%s %s (IP plan)" % (d["dev"], d["ifc"])
        for gu in self.guests:
            for n in gu["nics"]:
                for a in n["addrs"]:
                    ipstr = a["ip"].split("/")[0]
                    if re.match(r"^\d+\.\d+\.\d+\.\d+$", ipstr):
                        used.setdefault(ipstr, "%s %s %s" % (gu["name"], n["ifname"], a.get("label", "")))
        return used

    def lab_only_nets(self):
        c = self.c
        return [(c.get("JUMP_CIDR", "172.31.254.1/24"), "labjump SETUP net"), (c.get("INET_CIDR", "172.31.255.1/24"), "labinet upstream NAT")]

    def is_lab_guest(self, vmid, name):
        try:
            v = int(vmid)
        except Exception:
            return False
        return LAB_VMID_MIN <= v <= LAB_VMID_MAX and str(name or "").startswith("lab-")

    def is_lab_bridge(self, br):
        return br in self.lab_bridges and not br.startswith("vmbr")
