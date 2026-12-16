"""OSPF network types and the DR/BDR election on shared subnets."""
import pytest
from pydantic import ValidationError

from conftest import build, sw
from test_bgp import host, router
from topolab import nativecfg
from topolab.checks import validate
from topolab.loader import from_dict
from topolab.routing import Router


def lan(prios=(1, 1, 1), kinds=("broadcast",) * 3, ids=(None, None, None), n=3):
    """n routers on one switch (10.0.0.0/24, .1 .2 .3). R1 also owns 192.168.1.0/24 behind a host link."""
    nodes = [sw("S", [{"name": f"p{i}", "mode": "access", "vlan": 1} for i in range(1, n + 1)], stp=False)]
    links = []
    for i in range(n):
        r = router(f"R{i + 1}", [("e", f"10.0.0.{i + 1}/24")], ospf={"enabled": True, **({"router_id": ids[i]} if ids[i] else {})})
        r["interfaces"][0].update(ospf_priority=prios[i], ospf_network=kinds[i])
        nodes.append(r)
        links.append({"a": f"R{i + 1}:e", "b": f"S:p{i + 1}"})
    nodes[1]["interfaces"].append({"name": "x", "addresses": ["192.168.1.1/24"]})
    nodes.append(host("h", "192.168.1.10/24", "192.168.1.1"))
    links.append({"a": "R1:x", "b": "h:e"})
    return build(nodes, links)


def codes(net):
    return {d.code: d for d in validate(net.t)}


def test_highest_priority_is_dr_then_next_is_bdr():
    net = lan(prios=(1, 200, 100))
    seg = Router(net.state()).ospf_segments()[0]
    assert Router.ospf_election(seg["routers"]) == ("R2", "R3")
    assert "R2" in codes(net)["OSPF-DR"].message and "BDR R3" in codes(net)["OSPF-DR"].message


def test_equal_priority_goes_to_the_highest_router_id():
    seg = Router(lan(ids=("1.1.1.1", "9.9.9.9", "5.5.5.5")).state()).ospf_segments()[0]
    assert Router.ospf_election(seg["routers"]) == ("R2", "R3")


def test_priority_zero_never_wins():
    seg = Router(lan(prios=(0, 0, 1)).state()).ospf_segments()[0]
    assert Router.ospf_election(seg["routers"]) == ("R3", None)
    assert "no BDR" in codes(lan(prios=(0, 0, 1)))["OSPF-DR"].message


def test_no_eligible_router_is_an_error_and_breaks_routing():
    net = lan(prios=(0, 0, 0))
    assert codes(net)["OSPF-NO-DR"].level == "error"
    rt = Router(net.state())
    assert not any(r.src == "ospf" for r in rt.rib["R3"])
    ok = Router(lan(prios=(0, 0, 1)).state())
    assert any(r.src == "ospf" and str(r.net) == "192.168.1.0/24" for r in ok.rib["R3"])


def test_network_type_mismatch_and_p2p_on_multiaccess():
    c = codes(lan(kinds=("point-to-point", "broadcast", "broadcast")))
    assert "OSPF-NETWORK-MISMATCH" in c
    c = codes(lan(kinds=("point-to-point",) * 3))
    assert "OSPF-P2P-MULTIACCESS" in c and "OSPF-NO-DR" not in c


def test_two_routers_as_broadcast_get_a_hint():
    assert "OSPF-P2P-HINT" in codes(lan(n=2))
    assert "OSPF-P2P-HINT" not in codes(lan(n=2, kinds=("point-to-point",) * 2))


def test_priority_range_and_type_are_validated():
    d = {"nodes": [router("R", [("e", "10.0.0.1/24")])], "links": []}
    d["nodes"][0]["interfaces"][0]["ospf_priority"] = 300
    with pytest.raises(Exception):
        from_dict(d)
    d["nodes"][0]["interfaces"][0].update(ospf_priority=1, ospf_network="nbma")
    with pytest.raises(Exception):
        from_dict(d)


def cfg(net, vendor):
    return nativecfg.generate(net.t, "R2", vendor).text()


def test_generated_config():
    net = lan(prios=(1, 200, 1), kinds=("broadcast", "point-to-point", "broadcast"))
    assert "ip ospf network point-to-point" in cfg(net, "linux") and "ip ospf priority 200" in cfg(net, "linux")
    v = cfg(net, "vyos")
    assert "network point-to-point" in v and "priority 200" in v
    r = cfg(net, "routeros")
    assert "type=ptp" in r and "priority=200" in r
    assert "priority" not in cfg(lan(), "vyos").split("OSPF")[-1].split("BGP")[0]


def test_example_validates():
    from pathlib import Path
    from topolab.loader import load
    from topolab.net import Net
    topo = load(Path(__file__).parent.parent / "examples" / "ospf-dr.topology.yaml")
    assert not [d for d in validate(topo) if d.level in ("error", "warning")]
    rt = Router(Net(topo).state())
    seg = rt.ospf_segments()
    lan_ = next(s for s in seg if len(s["routers"]) == 3)
    assert Router.ospf_election(lan_["routers"]) == ("core1", "core2")
