from conftest import build, sw, trunk
from topolab.checks import validate
from topolab.reach import blast, run_scenarios
from topolab.stp import find_loops, run_stp


def test_ring_without_stp_is_an_error(triangle):
    net = triangle(stp=False)
    assert any(d.code == "STP-LOOP" and d.level == "error" for d in validate(net.t))
    assert find_loops(net)[0].unprotected == ["A", "B", "C"]


def test_ring_with_stp_blocks_exactly_one_link_on_the_worst_bridge(triangle):
    net = triangle(stp=True)
    r = run_stp(net)
    assert list(r.roots.values()) == ["A"]
    assert len(r.blocked) == 1
    ids, node, _ = r.blocked[0]
    assert ids == ["BC"] and node == "C"          # C has the worst bridge id
    codes = {d.code for d in validate(net.t)}
    assert "STP-LOOP-PROTECTED" in codes and "STP-LOOP" not in codes


def test_lacp_bundle_is_not_a_loop():
    def lag():
        return [{"name": "p1", "lag": "l"}, {"name": "p2", "lag": "l"},
                {"name": "l", "type": "lag", "lag_mode": "lacp", "mode": "trunk", "allowed": [10]}]
    net = build([sw("a", lag(), stp=False), sw("b", lag(), stp=False)],
                [{"a": "a:p1", "b": "b:p1"}, {"a": "a:p2", "b": "b:p2"}])
    assert find_loops(net) == []


def test_active_backup_bond_to_two_switches_is_not_a_loop():
    host = sw("h", [{"name": "n0", "lag": "b"}, {"name": "n1", "lag": "b"},
                    {"name": "b", "type": "lag", "lag_mode": "active-backup", "mode": "trunk", "allowed": [10]}], stp=False)
    s1 = sw("s1", [trunk("p1", [10]), trunk("isl", [10])], stp=False)
    s2 = sw("s2", [trunk("p1", [10]), trunk("isl", [10])], stp=False)
    net = build([host, s1, s2], [{"a": "h:n0", "b": "s1:p1"}, {"a": "h:n1", "b": "s2:p1"}, {"a": "s1:isl", "b": "s2:isl"}])
    assert find_loops(net) == []


def test_stp_partitions_a_vlan_only_carried_on_the_blocked_link():
    nodes = [sw("A", [trunk("p1", [10]), trunk("p2", [10])], prio=4096),
             sw("B", [trunk("p1", [10]), trunk("p2", [30])], prio=8192),
             sw("C", [trunk("p1", [30]), trunk("p2", [10])], prio=32768)]
    net = build(nodes, [{"id": "AB", "a": "A:p1", "b": "B:p1"}, {"id": "BC", "a": "B:p2", "b": "C:p1"},
                        {"id": "CA", "a": "C:p2", "b": "A:p2"}])
    assert any(d.code == "STP-VLAN-PARTITION" for d in validate(net.t))


def _dual_homed(second_link: bool, track: bool = True):
    h = {"name": "h", "role": "server", "gateway": "10.0.0.1", "interfaces": [{"name": "e", "addresses": ["10.0.0.5/24"]}]}
    s1 = sw("s1", [{"name": "p1", "mode": "access", "vlan": 10}, trunk("up", [10])], stp=False)
    s2 = sw("s2", [trunk("down", [10]), trunk("x", [10])], stp=False)
    r = lambda n, ip: {"name": n, "role": "router", "nat": ["wan"],
                       "routes": [{"prefix": "0.0.0.0/0", "via": "1.1.1.1" if n == "r1" else "1.1.1.5"}], "interfaces": [{"name": "lan", "addresses": [ip], "vips": ["10.0.0.1"]}, {"name": "wan", "addresses": ["1.1.1.%d/30" % (2 if n == "r1" else 6)]}], "ha_group": "g"}
    inet = {"name": "inet", "role": "internet", "interfaces": [{"name": "a", "addresses": ["1.1.1.1/30"]}, {"name": "b", "addresses": ["1.1.1.5/30"]}]}
    nodes = [h, s1, r("r1", "10.0.0.2/24"), r("r2", "10.0.0.3/24"), inet]
    s1["interfaces"] = [{"name": "p1", "mode": "access", "vlan": 10}, {"name": "p2", "mode": "access", "vlan": 10}, {"name": "p3", "mode": "access", "vlan": 10}]
    links = [{"id": "H", "a": "h:e", "b": "s1:p1"}, {"id": "R1", "a": "r1:lan", "b": "s1:p2"},
             {"id": "I1", "a": "r1:wan", "b": "inet:a"}]
    if second_link:
        links += [{"id": "R2", "a": "r2:lan", "b": "s1:p3"}, {"id": "I2", "a": "r2:wan", "b": "inet:b"}]
    else:
        nodes = [n for n in nodes if n["name"] != "r2"]
    return build(nodes, links, ha_groups=[{"name": "g", "track_links": track, "members": ["r1", "r2"] if second_link else ["r1"]}])


def test_blast_finds_single_router_as_spof_and_pair_as_redundant():
    one = blast(_dual_homed(False))
    assert {"node:r1", "link:I1"} <= {i.failed[0] for i in one.spofs}
    two = blast(_dual_homed(True))
    failed = {i.failed[0] for i in two.spofs}
    assert "node:r1" not in failed and "node:r2" not in failed and "link:I1" not in failed
    assert "node:s1" in failed or "link:H" in failed      # the one switch / host cable is still a SPOF
    both = blast(_dual_homed(True), depth=2)
    assert any(set(i.failed) == {"node:r1", "node:r2"} for i in both.impacts if i.lost)


def test_gateway_vip_dies_with_last_owner():
    net = _dual_homed(True)
    st = net.state(failed_nodes=["r1", "r2"])
    assert not st.reachable("h", "inet")
    assert net.state(failed_nodes=["r1"]).reachable("h", "inet")


def test_scenarios_in_example():
    from topolab.loader import load
    from topolab.net import Net
    from pathlib import Path
    net = Net(load(Path(__file__).parent.parent / "examples" / "isp-lab.topology.yaml"))
    res = run_scenarios(net)
    assert res and all(r.passed for r in res), [(r.name, r.checks) for r in res if not r.passed]


def test_plain_carp_blackholes_when_the_master_loses_its_uplink_but_tracking_fixes_it():
    st = lambda net: net.state(failed_links=["I1"]).reachable("h", "inet")
    assert not st(_dual_homed(True, track=False))       # r1 keeps the VIP with no way out
    assert st(_dual_homed(True, track=True))            # r1 is demoted, r2 takes the VIP
