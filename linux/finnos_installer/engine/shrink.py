"""Shrinks the ext4 partition of a system while it is not running, and prepares the disk for setup.

This runs in a small system that starts from the EFI system partition, so it can finish after a power cut even if
Linux cannot start. docs/handoff.md describes the steps. Nothing on the ext4 partition changes before the commit,
except for one reserved file.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import json
import logging
import os
import struct
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .. import release
from ..model import GIB, MIB, SetupError
from . import disk as disks
from . import ext4, firmware, handoff, snapshot
from .disk import Disk, Partition
from .tools import mounted, run

log = logging.getLogger(__name__)

STATE_FILE = f"{handoff.SHRINK_FOLDER}/shrink.state"
SLOT = 128 * 1024
RESERVED = ".finnos-setup-space"
FIBMAP, FIGETBSZ = 1, 2

ARMED = "armed"
"""The app made everything ready. The first start proves that this system finds the disk."""
PROVEN = "proven"
"""Setup is first in the startup order. The next start proves that the firmware follows it."""
COMMITTED = "committed"
"""The shrunk file system is complete in the store. From here on it has to be copied to the end."""
SHRUNK = "shrunk"
PARTITIONED = "partitioned"
READY = "ready"
FAILED = "failed"

ATTEMPTS = 2
STUCK = 600
"""Seconds without progress in the copy before a restart"""


@dataclass(frozen=True)
class Plan:
    system: str
    disk: str
    esp: str
    before: Partition
    system_size: int
    setup: Partition
    root: Partition
    partitions: tuple[Partition, ...]
    uuid: str
    image: str
    """The FinnOS image, as a path on the ext4 file system."""
    order: str
    """BootOrder before the shrink."""
    next: str = ""
    """BootNext before the shrink. The firmware uses it up when setup starts, so setup has to put it back."""

    def text(self) -> str:
        return json.dumps(asdict(self), indent=1)

    @classmethod
    def load(cls, text: str) -> Plan:
        data = json.loads(text)
        single = {key: Partition(**data[key]) for key in ("before", "setup", "root")}
        return cls(**{**data, **single, "partitions": tuple(Partition(**part) for part in data["partitions"])})

    def layout(self, after: bool) -> set[Partition]:
        if not after:
            return set(self.partitions)
        others = {part for part in self.partitions if part.id != self.before.id}
        return others | {replace(self.before, size=self.system_size), self.setup, self.root}


@dataclass(frozen=True)
class State:
    phase: str = ARMED
    attempts: int = 0
    message: str = ""
    store: tuple[tuple[int, int], ...] = ()
    block: str = ""
    """The first block of the shrunk file system, which makes it usable again."""
    log: str = ""
    turn: int = 0


def encode(state: State) -> bytes:
    text = json.dumps(asdict(state)).encode()
    if len(text) > SLOT - 64:
        text = json.dumps(asdict(replace(state, log=state.log[-20000:]))).encode()
    if len(text) > SLOT - 64:
        raise SetupError("The free space of the system is in too many pieces.")
    return hashlib.sha256(text).hexdigest().encode() + text.ljust(SLOT - 64)


def decode(data: bytes) -> State | None:
    """The newest complete state. A power cut while one half is written leaves the other."""
    found = []
    for slot in (data[:SLOT], data[SLOT : 2 * SLOT]):
        text = slot[64:].rstrip()
        if len(slot) == SLOT and hashlib.sha256(text).hexdigest().encode() == slot[:64]:
            values: dict[str, Any] = json.loads(text)
            found.append(State(**{**values, "store": tuple((start, size) for start, size in values["store"])}))
    return max(found, key=lambda state: state.turn, default=None)


class StateFile:
    """Two slots in one file on the EFI system partition. They are written in place, without mounting it for writing."""

    def __init__(self, device: str):
        self.device = device
        self.places: list[int] = []
        with mounted(device) as root, open(root / STATE_FILE, "rb") as file:
            self.block = struct.unpack("i", fcntl.ioctl(file, FIGETBSZ, struct.pack("i", 0)))[0]
            for index in range(2 * SLOT // self.block):
                self.places.append(struct.unpack("i", fcntl.ioctl(file, FIBMAP, struct.pack("i", index)))[0])
        if not all(self.places):
            raise SetupError("The saved state of the shrink is damaged.")
        self.state = self._load()

    def _load(self) -> State:
        with open(self.device, "rb", buffering=0) as file:
            os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            data = b"".join(os.pread(file.fileno(), self.block, place * self.block) for place in self.places)
        found = decode(data)
        if found is None:
            raise SetupError("The saved state of the shrink is damaged.")
        return found

    def save(self, **changes: Any) -> State:
        state = replace(self.state, **changes, turn=self.state.turn + 1)
        data, count = encode(state), SLOT // self.block
        file = os.open(self.device, os.O_RDWR)
        try:
            for index in range(count):
                place = self.places[state.turn % 2 * count + index]
                os.pwrite(file, data[index * self.block : (index + 1) * self.block], place * self.block)
            os.fsync(file)
        finally:
            os.close(file)
        self.state = self._load()
        if self.state != decode(data.ljust(2 * SLOT)):
            raise SetupError("The drive did not keep what setup wrote.")
        return self.state


def store_size(usage: ext4.Usage, inodes: int, size: int) -> int:
    """Room for all changes of the shrink: the data that moves, and every structure that can point to it."""
    chunk = snapshot.CHUNK
    data = usage.used_after(size)
    tables = usage.groups * 4 * chunk + min(inodes * 256 * 4, usage.groups * 8 * MIB)
    need = data + data // 8 + tables + 64 * MIB
    return -(-need // chunk) * chunk


def reserve(device: str, folder: Path, size: int, need: int) -> snapshot.Extents:
    """Makes a file of `need` bytes that lies before byte `size` of the partition, and returns its place."""
    chunk = snapshot.CHUNK
    path = folder / RESERVED
    path.unlink(missing_ok=True)
    # Without a name, the kernel frees it by itself if this stops halfway.
    file = os.open(folder, os.O_TMPFILE | os.O_RDWR, 0o600)
    try:
        place = f"/proc/self/fd/{file}"
        info = os.statvfs(folder)
        room = info.f_bfree * info.f_frsize - 64 * MIB
        if room < need:
            raise SetupError("The system does not have enough free space for the shrink.")
        # All free space, because ext4 cannot be told where to put a file.
        run("fallocate", "--length", str(room // chunk * chunk), place, keep=(file,))
        os.fsync(file)
        # What stays has to use whole chunks of the partition. A merge copies whole chunks.
        position, drop, left = 0, [], need
        for start, length in ext4.extents(file):
            first = -(-start // chunk) * chunk
            last = min(start + length, size) // chunk * chunk
            use = min(max(last - first, 0), left)
            left -= use
            begin = position + first - start if use else position
            drop += [(position, begin - position), (begin + use, position + length - begin - use)]
            position += length
        if left:
            raise SetupError("The system does not have enough free space for the shrink.")
        for start, length in drop:
            if length:
                run("fallocate", "--punch-hole", "--offset", str(start), "--length", str(length), place, keep=(file,))
        os.fsync(file)
        found = ext4.extents(file)
        # Python before 3.14 only follows the link if it gets a folder.
        parent = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.link(place, RESERVED, dst_dir_fd=parent, follow_symlinks=True)
        finally:
            os.close(parent)
        os.fsync(file)
    finally:
        os.close(file)
    if sum(length for _, length in found) != need or any(start + length > size for start, length in found):
        raise SetupError("The space for the shrink could not be reserved.")
    return found


@contextlib.contextmanager
def watched(limit: float, stuck: Callable[[], None]) -> Iterator[Callable[[float], None]]:
    """Calls `stuck` when the value given to the yielded function has not changed for `limit` seconds."""
    seen, over = [-1.0, time.monotonic()], threading.Event()

    def note(value: float) -> None:
        if value != seen[0]:
            seen[:] = [value, time.monotonic()]

    def watch() -> None:
        while not over.wait(limit / 10):
            if time.monotonic() - seen[1] > limit:
                stuck()
                return

    # A thread, because the tool that is asked for the progress can be what hangs.
    threading.Thread(target=watch, daemon=True).start()
    try:
        yield note
    finally:
        over.set()


class Shrink:
    """One start of the recovery system. `run` ends when the PC has to restart."""

    def __init__(
        self,
        plan: Plan,
        states: StateFile,
        script: str,
        screen: Callable[[str], None],
        power: Callable[[], bool],
        restart: Callable[[], None],
    ):
        self.plan, self.states, self.script, self.screen, self.power = plan, states, script, screen, power
        self.restart = restart

    @property
    def state(self) -> State:
        return self.states.state

    def run(self) -> None:
        steps = {ARMED: self.prove, PROVEN: self.shrink, COMMITTED: self.copy, SHRUNK: self.partition, PARTITIONED: self.fill}
        snapshot.clean_up()
        try:
            if self.state.phase in (ARMED, PROVEN, SHRUNK, PARTITIONED):
                if self.state.attempts >= ATTEMPTS:
                    raise SetupError("Setup was stopped twice at the same step, so it does not try again.")
                self.states.save(attempts=self.state.attempts + 1)
            while self.state.phase in steps:
                before = self.state.phase
                log.info("step: %s", before)
                steps[before]()
                if before == ARMED:
                    return
            self.leave()
        except Exception as error:
            if self.state.phase == COMMITTED:
                raise
            log.exception("The shrink stopped")
            self.fail(str(error) if isinstance(error, SetupError) else f"Setup stopped: {error}")

    # Looking at the disk

    def find(self, after: bool = False) -> tuple[Disk, str]:
        disk = disks.find(self.plan.disk)
        if set(disk.partitions) != self.plan.layout(after):
            raise SetupError("The disk changed after it was prepared.")
        part = disk.find(self.plan.before.id)
        return disk, disk.device(part)

    def check(self) -> tuple[Disk, str]:
        if not self.power():
            raise SetupError("The battery is too low. Plug the PC in, then try again.")
        disk, device = self.find()
        found = ext4.read(device)
        if found.locked:
            # A power cut right before the commit. Everything else is still as it was.
            ext4.write(device, found.with_lock(False))
            found = ext4.read(device)
        if not found.is_known:
            raise SetupError(f"The ext4 file system of {self.plan.system} uses features that setup does not know.")
        if not found.was_unmounted:
            raise SetupError(f"{self.plan.system} was not shut down completely. Start it, then restart it normally.")
        if found.size > self.plan.before.size or not ext4.is_clean(device):
            raise SetupError(f"The ext4 file system of {self.plan.system} has errors. Repair it first.")
        for part in disk.partitions:
            if "TYPE=swsuspend" in run("blkid", "-p", "-o", "export", disk.device(part), allowed=(0, 2, 8)):
                raise SetupError(f"{self.plan.system} is hibernated. Start it, then restart it normally.")
        return disk, device

    # Steps

    def _own_entry(self) -> str:
        entries = firmware.read().setup_entries(self.plan.esp)
        if len(entries) != 1:
            raise SetupError("The startup entry of setup was not found.")
        return entries[0].number

    def prove(self) -> None:
        self.screen("Checking this PC")
        self.check()
        # The order comes first. Without it the next start would blame the firmware.
        firmware.put_first(self._own_entry(), self.plan.order)
        self.states.save(phase=PROVEN, attempts=0)

    def shrink(self) -> None:
        if not firmware.is_first(self._own_entry()):
            raise SetupError("The firmware of this PC did not keep the startup order that the shrink needs.")
        self.screen(f"Checking {self.plan.system}")
        _, device = self.check()
        size = self.plan.system_size
        with mounted(device, write=True, kind="ext4") as root:
            (root / RESERVED).unlink(missing_ok=True)
        if not ext4.is_clean(device):
            raise SetupError(f"The ext4 file system of {self.plan.system} has errors. Repair it first.")
        need = store_size(ext4.usage(device), ext4.read(device).inodes_in_use, size)
        if ext4.minimum(device) + need > size:
            raise SetupError(f"{self.plan.system} does not have enough free space for the shrink.")
        with mounted(device, write=True, kind="ext4") as root:
            place = reserve(device, root, size, need)
        if not ext4.is_clean(device):
            raise SetupError(f"The ext4 file system of {self.plan.system} has errors. Repair it first.")

        self.screen(f"Making {self.plan.system} smaller. This can take a while.")
        with snapshot.store(device, place) as store:
            with snapshot.view(device, store) as view:
                # resize2fs wants a full check first. Its note about that also stays in the store.
                run("e2fsck", "-f", "-p", view)
                # -f only skips the minimum, which counts the store almost twice. If room runs out, only the store is lost.
                run("resize2fs", "-f", view, f"{size // 1024}K")
                snapshot.check_room()
                if ext4.read(view).size > size or not ext4.is_clean(view):
                    raise SetupError("The smaller file system did not pass its check. Nothing was changed.")
                self._check_place(view, place)
                good = ext4.read(view)
                with open(view, "rb") as file:
                    block = file.read(4096)
                ext4.write(view, good.with_lock(True))
                snapshot.flush(view)
                snapshot.check_room()
            amount = snapshot.check_changes(store, place, self.plan.before.size)
        log.info("the shrink changes %d MB", amount // MIB)
        self._check_place(device, place)
        self.commit(device, place, block)

    def _check_place(self, device: str, place: snapshot.Extents) -> None:
        with mounted(device, "noload", kind="ext4") as root, open(root / RESERVED, "rb") as file:
            if ext4.extents(file.fileno()) != place:
                raise SetupError("The space reserved for the shrink moved, so nothing was changed.")

    def commit(self, device: str, place: snapshot.Extents, block: bytes) -> None:
        # In this order nobody can start Linux once the commit exists. A stale store would destroy its files.
        ext4.write(device, ext4.read(device).with_lock(True))
        self.states.save(phase=COMMITTED, attempts=0, store=tuple(place), block=base64.b64encode(block).decode())

    def copy(self) -> None:
        _, device = self.find()
        # The lock only goes away after a complete copy, and then Linux may have used the file system.
        if ext4.read(device).locked:
            self.screen(f"Saving the new size of {self.plan.system}. Do not switch the PC off.")
            place = list(self.state.store)

            def progress(fraction: float) -> None:
                note(fraction)
                self.screen(f"  {fraction:.0%}")

            # The next start continues the copy.
            with watched(STUCK, self.restart) as note, snapshot.store(device, place) as store:
                snapshot.merge(device, store, progress)
            block = base64.b64decode(self.state.block)
            good = ext4.Superblock(block[ext4.SUPERBLOCK : ext4.SUPERBLOCK + 1024])
            with tempfile.TemporaryDirectory(dir="/run") as folder:
                with snapshot.with_block(device, block, f"{folder}/block") as whole:
                    if not ext4.is_clean(whole):
                        raise SetupError("The copied file system did not pass its check.")
            ext4.write(device, good)
        self.states.save(phase=SHRUNK, attempts=1, store=(), block="")

    def partition(self) -> None:
        disk = disks.find(self.plan.disk)
        if set(disk.partitions) == self.plan.layout(after=True):
            disks.repair(disk)
            self.states.save(phase=PARTITIONED, attempts=1)
            return
        disk, device = self.find()
        found = ext4.read(device)
        # Linux can have started since the copy, and some systems grow their file system by themselves.
        if found.size > self.plan.system_size:
            self.states.save(phase=PROVEN)
            return
        self.check()
        with mounted(device, write=True, kind="ext4") as root:
            (root / RESERVED).unlink(missing_ok=True)
        if ext4.read(device).size > self.plan.system_size or not ext4.is_clean(device):
            raise SetupError(f"The ext4 file system of {self.plan.system} has errors. Repair it first.")
        self.screen("Creating the FinnOS partition")
        new = [(self.plan.setup, "FinnOS Setup"), (self.plan.root, "FinnOS")]
        disks.replace_table(disk, self.plan.before, self.plan.system_size, new)
        self.states.save(phase=PARTITIONED, attempts=1)

    def fill(self) -> None:
        disk, device = self.find(after=True)
        self.screen("Copying the setup files")
        with mounted(device, kind="ext4") as root:
            image = root / self.plan.image.lstrip("/")
            with open(image, "rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != release.SHA256:
                    raise SetupError("The FinnOS download is damaged. Try again.")
            handoff.fill(disk, self.plan.setup, self.plan.root, self.plan.esp, self.plan.system, image, self.script)
        self.states.save(phase=READY, attempts=0)

    # The ends

    def restore(self) -> None:
        startup = firmware.read()
        numbers = {entry.number for entry in startup.setup_entries(self.plan.esp)}
        firmware.restore_order(numbers, self.plan.order)
        firmware.restore_next(numbers, self.plan.next)

    def leave(self) -> None:
        self.restore()
        if self.state.phase == READY:
            firmware.select_setup(disks.find(self.plan.disk).path, self.plan.setup.number, self.plan.setup.id)

    def fail(self, message: str) -> None:
        with contextlib.suppress(Exception):
            snapshot.clean_up()
            _, device = self.find(after=set(disks.find(self.plan.disk).partitions) == self.plan.layout(after=True))
            found = ext4.read(device)
            if found.locked:
                ext4.write(device, found.with_lock(False))
            if ext4.read(device).was_unmounted:
                with mounted(device, write=True, kind="ext4") as root:
                    (root / RESERVED).unlink(missing_ok=True)
        # The order comes first. A saved failure without it would start setup again.
        self.restore()
        self.states.save(phase=FAILED, message=message)


def needed_space(usage: ext4.Usage, inodes: int, minimum: int, size: int) -> int:
    """How much a file system needs for the shrink to `size`, with its own data."""
    return minimum + store_size(usage, inodes, size) + GIB
