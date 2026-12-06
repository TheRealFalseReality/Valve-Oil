"""The camera captures about a frame a second with nobody watching: viewers stream, so they get every frame, and a
timelapse print keeps a stream open so its frames are current. Valve Oil changes QIDI's camera entry only while it is
QIDI's, and puts back only what it changed."""
from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import unittest
from types import SimpleNamespace

from installer.runtime import camera
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import REPO_ROOT, temp_path

SYSTEM = REPO_ROOT / "installer/system"
STOCK_CONF = REPO_ROOT / "installer/stock/qidi-max4-defaults/firmwares/01.01.07.02/config/crowsnest.conf"
UID = "eb58151f-a04c-4613-994a-7d7e770e137c"
# QIDI's entry as the Max 4, Plus 5, and Smart 5 databases ship it.
QIDI_ENTRY = {
    "name": "qidi", "enabled": True, "icon": "mdiWebcam", "aspect_ratio": "4:3", "target_fps": 15,
    "target_fps_idle": 5, "location": "printer", "service": "mjpegstreamer-adaptive",
    "stream_url": "/webcam/?action=stream", "snapshot_url": "/webcam/?action=snapshot", "flip_horizontal": False,
    "flip_vertical": False, "rotation": 0, "source": "database", "extra_data": {}, "uid": UID,
}


def _load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SYSTEM / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AGENT = _load("vo_qidi_agent")
KEEPER = _load("vo_camera_keeper")


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Moonraker:
    """Moonraker's webcam API over HTTP, holding the entries; post_item updates the fields it is given."""

    def __init__(self, webcams=None, *, down=False):
        self.webcams = [dict(entry) for entry in (webcams or [])]
        self.down = down
        self.posts = []

    def __call__(self, request, timeout=0):
        if self.down:
            raise OSError("Connection refused")
        url = getattr(request, "full_url", str(request))
        if url.endswith("/server/webcams/list"):
            return _Response(json.dumps({"result": {"webcams": self.webcams}}).encode())
        body = json.loads(request.data.decode())
        self.posts.append((url.split("7125", 1)[-1], body))
        if url.endswith("/server/webcams/item"):
            entry = next(entry for entry in self.webcams if entry["uid"] == body["uid"])
            entry.update({key: value for key, value in body.items() if key != "uid"})
        return _Response(b'{"result": "ok"}')


def _paths():
    root = temp_path("camera-") / "printer_data"
    (root / "config").mkdir(parents=True)
    return SimpleNamespace(printer_data_root=root, moonraker_url="http://127.0.0.1:7125/printer/objects/query?print_stats")


def _reporter():
    return PlainReporter(io.StringIO())


class CameraEntryTests(unittest.TestCase):
    def test_qidis_entry_streams_and_uninstall_puts_it_back(self):
        paths, moonraker = _paths(), Moonraker([QIDI_ENTRY])
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams[0]["service"], "mjpegstreamer")
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(len(moonraker.posts), 1)
        camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams, [QIDI_ENTRY])
        self.assertFalse((paths.printer_data_root / camera.RECORD).exists())

    def test_an_entry_the_operator_set_is_left_alone(self):
        for changed in ({"service": "webrtc-camerastreamer"}, {"name": "printer"},
                        {"stream_url": "http://10.0.0.5/stream"}):
            with self.subTest(changed=changed):
                paths, moonraker = _paths(), Moonraker([{**QIDI_ENTRY, **changed}])
                camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
                camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
                self.assertEqual(moonraker.posts, [])
                self.assertFalse((paths.printer_data_root / camera.RECORD).exists())

    def test_uninstall_keeps_a_viewer_the_operator_chose_after_install(self):
        paths, moonraker = _paths(), Moonraker([QIDI_ENTRY])
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        moonraker.webcams[0]["service"] = "uv4l-mjpeg"
        camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams[0]["service"], "uv4l-mjpeg")
        self.assertFalse((paths.printer_data_root / camera.RECORD).exists())

    def test_moonraker_not_answering_changes_nothing_and_the_record_waits(self):
        paths, moonraker = _paths(), Moonraker([QIDI_ENTRY])
        camera.switch_entry(paths, reporter=_reporter(), urlopen=Moonraker(down=True))
        self.assertFalse((paths.printer_data_root / camera.RECORD).exists())
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        camera.restore_entry(paths, reporter=_reporter(), urlopen=Moonraker(down=True))
        self.assertTrue((paths.printer_data_root / camera.RECORD).exists())
        camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams[0]["service"], "mjpegstreamer-adaptive")


class CrowsnestRestartTests(unittest.TestCase):
    """crowsnest reads crowsnest.conf as it starts, so it restarts when its running ustreamer disagrees."""

    def _proc(self, *cmdlines):
        proc = temp_path("proc-")
        for pid, arguments in enumerate(cmdlines, start=100):
            (proc / str(pid)).mkdir(parents=True)
            (proc / str(pid) / "cmdline").write_bytes(b"\0".join(argument.encode() for argument in arguments) + b"\0")
        return proc

    def _restarts(self, *, flag: bool, running):
        paths = _paths()
        text = STOCK_CONF.read_text(encoding="utf-8")
        if flag:
            text = camera.klipper_cfg.set_option_value(text, "cam 1", "custom_flags", "--slowdown", add_missing=True)
        (paths.printer_data_root / camera.CONF).write_text(text, encoding="utf-8")
        ustreamer = ["/home/qidi/crowsnest/bin/ustreamer/ustreamer", "--host", "127.0.0.1", "-p", "8080"]
        cmdlines = [["xargs", ustreamer[0]], ["bash", "crowsnest"]]
        if running is not None:
            cmdlines.append(ustreamer + (["--slowdown"] if running else []))
        moonraker = Moonraker()
        camera.sync_crowsnest(paths, reporter=_reporter(), urlopen=moonraker, proc=self._proc(*cmdlines))
        return moonraker.posts

    def test_crowsnest_restarts_only_when_the_running_streamer_differs(self):
        restart = [("/machine/services/restart", {"service": "crowsnest"})]
        self.assertEqual(self._restarts(flag=True, running=False), restart)
        self.assertEqual(self._restarts(flag=False, running=True), restart)
        self.assertEqual(self._restarts(flag=True, running=True), [])
        self.assertEqual(self._restarts(flag=False, running=False), [])
        # crowsnest not streaming: it reads crowsnest.conf when it starts.
        self.assertEqual(self._restarts(flag=True, running=None), [])


class _Stream:
    """ustreamer's side of the keeper's connection: frame headers until it closes."""

    def __init__(self):
        self.sent = b""
        self.closed = False
        self.ended = asyncio.Event()

    async def read(self, size):
        await self.ended.wait()
        return b""

    def write(self, data):
        self.sent += data

    async def drain(self):
        pass

    def close(self):
        self.closed = True


class _Moonraker:
    def __init__(self, enabled):
        self.enabled = enabled

    async def call(self, method, params=None, timeout=None):
        if method == "machine.timelapse.get_settings":
            if self.enabled is None:
                raise AGENT.MoonrakerError("Method not found")
            return {"enabled": self.enabled, "mode": "layermacro"}
        raise AGENT.MoonrakerError(f"unexpected call {method}")


class CameraKeeperTests(unittest.TestCase):
    def _run(self, steps, *, timelapse=True):
        """Run the keeper through `steps`, each a print state or "drop" (ustreamer closes the stream); returns the
        streams opened and whether one was open after each step."""
        streams, open_after = [], []
        retries = []

        async def open_connection(host, port):
            self.assertEqual((host, port), ("127.0.0.1", 8080))
            stream = _Stream()
            streams.append(stream)
            return stream, stream

        async def sleep(seconds):
            retries.append(seconds)

        async def scenario():
            context = AGENT.Context("QD_MAX4", version="01.01.07.02")
            context.connection = _Moonraker(timelapse)
            keeper = KEEPER.CameraKeeper(context, open_connection=open_connection, sleep=sleep)
            for step in steps:
                if step == "drop":
                    streams[-1].ended.set()
                else:
                    context._status_update({"print_stats": {"state": step}})
                for _ in range(5):
                    await asyncio.sleep(0)
                open_after.append(bool(streams) and not streams[-1].closed)
            if keeper.holder is not None:
                keeper.holder.cancel()
                await asyncio.sleep(0)

        asyncio.run(scenario())
        return streams, open_after, retries

    def test_a_timelapse_print_holds_a_headers_only_stream_until_it_ends(self):
        streams, open_after, _ = self._run(["standby", "printing", "paused", "printing", "complete"])
        self.assertEqual(open_after, [False, True, False, True, False])
        self.assertEqual(len(streams), 2)
        self.assertTrue(streams[0].sent.startswith(b"GET /stream?zero_data=1 HTTP/1.1\r\n"))

    def test_the_stream_opens_again_after_crowsnest_restarts(self):
        streams, open_after, retries = self._run(["printing", "drop"])
        self.assertEqual(len(streams), 2)
        self.assertEqual(open_after, [True, True])
        self.assertEqual(retries, [KEEPER.RETRY_SECONDS])

    def test_without_a_timelapse_nothing_is_held(self):
        for timelapse in (False, None):
            with self.subTest(timelapse=timelapse):
                streams, _, _ = self._run(["printing"], timelapse=timelapse)
                self.assertEqual(streams, [])


if __name__ == "__main__":
    unittest.main()
