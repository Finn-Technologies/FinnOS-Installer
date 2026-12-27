"""The words and rows on each page, the same for both toolkits. docs/design.md has the exact wording."""

from __future__ import annotations

from dataclasses import dataclass, replace

from . import release
from .model import GIB, MIB, SETUP_SIZE, Choice, Part, PartKind, Report, Situation, Source, State, Step


def size(value: int) -> str:
    if value >= GIB or value == 0:
        return f"{value / GIB:.1f}".removesuffix(".0") + " GB"
    return f"{value / MIB:.0f} MB"


def join(names: list[str], last: str = "and") -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {last} {names[-1]}"


@dataclass(frozen=True)
class Notice:
    """`kind` is info, success, warning or error."""

    kind: str
    title: str
    text: str = ""


@dataclass(frozen=True)
class Row:
    icon: str
    title: str
    detail: str = ""
    state: str = ""
    state_name: str = ""
    firmware_help: bool = False


@dataclass(frozen=True)
class CheckView:
    title: str
    detail: str
    summary: Notice
    rows: list[Row]
    checking: bool = False
    can_continue: bool = False
    can_repeat: bool = False


def check_view(system: str, report: Report | None = None, problem: str = "") -> CheckView:
    title = f"Install FinnOS next to {system}"
    detail = f"{system}, your apps and your files stay where they are."
    if problem:
        return CheckView(title, detail, Notice("error", "This PC could not be checked", problem), [], can_repeat=True)
    if report is None:
        return CheckView(title, detail, Notice("info", "Checking this PC"), [], checking=True)

    rows = [
        Row(
            check.key,
            check.title,
            check.detail,
            "success" if check.passed else "error",
            "Ready" if check.passed else "Needs attention",
            check.firmware_help and not check.passed,
        )
        for check in report.checks
    ]
    usable = report.usable_sources
    if usable:
        most = max(source.limits.maximum for source in usable)
        rows.append(Row("space", "Free space", f"Up to {size(most)} for FinnOS", "success", "Ready"))
    elif report.ready:
        rows.append(Row("space", "Free space", "No space on this disk can be used safely.", "warning", "Needs attention"))
    # Problems come first, so they are visible without scrolling.
    rows.sort(key=lambda row: row.state == "success")

    if not report.ready:
        text = "Fix the items below to continue. Nothing on this PC has changed."
        summary = Notice("warning", "This PC is not ready yet", text)
    elif not usable:
        text = "Next shows why, and what you can do about it. Nothing on this PC has changed."
        summary = Notice("warning", "FinnOS needs space on this disk", text)
    else:
        summary = Notice("success", "This PC is ready", "Next, choose how much space FinnOS gets.")
    return CheckView(title, detail, summary, rows, can_continue=report.ready, can_repeat=not report.can_install)


@dataclass(frozen=True)
class SourceRow:
    title: str
    detail: str
    icon: str
    usable: bool
    selected: bool


@dataclass(frozen=True)
class SpaceView:
    """Everything on the page that stays the same while the slider moves."""

    title: str
    detail: str
    disk_name: str
    disk_size: str
    sources: list[SourceRow]
    problem: Notice | None = None
    range: str = ""
    minimum: int = 0
    maximum: int = 0


@dataclass(frozen=True)
class SpaceUse:
    """What the chosen size means. `parts` go into the disk bar in this order."""

    parts: list[Part]
    summary: str
    gigabytes: int = 0
    keeps_title: str = ""
    keeps_detail: str = ""
    keeps: str = ""


def _source_row(report: Report, source: Source, selected: bool) -> SourceRow:
    if source.shrinks:
        part = report.system_part
        detail = source.problem or f"{size(source.free)} free. Its {source.filesystem} file system " + (
            "shrinks during the restart." if source.offline else f"can shrink while {report.system} runs."
        )
        if source.extra and not source.problem:
            detail += f" The {size(source.extra)} of unallocated space after it is used first."
        return SourceRow(f"Shrink {report.system}", detail, part.icon, source.usable, selected)
    area = next(part for part in report.parts if part.key == source.part)
    detail = source.problem or "No partition has to shrink."
    if not source.problem and not source.limits.possible:
        detail = f"FinnOS needs {size(source.limits.minimum + SETUP_SIZE)} here, with the space for setup."
    return SourceRow(f"Use {size(area.size)} of unallocated space", detail, "unallocated", source.usable, selected)


def space_view(report: Report, chosen: Source | None) -> SpaceView:
    # A single usable place needs no question.
    rows = [_source_row(report, source, source == chosen) for source in report.sources]
    title = "Choose space for FinnOS"
    if chosen is None:
        return SpaceView(
            title,
            "FinnOS needs its own space on this disk.",
            report.disk_name,
            size(report.disk_size),
            rows,
            Notice("warning", "No space can be used safely", report.advice),
        )
    detail = (
        f"The space comes from free space on the {report.system} drive."
        if chosen.shrinks
        else "The space comes from unallocated space on this disk."
    )
    limits = chosen.limits
    return SpaceView(
        title,
        detail,
        report.disk_name,
        size(report.disk_size),
        rows if len(rows) > 1 else [],
        range=f"From {size(limits.minimum)} to {size(limits.maximum)}",
        minimum=limits.minimum // GIB,
        maximum=limits.maximum // GIB,
    )


def space_use(report: Report, choice: Choice | None) -> SpaceUse:
    """FinnOS always goes to the end of the space it comes from."""
    left = {part.key: part.size for part in report.parts}
    after = ""
    if choice:
        after = choice.source.part
        left[after] -= choice.shrinks_by if choice.source.shrinks else choice.size
        if choice.source.shrinks and choice.source.extra:
            after = report.parts[-1].key
            left[after] -= min(choice.size, choice.source.extra)

    parts: list[Part] = []
    small = 0
    for part in report.parts:
        rest = left[part.key]
        if part.kind is PartKind.SMALL or (part.kind is PartKind.FREE and rest < GIB):
            small += rest
        else:
            parts.append(replace(part, size=rest))
        if part.key == after:
            parts.append(Part("finnos", "FinnOS", choice.size, PartKind.FINNOS, "disk"))
    if small:
        parts.append(Part("small", "System partitions", small, PartKind.SMALL))
    summary = ", ".join(f"{part.name} {size(part.size)}" for part in parts)
    if choice is None:
        return SpaceUse(parts, summary)

    keeps = left[report.system_part.key]
    if choice.source.shrinks:
        detail = (
            f"{size(choice.source.free - choice.shrinks_by)} of it stays free. "
            f"Setup also borrows {size(SETUP_SIZE)} until FinnOS is installed."
        )
    else:
        detail = f"It is not changed. Setup also uses {size(SETUP_SIZE)} of the unallocated space until FinnOS is installed."
    return SpaceUse(parts, summary, choice.size // GIB, f"{report.system} keeps", detail, size(keeps))


@dataclass(frozen=True)
class ReviewView:
    title: str
    detail: str
    rows: list[Row]
    warning: Notice


def review_view(report: Report, choice: Choice) -> ReviewView:
    system = report.system
    before = report.system_part.size
    if choice.shrinks_by:
        change = (
            f"Shrinks from {size(before)} to {size(before - choice.shrinks_by)}. "
            f"Setup also borrows {size(SETUP_SIZE)} until FinnOS is installed."
        )
    else:
        change = (
            f"Keeps its {size(before)}. FinnOS uses unallocated space, and setup uses {size(SETUP_SIZE)} "
            "more of it until FinnOS is installed."
        )
    rows = [
        Row(report.system_part.icon, system, change),
        Row(
            "download",
            "FinnOS",
            f"Version {release.VERSION} is downloaded ({size(release.SIZE)}) "
            f"and installed in its own {size(choice.size)} partition.",
        ),
        Row(
            "startup",
            "Startup",
            f"A menu lets you choose FinnOS or {system} each time the PC starts. FinnOS starts after 10 seconds.",
        ),
    ]
    if others := report.other_systems:
        rows.append(Row("other", join(others), "The partitions of other systems on this disk are not changed."))
    if choice.shrinks_by and choice.source.offline:
        rows.insert(
            1,
            Row(
                "restart",
                "During the restart",
                f"The PC restarts more than once and makes {system} smaller before it installs FinnOS. "
                f"{system} cannot start until that is done.",
            ),
        )
        warning = Notice(
            "warning",
            "Back up your files and keep the PC plugged in",
            f"Setup keeps {system} and your files, and continues by itself after a power cut. "
            "A failing drive can still cause data loss.",
        )
        return ReviewView("Review the changes", "You can undo everything until FinnOS is installed.", rows, warning)
    return ReviewView(
        "Review the changes",
        "You can undo everything until FinnOS is installed.",
        rows,
        Notice(
            "warning",
            "Back up your files first",
            f"Setup keeps {system} and your files, but a power cut or a failing drive during a disk change "
            "can still cause data loss.",
        ),
    )


@dataclass(frozen=True)
class ProgressView:
    title: str
    detail: str
    rows: list[Row]
    problem: Notice | None = None
    can_cancel: bool = False


def progress_view(system: str, step: Step, problem: str = "", offline: bool = False) -> ProgressView:
    names = [
        ("download", "Download and verify FinnOS"),
        ("space", f"Make space next to {system}"),
        ("disk", "Create the FinnOS partition"),
        ("copy", "Copy setup files"),
        ("restart", "Prepare the restart"),
    ]
    rows = []
    for index, (icon, name) in enumerate(names):
        # The disk only changes during the restart, so these steps are not part of the preparation.
        if offline and index in (Step.SPACE, Step.PARTITION):
            continue
        if index < step:
            state = ("success", "Done")
        elif index > step:
            state = ("waiting", "Waiting")
        else:
            state = ("error", "Failed") if problem else ("running", "Running")
        rows.append(Row(icon, name, "", *state))
    if step is Step.DOWNLOAD:
        detail = "Nothing on the disk layout changes until the download is verified."
    else:
        detail = "Keep the PC on. This can take several minutes."
    if problem:
        return ProgressView("FinnOS could not be prepared", "", rows, Notice("error", "Setup stopped", problem))
    return ProgressView("Preparing FinnOS", detail, rows, can_cancel=step is Step.DOWNLOAD)


@dataclass(frozen=True)
class StatusView:
    icon: str
    title: str
    detail: str
    primary: str = ""
    secondary: str = ""
    notice: Notice | None = None
    log: str = ""


def status_view(situation: Situation, problem: str = "") -> StatusView:
    system = situation.system
    undo_gives = f"gives the space back to {system}" if situation.shrunk else "leaves the space unallocated again"
    finish_gives = f"gives {size(SETUP_SIZE)} back to {system}" if situation.shrunk else "frees the space they used"
    match situation.state:
        case State.RESTART:
            view = StatusView(
                "restart",
                "Restart to install FinnOS",
                f"Save your work, plug the PC in, then restart. The PC restarts more than once. It makes {system} smaller, "
                f"then installs FinnOS by itself. {system} cannot start until it is smaller."
                if situation.offline
                else "Save your work, then restart. FinnOS installs by itself and the PC restarts again when it is done. "
                f"If anything goes wrong, {system} starts as usual.",
                "Restart now",
                "Undo",
            )
        case State.INSTALLED:
            view = StatusView(
                "success",
                "FinnOS is installed",
                f"Choose FinnOS or {system} each time the PC starts. Finish removes the temporary setup files and {finish_gives}.",
                "Finish",
            )
            if situation.message:
                view = replace(view, notice=Notice("warning", "Check your other systems", situation.message))
        case State.FAILED:
            view = StatusView(
                "error",
                "FinnOS was not installed",
                f"{system} is still in place. Undo removes the FinnOS partitions and {undo_gives}.",
                "Undo",
                notice=Notice("error", "Setup stopped", situation.message),
            )
        case State.UNCONFIRMED:
            view = StatusView(
                "warning",
                "Check whether FinnOS works",
                "Setup did not report how it ended. Restart and choose FinnOS in the boot menu. If it starts, come back "
                "here and keep it. If it does not start, or there is no menu, remove it to "
                + (f"give the space back to {system}." if situation.shrunk else "free its space."),
                "Keep FinnOS",
                "Remove FinnOS",
            )
        case _:
            view = StatusView(
                "warning",
                "Setup was interrupted",
                f"Undo removes what was prepared and {undo_gives}. Then you can start again.",
                "Undo",
            )
    if problem:
        view = replace(view, notice=Notice("error", "That did not work", problem))
    return replace(view, log=situation.log)


def finished_view() -> StatusView:
    return StatusView("success", "All done", "Restart whenever you want to try FinnOS.")


@dataclass(frozen=True)
class Question:
    title: str
    text: str
    action: str
    destructive: bool = False


def remove_question(system: str) -> Question:
    return Question(
        "Remove FinnOS?",
        f"FinnOS may be installed and working. Removing it deletes FinnOS and everything saved in it. {system} stays as it is.",
        "Remove",
        destructive=True,
    )


def firmware_question(system: str) -> Question:
    return Question(
        "Restart to firmware settings?",
        f"Save your work first. In the firmware settings, turn Secure Boot off, save, and start {system}. "
        "Then open FinnOS Installer again.",
        "Restart",
    )
