# Filament that is stuck in a print of a Prusa INDX: a tangled spool
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The load cell of the head sees how hard the extruder pulls.  While
# filament comes freely, that is what the nozzle and the way from the
# spool take: up to 9 kg with PLA on the first printer, and not the same
# for each tool.  A filament that is held goes tight within a millimeter
# or two, and the pull goes up until the gears slip on it, at 13 to 18 kg,
# and again and again after that.  So a pull that no free filament needs,
# for a quarter of a second in which the extruder pushed, is a filament
# that is stuck.
#
# The print is then paused between two commands, or a script of the
# printer's own runs (stuck_gcode).  What was on its way already is still
# printed, about a second of it, with too little filament.
#
# This is not how Prusa's firmware does it (e-stall_detector.cpp).  It
# looks for the jerk when a gear slips, a step in the force from one
# sample to the next.  On the INDX the slips are softer: with a filament
# held by hand its filter came to 345000 counts at most, and it reports
# from 700000 on.  (It is off for an INDX there, too.)
#
# M591 is that of Prusa's firmware: S1 and S0 switch the detection on and
# off for the moves that follow, R goes back to what the configuration
# has, and without a parameter it reports.  The end of a print is an R.
#
# The highest pull of each tool in a print is noted also while the
# detection is off: it tells how much room there is below the limit.
import collections, logging

# A window that is shorter than this part of it says nothing yet, and
# neither does one with a hole in it (s)
WINDOW_FULL = .8
MAX_GAP = .1
# The extruder has to push at least so far within the window (mm)
MIN_PUSH = .02
# One sample counts for so many times the limit at most: a few that are
# wrong do not make a pull
MAX_SAMPLE = 2.

# The mean pull over a window of time.  feed() takes the samples as they
# come, (time, pull in g), and returns the highest mean among them with
# the window that it is of: (pull, start, end), or None.
class PullWindow:
    def __init__(self, length, max_pull):
        self.length = length
        self.max_pull = max_pull
        self.samples = collections.deque()
        self.total = 0.
    def clear(self):
        self.samples.clear()
        self.total = 0.
    def feed(self, samples):
        window = self.samples
        best = None
        for when, pull in samples:
            if window and not 0. <= when - window[-1][0] <= MAX_GAP:
                self.clear()
            pull = min(pull, self.max_pull)
            window.append((when, pull))
            self.total += pull
            while when - window[0][0] > self.length:
                self.total -= window.popleft()[1]
            if when - window[0][0] < WINDOW_FULL * self.length:
                continue
            mean = self.total / len(window)
            if best is None or mean > best[0]:
                best = (mean, window[0][0], when)
        return best

class IndxStuckFilament:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.gcode = printer.lookup_object('gcode')
        self.changer = printer.load_object(config, 'indx_toolchanger')
        printer.load_object(config, 'pause_resume')
        self.load_cell_name = config.get('load_cell', 'load_cell_probe')
        self.load_cell = None
        self.default = config.getboolean('enable', False)
        self.limit = config.getfloat('limit', 12000., above=0.)
        window = config.getfloat('window', .25, minval=.05, maxval=5.)
        self.window = PullWindow(window, MAX_SAMPLE * self.limit)
        self.stuck_gcode = None
        if config.get('stuck_gcode', '').strip():
            gcode_macro = printer.load_object(config, 'gcode_macro')
            self.stuck_gcode = gcode_macro.load_template(config,
                                                         'stuck_gcode')
        # What M591 said last, and what the samples of now are looked at
        # with: it takes effect with the moves that come after it
        self.enabled = self.watching = self.default
        self.switches = collections.deque()
        self.prints_over = 0
        # A filament that was found stuck, and is being dealt with
        self.acting = False
        # The one of the pause that there is, or None, with the number of
        # its print (PrintJob of the tool changer)
        self.stuck_tool = self.stuck_job = None
        # The highest pull of each tool in the print that runs, or that ran
        # last (g), and the number of that print
        self.peaks = [0.] * self.changer.tool_count
        self.peak_job = None
        printer.register_event_handler("klippy:connect",
                                       self._handle_connect)
        printer.register_event_handler("klippy:ready", self._handle_ready)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
        self.gcode.register_command("M591", self.cmd_M591,
                                    desc=self.cmd_M591_help)
    def _handle_connect(self):
        probe = self.printer.lookup_object(self.load_cell_name, None)
        load_cell = getattr(probe, '_load_cell', probe)
        if load_cell is None or not hasattr(load_cell, 'add_client'):
            raise self.printer.config_error(
                "%s: there is no load cell '%s'"
                % (self.name, self.load_cell_name))
        self.load_cell = load_cell
    def _handle_ready(self):
        # (after the load cell, which begins to measure when klippy is
        # ready, in a callback too)
        self.reactor.register_callback(
            lambda e: self.load_cell.add_client(self._handle_samples))
    # A filament that was stuck is dealt with when its print goes on, or
    # is over, and the message about it is not to stay on a screen.  What
    # a print has switched ends with it.
    def _handle_job(self, number, source, state, prev_state):
        if number != self.peak_job:
            self.peak_job = number
            self.peaks = [0.] * len(self.peaks)
        if state == "none":
            if any(self.peaks):
                logging.info("%s: highest pull in the print: %s (limit %.1f"
                             " kg)", self.name, self._describe_peaks(),
                             self.limit / 1000.)
            # (what is still on its way of it does not matter)
            self.prints_over += 1
            self.switches.clear()
            self.enabled = self.watching = self.default
        if self.stuck_tool is not None and (state != "paused"
                                            or number != self.stuck_job):
            self.stuck_tool = self.stuck_job = None
            self.gcode.respond_raw("// action:prompt_end")

    # The samples of the load cell, some 40 at a time.  (The load cell
    # drops a client that answers False, and a client that fails would
    # take the others with it.)
    def _handle_samples(self, msg):
        try:
            self._look(msg['data'])
        except Exception:
            logging.exception("%s: samples of the load cell", self.name)
            self.window.clear()
        return True
    def _look(self, data):
        if not data or data[0][1] is None or data[0][1] != data[0][1]:
            # (the load cell is not calibrated)
            return
        while self.switches and self.switches[0][0] <= data[-1][0]:
            self.watching = self.switches.popleft()[1]
            self.window.clear()
        # A pull at the filament makes the force smaller, a nozzle that
        # presses on the bed makes it larger
        best = self.window.feed([(row[0], -row[1]) for row in data])
        if best is None:
            return
        pull, start, end = best
        tool = self.changer.tool
        stuck = self.watching and not self.acting and pull > self.limit
        if tool is None or not (stuck or pull > self.peaks[tool]):
            return
        extruder = self.printer.lookup_object('toolhead').get_extruder()
        pushed = (extruder.find_past_position(end)
                  - extruder.find_past_position(start))
        if pushed < MIN_PUSH or not self._is_printing():
            return
        self.peaks[tool] = max(pull, self.peaks[tool])
        if stuck:
            self.acting = True
            self.reactor.register_callback(lambda e: self._stuck(tool, pull))
    # A print is a file that the printer prints, or one that a host prints
    # by sending its g-code
    def _is_printing(self):
        return (self.changer.current_job(False)[2] == "printing"
                and self.changer.is_printing())
    def _describe_peaks(self):
        return ", ".join(["T%d %.1f kg" % (tool, pull / 1000.)
                          for tool, pull in enumerate(self.peaks) if pull])

    def _stuck(self, tool, pull):
        # (an error in a callback of the reactor would stop klippy)
        try:
            # Between two commands of the print
            with self.gcode.get_mutex():
                self._handle_stuck(tool, pull)
        except Exception:
            logging.exception("%s: stuck filament of tool %d", self.name,
                              tool)
        self.window.clear()
        self.acting = False
    def _handle_stuck(self, tool, pull):
        # This had to wait for the command that was running, which may
        # have been a tool change, a pause, or the end of the print
        if (self.changer.tool != tool or not self.enabled
            or not self._is_printing()):
            logging.info("%s: tool %d pulled with %.0f g, but does not print"
                         " any more", self.name, tool, pull)
            return
        logging.info("%s: the filament of tool %d is stuck (%.0f g, limit"
                     " %.0f g)", self.name, tool, pull, self.limit)
        self.gcode.respond_info(
            "The filament of tool %d is stuck: the extruder pulls at it with"
            " %.1f kg" % (tool, pull / 1000.))
        self.stuck_job = self.changer.current_job(False)[0]
        self.stuck_tool = tool
        if self.stuck_gcode is not None:
            try:
                context = self.stuck_gcode.create_template_context()
                context['tool'] = tool
                self.gcode.run_script_from_command(
                    self.stuck_gcode.render(context) + "\nM400")
                return
            except Exception:
                logging.exception("%s: stuck_gcode", self.name)
            # A script that failed must not leave the print going on
            if self.printer.is_shutdown() or not self._is_printing():
                return
            self.gcode.respond_info(
                "What was to be done about it failed (see the log): the print"
                " is paused")
        self.printer.lookup_object('pause_resume').send_pause_command()
        self.gcode.run_script_from_command("PAUSE\nM400")

    def _switch(self, enable):
        self.enabled = enable
        # (a switch that is still on its way when its print ends must not
        # come through afterwards, into the next print)
        prints = self.prints_over
        def on_time(print_time):
            if prints == self.prints_over:
                self.switches.append((print_time, enable))
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.register_lookahead_callback(on_time)
    cmd_M591_help = ("Detection of stuck filament: S1 on, S0 off, R as in"
                     " the configuration; without a parameter: report")
    def cmd_M591(self, gcmd):
        params = gcmd.get_command_parameters()
        if 'R' in params:
            self._switch(self.default)
        elif 'S' in params:
            self._switch(bool(gcmd.get_int('S', minval=0, maxval=1)))
            if 'P' in params:
                gcmd.respond_info(
                    "M591 P: to keep it, write 'enable: %s' into [%s] of the"
                    " printer configuration" % (self.enabled, self.name))
        else:
            msg = ("Detection of stuck filament: %s (a pull of more than"
                   " %.1f kg)" % ("on" if self.enabled else "off",
                                  self.limit / 1000.))
            if any(self.peaks):
                msg += ("\nHighest pull in the last print: %s"
                        % (self._describe_peaks(),))
            gcmd.respond_info(msg)
    def get_status(self, eventtime):
        return {'enabled': self.enabled, 'limit': self.limit,
                'stuck_tool': self.stuck_tool, 'stuck_job': self.stuck_job,
                'highest_pull': [round(pull) for pull in self.peaks]}

def load_config(config):
    return IndxStuckFilament(config)
