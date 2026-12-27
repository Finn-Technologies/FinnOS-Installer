"""The files that tell the FinnOS live system what to install and where. docs/handoff.md has the contract."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path

from ..model import MIB, SetupError
from .disk import Disk, Partition
from .tools import mounted, run

FOLDER = "finnos-setup"

# Not EFI/BOOT/BOOTX64.EFI: firmware without a startup entry for the running system starts the first
# file of that name on the drive. That has to stay the one of that system.
BOOT_FILE = "EFI/finnos-setup/BOOTX64.EFI"

# On the boot partition of the PC, only while ext4 has to shrink.
SHRINK_FOLDER = "EFI/finnos-setup"
SHRINK_FILE = f"{SHRINK_FOLDER}/shrink.efi"

# As named in the image, and as copied to the setup partition.
IMAGE_FILES = {
    "EFI/BOOT/BOOTx64.EFI": BOOT_FILE,
    "finn/boot/x86_64/vmlinuz-linux": "finn/boot/x86_64/vmlinuz-linux",
    "finn/boot/x86_64/initramfs-linux.img": "finn/boot/x86_64/initramfs-linux.img",
    "finn/x86_64/airootfs.sfs": "finn/x86_64/airootfs.sfs",
    "finn/x86_64/airootfs.sha512": "finn/x86_64/airootfs.sha512",
}

LOADER = "default finnos-setup.conf\ntimeout 0\neditor no\nconsole-mode max\n"


def loader_entry(setup: str, system: str) -> str:
    device = f"/dev/disk/by-partuuid/{setup}"
    media = "/run/finnos-setup/media"
    # The live system runs from RAM, so the setup partition is free before the installer uses the disk.
    command = (
        f"mkdir -p {media} && mount -o ro {device} {media} && cp -r {media}/{FOLDER} /run/finnos-setup/tool && "
        f"umount {media} && exec bash /run/finnos-setup/tool/finnos-setup.sh"
    )
    title = " ".join(system.split())
    return (
        f"title   Install FinnOS next to {title}\n"
        "linux   /finn/boot/x86_64/vmlinuz-linux\n"
        "initrd  /finn/boot/x86_64/initramfs-linux.img\n"
        f"options archisobasedir=finn archisodevice={device} copytoram=y checksum=y cow_spacesize=25% "
        "console=tty0 systemd.firstboot=off systemd.show_status=no quiet loglevel=1 vt.global_cursor_default=0 "
        f"systemd.run_success_action=none systemd.run_failure_action=none \"systemd.run=/bin/bash -c '{command}'\"\n"
    )


def plan(disk: Disk, esp: str, root: str, setup: str) -> str:
    lines = ["version=1", f"disk={disk.id}", f"esp={esp}", f"root={root}", f"setup={setup}"]
    lines += [f"partition={part.id} {part.offset} {part.size}" for part in disk.partitions]
    return "\n".join(lines) + "\n"


def parse_result(text: str) -> dict[str, str] | None:
    values = dict(line.rstrip("\r").split("=", 1) for line in text.split("\n") if "=" in line)
    return values if values.get("status") in ("success", "failed") else None


def write(path: Path, text: str) -> None:
    write_bytes(path, text.encode())


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def copy_image(image: Path, target: Path, progress: Callable[[float], None]) -> None:
    """Copies the live system and reads each file back from the drive."""
    missing = [name for name in IMAGE_FILES if not (image / name).is_file()]
    if missing:
        raise SetupError("The FinnOS image does not have the files setup needs.")
    total = sum((image / name).stat().st_size for name in IMAGE_FILES)
    done = 0
    for name, new_name in IMAGE_FILES.items():
        output = target / new_name
        output.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with open(image / name, "rb") as source, open(output, "wb") as copy:
            while block := source.read(4 * MIB):
                copy.write(block)
                digest.update(block)
                done += len(block)
                progress(done / total)
            copy.flush()
            os.fsync(copy.fileno())
        with open(output, "rb") as copy:
            # Without this the check would only read what is still in memory.
            os.posix_fadvise(copy.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            if hashlib.file_digest(copy, "sha256").digest() != digest.digest():
                raise SetupError("The setup files were not copied correctly. The drive may be failing.")


def fill(
    disk: Disk,
    setup: Partition,
    root: Partition,
    esp: str,
    system: str,
    image: Path,
    script: str,
    progress: Callable[[float], None] = lambda fraction: None,
) -> None:
    """Clears both new partitions and puts everything setup needs on the setup partition. It can run again."""
    for part in (setup, root):
        # Whatever was here before must not look like a file system.
        run("wipefs", "--all", "--quiet", disk.device(part))
    run("mkfs.vfat", "-F", "32", "-n", "FINNSETUP", disk.device(setup))
    if run("blkid", "-p", "-s", "TYPE", "-o", "value", disk.device(root), allowed=(0, 2)).strip():
        raise SetupError("The FinnOS partition could not be cleared.")
    with mounted(disk.device(setup), write=True) as target:
        with mounted(image, "loop", kind="iso9660") as media:
            copy_image(media, target, progress)
        write(target / "loader/loader.conf", LOADER)
        write(target / "loader/entries/finnos-setup.conf", loader_entry(setup.id, system))
        write(target / FOLDER / "finnos-setup.sh", script)
        write(target / FOLDER / "plan.conf", plan(disk, esp, root.id, setup.id))
