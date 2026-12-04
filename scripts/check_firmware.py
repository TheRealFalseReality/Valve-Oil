#!/usr/bin/env python3
"""Build Valve Oil's board firmware from QIDI's pinned Max 4 release and check it, without a printer.

Downloads the release the THR manifest pins, kept between runs in the cache scripts/vo_cache.py names, builds the
THR package, checks it and its transfer safety, checks the Box and mainboard patches against the stock images the
release holds, and builds the THR package again to check the build is reproducible. Needs firmware/check-
requirements.txt.
"""
from __future__ import annotations

import filecmp
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.vo_cache import cache_dir  # noqa: E402

BUILD = REPO_ROOT / "build"
THR_MANIFEST = REPO_ROOT / "firmware/max4-thr-valve-oil-v1.json"
CACHE = cache_dir("qidi")
PATCHED = REPO_ROOT / "dist/max4-thr-valve-oil-v1"
REPEAT = BUILD / "thr-repeat"


def run(*args: str | Path) -> None:
    print("+", " ".join(str(arg) for arg in args), flush=True)
    subprocess.run([sys.executable, *(str(arg) for arg in args)], cwd=REPO_ROOT, check=True)


def stock_archive(manifest: dict) -> Path:
    pinned = manifest["stock_archive"]
    digest = pinned.get("sha256")
    stock = CACHE / f"{digest or 'unpinned'}-{pinned['filename']}"
    if stock.exists() and (not digest or hashlib.sha256(stock.read_bytes()).hexdigest() == digest):
        return stock
    CACHE.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {pinned['url']} to {CACHE}", flush=True)
    partial = stock.with_name(stock.name + ".part")
    with urllib.request.urlopen(pinned["url"]) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out)
    if digest and hashlib.sha256(partial.read_bytes()).hexdigest() != digest:
        partial.unlink()
        raise SystemExit(f"{pinned['url']} doesn't match the sha256 {THR_MANIFEST.name} pins")
    partial.replace(stock)
    return stock


def same_tree(left: Path, right: Path) -> bool:
    compare = filecmp.dircmp(left, right)
    if compare.left_only or compare.right_only or compare.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(left, right, compare.common_files, shallow=False)
    return not mismatch and not errors and all(same_tree(left / d, right / d) for d in compare.common_dirs)


def main() -> int:
    # Fail before the download and build rather than after them.
    try:
        import capstone  # noqa: F401
        import unicorn  # noqa: F401
    except ImportError as error:
        raise SystemExit(f"Missing checking dependency: {error}. Install firmware/check-requirements.txt "
                         "(firmware/README.md), or run with .venv-thr/bin/python.")
    manifest = json.loads(THR_MANIFEST.read_text())
    archive = stock_archive(manifest)
    BUILD.mkdir(exist_ok=True)
    for folder in (PATCHED, REPEAT):
        shutil.rmtree(folder, ignore_errors=True)

    run("scripts/build_thr_firmware.py", "--stock-archive", archive, "--output-dir", PATCHED)
    run("scripts/check_thr_firmware.py", "--stock-archive", archive, "--patched-dir", PATCHED)

    with zipfile.ZipFile(archive) as release:
        stock_thr = BUILD / "stock-thr.bin"
        stock_thr.write_bytes(release.read(manifest["thr"]["member"]))
        # QIDI's Max 4 release holds the Box and mainboard images too; each manifest names its own by hash.
        images = {hashlib.sha256(release.read(name)).hexdigest(): release.read(name)
                  for name in release.namelist() if name.endswith(".bin")}
    patched_thr = sorted(PATCHED.glob("*.bin"))
    if len(patched_thr) != 1:
        raise SystemExit(f"Expected one THR image in {PATCHED}, found {len(patched_thr)}")
    run("scripts/check_thr_flashing.py", "--stock-image", stock_thr, "--patched-image", patched_thr[0])

    for board in ("box", "mcu"):
        board_manifest = json.loads((REPO_ROOT / f"firmware/max4-{board}-valve-oil-v1.json").read_text())
        image = BUILD / f"stock-{board}.bin"
        image.write_bytes(images[board_manifest[board]["stock_sha256"]])
        run(f"scripts/check_{board}_firmware.py", "--stock-image", image)

    run("scripts/build_thr_firmware.py", "--stock-archive", archive, "--output-dir", REPEAT)
    if not same_tree(PATCHED, REPEAT):
        raise SystemExit(f"Building the THR package twice gave different files ({PATCHED} and {REPEAT})")
    print("Firmware checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
