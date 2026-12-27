"""Finds out what this PC is and where FinnOS could go. It only reads."""

from __future__ import annotations

import os
import platform
import re
from dataclasses import dataclass
from pathlib import Path

from .. import release
from ..content import size as text_size
from ..model import (
    GIB,
    MIB,
    MINIMUM_FINNOS,
    SETUP_SIZE,
    SYSTEM_RESERVE,
    Check,
    Limits,
    Part,
    PartKind,
    Report,
    SetupError,
    Source,
    limits_for,
)
from . import disk as disks
from . import filesystems, firmware
from .disk import Disk, Partition
from .tools import mount_points, mounted, mounts, run

# The live system keeps its 1.6 GB image in memory while it installs.
MINIMUM_MEMORY = 3584 * MIB
LIVE_MEMORY = 1700 * MIB
MINIMUM_ESP_SPACE = 10 * MIB
# The system that shrinks ext4 starts from the boot partition, see recovery.py.
SHRINK_ESP_SPACE = 45 * MIB + MINIMUM_ESP_SPACE
# The download and the copy setup checks can both be on the drive that shrinks, and other programs keep writing.
PENDING = 2 * release.SIZE + GIB

SMALL_TYPES = {
    disks.EFI_SYSTEM,
    "e3c9e316-0b5c-4db8-817d-f92df00215ae",  # Microsoft reserved
    "de94bba4-06d1-4d40-a16a-bfd50179d6ac",  # Windows recovery
    "21686148-6449-6e6f-744e-656564454649",  # BIOS boot
    "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f",  # Linux swap
    "bc13c2ff-59e6-4262-a352-b275fd6f7172",  # Linux extended boot
}
ENCRYPTED = {"crypto_LUKS": "LUKS", "BitLocker": "BitLocker"}
MANAGED = {"LVM2_member": "LVM", "LVM1_member": "LVM", "bcache": "bcache", "zfs_member": "ZFS", "VMFS_volume_member": "VMware"}


class Unsupported(SetupError):
    """A layout this app does not work with. `encrypted` puts the message in the row about encryption."""

    def __init__(self, message: str, encrypted: bool = False):
        super().__init__(message)
        self.encrypted = encrypted


@dataclass(frozen=True)
class Content:
    kind: str
    label: str
    uuid: str


@dataclass(frozen=True)
class Machine:
    """What the engine needs to know about the running system. Tests point it at a disk image."""

    system: str
    root: str = "/"
    allow_loop: bool = False


@dataclass(frozen=True)
class Found:
    disk: Disk
    system: Partition
    contents: dict[str, Content]
    root: str

    @property
    def kind(self) -> str:
        return self.contents[self.system.id].kind


def content(device: str) -> Content:
    text = run("blkid", "-p", "-o", "export", device, allowed=(0, 2, 8))
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return Content(values.get("TYPE", ""), values.get("LABEL", ""), values.get("UUID", ""))


def is_unclear(device: str) -> bool:
    """If blkid finds several signatures, which it reports with code 8."""
    try:
        run("blkid", "-p", device, allowed=(0, 2))
    except SetupError:
        return True
    return False


def root_device(machine: Machine) -> str:
    source = next((source for _, _, point, source, _ in reversed(list(mounts())) if point == machine.root), "")
    device = os.path.realpath(source) if source.startswith("/dev/") else ""
    if not device or not os.path.exists(device):
        raise Unsupported(
            f"This app does not know the way {machine.system} is stored here. It cannot run from a live or image-based system."
        )
    return device


def locate(machine: Machine) -> Found:
    """The partition the running system is on, and its disk. Anything between the two is refused."""
    device = root_device(machine)
    name = os.path.basename(device)
    block = Path("/sys/class/block", name)
    if (block / "dm").is_dir():
        kind = (block / "dm/uuid").read_text()
        if kind.startswith("CRYPT-"):
            raise Unsupported(f"{machine.system} is encrypted, which this app does not support yet.", encrypted=True)
        if kind.startswith("LVM-"):
            raise Unsupported(f"{machine.system} uses LVM, which this app does not support. FinnOS needs plain GPT partitions.")
        raise Unsupported("FinnOS needs plain GPT partitions. RAID and mapped drives are not supported.")
    if not (block / "partition").exists():
        raise Unsupported("FinnOS needs plain GPT partitions. RAID and drives without partitions are not supported.")
    path = "/dev/" + block.resolve().parent.name
    kind = run("lsblk", "-dnro", "TYPE", path).strip()
    if kind != "disk" and not (machine.allow_loop and kind == "loop"):
        raise Unsupported("FinnOS needs plain GPT partitions. RAID and mapped drives are not supported.")

    whole = run("blkid", "-p", "-o", "export", path, allowed=(0, 2, 8))
    if "PTTYPE=gpt" not in whole or "\nTYPE=" in whole:
        raise Unsupported(f"FinnOS needs a GPT disk. {disk_name(path)} uses something else.")
    if not disks.is_plain_gpt(path):
        raise Unsupported("This disk has a hybrid partition table, which this app does not change.")
    disk = disks.read(path)
    if not disks.kernel_agrees(disk):
        raise Unsupported("The partitions of this disk changed and the system still uses the old ones. Restart, then try again.")

    contents = {}
    for part in disk.partitions:
        device_now = disk.device(part)
        contents[part.id] = found = content(device_now)
        if found.kind in ENCRYPTED:
            raise Unsupported(
                f"A partition on this disk is encrypted with {ENCRYPTED[found.kind]}, which this app does not support yet.",
                encrypted=True,
            )
        if found.kind in MANAGED or found.kind.endswith("_raid_member"):
            raise Unsupported(
                f"A partition on this disk belongs to {MANAGED.get(found.kind, 'a RAID')}, which this app does not support."
            )
        if not found.kind and is_unclear(device_now):
            raise Unsupported(f"The contents of partition {part.number} on this disk are unclear, so nothing is changed.")
    system = next(part for part in disk.partitions if part.number == int((block / "partition").read_text()))
    return Found(disk, system, contents, machine.root)


def find_esp(disk: Disk) -> Partition:
    found = [part for part in disk.partitions if part.type == disks.EFI_SYSTEM]
    if len(found) > 1:
        # The firmware knows which one it started this system from.
        startup = firmware.read()
        used = {entry.partition for entry in startup.entries if entry.number == startup.current.upper()}
        found = [part for part in found if part.id in used]
    if len(found) != 1:
        raise SetupError("FinnOS needs one boot partition on the disk of the running system, and it has to be clear which.")
    return found[0]


def esp_problem(disk: Disk, esp: Partition, contents: dict[str, Content]) -> str:
    if contents[esp.id].kind != "vfat":
        return "The boot partition does not use the FAT file system."
    with mounted(disk.device(esp)) as root:
        efi = folder(root, "EFI")
        if efi and folder(efi, "FinnOS"):
            return "FinnOS is already installed on this PC."
        if not efi or not any(file.suffix.lower() == ".efi" for file in efi.rglob("*")):
            return "The boot partition has no startup files, so this PC starts in a way this app does not know."
        space = os.statvfs(root)
        if space.f_bavail * space.f_frsize < MINIMUM_ESP_SPACE:
            return "The boot partition is full. It needs 10 MB of free space."
        used = sum(file.stat().st_size for file in root.rglob("*") if file.is_file())
    # Setup keeps a copy of these files in memory while it runs.
    if memory() < LIVE_MEMORY + used * 5 // 4 + 768 * MIB:
        return f"The boot partition holds {text_size(used)} of files. This PC does not have enough memory to back them up."
    return ""


def folder(parent: Path, name: str) -> Path | None:
    """FAT ignores case, but the way Linux mounts it does not always."""
    return next((entry for entry in parent.iterdir() if entry.name.lower() == name.lower() and entry.is_dir()), None)


def memory() -> int:
    with open("/proc/meminfo", encoding="ascii") as file:
        return int(re.search(r"^MemTotal:\s*(\d+) kB", file.read(), re.MULTILINE).group(1)) * 1024


def power() -> tuple[bool, str]:
    supplies = []
    for supply in Path("/sys/class/power_supply").glob("*"):
        try:
            kind = (supply / "type").read_text().strip()
            # Mice and headsets report their own batteries.
            if (supply / "scope").exists() and (supply / "scope").read_text().strip() == "Device":
                continue
            online = (supply / "online").read_text().strip() if (supply / "online").exists() else ""
        except OSError:
            continue
        supplies.append((kind, online))
    if any(kind != "Battery" and online not in ("", "0") for kind, online in supplies):
        return True, "Plugged in"
    if not any(kind == "Battery" for kind, _ in supplies):
        return True, "No battery found"
    return False, ""


def disk_name(path: str) -> str:
    device = Path("/sys/class/block", os.path.basename(path), "device")
    try:
        model = (device / "model").read_text().strip()
    except OSError:
        model = ""
    return model or f"Disk {os.path.basename(path)}"


def check(machine: Machine, pending: int = PENDING) -> tuple[Report, Found | None]:
    system = machine.system
    checks: list[Check] = []

    def add(key: str, title: str, passed: bool, good: str, bad: str, help: bool = False) -> None:
        checks.append(Check(key, title, good if passed else bad, passed, help))

    x64 = platform.machine() == "x86_64"
    add("processor", "Processor", x64, "64-bit Intel or AMD", "FinnOS needs a 64-bit Intel or AMD processor.")
    installed = memory()
    enough = installed >= MINIMUM_MEMORY
    add("memory", "Memory", enough, text_size(installed), "Installing FinnOS needs at least 4 GB of memory.")
    uefi = firmware.is_uefi()
    add("startup", "Startup mode", uefi, "UEFI", f"This PC starts {system} in legacy BIOS mode. FinnOS needs UEFI.")
    if uefi:
        add(
            "security",
            "Secure Boot",
            not firmware.is_secure_boot_on(),
            "Off",
            "FinnOS is not signed for Secure Boot yet. Turn Secure Boot off in the firmware settings.",
            True,
        )
    plugged, detail = power()
    add("power", "Power", plugged, detail, f"{system} does not report that this PC is plugged in. Plug it in before you continue.")

    try:
        found = locate(machine)
    except Unsupported as error:
        if error.encrypted:
            add("encryption", "Drive encryption", False, "", str(error))
        else:
            add("disk", "Disk layout", False, "", str(error))
        return Report(system, checks), None
    disk = found.disk
    name = disk_name(disk.path)
    add("encryption", "Drive encryption", True, "Off", "")
    bad = filesystems.errors(found.kind, found.contents[found.system.id].uuid, disk.device(found.system))
    if bad is not None:
        text = f"{system} reported errors on this drive. Check the drive and back up your files before you change it."
        add("system", f"{system} drive", not bad, "No errors reported", text)
    add("disk", "Disk layout", True, name, "")
    try:
        problem = esp_problem(disk, find_esp(disk), found.contents) if uefi else "FinnOS needs a PC that starts with UEFI."
    except SetupError as error:
        problem = str(error)
    add("boot", "Boot partition", not problem, "Ready", problem)
    sources = find_sources(found, system, pending)
    return (
        Report(system, checks, name, disk.size, parts(found, system), sources, advice(found, system, sources)),
        found,
    )


def file_system(found: Found) -> filesystems.Btrfs | filesystems.Ext4 | None:
    if found.kind == "btrfs":
        return filesystems.Btrfs(found.root)
    return filesystems.Ext4(found.disk.device(found.system)) if found.kind == "ext4" else None


def esp_space(disk: Disk) -> int:
    with mounted(disk.device(find_esp(disk))) as root:
        space = os.statvfs(root)
        return space.f_bavail * space.f_frsize


def _offline_problem(found: Found, system: str) -> str:
    try:
        free = esp_space(found.disk)
    except SetupError as error:
        return str(error)
    if free >= SHRINK_ESP_SPACE:
        return ""
    return (
        f"Making {system} smaller needs {text_size(SHRINK_ESP_SPACE)} of free space on the boot partition, "
        f"and only {text_size(free)} is free."
    )


def find_sources(found: Found, system: str, pending: int) -> list[Source]:
    disk = found.disk
    problem = filesystems.reason(found.kind, system)
    shrinker = file_system(found)
    if shrinker:
        problem = shrinker.problem(system) or ("" if shrinker.online else _offline_problem(found, system))
    if problem:
        shrink = Source(found.system.id, True, Limits(MINIMUM_FINNOS, 0, 0), problem=problem)
    else:
        extra = disks.space_after(disk, found.system)
        if shrinker.online:
            free = shrinker.free
            room = max(0, free - SYSTEM_RESERVE - pending)
        else:
            space = os.statvfs(found.root)
            free = space.f_bavail * space.f_frsize
            room = shrinker.releases(pending, SYSTEM_RESERVE)
        limits = limits_for(room + extra)
        shrink = Source(found.system.id, True, limits, free, shrinker.name, extra=extra, offline=not shrinker.online)
        if not limits.possible:
            shrink = Source(
                found.system.id,
                True,
                limits,
                free,
                shrinker.name,
                f"FinnOS needs {text_size(MINIMUM_FINNOS)}. {system} can only release {text_size(limits.maximum)}. "
                "Free up space, then try again.",
                extra,
                not shrinker.online,
            )
    return [shrink, *(Source(f"free-{area.offset}", False, limits_for(area.size)) for area in disk.areas if area.size >= GIB)]


def advice(found: Found, system: str, sources: list[Source]) -> str:
    need = text_size(MINIMUM_FINNOS + SETUP_SIZE + GIB)
    # Only a source without room names its file system and has a problem.
    if sources[0].filesystem:
        return f"Free up space on {system}, then check again. Or leave at least {need} of this disk unallocated for FinnOS."
    if found.kind.startswith("ext"):
        return (
            f"Start this PC from another system, such as a live image of {system}, and use GParted to shrink the {system} "
            f"partition. Leave at least {need} unallocated, start this app again and FinnOS can use that space."
        )
    return (
        f"FinnOS can use unallocated space on this disk. Delete or shrink a partition you do not need with a disk tool, "
        f"leave at least {need} unallocated, then check again."
    )


def _linux_name(device: str) -> str:
    """The name of a system on an ext file system that is not mounted. Reading it this way changes nothing."""
    text = run("debugfs", "-R", "cat /usr/lib/os-release", device, allowed=(0, 1))
    match = re.search(r"^NAME=\"?([^\"\n]+)\"?$", text, re.MULTILINE)
    return match.group(1).removesuffix(" GNU/Linux").removesuffix(" Linux") if match else ""


def parts(found: Found, system: str) -> list[Part]:
    disk = found.disk
    windows = ""
    ntfs = [part for part in disk.partitions if found.contents[part.id].kind == "ntfs" and part.type == disks.BASIC_DATA]
    if ntfs and has_windows(found):
        windows = max(ntfs, key=lambda part: part.size).id

    result: list[tuple[int, Part]] = []
    for part in disk.partitions:
        inside = found.contents[part.id]
        device = disk.device(part)
        if part == found.system:
            item = Part(part.id, system, part.size, PartKind.SYSTEM, "system")
        elif part.id == windows:
            item = Part(part.id, "Windows", part.size, PartKind.OTHER_SYSTEM, "other")
        elif part.type == disks.APFS:
            item = Part(part.id, "macOS", part.size, PartKind.OTHER_SYSTEM, "other")
        elif part.type in SMALL_TYPES or part.size < 2 * GIB:
            item = Part(part.id, "System partition", part.size, PartKind.SMALL)
        elif points := mount_points(device):
            item = Part(part.id, min(points, key=len), part.size, PartKind.DATA, "disk")
        elif inside.kind.startswith("ext") and (name := _linux_name(device)):
            item = Part(part.id, name, part.size, PartKind.OTHER_SYSTEM, "other")
        else:
            item = Part(part.id, inside.label or f"Partition {part.number}", part.size, PartKind.DATA, "disk")
        result.append((part.offset, item))
    for area in disk.areas:
        result.append((area.offset, Part(f"free-{area.offset}", "Unallocated", area.size, PartKind.FREE)))
    return [item for _, item in sorted(result, key=lambda entry: entry[0])]


def has_windows(found: Found) -> bool:
    for part in found.disk.partitions:
        if part.type == disks.EFI_SYSTEM and found.contents[part.id].kind == "vfat":
            with mounted(found.disk.device(part)) as root:
                efi = folder(root, "EFI")
                microsoft = efi and folder(efi, "Microsoft")
                boot = microsoft and folder(microsoft, "Boot")
                if boot and any(file.name.lower() == "bootmgfw.efi" for file in boot.iterdir()):
                    return True
    return False
