"""Runs system tools and mounts file systems."""

from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from ..model import SetupError

log = logging.getLogger(__name__)
ENVIRONMENT = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C.UTF-8"}


def run(*command: str | Path, text: str | None = None, allowed: tuple[int, ...] = (0,), keep: tuple[int, ...] = ()) -> str:
    """The output of a tool. Any exit code that is not in `allowed` stops setup."""
    words = [str(word) for word in command]
    try:
        done = subprocess.run(words, input=text, capture_output=True, text=True, env=ENVIRONMENT, check=False, pass_fds=keep)
    except FileNotFoundError:
        raise SetupError(f"The tool {words[0]} is missing. Install it, then try again.") from None
    log.info("%s: %s", " ".join(words), done.returncode)
    if done.returncode not in allowed:
        lines = [line.strip() for line in (done.stderr or done.stdout).splitlines() if line.strip()]
        log.info("%s", "\n".join(lines[-20:]))
        # Some tools end with advice. The line with their own name has the reason.
        own = [line for line in lines if line.startswith(f"{words[0]}: ")]
        reason = (own or lines or [f"it stopped with code {done.returncode}"])[-1]
        raise SetupError(f"{words[0]} reported a problem: {reason}")
    return done.stdout


def settle() -> None:
    run("udevadm", "settle", "--timeout=30", allowed=(0, 1))


def mounts() -> Iterator[tuple[str, str, str, str, set[str]]]:
    """(device number, folder inside the file system, mount point, source, options) of each mount."""
    with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as file:
        for line in file:
            left, right = line.rstrip("\n").split(" - ", 1)
            words = left.split(" ")
            source = right.split(" ")[1]
            yield words[2], _plain(words[3]), _plain(words[4]), _plain(source), set(words[5].split(","))


def _plain(text: str) -> str:
    for code, character in ((r"\040", " "), (r"\011", "\t"), (r"\012", "\n"), (r"\134", "\\")):
        text = text.replace(code, character)
    return text


def mount_points(device: str) -> list[str]:
    real = os.path.realpath(device)
    return [point for _, _, point, source, _ in mounts() if source.startswith("/") and os.path.realpath(source) == real]


@contextlib.contextmanager
def mounted(device: str | Path, *options: str, write: bool = False, kind: str = "vfat") -> Iterator[Path]:
    """Mounts a partition for a moment, or uses the place where the system has it mounted already."""
    for _, folder, point, source, flags in mounts():
        same = source.startswith("/") and os.path.realpath(source) == os.path.realpath(device)
        if same and folder == "/" and ("rw" in flags or not write):
            yield Path(point)
            if write:
                run("sync", "-f", point)
            return
    folder = tempfile.mkdtemp(prefix="finnos-installer-", dir="/run")
    try:
        run("mount", "-t", kind, "-o", ",".join(["rw" if write else "ro", "nodev", "nosuid", "noexec", *options]), device, folder)
        try:
            yield Path(folder)
        finally:
            _unmount(folder)
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(folder)


def _unmount(folder: str) -> None:
    # Desktop services look at new drives for a moment.
    for _ in range(50):
        with contextlib.suppress(SetupError):
            run("umount", folder)
            return
        time.sleep(0.2)
    run("umount", folder)


def private_mounts() -> None:
    """Keeps what this process mounts out of sight of the desktop."""
    os.unshare(os.CLONE_NEWNS)
    run("mount", "--make-rprivate", "/")
