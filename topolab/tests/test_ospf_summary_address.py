"""OSPF external route summarisation on the router that redistributes (`summary_address`)."""
import ipaddress

import pytest
from pydantic import ValidationError

from conftest import build
from test_bgp import router
from topolab import nativecfg
from topolab.checks import validate
from topolab.model import Ospf
from topolab.routing import Router


def topo(summary=(), statics=("10.50.0.0/24", "10.50.1.0/24", "10.60.0.0/24"), redistribute=("static",), tag=None):
    asbr = router("A", [("e", "172.16.0.1/30")], ospf={"enabled": True, "networks": ["172.16.0.0/30"], "redistribute": list(redistribute), "summary_address": list(summary),
                                                        **({"redistribute_tag": tag} if tag is not None else {})},
                  routes=[{"prefix": p, "discard": True} for p in statics])
    far = router("R", [("e", "172.16.0.2/30")], ospf={"enabled": True})
    return build([asbr, far], [{"a": "A:e", "b": "R:e"}])


def ospf_routes(net, node):
    return {str(r.net): r for r in Router(net.state()).rib[node] if r.src == "ospf"}


def test_without_a_summary_every_external_route_is_carried():
    assert set(ospf_routes(topo(), "R")) == {"10.50.0.0/24", "10.50.1.0/24", "10.60.0.0/24"}


def test_summary_replaces_the_routes_inside_it_only():
    got = ospf_routes(topo(["10.50.0.0/16"]), "R")
    assert set(got) == {"10.50.0.0/16", "10.60.0.0/24"}
    assert got["10.50.0.0/16"].kind == "external"                    # still an external route
    got = ospf_routes(topo(["10.0.0.0/8"]), "R")
    assert set(got) == {"10.0.0.0/8"}


def test_a_summary_that_covers_nothing_is_not_advertised():
    assert set(ospf_routes(topo(["192.168.0.0/16"]), "R")) == {"10.50.0.0/24", "10.50.1.0/24", "10.60.0.0/24"}


def test_summary_does_not_touch_internal_routes():
    got = ospf_routes(topo(["172.16.0.0/16"]), "R")
    assert "172.16.0.0/16" not in got and "10.50.0.0/24" in got


def test_the_summary_gets_the_configured_tag():
    got = ospf_routes(topo(["10.50.0.0/16"], tag=77), "R")
    assert got["10.50.0.0/16"].tag == 77
    assert got["10.60.0.0/24"].tag == 77                            # the router stamps every external route it originates


def test_checks():
    def c(net):
        return {d.code for d in validate(net.t)}
    assert not {"OSPF-SUMMARY-UNUSED", "OSPF-SUMMARY-NO-REDISTRIBUTE", "OSPF-SUMMARY-SAME"} & c(topo(["10.50.0.0/16"]))
    assert "OSPF-SUMMARY-UNUSED" in c(topo(["192.168.0.0/16"]))
    assert "OSPF-SUMMARY-NO-REDISTRIBUTE" in c(topo(["10.50.0.0/16"], redistribute=()))
    assert "OSPF-SUMMARY-SAME" in c(topo(["10.60.0.0/24"], statics=("10.60.0.0/24",)))


def test_prefix_validation():
    with pytest.raises(ValidationError):
        Ospf(summary_address=["not-a-prefix"])
    assert Ospf(summary_address=["10.50.0.1/16"]).summary_address == ["10.50.0.0/16"]


def test_config_output():
    n = topo(["10.50.0.0/16"])
    assert " summary-address 10.50.0.0/16" in nativecfg.generate(n.t, "A", "linux").text()
    assert any("summary_address" in x for x in nativecfg.generate(n.t, "A", "vyos").notes)
    assert any("summary_address" in x for x in nativecfg.generate(n.t, "A", "routeros").notes)


def test_shipped_example():
    import os
    from topolab.loader import load
    from topolab.net import Net
    net = Net(load(os.path.join(os.path.dirname(__file__), "..", "examples", "ospf-summary-address.topology.yaml")))
    assert set(ospf_routes(net, "core")) == {"10.50.0.0/16", "10.60.0.0/24"}
    assert not [d for d in validate(net.t) if d.level in ("error", "warning")]
