#!/usr/bin/env python3
# A pressure advance calibration that is refused
# (klippy/extras/indx_pressure_advance.py).  A pattern that the extruder is
# not allowed to make: a print that asked for the calibration goes on
# without a result, and a command that did so is told what to change.  And a
# calibration that a command makes right away: a temperature that the nozzle
# can't have is refused before anything moves, and the nozzle is not left in
# the waste bin when the calibration ends with an error there.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
from extras import indx_nozzle_cleaner, indx_pressure_advance

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class FakePrinter:
    command_error = CommandError

class FakeGcode:
    def __init__(self):
        self.said = []
    def respond_info(self, msg):
        self.said.append(msg)
    def respond_raw(self, msg):
        pass

# [extruder] with max_extrude_cross_section: 50, 1.75mm filament
class FakeExtruder:
    filament_area = 2.4053
    max_extrude_ratio = 50. / filament_area
class FakeToolhead:
    def get_extruder(self):
        return FakeExtruder()

class FakeChanger:
    tool = 1

# (lengths of filament in mm for a wiggle of 0.1mm)
class FakePattern:
    lead_in_length, fast_length, slow_length = 0.5, 2.345, 0.5

def make(pattern):
    pa = object.__new__(indx_pressure_advance.IndxPressureAdvance)
    pa.printer, pa.gcode = FakePrinter(), FakeGcode()
    pa.name, pa.changer = "indx_pressure_advance", FakeChanger()
    pa._toolhead = FakeToolhead
    pa.wiggle = 0.1
    pa.enabled, pa.running, pa.last = True, False, None
    pa.results, pa.failures = [None, 0.03], [None, None]
    pa.requests = [None, object()]
    def calibrate(tool, request):
        pa._check_extrusion(pattern)
        pa.last = {}
        return 0.04
    pa._calibrate = calibrate
    return pa

######################################################################
# A calibration that is made right away: INDX_PA_CALIBRATE, M574 I
######################################################################

MAX_TEMP, MIN_EXTRUDE_TEMP = 290., 170.

# The heater of the nozzle: it refuses what [extruder] does not allow
# (heaters.py), and any heat for a head that is locked out after a thermal
# fault (indx_head.py)
class NowHeater:
    min_extrude_temp, max_temp = MIN_EXTRUDE_TEMP, MAX_TEMP
    def __init__(self):
        self.temp, self.target, self.lockout = 25., 0., False
    def get_temp(self, eventtime):
        return self.temp, self.target
    def set_temp(self, degrees):
        if degrees and (degrees < 0. or degrees > MAX_TEMP):
            raise gcode.CommandError(
                "Requested temperature (%.1f) out of range (%.1f:%.1f)"
                % (degrees, 0., MAX_TEMP))
        if degrees and self.lockout:
            raise gcode.CommandError(
                "The INDX head stopped on a thermal fault")
        self.target = degrees

class NowHeaters:
    def set_temperature(self, heater, temp, wait=False):
        heater.set_temp(temp)

class NowPrinter:
    command_error = gcode.CommandError
    def __init__(self):
        self.objects = {'heaters': NowHeaters()}
        self.shutdown = False
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def is_shutdown(self):
        return self.shutdown

class NowReactor:
    def monotonic(self):
        return 0.

class NowStepper:
    pressure_advance, pressure_advance_smooth_time = 0.03, 0.04
    def _set_pressure_advance(self, advance, smooth_time):
        pass
class NowExtruder:
    max_extrude_ratio = None
    extruder_stepper = NowStepper()
class NowToolhead:
    def get_extruder(self):
        return NowExtruder()
    def get_position(self):
        return [240., 180., 20., 0.]
    def wait_moves(self):
        pass

# (the head takes no target above what its heater may have)
class NowHead:
    def get_max_target_temp(self):
        return MAX_TEMP
class NowChanger:
    tool = 0
    applied_offset = (0., 0.)
    head = NowHead()
    def __init__(self, heater):
        self.heater = heater
    def _check_usable(self):
        pass
    def _map_tool(self, tool):
        return tool

# The commands, the calibration and the cleaner's way out after an error are
# the real ones; what moves the head writes down what it was told (m.log),
# and whether the nozzle is in the bin (m.inside).  fails: the step that
# ends with an error.
class Now:
    def __init__(self, fails=None):
        self.log, self.inside, self.fails = [], False, fails
        self.heater = heater = NowHeater()
        self.printer = printer = NowPrinter()
        cleaner = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
        cleaner.printer, cleaner.reactor = printer, NowReactor()
        cleaner.name, cleaner.changer = "cleaner", NowChanger(heater)
        cleaner.origin, cleaner.origin_offset = (0., 0.), (0., 0.)
        cleaner._check_homed = lambda: None
        cleaner._approach = lambda: self._step("approach")
        cleaner.run_sequence = self._run_sequence
        cleaner._leave = self._leave
        cleaner._wait_temp = self._wait_temp
        cleaner.move = self._move
        self.pa = pa = object.__new__(indx_pressure_advance.IndxPressureAdvance)
        pa.printer, pa.reactor, pa.gcode = printer, NowReactor(), FakeGcode()
        pa.name, pa.changer, pa.cleaner = "pa", cleaner.changer, cleaner
        pa._toolhead = NowToolhead
        pa.enabled, pa.running, pa.last = True, False, None
        pa.wiggle, pa.cleaner_y, pa.lane_speed = 0.4, 77., 50.
        pa.prime_length, pa.extruder_accel = 5., 600.
        pa.requests, pa.results, pa.failures = [None], [None], [None]
        # (no force follows the flow: a calibration without a result, which
        # is no error)
        def measure(*args):
            raise indx_pressure_advance.CalibrationFailure(
                indx_pressure_advance.NO_SAMPLES)
        pa._measure_step_response = measure
    def _step(self, name):
        if name == self.fails:
            raise gcode.CommandError("%s failed" % (name,))
        self.log.append(name)
    def _run_sequence(self, name):
        self.inside = True
        self._step(name)
    def _leave(self):
        if self.inside:
            self._step("leave")
            self.inside = False
    def _wait_temp(self, target, cooling=False):
        self.heater.temp = max(self.heater.temp, target)
    def _move(self, x=None, y=None, e=None, speed=None, wait=True,
              purge_current=True):
        # (extruder.py)
        if e and self.heater.temp < MIN_EXTRUDE_TEMP:
            raise gcode.CommandError("Extrude below minimum temp")
    # Returns the error that the command ended with (None: none)
    def run(self, line):
        words = line.split()
        params = {w[0]: w[1:] for w in words[1:]}
        if words[0] == "INDX_PA_CALIBRATE":
            params = dict([w.split("=") for w in words[1:]])
        gcmd = gcode.GCodeCommand(self.pa.gcode, words[0], line, params,
                                  False)
        try:
            getattr(self.pa, "cmd_" + words[0])(gcmd)
        except gcode.CommandError as e:
            return str(e)
        return None

# The temperature is looked at before anything moves: one that the nozzle
# can't be set to, or that it can't extrude at, would be refused with the
# nozzle in the waste bin (#567)
def test_temperature():
    for line, text in (
            ("INDX_PA_CALIBRATE TEMP=295 FEEDRATE=5",
             "TEMP must have maximum of 290"),
            ("M574 T295 F5 I", "T must have maximum of 290"),
            ("INDX_PA_CALIBRATE TEMP=21 FEEDRATE=5",
             "TEMP must have minimum of 170"),
            ("M574 T21 F5 I", "T must have minimum of 170")):
        m = Now()
        error = m.run(line)
        check(error is not None and text in error and m.log == []
              and not m.inside and m.heater.target == 0.,
              "%s: '%s' after the cleaner did %s, and the nozzle is %s"
              % (line, error, m.log,
                 "in the bin" if m.inside else "outside"))
    # At the ends of what the nozzle may have it is made
    for line in ("INDX_PA_CALIBRATE TEMP=170 FEEDRATE=5", "M574 T290 F5 I"):
        m = Now()
        error = m.run(line)
        check(error is None and m.log[0] == "approach"
              and m.log[-1] == "leave", "%s: '%s', %s" % (line, error, m.log))
    # What a print asks for is noted, and made when its tool is in the
    # cleaner: nothing moves for it, as before
    m = Now()
    error = m.run("M574 S0 V35 T215 F5")
    check(error is None and m.log == [] and m.pa.requests[0] is not None
          and m.pa.requests[0].temp == 215.,
          "the request of a print: '%s', %s" % (error, m.log))

# A calibration that ends with an error in the cleaner does not leave the
# nozzle there: a jog from a console would begin inside the bin (#567)
def test_leaves_cleaner():
    line = "INDX_PA_CALIBRATE TEMP=215 FEEDRATE=5"
    # One without an error, and without a result: purged, wiped, and out
    m = Now()
    error = m.run(line)
    check(error is None and m.log == ["approach", "eject_blob",
                                      "purge_clean", "leave"]
          and not m.inside and m.heater.target == 0.,
          "a calibration: '%s', %s" % (error, m.log))
    # A head that is locked out after a thermal fault: no heat
    m = Now()
    m.heater.lockout = True
    error = m.run(line)
    check(error is not None and "thermal fault" in error
          and m.log == ["approach", "eject_blob", "leave"] and not m.inside,
          "a head that takes no heat: '%s' after the cleaner did %s, and the"
          " nozzle is %s" % (error, m.log,
                             "in the bin" if m.inside else "outside"))
    # The blob that is not shaken off, and the purge that fails
    for fails in ("eject_blob", "purge_clean"):
        m = Now(fails)
        error = m.run(line)
        check(error == fails + " failed" and m.log[-1] == "leave"
              and not m.inside and not m.pa.running,
              "%s fails: '%s', %s, the nozzle is %s"
              % (fails, error, m.log, "in the bin" if m.inside else "outside"))
    # The way out fails as well: the error that led to it is the one told
    m = Now("eject_blob")
    def no_way_out():
        raise gcode.CommandError("leave failed")
    m.pa.cleaner._leave = no_way_out
    logging.disable(logging.CRITICAL)
    try:
        error = m.run(line)
    finally:
        logging.disable(logging.NOTSET)
    check(error == "eject_blob failed", "no way out: '%s'" % (error,))
    # A printer that is shut down moves nothing
    m = Now("eject_blob")
    m.printer.shutdown = True
    error = m.run(line)
    check(error == "eject_blob failed" and "leave" not in m.log,
          "after a shutdown: '%s', %s" % (error, m.log))
    # ... and one that fails before the nozzle is in the cleaner has no way
    # out to take
    m = Now("approach")
    error = m.run(line)
    check(error == "approach failed" and m.log == [],
          "the approach fails: '%s', %s" % (error, m.log))

def main():
    test_temperature()
    test_leaves_cleaner()
    # In a print: told, kept as a failure, and no error.  (A result of
    # before is none for this print.)
    pa = make(FakePattern())
    pa.run_requested()
    check(pa.results[1] is None and not pa.running
          and pa.failures[1] == indx_pressure_advance.NOT_ALLOWED
          and pa.requests[1] is None, "in a print: results %s, failures %s"
          % (pa.results, pa.failures))
    check(len(pa.gcode.said) == 1 and "wasn't calibrated" in pa.gcode.said[0]
          and "56.4mm^2" in pa.gcode.said[0]
          and "max_extrude_cross_section" in pa.gcode.said[0],
          "in a print, said: %s" % (pa.gcode.said,))
    # Right away: an error with the same words
    pa = make(FakePattern())
    try:
        pa._calibrate_and_store(1, object())
    except CommandError as e:
        check("max_extrude_cross_section to 57" in str(e)
              and not pa.running, "right away: %s" % (e,))
    else:
        check(False, "right away: no error")
    # One that is allowed
    allowed = FakePattern()
    allowed.fast_length = 1.
    pa = make(allowed)
    pa.run_requested()
    check(pa.results[1] == 0.04 and pa.failures[1] is None,
          "a pattern that is allowed: %s" % (pa.results,))
    # The purge of a calibration by hand comes by here as well: what a print has
    # asked for this tool is still to be made
    pa = make(allowed)
    asked, pa.running = pa.requests[1], True
    pa.run_requested()
    check(pa.requests[1] is asked and pa.results[1] == 0.03,
          "a request during a calibration by hand: %s" % (pa.requests,))
    print("PASSED")

if __name__ == "__main__":
    main()
