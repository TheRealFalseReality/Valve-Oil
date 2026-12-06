# Spoolman spools for QIDI Box slots for Valve Oil.
#
# Moonraker's Spoolman integration charges extrusion to one active spool.
# This module keeps a spool for each Box slot, and for the external spool,
# in the saved variable vo_spoolman_spools, and makes the loaded slot's
# spool the active one whenever the slot QIDI records as loaded changes.
# A loaded slot without a spool makes no spool active, so its filament isn't
# charged to another slot's spool. With no spools or tags saved, the active
# spool is left alone, as without this module.
#
# Spool tags: vo_box_rfid reports each of QIDI's slot reads with the hash of
# the UID of the tag it accepted (USB Boxes on the Valve Oil Box firmware).
# The tag last read in each slot, and the spool each tag belongs to, are
# saved in vo_spoolman_tags. A spool given to a slot becomes its tag's spool.
# A tag read into a slot gives the slot its spool; a tag with no spool yet
# clears the slot's spool, so the spool that was there isn't charged for the
# new one, and the slot is listed as needing a spool. A read that finds no
# tag changes no spool, as untagged spools are told apart only by hand.
# A spool is in one slot at a time: giving it to a slot takes it off another.
#
# VO_SPOOLMAN_SLOT SLOT=<n> SPOOL=<id> sets a slot's spool; SPOOL=0 clears
# it. Without SLOT it sets the loaded slot's spool, which is how the
# installer's Moonraker patch passes on a spool picked in Fluidd. With no
# parameters it lists the spools.

import logging

SPOOLS_VARIABLE = "vo_spoolman_spools"
TAGS_VARIABLE = "vo_spoolman_tags"
EXTERNAL_SLOT = 16
SET_ACTIVE_METHOD = "spoolman_set_active_spool"
SLOT_READ_EVENT = "vo_box_rfid:slot_read"
CHECK_INTERVAL = 0.5
UNSET = object()


def slot_label(slot):
    """Name a slot the way the QIDI Box card does: slot 5 is 2B."""
    if slot == EXTERNAL_SLOT:
        return "External spool"
    return "%d%s" % (slot // 4 + 1, "ABCD"[slot % 4])


def _slot_number(value):
    if isinstance(value, str) and value.startswith("slot") \
            and value[4:].isdigit():
        number = int(value[4:])
        if 0 <= number <= EXTERNAL_SLOT:
            return number
    return None


def _spool_id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


class Spoolman:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.webhooks = self.printer.lookup_object("webhooks")
        self.synced = UNSET
        self.timer = None
        self.gcode.register_command(
            "VO_SPOOLMAN_SLOT", self.cmd_VO_SPOOLMAN_SLOT,
            desc="Set or list the Spoolman spool for each QIDI Box slot")
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(SLOT_READ_EVENT, self._slot_read)

    def _ready(self):
        self.timer = self.reactor.register_timer(self._check,
                                                 self.reactor.NOW)

    # ----------------------------------------------------------------- state
    def _variables(self):
        save_vars = self.printer.lookup_object("save_variables", None)
        return getattr(save_vars, "allVariables", None) or {}

    def spools(self):
        """Saved spools by slot number, ignoring anything malformed."""
        saved = self._variables().get(SPOOLS_VARIABLE)
        spools = {}
        if isinstance(saved, dict):
            for key, spool in saved.items():
                slot = _slot_number(key)
                if slot is not None and _spool_id(spool):
                    spools[slot] = spool
        return spools

    def tags(self):
        """(spool by tag, tag by slot number) from the saved tags. A slot's
        tag is "" after a read that found none."""
        saved = self._variables().get(TAGS_VARIABLE)
        saved = saved if isinstance(saved, dict) else {}
        links, slots = {}, {}
        if isinstance(saved.get("links"), dict):
            for tag, spool in saved["links"].items():
                if isinstance(tag, str) and tag and _spool_id(spool):
                    links[tag] = spool
        if isinstance(saved.get("slots"), dict):
            for key, tag in saved["slots"].items():
                slot = _slot_number(key)
                if slot is not None and slot != EXTERNAL_SLOT and isinstance(tag, str):
                    slots[slot] = tag
        return links, slots

    def _save_variable(self, name, value):
        save_vars = self.printer.lookup_object("save_variables")
        gcmd = self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)})
        save_vars.cmd_SAVE_VARIABLE(gcmd)

    def _save(self, spools, tags=None):
        old_spools = self.spools()
        if spools != old_spools:
            self._save_variable(SPOOLS_VARIABLE, dict(
                ("slot%d" % slot, spool) for slot, spool in sorted(spools.items())))
        if tags is not None and tags != self.tags():
            links, slots = tags
            self._save_variable(TAGS_VARIABLE, {
                "links": dict(sorted(links.items())),
                "slots": dict(("slot%d" % slot, tag) for slot, tag in sorted(slots.items()))})

    def loaded_slot(self):
        """The slot QIDI records as feeding the toolhead, or None."""
        variables = self._variables()
        if variables.get("enable_box") != 1:
            return EXTERNAL_SLOT
        if self.printer.lookup_object("box_extras", None) is None:
            return EXTERNAL_SLOT
        # box_extras reports the saved last_load_slot as loaded_slot; read
        # it directly instead of building box_extras' whole status twice a
        # second.
        return _slot_number(variables.get("last_load_slot", "slot16"))

    def needs_spool(self, spools=None, tags=None):
        """Slots holding a tag that belongs to no spool, with no spool given,
        while any slot has a spool or any tag belongs to one."""
        spools = self.spools() if spools is None else spools
        links, slots = self.tags() if tags is None else tags
        if not spools and not links:
            return []
        return sorted(slot for slot, tag in slots.items()
                      if tag and tag not in links and slot not in spools)

    # ------------------------------------------------------------ following
    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            self.sync()
        except Exception:
            logging.exception("vo_spoolman: spool sync failed")
        return eventtime + CHECK_INTERVAL

    def sync(self):
        spools = self.spools()
        if not spools and not self.tags()[0]:
            self.synced = UNSET
            return
        slot = self.loaded_slot()
        if slot is None:
            return
        spool = spools.get(slot)
        if self.synced == (slot, spool):
            return
        try:
            self.webhooks.call_remote_method(SET_ACTIVE_METHOD,
                                             spool_id=spool)
        except self.printer.command_error:
            # Moonraker isn't connected or has no [spoolman] section; try
            # again on the next check.
            return
        self.synced = (slot, spool)
        logging.info("vo_spoolman: %s loaded, active spool %s",
                     slot_label(slot), spool)

    def _give(self, spools, slot, spool):
        """Give SPOOL to SLOT, taking it off any other slot; returns the
        slots it was taken off."""
        moved = sorted(other for other, held in spools.items()
                       if held == spool and other != slot)
        for other in moved:
            del spools[other]
        spools[slot] = spool
        return moved

    def _slot_read(self, slot, tag):
        """vo_box_rfid's report of QIDI's read of SLOT: the accepted tag's
        hash, or None."""
        try:
            message = self._apply_read(slot, tag)
        except Exception:
            logging.exception("vo_spoolman: slot %s's tag read failed", slot_label(slot))
            return
        if message:
            self.gcode.respond_info(message)
        logging.info("vo_spoolman: %s read %s%s", slot_label(slot),
                     "tag %s" % (tag,) if tag else "no tag",
                     "; %s" % (message,) if message else "")
        self.sync()

    def _apply_read(self, slot, tag):
        if not isinstance(slot, int) or not 0 <= slot < EXTERNAL_SLOT:
            return None
        spools = self.spools()
        links, slots = self.tags()
        previous = slots.get(slot)
        tag = tag if isinstance(tag, str) and tag else ""
        for other in [other for other, held in slots.items() if tag and held == tag]:
            slots[other] = ""
        slots[slot] = tag
        message = None
        if not tag:
            pass
        elif tag in links:
            spool = links[tag]
            if spools.get(slot) != spool:
                moved = self._give(spools, slot, spool)
                message = "Spoolman: %s is spool %d, from its tag%s." % (
                    slot_label(slot), spool,
                    "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        elif tag == previous and slot in spools:
            # The same tag read again in a slot given its spool before tags
            # were followed: it's that spool's tag.
            links[tag] = spools[slot]
        elif slot in spools:
            message = ("Spoolman: %s has a spool with a new tag, so it's no longer spool %d. "
                       "Choose its spool with Change spool, or VO_SPOOLMAN_SLOT SLOT=%d SPOOL=<id>."
                       % (slot_label(slot), spools.pop(slot), slot))
        elif spools or links:
            message = ("Spoolman: %s has a spool with a new tag. Choose its spool with Change spool, "
                       "or VO_SPOOLMAN_SLOT SLOT=%d SPOOL=<id>." % (slot_label(slot), slot))
        self._save(spools, (links, slots))
        return message

    def get_status(self, eventtime):
        slot = self.loaded_slot()
        spools = self.spools()
        return {
            "loaded_slot": None if slot is None else "slot%d" % slot,
            "spools": dict(("slot%d" % slot, spool)
                           for slot, spool in spools.items()),
            "needs_spool": ["slot%d" % slot for slot in self.needs_spool(spools)],
        }

    # -------------------------------------------------------------- command
    def cmd_VO_SPOOLMAN_SLOT(self, gcmd):
        spools = self.spools()
        if gcmd.get_int("RESET", 0, minval=0, maxval=1):
            self._save({}, ({}, {}))
            self.sync()
            gcmd.respond_info("Spoolman: cleared every slot's spool and "
                              "every tag's spool. The active spool no "
                              "longer follows the loaded slot.")
            return
        spool = gcmd.get_int("SPOOL", None, minval=0)
        if spool is None:
            gcmd.respond_info(self._listing(spools))
            return
        slot = gcmd.get_int("SLOT", None, minval=0, maxval=EXTERNAL_SLOT)
        if slot is None:
            slot = self.loaded_slot()
            if slot is None:
                raise gcmd.error("Spoolman: no slot is recorded as loaded; "
                                 "name one with SLOT=")
        links, slots = self.tags()
        if spool:
            moved = self._give(spools, slot, spool)
            tag = slots.get(slot)
            if tag:
                for other in [t for t, held in links.items() if held == spool]:
                    del links[other]
                links[tag] = spool
            message = "Spoolman: %s is spool %d%s." % (
                slot_label(slot), spool,
                "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        else:
            spools.pop(slot, None)
            message = "Spoolman: %s has no spool." % (slot_label(slot),)
        self._save(spools, (links, slots))
        self.sync()
        gcmd.respond_info(message)

    def _listing(self, spools):
        links, slots = self.tags()
        waiting = self.needs_spool(spools, (links, slots))
        if not spools and not waiting:
            return ("Spoolman: no slot has a spool, so the active spool "
                    "doesn't follow the loaded slot. Set one with "
                    "VO_SPOOLMAN_SLOT SLOT=<n> SPOOL=<id>.")
        lines = ["Spoolman spools:"]
        for slot in sorted(set(spools) | set(waiting)):
            if slot in spools:
                tagged = links.get(slots.get(slot)) == spools[slot]
                lines.append("%s: spool %d%s" % (slot_label(slot), spools[slot],
                                                 ", from its tag" if tagged else ""))
            else:
                lines.append("%s: a new tag, no spool yet" % (slot_label(slot),))
        loaded = self.loaded_slot()
        if loaded is not None:
            spool = spools.get(loaded)
            lines.append("Loaded: %s, %s" % (
                slot_label(loaded),
                "spool %d" % spool if spool else "no spool"))
        methods = getattr(self.webhooks, "_remote_methods", None)
        if isinstance(methods, dict) and SET_ACTIVE_METHOD not in methods:
            lines.append("Moonraker's Spoolman integration isn't connected; "
                         "add [spoolman] to moonraker.conf.")
        return "\n".join(lines)


def load_config(config):
    return Spoolman(config)
