"""ISP access plan: profiles, sessions, uplink, CGNAT, QinQ, option 82."""
import copy
import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from topolab import access, webapi
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict, load
from topolab.net import Net
from topolab.report import build as report_build

EX = Path(__file__).resolve().parent.parent / "examples" / "isp-access.topology.yaml"


def data():
    return copy.deepcopy(yaml.safe_load(EX.read_text()))


def net_of(d):
    return Net(from_dict(d))


def codes(d):
    return {x.code for x in validate(from_dict(d))}


def test_example_is_clean_and_loads():
    assert [x for x in validate(load(str(EX))) if x.level != "info"] == []


def test_profile_split_and_remainder():
    p = access.plan(net_of(data()))
    assert {k: v["subscribers"] for k, v in p.rows.items()} == {"basic": 2800, "premium": 1000, "ipoe-business": 200}
    d = data()
    d["access"]["subscribers"] = 1001
    assert sum(v["subscribers"] for v in access.plan(net_of(d)).rows.values()) == 1001


def test_bandwidth_numbers():
    b = access.plan(net_of(data())).bandwidth
    assert b["committed_down_mbps"] == 780000 and b["uplink_mbps"] == 40000 and b["oversubscription"] == 19.5
    assert b["busy_hour_down_mbps"] == pytest.approx(780000 * 0.03 * 0.9, abs=0.1)


def test_uplink_override_and_unknown():
    d = data()
    d["access"]["uplink_mbps"] = 100000
    assert access.plan(net_of(d)).bandwidth["uplink_mbps"] == 100000
    d = data()
    del d["links"][0]["bandwidth_mbps"]
    assert "ACCESS-NO-UPLINK" in codes(d)


def test_oversubscription_and_busy_hour_checks():
    d = data()
    d["access"]["uplink_mbps"] = 10000
    c = codes(d)
    assert "ACCESS-OVERSUB" in c and "ACCESS-BUSY-HOUR" in c
    d["access"]["uplink_mbps"] = 30000
    r = [x for x in validate(from_dict(d)) if x.code == "ACCESS-BUSY-HOUR"]
    assert r and r[0].level == "warning"


def test_session_limit():
    d = data()
    d["access"]["max_sessions"] = 3000
    assert [x.level for x in validate(from_dict(d)) if x.code == "ACCESS-BNG-SESSIONS"] == ["error"]
    d["access"]["max_sessions"] = 4000
    assert [x.level for x in validate(from_dict(d)) if x.code == "ACCESS-BNG-SESSIONS"] == ["warning"]
    del d["access"]["max_sessions"]
    assert "ACCESS-NO-SESSION-LIMIT" in codes(d)


def test_cgnat_sizing():
    c = access.plan(net_of(data())).cgnat
    assert c["usable_ports_per_ip"] == 64512 and c["subscribers_per_ip"] == 64 and c["addresses_needed"] == 63 and c["public_addresses"] == 128


def test_cgnat_checks():
    d = data()
    d["access"]["cgnat"]["public_pools"] = ["203.0.113.0/26"]
    assert "CGNAT-POOL-TIGHT" in codes(d) or "CGNAT-POOL-SMALL" in codes(d)
    d["access"]["cgnat"]["public_pools"] = ["203.0.113.0/27"]
    assert "CGNAT-POOL-SMALL" in codes(d)
    d = data()
    d["access"]["cgnat"]["ports_per_subscriber"] = 256
    assert "CGNAT-PORTS-LOW" in codes(d)
    d = data()
    d["access"]["cgnat"]["private_pool"] = "10.0.0.0/21"
    assert {"CGNAT-PRIVATE-SMALL", "CGNAT-NOT-SHARED-SPACE"} <= codes(d)


def test_cgnat_model_rules():
    for bad in (["not-a-net"], [], ["2001:db8::/48"], ["203.0.113.5/24"]):
        d = data()
        d["access"]["cgnat"]["public_pools"] = bad
        with pytest.raises(Exception):
            from_dict(d)


def test_qinq_plan_and_limits():
    p = access.plan(net_of(data()))
    assert [(v["node"], v["s_vlan"], v["c_vlan_first"], v["c_vlan_last"]) for v in p.vlans] == [("olt1", 1000, 100, 2099), ("olt2", 1001, 100, 2099)]
    d = data()
    d["access"]["qinq"]["c_vlan_start"] = 3000
    assert "QINQ-CVLAN-EXHAUSTED" in codes(d)
    d = data()
    d["access"]["qinq"]["s_vlan_start"] = 4094
    assert "QINQ-SVLAN-RANGE" in codes(d)
    d = data()
    d["vlans"] = [{"id": 1000, "name": "x"}]
    assert "QINQ-VLAN-CLASH" in codes(d)


def test_qinq_service_mode():
    d = data()
    d["access"]["qinq"] = {"c_vlan_mode": "service", "services": {"internet": 10, "voice": 20}}
    v = access.plan(net_of(d)).vlans
    assert v[0]["services"] == {"internet": 10, "voice": 20}
    d["access"]["qinq"]["services"] = {}
    assert "QINQ-NO-SERVICES" in codes(d)


def test_option82_text_and_check():
    p = access.plan(net_of(data()))
    assert p.option82[0]["circuit_id"] == "olt1/pon0/1:1000.100"
    d = data()
    d["access"]["option82"] = {"circuit_id": "{node}-{n}", "remote_id": "bng-{svlan}"}
    assert access.plan(net_of(d)).option82[1] == {"node": "olt2", "circuit_id": "olt2-2", "remote_id": "bng-1001"}
    d = data()
    d["access"]["profiles"] = [p for p in d["access"]["profiles"] if p["auth"] == "pppoe"]
    assert "DHCP82-NO-IPOE" in codes(d)


def test_reference_errors_and_shares():
    d = data()
    d["access"]["bng"] = "nope"
    assert "ACCESS-BNG-MISSING" in codes(d)
    d = data()
    d["access"]["access_nodes"] = [{"node": "ghost"}]
    assert "ACCESS-NODE-MISSING" in codes(d)
    d = data()
    d["access"]["profiles"][0]["share"] = 0.5
    assert "ACCESS-SHARE-SUM" in codes(d)
    d = data()
    d["access"]["access_nodes"] = [{"node": "olt1", "subscribers": 5000}]
    assert "ACCESS-SUBS-MISMATCH" in codes(d)


def test_stated_and_free_node_counts():
    d = data()
    d["access"]["access_nodes"] = [{"node": "olt1", "subscribers": 3000}, {"node": "olt2"}]
    assert [v["subscribers"] for v in access.plan(net_of(d)).vlans] == [3000, 1000]


def test_config_starting_point():
    cfg = "\n".join(access.plan(net_of(data())).config)
    assert "/ppp profile add name=basic rate-limit=50M/100M" in cfg and "max-sessions=6000" in cfg and "use-service-tag=yes" in cfg and "never run" in cfg


def test_cli_text_json_and_exit(tmp_path, capsys):
    assert main(["access", str(EX)]) == 0
    assert "19.5:1" in capsys.readouterr().out
    assert main(["access", str(EX), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["sessions"]["total"] == 3600
    d = data()
    d["access"]["max_sessions"] = 100
    f = tmp_path / "a.yaml"
    f.write_text(yaml.safe_dump(d))
    assert main(["access", str(f)]) == 1
    d = data()
    del d["access"]
    f.write_text(yaml.safe_dump(d))
    assert main(["access", str(f)]) == 2


def test_report_and_web_api():
    assert "## Access plan" in report_build(Net(load(str(EX))))
    out = webapi.analyze(EX.read_text())
    assert out["access"]["bandwidth"]["oversubscription"] == 19.5
    d = data()
    del d["access"]
    assert "access" not in webapi.analyze(yaml.safe_dump(d))


def test_ipv6_numbers_and_blocks():
    i = access.plan(net_of(data())).ipv6
    assert i["capacity"] == 65536 and i["subscribers"] == 4000 and i["networks_per_subscriber"] == 256
    assert [(b["node"], b["block"]) for b in i["blocks"]] == [("olt1", "2001:db8:100::/45"), ("olt2", "2001:db8:108::/45")]
    assert i["wan_links"] == 65536


def test_ipv6_blocks_are_aligned_and_do_not_overlap():
    import ipaddress
    d = data()
    d["access"]["subscribers"] = 5000
    d["access"]["access_nodes"] = [{"node": "olt1", "subscribers": 3000}, {"node": "olt2", "subscribers": 2000}]
    bl = [ipaddress.ip_network(b["block"]) for b in access.plan(net_of(d)).ipv6["blocks"]]
    assert not bl[0].overlaps(bl[1]) and all(int(b.network_address) % b.num_addresses == 0 for b in bl)


def test_ipv6_share_scales_the_need():
    d = data()
    d["access"]["ipv6"]["enabled_share"] = 0.5
    assert access.plan(net_of(d)).ipv6["subscribers"] == 2000


def test_ipv6_checks():
    d = data()
    d["access"]["ipv6"]["pool"] = "2001:db8:100::/52"
    assert "IPV6-POOL-SMALL" in codes(d)
    d = data()
    d["access"]["ipv6"]["pool"] = "2001:db8:100::/48"
    d["access"]["subscribers"] = 200
    d["access"]["ipv6"]["pd_length"] = 56
    d["access"]["subscribers"] = 250
    assert "IPV6-POOL-TIGHT" in codes(d)
    d = data()
    d["access"]["ipv6"]["pd_length"] = 64
    assert "IPV6-PD-64" in codes(d)
    d["access"]["ipv6"]["pd_length"] = 58
    assert "IPV6-PD-NIBBLE" in codes(d)
    d = data()
    d["access"]["ipv6"]["pool"] = "fd00:1::/40"
    assert "IPV6-POOL-ULA" in codes(d)
    d["access"]["ipv6"]["pool"] = "3fff::/40"
    assert "IPV6-POOL-NOT-GLOBAL" not in codes(d)
    d["access"]["ipv6"]["pool"] = "ff00::/40"
    assert "IPV6-POOL-NOT-GLOBAL" in codes(d)
    d = data()
    d["access"]["ipv6"]["wan_pool"] = "2001:db8:200::/56"
    assert "IPV6-WAN-POOL-SMALL" in codes(d)
    del d["access"]["ipv6"]["wan_pool"]
    assert "IPV6-NO-WAN-POOL" in codes(d)
    d = data()
    d["access"]["ipv6"]["enabled_share"] = 0.5
    del d["access"]["cgnat"]
    assert "IPV6-NO-CGNAT" in codes(d)


def test_ipv6_model_rules():
    for bad in ("10.0.0.0/8", "nope", "2001:db8::1/40"):
        d = data()
        d["access"]["ipv6"]["pool"] = bad
        with pytest.raises(Exception):
            from_dict(d)
    d = data()
    d["access"]["ipv6"]["pd_length"] = 40
    with pytest.raises(Exception):
        from_dict(d)


def test_radius_numbers():
    r = access.plan(net_of(data())).radius
    assert r["sessions"] == 3600 and r["login_storm_per_s"] == 30.0 and r["accounting_per_s"] == 12.0
    assert r["capacity_all_up"] == 400 and r["capacity_one_down"] == 200


def test_radius_checks():
    d = data()
    d["access"]["radius"]["capacity_rps"] = 10
    assert [x.level for x in validate(from_dict(d)) if x.code == "RADIUS-STORM"] == ["error"]
    d["access"]["radius"]["capacity_rps"] = 25
    assert [x.level for x in validate(from_dict(d)) if x.code == "RADIUS-STORM"] == ["warning"]
    d = data()
    d["access"]["radius"]["servers"] = ["radius1"]
    assert "RADIUS-SINGLE" in codes(d)
    d["access"]["radius"]["servers"] = ["ghost"]
    assert "RADIUS-SERVER-MISSING" in codes(d)
    d = data()
    del d["access"]["radius"]["capacity_rps"]
    d["access"]["radius"]["coa"] = False
    d["access"]["radius"]["interim_update_s"] = 30
    assert {"RADIUS-NO-CAPACITY", "RADIUS-NO-COA", "RADIUS-INTERIM-FAST"} <= codes(d)


def test_config_has_ipv6_and_radius_lines():
    cfg = "\n".join(access.plan(net_of(data())).config)
    assert "/ipv6 pool add name=pd-pool prefix=2001:db8:100::/40 prefix-length=56" in cfg and "/radius incoming set accept=yes" in cfg and "interim-update=300s" in cfg
    d = data()
    d["access"]["radius"]["coa"] = False
    assert "incoming" not in "\n".join(access.plan(net_of(d)).config)


def test_report_has_ipv6_and_radius():
    r = report_build(Net(load(str(EX))))
    assert "2001:db8:100::/45" in r and "login storm" in r


def test_limits_finds_the_first_wall():
    lim = access.limits(net_of(data()))
    assert lim["max_subscribers"] and lim["max_subscribers"] > 4000
    n = lim["max_subscribers"]
    from topolab.access import _errors_at
    assert _errors_at(net_of(data()), n) == [] and _errors_at(net_of(data()), n + 1) == lim["first_limit"] and lim["first_limit"]


def test_limits_move_with_the_plan():
    base = access.limits(net_of(data()))["max_subscribers"]
    d = data()
    d["links"][0]["bandwidth_mbps"] = 400000
    d["access"]["max_sessions"] = 600000
    d["access"]["cgnat"]["public_pools"] = ["203.0.113.0/24", "198.51.100.0/24", "192.0.2.0/24"]
    assert access.limits(net_of(d))["max_subscribers"] > base


def test_limits_cli(capsys):
    assert main(["access", str(EX), "--limits"]) == 0
    assert "limits:" in capsys.readouterr().out
    assert main(["access", str(EX), "--limits", "--json"]) == 0
    assert "max_subscribers" in json.loads(capsys.readouterr().out)["limits"]


def test_limits_when_already_over(tmp_path):
    d = data()
    d["access"]["max_sessions"] = 100
    lim = access.limits(net_of(d))
    assert lim["max_subscribers"] is None and "ACCESS-BNG-SESSIONS" in lim["first_limit"]
