#!/usr/bin/env python3
# A pressure advance pattern that the extruder is not allowed to make
# (klippy/extras/indx_pressure_advance.py): a print that asked for the
# calibration goes on without a result, and a command that did so is told
# what to change.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_pressure_advance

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

def main():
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
