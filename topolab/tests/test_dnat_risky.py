"""Publishing admin, storage and database ports to the internet is flagged; a VPN port or a web port is not."""
from test_port_forward import topo
from topolab.checks import validate
from topolab.loader import from_dict


def codes(port, proto="tcp"):
    pf = {"iface": "wan", "port": port, "proto": proto, "to": "10.0.0.10"}
    return [x for x in validate(from_dict(topo(pf))) if x.code == "DNAT-RISKY-PORT"]


def test_admin_and_storage_ports_warn():
    for port, word in ((22, "SSH"), (445, "SMB"), (3389, "Remote Desktop"), (8006, "Proxmox"), (2049, "NFS"), (5432, "PostgreSQL")):
        d = codes(port)
        assert len(d) == 1 and d[0].level == "warning" and word in d[0].message and "VPN" in d[0].message, port


def test_web_and_vpn_ports_do_not_warn():
    assert codes(443) == [] and codes(80) == []
    assert codes(51820, "udp") == []        # a WireGuard endpoint is the recommended way in


def test_protocol_matters():
    assert codes(445, "udp") == []
