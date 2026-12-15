"""OSPF areas: adjacency needs the same area, inter-area traffic crosses area 0 through an ABR, intra-area beats inter-area."""
from conftest import build
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.nativecfg import generate
from topolab.routing import Router


def r(name, ifs, **ospf):
    return {"name": name, "role": "router", "ospf": ospf,
            "interfaces": [{"name": n, "addresses": [a], **({"ospf_cost": c} if c else {})} for n, a, c in ifs]}


def host(name, ip, gw):
    return {"name": name, "role": "server", "gateway": gw, "interfaces": [{"name": "e", "addresses": [ip]}]}


def rib(net, node):
    return {(str(x.net), x.via): x.metric for x in Router(net.state()).rib[node] if x.src == "ospf"}


def codes(d):
    return {x.code for x in validate(from_dict(d))}


def chain():
    """h1 - a(area 1) -- abr(area 1 | area 0) -- c(area 0) - h2.   10.0.1.0/30 is area 1, 10.0.2.0/30 is area 0."""
    a = r("a", [("lan", "10.1.0.1/24", 0), ("up", "10.0.1.1/30", 0)], area="1")
    abr = r("abr", [("d", "10.0.1.2/30", 0), ("u", "10.0.2.1/30", 0)], areas=[{"id": "0", "networks": ["10.0.2.0/30"]}], area="1")
    c = r("c", [("d", "10.0.2.2/30", 0), ("lan", "10.2.0.1/24", 0)])
    nodes = [host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.2.0.2/24", "10.2.0.1"), a, abr, c]
    links = [{"a": "h1:e", "b": "a:lan"}, {"a": "a:up", "b": "abr:d"}, {"a": "abr:u", "b": "c:d"}, {"a": "c:lan", "b": "h2:e"}]
    return {"nodes": nodes, "links": links}


def test_default_area_is_the_backbone_and_nothing_changes():
    d = chain()
    for n in d["nodes"]:
        if n.get("ospf") is not None:
            n["ospf"] = {}
    assert build(**d).state().probe("h1", "h2").ok


def test_inter_area_routes_cross_the_abr():
    net = build(**chain())
    assert ("10.2.0.0/24", "10.0.1.2") in rib(net, "a")            # a learns the backbone LAN through the ABR
    assert ("10.1.0.0/24", "10.0.2.1") in rib(net, "c")
    assert net.state().probe("h1", "h2").ok


def test_without_an_abr_the_areas_stay_apart():
    d = chain()
    next(n for n in d["nodes"] if n["name"] == "abr")["ospf"] = {"area": "1"}      # abr is now area 1 only: no ABR
    assert not build(**d).state().probe("h1", "h2").ok
    assert "OSPF-AREA-NO-ABR" in codes(d) or "OSPF-AREA-MISMATCH" in codes(d)


def test_area_mismatch_on_a_shared_subnet_is_reported_and_blocks_the_adjacency():
    d = chain()
    next(n for n in d["nodes"] if n["name"] == "c")["ospf"] = {"area": "5"}
    assert "OSPF-AREA-MISMATCH" in codes(d)
    assert ("10.2.0.0/24", "10.0.1.2") not in rib(build(**d), "a")


def test_intra_area_route_beats_a_cheaper_inter_area_path():
    """a and x are both in area 1 over an expensive direct link (cost 100). The detour a-abr-core-x is much cheaper but inter-area."""
    a = r("a", [("p", "10.0.1.1/30", 100), ("q", "10.0.2.1/30", 0)], area="1")
    x = r("x", [("p", "10.0.1.2/30", 100), ("lan", "10.9.0.1/24", 0), ("z", "10.0.4.2/30", 0)], areas=[{"id": "0", "networks": ["10.0.4.0/30"]}], area="1")
    abr = r("abr", [("d", "10.0.2.2/30", 0), ("u", "10.0.3.1/30", 0)], areas=[{"id": "0", "networks": ["10.0.3.0/30"]}], area="1")
    core = r("core", [("d", "10.0.3.2/30", 0), ("z", "10.0.4.1/30", 0)])
    d = {"nodes": [a, x, abr, core, host("h9", "10.9.0.2/24", "10.9.0.1")],
         "links": [{"a": "x:lan", "b": "h9:e"}, {"a": "a:p", "b": "x:p"}, {"a": "a:q", "b": "abr:d"}, {"a": "abr:u", "b": "core:d"}, {"a": "core:z", "b": "x:z"}]}
    got = rib(build(**d), "a")
    assert ("10.9.0.0/24", "10.0.1.2") in got and ("10.9.0.0/24", "10.0.2.2") not in got      # intra-area (direct) wins despite the cost


def test_area_ids_are_normalised():
    d = chain()
    next(n for n in d["nodes"] if n["name"] == "c")["ospf"] = {"area": "0.0.0.0"}
    assert build(**d).state().probe("h1", "h2").ok
    t = from_dict(d)
    assert next(n for n in t.nodes if n.name == "c").ospf.area == "0"


def test_native_config_uses_the_area():
    t = from_dict(chain())
    assert "set protocols ospf area 1 network 10.1.0.0/24" in str(generate(t, "a", "vyos").__dict__)
    assert " network 10.0.2.0/30 area 0" in str(generate(t, "abr", "linux").__dict__)
    ros = str(generate(t, "a", "routeros").__dict__)
    assert "area-id=0.0.0.1" in ros and "area=area1" in ros


def test_ospf_areas_example():
    from pathlib import Path

    import jsonschema
    import yaml

    from topolab.loader import load
    from topolab.model import json_schema
    from topolab.net import Net
    from topolab.reach import run_scenarios

    f = Path(__file__).parent.parent / "examples" / "ospf-areas.topology.yaml"
    jsonschema.validate(yaml.safe_load(f.read_text()), json_schema())
    t = load(f)
    assert [str(d) for d in validate(t) if d.level != "info"] == []
    net = Net(t)
    assert net.state().probe("pc1", "pc2").path == ["pc1", "branch1", "abr1", "core", "abr2", "branch2", "pc2"]   # across area 0
    got = {(str(x.net), x.via) for x in Router(net.state()).rib["branch1"] if x.src == "ospf"}
    assert ("10.2.0.0/24", "10.1.1.1") in got and ("0.0.0.0/0", "10.1.1.1") in got       # inter-area and external
    assert all(r.passed for r in run_scenarios(net))


def test_routes_table_labels_intra_inter_and_external_routes():
    from pathlib import Path

    from topolab.loader import load
    from topolab.net import Net

    f = Path(__file__).parent.parent / "examples" / "ospf-areas.topology.yaml"
    rows = {r["prefix"]: r for r in Router(Net(load(f)).state()).table("branch1")}
    assert rows["10.1.0.0/24"]["code"] == "C"
    assert rows["10.2.0.0/24"]["code"] == "O IA" and rows["10.2.0.0/24"]["kind"] == "inter"
    assert rows["0.0.0.0/0"]["code"] == "O E2" and rows["0.0.0.0/0"]["kind"] == "external"


def test_routes_inside_the_area_are_plain_o():
    net = build(**chain())
    rows = {r["prefix"]: r["code"] for r in Router(net.state()).table("a")}
    assert rows["10.0.2.0/30"] == "O IA" and rows["10.2.0.0/24"] == "O IA"
    d = chain()
    for n in d["nodes"]:
        if n.get("ospf") is not None:
            n["ospf"] = {}
    rows = {r["prefix"]: r["code"] for r in Router(build(**d).state()).table("a")}
    assert rows["10.2.0.0/24"] == "O"


def stub_example(branch1=True, abr1=True):
    from pathlib import Path

    import yaml

    d = yaml.safe_load((Path(__file__).parent.parent / "examples" / "ospf-areas.topology.yaml").read_text())
    for n in d["nodes"]:
        if (n["name"] == "branch1" and branch1) or (n["name"] == "abr1" and abr1):
            n["ospf"]["stub_areas"] = ["1"]
    return d


def test_stub_area_drops_externals_and_gets_a_default_from_the_abr():
    net = build(**stub_example())
    got = {r["prefix"]: r for r in Router(net.state()).table("branch1")}
    assert got["0.0.0.0/0"]["code"] == "O IA" and got["0.0.0.0/0"]["via"] == "10.1.1.1"      # the ABR's default, not the core's external one
    assert got["0.0.0.0/0"]["metric"] == 11                                                  # one hop (10) + the ABR's default cost of 1
    assert got["10.2.0.0/24"]["code"] == "O IA"                                              # ordinary inter-area routes still arrive
    core = {r["prefix"]: r["code"] for r in Router(net.state()).table("abr2")}
    assert core["0.0.0.0/0"] == "O E2"                                                       # other areas still see the external default
    assert net.state().probe("pc1", "pc2").ok


def test_stub_flag_must_match_on_both_routers():
    d = stub_example(abr1=False)                              # branch1 says stub, abr1 does not
    assert "OSPF-STUB-MISMATCH" in codes(d)
    assert not build(**d).state().probe("pc1", "pc2").ok      # no adjacency, so branch1 is cut off


def test_the_backbone_cannot_be_a_stub():
    import pytest

    from topolab.loader import TopologyError

    d = stub_example()
    d["nodes"][0]["ospf"]["stub_areas"] = ["0"]
    with pytest.raises(TopologyError):
        from_dict(d)


def test_native_config_marks_the_stub_area():
    t = from_dict(stub_example())
    assert "set protocols ospf area 1 area-type stub" in str(generate(t, "branch1", "vyos").__dict__)
    assert " area 1 stub" in str(generate(t, "abr1", "linux").__dict__)
    assert "type=stub" in str(generate(t, "branch1", "routeros").__dict__)
