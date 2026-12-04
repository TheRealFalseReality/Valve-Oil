"""Where build and check scripts keep downloads between runs.

The cache lives outside the checkout, so clearing build/ doesn't cost the downloads. VO_CACHE_DIR moves it;
otherwise it is valve-oil/ under XDG_CACHE_HOME, or ~/.cache/valve-oil/. CI restores the same folders with
actions/cache.
"""
from __future__ import annotations

import os
from pathlib import Path


def cache_dir(name: str) -> Path:
    """The cache folder for one kind of download: downloads/ for the bundle, qidi/ for QIDI's releases."""
    base = os.environ.get("VO_CACHE_DIR")
    if not base:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "valve-oil"
    return Path(base) / name
