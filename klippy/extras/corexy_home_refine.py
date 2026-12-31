# Precise homing of a CoreXY printer that homes against its frame
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# A motor that stalls against the frame is not noted at the same place
# each time: homing without switches is good to a few tenths of a
# millimeter.  But a stepper motor that stands on a given phase of its
# electrical cycle can only be at places that are a whole cycle (four
# full steps) apart, and a coarse home is good enough to tell which of
# those it is.  This follows Prusa's firmware (homing_corexy.cpp):
#
# - The head goes to a point close to the home corner, and both motors
#   go to a set phase.
# - One motor alone then runs the head into the frame, once in each
#   direction.  (That moves the head diagonally: into one stop, and
#   back into the other.)  The two distances give the place of the head
#   in cycles of each motor - plus a fraction that is the same every
#   time, as the frame does not move.  That fraction is measured once,
#   at several points and several times over: the calibration.
# - Without the fraction whole numbers are left, and with them the place
#   of the head is known to the microstep.  A second point is measured
#   to check them.
#
# One motor does not find the stops quite where two do: on a first
# printer the back one was 0.4 to 0.6mm nearer and the left one 0.1 to
# 0.9mm further than the home of both motors had them.  So the
# calibration looks for the stops first, in a wide window, and from
# then on they are expected where it found them.
#
# The coarse home has to be good enough for that, and the axis that
# homes first is not: on the same printer the home of the second axis
# left the first one up to 3.4mm off (only one motor's stall is looked
# at, and until it is noted the head can move along the stop it stands
# at).  So the first axis homes once more after the second.
import logging, math
from . import homing

# The phase that the motors are put on, as the MSCNT of a TMC driver: a
# full step with the same current in both coils
ZERO_PHASE_MSCNT = 896
# Grid points, in cycles of the other and of the measured motor: those
# of the calibration, and the one that a home is checked at
CALIBRATION_POINTS = ((1, -3), (-3, -1), (3, 1), (-1, 3), (0, 0))
VALIDATION_POINT = (-1, 3)
# The calibration goes over its points until each is known to this
# (width of the 95% confidence interval, in cycles)
CALIBRATION_MIN_CI = 0.5
CALIBRATION_MAX_PASSES = 10
# How far a coarse home may land from where most of them do (mm at a
# stop).  On a first printer the homes of a calibration, and those after
# it, landed up to 0.95mm from that place: with 1mm here a home was
# one reading of a cold motor from "a stop is further than expected".
# What a home ends with does not depend on it: that is measured.
DEFAULT_MAX_ERROR = 1.5
# How much of max_error the homes of a calibration may be apart from
# their middle before the calibration says so
CALIBRATION_MAX_SPREAD = 0.7
ORIGIN_SWEEP = 128
# A point that is within this of the middle between two grid points (in
# all) may be taken for either
UNSTABLE_THRESHOLD = 0.25
# How many measurements at a point have to agree, and to what (cycles).
# A driver looks for a stall once per full step, a quarter of a cycle:
# measurements of one stop are a multiple of that apart, give or take a
# step for the time at which the stall line is read.  (On a first
# printer they were 0, 16, 17, 32 and 33 of 64 steps apart.)
MEASURE_PROBES = 2
MEASURE_AGREE = 0.5
# How far off a stop may be at a point whose distance to another point
# of the same home is known (cycles): the measurement itself
POINT_ERROR = 1.5

# Two-sided 95% value of Student's t
T95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228)

def t95_value(dof):
    if dof <= len(T95):
        return T95[dof - 1]
    if dof <= 15:
        return 2.131
    if dof <= 20:
        return 2.086
    if dof <= 30:
        return 2.042
    return 1.96

# The fraction that a set of values in cycles has in common: the one
# with the least sum of squared distances, going around the cycle
def common_fraction(values):
    fracs = [v - math.floor(v) for v in values]
    def wrap(d):
        return d - math.floor(d + .5)
    best = min([float(i) / ORIGIN_SWEEP for i in range(ORIGIN_SWEEP)],
               key=lambda f: sum([wrap(v - f)**2 for v in fracs]))
    best += sum([wrap(v - best) for v in fracs]) / len(fracs)
    return best - math.floor(best)

def is_unstable(cycles, origin):
    for c, o in zip(cycles, origin):
        d = abs(c - o)
        if abs(d - math.floor(d) - .5) < UNSTABLE_THRESHOLD / 2.:
            return True
    return False

# Where some homes landed, each as its grid point: the grid point that
# most of them are around.  At a landing (g0, g1) the stops are g0 + g1
# and g0 - g1 cycles further than at (0, 0).  It is the grid point next
# to the median of each stop, so that one home that landed far off does
# not count for more than one; of several as near, the one that the
# furthest landing is nearest to.  Returns it, and for each stop how far
# the furthest landing is from it (cycles).
def median(values):
    values = sorted(values)
    half = len(values) // 2
    if len(values) % 2:
        return values[half]
    return .5 * (values[half - 1] + values[half])
def landing_centre(grids):
    plus = [g[0] + g[1] for g in grids]
    minus = [g[0] - g[1] for g in grids]
    mid = (median(plus), median(minus))
    def spread(centre):
        return (max([abs(p - (centre[0] + centre[1])) for p in plus]),
                max([abs(m - (centre[0] - centre[1])) for m in minus]))
    mid0 = int(math.floor(.5 * (mid[0] + mid[1])))
    mid1 = int(math.floor(.5 * (mid[0] - mid[1])))
    best = None
    for g0 in range(mid0 - 1, mid0 + 3):
        for g1 in range(mid1 - 1, mid1 + 3):
            off = (abs(g0 + g1 - mid[0]), abs(g0 - g1 - mid[1]))
            key = (max(off), sum(off), max(spread((g0, g1))),
                   abs(g0) + abs(g1), g0, g1)
            if best is None or key < best:
                best = key
    centre = best[-2:]
    return centre, spread(centre)

# A measurement that failed - the home may be tried again
class RefineError(Exception):
    pass

class CoreXYHomeRefine:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.gcode = self.printer.lookup_object('gcode')
        if config.getsection('printer').get('kinematics') != 'corexy':
            raise config.error("%s is for corexy kinematics" % (self.name,))
        # The coarse home
        self.home_y_first = config.getboolean('home_y_first', True)
        self.home_first_again = config.getboolean('home_first_again', True)
        self.retract_dist = config.getfloat('retract_dist', 30., minval=0.)
        self.settle_time = config.getfloat('settle_time', 1., minval=0.)
        self.speed = config.getfloat('speed', 50., above=0.)
        # The acceleration of a home and of its measurements (without
        # it: whatever the acceleration of the printer is just then)
        self.accel = config.getfloat('accel', None, above=0.)
        # A start that is safe wherever the head is (see _safe_start)
        self.safe_start = config.getboolean('safe_start', False)
        self.safe_start_feel = config.getboolean('safe_start_feel', False)
        self.safe_start_current = config.getfloat('safe_start_current', 0.35,
                                                  above=0.)
        self.safe_start_speed = config.getfloat('safe_start_speed', None,
                                                above=0.)
        self.safe_start_backoff = config.getfloat('safe_start_backoff', 3.,
                                                  minval=0.)
        self.safe_start_sidestep = config.getfloat('safe_start_sidestep',
                                                   40., minval=0.)
        self.safe_start_touch = config.getfloat('safe_start_touch', 12.,
                                                minval=0.)
        self.safe_start_touch_speed = config.getfloat(
            'safe_start_touch_speed', 20., above=0.)
        self.safe_starts = 0
        self.last_safe_start = None
        self.check_stops = config.getboolean('check_stops', True)
        # The measurements
        self.origin_offset = config.getfloat('origin_offset', 5., above=0.)
        self.measure_speed = config.getfloat('measure_speed', None, above=0.)
        self.max_error = config.getfloat('max_error', DEFAULT_MAX_ERROR,
                                         above=0.)
        self.max_stop_offset = config.getfloat('max_stop_offset', 3.,
                                               above=0.)
        self.measure_retries = config.getint('measure_retries', 10, minval=0)
        self.retries = config.getint('retries', 6, minval=1)
        self.unstable_retries = config.getint('unstable_retries', 2, minval=0)
        self.calibration_homes = config.getint('calibration_homes', 5,
                                               minval=1)
        # (what a measurement that failed read, for the log)
        self.probe_log = []
        gcode_macro = self.printer.load_object(config, 'gcode_macro')
        self.start_gcode = gcode_macro.load_template(
            config, 'measure_start_gcode', '')
        self.end_gcode = gcode_macro.load_template(
            config, 'measure_end_gcode', '')
        self.microsteps = [
            config.getsection('stepper_' + axis).getint('microsteps',
                                                        note_valid=False)
            for axis in 'xy']
        self.origin = config.getfloatlist('calibrated_origin', None, count=2)
        # State
        self.toolhead = None
        self.refined = self.unstable = False
        self.grid = None
        self.homes = self.failures = 0
        # The position counts from where one motor finds the stops (a
        # precise home) and not from where two do (a coarse one)
        self.precise_pos = False
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self.printer.register_event_handler("homing:home_rails_end",
                                            self._handle_home_rails_end)
        self.printer.register_event_handler("stepper_enable:motor_off",
                                            self._handle_motor_off)
        self.gcode.register_command("COREXY_HOME", self.cmd_COREXY_HOME,
                                    desc=self.cmd_COREXY_HOME_help)
        self.gcode.register_command(
            "COREXY_HOME_CALIBRATE", self.cmd_COREXY_HOME_CALIBRATE,
            desc=self.cmd_COREXY_HOME_CALIBRATE_help)
        self.gcode.register_command(
            "COREXY_HOME_MEASURE", self.cmd_COREXY_HOME_MEASURE,
            desc=self.cmd_COREXY_HOME_MEASURE_help)
    def _handle_connect(self):
        problem = self._check_safe_start(self.safe_start_feel)
        if self.safe_start and problem is not None:
            raise self.printer.config_error(
                "%s: safe_start is on, but %s" % (self.name, problem))
        self.toolhead = self.printer.lookup_object('toolhead')
        self.config_velocity = self.toolhead.get_max_velocity()[0]
        kin = self.toolhead.get_kinematics()
        self.rails = kin.rails[:2]
        # Motor A turns with X + Y, motor B with X - Y
        self.steppers = [rail.get_steppers()[0] for rail in self.rails]
        step_dists = [s.get_step_dist() for s in self.steppers]
        if (abs(step_dists[0] - step_dists[1]) > 1e-9
            or self.microsteps[0] != self.microsteps[1]):
            raise self.printer.config_error(
                "%s needs the same steps on stepper_x and stepper_y"
                % (self.name,))
        self.step_dist = step_dists[0]
        infos = [rail.get_homing_info() for rail in self.rails]
        self.home_pos = [info.position_endstop for info in infos]
        self.home_dir = [1 if info.positive_dir else -1 for info in infos]
        # The motor that runs the head into one stop each way, and the
        # way that Y goes when it takes X up
        self.m = int(self.home_dir[0] == self.home_dir[1])
        self.o = 1 - self.m
        self.m_dir_y = -1 if self.m else 1
        # ... and the stop it finds each way
        self.plus_axis = int(self.home_dir[0] < 0)
        # (a motor that turns alone moves the head diagonally)
        if self.measure_speed is None:
            self.measure_speed = infos[self.m].speed
        self.measure_head_speed = self.measure_speed / math.sqrt(2.)
        self.tmcs = [self._lookup_tmc(s.get_name()) for s in self.steppers]
        # Steps of an electrical cycle
        self.cycle = 4 * self.microsteps[0]
        # How far off a stop may be (steps): at a point of a home whose
        # stops are known, after a new home, and before a calibration
        # has found where one motor meets the stops
        self.point_eps = POINT_ERROR * self.cycle
        self.home_eps = (2. * self.max_error / self.step_dist
                         + self.point_eps)
        self.search_eps = (2. * self.max_stop_offset / self.step_dist
                           + self.point_eps)
    def _handle_home_rails_end(self, homing_state, rails):
        if [rail for rail in rails if rail in self.rails]:
            self.precise_pos = False
    def _handle_motor_off(self):
        self.precise_pos = False
    def _lookup_tmc(self, stepper_name):
        for name, obj in self.printer.lookup_objects():
            parts = name.split()
            if (len(parts) == 2 and parts[0].startswith('tmc')
                and parts[1] == stepper_name):
                return obj
        return None

    # The motors, by their steps
    def _steps_at(self, pos):
        return [s.get_mcu_position(s.calc_position_from_coord(pos))
                for s in self.steppers]
    def _get_steps(self):
        return self._steps_at(self.toolhead.get_position())
    def _move_to_steps(self, steps):
        cmd_a, cmd_b = [s.mcu_to_commanded_position(mcu_pos)
                        for s, mcu_pos in zip(self.steppers, steps)]
        pos = self.toolhead.get_position()
        pos[0] = .5 * (cmd_a + cmd_b)
        pos[1] = .5 * (cmd_a - cmd_b)
        if self._steps_at(pos) != list(steps):
            raise self.printer.command_error(
                "%s: no place for steps %s" % (self.name, steps))
        self.toolhead.manual_move(pos[:2], self.speed)
    def _grid_steps(self, origin, grid):
        steps = list(origin)
        steps[self.o] -= self.home_dir[0] * grid[0] * self.cycle
        steps[self.m] -= grid[1] * self.cycle
        return steps
    def _get_phase(self, index, mcu_pos):
        stepper = self.steppers[index]
        tmc = self.tmcs[index]
        if tmc is None:
            # A driver that can not be asked: it is taken to have
            # started with the micro-controller
            offset, phases = 0, self.cycle
        else:
            offset, phases = tmc.get_phase_offset()
            if offset is None or phases != self.cycle:
                raise self.printer.command_error(
                    "The phase of %s is not known" % (stepper.get_name(),))
        zero = ZERO_PHASE_MSCNT
        if not stepper.get_dir_inverted()[0]:
            zero = 1023 - zero
        zero = int(zero / 1024. * phases + .5) % phases
        return (mcu_pos + offset) % phases, zero
    # Put both motors on the set phase (each by less than a cycle, and
    # always the same way)
    def _phase_align(self):
        steps = self._get_steps()
        for index in (0, 1):
            phase, zero = self._get_phase(index, steps[index])
            if self.home_dir[index] < 0:
                steps[index] += (zero - phase) % self.cycle
            else:
                steps[index] -= (phase - zero) % self.cycle
        self._move_to_steps(steps)
        return steps

    # Run the measured motor alone by up to that many steps, and back.
    # Returns the steps after which it stalled (None if it did not).
    def _measure_axis_distance(self, start, travel):
        pos = self.toolhead.get_position()
        pos[0] += .5 * travel * self.step_dist
        pos[1] += .5 * self.m_dir_y * travel * self.step_dist
        hmove = homing.HomingMove(self.printer,
                                  self.rails[self.m].get_endstops())
        hit = True
        try:
            hmove.homing_move(pos, self.measure_head_speed, probe_pos=True)
        except self.printer.command_error as e:
            if self.printer.is_shutdown() or "No trigger on" not in str(e):
                raise
            hit = False
        steps = {sp.stepper_name: (sp.trig_pos - sp.start_pos,
                                   sp.halt_pos - sp.start_pos)
                 for sp in hmove.stepper_positions}
        measured = steps.get(self.steppers[self.m].get_name())
        self.probe_log.append("%+d: %s" % (
            travel, "no stall" if not hit else "stall after %d" % measured[0]))
        other = self.steppers[self.o].get_name()
        if steps.get(other) != (0, 0):
            raise self.printer.command_error(
                "%s: %s moved during a measurement (%s steps when the stall"
                " was detected, %s when it came to rest)"
                % ((self.name, other) + tuple(steps.get(other, ('?', '?')))))
        self._move_to_steps(start)
        if not hit:
            return None
        return steps[self.steppers[self.m].get_name()][0]
    # The steps from the origin point to the stop each way: where two
    # motors have them, and where the calibration found them for one
    def _nominal_stops(self):
        nominal = 2. * self.origin_offset / self.step_dist
        return [nominal, nominal]
    def _calibrated_stops(self):
        if self.origin is None:
            return None
        return [(self.origin[0] + self.origin[1]) * self.cycle,
                (self.origin[0] - self.origin[1]) * self.cycle]
    # ... and where they are expected from the origin point as the
    # position has it.  After a precise home the position counts from
    # where one motor finds the stops: they are origin_offset away.
    def _expected_stops(self):
        if self.precise_pos or self.origin is None:
            return self._nominal_stops()
        return self._calibrated_stops()
    def _stops_from_cycles(self, cycles):
        return [(cycles[0] + cycles[1]) * self.cycle,
                (cycles[0] - cycles[1]) * self.cycle]
    # What is expected at a grid point, with the steps to the stops at
    # the origin point and how far off they may be: the steps to the
    # stop each way, the least that counts and what the motor needs to
    # get to speed
    def _get_expected(self, grid, stops, eps):
        expected = [stops[0] + (grid[0] + grid[1]) * self.cycle,
                    stops[1] + (grid[0] - grid[1]) * self.cycle]
        eventtime = self.printer.get_reactor().monotonic()
        accel = self.toolhead.get_status(eventtime)['max_accel']
        accel_steps = (self.measure_head_speed**2 / (2. * accel)
                       * math.sqrt(2.) / self.step_dist)
        # A stall is only noted at speed: a stop has to be further than
        # the motor needs to get there
        if min(expected) - .5 * self.cycle <= accel_steps:
            raise self.printer.command_error(
                "%s: a stop is too close for measure_speed and the"
                " acceleration (see origin_offset)" % (self.name,))
        lowest = [max(e - eps, accel_steps) for e in expected]
        return expected, lowest, accel_steps
    # Measure the place of the head, which is at a grid point: in cycles
    # of the other motor and of the measured one
    def _measure_point(self, origin, grid, stops, eps):
        start = self._grid_steps(origin, grid)
        expected, lowest, accel_steps = self._get_expected(grid, stops, eps)
        self.probe_log.append(
            "point %s, stops expected after %d and %d steps (at most %d"
            " more)" % (tuple(grid), expected[0], expected[1], eps))
        probes = []
        retries = 0
        while 1:
            probe = []
            for sign, exp_steps, low_steps in zip((1, -1), expected, lowest):
                travel = sign * int(math.ceil(exp_steps + eps + accel_steps))
                while 1:
                    steps = self._measure_axis_distance(start, travel)
                    if steps is None:
                        raise RefineError("the head didn't reach a stop")
                    steps *= sign
                    if steps > exp_steps + eps:
                        raise RefineError("a stop is further than expected")
                    if steps >= low_steps:
                        break
                    retries += 1
                    if retries > self.measure_retries:
                        raise RefineError("the motor stalled before it reached"
                                          " a stop")
                probe.append(steps)
            probes.append(probe)
            # (the first one at a point is not used)
            if len(probes) <= MEASURE_PROBES:
                continue
            last = probes[-MEASURE_PROBES:]
            diff = max([abs(a - b) for prev, cur in zip(last, last[1:])
                        for a, b in zip(prev, cur)])
            if diff <= MEASURE_AGREE * self.cycle + 1:
                break
            retries += 1
            if retries > self.measure_retries:
                raise RefineError("the measurements do not agree")
        logging.info("%s: point %s, steps to the stops %s", self.name,
                     tuple(grid), probes)
        d_plus, d_minus = [sum(values) / float(len(last))
                           for values in zip(*last)]
        return (.5 * (d_plus + d_minus) / self.cycle,
                .5 * (d_plus - d_minus) / self.cycle)
    # One motor turns alone at a measurement.  An input shaper whose two
    # axes differ makes the other one follow while the head gets to
    # speed (by a step, with 62Hz and 44Hz at 500mm/s^2), and a stall
    # that is noted then finds it moved: the shaper is off meanwhile.
    def _lookup_shaper(self):
        ishaper = self.printer.lookup_object('input_shaper', None)
        if ishaper is None or not [s for s in ishaper.get_shapers()
                                   if s.is_enabled()]:
            # (also one that something else has switched off, which
            # stays off)
            return None
        return ishaper
    # Run a function that measures, with the head at the origin point.
    # It gets the steps of that point and returns the place of the point
    # in cycles (or None, to leave the position alone).
    def _run_measurements(self, func):
        toolhead = self.toolhead
        eventtime = self.printer.get_reactor().monotonic()
        homed = toolhead.get_status(eventtime)['homed_axes']
        if 'x' not in homed or 'y' not in homed:
            raise self.printer.command_error("Must home X and Y first")
        # The measured motor is sent past the stops: for that the
        # position is taken to the middle of the range meanwhile
        pos = toolhead.get_position()
        shift = [.5 * sum(rail.get_range()) - pos[axis]
                 for axis, rail in enumerate(self.rails)]
        self._shift_position(shift)
        cycles = error = None
        self.probe_log = []
        ishaper = self._lookup_shaper()
        cleanup = [self.end_gcode.run_gcode_from_command]
        try:
            if ishaper is not None:
                cleanup.append(ishaper.enable_shaping)
                ishaper.disable_shaping()
            self.start_gcode.run_gcode_from_command()
            origin = self._phase_align()
            cycles = func(origin)
            self._move_to_steps(origin)
        except (RefineError, self.printer.command_error) as e:
            error = e
        if not self.printer.is_shutdown():
            for func in cleanup:
                try:
                    func()
                except self.printer.command_error as e:
                    if error is None:
                        error = e
        if error is not None or cycles is None:
            self._shift_position([-shift[0], -shift[1]])
            if error is not None:
                raise error
            return
        # The place of the origin point, from its distance to the stops
        dists = [0., 0.]
        dists[self.plus_axis] = (cycles[0] + cycles[1]) * self.cycle
        dists[1 - self.plus_axis] = (cycles[0] - cycles[1]) * self.cycle
        pos = toolhead.get_position()
        for axis in (0, 1):
            pos[axis] = (self.home_pos[axis] - self.home_dir[axis]
                         * .5 * dists[axis] * self.step_dist)
        toolhead.set_position(pos)
        self.precise_pos = True
    def _shift_position(self, shift):
        pos = self.toolhead.get_position()
        pos[0] += shift[0]
        pos[1] += shift[1]
        self.toolhead.set_position(pos)
    # Find the grid point that the origin point is on, and check that
    # with a second one.  A position that did not come from a home may
    # be off by more than a home is: the stops are then looked for as
    # at the start of a calibration, and the second point is expected
    # from the first.
    def _measure_home(self, origin, search=False):
        stops, eps = self._expected_stops(), self.home_eps
        if search:
            stops, eps = self._nominal_stops(), self.search_eps
        cycles = self._measure_point(origin, (0, 0), stops, eps)
        grid = [int(round(c - o)) for c, o in zip(cycles, self.origin)]
        unstable = is_unstable(cycles, self.origin)
        if search:
            stops, eps = self._stops_from_cycles(cycles), self.point_eps
        self._move_to_steps(self._grid_steps(origin, VALIDATION_POINT))
        cycles = self._measure_point(origin, VALIDATION_POINT, stops, eps)
        check = [int(round(c - o)) - g
                 for c, o, g in zip(cycles, self.origin, VALIDATION_POINT)]
        if check != grid:
            raise RefineError("two points do not agree (%s and %s)"
                              % (grid, check))
        self.grid = grid
        self.unstable = unstable and is_unstable(cycles, self.origin)
        return [g + o for g, o in zip(grid, self.origin)]
    def _measure_origin(self, origin):
        # Where one motor finds the stops, which is not where two do
        stops = self._stops_from_cycles(self._measure_point(
            origin, (0, 0), self._nominal_stops(), self.search_eps))
        logging.info("%s: one motor finds the stops after %.0f and %.0f"
                     " steps (two after %.0f)", self.name, stops[0],
                     stops[1], self._nominal_stops()[0])
        passes = []
        converged = False
        while not converged:
            if len(passes) >= CALIBRATION_MAX_PASSES:
                raise RefineError("the measurements did not settle")
            points = []
            for grid in CALIBRATION_POINTS:
                self._move_to_steps(self._grid_steps(origin, grid))
                points.append(self._measure_point(origin, grid, stops,
                                                  self.point_eps))
            passes.append(points)
            if len(passes) < 2:
                continue
            converged = True
            count = len(passes)
            for index, grid in enumerate(CALIBRATION_POINTS):
                for axis in (0, 1):
                    values = [points[index][axis] for points in passes]
                    if max(values) - min(values) >= 1.:
                        raise RefineError(
                            "point %s differs by more than a cycle between"
                            " passes" % (grid,))
                    mean = sum(values) / count
                    stddev = math.sqrt(sum([(v - mean)**2 for v in values])
                                       / (count - 1))
                    ci = 2. * t95_value(count - 1) * stddev / math.sqrt(count)
                    if ci >= CALIBRATION_MIN_CI:
                        converged = False
        # Every measurement, as one of the origin point
        cal_origin = []
        for axis in (0, 1):
            values = [cycles[axis] - grid[axis] for points in passes
                      for grid, cycles in zip(CALIBRATION_POINTS, points)]
            frac = common_fraction(values)
            value = round(values[0] - frac) + frac
            if [v for v in values if abs(v - value) >= .5]:
                raise RefineError("the points are not on a grid")
            cal_origin.append(value)
        self.origin = cal_origin
        self._move_to_steps(origin)
        return len(passes)

    # The coarse home: each axis twice, the second time from a set
    # distance, and then to the origin point.  The home of the second
    # axis moves the first one, so that one homes again after it (and
    # only once before it: that home just gets the head to where the
    # second axis is free to home).
    # A stop that reads as met while the head stands still ends every
    # homing move where it starts.  A home is then no home - and the
    # moves between its parts, and those of the homes that a failed
    # measurement asks for, take the head a step further from where it
    # was each time, at the full current of the motors, until something
    # is in the way.  (On a first printer the stall outputs of the
    # drivers read as met until a setting of them was made, a second
    # after the start of klippy; a home that was asked for in that
    # second, and kept the setting from being made, put the head into
    # the docks.)
    def _check_stops(self):
        if not self.check_stops:
            return
        print_time = self.toolhead.get_last_move_time()
        for rail in self.rails:
            for mcu_endstop, name in rail.get_endstops():
                if mcu_endstop.query_endstop(print_time):
                    raise self.printer.command_error(
                        "%s: the %s stop reads as triggered although the head"
                        " isn't moving, so homing would end where it starts."
                        " Nothing was moved. If Klipper has just started, wait"
                        " a moment and try again. Otherwise the stall output"
                        " of a driver may not be set up or connected: check it"
                        " with QUERY_ENDSTOPS."
                        % (self.name, name))
    # What a home that was asked to start safely lacks for that, or None.
    # (With "feel" the motors feel the way, which takes nothing else.)
    def _check_safe_start(self, feel):
        if feel:
            return None
        if self.printer.lookup_object('load_cell_touch', None) is None:
            return ("there's no [load_cell_touch], which homing needs for its"
                    " first step to the side (with safe_start_feel: True or"
                    " FEEL=1, the motors feel the way instead)")
        if not self.safe_start_touch:
            return ("safe_start_touch is 0, which leaves out the first step to"
                    " the side")
        return None
    def _home_coarse(self, safe_start=False, feel=False):
        toolhead = self.toolhead
        if safe_start:
            # (a protection that was asked for is not left out without a
            # word: the home would go straight back, and from in front of
            # the waste bin into its wall)
            problem = self._check_safe_start(feel)
            if problem is not None:
                raise self.printer.command_error(
                    "%s: can't home with a safe start: %s. Nothing was moved."
                    " To home without it, run COREXY_HOME SAFE_START=0."
                    % (self.name, problem))
        self._check_stops()
        self.refined = self.unstable = False
        self.grid = None
        stepper_enable = self.printer.lookup_object('stepper_enable')
        stepper_enable.set_motors_enable(
            [s.get_name() for s in self.steppers], True)
        if safe_start or feel:
            self._safe_start(feel)
        phoming = self.printer.lookup_object('homing')
        dists = [self.origin_offset]
        if self.retract_dist:
            dists.insert(0, self.retract_dist)
        first, second = (1, 0) if self.home_y_first else (0, 1)
        if self.home_first_again:
            passes = [(first, dists[-1:]), (second, dists), (first, dists)]
        else:
            passes = [(first, dists), (second, dists)]
        for axis, axis_dists in passes:
            for dist in axis_dists:
                toolhead.dwell(self.settle_time)
                phoming.cmd_G28(self.gcode.create_gcode_command(
                    "G28", "G28", {"XY"[axis]: "0"}))
                pos = [None, None]
                pos[axis] = (self.home_pos[axis]
                             - self.home_dir[axis] * dist)
                toolhead.manual_move(pos, self.speed)
    # The motor currents (see _safe_start)
    def _get_currents(self):
        res = []
        for tmc in self.tmcs:
            # (the current helper has no public way to it)
            cmdhelper = getattr(getattr(tmc, 'get_status', None),
                                '__self__', None)
            helper = getattr(cmdhelper, 'current_helper', None)
            if helper is not None:
                res.append((helper, helper.get_current()[0]))
        return res
    def _set_currents(self, currents, current=None):
        # Set (or, with no current given, restore) the motor currents
        self.toolhead.flush_step_generation()
        print_time = self.toolhead.get_last_move_time()
        for helper, orig_current in currents:
            run_current = orig_current
            if current is not None:
                run_current = min(current, helper.get_current()[3])
            helper.set_current(run_current, helper.get_current()[2],
                               print_time)
    # Move along one axis until a motor stalls, or to the end of the
    # move.  Returns whether it stalled, and how far the head got.
    def _feel(self, axis, dist, speed):
        pos = self.toolhead.get_position()
        start = pos[axis]
        pos[axis] += dist
        hmove = homing.HomingMove(self.printer,
                                  self.rails[axis].get_endstops())
        stalled = True
        try:
            hmove.homing_move(pos, speed, probe_pos=True)
        except self.printer.command_error as e:
            if self.printer.is_shutdown() or "No trigger on" not in str(e):
                raise
            stalled = False
        return stalled, self.toolhead.get_position()[axis] - start
    # A home goes to the stop of its first axis from wherever the head
    # is, at the full current of the motors.  That is right from most
    # places and wrong from one, on a Core One with INDX: the waste bin
    # beside the bed has a front wall and, from its front corner, 60mm
    # of a wall towards the bed, as high as a nozzle.  A head with a
    # nozzle that stands in front of the bin runs into the front wall
    # on its way back; one that stands inside the bin has its way back
    # free, and the other wall beside it.  (A head without a nozzle
    # passes over both.)  Klipper can not know where the head is - the
    # motors were off, and somebody may have pushed it anywhere.
    #
    # So a head with a nozzle starts with a step sideways, towards the
    # stop of the second axis, that the load cell ends ([load_cell_touch]:
    # a nozzle that meets something stops the head at a tenth of a
    # kilogram).  It is as long as the lane in front of the bin is
    # wide.  From in front of the bin nothing is met, and the way back
    # is free after it; inside the bin the wall beside the head ends
    # the step at once, and the way back is free as it was.  Anywhere
    # else it is a short step to the side.
    def _touch_step(self, axis, dist, speed):
        touch = self.printer.lookup_object('load_cell_touch', None)
        if touch is None or not dist:
            return None
        if not touch.has_tip():
            # No nozzle in the head: nothing to feel with, and nothing
            # that the bin could meet
            return None
        toolhead = self.toolhead
        start = toolhead.get_position()
        target = start[axis] + self.home_dir[axis] * dist
        # (a touch that can not be made - a load cell that is not
        # calibrated, a sensor with an error - ends the home: a step
        # that is there for safety is not left out without a word)
        try:
            contact = touch.touch("xy"[axis], target, speed=speed,
                                  retreat=False)
        except self.printer.command_error as e:
            if self.printer.is_shutdown():
                raise
            raise self.printer.command_error(
                "%s: the first step of homing failed, so X and Y aren't homed:"
                " %s (COREXY_HOME SAFE_START=0 homes without that step, but"
                " not from in front of the waste bin: the head would run into"
                " the bin's wall.)" % (self.name, str(e)))
        pos = toolhead.get_position()
        moved = abs(pos[axis] - start[axis])
        if contact is not None:
            # Off what was met (the nozzle rests against it), back to
            # where the step began: a nozzle that stood where the home
            # can pass - in the lane of the cleaner, which is all of the
            # bin that it can pass in - stands there again.  (A
            # millimetre off the wall of the bin is not such a place:
            # the part beside the purge position is in the way there.)
            # (along the axis of the step only: the place of the other
            # one is made up, outside of what a move may end at)
            pos[axis] = start[axis]
            toolhead.manual_move(pos, self.safe_start_touch_speed)
        return (contact is not None, moved)
    # For what no nozzle feels and no load cell is there for, the home
    # can also feel its way with the motors ("feel"), at a current that
    # a stall does less harm at than at that of a home:
    #  - towards the stop of the first axis until something stops the
    #    head (the stop, or what is in the way);
    #  - a little back from that;
    #  - sideways, towards the stop of the second axis, by a distance
    #    that takes the head out of a lane with something at its end
    #    (or until that stops it: the second stop, or a wall beside it -
    #    the load cell ends this step too where it can).
    # A stall is a push of some kilograms all the same.  What was felt
    # is not taken for anything: the home that follows finds the stops.
    def _safe_start(self, feel):
        toolhead = self.toolhead
        kin = toolhead.get_kinematics()
        first, second = (1, 0) if self.home_y_first else (0, 1)
        speed = self.safe_start_speed
        if speed is None:
            speed = self.rails[first].get_homing_info().speed
        ranges = [rail.get_range() for rail in self.rails]
        # (the far end of an axis from its stop, and the stop)
        far = [r[0] if d > 0 else r[1]
               for r, d in zip(ranges, self.home_dir)]
        near = [r[1] if d > 0 else r[0]
                for r, d in zip(ranges, self.home_dir)]
        currents = self._get_currents()
        result = {}
        try:
            # Nothing is known about where the head is: a place is made
            # up that leaves room for the moves (as a home does it: the
            # move ends where the axis does, and starts as far outside
            # of it as it takes)
            travel = abs(far[first] - near[first]) + 5.
            pos = toolhead.get_position()
            pos[0], pos[1] = far
            pos[first] = near[first] - self.home_dir[first] * travel
            toolhead.set_position(pos, homing_axes="xy")
            self._set_currents(currents, self.safe_start_current)
            result['touch'] = self._touch_step(
                second, self.safe_start_touch, self.safe_start_touch_speed)
            if feel:
                self._feel_way(first, second, travel, near, speed, result)
            toolhead.dwell(.1)
        finally:
            if not self.printer.is_shutdown():
                self._set_currents(currents)
            # (the place was made up)
            toolhead.flush_step_generation()
            kin.clear_homing_state("xy")
        self.safe_starts += 1
        self.last_safe_start = {
            "XY"[axis].lower(): {'stalled': res[0], 'moved': round(res[1], 3)}
            for axis, res in ((first, result.get('first')),
                              (second, result.get('second')))
            if res is not None}
        if result.get('touch') is not None:
            self.last_safe_start['touch'] = {
                'met': result['touch'][0],
                'moved': round(result['touch'][1], 3)}
        logging.info("%s: safe start: %s", self.name, self.last_safe_start)
    def _feel_way(self, first, second, travel, near, speed, result):
        toolhead = self.toolhead
        stalled, moved = self._feel(
            first, self.home_dir[first] * travel, speed)
        result['first'] = (stalled, abs(moved))
        toolhead.dwell(.1)
        pos = toolhead.get_position()
        pos[first] = near[first]
        toolhead.set_position(pos, homing_axes="xy")
        backoff = min(self.safe_start_backoff, abs(moved))
        if backoff:
            pos[first] -= self.home_dir[first] * backoff
            toolhead.manual_move(pos, speed)
        if not self.safe_start_sidestep:
            return
        res = None
        if result['touch'] is not None:
            res = self._touch_step(second, self.safe_start_sidestep, speed)
        if res is None:
            stalled, moved = self._feel(
                second, self.home_dir[second] * self.safe_start_sidestep,
                speed)
            res = (stalled, abs(moved))
        result['second'] = res
    # To the origin point, with a home that there is
    def _goto_origin(self):
        eventtime = self.printer.get_reactor().monotonic()
        homed = self.toolhead.get_status(eventtime)['homed_axes']
        if 'x' not in homed or 'y' not in homed:
            raise self.printer.command_error("Must home X and Y first")
        self.refined = self.unstable = False
        self.grid = None
        origin = [pos - home_dir * self.origin_offset
                  for pos, home_dir in zip(self.home_pos, self.home_dir)]
        # (a nozzle in the waste bin leaves by the cleaner's way first: the
        # straight line from there is through the wall of the bin)
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            changer._clear_bin(origin[0])
        self.toolhead.manual_move(origin, self.speed)
    # Make a position precise that is only known to max_stop_offset,
    # without a coarse home.  A coarse home loses steps: whole cycles of
    # a motor that the other one pushes back while both stand at a stop
    # (16 of one motor in a home, on a first printer).  The moves to
    # the origin point and the measurements there lose none, so steps
    # that were counted from somewhere else - a dock that the head was
    # put into by hand - still say where that is.  False without a
    # calibration.
    def locate(self, gcmd):
        return self._at_home_limits(self._locate, gcmd)
    def _locate(self, gcmd):
        if self.origin is None:
            return False
        self._goto_origin()
        self._with_retries(gcmd, self._measure_located, 1)
        self.refined = True
        return True
    def _measure_located(self, origin):
        return self._measure_home(origin, search=True)
    # A home has limits of its own: a stall is felt at the acceleration
    # that the stops were found with, and a print may have left any.  Nor
    # is one felt below a speed (coolstep_threshold): a velocity limit
    # under that of the configuration had the motors run on at the stops.
    def _at_home_limits(self, func, gcmd):
        toolhead = self.toolhead
        velocity, accel = toolhead.get_max_velocity()
        home_accel = accel
        if self.accel is not None:
            home_accel = min(accel, self.accel)
        toolhead.set_max_velocities(max(velocity, self.config_velocity),
                                    home_accel, None, None)
        try:
            return func(gcmd)
        finally:
            toolhead.set_max_velocities(velocity, accel, None, None)
    def _with_retries(self, gcmd, func, retries=None):
        error = None
        rehome = retries is None
        if rehome:
            retries = self.retries
        for attempt in range(retries):
            if attempt:
                self._home_coarse()
            try:
                return self._run_measurements(func)
            except RefineError as e:
                error = str(e)
                self.failures += 1
                logging.info("%s: attempt %d failed: %s (%s)", self.name,
                             attempt + 1, error, "; ".join(self.probe_log))
        hint = ""
        if "than expected" in error and self.origin is not None:
            # (the stops are not where the calibration had them)
            hint = (" If this keeps happening, calibrate again"
                    " (COREXY_HOME_CALIBRATE).")
        raise gcmd.error("Precise homing failed: %s. X and Y are %s.%s"
                         % (error, "homed coarsely" if rehome
                            else "as they were", hint))

    # A home that is close to the middle between two grid points may have
    # been taken for the wrong one of them, which is a cycle off: it is
    # made again.  (On a first printer that was one home of 102, and the
    # four after it were not.)  If it stays that way the last one counts.
    def _home_unstable_again(self, gcmd):
        for i in range(self.unstable_retries):
            if not self.unstable:
                return
            gcmd.respond_info(
                "The head landed almost halfway between two grid points."
                " Homing again (%d of %d)" % (i + 1, self.unstable_retries))
            self._home_coarse()
            self._with_retries(gcmd, self._measure_home)

    # Each command checks this first: they turn the motors on and move
    # without the G28 of the configuration, which checks it too (#295)
    def _check_not_by_hand(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            changer.check_not_by_hand()
    cmd_COREXY_HOME_help = "Home X and Y, to the microstep"
    def cmd_COREXY_HOME(self, gcmd):
        self._check_not_by_hand()
        self._at_home_limits(self._home, gcmd)
    def _home(self, gcmd):
        refine = gcmd.get_int('REFINE', 1, minval=0, maxval=1)
        coarse = gcmd.get_int('COARSE', 1, minval=0, maxval=1)
        if gcmd.get_int('SEARCH', 0, minval=0, maxval=1):
            if coarse or not refine:
                raise gcmd.error("SEARCH=1 works only with COARSE=0")
            if not self._locate(gcmd):
                raise gcmd.error("Precise homing isn't calibrated. Run"
                                 " COREXY_HOME_CALIBRATE first")
            return
        if coarse:
            safe_start = gcmd.get_int('SAFE_START', self.safe_start,
                                      minval=0, maxval=1)
            feel = gcmd.get_int('FEEL', safe_start and self.safe_start_feel,
                                minval=0, maxval=1)
            self._home_coarse(safe_start=safe_start, feel=feel)
            self.homes += 1
        if not refine:
            return
        if self.origin is None:
            if not coarse:
                raise gcmd.error("Precise homing isn't calibrated. Run"
                                 " COREXY_HOME_CALIBRATE first")
            gcmd.respond_info(
                "X and Y are homed coarsely, because precise homing isn't"
                " calibrated (COREXY_HOME_CALIBRATE)")
            return
        if not coarse:
            # The home that there is gets precise (or stays as it is)
            self._goto_origin()
        self._with_retries(gcmd, self._measure_home,
                           None if coarse else 1)
        if coarse:
            self._home_unstable_again(gcmd)
        self.refined = True
        if self.unstable:
            gcmd.respond_info(
                "The head landed almost halfway between two grid points. If"
                " this keeps happening, calibrate again"
                " (COREXY_HOME_CALIBRATE).")
    cmd_COREXY_HOME_CALIBRATE_help = "Calibrate precise homing"
    def cmd_COREXY_HOME_CALIBRATE(self, gcmd):
        self._check_not_by_hand()
        self._at_home_limits(self._calibrate, gcmd)
    def _calibrate(self, gcmd):
        homes = gcmd.get_int('HOMES', self.calibration_homes, minval=1)
        self._home_coarse(safe_start=self.safe_start,
                          feel=self.safe_start and self.safe_start_feel)
        prev_origin = self.origin
        result = {}
        def calibrate(origin):
            self.origin = prev_origin
            result['passes'] = self._measure_origin(origin)
            return self._measure_home(origin)
        try:
            self._with_retries(gcmd, calibrate)
            # A coarse home does not land in one place: the home of one
            # axis moves the other, by a millimeter on a first printer.
            # A calibration that took its own home for all of them had
            # the later ones at the edge of max_error whenever that home
            # was one of the far ones.  So it homes some more times,
            # looks where each of them landed, and counts from the grid
            # point that most are around (the same grid: no position
            # changes).
            landings = [tuple(self.grid)]
            for i in range(1, homes):
                self._home_coarse()
                self._with_retries(gcmd, self._measure_located)
                landings.append(tuple(self.grid))
            centre, spread = landing_centre(landings)
            self.origin = [o + c for o, c in zip(self.origin, centre)]
            self.grid = [g - c for g, c in zip(landings[-1], centre)]
        except self.printer.command_error:
            self.origin = prev_origin
            raise
        logging.info("%s: the homes of the calibration landed at %s, the"
                     " origin point is at %s of them", self.name, landings,
                     centre)
        self.refined = True
        self.homes += homes
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.name, 'calibrated_origin',
                       "%.4f, %.4f" % tuple(self.origin))
        names = ["XY"[self.plus_axis], "XY"[1 - self.plus_axis]]
        dists = [.5 * steps * self.step_dist
                 for steps in self._calibrated_stops()]
        gcmd.respond_info(
            "Precise homing is calibrated (%d passes): the origin point is at"
            " %.3f, %.3f cycles. One motor finds the %s stop %.2fmm and the %s"
            " stop %.2fmm from it (two motors: %.2fmm). Run SAVE_CONFIG to"
            " keep this."
            % (result['passes'], self.origin[0], self.origin[1],
               names[0], dists[0], names[1], dists[1], self.origin_offset))
        if homes < 2:
            return
        # (as far as a home may be off: max_error is in these terms)
        spread = [.5 * cycles * self.cycle * self.step_dist
                  for cycles in spread]
        msg = ("The %d homes of the calibration landed within %.2fmm of the"
               " origin point at the %s stop and within %.2fmm at the %s stop."
               " A home may land up to %.2fmm from it (max_error)."
               % (homes, spread[0], names[0], spread[1], names[1],
                  self.max_error))
        if max(spread) > CALIBRATION_MAX_SPREAD * self.max_error:
            msg += (" That's close to the limit, so homing will fail now and"
                    " then with 'a stop is further than expected'. Set"
                    " max_error to %.1f or more."
                    % (math.ceil(3. * max(spread)) / 2.,))
        gcmd.respond_info(msg)
    cmd_COREXY_HOME_MEASURE_help = "Measure the distances to the stops"
    def cmd_COREXY_HOME_MEASURE(self, gcmd):
        self._check_not_by_hand()
        self._at_home_limits(self._measure, gcmd)
    def _measure(self, gcmd):
        samples = gcmd.get_int('SAMPLES', 5, minval=1, maxval=100)
        if gcmd.get_int('HOME', 1, minval=0, maxval=1):
            self._home_coarse(safe_start=self.safe_start,
                              feel=self.safe_start and self.safe_start_feel)
        names = ["XY"[self.plus_axis], "XY"[1 - self.plus_axis]]
        def measure(origin):
            # The stops are where the calibration found them, or have
            # yet to be found
            stops, eps = self._expected_stops(), self.home_eps
            if self.origin is None:
                eps = self.search_eps
            expected, lowest, accel_steps = self._get_expected(
                (0, 0), stops, eps)
            rows = []
            for i in range(samples):
                row = []
                for sign, exp_steps in zip((1, -1), expected):
                    travel = sign * int(math.ceil(exp_steps + eps
                                                  + accel_steps))
                    steps = self._measure_axis_distance(origin, travel)
                    row.append(None if steps is None else steps * sign)
                rows.append(row)
                gcmd.respond_info("%d: %s" % (i + 1, ", ".join(
                    ["%s after %s steps" % (name, steps)
                     for name, steps in zip(names, row)])))
            good = [row for row in rows if None not in row]
            if not good:
                return None
            msg = ["Expected %s after %.0f and %s after %.0f steps (a cycle"
                   " is %d steps)." % (names[0], expected[0], names[1],
                                       expected[1], self.cycle)]
            if self.origin is None:
                msg.append("There's no calibration yet, so these are the"
                           " distances at which two motors find the stops.")
            mean = [sum(values) / float(len(good)) for values in zip(*good)]
            for name, values, avg in zip(names, zip(*good), mean):
                msg.append("%s: %d to %d steps (%.2f cycles apart), %.2fmm"
                           % (name, min(values), max(values),
                              (max(values) - min(values))
                              / float(self.cycle),
                              .5 * avg * self.step_dist))
            msg.append("The point is at %.3f, %.3f cycles"
                       % (.5 * (mean[0] + mean[1]) / self.cycle,
                          .5 * (mean[0] - mean[1]) / self.cycle))
            gcmd.respond_info("\n".join(msg))
            return None
        self._run_measurements(measure)
    def get_status(self, eventtime):
        return {'calibrated': self.origin is not None,
                'origin': None if self.origin is None else list(self.origin),
                'refined': self.refined, 'unstable': self.unstable,
                'grid': self.grid, 'homes': self.homes,
                'failures': self.failures, 'safe_starts': self.safe_starts,
                'last_safe_start': self.last_safe_start}

def load_config(config):
    return CoreXYHomeRefine(config)
