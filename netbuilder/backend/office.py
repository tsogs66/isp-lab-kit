"""Virtual Office (phase 1): nine rooms, one per lab segment, plus the corridor graph.

The map is a teaching view of the kit plan (lab.conf, reference/ipplan, the firewall
CSVs). Cubicle staff are simulated. This module only returns data: it never opens a
host bridge, never writes a guest, and never reads the lab secrets file.
"""
from collections import deque


# Art grid. Rooms are a 3x3 around a dark tiled hall. Coordinates are tiles.
TILE = 16
IW, IH = 15, 10
WALL, HALL, MARGIN = 1, 3, 1
OW, OH = IW + 2 * WALL, IH + 2 * WALL
PITCH_X, PITCH_Y = OW + HALL, OH + HALL
GRID_COLS, GRID_ROWS = 3, 3
WORLD_W = MARGIN + GRID_COLS * OW + (GRID_COLS - 1) * HALL + MARGIN
WORLD_H = MARGIN + GRID_ROWS * OH + (GRID_ROWS - 1) * HALL + MARGIN

# Directed office policy. The visual lights `reaches` and dims the rest.
# Self is never listed. Order is the corridor-walk order used by the UI.
REACH = {
    "wan": ["server"],
    "server": ["wan", "admin", "pppoe", "ipoe", "piso", "lab", "home", "iot"],
    "admin": ["wan", "server", "pppoe", "ipoe", "piso", "lab", "home", "iot"],
    "pppoe": ["wan", "server"],
    "ipoe": ["wan", "server"],
    "piso": ["wan"],
    "lab": ["wan", "server"],
    "home": ["wan", "iot", "server"],
    "iot": ["server"],
}

DESK_SLOTS = [(1, 3), (5, 3), (9, 3), (1, 7)]
SHIRTS = ["#c4564a", "#3d6fbf", "#2f8f6b", "#d0892b", "#7a4ea3", "#3d8b8b"]
HAIRS = ["#241c16", "#6b3a22", "#e0c878", "#111111", "#8d4a2c", "#4a3728"]
SKINS = ["#f0c7a0", "#e0ad88", "#c6865a", "#8d5524", "#f3d2b5", "#a86b45"]
SCREENS = ["#3ecfff", "#7dffb0", "#ffd15a", "#ff7ad9", "#9eb6ff", "#b6ff4a"]


def _cfg(model, key, default):
    if model is None:
        return default
    return model.c.get(key, default)


def _int(model, key, default):
    return int(_cfg(model, key, default))


def _user(i, name, device, role, ip, activity, rate, bubble, **extra):
    row = dict(name=name, device=device, role=role, ip=ip, activity=activity, rate=rate, bubble=bubble,
               shirt=SHIRTS[i % len(SHIRTS)], hair=HAIRS[i % len(HAIRS)], skin=SKINS[i % len(SKINS)],
               screen=SCREENS[i % len(SCREENS)])
    row.update(extra)
    return row


def _desks(n):
    return [dict(x=x, y=y, w=3, h=3, user=i) for i, (x, y) in enumerate(DESK_SLOTS[:n])]


def _racks(labels):
    return [dict(x=i * 3, y=0, w=2, h=2, label=lab) for i, lab in enumerate(labels)]


def _bounds(col, row):
    return dict(x=MARGIN + col * PITCH_X, y=MARGIN + row * PITCH_Y, w=OW, h=OH)


def _interior(bounds):
    return dict(x=bounds["x"] + WALL, y=bounds["y"] + WALL, w=IW, h=IH)


def _door(bounds, row):
    """Two-tile doorway. Upper rows open south into the hall; the bottom row opens north."""
    cx = bounds["x"] + bounds["w"] // 2
    side = "south" if row < GRID_ROWS - 1 else "north"
    y = bounds["y"] + bounds["h"] - 1 if side == "south" else bounds["y"]
    return side, [dict(x=cx - 1, y=y), dict(x=cx, y=y)]


def _walkable(rooms):
    """Hall tiles plus doorways. Walls and room interiors stay blocked, so a path cannot cut through a cubicle."""
    blocked = set()
    x0 = min(r["bounds"]["x"] for r in rooms)
    y0 = min(r["bounds"]["y"] for r in rooms)
    x1 = max(r["bounds"]["x"] + r["bounds"]["w"] for r in rooms)
    y1 = max(r["bounds"]["y"] + r["bounds"]["h"] for r in rooms)
    for r in rooms:
        b = r["bounds"]
        for y in range(b["y"], b["y"] + b["h"]):
            for x in range(b["x"], b["x"] + b["w"]):
                blocked.add((x, y))
        for d in r["door"]:
            blocked.discard((d["x"], d["y"]))
    walk = set()
    for y in range(y0, y1):
        for x in range(x0, x1):
            if (x, y) not in blocked:
                walk.add((x, y))
    return walk


def _route(walk, src_door, dst_door):
    starts = [(d["x"], d["y"]) for d in src_door]
    goals = {(d["x"], d["y"]) for d in dst_door}
    prev = {s: None for s in starts}
    q = deque(starts)
    hit = None
    while q:
        cur = q.popleft()
        if cur in goals:
            hit = cur
            break
        x, y = cur
        for nxt in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if nxt in walk and nxt not in prev:
                prev[nxt] = cur
                q.append(nxt)
    if hit is None:
        return None
    path = []
    cur = hit
    while cur is not None:
        path.append(dict(x=cur[0], y=cur[1]))
        cur = prev[cur]
    path.reverse()
    return path


def _rooms(model):
    pppoe_gw = _cfg(model, "MT_PPPOE_LOCAL", "100.64.0.1")
    ipoe_gw = _cfg(model, "MT_IPOE_GW", "100.64.128.1")
    svc_gw = _cfg(model, "SVC_GW", "10.60.0.1")
    mgmt_gw = _cfg(model, "MGMT_GW", "10.99.0.1")
    lab_gw = _cfg(model, "LAB_LAN_GW", "10.50.0.1")
    admin_ip = _cfg(model, "IP_ADMIN", "10.99.0.100")
    radius = _cfg(model, "IP_RADIUS", "10.60.0.36")
    genie = _cfg(model, "IP_GENIEACS", "10.60.0.41")
    kuma = _cfg(model, "IP_KUMA", "10.60.0.38")
    librenms = _cfg(model, "IP_LIBRENMS", "10.60.0.32")
    panel = _cfg(model, "IP_PANEL", "10.60.0.40")
    ct_radius = _int(model, "CT_RADIUS", 9636)
    ct_genie = _int(model, "CT_GENIEACS", 9641)
    ct_kuma = _int(model, "CT_KUMA", 9638)
    ct_nms = _int(model, "CT_LIBRENMS", 9632)
    ct_panel = _int(model, "CT_PANEL", 9640)
    ct_admin = _int(model, "CT_ADMIN", 9799)
    ct_home = _int(model, "CT_HOMEPC", 9740)
    ct_cam = _int(model, "CT_CAM", 9742)
    ct_iot = _int(model, "CT_IOT", 9744)
    ct_ot = _int(model, "CT_OT", 9746)
    ct_lab = _int(model, "CT_LABPC", 9750)
    vm_mt = _int(model, "VM_MT", 9031)
    vm_home = _int(model, "VM_PF_HOME", 9041)
    vm_vyos = _int(model, "VM_VYOS", 9051)

    def plant(extra=True):
        props = [dict(kind="plant", x=14, y=8), dict(kind="screen", x=13, y=5)]
        if extra:
            props.append(dict(kind="plant", x=0, y=1))
        return props

    rooms = [
        dict(id="wan", name="ISP WAN Edge", short="WAN", floor="raised", col=0, row=0,
             subnet="192.168.11.0/24 – 192.168.15.0/24",
             gateway="192.168.11.2 – 192.168.15.2 (CARP VIP)",
             summary="Five ISP modem LANs on the WAN side of the edge pair. Modems sit at .1; the CARP VIP is .2.",
             basis="Office policy: the WAN edge corridor opens only into the Server Room. Inbound from the modem LANs has no WAN pass rules in the kit.",
             vlans=[dict(id=10 + n, name="WAN-ISP%d" % n, subnet="192.168.%d.0/24" % (10 + n), gateway="192.168.%d.2" % (10 + n)) for n in range(1, 6)],
             users=[
                 _user(0, "Aya Ramos", "ISP1 modem", "BGP peer", "192.168.11.1", "BGP keepalive to the edge", "940M", "BGP", vmid=_int(model, "CT_ISP_BASE", 9010) + 1),
                 _user(1, "Cal Santos", "ISP2 modem", "BGP peer", "192.168.12.1", "BGP keepalive", "480M", "BGP", vmid=_int(model, "CT_ISP_BASE", 9010) + 2),
                 _user(2, "Dee Navarro", "ISP4 CARP watch", "VIP monitor", "192.168.14.2", "CARP VIP hold", "1.1G", "CARP"),
                 _user(3, "Jun Peña", "ISP5 modem", "probe", "192.168.15.1", "edge probe", "200M", "ICMP", vmid=_int(model, "CT_ISP_BASE", 9010) + 5),
             ],
             racks=_racks(["ISP1", "ISP2", "ISP3", "ISP4", "ISP5"]),
             props=plant(False),
             gear=[dict(name="ISP%d modem" % n, ip="192.168.%d.1" % (10 + n), note="modem LAN") for n in range(1, 6)]),
        dict(id="server", name="Network Server Room", short="SERVER", floor="server", col=1, row=0,
             subnet="10.60.0.0/24", gateway=svc_gw + " (CARP VIP)",
             summary="VLAN 60 core: Proxmox services, SW-A, SW-B, FreeRADIUS, GenieACS, Uptime Kuma, LibreNMS.",
             basis="Office policy: the core may open a corridor to every room. Kit rule S10 still blocks most private destinations from VLAN 60 except the listed service flows (panel API, SNMP, Home Assistant, Uptime Kuma).",
             vlans=[dict(id=60, name="SERVICES", subnet="10.60.0.0/24", gateway=svc_gw)],
             users=[
                 _user(0, "Nia Flores", "FreeRADIUS CT %d" % ct_radius, "RADIUS", radius, "auth 1812 / accounting 1813", "1.2k/s", "RADIUS", vmid=ct_radius),
                 _user(1, "Omar Diaz", "GenieACS CT %d" % ct_genie, "CWMP", genie, "TR-069 sessions", "7547", "CWMP", vmid=ct_genie),
                 _user(2, "Pia Gomez", "Uptime Kuma CT %d" % ct_kuma, "monitor", kuma, "probe sweep", "42 up", "KUMA", vmid=ct_kuma),
                 _user(3, "Sol Reyes", "LibreNMS CT %d" % ct_nms, "SNMP", librenms, "poll cycle", "161", "SNMP", vmid=ct_nms),
                 _user(4, "Teo Cruz", "ISP panel CT %d" % ct_panel, "panel", panel, "captive helper", "9080", "HTTP", vmid=ct_panel),
             ],
             racks=_racks(["PVE", "SW-A", "SW-B", "CORE"]),
             props=[dict(kind="plant", x=14, y=8), dict(kind="screen", x=13, y=5)],
             gear=[dict(name="Proxmox", ip="10.99.0.10", note="host GUI on MGMT"),
                   dict(name="SW-A", ip="10.99.0.21", note="TL-SG3428X"),
                   dict(name="SW-B", ip="10.99.0.22", note="TL-SG3428X"),
                   dict(name="ISP panel", ip=panel, note="CT %d" % ct_panel)]),
        dict(id="admin", name="Network Admin Office", short="ADMIN", floor="admin", col=2, row=0,
             subnet="10.99.0.0/24", gateway=mgmt_gw + " (CARP VIP)",
             summary="VLAN 99 management plane. Admin hosts .100–.109 have the NOC pass.",
             basis="Edge rule G1: ADMIN_HOSTS pass to any. G3 blocks every other MGMT device. This room is full NOC access: every corridor lights.",
             vlans=[dict(id=99, name="MGMT", subnet="10.99.0.0/24", gateway=mgmt_gw)],
             users=[
                 _user(0, "lab-admin", "OOB laptop CT %d" % ct_admin, "NOC lead", admin_ip, "SSH to the lab", "SSH", "SSH", vmid=ct_admin),
                 _user(1, "Mara Villanueva", "NOC laptop", "WinBox", "10.99.0.101", "RouterOS session", "8291", "WIN"),
                 _user(2, "Ivo Tan", "NOC desktop", "pfSense GUI", "10.99.0.102", "edge GUI", "443", "HTTPS"),
                 _user(3, "Ren Aquino", "NOC desktop", "Proxmox UI", "10.99.0.103", "host GUI", "8006", "PVE"),
             ],
             racks=[],
             props=plant() + [dict(kind="cooler", x=12, y=1)],
             gear=[dict(name="Admin hosts", ip="10.99.0.100–.109", note="G1 pass to any")]),
        dict(id="pppoe", name="PPPoE Subscriber Office", short="PPPOE", floor="wood", col=0, row=1,
             subnet="100.64.0.0/17", gateway=pppoe_gw + " (MikroTik BNG)",
             summary="VLAN 20 PPPoE subscribers. Pool 100.64.0.2–100.64.127.254, local address on the BNG.",
             basis="Office policy lights the ISP WAN edge and the Server Room. Kit rule M8 blocks subscribers from other private nets; M10 allows the captive helper to the panel :9080; M9 passes subscriber internet on GW_SUBS.",
             vlans=[dict(id=20, name="PPPoE", subnet="100.64.0.0/17", gateway=pppoe_gw)],
             users=[
                 _user(0, "Liza Ong", "ONU session", "PPPoE", "100.64.0.10", "session up", "42M", "42M"),
                 _user(1, "Marco Bautista", "ONU session", "PPPoE", "100.64.0.22", "session up", "18M", "18M"),
                 _user(2, "Nori dela Cruz", "ONU session", "PPPoE", "100.64.0.48", "session up", "50M", "50M"),
                 _user(3, "Paolo Lim", "MikroTik BNG VM %d" % vm_mt, "BNG", pppoe_gw, "PPPoE concentrator", "200", "PPP", vmid=vm_mt),
             ],
             racks=[], props=plant(), gear=[dict(name="MikroTik BNG", ip=pppoe_gw, note="VM %d" % vm_mt)]),
        dict(id="ipoe", name="IPoE Subscriber Office", short="IPOE", floor="wood", col=1, row=1,
             subnet="100.64.128.0/18", gateway=ipoe_gw + " (MikroTik BNG)",
             summary="VLAN 30 IPoE subscribers. The kit plan is 100.64.128.0/18, DHCP 100.64.128.10–100.64.191.254.",
             basis="Same subscriber policy as PPPoE: corridors to the ISP WAN edge and the Server Room only. M8 blocks the other private nets; M9 is the internet pass.",
             vlans=[dict(id=30, name="IPoE", subnet="100.64.128.0/18", gateway=ipoe_gw)],
             users=[
                 _user(0, "Ana Ruiz", "CPE", "DHCPv4", "100.64.128.10", "IPoE lease", "35M", "35M"),
                 _user(1, "Ben Yu", "CPE", "DHCPv4", "100.64.128.24", "IPoE lease", "22M", "DHCP"),
                 _user(2, "Cora Sy", "CPE", "DHCPv4", "100.64.128.60", "IPoE lease", "60M", "60M"),
                 _user(3, "Dan Ko", "MikroTik BNG VM %d" % vm_mt, "BNG", ipoe_gw, "IPoE gateway", "100", "IPOE", vmid=vm_mt),
             ],
             racks=[], props=plant(), gear=[dict(name="MikroTik BNG", ip=ipoe_gw, note="vlan30")]),
        dict(id="piso", name="Piso WiFi Office", short="PISO", floor="piso", col=2, row=1,
             subnet="10.0.0.0/24", gateway="10.0.0.1",
             summary="VLAN 13 piso Wi-Fi. Wifi5soft VM 9650. Strictly isolated from every internal room.",
             basis="The only lit corridor is the ISP WAN edge. Server, admin, both subscriber offices, the lab, home, and the IoT wing stay dark. No internal room is on this path.",
             vlans=[dict(id=13, name="PISO", subnet="10.0.0.0/24", gateway="10.0.0.1")],
             users=[
                 _user(0, "Wifi5soft", "VM 9650", "captive portal", "10.0.0.2", "voucher portal", "HTTP", "WIFI", vmid=9650),
                 _user(1, "Keno stall", "coin terminal", "cashier", "10.0.0.10", "insert coin", "COIN", "COIN"),
                 _user(2, "Rita Pascual", "client phone", "Wi-Fi client", "10.0.0.50", "browsing", "4M", "4M"),
                 _user(3, "Sam Uy", "client phone", "Wi-Fi client", "10.0.0.51", "browsing", "2M", "2M"),
             ],
             racks=[], props=plant() + [dict(kind="cooler", x=12, y=1)],
             gear=[dict(name="Wifi5soft", ip="10.0.0.2", note="VM 9650")]),
        dict(id="lab", name="Test Lab Office", short="LAB", floor="lab", col=0, row=2,
             subnet="10.50.0.0/24", gateway=lab_gw + " (VyOS / ER7206)",
             summary="VLAN 50 lab hosts behind VyOS. DHCP 10.50.0.100–250.",
             basis="Office policy lights the ISP WAN edge and the Server Room. The kit VyOS has no firewall; the edge routes 10.50.0.0/24 via 10.51.0.4.",
             vlans=[dict(id=50, name="LAB", subnet="10.50.0.0/24", gateway=lab_gw)],
             users=[
                 _user(0, "VyOS", "VM %d" % vm_vyos, "lab router", lab_gw, "SSH on the LAN", "SSH", "SSH", vmid=vm_vyos),
                 _user(1, "lab-lab-pc", "CT %d" % ct_lab, "bench PC", "10.50.0.100", "iperf toward the WAN", "94M", "IPERF", vmid=ct_lab),
                 _user(2, "Switch tech", "TL-SG2008P", "lab switch", "10.50.0.2", "SNMP poll", "161", "SNMP"),
                 _user(3, "Bench laptop", "test laptop", "engineer", "10.50.0.120", "ping sweep", "ICMP", "ICMP"),
             ],
             racks=[], props=plant(), gear=[dict(name="VyOS", ip=lab_gw, note="VM %d" % vm_vyos)]),
        dict(id="home", name="Home Trusted Office", short="HOME", floor="home", col=1, row=2,
             subnet="10.40.0.0/24", gateway="10.40.0.1 (home pfSense)",
             summary="VLAN 40 trusted home LAN behind home pfSense VM %d." % vm_home,
             basis="Home rules T1 (trusted to IoT), T2 (NVR ports), T3 (Home Assistant), T4 (block other private), T5 (internet). Corridors: ISP WAN edge, the IoT wing, and the Server Room.",
             vlans=[dict(id=40, name="HOME", subnet="10.40.0.0/24", gateway="10.40.0.1")],
             users=[
                 _user(0, "Gina Morales", "home PC CT %d" % ct_home, "trusted PC", "10.40.0.100", "web", "28M", "HTTP", vmid=ct_home),
                 _user(1, "Hugo Ramos", "laptop", "trusted", "10.40.0.112", "video", "15M", "15M"),
                 _user(2, "Ivy Cruz", "phone", "trusted Wi-Fi", "10.40.0.140", "apps", "6M", "WIFI"),
                 _user(3, "home pfSense", "VM %d" % vm_home, "home firewall", "10.40.0.1", "NAT", "NAT", "NAT", vmid=vm_home),
             ],
             racks=[], props=plant() + [dict(kind="plant", x=12, y=1)],
             gear=[dict(name="home pfSense", ip="10.40.0.1", note="VM %d" % vm_home)]),
        dict(id="iot", name="IoT, CCTV & OT Wing", short="IOT", floor="iot", col=2, row=2,
             subnet="10.42.0.0/24, 10.44.0.0/24, 10.46.0.0/24",
             gateway="10.42.0.1 / 10.44.0.1 / 10.46.0.1 (home pfSense)",
             summary="VLANs 42 CCTV, 44 IoT, and 46 automation. One isolated wing.",
             basis="CCTV rule C2 and automation rule A4 deny the internet. IoT may speak to Home Assistant and is otherwise blocked from private nets (I3). The only lit corridor is the Server Room.",
             vlans=[
                 dict(id=42, name="CCTV", subnet="10.42.0.0/24", gateway="10.42.0.1"),
                 dict(id=44, name="IOT", subnet="10.44.0.0/24", gateway="10.44.0.1"),
                 dict(id=46, name="AUTOMATION", subnet="10.46.0.0/24", gateway="10.46.0.1"),
             ],
             users=[
                 _user(0, "NVR", "Hikvision NVR", "recorder", "10.42.0.10", "recording", "RTSP", "RTSP"),
                 _user(1, "lab-camera", "CT %d" % ct_cam, "camera", "10.42.0.100", "stream", "RTSP", "RTSP", vmid=ct_cam),
                 _user(2, "lab-iot", "CT %d" % ct_iot, "smart plug", "10.44.0.100", "telemetry", "MQTT", "MQTT", vmid=ct_iot),
                 _user(3, "lab-ot", "ESP32 Deye CT %d" % ct_ot, "inverter reader", "10.46.0.10", "Modbus poll", "MBUS", "MBUS", vmid=ct_ot),
             ],
             racks=[], props=plant() + [dict(kind="dome", x=12, y=1)],
             gear=[dict(name="NVR", ip="10.42.0.10", note="VLAN 42"),
                   dict(name="ESP32 Deye", ip="10.46.0.10", note="VLAN 46, no internet")]),
    ]
    for r in rooms:
        if r["id"] == "server":
            # Four cubicles plus the panel desk, clear of the rack row.
            r["desks"] = _desks(4) + [dict(x=5, y=7, w=3, h=3, user=4)]
        elif "desks" not in r:
            r["desks"] = _desks(len(r["users"]))
        r["bounds"] = _bounds(r["col"], r["row"])
        r["interior"] = _interior(r["bounds"])
        side, door = _door(r["bounds"], r["row"])
        r["door_side"] = side
        r["door"] = door
    return rooms


def payload(model):
    """Room definitions, kit segment metadata, the reachability matrix, and hall routes."""
    rooms = _rooms(model)
    ids = [r["id"] for r in rooms]
    if set(REACH) != set(ids):
        raise RuntimeError("office reachability does not match the room list")
    by = {r["id"]: r for r in rooms}
    walk = _walkable(rooms)
    matrix = {}
    blocked = {}
    for r in rooms:
        reaches = list(REACH[r["id"]])
        deny = [i for i in ids if i != r["id"] and i not in reaches]
        r["reaches"] = reaches
        r["blocked"] = deny
        routes = {}
        for dest in reaches:
            path = _route(walk, r["door"], by[dest]["door"])
            if not path:
                raise RuntimeError("no corridor from %s to %s" % (r["id"], dest))
            routes[dest] = path
        r["routes"] = routes
        matrix[r["id"]] = reaches
        blocked[r["id"]] = deny
    return dict(
        title="Virtual Office",
        phase=1,
        geometry=dict(tile=TILE, cols=WORLD_W, rows=WORLD_H, width=WORLD_W * TILE, height=WORLD_H * TILE,
                      interior_w=IW, interior_h=IH, wall=WALL, hall=HALL, margin=MARGIN),
        rooms=rooms,
        matrix=matrix,
        blocked=blocked,
        note="Simulated cubicle staff for the Virtual Office. Host bridges are not modified. The lab secrets file is not read.",
    )
