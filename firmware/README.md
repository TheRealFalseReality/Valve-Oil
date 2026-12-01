# THR FIFO fix

`max4-thr-valve-oil-v1` patches the LIS2DW FIFO-empty decision in the Max 4 THR `02.02.01.08` image shipped with QIDI firmware `01.01.07.01`. It applies the behavior of [upstream Klipper fix `6269dda56b`](https://github.com/Klipper3d/klipper/commit/6269dda56bb7c08263153b18715d08e2d964bcab), without the separate FIFO batching change.

To undo the fix on a printer, see [Restore the stock THR firmware](#restore-the-stock-thr-firmware).

The generator changes five THR image bytes at two instruction sites and the THR's version, which becomes `02.02.01.08-valve-oil.1`. That is QIDI's version, the project name, and a revision that goes up with each new THR firmware, as for the Box and mainboard firmware. The version change recompresses the THR's data dictionary into its own space and updates the three `identify` length constants. Every other component payload, the firmware manifest, and internal filenames stay unchanged. The ZIP container is repacked. Supported input and output image hashes are recorded in [`max4-thr-valve-oil-v1.json`](max4-thr-valve-oil-v1.json).

## Generate the package

Use Python 3.11 or newer on a development computer. Download the exact [Max 4 release archive](https://github.com/thelegendtubaguy/Qidi-Max4-Defaults/releases/tag/qidi-max4-firmware-01.01.07.01-0cc97445e77295116adaa665ff463e77608d4929520bd7cd46e732fbb0a6ecf2), then run from the repository root:

```bash
python3 scripts/build_thr_firmware.py \
  --stock-archive QD_MAX4_01.01.07.01_20261016_Release.zip \
  --output-dir dist/max4-thr-valve-oil-v1
```

The output directory must not exist. The generator rejects unknown, modified, and already-patched archives. It leaves the original archive untouched and creates:

- `QD_MAX4_01.01.07.01_20261016_VALVE_OIL_THR_v1.zip`: the complete vendor package with the patched THR payload.
- `QD_MAX4_THR_02.02.01.08_20260303_VALVE_OIL_v1.bin`: the same patched THR image on its own.
- `max4-thr-valve-oil-v1.report.json`: input provenance, patches, and output hashes.
- A `.sha256` sidecar for each artifact.

The patched THR SHA-256 is `b6e39b1def0bad6c2379cad600c1284cece0c26caab77dbb659adf64d4f4172a`. The earlier build, `max4-thr-lis2dw-fifo-v1` (`9d2360ba47ebd720dbef07a0a4ebaf26004360bca090997d7b4a118c41460ac9`), had the same FIFO fix and kept QIDI's version `02.02.01.08`.

## Verify the package

Install the checking dependencies into a virtual environment:

```bash
python3 -m venv .venv-thr
.venv-thr/bin/python -m pip install -r firmware/check-requirements.txt
.venv-thr/bin/python scripts/check_thr_firmware.py \
  --stock-archive QD_MAX4_01.01.07.01_20261016_Release.zip \
  --patched-dir dist/max4-thr-valve-oil-v1
```

The checker compares every archive payload, runs the THR's `identify` handler in emulation to check that the dictionary it serves differs from stock only in its version, verifies artifact checksums and provenance, tests rejection boundaries, and emulates the stock and patched FIFO-query instructions across every FIFO status byte and two reporting-buffer states. SPI transfers, host reporting, and timer registration are stubbed; this does not measure live sampling rate or validate the printer's other firmware paths.

## Before flashing

Generation and checking do not contact or flash a printer. Valve Oil's installer flashes this THR image on every install and update, automatic ones included, without a question, on the QIDI firmware the manifest's `targets` pin it for: Max 4 `01.01.07.02` and Plus 5 `01.01.02.02`, whose THR board and stock image are the same. On an older Max 4 or Plus 5 firmware it waits until the installer's QIDI firmware update has installed the target. `--flash-thr-fifo`, which earlier releases required, is accepted and ignored. The installer checks actual application bytes and skips programming when the fix is already installed. A THR with the earlier build, `max4-thr-lis2dw-fifo-v1`, is updated from QIDI's stock THR image, taken from the THR firmware backups or `~/update`; without one, nothing is programmed. Bootloaders are admitted by exact validated build identity. An unrecognized build refuses a new installation before any change; on an existing installation it is captured without reset or programming, with a shareable `report.json` for a GitHub issue, its firmware remains unchanged, previous services are restored, and configuration installation is retained.

The package's `firmware_manifest.json` still lists QIDI's THR version. A completed touchscreen update is not proof that the patched THR was flashed. These build checks do not establish installation or physical recovery. See [THR-only operations](FLASHING.md) for the restricted tool, readback verification, and required recovery-entry validation.

The ZIP is a **full QIDI update**, including the unchanged SOC and other MCU components. Installing it can replace printer configuration and remove Valve Oil's macros, as a stock update does; while Valve Oil is installed, the touchscreen refuses to install it, as it does every QIDI package. Keep the original archive for recovery and back up printer configuration before any firmware installation. Use the standalone image only with a verified Max 4 THR flashing and recovery procedure.

## Smart 5 build

`smart5-thr-valve-oil-v1` applies the same fix to the Smart 5 THR `02.02.01.09` image shipped with QIDI firmware `01.01.02.01`, whose FIFO query moved into its own function. It changes two instruction bytes, `cbnz r6` to `cbz r6` and the scheduler store from `r6` to `r7`, which is zero for the whole function, and the version, which becomes `02.02.01.09-valve-oil.1`, in the same way as above. Its hashes are in [`smart5-thr-valve-oil-v1.json`](smart5-thr-valve-oil-v1.json); the patched THR SHA-256 is `aec05626791d939a8355e995a61f9c94c7d2524dbb7570e12552dceaf95de71b`. Build and check it from the [Smart 5 release archive](https://github.com/thelegendtubaguy/Qidi-Smart5-Defaults/releases/tag/qidi-smart5-firmware-01.01.02.01-5677f126716aaa0c084c02a787145bc911cd346badd87cca350cecaeebbc041e) with `--manifest`:

```bash
python3 scripts/build_thr_firmware.py \
  --stock-archive S5_01.01.02.01_20261016_Release.zip \
  --output-dir dist/smart5-thr-valve-oil-v1 --manifest smart5-thr-valve-oil-v1.json
.venv-thr/bin/python scripts/check_thr_firmware.py \
  --stock-archive S5_01.01.02.01_20261016_Release.zip \
  --patched-dir dist/smart5-thr-valve-oil-v1 --manifest smart5-thr-valve-oil-v1.json
```

The installer flashes it on the Smart 5 as it flashes the Max 4 build on the Max 4 and Plus 5. `./thr-firmware.sh restore` restores the Smart 5's stock THR firmware as it does the Max 4's; for a THR with no backup, use `S5_01.01.02.01_20261016_Release.zip` and `S5_THR_02.02.01.09_20260520.bin` in the steps below.

## Restore the stock THR firmware

`./thr-firmware.sh restore` removes the FIFO fix and puts QIDI's stock THR application back. Run it on the printer over SSH as `qidi`:

```bash
cd ~/valve-oil
./thr-firmware.sh restore
```

It asks you to type `FLASH` and needs an idle printer with every heater target at zero. It reads the THR, writes QIDI's application through the same recovery-mode transfer an install uses, and reads the board back, and it has finished when it says `THR firmware verified`. Klipper and the touchscreen stop while it runs and start again afterwards. It works the same on a printer Valve Oil was uninstalled from, for an uninstall that couldn't put QIDI's firmware back, and there it also removes the startup rescue files the write needed once the THR is verified.

[Uninstall](../docs/install.md#uninstall) runs the same restore first. Configuration restore (`restore.sh`) and Valve Oil's QIDI firmware update don't restore THR firmware. While Valve Oil is installed, the next install, or the next update check with automatic updates on, flashes the fix again.

Keep printer power on until it finishes. If the write is interrupted, turn the printer off and on, or run `./thr-firmware.sh restore` again, and the restore is finished first (see [Interrupted transfers](FLASHING.md#interrupted-transfers)).

### A THR with no backup of QIDI's firmware

`restore` takes QIDI's application from the `before/` folder the installer saved under `~/printer_data/.vo_thr_firmware_backups/` when it first flashed a stock board, or from `~/update`. A board the installer only ever updated from an earlier build of the fix has no stock application in its backups, and `restore` then stops before changing anything. Copy QIDI's THR image from the [`QD_MAX4_01.01.07.01_20261016_Release.zip`](https://github.com/thelegendtubaguy/Qidi-Max4-Defaults/releases/download/qidi-max4-firmware-01.01.07.01-0cc97445e77295116adaa665ff463e77608d4929520bd7cd46e732fbb0a6ecf2/QD_MAX4_01.01.07.01_20261016_Release.zip) release archive into `~/update`, then run `restore` again:

```bash
mkdir -p ~/update
unzip -o QD_MAX4_01.01.07.01_20261016_Release.zip QD_MAX4_THR_02.02.01.08_20260303.bin -d ~/update
```

`restore` checks the image's SHA-256 against the THR manifest, so a wrong or damaged file is never written.

### After the restore

Confirm Klipper is ready before printing. The restore does not change `printer.cfg`. Installer versions before 26.11.03.1 saved a `printer.cfg` in the `thr-…` folder, the copy from before they cleared input shaper calibration; do not copy it over the current file, because that discards every configuration change made since. Rerun `M901` if you want input shaper calibration measured with the stock firmware. If `restore` fails, or the THR doesn't come back, keep the printer powered on and follow [THR-only operations](FLASHING.md).
