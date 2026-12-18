#!/usr/bin/env python3
# A measurement of a precise home turns one motor alone
# (klippy/extras/corexy_home_refine.py).  An input shaper whose two axes
# differ makes the other motor follow while the head gets to speed, so
# the shaper is off while the stops are measured and on again after,
# also after an error.  First: how far the other motor goes with the
# shaper of a first printer, from the shaper's own pulses.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy", "extras"))
from extras import corexy_home_refine
import shaper_defs

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# How far the motor that should stand still is from its place while one
# motor takes the head to speed (in its steps, at most)
def other_motor_steps(freq_x, freq_y, accel, speed, step_dist):
    def pulses(freq):
        cfg = [s for s in shaper_defs.INPUT_SHAPERS if s.name == 'mzv'][0]
        A, T = cfg.init_func(freq, shaper_defs.DEFAULT_DAMPING_RATIO)
        total = sum(A)
        A = [a / total for a in A]
        # (the step generation centres the pulses)
        mid = sum(a * t for a, t in zip(A, T))
        return A, [t - mid for t in T]
    (ax, tx), (ay, ty) = pulses(freq_x), pulses(freq_y)
    # One axis of the diagonal that the head takes
    a, v = accel / math.sqrt(2.), speed / math.sqrt(2.)
    accel_t = v / a
    def axis_pos(t):
        if t <= 0.:
            return 0.
        if t < accel_t:
            return .5 * a * t * t
        return .5 * a * accel_t * accel_t + v * (t - accel_t)
    worst, t = 0., -0.05
    while t < accel_t + 0.1:
        diff = (sum(A * axis_pos(t - T) for A, T in zip(ax, tx))
                - sum(A * axis_pos(t - T) for A, T in zip(ay, ty)))
        worst = max(worst, abs(diff) / step_dist)
        t += 0.0002
    return worst

class CommandError(Exception):
    pass

class FakeAxisShaper:
    def __init__(self, enabled):
        self.enabled = enabled
    def is_enabled(self):
        return self.enabled
class FakeShaper:
    def __init__(self, log, enabled=(True, True), fail_enable=False):
        self.log, self.fail_enable = log, fail_enable
        self.shapers = [FakeAxisShaper(e) for e in enabled]
    def get_shapers(self):
        return self.shapers
    def disable_shaping(self):
        self.log.append("shaper off")
    def enable_shaping(self):
        self.log.append("shaper on")
        if self.fail_enable:
            raise CommandError("no shaper")
class FakePrinter:
    command_error = CommandError
    def __init__(self, shaper):
        self.shaper = shaper
    def lookup_object(self, name, default=None):
        check(name == 'input_shaper', "looked up %s" % (name,))
        return self.shaper
    def get_reactor(self):
        return self
    def monotonic(self):
        return 0.
    def is_shutdown(self):
        return False
class FakeToolhead:
    def __init__(self):
        self.pos = [10., 190., 0., 0.]
    def get_status(self, eventtime):
        return {'homed_axes': 'xy'}
    def get_position(self):
        return list(self.pos)
    def set_position(self, pos):
        self.pos = list(pos)
class FakeRail:
    def get_range(self):
        return (0., 200.)
class FakeGcode:
    def __init__(self, log, word, fail=False):
        self.log, self.word, self.fail = log, word, fail
    def run_gcode_from_command(self):
        self.log.append(self.word)
        if self.fail:
            raise CommandError(self.word)

def make(shaper, log, end_fails=False):
    refine = object.__new__(corexy_home_refine.CoreXYHomeRefine)
    refine.printer = FakePrinter(shaper)
    refine.name = "corexy_home_refine"
    refine.toolhead = FakeToolhead()
    refine.rails = [FakeRail(), FakeRail()]
    refine.start_gcode = FakeGcode(log, "start")
    refine.end_gcode = FakeGcode(log, "end", end_fails)
    refine.home_pos, refine.home_dir = [0., 200.], [-1, 1]
    refine.plus_axis, refine.cycle, refine.step_dist = 1, 64, 0.005
    refine.precise_pos = False
    refine._phase_align = lambda: log.append("align") or [0, 0]
    refine._move_to_steps = lambda steps: log.append("back")
    return refine

def run(refine, func):
    try:
        refine._run_measurements(func)
    except CommandError as e:
        return str(e)
    return None

def main():
    # The first printer: 62Hz and 44.4Hz, homes at 500mm/s^2, and a
    # motor that is measured at the homing speed of its rail
    step_dist = 31.5 / (400 * 16)
    speed = 50. / math.sqrt(2.)
    steps = other_motor_steps(62., 44.4, 500., speed, step_dist)
    check(.5 < steps < 1., "the other motor goes %.2f steps" % (steps,))
    same = other_motor_steps(50., 50., 500., speed, step_dist)
    check(same < .01, "with the same shaper on both axes: %.2f" % (same,))

    def measure(origin):
        log.append("measure")
        return (1., 2.)
    def fail(origin):
        log.append("measure")
        raise CommandError("stepper_y moved with a measurement")
    # Off before the head moves to measure, on again when it has
    log = []
    refine = make(FakeShaper(log), log)
    check(run(refine, measure) is None, "a measurement failed")
    check(log == ["shaper off", "start", "align", "measure", "back", "end",
                  "shaper on"], "order %s" % (log,))
    check(refine.precise_pos, "the position was not set")
    # ... also when the measurement fails, and when the g-code after it
    # does
    log[:] = []
    refine = make(FakeShaper(log), log)
    error = run(refine, fail)
    check(error is not None and "moved" in error, "error %s" % (error,))
    check(log[-2:] == ["end", "shaper on"], "after an error %s" % (log,))
    log[:] = []
    refine = make(FakeShaper(log), log, end_fails=True)
    check(run(refine, measure) == "end", "an end g-code that fails")
    check(log[-2:] == ["end", "shaper on"], "after that %s" % (log,))
    # An error of the shaper itself is reported
    log[:] = []
    refine = make(FakeShaper(log, fail_enable=True), log)
    check(run(refine, measure) == "no shaper", "a shaper that fails")
    # No shaper, or one that is off (by something else, which wants it
    # off after the home too): left alone
    for shaper in (None, FakeShaper([], enabled=(False, False))):
        log[:] = []
        if shaper is not None:
            shaper.log = log
        refine = make(shaper, log)
        check(run(refine, measure) is None, "a measurement failed")
        check(log == ["start", "align", "measure", "back", "end"],
              "without a shaper %s" % (log,))
    # One axis is enough
    log[:] = []
    refine = make(FakeShaper(log, enabled=(False, True)), log)
    run(refine, measure)
    check(log[0] == "shaper off" and log[-1] == "shaper on",
          "one axis %s" % (log,))
    print("ok")

if __name__ == "__main__":
    main()
