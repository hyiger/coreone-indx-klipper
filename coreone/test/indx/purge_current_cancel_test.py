#!/usr/bin/env python3
# The current of the extruder motor for a purge (M906 P1 of
# klippy/extras/indx_gcode.py) of a print that is cancelled, or that
# stops with an error, before its M906 P0: CANCEL_PRINT sets it back, and
# a driver that can not be told does not stop the cancel.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
from extras import indx_gcode, indx_toolchanger

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeReactor:
    def mutex(self):
        return None

class FakePrinter:
    command_error = gcode.CommandError
    def __init__(self, objects):
        self.objects = objects
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return FakeReactor()
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        pass
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def lookup_objects(self, module=None):
        return list(self.objects.items())
    def invoke_shutdown(self, msg):
        pass

# The current helper of a TMC driver
class FakeDriver:
    def __init__(self, run_current):
        self.run_current = run_current
        self.fail = False
        self.sets = 0
    def get_current(self):
        return self.run_current, 0.3, None, 1.2
    def set_current(self, run_current, hold_current, print_time):
        self.sets += 1
        if self.fail:
            raise gcode.CommandError("the driver does not answer")
        self.run_current = run_current

class FakeTmc:
    def __init__(self, driver):
        self.current_helper = driver
    def get_status(self, eventtime=None):
        return {}

class FakeToolhead:
    def wait_moves(self):
        pass
    def flush_step_generation(self):
        pass
    def get_last_move_time(self):
        return 1.

class FakeStepper:
    def get_name(self):
        return "extruder"

# The tool changer's own way to the current of the extruder motor
class FakeChanger:
    _lookup_tmc = indx_toolchanger.IndxToolchanger._lookup_tmc
    _get_currents = indx_toolchanger.IndxToolchanger._get_currents
    _set_currents = indx_toolchanger.IndxToolchanger._set_currents
    def __init__(self, printer):
        self.printer = printer
        self.toolhead = FakeToolhead()
        self.e_stepper = FakeStepper()

class Machine:
    def __init__(self):
        self.driver = FakeDriver(0.55)
        printer = FakePrinter({'tmc2130 extruder': FakeTmc(self.driver)})
        dispatch = gcode.GCodeDispatch(printer)
        dispatch.is_printer_ready = True
        dispatch.gcode_handlers = dispatch.ready_gcode_handlers
        self.responses = []
        dispatch.respond_raw = self.responses.append
        self.ran = []
        # [pause_resume] and what a client config makes of it
        dispatch.register_command('CANCEL_PRINT',
                                  lambda gcmd: self.ran.append("cancel"))
        dispatch.register_command(
            'SET_GCODE_VARIABLE', lambda gcmd: self.ran.append("variable"))
        obj = object.__new__(indx_gcode.IndxGcode)
        obj.printer, obj.name, obj.gcode = printer, "indx_gcode", dispatch
        obj.changer = FakeChanger(printer)
        obj.purge_current, obj.flexible_current = 0.65, 0.45
        obj.e_currents, obj.e_profile, obj.prev = None, 0, {}
        obj._register('M906', obj.cmd_M906)
        obj._wrap('CANCEL_PRINT', obj.cmd_CANCEL_PRINT)
        self.dispatch = dispatch
    def run(self, script):
        self.dispatch.run_script_from_command(script)
    def current(self):
        return round(self.driver.run_current, 3)

# What a print that stops with an error runs (coreone/macros/cancel.cfg)
def on_error_gcode():
    lines = []
    with open(os.path.join(REPO_DIR, "coreone", "macros", "cancel.cfg")) as f:
        section = option = None
        for line in f:
            if line.startswith('['):
                section, option = line.strip(), None
            elif section == "[virtual_sdcard]" and line.strip():
                if line[0] in " \t":
                    if option == "on_error_gcode":
                        lines.append(line.strip())
                elif not line.startswith('#'):
                    option = line.split(':', 1)[0].strip()
    return "\n".join(lines)

def main():
    logging.disable(logging.CRITICAL)
    # A print that is cancelled while it purges
    m = Machine()
    m.run("M906 P1")
    check(m.current() == 0.65, "M906 P1: %s" % (m.current(),))
    m.run("CANCEL_PRINT")
    check(m.current() == 0.55 and m.ran == ["cancel"],
          "cancelled while purging: %s, ran %s" % (m.current(), m.ran))
    # ... a later manual feed has the configured current, and another
    # cancel does not tell the driver again
    sets = m.driver.sets
    m.run("CANCEL_PRINT")
    check(m.driver.sets == sets and m.current() == 0.55
          and m.ran == ["cancel"] * 2, "a cancel after it")
    # A print that stops with an error while it purges
    script = on_error_gcode()
    check(script.splitlines()[-1] == "CANCEL_PRINT",
          "on_error_gcode of cancel.cfg: %r" % (script,))
    m = Machine()
    m.run("M906 P1")
    m.run(script)
    check(m.current() == 0.55 and m.ran == ["variable", "cancel"],
          "an error while purging: %s, ran %s" % (m.current(), m.ran))
    # A flexible filament
    m = Machine()
    m.run("M906 P2")
    check(m.current() == 0.45, "M906 P2: %s" % (m.current(),))
    m.run("CANCEL_PRINT")
    check(m.current() == 0.55, "cancelled with P2: %s" % (m.current(),))
    # A purge that came to its end: M906 P0, and the cancel of a later
    # print has nothing to set back
    m = Machine()
    m.run("M906 P1\nM906 P0")
    check(m.current() == 0.55, "M906 P0: %s" % (m.current(),))
    sets = m.driver.sets
    m.run("CANCEL_PRINT")
    check(m.driver.sets == sets and m.ran == ["cancel"],
          "a cancel after a purge that ended")
    # A cancel without any M906 does not touch the driver
    m = Machine()
    m.run("CANCEL_PRINT")
    check(m.driver.sets == 0 and m.ran == ["cancel"], "a cancel without M906")
    # A driver that does not answer: the print is cancelled all the same,
    # with a message, and a later M906 P0 sets the current back
    m = Machine()
    m.run("M906 P1")
    m.driver.fail = True
    m.run("CANCEL_PRINT")
    check(m.ran == ["cancel"] and m.current() == 0.65,
          "a cancel with a driver that fails: ran %s" % (m.ran,))
    check([r for r in m.responses if "Couldn't restore the extruder motor"
                                     " current" in r],
          "no message: %s" % (m.responses,))
    m.driver.fail = False
    m.run("M906 P0")
    check(m.current() == 0.55, "M906 P0 after it: %s" % (m.current(),))
    sets = m.driver.sets
    m.run("CANCEL_PRINT")
    check(m.driver.sets == sets, "a cancel after that M906 P0")
    print("PASSED")

if __name__ == "__main__":
    main()
