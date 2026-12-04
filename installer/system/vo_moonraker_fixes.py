# vo:moonraker-fixes
# Moonraker fixes for Valve Oil, installed in QIDI's Moonraker virtualenv and
# imported by vo-moonraker-fixes.pth.
#
# QIDI's Moonraker connects to QIDI's cloud MQTT broker from its event loop.
# The TCP connect is awaited, but the TLS handshake that follows runs inside
# ExtPahoClient.reconnect with the socket's timeout set to the MQTT keepalive,
# 60 s. A broker that accepts the connection and then doesn't answer the
# handshake stops Moonraker's event loop for that long: no API, no websocket,
# and no Klipper state until it times out. At boot the touchscreen then
# reports "Printer service failed to start".
#
# Here the handshake runs in a worker thread, for at most 10 s, before
# QIDI's code gets the socket. QIDI's reconnect then receives a socket that
# is already through its handshake, so its own wrap and handshake return at
# once. Errors reach QIDI's retry loop as they did. Plain MQTT connections
# and anything this module doesn't recognize are left as they are.
#
# QIDI's code decrypts the saved account, password, and broker address
# through the touchscreen app, which connects to Moonraker as an extension
# agent, and it asks whichever agent registered first. At boot the first
# connect runs before the touchscreen app has connected, so it goes to QIDI's
# fallback broker with no account, is refused with "Not authorized", and
# leaves that warning in Fluidd. A slicer that registers as an agent before
# the touchscreen app gets the decrypt requests instead. Here the first
# connect after Moonraker starts waits for the touchscreen app, for at most
# APP_WAIT_TIMEOUT, and every decrypt goes to the touchscreen app when it is
# connected.
#
# Turning on QIDI's LAN-only mode (general.lan_mode "1" in QIDI's config
# table, from the touchscreen or Fluidd) closes QIDI's MQTT connection only
# when it is connected. A reconnect loop that never connected, as on a printer
# with no QIDI account after LAN-only mode was turned off, keeps retrying, and
# each refusal shows an MQTT error on the touchscreen until Moonraker
# restarts. Here, when that write turns LAN-only mode on while MQTT isn't
# connected, QIDI's own MQTT disconnect request runs after QIDI's handler, and
# the MQTT warning and failed component are cleared, then cleared again once
# an attempt already under way has had its answer.
#
# QIDI's Moonraker checks over D-Bus, as it starts, that the touchscreen app
# and Klipper answer, and only logs what they say. Neither call has a time
# limit, so a Klipper that holds its D-Bus name and doesn't answer keeps
# Moonraker from starting at all: no API, no Fluidd, no touchscreen, until the
# printer restarts (issue #390). Here each D-Bus call made while QIDI's D-Bus
# component starts waits at most DBUS_STARTUP_CALL_TIMEOUT, and one that
# doesn't answer by then gets an error in the form QIDI's code returns for a
# failed call. Its calls once Moonraker has started are left as they are.
#
# Moonraker builds server.files.list by walking the whole root on its event
# loop, and answers each request with a walk of its own. A large G-code
# library, or a USB drive mounted under gcodes/USB, makes one walk take
# seconds, and clients that re-list on every file change (the touchscreen
# app, browsers, phone apps) then keep Moonraker walking back to back: its
# event loop stops for seconds at a time, the touchscreen shows no
# temperatures, Klipper's ready state reaches Moonraker minutes late, and
# requests time out (issue #489). Here the walk runs in a worker thread,
# requests that arrive before a walk starts share it, and the next walk of
# a root starts no sooner than FILE_LIST_GAP_FACTOR times the last one's
# duration after it, at most FILE_LIST_GAP_MAX. Every request still gets a
# list read after it arrived. A walk runs in a thread only when QIDI's code
# for it uses nothing beyond what this fix was reviewed with.
#
# The .pth file imports this module in every Python started from Moonraker's
# virtualenv, so importing it only registers import hooks for
# moonraker.components.mqtt, moonraker.components.database,
# moonraker.components.dbus_manager, and
# moonraker.components.file_manager.file_manager, and the modules the fixes
# use are imported when Moonraker loads those components.

import sys

MQTT_MODULE = "moonraker.components.mqtt"
DATABASE_MODULE = "moonraker.components.database"
DBUS_MODULE = "moonraker.components.dbus_manager"
FILE_MANAGER_MODULE = "moonraker.components.file_manager.file_manager"
FILE_LIST_GAP_FACTOR = 2.
FILE_LIST_GAP_MAX = 15.
# A walk at least this long is logged, at most once per FILE_LIST_LOG_EVERY.
FILE_LIST_SLOW = 1.
FILE_LIST_LOG_EVERY = 600.
# Every name QIDI's walk (get_file_list and the methods it calls) uses in
# the reviewed Moonraker. Code that uses another, such as the metadata
# store, stays on the event loop.
FILE_LIST_THREAD_NAMES = frozenset({
    "Any", "Dict", "Exception", "List", "Path", "StrOrPath", "Union",
    "VALID_GCODE_EXTS", "add", "append", "bool", "check_reserved_path",
    "error", "exists", "expanduser", "file_paths", "full_access_roots",
    "get", "get_path_info", "info", "is_file", "is_symlink", "isdir",
    "isinstance", "items", "join", "len", "logging", "lower", "name", "os",
    "parents", "parts", "path", "pathlib", "reserved_paths", "resolve",
    "server", "sorted", "splitext", "st_dev", "st_ino", "st_mtime",
    "st_size", "stat", "str", "update", "walk",
})
FILE_LIST_THREAD_METHODS = ("get_file_list", "get_path_info",
                            "check_reserved_path")
LAN_MODE = ("general", "lan_mode")
MQTT_WARNING = "mqtt_disconnect_reson"
LAN_MODE_SETTLE = 5.
HANDSHAKE_TIMEOUT = 10.
APP_WAIT_TIMEOUT = 120.
APP_POLL_INTERVAL = 0.5
DBUS_STARTUP_CALL_TIMEOUT = 5.


class _HandshakenContext:
    """Stands in for the client's SSL context for one reconnect.

    QIDI's reconnect wraps the socket it is given with the client's SSL
    context. For the socket that already finished its handshake this returns
    it as it is and puts the real context back; anything else goes to the
    real context.
    """

    def __init__(self, client, context, tls):
        object.__setattr__(self, "_vo", (client, context, tls))

    def __getattr__(self, name):
        return getattr(self._vo[1], name)

    def __setattr__(self, name, value):
        setattr(self._vo[1], name, value)

    def wrap_socket(self, sock, *args, **kwargs):
        client, context, tls = self._vo
        if client._ssl_context is self:
            client._ssl_context = context
        if sock is tls:
            return tls
        return context.wrap_socket(sock, *args, **kwargs)


def _handshake(sock, context, host, timeout):
    # As ExtPahoClient.reconnect does it, apart from the timeout.
    sock.settimeout(timeout)
    try:
        tls = context.wrap_socket(sock, server_hostname=host,
                                  do_handshake_on_connect=False)
    except ssl.CertificateError:
        raise
    except ValueError:
        tls = context.wrap_socket(sock, do_handshake_on_connect=False)
    tls.settimeout(timeout)
    tls.do_handshake()
    return tls


def _is_touchscreen_app(connection):
    # QIDI's touchscreen app identifies as an agent named after the printer
    # model, with the URL "local": QD_MAX4 or QD_PLUS5, and S5 on the Smart 5.
    data = getattr(connection, "client_data", None)
    if not isinstance(data, dict):
        return False
    name = data.get("name")
    return data.get("url") == "local" and isinstance(name, str) \
        and (name.startswith("QD_") or name == "S5")


def _agents(component):
    """QIDI's registry of extension agents, or None if it can't be read."""
    try:
        extensions = component.server.lookup_component("extensions", None)
    except Exception:
        return None
    agents = getattr(extensions, "agents", None)
    return agents if isinstance(agents, dict) else None


def _touchscreen_app_first(agents):
    """Puts the touchscreen app's agent first, where QIDI's decrypt looks.

    Returns whether the touchscreen app is connected.
    """
    for name, connection in agents.items():
        if _is_touchscreen_app(connection):
            break
    else:
        return False
    if next(iter(agents)) != name:
        others = [(key, value) for key, value in agents.items()
                  if key != name]
        agents.clear()
        agents[name] = connection
        agents.update(others)
    return True


def _decrypt_through_touchscreen_app(decrypt):
    # Returns QIDI's coroutine without running it, so none of QIDI's log
    # lines come from inside this module.
    def _qidiclient_decrypt_hex(self, *args, **kwargs):
        agents = _agents(self)
        if agents:
            _touchscreen_app_first(agents)
        return decrypt(self, *args, **kwargs)
    _qidiclient_decrypt_hex._vo_decrypt = decrypt
    return _qidiclient_decrypt_hex


async def _after_touchscreen_app(loop, component, reconnect):
    """Runs QIDI's first MQTT connect once the touchscreen app is connected."""
    try:
        agents = _agents(component)
        if agents is not None and not _touchscreen_app_first(agents):
            logging.info("vo_moonraker_fixes: MQTT waiting for the "
                         "touchscreen app before connecting")
            deadline = time.monotonic() + APP_WAIT_TIMEOUT
            while True:
                await asyncio.sleep(APP_POLL_INTERVAL)
                agents = _agents(component)
                if agents is None:
                    break
                if _touchscreen_app_first(agents):
                    logging.info("vo_moonraker_fixes: touchscreen app "
                                 "connected; MQTT connecting")
                    break
                if time.monotonic() >= deadline:
                    logging.info("vo_moonraker_fixes: touchscreen app not "
                                 "connected after %.0f s; MQTT connecting "
                                 "without it", APP_WAIT_TIMEOUT)
                    break
    except BaseException:
        reconnect.close()
        raise
    # QIDI's reconnect runs in a task of its own, so its log lines keep their
    # own origin. Cancelling this task cancels it too.
    return await loop.create_task(reconnect)


class _EventLoop:
    """The MQTT component's event loop, with TLS handshakes off the loop and
    the first connect held for the touchscreen app."""

    def __init__(self, loop, component):
        self._vo_loop = loop
        self._vo_component = component
        self._vo_hold = True

    def __getattr__(self, name):
        return getattr(self._vo_loop, name)

    def create_task(self, coro, *args, **kwargs):
        loop = self._vo_loop
        if self._vo_hold \
                and getattr(coro, "__name__", None) == "_do_reconnect":
            self._vo_hold = False
            coro = _after_touchscreen_app(loop, self._vo_component, coro)
        return loop.create_task(coro, *args, **kwargs)

    async def create_socket_connection(self, address, timeout=None):
        loop = self._vo_loop
        sock = await loop.create_socket_connection(address, timeout)
        client = getattr(self._vo_component, "client", None)
        context = getattr(client, "_ssl_context", None)
        if isinstance(context, _HandshakenContext):
            # An earlier connection attempt ended before reconnect used it.
            context = client._ssl_context = context._vo[1]
        if context is None or not getattr(client, "_ssl", False) \
                or not isinstance(getattr(client, "_host", None), str):
            return sock
        try:
            tls = await loop.run_in_thread(
                _handshake, sock, context, client._host, HANDSHAKE_TIMEOUT)
        except BaseException:
            # Also ends a handshake still waiting in its thread.
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
            raise
        client._ssl_context = _HandshakenContext(client, context, tls)
        return tls


class _EventLoopAttribute:
    """MQTTClient.eventloop: what QIDI's code assigns comes back wrapped.

    A descriptor on the class, so none of QIDI's code runs inside this
    module and its log lines keep their own origin.
    """

    def __set__(self, component, loop):
        if not isinstance(loop, _EventLoop):
            if inspect.iscoroutinefunction(
                    getattr(loop, "create_socket_connection", None)) \
                    and callable(getattr(loop, "run_in_thread", None)):
                loop = _EventLoop(loop, component)
                logging.info("vo_moonraker_fixes: MQTT TLS handshake "
                             "moved off the event loop; first connect waits "
                             "for the touchscreen app")
            else:
                logging.info("vo_moonraker_fixes: MQTT TLS handshake left "
                             "on the event loop; Moonraker's event loop "
                             "differs from the version this fix is for")
        component.__dict__["eventloop"] = loop

    def __get__(self, component, owner=None):
        if component is None:
            return self
        try:
            return component.__dict__["eventloop"]
        except KeyError:
            raise AttributeError("eventloop") from None


def _imports():
    global asyncio, inspect, logging, socket, ssl, time
    import asyncio
    import inspect
    import logging
    import socket
    import ssl
    import time


def _turns_lan_mode_on(web_request):
    try:
        section = web_request.get("section", None)
        key = web_request.get("key", None)
        value = web_request.get("value", None)
    except Exception:
        return False
    return (section, key) == LAN_MODE and str(value) == "1"


def _mqtt_connected(mqtt):
    is_connected = getattr(mqtt, "is_connected", None)
    if not callable(is_connected):
        return True
    try:
        return bool(is_connected())
    except Exception:
        return True


def _clear_mqtt_failure(server):
    for name, arg in (("remove_warning", MQTT_WARNING),
                      ("remove_failed_component", "mqtt")):
        remove = getattr(server, name, None)
        if callable(remove):
            remove(arg)


async def _clear_after_last_attempt(database, server, mqtt):
    # An attempt already sent when the disconnect ran still gets its refusal,
    # within QIDI's 2 s CONNACK wait, and that sets the warning again.
    await asyncio.sleep(LAN_MODE_SETTLE)
    items = getattr(database, "config_items", None)
    lan_mode = items.get("general.lan_mode") if isinstance(items, dict) \
        else "1"
    if str(lan_mode) == "1" and not _mqtt_connected(mqtt):
        _clear_mqtt_failure(server)


async def _stop_mqtt_retries(database, server, mqtt):
    from moonraker.common import WebRequest
    try:
        # As database.py builds its MQTT connect request.
        await mqtt._handle_disconnect_request(WebRequest("", {}))
    except Exception:
        logging.exception("vo_moonraker_fixes: stopping QIDI's MQTT "
                          "retries for LAN-only mode failed")
        return
    _clear_mqtt_failure(server)
    asyncio.ensure_future(_clear_after_last_attempt(database, server, mqtt))
    logging.info("vo_moonraker_fixes: LAN-only mode on; QIDI's MQTT "
                 "retries stopped")


def _lan_mode_stops_mqtt(handler):
    async def _handle_config_update_request(self, web_request, *args,
                                            **kwargs):
        mqtt = None
        if _turns_lan_mode_on(web_request):
            server = getattr(self, "server", None)
            lookup = getattr(server, "lookup_component", None)
            mqtt = lookup("mqtt", None) if callable(lookup) else None
            if mqtt is not None and (
                    _mqtt_connected(mqtt) or not callable(
                        getattr(mqtt, "_handle_disconnect_request", None))):
                # Connected: QIDI's handler closes it.
                mqtt = None
        result = await handler(self, web_request, *args, **kwargs)
        if mqtt is not None and isinstance(result, dict) \
                and result.get("status") == "success":
            await _stop_mqtt_retries(self, self.server, mqtt)
        return result
    _handle_config_update_request._vo_config_update = handler
    return _handle_config_update_request


def apply_database(module):
    """Patch QIDI's moonraker.components.database after it is imported."""
    _imports()
    for component_class in vars(module).values():
        handler = vars(component_class).get("_handle_config_update_request") \
            if isinstance(component_class, type) else None
        if callable(getattr(handler, "_vo_config_update", None)):
            return True
        if inspect.iscoroutinefunction(handler):
            component_class._handle_config_update_request = \
                _lan_mode_stops_mqtt(handler)
            return True
    logging.info("vo_moonraker_fixes: LAN-only mode MQTT fix not applied; "
                 "Moonraker's database code differs from the version this "
                 "fix is for")
    return False


def _dbus_startup_bounded(component_init):
    async def component_init_(self, *args, **kwargs):
        self.__dict__["_vo_dbus_starting"] = True
        try:
            return await component_init(self, *args, **kwargs)
        finally:
            self.__dict__["_vo_dbus_starting"] = False
    component_init_._vo_dbus_startup = component_init
    return component_init_


def _dbus_call_bounded(send_request):
    async def send_request_(self, service, *args, **kwargs):
        call = send_request(self, service, *args, **kwargs)
        if not self.__dict__.get("_vo_dbus_starting"):
            return await call
        try:
            return await asyncio.wait_for(call, DBUS_STARTUP_CALL_TIMEOUT)
        except asyncio.TimeoutError:
            logging.info("vo_moonraker_fixes: %s did not answer Moonraker's "
                         "D-Bus check within %.0f s; Moonraker starts "
                         "without its answer", service,
                         DBUS_STARTUP_CALL_TIMEOUT)
            # As QIDI's send_request returns a call that failed.
            return {"error": "Low-level DBus call failed",
                    "details": "No answer within %.0f s"
                    % DBUS_STARTUP_CALL_TIMEOUT}
    send_request_._vo_dbus_call = send_request
    return send_request_


def apply_dbus(module):
    """Patch QIDI's moonraker.components.dbus_manager after it is
    imported."""
    _imports()
    component_class = getattr(module, "DbusManager", None)
    members = vars(component_class) \
        if isinstance(component_class, type) else {}
    component_init = members.get("component_init")
    send_request = members.get("send_request")
    if callable(getattr(send_request, "_vo_dbus_call", None)):
        return True
    if not inspect.iscoroutinefunction(component_init) \
            or not inspect.iscoroutinefunction(send_request):
        logging.info("vo_moonraker_fixes: D-Bus startup checks left "
                     "without a time limit; Moonraker's D-Bus code differs "
                     "from the version this fix is for")
        return False
    component_class.component_init = _dbus_startup_bounded(component_init)
    component_class.send_request = _dbus_call_bounded(send_request)
    return True


def apply(module):
    """Patch QIDI's moonraker.components.mqtt after it is imported."""
    _imports()
    component_class = getattr(module, "MQTTClient", None)
    if not isinstance(component_class, type) \
            or "eventloop" in vars(component_class) \
            or not callable(getattr(component_class, "_do_reconnect", None)):
        logging.info("vo_moonraker_fixes: MQTT TLS handshake left on the "
                     "event loop; Moonraker's MQTT code differs from the "
                     "version this fix is for")
        return False
    component_class.eventloop = _EventLoopAttribute()
    decrypt = vars(component_class).get("_qidiclient_decrypt_hex")
    if callable(decrypt) and not hasattr(decrypt, "_vo_decrypt"):
        component_class._qidiclient_decrypt_hex = \
            _decrypt_through_touchscreen_app(decrypt)
    return True


def _walks_in_thread(component_class):
    """Whether QIDI's walk uses only what this fix was reviewed with."""
    for name in FILE_LIST_THREAD_METHODS:
        code = getattr(vars(component_class).get(name), "__code__", None)
        if code is None or not set(code.co_names) <= FILE_LIST_THREAD_NAMES:
            return False
    return True


class _FileLists:
    """One root's server.files.list walks: the walk waiting to start, which
    every request that arrives before it starts shares, and when the last
    one ended and how long it took."""

    def __init__(self):
        self.waiting = None
        self.running = None
        self.ended = 0.
        self.took = 0.
        self.logged = None


async def _walk(component, root, lists, in_thread):
    running = lists.running
    if running is not None:
        await asyncio.wait([running])
    gap = min(FILE_LIST_GAP_MAX, FILE_LIST_GAP_FACTOR * lists.took)
    delay = lists.ended + gap - time.monotonic()
    if delay > 0:
        await asyncio.sleep(delay)
    # Requests from now on wait for the next walk, which reads after them.
    this = lists.running = lists.waiting
    lists.waiting = None
    start = time.monotonic()
    try:
        if in_thread:
            try:
                return await component.event_loop.run_in_thread(
                    component.get_file_list, root, True)
            except RuntimeError:
                # Moonraker added a reserved path while the walk read them,
                # as it does when Klipper connects; walk again here.
                pass
        return component.get_file_list(root, list_format=True)
    finally:
        end = time.monotonic()
        lists.took, lists.ended = end - start, end
        if lists.running is this:
            lists.running = None
        if lists.took >= FILE_LIST_SLOW and (
                lists.logged is None
                or end - lists.logged >= FILE_LIST_LOG_EVERY):
            lists.logged = end
            logging.info("vo_moonraker_fixes: listing <%s> took %.1f s; the "
                         "next waits %.1f s after it", root, lists.took,
                         min(FILE_LIST_GAP_MAX,
                             FILE_LIST_GAP_FACTOR * lists.took))


def _file_list_shared(handler, in_thread):
    async def _handle_filelist_request(self, web_request, *args, **kwargs):
        root = web_request.get_str('root', "gcodes")
        paths = getattr(self, "file_paths", None)
        if not isinstance(paths, dict) or root not in paths \
                or not callable(getattr(getattr(self, "event_loop", None),
                                        "run_in_thread", None)):
            return await handler(self, web_request, *args, **kwargs)
        roots = self.__dict__.setdefault("_vo_file_lists", {})
        lists = roots.setdefault(root, _FileLists())
        if lists.waiting is None:
            lists.waiting = asyncio.ensure_future(
                _walk(self, root, lists, in_thread))
        # A request that goes away leaves the walk to the others.
        return await asyncio.shield(lists.waiting)
    _handle_filelist_request._vo_file_list = handler
    return _handle_filelist_request


def apply_file_manager(module):
    """Patch QIDI's moonraker.components.file_manager.file_manager after it
    is imported."""
    _imports()
    component_class = getattr(module, "FileManager", None)
    members = vars(component_class) \
        if isinstance(component_class, type) else {}
    handler = members.get("_handle_filelist_request")
    if callable(getattr(handler, "_vo_file_list", None)):
        return True
    if not inspect.iscoroutinefunction(handler) \
            or not callable(members.get("get_file_list")):
        logging.info("vo_moonraker_fixes: file lists left as they are; "
                     "Moonraker's file manager differs from the version "
                     "this fix is for")
        return False
    in_thread = _walks_in_thread(component_class)
    component_class._handle_filelist_request = \
        _file_list_shared(handler, in_thread)
    logging.info("vo_moonraker_fixes: file lists shared and spaced%s",
                 ", walked off the event loop" if in_thread
                 else "; walked on the event loop, as Moonraker's file "
                 "manager differs from the version this fix is for")
    return True


class _Finder:
    """Patches one of QIDI's Moonraker modules once, when Moonraker imports
    it."""

    def __init__(self, module_name, patch):
        self.module_name = module_name
        self.patch = patch

    def find_spec(self, name, path=None, target=None):
        if name != self.module_name:
            return None
        sys.meta_path.remove(self)
        import importlib.util
        spec = importlib.util.find_spec(name)
        loader = getattr(spec, "loader", None)
        exec_module = getattr(loader, "exec_module", None)
        if exec_module is None:
            return spec

        def patched_exec_module(module):
            exec_module(module)
            try:
                self.patch(module)
            except Exception:
                import logging
                logging.exception("vo_moonraker_fixes: fix for %s failed",
                                  name)
        try:
            loader.exec_module = patched_exec_module
        except Exception:
            pass
        return spec


def install():
    installed = {finder.module_name for finder in sys.meta_path
                 if isinstance(finder, _Finder)}
    for module_name, patch in ((MQTT_MODULE, apply),
                               (DATABASE_MODULE, apply_database),
                               (DBUS_MODULE, apply_dbus),
                               (FILE_MANAGER_MODULE, apply_file_manager)):
        if module_name not in installed:
            sys.meta_path.insert(0, _Finder(module_name, patch))


install()
