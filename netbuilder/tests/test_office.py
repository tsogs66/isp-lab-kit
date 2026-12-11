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
        self.assertEqual(self.data["phase"], 4)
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


@unittest.skipIf(app is None, "fastapi not installed")
class OfficeDeviceTests(unittest.TestCase):
    def test_free_ports_match_the_cable_plan(self):
        switches = {s["bridge"]: s for s in office.free_switches(app.switch_port_choices(), dict(devices=[]))}
        swa = [p["name"] for p in switches["labswa"]["ports"]]
        self.assertIn("P6", swa)
        self.assertNotIn("P1", swa)
        self.assertGreater(switches["labswa"]["free"], 0)
        self.assertEqual(switches["labsync1"]["free"], 0)
        self.assertEqual(switches["labsync1"]["ports"], [])

    def test_reject_used_and_host_ports(self):
        choices = app.switch_port_choices()
        state = dict(devices=[], room_access={})
        with self.assertRaises(ValueError) as used:
            office.validate_device(dict(kind="pc", name="X", role="pc", ip="10.50.0.180", room="lab", bridge="labswa", port="P1"), M, choices, state)
        self.assertIn("not free", str(used.exception))
        with self.assertRaises(ValueError) as empty:
            office.validate_device(dict(kind="pc", name="X", role="pc", ip="10.50.0.180", room="lab", bridge="labsync1", port="P1"), M, choices, state)
        self.assertEqual(str(empty.exception), "No available ports")
        with self.assertRaises(ValueError) as host:
            office.validate_device(dict(kind="pc", name="X", role="pc", ip="10.50.0.180", room="lab", bridge="vmbr0", port="P1"), M, choices, state)
        self.assertNotIn("vmbr", str(host.exception))

    def test_create_update_delete_persists(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(prefix="nboff-"), "office.json")
        choices = app.switch_port_choices()
        dev = office.create_device(path, M, dict(kind="camera", name="Lobby cam", role="IP camera", activity="RTSP stream",
                                                 ip="10.42.0.130", room="iot", bridge="labswa", port="P6", reaches=["server"], access_custom=True), choices)
        self.assertTrue(dev["id"].startswith("od"))
        saved = json_load(path)
        self.assertEqual(saved["devices"][0]["name"], "Lobby cam")
        view = office.payload(M, path, port_choices=choices)
        iot = next(r for r in view["rooms"] if r["id"] == "iot")
        cam = next(u for u in iot["users"] if u.get("device_id") == dev["id"])
        self.assertTrue(cam["placed"])
        self.assertEqual(cam["sprite"], "camera")
        self.assertEqual(cam["port"], "P6")
        self.assertEqual(cam["reaches"], ["server"])
        self.assertIn("server", cam["routes"])
        self.assertNotIn("wan", cam["reaches"])
        # The claimed port leaves the free list. A second device cannot take it.
        free = office.free_switches(choices, office.load_state(path))
        self.assertNotIn("P6", [p["name"] for p in next(s for s in free if s["bridge"] == "labswa")["ports"]])
        with self.assertRaises(ValueError):
            office.create_device(path, M, dict(kind="pc", name="Other", role="pc", ip="10.50.0.181", room="lab", bridge="labswa", port="P6"), choices)
        edited = office.update_device(path, M, dev["id"], dict(kind="camera", name="Door cam", role="IP camera", activity="RTSP stream",
                                                               ip="10.42.0.131", room="iot", bridge="labswa", port="P7", reaches=["server"], access_custom=True), choices)
        self.assertEqual(edited["port"], "P7")
        self.assertEqual(json_load(path)["devices"][0]["name"], "Door cam")
        office.set_room_access(path, "piso", ["wan", "server"])
        piso = next(r for r in office.payload(M, path)["rooms"] if r["id"] == "piso")
        self.assertEqual(set(piso["reaches"]), {"wan", "server"})
        self.assertEqual(piso["policy"], "custom")
        office.delete_device(path, dev["id"])
        self.assertEqual(json_load(path)["devices"], [])
        with self.assertRaises(KeyError):
            office.delete_device(path, dev["id"])

    def test_live_overlay(self):
        stopped = office.payload(M, guests=[dict(vmid=9636, status="stopped", name="lab-radius")], nics=[], mock=True)
        radius = next(u for u in next(r for r in stopped["rooms"] if r["id"] == "server")["users"] if u.get("vmid") == 9636)
        self.assertEqual(radius["status"], "stopped")
        self.assertEqual(radius["bps"], 0)
        self.assertEqual(radius["live_bubble"], "OFF")
        running = office.payload(M, guests=[dict(vmid=9636, status="running", name="lab-radius")],
                                 nics=[dict(vmid=9636, rx_bps=20000000, tx_bps=22000000, counters="host")], mock=True)
        radius = next(u for u in next(r for r in running["rooms"] if r["id"] == "server")["users"] if u.get("vmid") == 9636)
        self.assertEqual(radius["status"], "running")
        self.assertEqual(radius["bps"], 42000000)
        self.assertEqual(radius["rx_bps"], 20000000)
        self.assertEqual(radius["tx_bps"], 22000000)
        self.assertEqual(radius["live_bubble"], "42M")
        self.assertEqual(radius["live"], "host")
        # No counter sample: mock mode still invents a rate so the floor keeps moving.
        bare = office.payload(M, guests=[dict(vmid=9636, status="running", name="lab-radius")], nics=[], mock=True)
        radius = next(u for u in next(r for r in bare["rooms"] if r["id"] == "server")["users"] if u.get("vmid") == 9636)
        self.assertGreater(radius["bps"], 0)
        self.assertEqual(radius["live"], "mock")


def json_load(path):
    with open(path) as fh:
        return __import__("json").load(fh)


@unittest.skipIf(app is None or TestClient is None, "fastapi / httpx not installed")
class OfficeDeviceApiTests(unittest.TestCase):
    def setUp(self):
        import auth as AU
        AU.write_auth_file(app.AUTH_FILE, "admin", "testpassword1")
        app.AUTH.locked_until = 0
        self.path = os.path.join(app.STATE, "office.json")
        if os.path.exists(self.path):
            os.remove(self.path)

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)

    def client(self):
        c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        self.assertEqual(c.post("/api/login", json=dict(user="admin", password="testpassword1")).status_code, 200)
        c.csrf = c.get("/api/session").json()["csrf"]
        return c

    def test_http_crud_and_csrf(self):
        c = self.client()
        body = dict(kind="pc", name="Bench probe", role="bench PC", activity="iperf", ip="10.50.0.180",
                    room="lab", bridge="labswa", port="P9", reaches=["wan", "server"])
        self.assertEqual(c.post("/api/office/devices", json=body).status_code, 403)
        h = {"X-NB-CSRF": c.csrf}
        made = c.post("/api/office/devices", json=body, headers=h)
        self.assertEqual(made.status_code, 200, made.text[:400])
        dev = made.json()["device"]
        self.assertTrue(os.path.exists(self.path))
        view = c.get("/api/office").json()
        lab = next(r for r in view["rooms"] if r["id"] == "lab")
        self.assertTrue(any(u.get("device_id") == dev["id"] and u.get("placed") for u in lab["users"]))
        self.assertNotIn("vmbr", made.text)
        self.assertNotIn("secrets.env", made.text)
        body["name"] = "Bench probe 2"
        body["port"] = "P16"
        upd = c.put("/api/office/devices/" + dev["id"], json=body, headers=h)
        self.assertEqual(upd.status_code, 200, upd.text[:300])
        self.assertEqual(upd.json()["device"]["name"], "Bench probe 2")
        gone = c.delete("/api/office/devices/" + dev["id"], headers=h)
        self.assertEqual(gone.status_code, 200, gone.text[:200])
        again = c.get("/api/office").json()
        lab = next(r for r in again["rooms"] if r["id"] == "lab")
        self.assertFalse(any(u.get("custom") for u in lab["users"]))
        self.assertEqual(c.delete("/api/office/devices/" + dev["id"], headers=h).status_code, 404)


if __name__ == "__main__":
    unittest.main()
