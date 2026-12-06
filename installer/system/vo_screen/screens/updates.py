"""Settings → Updates: the installed release, what is waiting, Check now, Update now, and uninstall, as Valve Oil UI's
Updates screen offers them (ui/src/screens/Updates.tsx, ui/src/components/updates/Uninstall.tsx), through the same
status-service actions. Automatic updates, their window, and the support bundle stay in Valve Oil UI."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Optional

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, PINK, SURFACE

from .. import updates
from ..app import Context, Screen
from ..fmt import ago
from ..session import Failed
from ..system import ServiceError, blocked_text, blockers, sentence
from ..ui import LEFT, RIGHT, Painter
from . import common

WIDTH = RIGHT - LEFT
CHECK_BLOCKED = {
    "check_running": "Valve Oil is checking for updates. Available once the check finishes.",
    "run_in_progress": "Available once the running update finishes.",
    "installer_busy": "Valve Oil is checking for updates or installing. Available once it finishes.",
    "installer_missing": "Valve Oil's installer is missing from the printer.",
}
UNINSTALL_BODY = (
    "Uninstall Valve Oil from this printer? It puts back everything Valve Oil changed in QIDI's files: QIDI's Fluidd, "
    "Klipper and Moonraker files, and QIDI's touchscreen app, which takes over this screen. It removes Valve Oil UI and "
    "turns automatic updates off. It also puts QIDI's firmware back on the boards that run Valve Oil's. Klipper and "
    "Moonraker restart several times while it runs, so the printer can't be used for up to ten minutes. Keep it "
    "powered on until it finishes.")


def _record(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _epoch(stamp: Any) -> Optional[float]:
    """An ISO 8601 UTC time as the status service writes it."""
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class Updates(Screen):
    needs_klipper = False

    def __init__(self):
        self.asking = ""  # the action asked for and not yet answered
        self.error = ""

    def draw(self, p: Painter, ctx: Context) -> None:
        status = ctx.app.system.status()
        if not isinstance(status, Mapping):
            text = ("Loading Valve Oil's status…" if status is None
                    else "Valve Oil's status service isn't answering, so updates aren't available.")
            p.line(LEFT, 70, 30, text, "body", INK_2, BG, width=WIDTH)
            return
        current = updates.update(status)
        now = updates.update_now(status, current)
        bottom = self._release(p, ctx, status, current, 66)
        note, color = self._note(status, now)
        if note:
            common.paragraph(p, LEFT, bottom + 12, WIDTH, note, style="chip", color=color, line_height=22, lines=3)
        check = _record(status.get("check_now"))
        checking = bool(_record(status.get("check")).get("running")) or self.asking == "check-now"
        buttons = [("Uninstall", lambda: ctx.app.push(Uninstall()), "danger small", None),
                   ("Checking…" if checking else "Check now",
                    (lambda: self._ask(ctx, "check-now")) if check.get("allowed") and not self.asking else None,
                    "normal", "refresh")]
        if now.offered:
            label = "Continue the update" if now.action == "continue" else "Update now"
            start = None
            if now.allowed and not self.asking:
                start = lambda: ctx.app.confirm(label, updates.confirm_text(status, now), label,  # noqa: E731
                                                lambda: self._ask(ctx, "update-now"))
            buttons.append((label, start, "primary", None))
        common.bottom_row(p, buttons)

    def _release(self, p: Painter, ctx: Context, status: Mapping[str, Any], current: Optional[updates.Update],
                 y: float) -> float:
        """The installed release, the update running or its result, what is waiting, and the last check; where the
        card ends."""
        release = _record(status.get("release"))
        installed = f"Valve Oil {release.get('installed') or 'unknown'}"
        if release.get("channel") == "dev":
            commit = str(release.get("commit") or "")[:7]
            installed += f" · Dev build {commit}" if commit else " · Dev build"
        lines = []  # (text, style, color)
        if current is not None and current.state == "running":
            lines.append((current.headline, "body_bold", AMBER))
            if current.step:
                lines.append((current.step, "chip", INK_2))
            lines.append((updates.DONT_POWER_OFF, "chip", INK_2))
        elif current is not None and current.state in ("failed", "interrupted"):
            lines.append((current.headline, "body_bold", PINK))
            if current.step:
                lines.append((f"It stopped at: {current.step}.", "chip", INK_2))
        waiting = updates.waiting(status)
        if waiting and not (current is not None and current.state == "running"):
            lines.append(("Waiting to install", "body_bold", INK))
            lines.extend((item, "chip", INK_2) for item in waiting[:3])
        elif not lines:
            lines.append(("Up to date", "body_bold", INK))
        lines.append((self._checked(ctx, status), "chip", INK_2))
        height = 68 + 30 * len(lines)
        p.card(LEFT, y, WIDTH, height)
        p.overline(LEFT + 16, y + 14, "Valve Oil", SURFACE)
        p.line(LEFT + 16, y + 36, 32, installed, "detail_now", INK, SURFACE, width=WIDTH - 32)
        for index, (text, style, color) in enumerate(lines):
            p.line(LEFT + 16, y + 72 + 30 * index, 28, text, style, color, SURFACE, width=WIDTH - 32)
        return y + height

    @staticmethod
    def _checked(ctx: Context, status: Mapping[str, Any]) -> str:
        check = _record(status.get("check"))
        if check.get("running"):
            return "Checking for updates…"
        last = _record(_record(status.get("check_now")).get("last"))
        if last.get("state") == "failed":
            error = str(last.get("error") or "")
            return f"The check for updates didn't finish: {error}" if error else "The check for updates didn't finish."
        if check.get("result") == "failed":
            message = str(check.get("message") or "")
            return f"The last check for updates failed: {message}" if message else "The last check for updates failed."
        at = _epoch(check.get("at"))
        return f"Last checked for updates {ago(at, ctx.now)}" if at is not None else "Not checked for updates yet"

    def _note(self, status: Mapping[str, Any], now: updates.UpdateNow) -> tuple:
        if self.error:
            return self.error, PINK
        if now.offered and not now.allowed:
            return blocked_text(now.blocked_by, updates.UPDATE_BLOCKED), INK_2
        check = _record(status.get("check_now"))
        if not check.get("allowed") and not _record(status.get("check")).get("running"):
            return blocked_text(blockers(check.get("blocked_by")), CHECK_BLOCKED), INK_2
        return "", INK_2

    def _ask(self, ctx: Context, action: str) -> None:
        self.asking, self.error = action, ""
        words = CHECK_BLOCKED if action == "check-now" else updates.UPDATE_BLOCKED
        failed = "The check couldn't start." if action == "check-now" else "Update now couldn't start."

        def answered(_: Any, error: Optional[ServiceError]) -> None:
            self.asking = ""
            if error is not None:
                self.error = (f"{failed} {blocked_text(error.blocked_by, words)}" if error.blocked_by
                              else f"{failed} {sentence(str(error))}")

        ctx.app.system.post(action, {}, answered)


class Uninstall(Screen):
    """Uninstall's confirmation, with Valve Oil UI's choice to undo the OS optimizations, on by default."""

    nav = "settings"
    temps = False
    needs_klipper = False

    def __init__(self):
        self.undo_optimizations = True
        self.asking = False
        self.started = False
        self.error = ""

    def title(self, ctx: Context) -> str:
        return "Uninstalling Valve Oil" if self.started else "Uninstall Valve Oil"

    def draw(self, p: Painter, ctx: Context) -> None:
        if self.started:
            common.paragraph(p, LEFT, 70, WIDTH, "Don't turn the printer off. QIDI's touchscreen app takes over this "
                                                 "screen when the uninstall finishes.", style="body")
            return
        bottom = common.paragraph(p, LEFT, 66, WIDTH, UNINSTALL_BODY, lines=8)
        p.chip(LEFT, bottom + 10, "Also undo the OS optimizations", self._toggle, on=self.undo_optimizations,
               icon="check" if self.undo_optimizations else None)
        status = ctx.app.system.status()
        uninstall = _record(status.get("uninstall")) if isinstance(status, Mapping) else {}
        note = self.error or ("" if uninstall.get("allowed") else
                              "Valve Oil's status service isn't answering." if isinstance(status, Failed) else
                              blocked_text(blockers(uninstall.get("blocked_by")), updates.UNINSTALL_BLOCKED)
                              if isinstance(status, Mapping) else "")
        if note:
            common.paragraph(p, LEFT, bottom + 62, WIDTH, note, style="chip", color=PINK if self.error else INK_2,
                             line_height=22, lines=2)
        start = (lambda: self._ask(ctx)) if uninstall.get("allowed") and not self.asking else None
        common.bottom_row(p, [("Back", ctx.app.back, "normal small", None), ("Uninstall", start, "danger", None)])

    def _toggle(self) -> None:
        self.undo_optimizations = not self.undo_optimizations

    def _ask(self, ctx: Context) -> None:
        self.asking, self.error = True, ""

        def answered(_: Any, error: Optional[ServiceError]) -> None:
            self.asking = False
            if error is None:
                self.started = True
            elif error.blocked_by:
                self.error = f"Uninstall couldn't start. {blocked_text(error.blocked_by, updates.UNINSTALL_BLOCKED)}"
            else:
                self.error = f"The uninstall couldn't be started: {error}"

        ctx.app.system.post("uninstall", {"keep_system_optimizations": not self.undo_optimizations}, answered)
