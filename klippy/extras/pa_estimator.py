# The math of a pressure advance calibration with a load cell
#
# The pressure in a nozzle follows the extruder with a delay.  Pressure
# advance makes the extruder lead by the same time, so the right value
# is the one with which the force on the nozzle changes exactly when
# the commanded flow does.  A calibration extrudes a pattern that
# alternates between two feedrates, measures the delay that is left
# with several values of pressure advance, and looks for the value
# where that delay is zero.
#
# This is a port of pressure_advance_estimator.cpp of the firmware fork
# hyiger/Prusa-Firmware-Buddy (src/feature/pressure_advance_calibration),
# class by class, so that its unit tests hold here too.  Nothing in here
# knows of a printer: see indx_pressure_advance.py for that.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math

# Why a step response could not be evaluated
INCOMPLETE = "incomplete"
UNEXPECTED_MOTION = "unexpected_motion"
WEAK_SIGNAL = "weak_signal"
MISSING_SAMPLES = "missing_samples"

# Why a search has no result
NOT_ENOUGH_DATA = "not_enough_data"
INCONSISTENT = "inconsistent"
NOISY = "noisy"
OUT_OF_RANGE = "out_of_range"

class EstimatorError(Exception):
    def __init__(self, reason):
        Exception.__init__(self, reason)
        self.reason = reason


######################################################################
# The pattern
######################################################################

# A part of a leg with a steady flow, as filament distances to the end
# of the leg (begin is the larger one)
class Plateau:
    def __init__(self, begin, end):
        self.begin = begin
        self.end = end

# An extrusion that alternates between a slow and a fast feedrate: a
# slow lead-in leg, then cycles pairs of a fast and a slow leg.
# Feedrates are in mm/s of filament, lengths in mm of filament.
class Pattern:
    def __init__(self, slow_feedrate, fast_feedrate, lead_in_length,
                 slow_length, fast_length, slow_plateau, fast_plateau,
                 cycles):
        self.slow_feedrate = slow_feedrate
        self.fast_feedrate = fast_feedrate
        self.lead_in_length = lead_in_length
        self.slow_length = slow_length
        self.fast_length = fast_length
        self.slow_plateau = slow_plateau
        self.fast_plateau = fast_plateau
        self.cycles = cycles
    def leg_count(self):
        return 2 * self.cycles + 1
    def is_fast(self, leg):
        return leg % 2 == 1
    def leg_feedrate(self, leg):
        if self.is_fast(leg):
            return self.fast_feedrate
        return self.slow_feedrate
    def leg_length(self, leg):
        if leg == 0:
            return self.lead_in_length
        if self.is_fast(leg):
            return self.fast_length
        return self.slow_length
    def leg_plateau(self, leg):
        if self.is_fast(leg):
            return self.fast_plateau
        return self.slow_plateau
    def total_length(self):
        return self.lead_in_length + self.cycles * (self.slow_length
                                                    + self.fast_length)
    # (without the time spent accelerating)
    def duration(self):
        return ((self.lead_in_length + self.cycles * self.slow_length)
                / self.slow_feedrate
                + self.cycles * self.fast_length / self.fast_feedrate)

# The time that the pressure gets to settle after a flow change before
# the plateau is measured.  The slow leg gets more: the pressure drops
# slower than it builds up.
FAST_SETTLE_TIME = 0.17
SLOW_SETTLE_TIME = 0.30
# Long enough to average the noise of the load cell out of a plateau
PLATEAU_TIME = 0.08
# A pattern starts with the extruder at rest and the pressure gone
LEAD_IN_TIME = 0.8

# Lay the pattern out so that the flow is steady in the plateaus even
# with the slowest acceleration.  acceleration: the slowest that the
# extruder may accelerate between the two feedrates (mm/s^2);
# smooth_time: of pressure advance - the motor deviates from the
# commanded motion for half of it on each side of a feedrate change.
def plan_pattern(slow_feedrate, fast_feedrate, acceleration, smooth_time,
                 cycles):
    guard_time = smooth_time / 2. + 0.01
    def plan_leg(feedrate, settle_time):
        # The junction with the next leg might be taken at any lower
        # feedrate: at the worst the extruder accelerates from
        # standstill and brakes back to it
        ramp_length = feedrate * feedrate / (2. * acceleration)
        plateau_end = ramp_length + feedrate * guard_time
        plateau_begin = plateau_end + feedrate * PLATEAU_TIME
        length = ramp_length + feedrate * settle_time + plateau_begin
        return length, Plateau(plateau_begin, plateau_end)
    slow_length, slow_plateau = plan_leg(slow_feedrate, SLOW_SETTLE_TIME)
    fast_length, fast_plateau = plan_leg(fast_feedrate, FAST_SETTLE_TIME)
    return Pattern(slow_feedrate, fast_feedrate,
                   max(slow_length, slow_feedrate * LEAD_IN_TIME),
                   slow_length, fast_length, slow_plateau, fast_plateau,
                   cycles)

# How many cycles a pattern with these feedrates gets within length mm
# of filament, min_cycles at the least and max_cycles at the most.  The
# faster the flow, the more filament a cycle takes, and the fewer of
# them the lag takes to show.
def plan_cycles(slow_feedrate, fast_feedrate, acceleration, smooth_time,
                length, min_cycles, max_cycles):
    pattern = plan_pattern(slow_feedrate, fast_feedrate, acceleration,
                           smooth_time, 1)
    cycles = math.floor((length - pattern.lead_in_length)
                        / (pattern.slow_length + pattern.fast_length))
    return int(max(min_cycles, min(max_cycles, cycles)))


######################################################################
# The course of the force around the flow changes
######################################################################

RISING = 0
FALLING = 1

# The force around the flow changes of a pattern, averaged over the
# flow changes of each direction.  A calibration does not need it: it
# is for looking into what the pressure in the nozzle does.
class ResponseCurve:
    # Time between two points of the curve (s)
    resolution = 0.01
    # Where the curve begins, from the commanded flow change (s)
    begin = -0.05
    # Number of points: enough to reach the end of the plateau that the
    # force settles in
    size = 45
    # Where the span that the waveform error looks at begins (s from
    # the commanded flow change), and its number of points
    waveform_error_begin = 0.01
    waveform_error_points = 4
    # Half a second of samples, which is what a curve spans
    max_samples = 192
    def __init__(self):
        self.samples = []
        self.clear()
    # Forget the curves, keep the samples
    def clear(self):
        self.points = [[[0., 0] for i in range(self.size)]
                       for direction in (RISING, FALLING)]
    # To be called with every sample, in the order of their times
    def add_sample(self, time, force):
        self.samples.append((time, force))
        if len(self.samples) > self.max_samples:
            del self.samples[0]
    # Add the samples around a flow change to the curve of its
    # direction.  time: when the flow was commanded to change;
    # force_before: the force before it; force_step: by how much the
    # force had changed once it settled.
    def add_flow_change(self, direction, time, force_before, force_step):
        if not force_step:
            return
        points = self.points[direction]
        for sample_time, force in self.samples:
            index = math.floor((sample_time - time - self.begin)
                               / self.resolution)
            if index < 0 or index >= self.size:
                continue
            point = points[int(index)]
            point[0] += (force - force_before) / force_step
            point[1] += 1
    # The force at a point of the curve, as the part of the way from
    # the force before the flow change (0) to the settled one (1).
    # None if no sample has fallen there.
    def at(self, direction, index):
        total, count = self.points[direction][index]
        if not count:
            return None
        return total / count
    # How far the force is from having settled right after a flow
    # change: the RMS distance of the points of the span from the
    # settled force, in the direction where it is larger.  It judges a
    # pressure advance by the shape of the response, where the lag goes
    # by its timing.  None if a point of the span is missing.
    def waveform_error(self):
        first = int((self.waveform_error_begin - self.begin)
                    / self.resolution + .5)
        result = 0.
        for direction in (RISING, FALLING):
            squares = 0.
            for i in range(first, first + self.waveform_error_points):
                value = self.at(direction, i)
                if value is None:
                    return None
                squares += (value - 1.) ** 2
            result = max(result, math.sqrt(squares
                                           / self.waveform_error_points))
        return result


######################################################################
# The step response of one pattern
######################################################################

# How the force responds to the flow changes of one pattern
class StepResponse:
    def __init__(self, lag, rising_lag, falling_lag, lag_deviation,
                 force_step, slow_force, transitions):
        # How much later than the commanded flow the force changes (s;
        # negative if sooner): the mean of the two below
        self.lag = lag
        # The lag of the changes to the fast feedrate alone, and of
        # those to the slow one
        self.rising_lag = rising_lag
        self.falling_lag = falling_lag
        # Standard deviation of the lag of the single flow changes
        self.lag_deviation = lag_deviation
        # Force difference between the fast and the slow flow (g)
        self.force_step = force_step
        # Force with the slow flow, offset included (g)
        self.slow_force = slow_force
        # Number of flow changes the response is computed from
        self.transitions = transitions

class PlateauSums:
    def __init__(self):
        self.origin = 0.
        self.count = 0
        self.t = self.tt = self.e = self.te = self.force = 0.

# The mean force of a plateau, and the extruder position as a line
class PlateauFit:
    def __init__(self, origin, force, e_at_origin, feedrate):
        self.origin = origin
        self.force = force
        self.e_at_origin = e_at_origin
        self.feedrate = feedrate
    def e_at(self, time):
        return self.e_at_origin + self.feedrate * (time - self.origin)

WINDOW_IDLE, WINDOW_OPEN, WINDOW_COMPLETE, WINDOW_UNUSABLE = range(4)

class LagStats:
    def __init__(self):
        self.count = 0
        self.lag = self.lag_squared = 0.
        self.force_before = self.force_step = 0.
    def add(self, lag, force_before, force_step):
        self.count += 1
        self.lag += lag
        self.lag_squared += lag * lag
        self.force_before += force_before
        self.force_step += force_step
    def mean_lag(self):
        return self.lag / self.count
    def squared_deviations(self):
        return max(self.lag_squared - self.lag * self.lag / self.count, 0.)

# Evaluates the step response from samples as they come: (time in
# seconds, force in g, position of the extruder motor in mm - the lead
# of pressure advance included).  Neither the offset nor the sign of
# the force matters.
class StepResponseAnalyzer:
    # Samples further apart than this around a flow change make it
    # unusable (s)
    max_sample_gap = 0.02
    # A plateau with fewer samples is not trusted
    min_plateau_samples = 8
    # Tolerated relative difference between the commanded and the
    # measured feedrate
    feedrate_tolerance = 0.15
    # pattern: the Pattern; e_start: the motor position at its start;
    # pressure_advance: in effect during the pattern (s);
    # min_force_step: flow changes with a smaller force difference are
    # not evaluated (g); force_delay: how old the force in a sample is
    # by the time of its timestamp (s); curve: a ResponseCurve to fill.
    def __init__(self, pattern, e_start, pressure_advance, min_force_step,
                 force_delay=0., curve=None):
        self.pattern = pattern
        self.e_start = e_start
        self.pressure_advance = pressure_advance
        self.min_force_step = min_force_step
        self.force_delay = force_delay
        self.curve = curve
        self.previous = None
        # The commanded extruder position, from the start of the pattern
        self.nominal_e = 0.
        self.leg = 0
        # The end of the current leg, from the start of the pattern
        self.leg_end = pattern.leg_length(0)
        self.plateau = PlateauSums()
        self.plateau_closed = False
        self.previous_plateau = None
        self.window_state = WINDOW_IDLE
        self.window_begin = self.window_end = self.window_integral = 0.
        self.rising = LagStats()
        self.falling = LagStats()
        self.unexpected_motion_count = 0
        self.weak_signal_count = 0
        self.finished = False
    def is_finished(self):
        return self.finished
    def _fit(self, sums):
        if sums.count < self.min_plateau_samples:
            return None
        n = float(sums.count)
        denominator = n * sums.tt - sums.t * sums.t
        if denominator <= 0.:
            return None
        feedrate = (n * sums.te - sums.t * sums.e) / denominator
        return PlateauFit(sums.origin, sums.force / n,
                          (sums.e - feedrate * sums.t) / n, feedrate)
    def _evaluate_transition(self, before, after, after_is_fast):
        pattern = self.pattern
        fast, slow = pattern.fast_feedrate, pattern.slow_feedrate
        def is_expected(measured, commanded):
            return (abs(measured - commanded)
                    <= commanded * self.feedrate_tolerance)
        if (not is_expected(before.feedrate, slow if after_is_fast else fast)
            or not is_expected(after.feedrate,
                               fast if after_is_fast else slow)):
            self.unexpected_motion_count += 1
            return
        force_step = after.force - before.force
        if abs(force_step) < self.min_force_step:
            self.weak_signal_count += 1
            return
        # Times are relative to the end of the window.  A force that
        # steps at once at a time T would integrate to (end - T) *
        # force_step above the level before, so the integral tells when
        # the force changes, whatever the shape of the change.
        window_duration = self.window_end - self.window_begin
        force_time = (-(self.window_integral - before.force * window_duration)
                      / force_step - self.force_delay)
        # The same for the motor: the lines of its position in the two
        # plateaus cross where its feedrate would have to step at once
        # to end up at the same place
        motor_time = ((after.e_at(self.window_end)
                       - before.e_at(self.window_end))
                      / (before.feedrate - after.feedrate))
        # Pressure advance makes the motor lead the commanded motion by
        # the pressure advance time
        command_time = motor_time + self.pressure_advance
        stats = self.rising if after_is_fast else self.falling
        stats.add(force_time - command_time, before.force, force_step)
        if self.curve is not None:
            # The force in a sample is older than its timestamp, which
            # makes the flow change look that much later to it
            self.curve.add_flow_change(
                RISING if after_is_fast else FALLING,
                self.window_end + command_time + self.force_delay,
                before.force, force_step)
    def _close_plateau(self):
        plateau_fit = self._fit(self.plateau)
        if (plateau_fit is not None and self.previous_plateau is not None
            and self.window_state == WINDOW_COMPLETE):
            self._evaluate_transition(self.previous_plateau, plateau_fit,
                                      self.pattern.is_fast(self.leg))
        self.previous_plateau = plateau_fit
        self.plateau = PlateauSums()
        self.plateau_closed = True
        # The force is integrated from the last sample of this plateau
        # to the first one of the next
        self.window_state = WINDOW_IDLE
        self.window_begin = self.window_end = self.window_integral = 0.
        if self.previous_plateau is not None:
            self.window_state = WINDOW_OPEN
            self.window_begin = self.previous[0]
    # Samples have to come in the order of their times, the first ones
    # from before the extruder moves
    def process(self, time, force, e_position):
        if (self.finished or force is None or e_position is None
            or not math.isfinite(force) or not math.isfinite(e_position)):
            return
        e = e_position - self.e_start
        if self.previous is None:
            self.previous = (time, force)
            self.nominal_e = e
            if self.curve is not None:
                self.curve.add_sample(time, force)
            return
        dt = time - self.previous[0]
        if dt <= 0.:
            return
        if self.curve is not None:
            self.curve.add_sample(time, force)
        # The motor is ahead of the commanded position by the commanded
        # feedrate times the pressure advance.  That makes the
        # commanded position a low pass of the motor position, with the
        # pressure advance as its time constant.
        self.nominal_e += (e - self.nominal_e) * dt / (self.pressure_advance
                                                       + dt)
        pattern = self.pattern
        last_leg = pattern.leg_count() - 1
        while self.nominal_e >= self.leg_end:
            if not self.plateau_closed:
                self._close_plateau()
            if self.leg == last_leg:
                self.finished = True
                return
            self.leg += 1
            self.leg_end += pattern.leg_length(self.leg)
            self.plateau_closed = False
        plateau = pattern.leg_plateau(self.leg)
        to_leg_end = self.leg_end - self.nominal_e
        is_past_plateau = not self.plateau_closed and to_leg_end < plateau.end
        is_in_plateau = (not self.plateau_closed and not is_past_plateau
                         and to_leg_end <= plateau.begin)
        if is_past_plateau:
            self._close_plateau()
        if self.window_state == WINDOW_OPEN:
            if dt > self.max_sample_gap:
                self.window_state = WINDOW_UNUSABLE
            else:
                self.window_integral += .5 * (self.previous[1] + force) * dt
        if is_in_plateau:
            sums = self.plateau
            if not sums.count:
                sums.origin = time
                if self.window_state == WINDOW_OPEN:
                    self.window_state = WINDOW_COMPLETE
                    self.window_end = time
            t = time - sums.origin
            sums.count += 1
            sums.t += t
            sums.tt += t * t
            sums.e += e
            sums.te += t * e
            sums.force += force
        # Nothing comes after the plateau of the last leg
        if is_past_plateau and self.leg == last_leg:
            self.finished = True
        self.previous = (time, force)
    # The StepResponse; raises EstimatorError
    def result(self):
        if not self.finished:
            raise EstimatorError(INCOMPLETE)
        rising, falling = self.rising, self.falling
        # The lag is the mean of the two directions, so that whatever
        # shifts the rising and the falling flow changes against each
        # other cancels out.  That takes at least one of each, and at
        # least half of all of them to be worth trusting.
        transitions = rising.count + falling.count
        if (not rising.count or not falling.count
            or transitions < self.pattern.cycles):
            if self.unexpected_motion_count:
                raise EstimatorError(UNEXPECTED_MOTION)
            if self.weak_signal_count:
                raise EstimatorError(WEAK_SIGNAL)
            raise EstimatorError(MISSING_SAMPLES)
        force_step = (rising.force_step / rising.count
                      - falling.force_step / falling.count) / 2.
        if abs(force_step) < self.min_force_step:
            # The force goes the same way whichever way the flow changes
            raise EstimatorError(WEAK_SIGNAL)
        # The slow flow is what a rising flow change starts from and a
        # falling one ends up at
        slow_force = (rising.force_before + falling.force_before
                      + falling.force_step) / transitions
        return StepResponse(
            lag=(rising.mean_lag() + falling.mean_lag()) / 2.,
            rising_lag=rising.mean_lag(), falling_lag=falling.mean_lag(),
            lag_deviation=math.sqrt((rising.squared_deviations()
                                     + falling.squared_deviations())
                                    / transitions),
            force_step=force_step, slow_force=slow_force,
            transitions=transitions)


######################################################################
# The search for the pressure advance without a lag
######################################################################

# The lag as a line over the pressure advance
class Line:
    def __init__(self, lag_at_zero, slope, residual, min_slope, max_slope):
        self.lag_at_zero = lag_at_zero
        # (s of lag per s of pressure advance)
        self.slope = slope
        # RMS distance of the weighted lags from the line (s)
        self.residual = residual
        self.min_slope = min_slope
        self.max_slope = max_slope
    def is_slope_plausible(self):
        return self.min_slope <= self.slope <= self.max_slope

# Picks the values of pressure advance to measure the step response
# with, and finds the one that the lag is zero with
class PressureAdvanceSearch:
    max_steps = 8
    min_steps = 3
    # Lag change per pressure advance change.  One second of pressure
    # advance removes one second of lag if the response is evaluated
    # whole, and less the more of its tail is cut off.
    min_slope = -1.5
    max_slope = -0.3
    # The first pressure advance tried that is not zero is at least this
    min_first_probe = 0.01
    # A zero lag this far below zero pressure advance still counts as
    # no pressure advance needed
    negative_tolerance = 0.005
    # Step responses with a lag much larger than this barely count
    lag_weight_scale = 0.01
    # max_pressure_advance: the search stays within 0 and this (s);
    # steps: the number of step responses to measure; max_residual: the
    # tolerated RMS distance of the lags from the line through them,
    # which is mostly the distance of those with a lag close to zero.
    # min_slope, max_slope: other limits of the slope than the
    # firmware's.
    def __init__(self, max_pressure_advance=0.2, steps=4,
                 max_residual=0.004, min_slope=None, max_slope=None):
        self.max_pressure_advance = max_pressure_advance
        self.steps = max(self.min_steps, min(self.max_steps, steps))
        self.max_residual = max_residual
        if min_slope is not None:
            self.min_slope = min_slope
        if max_slope is not None:
            self.max_slope = max_slope
        self.points = []
    def step_count(self):
        return self.steps
    # The Line through the step responses so far, or None
    def fit(self):
        if len(self.points) < 2:
            return None
        # The further from zero the lag is, the less of the response
        # has settled by the time it is measured, and the more the lag
        # falls short.  So the closer to zero a point is, the more it
        # counts.
        def weight(lag):
            return 1. / (lag * lag
                         + self.lag_weight_scale * self.lag_weight_scale)
        sum_w = sum_k = sum_kk = sum_lag = sum_k_lag = 0.
        for k, lag in self.points:
            w = weight(lag)
            sum_w += w
            sum_k += w * k
            sum_kk += w * k * k
            sum_lag += w * lag
            sum_k_lag += w * k * lag
        denominator = sum_w * sum_kk - sum_k * sum_k
        if denominator <= 0.:
            return None
        slope = (sum_w * sum_k_lag - sum_k * sum_lag) / denominator
        lag_at_zero = (sum_lag - slope * sum_k) / sum_w
        squared_residuals = 0.
        for k, lag in self.points:
            residual = lag - (lag_at_zero + slope * k)
            squared_residuals += weight(lag) * residual * residual
        return Line(lag_at_zero, slope,
                    math.sqrt(squared_residuals / sum_w),
                    self.min_slope, self.max_slope)
    # The pressure advance to measure the step response with next, or
    # None if there are enough of them
    def next(self):
        count = len(self.points)
        if count >= self.steps:
            return None
        # Without pressure advance, the lag is the whole delay of the
        # pressure
        if not count:
            return 0.
        # ... which makes it the first guess of the result
        if count == 1:
            return max(self.min_first_probe,
                       min(self.max_pressure_advance, self.points[0][1]))
        largest_tried = max([k for k, lag in self.points])
        # Then keep measuring where the lag should be zero, to get the
        # neighbourhood of the result right
        line = self.fit()
        if line is not None and line.is_slope_plausible():
            return max(0., min(self.max_pressure_advance,
                               -line.lag_at_zero / line.slope))
        # Too close together to tell the slope from the noise
        return min(max(largest_tried, self.min_first_probe) * 2.,
                   self.max_pressure_advance)
    def add(self, pressure_advance, lag):
        if len(self.points) < self.max_steps:
            self.points.append((pressure_advance, lag))
    # The pressure advance that the lag is zero with; raises
    # EstimatorError
    def result(self):
        if len(self.points) < self.min_steps:
            raise EstimatorError(NOT_ENOUGH_DATA)
        line = self.fit()
        if line is None or not line.is_slope_plausible():
            raise EstimatorError(INCONSISTENT)
        if line.residual > self.max_residual:
            raise EstimatorError(NOISY)
        result = -line.lag_at_zero / line.slope
        if (result < -self.negative_tolerance
            or result > self.max_pressure_advance):
            raise EstimatorError(OUT_OF_RANGE)
        return max(result, 0.)
