"""What each file system allows while the system on it runs.

Btrfs shrinks while its system runs. ext4 only shrinks during the restart, see shrink.py.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..model import GIB, MIB, SetupError
from . import ext4, shrink
from .tools import run


class Btrfs:
    name = "Btrfs"
    online = True

    def __init__(self, mount_point: str):
        self.mount_point = mount_point

    def _device(self) -> tuple[str, int]:
        """The number of its only device, and the bytes the file system uses of it."""
        text = run("btrfs", "filesystem", "show", "--raw", self.mount_point)
        devices = re.findall(r"^\s*devid\s+(\d+)\s+size\s+(\d+)\s", text, re.MULTILINE)
        if "missing" in text or len(devices) != 1 or not re.search(r"Total devices 1\b", text):
            raise SetupError("This Btrfs file system uses more than one drive.")
        return devices[0][0], int(devices[0][1])

    def problem(self, system: str) -> str:
        try:
            self._device()
        except SetupError:
            return f"The Btrfs file system of {system} uses more than one drive, so it cannot shrink safely."
        return ""

    @property
    def free(self) -> int:
        """The least that is free. Btrfs cannot tell exactly, because it depends on how new data is stored."""
        text = run("btrfs", "filesystem", "usage", "--raw", self.mount_point)
        match = re.search(r"Free \(estimated\):\s*\d+\s*\(min:\s*(\d+)\)", text)
        spare = re.search(r"Free \(statfs, df\):\s*(\d+)", text)
        if not match:
            raise SetupError("The free space of this Btrfs file system could not be read.")
        # The minimum assumes that all new data is stored twice, which is only true for such profiles.
        single = re.search(r"Data ratio:\s*1\.00", text)
        return int(spare.group(1)) if single and spare else int(match.group(1))

    @property
    def size(self) -> int:
        return self._device()[1]

    def resize(self, size: int) -> None:
        number, now = self._device()
        # Btrfs stores whole blocks.
        size = size // 65536 * 65536
        if size == now:
            return
        run("btrfs", "filesystem", "resize", f"{number}:{size}", self.mount_point)
        run("btrfs", "filesystem", "sync", self.mount_point)
        if self.size != size:
            raise SetupError("The Btrfs file system does not have the size setup asked for.")


class Ext4:
    name = "ext4"
    online = False

    def __init__(self, device: str):
        self.device = device

    def problem(self, system: str) -> str:
        if not ext4.read(self.device).is_known:
            return f"The ext4 file system of {system} uses features that setup does not know, so it cannot shrink safely."
        return ""

    @property
    def size(self) -> int:
        return ext4.read(self.device).size

    def releases(self, pending: int, reserve: int) -> int:
        """The most the file system can give away in whole GiB, with room for `pending` new bytes and the changes.

        `reserve` stays free afterwards.
        """
        # The tools read the drive, and the system may not have written everything yet.
        run("sync")
        superblock, usage = ext4.read(self.device), ext4.usage(self.device)
        least = ext4.minimum(self.device) + pending

        def fits(amount: int) -> bool:
            size = superblock.size - amount * GIB
            return least + reserve <= size and shrink.needed_space(usage, superblock.inodes_in_use, least, size) <= size

        low, high = 0, superblock.size // GIB
        while low < high:
            middle = (low + high + 1) // 2
            low, high = (middle, high) if fits(middle) else (low, middle - 1)
        return low * GIB

    def resize(self, size: int) -> None:
        """Only grows, which ext4 can do while its system runs."""
        if size < self.size:
            raise SetupError("The ext4 file system is larger than its partition should be.")
        if size - self.size < ext4.read(self.device).block_size:
            return
        run("resize2fs", self.device, f"{size // 1024}K")
        # resize2fs leaves out a last piece that is too small to use.
        if not size - 256 * MIB <= self.size <= size:
            raise SetupError("The ext4 file system does not have the size setup asked for.")


REASONS = {
    "ext3": "{system} uses the ext3 file system, which cannot shrink while {system} runs.",
    "xfs": "{system} uses the XFS file system, which cannot shrink.",
}


def reason(kind: str, system: str) -> str:
    """Why this app does not shrink a system, or an empty text if it can."""
    if kind in ("btrfs", "ext4"):
        return ""
    return REASONS.get(kind, "This app cannot shrink the {kind} file system of {system}.").format(system=system, kind=kind)


def errors(kind: str, uuid: str, device: str) -> bool | None:
    """If the kernel counted errors on this file system. None if it keeps no count."""
    if kind == "btrfs":
        texts = [file.read_text() for file in Path("/sys/fs/btrfs", uuid, "devinfo").glob("*/error_stats")]
        return any(int(line.split()[1]) for text in texts for line in text.splitlines()) if texts else None
    file = Path("/sys/fs/ext4", Path(device).name, "errors_count")
    return int(file.read_text()) > 0 if file.exists() else None
