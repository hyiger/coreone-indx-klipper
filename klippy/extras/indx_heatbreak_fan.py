# The fan of the heat break of a Prusa INDX head, watched
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The head runs this small fan by itself: at full power while its nozzle
# is heated or hot, and for two minutes after that.  It keeps the filament
# above the nozzle cold.  Without it that filament gets soft there and
# sticks: a clog, some minutes into the print.  The head reports what the
# fan does, and goes on heating without it.
#
# Prusa's firmware (marlin_server.cpp, HotendFanError) warns, pauses the
# print and switches the nozzle off, whose temperature the resume brings
# back.  So does this, with the macros of stall_gcode.  Without a print the
# nozzle is switched off as well.
#
# Two things are not as there.  In a pause that somebody else made there is
# a message only: a filament change (M600) needs its hot nozzle, and has a
# prompt of its own.  The print is paused for the fan when it goes on.  And
# a print is paused once for a stall: Prusa's pauses it again at each
# resume until the fan turns.  Here somebody who resumes is told that it
# still does not, and the print goes on.
#
# The head tells that its fan is fine when it is off, when it was switched
# on less than two seconds ago, and when it saw it turn in the last half
# second or so.  One that has stopped reads 0 rpm.
import logging

POLL_TIME = .25
# The head reports ten times a second: after so long without a report
# nothing is known (s)
STALE_TIME = 1.
# A nozzle that is hotter than this needs the fan, heated or not (C)
HOT_TEMP = 50.
# "Not fine" and a speed above this do not go together (rpm)
STALLED_RPM = 2000.

# What a report says of the fan
UNKNOWN, OFF, TURNS, STOPPED = "unknown", "off", "turns", "stopped"

STALLED = ("The heat break fan on the tool head isn't turning. Without it,"
           " filament goes soft above the nozzle and clogs it. Check the fan"
           " for debris, then check its wiring.")
GOES_ON = (" The print has already been paused for this once, so it"
           " continues.")

class IndxHeatbreakFan:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.gcode = printer.lookup_object('gcode')
        self.head = printer.load_object(config, 'indx_head')
        self.changer = printer.load_object(config, 'indx_toolchanger')
        printer.load_object(config, 'pause_resume')
        self.enabled = config.getboolean('enable', True)
        self.stall_time = config.getfloat('stall_time', 10., minval=3.,
                                          maxval=60.)
        self.script = None
        if config.get('stall_gcode', '').strip():
            gcode_macro = printer.load_object(config, 'gcode_macro')
            self.script = gcode_macro.load_template(config, 'stall_gcode')
        # The reports of the head: how many there were, and when the last
        # one was seen
        self.reports = self.report_time = None
        # Since when the fan has stopped, and whether that was too long:
        # until it turns again
        self.stopped_since = None
        self.stalled = False
        # It was said (until the print goes on, or the nozzle is heated
        # another time without one), and it is being dealt with
        self.told = self.acting = False
        # When the nozzle was switched off for it
        self.off_time = 0.
        # The print that was paused for this stall, and the one whose pause
        # has the message about it (their numbers, PrintJob of the tool
        # changer)
        self.paused_job = self.message_job = None
        if self.enabled:
            printer.register_event_handler("klippy:ready",
                                           self._handle_ready)
            printer.register_event_handler("indx_toolchanger:job",
                                           self._handle_job)
    def _handle_ready(self):
        if not self.head.mcu.is_fileoutput():
            self.reactor.register_timer(self._poll, self.reactor.NOW)
    def _handle_job(self, number, source, state, prev_state):
        if state == "printing":
            # A print that starts, or that goes on: the fan has its time
            # to turn, and what was said before was not about this
            self.told, self.stopped_since = False, None
        if self.message_job is not None and (state != "paused"
                                             or number != self.message_job):
            self.message_job = None
            self.gcode.respond_raw("// action:prompt_end")
    def _poll(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            self._look(eventtime)
        except Exception:
            # (a fan that can not be watched stops nothing)
            logging.exception("%s: poll", self.name)
        return self.reactor.monotonic() + POLL_TIME
    # The self-tests run the fan themselves, and say what they find
    def _is_tested(self):
        return any([getattr(self.printer.lookup_object(name, None),
                            'running', False)
                    for name in ('indx_selftest', 'indx_heater_selftest')])
    def _read_fan(self, eventtime):
        status = self.head.get_status(eventtime)
        if status['status_reports'] != self.reports:
            self.reports = status['status_reports']
            self.report_time = eventtime
        if (status['state'] != "ready" or self._is_tested()
            or eventtime - self.report_time > STALE_TIME):
            return UNKNOWN
        if not status['heatbreak_fan_speed']:
            return OFF
        rpm = status['heatbreak_fan_rpm']
        if status['heatbreak_fan_ok']:
            return TURNS if rpm else UNKNOWN
        hot = (status['nozzle_temp'] or 0.) > HOT_TEMP or status['target']
        return STOPPED if hot and rpm < STALLED_RPM else UNKNOWN
    def _look(self, eventtime):
        fan = self._read_fan(eventtime)
        if fan != STOPPED:
            self.stopped_since = None
            if fan == TURNS:
                if self.stalled:
                    logging.info("%s: the fan turns again", self.name)
                self.stalled = self.told = False
                self.paused_job = None
            elif fan == OFF and self.changer.current_job(False)[2] == "none":
                self.told = False
            return
        if self.stopped_since is None:
            self.stopped_since = eventtime
        if eventtime - self.stopped_since < self.stall_time or self.acting:
            return
        # (the head has its new target only a moment after an M104)
        if self.told and not self._is_to_pause() and (
                not self._is_to_switch_off(eventtime)
                or eventtime - self.off_time < STALE_TIME):
            return
        number, source, state = self.changer.current_job(False)
        if not self.told:
            msg = STALLED
            if state == "printing" and number == self.paused_job:
                msg += GOES_ON
            self.gcode.respond_info(msg)
        self.stalled = self.told = self.acting = True
        self.reactor.register_callback(lambda e: self._act(number))
    # A print is a file that the printer prints, or one that a host prints
    # by sending its g-code
    def _is_to_pause(self):
        number, source, state = self.changer.current_job(False)
        return (state == "printing" and number != self.paused_job
                and self.changer.is_printing())

    def _is_heated(self, eventtime):
        return bool(self.head.get_status(eventtime)['target'])
    # Without a print the nozzle does not stay on, however often somebody
    # heats it while the fan stands.  (A pause keeps its nozzle as it is,
    # also one with no print: somebody may be busy there.)
    def _is_to_switch_off(self, eventtime):
        return (self._is_heated(eventtime)
                and not self.changer.print_or_pause(False))

    def _act(self, job):
        # (an error in a callback of the reactor would stop klippy)
        try:
            # Between two commands
            with self.gcode.get_mutex():
                paused = self._handle_stall(job)
            if paused and self.changer.current_job(False)[2] == "paused":
                self.printer.send_event("indx_beeper:needs_user")
        except Exception:
            logging.exception("%s: a fan that has stopped", self.name)
        self.acting = False
    def _switch_off(self):
        self.gcode.run_script_from_command("M104 S0")
        self.off_time = self.reactor.monotonic()
        self.gcode.respond_info(
            "The nozzle heater was turned off because the heat break fan"
            " isn't turning")
    # A pause first runs what a host has sent by then.  The print may end with
    # that, and the next one begin: neither its pause nor its nozzle is meant
    # (#502)
    def _is_same_print(self, job):
        return self.changer.current_job(False)[0] == job
    # Returns whether it paused a print.  job: the one that it was seen in
    def _handle_stall(self, job):
        # This had to wait for the command that was running, however long
        # that took: the fan may turn again, and the print be over
        if not self.stalled or self.printer.is_shutdown():
            return False
        if not self._is_to_pause():
            # (if it is still to be done)
            if self._is_to_switch_off(self.reactor.monotonic()):
                self._switch_off()
            return False
        if not self._is_same_print(job):
            # (the fan of the print that began since has its own time to turn)
            return False
        self.told = True
        self.paused_job = self.message_job = job
        if self.script is not None:
            try:
                context = self.script.create_template_context()
                self.gcode.run_script_from_command(
                    self.script.render(context) + "\nM400")
                return True
            except Exception:
                logging.exception("%s: stall_gcode", self.name)
            if self.printer.is_shutdown():
                return True
        # A script that failed must not leave the print going on, nor the
        # nozzle hot when it had paused the print by then
        pause_resume = self.printer.lookup_object('pause_resume')
        if (self._is_same_print(job) and self.changer.is_printing()
            and pause_resume.send_pause_command()):
            try:
                self.gcode.run_script_from_command("PAUSE")
            except Exception:
                logging.exception("%s: PAUSE", self.name)
        if not self._is_same_print(job):
            return False
        if not pause_resume.is_pause_held():
            # (the print came to its end before it could stop, or has just
            # failed: there is nothing to resume)
            if self._is_heated(self.reactor.monotonic()):
                self._switch_off()
            return False
        self.gcode.run_script_from_command("M104 S0\nM400")
        self.gcode.respond_info(
            "The print is paused and the nozzle heater is off because the"
            " heat break fan isn't turning. Heat the nozzle again before you"
            " resume.")
        return True
    def get_status(self, eventtime):
        return {'enabled': self.enabled, 'stalled': self.stalled}

def load_config(config):
    return IndxHeatbreakFan(config)
