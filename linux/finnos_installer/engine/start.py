"""The first and only program of the recovery system. It never ends except by restarting the PC."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import subprocess
import time
from pathlib import Path

from . import shrink
from .tools import ENVIRONMENT, run

log = logging.getLogger("setup")
RESTART = 0x01234567
APP = Path("/app")


class Log(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def screen(text: str) -> None:
    with contextlib.suppress(OSError), open("/dev/console", "w", encoding="utf-8") as console:
        console.write(f"\r  {text}\r\n")


def restart(delay: float = 0) -> None:
    time.sleep(delay)
    os.sync()
    ctypes.CDLL(None).reboot(RESTART)
    time.sleep(60)


def restart_now() -> None:
    """Without saving anything, because that can hang too."""
    ctypes.CDLL(None).reboot(RESTART)


def mount_basics() -> None:
    # There is no udev, so dmsetup has to make the names in /dev/mapper.
    ENVIRONMENT["DM_DISABLE_UDEV"] = "1"
    for kind, place in (("proc", "/proc"), ("sysfs", "/sys"), ("devtmpfs", "/dev"), ("tmpfs", "/run"), ("tmpfs", "/tmp")):
        subprocess.run(["mount", "-t", kind, kind, place], env=ENVIRONMENT, check=False, capture_output=True)
    subprocess.run(["mount", "-t", "efivarfs", "efivarfs", "/sys/firmware/efi/efivars"], env=ENVIRONMENT, check=False)


def load_drivers() -> None:
    """What udev would do: ask for the driver of every device, again for the devices those drivers find."""
    for name in ("dm-mod", "dm-snapshot", "loop", "vfat", "isofs"):
        run("modprobe", name)
    seen: set[str] = set()
    for _ in range(5):
        found = set()
        for file in Path("/sys/devices").rglob("modalias"):
            with contextlib.suppress(OSError):
                found.add(file.read_text().strip())
        new = found - seen - {""}
        if not new:
            break
        seen |= new
        subprocess.run(["modprobe", "--all", "--quiet", *sorted(new)], env=ENVIRONMENT, check=False, capture_output=True)
        time.sleep(1)


def kernel_messages() -> list[str]:
    lines = []
    with contextlib.suppress(OSError):
        file = os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK)
        try:
            while True:
                lines.append(os.read(file, 8192).decode(errors="replace").split("\n")[0].split(";", 1)[-1])
        except BlockingIOError:
            pass
        finally:
            os.close(file)
    return lines


def is_powered() -> bool:
    """False only if the PC runs from a battery that is not at least half full."""
    batteries, plugged = [], False
    for folder in Path("/sys/class/power_supply").glob("*"):
        with contextlib.suppress(OSError, ValueError):
            kind = (folder / "type").read_text().strip()
            if kind == "Mains" or kind == "USB":
                plugged |= (folder / "online").read_text().strip() == "1"
            elif kind == "Battery" and not ((folder / "scope").exists() and "Device" in (folder / "scope").read_text()):
                batteries.append(int((folder / "capacity").read_text()))
    return plugged or not batteries or min(batteries) >= 50


def partition(id: str) -> str:
    """Drives can take a while to show up."""
    for _ in range(60):
        for path in run("lsblk", "-nrpo", "PATH").split():
            # lsblk has no identifiers without udev.
            found = run("blkid", "-p", "-s", "PART_ENTRY_UUID", "-o", "value", path, allowed=(0, 2, 8))
            if found.strip().lower() == id:
                return path
        time.sleep(1)
    raise RuntimeError("the EFI system partition was not found")


def main() -> None:
    lines = Log()
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[lines])
    states = None
    delay = 1.0
    try:
        mount_basics()
        with contextlib.suppress(OSError), open("/dev/console", "w") as console:
            console.write("\033[2J\033[H\r\n")
        screen("Making space for FinnOS")
        screen("Keep the PC plugged in and switched on. It restarts by itself.")
        screen("")
        load_drivers()
        plan = shrink.Plan.load((APP / "shrink.json").read_text())
        states = shrink.StateFile(partition(plan.esp))
        shrink.Shrink(plan, states, (APP / "finnos-setup.sh").read_text(), screen, is_powered, restart_now).run()
        if states.state.phase == shrink.FAILED:
            log.info("kernel: %s", "\n".join(kernel_messages()[-40:]))
            screen("FinnOS was not installed.")
            screen(states.state.message)
            screen(f"Restarting in 30 seconds. Open FinnOS Installer in {plan.system} to continue.")
            delay = 30
    except BaseException as error:
        log.exception("The recovery system stopped")
        screen(f"Setup has a problem: {error}")
        screen("It tries again in 60 seconds.")
        delay = 60
    with contextlib.suppress(BaseException):
        if states:
            states.save(log="\n".join([states.state.log, *lines.lines])[-60000:])
    restart(delay)
