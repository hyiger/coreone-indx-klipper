# Calibration of the nozzle offsets of the INDX tools
#
# Copyright (C) 2026  hyiger
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math, os, random, time
from . import probe, soft_cancel, tool_offset_sweep

# Every nozzle sits a little differently in the head. This measures
# where, as Prusa's firmware does (tool_offset_calibration.cpp and
# contactless_offset.cpp of Prusa-Firmware-Buddy):
#  - Z: each nozzle probes the bed with the load cell, at its own place
#    on a line. The first nozzle probes both ends of the line, and the
#    others are compared with where that puts the bed at their place.
#  - X and Y: the nozzle is swept over the coil of the tool offset
#    sensor next to the bed (tool_offset_sweep.py finds it in the
#    signal).
# The offsets are those of [indx_toolchanger] (tool<n>_offset): the
# position of the nozzle relative to the tool head.

# Where the coil of the sensor is on a Core One (clo_config.hpp)
DEFAULT_SENSOR_POSITION = (257., 9.)
FAILURE_Z_RAISE = 5.
TEMP_TOLERANCE = 3.
# A nozzle that stays this close below its target for this long is
# taken as heated (a regulator may settle a little below the target)
TEMP_WINDOW = 1.
TEMP_RESIDENCY_TIME = 5.
COOLDOWN_TIMEOUT = 600.
# How often the top of the sensor is probed again until two probes agree
TOP_RETRIES = 3
# A tool head this far behind the line in front of the docks is in one
DOCK_FRONT_MARGIN = 1.
# Samples after the end of a sweep (the signal is late)
CAPTURE_TAIL = 0.15

class IndxToolOffset:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        self.name = config.get_name()
        self.changer = printer.load_object(config, 'indx_toolchanger')
        # (without the sensor only Z is measured: XY=0).  The sensor is
        # on a CAN FD port of klipper's own, or behind the extension
        # board on its stock firmware.
        self.sensor = None
        for section in ('tool_offset_sensor', 'stock_tool_offset_sensor'):
            if config.has_section(section):
                self.sensor = printer.load_object(config, section)
                break
        # Where the sensor is: the coil, and the height of its top
        self.nominal_sensor_position = tuple(config.getfloatlist(
            'sensor_position', DEFAULT_SENSOR_POSITION, count=2))
        self.sensor_z = config.getfloat('sensor_z', 0.)
        self.sensor_position_error = config.getfloat(
            'sensor_position_error', 3., above=0.)
        self.sensor_position_update = config.getfloat(
            'sensor_position_update', 0.2, minval=0.)
        self.sensor_position = self.nominal_sensor_position
        calibrated = config.getfloatlist('calibrated_sensor_position', None,
                                         count=2)
        if calibrated is not None:
            if self._is_near_nominal(calibrated):
                self.sensor_position = tuple(calibrated)
            else:
                logging.info("%s: calibrated_sensor_position is too far from"
                             " sensor_position - not using it", self.name)
        # Probing the top of the sensor
        self.probe_y_shift = config.getfloat('probe_y_shift', -3.2)
        self.travel_z_height = config.getfloat('travel_z_height', 10.,
                                               above=0.)
        self.safe_z_height = config.getfloat(
            'safe_z_height', 4., above=0., maxval=self.travel_z_height)
        # Where the head is left when a measurement is over (the middle
        # of the travel in X and Y if it is not given).  Not above the
        # sensor: that is in front of what stands beside the bed, the
        # motors switch off there after a while, and a home from there
        # goes straight back into it.
        self.end_position = config.getfloatlist('end_position', None,
                                                count=2)
        # Sweeps
        self.sensing_z = config.getfloat('sensing_z', 0.2, above=0.)
        self.sweep_sizes = (config.getfloat('sweep_x', 6., above=1.),
                            config.getfloat('sweep_y', 12., above=1.))
        self.bed_edge_x = config.getfloat('bed_edge_x', 250.)
        self.sweep_speed = config.getfloat('sweep_speed', 20., above=0.)
        self.sweep_speed2 = config.getfloat('sweep_speed2', 30.,
                                            above=self.sweep_speed)
        self.sweep_accel = config.getfloat('sweep_accel', 2000., above=0.)
        self.sweep_rest_time = config.getfloat('sweep_rest_time', 0.35,
                                               minval=0.05)
        self.trim_fraction = config.getfloat('symmetry_trim_fraction', 0.5,
                                             above=0., maxval=1.)
        # Temperatures
        self.max_safe_temp = config.getfloat('max_safe_temp', 180.)
        self.probing_temp = config.getfloat('probing_temp', 150., minval=0.,
                                            maxval=self.max_safe_temp)
        # Probing the bed
        self.z_probe_start = tuple(config.getfloatlist(
            'z_probe_start', (25., 5.), count=2))
        self.z_probe_end = tuple(config.getfloatlist(
            'z_probe_end', (65., 5.), count=2))
        if abs(self.z_probe_end[0] - self.z_probe_start[0]) < 10.:
            raise config.error("z_probe_start and z_probe_end of %s must be"
                               " 10mm or more apart in X" % (self.name,))
        self.z_probe_height = config.getfloat('z_probe_height', 3., above=0.)
        self.measure_z = config.getboolean('measure_z', True)
        self.probe_samples = config.getint('probe_samples', 1, minval=1)
        self.probe_jitter = config.getfloat('probe_jitter', 0., minval=0.,
                                            maxval=5.)
        # Limits and retries
        self.max_xy_spread = config.getfloat('max_xy_spread', 0.4, above=0.)
        self.max_z_spread = config.getfloat('max_z_spread', 0.4, above=0.)
        self.tool_retries = config.getint('tool_retries', 1, minval=0)
        self.pass_retries = config.getint('pass_retries', 1, minval=0)
        # The first tool once more at the end of a calibration (the
        # inductive tool alignment of Bondtech's INDX Suite measures its
        # reference tool again the same way, and holds back a result
        # whose reference moved by more than 0.10mm)
        # A nozzle that was just picked: its lock is made tight before
        # it is measured (a print does that with its first extrusion),
        # and the load cell is given this long to come to rest
        self.pick_settle_time = config.getfloat('pick_settle_time', 2.,
                                                minval=0.)
        # The top of the sensor is where it was before, or it is probed
        # again (a probe can end in the air: the load cell of the head
        # drifts by hundreds of grams in the minute after a pickup)
        self.sensor_top_tolerance = config.getfloat('sensor_top_tolerance',
                                                    0.2, above=0.)
        self.closing_check = config.getboolean('closing_check', True)
        self.max_closing_error = config.getfloat('max_closing_error', 0.1,
                                                 above=0.)
        self.speed = config.getfloat('speed', 100., above=0.)
        self.z_speed = config.getfloat('z_speed', 10., above=0.)
        # State
        self.toolhead = None
        self.rnd = random.Random()
        self.dump_dir = None
        self.sweep_count = 0
        self.last_result = {}
        self.last_top_z = None
        self.running = False
        printer.register_event_handler("klippy:connect", self._handle_connect)
        for cmd in ["INDX_TOOL_OFFSET_CALIBRATE", "INDX_TOOL_OFFSET_MEASURE"]:
            self.gcode.register_command(
                cmd, getattr(self, "cmd_" + cmd),
                desc=getattr(self, "cmd_" + cmd + "_help"))
        self.gcode.register_command("G427", self.cmd_G427,
                                    desc=self.cmd_G427_help)
    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object('toolhead')
    def _is_near_nominal(self, position):
        return all([abs(p - n) <= self.sensor_position_error
                    for p, n in zip(position, self.nominal_sensor_position)])

    # Helpers
    def _error(self, msg):
        return self.printer.command_error(msg)
    def _move(self, x=None, y=None, z=None, speed=None):
        if speed is None:
            speed = self.speed if z is None else self.z_speed
        self.toolhead.manual_move([x, y, z], speed)
    def _axis_limits(self):
        status = self.toolhead.get_kinematics().get_status(
            self.reactor.monotonic())
        return status['axis_minimum'], status['axis_maximum']
    def _get_probe(self):
        pprobe = self.printer.lookup_object('probe', None)
        if pprobe is None:
            raise self._error("%s needs a probe ([load_cell_probe])"
                              % (self.name,))
        return pprobe
    # Probe downwards from where the tool head is - returns the height
    # of the tool head at which the nozzle touches
    def _probe(self, samples=1):
        gcmd = self.gcode.create_gcode_command(
            "PROBE", "PROBE", {'SAMPLES': "%d" % (samples,)})
        session = self._get_probe().start_probe_session(gcmd)
        try:
            session.run_probe(gcmd)
            bed_z = session.pull_probed_results()[0].bed_z
        except self.printer.command_error:
            # (a failed measurement is repeated: the session must not
            # stay open until the command ends)
            try:
                session.end_probe_session()
            except Exception:
                logging.exception("indx_tool_offset: end of probe session")
            raise
        session.end_probe_session()
        return bed_z - self.changer.applied_offset[2]

    # Temperatures
    def _get_fan(self):
        return self.printer.lookup_object('fan', None)
    # Heat (or cool) the nozzle for probing. Heating ends when the
    # temperature gets to the target, without a wait for it to settle,
    # as in the firmware.
    def _wait_temp(self, reached, timeout=None, heating=False):
        heater = self.changer.heater
        end = None
        if timeout is not None:
            end = self.reactor.monotonic() + timeout
        while 1:
            now = self.reactor.monotonic()
            if self.printer.is_shutdown():
                raise self._error("Printer is shutdown")
            soft_cancel.check_abort(self.printer)
            temp, target = heater.get_temp(now)
            if reached(temp):
                return True
            if heating and not target:
                # (a lost nozzle, for one - and this wait holds up what
                # has to be done about it)
                raise self._error("The INDX head's heater was turned off while"
                                  " the nozzle was heating")
            if end is not None and now > end:
                return False
            self.reactor.pause(now + 0.25)
    def _reach_probing_temp(self):
        heater = self.changer.heater
        target = self.probing_temp
        if not target:
            return
        pheaters = self.printer.lookup_object('heaters')
        pheaters.set_temperature(heater, target)
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        temp = heater.get_temp(self.reactor.monotonic())[0]
        if temp < target:
            near_since = [None]
            def heated(temp):
                now = self.reactor.monotonic()
                if temp < target - TEMP_WINDOW:
                    near_since[0] = None
                elif near_since[0] is None:
                    near_since[0] = now
                return (temp >= target
                        or (near_since[0] is not None
                            and now >= near_since[0] + TEMP_RESIDENCY_TIME))
            self._wait_temp(heated, heating=True)
            return
        if temp <= target + TEMP_TOLERANCE:
            return
        # Too hot: wait, with the print fan to speed it up
        fan = self._get_fan()
        fan_speed = None
        if fan is not None:
            fan_speed = fan.get_status(self.reactor.monotonic())['speed']
            fan.fan.set_speed_from_command(1.)
        try:
            if not self._wait_temp(lambda t: t <= target + TEMP_TOLERANCE,
                                   COOLDOWN_TIMEOUT):
                raise self._error("The nozzle isn't cooling down to %.0fC"
                                  % (target,))
        finally:
            if fan is not None and not self.printer.is_shutdown():
                fan.fan.set_speed_from_command(fan_speed)

    # One sweep over the coil: forth and back at two speeds. Returns
    # the (position along the sweep, confidence) of the coil.
    def _sweep(self, along_x, center, cross_pos, half_width):
        toolhead = self.toolhead
        axis = 0 if along_x else 1
        start, end = [None, None, None], [None, None, None]
        start[axis], end[axis] = center - half_width, center + half_width
        start[1 - axis] = end[1 - axis] = cross_pos
        toolhead.manual_move(start, self.speed)
        toolhead.wait_moves()
        max_accel = toolhead.get_max_velocity()[1]
        accel = min(max_accel, self.sweep_accel)
        profile = tool_offset_sweep.SweepProfile(
            self.sweep_rest_time, accel, self.sweep_speed, self.sweep_speed2,
            2. * half_width)
        sensor = self.sensor
        sensor.start_capture()
        toolhead.set_max_velocities(None, accel, None, None)
        try:
            toolhead.dwell(profile.rest_time)
            start_time = toolhead.get_last_move_time() - profile.rest_time
            for target, speed in ((end, self.sweep_speed),
                                  (start, self.sweep_speed),
                                  (end, self.sweep_speed2),
                                  (start, self.sweep_speed2)):
                toolhead.manual_move(target, speed)
                toolhead.dwell(profile.rest_time)
        finally:
            toolhead.set_max_velocities(None, max_accel, None, None)
        end_time = start_time + profile.total_time + CAPTURE_TAIL
        toolhead.wait_moves()
        sensor.wait_capture(end_time)
        try:
            samples, dt, first_time = sensor.finish_capture()
        except self.printer.command_error as e:
            logging.info("%s: sweep failed: %s", self.name, str(e))
            raise tool_offset_sweep.SweepError(str(e))
        if dt <= 0.:
            raise tool_offset_sweep.SweepError(
                "The sample period of the sensor is not known")
        # The samples of the sweep
        first = max(0, int(math.ceil((start_time - first_time) / dt)))
        last = int((end_time - first_time) / dt)
        raw = samples[first:last]
        start_offset = first_time + first * dt - start_time
        table = self._get_motion(axis, start[axis], start_time, profile)
        self.sweep_count += 1
        if self.dump_dir is not None:
            self._dump_sweep(along_x, center, cross_pos, half_width, profile,
                             dt, start_offset, raw, table)
        res = tool_offset_sweep.analyze_sweep(
            raw, dt, profile, start_offset, self.trim_fraction, table)
        logging.info(
            "%s: sweep %d along %s at %.3f: %d samples every %.6fs,"
            " %s motion, position %.4f, confidence %.3f, delay %.4f",
            self.name, self.sweep_count, "XY"[axis], cross_pos, len(raw), dt,
            "ideal" if table is None else "planned", res['position'],
            res['confidence'], res['delay'])
        return res['position'], res['confidence']
    # The motion as it was planned: how far the tool head is from the
    # start of the sweep, every millisecond
    def _get_motion(self, axis, start_pos, start_time, profile):
        duration = profile.total_time
        motion_report = self.printer.lookup_object('motion_report', None)
        dtrapq = None
        if motion_report is not None:
            dtrapq = motion_report.dtrapqs.get('toolhead')
        if dtrapq is None:
            return None
        # (the moves are only there as long as the buffers they are in)
        data, cdata = dtrapq.extract_trapq(start_time, start_time + duration)
        if axis:
            moves = [(m.print_time, m.move_t, m.start_v, m.accel, m.start_y,
                      m.y_r) for m in data]
        else:
            moves = [(m.print_time, m.move_t, m.start_v, m.accel, m.start_x,
                      m.x_r) for m in data]
        del data, cdata
        if not moves:
            return None
        freq = tool_offset_sweep.TABLE_FREQ
        table = []
        index = 0
        pos = 0.
        for i in range(int(duration * freq)):
            t = start_time + (i + 1) / freq
            while index < len(moves) - 1 and moves[index + 1][0] <= t:
                index += 1
            move_start, move_t, start_v, accel, start, direction = moves[index]
            if t >= move_start:
                move_time = min(move_t, t - move_start)
                dist = (start_v + .5 * accel * move_time) * move_time
                pos = start + direction * dist - start_pos
            table.append(pos)
        # All four passes have to be in it
        path = sum([abs(b - a) for a, b in zip(table, table[1:])])
        if abs(path - 4. * profile.distance) > 0.05:
            logging.info("%s: the planned motion of the sweep is not complete"
                         " (%.3fmm of %.3fmm)", self.name, path,
                         4. * profile.distance)
            return None
        return table
    def _dump_sweep(self, along_x, center, cross_pos, half_width, profile,
                    dt, start_offset, raw, table):
        filename = os.path.join(self.dump_dir, "tool_offset_sweep_%s_%03d.csv"
                                % (time.strftime("%Y%m%d_%H%M%S"),
                                   self.sweep_count))
        try:
            with open(filename, "w") as f:
                f.write("#axis=%s center=%.4f cross_pos=%.4f half_width=%.4f"
                        " rest_time=%.4f accel=%.1f speed1=%.3f speed2=%.3f"
                        " dt=%.9f start_offset=%.6f\n" % (
                            "x" if along_x else "y", center, cross_pos,
                            half_width, profile.rest_time, profile.accel,
                            profile.speed1, profile.speed2, dt, start_offset))
                f.write("#time,sample,position\n")
                for i, value in enumerate(raw):
                    t = start_offset + i * dt
                    pos = ""
                    if table:
                        index = int(t * tool_offset_sweep.TABLE_FREQ) - 1
                        pos = "%.4f" % (table[max(0, min(index,
                                                         len(table) - 1))],)
                    f.write("%.6f,%d,%s\n" % (t, value, pos))
        except IOError as e:
            logging.info("%s: unable to write %s: %s", self.name, filename,
                         str(e))

    # Where is the nozzle that is in the head? Returns its (x, y)
    # relative to the tool head, the sensor being where it is thought
    # to be.
    # The top of the sensor under the nozzle. A result that is not
    # where the top was the last time is probed again, and counts once
    # two probes in a row agree.
    def _probe_top(self, safe_z):
        tops = []
        for attempt in range(1 + TOP_RETRIES):
            try:
                top_z = self._probe()
            except self.printer.command_error:
                if not self.printer.is_shutdown():
                    self._move(z=safe_z)
                raise
            known = tops[-1:]
            if self.last_top_z is not None:
                known.append(self.last_top_z)
            if [k for k in known
                if abs(top_z - k) <= self.sensor_top_tolerance]:
                self.last_top_z = top_z
                return top_z
            if known:
                self.gcode.respond_info(
                    "The top of the tool offset sensor was probed at z=%.3f,"
                    " not at %.3f as before. Probing it again."
                    % (top_z, known[-1]))
            tops.append(top_z)
            self._move(z=safe_z)
        raise self._error(
            "The top of the tool offset sensor was probed at %s, and no two"
            " probes agree (sensor_top_tolerance: %.2fmm)"
            % (", ".join(["%.3f" % (t,) for t in tops]),
               self.sensor_top_tolerance))
    # A nozzle that was just picked, made ready to be measured (after it
    # was heated, if it is: filament that is cold in the nozzle holds
    # the motor back)
    def _settle_picked(self):
        if self.changer.tighten_lock() and self.pick_settle_time:
            self.toolhead.dwell(self.pick_settle_time)
    def _measure_xy(self, seed=(0., 0.)):
        toolhead = self.toolhead
        heater = self.changer.heater
        if self.printer.get_start_args().get('debugoutput') is not None:
            return (0., 0.)
        now = self.reactor.monotonic()
        temp = heater.get_temp(now)[0]
        if temp > self.max_safe_temp:
            raise self._error("The nozzle is too hot for the tool offset"
                              " sensor (%.0fC, at most %.0fC)"
                              % (temp, self.max_safe_temp))
        self.sensor.wait_ready()
        axis_min, axis_max = self._axis_limits()
        coil = self.sensor_position
        # The top of the sensor
        pos = toolhead.get_position()
        travel_z = self.sensor_z + self.travel_z_height
        safe_z = self.sensor_z + self.safe_z_height
        if pos[2] < travel_z:
            self._move(z=travel_z)
        # (the sensor is in front of the waste bin: from the cleaner, or
        # from its exit, the straight line to it is through the bin's
        # wall or past its front corner - as to the last dock)
        self.changer._clear_bin(coil[0])
        self._move(x=coil[0], y=coil[1] + self.probe_y_shift)
        self._move(z=safe_z)
        top_z = self._probe_top(safe_z)
        self._move(z=top_z + self.sensing_z)
        scan, delta = tool_offset_sweep.plan_scan(
            self._sweep, coil, self.sweep_sizes, axis_min, axis_max,
            self.bed_edge_x, seed)
        # Heaters disturb the sensor
        pheaters = self.printer.lookup_object('heaters')
        heaters = [heater]
        bed = self.printer.lookup_object('heater_bed', None)
        if bed is not None:
            heaters.append(bed.heater)
        targets = [h.get_temp(now)[1] for h in heaters]
        try:
            for h in heaters:
                pheaters.set_temperature(h, 0.)
            self.sensor.start()
            try:
                x, y = scan.run()
            except tool_offset_sweep.ScanError as e:
                msg = ("The tool offset sensor can't find the nozzle (%s after"
                       " %d sweeps)" % (str(e), scan.scans))
                if scan.last_error is not None:
                    msg += ". The last sweep failed: %s" % (scan.last_error,)
                raise self._error(msg)
        finally:
            if not self.printer.is_shutdown():
                self.sensor.stop()
                if not soft_cancel.is_aborting(self.printer):
                    for h, target in zip(heaters, targets):
                        pheaters.set_temperature(h, target)
                self._move(z=safe_z)
        return x - delta[0], y - delta[1]

    # Where a step of the Z probing line is: (x, y), and how far that is
    # along the line from its start.  The jitter moves a point along the
    # line and nowhere else, and a point that would leave the travel of
    # the machine is kept on the line as well: the nozzles are compared
    # by where the first one puts the bed along that line, and a bed
    # that is tilted across it would show as a difference in height.
    def _line_point(self, step, steps, jitter):
        axis_min, axis_max = self._axis_limits()
        start, end = self.z_probe_start, self.z_probe_end
        length = math.hypot(end[0] - start[0], end[1] - start[1])
        unit = [(end[axis] - start[axis]) / length for axis in range(2)]
        along = (length * step / float(steps)
                 + self.rnd.uniform(-jitter, jitter))
        for axis in range(2):
            if abs(unit[axis]) < 1e-9:
                continue
            limits = sorted([(axis_min[axis] - start[axis]) / unit[axis],
                             (axis_max[axis] - start[axis]) / unit[axis]])
            along = max(limits[0], min(limits[1], along))
        # (a point at a limit, worked out from its place on the line, may
        # come out past it by a rounding error, and the move is refused)
        pos = [max(axis_min[axis], min(axis_max[axis],
                                       start[axis] + unit[axis] * along))
               for axis in range(2)]
        return pos, along
    # Z: probe the bed at the place of a step on the line.  Returns how
    # far along the line that was, and where the bed is there.
    def _probe_bed(self, step, steps, jitter, samples):
        pos, along = self._line_point(step, steps, jitter)
        if self.toolhead.get_position()[2] < self.z_probe_height:
            self._move(z=self.z_probe_height)
        # (a tool that was in the head already, and is not cleaned, may
        # come from inside the waste bin: not through its wall)
        self.changer._clear_bin(pos[0])
        self._move(x=pos[0], y=pos[1])
        self._move(z=self.z_probe_height)
        try:
            z = self._probe(samples)
        finally:
            if not self.printer.is_shutdown():
                self._move(z=self.z_probe_height)
        return along, z
    def _measure_tool(self, tool, step, state):
        self._reach_probing_temp()
        self._settle_picked()
        z = None
        if state['measure_z']:
            steps, jitter = len(state['tools']), state['jitter']
            samples = state['samples']
            along, measured = self._probe_bed(step, steps, jitter, samples)
            if not step:
                # The reference: where the bed is along the line
                state['line'] = ((along, measured),
                                 self._probe_bed(steps, steps, jitter,
                                                 samples))
                z = 0.
            else:
                (a0, z0), (a1, z1) = state['line']
                if abs(a1 - a0) < 1.:
                    raise self._error("The ends of the Z probing line are"
                                      " too close")
                expected = z0 + (z1 - z0) * (along - a0) / (a1 - a0)
                z = expected - measured
        seed = state['previous'][tool][:2]
        if not state['measure_xy']:
            # X and Y stay what they were
            return seed[0], seed[1], z
        x, y = self._measure_xy(seed)
        return x, y, z

    # Pick a tool and measure it with 'measure' (as often as
    # tool_retries allows). While it is measured the nozzle counts as
    # being at 'start' relative to the tool head.
    def _with_tool(self, tool, start, clean, measure):
        changer = self.changer
        changer.set_tool_offset(tool, start, save=False)
        changer._change_tool(tool, xy_return=False)
        now = self.reactor.monotonic()
        target = changer.heater.get_temp(now)[1]
        try:
            if clean:
                # What sticks to a nozzle is measured with it
                self.printer.lookup_object(
                    'indx_nozzle_cleaner').prepare_for_probing(tool)
            for attempt in range(1 + self.tool_retries):
                try:
                    return measure()
                except self.printer.command_error as e:
                    if getattr(e, 'is_asked', False):
                        raise
                    if (attempt >= self.tool_retries
                        or self.printer.is_shutdown()
                        or soft_cancel.is_aborting(self.printer)):
                        raise self._error("Tool %d: %s" % (tool, str(e)))
                    self.gcode.respond_info(
                        "Tool %d: %s\nMeasuring it again." % (tool, str(e)))
        finally:
            # (a heater that was turned off meanwhile stays off)
            now = self.reactor.monotonic()
            if (not self.printer.is_shutdown()
                and changer.heater.get_temp(now)[1]):
                self.printer.lookup_object('heaters').set_temperature(
                    changer.heater, target)
    # One pass over all tools. Returns the offsets {tool: (x, y, z)}
    # (z is None if it was not measured) or raises an error.
    def _run_pass(self, state):
        tools = state['tools']
        results = {}
        for step, tool in enumerate(tools):
            # While it is measured, a nozzle is where the tool head is
            # (in X and Y only if those are measured)
            start = (0., 0., 0.)
            if not state['measure_xy']:
                start = tuple(state['previous'][tool][:2]) + (0.,)
            results[tool] = self._with_tool(
                tool, start, state['clean'],
                lambda: self._measure_tool(tool, step, state))
            if state['measure_xy']:
                self.gcode.respond_info(
                    "Tool %d: x=%.3f y=%.3f%s" % (
                        (tool,) + results[tool][:2]
                        + ("" if results[tool][2] is None
                           else " z=%.3f" % (results[tool][2],),)))
            else:
                self.gcode.respond_info("Tool %d: z=%.3f"
                                        % (tool, results[tool][2]))
        return results
    # The first tool once more, picked anew after the last one. Its two
    # measurements differ by how well a nozzle seats twice, and by what
    # moved in between: a machine that warms up, a sensor that is loose,
    # steps that were lost. Returns None if it is fine, else what is
    # wrong.
    def _check_closing(self, results, state):
        tool = state['tools'][0]
        def measure():
            self._reach_probing_temp()
            self._settle_picked()
            return self._measure_xy(state['previous'][tool][:2])
        # (not cleaned a second time: plastic on a nozzle is nothing to
        # the coil, and its Z is not measured again)
        x, y = self._with_tool(tool, (0., 0., 0.), False, measure)
        error = (x - results[tool][0], y - results[tool][1])
        state['closing'] = error
        self.gcode.respond_info(
            "Tool %d measured again: x=%.3f y=%.3f (%.3f, %.3fmm from its"
            " first measurement)" % ((tool, x, y) + error))
        if max([abs(e) for e in error]) <= self.max_closing_error:
            return None
        return ("Tool %d is %.2f, %.2fmm from where it was measured at the"
                " start (at most %.2fmm is allowed). The machine or the tool"
                " offset sensor moved during the calibration, or the nozzle"
                " doesn't seat the same way every time."
                % ((tool,) + error + (self.max_closing_error,)))
    # Check what a pass found. Returns None if it is fine, else what
    # is wrong with it.
    def _check_pass(self, results, measure_z, measure_xy=True):
        tools = sorted(results)
        if len(tools) < 2:
            return None
        def spread(tool_list, axis):
            values = [results[t][axis] for t in tool_list]
            return max(values) - min(values)
        xy_spread = 0.
        if measure_xy:
            xy_spread = max(spread(tools, 0), spread(tools, 1))
        if xy_spread > self.max_xy_spread:
            msg = ("The nozzles are %.2fmm apart (at most %.2fmm is allowed)"
                   % (xy_spread, self.max_xy_spread))
            if len(tools) >= 3:
                # The one that the others are closest without
                rest = [(max(spread([o for o in tools if o != t], 0),
                             spread([o for o in tools if o != t], 1)), t)
                        for t in tools]
                msg += ". Tool %d is the furthest off" % (min(rest)[1],)
            return msg + ". Check that the nozzles are clean and seated."
        average = [sum([results[t][axis] for t in tools]) / len(tools)
                   for axis in range(2)]
        if (measure_xy
            and max([abs(a) for a in average]) > self.sensor_position_error):
            return ("The tool offset sensor is %.2f, %.2fmm from where it is"
                    " expected (at most %.2fmm is allowed)"
                    % (-average[0], -average[1], self.sensor_position_error))
        if measure_z and spread(tools, 2) > self.max_z_spread:
            return ("The nozzles are %.2fmm apart in Z (at most %.2fmm is"
                    " allowed). Check that the nozzles are clean and seated."
                    % (spread(tools, 2), self.max_z_spread))
        return None
    # Returns by how much the X and Y offsets of the tools that were
    # not measured were moved (with the place of the sensor)
    def _apply(self, results, state):
        changer = self.changer
        tools = sorted(results)
        previous = state['previous']
        shift = [0., 0.]
        reference = state.get('reference')
        if reference is not None:
            # Some tools are measured against one that keeps what it
            # has: what that one is off by today (the home, the sensor,
            # the warmth of the printer) is what all of them are off by
            if state['measure_xy']:
                shift = [results[reference][axis] - previous[reference][axis]
                         for axis in range(2)]
            z_base = previous[reference][2]
            # (a tool has no offsets while it is measured: the
            # reference gets back the ones it had)
            changer.set_tool_offset(reference, previous[reference],
                                    save=False)
            for tool in tools:
                if tool == reference:
                    continue
                x, y, z = previous[tool]
                new_x, new_y, new_z = results[tool]
                if state['measure_xy']:
                    x, y = new_x - shift[0], new_y - shift[1]
                if new_z is not None:
                    z = z_base + new_z
                changer.set_tool_offset(tool, (x, y, z))
            return (0., 0.)
        if len(tools) >= 2 and state['measure_xy']:
            average = [sum([results[t][axis] for t in tools]) / len(tools)
                       for axis in range(2)]
            if max([abs(a) for a in average]) > self.sensor_position_update:
                # The sensor is not where it was thought to be. What
                # is common to all nozzles is put down to the sensor.
                shift = average
                self.sensor_position = tuple([
                    p - a for p, a in zip(self.sensor_position, average)])
                configfile = self.printer.lookup_object('configfile')
                configfile.set(self.name, 'calibrated_sensor_position',
                               "%.3f, %.3f" % self.sensor_position)
                self.gcode.respond_info(
                    "The tool offset sensor is at x=%.3f y=%.3f"
                    % self.sensor_position)
        # Z is relative to the first tool, which keeps what it had
        z_base = previous[state['tools'][0]][2]
        for tool in range(changer.tool_count):
            x, y, z = previous[tool]
            if tool in results:
                x, y, new_z = results[tool]
                if new_z is not None:
                    z = z_base + new_z
            elif not shift[0] and not shift[1]:
                continue
            changer.set_tool_offset(tool, (x - shift[0], y - shift[1], z))
        return tuple(shift)
    # The tool that the others are measured against keeps what it has: the
    # reference its offsets, and without one the first tool its Z.  After
    # its nozzle was changed ([indx_nozzles] has noted that) those are of
    # the nozzle before: the others would end as far off the tools that are
    # not measured as the two nozzles differ, and count as measured.
    # (Offsets that only differ from the last measurement are no reason:
    # after a restart without SAVE_CONFIG a tool has older ones of the same
    # nozzle, and what a start macro measures at every print is never
    # saved.  And with no tool up to date besides those of the list there
    # is nothing better to measure against: all of them then count from
    # this one.)
    def _check_base(self, tools, measure_z, reference):
        nozzles = self.printer.lookup_object('indx_nozzles', None)
        base = reference
        if base is None and measure_z and len(tools) >= 2:
            base = tools[0]
        if (nozzles is None or base is None
            or not nozzles.is_changed(base, xy=reference is not None)):
            return
        if not [t for t, dock in enumerate(self.changer.docks)
                if dock is not None and t not in tools
                and not nozzles.is_stale(t)]:
            return
        raise self._error(
            "Tool %d keeps its %s in this calibration, and the other tools are"
            " measured against it, but its own offsets aren't up to date"
            " (QUERY_NOZZLES says why). Run INDX_TOOL_OFFSET_CALIBRATE STALE=1"
            " instead, which measures such tools against one that is up to"
            " date, or name one with REFERENCE=<n>."
            % (base, "Z offset" if reference is None else "offsets"))
    # reference: a tool that keeps its offsets, and that the others are
    # measured against (it is measured first)
    def _calibrate(self, tools, measure_z, jitter, samples, clean=None,
                   measure_xy=True, closing=False, reference=None):
        changer = self.changer
        if reference is not None:
            tools = [reference] + [t for t in tools if t != reference]
            if len(tools) < 2:
                raise self._error(
                    "Tool %d is the reference, so there's no other tool to"
                    " measure against it" % (reference,))
        if self.running:
            raise self._error("A tool offset calibration is running")
        if measure_xy and self.sensor is None:
            raise self._error(
                "Measuring X and Y needs a [tool_offset_sensor]"
                " (INDX_TOOL_OFFSET_CALIBRATE XY=0 measures only Z)")
        if not measure_xy and (not measure_z or len(tools) < 2):
            raise self._error(
                "Without X and Y, only Z is left to measure, and Z is the"
                " difference between two or more tools")
        self._check_base(tools, measure_z, reference)
        cleaner = self.printer.lookup_object('indx_nozzle_cleaner', None)
        if clean is None:
            clean = cleaner is not None and cleaner.clean_before_measuring
        elif clean and cleaner is None:
            raise self._error("Cleaning the nozzles needs an"
                              " [indx_nozzle_cleaner]")
        changer._check_usable()
        for tool in tools:
            changer._get_dock(tool)
        if 'z' not in changer._homed_axes():
            raise self._error("Must home Z first")
        changer._ensure_xy_homed()
        if (measure_xy
            and self.printer.get_start_args().get('debugoutput') is None):
            self.sensor.wait_ready()
        if len(tools) < 2:
            measure_z = False
        closing = closing and measure_xy and len(tools) >= 2
        state = {'tools': tools, 'measure_z': measure_z, 'jitter': jitter,
                 'samples': samples, 'previous': list(changer.offsets),
                 'clean': bool(clean), 'measure_xy': measure_xy,
                 'closing': None, 'reference': reference}
        original_tool = changer.tool
        self.running = True
        try:
            for attempt in range(1 + self.pass_retries):
                results = self._run_pass(state)
                problem = self._check_pass(results, measure_z, measure_xy)
                if problem is None and closing:
                    problem = self._check_closing(results, state)
                if problem is None:
                    break
                if attempt >= self.pass_retries:
                    raise self._error(problem)
                self.gcode.respond_info("%s\nMeasuring all tools again."
                                        % (problem,))
        except self.printer.command_error:
            if not self.printer.is_shutdown():
                # Nothing is kept of a calibration that failed
                for tool in tools:
                    changer.set_tool_offset(tool, state['previous'][tool],
                                            save=False)
                self._raise_z()
                self._park_head_after_error()
            raise
        finally:
            self.running = False
        shift = self._apply(results, state)
        self.last_result = {
            'tools': list(tools),
            'offsets': [list(changer.offsets[t]) for t in tools],
            'sensor_position': list(self.sensor_position),
            'reference': reference}
        # For what keeps track of which offsets are up to date
        # (indx_nozzles.py): the tools whose offsets were measured, in
        # which axes, and what the others were moved by.  (If that can't be
        # kept, the head is parked and the offsets are told all the same)
        failed = None
        try:
            self.printer.send_event(
                "indx_tool_offset:calibrated",
                [t for t in tools if t != reference], measure_xy,
                bool(measure_z and len(tools) >= 2), shift)
        except self.printer.command_error as e:
            failed = e
        if state['closing'] is not None:
            self.last_result['closing'] = list(state['closing'])
        try:
            changer._change_tool(original_tool, xy_return=False)
        except self.printer.command_error as e:
            failed = failed or e
        self._park_head()
        lines = ["Tool offsets:"]
        for tool in tools:
            lines.append("tool %d: %.3f, %.3f, %.3f"
                         % ((tool,) + changer.offsets[tool]))
        lines.append("The SAVE_CONFIG command will update the printer config"
                     " file and restart the printer.")
        self.gcode.respond_info("\n".join(lines))
        if failed is not None:
            raise failed
    def _raise_z(self):
        pos = self.toolhead.get_position()
        max_z = self._axis_limits()[1][2]
        z = min(max_z, pos[2] + FAILURE_Z_RAISE)
        if z > pos[2]:
            try:
                self._move(z=z)
            except self.printer.command_error:
                logging.exception("%s: unable to raise Z", self.name)
    # Leave the head where a home may start (see end_position): up,
    # then along X at the Y that it has - the line in front of the docks
    # and the sensor is free - and only then in Y, not across what
    # stands beside the bed.  A nozzle whose cleaning failed is in the
    # waste bin, with the wall of the bin beside it however far the bed
    # is down: it leaves by the cleaner's way out first.  (If that fails
    # the head stays there: nothing is moved sideways after it.)
    def _park_head(self):
        if self.printer.is_shutdown():
            return
        changer = self.changer
        homed_axes = changer._homed_axes()
        if [a for a in "xyz" if a not in homed_axes]:
            return
        pos = self.toolhead.get_position()
        fronts = [dock[1] + changer.safe_y_offset
                  for dock in changer.docks if dock is not None]
        if fronts and pos[1] < min(fronts) - DOCK_FRONT_MARGIN:
            # (a tool change that failed in a dock: only the tool
            # changer knows the way out)
            self.gcode.respond_info(
                "The tool head is in a dock (Y%.1f) and will stay there. Don't"
                " home from here." % (pos[1],))
            return
        axis_min, axis_max = self._axis_limits()
        end = self.end_position
        if end is None:
            end = [(axis_min[axis] + axis_max[axis]) / 2.
                   for axis in range(2)]
        travel_z = min(axis_max[2], self.sensor_z + self.travel_z_height)
        if pos[2] < travel_z:
            self._move(z=travel_z)
        changer._clear_bin(end[0])
        self._move(x=end[0])
        self._move(y=end[1])
    # ... after a failure: what went wrong is what is reported
    def _park_head_after_error(self):
        try:
            self._park_head()
        except self.printer.command_error:
            logging.exception("%s: unable to move the tool head away",
                              self.name)
    def _parse_tools(self, gcmd):
        changer = self.changer
        text = gcmd.get('TOOLS', None)
        if text is None:
            tools = [t for t, dock in enumerate(changer.docks)
                     if dock is not None]
            if not tools:
                raise gcmd.error("No dock is calibrated")
            return tools
        try:
            tools = [int(t) for t in text.split(',')]
        except ValueError:
            raise gcmd.error("Unable to parse TOOLS=%s" % (text,))
        if (not tools or len(set(tools)) != len(tools) or min(tools) < 0
            or max(tools) >= changer.tool_count):
            raise gcmd.error("Invalid TOOLS=%s" % (text,))
        return tools
    def _set_dump(self, gcmd):
        self.dump_dir = None
        if gcmd.get_int('DUMP', 0):
            self.dump_dir = "/tmp"
    cmd_INDX_TOOL_OFFSET_CALIBRATE_help = (
        "Measure the nozzle offsets of the INDX tools")
    def cmd_INDX_TOOL_OFFSET_CALIBRATE(self, gcmd):
        tools = self._parse_tools(gcmd)
        measure_z = bool(gcmd.get_int('Z', self.measure_z, minval=0,
                                      maxval=1))
        jitter = gcmd.get_float('JITTER', self.probe_jitter, minval=0.,
                                maxval=5.)
        samples = gcmd.get_int('SAMPLES', self.probe_samples, minval=1)
        clean = gcmd.get_int('CLEAN', None, minval=0, maxval=1)
        # X and Y take the sensor; Z alone is measured without it
        measure_xy = bool(gcmd.get_int('XY', int(self.sensor is not None),
                                       minval=0, maxval=1))
        closing = bool(gcmd.get_int('CLOSE', int(self.closing_check),
                                    minval=0, maxval=1))
        self._set_dump(gcmd)
        reference = gcmd.get_int('REFERENCE', None, minval=0,
                                 maxval=self.changer.tool_count - 1)
        if gcmd.get_int('STALE', 0, minval=0, maxval=1):
            tools, reference = self._stale_tools(gcmd, tools, reference)
            if not tools:
                gcmd.respond_info("The offsets of these tools were all"
                                  " measured with the nozzles they have now")
                return
        self._calibrate(tools, measure_z, jitter, samples, clean, measure_xy,
                        closing, reference)
    # The tools among these whose nozzle was changed since their offsets
    # were measured ([indx_nozzles]), and a tool to measure them against
    def _stale_tools(self, gcmd, tools, reference):
        nozzles = self.printer.lookup_object('indx_nozzles', None)
        if nozzles is None:
            raise gcmd.error("STALE=1 needs [indx_nozzles], which keeps track"
                             " of nozzle changes")
        stale = [t for t in tools if nozzles.is_stale(t)]
        if not stale:
            return [], None
        if reference is None:
            changer = self.changer
            fresh = [t for t, dock in enumerate(changer.docks)
                     if dock is not None and not nozzles.is_stale(t)]
            if fresh:
                reference = fresh[0]
        elif nozzles.is_stale(reference):
            raise gcmd.error("Tool %d can't be the reference because its own"
                             " nozzle has been changed since its offsets were"
                             " measured" % (reference,))
        return stale, reference
    cmd_G427_help = "Measure the nozzle offsets of the INDX tools"
    def cmd_G427(self, gcmd):
        # As in Prusa's firmware: R - move each Z probe by up to this
        # many mm at random, P - number of probes per point.  Without a
        # sensor it measures Z alone, as INDX_TOOL_OFFSET_CALIBRATE does
        jitter = gcmd.get_float('R', self.probe_jitter, minval=0., maxval=5.)
        samples = gcmd.get_int('P', self.probe_samples, minval=1)
        self.dump_dir = None
        self._calibrate(self._parse_tools(gcmd), self.measure_z, jitter,
                        samples, measure_xy=self.sensor is not None)
    cmd_INDX_TOOL_OFFSET_MEASURE_help = (
        "Report where the nozzle in the INDX head is (doesn't change any"
        " offsets)")
    def cmd_INDX_TOOL_OFFSET_MEASURE(self, gcmd):
        changer = self.changer
        if self.running:
            raise gcmd.error("A tool offset calibration is running")
        changer._check_usable()
        if not changer.get_held_tool()[0]:
            raise gcmd.error("There is no nozzle in the INDX head")
        if self.sensor is None:
            raise gcmd.error("There is no [tool_offset_sensor]")
        homed_axes = changer._homed_axes()
        if [a for a in "xyz" if a not in homed_axes]:
            raise gcmd.error("Must home first")
        # Several measurements say how well one repeats: of the nozzle
        # as it sits (the sensor and the motion), or with REPICK=1 each
        # after the tool was parked and picked again (the seat as well)
        repeat = gcmd.get_int('REPEAT', 1, minval=1, maxval=50)
        repick = bool(gcmd.get_int('REPICK', 0, minval=0, maxval=1))
        tool = changer.get_held_tool()[1]
        if repick and repeat > 1:
            if tool is None:
                raise gcmd.error("The printer doesn't know which nozzle is in"
                                 " the INDX head")
            changer._get_dock(tool)
        self._set_dump(gcmd)
        self.toolhead.wait_moves()
        self.running = True
        samples = []
        try:
            for i in range(repeat):
                if repick and i:
                    changer._change_tool(None, xy_return=False)
                    changer._change_tool(tool, xy_return=False)
                # (every sample with the lock tight, the first one too:
                # a nozzle may have been picked just before the command)
                self._settle_picked()
                samples.append(self._measure_xy())
                if repeat > 1:
                    gcmd.respond_info("measurement %d of %d: x=%.3f y=%.3f"
                                      % ((i + 1, repeat) + samples[-1]))
        except self.printer.command_error:
            self._park_head_after_error()
            raise
        finally:
            self.running = False
        self._park_head()
        mean = [sum([s[axis] for s in samples]) / repeat for axis in range(2)]
        offset = changer.applied_offset
        msg = ("The nozzle is at x=%.3f y=%.3f relative to the tool head (its"
               " tool offset is x=%.3f y=%.3f)"
               % (mean[0], mean[1], offset[0], offset[1]))
        self.last_result = {'measured': mean}
        if repeat > 1:
            spread = [max([s[axis] for s in samples])
                      - min([s[axis] for s in samples]) for axis in range(2)]
            deviation = [math.sqrt(sum([(s[axis] - mean[axis])**2
                                        for s in samples]) / (repeat - 1))
                         for axis in range(2)]
            msg += ("\n%d measurements%s: %.3f, %.3fmm apart (standard"
                    " deviation %.3f, %.3fmm)"
                    % (repeat, ", each after a new pickup" if repick else "",
                       spread[0], spread[1], deviation[0], deviation[1]))
            self.last_result.update({
                'samples': [list(s) for s in samples], 'spread': spread,
                'deviation': deviation, 'repick': repick})
        gcmd.respond_info(msg)

    def get_status(self, eventtime):
        return {'running': self.running,
                'sensor_position': list(self.sensor_position),
                'last_result': self.last_result}

def load_config(config):
    return IndxToolOffset(config)
