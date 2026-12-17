#!/usr/bin/env python3
# The line that the nozzles probe the bed on for their Z offsets, on a
# bed that is tilted along and across it (klippy/extras/indx_tool_offset.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, random, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_tool_offset as to

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class FakePrinter:
    command_error = CommandError
    def is_shutdown(self):
        return False

class FakeToolhead:
    def __init__(self):
        self.pos = [0., 0., 10., 0.]
    def get_position(self):
        return list(self.pos)

# A bed that is a plane, and nozzles that are all of one length
SLOPE = (0.01, 0.04)
def bed(x, y):
    return SLOPE[0] * x + SLOPE[1] * y

def make(start, end, limits, seed):
    obj = object.__new__(to.IndxToolOffset)
    obj.printer = FakePrinter()
    obj.toolhead = toolhead = FakeToolhead()
    obj.z_probe_start, obj.z_probe_end = start, end
    obj.z_probe_height = 3.
    obj.rnd = random.Random(seed)
    obj.probed = []
    obj._axis_limits = lambda: limits
    def move(x=None, y=None, z=None, speed=None):
        for i, v in enumerate((x, y, z)):
            if v is not None:
                toolhead.pos[i] = v
    def probe(samples=1):
        obj.probed.append(tuple(toolhead.pos[:2]))
        return bed(*toolhead.pos[:2])
    obj._move, obj._probe = move, probe
    # (the way out of the waste bin, before the head goes sideways)
    obj.cleared = []
    class Changer:
        def _clear_bin(self, target_x):
            obj.cleared.append((target_x, tuple(toolhead.pos)))
    obj.changer = Changer()
    obj._reach_probing_temp = obj._settle_picked = lambda: None
    return obj

def measure(obj, tools, jitter):
    state = {'tools': tools, 'measure_z': True, 'measure_xy': False,
             'jitter': jitter, 'samples': 1,
             'previous': [(0., 0., 0.)] * 8}
    return [obj._measure_tool(tool, step, state)[2]
            for step, tool in enumerate(tools)]

def on_line(obj, point):
    (x0, y0), (x1, y1) = obj.z_probe_start, obj.z_probe_end
    cross = (x1 - x0) * (point[1] - y0) - (y1 - y0) * (point[0] - x0)
    return abs(cross) < 1e-6

def test_line():
    wide = ((-1., -34.5, -5.), (262., 206.5, 270.))
    for start, end in (((25., 5.), (65., 5.)), ((25., 5.), (65., 45.)),
                       ((60., 80.), (20., 30.))):
        for jitter in (0., 5.):
            for seed in range(20):
                obj = make(start, end, wide, seed)
                z = measure(obj, [0, 1, 2, 3], jitter)
                check(max([abs(v) for v in z]) < 1e-9,
                      "nozzles of one length on a tilted bed come out as %s"
                      " (line %s to %s, jitter %s, seed %d)"
                      % (z, start, end, jitter, seed))
                check(all([on_line(obj, p) for p in obj.probed]),
                      "probed off the line: %s" % (obj.probed,))
                if jitter:
                    check(len(set(obj.probed)) == len(obj.probed),
                          "the jitter moved nothing: %s" % (obj.probed,))
    # A line whose ends are out of the reach of the machine: the points
    # stay on it and inside
    tight = ((20., 0., -5.), (60., 40., 270.))
    for seed in range(20):
        obj = make((15., 0.), (65., 50.), tight, seed)
        z = measure(obj, [0, 1, 2], 5.)
        check(max([abs(v) for v in z]) < 1e-9, "at the limits: %s" % (z,))
        check(all([on_line(obj, p) and 20. <= p[0] <= 60.
                   and 0. <= p[1] <= 40. for p in obj.probed]),
              "probed off the line or out of reach: %s" % (obj.probed,))
    # ... not by a rounding error either: a move past a limit is refused
    obj = make((25., 5.), (79., -36.), wide, 0)
    pos, along = obj._line_point(4, 4, 0.)
    check(pos[1] == -34.5 and on_line(obj, pos),
          "the end of a line that leaves the machine: %r" % (pos,))
    for seed in range(200):
        rnd = random.Random(seed)
        limits = ((rnd.uniform(-5., 20.), rnd.uniform(-40., 0.), -5.),
                  (rnd.uniform(60., 262.), rnd.uniform(40., 206.), 270.))
        start = (rnd.uniform(25., 55.), rnd.uniform(5., 35.))
        end = (rnd.uniform(-100., 400.), rnd.uniform(-100., 400.))
        obj = make(start, end, limits, seed)
        for step in range(5):
            pos, along = obj._line_point(step, 4, rnd.choice((0., 5.)))
            check(all([limits[0][a] <= pos[a] <= limits[1][a]
                       for a in range(2)]) and on_line(obj, pos),
                  "%r is off the line %s to %s or out of %s"
                  % (pos, start, end, limits))
    # A nozzle that is longer is found as that
    obj = make((25., 5.), (65., 45.), wide, 1)
    real_probe = obj._probe
    count = [0]
    def probe(samples=1):
        count[0] += 1
        # (the third probe is the second tool's: its nozzle meets the
        # bed 0.1mm earlier)
        return real_probe(samples) + (0.1 if count[0] == 3 else 0.)
    obj._probe = probe
    z = measure(obj, [0, 1], 5.)
    check(abs(z[1] + 0.1) < 1e-9, "a nozzle that is 0.1mm longer: %s" % (z,))

# No probe is gone to sideways without a look at the waste bin first, and
# not at all when the way out of it fails
def test_bin():
    wide = ((-1., -34.5, -5.), (262., 206.5, 270.))
    obj = make((25., 5.), (65., 5.), wide, 0)
    obj.toolhead.pos[:3] = [260.35, 150.5, 1.]
    measure(obj, [0], 0.)
    check(obj.cleared[0] == (25., (260.35, 150.5, 3., 0.)),
          "from the bin: %s" % (obj.cleared,))
    check(len(obj.cleared) == len(obj.probed), "%d looks, %d probes"
          % (len(obj.cleared), len(obj.probed)))
    obj = make((25., 5.), (65., 5.), wide, 0)
    obj.toolhead.pos[:3] = [260.35, 150.5, 1.]
    def fail(target_x):
        raise CommandError("Move out of range")
    obj.changer._clear_bin = fail
    try:
        measure(obj, [0], 0.)
        check(False, "a way out that failed is not reported")
    except CommandError:
        pass
    check(obj.toolhead.pos[:2] == [260.35, 150.5] and not obj.probed,
          "moved after that: %s" % (obj.toolhead.pos,))

if __name__ == "__main__":
    test_line()
    test_bin()
    print("PASSED")
