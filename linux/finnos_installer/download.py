"""Downloads the FinnOS image as the user, and picks up where an earlier try stopped."""

from __future__ import annotations

import hashlib
import http.client
import os
import shutil
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import release
from .model import GIB, Cancelled, SetupError

BLOCK = 1 << 20
STALL = 30


def folder() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache", "finnos-installer")


def _size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def _matches(path: Path, cancel: threading.Event) -> bool:
    if _size(path) != release.SIZE:
        return False
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(4 * BLOCK):
            if cancel.is_set():
                raise Cancelled
            digest.update(block)
    return digest.hexdigest() == release.SHA256


def download(system: str, progress: Callable[[float | None], None], cancel: threading.Event, url: str = release.URL) -> Path:
    target = folder() / release.FILE_NAME
    partial = target.with_name(target.name + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    progress(None)
    if target.exists():
        if _matches(target, cancel):
            return target
        target.unlink()
    missing = release.SIZE - _size(partial)
    if shutil.disk_usage(target.parent).free < missing + GIB:
        raise SetupError(f"{system} needs {missing // GIB + 2} GB of free space for the download. Free up space, then try again.")

    while _size(partial) != release.SIZE:
        before = _size(partial)
        try:
            _fetch(url, partial, progress, cancel)
        except (OSError, http.client.HTTPException) as error:
            if isinstance(error, urllib.error.HTTPError) or _size(partial) <= before:
                raise SetupError("FinnOS could not be downloaded. Check the internet connection and try again.") from error
    progress(None)
    if not _matches(partial, cancel):
        partial.unlink()
        raise SetupError("The FinnOS download is damaged. Try again.")
    partial.replace(target)
    return target


def _fetch(url: str, partial: Path, progress: Callable[[float | None], None], cancel: threading.Event) -> None:
    done = _size(partial)
    if done > release.SIZE:
        partial.unlink()
        done = 0
    request = urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {})
    with urllib.request.urlopen(request, timeout=STALL) as response:
        resumed = response.status == 206
        done = done if resumed else 0
        with open(partial, "ab" if resumed else "wb") as file:
            while block := response.read(BLOCK):
                if cancel.is_set():
                    raise Cancelled
                done += len(block)
                if done > release.SIZE:
                    raise SetupError("The FinnOS download is not the expected file. Try again.")
                file.write(block)
                progress(done / release.SIZE)
    if done < release.SIZE:
        raise ConnectionError("The connection ended early")


def forget() -> None:
    for name in (release.FILE_NAME, release.FILE_NAME + ".part"):
        (folder() / name).unlink(missing_ok=True)
