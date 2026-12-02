from __future__ import annotations

import random
import re
import shlex
import types
import unittest

from installer.tests.klipper_fakes import CommandError, load_extra


class SerialError(Exception):
    pass


class GCodeCommand:
    """Klipper's gcode.GCodeCommand, as far as the G-code fixes use it."""

    def __init__(self, gcode, command, commandline, params, need_ack):
        self._command, self._commandline, self._params, self._need_ack = command, commandline, params, need_ack
        self.acked = False

    def get_commandline(self):
        return self._commandline

    def get_command_parameters(self):
        return self._params

    def ack(self, msg=None):
        if self._need_ack:
            self.acked = True


def _load():
    """Import vo_klipper_fixes with stand-ins for the Klipper modules it
    patches; the tests attach the classes they need."""
    modules = {name: types.ModuleType(name)
               for name in ("mcu", "reactor", "serialhdl", "toolhead", "webhooks", "gcode")}
    modules["gcode"].GCodeCommand = GCodeCommand
    kinematics = modules["kinematics"] = types.ModuleType("kinematics")
    kinematics.__path__ = []
    kinematics.extruder = modules["kinematics.extruder"] = types.ModuleType("kinematics.extruder")
    modules["serialhdl"].error = SerialError
    modules["webhooks"].DEEP_COMPARISON_MODULES = ["multi_color_controller"]
    modules["webhooks"].SUBSCRIPTION_REFRESH_TIME = 1.
    package = modules["extras"] = types.ModuleType("extras")
    package.__path__ = []
    for name in ("fan", "gcode_move", "heaters", "output_pin", "probe", "stepper_enable", "tmc"):
        module = modules["extras." + name] = types.ModuleType("extras." + name)
        setattr(package, name, module)
    modules["extras.heaters"].MAX_HEAT_TIME = 5.
    modules["extras.stepper_enable"].ENABLE_DELAY_TIME = .3
    modules["extras.probe"].calc_probe_z_average = (
        lambda positions, method: [sum(p[i] for p in positions) / len(positions) for i in range(3)])
    return load_extra("klipper_fixes", "extras.vo_klipper_fixes", stand_ins=modules)


klipper_fixes = _load()


class Completion:
    def __init__(self):
        self.result = "pending"

    def complete(self, result):
        self.result = result

    def wait(self):
        return None if self.result == "pending" else self.result


class GuardTest(unittest.TestCase):
    def test_only_the_expected_original_is_replaced(self) -> None:
        class Target:
            def method(self):
                return "original"

        def fixed(self):
            return "fixed"

        label = "MCU_trsync.start"
        saved = klipper_fixes.ORIGINALS[label]
        self.addCleanup(klipper_fixes.ORIGINALS.__setitem__, label, saved)

        self.assertFalse(klipper_fixes._replace(Target, "method", label, fixed))
        self.assertEqual(Target().method(), "original")

        klipper_fixes.ORIGINALS[label] = klipper_fixes.source_hash(Target.method)
        self.assertTrue(klipper_fixes._replace(Target, "method", label, fixed))
        self.assertTrue(klipper_fixes._replace(Target, "method", label, fixed))
        self.assertEqual(Target().method(), "fixed")

    def test_homing_fix_is_found_under_the_health_wrapper_after_a_restart(self) -> None:
        from installer.tests.klipper.test_klipper_health import klipper_health

        def trsync_class():
            class Trsync:
                def start(self, print_time, report_offset, trigger_completion, expire_timeout):
                    return "original"

                def _handle_trsync_state(self, params):
                    pass

                def stop(self):
                    pass
            return Trsync

        def fixed(self, print_time, report_offset, trigger_completion, expire_timeout):
            return "fixed"

        label = "MCU_trsync.start"
        saved = klipper_fixes.ORIGINALS[label]
        self.addCleanup(klipper_fixes.ORIGINALS.__setitem__, label, saved)
        klipper_fixes.ORIGINALS[label] = klipper_fixes.source_hash(trsync_class().start)

        # Klipper start: the fixes load before vo_klipper_health wraps the sync.
        Trsync = trsync_class()
        self.assertTrue(klipper_fixes._replace(Trsync, "start", label, fixed))
        self.assertTrue(klipper_health._wrap_trsync(Trsync))
        # In-process restart: both run again on the same classes.
        self.assertTrue(klipper_fixes._replace(Trsync, "start", label, fixed))
        self.assertTrue(klipper_health._wrap_trsync(Trsync))
        self.assertEqual(Trsync().start(0., 0., None, 1.), "fixed")

        # Loaded the other way round, the fix doesn't replace the health wrapper.
        Trsync = trsync_class()
        self.assertTrue(klipper_health._wrap_trsync(Trsync))
        wrapper = Trsync.start
        self.assertFalse(klipper_fixes._replace(Trsync, "start", label, fixed))
        self.assertIs(Trsync.start, wrapper)

class LostMcuTest(unittest.TestCase):
    class Serial:
        def __init__(self):
            self.last_notify_id = 0
            self.pending_notifications = {}
            self.serialqueue = object()
            self.reactor = types.SimpleNamespace(completion=Completion)
            self.ffi_lib = types.SimpleNamespace(serialqueue_send=lambda *args: None)

        def _error(self, msg):
            raise SerialError(msg)

    def test_waits_fail_once_communication_is_lost(self) -> None:
        serial = self.Serial()
        waiting = Completion()
        serial.pending_notifications[1] = waiting

        klipper_fixes._abort_wait_acks(serial)

        self.assertIsNone(waiting.result)
        with self.assertRaisesRegex(SerialError, "No communication with MCU"):
            klipper_fixes._raw_send_wait_ack(serial, b"", 0, 0, None)

    def test_wait_failure_is_a_command_error(self) -> None:
        serial = self.Serial()
        klipper_fixes._abort_wait_acks(serial)
        wrapper = types.SimpleNamespace(
            _cmd=types.SimpleNamespace(encode=lambda data: b""),
            _serial=types.SimpleNamespace(raw_send_wait_ack=lambda *args: klipper_fixes._raw_send_wait_ack(serial, *args)),
            _cmd_queue=None)
        saved = klipper_fixes._COMMAND_ERROR[0]
        klipper_fixes._COMMAND_ERROR[0] = CommandError
        self.addCleanup(klipper_fixes._COMMAND_ERROR.__setitem__, 0, saved)

        with self.assertRaisesRegex(CommandError, "No communication with MCU"):
            klipper_fixes._send_wait_ack(wrapper)


class HeaterTest(unittest.TestCase):
    class Heater:
        def __init__(self):
            self.target_temp = 200.
            self.is_shutdown = False
            self.next_pwm_time = 0.
            self.last_pwm_value = 0.
            self.pwm_delay = .1
            self.sent = []
            self.mcu_pwm = types.SimpleNamespace(
                set_pwm=lambda time, value: self.sent.append(value),
                get_mcu=lambda: types.SimpleNamespace(estimated_print_time=lambda eventtime: eventtime))

    def test_output_stops_when_the_main_loop_stops(self) -> None:
        heater = self.Heater()
        heater._vo_mainthread_time = 105.

        klipper_fixes._heater_set_pwm(heater, 100., 1.)
        klipper_fixes._heater_set_pwm(heater, 106., 1.)

        self.assertEqual(heater.sent, [1., 0.])

    def test_untracked_heater_keeps_qidi_behavior(self) -> None:
        heater = self.Heater()

        klipper_fixes._heater_set_pwm(heater, 1000., 1.)

        self.assertEqual(heater.sent, [1.])

    def test_temperature_reads_zero_only_after_seven_seconds(self) -> None:
        heater = self.Heater()
        class Lock:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False
        heater.lock = Lock()
        heater.smoothed_temp = 210.
        heater.last_temp_time = 100.

        self.assertEqual(klipper_fixes._heater_get_temp(heater, 106.)[0], 210.)
        self.assertEqual(klipper_fixes._heater_get_temp(heater, 107.5)[0], 0.)


class ProbeRetryTest(unittest.TestCase):
    """QIDI reset the retry count on a point's first retry, so a point whose
    samples never agreed was probed forever."""

    class Session:
        def __init__(self, readings, retries=3):
            self.multi_probe_pending = True
            self.readings = iter(readings)
            self.retries = retries
            self.results = []
            self.events = []
            self.mcu_probe = types.SimpleNamespace(home_zero=lambda: self.events.append("zero"))
            toolhead = types.SimpleNamespace(
                get_position=lambda: [10., 20., 5., 0.],
                manual_move=lambda pos, speed: self.events.append("lift"),
                wait_moves=lambda: None, dwell=lambda delay: None)
            self.printer = types.SimpleNamespace(lookup_object=lambda name: toolhead)

        def get_probe_params(self, gcmd):
            return {"probe_speed": 5., "lift_speed": 5., "samples": 2,
                    "sample_retract_dist": 3., "samples_tolerance": .02,
                    "samples_tolerance_retries": self.retries, "samples_result": "average"}

        def _probe(self, speed):
            return [10., 20., next(self.readings)]

    class Command:
        def __init__(self):
            self.messages = []

        def respond_info(self, msg):
            self.messages.append(msg)

        def error(self, msg):
            return CommandError(msg)

    def test_samples_that_never_agree_fail_at_the_limit(self) -> None:
        session = self.Session([0., .1] * 100)
        gcmd = self.Command()

        with self.assertRaisesRegex(CommandError, "Probe samples exceed samples_tolerance"):
            klipper_fixes._run_probe(session, gcmd)

        self.assertEqual(len(gcmd.messages), 3)
        # Each retry re-zeroes the load cell with the nozzle off the bed.
        self.assertEqual(session.events, ["lift", "lift", "zero"] * 3 + ["lift"])

    def test_samples_that_agree_after_a_retry_carry_on(self) -> None:
        session = self.Session([0., .1, .05, .06])

        klipper_fixes._run_probe(session, self.Command())

        self.assertAlmostEqual(session.results[0][2], .055)
        self.assertEqual(session.events.count("zero"), 1)


class StepperEnableTest(unittest.TestCase):
    """QIDI enables a stepper 0.3 s before its first step, which must still
    be ahead of the MCU when the enable is sent."""

    FREQ = 1000000

    class Pin:
        """Klipper's MCU_digital_out as stepper_enable uses it."""

        def __init__(self, mcu):
            self.mcu = mcu
            self._last_clock = 0
            self.sent = []

        def get_mcu(self):
            return self.mcu

        def set_digital(self, print_time, value):
            self._last_clock = int(print_time * StepperEnableTest.FREQ)
            self.sent.append((print_time, value))

    class EnablePin:
        """QIDI's StepperEnablePin: a pin shared by several steppers, or none."""

        def __init__(self, mcu_enable, enable_count=0):
            self.mcu_enable = mcu_enable
            self.enable_count = enable_count

        def set_enable(self, print_time):
            if not self.enable_count:
                self.mcu_enable.set_digital(print_time, 1)
            self.enable_count += 1

        def set_disable(self, print_time):
            self.enable_count -= 1
            if not self.enable_count:
                self.mcu_enable.set_digital(print_time, 0)

    def setUp(self) -> None:
        now = self.now = [10.]
        reactor = types.SimpleNamespace(monotonic=lambda: now[0])
        self.mcu = types.SimpleNamespace(
            get_printer=lambda: types.SimpleNamespace(get_reactor=lambda: reactor),
            estimated_print_time=lambda eventtime: eventtime,
            clock_to_print_time=lambda clock: clock / self.FREQ)

    def tracking(self, enable):
        stepper = types.SimpleNamespace(get_mcu=lambda: self.mcu, get_name=lambda: "stepper_y")
        callbacks = []
        tracking = types.SimpleNamespace(stepper=stepper, enable=enable, is_enabled=False,
                                         callbacks=[lambda time, on: callbacks.append(time)])
        return tracking, callbacks

    def test_enable_is_never_scheduled_in_the_past(self) -> None:
        # (first step, pin's previous change, expected enable), with the MCU at 10 s.
        cases = (
            (11., None, .7),             # 0.3 s early is still ahead: QIDI's time
            (10.16, None, .02),          # first homing move after a disable: 20 ms ahead
            (10.3, 10.1, .12),           # after the disable still pending on the pin
            (10.01, None, .01),          # never after the step itself
        )
        for print_time, last_change, expected in cases:
            with self.subTest(print_time=print_time, last_change=last_change):
                pin = self.Pin(self.mcu)
                if last_change is not None:
                    pin.set_digital(last_change, 0)
                tracking, callbacks = self.tracking(self.EnablePin(pin))

                with self.assertLogs(level="INFO") as logs:
                    klipper_fixes._motor_enable(tracking, print_time)

                self.assertAlmostEqual(pin.sent[-1][0], 10. + expected)
                self.assertEqual(pin.sent[-1][1], 1)
                self.assertAlmostEqual(callbacks[0], pin.sent[-1][0])
                self.assertTrue(tracking.is_enabled)
                self.assertIn("ENABLE delay: stepper=stepper_y enable=%.6f move=%.6f"
                              % (10. + expected, print_time), logs.output[0])

    def test_steppers_without_their_own_pin_still_enable(self) -> None:
        # No enable pin, and a shared pin another stepper already enabled.
        pin = self.Pin(self.mcu)
        for enable in (self.EnablePin(None, 9999), self.EnablePin(pin, 1)):
            with self.subTest(enable=enable):
                tracking, callbacks = self.tracking(enable)

                with self.assertLogs(level="INFO"):
                    klipper_fixes._motor_enable(tracking, 10.16)

                self.assertAlmostEqual(callbacks[0], 10.02)
                self.assertTrue(tracking.is_enabled)
        self.assertEqual(pin.sent, [])


class PinRequestTest(unittest.TestCase):
    """M106, SET_FAN_SPEED and SET_PIN reach their MCU close enough to their
    time for its 32-bit clock, and never for a time already past."""

    class Reactor:
        NEVER = 9999999999999999.

        def __init__(self):
            self.now = 100.
            self.timers = []

        def monotonic(self):
            return self.now

        def register_timer(self, callback, waketime=NEVER):
            timer = types.SimpleNamespace(callback=callback, waketime=waketime)
            self.timers.append(timer)
            return timer

        def update_timer(self, timer, waketime):
            timer.waketime = waketime

        def run_until(self, systime):
            """Advance to systime, running timers as they fall due."""
            while True:
                due = [t for t in self.timers if t.waketime <= systime]
                if not due:
                    break
                timer = min(due, key=lambda t: t.waketime)
                self.now = max(self.now, timer.waketime)
                timer.waketime = timer.callback(self.now)
            self.now = systime

    def setUp(self) -> None:
        reactor = self.reactor = self.Reactor()
        self.lookahead = []
        self.flushes = []
        self.shutdown = False
        toolhead = types.SimpleNamespace(
            register_lookahead_callback=self.lookahead.append,
            note_mcu_movequeue_activity=lambda print_time: None)
        self.printer = types.SimpleNamespace(
            get_reactor=lambda: reactor, is_shutdown=lambda: self.shutdown,
            lookup_object=lambda name: toolhead)
        # The MCU's print time runs with the host clock.
        self.mcu = types.SimpleNamespace(
            estimated_print_time=lambda eventtime: eventtime,
            register_flush_callback=self.flushes.append)
        self.sent = []

    def fan(self):
        """QIDI's Fan as the queue uses it: set_speed spaces changes 0.1 s
        apart and ignores a speed the fan already has."""
        test = self
        fan = types.SimpleNamespace(printer=self.printer, last_fan_value=0., last_fan_time=0.,
                                    mcu_fan=types.SimpleNamespace(get_mcu=lambda: self.mcu))

        def set_speed(print_time, value):
            if value == fan.last_fan_value:
                return
            print_time = max(fan.last_fan_time + .1, print_time)
            test.sent.append((test.reactor.now, print_time, value))
            fan.last_fan_value, fan.last_fan_time = value, print_time
        fan.set_speed = set_speed
        return fan

    def plan(self, print_time):
        """Klipper flushes the lookahead: the requests that follow a move ending at print_time."""
        callbacks, self.lookahead[:] = list(self.lookahead), []
        for callback in callbacks:
            callback(print_time)

    def flush_steps(self, print_time):
        for callback in self.flushes:
            callback(print_time, int(print_time * 1000))

    def test_a_request_after_a_long_move_waits_until_it_is_close(self) -> None:
        fan = self.fan()
        klipper_fixes._fan_set_speed_from_command(fan, 1.)
        # QIDI's start G-code: the chamber fan follows a 10 s prime line,
        # whose steps QIDI's toolhead generates at once.
        self.plan(112.)
        self.flush_steps(112.)
        self.assertEqual(self.sent, [])

        self.reactor.run_until(115.)

        self.assertEqual(self.sent, [(112. - klipper_fixes.REQUEST_AHEAD, 112., 1.)])

    def test_requests_in_the_usual_buffer_go_out_with_their_moves(self) -> None:
        fan = self.fan()
        klipper_fixes._fan_set_speed_from_command(fan, 1.)
        klipper_fixes._fan_set_speed_from_command(fan, .5)
        self.plan(102.5)
        self.flush_steps(102.6)
        klipper_fixes._fan_set_speed_from_command(fan, .5)
        self.plan(102.8)
        self.flush_steps(102.9)

        # Requests for the same time collapse to the last; a repeat changes nothing.
        self.assertEqual(self.sent, [(100., 102.5, .5)])

    def test_a_request_already_due_goes_out_ahead_of_the_mcu(self) -> None:
        fan = self.fan()
        klipper_fixes._fan_set_speed_from_command(fan, 1.)
        self.plan(99.)
        self.reactor.run_until(100.)

        self.assertEqual(len(self.sent), 1)
        self.assertAlmostEqual(self.sent[0][1], 100. + klipper_fixes.PIN_MIN_TIME)

    def test_pending_requests_are_dropped_at_shutdown(self) -> None:
        fan = self.fan()
        klipper_fixes._fan_set_speed_from_command(fan, 1.)
        self.plan(110.)
        self.shutdown = True

        self.reactor.run_until(120.)

        self.assertEqual(self.sent, [])

    def test_set_pin_waits_too_and_resends_keep_their_time(self) -> None:
        pin = types.SimpleNamespace(printer=self.printer, last_value=0., last_print_time=0.,
                                    mcu_pin=types.SimpleNamespace(get_mcu=lambda: self.mcu))

        def qidi_set_pin(owner, print_time, value, is_resend=False):
            if value == owner.last_value and not is_resend:
                return
            print_time = max(print_time, owner.last_print_time + .1)
            self.sent.append((self.reactor.now, print_time, value))
            owner.last_value, owner.last_print_time = value, print_time
        self.addCleanup(klipper_fixes._SET_PIN.__setitem__, 0, klipper_fixes._SET_PIN[0])
        klipper_fixes._SET_PIN[0] = qidi_set_pin

        # SET_PIN's lookahead callback, after a 10 s move.
        klipper_fixes._pin_set_pin(pin, 110., 1.)
        self.assertEqual(self.sent, [])
        self.reactor.run_until(111.)
        klipper_fixes._pin_set_pin(pin, 111.1, 1., True)

        self.assertEqual(self.sent, [(110. - klipper_fixes.REQUEST_AHEAD, 110., 1.),
                                     (111., 111.1, 1.)])


class TimerTest(unittest.TestCase):
    def test_running_timer_is_not_rescheduled(self) -> None:
        reactor = types.SimpleNamespace(_next_timer=50.)
        timer = types.SimpleNamespace(waketime=10., timer_is_running=True)

        klipper_fixes._update_timer(reactor, timer, 0.)
        self.assertEqual(timer.waketime, 10.)

        timer.timer_is_running = False
        klipper_fixes._update_timer(reactor, timer, 0.)
        self.assertEqual((timer.waketime, reactor._next_timer), (0., 0.))

    def test_scan_runs_due_timers_and_finds_the_next_wake(self) -> None:
        never = 1e99
        reactor = types.SimpleNamespace(NEVER=never, _next_timer=0., _g_dispatch=None)
        later = types.SimpleNamespace(waketime=20.)
        idle = types.SimpleNamespace(waketime=never)

        def run_due(eventtime):
            klipper_fixes._update_timer(reactor, idle, 15.)
            return 30.
        due = types.SimpleNamespace(waketime=5., callback=run_due)
        reactor._timers = [due, later, idle]

        klipper_fixes._check_timers(reactor, 10., False)

        self.assertEqual((due.waketime, idle.waketime, reactor._next_timer), (30., 15., 15.))


class TimeSliceTest(unittest.TestCase):
    """Streamed moves let due timers run every 20 ms; homing doesn't."""

    def setUp(self) -> None:
        class Reactor:
            NOW = 0.

            def __init__(self):
                self.clock = 100.
                self.pauses = []

            def monotonic(self):
                return self.clock

            def pause(self, waketime):
                self.pauses.append(self.clock)
                return self.clock

        class ToolHead:
            def __init__(self, reactor):
                self.reactor = reactor
                self.special_queuing_state = ""
                self.can_pause = True
                self.max_velocity = 565.
                self.kin = types.SimpleNamespace(max_z_velocity=10.)
                self.commanded_pos = [0., 0., 3., 0.]
                self.moves = []

            def _do_actual_move(self, newpos, speed):
                self.moves.append(list(newpos))
                self.commanded_pos[:] = newpos
                self.reactor.clock += .008

        def check_timers(self, eventtime, busy):
            pass
        setattr(check_timers, klipper_fixes.MARKER, True)
        saved = (getattr(klipper_fixes.toolhead, "ToolHead", None),
                 getattr(klipper_fixes.reactor, "SelectReactor", None),
                 klipper_fixes.ORIGINALS["ToolHead._do_actual_move"])
        def restore():
            klipper_fixes.toolhead.ToolHead, klipper_fixes.reactor.SelectReactor = saved[:2]
            klipper_fixes.ORIGINALS["ToolHead._do_actual_move"] = saved[2]
        self.addCleanup(restore)
        klipper_fixes.toolhead.ToolHead = ToolHead
        klipper_fixes.reactor.SelectReactor = type("SelectReactor", (), {"_check_timers": check_timers})
        klipper_fixes.ORIGINALS["ToolHead._do_actual_move"] = klipper_fixes.source_hash(
            ToolHead._do_actual_move)
        self.assertTrue(klipper_fixes._fix_move_slices())
        self.reactor = Reactor()
        saved_clock = klipper_fixes._clock
        self.addCleanup(setattr, klipper_fixes, "_clock", saved_clock)
        klipper_fixes._clock = self.reactor.monotonic
        # The timer scan starts a pass now.
        klipper_fixes._slice_start[0] = self.reactor.clock
        self.toolhead = ToolHead(self.reactor)

    def test_moves_yield_once_the_loop_has_worked_a_slice(self) -> None:
        for i in range(6):
            self.toolhead._do_actual_move([i, 0., 0., 0.], 100.)

        self.assertEqual(len(self.toolhead.moves), 6)
        # 8 ms a move: yields after the 3rd move (24 ms) and the 6th.
        self.assertEqual([round(t - 100., 3) for t in self.reactor.pauses], [.024, .048])

    def test_homing_moves_keep_their_timing(self) -> None:
        self.toolhead.special_queuing_state = "Drip"
        for i in range(6):
            self.toolhead._do_actual_move([i, 0., 0., 0.], 5.)
        self.toolhead._do_actual_move([5., 0., 200., 0.], 10.)

        self.assertEqual(self.reactor.pauses, [])
        self.assertEqual(len(self.toolhead.moves), 7)

    def test_long_travel_is_queued_in_short_pieces_along_the_same_line(self) -> None:
        # The end G-code's bed drop: G1 Z181 F600 from Z3, capped at 10 mm/s.
        self.toolhead._do_actual_move([0., 0., 181., 0.], 100.)

        moves = self.toolhead.moves
        self.assertEqual(len(moves), 36)
        self.assertEqual(moves[-1], [0., 0., 181., 0.])
        steps = [b[2] - a[2] for a, b in zip([[0., 0., 3., 0.]] + moves, moves)]
        self.assertTrue(all(abs(step - 178. / 36) < 1e-9 for step in steps))
        self.assertTrue(all(m[0] == 0. and m[1] == 0. and m[3] == 0. for m in moves))
        self.assertTrue(self.reactor.pauses)

    def test_extruding_and_short_moves_are_queued_whole(self) -> None:
        self.toolhead._do_actual_move([300., 0., 3., 50.], 5.)
        self.toolhead._do_actual_move([300., 200., 3., 50.], 500.)

        self.assertEqual(self.toolhead.moves, [[300., 0., 3., 50.], [300., 200., 3., 50.]])


class StatusEncodingTest(unittest.TestCase):
    """Updates msgspec can't encode still reach Moonraker instead of
    shutting Klipper down."""

    def test_updates_msgspec_rejects_go_out_as_json(self) -> None:
        def reject(data):
            raise TypeError("dict keys must be strings")
        saved = klipper_fixes._msgspec_encode
        self.addCleanup(setattr, klipper_fixes, "_msgspec_encode", saved)
        klipper_fixes._msgspec_encode = reject
        connection = types.SimpleNamespace(send_buffer=b"", is_blocking=True)

        klipper_fixes._client_send(connection, {None: 1, "temperature": 21.5})

        self.assertEqual(connection.send_buffer, b'{"null":1,"temperature":21.5}\x03')


class StatusUpdateTest(unittest.TestCase):
    """Moonraker's once-a-second update carries only what changed."""

    class Helper:
        def __init__(self, objects):
            self.printer = types.SimpleNamespace(lookup_object=lambda name, default=None: objects.get(name, default))
            self.clients = {}
            self.pending_queries = []
            self.last_query = {}

        def _get_diff_recursive(self, now, last):
            # QIDI's nested comparison for multi_color_controller.
            if not isinstance(now, dict) or not isinstance(last, dict):
                return now if now != last else None
            diff = {}
            for k, v in now.items():
                if k not in last:
                    diff[k] = v
                else:
                    res = self._get_diff_recursive(v, last[k])
                    if res is not None:
                        diff[k] = res
            return diff if diff else None

    def test_updates_carry_only_changes(self) -> None:
        macro = {"run": False}
        state = {"sensor": {"temperature": 20.}, "box": {"slot0": "PLA", "temp": 28.7}}
        objects = {
            "gcode_macro M": types.SimpleNamespace(get_status=lambda e: macro),
            "temperature_sensor s": types.SimpleNamespace(get_status=lambda e: dict(state["sensor"])),
            "multi_color_controller": types.SimpleNamespace(
                get_status=lambda e: {"box": dict(state["box"]), "task": {}}),
        }
        helper = self.Helper(objects)
        sent = []
        class Connection:
            def is_closed(self):
                return False
        conn = Connection()
        helper.clients[conn] = (conn, {name: None for name in objects}, sent.append, {})

        klipper_fixes._do_query(helper, 1.)
        klipper_fixes._do_query(helper, 2.)
        state["sensor"]["temperature"] = 21.
        state["box"]["temp"] = 28.8
        klipper_fixes._do_query(helper, 3.)

        updates = [message["params"]["status"] for message in sent]
        self.assertEqual(updates, [
            {"gcode_macro M": {"run": False}, "temperature_sensor s": {"temperature": 20.},
             "multi_color_controller": {"box": {"slot0": "PLA", "temp": 28.7}, "task": {}}},
            {"temperature_sensor s": {"temperature": 21.},
             "multi_color_controller": {"box": {"temp": 28.8}}},
        ])

    def test_box_temperature_wobble_does_not_resend_the_boxes(self) -> None:
        boxes = [{"aht20_temp": 26.33, "slots": ["PLA"]}, {"aht20_temp": 0, "slots": []}]
        objects = {"box_extras": types.SimpleNamespace(
            get_status=lambda e: {"boxes": [dict(box) for box in boxes]})}
        helper = self.Helper(objects)
        sent = []
        class Connection:
            def is_closed(self):
                return False
        conn = Connection()
        helper.clients[conn] = (conn, {"box_extras": None}, sent.append, {})

        def update(temp, slots=None):
            boxes[0]["aht20_temp"] = temp
            if slots is not None:
                boxes[0]["slots"] = slots
            klipper_fixes._do_query(helper, 1.)
            return sent[-1]["params"]["status"].get("box_extras") if sent else None

        first = update(26.33)
        wobbles = [update(t) for t in (26.35, 26.31, 26.40)]
        moved = update(26.43)
        slot_change = update(26.46, slots=["PETG"])

        self.assertEqual(first["boxes"][0]["aht20_temp"], 26.33)
        self.assertEqual(len(sent), 3)
        self.assertEqual(wobbles, [first] * 3)
        self.assertEqual(moved["boxes"][0]["aht20_temp"], 26.43)
        self.assertEqual(slot_change["boxes"][0], {"aht20_temp": 26.43, "slots": ["PETG"]})



# QIDI's GCodeDispatch.extended_r (gcode.py), which cuts the parameters at "#", "*", or ";".
EXTENDED_R = re.compile(
    r'^\s*(?:N[0-9]+\s*)?'
    r'(?P<cmd>[a-zA-Z_][a-zA-Z0-9_]+)(?:\s+|$)'
    r'(?P<args>[^#*;]*?)'
    r'\s*(?:[#*;].*)?$')


class Dispatch:
    """QIDI's GCodeDispatch, as far as the G-code fixes use it."""
    error = CommandError
    extended_r = EXTENDED_R
    args_r = re.compile('([A-Z_]+|[A-Z*/])')

    def __init__(self, ready=True):
        self.abort_epoch = 0
        self.is_printer_ready = ready
        self.gcode_handlers = {}
        self.handled = []
        self.errors = []

    def cmd_default(self, gcmd):
        self.handled.append(gcmd.get_commandline())

    def _respond_error(self, msg):
        self.errors.append(msg)


def qidi_extended_params(dispatch, line):
    """QIDI's _get_extended_params: the parameters shlex.split gives, or "error"."""
    m = EXTENDED_R.match(line)
    if m is None:
        return "error"
    args = m.group("args")
    try:
        return {k.upper(): v for k, v in (w.split("=", 1) for w in shlex.split(args))}
    except ValueError:
        return "error"


class CommandParameterTest(unittest.TestCase):
    """QIDI's Klipper split every extended command's parameters with shlex (about 16-20 us each on a Mac), and a
    command a Valve Oil wrapper passed on was split twice."""

    def parse(self, dispatch, line):
        gcmd = GCodeCommand(dispatch, "SET_X", line, {}, False)
        gcmd._vo_extended = False
        try:
            return dict(klipper_fixes._get_extended_params(dispatch, gcmd).get_command_parameters())
        except CommandError:
            return "error"

    def test_parameters_split_as_shlex_splits_them(self) -> None:
        dispatch = Dispatch()
        alphabet = list("Aa0=._ \t\r\n\"'\\#;*\xa0\x0b")
        rnd = random.Random(5)
        texts = ["".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 20))) for _ in range(100000)]
        texts += ["FAN=cooling_fan SPEED=0.5", "MACRO=X VARIABLE=v VALUE='\"PLA Basic\"'", "A=1\tB=2", "A"]
        for text in texts:
            line = "SET_X " + text
            self.assertEqual(self.parse(dispatch, line), qidi_extended_params(dispatch, line), repr(line))

    def test_a_command_passed_on_is_split_once(self) -> None:
        dispatch = Dispatch()
        gcmd = GCodeCommand(dispatch, "SET_X", "SET_X A=1", {}, False)
        gcmd._vo_extended = False
        klipper_fixes._get_extended_params(dispatch, gcmd)
        gcmd._params["A"] = "wrapper's"
        klipper_fixes._get_extended_params(dispatch, gcmd)
        self.assertEqual(gcmd._params, {"A": "wrapper's"})


class BlankLineTest(unittest.TestCase):
    """A macro's blank lines each went to cmd_default, which ignores them while the printer is ready."""

    def test_blank_lines_skip_cmd_default_only_while_ready_and_unacknowledged(self) -> None:
        ran = []
        dispatch = Dispatch()
        dispatch.gcode_handlers["G1"] = lambda gcmd: ran.append(gcmd.get_commandline())
        klipper_fixes._process_commands(dispatch, ["", "G1 X1", "  ", "\t", "G1 Y2"], need_ack=False)
        self.assertEqual(ran, ["G1 X1", "G1 Y2"])
        self.assertEqual(dispatch.handled, [])
        klipper_fixes._process_commands(dispatch, [""], need_ack=True)
        self.assertEqual(dispatch.handled, [""])
        dispatch = Dispatch(ready=False)
        klipper_fixes._process_commands(dispatch, [""], need_ack=False)
        self.assertEqual(dispatch.handled, [""])

    def test_an_abort_still_stops_the_script(self) -> None:
        dispatch = Dispatch()
        ran = []

        def abort(gcmd):
            ran.append(gcmd.get_commandline())
            dispatch.abort_epoch += 1
        dispatch.gcode_handlers["G1"] = abort
        klipper_fixes._process_commands(dispatch, ["G1 X1", "", "G1 X2"], need_ack=False)
        self.assertEqual(ran, ["G1 X1"])


class SpeedOnlyMoveTest(unittest.TestCase):
    """A G1 with only F went through every move transform to build a move of no length."""

    class Toolhead:
        e_enable = False

        def __init__(self):
            self.commanded_pos = [0., 0., 0., 0.]
            self.moves = []

        def move(self, newpos, speed):
            if list(newpos) != self.commanded_pos:
                self.moves.append((list(newpos), speed))
                self.commanded_pos[:] = newpos

    def gcode_move(self, exclude_object=None):
        toolhead = self.Toolhead()
        objects = {"toolhead": toolhead, "exclude_object": exclude_object}
        move = types.SimpleNamespace(
            last_position=[0., 0., 0., 0.], base_position=[0., 0., 0., 0.], absolute_coord=True,
            absolute_extrude=True, extrude_factor=1., speed=25., speed_factor=1. / 60., _vo_toolhead=None,
            _vo_exclude=None, _vo_sent=None,
            printer=types.SimpleNamespace(lookup_object=lambda name, default=None: objects.get(name) or default))
        calls = []

        def move_with_transform(newpos, speed):
            calls.append(list(newpos))
            toolhead.move(newpos, speed)
        move.move_with_transform = move_with_transform
        return move, toolhead, calls

    def g1(self, move, **params):
        klipper_fixes._cmd_G1(move, GCodeCommand(None, "G1", "G1", {k: str(v) for k, v in params.items()}, False))

    def test_a_speed_change_sets_the_speed_without_a_move(self) -> None:
        move, toolhead, calls = self.gcode_move()
        self.g1(move, X=10, F=6000)
        self.g1(move, F=3000)
        self.g1(move, F=1200)
        self.g1(move, X=20)
        self.assertEqual(len(calls), 2)
        self.assertEqual(toolhead.moves, [([10., 0., 0., 0.], 100.), ([20., 0., 0., 0.], 20.)])

    def test_it_moves_back_after_an_outside_move_or_a_position_change(self) -> None:
        move, toolhead, calls = self.gcode_move()
        self.g1(move, X=10, F=6000)
        toolhead.move([30., 0., 0., 0.], 50.)
        self.g1(move, F=3000)
        self.assertEqual(toolhead.commanded_pos, [10., 0., 0., 0.])
        move.last_position[3] = 5.
        self.g1(move, F=3000)
        self.assertEqual(toolhead.commanded_pos, [10., 0., 0., 5.])

    def test_a_move_the_extruder_accumulator_held_back_is_sent_after_it_turns_off(self) -> None:
        """QIDI's toolhead drops a whole move, XY included, whose extrusion is under e_d while SET_EXTRUDER_ENABLE is
        on; QIDI's virtual_sdcard turns it on and off around outer walls for fuzzy skin. The G1 F after it has to
        carry the toolhead to G-code's position, as it did."""
        move, toolhead, calls = self.gcode_move()
        moves = toolhead.move

        def accumulating(newpos, speed):
            if toolhead.e_enable and 0 < abs(newpos[3] - toolhead.commanded_pos[3]) < .01:
                return
            moves(newpos, speed)
        move.move_with_transform = lambda newpos, speed: calls.append(list(newpos)) or accumulating(newpos, speed)
        move.absolute_coord = False
        self.g1(move, X=10, Y=10, E=1, F=6000)
        toolhead.e_enable = True
        self.g1(move, X=2, E=.005)
        toolhead.e_enable = False
        self.g1(move, F=3000)
        self.assertEqual(toolhead.commanded_pos, [12., 10., 0., 1.005])

    def test_the_extruder_accumulator_still_sees_every_g1(self) -> None:
        move, toolhead, calls = self.gcode_move()
        toolhead.e_enable = True
        self.g1(move, X=10, F=6000)
        self.g1(move, F=3000)
        self.assertEqual(len(calls), 2)

    def test_once_a_part_is_cancelled_exclude_object_sees_every_g1(self) -> None:
        """exclude_object enters or leaves a cancelled part on whatever move comes next, a speed-only G1 included,
        and sets its retract compensation from that move; skipping it changed a following travel's path and E.
        Until a part is cancelled its transform isn't loaded."""
        exclude_object = types.SimpleNamespace(next_transform=None)
        move, toolhead, calls = self.gcode_move(exclude_object)
        self.g1(move, X=10, F=6000)
        self.g1(move, F=3000)
        self.assertEqual(len(calls), 1)
        exclude_object.next_transform = toolhead
        self.g1(move, F=1200)
        self.g1(move, F=1200)
        self.assertEqual(len(calls), 3)


    def test_a_speed_change_after_a_position_reset_moves(self) -> None:
        """reset_last_position asks the transforms for the position, and one may apply what it picked up then on the
        next move (z_thermal_adjust a temperature change); a G1 F after it has always gone through them."""
        move, toolhead, calls = self.gcode_move()
        self.g1(move, X=10, F=6000)
        move.last_position = list(move.last_position)
        self.g1(move, F=3000)
        self.g1(move, F=3000)
        self.assertEqual(len(calls), 2)

    def test_a_speed_change_once_the_accumulator_is_on_goes_through(self) -> None:
        """QIDI's virtual_sdcard turns SET_EXTRUDER_ENABLE on before outer walls; the accumulator resets on every G1,
        so a G1 F after a sent move has to reach it once it's on."""
        move, toolhead, calls = self.gcode_move()
        self.g1(move, X=10, F=6000)
        toolhead.e_enable = True
        self.g1(move, F=3000)
        self.assertEqual(len(calls), 2)

    def test_a_reset_while_the_move_waited_isnt_lost(self) -> None:
        """A move can wait for queue space, and a position reset can run meanwhile; the next G1 F has to go through
        the transforms after it."""
        move, toolhead, calls = self.gcode_move()
        moved = move.move_with_transform

        def waiting(newpos, speed):
            moved(newpos, speed)
            move.last_position = list(move.last_position)
        move.move_with_transform = waiting
        self.g1(move, X=10, F=6000)
        move.move_with_transform = moved
        self.g1(move, F=3000)
        self.assertEqual(len(calls), 2)

    def installed(self, wrap=None, loaded=True):
        """QIDI's gcode_move with G0 and G1 registered when a section before the fix loaded it, and the fix's
        result. Otherwise the toolhead loads gcode_move after every section, from the fixed class."""
        class GCodeMove:
            def cmd_G1(self, gcmd):
                return "qidi"

        label = "GCodeMove.cmd_G1"
        saved = klipper_fixes.ORIGINALS[label]
        self.addCleanup(klipper_fixes.ORIGINALS.__setitem__, label, saved)
        klipper_fixes.ORIGINALS[label] = klipper_fixes.source_hash(GCodeMove.cmd_G1)
        module = klipper_fixes.gcode_move
        self.addCleanup(setattr, module, "GCodeMove", getattr(module, "GCodeMove", None))
        module.GCodeMove = GCodeMove
        move = GCodeMove()
        handlers = {"G1": move.cmd_G1, "G0": move.cmd_G1}
        if wrap == "other method":
            GCodeMove.cmd_G0_other = lambda self, gcmd: "other"
            handlers["G1"] = move.cmd_G0_other
        elif wrap:
            handlers[wrap] = lambda gcmd, inner=handlers[wrap]: inner(gcmd)

        def register_command(cmd, func, desc=None):
            return handlers.pop(cmd) if func is None else handlers.__setitem__(cmd, func)
        dispatch = types.SimpleNamespace(ready_gcode_handlers=handlers, gcode_help={},
                                         register_command=register_command)
        objects = {"gcode_move": move, "gcode": dispatch}
        if not loaded:
            del objects["gcode_move"]
            handlers.clear()
        printer = types.SimpleNamespace(lookup_object=lambda name, default=None: objects.get(name, default))
        applied = klipper_fixes._fix_speed_only_moves(printer)
        if not loaded:
            move = GCodeMove()
            handlers.update(G1=move.cmd_G1, G0=move.cmd_G1)
        return applied, handlers

    def test_qidis_g0_and_g1_go_to_the_fix(self) -> None:
        for loaded in (True, False):
            with self.subTest(gcode_move_loaded_before_the_fix=loaded):
                applied, handlers = self.installed(loaded=loaded)
                self.assertTrue(applied)
                for cmd in ("G0", "G1"):
                    self.assertIs(handlers[cmd].__func__, klipper_fixes._cmd_G1)

    def test_a_g1_another_module_took_isnt_counted_as_fixed(self) -> None:
        """A wrapper calls whatever it saved; the fix can't say it is in use."""
        applied, handlers = self.installed(wrap="other method")
        self.assertFalse(applied)
        with self.assertLogs(level="INFO") as logs:
            applied, handlers = self.installed(wrap="G1")
        self.assertFalse(applied)
        self.assertTrue(any("G1 isn't gcode_move's own" in line for line in logs.output))
        self.assertIs(handlers["G0"].__func__, klipper_fixes._cmd_G1)


class PressureAdvanceTest(unittest.TestCase):
    """Slicers send SET_PRESSURE_ADVANCE at every layer, each a klippy.log line and a console reply."""

    def test_only_changes_and_requests_are_written(self) -> None:
        applied, logged = [], []
        stepper = types.SimpleNamespace(name="extruder", pressure_advance=0., pressure_advance_smooth_time=.04)

        def set_pressure_advance(pa, smooth_time):
            applied.append((pa, smooth_time))
            stepper.pressure_advance, stepper.pressure_advance_smooth_time = pa, smooth_time
        stepper._set_pressure_advance = set_pressure_advance
        rollover = {}

        def set_rollover_info(name, info, log=True):
            rollover[name] = info
            if log:
                logged.append(info)
        stepper.printer = types.SimpleNamespace(set_rollover_info=set_rollover_info)
        replies, headers = [], []
        # The first is the config's value: a new klippy.log still has to start with it.
        for params in ({"ADVANCE": 0.}, {"ADVANCE": .034}, {"ADVANCE": .034}, {"SMOOTH_TIME": .04}, {},
                       {"ADVANCE": .03}):
            gcmd = types.SimpleNamespace(
                replies=[], get_command_parameters=lambda params=params: params,
                get_float=lambda name, default, minval=None, maxval=None, params=params: params.get(name, default))
            gcmd.respond_info = lambda msg, log=True, gcmd=gcmd: gcmd.replies.append(msg)
            klipper_fixes._cmd_SET_PRESSURE_ADVANCE(stepper, gcmd)
            replies.append(len(gcmd.replies))
            headers.append(rollover.get("extruder"))
        self.assertEqual(replies, [0, 1, 0, 0, 1, 1])
        self.assertEqual(len(applied), 6)
        self.assertEqual(len(logged), 3)
        self.assertEqual(headers[0], "extruder: pressure_advance: 0.000000\npressure_advance_smooth_time: 0.040000")
        self.assertEqual(headers[-1], "extruder: pressure_advance: 0.030000\npressure_advance_smooth_time: 0.040000")


if __name__ == "__main__":
    unittest.main()
