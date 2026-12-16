"""draw.io, Graphviz DOT and EVE-NG exports."""
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from topolab.cli import main
from topolab.exporters import to_dot, to_drawio, to_eve, _layout
from topolab.loader import from_dict, load

EX = Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml"


def small():
    return from_dict({"meta": {"name": 'a&b <lab> "x"'},
                      "nodes": [{"name": "fw", "role": "firewall", "interfaces": [{"name": "wan", "addresses": ["10.0.0.1/24"]}, {"name": "lan", "addresses": ["10.1.0.1/24"]}]},
                                {"name": 'sw1', "role": "switch", "interfaces": [{"name": "p1", "mode": "access", "vlan": 1}, {"name": "p2", "mode": "access", "vlan": 1}]},
                                {"name": "pc", "role": "client", "gateway": "10.1.0.1", "interfaces": [{"name": "e", "addresses": ["10.1.0.10/24"]}]},
                                {"name": "isp", "role": "isp", "interfaces": [{"name": "d", "addresses": ["10.0.0.2/24"]}]}],
                      "links": [{"a": "isp:d", "b": "fw:wan"}, {"a": "fw:lan", "b": 'sw1:p1'}, {"a": "pc:e", "b": 'sw1:p2'}]})


def test_layout_puts_roles_in_tiers_and_gives_every_node_a_place():
    t = small()
    pos = _layout(t)
    assert set(pos) == {n.name for n in t.nodes}
    assert pos["isp"][1] < pos["fw"][1] < pos['sw1'][1] < pos["pc"][1]


def test_drawio_is_well_formed_with_one_cell_per_node_and_cable():
    t = small()
    root = ET.fromstring(to_drawio(t))
    cells = root.findall(".//mxCell")
    assert len([c for c in cells if c.get("vertex")]) == 4 and len([c for c in cells if c.get("edge")]) == 3
    ids = {c.get("id") for c in cells}
    assert all(c.get("source") in ids and c.get("target") in ids for c in cells if c.get("edge"))
    assert root.find("diagram").get("name") == 'a&b <lab> "x"'
    assert any("wan" in (c.get("value") or "") and "d" in (c.get("value") or "") for c in cells if c.get("edge"))


def test_dot_quotes_names_and_labels_ends():
    d = to_dot(small())
    assert d.startswith('graph "a&b <lab> \\"x\\"" {') and d.rstrip().endswith("}")
    assert 'taillabel="d", headlabel="wan"' in d
    assert d.count(" -- ") == 3 and "\\n" in d


def test_eve_lab_has_nodes_interfaces_and_one_network_per_cable():
    root = ET.fromstring(to_eve(small()))
    assert root.tag == "lab" and root.get("name") == 'a&b <lab> "x"'
    nodes = root.findall(".//node")
    assert len(nodes) == 4 and len(root.findall(".//network")) == 3
    by = {n.get("name"): n for n in nodes}
    assert by["fw"].get("template") == "asav" and by["pc"].get("type") == "vpcs" and by["isp"].get("template") == "vios"
    nets = {i.get("network_id") for n in nodes for i in n.findall("interface")}
    assert nets == {n.get("id") for n in root.findall(".//network")}
    # every cable network is used by exactly two interfaces
    uses = [i.get("network_id") for n in nodes for i in n.findall("interface")]
    assert all(uses.count(k) == 2 for k in nets)


def test_real_example_exports_parse():
    t = load(EX)
    ET.fromstring(to_drawio(t))
    ET.fromstring(to_eve(t))
    assert to_dot(t).count(" -- ") == len(t.links)


@pytest.mark.parametrize("fmt", ["drawio", "dot", "eve"])
def test_cli_export(fmt, tmp_path, capsys):
    out = tmp_path / f"x.{fmt}"
    assert main(["export", str(EX), fmt, "-o", str(out)]) == 0
    assert out.read_text().strip()
    assert main(["export", str(EX), fmt]) == 0
    assert capsys.readouterr().out.strip()
