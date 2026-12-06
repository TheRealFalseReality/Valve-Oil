"""python3 -m installer.system.vo_screen: the VO screen on the printer's touchscreen.

It exits non-zero when the panel can't be drawn on or isn't one it draws for, so its service's restart limit and
fallback hand the touchscreen to QIDI's app.
"""
from __future__ import annotations

import logging
import os
import sys

from .app import App, Display, run
from .screens import tabs
from .session import Session

LOG = logging.getLogger("vo_screen")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        display = Display.open()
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
    app = App(session, tabs, wake=changed)
    session.start()
    try:
        run(app, display, wake_read)
    finally:
        session.close()
        display.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
