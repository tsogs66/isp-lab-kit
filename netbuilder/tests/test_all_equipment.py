"""Static checks for the Cables tab "All equipment" view (web-static/app.js) and the router/firewall faceplates
(v2: drawn from the model catalog, see backend/catalog.py)."""
import os, re, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
JS = open(os.path.join(NB, "web-static", "app.js"), encoding="utf-8").read()
MOCK = os.path.join(NB, "mock")


def mock_vmids():
    ids = set()
    for d in ("qemu", "lxc"):
        for f in os.listdir(os.path.join(MOCK, d)):
            m = re.match(r"(\d+)\.conf$", f)
            if m and 9000 <= int(m.group(1)) <= 9799:
                ids.add(int(m.group(1)))
    return ids


class AllEquipmentTests(unittest.TestCase):
    def tier_block(self):
        a = JS.index("const EQ_TIERS = [")
        b = JS.index("\n];", a)
        return JS[a:b]

    def test_dropdown_has_all_equipment_and_keeps_old_options(self):
        self.assertIn('<option value="equip">All equipment</option>', JS)
        self.assertIn('<option value="all">All switches</option>', JS)
        self.assertIn('<option value="core">Core: SW-A, SW-B, vmbr0</option>', JS)
        self.assertIn('f.value = cur || "core"', JS)          # default unchanged
        self.assertIn('if (filt === "equip")', JS)

    def test_every_mock_guest_is_placed_in_a_tier(self):
        tb = self.tier_block()
        placed = set(int(x) for x in re.findall(r"\b(9\d{3})\b", tb))
        placed |= set(range(9011, 9016))                         # [1..5].map(i => 9010 + i)
        missing = sorted(mock_vmids() - placed)
        self.assertEqual(missing, [], "guests missing from EQ_TIERS: %s" % missing)

    def test_every_bridge_is_placed_in_a_tier(self):
        tb = self.tier_block()
        for br in ["labinet", "labisp", "labsync1", "labsync2", "labswa", "labswb", "labsvc", "labpon", "labolt",
                   "labhome", "labcctv", "lablan", "labjump"]:
            if br == "labjump":   # SETUP net: added as its own tier only when the SETUP checkbox is ticked
                self.assertIn('tiers.push({label: "SETUP net (labjump)"', JS)
                continue
            self.assertIn(br, tb, br)

    def test_ports_and_cables_keep_click_and_edit_handlers(self):
        fn = JS[JS.index("function drawAllEquipment"):JS.index("function drawEqSwitch")]
        self.assertIn("portDetails(o.vmid, o.idx", fn)
        self.assertIn("cableMenu(o, s, p)", fn)
        self.assertIn("startDrag(ev, o, s, p, b, svg)", fn)
        self.assertIn("R.host_links", fn)
        sw = JS[JS.index("function drawEqSwitch"):JS.index("function drawEqGuest")]
        self.assertIn('"data-bridge": s.bridge', sw)               # edit-mode drop target
        self.assertIn("portDetails(o.vmid, o.idx", sw)


if __name__ == "__main__":
    unittest.main()


def mock_nics(vmid):
    nics = []
    for line in open(os.path.join(MOCK, "qemu", "%d.conf" % vmid), encoding="utf-8"):
        m = re.match(r"net(\d+):", line)
        if m:
            nics.append(dict(idx=int(m.group(1)), key="net" + m.group(1)))
    return nics


def render_faceplates():
    """v2: faceplates come from the model catalog (backend/catalog.py + topology/kit-default.yaml) instead of the
    hardcoded FACEPLATES const in app.js. Render them in the old JS-literal shape so the part 1 assertions still apply."""
    import sys, tempfile
    sys.path.insert(0, os.path.join(NB, "backend"))
    import catalog as CAT
    cat = CAT.Catalog(NB, tempfile.mkdtemp(prefix="nbfp-"))
    topo = CAT.Topology(NB, tempfile.mkdtemp(prefix="nbfp-"), cat)
    out = ["const FACEPLATES = {"]
    for vmid in (9021, 9022, 9031, 9041, 9051):
        fp = topo.faceplate(vmid, mock_nics(vmid))
        rows = []
        for r in fp["rows"]:
            cells = []
            for p in r:
                s = 'port: "%s"' % p["port"]
                if p.get("nic") is not None:
                    s += ", nic: %d" % p["nic"]
                if p.get("badge"):
                    s += ', badge: "%s"' % p["badge"]
                s += ', media: "%s", speed: "%s"' % (p["media"], p.get("speed", ""))
                cells.append("{" + s + "}")
            rows.append("[" + ", ".join(cells) + "]")
        out.append('  %d: {model: "%s", ref: "%s", refUrl: "%s", rows: [%s]},' % (vmid, fp["model"], fp.get("ref", ""), fp.get("refUrl", ""), ", ".join(rows)))
    return "\n".join(out)


_FP = None


class FaceplateTests(unittest.TestCase):
    def block(self):
        global _FP
        if _FP is None:
            _FP = render_faceplates()
        return _FP

    def device(self, vmid):
        tb = self.block()
        a = tb.index("  %d: {" % vmid)
        b = tb.find("\n  9", a + 5)
        return tb[a:b if b > 0 else len(tb)]

    def mapped(self, vmid):
        return sorted(int(x) for x in re.findall(r"nic: (\d+)", self.device(vmid)))

    def test_router_and_firewall_faceplates_exist(self):
        for vmid in (9021, 9022, 9031, 9041, 9051):
            self.assertIn("  %d: {" % vmid, self.block())

    def test_every_vm_nic_is_mapped_once(self):
        expect = {9021: 10, 9022: 10, 9031: 6, 9041: 5, 9051: 4}   # NICs in the mock data
        for vmid, n in expect.items():
            m = self.mapped(vmid)
            self.assertEqual(m, list(range(n)), "vmid %s maps %s" % (vmid, m))

    def test_faceplate_ports_have_hardware_names_and_badges(self):
        mt = self.device(9031)
        for p in ["ether1", "ether8", "SFP+"]:
            self.assertIn('port: "%s"' % p, mt)
        edge = self.device(9021)
        for p in ["LAN%d" % i for i in range(1, 11)] + ["SFP+%d" % i for i in range(1, 5)]:
            self.assertIn('port: "%s"' % p, edge)
        for p in ["WAN1", "SYNC2*", "SETUP*"]:
            self.assertNotIn('port: "%s"' % p, edge)
        for b in ["ISP1", "ISP5", "SYNC", "TRUNK"]:
            self.assertIn('badge: "%s"' % b, edge)
        vy = self.device(9051)
        self.assertIn('port: "SFP WAN"', vy)
        self.assertIn('port: "WAN/LAN1"', vy)

    def test_both_views_draw_faceplates_and_clicks_show_mapping(self):
        rack = JS[JS.index("function drawRack()"):JS.index("const EQ_TIERS")]
        self.assertIn("drawFaceplate(svg, g,", rack)                       # per-group views
        self.assertIn("if (fpOf(g)) return drawFaceplate", JS)            # All equipment view
        self.assertIn("nicPos[g.vmid + \":\" + n.idx]", JS[JS.index("function drawFaceplate"):])   # cables end on the faceplate port
        self.assertIn("Faceplate port <b>${esc(fp.port)}</b>", JS)


class SfpPortTests(unittest.TestCase):
    """SFP / SFP+ / combo connectors on the Cables-tab faceplates (vendor specs)."""

    @classmethod
    def setUpClass(cls):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
        import labmodel
        kit = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        cls.M = labmodel.LabModel(kit)

    def media(self, bridge):
        s = self.M.switch(bridge)
        return {p["name"]: p["media"] for p in s["ports"]}

    def test_core_switches_p25_p28_are_sfp_plus(self):
        for br in ("labswa", "labswb"):
            m = self.media(br)
            self.assertEqual(len(m), 28)
            for n in range(1, 25):
                self.assertEqual(m["P%d" % n], "rj45")
            for n in range(25, 29):
                self.assertEqual(m["P%d" % n], "sfp+")

    def test_trunks_and_isl_land_on_sfp_plus(self):
        for br in ("labswa", "labswb"):
            ports = {p["name"]: p for p in self.M.switch(br)["ports"]}
            self.assertEqual(ports["P25"]["mode"], "trunk")
            self.assertEqual(ports["P26"]["mode"], "trunk")
            self.assertEqual(ports["P27"]["mode"], "isl")
            self.assertEqual(ports["P28"]["mode"], "isl")

    def test_home_cctv_lab_olt_connectors(self):
        home = self.media("labhome")
        self.assertEqual([home["P9"], home["P10"]], ["sfp", "sfp"])       # TL-SG2210MP: 2x 1G SFP
        self.assertEqual(home["P1"], "rj45")
        cctv = self.media("labcctv")
        self.assertEqual([cctv["G1"], cctv["G2"]], ["combo", "combo"])    # Hikvision DS-3E1326P-E gigabit uplinks
        self.assertEqual(sum(1 for k in cctv if k.startswith("P")), 24)
        self.assertTrue(all(v == "rj45" for k, v in self.media("lablan").items()))  # TL-SG2008P: no SFP
        olt = self.media("labpon")
        self.assertEqual([olt["GE1"], olt["GE2"]], ["sfp+", "sfp+"])
        self.assertEqual(sum(1 for v in olt.values() if v == "pon"), 8)
        self.assertEqual(sum(1 for v in olt.values() if v == "sfp"), 4)

    def test_speed_is_reported(self):
        for s in self.M.switches:
            for p in s["ports"]:
                self.assertTrue(p.get("speed"), "%s %s" % (s["bridge"], p["name"]))

    def test_edge_uses_generic_1u_firewall_with_real_ports_only(self):
        for v in (9021, 9022):
            d = FaceplateTests().device(v)
            self.assertIn('Generic 1U firewall', d)
            self.assertIn('inctel.com.cn/product/1u-firewall-appliance-intel-atom-c3000-10x-lan-4x-sfp/', d)   # reference model URL
            self.assertNotIn('media: "lab"', d)                                          # no dashed lab-only strip
            self.assertNotIn('8200', d)
            rj = re.findall(r'port: "(LAN\d+)", nic: (\d+)', d)
            self.assertEqual(sorted(int(n) for _, n in rj), [0, 1, 2, 3, 4, 5, 6, 9])       # ISP1-5, SYNC1, SYNC2, SETUP on RJ45
            self.assertEqual(len(re.findall(r'port: "LAN\d+"', d)), 10)                  # 2 spare RJ45
            self.assertRegex(d, r'port: "SFP\+1", nic: 7, badge: "TRUNK", media: "sfp\+"')
            self.assertRegex(d, r'port: "SFP\+2", nic: 8, badge: "TRUNK", media: "sfp\+"')
            self.assertIn('port: "SFP+3", media: "sfp+"', d)
            self.assertIn('port: "SFP+4", media: "sfp+"', d)

    def test_home_pfsense_4100_fits_all_its_nics(self):
        d = FaceplateTests().device(9041)
        self.assertIn('Netgate 4100', d)
        self.assertEqual(sorted(int(n) for n in re.findall(r'nic: (\d+)', d)), [0, 1, 2, 3, 4])

    def test_faceplate_ports_carry_connector_speed(self):
        ft = FaceplateTests()
        for v in (9021, 9022, 9031, 9041, 9051):
            d = ft.device(v)
            ports = len(re.findall(r"port: ", d))
            self.assertEqual(ports, len(re.findall(r"speed: ", d)), "vmid %s" % v)
        self.assertIn('portShape(pg, p.media', JS)
        self.assertIn('connector " + esc(fp.speed)', JS)
