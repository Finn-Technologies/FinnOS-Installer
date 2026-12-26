"""What the pages work with. The engine and the preview data both produce these."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Any, Protocol

MIB = 1 << 20
GIB = 1 << 30

SETUP_SIZE = 3 * GIB
MINIMUM_FINNOS = 20 * GIB
PREFERRED_FINNOS = 64 * GIB
SYSTEM_RESERVE = 10 * GIB
ALIGNMENT = 2 * MIB


class SetupError(Exception):
    """A problem to show the user, with a message in plain words."""


class Cancelled(Exception):
    """The user stopped the download or did not give permission. Nothing on the disk changed."""


@dataclass(frozen=True)
class Check:
    key: str
    title: str
    detail: str
    passed: bool
    firmware_help: bool = False


class PartKind(StrEnum):
    SYSTEM = "system"
    OTHER_SYSTEM = "other"
    DATA = "data"
    SMALL = "small"
    FREE = "free"
    FINNOS = "finnos"


@dataclass(frozen=True)
class Part:
    """A piece of the disk, in disk order."""

    key: str
    name: str
    size: int
    kind: PartKind
    icon: str = ""


@dataclass(frozen=True)
class Limits:
    minimum: int
    maximum: int
    suggested: int

    @property
    def possible(self) -> bool:
        return self.maximum >= self.minimum


def limits_for(available: int) -> Limits:
    """`available` is what can be used without touching space that has to stay free."""
    maximum = max(0, (available - SETUP_SIZE - ALIGNMENT) // GIB * GIB)
    suggested = min(max(maximum // 2 // GIB * GIB, MINIMUM_FINNOS), PREFERRED_FINNOS)
    return Limits(MINIMUM_FINNOS, maximum, min(suggested, maximum))


@dataclass(frozen=True)
class Source:
    """Where the space can come from. `part` is the key of the partition or free area.

    `extra` is unallocated space at the end of the disk, right after a partition that can shrink. FinnOS would
    grow into it on its first start, so it is used first.
    """

    part: str
    shrinks: bool
    limits: Limits
    free: int = 0
    filesystem: str = ""
    problem: str = ""
    extra: int = 0
    offline: bool = False
    """The file system only shrinks while its system is not running, so it happens during the restart."""

    @property
    def usable(self) -> bool:
        return not self.problem and self.limits.possible


@dataclass(frozen=True)
class Report:
    system: str
    checks: list[Check]
    disk_name: str = ""
    disk_size: int = 0
    parts: list[Part] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    advice: str = ""

    @property
    def ready(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def usable_sources(self) -> list[Source]:
        return [source for source in self.sources if source.usable]

    @property
    def can_install(self) -> bool:
        return self.ready and bool(self.usable_sources)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Report:
        return cls(
            **{
                **data,
                "checks": [Check(**check) for check in data["checks"]],
                "parts": [Part(**{**part, "kind": PartKind(part["kind"])}) for part in data["parts"]],
                "sources": [Source(**{**source, "limits": Limits(**source["limits"])}) for source in data["sources"]],
            }
        )

    @property
    def system_part(self) -> Part:
        return next(part for part in self.parts if part.kind is PartKind.SYSTEM)

    @property
    def other_systems(self) -> list[str]:
        return [part.name for part in self.parts if part.kind is PartKind.OTHER_SYSTEM]


@dataclass(frozen=True)
class Choice:
    source: Source
    size: int

    @property
    def shrinks_by(self) -> int:
        return max(0, self.size - self.source.extra) if self.source.shrinks else 0


class State(StrEnum):
    NOT_STARTED = "not-started"
    RESTART = "restart"
    INSTALLED = "installed"
    FAILED = "failed"
    UNCONFIRMED = "unconfirmed"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True)
class Situation:
    """`shrunk` says if the space came from the system. `selected` says if setup is chosen for the next startup."""

    state: State
    system: str
    message: str = ""
    log: str = ""
    shrunk: bool = True
    selected: bool = True
    offline: bool = False
    """The system still has to become smaller during the restart."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Situation:
        return cls(**{**data, "state": State(data["state"])})


class Step(IntEnum):
    DOWNLOAD = 0
    SPACE = 1
    PARTITION = 2
    COPY = 3
    RESTART = 4


class Backend(Protocol):
    """Every call can block, so the flow makes them outside the main thread."""

    def situation(self) -> Situation: ...

    def check(self) -> Report: ...

    def prepare(
        self,
        report: Report,
        choice: Choice,
        progress: Callable[[Step, float | None], None],
        cancel: threading.Event,
    ) -> None: ...

    def restart(self) -> None: ...

    def restart_to_firmware(self) -> None: ...

    def finish(self, confirmed: bool) -> None: ...

    def undo(self, confirmed: bool) -> None: ...
