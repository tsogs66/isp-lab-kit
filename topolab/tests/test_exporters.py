import csv
import io
import json

import pytest
import yaml

from topolab.cli import main
from topolab.exporters import to_cml, to_csv, to_netbox
from topolab.importers import from_cml, from_netbox
from topolab.loader import from_dict, load

EXAMPLES = ["isp-lab", "ospf-areas", "bgp-multihome", "zone-firewall"]


def _addrs(t):
    return sorted((n.name, a) for n in t.nodes for i in n.interfaces for a in i.addresses)


@pytest.mark.parametrize("name", EXAMPLES)
def test_netbox_round_trip(name):
    t = load(f"examples/{name}.topology.yaml")
    b = to_netbox(t)
    back = from_dict(from_netbox(b["devices"], b["interfaces"], b["cables"], b["ip_addresses"], b["vlans"]).topology)
    assert {n.name for n in back.nodes} == {n.name for n in t.nodes}
    assert len(back.links) == len(t.links)
    assert _addrs(back) == _addrs(t)
    assert {v.id for v in back.vlans} == {v.id for v in t.vlans}


def test_netbox_keeps_switchports_and_lags():
    t = load("examples/isp-lab.topology.yaml")
    b = to_netbox(t)
    back = from_dict(from_netbox(b["devices"], b["interfaces"], b["cables"], b["ip_addresses"]).topology)
    want = {(n.name, i.name): (i.mode, i.vlan, i.lag) for n in t.nodes for i in n.interfaces if i.mode in ("access", "trunk") or i.lag}
    got = {(n.name, i.name): (i.mode, i.vlan, i.lag) for n in back.nodes for i in n.interfaces}
    for k, v in want.items():
        assert got[k][0] == v[0] and got[k][1] == v[1] and got[k][2] == v[2], k


@pytest.mark.parametrize("name", EXAMPLES)
def test_cml_round_trip(name):
    t = load(f"examples/{name}.topology.yaml")
    doc = yaml.safe_load(to_cml(t))
    assert len(doc["nodes"]) == len(t.nodes)
    back = from_dict(from_cml(to_cml(t)).topology)
    assert {n.name for n in back.nodes} == {n.name for n in t.nodes}
    assert len(back.links) == len(t.links)
    # IPv4 addresses survive; IPv6 ones are not written to the IOS-style config
    v4 = lambda tt: sorted((n, a) for n, a in _addrs(tt) if "." in a)
    assert v4(back) == v4(t)


def test_cml_roles_and_static_routes():
    t = load("examples/ospf-areas.topology.yaml")
    back = from_dict(from_cml(to_cml(t)).topology)
    assert {n.name: n.role for n in back.nodes if n.role == "router"}
    assert sorted(r.prefix for n in t.nodes for r in n.routes if r.via and "." in r.prefix) == sorted(r.prefix for n in back.nodes for r in n.routes)


def _rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def test_csv_tables():
    t = load("examples/isp-lab.topology.yaml")
    ip = _rows(to_csv(t, "csv-ip"))
    assert any(r["kind"] == "vip" for r in ip) and any(r["vlan"] for r in ip)
    assert {r["node"] for r in ip} <= {n.name for n in t.nodes}
    assert len(_rows(to_csv(t, "csv-cables"))) == len(t.links)
    assert len(_rows(to_csv(t, "csv-vlans"))) == len(t.vlans)
    inv = _rows(to_csv(t, "csv-inventory"))
    assert len(inv) == len(t.nodes) and all(int(r["linked"]) <= int(r["interfaces"]) for r in inv)


def test_csv_unknown_format():
    with pytest.raises(ValueError):
        to_csv(load("examples/isp-lab.topology.yaml"), "csv-nope")


def test_cli_exports_and_bundle_import(tmp_path, capsys):
    f = "examples/ospf-areas.topology.yaml"
    for fmt in ("cml", "netbox", "csv-ip", "csv-vlans", "csv-cables", "csv-inventory"):
        out = tmp_path / fmt
        assert main(["export", f, fmt, "-o", str(out)]) == 0 and out.read_text()
    b = tmp_path / "netbox"
    assert json.loads(b.read_text())["devices"]
    o = tmp_path / "back.yaml"
    assert main(["import-netbox", "--bundle", str(b), "-o", str(o)]) == 0
    assert len(load(str(o)).nodes) == len(load(f).nodes)
    assert main(["import-netbox"]) == 2
