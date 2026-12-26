"""The pinned engine on made-up Macs, and the app's own disk rules. Never opens a disk."""

import copy
import json
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "Engine"), str(ROOT / "Tests/fixtures")]
sys.dont_write_bytecode = True
import finn_intel_setup as intel  # noqa: E402
import finn_mac_setup as tool  # noqa: E402
import make  # noqa: E402
import run_engine  # noqa: E402

ENGINE = ROOT / ".build/FinnOS/tools/finn-mac-install"
GB = 10 ** 9


class MockHosts(unittest.TestCase):
    def engine(self, *arguments, **changes):
        with tempfile.TemporaryDirectory() as folder:
            make.main(folder)
            host = Path(folder) / "host.json"
            host.write_text(json.dumps({**json.loads(host.read_text()), **changes}))
            result = subprocess.run([sys.executable, "-B", str(ENGINE), "--mock-host", str(host), "--json", *arguments],
                                    capture_output=True, text=True)
        return result.returncode, json.loads(result.stdout)

    def test_ready_mac(self):
        code, report = self.engine("--inspect")
        self.assertEqual((code, report["preflight"]["errors"]), (0, []))
        code, plan = self.engine("--plan", "--size-gb", "48")
        self.assertTrue(plan["valid"])
        self.assertIn('sh "/Volumes/FinnOS Stub/step2.sh"', "\n".join(plan["recovery_1tr_instructions"]))

    def test_refused_macs(self):
        for changes in ({"arch": "x86_64"}, {"macos_version": "13.4"}, {"model": "Mac99,1", "targettype": "J999AP"},
                        {"model": "iMac", "targettype": "J833CTAP", "macos_version": "27.2"}, {"free_gb": 60},
                        {"container_content": "Apple_APFS_Recovery"}):
            with self.subTest(changes):
                code, report = self.engine("--inspect", **changes)
                self.assertEqual(code, 1)
                self.assertTrue(report["preflight"]["errors"])

    def test_too_much_space_is_refused(self):
        code, plan = self.engine("--plan", "--size-gb", "260")
        self.assertFalse(plan["valid"])

    def test_a_mock_host_can_never_be_installed(self):
        engine = run_engine.load(ENGINE)
        with mock.patch.object(engine.subprocess, "run") as run:
            host = engine.HostInfo("Darwin", "arm64", "", "", "", 0, "26", "", None, "", "disk3", "", "disk0s2", "disk0",
                                   0, 0, mock=True)
            plan = mock.Mock(valid=True)
            with mock.patch("sys.stderr"):
                self.assertEqual(engine.run_real_install(plan, mock.Mock(), host), 1)
            run.assert_not_called()


class Corrections(unittest.TestCase):
    def setUp(self):
        self.engine = run_engine.load(ENGINE)
        self.info = {
            "Internal": True, "WholeDisk": False, "WritableMedia": True, "ParentWholeDisk": "disk0",
            "DeviceIdentifier": "disk0s5", "Content": "EFI", "PartitionMapPartition": True, "Size": 1 << 30,
            "TotalSize": (1 << 30) - 2_105_344, "DiskUUID": "00000000-0000-0000-0000-000000000005"}

    def check(self, kind, minimum, **changes):
        reply = tool.plistlib.dumps({**self.info, **changes})
        with mock.patch.object(self.engine, "_run_ro", return_value=(0, reply, b"")):
            return self.engine._checked_slice("disk0", "disk0s5", kind, minimum)

    def test_mounted_efi_partition(self):
        self.check("esp", 1 << 30)
        with self.assertRaises(RuntimeError):
            self.check("esp", (1 << 30) + 1)

    def test_linux_partition_may_lose_only_the_spacer(self):
        linux = {"Content": "Linux Filesystem", "Size": (30 << 30) - run_engine.SPACER, "TotalSize": 0}
        self.check("linux", 30 << 30, **linux)
        with self.assertRaises(RuntimeError):
            self.check("linux", (30 << 30) + 1, **linux)

    def test_other_checks_stay(self):
        for changes in ({"Internal": False}, {"ParentWholeDisk": "disk1"}, {"Content": "Microsoft Basic Data"}):
            with self.subTest(changes), self.assertRaises(RuntimeError):
                self.check("esp", 1 << 30, **changes)


class Ownership(unittest.TestCase):
    """Undo may only ever remove what this setup made."""

    def setUp(self):
        before = make.layout()
        self.store = next(p for p in before["partitions"] if p["active"])
        self.state = {"store_uuid": self.store["uuid"], "before": copy.deepcopy(before["partitions"]), "created": []}
        self.now = before
        self.store["size"] -= 50 * GB
        start = self.store["offset"] + self.store["size"]
        self.made = [
            make.partition(20, "finnos", "FinnOS startup", "Apple_APFS", start, 6 * GB),
            make.partition(21, "finnos", "FinnOS boot files", "EFI", start + 6 * GB, GB),
            make.partition(22, "linux", "Linux", "Linux Filesystem", start + 7 * GB, 42 * GB),
            make.partition(23, "apple", "Apple system", "Apple_Boot", start + 49 * GB, 134_217_728)]
        self.now["partitions"] += self.made

    def created(self):
        with mock.patch.object(tool, "containers", return_value=[]):
            return [p["id"] for p in tool.created_partitions(self.state, self.now)]

    def test_finds_all_four(self):
        self.assertEqual(self.created(), ["disk0s20", "disk0s21", "disk0s22", "disk0s23"])

    def test_nothing_created_yet(self):
        self.now["partitions"] = self.now["partitions"][:-4]
        self.assertEqual(self.created(), [])

    def test_refuses(self):
        linux = next(p for p in self.now["partitions"] if p["id"] == "disk0s5")
        cases = {
            "another APFS container": lambda: self.made[0].update(kind="macos", name="Someone else"),
            "a second Linux": lambda: self.now["partitions"].append(
                make.partition(24, "linux", "Linux", "Linux Filesystem", self.made[3]["offset"] + GB, GB)),
            "a new partition outside the freed space": lambda: self.made[2].update(offset=linux["offset"] + linux["size"]),
            "a Windows partition": lambda: self.made[2].update(type="Microsoft Basic Data"),
            "a changed neighbour": lambda: linux.update(size=linux["size"] - 4096),
            "a missing neighbour": lambda: self.now["partitions"].remove(linux),
            "a moved macOS": lambda: self.store.update(offset=self.store["offset"] + 4096),
            "an unrecorded partition": lambda: self.state.update(created=[self.made[0]["uuid"]])}
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                linux = next(p for p in self.now["partitions"] if p["id"] == "disk0s5")
                change()
                with self.assertRaises(tool.SetupError):
                    self.created()


class Descriptions(unittest.TestCase):
    def describe(self, content, volumes=None, **details):
        return tool._describe({"DeviceIdentifier": "disk0s9", "Content": content, "Size": GB,
                               "PartitionMapPartitionOffset": GB, "DiskUUID": "00000000-0000-0000-0000-000000000009",
                               **details}, volumes and {"Volumes": volumes}, False)["kind"]

    def test_kinds(self):
        self.assertEqual(self.describe("Apple_APFS_ISC"), "apple")
        self.assertEqual(self.describe("Apple_APFS", [{"Name": "Beta", "Roles": ["System"]}]), "macos")
        self.assertEqual(self.describe("Apple_APFS", [{"Name": "Files", "Roles": []}]), "data")
        self.assertEqual(self.describe("Apple_APFS", [{"Name": "FinnOS Stub", "Roles": ["System"]}]), "finnos")
        self.assertEqual(self.describe("EFI", VolumeName="FINNOS_ESP"), "finnos")
        self.assertEqual(self.describe("EFI", VolumeName="EFI"), "efi")
        self.assertEqual(self.describe("Microsoft Basic Data", FilesystemType="ntfs"), "windows")
        self.assertEqual(self.describe("Microsoft Basic Data", FilesystemType="exfat"), "data")
        self.assertEqual(self.describe("4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709"), "linux")
        self.assertEqual(self.describe("Apple_CoreStorage"), "unknown")
        self.assertEqual(self.describe("83BD6B9D-7F41-11DC-BE0B-001560B84F0F"), "unknown")


class Records(unittest.TestCase):
    def test_a_damaged_or_foreign_record_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            store = tool.Store(folder)
            self.assertIsNone(store.load())
            for text in ("{", '{"version": 2}'):
                store.state_file.write_text(text)
                with self.assertRaises(tool.SetupError):
                    store.load()

    def test_only_one_setup_at_a_time(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = tool.Store(Path(folder) / "s"), tool.Store(Path(folder) / "s")
            self.assertFalse(first.running())
            first.open()
            self.assertTrue(second.running())
            with self.assertRaises(tool.SetupError):
                second.open()
            first.lock.close()
            second.lock.close()


class IntelRules(unittest.TestCase):
    DISK = uuid.UUID(int=99)

    def table(self, block=512, kinds=(0xEE,), damage=False):
        entry = (uuid.UUID(intel.LINUX_GUID).bytes_le + uuid.UUID(int=7).bytes_le + struct.pack("<QQQ", 2048, 4095, 0)).ljust(128, b"\0")
        entries = entry + bytes(128 * 127)
        header = bytearray(struct.pack("<8sIIIIQQQQ16sQIII", b"EFI PART", 0x10000, 92, 0, 0, 1, 9999, 34, 9000, self.DISK.bytes_le,
                                       2, 128, 128, zlib.crc32(entries)))
        header[16:20] = struct.pack("<I", zlib.crc32(header))
        if damage:
            entries = b"x" + entries[1:]
        mbr = bytearray(block)
        for index, kind in enumerate(kinds):
            mbr[446 + 16 * index + 4] = kind
        mbr[510:512] = b"\x55\xaa"
        return intel.parse_table(bytes(mbr), bytes(header).ljust(block, b"\0"), block, lambda lba, size: entries[:size])

    def test_partition_table(self):
        for block in (512, 4096):
            table = self.table(block)
            self.assertEqual(table["disk"], str(self.DISK))
            self.assertEqual(table["partitions"][str(uuid.UUID(int=7)).upper()],
                             {"type": intel.LINUX_GUID.lower(), "number": 1, "offset": 2048 * block, "size": 2048 * block})
        for kinds in ((0xEE, 0x07), (0x07,), ()):
            with self.assertRaisesRegex(tool.SetupError, "hybrid"):
                self.table(kinds=kinds)
        with self.assertRaisesRegex(tool.SetupError, "damaged"):
            self.table(damage=True)

    def test_layouts(self):
        def problems(change=lambda layout: None):
            layout = make.layout(intel=True)
            change(layout)
            return " ".join(intel.layout_problems(layout))

        def linux_last(layout):
            layout["partitions"][2]["kind"] = "linux"

        def linux_first(layout):
            layout["partitions"].insert(0, {**layout["partitions"][2], "kind": "linux", "offset": 0})
        self.assertEqual(problems(), "")
        self.assertEqual(problems(linux_first), "")
        self.assertIn("new numbers", problems(linux_last))
        self.assertIn("free space after macOS", problems(lambda layout: layout["partitions"].pop()))
        self.assertIn("exactly one EFI", problems(lambda layout: layout["partitions"].pop(0)))
        self.assertIn("FileVault", problems(lambda layout: layout.update(converting=True)))

    def test_handoff_matches_the_windows_app(self):
        source = (ROOT.parent / "windows/src/FinnOS.Installer.Core/HandoffFiles.cs").read_text(encoding="utf-8")
        entry = intel.loader_entry("SETUP")
        for word in entry.split("options ")[1].split(" \"systemd.run=")[0].split():
            self.assertIn(word.split("=/dev")[0], source)
        self.assertNotIn(intel.T2_OPTIONS, entry)
        self.assertIn(intel.T2_OPTIONS, intel.loader_entry("SETUP", t2=True))

    def test_security_chip(self):
        def chip(output, code=0, model="MacBookPro14,1", model_code=0):
            def run(command, **_):
                if command[0].endswith("sysctl"):
                    return subprocess.CompletedProcess(command, model_code, model + "\n", "")
                if output is None:
                    raise FileNotFoundError(command[0])
                return subprocess.CompletedProcess(command, code, output, "")
            return intel.security_chip(run)

        def report(name):
            return json.dumps({"SPiBridgeDataType": [{"ibridge_model_name": name}]})
        none = '{"SPiBridgeDataType": []}'
        self.assertEqual(chip(none), "none")
        self.assertEqual(chip(report("Apple T1 Security Chip")), "none")
        self.assertEqual(chip(report("Apple T2 Security Chip")), "t2")
        self.assertEqual(chip(None), "unknown")
        self.assertEqual(chip(none, code=1), "unknown")
        for output in ("", "{}", "[]", "Controller:", '{"SPiBridgeDataType": null}', report("Apple T3")):
            self.assertEqual(chip(output), "unknown", output)
        self.assertEqual(chip(none, model_code=1), "unknown")
        self.assertEqual(chip(None, model="MacBookAir9,1"), "t2")
        self.assertEqual(chip(none, model="MacBookAir9,1"), "t2")

    def test_image_has_to_fit_the_chip(self):
        with tempfile.TemporaryDirectory() as folder:
            entries = Path(folder) / "loader/entries"
            entries.mkdir(parents=True)
            for t2 in (False, True):
                (entries / "01-finnos.conf").write_text(f"options {intel.T2_OPTIONS if t2 else ''}quiet\n")
                image = Path(folder) / "image.tar"
                subprocess.run(["/usr/bin/tar", "-cf", str(image), "-C", folder, "loader"], check=True)
                for chip in ("t2", "none", "unknown"):
                    setup = intel.IntelSetup(tool.Store(Path(folder) / "state"))
                    setup.chip = lambda: chip
                    if chip == ("t2" if t2 else "none"):
                        self.assertIs(setup._check_chip(image), t2)
                    else:
                        with self.assertRaisesRegex(tool.SetupError, "T2 chip.*Nothing was changed"):
                            setup._check_chip(image)

    def test_result(self):
        self.assertEqual(intel.parse_result("status=success\r\nmessage=a=b\r\nnew=1\n"),
                         {"status": "success", "message": "a=b", "warning": ""})
        self.assertIsNone(intel.parse_result("status=maybe\n"))
        self.assertIsNone(intel.parse_result(""))


if __name__ == "__main__":
    unittest.main()
