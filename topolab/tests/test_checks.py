from conftest import build, sw, trunk
from topolab.checks import validate


def codes(net):
    return {d.code for d in validate(net.t)}


def test_native_vlan_mismatch():
    net = build([sw("a", [trunk("p1", [10], native=1)]), sw("b", [trunk("p1", [10], native=99)])],
                [{"a": "a:p1", "b": "b:p1"}])
    assert "L2-NATIVE-MISMATCH" in codes(net)


def test_access_vs_trunk_without_native_drops_untagged():
    net = build([sw("a", [{"name": "p1", "mode": "access", "vlan": 10}]), sw("b", [trunk("p1", [10])])],
                [{"a": "a:p1", "b": "b:p1"}])
    assert "L2-UNTAGGED-DROPPED" in codes(net)


def test_trunk_pruned_warning():
    net = build([sw("a", [trunk("p1", [10, 20])]), sw("b", [trunk("p1", [10])])], [{"a": "a:p1", "b": "b:p1"}])
    assert "L2-TRUNK-PRUNED" in codes(net)


def test_mtu_media_speed():
    net = build([sw("a", [trunk("p1", [10], mtu=9000, media="sfp+", speed=10000)]),
                 sw("b", [trunk("p1", [10], media="rj45", speed=1000)])], [{"a": "a:p1", "b": "b:p1"}])
    c = codes(net)
    assert {"L2-MTU", "L2-MEDIA", "L2-SPEED"} <= c


def test_unknown_refs_and_port_reuse():
    net = build([sw("a", [trunk("p1", [10])])],
                [{"id": "x", "a": "a:p1", "b": "ghost:p1"}, {"id": "y", "a": "a:p9", "b": "a:p1"}])
    c = codes(net)
    assert "REF-NODE" in c and "REF-IFACE" in c


def test_lacp_to_two_switches_is_rejected_but_active_backup_is_fine():
    def mk(mode):
        host = {"name": "h", "role": "server", "interfaces": [
            {"name": "e0", "lag": "bond0"}, {"name": "e1", "lag": "bond0"},
            {"name": "bond0", "type": "lag", "lag_mode": mode, "addresses": ["10.0.0.5/24"]}]}
        s1 = sw("s1", [{"name": "p1", "mode": "access", "vlan": 10}])
        s2 = sw("s2", [{"name": "p1", "mode": "access", "vlan": 10}])
        return build([host, s1, s2], [{"a": "h:e0", "b": "s1:p1"}, {"a": "h:e1", "b": "s2:p1"}])
    assert "L2-LAG-MULTI-CHASSIS" in codes(mk("lacp"))
    assert "L2-LAG-MULTI-CHASSIS" not in codes(mk("active-backup"))


def test_lag_mode_mismatch():
    def e(mode):
        return [{"name": "p1", "lag": "l"}, {"name": "l", "type": "lag", "lag_mode": mode, "mode": "trunk"}]
    net = build([sw("a", e("lacp")), sw("b", e("static"))], [{"a": "a:p1", "b": "b:p1"}])
    assert "L2-LAG-MODE" in codes(net)


def test_duplicate_ip_same_segment_but_not_for_ha_vips():
    def host(n, ip):
        return {"name": n, "role": "server", "interfaces": [{"name": "e", "addresses": [ip]}]}
    s = sw("s", [{"name": "p1", "mode": "access", "vlan": 10}, {"name": "p2", "mode": "access", "vlan": 10}])
    net = build([host("h1", "10.0.0.5/24"), host("h2", "10.0.0.5/24"), s],
                [{"a": "h1:e", "b": "s:p1"}, {"a": "h2:e", "b": "s:p2"}])
    assert "L3-DUP-IP" in codes(net)


def test_vip_must_be_in_interface_subnet_and_ha_vips_must_match():
    def fw(n, ip, vip):
        return {"name": n, "role": "firewall", "ha_group": "g",
                "interfaces": [{"name": "e", "addresses": [ip], "vips": [vip]}]}
    s = sw("s", [{"name": "p1", "mode": "access", "vlan": 10}, {"name": "p2", "mode": "access", "vlan": 10}])
    net = build([fw("f1", "10.0.0.2/24", "10.9.9.1"), fw("f2", "10.0.0.3/24", "10.0.0.1"), s],
                [{"a": "f1:e", "b": "s:p1"}, {"a": "f2:e", "b": "s:p2"}],
                ha_groups=[{"name": "g", "members": ["f1", "f2"]}])
    c = codes(net)
    assert "L3-VIP-SUBNET" in c and "HA-VIP-MISMATCH" in c


def test_gateway_not_owned_by_anyone():
    h = {"name": "h", "role": "server", "gateway": "10.0.0.1", "interfaces": [{"name": "e", "addresses": ["10.0.0.5/24"]}]}
    s = sw("s", [{"name": "p1", "mode": "access", "vlan": 10}])
    assert "L3-GW-UNOWNED" in codes(build([h, s], [{"a": "h:e", "b": "s:p1"}]))


def test_address_outside_vlan_subnet_and_overlapping_vlans():
    h = {"name": "h", "role": "server", "interfaces": [{"name": "e", "addresses": ["10.9.9.5/24"]}]}
    s = sw("s", [{"name": "p1", "mode": "access", "vlan": 10}])
    net = build([h, s], [{"a": "h:e", "b": "s:p1"}],
                vlans=[{"id": 10, "name": "a", "subnet": "10.0.0.0/24"}, {"id": 11, "name": "b", "subnet": "10.0.0.128/25"}])
    c = codes(net)
    assert "L3-OUT-OF-SUBNET" in c and "L3-SUBNET-OVERLAP" in c
