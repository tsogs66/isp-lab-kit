"""'Plug in a device' simulator: pick a switch port and a device type, get a read-only analysis of what the device
would get (VLAN, DHCP, auth), what it can reach, who can reach it (each row with the rule that decides it), risks,
and what-if variants with the planner's ordered steps. Nothing is applied.
"""
import ipaddress

from fwmodel import FlowEngine, OUT_TARGETS, IN_SOURCES, IN_PORTS, NET, IP
from planner import Planner

DEVICE_TYPES = {
    "pc": dict(label="PC / laptop", tags=False, dhcp=True, router=False, switch=False),
    "phone": dict(label="Phone (Wi-Fi client)", tags=False, dhcp=True, router=False, switch=False),
    "camera": dict(label="IP camera", tags=False, dhcp=True, router=False, switch=False),
    "server": dict(label="Server", tags=False, dhcp=False, router=False, switch=False),
    "ap": dict(label="Access point", tags=True, dhcp=True, router=False, switch=False),
    "router": dict(label="Router (own DHCP/NAT)", tags=False, dhcp=True, router=True, switch=False),
    "vlan-aware": dict(label="VLAN-aware device", tags=True, dhcp=True, router=False, switch=False),
    "switch": dict(label="Unmanaged switch", tags=False, dhcp=False, router=False, switch=True),
}

# untagged VLAN implied by plain Linux bridges / special ports
BRIDGE_NATIVE = {"labcctv": 42, "lablan": 50, "labolt": 22}
BRIDGE_ZONE = {"labjump": "setup", "labinet": "upstream", "labsync1": "sync", "labsync2": "sync"}
TAGGED_PASS = {"lablan": [55], "labpon": [20, 30, 23]}
HOME_AP_PORTS = ("P2", "P3", "P4", "P5")


class Simulator:
    def __init__(self, model, engine=None, planner=None):
        self.m = model
        self.e = engine or FlowEngine(model)
        self.p = planner or Planner(model, self.e)

    # ---------------------------------------------------------------- port profile
    def port_profile(self, bridge, port, override=None):
        sw = self.m.switch(bridge)
        if not sw:
            raise ValueError("unknown or non-lab bridge %s" % bridge)
        pp = next((p for p in sw["ports"] if p["name"] == port), None)
        if not pp:
            raise ValueError("%s has no port %s" % (sw["label"], port))
        prof = dict(bridge=bridge, port=port, switch=sw["label"], model=sw["model"], cable=pp.get("cable", ""), native=None, tagged=[], mode=pp["mode"], note="")
        if override:
            prof.update(override)
            return prof
        mode = pp["mode"]
        if mode == "access":
            prof["native"] = int(pp["vlan"])
        elif mode == "trunk":
            prof["tagged"] = [int(x) for x in pp["vlan"].replace(",", ";").split(";") if x.isdigit()]
        elif mode == "isl":
            prof["tagged"] = "all"
            prof["note"] = "ISL member: plugging anything here breaks the LACP bond (C17/C18)"
        elif mode == "free":
            prof["note"] = "Unconfigured port: in the lab an OVS port with no tag is a trunk of every VLAN with no untagged network; on the real TL-SG3428X it is VLAN 1 (unused). Nothing answers DHCP."
            prof["mode"] = "unconfigured"
        elif mode == "any":
            if bridge == "labsvc":
                prof["native"] = 60
                prof["note"] = "Proxmox vmbr0 port: guests here use tag 60 (SERVICES)"
            elif bridge == "labhome" and port in HOME_AP_PORTS:
                prof["native"], prof["tagged"], prof["mode"] = 43, [40, 44, 45], "trunk"
                prof["note"] = "AP port: native 43 (AP management), SSIDs on 40/44/45 tagged"
            else:
                prof["mode"] = "unconfigured"
                prof["note"] = "Unused port (no VLAN set): disable it or make it an access port"
        elif mode == "untagged":
            if bridge in BRIDGE_NATIVE:
                prof["native"] = BRIDGE_NATIVE[bridge]
            prof["tagged"] = TAGGED_PASS.get(bridge, [])
            if bridge.startswith("labisp"):
                prof["zone"] = "isp%s" % bridge[-1]
            if bridge in BRIDGE_ZONE:
                prof["zone"] = BRIDGE_ZONE[bridge]
            if bridge == "labpon":
                prof["mode"] = "trunk"
                prof["note"] = "PON side: subscribers are on VLAN 20 (PPPoE) / 30 (IPoE), ONUs on 23. Untagged gets nothing."
        return prof

    def _zone_for(self, prof, vlan):
        if vlan is None and prof.get("zone"):
            return self.e.zone_by_id[prof["zone"]]
        if vlan is None:
            return None
        return self.e.zone_for_vlan(vlan)

    def neighbours(self, bridge, vlan, live_nics):
        out = []
        for n in live_nics:
            if n["bridge"] != bridge and not (bridge in ("labswa", "labswb", "labsvc") and n["bridge"] in ("labswa", "labswb", "labsvc")):
                continue
            carries, _ = self.p.nic_carries(n, vlan) if vlan is not None else (n["bridge"] == bridge, "")
            if vlan is not None and self.p.bridge_kind(n["bridge"]) in ("ovs", "linux-vlan") and not (n.get("tag") == vlan or (n.get("trunks") and carries)):
                continue
            if vlan is not None and n["bridge"] != bridge and n["bridge"] == "labsvc" and vlan not in self.p.trunk_pve:
                continue
            out.append("%s %s (%s)" % (n["guest"], n["ifname"], n.get("cable") or n["bridge"]))
        return out

    # ---------------------------------------------------------------- one VLAN analysis
    def _reach(self, ip, zone):
        outbound, inbound = [], []
        for label, zid, pp, dip, host in OUT_TARGETS:
            ok, cite, blk = [], [], None
            for proto, port in pp:
                f = self.e.flow(ip, dip, proto, port, host, src_zone=zone)
                rules = " > ".join("%s %s" % (h["device"].replace(" pfSense", ""), h["rule"]) for h in f["hops"])
                if f["result"] == "allow":
                    ok.append("%s%s" % (proto, "/%d" % port if proto != "icmp" else ""))
                    cite.append(rules)
                    eg, nat, notes = f.get("egress"), f.get("nat"), f.get("notes")
                elif blk is None:
                    blk = rules + (" : " + f["hops"][-1]["note"] if f["hops"] else "")
            row = dict(target=label, zone=zid or "internet", result="reachable" if ok else "blocked", ports=ok,
                       rule=cite[0] if cite else blk, why=cite[0] if cite else blk)
            if ok and zid is None:
                row["egress"], row["nat"] = eg, nat
            outbound.append(row)
        for label, sip in IN_SOURCES:
            ok, cite, blk = [], [], None
            for proto, port in IN_PORTS:
                f = self.e.flow(sip, ip, proto, port, None)
                rules = " > ".join("%s %s" % (h["device"].replace(" pfSense", ""), h["rule"]) for h in f["hops"])
                if f["result"] == "allow":
                    ok.append("%s%s" % (proto, "/%d" % port if proto != "icmp" else ""))
                    cite.append(rules)
                elif blk is None:
                    blk = rules + (" : " + f["hops"][-1]["note"] if f["hops"] else "")
            inbound.append(dict(source=label, result="reaches me" if ok else "blocked", ports=ok, rule=cite[0] if cite else blk))
        return outbound, inbound

    def analyse_vlan(self, prof, vlan, dtype, live_nics):
        dt = DEVICE_TYPES[dtype]
        zone = self._zone_for(prof, vlan)
        res = dict(vlan=vlan, zone=zone.name if zone else None, zone_id=zone.id if zone else None)
        if not zone:
            res.update(gets=dict(summary="Nothing: no network on this VLAN/port", dhcp=None, ip=None, gateway=None, dns=None),
                       outbound=[], inbound=[], egress=None)
            return res
        if zone.id in ("pppoe",):
            ip = zone.sample
            gets = dict(summary="PPPoE only: the device must dial PPPoE (service %s) with a RADIUS user like sub1@lab" % self.m.c.get("PPPOE_SERVICE", "LAB-ISP"),
                        dhcp=zone.dhcp, ip="%s (from the RADIUS/MikroTik pool)" % ip, gateway=zone.gw, dns=zone.dns, auth="PPPoE PAP/CHAP + RADIUS (FreeRADIUS 10.60.0.36)")
        elif zone.dhcp and (dt["dhcp"] or dtype in ("ap", "vlan-aware")):
            ip = zone.sample
            gets = dict(summary="DHCP lease from %s" % zone.dhcp, dhcp=zone.dhcp, ip="%s (example from the pool)" % ip, gateway=zone.gw, dns=zone.dns)
        else:
            ip = zone.sample
            gets = dict(summary="Static address needed (%s has no DHCP)" % zone.name if not zone.dhcp else "Static (servers use fixed addresses)",
                        dhcp=zone.dhcp, ip="%s (example free address)" % ip, gateway=zone.gw, dns=zone.dns)
        gets["subnet"] = zone.cidr
        gets["auth"] = gets.get("auth") or "none in the lab: no 802.1X, no port security, no MAC filtering on the OVS/Linux bridges (production TL-SG3428X supports 802.1X and MAC-VLAN binding; the design does not enable them)"
        out, inn = self._reach(ip, zone)
        res.update(gets=gets, outbound=out, inbound=inn, sample_ip=ip)
        net_row = next((r for r in out if r["target"] == "Internet (web)"), None)
        res["egress"] = dict(gateway=net_row.get("egress"), nat=net_row.get("nat")) if net_row and net_row["result"] == "reachable" else None
        lim = []
        if zone.id in ("pppoe", "ipoe"):
            lim.append("RADIUS Mikrotik-Rate-Limit 20M/50M per subscriber (configs/freeradius/authorize.tpl)")
        lim.append("ISP sim shaping %s (lab.conf ISP_SHAPE=%s, ISP_SHAPE_MBIT)" % ("ON" if self.m.c.get("ISP_SHAPE") == "1" else "OFF", self.m.c.get("ISP_SHAPE", "0")))
        lim.append("No pfSense limiters or per-zone shaping in the kit (see the QoS tab)")
        res["limits"] = lim
        res["neighbours"] = self.neighbours(prof["bridge"], vlan if vlan is not None else None, live_nics)
        return res

    # ---------------------------------------------------------------- full analysis
    def analyse(self, req, live_nics):
        dtype = req.get("device", "pc")
        if dtype not in DEVICE_TYPES:
            raise ValueError("device must be one of %s" % ", ".join(DEVICE_TYPES))
        dt = DEVICE_TYPES[dtype]
        prof = self.port_profile(req["bridge"], req["port"], req.get("override"))
        tagged = prof["tagged"]
        tag_list = [] if tagged == "all" else list(tagged)
        primary = prof["native"]
        if primary is None and dt["tags"] and tag_list:
            primary = tag_list[0]
        if req.get("vlan") not in (None, "", "native"):
            primary = int(req["vlan"])
        main = self.analyse_vlan(prof, primary, dtype, live_nics) if (primary is not None or prof.get("zone")) else \
            dict(vlan=None, zone=None, gets=dict(summary="Nothing: %s" % (prof["note"] or "no untagged VLAN on this port"), ip=None), outbound=[], inbound=[], neighbours=[], limits=[])
        trunk = []
        if tagged == "all":
            trunk.append(dict(vlan="all", zone="every VLAN on the switches", note="ISL port"))
        else:
            for v in tag_list:
                z = self.e.zone_for_vlan(v)
                trunk.append(dict(vlan=v, zone=z.name if z else "(not in the IP plan)", readable=True,
                                  usable=dt["tags"], note="device can tag it" if dt["tags"] else "device ignores tagged frames (but still sees broadcasts? no: untagged devices drop them)"))
        risks = self._risks(prof, dtype, main, tag_list)
        res = dict(port=prof, device=dict(type=dtype, **dt), main=main, trunk=trunk, risks=risks)
        if req.get("whatif"):
            res["whatif"] = self.whatif(prof, dtype, main, req["whatif"], live_nics)
        return res

    def _risks(self, prof, dtype, main, tag_list):
        r = []
        dt = DEVICE_TYPES[dtype]
        nb = main.get("neighbours") or []
        if nb:
            r.append(dict(level="info", text="Broadcast domain neighbours (%d): %s" % (len(nb), "; ".join(nb[:8]) + (" ..." if len(nb) > 8 else "")),
                          why="Everything in the same VLAN sees this device's ARP/DHCP/mDNS and can reach it without any firewall."))
        if dt["router"]:
            r.append(dict(level="high", text="Rogue DHCP / router: if its LAN side is plugged here its DHCP server competes with %s" % ((main.get("gets") or {}).get("dhcp") or "the network's DHCP"),
                          why="Clients take the first offer they get; a second DHCP server hands out a wrong gateway and splits the network. Plug its WAN side here, never its LAN, or turn its DHCP off."))
        if dt["switch"]:
            r.append(dict(level="high", text="Loop risk: the lab bridges run without STP (LAB_RSTP=%s); two cables from the same switch create a broadcast storm" % self.m.c.get("LAB_RSTP", "0"),
                          why="Without (R)STP nothing blocks a redundant path; frames circulate forever and take the whole VLAN down. Production: enable loop detection / RSTP on the edge ports."))
        if tag_list:
            r.append(dict(level="warn" if dt["tags"] else "info", text="Trunk exposes VLANs %s to this port" % ", ".join(map(str, tag_list)),
                          why="A VLAN-aware device can join every one of them; only connect trusted infrastructure (APs, routers) to trunks."))
        if prof.get("mode") == "isl":
            r.append(dict(level="high", text="This is an ISL port (C17/C18): it belongs to the SW-A/SW-B LACP bond", why="Unplugging it halves the ISL; plugging a device here would break LACP."))
        zid = main.get("zone_id")
        if zid in ("lab", "labtest"):
            r.append(dict(level="warn", text="Known design gap: the edge routes 10.50/10.55 back via WAN1 only (lab_wan1_down, swa_down)",
                          why="If SW-A or C31 fails, VyOS sends out of WAN2 but replies still go to WAN1: the lab loses the internet."))
        if zid == "services":
            r.append(dict(level="warn", text="Rule S11b passes ICMP from 10.60.0.40 to ANY (above S10): the panel can ping every internal network",
                          why="S11b was added for the failover probe; its destination 'any' includes PRIVATE_NETS. Destination '!PRIVATE_NETS' would keep the probe working."))
        if zid == "home45":
            r.append(dict(level="info", text="Guest client isolation is an AP feature: not simulated in the lab", why="Guests on the same SSID can see each other unless the AP isolates them."))
        if zid == "mgmt":
            r.append(dict(level="warn", text="MGMT VLAN: anything plugged here is next to the switches, pfSense and Proxmox management addresses",
                          why="G3 stops MGMT devices from going anywhere, but inside VLAN 99 there is no filtering; only admin hosts .100-.109 get G1."))
        if prof.get("mode") == "unconfigured":
            r.append(dict(level="warn", text="Unconfigured port", why=prof.get("note", "")))
        return r

    # ---------------------------------------------------------------- what-if
    def whatif(self, prof, dtype, main, w, live_nics):
        kind = w.get("kind")
        v = int(w.get("vlan")) if str(w.get("vlan", "")).isdigit() else None
        if kind == "vlan" and v is not None:
            newprof = dict(prof, native=v, tagged=[], mode="access")
            alt = self.analyse_vlan(newprof, v, dtype, live_nics)
            label = "Move port %s %s to access VLAN %s" % (prof["switch"], prof["port"], v)
        elif kind in ("trunk", "tag") and v is not None:
            tg = sorted(set((prof["tagged"] if isinstance(prof["tagged"], list) else []) + [v]))
            newprof = dict(prof, tagged=tg, mode="trunk")
            alt = self.analyse_vlan(newprof, v, "vlan-aware", live_nics)
            label = "Make %s %s a trunk carrying VLAN %s (device tags it)" % (prof["switch"], prof["port"], v)
        else:
            return dict(error="what-if needs kind = vlan | trunk | tag and a VLAN number")
        before = {r["target"]: r["result"] for r in main.get("outbound", [])}
        after = {r["target"]: r["result"] for r in alt.get("outbound", [])}
        bin_ = {r["source"]: r["result"] for r in main.get("inbound", [])}
        ain = {r["source"]: r["result"] for r in alt.get("inbound", [])}
        diff = [dict(direction="out", item=k, before=before.get(k, "-"), after=after.get(k, "-")) for k in after if before.get(k) != after.get(k)]
        diff += [dict(direction="in", item=k, before=bin_.get(k, "-"), after=ain.get(k, "-")) for k in ain if bin_.get(k) != ain.get(k)]
        # ordered steps through the planner, with a stand-in test client CT (lab-guest 9745) on this switch
        z = self.e.zone_for_vlan(v)
        steps, plan = [], None
        sw_mode = "access" if kind == "vlan" else "trunk"
        steps.append(dict(title="Switch port %s %s: %s VLAN %s" % (prof["switch"], prof["port"], "access (PVID)" if sw_mode == "access" else "add tagged", v),
                          method="switch", apply=["lab (OVS/Linux bridge): set the tag/trunks on the guest NIC plugged here (qm/pct set --netN ...,tag=%s)" % v if sw_mode == "access"
                                                  else "lab: qm/pct set --netN ...,trunks=<list>;%s" % v,
                                                  "production %s: L2 FEATURES > VLAN > 802.1Q VLAN > VLAN %s: port %s %s; Port Config: PVID %s" % (prof["model"], v, prof["port"], "Untagged" if sw_mode == "access" else "Tagged", v if sw_mode == "access" else "(keep)")],
                          why="The port decides which broadcast domain the device lands in; change it before touching addressing."))
        if z and z.gw:
            sample = z.sample
            plan = self.p.plan(dict(vmid=9745, idx=0, vlan=v, ip="%s/%d" % (sample, z.net.prefixlen), gateway=z.gw, use_dhcp=bool(z.dhcp)),
                               live_nic=dict(bridge=prof["bridge"], tag=prof.get("native"), trunks=None, mac="02:1A:97:45:00:00"))
            for s in plan["steps"]:
                steps.append(dict(title=s["title"], method=s["method"], apply=s["apply"] or [s["gui"]], why=s["why"]))
        else:
            steps.append(dict(title="VLAN %s has no network in the plan" % v, method="planner",
                              apply=["Use the Port planner on the router that should own it (e.g. lab-pf-home net2) to create the subnet first"],
                              why="A VLAN without a gateway and DHCP gives the device nothing."))
        return dict(label=label, after=dict(zone=alt.get("zone"), gets=alt.get("gets")), diff=diff, steps=steps,
                    feasibility=plan["feasibility"] if plan else None)
