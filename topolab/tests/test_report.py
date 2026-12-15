"""Markdown design report."""
import yaml

from conftest import build
from test_pathmetrics import sized
from topolab import design, report, stackplan
from topolab.cli import main
from topolab.loader import from_dict

EX = "examples/isp-lab.topology.yaml"


def sized_net():
    nodes, links = sized()
    return build(nodes, links, intents=[{"name": "app", "from": "h1", "to": "h2", "max_rtt_ms": 30}, {"name": "slow", "from": "h1", "to": "h2", "max_rtt_ms": 5}])


def test_report_has_every_section_and_the_measured_path():
    text = report.build(sized_net())
    for h in ("## Devices", "## Cables", "## Address plan", "## Routing", "## Intents", "## Single points of failure", "## Open problems"):
        assert h in text
    assert "| app | h1 -> h2 | OK |" in text and "24 ms RTT 1000 Mbit/s" in text
    assert "| slow | h1 -> h2 | BROKEN |" in text and "above the 5 ms limit" in text
    assert "10.9.0.2/24" in text and "OSPF areas 0" in text


def test_pipes_and_empty_tables_are_safe():
    assert report._cell("a|b") == "a\\|b" and report._cell(None) == "-"
    assert report._table(["x"], []) == ["_none_", ""]


def test_report_for_generated_lab_and_cli(tmp_path, capsys):
    ids = stackplan.resolve(["homelab"], None, [], [])
    topo_text, _ = design.build(ids)
    assert "## Devices" in report.build(build(**{k: v for k, v in yaml.safe_load(topo_text).items() if k in ("nodes", "links", "vlans", "intents")}))
    out = tmp_path / "r.md"
    assert main(["report", EX, "-o", str(out)]) == 0
    assert out.read_text().startswith("# isp-lab")
    assert main(["report", EX]) == 0 and "## Intents" in capsys.readouterr().out
