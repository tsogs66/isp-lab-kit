"""Network Builder v2 tests: catalog + importer (phase 0), login, terminal allowlist + root wrapper (phase 1),
command center (phase 2) and quick actions (phase 4). Run: python3 -m unittest discover -s netbuilder/tests"""
import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))
sys.path.insert(0, os.path.join(NB, "tools"))
os.environ.setdefault("NB_MODE", "mock")
os.environ.setdefault("NB_STATE_DIR", tempfile.mkdtemp(prefix="nbtest-"))
os.environ.setdefault("NB_ACTION_LOG", os.path.join(os.environ["NB_STATE_DIR"], "actions.log"))

import auth as AU            # noqa: E402
import catalog as CAT        # noqa: E402
import live as LIVE          # noqa: E402
import terminal as TERM      # noqa: E402
from labmodel import load_conf  # noqa: E402

try:
    import app
except ImportError:
    app = None
try:
    from fastapi.testclient import TestClient
    import httpx  # noqa: F401
except Exception:
    TestClient = None
try:
    import asyncssh
except ImportError:
    asyncssh = None

CATALOG = CAT.Catalog(NB, tempfile.mkdtemp(prefix="nbcat-"))


# ============================== phase 0: catalog ==============================
class CatalogTests(unittest.TestCase):
    def test_loaded_and_vendor_order(self):
        self.assertGreater(len(CATALOG.models), 1000)
        vend = [v["vendor"] for v in CATALOG.vendors()]
        self.assertEqual(vend[:3], ["MikroTik", "TP-Link", "Generic"])          # Mar-Eng's priority
        for v in ("Netgate", "Ubiquiti", "Cisco", "Juniper", "Hikvision", "Huawei"):
            self.assertIn(v, vend)

    def test_media_mapping(self):
        self.assertEqual(CAT.media_of("1000base-t")[0], "rj45")
        self.assertEqual(CAT.media_of("2.5gbase-t")[0], "rj45")
        self.assertEqual(CAT.media_of("1000base-x-sfp")[0], "sfp")
        self.assertEqual(CAT.media_of("10gbase-x-sfpp")[0], "sfp+")
        self.assertEqual(CAT.media_of("25gbase-x-sfp28")[0], "sfp28")
        self.assertEqual(CAT.media_of("100gbase-x-qsfp28")[0], "qsfp")
        self.assertEqual(CAT.media_of("gpon")[0], "pon")

    def test_generic_firewall_10_plus_4(self):
        m = CATALOG.get("generic-fw-1u-10x-4sfpp")
        media = [p["media"] for p in m["ports"]]
        self.assertEqual(media.count("rj45"), 10)
        self.assertEqual(media.count("sfp+"), 4)
        self.assertIn("Partaker R13", m.get("ref", ""))
        sp = {p.get("label") or p["name"]: p["speed"] for p in m["ports"]}
        self.assertEqual(sp["LAN1"], "1G RJ45")
        self.assertEqual(sp["LAN10"], "2.5G RJ45")
        for mid in ("generic-minipc-4x2.5g", "generic-minipc-6x2.5g", "generic-l2-switch-24-4sfpp"):
            self.assertIsNotNone(CATALOG.get(mid), mid)

    def test_search(self):
        total, items = CATALOG.search("rb5009")
        self.assertGreaterEqual(total, 1)
        self.assertTrue(any(i["id"] == "mikrotik-rb5009ug-plus-s-plus-in" for i in items))
        total, items = CATALOG.search("", cls="switch", vendor="TP-Link", media="sfp+")
        self.assertTrue(items and all(i["vendor"] == "TP-Link" and "sfp+" in i["media"] for i in items))
        total, _ = CATALOG.search("", source="corrected")
        self.assertGreaterEqual(total, 3)

    def test_netgate_8200_combo_correction_flagged(self):
        m = CATALOG.get("netgate-8200-max-pfsense-plus-security-gateway")
        by = {p["name"]: p for p in m["ports"]}
        self.assertEqual(by["ix3"]["media"], "combo")                 # NetBox says SFP; Netgate docs say RJ-45/SFP combo
        self.assertEqual(by["ix3"]["label"], "WAN1")
        self.assertTrue(m["corrections"])
        self.assertIn("netgate-8200-max-pfsense-plus-security-gateway", [c["id"] for c in CATALOG.conflicts()])

    def test_er7206_missing_port_added(self):
        m = CATALOG.get("tp-link-er7206")
        self.assertEqual(len(m["ports"]), 6)
        self.assertEqual([p.get("label") for p in m["ports"]][-1], "LAN2")

    def test_norm_port_ranges(self):
        self.assertEqual(len(CAT._expand("LAN{1..10}")), 10)


class TopologyTests(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="nbtopo-")
        self.T = CAT.Topology(NB, self.state, CATALOG)

    def nics(self, n):
        return [dict(idx=i, key="net%d" % i) for i in range(n)]

    def test_kit_faceplates_match_part1_mapping(self):
        fp = self.T.faceplate(9021, self.nics(10))
        flat = {p["port"]: p for r in fp["rows"] for p in r}
        self.assertEqual((flat["LAN1"]["nic"], flat["LAN1"]["badge"]), (0, "ISP1"))
        self.assertEqual((flat["LAN8"]["nic"], flat["LAN8"]["badge"]), (9, "SETUP"))
        self.assertEqual((flat["SFP+1"]["nic"], flat["SFP+1"]["media"]), (7, "sfp+"))
        self.assertIsNone(flat["SFP+4"]["nic"])
        fp = self.T.faceplate(9041, self.nics(5))
        flat = {p["port"]: p for r in fp["rows"] for p in r}
        self.assertEqual((flat["WAN1"]["nic"], flat["WAN1"]["media"]), (0, "combo"))
        fp = self.T.faceplate(9051, self.nics(4))
        flat = {p["port"]: p for r in fp["rows"] for p in r}
        self.assertEqual((flat["SFP WAN"]["nic"], flat["SFP WAN"]["media"]), (0, "sfp"))

    def test_assign_smaller_model_puts_extra_nics_in_lab_strip(self):
        self.T.assign("9021", "generic-minipc-4x2.5g")
        fp = self.T.faceplate(9021, self.nics(10))
        ports = [p for r in fp["rows"] for p in r]
        self.assertEqual(sum(1 for p in ports if p["media"] == "lab"), 6)
        self.assertEqual(sorted(p["nic"] for p in ports if p["nic"] is not None), list(range(10)))
        self.assertTrue(os.path.exists(os.path.join(self.state, "topology.yaml")))
        self.T.reset("9021")
        self.assertEqual(self.T.entry("9021")["model"], "generic-fw-1u-10x-4sfpp")

    def test_unknown_model_rejected(self):
        with self.assertRaises(ValueError):
            self.T.assign("9021", "no-such-model")

    def test_port_override(self):
        self.T.override("9051", port="wan2", change=dict(media="sfp", speed="1G SFP"))
        fp = self.T.faceplate(9051, self.nics(4))
        p = next(p for r in fp["rows"] for p in r if p["name"] == "wan2")
        self.assertEqual((p["media"], p["overridden"]), ("sfp", True))
        self.T.override("9051", clear=True)
        fp = self.T.faceplate(9051, self.nics(4))
        p = next(p for r in fp["rows"] for p in r if p["name"] == "wan2")
        self.assertEqual(p["media"], "rj45")

    def test_cable_media_conflict(self):
        fp = self.T.faceplate(9031, self.nics(6), {2: ("sfp+", "10G SFP+", "OLT GE1")})
        self.assertTrue(any("copper SFP" in c["text"] for c in fp["conflicts"]))

    def test_bridge_ports_from_catalog(self):
        info, ports, conf = self.T.bridge_ports("labswa", ["P%d" % i for i in range(1, 29)])
        self.assertEqual(info["model_id"], "tp-link-tl-sg3428x")
        self.assertEqual(ports["P1"]["media"], "rj45")
        self.assertEqual(ports["P25"]["media"], "sfp+")

    def test_bad_topology_yaml_does_not_break_the_drawing(self):
        path = os.path.join(self.state, "topology.yaml")
        open(path, "w").write("devices:\n- not a map\n")
        self.assertEqual(self.T.user(), {})
        open(path, "w").write(":\n  - [")
        self.assertEqual(self.T.user(), {})
        open(path, "w").write("devices:\n  '9021':\n    model: generic-fw-1u-10x-4sfpp\n    ports:\n      LAN1: not-a-port\n      LAN2: {nic: 0, badge: ISP1}\n")
        fp = self.T.faceplate(9021, self.nics(4))
        self.assertTrue(fp and fp.get("rows"))


@unittest.skipIf(app is None, "fastapi not installed")
class TopologyPayloadTests(unittest.TestCase):
    """The Topology tab goes blank if cytoscape is given an edge with no node, or if rack/faceplates throw while the map waits on them."""

    def test_every_edge_meets_a_node(self):
        t = app.api_topology()
        ids = {n["id"] for n in t["nodes"]}
        self.assertGreater(len(ids), 10)
        for e in t["edges"]:
            self.assertIn(e["source"], ids, e["id"])
            self.assertIn(e["target"], ids, e["id"])

    def test_stray_bridge_is_drawn_instead_of_dropped(self):
        nodes = [dict(id="g:9021", label="lab-pf-main")]
        edges = [dict(id="e:9021:9", source="g:9021", target="br:vmbr0"),
                 dict(id="e:9021:8", source="g:9021", target="br:")]
        app._link_topology(nodes, edges)
        ids = {n["id"] for n in nodes}
        self.assertIn("br:vmbr0", ids)
        ext = next(n for n in nodes if n["id"] == "br:vmbr0")
        self.assertTrue(ext.get("external"))
        self.assertIn("external", ext["label"])
        self.assertIn("br:", ids)
        app._link_topology(nodes, edges)
        self.assertEqual(sum(1 for n in nodes if n["id"] == "br:vmbr0"), 1)

    def test_lab_guest_on_vmbr1_does_not_dangle(self):
        """lab-wifi5soft (9650) with net0 on the host bridge vmbr1: the edge e:9650:0 must have a node."""
        real_list, real_cfg = app.A.list_guests, app.A.config

        def list_guests():
            gs = [g for g in real_list() if int(g.get("vmid") or 0) != 9650]
            gs.append(dict(vmid=9650, kind="vm", name="lab-wifi5soft", status="running", cpu=0.01, cpus=1, mem=128 << 20, maxmem=512 << 20))
            return gs

        def config(kind, vmid):
            if int(vmid) == 9650:
                return {"name": "lab-wifi5soft", "net0": "virtio=02:1A:96:50:00:00,bridge=vmbr1"}
            return real_cfg(kind, vmid)

        app.A.list_guests, app.A.config = list_guests, config
        try:
            t = app.api_topology()
        finally:
            app.A.list_guests, app.A.config = real_list, real_cfg
        ids = {n["id"] for n in t["nodes"]}
        self.assertIn("g:9650", ids)
        self.assertIn("br:vmbr1", ids)
        ext = next(n for n in t["nodes"] if n["id"] == "br:vmbr1")
        self.assertTrue(ext.get("external"))
        self.assertIn("vmbr1", ext["label"])
        self.assertIn("external", ext["label"].lower())
        self.assertIn("read-only", ext.get("note", "").lower())
        edge = next(e for e in t["edges"] if e["id"] == "e:9650:0")
        self.assertEqual(edge["source"], "g:9650")
        self.assertEqual(edge["target"], "br:vmbr1")
        for e in t["edges"]:
            self.assertIn(e["source"], ids, e["id"])
            self.assertIn(e["target"], ids, e["id"])

    def test_bad_ports_json_does_not_break_the_rack(self):
        path = os.path.join(app.STATE, "ports.json")
        try:
            open(path, "w").write("[]")
            self.assertEqual(app._ports_state(), {})
            open(path, "w").write("{")
            self.assertEqual(app._ports_state(), {})
            occ = app.assign_ports(app.inventory())
            self.assertIn("labswa", occ)
        finally:
            if os.path.exists(path):
                os.remove(path)


class ImporterTests(unittest.TestCase):
    def test_import_fixture(self):
        lib = tempfile.mkdtemp(prefix="dtl-")
        d = os.path.join(lib, "device-types", "MikroTik"); os.makedirs(d)
        open(os.path.join(d, "RB-Test.yaml"), "w").write(textwrap.dedent("""
            manufacturer: MikroTik
            model: RB-Test
            slug: mikrotik-rb-test
            part_number: RBTEST
            u_height: 1
            interfaces:
              - {name: ether1, type: 2.5gbase-t, mgmt_only: false}
              - {name: ether2, type: 1000base-t}
              - {name: sfp-sfpplus1, type: 10gbase-x-sfpp}
              - {name: bridge1, type: bridge}
              - {name: wlan1, type: ieee802.11ax}
            console-ports:
              - {name: serial0, type: rj-45}
            """))
        open(os.path.join(d, "Skip-Me.yaml"), "w").write("manufacturer: MikroTik\nmodel: Skip-Me\nslug: skip\ninterfaces:\n  - {name: e1, type: 1000base-t}\n")
        cfg = os.path.join(lib, "import.yaml")
        open(cfg, "w").write("min_ports: 2\nvendors:\n  - {dir: MikroTik, priority: 1}\n")
        out = os.path.join(lib, "out")
        r = subprocess.run([sys.executable, os.path.join(NB, "tools", "catalog-import.py"), "--library", lib, "--config", cfg, "--out", out],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        import yaml
        doc = yaml.safe_load(open(os.path.join(out, "mikrotik.yaml")))
        self.assertEqual(doc["license"], "CC0-1.0")
        self.assertEqual([m["model"] for m in doc["models"]], ["RB-Test"])     # 1-port model dropped (min_ports)
        ports = doc["models"][0]["ports"]
        self.assertEqual([p["name"] for p in ports], ["ether1", "ether2", "sfp-sfpplus1"])   # bridge + radio dropped
        self.assertEqual([p.get("media") or CAT.media_of(p["type"])[0] for p in ports], ["rj45", "rj45", "sfp+"])
        self.assertTrue(os.path.exists(os.path.join(out, "_import.json")))


# ============================== phase 1: login ==============================
class AuthTests(unittest.TestCase):
    def setUp(self):
        self.f = os.path.join(tempfile.mkdtemp(prefix="nbauth-"), "auth.json")
        self.events = []
        self.A = AU.Auth(self.f, self.events.append)

    def test_hash(self):
        h = AU.hash_password("correct horse battery")
        self.assertTrue(h.startswith("scrypt$"))
        self.assertNotIn("correct", h)
        self.assertTrue(AU.verify_password("correct horse battery", h))
        self.assertFalse(AU.verify_password("wrong", h))
        self.assertFalse(AU.verify_password("x", "garbage"))

    def test_min_length_and_file_mode(self):
        with self.assertRaises(ValueError):
            AU.write_auth_file(self.f, "admin", "short")
        AU.write_auth_file(self.f, "admin", "longenough1")
        self.assertEqual(stat.S_IMODE(os.stat(self.f).st_mode) & 0o007, 0)       # not world readable
        self.assertNotIn("longenough1", open(self.f).read())

    def test_not_configured(self):
        tok, err = self.A.login("admin", "whatever12")
        self.assertIsNone(tok)
        self.assertIn("20-netbuilder.sh passwd", err)

    def test_login_session_logout(self):
        AU.write_auth_file(self.f, "admin", "longenough1")
        tok, err = self.A.login("admin", "longenough1")
        self.assertTrue(tok)
        s = self.A.session(tok)
        self.assertEqual(s["user"], "admin")
        self.assertTrue(s["csrf"])
        self.A.logout(tok)
        self.assertIsNone(self.A.session(tok))
        self.assertEqual([e["event"] for e in self.events], ["login_ok", "logout"])
        self.assertNotIn("longenough1", json.dumps(self.events))

    def test_lockout(self):
        AU.write_auth_file(self.f, "admin", "longenough1")
        for _ in range(5):
            self.assertIsNone(self.A.login("admin", "nope")[0])
        tok, err = self.A.login("admin", "longenough1")                 # right password, still locked
        self.assertIsNone(tok)
        self.assertIn("too many", err)
        self.A.locked_until = time.time() - 1
        self.assertTrue(self.A.login("admin", "longenough1")[0])
        self.assertIn("login_locked", [e["event"] for e in self.events])

    def test_idle_expiry(self):
        AU.write_auth_file(self.f, "admin", "longenough1")
        tok, _ = self.A.login("admin", "longenough1")
        self.A.sessions[tok]["last"] -= AU.IDLE + 1
        self.assertIsNone(self.A.session(tok))

    def test_nb_passwd_tool(self):
        r = subprocess.run([sys.executable, os.path.join(NB, "tools", "nb-passwd.py"), "--file", self.f, "--stdin"],
                           input="longenough1\n", capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("longenough1", r.stdout + r.stderr)
        self.assertTrue(self.A.login("admin", "longenough1")[0])


@unittest.skipIf(app is None or TestClient is None, "fastapi / httpx not installed")
class HttpAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AU.write_auth_file(app.AUTH_FILE, "admin", "testpassword1")

    def client(self, login=True):
        c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        if login:
            app.AUTH.locked_until = 0
            r = c.post("/api/login", json=dict(user="admin", password="testpassword1"))
            self.assertEqual(r.status_code, 200, r.text)
            c.csrf = c.get("/api/session").json()["csrf"]
        return c

    def test_every_api_route_needs_login(self):
        c = self.client(login=False)
        n = 0
        for r in app.app.routes:
            path = getattr(r, "path", "")
            if not path.startswith("/api/") or path in app.PUBLIC:
                continue
            url = path.replace("{vmid}", "9021").replace("{idx}", "0").replace("{mid}", "x").replace("{dev}", "9021").replace("{rid}", "x") \
                .replace("{aid}", "x").replace("{name}", "x").replace("{sid}", "x").replace("{key}", "x").replace("{id}", "x")
            for m in getattr(r, "methods", ["GET"]):
                if m == "HEAD":
                    continue
                resp = c.request(m, url, json={})
                self.assertEqual(resp.status_code, 401, "%s %s -> %s" % (m, url, resp.status_code))
                n += 1
        self.assertGreater(n, 30)
        self.assertEqual(c.get("/", follow_redirects=False).status_code, 303)
        self.assertEqual(c.get("/api/health").status_code, 200)

    def test_cookie_flags(self):
        c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        r = c.post("/api/login", json=dict(user="admin", password="testpassword1"))
        sc = r.headers["set-cookie"].lower()
        self.assertIn("httponly", sc)
        self.assertIn("samesite=strict", sc)
        self.assertNotIn("testpassword1", r.text)

    def test_wrong_password(self):
        c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        self.assertEqual(c.post("/api/login", json=dict(user="admin", password="nope")).status_code, 401)
        app.AUTH.fails = []

    def test_csrf_and_origin(self):
        c = self.client()
        body = dict(device="9051", model="tp-link-er7206")
        self.assertEqual(c.post("/api/topology/assign", json=body).status_code, 403)
        self.assertEqual(c.post("/api/topology/assign", json=body, headers={"X-NB-CSRF": "bad"}).status_code, 403)
        self.assertEqual(c.post("/api/topology/assign", json=body, headers={"X-NB-CSRF": c.csrf, "Origin": "http://evil.example"}).status_code, 403)
        self.assertEqual(c.post("/api/topology/assign", json=body, headers={"X-NB-CSRF": c.csrf}).status_code, 200)
        c.post("/api/topology/reset", json=dict(device="9051"), headers={"X-NB-CSRF": c.csrf})

    def test_logout(self):
        c = self.client()
        c.post("/api/logout", headers={"X-NB-CSRF": c.csrf})
        self.assertEqual(c.get("/api/meta").status_code, 401)

    def test_catalog_api(self):
        c = self.client()
        r = c.get("/api/catalog", params=dict(q="ER7206")).json()
        self.assertTrue(any(i["id"] == "tp-link-er7206" for i in r["items"]))
        fp = c.get("/api/faceplates").json()
        self.assertEqual(set(fp), {"9021", "9022", "9031", "9041", "9051"})
        self.assertEqual(c.post("/api/topology/assign", json=dict(device="100", model="tp-link-er7206"), headers={"X-NB-CSRF": c.csrf}).status_code, 400)
        rack = c.get("/api/rack").json()
        swa = next(s for s in rack["switches"] if s["bridge"] == "labswa")
        self.assertEqual(swa["catalog"]["model_id"], "tp-link-tl-sg3428x")


# ============================== phase 1: terminal ==============================
class TerminalAllowlistTests(unittest.TestCase):
    def setUp(self):
        self.conf = load_conf(KIT)
        self.guests = [dict(vmid=9021, name="lab-pf-main", kind="vm", status="running"), dict(vmid=9031, name="lab-mt-bng", kind="vm", status="running"),
                       dict(vmid=9799, name="lab-admin", kind="ct", status="running"), dict(vmid=9051, name="lab-vyos-er7206", kind="vm", status="running")]

    def test_console_args(self):
        self.assertEqual(TERM.validate_console_args("qm", 9031), ("qm", 9031))
        self.assertEqual(TERM.validate_console_args("pct", "9799"), ("pct", 9799))
        for kind, vmid in (("qm", 100), ("qm", 9800), ("pct", "9021;rm -rf /"), ("bash", 9021), ("qm", "-9021"), ("qm", "9021 9022"), ("pct", "")):
            with self.assertRaises(ValueError, msg="%s %s" % (kind, vmid)):
                TERM.validate_console_args(kind, vmid)

    def test_targets(self):
        t = TERM.build_targets(self.conf, self.guests, {9021, 9031}, True)
        ids = {x["id"] for x in t}
        self.assertTrue({"ssh:pf-main", "ssh:mt-bng", "ssh:admin", "serial:9021", "serial:9031", "ct:9799"} <= ids)
        self.assertNotIn("serial:9051", ids)                              # no serial0 socket -> no console
        for x in t:
            if x["mode"] == "ssh":
                self.assertTrue(x["host"].startswith("172.31.254."))      # setup net only
        t2 = TERM.build_targets(self.conf, self.guests, {9021, 9031}, False)
        self.assertEqual({x["mode"] for x in t2}, {"ssh"})

    def test_find_target(self):
        t = TERM.build_targets(self.conf, self.guests, {9031}, True)
        self.assertEqual(TERM.find_target("ssh:mt-bng", t)["user"], "admin")
        for bad in ("ssh:evil", "ct:100", "serial:9031; id", "../../etc", None, 5, "ssh:root@10.0.0.1"):
            with self.assertRaises(ValueError):
                TERM.find_target(bad, t)

    def test_no_secret_in_targets(self):
        t = TERM.build_targets(self.conf, self.guests, {9031}, True)
        s = json.dumps(t)
        for word in ("isp-lab_rsa", "PRIVATE KEY", "password"):
            self.assertNotIn(word, s)


class ConsoleWrapperTests(unittest.TestCase):
    """Runs a copy of sbin/netbuilder-console with fake qm / pct / logger on PATH."""
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="nbwrap-")
        fb = os.path.join(cls.d, "bin"); os.makedirs(fb)
        cls.log = os.path.join(cls.d, "calls.log")
        fake = textwrap.dedent("""\
            #!/bin/bash
            echo "$(basename "$0") $*" >> %s
            if [ "$1" = config ]; then
              case "$2" in
                9031) echo "name: lab-mt-bng"; echo "serial0: socket";;
                9051) echo "name: lab-vyos-er7206";;
                9100) echo "name: prod-db"; echo "serial0: socket";;
                9799) echo "hostname: lab-admin";;
                9500) echo "hostname: nextcloud";;
                *) echo "no such guest" >&2; exit 2;;
              esac
              exit 0
            fi
            echo "RAN $(basename "$0") $*"
            """) % cls.log
        for n in ("qm", "pct", "logger"):
            p = os.path.join(fb, n); open(p, "w").write(fake); os.chmod(p, 0o755)
        src = open(os.path.join(NB, "sbin", "netbuilder-console")).read()
        src = src.replace("PATH=/usr/sbin:/usr/bin:/sbin:/bin", "PATH=%s:/usr/sbin:/usr/bin:/sbin:/bin" % fb, 1)
        cls.w = os.path.join(cls.d, "netbuilder-console"); open(cls.w, "w").write(src); os.chmod(cls.w, 0o755)

    def run_w(self, *args):
        open(self.log, "w").close()
        r = subprocess.run(["bash", self.w] + list(args), capture_output=True, text=True, timeout=10)
        return r.returncode, r.stdout + r.stderr, open(self.log).read()

    def test_allowed(self):
        rc, out, calls = self.run_w("qm", "9031")
        self.assertEqual(rc, 0, out)
        self.assertIn("RAN qm terminal 9031 -iface serial0", out)
        rc, out, _ = self.run_w("pct", "9799")
        self.assertEqual(rc, 0, out)
        self.assertIn("RAN pct enter 9799", out)

    def test_refused(self):
        cases = [(), ("qm",), ("qm", "9031", "extra"), ("bash", "9031"), ("qm", "100"), ("qm", "9800"), ("qm", "9031;id"),
                 ("qm", "$(id)"), ("qm", "09031"), ("qm", "9100"), ("pct", "9500"), ("qm", "9051"), ("qm", "9999"), ("pct", "9031x")]
        for args in cases:
            rc, out, calls = self.run_w(*args)
            self.assertEqual(rc, 2, "%r -> %s %s" % (args, rc, out))
            self.assertNotIn("RAN", out, args)
            self.assertNotIn("terminal", calls, args)
            self.assertNotIn("enter", calls, args)


@unittest.skipIf(app is None or TestClient is None, "fastapi / httpx not installed")
class TerminalWebSocketTests(unittest.TestCase):
    def client(self):
        AU.write_auth_file(app.AUTH_FILE, "admin", "testpassword1")
        app.AUTH.locked_until = 0
        c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        c.post("/api/login", json=dict(user="admin", password="testpassword1"))
        c.csrf = c.get("/api/session").json()["csrf"]
        return c

    def test_mock_console_session(self):
        c = self.client()
        with c.websocket_connect("/ws/term?csrf=" + c.csrf, headers={"cookie": "nb_session=" + c.cookies.get("nb_session")}) as ws:
            ws.send_text(json.dumps(dict(t="open", target="ct:9799", cols=80, rows=24)))
            got = ""
            for _ in range(40):
                m = json.loads(ws.receive_text())
                if m["t"] == "out":
                    got += m["d"]
                if "lab-admin:~#" in got:
                    break
            self.assertIn("[mock] lab-admin", got)
            ws.send_text(json.dumps(dict(t="in", d="hostname\r")))
            for _ in range(40):
                m = json.loads(ws.receive_text())
                if m["t"] == "out":
                    got += m["d"]
                if got.count("lab-admin:~#") >= 2:
                    break
            ws.send_text(json.dumps(dict(t="close")))
            for _ in range(20):
                m = json.loads(ws.receive_text())
                if m["t"] == "exit":
                    break
        evs = [json.loads(l) for l in open(app.AUDIT_LOG)]
        self.assertIn("term_open", [e["event"] for e in evs])
        self.assertIn("term_close", [e["event"] for e in evs])
        self.assertTrue(c.get("/api/term/recordings").json())

    def test_refused_without_csrf_or_bad_target(self):
        c = self.client()
        from starlette.websockets import WebSocketDisconnect
        with self.assertRaises(WebSocketDisconnect):
            with c.websocket_connect("/ws/term?csrf=wrong", headers={"cookie": "nb_session=" + c.cookies.get("nb_session")}) as ws:
                ws.receive_text()
        with c.websocket_connect("/ws/term?csrf=" + c.csrf, headers={"cookie": "nb_session=" + c.cookies.get("nb_session")}) as ws:
            ws.send_text(json.dumps(dict(t="open", target="ct:100")))
            m = json.loads(ws.receive_text())
            self.assertEqual(m["t"], "err")


class FakeWS:
    """Stands in for the browser WebSocket in the asyncssh test."""
    def __init__(self):
        self.sent, self.q = [], asyncio.Queue()

    async def send_text(self, s):
        self.sent.append(json.loads(s))

    async def receive_text(self):
        m = await self.q.get()
        if m is None:
            from starlette.websockets import WebSocketDisconnect
            raise WebSocketDisconnect(1000)
        return m

    def out(self):
        return "".join(m["d"] for m in self.sent if m["t"] == "out")


@unittest.skipIf(asyncssh is None, "asyncssh not installed")
class SshBrokerTests(unittest.TestCase):
    """Real SSH: a local asyncssh server; the broker connects with the lab key, then with a typed password."""
    def run_case(self, accept_key):
        async def main():
            d = tempfile.mkdtemp(prefix="nbssh-")
            host_key = asyncssh.generate_private_key("ssh-ed25519")
            client_key = asyncssh.generate_private_key("ssh-ed25519")
            kf = os.path.join(d, "lab-ssh-key"); client_key.write_private_key(kf); os.chmod(kf, 0o600)

            class Server(asyncssh.SSHServer):
                def begin_auth(self, username):
                    return True

                def public_key_auth_supported(self):
                    return True

                def validate_public_key(self, username, key):
                    return accept_key and key.export_public_key() == client_key.export_public_key()

                def password_auth_supported(self):
                    return True

                def validate_password(self, username, password):
                    return username == "lab" and password == "s3cret-typed-pw"

            async def handle(proc):
                proc.stdout.write("welcome %s\r\n$ " % proc.get_extra_info("username"))
                try:
                    async for line in proc.stdin:
                        line = line.strip()
                        if line == "exit":
                            break
                        proc.stdout.write("echo:%s\r\n$ " % line)
                except asyncssh.BreakReceived:
                    pass
                proc.exit(0)
            srv = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[host_key], process_factory=handle)
            port = srv.sockets[0].getsockname()[1]
            events = []
            b = TERM.Broker(d, events.append, "proxmox", NB, key_file=kf)
            ws = FakeWS()
            target = dict(id="ssh:subsim", mode="ssh", vmid=9033, guest="lab-subsim", host="127.0.0.1", user="lab", port=port)
            task = asyncio.ensure_future(b.run(ws, "admin", target, 80, 24))
            for _ in range(100):
                await asyncio.sleep(0.05)
                if "welcome" in ws.out() or "Password" in ws.out():
                    break
            if not accept_key:
                self.assertIn("Password for lab@127.0.0.1", ws.out())
                await ws.q.put(json.dumps(dict(t="in", d="s3cret-typed-pw\r")))
                for _ in range(100):
                    await asyncio.sleep(0.05)
                    if "welcome" in ws.out():
                        break
            await ws.q.put(json.dumps(dict(t="in", d="hello\r")))
            for _ in range(100):
                await asyncio.sleep(0.05)
                if "echo:hello" in ws.out():
                    break
            await ws.q.put(json.dumps(dict(t="in", d="exit\r")))
            await asyncio.wait_for(task, 10)
            srv.close()
            rec = open(os.path.join(d, "sessions", os.listdir(os.path.join(d, "sessions"))[0])).read()
            known = json.load(open(os.path.join(d, "ssh-known-hosts.json")))
            return ws, events, rec, known, port
        return asyncio.run(main())

    def test_key_login(self):
        ws, events, rec, known, port = self.run_case(True)
        self.assertIn("welcome lab", ws.out())
        self.assertIn("echo:hello", ws.out())
        self.assertIn("127.0.0.1:%d" % port, known)                        # TOFU host key stored
        self.assertEqual([e["event"] for e in events], ["term_open", "term_close"])
        self.assertNotIn("PRIVATE", json.dumps(events) + rec)

    def test_password_fallback_never_echoed_or_logged(self):
        ws, events, rec, known, port = self.run_case(False)
        self.assertIn("echo:hello", ws.out())
        everything = json.dumps(ws.sent) + json.dumps(events) + rec
        self.assertNotIn("s3cret-typed-pw", everything)


# ============================== phase 2: command center ==============================
class CapacityTests(unittest.TestCase):
    def test_host_defaults(self):
        self.assertEqual(LIVE.HOST_DEFAULT["ram_gb"], 64)
        self.assertEqual(LIVE.HOST_DEFAULT["threads"], 16)
        self.assertIn("Ryzen 7 H255", LIVE.HOST_DEFAULT["cpu"])

    def test_rules(self):
        G = 1073741824
        host = dict(mem_total=64 * G, mem_avail=30 * G, threads=16)
        g = [dict(status="running", maxmem=8 * G, cpus=4)] * 4
        self.assertEqual(LIVE.capacity(host, g)["state"], "ok")
        g = [dict(status="running", maxmem=8 * G, cpus=4)] * 7                   # 56 GB = 87%
        self.assertEqual(LIVE.capacity(host, g)["state"], "warn")
        host2 = dict(mem_total=64 * G, mem_avail=3 * G, threads=16)
        self.assertEqual(LIVE.capacity(host2, g)["state"], "bad")
        g = [dict(status="running", maxmem=1 * G, cpus=8)] * 7                   # 56 vCPU > 48
        c = LIVE.capacity(host, g)
        self.assertEqual(c["state"], "warn")
        self.assertTrue(any("vCPUs" in m for m in c["messages"]))
        self.assertEqual(LIVE.capacity(host, [dict(status="stopped", maxmem=60 * G, cpus=99)])["state"], "ok")

    def test_counter_device_names(self):
        self.assertEqual(LIVE.nic_dev("vm", 9021, 3), "tap9021i3")
        self.assertEqual(LIVE.nic_dev("ct", 9799, 0), "veth9799i0")


@unittest.skipIf(app is None or TestClient is None, "fastapi / httpx not installed")
class CommandCenterApiTests(unittest.TestCase):
    def test_snapshot_and_actions(self):
        AU.write_auth_file(app.AUTH_FILE, "admin", "testpassword1")
        app.AUTH.locked_until = 0
        c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        c.post("/api/login", json=dict(user="admin", password="testpassword1"))
        s = c.get("/api/cc/snapshot").json()
        self.assertGreater(s["summary"]["guests"], 20)
        self.assertTrue(all(g["vmid"] >= 9000 for g in s["guests"]))            # lab guests only
        self.assertEqual(s["summary"]["ping_total"], 7)
        self.assertEqual(s["capacity"]["total_gb"], 64.0)
        self.assertEqual([a["id"] for a in s["quick_actions"]], ["reboot", "shut_port", "run_cmd", "push_config"])
        self.assertTrue(all(a["enabled"] for a in s["quick_actions"]))
        self.assertNotIn("phase 4", json.dumps(s["quick_actions"]))
        self.assertNotIn("read-only in this phase", json.dumps(s))
        self.assertTrue(all("rx_bps" in n for n in s["nics"]))
        self.assertEqual(c.post("/api/cc/power/preview", json=dict(vmid=9021, action="reboot")).status_code, 403)
        self.assertEqual(TestClient(app.app).get("/api/cc/snapshot").status_code, 401)

    def test_events_on_change(self):
        cc = LIVE.CommandCenter(app.A, app.M, app.inventory, [], True)
        asyncio.run(cc.poll())
        vm = next(iter(cc.state["guests"]))
        cc.state["guests"][vm] = dict(cc.state["guests"][vm], status="stopped")
        asyncio.run(cc.poll())
        self.assertTrue(any("-> running" in e["text"] for e in cc.events))


# ============================== phase 4: quick actions ==============================
@unittest.skipIf(app is None or TestClient is None, "fastapi / httpx not installed")
class QuickActionApiTests(unittest.TestCase):
    def setUp(self):
        AU.write_auth_file(app.AUTH_FILE, "admin", "testpassword1")
        app.AUTH.locked_until = 0
        self.c = TestClient(app.app, base_url="http://127.0.0.1:8090")
        self.assertEqual(self.c.post("/api/login", json=dict(user="admin", password="testpassword1")).status_code, 200)
        self.h = {"X-NB-CSRF": self.c.get("/api/session").json()["csrf"]}

    def post(self, path, body, headers="default"):
        if headers == "default":
            headers = self.h
        return self.c.post(path, json=body, headers=headers)

    def test_auth_and_csrf_on_every_action(self):
        anon = TestClient(app.app)
        calls = [
            ("/api/cc/power/preview", dict(vmid=9021, action="reboot")),
            ("/api/cc/port/preview", dict(vmid=9021, idx=7, shut=True)),
            ("/api/cc/run", dict(targets=["pf-main"], command="show version")),
            ("/api/cc/config/preview", dict(target="vyos", text="set system host-name lab-vyos-er7206\n")),
        ]
        for path, body in calls:
            self.assertEqual(anon.post(path, json=body).status_code, 401, path)
            self.assertEqual(self.c.post(path, json=body).status_code, 403, path)

    def test_reboot_mock_and_refuse_non_lab(self):
        refused = self.post("/api/cc/power/preview", dict(vmid=100, action="reboot"))
        self.assertEqual(refused.status_code, 403)
        self.assertIn("not a lab", refused.json()["detail"])
        self.assertEqual(self.post("/api/cc/power/preview", dict(vmid=9021, action="nope")).status_code, 400)
        pv = self.post("/api/cc/power/preview", dict(vmid=9021, action="reboot")).json()
        self.assertEqual(pv["guest"], "lab-pf-main")
        self.assertEqual(pv["command"], "qm reboot 9021")
        self.assertIn("/qemu/9021/status/reboot", pv["api"])
        bad = self.post("/api/cc/power/apply", dict(vmid=9021, action="reboot", token="not-the-token"))
        self.assertEqual(bad.status_code, 409)
        applied = self.post("/api/cc/power/apply", dict(vmid=pv["vmid"], action=pv["action"], token=pv["token"]))
        self.assertEqual(applied.status_code, 200, applied.text)
        body = applied.json()
        self.assertEqual(body["result"]["status"], "running")
        g = next(x for x in app.A.list_guests() if x["vmid"] == 9021)
        self.assertEqual(g["status"], "running")
        log = open(app.AUDIT_LOG).read()
        self.assertIn("cc_power", log)
        self.assertIn("qm reboot 9021", log)
        self.assertNotIn("PVEAPIToken", log)
        self.assertNotIn("PRIVATE KEY", log)
        self.assertTrue(any("reboot" in e["text"] and e["source"] == "lab-pf-main" for e in app.CC.events))

    def test_power_off_in_live_mode_explains_nb_power(self):
        calls = []
        real = app.A.power
        app.A.power = lambda *a, **k: calls.append(a)
        app.POWER = False
        app.A.mode = "proxmox"
        try:
            r = self.post("/api/cc/power/preview", dict(vmid=9021, action="reboot"))
            self.assertEqual(r.status_code, 403)
            self.assertIn("NB_POWER=1 bash ./scripts/20-netbuilder.sh", r.json()["detail"])
            r2 = self.post("/api/cc/power/apply", dict(vmid=9021, action="reboot", token="x"))
            self.assertEqual(r2.status_code, 403)
            self.assertEqual(calls, [])
            view = LIVE.quick_action_view(False, False, True, True)
            reboot = next(a for a in view if a["id"] == "reboot")
            self.assertFalse(reboot["enabled"])
            self.assertIn("NB_POWER=1", reboot["why"])
        finally:
            app.A.power = real
            app.A.mode = "mock"
            app.POWER = os.environ.get("NB_POWER", "0") == "1"

    def test_shut_port_digest_undo_and_vmbr_refusal(self):
        vmbr = self.post("/api/cc/port/preview", dict(vmid=9650, idx=0, shut=True))
        self.assertEqual(vmbr.status_code, 403)
        self.assertIn("vmbr", vmbr.json()["detail"])
        self.assertEqual(self.post("/api/cc/port/preview", dict(vmid=100, idx=0, shut=True)).status_code, 403)
        seen = {}
        real = app.A.set_net

        def wrap(kind, vmid, key, value, digest=None):
            seen["digest"] = digest
            return real(kind, vmid, key, value, digest)

        app.A.set_net = wrap
        try:
            pv = self.post("/api/cc/port/preview", dict(vmid=9021, idx=7, shut=True))
            self.assertEqual(pv.status_code, 200, pv.text)
            pv = pv.json()
            self.assertIn("link_down=1", pv["command"])
            self.assertTrue(pv["command"].startswith("qm set 9021 --net7 "))
            self.assertIn("link_down=1", pv["after_link"])
            self.assertIn("link_down=0", pv["before_link"])
            self.assertTrue(pv["undo_command"])
            self.assertIn("/qemu/9021/config", pv["api"])
            self.assertTrue(pv["digest"])
            self.assertEqual(self.post("/api/cc/port/apply", dict(vmid=9021, idx=7, shut=True, token="stale")).status_code, 409)
            applied = self.post("/api/cc/port/apply", dict(vmid=9021, idx=7, shut=True, token=pv["token"]))
            self.assertEqual(applied.status_code, 200, applied.text)
            self.assertEqual(seen.get("digest"), pv["digest"])
            entry = applied.json()
            self.assertIn("link_down=1", app.A.config("vm", 9021)["net7"])
            logged = [x for x in app._actions() if x.get("id") == entry["id"]]
            self.assertEqual(len(logged), 1)
            self.assertIn("link_down=1", logged[0]["command"])
            undone = self.c.post("/api/cable/undo/" + entry["id"], headers=self.h)
            self.assertEqual(undone.status_code, 200, undone.text)
            self.assertNotIn("link_down=1", app.A.config("vm", 9021)["net7"])
            audit = open(app.AUDIT_LOG).read()
            self.assertIn("cc_port", audit)
        finally:
            app.A.set_net = real

    def test_port_apply_respects_allow_edit(self):
        app.ALLOW_EDIT = False
        try:
            snap = self.c.get("/api/cc/snapshot").json()
            shut = next(a for a in snap["quick_actions"] if a["id"] == "shut_port")
            self.assertFalse(shut["enabled"])
            self.assertIn("NB_ALLOW_EDIT", shut["why"])
            pv = self.post("/api/cc/port/preview", dict(vmid=9021, idx=7, shut=True))
            self.assertEqual(pv.status_code, 200, pv.text)
            denied = self.post("/api/cc/port/apply", dict(vmid=9021, idx=7, shut=True, token=pv.json()["token"]))
            self.assertEqual(denied.status_code, 403)
            self.assertIn("NB_ALLOW_EDIT", denied.json()["detail"])
        finally:
            app.ALLOW_EDIT = True

    def test_run_many_mock_scrubs_secrets_and_rejects_outsider(self):
        outsider = self.post("/api/cc/run", dict(targets=["pve-host"], command="id"))
        self.assertEqual(outsider.status_code, 403)
        self.assertIn("not an allowed", outsider.json()["detail"])
        secret = self.post("/api/cc/run", dict(targets=["admin"], command="cat /var/lib/isp-lab/secrets.env"))
        self.assertEqual(secret.status_code, 403)
        self.assertNotIn("CANARY-SHOULD-NOT-LEAK", secret.text)
        audit = open(app.AUDIT_LOG).read()
        self.assertIn("cc_refuse", audit)
        self.assertNotIn("/var/lib/isp-lab/secrets.env", audit)
        multi = self.post("/api/cc/run", dict(targets=["pf-main", "vyos", "mt-bng"], command="show version", timeout=10))
        self.assertEqual(multi.status_code, 200, multi.text)
        body = multi.json()
        self.assertEqual({r["id"] for r in body["results"]}, {"pf-main", "vyos", "mt-bng"})
        self.assertTrue(all(r["rc"] == 0 and "mock" in r["stdout"] for r in body["results"]))
        self.assertTrue(body["mock"])
        leaked = self.post("/api/cc/run", dict(targets=["subsim"], command="echo password=hunter2"))
        self.assertEqual(leaked.status_code, 200, leaked.text)
        self.assertNotIn("hunter2", leaked.text)
        self.assertNotIn("hunter2", open(app.AUDIT_LOG).read())
        self.assertIn("cc_run", open(app.AUDIT_LOG).read())
        codes = self.post("/api/cc/run", dict(targets=["admin", "subsim"], command="exit 3"))
        self.assertTrue(all(r["rc"] == 3 for r in codes.json()["results"]))

    def test_config_diff_backup_and_rollback(self):
        text = "set system host-name lab-vyos-er7206\n"
        presets = self.c.get("/api/cc/config/presets", params=dict(target="mt-bng")).json()
        self.assertTrue(any("CAKE" in p["title"] or "cake" in p["title"] for p in presets))
        preset = self.c.get("/api/cc/config/preset", params=dict(target="vyos", id="vyos-hostname")).json()
        self.assertIn("set system host-name", preset["text"])
        cur = os.path.join(app.STATE, "device-config", "vyos.conf")
        if os.path.exists(cur):
            os.remove(cur)
        bad = self.post("/api/cc/config/preview", dict(target="not-a-device", text=text))
        self.assertEqual(bad.status_code, 403)
        path = self.post("/api/cc/config/preview", dict(target="vyos", text="source /var/lib/isp-lab/secrets.env\n"))
        self.assertEqual(path.status_code, 403)
        pv = self.post("/api/cc/config/preview", dict(target="vyos", text=text))
        self.assertEqual(pv.status_code, 200, pv.text)
        pv = pv.json()
        self.assertIn("+set system host-name lab-vyos-er7206", pv["diff"])
        self.assertIn("---", pv["diff"])
        self.assertEqual(pv["kind"], "vyos")
        stale = self.post("/api/cc/config/apply", dict(target="vyos", text=text, token="nope"))
        self.assertEqual(stale.status_code, 409)
        applied = self.post("/api/cc/config/apply", dict(target="vyos", text=pv["after"], token=pv["token"]))
        self.assertEqual(applied.status_code, 200, applied.text)
        applied = applied.json()
        self.assertTrue(applied["remote"]["ok"])
        self.assertEqual(applied["remote"]["mode"], "mock")
        bak = os.path.join(app.STATE, "config-backups", applied["backup"])
        self.assertTrue(os.path.isfile(bak))
        self.assertEqual(open(os.path.join(app.STATE, "device-config", "vyos.conf")).read(), pv["after"])
        rb = self.post("/api/cc/config/rollback/preview", dict(target="vyos", backup=applied["backup"]))
        self.assertEqual(rb.status_code, 200, rb.text)
        rb = rb.json()
        self.assertIn("-set system host-name lab-vyos-er7206", rb["diff"])
        done = self.post("/api/cc/config/rollback", dict(target="vyos", backup=applied["backup"], token=rb["token"]))
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(app.CFG.current("vyos"), "")
        self.assertEqual(self.post("/api/cc/config/rollback/preview", dict(target="vyos", backup="../secrets.env")).status_code, 400)
        audit = open(app.AUDIT_LOG).read()
        self.assertIn("cc_config", audit)
        self.assertNotIn("hunter2", audit)
        self.assertNotIn("set system host-name", audit)


if __name__ == "__main__":
    unittest.main()
