import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

from topolab import webapi
from topolab.loader import from_dict
from topolab.server import make_server

ROOT = Path(__file__).parent.parent
PAGE = ROOT / "src" / "topolab" / "web" / "labs.html"


def test_catalog_lists_labs_services_and_categories():
    c = webapi.labs_catalog()
    ids = {l["id"] for l in c["labs"]}
    assert {"homelab", "media", "ai", "cyberlab", "ultimate"} <= ids
    assert next(l for l in c["labs"] if l["id"] == "ai")["gpu"] is True
    assert next(l for l in c["labs"] if l["id"] == "homelab")["gpu"] is False
    assert len(c["services"]) >= 95 and {"ai", "media"} <= set(c["categories"])
    json.dumps(c)


def test_build_returns_plan_bom_and_three_valid_files():
    r = webapi.labs_build({"labs": ["media", "ai"], "add": ["kali"], "remove": ["vllm"], "cores": 32, "ram_gb": 256, "disk_gb": 8000})
    assert r["ok"] and "kali" in r["services"] and "vllm" not in r["services"] and r["fits_all"]
    assert r["plan"]["totals"]["guests"] >= 5 and r["bom"] and r["hardware"]
    assert yaml.safe_load(r["compose"])["services"]
    assert from_dict(yaml.safe_load(r["design"]))
    assert "Proxmox blueprint" in r["blueprint"]
    assert webapi.labs_build({"labs": ["ai"], "ram_gb": 16})["fits_all"] is False


def test_build_without_labs_uses_only_the_chosen_services():
    r = webapi.labs_build({"add": ["jellyfin", "kali"]})
    assert r["ok"] and r["services"] == ["jellyfin", "kali"]
    assert webapi.labs_build({})["ok"] is False


@pytest.mark.parametrize("req", [{"labs": ["nope"]}, {"labs": ["ai"], "add": ["nope"]}, {"labs": ["ai"], "remove": ["nope"]}, {"labs": [1, None], "add": [3]}])
def test_bad_input_is_an_error_not_a_crash(req):
    r = webapi.labs_build(req)
    assert r["ok"] is False and r["error"]


def test_numbers_are_clamped():
    r = webapi.labs_build({"labs": ["gaming"], "cores": "abc", "ram_gb": -5, "disk_gb": 10**12})
    assert r["ok"]


def test_page_builds_the_dom_safely_and_its_script_parses(tmp_path):
    html = PAGE.read_text()
    assert "innerHTML" not in html and "document.write" not in html and "eval(" not in html     # catalog text is never parsed as HTML
    js = re.search(r"<script>(.*)</script>", html, re.S).group(1)
    if shutil.which("node"):
        f = tmp_path / "labs.js"
        f.write_text(js)
        out = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr


@pytest.fixture
def srv():
    s = make_server("127.0.0.1", 0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()
    s.server_close()


def call(url, body=None, headers=None, raw=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h)) as x:
            return x.status, x.read(), dict(x.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_server_serves_the_labs_page_and_api(srv):
    code, body, hdr = call(srv + "/labs")
    assert code == 200 and b"topolab labs" in body and "text/html" in hdr["Content-Type"] and "default-src 'self'" in hdr["Content-Security-Policy"]
    code, body, _ = call(srv + "/api/labs/catalog")
    assert code == 200 and json.loads(body)["ok"]
    code, body, _ = call(srv + "/api/labs/build", {"labs": ["homelab"]})
    assert code == 200 and json.loads(body)["ok"]
    code, body, _ = call(srv + "/api/labs/build", {"labs": ["zzz"]})
    assert code == 200 and json.loads(body)["ok"] is False
    assert call(srv + "/api/labs/build", raw=b"[1,2]")[0] == 400
    assert call(srv + "/api/labs/build", raw=b"{nope")[0] == 400
    assert call(srv + "/api/labs/build", {"labs": ["ai"]}, headers={"Host": "evil.example"})[0] == 403


def test_main_page_links_to_labs(srv):
    assert b'href="/labs"' in call(srv + "/")[1]


def test_labs_page_can_hand_the_topology_to_the_simulator(tmp_path):
    labs = PAGE.read_text()
    index = (ROOT / "src" / "topolab" / "web" / "index.html").read_text()
    assert 'id="oSim"' in labs and "topolab.handoff" in labs and "/#from-labs" in labs
    assert "topolab.handoff" in index and "#from-labs" in index and "removeItem('topolab.handoff')" in index   # one-shot
    assert 'id="dScript"' in labs
    assert "a.btn{" in index          # header links share the button look (default link blue was unreadable on the dark bar)


def test_build_includes_host_prep_script_and_page_has_selection_io():
    r = webapi.labs_build({"labs": ["homelab"], "ram_gb": 64, "cores": 16})
    assert r["host_script"].startswith("#!/bin/sh") and "zfs_arc_max" in r["host_script"]
    page = PAGE.read_text()
    for needle in ('id="dHost"', 'id="selSave"', 'id="selFile"'):
        assert needle in page
    assert "innerHTML" not in page
