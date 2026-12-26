"""Starts the app with the toolkit that fits the desktop."""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import sys

from . import APP_NAME, preview, system, toolkit
from .client import Client


def main() -> int:
    parser = argparse.ArgumentParser(prog="finnos-installer", description=APP_NAME)
    parser.add_argument("--toolkit", choices=toolkit.TOOLKITS, help="use this toolkit and not the one for this desktop")
    parser.add_argument("--preview", choices=preview.PAGES, metavar="PAGE", help="show a page with made-up data")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if os.geteuid() == 0:
        print("Start FinnOS Installer as a normal user. It asks for permission when it needs it.", file=sys.stderr)
        return 1
    try:
        chosen = toolkit.choose(options.toolkit, os.environ)
    except toolkit.ToolkitMissing as error:
        print(error, file=sys.stderr)
        return 1
    name = system.system_name()
    app = importlib.import_module(f".{chosen}_app", __package__)
    if options.preview:
        return app.run(preview.PreviewBackend(name, options.preview), name, lambda flow: preview.open_page(flow, options.preview))
    return app.run(Client(name), name, lambda flow: flow.check())


if __name__ == "__main__":
    sys.exit(main())
