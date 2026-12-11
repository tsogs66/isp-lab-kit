"""Link roles and per-device access for the Topology and Cabling views.

Roles follow the kit cable plan (labmodel switches, the design cable list C01–C40, and live Proxmox NIC
placement). A lab NIC on a host bridge such as vmbr1 is an external, read-only link: it is drawn, and it is
never offered as an edit target.
"""

LEGEND = (
    ("isp", "ISP / WAN", "#ffb020"),
    ("ha", "HA / CARP Sync", "#ff4d8d"),
    ("isl", "ISL LACP", "#3df0ff"),
    ("trunk", "Core SFP+ Trunk", "#c084fc"),
    ("uplink", "Core access uplink", "#4c8dff"),
    ("pon", "Subscriber / PON", "#ff8a4a"),
    ("mgmt", "Management / OOB", "#d2c15a"),
    ("home", "Home / LAN", "#3dffb0"),
    ("external", "External Host", "#e7eef8"),
)
ROLE = {k: {"label": label, "color": color} for k, label, color in LEGEND}

TRUNK_CABLES = {"C13", "C14", "C15", "C16", "C24", "C25"}
HA_CABLES = {"C11", "C12"}
ISL_CABLES = {"C17", "C18"}
PON_CABLES = {"C21", "C22"}
MGMT_CABLES = {"C23", "C27", "C28", "C40"}
UPLINK_CABLES = {"C19", "C20", "C29", "C30", "C31", "C32"}
HOME_CABLES = {"C33", "C34", "C35", "C36", "C39"}
ISP_CABLES = {"C%02d" % n for n in range(1, 11)}
HOST_ROLE = {"isl": "isl", "svca": "trunk", "svcb": "trunk", "inet": "isp"}
HOST_CABLE = {"isl": "C17+C18", "svca": "C24", "svcb": "C25", "inet": ""}


def legend():
    return [dict(id=k, label=label, color=color) for k, label, color in LEGEND]


def classify(bridge="", cable="", tag=None, trunks=None, role="", member="", host=None):
    """One of the LEGEND ids for a live NIC or a host link."""
    br = bridge or ""
    cab = (cable or "").split("/")[0]
    role = role or ""
    member = member or ""
    if host in HOST_ROLE:
        return HOST_ROLE[host]
    if host == "isl" or cab in ISL_CABLES or role.startswith("ISL"):
        return "isl"
    if cab in TRUNK_CABLES or "SFP" in role:
        return "trunk"
    if br.startswith("vmbr") or (br and not br.startswith("lab")):
        return "external"
    if br.startswith("labisp") or br == "labinet" or cab in ISP_CABLES or role.startswith("WAN ISP") or "upstream" in role.lower():
        return "isp"
    if br.startswith("labsync") or member == "lagg1" or cab in HA_CABLES or "pfsync" in role.lower() or role.startswith("lagg1"):
        return "ha"
    if br == "labpon" or member == "bond-olt" or cab in PON_CABLES or "PON" in role or "bond-olt" in role:
        return "pon"
    if br in ("labjump", "labolt", "labsvc") or str(tag or "") == "99" or cab in MGMT_CABLES or "SETUP" in role or "OOB" in role or "out-of-band" in role.lower():
        return "mgmt"
    if cab in UPLINK_CABLES or (br in ("labswa", "labswb") and str(tag or "") in ("21", "41", "51", "52") and not trunks):
        return "uplink"
    if br in ("labhome", "labcctv", "lablan") or cab in HOME_CABLES or str(tag or "") in ("40", "42", "43", "44", "45", "46", "50", "55"):
        return "home"
    if trunks and br in ("labswa", "labswb", "labsvc"):
        return "trunk"
    return "home"


def _uniq(seq):
    out = []
    for x in seq:
        if x and x not in out:
            out.append(x)
    return out


def _vlan_names(model):
    out = {}
    if model is None:
        return out
    for v in model.ipplan.get("V") or []:
        if isinstance(v, dict) and v.get("id") is not None:
            out[str(v["id"])] = v.get("name") or ""
    return out


def _vlan_text(live, vmap):
    live = live or {}
    if live.get("trunks"):
        parts = [p.strip() for p in str(live["trunks"]).replace(",", ";").split(";") if p.strip()]
        return "trunk " + ", ".join((("%s %s" % (p, vmap.get(p, ""))).strip()) for p in parts)
    if live.get("tag") not in (None, ""):
        t = str(live["tag"])
        return ("VLAN %s %s" % (t, vmap.get(t, ""))).strip()
    return "untagged"


def _speed(model, bridge, port):
    if model is None or not bridge or not port:
        return ""
    try:
        from labmodel import port_media
        _media, speed = port_media(bridge, port)
        return speed or ""
    except Exception:
        return ""


def _tier(node):
    nid = node.get("id") or ""
    if node.get("external"):
        return 9
    if nid == "internet":
        return 0
    if nid == "br:labinet":
        return 1
    if nid.startswith("g:"):
        try:
            v = int(nid[2:])
        except ValueError:
            return 8
        if 9011 <= v <= 9015:
            return 2
        if v in (9021, 9022):
            return 4
        if v in (9031, 9041, 9051, 9799) or v in (9631, 9632, 9636, 9637, 9638, 9640, 9641):
            return 6
        if v in (9032, 9033, 9740, 9742, 9744, 9745, 9746, 9750):
            return 8
        return 9
    br = nid[3:] if nid.startswith("br:") else ""
    if br.startswith("labisp"):
        return 3
    if br.startswith("labsync"):
        return 4
    if br in ("labswa", "labswb", "labsvc"):
        return 5
    if br in ("labpon", "labolt", "labhome", "labcctv", "lablan"):
        return 7
    if br == "labjump":
        return 8
    return 7


def _blurb(node, guest):
    nid = node.get("id") or ""
    name = ((guest or {}).get("name") or (node.get("label") or nid)).split("\n")[0]
    role = (guest or {}).get("role") or ""
    if node.get("external") or (nid.startswith("br:") and (nid[3:].startswith("vmbr") or node.get("external"))):
        return (
            "Read-only host bridge %s. A lab NIC is plugged here, so the map keeps the node. Network Builder does not edit it." % name,
            ["Stays on this Proxmox host bridge", "Cable moves onto vmbr* are refused"],
        )
    if name == "lab-wifi5soft":
        return (
            "External Wi-Fi VM. Its only NIC is on the host bridge vmbr1, drawn read-only so Topology does not go blank.",
            ["Whatever vmbr1 bridges on the Proxmox host", "Not a lab switch, not a kit cable, no VLAN plan"],
        )
    switch = {
        "labswa": (
            "Core switch SW-A. LACP ISL to SW-B (C17+C18) carries every VLAN. Edge SFP+ trunks, the BNG, home and lab uplinks, and one Proxmox bond member land here.",
            ["All core VLANs across the ISL to SW-B", "Edge pfSense lagg0 on the SFP+ trunks", "BNG VLAN 21, home VLAN 41, lab VLAN 51", "Proxmox bond0 member C24 (VLAN 60 and 99)"],
        ),
        "labswb": (
            "Core switch SW-B. Second ISL member and the standby SFP+ trunks. BNG, home and lab backup uplinks, the admin port, and the other Proxmox bond member land here.",
            ["All core VLANs across the ISL to SW-A", "Edge pfSense standby SFP+", "BNG VLAN 21, home VLAN 41, lab VLAN 52", "Admin VLAN 99 and Proxmox bond0 member C25"],
        ),
        "labsvc": (
            "Proxmox services bridge. Stands in for production vmbr0 plus bond0. Service CTs use VLAN 60. Bond members are C24 on SW-A P4 and C25 on SW-B P4.",
            ["VLAN 60 services (RADIUS, GenieACS, panel, SmokePing, Uptime Kuma, cloudflared)", "Edge gateway 10.60.0.1", "Trunk 60 and 99 toward SW-A and SW-B"],
        ),
        "labpon": (
            "OLT and PON. VLAN 20 (PPPoE), 30 (IPoE) and 23 (ONU management) pass tagged. MikroTik bond-olt lands on GE1 and GE2.",
            ["Subscribers on VLAN 20 and 30", "ONU management VLAN 23", "BNG bond-olt and the subscriber simulator"],
        ),
        "labolt": (
            "OLT out-of-band port. VLAN 22 untagged, 10.22.0.0/29, between the MikroTik and the OLT stub.",
            ["OLT management only", "Not a subscriber data path"],
        ),
        "labhome": (
            "Home switch (TL-SG2210MP). Trunk from home pfSense, access ports for trusted, IoT, guest and automation, AP ports for the SSIDs.",
            ["VLANs 40, 43, 44, 45 and 46", "Home pfSense is the gateway", "No direct path to the lab or to subscribers"],
        ),
        "labcctv": (
            "CCTV switch. Every port is VLAN 42 untagged. Uplink is home pfSense LAN4.",
            ["Cameras on 10.42.0.0/24", "Home pfSense is the gateway"],
        ),
        "lablan": (
            "Lab switch. VLAN 50 untagged, VLAN 55 tagged through to VyOS.",
            ["Lab PCs on 10.50.0.0/24 and 10.55.0.0/24", "VyOS is the gateway"],
        ),
        "labinet": (
            "Host NAT toward the internet. The only way out of the lab. Private destinations are dropped.",
            ["ISP upstream simulators", "The real internet via the Proxmox host NAT"],
        ),
        "labjump": (
            "Lab-only setup network. SSH and the GUIs use it. It does not exist in the production cable plan.",
            ["The Proxmox host", "No production traffic"],
        ),
    }
    if nid.startswith("br:"):
        br = nid[3:]
        if br in switch:
            return switch[br]
        if br.startswith("labisp") and br[-1:].isdigit():
            n = int(br[-1:])
            return (
                "ISP%d modem LAN. Untagged 192.168.%d.0/24. LAN1 goes to pfSense MAIN, LAN2 to BACKUP." % (n, 10 + n),
                ["Edge WAN ISP%d" % n, "Modem gateway .1 and the CARP VIP .2", "Upstream simulator lab-isp%d" % n],
            )
        if br.startswith("labsync"):
            return (
                "Direct SYNC cable between pfSense MAIN and BACKUP. pfsync and XMLRPC on lagg1 (10.100.0.0/29). Not a path for user traffic.",
                ["CARP state and XMLRPC config sync", "The other edge unit"],
            )
        return (node.get("note") or "Lab bridge.", ["Connections on this bridge are listed below"])
    guest_blurb = {
        "lab-pf-main": (
            "Edge pfSense MAIN, CARP master. Five ISP WANs, two SYNC cables to BACKUP, and an SFP+ LACP trunk into SW-A and SW-B.",
            ["Internet through ISP1–ISP5 gateway groups", "Core VLANs 21, 41, 51, 52, 60 and 99 on lagg0", "HA state with lab-pf-backup on 10.100.0.0/29", "BNG, home, lab and the service network via the core"],
        ),
        "lab-pf-backup": (
            "Edge pfSense BACKUP. Same WANs, SYNC and SFP+ trunk as MAIN. CARP backup until MAIN demotes.",
            ["The same ISP WANs and core VLANs as MAIN", "pfsync and XMLRPC with MAIN", "Takes the CARP VIPs if MAIN's links drop"],
        ),
        "lab-mt-bng": (
            "MikroTik BNG. Uplink is VLAN 21 (bond-up to SW-A and SW-B). Subscribers sit on bond-olt (VLAN 20, 30 and 23). OLT management is the OOB port.",
            ["PPPoE VLAN 20 and IPoE VLAN 30", "ONU management VLAN 23", "OLT OOB 10.22.0.0/29", "Edge CARP VIP 10.21.0.1, then the internet", "RADIUS on VLAN 60 via the edge"],
        ),
        "lab-pf-home": (
            "Home pfSense. WAN is VLAN 41 to the core (lagg0). LAN trunk is 40, 43, 44, 45 and 46. CCTV is VLAN 42 untagged.",
            ["Home VLANs 40–46 and their DHCP", "Edge via 10.41.0.1", "CCTV cameras on 10.42.0.0/24"],
        ),
        "lab-vyos-er7206": (
            "Lab router (VyOS, ER7206 faceplate). WAN1 is VLAN 51, WAN2 is VLAN 52, LAN is VLAN 50 and 55.",
            ["Lab LAN 10.50.0.0/24 and 10.55.0.0/24", "Edge via 10.51.0.1 (WAN1) and 10.52.0.1 (WAN2)", "WAN2 has no return route in the kit (known gap)"],
        ),
        "lab-subsim": (
            "Subscriber simulator on the PON. PPPoE on VLAN 20, ONU and CPE simulators on VLAN 23.",
            ["The BNG PPPoE server and IPoE pool", "ONU management VLAN 23", "The internet only after the BNG and the edge NAT"],
        ),
        "lab-olt": (
            "OLT management stub on 10.22.0.2. It answers the MikroTik OOB port and nothing else.",
            ["MikroTik 10.22.0.1", "No subscriber traffic"],
        ),
        "lab-admin": (
            "OOB admin laptop. VLAN 99 on SW-B, plus the lab-only setup NIC.",
            ["Management VLAN 99 and the edge GUI addresses", "The setup net toward the host", "Not a path for home, lab or subscriber traffic"],
        ),
        "lab-home-pc": ("Home PC on VLAN 40 (trusted). Gateway is home pfSense 10.40.0.1.", ["Home trusted VLAN 40", "The internet only if home pfSense and the edge allow it"]),
        "lab-camera": ("Camera on the CCTV switch, VLAN 42. Gateway is home pfSense 10.42.0.1.", ["Other CCTV hosts on 10.42.0.0/24", "Home pfSense, not the core, is the next hop"]),
        "lab-iot": ("IoT client on VLAN 44 (AP SSID). Gateway is home pfSense.", ["Home IoT VLAN 44", "Other home zones only where home pfSense allows"]),
        "lab-guest": ("Guest Wi-Fi client on VLAN 45. Gateway is home pfSense.", ["Home guest VLAN 45", "Internet via home pfSense, isolated from trusted and IoT"]),
        "lab-ot": ("Automation client on VLAN 46, via the OT switch (C36). Gateway is home pfSense.", ["Home automation VLAN 46"]),
        "lab-lab-pc": ("Lab PC on VLAN 50. Gateway is VyOS 10.50.0.1.", ["Lab LAN 10.50.0.0/24", "VyOS, then the edge on VLAN 51"]),
    }
    if name in guest_blurb:
        return guest_blurb[name]
    if name.startswith("lab-isp"):
        return (role or name, ["Its modem LAN and the host NAT toward the internet", "Edge pfSense WAN on the same modem"])
    tags = []
    if guest:
        for n in guest.get("nics") or []:
            t = (n.get("live") or {}).get("tag")
            if t not in (None, ""):
                tags.append(str(t))
    if "60" in tags:
        return (role or name, ["Other VLAN 60 service CTs", "Edge gateway 10.60.0.1", "Not on the subscriber, home or lab LANs"])
    if role:
        return (role, ["The VLANs and peers listed under connections"])
    return ("Lab device.", ["The live NICs are listed under connections"])


def _port_text(nid, pn):
    pn = pn or {}
    guest_side = pn.get("ifname") or ""
    sw_side = pn.get("port") or ""
    if str(nid).startswith("br:"):
        return sw_side or guest_side
    return " → ".join(p for p in (guest_side, sw_side) if p)


def decorate(nodes, edges, inv, model):
    """Fill role, color and access on a topology graph. Every edge keeps its endpoints."""
    by = {n.get("id"): n for n in nodes if n.get("id")}
    guests = {g.get("vmid"): g for g in (inv or {}).get("guests") or []}
    vmap = _vlan_names(model)
    for e in edges:
        g = guests.get(e.get("vmid")) if e.get("vmid") is not None else None
        nic = None
        if g is not None and e.get("idx") is not None:
            nic = next((n for n in g.get("nics") or [] if n.get("idx") == e.get("idx")), None)
        pn = (nic or {}).get("planned") or {}
        live = (nic or {}).get("live") or {}
        br = live.get("bridge") or ""
        if not br:
            for end in (e.get("target"), e.get("source")):
                if str(end or "").startswith("br:"):
                    br = str(end)[3:]
                    break
        external = bool((by.get(e.get("source")) or {}).get("external") or (by.get(e.get("target")) or {}).get("external"))
        if e.get("host"):
            role = HOST_ROLE.get(e.get("id"), "trunk")
        elif external or br.startswith("vmbr"):
            role = "external"
        else:
            role = classify(br, cable=pn.get("cable") or "", tag=live.get("tag"), trunks=live.get("trunks"),
                            role=pn.get("role") or "", member=pn.get("member_of") or "")
        meta = ROLE[role]
        e["role"] = role
        e["role_label"] = meta["label"]
        e["color"] = meta["color"]
        e["cable"] = pn.get("cable") or HOST_CABLE.get(e.get("id"), "")
        if nic is not None:
            e["vlan"] = _vlan_text(live, vmap)
        e["speed"] = _speed(model, br, pn.get("port") or "")
        if e.get("host") and e.get("id") in ("isl", "svca", "svcb"):
            e["speed"] = e.get("speed") or "10G SFP+"
    for n in nodes:
        n["access"] = _access(n, edges, by, guests, vmap)
    return legend()


def _access(node, edges, by, guests, vmap):
    nid = node.get("id")
    g = guests.get(node.get("vmid")) if node.get("vmid") is not None else None
    conns, upstream, downstream, peers = [], [], [], []
    vlans, networks = [], []
    my = _tier(node)
    for e in edges:
        if e.get("source") != nid and e.get("target") != nid:
            continue
        other = e.get("target") if e.get("source") == nid else e.get("source")
        on = by.get(other) or {}
        peer = ((on.get("label") or other or "").split("\n") or [""])[0]
        og = guests.get(e.get("vmid")) if e.get("vmid") is not None else None
        nic = None
        if og is not None and e.get("idx") is not None:
            nic = next((n for n in og.get("nics") or [] if n.get("idx") == e.get("idx")), None)
        pn = (nic or {}).get("planned") or {}
        conns.append(dict(
            id=e.get("id"), peer=peer, peer_id=other, cable=e.get("cable") or "",
            port=_port_text(nid, pn), vlan=e.get("vlan") or "", role=e.get("role") or "",
            role_label=e.get("role_label") or "", color=e.get("color") or "",
            state=e.get("state") or "up", speed=e.get("speed") or "",
        ))
        label = peer
        if e.get("role") == "external":
            if str(nid).startswith("br:"):
                downstream.append(label)
            else:
                upstream.append(label + " (host bridge)")
        elif e.get("role") == "ha":
            peers.append(label + " (HA / CARP)")
        elif e.get("role") == "isl":
            peers.append(label + " (ISL)")
        else:
            ot = _tier(on or {"id": other})
            if ot < my:
                upstream.append(label)
            elif ot > my:
                downstream.append(label)
            else:
                peers.append(label)
    if g:
        for n in g.get("nics") or []:
            pn = n.get("planned") or {}
            live = n.get("live") or {}
            for a in pn.get("addrs") or []:
                if not isinstance(a, dict):
                    continue
                ip = a.get("ip") or ""
                if not ip:
                    continue
                networks.append((("%s %s" % (ip, a.get("label") or "")).strip()))
            if live.get("tag") not in (None, ""):
                t = str(live["tag"])
                vlans.append((("%s %s" % (t, vmap.get(t, ""))).strip()))
            elif live.get("trunks"):
                for part in str(live["trunks"]).replace(",", ";").split(";"):
                    part = part.strip()
                    if part:
                        vlans.append((("%s %s" % (part, vmap.get(part, ""))).strip()))
    elif str(nid).startswith("br:"):
        for c in conns:
            if c.get("vlan") and c["vlan"] not in ("untagged",):
                vlans.append(c["vlan"].replace("VLAN ", "").replace("trunk ", ""))
    summary, reaches = _blurb(node, g)
    return dict(
        summary=summary, connections=conns, vlans=_uniq(vlans), networks=_uniq(networks)[:16],
        upstream=_uniq(upstream), downstream=_uniq(downstream), peers=_uniq(peers), reaches=reaches,
    )


def external_switches(inv, model):
    """Read-only faceplates for host bridges a lab NIC is actually plugged into (vmbr1, …)."""
    groups = {}
    for g in (inv or {}).get("guests") or []:
        for n in g.get("nics") or []:
            br = ((n.get("live") or {}).get("bridge")) or ""
            if not br or (model is not None and model.switch(br)):
                continue
            groups.setdefault(br, []).append((g, n))
    out = []
    meta = ROLE["external"]
    for br in sorted(groups):
        ports = []
        for i, (g, n) in enumerate(groups[br], 1):
            live = n.get("live") or {}
            pn = n.get("planned") or {}
            occ = dict(
                vmid=g.get("vmid"), name=g.get("name"), kind=g.get("kind"), idx=n.get("idx"), key=n.get("key"),
                status=g.get("status"), link_down=bool(live.get("link_down")), tag=live.get("tag"),
                trunks=live.get("trunks"), ifname=pn.get("ifname") or live.get("name") or n.get("key"),
                cable=pn.get("cable") or "", mismatches=list(n.get("mismatches") or []),
                role="external", role_label=meta["label"], color=meta["color"],
            )
            ports.append(dict(
                name="P%d" % i, mode="external", vlan="", cable=occ["cable"],
                host="Read-only host bridge %s. Network Builder does not edit it." % br,
                occupant=occ, media="virtual", speed="host", external=True,
            ))
        out.append(dict(
            bridge=br, label="%s / external host" % br, kind="external", model="host bridge (read-only)",
            rows=1, vlan_aware=False, external=True, ports=ports, catalog=None, conflicts=[],
            note="Read-only host bridge %s. Not a lab switch: cable edits still refuse vmbr*." % br,
        ))
    return out
