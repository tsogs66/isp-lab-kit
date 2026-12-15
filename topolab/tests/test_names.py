import ipaddress
import re

import pytest

from conftest import build
from topolab import names
from topolab.cli import main
from topolab.loader import load

EX = "examples/isp-lab.topology.yaml"


def small():
    return build(nodes=[
        {"name": "Web_1", "role": "server", "interfaces": [{"name": "eth0", "addresses": ["10.0.0.10/24", "fd00::10/64"]}]},
        {"name": "web-1", "role": "server", "interfaces": [{"name": "eth0", "addresses": ["10.0.0.11/24"]}]},
        {"name": "fw", "role": "firewall", "interfaces": [{"name": "lan", "addresses": ["10.0.0.1/24"], "vips": ["10.0.0.2"]}]},
        {"name": "empty", "role": "server", "interfaces": [{"name": "eth0"}]},
    ], links=[]).t


def test_labels_are_valid_unique_and_cover_every_address():
    rec = names.records(small())
    labels = [n for n, _ in rec]
    assert len(labels) == len(set(labels))
    assert all(re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", n) for n in labels)
    d = dict(rec)
    assert d["web-1"] == "10.0.0.10"                 # bare name: first IPv4 of the first node that claims it
    assert d["fw"] == "10.0.0.1" and d["fw-lan-vip"] == "10.0.0.2"   # a node's bare name is never its shared VIP
    assert "fd00::10" in d.values() and "empty" not in d
    assert "web-1-2" in d                           # the second node whose name sanitises to web-1 gets a suffix


def test_real_example_covers_every_address():
    topo = load(EX)
    rec = names.records(topo)
    ips = {ip for _, ip in rec}
    for n in topo.nodes:
        for i in n.interfaces:
            for a in i.addresses:
                assert str(ipaddress.ip_interface(a).ip) in ips
        for s in n.svis:
            for a in s.addresses:
                assert str(ipaddress.ip_interface(a).ip) in ips
    assert {"pf-main", "pf-main-lan1-vip", "sw-a-vlan99"} <= {n for n, _ in rec}


def test_formats():
    t = small()
    z = names.render(t, "zone", "Lab.Test.")
    assert "$ORIGIN lab.test." in z and "web-1 IN A 10.0.0.10" in z and "IN AAAA fd00::10" in z
    h = names.render(t, "hosts")
    assert "10.0.0.1\tfw.lab.test\tfw" in h
    u = names.render(t, "unbound")
    assert 'local-data: "fw.lab.test. IN A 10.0.0.1"' in u and 'local-data-ptr: "10.0.0.1 fw.lab.test"' in u
    assert 'local-data: "web-1-eth0.lab.test. IN AAAA' not in u        # the AAAA is the second address: name differs
    d = names.render(t, "dnsmasq", "corp.example")
    assert "host-record=fw.corp.example,fw,10.0.0.1" in d and "domain=corp.example" in d
    with pytest.raises(ValueError):
        names.render(t, "bind")


def test_cli_export(tmp_path, capsys):
    assert main(["export", EX, "hosts", "--domain", "isp.test"]) == 0
    assert "pf-main.isp.test" in capsys.readouterr().out
    out = tmp_path / "z"
    assert main(["export", EX, "zone", "-o", str(out)]) == 0 and "$TTL" in out.read_text()
    assert main(["export", EX, "mermaid"]) == 0
