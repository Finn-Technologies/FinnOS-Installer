"""Prepares, finishes and undoes an Intel Mac on a disk image. Needs root. Never touches a physical drive."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
from intel_disk import Disk, intel, run, tool  # noqa: E402


@unittest.skipUnless(sys.platform == "darwin" and os.geteuid() == 0, "needs root on macOS")
class IntelDisk(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="finnos-intel-")
        self.addCleanup(temporary.cleanup)
        self.disk = Disk(temporary.name)
        self.image = self.make_image()

    def make_image(self):
        """The files setup takes from the FinnOS image, with other contents."""
        tree = self.disk.folder / "tree"
        for name in intel.IMAGE_FILES:
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_bytes(os.urandom(3 << 20))
        run("hdiutil", "makehybrid", "-iso", "-joliet", "-o", str(self.disk.folder / "finnos.iso"), str(tree))
        return self.disk.folder / "finnos.iso"

    def create(self, *order):
        self.disk.create(*order)
        self.addCleanup(self.disk.detach)
        self.disk.remember()
        self.others = self.disk.others()
        self.before = tool.fingerprint(self.disk.layout())

    def prepare(self, **changes):
        return self.disk.act("install", **{**self.disk.request(self.image), **changes})

    def part(self, role):
        state = self.disk.setup().store.load()
        return intel.IntelSetup._current(None, state, role, self.disk.layout())

    def write_result(self, text, boot_files=True):
        """What a setup run leaves behind."""
        with intel.mounted(self.part("setup")["id"], write=True) as folder:
            (folder / intel.FOLDER / "result.txt").write_text(text)
        if boot_files:
            esp = next(p for p in self.disk.layout()["partitions"] if p["kind"] == "efi")
            with intel.mounted(esp["id"], write=True) as folder:
                (folder / "EFI/FinnOS").mkdir(parents=True)
                (folder / "EFI/FinnOS/grubx64.efi").write_bytes(b"loader" * 1000)

    def assertAsBefore(self):
        self.assertEqual(tool.fingerprint(self.disk.layout()), self.before)
        self.assertEqual(self.disk.others(), self.others)
        self.assertIsNone(self.disk.setup().store.load())
        self.assertFalse([n for n in self.disk.boot_files() if "FinnOS" in n or "BOOTX64" in n])

    def test_prepare_then_undo(self):
        self.create()
        self.assertEqual(self.prepare(), {"event": "result", "ok": True, "changed": True})
        layout = self.disk.layout()
        self.assertEqual([p["name"] or p["type"] for p in layout["partitions"]],
                         ["EFI", "Linux", "Main System", "FINNSETUP", "Linux", "Apple system", "Other System", "BOOTCAMP"])
        self.assertEqual(self.disk.others(), self.others)
        root, setup = self.part("root"), self.part("setup")
        self.assertGreaterEqual(root["size"], 20 << 30)
        with open(f"/dev/r{root['id']}", "rb", buffering=0) as device:
            self.assertFalse(any(device.read(1 << 20)))
        with intel.mounted(setup["id"]) as folder:
            plan = (folder / "finnos-setup/plan.conf").read_text().splitlines()
            entry = (folder / "loader/entries/finnos-setup.conf").read_text()
        table = intel.read_table(self.disk.disk)
        self.assertEqual(plan[:5], ["version=1", f"disk={table['disk']}", f"esp={layout['partitions'][0]['uuid'].lower()}",
                                    f"root={root['uuid'].lower()}", f"setup={setup['uuid'].lower()}"])
        self.assertEqual(plan[5:], [f"partition={p['uuid'].lower()} {p['offset']} {p['size']}" for p in layout["partitions"]])
        self.assertEqual(entry.count(setup["uuid"].lower()), 2)
        self.assertIsNone(self.disk.setup().status()["result"])
        with self.assertRaisesRegex(tool.SetupError, "earlier setup"):
            self.prepare()
        self.assertTrue(self.disk.act("undo")["ok"])
        self.assertAsBefore()

    def test_finish_then_remove(self):
        self.create()
        self.assertTrue(self.prepare()["ok"])
        with self.assertRaisesRegex(tool.SetupError, "has not reported"):
            self.disk.act("finish")
        self.write_result("status=success\nmessage=FinnOS is installed.\nwarning=Hold Option.\n")
        self.assertEqual(self.disk.setup().status()["result"],
                         {"status": "success", "message": "FinnOS is installed.", "warning": "Hold Option."})
        self.assertTrue(self.disk.act("undo")["unconfirmed"])
        root = self.part("root")
        # Finish stops halfway once. Trying again has to work.
        with mock.patch.object(intel.IntelSetup, "_resize", side_effect=tool.SetupError("stopped")):
            with self.assertRaisesRegex(tool.SetupError, "stopped"):
                self.disk.act("finish")
        self.assertTrue(self.disk.act("finish")["ok"])
        self.assertTrue(self.disk.act("finish")["ok"])
        self.assertIsNone(self.part("setup"))
        self.assertEqual((root["offset"], root["size"]), (self.part("root")["offset"], self.part("root")["size"]))
        store = self.part("store")
        self.assertLess(root["offset"] - store["offset"] - store["size"], 8 << 20)
        self.assertEqual(self.disk.boot_files(), ["EFI/BOOT/BOOTX64.EFI", "EFI/FinnOS/grubx64.efi"])
        self.assertEqual(self.disk.others(), self.others)
        self.assertTrue(self.disk.act("undo")["unconfirmed"])
        outcome = self.disk.act("undo", confirmed=True)
        self.assertTrue(outcome["ok"] and outcome["entry_left"])
        self.assertAsBefore()

    def test_failed_setup(self):
        self.create()
        self.assertTrue(self.prepare()["ok"])
        self.write_result("status=failed\nmessage=The FinnOS installer stopped.\n")
        # Undo stops halfway once.
        with mock.patch.object(intel.IntelSetup, "_resize", side_effect=tool.SetupError("stopped")):
            with self.assertRaisesRegex(tool.SetupError, "stopped"):
                self.disk.act("undo")
        self.assertEqual(self.disk.act("undo"), {"event": "result", "ok": True, "changed": True, "entry_left": False})
        self.assertAsBefore()

    def test_undo_remembers_the_startup_entry(self):
        self.create()
        self.assertTrue(self.prepare()["ok"])
        self.write_result("status=success\nmessage=FinnOS is installed.\n")
        with mock.patch.object(intel.IntelSetup, "_resize", side_effect=tool.SetupError("stopped")):
            with self.assertRaisesRegex(tool.SetupError, "stopped"):
                self.disk.act("undo", confirmed=True)
        self.assertTrue(self.disk.act("undo", confirmed=True)["entry_left"])
        self.assertAsBefore()

    def test_a_failure_puts_the_disk_back(self):
        self.create()
        for step in ("_wipe", "_write_files", "_verify"):
            with self.subTest(step), mock.patch.object(intel.IntelSetup, step, side_effect=OSError("Input/output error")):
                result = self.prepare()
                self.assertEqual((result["ok"], result["changed"]), (False, False))
                self.assertIn("Input/output error The disk is back as it was.", result["message"])
                self.assertAsBefore()

    def test_undo_after_a_power_cut(self):
        self.create()

        class PowerCut(BaseException):
            pass
        real = intel.IntelSetup._run

        def cut_after(words):
            def stop(setup, *command):
                real(setup, *command)
                if words in command:
                    raise PowerCut
            return stop
        for words in ("resizeContainer", "MS-DOS FAT32", "%noformat%"):
            with self.subTest(words):
                with mock.patch.object(intel.IntelSetup, "_run", cut_after(words)), self.assertRaises(PowerCut):
                    self.prepare()
                self.assertEqual(self.disk.setup().status()["state"]["phase"], "installing")
                self.assertTrue(self.disk.act("undo")["ok"])
                self.assertAsBefore()

    def test_undo_refuses_what_it_did_not_create(self):
        self.create()
        self.assertTrue(self.prepare()["ok"])
        root = self.part("root")
        run("diskutil", "eraseVolume", "MS-DOS FAT32", "MINE", root["id"])
        now = tool.fingerprint(self.disk.layout())
        for action in ("undo", "finish"):
            with self.assertRaisesRegex(tool.SetupError, "Nothing was removed"):
                self.disk.act(action, confirmed=True)
        self.assertEqual(tool.fingerprint(self.disk.layout()), now)

    def test_refused_before_the_first_change(self):
        self.create()
        esp = next(p for p in self.disk.layout()["partitions"] if p["kind"] == "efi")
        cases = {"changed since you reviewed": {"layout": []}, "too small": {"size_bytes": 5 << 30},
                 "cannot release": {"size_bytes": 80 * 10 ** 9}, "after it was verified": {"image_sha256": "0" * 64}}
        for message, changes in cases.items():
            with self.subTest(message), self.assertRaisesRegex(tool.SetupError, message):
                self.prepare(**changes)
        with intel.mounted(esp["id"], write=True) as folder:
            (folder / "EFI/FinnOS").mkdir(parents=True)
        with self.assertRaisesRegex(tool.SetupError, "already exist"):
            self.prepare()
        with intel.mounted(esp["id"], write=True) as folder:
            (folder / "EFI/FinnOS").rmdir()
        for chip in ("t2", "unknown"):
            self.disk.chip = chip
            with self.subTest(chip), self.assertRaisesRegex(tool.SetupError, "T2 chip"):
                self.prepare()
        self.disk.chip = "none"
        (self.disk.folder / "cancel").touch()
        self.assertTrue(self.prepare()["cancelled"])
        self.assertAsBefore()

    def test_linux_after_macos_is_refused(self):
        self.create("macos", "other", "linux", "windows")
        with self.assertRaisesRegex(tool.SetupError, "new numbers"):
            self.prepare()
        self.assertAsBefore()


if __name__ == "__main__":
    unittest.main()
