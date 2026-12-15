import yaml

from topolab import design, stackplan
from topolab.checks import validate
from topolab.cli import main
from topolab.loader import from_dict
from topolab.net import Net
from topolab.reach import resolve_intents


def load(profile):
    text, notes = design.build(stackplan.profile_services(profile))
    return text, notes, from_dict(yaml.safe_load(text))


def holds(net):
    st = net.state()
    return {i.name: st.reachable(i.from_, i.to, i.proto, i.port) == (i.expect == "reachable") for i in resolve_intents(net)}


def test_every_profile_designs_to_a_clean_topology():
    for p in stackplan.PROFILES:
        _, _, t = load(p)
        bad = [d for d in validate(t) if d.level in ("error", "warning")]
        assert not bad, (p, [(d.code, d.message) for d in bad])


def test_the_generated_rules_do_what_the_intents_say():
    for p in ("ultimate", "nas", "remote", "isp-lab"):
        _, _, t = load(p)
        res = holds(Net(t))
        assert res and all(res.values()), (p, [k for k, v in res.items() if not v])


def test_ultimate_has_the_expected_shape():
    text, notes, t = load("ultimate")
    names = {n.name for n in t.nodes}
    assert {"internet", "fw", "sw", "pc1", "truenas", "docker-host", "netbox", "pbs"} <= names
    assert {"pfsense", "frr"}.isdisjoint(names) and any("not placed" in n for n in notes)
    assert {v.name for v in t.vlans} >= {"LAN", "MGMT", "SERVICES", "STORAGE"}
    fw = next(n for n in t.nodes if n.name == "fw")
    assert [(p.proto, p.port) for p in fw.port_forwards] == [("udp", 51820)]
    assert not [d for d in validate(t) if d.code == "DNAT-RISKY-PORT"]
    dh = next(n for n in t.nodes if n.name == "docker-host")
    assert len({(s.port, s.proto) for s in dh.services}) == len(dh.services)


def test_storage_vlan_is_cut_off_but_serves_users():
    net = Net(load("nas")[2])
    st = net.state()
    assert st.reachable("pc1", "truenas", "tcp", 445) and not st.reachable("truenas", "internet")
    assert not st.reachable("pc1", "sw")


def test_no_file_server_means_no_file_intents():
    t = design.build(["librenms", "toolbox"])[0]
    names = {i["name"] for i in yaml.safe_load(t)["intents"]}
    assert "users-file-share" not in names and "toolbox-manages-switch" in names


def test_unknown_service_and_cli(tmp_path, capsys):
    try:
        design.build(["nope"])
    except KeyError:
        pass
    else:
        raise AssertionError
    out = tmp_path / "lab.yaml"
    assert main(["stack", "design", "remote", "-o", str(out)]) == 0
    assert main(["validate", str(out)]) == 0
    assert main(["stack", "design", "zzz"]) == 2


def test_a_dmz_guest_gets_a_dmz_vlan_that_cannot_reach_management():
    text, _ = design.build(["openvpn", "truenas", "toolbox"])
    t = from_dict(yaml.safe_load(text))
    assert "DMZ" in {v.name for v in t.vlans}
    res = holds(Net(t))
    assert res["dmz-not-mgmt"] and all(res.values())
    assert not Net(t).state().reachable("openvpn", "truenas", "tcp", 445)
