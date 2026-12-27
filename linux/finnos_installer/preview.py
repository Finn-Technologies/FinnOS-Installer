"""A made-up PC, so every page can be seen without touching a disk. Start with --preview NAME."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import replace

from .model import (
    GIB,
    MIB,
    MINIMUM_FINNOS,
    SYSTEM_RESERVE,
    Cancelled,
    Check,
    Choice,
    Limits,
    Part,
    PartKind,
    Report,
    SetupError,
    Situation,
    Source,
    State,
    Step,
    limits_for,
)

PAGES = [
    "checking",
    "check",
    "not-ready",
    "space",
    "several",
    "no-space",
    "review",
    "offline-space",
    "offline-review",
    "offline-restart",
    "download",
    "disk",
    "stopped",
    "restart",
    "installed",
    "failed",
    "unconfirmed",
    "interrupted",
]

STATES = {
    "restart": Situation(State.RESTART, ""),
    "offline-restart": Situation(State.RESTART, "", offline=True),
    "installed": Situation(State.INSTALLED, "", log="/tmp/finnos-preview-install.log"),
    "failed": Situation(
        State.FAILED,
        "",
        "The partitions on the disk changed after FinnOS was prepared. Nothing was written.",
        "/tmp/finnos-preview-install.log",
    ),
    "unconfirmed": Situation(State.UNCONFIRMED, ""),
    "interrupted": Situation(State.INTERRUPTED, ""),
}


def _checks(system: str, ready: bool) -> list[Check]:
    secure_boot = "Off" if ready else "FinnOS is not signed for Secure Boot yet. Turn Secure Boot off in the firmware settings."
    power = "Plugged in" if ready else f"{system} does not report that this PC is plugged in. Plug it in before you continue."
    return [
        Check("processor", "Processor", "64-bit Intel or AMD", True),
        Check("memory", "Memory", "16 GB", True),
        Check("startup", "Startup mode", "UEFI", True),
        Check("security", "Secure Boot", secure_boot, ready, firmware_help=True),
        Check("encryption", "Drive encryption", "Off", True),
        Check("power", "Power", power, ready),
        Check("system", f"{system} drive", "No errors reported", True),
        Check("disk", "Disk layout", "Example NVMe SSD 1 TB", True),
        Check("boot", "Boot partition", "Ready", True),
    ]


def report(system: str, page: str) -> Report:
    disk = 954 * GIB
    small = [
        Part("esp", "EFI system partition", 600 * MIB, PartKind.SMALL),
        Part("reserved", "Reserved", 1 * GIB, PartKind.SMALL),
    ]
    if page in ("several", "no-space"):
        windows = Part("windows", "Windows", 300 * GIB, PartKind.OTHER_SYSTEM, "other")
        free = Part("free", "Unallocated", 128 * GIB if page == "several" else 12 * GIB, PartKind.FREE)
        taken = sum(part.size for part in small) + windows.size + free.size
        own = Part("root", system, disk - taken, PartKind.SYSTEM, "system")
        parts = [small[0], windows, small[1], own, free]
        area = Source("free", False, limits_for(free.size))
    else:
        own = Part("root", system, disk - sum(part.size for part in small), PartKind.SYSTEM, "system")
        parts = [*small, own]
        area = None

    if page == "no-space":
        shrink = Source(
            "root",
            True,
            Limits(MINIMUM_FINNOS, 0, 0),
            problem=f"{system} uses the XFS file system, which cannot shrink.",
        )
    else:
        unused = 612 * GIB if area is None else 264 * GIB
        offline = page.startswith("offline")
        shrink = Source("root", True, limits_for(unused - SYSTEM_RESERVE), unused, "ext4" if offline else "Btrfs", offline=offline)
    advice = (
        "FinnOS can use unallocated space on this disk. Delete or shrink a partition you do not need with a disk tool, "
        "leave at least 24 GB unallocated, then check again."
    )
    sources = [shrink, area] if area else [shrink]
    return Report(system, _checks(system, page != "not-ready"), "Example NVMe SSD 1 TB", disk, parts, sources, advice)


class PreviewBackend:
    """Pretends to be the engine. It never opens a device, runs a tool or restarts."""

    def __init__(self, system: str, page: str):
        self.system = system
        self.page = page
        self.state = STATES.get(page)
        if self.state:
            if self.state.log:
                with open(self.state.log, "w", encoding="utf-8") as file:
                    file.write("This is a preview. No setup ran on this PC.\n")
            self.state = replace(self.state, system=system)

    def situation(self) -> Situation:
        if self.page == "checking":
            time.sleep(3600)
        return self.state or Situation(State.NOT_STARTED, self.system)

    def check(self) -> Report:
        return report(self.system, self.page)

    def prepare(
        self,
        report: Report,
        choice: Choice,
        progress: Callable[[Step, float | None], None],
        cancel: threading.Event,
    ) -> None:
        hold = self.page in ("download", "disk")
        for tick in range(101):
            if self.page != "disk":
                progress(Step.DOWNLOAD, tick / 100)
            if self.page == "download" and tick == 42:
                cancel.wait()
            if cancel.wait(0.0 if hold else 0.03):
                raise Cancelled
        for step in (Step.SPACE, Step.PARTITION, Step.COPY, Step.RESTART):
            progress(step, None)
            if self.page == "stopped" and step is Step.PARTITION:
                raise SetupError(
                    "The disk changed while FinnOS was prepared. The changes were undone, and the disk is as it was before."
                )
            if self.page == "disk" and step is Step.COPY:
                progress(step, 0.63)
                time.sleep(3600)
            if not hold:
                time.sleep(1)
        self.state = Situation(State.RESTART, self.system, offline=choice.source.offline and choice.shrinks_by > 0)

    def restart(self) -> None:
        raise SetupError("This is a preview, so the PC does not restart.")

    restart_to_firmware = restart

    def finish(self, confirmed: bool) -> None:
        time.sleep(1)

    def undo(self, confirmed: bool) -> None:
        time.sleep(1)
        self.state = None
        self.page = "check"


def open_page(flow, page: str) -> None:
    """Click through to `page`, the way a user would."""
    targets = {
        "space": ["choose_space"],
        "several": ["choose_space"],
        "no-space": ["choose_space"],
        "review": ["choose_space", "review"],
        "offline-space": ["choose_space"],
        "offline-review": ["choose_space", "review"],
        "download": ["choose_space", "review", "prepare"],
        "disk": ["choose_space", "review", "prepare"],
        "stopped": ["choose_space", "review", "prepare"],
    }.get(page, [])
    flow.check()
    if not targets:
        return

    def advance() -> None:
        while flow.report is None:
            time.sleep(0.05)
        flow.window.post(lambda: [getattr(flow, name)() for name in targets])

    threading.Thread(target=advance, daemon=True).start()
