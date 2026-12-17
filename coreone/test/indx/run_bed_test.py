#!/usr/bin/env python3
# Run Z homing and bed leveling against a simulated machine
#
# As run_tool_offset_test.py (a nozzle that touches the bed, felt by the
# load cell of head_sim.py), with a bed that has edges and is not flat:
# it is tilted, bowed and twisted the way a sheet on a heated bed is.
# Z homes with the nozzle on the bed, a mesh is probed, and the nozzle
# is then moved over the bed to see that it keeps its height.
#
#   run_bed_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, run_toolchanger_test, run_tool_offset_test
from run_sim_test import Session, TestFailure, check, wait_for
from run_tool_offset_test import NOZZLE_OFFSETS, PROBE_DEPTH

near = run_toolchanger_test.near

# Where Z homes: Prusa's Z_SAFE_HOMING point of a Core One with INDX
HOME_POINT = (10., 10.)
# What Z is raised by before anything else moves, when a home starts
Z_HOP = 3.
# The mesh: Prusa's firmware probes seven by seven points of the sheet
MESH_MIN = (10., 10.)
MESH_MAX = (240., 195.)
MESH_COUNT = (7, 7)
# The bed of the test (mm): how much higher it is at the far end of X
# and of Y than at the near one, how far its middle is above its edges,
# and how far two opposite corners are above the other two
BED_TILT = (0.25, -0.15)
BED_BOW = 0.12
BED_TWIST = 0.08
# How far the reading of the load cell at rest is moved in the test
# (counts; the configuration of the test has 100 counts per gram, and a
# force_safety_limit can be 5000g at most).  On a printer it was 5750g
# from where it had been a few hours before.
REST_SHIFT = 600000
# A probe ends with the nozzle up to PROBE_DEPTH in the bed, a little
# deeper or less deep each time, and Z moves in steps of 0.01mm
MESH_TOLERANCE = 0.03
FOLLOW_TOLERANCE = 0.035

OLD_MESH = """mesh_min: 80, 90
mesh_max: 120, 110
probe_count: 5, 3
"""
NEW_MESH = """mesh_min: %.0f, %.0f
mesh_max: %.0f, %.0f
probe_count: %d, %d
algorithm: bicubic
speed: 200
horizontal_move_z: 1.5
""" % (MESH_MIN + MESH_MAX + MESH_COUNT)

# G28 of sim_toolchanger.cfg, and here.  A home starts with Z out of
# the way: a nozzle that stands on the bed (after a print, or because
# the printer was switched off like that) would be dragged over it by
# the home of X and Y, and a load cell that is tared with the nozzle on
# the bed feels nothing when the bed goes on up.  Z is not known then,
# so it is taken for homed while it is raised, and is not homed after
# that unless this home made it so.  Z homes at a place where there is
# a bed, as Prusa's firmware has it - and with a nozzle: an empty head
# picks tool 0 first, as that firmware picks a tool before it homes Z
# (the tool change is not to move a Z that is not known).
OLD_HOME = """    G90
    G28 Y
    G1 Y203 F6000
    G28 X
    G1 X4 F6000
    {% if 'Z' in params or not ('X' in params or 'Y' in params) %}
    G28 Z
    {% endif %}
"""
NEW_HOME = """    {%% set z_homed = 'z' in printer.toolhead.homed_axes %%}
    {%% set z_asked = 'Z' in params or not ('X' in params or 'Y' in params) %%}
    G90
    {%% if not z_homed %%}
    SET_KINEMATIC_POSITION Z=0 SET_HOMED=z
    G1 Z%(hop).0f F600
    {%% elif printer.toolhead.position.z < %(hop).0f %%}
    G1 Z%(hop).0f F600
    {%% endif %%}
    G28 Y
    G1 Y203 F6000
    G28 X
    G1 X4 F6000
    {%% if z_asked %%}
    {%% if printer.indx_toolchanger.tool < 0 and printer.indx_head.nozzle_present != 'present' %%}
    {%% if not z_homed %%}
    SET_KINEMATIC_POSITION SET_HOMED=z CLEAR_HOMED=z
    {%% endif %%}
    INDX_PICK_TOOL TOOL=0 S=1 L=0 D=0
    SET_KINEMATIC_POSITION Z=%(hop).0f SET_HOMED=z
    {%% endif %%}
    G1 X%(x).0f Y%(y).0f F12000
    G28 Z
    G1 Z%(hop).0f F600
    {%% elif not z_homed %%}
    SET_KINEMATIC_POSITION SET_HOMED=z CLEAR_HOMED=z
    {%% endif %%}
""" % {'hop': Z_HOP, 'x': HOME_POINT[0], 'y': HOME_POINT[1]}

# (a home of Z alone goes the same way)
OLD_AXES = "[homing_override]\naxes: xy\n"
NEW_AXES = "[homing_override]\naxes: xyz\n"

def build_config(cfg):
    cfg = run_tool_offset_test.build_config(cfg)
    for old, new in ((OLD_MESH, NEW_MESH), (OLD_HOME, NEW_HOME),
                     (OLD_AXES, NEW_AXES)):
        check(cfg.count(old) == 1, "sim_toolchanger.cfg changed")
        cfg = cfg.replace(old, new)
    return cfg

class BedSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

# The shape of the bed of the test (added to the slope that the bed of
# machine_sim.py has anyway)
def bed_shape(x, y):
    (x0, x1), (y0, y1) = machine_sim.BED_SHEET
    u = (x - x0) / (x1 - x0)
    v = (y - y0) / (y1 - y0)
    return (BED_TILT[0] * u + BED_TILT[1] * v
            + BED_BOW * (1. - (2. * u - 1.)**2) * (1. - (2. * v - 1.)**2)
            + BED_TWIST * (2. * u - 1.) * (2. * v - 1.))

class Tests(run_tool_offset_test.Tests):
    def __init__(self, args, workdir, session_class=BedSession):
        run_tool_offset_test.Tests.__init__(self, args, workdir,
                                            session_class=session_class)
        self.machine.bed_edges = machine_sim.BED_SHEET
        self.mesh = None
        self.mesh_error = self.follow_error = 0.
    def homed_axes(self):
        return self.session.api.query("toolhead")['homed_axes']
    # The bed under a place, from where it is at the place Z homed at
    def bed_height(self, x, y):
        machine = self.machine
        return machine.bed_floor(x, y) - machine.bed_floor(*HOME_POINT)
    def set_true_offsets(self, tools):
        for tool in tools:
            self.session.api.gcode_ok(
                "SET_INDX_TOOL_OFFSET TOOL=%d X=%.3f Y=%.3f Z=%.3f"
                % ((tool,) + tuple(NOZZLE_OFFSETS[tool])))
    def home_all(self):
        api = self.session.api
        err, out = self.run_probing(lambda: (api.gcode("G28", 180.), None))
        if err is not None:
            raise TestFailure("'G28' failed: %s" % (err,))

    def test_startup(self):
        self.session.wait_state("ready")
        self.wait_checked()
        self.wait_sensor("ready")
        check(self.machine.head_nozzle is None, "the head is not empty")
        self.check_clean()
    # A head without a nozzle has nothing to feel the bed with: the bed
    # would go on up into the head.  Nothing is probed with it, and a
    # home of all axes picks a tool for its Z.
    def test_empty_head(self):
        api, machine = self.session.api, self.machine
        # X and Y alone home, pick nothing and leave Z as it was: not
        # homed
        api.gcode_ok("G28 X Y", 60.)
        check(self.homed_axes() == "xy", "homed axes '%s' after a home of X"
              " and Y" % (self.homed_axes(),))
        check(machine.head_nozzle is None, "a home of X and Y picked"
              " nozzle %s" % (machine.head_nozzle,))
        self.gcode_error("G1 Z1", "Must home")
        # A probe by itself is refused before the bed moves
        api.gcode_ok("SET_KINEMATIC_POSITION Z=5 SET_HOMED=z")
        start = machine.z_position()
        err = api.gcode("PROBE", 60.)
        check(err is not None and "no nozzle" in err,
              "a probe with an empty head: %s" % (err,))
        check(machine.z_position() >= start - 0.001,
              "the bed went up by %.3fmm for an empty head"
              % (start - machine.z_position(),))
        api.gcode_ok("SET_KINEMATIC_POSITION CLEAR_HOMED=z")
        api.gcode_ok("M84")
        # A home of all axes: tool 0 is picked once X and Y are homed -
        # without a move of Z, which is not known yet - and Z homes with
        # its nozzle
        # (It is tool 0 of the printer, whatever the last print had
        # its tools mapped to)
        # (... and the mesh of that print is still there: the way to
        # the place where Z homes goes through it)
        self.set_true_offsets((0, 1))
        api.gcode_ok("M863 M P1 L0")
        api.gcode_ok("M863 E1")
        api.gcode_ok("BED_MESH_PROFILE LOAD=slope")
        start = machine.z_position()
        lowest = [start]
        stop = threading.Event()
        def watch():
            while not stop.wait(0.02):
                if machine.head_nozzle is None:
                    lowest[0] = min(lowest[0], machine.z_position())
        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        try:
            self.home_all()
        finally:
            stop.set()
            thread.join()
        check(lowest[0] >= start - 0.001, "the bed went up by %.3fmm before"
              " the head had a nozzle" % (start - lowest[0],))
        check(self.homed_axes() == "xyz" and machine.head_nozzle == 0,
              "after a home with an empty head: homed axes '%s', nozzle %s"
              " in the head" % (self.homed_axes(), machine.head_nozzle))
        x, y, height = self.nozzle()
        check(near((x, y), HOME_POINT, 0.05)
              and -PROBE_DEPTH < height - Z_HOP < 0.,
              "the nozzle is at %.3f, %.3f, %.3fmm above the bed after a"
              " home that picked it" % (x, y, height))
        api.gcode_ok("M863 R")
        api.gcode_ok("BED_MESH_CLEAR")
        self.check_clean()
        self.check_clean()
    def test_home_z(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("T0", 60.)
        self.set_true_offsets((0, 1))
        self.home_all()
        check(self.homed_axes() == "xyz", "homed axes '%s'"
              % (self.homed_axes(),))
        # Z homed with the nozzle at the place for it ...
        x, y, height = self.nozzle()
        check(near((x, y), HOME_POINT, 0.05),
              "the nozzle is at %.3f, %.3f after homing" % (x, y))
        # ... and Z is the height of the nozzle over the bed there (the
        # load cell triggers when the nozzle already presses on it)
        check(-PROBE_DEPTH < height - Z_HOP < 0.,
              "the nozzle is %.3fmm above the bed and not %.0f"
              % (height, Z_HOP))
        self.home_height = height - Z_HOP
        # The load cell does not rest where it did - by more than the
        # safety limit of the probe, as on a printer, where the reading
        # at rest moves with the temperature of the nozzle, from one
        # nozzle to the next and when the head is powered up.  The
        # limit counts from the tare of a probe
        # (force_safety_limit_from_tare), and Z homes as before.  The
        # rest of this test runs with the reading moved the other way.
        for shift in (REST_SHIFT, -REST_SHIFT):
            self.sim.force_counts = shift
            time.sleep(0.5)
            self.home_all()
            x, y, height = self.nozzle()
            check(near((x, y), HOME_POINT, 0.05)
                  and -PROBE_DEPTH < height - Z_HOP < 0.,
                  "with the load cell resting %d counts from its reference"
                  " the nozzle is at %.3f, %.3f, %.3fmm above the bed after"
                  " homing" % (shift, x, y, height))
        # A home that starts with the nozzle on the bed: nothing drags
        # it over the bed, and Z homes as from anywhere else
        api.gcode_ok("G1 Z-0.03 F300")
        api.gcode_ok("M400")
        check(machine.nozzle_position()[2] < 0., "the nozzle is not on the"
              " bed (%.3f)" % (machine.nozzle_position()[2],))
        api.gcode_ok("M84")
        check(self.homed_axes() == "", "homed axes '%s' with the motors off"
              % (self.homed_axes(),))
        self.home_all()
        x, y, height = self.nozzle()
        check(-PROBE_DEPTH < height - Z_HOP < 0.,
              "the nozzle is %.3fmm above the bed after a home that started"
              " on it" % (height,))
        # Another tool, with a nozzle that sits lower: Z is where its
        # nozzle is
        api.gcode_ok("T1", 90.)
        self.home_all()
        x, y, height = self.nozzle()
        check(near((x, y), HOME_POINT, 0.05) and
              -PROBE_DEPTH < height - Z_HOP < 0.,
              "the nozzle of tool 1 is at %.3f, %.3f, %.3fmm above the bed"
              % (x, y, height))
        api.gcode_ok("T0", 90.)
        self.check_clean()
    # A bed that is not flat is probed, and the mesh says what it is
    # like
    def test_mesh(self):
        api, machine = self.session.api, self.machine
        machine.bed_shape = bed_shape
        self.home_all()
        err, out = self.run_probing(
            lambda: self.run_script("BED_MESH_CALIBRATE", 600.))
        check(err is None, "BED_MESH_CALIBRATE failed: %s\n%s" % (err, out))
        mesh = api.query("bed_mesh")
        matrix = mesh['probed_matrix']
        # (klippy rounds the distance between two points to 0.01mm)
        low, high = mesh['mesh_min'], mesh['mesh_max']
        check(len(matrix) == MESH_COUNT[1]
              and all([len(row) == MESH_COUNT[0] for row in matrix])
              and near(low, MESH_MIN, 0.05) and near(high, MESH_MAX, 0.05),
              "the mesh is from %s to %s, with %s" % (low, high, matrix))
        spread = (max([max(row) for row in matrix])
                  - min([min(row) for row in matrix]))
        check(spread > 0.25, "the bed of the test is flat (%.3f)" % (spread,))
        for j, row in enumerate(matrix):
            y = low[1] + j * (high[1] - low[1]) / (len(matrix) - 1)
            for i, got in enumerate(row):
                x = low[0] + i * (high[0] - low[0]) / (len(row) - 1)
                expected = self.bed_height(x, y)
                self.mesh_error = max(self.mesh_error, abs(got - expected))
                check(abs(got - expected) <= MESH_TOLERANCE,
                      "the mesh has %.3f at %.1f, %.1f, the bed is at %.3f"
                      % (got, x, y, expected))
        self.mesh = matrix
        self.check_clean()
    # With the mesh the nozzle keeps its height over the bed, at the
    # points that were probed and between them, with any tool
    def test_follow(self):
        api, machine = self.session.api, self.machine
        places = [(10., 10.), (125., 102.), (240., 195.), (240., 10.),
                  (10., 195.), (67., 50.), (180., 160.), (30., 120.),
                  (210., 40.), (125., 10.), (125., 195.)]
        want = 0.3
        for tool in (0, 1):
            if self.changer()['tool'] != tool:
                api.gcode_ok("T%d" % (tool,), 90.)
            api.gcode_ok("G1 Z%.2f F600" % (want,))
            for place in places:
                api.gcode_ok("G1 X%.1f Y%.1f F12000" % place)
                x, y, height = self.nozzle()
                check(near((x, y), place, 0.05),
                      "the nozzle of tool %d is at %.3f, %.3f and not at"
                      " %.1f, %.1f" % ((tool, x, y) + place))
                error = height - (want + self.home_height)
                self.follow_error = max(self.follow_error, abs(error))
                check(abs(error) <= FOLLOW_TOLERANCE,
                      "the nozzle of tool %d is %.3fmm above the bed at"
                      " %.1f, %.1f and not %.3f"
                      % ((tool, height) + place
                         + (want + self.home_height,)))
            api.gcode_ok("G1 Z%.0f F600" % (Z_HOP,))
        # A print ends with its tool parked, the motors off and its mesh
        # still there: a home of all axes picks tool 0, and gets to the
        # place where Z homes through that mesh
        api.gcode_ok("P0", 90.)
        api.gcode_ok("M84")
        self.home_all()
        check(self.homed_axes() == "xyz" and machine.head_nozzle == 0,
              "after a home with an empty head and a mesh: homed axes '%s',"
              " nozzle %s in the head" % (self.homed_axes(),
                                           machine.head_nozzle))
        # ... and without it, it does not (or this shows nothing)
        api.gcode_ok("BED_MESH_CLEAR")
        api.gcode_ok("G1 Z%.2f F600" % (want,))
        api.gcode_ok("G1 X125 Y102 F12000")
        x, y, height = self.nozzle()
        check(abs(height - (want + self.home_height)) > 0.1,
              "the nozzle is %.3fmm above a bed that is not flat, without"
              " a mesh" % (height,))
        api.gcode_ok("G1 Z%.0f F600" % (Z_HOP,))
        api.gcode_ok("T0", 90.)
        self.check_clean()
    # Beside the bed there is nothing to touch: a probe there ends with
    # an error, at the lowest that Z goes
    def test_beside_bed(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("G1 X-0.8 Y100 F12000")
        err, out = self.run_probing(lambda: self.run_script("PROBE", 120.))
        check(err is not None and "No trigger" in err,
              "a probe beside the bed: %s" % (err,))
        check(machine.nozzle_position()[2] > 100.,
              "there is a bed at %.1f, %.1f" % machine.position())
        # (homing that fails turns the motors off)
        self.home_all()
        x, y, height = self.nozzle()
        check(-PROBE_DEPTH < height - Z_HOP < 0.,
              "the nozzle is %.3fmm above the bed after a probe that"
              " failed" % (height,))
        self.check_clean()
    def get_tests(self):
        return [self.test_startup, self.test_empty_head, self.test_home_z,
                self.test_mesh, self.test_follow, self.test_beside_bed]
    def get_setup_tests(self):
        return [self.test_startup]
    def run(self):
        try:
            return run_tool_offset_test.Tests.run(self)
        finally:
            print("the mesh was up to %.3fmm from the bed, and the nozzle up"
                  " to %.3fmm from its height over it"
                  % (self.mesh_error, self.follow_error))

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_bed_")
