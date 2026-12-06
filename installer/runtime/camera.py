"""The camera's capture with nobody watching, and the camera entry Moonraker serves.

crowsnest's ustreamer captures every frame the camera sends, 10 to 15 a second, whether or not anyone watches, and
the USB camera driver's kernel worker spends 10 to 17% of a core on it at 720p and 1080p. package.yaml's
crowsnest_slowdown patch gives ustreamer --slowdown, which captures about one frame a second while no stream client is
connected. A stream client brings full capture back within a tenth of a second; a snapshot doesn't, and gets the last
frame captured, up to a second old. So:

- QIDI's camera entry in Moonraker's database names the snapshot-polling viewer (mjpegstreamer-adaptive), which would
  show a frame a second. Install switches it to the MJPEG stream viewer while it is still QIDI's, and records that in
  RECORD; uninstall switches it back while it is still as install left it.
- Moonraker's timelapse takes its frames as snapshots. vo_camera_keeper (run by vo-qidi-agent) holds a stream client
  while a print with timelapse on runs, so every frame is a fresh one.

crowsnest reads crowsnest.conf when it starts, so after install and uninstall it is restarted when the running
ustreamer's --slowdown differs from crowsnest.conf's. Nothing here fails an install or uninstall: a step Moonraker
didn't answer for is said, and the next install does it.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import klipper_cfg, printer_disruption
from .errors import InstallerError
from .fs_atomic import atomic_delete, atomic_write_text

SLOWDOWN = "--slowdown"
CONF = "config/crowsnest.conf"
SERVICE = "crowsnest"
RECORD = ".vo_camera_entry.json"  # in printer_data
QIDI_SERVICE = "mjpegstreamer-adaptive"
STREAM_SERVICE = "mjpegstreamer"
# QIDI's camera entry as every printer's database ships it; its other settings are the operator's.
QIDI_ENTRY = {
    "name": "qidi",
    "stream_url": "/webcam/?action=stream",
    "snapshot_url": "/webcam/?action=snapshot",
    "source": "database",
}
TIMEOUT_SECONDS = 5


# ---- crowsnest ------------------------------------------------------------------------------------------------------

def conf_slowdown(text: str) -> bool:
    """Whether a camera section of crowsnest.conf passes --slowdown to its streamer."""
    for line in text.splitlines():
        match = klipper_cfg.SECTION_RE.match(line)
        if match and match.group("name").strip().startswith("cam "):
            try:
                value = klipper_cfg.resolve_unique_option(text, match.group("name").strip(), "custom_flags").value
            except klipper_cfg.TargetResolutionError:
                continue
            if SLOWDOWN in value.split():
                return True
    return False


def running_slowdown(proc: Path = Path("/proc")) -> bool | None:
    """Whether a running ustreamer has --slowdown; None when no ustreamer runs."""
    found = None
    try:
        entries = list(proc.glob("[0-9]*/cmdline"))
    except OSError:
        return None
    for cmdline in entries:
        try:
            arguments = cmdline.read_bytes().split(b"\0")
        except OSError:
            continue
        if not arguments or os.path.basename(arguments[0].decode(errors="replace")) != "ustreamer":
            continue
        found = found or SLOWDOWN.encode() in arguments
    return found


def sync_crowsnest(paths, *, reporter, urlopen=urllib.request.urlopen, proc: Path = Path("/proc")) -> None:
    """Restart crowsnest when the running ustreamer's --slowdown differs from crowsnest.conf's."""
    try:
        wanted = conf_slowdown(klipper_cfg.read_text(paths.printer_data_root / CONF))
    except (OSError, UnicodeDecodeError):
        return
    running = running_slowdown(proc)
    if running is None or running == wanted:
        return
    try:
        # A restart during a print would leave the print's timelapse without frames for a few seconds.
        printer_disruption.ensure_no_print(paths, action="restart the camera")
        _post(paths, "/machine/services/restart", {"service": SERVICE}, urlopen=urlopen)
    except (InstallerError, OSError, urllib.error.URLError, ValueError) as exc:
        reporter.line(f"  The camera wasn't restarted ({getattr(exc, 'message', exc)}); it uses its new settings "
                      f"once crowsnest restarts.")
        return
    reporter.line("  Restarted the camera with its new settings.")


# ---- Moonraker's camera entry ---------------------------------------------------------------------------------------

def _url(paths, path: str) -> str:
    parts = urllib.parse.urlsplit(paths.moonraker_url)
    prefix = parts.path.removesuffix("/printer/objects/query")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, f"{prefix}{path}", "", ""))


def _post(paths, path: str, body: dict, *, urlopen) -> dict:
    request = urllib.request.Request(
        _url(paths, path), data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _webcams(paths, *, urlopen) -> list[dict] | None:
    """Moonraker's camera entries; None when its answer has none (an older Moonraker or another API)."""
    with urlopen(_url(paths, "/server/webcams/list"), timeout=TIMEOUT_SECONDS) as response:
        payload = json.loads(response.read().decode("utf-8"))
    webcams = (payload.get("result") or {}).get("webcams") if isinstance(payload, dict) else None
    if not isinstance(webcams, list):
        return None
    return [entry for entry in webcams if isinstance(entry, dict)]


def is_qidi_entry(entry: dict) -> bool:
    return all(entry.get(key) == value for key, value in QIDI_ENTRY.items()) and isinstance(entry.get("uid"), str)


def switch_entry(paths, *, reporter, urlopen=urllib.request.urlopen) -> None:
    """Serve QIDI's camera entry as the MJPEG stream, while it is still QIDI's snapshot-polling entry."""
    try:
        webcams = _webcams(paths, urlopen=urlopen)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        reporter.line(f"  The camera entry wasn't checked; Moonraker didn't answer ({exc}). The next install does it.")
        return
    entry = next((entry for entry in webcams or () if is_qidi_entry(entry)), None)
    if entry is None or entry.get("service") != QIDI_SERVICE:
        return
    record = paths.printer_data_root / RECORD
    # Recorded first: an install stopped between the two leaves a record uninstall checks against the entry.
    atomic_write_text(record, json.dumps({"uid": entry["uid"], "service": QIDI_SERVICE,
                                          "switched_to": STREAM_SERVICE}) + "\n")
    try:
        _post(paths, "/server/webcams/item", {"uid": entry["uid"], "service": STREAM_SERVICE}, urlopen=urlopen)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        reporter.line(f"  The camera entry wasn't changed; Moonraker didn't answer ({exc}). The next install does it.")
        return
    reporter.line("  Moonraker's camera entry now streams MJPEG, so viewers get full frame rate.")


def restore_entry(paths, *, reporter, urlopen=urllib.request.urlopen) -> None:
    """Put QIDI's camera entry back to the snapshot-polling viewer, while it is still as switch_entry left it."""
    record_path = paths.printer_data_root / RECORD
    if not record_path.is_file():
        return
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        uid, original, switched = record["uid"], record["service"], record["switched_to"]
    except (OSError, ValueError, KeyError, TypeError):
        atomic_delete(record_path)
        return
    try:
        webcams = _webcams(paths, urlopen=urlopen)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        reporter.line(f"  QIDI's camera entry wasn't put back; Moonraker didn't answer ({exc}). "
                      f"Its viewer is set in Fluidd's camera settings.")
        return
    entry = next((entry for entry in webcams or () if entry.get("uid") == uid), None)
    if entry is not None and is_qidi_entry(entry) and entry.get("service") == switched:
        try:
            _post(paths, "/server/webcams/item", {"uid": uid, "service": original}, urlopen=urlopen)
        except (OSError, urllib.error.URLError, ValueError) as exc:
            reporter.line(f"  QIDI's camera entry wasn't put back; Moonraker didn't answer ({exc}). "
                          f"Its viewer is set in Fluidd's camera settings.")
            return
        reporter.line("  Put QIDI's camera entry back.")
    atomic_delete(record_path)


def after_install(paths, *, reporter, urlopen=urllib.request.urlopen) -> None:
    sync_crowsnest(paths, reporter=reporter, urlopen=urlopen)
    switch_entry(paths, reporter=reporter, urlopen=urlopen)


def after_uninstall(paths, *, reporter, urlopen=urllib.request.urlopen) -> None:
    restore_entry(paths, reporter=reporter, urlopen=urlopen)
    sync_crowsnest(paths, reporter=reporter, urlopen=urlopen)
