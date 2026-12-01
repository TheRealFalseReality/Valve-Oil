from __future__ import annotations

import collections
import copy
import json
import sys
import types
import unittest

from installer.tests.klipper_fakes import load_extra


klipper_health = load_extra("klipper_health")

NEVER = 9999999999999999.


class Timer:
    def __init__(self, callback, waketime):
        self.callback = callback
        self.waketime = waketime


class Reactor:
    """Klipper's timer list semantics."""

    NEVER = NEVER

    def __init__(self):
        self._timers = []

    def register_timer(self, callback, waketime=NEVER):
        timer = Timer(callback, waketime)
        self._timers = self._timers + [timer]
        return timer

    def unregister_timer(self, timer):
        timers = list(self._timers)
        timers.pop(timers.index(timer))
        self._timers = timers


class BoxExtras:
    """The shape of QIDI's load-cell checks: each check registers a new
    timer and keeps only the latest."""

    def __init__(self, reactor):
        self.reactor = reactor
        self.read_wei_timer = None
        self.init_probe_data_advance_timer = None
        self.heating_timers = {}

    def _read_wei_timer(self, eventtime):
        return NEVER

    def _init_probe_data_advance(self, eventtime):
        return NEVER

    def detect_filament_loaded(self):
        if self.read_wei_timer is not None:
            self.read_wei_timer.waketime = NEVER
        self.read_wei_timer = self.reactor.register_timer(self._read_wei_timer, 0.)
        self.read_wei_timer.waketime = NEVER

    def auto_detect_filament_advance(self, finish=True):
        self.init_probe_data_advance_timer = self.reactor.register_timer(
            self._init_probe_data_advance, 0.)
        if finish:
            self.init_probe_data_advance_timer.waketime = NEVER
            self.init_probe_data_advance_timer = None


class FinishedTimerCleanupTest(unittest.TestCase):
    def cleanup(self, reactor):
        health = object.__new__(klipper_health.KlipperHealth)
        health.reactor = reactor
        health.removed = 0
        return health.cleanup()

    def test_removes_only_timers_qidi_can_no_longer_run(self) -> None:
        reactor = Reactor()
        live = reactor.register_timer(lambda eventtime: eventtime + 1., 0.)
        stopped = reactor.register_timer(lambda eventtime: NEVER, NEVER)
        extras = BoxExtras(reactor)
        for _ in range(3):
            extras.auto_detect_filament_advance()
            extras.detect_filament_loaded()
            extras.detect_filament_loaded()
        held = extras.read_wei_timer
        # A baseline still sampling is live and held.
        extras.auto_detect_filament_advance(finish=False)
        sampling = extras.init_probe_data_advance_timer
        # A stopped timer QIDI keeps in a container stays too.
        extras.heating_timers["box1"] = reactor.register_timer(extras._read_wei_timer, NEVER)

        self.assertEqual(self.cleanup(reactor), 8)

        self.assertEqual(
            set(map(id, reactor._timers)),
            {id(live), id(stopped), id(held), id(sampling), id(extras.heating_timers["box1"])})
        self.assertEqual(self.cleanup(reactor), 0)

    def test_timer_count_stays_flat_across_loads(self) -> None:
        reactor = Reactor()
        extras = BoxExtras(reactor)
        counts = []
        for _ in range(50):
            extras.auto_detect_filament_advance()
            extras.detect_filament_loaded()
            extras.detect_filament_loaded()
            self.cleanup(reactor)
            counts.append(len(reactor._timers))
        self.assertEqual(set(counts), {1})


class BoxStatusCopyTest(unittest.TestCase):
    """QIDI's multi_color_controller deep-copies its flattened Box status on
    every get_status."""

    def controller(self):
        module = types.ModuleType("vo_test_multi_color_controller")
        module.copy = copy
        source = (
            "class MultiColorController:\n"
            "    def __init__(self):\n"
            "        self.flat = {'loaded_slot': 'slot3', 'box_count': 2, 'temp': 29.5, 'ok': True,\n"
            "                     'retry_step': None, 'box0_color_rgb_str': ['#FF0000'],\n"
            "                     'nested': {'drying': {'end_time': 0.0}, 'slots': [(1, 2), [3]]}}\n"
            "        self.extra = {}\n"
            "    def get_status(self, eventtime=None):\n"
            "        return {'box': copy.deepcopy(self.flat), 'extra': copy.deepcopy(self.extra)}\n"
        )
        exec(source, module.__dict__)
        sys.modules[module.__name__] = module
        self.addCleanup(sys.modules.pop, module.__name__)
        return module, module.MultiColorController()

    def test_status_is_the_same_independent_copy(self) -> None:
        module, controller = self.controller()
        stock = controller.get_status()

        self.assertTrue(klipper_health.lighten_status_copy(controller))
        self.assertTrue(klipper_health.lighten_status_copy(controller))
        status = controller.get_status()

        self.assertEqual(json.dumps(status, sort_keys=True), json.dumps(stock, sort_keys=True))
        self.assertEqual(type(status["box"]["nested"]["slots"][0]), tuple)
        Coord = collections.namedtuple("Coord", "x y z e")
        position = Coord(1., 2., 3., 0.)
        self.assertIs(klipper_health._deepcopy({"position": position})["position"], position)
        self.assertEqual(klipper_health._deepcopy({"p": Coord([1.], 2., 3., 0.)}),
                         copy.deepcopy({"p": Coord([1.], 2., 3., 0.)}))
        controller.flat["box0_color_rgb_str"][0] = "#00FF00"
        controller.flat["nested"]["drying"]["end_time"] = 5.0
        self.assertEqual(status["box"]["box0_color_rgb_str"], ["#FF0000"])
        self.assertEqual(status["box"]["nested"]["drying"]["end_time"], 0.0)
        self.assertIs(module.copy.copy, copy.copy)

    def test_other_values_keep_deepcopy(self) -> None:
        _module, controller = self.controller()
        klipper_health.lighten_status_copy(controller)
        shared = [1]
        controller.extra = {"a": shared, "b": shared, "slots": {1, 2}}

        extra = controller.get_status()["extra"]

        self.assertEqual(extra["slots"], {1, 2})
        self.assertIs(extra["a"], extra["b"])
        self.assertIsNot(extra["a"], shared)

    def test_module_without_copy_is_left_alone(self) -> None:
        module, controller = self.controller()
        module.copy = types.ModuleType("copy")

        self.assertFalse(klipper_health.lighten_status_copy(controller))
        self.assertIsNot(getattr(module.copy, "deepcopy", None), klipper_health._deepcopy)


class LoadCellProbeSyncFailureTest(unittest.TestCase):
    """QIDI's load-cell probe (extras/air) raises "WEIGHT sensor error" for
    any failed endstop sync, the timeout included."""

    def setUp(self) -> None:
        class MCU:
            def __init__(self, name, freq):
                self.name = name
                self.freq = freq

            def get_name(self):
                return self.name

            def seconds_to_clock(self, time):
                return int(time * self.freq)

        class MCU_trsync:
            """The shape of Klipper's MCU_trsync."""

            REASON_ENDSTOP_HIT = 1
            REASON_HOST_REQUEST = 2
            REASON_PAST_END_TIME = 3
            REASON_COMMS_TIMEOUT = 4

            def __init__(self, mcu):
                self.mcu = mcu
                self.reason = None

            def get_mcu(self):
                return self.mcu

            def start(self, print_time, report_offset, trigger_completion, expire_timeout):
                pass

            def _handle_trsync_state(self, params):
                pass

            def stop(self):
                return self.reason

        saved = (MCU_trsync.start, MCU_trsync._handle_trsync_state, MCU_trsync.stop)
        self.assertTrue(klipper_health._wrap_trsync(MCU_trsync))
        self.assertTrue(klipper_health._wrap_trsync(MCU_trsync))
        self.assertIsNot(MCU_trsync.stop, saved[2])
        self.thr = MCU_trsync(MCU("THR", 72000000))
        self.mcu = MCU_trsync(MCU("mcu", 168000000))
        trsyncs = [self.thr, self.mcu]

        class WeighEndstopWrapper:
            def __init__(self):
                self._dispatch = types.SimpleNamespace(_trsyncs=trsyncs)
                self.error = None

            def home_wait(self, home_end_time):
                for trsync in self._dispatch._trsyncs:
                    trsync.stop()
                if self.error:
                    raise RuntimeError(self.error)
                return home_end_time

        air = types.ModuleType("extras.air")
        air.WeighEndstopWrapper = WeighEndstopWrapper
        sys.modules["extras.air"] = air
        self.addCleanup(sys.modules.pop, "extras.air")

        health = object.__new__(klipper_health.KlipperHealth)
        health.printer = types.SimpleNamespace(lookup_object=lambda name, default=None: default)
        health.reactor = Reactor()
        health.reactor.monotonic = lambda: 20.
        health.samples = collections.deque([(10., 1., 0.002), (15., 2.5, 0.040)])
        health.sync_summary = None
        health.command_stalls = []
        self.health = health
        self.messages = []
        health.gcode = types.SimpleNamespace(respond_info=self.messages.append)
        klipper_health._current[0] = health
        self.addCleanup(klipper_health._current.__setitem__, 0, None)
        health._connect()
        self.endstop = WeighEndstopWrapper()

    @staticmethod
    def report(trsync, receive_time, clock, can_trigger=1, reason=0):
        trsync._handle_trsync_state({
            "#receive_time": receive_time, "clock": clock & 0xffffffff,
            "can_trigger": can_trigger, "trigger_reason": reason})

    def test_sync_failure_reports_context_and_keeps_the_error(self) -> None:
        self.assertEqual(self.endstop.home_wait(3.), 3.)
        self.endstop.error = "WEIGHT sensor error"

        with self.assertRaisesRegex(RuntimeError, "^WEIGHT sensor error$"):
            self.endstop.home_wait(3.)

        self.assertEqual(len(self.messages), 1)
        self.assertIn('"WEIGHT sensor error"', self.messages[0])
        self.assertIn("on THR and mcu", self.messages[0])
        self.assertIn("30% busy", self.messages[0])
        self.assertIn("40 ms late", self.messages[0])

    def test_sync_failure_names_the_board_that_timed_out_and_report_gaps(self) -> None:
        # THR sends one report 20 ms after the last, across its 32-bit clock
        # wrap, and its next reaches Klipper 52 ms after that one; the
        # mainboard's sync times out meanwhile.
        for trsync in (self.thr, self.mcu):
            trsync.start(100., 0., None, 0.050)
        thr_clock = 2**32 - 2 * 1080000
        for sent_ms, receive_time in ((0, 5.000), (15, 5.015), (35, 5.035), (50, 5.087)):
            self.report(self.thr, receive_time, thr_clock + sent_ms * 72000)
        for i in range(5):
            self.report(self.mcu, 5.005 + i * 0.015, 900000000 + i * 2520000)
        self.report(self.mcu, 5.076, 900000000 + 5 * 2520000 - 1680000,
                    can_trigger=0, reason=4)
        self.report(self.thr, 5.088, 0, can_trigger=0, reason=2)
        self.mcu.reason, self.thr.reason = 4, 2
        self.endstop.error = "WEIGHT sensor error"

        with self.assertLogs(level="INFO") as logs, \
                self.assertRaisesRegex(RuntimeError, "^WEIGHT sensor error$"):
            self.endstop.home_wait(3.)

        message = self.messages[0]
        self.assertIn("The sync timed out on mcu (50 ms limit).", message)
        self.assertIn("THR sent them up to 20 ms apart and Klipper read them up to 52 ms apart", message)
        self.assertIn("mcu sent them up to 15 ms apart and Klipper read them up to 15 ms apart", message)
        detail = "\n".join(logs.output)
        self.assertIn("THR (5 reports, result 2)", detail)
        self.assertIn("reason=4", detail)

    def timed_boards(self) -> None:
        """Give both boards a clock that reads host time and a link with
        stats, as Klipper's MCU has."""
        for trsync in (self.thr, self.mcu):
            mcu = trsync.mcu
            freq = mcu.freq
            mcu._clocksync = types.SimpleNamespace(
                estimate_clock_systime=lambda clock, freq=freq: clock / freq,
                clock32_to_clock64=lambda clock: clock)
            mcu.print_time_to_clock = lambda print_time, freq=freq: int(print_time * freq)
            mcu.retransmits = 9
            mcu._serial = types.SimpleNamespace(
                stats=lambda eventtime, mcu=mcu: "bytes_retransmit=%d bytes_invalid=0" % mcu.retransmits)

    def run_sync(self, mcu_delays, thr_result=1):
        """One sync from host time 5 s: THR reports every 15 ms and Klipper
        reads each 2 ms later; the mainboard reports 5 ms after THR, each
        read after its delay in mcu_delays."""
        for trsync in (self.thr, self.mcu):
            trsync.start(5., 0., None, 0.050)
        events = []
        for i in range(len(mcu_delays)):
            events.append((5.002 + i * .015, self.thr, 5. + i * .015))
            events.append((5.005 + i * .015 + mcu_delays[i], self.mcu, 5.005 + i * .015))
        for receive_time, trsync, sent in sorted(events, key=lambda e: e[0]):
            self.report(trsync, receive_time, int(sent * trsync.mcu.freq))
        end = max(e[0] for e in events) + .001
        if thr_result == 4:
            self.report(self.thr, end, int(end * 72000000), can_trigger=0, reason=4)
        self.thr.reason, self.mcu.reason = thr_result, 2

    def test_failed_sync_shows_how_late_the_renewing_reports_came(self) -> None:
        # The mainboard's fourth report reaches Klipper 45 ms after it was
        # sent, 10 ms after THR's deadline, which only the mainboard's
        # reports renew; the mainboard retransmits twice meanwhile.
        self.timed_boards()
        self.thr.mcu.retransmits = 9
        self.run_sync([.002, .002, .002, .045], thr_result=4)
        self.mcu.mcu.retransmits = 11
        self.endstop.error = "WEIGHT sensor error"

        with self.assertLogs(level="INFO") as logs, \
                self.assertRaisesRegex(RuntimeError, "^WEIGHT sensor error$"):
            self.endstop.home_wait(3.)

        message = self.messages[0]
        self.assertIn("as little as -10.0 ms on THR (from mcu's reports)", message)
        self.assertIn("45.0 ms (mcu)", message)
        self.assertIn("mcu: 2 retransmit", message)
        detail = "\n".join(logs.output)
        self.assertIn("THR spare -10.0 ms from mcu", detail)

    def test_passing_syncs_are_logged_once_homing_pauses(self) -> None:
        self.timed_boards()
        for _ in range(3):
            self.run_sync([.002, .002, .002, .002])
            self.endstop.home_wait(3.)
        self.assertIsNotNone(self.health.sync_summary)
        health = self.health
        health._waketime = health._next_cleanup = health._next_report = 1e9
        last = health.sync_summary["last"]

        with self.assertNoLogs(level="INFO"):
            health._sample(last + 1.)
        with self.assertLogs(level="INFO") as logs:
            health._sample(last + klipper_health.SYNC_SUMMARY_IDLE)

        self.assertEqual(len(logs.output), 1)
        self.assertIn("3 endstop syncs", logs.output[0])
        self.assertIn("THR spare 28.0 ms from mcu", logs.output[0])
        self.assertIn("mcu spare 33.0 ms from THR", logs.output[0])
        self.assertEqual(self.messages, [])
        self.assertIsNone(health.sync_summary)

    def test_other_probe_errors_are_not_reported(self) -> None:
        self.endstop.error = "Probe triggered prior to movement"

        with self.assertRaises(RuntimeError):
            self.endstop.home_wait(3.)

        self.assertEqual(self.messages, [])


class LateCommandTest(unittest.TestCase):
    """Commands sent with their MCU clock already past, which QIDI's
    mainboard reports only as "Timer too close"."""

    FREQ = 168000000

    def setUp(self) -> None:
        test = self
        self.now = [100.]
        self.sent = []

        class CommandWrapper:
            def __init__(self, msgformat):
                self.msgformat = msgformat

            def send(self, data=(), minclock=0, reqclock=0):
                test.sent.append((self.msgformat.split()[0], list(data), minclock))

        class MCU:
            """The shape of Klipper's MCU."""

            def __init__(self):
                reactor = types.SimpleNamespace(monotonic=lambda: test.now[0])
                self._clocksync = types.SimpleNamespace(
                    get_clock=lambda eventtime: int(eventtime * test.FREQ))
                self.get_printer = lambda: types.SimpleNamespace(get_reactor=lambda: reactor)

            def get_name(self):
                return "mcu"

            def seconds_to_clock(self, time):
                return int(time * test.FREQ)

            def lookup_command(self, msgformat, cq=None):
                return CommandWrapper(msgformat)

            def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
                return CommandWrapper(msgformat)

        self.assertTrue(klipper_health._watch_late_commands(MCU))
        self.assertTrue(klipper_health._watch_late_commands(MCU))
        self.mcu = MCU()
        health = object.__new__(klipper_health.KlipperHealth)
        health.reactor = types.SimpleNamespace(monotonic=lambda: test.now[0])
        health.late_commands = {}
        klipper_health._current[0] = health
        self.addCleanup(klipper_health._current.__setitem__, 0, None)
        self.pin = self.mcu.lookup_command("queue_digital_out oid=%c clock=%u on_ticks=%u")

    def clock(self, seconds):
        return int(seconds * self.FREQ)

    def set_enable(self, clock, minclock=0):
        # A caller whose name the report should show.
        self.pin.send([3, clock, 1], minclock=minclock, reqclock=clock)

    def test_late_commands_name_the_command_and_caller(self) -> None:
        cases = (
            (self.clock(99.862), 0, "queue_digital_out on 'mcu' 138.0 ms late when sent"),
            # Past only in the MCU's 32-bit clock, as a truncated clock is.
            (self.clock(99.97) & 0xffffffff, 0, "30.0 ms late"),
            # Ahead of the MCU, but held behind the pin's change 40 ms later.
            (self.clock(100.02), self.clock(100.06), "40.0 ms late"),
            (self.clock(100.003), 0, "only 3.0 ms ahead"),
            # So far ahead that the MCU's 32-bit clock reads it as past.
            (self.clock(113.5), 0, "MCU command too far ahead: queue_digital_out on 'mcu' "
                                   "13500.0 ms ahead, beyond the 12782.6 ms its clock reaches"),
        )
        for clock, minclock, expected in cases:
            with self.subTest(expected=expected):
                klipper_health._current[0].late_commands.clear()
                with self.assertLogs(level="WARNING") as logs:
                    self.set_enable(clock, minclock)
                self.assertIn(expected, logs.output[0])
                self.assertIn("test_klipper_health.py", logs.output[0])
                self.assertIn(" set_enable < ", logs.output[0])
                self.assertEqual(self.sent[-1], ("queue_digital_out", [3, clock, 1], minclock))

    def test_commands_on_time_or_without_a_clock_are_not_reported(self) -> None:
        trsync = self.mcu.lookup_command(
            "trsync_start oid=%c report_clock=%u report_ticks=%u expire_reason=%c")
        stop = self.mcu.lookup_command(
            "endstop_home oid=%c clock=%u sample_ticks=%u sample_count=%c rest_ticks=%u "
            "pin_value=%c trsync_oid=%c trigger_reason=%c")
        plain = self.mcu.lookup_command("set_digital_out pin=%u value=%c")

        with self.assertNoLogs(level="WARNING"):
            self.set_enable(self.clock(100.02), self.clock(100.))
            # The pin's last change 14 s back, more than the MCU's 32-bit
            # clock spans half of.
            self.set_enable(self.clock(100.3), self.clock(86.))
            trsync.send([1, self.clock(100.05), 1000, 4])
            stop.send([1, 0, 0, 0, 0, 0, 0, 0])
            plain.send([5, 1])

        self.assertEqual(len(self.sent), 5)

    def test_reports_are_rate_limited_and_count_the_rest(self) -> None:
        with self.assertLogs(level="WARNING") as logs:
            for step in range(5):
                self.now[0] = 100. + step
                self.set_enable(self.clock(self.now[0] - .1))
            self.now[0] = 110.5
            self.set_enable(self.clock(self.now[0] - .1))

        self.assertEqual(len(logs.output), 2)
        self.assertIn("(4 more since the last report)", logs.output[1])
        self.assertEqual(len(self.sent), 6)


class CommandStallTest(unittest.TestCase):
    """A board that keeps sending its own reports but stops taking Klipper's
    commands, as the Max 4 THR did while probing in issue #412."""

    def setUp(self) -> None:
        test = self
        self.counters = {"send_seq": 100, "receive_seq": 100,
                         "bytes_read": 5000, "bytes_retransmit": 9}
        self.now = [1000.]

        class Serial:
            def stats(self, eventtime):
                return " ".join("%s=%d" % item for item in test.counters.items()) \
                    + " srtt=0.001 rto=0.025"

        class MCU:
            def __init__(self, name, serial):
                self.name = name
                self._serial = serial

            def get_name(self):
                return self.name

            def is_fileoutput(self):
                return False

        mcus = [("mcu", MCU("mcu", None)), ("mcu THR", MCU("THR", Serial()))]
        self.handlers = {}
        health = object.__new__(klipper_health.KlipperHealth)
        health.printer = types.SimpleNamespace(
            lookup_objects=lambda module=None: mcus if module == "mcu" else [])
        health.reactor = Reactor()
        health.reactor.monotonic = lambda: test.now[0]
        health.samples = collections.deque(maxlen=klipper_health.HISTORY)
        health.sync_summary = None
        health.removed = 0
        self.messages = []
        health.gcode = types.SimpleNamespace(respond_info=self.messages.append)
        health._ready()
        self.health = health

    def tick(self, seconds=1., sent=0, acked=0, read=40, resent=0):
        self.now[0] += seconds
        self.counters["send_seq"] += sent
        self.counters["receive_seq"] += acked
        self.counters["bytes_read"] += read
        self.counters["bytes_retransmit"] += resent
        self.health._sample(self.now[0])

    def test_boards_without_a_serial_link_are_not_watched(self) -> None:
        self.assertEqual([stall.name for stall in self.health.command_stalls], ["THR"])

    def test_commands_answered_in_time_are_not_reported(self) -> None:
        with self.assertNoLogs(level="WARNING"):
            for _ in range(10):
                # Commands still in flight at each reading, acknowledged by
                # the next one.
                self.tick(sent=8, acked=7)
                self.tick(sent=3, acked=4)
            # Nothing sent for a while.
            for _ in range(5):
                self.tick()
        self.assertEqual(self.messages, [])

    def test_a_stall_is_reported_when_it_starts_and_ends(self) -> None:
        self.tick(sent=5, acked=5)
        with self.assertLogs(level="WARNING") as logs:
            # 12 commands go unacknowledged while the board sends reports.
            self.tick(sent=12)
            for _ in range(40):
                self.tick(sent=1, resent=133)
            self.tick(acked=53, resent=55)

        self.assertEqual(len(self.messages), 2)
        self.assertEqual(
            self.messages[0],
            "THR has taken no commands from Klipper for 3 s, though it still "
            "sends its own reports. Commands to it, heater changes included, "
            "wait until it takes them again.")
        self.assertRegex(
            self.messages[1],
            r"^THR took no commands from Klipper for about 42 s, from "
            r"\d\d:\d\d:\d\d; Klipper resent 5375 bytes to it meanwhile\. ")
        self.assertEqual(len(logs.output), 2)
        self.assertIn("vo_klipper_health: THR took no commands", logs.output[1])

    def test_a_board_that_sends_nothing_either_says_so(self) -> None:
        self.tick(sent=2)
        self.tick(read=0)
        self.tick(read=0)
        self.tick(read=0)
        self.assertIn("for 3 s and has sent nothing.", self.messages[0])

    def test_shutdown_during_a_stall_names_it(self) -> None:
        self.tick(sent=4, acked=4)
        for _ in range(29):
            self.tick(sent=1, resent=133)
        self.now[0] += 0.4
        self.messages.clear()

        with self.assertLogs(level="WARNING"):
            self.health._shutdown()

        self.assertEqual(len(self.messages), 1)
        self.assertRegex(
            self.messages[0],
            r"^THR had taken no commands from Klipper for 29 s, from "
            r"\d\d:\d\d:\d\d, when Klipper shut down; Klipper resent 3857 bytes")
        # The board taking commands again after the shutdown is reported too.
        self.tick(acked=29)
        self.assertIn("THR took no commands from Klipper for about 30 s", self.messages[1])

    def test_shutdown_without_a_stall_says_nothing(self) -> None:
        self.tick(sent=4, acked=3)
        self.tick(sent=1)
        self.health._shutdown()
        self.assertEqual(self.messages, [])


if __name__ == "__main__":
    unittest.main()


def _check_fd_activity():
    """The reactor's wait, as the main thread sits in it while the loop is idle."""
    return sys._getframe()


def render_macro():
    """A stand-in for whatever holds the main loop."""
    return sys._getframe()


class LoopReactor:
    def __init__(self, last):
        self._recent_eventtime = last

    def monotonic(self):
        return 0.


class LoopBlockWatcherTest(unittest.TestCase):
    """A field Max 4's X/Y motors slipped right after Klipper's main loop was held for 0.71 s by the G-code reader,
    which let the motion queue run dry (issue #454; 26.11.29.1, 2026-11-30). Klipper's "Reactor busy" line named only
    the callback, so the main thread's stack is sampled during a block and logged with it."""

    def watcher(self, last=10.):
        self.reactor = LoopReactor(last)
        self.frame = render_macro()
        self.logged = []
        return klipper_health.LoopBlockWatcher(
            self.reactor, 1, frames=lambda: {1: self.frame}, log=self.logged.append)

    def run_block(self, watcher, start, end, step=0.02, frame=None):
        now = start
        while now < end - 1e-9:
            if frame is not None:
                self.frame = frame
            watcher.check(now)
            now += step

    def test_a_long_block_is_logged_with_the_stack_it_spent_its_time_in(self) -> None:
        watcher = self.watcher()
        self.run_block(watcher, 10.02, 10.72)
        self.assertEqual(self.logged, [])
        self.reactor._recent_eventtime = 10.72
        watcher.check(10.73)
        self.assertEqual(len(self.logged), 1)
        message = self.logged[0]
        self.assertIn("blocked for 0.72 s", message)
        self.assertIn("100% in test_klipper_health.py:", message)
        self.assertIn(" render_macro < ", message)

    def test_short_blocks_and_idle_waits_are_not_logged(self) -> None:
        watcher = self.watcher()
        self.run_block(watcher, 10.02, 10.3)
        self.reactor._recent_eventtime = 10.3
        watcher.check(10.31)
        # A sleep of up to a second between timers, with the loop's last pass still at its start.
        self.run_block(watcher, 10.32, 11.3, frame=_check_fd_activity())
        self.reactor._recent_eventtime = 11.3
        watcher.check(11.31)
        self.assertEqual(self.logged, [])

    def test_a_block_that_ends_in_a_sleep_ends_at_its_last_busy_sample(self) -> None:
        watcher = self.watcher()
        self.run_block(watcher, 10.02, 10.5)
        self.run_block(watcher, 10.5, 11.2, frame=_check_fd_activity())
        self.reactor._recent_eventtime = 11.2
        watcher.check(11.21)
        self.assertEqual(len(self.logged), 1)
        self.assertIn("blocked for at least 0.48 s", self.logged[0])

    def test_reports_are_rate_limited_and_count_the_rest(self) -> None:
        watcher = self.watcher()
        for start in (10., 12., 14., 30.):
            self.reactor._recent_eventtime = start
            self.frame = render_macro()
            self.run_block(watcher, start + 0.02, start + 0.62)
            self.reactor._recent_eventtime = start + 0.62
            watcher.check(start + 0.63)
        self.assertEqual(len(self.logged), 2)
        self.assertIn("(2 more since the last report)", self.logged[1])

    def test_a_klipper_that_does_not_note_its_loop_passes_is_not_watched(self) -> None:
        self.assertFalse(klipper_health.LoopBlockWatcher.supported(Reactor()))
        self.assertTrue(klipper_health.LoopBlockWatcher.supported(LoopReactor(1.)))
