# Automatic retraction for the nozzles of a Prusa INDX
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# A nozzle that is hot and full oozes: on the bed when it is probed, in
# its dock, on the way.  Prusa's firmware keeps the nozzle of a tool
# that is not printing empty ("auto retract", src/feature/auto_retract
# and src/feature/filament_tracker): it knows for every tool how far
# its filament is pulled back, pulls it back by 8mm after a print, a
# purge or a load and before the bed is probed, and pushes it forth
# again before the next extrusion.  This is that.
#
#   [indx_auto_retract]
#
#   INDX_AUTO_RETRACT [PARK=0]  pull the filament of the tool in the
#                     head back (M1705 [N] of Prusa's firmware): hot,
#                     over the waste bin unless PARK=0, +8, -8, +1, -1
#   INDX_RETRACT_FOR_PROBING    before the bed is probed: a nozzle that
#                     is known to be full is heated, its filament
#                     pulled back, and cooled down again
#   SET_INDX_RETRACTED TOOL=<n> DISTANCE=<mm> | UNKNOWN=1
#   INDX_AUTO_RETRACT_STATUS
#
# The state file is written when the printer pulls filament back or
# pushes it forth itself, at a tool change, and when g-code comes to
# rest after moves that were followed; in between it says "not known"
# for the tool in the head, which is what a klippy that is stopped then
# starts with.
#
# What is kept for a tool: how far its filament is back from the tip of
# the nozzle (or that this is not known), and whether the printer is to
# push it forth before the next extrusion.  It is, after a retraction
# of its own and for one that an earlier print left: a slicer restores
# what its own g-code pulled back (the "G27 ... R8" of a tool change),
# but only within the print that did it.
import json, logging, os
from . import soft_cancel

# The retraction that counts as "retracted" (AutoRetract::
# full_retract_distance of an INDX head)
FULL_RETRACT = 8.
# Prusa's sequence for it (standard_ramming_sequence_indx.cpp): mm and
# mm/s.  What is pushed forth leaves the nozzle, so this is 8mm back.
RETRACT_SEQUENCE = ((8., 8.), (-8., 80.), (1., 24.), (-1., 24.))
# standard_feedrates_indx.cpp (mm/s)
RETRACT_SPEED = 40.
DERETRACT_SPEED = 15.
# Before probing: a nozzle with less than this pulled back is not empty
# (prepare_for_nozzle_cleaning of probe.cpp)
PROBING_MIN_RETRACT = 5.
# Filament that went this far forth fills a nozzle, whatever was pulled
# back before
KNOWN_AFTER = 25.
# Where the nozzle cleaner purges (the Y of its sequences)
PURGE_Y = 87.
# A nozzle is at a temperature when it gets there, or stays this close
# below it for this long; one that cools down may end this much above
# (as in indx_nozzle_cleaner.py)
TEMP_WINDOW = 1.
TEMP_RESIDENCY_TIME = 5.
TEMP_TOLERANCE = 3.
TEMP_TIMEOUT = 600.

class IndxAutoRetract:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.gcode = printer.lookup_object('gcode')
        self.changer = printer.load_object(config, 'indx_toolchanger')
        self.tool_count = self.changer.tool_count
        # The temperature for a tool whose filament is not known
        self.default_temp = config.getfloat('default_temp', 215., above=0.)
        config_dir = os.path.dirname(
            printer.get_start_args().get('config_file', ''))
        self.state_file = os.path.expanduser(config.get(
            'state_file', os.path.join(config_dir, 'indx_auto_retract.state')))
        if printer.get_start_args().get('debugoutput') is not None:
            self.state_file = None
        # Per tool: mm back from the tip (None: not known), whether to
        # push that forth before the next extrusion, and what a tool
        # with an unknown distance has extruded since
        self.retracted = [None] * self.tool_count
        self.auto = [False] * self.tool_count
        # How much of that g-code pulled back after the printer had: it
        # pushes that forth again itself (the 1mm of a pause and of the
        # resume that follows it)
        self.by_gcode = [0.] * self.tool_count
        # (where its filament is from where it was when that became
        # unknown, and the furthest it has been forth since)
        self.unknown_net = [0.] * self.tool_count
        self.unknown_peak = [0.] * self.tool_count
        # Tools whose distance changed since it was written, and whether the
        # last write failed: what is in the file is older then
        self.dirty = set()
        self.is_unsaved = False
        # How often the sequence ran with the nozzle in the waste bin:
        # what it pushes forth is in the bin then (for its count)
        self.bin_rams = 0
        self._read_state()
        self.changer.set_auto_retract(self)
        printer.register_event_handler("klippy:ready", self._new_job)
        printer.register_event_handler("virtual_sdcard:reset_file",
                                       self._handle_reset_file)
        printer.register_event_handler("indx_toolchanger:host_print",
                                       self._handle_host_print)
        printer.register_event_handler("klippy:disconnect", self.save)
        # (once g-code has come to rest: after a move by hand, at the
        # end of a print)
        printer.register_event_handler("idle_timeout:ready",
                                       self._handle_idle)
        for cmd in ("INDX_AUTO_RETRACT", "INDX_RETRACT_FOR_PROBING",
                    "SET_INDX_RETRACTED", "INDX_AUTO_RETRACT_STATUS",
                    "M1705"):
            self.gcode.register_command(
                cmd, getattr(self, "cmd_" + cmd),
                desc=getattr(self, "cmd_" + cmd + "_help", None))
    def _error(self, msg):
        return self.printer.command_error(msg)

    # Stored state.  A distance that is followed move by move is not
    # written with every move: the file says "not known" for such a
    # tool until the next occasion (a tool change, the end of a print).
    def _read_state(self):
        if self.state_file is None:
            return
        try:
            with open(self.state_file) as f:
                data = json.load(f)
            retracted, auto = data['retracted'], data['auto']
            for tool in range(min(self.tool_count, len(retracted))):
                dist = retracted[tool]
                if dist is not None:
                    dist = max(0., float(dist))
                self.retracted[tool] = dist
                self.auto[tool] = bool(dist and auto[tool])
        except FileNotFoundError:
            # First start
            pass
        except OSError as e:
            # (no first start: the next write would be over what is in there)
            raise self.printer.config_error("Unable to read %s: %s"
                                            % (self.state_file, str(e)))
        except (ValueError, KeyError, TypeError, IndexError):
            logging.exception("%s: unable to read %s", self.name,
                              self.state_file)
            self.retracted = [None] * self.tool_count
            self.auto = [False] * self.tool_count
    def _write_state(self, unknown=()):
        if self.state_file is None:
            return
        retracted = [None if tool in unknown else dist
                     for tool, dist in enumerate(self.retracted)]
        tmpname = self.state_file + ".tmp"
        try:
            with open(tmpname, "w") as f:
                json.dump({'retracted': retracted, 'auto': self.auto}, f)
                f.flush()
                os.fsync(f.fileno())
            os.rename(tmpname, self.state_file)
            self.is_unsaved = False
        except (IOError, OSError):
            self.is_unsaved = True
            logging.exception("%s: unable to write %s", self.name,
                              self.state_file)
    def save(self):
        if self.dirty or self.is_unsaved:
            self.dirty.clear()
            self._write_state()
    def _handle_idle(self, print_time):
        self.save()
    def _set(self, tool, dist, auto, save=True, by_gcode=0.):
        self.retracted[tool] = dist
        self.auto[tool] = bool(auto and dist)
        self.by_gcode[tool] = by_gcode if self.auto[tool] else 0.
        self.unknown_net[tool] = self.unknown_peak[tool] = 0.
        if save:
            self.dirty.discard(tool)
            self._write_state(self.dirty)
        elif tool not in self.dirty:
            self.dirty.add(tool)
            self._write_state(self.dirty)
    # What an earlier print (or a session of klippy) left pulled back is
    # the printer's to push forth
    def _new_job(self):
        for tool, dist in enumerate(self.retracted):
            if dist:
                self.auto[tool] = True
        self.by_gcode = [0.] * self.tool_count
        self.dirty.clear()
        self._write_state()
    # A new print is a file that is loaded, but not while a host prints
    # (a retraction of that print is its own to undo) ...
    def _handle_reset_file(self):
        if self.changer.current_job(fresh=False)[1] != "host":
            self._new_job()
    # ... or one of a host, but not while a file prints or is paused.  It
    # begins when its host says so (HOST_PRINT); one that is only seen by
    # its moves has pushed forth and pulled back by then, so what is left
    # of the one before is taken over when that one ends.
    def _handle_host_print(self, state, marked=False):
        if ((marked or state == "end")
            and self.changer.current_job(fresh=False)[1] != "file"):
            self._new_job()

    # Called by the tool changer for every move of the extruder that
    # g-code makes.  Before the move: what the printer pulled back is
    # pushed forth first.  What g-code pulled back after that is left to
    # it: the move that comes is the one that pushes it forth (a print
    # that is paused before its first extrusion after a purge, and goes
    # on: without this the 1mm of the resume would leave the nozzle).
    def prepare_move(self, delta_e):
        tool = self.changer.tool
        if tool is None or delta_e <= 0.:
            return
        if self.retracted[tool] and self.auto[tool]:
            self._deretract(tool, keep=self.by_gcode[tool])
    # ... and once the move is made (one that is refused moves nothing):
    # the filament is followed.  own: a move that the printer made by
    # itself (the lock of a nozzle that is tightened, forth and back): it
    # is not g-code's to undo.
    def note_move(self, delta_e, own=False):
        tool = self.changer.tool
        if tool is None or not delta_e:
            return
        dist = self.retracted[tool]
        if dist is None:
            # A nozzle is full once its filament has been further forth
            # by more than could have been pulled back - and what was
            # pulled back since then is known as well
            net = self.unknown_net[tool] + delta_e
            peak = max(self.unknown_peak[tool], net)
            self.unknown_net[tool], self.unknown_peak[tool] = net, peak
            if peak >= KNOWN_AFTER:
                self._set(tool, peak - net, False, save=False)
        elif delta_e < 0.:
            by_gcode = self.by_gcode[tool]
            if not own:
                by_gcode -= delta_e
            self._set(tool, dist - delta_e, self.auto[tool], save=False,
                      by_gcode=by_gcode)
        elif dist:
            dist = max(0., dist - delta_e)
            self._set(tool, dist, self.auto[tool], save=False,
                      by_gcode=min(self.by_gcode[tool], dist))
    def _max_speed(self):
        return self.changer.extruder.max_e_velocity
    # A move of the motor alone.  The lock of a nozzle that was just
    # picked is only tight after some extrusion: before the motor turns
    # back it is tightened, as the tool changer does it ahead of a
    # retraction of g-code (which is noted as filament that moved), and
    # what goes forth here counts for it.
    def _tighten_lock(self):
        changer = self.changer
        if changer.finish_lock:
            changer._track_extrusion(changer.toolhead.get_position()[3] - 1.)
    def _move(self, dist, speed):
        changer = self.changer
        if dist < 0.:
            self._tighten_lock()
        changer._enable_lock_motor()
        changer._lock_move(dist, min(speed, self._max_speed()))
        # (filament of the spool: a ram that pushes it out and back, and
        # what pushes it forth again)
        changer.count_fed(dist)
        if dist > 0.:
            changer.note_extruded(dist)
    # keep: mm that stay pulled back, for g-code to push forth
    def _deretract(self, tool, keep=0.):
        if not self.changer.heater.can_extrude:
            # (the move that follows is refused, or is not one of
            # filament)
            return
        keep = min(keep, self.retracted[tool])
        if self.retracted[tool] > keep:
            self._move(self.retracted[tool] - keep, DERETRACT_SPEED)
        self._set(tool, keep, False, save=False)

    # Temperatures
    def _filament(self, tool):
        filaments = self.printer.lookup_object('filaments', None)
        if filaments is None:
            return None
        loaded = filaments.get_status(self.reactor.monotonic())['loaded']
        if tool >= len(loaded) or not filaments.known(loaded[tool]):
            return None
        return filaments.params(loaded[tool])
    def _set_temp(self, temp):
        self.printer.lookup_object('heaters').set_temperature(
            self.changer.heater, temp)
    def _wait_temp(self, target, cooling=False):
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        heater = self.changer.heater
        near_since = None
        endtime = self.reactor.monotonic() + TEMP_TIMEOUT
        while not self.printer.is_shutdown():
            soft_cancel.check_abort(self.printer)
            now = self.reactor.monotonic()
            temp, heater_target = heater.get_temp(now)
            if cooling:
                if temp <= target + TEMP_TOLERANCE:
                    return
            elif temp >= target:
                return
            elif not heater_target:
                # (a lost nozzle, for one - and this wait holds up what
                # has to be done about it)
                raise self._error("The INDX head's heater was turned off while"
                                  " the nozzle was heating")
            elif temp < target - TEMP_WINDOW:
                near_since = None
            elif near_since is None:
                near_since = now
            elif now >= near_since + TEMP_RESIDENCY_TIME:
                return
            if now > endtime:
                raise self._error("The nozzle isn't reaching %.0fC"
                                  % (target,))
            self.reactor.pause(now + 0.25)
    def _heat_for(self, tool):
        # Returns the target to go back to
        heater = self.changer.heater
        target = heater.get_temp(self.reactor.monotonic())[1]
        filament = self._filament(tool)
        temp = self.default_temp
        if filament is not None:
            temp = float(filament['nozzle'])
        temp = max(temp, target)
        self._set_temp(temp)
        try:
            self._wait_temp(temp)
        except Exception:
            # (the callers put the target back only for what follows a
            # wait that came to its end)
            self._restore_temp(target)
            raise
        return target

    def _restore_temp(self, target):
        if self.printer.is_shutdown():
            return
        heater = self.changer.heater
        if heater.get_temp(self.reactor.monotonic())[1]:
            # (a heater that was turned off meanwhile stays off)
            self._set_temp(target)
    # Pull the filament of the tool in the head back, as after a print
    # (AutoRetract::maybe_retract_from_nozzle)
    def retract_from_nozzle(self, park=True):
        changer = self.changer
        tool = changer.tool
        if tool is None:
            return
        dist = self.retracted[tool]
        if dist is not None and dist >= FULL_RETRACT:
            self._set(tool, dist, True, by_gcode=self.by_gcode[tool])
            return
        filament = self._filament(tool)
        if filament is not None and filament['is_flexible']:
            # (it might get tangled in the extruder)
            return
        cleaner = self.printer.lookup_object('indx_nozzle_cleaner', None)
        parked = False
        if park and cleaner is not None and not cleaner.is_inside_bin():
            # What the sequence pushes out belongs in the waste bin
            cleaner._check_homed()
            cleaner._approach()
            cleaner.run_sequence('enter_cleaner')
            # (where a purge is made)
            self.gcode.run_script_from_command("G750 Y%.1f F21000"
                                               % (PURGE_Y,))
            parked = True
        changer.toolhead.wait_moves()
        try:
            self._retract_hot(tool, dist, cleaner)
        except self.printer.command_error:
            # (a nozzle that was taken into the bin for this is not left
            # there, where a jog from a console would begin)
            if parked:
                cleaner.leave_after_error()
            raise
        if parked:
            cleaner._leave()
    # ... at the temperature of its filament, which has its target back
    # afterwards
    def _retract_hot(self, tool, dist, cleaner):
        target = self._heat_for(tool)
        try:
            if dist and self.auto[tool]:
                self._deretract(tool)
            for step, speed in RETRACT_SEQUENCE:
                self._move(step, speed)
            self._set(tool, FULL_RETRACT, True)
            # (WastebinWatcher::account_ramming)
            if cleaner is not None and cleaner.is_inside_bin():
                self.bin_rams += 1
        finally:
            self._restore_temp(target)
    # Before the bed is probed (prepare_for_nozzle_cleaning,
    # AutoRetract::ensure_retracted_no_ramming): a nozzle that is known
    # to be full is emptied, at the temperature of its filament.  One
    # whose state is not known is left alone.
    def retract_for_probing(self):
        changer = self.changer
        tool = changer.tool
        if tool is None:
            return
        dist = self.retracted[tool]
        if dist is None or dist >= PROBING_MIN_RETRACT:
            return
        filament = self._filament(tool)
        if filament is not None and filament['is_flexible']:
            return
        changer.toolhead.wait_moves()
        target = self._heat_for(tool)
        try:
            # (a lock that is tightened first leaves the filament a
            # little back by itself)
            self._tighten_lock()
            dist = self.retracted[tool]
            if dist < FULL_RETRACT:
                self._move(-(FULL_RETRACT - dist), RETRACT_SPEED)
            self._set(tool, max(dist, FULL_RETRACT), True)
        finally:
            self._restore_temp(target)
        if target:
            # Back to where it was, with the print fan to speed it up
            fan = self.printer.lookup_object('fan', None)
            speed = None
            if fan is not None:
                speed = fan.get_status(self.reactor.monotonic())['speed']
                fan.fan.set_speed_from_command(1.)
            try:
                self._wait_temp(target, cooling=True)
            finally:
                if fan is not None and not self.printer.is_shutdown():
                    fan.fan.set_speed_from_command(speed)

    cmd_INDX_AUTO_RETRACT_help = (
        "Pull the filament of the tool in the INDX head back from the"
        " nozzle")
    def cmd_INDX_AUTO_RETRACT(self, gcmd):
        self.changer._check_usable()
        self.retract_from_nozzle(park=bool(gcmd.get_int('PARK', 1)))
    def cmd_M1705(self, gcmd):
        # (N: not over the waste bin)
        self.changer._check_usable()
        self.retract_from_nozzle(
            park='N' not in gcmd.get_command_parameters())
    cmd_INDX_RETRACT_FOR_PROBING_help = (
        "Empty the nozzle of the tool in the INDX head before the bed is"
        " probed, if it is known to be full")
    def cmd_INDX_RETRACT_FOR_PROBING(self, gcmd):
        self.changer._check_usable()
        self.retract_for_probing()
    cmd_SET_INDX_RETRACTED_help = (
        "Set how far a tool's filament is pulled back from its nozzle")
    def cmd_SET_INDX_RETRACTED(self, gcmd):
        tool = gcmd.get_int('TOOL', minval=0, maxval=self.tool_count - 1)
        if gcmd.get_int('UNKNOWN', 0):
            self._set(tool, None, False)
            return
        dist = gcmd.get_float('DISTANCE', minval=0.)
        self._set(tool, dist, bool(gcmd.get_int('AUTO', 1)))
    cmd_INDX_AUTO_RETRACT_STATUS_help = (
        "Report how far the filament of each tool is pulled back")
    def cmd_INDX_AUTO_RETRACT_STATUS(self, gcmd):
        lines = ["Filament pulled back from the nozzle:"]
        for tool, dist in enumerate(self.retracted):
            if dist is None:
                lines.append("tool %d: unknown" % (tool,))
            else:
                lines.append("tool %d: %.1fmm%s" % (
                    tool, dist, ", pushed back in before the next extrusion"
                    if self.auto[tool] else ""))
        gcmd.respond_info("\n".join(lines))
    # How far the filament of a tool is back at least: where the distance
    # is not known, from the furthest that it was forth since
    def _get_back(self, tool):
        if self.retracted[tool] is not None:
            return self.retracted[tool]
        return self.unknown_peak[tool] - self.unknown_net[tool]
    def get_status(self, eventtime):
        return {'retracted': list(self.retracted), 'auto': list(self.auto),
                'by_gcode': list(self.by_gcode),
                'back_at_least': [self._get_back(tool)
                                  for tool in range(self.tool_count)],
                'bin_rams': self.bin_rams}

def load_config(config):
    return IndxAutoRetract(config)
