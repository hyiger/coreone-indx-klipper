#!/usr/bin/env python3
# The heater target of [indx_auto_retract] when the nozzle does not get
# to the temperature it is heated to, and where the nozzle is then
# (klippy/extras/indx_auto_retract.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_auto_retract as ar, indx_nozzle_cleaner

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

# A nozzle that stays at 100C whatever its target is - or whose heater
# someone turns off after a while
class FakeHeater:
    can_extrude = True
    def __init__(self, target):
        self.target = target
        self.off_at = None
        self.reactor = None
    def get_temp(self, eventtime):
        if self.off_at is not None and eventtime >= self.off_at:
            self.target = 0.
        return 100., self.target

class FakeHeaters:
    def set_temperature(self, heater, temp):
        heater.target = temp

class FakeReactor:
    def __init__(self):
        self.now = 0.
    def monotonic(self):
        return self.now
    def pause(self, waketime):
        self.now = max(self.now, waketime)
        return self.now

class FakeToolhead:
    def wait_moves(self):
        pass

class FakeChanger:
    def __init__(self, heater):
        self.heater = heater
        self.tool = 0
        self.toolhead = FakeToolhead()

class FakePrinter:
    command_error = CommandError
    def __init__(self):
        self.heaters = FakeHeaters()
        self.cleaner = None
    def lookup_object(self, name, default=None):
        if name == 'heaters':
            return self.heaters
        if name == 'indx_nozzle_cleaner' and self.cleaner is not None:
            return self.cleaner
        # (no [filaments], and no [indx_nozzle_cleaner] unless a test has
        # one)
        return default
    def is_shutdown(self):
        return False
    def get_start_args(self):
        return {}

def make(target):
    obj = object.__new__(ar.IndxAutoRetract)
    obj.printer = FakePrinter()
    obj.reactor = FakeReactor()
    obj.changer = FakeChanger(FakeHeater(target))
    obj.default_temp = 210.
    obj.retracted = [0.] + [None] * 7
    obj.auto = [False] * 8
    return obj

def fails(func, text):
    try:
        func()
    except CommandError as e:
        check(text in str(e), "the error is '%s'" % (e,))
        return
    check(False, "no error")

def test_heat_wait():
    # A wait that fails puts the target back that was there before it,
    # from both commands
    for name in ("retract_from_nozzle", "retract_for_probing"):
        for target in (150., 0.):
            obj = make(target)
            fails(getattr(obj, name), "isn't reaching 210C")
            got = obj.changer.heater.target
            check(got == target, "%s: the target is %.0f after a wait that"
                  " failed, it was %.0f" % (name, got, target))
            check(obj.retracted[0] == 0., "%s: retracted %s"
                  % (name, obj.retracted[0]))
    # A heater that is turned off while it is waited for stays off
    obj = make(150.)
    obj.changer.heater.off_at = 5.
    fails(obj.retract_from_nozzle, "was turned off")
    check(obj.changer.heater.target == 0., "a heater that was turned off"
          " has a target of %.0f" % (obj.changer.heater.target,))
    # ... and a target above the filament's temperature is not lowered
    obj = make(230.)
    fails(obj.retract_for_probing, "isn't reaching 230C")
    check(obj.changer.heater.target == 230., "a target of 230C is %.0f"
          % (obj.changer.heater.target,))

# A retraction that takes the nozzle over the waste bin and ends with an
# error there - the nozzle does not get to its temperature - does not leave
# it in the bin (#567).  A nozzle that was in the bin already, or that was
# not to go there, stays where it is.
def test_error_over_the_bin():
    def retract(inside=False, park=True):
        obj = make(150.)
        ran, place = [], [inside]
        cleaner = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
        cleaner.printer, cleaner.name = obj.printer, "indx_nozzle_cleaner"
        cleaner.is_inside_bin = lambda: place[0]
        cleaner._check_homed = lambda: None
        cleaner._approach = lambda: ran.append("approach")
        def run_sequence(name):
            ran.append(name)
            place[0] = True
        cleaner.run_sequence = run_sequence
        def leave():
            if place[0]:
                ran.append("leave")
                place[0] = False
        cleaner._leave = leave
        obj.printer.cleaner = cleaner
        class Gcode:
            def run_script_from_command(self, script):
                ran.append(script)
        obj.gcode = Gcode()
        fails(lambda: obj.retract_from_nozzle(park), "isn't reaching 210C")
        check(obj.changer.heater.target == 150., "the target is %.0f"
              % (obj.changer.heater.target,))
        return ran, place[0]
    ran, inside = retract()
    check(ran == ["approach", "enter_cleaner", "G750 Y87.0 F21000", "leave"]
          and not inside, "a retraction over the bin that failed: the"
          " cleaner did %s, and the nozzle is %s"
          % (ran, "in the bin" if inside else "outside"))
    ran, inside = retract(inside=True)
    check(ran == [] and inside, "begun in the bin: %s, inside %s"
          % (ran, inside))
    ran, inside = retract(park=False)
    check(ran == [] and not inside, "not over the bin: %s, inside %s"
          % (ran, inside))

if __name__ == "__main__":
    test_heat_wait()
    test_error_over_the_bin()
    print("PASSED")
