"""Device templates for the guided "add equipment" flow.

A template says what kind of thing is being plugged in (role, how it attaches, how it gets an address) and what is
*usually* wanted from it, so the planner and the UI can offer sensible defaults. They are starting points: the user
always chooses where it goes and what it may reach.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass(frozen=True)
class DeviceTemplate:
    id: str
    label: str
    category: str            # endpoint | server | network
    role: str                # topology role of the new node
    attach: str              # access: one untagged VLAN | trunk: tagged VLANs (AP, switch)
    addressing: str          # dhcp | static
    media: str = "rj45"
    speed: int = 1000
    vlan_hints: tuple = ()   # words matched against VLAN names to pre-select a network
    reach: tuple = ()        # suggested "can reach" targets: "internet" or a node role
    deny: tuple = ()         # suggested "must not reach" targets
    services: tuple = ()     # (name, port, proto) the device offers
    notes: str = ""

    def as_dict(self):
        d = asdict(self)
        d["vlan_hints"], d["reach"], d["deny"] = list(self.vlan_hints), list(self.reach), list(self.deny)
        d["services"] = [{"name": n, "port": p, "proto": pr} for n, p, pr in self.services]
        return d


TEMPLATES = {t.id: t for t in [
    DeviceTemplate("pc", "PC / desktop", "endpoint", "client", "access", "dhcp",
                   vlan_hints=("lan", "office", "user"), reach=("internet",)),
    DeviceTemplate("laptop", "Laptop (wired dock)", "endpoint", "client", "access", "dhcp",
                   vlan_hints=("lan", "office", "user"), reach=("internet",)),
    DeviceTemplate("ip-camera", "IP camera", "endpoint", "host", "access", "dhcp",
                   vlan_hints=("cctv", "camera", "security"), deny=("internet",),
                   notes="Cameras should not reach the internet; keep them in their own VLAN and let only the recorder reach them."),
    DeviceTemplate("printer", "Network printer", "endpoint", "host", "access", "static",
                   vlan_hints=("lan", "office", "printer"), services=(("ipp", 631, "tcp"), ("jetdirect", 9100, "tcp"))),
    DeviceTemplate("iot", "IoT sensor / smart device", "endpoint", "host", "access", "dhcp",
                   vlan_hints=("iot", "automation"), deny=("internet",)),
    DeviceTemplate("voip-phone", "VoIP phone", "endpoint", "host", "access", "dhcp",
                   vlan_hints=("voice", "voip", "phone"), reach=("server",)),
    DeviceTemplate("nas", "NAS / file server", "server", "server", "access", "static",
                   vlan_hints=("service", "server", "lan"), services=(("smb", 445, "tcp"), ("https", 443, "tcp"))),
    DeviceTemplate("server", "Server", "server", "server", "access", "static",
                   vlan_hints=("service", "server"), services=(("ssh", 22, "tcp"),)),
    DeviceTemplate("access-point", "Wi-Fi access point", "network", "switch", "trunk", "static",
                   vlan_hints=("mgmt", "management"), notes="Trunk uplink: management VLAN plus one VLAN per SSID you map to it."),
    DeviceTemplate("managed-switch", "Managed switch (downstream)", "network", "switch", "trunk", "static", media="sfp+", speed=10000,
                   vlan_hints=("mgmt", "management"), notes="Uplink trunk carrying the VLANs you want on the new switch; add its downstream devices afterwards."),
]}


def get(tid: str) -> DeviceTemplate:
    try:
        return TEMPLATES[tid]
    except KeyError:
        raise KeyError(f"unknown device template {tid!r}; choose one of: {', '.join(TEMPLATES)}") from None


def listing() -> list[dict]:
    return [t.as_dict() for t in TEMPLATES.values()]
