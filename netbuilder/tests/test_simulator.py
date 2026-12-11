import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))
sys.path.insert(0, os.path.join(NB, "tools"))
import unittest
from labmodel import LabModel
from fwmodel import FlowEngine
from planner import Planner
from simulator import Simulator

M = LabModel(KIT); E = FlowEngine(M); S = Simulator(M, E, Planner(M, E))


def out(a, target):
    return next(r for r in a["main"]["outbound"] if r["target"].startswith(target))


class SimulatorTests(unittest.TestCase):
    def test_pc_on_lab_lan_port(self):
        a = S.analyse(dict(bridge="lablan", port="P3", device="pc"), {})
        self.assertEqual(a["main"]["vlan"], 50)
        self.assertIn("DHCP", a["main"]["gets"]["summary"])
        self.assertEqual(out(a, "Internet (web)")["result"], "reachable")
        self.assertIn("ISP5", a["main"]["egress"]["gateway"])
        self.assertTrue(all(r["rule"] for r in a["main"]["outbound"]))     # every row cites a rule path

    def test_pc_on_services_port(self):
        a = S.analyse(dict(bridge="labsvc", port="v9", device="pc"), {})
        self.assertEqual(a["main"]["vlan"], 60)
        self.assertIn("static", a["main"]["gets"]["summary"].lower())     # no DHCP on SERVICES

    def test_pc_on_mgmt_port(self):
        a = S.analyse(dict(bridge="labswb", port="P5", device="pc"), {})
        self.assertEqual(a["main"]["vlan"], 99)
        self.assertTrue(any("MGMT" in r["text"] or "management" in r["text"].lower() for r in a["risks"]))

    def test_vlan_aware_device_on_trunk(self):
        a = S.analyse(dict(bridge="labswa", port="P25", device="vlan-aware"), {})
        vl = {t["vlan"] for t in a["trunk"]}
        self.assertTrue({21, 41, 60, 99} <= vl, vl)
        self.assertTrue(any("trunk" in r["text"].lower() for r in a["risks"]))

    def test_home_vlans_pass_edge_via_home_nets_alias(self):
        # fixed 10 Dec 2026: H2/H3 source = alias HOME_NETS (10.40/42/43/44/45/46.0/24) + 10.41.0.4
        a = S.analyse(dict(bridge="labhome", port="P3", device="phone"), {})   # AP port, native VLAN 43
        self.assertEqual(out(a, "Internet (web)")["result"], "reachable")
        self.assertFalse(any("KIT FINDING" in r["text"] for r in a["risks"]))

    def test_edge_home_nets_alias_covers_exactly_home_vlans(self):
        import ipaddress
        al = S.m.aliases if hasattr(S, "m") else None
        self.assertIsNotNone(al)
        nets = sorted(ipaddress.ip_network(x) for x in al["HOME_NETS"])
        self.assertEqual([str(n) for n in nets], ["10.40.0.0/24", "10.42.0.0/24", "10.43.0.0/24",
                                                  "10.44.0.0/24", "10.45.0.0/24", "10.46.0.0/24"])

    def test_whatif_move_vlan_has_diff_and_steps(self):
        a = S.analyse(dict(bridge="lablan", port="P3", device="pc", whatif=dict(kind="vlan", vlan=40)), {})
        self.assertTrue(a["whatif"]["diff"])
        self.assertTrue(all(s["why"] for s in a["whatif"]["steps"]))


if __name__ == "__main__":
    unittest.main()
