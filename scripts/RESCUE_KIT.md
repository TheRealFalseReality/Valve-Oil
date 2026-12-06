# Rescue kit

The rescue kit gets a printer that stops at its boot logo booting again over USB. The operator steps are in [Recovering a printer that won't boot](../docs/recovering-an-unbootable-printer.md). This page covers building the kit and why the printers break this way.

## Building the rescue kit

`scripts/build_rescue_kit.py` builds the images from a working printer on the same QIDI firmware:

```sh
python3 scripts/build_rescue_kit.py --boot boot-partition-<hash>.img --recovery recovery.img --output-dir rescue-kit
```

- `--boot` is QIDI's boot partition. On a printer with Valve Oil, use its backup in `~/printer_data/vo_system_backups/` (`tltg_optimized_system_backups/` on releases before 26.11.22.3). Valve Oil's boot logo doesn't change the kernel or device tree, but QIDI's own copy keeps the kit to stock bytes.
- `--recovery` is `/dev/block/by-name/recovery`, read with `sudo dd`.

The loader is built from Rockchip's [rkbin](https://github.com/rockchip-linux/rkbin) with `tools/boot_merger` and an RK3308 `MINIALL` file that uses `rk3308_ddr_589MHz_uart2_m1_v2.11.bin`, `rk3308_usbplug_wo_ftl_v1.46.bin`, and `rk3308_miniloader_wo_ftl_v1.43.bin`.

The Plus 5 and Smart 5 have the same RK3308 host board. Their rescue image must be built from that printer's own boot and recovery partitions. On the Smart 5, the boot image sits at the same sector, `0xe800`, as on the Max 4. Whether QIDI's own recovery system sees their eMMC hasn't been checked.

## Why `sbin` breaks

QIDI's system is merged-/usr. `/sbin`, `/bin`, and `/lib` are links into `/usr`, and `/sbin/init`, the first program the kernel starts, is found through the `/sbin` link.

The touchscreen's **Format External Storage** button formats a USB drive as FAT32. Before it does, it looks for `mkfs.vfat` or `mkfs.fat` in `/usr/sbin`, `/sbin`, `/usr/bin`, and `/bin`. When neither is there, it runs `dpkg-deb -x /home/qidi/QIDI_Client/resource/mkfs_tools/dosfstools_4.2-1_arm64.deb /`. `dpkg-deb -x` unpacks the package like an archive, and the package's `sbin` folder replaces the `/sbin` link with a real folder holding only the FAT tools.

The printer keeps running, because everything it needs is already loaded, but the next time Klipper starts it stops with `No library named udev`. The next boot then stops at the logo with no network, whenever it comes: a power cut, a QIDI update, or an installer reboot.

Printers that came with the FAT tools installed never take this path. On those, `/usr/sbin` holds `mkfs.fat` and `/var/lib/dpkg/info/dosfstools.list` exists. The Plus 5's and Smart 5's touchscreen apps carry the same `dosfstools` package and unpack it the same way.

Valve Oil installs QIDI's FAT tools with `dpkg` when they're missing, puts a `/sbin`, `/bin`, or `/lib` folder back to a link when it finds one, and refuses to reboot the printer while `/sbin/init` can't be found. See [The files the printer starts from](../docs/install.md#the-files-the-printer-starts-from).
