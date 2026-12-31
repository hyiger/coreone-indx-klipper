# Calibration of the pressure advance with the load cell of an INDX head
#
# The tool extrudes into the waste bin while the load cell tells how the
# pressure in the nozzle follows the extruder: a pattern that alternates
# between a slow and a fast flow, with several values of pressure
# advance, and the value with which the force changes exactly when the
# flow is commanded to is the result (pa_estimator.py).
#
# Nothing may touch the nozzle meanwhile, which the silicone V-groove of
# the nozzle cleaner does at its purge position.  So the measurement is
# made further along the lane that the sequences of the cleaner move
# the nozzle in, and the head never leaves that lane.
#
# The method, its numbers and its commands are those of
# src/feature/pressure_advance_calibration of the firmware fork
# hyiger/Prusa-Firmware-Buddy (M573 and M574 there):
#
#   M574 [S<tool>] T<temp> F<mm/s> [L<mm/s>] [C<n>] [N<n>] [Y<mm>] [D]
#        [P<s> Q<s>] [I]      ask for the calibration of a tool (it is
#                             made when the tool is in the cleaner, about
#                             to purge), or make it right away (I)
#   M573 [R] [S<0|1>]         use the calibrated value of the tool in the
#                             head (R), turn the calibration on or off
#                             (S), or report
#   INDX_PA_CALIBRATE TEMP= FEEDRATE= ...   what M574 ... I does
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math
from . import pa_estimator

# Filament feedrates (mm/s): slower than this the force changes too
# little, faster than this the nozzle might not keep up
MIN_FEEDRATE = 1.
MAX_FEEDRATE = 8.
# Printed pressure advance tests commonly slow down to a tenth, so that
# is what a result can be checked against
DEFAULT_SLOW_FEEDRATE_RATIO = 0.1
# The two feedrates have to stay far enough apart for the force to tell
# them from each other
MAX_SLOW_FEEDRATE_RATIO = 0.6
MIN_SLOW_FEEDRATE = 0.2
MIN_CYCLES = 2
MAX_CYCLES = 8
# Unless told how many cycles to make, each pressure advance tried gets
# as many as fit into this much filament (mm), but no fewer than it
# takes to tell the lag from its scatter
DEFAULT_STEP_LENGTH = 8.
DEFAULT_MIN_CYCLES = 4
# The largest pressure advance that is tried or comes out (s)
MAX_PRESSURE_ADVANCE = 0.2
# The part of the lane that the eject strokes of the cleaner go through,
# so the nozzle can go anywhere in it (Y of a G750 move)
MIN_CLEANER_Y = 76.
MAX_CLEANER_Y = 93.
# The steepest that the lag may fall with the pressure advance (s per
# s).  The firmware has -1.5.  On the first printer under Klipper the
# lag falls by 1.4 to 1.6 around the result (the flow changes to the
# slow feedrate alone: by 1.6), and one calibration in three took its
# own measurements for implausible and tried a value far off instead.
MIN_SLOPE = -2.
# How long to wait for the samples of a pattern to get here (s)
SAMPLE_DELIVERY_TIMEOUT = 1.

# Why a calibration has no result, in the words of the firmware
NOT_READY = "printer not ready"
NO_SAMPLES = "no load cell data"
SAMPLES_LOST = "load cell data lost"
EXTRUDER_OFF_PATTERN = "extruder off its pattern"
WEAK_FORCE = "force does not follow the flow"
INCONSISTENT_FORCE = "inconsistent force"
NOISY = "measurements disagree"
OUT_OF_RANGE = "out of range"
NOT_ALLOWED = "more filament than the extruder is allowed"

STEP_RESPONSE_ERRORS = {
    pa_estimator.INCOMPLETE:
        (EXTRUDER_OFF_PATTERN, "extruder did not finish the pattern"),
    pa_estimator.UNEXPECTED_MOTION:
        (EXTRUDER_OFF_PATTERN, "extruder did not follow the pattern"),
    pa_estimator.WEAK_SIGNAL:
        (WEAK_FORCE, "force does not follow the flow"),
    pa_estimator.MISSING_SAMPLES:
        (SAMPLES_LOST, "load cell samples missing"),
}
SEARCH_ERRORS = {
    pa_estimator.NOT_ENOUGH_DATA:
        (INCONSISTENT_FORCE, "not enough step responses"),
    pa_estimator.INCONSISTENT:
        (INCONSISTENT_FORCE, "lag does not follow the pressure advance"),
    pa_estimator.NOISY: (NOISY, "step responses do not agree"),
    pa_estimator.OUT_OF_RANGE: (OUT_OF_RANGE, "out of range"),
}

# A calibration that has no result.  It is not an error of the printer:
# a print goes on with the pressure advance of its slicer.
class CalibrationFailure(Exception):
    def __init__(self, failure, detail=None):
        Exception.__init__(self, failure)
        self.failure = failure
        self.detail = detail or failure

# ... because of the printer's configuration: who asks for a calibration
# right away gets that as an error
class ConfigurationFailure(CalibrationFailure):
    pass

# What to calibrate the pressure advance for
class Request:
    def __init__(self, temp, feedrate, slow_feedrate=None, cycles=None,
                 steps=4, cleaner_y=None, log_curves=False, scan=None):
        # Nozzle temperature (C)
        self.temp = temp
        # Feedrate of the fastest flow of the print (mm/s of filament),
        # which the fast extrusion is made at.  A nozzle needs the less
        # pressure advance the faster the filament flows, so what is
        # measured only suits prints that go about this fast.
        self.feedrate = feedrate
        # Feedrate that the extrusion drops to in between
        self.slow_feedrate = slow_feedrate
        # How many times the extrusion goes fast with each value tried
        self.cycles = cycles
        # How many values of pressure advance are tried
        self.steps = steps
        # Where on the lane of the cleaner to measure
        self.cleaner_y = cleaner_y
        # Report how the force follows the flow with each value tried
        self.log_curves = log_curves
        # (first, last): try evenly spread values in this range instead
        # of closing in on the result
        self.scan = scan

class IndxPressureAdvance:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.name = config.get_name()
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        self.changer = printer.load_object(config, 'indx_toolchanger')
        self.cleaner = printer.load_object(config, 'indx_nozzle_cleaner')
        # Whether a print gets its tools calibrated (M574 without I) and
        # the results used (M573 R)
        self.enabled = config.getboolean('calibrate_in_print', True)
        # The head goes back and forth by this much: pressure advance
        # only applies while the head moves (mm)
        self.wiggle = config.getfloat('wiggle', 0.4, above=0.)
        # Where on the lane of the cleaner the measurement is made (Y
        # of a G750 move): the calibration of the cleaner in Prusa's
        # firmware touches its wall with the load cell from this spot,
        # so the nozzle hangs free there
        self.cleaner_y = config.getfloat(
            'cleaner_y', 77., minval=MIN_CLEANER_Y + .5 * self.wiggle,
            maxval=MAX_CLEANER_Y - .5 * self.wiggle)
        # To the measurement spot and back (mm/s)
        self.lane_speed = config.getfloat('lane_speed', 50., above=0.)
        # Pushed through before the measurement, to get rid of what has
        # oozed out (mm of filament)
        self.prime_length = config.getfloat('prime_length', 5., minval=0.)
        # The force has to change at least this much between the two
        # feedrates (g)
        self.min_force_step = config.getfloat('min_force_step', 10.,
                                              above=0.)
        # How old the force in a sample of the load cell is by its
        # timestamp (s).  The head takes the timestamp when its ADC has
        # a conversion ready, which is an average over the 3.4 ms
        # before: half of that span is the delay.
        self.load_cell_delay = config.getfloat('load_cell_delay', 0.0017,
                                               minval=0.)
        # The acceleration of the extruder between the two feedrates
        # (mm/s^2)
        self.extruder_accel = config.getfloat('extruder_accel', 600.,
                                              above=0.)
        self.load_cell_name = config.get('load_cell', 'load_cell_probe')
        self.load_cell = None
        tool_count = self.changer.tool_count
        self.requests = [None] * tool_count
        self.results = [None] * tool_count
        self.failures = [None] * tool_count
        self.last = None
        self.running = False
        # The filament that the patterns have pushed into the waste bin,
        # in mm (for its count)
        self.bin_extruded = 0.
        printer.register_event_handler("klippy:connect",
                                       self._handle_connect)
        # A print starts without the results of the one before
        printer.register_event_handler("virtual_sdcard:reset_file",
                                       self._handle_reset_file)
        printer.register_event_handler("indx_toolchanger:host_print",
                                       self._handle_host_print)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
        self.gcode.register_command("M574", self.cmd_M574,
                                    desc=self.cmd_M574_help)
        self.gcode.register_command("M573", self.cmd_M573,
                                    desc=self.cmd_M573_help)
        self.gcode.register_command(
            "INDX_PA_CALIBRATE", self.cmd_INDX_PA_CALIBRATE,
            desc=self.cmd_INDX_PA_CALIBRATE_help)
    def _handle_connect(self):
        probe = self.printer.lookup_object(self.load_cell_name, None)
        load_cell = getattr(probe, '_load_cell', probe)
        if load_cell is None or not hasattr(load_cell, 'add_client'):
            raise self.printer.config_error(
                "%s: there is no load cell '%s'"
                % (self.name, self.load_cell_name))
        self.load_cell = load_cell
        self.cleaner.set_purge_position_callback(self.run_requested)
    def _toolhead(self):
        return self.printer.lookup_object('toolhead')
    def _extruder_stepper(self):
        extruder = self._toolhead().get_extruder()
        stepper = getattr(extruder, 'extruder_stepper', None)
        if stepper is None:
            raise self.printer.command_error(
                "%s: the extruder has no stepper" % (self.name,))
        return stepper
    def is_enabled(self):
        return self.enabled
    # A file is loaded for a print (while a host prints, the results are
    # those of its print)
    def _handle_reset_file(self):
        if self.changer.current_job(fresh=False)[1] != "host":
            self.reset()
    # A print of a host begins (its host said so, with HOST_PRINT) or ends,
    # but not while a file prints or is paused.  (One that is only seen by
    # its moves has asked for its calibrations by then.)
    def _handle_host_print(self, state, marked=False):
        if ((marked or state == "end")
            and self.changer.current_job(fresh=False)[1] != "file"):
            self.reset()
    # A file is over: what it asked for and did not get to is not for a purge
    # by hand after it.  (The values are shown until the next one.)
    def _handle_job(self, number, source, state, prev_state):
        if source == "file" and state == "none":
            self.requests = [None] * len(self.requests)
    # Forget all the requests and calibrated values
    def reset(self):
        count = len(self.requests)
        self.requests = [None] * count
        self.results = [None] * count
        self.failures = [None] * count
    # The calibrated pressure advance of a tool (s), or None
    def result(self, tool):
        if tool is None or not 0 <= tool < len(self.results):
            return None
        return self.results[tool]
    # Have the pressure advance of a tool calibrated the next time it is
    # in the cleaner, about to purge
    def request(self, tool, request):
        self.requests[tool] = request
    # Set the pressure advance to the calibrated one of the tool in the
    # head.  Returns whether there was one to set.
    def apply(self):
        tool = self.changer.tool
        if tool is None or not self.enabled:
            return False
        pressure_advance = self.result(tool)
        if pressure_advance is None:
            return False
        stepper = self._extruder_stepper()
        if stepper.pressure_advance != pressure_advance:
            stepper._set_pressure_advance(
                pressure_advance, stepper.pressure_advance_smooth_time)
        return True

    # Extrude the pattern with a pressure advance and evaluate how the
    # force responds.  The head goes back and forth around center_y (of
    # the cleaner) meanwhile.
    def _measure_step_response(self, pattern, pressure_advance, smooth_time,
                               center_y, log_curve):
        toolhead = self._toolhead()
        stepper = self._extruder_stepper()
        cleaner = self.cleaner
        toolhead.wait_moves()
        stepper._set_pressure_advance(pressure_advance, smooth_time)
        counts_per_gram = abs(self.load_cell.counts_per_gram or 0.)
        if not counts_per_gram:
            raise CalibrationFailure(NOT_READY,
                                     "the load cell is not calibrated")
        mcu = self.load_cell.sensor.get_mcu()
        fileoutput = mcu.is_fileoutput()
        # The samples of the load cell, from where they come in (the
        # load cell drops a client that answers False)
        samples = []
        collecting = [True]
        def on_samples(msg):
            if not collecting[0]:
                return False
            for row in msg['data']:
                samples.append((row[0], row[2]))
            return True
        self.load_cell.add_client(on_samples)
        max_accel = toolhead.get_max_velocity()[1]
        try:
            # The analyzer needs to see the extruder at rest first.  And
            # there is no point in extruding anything while nothing
            # comes from the load cell.
            deadline = self.reactor.monotonic() + SAMPLE_DELIVERY_TIMEOUT
            while not samples and not fileoutput:
                if self.printer.is_shutdown():
                    raise self.printer.command_error("Printer is shutdown")
                now = self.reactor.monotonic()
                if now > deadline:
                    raise CalibrationFailure(NO_SAMPLES)
                self.reactor.pause(now + .02)
            start_time = toolhead.get_last_move_time()
            e_start = stepper.find_past_position(start_time)
            # (where the nozzle is on the lane: a pattern ends half
            # a wiggle from the middle)
            y = (toolhead.get_position()[1]
                 + self.changer.applied_offset[1] - cleaner.get_origin()[1])
            for leg in range(pattern.leg_count()):
                length = pattern.leg_length(leg)
                next_y = center_y + (.5 * self.wiggle if y < center_y
                                     else -.5 * self.wiggle)
                distance = abs(next_y - y)
                y = next_y
                # The speed of a move is that of the head, and so is its
                # acceleration: the extruder gets as much more of both
                # as it travels more than the head
                toolhead.set_max_velocities(
                    None, self.extruder_accel * distance / length,
                    None, None)
                cleaner.move(y=y, e=length,
                             speed=pattern.leg_feedrate(leg) * distance
                             / length, wait=False, purge_current=False)
                # (WastebinWatcher::account_extruded_filament)
                self.bin_extruded += max(0., length)
            end_time = toolhead.get_last_move_time()
            toolhead.wait_moves()
            # (the samples of the end of the pattern are on their way)
            deadline = self.reactor.monotonic() + SAMPLE_DELIVERY_TIMEOUT
            while ((not samples or samples[-1][0] < end_time + .05)
                   and not fileoutput):
                if self.printer.is_shutdown():
                    raise self.printer.command_error("Printer is shutdown")
                now = self.reactor.monotonic()
                if now > deadline:
                    break
                self.reactor.pause(now + .02)
        finally:
            collecting[0] = False
            toolhead.set_max_velocities(None, max_accel, None, None)
        curve = pa_estimator.ResponseCurve()
        analyzer = pa_estimator.StepResponseAnalyzer(
            pattern, e_start, pressure_advance, self.min_force_step,
            force_delay=self.load_cell_delay, curve=curve)
        for sample_time, counts in samples:
            if sample_time < start_time - .5:
                continue
            analyzer.process(sample_time, counts / counts_per_gram,
                             stepper.find_past_position(sample_time))
        measured = {'pressure_advance': pressure_advance,
                    'samples': len(samples)}
        if log_curve:
            self._report_curve(pressure_advance, curve)
        try:
            response = analyzer.result()
        except pa_estimator.EstimatorError as e:
            if fileoutput:
                # (a file of commands has no force in it)
                return pa_estimator.StepResponse(0., 0., 0., 0., 0., 0., 0)
            failure, detail = STEP_RESPONSE_ERRORS[e.reason]
            logging.info("%s: K=%.4f: %s (%d samples)", self.name,
                         pressure_advance, detail, len(samples))
            raise CalibrationFailure(failure, "%s with K=%.4f"
                                     % (detail, pressure_advance))
        msg = ("K=%.4f: lag %.4f s (up %.4f, down %.4f, +-%.4f), force"
               " %.1f g, step %.1f g, %d changes"
               % (pressure_advance, response.lag, response.rising_lag,
                  response.falling_lag, response.lag_deviation,
                  response.slow_force, response.force_step,
                  response.transitions))
        waveform_error = curve.waveform_error()
        if waveform_error is not None:
            msg += ", waveform error %.3f" % (waveform_error,)
        logging.info("%s: %s", self.name, msg)
        measured.update(lag=response.lag, rising_lag=response.rising_lag,
                        falling_lag=response.falling_lag,
                        lag_deviation=response.lag_deviation,
                        force_step=response.force_step,
                        transitions=response.transitions,
                        waveform_error=waveform_error)
        self.last['steps'].append(measured)
        return response
    # How the force follows the flow changes of the step just measured,
    # in thousandths of the way from the force before a flow change to
    # the settled one
    def _report_curve(self, pressure_advance, curve):
        points_per_line = 15
        for direction, name in ((pa_estimator.RISING, "up"),
                                (pa_estimator.FALLING, "down")):
            for first in range(0, curve.size, points_per_line):
                points = []
                for i in range(first, min(first + points_per_line,
                                          curve.size)):
                    value = curve.at(direction, i)
                    if value is None:
                        points.append("-")
                    else:
                        points.append("%d" % (round(
                            max(-9., min(9., value)) * 1000.),))
                if points.count("-") == len(points):
                    continue
                self.gcode.respond_info(
                    "K=%.4f %s %d ms: %s" % (
                        pressure_advance, name,
                        round((curve.begin + first * curve.resolution)
                              * 1000.), " ".join(points)))
    # The pattern is a lot of filament for the little that the head
    # moves, more than a printer lets a print extrude: tell before
    # the nozzle is heated for it
    def _check_extrusion(self, pattern):
        extruder = self._toolhead().get_extruder()
        max_ratio = getattr(extruder, 'max_extrude_ratio', None)
        if max_ratio is None:
            return
        # (a first pattern starts in the middle of the wiggle)
        ratio = max([pattern.lead_in_length / (.5 * self.wiggle),
                     pattern.fast_length / self.wiggle,
                     pattern.slow_length / self.wiggle])
        if ratio > max_ratio:
            area = extruder.filament_area
            raise ConfigurationFailure(
                NOT_ALLOWED,
                "the pattern extrudes %.1fmm^2 of filament per millimeter of"
                " head travel, but the extruder is only allowed %.1fmm^2. Set"
                " the extruder's max_extrude_cross_section to %.0f or more."
                % (ratio * area, max_ratio * area, math.ceil(ratio * area)))
    # Calibrate the pressure advance of the tool in the head, with its
    # nozzle at the purge position of the cleaner
    def _calibrate(self, tool, request):
        toolhead = self._toolhead()
        cleaner = self.cleaner
        if self.changer.tool != tool:
            raise CalibrationFailure(NOT_READY,
                                     "tool %d is not in the head" % (tool,))
        fast = max(MIN_FEEDRATE, min(MAX_FEEDRATE, request.feedrate))
        slow = request.slow_feedrate
        if slow is None:
            slow = fast * DEFAULT_SLOW_FEEDRATE_RATIO
        slow = max(MIN_SLOW_FEEDRATE, min(fast * MAX_SLOW_FEEDRATE_RATIO,
                                          slow))
        cleaner_y = request.cleaner_y
        if cleaner_y is None:
            cleaner_y = self.cleaner_y
        cleaner_y = max(MIN_CLEANER_Y + .5 * self.wiggle,
                        min(MAX_CLEANER_Y - .5 * self.wiggle, cleaner_y))
        search = pa_estimator.PressureAdvanceSearch(
            max_pressure_advance=MAX_PRESSURE_ADVANCE, steps=request.steps,
            min_slope=MIN_SLOPE)
        self.last = {'tool': tool, 'temp': request.temp, 'feedrate': fast,
                     'slow_feedrate': slow, 'cleaner_y': cleaner_y,
                     'steps': [], 'result': None, 'failure': None}
        stepper = self._extruder_stepper()
        original = (stepper.pressure_advance,
                    stepper.pressure_advance_smooth_time)
        smooth_time = original[1]
        cycles = request.cycles
        if cycles is not None:
            cycles = max(MIN_CYCLES, min(MAX_CYCLES, cycles))
        else:
            cycles = pa_estimator.plan_cycles(
                slow, fast, self.extruder_accel, smooth_time,
                DEFAULT_STEP_LENGTH, DEFAULT_MIN_CYCLES, MAX_CYCLES)
        pattern = pa_estimator.plan_pattern(
            slow, fast, self.extruder_accel, smooth_time, cycles)
        self.last['cycles'] = cycles
        self._check_extrusion(pattern)
        cleaner._set_temp(request.temp)
        cleaner._wait_temp(request.temp)
        # Out of the silicone V-groove that the purge position is in,
        # and back there afterwards
        offset = self.changer.applied_offset
        start_y = (toolhead.get_position()[1] + offset[1]
                   - cleaner.get_origin()[1])
        try:
            cleaner.move(y=cleaner_y, speed=self.lane_speed)
            # The first extrusion also takes back the retraction that
            # the tool was parked with
            if self.prime_length:
                cleaner.move(e=self.prime_length, speed=fast,
                             purge_current=False)
            logging.info(
                "%s: T%d: %.0f C, %.2f/%.2f mm/s, %d cycles, %.1f mm of"
                " filament per step, at Y%.1f of the cleaner", self.name,
                tool, request.temp, slow, fast, cycles,
                pattern.total_length(), cleaner_y)
            step = 0
            while 1:
                if request.scan is None:
                    pressure_advance = search.next()
                elif step >= search.step_count():
                    pressure_advance = None
                else:
                    first, last = [max(0., min(MAX_PRESSURE_ADVANCE, v))
                                   for v in request.scan]
                    pressure_advance = first + (last - first) * step / (
                        search.step_count() - 1.)
                if pressure_advance is None:
                    break
                response = self._measure_step_response(
                    pattern, pressure_advance, smooth_time, cleaner_y,
                    request.log_curves)
                search.add(pressure_advance, response.lag)
                step += 1
        finally:
            if not self.printer.is_shutdown():
                toolhead.wait_moves()
                stepper._set_pressure_advance(*original)
                cleaner.move(y=start_y, speed=self.lane_speed)
        if self.load_cell.sensor.get_mcu().is_fileoutput():
            return 0.
        line = search.fit()
        if line is not None:
            self.last['line'] = {'lag_at_zero': line.lag_at_zero,
                                 'slope': line.slope,
                                 'residual': line.residual}
            logging.info(
                "%s: T%d: lag %.4f s without pressure advance, %.3f s less"
                " per second of it, +-%.4f s", self.name, tool,
                line.lag_at_zero, -line.slope, line.residual)
        try:
            return search.result()
        except pa_estimator.EstimatorError as e:
            failure, detail = SEARCH_ERRORS[e.reason]
            raise CalibrationFailure(failure, detail)
    # ... and keep what came out.  Returns the pressure advance, or
    # None after a failure (which is told, and is not an error - unless
    # it is the configuration, and no print that asks).
    def _calibrate_and_store(self, tool, request, in_print=False):
        if self.running:
            raise self.printer.command_error(
                "%s: a calibration is running" % (self.name,))
        self.running = True
        try:
            result = self._calibrate(tool, request)
        except CalibrationFailure as e:
            self.results[tool] = None
            self.failures[tool] = e.failure
            if self.last is not None:
                self.last['failure'] = e.failure
            if isinstance(e, ConfigurationFailure) and not in_print:
                raise self.printer.command_error(
                    "%s: %s" % (self.name, e.detail))
            self.gcode.respond_info(
                "Pressure advance of tool %d wasn't calibrated: %s"
                % (tool, e.detail))
            return None
        finally:
            self.running = False
        self.results[tool] = result
        self.failures[tool] = None
        self.last['result'] = result
        self.gcode.respond_info("Pressure advance T%d: %.4f"
                                % (tool, result))
        return result
    # Calibrate the pressure advance of the tool at the purge position
    # of the cleaner, if that was asked for (the cleaner calls this
    # when a blob was ejected there).  Leaves the nozzle there again,
    # hot and with a blob on it.
    def run_requested(self):
        tool = self.changer.tool
        if tool is None or not 0 <= tool < len(self.requests):
            return
        if self.running:
            # (the purge of a calibration by hand)
            return
        request, self.requests[tool] = self.requests[tool], None
        if request is None or not self.enabled:
            return
        # A failure is not worth stopping a print for: it goes on with
        # the pressure advance of the slicer
        self._calibrate_and_store(tool, request, in_print=True)
    # Calibrate the pressure advance of the tool in the head right
    # away.  Takes the nozzle to the cleaner and leaves it outside,
    # purged and cleaned - and outside as well when it ends with an error
    # in there.
    def run_now(self, request):
        changer, cleaner = self.changer, self.cleaner
        changer._check_usable()
        tool = changer.tool
        if tool is None:
            raise self.printer.command_error(
                "There is no tool in the INDX head")
        cleaner._check_homed()
        heater = changer.heater
        original_target = heater.get_temp(self.reactor.monotonic())[1]
        try:
            cleaner._approach()
            # (ends with the nozzle at the purge position; a request of
            # a print for this tool is not made on the way)
            self.running = True
            try:
                cleaner.run_sequence('eject_blob')
            finally:
                self.running = False
            result = self._calibrate_and_store(tool, request)
            # Gets rid of the blob, retracts and wipes the nozzle
            cleaner.run_sequence('purge_clean')
            cleaner._leave()
        except self.printer.command_error:
            # (a nozzle that takes no heat, a purge that fails)
            cleaner.leave_after_error()
            raise
        finally:
            # (a heater that was turned off meanwhile stays off)
            if not self.printer.is_shutdown() and cleaner._get_target():
                cleaner._set_temp(original_target)
        return result
    # The temperature of a calibration that a command makes right away:
    # what the nozzle can be set to, and extrudes at.  It is looked at
    # before anything moves, as the TEMP of INDX_CLEAN_TOOLS is: the heater
    # or the extruder would refuse another one with the nozzle in the bin.
    def _get_temp_limits(self):
        return (self.changer.heater.min_extrude_temp,
                self.changer.head.get_max_target_temp())

    def _get_request(self, gcmd, temp, feedrate, slow='L', cycles='C',
                     steps='N', cleaner_y='Y', curves='D', first='P',
                     last='Q'):
        params = gcmd.get_command_parameters()
        request = Request(temp, feedrate)
        request.slow_feedrate = gcmd.get_float(slow, None, minval=0.)
        request.cycles = gcmd.get_int(cycles, None, minval=0)
        request.steps = gcmd.get_int(steps, 4, minval=0)
        request.cleaner_y = gcmd.get_float(
            cleaner_y, None, minval=MIN_CLEANER_Y, maxval=MAX_CLEANER_Y)
        if curves in params:
            request.log_curves = params[curves].strip() not in ("0",)
        scan_first = gcmd.get_float(first, None, minval=0.,
                                    maxval=MAX_PRESSURE_ADVANCE)
        scan_last = gcmd.get_float(last, None, minval=0.,
                                   maxval=MAX_PRESSURE_ADVANCE)
        if (scan_first is None) != (scan_last is None):
            raise gcmd.error("%s: the first and the last pressure advance of a"
                             " scan must be given together"
                             % (gcmd.get_command(),))
        if scan_first is not None:
            request.scan = (scan_first, scan_last)
        return request
    cmd_M574_help = "Calibrate pressure advance"
    def cmd_M574(self, gcmd):
        params = gcmd.get_command_parameters()
        run_now = 'I' in params and params['I'].strip() not in ("0",)
        if not run_now and not self.enabled:
            return
        # (a print asks with the temperature that it prints at)
        min_temp, max_temp = 0., None
        if run_now:
            min_temp, max_temp = self._get_temp_limits()
        temp = gcmd.get_float('T', None, minval=min_temp, maxval=max_temp)
        feedrate = gcmd.get_float('F', None, minval=0.)
        if temp is None or feedrate is None:
            raise gcmd.error("M574: T and F are required")
        request = self._get_request(gcmd, temp, feedrate)
        tool = self.changer.tool
        gcode_tool = gcmd.get_int('S', None, minval=0)
        if gcode_tool is not None:
            tool = self.changer._map_tool(gcode_tool)
        if tool is None or not 0 <= tool < len(self.requests):
            if run_now:
                raise gcmd.error("M574: there is no tool in the INDX head")
            return
        if not run_now:
            self.request(tool, request)
            return
        if tool != self.changer.tool:
            raise gcmd.error("M574: only the tool in the head can be"
                             " calibrated right away")
        self.run_now(request)
    cmd_M573_help = "Use or report calibrated pressure advance"
    def cmd_M573(self, gcmd):
        params = gcmd.get_command_parameters()
        enable = gcmd.get_int('S', None, minval=0, maxval=1)
        restore = 'R' in params and params['R'].strip() not in ("0",)
        if enable is not None:
            self.enabled = bool(enable)
        if restore:
            self.apply()
        if enable is not None or restore:
            return
        msg = ["Pressure advance calibration %s"
               % ("on" if self.enabled else "off",)]
        for tool, pressure_advance in enumerate(self.results):
            if pressure_advance is not None:
                msg.append("T%d: %.4f" % (tool, pressure_advance))
        gcmd.respond_info("\n".join(msg))
    cmd_INDX_PA_CALIBRATE_help = (
        "Calibrate the pressure advance of the tool in the INDX head")
    def cmd_INDX_PA_CALIBRATE(self, gcmd):
        min_temp, max_temp = self._get_temp_limits()
        temp = gcmd.get_float('TEMP', minval=min_temp, maxval=max_temp)
        feedrate = gcmd.get_float('FEEDRATE', minval=0.)
        request = self._get_request(
            gcmd, temp, feedrate, slow='SLOW_FEEDRATE', cycles='CYCLES',
            steps='STEPS', cleaner_y='Y', curves='CURVES', first='FIRST',
            last='LAST')
        self.run_now(request)
    def get_status(self, eventtime):
        return {'enabled': self.enabled, 'running': self.running,
                'results': list(self.results),
                'failures': list(self.failures),
                'requested': [r is not None for r in self.requests],
                'last': self.last,
                'bin_extruded': round(self.bin_extruded, 2)}

def load_config(config):
    return IndxPressureAdvance(config)
