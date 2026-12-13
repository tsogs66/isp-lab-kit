import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from topolab.server import make_server

WEB = Path(__file__).parent.parent / "src" / "topolab" / "web"
NAMES = ["viz", "gloss", "lessons", "bank", "bank2", "bank3", "bank4", "bank5", "cases", "checks", "core"]


@pytest.fixture(scope="module")
def base():
    srv = make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def get(url):
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, "", b""


def test_academy_is_served_with_all_scripts(base):
    st, ct, body = get(base + "/academy")
    assert st == 200 and "text/html" in ct and b"topolab academy" in body
    for n in NAMES:
        st, ct, body = get(f"{base}/academy-{n}.js")
        assert st == 200 and "javascript" in ct and len(body) > 500, n
    assert get(base + "/academy-secret.js")[0] == 404
    assert get(base + "/academy-../server.py")[0] == 404


def test_academy_page_is_self_contained():
    html = (WEB / "academy.html").read_text()
    assert not re.search(r'(?:src|href)="https?://', html)
    for n in NAMES:
        assert f'src="/academy-{n}.js"' in html
    js = "".join((WEB / f"academy-{n}.js").read_text() for n in NAMES)
    assert not re.search(r"""(?:src=|href=|fetch\(|import\(|XMLHttpRequest)[^;]{0,12}https?://""", js)


def test_lab_links_to_academy():
    assert 'href="/academy"' in (WEB / "index.html").read_text()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_curriculum_content_is_complete_and_consistent():
    r = subprocess.run(["node", str(Path(__file__).parent / "academy_check.js"), str(WEB)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    assert rep["tiers"] == 6 and all(n >= 4 for n in rep["lessons"])
    # the brief: at least 100 distinct questions per category (tier)
    assert all(rep["bank"][str(t)] >= 100 for t in range(6)), rep["bank"]
    assert rep["missing"] == [] and rep["vizMissing"] == [], rep
    assert rep["badq"] == 0
    assert rep["conflicts"] == 0, "same question text with different answers"
    # answer-length bias: correct option must not be the longest far more often than chance (25%)
    assert all(b < 0.5 for b in rep["bias"]), rep["bias"]
    assert rep["extreme"] < 150  # <3% of ~4800 builds (was 243/600 = 40% before balancing), rep["extreme"]
    assert rep["weakBad"] == 0, "weak-area drawing must return only the requested topics"
    # lessons and topics teach real-world networking: the program may appear only inside a marked 'in the program' example/exercise box
    assert rep["coupled"] == [], rep["coupled"]
    assert rep["progBlocks"] >= 1
    assert rep["nowhy"] == 0, "every question needs an explanation"
    assert rep["exProblems"] == [], rep["exProblems"]
    assert rep["tools"] == [], rep["tools"]
    assert rep["cases"] == [], rep["cases"]
