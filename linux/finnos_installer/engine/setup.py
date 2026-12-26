"""Prepares the disk, and later finishes or undoes what was prepared."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import logging
import os
import shutil
import stat
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .. import release
from ..content import size as text_size
from ..model import GIB, MIB, SETUP_SIZE, Cancelled, Report, SetupError, Situation, State, Step
from . import disk as disks
from . import firmware, handoff, probe, recovery, shrink
from .disk import Disk, Partition
from .probe import Found, Machine
from .tools import mounted, run

log = logging.getLogger(__name__)

PREPARING = "preparing"
READY = "ready"
OUTSIDE = "The disk was changed outside this app, so nothing was removed."
FICLONE = 0x40049409
IMAGE = ".finnos-setup-image"
# systemd writes these each time its loader or a program built with it starts.
SEEDS = ("loader/boot-secret-mixin", "loader/random-seed")
"""The FinnOS image at the top of an ext4 system, where the recovery system finds it."""


@dataclass(frozen=True)
class Saved:
    """All that is needed to undo. It is on the drive before each change, and the identifiers are made up front."""

    system: str
    disk: str
    esp: str
    shrunk: bool
    before: Partition
    """The partition of the running system as it was."""
    system_size: int
    setup: Partition
    root: Partition
    stage: str = PREPARING
    offline: bool = False
    """The system shrinks during the restart. `order` and `next` are BootOrder and BootNext from before."""
    order: str = ""
    next: str = ""
    seeds: tuple[str, ...] = ()
    """What the shrink program will add to the boot partition when it starts."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Saved:
        seeds = tuple(data.get("seeds", ()))
        return cls(**{**data, "seeds": seeds, **{key: Partition(**data[key]) for key in ("before", "setup", "root")}})


class Store:
    def __init__(self, folder: Path):
        self.folder = folder
        self.file = folder / "state.json"

    def load(self) -> Saved | None:
        try:
            return Saved.from_dict(json.loads(self.file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (ValueError, TypeError, KeyError) as error:
            raise SetupError(f"What this app saved about an earlier setup cannot be read ({self.file}).") from error

    def save(self, saved: Saved) -> None:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        new = self.file.with_suffix(".new")
        with open(new, "w", encoding="utf-8") as file:
            json.dump(asdict(saved), file, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(new, self.file)
        self._sync_folder()

    def clear(self) -> None:
        self.file.unlink(missing_ok=True)
        self._sync_folder()

    def _sync_folder(self) -> None:
        folder = os.open(self.folder, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)


class Engine:
    def __init__(self, machine: Machine, folder: Path, script: Path):
        self.machine = machine
        self.store = Store(folder)
        self.script = script

    # Where an earlier run left off

    def situation(self) -> Situation:
        saved = self.store.load()
        if saved is None:
            return Situation(State.NOT_STARTED, self.machine.system)
        found = Situation(State.INTERRUPTED, saved.system, shrunk=saved.shrunk)
        if saved.stage != READY:
            return found
        disk = disks.find(saved.disk)
        if saved.offline:
            now = self._shrink_state(disk, saved)
            if now is None:
                return found
            if now.phase == shrink.FAILED:
                return replace(found, state=State.FAILED, message=now.message, log=now.log)
            if now.phase != shrink.READY:
                selected = firmware.is_setup_selected(saved.esp) or firmware.is_setup_first(saved.esp)
                return replace(found, state=State.RESTART, selected=selected, offline=True, log=now.log)
        has_boot_files = self._has_boot_files(disk, saved)
        setup = disk.find(saved.setup.id)
        # Without the setup partition there is no result. Boot files mean that FinnOS may be installed.
        if setup is None:
            return replace(found, state=State.INSTALLED) if has_boot_files else found
        found = replace(
            found,
            # Setup can finish and still fail to save its result, so only the user can tell.
            state=State.UNCONFIRMED if has_boot_files else State.RESTART,
            selected=firmware.is_setup_selected(setup.id),
        )
        with mounted(disk.device(setup)) as root:
            folder = root / handoff.FOLDER
            if not (folder / "result.txt").is_file():
                return found
            result = handoff.parse_result((folder / "result.txt").read_text(encoding="utf-8", errors="replace"))
            file = folder / "install.log"
            text = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
        found = replace(found, log=text)
        if result is None:
            return found
        if result["status"] == "success":
            return replace(found, state=State.INSTALLED, message=result.get("warning", ""))
        return replace(found, state=State.FAILED, message=result.get("message", ""))

    def _esp(self, disk: Disk, saved: Saved) -> Partition:
        esp = disk.find(saved.esp)
        if esp is None or esp.type != disks.EFI_SYSTEM:
            raise SetupError("The boot partition of this PC was not found.")
        return esp

    def _shrink_state(self, disk: Disk, saved: Saved) -> shrink.State | None:
        with mounted(disk.device(self._esp(disk, saved))) as root:
            try:
                return shrink.decode((root / shrink.STATE_FILE).read_bytes())
            except FileNotFoundError:
                return None

    def _has_boot_files(self, disk: Disk, saved: Saved) -> bool:
        with mounted(disk.device(self._esp(disk, saved))) as root:
            efi = probe.folder(root, "EFI")
            return bool(efi and probe.folder(efi, "FinnOS"))

    def check(self) -> Report:
        return probe.check(self.machine)[0]

    # Prepare

    def prepare(
        self,
        source: str,
        size: int,
        image: Path,
        progress: Callable[[Step, float | None], None],
        cancelled: Callable[[], bool],
        commit: Callable[[], None],
    ) -> None:
        """`commit` is called right before the first change. After it, `cancelled` has no meaning."""
        if self.store.load() is not None:
            raise SetupError("An earlier setup has to be undone first.")
        before = probe.locate(self.machine)
        shrinker = probe.file_system(before)
        offline = bool(shrinker) and not shrinker.online and source == before.system.id
        own = Path(self.machine.root, IMAGE) if offline else self.store.folder / release.FILE_NAME
        keep = False
        try:
            self._take_image(image, own, cancelled)
            # The PC may have changed during a long download.
            report, found = probe.check(self.machine, pending=0)
            saved = self._plan(report, found, source, size)
            if cancelled():
                raise Cancelled
            commit()
            handoff.write(self.store.folder / "partition-table.txt", run("sfdisk", "--dump", found.disk.path))
            self.store.save(saved)
            try:
                if saved.offline:
                    self._arm(saved, found, own, progress)
                    keep = True
                else:
                    self._apply(saved, found, own, progress)
            except Exception as failure:
                log.exception("Preparing stopped")
                reason = str(failure) if isinstance(failure, SetupError) else f"Setup stopped: {failure}"
                try:
                    self.undo()
                except Exception as error:
                    log.exception("Undo stopped")
                    raise SetupError(f"{reason} The changes could not be undone yet: {error}") from failure
                raise SetupError(f"{reason} The changes were undone, and the disk is as it was before.") from failure
        finally:
            if not keep:
                own.unlink(missing_ok=True)

    def _take_image(self, image: Path, own: Path, cancelled: Callable[[], bool]) -> None:
        """Copies the download to where only root can change it, and checks the copy."""
        self.store.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            source = os.open(image, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            raise SetupError(f"The FinnOS download could not be opened: {error.strerror}.") from error
        with open(source, "rb") as reader, open(own, "w+b") as copy:
            details = os.fstat(source)
            if not stat.S_ISREG(details.st_mode) or details.st_size != release.SIZE:
                raise SetupError("The FinnOS download is damaged. Try again.")
            try:
                # Shares the data on file systems that can, such as Btrfs. Later changes to the download stay out.
                fcntl.ioctl(copy.fileno(), FICLONE, source)
            except OSError:
                if shutil.disk_usage(own.parent).free < release.SIZE + GIB:
                    raise SetupError(
                        f"{self.machine.system} needs 3 GB of free space to check the download. Free up space, then try again."
                    ) from None
                while block := reader.read(4 * MIB):
                    if cancelled():
                        raise Cancelled from None
                    copy.write(block)
                copy.flush()
            copy.seek(0)
            digest = hashlib.sha256()
            while block := copy.read(4 * MIB):
                if cancelled():
                    raise Cancelled
                digest.update(block)
        if digest.hexdigest() != release.SHA256:
            raise SetupError("The FinnOS download is damaged. Try again.")

    def _plan(self, report: Report, found: Found | None, key: str, size: int) -> Saved:
        source = next((source for source in report.usable_sources if source.part == key), None)
        if not report.ready or found is None or source is None or not source.limits.minimum <= size <= source.limits.maximum:
            raise SetupError("This PC changed since it was checked. Nothing on the disk was changed. Start again.")
        disk, system = found.disk, found.system
        if source.shrinks:
            end = system.end + source.extra
            layout = disks.plan(system, end, size, SETUP_SIZE, system.offset + MIB)
        else:
            area = next(area for area in disk.areas if f"free-{area.offset}" == key)
            layout = disks.plan(system, area.end, size, SETUP_SIZE, area.offset)
        setup_number, root_number, *_ = disk.free_numbers
        startup = firmware.read()
        return Saved(
            system=report.system,
            disk=disk.id,
            esp=probe.find_esp(disk).id,
            shrunk=layout.system_size < system.size,
            before=system,
            system_size=layout.system_size,
            setup=Partition(str(uuid.uuid4()), disks.BASIC_DATA, setup_number, layout.setup_offset, SETUP_SIZE),
            root=Partition(str(uuid.uuid4()), disks.LINUX, root_number, layout.root_offset, layout.root_size),
            offline=source.offline and layout.system_size < system.size,
            order=startup.order,
            next=startup.next,
        )

    def _apply(self, saved: Saved, found: Found, image: Path, progress: Callable[[Step, float | None], None]) -> None:
        disk = found.disk
        progress(Step.SPACE, None)
        if saved.shrunk:
            shrinker = probe.file_system(found)
            shrinker.resize(min(shrinker.size, saved.system_size))
            if shrinker.size > saved.system_size:
                raise SetupError("The file system did not become small enough.")
            disk = disks.resize(disk, saved.before, saved.system_size)

        progress(Step.PARTITION, None)
        disk = disks.create(disk, saved.setup, "FinnOS Setup")
        disk = disks.create(disk, saved.root, "FinnOS")
        self._verify(found.disk, disk, saved)
        for part in (saved.setup, saved.root):
            # Whatever was here before must not look like a file system.
            run("wipefs", "--all", "--quiet", disk.device(part))
        run("mkfs.vfat", "-F", "32", "-n", "FINNSETUP", disk.device(saved.setup))
        if probe.content(disk.device(saved.root)).kind or probe.is_unclear(disk.device(saved.root)):
            raise SetupError("The FinnOS partition could not be cleared.")

        progress(Step.COPY, 0)
        with mounted(disk.device(saved.setup), write=True) as target:
            with mounted(image, "loop", kind="iso9660") as media:
                handoff.copy_image(media, target, lambda fraction: progress(Step.COPY, fraction))
            handoff.write(target / "loader/loader.conf", handoff.LOADER)
            handoff.write(target / "loader/entries/finnos-setup.conf", handoff.loader_entry(saved.setup.id, saved.system))
            handoff.write(target / handoff.FOLDER / "finnos-setup.sh", self.script.read_text(encoding="utf-8"))
            now = disks.read(disk.path)
            self._verify(found.disk, now, saved)
            plan = handoff.plan(now, saved.esp, saved.root.id, saved.setup.id)
            handoff.write(target / handoff.FOLDER / "plan.conf", plan)

        progress(Step.RESTART, None)
        # Saved first: once the firmware has the request, any restart may install FinnOS.
        self.store.save(replace(saved, stage=READY))
        firmware.select_setup(disk.path, saved.setup.number, saved.setup.id)

    def _arm(self, saved: Saved, found: Found, image: Path, progress: Callable[[Step, float | None], None]) -> None:
        """Prepares the system that shrinks ext4. The partitions only change after the restart."""
        disk = found.disk
        progress(Step.COPY, None)
        plan = shrink.Plan(
            system=saved.system,
            disk=saved.disk,
            esp=saved.esp,
            before=saved.before,
            system_size=saved.system_size,
            setup=saved.setup,
            root=saved.root,
            partitions=disk.partitions,
            uuid=found.contents[found.system.id].uuid,
            image=f"/{image.name}",
            order=saved.order,
            next=saved.next,
        )
        with mounted(image, "loop", kind="iso9660") as media:
            with mounted(media / recovery.LIVE, "loop", kind="squashfs") as live:
                program = recovery.build(media, live, Path(__file__).parents[1], self.script, plan.text())
        state = shrink.encode(shrink.State()).ljust(2 * shrink.SLOT, b"\0")
        need, free = len(program) + len(state) + probe.MINIMUM_ESP_SPACE, probe.esp_space(disk)
        if free < need:
            raise SetupError(
                f"The boot partition needs {text_size(need)} of free space for the shrink, and only {text_size(free)} is free."
            )
        with mounted(disk.device(self._esp(disk, saved)), write=True) as root:
            handoff.write_bytes(root / handoff.SHRINK_FILE, program)
            handoff.write_bytes(root / shrink.STATE_FILE, state)
            seeds = tuple(name for name in SEEDS if not (root / name).exists())
        if probe.esp_space(disk) < probe.MINIMUM_ESP_SPACE:
            raise SetupError("The boot partition does not have enough free space for the shrink.")

        progress(Step.RESTART, None)
        # Saved first: once the firmware has the request, any restart may change the disk.
        self.store.save(replace(saved, stage=READY, seeds=seeds))
        esp = self._esp(disk, saved)
        firmware.select_setup(disk.path, esp.number, esp.id, firmware.SHRINK_LOADER)

    @staticmethod
    def _verify(before: Disk, after: Disk, saved: Saved) -> None:
        expected = {part for part in before.partitions if part != saved.before}
        expected |= {replace(saved.before, size=saved.system_size), saved.setup, saved.root}
        if set(after.partitions) != expected or after.id != before.id:
            raise SetupError("The partition table is not what setup expected.")

    def select(self) -> None:
        """Chooses setup for the next startup again, in case an earlier restart did not reach it."""
        saved = self.store.load()
        situation = self.situation()
        if saved is None or situation.state is not State.RESTART:
            raise SetupError("FinnOS is not ready to install.")
        disk = disks.find(saved.disk)
        if situation.offline:
            esp = self._esp(disk, saved)
            firmware.select_setup(disk.path, esp.number, esp.id, firmware.SHRINK_LOADER)
            if self._shrink_state(disk, saved).phase != shrink.ARMED:
                # A power cut during the shrink must not depend on a startup that is used up.
                firmware.put_setup_first(esp.id)
            return
        if self._created(disk, saved.setup) is None or self._created(disk, saved.root) is None:
            raise SetupError("The setup partitions are missing. Undo, then start again.")
        firmware.select_setup(disk.path, saved.setup.number, saved.setup.id)

    # Finish and undo. Each step can run again after a failure, and leaves alone what is done.

    def finish(self, confirmed: bool = False) -> None:
        state = self.situation().state
        if state is not State.INSTALLED and not (state is State.UNCONFIRMED and confirmed):
            raise SetupError("FinnOS is not installed yet.")
        saved = self.store.load()
        disk = disks.find(saved.disk)
        setup = self._created(disk, saved.setup)
        system = self._system(disk, saved)
        firmware.remove_setup(saved.setup.id)
        if saved.offline:
            self._disarm(disk, saved)
        if setup:
            disk = disks.delete(disk, setup)
        if saved.shrunk:
            size = disks.align_down(saved.root.offset - saved.before.offset)
            self._grow(disk, system, min(saved.before.size, size))
        self.store.clear()

    def undo(self, confirmed: bool = False) -> None:
        saved = self.store.load()
        if saved is None:
            raise SetupError("There is nothing to undo.")
        state = self.situation().state
        if state is State.INSTALLED:
            raise SetupError("FinnOS is already installed.")
        if state is State.UNCONFIRMED and not confirmed:
            raise SetupError("FinnOS may be installed.")
        disk = disks.find(saved.disk)
        found = [part for part in (self._created(disk, saved.root), self._created(disk, saved.setup)) if part]
        system = self._system(disk, saved)
        esp = self._esp(disk, saved)
        if saved.offline and probe.locate(self.machine).system.id != system.id:
            raise SetupError(f"Start {saved.system} from the partition FinnOS was made next to, then try again.")
        self.store.save(replace(saved, stage=PREPARING))
        firmware.remove_setup(saved.setup.id)
        if saved.offline:
            self._disarm(disk, saved)
        # Setup only starts on a PC without this folder, so it can only be from this setup.
        with mounted(disk.device(esp)) as root:
            efi = probe.folder(root, "EFI")
            boot = efi and probe.folder(efi, "FinnOS")
        if boot:
            firmware.remove_finnos(saved.esp)
            with mounted(disk.device(esp), write=True) as root:
                shutil.rmtree(probe.folder(probe.folder(root, "EFI"), "FinnOS"))
        for part in found:
            disk = disks.delete(disk, part)
        if saved.shrunk:
            self._grow(disk, system, saved.before.size)
        self.store.clear()

    def _disarm(self, disk: Disk, saved: Saved) -> None:
        """Puts the startup order back and removes what the shrink needed. The state file goes last, so this can repeat."""
        state = self._shrink_state(disk, saved)
        numbers = {entry.number for entry in firmware.read().setup_entries(saved.esp)}
        firmware.restore_order(numbers, saved.order)
        # After a failure setup has put BootNext back by itself, and a startup since then used it.
        if state and state.phase != shrink.FAILED:
            firmware.restore_next(numbers, saved.next)
        firmware.remove_setup(saved.esp)
        for name in (shrink.RESERVED, IMAGE):
            Path(self.machine.root, name).unlink(missing_ok=True)
        with mounted(disk.device(self._esp(disk, saved)), write=True) as root:
            for name in (*saved.seeds, handoff.SHRINK_FILE, shrink.STATE_FILE):
                (root / name).unlink(missing_ok=True)
            for folder in ("loader" if saved.seeds else "", handoff.SHRINK_FOLDER):
                with contextlib.suppress(OSError):
                    (root / folder).rmdir()

    @staticmethod
    def _created(disk: Disk, part: Partition) -> Partition | None:
        """The partition setup made, if it is still there. Its type, number, place and size have to match."""
        found = disk.find(part.id)
        # Once it is gone, the running system may have grown over its place. Another partition may not.
        taken = any(part.offset <= other.offset < part.end for other in disk.partitions if other != found)
        if taken or (found is not None and found != part):
            raise SetupError(OUTSIDE)
        return found

    @staticmethod
    def _system(disk: Disk, saved: Saved) -> Partition:
        found = disk.find(saved.before.id)
        if found is None or replace(found, size=saved.before.size) != saved.before:
            raise SetupError(OUTSIDE)
        if not saved.system_size <= found.size <= saved.before.size:
            raise SetupError(OUTSIDE)
        return found

    def _grow(self, disk: Disk, system: Partition, size: int) -> None:
        if size > system.size:
            disk = disks.resize(disk, system, size)
        found = probe.locate(self.machine)
        if found.system.id != system.id:
            raise SetupError(f"Start {self.machine.system} from the partition FinnOS was made next to, then try again.")
        probe.file_system(found).resize(max(size, found.system.size))


@contextlib.contextmanager
def only_one(path: Path):
    """Two copies of the app must not work on the disk at the same time."""
    with open(path, "w", encoding="utf-8") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SetupError("FinnOS Installer is already working on the disk. Wait for it to finish.") from None
        yield
