"""Reads the partition table and changes it one entry at a time.

Every change starts by reading the table again and comparing it with what the caller expects, and ends by reading it
back. An entry keeps its number for good, because boot loaders of other systems can depend on it.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import struct
import time
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path

from ..model import MIB, SetupError
from .tools import mount_points, run, settle

LINUX = "0fc63daf-8483-4772-8e79-3d69d8477de4"
BASIC_DATA = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
EFI_SYSTEM = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
APFS = "7c3457ef-0000-11aa-aa11-00306543ecac"

CHANGED = "The disk was changed by another program while FinnOS was prepared."


def align_up(value: int) -> int:
    return -(-value // MIB) * MIB


def align_down(value: int) -> int:
    return value // MIB * MIB


@dataclass(frozen=True)
class Partition:
    id: str
    type: str
    number: int
    offset: int
    size: int

    @property
    def end(self) -> int:
        return self.offset + self.size


@dataclass(frozen=True)
class Area:
    """Unallocated space, without the parts of a MiB at its ends."""

    offset: int
    size: int

    @property
    def end(self) -> int:
        return self.offset + self.size


@dataclass(frozen=True)
class Disk:
    path: str
    id: str
    size: int
    sector: int
    first: int
    last: int
    """The first byte partitions cannot use any more."""
    partitions: tuple[Partition, ...]

    def find(self, id: str) -> Partition | None:
        return next((part for part in self.partitions if part.id == id), None)

    def device(self, part: Partition) -> str:
        return f"{self.path}{'p' if self.path[-1].isdigit() else ''}{part.number}"

    @property
    def areas(self) -> list[Area]:
        found = []
        start = self.first
        for part in [*self.partitions, None]:
            end = part.offset if part else self.last
            low, high = align_up(start), align_down(end)
            if high > low:
                found.append(Area(low, high - low))
            if part:
                start = part.end
        return found

    @property
    def free_numbers(self) -> list[int]:
        """Unused numbers, lowest first. sfdisk gives a new partition the lowest one, whatever it is asked for."""
        used = {part.number for part in self.partitions}
        free = [number for number in range(1, 129) if number not in used]
        if len(free) < 2:
            raise SetupError("The partition table of this disk is full.")
        return free


def read(path: str) -> Disk:
    try:
        table = json.loads(run("sfdisk", "--json", path))["partitiontable"]
    except json.JSONDecodeError:
        raise SetupError("The partition table of this disk could not be read.") from None
    if table["label"] != "gpt":
        raise SetupError("This disk does not use GPT.")
    sector = table.get("sectorsize") or int(run("blockdev", "--getss", path))
    partitions = []
    for entry in table.get("partitions", []):
        number = entry["node"].removeprefix(path)
        partitions.append(
            Partition(
                entry["uuid"].lower(),
                entry["type"].lower(),
                int(number.removeprefix("p")),
                entry["start"] * sector,
                entry["size"] * sector,
            )
        )
    partitions.sort(key=lambda part: part.offset)
    if any(before.end > after.offset for before, after in pairwise(partitions)):
        raise SetupError("Partitions on this disk overlap.")
    if len({part.id for part in partitions}) != len(partitions):
        raise SetupError("Two partitions on this disk have the same identifier.")
    return Disk(
        path,
        table["id"].lower(),
        int(run("blockdev", "--getsize64", path)),
        sector,
        table["firstlba"] * sector,
        (table["lastlba"] + 1) * sector,
        tuple(partitions),
    )


def find(id: str) -> Disk:
    """The disk with this identifier. A clone of it that is connected too makes the answer unclear."""
    # Read from each disk, because lsblk repeats what udev noted earlier, or nothing without udev.
    # An empty drive, such as a card reader, makes blkid fail with code 2.
    paths = [
        path
        for path in run("lsblk", "-dnrpo", "PATH").split()
        if run("blkid", "-p", "-s", "PTUUID", "-o", "value", path, allowed=(0, 2, 8)).strip().lower() == id
    ]
    if len(paths) != 1:
        raise SetupError("The disk with FinnOS was not found." if not paths else "Two connected disks have the same identifier.")
    disk = read(paths[0])
    if disk.id != id:
        raise SetupError(CHANGED)
    return disk


def kernel_agrees(disk: Disk) -> bool:
    """The kernel can still use an older table if a program changed it while partitions were in use."""
    folder = Path("/sys/class/block", os.path.basename(disk.path))
    seen = set()
    for file in folder.glob("*/partition"):
        start, size = (int((file.parent / name).read_text()) * 512 for name in ("start", "size"))
        seen.add((int(file.read_text()), start, size))
    return seen == {(part.number, part.offset, part.size) for part in disk.partitions}


def is_plain_gpt(path: str) -> bool:
    """False for a hybrid MBR, which lists the partitions a second time for older systems."""
    with open(path, "rb") as file:
        sector = file.read(512)
    entries = [sector[offset : offset + 16] for offset in range(446, 510, 16)]
    return sector[510:] == b"\x55\xaa" and [entry[4] for entry in entries if any(entry)] == [0xEE]


def _tell_kernel(disk: Disk, *numbers: int) -> bool:
    # udev also does this after a change, so either of the two can come second and fail.
    for _ in range(20):
        settle()
        if kernel_agrees(disk):
            return True
        for number in numbers:
            # udev can also bring a deleted partition back from the older table. Only --delete removes it.
            action = "--update" if number in {part.number for part in disk.partitions} else "--delete"
            run("partx", action, "--nr", str(number), disk.path, allowed=(0, 1))
        time.sleep(0.2)
    return kernel_agrees(disk)


def _change(disk: Disk, wanted: Iterable[Partition], number: int, write: Callable[[], None]) -> Disk:
    if read(disk.path) != disk or not _tell_kernel(disk, number):
        raise SetupError(CHANGED)
    repair(disk)
    write()
    expected = replace(disk, partitions=tuple(sorted(wanted, key=lambda part: part.offset)))
    found = read(disk.path)
    if found != expected or not _tell_kernel(found, number):
        raise SetupError("The partition table is not what setup expected after a change.")
    return found


def _copies(file: int, disk: Disk) -> list[tuple[bytes, bytes] | None]:
    """(header, entries) of the primary and of the backup partition table, or None for a damaged one."""
    found = []
    for place in (1, disk.size // disk.sector - 1):
        header = os.pread(file, disk.sector, place * disk.sector)
        length, checksum = struct.unpack_from("<II", header, 12)
        own, _, first, _ = struct.unpack_from("<QQQQ", header, 24)
        start, count, size, entries_checksum = struct.unpack_from("<QIII", header, 72)
        plain = header[:16] + bytes(4) + header[20:length]
        good = header[:8] == b"EFI PART" and 92 <= length <= disk.sector and own == place and zlib.crc32(plain) == checksum
        # The primary entries end before the first sector that a partition can use.
        good = good and size == 128 and count * size <= (first - 2) * disk.sector
        entries = os.pread(file, count * size, start * disk.sector) if good else b""
        found.append((header[:length], entries) if good and zlib.crc32(entries) == entries_checksum else None)
    return found


def repair(disk: Disk) -> None:
    """Writes the primary partition table again if a power cut left only the backup.

    sfdisk writes the backup first. Without a good primary table, another power cut then could leave none.
    """
    file = os.open(disk.path, os.O_RDWR)
    try:
        os.posix_fadvise(file, 0, 0, os.POSIX_FADV_DONTNEED)
        primary, backup = _copies(file, disk)
        if primary:
            return
        if not backup:
            raise SetupError("The partition table of this disk is damaged.")
        header, entries = bytearray(backup[0]), backup[1]
        struct.pack_into("<QQ", header, 24, 1, disk.size // disk.sector - 1)
        struct.pack_into("<Q", header, 72, 2)
        struct.pack_into("<I", header, 16, 0)
        struct.pack_into("<I", header, 16, zlib.crc32(header))
        for data, place in ((entries, 2), (bytes(header).ljust(disk.sector, b"\0"), 1)):
            os.pwrite(file, data, place * disk.sector)
            os.fsync(file)
        os.posix_fadvise(file, 0, 0, os.POSIX_FADV_DONTNEED)
        if not _copies(file, disk)[0]:
            raise SetupError("The drive did not keep what setup wrote.")
    finally:
        os.close(file)
    if read(disk.path) != disk:
        raise SetupError(CHANGED)


def _sfdisk(disk: Disk, *options: str, text: str | None = None) -> None:
    flags = ("--no-reread", "--no-tell-kernel", "--lock=yes", "--wipe=never", "--wipe-partitions=never")
    run("sfdisk", "--quiet", *flags, *options, text=text)


def create(disk: Disk, part: Partition, name: str) -> Disk:
    if not any(area.offset <= part.offset and part.end <= area.end for area in disk.areas):
        raise SetupError(CHANGED)
    fields = (
        f'start={part.offset // disk.sector}, size={part.size // disk.sector}, type={part.type}, uuid={part.id}, name="{name}"\n'
    )

    def write() -> None:
        _sfdisk(disk, "-N", str(part.number), disk.path, text=fields)

    return _change(disk, [*disk.partitions, part], part.number, write)


def resize(disk: Disk, part: Partition, size: int) -> Disk:
    changed = replace(part, size=size)
    others = [other for other in disk.partitions if other != part]
    if any(other.offset < changed.end and changed.offset < other.end for other in others) or changed.end > disk.last:
        raise SetupError("Another partition is in the way.")

    def write() -> None:
        text = f"start={part.offset // disk.sector}, size={size // disk.sector}\n"
        _sfdisk(disk, "-N", str(part.number), disk.path, text=text)

    return _change(disk, [*others, changed], part.number, write)


def replace_table(disk: Disk, part: Partition, size: int, new: list[tuple[Partition, str]]) -> Disk:
    """Makes one partition smaller and adds others in a single write, so a power cut leaves the old or the new table."""
    end = part.offset + size
    others = [other for other in disk.partitions if other != part]
    if len(others) + 1 != len(disk.partitions) or not part.offset < end <= part.end or read(disk.path) != disk:
        raise SetupError(CHANGED)
    for index, (added, _) in enumerate(new):
        around = [*others, *[other for other, _ in new[:index]], replace(part, size=size)]
        taken = any(other.offset < added.end and added.offset < other.end for other in around)
        if taken or not disk.first <= added.offset < added.end <= disk.last or added.number in {o.number for o in around}:
            raise SetupError("Another partition is in the way.")
    lines = run("sfdisk", "--dump", disk.path).splitlines()
    kept = [line for line in lines if line.startswith("/") and not line.startswith(f"{disk.device(part)} :")]
    changed = [
        re.sub(r"size=\s*\d+", f"size={size // disk.sector}", line, count=1) if line.startswith(f"{disk.device(part)} :") else line
        for line in lines
    ]
    changed += [
        f"{disk.device(added)} : start={added.offset // disk.sector}, size={added.size // disk.sector}, "
        f'type={added.type}, uuid={added.id}, name="{name}"'
        for added, name in new
    ]
    repair(disk)
    _sfdisk(disk, disk.path, text="\n".join(changed) + "\n")
    found = read(disk.path)
    wanted = {*others, replace(part, size=size), *[added for added, _ in new]}
    after = run("sfdisk", "--dump", disk.path).splitlines()
    if set(found.partitions) != wanted or found.id != disk.id or not set(kept) <= set(after):
        raise SetupError("The partition table is not what setup expected after a change.")
    if not _tell_kernel(found, part.number, *[added.number for added, _ in new]):
        raise SetupError("The system did not take over the new partition table.")
    return found


def _forget(disk: Disk, number: int) -> None:
    # Desktop services look at new partitions for a moment.
    for _ in range(50):
        with contextlib.suppress(SetupError):
            run("partx", "--delete", "--nr", str(number), disk.path)
            return
        time.sleep(0.2)
    run("partx", "--delete", "--nr", str(number), disk.path)


def delete(disk: Disk, part: Partition) -> Disk:
    if points := mount_points(disk.device(part)):
        raise SetupError(f"A FinnOS partition is open in {points[0]}. Close it and unmount it, then try again.")

    def write() -> None:
        # The kernel refuses to forget a partition that is in use, so it goes first.
        _forget(disk, part.number)
        _sfdisk(disk, "--delete", disk.path, str(part.number))

    return _change(disk, [other for other in disk.partitions if other != part], part.number, write)


@dataclass(frozen=True)
class Layout:
    """Where the new partitions go: setup first, then FinnOS up to the end of the space it comes from."""

    system_size: int
    setup_offset: int
    root_offset: int
    root_size: int


def plan(system: Partition, region_end: int, size: int, setup_size: int, lowest: int) -> Layout:
    """`lowest` is the first byte that can be used. Only a file system that shrinks makes it lie inside `system`."""
    root_offset = align_down(region_end) - size
    setup_offset = root_offset - setup_size
    if setup_offset < lowest:
        raise SetupError("The chosen space is too small.")
    system_size = system.size
    if system.offset < setup_offset < system.end:
        system_size = align_down(setup_offset - system.offset)
    return Layout(system_size, setup_offset, root_offset, size)


def space_after(disk: Disk, part: Partition) -> int:
    """Unallocated space between a partition and the end of the disk, if nothing else is there.

    FinnOS grows into more than 64 MiB behind it on its first start, so such space has to be part of the plan.
    """
    if disk.partitions[-1] != part or disk.last - part.end <= 64 * MIB:
        return 0
    return align_down(disk.last) - part.end
