#!/usr/bin/env python3
# Tests of the math of the pressure advance calibration
# (klippy/extras/pa_estimator.py).  They are the unit tests of the
# firmware code that it is a port of, ported test case by test case
# (pressure_advance_estimator_tests.cpp of hyiger/Prusa-Firmware-Buddy).
# Times are seconds here, where the firmware counts microseconds, and
# an error is an exception with a reason.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import itertools, math, os, random, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import pa_estimator as pa

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def within_abs(value, target, margin):
    return abs(value - target) <= margin

def within_rel(value, target, epsilon):
    return abs(value - target) <= epsilon * max(abs(value), abs(target))

# What func returns, where the test needs it to have a result
def must(func, what):
    try:
        return func()
    except pa.EstimatorError as e:
        check(False, "%s: no result (%s)" % (what, e.reason))

# Why func has no result, None if it has one
def error_of(func):
    try:
        func()
    except pa.EstimatorError as e:
        return e.reason
    return None

# An extruder that pushes against a nozzle whose pressure follows it as
# a first order low pass.  A pressure advance equal to the time
# constant makes the force follow the commanded flow exactly.
class Simulation:
    time_constant = 0.045
    # (g per mm/s) Negative if the load cell is mounted the other way
    force_per_feedrate = 80.
    # How much of the force follows the extruder at once instead of the
    # pressure in the nozzle, the way friction along the filament path
    # would
    direct_force_ratio = 0.
    force_offset = -350.
    force_noise = 2.
    # How old the force in a sample is by the time of its timestamp (s)
    sensor_delay = 0.
    sample_rate = 366.
    # Samples from the first to the second of these times get lost (s
    # since the start of the simulation)
    lost_samples = (0., 0.)
    e_acceleration = 120.
    smooth_time = 0.04
    steps_per_mm = 550.
    e_start = 123.4
    # The time of the first sample (s)
    start_time = 1.
    # The extruder goes this many times faster than the pattern says
    feedrate_factor = 1.
    # How much of the slower of the two feedrates the extruder keeps at
    # the junction of two legs
    junction_feedrate_factor = 1.
    cycles = 4
    slow_feedrate = 0.5
    fast_feedrate = 2.
    noise_seed = 1
    min_force_step = 20.
    dt = 0.0001
    rest_time = 0.3
    def __init__(self, **params):
        for name, value in params.items():
            if not hasattr(Simulation, name):
                raise TypeError("no parameter %s" % (name,))
            setattr(self, name, value)
    def pattern(self):
        return pa.plan_pattern(self.slow_feedrate, self.fast_feedrate,
                               self.e_acceleration, self.smooth_time,
                               self.cycles)
    def analyzer(self, pressure_advance, force_delay=0., curve=None):
        return pa.StepResponseAnalyzer(
            self.pattern(), self.e_start, pressure_advance,
            self.min_force_step, force_delay=force_delay, curve=curve)
    # The commanded feedrate of the extruder over time, the way a
    # planner executes the pattern: the junctions are taken at the
    # slower of the two feedrates at most, the rest is accelerated
    # within the legs
    def commanded_feedrate(self):
        dt = self.dt
        pattern = self.pattern()
        factor = self.feedrate_factor
        junction_factor = self.junction_feedrate_factor
        acceleration = self.e_acceleration
        rest = [0.] * int(self.rest_time / dt)
        result = list(rest)
        leg_count = pattern.leg_count()
        for leg in range(leg_count):
            cruise = pattern.leg_feedrate(leg) * factor
            entry = exit = 0.
            if leg:
                entry = junction_factor * min(
                    cruise, pattern.leg_feedrate(leg - 1) * factor)
            if leg + 1 != leg_count:
                exit = junction_factor * min(
                    cruise, pattern.leg_feedrate(leg + 1) * factor)
            length = pattern.leg_length(leg)
            braking_distance = ((cruise * cruise - exit * exit)
                                / (2. * acceleration))
            feedrate = entry
            done = 0.
            while done < length:
                if length - done <= braking_distance:
                    feedrate = max(feedrate - acceleration * dt,
                                   max(exit, 0.01))
                else:
                    feedrate = min(feedrate + acceleration * dt, cruise)
                result.append(feedrate)
                done += feedrate * dt
        return result + rest
    # The position of the extruder motor: the commanded one with the
    # lead of pressure advance, smoothed the way the firmware does it
    def motor_position(self, feedrate, pressure_advance):
        dt = self.dt
        advanced = []
        position = 0.
        for value in feedrate:
            advanced.append(position + pressure_advance * value)
            position += value * dt
        if pressure_advance <= 0.:
            return advanced
        # A triangle of weights over the smooth time, with the ends of
        # the motion repeated beyond them.  The firmware's test sums
        # the window up for every point; a running sum of a running sum
        # has the same weights and takes far less time.
        half_window = int(self.smooth_time / 2 / dt)
        width = half_window + 1
        values = ([advanced[0]] * half_window + advanced
                  + [advanced[-1]] * half_window)
        for run in range(2):
            sums = [0.] + list(itertools.accumulate(values))
            values = [sums[i + width] - sums[i]
                      for i in range(len(values) - half_window)]
        return [value / (width * width) for value in values]
    # The samples of a pattern: (time, force, motor position)
    def samples(self, pressure_advance):
        dt = self.dt
        motor = self.motor_position(self.commanded_feedrate(),
                                    pressure_advance)
        force = [0.] * len(motor)
        pressure = 0.
        pressure_gain = 1. - math.exp(-dt / self.time_constant)
        direct = self.direct_force_ratio
        for i in range(1, len(motor)):
            motor_feedrate = (motor[i] - motor[i - 1]) / dt
            pressure += (motor_feedrate - pressure) * pressure_gain
            force[i] = self.force_offset + self.force_per_feedrate * (
                direct * motor_feedrate + (1. - direct) * pressure)
        # (the firmware's test has a mt19937 with a normal distribution:
        # the noise is as strong here, but not the same numbers)
        noise = random.Random(self.noise_seed + int(pressure_advance * 1e6))
        steps_per_mm = self.steps_per_mm
        lost_from, lost_to = self.lost_samples
        result = []
        time = 0.
        while 1:
            index = int(time / dt)
            if index >= len(motor):
                break
            if not lost_from <= time < lost_to:
                force_index = int(max(time - self.sensor_delay, 0.) / dt)
                result.append((
                    self.start_time + time,
                    force[force_index]
                    + self.force_noise * noise.gauss(0., 1.),
                    self.e_start + (math.floor(motor[index] * steps_per_mm)
                                    / steps_per_mm)))
            time += 1. / self.sample_rate
        return result
    # The step response of a pattern; raises pa.EstimatorError
    def measure(self, pressure_advance, force_delay=0., curve=None):
        analyzer = self.analyzer(pressure_advance, force_delay, curve)
        for time, force, e_position in self.samples(pressure_advance):
            analyzer.process(time, force, e_position)
        return analyzer.result()
    # The result of a whole search; raises pa.EstimatorError
    def calibrate(self, what, **search_params):
        search = pa.PressureAdvanceSearch(**search_params)
        while 1:
            pressure_advance = search.next()
            if pressure_advance is None:
                break
            response = must(
                lambda: self.measure(pressure_advance),
                "%s: step response with %.6f" % (what, pressure_advance))
            search.add(pressure_advance, response.lag)
        return search.result()


######################################################################
# The pattern
######################################################################

def test_plan_pattern():
    for acceleration, fast_feedrate in itertools.product(
            (50., 120., 5000.), (1., 3., 8.)):
        what = "acceleration %g, fast feedrate %g" % (acceleration,
                                                      fast_feedrate)
        pattern = pa.plan_pattern(fast_feedrate / 4., fast_feedrate,
                                  acceleration, 0.04, 3)
        check(pattern.leg_count() == 7, "%s: leg count" % (what,))
        check(pattern.lead_in_length >= pattern.slow_length,
              "%s: the lead-in is as long as a slow leg" % (what,))
        check(within_rel(pattern.total_length(), pattern.lead_in_length
                         + 3 * (pattern.slow_length + pattern.fast_length),
                         1e-5), "%s: total length" % (what,))
        for leg in range(pattern.leg_count()):
            what_leg = "%s, leg %d" % (what, leg)
            plateau = pattern.leg_plateau(leg)
            feedrate = pattern.leg_feedrate(leg)
            braking_distance = feedrate * feedrate / (2. * acceleration)
            # The plateau ends before the extruder has to start
            # braking, with the smoothing of pressure advance out of
            # the way
            check(plateau.end >= braking_distance + feedrate * 0.02,
                  "%s: the plateau ends before the braking" % (what_leg,))
            # ... takes long enough to get a decent number of samples
            check((plateau.begin - plateau.end) / feedrate >= 0.05,
                  "%s: the plateau is long enough" % (what_leg,))
            # ... and begins long after the extruder has got up to speed
            check((pattern.leg_length(leg) - plateau.begin
                   - braking_distance) / feedrate >= 0.15,
                  "%s: the plateau begins late enough" % (what_leg,))

def test_plan_cycles():
    def plan_cycles(fast_feedrate, length, min_cycles, max_cycles):
        return pa.plan_cycles(fast_feedrate / 10., fast_feedrate, 120.,
                              0.04, length, min_cycles, max_cycles)
    def total_length(fast_feedrate, cycles):
        return pa.plan_pattern(fast_feedrate / 10., fast_feedrate, 120.,
                               0.04, cycles).total_length()
    # As many as fit in the filament that a step may take
    for fast_feedrate, length in itertools.product((2., 3.5, 5.),
                                                   (6., 9., 14.)):
        what = "fast feedrate %g, length %g" % (fast_feedrate, length)
        cycles = plan_cycles(fast_feedrate, length, 1, 100)
        check(cycles >= 1, "%s: at least a cycle" % (what,))
        check(total_length(fast_feedrate, cycles) <= length,
              "%s: %d cycles fit" % (what, cycles))
        check(total_length(fast_feedrate, cycles + 1) > length,
              "%s: %d cycles do not fit" % (what, cycles + 1))
    # Fewer the faster the flow
    check(plan_cycles(2., 8., 1, 100) > plan_cycles(4., 8., 1, 100)
          and plan_cycles(4., 8., 1, 100) > plan_cycles(8., 8., 1, 100),
          "fewer cycles the faster the flow")
    # Kept within the limits
    check(plan_cycles(8., 8., 4, 8) == 4, "the least number of cycles")
    check(plan_cycles(1., 8., 4, 8) == 8, "the largest number of cycles")
    # Not even the lead-in fits
    check(plan_cycles(8., 0.1, 4, 8) == 4, "no room for the lead-in")


######################################################################
# The step response of one pattern
######################################################################

def test_analyzer_lag():
    # More or less pressure advance than the nozzle needs
    for time_constant, factor in itertools.product((0.02, 0.045, 0.07),
                                                   (0., 0.5, 1., 1.5)):
        simulation = Simulation(force_noise=0., time_constant=time_constant)
        pressure_advance = time_constant * factor
        what = "time constant %g, pressure advance %g" % (time_constant,
                                                          pressure_advance)
        response = must(lambda: simulation.measure(pressure_advance), what)
        check(response.transitions == 2 * simulation.cycles,
              "%s: %d transitions" % (what, response.transitions))
        # The lag is what the pressure advance does not make up for.
        # The part of the response that has not settled by the time the
        # plateau is measured is missing, both from it and from the
        # force step.
        expected_lag = time_constant - pressure_advance
        unsettled = abs(expected_lag) / time_constant
        check(within_abs(response.lag, expected_lag,
                         0.002 + abs(expected_lag) * 0.15),
              "%s: lag %.6f, expected %.6f" % (what, response.lag,
                                               expected_lag))
        expected_step = simulation.force_per_feedrate * (
            simulation.fast_feedrate - simulation.slow_feedrate)
        check(within_rel(response.force_step, expected_step,
                         0.02 + 0.1 * unsettled),
              "%s: force step %.3f, expected %.3f"
              % (what, response.force_step, expected_step))
        check(response.lag_deviation < 0.002,
              "%s: lag deviation %.6f" % (what, response.lag_deviation))

def test_analyzer_force_polarity():
    simulation = Simulation(force_per_feedrate=-80.)
    response = must(lambda: simulation.measure(0.), "force polarity")
    check(response.force_step < 0.,
          "force polarity: force step %.3f" % (response.force_step,))
    check(within_abs(response.lag, simulation.time_constant, 0.006),
          "force polarity: lag %.6f" % (response.lag,))

def test_analyzer_sensor_delay():
    simulation = Simulation(force_noise=0.)
    reference = must(lambda: simulation.measure(0.02), "no sensor delay")
    simulation.sensor_delay = 0.006
    delayed = must(lambda: simulation.measure(0.02), "sensor delay")
    check(within_abs(delayed.lag - reference.lag, 0.006, 0.0005),
          "a sensor delay adds to the lag: %.6f, %.6f"
          % (delayed.lag, reference.lag))
    compensated = must(lambda: simulation.measure(0.02, force_delay=0.006),
                       "sensor delay with force_delay")
    check(within_abs(compensated.lag, reference.lag, 0.0005),
          "force_delay makes up for it: %.6f, %.6f"
          % (compensated.lag, reference.lag))

# The firmware's test has the timestamps overflow (a 32 bit count of
# microseconds wraps after 4295 s) in the middle of the pattern.  Times
# do not overflow here, so this is that test with the same times and
# nothing that wraps: a large time makes no difference.
def test_analyzer_time_offset():
    simulation = Simulation()
    reference = must(lambda: simulation.measure(0.03), "time offset")
    simulation.start_time = 4294.
    response = must(lambda: simulation.measure(0.03), "time offset")
    check(response.transitions == reference.transitions,
          "time offset: %d transitions, %d without"
          % (response.transitions, reference.transitions))
    check(within_abs(response.lag, reference.lag, 0.0005),
          "time offset: lag %.6f, %.6f without"
          % (response.lag, reference.lag))

def test_analyzer_lost_samples():
    pattern_start = Simulation.rest_time
    pattern_duration = Simulation().pattern().duration()
    # A short outage only costs the flow changes that it hits
    middle = pattern_start + pattern_duration / 2.
    simulation = Simulation(lost_samples=(middle, middle + 0.3))
    response = must(lambda: simulation.measure(0.02), "a short outage")
    check(response.transitions < 2 * simulation.cycles,
          "a short outage: %d transitions" % (response.transitions,))
    check(within_abs(response.lag, simulation.time_constant - 0.02, 0.006),
          "a short outage: lag %.6f" % (response.lag,))
    # No result if most of the pattern is missing
    simulation = Simulation(
        lost_samples=(pattern_start + 0.2 * pattern_duration,
                      pattern_start + 0.9 * pattern_duration))
    reason = error_of(lambda: simulation.measure(0.02))
    check(reason == pa.MISSING_SAMPLES,
          "most of the pattern is missing: %s" % (reason,))

def test_analyzer_errors():
    # The extruder does not move
    simulation = Simulation()
    analyzer = simulation.analyzer(0.)
    for i in range(1000):
        analyzer.process(i * 0.002732, -350., simulation.e_start)
    check(not analyzer.is_finished(), "no motion: not finished")
    reason = error_of(analyzer.result)
    check(reason == pa.INCOMPLETE, "no motion: %s" % (reason,))
    # The extruder moves at a different feedrate
    simulation = Simulation(feedrate_factor=0.5)
    reason = error_of(lambda: simulation.measure(0.))
    check(reason == pa.UNEXPECTED_MOTION,
          "a different feedrate: %s" % (reason,))
    # The force barely changes with the flow
    simulation = Simulation(force_per_feedrate=5.)
    reason = error_of(lambda: simulation.measure(0.))
    check(reason == pa.WEAK_SIGNAL, "a weak force: %s" % (reason,))
    # The force has nothing to do with the flow
    simulation = Simulation(force_per_feedrate=0., force_noise=40.)
    reason = error_of(lambda: simulation.measure(0.))
    check(reason == pa.WEAK_SIGNAL, "nothing but noise: %s" % (reason,))
    # Samples that cannot be used are skipped
    simulation = Simulation()
    reference = must(lambda: simulation.measure(0.), "skipped samples")
    analyzer = simulation.analyzer(0.)
    for time, force, e_position in simulation.samples(0.):
        analyzer.process(time, force, e_position)
        # The same sample again, and one with the position unknown
        analyzer.process(time, force, e_position)
        analyzer.process(time + 0.0001, 1e6, float('nan'))
    response = must(analyzer.result, "skipped samples")
    check(response.lag == reference.lag,
          "skipped samples: lag %r, %r without"
          % (response.lag, reference.lag))

def test_analyzer_directions():
    simulation = Simulation()
    response = must(lambda: simulation.measure(0.02), "directions")
    check(within_abs(response.lag,
                     (response.rising_lag + response.falling_lag) / 2.,
                     1e-6), "the lag is the mean of the two directions")
    check(within_abs(response.rising_lag, response.lag, 0.004),
          "rising lag %.6f, lag %.6f" % (response.rising_lag, response.lag))
    expected_force = (simulation.force_offset + simulation.force_per_feedrate
                      * simulation.slow_feedrate)
    check(within_abs(response.slow_force, expected_force, 2.),
          "slow force %.3f, expected %.3f" % (response.slow_force,
                                              expected_force))


######################################################################
# The course of the force around the flow changes
######################################################################

DIRECTIONS = ((pa.RISING, "rising"), (pa.FALLING, "falling"))

def test_response_curve():
    size = pa.ResponseCurve.size
    # The middle of a point of the curve, from the commanded flow change
    def time_at(index):
        return (pa.ResponseCurve.begin
                + (index + .5) * pa.ResponseCurve.resolution)
    def is_empty(curve):
        return not [1 for direction, name in DIRECTIONS
                    for i in range(size)
                    if curve.at(direction, i) is not None]
    # Empty before anything is measured
    check(is_empty(pa.ResponseCurve()), "a new curve is empty")
    # Follows the force without pressure advance.  The part of the
    # force that follows the extruder at once shows as a jump at the
    # flow change.
    for direct, (direction, name) in itertools.product((0., 0.35),
                                                       DIRECTIONS):
        what = "direct force ratio %g, %s" % (direct, name)
        simulation = Simulation(force_noise=0., direct_force_ratio=direct)
        curve = pa.ResponseCurve()
        must(lambda: simulation.measure(0., curve=curve), what)
        points_checked = 0
        for i in range(size):
            time = time_at(i)
            value = curve.at(direction, i)
            what_point = "%s: %.3f s" % (what, time)
            # The curve ends where the plateau that the force settles
            # in does
            if time < 0.25:
                check(value is not None, "%s: no point" % (what_point,))
            if value is None:
                continue
            if time < -0.015:
                check(within_abs(value, 0., 0.03),
                      "%s: %.4f before the flow change" % (what_point,
                                                           value))
            elif time > 0.015:
                pressure = 1. - math.exp(-time / simulation.time_constant)
                expected = direct + (1. - direct) * pressure
                check(within_abs(value, expected, 0.05),
                      "%s: %.4f, expected %.4f" % (what_point, value,
                                                   expected))
                points_checked += 1
        check(points_checked >= 20,
              "%s: %d points checked" % (what, points_checked))
    # A step with the pressure advance that makes up for the delay
    for direction, name in DIRECTIONS:
        simulation = Simulation(force_noise=0.)
        curve = pa.ResponseCurve()
        must(lambda: simulation.measure(simulation.time_constant,
                                        curve=curve), "a step")
        for i in range(size):
            time = time_at(i)
            value = curve.at(direction, i)
            what_point = "a step, %s: %.3f s" % (name, time)
            if value is None:
                continue
            if time < -0.035:
                check(within_abs(value, 0., 0.03),
                      "%s: %.4f before the step" % (what_point, value))
            elif time > 0.035:
                check(within_abs(value, 1., 0.03),
                      "%s: %.4f after the step" % (what_point, value))
    # Each direction has its own curve
    simulation = Simulation(force_noise=0.)
    curve = pa.ResponseCurve()
    analyzer = simulation.analyzer(0., curve=curve)
    # Up to the middle of the first slow leg after a fast one: by then
    # the force has settled after the first flow change to the fast
    # feedrate, but not yet after the one back
    pattern = simulation.pattern()
    duration = Simulation.rest_time + (
        pattern.lead_in_length / pattern.slow_feedrate
        + pattern.fast_length / pattern.fast_feedrate
        + pattern.slow_length / pattern.slow_feedrate / 2.)
    for time, force, e_position in simulation.samples(0.):
        if time - simulation.start_time > duration:
            break
        analyzer.process(time, force, e_position)
    check(curve.at(pa.RISING, 10) is not None,
          "the rising curve after one flow change")
    check(curve.at(pa.FALLING, 10) is None,
          "no falling curve after one flow change")
    # clear() forgets the curves
    simulation = Simulation(force_noise=0.)
    curve = pa.ResponseCurve()
    must(lambda: simulation.measure(0., curve=curve), "clear")
    check(curve.at(pa.RISING, 10) is not None, "a curve before clear()")
    curve.clear()
    check(is_empty(curve), "no curve after clear()")

def test_waveform_error():
    # A sample every 2 ms, none of them on the border of two points of
    # the curve
    def add_samples(curve, from_ms, to_ms, force_at):
        for time_ms in range(from_ms + 1, to_ms, 2):
            curve.add_sample(time_ms * .001, force_at(time_ms))
    force = 800.
    def step(time_ms):
        return 0. if time_ms < 100 else force
    # The least around the pressure advance that makes up for the delay
    simulation = Simulation(force_noise=0.)
    def error_with(pressure_advance):
        what = "waveform error with %g" % (pressure_advance,)
        curve = pa.ResponseCurve()
        must(lambda: simulation.measure(pressure_advance, curve=curve), what)
        error = curve.waveform_error()
        check(error is not None, "%s: none" % (what,))
        return error
    without = error_with(0.)
    half = error_with(simulation.time_constant / 2.)
    right = error_with(simulation.time_constant)
    twice = error_with(simulation.time_constant * 2.)
    what = ("waveform errors: %.4f without, %.4f half, %.4f right,"
            " %.4f twice" % (without, half, right, twice))
    check(without > 0.4, what)
    check(half < without, what)
    check(right < half, what)
    check(right < 0.1, what)
    check(twice > right, what)
    # Of the direction that is further from settled
    time_constant_ms = 50.
    curve = pa.ResponseCurve()
    # Up at once
    add_samples(curve, 0, 300, step)
    curve.add_flow_change(pa.RISING, 0.1, 0., force)
    # Down with a delay
    def falling_force(time_ms):
        if time_ms < 600:
            return force
        return force * math.exp(-(time_ms - 600.) / time_constant_ms)
    add_samples(curve, 400, 800, falling_force)
    curve.add_flow_change(pa.FALLING, 0.6, force, -force)
    squares = 0.
    for point_ms in range(610, 650, 10):
        distance = 0.
        for time_ms in range(point_ms + 1, point_ms + 10, 2):
            distance += falling_force(time_ms) / force / 5.
        squares += distance * distance
    error = curve.waveform_error()
    check(error is not None, "the slower direction: no waveform error")
    check(within_abs(error, math.sqrt(squares / 4.), 0.001),
          "the slower direction: waveform error %.5f, expected %.5f"
          % (error, math.sqrt(squares / 4.)))
    check(error > 0.5, "the slower direction: waveform error %.5f"
          % (error,))
    # Nothing while a direction is missing
    curve = pa.ResponseCurve()
    check(curve.waveform_error() is None, "a waveform error of no curve")
    add_samples(curve, 0, 300, step)
    curve.add_flow_change(pa.RISING, 0.1, 0., force)
    check(curve.waveform_error() is None,
          "a waveform error of one direction")
    # Nothing with a point of the span missing
    curve = pa.ResponseCurve()
    # No sample between 20 and 30 ms after the flow change
    add_samples(curve, 0, 120, step)
    add_samples(curve, 130, 300, step)
    curve.add_flow_change(pa.RISING, 0.1, 0., force)
    curve.add_flow_change(pa.FALLING, 0.1, 0., force)
    check(curve.waveform_error() is None,
          "a waveform error with a point missing")


######################################################################
# The search for the pressure advance without a lag
######################################################################

def test_search_fit():
    search = pa.PressureAdvanceSearch()
    check(search.fit() is None, "a line through no point")
    search.add(0., 0.05)
    check(search.fit() is None, "a line through one point")
    search.add(0.05, 0.)
    search.add(0.025, 0.025)
    line = search.fit()
    check(line is not None, "no line through three points")
    check(within_abs(line.slope, -1., 1e-3), "slope %.6f" % (line.slope,))
    check(within_abs(line.lag_at_zero, 0.05, 1e-4),
          "lag at zero %.6f" % (line.lag_at_zero,))
    check(line.residual < 1e-4, "residual %.6f" % (line.residual,))
    check(line.is_slope_plausible(), "the slope is plausible")

def test_search():
    for time_constant, fast_feedrate, noise_seed in itertools.product(
            (0.012, 0.03, 0.045, 0.07, 0.11, 0.16), (1.4, 2., 3.5),
            (1, 2, 3)):
        what = ("time constant %g, fast feedrate %g, noise seed %d"
                % (time_constant, fast_feedrate, noise_seed))
        simulation = Simulation(
            time_constant=time_constant, fast_feedrate=fast_feedrate,
            slow_feedrate=fast_feedrate / 4., noise_seed=noise_seed)
        result = must(lambda: simulation.calibrate(what), what)
        check(within_abs(result, time_constant,
                         0.002 + 0.03 * time_constant),
              "%s: result %.6f" % (what, result))

def test_search_junction_feedrate():
    # However much the planner slows down between the legs, down to
    # stopping there
    for junction_factor, acceleration, fast_feedrate in itertools.product(
            (0., 0.5, 1.), (40., 120., 1000.), (2., 6.)):
        what = ("junction feedrate factor %g, acceleration %g,"
                " fast feedrate %g" % (junction_factor, acceleration,
                                       fast_feedrate))
        simulation = Simulation(
            junction_feedrate_factor=junction_factor,
            e_acceleration=acceleration, fast_feedrate=fast_feedrate,
            slow_feedrate=fast_feedrate / 4.)
        result = must(lambda: simulation.calibrate(what), what)
        check(within_abs(result, simulation.time_constant, 0.003),
              "%s: result %.6f" % (what, result))

def test_search_no_delay():
    simulation = Simulation(time_constant=0.001)
    result = must(lambda: simulation.calibrate("no delay"), "no delay")
    check(within_abs(result, 0., 0.003), "no delay: result %.6f" % (result,))

def test_search_out_of_range():
    simulation = Simulation(time_constant=0.09)
    reason = error_of(lambda: simulation.calibrate(
        "out of range", max_pressure_advance=0.05))
    check(reason == pa.OUT_OF_RANGE, "out of range: %s" % (reason,))

def test_search_steps():
    # The lag of a nozzle that needs 0.05 s of pressure advance
    def lag(pressure_advance):
        return 0.9 * (0.05 - pressure_advance)
    # Measures as many step responses as asked for
    for steps in (3, 4, 6):
        search = pa.PressureAdvanceSearch(steps=steps)
        count = 0
        while 1:
            pressure_advance = search.next()
            if pressure_advance is None:
                break
            check(0. <= pressure_advance <= 0.2,
                  "%d steps: pressure advance %.6f" % (steps,
                                                       pressure_advance))
            search.add(pressure_advance, lag(pressure_advance))
            count += 1
        check(count == steps, "%d steps: %d taken" % (steps, count))
        result = must(search.result, "%d steps" % (steps,))
        check(within_abs(result, 0.05, 1e-4),
              "%d steps: result %.6f" % (steps, result))
    # Starts without pressure advance and goes on with what the lag
    # suggests
    search = pa.PressureAdvanceSearch()
    check(search.next() == 0., "the first step: %r" % (search.next(),))
    search.add(0., lag(0.))
    check(search.next() is not None, "no second step")
    check(within_abs(search.next(), lag(0.), 1e-6),
          "the second step: %r" % (search.next(),))
    search.add(search.next(), lag(search.next()))
    check(search.next() is not None, "no third step")
    check(within_abs(search.next(), 0.05, 1e-4),
          "the third step: %r" % (search.next(),))
    # No result before all the step responses are there
    search = pa.PressureAdvanceSearch()
    search.add(0., lag(0.))
    search.add(0.04, lag(0.04))
    reason = error_of(search.result)
    check(reason == pa.NOT_ENOUGH_DATA, "two step responses: %s" % (reason,))
    # The lag has to shrink with the pressure advance
    search = pa.PressureAdvanceSearch()
    while 1:
        pressure_advance = search.next()
        if pressure_advance is None:
            break
        # As if the pressure advance had no effect on the extruder
        search.add(pressure_advance, 0.03)
    reason = error_of(search.result)
    check(reason == pa.INCONSISTENT, "a lag that stays: %s" % (reason,))
    # The step responses have to agree with each other
    search = pa.PressureAdvanceSearch()
    search.add(0., lag(0.))
    search.add(0.04, lag(0.04))
    search.add(0.05, lag(0.05) + 0.008)
    search.add(0.05, lag(0.05) - 0.008)
    reason = error_of(search.result)
    check(reason == pa.NOISY, "step responses that disagree: %s" % (reason,))

def main():
    for test in (test_plan_pattern, test_plan_cycles, test_analyzer_lag,
                 test_analyzer_force_polarity, test_analyzer_sensor_delay,
                 test_analyzer_time_offset, test_analyzer_lost_samples,
                 test_analyzer_errors, test_analyzer_directions,
                 test_response_curve, test_waveform_error, test_search_fit,
                 test_search, test_search_junction_feedrate,
                 test_search_no_delay, test_search_out_of_range,
                 test_search_steps):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
