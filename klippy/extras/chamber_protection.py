# Protective cooling of the chamber of a Prusa Core One
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# A chamber that gets too hot softens what the printer is made of and
# what it prints.  Prusa's firmware watches the thermistor of the
# extension board and, whatever the fans were set to
# (src/feature/chamber/fan_cooling.hpp, overheating_alarm.cpp; the
# numbers are those of a Core One):
#   from 60C     the chamber fans run at full power ("overheating")
#   from 65C     the print is stopped and all heaters are turned off as
#                well ("critical")
#   below 55C    the fans are what they were set to again
# This is that.  It regulates nothing: what the fans do below those
# temperatures is what they are told.
#
# The temperature that counts is the one that Prusa's firmware goes by
# for this as well (since 6.6.0): what the thermistor reads, and a little
# more under a bed that is hotter - 3C at the limits above under a bed of
# 110C.  It is the temperature of [chamber_cooling], with the options of
# that section (chamber_cooling.py has the correction); a printer without
# that section gets the correction with Prusa's numbers for a Core One.
#
#   [chamber_protection]
#   fans: fan_generic chamber_fans, fan_generic filtration_fan
#   #sensor: temperature_sensor chamber
#   #overheating_temp: 60
#   #critical_temp: 65
#   #recovery_temp: 55
#   #max_reading_age: 60
#   #critical_reading_age: 300
#   #overheating_gcode:
#   #critical_gcode:
#
# fans are the sections whose fans cool the chamber - with a
# [stock_extension] the two cooling fans (its fan2) and the filtration
# fan (fan3), which Prusa's firmware runs at full power as well.  The
# g-code templates run once when a state begins, after what this module
# does by itself, and an error in one of them changes nothing of that.
#
# Critical: the heaters are turned off at once - not as a command, which
# would wait for one that is running (a print that waits for a
# temperature keeps g-code to itself for as long as it waits) - and a
# print that runs or is paused is cancelled as soon as g-code is free:
# with CANCEL_PRINT, or directly where a printer has no such command.
# Until then every wait ends with an error, and the virtual SD card takes
# no further line of the file (get_stop_reason() of soft_cancel.py).  (An
# error ends the print of a file by itself: its on_error_gcode comes
# first.)
# That is also a print that a host streams line by line (as OctoPrint
# does: [indx_toolchanger] knows of it, print_stats does not).  It is
# told once - CANCEL_PRINT of [pause_resume] sends it "action:cancel" -
# and again only for a print that it starts after that one.
#
#   CHAMBER_PROTECTION_STATUS
#
# A print that is started while the chamber is critical is stopped again,
# and a heater that is set while it is critical is turned off again.  A
# fan that is set while it is held at full power stays there, and gets
# what it was set to last when it is released.
#
# A sensor without a reading says nothing of the chamber: the extension
# board does not answer, or its thermistor is unplugged or broken (the
# board says 0 then, which is no temperature: the sensor reports the zero
# that one without a reading has).  Neither the last temperature nor that
# zero is taken for the one that there is: after max_reading_age seconds
# without a reading the chamber counts as overheating, and after
# critical_reading_age as critical - the fans hang on the same board and
# may not get to hear of it, the heaters do not.  That goes for a sensor
# that has not read anything since klippy started as well.  The next
# reading decides again - a chamber that was too hot before has to be
# below recovery_temp.  (This is for sensors that know when they read:
# that of [stock_extension].  One of a micro-controller stops klippy by
# itself when it is gone, and one that knows no times does nothing before
# its first reading.)
import logging
from . import chamber_cooling

CHECK_INTERVAL = 1.
FULL_SPEED = 1.
EPSILON = 0.001
# A Core One: the fans at full power from here (Prusa's chamber_maxtemp),
# the print stopped and the heaters off from here
DEFAULT_OVERHEATING_TEMP = 60.
DEFAULT_CRITICAL_TEMP = 65.

class ChamberProtection:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.name = config.get_name()
        self.sensor_name = config.get('sensor', "temperature_sensor chamber")
        self.fan_names = [n.strip() for n in config.getlist('fans')]
        if not self.fan_names:
            raise config.error("%s: fans names no fan" % (self.name,))
        self.overheating_temp = config.getfloat(
            'overheating_temp', DEFAULT_OVERHEATING_TEMP, above=0.)
        self.critical_temp = config.getfloat(
            'critical_temp', DEFAULT_CRITICAL_TEMP,
            minval=self.overheating_temp)
        self.recovery_temp = config.getfloat('recovery_temp', 55.,
                                             below=self.overheating_temp)
        self.max_reading_age = config.getfloat('max_reading_age', 60.,
                                               above=0.)
        self.critical_reading_age = config.getfloat(
            'critical_reading_age', 300., minval=self.max_reading_age)
        gcode_macro = self.printer.load_object(config, 'gcode_macro')
        self.overheating_gcode = gcode_macro.load_template(
            config, 'overheating_gcode', '')
        self.critical_gcode = gcode_macro.load_template(
            config, 'critical_gcode', '')
        self.sensor = self.cooling = self.bed = None
        self.fans = []
        # "ok", "overheating" or "critical"
        self.state = "ok"
        # ... by the temperatures that were read alone: a chamber that was
        # critical has to cool down also when it was not read meanwhile
        self.heat_state = "ok"
        # (the temperature that counts; what the thermistor read last,
        # and whether that is what it reads now)
        self.temperature = self.thermistor = None
        self.reads = False
        # How old the last reading is, or for how long there has been none
        # since the start (None: not known)
        self.reading_age = None
        self.reading_limits = (self.max_reading_age,
                               self.critical_reading_age)
        self.last_temperature = None
        # What each fan was set to when it was taken over, or has been
        # set to since
        self.wanted = {}
        # (how each fan is set, past what keeps its requests while held;
        # the fans that were asked for something while they were held)
        self.fan_set = {}
        self.asked = set()
        # (what a critical chamber is answered with is under way; the
        # print of a host that was told to stop: the number that the tool
        # changer gave it, or None)
        self.acting = False
        self.host_cancelled = None
        # (... and waits for g-code to be free: whether there is a print
        # to stop then, and whether that was one of a file)
        self.waiting = self.stopping = self.stopping_file = False
        # ... which runs
        self.cancelling = False
        self.timer = None
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
        self.gcode.register_command("CHAMBER_PROTECTION_STATUS",
                                    self.cmd_CHAMBER_PROTECTION_STATUS,
                                    desc=self.cmd_STATUS_help)
    def _handle_connect(self):
        self.sensor = self.printer.lookup_object(self.sensor_name, None)
        if self.sensor is None or not hasattr(self.sensor, 'get_temp'):
            raise self.printer.config_error(
                "%s: there is no sensor '%s'" % (self.name, self.sensor_name))
        # (a sensor that is asked seldom: one answer may be missed)
        get_delta = getattr(getattr(self.sensor, 'sensor', None),
                            'get_report_time_delta', None)
        if get_delta is not None:
            self.reading_limits = tuple([
                max(limit, 2.5 * get_delta()) for limit in self.reading_limits])
        self.cooling = self.printer.lookup_object('chamber_cooling', None)
        self.bed = self.printer.lookup_object('heater_bed', None)
        for name in self.fan_names:
            obj = self.printer.lookup_object(name, None)
            fan = getattr(obj, 'fan', None)
            if fan is None or not hasattr(fan, 'set_speed'):
                raise self.printer.config_error(
                    "%s: '%s' is not a section with a fan" % (self.name, name))
            self.fans.append((name, fan))
            self._watch_fan(name, fan)
    # What a fan is asked for while it is held is kept for when it is
    # released, and not given to it: a request for full power can not be
    # told from the power that it has, and one for less would slow it
    # down until the next check.
    def _watch_fan(self, name, fan):
        set_speed, set_from_command = fan.set_speed, fan.set_speed_from_command
        def held_set_speed(value, print_time=None):
            if name in self.wanted:
                self.wanted[name] = value
                self.asked.add(name)
                return
            set_speed(value, print_time)
        def held_set_speed_from_command(value):
            if name in self.wanted:
                self.wanted[name] = value
                self.asked.add(name)
                return
            set_from_command(value)
        fan.set_speed = held_set_speed
        fan.set_speed_from_command = held_set_speed_from_command
        self.fan_set[name] = set_speed
    def _handle_ready(self):
        self.timer = self.reactor.register_timer(
            self._check, self.reactor.monotonic() + CHECK_INTERVAL)
    # The temperature of the chamber, or None before the first reading.
    # A sensor without a reading reports zero, as that of the extension
    # board does for a thermistor that is unplugged or broken
    # (stock_extension.py): the last reading stands then, for as long as
    # that of a board that does not answer does.
    def _read(self, eventtime):
        temp = self.sensor.get_temp(eventtime)[0]
        self.reads = bool(temp)
        if self.reads:
            self.thermistor = temp
        if self.thermistor is None:
            return None
        if self.cooling is not None:
            return self.cooling.correct(self.thermistor, eventtime)
        bed_temp = None
        if self.bed is not None:
            bed_temp = self.bed.get_status(eventtime)['temperature']
        return chamber_cooling.corrected_temperature(self.thermistor,
                                                     bed_temp)
    def _get_reading_age(self, eventtime):
        get_read_time = getattr(getattr(self.sensor, 'sensor', None),
                                'get_read_time', None)
        if get_read_time is None:
            return None
        read_time = get_read_time()
        if read_time is None:
            return None
        return max(0., eventtime - read_time)
    # A print of a file that runs or is paused: the tool changer's print
    # job, where there is one (it sees the file that a host hands its
    # print to as it ends that host's job)
    def _sd_printing(self, eventtime):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            return changer.current_job(fresh=False)[1] == "file"
        print_stats = self.printer.lookup_object('print_stats', None)
        if print_stats is None:
            return False
        return print_stats.get_status(eventtime)['state'] in ("printing",
                                                              "paused")
    # ... or one that a host streams, which print_stats does not know of
    # (a job of the tool changer), or a pause of klippy with no print
    def _host_printing(self, eventtime):
        if self._sd_printing(eventtime):
            return False
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            return False
        return (changer.current_job()[2] != "none"
                or changer.pause_without_print(fresh=False))
    # Which print it is: the number of the tool changer's print job,
    # another one also for two that follow each other between two checks
    # (#272)
    def _host_job(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            return 0
        return changer.current_job(fresh=False)[0]
    # A print that is to be stopped: not that of a host that was told so
    # already
    def _is_printing(self, eventtime):
        return (self._sd_printing(eventtime)
                or (self._host_printing(eventtime)
                    and self.host_cancelled != self._host_job()))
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
        temp = self._read(eventtime)
        age = self.reading_age = self._get_reading_age(eventtime)
        # (also of a sensor that has had none since klippy started)
        lost = age is not None and age > self.reading_limits[0]
        self.temperature = None if lost else temp
        if temp is None and not lost:
            return
        if temp is not None:
            self.last_temperature = temp
        was = self.state
        if lost:
            if age > self.reading_limits[1]:
                self.state = "critical"
            elif was == "ok":
                self.state = "overheating"
        else:
            if temp >= self.critical_temp:
                self.heat_state = "critical"
            elif temp >= self.overheating_temp:
                if self.heat_state == "ok":
                    self.heat_state = "overheating"
            elif temp < self.recovery_temp:
                self.heat_state = "ok"
            # (what it was for the want of a reading does not count)
            self.state = self.heat_state
        until = "until there's a reading again"
        if not lost:
            what = "The chamber is at %s" % (self._describe(temp, "%.0fC"),)
            until = "until the chamber is below %.0fC" % (self.recovery_temp,)
        elif self.reads:
            # (the sensor has its last temperature still: nobody answers)
            what = ("The chamber temperature hasn't been read for %.0f seconds"
                    % (age,))
        else:
            what = ("The chamber sensor has given no reading for %.0f seconds"
                    " (is its thermistor plugged in?)" % (age,))
        if self.state == "ok":
            if was != "ok":
                self._release_fans()
                self._say("The chamber is back at %.0fC. Its fans return to"
                          " the speed they were set to" % (temp,))
            return
        self._hold_fans(eventtime)
        if self.state == "overheating" and was == "ok":
            self._say("%s. The chamber fans will run at full power %s"
                      % (what, until))
            self._run(self.overheating_gcode, False)
        elif self.state == "critical":
            entering = was != "critical"
            # (a host that was told to stop and goes on, or that starts
            # another print, is told again: for the next critical
            # chamber, or for that print)
            if entering or not self._host_printing(eventtime):
                self.host_cancelled = None
            printing = self._is_printing(eventtime)
            # No heater is on in a critical chamber: not the ones that
            # were, and not one that is set while it is
            if entering or self._heaters_on(eventtime):
                self._heaters_off()
                if not entering and not printing:
                    self._say("The chamber is still critical (%s), so a heater"
                              " that was turned on is off again"
                              % ("no reading" if lost
                                 else "%.0fC" % (temp,),))
            act = not self.acting and (entering or printing)
            if act:
                self.acting = self.waiting = True
            if self.waiting:
                self.stopping = printing
                if self._sd_printing(eventtime):
                    self.stopping_file = True
            if act:
                self._say("%s. That's critical: the heaters are off%s, and the"
                          " chamber fans will run at full power %s"
                          % (what, (", the print is stopped"
                                    if printing else ""), until))
                self._run(self.critical_gcode, True)
    def _say(self, msg):
        logging.info("%s: %s", self.name, msg)
        self.gcode.respond_info(msg)
    # The temperature that counts, with what the thermistor reads where
    # that shows as another one
    def _describe(self, temp, fmt):
        text = fmt % (temp,)
        if self.thermistor is not None and fmt % (self.thermistor,) != text:
            text += " (the thermistor reads %s)" % (fmt % (self.thermistor,),)
        return text
    # A print is stopped as soon as g-code is free (for what has g-code or
    # asks for it meanwhile: get_stop_reason() of soft_cancel.py)
    def is_stopping_print(self):
        return self.stopping
    # ... and that is what runs now
    def is_cancelling(self):
        return self.cancelling
    # All heaters off, now: their targets are set, which needs no g-code
    def _heaters_off(self):
        heaters = self.printer.lookup_object('heaters', None)
        if heaters is None:
            return
        eventtime = self.reactor.monotonic()
        were_on = [heater for heater in heaters.heaters.values()
                   if heater.get_temp(eventtime)[1] > 0.]
        heaters.turn_off_all_heaters()
        for heater in were_on:
            heater.off_reason = ("the heater was turned off because the"
                                 " chamber got too hot")
    def _heaters_on(self, eventtime):
        heaters = self.printer.lookup_object('heaters', None)
        if heaters is None:
            return False
        return any([heater.get_temp(eventtime)[1] > 0.
                    for heater in heaters.heaters.values()])
    # What a fan is asked for, 0 to 1.  (Its status has what it is
    # given: with a max_power that is less than what was asked for.)
    def _fan_request(self, fan, eventtime):
        speed = fan.get_status(eventtime)['speed']
        max_power = getattr(fan, 'max_power', 1.)
        if not max_power:
            return speed
        return min(1., speed / max_power)
    # Full power for the fans, until they are released.  A fan may be
    # found at less: a command that was made before the fan was held
    # is given to it when its time in the print has come, which can be
    # after.  It is taken back to full power at the next check, and what
    # that command wanted is what the fan gets when it is released -
    # unless it was asked for something else since.
    def _hold_fans(self, eventtime):
        for name, fan in self.fans:
            request = self._fan_request(fan, eventtime)
            if name not in self.wanted:
                self.wanted[name] = request
            elif request < FULL_SPEED - EPSILON:
                if name not in self.asked:
                    self.wanted[name] = request
            else:
                continue
            self.fan_set[name](FULL_SPEED)
    def _release_fans(self):
        wanted, self.wanted = self.wanted, {}
        self.asked = set()
        for name, fan in self.fans:
            if name in wanted:
                self.fan_set[name](wanted[name])
    # What a state begins with: between two commands of what runs (a
    # print), as a command of its own
    def _run(self, template, critical):
        self.reactor.register_callback(
            lambda e: self._run_script(template, critical))
    # A command of the file that is printed ended with an error, and the
    # on_error_gcode of the print waits for g-code (which is held here)
    def _is_sd_failing(self):
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        return (sdcard is not None and sdcard.is_active()
                and sdcard.is_cmd_from_sd())
    def _run_script(self, template, critical):
        what = "critical" if critical else "overheating"
        later = False
        try:
            with self.gcode.get_mutex():
                if critical and self._is_sd_failing():
                    # The print does that first: it may cancel itself, and
                    # is not cancelled twice
                    later = True
                    return
                # What has to be done comes first, and by itself: an
                # error of the template must not keep it from happening
                # (A chamber that has cooled down since, without a print
                # that was to be stopped: what prints and heats by now has
                # begun after that, and goes on.  No print begins while
                # one is to be stopped: virtual_sdcard.py)
                stop = self.stopping or self.state == "critical"
                if critical:
                    self.waiting = self.stopping = False
                if critical and stop:
                    self.cancelling = True
                    self._cancel_print()
                    self.printer.send_event("indx_beeper:needs_user")
                    # (again, and as the command, which other sections
                    # may have more to do for: what ran until g-code was
                    # free may have set a heater)
                    self._heaters_off()
                    try:
                        self.gcode.run_script_from_command("TURN_OFF_HEATERS")
                    except Exception:
                        logging.exception("%s: TURN_OFF_HEATERS", self.name)
                try:
                    context = template.create_template_context()
                    # (the last one that was read)
                    context['temperature'] = self.last_temperature
                    script = template.render(context)
                    if script.strip():
                        self.gcode.run_script_from_command(script)
                except Exception:
                    logging.exception("%s: the g-code for a chamber that is"
                                      " %s", self.name, what)
                    self.gcode.respond_info(
                        "The g-code that %s runs when the chamber is %s failed"
                        " (see the log)" % (self.name, what))
        except Exception:
            logging.exception("%s: what is done for a chamber that is %s",
                              self.name, what)
        finally:
            if later:
                self.reactor.register_callback(
                    lambda e: self._run_script(template, critical),
                    self.reactor.monotonic() + 0.050)
            elif critical:
                self.acting = self.cancelling = False
                self.waiting = self.stopping = self.stopping_file = False
    # A print that runs or is paused is stopped: with CANCEL_PRINT where
    # there is one ([pause_resume] has it, and a printer configuration
    # may have a macro of that name that does more), and by the section
    # that prints the file itself where there is none or it did not stop
    # the print.  (An unknown command is no error to klippy: it would
    # just go on printing.)  A host is told once, whatever it does then:
    # klippy can not stop what it sends.  A print of a file that ended with
    # an error since is still loaded, unless its on_error_gcode cancelled
    # it: CANCEL_PRINT unloads it, and the section where that did not.
    def _cancel_print(self):
        eventtime = self.reactor.monotonic()
        failed = self.stopping_file and self.printer.lookup_object(
            'print_stats').get_status(eventtime)['state'] == "error"
        if not failed and not self._is_printing(eventtime):
            return
        handlers = getattr(self.gcode, 'ready_gcode_handlers', {})
        if not failed and not self._sd_printing(eventtime):
            self.host_cancelled = self._host_job()
            if 'CANCEL_PRINT' not in handlers:
                self.printer.send_event("pause_resume:cancel_host_print")
                self.gcode.respond_info("action:cancel")
                return
            try:
                self.gcode.run_script_from_command("CANCEL_PRINT")
            except Exception:
                logging.exception("%s: CANCEL_PRINT", self.name)
            return
        if 'CANCEL_PRINT' in handlers:
            try:
                self.gcode.run_script_from_command("CANCEL_PRINT")
            except Exception:
                logging.exception("%s: CANCEL_PRINT", self.name)
        if not failed and not self._is_printing(self.reactor.monotonic()):
            return
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        if sdcard is None:
            logging.error("%s: nothing to stop the print with", self.name)
            return
        try:
            if failed:
                # (nothing where it is unloaded, or another one runs)
                sdcard.cancel_stopped_job()
            else:
                sdcard.do_cancel()
        except Exception:
            logging.exception("%s: stopping the print", self.name)
    cmd_STATUS_help = (
        "Report the state of the chamber's overheating protection")
    def cmd_CHAMBER_PROTECTION_STATUS(self, gcmd):
        temp = self.temperature
        gcmd.respond_info(
            "chamber: %s, %s (fans at full power from %.0fC, the print"
            " stopped and the heaters off from %.0fC, back to normal below"
            " %.0fC)"
            % (("no reading" if self.reading_age is None
                else "no reading for %.0fs" % (self.reading_age,))
               if temp is None else self._describe(temp, "%.1fC"),
               self.state, self.overheating_temp, self.critical_temp,
               self.recovery_temp))
    def get_status(self, eventtime):
        return {'state': self.state, 'temperature': self.temperature,
                'reading_age': self.reading_age,
                'overheating_temp': self.overheating_temp,
                'critical_temp': self.critical_temp,
                'recovery_temp': self.recovery_temp,
                'held_fans': sorted(self.wanted)}

def load_config(config):
    return ChamberProtection(config)
