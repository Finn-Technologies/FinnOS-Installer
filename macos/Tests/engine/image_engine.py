"""The pinned FinnOS engine, pointed at a disk image instead of the internal drive.

Partitioning, formatting, writing and reading back are the engine's own code. What a
disk image cannot provide is replaced: the Mac model, the internal-drive flag, the
boot chain and firmware checks, the recovery pairing source, and bless.
"""

import getpass
import json
import re
import subprocess
import sys
from pathlib import Path

config = json.loads(Path(sys.argv[1]).read_text())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Engine"))
from run_engine import load  # noqa: E402

engine = load(config["engine"])

disk, container = config["disk"], config["container"]
real_info = engine._diskutil_info_plist
real_run = subprocess.run


def on_image(device):
    whole = re.match(r"(?:/dev/)?r?(disk[0-9]+)", device)
    if not whole:
        return False
    if whole.group(1) == disk:
        return True
    owners = engine.plistlib.loads(subprocess.check_output(["diskutil", "apfs", "list", "-plist"]))["Containers"]
    return any(c["ContainerReference"] == whole.group(1) and
               all(s["DeviceIdentifier"].startswith(disk + "s") for s in c["PhysicalStores"]) for c in owners)


def info(device):
    if device == "/":
        return {"APFSContainerReference": container}
    result = real_info(device)
    if on_image(str(result.get("DeviceIdentifier", ""))):
        result["Internal"] = True
    return result


def run(command, **options):
    if command[0] == "bless":
        if not on_image(command[command.index("--device") + 1]):
            raise RuntimeError("bless outside the test image")
        if getpass.getpass("Password for tester: ") != config["password"]:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0)
    if command[0] in ("diskutil", "newfs_msdos"):
        targets = [a for a in command[1:] if re.match(r"(/dev/)?r?disk[0-9]", a)]
        if command[0] == "newfs_msdos" or "list" not in command[1:3] and command[1] != "info":
            if not targets or not all(on_image(t) for t in targets):
                raise RuntimeError(f"A command left the test image: {command}")
    return real_run(command, **options)


def host():
    entry = engine._get_apfs_container(container)
    return engine.HostInfo(
        os_name="Darwin", arch="arm64", model="Mac16,12", targettype="J713AP", cpu_brand="Apple M4",
        mem_bytes=16 << 30, macos_version="26.2", build_version="TEST", filevault_enabled=False, filevault_raw="",
        container_id=container, container_content="Apple_APFS",
        physical_store=entry["PhysicalStores"][0]["DeviceIdentifier"], disk_id=disk,
        container_total_bytes=entry["CapacityCeiling"], container_free_bytes=entry["CapacityFree"])


def boot_assets(bundle, _):
    return bundle / "vmlinuz-linux-asahi", bundle / "initramfs-linux-asahi.img", bundle / "m1n1-stage1.bin"


engine._diskutil_info_plist = info
engine.subprocess.run = run
engine.probe_live_host = host
engine.boot_assets = boot_assets
engine.check_storage = lambda *_: "test"
engine.check_stub = lambda *_: "26.2"
engine._pairing_source = lambda _: Path(config["preboot"])
engine.firmware_inputs = lambda *_: ({"firmware.cpio": b"test"}, {"missing_optional": [], "file_count": 1})
if config.get("fail_at") == "root":
    def fail(*_):
        raise OSError("Simulated write error")
    engine._stream_rootfs = lambda image, size, checksum, destination=None: fail() if destination else None
sys.exit(engine.main(sys.argv[2:]))
