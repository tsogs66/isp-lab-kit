"""EVE-NG and draw.io importers (skeleton from a lab or a diagram), including round trips of our own exports."""
import base64
import urllib.parse
import zlib
from pathlib import Path

import pytest

from topolab.checks import validate
from topolab.cli import main
from topolab.exporters import to_drawio, to_eve
from topolab.importers import from_drawio, from_eve
from topolab.loader import from_dict, load

# A skeleton has no addresses or VLAN settings yet, so a switch port facing an unconfigured router or host port is reported: that is the to-do list.
SKELETON_ERRORS = {"L2-UNTAGGED-DROPPED"}
EX = Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml"


def small():
    return from_dict({"meta": {"name": "rt"},
                      "nodes": [{"name": "fw", "role": "firewall", "interfaces": [{"name": "wan", "addresses": ["10.0.0.1/24"]}, {"name": "lan", "addresses": ["10.1.0.1/24"]}]},
                                {"name": "sw1", "role": "switch", "interfaces": [{"name": "p1", "mode": "access", "vlan": 1}, {"name": "p2", "mode": "access", "vlan": 1}]},
                                {"name": "pc", "role": "client", "gateway": "10.1.0.1", "interfaces": [{"name": "e", "addresses": ["10.1.0.10/24"]}]},
                                {"name": "isp", "role": "isp", "interfaces": [{"name": "d", "addresses": ["10.0.0.2/24"]}]}],
                      "links": [{"a": "isp:d", "b": "fw:wan"}, {"a": "fw:lan", "b": "sw1:p1"}, {"a": "pc:e", "b": "sw1:p2"}]})


def shape(topo):
    names = sorted(n.name for n in topo.nodes)
    links = sorted(tuple(sorted(l.a.split(":")[0] + ">" + l.b.split(":")[0] for _ in [0])) for l in topo.links)
    return names, links, len(topo.links)


def test_eve_round_trip_keeps_nodes_roles_and_cables():
    t = small()
    r = from_eve(to_eve(t))
    back = from_dict(r.topology)
    assert sorted(n.name for n in back.nodes) == sorted(n.name for n in t.nodes) and len(back.links) == len(t.links)
    roles = {n.name: n.role for n in back.nodes}
    assert roles["fw"] == "firewall" and roles["sw1"] == "switch" and roles["pc"] == "client" and roles["isp"] == "router"
    ends = {frozenset((l.a, l.b)) for l in back.links}
    assert frozenset(("fw:wan", "isp:d")) in ends and frozenset(("fw:lan", "sw1:p1")) in ends
    assert {d.code for d in validate(back) if d.level == "error"} <= SKELETON_ERRORS


def test_drawio_round_trip_keeps_nodes_roles_and_interface_names():
    t = small()
    r = from_drawio(to_drawio(t))
    back = from_dict(r.topology)
    assert sorted(n.name for n in back.nodes) == sorted(n.name for n in t.nodes)
    roles = {n.name: n.role for n in back.nodes}
    assert roles["fw"] == "firewall" and roles["sw1"] == "switch" and roles["isp"] == "isp"
    ends = {frozenset((l.a, l.b)) for l in back.links}
    assert ends == {frozenset((l.a, l.b)) for l in t.links}
    assert {d.code for d in validate(back) if d.level == "error"} <= SKELETON_ERRORS


def test_real_example_round_trips_through_both_formats():
    t = load(EX)
    for conv, rd in ((to_eve, from_eve), (to_drawio, from_drawio)):
        back = from_dict(rd(conv(t)).topology)
        assert len(back.nodes) == len(t.nodes) and len(back.links) == len(t.links)


EVE_MULTI = """<?xml version="1.0"?><lab name="m"><topology><nodes>
<node id="1" name="R1" type="qemu" template="vios"><interface id="0" name="e0/0" type="ethernet" network_id="1"/><interface id="1" name="e0/1" type="serial" network_id="1"/></node>
<node id="2" name="R2" type="qemu" template="vios"><interface id="0" name="e0/0" type="ethernet" network_id="1"/></node>
<node id="3" name="R3" type="qemu" template="vios"><interface id="0" name="e0/0" type="ethernet" network_id="1"/></node>
<node id="4" name="C" type="qemu" template="linux"><interface id="0" name="eth0" type="ethernet" network_id="2"/></node>
</nodes><networks><network id="1" type="bridge" name="LAN"/><network id="2" type="pnet0" name="Internet"/></networks></topology></lab>"""


def test_eve_shared_network_becomes_a_switch_and_cloud_an_internet_node():
    r = from_eve(EVE_MULTI)
    back = from_dict(r.topology)
    roles = {n.name: n.role for n in back.nodes}
    assert roles["LAN"] == "switch" and roles["Internet"] == "internet" and roles["C"] == "server"
    assert len(back.links) == 4
    assert any("serial" in n for n in r.notes) and any("switch" in n for n in r.notes)


def test_xml_with_a_dtd_is_refused():
    bad = '<?xml version="1.0"?><!DOCTYPE lab [<!ENTITY x "y">]><lab name="a"><topology><nodes/></topology></lab>'
    with pytest.raises(ValueError, match="DTD"):
        from_eve(bad)
    with pytest.raises(ValueError, match="DTD"):
        from_drawio(bad)


@pytest.mark.parametrize("bad", ["not xml at all", "<other/>", "<lab name='x'><topology><nodes/></topology></lab>"])
def test_bad_eve_files(bad):
    with pytest.raises(ValueError):
        from_eve(bad)


def _compress(xml: str) -> str:
    c = zlib.compressobj(wbits=-15)
    return base64.b64encode(c.compress(urllib.parse.quote(xml, safe="").encode()) + c.flush()).decode()


def test_compressed_drawio_and_html_labels_and_unlabelled_edges():
    model = ('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
             '<mxCell id="a" value="&lt;b&gt;core-sw&lt;/b&gt;&lt;br&gt;switch" vertex="1" parent="1"/>'
             '<mxCell id="b" value="pc1" vertex="1" parent="1"/>'
             '<mxCell id="e1" edge="1" source="a" target="b" parent="1"/>'
             '<mxCell id="e2" edge="1" source="a" parent="1"/></root></mxGraphModel>')
    f = '<mxfile><diagram name="office">' + _compress(model) + "</diagram></mxfile>"
    r = from_drawio(f)
    back = from_dict(r.topology)
    roles = {n.name: n.role for n in back.nodes}
    assert roles == {"core-sw": "switch", "pc1": "client"} and len(back.links) == 1 and back.meta.name == "office"
    assert any("not attached" in n for n in r.notes) and any("guessed" in n for n in r.notes)


def test_empty_drawio_is_an_error():
    with pytest.raises(ValueError):
        from_drawio("<mxfile><diagram name='x'><mxGraphModel><root><mxCell id='0'/></root></mxGraphModel></diagram></mxfile>")


@pytest.mark.parametrize("cmd,conv", [("import-eve", to_eve), ("import-drawio", to_drawio)])
def test_cli_import(cmd, conv, tmp_path, capsys):
    src = tmp_path / "in.xml"
    src.write_text(conv(small()))
    out = tmp_path / "topology.yaml"
    assert main([cmd, str(src), "-o", str(out)]) == 0
    assert len(load(out).nodes) == 4
    assert main([cmd, str(tmp_path / "missing.xml")]) == 2
