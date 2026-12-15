import re
import shutil
import subprocess

import pytest
import yaml

from conftest import build
from topolab import design, monitor, names, stackplan
from topolab.cli import main
from topolab.loader import from_dict, load

EX = "examples/isp-lab.topology.yaml"


def small():
    return build(nodes=[
        {"name": "internet", "role": "internet", "interfaces": [{"name": "e", "addresses": ["203.0.113.1/30"]}]},
        {"name": "r1.core", "role": "router", "kind": "vyos", "interfaces": [{"name": "e0", "addresses": ["10.0.0.1/24"], "vips": ["10.0.0.254"]}]},
        {"name": "sw", "role": "switch", "kind": "ovs", "interfaces": [{"name": "p1"}], "svis": [{"vlan": 10, "addresses": ["10.0.10.2/24"]}]},
        {"name": "web", "role": "server", "interfaces": [{"name": "e", "addresses": ["10.0.0.10/24", "fd00::10/64"]}]},
        {"name": "pc", "role": "client", "interfaces": [{"name": "e", "addresses": ["10.0.0.20/24"]}]},
        {"name": "ghost", "role": "server", "interfaces": [{"name": "e"}]},
    ], links=[]).t


def test_primary_address_skips_vips_prefers_v4_and_ignores_addressless_nodes():
    a = names.primary_addresses(small())
    assert a["r1.core"] == "10.0.0.1" and a["web"] == "10.0.0.10" and a["sw"] == "10.0.10.2" and "ghost" not in a


def test_prometheus_jobs_and_relabeling():
    doc = yaml.safe_load(monitor.prometheus(small(), "bb:9115", "snmp:9116"))
    jobs = {j["job_name"]: j for j in doc["scrape_configs"]}
    assert set(jobs) == {"icmp", "snmp", "node"}
    icmp = jobs["icmp"]
    targets = [t["targets"][0] for t in icmp["static_configs"]]
    assert "203.0.113.1" not in targets and "10.0.0.1" in targets and "10.0.0.20" in targets          # internet is not monitored
    assert icmp["metrics_path"] == "/probe" and icmp["params"] == {"module": ["icmp"]}
    assert icmp["relabel_configs"][-1] == {"target_label": "__address__", "replacement": "bb:9115"}
    assert sorted(t["targets"][0] for t in jobs["snmp"]["static_configs"]) == ["10.0.0.1", "10.0.10.2"]      # router and switch only
    assert [t["targets"][0] for t in jobs["node"]["static_configs"]] == ["10.0.0.10:9100"]                    # servers only
    assert jobs["snmp"]["relabel_configs"][-1]["replacement"] == "snmp:9116"


def test_smokeping_sections_are_valid_and_unique():
    t = monitor.smokeping(small())
    assert len(re.findall(r"^\*\*\* Targets \*\*\*$", t, re.M)) == 1 and "host = 10.0.0.1" in t and "203.0.113.1" not in t
    sections = re.findall(r"^\+\+ (\S+)$", t, re.M)
    assert len(sections) == len(set(sections)) and all(re.fullmatch(r"[-0-9a-zA-Z]+", s) for s in sections)
    assert "r1-core" in sections                 # the dot in the node name is not allowed in a section name


def test_oxidized_lists_only_devices_it_has_a_model_for():
    lines = [l for l in monitor.oxidized(small()).splitlines() if not l.startswith("#")]
    assert lines == ["r1.core:10.0.0.1:vyos:router"]
    ex = [l for l in monitor.oxidized(load(EX)).splitlines() if not l.startswith("#")]
    assert {"pf-main:192.168.11.3:pfsense:firewall", "mt-bng:10.21.0.4:routeros:bng"} <= set(ex)


def test_librenms_script_is_valid_sh_and_covers_network_devices_only(tmp_path):
    s = monitor.librenms(small())
    assert len(re.findall(r"^lnms device:add ", s, re.M)) == 2 and "10.0.0.20" not in s and "10.0.0.10" not in s
    if shutil.which("sh"):
        f = tmp_path / "l.sh"
        f.write_text(s)
        assert subprocess.run(["sh", "-n", str(f)], capture_output=True).returncode == 0


def test_ansible_inventory_groups_and_network_os():
    inv = yaml.safe_load(monitor.ansible(small()))["all"]["children"]
    assert set(inv) == {"routers", "switches", "servers", "clients"}
    assert inv["routers"]["hosts"]["r1.core"] == {"ansible_host": "10.0.0.1", "ansible_network_os": "vyos.vyos.vyos",
                                                  "ansible_connection": "ansible.netcommon.network_cli"}
    assert inv["servers"]["hosts"]["web"] == {"ansible_host": "10.0.0.10"}


def test_every_format_works_on_the_example_and_a_generated_lab():
    ex = load(EX)
    gen = from_dict(yaml.safe_load(design.build(stackplan.profile_services("noc"))[0]))
    for t in (ex, gen):
        for f in monitor.FORMATS:
            assert monitor.render(t, f).strip(), f
    with pytest.raises(ValueError):
        monitor.render(ex, "nagios")


def test_cli_export(tmp_path, capsys):
    for f in monitor.FORMATS:
        assert main(["export", EX, f]) == 0 and capsys.readouterr().out.strip()
    out = tmp_path / "p.yml"
    assert main(["export", EX, "prometheus", "-o", str(out)]) == 0 and "scrape_configs" in out.read_text()


def test_alert_rules_cover_devices_interfaces_and_latency_intents():
    t = small()
    t.intents = [from_dict({"nodes": [], "links": [], "intents": [{"name": "app path", "from": "pc", "to": "web", "max_rtt_ms": 40}]}).intents[0]]
    doc = yaml.safe_load(monitor.alerts(t))
    rules = {r["alert"]: r for r in doc["groups"][0]["rules"]}
    assert {"DeviceDown", "NetworkDeviceDown", "InterfaceDown", "Latency_app_path"} <= set(rules)
    assert rules["Latency_app_path"]["expr"].endswith("> 0.04") and 'node="web"' in rules["Latency_app_path"]["expr"]


def test_alert_rules_without_network_devices_or_targets():
    t = build(nodes=[{"name": "web", "role": "server", "interfaces": [{"name": "e", "addresses": ["10.0.0.10/24"]}]}], links=[]).t
    rules = yaml.safe_load(monitor.alerts(t))["groups"][0]["rules"]
    assert [r["alert"] for r in rules] == ["DeviceDown"]


def test_alerts_export_cli(tmp_path):
    out = tmp_path / "a.yml"
    assert main(["export", EX, "alerts", "-o", str(out)]) == 0
    assert "groups" in yaml.safe_load(out.read_text())
