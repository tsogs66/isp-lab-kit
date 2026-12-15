import yaml

from topolab import design, stackplan, stacks
from topolab.cli import main
from topolab.loader import from_dict
from topolab.net import Net
from topolab.reach import resolve_intents

LABS = ("homelab", "smarthome", "media", "ai", "dev", "netlab", "cyberlab", "voip", "privacy", "gaming")


def test_the_requested_lab_types_exist_with_hardware_advice():
    for n in LABS:
        assert n in stackplan.PROFILES and stackplan.HARDWARE[n], n
    assert len(stacks.SERVICES) >= 95


def test_every_lab_has_the_containers_it_needs():
    assert {"jellyfin", "immich", "truenas", "sonarr"} <= set(stackplan.profile_services("media"))
    assert {"gpu-vm", "ollama", "open-webui", "qdrant"} <= set(stackplan.profile_services("ai"))
    assert {"homeassistant", "pihole", "vaultwarden", "nextcloud"} <= set(stackplan.profile_services("homelab"))
    assert {"kali", "security-onion", "juice-shop"} <= set(stackplan.profile_services("cyberlab"))
    assert {"k3s", "registry", "minio"} <= set(stackplan.profile_services("dev"))


def test_no_builtin_profile_has_port_conflicts():
    for n in stackplan.PROFILES:
        assert stackplan.plan(stackplan.profile_services(n)).conflicts == [], n


def test_resolve_combines_adds_and_removes():
    ids = stackplan.resolve(["homelab,media"], None, ["kali"], ["pihole,sonarr"])
    assert "jellyfin" in ids and "vaultwarden" in ids and "kali" in ids
    assert "pihole" not in ids and "sonarr" not in ids
    assert len(ids) == len(set(ids))
    assert stackplan.resolve(None, "pbs,truenas", [], ["pbs"]) == ["truenas"]
    assert stackplan.resolve(None) == stackplan.profile_services("ultimate")
    for bad in (lambda: stackplan.resolve(["nope"]), lambda: stackplan.resolve(["ai"], None, ["nope"]), lambda: stackplan.resolve(["ai"], None, [], ["nope"])):
        try:
            bad()
        except KeyError:
            pass
        else:
            raise AssertionError


def test_gpu_is_flagged_and_compose_reserves_it():
    p = stackplan.plan(stackplan.profile_services("ai"))
    assert any("GPU" in n for n in p.notes)
    assert not any("GPU" in n for n in stackplan.plan(stackplan.profile_services("homelab")).notes)
    doc = yaml.safe_load(stackplan.compose(stackplan.profile_services("ai")))
    dev = doc["services"]["ollama"]["deploy"]["resources"]["reservations"]["devices"][0]
    assert dev["driver"] == "nvidia" and "gpu" in dev["capabilities"]
    assert "deploy" not in doc["services"]["qdrant"]


def test_publish_remaps_ports_and_avoids_clashes():
    doc = yaml.safe_load(stackplan.compose(["vaultwarden", "npm", "grafana", "gitea", "homepage"]))
    assert doc["services"]["vaultwarden"]["ports"] == ["8082:80/tcp"] and "80:80/tcp" in doc["services"]["npm"]["ports"]
    assert stackplan.docker_conflicts(["vaultwarden", "npm", "grafana", "gitea", "homepage"]) == []
    assert stacks.endpoints(stacks.get("gitea"))[0] == ("http", 3005, "tcp")
    assert stacks.endpoints(stacks.get("grafana"))[0] == ("http", 3000, "tcp")


def test_practice_containers_get_their_own_docker_host():
    p = stackplan.plan(stackplan.profile_services("cyberlab"))
    names = {g.name: g for g in p.guests}
    assert names["docker-lab"].holds == ["juice-shop", "dvwa"]
    assert "docker-host" not in names or not names["docker-host"].holds
    assert any("docker-lab" in n for n in p.notes)


def test_cyberlab_design_isolates_the_practice_vlan():
    text, notes = design.build(stackplan.profile_services("cyberlab"))
    t = from_dict(yaml.safe_load(text))
    assert "LAB" in {v.name for v in t.vlans}
    net = Net(t)
    st = net.state()
    assert {"lab-not-mgmt", "lab-not-users"} <= {i.name for i in resolve_intents(net)}
    assert all(st.reachable(i.from_, i.to, i.proto, i.port) == (i.expect == "reachable") for i in resolve_intents(net))
    assert st.reachable("kali", "docker-lab", "tcp", 3003) and st.reachable("kali", "metasploitable")   # attacker reaches targets inside the lab
    assert not st.reachable("kali", "sw") and not st.reachable("kali", "pc1")
    dl = next(n for n in t.nodes if n.name == "docker-lab")
    assert {s.port for s in dl.services} == {3003, 8084}


def test_voice_lab_gets_a_voice_vlan():
    t = from_dict(yaml.safe_load(design.build(stackplan.profile_services("voip"))[0]))
    assert "VOICE" in {v.name for v in t.vlans}


def test_cli_labs_build_and_combine(capsys, tmp_path):
    assert main(["stack", "labs"]) == 0
    out = capsys.readouterr().out
    assert "Multimedia lab" in out and "AI lab" in out and "[needs GPU]" in out
    assert main(["stack", "build", "media,ai", "--add", "kali", "--remove", "vllm", "--cores", "32", "--ram-gb", "256", "--disk-gb", "8000"]) == 0
    out = capsys.readouterr().out
    assert "Bill of materials" in out and "jellyfin" in out and "kali" in out and "vllm" not in out and "Hardware, AI lab" in out
    assert main(["stack", "build", "ai", "--ram-gb", "32"]) == 1          # does not fit
    assert main(["stack", "build", "zzz"]) == 2
    assert main(["stack", "build", "homelab", "--json"]) == 0 and '"services"' in capsys.readouterr().out
    assert main(["stack", "compose", "media,smarthome"]) == 0 and "jellyfin" in capsys.readouterr().out
    out = tmp_path / "lab.yaml"
    assert main(["stack", "design", "ai,homelab", "--remove", "gpu-vm", "-o", str(out)]) == 0
    assert main(["validate", str(out)]) == 0
    assert main(["blueprint", "media", "--add", "kali", "--ram-gb", "128"]) == 0 and "kali" in capsys.readouterr().out
