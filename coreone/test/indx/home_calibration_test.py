#!/usr/bin/env python3
# The calibration of a precise home (klippy/extras/corexy_home_refine.py)
# homes several times and counts from the middle of where those homes
# landed: a coarse home lands a millimeter apart from one time to the
# next, and a calibration that took its own home for all of them left
# the later ones at the edge of max_error.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, random, re, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import corexy_home_refine
from extras.corexy_home_refine import landing_centre

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass
class FakeGcmd:
    error = CommandError
    def __init__(self, params=None):
        self.params, self.said = params or {}, []
    def get_int(self, name, default, minval=None):
        return int(self.params.get(name, default))
    def respond_info(self, msg):
        self.said.append(msg)
class FakeConfigfile:
    def __init__(self):
        self.saved = {}
    def set(self, section, option, value):
        self.saved[option] = value
class FakePrinter:
    command_error = CommandError
    def __init__(self):
        self.configfile = FakeConfigfile()
    def lookup_object(self, name, default=None):
        check(name == 'configfile', "looked up %s" % (name,))
        return self.configfile

# A module whose homes land where the test says (as grid points from the
# first one, which a calibration measures at 30.25, -2.5 cycles)
FIRST = [30.25, -2.5]
def make(landings, max_error=1., fail_at=None):
    refine = object.__new__(corexy_home_refine.CoreXYHomeRefine)
    refine.printer = FakePrinter()
    refine.name = "corexy_home_refine"
    refine.safe_start = refine.safe_start_feel = False
    refine.calibration_homes = 5
    refine.origin = [28., 1.]
    refine.grid = None
    refine.homes = 0
    refine.refined = False
    refine.plus_axis, refine.cycle, refine.step_dist = 1, 64, 31.5 / 6400
    refine.origin_offset, refine.max_error = 5., max_error
    state = {'homes': 0, 'coarse': 0}
    def home_coarse(safe_start=False, feel=False):
        state['coarse'] += 1
    def with_retries(gcmd, func, retries=None):
        index = state['homes']
        state['homes'] += 1
        if index == fail_at:
            raise gcmd.error("Precise homing failed: a stop was not reached."
                             " X and Y are homed coarsely.")
        if not index:
            # (the first one measures the origin point)
            check(func(None) is None, "the first measurement")
        else:
            check(func is located, "a later home is not just located")
        refine.grid = list(landings[index])
    def measure_origin(origin):
        refine.origin = list(FIRST)
        return 3
    def located(origin):
        pass
    refine._measure_origin = measure_origin
    refine._measure_home = lambda origin: None
    refine._home_coarse = home_coarse
    refine._with_retries = with_retries
    refine._measure_located = located
    return refine, state

def stops_mm(text):
    return [float(v) for v in re.findall(r"within ([0-9.]+)mm", text)]

def main():
    # The grid point that most landings are around: next to the median
    # of each stop, against a search of every grid point
    rnd = random.Random(7)
    for i in range(400):
        grids = [(0, 0)] + [(rnd.randint(-6, 6), rnd.randint(-6, 6))
                            for j in range(rnd.randint(0, 6))]
        mid = [corexy_home_refine.median([g[0] + sign * g[1] for g in grids])
               for sign in (1, -1)]
        def off(c):
            return max(abs(c[0] + c[1] - mid[0]), abs(c[0] - c[1] - mid[1]))
        best = min([off((a, b)) for a in range(-9, 10)
                    for b in range(-9, 10)])
        centre, spread = landing_centre(grids)
        check(off(centre) == best and best <= 1.,
              "the middle of %s is %s (%s off, the best is %s)"
              % (grids, centre, off(centre), best))
        check(spread == (max([abs(g[0] + g[1] - centre[0] - centre[1])
                              for g in grids]),
                         max([abs(g[0] - g[1] - centre[0] + centre[1])
                              for g in grids])), "spread %s" % (spread,))
    check(landing_centre([(0, 0)]) == ((0, 0), (0, 0)), "one landing")
    check(landing_centre([(0, 0), (4, -4)])[0] == (2, -2), "two landings")
    # One home that landed far off does not move the middle: the first
    # home of a calibration on a first printer (2026-12-18) had the stop
    # of X seven to eight cycles nearer than the four after it
    landings = [(0, 0), (4, -4), (3, -4), (4, -4), (3, -3)]
    centre, spread = landing_centre(landings)
    check(centre in ((3, -3), (4, -4), (3, -4), (4, -3)),
          "the middle of %s is %s" % (landings, centre))
    check(spread[0] <= 2 and 6 <= spread[1] <= 8,
          "the furthest of %s from %s: %s" % (landings, centre, spread))
    # ... and homes that are spread evenly have it in their middle
    centre, spread = landing_centre([(-2, 0), (-1, 0), (0, 0), (1, 0),
                                     (2, 0)])
    check(centre == (0, 0) and spread == (2, 2), "an even spread: %s, %s"
          % (centre, spread))

    # A calibration: five homes, and the origin is the middle of them
    landings = [(0, 0), (4, -4), (3, -4), (4, -4), (3, -3)]
    refine, state = make(landings)
    gcmd = FakeGcmd()
    refine._calibrate(gcmd)
    centre, spread = landing_centre(landings)
    check(state['homes'] == 5 and state['coarse'] == 5,
          "homes %s" % (state,))
    check(refine.origin == [FIRST[0] + centre[0], FIRST[1] + centre[1]],
          "the origin is %s (the middle is %s)" % (refine.origin, centre))
    check(refine.grid == [3 - centre[0], -3 - centre[1]],
          "the last home is at %s" % (refine.grid,))
    check(refine.refined and refine.homes == 5, "status")
    saved = refine.printer.configfile.saved['calibrated_origin']
    check(saved == "%.4f, %.4f" % tuple(refine.origin), "saved %s" % (saved,))
    # ... the position of a home does not change with it: origin and grid
    # point add up to what they were
    check([o + g for o, g in zip(refine.origin, refine.grid)]
          == [FIRST[0] + 3, FIRST[1] - 3], "the place of the last home")
    check("(3 passes)" in gcmd.said[0], "it said %s" % (gcmd.said,))
    check(len(gcmd.said) == 2 and "5 homes" in gcmd.said[1]
          and len(re.findall(r"stop ([0-9.]+)mm", "".join(gcmd.said))) == 2,
          "it said %s" % (gcmd.said,))
    mm = stops_mm(gcmd.said[1])
    want = [.5 * c * 64 * 31.5 / 6400 for c in spread]
    check(len(mm) == 2 and abs(mm[0] - want[0]) < .006
          and abs(mm[1] - want[1]) < .006,
          "it said %s for %s" % (mm, want))
    # (the first home was 0.94mm from where most landed: it says so)
    check("That's close to the limit" in gcmd.said[1] and "max_error to 1.5" in
          gcmd.said[1], "it said %s" % (gcmd.said[1],))

    # Homes that land close together: nothing more to say
    refine, state = make([(0, 0), (1, 0), (0, 0), (0, -1), (1, -1)])
    gcmd = FakeGcmd()
    refine._calibrate(gcmd)
    check("That's close to the limit" not in gcmd.said[1],
          "it said %s" % (gcmd.said,))

    # Homes that land far apart: it says so, and what to set
    landings = [(0, 0), (5, -5), (-1, 1), (5, -4), (0, 0)]
    refine, state = make(landings)
    gcmd = FakeGcmd()
    refine._calibrate(gcmd)
    check("That's close to the limit" in gcmd.said[1] and "max_error to 2.5" in
          gcmd.said[1], "it said %s" % (gcmd.said[1],))
    # What a first printer's calibration found (2026-12-19): close with
    # the 1mm that was the default then, not with the default
    printer = [(0, 0), (3, -3), (1, 5), (0, 0), (2, 4)]
    refine, state = make(printer, max_error=1.)
    gcmd = FakeGcmd()
    refine._calibrate(gcmd)
    check("That's close to the limit" in gcmd.said[1] and "max_error to 1.5" in
          gcmd.said[1], "it said %s" % (gcmd.said[1],))
    refine, state = make(
        printer, max_error=corexy_home_refine.DEFAULT_MAX_ERROR)
    gcmd = FakeGcmd()
    refine._calibrate(gcmd)
    check("within 0.95mm" in gcmd.said[1]
          and "That's close to the limit" not in gcmd.said[1],
          "with the default it said %s" % (gcmd.said[1],))
    # ... not with a max_error that has room for them
    refine, state = make(landings, max_error=3.)
    gcmd = FakeGcmd()
    refine._calibrate(gcmd)
    check("That's close to the limit" not in gcmd.said[1],
          "it said %s" % (gcmd.said,))

    # One home, as before this: nothing more is homed or said
    refine, state = make([(0, 0)])
    gcmd = FakeGcmd({'HOMES': 1})
    refine._calibrate(gcmd)
    check(state == {'homes': 1, 'coarse': 1} and refine.origin == FIRST
          and refine.grid == [0, 0] and len(gcmd.said) == 1,
          "one home: %s, %s, %s" % (state, refine.origin, gcmd.said))

    # A home of the calibration that fails: the calibration fails, and
    # the origin is what it was
    refine, state = make([(0, 0), (4, -4), (3, -4)], fail_at=2)
    gcmd = FakeGcmd()
    try:
        refine._calibrate(gcmd)
        check(False, "a calibration with a home that failed")
    except CommandError as e:
        check("Precise homing failed" in str(e), "error %s" % (e,))
    check(refine.origin == [28., 1.] and not refine.refined
          and not refine.printer.configfile.saved and not gcmd.said,
          "after a failure: %s" % (refine.origin,))
    print("ok")

if __name__ == "__main__":
    main()
