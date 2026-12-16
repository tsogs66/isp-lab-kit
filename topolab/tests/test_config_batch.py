"""Config generation batch: rule logging, local (input) firewall, anti-spoofing, config self-check, config-diff, FRR/VyOS structure."""
import copy
import re
from pathlib import Path

import pytest
import yaml

from topolab import cfgcheck, nativecfg
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict, load
from topolab.model import MgmtRule

EX = Path(__file__).parent.parent / "examples"


def topo(kind="vyos", **node):
    n = {"name": "edge", "role": "router", "kind": kind, "nat": ["wan"], "acl_default": "deny",
         "ospf": {"networks": ["10.0.0.0/24"]},
         "bgp": {"asn": 65001, "networks": ["10.0.0.0/24"], "neighbors": [{"peer": "198.51.100.1", "remote_as": 65000, "import_deny": ["10.9.0.0/16"], "local_pref": 150, "weight": 5, "max_prefix": 100}]},
         "acl": [{"action": "permit", "src": "10.0.0.0/24", "dst": "any", "proto": "tcp", "port": 443, "comment": "web", "log": True},
                 {"action": "deny", "src": "any", "dst": "10.0.9.0/24"}],
         "management_allow": [{"src": "10.0.0.0/24", "proto": "tcp", "port": 22, "comment": "admin ssh"}],
         "antispoof": True,
         "interfaces": [{"name": "wan", "addresses": ["198.51.100.2/30"]}, {"name": "lan", "addresses": ["10.0.0.1/24"]}]}
    n.update(node)
    return from_dict({"nodes": [n]})


def text(kind, **node):
    return nativecfg.generate(topo(kind, **node), "edge").text()


# ---------------------------------------------------------------- logging, local firewall, anti-spoofing
def test_rule_log_is_emitted_for_each_vendor():
    assert re.search(r"filter rule 10 log", text("vyos"))
    assert 'log=yes log-prefix="acl"' in text("routeros")
    assert 'log prefix "acl "' in text("linux")
    assert "Log packets" in text("pfsense")


def test_local_firewall_defaults_to_drop_and_lets_the_node_protocols_in():
    v = text("vyos")
    assert "set firewall ipv4 input filter default-action drop" in v
    assert "protocol ospf" in v and "destination port 179" in v and "source address 198.51.100.1" in v
    assert "destination port 22" in v and "source address 10.0.0.0/24" in v
    r = text("routeros")
    assert "chain=input" in r and "dst-port=22" in r and "default deny to this router" in r
    l = text("linux")
    assert "hook input" in l and "tcp dport 22 accept" in l and "ip protocol ospf accept" in l


def test_no_management_allow_means_no_local_firewall():
    for k in ("vyos", "routeros", "linux", "pfsense"):
        t = text(k, management_allow=[])
        assert "input filter" not in t and "chain=input" not in t and "hook input" not in t and "This Firewall" not in t


def test_antispoof_per_vendor():
    assert "source-validation strict" in text("vyos")
    assert "rp-filter=strict" in text("routeros")
    assert "rp_filter=1" in text("linux")
    assert "bogon" in text("pfsense")
    assert "source-validation" not in text("vyos", antispoof=False)


def test_management_rule_validates_source_and_port():
    with pytest.raises(Exception):
        MgmtRule(src="not-an-ip")
    with pytest.raises(Exception):
        MgmtRule(port=70000)


# ---------------------------------------------------------------- lint
def codes(**node):
    return {d.code for d in validate(topo("vyos", **node))}


def test_management_open_to_any_source_is_flagged():
    assert "MGMT-ANY-SOURCE" in codes(management_allow=[{"src": "any", "port": 22}])
    assert "MGMT-ANY-SOURCE" not in codes()


def test_management_settings_on_a_host_are_flagged():
    t = from_dict({"nodes": [{"name": "h", "role": "server", "antispoof": True, "interfaces": [{"name": "e", "addresses": ["10.0.0.5/24"]}]}]})
    assert "MGMT-ON-HOST" in {d.code for d in validate(t)}


# ---------------------------------------------------------------- self-check
def test_shipped_examples_generate_consistent_config():
    for f in EX.glob("*.topology.yaml"):
        t = load(f)
        for c in nativecfg.generate_all(t):
            assert not [p for p in cfgcheck.check(c) if p[0] == "error"], (f.name, c.node)


@pytest.mark.parametrize("kind", ["vyos", "linux"])
def test_generated_policy_objects_are_all_defined_and_used(kind):
    assert cfgcheck.check(nativecfg.generate(topo(kind), "edge")) == []


def test_selfcheck_finds_an_undefined_route_map_and_a_duplicate_rule():
    c = nativecfg.generate(topo("vyos"), "edge")
    c.sections.append(("extra", ["set protocols bgp neighbor 1.1.1.1 address-family ipv4-unicast route-map import NOPE",
                                 "set firewall ipv4 forward filter rule 10 action accept"]))
    msgs = [m for _, m in cfgcheck.check(c)]
    assert any("route-map NOPE is used but never defined" in m for m in msgs)
    assert any(m == "firewall rule forward filter rule 10 is defined twice" for m in msgs)
    f = nativecfg.generate(topo("linux"), "edge")
    f.sections.append(("extra", ["router bgp 1", " neighbor 2.2.2.2 route-map GHOST in", "ip prefix-list UNUSED seq 5 permit 0.0.0.0/0"]))
    out = cfgcheck.check(f)
    assert ("error", "route-map GHOST is used but never defined") in out and ("warning", "prefix-list UNUSED is defined but never used") in out


def test_cli_config_check_exit_codes(tmp_path, capsys):
    p = tmp_path / "t.yaml"
    p.write_text(yaml.safe_dump(yaml.safe_load((EX / "bgp-multihome.topology.yaml").read_text())))
    assert main(["config", str(p), "--check"]) == 0
    assert "consistent" in capsys.readouterr().out


# ---------------------------------------------------------------- FRR / vtysh structure
def test_frr_config_has_the_routing_statements():
    t = text("linux")
    assert re.search(r"^router ospf", t, re.M) and re.search(r"^router bgp 65001", t, re.M)
    assert "neighbor 198.51.100.1 remote-as 65000" in t
    assert "neighbor 198.51.100.1 weight 5" in t and "maximum-prefix 100" in t
    assert "neighbor 198.51.100.1 route-map LP-" in t and "neighbor 198.51.100.1 prefix-list IN-" in t
    assert t.count("exit-address-family") == t.count(" address-family ipv4 unicast")      # every address-family block is closed


# ---------------------------------------------------------------- config-diff
def test_config_diff_shows_only_what_changed(tmp_path, capsys):
    a = tmp_path / "a.yaml"
    b = tmp_path / "b.yaml"
    d = yaml.safe_load((EX / "bgp-multihome.topology.yaml").read_text())
    a.write_text(yaml.safe_dump(d))
    assert main(["config-diff", str(a), str(a)]) == 0
    assert "no change" in capsys.readouterr().out
    d2 = copy.deepcopy(d)
    r = next(n for n in d2["nodes"] if n["name"] == "site-gw")
    r["bgp"]["neighbors"][0]["local_pref"] = 222
    b.write_text(yaml.safe_dump(d2))
    assert main(["config-diff", str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "222" in out and out.count("\n+") + out.count("\n-") < 12
