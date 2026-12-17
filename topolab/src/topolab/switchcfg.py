"""Native config for SWITCH nodes (L2: VLANs, access/trunk ports, LAGs, STP, SVIs, management gateway).

Used by nativecfg.generate() when the node's role is `switch`. Targets:
  * ovs     Open vSwitch (`ovs-vsctl`), what the ISP lab kit's switches are
  * linux   Linux bridge with VLAN filtering (iproute2 / `bridge vlan`), e.g. a Proxmox vmbr
  * routeros  RouterOS 7 bridge with VLAN filtering
  * vyos    VyOS 1.4 bridge with VLAN awareness
  * cisco   Cisco IOS-style CLI (also close to many managed switches); port names are NOT translated

Text generation only: never run on real equipment. Port names for ovs/linux/cisco are the topology's own names.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Optional

from .nativecfg import Config, _Ctx, _safe


@dataclass
class Port:
    name: str                       # topology name
    dev: str                        # device name for this vendor
    mode: str                       # access | trunk
    vlan: Optional[int]
    native: Optional[int]
    allowed: Optional[list]         # None = every VLAN
    members: list                   # device names of LAG members (empty for plain ports)
    lag_mode: Optional[str]
    desc: Optional[str]
    shutdown: bool
    mtu: int
    lacp_rate: str = "slow"


def _ports(cx: _Ctx) -> list:
    out = []
    for i in cx.node.interfaces:
        if i.lag or i.mode not in ("access", "trunk"):
            continue
        out.append(Port(i.name, cx.map.get(i.name, i.name), i.mode, i.vlan, i.native,
                        None if i.allowed == "all" else list(i.allowed), [cx.map.get(m, m) for m in cx.members.get(i.name, [])],
                        i.lag_mode if i.type == "lag" else None, i.description, i.shutdown, i.mtu, i.lacp_rate))
    return out


def _vlan_ids(cx: _Ctx, ports: list) -> list:
    ids = {v.id for v in cx.topo.vlans}
    for p in ports:
        if p.vlan:
            ids.add(p.vlan)
        if p.native:
            ids.add(p.native)
        ids.update(p.allowed or [])
    ids.update(s.vlan for s in cx.node.svis)
    return sorted(ids)


def _trunk_vlans(p: Port, all_ids: list) -> list:
    return sorted(set(all_ids if p.allowed is None else p.allowed) - ({p.native} if p.native else set()))


def _vname(cx: _Ctx, vid: int) -> Optional[str]:
    return next((v.name for v in cx.topo.vlans if v.id == vid), None)


def _note_skipped(cx: _Ctx, n: Config, ports: list):
    for i in cx.node.interfaces:
        if not i.lag and i.mode == "routed" and (i.addresses or i.subinterfaces):
            n.notes.append(f"{i.name} is a routed port on a switch; not generated here (give the node role router or use SVIs)")
    if any(s.vips for s in cx.node.svis):
        n.notes.append("SVI vips (shared gateway addresses) are not generated for switches; use the router/firewall pair for the gateway")
    if cx.node.routes:
        n.notes.append("static routes on a switch are listed only where the vendor supports them")


def _vlan_csv(vids) -> str:
    v = sorted(vids)
    out, i = [], 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[j + 1] == v[j] + 1:
            j += 1
        out.append(str(v[i]) if i == j else f"{v[i]}-{v[j]}")
        i = j + 1
    return ",".join(out)


def _stp_port(n, name):
    """(path cost or None, root guard, BPDU guard, edge) the node configures for the port `name`."""
    st = n.stp
    if not st.enabled:
        return None, False, False, False
    return st.port_cost.get(name), name in st.root_guard, name in st.bpdu_guard, name in st.edge_ports


def _stp_unsupported(cfg, n, ports, what, root=True, bpdu=True, edge=True, cost=True):
    """Add a note for each per-port STP setting this platform cannot express."""
    miss = {"root_guard": root, "bpdu_guard": bpdu, "edge_ports": edge, "port_cost": cost}
    for p in ports:
        c, r, b, e = _stp_port(n, p.name)
        for key, on in (("root_guard", r), ("bpdu_guard", b), ("edge_ports", e), ("port_cost", c is not None)):
            if on and not miss[key]:
                cfg.notes.append(f"{p.name}: stp.{key} is not generated for {what}; set it with the platform's own tools")


def _stp_extra(n, name):
    """(port priority or None, loop guard, UDLD) the node configures for the port `name`."""
    st = n.stp
    if not st.enabled:
        return None, False, False
    return st.port_priority.get(name), name in st.loop_guard, name in st.udld


def _stp_extra_unsupported(cfg, n, ports, what, prio=False, loop=False, udld=False):
    ok = {"port_priority": prio, "loop_guard": loop, "udld": udld}
    for p in ports:
        pr, lg, ud = _stp_extra(n, p.name)
        for key, on in (("port_priority", pr is not None), ("loop_guard", lg), ("udld", ud)):
            if on and not ok[key]:
                cfg.notes.append(f"{p.name}: stp.{key} is not generated for {what}; set it with the platform's own tools")


def _instances_note(cfg, n, what):
    if n.stp.enabled and n.stp.mode in ("mstp", "pvst") and n.stp.instances:
        cfg.notes.append(f"stp.instances: {what} has no per-VLAN or multiple spanning trees, so all VLANs share one tree here. "
                         "Use a switch that runs MSTP or PVST+ if the instances matter")


# ---------------------------------------------------------------------------- Open vSwitch
def _ovs(cx: _Ctx, cfg: Config) -> Config:
    n, ports = cx.node, _ports(cx)
    ids = _vlan_ids(cx, ports)
    br = "br0"
    ln = [f"ovs-vsctl --may-exist add-br {br}"]
    if n.stp.enabled:
        if n.stp.mode != "rstp":
            cfg.notes.append(f"stp mode {n.stp.mode}: Open vSwitch speaks RSTP only; RSTP is configured")
        ln += [f"ovs-vsctl set bridge {br} rstp_enable=true other_config:rstp-priority={n.stp.priority}"]
        _instances_note(cfg, n, "Open vSwitch")
        _stp_unsupported(cfg, n, ports, "Open vSwitch", root=False, bpdu=False, edge=True, cost=True)
        _stp_extra_unsupported(cfg, n, ports, "Open vSwitch", prio=True)
    cfg.sections.append(("bridge and spanning tree", ln))
    ln = []
    for p in ports:
        if p.members:
            mode = {"lacp": "lacp=active", "active-backup": "bond_mode=active-backup", "static": "bond_mode=balance-slb"}[p.lag_mode]
            ln.append(f"ovs-vsctl --may-exist add-bond {br} {p.name} {' '.join(p.members)} {mode}"
                      + (f" other_config:lacp-time={p.lacp_rate}" if p.lag_mode == "lacp" and p.lacp_rate == "fast" else ""))
        else:
            ln.append(f"ovs-vsctl --may-exist add-port {br} {p.name}")
        if p.mode == "access":
            ln.append(f"ovs-vsctl set port {p.name} tag={p.vlan}")
        else:
            tr = "" if p.allowed is None else " trunks=" + ",".join(map(str, sorted(set(p.allowed) | ({p.native} if p.native else set()))))
            ln.append(f"ovs-vsctl set port {p.name} vlan_mode={'native-untagged tag=' + str(p.native) if p.native else 'trunk'}{tr}")
        c, r, b, e = _stp_port(n, p.name)
        if c is not None:
            ln.append(f"ovs-vsctl set port {p.name} other_config:rstp-path-cost={c}")
        if e:
            ln.append(f"ovs-vsctl set port {p.name} other_config:rstp-admin-edge=true")
        pr = _stp_extra(n, p.name)[0]
        if pr is not None:
            ln.append(f"ovs-vsctl set port {p.name} other_config:rstp-port-priority={pr}")
        if p.shutdown:
            ln.append(f"ip link set {p.name} down")
        if p.mtu != 1500:
            ln.append(f"ovs-vsctl set interface {p.name} mtu_request={p.mtu}")
    cfg.sections.append(("ports, trunks and bonds", ln))
    ln = []
    for s in n.svis:
        nm = f"vlan{s.vlan}"
        ln.append(f"ovs-vsctl --may-exist add-port {br} {nm} tag={s.vlan} -- set interface {nm} type=internal")
        ln += [f"ip addr add {a} dev {nm}" for a in s.addresses] + [f"ip link set {nm} up"]
    if n.gateway:
        ln.append(f"ip route replace default via {n.gateway}")
    cfg.sections.append(("management addresses (SVIs) and default gateway", ln))
    return cfg


# ---------------------------------------------------------------------------- Linux bridge
def _linux_sw(cx: _Ctx, cfg: Config) -> Config:
    n, ports = cx.node, _ports(cx)
    ids = _vlan_ids(cx, ports)
    br = "br0"
    ln = [f"ip link add {br} type bridge vlan_filtering 1" + (" stp_state 1" if n.stp.enabled else ""), f"ip link set {br} up"]
    if n.stp.enabled:
        ln.append(f"ip link set {br} type bridge priority {n.stp.priority}")
        if (n.stp.hello_time, n.stp.forward_delay, n.stp.max_age) != (2, 15, 20):         # the kernel counts in 1/100 s
            ln.append(f"ip link set {br} type bridge hello_time {n.stp.hello_time * 100} forward_delay {n.stp.forward_delay * 100} max_age {n.stp.max_age * 100}")
        cfg.notes.append("the Linux bridge implements classic STP only (no RSTP/MSTP); use Open vSwitch for RSTP")
        _instances_note(cfg, n, "the Linux bridge")
        _stp_unsupported(cfg, n, ports, "the Linux bridge (no portfast)", root=False, bpdu=False, edge=True, cost=False)
        _stp_extra_unsupported(cfg, n, ports, "the Linux bridge", prio=True)
    cfg.sections.append(("bridge", ln))
    ln = []
    for p in ports:
        if p.members:
            mode = {"lacp": "802.3ad", "active-backup": "active-backup", "static": "balance-xor"}[p.lag_mode]
            ln.append(f"ip link add {p.name} type bond mode {mode}" + (" lacp_rate fast" if p.lag_mode == "lacp" and p.lacp_rate == "fast" else ""))
            for m in p.members:
                ln += [f"ip link set {m} down", f"ip link set {m} master {p.name}"]
            ln.append(f"ip link set {p.name} up")
        ln += [f"ip link set {p.name} master {br}", f"ip link set {p.name} {'down' if p.shutdown else 'up'}", f"bridge vlan del dev {p.name} vid 1"]
        c, r, b, e = _stp_port(n, p.name)
        pr = _stp_extra(n, p.name)[0]
        if c is not None or r or b or pr is not None:
            ln.append(f"bridge link set dev {p.name}" + (f" cost {c}" if c is not None else "") + (f" priority {pr // 4}" if pr is not None else "")
                      + (" root_block on" if r else "") + (" guard on" if b else ""))
        if p.mode == "access":
            ln.append(f"bridge vlan add dev {p.name} vid {p.vlan} pvid untagged")
        else:
            ln += [f"bridge vlan add dev {p.name} vid {v}" for v in _trunk_vlans(p, ids)]
            if p.native:
                ln.append(f"bridge vlan add dev {p.name} vid {p.native} pvid untagged")
    cfg.sections.append(("ports, trunks and bonds", ln))
    ln = []
    for s in n.svis:
        nm = f"{br}.{s.vlan}"
        ln += [f"bridge vlan add dev {br} vid {s.vlan} self", f"ip link add link {br} name {nm} type vlan id {s.vlan}", f"ip link set {nm} up"]
        ln += [f"ip addr add {a} dev {nm}" for a in s.addresses]
    if n.gateway:
        ln.append(f"ip route replace default via {n.gateway}")
    cfg.sections.append(("management addresses (SVIs) and default gateway", ln))
    return cfg


# ---------------------------------------------------------------------------- RouterOS 7
def _ros_stp(n, name):
    c, r, b, e = _stp_port(n, name)
    pr = _stp_extra(n, name)[0]
    return ([f" path-cost={c}"] if c is not None else []) + ([f" priority=0x{pr:x}"] if pr is not None else []) + ([" bpdu-guard=yes"] if b else []) + ([" edge=yes"] if e else [])


def _ros_sw(cx: _Ctx, cfg: Config) -> Config:
    n, ports = cx.node, _ports(cx)
    ids = _vlan_ids(cx, ports)
    br = "bridge1"
    stp = {"stp": "stp", "rstp": "rstp", "mstp": "mstp", "pvst": "rstp"}[n.stp.mode]
    cfg.sections.append(("system and bridge", [f"/system identity set name={_safe(n.name)}",
                                               f"/interface bridge add name={br} vlan-filtering=no protocol-mode={stp if n.stp.enabled else 'none'}"
                                               + (f" priority=0x{n.stp.priority:x}" if n.stp.enabled else "")
                                               + (f" forward-delay={n.stp.forward_delay}s max-message-age={n.stp.max_age}s"
                                                  if n.stp.enabled and n.stp.mode == "stp" else "")]))
    if n.stp.enabled and n.stp.mode == "mstp" and n.stp.instances:
        cfg.sections.append(("MSTP instances", [f"/interface bridge set {br} region-name=topolab region-revision=1"] +
                             [f"/interface bridge msti add bridge={br} identifier={k} vlan-mapping={_vlan_csv(i.vlans)} priority=0x{i.priority:x}"
                              for k, i in enumerate(n.stp.instances, 1)]))
    elif n.stp.enabled and n.stp.mode == "pvst" and n.stp.instances:
        cfg.notes.append("stp.instances: RouterOS has no PVST; mode pvst is configured as RSTP with one tree. Use mode mstp for per-VLAN roots")
    _stp_unsupported(cfg, n, ports, "RouterOS (no root guard)", root=False, bpdu=True, edge=True, cost=True)
    _stp_extra_unsupported(cfg, n, ports, "RouterOS", prio=True)
    ln = []
    for p in ports:
        if p.members:
            mode = {"lacp": "802.3ad", "active-backup": "active-backup", "static": "balance-xor"}[p.lag_mode]
            ln.append(f"/interface bonding add name={p.name} slaves={','.join(p.members)} mode={mode}" + (" transmit-hash-policy=layer-2-and-3" if p.lag_mode == "lacp" else "")
                      + (" lacp-rate=1sec" if p.lag_mode == "lacp" and p.lacp_rate == "fast" else ""))
    for p in ports:
        pv = p.vlan if p.mode == "access" else (p.native or 1)
        ft = "admit-only-untagged-and-priority-tagged" if p.mode == "access" else ("admit-all" if p.native else "admit-only-vlan-tagged")
        ln.append(f"/interface bridge port add bridge={br} interface={p.dev} pvid={pv} frame-types={ft} ingress-filtering=yes" + (" disabled=yes" if p.shutdown else "")
                  + "".join(_ros_stp(n, p.name)))
    cfg.sections.append(("LAGs and bridge ports", ln))
    ln = []
    svi = {s.vlan for s in n.svis}
    for v in ids:
        tagged = [br] if v in svi else []
        untagged = []
        for p in ports:
            if p.mode == "access" and p.vlan == v:
                untagged.append(p.dev)
            elif p.mode == "trunk":
                if p.native == v:
                    untagged.append(p.dev)
                elif v in _trunk_vlans(p, ids):
                    tagged.append(p.dev)
        if tagged or untagged:
            ln.append(f"/interface bridge vlan add bridge={br} vlan-ids={v}" + (f" tagged={','.join(tagged)}" if tagged else "")
                      + (f" untagged={','.join(untagged)}" if untagged else "") + (f' comment="{_vname(cx, v)}"' if _vname(cx, v) else ""))
    cfg.sections.append(("VLAN table", ln))
    ln = []
    for s in n.svis:
        ln.append(f"/interface vlan add name=vlan{s.vlan} vlan-id={s.vlan} interface={br}")
        ln += [f"/ip address add address={a} interface=vlan{s.vlan}" for a in s.addresses]
    if n.gateway:
        ln.append(f"/ip route add dst-address=0.0.0.0/0 gateway={n.gateway}")
    cfg.sections.append(("management addresses (SVIs) and default gateway", ln))
    cfg.sections.append(("enable VLAN filtering LAST (earlier would cut your own session)", [f"/interface bridge set {br} vlan-filtering=yes"]))
    return cfg


# ---------------------------------------------------------------------------- VyOS 1.4
def _vyos_sw(cx: _Ctx, cfg: Config) -> Config:
    n, ports = cx.node, _ports(cx)
    ids = _vlan_ids(cx, ports)
    br = "br0"
    ln = [f"set system host-name {_safe(n.name)}", f"set interfaces bridge {br} enable-vlan"]
    if n.stp.enabled:
        ln += [f"set interfaces bridge {br} stp", f"set interfaces bridge {br} priority {n.stp.priority}"]
        _instances_note(cfg, n, "VyOS")
        _stp_unsupported(cfg, n, ports, "VyOS (no portfast)", root=True, bpdu=True, edge=False, cost=True)
        _stp_extra_unsupported(cfg, n, ports, "VyOS", prio=True)
        if (n.stp.hello_time, n.stp.forward_delay, n.stp.max_age) != (2, 15, 20):
            ln += [f"set interfaces bridge {br} hello-time {n.stp.hello_time}", f"set interfaces bridge {br} forwarding-delay {n.stp.forward_delay}",
                   f"set interfaces bridge {br} max-age {n.stp.max_age}"]
    cfg.sections.append(("system and bridge", ln))
    ln = []
    for p in ports:
        if p.members:
            mode = {"lacp": "802.3ad", "active-backup": "active-backup", "static": "xor-hash"}[p.lag_mode]
            ln.append(f"set interfaces bonding {p.dev} mode {mode}")
            if p.lag_mode == "lacp" and p.lacp_rate == "fast":
                ln.append(f"set interfaces bonding {p.dev} lacp-rate fast")
            ln += [f"set interfaces ethernet {m} bond-group {p.dev}" for m in p.members]
    for p in ports:
        b = f"set interfaces bridge {br} member interface {p.dev}"
        c, r, bg, e = _stp_port(n, p.name)
        if c is not None:
            ln.append(f"{b} cost {c}")
        pr = _stp_extra(n, p.name)[0]
        if pr is not None:
            ln.append(f"{b} priority {pr // 4}")
        if r:
            ln.append(f"{b} root-guard")
        if bg:
            ln.append(f"{b} bpdu-guard")
        if p.mode == "access":
            ln.append(f"{b} native-vlan {p.vlan}")
        else:
            if p.native:
                ln.append(f"{b} native-vlan {p.native}")
            ln += [f"{b} allowed-vlan {v}" for v in _trunk_vlans(p, ids)]
        if p.shutdown:
            ln.append(f"set interfaces {'bonding' if p.members else 'ethernet'} {p.dev} disable")
    cfg.sections.append(("bonds and bridge members", ln))
    ln = []
    for s in n.svis:
        ln += [f"set interfaces bridge {br} vif {s.vlan} address {a}" for a in s.addresses]
    if n.gateway:
        ln.append(f"set protocols static route 0.0.0.0/0 next-hop {n.gateway}")
    cfg.sections.append(("management addresses (SVIs) and default gateway", ln))
    cfg.sections.append(("apply", ["commit", "save"]))
    return cfg


# ---------------------------------------------------------------------------- Cisco IOS style
def _cisco(cx: _Ctx, cfg: Config) -> Config:
    n, ports = cx.node, _ports(cx)
    ids = _vlan_ids(cx, ports)
    cfg.notes.append("port names are the topology's own: replace them with your switch's (e.g. GigabitEthernet1/0/1) before pasting")
    ln = [f"hostname {_safe(n.name)}"]
    for v in ids:
        if v != 1:
            ln += [f"vlan {v}"] + ([f" name {_vname(cx, v)}"] if _vname(cx, v) else [])
    cfg.sections.append(("system and VLANs", ln))
    ln = []
    if n.stp.enabled:
        mode = {"stp": "pvst", "rstp": "rapid-pvst", "mstp": "mst", "pvst": "pvst"}[n.stp.mode]
        ln = [f"spanning-tree mode {mode}", f"spanning-tree vlan 1-4094 priority {n.stp.priority}"] + \
             ([f"spanning-tree vlan 1-4094 hello-time {n.stp.hello_time}", f"spanning-tree vlan 1-4094 forward-time {n.stp.forward_delay}",
               f"spanning-tree vlan 1-4094 max-age {n.stp.max_age}"] if (n.stp.hello_time, n.stp.forward_delay, n.stp.max_age) != (2, 15, 20) else []) if mode != "mst" else \
             ["spanning-tree mode mst", f"spanning-tree mst 0 priority {n.stp.priority}"]
        if n.stp.instances and n.stp.mode == "pvst":
            ln += [f"spanning-tree vlan {_vlan_csv(i.vlans)} priority {i.priority}" for i in n.stp.instances]
        elif n.stp.instances and n.stp.mode == "mstp":
            ln += ["spanning-tree mst configuration", " name topolab", " revision 1"] + [f" instance {k} vlan {_vlan_csv(i.vlans)}" for k, i in enumerate(n.stp.instances, 1)] + \
                  [" exit"] + [f"spanning-tree mst {k} priority {i.priority}" for k, i in enumerate(n.stp.instances, 1)]
            cfg.notes.append("MST: every switch of the region needs the same name, revision and instance-to-VLAN map (here: name topolab, revision 1)")
    else:
        ln = ["no spanning-tree vlan 1-4094"]
    cfg.sections.append(("spanning tree", ln))
    ln = []
    ch = 0
    for p in ports:
        if p.members:
            ch += 1
            if p.lag_mode == "active-backup":
                cfg.notes.append(f"{p.name}: active-backup has no IOS channel-group mode; members are left as separate trunks (use STP or a flex-link)")
            else:
                cm = "active" if p.lag_mode == "lacp" else "on"
                ln += [f"interface range {', '.join(p.members)}", f" channel-group {ch} mode {cm}"] \
                      + ([" lacp rate fast"] if p.lag_mode == "lacp" and p.lacp_rate == "fast" else []) + [" no shutdown", "!"]
        name = f"Port-channel{ch}" if p.members else p.name
        ln.append(f"interface {name}")
        if p.desc:
            ln.append(f" description {p.desc}")
        if p.mode == "access":
            ln += [" switchport mode access", f" switchport access vlan {p.vlan}"] + ([] if p.members else [" spanning-tree portfast"])
        else:
            ln.append(" switchport mode trunk")
            if p.allowed is not None:
                ln.append(f" switchport trunk allowed vlan {','.join(map(str, sorted(set(p.allowed) | ({p.native} if p.native else set()))))}")
            if p.native:
                ln.append(f" switchport trunk native vlan {p.native}")
        c, r, b, e = _stp_port(n, p.name)
        if c is not None:
            ln.append(f" spanning-tree cost {c}")
        pr, lg, ud = _stp_extra(n, p.name)
        if pr is not None:
            ln.append(f" spanning-tree port-priority {pr}")
        if lg:
            ln.append(" spanning-tree guard loop")
        if ud:
            ln.append(" udld port aggressive")
        if r:
            ln.append(" spanning-tree guard root")
        if b:
            ln.append(" spanning-tree bpduguard enable")
        if e and p.mode == "trunk":
            ln.append(" spanning-tree portfast trunk")
        elif e and p.members:
            ln.append(" spanning-tree portfast")
        ln += [" shutdown" if p.shutdown else " no shutdown", "!"]
    cfg.sections.append(("ports, trunks and port-channels", ln))
    ln = []
    for s in n.svis:
        ln.append(f"interface Vlan{s.vlan}")
        for a in s.addresses:
            i = ipaddress.ip_interface(a)
            ln.append(f" ip address {i.ip} {i.network.netmask}")
        ln += [" no shutdown", "!"]
    if n.gateway:
        ln.append(f"ip default-gateway {n.gateway}")
    cfg.sections.append(("management addresses (SVIs) and default gateway", ln))
    cfg.sections.append(("save", ["end", "write memory"]))
    return cfg


SWITCH_VENDORS = {"ovs": _ovs, "linux": _linux_sw, "routeros": _ros_sw, "vyos": _vyos_sw, "cisco": _cisco}


def vendor_of_switch(node) -> str:
    k, m = (node.kind or ""), (node.model or "").lower()
    if k == "routeros" or "mikrotik" in m:
        return "routeros"
    if k == "vyos":
        return "vyos"
    if k == "ovs":
        return "ovs"
    if k in ("linux", "frr"):
        return "linux"
    return "cisco"


def generate_switch(cx: _Ctx) -> Config:
    if cx.vendor not in SWITCH_VENDORS:
        raise ValueError(f"a switch can be generated for {', '.join(SWITCH_VENDORS)}, not {cx.vendor}")
    cfg = Config(cx.node.name, cx.vendor, mapping=dict(cx.map) if cx.vendor in ("vyos", "routeros") else {})
    cfg.notes = []
    _note_skipped(cx, cfg, [])
    return SWITCH_VENDORS[cx.vendor](cx, cfg)
