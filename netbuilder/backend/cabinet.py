"""Two 12U cabinets for the Cables page.

U1 is the bottom. ISP routers (Huawei HG8145X6-10) and every end-user device sit OUTSIDE
the cabinet. Their cables enter through a brush cover and land on a 24-port patch panel.
A short patch cord inside the rack then reaches the switch or firewall.

Open vSwitch remains the lab stand-in for SW-A and SW-B. A desk TL-SG105E stays outside,
next to wifi5soft and the access points.
"""

ISPS = [
    dict(n=1, name="ISP1", model="Huawei HG8145X6-10", color="#3d8bfd", lab="lab-isp1", vmid=9011, panel=1),
    dict(n=2, name="ISP2", model="Huawei HG8145X6-10", color="#ff8a3d", lab="lab-isp2", vmid=9012, panel=2),
    dict(n=3, name="ISP3", model="Huawei HG8145X6-10", color="#3dffb0", lab="lab-isp3", vmid=9013, panel=3),
    dict(n=4, name="ISP4", model="Huawei HG8145X6-10", color="#c084fc", lab="lab-isp4", vmid=9014, panel=4),
    dict(n=5, name="ISP5", model="Huawei HG8145X6-10", color="#ff5d6c", lab="lab-isp5", vmid=9015, panel=5),
]

# Permanent outside end-user landing on Rack B patch panel PP-USER (24 ports).
ENDS = [
    dict(name="AP-1", kind="wifi", panel=1, note="Access point. Bridged SSID, no DHCP."),
    dict(name="AP-2", kind="wifi", panel=2, note="Second access point, same VLAN as AP-1."),
    dict(name="Phone", kind="phone", panel=3, note="Address, mask, gateway, DNS only."),
    dict(name="Laptop", kind="pc", panel=4, note="Address, mask, gateway, DNS only."),
    dict(name="Lab PC", kind="pc", panel=5, note="lab-lab-pc in the lab. VLAN 50 via SW-LAB."),
    dict(name="Camera", kind="pc", panel=6, note="VLAN 42. Home pfSense is the gateway."),
    dict(name="Admin laptop", kind="pc", panel=7, note="OOB. VLAN 99."),
    dict(name="wifi5soft", kind="server", panel=8, note="One cable into the SG105E. Not an end-user NIC."),
    dict(name="TL-SG105E", kind="switch", panel=9, note="Outside, beside the APs. P1 uplink lands on this patch port."),
]


def _item(u, units, kind, name, role, note="", ports=0):
    return dict(u=u, units=units, kind=kind, name=name, role=role, note=note, ports=ports)


def racks():
    """Each rack is exactly 12U, bottom-up, no gaps."""
    a = [
        _item(1, 1, "brush", "Brush A1", "Cable entry", "ISP copper and fiber from outside pass this brush. No device sits here."),
        _item(2, 1, "patch", "PP-WAN", "24-port patch panel", "Ports 1-5 are ISP1-ISP5 LAN from the HG8145 units outside. Ports 6-10 are the matching feeds to pfSense BACKUP. Ports 11-24 are spare.", ports=24),
        _item(3, 1, "brush", "Brush A2", "Cable cover", "Short patch cords from PP-WAN to the firewalls pass here."),
        _item(4, 1, "device", "pfSense MAIN", "Edge firewall", "Patch PP-WAN 1-5 to LAN1-LAN5."),
        _item(5, 1, "device", "pfSense BACKUP", "Edge firewall", "Patch PP-WAN 6-10 to LAN1-LAN5."),
        _item(6, 1, "brush", "Brush A3", "Cable cover", "SFP+ trunks and the ISL leave through the side duct, not across the face."),
        _item(7, 1, "device", "SW-A", "Core switch", "Open vSwitch labswa in the lab. Physical TL-SG3428X."),
        _item(8, 1, "device", "SW-B", "Core switch", "Open vSwitch labswb in the lab. Physical TL-SG3428X."),
        _item(9, 1, "brush", "Brush A4", "Cable cover", "Router uplinks."),
        _item(10, 1, "device", "MikroTik BNG", "Router", "ether1 to SW-A P1, ether2 to SW-B P1. ether7 is the wifi5soft WAN, patched from Rack B."),
        _item(11, 1, "device", "VyOS / ER7206", "Lab router", "WAN1 to SW-A P3, WAN2 to SW-B P3."),
        _item(12, 1, "brush", "Brush A5", "Top cover", "Closes the top of the side ducts."),
    ]
    b = [
        _item(1, 1, "brush", "Brush B1", "Cable entry", "End-user and AP bundles from outside enter here."),
        _item(2, 1, "patch", "PP-USER", "24-port patch panel", "Ports 1-7 are APs, phones, PCs, cameras, and the admin laptop. Port 8 is the wifi5soft/SG105E uplink. Ports 10-24 are spare.", ports=24),
        _item(3, 1, "brush", "Brush B2", "Cable cover", "Patch cords from PP-USER up to the access switches."),
        _item(4, 1, "device", "SW-HOME", "Home switch", "TL-SG2210MP. Trunk from home pfSense. User ports are patched, not home-run to the switch."),
        _item(5, 1, "device", "SW-LAB", "Lab switch", "TL-SG2008P. VLAN 50 untagged."),
        _item(6, 1, "device", "SW-CCTV", "Camera switch", "Hikvision. VLAN 42 untagged."),
        _item(7, 1, "brush", "Brush B3", "Cable cover", ""),
        _item(8, 1, "device", "pfSense HOME", "Home firewall", "Uplink to SW-A P2 and SW-B P2."),
        _item(9, 1, "device", "OLT", "WK-OLT-8PE", "PON fibers leave through Brush B1 to the outside plant. GE1/GE2 go to the MikroTik."),
        _item(10, 1, "brush", "Brush B4", "Cable cover", ""),
        _item(11, 2, "device", "Services host", "Proxmox services", "VLAN 60: RADIUS, GenieACS, panel, SmokePing, Uptime Kuma, cloudflared. One 2U server."),
    ]
    return [
        dict(id="A", title="Rack A · WAN and core", units=12, items=a),
        dict(id="B", title="Rack B · Access", units=12, items=b),
    ]


def outside():
    return [
        dict(id="isp", title="Outside · ISP routers", where="left of Rack A",
             note="Not racked. Each Huawei HG8145X6-10 sits on the wall or a shelf. Only its cables enter the cabinet, through Brush A1, and land on PP-WAN.",
             devices=ISPS),
        dict(id="users", title="Outside · end users", where="right of Rack B",
             note="Phones, PCs, cameras, access points, wifi5soft, and the TL-SG105E stay outside. Their permanent landing is PP-USER.",
             devices=ENDS),
    ]


def cables():
    out = []
    for isp in ISPS:
        out.append(dict(id="F%d" % isp["n"], name="%s fiber" % isp["name"], color="#ffe14a", duct="left", rack="A",
                        frm="%s PON (outside)" % isp["name"], to="Brush A1, then the fiber tray",
                        note="Yellow single-mode. Slack coil outside the cabinet, then through the brush. Bend radius no tighter than a drinks can."))
        out.append(dict(id="P%d" % isp["n"], name="%s LAN" % isp["name"], color=isp["color"], duct="right", rack="A",
                        frm="%s LAN1 (outside)" % isp["name"], to="PP-WAN port %d, then a short patch to pfSense MAIN LAN%d" % (isp["n"], isp["n"]),
                        note="The long run ends on the patch panel. The firewall only sees a short cord inside the rack."))
    out.append(dict(id="SYNC", name="pfsync pair", color="#9ad7ff", duct="rear", rack="A",
                    frm="pfSense MAIN rear", to="pfSense BACKUP rear",
                    note="Two short rear cables. They do not cross the front or the patch panel."))
    out.append(dict(id="ISL", name="ISL C17+C18", color="#3df0ff", duct="left", rack="A",
                    frm="SW-A SFP+", to="SW-B SFP+",
                    note="Two DAC cables in the left duct. LACP, so the lab uses Open vSwitch."))
    out.append(dict(id="W5", name="SG105E uplink", color="#ffd48a", duct="left", rack="B",
                    frm="TL-SG105E P1 (outside)", to="Brush B1, PP-USER port 8, then MikroTik ether7",
                    note="Untagged VLAN 81. VLAN 80 stays on the SG105E and never enters the cabinet."))
    return out


def lessons():
    return [
        dict(term="Patch panel",
             text="A 24-port panel is the permanent landing for cables that come from outside. The long run ends here. A short patch cord continues to the switch or firewall, so moving a service does not pull a new cable through the brush."),
        dict(term="Brush cover",
             text="A 1U brush strip where a bundle enters or turns. It holds the cables and closes the gap so the face of the rack stays clear."),
        dict(term="Access port",
             text="One untagged VLAN, the PVID. Phones and the HG8145 LAN port send no tag. The switch adds it."),
        dict(term="Trunk",
             text="Tagged VLANs on one cable. wifi5soft has one NIC, so VLAN 80 and VLAN 81 share the cable outside the cabinet."),
    ]


def tutorials():
    return [
        dict(id="isp-ont", title="ISP routers stay outside",
             lab=["lab-isp1 through lab-isp5 (9011-9015) stand in for the five HG8145X6-10 routers. eth0 is labinet, eth1 is labispN toward the edge pfSense.",
                  "The cabinet does not draw those containers inside a U slot."],
             physical=["Mount or sit each HG8145X6-10 outside Rack A. PON toward the fiber tray, LAN toward Brush A1.",
                        "Terminate LAN1 on PP-WAN ports 1-5. Patch those ports to pfSense MAIN LAN1-LAN5 with short cords through Brush A2.",
                        "Ports 6-10 of the same 24-port panel are the backup feeds. Ports 11-24 stay spare and capped.",
                        "Label both ends of every run: ISP number, ONT port, panel port."]),
        dict(id="end-user", title="End users stay outside",
             lab=["Client containers (lab-home-pc, lab-guest, lab-camera, lab-lab-pc, lab-admin) keep a single address, mask, gateway, and DNS. They do not get a switch configuration page."],
             physical=["Home-run each end user to PP-USER through Brush B1. Do not land them on the switch face.",
                        "Patch PP-USER to SW-HOME, SW-LAB, or SW-CCTV depending on the VLAN.",
                        "The TL-SG105E and both access points stay outside, next to wifi5soft. Only the VLAN 81 uplink enters the cabinet, on PP-USER port 8, then a patch to MikroTik ether7."]),
    ]


def plan():
    return dict(units=12, racks=racks(), outside=outside(), cables=cables(), isps=ISPS, ends=ENDS,
                lessons=lessons(), tutorials=tutorials(),
                note="ISP routers and end users are outside. Cables enter through a brush and land on a 24-port patch panel.")


def check(p=None):
    p = p or plan()
    for rack in p["racks"]:
        span = []
        for it in rack["items"]:
            u, h = int(it["u"]), int(it["units"])
            if u < 1 or h < 1 or u + h - 1 > 12:
                raise ValueError("%s %s occupies U%d-%d" % (rack["id"], it["name"], u, u + h - 1))
            span.append((u, u + h - 1, it["name"]))
        span.sort()
        cursor = 1
        for a, b, name in span:
            if a != cursor:
                raise ValueError("%s gap or overlap before %s (expected U%d, found U%d)" % (rack["id"], name, cursor, a))
            cursor = b + 1
        if cursor != 13:
            raise ValueError("%s ends at U%d" % (rack["id"], cursor - 1))
        if not any(it["kind"] == "patch" and it["ports"] == 24 for it in rack["items"]):
            raise ValueError("%s has no 24-port patch panel" % rack["id"])
        if not any(it["kind"] == "brush" for it in rack["items"]):
            raise ValueError("%s has no brush cover" % rack["id"])
    if any(it["name"].startswith("ISP") or "HG8145" in it["name"] or it["name"] in ("Phone", "Laptop", "Lab PC", "wifi5soft", "TL-SG105E")
           for rack in p["racks"] for it in rack["items"]):
        raise ValueError("an outside device is racked inside the cabinet")
    if len(p["isps"]) != 5 or any(i["model"] != "Huawei HG8145X6-10" for i in p["isps"]):
        raise ValueError("ISP routers must be five Huawei HG8145X6-10 units")
    if any(i["panel"] < 1 or i["panel"] > 24 for i in p["isps"]):
        raise ValueError("ISP panel port out of 1-24")
    return p
