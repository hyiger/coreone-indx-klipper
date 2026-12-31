# Self-test of the heaters of an INDX printer
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The nozzle is heated as for a print: the head regulates, and what
# watches a heater anyway judges it (the thermal model of the hotend and
# a check that the temperature rises).  The test passes when the nozzle
# settles on its target in time and the coil of the induction heater
# took its current on the way.  The bed is heated at full power for a
# fixed time and has to end in a window of temperatures.
#
# The procedure and its numbers follow Prusa's firmware
# (heaters_selftest.cpp, selftest_nextruder.ipp, heater_watch.cpp).
import logging
from . import soft_cancel

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"

STEP_TIME = 0.1
REPORT_TIME = 10.
# The head keeps the fan of the heat break off for this long before it
# tells if the fan turns
FAN_CHECK_TIME = 3.
# A nozzle is at its target when it stays this close for this long; the
# time starts over if it gets this far away
TEMP_WINDOW = 1.
TEMP_HYSTERESIS = 3.
TEMP_RESIDENCY_TIME = 5.
# A heater whose temperature is not read for this long is not waited for
READING_TIMEOUT = 30.


######################################################################
# The tests - they only know of time and of what they are told
######################################################################

# A heater has to gain "temp_increase" in every "period", until it is
# closer than "min_temp_diff" to its target
class HeaterWatch:
    def __init__(self, temp_increase, period, min_temp_diff):
        self.temp_increase = temp_increase
        self.period = period
        self.min_temp_diff = min_temp_diff
        self.state = "disarmed"
        self.target = self.threshold = self.next_check = 0.
    def arm(self, target):
        if target <= 0.:
            self.state = "disarmed"
            return
        self.target = target
        self.state = "pending"
    # Returns True if the heater does not heat
    def update(self, now, temp):
        if self.state == "disarmed":
            return False
        if self.state == "watching":
            if now < self.next_check:
                return False
            if temp < self.threshold:
                return True
            self.state = "pending"
        if self.target - temp <= self.min_temp_diff:
            self.state = "disarmed"
            return False
        self.threshold = int(temp) + self.temp_increase
        self.next_check = now + self.period
        self.state = "watching"
        return False

class HeaterTest:
    name = "heater"
    def __init__(self, params, io):
        self.params = params
        self.io = io
        self.watch = HeaterWatch(
            params['watch_increase'], params['watch_period'],
            params['watch_increase'] + TEMP_HYSTERESIS + 1.)
        self.stage = "setup"
        self.result = None
        self.message = ""
        self.begin_temp = None
        self.stage_start = self.heat_start = 0.
        self.last_temp = None
        self.reading_time = 0.
        self.started = self.torn_down = False
    def running(self):
        return self.stage != "done"
    def finish(self, result, message):
        self.result, self.message = result, message
        self.teardown()
        self.stage = "done"
    # Stop heating and give back what was taken (may be called twice)
    def teardown(self):
        if self.torn_down:
            return
        self.torn_down = True
        self.io.set_target(0.)
        self.release()
    def release(self):
        pass
    def describe(self):
        if self.stage == "done":
            return "%s %s" % (self.name, self.result)
        temp = "no reading"
        if self.last_temp is not None:
            temp = "%.0fC" % (self.last_temp,)
        stage = {"setup": "waiting", "cooldown": "cooling down",
                 "preheat": "heating", "heat": "heating"}[self.stage]
        return "%s %s (%s)" % (self.name, stage, temp)
    def step(self, now):
        if self.stage == "done":
            return
        if not self.started:
            # It is the test that heats from here on: a heater that was
            # left on would never cool down to where the test starts
            self.started = True
            self.reading_time = now
            self.io.set_target(0.)
        self.last_temp = temp = self.io.get_temp()
        if self.stage in ("preheat", "heat"):
            if not self.check(now):
                return
        elif not self.check_present():
            return
        if temp is None:
            # (wait for a reading)
            if now - self.reading_time >= READING_TIMEOUT:
                self.finish(FAILED, "its temperature can't be read")
            return
        self.reading_time = now
        if self.stage == "setup":
            self.begin_temp = temp
            if temp >= self.params['start_temp']:
                self.stage, self.stage_start = "cooldown", now
                self.start_cooldown()
            else:
                self.enter_preheat(now)
        elif self.stage == "cooldown":
            if temp <= self.params['undercool_temp']:
                self.end_cooldown()
                self.enter_preheat(now)
            elif now - self.stage_start >= self.params['cooldown_timeout']:
                self.finish(SKIPPED, "it's still at %.0fC, and the test only"
                            " starts below %.0fC" % (temp,
                                              self.params['start_temp']))
        elif self.stage == "preheat":
            if temp >= self.params['start_temp']:
                self.stage, self.heat_start = "heat", now
        elif self.stage == "heat":
            self.step_heat(now, temp)
    def enter_preheat(self, now):
        self.engage()
        self.io.set_target(self.params['target_temp'])
        self.watch.arm(self.params['target_temp'])
        self.stage, self.stage_start = "preheat", now
    # What is wrong with a heater that does not heat (None: it heats).
    # This is what stops a heater that is broken - sooner than the
    # checks of the printer, which would stop the printer with it.
    def check_watch(self, now):
        if self.last_temp is None or not self.watch.update(now,
                                                           self.last_temp):
            return None
        return ("it isn't heating (less than %.0fC in %.0fs)"
                % (self.params['watch_increase'],
                   self.params['watch_period']))
    # For the heaters
    def check(self, now):
        problem = self.check_watch(now)
        if problem is not None:
            self.finish(FAILED, problem)
        return problem is None
    # Whether what is to be tested is still there
    def check_present(self):
        return True
    def start_cooldown(self):
        pass
    def end_cooldown(self):
        pass
    def engage(self):
        pass
    def step_heat(self, now, temp):
        pass

# The nozzle of the INDX head.  The io has: get_temp(), set_target(temp),
# get_current(), set_cooling(on), engage() and disengage() (thermal
# protection is reported by get_trip() in between, instead of acted
# upon), nozzle_present() and tool_held().
class NozzleTest(HeaterTest):
    name = "nozzle"
    def __init__(self, params, io):
        HeaterTest.__init__(self, params, io)
        self.peak_current = 0.
        self.residency_start = None
        self.engaged = self.cooling = False
    def release(self):
        if self.engaged:
            self.engaged = False
            self.io.disengage()
        self.end_cooldown()
    def start_cooldown(self):
        self.cooling = True
        self.io.set_cooling(True)
    def end_cooldown(self):
        if self.cooling:
            self.cooling = False
            self.io.set_cooling(False)
    def engage(self):
        self.engaged = True
        self.io.engage()
    def check(self, now):
        trip = self.io.get_trip()
        if trip is None:
            trip = self.check_watch(now)
        if trip is not None:
            # A nozzle that fell off looks the same as a broken heater
            self.io.set_target(0.)
            if self.io.nozzle_present() is False:
                self.finish(SKIPPED, "the nozzle left the head")
            else:
                self.finish(FAILED, trip)
            return False
        if not self.check_present():
            return False
        # The coil takes its full current on the way up.  Too little can
        # only be told at the end - the head regulates the power down as
        # it gets to the target.
        self.peak_current = max(self.peak_current, self.io.get_current())
        if self.peak_current > self.params['current_max']:
            self.finish(FAILED, "the heater coil drew %.2fA (the limit is"
                        " %.2fA)" % (self.peak_current,
                                              self.params['current_max']))
            return False
        return True
    def check_present(self):
        if not self.io.tool_held():
            self.finish(SKIPPED, "the nozzle left the head")
            return False
        return True
    def _is_temp_reached(self, now, temp):
        diff = abs(self.params['target_temp'] - temp)
        if self.residency_start is None and diff < TEMP_WINDOW:
            self.residency_start = now
        elif diff > TEMP_HYSTERESIS:
            self.residency_start = None
        return (self.residency_start is not None
                and now >= self.residency_start + TEMP_RESIDENCY_TIME)
    def step_heat(self, now, temp):
        params = self.params
        if self._is_temp_reached(now, temp):
            if self.peak_current < params['current_min']:
                self.finish(FAILED, "the heater coil drew only %.2fA (at least"
                            " %.2fA is expected). The nozzle may not be seated"
                            " right in the head"
                            % (self.peak_current, params['current_min']))
                return
            self.finish(PASSED, "%.0fC after %.1fs, coil current %.2fA"
                        % (params['target_temp'],
                           self.residency_start - self.stage_start,
                           self.peak_current))
        elif now - self.heat_start >= params['heat_timeout']:
            self.finish(FAILED, "it didn't reach %.0fC in %.0fs (it's at"
                        " %.0fC)" % (params['target_temp'],
                                     params['heat_timeout'], temp))

# The bed.  The io has: get_temp(), set_target(temp), set_full_power(on).
class BedTest(HeaterTest):
    name = "bed"
    def __init__(self, params, io):
        HeaterTest.__init__(self, params, io)
        self.full_power = False
    def release(self):
        if self.full_power:
            self.full_power = False
            self.io.set_full_power(False)
    def engage(self):
        self.full_power = True
        self.io.set_full_power(True)
    def step_heat(self, now, temp):
        params = self.params
        if now - self.heat_start < params['heat_time']:
            return
        msg = ("%.0fC after %.0fs at full power (%.0fC to %.0fC is expected)"
               % (temp, params['heat_time'],
                               params['heat_min_temp'],
                               params['heat_max_temp']))
        if params['heat_min_temp'] <= temp <= params['heat_max_temp']:
            self.finish(PASSED, msg)
        else:
            self.finish(FAILED, msg)


######################################################################
# The heaters of the printer
######################################################################

# Replaces the control algorithm of a heater that is tested
class ControlFullPower:
    def __init__(self, heater):
        self.heater = heater
    def temperature_update(self, read_time, temp, target_temp):
        power = 0.
        if target_temp > 0.:
            power = self.heater.get_max_power()
        self.heater.set_pwm(read_time, power)
    def check_busy(self, eventtime, smoothed_temp, target_temp):
        return True

class NozzleIO:
    def __init__(self, selftest, tool):
        self.printer = printer = selftest.printer
        self.head = selftest.head
        self.heater = selftest.head.heater
        self.tool = tool
        self.gcode = printer.lookup_object('gcode')
        self.pheaters = printer.lookup_object('heaters')
        self.changer = printer.lookup_object('indx_toolchanger', None)
        self.model = printer.lookup_object('indx_hotend_model', None)
        self.fan = printer.lookup_object('fan', None)
        self.fan_speed = None
        self.trip = None
    def get_temp(self):
        if self.head.state != "ready":
            return None
        return self.head.status.get('nozzle_temp')
    def get_current(self):
        return self.head.status.get('heater_current', 0.)
    def set_target(self, temp):
        if self.printer.is_shutdown():
            return
        self.pheaters.set_temperature(self.heater, temp)
        if self.changer is not None and self.tool is not None:
            self.changer.targets[self.tool] = temp
    def set_cooling(self, enable):
        if self.fan is None or self.printer.is_shutdown():
            return
        if enable:
            eventtime = self.printer.get_reactor().monotonic()
            self.fan_speed = self.fan.get_status(eventtime)['speed']
            self.gcode.run_script_from_command("M106 S255")
        elif self.fan_speed is not None:
            self.gcode.run_script_from_command(
                "M106 S%d" % (int(self.fan_speed * 255. + .5),))
            self.fan_speed = None
    def _handle_runaway(self, msg):
        if self.trip is None:
            self.trip = msg
    def engage(self):
        self.trip = None
        if self.model is not None:
            self.model.set_runaway_handler(self._handle_runaway)
    def disengage(self):
        if self.model is not None:
            self.model.set_runaway_handler(None)
    def get_trip(self):
        return self.trip
    def nozzle_present(self):
        try:
            return self.head.query_nozzle(1.)
        except self.printer.command_error as e:
            return None
    def tool_held(self):
        if self.head.heater_inhibit is not None:
            return False
        return self.changer is None or self.changer.get_held_tool()[0]

class BedIO:
    def __init__(self, selftest, heater):
        self.printer = selftest.printer
        self.reactor = self.printer.get_reactor()
        self.pheaters = self.printer.lookup_object('heaters')
        self.heater = heater
        self.old_control = None
    def get_temp(self):
        # (a heater without a reading reports zero)
        return self.heater.get_temp(self.reactor.monotonic())[0] or None
    def set_target(self, temp):
        if not self.printer.is_shutdown():
            self.pheaters.set_temperature(self.heater, temp)
    def set_full_power(self, enable):
        if enable:
            self.old_control = self.heater.set_control(
                ControlFullPower(self.heater))
        elif self.old_control is not None:
            self.heater.set_control(self.old_control)
            self.old_control = None

class IndxHeaterSelftest:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.head = printer.load_object(config, 'indx_head')
        cooldown_timeout = config.getfloat('cooldown_timeout', 900.,
                                           above=0.)
        self.nozzle_params = {
            'start_temp': config.getfloat('nozzle_start_temp', 80.),
            'undercool_temp': config.getfloat('nozzle_undercool_temp', 75.),
            'target_temp': config.getfloat('nozzle_target_temp', 290.,
                                           above=0.),
            # The target stays this far below the highest temperature
            # that the nozzle may have: a nozzle that gets a little above
            # its target on the way must not be one that is too hot (the
            # printer shuts down for that)
            'max_temp_margin': config.getfloat('nozzle_max_temp_margin',
                                               10., minval=0.),
            'heat_timeout': config.getfloat('nozzle_heat_timeout', 60.,
                                            above=0.),
            'current_min': config.getfloat('heater_current_min', 1.7,
                                           minval=0.),
            'current_max': config.getfloat('heater_current_max', 2.5,
                                           above=0.),
            'watch_period': config.getfloat('nozzle_watch_period', 5.,
                                            above=0.),
            'watch_increase': config.getfloat('nozzle_watch_increase', 20.,
                                              above=0.),
            'cooldown_timeout': cooldown_timeout,
        }
        self.bed_heater_name = config.get('bed_heater', 'heater_bed')
        self.bed_params = {
            'start_temp': config.getfloat('bed_start_temp', 40.),
            'undercool_temp': config.getfloat('bed_undercool_temp', 39.),
            'target_temp': config.getfloat('bed_target_temp', 110.,
                                           above=0.),
            'heat_time': config.getfloat('bed_heat_time', 60., above=0.),
            'heat_min_temp': config.getfloat('bed_heat_min_temp', 50.),
            'heat_max_temp': config.getfloat('bed_heat_max_temp', 75.),
            'watch_period': config.getfloat('bed_watch_period', 45.,
                                            above=0.),
            'watch_increase': config.getfloat('bed_watch_increase', 2.,
                                              above=0.),
            'cooldown_timeout': cooldown_timeout,
        }
        for params in (self.nozzle_params, self.bed_params):
            if params['undercool_temp'] > params['start_temp']:
                raise config.error(
                    "%s: a heater has to cool down to below the temperature"
                    " that its test starts at" % (self.name,))
        self.running = False
        self.results = {"nozzle": None, "bed": None}
        self.messages = {"nozzle": "", "bed": ""}
        gcode = printer.lookup_object('gcode')
        gcode.register_command("INDX_HEATER_SELFTEST",
                               self.cmd_INDX_HEATER_SELFTEST,
                               desc=self.cmd_INDX_HEATER_SELFTEST_help)
    def _lookup_bed(self):
        pheaters = self.printer.lookup_object('heaters')
        try:
            return pheaters.lookup_heater(self.bed_heater_name)
        except self.printer.config_error as e:
            return None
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
    def _pause(self, delay):
        self.reactor.pause(self.reactor.monotonic() + delay)

    # Get a nozzle into the head: that of the tool that was asked for, or
    # any (None) - returns its tool (None: not known)
    def _prepare_nozzle(self, gcmd, tool):
        head = self.head
        if head.state != "ready":
            raise gcmd.error("The INDX head is not ready")
        if head.fault_lockout:
            raise gcmd.error("The INDX head has faults. Clear them with"
                             " INDX_HEAD_CLEAR_FAULTS")
        if head.heater is None:
            raise gcmd.error("The INDX head has no heater")
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            if not head.query_nozzle():
                raise gcmd.error("There is no nozzle in the INDX head")
            return None
        changer._check_usable()
        held, held_tool = changer.get_held_tool()
        if tool is None:
            if held:
                return held_tool
            # Any tool will do
            tools = [t for t in range(changer.tool_count)
                     if changer.docks[t] is not None]
            if not tools:
                raise gcmd.error("There is no nozzle in the INDX head, and"
                                 " no dock is calibrated to get one from")
            tool = tools[0]
        if tool != held_tool:
            changer._change_tool(tool)
        return tool
    # The nozzle must not be heated without the fan of the heat break.
    # Returns what is wrong with it (None: it turns).
    def _check_heatbreak_fan(self):
        if self.head.mcu.is_fileoutput():
            return None
        self._pause(FAN_CHECK_TIME)
        status = self.head.status
        if (status.get('heatbreak_fan_speed') and status['heatbreak_fan_ok']
            and status['heatbreak_fan_rpm']):
            return None
        return ("the heat break fan isn't turning (%d rpm), and the nozzle"
                " can't be heated without it"
                % (status.get('heatbreak_fan_rpm', 0),))

    cmd_INDX_HEATER_SELFTEST_help = (
        "Test the heaters of the nozzle and the bed")
    def cmd_INDX_HEATER_SELFTEST(self, gcmd):
        if self.running:
            raise gcmd.error("The heater self-test is running")
        # Not in a print, and not in a pause of one either: the test
        # turns the bed off and parks the tool, which a print that is
        # resumed needs as they were
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if self._print_or_pause():
            hint = changer.pause_hint(False) if changer is not None else ""
            raise gcmd.error("Not available while a print is running or"
                             " paused%s" % (hint,))
        # Nor while somebody may have a hand at a tool or at the head:
        # the nozzle gets as hot as it may, and a tool may be fetched for
        # it (#332)
        waits = changer.get_hands_on() if changer is not None else None
        if waits is not None:
            raise gcmd.error("Not available now: %s" % (waits,))
        bed = self._lookup_bed()
        test_nozzle = gcmd.get_int('NOZZLE', 1, minval=0, maxval=1)
        test_bed = gcmd.get_int('BED', int(bed is not None), minval=0,
                                maxval=1)
        if test_bed and bed is None:
            raise gcmd.error("There is no heater '%s'"
                             % (self.bed_heater_name,))
        if not test_nozzle and not test_bed:
            raise gcmd.error("No heater to test")
        # (read here, with the other parameters: a TOOL that is no tool is
        # refused before the test begins, and changes nothing that is kept)
        tool = None
        if test_nozzle and changer is not None:
            tool = gcmd.get_int('TOOL', None, minval=0,
                                maxval=changer.tool_count - 1)
        self.running = True
        tests = []
        try:
            if test_nozzle:
                try:
                    tool = self._prepare_nozzle(gcmd, tool)
                except self.printer.command_error as e:
                    # A test that is refused here has tested nothing, the
                    # bed neither.  That is kept, with the reason, in the
                    # place of what an earlier test found: what shows the
                    # result afterwards (selftest.cfg, a second after it
                    # sent this command) would tell that as this test's
                    self.results["nozzle"] = SKIPPED
                    self.messages["nozzle"] = str(e)
                    if test_bed:
                        self.results["bed"] = SKIPPED
                        self.messages["bed"] = "the test didn't start"
                    raise
                self.results["nozzle"] = FAILED
                self.messages["nozzle"] = "the test didn't finish"
            # (the bed as well, before the head is put into its test mode,
            # which it may not take: from here on nothing that an earlier
            # test found is this one's)
            if test_bed:
                self.results["bed"] = FAILED
                self.messages["bed"] = "the test didn't finish"
            if test_nozzle:
                self.head.set_selftest_mode(True)
                problem = self._check_heatbreak_fan()
                test = NozzleTest(self._get_nozzle_params(),
                                  NozzleIO(self, tool))
                if problem is not None:
                    test.finish(SKIPPED, problem)
                tests.append(test)
            if test_bed:
                params = dict(self.bed_params)
                params['target_temp'] = min(params['target_temp'],
                                            bed.max_temp)
                tests.append(BedTest(params, BedIO(self, bed)))
            self._run(gcmd, tests)
        finally:
            for test in tests:
                test.teardown()
            if test_nozzle and not self.printer.is_shutdown():
                self.head.set_selftest_mode(False)
            self.running = False
        problems = []
        for test in tests:
            self.results[test.name] = test.result
            self.messages[test.name] = test.message
            msg = "%s %s - %s" % (test.name, test.result, test.message)
            logging.info("%s: %s", self.name, msg)
            if test.result == PASSED:
                gcmd.respond_info("Heater self-test: " + msg)
            else:
                problems.append(msg)
        if problems:
            raise gcmd.error("Heater self-test: " + "; ".join(problems))
    def _get_nozzle_params(self):
        params = dict(self.nozzle_params)
        params['target_temp'] = min(
            params['target_temp'],
            self.head.get_max_target_temp() - params['max_temp_margin'])
        return params
    def _run(self, gcmd, tests):
        next_report = self.reactor.monotonic() + REPORT_TIME
        while any([test.running() for test in tests]):
            if self.printer.is_shutdown():
                raise gcmd.error("The heater self-test was stopped")
            soft_cancel.check_abort(self.printer)
            now = self.reactor.monotonic()
            for test in tests:
                test.step(now)
            if now >= next_report:
                next_report = now + REPORT_TIME
                gcmd.respond_info("Heater self-test: " + ", ".join(
                    [test.describe() for test in tests]))
            self._pause(STEP_TIME)
    def get_status(self, eventtime):
        return {
            'running': self.running,
            'nozzle': self.results["nozzle"] or "untested",
            'nozzle_message': self.messages["nozzle"],
            'bed': self.results["bed"] or "untested",
            'bed_message': self.messages["bed"],
            # (what the nozzle is heated to, for the question before it)
            'nozzle_target': self._get_nozzle_params()['target_temp'],
        }

def load_config(config):
    return IndxHeaterSelftest(config)
