import yaml

from topolab import stackplan, stacks
from topolab.cli import main


def test_profiles_reference_real_services():
    for name, (_, _, ids) in stackplan.PROFILES.items():
        assert len(ids) == len(set(ids)), name
        for i in ids:
            assert i in stacks.SERVICES, (name, i)
    assert len(stackplan.PROFILES["ultimate"][2]) > 40


def test_plan_groups_docker_services_into_one_vm():
    p = stackplan.plan(["pfsense", "grafana", "prometheus", "toolbox"])
    names = [g.name for g in p.guests]
    assert names.count("docker-host") == 1
    dh = next(g for g in p.guests if g.name == "docker-host")
    assert dh.holds == ["grafana", "prometheus"] and dh.kind == "vm"
    assert dh.cores == 1 + 1 + 1 and dh.ram_mb == 1024 + 512 + 1024
    assert p.totals["docker_services"] == 2 and p.totals["guests"] == 3


def test_fit_against_host_size():
    ids = stackplan.profile_services("ultimate")
    small = stackplan.plan(ids, host_cores=4, host_ram_gb=16, host_disk_gb=500)
    assert not small.fits["ram"] and not small.fits["cpu"]
    big = stackplan.plan(ids, host_cores=64, host_ram_gb=512, host_disk_gb=20000)
    assert all(big.fits[k] for k in ("cpu", "ram", "disk"))


def test_docker_port_conflicts_found():
    c = stackplan.docker_conflicts(["pihole", "adguard"])
    assert any("53" in x for x in c)
    assert stackplan.docker_conflicts(["grafana", "uptime-kuma"]) == []
    assert stackplan.docker_conflicts(["tailscale", "pihole"]) == []   # host-network service publishes nothing


def test_unknown_ids_are_errors():
    for bad in (lambda: stackplan.plan(["nope"]), lambda: stackplan.profile_services("nope")):
        try:
            bad()
        except KeyError:
            pass
        else:
            raise AssertionError


def test_compose_is_valid_yaml_with_expected_services():
    txt = stackplan.compose(stackplan.profile_services("ultimate"))
    doc = yaml.safe_load(txt)
    svc = doc["services"]
    assert {"grafana", "prometheus", "wireguard", "tailscale", "npm"} <= set(svc)
    assert "netbox" not in svc and "guacamole" not in svc and "Not generated" in txt
    assert svc["tailscale"]["network_mode"] == "host" and "NET_ADMIN" in svc["tailscale"]["cap_add"]
    assert svc["wireguard"]["ports"] == ["51820:51820/udp", "51821:51821/tcp"]
    assert "grafana-data" in doc["volumes"] and "./prometheus.yml:/etc/prometheus/prometheus.yml:ro" in svc["prometheus"]["volumes"]
    assert yaml.safe_load(stackplan.compose(["pfsense"]))["services"] == {}


def test_cli_plan_exit_code_and_compose(capsys):
    assert main(["stack", "profiles"]) == 0 and "ultimate" in capsys.readouterr().out
    assert main(["stack", "plan", "nas", "--cores", "16", "--ram-gb", "64", "--disk-gb", "2000"]) == 0
    assert "Does it fit" in capsys.readouterr().out
    assert main(["stack", "plan", "ultimate", "--ram-gb", "16"]) == 1
    assert "TOO MUCH" in capsys.readouterr().out
    assert main(["stack", "plan", "--services", "pihole,adguard", "--json"]) == 0
    assert "conflicts" in capsys.readouterr().out
    assert main(["stack", "compose", "remote"]) == 0 and "wireguard" in capsys.readouterr().out
    assert main(["stack", "plan", "zzz"]) == 2
