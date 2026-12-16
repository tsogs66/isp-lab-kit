"""Zone-based firewall policy and direction-aware ACL rules."""
import copy
import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from conftest import build
from topolab import firewall, nativecfg
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict, load
from topolab.model import Node
from topolab.net import Net
from topolab.routing import Router

EX = Path(__file__).resolve().parent.parent / "examples" / "zone-firewall.topology.yaml"


def data():
    return copy.deepcopy(yaml.safe_load(EX.read_text()))


def net_of(d):
    return Net(from_dict(d))


def codes(d):
    return {x.code for x in validate(from_dict(d))}


def probe(d, src, dst, proto="tcp", port=443):
    return net_of(d).state().probe(src, dst, proto, port)


def test_example_holds_every_intent():
    assert [x for x in validate(load(str(EX))) if x.level != "info"] == []


def test_zone_policy_decides_between_zones():
    d = data()
    assert probe(d, "pc", "site", "tcp", 443).ok
    v = probe(d, "pc", "site", "tcp", 22)
    assert not v.ok and "zone policy" in v.reason and v.fail["kind"] == "acl"
    assert not probe(d, "web", "pc").ok and "zone_default: deny" in probe(d, "web", "pc").reason


def test_a_deny_rule_wins_when_first():
    d = data()
    d["nodes"][0]["zone_policy"].insert(0, {"from": "lan", "to": "wan", "action": "deny", "proto": "tcp", "port": 443, "comment": "no web"})
    v = probe(d, "pc", "site", "tcp", 443)
    assert not v.ok and "no web" in v.reason


def test_zone_default_permit_falls_through_to_the_acl():
    d = data()
    fw = d["nodes"][0]
    fw["zone_default"] = "permit"
    assert probe(d, "web", "pc").ok                       # nothing denies it any more
    fw["acl"] = [{"action": "deny", "dst": "10.0.1.0/24"}]
    assert not probe(d, "web", "pc").ok                   # the acl catches what the zones let fall off the end
    assert "ACL denies" in probe(d, "web", "pc").reason


def test_a_permitting_zone_rule_is_final():
    d = data()
    d["nodes"][0]["acl"] = [{"action": "deny"}]           # a blanket deny in the acl does not override a zone permit
    assert probe(d, "pc", "site", "tcp", 443).ok


def test_unzoned_interface_is_decided_by_the_acl():
    d = data()
    d["nodes"][0]["zones"] = [z for z in d["nodes"][0]["zones"] if z["name"] != "dmz"]
    d["nodes"][0]["zone_policy"] = [r for r in d["nodes"][0]["zone_policy"] if "dmz" not in (r["from"], r["to"])]
    assert probe(d, "web", "pc").ok                       # dmz is in no zone: the (empty, permit) acl decides
    assert "ZONE-UNZONED-IF" in codes(d)


def test_intra_zone_deny():
    d = data()
    fw = d["nodes"][0]
    fw["interfaces"].append({"name": "lan2", "addresses": ["10.0.3.1/24"]})
    d["nodes"].append({"name": "pc2", "role": "host", "gateway": "10.0.3.1", "interfaces": [{"name": "eth0", "addresses": ["10.0.3.10/24"]}]})
    d["links"].append({"id": "LAN2", "a": "fw:lan2", "b": "pc2:eth0"})
    fw["zones"][0]["interfaces"] = ["lan", "lan2"]
    assert probe(d, "pc", "pc2").ok
    fw["intra_zone"] = "deny"
    v = probe(d, "pc", "pc2")
    assert not v.ok and "inside zone lan" in v.reason


def test_reply_of_an_allowed_flow_passes():
    assert probe(data(), "pc", "site", "tcp", 443).ok       # probe checks the reply path too


def test_in_if_and_out_if_on_an_acl_rule():
    d = data()
    fw = d["nodes"][0]
    fw["zones"], fw["zone_policy"] = [], []
    fw["acl"] = [{"action": "deny", "in_if": "wan", "out_if": "lan"}, {"action": "permit"}]
    assert probe(d, "pc", "site", "tcp", 443).ok
    fw["acl"] = [{"action": "deny", "in_if": "lan", "out_if": "wan"}, {"action": "permit"}]
    assert not probe(d, "pc", "site", "tcp", 443).ok
    fw["acl"] = [{"action": "deny", "in_if": "dmz", "out_if": "wan"}, {"action": "permit"}]
    assert probe(d, "pc", "site", "tcp", 443).ok          # a different ingress interface: rule does not match
    assert not probe(d, "web", "site", "tcp", 443).ok


def test_checks():
    d = data()
    d["nodes"][0]["acl"] = [{"action": "deny", "in_if": "nope"}]
    assert "ACL-IF-MISSING" in codes(d)
    d = data()
    d["nodes"][0]["zones"][0]["interfaces"] = ["lan", "ghost"]
    assert "ZONE-IF-MISSING" in codes(d)
    d = data()
    d["nodes"][0]["zones"][1]["interfaces"] = ["lan"]
    assert {"ZONE-IF-DUP", "ZONE-UNZONED-IF"} & codes(d) >= {"ZONE-IF-DUP"}
    d = data()
    d["nodes"][0]["zone_policy"].append({"from": "lan", "to": "nowhere"})
    assert "ZONE-REF-UNKNOWN" in codes(d)
    d = data()
    d["nodes"][0]["zone_policy"].append({"from": "lan", "to": "dmz", "action": "permit"})
    assert "ZONE-RULE-WIDE" in codes(d)
    d = data()
    d["nodes"][0]["zone_policy"].append({"from": "lan", "to": "wan", "action": "permit", "proto": "tcp", "port": 443})
    assert "ZONE-SHADOWED" in codes(d)
    d = data()
    d["nodes"][0]["zone_policy"].append({"from": "lan", "to": "lan"})
    assert "ZONE-RULE-INTRA" in codes(d)
    d = data()
    d["nodes"][0]["zone_policy"] = []
    assert "ZONE-NO-POLICY" in codes(d)
    d = data()
    d["nodes"][0]["zones"].append({"name": "spare"})
    assert "ZONE-EMPTY" in codes(d)
    d["nodes"][0]["zones"].append({"name": "spare"})
    assert "ZONE-DUP" in codes(d)
    d = data()
    d["nodes"][1]["zones"] = [{"name": "z", "interfaces": ["eth0"]}]
    assert "ZONE-NOFORWARD" in codes(d)


def test_model_rules():
    with pytest.raises(ValidationError):
        Node(name="x", role="firewall", zones=[{"name": "bad name"}])
    with pytest.raises(ValidationError):
        Node(name="x", role="firewall", zone_policy=[{"from": "a", "to": "b", "port": 70000}])
    with pytest.raises(ValidationError):
        Node(name="x", role="firewall", zone_default="maybe")


def test_matrix_and_cli(capsys):
    m = firewall.matrix(net_of(data()), "fw")
    row = {(r["from"], r["to"]): r for r in m["rows"]}
    assert row[("lan", "wan")]["rules"][0] == "permit tcp/443 (web out)" and row[("dmz", "lan")]["summary"] == "deny (zone_default)"
    assert row[("lan", "lan")]["summary"] == "permit (intra_zone)"
    assert main(["firewall", str(EX)]) == 0
    assert "lan -> wan" in capsys.readouterr().out
    assert main(["firewall", str(EX), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["node"] == "fw"
    assert main(["firewall", str(EX), "--node", "ghost"]) == 2
    d = data()
    d["nodes"][0]["zones"] = []
    d["nodes"][0]["zone_policy"] = []
    f = Path(__import__("tempfile").mkdtemp()) / "t.yaml"
    f.write_text(yaml.safe_dump(d))
    assert main(["firewall", str(f)]) == 2


def cfg(d, vendor):
    return nativecfg.generate(from_dict(d), "fw", vendor).text()


def test_config_for_every_vendor():
    d = data()
    nft, ros, vy, pf = cfg(d, "linux"), cfg(d, "routeros"), cfg(d, "vyos"), cfg(d, "pfsense")
    assert 'iifname "lan" oifname "wan" tcp dport 443 accept' in nft and 'iifname "dmz" oifname "lan" drop' in nft
    assert "in-interface=ether" in ros and "out-interface=ether" in ros and "protocol=tcp" in ros
    assert "inbound-interface name" in vy and "outbound-interface name" in vy
    assert "[in on lan]" in pf and "[out on wan]" in pf
    # the permit rules come before the default drops, as in the simulation
    assert nft.index('iifname "lan" oifname "wan" tcp dport 443') < nft.index('iifname "lan" oifname "wan" drop')


def test_config_acl_in_out_if_and_unchanged_plain_acl():
    d = data()
    fw = d["nodes"][0]
    fw["zones"], fw["zone_policy"] = [], []
    fw["acl"] = [{"action": "deny", "in_if": "wan", "out_if": "lan"}]
    assert 'iifname "wan" oifname "lan" drop' in cfg(d, "linux")
    fw["acl"] = [{"action": "deny", "dst": "10.0.1.0/24"}]
    t = cfg(d, "linux")
    assert "ip daddr 10.0.1.0/24 drop" in t and "iifname" not in t


def test_config_check_passes_on_the_example(capsys):
    assert main(["config", str(EX), "--node", "fw", "--check"]) == 0


def test_report_and_web_api():
    from topolab import webapi
    from topolab.report import build as report_build
    r = report_build(Net(load(str(EX))))
    assert "## Firewall zones" in r and "permit tcp/443 (web out)" in r
    z = webapi.analyze(EX.read_text())["zones"]
    assert z[0]["node"] == "fw" and z[0]["zones"]["wan"] == ["wan"]
    d = data()
    d["nodes"][0]["zones"], d["nodes"][0]["zone_policy"] = [], []
    assert "zones" not in webapi.analyze(yaml.safe_dump(d))
