"""Virtual Office phase 1: /api/office rooms, kit metadata, and the corridor matrix."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))
os.environ.setdefault("NB_MODE", "mock")

import office
from labmodel import LabModel

try:
    import app
except ImportError:
    app = None
try:
    from fastapi.testclient import TestClient
except Exception:
    TestClient = None

M = LabModel(KIT)
ORDER = ["wan", "server", "admin", "pppoe", "ipoe", "piso", "lab", "home", "iot"]


def interiors(rooms):
    tiles = set()
    for r in rooms:
        inn = r["interior"]
        for y in range(inn["y"], inn["y"] + inn["h"]):
            for x in range(inn["x"], inn["x"] + inn["w"]):
                tiles.add((x, y))
    return tiles


class OfficePlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = office.payload(M)
        cls.by = {r["id"]: r for r in cls.data["rooms"]}

    def test_nine_rooms_in_order(self):
        self.assertEqual([r["id"] for r in self.data["rooms"]], ORDER)
        self.assertEqual(self.data["phase"], 1)
        self.assertEqual(set(self.data["matrix"]), set(ORDER))

    def test_segment_metadata_matches_the_kit(self):
        b = self.by
        self.assertEqual(b["server"]["subnet"], "10.60.0.0/24")
        self.assertTrue(b["server"]["gateway"].startswith(M.c.get("SVC_GW", "10.60.0.1")))
        self.assertEqual(b["server"]["vlans"][0]["id"], 60)
        self.assertEqual(b["admin"]["subnet"], "10.99.0.0/24")
        self.assertTrue(b["admin"]["gateway"].startswith(M.c.get("MGMT_GW", "10.99.0.1")))
        self.assertEqual(b["admin"]["vlans"][0]["id"], 99)
        self.assertEqual(b["pppoe"]["subnet"], "100.64.0.0/17")
        self.assertTrue(b["pppoe"]["gateway"].startswith(M.c.get("MT_PPPOE_LOCAL", "100.64.0.1")))
        self.assertEqual(b["pppoe"]["vlans"][0]["id"], 20)
        # The kit plan is /18 (100.64.128.0–191.255), not a second /17.
        self.assertEqual(b["ipoe"]["subnet"], "100.64.128.0/18")
        self.assertTrue(b["ipoe"]["gateway"].startswith(M.c.get("MT_IPOE_GW", "100.64.128.1")))
        self.assertEqual(b["ipoe"]["vlans"][0]["id"], 30)
        self.assertEqual(b["piso"]["subnet"], "10.0.0.0/24")
        self.assertEqual(b["piso"]["gateway"], "10.0.0.1")
        self.assertEqual(b["piso"]["vlans"][0]["id"], 13)
        self.assertEqual(b["lab"]["subnet"], "10.50.0.0/24")
        self.assertTrue(b["lab"]["gateway"].startswith(M.c.get("LAB_LAN_GW", "10.50.0.1")))
        self.assertEqual(b["home"]["subnet"], "10.40.0.0/24")
        self.assertTrue(b["home"]["gateway"].startswith("10.40.0.1"))
        self.assertEqual([v["id"] for v in b["iot"]["vlans"]], [42, 44, 46])
        self.assertEqual([v["subnet"] for v in b["iot"]["vlans"]], ["10.42.0.0/24", "10.44.0.0/24", "10.46.0.0/24"])
        wan_nets = [v["subnet"] for v in b["wan"]["vlans"]]
        self.assertEqual(wan_nets, ["192.168.%d.0/24" % n for n in range(11, 16)])

    def test_reachability_matrix(self):
        b = self.by
        ids = set(ORDER)
        self.assertEqual(b["wan"]["reaches"], ["server"])
        self.assertEqual(b["piso"]["reaches"], ["wan"])
        self.assertEqual(b["iot"]["reaches"], ["server"])
        self.assertEqual(set(b["pppoe"]["reaches"]), {"wan", "server"})
        self.assertEqual(set(b["ipoe"]["reaches"]), {"wan", "server"})
        self.assertEqual(set(b["lab"]["reaches"]), {"wan", "server"})
        self.assertEqual(set(b["home"]["reaches"]), {"wan", "iot", "server"})
        self.assertEqual(set(b["server"]["reaches"]), ids - {"server"})
        self.assertEqual(set(b["admin"]["reaches"]), ids - {"admin"})
        self.assertEqual(b["admin"]["blocked"], [])
        self.assertEqual(b["server"]["blocked"], [])
        # Directed: the core can enter Piso, Piso cannot enter the core. Home can enter the wing, the wing cannot enter Home.
        self.assertIn("piso", b["server"]["reaches"])
        self.assertNotIn("server", b["piso"]["reaches"])
        self.assertIn("server", b["piso"]["blocked"])
        self.assertIn("iot", b["home"]["reaches"])
        self.assertNotIn("home", b["iot"]["reaches"])
        for r in self.data["rooms"]:
            self.assertFalse(set(r["reaches"]) & set(r["blocked"]))
            self.assertNotIn(r["id"], r["reaches"])
            self.assertNotIn(r["id"], r["blocked"])
            self.assertEqual(set(r["reaches"]) | set(r["blocked"]) | {r["id"]}, ids)
            self.assertEqual(self.data["matrix"][r["id"]], r["reaches"])

    def test_cubicles_desks_and_racks(self):
        bubbles = set()
        for r in self.data["rooms"]:
            self.assertGreaterEqual(len(r["users"]), 4, r["id"])
            self.assertEqual(len(r["desks"]), len(r["users"]), r["id"])
            for u in r["users"]:
                for key in ("name", "device", "role", "ip", "activity", "rate", "bubble"):
                    self.assertTrue(u.get(key), "%s %s" % (r["id"], key))
                bubbles.add(u["bubble"])
            ips = [u["ip"] for u in r["users"]]
            self.assertEqual(len(ips), len(set(ips)), r["id"])
        for bubble in ("42M", "SSH", "COIN", "RTSP", "BGP"):
            self.assertIn(bubble, bubbles)
        self.assertGreaterEqual(len(self.by["wan"]["racks"]), 4)
        self.assertGreaterEqual(len(self.by["server"]["racks"]), 3)
        self.assertEqual(self.by["piso"]["users"][0]["vmid"], 9650)
        self.assertEqual(self.by["server"]["users"][0]["ip"], M.c.get("IP_RADIUS", "10.60.0.36"))
        self.assertEqual(self.by["admin"]["users"][0]["ip"], M.c.get("IP_ADMIN", "10.99.0.100"))

    def test_corridors_stay_out_of_cubicles(self):
        inn = interiors(self.data["rooms"])
        for r in self.data["rooms"]:
            self.assertEqual(set(r["routes"]), set(r["reaches"]), r["id"])
            for dest, path in r["routes"].items():
                self.assertGreaterEqual(len(path), 2, "%s -> %s" % (r["id"], dest))
                self.assertIn(path[0], r["door"])
                self.assertIn(path[-1], self.by[dest]["door"])
                for step in path:
                    self.assertNotIn((step["x"], step["y"]), inn, "%s -> %s" % (r["id"], dest))
        # Piso's only route is the WAN edge, and it never steps through another room's interior.
        self.assertEqual(list(self.by["piso"]["routes"]), ["wan"])

    def test_no_secrets_and_no_host_bridges(self):
        blob = str(self.data)
        self.assertNotIn("secrets.env", blob)
        self.assertNotIn("vmbr", blob)
        self.assertNotIn("PVEAPIToken", blob)
        with open(office.__file__) as fh:
            src = fh.read()
        self.assertNotIn("secrets.env", src)
        self.assertNotIn("vmbr", src)


@unittest.skipIf(app is None or TestClient is None, "fastapi / httpx not installed")
class OfficeApiTests(unittest.TestCase):
    def test_login_required_then_payload(self):
        import auth as AU
        c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        self.assertEqual(c.get("/api/office").status_code, 401)
        AU.write_auth_file(app.AUTH_FILE, "admin", "testpassword1")
        app.AUTH.locked_until = 0
        self.assertEqual(c.post("/api/login", json=dict(user="admin", password="testpassword1")).status_code, 200)
        r = c.get("/api/office")
        self.assertEqual(r.status_code, 200, r.text[:300])
        body = r.json()
        self.assertEqual(len(body["rooms"]), 9)
        piso = next(x for x in body["rooms"] if x["id"] == "piso")
        self.assertEqual(piso["reaches"], ["wan"])
        self.assertIn("server", piso["blocked"])
        admin = next(x for x in body["rooms"] if x["id"] == "admin")
        self.assertEqual(admin["blocked"], [])
        self.assertNotIn("vmbr", r.text)
        self.assertNotIn("secrets.env", r.text)


if __name__ == "__main__":
    unittest.main()
