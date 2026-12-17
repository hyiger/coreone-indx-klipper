#!/usr/bin/env python3
# When a [delayed_gcode] runs that is set anew: by its own script, and by
# commands that it has to wait for after its time was over
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TEST_DIR, "..", "..", "..", "klippy"))
from extras import delayed_gcode

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Reactor:
    NEVER = 9e99
    now = 0.
    def monotonic(self):
        return self.now
    def update_timer(self, handler, waketime):
        self.waketime = waketime

# Getting the mutex takes as long as the commands before it
class Gcode:
    def __init__(self, test):
        self.test = test
    def get_mutex(self):
        return self
    def __enter__(self):
        if self.test.before is not None:
            self.test.before()
    def __exit__(self, *args):
        pass
    def run_script_from_command(self, script):
        self.test.ran.append((self.test.reactor.now, script))
        if self.test.during is not None:
            self.test.during()

class Gcmd:
    def __init__(self, duration):
        self.duration = duration
    def get_float(self, name, minval=None):
        return self.duration

class Template:
    def render(self):
        return "SCRIPT"

class Test:
    def __init__(self, before=None, during=None):
        self.ran, self.before, self.during = [], before, during
        self.reactor = Reactor()
        dg = delayed_gcode.DelayedGcode.__new__(delayed_gcode.DelayedGcode)
        dg.reactor, dg.gcode, dg.name = self.reactor, Gcode(self), "test"
        dg.timer_gcode, dg.timer_handler = Template(), None
        dg.duration = 0.
        dg.inside_timer = dg.repeat = dg.started = False
        dg.set_time = None
        self.dg = dg
    def set(self, duration):
        self.dg.cmd_UPDATE_DELAYED_GCODE(Gcmd(duration))
    # The time is over: when does it run next?
    def fire(self, now):
        self.reactor.now = now
        return self.dg._gcode_timer_event(now)

def main():
    # Set by a command while nothing runs
    t = Test()
    t.reactor.now = 100.
    t.set(5.)
    check(t.reactor.waketime == 105., "set at 100: %s" % (t.reactor.waketime,))
    check(t.fire(105.) == Reactor.NEVER and len(t.ran) == 1, "it runs once")
    # A script that starts itself again keeps its period, also if it
    # takes a while
    def during():
        t.reactor.now += 1.
        t.set(10.)
    t = Test(during=during)
    check(t.fire(100.) == 110., "a script that repeats itself")
    # Its time is over while other commands run for 60 seconds, and they
    # set it anew: from then on
    def before():
        t.reactor.now = 160.
        t.set(30.)
    t = Test(before=before)
    wake = t.fire(100.)
    check(wake == 190., "set anew at 160, for 30 seconds: %s" % (wake,))
    # ... or stop it
    def before():
        t.reactor.now = 160.
        t.set(0.)
    t = Test(before=before)
    check(t.fire(100.) == Reactor.NEVER, "stopped while it waits")
    # ... and then its own script has the last word
    def before():
        t.reactor.now = 160.
        t.set(30.)
    def during():
        t.set(80.)
    t = Test(before=before, during=during)
    check(t.fire(100.) == 180., "its own script after that")
    print("PASSED")

if __name__ == "__main__":
    main()
