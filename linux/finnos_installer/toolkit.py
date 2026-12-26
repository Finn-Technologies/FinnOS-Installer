"""Decides which toolkit draws the app."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Mapping

GTK = "gtk"
QT = "qt"
TOOLKITS = (GTK, QT)
OVERRIDE = "FINNOS_INSTALLER_TOOLKIT"

QT_DESKTOPS = {"kde", "plasma", "lxqt", "deepin", "dde", "ukui", "lomiri", "trinity", "tde", "liri", "hawaii", "theta"}

# Imports the same things the app does. A broken or partial install fails here and not in the user's face.
PROBES = {
    GTK: (
        "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1'); "
        "from gi.repository import Adw; assert Adw.MINOR_VERSION >= 6 or Adw.MAJOR_VERSION > 1"
    ),
    QT: (
        "from PySide6.QtCore import QCoreApplication, QUrl; from PySide6.QtQml import QQmlComponent, QQmlEngine; "
        "import PySide6.QtQuickControls2, PySide6.QtWidgets; a = QCoreApplication([]); e = QQmlEngine(); "
        "p = e.importPathList(); import os; "
        "assert all(any(os.path.exists(os.path.join(d, m, 'qmldir')) for d in p) for m in "
        "('org/kde/kirigami', 'org/kde/kirigamiaddons/formcard', 'org/kde/desktop'))"
    ),
}


class ToolkitMissing(Exception):
    pass


def preferred(env: Mapping[str, str]) -> str:
    """Qt on desktops built with Qt, GTK on all others and when it is unclear."""
    names = env.get("XDG_CURRENT_DESKTOP") or env.get("XDG_SESSION_DESKTOP") or env.get("DESKTOP_SESSION") or ""
    words = {name.strip().lower() for name in names.split(":")}
    if words & QT_DESKTOPS:
        return QT
    if not names and env.get("KDE_FULL_SESSION", "").lower() == "true":
        return QT
    return GTK


def works(toolkit: str) -> bool:
    try:
        run = subprocess.run([sys.executable, "-c", PROBES[toolkit]], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return run.returncode == 0


def choose(asked: str | None, env: Mapping[str, str], available: Callable[[str], bool] = works) -> str:
    """The toolkit to use. A choice made by hand is tried first, then the desktop's own, then the other one."""
    wanted = asked or env.get(OVERRIDE, "").lower()
    first = wanted if wanted in TOOLKITS else preferred(env)
    second = GTK if first == QT else QT
    for toolkit in (first, second):
        if available(toolkit):
            return toolkit
    raise ToolkitMissing(
        "FinnOS Installer needs GTK 4 with libadwaita 1.6 or newer, or Qt 6 with PySide6 and Kirigami. Neither is installed."
    )
