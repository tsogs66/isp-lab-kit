import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))
sys.path.insert(0, os.path.join(NB, "tools"))
import unittest
from labmodel import LabModel
from fwmodel import FlowEngine
from planner import Planner, plan_to_scenario

M = LabModel(KIT); E = FlowEngine(M); P = Planner(M, E)


def codes(plan, sev=None):
    return {i["code"] for i in plan["feasibility"]["issues"] if sev is None or i["severity"] == sev}


class PlannerTests(unittest.TestCase):
    def test_vlan70_on_pf_home_is_feasible_with_changes(self):
        p = P.plan(dict(vmid=9041, idx=2, vlan=70, ip="10.70.0.1/24", description="GUESTWIFI",
                        dhcp=dict(enable=True, start="10.70.0.100", end="10.70.0.200", lease=3600)))
        self.assertTrue(p["feasibility"]["ok"], p["feasibility"])
        self.assertIn("vlan_not_on_trunk", codes(p))          # labhome trunk 40;43;44;45;46 lacks 70
        self.assertNotIn("subnet_overlap", codes(p))
        self.assertFalse(codes(p, "blocker"))
        first = p["steps"][0]
        self.assertIn("qm set 9041 --net2", " ".join(first["apply"]))
        self.assertIn("trunks=40;43;44;45;46;70", " ".join(first["apply"]))
        self.assertTrue(all(s["why"] for s in p["steps"]))
        self.assertTrue(p["verify"] and p["rollback"])

    def test_overlapping_subnet_is_blocked(self):
        p = P.plan(dict(vmid=9041, idx=2, vlan=70, ip="10.60.0.1/24"))
        self.assertFalse(p["feasibility"]["ok"])
        self.assertIn("subnet_overlap", codes(p, "blocker"))
        self.assertTrue(p["feasibility"]["verdict"].startswith("NOT FEASIBLE"))

    def test_vlan_missing_on_trunk_path(self):
        # lab-kuma lives on labsvc (vmbr0); VLAN 21 (TR-MT) is not on bond0's trunk to SW-A/SW-B
        p = P.plan(dict(vmid=9638, idx=0, vlan=21, ip="10.21.0.5/29", gateway="10.21.0.1"))
        msgs = " ".join(i["msg"] for i in p["feasibility"]["issues"])
        self.assertIn("vlan_not_on_trunk", codes(p))
        self.assertIn("bond0", msgs + " ".join(p["path"]))

    def test_gateway_outside_subnet(self):
        p = P.plan(dict(vmid=9750, idx=0, vlan=50, ip="10.50.0.77/24", gateway="10.51.0.1"))
        self.assertIn("gw_outside", codes(p))

    def test_plan_saves_as_scenario_shape(self):
        p = P.plan(dict(vmid=9041, idx=2, vlan=70, ip="10.70.0.1/24"))
        sc = plan_to_scenario(p)
        for k in ("id", "title", "briefer", "steps", "verify", "rollback"):
            self.assertIn(k, sc)
        for s in sc["steps"]:
            self.assertIn("why", s); self.assertIn("method", s["apply"])


if __name__ == "__main__":
    unittest.main()
