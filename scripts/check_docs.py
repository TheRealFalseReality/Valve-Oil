#!/usr/bin/env python3
"""Check the operator docs against the code they describe.

- Links: every link to a repository file resolves, and so does its #anchor, from Markdown, the issue templates,
  Valve Oil UI, and the installer (which links Diagnostics findings to troubleshooting.md).
- Release history: docs/ describes the current release. "Before 26.x" and "26.x and later" belong in CHANGELOG.md.
- Settings: every saved setting Valve Oil UI offers (ui/src/state/vo-settings.ts) has a row in docs/settings.md, and
  every vo_ saved variable Valve Oil's Klipper code reads without writing is one of them or listed in STATE_VARIABLES.
- Commands: every VO_ command, a [gcode_macro VO_...] or one a module registers, is in docs/settings.md, or listed
  in INTERNAL_COMMANDS. Commands only macros call are named _VO_.
- Files and services: every vo- systemd unit and .vo_ state file the installer names is in docs/under-the-hood.md.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS = REPO_ROOT / "docs"
REPO_URL = re.compile(r"https://github\.com/thelegendtubaguy/valve-oil/(?:blob|tree)/(?:main|dev)/([^)#\s\"'`]+)"
                      r"(?:#([\w-]+))?", re.IGNORECASE)
MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
CODE_DOC_LINK = re.compile(r"[\"'`/](?:docs/)?([a-z0-9-]+\.md)#([\w-]+)[\"'`]")
FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
SKIP_DIRS = {".git", "node_modules", "openspec", "stock", ".agents", "build", "dist"}

HISTORY = re.compile(r"\b(?:before|since|until|from) (?:v?26\.\d+\.\d+\.\d+|26\.\d+)|"
                     r"\b26\.\d+\.\d+\.\d+ (?:and|or) (?:later|newer|earlier|older)|releases? (?:before|after) 26\.", re.IGNORECASE)

# vo_ saved variables Valve Oil writes from Python and reads back: state, not settings.
STATE_VARIABLES = {
    "vo_box_hub_slot": "the slot whose filament is in the Box hub",
    "vo_spoolman_spools": "each slot's Spoolman spool, set with VO_SPOOLMAN_SLOT",
    "vo_spoolman_tags": "each spool tag's Spoolman spool",
}
# VO_ macros only other macros call. They predate the _VO_ rule; new ones are named _VO_ instead.
INTERNAL_COMMANDS = {
    "VO_CANCEL_PRINT_ON_ERROR", "VO_DISABLE_BOX_HEATER", "VO_END_FAN_COOLDOWN", "VO_END_NOZZLE_CLEANUP",
    "VO_EXTRUSION_AND_FLUSH", "VO_FILAMENT_SENSOR_INSERTED", "VO_FILAMENT_SENSOR_RUNOUT", "VO_M1004",
    "VO_SAVE_CONFIG_QD", "VO_UNLOAD_FILAMENT", "VO_WAIT_BED", "VO_WAIT_CHAMBER", "VO_WAIT_HOTEND",
    "VO_WIPE_AND_SCRAPE_NOZZLE", "VO_WIPE_NOZZLE_DROP",
}

problems: list[str] = []


def rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def files(root: Path, pattern: str) -> list[Path]:
    return sorted(p for p in root.rglob(pattern) if not SKIP_DIRS & set(p.relative_to(REPO_ROOT).parts))


def slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = re.sub(r"<[^>]+>", "", heading).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


_anchors: dict[Path, set[str]] = {}


def anchors(page: Path) -> set[str]:
    if page not in _anchors:
        text = FENCE.sub("", page.read_text(encoding="utf-8"))
        found, seen = set(), {}
        for heading in re.findall(r"^#{1,6}\s+(.*?)\s*#*\s*$", text, re.MULTILINE):
            base = slug(heading)
            count = seen.get(base, 0)
            seen[base] = count + 1
            found.add(base if count == 0 else f"{base}-{count}")
        found |= set(re.findall(r"<a (?:id|name)=\"([^\"]+)\"", text))
        _anchors[page] = found
    return _anchors[page]


def check_link(source: Path, target: Path, anchor: str | None, shown: str) -> None:
    if not target.exists():
        problems.append(f"{rel(source)}: {shown} points at {rel(target)}, which doesn't exist")
    elif anchor and target.suffix == ".md" and anchor not in anchors(target):
        problems.append(f"{rel(source)}: {shown} points at a heading {rel(target)} doesn't have (#{anchor}). "
                        "Link to a heading that exists, or keep the heading text other pages link to")


def check_links() -> None:
    for page in files(REPO_ROOT, "*.md"):
        text = FENCE.sub("", page.read_text(encoding="utf-8"))
        for link in MD_LINK.findall(text):
            repo = REPO_URL.fullmatch(link)
            if repo:
                check_link(page, REPO_ROOT / repo.group(1), repo.group(2), link)
                continue
            if re.match(r"[a-z]+:", link):
                continue
            path, _, anchor = link.partition("#")
            check_link(page, (page.parent / path).resolve() if path else page, anchor or None, link)
    sources = (files(REPO_ROOT / ".github/ISSUE_TEMPLATE", "*.yml") + files(REPO_ROOT / "ui/src", "*.ts")
               + files(REPO_ROOT / "ui/src", "*.tsx") + files(REPO_ROOT / "installer/runtime", "*.py"))
    for source in sources:
        text = source.read_text(encoding="utf-8")
        for repo in REPO_URL.finditer(text):
            if "${" in repo.group(0):
                continue  # built at runtime; the parts are checked where they're defined
            check_link(source, REPO_ROOT / repo.group(1), repo.group(2), repo.group(0))
        for page, anchor in CODE_DOC_LINK.findall(text):
            check_link(source, DOCS / page, anchor, f"{page}#{anchor}")
    diagnostics = REPO_ROOT / "installer/runtime/diagnostics.py"
    for anchor in re.findall(r"\bdocs=\"([\w-]+)\"", diagnostics.read_text(encoding="utf-8")):
        check_link(diagnostics, DOCS / "troubleshooting.md", anchor, f"docs=\"{anchor}\"")


def check_history() -> None:
    for page in [*files(DOCS, "*.md"), REPO_ROOT / "README.md"]:
        for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
            match = HISTORY.search(line)
            if match:
                problems.append(f"{rel(page)}:{number}: \"{match.group(0)}\" is release history. Describe what the "
                                "current release does; what changed and when goes in CHANGELOG.md")


def klipper_sources() -> str:
    root = REPO_ROOT / "installer/klipper"
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted([*root.rglob("*.cfg"), *root.rglob("*.py")]))


def check_settings(settings_md: str, klipper: str) -> None:
    table = settings_md[settings_md.index("## Saved settings"):settings_md.index("## Commands")]
    documented = set(re.findall(r"^\| \[?`(vo_\w+)`", table, re.MULTILINE))
    offered = set(re.findall(r"name: '(vo_\w+)'", (REPO_ROOT / "ui/src/state/vo-settings.ts").read_text()))
    for name in sorted(offered - documented):
        problems.append(f"docs/settings.md: Valve Oil UI offers the setting {name}, which has no row under "
                        "\"Saved settings\". Add one with its default and what it does, linking its page")
    for name in sorted(documented - offered):
        problems.append(f"ui/src/state/vo-settings.ts: docs/settings.md lists the setting {name}, which Valve Oil "
                        "UI's Settings → Printer doesn't offer. Add it to VO_SETTINGS")
    read = (set(re.findall(r"save_variables\.variables\.(vo_\w+)", klipper))
            | set(re.findall(r"variables\.get\(\s*[\"'](vo_\w+)", klipper))
            | set(re.findall(r"_VARIABLE\s*=\s*[\"'](vo_\w+)[\"']", klipper)))
    written = set(re.findall(r"VARIABLE=(vo_\w+)\s+VALUE", klipper))
    for name in sorted(read - written - documented - set(STATE_VARIABLES)):
        problems.append(f"installer/klipper reads the saved variable {name} but nothing documents it. A setting "
                        "gets a row in docs/settings.md and an entry in ui/src/state/vo-settings.ts; state Valve Oil "
                        "writes itself goes in STATE_VARIABLES in scripts/check_docs.py with what it holds")


def check_commands(settings_md: str, klipper: str) -> None:
    commands = ({name.upper() for name in re.findall(r"^\[gcode_macro (VO_\w+)\]", klipper, re.MULTILINE | re.I)}
                | set(re.findall(r"register_command\(\s*[\"'](VO_\w+)[\"']", klipper)))
    commands = {name for name in commands if not name.startswith("_")}
    for name in sorted(commands - INTERNAL_COMMANDS):
        if not re.search(rf"`{name}\b", settings_md):
            problems.append(f"docs/settings.md: the command {name} has no row under \"Commands\". Add one saying "
                            "what it does, linking the page that explains it. A command only macros call is "
                            f"named _{name} instead")
    for name in sorted(INTERNAL_COMMANDS - commands):
        problems.append(f"scripts/check_docs.py: {name} in INTERNAL_COMMANDS no longer exists; remove it")


def check_under_the_hood() -> None:
    runtime = "\n".join(p.read_text(encoding="utf-8")
                        for p in files(REPO_ROOT / "installer/runtime", "*.py") if "vendor" not in p.parts)
    page = (DOCS / "under-the-hood.md").read_text(encoding="utf-8")
    units = set(re.findall(r"\b(vo-[\w@-]*?\w)\.(?:service|timer)\b", runtime))
    state = {name.rstrip(".-") for name in re.findall(r"(?<![\w.])(\.vo_[\w.-]+)", runtime)}
    for unit in sorted(units):
        if unit not in page:
            problems.append(f"docs/under-the-hood.md: the installer runs the {unit} service, which isn't listed. "
                            "Add a row saying what it does")
    for name in sorted(state):
        if name not in page:
            problems.append(f"docs/under-the-hood.md: the installer writes ~/printer_data/{name}, which isn't "
                            "listed. Add it to a row saying what it holds")


def main() -> int:
    check_links()
    check_history()
    settings_md = (DOCS / "settings.md").read_text(encoding="utf-8")
    klipper = klipper_sources()
    check_settings(settings_md, klipper)
    check_commands(settings_md, klipper)
    check_under_the_hood()
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        print(f"\n{len(problems)} docs problem(s). How to write docs: DEVELOPMENT.md \"Writing docs\".",
              file=sys.stderr)
        return 1
    print("Docs check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
