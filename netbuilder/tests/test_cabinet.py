"""Cabinet plan: two 12U racks, ISP routers and end users outside, 24-port panels and brush covers."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))
import cabinet as CAB  # noqa: E402


class CabinetPlanTests(unittest.TestCase):
    def setUp(self):
        self.p = CAB.check()

    def test_two_racks_of_twelve_u(self):
        self.assertEqual(len(self.p["racks"]), 2)
        self.assertEqual([r["units"] for r in self.p["racks"]], [12, 12])
        for rack in self.p["racks"]:
            self.assertEqual(sum(it["units"] for it in rack["items"]), 12)

    def test_patch_panels_and_brushes(self):
        for rack in self.p["racks"]:
            panels = [it for it in rack["items"] if it["kind"] == "patch"]
            self.assertTrue(panels)
            self.assertTrue(all(it["ports"] == 24 for it in panels))
            self.assertTrue(any(it["kind"] == "brush" for it in rack["items"]))

    def test_isp_routers_and_end_users_stay_outside(self):
        inside = {it["name"] for rack in self.p["racks"] for it in rack["items"]}
        for isp in self.p["isps"]:
            self.assertEqual(isp["model"], "Huawei HG8145X6-10")
            self.assertNotIn(isp["name"], inside)
            self.assertTrue(1 <= isp["panel"] <= 24)
        self.assertEqual(len(self.p["isps"]), 5)
        for end in self.p["ends"]:
            self.assertNotIn(end["name"], inside)
        self.assertIn("PP-WAN", inside)
        self.assertIn("PP-USER", inside)

    def test_tutorials_cover_lab_and_physical(self):
        ids = {t["id"] for t in self.p["tutorials"]}
        self.assertIn("isp-ont", ids)
        self.assertIn("end-user", ids)
        for t in self.p["tutorials"]:
            self.assertTrue(t["lab"] and t["physical"])
