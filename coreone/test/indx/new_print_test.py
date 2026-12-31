#!/usr/bin/env python3
# What belongs to one print, and which print that is: one of a file on
# the virtual SD card, or one that a host streams line by line, which
# print_stats knows nothing of.  With the print job of the real tool
# changer:
#
# - what a print left pulled back is the printer's to push forth in the
#   next one (klippy/extras/indx_auto_retract.py)
# - the pressure advance that was calibrated in a print is not used in
#   the next one (indx_pressure_advance.py)
# - the fan of the docks that a print turned on goes off when it is over
#   (indx_gcode.py)
# - speed and flow are at 100 % when the next one starts, and the Z offset
#   is at 0 (indx_gcode.py)
# - a pause at a layer of Mainsail that a print did not get to does not
#   pause the next one (indx_gcode.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, os, shlex, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
sys.path.insert(0, TEST_DIR)
from extras import (gcode_macro, gcode_move, indx_auto_retract, indx_gcode,
                    indx_pressure_advance)
import gcode as klippy_gcode
import macros_test
import print_job_test

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeGcode:
    def __init__(self):
        self.said = []
    def register_command(self, cmd, func, desc=None):
        pass
    def respond_info(self, msg, log=True):
        self.said.append(msg)
    respond_raw = respond_info
    def create_gcode_command(self, command, commandline, params):
        return klippy_gcode.GCodeCommand(self, command, commandline, params,
                                         False)

class FakeFan:
    speed = 0.
    def __init__(self):
        self.fan = self
    def set_speed_from_command(self, value):
        self.speed = value
    set_speed = set_speed_from_command

class FakeConfig:
    def __init__(self, printer, name):
        self.printer, self.name = printer, name
    def get_printer(self):
        return self.printer
    def get_name(self):
        return self.name
    def get(self, option, default=None):
        return default
    def getfloat(self, option, default=None, **limits):
        return default
    getboolean = get

TOOL = 1

class Machine(print_job_test.Machine):
    def __init__(self):
        self.handlers = {}
        print_job_test.Machine.__init__(self)
        self.changer.tool = TOOL
        self.objects.update({
            'gcode': FakeGcode(), 'indx_toolchanger': self.changer,
            'indx_nozzle_cleaner': None})
        self.retract = indx_auto_retract.IndxAutoRetract(
            FakeConfig(self, "indx_auto_retract"))
        self.pa = indx_pressure_advance.IndxPressureAdvance(
            FakeConfig(self, "indx_pressure_advance"))
        self.gcode = object.__new__(indx_gcode.IndxGcode)
        self.gcode.printer, self.gcode.changer = self, self.changer
        self.gcode.reactor, self.gcode.dock_fan = self, FakeFan()
        self.gcode.dock_fan_in_print = False
        self.gcode.dock_fan_timer = None
        self.fan_timer = self.NEVER
        # (klippy's own, as far as M220 and M221 need it)
        self.move = move = object.__new__(gcode_move.GCodeMove)
        move.printer, move.Coord = self, lambda pos: tuple(pos)
        move.absolute_coord, move.absolute_extrude = True, False
        move.base_position, move.last_position = [0.] * 4, [0., 0., 0., 50.]
        move.homing_position, move.axis_map = [0.] * 4, {}
        move.speed, move.speed_factor = 25., 1. / 60.
        move.extrude_factor = 1.
        self.objects['gcode_move'] = move
        self.gcode.gcode = self.objects['gcode']
        self.gcode._watch_prints()
        self.gcode.print_area = None
    # The printer and the reactor of the modules
    NEVER = 9999999999999999.
    def monotonic(self):
        return self.reactor.now
    def update_timer(self, timer, waketime):
        self.fan_timer = waketime
    def get_reactor(self):
        return self.reactor
    def get_start_args(self):
        return {'debugoutput': "none"}
    def load_object(self, config, name):
        return self.objects[name]
    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)
    def send_event(self, event, *params):
        for callback in self.handlers.get(event, []):
            callback(*params)
    # What a print leaves: 2mm that its g-code pulled back, a pressure
    # advance, one that did not work out, and one that was not made yet
    def leaves(self):
        self.retract._set(TOOL, 2., False)
        self.pa.results[TOOL] = 0.03
        self.pa.failures[2], self.pa.requests[3] = "failed", object()
    # Whether that is of the print that there is
    def is_kept(self, what):
        kept = not self.retract.auto[TOOL]
        pa = (self.pa.results[TOOL], self.pa.failures[2],
              self.pa.requests[3])
        check(self.retract.retracted[TOOL] == 2.
              and (None not in pa if kept else pa == (None,) * 3),
              "%s: the retraction is %s, the pressure advance %s"
              % (what, "its own" if kept else "an earlier one's", pa))
        return kept
    # The speed and the flow in percent, and M220 and M221
    def factors(self):
        status = self.move.get_status()
        return (round(status['speed_factor'] * 100),
                round(status['extrude_factor'] * 100))
    def set_factors(self, speed, flow):
        gcmd = self.objects['gcode'].create_gcode_command
        self.move.cmd_M220(gcmd("M220", "", {'S': "%d" % (speed,)}))
        self.move.cmd_M221(gcmd("M221", "", {'S': "%d" % (flow,)}))
    # M106 P6 S255, and the time that goes by
    def dock_fan_on(self):
        self.gcode._set_dock_fan(1.)
    def dock_fan_runs(self):
        self.poll()
        while self.fan_timer < self.reactor.now:
            self.fan_timer = self.gcode._check_dock_fan(self.fan_timer)
        return bool(self.gcode.dock_fan.speed)
    # Prints
    def loads(self):
        self.objects['print_stats'].state = "standby"
        self.send_event("virtual_sdcard:reset_file")
    def file_starts(self):
        self.objects['print_stats'].start()
    def file_state(self, state):
        self.objects['print_stats'].state = state
    def host_is_seen(self):
        self.host_streams()
        self.poll()
        check(self.look()[1:] == ("host", "printing"), "the host's print is"
              " not seen: %s" % (self.look(),))
    def host_stops(self):
        self.nozzle.target = 0.
        self.stops()
        self.poll()

# The print after one of a file, and after one of a host
def test_next_print():
    # A file, then a file
    m = Machine()
    m.loads()
    m.file_starts()
    m.leaves()
    m.file_state("complete")
    m.poll()
    m.loads()
    check(not m.is_kept("a file after a file"), "a file after a file")
    # A file, then a host that says that it begins
    m = Machine()
    m.loads()
    m.file_starts()
    m.leaves()
    m.file_state("complete")
    m.host_print('start')
    check(not m.is_kept("a host after a file"), "a host after a file")
    # A host, then a host or a file.  One that did not say that it begins
    # is seen by its moves, and is over with its heaters off.
    for marked in (False, True):
        for host_next in (False, True):
            what = "%s after a host (%s)" % (
                "a host" if host_next else "a file",
                "announced" if marked else "seen by its moves")
            m = Machine()
            if marked:
                m.host_print('start')
            m.host_is_seen()
            m.leaves()
            m.poll()
            check(m.is_kept("in the print"), "it is lost in its own print: "
                  + what)
            if marked:
                m.host_print('end')
            m.host_stops()
            if not host_next:
                m.loads()
            elif marked:
                m.host_print('start')
            else:
                m.nozzle.target = 215.
                m.host_is_seen()
            check(not m.is_kept(what), what)

# What a file asked for and did not get to is gone with its end, however that
# comes: a purge by hand makes no calibration then, and a host that says nothing
# of its print doesn't probe the area of the file (M555).  What was measured is
# shown on
def test_file_over():
    for state in ("paused", "complete", "cancelled", "error"):
        m = Machine()
        m.loads()
        m.file_starts()
        m.leaves()
        m.gcode.cmd_M555(m.objects['gcode'].create_gcode_command(
            "M555", "", {'X': "10", 'Y': "20", 'W': "30", 'H': "40"}))
        m.poll()
        m.file_state(state)
        m.poll()
        over = state != "paused"
        check((not any(m.pa.requests)) == over
              and m.pa.results[TOOL] == 0.03 and m.pa.failures[2] == "failed"
              and m.gcode.print_area == (None if over
                                         else (10., 20., 40., 60.)),
              "%s: %s, %s, %s" % (state, m.pa.requests, m.pa.results,
                                  m.gcode.print_area))

# What is no new print: the word of a host while a file prints or is
# paused, a file that is loaded while a host prints, a pause, and a host's
# print that is seen by its moves (it has begun long ago)
def test_same_print():
    for state in ("printing", "paused"):
        for marker in ('start', 'end', 'pause'):
            m = Machine()
            m.loads()
            m.file_starts()
            m.leaves()
            m.file_state(state)
            m.host_print(marker)
            what = "HOST_PRINT STATE=%s, the file is %s" % (marker, state)
            check(m.is_kept(what), what)
    for paused in (False, True):
        m = Machine()
        m.host_print('start')
        m.host_is_seen()
        m.leaves()
        if paused:
            m.host_print('pause')
        m.loads()
        what = "a file is loaded while a host prints (paused: %s)" % (paused,)
        check(m.is_kept(what), what)
    m = Machine()
    m.leaves()
    m.host_is_seen()
    check(m.is_kept("seen by its moves"), "a print that is seen late")

# A host that hands its print to a file (HOST_PRINT STATE=start, M23, M24):
# it begins with the first of these, and what it asks then is the file's
def test_handoff():
    m = Machine()
    m.leaves()
    m.host_print('start')
    check(not m.is_kept("the start"), "the start of a hand-off")
    m.leaves()
    m.loads()
    m.file_starts()
    m.poll()
    check(m.is_kept("the file"), "the file that a host handed over")
    m.host_print('end')
    check(m.is_kept("the file"), "the end of the host's print, in the file")

# On as long as the print runs or is paused, off once it is over, and left
# alone where nobody prints (also in a pause without a print)
def test_dock_fan():
    def file_starts(m):
        m.file_starts()
    def file_ends(m):
        m.file_state("cancelled")
    def file_pauses(m):
        m.file_state("paused")
    def host_starts(m):
        m.host_print('start')
    def host_ends(m):
        m.host_print('end')
    def host_pauses(m):
        m.host_print('pause')
    def host_is_seen(m):
        m.host_is_seen()
    def host_stops(m):
        m.host_stops()
    for starts, pauses, ends in (
            (file_starts, file_pauses, file_ends),
            (host_starts, host_pauses, host_ends),
            (host_is_seen, host_pauses, host_ends),
            (host_is_seen, None, host_stops)):
        what = starts.__name__
        m = Machine()
        starts(m)
        m.dock_fan_on()
        check(m.dock_fan_runs(), "%s: off in the print" % (what,))
        if pauses is not None:
            pauses(m)
            check(m.dock_fan_runs(), "%s: off in a pause" % (what,))
        ends(m)
        check(not m.dock_fan_runs(), "%s: on after the print" % (what,))
        # (turned on by hand: nothing turns it off)
        m.dock_fan_on()
        check(m.dock_fan_runs(), "%s: off at idle" % (what,))
    m = Machine()
    m.objects['pause_resume'].is_paused = True
    m.dock_fan_on()
    check(m.dock_fan_runs(), "off in a pause without a print")
    # A print of a host that the last check of its stream did not see yet
    m = Machine()
    m.host_streams()
    m.dock_fan_on()
    check(m.gcode.dock_fan_in_print, "the fan of a print that just began")

# Speed and flow: what a print was given ends with it, and what is set
# before a print is loaded is not for it either.  What the print sets
# stays, however late the end of the one before it is seen.
def test_factors():
    FULL, SET, OWN = (100, 100), (150, 90), (80, 95)
    def is_at(m, want, what):
        check(m.factors() == want, "%s: speed and flow are at %s, not %s"
              % (what, m.factors(), want))
    # A file, then a file: with and without a look between them
    for state in ("complete", "cancelled", "error"):
        for looked in (True, False):
            what = "a file that ended with %s, %slooked at" % (
                state, "" if looked else "not ")
            m = Machine()
            m.loads()
            m.file_starts()
            m.poll()
            m.set_factors(*SET)
            m.poll()
            is_at(m, SET, "in the print")
            m.file_state(state)
            if looked:
                m.poll()
                is_at(m, FULL, what)
                check(len(m.objects['gcode'].said) == 1
                      and "150% and 90%" in m.objects['gcode'].said[0],
                      "what is said: %s" % (m.objects['gcode'].said,))
                m.set_factors(*SET)
            # (SDCARD_PRINT_FILE looks before it loads the file)
            m.changer.host_job()
            m.loads()
            is_at(m, FULL, "the next print after " + what)
            m.file_starts()
            # Its first lines, before anybody looks
            m.set_factors(*OWN)
            for i in range(3):
                m.poll()
            is_at(m, OWN, "what the next print sets, after " + what)
            m.file_state("paused")
            m.poll()
            m.file_state("printing")
            m.poll()
            is_at(m, OWN, "after a pause")
    # The text on the display goes with them: it is of something before
    m = Machine()
    class Display:
        message = "Unloading T4"
    m.objects['display_status'] = display = Display()
    m.loads()
    check(display.message is None, "the display says '%s' in the next print"
          % (display.message,))
    # A host, then a host or a file
    for marked in (False, True):
        what = "announced" if marked else "seen by its moves"
        m = Machine()
        if marked:
            m.set_factors(*SET)
            m.host_print('start')
            is_at(m, FULL, "a host's print that begins")
        m.set_factors(*OWN)
        m.host_is_seen()
        is_at(m, OWN, "what a host's print sets, " + what)
        if marked:
            m.host_print('pause')
            m.host_print('resume')
            is_at(m, OWN, "a host's pause")
            m.host_print('end')
        m.host_stops()
        is_at(m, FULL, "after a host's print, " + what)
    # A host that hands its print to a file: from its start on they are
    # those of the print, also when the job of the host is seen to end
    m = Machine()
    m.host_print('start')
    m.set_factors(*OWN)
    m.loads()
    is_at(m, OWN, "the file is loaded")
    m.file_starts()
    m.poll()
    is_at(m, OWN, "the file prints")
    m.host_print('end')
    is_at(m, OWN, "the end of the host's print, in the file")
    m.file_state("complete")
    m.poll()
    is_at(m, FULL, "the end of the file")
    # Nothing to set back: nothing is said
    m = Machine()
    m.loads()
    m.file_starts()
    m.file_state("complete")
    m.poll()
    check(not m.objects['gcode'].said, "said: %s" % (
        m.objects['gcode'].said,))
    # Where the filament is stays what it is called: no step of the
    # extruder comes of it
    m = Machine()
    m.move.absolute_extrude = True
    m.set_factors(100, 50)
    before = m.move._get_gcode_position()[3]
    m.loads()
    check(m.factors() == FULL
          and abs(m.move._get_gcode_position()[3] - before) < 1e-6,
          "E is called %.3f, was %.3f"
          % (m.move._get_gcode_position()[3], before))

# The Z offset (SET_GCODE_OFFSET, the "Live Z" of a screen) goes the same
# way.  The head stays where it is, and the offsets of X and Y are none of
# this.
def test_z_offset():
    def give(m, **offset):
        m.move.cmd_SET_GCODE_OFFSET(m.objects['gcode'].create_gcode_command(
            "SET_GCODE_OFFSET", "", {k: "%s" % (v,)
                                     for k, v in offset.items()}))
    def is_at(m, want, what):
        got = m.move.get_status()['homing_origin'][2]
        check(abs(got - want) < 1e-9 and abs(m.move.base_position[2] - want)
              < 1e-9, "%s: the Z offset is %s, not %s" % (what, got, want))
    for state in ("complete", "cancelled", "error"):
        for looked in (True, False):
            what = "a file that ended with %s, %slooked at" % (
                state, "" if looked else "not ")
            m = Machine()
            m.move.last_position = [10., 20., 5., 0.]
            m.loads()
            m.file_starts()
            m.poll()
            give(m, Z=-.05, X=1.)
            m.poll()
            m.file_state("paused")
            m.poll()
            m.file_state("printing")
            m.poll()
            is_at(m, -.05, "in the print")
            m.file_state(state)
            if looked:
                m.poll()
                is_at(m, 0., what)
                check(m.objects['gcode'].said == [
                    "The Z offset is back at 0 for the next print (it was"
                    " -0.050 mm)"], "what is said: %s"
                    % (m.objects['gcode'].said,))
                give(m, Z=.3)
            m.changer.host_job()
            m.loads()
            is_at(m, 0., "the next print after " + what)
            check(m.move.last_position == [10., 20., 5., 0.]
                  and m.move.homing_position[0] == 1., "what moved: %s, %s"
                  % (m.move.last_position, m.move.homing_position))
            m.file_starts()
            give(m, Z=.1)
            for i in range(3):
                m.poll()
            is_at(m, .1, "what the next print sets, after " + what)
    # A host
    m = Machine()
    give(m, Z=.2)
    m.host_print('start')
    is_at(m, 0., "a host's print that begins")
    give(m, Z=-.1)
    m.host_is_seen()
    m.host_print('pause')
    m.host_print('resume')
    is_at(m, -.1, "a host's print")
    m.host_print('end')
    m.host_stops()
    is_at(m, 0., "after a host's print")
    # ... that hands its print to a file
    m = Machine()
    m.host_print('start')
    give(m, Z=-.1)
    m.loads()
    m.file_starts()
    m.poll()
    m.host_print('end')
    is_at(m, -.1, "the file of a host")
    # A printer that keeps an offset for each build sheet ([sheets])
    m = Machine()
    class Sheets:
        offset = -.12
        def get_status(self, eventtime):
            return {'active': "smooth", 'offset': self.offset}
    m.objects['sheets'] = sheets = Sheets()
    give(m, Z=-.12)
    m.loads()
    is_at(m, -.12, "the offset of the sheet")
    check(not m.objects['gcode'].said, "nothing to set back, said: %s"
          % (m.objects['gcode'].said,))
    m.file_starts()
    m.poll()
    give(m, Z=-.2)
    m.file_state("complete")
    m.poll()
    is_at(m, -.12, "back at the offset of the sheet")
    check(m.objects['gcode'].said == [
        "The Z offset is back at -0.120 mm, that of the build sheet, for the"
        " next print (it was -0.200 mm)"], "what is said: %s"
        % (m.objects['gcode'].said,))
    sheets.offset = 0.
    m.loads()
    is_at(m, 0., "a sheet without an offset")

# Mainsail's "pause at next layer" and "pause at layer": two variables of
# the SET_PRINT_STATS_INFO of its mainsail.cfg, which its own commands set
# and its CANCEL_PRINT clears.  The macros that have to do with them are the
# real ones here, and so is klippy's macro object that has the variables.
LAYER_MACRO = "gcode_macro SET_PRINT_STATS_INFO"
class Mainsail:
    MACROS = ("SET_PAUSE_NEXT_LAYER", "SET_PAUSE_AT_LAYER",
              "SET_PRINT_STATS_INFO")
    # (the layer count of klippy, and what only tells or sets the variables)
    QUIET = {"SET_PRINT_STATS_INFO_BASE", "RESPOND", "SET_GCODE_VARIABLE"}
    def __init__(self, gcode):
        self.gcode = gcode
        self.env = gcode_macro.create_environment()
        self.parser = macros_test.read(macros_test.MAINSAIL_CFG)
        self.macro = object.__new__(gcode_macro.GCodeMacro)
        self.macro.variables = {
            name[len("variable_"):]: ast.literal_eval(value)
            for name, value in self.parser.items(LAYER_MACRO)
            if name.startswith("variable_")}
    # A line of a file or of a screen: returns the commands that came of
    # it and are none of these macros (a PAUSE is one of them)
    def runs(self, line):
        words = shlex.split(line.split(";")[0])
        params = dict(word.split("=", 1) for word in words[1:])
        if words[0] == "SET_GCODE_VARIABLE":
            check("gcode_macro " + params['MACRO'] == LAYER_MACRO, line)
            self.macro.cmd_SET_GCODE_VARIABLE(
                self.gcode.create_gcode_command(words[0], line, params))
        if words[0] not in self.MACROS:
            return words[:1]
        context = dict(self.macro.variables, params=params,
                       printer={LAYER_MACRO: self.macro.variables},
                       rawparams=" ".join(words[1:]))
        script = self.env.from_string(self.parser.get(
            "gcode_macro " + words[0], "gcode")).render(**context)
        return [ran for part in script.split("\n") if part.strip()
                for ran in self.runs(part)]
    def armed(self):
        return tuple(name for name in ("pause_next_layer", "pause_at_layer")
                     if self.macro.variables[name]['enable'])
    # The lines of a print of six layers that do more than count them
    def pauses(self):
        lines = ["SET_PRINT_STATS_INFO TOTAL_LAYER=6"] + [
            "SET_PRINT_STATS_INFO CURRENT_LAYER=%d" % (layer,)
            for layer in range(1, 7)]
        return [line.split()[1] for line in lines
                if set(self.runs(line)) - self.QUIET]
    # What Mainsail's CANCEL_PRINT would leave of the variables
    def cleared(self):
        other = Mainsail(self.gcode)
        other.macro.variables = self.macro.variables
        other.runs("SET_PAUSE_NEXT_LAYER ENABLE=0")
        other.runs("SET_PAUSE_AT_LAYER ENABLE=0 LAYER=0")
        return other.macro.variables

# One that a print did not get to ends with that print, however it ends:
# left set, it pauses the next print - "at next layer" at that one's first
# line, before it homes or heats (#557).  One that is set before a print
# starts is for that print, and stays.
def test_layer_pause():
    NEXT, AT = "SET_PAUSE_NEXT_LAYER ENABLE=1", "SET_PAUSE_AT_LAYER LAYER=5"
    SAID = ["The print is over, so the layer pause that it didn't reach"
            " (SET_PAUSE_NEXT_LAYER, SET_PAUSE_AT_LAYER) was cleared"]
    def machine():
        m = Machine()
        ms = Mainsail(m.objects['gcode'])
        m.objects[LAYER_MACRO] = ms.macro
        return m, ms
    def said(m):
        return m.objects['gcode'].said
    # (the macros of Mainsail as they are: what pauses, and where)
    m, ms = machine()
    check(ms.runs(NEXT) == ["SET_GCODE_VARIABLE"]
          and ms.armed() == ("pause_next_layer",)
          and ms.pauses() == ["TOTAL_LAYER=6"] and not ms.armed(),
          "Mainsail's pause at the next layer: %s" % (ms.macro.variables,))
    ms.runs(AT)
    check(ms.armed() == ("pause_at_layer",)
          and ms.pauses() == ["CURRENT_LAYER=5"] and not ms.armed(),
          "Mainsail's pause at a layer: %s" % (ms.macro.variables,))
    # A file that ends, with and without a look before the next one
    for sets in ((NEXT,), (AT,), (NEXT + " MACRO=M600", AT)):
        for state in ("complete", "cancelled", "error"):
            for looked in (True, False):
                what = "%s in a file that ended with %s, %slooked at" % (
                    " and ".join(sets), state, "" if looked else "not ")
                m, ms = machine()
                m.loads()
                m.file_starts()
                m.poll()
                for line in sets:
                    ms.runs(line)
                m.file_state("paused")
                m.poll()
                m.file_state("printing")
                m.poll()
                check(len(ms.armed()) == len(sets) and not said(m),
                      "%s: gone in its own print" % (what,))
                want = ms.cleared()
                m.file_state(state)
                at_look = SAID
                if looked:
                    m.poll()
                    at_look = list(said(m))
                # (SDCARD_PRINT_FILE looks before it loads the file)
                m.changer.host_job()
                m.loads()
                m.file_starts()
                paused = ms.pauses()
                check(not paused, "%s: the next print is paused at %s"
                      % (what, " and ".join(paused)))
                check(ms.macro.variables == want, "%s: left with %s, and a"
                      " cancel leaves %s" % (what, ms.macro.variables, want))
                check(said(m) == at_look == SAID, "%s: what is said: %s, and"
                      " when the end was seen %s" % (what, said(m), at_look))
    # Set before a print starts, the first one or one after another whose
    # end was seen: it is for that print.  Loading its file changes nothing
    for after in (False, True):
        m, ms = machine()
        if after:
            m.loads()
            m.file_starts()
            m.poll()
            m.file_state("complete")
            m.poll()
        ms.runs(AT)
        m.changer.host_job()
        m.loads()
        m.file_starts()
        m.poll()
        paused = ms.pauses()
        check(paused == ["CURRENT_LAYER=5"] and not said(m),
              "set before a print (after another: %s): it pauses at %s, said"
              " %s" % (after, paused, said(m)))
    # A print of a host, which says when it is over or is seen to be
    for marked in (False, True):
        what = "announced" if marked else "seen by its moves"
        m, ms = machine()
        if marked:
            ms.runs(AT)
            m.host_print('start')
            check(ms.armed(), "set before a host's print: gone at its start")
        m.host_is_seen()
        ms.runs(NEXT)
        m.poll()
        if marked:
            m.host_print('pause')
            m.host_print('resume')
        check(ms.armed() and not said(m), "a host's print, %s: gone in it"
              % (what,))
        if marked:
            m.host_print('end')
        m.host_stops()
        check(not ms.armed() and said(m) == SAID,
              "after a host's print, %s: set %s, said %s"
              % (what, ms.armed(), said(m)))
    # A host that hands its print to a file: one print, to the file's end
    m, ms = machine()
    m.host_print('start')
    ms.runs(AT)
    m.loads()
    m.file_starts()
    m.poll()
    check(ms.armed(), "gone when the file of a host prints")
    m.host_print('end')
    check(ms.armed(), "gone at the end of the host's print, in the file")
    m.file_state("complete")
    m.poll()
    check(not ms.armed(), "still set after the file of a host")
    # Nothing set, a macro of that name that is not Mainsail's, or none:
    # nothing is done, and nothing said
    for variables in ({}, {'pause_next_layer': True, 'pause_at_layer': 5},
                      None):
        m, ms = machine()
        if variables is None:
            del m.objects[LAYER_MACRO]
        elif variables:
            ms.macro.variables = variables
        before = ms.macro.variables
        m.loads()
        m.file_starts()
        m.poll()
        m.file_state("complete")
        m.poll()
        check(ms.macro.variables is before and not said(m),
              "%s: %s, said %s" % (variables, ms.macro.variables, said(m)))

if __name__ == "__main__":
    for test in (test_next_print, test_file_over, test_same_print, test_handoff,
                 test_dock_fan, test_factors, test_z_offset,
                 test_layer_pause):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")
