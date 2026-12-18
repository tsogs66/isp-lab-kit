"""More suggested fixes: unused VLANs, intents on unknown devices, intent port without protocol, ACL rules that can never match."""
import yaml

from topolab.checks import validate
from topolab.edit import apply_edit
from topolab.fix import suggest_fixes
from topolab.loader import from_dict

LAB = """meta: {name: more}
vlans:
  - {id: 10, name: users}
  - {id: 99, name: spare}
nodes:
  - name: fw
    role: firewall
    forwards: true
    acl:
      - {action: deny, src: 10.0.0.0/24, dst: "2001:db8::/32"}
      - {action: deny, src: 10.0.0.0/24, in_if: nope}
      - {action: permit}
    interfaces:
      - {name: lan, addresses: [10.0.0.1/24]}
  - name: sw
    role: switch
    interfaces:
      - {name: p1, mode: access, vlan: 10}
      - {name: p2, mode: access, vlan: 10}
  - {name: pc, role: client, gateway: 10.0.0.1, interfaces: [{name: eth0, addresses: [10.0.0.10/24]}]}
links:
  - {id: fw-sw, a: "fw:lan", b: "sw:p1"}
  - {id: pc-sw, a: "pc:eth0", b: "sw:p2"}
intents:
  - {name: web, from: pc, to: fw, port: 443}
  - {name: ghost, from: pc, to: nowhere}
  - {name: ok, from: pc, to: fw}
"""


def codes(text):
    return [d.code for d in validate(from_dict(yaml.safe_load(text)))]



def test_new_fix_codes_are_offered():
    assert {f.code for f in suggest_fixes(LAB)} >= {"VLAN-UNUSED", "INT-NODE", "INT-PORT-PROTO", "ACL-IF-MISSING", "ACL-FAMILY-MIX"}


def test_every_fix_clears_its_code_without_new_errors():
    for f in suggest_fixes(LAB):
        r = apply_edit(LAB, f.op)
        assert any(x[1] == f.code for x in r.removed)
        assert not [x for x in r.added if x[0] == "error"]


def _apply(code):
    f = [x for x in suggest_fixes(LAB) if x.code == code]
    assert f, code
    return apply_edit(LAB, f[0].op).new_yaml


def test_unused_vlan_removed():
    t = _apply("VLAN-UNUSED")
    assert [v["id"] for v in yaml.safe_load(t)["vlans"]] == [10]


def test_unknown_node_intent_removed_others_kept():
    t = _apply("INT-NODE")
    assert [i["name"] for i in yaml.safe_load(t)["intents"]] == ["web", "ok"]


def test_port_without_proto_becomes_tcp_and_keeps_fields():
    t = yaml.safe_load(_apply("INT-PORT-PROTO"))
    web = [i for i in t["intents"] if i["name"] == "web"][0]
    assert web["proto"] == "tcp" and web["port"] == 443 and web["from"] == "pc" and web["to"] == "fw"
    assert "INT-PORT-PROTO" not in codes(yaml.safe_dump(t))


def test_dead_acl_rules_removed_highest_first():
    fx = [f for f in suggest_fixes(LAB) if f.code in ("ACL-IF-MISSING", "ACL-FAMILY-MIX")]
    ops = [f.op for f in fx]
    assert sorted(o["index"] for o in ops) == [0, 1]
    assert ops[0]["index"] > ops[1]["index"]
    text = LAB
    for o in ops:
        text = apply_edit(text, o).new_yaml
    acl = yaml.safe_load(text)["nodes"][0]["acl"]
    assert acl == [{"action": "permit"}]


def test_clean_lab_has_no_new_suggestions():
    ok = LAB.replace("  - {id: 99, name: spare}\n", "").replace("      - {action: deny, src: 10.0.0.0/24, dst: \"2001:db8::/32\"}\n", "") \
            .replace("      - {action: deny, src: 10.0.0.0/24, in_if: nope}\n", "").replace("  - {name: ghost, from: pc, to: nowhere}\n", "") \
            .replace("  - {name: web, from: pc, to: fw, port: 443}\n", "")
    assert not {f.code for f in suggest_fixes(ok)} & {"VLAN-UNUSED", "INT-NODE", "INT-PORT-PROTO", "ACL-IF-MISSING", "ACL-FAMILY-MIX"}
