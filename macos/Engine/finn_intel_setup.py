"""Prepares an Intel Mac for the FinnOS hand-off described in docs/handoff.md.

macOS gives up space at the end of its own container. Setup puts two partitions there:
a small one with the FinnOS live system, and the empty one FinnOS is installed into.
Nothing here changes startup settings. System Integrity Protection does not allow it,
so the user picks the setup partition by holding Option.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import uuid
import zlib
from pathlib import Path

import finn_mac_setup as base
from finn_mac_setup import EFI, HERE, LINUX_ROOT, SetupError

MIB = 1 << 20
SETUP_SIZE = 3 << 30
SPACER = 128 * MIB  # diskutil puts an Apple_Boot partition behind each new Linux partition.
ROOT_MINIMUM = 20 << 30
GAP = 64 * MIB  # FinnOS grows into free space behind it when there is more than this.
LABEL = "FINNSETUP"
FOLDER = "finnos-setup"
LINUX_GUID = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
BASIC = {"microsoft basic data", "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"}
IMAGE_FILES = {
    "EFI/BOOT/BOOTx64.EFI": "EFI/BOOT/BOOTX64.EFI",
    "finn/boot/x86_64/vmlinuz-linux": "finn/boot/x86_64/vmlinuz-linux",
    "finn/boot/x86_64/initramfs-linux.img": "finn/boot/x86_64/initramfs-linux.img",
    "finn/x86_64/airootfs.sfs": "finn/x86_64/airootfs.sfs",
    "finn/x86_64/airootfs.sha512": "finn/x86_64/airootfs.sha512",
}
# The live system of the T2 image needs these, as `finn-macbook-setup t2-boot --params` prints them.
T2_OPTIONS = "intel_iommu=on iommu=pt pm_async=off brcmfmac.feature_disable=0x82000 "
# The models in support.apple.com/103265. The list is complete, because Apple makes no new Intel Macs.
T2_MODELS = {
    "MacBookAir8,1", "MacBookAir8,2", "MacBookAir9,1", "MacBookPro15,1", "MacBookPro15,2", "MacBookPro15,3",
    "MacBookPro15,4", "MacBookPro16,1", "MacBookPro16,2", "MacBookPro16,3", "MacBookPro16,4", "Macmini8,1",
    "iMac20,1", "iMac20,2", "iMacPro1,1", "MacPro7,1",
}
LOADER = "default finnos-setup.conf\ntimeout 0\neditor no\nconsole-mode max\n"
SCRIPT = HERE / "finnos-setup.sh"


def limit_after(layout, store):
    """Where the space behind macOS ends: the next partition or the end of the disk."""
    following = [p["offset"] for p in layout["partitions"] if p["offset"] > store["offset"]]
    # The backup partition table needs the last blocks of the disk.
    return min(following) if following else layout["size"] - MIB


def layout_problems(layout):
    """Reasons this disk cannot be used, beyond those `read_layout` finds. Read-only and without root."""
    store = next((p for p in layout["partitions"] if p["active"]), None)
    if layout["problems"] or not store:
        return []
    problems = []
    if [p["kind"] for p in layout["partitions"]].count("efi") != 1:
        problems.append("The drive needs exactly one EFI system partition.")
    moved = [p["name"] for p in layout["partitions"] if p["kind"] == "linux" and p["offset"] > store["offset"]]
    if moved:
        problems.append("A Linux system comes after macOS on this drive. macOS would give its partitions new numbers, "
                        "and it might not start again.")
    gap = limit_after(layout, store) - store["offset"] - store["size"]
    if gap > GAP:
        problems.append("There is free space after macOS. Give it to macOS in Disk Utility first.")
    if layout.get("converting"):
        problems.append("FileVault is still encrypting or decrypting this drive. Wait until it is done.")
    return problems


# --------------------------------------------------------------------------- partition table


def read_table(disk, open_device=open):
    """The disk GUID and every partition from the disk itself, to compare with what diskutil says."""
    block = base.info(disk).get("DeviceBlockSize") or 512
    with open_device(f"/dev/r{disk}", "rb", buffering=0) as device:
        mbr = device.read(block)
        header = device.read(block)
        return parse_table(mbr, header, block, lambda lba, size: _read_at(device, lba * block, size, block))


def _read_at(device, offset, size, block):
    device.seek(offset)
    return device.read(-(-size // block) * block)[:size]


def parse_table(mbr, header, block, read):
    kinds = [mbr[446 + 16 * i + 4] for i in range(4)]
    if mbr[510:512] != b"\x55\xaa" or [k for k in kinds if k] != [0xEE]:
        raise SetupError("This drive has a hybrid partition table, as older Boot Camp setups use. "
                         "FinnOS cannot be installed next to it. Nothing was changed.")
    if header[:8] != b"EFI PART":
        raise SetupError("The partition table could not be read. Nothing was changed.")
    length = struct.unpack_from("<I", header, 12)[0]
    checksum = struct.unpack_from("<I", header, 16)[0]
    if not 92 <= length <= block or zlib.crc32(header[:16] + bytes(4) + header[20:length]) != checksum:
        raise SetupError("The partition table is damaged. Nothing was changed.")
    start, count, size, table_sum = struct.unpack_from("<QIII", header, 72)
    if size < 128 or not 0 < count * size <= MIB:
        raise SetupError("The partition table has an unknown format. Nothing was changed.")
    table = read(start, count * size)
    if zlib.crc32(table) != table_sum:
        raise SetupError("The partition table is damaged. Nothing was changed.")
    parts = {}
    for index in range(count):
        entry = table[index * size:(index + 1) * size]
        if any(entry[:16]):
            first, last = struct.unpack_from("<QQ", entry, 32)
            parts[str(uuid.UUID(bytes_le=entry[16:32])).upper()] = {
                "type": str(uuid.UUID(bytes_le=entry[:16])), "number": index + 1,
                "offset": first * block, "size": (last - first + 1) * block}
    return {"disk": str(uuid.UUID(bytes_le=header[56:72])), "partitions": parts}


def check_table(table, layout):
    seen = {p["uuid"]: (p["offset"], p["size"]) for p in layout["partitions"]}
    if seen != {k: (p["offset"], p["size"]) for k, p in table["partitions"].items()}:
        raise SetupError("macOS and the partition table do not agree about this drive.")


# --------------------------------------------------------------------------- hand-off files


def plan(disk, esp, root, setup, partitions):
    lines = ["version=1", f"disk={disk}", f"esp={esp}", f"root={root}", f"setup={setup}"]
    lines += [f"partition={p['uuid']} {p['offset']} {p['size']}" for p in partitions]
    return "\n".join(lines).lower() + "\n"


def loader_entry(setup, t2=False):
    device = f"/dev/disk/by-partuuid/{setup.lower()}"
    command = (f"mkdir -p /run/finnos-setup/media && mount -o ro {device} /run/finnos-setup/media && "
               f"cp -r /run/finnos-setup/media/{FOLDER} /run/finnos-setup/tool && "
               "umount /run/finnos-setup/media && exec bash /run/finnos-setup/tool/finnos-setup.sh")
    return ("title   Install FinnOS next to macOS\n"
            "linux   /finn/boot/x86_64/vmlinuz-linux\n"
            "initrd  /finn/boot/x86_64/initramfs-linux.img\n"
            f"options archisobasedir=finn archisodevice={device} copytoram=y checksum=y cow_spacesize=25% "
            f"{T2_OPTIONS if t2 else ''}"
            "console=tty0 systemd.firstboot=off systemd.show_status=no quiet loglevel=1 vt.global_cursor_default=0 "
            f"systemd.run_success_action=none systemd.run_failure_action=none \"systemd.run=/bin/bash -c '{command}'\"\n")


def parse_result(text):
    values = dict(line.rstrip("\r").split("=", 1) for line in text.split("\n") if "=" in line)
    if values.get("status") not in ("success", "failed"):
        return None
    return {"status": values["status"], "message": values.get("message", ""), "warning": values.get("warning", "")}


# --------------------------------------------------------------------------- volumes


@contextlib.contextmanager
def mounted(device, write=False):
    """The volume's folder. Puts the mount back as it was."""
    before = base.info(device)
    point = before.get("MountPoint")
    if point and write and before.get("WritableVolume") is not True:
        _command("/usr/sbin/diskutil", "unmount", device)
        point = None
    already = bool(point)
    if not point:
        _command("/usr/sbin/diskutil", "mount", *([] if write else ["readOnly"]), device)
        point = base.info(device).get("MountPoint")
    if not point:
        raise SetupError(f"{device} could not be opened.")
    try:
        yield Path(point)
    finally:
        if not already:
            subprocess.run(["/bin/sync"], check=False)
            _command("/usr/sbin/diskutil", "unmount", device)


def _command(*command):
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
        raise SetupError(detail[-1] if detail else f"{command[1]} failed.")
    return result.stdout


def security_chip(run=subprocess.run):
    """"t2", "none" or "unknown". Only a report that could be read counts as proof of a Mac without a T2 chip."""
    try:
        model = run(["/usr/sbin/sysctl", "-n", "hw.model"], capture_output=True, text=True)
        if model.returncode == 0 and model.stdout.strip() in T2_MODELS:
            return "t2"
        report = run(["/usr/sbin/system_profiler", "SPiBridgeDataType", "-json"], capture_output=True, text=True)
        if report.returncode or model.returncode or not model.stdout.strip():
            return "unknown"
        chips = json.loads(report.stdout)["SPiBridgeDataType"]
        texts = [" ".join(v for v in chip.values() if isinstance(v, str)) for chip in chips]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "unknown"
    if any(re.search(r"\bT2\b|\biBridge2,", text) for text in texts):
        return "t2"
    return "none" if all(re.search(r"\bT1\b|\biBridge1,", text) for text in texts) else "unknown"


def is_t2_image(image):
    """FinnOS puts these options into every boot menu of its T2 image."""
    menus = subprocess.run(["/usr/bin/tar", "-xOf", str(image), "loader/entries/*.conf"], capture_output=True)
    return T2_OPTIONS.strip().encode() in menus.stdout


def digest(path):
    sha = hashlib.sha256()
    with open(path, "rb", buffering=0) as source:
        for block in iter(lambda: source.read(4 * MIB), b""):
            sha.update(block)
    return sha.hexdigest()


# --------------------------------------------------------------------------- setup


class IntelSetup(base.Setup):
    chip = staticmethod(security_chip)

    def status(self):
        report = super().status()
        report["layout"]["problems"] += layout_problems(report["layout"])
        state = report["state"]
        if state and state["phase"] == "staged" and not report["running"]:
            report["result"] = self.result(state, report["layout"])
        return report

    def result(self, state, layout):
        """What setup wrote after the restart. None if it did not get that far."""
        setup = self._current(state, "setup", layout)
        if not setup:
            return None
        try:
            with mounted(setup["id"]) as folder:
                return parse_result((folder / FOLDER / "result.txt").read_text("utf-8", "replace"))
        except (SetupError, OSError):
            return None

    # Install

    def install(self, request):
        self.store.open()
        if self.store.load():
            raise SetupError("An earlier setup has to be finished or undone first.")
        self.events = base.Events(self.store.root)
        layout = self.layout()
        self._check(request, layout)
        self.events.send(event="checking")
        work = Path(tempfile.mkdtemp(prefix="finnos-setup.", dir=self.work or "/private/var/root"))
        try:
            image = work / "finnos.iso"
            # A private copy cannot change after it is checked. On APFS it takes no space.
            if subprocess.run(["/bin/cp", "-c", request["image"], str(image)], capture_output=True).returncode:
                shutil.copyfile(request["image"], image)
            if digest(image) != request["image_sha256"].lower():
                raise SetupError("The FinnOS image changed after it was verified. Nothing was changed.")
            table = read_table(layout["disk"])
            check_table(table, layout)
            self._check_boot_files(self._esp(layout))
            if Path(request["cancel"]).exists():
                return {"event": "result", "ok": False, "cancelled": True, "changed": False}
            self._check(request, self.layout())
            t2 = self._check_chip(image)
            return self._install(request, layout, table, image, t2)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _check(self, request, layout):
        problems = layout["problems"] + layout_problems(layout)
        if problems:
            raise SetupError(problems[0] + " Nothing was changed.")
        if base.fingerprint(layout) != request["layout"]:
            raise SetupError("The disk changed since you reviewed it. Nothing was changed.")
        size = request["size_bytes"]
        if type(size) is not int or size < ROOT_MINIMUM + SPACER + 4 * MIB:
            raise SetupError("This size is too small for FinnOS. Nothing was changed.")
        if layout["shrinkable"] is None or size + SETUP_SIZE > layout["shrinkable"]:
            raise SetupError("macOS cannot release this much space. Nothing was changed.")

    def _check_chip(self, image):
        """Asks the Mac itself, whatever the app found. The wrong image has no driver for the built-in keyboard."""
        chip = self.chip()
        if chip not in ("t2", "none"):
            raise SetupError("This Mac did not report whether it has a T2 chip. Nothing was changed.")
        if is_t2_image(image) != (chip == "t2"):
            raise SetupError("This Mac has a T2 chip and needs the FinnOS image for it. Nothing was changed." if chip == "t2"
                             else "This FinnOS image is only for Macs with a T2 chip. Nothing was changed.")
        return chip == "t2"

    def _check_boot_files(self, esp):
        if str(base.info(esp["id"]).get("FilesystemType")).lower() != "msdos":
            raise SetupError("The EFI system partition has an unknown format. Nothing was changed.")
        with mounted(esp["id"]) as folder:
            if (folder / "EFI/FinnOS").exists():
                raise SetupError("FinnOS startup files already exist on this Mac. Nothing was changed.")
            for path in ("System/Library/CoreServices/boot.efi", "EFI/Apple/Boot/boot.efi"):
                # FinnOS would add a macOS menu entry for these, and it cannot start macOS from APFS.
                if (folder / path).exists():
                    raise SetupError("The EFI system partition has startup files that this app does not know. "
                                     "Nothing was changed.")
            if shutil.disk_usage(folder).free < 20 * MIB:
                raise SetupError("The EFI system partition is full. FinnOS needs 20 MB there. Nothing was changed.")

    def _esp(self, layout):
        return next(p for p in layout["partitions"] if p["type"].lower() in EFI)

    def _install(self, request, layout, table, image, t2):
        store = next(p for p in layout["partitions"] if p["active"])
        state = {
            "version": 1, "platform": "intel", "phase": "installing", "disk": layout["disk"], "user": request["user"],
            "store_uuid": store["uuid"], "before": layout["partitions"], "created": [], "started": time.time()}
        self.store.save(state)
        self.events.send(event="committed")
        try:
            self._make_partitions(state, layout, store, request["size_bytes"])
            self.events.send(event="step", step=3)
            self._write_files(state, table["disk"], image, t2)
            self.events.send(event="step", step=4)
            self._verify(state, table["disk"])
        except Exception as error:
            return self._roll_back(state, str(error) or type(error).__name__)
        state.update(phase="staged", staged=time.time())
        self.store.save(state)
        return {"event": "result", "ok": True, "changed": True}

    def _roll_back(self, state, reason):
        self.events.write(f"FAILED: {reason}\n")
        try:
            self._remove_everything(state)
        except Exception as error:
            self.events.write(f"UNDO FAILED: {error}\n")
            state.update(phase="failed", message=reason)
            self.store.save(state)
            return {"event": "result", "ok": False, "changed": True, "message": reason}
        self.store.clear()
        return {"event": "result", "ok": False, "changed": False,
                "message": f"{reason} The disk is back as it was."}

    def _make_partitions(self, state, layout, store, size):
        self._resize(store, store["size"] - size - SETUP_SIZE)
        shrunk = self._current(state, "store", self.layout())
        if shrunk["size"] > store["size"] - size - SETUP_SIZE + MIB:
            raise SetupError("macOS did not release the space.")
        self.events.send(event="step", step=2)
        self._run("/usr/sbin/diskutil", "addPartition", shrunk["id"], "MS-DOS FAT32", LABEL, f"{SETUP_SIZE}B")
        setup = self._record(state)["setup"]
        end = limit_after({**layout, "partitions": state["before"]}, store)
        room = (end - setup["offset"] - setup["size"]) // MIB - 2
        self._run("/usr/sbin/diskutil", "addPartition", setup["id"], f"%{LINUX_GUID}%", "%noformat%", f"{room * MIB}B")
        root = self._record(state).get("root")
        if not root or root["size"] < ROOT_MINIMUM:
            raise SetupError("The FinnOS partition has the wrong size.")
        self._wipe(root)

    def _record(self, state):
        """Save what the last disk change created, before the next one."""
        parts = self._owned(state, self.layout())
        state["created"] = [{**p, "role": role} for role, p in parts.items()]
        self.store.save(state)
        return parts

    def _wipe(self, part):
        """Old data at the start or end could look like a file system to setup."""
        with open(f"/dev/r{part['id']}", "r+b", buffering=0) as device:
            for start, length in ((0, 64), (part["size"] // MIB - 16, 16)):
                device.seek(start * MIB)
                for _ in range(length):
                    device.write(bytes(MIB))
            os.fsync(device.fileno())

    def _write_files(self, state, disk, image, t2):
        layout = self.layout()
        parts = self._owned(state, layout)
        setup = parts["setup"]
        texts = {
            "loader/loader.conf": LOADER,
            "loader/entries/finnos-setup.conf": loader_entry(setup["uuid"], t2),
            f"{FOLDER}/finnos-setup.sh": SCRIPT.read_text("utf-8").replace("\r\n", "\n"),
            f"{FOLDER}/plan.conf": plan(disk, self._esp(layout)["uuid"], parts["root"]["uuid"], setup["uuid"],
                                        layout["partitions"]),
        }
        sums = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in texts.items()}
        with mounted(setup["id"], write=True) as folder:
            for source, name in IMAGE_FILES.items():
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                sums[name] = self._extract(image, source, folder / name)
            for name, text in texts.items():
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                with open(folder / name, "wb") as output:
                    output.write(text.encode())
                    output.flush()
                    os.fsync(output.fileno())
        if base.info(setup["id"]).get("MountPoint"):
            _command("/usr/sbin/diskutil", "unmount", setup["id"])
        # Mounted again, so this reads the disk and not the cache.
        with mounted(setup["id"]) as folder:
            for name, expected in sums.items():
                if digest(folder / name) != expected:
                    raise SetupError(f"{name} was not written correctly.")

    def _extract(self, image, source, target):
        sha = hashlib.sha256()
        tar = subprocess.Popen(["/usr/bin/tar", "-xOf", str(image), source], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
        size = 0
        with open(target, "wb") as output:
            for block in iter(lambda: tar.stdout.read(4 * MIB), b""):
                sha.update(block)
                output.write(block)
                size += len(block)
            output.flush()
            os.fsync(output.fileno())
        tar.stdout.close()
        if tar.wait() or not size:
            raise SetupError(f"The FinnOS image has no {source}.")
        return sha.hexdigest()

    def _verify(self, state, disk):
        layout = self.layout()
        parts = self._owned(state, layout, exact=True)
        if not {"setup", "root"} <= set(parts):
            raise SetupError("The new partitions could not be found.")
        table = read_table(layout["disk"])
        check_table(table, layout)
        if table["disk"] != disk or table["partitions"][parts["root"]["uuid"]]["type"] != LINUX_GUID.lower():
            raise SetupError("The partition table changed unexpectedly.")

    # Ownership

    def _current(self, state, role, layout):
        if role == "store":
            wanted = state["store_uuid"]
        else:
            wanted = next((p["uuid"] for p in state["created"] if p["role"] == role), None)
        return next((p for p in layout["partitions"] if p["uuid"] == wanted), None)

    def _owned(self, state, layout, exact=False):
        """The partitions of this setup by role. Refuses anything it cannot account for."""
        changed = base.changed_partitions(state["before"], layout["partitions"], state["store_uuid"])
        if changed:
            raise SetupError("These partitions changed since setup started: " + ", ".join(changed) +
                             ". Nothing was removed.")
        known = {p["uuid"] for p in state["before"]}
        recorded = {p["uuid"]: p for p in state["created"]}
        original = next(p for p in state["before"] if p["uuid"] == state["store_uuid"])
        store = self._current(state, "store", layout)
        end = original["offset"] + original["size"] + GAP
        exact = exact or state["phase"] != "installing"
        owned = {}
        for part in layout["partitions"]:
            if part["uuid"] in known:
                continue
            kind = part["type"].lower()
            role = ("setup" if kind in BASIC else "root" if kind in LINUX_ROOT
                    else "spacer" if kind == "apple_boot" else None)
            old = recorded.get(part["uuid"])
            same = old and old["role"] == role and all(old[key] == part[key] for key in ("type", "offset", "size"))
            inside = store["offset"] + store["size"] <= part["offset"] and part["offset"] + part["size"] <= end
            # A partition without a record can only come from a step that was cut off.
            if role is None or role in owned or not inside or ((old or exact) and not same):
                raise SetupError(f"{part['name'] or part['id']} ({part['id']}) was not created by this setup. "
                                 "Nothing was removed.")
            owned[role] = part
        return owned

    # Undo and finish

    def undo(self, request):
        state = self._reopen("undo")
        layout = self.layout()
        self._owned(state, layout)
        outcome = self.result(state, layout)
        # A failed setup takes its own startup entry back.
        installed = False
        if not (outcome and outcome["status"] == "failed"):
            with mounted(self._esp(layout)["id"]) as folder:
                installed = (folder / "EFI/FinnOS").exists() or state["phase"] == "installed"
            if installed and not request.get("confirmed"):
                return {"event": "result", "ok": False, "changed": False, "unconfirmed": True,
                        "message": "FinnOS may be installed. Confirm the removal first."}
        # Kept for a second try, when the files that show it are gone.
        state["entry_left"] = installed or state.get("entry_left", False)
        self.store.save(state)
        self._remove_everything(state)
        self.store.clear()
        return {"event": "result", "ok": True, "changed": True, "entry_left": state["entry_left"]}

    def _reopen(self, action):
        self.store.open()
        self.events = base.Events(self.store.root, keep_log=True)
        state = self.store.load()
        if not state:
            raise SetupError(f"There is no setup to {action}.")
        return state

    def _remove_everything(self, state):
        layout = self.layout()
        owned = self._owned(state, layout)
        self._remove_boot_files(state, layout)
        for part in sorted(owned.values(), key=lambda p: -p["offset"]):
            self._remove(state, part)
        original = next(p for p in state["before"] if p["uuid"] == state["store_uuid"])
        store = self._current(state, "store", self.layout())
        if store["size"] < original["size"]:
            self._resize(store, original["size"])
        if base.fingerprint(self.layout()) != [[p["uuid"], p["type"], p["offset"], p["size"]] for p in state["before"]]:
            raise SetupError("FinnOS was removed, but the disk layout differs from before setup. "
                             "Check it in Disk Utility.")

    def _remove_boot_files(self, state, layout):
        # Setup checked that EFI/FinnOS did not exist before the first disk change.
        with mounted(self._esp(layout)["id"]) as folder:
            fallback = folder / "EFI/BOOT/BOOTX64.EFI"
            ours = bool(state.get("fallback")) and fallback.is_file() and digest(fallback) == state["fallback"]
            if not ours and not (folder / "EFI/FinnOS").exists():
                return
        with mounted(self._esp(layout)["id"], write=True) as folder:
            if ours:
                (folder / "EFI/BOOT/BOOTX64.EFI").unlink()
                with contextlib.suppress(OSError):
                    (folder / "EFI/BOOT").rmdir()
            if (folder / "EFI/FinnOS").exists():
                shutil.rmtree(folder / "EFI/FinnOS")

    def finish(self, request):
        """After FinnOS is installed: drop the setup partition and give its space back to macOS."""
        state = self._reopen("finish")
        layout = self.layout()
        owned = self._owned(state, layout)
        if state["phase"] == "staged":
            outcome = self.result(state, layout)
            if not (outcome and outcome["status"] == "success") and not request.get("confirmed"):
                raise SetupError("Setup has not reported that FinnOS is installed. Nothing was changed.")
        elif state["phase"] != "installed":
            raise SetupError("There is no finished setup to keep.")
        if "root" not in owned:
            raise SetupError("The FinnOS partition is missing. Nothing was changed.")
        self._add_fallback(state, layout)
        # Undo has to ask from here on, even if this stops halfway.
        state["phase"] = "installed"
        self.store.save(state)
        if "setup" in owned:
            self._remove(state, owned["setup"])
            state["created"] = [p for p in state["created"] if p["role"] != "setup"]
            self.store.save(state)
        layout = self.layout()
        store = self._current(state, "store", layout)
        root = self._current(state, "root", layout)
        room = root["offset"] - store["offset"] - store["size"]
        if room > 8 * MIB:
            self._resize(store, store["size"] + (room // MIB - 2) * MIB)
        self._owned(state, self.layout(), exact=True)
        state["finished"] = True
        self.store.save(state)
        return {"event": "result", "ok": True, "changed": True}

    keep = finish

    def _add_fallback(self, state, layout):
        """The Mac's startup screen lists only this path, not the firmware entry FinnOS has."""
        esp = self._esp(layout)["id"]
        with mounted(esp) as folder:
            source, target = folder / "EFI/FinnOS/grubx64.efi", folder / "EFI/BOOT/BOOTX64.EFI"
            if target.exists() or not source.is_file():
                return
            state["fallback"] = digest(source)
        self.store.save(state)
        with mounted(esp, write=True) as folder:
            target = folder / "EFI/BOOT/BOOTX64.EFI"
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(folder / "EFI/FinnOS/grubx64.efi", target)
            if digest(target) != state["fallback"]:
                target.unlink()
                raise SetupError("The FinnOS startup file could not be copied.")

    def _resize(self, store, size):
        container = next(c["ContainerReference"] for c in base.containers()
                         if store["id"] in [s["DeviceIdentifier"] for s in c.get("PhysicalStores", [])])
        self._run("/usr/sbin/diskutil", "apfs", "resizeContainer", container, f"{size}B")
