#!/usr/bin/env python3
# What [indx_auto_retract] pushes forth before an extrusion, and what it
# leaves to g-code; and its count of the rams that end in the waste bin
# (klippy/extras/indx_auto_retract.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_auto_retract as ar

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeHeater:
    can_extrude = True

class FakeExtruder:
    max_e_velocity = 100.

class FakeToolhead:
    def wait_moves(self):
        pass

# The motor of the extruder: what the printer itself moves it by
class FakeChanger:
    finish_lock = False
    def __init__(self):
        self.heater = FakeHeater()
        self.extruder = FakeExtruder()
        self.toolhead = FakeToolhead()
        self.tool = 0
        self.moved = []
    def _enable_lock_motor(self):
        pass
    def _lock_move(self, dist, speed):
        self.moved.append(dist)
    def note_extruded(self, dist):
        pass

class FakeCleaner:
    def __init__(self, inside):
        self.inside = inside
        self.ran = []
    def is_inside_bin(self):
        return self.inside
    def _check_homed(self):
        pass
    def _approach(self):
        pass
    def run_sequence(self, name):
        self.ran.append(name)
        self.inside = True
    def _leave(self):
        self.ran.append("leave")
        self.inside = False

class FakeGcode:
    def run_script_from_command(self, script):
        pass

class FakePrinter:
    def __init__(self, cleaner):
        self.cleaner = cleaner
    def lookup_object(self, name, default=None):
        if name == 'indx_nozzle_cleaner':
            return self.cleaner
        return default

def make(cleaner=None):
    obj = object.__new__(ar.IndxAutoRetract)
    obj.printer = FakePrinter(cleaner)
    obj.gcode = FakeGcode()
    obj.changer = FakeChanger()
    obj.tool_count = 8
    obj.state_file = None
    obj.retracted = [0.] + [None] * 7
    obj.auto = [False] * 8
    obj.by_gcode = [0.] * 8
    obj.unknown_net = [0.] * 8
    obj.unknown_peak = [0.] * 8
    obj.dirty = set()
    obj.bin_rams = 0
    # (no heater here)
    obj._heat_for = lambda tool: 0.
    obj._restore_temp = lambda target: None
    return obj

# A move of g-code, as the tool changer tells it.  Returns what the
# printer moved the filament by before it.
def gcode_move(obj, delta_e):
    del obj.changer.moved[:]
    obj.prepare_move(delta_e)
    obj.note_move(delta_e)
    return sum(obj.changer.moved)

def state(obj):
    return (round(obj.retracted[0], 3), obj.auto[0], round(obj.by_gcode[0], 3))

def test_pause_after_a_purge():
    # The printer has pulled back by itself (after a purge); the print
    # extrudes: all of it is pushed forth first
    obj = make()
    obj._set(0, 8., True)
    check(gcode_move(obj, 2.) == 8. and state(obj) == (0., False, 0.),
          "an extrusion after the printer's own retraction: %s"
          % (state(obj),))
    # ... but the print is paused before that.  The pause pulls back 1mm
    # and the resume pushes 1mm: that 1mm is the one of the pause, and
    # nothing leaves the nozzle
    obj._set(0, 8., True)
    check(gcode_move(obj, -1.) == 0. and state(obj) == (9., True, 1.),
          "the pause: %s" % (state(obj),))
    check(gcode_move(obj, 1.) == 8. and state(obj) == (0., False, 0.),
          "the resume: %s" % (state(obj),))
    check(gcode_move(obj, 2.) == 0. and state(obj) == (0., False, 0.),
          "the print goes on: %s" % (state(obj),))
    # A resume that pushes less than was pulled back leaves the rest to
    # g-code, as a retraction of a print is
    obj._set(0, 8., True)
    gcode_move(obj, -1.)
    gcode_move(obj, -0.8)
    check(state(obj) == (9.8, True, 1.8), "two retractions: %s"
          % (state(obj),))
    check(gcode_move(obj, 1.) == 8. and state(obj) == (0.8, False, 0.),
          "the first of two extrusions: %s" % (state(obj),))
    check(gcode_move(obj, 0.8) == 0. and state(obj) == (0., False, 0.),
          "the second: %s" % (state(obj),))
    # A retraction of a print, with nothing of the printer's: as before
    check(gcode_move(obj, -0.8) == 0. and state(obj) == (0.8, False, 0.)
          and gcode_move(obj, 0.8) == 0. and state(obj) == (0., False, 0.),
          "a retraction of a print: %s" % (state(obj),))
    # A new print: what is pulled back then is all the printer's to push
    obj._set(0, 8., True)
    gcode_move(obj, -1.)
    obj._new_job()
    check(state(obj) == (9., True, 0.) and gcode_move(obj, 1.) == 9.
          and state(obj) == (0., False, 0.), "a new print: %s"
          % (state(obj),))
    # The printer is asked to pull back while the print is paused: it is
    # pulled back already, and the 1mm of the pause stays g-code's
    obj._set(0, 8., True)
    gcode_move(obj, -1.)
    del obj.changer.moved[:]
    obj.retract_from_nozzle(park=False)
    check(obj.changer.moved == [] and state(obj) == (9., True, 1.),
          "a retraction of the printer in a pause: %s, %s"
          % (obj.changer.moved, state(obj)))
    check(gcode_move(obj, 1.) == 8. and state(obj) == (0., False, 0.),
          "the resume after it: %s" % (state(obj),))
    # ... and one of a print that is as long as the printer's becomes the
    # printer's
    obj._set(0, 8.5, False)
    obj.retract_from_nozzle(park=False)
    check(state(obj) == (8.5, True, 0.), "a long retraction of a print: %s"
          % (state(obj),))

def test_bin_rams():
    # In the bin already (the purge of the cleaner, PURGE_FILAMENT)
    cleaner = FakeCleaner(inside=True)
    obj = make(cleaner)
    obj.retract_from_nozzle(park=False)
    check(obj.bin_rams == 1 and cleaner.ran == [], "a ram in the bin: %d, %s"
          % (obj.bin_rams, cleaner.ran))
    check(obj.get_status(0.)['bin_rams'] == 1, "the status")
    # Pulled back already: no ram
    obj.retract_from_nozzle(park=False)
    check(obj.bin_rams == 1, "no ram of a nozzle that is empty")
    # Taken to the bin for it
    cleaner = FakeCleaner(inside=False)
    obj = make(cleaner)
    obj.retract_from_nozzle(park=True)
    check(obj.bin_rams == 1 and cleaner.ran == ["enter_cleaner", "leave"],
          "a ram over the bin: %d, %s" % (obj.bin_rams, cleaner.ran))
    # Where the head is (PARK=0, away from the bin): not in the bin
    cleaner = FakeCleaner(inside=False)
    obj = make(cleaner)
    obj.retract_from_nozzle(park=False)
    check(obj.bin_rams == 0 and cleaner.ran == [], "a ram elsewhere: %d"
          % (obj.bin_rams,))
    # A printer without a cleaner
    obj = make(None)
    obj.retract_from_nozzle()
    check(obj.bin_rams == 0, "no cleaner")

if __name__ == "__main__":
    test_pause_after_a_purge()
    print("ok   a pause before the first extrusion after a purge")
    test_bin_rams()
    print("ok   the rams that end in the waste bin")
    print("PASSED")
