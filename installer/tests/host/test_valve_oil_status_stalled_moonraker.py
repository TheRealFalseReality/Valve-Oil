from __future__ import annotations

import io
import socket
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.helpers import load_source
from installer.tests.host.test_safety_klipper_fallback import FakeKlipper, idle_status

def _load_server():
    return load_source("vo_status_stalled_moonraker", Path(__file__).resolve().parents[2] / "system/vo_status.py")


def _unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class StalledMoonrakerTests(unittest.TestCase):
    """Uninstall is the way out, so a Moonraker that doesn't answer must not hold it (issue #489)."""

    def setUp(self):
        self.server = _load_server()
        self.server.MOONRAKER = f"http://127.0.0.1:{_unused_port()}"

    def klipper(self, status, state="ready"):
        klipper = FakeKlipper(status, state)
        self.addCleanup(klipper.close)
        self.server.KLIPPER_API_SOCKET = klipper.path
        return klipper

    def test_klipper_answers_for_a_moonraker_that_does_not(self):
        self.klipper(idle_status())
        self.assertEqual(self.server.live_printer(), ())
        self.klipper(idle_status(state="paused"))
        self.assertEqual(self.server.live_printer(), ("printing",))
        self.klipper(idle_status(bed_target=60.0))
        self.assertEqual(self.server.live_printer(), ("heaters_on",))
        self.klipper({}, state="error")
        self.assertEqual(self.server.live_printer(), ("klipper_not_ready",))

    def test_no_answer_from_either_stays_unknown(self):
        self.server.KLIPPER_API_SOCKET = Path("/tmp/vo-no-such-klippy.sock")
        self.assertIsNone(self.server.live_printer())

    def test_what_moonraker_answers_stands(self):
        import urllib.error
        klipper = self.klipper(idle_status())

        def refuses(url, timeout=0):
            raise urllib.error.HTTPError(url, 503, "Klippy Disconnected", {}, io.BytesIO())
        with mock.patch.object(self.server.urllib.request, "urlopen", refuses):
            self.assertIsNone(self.server.live_printer())
        self.assertEqual(klipper.requests, [])


if __name__ == "__main__":
    unittest.main()
