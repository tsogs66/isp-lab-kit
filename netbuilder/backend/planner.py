"""Port planner: a rules engine over the lab model. It never applies anything; it returns a PLAN
(feasibility + ordered steps with the exact method per device type + why + verify + rollback) that can be saved
as a scenario YAML (same format as netbuilder/scenarios/*.yaml) for the later scenario runner.
"""
import datetime
import ipaddress
import re

from fwmodel import FlowEngine, Zone, NET, IP

OVS_GROUP_LINKS = None


def _vl(s):
    return [int(x) for x in re.split(r"[;,]", s or "") if x.strip().isdigit()]


class Planner:
    def __init__(self, model, engine=None):
        self.m = model
        self.e = engine or FlowEngine(model)
        c = model.c
        self.swa, self.swb, self.svc = c.get("BR_SWA", "labswa"), c.get("BR_SWB", "labswb"), c.get("BR_SVC", "labsvc")
        self.trunk_pve = _vl(c.get("TRUNK_PVE", "60,99"))

    # ------------------------------------------------------------------ L2 helpers
    def bridge_kind(self, br):
        s = self.m.switch(br)
        return s["kind"] if s else "linux"

    def nic_carries(self, nic, vlan):
        """Does this NIC (bridge/tag/trunks) carry VLAN tagged traffic for 'vlan'? -> (bool, why)"""
        k = self.bridge_kind(nic["bridge"])
        if k in ("ovs", "linux-vlan"):
            if nic.get("tag"):
                return int(nic["tag"]) == vlan, "access port tag %s" % nic["tag"]
            if nic.get("trunks"):
                return vlan in _vl(nic["trunks"]), "trunk %s" % nic["trunks"]
            if k == "ovs":
                return True, "OVS port without tag/trunks carries every VLAN"
            return False, "VLAN-aware Linux bridge port without tag/trunks is untagged only"
        return True, "Linux bridge without VLAN filtering passes every tag"

    def l2_path(self, br_a, br_b, vlan):
        """Links between two bridges and whether they carry the VLAN. -> list of (link, ok, detail)"""
        links = []
        if br_a == br_b:
            return links
        ovs = {self.swa, self.swb, self.svc}
        if br_a not in ovs or br_b not in ovs:
            return [("no L2 link between %s and %s" % (br_a, br_b), False, "different switches with no cable between them")]
        if {br_a, br_b} == {self.swa, self.swb}:
            return [("ISL C17/C18 (LACP isl-a/isl-b)", True, "all VLANs")]
        # one end is labsvc: crosses the Proxmox bond0 trunk (C24 to SW-A P4 / C25 to SW-B P4)
        ok = vlan in self.trunk_pve
        links.append(("Proxmox bond0 trunk C24/C25 (svca1/svcb1, TRUNK_PVE=%s)" % ";".join(map(str, self.trunk_pve)), ok,
                      "carries %s" % ",".join(map(str, self.trunk_pve))))
        return links

    def owners_of(self, ip):
        out = []
        for g in self.m.guests:
            for n in g["nics"]:
                for a in n["addrs"]:
                    if a["ip"].split("/")[0] == ip:
                        out.append((g, n, a))
        return out

    # ------------------------------------------------------------------ main entry
    def plan(self, req, live_nic=None):
        vmid = int(req["vmid"])
        g = self.m.by_id.get(vmid)
        issues, steps, verify, rollback, path = [], [], [], [], []

        def issue(code, sev, msg, why=""):
            issues.append(dict(code=code, severity=sev, msg=msg, why=why))

        if not g:
            issue("not_lab", "blocker", "Guest %s is not a lab guest" % vmid, "The app only plans for lab-* guests 9000-9799.")
            return self._wrap(req, None, issues, steps, verify, rollback, path)
        idx = int(req.get("idx", 0))
        pn = next((n for n in g["nics"] if n["idx"] == idx), None)
        nic = dict(pn or {})
        if live_nic:
            nic.update({k: live_nic.get(k) for k in ("bridge", "tag", "trunks", "mac") if live_nic.get(k) is not None or k in ("tag", "trunks")})
        if not nic:
            issue("no_nic", "blocker", "%s has no net%d" % (g["name"], idx))
            return self._wrap(req, g, issues, steps, verify, rollback, path)
        vlan = int(req["vlan"]) if str(req.get("vlan", "")).strip() not in ("", "0", "None") else None
        try:
            ifc = ipaddress.ip_interface(req["ip"].strip())
        except Exception:
            issue("bad_ip", "blocker", "'%s' is not an IP/prefix like 10.70.0.1/24" % req.get("ip"))
            return self._wrap(req, g, issues, steps, verify, rollback, path)
        subnet = ifc.network
        ip = str(ifc.ip)
        gw = (req.get("gateway") or "").strip()
        mtu = int(req.get("mtu") or 1500)
        dns = (req.get("dns") or "").strip()
        dhcp = req.get("dhcp") or {}
        desc = (req.get("description") or "").strip() or ("VLAN%s" % vlan if vlan else "NEW")
        router_types = ("pfsense", "vyos", "routeros")
        mode = req.get("mode") or ("router" if g["dtype"] in router_types and (not gw or gw == ip) else "host")
        req["mode"] = mode

        # ---------------- addressing checks
        vplan = self.m.vlan_plan()
        same = None
        for v in vplan.values():
            n = NET(v["sub"])
            if n.overlaps(subnet):
                if vlan is not None and v["id"] == str(vlan) and n == subnet:
                    same = v
                else:
                    issue("subnet_overlap", "blocker", "%s overlaps %s %s (VLAN %s)" % (subnet, v["sub"], v["name"], v["id"]),
                          "Two networks with overlapping ranges make routing ambiguous: the edge can only have one route for an address.")
        for cidr, label in self.m.lab_only_nets():
            if NET(cidr).overlaps(subnet):
                issue("subnet_overlap", "blocker", "%s overlaps the lab-only %s (%s)" % (subnet, label, NET(cidr)), "The host owns that network.")
        if vlan is not None:
            for v in vplan.values():
                if v["id"] == str(vlan) and NET(v["sub"]) != subnet:
                    issue("vlan_in_use", "blocker", "VLAN %s is already %s %s" % (vlan, v["name"], v["sub"]),
                          "One VLAN = one subnet in this design; reusing the tag would join that broadcast domain.")
        used = self.m.used_ips()
        if ip in used:
            issue("ip_in_use", "blocker", "%s is already used by %s" % (ip, used[ip]), "A duplicate IP breaks ARP for both devices.")
        if subnet.prefixlen < 31 and ifc.ip in (subnet.network_address, subnet.broadcast_address):
            issue("ip_reserved", "blocker", "%s is the network or broadcast address of %s" % (ip, subnet))
        if gw and mode == "host":
            try:
                if IP(gw) not in subnet:
                    issue("gw_outside", "blocker", "Gateway %s is outside %s" % (gw, subnet), "A host can only ARP for a gateway inside its own subnet.")
            except ValueError:
                issue("bad_gw", "blocker", "Gateway '%s' is not an IP address" % gw)
        if same and same.get("dhcp") and mode == "host":
            lo, hi = map(IP, same["dhcp"])
            if lo <= ifc.ip <= hi:
                issue("in_dhcp_pool", "warn", "%s is inside the DHCP pool %s-%s of %s" % (ip, lo, hi, same["name"]),
                      "The DHCP server may hand the same address to another client. Pick an address outside the pool or reserve it.")
        if mtu > 1500:
            issue("mtu", "warn", "MTU %d > 1500: every hop (VM NIC mtu=, OVS ports, the far end) must allow it; the ISL veths are 1600" % mtu,
                  "A bigger MTU on one side only causes silent drops of large packets (PMTU black hole).")
        if mtu < 1280:
            issue("mtu", "warn", "MTU %d is below 1280 (IPv6 minimum)" % mtu)
        if dhcp.get("enable") and mode == "router":
            try:
                lo, hi = IP(dhcp["start"]), IP(dhcp["end"])
                if lo not in subnet or hi not in subnet or lo > hi:
                    issue("dhcp_range", "blocker", "DHCP range %s-%s is not inside %s" % (lo, hi, subnet))
                elif lo <= ifc.ip <= hi:
                    issue("dhcp_range", "blocker", "The router address %s is inside its own DHCP range" % ip)
            except Exception:
                issue("dhcp_range", "blocker", "DHCP start/end missing or invalid")

        # ---------------- L2: does the VLAN reach this port, and the gateway?
        k = self.bridge_kind(nic["bridge"])
        carries, why = self.nic_carries(nic, vlan) if vlan is not None else (True, "untagged")
        new_net = None
        cur = self._net_string(g, nic)
        if vlan is not None and not carries:
            if nic.get("trunks"):
                new_trunks = ";".join(str(x) for x in sorted(set(_vl(nic["trunks"]) + [vlan])))
                new_net = self._replace(cur, trunks=new_trunks)
                issue("vlan_not_on_trunk", "change", "net%d (%s on %s) is a trunk of %s: VLAN %d is not on it" % (idx, nic["ifname"], nic["bridge"], nic["trunks"], vlan),
                      "A VLAN-aware bridge drops frames whose tag is not in the port's trunk list.")
            elif nic.get("tag") and mode == "host":
                new_net = self._replace(cur, tag=vlan)
                issue("vlan_retag", "change", "net%d is an access port of VLAN %s; it will be retagged to %d" % (idx, nic["tag"], vlan),
                      "An access port carries exactly one VLAN; the guest's current network on VLAN %s stops working." % nic["tag"])
            elif nic.get("tag"):
                new_net = self._replace(cur, tag=None, trunks="%s;%d" % (nic["tag"], vlan))
                issue("access_to_trunk", "warn", "net%d is access VLAN %s; a router needs a trunk (%s;%d) and the existing IP must move to a VLAN sub-interface" % (idx, nic["tag"], nic["tag"], vlan),
                      "Without that, the untagged traffic the device sends today would be dropped.")
            else:
                new_net = self._replace(cur, trunks=str(vlan))
                issue("vlan_not_on_trunk", "change", "net%d on the VLAN-aware %s has no tag/trunks: VLAN %d is not carried" % (idx, nic["bridge"], vlan))
        path.append("net%d %s -> %s (%s): %s" % (idx, nic["ifname"], nic["bridge"], k, why))

        gw_owner = None
        if mode == "host" and gw:
            owners = self.owners_of(gw)
            if not owners:
                z = self.e.zone_of(gw)
                if z.gw == gw and z.router != "edge":
                    path.append("gateway %s = %s (%s)" % (gw, z.name, z.router))
                else:
                    issue("gw_unknown", "warn", "No device in the plan owns %s" % gw, "Nothing will answer ARP for the gateway unless you add it.")
            for og, on, oa in owners:
                if og["vmid"] == vmid:
                    continue
                gw_owner = (og, on, oa)
                ok_nic, w2 = self.nic_carries(on, vlan) if vlan is not None else (True, "")
                if not ok_nic:
                    issue("vlan_not_on_trunk", "change", "Gateway %s on %s net%d (%s) does not carry VLAN %d (%s)" % (gw, og["name"], on["idx"], on.get("cable") or on["bridge"], vlan, w2))
                for link, ok, det in self.l2_path(nic["bridge"], on["bridge"], vlan if vlan is not None else 0):
                    path.append("%s: %s" % (link, "carries VLAN %s" % vlan if ok else "MISSING VLAN %s" % vlan))
                    if not ok:
                        issue("vlan_not_on_trunk", "change" if "bond0" in link else "blocker",
                              "%s does not carry VLAN %s on the way to the gateway %s (%s)" % (link, vlan, gw, og["name"]),
                              "Every switch link between the port and the gateway must carry the VLAN, or ARP for the gateway never arrives.")
                path.append("gateway %s = %s %s (%s)" % (gw, og["name"], oa.get("label", ""), on.get("cable") or on["bridge"]))

        # ---------------- L3: routes, firewall, NAT, DNS ACL (router mode = a NEW network behind this device)
        upstream = None
        new_zone = None
        if mode == "router" and not same:
            rtype = g["dtype"]
            if g["name"] == "lab-pf-home":
                upstream = dict(router="home", via="10.41.0.4", gwname="TR_HOME_GW", iface="TR_HOME")
            elif rtype == "vyos":
                upstream = dict(router="vyos", via="10.51.0.4", gwname="TR_LAB1_GW", iface="TR_LAB1")
            elif rtype == "routeros":
                upstream = dict(router="mt", via="10.21.0.4", gwname="TR_MT_GW", iface="TR_MT")
            elif rtype == "pfsense":
                upstream = dict(router="edge", via=None, gwname=None, iface=desc.upper())
            new_zone = Zone(id="new", name="%s %s" % (desc, subnet), cidr=str(subnet), net=subnet, router=upstream["router"] if upstream else "edge",
                            filt=desc.upper(), edge_if=(upstream or {}).get("iface"), vlan=vlan, gw=ip, self_ips=[ip])
            if upstream and upstream["via"]:
                covered = any(subnet.subnet_of(NET(r)) for r in self.m.edge_routes)
                if not covered:
                    issue("route_missing", "change", "The edge has no static route for %s (needs %s via %s %s)" % (subnet, subnet, upstream["gwname"], upstream["via"]),
                          "Without it the edge sends replies for %s to its default gateway (the internet)." % subnet)
                if upstream["router"] == "vyos":
                    issue("known_gap", "warn", "Known design gap: the edge routes lab networks via WAN1 (10.51.0.4) only; if SW-A or C31 fails the new network loses return traffic (lab_wan1_down, swa_down)")
            # firewall walk with the new zone in place
            self.e.extra_zones = [new_zone]
            try:
                f = self.e.flow(str(list(subnet.hosts())[min(99, subnet.num_addresses - 3)]), "8.8.8.8", "tcp", 443)
            finally:
                self.e.extra_zones = []
            for h in f["hops"]:
                path.append("internet test: %s %s rule %s -> %s" % (h["device"], h["iface"], h["rule"], h["action"]))
            if g["dtype"] == "pfsense":
                issue("fw_router_missing", "change", "%s has no rules on the new interface %s yet: pfSense blocks everything by default" % (g["name"], desc.upper()),
                      "Each new pfSense interface starts with an implicit deny; you add exactly what the network may do.")
            if upstream and upstream["router"] != "edge":
                edge_hop = next((h for h in f["hops"] if h["device"] == "edge pfSense"), None)
                if edge_hop is None or edge_hop["action"] != "pass":
                    rid = [r["id"] for r in self.m.edge_rules if r["interface"] == upstream["iface"] and "pass" in r["action"] and (r.get("gateway") or "default") != "default"]
                    blk = [r["id"] for r in self.m.edge_rules if r["interface"] == upstream["iface"] and r["action"].startswith("block") and "PRIVATE_NETS" in r.get("destination", "")]
                    issue("fw_edge_missing", "change", "Edge %s rules do not pass %s to the internet (%s). Add it to the source of %s, and to the internal block %s" % (
                        upstream["iface"], subnet, edge_hop["rule"] if edge_hop else "default deny", ",".join(rid) or "a new pass rule", ",".join(blk) or "(none)"),
                        "The edge filters on the transit interface by source network; a network it does not know is dropped. Adding it to the block rule too keeps the new network out of the core.")
            if not any(subnet.subnet_of(NET(x)) for x in ("10.0.0.0/8", "100.64.0.0/10")):
                issue("nat_missing", "change", "Edge outbound NAT (Hybrid) only covers 10.0.0.0/8 and 100.64.0.0/10: add a mapping for %s on every ISP" % subnet,
                      "Private addresses must be translated to the ISP CARP VIP or replies never come back.")
            else:
                path.append("NAT: covered by the edge Hybrid outbound mappings (10.0.0.0/8 -> ISP CARP VIPs)")
            if not any(subnet.subnet_of(NET(x)) for x in ("10.0.0.0/8", "100.64.0.0/10")):
                issue("dns_acl", "change", "DNS Resolver access list LAB_INTERNAL does not include %s" % subnet)
            if g["dtype"] == "pfsense" and upstream and upstream["router"] == "edge":
                issue("ha_pair", "warn", "Edge interface: create it on MAIN and BACKUP (VLANs, interfaces and IPs are NOT synced by XMLRPC) plus a CARP VIP",
                      "The pair must look identical or CARP failover drops the network.")

        if mode == "host" and not [i for i in issues if i["severity"] == "blocker"]:
            f = self.e.flow(ip, "8.8.8.8", "tcp", 443)
            last = f["hops"][-1] if f["hops"] else {}
            path.append("internet test from %s: %s" % (ip, " -> ".join("%s %s %s" % (h["device"], h["rule"], h["action"]) for h in f["hops"])))
            if f["result"] != "allow":
                issue("fw_host_blocked", "warn", "From %s the internet is blocked by %s %s (%s)" % (ip, last.get("device"), last.get("rule"), last.get("note", "")[:90]),
                      "The zone's firewall policy applies to every address in it; ask whether this device should be in that zone at all.")
        # ---------------- build ordered steps
        self._steps(req, g, nic, idx, vlan, ifc, subnet, gw, mtu, dns, dhcp, desc, mode, cur, new_net, upstream, issues, steps, verify, rollback, gw_owner)
        return self._wrap(req, g, issues, steps, verify, rollback, path)

    # ------------------------------------------------------------------ helpers
    def _net_string(self, g, nic):
        if nic.get("raw"):
            return nic["raw"]
        if g["kind"] == "vm":
            s = "virtio=%s,bridge=%s,firewall=0" % (nic["mac"], nic["bridge"])
        else:
            s = "name=%s,bridge=%s,firewall=0,hwaddr=%s" % (nic.get("ct_name") or "eth0", nic["bridge"], nic["mac"])
        if nic.get("tag"):
            s += ",tag=%s" % nic["tag"]
        if nic.get("trunks"):
            s += ",trunks=%s" % nic["trunks"]
        return s

    def _replace(self, cur, tag="keep", trunks="keep"):
        from adapters import set_net_fields
        return set_net_fields(cur, tag=tag, trunks=trunks)

    def _steps(self, req, g, nic, idx, vlan, ifc, subnet, gw, mtu, dns, dhcp, desc, mode, cur, new_net, upstream, issues, steps, verify, rollback, gw_owner):
        cmd = "qm" if g["kind"] == "vm" else "pct"
        D = desc.upper().replace(" ", "_")
        ip = str(ifc.ip)
        n = [0]

        def step(title, device, method, commands, why, rb=None, gui=None, check=None):
            n[0] += 1
            steps.append(dict(id="s%d" % n[0], title=title, device=device, method=method, apply=commands, gui=gui or "", why=why,
                              verify=check or "", rollback=rb or []))

        codes = {i["code"] for i in issues}
        # 1. Proxmox NIC
        if g["kind"] == "ct" and mode == "host":
            parts = self._replace(cur, tag=vlan if vlan else None, trunks=None) if vlan else cur
            parts = re.sub(r",?ip=[^,]*", "", parts)
            parts = re.sub(r",?gw=[^,]*", "", parts)
            ipval = "dhcp" if req.get("use_dhcp") else str(ifc)
            newv = parts + ",ip=%s" % ipval + (",gw=%s" % gw if gw and ipval != "dhcp" else "") + (",mtu=%d" % mtu if mtu != 1500 else "")
            step("Proxmox: set %s net%d (bridge/VLAN/IP)" % (g["name"], idx), "Proxmox host", "proxmox-cli",
                 ["pct set %d --net%d %s" % (g["vmid"], idx, newv)] + (["pct set %d --nameserver %s" % (g["vmid"], dns)] if dns else []),
                 "The container's NIC lives in its Proxmox config: tag and IP are set here first so the CT joins the right VLAN with the right address.",
                 rb=["pct set %d --net%d %s" % (g["vmid"], idx, cur)])
        elif new_net:
            step("Proxmox: carry VLAN %s on %s net%d" % (vlan, g["name"], idx), "Proxmox host", "proxmox-cli",
                 ["%s set %d --net%d %s" % (cmd, g["vmid"], idx, new_net + (",mtu=%d" % mtu if mtu != 1500 and "mtu=" not in new_net else ""))],
                 "First the virtual cable: the bridge port must carry VLAN %s before the device can use it (the device-side VLAN would see nothing otherwise)." % vlan,
                 rb=["%s set %d --net%d %s" % (cmd, g["vmid"], idx, cur)])
        if gw_owner and vlan is not None:
            og, on, _ = gw_owner
            ok, _ = self.nic_carries(on, vlan)
            if not ok and on.get("trunks"):
                nt = ";".join(str(x) for x in sorted(set(_vl(on["trunks"]) + [vlan])))
                ocur = self._net_string(og, on)
                step("Proxmox: add VLAN %s to the gateway port %s net%d (%s)" % (vlan, og["name"], on["idx"], on.get("cable", "")), "Proxmox host", "proxmox-cli",
                     ["qm set %d --net%d %s" % (og["vmid"], on["idx"], self._replace(ocur, trunks=nt))],
                     "The gateway's trunk must carry the VLAN as well, or its ARP replies never reach the port.",
                     rb=["qm set %d --net%d %s" % (og["vmid"], on["idx"], ocur)])
        if any(i["code"] == "vlan_not_on_trunk" and "bond0" in i["msg"] for i in issues):
            tp = sorted(set(self.trunk_pve + [vlan]))
            t = ",".join(map(str, tp))
            step("Host OVS: add VLAN %s to the Proxmox bond0 trunk (C24/C25)" % vlan, "Proxmox host", "host-cli",
                 ["ovs-vsctl set port svca1 trunks=%s" % t, "ovs-vsctl set port svcb1 trunks=%s" % t, "ovs-vsctl set port pvebond0 trunks=%s" % t,
                  "sed -i 's/^TRUNK_PVE=.*/TRUNK_PVE=\"%s\"/' /root/lab/lab.conf   # so 01-host-network.sh up keeps it" % t],
                 "Services sit on labsvc (the production vmbr0); it reaches SW-A/SW-B only through the bond0 trunk, which carries %s today." % ",".join(map(str, self.trunk_pve)),
                 rb=["ovs-vsctl set port %s trunks=%s" % (p, ",".join(map(str, self.trunk_pve))) for p in ("svca1", "svcb1", "pvebond0")])
        # 2-4. device side
        dt = g["dtype"]
        parent = nic["ifname"] if nic.get("member_of") != "lagg0" else "lagg0"
        if mode == "router":
            if dt == "pfsense":
                pif = "lagg0" if nic.get("member_of") == "lagg0" else nic["ifname"]
                if vlan is not None:
                    step("%s: create VLAN %s on %s" % (g["name"], vlan, pif), g["name"], "pfsense-gui", [],
                         "pfSense needs a VLAN interface (%s.%s) on the trunk before it can hold an address on that VLAN." % (pif, vlan),
                         gui="Interfaces > Assignments > VLANs > Add: Parent %s, VLAN Tag %s, Description %s > Save" % (pif, vlan, D),
                         rb=["GUI: Interfaces > Assignments > VLANs: delete %s.%s (after removing the assignment)" % (pif, vlan)])
                    step("%s: assign %s.%s as %s" % (g["name"], pif, vlan, D), g["name"], "pfsense-gui", [],
                         "An assigned interface gets its own firewall tab, DHCP server and gateway handling.",
                         gui="Interfaces > Assignments: Available network ports = %s.%s (%s) > Add > click the new OPTn" % (pif, vlan, D),
                         rb=["GUI: Interfaces > Assignments: Delete %s" % D])
                step("%s: address %s on %s" % (g["name"], ifc, D), g["name"], "pfsense-gui", [],
                     "This address becomes the gateway of %s; clients send everything off-subnet to it." % subnet,
                     gui="Interfaces > %s: Enable, Description %s, IPv4 Configuration Type = Static IPv4, IPv4 Address %s / %d, Upstream gateway None, MTU %s > Save > Apply Changes"
                         % (D, D, ip, subnet.prefixlen, mtu if mtu != 1500 else "(blank = 1500)"),
                     rb=["GUI: Interfaces > %s: uncheck Enable > Save > Apply" % D])
                if dhcp.get("enable"):
                    step("%s: DHCP server on %s" % (g["name"], D), g["name"], "pfsense-gui", [],
                         "Clients get address, gateway and DNS automatically; a %ss lease suits devices that come and go." % dhcp.get("lease", 7200),
                         gui="Services > DHCP Server > %s: Enable, Range %s to %s, DNS servers %s, Gateway (blank = %s), Default lease time %s > Save"
                             % (D, dhcp["start"], dhcp["end"], dns or "(blank = interface IP via DNS Resolver)", ip, dhcp.get("lease", 7200)),
                         rb=["GUI: Services > DHCP Server > %s: uncheck Enable > Save" % D])
            elif dt == "vyos":
                vi = "eth2 vif %s" % vlan if vlan else nic["ifname"]
                c = ["configure", "set interfaces ethernet %s address '%s'" % (vi, ifc), "set interfaces ethernet %s description '%s'" % (vi, D)]
                if mtu != 1500:
                    c.append("set interfaces ethernet %s mtu %d" % (vi, mtu))
                c += ["commit", "save", "exit"]
                step("VyOS: VLAN %s interface %s" % (vlan, ifc), g["name"], "vyos-cli", c,
                     "VyOS uses a 'vif' (VLAN sub-interface) on the LAN port; the address makes VyOS the gateway.",
                     rb=["configure", "delete interfaces ethernet %s" % vi, "commit", "save"])
                if dhcp.get("enable"):
                    sn = "V%s" % vlan
                    step("VyOS: DHCP for %s" % subnet, g["name"], "vyos-cli", ["configure",
                         "set service dhcp-server shared-network-name %s subnet %s subnet-id '%s'" % (sn, subnet, vlan),
                         "set service dhcp-server shared-network-name %s subnet %s option default-router '%s'" % (sn, subnet, ip),
                         "set service dhcp-server shared-network-name %s subnet %s option name-server '%s'" % (sn, subnet, dns or "10.51.0.1"),
                         "set service dhcp-server shared-network-name %s subnet %s range 0 start '%s'" % (sn, subnet, dhcp["start"]),
                         "set service dhcp-server shared-network-name %s subnet %s range 0 stop '%s'" % (sn, subnet, dhcp["end"]),
                         "set service dhcp-server shared-network-name %s subnet %s lease '%s'" % (sn, subnet, dhcp.get("lease", 7200)), "commit", "save", "exit"],
                         "Same pattern as the kit's LAB/LABTEST pools in configs/vyos/lab-router.vbash.tpl.",
                         rb=["configure", "delete service dhcp-server shared-network-name %s" % sn, "commit", "save"])
            elif dt == "routeros":
                base = "bond-olt" if nic.get("member_of") == "bond-olt" else ("bond-up" if nic.get("member_of") == "bond-up" else nic["ifname"])
                vn = "vlan%s" % vlan
                c = ["/interface vlan add name=%s interface=%s vlan-id=%s comment=\"%s\"" % (vn, base, vlan, D),
                     "/ip address add address=%s interface=%s comment=\"%s\"" % (ifc, vn, D)]
                if dhcp.get("enable"):
                    c += ["/ip pool add name=pool-%s ranges=%s-%s" % (vn, dhcp["start"], dhcp["end"]),
                          "/ip dhcp-server add name=dhcp-%s interface=%s address-pool=pool-%s lease-time=%ss" % (vn, vn, vn, dhcp.get("lease", 3600)),
                          "/ip dhcp-server network add address=%s gateway=%s dns-server=%s" % (subnet, ip, dns or "1.1.1.1")]
                step("MikroTik: VLAN %s, address, DHCP" % vlan, g["name"], "routeros-cli", c,
                     "RouterOS builds VLANs as interfaces on the bond; address and DHCP server go on that VLAN interface (as vlan30-ipoe does in bng-lab.rsc).",
                     rb=["/ip dhcp-server remove [find name=dhcp-%s]" % vn, "/ip pool remove [find name=pool-%s]" % vn,
                         "/ip address remove [find interface=%s]" % vn, "/interface vlan remove [find name=%s]" % vn])
            # 5. upstream route
            if "route_missing" in codes and upstream:
                step("Edge: static route %s via %s" % (subnet, upstream["gwname"]), "lab-pf-main (syncs to BACKUP)", "pfsense-gui", [],
                     "The edge must know %s lives behind %s, or its replies go to the internet." % (subnet, upstream["via"]),
                     gui="System > Routing > Static Routes > Add: Destination %s, Gateway %s (%s), Description %s > Save > Apply" % (subnet, upstream["gwname"], upstream["via"], D),
                     rb=["GUI: System > Routing > Static Routes: delete %s" % subnet])
            # 6. firewall
            if "fw_router_missing" in codes:
                step("%s: firewall rules on %s" % (g["name"], D), g["name"], "pfsense-gui", [],
                     "Order matters (first match wins): DNS to the firewall first, then block every internal network, then allow the internet.",
                     gui="Firewall > Rules > %s: 1) pass UDP %s net -> %s port 53 (DNS)  2) block %s net -> PRIVATE_NETS  3) pass %s net -> any > Apply" % (D, D, ip, D, D),
                     rb=["GUI: Firewall > Rules > %s: delete the 3 rules" % D])
            if "fw_edge_missing" in codes and upstream:
                ids = [r["id"] for r in self.m.edge_rules if r["interface"] == upstream["iface"] and r["action"] in ("pass", "block+log")
                       and ("PRIVATE_NETS" in r.get("destination", "") or (r.get("gateway") or "default") != "default")]
                step("Edge: let %s out on %s (rules %s)" % (subnet, upstream["iface"], ",".join(ids)), "lab-pf-main (syncs to BACKUP)", "kit-php",
                     ["# configs/pfsense/firewall-rules.csv: add %s to the source of %s" % (subnet, ", ".join(ids)),
                      "python3 tools/make-pfsense-php.py", "# pfSense MAIN: Diagnostics > Command Prompt > Upload apply-rules.php, then:",
                      "php /tmp/apply-rules.php", "php /tmp/apply-rules.php apply"],
                     "The edge filters by source on %s: the new network must be in the internet pass rule AND in the block-internal rule above it." % upstream["iface"],
                     gui="or by hand: Firewall > Rules > %s > edit %s: add %s to Source" % (upstream["iface"], " and ".join(ids), subnet),
                     rb=["git checkout configs/pfsense/firewall-rules.csv && python3 tools/make-pfsense-php.py && php /tmp/apply-rules.php apply",
                         "or Diagnostics > Backup & Restore > Config History: revert"])
            if "nat_missing" in codes:
                step("Edge: outbound NAT for %s" % subnet, "lab-pf-main", "pfsense-gui", [], "Replies need a public-side source address.",
                     gui="Firewall > NAT > Outbound (Hybrid): for ISP1..ISP5 add Source %s -> Translation = ISPn CARP VIP" % subnet)
        # host mode device side
        if mode == "host" and g["kind"] == "vm":
            if dt == "linux-vm":
                pif = nic["ifname"]
                vi = "%s.%s" % (pif, vlan) if vlan else pif
                step("%s: VLAN %s interface and address" % (g["name"], vlan), g["name"], "linux", [
                    "sudo ip link add link %s name %s type vlan id %s" % (pif, vi, vlan) if vlan else "# untagged",
                    "sudo ip link set %s up mtu %d" % (vi, mtu), "sudo ip addr add %s dev %s" % (ifc, vi)] + (["sudo ip route add default via %s dev %s table 170" % (gw, vi)] if gw else []),
                    "A Linux VLAN sub-interface tags frames with %s; a separate routing table keeps the SETUP default route untouched." % vlan,
                    rb=["sudo ip link del %s" % vi])
            elif dt == "routeros":
                step("MikroTik: address %s" % ifc, g["name"], "routeros-cli",
                     ["/interface vlan add name=vlan%s interface=%s vlan-id=%s" % (vlan, nic["ifname"], vlan), "/ip address add address=%s interface=vlan%s" % (ifc, vlan)],
                     "VLAN interface on the port, then the address.", rb=["/interface vlan remove [find name=vlan%s]" % vlan])
            elif dt in ("pfsense", "vyos"):
                step("%s: address %s on VLAN %s" % (g["name"], ifc, vlan), g["name"], dt + "-gui" if dt == "pfsense" else "vyos-cli",
                     [] if dt == "pfsense" else ["configure", "set interfaces ethernet %s vif %s address '%s'" % (nic["ifname"], vlan, ifc), "commit", "save"],
                     "Device-side VLAN interface and address.", gui="Interfaces > Assignments > VLANs > Add (parent %s, tag %s), assign, Static IPv4 %s" % (nic["ifname"], vlan, ifc) if dt == "pfsense" else "")
        # verify
        if mode == "router":
            tcl = 9745
            verify += ["pct set %d --net0 name=eth0,bridge=%s,firewall=0,hwaddr=%s,ip=dhcp,tag=%s   # borrow lab-guest as a test client (rollback below)"
                       % (tcl, nic["bridge"], self.m.by_id.get(tcl, {"nics": [{"mac": "02:1A:97:45:00:00"}]})["nics"][0]["mac"], vlan),
                       "pct reboot %d && sleep 15 && pct exec %d -- ip -4 addr show eth0   # expect an address in %s" % (tcl, tcl, subnet),
                       "pct exec %d -- ping -c3 %s   # the new gateway" % (tcl, ip),
                       "pct exec %d -- traceroute -n -m5 208.67.222.222   # expect %s -> %s -> 192.168.1x.1" % (tcl, ip, {"home": "10.41.0.1", "vyos": "10.51.0.1", "mt": "10.21.0.1"}.get((upstream or {}).get("router"), "edge")),
                       "pct exec %d -- ping -c2 -W2 10.60.0.40   # must FAIL (internal networks blocked)" % tcl]
            if dhcp.get("enable"):
                verify.append("DHCP lease visible: %s" % ("pfSense Status > DHCP Leases" if g["dtype"] == "pfsense" else "show dhcp server leases" if g["dtype"] == "vyos" else "/ip dhcp-server lease print"))
            rollback.append("pct set %d --net0 name=eth0,bridge=labhome,firewall=0,hwaddr=02:1A:97:45:00:00,ip=dhcp,tag=45 && pct reboot %d   # lab-guest back on VLAN 45" % (tcl, tcl))
        else:
            src = "pct exec %d --" % g["vmid"] if g["kind"] == "ct" else "(on %s)" % g["name"]
            verify += ["%s ip -4 addr   # expect %s" % (src, ifc)]
            if gw:
                verify += ["%s ping -c3 %s   # gateway" % (src, gw), "%s traceroute -n -m5 208.67.222.222" % src]
        for s in reversed(steps):
            for r in s["rollback"]:
                rollback.append(r)
        rollback.append("Or roll everything back at once: qm rollback / pct rollback <id> built (the kit's snapshot)")

    def _wrap(self, req, g, issues, steps, verify, rollback, path):
        seen = set(); issues = [i for i in issues if not (i["msg"] in seen or seen.add(i["msg"]))]
        seen = set(); path = [x for x in path if not (x in seen or seen.add(x))]
        blockers = [i for i in issues if i["severity"] == "blocker"]
        changes = [i for i in issues if i["severity"] == "change"]
        verdict = ("NOT FEASIBLE: %d blocker(s)" % len(blockers)) if blockers else \
                  ("FEASIBLE with %d required change(s)" % len(changes) if changes else "FEASIBLE as is")
        title = "Port plan: %s net%s -> VLAN %s %s" % (g["name"] if g else req.get("vmid"), req.get("idx"), req.get("vlan"), req.get("ip"))
        pid = "plan-%s-net%s-v%s-%s" % (req.get("vmid"), req.get("idx"), req.get("vlan"), datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        return dict(id=pid, kind="plan", title=title, created=datetime.datetime.now().isoformat(timespec="seconds"), inputs=req,
                    feasibility=dict(ok=not blockers, verdict=verdict, issues=issues), path=path, steps=steps if not blockers else steps,
                    verify=verify, rollback=rollback)


def plan_to_scenario(plan):
    """Same shape as netbuilder/scenarios/*.yaml so the future runner can load it."""
    return dict(id=plan["id"], kind="plan", title=plan["title"], version=1, created=plan["created"], status="draft (not applied)",
                inputs=plan["inputs"],
                briefer="Generated by the port planner. Feasibility: %s." % plan["feasibility"]["verdict"],
                feasibility=plan["feasibility"],
                steps=[dict(id=s["id"], title=s["title"], device=s["device"], plan=s["title"], why=s["why"],
                            apply=dict(method=s["method"], commands=s["apply"], gui=s["gui"]), verify=[s["verify"]] if s["verify"] else [],
                            rollback=s["rollback"]) for s in plan["steps"]],
                verify=plan["verify"], rollback=plan["rollback"])
