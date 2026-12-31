# Self-test of a Core One with INDX: what the printer can tell of itself
# without moving and without heating
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# INDX_SELFTEST runs the checks one after the other, says what each found,
# and keeps the results for a screen to show (get_status).  A check that
# fails is no error of the command: the others still run.  Nothing here
# moves an axis or turns a heater on; the fans are run, each for some
# seconds.  The heaters have a test of their own (indx_heater_selftest.py),
# and the axes, the docks and the tools are what the calibration goes
# through (coreone/macros/calibration.cfg).
#
#   boards            the head, the extension board and the tool offset
#                     sensor are there and report no fault; the head gets
#                     its voltage, and the bus to it loses nothing
#   temperatures      every sensor reads something that can be true
#   load_cell         the load cell of the head delivers its samples, and
#                     is quiet while nothing touches the nozzle
#   filament_sensors  the sensors of the tools answer (one that is not
#                     calibrated yet is told, and is no fault)
#   fans              every fan turns when it is told to
import logging

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
CHECKS = ("boards", "temperatures", "load_cell", "filament_sensors", "fans")

POLL_TIME = 0.25
# A fan that has got to the speed that is asked of it runs on for this
# long: what is told then is about the speed that it runs at
FAN_SETTLE_TIME = 2.
# The head keeps the fan of the heat break off for this long before it
# tells if the fan turns (as indx_heater_selftest.py)
HEATBREAK_FAN_TIME = 3.
# Failed requests to the head that are nothing to tell of: some, and one
# in so many status reports
BUS_FAILURES_FEW = 5
BUS_FAILURE_SHARE = 0.001
# What the micro-controller counts of them, and what each says
BUS_FAILURES = (('bus_timeouts', "got no answer"),
                ('bus_bad_frames', "got a damaged answer"),
                ('bus_exceptions', "were refused"))
# What a sensor may read at most (C), by what it is
BOARD_MAX_TEMP = 90.
# The fans of the extension board, which has a tachometer for each of them
BOARD_FANS = ('chamber', 'filtration')

# (the texts of a check are shown by macros, as parameters of a g-code
# command: no semicolon in them, which would end the command there, and no
# double quote)
class CheckFailed(Exception):
    pass

class CheckSkipped(Exception):
    pass

class IndxSelftest:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.head = printer.load_object(config, 'indx_head')
        self.voltage_min = config.getfloat('voltage_min', 21., above=0.)
        self.voltage_max = config.getfloat('voltage_max', 26.,
                                           above=self.voltage_min)
        self.temp_min = config.getfloat('temp_min', 5.)
        self.chamber_max_temp = config.getfloat('chamber_max_temp', 80.,
                                                above=self.temp_min)
        # The load cell: for how long it is listened to, how far its
        # readings may be apart in that time (g), and how far its sample
        # rate may be off (a share of it)
        self.load_cell_time = config.getfloat('load_cell_time', 3.,
                                              above=0.)
        self.load_cell_noise = config.getfloat('load_cell_noise', 150.,
                                               above=0.)
        self.sample_rate_tolerance = config.getfloat(
            'sample_rate_tolerance', 0.1, above=0., below=1.)
        # The fans: how long one gets to come up to speed, and the speed
        # that each has to reach at full power (rpm; well below what they
        # run at on the first printer: 5900, 8500, 3400 and 5800)
        self.fan_time = config.getfloat('fan_time', 10., above=0.)
        self.fan_min_rpm = {
            'print': config.getfloat('print_fan_min_rpm', 3000., above=0.),
            'chamber': config.getfloat('chamber_fan_min_rpm', 4000.,
                                       above=0.),
            'filtration': config.getfloat('filtration_fan_min_rpm', 1500.,
                                          above=0.),
            'dock': config.getfloat('dock_fan_min_rpm', 3000., above=0.),
        }
        self.running = False
        self.results = {name: None for name in CHECKS}
        self.messages = {name: "" for name in CHECKS}
        gcode = printer.lookup_object('gcode')
        gcode.register_command("INDX_SELFTEST", self.cmd_INDX_SELFTEST,
                               desc=self.cmd_INDX_SELFTEST_help)
    def _pause(self, delay):
        self.reactor.pause(self.reactor.monotonic() + delay)
    def _is_fileoutput(self):
        return self.head.mcu.is_fileoutput()
    def _status(self, name):
        obj = self.printer.lookup_object(name, None)
        if obj is None:
            return None
        return obj.get_status(self.reactor.monotonic())

    # The checks.  Each returns what it found (a line of text), or raises
    # CheckFailed with what is wrong, or CheckSkipped with why it could
    # not be made.
    def check_boards(self):
        head = self.head
        status = head.get_status(self.reactor.monotonic())
        problems, found = [], []
        if status.get('state') != "ready":
            problems.append("the INDX head is not ready (%s)"
                            % (status.get('state'),))
        if status.get('latched_faults'):
            problems.append("the INDX head reports %s"
                            % (", ".join(status['latched_faults']),))
        voltage = status.get('voltage')
        if voltage is None:
            problems.append("the INDX head isn't reporting its voltage")
        elif not self.voltage_min <= voltage <= self.voltage_max:
            problems.append("the INDX head is getting %.1f V (it should be"
                            " %.0f to %.0f V)"
                            % (voltage, self.voltage_min, self.voltage_max))
        else:
            found.append("the head at %.1f V" % (voltage,))
        failures = [(status.get(key) or 0, text)
                    for key, text in BUS_FAILURES]
        failed = sum([count for count, text in failures])
        reports = status.get('status_reports', 0)
        if failed > max(BUS_FAILURES_FEW, BUS_FAILURE_SHARE * reports):
            problems.append(
                "%d of %d requests to the INDX head failed (%s)"
                % (failed, reports, ", ".join(["%d %s" % (count, text)
                                               for count, text in failures
                                               if count])))
        # The extension board and the sensor behind it are asked now.  What
        # their sections tell as their status is what the board said when
        # it was last asked: of the sensor that may be at the start of
        # klippy, and the board's section says "ready" from then on, also
        # of a board that has stopped answering since.
        extension = self.printer.lookup_object('stock_extension', None)
        if extension is not None:
            board = extension.read_status()
            if board is None:
                problems.append("the extension board can't be read (%s)"
                                % (extension.status_error,))
            elif not self._status('stock_extension').get('head_power'):
                problems.append("the extension board isn't powering the head")
            elif board.get('fan_power_fault'):
                problems.append("the extension board reports a problem with"
                                " the power of its fans")
            else:
                found.append("the extension board")
        sensor = self.printer.lookup_object('stock_tool_offset_sensor', None)
        if sensor is not None:
            state = sensor.get_state()
            if state != "ready":
                problems.append("the tool offset sensor is not ready (%s)"
                                % (state,))
            else:
                found.append("the tool offset sensor")
        if problems:
            raise CheckFailed(". ".join(problems))
        return ", ".join(found)
    def _temperatures(self):
        # (what it is, its reading, the most that can be true)
        head = self.head.get_status(self.reactor.monotonic())
        heater = getattr(self.head, 'heater', None)
        res = [("nozzle", head.get('nozzle_temp'),
                getattr(heater, 'max_temp', 320.)),
               ("head board", head.get('board_temp'), BOARD_MAX_TEMP)]
        bed = self.printer.lookup_object('heater_bed', None)
        if bed is not None:
            status = bed.get_status(self.reactor.monotonic())
            res.append(("bed", status.get('temperature'),
                        getattr(bed.heater, 'max_temp', 130.)))
        chamber = self.printer.lookup_object('temperature_sensor chamber',
                                             None)
        if chamber is not None:
            res.append(("chamber", self._chamber_temp(chamber),
                        self.chamber_max_temp))
        return res
    # The thermistor of the chamber hangs on the extension board, and its
    # sensor keeps the temperature that the board told last, also of a
    # board that has stopped answering: the board is asked now.  (Another
    # kind of sensor is one of a micro-controller, and klippy stops when
    # that is gone.)
    def _chamber_temp(self, chamber):
        extension = getattr(getattr(chamber, 'sensor', None), 'extension',
                            None)
        if extension is None:
            return chamber.get_status(self.reactor.monotonic()).get(
                'temperature')
        board = extension.read_status()
        return None if board is None else board['temperature']
    def check_temperatures(self):
        problems, found = [], []
        for what, temp, max_temp in self._temperatures():
            if temp is None:
                problems.append("the %s has no reading" % (what,))
            elif not self.temp_min <= temp <= max_temp:
                problems.append("the %s reads %.0fC, which can't be right"
                                " (%.0f to %.0fC is plausible)"
                                % (what, temp, self.temp_min,
                                            max_temp))
            else:
                found.append("%s %.0fC" % (what, temp))
        if problems:
            raise CheckFailed(". ".join(problems))
        return ", ".join(found)
    # (the samples themselves, as they arrive: what the load cell tells of
    # its force is an average over half a second, in which a spike is
    # gone, and it is still there when no sample comes any more)
    def _listen(self, load_cell, duration):
        samples, listening = [], [True]
        def on_samples(msg):
            if not listening[0]:
                return False
            samples.extend([(row[0], row[1]) for row in msg['data']])
            return True
        load_cell.add_client(on_samples)
        try:
            self._pause(duration)
        finally:
            listening[0] = False
        return samples
    def check_load_cell(self):
        probe = self.printer.lookup_object('load_cell_probe', None)
        load_cell = getattr(probe, '_load_cell', probe)
        if load_cell is None or not hasattr(load_cell, 'add_client'):
            raise CheckSkipped("this printer has no [load_cell_probe]")
        if self._is_fileoutput():
            raise CheckSkipped("no printer")
        status = self._status('load_cell_probe')
        if not status.get('is_calibrated', True):
            raise CheckFailed("the load cell is not calibrated")
        errors = (status.get('errors', 0), status.get('overflows', 0))
        samples = self._listen(load_cell, self.load_cell_time)
        forces = [force for time, force in samples]
        # (by the times of the samples: they come some at a time)
        span = samples[-1][0] - samples[0][0] if samples else 0.
        if self.printer.is_shutdown():
            raise CheckFailed("the printer is shut down")
        status = self._status('load_cell_probe')
        problems = []
        if (status.get('errors', 0), status.get('overflows', 0)) != errors:
            problems.append("the load cell lost samples during the check")
        rate = status.get('sample_rate')
        measured = (len(samples) - 1) / span if span > 0. else 0.
        if span < .5 * self.load_cell_time:
            problems.append("the load cell sent samples for only %.1f of %.0f"
                            " seconds" % (span, self.load_cell_time))
        else:
            if rate and abs(measured - rate) > (self.sample_rate_tolerance
                                                * rate):
                problems.append("the load cell sends %.0f samples a second"
                                " instead of %.0f" % (measured, rate))
            if max(forces) == min(forces):
                # (the last digits of a load cell that measures are never
                # still)
                problems.append("the load cell sent the same reading for"
                                " %.0f seconds: a load cell that works is"
                                " never perfectly still, so check the load"
                                " cell and its wiring" % (span,))
            elif max(forces) - min(forces) > self.load_cell_noise:
                problems.append("the load cell reading changes by %.0f g with"
                                " nothing touching the nozzle (at most %.0f g"
                                " is allowed)"
                                % (max(forces) - min(forces),
                                   self.load_cell_noise))
        if problems:
            raise CheckFailed(". ".join(problems))
        return ("%.0f samples a second, steady within %.0f g"
                % (measured, max(forces) - min(forces)))
    def check_filament_sensors(self):
        status = self._status('indx_filament_sensors')
        if status is None:
            raise CheckSkipped("this printer has no"
                               " [indx_filament_sensors]")
        if status.get('state') != "ok":
            raise CheckFailed("the filament sensors: %s"
                              % (status.get('state'),))
        states = status.get('sensors', [])
        odd = ["tool %d %s" % (tool, state.replace("_", " "))
               for tool, state in enumerate(states)
               if state not in ("has_filament", "no_filament",
                                "not_calibrated")]
        if odd:
            raise CheckFailed("the filament sensors: %s" % (", ".join(odd),))
        # (a new printer: its calibration has a step for them)
        raw = [str(tool) for tool, state in enumerate(states)
               if state == "not_calibrated"]
        if raw and len(raw) == len(states):
            return "they respond, but aren't calibrated yet"
        with_filament = [str(tool) for tool, state in enumerate(states)
                         if state == "has_filament"]
        found = ("filament in tool %s" % (", ".join(with_filament),)
                 if with_filament else "no tool has filament")
        if raw:
            found += ", tool %s not calibrated yet" % (", ".join(raw),)
        return found

    # The fans: (what it is called, the object that sets it, how its
    # speed is read: a list of rpm, None where one can not be read)
    def _extension_rpm(self, indexes):
        # (the board is asked each time: the speeds that its section tells
        # are those that it said last, also when it no longer answers)
        extension = self.printer.lookup_object('stock_extension', None)
        board = extension.read_status() if extension is not None else None
        if board is None:
            return [None] * len(indexes)
        rpm = board.get('fan_rpm', [])
        return [rpm[i] if i < len(rpm) else None for i in indexes]
    def _own_rpm(self, name):
        return [self._status(name).get('rpm')]
    def _get_fans(self):
        fans = [
            ("print fan", 'fan', 'print',
             lambda: [self.head.status.get('print_fan_rpm')]),
            # (two fans on one signal, each with a tachometer of its own;
            # the third one is the fan of the advanced filtration)
            ("chamber fans", 'fan_generic chamber_fans', 'chamber',
             lambda: self._extension_rpm((0, 1))),
            ("filter fan", 'fan_generic filtration_fan', 'filtration',
             lambda: self._extension_rpm((2,))),
            ("dock fan", 'fan_generic dock_fan', 'dock',
             lambda: self._own_rpm('fan_generic dock_fan')),
        ]
        return [(what, self.printer.lookup_object(name), kind, read)
                for what, name, kind, read in fans
                if self.printer.lookup_object(name, None) is not None]
    # At full power for a time.  It is asked for again and again: a
    # section that runs the fan by itself (the chamber's, the filter's)
    # may set it back at any moment, and a good fan would then be slow.
    def _full_power(self, obj, duration):
        end = self.reactor.monotonic() + duration
        while (self.reactor.monotonic() < end
               and not self.printer.is_shutdown()):
            obj.fan.set_speed_from_command(1.)
            self._pause(POLL_TIME)
    def _run_fan(self, what, obj, min_rpm, read, of_board=False):
        before = obj.get_status(self.reactor.monotonic())['speed']
        if None in read():
            if of_board:
                # The board didn't tell the speed: it doesn't answer, or
                # this answer was lost.  A fan that nobody has seen turn
                # has not passed, as a chamber without a reading fails the
                # temperatures
                return False, ("the speed of the %s can't be read from the"
                               " extension board" % (what,))
            # (a fan without a tachometer is not judged)
            return None, "%s (its speed can't be read)" % (what,)
        try:
            end = self.reactor.monotonic() + self.fan_time
            while 1:
                self._full_power(obj, POLL_TIME)
                rpm = read()
                if None not in rpm and min(rpm) >= min_rpm:
                    self._full_power(obj, FAN_SETTLE_TIME)
                    rpm = read()
                    if None not in rpm and min(rpm) >= min_rpm:
                        break
                if self.reactor.monotonic() > end:
                    return False, (
                        "the %s only reached %s rpm at full power (at least"
                        " %.0f is expected)"
                        % (what, "/".join(["%.0f" % (r or 0.,)
                                           for r in rpm]), min_rpm))
                if self.printer.is_shutdown():
                    return False, "the printer is shut down"
        finally:
            if not self.printer.is_shutdown():
                obj.fan.set_speed_from_command(before)
        return True, "%s %s rpm" % (what, "/".join(["%.0f" % (r,)
                                                    for r in rpm]))
    def _run_heatbreak_fan(self):
        head = self.head
        if head.state != "ready":
            return False, "the INDX head is not ready"
        head.set_selftest_mode(True)
        try:
            self._pause(HEATBREAK_FAN_TIME)
            status = head.status
            rpm = status.get('heatbreak_fan_rpm', 0)
            ok = (status.get('heatbreak_fan_speed')
                  and status.get('heatbreak_fan_ok') and rpm)
        finally:
            if not self.printer.is_shutdown():
                head.set_selftest_mode(False)
        if not ok:
            return False, ("the heat break fan isn't turning (%d rpm)"
                           % (rpm or 0,))
        return True, "heat break fan %d rpm" % (rpm,)
    def check_fans(self):
        if self._is_fileoutput():
            raise CheckSkipped("no printer")
        problems, found = [], []
        tests = [(lambda f=fan: self._run_fan(
            f[0], f[1], self.fan_min_rpm[f[2]], f[3], f[2] in BOARD_FANS))
                 for fan in self._get_fans()]
        tests.append(self._run_heatbreak_fan)
        for test in tests:
            ok, message = test()
            if ok is False:
                problems.append(message)
            else:
                found.append(message)
        if problems:
            raise CheckFailed(". ".join(problems))
        return ", ".join(found)

    # A print that runs or is paused: of a file, or one that a host
    # streams line by line, which the tool changer knows of (print_stats
    # says "standby" for that).  (The line of this command itself, which
    # may come from the terminal of such a host, is no print; a run of
    # moves is, also since the last check of the stream, #299.)
    def _print_or_pause(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            return changer.print_or_pause()
        print_stats = self.printer.lookup_object('print_stats', None)
        return (print_stats is not None and print_stats.get_status(
            self.reactor.monotonic())['state'] in ("printing", "paused"))
    cmd_INDX_SELFTEST_help = (
        "Check the boards, the sensors and the fans of the printer")
    def cmd_INDX_SELFTEST(self, gcmd):
        if self.running:
            raise gcmd.error("The self-test is running")
        if self._print_or_pause():
            changer = self.printer.lookup_object('indx_toolchanger', None)
            hint = changer.pause_hint(False) if changer is not None else ""
            raise gcmd.error("Not available while a print is running or"
                             " paused%s" % (hint,))
        names = gcmd.get('CHECKS', None)
        if names is None:
            names = list(CHECKS)
        else:
            names = [name.strip().lower() for name in names.split(',')
                     if name.strip()]
            unknown = [name for name in names if name not in CHECKS]
            if unknown or not names:
                raise gcmd.error("CHECKS must be a list of: %s"
                                 % (", ".join(CHECKS),))
        self.running = True
        try:
            for name in names:
                self.results[name] = FAILED
                self.messages[name] = "the check didn't finish"
                try:
                    result, message = PASSED, getattr(self,
                                                      "check_" + name)()
                except CheckFailed as e:
                    result, message = FAILED, str(e)
                except CheckSkipped as e:
                    result, message = SKIPPED, str(e)
                self.results[name], self.messages[name] = result, message
                line = "Self-test: %s %s - %s" % (
                    name.replace("_", " "), result, message)
                logging.info("%s: %s", self.name, line)
                gcmd.respond_info(line)
        finally:
            self.running = False
        failed = [name for name in names if self.results[name] == FAILED]
        gcmd.respond_info(
            "Self-test: %s" % ("no problems found" if not failed else
                               "%d of %d checks failed"
                               % (len(failed), len(names)),))
    def get_status(self, eventtime):
        return {
            'running': self.running,
            'checks': list(CHECKS),
            'results': {name: result or "untested"
                        for name, result in self.results.items()},
            'messages': dict(self.messages),
            'failed': [name for name in CHECKS
                       if self.results[name] == FAILED],
        }

def load_config(config):
    return IndxSelftest(config)
