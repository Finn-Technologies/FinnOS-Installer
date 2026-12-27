"""Changes a partition through a device-mapper snapshot, and later copies the changes to it.

The kernel keeps every change in a store. Merging copies them to the partition and can continue after a power cut at
any point, because it only drops a change from the store once the copy is on the drive.
"""

from __future__ import annotations

import contextlib
import os
import struct
import time
from bisect import bisect_right
from collections.abc import Callable, Iterator

from ..model import SetupError
from .tools import run

CHUNK = 16384
SECTORS = CHUNK // 512
PER_AREA = CHUNK // 16
MAGIC = 0x70416E53
STORE, VIEW, MERGE, CHECK = "finnos-store", "finnos-view", "finnos-merge", "finnos-check"

Extents = list[tuple[int, int]]


def _remove(name: str) -> None:
    # udev looks at new devices for a moment.
    for _ in range(50):
        with contextlib.suppress(SetupError):
            run("dmsetup", "remove", name)
            return
        time.sleep(0.2)
    run("dmsetup", "remove", name)


@contextlib.contextmanager
def mapped(name: str, table: str) -> Iterator[str]:
    run("dmsetup", "create", name, text=table)
    try:
        yield f"/dev/mapper/{name}"
    finally:
        _remove(name)


def clean_up() -> None:
    """Removes devices a stopped run left. Their data stays where it is."""
    for name in (CHECK, MERGE, VIEW, STORE):
        with contextlib.suppress(SetupError):
            run("dmsetup", "remove", name)


def store(device: str, extents: Extents):
    """The reserved file as one device, straight from its place on the partition."""
    table, position = "", 0
    for start, size in extents:
        if start % CHUNK or size % CHUNK or not size:
            raise SetupError("The space reserved for the shrink is not aligned.")
        table += f"{position // 512} {size // 512} linear {device} {start // 512}\n"
        position += size
    return mapped(STORE, table)


def sectors(device: str) -> int:
    return int(run("blockdev", "--getsz", device))


def flush(device: str) -> None:
    file = os.open(device, os.O_RDWR)
    try:
        os.fsync(file)
    finally:
        os.close(file)


def view(device: str, store_device: str):
    """The partition as it will be. Everything written here goes to the store."""
    with open(store_device, "r+b", buffering=0) as file:
        # An empty header makes the kernel start a new store.
        file.write(bytes(4 * CHUNK))
        os.fsync(file.fileno())
    return mapped(VIEW, f"0 {sectors(device)} snapshot {device} {store_device} P {SECTORS}\n")


def _status(name: str) -> tuple[int, int, int]:
    """(sectors in use, sectors of the store, sectors of its own tables)"""
    words = run("dmsetup", "status", name).split()
    if len(words) != 5 or "/" not in words[3]:
        # "Invalid", "Overflow" or "Merge failed"
        raise SetupError(f"The space reserved for the shrink cannot be used ({' '.join(words[3:])}).")
    used, total = words[3].split("/")
    return int(used), int(total), int(words[4])


def check_room() -> None:
    used, total, _ = _status(VIEW)
    if used >= total:
        raise SetupError("The space reserved for the shrink is full.")


def changes(store_device: str) -> list[tuple[int, int]]:
    """(chunk on the partition, chunk in the store) of every change, in the order the kernel saved them."""
    found = []
    with open(store_device, "rb", buffering=0) as file:
        os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        magic, valid, version, chunk = struct.unpack("<IIII", file.read(CHUNK)[:16])
        if (magic, valid, version, chunk) != (MAGIC, 1, 1, SECTORS):
            raise SetupError("The changes for the shrink cannot be read.")
        area = 0
        while True:
            file.seek((1 + area * (PER_AREA + 1)) * CHUNK)
            for old, new in struct.iter_unpack("<QQ", file.read(CHUNK)):
                if not new:
                    return found
                found.append((old, new))
            area += 1


def check_changes(store_device: str, extents: Extents, size: int) -> int:
    """Makes sure that merging cannot write into its own store or past the partition. Returns the bytes to copy."""
    found = changes(store_device)
    places = sorted((start // CHUNK, (start + length) // CHUNK) for start, length in extents)
    starts = [start for start, _ in places]
    for old, _ in found:
        index = bisect_right(starts, old) - 1
        if (index >= 0 and old < places[index][1]) or old * CHUNK >= size:
            raise SetupError("The shrink would overwrite its own data, so nothing was changed.")
    if not any(old == 0 for old, _ in found) or len({old for old, _ in found}) != len(found):
        raise SetupError("The changes for the shrink are not complete.")
    return len(found) * CHUNK


def merge(device: str, store_device: str, progress: Callable[[float], None]) -> None:
    first = 0
    with mapped(MERGE, f"0 {sectors(device)} snapshot-merge {device} {store_device} P {SECTORS}\n") as merging:
        while True:
            used, _, tables = _status(MERGE)
            first = first or used - tables
            if used == tables:
                break
            progress(1 - (used - tables) / first)
            time.sleep(0.5)
        flush(merging)
    if changes(store_device):
        raise SetupError("The shrink was not copied completely.")
    flush(device)


@contextlib.contextmanager
def with_block(device: str, block: bytes, path: str) -> Iterator[str]:
    """The partition with another first block, to look at it before that block is really written."""
    with open(path, "wb") as file:
        file.write(block)
    loop = run("losetup", "--find", "--show", "--read-only", path).strip()
    try:
        size, own = sectors(device), len(block) // 512
        table = f"0 {own} linear {loop} 0\n{own} {size - own} linear {device} {own}\n"
        with mapped(CHECK, table) as checked:
            yield checked
    finally:
        run("losetup", "--detach", loop)
        os.unlink(path)
