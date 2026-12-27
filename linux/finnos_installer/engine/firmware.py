"""Startup entries of the firmware. Only entries that setup made are ever changed."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..model import SetupError
from .handoff import BOOT_FILE, SHRINK_FILE
from .tools import run

EFIVARS = Path("/sys/firmware/efi/efivars")
GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
SETUP_NAME = "FinnOS Setup"
LOADER = "\\" + BOOT_FILE.replace("/", "\\")
SHRINK_LOADER = "\\" + SHRINK_FILE.replace("/", "\\")


@dataclass(frozen=True)
class Entry:
    number: str
    name: str
    path: str

    @property
    def partition(self) -> str:
        match = re.search(r"HD\(\d+,GPT,([0-9a-fA-F-]{36}),", self.path)
        return match.group(1).lower() if match else ""


@dataclass(frozen=True)
class Startup:
    entries: tuple[Entry, ...]
    order: str
    current: str
    next: str

    def setup_entries(self, partition: str) -> list[Entry]:
        return [entry for entry in self.entries if entry.name == SETUP_NAME and entry.partition == partition]


def is_uefi() -> bool:
    return EFIVARS.is_dir()


def is_secure_boot_on() -> bool:
    try:
        return (EFIVARS / f"SecureBoot-{GLOBAL}").read_bytes()[4:5] == b"\x01"
    except FileNotFoundError:
        return False


def parse(text: str) -> Startup:
    entries = tuple(
        Entry(number.upper(), name, path)
        for number, name, path in re.findall(r"^Boot([0-9A-Fa-f]{4})[* ] ?([^\t\n]*)(?:\t(.*))?$", text, re.MULTILINE)
    )

    def value(name: str) -> str:
        match = re.search(rf"^{name}: (.*)$", text, re.MULTILINE)
        return match.group(1).strip() if match else ""

    return Startup(entries, value("BootOrder"), value("BootCurrent"), value("BootNext"))


def read() -> Startup:
    return parse(run("efibootmgr", "-v"))


def is_setup_selected(partition: str) -> bool:
    startup = read()
    return startup.next.upper() in {entry.number for entry in startup.setup_entries(partition)}


def select_setup(disk: str, number: int, partition: str, loader: str = LOADER) -> None:
    """Starts setup once. The usual order stays, so the same system starts again if setup does not run."""
    before = read()
    if not before.setup_entries(partition):
        run("efibootmgr", "--create-only", "--disk", disk, "--part", str(number), "--label", SETUP_NAME, "--loader", loader)
    entries = read().setup_entries(partition)
    if len(entries) != 1:
        raise SetupError("The firmware of this PC did not save the startup entry.")
    run("efibootmgr", "--bootnext", entries[0].number)
    after = read()
    if after.order != before.order or after.next.upper() != entries[0].number:
        raise SetupError("The firmware of this PC did not accept the one-time startup.")


def _remove(entry: Entry, startup: Startup) -> None:
    if startup.next.upper() == entry.number:
        run("efibootmgr", "--delete-bootnext")
    run("efibootmgr", "--bootnum", entry.number, "--delete-bootnum")


def remove_setup(partition: str) -> None:
    startup = read()
    for entry in startup.setup_entries(partition):
        _remove(entry, startup)


def remove_finnos(esp: str) -> None:
    """The entry FinnOS made for itself. Its loader is on this boot partition, in the folder that Undo deletes."""
    startup = read()
    for entry in startup.entries:
        if entry.partition == esp and "\\efi\\finnos\\" in entry.path.lower():
            _remove(entry, startup)


def set_order(order: str) -> None:
    if order:
        run("efibootmgr", "--bootorder", order)
    else:
        run("efibootmgr", "--delete-bootorder")
    if read().order.upper() != order.upper():
        raise SetupError("The firmware of this PC did not accept the startup order.")


def put_first(number: str, order: str) -> None:
    set_order(",".join([number, *[other for other in order.split(",") if other and other.upper() != number]]))


def is_first(number: str) -> bool:
    return read().order.upper().split(",")[0] == number


def is_setup_first(partition: str) -> bool:
    return any(is_first(entry.number) for entry in read().setup_entries(partition))


def put_setup_first(partition: str) -> None:
    startup = read()
    for entry in startup.setup_entries(partition):
        put_first(entry.number, startup.order)


def restore_order(numbers: set[str], order: str) -> None:
    """Puts back the order from before the shrink. If something else changed it since, only our entry goes."""
    now = read().order.upper().split(",")
    if not numbers & set(now):
        return
    rest = [number for number in now if number not in numbers]
    before = order.upper().split(",") if order else []
    set_order(order if rest == [number for number in before if number not in numbers] else ",".join(rest))


def restore_next(numbers: set[str], number: str) -> None:
    """Puts back the one-time startup from before the shrink, unless something else has chosen one since."""
    startup = read()
    now = startup.next.upper()
    if now and now not in numbers:
        return
    if number and number.upper() in {entry.number for entry in startup.entries}:
        run("efibootmgr", "--bootnext", number)
    elif now:
        run("efibootmgr", "--delete-bootnext")
