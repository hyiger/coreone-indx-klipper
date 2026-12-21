#!/usr/bin/env python3
# The script of a runout of [indx_filament_sensors]
# (klippy/extras/indx_filament_sensors.py): one that a later section takes
# away again, with an empty runout_gcode, is none (#209).  The join or the
# pause of a runout is then made, and the print does not go on without
# filament.  A script that is there stays the script.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile
from extras import indx_filament_sensors

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeMacros:
    def load_template(self, config, option):
        return ("template", config.get(option).strip())

class FakePrinter:
    def load_object(self, config, name):
        check(name == "gcode_macro", "loads %s" % (name,))
        return FakeMacros()

# The section of machine.cfg, and what a printer.cfg that includes it may
# have after it
MACHINE = "[indx_filament_sensors]\nrunout_gcode: M600\n"

def script(*later):
    text = MACHINE + "".join(["[indx_filament_sensors]\n%s\n" % (part,)
                              for part in later])
    fileconfig = configfile.ConfigFileReader().build_fileconfig(
        text, "printer.cfg")
    config = configfile.ConfigWrapper(FakePrinter(), fileconfig, {},
                                      "indx_filament_sensors")
    return indx_filament_sensors.load_runout_gcode(config)

def main():
    check(script() == ("template", "M600"), "the script of machine.cfg")
    for later in ("runout_gcode:", "runout_gcode:   ",
                  "runout_gcode:\n    \n"):
        got = script(later)
        check(got is None, "%r after machine.cfg leaves %r" % (later, got))
    print("ok   an empty runout_gcode is no script")
    check(script("runout_gcode: INDX_SPOOL_JOIN")
          == ("template", "INDX_SPOOL_JOIN"), "a script of one's own")
    got = script("runout_gcode:\n    RESPOND MSG=\"out\"\n    M600")
    check(got == ("template", "RESPOND MSG=\"out\"\nM600"),
          "a script of several lines: %r" % (got,))
    print("ok   a script that is there stays")
    print("PASSED")

if __name__ == "__main__":
    main()
