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
        self.cleaner = printer.load_object(config, 'indx_nozzle_cleaner')
        self.pause_resume = printer.load_object(config, 'pause_resume')
        gcode_macro = printer.load_object(config, 'gcode_macro')
        self.script = gcode_macro.load_template(config, 'purged_gcode')
        self.acting = False
        # The print whose pause has the question (its number, PrintJob of
        # the tool changer)
        self.message_job = None
        printer.register_event_handler("indx_nozzle_cleaner:purge_over",
                                       self._handle_purge_over)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
    def _handle_job(self, number, source, state, prev_state):
        if self.message_job is not None and (state != "paused"
                                             or number != self.message_job):
            self.message_job = None
            self.gcode.respond_raw("// action:prompt_end")
    # The number of the print that prints now, or None
    def _get_print(self):
        number, source, state = self.changer.current_job(False)
        if (state != "printing" or not self.changer.is_printing()
            or self.pause_resume.is_pause_held()):
            return None
        return number
    # The tool changes, and the ways out of the bin that were completed
    def _get_counts(self):
        return (self.changer.last_change['id'],
                self.cleaner.sequence_counts['exit_cleaner'])
    def _handle_purge_over(self):
        job = self._get_print()
        if self.acting or job is None:
            return
        self.acting = True
        changes, exits = self._get_counts()
        self.reactor.register_callback(
            lambda e: self._act(job, (changes, exits + 1)))
    # This had to wait for the command that was running: whether that was
    # the way out of the bin, and nothing else has happened since
    def _is_safe(self, job, counts):
        if (self.printer.is_shutdown() or self._get_print() != job
            or soft_cancel.is_aborting(self.printer) or self.changer.busy
            or self.changer.is_in_bin() or self._get_counts() != counts):
            return False
        # (a tool that fed nothing in this purge is waiting to pause the
        # print, and would find it paused: the bin has its turn at the next
        # purge)
        stuck = self.printer.lookup_object('indx_stuck_filament', None)
        if stuck is not None and stuck.acting:
            return False
        toolhead = self.printer.lookup_object('toolhead')
        homed = toolhead.get_status(self.reactor.monotonic())['homed_axes']
        return all([axis in homed for axis in "xyz"])
    def _act(self, job, counts):
        # (an error in a callback of the reactor would stop klippy)
        try:
            # Between two commands
            with self.gcode.get_mutex():
                paused = self._is_safe(job, counts) and self._run(job)
            if paused:
                self.printer.send_event("indx_beeper:needs_user")
        except Exception:
            logging.exception("%s: the look at the bin", self.name)
        self.acting = False
    # Returns whether it paused the print
    def _run(self, job):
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
        if failed:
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
