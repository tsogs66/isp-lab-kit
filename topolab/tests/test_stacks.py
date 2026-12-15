import json

from topolab import stacks
from topolab.cli import main


def test_every_service_is_well_formed():
    assert len(stacks.SERVICES) >= 40
    for s in stacks.SERVICES.values():
        assert s.kind in stacks.KINDS and s.category in stacks.CATEGORIES
        assert s.cores >= 1 and s.ram_mb >= 64 and s.disk_gb >= 1
        for _, port, proto in s.ports:
            assert 1 <= port <= 65535 and proto in ("tcp", "udp")


def test_the_requested_areas_are_covered():
    ids = set(stacks.SERVICES)
    assert {"truenas", "omv", "samba", "pbs"} <= ids                       # NAS and backup
    assert {"wireguard", "tailscale", "cloudflared", "guacamole", "npm"} <= ids   # remote access
    assert {"librenms", "prometheus", "grafana", "ntopng", "netbox"} <= ids
    kinds = {s.kind for s in stacks.SERVICES.values()}
    assert kinds == {"lxc", "vm", "docker"}


def test_unknown_service_is_a_clear_error():
    try:
        stacks.get("nope")
    except KeyError as e:
        assert "topolab stack list" in e.args[0]
    else:
        raise AssertionError


def test_toolbox_has_the_common_tools_without_duplicates():
    pk = stacks.toolbox_packages()
    assert len(pk) == len(set(pk))
    for want in ("tcpdump", "nmap", "mtr-tiny", "iperf3", "tshark", "wireguard-tools", "snmp", "dnsutils", "conntrack"):
        assert want in pk
    sc = stacks.toolbox_script()
    assert sc.startswith("#!/bin/sh") and "tcpdump" in sc and "skipped" in sc


def test_cli_list_show_toolbox(capsys):
    assert main(["stack", "list"]) == 0
    out = capsys.readouterr().out
    assert "TrueNAS SCALE" in out and "WireGuard" in out
    assert main(["stack", "list", "--category", "nas", "--kind", "vm"]) == 0
    out = capsys.readouterr().out
    assert "truenas" in out and "samba" not in out
    assert main(["stack", "show", "truenas"]) == 0
    assert "445" in capsys.readouterr().out
    assert main(["stack", "show", "truenas", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == "truenas"
    assert main(["stack", "show", "zzz"]) == 2
    assert main(["stack", "toolbox"]) == 0 and "tcpdump" in capsys.readouterr().out
    assert main(["stack", "toolbox", "--script"]) == 0 and "apt-get" in capsys.readouterr().out
