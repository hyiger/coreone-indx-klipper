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
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
sys.path.insert(0, TEST_DIR)
from extras import (gcode_move, indx_auto_retract, indx_gcode,
                    indx_pressure_advance)
import gcode as klippy_gcode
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

if __name__ == "__main__":
    for test in (test_next_print, test_file_over, test_same_print, test_handoff,
                 test_dock_fan, test_factors, test_z_offset):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")
