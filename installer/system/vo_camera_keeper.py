# vo:camera-keeper
"""Keeps the camera capturing every frame while a print with Moonraker's timelapse on runs.

Valve Oil starts the camera's ustreamer with --slowdown (installer/runtime/camera.py), so with no stream client it
captures about one frame a second. A snapshot isn't a stream client: ustreamer answers it with the last frame it
captured, up to a second old, and Moonraker's timelapse takes its frames as snapshots, just after the toolhead moves
aside. While print_stats is printing and the timelapse is enabled, this holds one stream client that asks for frame
headers only (zero_data), so ustreamer captures at full rate and each timelapse frame is current. It closes the client
otherwise, and opens it again when crowsnest restarts.

Run by vo-qidi-agent.service as one of vo_qidi_agent.py's helpers, which calls setup(context).
"""
import asyncio
import logging

HOST = "127.0.0.1"
PORT = 8080
REQUEST = (b"GET /stream?zero_data=1 HTTP/1.1\r\nHost: 127.0.0.1:8080\r\n"
           b"User-Agent: vo-camera-keeper\r\nConnection: close\r\n\r\n")
CHUNK = 4096
RETRY_SECONDS = 5.0

LOG = logging.getLogger("vo_camera_keeper")


class CameraKeeper:
    def __init__(self, context, *, open_connection=asyncio.open_connection, sleep=asyncio.sleep):
        self.context = context
        self.open_connection = open_connection
        self.sleep = sleep
        self.timelapse = False
        self.holder = None
        context.subscribe({"print_stats": ["state"]})
        context.on_status(self._status)
        context.on_connected(self.refresh)
        # Moonraker's timelapse sends this when its settings change, among other events.
        context.on_notification("notify_timelapse_event", lambda params: self.refresh())

    def wanted(self):
        return self.context.print_state() == "printing" and self.timelapse

    def _status(self, changes):
        if "state" in (changes.get("print_stats") or {}):
            if self.context.print_state() == "printing":
                asyncio.ensure_future(self.refresh())
            else:
                self.update()

    async def refresh(self):
        """Read whether the timelapse is on, then hold or close the stream client."""
        try:
            settings = await self.context.call("machine.timelapse.get_settings")
            self.timelapse = isinstance(settings, dict) and settings.get("enabled") is True
        except Exception as exc:
            # No timelapse component, or Moonraker isn't connected: nothing takes timelapse frames.
            LOG.debug("timelapse settings not read: %s", exc)
            self.timelapse = False
        self.update()

    def update(self):
        if self.wanted():
            if self.holder is None or self.holder.done():
                self.holder = asyncio.ensure_future(self._hold())
        elif self.holder is not None:
            self.holder.cancel()
            self.holder = None

    async def _hold(self):
        while True:
            writer = None
            try:
                reader, writer = await self.open_connection(HOST, PORT)
                writer.write(REQUEST)
                await writer.drain()
                LOG.info("holding the camera stream for the timelapse")
                while await reader.read(CHUNK):
                    pass
                LOG.info("the camera stream closed; opening it again")
            except asyncio.CancelledError:
                raise
            except OSError as exc:
                LOG.info("the camera stream couldn't be opened: %s", exc)
            finally:
                if writer is not None:
                    writer.close()
            await self.sleep(RETRY_SECONDS)


def setup(context):
    return CameraKeeper(context)
