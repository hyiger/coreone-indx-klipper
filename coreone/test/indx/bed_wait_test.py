#!/usr/bin/env python3
# A wait for the bed whose heater is turned off meanwhile
# (klippy/extras/indx_gcode.py, heaters.py)
#
# A chamber that is too hot turns the heaters off at once, and cancels the
# print when g-code is free.  A wait that goes on for a bed that nothing
# heats any more would keep that from ever happening.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import heaters, indx_gcode, heater_bed

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class StillWaiting(Exception):
    pass

# A bed that goes to its target by a degree a second, and cools down by
# half of one to the 25C around it
class FakeHeater:
    def __init__(self):
        self.temp, self.target = 25., 0.
        self.control = object.__new__(heaters.ControlPID)
        self.control.prev_temp_deriv = 0.
    def set_temp(self, temp):
        self.target = temp
    def get_temp(self, eventtime):
        return self.temp, self.target
    def check_busy(self, eventtime):
        return self.control.check_busy(eventtime, self.temp, self.target)
    def step(self):
        if self.temp < self.target:
            self.temp = min(self.target, self.temp + 1.)
        else:
            self.temp = max(self.target, 25., self.temp - .5)

class FakeReactor:
    def __init__(self, heater):
        self.now, self.heater = 0., heater
        self.at = {}
    def monotonic(self):
        return self.now
    def pause(self, waketime):
        while self.now < waketime:
            self.now += 1.
            self.heater.step()
            if self.now in self.at:
                self.at[self.now]()
        if self.now > 3600.:
            raise StillWaiting()
        return self.now

class FakeToolhead:
    def get_last_move_time(self):
        return 0.
    def register_lookahead_callback(self, callback):
        pass

class CommandError(Exception):
    pass

class FakeGcmd:
    error = CommandError
    def __init__(self, **params):
        self.params = params
    def get_float(self, name, default=None, **kwargs):
        value = self.params.get(name, default)
        return None if value is None else float(value)
    def respond_raw(self, msg):
        pass

class FakeGcode:
    def __init__(self, bed):
        self.bed = bed
    def respond_raw(self, msg):
        pass
    def run_script_from_command(self, script):
        check(script.startswith("M140 S"), "ran '%s'" % (script,))
        self.bed.cmd_M140(FakeGcmd(S=script[6:]))

class FakePrinter:
    def __init__(self):
        self.objects = {}
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def get_reactor(self):
        return self.objects['reactor']
    def get_start_args(self):
        return {}
    def is_shutdown(self):
        return False

class Machine:
    def __init__(self):
        self.printer = printer = FakePrinter()
        self.heater = FakeHeater()
        self.reactor = FakeReactor(self.heater)
        pheaters = object.__new__(heaters.PrinterHeaters)
        pheaters.printer = printer
        pheaters._get_temp = lambda eventtime: "B:"
        bed = object.__new__(heater_bed.PrinterHeaterBed)
        bed.printer, bed.heater = printer, self.heater
        self.gcode = FakeGcode(bed)
        printer.objects.update({
            'reactor': self.reactor, 'heaters': pheaters, 'heater_bed': bed,
            'toolhead': FakeToolhead(), 'gcode': self.gcode})
        self.obj = obj = object.__new__(indx_gcode.IndxGcode)
        obj.printer, obj.reactor, obj.gcode = (printer, self.reactor,
                                               self.gcode)
        obj.prev = {'M190': bed.cmd_M190}
    # Returns how long a M190 took (None: it waits still after an hour)
    def wait(self, **params):
        start = self.reactor.now
        try:
            self.obj.cmd_M190(FakeGcmd(**params))
        except StillWaiting:
            return None
        return self.reactor.now - start

def main():
    for param in ("S", "R"):
        # As it was: up to the temperature
        m = Machine()
        took = m.wait(**{param: 60.})
        check(took is not None and 30. <= took <= 40. and m.heater.target == 60.,
              "M190 %s60 took %s" % (param, took))
        # ... nothing to wait for
        took = m.wait(**{param: 0.})
        check(took == 0. and m.heater.target == 0., "M190 %s0 took %s"
              % (param, took))
        # Turned off on the way
        for temp, at in ((100., 5.), (100., 1.), (60., 20.)):
            m = Machine()
            m.reactor.at[at] = lambda: m.heater.set_temp(0.)
            took = m.wait(**{param: temp})
            check(took is not None and took <= at + 1. and not m.heater.target,
                  "M190 %s%.0f, turned off after %.0fs: took %s"
                  % (param, temp, at, took))
    # Down to a temperature, and turned off on the way there
    m = Machine()
    m.heater.temp = m.heater.target = 100.
    took = m.wait(R=60.)
    check(took is not None and 70. <= took <= 80., "cooling took %s" % (took,))
    m.heater.temp = 100.
    start = m.reactor.now
    m.reactor.at[start + 5.] = lambda: m.heater.set_temp(0.)
    took = m.wait(R=60.)
    check(took is not None and took <= 6., "turned off while it cooled: %s"
          % (took,))
    print("PASSED")

if __name__ == "__main__":
    main()
