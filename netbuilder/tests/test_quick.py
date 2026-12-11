"""Phase 4 quick-action units that do not need the HTTP app: guards, scrubbing, mock concurrency, config snapshots."""
import asyncio
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
KIT = os.environ.get("NB_KIT_DIR") or os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))

import quick as QU          # noqa: E402
import live as LIVE         # noqa: E402
from adapters import AdapterError, MockAdapter  # noqa: E402
from labmodel import LabModel  # noqa: E402

M = LabModel(KIT)


class GuardTests(unittest.TestCase):
    def test_non_lab_guest_and_vmbr_bridge(self):
        class Fake:
            def list_guests(self):
                return [dict(vmid=100, name="nextcloud", kind="vm", status="running"),
                        dict(vmid=9021, name="prod-thing", kind="vm", status="running"),
                        dict(vmid=9031, name="lab-mt-bng", kind="vm", status="running")]

        fake = Fake()
        with self.assertRaises(QU.QuickError) as cm:
            QU.lab_guest(fake, M, 100)
        self.assertEqual(cm.exception.status, 403)
        with self.assertRaises(QU.QuickError):
            QU.lab_guest(fake, M, 9021)          # right VMID, name does not start with lab-
        g = QU.lab_guest(fake, M, "9031")
        self.assertEqual(g["name"], "lab-mt-bng")
        with self.assertRaises(QU.QuickError) as cm:
            QU.assert_lab_bridge(M, "vmbr0")
        self.assertIn("vmbr", cm.exception.detail)
        with self.assertRaises(QU.QuickError):
            QU.assert_lab_bridge(M, "vmbr1")
        self.assertEqual(QU.assert_lab_bridge(M, "labswa"), "labswa")

    def test_power_help_when_live_and_disabled(self):
        guest = dict(vmid=9021, name="lab-pf-main", kind="vm", status="running")
        with self.assertRaises(QU.QuickError) as cm:
            QU.power_preview(guest, "reboot", "pve", power_on=False, mock=False)
        self.assertEqual(cm.exception.status, 403)
        self.assertIn("NB_POWER=1 bash ./scripts/20-netbuilder.sh", cm.exception.detail)
        pv = QU.power_preview(guest, "shutdown", "mock", power_on=False, mock=True)
        self.assertEqual(pv["command"], "qm shutdown 9021")
        self.assertIn("/qemu/9021/status/shutdown", pv["api"])
        view = LIVE.quick_action_view(False, False, True)
        self.assertFalse(next(a["enabled"] for a in view if a["id"] == "reboot"))
        self.assertTrue(all(a["enabled"] for a in LIVE.quick_action_view(True, False, True)))

    def test_mock_power_reboot_stays_on_lab_guest(self):
        state = tempfile.mkdtemp(prefix="nbpow-")
        adapter = MockAdapter(os.path.join(NB, "mock"), os.path.join(state, "state.json"))
        g = QU.lab_guest(adapter, M, 9021)
        pv = QU.power_preview(g, "reboot", "mock", False, True)
        out = QU.power_apply(adapter, g, "reboot", pv["token"], "mock", False, True)
        self.assertEqual(out["result"]["status"], "running")
        self.assertEqual(out["result"]["uptime"], 0)
        with self.assertRaises(AdapterError):
            adapter.set_net("vm", 9021, "net7", adapter.config("vm", 9021)["net7"], "stale-digest")


class CommandTests(unittest.TestCase):
    def test_secret_command_refused_and_output_scrubbed(self):
        with self.assertRaises(QU.QuickError) as cm:
            QU.assert_command("cat /var/lib/isp-lab/secrets.env")
        self.assertEqual(cm.exception.status, 403)
        with self.assertRaises(QU.QuickError):
            QU.assert_command("echo " + "BEGIN OPENSSH PRIVATE KEY")
        cleaned = QU.scrub("password=hunter2 token: abcdef")
        self.assertNotIn("hunter2", cleaned)
        self.assertNotIn("abcdef", cleaned)
        self.assertIn("<hidden>", cleaned)

    def test_unknown_target_and_concurrent_mock(self):
        choices = [dict(id="pf-main", guest="lab-pf-main", host="172.31.254.2", os="pfsense", vmid=9021),
                   dict(id="vyos", guest="lab-vyos-er7206", host="172.31.254.51", os="vyos", vmid=9051)]
        with self.assertRaises(QU.QuickError) as cm:
            QU.resolve_targets(["root@1.2.3.4"], choices)
        self.assertEqual(cm.exception.status, 403)
        picked = QU.resolve_targets(["vyos", "pf-main", "vyos"], choices)
        self.assertEqual([p["id"] for p in picked], ["vyos", "pf-main"])

        peak = {"n": 0, "max": 0}

        async def runner(target, command):
            peak["n"] += 1
            peak["max"] = max(peak["max"], peak["n"])
            await asyncio.sleep(0.12)
            peak["n"] -= 1
            return 0, "ok " + target["id"], ""

        command, timeout, results = asyncio.run(QU.run_targets(picked, "show version", 5, runner))
        self.assertEqual(command, "show version")
        self.assertGreaterEqual(peak["max"], 2)
        self.assertEqual(sorted(r["id"] for r in results), ["pf-main", "vyos"])
        rc, out, err = QU.mock_exec(picked[0], "show version")
        self.assertEqual(rc, 0)
        self.assertIn("mock", out)
        self.assertNotIn("secrets.env", out + err)

    def test_per_device_timeout(self):
        async def slow(target, command):
            await asyncio.sleep(1.2)
            return 0, "late", ""

        _cmd, _to, results = asyncio.run(QU.run_targets(
            [dict(id="admin", guest="lab-admin", host="172.31.254.100", os="debian")], "uptime", 1, slow))
        self.assertEqual(results[0]["rc"], 124)
        self.assertIn("timeout", results[0]["stderr"])


class ConfigTests(unittest.TestCase):
    def test_diff_backup_rollback_and_bad_paths(self):
        store = QU.ConfigStore(tempfile.mkdtemp(prefix="nbcfg-"))
        text = "set system host-name lab-vyos-er7206\n"
        pv = store.preview("vyos", text)
        self.assertIn("+set system host-name", pv["diff"])
        with self.assertRaises(QU.QuickError) as cm:
            store.apply("vyos", text, "nope", "admin")
        self.assertEqual(cm.exception.status, 409)
        applied = store.apply("vyos", text, pv["token"], "admin")
        self.assertTrue(os.path.isfile(os.path.join(store.bak, applied["backup"])))
        self.assertEqual(store.current("vyos"), text)
        rb = store.preview("vyos", store.read_backup("vyos", applied["backup"]), allow_empty=True)
        self.assertIn("-set system host-name", rb["diff"])
        store.apply("vyos", store.read_backup("vyos", applied["backup"]), rb["token"], "admin", allow_empty=True)
        self.assertEqual(store.current("vyos"), "")
        with self.assertRaises(QU.QuickError):
            store.preview("../etc/passwd", text)
        with self.assertRaises(QU.QuickError):
            store.read_backup("vyos", "../secrets.env")
        with self.assertRaises(QU.QuickError):
            store.read_backup("vyos", "vyos-not-a-stamp.conf")
        with self.assertRaises(QU.QuickError) as cm:
            QU.assert_config("cat /var/lib/isp-lab/secrets.env\n")
        self.assertEqual(cm.exception.status, 403)

    def test_push_kind_stays_on_native_cli(self):
        self.assertEqual(QU.push_kind("vyos", "set system host-name lab-vyos-er7206\n"), "vyos")
        self.assertEqual(QU.push_kind("routeros", "/system identity set name=lab-mt-bng\n"), "routeros")
        self.assertEqual(QU.push_kind("vyos", "set system host-name x; rm -rf /\n"), "file")
        self.assertEqual(QU.push_kind("pfsense", "set system host-name lab\n"), "file")
        self.assertEqual(QU.push_kind("routeros", "# only a comment\n"), "file")


if __name__ == "__main__":
    unittest.main()
