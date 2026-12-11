import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))
sys.path.insert(0, os.path.join(NB, "tools"))
import tempfile, unittest
os.environ.setdefault("NB_MODE", "mock")
os.environ["NB_STATE_DIR"] = tempfile.mkdtemp(prefix="nbtest-")
os.environ["NB_ACTION_LOG"] = os.path.join(os.environ["NB_STATE_DIR"], "actions.log")
try:
    import app
    from fastapi import HTTPException
except ImportError as e:  # fastapi not installed: skip, the other tests still run
    app = None
from labmodel import LabModel
M = LabModel(KIT)


class GuardTests(unittest.TestCase):
    def test_lab_rules(self):
        self.assertTrue(M.is_lab_guest(9021, "lab-pf-main"))
        self.assertFalse(M.is_lab_guest(100, "nextcloud"))
        self.assertFalse(M.is_lab_guest(9021, "prod-thing"))      # right range, wrong name
        self.assertFalse(M.is_lab_bridge("vmbr0"))
        self.assertTrue(M.is_lab_bridge("labswa"))


@unittest.skipIf(app is None, "fastapi not installed")
class CableSafetyTests(unittest.TestCase):
    def refused(self, req):
        with self.assertRaises(HTTPException) as cm:
            app._preview(req)
        self.assertEqual(cm.exception.status_code, 403)
        return cm.exception.detail

    def test_refuse_non_lab_guest(self):
        self.assertIn("not a lab", self.refused(dict(vmid=100, idx=0, action="unplug")))
        self.refused(dict(vmid=101, idx=0, action="move", bridge="labswa"))

    def test_refuse_vmbr0(self):
        self.assertIn("vmbr0", self.refused(dict(vmid=9021, idx=7, action="move", bridge="vmbr0")))

    def test_inventory_hides_non_lab(self):
        inv = app.inventory()
        ids = {g["vmid"] for g in inv["guests"]}
        self.assertNotIn(100, ids); self.assertNotIn(101, ids)
        self.assertEqual(inv["hidden_non_lab"], 2)

    def test_preview_shows_exact_command_and_no_secrets(self):
        pv = app._preview(dict(vmid=9021, idx=7, action="unplug"))
        self.assertTrue(pv["command"].startswith("qm set 9021 --net7 "))
        self.assertIn("link_down=1", pv["command"])
        self.assertTrue(pv["undo_command"].startswith("qm set 9021 --net7 "))
        self.assertNotIn("PVEAPIToken", str(pv))


if __name__ == "__main__":
    unittest.main()
