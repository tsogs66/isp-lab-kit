"""Routed-path and firewall model shared by the port planner and the plug-in simulator.

It walks a flow (src ip -> dst ip, proto, port) through the lab exactly as the kit configures it:
  downstream router filter (home pfSense rules / MikroTik forward chain / VyOS: none)
  -> edge pfSense rules on the ingress interface (configs/pfsense/firewall-rules.csv, the same data
     apply-rules.php is generated from; first match wins, then pfSense default deny)
  -> destination side (home pfSense WAN rules, MikroTik forward chain / input chain)
  -> egress: gateway group, ISP, outbound NAT, limiters.
Every decision carries the rule id that made it. Read-only: nothing here touches a device.
"""
import ipaddress
import re

IP = ipaddress.ip_address
NET = lambda s: ipaddress.ip_network(s, strict=False)  # noqa: E731
PRIVATE = [NET(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]

# Gateway groups from the design (01-edge-MAIN-steps.md section E: tier 1 first)
GW_GROUPS = {"GW_HOME": "ISP4 first (tier 1), then the other ISPs", "GW_LAB": "ISP5 first (tier 1), then ISP4",
             "GW_SUBS": "ISP1-ISP3 weighted (5:3:2), ISP4/5 as last resort", "default": "edge default route"}
GW_EGRESS = {"GW_HOME": "ISP4", "GW_LAB": "ISP5", "GW_SUBS": "ISP1 (weighted ISP1-3)"}


class Zone(dict):
    __getattr__ = dict.get


def build_zones(model):
    c = model.c
    Z = []

    def z(zid, name, cidr, router, filt=None, edge_if=None, vlan=None, gw=None, dns=None, dhcp=None, sample=None, note="", self_ips=()):
        Z.append(Zone(id=zid, name=name, cidr=cidr, net=NET(cidr) if cidr else None, router=router, filt=filt, edge_if=edge_if,
                      vlan=vlan, gw=gw, dns=dns, dhcp=dhcp, sample=sample, note=note, self_ips=list(self_ips)))

    z("internet", "Internet", None, "isp", note="Real internet behind the ISP simulators (host NAT)")
    for n in range(1, 6):
        x = 10 + n
        z("isp%d" % n, "ISP%d modem LAN" % n, "192.168.%d.0/24" % x, "modem", edge_if="ISP%d" % n, gw="192.168.%d.1" % x,
          dns="192.168.%d.1" % x, dhcp="modem dnsmasq 192.168.%d.100-200 (12 h)" % x, sample="192.168.%d.150" % x,
          note="Outside the firewall (WAN side of both edge units)")
    for vid, nm, filt in (("21", "TR-MT transit", "TR_MT"), ("41", "TR-HOME transit", "TR_HOME"), ("51", "TR-LAB1 transit", "TR_LAB1"),
                          ("52", "TR-LAB2 transit", "TR_LAB2")):
        z("tr%s" % vid, nm, "10.%s.0.0/29" % vid, "edge", edge_if=filt, vlan=int(vid), gw="10.%s.0.1" % vid, dns="10.%s.0.1" % vid,
          dhcp=None, sample="10.%s.0.5" % vid, self_ips=["10.%s.0.1" % vid, "10.%s.0.2" % vid, "10.%s.0.3" % vid])
    z("services", "SERVICES (VLAN 60)", "10.60.0.0/24", "edge", edge_if="SERVICES", vlan=60, gw="10.60.0.1", dns="10.60.0.1",
      dhcp=None, sample="10.60.0.60", self_ips=["10.60.0.1", "10.60.0.2", "10.60.0.3"], note="Static only (.31-.42 containers)")
    z("mgmt", "MGMT (VLAN 99)", "10.99.0.0/24", "edge", edge_if="MGMT", vlan=99, gw="10.99.0.1", dns="10.99.0.1", dhcp=None,
      sample="10.99.0.150", self_ips=["10.99.0.1", "10.99.0.2", "10.99.0.3"], note="Static only; admin hosts .100-.109")
    z("sync", "SYNC", "10.100.0.0/29", "edge", edge_if="SYNC", sample="10.100.0.5", note="pfSense-to-pfSense cables only")
    z("pppoe", "PPPoE subscribers (VLAN 20)", "100.64.0.0/17", "mt", filt="SUBS", edge_if="TR_MT", vlan=20, gw="100.64.0.1",
      dns="from RADIUS/PPP profile", dhcp="PPPoE (RADIUS) pool 100.64.0.2-100.64.127.254", sample="100.64.0.10")
    z("ipoe", "IPoE subscribers (VLAN 30)", "100.64.128.0/18", "mt", filt="SUBS", edge_if="TR_MT", vlan=30, gw="100.64.128.1",
      dns="1.1.1.1, 8.8.8.8", dhcp="MikroTik dhcp-ipoe 100.64.128.10-100.64.191.254 (1 h)", sample="100.64.128.50")
    z("onu", "ONU-MGMT (VLAN 23)", "10.23.0.0/20", "mt", filt="ONU", edge_if="TR_MT", vlan=23, gw="10.23.0.1", dns="none",
      dhcp="MikroTik dhcp-onu 10.23.0.10-10.23.15.250 (1 d), option 43 = ACS URL", sample="10.23.0.10")
    z("olt", "OLT-MGMT (VLAN 22 untagged)", "10.22.0.0/29", "mt", filt="OLT", edge_if="TR_MT", vlan=22, gw="10.22.0.1",
      dns="10.21.0.1", dhcp=None, sample="10.22.0.2")
    for vid, nm, filt, dh in (("40", "HOME / TRUSTED", "TRUSTED", ".100-.250"), ("42", "CCTV", "CCTV", ".100-.250"),
                              ("43", "POE-LAN (AP mgmt)", "POE_LAN", ".100-.250"), ("44", "IOT", "IOT", ".100-.250"),
                              ("45", "GUEST", "GUEST", ".100-.250, 2 h leases"), ("46", "AUTOMATION", "AUTOMATION", ".100-.250")):
        z("home%s" % vid, "%s (VLAN %s)" % (nm, vid), "10.%s.0.0/24" % vid, "home", filt=filt, edge_if="TR_HOME", vlan=int(vid),
          gw="10.%s.0.1" % vid, dns="10.%s.0.1" % vid, dhcp="home pfSense 10.%s.0%s" % (vid, dh), sample="10.%s.0.100" % vid,
          self_ips=["10.%s.0.1" % vid, "10.41.0.4"])
    z("lab", "LAB (VLAN 50)", "10.50.0.0/24", "vyos", filt=None, edge_if="TR_LAB1", vlan=50, gw="10.50.0.1", dns="10.51.0.1",
      dhcp="VyOS LAB 10.50.0.100-250", sample="10.50.0.100", self_ips=["10.50.0.1"])
    z("labtest", "LAB-TEST (VLAN 55)", "10.55.0.0/24", "vyos", filt=None, edge_if="TR_LAB1", vlan=55, gw="10.55.0.1", dns="10.51.0.1",
      dhcp="VyOS LABTEST 10.55.0.100-250", sample="10.55.0.100", self_ips=["10.55.0.1"])
    z("setup", "SETUP net (lab only)", c.get("JUMP_CIDR", "172.31.254.1/24"), "host", gw=c.get("JUMP_CIDR", "172.31.254.1/24").split("/")[0],
      dns=None, dhcp=None, sample="172.31.254.200", note="Host-only. Host NAT drops every private destination")
    z("upstream", "labinet (ISP upstream)", c.get("INET_CIDR", "172.31.255.1/24"), "host", gw=c.get("INET_CIDR", "172.31.255.1/24").split("/")[0],
      sample="172.31.255.200", note="ISP simulator upstream side")
    return Z


# ----------------------------------------------------------------------------- rule parsing
def _ports(spec, proto):
    """-> list of (proto|None, lo, hi). 'echo' -> ('icmp',0,0). 'any' -> [(None,0,65535)]"""
    spec = (spec or "any").strip()
    if spec in ("any", ""):
        return [(None, 0, 65535)]
    out = []
    for part in re.split(r";", spec):
        part = part.strip()
        m = re.match(r"^(TCP|UDP)\s+(.*)$", part)
        pp = None
        if m:
            pp, part = m.group(1).lower(), m.group(2)
        m = re.match(r"^(.*?)\s+(TCP|UDP)$", part)
        if m:
            part, pp = m.group(1), m.group(2).lower()
        for item in part.split(","):
            item = item.strip()
            if not item:
                continue
            if item == "echo":
                out.append(("icmp", 0, 0))
            elif "-" in item:
                a, b = item.split("-", 1)
                out.append((pp, int(a), int(b)))
            elif item.isdigit():
                out.append((pp, int(item), int(item)))
    return out


def proto_ok(rule_proto, proto):
    rp = (rule_proto or "any").lower()
    if rp == "any":
        return True
    return proto in rp.split("/")


class Matcher:
    def __init__(self, aliases, zones, iface_nets):
        self.aliases = aliases
        self.zones = zones
        self.iface_nets = iface_nets   # 'TRUSTED net' -> cidr

    def addr_items(self, field, depth=0):
        items = []
        for raw in re.split(r",", field or ""):
            t = raw.strip()
            if not t:
                continue
            if t in self.aliases and depth < 5:
                for v in self.aliases[t]:
                    items += self.addr_items(v, depth + 1)
            elif t.endswith(" net"):
                key = t[:-4].strip()
                if key in self.iface_nets:
                    items.append(("net", NET(self.iface_nets[key])))
            elif t == "any":
                items.append(("any", None))
            elif t == "(self)":
                items.append(("self", None))
            elif t == "PRIVATE_NETS":
                items += [("net", n) for n in PRIVATE]
            elif re.match(r"^\d+\.\d+\.\d+\.\d+-\d+\.\d+\.\d+\.\d+$", t):
                a, b = t.split("-")
                items.append(("range", (IP(a), IP(b))))
            elif re.match(r"^\d+\.\d+\.\d+\.\d+(/\d+)?$", t):
                items.append(("net", NET(t)))
            else:
                items.append(("host", t))  # FQDN alias entry (api.paymongo.com)
        return items

    def addr_match(self, field, ip, host=None, is_self=False):
        for kind, v in self.addr_items(field):
            if kind == "any":
                return True
            if kind == "self" and is_self:
                return True
            if ip is None:
                if kind == "host" and host and v == host:
                    return True
                continue
            if kind == "net" and IP(ip) in v:
                return True
            if kind == "range" and v[0] <= IP(ip) <= v[1]:
                return True
            if kind == "host" and host and v == host:
                return True
        return False

    def port_match(self, rule_proto, ports, proto, port):
        if not proto_ok(rule_proto, proto):
            return False
        for pp, lo, hi in _ports(ports, proto):
            if pp == "icmp":
                if proto == "icmp":
                    return True
                continue
            if pp and pp != proto:
                continue
            if proto == "icmp":
                if lo == 0 and hi == 65535:
                    return True
                continue
            if lo <= (port or 0) <= hi:
                return True
        return False


# ----------------------------------------------------------------------------- the engine
class FlowEngine:
    def __init__(self, model):
        self.m = model
        self.zones = build_zones(model)
        self.zone_by_id = {z.id: z for z in self.zones}
        iface_nets = {"TRUSTED": "10.40.0.0/24", "CCTV": "10.42.0.0/24", "POE_LAN": "10.43.0.0/24", "IOT": "10.44.0.0/24",
                      "GUEST": "10.45.0.0/24", "AUTOMATION": "10.46.0.0/24"}
        self.edge = Matcher(model.aliases, self.zones, iface_nets)
        self.home = Matcher(model.home_aliases, self.zones, iface_nets)
        self.home_rules = model._load_rules("configs/pfsense/home-rules.csv")
        self.extra_zones = []   # planner adds proposed subnets here

    def zone_of(self, ip):
        if ip is None:
            return self.zone_by_id["internet"]
        a = IP(ip)
        for z in self.extra_zones + self.zones:
            if z.net is not None and a in z.net:
                return z
        return self.zone_by_id["internet"]

    def zone_for_vlan(self, vid):
        for z in self.extra_zones + self.zones:
            if z.vlan == vid:
                return z
        return None

    # ---- generic pfSense first-match walk
    def _pf(self, rules, iface, matcher, src, dst, proto, port, host, is_self, device):
        for r in rules:
            if r.get("interface") != iface:
                continue
            act = r.get("action", "")
            if "disabled" in act:
                continue
            if not matcher.addr_match(r.get("source"), src):
                continue
            if not matcher.addr_match(r.get("destination"), dst, host, is_self):
                continue
            if not matcher.port_match(r.get("proto"), r.get("ports"), proto, port):
                continue
            ok = act.startswith("pass")
            return dict(device=device, iface=iface, rule=r["id"], action="pass" if ok else "block",
                        note=r.get("note", ""), gateway=(r.get("gateway") or "default") if ok else None)
        return dict(device=device, iface=iface, rule="default deny", action="block", note="no rule matched: pfSense blocks by default", gateway=None)

    def _mt_forward(self, zin, zout, src, dst, proto, port):
        d = "MikroTik"
        ol = ("10.60.0.32", "10.60.0.39", "10.60.0.40")
        snmp = ("10.60.0.32", "10.60.0.40")
        if zin and zin.id == "onu":
            if dst == "10.60.0.41" and proto == "tcp" and port in (7547, 7567):
                return dict(device=d, iface="forward", rule="MT fwd ONU->GenieACS", action="pass", note="in vlan23-onu to 10.60.0.41:7547/7567")
            return dict(device=d, iface="forward", rule="MT fwd drop in vlan23-onu", action="block", note="ONUs reach only GenieACS")
        if zout and zout.id == "onu":
            if src == "10.60.0.41" and proto == "tcp" and port == 7547:
                return dict(device=d, iface="forward", rule="MT fwd connection request", action="pass", note="GenieACS -> ONU 7547")
            return dict(device=d, iface="forward", rule="MT fwd drop out vlan23-onu", action="block", note="nothing else reaches the ONUs")
        if zout and zout.id == "olt":
            if (src in snmp and proto == "udp" and port == 161) or (src in ol and proto == "tcp" and port in (22, 23, 80, 443)):
                return dict(device=d, iface="forward", rule="MT fwd olt-mgmt-ok/snmp-ok", action="pass", note="address lists olt-mgmt-ok / snmp-ok")
            return dict(device=d, iface="forward", rule="MT fwd drop out ether5", action="block", note="OLT management is out-of-band")
        if zin and zin.id == "olt":
            if dst and IP(dst) in NET("10.60.0.0/24") or (dst == "10.21.0.1" and proto == "udp" and port in (53, 123)):
                return dict(device=d, iface="forward", rule="MT fwd OLT->services", action="pass", note="")
            return dict(device=d, iface="forward", rule="MT fwd drop in ether5", action="block", note="")
        if zin and zin.filt == "SUBS":
            if dst == "10.60.0.40" and proto == "tcp" and port == 9080:
                return dict(device=d, iface="forward", rule="MT fwd captive helper", action="pass", note="SUBS -> panel :9080")
            if dst and any(IP(dst) in n for n in PRIVATE):
                return dict(device=d, iface="forward", rule="MT fwd drop SUBS->private", action="block", note="subscribers cannot reach internal networks")
        return dict(device=d, iface="forward", rule="MT fwd (no drop matches)", action="pass", note="")

    def _mt_input(self, src, proto, port):
        d = "MikroTik"
        s = IP(src) if src else None
        if proto == "icmp":
            return dict(device=d, iface="input", rule="MT in icmp", action="pass", note="")
        if proto == "tcp" and port in (8728, 8729) and src == "10.60.0.40":
            return dict(device=d, iface="input", rule="MT in API (panel)", action="pass", note="")
        if proto == "tcp" and port == 22 and s and s in NET("10.60.0.0/24"):
            return dict(device=d, iface="input", rule="MT in SSH from services", action="pass", note="")
        if proto == "tcp" and port in (22, 8291) and s and s in NET("10.99.0.0/24"):
            return dict(device=d, iface="input", rule="MT in SSH/WinBox from admins", action="pass", note="")
        if proto == "udp" and port == 161 and src in ("10.60.0.32", "10.60.0.40"):
            return dict(device=d, iface="input", rule="MT in SNMP", action="pass", note="")
        return dict(device=d, iface="input", rule="MT in drop", action="block", note="drop everything else (logged IN-DROP)")

    def flow(self, src, dst, proto="tcp", port=443, host=None, src_zone=None):
        """Walk one flow. Returns dict(result, hops, egress, nat, note)."""
        zs = src_zone or self.zone_of(src)
        zd = self.zone_of(dst) if dst else self.zone_by_id["internet"]
        hops, nat, egress, notes = [], None, None, []
        rules = self.m.edge_rules
        dst_is_router = dst is not None and dst in (zd.self_ips or [])
        if zs.id == zd.id and not dst_is_router and zs.id != "internet":
            return dict(result="allow", hops=[dict(device="switch", iface="L2", rule="same VLAN", action="pass", note="same broadcast domain, no firewall in between")], egress=None, nat=None, notes=notes)
        if zs.router == "host" or zd.router == "host":
            return dict(result="block", hops=[dict(device="Proxmox host", iface="nft isp_lab", rule="lab_fwd drop private", action="block",
                         note="host-only lab net: NAT to the internet only, private destinations dropped")], egress="host NAT" if zd.id == "internet" else None, nat=None, notes=notes)
        # 1) source-side router
        if zs.router == "home":
            h = self._pf(self.home_rules, zs.filt, self.home, src, dst, proto, port, host, dst_is_router and zd.router == "home", "home pfSense")
            hops.append(h)
            if h["action"] == "block":
                return dict(result="block", hops=hops, egress=None, nat=None, notes=notes)
            if zd.router == "home":
                return dict(result="allow", hops=hops, egress=None, nat=None, notes=notes)
        elif zs.router == "mt":
            h = self._mt_forward(zs, zd, src, dst, proto, port) if not (dst == zs.gw) else self._mt_input(src, proto, port)
            hops.append(h)
            if h["action"] == "block" or dst == zs.gw:
                return dict(result=h["action"] == "pass" and "allow" or "block", hops=hops, egress=None, nat=None, notes=notes)
            if zd.router == "mt":
                return dict(result="allow", hops=hops, egress=None, nat=None, notes=notes)
        elif zs.router == "vyos":
            hops.append(dict(device="VyOS", iface="eth2", rule="(no firewall)", action="pass", note="the kit's VyOS has no firewall; default route via WAN1 10.51.0.1"))
            if zd.router == "vyos":
                return dict(result="allow", hops=hops, egress=None, nat=None, notes=notes)
        elif zs.router == "modem" or zs.id == "internet":
            if zd.id == "internet" or zd.router == "modem":
                return dict(result="allow", hops=[dict(device="ISP modem", iface="NAT", rule="modem NAT", action="pass", note="outside the lab firewall")], egress="the ISP itself", nat="modem NAT", notes=notes)
            hops.append(dict(device="edge pfSense", iface="WAN", rule="default deny (WAN)", action="block",
                             note="no WAN pass rules and no port forwards in the kit; CGNAT/RFC1918 inside"))
            return dict(result="block", hops=hops, egress=None, nat=None, notes=notes)
        # 2) edge
        if zd.router == zs.router == "edge" and zd.id == zs.id:
            pass
        e = self._pf(rules, zs.edge_if, self.edge, src, dst, proto, port, host, dst_is_router and zd.router == "edge", "edge pfSense")
        hops.append(e)
        if e["action"] == "block":
            return dict(result="block", hops=hops, egress=None, nat=None, notes=notes)
        if zd.id == "internet":
            gw = e.get("gateway") or "default"
            egress = "%s -> %s" % (gw, GW_EGRESS.get(gw, "edge default gateway (ISP group)"))
            nat = "edge Hybrid outbound NAT: %s -> the ISP CARP VIP 192.168.1x.2 (01-edge-MAIN H)" % (zs.cidr or src) \
                if (zs.net and any(zs.net.subnet_of(n) for n in (NET("10.0.0.0/8"), NET("100.64.0.0/10")))) else "NO outbound NAT mapping for this source (only 10.0.0.0/8 and 100.64.0.0/10)"
            if zs.id in ("pppoe", "ipoe"):
                notes.append("Subscribers: CGNAT on the edge, then the modem NATs again (double NAT). RADIUS Mikrotik-Rate-Limit 20M/50M per session.")
            if e.get("gateway") in (None, "default"):
                notes.append("Rule %s has no gateway set: traffic uses the edge default route, not a failover group." % e["rule"])
            return dict(result="allow" if "NO outbound" not in nat else "block", hops=hops, egress=egress, nat=nat, notes=notes)
        if e.get("gateway") not in (None, "default", ""):
            notes.append("Rule %s sets gateway %s; pfSense's automatic negate rules keep connected and static-route networks such as %s local "
                         "(keep 'Disable Negate rules' off in System > Advanced > Firewall & NAT)." % (e["rule"], e["gateway"], zd.cidr))
        if dst_is_router and zd.router == "edge":
            return dict(result="allow", hops=hops, egress=None, nat=None, notes=notes)
        # 3) destination side
        if zd.router == "home":
            if dst in (zd.self_ips or []):
                hops.append(dict(device="home pfSense", iface="WAN", rule="default deny (WAN)", action="block", note="the router's LAN address is not open from WAN"))
                return dict(result="block", hops=hops, egress=None, nat=None, notes=notes)
            h = self._pf(self.home_rules, "WAN", self.home, src, dst, proto, port, host, False, "home pfSense")
            hops.append(h)
            return dict(result="allow" if h["action"] == "pass" else "block", hops=hops, egress=None, nat=None, notes=notes)
        if zd.router == "mt" or zd.id == "tr21" and dst == "10.21.0.4":
            if dst == "10.21.0.4" or dst in (zd.self_ips or []) or dst == zd.gw:
                h = self._mt_input(src, proto, port)
            else:
                h = self._mt_forward(zs, zd, src, dst, proto, port)
            hops.append(h)
            if zd.id in ("pppoe", "ipoe") and h["action"] == "pass":
                notes.append("Reaches subscribers only from inside the lab (CGNAT 100.64/10 is not reachable from the internet).")
            return dict(result="allow" if h["action"] == "pass" else "block", hops=hops, egress=None, nat=None, notes=notes)
        if zd.router == "vyos":
            hops.append(dict(device="VyOS", iface="eth0", rule="(no firewall)", action="pass", note="edge routes 10.50/10.55 via 10.51.0.4 (WAN1 only: known design gap)"))
            return dict(result="allow", hops=hops, egress=None, nat=None, notes=notes)
        if zd.router == "modem":
            hops.append(dict(device="edge pfSense", iface=zd.edge_if, rule="WAN net", action="pass", note="ISP modem LAN is directly connected"))
            return dict(result="allow", hops=hops, egress=None, nat=None, notes=notes)
        return dict(result="allow", hops=hops, egress=None, nat=None, notes=notes)


# Probe sets used by the simulator (outbound targets and inbound sources)
OUT_TARGETS = [
    ("Internet (web)", None, [("tcp", 443), ("tcp", 80)], "8.8.8.8", None),
    ("Internet (DNS 53)", None, [("udp", 53)], "1.1.1.1", None),
    ("Internet (ping)", None, [("icmp", 0)], "208.67.222.222", None),
    ("PayMongo API", None, [("tcp", 443)], None, "api.paymongo.com"),
    ("ISP panel 10.60.0.40", "services", [("tcp", 80), ("tcp", 9080)], "10.60.0.40", None),
    ("GenieACS 10.60.0.41", "services", [("tcp", 7547), ("tcp", 7557), ("tcp", 3000)], "10.60.0.41", None),
    ("FreeRADIUS 10.60.0.36", "services", [("udp", 1812)], "10.60.0.36", None),
    ("Home Assistant 10.60.0.50", "services", [("tcp", 8123), ("tcp", 1883)], "10.60.0.50", None),
    ("pfSense GUI 10.99.0.2", "mgmt", [("tcp", 443), ("icmp", 0)], "10.99.0.2", None),
    ("Proxmox GUI 10.99.0.10", "mgmt", [("tcp", 8006), ("tcp", 22)], "10.99.0.10", None),
    ("MikroTik 10.21.0.4", "tr21", [("tcp", 8291), ("tcp", 22), ("tcp", 8728), ("icmp", 0)], "10.21.0.4", None),
    ("OLT 10.22.0.2", "olt", [("tcp", 80), ("tcp", 22)], "10.22.0.2", None),
    ("Home PCs 10.40.0.0/24", "home40", [("icmp", 0), ("tcp", 445)], "10.40.0.100", None),
    ("IoT 10.44.0.0/24", "home44", [("icmp", 0), ("tcp", 80)], "10.44.0.100", None),
    ("CCTV NVR 10.42.0.10", "home42", [("tcp", 554), ("tcp", 80)], "10.42.0.10", None),
    ("ESP32 Deye 10.46.0.10", "home46", [("tcp", 80), ("icmp", 0)], "10.46.0.10", None),
    ("Lab 10.50.0.0/24", "lab", [("icmp", 0), ("tcp", 22)], "10.50.0.100", None),
    ("Subscribers 100.64.0.0/10", "pppoe", [("icmp", 0)], "100.64.0.10", None),
    ("ONUs 10.23.0.0/20", "onu", [("tcp", 7547)], "10.23.0.10", None),
]
IN_SOURCES = [
    ("Admin laptop 10.99.0.100 (MGMT)", "10.99.0.100"), ("MGMT device (switch) 10.99.0.21", "10.99.0.21"),
    ("ISP panel 10.60.0.40", "10.60.0.40"), ("Uptime Kuma 10.60.0.38", "10.60.0.38"), ("Home Assistant 10.60.0.50", "10.60.0.50"),
    ("Home PC 10.40.0.100", "10.40.0.100"), ("IoT 10.44.0.100", "10.44.0.100"), ("Guest 10.45.0.100", "10.45.0.100"),
    ("Lab PC 10.50.0.100", "10.50.0.100"), ("Subscriber 100.64.0.10", "100.64.0.10"), ("ONU 10.23.0.10", "10.23.0.10"),
    ("Internet host", None),
]
IN_PORTS = [("icmp", 0), ("tcp", 22), ("tcp", 443), ("tcp", 80)]
