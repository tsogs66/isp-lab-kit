"""BGP: large communities, as_override and local_as (with replace-as / no-prepend)."""
import ipaddress

import pytest
from pydantic import ValidationError

from conftest import build
from test_bgp import host, router
from test_bgp_policy import cfg, chain
from topolab.checks import validate
from topolab.model import BgpNeighbor
from topolab.routing import Router

PFX = "10.1.0.0/24"
UP = "10.9.0.0/24"


def best(nodes, links, node, pfx):
    return Router(build(nodes, links).state()).bgp_best.get(node, {}).get(ipaddress.ip_network(pfx))


def with_up_net(nodes):
    next(n for n in nodes if n["name"] == "up")["bgp"]["networks"] = [UP]
    return nodes


# ---------------------------------------------------------------- large communities
def test_large_community_syntax():
    BgpNeighbor(peer="10.0.0.1", remote_as=1, community=["65001:1:2", "65001:80"], import_deny_communities=["4200000001:7:8"])
    for bad in ("65001:1:2:3", "65001:x:2", "1::2"):
        with pytest.raises(ValidationError):
            BgpNeighbor(peer="10.0.0.1", remote_as=1, community=[bad])


def test_large_community_is_carried_and_denied():
    nodes, links = chain(cust={"community": ["65001:1:2"]})
    assert "65001:1:2" in best(nodes, links, "isp", PFX)[6]
    nodes, links = chain(cust={"community": ["65001:1:2"]}, isp={"down": {"import_deny_communities": ["65001:1:2"]}})
    assert best(nodes, links, "isp", PFX) is None
    nodes, links = chain(cust={"community": ["65001:1:2"]}, isp={"down": {"import_deny_communities": ["65001:1:3"]}})
    assert best(nodes, links, "isp", PFX) is not None


def test_large_community_local_pref_and_scrub():
    nodes, links = chain(cust={"community": ["65001:1:2"]}, isp={"up": {"community_scrub": True}})
    nodes[1]["bgp"]["community_local_pref"] = {"65001:1:2": 50}
    assert not best(nodes, links, "up", PFX)[6]                                 # scrubbed on the way to the upstream
    assert not [d for d in validate(build(nodes, links).t) if d.code == "BGP-COMMUNITY-UNUSED"]


def test_large_community_in_native_config():
    nodes, links = chain(cust={"community": ["65001:1:2", "65001:80"]}, isp={"down": {"import_deny_communities": ["65001:1:2"]}})
    c = cfg(nodes, links, "cust", "vyos")
    assert "set large-community '65001:1:2'" in c and "set community '65001:80'" in c
    f = cfg(nodes, links, "cust", "linux")
    assert " set large-community 65001:1:2" in f and " set community 65001:80" in f
    iv, ifr = cfg(nodes, links, "isp", "vyos"), cfg(nodes, links, "isp", "linux")
    assert "large-community-list DCI" in iv and "bgp large-community-list standard DCI" in ifr


# ---------------------------------------------------------------- as_override
def sites(override):
    """site1 (AS65001) -- isp (AS100) -- site2 (AS65001): the same customer AS on both sides of one provider."""
    s1 = router("s1", [("lan", "10.1.0.1/24"), ("x", "10.0.1.2/30")], {"asn": 65001, "networks": [PFX], "neighbors": [{"peer": "10.0.1.1", "remote_as": 100}]})
    s2 = router("s2", [("lan", "10.2.0.1/24"), ("x", "10.0.2.2/30")], {"asn": 65001, "networks": ["10.2.0.0/24"],
                                                                         "neighbors": [{"peer": "10.0.2.1", "remote_as": 100, "allow_as_in": 0}]})
    isp = router("isp", [("a", "10.0.1.1/30"), ("b", "10.0.2.1/30")],
                 {"asn": 100, "neighbors": [{"peer": "10.0.1.2", "remote_as": 65001}, {"peer": "10.0.2.2", "remote_as": 65001, "as_override": override}]})
    nodes = [s1, s2, isp, host("h1", "10.1.0.2/24", "10.1.0.1"), host("h2", "10.2.0.2/24", "10.2.0.1")]
    links = [{"a": "s1:lan", "b": "h1:e"}, {"a": "s2:lan", "b": "h2:e"}, {"a": "s1:x", "b": "isp:a"}, {"a": "s2:x", "b": "isp:b"}]
    return nodes, links


def test_same_as_at_two_sites_is_a_loop_without_override():
    assert best(*sites(False), "s2", PFX) is None


def test_as_override_lets_the_second_site_learn_it():
    got = best(*sites(True), "s2", PFX)
    assert got is not None and got[0] == (100, 100)          # the customer's own AS was replaced by the provider's
    assert Router(build(*sites(True)).state()).bgp_best["s2"]


def test_as_override_on_ibgp_is_flagged():
    nodes, links = chain()
    nodes[1]["bgp"]["neighbors"][0]["remote_as"] = 100
    nodes[1]["bgp"]["neighbors"][0]["as_override"] = True
    assert any(d.code == "BGP-EBGP-ONLY-OPTION" and "as_override" in d.message for d in validate(build(nodes, links).t))


# ---------------------------------------------------------------- local_as
def migrating(down=None, cust=None):
    """The provider presents AS300 to the customer (an old AS number kept during a migration); the customer is configured against AS300."""
    nodes, links = chain(cust={"remote_as": 300, **(cust or {})}, isp={"down": {"local_as": 300, **(down or {})}})
    return with_up_net(nodes), links


def test_session_needs_the_local_as_on_the_far_side():
    nodes, links = chain(isp={"down": {"local_as": 300}})
    assert best(nodes, links, "up", PFX) is None                  # customer still configures AS100: no session
    assert best(*migrating(), "isp", PFX) is not None


def test_local_as_is_put_in_front_of_what_is_received_and_sent():
    nodes, links = migrating()
    assert best(nodes, links, "isp", PFX)[0] == (300, 65001)       # received from the customer: AS300 first
    assert best(nodes, links, "up", PFX)[0] == (100, 300, 65001)   # and the provider's AS in front of that
    assert best(nodes, links, "cust", UP)[0] == (300, 100, 200)    # sent to the customer: local AS, then the real one


def test_local_as_no_prepend_and_replace():
    nodes, links = migrating(down={"local_as_no_prepend": True})
    assert best(nodes, links, "up", PFX)[0] == (100, 65001)
    nodes, links = migrating(down={"local_as_replace": True})
    assert best(nodes, links, "cust", UP)[0] == (300, 200)


def test_local_as_checks():
    nodes, links = chain()
    nodes[1]["bgp"]["neighbors"][0]["local_as_replace"] = True
    nodes[1]["bgp"]["neighbors"][1]["local_as"] = 100
    nodes[1]["bgp"]["neighbors"][1]["remote_as"] = 200
    d = {x.code for x in validate(build(nodes, links).t)}
    assert {"BGP-LOCAL-AS-OPTION", "BGP-LOCAL-AS-SAME"} <= d
    nodes, links = chain()
    nodes[1]["bgp"]["neighbors"][0]["remote_as"] = 100
    nodes[1]["bgp"]["neighbors"][0]["local_as"] = 7
    assert "BGP-LOCAL-AS-IBGP" in {x.code for x in validate(build(nodes, links).t)}


def test_migrating_pair_has_no_one_sided_error():
    nodes, links = migrating()
    assert not [d for d in validate(build(nodes, links).t) if d.code in ("BGP-ONE-SIDED", "BGP-ASN-MISMATCH")]


def test_local_as_and_override_in_native_config():
    nodes, links = migrating(down={"local_as_no_prepend": True, "local_as_replace": True, "as_override": True})
    v, f = cfg(nodes, links, "isp", "vyos"), cfg(nodes, links, "isp", "linux")
    assert "local-as 300 no-prepend replace-as" in v and "as-override" in v
    assert "local-as 300 no-prepend replace-as" in f and "as-override" in f
    nodes, links = chain()
    assert "local-as" not in cfg(nodes, links, "isp", "vyos") and "as-override" not in cfg(nodes, links, "isp", "linux")
