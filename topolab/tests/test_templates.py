"""Starter templates (`topolab new`): every size loads clean, meets its own intents and survives its own failure scenarios."""
import json
import threading
import urllib.request

import pytest
import yaml

from topolab import templates, webapi
from topolab.checks import validate
from topolab.cli import main
from topolab.edit import apply_edit
from topolab.fix import suggest_fixes
from topolab.loader import from_dict
from topolab.net import Net
from topolab.reach import resolve_intents
from topolab.reach import run_scenarios

CASES = [(t.name, s) for t in templates.TEMPLATES.values() for s in sorted({t.size_min, t.size_default, t.size_max})]


@pytest.mark.parametrize("name,size", CASES)
def test_template_is_clean_and_meets_its_intents_and_scenarios(name, size):
    topo = from_dict(yaml.safe_load(templates.build(name, size)))
    assert [d for d in validate(topo) if d.level in ("error", "warning")] == []
    net = Net(topo)
    st = net.state()
    for it in resolve_intents(net):
        assert st.probe(it.from_, it.to, it.proto, it.port).ok == (it.expect == "reachable"), it.name
    for r in run_scenarios(net, None):
        assert r.passed, (name, size, r.name, r.checks)


def test_sizes_change_what_is_built():
    def count(name, size):
        return len(yaml.safe_load(templates.build(name, size))["nodes"])
    assert count("small-office", 3) > count("small-office", 1)
    assert count("campus", 5) > count("campus", 2)
    assert count("leaf-spine", 6) > count("leaf-spine", 2)
    assert count("dual-wan", 4) > count("dual-wan", 1)


def test_size_is_checked_and_unknown_template_refused():
    with pytest.raises(templates.TemplateError):
        templates.build("campus", 1)
    with pytest.raises(templates.TemplateError):
        templates.build("campus", 99)
    with pytest.raises(templates.TemplateError):
        templates.build("campus", True)
    with pytest.raises(templates.TemplateError):
        templates.build("nope")


def test_generated_text_has_a_header_and_survives_edits_and_fixes():
    text = templates.build("small-office", 2)
    assert text.startswith("# Small office") and all(len(line) <= 120 for line in text.splitlines() if line.startswith("#"))
    r = apply_edit(text, {"op": "add_node", "name": "printer", "role": "server"})
    assert r.new_yaml.startswith("# Small office") and "printer" in r.new_yaml
    assert suggest_fixes(text) == []


def test_cli_and_webapi(tmp_path, capsys):
    assert main(["new"]) == 0
    listing = capsys.readouterr().out
    assert all(n in listing for n in templates.TEMPLATES)
    assert main(["new", "leaf-spine", "--size", "3"]) == 0
    assert "leaf3" in capsys.readouterr().out
    f = tmp_path / "t.yaml"
    assert main(["new", "dual-wan", "-o", str(f)]) == 0 and "dual-wan" in f.read_text()
    assert main(["validate", str(f)]) == 0
    assert main(["new", "campus", "--size", "1"]) == 2 and main(["new", "nope"]) == 2
    assert webapi.new_topology()["templates"][0]["name"] == "small-office"
    assert webapi.new_topology("campus", 3)["ok"] and not webapi.new_topology("campus", 99)["ok"] and not webapi.new_topology("campus", "x")["ok"]


def test_server_route_needs_no_topology():
    from topolab.server import make_server
    srv = make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        def post(body):
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/new", json.dumps(body).encode(), {"Content-Type": "application/json"})
            return json.load(urllib.request.urlopen(req))
        assert len(post({})["templates"]) == len(templates.TEMPLATES)
        assert "spine1" in post({"template": "leaf-spine", "size": 2})["yaml"]
        assert not post({"template": "leaf-spine", "size": 1})["ok"]
    finally:
        srv.shutdown()
