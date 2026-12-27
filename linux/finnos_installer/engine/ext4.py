"""Reads ext4 structures, and keeps Linux and e2fsck away from a file system that is only partly written."""

from __future__ import annotations

import fcntl
import os
import re
import struct
from dataclasses import dataclass

from ..model import SetupError
from .tools import run

SUPERBLOCK = 1024
MAGIC = 0xEF53
RECOVER = 0x4
EXTENTS = 0x40
METADATA_CSUM = 0x400
# No program knows this feature, so the kernel, e2fsck, resize2fs and GRUB refuse the file system without writing.
LOCK = 1 << 31

# What resize2fs 1.47.4 shrinks, and mkfs.ext4 has made by default over the years. Anything else is refused.
COMPAT = 0x4 | 0x8 | 0x10 | 0x20 | 0x1000
INCOMPAT = 0x2 | EXTENTS | 0x80 | 0x200 | 0x2000 | 0x4000
RO_COMPAT = 0x1 | 0x2 | 0x8 | 0x10 | 0x20 | 0x40 | METADATA_CSUM | 0x2000

FIEMAP = 0xC020660B


def crc32c(data: bytes, value: int = 0xFFFFFFFF) -> int:
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = value >> 1 ^ (0x82F63B78 if value & 1 else 0)
    return value


@dataclass(frozen=True)
class Superblock:
    raw: bytes

    def _number(self, place: int, kind: str = "<I") -> int:
        return struct.unpack_from(kind, self.raw, place)[0]

    @property
    def is_ext(self) -> bool:
        return self._number(0x38, "<H") == MAGIC

    @property
    def block_size(self) -> int:
        return 1024 << self._number(0x18)

    @property
    def blocks(self) -> int:
        return self._number(0x4) | (self._number(0x150) << 32 if self._number(0x60) & 0x80 else 0)

    @property
    def size(self) -> int:
        return self.blocks * self.block_size

    @property
    def inodes_in_use(self) -> int:
        return self._number(0x0) - self._number(0x10)

    @property
    def locked(self) -> bool:
        """Also true if a power cut left half of the lock or of the unlock. Nothing can mount that either."""
        return bool(self._number(0x60) & LOCK) or (not self.is_intact and self._flipped().is_intact)

    @property
    def was_unmounted(self) -> bool:
        return self._number(0x3A, "<H") & 3 == 1 and not self._number(0x60) & RECOVER and not self._number(0x64) & 0x10000

    @property
    def is_known(self) -> bool:
        return (
            self.is_ext
            and bool(self._number(0x60) & EXTENTS)
            and not self._number(0x5C) & ~COMPAT
            and not self._number(0x60) & ~(INCOMPAT | RECOVER)
            and not self._number(0x64) & ~(RO_COMPAT | 0x10000)
        )

    @property
    def is_intact(self) -> bool:
        return not self._number(0x64) & METADATA_CSUM or self._number(0x3FC) == crc32c(self.raw[:0x3FC])

    def _flipped(self) -> Superblock:
        """With the other lock flag and the same checksum. They are in different sectors, so a power cut can separate them."""
        raw = bytearray(self.raw)
        struct.pack_into("<I", raw, 0x60, self._number(0x60) ^ LOCK)
        return Superblock(bytes(raw))

    def with_lock(self, locked: bool) -> Superblock:
        if not self.is_intact and not self._flipped().is_intact:
            raise SetupError("The ext4 file system has errors. Repair it first.")
        raw = bytearray(self.raw)
        features = self._number(0x60)
        struct.pack_into("<I", raw, 0x60, features | LOCK if locked else features & ~LOCK)
        if self._number(0x64) & METADATA_CSUM:
            struct.pack_into("<I", raw, 0x3FC, crc32c(bytes(raw[:0x3FC])))
        return Superblock(bytes(raw))


def read(device: str) -> Superblock:
    with open(device, "rb", buffering=0) as file:
        # What is on the drive, not what an earlier reader left in memory.
        os.posix_fadvise(file.fileno(), 0, 4096, os.POSIX_FADV_DONTNEED)
        file.seek(SUPERBLOCK)
        found = Superblock(file.read(1024))
    if not found.is_ext:
        raise SetupError("The ext4 file system was not found.")
    return found


def write(device: str, superblock: Superblock) -> None:
    file = os.open(device, os.O_RDWR)
    try:
        os.pwrite(file, superblock.raw, SUPERBLOCK)
        os.fsync(file)
    finally:
        os.close(file)
    if read(device) != superblock:
        raise SetupError("The drive did not keep what setup wrote.")


def is_clean(device: str) -> bool:
    try:
        run("e2fsck", "-f", "-n", device)
    except SetupError:
        return False
    return True


def extents(file: int) -> list[tuple[int, int]]:
    """(first byte on the partition, bytes) of each piece of a file, in file order. Neighbours are joined."""
    found: list[tuple[int, int]] = []
    start = 0
    while True:
        count = 512
        request = bytearray(struct.pack("<QQIIII", start, 2**64 - 1 - start, 1, 0, count, 0) + bytes(56 * count))
        fcntl.ioctl(file, FIEMAP, request)
        mapped = struct.unpack_from("<I", request, 20)[0]
        if not mapped:
            return found
        for index in range(mapped):
            logical, physical, length, _, _, flags = struct.unpack_from("<QQQQQI", request, 32 + 56 * index)
            # Unknown place, delayed, encoded, encrypted, not aligned, inline, tail or shared.
            if flags & 0x27FE & ~0x800:
                raise SetupError("The place of a file on the drive could not be read.")
            if found and sum(found[-1]) == physical:
                found[-1] = (found[-1][0], found[-1][1] + length)
            else:
                found.append((physical, length))
            start = logical + length
            if flags & 1:
                return found


@dataclass(frozen=True)
class Usage:
    """Which blocks are free, from the block bitmaps."""

    blocks: int
    block_size: int
    groups: int
    free: tuple[tuple[int, int], ...]
    """(first block, blocks) in disk order"""

    def free_before(self, size: int) -> int:
        end = size // self.block_size
        return sum(min(first + count, end) - first for first, count in self.free if first < end) * self.block_size

    def used_after(self, size: int) -> int:
        """What has to move out of the way when the file system gets this size."""
        first = size // self.block_size
        total = (self.blocks - first) * self.block_size
        return total - (sum(count for _, count in self.free) * self.block_size - self.free_before(size))


def usage(device: str) -> Usage:
    superblock = read(device)
    text = run("dumpe2fs", device)
    free = []
    for line in re.findall(r"^  Free blocks: (.*)$", text, re.MULTILINE):
        for first, last in re.findall(r"(\d+)(?:-(\d+))?", line):
            free.append((int(first), int(last or first) - int(first) + 1))
    groups = len(re.findall(r"^Group \d+: ", text, re.MULTILINE))
    if not groups:
        raise SetupError("The free space of the ext4 file system could not be read.")
    return Usage(superblock.blocks, superblock.block_size, groups, tuple(free))


def minimum(device: str) -> int:
    """The smallest size resize2fs accepts, in bytes."""
    match = re.search(r"minimum size of the filesystem: (\d+)", run("resize2fs", "-P", device))
    if not match:
        raise SetupError("The smallest size of the ext4 file system could not be read.")
    return int(match.group(1)) * read(device).block_size
