#!/usr/bin/env python3
# Run precise CoreXY homing against a simulated machine
#
# As run_toolchanger_test.py, with motors that are as real ones in what
# matters here (gpio_sim.c): stalls that are noted a few steps early or
# late, steps that are only lost by the electrical cycle, and drivers
# that start on a set phase.  G28 is corexy_home_refine's COREXY_HOME.
#
#   run_homing_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, random, re, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, run_toolchanger_test
from run_sim_test import Session, check, wait_for

# The stalls of the tests are noted up to this many steps late: a
# quarter of an electrical cycle, which is 0.16mm of the head
STALL_JITTER = 8
TEST_POINT = (120., 100.)
# A step of a motor moves the head by 0.02mm in X and in Y
STEP_SIZE = 0.02
STEP_TOLERANCE = 0.001
# The dock that is measured (one that is where Prusa has it)
TEST_DOCK = 3

# Where the head goes to measure, from both stops
ORIGIN_OFFSET = 8.
# The acceleration of a home: the max_accel of sim_toolchanger.cfg, so
# that the homes of the other tests are what they were
HOME_ACCEL = 4000.
# How much further out one motor finds the low stop of X and the high
# stop of Y than two do, in the test of that (on a first printer: 1mm
# further and 2mm nearer, of 5mm).  Nearer than this and the point of
# the calibration that is closest to the stop, four of the coarse
# cycles of these motors from the origin point, would be at it.
SINGLE_MOTOR_STOPS = (2., -3.5)
# How far the home of X moves the head towards the stop of Y, in the
# test of that: up to this many cycles each time X homes, which is
# twice per home (on a first printer: up to 3.4mm in all, of 5mm).
# Two of them stay short of the stop.
HOME_SLIDE = 3

# (An electrical cycle of the simulated motors is 1.28mm of belt, four
# times that of the printer's: max_error is as much larger.)
HOMING_CONFIG = """
[corexy_home_refine]
origin_offset: %.0f
retract_dist: 15
settle_time: 0.1
speed: 100
accel: %.0f
max_error: 3
max_stop_offset: 5
measure_start_gcode:
    SET_PIN PIN=measuring VALUE=1
    SET_GCODE_VARIABLE MACRO=_HOME_ACCEL VARIABLE=seen VALUE={printer.toolhead.max_accel}
measure_end_gcode:
    SET_PIN PIN=measuring VALUE=0

# (the acceleration that the measurements of a home ran at)
[gcode_macro _HOME_ACCEL]
variable_seen: 0
gcode:

# (gpio_sim.c knows the line)
[output_pin measuring]
pin: gpio40

# (off, but for the test of a home with one)
[input_shaper]
""" % (ORIGIN_OFFSET, HOME_ACCEL)

# What G28 does to X and Y in sim_toolchanger.cfg, and here
PLAIN_HOME = """    G90
    G28 Y
    G1 Y203 F6000
    G28 X
    G1 X4 F6000
"""
PRECISE_HOME = """    COREXY_HOME
"""

def build_config(cfg):
    marker = "# (the last section"
    check(marker in cfg and PLAIN_HOME in cfg, "sim_toolchanger.cfg changed")
    cfg = cfg.replace(PLAIN_HOME, PRECISE_HOME)
    return cfg.replace(marker, HOMING_CONFIG + "\n" + marker)

class HomingSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_toolchanger_test.Tests):
    def __init__(self, args, workdir):
        run_toolchanger_test.Tests.__init__(self, args, workdir,
                                            session_class=HomingSession)
        # The drivers of the simulated machine can not be asked for
        # their phase: they are ones that start with the micro-controller
        self.machine.set_drivers_restart(True)
        # ... and that pull a head that was moved by hand to their phase
        self.machine.fixed_phase = True
        self.rnd = random.Random(7)
        self.reference = None
        self.stops = None
    def refine(self):
        return self.session.api.query("corexy_home_refine")
    def run_output(self, script, timeout=300.):
        api = self.session.api
        pos = api.output_pos()
        api.gcode_ok(script, timeout)
        return api.output_since(pos)
    # Where the head really is when klippy has it at the test point
    def head_at_test_point(self):
        api = self.session.api
        api.gcode_ok("G1 X%.1f Y%.1f F18000" % TEST_POINT)
        api.gcode_ok("M400")
        return self.settled(self.machine.position)
    def check_reference(self, what):
        head = self.head_at_test_point()
        check(run_toolchanger_test.near(head, self.reference, STEP_TOLERANCE),
              "%s: the head is at %.3f, %.3f and not at %.3f, %.3f"
              % ((what,) + head + self.reference))
    # Where a calibration says that one motor found the stops (mm from
    # the origin point)
    def found_stops(self, out):
        found = [float(v) for v in re.findall(r"stop ([0-9.]+)mm", out)]
        check(len(found) == 2, "the calibration said '%s'" % (out,))
        return found
    def move_away(self):
        self.session.api.gcode_ok("G1 X%.2f Y%.2f F18000" % (
            self.rnd.uniform(20., 240.), self.rnd.uniform(10., 190.)))

    def test_startup(self):
        api = self.session.api
        self.session.wait_state("ready")
        self.wait_checked()
        status = self.refine()
        check(not status['calibrated'] and not status['refined']
              and status['origin'] is None, "status %s" % (status,))
        self.gcode_error("COREXY_HOME_MEASURE HOME=0", "Must home")
        self.gcode_error("COREXY_HOME COARSE=0", "isn't calibrated")
        # Without a calibration it homes as klippy does
        out = self.run_output("G28 X Y")
        check("homed coarsely" in out, "homing said '%s'" % (out,))
        api.gcode_ok("SET_KINEMATIC_POSITION Z=10 SET_HOMED=z")
        homed = api.query("toolhead")['homed_axes']
        check('x' in homed and 'y' in homed, "homed axes %s" % (homed,))
        check(run_toolchanger_test.near(self.head_at_test_point(),
                                        TEST_POINT, 0.15),
              "the head is not at the test point after a coarse home")
        self.check_clean()
    def test_measure(self):
        machine = self.machine
        out = self.run_output("COREXY_HOME_MEASURE SAMPLES=4")
        spans = [float(v) for v in re.findall(r"\(([0-9.]+) cycles apart\)",
                                              out)]
        check(len(spans) == 2 and max(spans) <= 0.1 and "The point is at"
              in out, "measured '%s'" % (out,))
        # ... which leaves the position alone
        check(run_toolchanger_test.near(self.head_at_test_point(),
                                        TEST_POINT, 0.15),
              "the head is not at the test point after a measurement")
        machine.set_stall_jitter(STALL_JITTER)
        out = self.run_output("COREXY_HOME_MEASURE SAMPLES=8")
        spans = [float(v) for v in re.findall(r"\(([0-9.]+) cycles apart\)",
                                              out)]
        check(len(spans) == 2 and 0. < max(spans) <= 0.3,
              "measured '%s' with stalls that are noted late" % (out,))
        self.check_clean()
    def test_calibrate(self):
        out = self.run_output("COREXY_HOME_CALIBRATE", 600.)
        check("Precise homing is calibrated" in out, "it said '%s'" % (out,))
        self.stops = self.found_stops(out)
        status = self.refine()
        # (the origin point is where most of the calibration's homes
        # landed, and the last of them is at it or beside it)
        check(status['calibrated'] and status['refined']
              and max([abs(g) for g in status['grid']]) <= 1,
              "status %s" % (status,))
        origin = status['origin']
        self.reference = self.head_at_test_point()
        check(run_toolchanger_test.near(self.reference, TEST_POINT, 0.15),
              "the head is at %.3f, %.3f after the calibration"
              % self.reference)
        # The calibration is kept, and holds with a micro-controller
        # that started anew
        self.session.firmware_restart("gcode/script", {"script": "SAVE_CONFIG"})
        self.session.wait_state("ready")
        self.wait_checked()
        self.machine.set_stall_jitter(STALL_JITTER)
        status = self.refine()
        check(status['calibrated'] and not status['refined']
              and run_toolchanger_test.near(status['origin'], origin, 1e-3),
              "status %s after a restart (the origin was %s)"
              % (status, origin))
        self.home()
        check(self.refine()['refined'], "G28 did not home precisely")
        self.check_reference("after a restart")
        self.check_clean()
    # Each home puts the head at the same place, to the step
    def test_precision(self):
        api = self.session.api
        grids = set()
        for i in range(6):
            self.move_away()
            api.gcode_ok("G28 X Y", 120.)
            status = self.refine()
            check(status['refined'], "status %s" % (status,))
            grids.add(tuple(status['grid']))
            self.check_reference("home %d (grid point %s)"
                                 % (i, status['grid']))
        # ... which a coarse home does not do (or this test would not
        # show anything)
        coarse = []
        for i in range(6):
            self.move_away()
            api.gcode_ok("COREXY_HOME REFINE=0", 120.)
            check(not self.refine()['refined'], "a coarse home is refined")
            coarse.append(self.head_at_test_point())
        spread = max([max(values) - min(values) for values in zip(*coarse)])
        check(0.03 < spread < 0.5, "coarse homes are %.3fmm apart (%s)"
              % (spread, coarse))
        print("     grid points %s, coarse homes %.2fmm apart"
              % (sorted(grids), spread))
        self.check_clean()
    # A coarse home that is off by whole cycles of the motors
    def test_skipped_cycles(self):
        api, machine = self.session.api, self.machine
        for skip in ((1, 0), (0, -1), (-2, 1), (2, 2), (-1, -2)):
            api.gcode_ok("COREXY_HOME REFINE=0", 120.)
            api.gcode_ok("M400")
            machine.skip_cycles(*skip)
            api.gcode_ok("COREXY_HOME COARSE=0", 120.)
            status = self.refine()
            check(status['refined'], "status %s" % (status,))
            self.check_reference("motors that skipped %s cycles (grid point"
                                 " %s)" % (skip, status['grid']))
        self.check_clean()
    def test_failures(self):
        api, machine = self.session.api, self.machine
        # A home that is too far off to be made precise
        api.gcode_ok("COREXY_HOME REFINE=0", 120.)
        api.gcode_ok("M400")
        failures = self.refine()['failures']
        machine.skip_cycles(8, 0)
        self.gcode_error("COREXY_HOME COARSE=0", "Precise homing failed", 120.)
        status = self.refine()
        check(not status['refined'] and status['failures'] == failures + 1,
              "status %s" % (status,))
        homed = api.query("toolhead")['homed_axes']
        check('x' in homed and 'y' in homed, "homed axes %s" % (homed,))
        # ... unless the stops are looked for, as for a position that
        # did not come from a home
        homes = self.refine()['homes']
        api.gcode_ok("COREXY_HOME COARSE=0 SEARCH=1", 120.)
        status = self.refine()
        check(status['refined'] and status['homes'] == homes,
              "status %s" % (status,))
        self.check_reference("a position that was far off and made precise"
                             " without a home (grid point %s)"
                             % (status['grid'],))
        self.gcode_error("COREXY_HOME SEARCH=1", "COARSE=0")
        api.gcode_ok("COREXY_HOME REFINE=0", 120.)
        api.gcode_ok("M400")
        machine.skip_cycles(8, 0)
        self.gcode_error("COREXY_HOME COARSE=0", "Precise homing failed", 120.)
        api.gcode_ok("G28 X Y", 120.)
        self.check_reference("after a home that could not be made precise")
        # A measurement that fails: the home is tried again
        failures = self.refine()['failures']
        self.move_away()
        machine.blind_next_measurement()
        api.gcode_ok("G28 X Y", 180.)
        status = self.refine()
        check(status['refined'] and status['failures'] == failures + 1,
              "status %s" % (status,))
        self.check_reference("after a measurement that failed")
        self.check_clean()
    # A home that is close to the middle between two grid points is made
    # again.  Both stops are further out here, by more than half a cycle
    # (which is 0.32mm of the way to a stop): the calibration was made
    # with stalls that are noted 4 steps late on average, or 0.08mm, and
    # these are noted at once.
    def test_unstable(self):
        api, machine = self.session.api, self.machine
        machine.set_stall_jitter(0)
        again = "Homing again"
        note = "If this keeps happening, calibrate again"
        def stops_between(enable):
            machine.set_single_motor_stops(*(2 * [.38 if enable else 0.]))
        try:
            # ... once: the next one is a good one
            self.move_away()
            api.gcode_ok("M400")
            stops_between(True)
            homes, pos = self.refine()['homes'], api.output_pos()
            msg_id = api.send("gcode/script", {"script": "G28 X Y"})
            wait_for(lambda: again in api.output_since(pos), 120.,
                     "the home to be made again")
            stops_between(False)
            res = api.wait(msg_id, 180.)
            check("error" not in res, "the home failed: %s" % (res,))
            out, status = api.output_since(pos), self.refine()
            check(out.count(again) == 1 and note not in out
                  and status['refined'] and not status['unstable']
                  and status['homes'] == homes + 1,
                  "status %s, '%s'" % (status, out))
            self.check_reference("a home that was made again (grid point %s)"
                                 % (status['grid'],))
            # ... each time: the last one counts, and it says so
            self.move_away()
            api.gcode_ok("M400")
            stops_between(True)
            out, status = self.run_output("G28 X Y"), self.refine()
            check(out.count(again) == 2 and out.count(note) == 1
                  and status['refined'] and status['unstable'],
                  "status %s, '%s'" % (status, out))
            # Without a coarse home there is none to make again
            out, status = self.run_output("COREXY_HOME COARSE=0"), self.refine()
            check(again not in out and out.count(note) == 1
                  and status['refined'] and status['unstable'],
                  "status %s, '%s'" % (status, out))
        finally:
            stops_between(False)
            machine.set_stall_jitter(STALL_JITTER)
        self.home()
        self.check_reference("after homes between two grid points")
        self.check_clean()
    # The tool changer counts the steps from a dock that it measures to
    # where the head is known.  A home in between loses steps on a
    # printer (the head that the home of X moves along its stop, above:
    # the motors are in step again some cycles from where they were),
    # and the dock comes out that far off.  So there is no home: precise
    # homing makes the position precise from where the dock is expected.
    #
    # Motors that are switched on pull a head that was put into a dock by
    # hand to the phase of their drivers.  That is up to 0.16mm on the
    # printer, which a dock with loosened screws takes, and four times
    # as much with the coarse motors of this machine.  So the dock of
    # the test is put where the head stays.
    def test_dock(self):
        api, machine = self.session.api, self.machine
        dock = TEST_DOCK
        api.gcode_ok("INDX_DOCK_CALIBRATE DOCK=%d" % (dock,), 180.)
        wait_for(lambda: not machine.motors_enabled(), 1.,
                 "the motors to be turned off")
        # (the head is in somebody's hand: nothing homes, #295)
        for command in ("COREXY_HOME", "COREXY_HOME_CALIBRATE",
                        "COREXY_HOME_MEASURE"):
            self.gcode_error(command, "calibrated by hand")
        check(not machine.motors_enabled(),
              "a home that was refused turned the motors on")
        seat = machine.nearest_in_step(*machine.dock_seat(dock))
        x, y = machine.docks[dock]
        dx, dy = machine.dock_seat(dock)
        machine.move_dock(dock, seat[0] + x - dx, seat[1] + y - dy)
        machine.push_head_into_dock(dock)
        pushed = machine.position()
        lost = machine.lost_steps()
        machine.set_home_slide(HOME_SLIDE)
        homes, slid = self.refine()['homes'], machine.get_home_slid()
        api.gcode_ok("INDX_DOCK_ACCEPT", 180.)
        machine.set_home_slide(0)
        check(machine.lost_steps() > lost, "the head did not stall")
        status = self.refine()
        check(status['refined'], "the position after the dock is coarse")
        check(status['homes'] == homes and machine.get_home_slid() == slid,
              "the dock was measured with a home (%s, %d cycles)"
              % (status, machine.get_home_slid() - slid))
        # Where the head goes for the dock that was found: as deep as
        # the dock is, or deeper by a stall that was noted late
        found = self.changer()['docks'][dock]
        check(found is not None, "dock %d was not found" % (dock,))
        dx, dy = [f + r - t - d for f, r, t, d in zip(
            found, self.reference, TEST_POINT, machine.docks[dock])]
        late = STALL_JITTER * 2. * STEP_SIZE
        check(abs(dx) <= 0.1 and -late - 0.1 <= dy <= 0.1,
              "dock %d found at %s, which is off by %.3f, %.3f (it is at %s,"
              " the head was put at %s, and is at %s for %s)"
              % (dock, found, dx, dy, machine.docks[dock], pushed,
                 self.reference, TEST_POINT))
        self.check_reference("after a dock was measured")
        # A tool from there, and back
        self.move_away()
        api.gcode_ok("M400")
        lost = machine.lost_steps()
        api.gcode_ok("T%d" % (dock,), 120.)
        status = self.changer()
        check(status['tool'] == dock and machine.head_nozzle == dock,
              "state %s, nozzle %s" % (status, machine.head_nozzle))
        api.gcode_ok("P0", 120.)
        status = self.changer()
        check(status['tool'] == -1 and machine.head_nozzle is None
              and machine.dock_nozzles == list(range(8)),
              "state %s, nozzles %s" % (status, machine.dock_nozzles))
        check(machine.lost_steps() == lost, "the motors lost steps")
        self.check_reference("after a tool change")
        self.check_clean()
    # One motor does not find the stops where two do.  On a first
    # printer the back one was up to 2.4mm nearer than the coarse home
    # had it, which was more than a measurement took: nothing could be
    # calibrated.  The calibration now looks for the stops, the homes
    # after it expect them where it found them, and the position counts
    # from there.
    def test_single_motor_stops(self):
        api, machine = self.session.api, self.machine
        near = run_toolchanger_test.near
        further_x, further_y = SINGLE_MOTOR_STOPS
        machine.set_single_motor_stops(further_x, further_y)
        self.move_away()
        out = self.run_output("COREXY_HOME_CALIBRATE", 600.)
        check("Precise homing is calibrated" in out, "it said '%s'" % (out,))
        # (Y, then X.  The phase of the motors puts the head up to a
        # cycle of each from where a coarse home has the origin point)
        found = self.found_stops(out)
        want = [self.stops[0] + further_y, self.stops[1] + further_x]
        check(near(found, want, 0.8),
              "it found the stops at %s and not at %s ('%s')"
              % (found, want, out))
        status = self.refine()
        # (the origin point is where most of the calibration's homes
        # landed, and the last of them is at it or beside it)
        check(status['calibrated'] and status['refined']
              and max([abs(g) for g in status['grid']]) <= 1,
              "status %s" % (status,))
        # The position counts from where one motor finds the stops
        self.reference = self.head_at_test_point()
        want = (TEST_POINT[0] - further_x, TEST_POINT[1] + further_y)
        check(near(self.reference, want, 0.2),
              "the head is at %.3f, %.3f and not at %.3f, %.3f after a"
              " calibration with such stops" % (self.reference + want))
        for i in range(4):
            self.move_away()
            api.gcode_ok("G28 X Y", 120.)
            status = self.refine()
            check(status['refined'], "status %s" % (status,))
            self.check_reference("home %d with stops that one motor finds"
                                 " elsewhere (grid point %s)"
                                 % (i, status['grid']))
        # A home that is precise is made precise again from where the
        # position has the origin point, which is not where a coarse
        # home has it - with belts that skipped as well
        for skip in ((0, 0), (1, -1)):
            self.move_away()
            api.gcode_ok("M400")
            machine.skip_cycles(*skip)
            api.gcode_ok("COREXY_HOME COARSE=0", 120.)
            status = self.refine()
            check(status['refined'], "status %s" % (status,))
            self.check_reference("a precise home made precise again, with"
                                 " motors that skipped %s cycles (grid"
                                 " point %s)" % (skip, status['grid']))
        # What a measurement expects, from a coarse home
        out = self.run_output("COREXY_HOME_MEASURE SAMPLES=2")
        expected = [float(v) for v in re.findall(
            r"Expected . after ([0-9]+) and . after ([0-9]+) steps", out)[0]]
        steps = [stop / STEP_SIZE for stop in found]
        check("None" not in out and near(expected, steps, 1.),
              "it expects the stops after %s steps and not %s ('%s')"
              % (expected, steps, out))
        self.check_clean()
    # The home of one axis moves the other.  When an axis homes only
    # the stall of one motor is looked at, and until it is noted the two
    # motors can move the head along the stop it stands at: on a first
    # printer the home of X left Y up to 3.4mm off, more than a precise
    # home takes.  So the axis that homed first homes again after the
    # other one, and a coarse home is as good as it is without that.
    def test_home_slide(self):
        api, machine = self.session.api, self.machine
        machine.set_home_slide(HOME_SLIDE)
        slid, failures = machine.get_home_slid(), self.refine()['failures']
        for i in range(6):
            self.move_away()
            api.gcode_ok("G28 X Y", 120.)
            status = self.refine()
            check(status['refined'] and status['failures'] == failures,
                  "status %s with a head that the home of X moves"
                  % (status,))
            self.check_reference("home %d with a head that the home of X"
                                 " moves (grid point %s)"
                                 % (i, status['grid']))
        coarse = []
        for i in range(6):
            self.move_away()
            api.gcode_ok("COREXY_HOME REFINE=0", 120.)
            coarse.append(self.head_at_test_point())
        spread = max([max(values) - min(values) for values in zip(*coarse)])
        check(spread < 0.5, "coarse homes are %.3fmm apart with a head that"
              " the home of X moves (%s)" % (spread, coarse))
        # ... and it did move (or this test would not show anything)
        slid = machine.get_home_slid() - slid
        check(slid >= 12, "the home of X moved the head by %d cycles in"
              " 12 homes" % (slid,))
        print("     the homes of X moved the head by %d cycles, coarse"
              " homes %.2fmm apart" % (slid, spread))
        machine.set_home_slide(0)
        self.home()
        self.check_reference("after homes that moved the head")
        self.check_clean()
    # A home from wherever the head was left or pushed, with the motors
    # off: it feels its way before it homes.  The walls of the waste
    # bin stop the head here, as they do on a printer.
    def safe_home_from(self, x, y, nozzle=None):
        api, machine = self.session.api, self.machine
        api.gcode_ok("M84")
        wait_for(lambda: not machine.motors_enabled(), 2.,
                 "the motors to be turned off")
        if nozzle is None:
            machine.remove_nozzle()
        else:
            machine.set_dock_nozzle(nozzle, None)
            machine.insert_nozzle(nozzle)
        machine.push_head(x, y)
        machine.max_wall_push = 0.
        api.gcode_ok("COREXY_HOME SAFE_START=1 FEEL=1", 240.)
        status = self.refine()
        what = "a home from %.1f, %.1f%s" % (
            x, y, "" if nozzle is None else " with a nozzle")
        check(status['refined'], "%s is not precise: %s" % (what, status))
        check(machine.max_wall_push <= 0.2,
              "%s pushed the nozzle %.2fmm into a wall of the bin"
              % (what, machine.max_wall_push))
        self.check_reference(what)
        if nozzle is not None:
            machine.remove_nozzle()
            machine.set_dock_nozzle(nozzle, nozzle)
        felt = status['last_safe_start']
        print("     %s: %s" % (what, felt))
        return felt, what
    def test_safe_start(self):
        api, machine = self.session.api, self.machine
        status = self.refine()
        check(status['safe_starts'] == 0 and status['last_safe_start'] is None,
              "a safe start that nobody asked for: %s" % (status,))
        machine.set_bin_stops(True)
        def check_felt(felt_what, y, x):
            felt, what = felt_what
            for axis, (stalled, low, high) in (('y', y), ('x', x)):
                got = felt[axis]
                check(got['stalled'] == stalled
                      and low <= got['moved'] <= high,
                      "%s: %s %s after %.1fmm, and not %s after %.0f to"
                      " %.0fmm" % (what, axis.upper(),
                                   "stalled" if got['stalled'] else "free",
                                   got['moved'],
                                   "stalled" if stalled else "free",
                                   low, high))
        # The middle of the bed: back to the stop, and 40mm to the left
        check_felt(self.safe_home_from(120., 100.),
                   (True, 100., 112.), (False, 39.9, 40.1))
        # The lane in front of the waste bin, where the tool offset
        # sensor is: the way back ends at the front wall of the bin, and
        # the home starts beside it
        check_felt(self.safe_home_from(257.5, 20., nozzle=0),
                   (True, 33., 38.), (False, 39.9, 40.1))
        # The last dock is in that lane: a head that stands in front of
        # it (clear of the dock, where the lock of the head is the
        # machine's to work)
        dock_x, dock_y = machine.docks[7]
        start_y = dock_y + machine_sim.DOCK_CLEAR + 4.
        wall_y = (machine_sim.BIN_WALLS[1][2] - machine_sim.BIN_NOZZLE_RADIUS
                  + machine_sim.BIN_STOP_PUSH)
        check_felt(self.safe_home_from(dock_x, start_y, nozzle=7),
                   (True, wall_y - start_y - 3., wall_y - start_y + 3.),
                   (False, 39.9, 40.1))
        # Inside the bin: it is open at the back
        check_felt(self.safe_home_from(258.5, 100., nozzle=0),
                   (True, 100., 112.), (False, 39.9, 40.1))
        # The left edge of the bed: the step to the left ends at the stop
        check_felt(self.safe_home_from(5., 100.),
                   (True, 100., 112.), (True, 3., 9.))
        # An empty head passes over the bin
        check_felt(self.safe_home_from(257.5, 20.),
                   (True, 180., 192.), (False, 39.9, 40.1))
        machine.set_bin_stops(False)
        check(self.refine()['safe_starts'] == 6, "safe starts: %s"
              % (self.refine(),))
        # This config has no [load_cell_touch]: without the motors that
        # feel the way there is nothing to start safely with, and the
        # head stays where it is
        api.gcode_ok("M84")
        wait_for(lambda: not machine.motors_enabled(), 1.,
                 "the motors to be turned off")
        before = machine.position()
        self.gcode_error("COREXY_HOME SAFE_START=1 FEEL=0",
                         "there's no [load_cell_touch]")
        check(machine.position() == before and not machine.motors_enabled()
              and self.refine()['safe_starts'] == 6,
              "a safe start without a load cell moved the head from %s to"
              " %s: %s" % (before, machine.position(), self.refine()))
        # A home as it was before stays as it was
        self.home()
        check(self.refine()['safe_starts'] == 6,
              "a home felt its way without being asked to")
        self.check_reference("after the safe starts")
        self.check_clean()
    # Stall outputs that read as met while the head stands still (those
    # of drivers that are not set up yet): a home is refused, and
    # nothing moves.  Without the check every homing move ends where it
    # starts, and the moves in between walk the head away.
    def test_stuck_stops(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("G1 X120 Y100 F18000")
        api.gcode_ok("M400")
        before = self.settled(machine.position)
        status = self.refine()
        machine.set_stall_stuck(True)
        try:
            self.gcode_error("COREXY_HOME", "reads as triggered although"
                             " the head isn't moving")
            self.gcode_error("COREXY_HOME SAFE_START=1 FEEL=1",
                             "reads as triggered although the head isn't"
                             " moving")
            api.gcode_ok("M84")
            self.gcode_error("G28 X Y", "Nothing was moved")
        finally:
            machine.set_stall_stuck(False)
        after = self.settled(machine.position)
        check(run_toolchanger_test.near(before, after, STEP_TOLERANCE),
              "the head moved from %.3f, %.3f to %.3f, %.3f"
              % (before + after))
        now = self.refine()
        check(now['homes'] == status['homes']
              and now['failures'] == status['failures']
              and now['safe_starts'] == status['safe_starts'],
              "a home that was refused counted: %s" % (now,))
        self.home()
        self.check_reference("after a home that was refused")
        self.check_clean()
    # A home runs at the acceleration of its option, whatever the print
    # has left, and gives back what it found
    def test_home_accel(self):
        api, machine = self.session.api, self.machine
        def accel():
            return api.query("toolhead")['max_accel']
        was = accel()
        try:
            for limit, expected in ((2. * HOME_ACCEL, HOME_ACCEL),
                                    (.5 * HOME_ACCEL, .5 * HOME_ACCEL)):
                self.move_away()
                api.gcode_ok("SET_GCODE_VARIABLE MACRO=_HOME_ACCEL"
                             " VARIABLE=seen VALUE=0")
                api.gcode_ok("SET_VELOCITY_LIMIT ACCEL=%.0f" % (limit,))
                self.home()
                seen = api.query("gcode_macro _HOME_ACCEL")['seen']
                check(abs(seen - expected) < 1.,
                      "with %.0f the home ran at %.0f and not at %.0f"
                      % (limit, seen, expected))
                check(abs(accel() - limit) < 1.,
                      "the home left %.0f where it found %.0f"
                      % (accel(), limit))
            # ... also when it ends with an error
            api.gcode_ok("SET_VELOCITY_LIMIT ACCEL=%.0f" % (2. * HOME_ACCEL,))
            machine.set_stall_stuck(True)
            try:
                self.gcode_error("COREXY_HOME", "reads as triggered although"
                                 " the head isn't moving")
            finally:
                machine.set_stall_stuck(False)
            check(abs(accel() - 2. * HOME_ACCEL) < 1.,
                  "a home that was refused left %.0f" % (accel(),))
        finally:
            api.gcode_ok("SET_VELOCITY_LIMIT ACCEL=%.0f" % (was,))
        self.home()
        self.check_reference("after homes at other accelerations")
        self.check_clean()
    # A home with an input shaper whose two axes differ, as a first
    # printer has it: the shaper would move the other motor too while
    # one is measured, and is off meanwhile.  (What that guards against,
    # a stall that is noted while the head gets to speed, is not
    # something this machine does: home_shaper_test.py has the rest.)
    def test_input_shaper(self):
        api = self.session.api
        api.gcode_ok("SET_INPUT_SHAPER SHAPER_TYPE=mzv SHAPER_FREQ_X=62"
                     " SHAPER_FREQ_Y=44.4")
        try:
            for i in range(3):
                self.move_away()
                self.home()
                self.check_reference("after home %d with an input shaper"
                                     % (i + 1,))
        finally:
            api.gcode_ok("SET_INPUT_SHAPER SHAPER_FREQ_X=0 SHAPER_FREQ_Y=0")
        self.home()
        self.check_reference("after the homes with an input shaper")
        self.check_clean()
    # A calibration with a head that the home of X moves, by another
    # amount each time: it homes several times and counts from where
    # most of those homes landed, so that the homes after it are not at
    # the edge of what a home may be off.  (On a first printer one
    # calibration took a home that had landed 1.2mm from the others,
    # and a home in three failed after it.)  The coarse homes of this
    # machine land on one grid point or on the next, so what is seen
    # here is that such a calibration runs, says where its homes
    # landed and leaves every position where it was;
    # home_calibration_test.py has the homes that land far apart.
    def test_calibration_landings(self):
        api, machine = self.session.api, self.machine
        near = run_toolchanger_test.near
        # (where the calibration before this one has the test point:
        # the stops are where test_single_motor_stops left them)
        before = self.reference
        machine.set_home_slide(HOME_SLIDE)
        try:
            self.move_away()
            out = self.run_output("COREXY_HOME_CALIBRATE", 900.)
            check("Precise homing is calibrated" in out
                  and "The 5 homes of the calibration landed within" in out,
                  "it said '%s'" % (out,))
            landed = [float(v) for v in
                      re.findall(r"within ([0-9.]+)mm", out)]
            # (a cycle of these motors is 1.28mm of belt, 0.64mm at a
            # stop: the head slides by up to two times HOME_SLIDE)
            check(len(landed) == 2 and max(landed) <= 2 * HOME_SLIDE * 0.64
                  + 0.7, "the homes landed %s ('%s')" % (landed, out))
            status = self.refine()
            check(status['calibrated'] and status['refined']
                  and max([abs(g) for g in status['grid']]) <= 1,
                  "status %s" % (status,))
            self.reference = self.head_at_test_point()
            check(near(self.reference, before, 0.15),
                  "the head is at %.3f, %.3f after the calibration, and was"
                  " at %.3f, %.3f" % (self.reference + before))
            failures = status['failures']
            grids = []
            for i in range(6):
                self.move_away()
                api.gcode_ok("G28 X Y", 120.)
                status = self.refine()
                check(status['refined'] and status['failures'] == failures,
                      "status %s after such a calibration" % (status,))
                grids.append(tuple(status['grid']))
                self.check_reference("home %d after such a calibration"
                                     " (grid point %s)" % (i, grids[-1]))
            print("     the homes of the calibration landed within %s mm,"
                  " the homes after it at %s" % (landed, grids))
            # One home alone is what it was before
            self.move_away()
            out = self.run_output("COREXY_HOME_CALIBRATE HOMES=1", 600.)
            check("Precise homing is calibrated" in out
                  and "homes of the calibration" not in out,
                  "with one home it said '%s'" % (out,))
            self.reference = self.head_at_test_point()
            check(near(self.reference, before, 0.15),
                  "the head is at %.3f, %.3f after a calibration with one"
                  " home, and was at %.3f, %.3f" % (self.reference + before))
        finally:
            machine.set_home_slide(0)
        self.home()
        self.check_reference("after the calibrations")
        self.check_clean()
    def get_tests(self):
        return [self.test_startup, self.test_measure, self.test_calibrate,
                self.test_precision, self.test_skipped_cycles,
                self.test_failures, self.test_unstable,
                self.test_home_slide, self.test_dock,
                self.test_single_motor_stops, self.test_safe_start,
                self.test_stuck_stops, self.test_home_accel,
                self.test_input_shaper, self.test_calibration_landings]
    def get_setup_tests(self):
        return [self.test_startup, self.test_calibrate]

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    run_toolchanger_test.main(Tests, "corexy_homing_")
