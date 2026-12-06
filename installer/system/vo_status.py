# vo:status-server
"""Valve Oil status and settings service for Fluidd and Valve Oil UI.

Reports the installed Valve Oil release, the printer's QIDI firmware, each board's firmware, and the work waiting for
the printer, from the pending-work status file the update check and update runs write, and switches automatic updates
on or off by writing or removing only the enrollment marker, and saves the update window and its timezone. "Update now" starts the installer's update-now run in its
own session, and "Uninstall" the installed bundle's uninstall; each records its result in files, so it finishes and is
reported even if this service restarts, or, for an uninstall, is removed. nginx authorizes every request through
Moonraker before it reaches this loopback-only server.

API, under nginx's /vo-status/ prefix (schema 1; see STATUS_SCHEMA):
  GET  api/status       the status
  POST api/auto-update  any of {"enabled": true|false, "experimental": true|false, "window": {"start": <hour>, "end": <hour>} | null,
                        "timezone": "<IANA name>"}; answers with the status. A timezone posted here is the browser's.
  POST api/update-now   {}; answers 202 with {"job": ...}, or 409 with {"error", "blocked_by"} when update_now.allowed
                        is false
  POST api/uninstall    {"keep_system_optimizations": true|false (optional, false)}; runs ~/valve-oil's uninstall
                        without questions, undoing the OS optimizations unless kept and then restarting the printer if
                        undoing them needs it; answers 202 with {"job": ...}, or 409 with {"error", "blocked_by"} when
                        uninstall.allowed is false
  GET  api/support-bundle  a zip of what a support issue needs (see support_bundle), named in Content-Disposition;
                        409 while another is being made
  GET  api/diagnostics  the last Diagnostics check (see Diagnostics)
  POST api/diagnostics  {"since": "all" | "day" | "start"}; starts a check of the printer's logs for Valve Oil's known
                        fault signatures and answers 202 with the check, or 409 while one runs
  POST api/klipper      {"use": "valve_oil"|"qidi", "source": "ui"|"console" (optional, "ui")}; records which Klipper
                        the launcher starts and restarts Klipper through Moonraker a moment after answering 202 with
                        {"klipper": ...}, or answers 409 with {"error", "blocked_by"} when it can't switch now
  POST api/screen       {"use": "valve_oil"|"qidi", "source": "ui"|"screen" (optional, "ui")}; starts the installer's
                        touchscreen switch (installer/runtime/screen_switch.py), which stops the touchscreen app that
                        runs, records the choice, and starts the chosen app, and answers 202 with {"job": ...}, or 409
                        with {"error", "blocked_by"} when it can't switch to that app now (screen.switch's reasons)
  POST api/check-now    {}; starts the installed bundle's update check, which only checks and publishes whether or not
                        automatic updates are on, and answers 202 with {"check_now": ...}, or 409 with {"error",
                        "blocked_by"} when check_now.allowed is false
  GET  api/wifi         the printer's network links and the last Wi-Fi scan (see the Wi-Fi body below)
  POST api/wifi-scan    {}; starts a Wi-Fi scan and answers 202 with the Wi-Fi body, or 409 with {"error", "blocked_by"}
                        when scan_allowed is false
  POST api/wifi-join    {"ssid": "<a network in the last scan>", "password": "<password>" (not for an open network)};
                        starts joining it and answers 202 with the Wi-Fi body, 400 for a network the last scan didn't
                        see, an enterprise or WEP network, or a missing or impossible password, or 409 with {"error",
                        "blocked_by"} when scan_allowed is false. The password goes into no answer or log.
  POST api/password     {"current": "<password>", "new": "<password>"}; changes the printer user's (qidi's) password
                        once the current one checks out, and answers 200 with {"changed": true}, or with {"error",
                        "code"}: 400 weak_password (shorter than 8 characters, QIDI's default, or with a colon or a
                        control character), 403 wrong_password, 409 password_change_running, 500 failed. The password
                        goes into no log, status, or support bundle.
POSTs need the X-Valve-Oil: status header and a JSON body, and a same-origin Origin when a browser sends one.

The status: {schema, updated_at, release: {installed, channel, commit}, printer: {id, name, firmware, target_firmware},
auto_update: {enabled, experimental, installed_build, available_build, source_checked, scheduled, window: {start, end} | null, timezone, timezone_source, in_window}, check: {at, result, message, next_at, running},
check_now: {allowed, blocked_by: [{code, message}], last: {state, started_at, finished_at, error} | null}, pending: [{kind, version, current, board,
reinstall, source_change, blocked_by: [{code, message}]}], boards: [{id, state, name, firmware, build, pinned, bootloader, report,
detail, checked_at, issue_url, waiting_for_firmware_update}], run: {id, kind, state, step, step_label, started_at,
finished_at, message, resumed, firmware_update, can_continue} | null, job: {id, kind, state, started_at, finished_at,
log, message, run_id} | null, busy, printer_busy, update_now: {allowed, blocked_by: [{code, message}]},
uninstall: {allowed, blocked_by: [{code, message}]},
support: {issue_url}, klipper: {available, unavailable_reason, selected, running, fallback_reason, version, restart_error,
switch: {to, allowed, blocked_by: [{code, message}]}}, screen: {selected, installed, running, fallback: {reason, error,
at} | null, switch: {to, allowed, blocked_by: [{code, message}]}}}.
- release.channel and release.commit: "release" or "dev", and the commit, recorded after the installed release's
  successful install, or else from the bundle in ~/valve-oil when it is for the installed version; null when neither
  says.
- auto_update.experimental: whether the update check follows the dev prerelease instead of releases. installed_build:
  the installed build's archive checksum, or its build id after a manual install. available_build: the selected
  feed's archive checksum at the last check. source_checked: whether that check read the selected feed; false just
  after experimental updates are turned on or off, null before any check.
- auto_update.window: the whole hours an enrolled check installs in, from start up to end, wrapping past midnight when
  end is earlier; null for any time. timezone: the IANA zone it is read in (null: UTC), and timezone_source how it was
  set ("lookup" at install from the printer's internet address, "browser", or "operator" over SSH). in_window: whether
  now is inside it (true without one). installer/runtime/update_window.py owns the file.
- check.next_at: when the timer runs the next check (ISO 8601 UTC), or null when it isn't scheduled or can't be read.
  check.running: an update check runs now, the timer's or one Check now started.
- check_now: whether POST api/check-now would start a check now, and if not, every reason: check_running,
  run_in_progress, installer_busy, installer_missing. A print doesn't stop it, as the check changes nothing. last: the
  check Check now started last; "done" once it published what it found, which check then holds, and "failed", with the
  check's own last line or why it stopped, when it ended without publishing.
- pending[].reinstall: true for a release item that installs the installed release again, because its installed state
  is missing or has drifted (as after QIDI's firmware package emptied the config folder); version is then the
  installed release. A release item no newer than the installed release is otherwise left out, as it is installed.
- pending[].source_change: true for a release item from the other feed than the installed build's, as after
  experimental updates were turned on or off. It stays listed at the installed version, and goes once the installed
  build is from the selected feed.
- pending[].blocked_by: why an enrolled printer's update hasn't run; empty while automatic updates are off. The
  printer's state (printing, heaters_on, printer_state_unknown) is read live when Moonraker answers, and
  outside_window from the saved window and the clock; the rest is what the last check found.
- boards[].waiting_for_firmware_update: a board that needs its pinned image and is left as it is until the QIDI
  firmware update is installed (detail: "will be updated after the QIDI firmware update to <version>").
- run.firmware_update: the run is a QIDI firmware update (or update now continuing one). run.can_continue: that
  update's pending record is kept, failed, and this release can carry it on, so Update now or ./install.sh continues
  it (update_now.blocked_by still says when something must run first, such as a board's rescue).
- job.kind: "update_now" or "uninstall". job.run_id: the status run this update now started or continued, once it
  has begun; run is that run while it is the latest. An uninstall runs no status run; a running one makes busy true,
  and once it succeeds this service is gone.
- update_now: whether POST api/update-now would start a run now, and if not, every reason, read live: run_in_progress
  (an update runs), installer_busy (another installer run holds its lock, such as the hourly check), check_running
  (an update check runs, holding the installer lock shared), printing,
  heaters_on, printer_state_unknown, recovery_required (its message says what to run), installer_missing.
- uninstall: whether POST api/uninstall would start one now, and if not, every reason, read live: run_in_progress,
  installer_busy, check_running, printing, heaters_on, printer_state_unknown, firmware_update_pending, recovery_required, and
  installer_missing. A Klipper halted on an error doesn't stop it, as uninstalling may be what lets Klipper start.
- boards[].issue_url: a prefilled link to this project's support form; one too long to pass on is replaced by the bare
  form.
- support.issue_url: this project's bug report form, with the printer, its details (printer_details), and how Valve
  Oil was installed filled in, for the support bundle to be attached to.
- klipper: which Klipper runs, QIDI's (~/klipper) or Valve Oil's (~/vo-klipper, chosen by default where installed). selected is the operator's
  choice (KLIPPER_CHOICE_FILE; "qidi" when there is none); running is the tree of the Klipper Moonraker is connected
  to, or the launcher's record of its last start, or null while Klipper starts. available and unavailable_reason come
  from the launcher's --check (cached); version is Valve Oil's Klipper's. fallback_reason says why QIDI's runs although
  Valve Oil's is selected. running is null from a switch until Moonraker has restarted Klipper. restart_error: the
  last switch's Klipper restart failed, until the next switch. switch:
  whether POST api/klipper would switch to `to`, the one not selected, and if not every reason: printing,
  printer_state_unknown (Moonraker didn't answer), run_in_progress, installer_busy, and, only towards Valve Oil's,
  firmware_update_pending, recovery_required, and valve_oil_unavailable. Choosing QIDI's needs only no print and no
  installer run, so it works while Klipper isn't ready.
- screen: which app owns the touchscreen, QIDI's or the VO screen, Valve Oil's own. selected is the operator's choice
  ("valve_oil" without one); installed: the VO screen's unit and its copy are in place; running is the app running now,
  or null. fallback, only while the VO screen is selected: it kept failing this boot, or can't draw on this panel
  (reason "failed" or "unsupported_panel"), so QIDI's app has the screen until the next boot; error is the VO screen's
  last line in its journal. switch: whether POST api/screen would switch to `to`, the app not on the screen (the VO
  screen again while it has fallen back), and if not every reason: printing (running, paused, or starting),
  printer_state_unknown, run_in_progress, installer_busy, check_running, firmware_update_pending, recovery_required,
  installer_missing, and, towards the VO screen, vo_screen_unavailable. A heater that is on or a Klipper stopped on an
  error doesn't stop it.
- job.kind "screen": a touchscreen switch; its last line says which app the touchscreen shows, or why it didn't switch.

The Wi-Fi body (GET api/wifi): {adapter, wifi: {present, up, address}, ethernet: {present, up, address}, scan: {state,
started_at, finished_at, error, current: {ssid, frequency, signal, security} | null, networks: [{ssid, frequency,
signal, security, current}]}, join: {state, ssid, started_at, finished_at, outcome, error, address}, scan_allowed,
blocked_by: [{code, message}]}.
- adapter: the printer has a Wi-Fi interface (wlan0). wifi and ethernet: whether each interface is up, and its IPv4
  address, read without privilege. An interface whose only address is one it gave itself (169.254.x.x, when no
  network answered) is not connected. Ethernet is not present on a printer with no Ethernet port an operator can
  reach, such as the Smart 5, whose board's port is inside the case.
- scan: the last scan, kept until this service restarts; state is "idle" before any, then "scanning", "done", or
  "failed" with error. current is the network wlan0 was on when the scan ran. security is "open", "wep", "wpa", or
  "enterprise". No password and no access point's hardware address is returned.
- join: the last join, kept until this service restarts; state is "idle" before any, then "joining", "joined", or
  "failed". The printer stays on its network until the new one connects and has an address, and is put back on it
  when the join fails. A join that works also turns the touchscreen's Wi-Fi switch on. outcome is "joined", "wrong_password", "not_found", "timed_out", "no_address" (connected but
  given no address), or "failed", with error saying why; address is the printer's address on the joined network.
- scan_allowed and blocked_by: whether POST api/wifi-scan or api/wifi-join would start now, and if not, every reason:
  scan_running, join_running, no_wifi_adapter, printing, printer_state_unknown. Wi-Fi is never touched while a print
  runs.
"""

from __future__ import annotations

import fcntl
import ipaddress
import json
import os
import pwd
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone as dt_timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATUS_SCHEMA = 1
LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 7133
HOME = Path("/home/qidi")
PRINTER_DATA = HOME / "printer_data"
# Written by installer/runtime/valve_oil_status.py.
STATUS_FILE = PRINTER_DATA / ".vo_status.json"
# Written by installer/runtime/valve_oil_status.py (ProgressPublisher): the steps of the install running now or last.
PROGRESS_FILE = PRINTER_DATA / ".vo_progress.json"
# installer/runtime/board_firmware.py: the last install's read of every board.
ADMISSION_FILE = PRINTER_DATA / ".vo_board_admission.json"
# installer/runtime/auto_update.py: present means automatic updates are on.
ENROLLMENT_FILE = PRINTER_DATA / ".vo_auto_update_enrolled"
AUTO_UPDATE_TIMER = Path("/etc/systemd/system/vo-auto-update.timer")
# installer/runtime/update_window.py: the update window and the timezone it is read in.
UPDATE_SETTINGS_FILE = PRINTER_DATA / ".vo_auto_update_settings.json"
AUTO_UPDATE_STATE_FILE = PRINTER_DATA / "config/vo_auto_update_state.json"
EXPERIMENTAL_FILE = PRINTER_DATA / ".vo_experimental_updates"
TIMEZONE_SOURCES = ("lookup", "browser", "operator")
ZONE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){0,2}$")
MACRO_GLOBALS = PRINTER_DATA / "config/vo-macros/globals.cfg"
FIRMWARE_MANIFEST = HOME / "update/firmware_manifest.json"
BUNDLE = HOME / "valve-oil"
# scripts/build_installer_bundle.py: the bundle's version, channel ("release" or "dev"), and commit.
RELEASE_METADATA = BUNDLE / "RELEASE_METADATA.yaml"
UPDATE_NOW = (sys.executable or "/usr/bin/python3", "-I", "-S", str(BUNDLE / "installer/runtime/bootstrap.py"), "update-now", "--plain")
# The installed bundle's uninstall, with every question answered (installer/runtime/cli.py): --yes undoes the OS
# optimizations unless --keep-system-optimizations is added, and --reboot-host restarts the printer at the end when
# undoing them needs it. KillMode=process keeps it running when it stops and removes this service.
UNINSTALL = (sys.executable or "/usr/bin/python3", "-I", "-S", str(BUNDLE / "installer/runtime/bootstrap.py"), "uninstall", "--yes",
             "--plain")
# The touchscreen switch (installer/runtime/screen_switch.py), with --use and --source added.
SCREEN = (sys.executable or "/usr/bin/python3", "-I", "-S", str(BUNDLE / "installer/runtime/bootstrap.py"), "screen", "--plain")
JOB_KINDS = ("update_now", "uninstall", "screen")
# installer/runtime/update_now.py: the run records this job id in the status file's run.
JOB_ENV = "VO_STATUS_JOB"
# installer/runtime/locking.py and safety.py: an installer run holds the lock; these records mean recovery comes first,
# and say what to run, as installer/runtime/firmware_update.py RECOVERY_STEPS and SENTINEL_STEP do.
INSTALLER_LOCK = PRINTER_DATA / ".vo_installer.lock"
RECOVERY_FILES = {
    PRINTER_DATA / ".vo_mainboard_firmware_pending.json":
        "a mainboard firmware write wasn't verified; run ./mainboard-firmware.sh rescue first",
    PRINTER_DATA / ".vo_box_firmware_pending.json":
        "a Box firmware write wasn't verified; run ./box-firmware.sh rescue first",
    PRINTER_DATA / ".vo_thr_firmware_pending.json":
        "a THR firmware flash didn't finish; turn the printer off and on, or run ./install.sh, and Valve Oil finishes it",
    PRINTER_DATA / ".vo_recovery_required":
        "an earlier install's recovery didn't complete; restore a backup with ./restore.sh first",
}
# installer/runtime/firmware_update.py: the QIDI firmware update's pending record.
FIRMWARE_UPDATE_RECORD = PRINTER_DATA / ".vo_firmware_update_pending.json"
PROC_LOCKS = Path("/proc/locks")
TIMER_OBJECT = "/org/freedesktop/systemd1/unit/vo_2dauto_2dupdate_2etimer"
NEXT_CHECK_CACHE_SECONDS = 30.0
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
PROC_UPTIME = Path("/proc/uptime")
STATE_DIR = HOME / ".cache/valve-oil/status"
JOB_FILE = STATE_DIR / "job.json"
JOB_LOG = STATE_DIR / "job.log"
JOB_RC = STATE_DIR / "job.rc"
MOONRAKER = "http://127.0.0.1:7125"
LOG_LINES = 200
MAX_STATUS_BYTES = 262144
MAX_BODY = 1024
MAX_TEXT = 500
# Prefilled support-issue links are kilobytes long; only links to this project's issue form are passed on.
ISSUE_URL_PREFIX = "https://github.com/thelegendtubaguy/valve-oil/issues/new?"
ISSUE_FORM_URL = ISSUE_URL_PREFIX + "template=printer-support.yml"
MAX_ISSUE_URL = 8000
# The support issue: the bug report form (.github/ISSUE_TEMPLATE/bug-report.yml), whose printer choices these are.
SUPPORT_ISSUE_TEMPLATE = "bug-report.yml"
SUPPORT_ISSUE_PRINTERS = ("QIDI Max 4", "QIDI Plus 5", "QIDI Smart 5")
# Logs and files is left empty: it's required, so the form isn't sent until the bundle (or something) is dragged in.
INSTALL_SOURCES = {"release": "Release install command from the README", "dev": "Dev prerelease"}
# Valve Oil's Klipper. The launcher in front of klipper.service starts the Klipper the choice file names, records each
# start in the status file, and waits for the ready acknowledgement Valve Oil's Klipper extra (vo_klipper) writes.
KLIPPER_CHOICE_FILE = PRINTER_DATA / ".vo_klipper.json"
KLIPPER_STATUS_FILE = PRINTER_DATA / ".vo_klipper_status.json"
KLIPPER_READY_FILE = PRINTER_DATA / ".vo_klipper_ready.json"
KLIPPER_LAUNCHER = Path("/usr/local/lib/vo_klipper_launch.py")
# Read for the printer's state when Moonraker doesn't answer, so a stalled Moonraker doesn't hold Uninstall (issue #489).
KLIPPER_API_SOCKET = PRINTER_DATA / "comms/klippy.sock"
KLIPPER_PYTHON = HOME / "klippy-env/bin/python"
# installer/runtime/klipper_tree.py TREE_ROOT.
KLIPPER_TREE = HOME / "vo-klipper"
KLIPPER_CHOICES = ("valve_oil", "qidi")
KLIPPER_SOURCES = ("ui", "console")
KLIPPER_CHECK_CACHE_SECONDS = 60.0
KLIPPER_CHECK_TIMEOUT = 15.0
# The answer to POST api/klipper goes out before Klipper restarts, so a console command that asked hears it.
KLIPPER_RESTART_DELAY = 1.0
KLIPPER_NOT_INSTALLED = "not installed"
KLIPPER_SWITCH_BLOCKERS = {
    "printing": "a print is running or paused",
    "printer_state_unknown": "Moonraker didn't answer, so whether a print is running isn't known",
    "run_in_progress": "a Valve Oil update is running",
    "installer_busy": "another installer run is in progress",
    "firmware_update_pending": "a QIDI firmware update hasn't finished; finish it with Update now or ./install.sh first",
    "valve_oil_unavailable": "Valve Oil's Klipper isn't available",
}
# The support bundle: the newest part of each log, as a long-running printer's klippy.log reaches tens of megabytes.
SUPPORT_LOG_BYTES = 16 * 1024 * 1024
LOGS = PRINTER_DATA / "logs"
BOX_CFG = PRINTER_DATA / "config/box.cfg"
CACHE = HOME / ".cache/valve-oil"
FIRMWARE_UPDATE_RESULT = PRINTER_DATA / ".vo_firmware_update_result.json"
# The Diagnostics check: installer/runtime/diagnostics.py from the bundle, at the lowest priority, with its own time
# limit; this service stops one that outlives it by DIAGNOSTICS_GRACE seconds.
DIAGNOSTICS = (sys.executable or "/usr/bin/python3", "-I", str(BUNDLE / "installer/runtime/diagnostics.py"))
DIAGNOSTICS_SINCE = ("all", "day", "start")
DIAGNOSTICS_TIME_LIMIT = 90
DIAGNOSTICS_GRACE = 60
DIAGNOSTICS_FILE = STATE_DIR / "diagnostics.json"
DIAGNOSTICS_REPORT = STATE_DIR / "diagnostics.txt"
MAX_DIAGNOSTICS_BYTES = 2 * 1024 * 1024
# Only values of known shape go in printer details: versions, QIDI's file names, and counts.
PLAIN = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
COMMIT = re.compile(r"^[0-9a-f]{7,40}$")
# POSTs must carry this header. A web page from another origin can't add it without a CORS preflight, which this
# server never approves, so it can't make a browser on a trusted address change a setting or start an update.
ACTION_HEADER = ("X-Valve-Oil", "status")
PENDING_KINDS = ("release", "firmware", "board")
BOARD_STATES = ("current", "needs_image", "unrecognized_firmware", "unrecognized_bootloader", "held", "unknown")
BOARD_NAMES = {"thr": "THR", "mcu": "Mainboard", "closed_loop": "Closed-loop drivers"}
RUN_STATES = ("running", "succeeded", "failed", "interrupted")
PROGRESS_STATES = (*RUN_STATES, "handed_off")
PROGRESS_ORIGINS = ("ssh", "usb", "automatic", "firmware_update")
MAX_PROGRESS_STEPS = 40
# installer/runtime/run_log.py: a run's log in printer_data/logs, which Moonraker serves.
RUN_LOG_NAME = re.compile(r"^valve-oil-[a-z-]+-\d{8}-\d{6}(-\d+)?\.log$")
# installer/runtime/valve_oil_status.py BLOCKERS: the printer's state, which this service reads live.
LIVE_BLOCKERS = {
    "printing": "a print is running or paused",
    "heaters_on": "a heater is set to a temperature",
    "printer_state_unknown": "Klipper didn't report whether the printer is idle",
    "klipper_not_ready": "Klipper isn't ready; fix the error Fluidd shows, or run the Valve Oil installer",
}
OUTSIDE_WINDOW = "it's outside the update window"
UPDATE_NOW_BLOCKERS = {
    "run_in_progress": "another update is still running",
    "installer_busy": "another installer run is in progress",
    "installer_missing": "Valve Oil's installer is not in " + str(BUNDLE),
}
UNINSTALL_BLOCKERS = {
    **UPDATE_NOW_BLOCKERS,
    "firmware_update_pending": "a QIDI firmware update hasn't finished; finish it with Update now or ./install.sh first",
}
# Check now: the installed bundle's update check, asked for from Valve Oil UI. --check-only makes it only check and
# publish what is waiting, whether or not automatic updates are on (installer/runtime/cli.py). It runs at the lowest
# priority, in its own session, so it outlives a restart of this service, and is stopped after CHECK_TIME_LIMIT.
CHECK_NOW = (sys.executable or "/usr/bin/python3", "-I", "-S", str(BUNDLE / "installer/runtime/bootstrap.py"), "auto-update",
             "--run", "--check-only", "--plain")
CHECK_TIME_LIMIT = 300
CHECK_FILE = STATE_DIR / "check.json"
CHECK_LOG = STATE_DIR / "check.log"
CHECK_STOPPED = "The check stopped before it finished."
CHECK_TIMED_OUT = "The check didn't finish within 5 minutes and was stopped."
CHECK_NOW_BLOCKERS = {"check_running": "an update check is running", **UPDATE_NOW_BLOCKERS}
# The timer's check: its oneshot service is "activating" while it runs.
CHECK_SERVICE_OBJECT = "/org/freedesktop/systemd1/unit/vo_2dauto_2dupdate_2eservice"
CHECK_STATE_CACHE_SECONDS = 3.0
# Wi-Fi. QIDI's firmware runs wpa_supplicant on wlan0 (makerbase-wlan0.service), and its touchscreen app scans and joins
# through wpa_supplicant's control socket. installer/runtime/wifi_scan.py asks the same socket, as root (as_root), for
# the network wlan0 is on and the networks it sees. It changes no network setting. installer/runtime/wifi_join.py
# joins a network through the same socket, keeping the printer on its network until the new one works; it reads the
# request, password included, from its input.
WIFI_INTERFACE = "wlan0"
ETHERNET_INTERFACE = "eth0"
NET_CLASS = Path("/sys/class/net")
WIFI_SCAN = (sys.executable or "/usr/bin/python3", "-I", "-S", str(BUNDLE / "installer/runtime/wifi_scan.py"))
WIFI_SCAN_TIMEOUT = 45
WIFI_JOIN = (sys.executable or "/usr/bin/python3", "-I", "-S", str(BUNDLE / "installer/runtime/wifi_join.py"))
# Longer than the join's own waits: connecting twice, an address each time, and putting the old network back.
WIFI_JOIN_TIMEOUT = 300
WIFI_JOIN_OUTCOMES = ("joined", "wrong_password", "not_found", "timed_out", "no_address", "failed")
# QIDI's touchscreen app keeps its Wi-Fi switch in QIDI Moonraker's config table (general.wlan) and turns Wi-Fi off,
# at once and at every start, while it isn't "1". A join is the operator choosing Wi-Fi, so once the joined network is
# network 0 the switch is turned on, as the touchscreen's own switch does; the app then turns network 0 on.
QIDI_WIFI_SWITCH = {"section": "general", "key": "wlan", "value": "1"}
MAX_NETWORKS = 60
MAX_SSID = 64
WIFI_SECURITY = ("open", "wep", "wpa", "enterprise")
ROOT_REFUSED = ("systemd-run couldn't start it as root; QIDI's firmware lets the qidi user do that without a "
                "password, unless that was changed on this printer.")
# The password change (change_password). sudo -v checks the current password, as sudo asks the qidi user for its own;
# chpasswd, run as root (as_root), sets the new one. Both read it from standard input, so it is on no command line and
# in no environment.
PASSWORD_MIN = 8
PASSWORD_MAX = 128
PASSWORD_TIMEOUT = 30
QIDI_DEFAULT_PASSWORD = "qiditech"
WIFI_BLOCKERS = {
    "scan_running": "a Wi-Fi scan is running",
    "join_running": "a Wi-Fi network is being joined",
    "no_wifi_adapter": "this printer has no Wi-Fi adapter",
    "printing": LIVE_BLOCKERS["printing"],
    "printer_state_unknown": "Klipper didn't report whether a print is running",
}


# What needs root starts as root through systemd-run, which QIDI's firmware lets qidi use without a password
# (openspec/observations/qidi-platform.md, "The qidi password and root"), so it works whatever the qidi password is.
# --wait and --pipe keep the run's output and exit status here, as if it were this service's child; KillMode=process
# leaves what the run starts to outlive it running. An installer run started as root keeps a root helper and switches
# to qidi (installer/runtime/bootstrap.py).
SYSTEMD_RUN = ("systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--property=KillMode=process")
AS_ROOT_REFUSED = ("Access denied", "Interactive authentication required", "Failed to start transient")


def as_root(command, *, cwd: Path | None = None, env: dict[str, str] | None = None) -> list[str]:
    """`command` started as root through systemd-run, in `cwd` with `env` added to systemd's environment."""
    options = [f"--working-directory={cwd}"] if cwd is not None else []
    options += [f"--setenv={name}={value}" for name, value in (env or {}).items()]
    return [*SYSTEMD_RUN, *options, *command]


def log(message: str) -> None:
    print(message, flush=True)


class Conflict(Exception):
    def __init__(self, message: str, blocked_by: list[dict] | None = None) -> None:
        super().__init__(message)
        self.blocked_by = blocked_by or [{"code": "run_in_progress", "message": UPDATE_NOW_BLOCKERS["run_in_progress"]}]


class RequestError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


class Jobs:
    """The update-now or uninstall run this service started last: one at a time, its output kept in JOB_LOG.

    The job file outlives a reboot, so a job is running only while its process is, in the boot it started in: after a
    power cut its process ID can belong to something else, which would leave the printer updating for good."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        job = self._read()
        if job and job.get("state") == "running":
            if _job_this_boot(job):
                threading.Thread(target=self._watch, args=(job["id"], job.get("pid")), daemon=True).start()
            else:
                self._finish(job["id"])

    def current(self, run: dict | None = None) -> dict | None:
        """The last job; `run` is the status file's run, which names the job that started or continued it."""
        job = self._read()
        if job is None:
            return None
        run = _record(run)
        if run.get("job") == job.get("id") and _text(run.get("id")) and run["id"] != job.get("run_id"):
            with self._lock:
                job = self._read() or job
                if job.get("id") == run.get("job"):
                    job["run_id"] = run["id"]
                    self._write(job)
        lines = _tail(JOB_LOG, LOG_LINES)
        return {
            "id": job.get("id"),
            "kind": job.get("kind") if job.get("kind") in JOB_KINDS else "update_now",
            "state": job.get("state"),
            "started_at": job.get("started_at"),
            "finished_at": job.get("finished_at"),
            "log": lines,
            "message": next((line for line in reversed(lines) if line.strip()), ""),
            "run_id": _text(job.get("run_id")),
        }

    def busy(self) -> bool:
        job = self._read()
        return bool(job and job.get("state") == "running" and _job_this_boot(job) and _alive(job.get("pid")))

    def start(self, status: dict, kind: str = "update_now", command: tuple[str, ...] = UPDATE_NOW) -> dict:
        with self._lock:
            if self.busy() or (status.get("run") or {}).get("state") == "running":
                raise Conflict("An update is already running.")
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            JOB_RC.unlink(missing_ok=True)
            job_id = uuid.uuid4().hex
            try:
                with JOB_LOG.open("w", encoding="utf-8") as output:
                    process = start_job(output, job_id, command)
            except OSError as exc:
                log(f"{JOB_NAMES[kind]} failed to start: {exc}")
                raise RequestError(HTTPStatus.INTERNAL_SERVER_ERROR, "Valve Oil's installer could not be started.") from exc
            self._write({"id": job_id, "kind": kind, "state": "running", "started_at": _now(), "finished_at": None,
                         "pid": process.pid, "boot_id": _boot_id(), "run_id": None})
            threading.Thread(target=self._wait, args=(job_id, process), daemon=True).start()
            log(f"Started {JOB_NAMES[kind].lower()}")
            return self.current()

    def _wait(self, job_id: str, process: subprocess.Popen) -> None:
        process.wait()
        self._finish(job_id)

    def _watch(self, job_id: str, pid: int | None) -> None:
        # A run started before this service restarted isn't our child; poll until its process is gone.
        while _alive(pid):
            time.sleep(1.0)
        self._finish(job_id)

    def _finish(self, job_id: str) -> None:
        with self._lock:
            job = self._read()
            if not job or job.get("id") != job_id:
                return
            try:
                code = int(JOB_RC.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                code = None
            job["state"] = "succeeded" if code == 0 else "failed"
            job["finished_at"] = _now()
            kind = job.get("kind") if job.get("kind") in JOB_KINDS else "update_now"
            if code is None:
                with JOB_LOG.open("a", encoding="utf-8") as output:
                    output.write(JOB_STOPPED[kind] + "\n")
            self._write(job)
            log(f"Finished {JOB_NAMES[kind].lower()}: {job['state']}")

    def _read(self) -> dict | None:
        data = _read_json(JOB_FILE)
        return data if isinstance(data, dict) and isinstance(data.get("id"), str) else None

    def _write(self, job: dict) -> None:
        tmp = JOB_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(job), encoding="utf-8")
        tmp.replace(JOB_FILE)


class Diagnostics:
    """The Diagnostics check this service ran last: one at a time, its result kept in DIAGNOSTICS_FILE and its report,
    which the support bundle carries, in DIAGNOSTICS_REPORT.

    The check: {state: "idle" | "running" | "done" | "failed", since, started_at, finished_at, error, result, report}.
    result is diagnostics.py's (its schema 1), report the text to attach to an issue, with the printer details first.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        check = self._read()
        if check.get("state") == "running":
            # This service restarted during a check, which stopped with it.
            self._write({**check, "state": "failed", "finished_at": _now(), "error": "The check was interrupted."})

    def current(self) -> dict:
        check = self._read()
        if not check:
            return {"state": "idle", "since": None, "started_at": None, "finished_at": None, "error": None,
                    "result": None, "report": None}
        return check

    def start(self, since: str, status: dict) -> dict:
        if since not in DIAGNOSTICS_SINCE:
            raise RequestError(HTTPStatus.BAD_REQUEST, 'Expected {"since": "all"}, "day", or "start".')
        if not Path(DIAGNOSTICS[-1]).is_file():
            raise RequestError(HTTPStatus.CONFLICT, UPDATE_NOW_BLOCKERS["installer_missing"] + ".")
        with self._lock:
            if self._read().get("state") == "running":
                raise RequestError(HTTPStatus.CONFLICT, "A check is already running.")
            check = {"state": "running", "since": since, "started_at": _now(), "finished_at": None, "error": None,
                     "result": None, "report": None}
            self._write(check)
        threading.Thread(target=self._run, args=(since, status), daemon=True).start()
        log(f"Started a Diagnostics check ({since})")
        return check

    def _run(self, since: str, status: dict) -> None:
        check = self._read()
        try:
            result = run_diagnostics(since, status["release"]["installed"])
            report = "Printer details:\n" + printer_details(status) + "\n\n" + result.pop("report")
            check.update(state="done", result=result, report=report)
            DIAGNOSTICS_REPORT.write_text(report, encoding="utf-8")
            log(f"Diagnostics check found {len(result['findings'])} signatures")
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            log(f"Diagnostics check failed: {exc}")
            reason = _text(str(exc))
            check.update(state="failed", error=f"The check could not be run: {reason}" if reason else
                         "The check could not be run.")
        check["finished_at"] = _now()
        with self._lock:
            self._write(check)

    def _read(self) -> dict:
        data = _read_json(DIAGNOSTICS_FILE, limit=MAX_DIAGNOSTICS_BYTES + 65536)
        return data if isinstance(data, dict) and data.get("state") in ("running", "done", "failed") else {}

    def _write(self, check: dict) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = DIAGNOSTICS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(check), encoding="utf-8")
        tmp.replace(DIAGNOSTICS_FILE)


def run_diagnostics(since: str, installed: str | None) -> dict:
    """Run the bundle's checker on the printer's logs at the lowest CPU and disk priority, returning its result with its
    report."""
    low = [*(["nice", "-n", "19"] if shutil.which("nice") else []), *(["ionice", "-c", "3"] if shutil.which("ionice") else [])]
    command = [*low, *DIAGNOSTICS, "--json", "--report", "--since", since, "--time-limit", str(DIAGNOSTICS_TIME_LIMIT),
               *(["--installed", installed] if installed and PLAIN.match(installed) else []), str(LOGS)]
    done = subprocess.run(command, cwd=str(BUNDLE), stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=DIAGNOSTICS_TIME_LIMIT + DIAGNOSTICS_GRACE, check=False)
    if done.returncode != 0 or len(done.stdout) > MAX_DIAGNOSTICS_BYTES:
        raise ValueError((done.stderr.decode("utf-8", "replace").strip().splitlines() or ["the checker failed"])[-1])
    result = json.loads(done.stdout)
    if not isinstance(result, dict) or result.get("schema") != 1 or not isinstance(result.get("report"), str):
        raise ValueError("the checker's result wasn't one this service reads")
    return result


class CheckNow:
    """The update check Check now started last: one at a time, its output kept in CHECK_LOG.

    It runs in its own session, as a job does, so it outlives a restart of this service, which follows it again. It is
    done once it published what it found, which the status file's check then holds; otherwise it failed, with its own
    last line as the reason, such as another installer run holding the lock."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        check = self._read()
        if check.get("state") == "running":
            if self._alive(check):
                threading.Thread(target=self._watch, args=(check["id"], check.get("pid"), check.get("started")),
                                 daemon=True).start()
            else:
                # It ended while this service was away, or the printer restarted under it: done if it published.
                self._finish(check["id"])

    def current(self) -> dict | None:
        check = self._read()
        if not check:
            return None
        state = check.get("state")
        if state == "running" and not self._alive(check):
            state = "failed"
        return {"state": state, "started_at": _text(check.get("started_at")),
                "finished_at": _text(check.get("finished_at")), "error": _text(check.get("error"))}

    def running(self) -> bool:
        check = self._read()
        return check.get("state") == "running" and self._alive(check)

    def start(self, blocked: list[dict]) -> dict:
        with self._lock:
            if self.running():
                blocked = [{"code": "check_running", "message": CHECK_NOW_BLOCKERS["check_running"]}]
            if blocked:
                raise Conflict("The update check can't start: " + "; ".join(item["message"] for item in blocked) + ".",
                               blocked)
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            check_id = uuid.uuid4().hex
            try:
                with CHECK_LOG.open("w", encoding="utf-8") as output:
                    process = start_check(output)
            except OSError as exc:
                log(f"Update check failed to start: {exc}")
                raise RequestError(HTTPStatus.INTERNAL_SERVER_ERROR, "The update check could not be started.") from exc
            self._write({"id": check_id, "state": "running", "started_at": _now(), "started": time.time(),
                         "finished_at": None, "error": None, "pid": process.pid, "boot_id": _boot_id(),
                         "previous": _published_check()})
            threading.Thread(target=self._wait, args=(check_id, process), daemon=True).start()
            log("Started an update check")
        return self.current()

    def _wait(self, check_id: str, process: subprocess.Popen) -> None:
        try:
            process.wait(timeout=CHECK_TIME_LIMIT)
        except subprocess.TimeoutExpired:
            stop_process_group(process.pid)
            process.wait()
            self._finish(check_id, CHECK_TIMED_OUT)
            return
        self._finish(check_id)

    def _watch(self, check_id: str, pid, started) -> None:
        # A check started before this service restarted isn't our child; poll until its process is gone.
        while _alive(pid):
            if isinstance(started, (int, float)) and time.time() - started > CHECK_TIME_LIMIT:
                stop_process_group(pid)
                self._finish(check_id, CHECK_TIMED_OUT)
                return
            time.sleep(1.0)
        self._finish(check_id)

    def _finish(self, check_id: str, reason: str | None = None) -> None:
        with self._lock:
            check = self._read()
            if check.get("id") != check_id or check.get("state") != "running":
                return
            # Timestamps are to the second, so a check published in the second this one started is told apart by
            # being another than the one there then.
            published = _published_check()
            started = check.get("started_at")
            done = (reason is None and published is not None and published != check.get("previous")
                    and isinstance(started, str) and published >= started)
            last = next((line.strip() for line in reversed(_tail(CHECK_LOG, LOG_LINES)) if line.strip()), "")
            check.update(state="done" if done else "failed", finished_at=_now(),
                         error=None if done else reason or _text(last) or CHECK_STOPPED)
            self._write(check)
            log(f"Finished an update check: {check['state']}")

    @staticmethod
    def _alive(check: dict) -> bool:
        return check.get("boot_id") == _boot_id() and _alive(check.get("pid"))

    def _read(self) -> dict:
        data = _read_json(CHECK_FILE, limit=MAX_BODY * 4)
        return data if isinstance(data, dict) and isinstance(data.get("id"), str) else {}

    def _write(self, check: dict) -> None:
        tmp = CHECK_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(check), encoding="utf-8")
        tmp.replace(CHECK_FILE)


def _published_check() -> str | None:
    """When the status file's check was published."""
    return _text(_record(_record(_read_json(STATUS_FILE)).get("check")).get("at"))


def start_check(output) -> subprocess.Popen:
    low = [*(["nice", "-n", "19"] if shutil.which("nice") else []), *(["ionice", "-c", "3"] if shutil.which("ionice") else [])]
    return subprocess.Popen([*low, *CHECK_NOW], cwd=str(BUNDLE), stdin=subprocess.DEVNULL, stdout=output,
                            stderr=subprocess.STDOUT, start_new_session=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})


def stop_process_group(pid) -> None:
    """Stop a process this service started in its own session, and anything it started."""
    if not isinstance(pid, int) or pid <= 0:
        return
    for sig, wait in ((signal.SIGTERM, 10.0), (signal.SIGKILL, 0.0)):
        try:
            os.killpg(pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and _alive(pid):
            time.sleep(0.2)
        if not _alive(pid):
            return


_check_service = {"until": 0.0, "value": False}


def timer_check_running() -> bool:
    """Whether the timer's update check runs now, from systemd's unit properties, which need no privilege."""
    if not AUTO_UPDATE_TIMER.is_file():
        return False
    now = time.monotonic()
    if now < _check_service["until"]:
        return _check_service["value"]
    try:
        result = subprocess.run(["busctl", "get-property", "org.freedesktop.systemd1", CHECK_SERVICE_OBJECT,
                                 "org.freedesktop.systemd1.Unit", "ActiveState"], capture_output=True, text=True,
                                timeout=2.0)
        value = result.returncode == 0 and result.stdout.split() == ["s", '"activating"']
    except (OSError, subprocess.SubprocessError):
        value = False
    _check_service.update(until=now + CHECK_STATE_CACHE_SECONDS, value=value)
    return value


class WifiError(Exception):
    pass


class Wifi:
    """Wi-Fi scans for Valve Oil UI: one at a time, the last one kept in memory (see the Wi-Fi body above)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scan = {"state": "idle", "started_at": None, "finished_at": None, "error": None, "current": None,
                      "networks": []}
        self._join = {"state": "idle", "ssid": None, "started_at": None, "finished_at": None, "outcome": None,
                      "error": None, "address": None}

    def body(self, live: tuple[str, ...] | None = None, *, read_live: bool = True) -> dict:
        adapter = (NET_CLASS / WIFI_INTERFACE).exists()
        with self._lock:
            scan, join = dict(self._scan), dict(self._join)
        if read_live:
            live = live_printer()
        blocked = wifi_blockers(adapter, scan["state"] == "scanning", live, join["state"] == "joining")
        ethernet = link_body(ETHERNET_INTERFACE) if ethernet_port() else {"present": False, "up": False, "address": None}
        return {"adapter": adapter, "wifi": link_body(WIFI_INTERFACE), "ethernet": ethernet,
                "scan": scan, "join": join, "scan_allowed": not blocked, "blocked_by": blocked}

    def start(self) -> dict:
        adapter = (NET_CLASS / WIFI_INTERFACE).exists()
        live = live_printer()
        with self._lock:
            blocked = wifi_blockers(adapter, self._scan["state"] == "scanning", live, self._join["state"] == "joining")
            if blocked:
                raise Conflict("Wi-Fi can't be scanned now: " + "; ".join(item["message"] for item in blocked) + ".",
                               blocked)
            self._scan = {**self._scan, "state": "scanning", "started_at": _now(), "finished_at": None, "error": None}
        body = self.body(live, read_live=False)
        threading.Thread(target=self._run, daemon=True).start()
        log("Started a Wi-Fi scan")
        return body

    def _run(self) -> None:
        try:
            found = run_wifi_scan()
            result = {"state": "done", "error": None, "current": found["current"], "networks": found["networks"]}
            log(f"Wi-Fi scan found {len(found['networks'])} networks")
        except WifiError as exc:
            result = {"state": "failed", "error": str(exc)}
            log(f"Wi-Fi scan failed: {exc}")
        with self._lock:
            self._scan = {**self._scan, **result, "finished_at": _now()}

    def join(self, request: dict) -> dict:
        """Starts joining a network the last scan saw; the password goes only to the root script's input."""
        ssid, password = request.get("ssid"), request.get("password")
        if not set(request) <= {"ssid", "password"} or not isinstance(ssid, str) or not ssid \
                or not (password is None or isinstance(password, str)):
            raise RequestError(HTTPStatus.BAD_REQUEST, 'Expected {"ssid": "...", "password": "..."}.')
        adapter = (NET_CLASS / WIFI_INTERFACE).exists()
        live = live_printer()
        with self._lock:
            blocked = wifi_blockers(adapter, self._scan["state"] == "scanning", live, self._join["state"] == "joining")
            if blocked:
                raise Conflict("Wi-Fi can't be joined now: " + "; ".join(item["message"] for item in blocked) + ".",
                               blocked)
            network = next((item for item in self._scan["networks"] if item["ssid"] == ssid), None)
            if network is None:
                raise RequestError(HTTPStatus.BAD_REQUEST, "The last scan didn't see that network. Scan again.")
            if network["security"] in ("enterprise", "wep"):
                raise RequestError(HTTPStatus.BAD_REQUEST, "The printer can't join an enterprise or WEP network.")
            if network["security"] == "open":
                password = None
            elif not password:
                raise RequestError(HTTPStatus.BAD_REQUEST, "This network needs a password.")
            elif wifi_password_problem(password):
                raise RequestError(HTTPStatus.BAD_REQUEST, wifi_password_problem(password))
            self._join = {"state": "joining", "ssid": ssid, "started_at": _now(), "finished_at": None, "outcome": None,
                          "error": None, "address": None}
        body = self.body(live, read_live=False)
        threading.Thread(target=self._join_run, args=(ssid, password), daemon=True).start()
        log(f"Joining Wi-Fi network {ssid!r}")
        return body

    def _join_run(self, ssid: str, password: str | None) -> None:
        try:
            found = run_wifi_join(ssid, password)
        except WifiError as exc:
            found = {"outcome": "failed", "error": str(exc), "address": None}
        joined = found["outcome"] == "joined"
        log(f"Joined Wi-Fi network {ssid!r} at {found['address']}" if joined
            else f"Wi-Fi network {ssid!r} wasn't joined ({found['outcome']}): {found['error']}")
        if joined and not turn_qidi_wifi_switch_on():
            log("QIDI's Wi-Fi switch couldn't be turned on; the touchscreen app turns Wi-Fi off at its next start "
                "if its switch is off")
        with self._lock:
            self._join = {**self._join, "state": "joined" if joined else "failed", "finished_at": _now(), **found}
            if joined:
                # The last scan's networks, with the joined one now the one the printer is on.
                networks = [{**item, "current": item["ssid"] == ssid} for item in self._scan["networks"]]
                current = next(({key: value for key, value in item.items() if key != "current"}
                                for item in networks if item["current"]), None)
                self._scan = {**self._scan, "networks": networks, "current": current}


def wifi_password_problem(password: str) -> str | None:
    """Why `password` can't be a WPA password: 8 to 63 printable ASCII characters, or 64 hexadecimal digits."""
    if len(password) == 64 and all(c in "0123456789abcdefABCDEF" for c in password):
        return None
    if not 8 <= len(password) <= 63 or not all(" " <= c <= "~" for c in password):
        return "A Wi-Fi password has 8 to 63 characters, letters, digits, spaces, and symbols only."
    return None


def wifi_blockers(adapter: bool, scanning: bool, live: tuple[str, ...] | None, joining: bool = False) -> list[dict]:
    codes = ["scan_running"] if scanning else []
    if joining:
        codes.append("join_running")
    if not adapter:
        codes.append("no_wifi_adapter")
    if live is None or "printer_state_unknown" in live:
        codes.append("printer_state_unknown")
    elif "printing" in live:
        codes.append("printing")
    return [{"code": code, "message": WIFI_BLOCKERS[code]} for code in codes]


def ethernet_port() -> bool:
    """Whether the printer has an Ethernet port an operator can reach, as the last update check recorded it from
    package.yaml; true until a check has run."""
    data = _read_json(STATUS_FILE, limit=MAX_STATUS_BYTES)
    printer = _record(data.get("printer")) if isinstance(data, dict) and data.get("schema") == STATUS_SCHEMA else {}
    return printer.get("ethernet_port") is not False


def link_body(name: str) -> dict:
    """Whether the interface is there and connected, and its IPv4 address, read without privilege. A link whose only
    address is link-local, which the printer gives itself when no network answers, is not connected."""
    folder = NET_CLASS / name
    if not folder.exists():
        return {"present": False, "up": False, "address": None}
    try:
        up = (folder / "operstate").read_text(encoding="utf-8").strip() == "up"
    except OSError:
        up = False
    address = interface_address(name) if up else None
    if address is not None and ipaddress.ip_address(address).is_link_local:
        up, address = False, None
    return {"present": True, "up": up, "address": address}


def interface_address(name: str) -> str | None:
    """The interface's IPv4 address (SIOCGIFADDR), or None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            packed = fcntl.ioctl(sock.fileno(), 0x8915, struct.pack("256s", name.encode("ascii")[:15]))
    except (OSError, ValueError):
        return None
    return socket.inet_ntoa(packed[20:24])


def run_wifi_scan() -> dict:
    """{current, networks} from installer/runtime/wifi_scan.py, run as root (as_root); WifiError when it fails."""
    if not Path(WIFI_SCAN[-1]).is_file():
        raise WifiError(UPDATE_NOW_BLOCKERS["installer_missing"] + ".")
    try:
        done = subprocess.run(as_root(WIFI_SCAN, cwd=BUNDLE), stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=WIFI_SCAN_TIMEOUT, cwd=str(BUNDLE))
    except subprocess.TimeoutExpired as exc:
        raise WifiError(f"The scan didn't finish within {WIFI_SCAN_TIMEOUT} seconds.") from exc
    except OSError as exc:
        raise WifiError("systemd-run couldn't be run.") from exc
    try:
        answer = json.loads(done.stdout or "null")
    except ValueError:
        answer = None
    if done.returncode != 0 or not isinstance(answer, dict) or "error" in answer:
        if isinstance(answer, dict) and _text(answer.get("error")):
            raise WifiError(_text(answer.get("error")))
        if any(text in done.stderr for text in AS_ROOT_REFUSED):
            raise WifiError(ROOT_REFUSED)
        raise WifiError("The scan failed.")
    networks = [network for network in map(_network, _records(answer.get("networks"))) if network][:MAX_NETWORKS]
    current = _network(_record(answer.get("current")))
    if current is not None:
        current.pop("current", None)
    return {"current": current, "networks": networks}


def _qidi_config(action: str, body: dict) -> dict | None:
    """QIDI Moonraker's answer to a config table request: {"status": "success", "result": {section.key: value}}, or
    {"status": "error", "message"}; None when there was no answer."""
    request = urllib.request.Request(f"{MOONRAKER}/server/database/config/{action}", method="POST",
                                     data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5.0) as response:
            answer = json.load(response)
    except (OSError, ValueError):
        return None
    result = answer.get("result") if isinstance(answer, dict) else None
    return result if isinstance(result, dict) else None


def turn_qidi_wifi_switch_on() -> bool:
    """Turns QIDI's touchscreen Wi-Fi switch on through QIDI Moonraker's config table, unless it's on already, as the
    app reconnects Wi-Fi on each write; whether it's on. The app takes a switch never set, with no row, as on."""
    section, key, on = QIDI_WIFI_SWITCH["section"], QIDI_WIFI_SWITCH["key"], QIDI_WIFI_SWITCH["value"]
    selected = _qidi_config("select", {"section": section, "key": key})
    if selected is not None:
        if selected.get("status") == "success" and str(_record(selected.get("result")).get(f"{section}.{key}")) == on:
            return True
        if selected.get("status") == "error" and "not found" in (_text(selected.get("message")) or "").lower():
            return True
    written = _qidi_config("update", QIDI_WIFI_SWITCH)
    return written is not None and written.get("status") == "success"


def run_wifi_join(ssid: str, password: str | None) -> dict:
    """{outcome, error, address} from installer/runtime/wifi_join.py, run as root (as_root) with the request on its
    input; WifiError when it couldn't run. The script carries on if this stops waiting, and puts the old network back
    when the new one doesn't work."""
    if not Path(WIFI_JOIN[-1]).is_file():
        raise WifiError(UPDATE_NOW_BLOCKERS["installer_missing"] + ".")
    request = json.dumps({"ssid": ssid, "password": password}) + "\n"
    try:
        done = subprocess.run(as_root(WIFI_JOIN, cwd=BUNDLE), input=request, capture_output=True, text=True,
                              timeout=WIFI_JOIN_TIMEOUT, cwd=str(BUNDLE))
    except subprocess.TimeoutExpired:
        raise WifiError(f"The join didn't finish within {WIFI_JOIN_TIMEOUT // 60} minutes.") from None
    except OSError:
        raise WifiError("systemd-run couldn't be run.") from None
    try:
        answer = json.loads(done.stdout or "null")
    except ValueError:
        answer = None
    if isinstance(answer, dict) and answer.get("outcome") in WIFI_JOIN_OUTCOMES:
        joined = answer["outcome"] == "joined"
        address = answer.get("address")
        return {"outcome": answer["outcome"],
                "error": None if joined else (_text(answer.get("error")) or "The network couldn't be joined."),
                "address": address if joined and isinstance(address, str) and len(address) <= 15 else None}
    if isinstance(answer, dict) and _text(answer.get("error")):
        raise WifiError(_text(answer.get("error")))
    if any(text in done.stderr for text in AS_ROOT_REFUSED):
        raise WifiError(ROOT_REFUSED)
    raise WifiError("The join failed.")


def _network(item: dict) -> dict | None:
    ssid = item.get("ssid")
    if not isinstance(ssid, str) or not ssid or len(ssid) > MAX_SSID:
        return None
    signal_dbm = item.get("signal")
    frequency = item.get("frequency")
    return {
        "ssid": ssid,
        "signal": signal_dbm if isinstance(signal_dbm, int) and not isinstance(signal_dbm, bool) and -150 <= signal_dbm <= 0 else None,
        "frequency": frequency if isinstance(frequency, int) and not isinstance(frequency, bool) and 0 < frequency < 100000 else None,
        "security": item.get("security") if item.get("security") in WIFI_SECURITY else None,
        "current": item.get("current") is True,
    }


class PasswordError(Exception):
    def __init__(self, status: HTTPStatus, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


_password_change = threading.Lock()


def password_problem(new: str) -> str | None:
    """Why `new` can't be the password, or None."""
    if len(new) < PASSWORD_MIN:
        return f"The new password needs at least {PASSWORD_MIN} characters."
    if len(new) > PASSWORD_MAX:
        return f"The new password can have at most {PASSWORD_MAX} characters."
    if new == QIDI_DEFAULT_PASSWORD:
        return "The new password can't be QIDI's default."
    if ":" in new or not new.isprintable():
        return "The new password can't have a colon or a control character."
    return None


def change_password(current: str, new: str) -> None:
    """Change the qidi password to `new` once `current` checks out; PasswordError when it doesn't change.

    Neither password is logged or kept."""
    problem = password_problem(new)
    if problem:
        raise PasswordError(HTTPStatus.BAD_REQUEST, "weak_password", problem)
    if not _password_change.acquire(blocking=False):
        raise PasswordError(HTTPStatus.CONFLICT, "password_change_running", "A password change is already running.")
    try:
        if not current or not current.isprintable() or not current_password_accepted(current):
            log("Password change refused: the current password was wrong")
            raise PasswordError(HTTPStatus.FORBIDDEN, "wrong_password", "The current password is wrong.")
        user = pwd.getpwuid(os.getuid()).pw_name
        try:
            done = subprocess.run(as_root(["chpasswd"]), input=f"{user}:{new}\n", stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE, text=True, timeout=PASSWORD_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            done = None
        if done is None or done.returncode != 0:
            refused = done is not None and any(text in done.stderr for text in AS_ROOT_REFUSED)
            log("Password change failed" + (": systemd-run refused" if refused else ""))
            raise PasswordError(HTTPStatus.INTERNAL_SERVER_ERROR, "failed",
                                ROOT_REFUSED if refused else "The password couldn't be changed.")
        log(f"Changed the {user} password")
    finally:
        _password_change.release()


def current_password_accepted(password: str) -> bool:
    """Whether sudo takes `password` as this user's; -k ignores a sudo ticket this service may hold."""
    try:
        done = subprocess.run(["sudo", "-k", "-S", "-p", "", "-v"], input=password + "\n", stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, text=True, timeout=PASSWORD_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


JOB_NAMES = {"update_now": "Update now", "uninstall": "Uninstall", "screen": "Touchscreen switch"}
JOB_STOPPED = {"update_now": "The update stopped before it finished.",
               "uninstall": "The uninstall stopped before it finished.",
               "screen": "The touchscreen switch stopped before it finished."}


def start_job(output, job_id: str, command: tuple[str, ...]) -> subprocess.Popen:
    # A fixed command line runs as root (as_root), from its own session, so it outlives this request and a restart of
    # this service; the shell only records its exit status.
    command = as_root(command, cwd=BUNDLE, env={JOB_ENV: job_id, "PYTHONUNBUFFERED": "1"})
    return subprocess.Popen(
        ["/bin/sh", "-c", '"$@"; echo $? > "$VO_STATUS_RC"', "sh", *command],
        cwd=str(BUNDLE),
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env={**os.environ, "VO_STATUS_RC": str(JOB_RC), JOB_ENV: job_id, "PYTHONUNBUFFERED": "1"},
    )


def auto_update_enabled() -> bool:
    return ENROLLMENT_FILE.is_file() and not ENROLLMENT_FILE.is_symlink()


def set_auto_update(enabled: bool) -> None:
    """Write or remove the enrollment marker, as auto_update.py does; the check reads it at its next run."""
    if enabled:
        tmp = ENROLLMENT_FILE.with_name(f".{ENROLLMENT_FILE.name}.{os.getpid()}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("1\n")
            os.replace(tmp, ENROLLMENT_FILE)
        finally:
            tmp.unlink(missing_ok=True)
    else:
        ENROLLMENT_FILE.unlink(missing_ok=True)


def experimental_updates() -> bool:
    return EXPERIMENTAL_FILE.is_file()


def _update_builds(version: str | None) -> tuple[str | None, str | None, bool | None]:
    """The installed build, the selected feed's build at the last check, and whether that check read the selected feed."""
    data = _read_json(AUTO_UPDATE_STATE_FILE, limit=MAX_STATUS_BYTES)
    if not isinstance(data, dict):
        return None, None, None
    installed = (_text(data.get("installed_checksum")) or _text(data.get("installed_build_id"))
                 if version and data.get("installed_version") == version else None)
    selected = "dev" if experimental_updates() else "release"
    checked = data.get("available_channel") if data.get("available_channel") in INSTALL_SOURCES else None
    available = _text(data.get("available_checksum")) if checked == selected else None
    return installed, available if available and len(available) == 64 else None, None if checked is None else checked == selected


def set_experimental_updates(enabled: bool) -> None:
    # Separate from checksum state: an older stable installer can rewrite that file.
    if enabled:
        EXPERIMENTAL_FILE.touch(mode=0o644, exist_ok=True)
    else:
        EXPERIMENTAL_FILE.unlink(missing_ok=True)


def zone(name):
    """The tzinfo for an IANA name the printer knows, or None (update_window.zone)."""
    if not isinstance(name, str) or not ZONE_NAME.match(name):
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        return None


def window_from(value) -> dict | None:
    """A posted or saved window, {"start", "end"} in whole hours that differ, or None; ValueError for anything else."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise ValueError('Expected "window" to be {"start": <hour>, "end": <hour>} or null.')
    hours = (value["start"], value["end"])
    if any(isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23 for hour in hours):
        raise ValueError("The window's hours must be whole hours from 0 to 23.")
    if hours[0] == hours[1]:
        raise ValueError("The window must start and end at different hours.")
    return {"start": hours[0], "end": hours[1]}


def update_settings() -> dict:
    data = _read_json(UPDATE_SETTINGS_FILE, limit=MAX_BODY)
    data = data if isinstance(data, dict) else {}
    try:
        window = window_from(data.get("window"))
    except ValueError:
        window = None
    name = data.get("timezone") if zone(data.get("timezone")) is not None else None
    source = data.get("timezone_source") if name and data.get("timezone_source") in TIMEZONE_SOURCES else None
    return {"window": window, "timezone": name, "timezone_source": source}


def save_update_settings(settings: dict) -> None:
    tmp = UPDATE_SETTINGS_FILE.with_name(f".{UPDATE_SETTINGS_FILE.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(settings, sort_keys=True, indent=2) + "\n")
        os.replace(tmp, UPDATE_SETTINGS_FILE)
    finally:
        tmp.unlink(missing_ok=True)


def in_window(settings: dict, now: datetime | None = None) -> bool:
    window = settings["window"]
    if window is None:
        return True
    hour = (now or datetime.now(dt_timezone.utc)).astimezone(zone(settings["timezone"]) or dt_timezone.utc).hour
    start, end = window["start"], window["end"]
    return start <= hour < end if start < end else hour >= start or hour < end


def window_blocker(settings: dict) -> dict:
    window = settings["window"]
    return {"code": "outside_window", "message": f"{OUTSIDE_WINDOW}, {window['start']:02d}:00–{window['end']:02d}:00 "
                                                 f"{settings['timezone'] or 'UTC'}"}


def status_body(jobs: Jobs, checks: CheckNow | None = None) -> dict:
    """The API's status: the status file, with what can change between checks read live."""
    data = _read_json(STATUS_FILE, limit=MAX_STATUS_BYTES)
    data = data if isinstance(data, dict) and data.get("schema") == STATUS_SCHEMA else {}
    release = _record(data.get("release"))
    installed = _installed_release() or _text(release.get("installed"))
    printer = _record(data.get("printer"))
    check = _record(data.get("check"))
    admission, admitted_at = _admission()
    enabled = auto_update_enabled()
    settings = update_settings()
    installed_build, available_build, source_checked = _update_builds(installed)
    outside = not in_window(settings)
    live = live_printer()
    run_busy = jobs.busy() or _run_active(_record(data.get("run")))
    busy = run_busy or installer_lock_held()
    checking = bool(checks and checks.running()) or timer_check_running()
    pending = [item for item in map(_pending, _records(data.get("pending")))
               if item is not None and _still_waiting(item, installed)]
    channel, commit = release_build(installed)
    selected_channel = "dev" if experimental_updates() else "release"
    # A release the last check found on the other feed isn't waiting any more, and one found waiting from the other
    # feed than the installed build's goes once a manual install has put a build from the selected feed in place.
    pending = [item for item in pending if item["kind"] != "release" or (
        source_checked is not False and not (item["source_change"] and channel == selected_channel))]
    for item in pending:
        item["blocked_by"] = _live_blockers(item["blocked_by"], live, enabled,
                                            window_blocker(settings) if outside else None)
    body = {
        "schema": STATUS_SCHEMA,
        "updated_at": _text(data.get("updated_at")),
        "release": {"installed": installed, "channel": channel, "commit": commit},
        "printer": {
            "id": _text(printer.get("id")) or _text(admission.get("printer")),
            "name": _text(printer.get("name")),
            "firmware": _qidi_firmware() or _text(printer.get("firmware")),
            "target_firmware": _text(printer.get("target_firmware")) or _text(admission.get("target_firmware")),
        },
        "auto_update": {"enabled": enabled, "experimental": experimental_updates(), "installed_build": installed_build,
                        "available_build": available_build, "source_checked": source_checked, "scheduled": AUTO_UPDATE_TIMER.is_file(), **settings,
                        "in_window": not outside},
        "check": {
            "at": _text(check.get("at")),
            "result": check.get("result") if check.get("result") in ("ok", "failed") else None,
            "message": _text(check.get("message")) or "",
            "next_at": next_check_at(),
            "running": checking,
        },
        "check_now": {**_check_now(run_busy, checking), "last": checks.current() if checks else None},
        "pending": pending,
        "boards": _boards(_records(data.get("boards")), admission, admitted_at),
        "run": _run(data.get("run")),
        "progress": _progress(),
        "job": jobs.current(data.get("run")),
        "busy": busy,
        "printer_busy": live is not None and "printing" in live,
        "update_now": _update_now(run_busy, live, checking),
        "uninstall": _uninstall(run_busy, live, checking),
        "klipper": klipper_body(live, run_busy),
        "screen": screen_body(live, run_busy, checking),
    }
    body["support"] = {"issue_url": support_issue_url(body)}
    return body


# ---- which Klipper runs ------------------------------------------------------------------------------------------------


_klipper_check = {"key": None, "until": 0.0, "value": None}
_klipper_check_lock = threading.Lock()
# The restart a switch asked for: running is reported as unknown until Moonraker has restarted Klipper, as the Klipper
# it reports before then is the one being replaced.
_klipper_restart = {"error": None, "restarting": False}


def klipper_choice() -> str:
    """The Klipper the operator chose; QIDI's when nothing readable says otherwise."""
    data = _read_json(KLIPPER_CHOICE_FILE, limit=MAX_BODY)
    return "valve_oil" if isinstance(data, dict) and data.get("use") == "valve_oil" else "qidi"


def save_klipper_choice(use: str, source: str) -> None:
    """Write the choice file whole, flushed, so a power cut leaves the old choice or the new one."""
    tmp = KLIPPER_CHOICE_FILE.with_name(f".{KLIPPER_CHOICE_FILE.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"use": use, "changed_at": _now(), "source": source}, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, KLIPPER_CHOICE_FILE)
    finally:
        tmp.unlink(missing_ok=True)


def run_klipper_check() -> dict | None:
    """The launcher's --check: what it would start, without starting anything; None when it doesn't answer."""
    try:
        result = subprocess.run([str(KLIPPER_PYTHON), "-I", "-S", str(KLIPPER_LAUNCHER), "--check"],
                                capture_output=True, text=True, timeout=KLIPPER_CHECK_TIMEOUT, stdin=subprocess.DEVNULL)
        data = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if result.returncode == 0 and isinstance(data, dict) else None


def klipper_check() -> dict:
    """{available, unavailable_reason, reason, version} from the launcher's check, kept until a file it reads changes
    or KLIPPER_CHECK_CACHE_SECONDS pass, as each check starts a Python."""
    if not KLIPPER_LAUNCHER.is_file():
        return {"available": False, "unavailable_reason": KLIPPER_NOT_INSTALLED, "reason": None, "version": None}
    key = tuple(_stat_key(path) for path in (KLIPPER_LAUNCHER, KLIPPER_CHOICE_FILE, KLIPPER_STATUS_FILE, KLIPPER_TREE))
    with _klipper_check_lock:
        now = time.monotonic()
        if _klipper_check["key"] == key and now < _klipper_check["until"]:
            return _klipper_check["value"]
        data = run_klipper_check()
        if data is None:
            value = {"available": False, "unavailable_reason": "Valve Oil's Klipper launcher didn't answer its check",
                     "reason": None, "version": None}
        else:
            available = data.get("available") is True
            value = {
                "available": available,
                "unavailable_reason": None if available else (_text(data.get("unavailable_reason")) or "unknown"),
                "reason": _text(data.get("reason")),
                "version": _text(data.get("version")),
            }
        _klipper_check.update(key=key, until=now + KLIPPER_CHECK_CACHE_SECONDS, value=value)
        return value


def _stat_key(path: Path):
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


def klipper_process() -> dict:
    """The Klipper Moonraker knows of: {moonraker: answered, state: Klipper's state, path: its klippy folder's parent}."""
    try:
        info = _moonraker_get("/printer/info")
        return {"moonraker": True, "state": _text(info.get("state")), "path": _text(info.get("klipper_path"))}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        # Moonraker answers this while Klipper isn't connected to it.
        return {"moonraker": True, "state": _text(_moonraker_get("/server/info").get("klippy_state")), "path": None}
    except (OSError, ValueError, KeyError, TypeError):
        return {"moonraker": False, "state": None, "path": None}


def _moonraker_get(path: str) -> dict:
    with urllib.request.urlopen(f"{MOONRAKER}{path}", timeout=2.0) as response:
        result = json.load(response)["result"]
    if not isinstance(result, dict):
        raise ValueError("result")
    return result


def _tree_of(path: str | None) -> str | None:
    if path is None:
        return None
    root = str(KLIPPER_TREE)
    return "valve_oil" if path == root or path.startswith(root + "/") else "qidi"


def klipper_printing(live: tuple[str, ...] | None, process: dict) -> bool | None:
    """Whether a print is running or paused; None when that isn't known. A Klipper that isn't ready isn't printing."""
    if live is not None:
        return "printing" in live
    if process["moonraker"] and process["state"] != "ready":
        return False
    return None


def klipper_blockers(use: str, printing: bool | None, busy: bool, check: dict) -> list[dict]:
    """Every reason POST api/klipper wouldn't switch to `use` now. Going back to QIDI's Klipper needs only no print and
    no installer run, as QIDI's is the way out when Valve Oil's doesn't start."""
    codes = ["printer_state_unknown"] if printing is None else ["printing"] if printing else []
    if busy:
        codes.append("run_in_progress")
    elif installer_lock_held():
        codes.append("installer_busy")
    blocked = [{"code": code, "message": KLIPPER_SWITCH_BLOCKERS[code]} for code in codes]
    if use != "valve_oil":
        return blocked
    if FIRMWARE_UPDATE_RECORD.exists():
        blocked.append({"code": "firmware_update_pending", "message": KLIPPER_SWITCH_BLOCKERS["firmware_update_pending"]})
    recovery = [message for path, message in RECOVERY_FILES.items() if path.exists()]
    if recovery:
        blocked.append({"code": "recovery_required", "message": "; ".join(recovery)})
    if not check["available"]:
        reason = check["unavailable_reason"]
        blocked.append({"code": "valve_oil_unavailable",
                        "message": KLIPPER_SWITCH_BLOCKERS["valve_oil_unavailable"] + (f": {reason}" if reason else "")})
    return blocked


def klipper_body(live: tuple[str, ...] | None, busy: bool, process: dict | None = None) -> dict:
    """The status's klipper block (see the module's docstring)."""
    selected = klipper_choice()
    check = klipper_check()
    launch = _record(_read_json(KLIPPER_STATUS_FILE, limit=MAX_BODY * 4))
    process = process or klipper_process()
    # Moonraker's Klipper is the one running; the launcher's record stands in while Klipper isn't connected to it.
    running = _tree_of(process["path"])
    if running is None and launch.get("running") in KLIPPER_CHOICES:
        running = launch["running"]
    if _klipper_restart["restarting"]:
        running = None
    fallback = None
    if selected == "valve_oil" and running == "qidi":
        fallback = (_text(launch.get("reason")) if launch.get("running") == "qidi" else None) or check["reason"] \
            or (None if check["available"] else check["unavailable_reason"])
    to = "qidi" if selected == "valve_oil" else "valve_oil"
    blocked = klipper_blockers(to, klipper_printing(live, process), busy, check)
    return {
        "available": check["available"],
        "unavailable_reason": check["unavailable_reason"],
        "selected": selected,
        "running": running,
        "fallback_reason": fallback,
        "version": check["version"] or _text(launch.get("version")),
        "restart_error": _klipper_restart["error"],
        "switch": {"to": to, "allowed": not blocked, "blocked_by": blocked},
    }


def switch_klipper(use: str, source: str, jobs: Jobs) -> dict:
    """Record `use` for the launcher and restart Klipper a moment later; Conflict when it can't switch now."""
    data = _read_json(STATUS_FILE, limit=MAX_STATUS_BYTES)
    run = _record(data.get("run")) if isinstance(data, dict) else {}
    busy = jobs.busy() or _run_active(run)
    process = klipper_process()
    live = live_printer()
    blocked = klipper_blockers(use, klipper_printing(live, process), busy, klipper_check())
    if blocked:
        raise Conflict("Klipper can't be switched now: " + "; ".join(item["message"] for item in blocked) + ".", blocked)
    try:
        save_klipper_choice(use, source)
        # The launcher writes both again at the next start; a stale one would describe the Klipper before this switch.
        KLIPPER_STATUS_FILE.unlink(missing_ok=True)
        KLIPPER_READY_FILE.unlink(missing_ok=True)
    except OSError as exc:
        log(f"Klipper choice failed: {exc}")
        raise RequestError(HTTPStatus.INTERNAL_SERVER_ERROR, "The Klipper choice could not be saved.") from exc
    _klipper_restart.update(error=None, restarting=True)
    log(f"Klipper: {use} chosen from the {source}; restarting Klipper")
    threading.Thread(target=_restart_klipper_later, daemon=True).start()
    return klipper_body(live, busy, process)


def _restart_klipper_later() -> None:
    time.sleep(KLIPPER_RESTART_DELAY)
    try:
        restart_klipper()
    except PrintRunning as exc:
        _klipper_restart["error"] = f"Klipper wasn't restarted because {exc}; restart Klipper once no print is running to finish switching"
        log(f"Klipper restart for the switch refused: {exc}")
        return
    except (OSError, ValueError) as exc:
        _klipper_restart["error"] = "Moonraker didn't restart Klipper; restart Klipper to finish switching"
        log(f"Klipper restart failed: {exc}")
        return
    finally:
        _klipper_restart["restarting"] = False
    try:
        firmware_restart_if_board_shut_down()
    except (OSError, ValueError, PrintRunning) as exc:
        log(f"Klipper firmware restart after the switch failed: {exc}")


def firmware_restart_if_board_shut_down(wait: float = 60.0) -> None:
    """A board left shut down by the Klipper before the switch stays so across a service restart (the Smart 5's
    mainboard does), and the new Klipper stops with "Can not update MCU ... as it is shutdown" until a firmware
    restart. Give it that one."""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(2.0)
        try:
            with urllib.request.urlopen(f"{MOONRAKER}/printer/info", timeout=5.0) as response:
                info = json.loads(response.read().decode("utf-8")).get("result") or {}
        except (OSError, ValueError):
            continue
        state, message = info.get("state"), str(info.get("state_message") or "")
        if state == "ready" or state == "shutdown":
            return
        if state == "error":
            if "as it is shutdown" in message:
                log("Klipper: a board is still shut down; firmware restart")
                ensure_no_print()  # a halted Klipper can't print; checked all the same
                request = urllib.request.Request(f"{MOONRAKER}/printer/firmware_restart", data=b"", method="POST")
                with urllib.request.urlopen(request, timeout=30.0) as response:
                    response.read()
            return


class PrintRunning(Exception):
    """A print is running or paused, or its state can't be read, so Klipper isn't restarted under it."""


def ensure_no_print() -> None:
    """Raise PrintRunning unless no print can be running: Klipper isn't ready, or it reports none running, paused, or
    starting. installer/runtime/printer_disruption.py checks the same before the installer ends a print's services."""
    if _klipper_state() not in ("ready", None):
        return
    try:
        status = _moonraker_objects(("print_stats", "virtual_sdcard", "pause_resume"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PrintRunning("the print state can't be read") from exc
    state = _record(status.get("print_stats")).get("state")
    active = _record(status.get("virtual_sdcard")).get("is_active")
    if not isinstance(state, str) or not isinstance(active, bool):
        raise PrintRunning("the print state can't be read")
    if active or state in ("printing", "paused", "extracting") or _record(status.get("pause_resume")).get("is_paused") is True:
        raise PrintRunning("a print is running or paused")


def restart_klipper() -> None:
    """Ask Moonraker to restart the Klipper service, as installer/runtime/process_restart.py does, once no print is
    running: the switch was allowed a moment ago, and a print may have started since."""
    ensure_no_print()
    request = urllib.request.Request(f"{MOONRAKER}/machine/services/restart", data=b'{"service": "klipper"}',
                                     method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30.0) as response:
        response.read()


# ---- which touchscreen app runs ------------------------------------------------------------------------------------------

# installer/runtime/touchscreen.py and vo_screen_service.py: the operator's choice, the VO screen's unit and the marker
# of its checked copy, and the record its fallback unit writes when it keeps failing.
SCREEN_CHOICE_FILE = PRINTER_DATA / ".vo_screen.json"
SCREEN_CHOICES = ("valve_oil", "qidi")
SCREEN_SOURCES = ("ui", "screen")
SCREEN_FALLBACK_FILE = Path("/run/vo-screen-fallback.json")
VO_SCREEN_UNIT_FILE = Path("/etc/systemd/system/vo-screen.service")
VO_SCREEN_APP_MARKER = Path("/usr/local/lib/vo-screen/.vo-screen")
SCREEN_UNITS = {"valve_oil": "/org/freedesktop/systemd1/unit/vo_2dscreen_2eservice",
                "qidi": "/org/freedesktop/systemd1/unit/qidi_2dclient_2eservice"}
SCREEN_FALLBACK_REASONS = ("failed", "unsupported_panel")
SCREEN_SWITCH_BLOCKERS = {
    "printing": "a print is running, paused, or starting",
    "printer_state_unknown": "Klipper didn't report whether a print is running",
    "run_in_progress": UPDATE_NOW_BLOCKERS["run_in_progress"],
    "installer_busy": UPDATE_NOW_BLOCKERS["installer_busy"],
    "check_running": CHECK_NOW_BLOCKERS["check_running"],
    "firmware_update_pending": "a QIDI firmware update hasn't finished",
    "vo_screen_unavailable": "the VO screen isn't installed; run the Valve Oil installer",
    "installer_missing": UPDATE_NOW_BLOCKERS["installer_missing"],
}
_screen_running = {"until": 0.0, "value": None}


def screen_choice() -> str:
    """The touchscreen app chosen; the VO screen without a readable choice, as its start check reads it."""
    data = _read_json(SCREEN_CHOICE_FILE, limit=MAX_BODY)
    use = data.get("use") if isinstance(data, dict) else None
    return use if use in SCREEN_CHOICES else "valve_oil"


def vo_screen_installed() -> bool:
    return VO_SCREEN_UNIT_FILE.is_file() and VO_SCREEN_APP_MARKER.is_file()


def screen_fallback() -> dict | None:
    """The VO screen's fallback this boot, with the reason and the VO screen's last line in its journal."""
    if not SCREEN_FALLBACK_FILE.exists():
        return None
    data = _record(_read_json(SCREEN_FALLBACK_FILE, limit=MAX_BODY * 4))
    return {"reason": data.get("reason") if data.get("reason") in SCREEN_FALLBACK_REASONS else "failed",
            "error": _text(data.get("error")), "at": _text(data.get("at"))}


def screen_running() -> str | None:
    """The touchscreen app running, "valve_oil" or "qidi", from systemd's unit properties; None when neither runs."""
    now = time.monotonic()
    if now < _screen_running["until"]:
        return _screen_running["value"]
    value = None
    for use, unit in SCREEN_UNITS.items():
        try:
            result = subprocess.run(["busctl", "get-property", "org.freedesktop.systemd1", unit,
                                     "org.freedesktop.systemd1.Unit", "ActiveState"], capture_output=True, text=True,
                                    timeout=2.0)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0 and result.stdout.split() in (["s", '"active"'], ["s", '"activating"']):
            value = use
            break
    _screen_running.update(until=now + CHECK_STATE_CACHE_SECONDS, value=value)
    return value


def screen_blockers(use: str, live: tuple[str, ...] | None, busy: bool, checking: bool) -> list[dict]:
    """Every reason POST api/screen wouldn't switch to `use` now. A heater that is on, or a Klipper stopped on an
    error, doesn't stop it: the switch only changes which app draws the screen."""
    codes = ["printer_state_unknown"] if live is None else ["printing"] if "printing" in live else []
    if busy:
        codes.append("run_in_progress")
    elif installer_lock_held():
        codes.append("installer_busy")
    elif checking:
        codes.append("check_running")
    if FIRMWARE_UPDATE_RECORD.exists():
        codes.append("firmware_update_pending")
    if use == "valve_oil" and not vo_screen_installed():
        codes.append("vo_screen_unavailable")
    if not (BUNDLE / "installer/runtime/bootstrap.py").is_file():
        codes.append("installer_missing")
    blocked = [{"code": code, "message": SCREEN_SWITCH_BLOCKERS[code]} for code in codes]
    recovery = [message for path, message in RECOVERY_FILES.items() if path.exists()]
    if recovery:
        blocked.append({"code": "recovery_required", "message": "; ".join(recovery)})
    return blocked


def screen_body(live: tuple[str, ...] | None, busy: bool, checking: bool) -> dict:
    """The status's screen block (see the module's docstring)."""
    selected = screen_choice()
    running = screen_running()
    fallback = screen_fallback() if selected == "valve_oil" else None
    # The switch offers the app that isn't on the screen: the VO screen again while it has fallen back.
    on_screen = running or ("qidi" if fallback is not None or selected == "qidi" else "valve_oil")
    to = "qidi" if on_screen == "valve_oil" else "valve_oil"
    blocked = screen_blockers(to, live, busy, checking)
    return {
        "selected": selected,
        "installed": vo_screen_installed(),
        "running": running,
        "fallback": fallback,
        "switch": {"to": to, "allowed": not blocked, "blocked_by": blocked},
    }


# ---- support -----------------------------------------------------------------------------------------------------------


def release_build(installed: str | None) -> tuple[str | None, str | None]:
    """The channel and short commit of the installed release: as its successful install recorded them, or, when an
    earlier updater wrote over that record, from the RELEASE_METADATA.yaml of the bundle in ~/valve-oil for the same
    version (installer/runtime/auto_update.py installed_release_channel)."""
    if not installed:
        return None, None
    fields = _read_json(AUTO_UPDATE_STATE_FILE, limit=MAX_STATUS_BYTES)
    if isinstance(fields, dict) and fields.get("installed_version") == installed:
        channel, commit = fields.get("installed_channel"), _text(fields.get("installed_commit"))
    else:
        fields = {}
        try:
            with RELEASE_METADATA.open("r", encoding="utf-8") as handle:
                for line in handle.read(4096).splitlines():
                    key, separator, value = line.partition(":")
                    if separator:
                        fields[key.strip()] = value.strip().strip('"').strip("'")
        except (OSError, UnicodeDecodeError):
            return None, None
        if fields.get("package_version") != installed:
            return None, None
        channel, commit = fields.get("channel"), fields.get("git_short_sha")
    channel = channel if channel in INSTALL_SOURCES else None
    return channel, commit if isinstance(commit, str) and COMMIT.fullmatch(commit) else None


def printer_details(status: dict) -> str:
    """The bug report's "Printer details", as docs/troubleshooting.md's block prints them, from files only. As
    installer/runtime/board_firmware.py printer_details does, only values of known shape go in: nothing that can carry
    a hostname, user name, address, or network name."""
    release = status["release"]
    if release["installed"]:
        build = (" (dev build" + (f" {release['commit']}" if release["commit"] else "") + ")") if release["channel"] == "dev" else ""
        lines = [f"Valve Oil: {release['installed']}{build}"]
    else:
        lines = ["Valve Oil: not installed"]
    manifest = _read_json(FIRMWARE_MANIFEST)
    if isinstance(manifest, dict):
        for name, part in manifest.items():
            fields = (name, *(part.get(key) for key in ("version", "file"))) if isinstance(part, dict) else ()
            if fields and all(isinstance(field, str) and PLAIN.match(field) for field in fields):
                lines.append("{}: {} ({})".format(*fields))
    else:
        lines.append("Firmware manifest: unreadable")
    try:
        box_cfg = BOX_CFG.read_text(encoding="utf-8", errors="replace")
        lines.append("USB Boxes in box.cfg: " + str(len(re.findall(r"^\[mcu mcu_box", box_cfg, re.M))))
    except OSError:
        lines.append("USB Boxes in box.cfg: no box.cfg")
    kernel = os.uname().release
    lines.append("Kernel: " + (kernel if re.match(r"^[A-Za-z0-9._+-]{1,80}$", kernel) else "unrecognized"))
    lines.append("Auto-updates: " + ("on" if status["auto_update"]["enabled"] else "off"))
    klipper = status.get("klipper") or {}
    names = {"valve_oil": "Valve Oil's", "qidi": "QIDI's"}
    line = (f"Klipper: {names.get(klipper.get('running'), 'unknown')} running,"
            f" {names.get(klipper.get('selected'), 'unknown')} selected")
    version = klipper.get("version")
    if not klipper.get("available"):
        line += "; Valve Oil's Klipper not available"
    elif isinstance(version, str) and PLAIN.match(version):
        line += f"; Valve Oil's Klipper {version}"
    lines.append(line)
    try:
        lines.append("zram: " + ("on" if "zram" in Path("/proc/swaps").read_text(encoding="utf-8") else "off"))
    except OSError:
        lines.append("zram: unknown")
    return "\n".join(lines)


def support_issue_url(status: dict) -> str:
    """The bug report form with what the printer knows filled in by field ID; printer details are left out of a link
    that would be too long to pass on."""
    fields = {"template": SUPPORT_ISSUE_TEMPLATE}
    if status["printer"]["name"] in SUPPORT_ISSUE_PRINTERS:
        fields["printer"] = status["printer"]["name"]
    if status["release"]["channel"] in INSTALL_SOURCES:
        fields["install_source"] = INSTALL_SOURCES[status["release"]["channel"]]
    fields["printer_details"] = printer_details(status)
    url = ISSUE_URL_PREFIX + urllib.parse.urlencode(fields, quote_via=urllib.parse.quote)
    if len(url) > MAX_ISSUE_URL:
        del fields["printer_details"]
        url = ISSUE_URL_PREFIX + urllib.parse.urlencode(fields, quote_via=urllib.parse.quote)
    return url


def support_files() -> list[tuple[str, Path]]:
    """What a support issue needs, by its name in the bundle: Klipper's and Moonraker's logs, today's and the last
    rotated one, Valve Oil's Box link log and Klipper modules report, what Valve Oil's own runs wrote, and the last
    Diagnostics report."""
    files = []
    for name in ("klippy.log", "moonraker.log"):
        files.append((f"logs/{name}", LOGS / name))
        rotated = sorted(LOGS.glob(f"{name}.*"), key=_mtime)
        if rotated:
            files.append((f"logs/{rotated[-1].name}", rotated[-1]))
    files.append(("logs/vo_box_link.log", LOGS / "vo_box_link.log"))
    files.append(("logs/vo_klipper_modules.json", LOGS / "vo_klipper_modules.json"))
    files += [
        ("valve-oil/update-now.log", JOB_LOG),
        ("valve-oil/addon-change.log", CACHE / "addons/job.log"),
        ("valve-oil/firmware-update.log", CACHE / "firmware-update/update.log"),
        ("valve-oil/qidi-package.log", CACHE / "firmware-update/qidi-package.log"),
        ("valve-oil/firmware-update-result.json", FIRMWARE_UPDATE_RESULT),
        ("valve-oil/diagnostics.txt", DIAGNOSTICS_REPORT),
        ("valve-oil/RELEASE_METADATA.yaml", RELEASE_METADATA),
        ("valve-oil/klipper-choice.json", KLIPPER_CHOICE_FILE),
        ("valve-oil/klipper-launch.json", KLIPPER_STATUS_FILE),
        ("firmware_manifest.json", FIRMWARE_MANIFEST),
    ]
    return [(name, path) for name, path in files if path.is_file() and not path.is_symlink()]


def support_bundle(status: dict):
    """The support bundle as an unnamed temporary file, read from the start: the status and printer details this
    service reports, and the newest SUPPORT_LOG_BYTES of each file in support_files."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    handle = tempfile.TemporaryFile(dir=STATE_DIR)
    try:
        with zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("printer-details.txt", printer_details(status) + "\n")
            archive.writestr("valve-oil-status.json", json.dumps(status, indent=2) + "\n")
            for name, path in support_files():
                _add_tail(archive, name, path)
        handle.seek(0)
    except BaseException:
        handle.close()
        raise
    return handle


def support_bundle_name(status: dict) -> str:
    printer = status["printer"]["id"] if PLAIN.match(status["printer"]["id"] or "") else "printer"
    return f"valve-oil-support-{printer}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.zip"


def _add_tail(archive: zipfile.ZipFile, name: str, path: Path) -> None:
    try:
        with path.open("rb") as source:
            size = os.fstat(source.fileno()).st_size
            info = zipfile.ZipInfo(name, time.localtime(os.fstat(source.fileno()).st_mtime)[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            with archive.open(info, "w") as target:
                if size > SUPPORT_LOG_BYTES:
                    source.seek(size - SUPPORT_LOG_BYTES)
                    source.readline()  # the rest of a line cut in two
                    target.write(f"[The start of this {size // (1024 * 1024)} MB file is left out.]\n".encode())
                shutil.copyfileobj(source, target, 1024 * 1024)
    except OSError as exc:
        log(f"Support bundle left out {name}: {exc}")


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


# ---- what the printer is doing now --------------------------------------------------------------------------------


def live_printer() -> tuple[str, ...] | None:
    """The printer-state blockers that hold now, as the installer's checks see them (firmware_update.printer_blockers):
    printing (or paused), heaters_on, klipper_not_ready, or printer_state_unknown; None when Moonraker can't be
    read."""
    try:
        status = _moonraker_objects(("print_stats", "virtual_sdcard", "webhooks", "heaters"))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    state = _record(status.get("print_stats")).get("state")
    if not isinstance(state, str) or not state:
        # A Klipper halted on an error has no print state; nothing is updated onto it.
        return ("klipper_not_ready",) if _klipper_state() == "error" else ("printer_state_unknown",)
    active = _record(status.get("virtual_sdcard")).get("is_active")
    if not isinstance(active, bool):
        return ("printer_state_unknown",)
    if active or state in ("printing", "paused", "extracting"):
        return ("printing",)
    if _record(status.get("webhooks")).get("state") != "ready":
        return ("klipper_not_ready",)
    heaters = _record(status.get("heaters")).get("available_heaters")
    if not isinstance(heaters, list) or not all(isinstance(name, str) and name for name in heaters):
        return ("printer_state_unknown",)
    if not heaters:
        return ()
    try:
        targets = _moonraker_objects(tuple(heaters))
        heating = any(_finite(_record(targets.get(name)).get("target")) != 0 for name in heaters)
    except (OSError, ValueError, KeyError, TypeError):
        return ("printer_state_unknown",)
    return ("heaters_on",) if heating else ()


def _moonraker_objects(names: tuple[str, ...]) -> dict:
    """Klipper's status of the named objects through Moonraker, or from Klipper's API socket when Moonraker doesn't
    answer; what Moonraker answers, even an error, stands."""
    query = "&".join(urllib.parse.quote(name, safe="") for name in names)
    try:
        with urllib.request.urlopen(f"{MOONRAKER}/printer/objects/query?{query}", timeout=2.0) as response:
            status = json.load(response)["result"]["status"]
    except urllib.error.HTTPError:
        raise
    except OSError:
        status = _klipper_api("objects/query", {"objects": {name: None for name in names}})["status"]
    if not isinstance(status, dict):
        raise ValueError("status")
    return status


def _klipper_state() -> str | None:
    try:
        with urllib.request.urlopen(f"{MOONRAKER}/printer/info", timeout=2.0) as response:
            return _text(json.load(response)["result"]["state"])
    except urllib.error.HTTPError:
        return None
    except OSError:
        try:
            return _text(_klipper_api("info", {}).get("state"))
        except (OSError, ValueError, KeyError, TypeError):
            return None
    except (ValueError, KeyError, TypeError):
        return None


def _klipper_api(method: str, params: dict, timeout: float = 2.0) -> dict:
    """One request on Klipper's API socket, JSON ended by 0x03 as Moonraker sends them; OSError or ValueError when
    Klipper doesn't answer it."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(KLIPPER_API_SOCKET))
        sock.sendall(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\x03")
        deadline = time.monotonic() + timeout
        buffer = b""
        while True:
            while b"\x03" not in buffer:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Klipper didn't answer {method}")
                sock.settimeout(remaining)
                data = sock.recv(65536)
                if not data:
                    raise ConnectionError("Klipper closed its API socket")
                buffer += data
            raw, buffer = buffer.split(b"\x03", 1)
            message = json.loads(raw)
            if isinstance(message, dict) and message.get("id") == 1:
                result = message.get("result")
                if not isinstance(result, dict):
                    raise ValueError(f"Klipper refused {method}")
                return result


def _finite(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value in (float("inf"), float("-inf")):
        raise ValueError(value)
    return float(value)


def _live_blockers(recorded: list[dict], live: tuple[str, ...] | None, enabled: bool,
                   outside: dict | None = None) -> list[dict]:
    """Why a waiting update hasn't run: nothing while automatic updates are off; otherwise what the check recorded,
    with the printer's state as it is now when Moonraker answers, and the update window as it is now."""
    if not enabled:
        return []
    recorded = [blocker for blocker in recorded if blocker["code"] != "outside_window"]
    window = [outside] if outside else []
    if live is None:
        return window + recorded
    kept = [blocker for blocker in recorded if blocker["code"] not in LIVE_BLOCKERS]
    return [{"code": code, "message": LIVE_BLOCKERS[code]} for code in live] + window + kept


def _check_now(busy: bool, checking: bool) -> dict:
    """Whether POST api/check-now starts a check now: every reason it would refuse."""
    codes = ["check_running"] if checking else []
    if busy:
        codes.append("run_in_progress")
    elif installer_lock_held():
        codes.append("installer_busy")
    if not (BUNDLE / "installer/runtime/bootstrap.py").is_file():
        codes.append("installer_missing")
    blocked = [{"code": code, "message": CHECK_NOW_BLOCKERS[code]} for code in codes]
    return {"allowed": not blocked, "blocked_by": blocked}


def _update_now(busy: bool, live: tuple[str, ...] | None, checking: bool = False) -> dict:
    """Whether POST api/update-now starts a run now: every reason it would refuse, or the run would stop at once."""
    codes = []
    if busy:
        codes.append("run_in_progress")
    elif installer_lock_held():
        codes.append("installer_busy")
    elif checking:
        codes.append("check_running")
    codes.extend(live if live is not None else ("printer_state_unknown",))
    blocked = [{"code": code, "message": LIVE_BLOCKERS.get(code) or CHECK_NOW_BLOCKERS[code]} for code in codes]
    # While a firmware update is recorded, update now continues it, and only a board's rescue has to come first
    # (installer/runtime/firmware_update.py resume_blocker); its installer step deals with an installer recovery.
    recorded = FIRMWARE_UPDATE_RECORD.exists()
    recovery = [message for path, message in RECOVERY_FILES.items()
                if path.exists() and not (recorded and path.name == ".vo_recovery_required")]
    if recovery:
        blocked.append({"code": "recovery_required", "message": "; ".join(recovery)})
    if not (BUNDLE / "installer/runtime/bootstrap.py").is_file():
        blocked.append({"code": "installer_missing", "message": UPDATE_NOW_BLOCKERS["installer_missing"]})
    return {"allowed": not blocked, "blocked_by": blocked}


def _uninstall(busy: bool, live: tuple[str, ...] | None, checking: bool = False) -> dict:
    """Whether POST api/uninstall starts one now: every reason it would refuse, or the uninstall would stop at once."""
    codes = []
    if busy:
        codes.append("run_in_progress")
    elif installer_lock_held():
        codes.append("installer_busy")
    elif checking:
        codes.append("check_running")
    # The uninstall's own check lets a Klipper halted on an error through (safety.ensure_printer_idle allow_halted).
    codes.extend(code for code in (live if live is not None else ("printer_state_unknown",)) if code != "klipper_not_ready")
    if FIRMWARE_UPDATE_RECORD.exists():
        codes.append("firmware_update_pending")
    blocked = [{"code": code, "message": LIVE_BLOCKERS.get(code) or UNINSTALL_BLOCKERS.get(code) or CHECK_NOW_BLOCKERS[code]}
               for code in codes]
    recovery = [message for path, message in RECOVERY_FILES.items() if path.exists()]
    if recovery:
        blocked.append({"code": "recovery_required", "message": "; ".join(recovery)})
    if not (BUNDLE / "installer/runtime/bootstrap.py").is_file():
        blocked.append({"code": "installer_missing", "message": UNINSTALL_BLOCKERS["installer_missing"]})
    return {"allowed": not blocked, "blocked_by": blocked}


def installer_lock_held() -> bool:
    """Whether an installer run holds its lock, from the kernel's lock table, without taking the lock. Shared holds (a print
    start in Klipper, an update check that only reads, the Box monitor's probe) don't count."""
    try:
        info = INSTALLER_LOCK.stat()
        table = PROC_LOCKS.read_text(encoding="utf-8")
    except OSError:
        return False
    device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    for line in table.splitlines():
        fields = line.split()
        if len(fields) > 5 and fields[1] == "FLOCK" and fields[3] == "WRITE" and fields[5] == device:
            return True
    return False


_next_check = {"until": 0.0, "value": None}


def next_check_at() -> str | None:
    """When the update check's timer next runs it, from systemd's timer properties, which need no privilege."""
    if not AUTO_UPDATE_TIMER.is_file():
        return None
    now = time.monotonic()
    if now < _next_check["until"]:
        return _next_check["value"]
    value = None
    realtime = read_timer_property("NextElapseUSecRealtime")
    if realtime:
        value = _iso(realtime / 1e6)
    else:
        monotonic = read_timer_property("NextElapseUSecMonotonic")
        if monotonic:
            value = _iso(time.time() + monotonic / 1e6 - time.clock_gettime(time.CLOCK_MONOTONIC))
    _next_check.update(until=now + NEXT_CHECK_CACHE_SECONDS, value=value)
    return value


def read_timer_property(name: str) -> int | None:
    """A uint64 property of the timer's org.freedesktop.systemd1.Timer interface; None when unset or unreadable."""
    try:
        result = subprocess.run(["busctl", "get-property", "org.freedesktop.systemd1", TIMER_OBJECT,
                                 "org.freedesktop.systemd1.Timer", name], capture_output=True, text=True, timeout=2.0)
        kind, value = result.stdout.split()
        number = int(value)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return number if result.returncode == 0 and kind == "t" and 0 < number < 2 ** 64 - 1 else None


def _iso(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def _pending(item: dict) -> dict | None:
    if item.get("kind") not in PENDING_KINDS:
        return None
    return {
        "kind": item["kind"],
        "version": _text(item.get("version")),
        "current": _text(item.get("current")),
        "board": _text(item.get("board")),
        "reinstall": item["kind"] == "release" and item.get("reinstall") is True,
        "source_change": item["kind"] == "release" and item.get("source_change") is True,
        "blocked_by": [
            {"code": _text(blocker.get("code")), "message": _text(blocker.get("message")) or _text(blocker.get("code"))}
            for blocker in _records(item.get("blocked_by"))
            if _text(blocker.get("code"))
        ],
    }


def _still_waiting(item: dict | None, installed: str | None) -> bool:
    # A manual install of the waiting release, or of a later one, ends the wait before the next check rewrites the
    # file. Installing the same release again doesn't change its version, so that install removes a reinstall item
    # itself. An item from the other feed can carry the installed version; status_body drops it once the installed
    # build is from the selected feed.
    if item is None or item["reinstall"] or item["source_change"] or item["kind"] != "release" or not installed:
        return item is not None
    if item["version"] == installed:
        return False
    waiting, running = _version_key(item["version"]), _version_key(installed)
    return waiting is None or running is None or waiting > running


def _version_key(version: str | None) -> tuple[int, ...] | None:
    if not version or not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return None
    return tuple(int(part) for part in version.split("."))


def _boards(recorded: list[dict], admission: dict, admitted_at: str | None) -> list[dict]:
    """The boards from whichever is newer: the status file's, or the last install's admission record."""
    recorded = [board for board in map(_board, recorded) if board]
    checked = max((board["checked_at"] for board in recorded if board["checked_at"]), default=None)
    if admitted_at is not None and (checked is None or admitted_at > checked):
        admitted = [board for board in (_board({
            "id": entry.get("board"), "state": entry.get("state"), "firmware": entry.get("version"),
            "build": entry.get("application"), "bootloader": entry.get("bootloader_sha256"),
            "issue_url": entry.get("issue_url"), "report": entry.get("report"), "detail": entry.get("detail"),
            "checked_at": admitted_at, "waiting_for_firmware_update": entry.get("waiting_for_firmware_update"),
        }) for entry in _records(admission.get("boards"))) if board]
        # An install reads the THR, the mainboard, and the Boxes. A board it doesn't read, the Max 4's closed-loop
        # drivers, stays as last recorded, ahead of the Boxes.
        kept = [board for board in recorded if board["id"] not in ("thr", "mcu") and not _is_box(board["id"])]
        boxes = [board for board in admitted if _is_box(board["id"])]
        return [board for board in admitted if not _is_box(board["id"])] + kept + boxes
    return recorded


def _is_box(board_id: str) -> bool:
    return board_id.startswith("box") and board_id[3:].isdigit()


def _board(board: dict) -> dict | None:
    board_id = _text(board.get("id"))
    if not board_id:
        return None
    state = board.get("state")
    result = {"id": board_id, "state": state if state in BOARD_STATES else "unknown"}
    for key in ("name", "firmware", "build", "pinned", "bootloader", "report", "detail", "checked_at"):
        result[key] = _text(board.get(key))
    url = board.get("issue_url")
    ours = isinstance(url, str) and url.startswith(ISSUE_URL_PREFIX)
    # A link too long to pass on still leads to the same form, without the filled-in report.
    result["issue_url"] = (url if len(url) <= MAX_ISSUE_URL else ISSUE_FORM_URL) if ours else None
    if not result["name"]:
        number = board_id[3:] if board_id.startswith("box") and board_id[3:].isdigit() else None
        result["name"] = f"Box {number}" if number else BOARD_NAMES.get(board_id, board_id)
    result["waiting_for_firmware_update"] = board.get("waiting_for_firmware_update") is True
    return result


def _admission() -> tuple[dict, str | None]:
    """The admission record and when it was written, or ({}, None)."""
    data = _read_json(ADMISSION_FILE, limit=MAX_STATUS_BYTES)
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        return {}, None
    try:
        written = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ADMISSION_FILE.stat().st_mtime))
    except OSError:
        return {}, None
    return data, written


def _run(run) -> dict | None:
    run = _record(run)
    if not _text(run.get("id")) or run.get("state") not in RUN_STATES:
        return None
    state = run["state"]
    if state == "running" and not _run_active(run):
        state = "interrupted"
    return {
        "id": run["id"],
        "kind": _text(run.get("kind")),
        "state": state,
        "step": _text(run.get("step")) or "",
        "step_label": _text(run.get("step_label")) or "",
        "started_at": _text(run.get("started_at")),
        "finished_at": _text(run.get("finished_at")),
        "message": _text(run.get("message")) or "",
        "resumed": run.get("resumed") is True,
        "firmware_update": _text(run.get("firmware_update")) is not None,
        "can_continue": _can_continue(_text(run.get("firmware_update"))),
    }


def _progress() -> dict | None:
    """The install running now, or the last one, step by step; a running one whose process is gone was interrupted."""
    data = _record(_read_json(PROGRESS_FILE, limit=MAX_STATUS_BYTES))
    if data.get("schema") != STATUS_SCHEMA or data.get("state") not in PROGRESS_STATES:
        return None
    steps = [step[:MAX_TEXT] for step in data.get("steps") or [] if isinstance(step, str) and step][:MAX_PROGRESS_STEPS] \
        if isinstance(data.get("steps"), list) else []
    index = data.get("index")
    state = data["state"]
    if state == "running" and not _run_active(data):
        state = "interrupted"
    log = _text(data.get("log"))
    return {
        "state": state,
        "origin": data.get("origin") if data.get("origin") in PROGRESS_ORIGINS else None,
        "steps": steps,
        "index": index if isinstance(index, int) and 0 <= index <= len(steps) else 0,
        "detail": _text(data.get("detail")),
        "from_version": _text(data.get("from_version")),
        "to_version": _text(data.get("to_version")),
        "started_at": _text(data.get("started_at")),
        "finished_at": _text(data.get("finished_at")),
        "log": log if log and RUN_LOG_NAME.match(log) else None,
    }


def _can_continue(record_id: str | None) -> bool:
    """Whether the firmware update `record_id` is kept, failed, for Update now or ./install.sh to continue: its pending
    record has this release's format, and no release found it couldn't carry it on (its "continuable")."""
    if record_id is None or FIRMWARE_UPDATE_RECORD.is_symlink():
        return False
    record = _read_json(FIRMWARE_UPDATE_RECORD)
    return (isinstance(record, dict) and record.get("schema") == 1 and record.get("id") == record_id
            and record.get("state") == "failed" and record.get("continuable") is not False)


def _boot_id() -> str | None:
    try:
        return BOOT_ID.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _run_active(run: dict) -> bool:
    if run.get("state") != "running":
        return False
    pid = run.get("pid")
    return run.get("boot_id") == _boot_id() and isinstance(pid, int) and _alive(pid)


def _job_this_boot(job: dict) -> bool:
    """Whether an update-now job started since the printer last started. A job an earlier release of this service
    recorded has no boot ID, so its start time is compared with the boot's."""
    if "boot_id" in job:
        return job["boot_id"] == _boot_id()
    try:
        started = datetime.strptime(str(job.get("started_at")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt_timezone.utc)
        booted = time.time() - float(PROC_UPTIME.read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return True
    return started.timestamp() >= booted


def _installed_release() -> str | None:
    # The macros the installer put in Klipper's config carry the release; QIDI's firmware update deletes them.
    try:
        with MACRO_GLOBALS.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("variable_package_version:"):
                    return _text(line.split(":", 1)[1].strip().strip('"').strip("'"))
    except OSError:
        pass
    return None


def _qidi_firmware() -> str | None:
    data = _read_json(FIRMWARE_MANIFEST, limit=MAX_STATUS_BYTES)
    soc = data.get("SOC") if isinstance(data, dict) else None
    return _text(soc.get("version")) if isinstance(soc, dict) else None


class Handler(BaseHTTPRequestHandler):
    server_version = "vo-status"
    jobs: Jobs
    diagnostics: Diagnostics
    checks: CheckNow
    wifi: Wifi
    # One support bundle at a time: each reads tens of megabytes of logs.
    bundling = threading.Lock()

    def log_message(self, format, *args):  # noqa: A002 - BaseHTTPRequestHandler's signature
        pass

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # The page closed or reloaded before the response was written.

    def do_GET(self) -> None:
        route = self._route()
        if route == "status":
            self._send(HTTPStatus.OK, self._status())
        elif route == "support-bundle":
            self._send_support_bundle()
        elif route == "diagnostics":
            self._send(HTTPStatus.OK, self.diagnostics.current())
        elif route == "wifi":
            self._send(HTTPStatus.OK, self.wifi.body())
        elif route in ("auto-update", "update-now", "uninstall", "klipper", "check-now", "wifi-scan", "wifi-join",
                       "screen", "password"):
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Use POST."}, allow="POST")
        else:
            self._send(HTTPStatus.NOT_FOUND, {"error": "Not found."})

    def do_POST(self) -> None:
        try:
            body = self._check_post()
            route = self._route()
            if route == "auto-update":
                self._auto_update(body)
                self._send(HTTPStatus.OK, self._status())
            elif route == "update-now":
                if body:
                    raise RequestError(HTTPStatus.BAD_REQUEST, "Update now takes no options.")
                status = self._status()
                blocked = status["update_now"]["blocked_by"]
                if blocked:
                    raise Conflict("Update now can't start: " + "; ".join(item["message"] for item in blocked) + ".",
                                   blocked)
                self._send(HTTPStatus.ACCEPTED, {"job": self.jobs.start(status)})
            elif route == "uninstall":
                keep = body.get("keep_system_optimizations", False)
                if not set(body) <= {"keep_system_optimizations"} or not isinstance(keep, bool):
                    raise RequestError(HTTPStatus.BAD_REQUEST,
                                       'Expected {} or {"keep_system_optimizations": true}.')
                status = self._status()
                blocked = status["uninstall"]["blocked_by"]
                if blocked:
                    raise Conflict("Uninstall can't start: " + "; ".join(item["message"] for item in blocked) + ".",
                                   blocked)
                command = UNINSTALL + (("--keep-system-optimizations",) if keep else ("--reboot-host",))
                self._send(HTTPStatus.ACCEPTED, {"job": self.jobs.start(status, "uninstall", command)})
            elif route == "klipper":
                use, source = body.get("use"), body.get("source", "ui")
                if not set(body) <= {"use", "source"} or use not in KLIPPER_CHOICES or source not in KLIPPER_SOURCES:
                    raise RequestError(HTTPStatus.BAD_REQUEST,
                                       'Expected {"use": "valve_oil"} or {"use": "qidi"}, with an optional "source" of '
                                       '"ui" or "console".')
                self._send(HTTPStatus.ACCEPTED, {"klipper": switch_klipper(use, source, self.jobs)})
            elif route == "screen":
                use, source = body.get("use"), body.get("source", "ui")
                if not set(body) <= {"use", "source"} or use not in SCREEN_CHOICES or source not in SCREEN_SOURCES:
                    raise RequestError(HTTPStatus.BAD_REQUEST,
                                       'Expected {"use": "valve_oil"} or {"use": "qidi"}, with an optional "source" of '
                                       '"ui" or "screen".')
                status = self._status()
                run_busy = self.jobs.busy() or _run_active(_record(status.get("run")))
                blocked = screen_blockers(use, live_printer(), run_busy, status["check"]["running"])
                if blocked:
                    raise Conflict("The touchscreen app can't be switched now: "
                                   + "; ".join(item["message"] for item in blocked) + ".", blocked)
                command = SCREEN + ("--use", use, "--source", source)
                self._send(HTTPStatus.ACCEPTED, {"job": self.jobs.start(status, "screen", command)})
            elif route == "diagnostics":
                if set(body) - {"since"}:
                    raise RequestError(HTTPStatus.BAD_REQUEST, 'Expected {"since": "all"}, "day", or "start".')
                self._send(HTTPStatus.ACCEPTED, self.diagnostics.start(body.get("since", "all"), self._status()))
            elif route == "check-now":
                if body:
                    raise RequestError(HTTPStatus.BAD_REQUEST, "Check now takes no options.")
                last = self.checks.start(self._status()["check_now"]["blocked_by"])
                running = [{"code": "check_running", "message": CHECK_NOW_BLOCKERS["check_running"]}]
                self._send(HTTPStatus.ACCEPTED, {"check_now": {"allowed": False, "blocked_by": running, "last": last}})
            elif route == "wifi-scan":
                if body:
                    raise RequestError(HTTPStatus.BAD_REQUEST, "A Wi-Fi scan takes no options.")
                self._send(HTTPStatus.ACCEPTED, self.wifi.start())
            elif route == "wifi-join":
                self._send(HTTPStatus.ACCEPTED, self.wifi.join(body))
            elif route == "password":
                current, new = body.get("current"), body.get("new")
                if set(body) != {"current", "new"} or not isinstance(current, str) or not isinstance(new, str):
                    raise RequestError(HTTPStatus.BAD_REQUEST, 'Expected {"current": "...", "new": "..."}.')
                change_password(current, new)
                self._send(HTTPStatus.OK, {"changed": True})
            elif route in ("status", "support-bundle", "wifi"):
                raise RequestError(HTTPStatus.METHOD_NOT_ALLOWED, "Use GET.")
            else:
                raise RequestError(HTTPStatus.NOT_FOUND, "Not found.")
        except Conflict as exc:
            self._send(HTTPStatus.CONFLICT, {"error": str(exc), "blocked_by": exc.blocked_by})
        except PasswordError as exc:
            self._send(exc.status, {"error": str(exc), "code": exc.code})
        except RequestError as exc:
            allow = {"status": "GET", "support-bundle": "GET", "wifi": "GET"}.get(self._route(), "POST") if exc.status == HTTPStatus.METHOD_NOT_ALLOWED else None
            self._send(exc.status, {"error": str(exc)}, allow=allow)

    def _auto_update(self, body: dict) -> None:
        if not body or not set(body) <= {"enabled", "experimental", "window", "timezone"}:
            raise RequestError(HTTPStatus.BAD_REQUEST,
                               'Expected any of "enabled", "experimental", "window", and "timezone", such as {"enabled": true}.')
        if "enabled" in body and not isinstance(body["enabled"], bool):
            raise RequestError(HTTPStatus.BAD_REQUEST, 'Expected {"enabled": true} or {"enabled": false}.')
        if "experimental" in body and not isinstance(body["experimental"], bool):
            raise RequestError(HTTPStatus.BAD_REQUEST, 'Expected {"experimental": true} or {"experimental": false}.')
        settings = update_settings()
        try:
            if "window" in body:
                settings["window"] = window_from(body["window"])
        except ValueError as exc:
            raise RequestError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        if "timezone" in body:
            if zone(body["timezone"]) is None:
                raise RequestError(HTTPStatus.BAD_REQUEST, "The timezone isn't one this printer knows.")
            settings["timezone"], settings["timezone_source"] = body["timezone"], "browser"
        try:
            if "window" in body or "timezone" in body:
                save_update_settings(settings)
                log(f"Update window {settings['window']} in {settings['timezone'] or 'UTC'}")
            if "enabled" in body:
                set_auto_update(body["enabled"])
                log(f"Automatic updates {'on' if body['enabled'] else 'off'}")
            if "experimental" in body:
                set_experimental_updates(body["experimental"])
                log(f"Experimental updates {'on' if body['experimental'] else 'off'}")
        except OSError as exc:
            log(f"Automatic update settings failed: {exc}")
            raise RequestError(HTTPStatus.INTERNAL_SERVER_ERROR, "The automatic update setting could not be saved.") from exc

    def _check_post(self) -> dict:
        name, value = ACTION_HEADER
        if self.headers.get(name) != value:
            raise RequestError(HTTPStatus.FORBIDDEN, f"Missing {name} header.")
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            raise RequestError(HTTPStatus.BAD_REQUEST, "Expected a JSON request.")
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and (not host or origin.split("://", 1)[-1] != host):
            raise RequestError(HTTPStatus.FORBIDDEN, "Cross-origin requests are not allowed.")
        if self.headers.get("Transfer-Encoding"):
            raise RequestError(HTTPStatus.BAD_REQUEST, "Expected a JSON request.")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise RequestError(HTTPStatus.BAD_REQUEST, "Expected a JSON request.") from exc
        if length < 0 or length > MAX_BODY:
            raise RequestError(HTTPStatus.BAD_REQUEST, "Request too large.")
        try:
            body = json.loads(self.rfile.read(length)) if length else {}
        except ValueError as exc:
            raise RequestError(HTTPStatus.BAD_REQUEST, "Expected a JSON request.") from exc
        if not isinstance(body, dict):
            raise RequestError(HTTPStatus.BAD_REQUEST, "Expected a JSON object.")
        return body

    def _route(self) -> str | None:
        # nginx strips its /vo-status/ prefix; the API is exactly api/<name>.
        parts = self.path.split("?", 1)[0].split("/")
        if len(parts) == 3 and parts[0] == "" and parts[1] == "api" and parts[2] in (
                "status", "auto-update", "update-now", "uninstall", "support-bundle", "diagnostics", "klipper",
                "check-now", "wifi", "wifi-scan", "wifi-join", "screen", "password"):
            return parts[2]
        return None

    def _status(self) -> dict:
        return status_body(self.jobs, self.checks)

    def _send_support_bundle(self) -> None:
        if not self.bundling.acquire(blocking=False):
            self._send(HTTPStatus.CONFLICT, {"error": "A support bundle is already being made."})
            return
        try:
            status = self._status()
            try:
                bundle = support_bundle(status)
            except (OSError, zipfile.BadZipFile) as exc:
                log(f"Support bundle failed: {exc}")
                self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "The support bundle could not be made."})
                return
            with bundle:
                size = os.fstat(bundle.fileno()).st_size
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{support_bundle_name(status)}"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                shutil.copyfileobj(bundle, self.wfile, 1024 * 1024)
            log(f"Sent a support bundle of {size} bytes")
        finally:
            self.bundling.release()

    def _send(self, status: HTTPStatus, body: dict, *, allow: str | None = None) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        if allow:
            self.send_header("Allow", allow)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _read_json(path: Path, *, limit: int = MAX_STATUS_BYTES):
    try:
        with path.open("rb") as handle:
            raw = handle.read(limit + 1)
    except OSError:
        return None
    if len(raw) > limit:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _record(value) -> dict:
    return value if isinstance(value, dict) else {}


def _records(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value) -> str | None:
    return value[:MAX_TEXT] if isinstance(value, str) and value else None


def _tail(path: Path, lines: int) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def main() -> None:
    Handler.jobs = Jobs()
    Handler.diagnostics = Diagnostics()
    Handler.checks = CheckNow()
    Handler.wifi = Wifi()
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    server.daemon_threads = True
    log(f"Listening on {LISTEN_HOST}:{LISTEN_PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
