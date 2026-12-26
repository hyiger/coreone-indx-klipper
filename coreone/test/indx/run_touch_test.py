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
# Precise homing, for the start of a home that is safe wherever the
# head is (the homes of the test stay as they are: COREXY_HOME is only
# called by test_safe_start, and without its measurements)
HOME_SECTION = """[corexy_home_refine]
settle_time: 0.1
speed: 100

"""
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
# How far the step of a safe start may push a wall or a part in.  It is
# made at 20 mm/s (safe_start_touch_speed), not at the 3 mm/s of a
# touch: the head moves 0.055mm between two samples of the load cell
# (366 a second), and the sample that has the force may be the second
# one after the wall gave its 0.06mm.  With TRIGGER_DEPTH and
# TOUCH_TOLERANCE, 0.16mm, a step that pushed 0.16mm failed now and
# then (twice on 2026-12-19, with "1.16 moved, 0.16mm in it").  The
# homing suite allows the same (run_homing_test.py, safe_home_from).
SAFE_START_PUSH = 0.2
# The cleaner is found this close to where it is (mm)
CLEANER_TOLERANCE = 0.1

def build_config(cfg):
    cfg = run_bed_test.build_config(cfg)
    marker = "# (the last section"
    check(cfg.count(marker) == 1, "sim_toolchanger.cfg changed")
    return cfg.replace(marker, TOUCH_SECTION + HOME_SECTION + marker)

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
        # A touch that the trigger does not end is ended by the limit of
        # the force: here by one that is lower than the force the
        # trigger waits for, on a printer by a force that builds up too
        # slowly for the filter of the trigger.  It is told as what it
        # is, the nozzle goes back, and it was no deeper in the wall
        # than that force takes it.
        slow = ("AXIS=X TARGET=%.2f TRIGGER_FORCE=250 FORCE_LIMIT=120"
                % (WALL_X0 + 2.,))
        err, out = self.run_script("LOAD_CELL_TOUCH " + slow, 120.)
        m = re.search(r"met something before X(-?[0-9.]+): the force built"
                      r" up slowly, to 120g", out)
        check(err is None and m is not None
              and -TOUCH_TOLERANCE < float(m.group(1)) - expected < 0.3,
              "a touch that the limit of the force ends: %s, %s; the"
              " nozzle meets the wall at %.3f" % (err, out, expected))
        x, y, height = self.nozzle()
        push = self.take_push()
        check(abs(x - before[0]) < 0.045 and abs(y - before[1]) < 0.045
              and 0.02 < push < 0.3,
              "after that touch the nozzle is at %.3f, %.3f and was at"
              " %.3f, %.3f before; it was %.3fmm in the wall"
              % (x, y, before[0], before[1], push))
        check(api.query("load_cell_touch")['last_result'].get('slow')
              is True, "the status after that touch: %s"
              % (api.query("load_cell_touch"),))
        # Several of them are no measurement of a place: an error, with
        # the nozzle back where it was
        self.gcode_error("LOAD_CELL_TOUCH SAMPLES=3 " + slow,
                         "the force built up slowly", 120.)
        x, y, height = self.nozzle()
        push = self.take_push()
        check(abs(x - before[0]) < 0.045 and abs(y - before[1]) < 0.045
              and push < 0.3,
              "after the touches that failed the nozzle is at %.3f, %.3f"
              " and was at %.3f, %.3f before; it was %.3fmm in the wall"
              % (x, y, before[0], before[1], push))
        # ... and the next touch is an ordinary one again
        res = self.touch("AXIS=X TARGET=%.2f" % (WALL_X0 + 2.,))
        check(res is not None and abs(res[0] - expected) < TOUCH_TOLERANCE,
              "a touch after those: %s, the nozzle meets the wall at %.3f"
              % (res, expected))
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

    # A home of X and Y from wherever the head was left, with the motors
    # off: a head with a nozzle makes a step to the side first that the
    # load cell ends.  The simulated nozzle goes through the walls of
    # the bin (and the machine notes how deep): a home that goes back
    # from in front of the bin is one through its front wall.
    def home_from(self, x, y, safe_start):
        api, machine = self.session.api, self.machine
        api.gcode_ok("M84")
        wait_for(lambda: not machine.motors_enabled(), 2.,
                 "the motors to be turned off")
        machine.push_head(x, y)
        with machine.lock:
            # (the head was put there: it did not go through a wall)
            machine.cleaner_sides = None
        machine.max_wall_push = 0.
        err, out = self.run_script(
            "COREXY_HOME REFINE=0 SAFE_START=%d" % (safe_start,), 120.)
        check(err is None, "the home from %.1f, %.1f failed: %s"
              % (x, y, err))
        push, machine.max_wall_push = machine.max_wall_push, 0.
        felt = api.query("corexy_home_refine")['last_safe_start']
        # (where klippy has the head is where it is)
        api.gcode_ok("G1 X120 Y100 F6000")
        api.gcode_ok("M400")
        head = self.settled(machine.position)
        check(run_toolchanger_test.near(head, (120., 100.), 0.5),
              "after the home from %.1f, %.1f the head is at %.2f, %.2f"
              " and not at 120, 100" % ((x, y) + head))
        return felt, push
    def test_safe_start(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("T0", 60.)
        front = (WALL_X1 + 2.5, 20.)
        # In front of the bin, as a home was before: through the wall
        felt, push = self.home_from(front[0], front[1], 0)
        check(push > machine_sim.MAX_WALL_PUSH,
              "a home from in front of the bin did not meet its front wall"
              " (%.2fmm): this test shows nothing" % (push,))
        violations = machine.take_violations()
        check(len(violations) == 1 and "wall" in violations[0],
              "what the machine noted of that: %s" % (violations,))
        # ... and with the step to the side: 12mm, nothing met, and the
        # way back is beside the bin
        felt, push = self.home_from(front[0], front[1], 1)
        check(felt == {'touch': {'met': False, 'moved': 12.}} and push <= 0.,
              "a safe start from in front of the bin: %s, %.2fmm in a wall"
              % (felt, push))
        # In line with the wall towards the bed (where the tool offset
        # sensor is)
        felt, push = self.home_from(.5 * (WALL_X0 + WALL_X1), 5., 1)
        check(felt == {'touch': {'met': False, 'moved': 12.}} and push <= 0.,
              "a safe start from in front of the wall: %s, %.2fmm in a wall"
              % (felt, push))
        # Inside the bin the wall beside the nozzle ends the step, and
        # the way back is free
        inside = WALL_X1 + RADIUS + 1.7
        felt, push = self.home_from(inside, 100., 1)
        touch = felt.get('touch', {})
        # (the motors pull a head that was pushed to where their phase
        # is: up to 0.64mm from where it was put)
        check(touch.get('met') is True
              and 1.0 <= touch.get('moved', 0.) <= 2.5
              and push <= SAFE_START_PUSH,
              "a safe start from inside the bin: %s, %.2fmm in a wall"
              % (felt, push))
        # ... but only in the lane of the cleaner, as the first printer
        # showed: beside the purge position a part stands between the
        # wall and the lane.  From the lane in front of it the wall ends
        # the step, and the home goes back from where the step began,
        # past that part.  (Half a millimetre to the right of the
        # middle of the lane, for what the motors pull the head by: a
        # nozzle that is 0.35mm to the left is at the part.)
        machine.set_bin_part(True)
        lane = INSIDE_X + .5
        to_wall = lane - (WALL_X1 + RADIUS)
        felt, push = self.home_from(lane, 100., 1)
        touch = felt.get('touch', {})
        check(touch.get('met') is True
              and abs(touch.get('moved', 0.) - to_wall) < 0.8
              and push <= SAFE_START_PUSH,
              "a safe start from the lane of the cleaner: %s (the wall is"
              " %.2fmm away), %.2fmm in a wall or in the part beside the"
              " lane" % (felt, to_wall, push))
        # From the purge position the part itself ends the step, at
        # once, and the way back is the lane again
        part_y = .5 * (machine_sim.BIN_PART[2] + machine_sim.BIN_PART[3])
        to_part = lane - (machine_sim.BIN_PART[1] + RADIUS)
        felt, push = self.home_from(lane, part_y, 1)
        touch = felt.get('touch', {})
        check(touch.get('met') is True
              and abs(touch.get('moved', 0.) - to_part) < 0.8
              and push <= SAFE_START_PUSH,
              "a safe start from the purge position: %s (the part is"
              " %.2fmm away), %.2fmm in it or in a wall"
              % (felt, to_part, push))
        machine.set_bin_part(False)
        # Over the bed it is a step to the side
        felt, push = self.home_from(120., 100., 1)
        check(felt == {'touch': {'met': False, 'moved': 12.}},
              "a safe start from the middle of the bed: %s" % (felt,))
        # A head without a nozzle has nothing to feel with, and nothing
        # that the bin could meet
        api.gcode_ok("P0", 60.)
        felt, push = self.home_from(front[0], front[1], 1)
        check(felt == {} and push <= 0.,
              "a safe start with an empty head: %s, %.2fmm in a wall"
              % (felt, push))
        self.home_all()
        self.check_clean()

    # The cleaner is found where it is: the wall of the bin from both
    # sides, and its end from behind
    def test_cleaner_calibration(self):
        api, machine = self.session.api, self.machine
        def cleaner():
            return api.query("indx_nozzle_cleaner")
        api.gcode_ok("T0", 60.)
        api.gcode_ok("G1 X120 Y100 F12000")
        check(cleaner()['origin_offset'] == [0., 0.],
              "the cleaner is at %s" % (cleaner()['origin_offset'],))
        # (five touches each time once, two after that: the simulated
        # micro-controller of a machine that is busy is behind its
        # clock by a little more with every slow step)
        for shift, samples in (((0.6, -0.8), ""), ((-1.2, 0.5), " SAMPLES=2")):
            machine.set_bin_shift(*shift)
            err, out = self.run_script("INDX_CLEANER_CALIBRATE" + samples,
                                       400.)
            check(err is None, "the cleaner was not found at %s: %s\n%s"
                  % (shift, err, out))
            now = cleaner()
            found, last = now['origin_offset'], now['last_calibration']
            self.note_error("cleaner", found, shift)
            check(run_toolchanger_test.near(found, shift, CLEANER_TOLERANCE),
                  "the cleaner is %s from where it is meant to be, and was"
                  " found %s from there" % (shift, found))
            check(abs(last['nozzle_radius'] - machine_sim.BIN_NOZZLE_RADIUS)
                  < CLEANER_TOLERANCE and "SAVE_CONFIG to keep this" in out,
                  "the calibration found a nozzle of %.2fmm and said '%s'"
                  % (2. * last['nozzle_radius'], out))
            x, y = self.nozzle()[:2]
            check(x < machine_sim.BIN_WALL_X + shift[0] - 3.
                  and now['running'] is None,
                  "the nozzle is at %.2f, %.2f afterwards" % (x, y))
            self.check_clean()
        # What is found goes for the sequences of the cleaner
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("G750 Y87 F50")
        x, y = self.nozzle()[:2]
        want = (machine_sim.CLEANER_ORIGIN[0] + found[0],
                machine_sim.CLEANER_ORIGIN[1] + 87. + found[1])
        check(run_toolchanger_test.near((x, y), want, 0.05),
              "the purge position is at %.2f, %.2f and not at %.2f, %.2f"
              % ((x, y) + want))
        api.gcode_ok("G12 S91", 60.)
        # A cleaner that is too far from its place is not taken, nor is
        # one that is not there; what was found before stays
        # (2.9 mm further back is within what a cleaner may be off by,
        # and too much for the way around the end of its wall: the load
        # cell is what keeps the nozzle out of that end)
        for shift, text in (((3.6, 0.), "mm in X from where it should"),
                            ((0., -3.5), "mm in Y from where it should"),
                            ((0., 2.9), "the end of the bin's wall is in the"
                             " way"),
                            ((14., 0.), "didn't touch the outside of the"
                             " wall")):
            machine.set_bin_shift(*shift)
            self.gcode_error("INDX_CLEANER_CALIBRATE SAMPLES=2", text, 400.)
            now = cleaner()
            check(now['origin_offset'] == found and now['running'] is None,
                  "after a calibration that failed: %s" % (now,))
            # (beside the bin or behind it, not over its wall)
            x, y = self.nozzle()[:2]
            wall = machine_sim.BIN_WALL_X + shift[0]
            check(machine.wall_push() <= 0. and abs(x - wall) > 3.,
                  "the nozzle is left at %.2f, %.2f, with the wall at X%.2f"
                  % (x, y, wall))
        machine.set_bin_shift(0., 0.)
        # Not with a hot nozzle, and not without one
        api.gcode_ok("M104 S100")
        self.gcode_error("INDX_CLEANER_CALIBRATE", "needs a cold nozzle")
        api.gcode_ok("M104 S0")
        api.gcode_ok("P0", 60.)
        self.gcode_error("INDX_CLEANER_CALIBRATE", "needs a nozzle in the"
                         " INDX head")
        api.gcode_ok("T0", 60.)
        err, out = self.run_script("INDX_CLEANER_CALIBRATE SAMPLES=2", 400.)
        check(err is None and run_toolchanger_test.near(
            cleaner()['origin_offset'], (0., 0.), CLEANER_TOLERANCE),
              "the cleaner at its place: %s, %s"
              % (err, cleaner()['origin_offset']))
        api.gcode_ok("G1 X120 Y100 F12000")
        self.check_clean()
    def get_tests(self):
        return [self.test_startup, self.test_touch, self.test_safe_start,
                self.test_cleaner_calibration]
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
