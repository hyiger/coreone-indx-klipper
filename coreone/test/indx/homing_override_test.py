#!/usr/bin/env python3
# What [homing_override] leaves when its script fails: an axis that the
# script took for homed (SET_KINEMATIC_POSITION, to get Z out of the way)
# is not homed after that, and one that was homed before stays it - but for
# a Z that the script has made up another place for.  And
# its moves are by the machine, whatever a G92 or the X and Y of a
# SET_GCODE_OFFSET have called the places of it.  And so is the move of
# SCREEN_HOME (screen.cfg) to the middle of the bed after it.
#
# Nothing homes while a dock is calibrated by hand: not that script, and
# not the commands that home without it.  Those lift a velocity limit that
# is too low for a stall to be felt, and put it back.
#
# And the extension board is asked again after a homing move that failed
# before it moved.
#
# The script is the one of coreone/config/machine.cfg, with the commands
# that it sends made up here.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile, gcode
from extras import corexy_home_refine, force_move, gcode_macro, gcode_move
from extras import homing, homing_override, indx_toolchanger, mscnt_home
from extras import indx_filament_sensors, precise_home, stock_extension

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

# The [gcode_macro] sections of a file of coreone/macros that are named
def read_macros(name, names):
    with open(os.path.join(REPO_DIR, "coreone", "macros", name)) as f:
        parts = re.split(r'(?m)^(?=\[)', f.read())
    parts = [p for p in parts if p.split("]")[0][1:].split()[-1:]
             in [[n] for n in names]]
    check(len(parts) == len(names), "%s: not all of %s" % (name, names))
    return "".join(parts)

# G28 with one of its commands failing, after a script of g-code.  Returns
# the axes that are homed after that, whether it failed, what it ran, where
# it moved to and what the places of the machine are called then: the
# base of gcode_move and the offset of SET_GCODE_OFFSET, and that base
# before.  With macros (sections of g-code macros) and a script to run in
# place of G28.
def home(params, homed="", fails=None, before="", calibrating=None,
         busy=False, macros="", script=None, tool=-1):
    printer = Printer()
    toolhead = printer.toolhead
    toolhead.homed.update(homed)
    if 'z' in homed:
        toolhead.pos[2] = 20.
    gc = gcode.GCodeDispatch(printer)
    printer.objects.update({
        'gcode': gc, 'toolhead': toolhead, 'homing': None,
        'indx_toolchanger': Value(tool=tool, calibrating=calibrating,
                                  busy=busy),
        'indx_head': Value(nozzle_present="absent"),
        'indx_nozzle_cleaner': Value(in_cleaner=False),
        'indx_model': Value(bed_center=[125., 105.])})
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
    gc.register_command("M400", command("M400"))
    gc.register_command("COREXY_HOME", command("COREXY_HOME", "xy"))
    gc.register_command("INDX_PICK_TOOL", command("INDX_PICK_TOOL"))
    gc.register_command("G28", command("G28", "z"))
    parser = configfile.ConfigFileReader().build_fileconfig(
        "[homing_override]\n%s\n[force_move]\nenable_force_move: True\n%s"
        % (read_script(), macros), "test.cfg")
    printer.objects['gcode_macro'] = gcode_macro.PrinterGCodeMacro(
        configfile.ConfigWrapper(printer, parser, {}, "gcode_macro"))
    for name in parser.sections():
        if name.startswith("gcode_macro "):
            gcode_macro.load_config_prefix(
                configfile.ConfigWrapper(printer, parser, {}, name))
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
    base = gm.base_position[:3]
    failed = False
    try:
        gc.run_script_from_command(script or "G28" + params)
    except gcode.CommandError as e:
        check(fails is not None and fails in str(e), "G28%s: %s" % (params, e))
        failed = True
    return (toolhead.get_status(0.)['homed_axes'], failed, ran,
            toolhead.moved, gm.base_position[:3], gm.homing_position[:3],
            base)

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
# machine does not move the script anywhere else.  The X and Y of a
# SET_GCODE_OFFSET moved the front corner into the docks (Y=-30) or into
# the wall of the waste bin (X=248 Y=90), #271.
def test_names():
    for params, homed, fails, tool in (
            (" X Y", "", None, -1), ("", "", None, -1),
            (" X Y", "z", None, -1), ("", "xyz", None, -1),
            # (Z alone after a pickup, and with tool 0 in the head)
            (" Z", "xyz", None, -1), (" Z", "xyz", None, 0),
            (" X Y", "", "COREXY_HOME", -1),
            ("", "xyz", "INDX_PICK_TOOL", -1)):
        want = home(params, homed, fails, tool=tool)[3]
        check(fails or ("Z" in params or not params) == ((10., 10.) in [
            m[:2] for m in want]), "G28%s with '%s' homed moves to %s"
              % (params, homed, want))
        for before, names, want_offset in (
                ("G92 X50 Y50 Z32", True, None),
                ("G92 X50 Y50 Z-32", True, None),
                ("G92 X50 Z32\nG91", True, None),
                ("SET_GCODE_OFFSET Z=0.1", False, [0., 0., 0.1]),
                ("SET_GCODE_OFFSET X=0.3 Y=-0.2", False, [0.3, -0.2, 0.]),
                ("SET_GCODE_OFFSET Y=-30", False, [0., -30., 0.]),
                ("SET_GCODE_OFFSET X=248 Y=90 Z=0.1", False,
                 [248., 90., 0.1]),
                ("G92 X50 Y50 Z32\nSET_GCODE_OFFSET X=-5 Y=5 Z=0.1", False,
                 [-5., 5., 0.1])):
            got = home(params, homed, fails, before, tool=tool)
            moved, base, offset, base_before = got[3:]
            if not names:
                # The Z of an offset is meant to count, for the moves of
                # Z; its X and Y are not
                check(len(moved) == len(want) and all(
                    [m[:2] == w[:2]
                     and round(m[2] - w[2], 6) in (0., want_offset[2])
                     for m, w in zip(moved, want)]),
                      "G28%s with '%s' homed after '%s' moves to %s, and not"
                      " to %s" % (params, homed, before, moved, want))
                # ... and it is there after the home, and what a G92 has
                # called the axes that were not homed
                check(offset == want_offset
                      and base == [offset[i] if a in params or not params
                                   else base_before[i]
                                   for i, a in enumerate("XYZ")],
                      "G28%s after '%s' leaves %s, offset %s (%s before)"
                      % (params, before, base, offset, base_before))
                continue
            check(moved == want, "G28%s with '%s' homed after '%s' moves to"
                  " %s, and not to %s" % (params, homed, before, moved, want))
            for i, axis in enumerate("XYZ"):
                asked = axis in params or not params
                check((base[i] == 0.) == (asked or axis not in before),
                      "G28%s after '%s' leaves %s" % (params, before, base))
    print("ok   the names that G92 gives")

# SCREEN_HOME goes to the middle of the bed of the machine, 50 mm up,
# whatever the X and Y of a SET_GCODE_OFFSET are (#284: X=129 Y=-5 was
# the wall of the waste bin, Y=-125 the docks), and leaves the offset as
# it was
SCREEN = (read_macros("screen.cfg", ("SCREEN_HOME", "_SCREEN_ASIDE",
                                     "_SCREEN_ASIDE_RUN"))
          + read_macros("filament.cfg", ("_MACHINE_BEGIN", "_MACHINE_END",
                                         "_MACHINE_PLACES"))
          + "[gcode_macro _SCREEN_CHECK]\ngcode:\n")
def test_screen_home():
    for axes in (" AXES=XY", ""):
        for before, want_offset in (
                ("", [0., 0., 0.]),
                ("SET_GCODE_OFFSET X=129 Y=-5", [129., -5., 0.]),
                ("SET_GCODE_OFFSET Y=-125", [0., -125., 0.]),
                ("SET_GCODE_OFFSET X=129 Y=-5 Z=0.2", [129., -5., 0.2]),
                ("G92 X50 Y50\nSET_GCODE_OFFSET X=-20 Y=30 Z=0.2",
                 [-20., 30., 0.2])):
            got = home("", "xyz", before=before, macros=SCREEN,
                       script="SCREEN_HOME" + axes)
            moved, base, offset, base_before = got[3:]
            # (up first, then across)
            z = round(50. + want_offset[2], 6)
            check(len(moved) > 1
                  and [round(v, 6) for v in moved[-1]] == [125., 105., z]
                  and round(moved[-2][2], 6) == z, "SCREEN_HOME%s after '%s'"
                  " moves to %s" % (axes, before, moved))
            check(offset == want_offset
                  and base == [offset[i] if a in "XY" or not axes
                               else base_before[i]
                               for i, a in enumerate("XYZ")],
                  "SCREEN_HOME%s after '%s' leaves %s, offset %s"
                  % (axes, before, base, offset))
    print("ok   SCREEN_HOME to the middle of the bed of the machine")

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

# The commands that home without G28 look for themselves (#295): those of
# [corexy_home_refine], and of [precise_home] and [mscnt_home].  With the
# tool changer as it is, and what they turn on and move noted.
class WentOn(Exception):
    pass

class DirectHomes:
    def __init__(self, homed=""):
        self.did = did = []
        self.printer = printer = Printer()
        printer.lookup_objects = lambda module: []
        class NotedToolhead(Toolhead):
            max_accel = 5000.
            limits = 300., 5000.
            def manual_move(self, pos, speed):
                did.append("move")
            def get_max_velocity(self):
                return self.limits
            def set_max_velocities(self, velocity, accel, scv, mcr):
                self.limits = tuple([
                    old if new is None else new
                    for old, new in zip(self.limits, (velocity, accel))])
                did.append("limits")
            def dwell(self, delay):
                pass
            wait_moves = flush_step_generation = lambda self: None
        self.toolhead = toolhead = NotedToolhead()
        toolhead.homed.update(homed)
        class StepperEnable:
            steppers = {'stepper_x': False, 'stepper_y': False}
            def set_motors_enable(self, names, enable):
                self.steppers = dict(self.steppers,
                                     **{name: enable for name in names})
                did.append("motors " + ("on" if enable else "off"))
            def get_status(self, eventtime):
                return {'steppers': self.steppers}
        class Homing:
            def cmd_G28(self, gcmd):
                did.append("home")
        class Move:
            absolute_coord, speed = True, 25.
            def reset_last_position(self):
                pass
        class Config:
            def set(self, *args):
                pass
        class Stepper:
            def __init__(self, name):
                self.get_name = lambda: name
            def get_mcu_position(self):
                return 0
            def get_step_dist(self):
                return .01
        class Rail:
            def get_range(self):
                return -34.5, 206.5
        steppers = [Stepper('stepper_x'), Stepper('stepper_y')]
        toolhead.rails = [Rail(), Rail()]
        toolhead.get_steppers = lambda: steppers
        toolhead.calc_position = lambda travel: [0., 0., 0.]
        gc = self.gcode = gcode.GCodeDispatch(printer)
        printer.objects.update({
            'gcode': gc, 'toolhead': toolhead, 'homing': Homing(),
            'stepper_enable': StepperEnable(), 'gcode_move': Move(),
            'configfile': Config()})
        # (the G28 of INDX_DOCK_ACCEPT, whose script has COREXY_HOME, and
        # the one that the older modules home with)
        def run_script(script):
            if script == "G28 X Y":
                self.home("COREXY_HOME")
            elif script.startswith("G28.1"):
                did.append("home")
                raise WentOn()
        gc.run_script_from_command = run_script
        tc = self.changer = object.__new__(indx_toolchanger.IndxToolchanger)
        tc.printer, tc.toolhead, tc.gcode = printer, toolhead, gc
        tc.name, tc.calibrating, tc.busy = "indx_toolchanger", None, False
        tc.tool_count, tc.state_file, tc.stored = 8, None, {'tool': None}
        tc.auto_retract = None
        tc.xy_steppers = steppers
        tc.nominal_docks, tc.docks = [(37. * i, -29.) for i in range(8)], {}
        tc.home_clearance_docks, tc.dock_tolerance = (7,), 1.
        tc.calibration_speed, tc.calibration_current = 50., .35
        tc.calibration_backoff, tc.calibration_push = 2., 12.
        tc.calibration_retreat, tc.calibration_y_correction = 30., 1.
        tc._get_currents = lambda names: {}
        tc._set_currents = lambda currents, current=None: None
        tc._stall_move = lambda pos, speed: True
        printer.objects['indx_toolchanger'] = tc
        refine = object.__new__(corexy_home_refine.CoreXYHomeRefine)
        refine.printer, refine.toolhead, refine.gcode = printer, toolhead, gc
        refine.name, refine.steppers = "corexy_home_refine", steppers
        refine.accel, refine.speed, refine.settle_time = 1000., 100., 0.
        refine.config_velocity = 300.
        refine.safe_start = refine.safe_start_feel = 0
        refine.home_y_first, refine.home_first_again = False, True
        refine.home_pos, refine.home_dir = [-1., 206.5], [-1, 1]
        refine.origin_offset, refine.retract_dist = 5., 0.
        refine.origin, refine.plus_axis, refine.homes = None, 1, 0
        refine.calibration_homes = refine.retries = 5
        refine._check_stops = lambda: None
        def measures(func):
            did.append("move")
            raise WentOn()
        refine._run_measurements = measures
        printer.objects['corexy_home_refine'] = self.refine = refine
        precise = object.__new__(precise_home.PreciseHome)
        precise.printer, precise.toolhead, precise.gcode = (
            printer, toolhead, gc)
        precise.axis, precise.name = "X", "stepper_x"
        precise.retract, precise.tol = 15., .8
        precise.home_accel, precise.home_current = 1000., 0.
        mscnt = object.__new__(mscnt_home.MscntHome)
        mscnt.printer, mscnt.toolhead, mscnt.gcode = printer, toolhead, gc
        # (what these do next is made of the G28.1 as well)
        def goes_on(gcmd):
            did.append("home")
            raise WentOn()
        mscnt._refuse_if_phasestep_engaged = goes_on
        self.commands = {
            "COREXY_HOME": refine.cmd_COREXY_HOME,
            "COREXY_HOME_CALIBRATE": refine.cmd_COREXY_HOME_CALIBRATE,
            "COREXY_HOME_MEASURE": refine.cmd_COREXY_HOME_MEASURE,
            "PRECISE_HOME": precise.cmd_PRECISE_HOME,
            "MSCNT_HOME": mscnt.cmd_MSCNT_HOME,
            "MSCNT_HOME_CALIBRATE": mscnt.cmd_CALIBRATE,
            "MSCNT_SNAP_CALIBRATE": mscnt.cmd_SNAP_CALIBRATE,
            "CALIBRATE_HOMING_SGT": mscnt.cmd_CALIBRATE_SGT}
    # What a command turns on and moves, and its error
    def home(self, name, **params):
        try:
            self.commands[name](self.gcode.create_gcode_command(
                name, name, params))
        except WentOn:
            pass
        except gcode.CommandError as e:
            return str(e)
        return None

def test_calibrating_direct():
    # (all the commands that [corexy_home_refine] has)
    refine = corexy_home_refine.CoreXYHomeRefine
    names = [n[4:] for n in dir(refine) if n.startswith("cmd_")
             and not n.endswith("_help")]
    check(not [n for n in names if n not in DirectHomes().commands],
          "the commands of corexy_home_refine: %s" % (names,))
    # (with X and Y called homed too: a home that there is gets precise)
    direct = [(n, {}, "") for n in sorted(DirectHomes().commands)]
    direct += [("COREXY_HOME", {'REFINE': "0"}, ""),
               ("COREXY_HOME", {'COARSE': "0"}, "xy"),
               ("COREXY_HOME", {'COARSE': "0", 'SEARCH': "1"}, "xy"),
               ("COREXY_HOME_MEASURE", {'HOME': "0"}, "xy")]
    for name, params, homed in direct:
        what = " ".join([name] + ["%s=%s" % p for p in params.items()])
        for end in ("abort", "accept"):
            m = DirectHomes(homed)
            m.changer.calibrating = 2
            if 'COARSE' in params:
                m.refine.origin = [30., -2.]
            error = m.home(name, **params)
            check(error is not None and "dock 2 is being calibrated by hand"
                  in error and not m.did, "%s while a dock is calibrated by"
                  " hand: '%s', did %s" % (what, error, m.did))
            check(m.changer.calibrating == 2, "%s ended the calibration"
                  % (what,))
            if end == "abort":
                m.changer.cmd_INDX_DOCK_ABORT(
                    m.gcode.create_gcode_command("ABORT", "ABORT", {}))
            else:
                # The home of INDX_DOCK_ACCEPT itself is let through
                m.refine.origin = None
                m.changer.cmd_INDX_DOCK_ACCEPT(
                    m.gcode.create_gcode_command("ACCEPT", "ACCEPT", {}))
                check(m.refine.homes == 1 and "home" in m.did
                      and 2 in m.changer.docks,
                      "INDX_DOCK_ACCEPT did %s" % (m.did,))
                if 'COARSE' in params:
                    m.refine.origin = [30., -2.]
            check(m.changer.calibrating is None and not m.changer.busy,
                  "after the %s" % (end,))
            m.toolhead.homed.update(homed)
            del m.did[:]
            error = m.home(name, **params)
            check(error is None and [d for d in m.did
                                     if d in ("home", "move")],
                  "%s after the %s: '%s', did %s" % (what, end, error,
                                                     m.did))
    # Without a tool changer they are as they were
    m = DirectHomes()
    del m.printer.objects['indx_toolchanger']
    for name in m.commands:
        del m.did[:]
        error = m.home(name)
        check(error is None and "home" in m.did,
              "%s without a tool changer: '%s', did %s"
              % (name, error, m.did))
    print("ok   ... nor by the commands that home without G28")

# A home is made at its own limits.  At 30 mm/s and less the motors tell no
# stall (coolstep_threshold): a SET_VELOCITY_LIMIT that a print left had the
# head run on at the stops.  What was set is back after it, also after one
# that failed; a limit above that of the configuration stays.
def test_velocity_limit():
    homes = [("COREXY_HOME", {}), ("COREXY_HOME", {'REFINE': "0"}),
             ("COREXY_HOME", {'COARSE': "0"}),
             ("COREXY_HOME", {'COARSE': "0", 'SEARCH': "1"}),
             ("COREXY_HOME_CALIBRATE", {}), ("COREXY_HOME_MEASURE", {})]
    for name, params in homes:
        for accel, home_accel in ((1000., 1000.), (None, 4000.)):
            for limit, want in ((30., 300.), (300., 300.), (600., 600.)):
                for fails in (False, True):
                    m = DirectHomes("xy")
                    m.refine.accel = accel
                    if 'COARSE' in params:
                        m.refine.origin = [30., -2.]
                    m.toolhead.limits = limit, 4000.
                    seen = []
                    def moves(*args):
                        seen.append(m.toolhead.limits)
                        if fails:
                            raise gcode.CommandError("no stop")
                    m.toolhead.manual_move = moves
                    m.printer.objects['homing'].cmd_G28 = moves
                    error = m.home(name, **params)
                    what = "%s %s at %s mm/s" % (name, params, limit)
                    check((error is not None) == fails, "%s: %s"
                          % (what, error))
                    check(seen and set(seen) == {(want, home_accel)},
                          "%s: made at %s" % (what, seen))
                    check(m.toolhead.limits == (limit, 4000.),
                          "%s: leaves %s" % (what, m.toolhead.limits))
    print("ok   the velocity limit of a home")

# While a homing move runs, the extension board is not asked: not for the
# sensors of the tools, and its fans are not set.  A move that fails at its
# start (a motor driver that can not be written) has no end: the board is
# asked again all the same, right after it and after the homes that follow.
class MoveToolhead(Toolhead):
    def get_steppers(self):
        return []
    def calc_position(self, kin_spos):
        return [None, None, None]
    def flush_step_generation(self):
        pass
    def dwell(self, delay):
        pass
    def drip_move(self, newpos, speed, completion):
        self.held()

class Board:
    port_control, runtime_user, mcu = False, None, None
    def register_chip(self, name, chip):
        pass
    def add_sensor_factory(self, name, factory):
        pass
    def register_timer(self, callback, waketime=None):
        return callback

def test_board_hold():
    printer, board = Printer(), Board()
    printer.toolhead = toolhead = MoveToolhead()
    printer.reactor.register_timer = board.register_timer
    printer.reactor.register_callback = lambda callback: None
    printer.add_object = lambda name, obj: None
    gc = gcode.GCodeDispatch(printer)
    printer.objects.update({
        'gcode': gc, 'toolhead': toolhead, 'puppybus': board, 'pins': board,
        'heaters': board, 'pause_resume': None})
    parser = configfile.ConfigFileReader().build_fileconfig(
        "[stock_extension]\n[indx_filament_sensors]\n", "test.cfg")
    for name, module in (("stock_extension", stock_extension),
                         ("indx_filament_sensors", indx_filament_sensors)):
        printer.objects[name] = module.load_config(
            configfile.ConfigWrapper(printer, parser, {}, name))
    users = [printer.objects["stock_extension"],
             printer.objects["indx_filament_sensors"]]
    held, broken = [], []
    toolhead.held = lambda: held.append([bool(u.hold) for u in users])
    def driver(hmove):
        if broken:
            raise gcode.CommandError("Unable to write tmc spi 'stepper_x'")
    printer.register_event_handler("homing:homing_move_begin", driver)
    def move(gcmd):
        homing.HomingMove(printer, []).homing_move([0., 0., 0., 0.], 10.)
    gc.register_command("MOVE", move)
    gc.is_printer_ready = True
    gc.gcode_handlers = gc.ready_gcode_handlers
    def run(fails, what):
        broken[:] = [True] * fails
        del held[:]
        try:
            gc.run_script_from_command("MOVE")
            check(not fails, "%s did not fail" % (what,))
        except gcode.CommandError as e:
            check(fails and "tmc spi" in str(e), "%s: %s" % (what, e))
        check(held == [[True, True]] * (not fails),
              "%s: held while it moved: %s" % (what, held))
        check(not any([u.hold for u in users]),
              "%s: the board is not asked after it" % (what,))
    run(False, "a homing move")
    for i in range(3):
        run(True, "homing move %d that fails at its start" % (i + 1,))
    run(False, "the homing move after them")
    # A module that tries again by itself: no command has failed
    def again(gcmd):
        for fails in (True, True, False):
            broken[:] = [True] * fails
            try:
                move(gcmd)
            except gcode.CommandError:
                pass
    gc.register_command("AGAIN", again)
    gc.run_script_from_command("AGAIN")
    check(not any([u.hold for u in users]), "a home that is tried again: the"
          " board is not asked after it")
    print("ok   the extension board after a homing move that failed")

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
            ("", "", "G28", "xy"),
            # Z was homed, and is made up again once tool 0 is picked for
            # it: the rest before the probe, and the way there
            (" Z", "xyz", "G4", "xy"), ("", "xyz", "G1", "xy"),
            # ... and not before that
            (" Z", "xyz", "INDX_PICK_TOOL", "xyz")):
        got, failed, ran = home(params, homed, fails)[:3]
        check(got == want and failed == (fails is not None),
              "G28%s with '%s' homed and %s failing: '%s' homed, not '%s'\n%s"
              % (params, homed, fails, got, want, "\n".join(ran)))
        print("ok   G28%s, '%s' homed, %s" % (
            params, homed, "%s fails" % (fails,) if fails else "as it goes"))
    # With a tool in the head nothing is made up
    got = home(" Z", "xyz", "G4", tool=0)[0]
    check(got == "xyz", "G28 Z with tool 0, stopped before Z: '%s'" % (got,))
    test_names()
    test_screen_home()
    test_calibrating()
    test_calibrating_direct()
    test_velocity_limit()
    test_probe_home()
    test_board_hold()
    print("PASSED")

if __name__ == "__main__":
    main()
