from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import shutil
import sys
import threading
import time
import types
import unittest

from installer.runtime import moonraker_fixes
from installer.tests.helpers import temp_path

MQTT_MODULE = "moonraker.components.mqtt"
# Upstream Moonraker v0.9.3's moonraker/components/mqtt.py (sha256 7153770c...), with the contact address left out of
# its copyright line.
UPSTREAM_MQTT_SHA256 = "115f3d101a7de53f11e3ab9abc232a17c3351a67566f692717c8de45d3e69d28"
UPSTREAM_FIRST_LINE = "# MQTT client implementation for Moonraker\n"
UPSTREAM_ENDING = "\n\ndef load_component(config: ConfigHelper) -> MQTTClient:\n    return MQTTClient(config)\n"
VALVE_OIL_SECTION = "\n\n\n# ---- Valve Oil ----"


def load_payload(path=moonraker_fixes.MODULE_PAYLOAD):
    spec = importlib.util.spec_from_file_location("vo_moonraker_fixes_under_test", path)
    module = importlib.util.module_from_spec(spec)
    before = list(sys.meta_path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.meta_path[:] = before  # the payload registers its import hooks when imported
    return module


class Stubs:
    """Stand-ins for what upstream's MQTT component imports from Moonraker and paho, installed for one test."""

    def __init__(self, test):
        paho = types.ModuleType("paho")
        paho_mqtt = types.ModuleType("paho.mqtt")
        paho_mqtt.__version__ = "1.6.1"
        client = types.ModuleType("paho.mqtt.client")
        client.Client = type("Client", (), {})
        client.MQTTv31, client.MQTTv311, client.MQTTv5 = 3, 4, 5
        paho.mqtt, paho_mqtt.client = paho_mqtt, client
        common = types.ModuleType("moonraker.common")
        for name in ("TransportType", "RequestType", "WebRequest", "APITransport", "KlippyState"):
            setattr(common, name, type(name, (), {}))
        utils = types.ModuleType("moonraker.utils")
        utils.json_wrapper = types.ModuleType("moonraker.utils.json_wrapper")
        packages = {"moonraker": types.ModuleType("moonraker"),
                    "moonraker.components": types.ModuleType("moonraker.components")}
        for package in packages.values():
            package.__path__ = []
        modules = {**packages, "moonraker.common": common, "moonraker.utils": utils,
                   "moonraker.utils.json_wrapper": utils.json_wrapper, "paho": paho, "paho.mqtt": paho_mqtt,
                   "paho.mqtt.client": client}
        saved = {name: sys.modules.get(name) for name in (*modules, MQTT_MODULE)}
        sys.modules.update(modules)
        sys.modules.pop(MQTT_MODULE, None)
        test.addCleanup(lambda: [sys.modules.pop(name, None) if module is None
                                 else sys.modules.__setitem__(name, module) for name, module in saved.items()])


class ServerError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


class Config:
    def __init__(self, sections):
        self.sections = sections
        self.server = types.SimpleNamespace(error=ServerError)

    def get_server(self):
        return self.server

    def has_section(self, section):
        return section in self.sections


class MoonrakerMqttTests(unittest.TestCase):
    """Moonraker's own MQTT component, for the operator's broker, takes the place of QIDI's cloud-only one."""

    def installed(self):
        """The fixes module and the MQTT component as installed side by side in Moonraker's virtualenv."""
        site_packages = temp_path("vo-site-packages-")
        shutil.copy(moonraker_fixes.MODULE_PAYLOAD, site_packages / f"{moonraker_fixes.MODULE_NAME}.py")
        shutil.copy(moonraker_fixes.MQTT_PAYLOAD, site_packages / "vo_moonraker_mqtt.py")
        return site_packages, load_payload(site_packages / f"{moonraker_fixes.MODULE_NAME}.py")

    def import_mqtt(self, fixes):
        Stubs(self)
        finder = fixes._MqttFinder()
        sys.meta_path.insert(0, finder)
        self.addCleanup(lambda: finder in sys.meta_path and sys.meta_path.remove(finder))
        return importlib.import_module(MQTT_MODULE)

    def test_the_component_is_upstream_moonrakers_unchanged(self):
        source = moonraker_fixes.mqtt_source()
        upstream = source[source.index(UPSTREAM_FIRST_LINE):source.index(VALVE_OIL_SECTION)] + UPSTREAM_ENDING
        self.assertEqual(hashlib.sha256(upstream.encode()).hexdigest(), UPSTREAM_MQTT_SHA256)

    def test_moonraker_loads_it_in_place_of_qidis(self):
        site_packages, fixes = self.installed()
        module = self.import_mqtt(fixes)
        self.assertEqual(module.__file__, str(site_packages / "vo_moonraker_mqtt.py"))

    def test_an_mqtt_section_connects_to_the_operators_broker(self):
        _site_packages, fixes = self.installed()
        module = self.import_mqtt(fixes)
        module.MQTTClient = lambda config: ("upstream client", config)
        config = Config({"mqtt"})
        self.assertEqual(module.load_component(config), ("upstream client", config))

    def test_without_an_mqtt_section_it_connects_nowhere_and_never_fails_to_load(self):
        _site_packages, fixes = self.installed()
        module = self.import_mqtt(fixes)
        module.MQTTClient = lambda config: self.fail("connected without an [mqtt] section")
        mqtt = module.load_component(Config(set()))
        self.assertFalse(mqtt.is_connected())
        for publish in (lambda: mqtt.publish_topic("printer/status", {}), lambda: mqtt.subscribe_topic("x", print)):
            with self.assertRaises(ServerError):
                publish()
        asyncio.run(mqtt.close())

    def test_without_the_component_file_qidis_loads(self):
        site_packages, fixes = self.installed()
        (site_packages / "vo_moonraker_mqtt.py").unlink()
        self.assertIsNone(fixes._MqttFinder().find_spec(MQTT_MODULE))


class WebRequest:
    """moonraker.common.WebRequest, as QIDI's handlers read it."""

    def __init__(self, args):
        self.args = args

    def get(self, key, default=None):
        return self.args.get(key, default)


class Cursor:
    def __init__(self, row):
        self.row = row

    async def fetchone(self):
        return self.row


# QIDI's defaults for the config keys these tests use (DEFAULT_CONFIGA_ITEM in QIDI's database.py).
QIDI_DEFAULTS = {"general.lan_mode": "0", "general.sound": "1", "ai.noodle_detection": "0", "ai.spool_detection": "0",
                 "ai.foreign_object_detection": "0", "ai.bed_detection": "0", "ai.sensitivity": "HIGH"}


def database_class():
    class MoonrakerDatabase:
        """QIDI's database component: its config table, the in-memory copy it keeps, and its config handlers."""

        def __init__(self, table):
            self.table = table
            self.config_items = dict(QIDI_DEFAULTS)
            self.reads = 0
            self.mqtt_calls = []

        async def get_value_from_config(self, section, key):
            self.reads += 1
            value = self.table.get(f"{section}.{key}")
            return Cursor(None if value is None else {"value": value})

        async def update_value_from_config(self, section, key, value):
            self.table[f"{section}.{key}"] = value

        async def _init_config_items(self):
            for key in self.config_items:
                if key in self.table:
                    self.config_items[key] = self.table[key]

        async def _handle_config_update_request(self, web_request):
            section, key, value = (web_request.get(name) for name in ("section", "key", "value"))
            self.table[f"{section}.{key}"] = self.config_items[f"{section}.{key}"] = value
            if f"{section}.{key}" == "general.lan_mode":
                # QIDI's handler closes MQTT, or connects QIDI's, and starts or stops FRP.
                self.mqtt_calls.append(value)
            return {"status": "success", "result": {f"{section}.{key}": value}}

        async def _handle_config_update_batch_request(self, web_request):
            for item in web_request.get("items"):
                name = f"{item['section']}.{item['key']}"
                self.table[name] = self.config_items[name] = item["value"]
            return {"status": "success"}

        async def _handle_config_delete_request(self, web_request):
            section = web_request.get("section")
            for name in [name for name in self.table if name.startswith(f"{section}.")]:
                del self.table[name]
            for name in self.config_items:
                if name.startswith(f"{section}."):
                    self.config_items[name] = QIDI_DEFAULTS[name]
            return {"status": "success"}
    return MoonrakerDatabase


class PinnedConfigTests(unittest.TestCase):
    """QIDI's LAN-only mode stays on, so QIDI's app shows LAN Only Mode and keeps its own cloud requests in, and QIDI's
    AI detection switches stay off, since Valve Oil keeps QIDI's AI service stopped."""

    AI_SWITCHES = ("ai.noodle_detection", "ai.spool_detection", "ai.foreign_object_detection", "ai.bed_detection")

    def setUp(self):
        self.fixes = load_payload()
        self.database_class = database_class()
        self.assertTrue(self.fixes.apply_database(types.SimpleNamespace(MoonrakerDatabase=self.database_class)))

    def started(self, table):
        database = self.database_class(table)
        asyncio.run(database._init_config_items())
        return database

    def write(self, database, name, value):
        section, key = name.split(".")
        return asyncio.run(database._handle_config_update_request(
            WebRequest({"section": section, "key": key, "value": value})))

    def test_moonraker_starts_with_lan_only_mode_on_and_ai_detection_off(self):
        on = dict.fromkeys(self.AI_SWITCHES, "1")
        for table in ({"general.lan_mode": "0", **on}, {}):
            with self.subTest(table=dict(table)):
                database = self.started(table)
                for name, value in (("general.lan_mode", "1"), *((name, "0") for name in self.AI_SWITCHES)):
                    self.assertEqual((table[name], database.config_items[name]), (value, value))

    def test_turning_a_pinned_setting_back_is_answered_with_it_and_logged(self):
        for name, written, pinned in (("general.lan_mode", "0", "1"), *((name, "1", "0") for name in self.AI_SWITCHES)):
            with self.subTest(name=name):
                database = self.started({})
                with self.assertLogs(level="INFO") as logs:
                    result = self.write(database, name, written)
                self.assertEqual(result, {"status": "success", "result": {name: pinned}})
                self.assertEqual((database.table[name], database.config_items[name]), (pinned, pinned))
                self.assertIn(f"vo_moonraker_fixes: {name} set to '{written}' was answered with {pinned}; ",
                              "\n".join(logs.output))
                # Turning LAN-only mode off never reaches QIDI's MQTT or FRP.
                self.assertEqual(database.mqtt_calls, [])

    def test_batch_writes_and_deletes_leave_them_pinned(self):
        database = self.started({})
        asyncio.run(database._handle_config_update_batch_request(WebRequest({"items": [
            {"section": "general", "key": "lan_mode", "value": "0"}, {"section": "general", "key": "sound", "value": "0"},
            {"section": "ai", "key": "noodle_detection", "value": "1"}]})))
        self.assertEqual((database.table["general.lan_mode"], database.table["general.sound"],
                          database.table["ai.noodle_detection"]), ("1", "0", "0"))
        asyncio.run(database._handle_config_delete_request(WebRequest({"section": "general"})))
        self.assertEqual((database.table["general.lan_mode"], database.config_items["general.lan_mode"]), ("1", "1"))
        self.assertNotIn("general.sound", database.table)

    def test_other_writes_add_no_database_reads(self):
        database = self.started({})
        reads = database.reads
        for value in ("0", "1", "0"):
            self.write(database, "general.sound", value)
        self.assertEqual(database.reads, reads)

    def test_unrecognized_database_code_is_left_alone(self):
        self.assertFalse(self.fixes.apply_database(types.SimpleNamespace()))
        # Patching twice wraps QIDI's handlers once.
        handler = self.database_class._handle_config_update_request
        self.assertTrue(self.fixes.apply_database(types.SimpleNamespace(MoonrakerDatabase=self.database_class)))
        self.assertIs(self.database_class._handle_config_update_request, handler)


class Agent:
    def __init__(self, name, url):
        self.client_data = {"name": name, "url": url, "type": "agent"}


class Request:
    def __init__(self, **args):
        self.args = args

    def get_str(self, name, default=None):
        return self.args.get(name, default)


class AgentSelectionTests(unittest.TestCase):
    def test_qidiclient_endpoints_reach_the_app_agent_when_a_slicer_is_an_agent_too(self):
        class ExtensionManager:
            def __init__(self, agents):
                self.agents = agents

            def _select_qidiclient(self, web_request):
                name = web_request.get_str("agent", None)
                if name is not None:
                    return self.agents[name]
                if len(self.agents) > 1:
                    raise RuntimeError("Multiple agents connected, specify 'agent' parameter")
                return next(iter(self.agents.values()))

        fixes = load_payload()
        self.assertTrue(fixes.apply_extensions(types.SimpleNamespace(ExtensionManager=ExtensionManager)))
        slicer, app = Agent("OrcaSlicer", "https://example.invalid"), Agent("QD_MAX4", "local")
        manager = ExtensionManager({"OrcaSlicer": slicer, "QD_MAX4": app})
        self.assertIs(manager._select_qidiclient(Request()), app)
        self.assertIs(manager._select_qidiclient(Request(agent="OrcaSlicer")), slicer)
        without_app = ExtensionManager({"OrcaSlicer": slicer, "Other": Agent("Other", "x")})
        with self.assertRaises(RuntimeError):
            without_app._select_qidiclient(Request())


def dbus_manager_class(answers):
    """QIDI's DbusManager: its startup asks the touchscreen app and then Klipper over D-Bus, with no time limit, and
    only logs their answers. `answers` maps a service to how long it takes to answer, None for never."""
    class DbusManager:
        def __init__(self):
            self.startup_answers = None

        async def component_init(self):
            qidi_client = await self.send_to_qidi_client("query_methods_list", {})
            klipper = await self.send_to_klipper("query_methods_list", {})
            self.startup_answers = (qidi_client, klipper)

        async def send_request(self, service, obj_path, interface, method_name, payload):
            try:
                delay = answers[service]
                await asyncio.sleep(delay) if delay is not None else await asyncio.Event().wait()
                return {"methods": ["ping", method_name]}
            except Exception as e:
                return {"error": "Low-level DBus call failed", "details": str(e)}

        async def send_to_klipper(self, method, payload):
            return await self.send_request("org.qidi.klipper", "/org/qidi/klipper", "org.qidi.klipper", method, payload)

        async def send_to_qidi_client(self, method, payload):
            return await self.send_request("org.qidi.qidi-client", "/org/qidi/qidi_client", "org.qidi.qidi_client", method, payload)
    return DbusManager


class MoonrakerDbusStartupTests(unittest.TestCase):
    def setUp(self):
        self.fixes = load_payload()
        self.fixes.DBUS_STARTUP_CALL_TIMEOUT = 0.1

    def manager(self, answers):
        manager_class = dbus_manager_class(answers)
        self.assertTrue(self.fixes.apply_dbus(types.SimpleNamespace(DbusManager=manager_class)))
        return manager_class()

    def test_a_klipper_that_does_not_answer_no_longer_stops_moonraker_starting(self):
        manager = self.manager({"org.qidi.qidi-client": 0, "org.qidi.klipper": None})
        asyncio.run(asyncio.wait_for(manager.component_init(), 1))
        qidi_client, klipper = manager.startup_answers
        self.assertEqual(qidi_client, {"methods": ["ping", "query_methods_list"]})
        self.assertEqual(klipper["error"], "Low-level DBus call failed")

    def test_calls_after_startup_keep_qidi_s_wait(self):
        manager = self.manager({"org.qidi.qidi-client": 0, "org.qidi.klipper": 0.3})

        async def run():
            await manager.component_init()
            return await manager.send_to_klipper("ping", {})
        self.assertEqual(asyncio.run(run()), {"methods": ["ping", "ping"]})
        # The same answer came too late for the startup check.
        self.assertEqual(manager.startup_answers[1]["error"], "Low-level DBus call failed")

    def test_unrecognized_dbus_code_is_left_alone(self):
        self.assertFalse(self.fixes.apply_dbus(types.SimpleNamespace()))
        # Patching twice wraps QIDI's methods once.
        manager_class = dbus_manager_class({})
        self.assertTrue(self.fixes.apply_dbus(types.SimpleNamespace(DbusManager=manager_class)))
        send_request = manager_class.send_request
        self.assertTrue(self.fixes.apply_dbus(types.SimpleNamespace(DbusManager=manager_class)))
        self.assertIs(manager_class.send_request, send_request)


def file_manager_class():
    """QIDI's FileManager, with the reviewed server.files.list handler and walk."""
    import logging
    import os
    import pathlib
    import typing
    from installer.tests.helpers import REPO_ROOT
    namespace = dict(os=os, pathlib=pathlib, logging=logging, cast=typing.cast, VALID_GCODE_EXTS=[".gcode", ".3mf"])
    source = (REPO_ROOT / "installer/tests/fixtures/moonraker_file_list.py").read_text(encoding="utf-8")
    exec(compile("from __future__ import annotations\n" + source, "file_manager.py", "exec"), namespace)
    return namespace["FileManager"]


class ServerError(Exception):
    pass


class FileListLoop:
    def run_in_thread(self, callback, *args):
        return asyncio.get_running_loop().run_in_executor(None, callback, *args)


class ListRequest:
    def __init__(self, root="gcodes"):
        self.root = root

    def get_str(self, key, default=None):
        return self.root if key == "root" else default


class MoonrakerFileListTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.fixes = load_payload()
        self.fixes.FILE_LIST_GAP_FACTOR = 1.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.gcodes = Path(directory.name) / "gcodes"
        (self.gcodes / "USB/EFI").mkdir(parents=True)
        for name in ("a.gcode", "USB/b.gcode", "USB/EFI/boot.efi"):
            (self.gcodes / name).write_text("G28\n")
        self.walks = []

    def manager(self, walk_seconds=0.2, manager_class=None):
        manager_class = manager_class or file_manager_class()
        self.assertTrue(self.fixes.apply_file_manager(types.SimpleNamespace(FileManager=manager_class)))
        manager = manager_class()
        manager.server = types.SimpleNamespace(error=ServerError)
        manager.file_paths = {"gcodes": str(self.gcodes)}
        manager.reserved_paths = {}
        manager.full_access_roots = {"gcodes"}
        manager.event_loop = FileListLoop()
        walk = manager.get_file_list

        def slow_walk(root, list_format=False):
            start = time.monotonic()
            time.sleep(walk_seconds)
            result = walk(root, list_format)
            self.walks.append((start, time.monotonic(), threading.current_thread() is threading.main_thread()))
            return result
        manager.get_file_list = slow_walk
        return manager

    def test_a_slow_walk_no_longer_stops_the_event_loop(self):
        manager = self.manager()

        async def run():
            ticks = 0
            done = asyncio.Event()

            async def tick():
                nonlocal ticks
                while not done.is_set():
                    ticks += 1
                    await asyncio.sleep(0.01)
            ticker = asyncio.ensure_future(tick())
            result = await manager._handle_filelist_request(ListRequest())
            done.set()
            await ticker
            return result, ticks
        result, ticks = asyncio.run(run())
        self.assertEqual([f["path"] for f in result], ["a.gcode", "USB/b.gcode"])
        self.assertGreater(ticks, 10)
        self.assertFalse(self.walks[0][2], "the walk ran on the event loop's thread")

    def test_requests_share_a_walk_and_each_gets_a_list_read_after_it_arrived(self):
        manager = self.manager()

        async def run():
            first = [asyncio.ensure_future(manager._handle_filelist_request(ListRequest())) for _ in range(5)]
            await asyncio.sleep(0.05)
            # Arrives while the first walk runs, after the file it must see.
            (self.gcodes / "c.gcode").write_text("G28\n")
            later = [asyncio.ensure_future(manager._handle_filelist_request(ListRequest())) for _ in range(5)]
            return await asyncio.gather(*first), await asyncio.gather(*later)
        first, later = asyncio.run(run())
        self.assertEqual(len(self.walks), 2)
        self.assertTrue(all(result is first[0] for result in first))
        self.assertTrue(all(result is later[0] for result in later))
        self.assertIn("c.gcode", [f["path"] for f in later[0]])
        # The second walk started no sooner than the first one's duration after it ended.
        (start1, end1, _), (start2, _, _) = self.walks
        self.assertGreaterEqual(start2 - end1, (end1 - start1) * 0.9)

    def test_a_request_that_goes_away_leaves_the_walk_to_the_others(self):
        manager = self.manager()

        async def run():
            gone = asyncio.ensure_future(manager._handle_filelist_request(ListRequest()))
            staying = asyncio.ensure_future(manager._handle_filelist_request(ListRequest()))
            await asyncio.sleep(0.05)
            gone.cancel()
            return await staying
        self.assertEqual(len(asyncio.run(run())), 2)

    def test_unknown_roots_and_errors_reach_the_client_as_before(self):
        manager = self.manager(walk_seconds=0)
        with self.assertRaises(ServerError):
            asyncio.run(manager._handle_filelist_request(ListRequest("nowhere")))
        manager.file_paths["gone"] = str(self.gcodes / "missing")
        with self.assertRaises(ServerError):
            asyncio.run(manager._handle_filelist_request(ListRequest("gone")))

    def test_an_unreviewed_walk_stays_on_the_event_loop_but_is_still_shared(self):
        manager_class = file_manager_class()
        get_path_info = manager_class.get_path_info

        def reads_metadata(self, path, root, raise_error=True):
            self.gcode_metadata.get(path)
            return get_path_info(self, path, root, raise_error)
        manager_class.get_path_info = reads_metadata
        manager = self.manager(walk_seconds=0.05, manager_class=manager_class)
        manager.gcode_metadata = {}

        async def run():
            return await asyncio.gather(*(manager._handle_filelist_request(ListRequest()) for _ in range(3)))
        results = asyncio.run(run())
        self.assertEqual(len(self.walks), 1)
        self.assertTrue(self.walks[0][2], "an unreviewed walk left the event loop's thread")
        self.assertEqual(len(results[0]), 2)

    def test_unrecognized_file_manager_code_is_left_alone_and_patching_twice_wraps_once(self):
        self.assertFalse(self.fixes.apply_file_manager(types.SimpleNamespace()))
        manager_class = file_manager_class()
        self.assertTrue(self.fixes.apply_file_manager(types.SimpleNamespace(FileManager=manager_class)))
        handler = manager_class._handle_filelist_request
        self.assertTrue(self.fixes.apply_file_manager(types.SimpleNamespace(FileManager=manager_class)))
        self.assertIs(manager_class._handle_filelist_request, handler)


if __name__ == "__main__":
    unittest.main()
