import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))
sys.path.insert(0, os.path.join(NB, "tools"))
import json, unittest, importlib.util
import qos
from labmodel import LabModel

M = LabModel(KIT)
spec = importlib.util.spec_from_file_location("lqgen", os.path.join(NB, "tools", "libreqos-gen.py"))
lqgen = importlib.util.module_from_spec(spec); spec.loader.exec_module(lqgen)


def _read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


class GradeTests(unittest.TestCase):
    def test_boundaries(self):
        cases = [(0, "A+"), (4.9, "A+"), (5, "A"), (29.9, "A"), (30, "B"), (59, "B"), (60, "C"), (199, "C"), (200, "D"), (399, "D"), (400, "F"), (2000, "F"), (-3, "A+")]
        for ms, g in cases:
            self.assertEqual(qos.grade(ms), g, ms)
        self.assertEqual(qos.grade(None), "?")

    def test_added_latency(self):
        r = qos.added_latency([10, 11, 12], [14, 15, 40, 13, 14])
        self.assertEqual(r["idle_median"], 11); self.assertEqual(r["added_median"], 3); self.assertEqual(r["grade"], "A+")
        self.assertEqual(r["grade_p95"], "A")
        self.assertIsNone(qos.added_latency([], [1]))

    def test_parse(self):
        self.assertEqual(qos.parse_ping("64 bytes time=12.5 ms\n64 bytes time<1 ms"), [12.5, 1.0])
        self.assertEqual(qos.parse_rate("20M/50M"), (20.0, 50.0))
        self.assertEqual(qos.parse_rate("512k/2M"), (0.512, 2.0))


class HintTests(unittest.TestCase):
    def setUp(self):
        self.f = qos.kit_state(M)

    def ids(self, f):
        return {h["id"] for h in qos.hints(f)}

    def test_kit_as_shipped(self):
        ids = self.ids(self.f)
        self.assertIn("no_wan_shaper_isp4", ids)
        self.assertIn("no_burst", ids)
        self.assertIn("no_dscp", ids)
        for h in qos.hints(self.f):
            self.assertTrue(h["why"])

    def test_hints_clear_when_fixed(self):
        f = dict(self.f, pf_limiters=True, radius_burst=True, dscp=True, zone_fair_share=True, mt_profile_rate=True, isp_shape=True)
        ids = self.ids(f)
        self.assertFalse(any(i.startswith("no_wan_shaper") for i in ids), ids)
        self.assertNotIn("no_burst", ids); self.assertNotIn("no_dscp", ids)


class LibreQoSGenTests(unittest.TestCase):
    def test_build_from_kit(self):
        auth = _read(os.path.join(KIT, "configs", "freeradius", "authorize.tpl"))
        csv_text, net = lqgen.build(M.c, auth, active_text=None)
        rows = csv_text.strip().splitlines()
        self.assertGreaterEqual(len(rows) - 1, 200)                      # BNG Blaster sessions + linuxsub1
        self.assertTrue(any(r.startswith("sub1@lab,") for r in rows))
        self.assertEqual(net["BNG-MT"]["downloadBandwidthMbps"], int(200 * 0.93))
        self.assertIn(",50.0,20.0,", rows[1].replace(",50,20,", ",50.0,20.0,"))

    def test_active_sessions_override_ip(self):
        auth = _read(os.path.join(KIT, "configs", "freeradius", "authorize.tpl"))
        act = ' 0 R name="sub1@lab" service=pppoe caller-id="02:00:00:00:00:01" address=100.64.9.9 uptime=1m\n'
        csv_text, _ = lqgen.build(M.c, auth, active_text=act)
        self.assertIn("100.64.9.9", next(r for r in csv_text.splitlines() if r.startswith("sub1@lab,")))

    def test_cap_keeps_the_linux_subscriber(self):
        auth = _read(os.path.join(KIT, "configs", "freeradius", "authorize.tpl"))
        csv_text, net = lqgen.build(M.c, auth, max_devices=5, down_mbps=50, up_mbps=40)
        rows = [r for r in csv_text.strip().splitlines() if r and not r.startswith("Circuit ID")]
        self.assertEqual(len(rows), 5)
        self.assertTrue(rows[0].startswith("sub1@lab,"))
        self.assertTrue(rows[-1].startswith("linuxsub1@lab,"))
        self.assertEqual(net["BNG-MT"]["downloadBandwidthMbps"], 50)
        self.assertEqual(net["BNG-MT"]["uploadBandwidthMbps"], 40)


if __name__ == "__main__":
    unittest.main()
