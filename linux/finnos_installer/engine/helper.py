"""The program polkit starts as root.

`check` only reads, and does not ask for a password. `change` does the rest. The request is one line of JSON on
standard input. Each line of the answer is a JSON object with `step`, `result`, `error` or `cancelled`.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import signal
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .. import system
from ..model import Cancelled, SetupError, State, Step
from . import tools
from .probe import Machine
from .setup import Engine, only_one

STATE = Path("/var/lib/finnos-installer")
LOCK = Path("/run/finnos-installer.lock")
SCRIPT = Path(__file__).resolve().parents[1] / "assets/finnos-setup.sh"
log = logging.getLogger(__name__)


def answer(**value: Any) -> None:
    # The app can be gone. Setup still has to end properly.
    with contextlib.suppress(OSError):
        os.write(1, (json.dumps(value) + "\n").encode())


class Request:
    """The app cancels by closing its end, which also happens when it crashes."""

    def __init__(self) -> None:
        line = b""
        while not line.endswith(b"\n"):
            byte = os.read(0, 1)
            if not byte:
                break
            line += byte
        self.data = json.loads(line or b"{}")
        self.committed = False
        self.inhibitor: subprocess.Popen | None = None

    def cancelled(self) -> bool:
        return not self.committed and bool(select.select([0], [], [], 0)[0])

    def commit(self) -> None:
        """From here on nothing outside may stop the work halfway."""
        self.committed = True
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            signal.signal(number, signal.SIG_IGN)
        reason = "The disk is being changed"
        what = "--what=shutdown:sleep:idle:handle-lid-switch"
        with contextlib.suppress(OSError):
            self.inhibitor = subprocess.Popen(
                ["systemd-inhibit", what, "--mode=block", "--who=FinnOS Installer", f"--why={reason}", "cat"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=tools.ENVIRONMENT,
            )

    def release(self) -> None:
        if self.inhibitor:
            self.inhibitor.stdin.close()
            self.inhibitor.wait()


def serve(command: str, request: Request, engine: Engine) -> dict[str, Any]:
    if command == "status":
        situation = engine.situation()
        report = engine.check() if situation.state is State.NOT_STARTED else None
        return {"situation": asdict(situation), "report": asdict(report) if report else None}

    if command == "prepare":
        last: list[Any] = [None, None]

        def progress(step: Step, fraction: float | None) -> None:
            # Data arrives in many small blocks. The app does not have to draw each one.
            if step == last[0] and fraction is not None and fraction < 1 and fraction - (last[1] or 0) < 0.005:
                return
            last[:] = [step, fraction]
            answer(step=int(step), fraction=fraction)

        data = request.data
        engine.prepare(str(data["source"]), int(data["size"]), Path(data["image"]), progress, request.cancelled, request.commit)
    else:
        request.commit()
        match command:
            case "select":
                engine.select()
            case "finish":
                engine.finish(request.data.get("confirmed") is True)
            case "undo":
                engine.undo(request.data.get("confirmed") is True)
    return {}


COMMANDS = {"check": ["status"], "change": ["prepare", "select", "finish", "undo"]}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(sys.argv) != 3 or sys.argv[2] not in COMMANDS.get(sys.argv[1], []):
        print("This program is started by FinnOS Installer.", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("This program needs root.", file=sys.stderr)
        return 2
    os.umask(0o077)
    os.chdir("/")
    request = Request()
    try:
        tools.private_mounts()
        engine = Engine(Machine(system.system_name()), STATE, SCRIPT)
        with only_one(LOCK):
            answer(result=serve(sys.argv[2], request, engine))
    except Cancelled:
        answer(cancelled=True)
    except SetupError as error:
        answer(error=str(error))
    except Exception as error:
        log.exception("Unexpected error")
        answer(error=f"Something unexpected went wrong: {error}")
    finally:
        request.release()
    return 0
