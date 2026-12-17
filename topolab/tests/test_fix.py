"""Suggested fixes: each one is tried before it is offered, so applying it clears the problem it names."""
import json

import pytest
import yaml

from topolab.checks import validate
from topolab.cli import main
from topolab.edit import EditError, apply_edit
from topolab.fix import combine, suggest_fixes
from topolab.loader import from_dict
from topolab import webapi

BROKEN = """# lab with four fixable problems
meta: {name: broken}
vlans:
  - {id: 10, name: users}
nodes:
  - name: fw
    role: firewall
    forwards: true
    acl:
      - {action: deny, src: 10.0.0.0/24, port: 23}
      - {action: permit, comment: rest}
    interfaces:
      - {name: lan, addresses: [10.0.0.1/24], mtu: 9000, speed: 1000}
      - {name: wan, addresses: [192.0.2.1/24]}
  - name: sw
    role: switch
    interfaces:
      - {name: p1, mode: trunk, allowed: [10, 20]}
      - {name: p2, mode: access, vlan: 20}
  - {name: pc, role: client, gateway: 10.0.0.1, interfaces: [{name: eth0, addresses: [10.0.0.10/24], speed: 1000}]}
links:
  - {id: fw-sw, a: "fw:lan", b: "sw:p1", bandwidth_mbps: 10000}
  - {id: pc-sw, a: "pc:eth0", b: "sw:p2"}
"""


def codes(text):
    return [d.code for d in validate(from_dict(yaml.safe_load(text)))]


def test_each_fix_clears_its_problem_and_adds_no_error():
    fx = suggest_fixes(BROKEN)
    assert {f.code for f in fx} >= {"L2-VLAN-UNDEFINED", "L2-MTU", "ACL-PORT-PROTO"}
    for f in fx:
        r = apply_edit(BROKEN, f.op)
        assert any(x[1] == f.code for x in r.removed)
        assert not [x for x in r.added if x[0] == "error"]
        assert codes(r.new_yaml).count(f.code) < codes(BROKEN).count(f.code)


def test_the_fixes_are_the_expected_edits():
    by = {f.code: f for f in suggest_fixes(BROKEN)}
    assert by["L2-VLAN-UNDEFINED"].op == {"op": "add_vlan", "id": 20, "name": "vlan20"}
    assert by["L2-MTU"].op["set"] == {"mtu": 9000}
    new = apply_edit(BROKEN, by["ACL-PORT-PROTO"].op).new_yaml
    acl = yaml.safe_load(new)["nodes"][0]["acl"]
    assert acl[0]["proto"] == "tcp" and acl[0]["port"] == 23 and acl[0]["src"] == "10.0.0.0/24" and acl[1]["comment"] == "rest" and len(acl) == 2
    assert "# lab with four fixable problems" in new


def test_bandwidth_above_port_speed():
    text = BROKEN.replace("mtu: 9000, ", "").replace("{name: p1, mode: trunk, allowed: [10, 20]}", "{name: p1, mode: trunk, allowed: [10, 20], speed: 1000}")
    by = {f.code: f for f in suggest_fixes(text)}
    assert by["L2-BW-SPEED"].op == {"op": "set_link", "id": "fw-sw", "set": {"bandwidth_mbps": 1000}}
    assert "L2-BW-SPEED" not in codes(apply_edit(text, by["L2-BW-SPEED"].op).new_yaml)


def test_all_fixes_together_leave_none_of_those_problems():
    text = BROKEN
    for _ in range(3):                                  # applying one can expose a follow-up; a few rounds settle
        fx = suggest_fixes(text)
        if not fx:
            break
        text = apply_edit(text, combine([f.op for f in fx])).new_yaml
    left = set(codes(text))
    assert not left & {"L2-VLAN-UNDEFINED", "L2-MTU", "ACL-PORT-PROTO"}


def test_a_clean_file_gets_no_suggestions_and_an_invalid_one_is_refused():
    import os
    clean = open(os.path.join(os.path.dirname(__file__), "..", "examples", "isp-lab.topology.yaml")).read()
    assert suggest_fixes(clean) == []
    with pytest.raises(EditError):
        suggest_fixes("nodes: [{name: a, role: nonsense}]")


def test_webapi_and_cli(tmp_path, capsys):
    r = webapi.fixes(BROKEN)
    assert r["ok"] and r["fixes"] and all({"code", "title", "op", "clears", "adds"} <= set(f) for f in r["fixes"])
    assert not webapi.fixes("nodes: [")["ok"]
    f = tmp_path / "t.yaml"
    f.write_text(BROKEN)
    assert main(["fix", str(f)]) == 0 and f.read_text() == BROKEN                    # listing changes nothing
    assert "L2-MTU" in capsys.readouterr().out
    assert main(["fix", str(f), "--apply", "1"]) == 0 and f.read_text() == BROKEN     # no -w: printed only
    assert main(["fix", str(f), "--apply", "all", "-w"]) == 0 and f.read_text() != BROKEN
    assert main(["fix", str(f)]) == 0                                                 # all fixed: nothing more to suggest
    f.write_text(BROKEN)
    assert main(["fix", str(f), "--apply", "99"]) == 2 and main(["fix", str(f), "--apply", "x"]) == 2
    g = tmp_path / "bad.yaml"
    g.write_text("nodes: [")
    assert main(["fix", str(g)]) == 2
