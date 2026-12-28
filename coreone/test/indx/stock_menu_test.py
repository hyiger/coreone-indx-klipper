#!/usr/bin/env python3
# The lines of klippy's own menu on a printer with an INDX tool changer:
# klippy/extras/display/menu_indx.cfg has others in place of those that
# move the head, feed filament, restart klippy or handle a print, because
# those of menu.cfg know nothing of the docks, the waste bin, the pause of
# a print and a print that a host streams.  Both files are loaded and
# clicked as in screen_ui_test.py; what a line sends is written down.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, os, re

import screen_ui_test as screen
from screen_ui_test import StatusObject, check

Coord = collections.namedtuple('Coord', ('x', 'y', 'z', 'e'))
MACRO_DIR = os.path.join(screen.REPO_DIR, "coreone", "macros")

# (all that comes is taken: whether a command runs then is up to it)
class NotingGCode(screen.FakeGCode):
    def _run(self, gcmd):
        pass
screen.FakeGCode = NotingGCode

class Gcmd:
    error = Exception
    def __init__(self, **params):
        self.params = params
    def get(self, name, default=None):
        return self.params.get(name, default)
    def get_float(self, name, default=None, **kw):
        return self.params.get(name, default)
    def respond_info(self, msg, **kw):
        pass
    respond_raw = respond_info

class VirtualSD(StatusObject):
    def get_file_list(self, check_subdirs=False):
        return [("one.gcode", 100)]

# (how a Pause or a Cancel gets its turn: heat_cancel_test.py)
class PauseResume(StatusObject):
    is_paused = False
    def is_sent(self, script):
        return False

MACROS = ("SCREEN_HOME", "SCREEN_MOVE", "SCREEN_FEED", "UNLOAD_FILAMENT")

class Printer(screen.FakePrinter):
    def __init__(self, tool=0, macros=MACROS, pos=(125., 105., 50., 0.)):
        screen.FakePrinter.__init__(self, loaded=["PLA", "PETG"])
        self.objects.update({
            'gcode_move': StatusObject(
                position=Coord(*pos), homing_origin=Coord(0., 0., .1, 0.),
                # (a G92 has given the place other names)
                gcode_position=Coord(1., 2., 3., 0.), speed_factor=1.,
                extrude_factor=1.),
            'indx_model': StatusObject(screen_area={
                'x': [5., 240.], 'y': [10., 200.], 'z': [2., 265.]}),
            'virtual_sdcard': VirtualSD(file_path=None, is_active=False),
            'pause_resume': PauseResume(is_paused=False),
            'bed_mesh': StatusObject(), 'probe': StatusObject()})
        self.objects['extruder'].status['temperature'] = 215.
        self.objects['toolhead'].status.update(
            axis_minimum=Coord(-7., -40., -5., 0.),
            axis_maximum=Coord(260., 220., 270., 0.))
        self.objects['print_stats'].status['job_count'] = 0
        for name in macros:
            self.objects["gcode_macro " + name] = StatusObject()
        self.set_tool(tool)
    def stats(self, state, file_path=None):
        stats = self.objects['print_stats'].status
        if state == "printing" and stats['state'] != "paused":
            stats['job_count'] += 1
        stats['state'] = state
        self.objects['virtual_sdcard'].status.update(
            file_path=file_path, is_active=state == "printing")
        self.objects['idle_timeout'].status['state'] = (
            "Printing" if state == "printing" else "Ready")
    def paused(self, state):
        self.objects['pause_resume'].status['is_paused'] = state
    def host(self, state):
        self.changer.cmd_HOST_PRINT(Gcmd(STATE=state))
    # The lines of a list, as it is opened now.  (None: it is not there)
    def lines(self, *path):
        if self.menu.is_running():
            self.menu.exit()
        self.menu.begin(self.reactor.now)
        for name in path:
            if name not in self.menu_rows():
                return None
            self.menu_click(name)
        return self.menu_rows()[1:]
    # The value that is shown for a line of it
    def value(self, start):
        found = [row for row in self.menu_rows() if row.startswith(start)]
        check(len(found) == 1, "one line %r: %s" % (start, self.menu_rows()))
        return found[0]
    def click(self, name):
        return commands(self.menu_click(name))
    def edit(self, start, steps):
        return commands(self.menu_edit(self.value(start), steps))

def commands(scripts):
    return [line.strip() for script in scripts
            for line in script.split("\n") if line.strip()]

# What a print is, for whoever asks the tool changer
def a_file(p):
    p.stats("printing", "one.gcode")
def file_paused(p):
    a_file(p)
    p.changer.get_status(0.)
    p.stats("paused", "one.gcode")
    p.paused(True)
def file_m25(p):
    file_paused(p)
    p.paused(False)
def a_host(p):
    p.host("start")
def host_paused(p):
    p.host("start")
    p.host("pause")
PRINTS = (a_file, file_paused, file_m25, a_host, host_paused)

MOVES = (("Move 10mm", 10.), ("Move 1mm", 1.), ("Move 0.1mm", .1))

# The commands that move, feed, restart or start something: none is sent
# from a list that is opened in a print or in its pause, of a file or of a
# host
def test_nothing_in_a_print():
    p = Printer()
    check(p.lines("Control") == [
        "Home All", "Home X/Y", "Bed Mesh", "Steppers off", "Fan: OFF",
        "Fan speed:   0%", "Move 10mm", "Move 1mm", "Move 0.1mm"],
          "Control: %s" % (p.lines("Control"),))
    check(p.lines("Filament") == ["T0:  0 ( 215)", "Unload T0", "Feed: 5.0"],
          "Filament: %s" % (p.lines("Filament"),))
    check(p.lines("Setup")[:3] == ["Nothing to save", "Restart",
                                   "PID tuning"]
          and "Calibration" not in p.lines("Setup"),
          "Setup: %s" % (p.lines("Setup"),))
    check(p.lines("Setup", "PID tuning") == ["Tune Hotbed PID"],
          "PID tuning: %s" % (p.lines("Setup", "PID tuning"),))
    check(p.lines("Tune") is None and p.lines("OctoPrint") is None,
          "no print: %s" % (p.lines(),))
    for begin in PRINTS:
        what = begin.__name__
        p = Printer()
        begin(p)
        rows = p.lines("Control")
        check(rows == ["Fan: OFF", "Fan speed:   0%"], "%s, Control: %s"
              % (what, rows))
        check(p.lines("Filament") == ["T0:  0 ( 215)"], "%s, Filament: %s"
              % (what, p.lines("Filament")))
        check(p.lines("Setup") is None, "%s: Setup" % (what,))
        check((p.lines("Tune") is not None) == (begin in (a_file, a_host)),
              "%s: Tune" % (what,))
        check((p.lines("OctoPrint") is not None)
              == (begin in (a_host, host_paused)), "%s: OctoPrint" % (what,))

# ... nor from one that was open before
def test_open_list():
    for begin in PRINTS:
        what = begin.__name__
        p = Printer()
        p.objects['configfile'].status['save_config_pending'] = True
        p.lines("Setup")
        begin(p)
        check(p.menu_rows()[1] == "Save after print"
              and not p.click("Save after print"), "%s, Save config: %s"
              % (what, p.menu_rows()))
        for path, name in ((["Setup", "Restart"], "Restart host"),
                           (["Setup", "Restart"], "Restart FW"),
                           (["Setup", "PID tuning"], "Tune Hotbed PID")):
            p = Printer()
            p.lines(*path)
            begin(p)
            check(not p.click(name), "%s, %s" % (what, name))
        p = Printer()
        p.objects['configfile'].status['save_config_pending'] = True
        p.lines("Tools", "Dock calibration")
        begin(p)
        check(not p.click("Save after print"), "%s, the docks" % (what,))
    p = Printer()
    p.objects['configfile'].status['save_config_pending'] = True
    p.lines("Setup")
    check(p.click("Save config") == ["SAVE_CONFIG"], "Save config")
    p.lines("Setup", "Restart")
    check(p.click("Restart host") == ["RESTART"]
          and p.click("Restart FW") == ["FIRMWARE_RESTART"], "Restart")
    p.lines("Setup", "PID tuning")
    check(p.click("Tune Hotbed PID") == [
        "PID_CALIBRATE HEATER=heater_bed TARGET=60 WRITE_FILE=1"], "PID")

# A shutdown leaves the print and what was moving as it was: the restart
# has to be there
def test_shutdown():
    p = Printer()
    a_file(p)
    p.objects['webhooks'].status['state'] = "shutdown"
    check(p.lines("Setup", "Restart") == ["Restart host", "Restart FW"]
          and p.click("Restart FW") == ["FIRMWARE_RESTART"]
          and p.click("Restart host") == ["RESTART"], "after a shutdown: %s"
          % (p.lines(),))

# The homes are those that leave the waste bin first
def test_homes():
    p = Printer()
    p.lines("Control")
    check(p.click("Home All") == ["SCREEN_HOME"]
          and p.click("Home X/Y") == ["SCREEN_HOME AXES=XY"]
          and p.click("Bed Mesh") == ["SCREEN_HOME", "BED_MESH_CALIBRATE"]
          and p.click("Steppers off") == ["M84"], "Control")
    # Without those macros: the homes of klippy, and none of the rest
    p = Printer(macros=())
    check(p.lines("Control") == [
        "Home All", "Home X/Y", "Bed Mesh", "Steppers off", "Fan: OFF",
        "Fan speed:   0%"] and p.lines("Filament") == ["T0:  0 ( 215)"],
          "without the macros: %s" % (p.lines("Control"),))
    p.lines("Control")
    check(p.click("Home All") == ["G28"]
          and p.click("Home X/Y") == ["G28 X Y"]
          and p.click("Bed Mesh") == ["G28", "BED_MESH_CALIBRATE"],
          "homes without the macros")

# The moves are those of SCREEN_MOVE: by so many mm, between its limits,
# and none at all until the knob is turned
def test_moves():
    for name, step in MOVES:
        for axis, pos, low, high in (("X", 125., 5., 240.),
                                     ("Y", 105., 10., 200.),
                                     ("Z", 50., 2., 265.)):
            p = Printer()
            check(p.lines("Control", name) is not None, name)
            row = p.value("Move %s:" % (axis,))
            check(row == "Move %s:%05.1f" % (axis, pos), "%s: %s"
                  % (name, row))
            for turns in (1, -2, 0):
                got = p.edit("Move %s:" % (axis,), turns)
                want = ["SCREEN_MOVE %s=%.2f" % (axis, turns * step)]
                check(got == (want if turns else []), "%s %s, %d turns: %s"
                      % (name, axis, turns, got))
            for turns, end in ((3000, high), (-3000, low)):
                got = p.edit("Move %s:" % (axis,), turns)
                check(got == ["SCREEN_MOVE %s=%.2f" % (axis, end - pos)],
                      "%s %s to its end: %s" % (name, axis, got))
    # A head that is elsewhere, as in the waste bin, stays there until the
    # knob is turned, and goes no further out
    for pos, axis, turns, want in (
            ((251., 210., 50., 0.), "X", 0, []),
            ((251., 210., 50., 0.), "X", 5, []),
            ((251., 210., 50., 0.), "X", -1, ["SCREEN_MOVE X=-10.00"]),
            ((251., 210., 50., 0.), "Y", 0, []),
            ((125., -30., 50., 0.), "Y", -3, []),
            ((125., 105., .5, 0.), "Z", 0, []),
            ((125., 105., .5, 0.), "Z", 1, ["SCREEN_MOVE Z=10.00"])):
        p = Printer(pos=pos)
        p.lines("Control", "Move 10mm")
        got = p.edit("Move %s:" % (axis,), turns)
        check(got == want, "%s from %s, %d turns: %s"
              % (axis, pos, turns, got))

# Filament is fed by SCREEN_FEED only, to the tool that is in the head
def test_feeds():
    for name, step in MOVES:
        p = Printer(tool=1)
        p.lines("Control", name)
        for turns, length in ((1, step), (-1, -step), (200, 10.),
                              (-200, -10.)):
            got = p.edit("Move E:", turns)
            check(got == ["SCREEN_FEED TOOL=1 LENGTH=%.1f" % (length,)],
                  "%s E, %d turns: %s" % (name, turns, got))
        check(not p.edit("Move E:", 0), "%s E, not turned" % (name,))
    p = Printer(tool=1)
    p.lines("Filament")
    check(p.edit("Feed:", 0) == ["SCREEN_FEED TOOL=1 LENGTH=5.0"]
          and p.edit("Feed:", -500) == ["SCREEN_FEED TOOL=1 LENGTH=-10.0"]
          and p.edit("Feed:", 500) == ["SCREEN_FEED TOOL=1 LENGTH=10.0"]
          and p.edit("Feed:", -50) == [], "Feed")
    check(p.click("Unload T1") == ["UNLOAD_FILAMENT TOOL=1"], "Unload")
    # (SCREEN_FEED says that the head is empty)
    p = Printer(tool=None)
    p.lines("Filament")
    check(p.edit("Feed:", 0) == ["SCREEN_FEED TOOL=-1 LENGTH=5.0"]
          and p.click("No tool in head") == [], "an empty head")

# A print of the SD card: only what fits its state, also in a list that
# was opened before
def test_sd_card():
    p = Printer()
    check(p.lines("SD Card") == ["one.gcode"], "the files: %s"
          % (p.lines("SD Card"),))
    check(p.click("one.gcode") == ["M23 /one.gcode"], "a file")
    p.stats("standby", "one.gcode")
    check(p.lines("SD Card")[0] == "Start printing"
          and p.click("Start printing") == ["M24"], "a selected file")
    a_file(p)
    check(p.lines("SD Card")[:-1] == ["Pause printing", "Cancel printing"]
          and p.click("Pause printing") == ["PAUSE"]
          and p.click("Cancel printing") == ["CANCEL_PRINT"], "a print")
    # ... it ends while its list is open
    p.stats("complete")
    check(not p.click("Pause printing") and not p.click("Cancel printing"),
          "a print that is over")
    # RESUME declines what M25 has paused
    for begin, resume in ((file_paused, "RESUME"), (file_m25, "M24")):
        p = Printer()
        begin(p)
        check(p.lines("SD Card")[:-1] == ["Resume printing",
                                          "Cancel printing"]
              and p.click("Resume printing") == [resume],
              "%s: %s" % (begin.__name__, p.lines("SD Card")))
    # A print that failed and is still loaded is closed, not started
    p = Printer()
    a_file(p)
    p.stats("error", "one.gcode")
    check(p.lines("SD Card")[:-1] == ["Close failed print"]
          and p.click("Close failed print") == ["SDCARD_RESET_FILE"],
          "a failed print: %s" % (p.lines("SD Card"),))

# What the host of a print is told
def test_host_print():
    p = Printer()
    a_host(p)
    check(p.lines("OctoPrint") == ["Pause printing", "Abort printing"],
          "a host prints: %s" % (p.lines("OctoPrint"),))
    p.host("pause")
    check(p.lines("OctoPrint") == ["Resume printing", "Abort printing"],
          "a host is paused: %s" % (p.lines("OctoPrint"),))

# The height of the nozzle is set in a print only, and not far
def test_offset():
    p = Printer()
    a_file(p)
    p.lines("Tune")
    check(p.value("Offset Z:") == "Offset Z:0.100", "the offset")
    for turns, want in ((1, "0.105"), (5000, "2.000"), (-5000, "-2.000")):
        got = p.edit("Offset Z:", turns)
        check(got[-1:] == ["SET_GCODE_OFFSET Z=%s MOVE=1" % (want,)],
              "%d turns: %s" % (turns, got))
    file_paused(p)
    check(p.edit("Offset Z:", 1) == [], "an offset in a pause")

# Every macro that the menu asks for by its name is one there is, and no
# line of the menu moves an axis or the filament by itself
def test_commands():
    with open(os.path.join(screen.REPO_DIR, "klippy", "extras", "display",
                           "menu_indx.cfg")) as f:
        text = "\n".join([line for line in f.read().split("\n")
                          if not line.startswith("#")])
    macros = set()
    for name in os.listdir(MACRO_DIR):
        if name.endswith(".cfg"):
            with open(os.path.join(MACRO_DIR, name)) as f:
                macros.update(re.findall(r'(?m)^\[gcode_macro (\S+)\]',
                                         f.read()))
    named = set(re.findall(r"'gcode_macro (\w+)'", text))
    check(named == set(MACROS) and named <= macros, "the macros: %s"
          % (sorted(named),))
    ran = NotingGCode.commands_run
    check(not ran & set(["G0", "G1", "PROBE", "G92"]) and named <= ran,
          "the menu ran %s" % (sorted(ran),))

def main():
    for name, func in sorted(globals().items()):
        # (the last one looks at what the others ran)
        if name.startswith("test_") and func is not test_commands:
            func()
            print("ok   %s" % (name,))
    test_commands()
    print("stock_menu_test: all tests passed")

if __name__ == '__main__':
    main()
