# The filtration fan of the chamber of a Prusa Core One
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# Some filaments give off fumes that a filter is to take out of the
# chamber (ASA, ABS, PC, HIPS, PP, TPU: "filtration" of [filaments]).
# Prusa's firmware runs the fan of the filter for them
# (src/feature/chamber_filtration/chamber_filtration.cpp):
#   - while a nozzle is hot that has such a filament - hotter than its
#     preheat temperature by 5C, or within 5C of its nozzle temperature,
#     and never at 70C or less;
#   - from then on until the print ends, also while no nozzle is hot for
#     a moment (a tool change, a pause);
#   - for 10 minutes after that.
# M148 ends what this print was filtered for at once (in Prusa's
# firmware the fan goes on for the 10 minutes).
# Both at 40%, whether the filament is printed or only loaded.  This is
# that.  It also counts the hours that the filter has run (Prusa rates
# its filter for 600) and says when it is due: all the time that a fan of
# it runs, also when that is to cool the chamber or was set by hand -
# the air goes through the filter then as well.  (Prusa's firmware counts
# the filtration alone.)
#
#   [chamber_filtration]
#   fans: fan_generic filtration_fan
#   #print_speed: 0.4
#   #after_print_speed: 0.4
#   #after_print_time: 600
#   #always: False
#   #heater: extruder
#   #filter_life: 600
#   #filter_warning: 100
#
#   M147    filter for the rest of this print whatever the filament is
#   M148    do not filter for the rest of this print
#   CHAMBER_FILTRATION [ALWAYS=<0|1>]   say how it stands
#   CHAMBER_FILTER_CHANGED              a new filter: count from 0
#
# "This print" is the one that runs or is paused - of a file, or one
# that a host streams line by line (which [indx_toolchanger] knows of) -
# and without one the next one.
#
# always: True filters for every filament.  The hours are kept in the
# file of [save_variables], if there is one.
#
# A printer with Prusa's advanced filtration has one fan for both, the
# filter and the cooling of the chamber: name it in [chamber_cooling] as
# well.  It then gets the more of what the two want.  While it filters,
# what SET_FAN_SPEED sets is overwritten within a second; when it does
# not, the fan is left alone.  A [chamber_protection] comes before both.
import logging

CHECK_INTERVAL = 1.
COLD_TEMP = 70.
TEMP_MARGIN = 5.
# The longest time after a print (max_post_print_filtration_time_min)
MAX_AFTER_PRINT = 90. * 60.
# The hours of the filter are written this often while it runs
SAVE_INTERVAL = 600.
VARIABLE = "chamber_filter_seconds"
# For a filament that nothing is known of (the defaults of [filaments])
DEFAULT_PARAMS = {'preheat': 170., 'nozzle': 215., 'filtration': False}

# Whether a nozzle gives off fumes (ChamberFiltration::needs_filtration).
# override: True (M147), False (M148) or None
def needs_filtration(temp, params, always, override):
    if override is False or temp <= COLD_TEMP:
        return False
    hot = (temp > params['preheat'] + TEMP_MARGIN
           or temp >= params['nozzle'] - TEMP_MARGIN)
    return bool(hot and (params['filtration'] or always or override))

# What the fan is to do, from one check to the next (ChamberFiltration::
# step)
class FiltrationRule:
    def __init__(self, print_speed, after_speed, after_time):
        self.print_speed = print_speed
        self.after_speed = after_speed
        self.after_time = after_time
        self.reset()
    def reset(self):
        # The print that needed the filter, and when it was needed last
        self.job = None
        self.last_need = None
        # ... in which print that was (None: in none), and when it was
        # needed last before that print
        self.need_job = None
        self.need_before = None
        self.state = "off"
    # job: what tells one print from another, None without a print
    def step(self, now, job, needed, override):
        if job is None or override is False:
            self.job = None
            if job is not None and self.need_job == job:
                # (the time after a print before this one goes on)
                self.last_need, self.need_before = self.need_before, None
                self.need_job = None
        elif needed:
            self.job = job
        elif self.job != job:
            self.job = None
        if needed or self.job is not None:
            if job != self.need_job:
                self.need_job, self.need_before = job, self.last_need
            self.last_need = now
            self.state = "filtering"
            return self.print_speed
        if (self.last_need is not None and self.after_time
            and now - self.last_need <= self.after_time):
            self.state = "after"
            return self.after_speed
        self.last_need = self.need_job = self.need_before = None
        self.state = "off"
        return 0.

class ChamberFiltration:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.name = config.get_name()
        self.fan_names = [n.strip() for n in config.getlist('fans')]
        if not self.fan_names:
            raise config.error("%s: fans names no fan" % (self.name,))
        self.rule = FiltrationRule(
            config.getfloat('print_speed', 0.4, minval=0., maxval=1.),
            config.getfloat('after_print_speed', 0.4, minval=0., maxval=1.),
            config.getfloat('after_print_time', 600., minval=0.,
                            maxval=MAX_AFTER_PRINT))
        self.always = config.getboolean('always', False)
        self.heater_name = config.get('heater', 'extruder')
        self.filter_life = config.getfloat('filter_life', 600., minval=0.)
        self.filter_warning = config.getfloat('filter_warning', 100.,
                                              minval=0.)
        self.heater = self.filaments = self.cooling = None
        self.save_variables = None
        self.fans = []
        # M147 and M148: for one print, this one (None: the next)
        self.override = None
        self.override_job = None
        self.speed = 0.
        self.active = False
        # Prints: what there was at the last check ("file", "host" or
        # None), when it was started, and a number for each.  (And which
        # print of the host that was: the tool changer counts them.)
        self.was_printing = None
        self.job_start = 0.
        self.job_count = 0
        self.host_job = None
        # The filter: how long it has run, and what of that is not saved
        self.used = self.unsaved = 0.
        self.last_check = None
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
        for cmd, func, desc in (
                ("M147", self.cmd_M147, self.cmd_M147_help),
                ("M148", self.cmd_M148, self.cmd_M148_help),
                ("CHAMBER_FILTRATION", self.cmd_CHAMBER_FILTRATION,
                 self.cmd_CHAMBER_FILTRATION_help),
                ("CHAMBER_FILTER_CHANGED", self.cmd_CHAMBER_FILTER_CHANGED,
                 self.cmd_CHAMBER_FILTER_CHANGED_help)):
            self.gcode.register_command(cmd, func, desc=desc)
    def _handle_connect(self):
        for name in self.fan_names:
            obj = self.printer.lookup_object(name, None)
            fan = getattr(obj, 'fan', None)
            if fan is None or not hasattr(fan, 'set_speed'):
                raise self.printer.config_error(
                    "%s: '%s' is not a section with a fan" % (self.name, name))
            self.fans.append((name, fan))
        self.heater = self.printer.lookup_object('heaters').lookup_heater(
            self.heater_name)
        self.filaments = self.printer.lookup_object('filaments', None)
        self.cooling = self.printer.lookup_object('chamber_cooling', None)
        self.save_variables = self.printer.lookup_object('save_variables',
                                                         None)
        if self.save_variables is not None:
            value = self.save_variables.allVariables.get(VARIABLE, 0.)
            try:
                self.used = max(0., float(value))
            except (TypeError, ValueError):
                logging.warning("%s: %s is not a number: %s", self.name,
                                VARIABLE, value)
    def _handle_ready(self):
        self.reactor.register_timer(
            self._check, self.reactor.monotonic() + CHECK_INTERVAL)
    # What the nozzle in the head has: its filament's numbers
    def _filament_params(self, eventtime):
        if self.filaments is None:
            return DEFAULT_PARAMS
        status = self.filaments.get_status(eventtime)
        tool, loaded = status['active_tool'], status['loaded']
        if tool is None or not 0 <= tool < len(loaded):
            return DEFAULT_PARAMS
        if not self.filaments.known(loaded[tool]):
            return DEFAULT_PARAMS
        return self.filaments.params(loaded[tool])
    # What prints now: a file ("file"), a host that streams it line by
    # line, as OctoPrint does ("host": print_stats says "standby" for
    # that, the tool changer knows of it), or nothing (None).  Paused or
    # not.
    def _printing(self, eventtime):
        print_stats = self.printer.lookup_object('print_stats', None)
        status = None
        if print_stats is not None:
            status = print_stats.get_status(eventtime)
            if status['state'] in ("printing", "paused"):
                return "file", status
        changer = self.printer.lookup_object('indx_toolchanger', None)
        # (what the stream had at the tool changer's last look: an M141,
        # M147 or M148 typed in the terminal of a host, after a G28, is
        # no print of that host.  Nor is a pause of klippy with no
        # print, #262.)
        if changer is not None and changer.print_or_pause(
                fresh=False, bare_pause=False):
            return "host", status
        return None, status
    # The print that runs or is paused, as a number: another one for
    # each, also for two that follow each other within a second
    def _job(self, eventtime):
        printing, status = self._printing(eventtime)
        start = self.job_start
        new = printing != self.was_printing
        if printing == "file":
            # (total_duration counts pauses as well: this stays the same
            # for all of a print)
            start = eventtime - status['total_duration']
        elif printing == "host":
            # (one of a host from when it was seen first, #276)
            host_job = self._host_job()
            new = new or host_job != self.host_job
            self.host_job = host_job
            if new:
                start = eventtime
        if printing is not None:
            if new or start > self.job_start + 0.1:
                self.job_count += 1
                self.job_start = start
                self._check_filter()
        elif self.was_printing is not None:
            self._check_filter()
        self.was_printing = printing
        return self.job_count if printing is not None else None
    def _host_job(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        return getattr(changer, 'host_prints', 0)
    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return eventtime + CHECK_INTERVAL
        try:
            self._step(eventtime)
        except Exception:
            # (an error in a timer of the reactor would stop klippy)
            logging.exception("%s: check", self.name)
        return eventtime + CHECK_INTERVAL
    def _step(self, eventtime):
        job = self._job(eventtime)
        # M147 and M148 end with their print, also when the next one has
        # started since the last check.  (Which print it is is noted when
        # they are given as well: a short file may start and end between
        # two checks.)
        if self.override is not None:
            if self.override_job is None:
                self.override_job = job
            elif job != self.override_job:
                self._set_override(None)
        needed = needs_filtration(
            self.heater.get_temp(eventtime)[0],
            self._filament_params(eventtime), self.always, self.override)
        self._count(eventtime)
        self.speed = self.rule.step(eventtime, job, needed, self.override)
        self._set_fans()
    # What a fan is to have at least, for [chamber_cooling]
    def get_speed(self, name):
        return self.speed if name in self.fan_names else 0.
    def _set_fans(self):
        was_active, self.active = self.active, self.speed > 0.
        for name, fan in self.fans:
            if self.cooling is not None and self.cooling.drives(name):
                # (it has the fan, and gives it this at least)
                continue
            if self.active:
                fan.set_speed(self.speed)
            elif was_active:
                fan.set_speed(0.)
    def _set_override(self, override):
        self.override = override
        self.override_job = None
        if override is not None:
            self.override_job = self._job(self.reactor.monotonic())
    # The time that the filter runs, whatever its fan runs for
    def _count(self, eventtime):
        last, self.last_check = self.last_check, eventtime
        running = any([fan.get_status(eventtime)['speed'] > 0.
                       for name, fan in self.fans])
        if running and last is not None:
            passed = max(0., min(eventtime - last, 60.))
            self.used += passed
            self.unsaved += passed
        if self.unsaved >= SAVE_INTERVAL or (self.unsaved >= 1.
                                             and not running):
            self._save()
    def _save(self):
        self.unsaved = 0.
        if self.save_variables is None:
            return
        # (g-code may be busy for long: as a command of its own)
        self.reactor.register_callback(self._save_event)
    def _save_event(self, eventtime):
        try:
            self.gcode.run_script("SAVE_VARIABLE VARIABLE=%s VALUE=%.0f"
                                  % (VARIABLE, self.used))
        except Exception:
            logging.exception("%s: saving the hours of the filter", self.name)
    def _filter_state(self):
        if not self.filter_life:
            return "not counted"
        hours = self.used / 3600.
        if hours >= self.filter_life:
            return "due"
        if hours >= self.filter_life - self.filter_warning:
            return "due soon"
        return "ok"
    # (at the start and at the end of a print, as Prusa's firmware)
    def _check_filter(self):
        state = self._filter_state()
        if state not in ("due", "due soon"):
            return
        self.gcode.respond_info(
            "The filter of the chamber has run for %.0f of %.0f hours: %s."
            " CHAMBER_FILTER_CHANGED after it was changed."
            % (self.used / 3600., self.filter_life,
               "it is to be changed" if state == "due"
               else "it is to be changed soon"))
    cmd_M147_help = "Filter the chamber for the rest of this print"
    def cmd_M147(self, gcmd):
        self._set_override(True)
    cmd_M148_help = "Do not filter the chamber for the rest of this print"
    def cmd_M148(self, gcmd):
        self._set_override(False)
    cmd_CHAMBER_FILTRATION_help = "Report the filtration of the chamber"
    def cmd_CHAMBER_FILTRATION(self, gcmd):
        always = gcmd.get_int('ALWAYS', None, minval=0, maxval=1)
        if always is not None:
            self.always = bool(always)
        if self.rule.state == "after":
            left = self.rule.after_time - (self.reactor.monotonic()
                                           - self.rule.last_need)
            state = "on for another %.0f min" % (max(0., left) / 60.,)
        else:
            state = {"filtering": "on", "off": "off"}[self.rule.state]
        msg = "filtration: %s (%.0f%%), for %s" % (
            state, 100. * self.speed,
            "every filament" if self.always else "filaments that need it")
        if self.override is not None:
            msg += ", %s for this print" % (
                "asked for" if self.override else "switched off")
        if self.filter_life:
            msg += "; the filter has run for %.1f of %.0f hours" % (
                self.used / 3600., self.filter_life)
        gcmd.respond_info(msg)
    cmd_CHAMBER_FILTER_CHANGED_help = "Count the hours of a new filter"
    def cmd_CHAMBER_FILTER_CHANGED(self, gcmd):
        hours = self.used / 3600.
        self.used = self.unsaved = 0.
        if self.save_variables is not None:
            self.gcode.run_script_from_command(
                "SAVE_VARIABLE VARIABLE=%s VALUE=0" % (VARIABLE,))
        gcmd.respond_info("A new filter (the old one had run for %.1f hours)"
                          % (hours,))
    def get_status(self, eventtime):
        return {'state': self.rule.state, 'speed': self.speed,
                'always': self.always,
                'override': (None if self.override is None
                             else "on" if self.override else "off"),
                'filter_hours': round(self.used / 3600., 2),
                'filter_life': self.filter_life,
                'filter_state': self._filter_state()}

def load_config(config):
    return ChamberFiltration(config)
