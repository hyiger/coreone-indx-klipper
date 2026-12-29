#!/usr/bin/env python3
# What [indx_auto_retract] pushes forth before an extrusion, and what it
# leaves to g-code; and its count of the rams that end in the waste bin
# (klippy/extras/indx_auto_retract.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, tempfile
from unittest import mock

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_auto_retract as ar
from extras import indx_toolchanger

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
    def count_fed(self, dist):
        self.fed = getattr(self, 'fed', 0.) + dist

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
    obj.name, obj.state_file = "indx_auto_retract", None
    obj.is_unsaved = False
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

# The lock of a nozzle that was just picked is tightened before the first
# retraction: forth and back by the printer itself.  That is not a
# retraction of g-code, and the pause of 1mm stays one of 1mm.
class FakeLockToolhead:
    def get_position(self):
        return [0., 0., 0., 10.]

def test_lock():
    # What the tool changer tells of it
    notes = []
    class Notes:
        def note_move(self, delta_e, own=False):
            notes.append((delta_e, own))
    changer = object.__new__(indx_toolchanger.IndxToolchanger)
    changer.auto_retract = Notes()
    changer.tool = None
    changer.toolhead = FakeLockToolhead()
    changer.finish_lock = 1.2
    changer.lock_speed = 5.
    changer._enable_lock_motor = lambda: None
    changer._lock_move = lambda dist, speed: None
    check(changer._track_extrusion(9.) == 0.
          and notes == [(1.2, True), (-1.2, True)] and not changer.finish_lock,
          "the tool changer tells of the lock: %s" % (notes,))
    changer.note_e_move(-1.)
    check(notes[-1] == (-1., False), "and of g-code: %s" % (notes[-1],))
    # ... and what becomes of it
    obj = make()
    obj._set(0, 8., True)
    obj.note_move(1.2, own=True)
    check(state(obj) == (6.8, True, 0.), "the lock, forth: %s" % (state(obj),))
    obj.note_move(-1.2, own=True)
    check(state(obj) == (8., True, 0.), "the lock, back: %s" % (state(obj),))
    check(gcode_move(obj, -1.) == 0. and state(obj) == (9., True, 1.),
          "the pause after it: %s" % (state(obj),))
    check(gcode_move(obj, 1.) == 8. and state(obj) == (0., False, 0.),
          "the resume after it: %s" % (state(obj),))
    # A lock that is tightened after the pause pulled back: the 1mm of the
    # pause stays the pause's
    obj._set(0, 8., True)
    gcode_move(obj, -1.)
    obj.note_move(1.2, own=True)
    check(state(obj) == (7.8, True, 1.), "the lock after a pause: %s"
          % (state(obj),))
    obj.note_move(-1.2, own=True)
    check(state(obj) == (9., True, 1.) and gcode_move(obj, 1.) == 8.
          and state(obj) == (0., False, 0.),
          "the resume after the lock: %s" % (state(obj),))
    # ... and no more is g-code's than is pulled back
    obj._set(0, 8., True)
    gcode_move(obj, -1.)
    obj.note_move(8.5, own=True)
    check(state(obj) == (0.5, True, 0.5), "little is left: %s"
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

# A distance that could not be written is written later, also when nothing
# has changed since; a file that can't be read is no first start
def test_state_file():
    class ConfigError(Exception):
        pass
    def fails(error):
        def opens(*args):
            raise error
        return mock.patch.object(ar, "open", opens, create=True)
    with tempfile.TemporaryDirectory() as path:
        obj = make()
        obj.printer.config_error = ConfigError
        obj.state_file = os.path.join(path, "indx_auto_retract.state")
        obj._read_state()
        with fails(OSError(28, "No space left on device")):
            obj._set(3, 5., True)
        check(not os.path.exists(obj.state_file), "written to a full disk")
        obj.save()
        def read():
            other = make()
            other.printer.config_error = ConfigError
            other.state_file = obj.state_file
            other._read_state()
            return other.retracted[3]
        check(read() == 5., "after the disk had room: %s" % (read(),))
        for error in (PermissionError(13, "denied"), OSError(5, "I/O error")):
            with fails(error):
                try:
                    found = read()
                except ConfigError as e:
                    found = str(e)
            check("Unable to read" in str(found), "%s: %s" % (error, found))
        os.unlink(obj.state_file)
        check(read() is None, "a first start: %s" % (read(),))

if __name__ == "__main__":
    test_pause_after_a_purge()
    print("ok   a pause before the first extrusion after a purge")
    test_lock()
    print("ok   a lock that is tightened is not a retraction of g-code")
    test_bin_rams()
    print("ok   the rams that end in the waste bin")
    test_state_file()
    print("ok   a full disk, and a file that can't be read")
    print("PASSED")
