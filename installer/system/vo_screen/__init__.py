"""The VO screen: Valve Oil's touchscreen app.

It reads and controls the printer only through Moonraker and the Klipper commands Valve Oil UI sends, with Valve Oil
UI's guards, and draws with the USB installer's drawing code (installer/runtime/touch_canvas.py and touch_ui.py).

    moonraker.py   one JSON-RPC connection to Moonraker's Unix socket, reconnected with backoff
    session.py     Klipper's model, status, and the data the screens fetch, kept current over that connection
    printer.py     what the printer has, from the objects and settings Klipper reports
    status.py      Klipper's status, merged as Valve Oil UI merges it
    job.py         the print and its start's stages
    box.py         QIDI Box slots and their commands
    gcode.py       the G-code Valve Oil UI builds
    controls.py    the actions, with Valve Oil UI's guards
    hooks.py       features drawn disabled until their backend exists
    ui.py          drawing helpers and the screen frame
    app.py         the screen stack, touches, and redraws
    screens/       one module per screen

Run it with `python3 -m installer.system.vo_screen`.
"""
