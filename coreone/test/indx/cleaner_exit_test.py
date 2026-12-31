#!/usr/bin/env python3
# A command that goes across the bed by itself - a bed mesh, a resonance
# test, a home that is only made precise - with the nozzle where a wipe or
# a purge has left it: in the nozzle cleaner, behind the wall of the waste
# bin.  Such a command goes to its first place in one straight line, and
# from there that line is through the wall.  The nozzle has to be out of
# the bin by then, by the cleaner's own way: ACROSS_THE_BED of
# klippy/extras/indx_gate.py, and _goto_origin of corexy_home_refine.py.
#
# The g-code reader, the macros, the nozzle cleaner with its sequences,
# the command gate, the bed mesh with its probe points, G29, the resonance
# tester and the way of a home to its corner are the real ones, with
# [bed_mesh], [resonance_tester] and the stops as coreone/config has them.
# Made up: the toolhead, which keeps its moves, a probe that finds the bed
# wherever it is asked, an accelerometer that ends a resonance test once
# the head is at its place, the two commands of sections that the
# configuration does not have, and the tool changer but for what takes a
# nozzle out of the bin.  The walls of the bin are those of machine_sim.py.
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import configparser, math, os, re, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile, gcode
from extras import bed_mesh, corexy_home_refine, gcode_macro, gcode_move
from extras import indx_gate, indx_gcode, indx_nozzle_cleaner
from extras import indx_toolchanger, manual_probe, resonance_tester
import machine_sim

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Reactor:
    NEVER = 1e30
    NOW = 0.
    def monotonic(self):
        return 0.
    def mutex(self, is_locked=False):
        return self
    def register_timer(self, func, when):
        return func
    def pause(self, waketime):
        return waketime
    def __enter__(self):
        pass
    def __exit__(self, *args):
        pass

class Toolhead:
    def __init__(self, pos):
        self.pos = list(pos) + [0.]
        self.log = []
    def get_position(self):
        return list(self.pos)
    def move(self, newpos, speed):
        old, self.pos = self.pos, list(newpos)
        self.log.append((old[:3], list(newpos[:3]), speed))
    def manual_move(self, coord, speed):
        pos = [p if c is None else c for p, c
               in zip(self.pos, list(coord) + [None] * (4 - len(coord)))]
        self.move(pos, speed)
    def set_position(self, pos, homing_axes=""):
        self.pos = list(pos)
    def get_last_move_time(self):
        return 0.
    def wait_moves(self):
        pass
    def dwell(self, delay):
        pass
    def get_max_velocity(self):
        return 400., 7000.
    def set_max_velocities(self, *limits):
        pass
    def get_kinematics(self):
        return self
    def get_status(self, eventtime):
        return {'homed_axes': "xyz", 'extruder': "extruder",
                'axis_minimum': gcode.Coord((-1., -34.5, -5., 0.)),
                'axis_maximum': gcode.Coord((262., 206.5, 270., 0.)),
                'position': gcode.Coord(self.pos)}

# Tool 0 in the head, no question that waits, and the print that a test
# says.  What takes a nozzle out of the waste bin is the tool changer's own
class Changer:
    applied_offset = (0., 0., 0.)
    tool, unknown_nozzle = 0, False
    tool_count = 8
    finish_lock = 0.
    nominal_docks = [(x, indx_toolchanger.DEFAULT_DOCK_Y)
                     for x in indx_toolchanger.DEFAULT_DOCK_X]
    safe_y_offset = indx_toolchanger.DEFAULT_SAFE_Y_OFFSET
    dock_speed = 100.
    job = (0, None, "none")
    _has_nozzle = indx_toolchanger.IndxToolchanger._has_nozzle
    _nozzle_cleaner = indx_toolchanger.IndxToolchanger._nozzle_cleaner
    _clear_bin = indx_toolchanger.IndxToolchanger._clear_bin
    def __init__(self, printer):
        self.printer = printer
    def print_or_pause(self, *args, **kwargs):
        return self.job[2] != "none"
    def current_job(self, fresh=True):
        return self.job
    def get_questions(self):
        return []
    def get_change_waits(self, fresh=True):
        return None
    def get_change_due(self):
        return None
    def note_extruded(self, dist):
        pass

# A probe that finds the bed at Z0 wherever it is asked
class Probe:
    def __init__(self, toolhead):
        self.toolhead = toolhead
        self.results = []
        self.count = 0
    def get_status(self, eventtime):
        return {'name': "load_cell_probe"}
    def get_offsets(self, gcmd=None):
        return 0., 0., 0.
    def get_probe_params(self, gcmd=None):
        return {'lift_speed': 5., 'probe_speed': 1.2, 'samples': 1,
                'sample_retract_dist': 2., 'samples_tolerance': .1,
                'samples_tolerance_retries': 0, 'samples_result': "average"}
    def start_probe_session(self, gcmd):
        return self
    def run_probe(self, gcmd):
        x, y = self.toolhead.pos[:2]
        self.count += 1
        self.results.append(manual_probe.ProbeResult(x, y, 0., x, y, 0.))
    def pull_probed_results(self):
        res, self.results = self.results, []
        return res
    def end_probe_session(self):
        pass

# The head is at the place of a resonance test when its accelerometer is
# asked: that is as far as the test goes here
NO_CHIP = "(no accelerometer in this test)"
class Accelerometer:
    name = "indx_accelerometer"
    def start_internal_client(self):
        raise gcode.CommandError(NO_CHIP)

# A section as the shipped configuration has it: the two files that
# printer.cfg includes each have a part of it
def shipped(name):
    found = configparser.RawConfigParser(strict=False,
                                         inline_comment_prefixes=('#',))
    for path in ("machine-common.cfg", "machine.cfg"):
        with open(os.path.join(REPO_DIR, "coreone", "config", path),
                  encoding="utf-8") as f:
            parts = re.split(r'(?m)^(?=\[)', f.read())
        found.read_string("".join([p for p in parts
                                   if p.startswith("[%s]" % (name,))]))
    check(found.has_section(name), "the configuration has no [%s]" % (name,))
    return dict(found.items(name))

# An owner's own bed mesh: a wipe, and then the mesh
OWN_MESH = """
[gcode_macro BED_MESH_CALIBRATE]
rename_existing: _BED_MESH_CALIBRATE_BASE
gcode:
    G12
    _BED_MESH_CALIBRATE_BASE {rawparams}
"""
# The places that the two commands of the older sections go to: the
# measure_position of the example in belt_tune.py, and the start of the
# first pass of phase_cogging.py around its centre
BELT_PLACE = (125., 105.)
COGGING_PLACE = (125. - 35., 65. - 35.)

class Printer:
    config_error = configfile.error
    command_error = gcode.CommandError
    def __init__(self, start=(125., 100., 10.), macros=""):
        self.reactor = Reactor()
        self.handlers = {}
        self.toolhead = th = Toolhead(start)
        self.sent = []
        self.objects = {'toolhead': th}
        self.gcode = gc = gcode.GCodeDispatch(self)
        gc.register_output_handler(self.sent.append)
        self.changer = Changer(self)
        self.probe = Probe(th)
        self.objects.update({
            'gcode': gc, 'indx_toolchanger': self.changer,
            'probe': self.probe, 'indx_accelerometer': Accelerometer(),
            'configfile': type("Configfile", (), {
                'set': lambda *args: None})(),
            'webhooks': type("Webhooks", (), {
                'register_endpoint': lambda *args: None})()})
        text = "[gcode_move]\n[indx_nozzle_cleaner]\n[indx_gcode]\n"
        for name in ("bed_mesh", "resonance_tester"):
            text += "[%s]\n%s" % (name, "".join([
                "%s: %s\n" % item for item in shipped(name).items()]))
        self.config = configfile.ConfigFileReader().build_fileconfig(
            text + macros, "test.cfg")
        for name in self.config.sections():
            self.load_object(None, name)
        # The way of COREXY_HOME COARSE=0 to the point at its corner
        refine = object.__new__(corexy_home_refine.CoreXYHomeRefine)
        refine.printer, refine.toolhead = self, th
        refine.home_pos = [float(shipped("stepper_" + axis)[
            'position_endstop']) for axis in "xy"]
        refine.home_dir, refine.origin_offset, refine.speed = [-1, 1], 5., 50.
        self.origin = [pos - home_dir * refine.origin_offset for pos, home_dir
                       in zip(refine.home_pos, refine.home_dir)]
        gc.register_command("COREXY_HOME",
                            lambda gcmd: refine._goto_origin())
        for name, place in (("BELT_TUNE", BELT_PLACE),
                            ("CALIBRATE_PHASE_COGGING", COGGING_PLACE)):
            gc.register_command(name, lambda gcmd, place=place:
                                th.manual_move(list(place) + [None], 80.))
        # (what stays where the nozzle is)
        self.ran = []
        for name in ("PROBE", "LOAD_CELL_TOUCH"):
            gc.register_command(
                name, lambda gcmd: self.ran.append(gcmd.get_command()))
        self.gate = indx_gate.IndxGate(self._wrapper("indx_toolchanger"))
        gc.is_printer_ready = True
        gc.gcode_handlers = gc.ready_gcode_handlers
        self.send_event("klippy:connect")
        self.send_event("klippy:ready")
        gc.run_script("G90")
    def _wrapper(self, name):
        return configfile.ConfigWrapper(self, self.config, {}, name)
    def get_reactor(self):
        return self.reactor
    def get_start_args(self):
        return {}
    def is_shutdown(self):
        return False
    def invoke_shutdown(self, msg):
        # (an error that is none of a command: the test ends with it)
        raise
    def register_event_handler(self, event, func):
        self.handlers.setdefault(event, []).append(func)
    def send_event(self, event, *args):
        return [func(*args) for func in self.handlers.get(event, [])]
    def lookup_object(self, name, default=configfile.sentinel):
        if name in self.objects:
            return self.objects[name]
        check(default is not configfile.sentinel, "no object %s" % (name,))
        return default
    def lookup_objects(self, module=None):
        return [(n, o) for n, o in self.objects.items()
                if module is None or n.split()[0] == module]
    def load_object(self, config, name, default=None):
        if name in self.objects:
            return self.objects[name]
        module = {
            'gcode_move': gcode_move.GCodeMove,
            'gcode_macro': gcode_macro.PrinterGCodeMacro,
            'bed_mesh': bed_mesh.BedMesh,
            'resonance_tester': resonance_tester.ResonanceTester,
            'indx_gcode': indx_gcode.IndxGcode,
            'indx_nozzle_cleaner': indx_nozzle_cleaner.IndxNozzleCleaner,
            }.get(name)
        if name.startswith("gcode_macro "):
            module = gcode_macro.GCodeMacro
        if module is None:
            return default
        res = self.objects[name] = module(self._wrapper(name))
        return res
    def cleaner(self):
        return self.objects['indx_nozzle_cleaner']
    def in_cleaner(self):
        return self.cleaner().get_status(0.)['in_cleaner']
    # A line as a console sends it.  Returns its error, or None
    def send(self, line):
        try:
            self.gcode.run_script(line)
        except gcode.CommandError as e:
            return str(e)
        return None

# How deep the nozzle gets into a wall of the bin on a straight move (mm;
# the simulated machine reports a crash above machine_sim.MAX_WALL_PUSH),
# and whether its middle gets inside the wall
def wall_push(start, end, wall):
    x0, x1, y0, y1 = wall
    deepest, inside, where = 0., False, None
    steps = 2000
    for i in range(steps + 1):
        x = start[0] + (end[0] - start[0]) * i / steps
        y = start[1] + (end[1] - start[1]) * i / steps
        dx = max(x0 - x, 0., x - x1)
        dy = max(y0 - y, 0., y - y1)
        push = machine_sim.BIN_NOZZLE_RADIUS - math.hypot(dx, dy)
        if push > deepest:
            deepest, where = push, (round(x, 2), round(y, 2))
        inside = inside or (dx == 0. and dy == 0.)
    return deepest, inside, where

def crashes(log):
    found = []
    for start, end, speed in log:
        for wall in machine_sim.BIN_WALLS:
            push, inside, where = wall_push(start, end, wall)
            if inside or push > machine_sim.MAX_WALL_PUSH:
                found.append(
                    "from X%.2f Y%.2f to X%.2f Y%.2f at %.0f mm/s: the nozzle"
                    " is %.2f mm into the wall at X%.2f Y%.2f%s"
                    % (start[0], start[1], end[0], end[1], speed, push,
                       where[0], where[1],
                       ", its middle inside the wall" if inside else ""))
    return found

# What leaves the nozzle in the cleaner: at the brush, and at the place
# of a purge, further in
WIPES = ("INDX_CLEAN_NOZZLE", "G12", "G12 S30")
# What goes across the bed by itself: the line, what ends it here, and
# where the head is then (MESH: all points of the mesh were probed; ORIGIN:
# at the point that a home is made precise at)
MESH, ORIGIN = "mesh", "origin"
RESONANCES = (125., 105.)
ACROSS = (
    ("BED_MESH_CALIBRATE", None, MESH),
    ("BED_MESH_CALIBRATE PROFILE=default", None, MESH),
    ("G29 P1", None, MESH),
    ("SHAPER_CALIBRATE", NO_CHIP, RESONANCES),
    ("TEST_RESONANCES AXIS=X", NO_CHIP, RESONANCES),
    ("COREXY_HOME COARSE=0", None, ORIGIN),
    ("BELT_TUNE", None, BELT_PLACE),
    ("CALIBRATE_PHASE_COGGING", None, COGGING_PLACE))

# The nozzle in the cleaner after a line that puts it there
def wiped(wipe, macros=""):
    printer = Printer(macros=macros)
    th = printer.toolhead
    error = printer.send(wipe)
    check(error is None and not crashes(th.log), "%s: %s, %s"
          % (wipe, error, crashes(th.log)))
    check(printer.in_cleaner(), "after %s the nozzle is not in the cleaner:"
          " %s" % (wipe, th.pos))
    del th.log[:]
    return printer

def test_out_of_the_bin_first():
    failures, stayed = [], []
    for wipe in WIPES:
        for line, ends, place in ACROSS:
            printer = wiped(wipe)
            th = printer.toolhead
            at = th.pos[:2]
            error = printer.send(line)
            check(error == ends if ends is None else ends in str(error),
                  "%s after %s: %s" % (line, wipe, error))
            if place == MESH:
                check(printer.probe.count == 49, "%s after %s: %d points"
                      % (line, wipe, printer.probe.count))
            else:
                if place == ORIGIN:
                    place = printer.origin
                check(th.pos[:2] == list(place), "%s after %s ends at %s, and"
                      " not at %s" % (line, wipe, th.pos[:2], place))
            hits = crashes(th.log)
            if hits:
                failures.append("%s (nozzle at X%.2f Y%.2f), then %s: %s"
                                % (wipe, at[0], at[1], line, hits[0]))
                continue
            # (by the cleaner's way out, once: a line that happens to
            # pass the end of the wall is no way)
            left = printer.cleaner().sequence_counts['exit_cleaner']
            if left != 1 or th.log[0][1][:2] != [at[0], 163.]:
                stayed.append("%s, then %s: it left the cleaner %d times,"
                              " and went to X%.2f Y%.2f first"
                              % ((wipe, line, left) + tuple(th.log[0][1][:2])))
    check(not failures, "through the wall of the waste bin:\n  "
          + "\n  ".join(failures))
    check(not stayed, "not out of the waste bin by the cleaner's way:\n  "
          + "\n  ".join(stayed))
    print("ok   out of the waste bin first: %d commands after %d wipes"
          % (len(ACROSS), len(WIPES)))

# The mesh of an owner's macro that wipes the nozzle itself: what the
# macro took the name of is the same command
def test_macro_of_an_owner():
    printer = Printer(macros=OWN_MESH)
    th = printer.toolhead
    error = printer.send("BED_MESH_CALIBRATE")
    check(error is None and printer.probe.count == 49,
          "the mesh of a macro: %s, %d points" % (error, printer.probe.count))
    counts = printer.cleaner().sequence_counts
    check(counts['clean'] == 1, "the macro did not wipe: %s" % (counts,))
    hits = crashes(th.log)
    check(not hits, "the mesh of a macro that wipes first goes through the"
          " wall of the waste bin: %s" % (hits[:1],))
    check(counts['exit_cleaner'] == 1, "it left the cleaner %d times"
          % (counts['exit_cleaner'],))
    print("ok   ... also as the step of a macro that has the command's name")

# A command that is refused has moved nothing: the nozzle is still in the
# cleaner.  (In the pause of a print the part is on the bed.)
def test_refused():
    for line, ends, place in ACROSS:
        if line.startswith("COREXY_HOME"):
            # (X and Y may be homed in the pause of a host's print)
            continue
        printer = wiped("G12")
        printer.changer.job = (1, "host", "paused")
        error = printer.send(line)
        check(error is not None and "paused" in error, "%s in the pause of a"
              " print: %s" % (line, error))
        check(not printer.toolhead.log and printer.in_cleaner(),
              "%s was refused, and moved: %s" % (line, printer.toolhead.log))
    print("ok   ... and not when the command is refused")

# Nothing is done where nothing is in the way: from over the bed, with an
# empty head (which passes over the bin), and for what stays where the
# nozzle is or goes where it is told, as a touch that feels the wall of
# the bin from inside
def test_nothing_else():
    for line, ends, place in ACROSS:
        printer = Printer()
        error = printer.send(line)
        check(error == ends if ends is None else ends in str(error),
              "%s from over the bed: %s" % (line, error))
        counts = printer.cleaner().sequence_counts
        check(not any(counts.values()) and not crashes(printer.toolhead.log),
              "%s from over the bed: %s" % (line, counts))
    printer = wiped("G12")
    printer.changer.tool = None
    error = printer.send("SHAPER_CALIBRATE")
    counts = printer.cleaner().sequence_counts
    check(NO_CHIP in str(error) and not counts['exit_cleaner']
          and len(printer.toolhead.log) == 1,
          "an empty head over the bin: %s, %s" % (error, printer.toolhead.log))
    for line in ("PROBE", "LOAD_CELL_TOUCH AXIS=X DISTANCE=-3"):
        printer = wiped("G12 S30")
        error = printer.send(line)
        check(error is None and printer.ran == [line.split()[0]]
              and not printer.toolhead.log and printer.in_cleaner(),
              "%s in the cleaner: %s, moved %s"
              % (line, error, printer.toolhead.log))
    print("ok   ... and nothing where nothing is in the way")

def main():
    test_out_of_the_bin_first()
    test_macro_of_an_owner()
    test_refused()
    test_nothing_else()
    print("PASSED")

if __name__ == "__main__":
    main()
