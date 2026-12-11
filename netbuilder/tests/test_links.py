"""Inter-link roles, device access, and the vmbr1 external host bridge on Topology and Cabling."""
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
import sys
sys.path.insert(0, os.path.join(NB, "backend"))

import links as LK  # noqa: E402

try:
    import app
except ImportError:
    app = None

JS = open(os.path.join(NB, "web-static", "app.js"), encoding="utf-8").read()
HTML = open(os.path.join(NB, "web-static", "index.html"), encoding="utf-8").read()
NEEDED = ("ISP / WAN", "HA / CARP Sync", "ISL LACP", "Core SFP+ Trunk", "Subscriber / PON", "Management / OOB", "Home / LAN", "External Host")


class ClassifyTests(unittest.TestCase):
    def test_legend_has_the_named_roles(self):
        labels = [row["label"] for row in LK.legend()]
        for name in NEEDED:
            self.assertIn(name, labels)
        ids = [row["id"] for row in LK.legend()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len({row["color"] for row in LK.legend()}), len(ids))

    def test_cable_plan_roles(self):
        self.assertEqual(LK.classify("labisp1", cable="C01", role="WAN ISP1 (LAN1)"), "isp")
        self.assertEqual(LK.classify("labsync1", cable="C11", member="lagg1", role="lagg1 member LAN6: pfsync + XMLRPC"), "ha")
        self.assertEqual(LK.classify("labswa", cable="C13", role="lagg0 member SFP1 (FAILOVER primary)", trunks="21;41;51;52;60;99"), "trunk")
        self.assertEqual(LK.classify("labswa", cable="C19", tag=21, role="bond-up member (active-backup primary)"), "uplink")
        self.assertEqual(LK.classify("labpon", cable="C21", member="bond-olt"), "pon")
        self.assertEqual(LK.classify("labjump", role="LAB ONLY setup port"), "mgmt")
        self.assertEqual(LK.classify("labswb", cable="C28", tag=99), "mgmt")
        self.assertEqual(LK.classify("labhome", cable="C33", trunks="40;43;44;45;46"), "home")
        self.assertEqual(LK.classify("lablan", cable="C35"), "home")
        self.assertEqual(LK.classify("vmbr1"), "external")
        self.assertEqual(LK.classify("", host="isl"), "isl")
        self.assertEqual(LK.classify("", host="svca"), "trunk")
        self.assertEqual(LK.classify("labinet", host="inet"), "isp")

    def test_external_edge_gets_access_without_a_model(self):
        nodes = [dict(id="g:9650", label="lab-wifi5soft\nVM 9650", vmid=9650)]
        edges = [dict(id="e:9650:0", source="g:9650", target="br:vmbr1", label="", state="up", vmid=9650, idx=0)]
        nodes.append(dict(id="br:vmbr1", label="vmbr1\nexternal host", type="switch", external=True,
                          note="Read-only host bridge vmbr1. Not a lab switch: Network Builder does not edit it."))
        inv = dict(guests=[dict(vmid=9650, name="lab-wifi5soft", dtype="unknown", role="(not in the kit plan)", kind="vm", status="running", nics=[
            dict(idx=0, key="net0", live=dict(bridge="vmbr1", tag=None, trunks=None, link_down=False), planned=None, mismatches=[])])])
        LK.decorate(nodes, edges, inv, None)
        self.assertEqual(edges[0]["role"], "external")
        self.assertEqual(edges[0]["role_label"], "External Host")
        acc = next(n["access"] for n in nodes if n["id"] == "g:9650")
        self.assertTrue(acc["connections"])
        self.assertIn("vmbr1", acc["summary"].lower() + " ".join(acc["upstream"]).lower())
        ext = LK.external_switches(inv, None)
        self.assertEqual(ext[0]["bridge"], "vmbr1")
        self.assertTrue(ext[0]["external"])
        self.assertEqual(ext[0]["ports"][0]["occupant"]["vmid"], 9650)
        self.assertIn("read-only", ext[0]["note"].lower())


@unittest.skipIf(app is None, "fastapi not installed")
class TopologyRoleTests(unittest.TestCase):
    def setUp(self):
        if hasattr(app.A, "reset"):
            app.A.reset()

    def test_live_plan_roles_and_access(self):
        t = app.api_topology()
        labels = [row["label"] for row in t["legend"]]
        for name in NEEDED:
            self.assertIn(name, labels)
        ids = {n["id"] for n in t["nodes"]}
        roles = {row["id"] for row in t["legend"]}
        seen = set()
        for e in t["edges"]:
            self.assertIn(e["source"], ids, e["id"])
            self.assertIn(e["target"], ids, e["id"])
            self.assertIn(e["role"], roles, e["id"])
            seen.add(e["role"])
        for role in ("isp", "ha", "isl", "trunk", "uplink", "pon", "mgmt", "home", "external"):
            self.assertIn(role, seen, role)
        by_id = {e["id"]: e for e in t["edges"]}
        self.assertEqual(by_id["isl"]["role"], "isl")
        self.assertEqual(by_id["e:9021:0"]["role"], "isp")
        self.assertEqual(by_id["e:9021:5"]["role"], "ha")
        self.assertEqual(by_id["e:9021:7"]["role"], "trunk")
        self.assertEqual(by_id["e:9031:0"]["role"], "uplink")
        self.assertEqual(by_id["e:9031:2"]["role"], "pon")
        self.assertEqual(by_id["e:9021:9"]["role"], "mgmt")
        self.assertEqual(by_id["e:9041:2"]["role"], "home")
        self.assertEqual(by_id["e:9650:0"]["role"], "external")
        self.assertEqual(by_id["e:9650:0"]["target"], "br:vmbr1")
        wifi = next(n for n in t["nodes"] if n["id"] == "br:vmbr1")
        self.assertTrue(wifi.get("external"))
        self.assertIn("read-only", wifi.get("note", "").lower())
        main = next(n for n in t["nodes"] if n["id"] == "g:9021")
        acc = main["access"]
        self.assertGreater(len(acc["connections"]), 4)
        self.assertTrue(acc["summary"])
        self.assertTrue(acc["upstream"])
        self.assertTrue(acc["downstream"])
        self.assertTrue(any("21" in v for v in acc["vlans"]))
        self.assertTrue(acc["reaches"])
        joined = " ".join(c["role"] for c in acc["connections"])
        for role in ("isp", "ha", "trunk"):
            self.assertIn(role, joined)

    def test_rack_draws_vmbr1_read_only_and_refuses_edits(self):
        rack = app.api_rack()
        ext = next(s for s in rack["switches"] if s["bridge"] == "vmbr1")
        self.assertTrue(ext["external"])
        self.assertEqual(ext["ports"][0]["occupant"]["name"], "lab-wifi5soft")
        self.assertEqual(ext["ports"][0]["occupant"]["role"], "external")
        self.assertIn("read-only", ext["note"].lower())
        guest = next(g for g in rack["guests"] if g["vmid"] == 9650)
        self.assertEqual(guest["nics"][0]["role"], "external")
        self.assertTrue(guest["access"]["connections"])
        swa = next(s for s in rack["switches"] if s["bridge"] == "labswa")
        self.assertTrue(swa["access"]["summary"])
        self.assertIn(swa["access"]["connections"][0]["role"], {row["id"] for row in LK.legend()})
        with self.assertRaises(Exception) as cm:
            app._preview(dict(vmid=9021, idx=0, action="move", bridge="vmbr1", port="P1"))
        self.assertEqual(getattr(cm.exception, "status_code", None), 403)
        # a NIC that is already on vmbr1 cannot be edited either
        with self.assertRaises(Exception) as cm2:
            app._preview(dict(vmid=9650, idx=0, action="unplug"))
        self.assertEqual(getattr(cm2.exception, "status_code", None), 403)


class GlowFrontEndTests(unittest.TestCase):
    def test_subtabs_legend_and_vmbr1_guard(self):
        self.assertIn('data-view="basic"', HTML)
        self.assertIn('data-view="links"', HTML)
        self.assertIn('id="linkLegend"', HTML)
        self.assertIn("Basic Topology", HTML)
        self.assertIn("Inter-Link View", HTML)
        self.assertIn("function selectTopoNode", JS)
        self.assertIn("function selectRackDevice", JS)
        self.assertIn("function selectTopoEdge", JS)
        self.assertIn("function toggleLegend", JS)
        self.assertIn('S.cable.kind === "device"', JS)
        # one cable: the hot set is that cable's id; a device uses every connected id
        self.assertIn('S.cable.kind === "device" ? (S.cable.cableIds || []) : [S.cable.id]', JS)
        self.assertIn('edge.removeClass("dim").addClass("hot lbl")', JS)
        self.assertIn('node.connectedEdges()', JS)
        self.assertIn("br:vmbr1", JS)
        self.assertIn('String(end).indexOf("br:")', JS)
        self.assertIn("external host", JS)
        self.assertIn("function clearCableFocus", JS)
        self.assertIn('if (e.key !== "Escape"', JS)


@unittest.skipIf(app is None, "fastapi not installed")
class FreePortAndBondTests(unittest.TestCase):
    def setUp(self):
        if hasattr(app.A, "reset"):
            app.A.reset()

    def test_picker_hides_occupied_sw_ports(self):
        switches = {s["bridge"]: s for s in app.switch_port_choices()}
        for br in ("labswa", "labswb"):
            ports = {p["name"]: p for p in switches[br]["ports"]}
            for name in ("P1", "P2", "P3", "P4", "P25", "P26", "P27", "P28"):
                self.assertTrue(ports[name]["used"], "%s %s should be occupied" % (br, name))
            for name in ("P6", "P7", "P9", "P16"):
                self.assertFalse(ports[name]["used"], "%s %s should be free" % (br, name))
            self.assertEqual(switches[br]["free"], sum(1 for p in ports.values() if not p["used"]))
            self.assertGreater(switches[br]["free"], 0)
        self.assertTrue(switches["labswb"]["ports"][4]["name"] == "P5" and switches["labswb"]["ports"][4]["used"])
        self.assertFalse(next(p["used"] for p in switches["labswa"]["ports"] if p["name"] == "P5"))
        sync = switches["labsync1"]
        self.assertEqual(sync["free"], 0)
        self.assertTrue(all(p["used"] for p in sync["ports"]))
        meta = app.sim_meta()
        swa = next(s for s in meta["switches"] if s["bridge"] == "labswa")
        self.assertNotIn("P1", [p["name"] for p in swa["ports"] if not p["used"]])
        self.assertIn("P6", [p["name"] for p in swa["ports"] if not p["used"]])

    def test_bond_members_are_separate_ports_and_no_port_has_two_cables(self):
        rack = app.api_rack()
        ends = []
        for s in rack["switches"]:
            for p in s["ports"]:
                if p.get("occupant"):
                    ends.append((s["bridge"], p["name"]))
        for hl in rack["host_links"]:
            ends.append(tuple(hl["a"]))
            ends.append(tuple(hl["b"]))
        dupes = {}
        for end in ends:
            dupes[end] = dupes.get(end, 0) + 1
        dupes = {k: v for k, v in dupes.items() if v > 1}
        self.assertEqual(dupes, {})
        by = {hl["id"]: hl for hl in rack["host_links"]}
        self.assertEqual(tuple(by["C24"]["b"]), ("labsvc", "nic0"))
        self.assertEqual(tuple(by["C25"]["b"]), ("labsvc", "nic1"))
        self.assertIn("bond0 (active-backup)", by["C24"]["label"])
        self.assertIn("bond0 (active-backup)", by["C25"]["label"])
        svc = next(s for s in rack["switches"] if s["bridge"] == "labsvc")
        names = [p["name"] for p in svc["ports"]]
        self.assertEqual(names[:2], ["nic0", "nic1"])
        self.assertNotIn("bond0", names)
        nic = {p["name"]: p for p in svc["ports"]}
        self.assertIn("bond0 (active-backup)", nic["nic0"]["host"])
        self.assertIn("C24", nic["nic0"]["host"])
        self.assertIn("C25", nic["nic1"]["host"])
        self.assertFalse(nic["nic0"].get("occupant"))
        self.assertFalse(nic["nic1"].get("occupant"))


class FreePortFrontEndTests(unittest.TestCase):
    def test_both_pickers_filter_and_empty_state(self):
        self.assertIn("No available ports", JS)
        self.assertIn("function paintFreePorts", JS)
        self.assertIn("function freePortOptions", JS)
        self.assertIn('id="sP"', JS)
        self.assertIn('id="pPort"', JS)
        self.assertIn('id="sFree"', JS)
        self.assertIn('id="pFree"', JS)
        self.assertIn("!p.used", JS)
        self.assertIn("btn.disabled = r.count === 0", JS)


if __name__ == "__main__":
    unittest.main()
