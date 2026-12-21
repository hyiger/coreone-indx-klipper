#!/usr/bin/env python3
# What [homing_override] leaves when its script fails: an axis that the
# script took for homed (SET_KINEMATIC_POSITION, to get Z out of the way)
# is not homed after that, and one that was homed before stays it.  And
# its moves are by the machine, whatever a G92 has called the places of it.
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
from extras import force_move, gcode_macro, gcode_move, homing
from extras import homing_override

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
        self.moved = []
    def get_kinematics(self):
        return self
    def get_last_move_time(self):
        return 0.
    def get_position(self):
        return list(self.pos)
    def move(self, newpos, speed):
        self.pos[:len(newpos)] = newpos
        self.moved.append(tuple(newpos[:3]))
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

# G28 with one of its commands failing, after a script of g-code.  Returns
# the axes that are homed after that, whether it failed, what it ran, where
# it moved to and what the places of the machine are called then.
def home(params, homed="", fails=None, before="", calibrating=None,
         busy=False):
    printer = Printer()
    toolhead = printer.toolhead
    toolhead.homed.update(homed)
    if 'z' in homed:
        toolhead.pos[2] = 20.
    gc = gcode.GCodeDispatch(printer)
    printer.objects.update({
        'gcode': gc, 'toolhead': toolhead, 'homing': None,
        'indx_toolchanger': Value(tool=-1, calibrating=calibrating,
                                  busy=busy),
        'indx_head': Value(nozzle_present="absent")})
    ran = []
    def command(name, axes=""):
        def func(gcmd):
            ran.append(gcmd.get_commandline())
            if name == fails:
                raise gcmd.error("%s failed" % (name,))
            toolhead.homed.update(axes)
        return func
    parser = configfile.ConfigFileReader().build_fileconfig(
        "[gcode_move]\n", "test.cfg")
    gm = gcode_move.GCodeMove(
        configfile.ConfigWrapper(printer, parser, {}, "gcode_move"))
    printer.objects['gcode_move'] = gm
    gm._handle_ready()
    if fails == "G1":
        gc.register_command("G1", None)
        gc.register_command("G1", command("G1"))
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
    gc.run_script_from_command(before)
    del toolhead.moved[:]
    failed = False
    try:
        gc.run_script_from_command("G28" + params)
    except gcode.CommandError as e:
        check(fails is not None and fails in str(e), "G28%s: %s" % (params, e))
        failed = True
    return (toolhead.get_status(0.)['homed_axes'], failed, ran,
            toolhead.moved, gm.base_position[:3])

# A home of Z with a probe tells that it is over
def test_probe_home():
    class Rail:
        def get_endstops(self):
            class Endstop:
                get_position_endstop = None
            return [(Endstop(), "z")]
        def get_homing_info(self):
            class Info:
                speed, retract_dist = 5., 0.
            return Info()
    class Probe:
        def start_probe_session(self, gcmd):
            return self
        def end_probe_session(self):
            pass
    printer, told = Printer(), []
    printer.objects.update({'toolhead': printer.toolhead, 'probe': Probe()})
    printer.register_event_handler("homing:home_via_probe_end",
                                   lambda h, rails: told.append(h.get_axes()))
    state = homing.Homing(printer)
    state.set_axes([2])
    state._create_probe_gcmd = state._probing_home = lambda *args: None
    state._set_start_position = lambda pos: None
    state.home_rails([Rail()], [None, None, 10., None], [None, None, 0., None])
    check(told == [[2]], "a home with a probe told %s" % (told,))
    print("ok   the end of a home with a probe")

# What a G92 or a SET_GCODE_OFFSET before has called the places of the
# machine does not move the script anywhere else
def test_names():
    for params, homed, fails in (
            (" X Y", "", None), ("", "", None), (" X Y", "z", None),
            ("", "xyz", None), (" Z", "xyz", None),
            (" X Y", "", "COREXY_HOME"), ("", "xyz", "INDX_PICK_TOOL")):
        want = home(params, homed, fails)[3]
        for before, names in (("G92 X50 Y50 Z32", True),
                              ("G92 X50 Y50 Z-32", True),
                              ("G92 X50 Z32\nG91", True),
                              ("SET_GCODE_OFFSET Z=0.1", False)):
            got = home(params, homed, fails, before)
            moved, base = got[3:]
            if not names:
                # (that one is meant to count, for the moves of Z)
                check(len(moved) == len(want) and all(
                    [m[:2] == w[:2] and round(m[2] - w[2], 6) in (0., 0.1)
                     for m, w in zip(moved, want)])
                      and base == [0., 0., 0.1], "G28%s after %s: %s, %s"
                      % (params, before, moved, base))
                continue
            check(moved == want, "G28%s with '%s' homed after '%s' moves to"
                  " %s, and not to %s" % (params, homed, before, moved, want))
            for i, axis in enumerate("XYZ"):
                asked = axis in params or not params
                check((base[i] == 0.) == (asked or axis not in before),
                      "G28%s after '%s' leaves %s" % (params, before, base))
    print("ok   the names that G92 gives")

# Not while a dock is calibrated by hand: the head is in somebody's hand.
# The home of INDX_DOCK_ACCEPT is made while the changer is busy.
def test_calibrating():
    for params in (" X Y", "", " Z"):
        for dock in (0, 2):
            got, failed, ran, moved = home(params, "z", "being calibrated",
                                           calibrating=dock)[:4]
            check(failed and not ran and not moved and got == "z",
                  "G28%s while dock %d is calibrated: '%s' homed, ran %s,"
                  " moved %s" % (params, dock, got, ran, moved))
    got, failed, ran = home(" X Y", "", calibrating=2, busy=True)[:3]
    check(got == "xy" and not failed and "COREXY_HOME" in ran,
          "the home of INDX_DOCK_ACCEPT: '%s' homed, ran %s" % (got, ran))
    print("ok   no home while a dock is calibrated by hand")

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
        got, failed, ran = home(params, homed, fails)[:3]
        check(got == want and failed == (fails is not None),
              "G28%s with '%s' homed and %s failing: '%s' homed, not '%s'\n%s"
              % (params, homed, fails, got, want, "\n".join(ran)))
        print("ok   G28%s, '%s' homed, %s" % (
            params, homed, "%s fails" % (fails,) if fails else "as it goes"))
    test_names()
    test_calibrating()
    test_probe_home()
    print("PASSED")

if __name__ == "__main__":
    main()
