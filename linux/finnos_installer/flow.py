"""Moves between the pages. Both toolkits drive this class and draw the views it hands them."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any, Protocol

from . import content
from .model import GIB, Backend, Cancelled, Choice, Report, SetupError, Situation, Source, State, Step

log = logging.getLogger(__name__)


class Window(Protocol):
    def show(self, page: str, view: Any, back: bool) -> None:
        """Draw a page, or refresh it if it is already the one on screen."""

    def show_use(self, use: content.SpaceUse) -> None: ...

    def show_fraction(self, fraction: float | None) -> None: ...

    def show_busy(self, busy: bool) -> None: ...

    def ask(self, question: content.Question, accepted: Callable[[], None]) -> None: ...

    def post(self, action: Callable[[], None]) -> None:
        """Run `action` on the main thread. Safe to call from any thread."""

    def close(self) -> None: ...


class Flow:
    BACK = {"space": "check", "review": "space"}

    def __init__(self, backend: Backend, window: Window, system: str):
        self.backend = backend
        self.window = window
        self.system = system
        self.page = ""
        self.report: Report | None = None
        self.source: Source | None = None
        self.gigabytes = 0
        self.agreed = False
        self.situation_now: Situation | None = None
        self.step = Step.DOWNLOAD
        self.cancel_download = threading.Event()
        self.busy = False
        self._closing = False

    @property
    def can_go_back(self) -> bool:
        return self.page in self.BACK

    @property
    def choice(self) -> Choice | None:
        return Choice(self.source, self.gigabytes * GIB) if self.source else None

    # Check

    def check(self, back: bool = False) -> None:
        self._show("check", content.check_view(self.system), back)

        def work() -> tuple[Situation, Report | None]:
            situation = self.backend.situation()
            return situation, self.backend.check() if situation.state is State.NOT_STARTED else None

        self._run(work, self._checked, lambda text: self._show("check", content.check_view(self.system, problem=text)))

    def _checked(self, found: tuple[Situation, Report | None]) -> None:
        situation, report = found
        if report is None:
            self._show_status(situation)
            return
        self.report = report
        usable = report.usable_sources
        same = next((source for source in usable if self.source and source.part == self.source.part), None)
        kept = same is not None
        # Unallocated space first, because no partition has to change for it.
        self.source = same or max(usable, key=lambda source: (not source.shrinks, source.limits.maximum), default=None)
        if self.source:
            limits = self.source.limits
            wanted = self.gigabytes if kept else limits.suggested // GIB
            self.gigabytes = min(max(wanted, limits.minimum // GIB), limits.maximum // GIB)
        self._show("check", content.check_view(self.system, report))

    def restart_to_firmware(self) -> None:
        def restart() -> None:
            self._run(self.backend.restart_to_firmware, lambda _: None, failed)

        def failed(text: str) -> None:
            self._show("check", content.check_view(self.system, problem=text))

        self.window.ask(content.firmware_question(self.system), restart)

    # Choose space

    def choose_space(self, back: bool = False) -> None:
        self._show("space", content.space_view(self.report, self.source), back)
        self.window.show_use(content.space_use(self.report, self.choice))

    def choose_source(self, index: int) -> None:
        source = self.report.sources[index]
        if source == self.source or not source.usable:
            return
        self.source = source
        limits = source.limits
        self.gigabytes = min(max(self.gigabytes, limits.minimum // GIB), limits.maximum // GIB)
        self.choose_space()

    def choose_size(self, gigabytes: int) -> None:
        limits = self.source.limits
        gigabytes = min(max(gigabytes, limits.minimum // GIB), limits.maximum // GIB)
        if gigabytes != self.gigabytes:
            self.gigabytes = gigabytes
            self.window.show_use(content.space_use(self.report, self.choice))

    # Review

    def review(self, back: bool = False) -> None:
        self._show("review", content.review_view(self.report, self.choice), back)

    def back(self) -> None:
        if self.page == "review":
            self.choose_space(back=True)
        elif self.page == "space":
            self.check(back=True)

    # Progress

    def prepare(self) -> None:
        self.step = Step.DOWNLOAD
        self.cancel_download = threading.Event()
        self.busy = False
        self._show("progress", self._progress_view())
        self.window.show_fraction(0)
        cancel = self.cancel_download

        def progress(step: Step, fraction: float | None) -> None:
            self.window.post(lambda: self._progress(step, fraction))

        def work() -> Situation:
            self.backend.prepare(self.report, self.choice, progress, cancel)
            return self.backend.situation()

        def done(situation: Situation) -> None:
            self.busy = False
            self._show_status(situation)

        def failed(text: str) -> None:
            self.busy = False
            self._show("progress", self._progress_view(text))

        def cancelled() -> None:
            self.busy = False
            if self._closing:
                self.window.close()
            else:
                self.review(back=True)

        self._run(work, done, failed, cancelled)

    def _progress_view(self, problem: str = "") -> content.ProgressView:
        offline = self.choice.source.offline and self.choice.shrinks_by > 0
        return content.progress_view(self.system, self.step, problem, offline)

    def _progress(self, step: Step, fraction: float | None) -> None:
        if step is not self.step:
            self.step = step
            self.busy = step is not Step.DOWNLOAD
            self._show("progress", self._progress_view())
        self.window.show_fraction(fraction)

    def cancel(self) -> None:
        self.cancel_download.set()

    def may_close(self) -> bool:
        """False while the disk changes. During the download, closing cancels it first."""
        if self.busy:
            return False
        if self.page == "progress" and not self._closing:
            view = self._progress_view()
            if view.can_cancel and self._running:
                self._closing = True
                self.cancel_download.set()
                return False
        return not (self.page == "progress" and self._running)

    # Status

    def _show_status(self, situation: Situation, problem: str = "") -> None:
        if situation.state is State.NOT_STARTED:
            self.check()
            return
        self.situation_now = situation
        self._show("status", content.status_view(situation, problem))

    def primary(self) -> None:
        match self.situation_now.state:
            case State.RESTART:
                self._act(self.backend.restart, lambda: None)
            case State.INSTALLED:
                self._act(lambda: self.backend.finish(False), self._finished)
            case State.UNCONFIRMED:
                self._act(lambda: self.backend.finish(True), self._finished)
            case _:
                self._act(lambda: self.backend.undo(False), self.check)

    def secondary(self) -> None:
        if self.situation_now.state is State.UNCONFIRMED:
            self.window.ask(content.remove_question(self.system), lambda: self._act(lambda: self.backend.undo(True), self.check))
        else:
            self._act(lambda: self.backend.undo(False), self.check)

    def _finished(self) -> None:
        self._show("status", content.finished_view())

    def _act(self, work: Callable[[], None], done: Callable[[], None]) -> None:
        self._set_busy(True)
        shown = self.situation_now

        def attempt() -> tuple[str, Situation]:
            try:
                work()
                return "", shown
            except Cancelled:
                return "cancelled", shown
            except Exception as error:
                log.exception("The action failed")
                text = str(error) if isinstance(error, SetupError) else f"Something unexpected went wrong: {error}"
                # An action that failed partway can change what is still possible.
                return text, self.backend.situation()

        def after(result: tuple[str, Situation]) -> None:
            self._set_busy(False)
            text, situation = result
            if text == "cancelled":
                self._show_status(shown)
            elif text:
                self._show_status(situation, text)
            else:
                done()

        def failed(text: str) -> None:
            self._set_busy(False)
            self._show_status(shown, text)

        self._run(attempt, after, failed)

    # Plumbing

    _running = False

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.window.show_busy(busy)

    def _show(self, page: str, view: Any, back: bool = False) -> None:
        self.page = page
        self.window.show(page, view, back)

    def _run(
        self,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        failed: Callable[[str], None],
        cancelled: Callable[[], None] = lambda: None,
    ) -> None:
        self._running = True

        def finish(action: Callable[[], None]) -> None:
            def on_main() -> None:
                self._running = False
                action()

            self.window.post(on_main)

        def thread() -> None:
            try:
                result = work()
            except Cancelled:
                finish(cancelled)
            except SetupError as error:
                text = str(error)
                finish(lambda: failed(text))
            except Exception as error:
                log.exception("Unexpected error")
                text = f"Something unexpected went wrong: {error}"
                finish(lambda: failed(text))
            else:
                finish(lambda: done(result))

        threading.Thread(target=thread, daemon=True).start()
