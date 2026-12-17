#!/usr/bin/env python3
# The phase of a G29 (klippy/extras/indx_gcode.py), as klippy's own g-code
# reader hands it on: P1 measures the bed, the other phases of Prusa's
# firmware have nothing to do here, and what is no phase is an error of
# that line - not one that stops the printer.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
from extras import indx_gcode

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeReactor:
    def mutex(self):
        return None

class FakePrinter:
    def __init__(self):
        self.shutdown = None
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return FakeReactor()
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        pass
    def lookup_object(self, name, default=None):
        return default
    def invoke_shutdown(self, msg):
        self.shutdown = msg

# Returns the error of a line (None: it was taken), what it ran, and
# whether it stopped the printer
def run(line):
    printer = FakePrinter()
    dispatch = gcode.GCodeDispatch(printer)
    ran = []
    obj = object.__new__(indx_gcode.IndxGcode)
    obj.printer, obj.print_area, obj._run = printer, None, ran.append
    dispatch.register_command('G29', obj.cmd_G29)
    dispatch.is_printer_ready = True
    dispatch.gcode_handlers = dispatch.ready_gcode_handlers
    error = None
    try:
        dispatch.run_script_from_command(line)
    except Exception as e:
        error = e
    return error, ran, printer.shutdown

def main():
    logging.disable(logging.CRITICAL)
    for line in ("G29 P1", "G29 P1.0", "G29 P1 X10 Y10 W30 H30 C", "g29 p1"):
        error, ran, shutdown = run(line)
        check(error is None and ran == ["BED_MESH_CALIBRATE"]
              and shutdown is None, "%s: %s, ran %s" % (line, error, ran))
    for line in ("G29", "G29 G", "G29 A", "G29 P0", "G29 P2", "G29 P3",
                 "G29 P3.2", "G29 P3.13", "G29 P9"):
        error, ran, shutdown = run(line)
        check(error is None and not ran and shutdown is None,
              "%s: %s, ran %s" % (line, error, ran))
    for line in ("G29 P", "G29 P X10", "G29 P1.5", "G29 P1.01", "G29 P-1",
                 "G29 P=", "G29 P1-"):
        error, ran, shutdown = run(line)
        check(isinstance(error, gcode.CommandError) and not ran
              and shutdown is None, "%s: %r, ran %s, shutdown %s"
              % (line, error, ran, shutdown))
    print("PASSED")

if __name__ == "__main__":
    main()
