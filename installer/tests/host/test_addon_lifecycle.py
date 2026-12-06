from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import shutil
import tarfile
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from installer.runtime import addons
from installer.runtime.models import AddonSpec, AddonsSpec, SystemKernelModuleSpec, SystemWheelSpec
from installer.tests.helpers import load_source

ADDON = addons.OCTOEVERYWHERE
OBICO = addons.OBICO
TAILSCALE = addons.TAILSCALE
ZEROTIER = addons.ZEROTIER
PATHS = addons.addon_paths(ADDON.id)
UNIT_FILE = f"{addons.UNIT_DIR}/{ADDON.unit}"


class FakeHost:
    """systemctl, venv, and pip as the add-on runtime calls them, against a fake root."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.commands: list[list[str]] = []
        self.active = "active"
        self.polls = 0

    def __call__(self, command, **kwargs):
        command = [str(part) for part in command]
        self.commands.append(command)
        if command[:2] == ["systemctl", "is-active"]:
            return CompletedProcess(command, 0, stdout=f"{self.active}\n")
        if command[:2] == ["systemctl", "show"]:
            self.polls += 1
            # A crash-looping service is active between restarts; only its restart count shows it.
            restarts = self.polls if self.active == "restarting" else 0
            state = "active" if self.active == "restarting" else self.active
            return CompletedProcess(command, 0, stdout=f"ActiveState={state}\nNRestarts={restarts}\n")
        if command[1:4] == ["-m", "venv", "--without-pip"]:
            (Path(command[4]) / "bin").mkdir(parents=True)
            (Path(command[4]) / "bin/python3").write_text("", encoding="utf-8")
        elif len(command) > 2 and command[2] == "install":
            site = Path(command[0]).parents[1] / "lib/python3.9/site-packages"
            site.mkdir(parents=True, exist_ok=True)
            for wheel in command[3:]:
                if wheel.endswith(".whl"):
                    (site / Path(wheel).name).write_text("", encoding="utf-8")
        return CompletedProcess(command, 0, stdout="")

    def builds(self) -> int:
        return sum(1 for command in self.commands if command[1:3] == ["-m", "venv"])


def _bundle(installer_root: Path, version: str, ids: tuple[str, ...] = (ADDON.id,)) -> AddonsSpec:
    def artifact(relative: str, data: bytes) -> SystemWheelSpec:
        path = installer_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return SystemWheelSpec(url=f"https://example.invalid/{relative}", archive=relative, sha256=hashlib.sha256(data).hexdigest())

    def addon(addon_id: str) -> AddonSpec:
        source = io.BytesIO()
        with tarfile.open(fileobj=source, mode="w:gz") as tar:
            data = f"VERSION = {version!r}\n".encode("utf-8")
            for name in ("app/__main__.py", "lib/plugin.so.0.0"):
                info = tarfile.TarInfo(f"{addon_id}-{version}/{name}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            # Release archives name shared libraries through links to the file beside them.
            link = tarfile.TarInfo(f"{addon_id}-{version}/lib/plugin.so")
            link.type, link.linkname = tarfile.SYMTYPE, "plugin.so.0.0"
            tar.addfile(link)
        return AddonSpec(
            id=addon_id,
            version=version,
            source=artifact(f"addons/{addon_id}/{addon_id}-{version}.tar.gz", source.getvalue()),
            wheels=(artifact(f"addons/{addon_id}/wheels/example-{version}-py3-none-any.whl", version.encode("utf-8")),),
            sdists=(artifact(f"addons/{addon_id}/sdists/pure-{version}.tar.gz", version.encode("utf-8")),) if addon_id == OBICO.id else (),
        )

    return AddonsSpec(pip_wheel=artifact("addons/pip-25.3-py3-none-any.whl", b"pip"), catalog=tuple(addon(addon_id) for addon_id in ids))


class AddonLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "root"
        self.root.mkdir()
        self.installer_root = Path(tmp.name) / "bundle/installer"
        self.host = FakeHost(self.root)

    def path(self, absolute: str) -> Path:
        return self.root / absolute.lstrip("/")

    def install(self, spec: AddonsSpec, addon_id: str = ADDON.id) -> str:
        return addons.install_addon(
            addon_id, spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None
        )

    def test_install_update_and_remove_touch_only_the_addon(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        self.assertEqual(addons.list_addons(spec, root=self.root, run=self.host)[0]["state"], addons.NOT_INSTALLED)

        self.install(spec)
        for directory in ADDON.data_dirs:
            self.assertTrue(self.path(f"{PATHS.data}/{directory}").is_dir())
        unit = self.path(UNIT_FILE).read_text(encoding="utf-8")
        self.assertTrue(unit.startswith(ADDON.unit_marker))
        self.assertIn('"DisableMoonrakerConfigFileWrites":true', __import__("base64").b64decode(unit.split('"')[-2]).decode())
        self.assertEqual(self.path(f"{PATHS.app}/app/__main__.py").read_text(encoding="utf-8"), "VERSION = '1.0'\n")
        self.assertEqual(self.path(f"{PATHS.app}/lib/plugin.so").read_text(encoding="utf-8"), "VERSION = '1.0'\n")
        self.assertIn(["systemctl", "enable", ADDON.unit], self.host.commands)
        listed = addons.list_addons(spec, root=self.root, run=self.host)[0]
        self.assertEqual((listed["state"], listed["installed_version"], listed["service"]["active"]), (addons.INSTALLED, "1.0", "active"))
        # The plugin's own settings stay; the package's status API and frontend settings are enforced.
        config = self.path(f"{PATHS.data}/config/octoeverywhere.conf")
        config.write_text("[general]\nlocal_web_api_port = 9\nlog_level = DEBUG\n", encoding="utf-8")

        # The same build doesn't rebuild.
        self.install(spec)
        self.assertEqual(self.host.builds(), 1)

        newer = _bundle(self.installer_root, "2.0")
        self.assertEqual(addons.list_addons(newer, root=self.root, run=self.host)[0]["state"], addons.UPDATE_AVAILABLE)
        self.assertEqual(addons.update_installed_addons(spec=newer, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None), [])
        self.assertEqual(self.host.builds(), 2)
        self.assertEqual(addons.read_marker(ADDON.id, root=self.root)["version"], "2.0")
        text = config.read_text(encoding="utf-8")
        self.assertIn("log_level = DEBUG", text)
        self.assertIn(f"local_web_api_port = {addons.OCTOEVERYWHERE_STATUS_PORT}", text)
        self.assertFalse(self.path(PATHS.code + addons.PREVIOUS_SUFFIX).exists())

        self.assertTrue(addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host))
        self.assertIn(["systemctl", "disable", "--now", ADDON.unit], self.host.commands)
        self.assertFalse(self.path(UNIT_FILE).exists())
        self.assertFalse(self.path(addons.ROOT).exists())
        self.assertFalse(addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host))

    def test_an_update_that_does_not_stay_running_puts_the_previous_build_back(self) -> None:
        self.install(_bundle(self.installer_root, "1.0"))
        for failure in ("failed", "restarting"):
            with self.subTest(failure=failure):
                self.host.active = failure
                with self.assertRaises(addons.AddonError):
                    self.install(_bundle(self.installer_root, "2.0"))
        self.assertEqual(addons.read_marker(ADDON.id, root=self.root)["version"], "1.0")
        self.assertEqual(self.path(f"{PATHS.app}/app/__main__.py").read_text(encoding="utf-8"), "VERSION = '1.0'\n")
        self.assertTrue(self.path(UNIT_FILE).exists())

        # A first install that never stays running leaves nothing behind but its data.
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)
        with self.assertRaises(addons.AddonError):
            self.install(_bundle(self.installer_root, "1.0"))
        self.assertIsNone(addons.read_marker(ADDON.id, root=self.root))
        self.assertFalse(self.path(UNIT_FILE).exists())

    def test_addons_installed_under_the_earlier_folder_move_with_their_data(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        earlier = addons.addon_paths(ADDON.id, addons.EARLIER_ROOT)

        def install_earlier() -> None:
            # As releases up to 26.11.18.1 left it: the add-on, its data, and a unit running it from the earlier folder.
            self.install(spec)
            self.path(addons.ROOT).rename(self.path(addons.EARLIER_ROOT))
            self.path(UNIT_FILE).write_text(ADDON.render_unit(earlier), encoding="utf-8")
            self.path(f"{earlier.data}/store/identity").write_text("printer key\n", encoding="utf-8")

        def move() -> list[str]:
            return addons.move_earlier_addons(root=self.root, sudo_password=None, run=self.host)

        install_earlier()
        self.assertEqual(addons.installed_addon_ids(root=self.root), [])
        self.assertEqual(move(), [])
        self.assertEqual(addons.read_marker(ADDON.id, root=self.root)["version"], "1.0")
        self.assertEqual(self.path(f"{PATHS.data}/store/identity").read_text(encoding="utf-8"), "printer key\n")
        self.assertEqual(self.path(UNIT_FILE).read_text(encoding="utf-8"), ADDON.render_unit(PATHS))
        self.assertLess(self.host.commands.index(["systemctl", "stop", ADDON.unit]), self.host.commands.index(["systemctl", "start", ADDON.unit]))
        self.assertFalse(self.path(addons.EARLIER_ROOT).exists())
        # Already moved: the next install neither rebuilds nor finds anything to move.
        self.assertEqual(addons.update_installed_addons(spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None), [])
        self.assertEqual(self.host.builds(), 1)
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)

        # A move cut off after the program moved finishes with the data, and points the unit at both.
        install_earlier()
        self.path(addons.ROOT).mkdir()
        self.path(earlier.code).rename(self.path(PATHS.code))
        self.assertEqual(move(), [])
        self.assertEqual(self.path(f"{PATHS.data}/store/identity").read_text(encoding="utf-8"), "printer key\n")
        self.assertEqual(self.path(UNIT_FILE).read_text(encoding="utf-8"), ADDON.render_unit(PATHS))
        self.assertFalse(self.path(addons.EARLIER_ROOT).exists())
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)

        # Installed again under the new folder since: that install keeps running, the earlier program goes, and the
        # earlier data stays until the add-on is removed.
        install_earlier()
        self.path(UNIT_FILE).unlink()
        self.install(spec)
        unit = self.path(UNIT_FILE).read_text(encoding="utf-8")
        self.assertEqual(move(), [])
        self.assertEqual(self.path(UNIT_FILE).read_text(encoding="utf-8"), unit)
        self.assertFalse(self.path(earlier.code).exists())
        self.assertEqual(self.path(f"{earlier.data}/store/identity").read_text(encoding="utf-8"), "printer key\n")
        self.assertTrue(addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host))
        self.assertFalse(self.path(addons.EARLIER_ROOT).exists())
        self.assertFalse(self.path(addons.ROOT).exists())

    def test_installs_made_outside_valve_oil_are_left_alone(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        for foreign in (UNIT_FILE, "/home/qidi/octoeverywhere/install.sh"):
            with self.subTest(foreign=foreign):
                path = self.path(foreign)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("[Unit]\n", encoding="utf-8")
                self.assertEqual(addons.list_addons(spec, root=self.root, run=self.host)[0]["state"], addons.FOREIGN)
                with self.assertRaises(addons.AddonError):
                    self.install(spec)
                with self.assertRaises(addons.AddonError):
                    addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)
                self.assertEqual(path.read_text(encoding="utf-8"), "[Unit]\n")
                path.unlink()
        self.assertEqual(self.host.builds(), 0)

    def test_obico_keeps_its_server_and_relinks_without_touching_printer_config(self) -> None:
        spec = _bundle(self.installer_root, "1.0", ids=(OBICO.id,))
        paths = addons.addon_paths(OBICO.id)
        self.install(spec, OBICO.id)
        # The launcher that keeps the plugin out of printer.cfg runs in place of the plugin's own entry point.
        unit = self.path(f"{addons.UNIT_DIR}/{OBICO.unit}").read_text(encoding="utf-8")
        self.assertIn(f"-m vo_obico -c {paths.data}/{addons.OBICO_CONFIG}", unit)
        self.assertEqual(self.path(f"{paths.app}/vo_obico.py").read_bytes(), (addons.PAYLOAD_DIR / "vo_obico.py").read_bytes())
        self.assertTrue(any("--no-build-isolation" in command and command[-1].endswith("pure-1.0.tar.gz") for command in self.host.commands))
        self.assertFalse(self.path("/home/qidi/printer_data/config").exists())

        config = self.path(f"{paths.data}/{addons.OBICO_CONFIG}")
        text = config.read_text(encoding="utf-8")
        self.assertIn(f"url = {addons.OBICO_CLOUD}", text)
        self.assertIn("dest_port = 80", text)
        # A self-hosted server and its link survive updates; the package's Moonraker and log settings are enforced.
        config.write_text("[server]\nurl = http://192.168.1.10:3334\nauth_token = secret\n[logging]\npath = /tmp/x.log\n", encoding="utf-8")
        self.install(_bundle(self.installer_root, "2.0", ids=(OBICO.id,)), OBICO.id)
        text = config.read_text(encoding="utf-8")
        self.assertIn("url = http://192.168.1.10:3334", text)
        self.assertIn("auth_token = secret", text)
        self.assertIn(f"path = {addons.OBICO_LOG}", text)

        def relink(server=None) -> None:
            addons.relink_addon(OBICO.id, server=server, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None)

        for bad in ("ftp://server", "http://server\nauth_token = stolen", "http://server/?next=x"):
            with self.subTest(server=bad):
                commands = len(self.host.commands)
                with self.assertRaises(addons.AddonError):
                    relink(bad)
                self.assertEqual(len(self.host.commands), commands)
        self.assertIn("auth_token = secret", config.read_text(encoding="utf-8"))
        relink("https://obico.example.com/")
        text = config.read_text(encoding="utf-8")
        self.assertIn("url = https://obico.example.com\n", text)
        self.assertNotIn("auth_token", text)
        self.assertIn(["systemctl", "restart", OBICO.unit], self.host.commands)
        with self.assertRaises(addons.AddonError):
            addons.relink_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)

    def test_remote_access_addons_are_installed_one_at_a_time(self) -> None:
        spec = _bundle(self.installer_root, "1.0", ids=(ADDON.id, OBICO.id))
        self.install(spec)
        listed = {entry["id"]: entry for entry in addons.list_addons(spec, root=self.root, run=self.host)}
        self.assertEqual((listed[OBICO.id]["state"], listed[OBICO.id]["blocked_by"]), (addons.NOT_INSTALLED, [ADDON.name]))
        with self.assertRaises(addons.AddonError):
            self.install(spec, OBICO.id)
        self.assertIsNone(addons.read_marker(OBICO.id, root=self.root))
        # An installed add-on still updates, and an Obico installed with its own installer blocks OctoEverywhere too.
        self.install(_bundle(self.installer_root, "2.0", ids=(ADDON.id, OBICO.id)))
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)
        foreign = self.path("/home/qidi/moonraker-obico/install.sh")
        foreign.parent.mkdir(parents=True)
        foreign.write_text("", encoding="utf-8")
        with self.assertRaises(addons.AddonError):
            self.install(spec)
        foreign.unlink()
        foreign.parent.rmdir()
        self.install(spec, OBICO.id)
        self.assertEqual(addons.read_marker(OBICO.id, root=self.root)["version"], "1.0")

    def test_a_downloaded_addon_installs_only_the_file_the_manifest_pins(self) -> None:
        def release(version: str) -> tuple[AddonsSpec, bytes]:
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w:gz") as tar:
                for name in ("tailscale", "tailscaled"):
                    info = tarfile.TarInfo(f"tailscale_{version}_arm64/{name}")
                    info.size, info.mode = len(version), 0o755
                    tar.addfile(info, io.BytesIO(version.encode("utf-8")))
            source = SystemWheelSpec(
                url=f"https://example.invalid/tailscale_{version}_arm64.tgz",
                archive=f"addons/tailscale/tailscale_{version}_arm64.tgz",
                sha256=hashlib.sha256(data.getvalue()).hexdigest(),
            )
            base = _bundle(self.installer_root, "1.0", ids=(OBICO.id,))
            return AddonsSpec(pip_wheel=base.pip_wheel, catalog=(*base.catalog, AddonSpec(id=TAILSCALE.id, version=version, source=source, wheels=(), download=True))), data.getvalue()

        served: dict[str, bytes] = {}

        def urlopen(request, timeout=None):
            if request.full_url not in served:
                raise OSError("no route to host")
            return io.BytesIO(served[request.full_url])

        def install(spec: AddonsSpec) -> str:
            return addons.install_addon(
                TAILSCALE.id, spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None, urlopen=urlopen
            )

        paths = addons.addon_paths(TAILSCALE.id)
        spec, data = release("1.0")
        # Another file at the pinned address, or no connection, installs nothing.
        for response in (b"another file", None):
            with self.subTest(response=response):
                served.clear()
                if response is not None:
                    served[spec.catalog[-1].source.url] = response
                with self.assertRaises(addons.AddonError):
                    install(spec)
                self.assertFalse(self.path(paths.code).exists())
                self.assertFalse(self.path(f"{addons.UNIT_DIR}/{TAILSCALE.unit}").exists())

        # It installs beside a remote-access add-on, with no Python environment and nothing read from the bundle.
        self.install(spec, OBICO.id)
        served[spec.catalog[-1].source.url] = data
        self.assertEqual(install(spec), addons.INSTALLED)
        self.assertEqual(self.host.builds(), 1)
        self.assertTrue(os.access(self.path(f"{paths.app}/tailscaled"), os.X_OK))
        self.assertFalse(self.path(paths.env).exists())
        unit = self.path(f"{addons.UNIT_DIR}/{TAILSCALE.unit}").read_text(encoding="utf-8")
        self.assertIn("--tun=userspace-networking", unit)
        self.assertIn("User=qidi", unit)

        # A release whose download fails leaves the installed build running and reports it.
        newer, _ = release("2.0")
        failures = addons.update_installed_addons(
            spec=newer, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None, urlopen=urlopen
        )
        self.assertEqual(len(failures), 1)
        self.assertEqual(addons.read_marker(TAILSCALE.id, root=self.root)["version"], "1.0")
        self.assertEqual(self.path(f"{paths.app}/tailscaled").read_text(encoding="utf-8"), "1.0")

    def test_a_kernel_module_addon_installs_root_owned_modules_only_on_their_kernels(self) -> None:
        program = b"zerotier-one 1.0"
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:xz") as tar:
            for name, content in (("./usr/sbin/zerotier-one", program), ("./etc/init.d/zerotier-one", b"#!/bin/sh\n")):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(content), 0o755
                tar.addfile(info, io.BytesIO(content))
        package = _deb({"debian-binary": b"2.0\n", "control.tar.xz": b"odd", "data.tar.xz": data.getvalue()})
        module = self.installer_root / "system/tun/tun.ko"
        module.parent.mkdir(parents=True)
        module.write_bytes(b"tun module")
        source = SystemWheelSpec(
            url="https://example.invalid/zerotier-one_1.0_arm64.deb",
            archive="addons/zerotier/zerotier-one_1.0_arm64.deb",
            sha256=hashlib.sha256(package).hexdigest(),
        )
        base = _bundle(self.installer_root, "1.0")
        spec = AddonsSpec(
            pip_wheel=base.pip_wheel,
            catalog=(
                AddonSpec(
                    id=ZEROTIER.id,
                    version="1.0",
                    source=source,
                    wheels=(),
                    download=True,
                    kernel_modules=(SystemKernelModuleSpec(name="tun", archive="system/tun/tun.ko", sha256=hashlib.sha256(b"tun module").hexdigest()),),
                    kernel_release="5.10.160",
                    kernel_versions=("#4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025",),
                ),
            ),
        )
        paths = addons.addon_paths(ZEROTIER.id)

        def install() -> str:
            return addons.install_addon(
                ZEROTIER.id, spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host,
                sleep=lambda _: None, urlopen=lambda request, timeout=None: io.BytesIO(package),
            )

        def kernel(version: str) -> None:
            for path, value in ((addons.OSRELEASE, "5.10.160\n"), (addons.KERNEL_VERSION, f"{version}\n")):
                self.path(path).parent.mkdir(parents=True, exist_ok=True)
                self.path(path).write_text(value, encoding="utf-8")

        # Another kernel build, such as one a QIDI update brings, gets nothing.
        kernel("#5 SMP PREEMPT Mon Jan 5 10:00:00 CST 2026")
        with self.assertRaises(addons.AddonError):
            install()
        self.assertFalse(self.path(addons.ROOT).exists())
        self.assertFalse(self.path(addons.SYSTEM_ROOT).exists())

        kernel("#4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025")
        self.assertEqual(install(), addons.INSTALLED)
        # Only the package's program is unpacked, and root loads the module from outside the qidi user's directories.
        self.assertEqual(sorted(path.name for path in self.path(paths.app).iterdir()), ["zerotier-one"])
        self.assertEqual(self.path(f"{paths.app}/zerotier-one").read_bytes(), program)
        self.assertEqual(self.path(f"{paths.system}/tun.ko").read_bytes(), b"tun module")
        loader = self.path(f"{paths.system}/{addons.MODULE_LOADER}").read_text(encoding="utf-8")
        self.assertIn("'5.10.160 #4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025')", loader)
        unit = self.path(f"{addons.UNIT_DIR}/{ZEROTIER.unit}").read_text(encoding="utf-8")
        self.assertIn(f"ExecStartPre=+{paths.system}/{addons.MODULE_LOADER}\n", unit)
        self.assertIn("User=qidi\n", unit)

        # A missing module is put back without rebuilding; removal takes the modules too.
        self.path(f"{paths.system}/tun.ko").unlink()
        self.assertEqual(addons.update_installed_addons(spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None), [])
        self.assertTrue(self.path(f"{paths.system}/tun.ko").is_file())
        self.assertTrue(addons.remove_addon(ZEROTIER.id, root=self.root, sudo_password=None, run=self.host))
        self.assertFalse(self.path(paths.system).exists())
        self.assertFalse(self.path(paths.code).exists())

    def test_files_that_do_not_match_the_manifest_are_refused(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        (self.installer_root / spec.catalog[0].wheels[0].archive).write_bytes(b"tampered")
        with self.assertRaises(addons.AddonError):
            self.install(spec)
        self.assertFalse(self.path(addons.ROOT).exists())


def _deb(members: dict[str, bytes]) -> bytes:
    """A Debian package: an ar archive of its members."""
    out = io.BytesIO()
    out.write(b"!<arch>\n")
    for name, data in members.items():
        out.write(f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode("ascii"))
        out.write(data + (b"\n" if len(data) % 2 else b""))
    return out.getvalue()


def _load_server():
    path = Path(__file__).resolve().parents[2] / "system/vo_addons.py"
    return load_source("vo_addons_under_test", path)


class AddonJobTests(unittest.TestCase):
    def test_jobs_start_as_root_without_a_password(self):
        # An add-on change from Valve Oil UI starts as root through systemd-run, so it works after the operator
        # changed the qidi password; the installer keeps a root helper for its privileged steps.
        server = _load_server()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        server.STATE_DIR = Path(folder.name)
        server.JOB_FILE, server.JOB_LOG, server.JOB_RC = (server.STATE_DIR / name for name in ("job.json", "job.log", "job.rc"))
        catalog = type("Catalog", (), {"reload": lambda self, force=False: None})()
        with patch.object(server.subprocess, "Popen") as popen, patch.object(server.threading, "Thread"):
            popen.return_value.pid = 4321
            server.Jobs(catalog).start("obico", "install")
        started = popen.call_args.args[0][4:]
        self.assertEqual(started[:len(server.SYSTEMD_RUN)], list(server.SYSTEMD_RUN))
        self.assertEqual(started[-5:], [str(server.ADDONS_SH), "install", "obico", "--plain", "--yes"])
        self.assertNotIn("sudo", started)
        self.assertNotIn("VO_SUDO_PASSWORD", popen.call_args.kwargs["env"])


class SpoolmanSetupTests(unittest.TestCase):
    def setUp(self):
        self.server = _load_server()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "moonraker.conf"
        self.server.MOONRAKER_CONF = self.path
        self.original = b"[server]\r\nport: 7125\r\n"
        self.path.write_bytes(self.original)
        self.address = "http://spoolman.local:7912"
        self.config = {"orig": {}, "files": [{"filename": "moonraker.conf", "sections": ["server"]}]}
        self.server._spoolman_config = lambda: self.config
        self.server._spoolman_busy = lambda: False
        self.server._check_spoolman = lambda _: None
        self.server._moonraker = lambda _: {"spoolman_connected": False}

    def test_idle_save_waits_for_reload_and_reports_actual_connection(self):
        def restart():
            self.assertEqual(self.path.read_bytes(), self.original + b"\r\n[spoolman]\r\nserver: http://spoolman.local:7912\r\n")
            self.config["orig"]["spoolman"] = {"server": self.address}

        self.server._restart_moonraker = restart
        self.assertEqual(self.server.save_spoolman({"server": self.address, "previous": None}), {
            "server": self.address, "connected": False, "printer_busy": False,
        })
        self.server._moonraker = lambda _: {"spoolman_connected": True}
        self.assertTrue(self.server.spoolman_status()["connected"])

    def test_busy_or_unreachable_leaves_config_untouched(self):
        self.server._spoolman_busy = lambda: True
        with patch.object(self.server, "_restart_moonraker") as restart, patch.object(self.server, "_check_spoolman") as probe:
            with self.assertRaises(self.server.Conflict):
                self.server.save_spoolman({"server": self.address, "previous": None})
            probe.assert_not_called()
            self.server._spoolman_busy = lambda: False
            probe.side_effect = self.server.RequestError(502, "unreachable")
            with self.assertRaises(self.server.RequestError):
                self.server.save_spoolman({"server": self.address, "previous": None})
            restart.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original)

    def _clock(self):
        clock = types.SimpleNamespace(now=0.0)
        clock.monotonic = lambda: clock.now
        clock.sleep = lambda seconds: setattr(clock, "now", clock.now + seconds)
        self.server.time = clock
        return clock

    def test_restart_that_never_happens_restores_original(self):
        # Moonraker kept answering with the old address for the whole wait, so it still runs on the old file.
        clock = self._clock()
        with patch.object(self.server, "_restart_moonraker", side_effect=OSError):
            with self.assertRaisesRegex(self.server.RequestError, "previous address was put back"):
                self.server.save_spoolman({"server": self.address, "previous": None})
        self.assertGreaterEqual(clock.now, self.server.SPOOLMAN_RESTART_SECONDS)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_refused_restart_restores_original_at_once(self):
        clock = self._clock()
        refused = urllib.error.HTTPError(self.server.MOONRAKER_URL + "/server/restart", 400, "Bad Request", {}, io.BytesIO())
        self.addCleanup(refused.close)
        with patch.object(self.server, "_restart_moonraker", side_effect=refused):
            with self.assertRaisesRegex(self.server.RequestError, "refused"):
                self.server.save_spoolman({"server": self.address, "previous": None})
        self.assertEqual(clock.now, 0.0)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_slow_restart_keeps_the_new_file(self):
        # Moonraker stopped answering after the restart and isn't back by the deadline. It may have read the new
        # file already, so putting the old one back could leave Moonraker and the file disagreeing.
        self._clock()
        config = self.server._spoolman_config
        answers = iter([config()])

        def down():
            try:
                return next(answers)
            except StopIteration:
                raise self.server.RequestError(503, "down") from None

        self.server._restart_moonraker = lambda: setattr(self.server, "_spoolman_config", down)
        with self.assertRaisesRegex(self.server.RequestError, "new address is saved"):
            self.server.save_spoolman({"server": self.address, "previous": None})
        self.assertIn(b"server: http://spoolman.local:7912", self.path.read_bytes())

    def test_restart_that_comes_back_after_going_down_succeeds(self):
        self._clock()
        config = self.server._spoolman_config
        answers = iter([None, None])

        def restarting():
            if next(answers, "back") is None:
                raise self.server.RequestError(503, "down")
            self.config["orig"]["spoolman"] = {"server": self.address}
            return config()

        self.server._restart_moonraker = lambda: setattr(self.server, "_spoolman_config", restarting)
        self.assertEqual(self.server.save_spoolman({"server": self.address, "previous": None})["server"], self.address)

    def test_config_folder_reached_through_a_link_saves(self):
        real = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, real)
        link = Path(tempfile.mkdtemp()) / "config"
        self.addCleanup(shutil.rmtree, link.parent)
        link.symlink_to(real, target_is_directory=True)
        self.path = link / "moonraker.conf"
        self.path.write_bytes(self.original)
        self.server.MOONRAKER_CONF = self.path
        self.server._restart_moonraker = lambda: self.config["orig"].update(spoolman={"server": self.address})
        self.server.save_spoolman({"server": self.address, "previous": None})
        self.assertIn(b"[spoolman]", (real / "moonraker.conf").read_bytes())

    def test_linked_or_outside_file_is_refused(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside)
        (outside / "spoolman.conf").write_text("[spoolman]\nserver: http://previous.local:7912\n")
        self.path.with_name("linked.conf").symlink_to(outside / "spoolman.conf")
        self.config["orig"]["spoolman"] = {"server": "http://previous.local:7912"}
        for name in ("linked.conf", f"../{outside.name}/spoolman.conf"):
            self.config["files"][1:] = [{"filename": name, "sections": ["spoolman"]}]
            with self.subTest(name=name), self.assertRaises(self.server.Conflict):
                self.server.save_spoolman({"server": self.address, "previous": "http://previous.local:7912"})
        self.assertIn("previous.local", (outside / "spoolman.conf").read_text())

    def test_hand_written_address_is_shown_and_can_be_replaced(self):
        written = "https://user:pass@proxy.example/spoolman"
        self.path.write_text(f"[server]\nport: 7125\n\n[spoolman]\nserver: {written}\n")
        self.config["files"][0]["sections"].append("spoolman")
        self.config["orig"]["spoolman"] = {"server": written}
        self.assertEqual(self.server.spoolman_status()["server"], written)
        self.server._restart_moonraker = lambda: self.config["orig"]["spoolman"].update(server=self.address)
        self.server.save_spoolman({"server": self.address, "previous": written})
        self.assertEqual(self.path.read_text(), f"[server]\nport: 7125\n\n[spoolman]\nserver: {self.address}\n")

    def test_moonraker_errors_become_request_errors(self):
        server = _load_server()
        for result in (http.client.IncompleteRead(b""), {"orig": {}, "files": [{"filename": 1}]}, {"orig": [], "files": []}):
            def moonraker(_path, result=result):
                if isinstance(result, Exception):
                    raise result
                return result

            server._moonraker = moonraker
            with self.subTest(result=result), self.assertRaises(server.RequestError):
                server._spoolman_config()
        with patch.object(server, "_get_json", side_effect=http.client.BadStatusLine("")):
            self.assertTrue(server._spoolman_busy())

    def test_slow_name_lookup_fails_within_its_limit(self):
        server = _load_server()
        server.SPOOLMAN_LOOKUP_SECONDS = 0.05
        release = threading.Event()
        self.addCleanup(release.set)
        with patch.object(server.socket, "getaddrinfo", side_effect=lambda *_a, **_k: release.wait(5) and []):
            started = time.monotonic()
            with self.assertRaises(server.RequestError):
                server._check_spoolman("http://spoolman.local:7912")
        self.assertLess(time.monotonic() - started, 1.0)

    def test_update_preserves_other_options_in_the_included_file(self):
        other = self.path.with_name("spoolman.conf")
        previous = "http://previous.local:7912"
        old = "# Keep me\n[spoolman]\nserver = previous.local:7912 # keep\nsync_rate: 6\n"
        other.write_text(old)
        self.config["files"].append({"filename": other.name, "sections": ["spoolman"]})
        self.config["orig"]["spoolman"] = {"server": "previous.local:7912"}
        self.server._restart_moonraker = lambda: self.config["orig"]["spoolman"].update(server=self.address)
        with self.assertRaises(self.server.Conflict):
            self.server.save_spoolman({"server": self.address, "previous": None})
        self.server.save_spoolman({"server": self.address, "previous": previous})
        self.assertEqual(other.read_text(), old.replace("previous.local:7912", self.address))
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_rejects_addresses_that_could_change_configuration_syntax(self):
        for value in ("file:///etc/hosts", "http://a:p@spoolman.local", "http://a\n[server]", "http://a/#fragment", "http://a/../x", "http://a:0"):
            with self.subTest(value=value), self.assertRaises(self.server.RequestError):
                self.server._spoolman_address(value)


class AddonServiceRequestTests(unittest.TestCase):
    """The add-ons service starts root-level changes, so only same-origin Fluidd requests may start them."""

    @classmethod
    def setUpClass(cls) -> None:
        server = _load_server()
        started: list[tuple[str, str]] = []

        class Catalog:
            error = None

            def entries(self):
                return [{"id": "octoeverywhere", "state": "not_installed"}, {"id": "obico", "state": "installed"}]

            def reload(self, *, force=False):
                pass

        class Jobs:
            def busy(self):
                return False

            def current(self):
                return None

            def start(self, addon, action, options=()):
                started.append((addon, action, *options))
                return {"addon": addon, "action": action, "state": "running"}

        server.printer_busy = lambda: False
        server.Handler.catalog = Catalog()
        server.Handler.jobs = Jobs()
        cls.started = started
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request(self, path: str, *, method: str = "POST", headers: dict[str, str] | None = None, body: bytes = b"{}") -> tuple[int, dict]:
        request = urllib.request.Request(self.base + path, data=body if method == "POST" else None, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    def test_only_marked_same_origin_json_posts_start_jobs(self) -> None:
        good = {"X-Valve-Oil": "addons", "Content-Type": "application/json", "Host": "printer.local", "Origin": "http://printer.local"}
        rejected = (
            {key: value for key, value in good.items() if key != "X-Valve-Oil"},
            {**good, "Content-Type": "application/x-www-form-urlencoded"},
            {**good, "Origin": "http://evil.example"},
        )
        for headers in rejected:
            with self.subTest(headers=headers):
                status, _ = self.request("/api/addons/octoeverywhere/install", headers=headers)
                self.assertIn(status, {400, 403})
        self.assertEqual(self.started, [])
        self.assertEqual(self.request("/api/addons/unknown/install", headers=good)[0], 404)
        self.assertEqual(self.request("/api/addons/octoeverywhere/reboot", headers=good)[0], 404)
        status, body = self.request("/api/addons/octoeverywhere/install", headers=good)
        self.assertEqual((status, body["job"]["action"]), (202, "install"))
        self.assertEqual(self.started, [("octoeverywhere", "install")])
        # A relink may name a server, passed to addons.sh as a single option; nothing else takes a body.
        for body in (b'{"server": ["x"]}', b'{"server": "' + b"a" * 300 + b'"}', b"[]", b"not json"):
            with self.subTest(body=body[:20]):
                self.assertEqual(self.request("/api/addons/obico/relink", headers=good, body=body)[0], 400)
        self.assertEqual(self.request("/api/addons/obico/install", headers=good, body=b'{"server": "http://x"}')[0], 400)
        status, _ = self.request("/api/addons/obico/relink", headers=good, body=b'{"server": "--help http://x"}')
        self.assertEqual(status, 202)
        self.assertEqual(self.started[-1], ("obico", "relink", "--server=--help http://x"))
        # A ZeroTier network ID reaches zerotier-one's command line, so only 16 hex digits are accepted.
        for body in (b'{"network": "--help"}', b'{"network": "8056c2e21c00000"}', b'{"network": "8056c2e21c00000g"}', b"{}"):
            with self.subTest(body=body):
                self.assertEqual(self.request("/api/addons/zerotier/join", headers=good, body=body)[0], 400)
                self.assertEqual(self.request("/api/addons/zerotier/leave", headers=good, body=body)[0], 400)
        status, body = self.request("/api/addons", method="GET")
        self.assertEqual((status, body["addons"][0]["id"], body["busy"]), (200, "octoeverywhere", False))


class AddonPrinterStateTests(unittest.TestCase):
    """Building an add-on takes the CPU and memory a print or a calibration needs, so the service and addons.sh refuse
    installs, updates, and relinks while either runs; a heater that is on doesn't block."""

    STATES = (
        ({"print_stats": {"state": "printing"}, "idle_timeout": {"state": "Printing"}}, True),
        ({"print_stats": {"state": "paused"}, "idle_timeout": {"state": "Idle"}}, True),
        # A calibration runs G-code outside a print.
        ({"print_stats": {"state": "standby"}, "idle_timeout": {"state": "Printing"}}, True),
        # Heaters on, nothing running.
        ({"print_stats": {"state": "standby"}, "idle_timeout": {"state": "Ready"}}, False),
        ({"print_stats": {"state": "complete"}, "idle_timeout": {"state": "Idle"}}, False),
    )

    def test_installs_wait_for_prints_and_calibrations_but_not_heaters(self) -> None:
        from installer.runtime import addons_cli

        server = _load_server()
        for status, busy in self.STATES:
            with self.subTest(status=status):
                server._get_json = lambda url, timeout, status=status: {"result": {"status": status}}
                self.assertEqual(server.printer_busy(), busy)

                def urlopen(url, timeout, status=status):
                    return io.BytesIO(json.dumps({"result": {"status": status}}).encode())

                if busy:
                    with self.assertRaises(addons.AddonError):
                        addons_cli._ensure_not_printing("http://moonraker/printer/objects/query?print_stats", urlopen=urlopen)
                else:
                    addons_cli._ensure_not_printing("http://moonraker/printer/objects/query?print_stats", urlopen=urlopen)


if __name__ == "__main__":
    unittest.main()
