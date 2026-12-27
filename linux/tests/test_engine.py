import hashlib
import http.server
import os
import re
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from finnos_installer import download, release
from finnos_installer.engine import disk as disks
from finnos_installer.engine import ext4, filesystems, firmware, handoff, shrink
from finnos_installer.engine.disk import Disk, Partition
from finnos_installer.engine.setup import OUTSIDE, Engine, Saved, Store
from finnos_installer.model import GIB, MIB, SETUP_SIZE, Cancelled, SetupError

ROOT = Path(__file__).resolve().parents[2]
SYSTEM = Partition("a" * 8, disks.LINUX, 2, 100 * MIB, 200 * GIB)
ESP = Partition("e" * 8, disks.EFI_SYSTEM, 1, MIB, 99 * MIB)

EFIBOOTMGR = """BootNext: 0007
BootCurrent: 0009
Timeout: 0 seconds
BootOrder: 0009,0000
Boot0000* UiApp\tFvVol(7cb8bdc9)/FvFile(462caa21)
      dp: 04 07 14 00
Boot0007* FinnOS Setup\tHD(4,GPT,A3FD97D1-5A12-4188-B651-7C979FA2F0FA,0x1800,0x32000)/\\EFI\\BOOT\\BOOTX64.EFI
Boot0008* FinnOS Setup\tHD(4,GPT,11111111-5a12-4188-b651-7c979fa2f0fa,0x1800,0x32000)/\\EFI\\BOOT\\BOOTX64.EFI
Boot0009  Fedora\tHD(2,GPT,a3fd97d1-0000-4188-b651-7c979fa2f0fa,0x1800,0x32000)/File(\\EFI\\fedora\\shimx64.efi)
Boot000A* FinnOS\tHD(2,GPT,a3fd97d1-0000-4188-b651-7c979fa2f0fa,0x1800,0x32000)/\\EFI\\FinnOS\\grubx64.efi
"""


def disk(*partitions, size=300 * GIB):
    return Disk("/dev/none", "d" * 8, size, 512, MIB, size - 17 * 1024, tuple(sorted(partitions, key=lambda part: part.offset)))


class Planning(unittest.TestCase):
    def test_shrinking(self):
        layout = disks.plan(SYSTEM, SYSTEM.end, 50 * GIB, SETUP_SIZE, SYSTEM.offset)
        self.assertEqual(layout.root_offset + layout.root_size, disks.align_down(SYSTEM.end))
        self.assertEqual(layout.setup_offset + SETUP_SIZE, layout.root_offset)
        self.assertLessEqual(SYSTEM.offset + layout.system_size, layout.setup_offset)
        self.assertEqual(layout.system_size, 147 * GIB)

    def test_space_behind_the_system(self):
        found = disk(ESP, SYSTEM)
        extra = disks.space_after(found, SYSTEM)
        self.assertEqual(SYSTEM.end + extra, disks.align_down(found.last))
        layout = disks.plan(SYSTEM, SYSTEM.end + extra, 20 * GIB, SETUP_SIZE, SYSTEM.offset)
        self.assertEqual(layout.system_size, SYSTEM.size)
        last = Partition("b" * 8, disks.LINUX, 3, 290 * GIB, GIB)
        self.assertEqual(disks.space_after(disk(ESP, SYSTEM, last), SYSTEM), 0)

    def test_too_small(self):
        with self.assertRaises(SetupError):
            disks.plan(SYSTEM, SYSTEM.end, 198 * GIB, SETUP_SIZE, SYSTEM.offset)

    def test_areas_and_numbers(self):
        found = disk(ESP, SYSTEM, Partition("b" * 8, disks.LINUX, 5, 250 * GIB, 10 * GIB))
        self.assertEqual([area.offset // GIB for area in found.areas], [200, 260])
        self.assertEqual(found.free_numbers[:3], [3, 4, 6])
        full = [Partition(str(number), disks.LINUX, number, number * MIB, MIB) for number in range(1, 128)]
        with self.assertRaises(SetupError):
            disk(*full).free_numbers  # noqa: B018

    def test_hybrid_table(self):
        with tempfile.NamedTemporaryFile() as file:
            sector = bytearray(512)
            sector[510:] = b"\x55\xaa"
            sector[446 + 4] = 0xEE
            file.write(sector)
            file.flush()
            self.assertTrue(disks.is_plain_gpt(file.name))
            sector[462 + 4] = 7
            file.seek(0)
            file.write(sector)
            file.flush()
            self.assertFalse(disks.is_plain_gpt(file.name))


class Ownership(unittest.TestCase):
    saved = Saved(
        "Fedora",
        "d" * 8,
        "e" * 8,
        True,
        SYSTEM,
        140 * GIB,
        Partition("setup", disks.BASIC_DATA, 3, 141 * GIB, SETUP_SIZE),
        Partition("root", disks.LINUX, 4, 144 * GIB, 56 * GIB),
    )

    def test_created_partitions_have_to_match(self):
        setup = self.saved.setup
        self.assertEqual(Engine._created(disk(ESP, setup), setup), setup)
        self.assertIsNone(Engine._created(disk(ESP), setup))
        self.assertIsNone(Engine._created(disk(ESP, SYSTEM), setup))
        others = [
            Partition("setup", disks.BASIC_DATA, 3, 141 * GIB, GIB),
            Partition("setup", disks.LINUX, 3, 141 * GIB, SETUP_SIZE),
            Partition("setup", disks.BASIC_DATA, 5, 141 * GIB, SETUP_SIZE),
            Partition("foreign", disks.BASIC_DATA, 3, 142 * GIB, GIB),
        ]
        for other in others:
            with self.subTest(other), self.assertRaisesRegex(SetupError, re.escape(OUTSIDE)):
                Engine._created(disk(ESP, other), setup)

    def test_state_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder, "state"))
            self.assertIsNone(store.load())
            store.save(self.saved)
            self.assertEqual(store.load(), self.saved)
            store.file.write_text("{")
            with self.assertRaises(SetupError):
                store.load()
            store.clear()
            self.assertIsNone(store.load())


class FirmwareTest(unittest.TestCase):
    def test_parse(self):
        startup = firmware.parse(EFIBOOTMGR)
        self.assertEqual((startup.order, startup.next, startup.current), ("0009,0000", "0007", "0009"))
        self.assertEqual([entry.name for entry in startup.entries], ["UiApp", "FinnOS Setup", "FinnOS Setup", "Fedora", "FinnOS"])
        ours = startup.setup_entries("a3fd97d1-5a12-4188-b651-7c979fa2f0fa")
        self.assertEqual([entry.number for entry in ours], ["0007"])

    def test_only_own_entries_are_removed(self):
        with mock.patch("finnos_installer.engine.firmware.run", return_value=EFIBOOTMGR) as run:
            firmware.remove_setup("a3fd97d1-5a12-4188-b651-7c979fa2f0fa")
            firmware.remove_finnos("a3fd97d1-0000-4188-b651-7c979fa2f0fa")
            changes = [call.args[1:] for call in run.call_args_list if call.args[1:] != ("-v",)]
        self.assertEqual(
            changes, [("--delete-bootnext",), ("--bootnum", "0007", "--delete-bootnum"), ("--bootnum", "000A", "--delete-bootnum")]
        )

    def test_a_changed_order_stops_setup(self):
        texts = [EFIBOOTMGR, EFIBOOTMGR, "", EFIBOOTMGR.replace("0009,0000", "0007,0009,0000")]
        with mock.patch("finnos_installer.engine.firmware.run", side_effect=texts), self.assertRaises(SetupError):
            firmware.select_setup("/dev/none", 4, "a3fd97d1-5a12-4188-b651-7c979fa2f0fa")


class Handoff(unittest.TestCase):
    SETUP = "12345678-1234-1234-1234-123456789abc"

    def test_setup_is_not_where_firmware_looks_on_its_own(self):
        names = [name.lower() for name in handoff.IMAGE_FILES.values()]
        self.assertNotIn("efi/boot/bootx64.efi", names)
        self.assertIn(firmware.LOADER.lower().replace("\\", "/").lstrip("/"), names)

    def test_loader_entry_is_the_documented_one(self):
        text = (ROOT / "docs/handoff.md").read_text(encoding="utf-8")
        documented = re.search(r"```\n(title   Install.*?)```", text, re.DOTALL).group(1).replace("SETUP", self.SETUP)
        self.assertEqual(handoff.loader_entry(self.SETUP, "Windows"), documented)
        documented = re.search(r"```\n(default finnos-setup.*?)```", text, re.DOTALL).group(1)
        self.assertEqual(handoff.LOADER, documented)

    def test_plan(self):
        lines = handoff.plan(disk(ESP, SYSTEM), "e", "r", "s").splitlines()
        self.assertEqual(lines[:5], ["version=1", f"disk={'d' * 8}", "esp=e", "root=r", "setup=s"])
        self.assertEqual(lines[6], f"partition={SYSTEM.id} {SYSTEM.offset} {SYSTEM.size}")

    def test_result(self):
        self.assertEqual(handoff.parse_result("status=success\r\nwarning=a=b\r\n")["warning"], "a=b")
        self.assertIsNone(handoff.parse_result("status=maybe\n"))
        self.assertIsNone(handoff.parse_result(""))


class FileSystems(unittest.TestCase):
    USAGE = """
    Free (estimated):\t\t       23710318592\t(min: 13040009216)
    Free (statfs, df):\t\t       23709270016
    Data ratio:\t\t\t              {}
"""
    SHOW = """Label: none  uuid: x
\tTotal devices {}
\tdevid    1 size 25660751872 used 4320133120 path /dev/vda3
"""

    def test_reasons(self):
        self.assertEqual(filesystems.reason("btrfs", "Fedora"), "")
        self.assertEqual(filesystems.reason("ext4", "Debian"), "")
        self.assertIn("ext3", filesystems.reason("ext3", "Debian"))
        self.assertIn("cannot shrink", filesystems.reason("xfs", "Fedora"))
        self.assertIn("f2fs", filesystems.reason("f2fs", "Arch"))

    def test_btrfs(self):
        shrinker = filesystems.Btrfs("/")
        for ratio, free in (("1.00", 23709270016), ("2.00", 13040009216)):
            with mock.patch("finnos_installer.engine.filesystems.run", return_value=self.USAGE.format(ratio)):
                self.assertEqual(shrinker.free, free)
        with mock.patch("finnos_installer.engine.filesystems.run", return_value=self.SHOW.format("1 FS bytes used 1")):
            self.assertEqual(shrinker.problem("Fedora"), "")
            self.assertEqual(shrinker.size, 25660751872)
        with mock.patch("finnos_installer.engine.filesystems.run", return_value=self.SHOW.format("2 FS bytes used 1")):
            self.assertIn("more than one drive", shrinker.problem("Fedora"))

    def test_ext4_grows_to_the_last_block(self):
        # A power cut can stop the growth of a mounted ext4 less than 1 MiB before the end.
        end = 64 * GIB + 3584
        for size, grows in ((64 * GIB - 4096, True), (64 * GIB, False)):
            found = mock.Mock(size=size, block_size=4096)
            with (
                mock.patch("finnos_installer.engine.filesystems.ext4.read", return_value=found),
                mock.patch("finnos_installer.engine.filesystems.run") as run,
            ):
                filesystems.Ext4("/dev/sda1").resize(end)
                self.assertEqual(run.called, grows)


class HalfWritten(unittest.TestCase):
    """The superblock is in two sectors, and a power cut can leave only one of them on the drive."""

    def setUp(self):
        raw = bytearray(1024)
        for place, value in ((0x4, 1000), (0x60, 0x2C2), (0x64, 0x46B)):
            struct.pack_into("<I", raw, place, value)
        struct.pack_into("<H", raw, 0x38, ext4.MAGIC)
        struct.pack_into("<I", raw, 0x3FC, ext4.crc32c(bytes(raw[:0x3FC])))
        self.good = ext4.Superblock(bytes(raw))
        self.locked = self.good.with_lock(True)

    def test_every_half_is_locked_and_gives_the_good_one_back(self):
        for before, after in ((self.good, self.locked), (self.locked, self.good)):
            for half in (after.raw[:512] + before.raw[512:], before.raw[:512] + after.raw[512:]):
                found = ext4.Superblock(half)
                self.assertFalse(found.is_intact)
                self.assertTrue(found.locked)
                self.assertEqual(found.with_lock(False), self.good)
                self.assertEqual(found.with_lock(True), self.locked)
        self.assertFalse(self.good.locked)

    def test_other_wrong_checksums_are_not_repaired(self):
        for start in (self.good, self.locked):
            raw = bytearray(start.raw)
            raw[0x78] ^= 1
            found = ext4.Superblock(bytes(raw))
            self.assertEqual(found.locked, start is self.locked)
            for locked in (True, False):
                with self.assertRaises(SetupError):
                    found.with_lock(locked)

    def test_without_checksums(self):
        raw = bytearray(self.good.raw)
        struct.pack_into("<I", raw, 0x64, 0x6B)
        plain = ext4.Superblock(bytes(raw))
        self.assertFalse(plain.locked)
        self.assertEqual(plain.with_lock(True).with_lock(False), plain)
        self.assertEqual(plain.with_lock(True).raw[512:], plain.raw[512:])


class Stuck(unittest.TestCase):
    def test_restarts_without_progress(self):
        stuck = threading.Event()
        with shrink.watched(0.2, stuck.set) as note:
            note(0.1)
            self.assertTrue(stuck.wait(5))

    def test_slow_progress_and_the_end_do_not_restart(self):
        stuck = threading.Event()
        with shrink.watched(1, stuck.set) as note:
            for step in range(8):
                note(step / 8)
                time.sleep(0.2)
        time.sleep(1.3)
        self.assertFalse(stuck.is_set())


class Download(unittest.TestCase):
    DATA = os.urandom(3 * MIB)

    def setUp(self):
        test = self
        self.cut = 0

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
                body = test.DATA[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if test.cut:
                    body, test.cut = body[: test.cut], 0
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CACHE_HOME": self.temp}))
        self.enterContext(mock.patch.multiple(release, SIZE=len(self.DATA), SHA256=hashlib.sha256(self.DATA).hexdigest()))

    def get(self, cancel=None):
        return download.download("Fedora", lambda _: None, cancel or threading.Event(), self.url)

    def test_resumes_a_broken_connection(self):
        self.cut = 2 * MIB
        self.assertEqual(self.get().read_bytes(), self.DATA)

    def test_damaged(self):
        with mock.patch.object(release, "SHA256", "0" * 64), self.assertRaisesRegex(SetupError, "damaged"):
            self.get()
        self.assertEqual(list(Path(self.temp, "finnos-installer").iterdir()), [])

    def test_cancel_and_offline(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            self.get(cancel)
        self.url = "http://127.0.0.1:9/"
        with self.assertRaisesRegex(SetupError, "internet connection"):
            self.get()


class Package(unittest.TestCase):
    def test_engine_does_not_depend_on_a_toolkit(self):
        for file in (ROOT / "linux/finnos_installer").rglob("*.py"):
            if file.name not in ("gtk_app.py", "qt_app.py", "toolkit.py"):
                self.assertNotRegex(file.read_text(encoding="utf-8"), r"(?m)^\s*(import gi|from gi|from PySide6)")


if __name__ == "__main__":
    unittest.main()
