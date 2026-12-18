"""topology.yaml data model (schema version 1).

This module is the single source of truth. `topolab schema` exports the JSON Schema from it, so editors can
validate and auto-complete topology files. Structural validation (types, enums, unknown keys) happens here;
semantic validation (does this design actually work?) lives in checks.py and reports Diagnostics instead of
raising, so one run can list every problem.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME_RE = r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
ENDPOINT_RE = r"^[A-Za-z0-9][A-Za-z0-9_.-]*:[A-Za-z0-9][A-Za-z0-9_./-]*$"

Role = Literal["switch", "router", "firewall", "bng", "isp", "internet", "olt", "server", "host", "client", "cpe"]
Kind = Literal["linux", "frr", "vyos", "routeros", "pfsense", "ovs", "opnsense", "generic"]
VlanSet = Union[Literal["all"], list[int]]


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


def _ip_iface(s: str) -> str:
    try:
        ipaddress.ip_interface(s)
    except ValueError as e:
        raise ValueError(f"not an IP address with prefix length (e.g. 10.0.0.1/24): {s!r}") from e
    if "/" not in s:
        raise ValueError(f"address needs a prefix length (e.g. {s}/24)")
    return s


def _ip_addr(s: str) -> str:
    try:
        ipaddress.ip_address(s)
    except ValueError as e:
        raise ValueError(f"not an IP address: {s!r}") from e
    return s


def _vid(v: int) -> int:
    if not 1 <= v <= 4094:
        raise ValueError(f"VLAN id out of range 1-4094: {v}")
    return v


class Vlan(Base):
    id: int
    name: str
    subnet: Optional[str] = Field(None, description="IPv4/IPv6 prefix of this VLAN, e.g. 10.21.0.0/29")
    gateway: Optional[str] = Field(None, description="Default gateway (usually a VIP)")
    purpose: Optional[str] = None

    _v_id = field_validator("id")(_vid)

    @field_validator("subnet")
    @classmethod
    def _subnet(cls, s):
        if s is not None:
            try:
                ipaddress.ip_network(s, strict=True)
            except ValueError as e:
                raise ValueError(f"bad subnet {s!r}: {e}") from e
        return s

    @field_validator("gateway")
    @classmethod
    def _gw(cls, s):
        return _ip_addr(s) if s is not None else s


class SubInterface(Base):
    """A tagged L3 interface on a routed port or LAG (e.g. pfSense lagg0.21)."""
    vlan: int
    addresses: list[str] = Field(default_factory=list)
    vips: list[str] = Field(default_factory=list, description="Shared HA addresses (CARP/VRRP), no prefix length")
    description: Optional[str] = None

    _v_vlan = field_validator("vlan")(_vid)
    _v_addr = field_validator("addresses")(lambda v: [_ip_iface(x) for x in v])
    _v_vips = field_validator("vips")(lambda v: [_ip_addr(x) for x in v])


class Svi(Base):
    """A switched virtual interface: an L3 address of a bridging node inside one VLAN."""
    vlan: int
    addresses: list[str] = Field(default_factory=list)
    vips: list[str] = Field(default_factory=list)
    ospf_cost: int = Field(10, ge=1, le=65535, description="OSPF cost of sending out of this interface (subinterfaces use their parent's)")
    ospf_network: Literal["broadcast", "point-to-point"] = Field("broadcast", description="OSPF network type of this interface. broadcast elects a DR/BDR on the subnet; "
                                                                  "point-to-point has no election and suits a link with exactly two routers. Both ends should agree")
    ospf_priority: int = Field(1, ge=0, le=255, description="OSPF router priority for the DR/BDR election on a broadcast subnet: the highest wins, ties go to the highest router id; "
                               "0 means this interface never becomes DR or BDR")

    _v_vlan = field_validator("vlan")(_vid)
    _v_addr = field_validator("addresses")(lambda v: [_ip_iface(x) for x in v])
    _v_vips = field_validator("vips")(lambda v: [_ip_addr(x) for x in v])


class Interface(Base):
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_./-]*$")
    type: Literal["physical", "lag", "loopback"] = Field("physical", description="loopback: a virtual interface that is always up and sits on no cable "
                                                          "(router-id, BGP/iBGP peering address); give it a /32 and put it in OSPF")
    mode: Literal["access", "trunk", "routed"] = Field(
        "routed", description="access/trunk = bridged L2 port; routed = L3 port (untagged addresses and/or subinterfaces)")
    # L2
    vlan: Optional[int] = Field(None, description="access VLAN (mode: access)")
    native: Optional[int] = Field(None, description="untagged VLAN on a trunk; omit = untagged frames are dropped")
    allowed: VlanSet = Field("all", description='VLANs carried tagged on a trunk: "all" or a list')
    # L3
    addresses: list[str] = Field(default_factory=list)
    vips: list[str] = Field(default_factory=list)
    ospf_cost: int = Field(10, ge=1, le=65535, description="OSPF cost of sending out of this interface (subinterfaces use their parent's)")
    ospf_network: Literal["broadcast", "point-to-point"] = Field("broadcast", description="OSPF network type of this interface. broadcast elects a DR/BDR on the subnet; "
                                                                  "point-to-point has no election and suits a link with exactly two routers. Both ends should agree")
    ospf_priority: int = Field(1, ge=0, le=255, description="OSPF router priority for the DR/BDR election on a broadcast subnet: the highest wins, ties go to the highest router id; "
                               "0 means this interface never becomes DR or BDR")
    subinterfaces: list[SubInterface] = Field(default_factory=list)
    # LAG
    lag: Optional[str] = Field(None, description="physical port: name of the LAG interface it belongs to")
    lag_mode: Optional[Literal["lacp", "active-backup", "static"]] = Field(None, description="type: lag only")
    lacp_rate: Literal["slow", "fast"] = Field("slow", description="type: lag, lag_mode: lacp. How often LACPDUs are sent: slow = every 30 s "
                                               "(a dead member is noticed after 90 s without carrier), fast = every 1 s (3 s). Set the same on both ends")
    # physical
    speed: Optional[int] = Field(None, description="Mbit/s")
    mtu: int = 1500
    media: Optional[Literal["rj45", "sfp", "sfp+", "sfp28", "qsfp", "pon"]] = None
    shutdown: bool = False
    description: Optional[str] = None

    _v_addr = field_validator("addresses")(lambda v: [_ip_iface(x) for x in v])
    _v_vips = field_validator("vips")(lambda v: [_ip_addr(x) for x in v])

    @field_validator("vlan", "native")
    @classmethod
    def _v_one(cls, v):
        return _vid(v) if v is not None else v

    @field_validator("allowed")
    @classmethod
    def _v_allowed(cls, v):
        if isinstance(v, list):
            for x in v:
                _vid(x)
        return v

    @model_validator(mode="after")
    def _consistent(self):
        if self.mode == "access" and self.vlan is None:
            raise ValueError(f"{self.name}: mode access needs 'vlan'")
        if self.mode != "access" and self.vlan is not None:
            raise ValueError(f"{self.name}: 'vlan' is only for mode access (use native/allowed for trunks)")
        if self.type == "lag" and self.lag_mode is None:
            raise ValueError(f"{self.name}: type lag needs 'lag_mode'")
        if self.type == "loopback" and (self.lag or self.lag_mode or self.vlan is not None or self.native is not None or self.vips or self.subinterfaces
                                        or self.mode != "routed" or self.media or self.speed):
            raise ValueError(f"{self.name}: a loopback has only addresses (no lag, vlan, vips, subinterfaces, media or speed)")
        if self.type == "physical" and self.lag_mode is not None:
            raise ValueError(f"{self.name}: 'lag_mode' belongs on the LAG interface, not on member ports")
        if self.type == "lag" and self.lag is not None:
            raise ValueError(f"{self.name}: a LAG cannot be a member of another LAG")
        if self.mode in ("access", "trunk") and (self.addresses or self.vips or self.subinterfaces):
            raise ValueError(f"{self.name}: bridged ports carry no L3 config; use node 'svis'")
        if self.vips and not self.addresses:
            raise ValueError(f"{self.name}: vips need at least one address on the interface")
        return self


class StpInstance(Base):
    """One spanning-tree instance of an MSTP region, or a group of VLANs that get the same per-VLAN tree under PVST."""
    vlans: list[int] = Field(min_length=1, description="VLAN ids in this instance")
    priority: int = Field(32768, description="this bridge's priority in this instance (lower wins the root election; multiples of 4096). "
                          "Give each instance a different root to share the load over redundant links")

    _v_vlans = field_validator("vlans")(lambda v: [_vid(x) for x in v])

    @field_validator("priority")
    @classmethod
    def _prio(cls, v):
        if not 0 <= v <= 61440 or v % 4096:
            raise ValueError("priority must be a multiple of 4096 from 0 to 61440")
        return v


class StpConfig(Base):
    enabled: bool = False
    priority: int = Field(32768, description="lower wins root election; multiples of 4096")
    mode: Literal["stp", "rstp", "mstp", "pvst"] = Field("rstp", description="stp = classic 802.1D (30 s to 50 s to recover); rstp/mstp/pvst converge in about a second")
    hello_time: int = Field(2, ge=1, le=10, description="seconds between BPDUs")
    forward_delay: int = Field(15, ge=4, le=30, description="seconds in each of listening and learning (classic STP only)")
    max_age: int = Field(20, ge=6, le=40, description="seconds a classic bridge waits for a BPDU before it re-elects")
    instances: list[StpInstance] = Field(default_factory=list, description="mode mstp or pvst: per-instance priorities, so different VLANs get different root "
                                         "bridges and use different redundant links. VLANs in no instance use `priority`. Ignored in stp and rstp mode (one tree for every VLAN)")
    port_cost: dict[str, int] = Field(default_factory=dict, description="per-port path cost override (port name -> cost, 1 to 200000000). Default is 20 000 000 / speed in Mbit/s "
                                      "(1G = 20000). A lower cost makes the port preferred towards the root; set it on the receiving (root-side) port")
    root_guard: list[str] = Field(default_factory=list, description="ports with root guard: a superior BPDU there puts the port in a blocking state instead of "
                                  "letting a customer or edge switch become root. Use it on ports facing switches you do not control")
    bpdu_guard: list[str] = Field(default_factory=list, description="ports with BPDU guard: the port shuts down if it ever receives a BPDU. Use it on host-facing edge ports")
    edge_ports: list[str] = Field(default_factory=list, description="edge ports (portfast): forward at once without waiting for STP. Never use one toward another switch")
    port_priority: dict[str, int] = Field(default_factory=dict, description="per-port priority (port name -> 0 to 240, multiples of 16, default 128). Chooses between parallel links of equal cost "
                                          "to the same neighbour: the link whose port on the upstream bridge has the lower number carries the traffic, the other is blocked")
    loop_guard: list[str] = Field(default_factory=list, description="ports with loop guard: a root or alternate port that stops receiving BPDUs goes to a loop-inconsistent state "
                                  "instead of forwarding. Use it on ports toward the root, never together with root guard")
    udld: list[str] = Field(default_factory=list, description="ports with UDLD (aggressive): a one-way fibre or copper link is detected and the port shut down before it can form a loop")

    @field_validator("port_priority")
    @classmethod
    def _pprio(cls, v):
        for k, c in v.items():
            if not 0 <= c <= 240 or c % 16:
                raise ValueError(f"port_priority {k}: {c} must be a multiple of 16 from 0 to 240")
        return v

    @field_validator("port_cost")
    @classmethod
    def _pcost(cls, v):
        for k, c in v.items():
            if not 1 <= c <= 200_000_000:
                raise ValueError(f"port_cost {k}: {c} is outside 1 to 200000000")
        return v

    @field_validator("instances")
    @classmethod
    def _inst(cls, v):
        seen = {}
        for k, inst in enumerate(v):
            for vid in inst.vlans:
                if vid in seen:
                    raise ValueError(f"VLAN {vid} is in instances {seen[vid]} and {k}: a VLAN belongs to one instance")
                seen[vid] = k
        return v


class Route(Base):
    prefix: str
    via: Optional[str] = Field(None, description="next-hop address; omit it only for a `discard` route")
    discard: bool = Field(False, description="blackhole: matching traffic is dropped (a null route). The usual partner of a BGP or OSPF summary, "
                          "so traffic for an unused part of the summary does not loop on a default route")
    metric: int = Field(0, description="lower wins among routes with the same prefix; a route whose next hop is dead is skipped (gateway-group failover)")
    distance: int = Field(1, ge=1, le=255, description="administrative distance (default 1). A floating static route uses a value above the "
                          "dynamic protocol it backs up, e.g. 200 behind OSPF (110) or eBGP (20)")
    monitor: Optional[str] = Field(None, description="address beyond the next hop that must answer for this route to be used "
                                   "(gateway monitoring: pfSense dpinger, RouterOS check-gateway)")
    tag: Optional[int] = Field(None, ge=0, le=4294967295, description="route tag: a label you can match when redistributing "
                               "(`redistribute_deny_tags` on OSPF or BGP), the usual way to keep a route out of a protocol or stop a redistribution loop")

    @field_validator("prefix")
    @classmethod
    def _p(cls, s):
        ipaddress.ip_network(s, strict=False)
        return s

    _v_via = field_validator("via")(lambda v: _ip_addr(v) if v is not None else v)
    _v_mon = field_validator("monitor")(lambda v: _ip_addr(v) if v is not None else v)

    @model_validator(mode="after")
    def _via_or_discard(self):
        if self.discard and self.via is not None:
            raise ValueError("a discard route has no next hop: remove `via` (or remove `discard`)")
        if not self.discard and self.via is None:
            raise ValueError("a static route needs `via`, or `discard: true` for a blackhole")
        if self.discard and self.monitor is not None:
            raise ValueError("`monitor` needs a next hop")
        return self


def _area_id(v: str) -> str:
    """'0', '0.0.0.0' and 0 are the backbone; other areas are kept as given (a number or a dotted id)."""
    v = str(v).strip()
    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", v):
        return str(int(ipaddress.IPv4Address(v)))
    if not re.fullmatch(r"\d{1,10}", v) or int(v) > 4294967295:
        raise ValueError(f"bad OSPF area {v!r}: use a number or a dotted id")
    return str(int(v))


class OspfArea(Base):
    id: str = Field(description="area number or dotted id; 0 (or 0.0.0.0) is the backbone")
    networks: list[str] = Field(default_factory=list, description="interfaces whose subnet lies inside one of these prefixes belong to this area")

    @field_validator("id", mode="before")
    @classmethod
    def _id(cls, v):
        return _area_id(v)

    @field_validator("networks")
    @classmethod
    def _nets(cls, v):
        for x in v:
            ipaddress.ip_network(x, strict=False)
        return v


class OspfRange(Base):
    area: str = Field(description="the area whose routes are summarised when this ABR advertises them into the other areas")
    prefix: str = Field(description="the summary prefix, e.g. 10.1.0.0/16; every prefix of that area inside it is replaced by this one outside the area")

    @field_validator("area", mode="before")
    @classmethod
    def _a(cls, v):
        return _area_id(v)

    @field_validator("prefix")
    @classmethod
    def _p(cls, v):
        return str(ipaddress.ip_network(v, strict=False))


class Ospf(Base):
    """OSPF-lite: neighbours on a shared segment (same subnet) exchange connected prefixes; hop-count SPF."""
    enabled: bool = True
    networks: list[str] = Field(default_factory=list, description="prefixes to advertise; empty = all connected")
    default_originate: bool = False
    area: str = Field("0", description="area of every interface not matched by `areas` (0 = backbone)")
    nssa_areas: list[str] = Field(default_factory=list, description="areas this router treats as NSSA (not-so-stubby): like a stub area, but a router inside "
                                  "may redistribute external routes, which the rest of the network sees. Every router in the area must agree; not area 0, not also a stub")
    nssa_default_originate: bool = Field(False, description="an ABR of an NSSA sends the area a default route (OSPF `area X nssa default-information-originate`). "
                                         "Without it, routers inside the NSSA only know the routes of the area and the inter-area routes")
    no_summary_areas: list[str] = Field(default_factory=list, description="stub or NSSA areas this ABR makes totally stubby (`no-summary`): it sends the area only a default "
                                         "route, no inter-area routes, so the routers inside keep the smallest possible table. Applies on the ABR; internal routers need nothing")
    nssa_translator: Literal["candidate", "always", "never"] = Field(
        "candidate", description="ABR of an NSSA: whether it may translate the area's type-7 external routes into type-5 for the rest of the network. With several ABRs "
        "one is elected (the highest router id among the candidates; `always` ones always translate). `never` on every ABR keeps the area's externals inside it")
    router_id: Optional[str] = Field(None, description="OSPF router id (an IPv4 address). Default: the highest loopback address, else the highest interface address. "
                                     "It decides which ABR translates an NSSA's external routes")
    auth_key: Optional[str] = Field(None, description="MD5 authentication key (1 to 16 characters) used on every OSPF interface. Neighbours must use the same key or "
                                    "they never form an adjacency. It is stored in the file in clear text: keep real keys out of version control")
    redistribute_tag: Optional[int] = Field(None, ge=0, le=4294967295, description="tag stamped on every external route this router originates (overrides a static route's own tag). "
                                            "Carried through OSPF, so another router's `redistribute_deny_tags` can refuse it: the loop-prevention pattern for mutual redistribution")
    stub_areas: list[str] = Field(default_factory=list, description="areas this router treats as stub: no external routes inside them, the ABR sends "
                                  "a default route instead. Every router in the area must agree or they will not become neighbours")
    areas: list[OspfArea] = Field(default_factory=list, description="per-prefix area assignment; a router with interfaces in two areas is an ABR")
    passive_interfaces: list[str] = Field(default_factory=list, description="interfaces (or subinterfaces like eth0.10) whose subnet is still advertised "
                                          "but that form no OSPF adjacency: the usual setting for user LANs")
    ranges: list[OspfRange] = Field(default_factory=list, description="inter-area route summarisation on an ABR (OSPF `area range`)")
    summary_address: list[str] = Field(default_factory=list, description="external route summarisation on the router that redistributes (OSPF `summary-address`): every external route "
                                       "this router originates inside one of these prefixes is replaced by the prefix itself, so the rest of the network carries one route instead of many")
    redistribute: list[Literal["connected", "static", "bgp"]] = Field(
        default_factory=list, description="also advertise these routes of this node into OSPF")
    redistribute_deny: list[str] = Field(
        default_factory=list, description="prefixes (and their more-specifics) never redistributed into OSPF: the loop-prevention filter")
    redistribute_deny_tags: list[int] = Field(
        default_factory=list, description="static routes carrying one of these tags are never redistributed (a route-map match on tag)")
    reference_bandwidth_mbps: Optional[float] = Field(
        None, gt=0, description="auto-cost: an interface whose ospf_cost you did not set gets cost = this / the link's bandwidth_mbps (min 1), like "
        "`auto-cost reference-bandwidth` on a router. Interfaces on links without bandwidth_mbps, and SVIs, keep cost 10")
    redistribute_metric: int = Field(
        20, ge=0, le=16777214, description="external metric added to redistributed routes (default 20, as on most routers); also set on default_originate")
    redistribute_metric_type: Literal["e1", "e2"] = Field(
        "e2", description="e2 (default): routers compare external routes by this metric only and use the cost to reach the originator just to break ties. "
        "e1: the cost to reach the originator is added, so the closer exit wins")
    maximum_paths: Optional[int] = Field(None, ge=1, le=64, description="install at most this many equal-cost next hops per prefix (omit = all of them)")
    distance: int = Field(110, ge=1, le=255, description="administrative distance of OSPF routes (default 110): the value a floating static route has to beat or lose to")
    hello_interval: int = Field(10, ge=1, le=65535, description="seconds between hellos on every interface. Neighbours must use the same hello and dead interval, "
                                "or they never form an adjacency")
    dead_interval: int = Field(40, ge=2, le=65535, description="seconds without a hello before a neighbour is declared down (a failover detection time: lower is faster)")
    bfd: bool = Field(False, description="run BFD with every OSPF neighbour (when the neighbour does too): failure detection takes the BFD interval x multiplier "
                      "instead of the dead interval")

    @model_validator(mode="after")
    def _timers(self):
        if self.dead_interval <= self.hello_interval:
            raise ValueError(f"dead_interval ({self.dead_interval}) must be larger than hello_interval ({self.hello_interval})")
        return self

    @field_validator("router_id")
    @classmethod
    def _rid(cls, v):
        if v is not None:
            ipaddress.IPv4Address(v)
        return v

    @field_validator("auth_key")
    @classmethod
    def _auth(cls, v):
        if v is not None and not re.fullmatch(r"[!-~]{1,16}", v):
            raise ValueError("auth_key must be 1 to 16 printable characters without spaces")
        return v

    @field_validator("summary_address")
    @classmethod
    def _summ(cls, v):
        return [str(ipaddress.ip_network(x, strict=False)) for x in v]

    @field_validator("stub_areas", "nssa_areas", "no_summary_areas", mode="before")
    @classmethod
    def _stubs(cls, v):
        out = [_area_id(x) for x in v]
        if "0" in out:
            raise ValueError("area 0 (the backbone) cannot be a stub or NSSA area")
        return out

    @model_validator(mode="after")
    def _stub_nssa(self):
        both = set(self.stub_areas) & set(self.nssa_areas)
        if both:
            raise ValueError(f"area {sorted(both)[0]} is listed as both stub and NSSA")
        extra = set(self.no_summary_areas) - set(self.stub_areas) - set(self.nssa_areas)
        if extra:
            raise ValueError(f"no_summary_areas lists area {sorted(extra)[0]}, which is not a stub or NSSA area on this router")
        return self

    @field_validator("area", mode="before")
    @classmethod
    def _area(cls, v):
        return _area_id(v)

    @field_validator("redistribute_deny")
    @classmethod
    def _rd(cls, v):
        for x in v:
            ipaddress.ip_network(x, strict=False)
        return v

    @field_validator("networks")
    @classmethod
    def _n(cls, v):
        for x in v:
            ipaddress.ip_network(x, strict=True)
        return v


_COMM_RE = r"\d{1,10}:\d{1,5}|\d{1,10}:\d{1,10}:\d{1,10}"      # ASN:value, or a large community (RFC 8092) global:local1:local2

class BgpNeighbor(Base):
    """One eBGP session. It only comes up when the other node configures the matching session back."""
    peer: str = Field(description="the neighbour's address: on a shared segment, or (iBGP, or eBGP with `multihop`) a loopback reachable through the IGP, "
                      "in which case this side needs `update_source` too")
    update_source: Optional[str] = Field(None, description="interface of this node whose address the session is sourced from (a loopback, for loopback peering). "
                                         "The neighbour's `peer` for us must be that address")
    multihop: bool = Field(False, description="eBGP only: allow the neighbour to be more than one hop away (needed for eBGP between loopbacks)")
    bfd: bool = Field(False, description="run BFD for this session (when the neighbour does too): a failure is detected in the BFD interval x multiplier, not the hold time")
    remote_as: int = Field(ge=1, le=4294967295)
    relationship: Optional[Literal["customer", "provider", "peer"]] = Field(
        None, description="what the neighbour is to us. When set, standard policy applies: routes learned from a provider or peer are "
        "never exported to another provider or peer (no transit leak)")
    import_deny: list[str] = Field(default_factory=list, description="prefixes (and their more-specifics) refused from this neighbour")
    export_deny: list[str] = Field(default_factory=list, description="prefixes (and their more-specifics) never sent to this neighbour")
    default_originate: bool = Field(False, description="send a default route to this neighbour")
    local_pref: int = Field(100, ge=0, le=4294967295, description="preference for routes learned from this neighbour; higher wins, "
                            "and is checked before AS-path length (use it to make one provider primary and another backup)")
    prepend: int = Field(0, ge=0, le=10, description="extra copies of our AS number added when sending to this neighbour, "
                         "which makes our routes look longer to it (steers its traffic towards our other links)")
    med: int = Field(0, ge=0, le=4294967295, description="MED we send to this neighbour (eBGP): lower is preferred by it, but only "
                     "between routes from the same neighbouring AS, after local-pref and AS-path length")
    community: list[str] = Field(
        default_factory=list, description="communities attached to routes we send to this neighbour: the well-known no-export (keeps them inside "
        "the receiving AS) and no-advertise (stops them at the receiver), or custom ASN:value tags (e.g. 65001:80) that the receiver can act on "
        "with `community_local_pref`")

    @field_validator("community")
    @classmethod
    def _comm(cls, v):
        for c in v:
            if c not in ("no-export", "no-advertise") and not re.fullmatch(_COMM_RE, c):
                raise ValueError(f"community {c!r}: use no-export, no-advertise or ASN:value like 65001:80")
        return list(dict.fromkeys(v))
    remove_private_as: bool = Field(False, description="eBGP: when what we send carries only private AS numbers (64512-65534, 4200000000-4294967294), "
                                    "strip them before adding our own AS: a provider hides its customers' private ASNs from the Internet")
    allow_as_in: int = Field(0, ge=0, le=10, description="accept routes that already contain our own AS up to this many times (0 = reject, the loop check). "
                             "Needed by sites of one customer that share an AS number across a provider (hub and spoke over a VPN)")
    as_override: bool = Field(False, description="eBGP: replace the neighbour's own AS in the path we send it with ours. Lets a customer site that "
                              "reuses one AS number at several places talk through a provider without the receiver rejecting the path as a loop (the provider-side partner of allow_as_in)")
    local_as: Optional[int] = Field(None, ge=1, le=4294967295, description="the AS number we present to this neighbour instead of ours (AS migration, or taking over "
                                    "a network without touching its peers). We send it in front of our own AS and put it in front of what we receive, unless the options below say otherwise")
    local_as_replace: bool = Field(False, description="with local_as: send only the local AS, not our real one as well (replace-as)")
    local_as_no_prepend: bool = Field(False, description="with local_as: do not put the local AS in front of routes received from this neighbour (no-prepend)")
    import_deny_communities: list[str] = Field(default_factory=list, description="refuse routes from this neighbour that carry any of these communities")
    export_deny_communities: list[str] = Field(default_factory=list, description="never send this neighbour routes that carry any of these communities")
    community_scrub: bool = Field(False, description="remove every community from routes sent to this neighbour (then add `community`): ISPs "
                                  "scrub customer tags so they do not leak to peers")
    weight: int = Field(0, ge=0, le=65535, description="Cisco/FRR-style weight of routes learned from this neighbour: local to this router, "
                        "higher wins and is checked before local-pref (use it for a per-router override)")
    max_prefix: Optional[int] = Field(None, ge=1, description="accept at most this many prefixes from this neighbour; past it the session is torn down "
                                      "and none of its routes are used (protection against a leak or a full table)")
    route_reflector_client: bool = Field(False, description="iBGP only: this neighbour is our route-reflector client, so we reflect "
                                         "iBGP routes to and from it (the full-mesh rule is relaxed for it)")

    @field_validator("peer")
    @classmethod
    def _peer(cls, v):
        return _ip_addr(v)

    @field_validator("import_deny_communities", "export_deny_communities")
    @classmethod
    def _dc(cls, v):
        for c in v:
            if c not in ("no-export", "no-advertise") and not re.fullmatch(_COMM_RE, c):
                raise ValueError(f"community {c!r}: use no-export, no-advertise or ASN:value like 65001:80")
        return list(dict.fromkeys(v))

    @field_validator("import_deny", "export_deny")
    @classmethod
    def _deny(cls, v):
        for x in v:
            ipaddress.ip_network(x, strict=False)
        return v


class BgpAggregate(Base):
    prefix: str = Field(description="summary prefix originated while at least one more-specific route is in this router's BGP table")
    summary_only: bool = Field(False, description="stop advertising the more-specifics inside the summary (like `summary-only`)")
    as_set: bool = Field(False, description="carry the AS numbers of the more-specifics in the summary's AS path (like `as-set`), so the AS-path loop "
                         "check still works for networks inside the summary")

    @field_validator("prefix")
    @classmethod
    def _p(cls, v):
        return str(ipaddress.ip_network(v, strict=False))


class Bgp(Base):
    """BGP-lite. Best path: highest local-pref, then shortest AS path (lowest neighbour address breaks ties);
    AS-path loop prevention and prepending. A neighbour with the same AS is iBGP: next-hop-self, full mesh or route reflection
    (route_reflector_client, optional cluster_id; reflectors may peer with each other), no confederations. Peering over loopbacks needs update_source (and multihop for eBGP). MED, optional multipath, the well-known no-export and no-advertise communities. No other communities or multihop; aggregation is `aggregates` (as-set optional, no atomic-aggregate)."""
    enabled: bool = True
    asn: int = Field(ge=1, le=4294967295)
    networks: list[str] = Field(default_factory=list, description="prefixes to originate; each must already be in the node's RIB (connected or static)")
    neighbors: list[BgpNeighbor] = Field(default_factory=list)
    keepalive: int = Field(60, ge=1, le=65535, description="seconds between BGP keepalives")
    holdtime: int = Field(180, ge=3, le=65535, description="seconds without a keepalive before the session is dropped (the two ends use the lower). "
                          "This is how long a silent failure takes to notice unless BFD is on")
    cluster_id: Optional[str] = Field(None, description="route-reflector cluster id (default: this node's name). Reflectors that serve the same clients share "
                                      "one id; a reflector drops a route that already carries its cluster id, which stops reflection loops")
    maximum_paths: int = Field(1, ge=1, le=16, description="install up to this many equal-cost BGP paths (same local-pref, AS-path length "
                               "and type, MED-equal within one neighbouring AS): ECMP over BGP")
    community_local_pref: dict[str, int] = Field(
        default_factory=dict, description="set local-pref on routes that carry a community, e.g. {\"65001:80\": 80}: a customer tags its backup link "
        "and the provider ranks it lower. Overrides the neighbour's local_pref; on iBGP each router applies its own table")
    community_prepend: dict[str, int] = Field(
        default_factory=dict, description="service communities this AS offers: routes that arrive carrying the key are sent to eBGP neighbours with our AS "
        "prepended this many extra times, e.g. {\"65001:3\": 3}. A customer tags a prefix to steer traffic away without asking for a config change")
    accept_blackhole: bool = Field(False, description="remote-triggered blackhole: a route that carries the well-known blackhole community 65535:666 "
                                   "is installed as a discard route here, so a customer under attack can ask its provider to drop traffic to one prefix")
    always_compare_med: bool = Field(False, description="compare MED between routes from different neighbouring ASes too (default: only within one AS)")
    ebgp_distance: int = Field(20, ge=1, le=255, description="administrative distance of eBGP routes (default 20)")
    ibgp_distance: int = Field(200, ge=1, le=255, description="administrative distance of iBGP routes (default 200)")
    aggregates: list[BgpAggregate] = Field(default_factory=list, description="route aggregation: originate a summary prefix while a more-specific exists")
    redistribute: list[Literal["connected", "static", "ospf"]] = Field(
        default_factory=list, description="also originate these routes of this node into BGP")
    redistribute_deny: list[str] = Field(
        default_factory=list, description="prefixes (and their more-specifics) never redistributed into BGP: the loop-prevention filter")
    redistribute_deny_tags: list[int] = Field(
        default_factory=list, description="static routes carrying one of these tags are never redistributed (a route-map match on tag)")

    @field_validator("community_local_pref")
    @classmethod
    def _clp(cls, v):
        for k, lp in v.items():
            if not re.fullmatch(_COMM_RE, k):
                raise ValueError(f"community_local_pref key {k!r}: use ASN:value like 65001:80, or a large community like 65001:1:2")
            if not 0 <= lp <= 4294967295:
                raise ValueError("local-pref must be 0..4294967295")
        return v

    @field_validator("community_prepend")
    @classmethod
    def _cp(cls, v):
        for k, n in v.items():
            if not re.fullmatch(_COMM_RE, k):
                raise ValueError(f"community_prepend key {k!r}: use ASN:value like 65001:3, or a large community like 65001:1:2")
            if not 1 <= n <= 10:
                raise ValueError("community_prepend count must be 1..10")
        return v

    @field_validator("redistribute_deny")
    @classmethod
    def _rd(cls, v):
        for x in v:
            ipaddress.ip_network(x, strict=False)
        return v

    @field_validator("networks")
    @classmethod
    def _n(cls, v):
        for x in v:
            ipaddress.ip_network(x, strict=True)
        return v


class AclRule(Base):
    """Stateless match on transit traffic, first match wins. Replies of a permitted flow pass (stateful)."""
    action: Literal["permit", "deny"]
    src: str = "any"
    dst: str = "any"
    proto: Optional[Literal["tcp", "udp", "icmp"]] = None
    port: Optional[int] = Field(None, ge=1, le=65535, description="destination port (1-65535); needs proto tcp or udp, and a rule with a port never matches a plain ping")
    comment: Optional[str] = None
    log: bool = Field(False, description="log packets that match this rule (generated config only; the simulation ignores it)")
    in_if: Optional[str] = Field(None, description="match only traffic that arrives on this interface of the node (direction-aware rule)")
    out_if: Optional[str] = Field(None, description="match only traffic that leaves on this interface of the node")

    @field_validator("src", "dst")
    @classmethod
    def _p(cls, v):
        if v != "any":
            ipaddress.ip_network(v, strict=False)
        return v


class NatExempt(Base):
    """Traffic that is NOT masqueraded even though it leaves through a `nat` interface: the usual case is traffic to a VPN or a partner network."""
    src: str = "any"
    dst: str = "any"
    comment: Optional[str] = None

    @field_validator("src", "dst")
    @classmethod
    def _p(cls, v):
        if v != "any":
            ipaddress.ip_network(v, strict=False)
        return v


class Zone(Base):
    name: str = Field(pattern=NAME_RE)
    interfaces: list[str] = Field(default_factory=list, description="interfaces of this node in the zone (an SVI is `svi<vlan>`)")


class ZoneRule(Base):
    """One rule of the policy between two zones. First match wins; no match falls to the node's `zone_default`."""
    from_: str = Field(alias="from", description="zone the traffic comes from")
    to: str = Field(description="zone the traffic goes to")
    action: Literal["permit", "deny"] = "permit"
    src: str = "any"
    dst: str = "any"
    proto: Optional[Literal["tcp", "udp", "icmp"]] = None
    port: Optional[int] = Field(None, ge=1, le=65535, description="destination port; needs proto tcp or udp")
    comment: Optional[str] = None
    log: bool = False

    @field_validator("src", "dst")
    @classmethod
    def _p(cls, v):
        if v != "any":
            ipaddress.ip_network(v, strict=False)
        return v


class MgmtRule(Base):
    """Traffic to the device itself that the local (input) firewall lets in once `management_allow` is set."""
    src: str = Field("any", description="who may connect: an address or prefix, or `any`")
    proto: Literal["tcp", "udp"] = "tcp"
    port: int = Field(22, ge=1, le=65535)
    comment: Optional[str] = None

    @field_validator("src")
    @classmethod
    def _s(cls, v):
        if v != "any":
            ipaddress.ip_network(v, strict=False)
        return v


class Service(Base):
    name: str
    port: int = Field(ge=1, le=65535)
    proto: Literal["tcp", "udp"] = "tcp"


class PortForward(Base):
    """Destination NAT: traffic arriving on `iface` for one of its addresses and `port` is sent on to `to` (an inside server)."""
    iface: str = Field(description="interface of this node that faces the outside (the public address is the one on it)")
    port: int = Field(ge=1, le=65535)
    proto: Literal["tcp", "udp"] = "tcp"
    to: str = Field(description="inside address the traffic is forwarded to")
    to_port: Optional[int] = Field(None, ge=1, le=65535, description="port on the inside host; default = port")

    _v_to = field_validator("to")(_ip_addr)


class StaticNat(Base):
    """Static 1:1 NAT: `outside` (an address on `iface`) and `inside` stand for each other. Anything sent to `outside` reaches `inside` on every port,
    and `inside` is seen as `outside` when it talks out through `iface`. It is used instead of masquerade for that host."""
    iface: str = Field(description="interface of this node that faces the outside; `outside` must be one of its addresses")
    outside: str = Field(description="the public address of the inside host (IPv4)")
    inside: str = Field(description="the inside host's real address (IPv4)")
    comment: str = ""

    @model_validator(mode="after")
    def _v4(self):
        for k in ("outside", "inside"):
            try:
                a = ipaddress.ip_address(getattr(self, k))
            except ValueError as e:
                raise ValueError(f"nat_static {k}: not an IP address: {getattr(self, k)!r}") from e
            if a.version != 4:
                raise ValueError(f"nat_static {k}: {a} is IPv6; static NAT is IPv4 only (IPv6 normally needs no NAT)")
        if self.outside == self.inside:
            raise ValueError("nat_static: outside and inside are the same address, so nothing is translated")
        return self


class Nat66(Base):
    """IPv6 network prefix translation (NPTv6, RFC 6296): addresses of `inside` leave through `iface` as the same host in `outside`, and traffic to
    `outside` is sent back to `inside`. Stateless and one to one, so no ports or sessions are involved. Both prefixes have the same length."""
    iface: str = Field(description="interface of this node that faces the outside")
    inside: str = Field(description="the internal (usually unique-local, fd00::/8) prefix, e.g. fd00:1::/64")
    outside: str = Field(description="the external prefix it is translated to, e.g. 2001:db8:1::/64; the upstream must route it to this node")
    comment: str = ""

    @model_validator(mode="after")
    def _p(self):
        try:
            a, b = ipaddress.ip_network(self.inside, strict=False), ipaddress.ip_network(self.outside, strict=False)
        except ValueError as e:
            raise ValueError(f"nat66: not an IP prefix: {e}") from e
        if a.version != 6 or b.version != 6:
            raise ValueError("nat66: both prefixes must be IPv6")
        if a.prefixlen != b.prefixlen:
            raise ValueError(f"nat66: inside /{a.prefixlen} and outside /{b.prefixlen} must have the same length (NPTv6 maps one to one)")
        if a.prefixlen > 64:
            raise ValueError("nat66: prefixes longer than /64 would overlap the interface identifier; use /64 or shorter")
        if a == b:
            raise ValueError("nat66: inside and outside are the same prefix, so nothing is translated")
        return self


class BfdConfig(Base):
    """BFD timers of this node, used by every BFD session (OSPF `bfd`, BGP neighbour `bfd`). The pair negotiates the slower interval."""
    interval_ms: int = Field(300, ge=10, le=60000, description="transmit interval; detection time = the slower of the two ends' intervals x the multiplier")
    multiplier: int = Field(3, ge=2, le=50, description="missed packets before the session is declared down")


class Node(Base):
    name: str = Field(pattern=NAME_RE)
    role: Role
    kind: Optional[Kind] = Field(None, description="runtime image family used by exporters; default depends on role")
    model: Optional[str] = Field(None, description="hardware model, e.g. a catalog id")
    image: Optional[str] = Field(None, description="container/VM image override")
    forwards: Optional[bool] = Field(None, description="routes between its L3 interfaces; default by role")
    gateway: Optional[str] = Field(None, description="default gateway of non-routing nodes (IPv4 or IPv6)")
    gateway6: Optional[str] = Field(None, description="IPv6 default gateway for a dual-stack node whose `gateway` is IPv4")
    ha_group: Optional[str] = None
    position: Optional[list[int]] = Field(None, description="where the web UI diagram draws this device, [x, y] in pixels; set by dragging a device, and ignored by every check, export and generated config")
    stp: StpConfig = Field(default_factory=StpConfig)
    bfd: BfdConfig = Field(default_factory=BfdConfig, description="BFD timers used by this node's BFD sessions")
    interfaces: list[Interface] = Field(default_factory=list)
    svis: list[Svi] = Field(default_factory=list)
    routes: list[Route] = Field(default_factory=list)
    ospf: Optional[Ospf] = None
    bgp: Optional[Bgp] = None
    nat: list[str] = Field(default_factory=list, description="interface names whose egress traffic is masqueraded to the interface address (IPv4)")
    nat_sources: dict[str, list[str]] = Field(default_factory=dict, description="limit the masquerade of an interface in `nat` to traffic from these prefixes, "
                                                "e.g. {wan: [10.0.1.0/24]}: other sources leave with their own address (or are dropped upstream). An interface with no entry masquerades everything")
    nat_exempt: list[NatExempt] = Field(default_factory=list, description="traffic that is never masqueraded (matched on source and destination), checked before `nat`: "
                                        "site-to-site VPN and partner traffic that must keep its real address")
    nat66: list[Nat66] = Field(default_factory=list, description="IPv6 prefix translation (NPTv6): inside prefix <-> outside prefix, one to one, no ports (see `Nat66`)")
    nat_static: list[StaticNat] = Field(default_factory=list, description="static 1:1 NAT: one public address per inside host, in both directions (see `StaticNat`)")
    port_forwards: list[PortForward] = Field(default_factory=list, description="destination NAT: publish an inside server on one of this node's addresses")
    acl: list[AclRule] = Field(default_factory=list)
    acl_default: Literal["permit", "deny"] = "permit"
    zones: list[Zone] = Field(default_factory=list, description="zone-based policy: group this node's interfaces into zones. Traffic between two zones is decided by "
                              "`zone_policy` (then `zone_default`); traffic inside a zone follows `intra_zone`; traffic touching an interface in no zone, and anything "
                              "the zone policy lets through by falling off its end (zone_default: permit), is decided by `acl`")
    zone_policy: list[ZoneRule] = Field(default_factory=list)
    zone_default: Literal["deny", "permit"] = Field("deny", description="between two zones, traffic no zone_policy rule matches")
    intra_zone: Literal["permit", "deny"] = Field("permit", description="traffic that stays inside one zone")
    management_allow: list[MgmtRule] = Field(default_factory=list, description="protect the device itself: when set, the generated input firewall drops everything "
                                             "except replies, ping, the routing/HA protocols this node runs, and these rules. Config only: the simulation does not model traffic to a router")
    antispoof: bool = Field(False, description="ask the generated config to drop packets whose source address could not arrive on that interface (reverse-path filter). Config only")
    services: list[Service] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    description: Optional[str] = None

    @field_validator("gateway")
    @classmethod
    def _gw(cls, s):
        return _ip_addr(s) if s is not None else s

    @field_validator("position")
    @classmethod
    def _position(cls, v):
        if v is not None and (len(v) != 2 or not all(0 <= c <= 20000 for c in v)):
            raise ValueError("position is [x, y], each from 0 to 20000")
        return v

    @field_validator("gateway6")
    @classmethod
    def _gw6(cls, s):
        if s is None:
            return s
        s = _ip_addr(s)
        if ipaddress.ip_address(s).version != 6:
            raise ValueError(f"gateway6 must be an IPv6 address, got {s}")
        return s

    @field_validator("nat_sources")
    @classmethod
    def _natsrc(cls, v):
        for k, prefixes in v.items():
            if not prefixes:
                raise ValueError(f"nat_sources[{k!r}] is empty: leave the interface out to masquerade everything")
            for p in prefixes:
                ipaddress.ip_network(p, strict=False)
        return v

    @model_validator(mode="after")
    def _one_gw_per_family(self):
        if self.gateway6 and self.gateway and ipaddress.ip_address(self.gateway).version == 6:
            raise ValueError("`gateway` is already IPv6; use gateway6 only next to an IPv4 gateway")
        return self


class Link(Base):
    id: Optional[str] = Field(None, description="cable id, e.g. C13; auto-numbered if omitted")
    a: str = Field(pattern=ENDPOINT_RE, description="node:interface")
    b: str = Field(pattern=ENDPOINT_RE, description="node:interface")
    role: Optional[str] = Field(None, description="isp, ha, isl, trunk, uplink, pon, mgmt, home ... (free text, used for colouring)")
    vlan: Optional[int] = Field(None, description="name for an untagged L3 point-to-point link (no switch in between)")
    description: Optional[str] = None
    latency_ms: Optional[float] = Field(None, ge=0, le=10000, description="one-way propagation + serialisation delay of this cable, in milliseconds (unset = 0)")
    bandwidth_mbps: Optional[float] = Field(None, gt=0, le=10000000, description="link capacity in Mbit/s (unset = unknown; ignored when finding the bottleneck)")

    @field_validator("vlan")
    @classmethod
    def _v(cls, v):
        return _vid(v) if v is not None else v


class HaGroup(Base):
    name: str
    protocol: Literal["carp", "vrrp", "mlag", "stack", "none"] = "carp"
    members: list[str] = Field(min_length=1, description="order = priority: the first living member owns the VIPs")
    advert_interval_ms: int = Field(1000, ge=10, le=60000, description="VRRP/CARP advertisement interval: a failed master is replaced after about three of them")
    track_links: bool = Field(False, description="a member with any dead cable (link down or peer powered off) is demoted below healthy members. "
                              "Off = plain CARP: a member that lost its uplink keeps the VIP and black-holes traffic")


class Intent(Base):
    """A connectivity requirement that must hold in the baseline and (ideally) under single failures."""
    name: str
    from_: str = Field(alias="from")
    to: str
    expect: Literal["reachable", "unreachable"] = "reachable"
    proto: Optional[Literal["tcp", "udp", "icmp"]] = None
    port: Optional[int] = Field(None, ge=1, le=65535, description="destination port (1-65535); needs proto tcp or udp; omit for a plain ping")
    max_rtt_ms: Optional[float] = Field(None, gt=0, description="a reachable intent also fails when the path's round-trip latency (twice the sum of link latency_ms) is above this")
    min_bandwidth_mbps: Optional[float] = Field(None, gt=0, description="a reachable intent also fails when the narrowest link with a set bandwidth_mbps on the path is below this")


class ScenarioExpect(Base):
    intent: Optional[str] = None
    from_: Optional[str] = Field(None, alias="from")
    to: Optional[str] = None
    reachable: bool = True
    max_outage_ms: Optional[int] = Field(None, ge=0, description="the estimated failover time (`topolab convergence`) must not exceed this; the flow must recover")

    @model_validator(mode="after")
    def _one(self):
        if self.intent is None and not (self.from_ and self.to):
            raise ValueError("expect needs 'intent' or both 'from' and 'to'")
        return self


class Scenario(Base):
    name: str
    description: Optional[str] = None
    fail: list[str] = Field(default_factory=list, description='"node:<name>" or "link:<id>"')
    expect: list[ScenarioExpect] = Field(default_factory=list)

    @field_validator("fail")
    @classmethod
    def _fail(cls, v):
        for x in v:
            if not re.match(r"^(node|link):\S+$", x):
                raise ValueError(f"fail entries look like 'node:pf-main' or 'link:C01', got {x!r}")
        return v


class Meta(Base):
    name: str = "topology"
    description: Optional[str] = None


class Suppress(Base):
    """Acknowledge a known finding so it stops showing up: only warnings and info can be suppressed, and a reason is required."""
    code: str = Field(pattern=r"^[A-Z0-9]+(-[A-Z0-9]+)+$", description="check code, e.g. ROUTE-NO-DEFAULT")
    where: Optional[str] = Field(None, description="only findings whose location contains this text (a node, link id or interface); omit for every location")
    reason: str = Field(min_length=1, description="why this is accepted")


class SubscriberProfile(Base):
    name: str = Field(pattern=NAME_RE)
    down_mbps: float = Field(gt=0, description="plan speed towards the subscriber")
    up_mbps: float = Field(gt=0, description="plan speed from the subscriber")
    auth: Literal["pppoe", "ipoe"] = Field("pppoe", description="pppoe: a session per subscriber, counted against the BNG's session limit; ipoe: DHCP, identified by option 82 / VLAN")
    share: float = Field(1.0, gt=0, le=1, description="fraction of all subscribers on this plan (the shares should add up to 1)")


class Cgnat(Base):
    public_pools: list[str] = Field(description="public IPv4 blocks the CGNAT translates to, e.g. [203.0.113.0/28]")
    private_pool: str = Field("100.64.0.0/10", description="address block subscribers get before translation (RFC 6598 shared space by default)")
    ports_per_subscriber: int = Field(2000, ge=64, le=64512, description="TCP/UDP source ports reserved per subscriber on a public address (deterministic NAT block size)")
    port_range_start: int = Field(1024, ge=1, le=65000, description="lowest translated port; the ports below it are not handed out")

    @field_validator("public_pools")
    @classmethod
    def _pools(cls, v):
        for p in v:
            try:
                n = ipaddress.ip_network(p, strict=True)
            except ValueError as e:
                raise ValueError(f"not a network (e.g. 203.0.113.0/28): {p!r}") from e
            if n.version != 4:
                raise ValueError(f"CGNAT pools are IPv4: {p}")
        if not v:
            raise ValueError("give at least one public pool")
        return v

    @field_validator("private_pool")
    @classmethod
    def _priv(cls, p):
        try:
            n = ipaddress.ip_network(p, strict=True)
        except ValueError as e:
            raise ValueError(f"not a network: {p!r}") from e
        if n.version != 4:
            raise ValueError("private_pool is IPv4")
        return p


class AccessNode(Base):
    node: str
    subscribers: Optional[int] = Field(None, ge=0, description="subscribers behind this OLT/DSLAM/switch; unset = the rest split evenly")


class QinQPlan(Base):
    s_vlan_start: int = Field(1000, ge=2, le=4094, description="outer (service) VLAN of the first access node; one per node after that")
    c_vlan_start: int = Field(100, ge=2, le=4094, description="inner (customer) VLAN of the first subscriber on a node, counted up (c_vlan_mode: subscriber)")
    c_vlan_mode: Literal["subscriber", "service"] = Field("subscriber", description="subscriber: one inner VLAN per subscriber (per-subscriber isolation); "
                                                          "service: the inner VLAN names the service (internet, voice, TV) and is the same on every node")
    services: dict[str, int] = Field(default_factory=dict, description="c_vlan_mode: service: service name -> inner VLAN")


class Option82(Base):
    circuit_id: str = Field("{node}/{port}:{svlan}.{cvlan}", description="what the access node writes into DHCP option 82 sub-option 1; fields: node, port, svlan, cvlan, n")
    remote_id: str = Field("{node}", description="sub-option 2")


class Ipv6Plan(Base):
    pool: str = Field(description="the IPv6 block the ISP hands subscriber prefixes out of, e.g. 2001:db8:100::/40")
    pd_length: int = Field(56, ge=48, le=64, description="prefix length delegated to each subscriber router (DHCPv6-PD): /56 gives 256 networks, /60 gives 16, /64 gives one and cannot be subnetted")
    enabled_share: float = Field(1.0, gt=0, le=1, description="fraction of subscribers that get IPv6")
    wan: Literal["slaac", "dhcpv6", "none"] = Field("slaac", description="how the subscriber router gets its own WAN address: slaac (a /64 advertised on the link), "
                                                    "dhcpv6 (IA_NA), or none (unnumbered/link-local only)")
    wan_pool: Optional[str] = Field(None, description="block the per-subscriber WAN /64 links are taken from (needed for wan: slaac or dhcpv6 when the WAN address is global)")

    @field_validator("pool", "wan_pool")
    @classmethod
    def _v6(cls, v):
        if v is None:
            return v
        try:
            n = ipaddress.ip_network(v, strict=True)
        except ValueError as e:
            raise ValueError(f"not an IPv6 network (e.g. 2001:db8:100::/40): {v!r}") from e
        if n.version != 6:
            raise ValueError(f"IPv6 only: {v}")
        return v


class RadiusPlan(Base):
    servers: list[str] = Field(min_length=1, description="nodes that run RADIUS (AAA) for the BNG")
    coa: bool = Field(True, description="the BNG accepts RADIUS Change-of-Authorization / Disconnect-Message (speed changes and kicks without a re-login)")
    interim_update_s: int = Field(300, ge=30, le=86400, description="seconds between accounting interim updates per session")
    reconnect_window_s: int = Field(120, ge=1, le=3600, description="seconds over which every subscriber comes back after the BNG restarts (the login storm)")
    capacity_rps: Optional[float] = Field(None, gt=0, description="authentication requests per second one RADIUS server can take; unset = not checked")


class AccessPlan(Base):
    bng: str = Field(description="the broadband gateway node that terminates subscribers")
    subscribers: int = Field(ge=1)
    profiles: list[SubscriberProfile] = Field(min_length=1)
    access_nodes: list[AccessNode] = Field(default_factory=list)
    online: float = Field(1.0, gt=0, le=1, description="fraction of subscribers with a session up at once (always-on PPPoE routers: close to 1)")
    busy_hour_use: float = Field(0.1, gt=0, le=1, description="average busy-hour throughput as a fraction of the plan speed (5 to 15 percent is typical)")
    uplink_mbps: Optional[float] = Field(None, gt=0, description="BNG upstream capacity; unset = the sum of bandwidth_mbps on the BNG's links with role isp or uplink")
    max_sessions: Optional[int] = Field(None, ge=1, description="the BNG's PPPoE/IPoE session limit")
    cgnat: Optional[Cgnat] = None
    qinq: Optional[QinQPlan] = None
    option82: Optional[Option82] = None
    ipv6: Optional[Ipv6Plan] = None
    radius: Optional[RadiusPlan] = None


class Topology(Base):
    schema_version: Literal[1] = 1
    meta: Meta = Field(default_factory=Meta)
    vlans: list[Vlan] = Field(default_factory=list)
    nodes: list[Node]
    links: list[Link] = Field(default_factory=list)
    ha_groups: list[HaGroup] = Field(default_factory=list)
    intents: list[Intent] = Field(default_factory=list)
    scenarios: list[Scenario] = Field(default_factory=list)
    suppress: list[Suppress] = Field(default_factory=list, description="accepted findings that validate no longer reports")
    access: Optional[AccessPlan] = Field(None, description="subscriber plan for an ISP edge: profiles, BNG sessions, oversubscription, CGNAT, QinQ, option 82")


FORWARDING_ROLES = {"router", "firewall", "bng", "isp", "internet"}
ENDPOINT_ROLES = {"server", "host", "client", "cpe"}


def json_schema() -> dict:
    s = Topology.model_json_schema(by_alias=True)
    s["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    s["title"] = "topolab topology.yaml (schema_version 1)"
    return s
