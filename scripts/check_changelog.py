#!/usr/bin/env python3
"""Check that released changelog sections are unchanged.

A version is released once its tag, v<version>, exists. Its CHANGELOG.md section must read as it did at that tag,
because operators have already read those notes. Put new notes under the unreleased version at the top.
"""
from __future__ import annotations

import difflib
import hashlib
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = "CHANGELOG.md"
HEADING = re.compile(r"^## (\S+)\s*$", re.MULTILINE)
# Sections edited after their release before this check existed, held to the text they have now (its sha256).
ACCEPTED = {
    "26.10.21.2": "a71702e0cb55df998d5996a8405f01e95ea6aec01ba55e0facbc13da9c2bac05",  # ba878f5c, PR #131
}


def sections(text: str) -> dict[str, str]:
    marks = list(HEADING.finditer(text))
    return {mark.group(1): text[mark.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
            for i, mark in enumerate(marks)}


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def main() -> int:
    tags = git("tag", "--list", "v*").stdout.split()
    if not tags:
        print("No release tags found; fetch them (git fetch --tags, or fetch-depth: 0 in CI).", file=sys.stderr)
        return 1
    current = sections((REPO_ROOT / CHANGELOG).read_text(encoding="utf-8"))
    changed = []
    for tag in tags:
        version = tag[1:]
        shipped = git("show", f"{tag}:{CHANGELOG}")
        if shipped.returncode:
            continue
        before = sections(shipped.stdout).get(version)
        if before is None:
            continue
        now = current.get(version)
        if now == before or (now is not None and
                              hashlib.sha256(now.encode()).hexdigest() == ACCEPTED.get(version)):
            continue
        changed.append(version)
        print(f"{CHANGELOG}: the {version} section changed since {tag} was released.", file=sys.stderr)
        if now is None:
            print("  The section was removed.", file=sys.stderr)
        else:
            diff = difflib.unified_diff(before.splitlines(), now.splitlines(), f"{tag}", "now", lineterm="", n=0)
            for line in list(diff)[2:]:
                print(f"  {line}", file=sys.stderr)
    if changed:
        print("Released notes are frozen. Put back the released text, and describe any change under the "
              "unreleased version at the top of the changelog.", file=sys.stderr)
        return 1
    print(f"Released changelog sections unchanged ({len(tags)} tags).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
