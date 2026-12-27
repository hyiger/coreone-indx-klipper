#!/usr/bin/env python3
# Run what a touchscreen moves the printer with (screen.cfg of
# coreone/macros) in the simulated machine
#
#   run_macro_screen_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_macro_cancel_test as cancel
from run_macro_filament_test import sections, MACRO_DIR
from run_sim_test import Session, check, wait_for
import run_toolchanger_test

MIDDLE = (125., 105.)
NAMES = ("_SCREEN_CHECK", "SCREEN_HOME", "_SCREEN_ASIDE", "_SCREEN_ASIDE_RUN",
         "_SCREEN_HOME_XY",
         "SCREEN_PICK", "SCREEN_PARK", "SCREEN_MOVE", "_SCREEN_MOVE_BY",
         "SCREEN_FEED", "_SCREEN_FEED_RUN", "INDX_RELEASE_NOZZLE",
         "_RELEASE_NOZZLE_ASK", "_RELEASE_NOZZLE_RUN")
# Other names for a place of the machine
RENAMED = ("G92 X100 Y100", "SET_GCODE_OFFSET X=150 Y=50")
START = 'G28 X Y\nT0 S1\nG28 Z\nG1 Z10 F600\nG1 X120 Y100 F9000\n'
# Every one of them, as the screen sends it
ALL = ("SCREEN_HOME", "SCREEN_HOME AXES=XY", "SCREEN_PICK TOOL=1",
       "SCREEN_PARK", "SCREEN_MOVE X=1", "SCREEN_MOVE Z=1",
       "SCREEN_FEED TOOL=0 LENGTH=1", "INDX_RELEASE_NOZZLE",
       "_RELEASE_NOZZLE_RUN DOCK=0")
# What a console or another screen may send (indx_gate.py looks at all of
# them; coreone/test/indx/command_gate_test.py has the whole table)
RAW = ("T1", "P0", "INDX_PICK_TOOL TOOL=1", "INDX_PARK_NOZZLE", "G28",
       "G12 S90", "INDX_TOOL_OFFSET_CALIBRATE", "BED_MESH_CALIBRATE",
       "INDX_CLEAN_TOOLS")

def build_config(cfg):
    extra = sections(os.path.join(MACRO_DIR, "screen.cfg"))
    for name in NAMES:
        check("[gcode_macro %s]" % (name,) in extra, "%s is missing" % (name,))
    return cancel.build_config(cfg) + "\n" + extra

class ScreenSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(cancel.Tests):
    def __init__(self, args, workdir):
        orig, cancel.CancelSession = cancel.CancelSession, ScreenSession
        cancel.Tests.__init__(self, args, workdir)
        cancel.CancelSession = orig
    def ok(self, script, timeout=240.):
        self.session.api.gcode_ok(script, timeout)
        self.session.api.gcode_ok("M400", 60.)
    def z(self):
        return self.session.api.query("gcode_move")['gcode_position'][2]
    def homed(self):
        return self.session.api.query("toolhead")['homed_axes']
    def tool(self):
        return self.changer()['tool']
    # (of RAW, what this printer has)
    def raw(self):
        commands = self.session.api.query("gcode")['commands']
        raw = tuple(c for c in RAW if c.split()[0] in commands)
        check(len(raw) >= 7 and raw[-1] == RAW[-1], "commands: %s" % (raw,))
        return raw
    def in_bin(self):
        self.ok("G12 S90")
        x, y = self.settled(self.machine.position)
        check(x > 255. and y > 120., "not in the waste bin: %.1f, %.1f"
              % (x, y))
    # None of them moves anything
    def refused(self, scripts, text, what):
        before = self.settled(self.machine.position)
        z = self.machine.z_position()
        for script in scripts:
            self.gcode_error(script, text)
        self.check_head_at(before, what, 0.05)
        check(abs(self.machine.z_position() - z) < 0.01
              and not self.seen(), "%s: something moved" % (what,))
        self.check_clean()

    # From a printer that knows nothing
    def test_home(self):
        self.refused(["SCREEN_MOVE X=1", "SCREEN_MOVE Z=1"], "isn't homed",
                     "before a home")
        self.refused(["SCREEN_HOME AXES=Z"], "AXES=Z", "AXES=Z")
        self.ok("SCREEN_HOME AXES=XY")
        check(self.homed() == "xy" and self.tool() == -1,
              "after AXES=XY: homed '%s', tool %s" % (self.homed(),
                                                      self.tool()))
        self.refused(["SCREEN_MOVE Z=1"], "isn't homed", "without Z")
        self.ok("SCREEN_HOME")
        check(self.homed() == "xyz" and self.tool() == 0
              and abs(self.z() - 50.) < 0.01,
              "after SCREEN_HOME: homed '%s', tool %s, Z %.2f"
              % (self.homed(), self.tool(), self.z()))
        self.check_head_at(MIDDLE, "after SCREEN_HOME", 0.3)
        self.seen()
        self.check_clean()
        # With Z homed and an offset of X and Y: the middle of the bed of
        # the machine, and not the wall of the waste bin (#271, #284), and
        # the offset is kept
        offset = (129., -5., 0.2)
        for axes in (" AXES=XY", ""):
            what = "SCREEN_HOME%s after an offset" % (axes,)
            self.ok("G1 X120 Y100 F6000\nSET_GCODE_OFFSET X=%.1f Y=%.1f"
                    " Z=%.1f" % offset)
            self.ok("SCREEN_HOME" + axes)
            self.check_head_at(MIDDLE, what, 0.3)
            move = self.session.api.query("gcode_move")
            check(run_toolchanger_test.near(move['homing_origin'][:3],
                                            offset, 0.001)
                  and abs(self.z() - 50.) < 0.01, "%s: %s" % (what, move))
            # (and back to where the tests after this one start: the
            # cleared offset leaves the head 0.2 mm above Z50)
            self.ok("SET_GCODE_OFFSET X=0 Y=0 Z=0\nG90\nG1 Z50 F720")
            move = self.session.api.query("gcode_move")
            check(run_toolchanger_test.near(move['homing_origin'][:3],
                                            (0., 0., 0.), 0.001)
                  and abs(self.z() - 50.) < 0.01,
                  "%s, the offset cleared: %s" % (what, move))
            self.check_head_at(MIDDLE, what + ", the offset cleared", 0.3)
            self.check_clean()
    def test_move(self):
        self.ok("SCREEN_MOVE X=10")
        self.check_head_at((135., 105.), "X=10", 0.3)
        self.ok("SCREEN_MOVE X=-35.0 Y=45.0")
        self.check_head_at((100., 150.), "X and Y", 0.3)
        self.ok("SCREEN_MOVE Z=5")
        check(abs(self.z() - 55.) < 0.01, "Z=5: Z %.2f" % (self.z(),))
        self.refused(["SCREEN_MOVE X=141", "SCREEN_MOVE X=-96",
                      "SCREEN_MOVE Y=51", "SCREEN_MOVE Y=-141",
                      "SCREEN_MOVE Z=-54", "SCREEN_MOVE Z=211",
                      "SCREEN_MOVE X=A"], "is allowed", "out of the area")
        # What counts is the place on the machine, not its name
        for name in RENAMED:
            self.ok("SAVE_GCODE_STATE NAME=names\n" + name)
            self.refused(["SCREEN_MOVE X=141", "SCREEN_MOVE Y=51"],
                         "is allowed", "out of the area after " + name)
            self.ok("SCREEN_MOVE X=-10 Y=10")
            self.check_head_at((90., 160.), "a move after " + name, 0.3)
            self.ok("SCREEN_MOVE X=10\nSCREEN_MOVE Y=-10")
            self.check_head_at((100., 150.), "and back after " + name, 0.3)
            self.ok("RESTORE_GCODE_STATE NAME=names")
        # In front of the last dock, with the bin behind it
        self.ok("G1 X258 Y0.7 F6000")
        self.refused(["SCREEN_MOVE Y=50", "SCREEN_MOVE X=-2 Y=150"],
                     "waste bin is in the way", "in front of the bin")
        self.refused(["SCREEN_MOVE X=2"], "is allowed", "further to the right")
        self.ok("SCREEN_MOVE X=-18.5 Y=150")
        self.check_head_at((239.5, 150.7), "past the corner of the bin", 0.3)
        # ... and where a print parks the head
        self.ok("G1 X242 Y205 F6000")
        self.ok("SCREEN_MOVE X=-50")
        self.check_head_at((192., 205.), "from the back", 0.3)
        self.check_clean()
    # With the nozzle in the waste bin: no way through its wall
    def test_bin(self):
        self.in_bin()
        self.refused(["SCREEN_MOVE X=-30", "SCREEN_MOVE Y=-50",
                      "SCREEN_MOVE X=-30 Y=-50"], "", "in the bin")
        # ... also where the place in there has another name
        for name in RENAMED:
            self.ok("SAVE_GCODE_STATE NAME=names\n" + name)
            self.refused(["SCREEN_MOVE X=-10", "SCREEN_MOVE Y=-10"],
                         "in the waste bin", "in the bin after " + name)
            self.ok("RESTORE_GCODE_STATE NAME=names")
        self.ok("SCREEN_HOME")
        self.check_head_at(MIDDLE, "home from the bin", 0.3)
        self.check_clean()
        self.in_bin()
        self.ok("SCREEN_HOME AXES=XY")
        self.check_head_at(MIDDLE, "home of X and Y from the bin", 0.3)
        self.check_clean()
        self.in_bin()
        self.seen()
        self.ok("SCREEN_PICK TOOL=1")
        check(self.seen() == ["parked in 0", "picked 1"] and self.tool() == 1,
              "a pick from the bin: tool %s" % (self.tool(),))
        self.check_clean()
        self.in_bin()
        self.ok("SCREEN_PARK")
        check(self.seen() == ["parked in 1"] and self.tool() == -1,
              "a park from the bin: tool %s" % (self.tool(),))
        self.check_clean()
        # The motors were off: X and Y are homed first
        self.ok("M84")
        self.ok("SCREEN_PICK TOOL=1")
        check(self.seen() == ["picked 1"] and self.tool() == 1,
              "a pick after M84: tool %s" % (self.tool(),))
        self.ok("SCREEN_MOVE Y=50")
        self.ok("M84")
        self.ok("SCREEN_PARK")
        check(self.seen() == ["parked in 1"] and self.tool() == -1,
              "a park after M84: tool %s" % (self.tool(),))
        self.gcode_error("SCREEN_PICK TOOL=8", "0 to 7")
        self.gcode_error("SCREEN_PICK", "0 to 7")
        self.check_clean()
    # A load that waits for the filament, and for the answer whether it
    # came out
    def test_load(self):
        self.ok("SCREEN_HOME")
        self.ok("LOAD_FILAMENT TOOL=0 FILAMENT=PLA", 500.)
        self.seen()
        self.refused(ALL, "is waiting for an answer", "a load that waits")
        self.push_filament(0)
        self.ok("_LOAD_FILAMENT_RUN", 500.)
        self.seen()
        self.refused(ALL, "is waiting for an answer", "a load that asks")
        self.ok("_LOAD_FILAMENT_DONE", 300.)
        # Aborted: the nozzle leaves the bin and is docked
        self.ok("LOAD_FILAMENT TOOL=0 FILAMENT=PLA", 500.)
        self.ok("_LOAD_FILAMENT_ABORT", 120.)
        check(self.changer()['tool'] == -1, "an aborted load is not docked")
        self.ok("SCREEN_HOME")
        self.check_head_at(MIDDLE, "home after an aborted load", 0.3)
        # A cold pull that waits
        self.ok("SET_GCODE_VARIABLE MACRO=COLD_PULL VARIABLE=step"
                " VALUE='\"pull\"'")
        self.seen()
        self.refused(ALL, "cold pull", "a cold pull that waits")
        self.ok("SET_GCODE_VARIABLE MACRO=COLD_PULL VARIABLE=step"
                " VALUE='\"none\"'")
        self.check_clean()
    # A hand at a tool in its dock, or at the head: a change that waits
    # for the old filament to be pulled out, a dock that is calibrated by
    # hand.  Nothing goes there then, and no print is set for later.
    def test_hands(self):
        api, machine = self.session.api, self.machine
        self.ok("SCREEN_HOME")
        self.seen()
        for var in ("MACRO=CHANGE_FILAMENT VARIABLE=waiting",
                    "MACRO=_FILAMENT_QUEUE VARIABLE=waiting"):
            api.gcode_ok("SET_GCODE_VARIABLE %s VALUE=True" % (var,))
            self.refused(ALL + self.raw(), "is waiting for an answer", var)
            api.gcode_ok("SET_GCODE_VARIABLE %s VALUE=False" % (var,))
        for dock in (0, 2):
            self.ok("INDX_DOCK_CALIBRATE DOCK=%d" % (dock,), 90.)
            wait_for(lambda: not machine.motors_enabled(), 1.,
                     "the motors to be turned off")
            self.seen()
            self.refused(ALL + self.raw(), "calibrated by hand",
                         "dock %d calibrated by hand" % (dock,))
            with open(os.path.join(self.gcode_dir, "later.gcode"), "w") as f:
                f.write("G4 P100\n")
            # (it is not set then: there is nothing that could start)
            err = api.gcode("PRINT_AFTER FILE=later.gcode SECONDS=1")
            time.sleep(3.)
            check(self.print_state() == "standby"
                  and "calibrated by hand" in str(err)
                  and not machine.motors_enabled(),
                  "a delayed print while dock %d is calibrated: %s, %s"
                  % (dock, self.print_state(), err))
            self.ok("INDX_DOCK_ABORT")
            # The head is still there, until somebody says that it is not
            self.refused(ALL + self.raw(), "still be in dock %d" % (dock,),
                         "dock %d given up" % (dock,))
            self.ok("INDX_DOCK_ASIDE")
        self.ok("SCREEN_HOME")
        self.check_head_at(MIDDLE, "a home after the calibration", 0.3)
        self.seen()
        self.check_clean()
    # A little filament by hand: here into the waste bin
    def test_feed(self):
        api, machine = self.session.api, self.machine
        self.ok("SCREEN_PARK")
        self.seen()
        self.refused(["SCREEN_FEED TOOL=0 LENGTH=5"], "no tool in the head",
                     "a feed without a tool")
        self.ok("SCREEN_PICK TOOL=0")
        self.in_bin()
        self.ok("G750 X0 Y87 F100")
        self.seen()
        self.refused(["SCREEN_FEED TOOL=0 LENGTH=5"],
                     "before feeding filament", "a cold feed")
        self.ok("M109 S215")
        self.refused(["SCREEN_FEED TOOL=1 LENGTH=5"], "not in the head",
                     "a feed of another tool")
        self.refused(["SCREEN_FEED TOOL=0" + a for a in
                      ("", " LENGTH=0", " LENGTH=11", " LENGTH=-60.5",
                       " LENGTH=A")], "at most 10 mm", "a length")
        # (what the printer has pulled back by itself comes forth first)
        self.ok("SCREEN_FEED TOOL=0 LENGTH=10")
        fill = machine.bin_fill
        # (so many mm, and no faster, whatever flow and speed a print left:
        # M221, M220, #192)
        self.ok("G91\nM221 S150\nM220 S150")
        start = time.monotonic()
        self.ok("SCREEN_FEED TOOL=0 LENGTH=6")
        took = time.monotonic() - start
        move = api.query("gcode_move")
        check(abs(machine.bin_fill - fill - 6.) < 0.1 and 1.8 < took < 6.
              and not move['absolute_coordinates']
              and abs(move['extrude_factor'] - 1.5) < 0.001
              and abs(move['speed_factor'] - 1.5) < 0.001,
              "a feed of 6mm: %.2fmm in %.1fs, %s"
              % (machine.bin_fill - fill, took, move))
        self.ok("G90\nM221 S100\nM220 S100")
        back = machine.get_filament(0).retracted
        self.ok("SCREEN_FEED TOOL=0 LENGTH=-4")
        check(abs(machine.get_filament(0).retracted - back - 4.) < 0.1
              and api.query("gcode_move")['absolute_coordinates'],
              "4mm back: %.2fmm" % (machine.get_filament(0).retracted - back,))
        self.ok("SCREEN_FEED TOOL=0 LENGTH=4")
        # A long way back, which is an unload once it is as far as one (the
        # load that test_load aborts leaves it unknown how far it is back)
        self.ok("SET_FILAMENT TOOL=0 TYPE=PLA")
        back = machine.get_filament(0).retracted
        self.ok("SET_INDX_RETRACTED TOOL=0 DISTANCE=%.2f" % (back,))
        for length, unloaded in ((30, False), (30, True), (60, True)):
            self.ok("SCREEN_FEED TOOL=0 LENGTH=%d" % (-length,))
            back += length
            is_back = machine.get_filament(0).retracted
            known = api.query("indx_auto_retract")['retracted'][0]
            loaded = api.query("filaments")['loaded'][0]
            check(abs(is_back - back) < 0.1
                  and (loaded == "---") == unloaded
                  and (known is None) == unloaded,
                  "%dmm further back: %.2fmm of %.2fmm, %s, %s"
                  % (length, is_back, back, loaded, known))
        # ... also where it was not known how far it was back before
        self.ok("SET_FILAMENT TOOL=0 TYPE=PLA")
        for unloaded in (False, True):
            self.ok("SCREEN_FEED TOOL=0 LENGTH=-30")
            loaded = api.query("filaments")['loaded'][0]
            check((loaded == "---") == unloaded,
                  "30mm back from an unknown place: %s" % (loaded,))
        self.ok("M104 S0")
        self.ok("SCREEN_HOME")
        self.seen()
        self.check_clean()
    # A nozzle that the head is to let go of: one that is known, and one
    # that is not
    def test_release(self):
        machine = self.machine
        def prompt():
            pos = self.session.api.output_pos()
            self.ok("INDX_RELEASE_NOZZLE")
            out = self.session.api.output_since(pos)
            check("action:prompt_show" in out, "no prompt: %s" % (out,))
            return [int(d) for d in
                    re.findall(r"\|_RELEASE_NOZZLE_RUN DOCK=(\d+)"
                               r" RELEASE=\d+\|", out)]
        self.ok("SCREEN_PICK TOOL=1")
        self.in_bin()
        self.seen()
        check(prompt() == [1], "the dock of a tool that is known")
        self.ok("_RELEASE_NOZZLE_RUN DOCK=1")
        check(self.seen() == ["parked in 1"] and self.tool() == -1,
              "tool 1 was not released")
        self.check_clean()
        self.refused(["INDX_RELEASE_NOZZLE"], "no nozzle in the head",
                     "a release without a nozzle")
        self.ok("SCREEN_PICK TOOL=1")
        self.seen()
        status = self.restart_klippy({'tool': None, 'changing': True})
        check(status['state'] == "unknown_nozzle", "state %s" % (status,))
        docks = [i for i, d in enumerate(status['docks']) if d]
        check(prompt() == docks and 0 in docks and 1 in docks,
              "the docks to choose from: %s" % (docks,))
        # The wrong one: there is a nozzle in it, and the head stops
        self.gcode_error("_RELEASE_NOZZLE_RUN DOCK=0", "Dock 0 isn't free",
                         120.)
        check(machine.head_nozzle == 1, "the nozzle after the wrong dock")
        self.check_clean()
        self.take_events()
        self.ok("_RELEASE_NOZZLE_RUN DOCK=1")
        check(self.seen() == ["parked in 1"] and machine.head_nozzle is None
              and self.changer()['state'] == "ready",
              "the nozzle was not released: %s" % (self.changer(),))
        self.check_clean()
    def test_print(self):
        self.start("screen.gcode", START + cancel.WAIT)
        wait_for(lambda: self.tool() == 0 and "xyz" == self.homed()
                 and abs(self.machine.position()[0] - 120.) < 0.2
                 and abs(self.machine.position()[1] - 100.) < 0.2, 180.,
                 "the print to get to its place", self.session.api)
        time.sleep(1.)
        self.seen()
        self.refused(ALL, "while a print is running", "in a print")
        # Into the moves of a file from outside: the print goes on with its
        # own tool.  (Its own T0 and G28 were taken.)
        self.refused(self.raw()[:-1], "only the print can move the head",
                     "a file prints")
        check(self.print_state() == "printing" and self.tool() == 0,
              "after what was sent into the print: '%s', tool %s"
              % (self.print_state(), self.tool()))
        self.live_z()
        # A load that waited when the print was started does not go on
        for name, scripts in (("waiting", ["_LOAD_FILAMENT_RUN"]),
                              ("check", ["_LOAD_FILAMENT_AGAIN",
                                         "_LOAD_FILAMENT_DONE"])):
            var = ("SET_GCODE_VARIABLE MACRO=LOAD_FILAMENT VARIABLE=%s VALUE="
                   % (name,))
            self.session.api.gcode_ok(var + "True")
            self.refused(scripts, "while a print is running",
                         "a load in a print")
            self.session.api.gcode_ok(var + "False")
        # (and the head where a pause parks it)
        self.ok("PAUSE", 60.)
        time.sleep(1.)
        self.refused(ALL, "while a print is paused", "in a pause")
        self.refused(["SCREEN_LIVE_Z Z=0.1"], "while the print is paused",
                     "the nozzle height in a pause")
        # A head without a tool gets one, and nothing else is done
        self.ok("P0")
        self.seen()
        self.refused([s for s in ALL if "PICK" not in s],
                     "while a print is paused", "paused without a tool")
        self.ok("SCREEN_PICK TOOL=0")
        check(self.seen() == ["picked 0"] and self.tool() == 0
              and self.print_state() == "paused",
              "a pick in a pause: tool %s, print '%s'"
              % (self.tool(), self.print_state()))
        self.ok("CANCEL_PRINT", 120.)
        self.idle()
        wait_for(lambda: self.offset() == 0., 8.,
                 "the nozzle height to be back at 0 after the print")
        self.refused(["SCREEN_LIVE_Z Z=0.1"], "only be changed during a print",
                     "without a print")
        self.check_clean()
    # The nozzle height of the print that runs: the nozzle is that much
    # higher or lower at once
    def offset(self):
        return self.session.api.query("gcode_move")['homing_origin'][2]
    def live_z(self):
        job, z = self.changer()['job'], self.machine.z_position()
        for value in (-0.1, -0.1, 0.25, -0.1):
            self.session.api.gcode_ok("SCREEN_LIVE_Z Z=%s JOB=%d"
                                      % (value, job))
            wait_for(lambda: abs(self.machine.z_position() - z - value)
                     < 0.011, 5., "the nozzle to be %.2f mm from where it was"
                     % (value,))
            check(self.offset() == value, "what a screen reads: %s"
                  % (self.offset(),))
        self.refused(["SCREEN_LIVE_Z Z=0.1 JOB=%d" % (job - 1,)],
                     "That print is over", "a screen of the print before")
        self.refused(["SCREEN_LIVE_Z Z=-0.6", "SCREEN_LIVE_Z"], "needs Z=",
                     "out of the range")
    def get_tests(self):
        return [self.test_startup, self.test_home, self.test_move,
                self.test_bin, self.test_load, self.test_hands,
                self.test_feed,
                self.test_print, self.test_release]

if __name__ == "__main__":
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_macro_screen_")
