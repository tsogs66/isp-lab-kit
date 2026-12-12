import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from topolab.checks import validate
from topolab.export import dump_containerlab, to_mermaid
from topolab.loader import TopologyError, from_dict, load
from topolab.model import json_schema
from topolab.net import Net

ROOT = Path(__file__).parent.parent
EXAMPLE = ROOT / "examples" / "isp-lab.topology.yaml"


def test_example_has_no_errors_or_warnings():
    diags = validate(load(EXAMPLE))
    assert [str(d) for d in diags if d.level != "info"] == []


def test_committed_schema_is_in_sync_with_the_model():
    committed = json.loads((ROOT / "schema" / "topology.schema.json").read_text())
    assert committed == json_schema(), "run: topolab schema -o schema/topology.schema.json"


def test_example_validates_against_the_json_schema():
    jsonschema.validate(yaml.safe_load(EXAMPLE.read_text()), json_schema())


@pytest.mark.parametrize("bad", [
    {"nodes": [{"name": "a", "role": "toaster"}]},
    {"nodes": [{"name": "a", "role": "switch", "interfaces": [{"name": "p", "mode": "access"}]}]},
    {"nodes": [{"name": "a", "role": "switch", "interfaces": [{"name": "p", "addresses": ["10.0.0.1"]}]}]},
    {"nodes": [{"name": "a", "role": "switch", "interfaces": [{"name": "p", "type": "lag"}]}]},
    {"nodes": [{"name": "a", "role": "switch", "typo": 1}]},
    {"nodes": [], "vlans": [{"id": 5000, "name": "x"}]},
    {"nodes": [{"name": "a", "role": "switch"}], "links": [{"a": "nocolon", "b": "x:y"}]},
])
def test_schema_errors_are_rejected(bad):
    with pytest.raises(TopologyError):
        from_dict(bad)


def test_clab_export_structure():
    text, notes = dump_containerlab(Net(load(EXAMPLE)))
    d = yaml.safe_load(text)
    assert d["name"] == "isp-lab"
    nodes, links = d["topology"]["nodes"], d["topology"]["links"]
    assert len(nodes) == 13 and len(links) == 21
    assert all(len(l["endpoints"]) == 2 for l in links)
    assert nodes["mt-bng"]["kind"] == "mikrotik_ros"
    assert any("stand-in" in n for n in notes) and any("mt-bng" in n for n in notes)
    sw_exec = nodes["sw-a"]["exec"]
    assert "ip link add isl0 type bond mode 802.3ad miimon 100" in sw_exec
    assert "ip link add br0 type bridge vlan_filtering 1 vlan_default_pvid 0" in sw_exec
    assert any(c.startswith("bridge vlan add dev eth1 vid 21 pvid untagged") for c in sw_exec)   # p1 access 21
    assert "ip addr add 10.99.0.11/24 dev br0.99" in sw_exec
    pf = nodes["pf-main"]["exec"]
    assert "ip link add link lagg0 name lagg0.21 type vlan id 21" in pf
    assert "ip addr add 10.21.0.2/29 dev lagg0.21" in pf
    ends = [e for l in links for e in l["endpoints"]]
    assert len(ends) == len(set(ends)), "an interface appears in two links"


def test_mermaid_mentions_every_node():
    text = to_mermaid(Net(load(EXAMPLE)))
    assert text.startswith("graph LR") and text.count("\n") >= 13 + 21
