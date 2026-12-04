# Background SAVE_CONFIG_QD for Valve Oil.
#
# QIDI's SAVE_CONFIG_QD writes pending SAVE_CONFIG values to printer.cfg without
# restarting. It re-reads and parses the whole include tree twice and runs
# `sync` on Klipper's main thread, which stalls Klipper for over two seconds at
# print start, longer than a heater holding a steady power can go without a
# refresh before its MCU shuts down.
#
# VO_SAVE_CONFIG_QD writes the same file in a background thread. The backup is
# a hard link and the new file replaces printer.cfg atomically, so a restart
# during the save always finds a complete printer.cfg. SAVE_CONFIG,
# SAVE_CONFIG_QD, and a second VO_SAVE_CONFIG_QD wait for a save in progress
# so two writers never replace printer.cfg at once.
#
# QIDI's SAVE_CONFIG writes the new printer.cfg without fsync: it renames
# printer.cfg to the dated backup, then renames the new file into its place.
# QIDI's image mounts / with `sync`, but Valve Oil's OS optimization takes that
# off, and ext4 then writes the new file's contents up to about 30 s after the
# rename. Since that rename doesn't replace an existing file, ext4 doesn't
# flush the contents first, so a power cut in that time leaves printer.cfg
# empty, as after input shaper calibration from the screen (M901). SAVE_CONFIG
# and SAVE_CONFIG_QD here flush printer.cfg and its folder after QIDI's handler
# has written them, before Klipper restarts.

import logging
import os
import threading
import time

import configfile

WAIT_INTERVAL = 0.05

# Module-level so a save started before a Klipper RESTART is still waited for
# afterwards; RESTART keeps imported modules.
_save_thread = None


class BackgroundSaveConfig:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.pconfig = self.printer.lookup_object("configfile")
        self.pending_owner = (self.pconfig.autosave
                              if hasattr(configfile, "ConfigAutoSave")
                              else self.pconfig)
        # Legacy Klipper populates status only after loading all extras.
        loaded = config.fileconfig
        self.saved_values = {s: dict(loaded.items(s)) for s in loaded.sections()}
        autosave = self.pconfig.autosave.fileconfig
        self.saved_autosave = {s: set(autosave.options(s))
                               for s in autosave.sections()}
        self.save_serial = self.finished_serial = 0
        self.persistence_uncertain = False
        for name in ("set", "remove_section"):
            setattr(self.pending_owner, name,
                    self._track_changes(getattr(self.pending_owner, name)))
        self._refresh_pending()
        for name in ("SAVE_CONFIG", "SAVE_CONFIG_QD"):
            original = self.gcode.register_command(name, None)
            if original is not None:
                self.gcode.register_command(
                    name, self._waiting(name, original),
                    desc="Overwrite config file (waits for a background save)")
        self.gcode.register_command(
            "VO_SAVE_CONFIG_QD", self.cmd_VO_SAVE_CONFIG_QD,
            desc="Save pending SAVE_CONFIG values without blocking Klipper")

    def _track_changes(self, original):
        def change(*args, **kwargs):
            result = original(*args, **kwargs)
            self._refresh_pending()
            return result
        return change

    def _refresh_pending(self):
        # Values read back from printer.cfg have each line stripped, as
        # configparser strips continuation lines, so compare them that way.
        # A saved autosave option missing from the current section counts
        # too, since saving would drop it from printer.cfg.
        current = self.pconfig.autosave.fileconfig
        pending = {}
        for section in set(self.saved_autosave).difference(current.sections()):
            pending[section] = None
        for section in current.sections():
            saved = self.saved_values.get(section, {})
            values = dict(current.items(section))
            changed = {key: value for key, value in values.items()
                       if _normal(value) != _normal(saved.get(key))}
            dropped = self.saved_autosave.get(section, set()).difference(values)
            if changed or dropped:
                pending[section] = values if dropped else changed
        self.pending_owner.status_save_pending = pending
        self.pending_owner.save_config_pending = (
            bool(pending) or self.persistence_uncertain)

    def _next_save(self):
        self.save_serial += 1
        return self.save_serial

    def _read_saved(self, pconfig, cfgname):
        api = _config_api(pconfig)
        regular, autosave = api.find_autosave(api.read(cfgname))
        saved = api.parse(regular, cfgname)
        values = {s: dict(saved.items(s)) for s in saved.sections()}
        autosave = api.parse(autosave, cfgname)
        for section in autosave.sections():
            values.setdefault(section, {}).update(autosave.items(section))
        return values, {s: set(autosave.options(s))
                        for s in autosave.sections()}

    def _finish_save(self, serial, saved):
        # A queued background completion can arrive after a newer native save.
        if serial <= self.finished_serial:
            return
        self.finished_serial = serial
        self.persistence_uncertain = saved is None
        if saved is not None:
            self.saved_values, self.saved_autosave = saved
        self._refresh_pending()

    def _waiting(self, name, original):
        def handler(gcmd):
            self._wait_for_save()
            serial = self._next_save()
            cfgname = self.printer.get_start_args()["config_file"]
            before = _file_id(cfgname)
            try:
                result = original(gcmd)
            except Exception:
                # A save refused before it wrote anything, such as for an
                # option that conflicts with an included file, leaves
                # printer.cfg as it was.
                if _file_id(cfgname) != before:
                    self._finish_save(serial, None)
                raise
            if _file_id(cfgname) == before:
                # Nothing to save, as with no pending sections.
                return result
            try:
                _fsync_saved(cfgname)
            except Exception as e:
                self._finish_save(serial, None)
                self._confirm_failed(gcmd.respond_raw, cfgname, e)
                return result
            if name == "SAVE_CONFIG":
                # Klipper restarts after this and reads printer.cfg again,
                # so holding the main loop to read it back costs no print.
                try:
                    saved = self._read_saved(self.pconfig, cfgname)
                except Exception as e:
                    self._finish_save(serial, None)
                    self._confirm_failed(gcmd.respond_raw, cfgname, e)
                else:
                    self._finish_save(serial, saved)
            else:
                self._confirm_in_background(serial, cfgname)
            return result
        return handler

    def _confirm_failed(self, respond, cfgname, e):
        logging.error("vo_background_save_config: confirming '%s' failed:"
                      " %s", cfgname, e)
        respond("!! Unable to confirm %s on storage: %s" % (cfgname, e))

    def _confirm_in_background(self, serial, cfgname):
        # QIDI's SAVE_CONFIG_QD already held the main loop to parse and write
        # printer.cfg, so the read-back runs in the save thread, which every
        # later save waits for.
        global _save_thread
        pconfig = self.pconfig
        def confirm():
            try:
                saved = self._read_saved(pconfig, cfgname)
            except Exception as e:
                error = e
                def failed(eventtime):
                    self._finish_save(serial, None)
                    self._confirm_failed(self.gcode.respond_raw, cfgname,
                                         error)
                self.reactor.register_async_callback(failed)
                return
            self.reactor.register_async_callback(
                lambda eventtime: self._finish_save(serial, saved))
        _save_thread = threading.Thread(target=confirm,
                                        name="vo-save-config-confirm")
        _save_thread.start()

    def _wait_for_save(self):
        while _save_thread is not None and _save_thread.is_alive():
            self.reactor.pause(self.reactor.monotonic() + WAIT_INTERVAL)

    def cmd_VO_SAVE_CONFIG_QD(self, gcmd):
        global _save_thread
        self._wait_for_save()
        pconfig = self.printer.lookup_object("configfile")
        if (not pconfig.autosave.fileconfig.sections()
                and not self.pending_owner.save_config_pending):
            return
        autosave_text = _config_api(pconfig).to_text(pconfig.autosave)
        cfgname = self.printer.get_start_args()["config_file"]
        serial = self._next_save()
        _save_thread = threading.Thread(
            target=self._save, args=(pconfig, autosave_text, cfgname, serial),
            name="vo-save-config")
        _save_thread.start()

    def _save(self, pconfig, autosave_text, cfgname, serial):
        start = time.monotonic()
        try:
            self._write(pconfig, autosave_text, cfgname)
            saved = self._read_saved(pconfig, cfgname)
        except Exception as e:
            logging.exception("VO_SAVE_CONFIG_QD failed")
            msg = "!! VO_SAVE_CONFIG_QD: unable to save config: %s" % (e,)
            def failed(eventtime):
                self._finish_save(serial, None)
                self.gcode.respond_raw(msg)
            self.reactor.register_async_callback(failed)
            return
        self.reactor.register_async_callback(
            lambda eventtime: self._finish_save(serial, saved))
        logging.info("VO_SAVE_CONFIG_QD: saved '%s' in %.3f s",
                     cfgname, time.monotonic() - start)

    def _write(self, pconfig, autosave_text, cfgname):
        # Same file contents and checks as QIDI's SAVE_CONFIG_QD, against a
        # snapshot of the pending values taken when the command ran.
        lines = [("#*# " + l).strip() for l in autosave_text.split("\n")]
        lines.insert(0, "\n" + configfile.AUTOSAVE_HEADER.rstrip())
        lines.append("")
        autosave_data = "\n".join(lines)
        api = _config_api(pconfig)
        data = api.read(cfgname)
        regular_data, _old_autosave = api.find_autosave(data)
        api.parse(regular_data, cfgname)
        autosave = api.parse(autosave_text, cfgname)
        regular_data = api.strip_duplicates(regular_data, autosave)
        included = api.parse(regular_data, cfgname)
        for section in autosave.sections():
            for option in autosave.options(section):
                if included.has_option(section, option):
                    raise configfile.error(
                        "SAVE_CONFIG section '%s' option '%s' conflicts with"
                        " included value" % (section, option))
        data = regular_data.rstrip() + autosave_data
        datestr = time.strftime("-%Y%m%d_%H%M%S")
        backup_name = cfgname + datestr
        temp_name = cfgname + "_autosave"
        if cfgname.endswith(".cfg"):
            backup_name = cfgname[:-4] + datestr + ".cfg"
            temp_name = cfgname[:-4] + "_autosave.cfg"
        logging.info("VO_SAVE_CONFIG_QD to '%s' (backup in '%s')",
                     cfgname, backup_name)
        with open(temp_name, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if os.path.lexists(backup_name):
            os.unlink(backup_name)
        os.link(cfgname, backup_name)
        os.replace(temp_name, cfgname)
        _fsync_path(os.path.dirname(os.path.abspath(cfgname)))


class _config_api:
    """PrinterConfig's save helpers, on both Klipper layouts: 0.14 moved them
    to ConfigFileReader and ConfigAutoSave and works on fileconfigs, older
    Klipper keeps them on PrinterConfig and works on ConfigWrappers. Parsed
    configs come back as fileconfigs either way."""

    def __init__(self, pconfig):
        reader_cls = getattr(configfile, "ConfigFileReader", None)
        if reader_cls is not None:
            reader, autosave = reader_cls(), pconfig.autosave
            self.to_text = lambda wrapper: reader.build_config_string(
                wrapper.fileconfig)
            self.read = reader.read_config_file
            self.find_autosave = autosave._find_autosave_data
            self.parse = reader.build_fileconfig_with_includes
            self.strip_duplicates = autosave._strip_duplicates
        else:
            self.to_text = pconfig._build_config_string
            self.read = pconfig._read_config_file
            self.find_autosave = pconfig._find_autosave_data
            self.parse = lambda data, filename: pconfig._build_config_wrapper(
                data, filename).fileconfig
            self.strip_duplicates = lambda data, fileconfig: \
                pconfig._strip_duplicates(data, _Wrapped(fileconfig))


class _Wrapped:
    def __init__(self, fileconfig):
        self.fileconfig = fileconfig


def _normal(value):
    if value is None:
        return None
    return "\n".join(line.strip() for line in str(value).split("\n"))


def _file_id(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _fsync_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_saved(cfgname):
    """Flush a printer.cfg that was renamed into place, and its folder."""
    path = os.path.abspath(cfgname)
    _fsync_path(path)
    _fsync_path(os.path.dirname(path))


def load_config(config):
    return BackgroundSaveConfig(config)
