"""Turns an AddPlan into an ordered, human setup guide with per-vendor commands.

Vendors: RouterOS, Linux (bridge/iptables/iproute2), VyOS, pfSense/OPNsense (GUI paths), and a Cisco-style fallback that
most managed switches resemble. Commands are generated from the plan's own changes, never typed by hand.
"""
from __future__ import annotations

import ipaddress

from .net import Net


def vendor(node) -> str:
    k, m = (node.kind or ""), (node.model or "").lower()
    if k in ("pfsense", "opnsense") or "netgate" in m or "opnsense" in m:
        return "pfsense"
    if k == "routeros" or "mikrotik" in m:
        return "routeros"
    if k == "vyos":
        return "vyos"
    if k in ("linux", "ovs", "frr"):
        return "linux"
    return "generic"


def port_access(v, port, vid):
    return {
        "routeros": f"/interface bridge port add bridge=bridge1 interface={port} pvid={vid}\n/interface bridge vlan add bridge=bridge1 vlan-ids={vid} untagged={port}",
        "linux": f"ip link set {port} master br0\nbridge vlan add dev {port} vid {vid} pvid untagged",
        "vyos": f"set interfaces bridge br0 member interface {port} native-vlan {vid}",
    }.get(v, f"interface {port}\n switchport mode access\n switchport access vlan {vid}\n spanning-tree portfast\n no shutdown")


def port_trunk(v, port, vids, native):
    vs = ",".join(map(str, vids))
    return {
        "routeros": "\n".join(f"/interface bridge vlan add bridge=bridge1 vlan-ids={x} tagged={port}" for x in vids) + f"\n/interface bridge port add bridge=bridge1 interface={port}" + (f" pvid={native}" if native else ""),
        "linux": f"ip link set {port} master br0\n" + "\n".join(f"bridge vlan add dev {port} vid {x}" for x in vids),
        "vyos": "\n".join(f"set interfaces bridge br0 member interface {port} allowed-vlan {x}" for x in vids),
    }.get(v, f"interface {port}\n switchport mode trunk\n switchport trunk allowed vlan {vs}" + (f"\n switchport trunk native vlan {native}" if native else "") + "\n no shutdown")


def trunk_add(v, port, vid):
    return {
        "routeros": f"/interface bridge vlan add bridge=bridge1 vlan-ids={vid} tagged={port}",
        "linux": f"bridge vlan add dev {port} vid {vid}",
        "vyos": f"set interfaces bridge br0 member interface {port} allowed-vlan {vid}",
        "pfsense": f"Interfaces > Assignments > VLANs > Add: parent interface of {port}, VLAN tag {vid}",
    }.get(v, f"interface {port}\n switchport trunk allowed vlan add {vid}")


def route_cmd(v, prefix, via):
    net = ipaddress.ip_network(prefix, strict=False)
    return {
        "routeros": f"/ip route add dst-address={prefix} gateway={via}",
        "linux": f"ip route replace {prefix} via {via}      # persist it in your network config",
        "vyos": f"set protocols static route {prefix} next-hop {via}\ncommit; save",
        "pfsense": f"System > Routing > Gateways: add gateway {via} (if missing)\nSystem > Routing > Static Routes > Add: network {prefix}, gateway {via}",
    }.get(v, f"ip route {net.network_address} {net.netmask} {via}")


def vlan_if(v, parent, vid, addr, vip):
    if v == "pfsense":
        return (f"Interfaces > Assignments > VLANs > Add: parent {parent}, VLAN tag {vid}\nInterfaces > Assignments: add the new VLAN, enable it, IPv4 Static {addr}\n"
                + (f"Firewall > Virtual IPs > Add: type CARP, interface VLAN {vid}, address {vip}\n" if vip else "")
                + "Firewall > Rules > the new interface: add pass rules (pfSense blocks everything on a new interface until you do)\nRepeat on the HA peer with its own address")
    return {
        "routeros": f"/interface vlan add name=vlan{vid} vlan-id={vid} interface={parent}\n/ip address add address={addr} interface=vlan{vid}" + (f"\n# shared gateway {vip}: use VRRP (/interface vrrp add vrid=... interface=vlan{vid}; /ip address add address={vip}/{addr.split('/')[1]} interface=<vrrp>)" if vip else ""),
        "linux": f"ip link add link {parent} name {parent}.{vid} type vlan id {vid}\nip addr add {addr} dev {parent}.{vid}\nip link set {parent}.{vid} up" + (f"\n# shared gateway {vip}: keepalived/VRRP" if vip else ""),
        "vyos": f"set interfaces ethernet {parent} vif {vid} address {addr}" + (f"\nset high-availability vrrp group V{vid} vrid {vid % 255} interface {parent}.{vid} virtual-address {vip}/{addr.split('/')[1]}" if vip else ""),
    }.get(v, f"interface Vlan{vid}\n ip address {addr.split('/')[0]} {ipaddress.ip_network(addr, strict=False).netmask}\n no shutdown" + (f"\n standby {vid} ip {vip}" if vip else ""))


def acl_cmd(v, rule: dict):
    a, s, d = rule["action"], rule.get("src", "any"), rule.get("dst", "any")
    proto, port = rule.get("proto"), rule.get("port")
    if v == "routeros":
        return (f"/ip firewall filter add chain=forward action={'accept' if a == 'permit' else 'drop'} src-address={s} dst-address={d}"
                + (f" protocol={proto} dst-port={port}" if port else (f" protocol={proto}" if proto else "")) + f" place-before=0 comment=\"{rule.get('comment', '')}\"")
    if v == "linux":
        return (f"iptables -I FORWARD 1 -s {s} -d {d}" + (f" -p {proto or 'tcp'} --dport {port}" if port else (f" -p {proto}" if proto else "")) +
                f" -j {'ACCEPT' if a == 'permit' else 'DROP'}")
    if v == "vyos":
        return (f"set firewall ipv4 forward filter rule 5 action {'accept' if a == 'permit' else 'drop'}\nset firewall ipv4 forward filter rule 5 source address {s}\n"
                f"set firewall ipv4 forward filter rule 5 destination address {d}" + (f"\nset firewall ipv4 forward filter rule 5 protocol {proto or 'tcp'}\nset firewall ipv4 forward filter rule 5 destination port {port}" if port else ""))
    if v == "pfsense":
        return (f"Firewall > Rules > (interface the traffic enters) > Add at TOP:\n  Action: {'Pass' if a == 'permit' else 'Block'}\n  Protocol: {(proto or ('TCP' if port else 'Any')).upper() if proto or port else 'Any'}\n"
                f"  Source: {s}\n  Destination: {d}" + (f"\n  Destination port: {port}" if port else "") + "\n  Save, then Apply Changes (repeat on the HA peer, or let XMLRPC sync)")
    return (f"ip access-list extended TOPOLAB-{rule.get('comment', 'rule')[-24:].replace(' ', '-')}\n {a} {proto or 'ip'} " +
            (f"host {s.split('/')[0]} " if s.endswith("/32") else f"{s} ") + (f"host {d.split('/')[0]}" if d.endswith("/32") else d) + (f" eq {port}" if port else "") +
            "\n (place it before any broader rule on the interface that receives this traffic)")


def build_steps(plan, net: Net, spec, tpl):
    from .addplan import Step
    steps = []
    sw = net.nodes[spec.switch]
    v = vendor(sw)
    trunk = tpl.attach == "trunk"
    ip, plen = plan.address.split("/")
    mask = str(ipaddress.ip_network(plan.address, strict=False).netmask)
    vids = [x for x in ([spec.vlan] if spec.vlan else []) + list(spec.vlans)]
    vids = list(dict.fromkeys(vids))

    steps.append(Step("Before you start", "Check the physical side", [
        f"Pick a free {tpl.media.upper()} port on {spec.switch}; the plan uses `{plan.port}`" + (" (a new port in the model: verify it exists and is unused)" if plan.new_port else ""),
        f"Label the cable {plan.name} and patch it from the device to {spec.switch}:{plan.port}",
        *([f"Reserve the address {ip} for {plan.name} so nothing else takes it"] if True else []),
    ]))

    # network changes, grouped per node, switches/trunks first, then routes, then rules
    by_node: dict = {}
    for c in plan.changes:
        by_node.setdefault((c.node, c.kind), []).append(c)
    for c in plan.changes:
        if c.kind == "trunk":
            node = c.node
            port = c.text.split(":")[-1]
            vid = c.text.split("VLAN ")[1].split(" ")[0]
            steps.append(Step(node, f"Allow VLAN {vid} on trunk {port}",
                              ["Without this the new VLAN is dropped on this link, so the device could never reach its gateway."],
                              [{"label": f"{vendor(net.nodes[node])} ({net.nodes[node].kind or net.nodes[node].role})", "text": trunk_add(vendor(net.nodes[node]), port, vid)}]))
    for c in plan.changes:
        if c.kind == "vlan-if":
            node = c.node
            ifn = c.text.split(f"on {node}:")[1].split(":")[0]
            addr = c.text.split(": ", 1)[1].split(",")[0].split(" ")[0]
            vip = c.text.split("(CARP) ")[1] if "(CARP) " in c.text else None
            vid = c.text.split("VLAN ")[1].split(" ")[0]
            nv = vendor(net.nodes[node])
            steps.append(Step(node, f"Create the VLAN {vid} interface on {ifn}",
                              ["The router needs a leg in the new VLAN: it is the devices' default gateway.",
                               "Do the same on its HA peer (it has its own address; the gateway address is shared)." if vip else "This is the VLAN's default gateway address."],
                              [{"label": nv, "text": vlan_if(nv, ifn, vid, addr, vip)}]))
    cmd = port_trunk(v, plan.port, vids, spec.native) if trunk else port_access(v, plan.port, vids[0])
    steps.append(Step(spec.switch, f"Configure port {plan.port} ({'trunk, VLANs ' + ', '.join(map(str, vids)) if trunk else 'access, VLAN ' + str(vids[0])})",
                      [("The device sends tagged frames; every VLAN it uses must be listed here and on the device." if trunk else "Untagged traffic from the device lands in this VLAN."),
                       "Make sure the VLAN exists on the switch before assigning the port."],
                      [{"label": f"{v} ({sw.kind or sw.role})", "text": cmd}]))
    for c in plan.changes:
        if c.kind == "route":
            node = c.node
            txt = c.text
            prefix = txt.split("static route ")[1].split(" via ")[0]
            via = txt.split(" via ")[1].rstrip(")")
            steps.append(Step(node, f"Add route {prefix} via {via}", [c.text.split(" (static")[0] + ": without it the traffic (or the reply) has nowhere to go."],
                              [{"label": vendor(net.nodes[node]), "text": route_cmd(vendor(net.nodes[node]), prefix, via)}]))
    acl_rules = {}
    for n in net.t.nodes:
        for r in n.acl:
            acl_rules.setdefault(n.name, []).append(r)
    for c in plan.changes:
        if c.kind == "acl":
            node = c.node
            rule = next((r for r in acl_rules.get(node, []) if (r.comment or "").startswith("topolab:") and spec.name in (r.comment or "")
                         and ((r.action == "permit" and c.text.startswith("permit")) or (r.action == "deny" and c.text.startswith("deny")))
                         and (f"{r.src.split('/')[0]} -> {r.dst.split('/')[0]}" in c.text)), None)
            if rule is None:
                continue
            steps.append(Step(node, ("Allow" if rule.action == "permit" else "Block") + f" {rule.src} -> {rule.dst}" + (f" {rule.proto or 'tcp'}/{rule.port}" if rule.port else ""),
                              [("SECURITY: this opens access that a firewall rule was blocking. Review before applying." if rule.action == "permit" else
                                "This keeps the device away from a network it must not reach.") + " Rules are first-match: put it above broader rules.",
                               "Apply the same rule on the HA peer(s)."],
                              [{"label": vendor(net.nodes[node]), "text": acl_cmd(vendor(net.nodes[node]), rule.model_dump(exclude_none=True))}]))
    if trunk:
        steps.append(Step(plan.name, "Configure the device", [
            f"Management address {plan.address}, gateway {plan.gateway or '(none)'}, management VLAN {vids[0]} (tagged unless it is the native VLAN)",
            f"Uplink port: trunk carrying VLANs {', '.join(map(str, vids))}" + (f", native {spec.native}" if spec.native else ""),
            "For an access point: map each extra VLAN to an SSID; keep the management VLAN off the guest SSIDs"]))
    else:
        steps.append(Step(plan.name, "Configure the device", [
            f"IP address {ip}, subnet mask {mask} (/{plen})", f"Default gateway {plan.gateway or '(none: it will only reach its own network)'}",
            "DNS: your resolver (not modelled)", "VLAN tagging: none (the switch port does it)" if not trunk else "",
            ("Use a DHCP reservation for this address, or set it statically" if tpl.addressing == "dhcp" else "Set the address statically"),
        ]))
    verify = []
    for a in plan.access:
        ips = [o for o in _ips(net, a["node"])]
        tip = ips[0] if ips else "<target>"
        if a["mode"] == "reach":
            verify.append(f"ping -c 3 {tip}   # expect replies via {' > '.join(a['path'][1:-1]) or 'the same network'}" + ("" if a["satisfied"] else "   # PLAN SAYS THIS FAILS"))
        else:
            verify.append(f"ping -c 3 {tip}   # expect NO reply (blocked on purpose)")
    steps.append(Step(plan.name, "Verify", ["Run these from the device (or a laptop on the same port) after applying the changes"], [{"label": "commands", "text": "\n".join(verify) or f"ping -c 3 {plan.gateway}"}]))
    return [s for s in steps if s]


def _ips(net: Net, node: str):
    st = net.state()
    return sorted({o.ip for owned in st.owned.values() for o in owned if o.node == node and not o.vip})
