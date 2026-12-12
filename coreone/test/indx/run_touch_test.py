#!/usr/bin/env python3
# Run the touch of the nozzle from the side against a simulated machine
#
# As run_bed_test.py, with what [load_cell_touch] is for: the simulated
# machine has the walls of the waste bin (machine_sim.py), and the load
# cell of the simulated head feels a nozzle that is pushed against one.
#
#   run_touch_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, run_bed_test, run_toolchanger_test
from run_sim_test import Session, TestFailure, check, wait_for

TOUCH_SECTION = "[load_cell_touch]\n\n"
# The long wall of the bin and its front wall, and where the nozzle
# meets them (its centre: a radius from the face)
WALL_X0, WALL_X1, WALL_Y0, WALL_Y1 = machine_sim.BIN_WALLS[0]
FRONT_Y1 = machine_sim.BIN_WALLS[1][3]
RADIUS = machine_sim.BIN_NOZZLE_RADIUS
# Prusa's places for its touches of the cleaner: beside the wall, the
# lane behind its end, the lane inside
ENTRY = (248.35, 140.5)
BEHIND_Y = 162.5
INSIDE_X = 260.35
# How far the wall gives before the load cell has its 80 g (1.3 kg/mm),
# and how near a touch has to come to where the wall is
TRIGGER_DEPTH = 0.06
TOUCH_TOLERANCE = 0.1

def build_config(cfg):
    cfg = run_bed_test.build_config(cfg)
    marker = "# (the last section"
    check(cfg.count(marker) == 1, "sim_toolchanger.cfg changed")
    return cfg.replace(marker, TOUCH_SECTION + marker)

class TouchSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_bed_test.Tests):
    def __init__(self, args, workdir):
        run_bed_test.Tests.__init__(self, args, workdir,
                                    session_class=TouchSession)
        self.wall_push = 0.
    def touch(self, args, timeout=120.):
        err, out = self.run_script("LOAD_CELL_TOUCH " + args, timeout)
        check(err is None, "'LOAD_CELL_TOUCH %s' failed: %s" % (args, err))
        if "Nothing met" in out:
            return None
        m = re.search(r"met something at [XY](-?[0-9.]+)"
                      r"(?: \((\d+) touches, ([0-9.]+)mm apart)?", out)
        check(m is not None, "output of the touch: %s" % (out,))
        return (float(m.group(1)), int(m.group(2) or 1),
                float(m.group(3) or 0.))
    def go(self, x=None, y=None):
        cmd = "G1 F6000" + ("" if x is None else " X%.3f" % (x,)) + (
            "" if y is None else " Y%.3f" % (y,))
        self.session.api.gcode_ok(cmd, 60.)
    def take_push(self):
        push, self.machine.max_wall_push = self.machine.max_wall_push, 0.
        self.wall_push = max(self.wall_push, push)
        return push

    def test_touch(self):
        api, machine = self.session.api, self.machine
        # Not before X and Y are homed
        self.gcode_error("LOAD_CELL_TOUCH AXIS=X DISTANCE=5", "Must home")
        api.gcode_ok("T0", 60.)
        self.set_true_offsets((0, 1))
        self.home_all()
        api.gcode_ok("G1 Z5 F600")
        timeouts = self.session.api.query("indx_head")['bus_timeouts']
        # The outer face of the wall, from beside it: the head stops
        # where the nozzle meets the wall, and goes back
        self.go(x=200., y=ENTRY[1])
        self.go(x=ENTRY[0])
        before = self.nozzle()
        machine.max_wall_push = 0.
        res = self.touch("AXIS=X TARGET=%.2f" % (WALL_X0 + 2.,))
        expected = WALL_X0 - RADIUS + TRIGGER_DEPTH
        check(res is not None and abs(res[0] - expected) < TOUCH_TOLERANCE,
              "the outer face: %s, the nozzle meets it at %.3f"
              % (res, expected))
        x, y, height = self.nozzle()
        push = self.take_push()
        # (the simulated motors make steps of 0.04mm)
        check(abs(x - before[0]) < 0.045 and abs(y - before[1]) < 0.045
              and 0.02 < push < 0.3,
              "after the touch the nozzle is at %.3f, %.3f and was at %.3f,"
              " %.3f before; it was %.3fmm in the wall"
              % (x, y, before[0], before[1], push))
        # Five of them: the same place every time
        outer = self.touch("AXIS=X TARGET=%.2f SAMPLES=5" % (WALL_X0 + 2.,))
        check(outer is not None and outer[1] == 5 and outer[2] < 0.05
              and abs(outer[0] - expected) < TOUCH_TOLERANCE,
              "five touches of the outer face: %s" % (outer,))
        self.take_push()
        # Round the end of the wall, and its inner face from inside the
        # bin.  The middle of the two is the middle of the wall whatever
        # the width of the nozzle, and their distance tells that width.
        self.go(y=BEHIND_Y)
        self.go(x=INSIDE_X)
        self.go(y=ENTRY[1])
        inner = self.touch("AXIS=X TARGET=%.2f SAMPLES=5" % (WALL_X1 - 1.,))
        check(inner is not None and inner[2] < 0.05,
              "five touches of the inner face: %s" % (inner,))
        middle = .5 * (outer[0] + inner[0])
        radius = .5 * (inner[0] - outer[0] - (WALL_X1 - WALL_X0))
        # (to a step of the simulated motors: 0.04mm)
        check(abs(middle - .5 * (WALL_X0 + WALL_X1)) < 0.06
              and abs(radius - (RADIUS - TRIGGER_DEPTH)) < 0.06,
              "the wall is at %.3f and the nozzle %.3f wide by the touches;"
              " really %.3f and %.3f" % (middle, radius,
                                         .5 * (WALL_X0 + WALL_X1), RADIUS))
        self.take_push()
        # Along Y: the front wall, from inside the bin
        self.go(y=FRONT_Y1 + 12.)
        front = self.touch("AXIS=Y DISTANCE=-11")
        expected = FRONT_Y1 + RADIUS - TRIGGER_DEPTH
        check(front is not None and abs(front[0] - expected) < TOUCH_TOLERANCE,
              "the front wall: %s, the nozzle meets it at %.3f"
              % (front, expected))
        self.take_push()
        # ... and with nothing in the way: the head goes all the way,
        # and back
        self.go(y=BEHIND_Y)
        self.go(x=200.)
        self.go(y=100.)
        before = self.nozzle()
        res = self.touch("AXIS=X DISTANCE=8")
        x, y, height = self.nozzle()
        check(res is None and abs(x - before[0]) < 0.045,
              "a touch of nothing: %s, the nozzle at %.3f, before at %.3f"
              % (res, x, before[0]))
        res = self.touch("AXIS=Y DISTANCE=-8 SAMPLES=3")
        check(res is None, "three touches of nothing: %s" % (res,))
        # Neither a position nor a distance, or both
        self.gcode_error("LOAD_CELL_TOUCH AXIS=X", "TARGET")
        self.gcode_error("LOAD_CELL_TOUCH AXIS=X TARGET=205 DISTANCE=5",
                         "TARGET")
        self.gcode_error("LOAD_CELL_TOUCH AXIS=Z DISTANCE=5", "AXIS")
        # (two axes at once are not an axis, and no reason to shut down)
        self.gcode_error("LOAD_CELL_TOUCH AXIS=XY DISTANCE=5", "AXIS")
        # The probe of the bed is what it was: its own steppers, its own
        # force
        err, out = self.run_probing(lambda: self.run_script("PROBE"))
        check(err is None, "a probe after the touches failed: %s" % (err,))
        api.gcode_ok("G1 Z5 F600")
        self.go(x=ENTRY[0], y=ENTRY[1])
        res = self.touch("AXIS=X TARGET=%.2f" % (WALL_X0 + 2.,))
        check(res is not None, "no touch after a probe")
        self.take_push()
        self.go(x=200.)
        # Not without a nozzle
        api.gcode_ok("P0", 60.)
        self.gcode_error("LOAD_CELL_TOUCH AXIS=X DISTANCE=5", "no nozzle")
        check(self.session.api.query("indx_head")['bus_timeouts'] == timeouts,
              "the head had bus timeouts")
        self.check_clean()

    def get_tests(self):
        return [self.test_startup, self.test_touch]
    def run(self):
        try:
            return run_bed_test.Tests.run(self)
        finally:
            print("the nozzle was at most %.3fmm in a wall of the bin"
                  % (self.wall_push,))

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_touch_")
