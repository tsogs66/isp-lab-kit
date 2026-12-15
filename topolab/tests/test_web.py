import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from topolab import webapi
from topolab.server import make_server

ROOT = Path(__file__).parent.parent
EXAMPLE = (ROOT / "examples" / "isp-lab.topology.yaml").read_text()


def test_bundled_example_matches_examples_dir():
    assert (ROOT / "src" / "topolab" / "data" / "isp-lab.topology.yaml").read_text() == EXAMPLE


def test_analyze_example():
    d = webapi.analyze(EXAMPLE)
    assert d["ok"] and len(d["nodes"]) == 13 and len(d["links"]) == 21
    assert not [x for x in d["diagnostics"] if x["level"] == "error"]
    assert all(i["ok"] for i in d["intents"]) and all(s["passed"] for s in d["scenarios"])
    assert "node:mt-bng" in d["blast"]["spofs"]
    assert d["stp"]["roots"] == ["sw-a"]


def test_failures_change_intents_and_mark_elements_dead():
    d = webapi.analyze(EXAMPLE, ["node:mt-bng", "link:C25", "node:ghost"])
    assert d["failed"] == {"nodes": ["mt-bng"], "links": ["C25"]}
    assert next(n for n in d["nodes"] if n["name"] == "mt-bng")["alive"] is False
    assert next(l for l in d["links"] if l["id"] == "C25")["alive"] is False
    broken = {i["name"] for i in d["intents"] if not i["ok"]}
    assert "cpe-internet" in broken and "services-internet" in broken


def test_node_severity_comes_from_diagnostics():
    bad = EXAMPLE.replace("native: 22, allowed: [23]", "native: 99, allowed: [23]")
    d = webapi.analyze(bad)
    assert next(n for n in d["nodes"] if n["name"] == "olt")["severity"] == "error"


@pytest.mark.parametrize("text", ["nodes: [", "nodes: 5", "- a\n- b", "nodes: [{name: a, role: toaster}]", ""])
def test_bad_input_is_reported_not_raised(text):
    d = webapi.analyze(text)
    assert d["ok"] is False and d["error"]


def test_export_formats():
    assert webapi.export(EXAMPLE, "containerlab")["text"].startswith("name: isp-lab")
    assert webapi.export(EXAMPLE, "mermaid")["text"].startswith("graph LR")
    assert webapi.export(EXAMPLE, "nope")["ok"] is False


@pytest.fixture
def srv():
    s = make_server("127.0.0.1", 0)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()
    s.server_close()


def req(url, body=None, headers=None, raw=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(r) as x:
            return x.status, x.read(), dict(x.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_server_serves_ui_and_api(srv):
    code, body, hdr = req(srv + "/")
    assert code == 200 and b"topolab" in body and "text/html" in hdr["Content-Type"]
    assert "default-src 'self'" in hdr["Content-Security-Policy"]
    assert b"http://" not in body.replace(b"http://www.w3.org", b"") and b"https://" not in body    # no external resources
    code, body, _ = req(srv + "/api/initial")
    assert json.loads(body)["yaml"].startswith("# yaml-language-server")
    code, body, _ = req(srv + "/api/analyze", {"yaml": EXAMPLE, "fail": ["node:pf-main"]})
    d = json.loads(body)
    assert code == 200 and d["ok"] and all(i["ok"] for i in d["intents"])        # pf-backup takes over
    code, body, _ = req(srv + "/api/config", {"yaml": EXAMPLE, "node": "mt-bng"})
    c = json.loads(body)
    assert code == 200 and c["ok"] and c["vendor"] == "routeros" and "/ip address add" in c["text"]


def test_server_rejects_bad_requests(srv):
    assert req(srv + "/api/analyze", raw=b"not json")[0] == 400
    assert req(srv + "/api/analyze", {"yaml": 5})[0] == 400
    assert req(srv + "/api/analyze", {"nope": 1})[0] == 400
    assert req(srv + "/api/other", {"yaml": ""})[0] == 404
    assert req(srv + "/nothing")[0] == 404
    assert req(srv + "/api/analyze", raw=b"{}", headers={"Content-Type": "text/plain"})[0] == 415
    try:      # rejected early: the client may see 413 or a reset while still uploading; both mean "refused"
        assert req(srv + "/api/analyze", raw=b"x" * (2 * 1024 * 1024 + 1))[0] == 413
    except urllib.error.URLError:
        pass


def test_server_blocks_foreign_host_header(srv):
    code, _, _ = req(srv + "/", headers={"Host": "evil.example.com"})
    assert code == 403
    code, _, _ = req(srv + "/api/analyze", {"yaml": EXAMPLE}, headers={"Host": "evil.example.com:8080"})
    assert code == 403
    assert req(srv + "/", headers={"Host": "localhost:9999"})[0] == 200


def test_server_never_returns_a_traceback(srv, monkeypatch):
    monkeypatch.setattr(webapi, "analyze", lambda *a, **k: 1 / 0)
    code, body, _ = req(srv + "/api/analyze", {"yaml": EXAMPLE})
    d = json.loads(body)
    assert code == 200 and d["ok"] is False and "Traceback" not in d["error"]


def test_index_has_office_view_and_stays_offline():
    from topolab.server import _asset
    html = _asset("web/index.html").decode()
    assert "NETWORK OFFICE" in html and "startOffice" in html and 'id="bV"' in html
    assert "zoomAt" in html and "buildRoutes" in html and "SIMULATED" in html and "TEAM DATA" in html and "drawDoors" in html
    assert "startCity" in html and "id=\"bC\"" in html and "CHECKPOINT" in html
    assert "NEW HIRE!" in html and "roomLayout" in html and "HELP! OFFLINE" in html
    import re
    assert not re.search(r'(src|href)="https?://', html)          # still no external resources


def test_analyze_intents_carry_proto_and_port():
    from topolab import webapi
    from pathlib import Path
    t = (Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml").read_text()
    r = webapi.analyze(t)
    assert r["intents"] and all("proto" in i and "port" in i for i in r["intents"])


def test_analyze_returns_routing_tables_and_bgp_sessions():
    from pathlib import Path
    f = Path(__file__).parent.parent / "examples" / "bgp-multihome.topology.yaml"
    d = webapi.analyze(f.read_text())
    r = d["routes"]["site-gw"]
    assert any(x["code"] == "B" and x["prefix"] == "10.200.0.0/24" and x["via"] == "10.0.1.1" for x in r["routes"])
    assert {p["state"] for p in r["bgp"]["peers"]} == {"Established"}
    assert "pc" not in d["routes"]                                     # only forwarding nodes
    down = webapi.analyze(f.read_text(), ["node:isp-a"])["routes"]["site-gw"]
    assert [p["state"] for p in down["bgp"]["peers"]] == ["Idle", "Established"]
    assert any(x["code"] == "B" and x["via"] == "10.0.2.1" for x in down["routes"])


def test_analyze_intents_carry_latency_and_bottleneck_when_links_have_figures():
    import yaml
    from test_ecmp import diamond
    from test_pathmetrics import sized
    nodes, links = sized()
    d = {"nodes": nodes, "links": links, "intents": [{"name": "app", "from": "h1", "to": "h2"}]}
    r = webapi.analyze(yaml.safe_dump(d))
    m = r["intents"][0]["metrics"]
    assert m["rtt_ms"] in (24, 84) and m["bottleneck_mbps"] in (1000, 100)
    nodes, links = diamond()
    r = webapi.analyze(yaml.safe_dump({"nodes": nodes, "links": links, "intents": [{"name": "app", "from": "h1", "to": "h2"}]}))
    assert r["intents"][0]["metrics"] is None            # no link has a figure: nothing to show


def test_export_report_and_unknown_format():
    from pathlib import Path
    text = (Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml").read_text()
    r = webapi.export(text, "report")
    assert r["ok"] and r["text"].startswith("# isp-lab") and "## Single points of failure" in r["text"]
    assert not webapi.export(text, "nope")["ok"]
