"""The engine as the app sees it: a download as the user, and a helper that polkit starts as root."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from . import download
from .model import Cancelled, Choice, Report, SetupError, Situation, State, Step

log = logging.getLogger(__name__)
HELPER = "/usr/lib/finnos-installer/finnos-installer-helper"
DISMISSED = 126
NOT_ALLOWED = 127


class Client:
    def __init__(self, system: str):
        self.system = system
        self._report: Report | None = None

    def _call(
        self,
        area: str,
        command: str,
        request: dict[str, Any] | None = None,
        progress: Callable[[Step, float | None], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        try:
            helper = subprocess.Popen(
                ["pkexec", "--disable-internal-agent", HELPER, area, command],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
        except FileNotFoundError:
            raise SetupError("polkit is not installed, so this app cannot ask for permission.") from None
        ended = threading.Event()
        if cancel:
            threading.Thread(target=self._cancel, args=(helper, cancel, ended), daemon=True).start()
        try:
            helper.stdin.write(json.dumps(request or {}) + "\n")
            helper.stdin.flush()
        except BrokenPipeError:
            pass
        last: dict[str, Any] = {}
        try:
            for line in helper.stdout:
                last = json.loads(line)
                if "step" in last and progress:
                    progress(Step(last["step"]), last["fraction"])
        finally:
            code = helper.wait()
            ended.set()
            try:
                helper.stdin.close()
            except BrokenPipeError:
                pass
        if last.get("cancelled") or code == DISMISSED:
            raise Cancelled
        if "error" in last:
            raise SetupError(last["error"])
        if "result" in last:
            return last["result"]
        if code == NOT_ALLOWED:
            raise SetupError("This app did not get permission to change the disk. Nothing was changed.")
        raise SetupError(
            "The part of this app that works on the disk stopped unexpectedly. Open the app again to see what is left to do."
        )

    @staticmethod
    def _cancel(helper: subprocess.Popen, cancel: threading.Event, ended: threading.Event) -> None:
        while not ended.is_set():
            if cancel.wait(0.2):
                try:
                    helper.stdin.write("cancel\n")
                    helper.stdin.flush()
                except (OSError, ValueError):
                    pass
                return

    def situation(self) -> Situation:
        found = self._call("check", "status")
        self._report = Report.from_dict(found["report"]) if found["report"] else None
        situation = Situation.from_dict(found["situation"])
        if situation.log:
            file = download.folder() / "install.log"
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(situation.log, encoding="utf-8")
            situation = replace(situation, log=str(file))
        return situation

    def check(self) -> Report:
        """What `situation` found. The helper looks at both at once."""
        if self._report is None:
            self.situation()
        if self._report is None:
            raise SetupError("An earlier setup is not finished. Open the app again.")
        report, self._report = self._report, None
        return report

    def prepare(
        self,
        report: Report,
        choice: Choice,
        progress: Callable[[Step, float | None], None],
        cancel: threading.Event,
    ) -> None:
        image = download.download(self.system, lambda fraction: progress(Step.DOWNLOAD, fraction), cancel)
        request = {"source": choice.source.part, "size": choice.size, "image": str(image)}
        self._call("change", "prepare", request, progress, cancel)

    def restart(self) -> None:
        situation = self.situation()
        if situation.state is not State.RESTART:
            raise SetupError("FinnOS is not ready to install.")
        if not situation.selected:
            self._call("change", "select")
        self._systemctl("reboot")

    def restart_to_firmware(self) -> None:
        self._systemctl("reboot", "--firmware-setup")

    @staticmethod
    def _systemctl(*words: str) -> None:
        done = subprocess.run(["systemctl", *words], capture_output=True, text=True, check=False)
        if done.returncode:
            log.error("%s", done.stderr)
            raise SetupError("The PC could not be restarted from here. Restart it yourself.")

    def finish(self, confirmed: bool) -> None:
        self._call("change", "finish", {"confirmed": confirmed})
        download.forget()

    def undo(self, confirmed: bool) -> None:
        self._call("change", "undo", {"confirmed": confirmed})
