"""python3 -m installer.system.vo_screen: the VO screen on the printer's touchscreen.

It exits with UNSUPPORTED_PANEL for a panel it doesn't draw for, which its service doesn't retry, and non-zero when the
touchscreen can't be opened, which its service retries up to its start limit. Either way the fallback then hands the
touchscreen to QIDI's app.
"""
from __future__ import annotations

import logging
import os
import sys

from .app import UNSUPPORTED_PANEL, App, Display, UnsupportedPanel, run
from .display_settings import Backlight
from .screens import tabs
from .session import Session
from .system import StatusService

LOG = logging.getLogger("vo_screen")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        display = Display.open()
    except UnsupportedPanel as exc:
        LOG.error("The VO screen can't draw on this touchscreen: %s", exc)
        return UNSUPPORTED_PANEL
    except OSError as exc:
        LOG.error("The VO screen can't use the touchscreen: %s", exc)
        return 1
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_write, False)

    def changed() -> None:
        try:
            os.write(wake_write, b"!")
        except BlockingIOError:
            pass  # already woken

    session = Session(on_change=changed)
    system = StatusService(on_change=changed)
    app = App(session, system, tabs, backlight=Backlight(), wake=changed)
    session.start()
    system.start()
    try:
        run(app, display, wake_read)
    finally:
        system.close()
        session.close()
        display.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
