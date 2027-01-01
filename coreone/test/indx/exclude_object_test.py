#!/usr/bin/env python3
# A canceled object (klippy/extras/exclude_object.py) and what the printer
# does by itself meanwhile
#
# The lines of a canceled object are not carried out, and the first ones
# after it make up for the way that was left out.  That is of the print
# alone: a tool change, the waste bin, a home and the macros (PAUSE, M600, an
# unload) move the head as they do anywhere else, and nothing of a canceled
# object is made up for where they have taken it.
#
# With the real modules (g-code, gcode_move, pause_resume, virtual_sdcard,
# the nozzle cleaner) and the macros of Mainsail and of coreone/macros.  Only
# the toolhead is made up: it keeps the moves that it gets.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, os, re, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile, gcode
from extras import exclude_object, firmware_retraction
from extras import gcode_macro, gcode_move
from extras import indx_nozzle_cleaner, pause_resume, print_stats
from extras import virtual_sdcard
import inline_executor

PARK = (125., 190.)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def near(a, b, eps=1e-6):
    return all([abs(x - y) < eps for x, y in zip(a, b)])

class Reactor:
    NEVER = 1e30
    NOW = 0.
    def __init__(self, pause):
        self.pause = pause
    def monotonic(self):
        return 0.
    def mutex(self, is_locked=False):
        return self
    def assert_no_pause(self):
        return self
    def register_timer(self, func, when):
        return func
    def __enter__(self):
        pass
    def __exit__(self, *args):
        pass

class Extruder:
    def __init__(self, name):
        self.name = name
    def get_name(self):
        return self.name

# The head: where it is, and what has moved it - ("print", from, to) for a
# move that extrudes on its way, ("move", from, to) for all others
class Toolhead:
    def __init__(self, printer):
        self.printer = printer
        self.pos = [100., 100., .2, 0.]
        self.extruder = Extruder("extruder")
        self.log = []
    def get_position(self):
        return list(self.pos)
    def get_extruder(self):
        return self.extruder
    def move(self, newpos, speed):
        old, self.pos = self.pos, list(newpos)
        check(-1. <= newpos[0] <= 262. and -34.5 <= newpos[1] <= 206.5,
              "a move out of range: %s" % (newpos,))
        prints = newpos[3] > old[3] and newpos[:2] != old[:2]
        self.log.append(("print" if prints else "move", old, list(newpos)))
    # The printer moves the head by itself, past the g-code
    def manual_move(self, coord, speed):
        pos = [p if c is None else c for p, c
               in zip(self.pos, list(coord) + [None] * (4 - len(coord)))]
        self.move(pos, speed)
        self.printer.send_event("toolhead:manual_move")
    def set_position(self, pos):
        self.pos = list(pos)
        self.printer.send_event("toolhead:set_position")
    def get_last_move_time(self):
        return 0.
    def wait_moves(self):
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

class Changer:
    applied_offset = (0., 0., 0.)
    tool = 0
    finish_lock = 0.
    nominal_docks = [(30. * i, -30.) for i in range(8)]
    safe_y_offset = 36.
    dock_speed = 100.
    def __init__(self, printer):
        self.printer, self.waits = printer, None
    def prepare_e_move(self, delta_e):
        pass
    def note_e_move(self, delta_e, own=False):
        pass
    def note_extruded(self, dist):
        pass
    def get_hands_on(self):
        return self.waits
    def get_pause_waits(self, count):
        return None
    def get_host_print(self, look=True):
        return None
    def get_change_waits(self, fresh=True):
        return None
    def get_change_due(self):
        return None
    def note_still_paused(self):
        pass
    def note_host_resumed(self):
        pass
    def is_at_print(self):
        return True
    def get_start_problem(self):
        return None
    def get_print_tool(self):
        return self.tool, self.tool
    def get_resume_problem(self, tool, gcode_tool):
        return None
    def is_in_bin(self):
        return False
    def get_bin_problem(self, was_in_bin):
        return None
    # (the print of a host, as it says: None, "running" or "paused")
    host = None
    def host_job(self, handoff=False):
        return self.host
    def current_job(self, fresh=True):
        sd = self.printer.objects['virtual_sdcard']
        if sd.is_active() or sd.is_job_paused():
            return 1, "file", "paused" if sd.is_job_paused() else "printing"
        if self.host is None:
            return 1, None, "none"
        return 1, "host", "paused" if self.host == "paused" else "printing"
    def is_line_stopped(self, line, cancelled=False):
        return False

class Value:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return self.status

class GcodeIO:
    is_dispatching = False
    def run_sent_lines(self):
        pass

class Tower:
    active = False
    def is_active(self):
        return self.active

MACROS = (("mainsail.cfg", TEST_DIR,
           ("PAUSE", "RESUME", "_TOOLHEAD_PARK_PAUSE_CANCEL",
            "_CLIENT_EXTRUDE", "_CLIENT_RETRACT")),
          ("cancel.cfg", os.path.join(TEST_DIR, "..", "..", "macros"),
           ("_BED_DOWN_AFTER_CANCEL",)))
CLIENT = """
[gcode_macro _CLIENT_VARIABLE]
variable_use_custom_pos: True
variable_custom_park_x: %.1f
variable_custom_park_y: %.1f
variable_custom_park_dz: 5.0
variable_retract: 1.0
variable_unretract: 1.0
gcode:

[gcode_macro CHANGE]
gcode:
    PAUSE
    M83
    G1 E-20 F1200
    G1 E-30 F1200
    G1 E60 F1200

[gcode_macro JOG]
gcode:
    G91
    G1 {params.TO} F600
    G90

[gcode_move]
[virtual_sdcard]
path: /tmp
[pause_resume]
[print_stats]
[exclude_object]
[indx_nozzle_cleaner]
[firmware_retraction]
retract_length: .8
""" % PARK

class Printer:
    config_error = configfile.error
    command_error = gcode.CommandError
    def __init__(self):
        self.reactor = Reactor(self._wait)
        self.handlers = {}
        self.toolhead = Toolhead(self)
        self.sent = []
        self.objects = {'toolhead': self.toolhead}
        self.gcode = gc = gcode.GCodeDispatch(self)
        gc.register_output_handler(self.sent.append)
        self.changer = Changer(self)
        self.host, self.tower = GcodeIO(), Tower()
        extruder = Value(target=215., temperature=215., can_extrude=True)
        self.objects.update({
            'gcode': gc, 'gcode_io': self.host, 'tuning_tower': self.tower,
            'indx_toolchanger': self.changer, 'extruder': extruder,
            'idle_timeout': Value(state="Printing"),
            'configfile': Value(settings={
                'pause_resume': {'recover_velocity': 50.},
                'printer': {'kinematics': "corexy"},
                'idle_timeout': {'timeout': 600.}}),
            'webhooks': type("Webhooks", (), {
                'register_endpoint': lambda *args: None})()})
        text = CLIENT
        for name, path, names in MACROS:
            with open(os.path.join(path, name), encoding="utf-8") as f:
                parts = re.split(r'(?m)^(?=\[)', f.read())
            parts = [p for p in parts if [w for w in names if p.startswith(
                "[gcode_macro %s]" % (w,))]]
            check(len(parts) == len(names), "%s: not all of %s"
                  % (name, names))
            text += "\n" + "".join(parts)
        self.config = configfile.ConfigFileReader().build_fileconfig(
            text, "test.cfg")
        for name in self.config.sections():
            self.load_object(None, name)
        self.gm = self.objects['gcode_move']
        self.sd = self.objects['virtual_sdcard']
        self.excluded = self.objects['exclude_object']
        gc.is_printer_ready = True
        gc.gcode_handlers = gc.ready_gcode_handlers
        self.send_event("klippy:connect")
        self.send_event("klippy:ready")
        # (a file that prints)
        self.sd.current_file = type("File", (), {
            'close': lambda self: None})()
        self.sd.do_resume()
        gc.run_script("G90\nM83")
    def _wrapper(self, name):
        return configfile.ConfigWrapper(self, self.config, {}, name)
    def get_reactor(self):
        return self.reactor
    def get_start_args(self):
        return {}
    def is_shutdown(self):
        return False
    # (an internal error of a command: as it is)
    def invoke_shutdown(self, msg):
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
        if name == 'aio_executor':
            return inline_executor.InlineDispatcher()
        if name in self.objects:
            return self.objects[name]
        module = {
            'gcode_macro': gcode_macro.PrinterGCodeMacro,
            'gcode_move': gcode_move.GCodeMove,
            'virtual_sdcard': virtual_sdcard.VirtualSD,
            'pause_resume': pause_resume.PauseResume,
            'print_stats': print_stats.PrintStats,
            'exclude_object': exclude_object.ExcludeObject,
            'firmware_retraction': firmware_retraction.FirmwareRetraction,
            'indx_nozzle_cleaner': indx_nozzle_cleaner.IndxNozzleCleaner,
            }.get(name)
        if module is not None:
            res = module(self._wrapper(name))
        elif name.startswith("gcode_macro "):
            res = gcode_macro.load_config_prefix(self._wrapper(name))
        else:
            return default
        self.objects[name] = res
        return res
    # A PAUSE waits for the file to stop, which it does after a line
    def _wait(self, waketime=0.):
        if self.sd.must_pause_work and self.sd.work_timer is not None:
            self.sd.work_timer = None
            if self.sd.current_file is not None:
                self.objects['print_stats'].note_pause()
    # The lines of the file, as the virtual SD card runs them, or as a host
    # sends them
    def file(self, lines):
        for line in lines:
            if self.host.is_dispatching:
                self.gcode._process_commands([line], need_ack=False)
                continue
            self.sd.cmd_from_sd = True
            self.gcode.run_script(line)
            self.sd.cmd_from_sd = False
            self._wait()
    # What a button or another client sends in between
    def send(self, script):
        host, self.host.is_dispatching = self.host.is_dispatching, False
        self.gcode.run_script(script)
        self.host.is_dispatching = host
    def moves(self):
        log, self.toolhead.log = self.toolhead.log, []
        return log
    def status(self):
        return self.excluded.get_status()

# A square with a side of 10 mm, as PrusaSlicer has them: it begins with
# the way there, and the retraction after it is of the next object
def square(name, x, y, z, end=True):
    res = ["EXCLUDE_OBJECT_START NAME=%s" % (name,), "G1 E-.8 F2400",
           "G1 X%.1f Y%.1f Z%.1f F21000" % (x, y, z + .6),
           "G1 Z%.1f F720" % (z,), "G1 E.8 F1800"]
    for dx, dy in ((10., 0.), (10., 10.), (0., 10.), (0., 0.)):
        res.append("G1 X%.1f Y%.1f E.5 F3000" % (x + dx, y + dy))
    return res + ["EXCLUDE_OBJECT_END NAME=%s" % (name,)] * end

SQUARES = {'left': (40., 30.), 'middle': (110., 100.), 'right': (170., 150.),
           'skirt': (10., 10.)}
NAMES = ("right", "middle", "left")
def layer(z):
    return sum([square(name, *(SQUARES[name] + (z,))) for name in NAMES], [])

# What was printed: the sides of the squares (to a tenth), and how much
# was extruded for them.  A side begins with a full nozzle: full is where
# the filament was the furthest, since a print follows from full on.
def printed(log, what):
    res = {}
    full = None
    for kind, old, new in log:
        if full is None:
            full = old[3]
        if kind == "print":
            check(abs(old[3] - full) < 1e-6, "%s: a side begins with %.2f mm"
                  " of filament missing" % (what, full - old[3]))
            side = tuple([round(v, 1) for v in old[:3] + new[:3]])
            res[side] = res.get(side, 0.) + new[3] - old[3]
        full = max(full, new[3])
    return res

def sides(z, *names):
    res = {}
    for name in names:
        x, y = SQUARES[name]
        x, y = [x, x + 10.], [y, y + 10.]
        corners = [(x[0], y[0]), (x[1], y[0]), (x[1], y[1]), (x[0], y[1])]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            res[a + (z,) + b + (z,)] = .5
    return res

def same(a, b):
    return set(a) == set(b) and all([abs(a[k] - b[k]) < 1e-6 for k in a])

# A print whose first layer is done, and one of its objects canceled.  (The
# first extrusions after that are carried out whatever they are of: they
# tell where the filament is.  Here they are a skirt.)
def start(name="left", host=False):
    printer = Printer()
    if host:
        printer.sd.current_file = printer.sd.work_timer = None
        printer.objects['print_stats'].reset()
        printer.host.is_dispatching = True
        printer.changer.host = "running"
    printer.file(["G1 E.8"] + layer(.2))
    if name is not None:
        printer.send("EXCLUDE_OBJECT NAME=%s" % (name,))
        printer.file(square("skirt", 10., 10., .4)[1:-1] + layer(.4))
        want = sides(.2, *NAMES)
        want.update(sides(.4, "skirt", *[n for n in NAMES if n != name]))
        check(same(printed(printer.moves(), "layer 2"), want),
              "the canceled object %s was not left out alone" % (name,))
    printer.moves()
    return printer

BIN = ("G12 S90", "G0 Z1.4", "G12 S30", "G1 E8 F1200", "G1 E.8 F1200", "G91",
       "G1 X-0.2 E0 F1200", "G1 X0.4 E.6", "G1 Y-1.2 E1.5", "G1 X-0.4 E.8",
       "G1 Y1.2 E1", "G1 X.2 E.2", "G1 E-.8 F2400", "G1 Y5 F21000", "G90",
       "G12 S91", "G0 Z1.6")

# In the waste bin no line moves the nozzle to the side by more than it says
def in_bin(log, what):
    wall = [s for s in log if s[1][0] > 254. and s[2][0] <= 254.
            and s[1][1] < 159.]
    far = [s for s in log if s[1][0] > 254. and s[2][0] <= 254.
           and not near(s[1][1:2], (163.,))]
    check(not wall and not far, "%s: out of the waste bin through its wall:"
          " %s" % (what, wall or far))

######################################################################
# Tool changes, the waste bin, a home
######################################################################

# The object that a tool prints last is canceled, the nozzle goes to the
# waste bin: "G0 Z1.4" lifts it there.  (It made up for the way to the
# canceled object, through the wall of the bin.)  And the next object of the
# next tool begins with a full nozzle and no blob, also after the first use of
# that tool, whose filament the file does not bring back as far.
def test_tool_change():
    for name in NAMES + (None,):
        for used in (True, False):
            tool_change(name, used)
    print("ok   a tool change after a canceled object")

def tool_change(name, used):
    printer = start(name)
    what = "canceled: %s" % (name,)
    printer.file(["G1 E-.8 F2400"])
    # (what G27 pulls back on its way to the dock)
    e = printer.toolhead.pos[3] - 8.
    printer.toolhead.manual_move([None, None, None, e], 30.)
    lines = [line for line in BIN if used or line != "G1 E8 F1200"]
    printer.file(lines[:1])
    place = printer.toolhead.get_position()
    printer.file(lines[1:2])
    check(near(printer.toolhead.pos, place[:2] + [1.4, e]),
          "%s: 'G0 Z1.4' in the waste bin moved the nozzle from %s to %s"
          % (what, place, printer.toolhead.pos))
    printer.file(lines[2:])
    in_bin(printer.moves(), what)
    e += 4.1 + 8. * used
    check(abs(printer.toolhead.pos[3] - e) < 1e-6,
          "%s: %.2f mm too much was purged" % (
              what, printer.toolhead.pos[3] - e))
    # (its first object needs no retraction of its own)
    lines = layer(.6)
    lines.remove("G1 E-.8 F2400")
    printer.file(lines)
    done = printed(printer.moves(), what)
    names = [n for n in NAMES if n != name]
    check(same(done, sides(.6, *names)),
          "%s: the layer after the tool change" % (what,))
    e += .8 + 2. * len(names)
    check(abs(printer.toolhead.pos[3] - e) < 1e-6,
          "%s: %.2f mm too much was extruded after the tool change"
          % (what, printer.toolhead.pos[3] - e))

# A file that changes the tool within the object: what it does in the
# waste bin is no part of that, and the rest of the object is left out
def test_tool_change_inside():
    printer = start("middle")
    lines = square("middle", 110., 100., .6)
    printer.file(square("right", 170., 150., .6))
    printer.moves()
    printer.file(lines[:6])
    check(not printer.moves(), "the canceled object was begun")
    printer.toolhead.manual_move(
        [None, None, None, printer.toolhead.pos[3] - 8.], 30.)
    printer.file(BIN + ("G1 X120 Y100 F21000", "G1 Z.6", "G1 E.8 F1800"))
    log = printer.moves()
    in_bin(log, "a tool change inside")
    e = log[0][1][3]
    check(abs(printer.toolhead.pos[3] - (e + 4.1)) < 1e-6,
          "the purge inside a canceled object: %.2f mm"
          % (printer.toolhead.pos[3] - e + 8.,))
    printer.file(lines[6:] + square("left", 40., 30., .6))
    check(same(printed(printer.moves(), "a tool change inside"),
               sides(.6, "left")), "the object was not left out to its end")
    print("ok   a tool change inside a canceled object")

# The layer changes inside of a canceled object, and the tool change behind
# it brings the head back to where it was: the next object is as high as
# the file has it, also if that does not say so again
def test_height():
    printer = start("left")
    printer.file(["EXCLUDE_OBJECT_START NAME=left", "G1 Z.6 F720",
                  "G1 X50 Y30 E.5", "EXCLUDE_OBJECT_END NAME=left"])
    place = printer.toolhead.get_position()
    check(abs(place[2] - .4) < 1e-6, "the canceled object was printed")
    for pos in ([None, None, 1.4], [60., 6., None], place[:2], place[:3]):
        printer.toolhead.manual_move(pos, 100.)
    printer.moves()
    printer.file(["EXCLUDE_OBJECT_START NAME=right", "G1 X170 Y150 F21000",
                  "G1 X180 Y150 E.5"])
    log = printer.moves()
    check(same(printed(log, "height"), {(170., 150., .6, 180., 150., .6): .5}),
          "after the tool change: %s" % (log,))
    print("ok   the height after a tool change")

# Homed inside of a canceled object: an axis is where it was homed
def test_home():
    printer = start("left")
    printer.file(["EXCLUDE_OBJECT_START NAME=left", "G1 X40 Y30 Z20 F6000"])
    rails = type("Homing", (), {'get_axes': lambda self: [0, 1, 2]})()
    printer.toolhead.set_position([10., 10., 0., printer.toolhead.pos[3]])
    printer.send_event("homing:home_via_probe_end", rails, [])
    check(near(printer.gm.last_position, (10., 10., 0.)),
          "after a home the g-code is at %s" % (printer.gm.last_position,))
    printer.moves()
    printer.send("G91\nG1 Z3 F600\nG90")
    check(near(printer.toolhead.pos, (10., 10., 3.)),
          "3 mm up after a home: %s" % (printer.toolhead.pos,))
    print("ok   a home")

# A printer with two extruders changes them inside of a canceled object: the
# retraction of the one is not made up for with the other
def test_two_extruders():
    printer = start("left")
    printer.file(["EXCLUDE_OBJECT_START NAME=left", "G1 X40 Y30 E.5",
                  "G1 E-.8 F2400"])
    printer.toolhead.extruder = Extruder("extruder1")
    printer.toolhead.pos[3] = 3.
    printer.send_event("extruder:activate_extruder")
    printer.file(["EXCLUDE_OBJECT_END NAME=left", "G1 X100 Y100", "G1 E1"])
    check(near(printer.toolhead.pos, (100., 100., .4, 4.)),
          "the second extruder is at %s" % (printer.toolhead.pos,))
    print("ok   a printer with two extruders")

######################################################################
# Macros while the g-code is inside a canceled object
######################################################################

# A pause: pulls back, goes up and to its place; a RESUME goes to where the
# file goes on, with the nozzle as it was, and the rest of the object is
# left out as before.  (at: how many of its lines have run.  With and
# without the filament pulled back by the file.)
def test_pause():
    lines = square("left", 40., 30., .6)
    for at in range(1, len(lines)):
        for script in ("PAUSE", "CHANGE"):
            for own_line in (False, True):
                for host in (False, True):
                    pause_at(lines, at, script, own_line, host)
    print("ok   a pause and a filament change")

def pause_at(lines, at, script, own_line, host):
    what = "%s at line %d of a canceled object (%s, %s)" % (
        script, at, "of the file" if own_line else "sent",
        "a host's print" if host else "a file")
    printer = start("left", host)
    printer.file(square("right", 170., 150., .6) + lines[:at])
    printer.moves()
    before = printer.toolhead.get_position()
    ahead = list(printer.gm.last_position)
    # (how far the file has the filament back there)
    back = .8 if 2 <= at < 5 else 0.
    (printer.file if own_line else lambda s: printer.send(s[0]))([script])
    log = printer.moves()
    pos = printer.toolhead.pos
    check(near(pos[:2], PARK) and abs(pos[2] - ahead[2] - 5.) < 1e-6,
          "%s: the head is at %s" % (what, pos))
    # Straight up from the print before it goes to the side
    check([new[:2] for kind, old, new in log
           if new[2] < ahead[2] + 5. - 1e-6 and new[:2] != before[:2]] == [],
          "%s: %s" % (what, log))
    feeds = [round(new[3] - old[3], 6) for kind, old, new in log
             if new[3] != old[3]]
    want = [round(-1. - back, 6)] + [-20., -30., 60.] * (script == "CHANGE")
    check(feeds == want, "%s: it fed %s and not %s" % (what, feeds, want))
    # What is sent in the pause is carried out, from anywhere
    printer.send("G91\nG1 X10 F6000\nG90")
    check(near(printer.toolhead.pos, (PARK[0] + 10., PARK[1])),
          "%s: a jog in the pause" % (what,))
    if host:
        printer.file(["G91", "G1 X-10 F6000", "G90"])
        check(near(printer.toolhead.pos, PARK),
              "%s: a jog of the host in the pause" % (what,))
    printer.send("RESUME")
    log = printer.moves()
    check(near(printer.toolhead.pos, ahead[:3]) and not printer.objects[
        'pause_resume'].is_paused, "%s: RESUME went to %s, the file is at %s"
          % (what, printer.toolhead.pos, ahead))
    check(abs(sum([new[3] - old[3] for kind, old, new in log]) - 1.) < 1e-6,
          "%s: RESUME fed %s" % (what, log))
    printer.file(lines[at:])
    check(not printer.moves(), "%s: the rest of the object was printed"
          % (what,))
    printer.file(square("middle", 110., 100., .6))
    log = printer.moves()
    if script == "PAUSE":
        # (back at where the filament was when the last side ended)
        full = before[3]
        first = [old[3] for kind, old, new in log if kind == "print"][0]
        check(abs(first - full) < 1e-6, "%s: the next object begins with"
              " %.2f mm of filament missing" % (what, full - first))
    check(set(printed(log[-4:], what)) == set(sides(.6, "middle")),
          "%s: the next object: %s" % (what, log))

# (#448, #449) What somebody moves in the middle of a canceled object, with
# the file paused by M25, printing, or the print of a host paused by that
# host: by as much as they say from where the head is, or to the place that
# they say - from the API, in the terminal of a host, or by a macro.  Then the
# rest of the object is left out as before, and the next one is as high and
# as full as ever
def test_jog():
    here = (110., 100., .4)
    for how in ("M25", "M25 behind the object", "a file prints",
                "a host's print"):
        for by in ("the API", "the terminal", "a macro"):
            if ((how == "a host's print" and by == "a macro")
                or (how == "a file prints" and by != "the API")):
                continue
            for move, want in (
                    ("X5", (115., 100., .4)), ("Y-5", (110., 95., .4)),
                    ("Z5", (110., 100., 5.4)), ("X5 Y5 Z5", (115., 105., 5.4)),
                    ("G90 X100", (100., 100., .4)),
                    ("G90 X100 Y30", (100., 30., .4)),
                    ("G90 X40 Y30", (40., 30., .4)),
                    ("G90 Z10", (110., 100., 10.))):
                if by == "a macro" and move.startswith("G90"):
                    continue
                jog(how, by, move, here, want)
    print("ok   a jog inside a canceled object")

def jog(how, by, move, here, want):
    what = "%s in a canceled object (%s, %s)" % (move, how, by)
    host = how == "a host's print"
    printer = start("left", host)
    lines = square("left", 40., 30., .6)
    # (up to the first side.  The layer has changed in there)
    at = len(lines) if how == "M25 behind the object" else 6
    printer.file(lines[:at])
    check(not printer.moves(), "%s: the object was printed" % (what,))
    if host:
        printer.changer.host = "paused"
    elif how != "a file prints":
        printer.send("M25")
    ahead = list(printer.gm.last_position)
    full = printer.toolhead.pos[3]
    check(near(printer.toolhead.pos, here), "%s: the head is at %s"
          % (what, printer.toolhead.pos))
    absolute = move.startswith("G90 ")
    if absolute:
        script = ["G1 %s F600" % (move[4:],)]
    else:
        script = ["G91", "G1 %s F600" % (move,), "G90"]
    if by == "a macro":
        script = ['JOG TO="%s"' % (move,)]
    if by == "the terminal":
        printer.host.is_dispatching = True
        printer.file(script)
        printer.host.is_dispatching = host
    else:
        printer.send("\n".join(script))
    log = printer.moves()
    check(len(log) == 1 and near(printer.toolhead.pos, want)
          and printer.toolhead.pos[3] == full,
          "%s: moved %s, and not to %s" % (what, log, want))
    # Back, and on with the print
    if not absolute:
        back = " ".join([w[0] + str(-float(w[1:])) for w in move.split()])
        printer.send('JOG TO="%s"' % (back,) if by == "a macro"
                     else "G91\nG1 %s F600\nG90" % (back,))
        check(near(printer.toolhead.pos, here)
              and near(printer.gm.last_position, ahead[:3]),
              "%s, and back: at %s, for the file at %s"
              % (what, printer.toolhead.pos, printer.gm.last_position))
        printer.moves()
    if host:
        printer.changer.host = "running"
    elif how != "a file prints":
        printer.send("M24")
    printer.file(lines[at:])
    check(not printer.moves(), "%s: the rest of the object was printed"
          % (what,))
    # (the next object does not say again how high it is)
    lines = [line for line in square("right", 170., 150., .6)
             if absolute or not line.startswith("G1 Z")]
    lines = [line.replace(" Z1.2", "") for line in lines] if not absolute \
        else lines
    printer.file(lines)
    check(same(printed(printer.moves(), what), sides(.6, "right")),
          "%s: the next object" % (what,))

# A jog that is refused, for a slip of the pen or because it is out of range:
# the head has not moved, and the file is as high as it was
def test_refused_jog():
    for by in ("the API", "the terminal"):
        for line in ("G1 Z", "G1 X30 Y30 Z1..5 F600", "G1 Z5 F0",
                     "G1 Z5 F-", "G1 Z999 F600", "G1 X999 Y30 Z5 F600",
                     "G91\nG1 Z999 F600", "G91\nG1 X5 Z1..5"):
            what = "%s in a canceled object (%s)" % (line, by)
            printer = start("left", False)
            lines = square("left", 40., 30., .6)
            printer.file(lines)
            printer.send("M25")
            place = printer.toolhead.get_position()
            ahead = list(printer.gm.last_position)
            check(near(ahead[2:3], (.6,)) and near(place[2:3], (.4,)),
                  "%s: the file is at %s, the head at %s"
                  % (what, ahead, place))
            move = printer.toolhead.move
            def limited(newpos, speed):
                if newpos[0] > 262. or newpos[2] > 270.:
                    raise printer.command_error("Move out of range")
                move(newpos, speed)
            printer.toolhead.move = limited
            try:
                if by == "the terminal":
                    printer.host.is_dispatching = True
                    printer.file(line.split("\n"))
                else:
                    printer.send(line)
            except printer.command_error:
                pass
            else:
                check(False, "%s was taken" % (what,))
            printer.host.is_dispatching = False
            check(printer.toolhead.pos == place and not printer.moves(),
                  "%s: the head is at %s" % (what, printer.toolhead.pos))
            check(near(printer.gm.last_position, ahead[:3])
                  and printer.gm.last_position[3] == ahead[3],
                  "%s: the file is at %s, not at %s"
                  % (what, printer.gm.last_position, ahead))
            # The next object does not say again how high it is
            printer.send("G90\nM24")
            printer.file([l.replace(" Z1.2", "") for l
                          in square("right", 170., 150., .6)
                          if not l.startswith("G1 Z")])
            check(same(printed(printer.moves(), what), sides(.6, "right")),
                  "%s: the next object" % (what,))
    print("ok   a jog that is refused")

# A line of a host that is refused (out of range) behind a canceled object: the
# host goes on with the next one, and what the head has to make up for is still
# to be made up for - the height, and the filament (#484)
def test_refused_line():
    for line in ("G1 X999 Y150 F21000", "G1 X170 Y150 Z999", "G1 Z999",
                 "G1 X999 Y150 E.5"):
        for at in (1, 2, 3):
            printer = start("left", True)
            printer.file(square("left", 40., 30., .6))
            move = printer.toolhead.move
            def limited(newpos, speed):
                if newpos[0] > 262. or newpos[2] > 270.:
                    raise printer.command_error("Move out of range")
                move(newpos, speed)
            printer.toolhead.move = limited
            # The next object does not say again how high it is
            lines = [l.replace(" Z1.2", "") for l
                     in square("right", 170., 150., .6)
                     if not l.startswith("G1 Z")]
            printer.file(lines[:at])
            what = "%s before %s" % (line, lines[at])
            ahead = list(printer.gm.last_position)
            for again in range(2):
                try:
                    printer.file([line])
                except printer.command_error:
                    pass
                else:
                    check(False, "%s was taken" % (what,))
                check(near(printer.gm.last_position, ahead),
                      "%s: the file is at %s, not at %s"
                      % (what, printer.gm.last_position, ahead))
            printer.file(lines[at:])
            check(same(printed(printer.moves(), what), sides(.6, "right")),
                  "%s: the next object" % (what,))
    print("ok   a line of a host that is refused")

# An object that is canceled in a pause: before it, with the filament pulled
# back for the way to it, and inside of it.  (The first extrusions of the
# file, not those of somebody in the pause, tell where the filament is.)
def test_canceled_in_a_pause():
    for at in (0, 2, 7):
        printer = start(None)
        lines = square("middle", 110., 100., .4)
        printer.file(square("right", 170., 150., .4))
        full = printer.toolhead.pos[3]
        printer.file(lines[:at])
        printer.send("PAUSE")
        place = printer.toolhead.get_position()
        printer.send("EXCLUDE_OBJECT NAME=middle")
        check(near(printer.toolhead.pos, place), "a cancel moved the head")
        printer.send("M83" + "\nG1 E5 F600\nG1 E-5 F600" * 3 + "\nRESUME")
        printer.moves()
        printer.file(lines[at:] + square("left", 40., 30., .4)
                     + layer(.6))
        log = printer.moves()
        first = [old[3] for kind, old, new in log if kind == "print"][0]
        check(at == 7 or abs(first - full) < 1e-6, "canceled in a pause at"
              " line %d: %.2f mm of filament missing" % (at, full - first))
        log = printed(log, "canceled in a pause")
        want = dict(sides(.4, "left"))
        want.update(sides(.6, "left", "right"))
        extra = set(log) - set(want)
        check(set(want) <= set(log) and len(extra) <= 4
              and extra <= set(sides(.4, "middle")),
              "canceled in a pause at line %d: %s" % (at, sorted(extra)))
    print("ok   an object that is canceled in a pause")

# What a screen sends (JOB) is for one print, for an object that this has,
# and never for its last one.  Without JOB all is as it was
def test_sent_by_a_screen():
    printer = start(None)
    printer.file(["EXCLUDE_OBJECT_DEFINE NAME=" + name
                  for name in ("left", "middle", "right")
                  if name.upper() not in [
                      o["name"] for o in printer.excluded.objects]])
    number = printer.changer.current_job(False)[0]
    skip = "EXCLUDE_OBJECT NAME=%s JOB=%d"
    def skipped():
        return list(printer.excluded.excluded_objects)
    def refused(line, text):
        before = skipped()
        try:
            printer.send(line)
        except gcode.CommandError as e:
            check(text in str(e), "%s: %s" % (line, e))
        else:
            check(False, "%s wasn't refused" % (line,))
        check(skipped() == before, "%s: %s" % (line, skipped()))
    refused(skip % ("middle", number + 1), "already over")
    refused(skip % ("other", number), "no object OTHER")
    refused("EXCLUDE_OBJECT NAME=middle JOB=x", "JOB")
    refused("EXCLUDE_OBJECT NAME=middle JOB=", "JOB")
    # (also without a name: what is asked for is of that print)
    for line in ("CURRENT=1", "RESET=1", "RESET=1 NAME=middle"):
        # (what is refused may be a reset, which skips nothing)
        for job, text in ((number + 1, "That print is already over, so nothing"
                           " was changed"), ("", "JOB")):
            refused("EXCLUDE_OBJECT %s JOB=%s" % (line, job), text)
    check(printer.excluded.next_transform is None, "a refusal did something")
    for name in ("middle", "middle", "left"):
        printer.send(skip % (name, number))
    check(skipped() == ["LEFT", "MIDDLE"], "skipped: %s" % (skipped(),))
    refused(skip % ("right", number), "is the last object")
    # (it is the last one whichever way it is named, #520)
    for current in ("RIGHT", None, "LEFT"):
        printer.excluded.current_object = current
        line = "EXCLUDE_OBJECT CURRENT=1 JOB=%d" % (number,)
        if current == "RIGHT":
            refused(line, "is the last object")
        elif current is None:
            refused(line, "no current object")
        else:
            printer.send(line)
        check(skipped() == ["LEFT", "MIDDLE"], "%s, in %s: %s" % (
            line, current, skipped()))
    printer.excluded.current_object = "RIGHT"
    printer.send("EXCLUDE_OBJECT CURRENT=1")
    check(len(skipped()) == 3, "CURRENT without JOB: %s" % (skipped(),))
    printer.send("EXCLUDE_OBJECT RESET=1 NAME=right")
    printer.excluded.current_object = None
    printer.send("EXCLUDE_OBJECT NAME=right")
    check(len(skipped()) == 3, "without JOB: %s" % (skipped(),))
    printer.send("EXCLUDE_OBJECT RESET=1 NAME=right")
    check(skipped() == ["LEFT", "MIDDLE"], "RESET: %s" % (skipped(),))
    # The print is over: its number is still the last one
    printer.sd.current_file = None
    printer.sd.work_timer = None
    if printer.changer.current_job(False)[2] == "none":
        refused(skip % ("right", number), "already over")
    print("ok   an object that a screen skips")

# Two canceled objects, one after the other, and a retraction between them:
# the lift after them is straight up from the last one that was printed
# What a screen may send is listed (covers of screen.cfg), as a printer that
# does not know a parameter ignores it.  JOB and CHANGE of M600 are tried in
# print_change_test.py, JOB of a cancel and a pause in heat_cancel_test.py.
# The others: change_retry_test.py, print_check_test.py, live_z_test.py,
# screen_feed_test.py, tool_mapping_test.py, file_version_test.py
def test_listed_for_screens():
    path = os.path.join(REPO_DIR, "coreone", "macros", "screen.cfg")
    with open(path) as f:
        found = re.findall(r"^variable_covers: (.*)$", f.read(), re.M)
    check(found and ast.literal_eval(found[0]) == [
        "job", "change", "last_object", "change_ask", "print_check",
        "live_z_from", "feed_max_back", "join_material", "jobs", "pause",
        "file", "tool_record", "tool_nozzle", "resume_fan"],
          "the list for screens: %s" % (found,))
    sent = object.__new__(pause_resume.PauseResume)
    sent.gcode = start(None).gcode
    for name in ("CANCEL_PRINT", "PAUSE", "RESUME"):
        line = "%s JOB=12" % (name,)
        gcmd = sent.gcode.get_single_command(line)
        check(sent.is_sent(line)
              and sent.split_job(gcmd, line) == (12, None, False, name),
              "%s with JOB" % (name,))
    line = "RESUME JOB=12 PAUSE=3"
    check(sent.split_job(sent.gcode.get_single_command(line), line)
          == (12, 3, False, "RESUME"), "RESUME with PAUSE")
    line = "RESUME JOB=12 PAUSE=3 FAN=0"
    check(sent.split_job(sent.gcode.get_single_command(line), line)
          == (12, 3, True, "RESUME"), "RESUME with FAN")

def test_two_canceled():
    printer = start("left")
    printer.send("EXCLUDE_OBJECT NAME=middle")
    printer.file(square("right", 170., 150., .6))
    place = printer.toolhead.get_position()
    printer.moves()
    printer.file(square("middle", 110., 100., .6) + ["G1 E-.8 F2400"]
                 + square("left", 40., 30., .6) + ["G1 Z1.8 F720"])
    check(near(printer.toolhead.pos, place[:2] + [1.8]),
          "a lift after two canceled objects, from %s to %s"
          % (place, printer.toolhead.pos))
    printer.file(square("right", 170., 150., .8))
    check(same(printed(printer.moves()[-5:], "two canceled objects"),
               sides(.8, "right")), "the object after two canceled ones")
    print("ok   two canceled objects after one another")

# A file with G10 and G11 for its retractions: those of a canceled object
# are left out as well
def test_firmware_retraction():
    printer = start("middle")
    way = {"G1 E-.8 F2400": "G10", "G1 E.8 F1800": "G11"}
    lines = [way.get(line, line) for line in layer(.6)]
    end = lines.index("EXCLUDE_OBJECT_START NAME=middle")
    printer.file(lines[:end])
    full = printer.toolhead.pos[3]
    log = printer.moves()
    printer.file(lines[end:2 * end])
    check(not printer.moves(), "a G10 or G11 of a canceled object was run")
    printer.file(lines[2 * end:])
    done = printed(log + printer.moves(), "firmware retraction")
    check(same(done, sides(.6, "right", "left"))
          and abs(printer.toolhead.pos[3] - full - 2.) < 1e-6,
          "a file with G10 and G11: %s" % (sorted(done),))
    print("ok   the retractions of the firmware")

# A G10 that is refused (the nozzle is cold): its G91 is over with it, and the
# next one pulls the filament back (#484)
def test_refused_retraction():
    printer = start(None, True)
    move = printer.gm.move_with_transform
    def cold(newpos, speed):
        raise printer.command_error("Extrude below minimum temp")
    for code in ("G10", "G11"):
        printer.gm.move_with_transform = cold
        try:
            printer.file([code])
        except printer.command_error:
            pass
        else:
            check(False, "a cold %s was taken" % (code,))
        printer.gm.move_with_transform = move
        check(printer.gm.absolute_coord, "the g-code is relative after a %s"
              " that was refused" % (code,))
        printer.moves()
        printer.file([code, "G1 X60 Y60 F6000"])
        (_, old, new), (_, _, place) = printer.moves()
        check((new[3] < old[3]) == (code == "G10") and place[:2] == [60., 60.],
              "%s and a move after it: %s, %s" % (code, new, place))
    print("ok   a firmware retraction that is refused")

# All objects canceled: the printer goes nowhere, but a pause parks and the
# end of the file ends it
def test_all_canceled():
    printer = start("left")
    printer.send("EXCLUDE_OBJECT NAME=right\nEXCLUDE_OBJECT NAME=middle")
    place = printer.toolhead.get_position()
    for z in range(3, 400):
        printer.file(layer(.2 * z))
    check(not printer.moves(), "all canceled, and it moves")
    printer.send("PAUSE")
    check(near(printer.toolhead.pos, PARK + (79.8 + 5.,)),
          "all canceled, a pause: %s from %s" % (printer.toolhead.pos, place))
    printer.send("RESUME")
    printer.file(["G1 Z80.8 F720", "G1 X242 Y205 F10200"])
    check(near(printer.toolhead.pos, (242., 205., 80.8)),
          "all canceled, the end: %s" % (printer.toolhead.pos,))
    print("ok   all objects canceled")

# The list is emptied (EXCLUDE_OBJECT RESET=1): the object is printed again
def test_reset():
    printer = start("left")
    lines = square("left", 40., 30., .6)
    printer.file(square("middle", 110., 100., .6) + lines[:5])
    printer.send("PAUSE\nEXCLUDE_OBJECT RESET=1\nRESUME")
    printer.moves()
    printer.file(lines[5:])
    check(same(printed(printer.moves(), "reset"), sides(.6, "left")),
          "after EXCLUDE_OBJECT RESET=1 the object is not printed")
    print("ok   the list of canceled objects is emptied")

######################################################################
# After the print
######################################################################

# A print that is canceled while its g-code is inside a canceled object:
# the bed goes down, what is sent then is carried out, and nothing is left
# of the objects
def test_cancel():
    for host in (False, True):
        for paused in (False, True):
            for tower in (False, True):
                cancel(host, paused, tower)
    print("ok   a print that is canceled")

def cancel(host, paused, tower):
    what = "a %s print canceled %s%s" % (
        "host's" if host else "file's",
        "in its pause" if paused else "while it prints",
        ", with a tuning tower" if tower else "")
    printer = start("left", host)
    printer.file(["EXCLUDE_OBJECT_START NAME=left", "G1 X40 Y30 Z20 F6000"])
    if paused:
        printer.send("PAUSE")
    printer.tower.active = tower
    printer.send("CANCEL_PRINT")
    check(printer.status() == {'objects': [], 'excluded_objects': [],
                               'current_object': None}, "%s leaves %s"
          % (what, printer.status()))
    place = printer.toolhead.get_position()
    check(near(printer.gm.last_position, place[:3]),
          "%s: the head is at %s, for the g-code at %s"
          % (what, place, printer.gm.last_position))
    printer.moves()
    printer.host.is_dispatching = True
    printer.file(["G91", "G1 X5 E-5 F600", "G90"])
    check(near(printer.toolhead.pos, (place[0] + 5., place[1], place[2],
                                      place[3] - 5.)),
          "%s: moved to %s after it" % (what, printer.toolhead.pos))
    printer.send("_BED_DOWN_AFTER_CANCEL")
    check(printer.toolhead.pos[2] == 100. and near(
        printer.toolhead.pos, (place[0] + 5., place[1])),
          "%s: the bed is at %s" % (what, printer.toolhead.pos))

# A print of a host that is over leaves no object to the next one, which may
# have one of the same name.  (One that is seen by its moves has sent its
# objects by then.)
def test_host_print_over():
    for state, marked, over in (("end", True, True), ("end", False, True),
                                ("start", True, True),
                                ("start", False, False)):
        printer = start("left", host=True)
        printer.send_event("indx_toolchanger:host_print", state, marked)
        printer.moves()
        printer.file(layer(.6))
        check(same(printed(printer.moves(), "the next print"),
                   sides(.6, *NAMES[:3 if over else 2])),
              "the next print of a host (%s, marked: %s)" % (state, marked))
    print("ok   a print of a host after another")

# So are those of a file at its normal end, also if that comes inside of a
# canceled object: a host that prints then may say nothing (no HOST_PRINT), and
# has parts of the same names.  Not in a pause of the file
def test_file_print_over():
    for end in (True, False):
        for state, over in (("none", True), ("paused", False)):
            printer = start("left")
            printer.file(square("left", 40., 30., .4, end=end))
            check(not printed(printer.moves(), "the last lines"), "canceled")
            printer.send_event("indx_toolchanger:job", 1, "file", state,
                               "printing")
            check(printer.status()['excluded_objects']
                  == ([] if over else ["LEFT"]) and printer.status()[
                      'current_object'] == (
                          "LEFT" if not (end or over) else None),
                  "%s: %s" % (state, printer.status()))
            if over:
                printer.sd.work_timer = None
                printer.objects['print_stats'].note_complete()
                printer.host.is_dispatching = True
                printer.changer.host = "running"
            else:
                printer.file(["EXCLUDE_OBJECT_END NAME=left"] * (not end))
            printer.file(layer(.6))
            check(same(printed(printer.moves(), "the next lines"),
                       sides(.6, *NAMES[:3 if over else 2])),
                  "after a file (%s, its end: %s)" % (state, end))
    print("ok   a print of a host after one of a file")

# (#444) A file is selected while a host prints, or before: it is not what
# prints, and the canceled objects are those of the print of the host.  They
# are forgotten with that print, and once the file does print
def test_selected_file():
    with tempfile.TemporaryDirectory() as sd_dir:
        with open(os.path.join(sd_dir, "good.gcode"), "w") as f:
            f.write("G1 X1\n")
        def select(printer, name="good.gcode"):
            printer.sd.sdcard_dirname = sd_dir
            try:
                printer.send("M23 " + name)
            except gcode.CommandError:
                check(name == "missing.gcode", "M23 " + name)
        def prints(printer, z, names, what):
            printer.moves()
            printer.file(layer(z))
            check(same(printed(printer.moves(), what), sides(z, *names)),
                  what)
        two = [n for n in NAMES if n != "left"]
        for name in ("good.gcode", "missing.gcode"):
            for state in ("running", "paused"):
                printer = start("left", host=True)
                printer.changer.host = state
                select(printer, name)
                printer.changer.host = "running"
                prints(printer, .6, two, "after M23 %s in the print of a host"
                       " (%s)" % (name, state))
        # The next print of the host, with that file still selected
        printer = start("left", host=True)
        select(printer)
        for state in ("end", "start"):
            printer.send_event("indx_toolchanger:host_print", state, True)
        check(printer.sd.current_file is not None, "no file is selected")
        prints(printer, .6, NAMES, "the next print, with a file selected")
        # ... or the file prints: its objects are others
        printer = start("left", host=True)
        select(printer)
        check(printer.status()['excluded_objects'] == ["LEFT"], "M23")
        printer.changer.host = None
        printer.send("M24")
        check(not printer.status()['excluded_objects'], "M24 of a file that"
              " was selected in the print of a host: %s" % (printer.status(),))
        # With no print of a host
        printer = start("left")
        printer.send("M25\nSDCARD_RESET_FILE")
        check(not printer.status()['excluded_objects'], "no file any more")
    print("ok   a file that is selected in the print of a host")

# The script of a print that stops with an error is no part of it
def test_on_error():
    printer = start("left")
    printer.file(["EXCLUDE_OBJECT_START NAME=left", "G1 X40 Y30 Z20 F6000"])
    printer.moves()
    printer.sd.on_error_running = True
    printer.file(["G91", "G1 Z5 F600", "G90"])
    check(near(printer.toolhead.pos[2:3], (25.,)),
          "the script of an error: %s" % (printer.toolhead.pos,))
    print("ok   the script of a print that stops with an error")

# A host hands its print to the virtual SD card, and ends its own: the
# objects are those of the file
def test_handed_over():
    printer = start("left")
    printer.send_event("indx_toolchanger:host_print", "end", True)
    printer.moves()
    printer.file(layer(.6))
    check(same(printed(printer.moves(), "handed over"),
               sides(.6, "middle", "right")),
          "the end of a host's print brought the canceled object back")
    print("ok   a print that a host handed to the virtual SD card")

TESTS = [test_tool_change, test_tool_change_inside, test_height, test_home,
         test_two_extruders,
         test_pause, test_canceled_in_a_pause, test_sent_by_a_screen,
         test_listed_for_screens, test_two_canceled,
         test_firmware_retraction, test_all_canceled, test_reset,
         test_cancel, test_host_print_over, test_file_print_over,
         test_on_error, test_handed_over,
         test_jog, test_refused_jog, test_refused_line,
         test_refused_retraction, test_selected_file]

if __name__ == "__main__":
    # (one by its name: test_pause)
    for test in TESTS:
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            test()
