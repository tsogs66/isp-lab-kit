"""suppress:, validate --ignore/--group, the checks catalog and its documentation."""
import json
from pathlib import Path

import yaml

from test_ecmp import diamond
from topolab.checkcatalog import catalog
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict

ROOT = Path(__file__).parent.parent


def topo(**extra):
    nodes, links = diamond()
    return {"nodes": nodes, "links": links, **extra}


def codes(d):
    return [x.code for x in validate(from_dict(d))]


def test_a_suppressed_warning_disappears():
    assert "ROUTE-NO-DEFAULT" in codes(topo())
    d = topo(suppress=[{"code": "ROUTE-NO-DEFAULT", "reason": "lab has no uplink"}])
    assert "ROUTE-NO-DEFAULT" not in codes(d) and "SUPPRESS-UNUSED" not in codes(d)


def test_where_limits_a_suppression():
    one = topo(suppress=[{"code": "ROUTE-NO-DEFAULT", "where": "a", "reason": "r"}])
    remaining = [x.where for x in validate(from_dict(one)) if x.code == "ROUTE-NO-DEFAULT"]
    assert remaining and "a" not in remaining


def test_a_stale_suppression_is_reported():
    assert "SUPPRESS-UNUSED" in codes(topo(suppress=[{"code": "BGP-DUP-PEER", "reason": "old"}]))


def test_errors_cannot_be_suppressed():
    d = topo(intents=[{"name": "x", "from": "h1", "to": "h1"}], suppress=[{"code": "INT-SELF", "reason": "no"}])
    c = codes(d)
    assert "INT-SELF" in c and "SUPPRESS-ERROR" in c


def test_a_reason_is_required():
    import pytest
    with pytest.raises(Exception):
        from_dict(topo(suppress=[{"code": "ROUTE-NO-DEFAULT", "reason": ""}]))


def write(tmp_path, d):
    p = tmp_path / "t.yaml"
    p.write_text(yaml.safe_dump(d))
    return str(p)


def test_validate_ignore_and_group(tmp_path, capsys):
    f = write(tmp_path, topo(intents=[{"name": "x", "from": "h1", "to": "h1"}]))
    assert main(["validate", f]) == 1
    capsys.readouterr()
    assert main(["validate", f, "--ignore", "INT-SELF"]) == 0
    assert "ignoring INT-SELF" in capsys.readouterr().out
    main(["validate", f, "--group", "-v"])
    assert "== INT (" in capsys.readouterr().out


def test_checks_command_lists_codes(capsys):
    assert main(["checks", "--prefix", "bgp", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows and all(r["code"].startswith("BGP-") for r in rows)
    assert any(r["code"] == "BGP-DUP-PEER" and r["levels"] == ["error"] for r in rows)


def test_docs_checks_md_is_in_sync_with_the_code():
    from topolab.checkcatalog import markdown
    assert (ROOT / "docs" / "CHECKS.md").read_text() == markdown(), "regenerate: PYTHONPATH=src python3 -m topolab checks --markdown > docs/CHECKS.md"
    assert len(catalog()) > 100
