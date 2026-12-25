"""Installs and removes FinnOS on a disk image that also holds other systems.

Needs root and about 2 GB of real space. Never touches a physical drive.
"""

import hashlib
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Engine"))
sys.dont_write_bytecode = True
import finn_mac_setup as tool  # noqa: E402

GIB = 1 << 30
ENGINE = Path(os.environ.get("FINNOS_ENGINE", ROOT / ".build/FinnOS")) / "tools/finn-mac-install"
LINUX = "%0FC63DAF-8483-4772-8E79-3D69D8477DE4%"


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def digest(part, length=64 << 20):
    """Enough of a partition to catch a write to it: the first and last 64 MB."""
    sha = hashlib.sha256()
    with open(f"/dev/r{part['id']}", "rb", buffering=0) as device:
        for start in (0, part["size"] - length):
            device.seek(start)
            remaining = length
            while remaining:
                block = device.read(min(remaining, 1 << 20))
                sha.update(block)
                remaining -= len(block)
    return sha.hexdigest()


@unittest.skipUnless(sys.platform == "darwin" and os.geteuid() == 0, "needs root on macOS")
class DiskImage(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="finnos-image-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name).resolve()
        run("hdiutil", "create", "-size", "130g", "-type", "SPARSE", "-layout", "NONE", str(self.folder / "mac"))
        attached = plistlib.loads(run("hdiutil", "attach", "-plist", "-nomount",
                                      str(self.folder / "mac.sparseimage")).encode())
        self.disk = attached["system-entities"][0]["dev-entry"].removeprefix("/dev/")
        self.addCleanup(subprocess.run, ["hdiutil", "detach", "-force", self.disk], capture_output=True)
        run("diskutil", "partitionDisk", self.disk, "GPT",
            "APFS", "Main", "85g", "APFS", "Other", "4g", "MS-DOS FAT32", "BOOTCAMP", "2g", "free", "free", "0")
        run("diskutil", "addPartition", f"{self.disk}s4", LINUX, "%noformat%", "2g")
        with open(f"/dev/r{self.disk}s5", "wb", buffering=0) as linux:
            linux.write(os.urandom(4 << 20))
        self.container = self._container(f"{self.disk}s2")
        self._make_macos(self.container, "Main")
        self._make_macos(self._container(f"{self.disk}s3"), "Other")
        run("diskutil", "unmount", f"{self.disk}s4")
        run("diskutil", "unmount", f"{self.disk}s1") if tool.info(f"{self.disk}s1").get("MountPoint") else None
        run("diskutil", "unmountDisk", self._container(f"{self.disk}s3"))
        self.setup = self._setup()
        self.before = self._layout()
        self.others = {p["uuid"]: digest(p) for p in self.before["partitions"] if not p["active"]}
        self.marker = Path(tool.info(f"{self.container}s1")["MountPoint"]) / "document"
        self.marker.write_bytes(os.urandom(1 << 20))
        self.marker_digest = hashlib.sha256(self.marker.read_bytes()).digest()

    def _container(self, store):
        return next(c["ContainerReference"] for c in tool.containers()
                    if store in [s["DeviceIdentifier"] for s in c["PhysicalStores"]])

    def _make_macos(self, container, name):
        run("diskutil", "apfs", "addVolume", container, "APFS", name + " System", "-role", "S")
        run("diskutil", "apfs", "addVolume", container, "APFS", name + " Recovery", "-role", "R")
        if name == "Main":
            device = next(v["DeviceIdentifier"] for c in tool.containers() if c["ContainerReference"] == container
                          for v in c["Volumes"] if v["Roles"] == ["Recovery"])
            mounted = tool.info(device).get("MountPoint")
            if not mounted:
                run("diskutil", "mount", device)
                mounted = tool.info(device)["MountPoint"]
            self.group = str(uuid.uuid4()).upper()
            firmware = Path(mounted) / self.group / "usr/standalone/firmware"
            firmware.mkdir(parents=True)
            with open(firmware / "arm64eBaseSystem.dmg", "wb") as image:
                image.truncate(101 << 20)

    def _layout(self):
        return tool.read_layout(self.container, internal=False)

    def _setup(self, **options):
        preboot = self.folder / self.group
        (preboot / "restore").mkdir(parents=True, exist_ok=True)
        (preboot / "restore/BuildManifest.plist").write_bytes(plistlib.dumps({}))
        (preboot / "var/db").mkdir(parents=True, exist_ok=True)
        (preboot / "var/db/AdminUserRecoveryInfo.plist").write_bytes(plistlib.dumps({}))
        config = self.folder / "engine.json"
        config.write_text(json.dumps({
            "engine": str(ENGINE), "disk": self.disk, "container": self.container, "preboot": str(preboot),
            "password": "correct horse", **options}))
        store = tool.Store(self.folder / "state")
        python = [sys.executable, "-B", "-u", str(ROOT / "Tests/engine/image_engine.py"), str(config)]
        return tool.Setup(store, self._layout, python, str(self.folder))

    def _request(self, password="correct horse"):
        files = self.folder / "files"
        bundle = files / "m1n1-bundle-j713"
        bundle.mkdir(parents=True)
        root = bytearray(os.urandom(32 << 20))
        root[1080:1082] = b"\x53\xef"
        rootfs = files / "root.img"
        rootfs.write_bytes(root)
        for name in ("m1n1.bin", "u-boot-nodtb.bin", "t8132-j713.dtb", "finn-bootaa64.efi", "vmlinuz-linux-asahi",
                     "initramfs-linux-asahi.img", "m1n1-stage1.bin"):
            (bundle / name).write_bytes(b"test " * 1000)
        (bundle / "manifest.json").write_text(json.dumps({"rootfs": {"raw": {
            "size": len(root), "sha256": hashlib.sha256(root).hexdigest()}}}))
        self.root_digest = hashlib.sha256(root).hexdigest()
        for name in ("stub", "vendorfw"):
            (files / name).mkdir()
        subprocess.run(f"tar -cf - -C '{files}' m1n1-bundle-j713 | zstd -q -o '{files}/bundle.tar.zst'",
                       shell=True, check=True)
        os.mkfifo(files / "answers", 0o600)

        def answer():
            with open(files / "answers", "w") as pipe:
                pipe.write(password + "\n")
        threading.Thread(target=answer, daemon=True).start()
        return {
            "layout": tool.fingerprint(self.before), "size_gib": 28.0, "user": "tester",
            "bundle": str(files / "bundle.tar.zst"),
            "bundle_sha256": hashlib.sha256((files / "bundle.tar.zst").read_bytes()).hexdigest(),
            "rootfs": str(rootfs), "stub": str(files / "stub"), "firmware": str(files / "vendorfw"),
            "cancel": str(files / "cancel"), "answers": str(files / "answers")}

    def _install(self, request):
        try:
            return self.setup.install(request)
        finally:
            self.setup.store.lock.close()
            if self.setup.events:
                self.setup.events.close()

    def _undo(self, **request):
        try:
            return self.setup.undo({"user": "tester", **request})
        finally:
            self.setup.store.lock.close()
            if self.setup.events:
                self.setup.events.close()

    def _log(self):
        return (self.setup.store.root / "install.log").read_text()

    def assertOthersUntouched(self):
        now = {p["uuid"]: p for p in self._layout()["partitions"]}
        for identifier, expected in self.others.items():
            self.assertEqual(digest(now[identifier]), expected, now[identifier]["name"])
        self.assertEqual(hashlib.sha256(self.marker.read_bytes()).digest(), self.marker_digest)

    def test_install_then_remove(self):
        result = self._install(self._request())
        self.assertTrue(result["ok"], self._log())
        state = self.setup.store.load()
        self.assertEqual(state["phase"], "staged")
        after = self._layout()
        made = [p for p in after["partitions"] if p["uuid"] in state["created"]]
        self.assertEqual({p["kind"] for p in made} - {"apple"}, {"finnos", "linux"})
        self.assertOthersUntouched()
        with self.assertRaisesRegex(tool.SetupError, "Confirm"):
            self._undo()
        self.assertTrue(self._undo(confirmed=True)["ok"])
        self.assertEqual(tool.fingerprint(self._layout()), tool.fingerprint(self.before))
        self.assertIsNone(self.setup.store.load())
        self.assertOthersUntouched()

    def test_failure_while_writing_can_be_undone(self):
        self.setup = self._setup(fail_at="root")
        result = self._install(self._request())
        self.assertFalse(result["ok"])
        self.assertTrue(result["changed"], self._log())
        self.assertEqual(self.setup.store.load()["phase"], "failed")
        self.assertOthersUntouched()
        self.assertTrue(self._undo()["ok"])
        self.assertEqual(tool.fingerprint(self._layout()), tool.fingerprint(self.before))
        self.assertOthersUntouched()

    def test_undo_refuses_a_partition_it_did_not_create(self):
        self.setup.store.root.mkdir()
        store = next(p for p in self.before["partitions"] if p["active"])
        self.setup.store.save({
            "version": 1, "phase": "failed", "disk": self.disk, "user": "tester", "store_uuid": store["uuid"],
            "before": self.before["partitions"], "created": []})
        run("diskutil", "apfs", "resizeContainer", self.container, "80g")
        run("diskutil", "addPartition", store["id"], "APFS", "Someone else", "4g")
        layout = tool.fingerprint(self._layout())
        with self.assertRaisesRegex(tool.SetupError, "was not created by this setup"):
            self._undo()
        self.assertEqual(tool.fingerprint(self._layout()), layout)

    def test_cancel_before_the_disk_changes(self):
        request = self._request()
        Path(request["cancel"]).touch()
        result = self._install(request)
        self.assertTrue(result["cancelled"], self._log())
        self.assertIsNone(self.setup.store.load())
        self.assertEqual(tool.fingerprint(self._layout()), tool.fingerprint(self.before))

    def test_changed_layout_stops_before_the_engine(self):
        request = self._request()
        request["layout"][3][3] += 4096
        with self.assertRaisesRegex(tool.SetupError, "changed since you reviewed"):
            self._install(request)
        self.assertIsNone(self.setup.store.load())
        self.assertEqual(tool.fingerprint(self._layout()), tool.fingerprint(self.before))


if __name__ == "__main__":
    unittest.main()
