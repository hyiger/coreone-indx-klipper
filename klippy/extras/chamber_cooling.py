# The temperature of the chamber of a Prusa Core One: a target, and the
# fans that cool towards it
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# PrusaSlicer writes the temperature that a filament wants the chamber to
# have into every file (M141 S20 for PLA, from "chamber_temperature" of
# the filament profile; M191 where a filament has a minimal one).  A Core
# One has nothing that heats its chamber but the bed, and two fans that
# cool it.  Prusa's firmware runs those fans towards the target
# (src/feature/chamber/fan_cooling.cpp, the "legacy" regulator, which is
# what a print starts with; src/feature/xbuddy_extension):
#   - once a second the fans' power goes up by 1.5 (of 255) for every
#     degree that the chamber is above the target, and down by as much for
#     every degree below it;
#   - never above 102 of 255 (40%, "Chamber Fan Max Control Limit");
#   - fans that run are given 40 of 255 at least, and 100 to start with;
#   - without a target the fans are off, and a print that ends leaves no
#     target.
# So with PLA they run at 40% for as long as the chamber is above 20C -
# all of a print - and that is what this does as well.
#
#   [chamber_cooling]
#   fans: fan_generic chamber_fans
#   #sensor: temperature_sensor chamber
#   #max_auto_speed: 0.4
#   #max_target: 55
#   #bed_correction: True
#   #correction_gain: 6
#   #correction_chamber_max: 60
#   #wait_tolerance: 3
#   #wait_timeout: 1800
#
#   M141 S<temperature>       the target; S0: none
#   M191 S|R|C<temperature>   the target, and wait for the chamber to get
#                             there: S from below, C from above, R either
#   SET_CHAMBER_TEMPERATURE [TARGET=<temperature>]
#   CHAMBER_COOLING_STATUS
#
# A target that is set in a print - of a file, or one that a host streams
# line by line (which [indx_toolchanger] knows of) - ends with that print,
# paused or not; one that is set without a print is for the next one.
#
# The temperature that counts is the one that Prusa's firmware shows,
# regulates and protects by (Chamber::current_temperature): the
# thermistor of the extension board is low in the chamber, and with a bed
# that is hotter than it reads the chamber is taken to be a little warmer.
# bed_correction: False takes the thermistor as it is.  correction_gain
# and correction_chamber_max are the two numbers of that correction that
# Prusa's firmware has per printer (chamber.cpp): 6 and 60 on a Core One.
# A [chamber_protection] goes by this temperature as well.
#
# With a target the fans are this section's: what SET_FAN_SPEED sets is
# overwritten within a second.  Without one they are left alone.  A
# [chamber_protection] that holds the fans at full power comes first: it
# keeps what the fans are set to meanwhile, and gives them that when it
# releases them.
#
# A printer with Prusa's advanced filtration cools its chamber with the
# fan of the filter and not with the other two, at 70% at most
# (XBuddyExtension::max_cooling_pwm):
#   fans: fan_generic filtration_fan
#   max_auto_speed: 0.7
# A [chamber_filtration] with the same fan then gives it the least that it
# runs at.
#
# M191 waits as M190 does - nothing else runs meanwhile, a print can not
# be cancelled in it - and gives up after wait_timeout seconds with a
# message: the chamber of a Core One is warmed by the bed alone, which
# takes long and may not get there at all.
#
# A sensor without a reading (it reports zero: before its first one, and
# that of the extension board for a thermistor that is unplugged or
# broken) has no temperature: nothing is regulated then, and M191 goes on
# waiting.  [chamber_protection] is what acts on it: the fans at full
# power after a minute, and after five the chamber counts as critical,
# which ends the wait.
import logging, math
from . import soft_cancel

CHECK_INTERVAL = 1.
# The regulator of Prusa's firmware, in the units of its pwm (0 to 255)
PWM_MAX = 255.
INTEGRATION = 1.5
MIN_PWM = 40.
SPIN_UP_PWM = 100.
# Checks for which a fan that starts gets its spin-up power
SPIN_UP_CHECKS = 2
# Chamber::current_temperature of a Core One: the thermistor reads low
# under a hot bed (the gain and the chamber's highest temperature are
# options, correction_gain and correction_chamber_max: Prusa's are
# others for the Core One L)
CORRECTION_MIN_TEMP = 20.
CORRECTION_BED_MAX = 120.
CORRECTION_CHAMBER_MAX = 60.
CORRECTION_GAIN = 6.
# The most that a target may be on a Core One: 5 below where the
# protection begins (chamber.cpp)
DEFAULT_MAX_TARGET = 55.
# How often a wait says where it is (seconds)
WAIT_REPORT = 30.

# The temperature of the chamber as Prusa's firmware takes it
def corrected_temperature(temp, bed_temp, gain=CORRECTION_GAIN,
                          chamber_max=CORRECTION_CHAMBER_MAX):
    if (temp is None or bed_temp is None or bed_temp <= temp
        or temp <= CORRECTION_MIN_TEMP):
        return temp
    offset = gain / (
        (CORRECTION_BED_MAX - CORRECTION_MIN_TEMP)
        * math.sqrt(chamber_max - CORRECTION_MIN_TEMP))
    return temp + (offset * (bed_temp - temp)
                   * math.sqrt(temp - CORRECTION_MIN_TEMP))

# One step of the regulator: the pwm it remembers, and what the fans get
def regulate(last, temp, target, max_pwm, spin_up):
    out = max(0., min(max_pwm, last + INTEGRATION * (temp - target)))
    pwm = float(int(out))
    if pwm > 0.:
        # (max_pwm is a limit also for these two)
        pwm = min(max_pwm, max(pwm, SPIN_UP_PWM if spin_up else MIN_PWM))
    return out, pwm

class ChamberCooling:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.name = config.get_name()
        self.sensor_name = config.get('sensor', "temperature_sensor chamber")
        self.fan_names = [n.strip() for n in config.getlist('fans')]
        if not self.fan_names:
            raise config.error("%s: fans names no fan" % (self.name,))
        self.max_auto_speed = config.getfloat('max_auto_speed', 102. / PWM_MAX,
                                              above=0., maxval=1.)
        self.max_target = config.getfloat('max_target', DEFAULT_MAX_TARGET,
                                          above=0.)
        self.bed_correction = config.getboolean('bed_correction', True)
        self.correction_gain = config.getfloat('correction_gain',
                                               CORRECTION_GAIN, minval=0.)
        self.correction_chamber_max = config.getfloat(
            'correction_chamber_max', CORRECTION_CHAMBER_MAX,
            above=CORRECTION_MIN_TEMP)
        self.wait_tolerance = config.getfloat('wait_tolerance', 3., minval=0.)
        self.wait_timeout = config.getfloat('wait_timeout', 1800., above=0.)
        self.sensor = self.bed = self.protection = None
        self.filtration = None
        self.fans = []
        self.target = None
        self.thermistor = self.temperature = None
        # The regulator: its pwm, and what the fans were given
        self.output = 0.
        self.pwm = 0.
        self.running = 0
        self.held = False
        # The print that the target is one of: ("file", its number of
        # print_stats), ("host", its number of the tool changer: one that
        # a host streams) or None (none)
        self.print_target = None
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
        for cmd, func, desc in (
                ("M141", self.cmd_M141, self.cmd_M141_help),
                ("M191", self.cmd_M191, self.cmd_M191_help),
                ("SET_CHAMBER_TEMPERATURE", self.cmd_SET_CHAMBER_TEMPERATURE,
                 self.cmd_SET_help),
                ("CHAMBER_COOLING_STATUS", self.cmd_CHAMBER_COOLING_STATUS,
                 self.cmd_STATUS_help)):
            self.gcode.register_command(cmd, func, desc=desc)
    def _handle_connect(self):
        self.sensor = self.printer.lookup_object(self.sensor_name, None)
        if self.sensor is None or not hasattr(self.sensor, 'get_temp'):
            raise self.printer.config_error(
                "%s: there is no sensor '%s'" % (self.name, self.sensor_name))
        for name in self.fan_names:
            obj = self.printer.lookup_object(name, None)
            fan = getattr(obj, 'fan', None)
            if fan is None or not hasattr(fan, 'set_speed'):
                raise self.printer.config_error(
                    "%s: '%s' is not a section with a fan" % (self.name, name))
            self.fans.append((name, fan))
        if self.bed_correction:
            self.bed = self.printer.lookup_object('heater_bed', None)
        self.protection = self.printer.lookup_object('chamber_protection',
                                                     None)
        self.filtration = self.printer.lookup_object('chamber_filtration',
                                                     None)
    def _handle_ready(self):
        self.reactor.register_timer(
            self._check, self.reactor.monotonic() + CHECK_INTERVAL)
    # The temperature that counts for what the thermistor reads (for
    # [chamber_protection] as well)
    def correct(self, temp, eventtime):
        bed_temp = None
        if self.bed is not None:
            bed_temp = self.bed.get_status(eventtime)['temperature']
        return corrected_temperature(
            temp, bed_temp, self.correction_gain, self.correction_chamber_max)
    # The temperatures: of the thermistor, and the one that counts.  None
    # without a reading: a sensor reports zero then
    def _read(self, eventtime):
        temp = self.thermistor = self.sensor.get_temp(eventtime)[0] or None
        self.temperature = None
        if temp is not None:
            self.temperature = self.correct(temp, eventtime)
        return self.temperature
    # What prints, paused or not, as a key that is another one for each
    # print: the print job of the tool changer (a file, or a host that
    # streams it line by line, as OctoPrint does: print_stats says
    # "standby" for that), or without a tool changer the file of
    # print_stats.  None for none.  Two that follow each other within a
    # second are two (#276).
    def _printing(self, eventtime):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            # (what the stream had at the tool changer's last look: an
            # M141, M147 or M148 typed in the terminal of a host, after a
            # G28, is no print of that host.  Nor is a pause of klippy
            # with no print, #262.)
            number, source, state = changer.current_job(fresh=False)
            return ("job", number) if state != "none" else None
        print_stats = self.printer.lookup_object('print_stats', None)
        if print_stats is not None:
            status = print_stats.get_status(eventtime)
            if status['state'] in ("printing", "paused"):
                return "file", status.get('job_count')
        return None
    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return eventtime + CHECK_INTERVAL
        try:
            self._step(eventtime)
        except Exception:
            # (an error in a timer of the reactor would stop klippy)
            logging.exception("%s: check", self.name)
        return eventtime + CHECK_INTERVAL
    def _step(self, eventtime):
        temp = self._read(eventtime)
        # A print that is over leaves no target, also when another one
        # follows it at once.  (Whether a print had the target is noted
        # when it is set as well: a short file may start and end between
        # two checks.)
        if self.target is not None:
            printing = self._printing(eventtime)
            if printing is not None and self.print_target is None:
                self.print_target = printing
            elif self.print_target is not None and (printing
                                                    != self.print_target):
                self._set_target(None)
                self.gcode.respond_info("The print is over, so the chamber no"
                                        " longer has a target")
        # (while [chamber_protection] holds the fans at full power it
        # keeps what they are set to for when it releases them: the
        # regulator goes on, and has them again then)
        self.held = (self.protection is not None
                     and self.protection.get_status(eventtime)['state']
                     != "ok")
        if self.target is None or temp is None:
            return
        self.output, pwm = regulate(
            self.output, temp, self.target, self.max_auto_speed * PWM_MAX,
            self.running < SPIN_UP_CHECKS)
        self.running = self.running + 1 if pwm else 0
        self._set_fans(pwm)
    def _set_fans(self, pwm):
        self.pwm = pwm
        for name, fan in self.fans:
            speed = pwm / PWM_MAX
            if self.filtration is not None:
                # (the fan of a filter that also cools gets the more of
                # what the two want)
                speed = max(speed, self.filtration.get_speed(name))
            fan.set_speed(speed)
    # Whether a fan is set by this section now, at every check
    def drives(self, name):
        return (self.target is not None and self.temperature is not None
                and name in self.fan_names)
    def _set_target(self, target):
        had = self.target
        self.target = target
        self.print_target = None
        if target is not None:
            self.print_target = self._printing(self.reactor.monotonic())
        if target is None:
            self.output = 0.
            self.running = 0
            if had is not None:
                self._set_fans(0.)
            self.pwm = 0.
    def _check_target(self, gcmd, target):
        if target <= 0.:
            return None
        if target > self.max_target:
            gcmd.respond_info("This printer's chamber must not get hotter than"
                              " %.0fC, so the target is set to that instead of"
                              " %.0fC" % (self.max_target, target))
            target = self.max_target
        return target
    cmd_M141_help = "Set the temperature to cool the chamber down to"
    def cmd_M141(self, gcmd):
        target = gcmd.get_float('S', None)
        if target is None:
            return
        self._set_target(self._check_target(gcmd, target))
    cmd_SET_help = "Set the temperature to cool the chamber down to"
    def cmd_SET_CHAMBER_TEMPERATURE(self, gcmd):
        target = gcmd.get_float('TARGET', None)
        if target is not None:
            self._set_target(self._check_target(gcmd, target))
        self.cmd_CHAMBER_COOLING_STATUS(gcmd)
    cmd_M191_help = "Set the chamber temperature and wait for it"
    def cmd_M191(self, gcmd):
        for key, heating, cooling in (('S', True, False), ('R', True, True),
                                      ('C', False, True)):
            target = gcmd.get_float(key, None)
            if target is not None:
                break
        else:
            return
        target = self._check_target(gcmd, target)
        self._set_target(target)
        if target is None:
            return
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        reactor = self.reactor
        eventtime = start = last_report = reactor.monotonic()
        while not self.printer.is_shutdown():
            soft_cancel.check_abort(self.printer)
            temp = self._read(eventtime)
            if temp is not None and not (
                    (heating and temp < target - self.wait_tolerance)
                    or (cooling and temp > target + self.wait_tolerance)):
                return
            if (self.protection is not None
                and self.protection.get_status(eventtime)['state']
                == "critical"):
                return
            if eventtime - start >= self.wait_timeout:
                gcmd.respond_info(
                    "The chamber didn't reach %.0fC within %.0f minutes (it's"
                    " at %s). Continuing anyway"
                    % (target, self.wait_timeout / 60.,
                       "%.0fC" % (temp,) if temp is not None
                       else "an unknown temperature"))
                return
            if eventtime - last_report >= WAIT_REPORT:
                last_report = eventtime
                gcmd.respond_info(
                    "Waiting for the chamber: %s of %.0fC"
                    % ("%.1f" % (temp,) if temp is not None else "?", target))
            eventtime = reactor.pause(eventtime + 1.)
    cmd_STATUS_help = "Report the chamber temperature and its fans"
    def cmd_CHAMBER_COOLING_STATUS(self, gcmd):
        temp = self.temperature
        gcmd.respond_info(
            "chamber: %s%s, target %s, fans %s"
            % ("no reading" if temp is None else "%.1fC" % (temp,),
               ("" if temp is None or self.thermistor is None
                or abs(temp - self.thermistor) < 0.05
                else " (the thermistor reads %.1fC)" % (self.thermistor,)),
               "none" if self.target is None else "%.0fC" % (self.target,),
               ("left alone" if self.target is None
                else "held at full power by chamber_protection" if self.held
                else "at %.0f%%" % (100. * self.pwm / PWM_MAX,))))
    def get_status(self, eventtime):
        return {'target': self.target, 'temperature': self.temperature,
                'thermistor': self.thermistor,
                'speed': round(self.pwm / PWM_MAX, 3),
                'held': self.held, 'max_target': self.max_target,
                'max_auto_speed': self.max_auto_speed}

def load_config(config):
    return ChamberCooling(config)
