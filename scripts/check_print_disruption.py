#!/usr/bin/env python3
"""Check that nothing Valve Oil runs on the printer can end a print without asking Klipper first.

Stopping or restarting a service, a host reboot, and Klipper's RESTART or FIRMWARE_RESTART end a print that is running.
In the installer and Valve Oil's services each such command must be built after a call to `ensure_no_print` in the same
function: installer/runtime/printer_disruption.py builds them for the installer, and the services that can't import it
(installer/system/) carry their own. This finds, in that code:

- a `systemctl` command line whose verb stops a unit (anything but start, enable, disable, mask, show, and the other
  read-only verbs; disable or mask with --now), or whose verb or units aren't spelled out, such as `["systemctl", *args]`;
- a command line that starts with reboot, poweroff, halt, or shutdown;
- Moonraker's service restart or stop, machine reboot or shutdown, and Klipper restart or firmware restart endpoints;
- the G-code RESTART or FIRMWARE_RESTART as a string.

Each must sit in a function that calls `ensure_no_print` on an earlier line.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOTS = ("installer/runtime", "installer/system")
SKIP = ("installer/runtime/vendor/",)
SAFE_VERBS = frozenset({"start", "enable", "disable", "mask", "unmask", "daemon-reload", "reset-failed", "show",
                        "is-active", "is-enabled", "is-failed", "status", "cat"})
HOST_STOPS = frozenset({"reboot", "poweroff", "halt", "shutdown"})
ENDPOINTS = ("/machine/services/restart", "/machine/services/stop", "/machine/reboot", "/machine/shutdown",
             "/printer/restart", "/printer/firmware_restart")
GCODES = frozenset({"RESTART", "FIRMWARE_RESTART"})
GUARD = "ensure_no_print"


def _text(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def disruptive(node: ast.AST) -> str | None:
    """What the node builds that ends a print, or None."""
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        first = _text(node.elts[0])
        if first in HOST_STOPS:
            return f"{first} command"
        if first == "systemctl":
            # The verb is the first word that isn't an option; the units after it may be variables.
            verb, options = None, []
            for element in node.elts[1:]:
                word = _text(element)
                if word is None:
                    if verb is None:
                        return "systemctl command whose verb isn't spelled out"
                    continue
                if word.startswith("-"):
                    options.append(word)
                elif verb is None:
                    verb = word
            if verb is None or verb not in SAFE_VERBS or (verb in ("disable", "mask") and "--now" in options):
                return f"systemctl {verb or ''} {' '.join(options)}".rstrip()
        return None
    text = _text(node)
    if text is not None:
        if text in GCODES:
            return f"{text} G-code"
        for endpoint in ENDPOINTS:
            if endpoint in text:
                return f"Moonraker {endpoint}"
    if isinstance(node, ast.JoinedStr):
        joined = "".join(part.value for part in node.values if isinstance(part, ast.Constant) and isinstance(part.value, str))
        for endpoint in ENDPOINTS:
            if endpoint in joined:
                return f"Moonraker {endpoint}"
    return None


def _guard_lines(function: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            if name == GUARD:
                lines.append(node.lineno)
    return lines


def check_file(path: Path, relative: str) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
    failures = []
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    reported: set[int] = set()
    for node in ast.walk(tree):
        what = disruptive(node)
        if what is None or (isinstance(node, ast.Constant) and isinstance(parents.get(node), ast.JoinedStr)):
            continue
        # A constant inside a list already reported as one command isn't a second finding.
        if isinstance(parents.get(node), (ast.List, ast.Tuple)) and disruptive(parents[node]) is not None:
            continue
        function = parents.get(node)
        while function is not None and not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = parents.get(function)
        if function is not None and any(line <= node.lineno for line in _guard_lines(function)):
            continue
        if node.lineno in reported:
            continue
        reported.add(node.lineno)
        failures.append(f"{relative}:{node.lineno}: {what} without {GUARD}() before it in the same function; build it "
                        "with installer/runtime/printer_disruption.py")
    return failures


def main() -> int:
    failures = []
    for root in ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            relative = path.relative_to(REPO_ROOT).as_posix()
            if relative.startswith(SKIP):
                continue
            failures.extend(check_file(path, relative))
    for failure in failures:
        print(failure)
    if failures:
        print(f"{len(failures)} command(s) can end a print without checking for one.", file=sys.stderr)
        return 1
    print("Every command that can end a print checks for one first.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
