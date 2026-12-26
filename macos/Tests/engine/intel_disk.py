"""A made-up Intel Mac drive on a disk image, with Linux, a second macOS and Boot Camp.

As a script it takes one image through the whole hand-off, so a virtual machine can
run setup in between. Needs root. Never touches a physical drive.

  sudo python3 intel_disk.py prepare FOLDER FINNOS_ISO
  sudo python3 intel_disk.py finish FOLDER     after setup ran: check everything, then finish and remove FinnOS
"""

import hashlib
import json
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Engine"))
sys.dont_write_bytecode = True
import finn_intel_setup as intel  # noqa: E402
import finn_mac_setup as tool  # noqa: E402

intel.SCRIPT = ROOT.parent / "shared/finnos-setup.sh"
LINUX = f"%{intel.LINUX_GUID}%"
GB = 10 ** 9


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


class Disk:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.image = self.folder / "mac.img"
        self.record = self.folder / "before.json"
        self.disk = None
        self.chip = "none"  # The Mac that runs the test is not the one on the image.

    def create(self, *order):
        """Partitions in this order. Linux goes before macOS by default, where it keeps its number."""
        with open(self.image, "wb") as image:
            image.truncate(88_500 * 10 ** 6)
        self.attach()
        kinds = {"linux": (LINUX, "%noformat%", "1g"), "macos": ("APFS", "Main", "85g"), "other": ("APFS", "Other", "1g"),
                 "windows": ("MS-DOS FAT32", "BOOTCAMP", "0b")}
        order = order or ("linux", "macos", "other", "windows")
        run("diskutil", "partitionDisk", self.disk, "GPT", *(word for name in order for word in kinds[name]))
        for part in plistlib.loads(run("diskutil", "list", "-plist", self.disk).encode())["AllDisksAndPartitions"][0]["Partitions"]:
            if part["Content"] == "Linux Filesystem":
                with open(f"/dev/r{part['DeviceIdentifier']}", "wb", buffering=0) as linux:
                    linux.write(os.urandom(4 << 20))
        for item in self.containers():
            name = item["Volumes"][0]["Name"]
            run("diskutil", "apfs", "addVolume", item["ContainerReference"], "APFS", name + " System", "-role", "S")
        self.volume().joinpath("document").write_bytes(os.urandom(1 << 20))
        self.quiet()

    def attach(self):
        attached = plistlib.loads(run("hdiutil", "attach", "-plist", "-nomount", "-imagekey",
                                      "diskimage-class=CRawDiskImage", str(self.image)).encode())
        # The list also has the disks macOS makes up for APFS containers.
        self.disk = next(e["dev-entry"].removeprefix("/dev/") for e in attached["system-entities"]
                         if e.get("content-hint") in (None, "", "GUID_partition_scheme"))
        # macOS lists the APFS volumes only after a moment.
        for _ in range(30):
            if not self.record.exists() or any(v["Name"] == "Main" for c in self.containers() for v in c["Volumes"]):
                break
            time.sleep(1)

    def detach(self):
        subprocess.run(["hdiutil", "detach", "-force", self.disk], capture_output=True)

    def containers(self):
        return [c for c in tool.containers()
                if any(s["DeviceIdentifier"].startswith(self.disk + "s") for s in c["PhysicalStores"])]

    def container(self, name="Main"):
        return next(c["ContainerReference"] for c in self.containers()
                    if any(v["Name"] == name for v in c["Volumes"]))

    def volume(self):
        device = next(v["DeviceIdentifier"] for c in self.containers() for v in c["Volumes"] if v["Name"] == "Main")
        if not tool.info(device).get("MountPoint"):
            run("diskutil", "mount", device)
        return Path(tool.info(device)["MountPoint"])

    def quiet(self):
        """macOS writes to mounted volumes by itself, which would look like a change."""
        for part in self.layout()["partitions"]:
            if part["kind"] in ("windows", "data", "efi"):
                subprocess.run(["diskutil", "unmount", part["id"]], capture_output=True)
        run("diskutil", "unmountDisk", self.container("Other"))

    def layout(self):
        return tool.read_layout(self.container(), internal=False)

    def setup(self):
        setup = intel.IntelSetup(tool.Store(self.folder / "state"), self.layout, work=str(self.folder))
        setup.chip = lambda: self.chip
        return setup

    def act(self, action, **request):
        setup = self.setup()
        try:
            return getattr(setup, action)({"user": "tester", **request})
        finally:
            if hasattr(setup.store, "lock"):
                setup.store.lock.close()
            if setup.events:
                setup.events.close()

    def request(self, image, size=24 * GB):
        return {"layout": tool.fingerprint(self.layout()), "size_bytes": size, "image": str(image),
                "image_sha256": intel.digest(image), "cancel": str(self.folder / "cancel")}

    def others(self):
        """Every byte of the partitions that setup has to leave alone, and the document in macOS."""
        sums = {"document": intel.digest(self.volume() / "document")}
        for part in self.layout()["partitions"]:
            if part["kind"] in ("linux", "macos", "windows", "data") and not part["active"] and part["uuid"] in self.known():
                sums[part["uuid"]] = intel.digest(f"/dev/r{part['id']}")
        return sums

    def known(self):
        if not self.record.exists():
            return [p["uuid"] for p in self.layout()["partitions"]]
        return json.loads(self.record.read_text())["uuids"]

    def remember(self):
        self.record.write_text(json.dumps({"uuids": self.known(), "layout": tool.fingerprint(self.layout()),
                                           "others": self.others()}))

    def boot_files(self):
        esp = next(p for p in self.layout()["partitions"] if p["kind"] == "efi")
        with intel.mounted(esp["id"]) as folder:
            return sorted(str(p.relative_to(folder)) for p in (folder / "EFI").rglob("*") if p.is_file())


def main(action, folder, image=None):
    disk = Disk(folder)
    if action == "prepare":
        disk.folder.mkdir(parents=True, exist_ok=True)
        disk.create()
        disk.remember()
        try:
            result = disk.act("install", **disk.request(image))
            assert result["ok"], result
            assert disk.others() == json.loads(disk.record.read_text())["others"], "another system changed"
        finally:
            disk.detach()
        return
    disk.attach()
    try:
        before = json.loads(disk.record.read_text())
        assert disk.others() == before["others"], "another system changed while setup ran"
        report = disk.setup().status()
        print("result:", report["result"])
        assert report["result"]["status"] == "success"
        assert disk.act("undo").get("unconfirmed"), "an installed FinnOS was not protected"
        print("startup files:", disk.boot_files())
        assert disk.act("finish")["ok"]
        names = [(p["name"], p["size"]) for p in disk.layout()["partitions"]]
        print("after Finish:", names, disk.boot_files())
        assert not any(name == intel.LABEL for name, _ in names)
        assert "EFI/BOOT/BOOTX64.EFI" in disk.boot_files()
        assert disk.others() == before["others"], "another system changed during Finish"
        if image != "keep":
            assert disk.act("undo", confirmed=True)["ok"]
            assert tool.fingerprint(disk.layout()) == before["layout"], "the layout is not what it was"
            assert disk.others() == before["others"], "another system changed during Undo"
            assert not any("FinnOS" in name or "BOOTX64" in name for name in disk.boot_files())
            print("after Undo: the drive is as it was")
    finally:
        disk.detach()


if __name__ == "__main__":
    main(*sys.argv[1:])
