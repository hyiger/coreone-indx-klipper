#!/usr/bin/env python3
# What [homing_override] leaves when its script fails: an axis that the
# script took for homed (SET_KINEMATIC_POSITION, to get Z out of the way)
# is not homed after that, and one that was homed before stays it.
#
# The script is the one of coreone/config/machine.cfg, with the commands
# that it sends made up here.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile, gcode
from extras import force_move, gcode_macro, homing_override

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Reactor:
    NEVER = 1e30
    def monotonic(self):
        return 0.
    def mutex(self, is_locked=False):
        return self
    def assert_no_pause(self):
        return self
    def __enter__(self):
        pass
    def __exit__(self, *args):
        pass

class Toolhead:
    def __init__(self):
        self.homed, self.pos = set(), [100., 100., 0., 0.]
    def get_kinematics(self):
        return self
    def get_last_move_time(self):
        return 0.
    def get_position(self):
        return list(self.pos)
    def set_position(self, pos, homing_axes=""):
        self.pos[:len(pos)] = pos
        self.homed.update(homing_axes)
    def clear_homing_state(self, axes):
        self.homed.difference_update(axes)
    def get_status(self, eventtime):
        axes = "".join([a for a in "xyz" if a in self.homed])
        return {'homed_axes': axes,
                'position': gcode.Coord(self.pos[:4])}

class Value:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return self.status

class Printer:
    config_error = configfile.error
    command_error = gcode.CommandError
    def __init__(self):
        self.reactor = Reactor()
        self.handlers, self.objects = {}, {}
        self.toolhead = Toolhead()
    def get_reactor(self):
        return self.reactor
    def get_start_args(self):
        return {}
    def is_shutdown(self):
        return False
    def register_event_handler(self, event, func):
        self.handlers.setdefault(event, []).append(func)
    def send_event(self, event, *args):
        return [func(*args) for func in self.handlers.get(event, [])]
    def lookup_object(self, name, default=configfile.sentinel):
        if name in self.objects:
            return self.objects[name]
        check(default is not configfile.sentinel, "no object %s" % (name,))
        return default
    def load_object(self, config, name, default=None):
        return self.objects.get(name)

def read_script():
    path = os.path.join(REPO_DIR, "coreone", "config", "machine.cfg")
    with open(path) as f:
        data = f.read()
    return data.split("[homing_override]\n")[1].split("\n[")[0]

# G28 with one of its commands failing.  Returns the axes that are homed
# after that, and whether it failed.
def home(params, homed="", fails=None):
    printer = Printer()
    toolhead = printer.toolhead
    toolhead.homed.update(homed)
    if 'z' in homed:
        toolhead.pos[2] = 20.
    gc = gcode.GCodeDispatch(printer)
    printer.objects.update({
        'gcode': gc, 'toolhead': toolhead, 'homing': None,
        'indx_toolchanger': Value(tool=-1),
        'indx_head': Value(nozzle_present="absent")})
    ran = []
    def command(name, axes=""):
        def func(gcmd):
            ran.append(gcmd.get_commandline())
            if name == fails:
                raise gcmd.error("%s failed" % (name,))
            toolhead.homed.update(axes)
        return func
    gc.register_command("G1", command("G1"))
    gc.register_command("G90", command("G90"))
    gc.register_command("G4", command("G4"))
    gc.register_command("COREXY_HOME", command("COREXY_HOME", "xy"))
    gc.register_command("INDX_PICK_TOOL", command("INDX_PICK_TOOL"))
    gc.register_command("G28", command("G28", "z"))
    parser = configfile.ConfigFileReader().build_fileconfig(
        "[homing_override]\n%s\n[force_move]\nenable_force_move: True\n"
        % (read_script(),), "test.cfg")
    printer.objects['gcode_macro'] = gcode_macro.PrinterGCodeMacro(
        configfile.ConfigWrapper(printer, parser, {}, "gcode_macro"))
    for name, module in (("force_move", force_move),
                         ("homing_override", homing_override)):
        config = configfile.ConfigWrapper(printer, parser, {}, name)
        if name == "force_move":
            # (its command alone: the rest of it needs steppers)
            obj = force_move.ForceMove.__new__(force_move.ForceMove)
            obj.printer = printer
            gc.register_command("SET_KINEMATIC_POSITION",
                                obj.cmd_SET_KINEMATIC_POSITION)
        else:
            printer.objects[name] = module.load_config(config)
    gc.is_printer_ready = True
    gc.gcode_handlers = gc.ready_gcode_handlers
    failed = False
    try:
        gc.run_script_from_command("G28" + params)
    except gcode.CommandError as e:
        check(fails is not None and fails in str(e), "G28%s: %s" % (params, e))
        failed = True
    return toolhead.get_status(0.)['homed_axes'], failed, ran

def main():
    for params, homed, fails, want in (
            # As it goes
            (" X Y", "", None, "xy"), ("", "", None, "xyz"),
            (" X Y", "z", None, "xyz"),
            # X and Y are not found: Z was only made up
            (" X Y", "", "COREXY_HOME", ""), ("", "", "COREXY_HOME", ""),
            # ... and stays homed if it was
            (" X Y", "z", "COREXY_HOME", "z"),
            ("", "xyz", "COREXY_HOME", "xyz"),
            # The move that gets Z out of the way
            (" X Y", "", "G1", ""),
            # No tool to home Z with: X and Y were homed by then
            ("", "", "INDX_PICK_TOOL", "xy"),
            # Z is not found
            ("", "", "G28", "xy")):
        got, failed, ran = home(params, homed, fails)
        check(got == want and failed == (fails is not None),
              "G28%s with '%s' homed and %s failing: '%s' homed, not '%s'\n%s"
              % (params, homed, fails, got, want, "\n".join(ran)))
        print("ok   G28%s, '%s' homed, %s" % (
            params, homed, "%s fails" % (fails,) if fails else "as it goes"))
    print("PASSED")

if __name__ == "__main__":
    main()
