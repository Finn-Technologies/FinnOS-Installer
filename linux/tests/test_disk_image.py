"""Runs the engine on a disk image with several systems. Needs root, and only touches its own image.

Run it with `sudo make disk-test`.
"""

import contextlib
import hashlib
import importlib
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from finnos_installer import release
from finnos_installer.engine import disk as disks
from finnos_installer.engine import ext4, firmware, handoff, probe, setup, shrink, snapshot, tools
from finnos_installer.engine.probe import Machine
from finnos_installer.engine.setup import Engine
from finnos_installer.model import GIB, MIB, Cancelled, SetupError, State, Step

SCRIPT = Path(__file__).resolve().parents[2] / "shared/finnos-setup.sh"
OWN_ENTRY = "Boot0000* Test\tHD(9,GPT,{esp},0x800,0x32000)/\\EFI\\test\\grubx64.efi"


def sh(*words, text=None):
    done = subprocess.run([str(word) for word in words], input=text, capture_output=True, text=True, check=False)
    if done.returncode:
        raise AssertionError(f"{words}: {done.stderr or done.stdout}")
    return done.stdout


class Killed(BaseException):
    """A power cut."""


class Firmware:
    """Stands in for efibootmgr, because these entries belong to the PC that runs the test."""

    def __init__(self, esp):
        self.entries = {"0000": OWN_ENTRY.format(esp=esp)}
        self.order, self.next, self.refuse, self.calls = "0000", "", False, []

    def __call__(self, tool, *words):
        assert tool == "efibootmgr"
        self.calls.append(words)
        if "--create-only" in words:
            if self.refuse:
                raise SetupError("efibootmgr reported a problem: No space left on device")
            disk, number = words[words.index("--disk") + 1], int(words[words.index("--part") + 1])
            part = next(part for part in disks.read(disk).partitions if part.number == number)
            label, loader = words[words.index("--label") + 1], words[words.index("--loader") + 1]
            free = next(name for name in ("0007", "0008") if name not in self.entries)
            self.entries[free] = f"Boot{free}* {label}\tHD({number},GPT,{part.id},0x0,0x0)/{loader}"
        elif "--bootnext" in words:
            self.next = words[-1]
        elif "--delete-bootnext" in words:
            self.next = ""
        elif "--delete-bootnum" in words:
            gone = words[words.index("--bootnum") + 1]
            del self.entries[gone]
            self.order = ",".join(name for name in self.order.split(",") if name != gone)
        elif "--bootorder" in words:
            self.order = words[-1]
        lines = [f"BootNext: {self.next}"] if self.next else []
        return "\n".join([*lines, "BootCurrent: 0000", f"BootOrder: {self.order}", *self.entries.values()]) + "\n"


@unittest.skipUnless(os.environ.get("FINNOS_DISK_TESTS") == "1" and os.geteuid() == 0, "needs root and FINNOS_DISK_TESTS=1")
class DiskImage(unittest.TestCase):
    # Numbers that do not follow the order on the disk, as after years of changes.
    TABLE = """label: gpt
disk1 : start=2048, size=204800, type=uefi, name="EFI"
disk9 : start=206848, size=32768, type=e3c9e316-0b5c-4db8-817d-f92df00215ae
disk3 : start=239616, size=41943040, type=ebd0a0a2-b9e5-4433-87c0-68b6b72699c7
disk4 : start=42182656, size=62914560, type=linux
disk5 : start=105097216, size=314572800, type=linux
"""
    SIZE = 300 * GIB
    ROOT_KIND = "btrfs"

    @classmethod
    def setUpClass(cls):
        tools.private_mounts()

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir="/var/tmp")))
        image = self.temp / "disk.img"
        with open(image, "wb") as file:
            file.truncate(self.SIZE)
        sh("sfdisk", "--quiet", image, text=self.TABLE)
        self.loop = sh("losetup", "--find", "--show", "--partscan", image).strip()
        self.stack.callback(sh, "losetup", "--detach", self.loop)
        sh("udevadm", "settle")
        self.make_contents()
        self.root = self.temp / "root"
        self.root.mkdir()
        sh("mount", self.part(5), self.root)
        self.stack.callback(sh, "umount", self.root)
        (self.root / "file").write_bytes(os.urandom(200 * MIB))

        disk = disks.read(self.loop)
        self.esp = next(part.id for part in disk.partitions if part.number == 1)
        self.system = next(part for part in disk.partitions if part.number == 5)
        self.before = disk
        self.firmware = Firmware(self.esp)
        self.image = self.make_image()
        for target, value in {
            "finnos_installer.engine.firmware.run": self.firmware,
            "finnos_installer.engine.firmware.is_uefi": lambda: True,
            "finnos_installer.engine.firmware.is_secure_boot_on": lambda: False,
            "finnos_installer.engine.probe.memory": lambda: 8 * GIB,
            "finnos_installer.engine.probe.power": lambda: (True, "Plugged in"),
        }.items():
            self.stack.enter_context(mock.patch(target, value))
        self.stack.enter_context(mock.patch.multiple(release, SIZE=self.image.stat().st_size, SHA256=self.hash(self.image)))
        self.engine = Engine(Machine("Test", str(self.root), allow_loop=True), self.temp / "state", SCRIPT)
        self.fingerprint = self.fingerprints()

    def part(self, number):
        return f"{self.loop}p{number}"

    def make_contents(self):
        sh("mkfs.vfat", "-F", "32", self.part(1))
        with open(self.part(9), "wb") as file:
            file.write(os.urandom(16 * MIB))
        sh("mkfs.ext4", "-q", "-L", "other", self.part(4))
        mount = self.temp / "mnt"
        mount.mkdir()
        sh("mount", self.part(1), mount)
        for name in ("Microsoft/Boot/bootmgfw.efi", "test/grubx64.efi", "BOOT/BOOTX64.EFI"):
            file = mount / "EFI" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(name)
        sh("umount", mount)
        sh("mount", self.part(4), mount)
        (mount / "usr/lib").mkdir(parents=True)
        (mount / "usr/lib/os-release").write_text('NAME="Other Linux"\n')
        sh("umount", mount)
        if shutil.which("mkfs.ntfs"):
            sh("mkfs.ntfs", "-Q", "-q", "-F", self.part(3))
        sh(f"mkfs.{self.ROOT_KIND}", "-q", self.part(5))

    def make_image(self):
        tree = self.temp / "tree"
        for name in handoff.IMAGE_FILES:
            file = tree / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(os.urandom(MIB))
        image = self.temp / "finnos.iso"
        sh("xorriso", "-as", "mkisofs", "-quiet", "-R", "-o", image, tree)
        return image

    @staticmethod
    def hash(path, limit=64 * MIB):
        with open(path, "rb") as file:
            return hashlib.sha256(file.read(limit)).hexdigest()

    def fingerprints(self):
        """The start of every other partition, and the file on the running system."""
        os.sync()
        found = {number: self.hash(self.part(number)) for number in (1, 3, 4, 9)}
        return found | {"file": self.hash(self.root / "file", 200 * MIB)}

    def assert_others_unchanged(self, disk, count=0):
        own = {part.id: part for part in disk.partitions}
        for part in self.before.partitions:
            if part != self.system:
                self.assertEqual(own[part.id], part)
        self.assertEqual(len(disk.partitions), len(self.before.partitions) + count)
        self.assertEqual(self.fingerprints(), self.fingerprint)
        self.assertEqual(self.firmware.order, "0000")
        self.assertIn("0000", self.firmware.entries)
        sh("btrfs", "scrub", "start", "-B", self.root)
        sh("sfdisk", "--verify", self.loop)

    def source(self, shrinks):
        report = self.engine.check()
        self.assertTrue(report.ready, report.checks)
        return next(source for source in report.usable_sources if source.shrinks == shrinks)

    def prepare(self, shrinks, size, progress=lambda *_: None, cancelled=lambda: False):
        self.committed = False

        def commit():
            self.committed = True

        self.engine.prepare(self.source(shrinks).part, size, self.image, progress, cancelled, commit)

    def setup_partition(self):
        saved = self.engine.store.load()
        return self.part(saved.setup.number), saved

    def write_setup(self, name, text):
        device, _ = self.setup_partition()
        with probe.mounted(device, write=True) as root:
            (root / "finnos-setup" / name).write_text(text)

    def install(self):
        """What the FinnOS setup leaves behind."""
        with probe.mounted(self.part(1), write=True) as root:
            (root / "EFI/FinnOS").mkdir()
            (root / "EFI/FinnOS/grubx64.efi").write_text("finnos")
        self.fingerprint = self.fingerprints()

    def assert_undone(self):
        self.assertEqual(disks.read(self.loop), self.before)
        self.assertEqual(list(self.firmware.entries), ["0000"])
        self.assertEqual(self.firmware.next, "")
        self.assertIs(self.engine.situation().state, State.NOT_STARTED)
        self.assertEqual(probe.file_system(probe.locate(self.engine.machine)).size, self.system.size)


class BtrfsImage(DiskImage):
    def test_report_names_the_systems(self):
        report = self.engine.check()
        names = [(part.name, part.kind.value) for part in report.parts]
        self.assertIn(("Other", "other"), names)
        self.assertIn(("Test", "system"), names)
        self.assertEqual(names[-1], ("Unallocated", "free"))
        if shutil.which("mkfs.ntfs"):
            self.assertIn(("Windows", "other"), names)
        self.assertEqual([source.shrinks for source in report.usable_sources], [True, False])

    def test_shrink_then_undo(self):
        self.prepare(True, 120 * GIB)
        disk = disks.read(self.loop)
        self.assert_others_unchanged(disk, 2)
        device, saved = self.setup_partition()
        # The space behind the system goes first, so FinnOS cannot grow into it later.
        self.assertEqual(saved.root.end, disks.align_down(disk.last))
        self.assertTrue(saved.shrunk)
        self.assertEqual({saved.setup.number, saved.root.number}, {2, 6})
        self.assertLessEqual(probe.file_system(probe.locate(self.engine.machine)).size, saved.system_size)
        self.assertEqual(self.firmware.next, "0007")
        with probe.mounted(device) as root:
            plan = (root / "finnos-setup/plan.conf").read_text()
            self.assertEqual(plan.count("partition="), 7)
            self.assertIn(f"root={saved.root.id}\n", plan)
            self.assertEqual((root / "finnos-setup/finnos-setup.sh").read_text(), SCRIPT.read_text())
        self.assertIs(self.engine.situation().state, State.RESTART)
        self.engine.undo()
        self.assert_undone()
        self.assert_others_unchanged(disks.read(self.loop))

    def test_unallocated_space_then_finish(self):
        self.prepare(False, 30 * GIB)
        disk = disks.read(self.loop)
        self.assertIn(self.system, disk.partitions)
        self.assert_others_unchanged(disk, 2)
        self.install()
        self.assertIs(self.engine.situation().state, State.UNCONFIRMED)
        with self.assertRaises(SetupError):
            self.engine.undo()
        self.write_setup("result.txt", "status=success\nmessage=FinnOS is installed.\nwarning=Look out.\n")
        found = self.engine.situation()
        self.assertEqual((found.state, found.message), (State.INSTALLED, "Look out."))
        with self.assertRaises(SetupError):
            self.engine.undo(True)
        self.engine.finish()
        disk = disks.read(self.loop)
        self.assert_others_unchanged(disk, 1)
        self.assertIn(self.system, disk.partitions)
        self.assertEqual(list(self.firmware.entries), ["0000"])

    def test_finish_can_run_again(self):
        self.prepare(True, 120 * GIB)
        _, saved = self.setup_partition()
        self.install()
        self.write_setup("result.txt", "status=success\n")
        with mock.patch.object(Engine, "_grow", side_effect=SetupError("stopped")), self.assertRaises(SetupError):
            self.engine.finish()
        self.assertIs(self.engine.situation().state, State.INSTALLED)
        self.engine.finish()
        disk = disks.read(self.loop)
        self.assertEqual(disk.find(saved.before.id).end, saved.root.offset)
        self.assertEqual(disk.find(saved.root.id), saved.root)
        self.assert_others_unchanged(disk, 1)

    def test_failed_setup_is_undone(self):
        self.prepare(True, 120 * GIB)
        self.install()
        self.write_setup("result.txt", "status=failed\nmessage=It broke.\n")
        self.firmware.entries["0003"] = f"Boot0003* FinnOS\tHD(1,GPT,{self.esp},0x0,0x0)/\\EFI\\FinnOS\\grubx64.efi"
        found = self.engine.situation()
        self.assertEqual((found.state, found.message), (State.FAILED, "It broke."))
        self.engine.undo()
        self.assert_undone()
        with probe.mounted(self.part(1)) as root:
            self.assertFalse((root / "EFI/FinnOS").exists())

    def test_every_step_can_fail(self):
        targets = [
            "finnos_installer.engine.disk.resize",
            "finnos_installer.engine.disk.create",
            "finnos_installer.engine.handoff.copy_image",
        ]
        for target in targets:
            with self.subTest(target), self.assertRaisesRegex(SetupError, "broken. The changes were undone"):
                calls = []

                def fail(*words, calls=calls, target=target, real=disks.resize):
                    calls.append(words)
                    if target.endswith("resize") and len(calls) > 1:
                        return real(*words)
                    raise SetupError("broken.")

                with mock.patch(target, fail):
                    self.prepare(True, 120 * GIB)
            self.assert_undone()
        self.firmware.refuse = True
        with self.assertRaisesRegex(SetupError, "No space left on device The changes were undone"):
            self.prepare(True, 120 * GIB)
        self.assert_undone()
        self.assert_others_unchanged(disks.read(self.loop))

    def test_killed_at_every_step(self):
        class Killed(BaseException):
            pass

        for stop in (Step.PARTITION, Step.COPY, Step.RESTART):
            with self.subTest(stop):

                def progress(step, _, stop=stop):
                    if step is stop:
                        raise Killed

                with self.assertRaises(Killed):
                    self.prepare(True, 120 * GIB, progress)
                self.assertIs(self.engine.situation().state, State.INTERRUPTED)
                with self.assertRaisesRegex(SetupError, "undone first"):
                    self.prepare(True, 120 * GIB)
                self.engine.undo()
                self.assert_undone()
        self.assert_others_unchanged(disks.read(self.loop))

    def test_undo_can_run_again(self):
        self.prepare(True, 120 * GIB)
        real, calls = disks.delete, []

        def fail_second(*words):
            calls.append(words)
            if len(calls) == 2:
                raise SetupError("busy")
            return real(*words)

        with mock.patch("finnos_installer.engine.disk.delete", fail_second), self.assertRaises(SetupError):
            self.engine.undo()
        self.assertIs(self.engine.situation().state, State.INTERRUPTED)
        self.engine.undo()
        self.assert_undone()

    def test_deleted_partition_that_udev_brings_back(self):
        """udev still reads the older table when the kernel has already forgotten the partition."""
        self.prepare(True, 120 * GIB)
        real, back = disks._sfdisk, []

        def late(disk, *options, **settings):
            if "--delete" in options:
                # It fails if the real udev was faster.
                tools.run("partx", "--add", "--nr", options[-1], self.loop, allowed=(0, 1))
                back.append(options[-1])
            real(disk, *options, **settings)

        with mock.patch.object(disks, "_sfdisk", late):
            self.engine.undo()
        self.assertEqual(len(back), 2)
        self.assert_undone()

    def test_undo_refuses_after_outside_changes(self):
        self.prepare(True, 120 * GIB)
        _, saved = self.setup_partition()
        disk = disks.read(self.loop)
        disks.resize(disk, disk.find(saved.root.id), saved.root.size - GIB)
        changed = disks.read(self.loop)
        with self.assertRaisesRegex(SetupError, "outside this app"):
            self.engine.undo()
        self.assertEqual(disks.read(self.loop), changed)
        self.assertIs(self.engine.situation().state, State.RESTART)

    def test_change_between_check_and_write(self):
        disk = disks.read(self.loop)
        sh("sfdisk", "--quiet", "--no-reread", "--no-tell-kernel", "-N", "2", self.loop, text="size=1GiB\n")
        with self.assertRaisesRegex(SetupError, "another program"):
            disks.resize(disk, self.system, self.system.size - GIB)
        with mock.patch("finnos_installer.engine.disk.kernel_agrees", lambda _: False):
            self.assertIn("Restart", " ".join(check.detail for check in self.engine.check().checks))

    def test_wrong_image_and_cancel_change_nothing(self):
        with mock.patch.object(release, "SHA256", "0" * 64), self.assertRaisesRegex(SetupError, "damaged"):
            self.prepare(True, 120 * GIB)
        with self.assertRaises(Cancelled):
            self.prepare(True, 120 * GIB, cancelled=lambda: True)
        self.assertFalse(self.committed)
        self.assert_undone()

    def test_mounted_finnos_partition_stops_undo(self):
        self.prepare(True, 120 * GIB)
        _, saved = self.setup_partition()
        sh("mkfs.ext4", "-q", self.part(saved.root.number))
        mount = self.temp / "mnt"
        sh("mount", self.part(saved.root.number), mount)
        with self.assertRaisesRegex(SetupError, "unmount it"):
            self.engine.undo()
        sh("umount", mount)
        self.engine.undo()
        self.assert_undone()

    def test_encrypted_and_managed_partitions_are_refused(self):
        for kind, text in {
            "crypto_LUKS": "LUKS",
            "BitLocker": "BitLocker",
            "LVM2_member": "LVM",
            "linux_raid_member": "RAID",
        }.items():
            real = probe.content

            def fake(device, kind=kind, real=real):
                return probe.Content(kind, "", "") if device == self.part(4) else real(device)

            with self.subTest(kind), mock.patch("finnos_installer.engine.probe.content", fake):
                report = self.engine.check()
                self.assertFalse(report.ready)
                self.assertIn(text, " ".join(check.detail for check in report.checks if not check.passed))
                self.assertEqual(report.sources, [])

    def test_hybrid_table_is_refused(self):
        with open(self.loop, "r+b") as file:
            file.seek(462)
            file.write(bytes.fromhex("80000000 07 000000 00080000 00200300".replace(" ", "")))
        self.assertIn("hybrid", " ".join(check.detail for check in self.engine.check().checks))


class Ext4Image(DiskImage):
    ROOT_KIND = "ext4"

    def setUp(self):
        super().setUp()
        # The real one needs the kernel and tools of the FinnOS image. The steps it runs are the same.
        real = setup.mounted

        def mounted(device, *options, **settings):
            return contextlib.nullcontext(self.temp) if settings.get("kind") == "squashfs" else real(device, *options, **settings)

        def build(media, live, package, script, plan):
            self.plan = shrink.Plan.load(plan)
            return bytes(40 * MIB)

        self.stack.enter_context(mock.patch("finnos_installer.engine.setup.mounted", mounted))
        self.stack.enter_context(mock.patch("finnos_installer.engine.recovery.build", build))
        # Like the recovery system, a container has no udev that makes the names in /dev/mapper.
        self.stack.enter_context(mock.patch.dict(tools.ENVIRONMENT, DM_DISABLE_UDEV="1"))
        self.firmware.entries["0003"] = "Boot0003* Other"
        self.firmware.order, self.firmware.next = "0003,0000", "0003"

    def assert_undone(self):
        self.assertEqual(disks.read(self.loop), self.before)
        self.assertIs(self.engine.situation().state, State.NOT_STARTED)
        self.assertEqual(sorted(self.firmware.entries), ["0000", "0003"])
        self.assertEqual((self.firmware.order, self.firmware.next), ("0003,0000", "0003"))
        self.assert_files_unchanged()
        self.assertFalse([file.name for file in self.root.glob(".finnos*")])
        with probe.mounted(self.part(1)) as root:
            self.assertFalse((root / "EFI/finnos-setup").exists())
            self.assertFalse((root / "loader").exists())
        self.assertGreater(ext4.read(self.part(5)).size, self.system.size - 256 * MIB)

    def assert_files_unchanged(self):
        # The boot partition gets files for a while, which changes its first bytes for good.
        now = self.fingerprints()
        self.assertEqual({**now, 1: ""}, {**self.fingerprint, 1: ""})
        with probe.mounted(self.part(1)) as root:
            self.assertEqual((root / "EFI/Microsoft/Boot/bootmgfw.efi").read_text(), "Microsoft/Boot/bootmgfw.efi")

    @contextlib.contextmanager
    def stopped(self):
        """The running system is not started while setup works."""
        sh("umount", self.root)
        try:
            yield
        finally:
            snapshot.clean_up()
            sh("mount", self.part(5), self.root)

    def start_setup(self, power=lambda: True):
        self.firmware.next = ""
        with probe.mounted(self.part(1), write=True) as root:
            (root / "loader").mkdir(exist_ok=True)
            for name in setup.SEEDS:
                (root / name).write_text("new")
        states = shrink.StateFile(self.part(1))
        shrink.Shrink(self.plan, states, "script", lambda text: None, power, lambda: None).run()
        return states.state

    def shrink_all(self, starts=6):
        for _ in range(starts):
            state = self.start_setup()
            if state.phase in (shrink.READY, shrink.FAILED):
                return state
        raise AssertionError(f"still {state.phase}")

    def assert_shrunk(self):
        disk = disks.read(self.loop)
        self.assertEqual(set(disk.partitions), self.plan.layout(after=True))
        self.assertLessEqual(ext4.read(self.part(5)).size, self.plan.system_size)
        self.assertEqual(self.firmware.order, "0003,0000")
        self.assertTrue(firmware.is_setup_selected(self.plan.setup.id))
        self.assert_files_unchanged()

    def test_shrink_then_undo(self):
        source = self.source(True)
        self.assertTrue(source.offline)
        self.prepare(True, 120 * GIB)
        self.assertEqual(disks.read(self.loop), self.before)
        self.assertEqual(self.firmware.order, "0003,0000")
        found = self.engine.situation()
        self.assertEqual((found.state, found.offline, found.selected), (State.RESTART, True, True))
        with self.stopped():
            self.assertEqual(self.start_setup().phase, shrink.PROVEN)
            self.assertEqual(self.firmware.order, "0007,0003,0000")
            self.assertEqual(self.shrink_all().phase, shrink.READY)
            self.assertTrue(ext4.is_clean(self.part(5)))
        self.assert_shrunk()
        found = self.engine.situation()
        self.assertEqual((found.state, found.offline, found.selected), (State.RESTART, False, True))
        self.engine.undo()
        self.assert_undone()

    def test_shrink_then_finish(self):
        self.prepare(True, 120 * GIB)
        with self.stopped():
            self.shrink_all()
        self.write_setup("result.txt", "version=1\nstatus=success\n")
        self.engine.finish()
        self.assertIs(self.engine.situation().state, State.NOT_STARTED)
        self.assertEqual(sorted(self.firmware.entries), ["0000", "0003"])
        self.assertEqual((self.firmware.order, self.firmware.next), ("0003,0000", "0003"))
        disk = disks.read(self.loop)
        self.assertEqual(disk.find(self.system.id).end, self.plan.root.offset)
        self.assertIsNone(disk.find(self.plan.setup.id))
        self.assert_files_unchanged()

    def test_undo_before_the_restart_and_between_starts(self):
        self.prepare(True, 120 * GIB)
        self.engine.undo()
        self.assert_undone()
        self.prepare(True, 120 * GIB)
        with self.stopped():
            self.start_setup()
        self.engine.undo()
        self.assert_undone()

    def test_seed_of_another_loader_stays(self):
        with probe.mounted(self.part(1), write=True) as root:
            (root / "loader").mkdir()
            (root / "loader/random-seed").write_text("old")
        self.prepare(True, 120 * GIB)
        with self.stopped():
            self.start_setup()
        self.engine.undo()
        with probe.mounted(self.part(1)) as root:
            self.assertEqual([file.name for file in (root / "loader").iterdir()], ["random-seed"])

    def test_other_changes_of_the_startup_order_stay(self):
        self.prepare(True, 120 * GIB)
        with self.stopped():
            self.start_setup()
        self.firmware.entries["0005"] = "Boot0005* New"
        self.firmware.order, self.firmware.next = "0005,0007,0003,0000", "0005"
        self.engine.undo()
        self.assertEqual((self.firmware.order, self.firmware.next), ("0005,0003,0000", "0005"))

    def test_refusals_put_everything_back(self):
        def low_battery():
            return self.start_setup(power=lambda: False)

        def lost_order():
            self.start_setup()
            self.firmware.order = "0003,0000"
            return self.start_setup()

        def not_unmounted():
            self.start_setup()
            sh("debugfs", "-w", "-R", "set_super_value state 0", self.part(5))
            state = self.start_setup()
            sh("debugfs", "-w", "-R", "set_super_value state 1", self.part(5))
            return state

        def changed_disk():
            self.start_setup()
            changed = shrink.Plan.load(self.plan.text())
            object.__setattr__(changed, "partitions", changed.partitions[1:])
            self.plan, real = changed, self.plan
            state = self.start_setup()
            self.plan = real
            return state

        for refuse, text in (
            (low_battery, "battery"),
            (lost_order, "startup order"),
            (not_unmounted, "shut down"),
            (changed_disk, "changed"),
        ):
            with self.subTest(refuse.__name__):
                self.firmware.next = "0003"
                self.prepare(True, 120 * GIB)
                with self.stopped():
                    state = refuse()
                self.assertEqual(state.phase, shrink.FAILED)
                self.assertIn(text, state.message)
                self.assertEqual((self.firmware.order, self.firmware.next), ("0003,0000", "0003"))
                self.assertEqual(disks.read(self.loop), self.before)
                found = self.engine.situation()
                self.assertIs(found.state, State.FAILED)
                self.assertIn(text, found.message)
                self.engine.undo()
                self.assert_undone()

    def test_grown_again_after_the_shrink(self):
        """Some systems make their file system as large as the partition at each start."""
        self.prepare(True, 120 * GIB)
        with self.stopped(), self.stop_at("finnos_installer.engine.disk.replace_table", 0, before=True):
            self.start_setup()
            with self.assertRaises(Killed):
                self.start_setup()
        sh("resize2fs", self.part(5))
        with self.stopped():
            self.assertEqual(self.shrink_all().phase, shrink.READY)
        self.assert_shrunk()

    @contextlib.contextmanager
    def stop_at(self, target, number, before):
        """Stops like a power cut, before or after a certain use of a function."""
        module, name = target.rsplit(".", 1)
        owner = importlib.import_module(module) if not module.endswith("StateFile") else shrink.StateFile
        real, calls = getattr(owner, name), []

        def replacement(*words, **settings):
            calls.append(name)
            stop = len(calls) == number + 1
            if stop and before:
                raise Killed
            result = real(*words, **settings)
            if stop:
                raise Killed
            return result

        with mock.patch.object(owner, name, replacement):
            yield calls

    @contextlib.contextmanager
    def torn_at(self, number, sector):
        """A power cut that leaves only one of the two sectors of a superblock write on the drive."""
        calls = []

        def write(device, superblock):
            calls.append(device)
            if len(calls) <= number:
                return real(device, superblock)
            with open(device, "r+b", buffering=0) as file:
                file.seek(ext4.SUPERBLOCK + sector * 512)
                file.write(superblock.raw[sector * 512 : (sector + 1) * 512])
                os.fsync(file.fileno())
            raise Killed

        real = ext4.write
        with mock.patch.object(ext4, "write", write), self.assertRaises(Killed):
            yield

    def assert_half_written(self):
        found = ext4.read(self.part(5))
        self.assertFalse(found.is_intact)
        self.assertTrue(found.locked)
        self.assertFalse(ext4.is_clean(self.part(5)))

    def test_half_written_superblock(self):
        for sector in (0, 1):
            for place in ("lock", "unlock", "check", "fail"):
                with self.subTest(place=place, sector=sector):
                    self.firmware.next = "0003"
                    self.prepare(True, 120 * GIB)
                    with self.stopped():
                        self.start_setup()
                        if place in ("check", "fail"):
                            # Stops after the whole lock. The second start first removes the lock of the first one.
                            for number in (1, 2) if place == "fail" else (1,):
                                with self.stop_at("finnos_installer.engine.ext4.write", number, False):
                                    with self.assertRaises(Killed):
                                        self.start_setup()
                                snapshot.clean_up()
                            with self.torn_at(0, sector):
                                self.start_setup()
                        else:
                            # The first write of a start goes to the snapshot, then come the lock and the unlock.
                            with self.torn_at(2 if place == "unlock" else 1, sector):
                                self.start_setup()
                            snapshot.clean_up()
                        self.assert_half_written()
                        state = self.shrink_all()
                    # Two starts were stopped before the commit in the last two places, so setup gives up.
                    ready = place in ("lock", "unlock")
                    self.assertEqual(state.phase, shrink.READY if ready else shrink.FAILED, state.message)
                    self.assertFalse(ext4.read(self.part(5)).locked)
                    self.assertTrue(ext4.is_clean(self.part(5)))
                    self.assertEqual(self.firmware.order, "0003,0000")
                    self.assert_files_unchanged()
                self.engine.undo()
                self.assert_undone()

    def test_repaired_by_hand_after_the_copy(self):
        """What the README tells the user to do if the check after the copy keeps failing."""
        self.prepare(True, 120 * GIB)
        with self.stopped():
            self.start_setup()
            with self.stop_at("finnos_installer.engine.snapshot.merge", 0, False), self.assertRaises(Killed):
                self.start_setup()
            snapshot.clean_up()
            for _ in range(shrink.ATTEMPTS + 1):
                with mock.patch.object(ext4, "is_clean", return_value=False):
                    with self.assertRaisesRegex(SetupError, "did not pass its check"):
                        self.start_setup()
                snapshot.clean_up()
                self.assertTrue(ext4.read(self.part(5)).locked)
            subprocess.run(["e2fsck", "-fy", "-b", "32768", "-B", "4096", self.part(5)], stdout=subprocess.DEVNULL)
            self.assertFalse(ext4.read(self.part(5)).locked)
            state = self.shrink_all()
            self.assertEqual(state.phase, shrink.READY, state.message)
        self.assert_shrunk()
        self.engine.undo()
        self.assert_undone()

    def test_damaged_primary_partition_table(self):
        """Only the backup is left after a power cut, and the next change writes the backup first."""
        self.prepare(True, 120 * GIB)
        with self.stopped():
            self.assertEqual(self.shrink_all().phase, shrink.READY)
        for place in (512, 1024):
            with self.subTest(place=place):
                before = disks.read(self.loop)
                with open(self.loop, "r+b", buffering=0) as file:
                    file.seek(place)
                    data = file.read(512)
                    file.seek(place)
                    file.write(bytes(512))
                    os.fsync(file.fileno())
                self.assertEqual(disks.read(self.loop), before)
                disks.repair(before)
                with open(self.loop, "rb", buffering=0) as file:
                    file.seek(place)
                    self.assertEqual(file.read(512), data)
                self.assertEqual(disks.read(self.loop), before)
        self.engine.undo()
        self.assert_undone()

    def test_stopped_at_every_write(self):
        engine = "finnos_installer.engine"
        counts = {
            f"{engine}.shrink.StateFile.save": 0,
            f"{engine}.ext4.write": 0,
            f"{engine}.shrink.reserve": 0,
            f"{engine}.snapshot.flush": 0,
            f"{engine}.snapshot.merge": 0,
            f"{engine}.disk.replace_table": 0,
            f"{engine}.handoff.fill": 0,
            f"{engine}.firmware.set_order": 0,
            f"{engine}.firmware.restore_order": 0,
            f"{engine}.firmware.select_setup": 0,
        }
        self.prepare(True, 120 * GIB)
        with self.stopped(), contextlib.ExitStack() as stack:
            seen = {target: stack.enter_context(self.stop_at(target, 99, True)) for target in counts}
            self.shrink_all()
        self.engine.undo()
        for target in counts:
            counts[target] = len(seen[target])
            self.assertTrue(counts[target], target)
        for target, count in counts.items():
            for number in range(count):
                for before in (True, False):
                    with self.subTest(target=target, number=number, before=before):
                        self.firmware.next = "0003"
                        self.prepare(True, 120 * GIB)
                        with self.stopped():
                            with self.stop_at(target, number, before), self.assertRaises(Killed):
                                self.shrink_all()
                            snapshot.clean_up()
                            state = self.shrink_all()
                            self.assertEqual(state.phase, shrink.READY, state.message)
                            self.assertTrue(ext4.is_clean(self.part(5)))
                        self.assert_shrunk()
                    self.engine.undo()
                    self.assert_undone()

    def test_undo_stopped_at_every_step(self):
        for target in ("firmware.restore_order", "firmware.restore_next", "firmware.remove_setup", "disk.delete", "disk.resize"):
            for before in (True, False):
                with self.subTest(target=target, before=before):
                    self.firmware.next = "0003"
                    self.prepare(True, 120 * GIB)
                    with self.stopped():
                        self.shrink_all()
                    with self.stop_at(f"finnos_installer.engine.{target}", 0, before), self.assertRaises(Killed):
                        self.engine.undo()
                    self.engine.undo()
                    self.assert_undone()

    def test_small_boot_partition(self):
        with probe.mounted(self.part(1), write=True) as root:
            (root / "large").write_bytes(bytes(60 * MIB))
        source = self.engine.check().sources[0]
        self.assertFalse(source.usable)
        self.assertRegex(source.problem, r"needs 55 MB .* only \d+ MB is free")
        self.prepare(False, 30 * GIB)
        self.engine.undo()

    def test_unallocated_space_then_undo(self):
        self.prepare(False, 30 * GIB)
        self.assertIn(self.system, disks.read(self.loop).partitions)
        self.engine.undo()
        self.assertEqual(disks.read(self.loop), self.before)
        self.assertEqual(self.fingerprints(), self.fingerprint)


if __name__ == "__main__":
    unittest.main()
