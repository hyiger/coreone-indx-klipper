#!/usr/bin/env python3
# The heater target of [indx_auto_retract] when the nozzle does not get
# to the temperature it is heated to (klippy/extras/indx_auto_retract.py)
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
    def lookup_object(self, name, default=None):
        if name == 'heaters':
            return self.heaters
        # (no [filaments], no [indx_nozzle_cleaner])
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
            fails(getattr(obj, name), "does not get to 210C")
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
    fails(obj.retract_for_probing, "does not get to 230C")
    check(obj.changer.heater.target == 230., "a target of 230C is %.0f"
          % (obj.changer.heater.target,))

if __name__ == "__main__":
    test_heat_wait()
    print("PASSED")
