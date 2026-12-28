# A print is paused when the waste bin is full
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The macros count what goes into the bin (coreone/macros/wastebin.cfg).
# This finds the moment for it: the purge of a tool change is over, the
# nozzle is out of the bin, and the next line of the print has not run.
# Then purged_gcode counts, and pauses the print if the bin is full.
#
# A host may have sent more lines by then.  Those that klippy has read run
# before the look, and those that come while it looks before the pause (PAUSE
# of pause_resume.py sees to that): none runs in the pause.  The look that is
# due is not dropped for them (#485): it comes as soon as that print is
# printing, no command runs, and the head is out of the bin.  So what stops a
# look (the nozzle is in the bin again, or the print is paused) also has an end
# that asks for the next one: the way out of the bin, or the print that goes
# on.
#
# A bin that is full is no reason to lose a print: an error in that script
# is noted, and the print goes on.
import logging
from . import soft_cancel

FAILED = ("The check of the waste bin after a purge failed, so the print"
          " continues. See klippy.log.")
STEP_FAILED = ("The print is paused because the waste bin is full, but a step"
               " of the pause failed. See klippy.log. Empty the bin, run"
               " WASTEBIN EMPTIED=1, then RESUME.")

class IndxWasteBin:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.gcode = printer.lookup_object('gcode')
        self.changer = printer.load_object(config, 'indx_toolchanger')
        printer.load_object(config, 'indx_nozzle_cleaner')
        self.pause_resume = printer.load_object(config, 'pause_resume')
        gcode_macro = printer.load_object(config, 'gcode_macro')
        self.script = gcode_macro.load_template(config, 'purged_gcode')
        # The print with a purge after which nobody has looked at the bin
        # yet, and the one whose pause has the question (their numbers,
        # PrintJob of the tool changer)
        self.due_job = self.message_job = None
        printer.register_event_handler("indx_nozzle_cleaner:purge_over",
                                       self._handle_purge_over)
        printer.register_event_handler("indx_nozzle_cleaner:leaves_bin",
                                       self._look_soon)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
    def _handle_job(self, number, source, state, prev_state):
        if self.message_job is not None and (state != "paused"
                                             or number != self.message_job):
            self.message_job = None
            self.gcode.respond_raw("// action:prompt_end")
        if state == "printing":
            self._look_soon()
    # The number of the print that prints now, or None
    def _get_print(self):
        number, source, state = self.changer.current_job(False)
        return number if state == "printing" else None
    # (the way out of the bin comes next, with the same command.  A pause that
    # was asked for by then comes first)
    def _handle_purge_over(self):
        job = self._get_print()
        if job is not None:
            self.due_job = job
    # Once the command that runs is over, and those that a host has sent ahead
    def _look_soon(self):
        if self.due_job is not None:
            self.reactor.register_callback(self._act)
    def _is_safe(self):
        if (self.due_job is None or self._get_print() != self.due_job
            or self.pause_resume.is_pause_held()
            or self.printer.is_shutdown()
            or soft_cancel.is_aborting(self.printer)
            or self.changer.busy or self.changer.is_in_bin()):
            return False
        # (a tool that fed nothing in this purge is waiting to pause the
        # print, and would find it paused: the bin has its turn after that)
        stuck = self.printer.lookup_object('indx_stuck_filament', None)
        if stuck is not None and stuck.acting:
            return False
        toolhead = self.printer.lookup_object('toolhead')
        homed = toolhead.get_status(self.reactor.monotonic())['homed_axes']
        return all([axis in homed for axis in "xyz"])
    def _act(self, eventtime):
        # (an error in a callback of the reactor would stop klippy)
        try:
            # Between two commands
            with self.gcode.get_mutex():
                paused = self._is_safe() and self._run()
            if paused:
                self.printer.send_event("indx_beeper:needs_user")
        except Exception:
            logging.exception("%s: the look at the bin", self.name)
    # Returns whether it paused the print
    def _run(self):
        job, self.due_job = self.due_job, None
        pause_count, failed = self.pause_resume.pause_count, False
        try:
            self.gcode.run_script_from_command(self.script.render())
        except Exception:
            # (the print goes on: a full bin is no reason to lose it)
            logging.exception("%s: purged_gcode", self.name)
            failed = True
        if self.printer.is_shutdown():
            return False
        number, source, state = self.changer.current_job(False)
        paused = number == job and state == "paused"
        if failed and number == job and state != "none":
            self.gcode.respond_info(STEP_FAILED if paused else FAILED)
        if paused:
            self.message_job = job
        elif self.pause_resume.pause_count != pause_count:
            # (paused, and over or gone on by now: no question is left)
            self.gcode.respond_raw("// action:prompt_end")
        return paused
    def get_status(self, eventtime):
        return {'asking': self.message_job is not None}

def load_config(config):
    return IndxWasteBin(config)
