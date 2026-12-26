"""The app for KDE Plasma and other Qt desktops, built with Kirigami."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from . import APP_ID, APP_NAME, content, diskbar, system
from .flow import Flow
from .model import Backend

HERE = Path(__file__).parent


def plain(value: Any) -> Any:
    """Dataclasses as the maps and lists QML understands."""
    return json.loads(json.dumps(asdict(value)))


class Installer(QObject):
    """The flow as QML sees it."""

    shown = Signal(str, "QVariant", bool)
    useChanged = Signal()
    fractionChanged = Signal()
    busyChanged = Signal()
    asked = Signal("QVariant")
    closing = Signal()
    posted = Signal(object)

    def __init__(self, backend: Backend, system_name: str) -> None:
        super().__init__()
        self.flow = Flow(backend, self, system_name)
        self._use: dict[str, Any] = {"parts": [], "summary": "", "gigabytes": 0}
        self._fraction = -1.0
        self._busy = False
        self._accepted: Callable[[], None] | None = None
        self.posted.connect(lambda action: action())

    # Called by the flow

    def show(self, page: str, view: Any, back: bool) -> None:
        self.shown.emit(page, plain(view), back)

    def show_use(self, use: content.SpaceUse) -> None:
        self._use = plain(use)
        for part in self._use["parts"]:
            part["text"] = content.size(part["size"])
        self.useChanged.emit()

    def show_fraction(self, fraction: float | None) -> None:
        self._fraction = -1.0 if fraction is None else fraction
        self.fractionChanged.emit()

    def show_busy(self, busy: bool) -> None:
        self._busy = busy
        self.busyChanged.emit()

    def ask(self, question: content.Question, accepted: Callable[[], None]) -> None:
        self._accepted = accepted
        self.asked.emit(plain(question))

    def post(self, action: Callable[[], None]) -> None:
        self.posted.emit(action)

    def close(self) -> None:
        self.closing.emit()

    # Used by QML

    use = Property("QVariant", lambda self: self._use, notify=useChanged)
    fraction = Property(float, lambda self: self._fraction, notify=fractionChanged)
    busy = Property(bool, lambda self: self._busy, notify=busyChanged)
    logo = Property(str, lambda self: system.logo_name(), constant=True)
    appIcon = Property(QUrl, lambda self: QUrl.fromLocalFile(str(HERE / "assets" / f"{APP_ID}.png")), constant=True)
    barGap = Property(int, lambda self: diskbar.GAP, constant=True)
    barHeight = Property(int, lambda self: diskbar.HEIGHT, constant=True)
    labelWidth = Property(int, lambda self: diskbar.LABEL_WIDTH, constant=True)

    @Slot("QVariantList", float, result="QVariantList")
    def widths(self, sizes: list[float], width: float) -> list[float]:
        return diskbar.widths([int(size) for size in sizes], width)

    @Slot(int)
    def chooseSource(self, index: int) -> None:
        self.flow.choose_source(index)

    @Slot(int)
    def chooseSize(self, gigabytes: int) -> None:
        self.flow.choose_size(gigabytes)

    @Slot(str)
    def openLog(self, path: str) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    @Slot(bool)
    def answer(self, accepted: bool) -> None:
        action, self._accepted = self._accepted, None
        if accepted and action:
            action()

    @Slot(result=bool)
    def mayClose(self) -> bool:
        return self.flow.may_close()

    @Slot()
    def check(self) -> None:
        self.flow.check()

    @Slot()
    def checkAgainFromSpace(self) -> None:
        self.flow.check(back=True)

    @Slot()
    def restartToFirmware(self) -> None:
        self.flow.restart_to_firmware()

    @Slot()
    def chooseSpace(self) -> None:
        self.flow.choose_space()

    @Slot()
    def review(self) -> None:
        self.flow.review()

    @Slot()
    def back(self) -> None:
        self.flow.back()

    @Slot()
    def prepare(self) -> None:
        self.flow.prepare()

    @Slot()
    def cancel(self) -> None:
        self.flow.cancel()

    @Slot()
    def primary(self) -> None:
        self.flow.primary()

    @Slot()
    def secondary(self) -> None:
        self.flow.secondary()


def run(backend: Backend, system_name: str, start: Callable[[Flow], None]) -> int:
    # Plasma sets this style itself. LXQt and others do not, and would get plain Qt Quick controls.
    if "QT_QUICK_CONTROLS_STYLE" not in os.environ:
        QQuickStyle.setStyle("org.kde.desktop")
    # Qt only compares file dates to find outdated pages in its cache. Packages set those to a
    # fixed date, so after an update it would mix old and new pages, and crash.
    os.environ.setdefault("QML_DISK_CACHE", "aot")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("finnos-installer")
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(QIcon(str(HERE / "assets" / f"{APP_ID}.png")))
    installer = Installer(backend, system_name)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("installer", installer)
    engine.load(QUrl.fromLocalFile(str(HERE / "qml" / "Main.qml")))
    if not engine.rootObjects():
        return 1
    start(installer.flow)
    code = app.exec()
    # The window has to go before the object its bindings use.
    del engine
    return code
