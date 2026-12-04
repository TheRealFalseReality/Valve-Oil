from __future__ import annotations

import ast
import types
import unittest

from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

spoolman = load_extra("spoolman")

FIRST, SECOND, THIRD = "1a2b3c4d", "5e6f7a8b", "9c0d1e2f"  # tag hashes, as vo_box_rfid names tags


class SaveVariables:
    def __init__(self, variables):
        self.allVariables = variables

    def cmd_SAVE_VARIABLE(self, gcmd):
        self.allVariables[gcmd.params["VARIABLE"]] = ast.literal_eval(gcmd.params["VALUE"])


class Webhooks:
    """Moonraker's spoolman_set_active_spool, once Moonraker connects with a [spoolman] section."""

    def __init__(self):
        self.connected, self.active, self.calls = True, None, 0

    def call_remote_method(self, method, **params):
        if not self.connected:
            raise CommandError("Remote method '%s' not registered" % (method,))
        self.active, self.calls = params["spool_id"], self.calls + 1


class Gcmd:
    error = CommandError

    def __init__(self, **params):
        self.params = dict((name, str(value)) for name, value in params.items())

    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params[name]) if name in self.params else default

    def respond_info(self, message):
        Printer.console.append(message)


class Printer:
    console: list[str] = []

    def __init__(self, variables):
        self.reactor, self.handlers, self.commands = Reactor(), {}, {}
        self.save_variables, self.webhooks = SaveVariables(variables), Webhooks()
        self.command_error = CommandError
        Printer.console = []

    def get_reactor(self):
        return self.reactor

    def is_shutdown(self):
        return False

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def lookup_object(self, name, default=None):
        return {"gcode": self, "webhooks": self.webhooks, "save_variables": self.save_variables,
                "box_extras": object()}.get(name, default)

    def register_command(self, name, handler, desc=None):
        self.commands[name] = handler

    def create_gcode_command(self, command, commandline, params):
        return Gcmd(**params)

    def respond_info(self, message):
        Printer.console.append(message)


class SpoolmanTests(unittest.TestCase):
    def module(self, **variables):
        self.printer = Printer({"enable_box": 1, "box_count": 1, "last_load_slot": "slot1", **variables})
        module = spoolman.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.printer.handlers["klippy:ready"]()
        return module

    def slot(self, **params):
        self.printer.commands["VO_SPOOLMAN_SLOT"](Gcmd(**params))

    def read(self, slot, tag):
        """vo_box_rfid's report of QIDI's read of a slot: the accepted tag, or None."""
        self.printer.handlers[spoolman.SLOT_READ_EVENT](slot, tag)

    def tick(self):
        for timer in list(self.printer.reactor.timers):
            timer.waketime = timer.callback(self.printer.reactor.now)

    def status(self, module):
        return module.get_status(0)

    def test_a_new_tagged_spool_never_charges_the_slots_old_spool(self):
        """Issue 480: a new spool in 1A kept 1A's old, empty spool, and an auto-reload to 1A charged the old spool. A
        tag that belongs to no spool clears the slot's spool and asks for one; a spool given to the slot then belongs
        to its tag."""
        module = self.module(vo_spoolman_spools={"slot0": 29, "slot1": 30})
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 30)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])
        self.assertIn("1A", Printer.console[-1])
        self.printer.save_variables.allVariables["last_load_slot"] = "slot0"  # the auto-reload
        self.tick()
        self.assertIsNone(self.printer.webhooks.active)

        self.slot(SLOT=0, SPOOL=63)
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 63)
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot0": 63, "slot1": 30})

    def test_a_tagged_spool_takes_its_spool_to_the_slot_its_tag_is_read_in(self):
        """Moving a spool between slots needs no picking: its tag brings its spool, which leaves the slot it was in,
        and the active spool follows when that slot is loaded."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=63)
        self.read(1, SECOND)
        self.slot(SPOOL=30)  # Fluidd's Change spool, which the Moonraker patch passes on for the loaded slot
        self.read(2, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30, "slot2": 63})
        self.printer.save_variables.allVariables["last_load_slot"] = "slot2"
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 63)
        self.read(0, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot0": 30, "slot2": 63})

        self.slot(SLOT=3, SPOOL=63)  # a spool given by hand to another slot leaves the one it was in
        self.assertEqual(self.status(module)["spools"], {"slot0": 30, "slot3": 63})

    def test_reads_without_a_tag_change_no_spool(self):
        """Untagged spools, and reads that miss a tag, can't be told apart: the slot keeps the spool it was given."""
        module = self.module(vo_spoolman_spools={"slot0": 29})
        self.read(0, None)
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=29)
        self.read(0, None)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29})
        self.assertEqual(self.status(module)["needs_spool"], [])

    def test_without_slot_spools_the_active_spool_and_console_are_left_alone(self):
        """Operators who pick one active spool in Fluidd, without slot spools, see no change from tags."""
        module = self.module()
        self.printer.webhooks.active = 12
        self.read(0, FIRST)
        self.read(1, SECOND)
        self.tick()
        self.assertEqual((self.printer.webhooks.active, self.printer.webhooks.calls), (12, 0))
        self.assertEqual(Printer.console, [])
        self.assertEqual(self.status(module)["spools"], {})

    def test_reset_forgets_slot_spools_and_tags(self):
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(1, THIRD)
        self.slot(SPOOL=30)
        self.slot(RESET=1)
        self.read(1, THIRD)
        self.assertEqual(self.status(module), {"loaded_slot": "slot1", "spools": {}, "needs_spool": []})

    def test_moonraker_unavailable_retries_without_errors(self):
        self.module(vo_spoolman_spools={"slot1": 30})
        self.printer.webhooks.connected = False
        self.tick()
        self.printer.webhooks.connected = True
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 30)


if __name__ == "__main__":
    unittest.main()
