"""Web UI / report batch: contents list, section filter, HTML report, accepted findings, redundancy, finding help and areas, hop explanations, /api/checks."""
import json
import threading
import urllib.request
from pathlib import Path

import yaml

from topolab import webapi
from topolab.cli import main
from topolab.loader import from_dict
from topolab.net import Net
from topolab.report import build, section_names, to_html
from topolab.server import make_server

EXAMPLE = (Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml").read_text()


def net_of(text=EXAMPLE):
    return Net(from_dict(yaml.safe_load(text)))


def test_report_has_a_contents_list_that_links_to_every_section():
    md = build(net_of())
    assert "## Contents" in md
    for h in section_names(net_of()):
        if h != "Contents":
            assert f"[{h}](#" in md


def test_report_toc_can_be_turned_off():
    assert "## Contents" not in build(net_of(), toc=False)


def test_report_sections_filter_keeps_only_the_named_ones():
    md = build(net_of(), ["routing"], toc=False)
    assert "## Routing" in md and "## Devices" not in md and "## Address plan" not in md


def test_report_lists_redundancy_and_routing_tables():
    md = build(net_of())
    assert "## Redundancy" in md and "Routing tables (as computed" in md


def test_report_lists_accepted_findings():
    d = yaml.safe_load(EXAMPLE)
    d["suppress"] = [{"code": "STP-ROOT", "reason": "known root bridge"}]
    md = build(net_of(yaml.safe_dump(d)))
    assert "## Accepted findings" in md and "known root bridge" in md


def test_html_report_is_self_contained_and_escaped():
    d = yaml.safe_load(EXAMPLE)
    d["meta"]["name"] = "lab <b>x</b>"
    page = to_html(build(net_of(yaml.safe_dump(d))))
    assert page.startswith("<!DOCTYPE html>") and "<table>" in page and "<script" not in page
    assert "lab <b>x</b>" not in page and "lab &lt;b&gt;x&lt;/b&gt;" in page


def test_cli_report_options(tmp_path, capsys):
    f = tmp_path / "t.yaml"
    f.write_text(EXAMPLE)
    assert main(["report", str(f), "--list-sections"]) == 0
    assert "Devices" in capsys.readouterr().out
    assert main(["report", str(f), "--section", "nonsense"]) == 2
    out = tmp_path / "r.html"
    assert main(["report", str(f), "--format", "html", "--section", "devices", "-o", str(out)]) == 0
    assert "<h2" in out.read_text()


def test_analyze_adds_help_area_and_accepted_findings():
    d = webapi.analyze(EXAMPLE)
    assert all("area" in x and "help" in x for x in d["diagnostics"])
    assert any(x["help"] for x in d["diagnostics"])
    assert d["suppressed"] == [] and isinstance(d["by_area"], dict)
    y = yaml.safe_load(EXAMPLE)
    y["suppress"] = [{"code": "STP-ROOT", "reason": "ok"}]
    assert webapi.analyze(yaml.safe_dump(y))["suppressed"][0]["code"] == "STP-ROOT"


def test_intents_carry_a_per_hop_explanation():
    d = webapi.analyze(EXAMPLE)
    it = next(i for i in d["intents"] if i["reachable"] and len(i["path"]) > 1)
    assert it["explain"] and "via" in it["explain"][0]


def test_report_html_export_and_checks_endpoint():
    assert webapi.export(EXAMPLE, "report-html")["text"].startswith("<!DOCTYPE html>")
    srv = make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        r = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/checks"))
        assert any(c["code"] == "BGP-MAXPREFIX-HIT" for c in r["checks"])
    finally:
        srv.shutdown()
