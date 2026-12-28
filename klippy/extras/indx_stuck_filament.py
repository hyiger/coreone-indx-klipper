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
# The other way round, a tool that feeds nothing: its filament broke, was
# ground down, or was never pushed in as far as the gears.  The sensor at
# the inlet sees filament then, too, and the extruder turns without any
# pull.  That is looked for when a tool purges into the waste bin, before
# it prints: the pull has to get higher than it was with the extruder at
# rest.  Only filament that leaves the nozzle counts.  What was pulled
# back before the purge - by the printer (indx_auto_retract.py), by the
# file, or by both - comes forth to the tip again first, and may do so
# without a pull.  Where the filament is not known the purge says nothing.
# In 92 purges of three tools with PLA the pull went up by 2.1 to 6.7 kg,
# in 8 of a tool that fed nothing by 0.5 kg at most (0.4 mm nozzles, 4 to
# 20 mm/s).  A nozzle that is not full yet takes its time: in the first
# purge of a tool that had waited for a day the pull went up from 0.8 to
# 4.4 kg within 30 mm.  So one stretch of a purge with a pull is enough,
# and a tool feeds nothing when none had one until the purge was over.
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

# A purge: the pull at rest is that of the last REST_TIME before the
# extruder begins to push, and at least of MIN_REST (s).  What brings the
# filament back to the tip of the nozzle does not count, nor SKIP_LENGTH
# after that, and what counts then is each CHECK_LENGTH of filament (mm)
# that went in at MIN_SPEED (mm/s) or more.  (The purge of a tool change in
# a print is 13 mm, and 9 of them were pulled back before.)  It is over
# when the extruder has stood still for STOP_TIME (s) after that or pulls
# back, some two seconds before the tool prints; when the nozzle leaves the
# bin; or after MAX_LENGTH (mm) that counted.
REST_TIME = .5
MIN_REST = .2
SKIP_LENGTH = 1.
CHECK_LENGTH = 2.
MAX_LENGTH = 20.
STOP_TIME = .2
MIN_SPEED = 2.5
# The extruder stands still when it moves less than this between two
# batches of samples (mm)
STANDS_STILL = .001
# The widest nozzle that this was measured with (mm): a wider one takes
# less pressure
MAX_NOZZLE = .4

# The purge of a tool whose filament is pulled back by so much (mm).
# feed() takes the samples batch by batch, as the mean pull and the time
# and the place of the extruder at both ends.  It returns by how much the
# pull went up from rest, once that is enough or the purge is over, else
# None.  (best: the most that it went up by in a stretch of CHECK_LENGTH,
# or None before there is one; done: there is nothing more to come; end:
# when the nozzle leaves the waste bin, once that is known.  What it
# extrudes after that is no purge, also when the purge was too short.
# alarm: the detection was not switched on only in the middle of it)
class PurgeCheck:
    def __init__(self, tool, begin, back, enough):
        self.tool, self.begin, self.end = tool, begin, None
        self.back, self.enough = back, enough
        self.rest = collections.deque()
        self.rest_pull = self.first = self.top = None
        # The filament that counts: the last stretch of it, and all of it
        self.stretch = collections.deque()
        self.pull_time = self.time = self.length = self.counted = 0.
        self.best = None
        # When the extruder pushed last
        self.pushed_at = begin
        self.done, self.alarm = False, True
    def feed(self, start, end, pull, e_start, e_end):
        pushed = e_end - e_start
        if self.top is None:
            if abs(pushed) < STANDS_STILL:
                self.rest.append((start, end, pull))
                while end - self.rest[0][0] > REST_TIME:
                    self.rest.popleft()
                return None
            if pushed < 0.:
                self.back -= pushed
                self.rest.clear()
                return None
            rest = sum([r[1] - r[0] for r in self.rest])
            if rest < MIN_REST:
                self.done = True
                return None
            self.rest_pull = sum([r[2] * (r[1] - r[0])
                                  for r in self.rest]) / rest
            self.first = self.top = e_start
        # (what was pulled back in between has to come forth again first)
        if (e_start >= self.top - STANDS_STILL
            and e_start - self.first >= self.back + SKIP_LENGTH
            and pushed >= MIN_SPEED * (end - start)):
            self.counted += pushed
            self._add(pushed, end - start, pull)
        self.top = max(self.top, e_end)
        if pushed >= STANDS_STILL:
            self.pushed_at = end
        if (self.best is None
            or (self.best < self.enough and self.counted < MAX_LENGTH
                and pushed > -STANDS_STILL
                and end - self.pushed_at < STOP_TIME)):
            return None
        self.done = True
        return self.best
    def _add(self, pushed, seconds, pull):
        self.stretch.append((pushed, seconds, pull))
        self.length += pushed
        self.time += seconds
        self.pull_time += pull * seconds
        while self.length - self.stretch[0][0] >= CHECK_LENGTH:
            pushed, seconds, pull = self.stretch.popleft()
            self.length -= pushed
            self.time -= seconds
            self.pull_time -= pull * seconds
        if self.length >= CHECK_LENGTH:
            rise = self.pull_time / self.time - self.rest_pull
            self.best = rise if self.best is None else max(self.best, rise)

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
        self.min_pull = config.getfloat('min_pull', 1000., minval=0.)
        self.scripts = {}
        for cause in ("stuck", "empty"):
            option = cause + '_gcode'
            if config.get(option, '').strip():
                gcode_macro = printer.load_object(config, 'gcode_macro')
                self.scripts[cause] = gcode_macro.load_template(config,
                                                                option)
        # What M591 said last, and what the samples of now are looked at
        # with: it takes effect with the moves that come after it
        self.enabled = self.watching = self.default
        self.switches = collections.deque()
        self.prints_over = 0
        # The samples from this time on are of the print that there is, or
        # None while that is not known yet.  (And how often it was set.)
        self.begin, self.begins = 0., 0
        # A tool is being changed: the motor of the extruder turns the lock
        self.changing = False
        # A filament that was found stuck, and is being dealt with
        self.acting = False
        # The one of the pause that there is, or None, with the number of
        # its print (PrintJob of the tool changer)
        self.stuck_tool = self.stuck_job = self.cause = None
        # The highest pull of each tool in the print that runs, or that ran
        # last (g), and the number of that print.  And by how much its pull
        # went up in a purge, at the least.
        self.peaks = [0.] * self.changer.tool_count
        self.purge_pulls = [None] * self.changer.tool_count
        self.peak_job = None
        # The purge that is looked at
        self.purge = None
        printer.register_event_handler("klippy:connect",
                                       self._handle_connect)
        printer.register_event_handler("klippy:ready", self._handle_ready)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
        printer.register_event_handler("indx_toolchanger:change",
                                       self._handle_change)
        printer.register_event_handler("indx_nozzle_cleaner:purge_position",
                                       self._handle_purge_position)
        printer.register_event_handler("indx_nozzle_cleaner:leaves_bin",
                                       self._handle_leaves_bin)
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
            self.purge_pulls = [None] * len(self.peaks)
        # (what was pulled before is not of this print, or was in its pause)
        self.window.clear()
        if state == "printing":
            self._note_begin()
        if state == "none":
            if any(self.peaks):
                logging.info("%s: highest pull in the print: %s (limit %.1f"
                             " kg)", self.name, self._describe_peaks(),
                             self.limit / 1000.)
            if self._describe_purges():
                logging.info("%s: lowest pull in a purge: %s (at least %.1f"
                             " kg)", self.name, self._describe_purges(),
                             self.min_pull / 1000.)
            self.purge = None
            # (what is still on its way of it does not matter)
            self.prints_over += 1
            self.switches.clear()
            self.enabled = self.watching = self.default
        if self.stuck_tool is not None and (state != "paused"
                                            or number != self.stuck_job):
            self.stuck_tool = self.stuck_job = self.cause = None
            self.gcode.respond_raw("// action:prompt_end")
    # A tool change is no part of the print, nor are the two of the chamber
    # vent.  The motor of the extruder turns the lock then, and with that
    # pulls the filament of the tool tight: that pull stays (5.5 kg in one
    # record), and the turns of the lock would make it one of a filament that
    # is fed.  The samples come in late, so the print goes on by their time.
    def _handle_change(self, changing):
        self.changing = changing
        self.window.clear()
        self._note_begin()
    # The print begins, or goes on, with what is sent from now on: after the
    # moves that are queued, which may be the last ones of another print, or
    # of a tool change that failed
    def _note_begin(self):
        self.begins += 1
        begins = self.begins
        if self.changing:
            # (once that is over)
            self.begin = None
            return
        toolhead = self.printer.lookup_object('toolhead')
        print_time, est_print_time, is_empty = toolhead.check_busy(
            self.reactor.monotonic())
        if is_empty:
            self.begin = max(print_time, est_print_time)
            return
        self.begin = None
        def on_time(print_time):
            if begins == self.begins:
                self.begin = print_time
        toolhead.register_lookahead_callback(on_time)
    # A tool is about to purge into the waste bin (indx_nozzle_cleaner.py),
    # with nothing moving
    def _handle_purge_position(self):
        self.purge = None
        tool = self.changer.tool
        if tool is None or not self.min_pull or not self._is_printing():
            return
        nozzles = self.printer.lookup_object('indx_nozzles', None)
        if (nozzles is not None
            and nozzles.get_nozzle(tool).diameter > MAX_NOZZLE + .001):
            return
        auto_retract = self.changer.auto_retract
        if auto_retract is None or auto_retract.retracted[tool] is None:
            # (nobody knows how far the filament is from the tip)
            return
        mcu = self.printer.lookup_object('mcu')
        self.purge = PurgeCheck(
            tool, mcu.estimated_print_time(self.reactor.monotonic()),
            auto_retract.retracted[tool], self.min_pull)
    # ... and it leaves the bin, after the moves that are queued now
    def _handle_leaves_bin(self):
        purge = self.purge
        if purge is None:
            return
        def note_end(print_time):
            purge.end = print_time
        self.printer.lookup_object('toolhead').register_lookahead_callback(
            note_end)

    # The samples of the load cell, some 40 at a time.  (The load cell
    # drops a client that answers False, and a client that fails would
    # take the others with it.)
    def _handle_samples(self, msg):
        try:
            self._look(msg['data'])
        except Exception:
            logging.exception("%s: samples of the load cell", self.name)
            self.window.clear()
            self.purge = None
        return True
    def _look(self, data):
        if not data or data[0][1] is None or data[0][1] != data[0][1]:
            # (the load cell is not calibrated)
            return
        # (first of all: _handle_job is told of another print by that)
        if not self._is_printing():
            self.window.clear()
            self.purge = None
            return
        # A pull at the filament makes the force smaller, a nozzle that
        # presses on the bed makes it larger
        rows = []
        if self.begin is not None:
            rows = [(row[0], -row[1]) for row in data if row[0] >= self.begin]
        while self.switches and self.switches[0][0] <= data[-1][0]:
            when, watching = self.switches.popleft()
            # (what came before a switch is looked at as it was until then)
            self._look_at_pull([row for row in rows if row[0] < when])
            rows = [row for row in rows if row[0] >= when]
            if watching == self.watching:
                continue
            self.watching = watching
            self.window.clear()
            if self.purge is not None and when > self.purge.begin:
                self.purge.alarm = False
        if self.purge is not None:
            self._look_at_purge(data)
        self._look_at_pull(rows)
    def _look_at_pull(self, samples):
        best = self.window.feed(samples)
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
            self._act(tool, "stuck", pull)
    # Where the motor of the extruder was (mm).  find_past_position() can
    # not be followed from one batch to the next: when the printer pushes
    # filament forth by itself (force_move) it counts from 0 for as long as
    # that is being planned, and from somewhere else before and after it.
    def _motor_place(self, print_time):
        stepper = self.changer.e_stepper
        return (stepper.get_past_mcu_position(print_time)
                * stepper.get_step_dist())
    def _look_at_purge(self, data):
        purge, last = self.purge, data[-1][0]
        if data[0][0] < purge.begin or last <= data[0][0]:
            return
        if self.changer.tool != purge.tool or not self._is_printing():
            self.purge = None
            return
        leaves = purge.end is not None and last > purge.end
        if leaves:
            # (what came before the nozzle left the bin still counts)
            data = [row for row in data if row[0] <= purge.end]
        pull = None
        if len(data) > 1:
            start, end = data[0][0], data[-1][0]
            pull = purge.feed(start, end,
                              -sum([row[1] for row in data]) / len(data),
                              self._motor_place(start),
                              self._motor_place(end))
        if leaves and not purge.done:
            pull, purge.done = purge.best, True
        if purge.done:
            self.purge = None
        if pull is None:
            return
        lowest = self.purge_pulls[purge.tool]
        if lowest is None or pull < lowest:
            self.purge_pulls[purge.tool] = pull
        if pull < self.min_pull:
            logging.info("%s: tool %d purges with a pull of %.0f g (at least"
                         " %.0f g)", self.name, purge.tool, pull,
                         self.min_pull)
            if self.watching and purge.alarm and not self.acting:
                self._act(purge.tool, "empty", pull)
    def _act(self, tool, cause, pull):
        self.acting = True
        job = self.changer.current_job(False)[0]
        self.reactor.register_callback(
            lambda e: self._found(job, tool, cause, pull))
    # A print is a file that the printer prints, or one that a host prints
    # by sending its g-code.  (is_printing brings the job up to date.)
    def _is_printing(self):
        return (self.changer.is_printing()
                and self.changer.current_job(False)[2] == "printing")
    def _describe_peaks(self):
        return ", ".join(["T%d %.1f kg" % (tool, pull / 1000.)
                          for tool, pull in enumerate(self.peaks) if pull])
    def _describe_purges(self):
        return ", ".join(["T%d %.1f kg" % (tool, pull / 1000.)
                          for tool, pull in enumerate(self.purge_pulls)
                          if pull is not None])

    def _found(self, job, tool, cause, pull):
        # (an error in a callback of the reactor would stop klippy)
        try:
            # Between two commands of the print
            with self.gcode.get_mutex():
                self._handle_found(job, tool, cause, pull)
            if (self.stuck_tool == tool
                and self.changer.current_job(False)[2] == "paused"):
                self.printer.send_event("indx_beeper:needs_user")
        except Exception:
            logging.exception("%s: filament of tool %d (%s)", self.name,
                              tool, cause)
        self.window.clear()
        self.acting = False
    def _handle_found(self, job, tool, cause, pull):
        # This had to wait for the command that was running, which may
        # have been a tool change, a pause, or the end of the print.  (And
        # another one may have begun since, with the same tool: #437)
        if (self.changer.tool != tool or not self.enabled
            or not self._is_printing()
            or self.changer.current_job(False)[0] != job):
            logging.info("%s: tool %d pulled with %.0f g (%s), but does not"
                         " print any more", self.name, tool, pull, cause)
            return
        logging.info("%s: the filament of tool %d: %s (%.0f g, limits %.0f"
                     " and %.0f g)", self.name, tool, cause, pull,
                     self.min_pull, self.limit)
        if cause == "stuck":
            msg = ("Tool %d's filament is stuck. The extruder is pulling with"
                   " %.1f kg. Check that the spool turns freely. If it does,"
                   " the nozzle may be partly clogged"
                   % (tool, pull / 1000.))
        else:
            msg = ("Tool %d isn't feeding. Its extruder turned during the"
                   " purge, but pulled with only %.1f kg more than at rest"
                   % (tool, max(0., pull) / 1000.))
        self.gcode.respond_info(msg)
        self.stuck_job, self.stuck_tool, self.cause = job, tool, cause
        script = self.scripts.get(cause)
        if script is not None:
            try:
                context = script.create_template_context()
                context['tool'] = tool
                self.gcode.run_script_from_command(
                    script.render(context) + "\nM400")
                return
            except Exception as e:
                if getattr(e, 'is_asked', False):
                    # (the print is being canceled: that has the next turn)
                    return
                logging.exception("%s: %s_gcode", self.name, cause)
            # A script that failed must not leave the print going on.  (Its
            # PAUSE fails when the print is over, and a host may have begun
            # the next one in it, #502)
            if (self.printer.is_shutdown() or not self._is_printing()
                or self.changer.current_job(False)[0] != job):
                return
        if not self.printer.lookup_object('pause_resume').send_pause_command():
            # (the print came to its end before it could stop)
            return
        if script is not None:
            self.gcode.respond_info(
                "The next step failed (see the log), so the print is paused")
        self.gcode.run_script_from_command("PAUSE\nM400")

    def _switch(self, enable):
        # (a print that has just begun: its switch is not one of the last)
        self.changer.current_job()
        self.enabled = enable
        # (a switch that is still on its way when its print ends must not
        # come through afterwards, into the next print)
        prints = self.prints_over
        def on_time(print_time):
            if prints == self.prints_over:
                self.switches.append((print_time, enable))
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.register_lookahead_callback(on_time)
    cmd_M591_help = ("Stuck filament detection: S1 turns it on, S0 turns it"
                     " off, R resets it to the configuration, no parameter"
                     " reports the setting")
    def cmd_M591(self, gcmd):
        params = gcmd.get_command_parameters()
        if 'R' in params:
            self._switch(self.default)
        elif 'S' in params:
            self._switch(bool(gcmd.get_int('S', minval=0, maxval=1)))
            if 'P' in params:
                gcmd.respond_info(
                    "M591 P: to keep this setting, add 'enable: %s' to [%s] in"
                    " the printer configuration" % (self.enabled, self.name))
        else:
            msg = ("Stuck filament detection: %s (limit: a pull of %.1f kg)"
                   % ("on" if self.enabled else "off",
                                  self.limit / 1000.))
            if any(self.peaks):
                msg += ("\nHighest pull in the last print: %s"
                        % (self._describe_peaks(),))
            if self._describe_purges():
                msg += ("\nLowest pull during a purge: %s (at least %.1f kg"
                        " expected)"
                        % (self._describe_purges(), self.min_pull / 1000.))
            gcmd.respond_info(msg)
    def get_status(self, eventtime):
        return {'enabled': self.enabled, 'limit': self.limit,
                'min_pull': self.min_pull,
                'stuck_tool': self.stuck_tool, 'stuck_job': self.stuck_job,
                'cause': self.cause,
                'highest_pull': [round(pull) for pull in self.peaks],
                'purge_pull': [None if pull is None else round(pull)
                               for pull in self.purge_pulls]}

def load_config(config):
    return IndxStuckFilament(config)
