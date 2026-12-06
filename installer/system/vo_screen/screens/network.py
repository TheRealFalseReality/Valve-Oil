"""Settings → Network: the printer's links and the Wi-Fi networks it sees, as Valve Oil UI's Network section shows them
(ui/src/components/settings/Network.tsx and wifi.ts), from the status service's GET api/wifi and POST api/wifi-scan.
Joining a network isn't offered yet, in either UI."""
from __future__ import annotations

from typing import Any, List, Mapping, Optional

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, INK_3, LINE, PINK, SURFACE

from ..app import Context, Screen
from ..session import Failed
from ..system import ServiceError, blocked_text, blockers
from ..ui import LEFT, RIGHT, Painter
from . import common

WIDTH = RIGHT - LEFT
ROW = 42
SECURITY = {"open": "Open", "wep": "WEP", "wpa": "Password", "enterprise": "Enterprise sign-in"}
SCAN_BLOCKED = {
    "scan_running": "A scan is running.",
    "no_wifi_adapter": "This printer has no Wi-Fi adapter.",
    "printing": "A print is running or paused. Wi-Fi isn't scanned until it finishes.",
    "printer_state_unknown": "Klipper hasn't said whether a print is running. Scanning is available once it does.",
}
JOIN_NOTE = "Joining a network isn't on the Valve Oil screen yet. To join one, switch to the QIDI screen."


def _record(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def bars(signal: Any) -> int:
    """wifiBars: signal bars, 0 to 4, from a level in dBm."""
    if not isinstance(signal, int):
        return 0
    return sum(signal >= floor for floor in (-85, -75, -65, -55))


def band(frequency: Any) -> Optional[str]:
    """wifiBand: the band a frequency in MHz is in."""
    if not isinstance(frequency, int):
        return None
    return "2.4" if frequency < 3000 else "5" if frequency < 5925 else "6"


def networks(scan: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """The networks with a name, the one the printer is on first, then the strongest."""
    found = [item for item in scan.get("networks") or () if isinstance(item, Mapping) and item.get("ssid")]
    return sorted(found, key=lambda item: (not item.get("current"), -(item.get("signal") if isinstance(
        item.get("signal"), int) else -1000)))


def link_text(link: Mapping[str, Any], ssid: str = "") -> str:
    if not link.get("up"):
        return "Not connected"
    address = link.get("address")
    if ssid:
        return f"Connected to {ssid}, at {address}" if address else f"Connected to {ssid}"
    return f"Connected, at {address}" if address else "Connected"


class Network(Screen):
    needs_klipper = False

    def __init__(self):
        self.asking = False
        self.error = ""

    def draw(self, p: Painter, ctx: Context) -> None:
        body = ctx.app.system.wifi()
        if not isinstance(body, Mapping):
            text = ("Asking the printer about its network…" if body is None
                    else "Valve Oil's status service isn't answering, so the network isn't shown.")
            p.line(LEFT, 70, 30, text, "body", INK_2, BG, width=WIDTH)
            return
        scan = _record(body.get("scan"))
        bottom = self._links(p, body, scan, 66)
        if body.get("adapter"):
            self._networks(p, scan, bottom + 12)
        scanning = self.asking or scan.get("state") == "scanning"
        note, color = JOIN_NOTE, INK_2
        if self.error:
            note, color = self.error, PINK
        elif scan.get("state") == "failed":
            note, color = f"The scan didn't finish: {scan.get('error') or 'no reason given'}", PINK
        elif not body.get("scan_allowed") and not scanning:
            note = blocked_text(blockers(body.get("blocked_by")), SCAN_BLOCKED,
                                other="Scanning isn't available now: {message}.")
        common.paragraph(p, LEFT, common.BOTTOM_Y + 4, WIDTH - 200, note, style="chip", color=color, line_height=22,
                         lines=2)
        scan_now = (lambda: self._scan(ctx)) if body.get("scan_allowed") and not scanning else None
        p.button(RIGHT - 180, common.BOTTOM_Y, 180, 58, "Scanning…" if scanning else "Scan", scan_now, icon="refresh")

    def _links(self, p: Painter, body: Mapping[str, Any], scan: Mapping[str, Any], y: float) -> float:
        rows = [("Wi-Fi", link_text(_record(body.get("wifi")), str(_record(scan.get("current")).get("ssid") or ""))
                 if body.get("adapter") else "This printer has no Wi-Fi adapter.")]
        ethernet = _record(body.get("ethernet"))
        if ethernet.get("present"):
            rows.append(("Ethernet", link_text(ethernet)))
        height = 40 + ROW * len(rows)
        p.card(LEFT, y, WIDTH, height)
        p.overline(LEFT + 16, y + 14, "Connection", SURFACE)
        for index, (name, text) in enumerate(rows):
            top = y + 34 + ROW * index
            p.line(LEFT + 16, top, ROW, name, "body_bold", INK, SURFACE)
            p.line(RIGHT - 16, top, ROW, text, "chip", INK_2, SURFACE, width=WIDTH - 160, align="right")
        return y + height

    def _networks(self, p: Painter, scan: Mapping[str, Any], y: float) -> None:
        height = common.BOTTOM_Y - 12 - y
        p.card(LEFT, y, WIDTH, height)
        p.overline(LEFT + 16, y + 14, "Wi-Fi networks", SURFACE)
        found = networks(scan)
        if not found:
            state = scan.get("state")
            text = ("Looking for networks…" if state == "scanning" else "The printer didn't find any Wi-Fi networks."
                    if state == "done" else "Scan to see the networks the printer can reach.")
            p.line(LEFT + 16, y + 36, 30, text, "chip", INK_2, SURFACE, width=WIDTH - 32)
            return
        for index, network in enumerate(found[:int((height - 40) // ROW)]):
            top = y + 34 + ROW * index
            if index:
                p.c.fill(LEFT + 16, top, WIDTH - 32, 1, LINE)
            details = [f"{band(network.get('frequency'))} GHz" if band(network.get("frequency")) else "",
                       SECURITY.get(str(network.get("security")), "")]
            detail = " · ".join(item for item in details if item)
            right = RIGHT - 16 - 30
            self._bars(p, bars(network.get("signal")), right + 6, top + ROW / 2 + 9)
            right -= 12 + p.line(right, top, ROW, detail, "chip", INK_3, SURFACE, align="right")
            if network.get("current"):
                right -= 12 + p.line(right, top, ROW, "Connected", "chip", AMBER, SURFACE, align="right")
            p.line(LEFT + 16, top, ROW, str(network.get("ssid")), "body", INK, SURFACE, width=right - LEFT - 28)

    @staticmethod
    def _bars(p: Painter, count: int, x: float, bottom: float) -> None:
        """Four signal bars, `count` of them lit, ending at `bottom`."""
        for index in range(4):
            height = 5 + 4 * index
            p.c.fill(x + 6 * index, bottom - height, 4, height, INK if index < count else LINE)

    def _scan(self, ctx: Context) -> None:
        self.asking, self.error = True, ""

        def answered(_: Any, error: Optional[ServiceError]) -> None:
            self.asking = False
            if error is not None:
                self.error = (blocked_text(error.blocked_by, SCAN_BLOCKED,
                                           other="Scanning isn't available now: {message}.") if error.blocked_by
                              else f"The scan couldn't start: {error}")

        ctx.app.system.post("wifi-scan", {}, answered)
