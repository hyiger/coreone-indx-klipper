#!/usr/bin/env python3
# Cancel a print in the simulated machine: cancel.cfg of coreone/macros
# with Mainsail's CANCEL_PRINT, and the vent of the chamber.  And the pause
# of a print whose heat break fan has stopped, or whose tool change failed
# (tool_change.cfg).  And a pause at a layer that Mainsail was asked for,
# in the print after the one that did not get to it.
#
#   run_macro_cancel_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_macro_filament_test as filament
from run_macro_filament_test import sections, MACRO_DIR, MAINSAIL_CFG
from run_sim_test import Session, check, wait_for
import run_toolchanger_test

MAINSAIL = ("gcode_macro CANCEL_PRINT", "gcode_macro SET_PAUSE_NEXT_LAYER",
            "gcode_macro SET_PAUSE_AT_LAYER",
            "gcode_macro SET_PRINT_STATS_INFO")
MACHINE_CFG = os.path.join(MACRO_DIR, "..", "config", "machine-common.cfg")
PARKED = (242., 205.)
# The tool changes of the sample print, as the slicer has them: from the
# first tool to the second one in its first layer, and back in the second
CHANGES = ("; Change Tool0 -> Tool1 (layer 0)", "; Change Tool1 -> Tool0"
           " (layer 1)")
CHANGE_END = "M573 R\n"
START = 'G28 X Y\nCHAMBER_VENT PRINT="%s"\nT0 S1\nG28 Z\nG1 Z10 F600\n'
WAIT = "G4 P200\n" * 600
# (a step of a macro that fails ends the print, whatever tool_change.cfg does)
PICK_MACRO = """
[gcode_macro PICK_IN_A_MACRO]
gcode:
    T1
"""

def build_config(cfg):
    cfg = filament.build_config(cfg)
    extra = sections(MAINSAIL_CFG, MAINSAIL)
    extra += sections(os.path.join(MACRO_DIR, "cancel.cfg"))
    extra += sections(os.path.join(MACRO_DIR, "tool_change.cfg"))
    extra += sections(MACHINE_CFG, ("indx_heatbreak_fan", "indx_fan_watch"))
    for name in MAINSAIL + ("gcode_macro _BED_DOWN_AFTER_CANCEL",
                            "delayed_gcode _VENT_AFTER_CANCEL",
                            "gcode_macro _TOOL_CHANGE_ASK",
                            "indx_heatbreak_fan", "indx_fan_watch"):
        check("[%s]" % (name,) in extra, "%s is missing" % (name,))
    old = 'variable_user_cancel_macro: ""'
    check(cfg.count(old) == 1, "client.cfg changed")
    return cfg.replace(old, filament.USER_CANCEL) + "\n" + extra + PICK_MACRO

class CancelSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(filament.Tests):
    def __init__(self, args, workdir):
        orig, filament.M600Session = filament.M600Session, CancelSession
        filament.Tests.__init__(self, args, workdir)
        filament.M600Session = orig
    def vent(self):
        return self.session.api.query("indx_chamber_vent")['state']
    def test_startup(self):
        filament.Tests.test_startup(self)
        self.machine.set_vent("closed")
        self.take_events()
    def start(self, name, text):
        with open(os.path.join(self.gcode_dir, name), "w") as f:
            f.write(text)
        self.pos = self.session.api.output_pos()
        self.take_events()
        self.session.api.gcode_ok("SDCARD_PRINT_FILE FILENAME=%s" % (name,),
                                  30.)
    def idle(self):
        # (what is queued behind g-code that runs comes after it)
        self.session.api.gcode_ok("M400", 120.)
    def seen(self):
        return [e for e in self.take_events() if e != "lock tight"]
    def output(self):
        return self.session.api.output_since(self.pos)
    def cancel(self, what):
        self.session.api.gcode_ok("CANCEL_PRINT", 120.)
        check(self.print_state() == "cancelled", "%s: the print is '%s'"
              % (what, self.print_state()))
        check(self.session.api.query("virtual_sdcard")['file_path'] is None,
              "%s: the file is still loaded" % (what,))
        time.sleep(2.)
        self.idle()
        out = self.output()
        check("!!" not in out and "Unknown command" not in out,
              "%s: %s" % (what, out[-1500:]))
        check(self.sim.target == 0, "%s: the nozzle is heated" % (what,))
        self.check_clean()
    def closed(self, what, bed=100.):
        events = self.seen()
        check(events[-4:] == ["parked in 0", "picked 3", "vent closed",
                              "parked in 3"], "%s: %s" % (what, events))
        check(self.vent() == "closed" and self.changer()['tool'] == -1,
              "%s: vent %s, tool %s" % (what, self.vent(),
                                        self.changer()['tool']))
        self.check_head_at(PARKED, what, 0.3)
        z = self.session.api.query("gcode_move")['gcode_position'][2]
        check(abs(z - bed) < 0.1, "%s: the bed is at %.2f" % (what, z))
    # A pause at a layer that Mainsail was asked for and that the print
    # did not get to - "at next layer" in its last layer, or a layer that
    # the file does not have - is gone once that print has ended, and the
    # next print runs to its end (#557: it was paused, the first at its
    # first line).  One that is set before a print starts pauses that
    # print.  The files tell their layers as the profile of coreone/slicer
    # does, and nothing else.
    def test_layer_pause(self):
        api = self.session.api
        def layers(count, then=""):
            lines = ["SET_PRINT_STATS_INFO TOTAL_LAYER=%d" % (count,)]
            for layer in range(1, count + 1):
                lines += ["SET_PRINT_STATS_INFO CURRENT_LAYER=%d" % (layer,),
                          "G4 P200"]
            return "\n".join(lines) + "\n" + then
        def layer():
            return api.query("print_stats")['info']['current_layer']
        def armed():
            macro = api.query("gcode_macro SET_PRINT_STATS_INFO")
            return [name for name in ("pause_next_layer", "pause_at_layer")
                    if macro[name]['enable']]
        def ends(what):
            wait_for(lambda: self.print_state() != "printing", 120.,
                     "%s to end" % (what,), api)
            check(self.print_state() == "complete", "%s is '%s' in layer %s:"
                  " %s" % (what, self.print_state(), layer(),
                           self.output()[-1500:]))
        for button in ("SET_PAUSE_NEXT_LAYER ENABLE=1",
                       "SET_PAUSE_AT_LAYER LAYER=5"):
            self.start("layers.gcode", layers(2, "G4 P200\n" * 50))
            wait_for(lambda: layer() == 2, 60., "the last layer", api)
            api.gcode_ok(button, 30.)
            check(len(armed()) == 1, "%s: set are %s" % (button, armed()))
            ends("the print with " + button)
            # (a look at the print, as of any screen: its end is seen)
            self.changer()
            said = self.output()
            self.start("layers.gcode", layers(6))
            ends("the print after one with " + button)
            check(layer() == 6 and not armed()
                  and "the layer pause that it didn't reach" in said
                  and "didn't reach" not in self.output(),
                  "the print after one with %s: layer %s, set are %s: %s"
                  % (button, layer(), armed(), said[-1500:]))
        self.changer()
        api.gcode_ok("SET_PAUSE_AT_LAYER LAYER=2", 30.)
        self.start("layers.gcode", layers(3, WAIT))
        wait_for(lambda: self.print_state() != "printing", 120.,
                 "the pause at layer 2", api)
        check(self.print_state() == "paused" and layer() == 2
              and not armed(), "a pause that is set before the print: '%s' in"
              " layer %s, set are %s: %s" % (self.print_state(), layer(),
                                             armed(), self.output()[-1500:]))
        self.cancel("cancelled in a pause at a layer")
        self.seen()
    # A print over the bed, and one that is paused
    def test_cancel(self):
        for paused in (False, True):
            what = "cancelled while %s" % ("paused" if paused else "printing",)
            self.start("pla.gcode", START % ("PLA",)
                       + "M104 S200\nG1 X120 Y100 F9000\n" + WAIT)
            wait_for(lambda: self.changer()['tool'] == 0
                     and self.vent() == "open"
                     and abs(self.machine.position()[1] - 100.) < 0.2
                     and abs(self.machine.position()[0] - 120.) < 0.2,
                     180., "the print to get to its place, to be %s"
                     % (what,), self.session.api)
            if paused:
                self.session.api.gcode_ok("PAUSE", 60.)
            self.cancel(what)
            self.closed(what)
    # A nozzle that purges in the waste bin, with relative moves
    def test_cancel_in_bin(self):
        self.start("bin.gcode", START % ("PLA",) + "G12 S90\nG91\n" + WAIT)
        wait_for(lambda: self.machine.position()[0] > 255.
                 and self.machine.position()[1] > 120., 180.,
                 "the nozzle to be in the waste bin", self.session.api)
        time.sleep(1.)
        self.cancel("cancelled in the waste bin")
        self.closed("cancelled in the waste bin")
    # A print that waits for a temperature it never gets to: the cancel does
    # not wait for that, and ends the print as any other
    def test_cancel_heating(self):
        api = self.session.api
        self.start("heats.gcode", START % ("PLA",) + "M104 S215\n"
                   "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=250\n" + WAIT)
        wait_for(lambda: self.sim.target == 215, 180.,
                 "the print to heat the nozzle", api)
        time.sleep(3.)
        check(self.print_state() == "printing", "a wait: the print is '%s'"
              % (self.print_state(),))
        self.seen()
        job = api.query("indx_toolchanger")['job']
        api.gcode_ok("CANCEL_PRINT JOB=%d" % (job,), 60.)
        check(self.print_state() == "cancelled" and api.query(
            "pause_resume")['cancel_job'] is None, "a wait: the print is '%s'"
            % (self.print_state(),))
        time.sleep(2.)
        self.idle()
        out = self.output()
        check("!!" not in out and self.sim.target == 0,
              "a cancel while the nozzle heats: %s" % (out[-1500:],))
        self.check_clean()
        self.closed("a cancel while the nozzle heats")
    # A print that is paused while its nozzle purges goes out of the bin
    # by the cleaner's way and back in by it, also with a filament change
    # in between
    def test_pause_in_bin(self):
        api, machine = self.session.api, self.machine
        purge = "G1 X-0.2 E0.1 F60\nG4 P200\nG1 X0.2 E0.1 F60\nG4 P200\n"
        self.start("purge.gcode", START.replace("CHAMBER_VENT", ";") % ("",)
                   + "M109 S215\nM83\nG12 S90\nG12 S30\nG91\n" + purge * 60
                   + "G90\nG12 S91\nG1 X120 Y100 F9000\nM400\nP0\n")
        def in_bin():
            x, y = machine.position()
            return x > 255. and 135. < y < 160.
        wait_for(in_bin, 180., "the nozzle to purge", api)
        time.sleep(2.)
        for change in (False, True):
            what = "a pause in the bin"
            check(in_bin() and self.print_state() == "printing",
                  "the print is not purging")
            if change:
                what = "a filament change in the bin"
                api.gcode_ok("M600", 400.)
                check(self.m600()['step'] == "unloaded" and in_bin(),
                      "%s: %s" % (what, self.m600()))
                self.check_clean()
                self.push_filament(0)
                for name, timeout in (("_PRINT_CHANGE_LOAD", 400.),
                                      ("_PRINT_CHANGE_RESUME", 120.)):
                    api.gcode_ok(filament.button(api, name), timeout)
            else:
                api.gcode_ok("PAUSE\nM400", 60.)
                self.check_head_at((125., 190.), what, 0.3)
                check(self.print_state() == "paused", what)
                self.check_clean()
                # PAUSE once more, also with a nozzle that went cold
                # meanwhile: nothing moves, and the way back is the same
                e_pos = self.e_position()
                want = api.query("gcode_macro RESUME")['last_extruder_temp']
                check(want['temp'] == 215., "the pause noted %s" % (want,))
                api.gcode_ok("M104 S0")
                self.gcode_error("PAUSE", "already paused")
                # ... nor does M24 go on without the way back
                self.gcode_error("M24", "Run RESUME to continue it")
                api.gcode_ok("M109 S215", 120.)
                got = api.query("gcode_macro RESUME")['last_extruder_temp']
                check(got == want and self.e_position() == e_pos,
                      "after the second PAUSE: %s, was %s, the filament"
                      " moved by %.2fmm" % (got, want,
                                            self.e_position() - e_pos))
                self.check_head_at((125., 190.), "the second PAUSE", 0.3)
                check(api.query("pause_resume")['paused_in_bin'],
                      "the second PAUSE forgot the bin")
                api.gcode_ok("RESUME", 120.)
            self.check_clean()
            time.sleep(1.5)
            x, y = machine.position()
            check(in_bin() and abs(x - 260.35) < 1.,
                  "%s: the print goes on at %.2f, %.2f" % (what, x, y))
        wait_for(lambda: self.print_state() != "printing", 120.,
                 "the print to end", api)
        # (but for the PAUSE and the M24 that were refused)
        out = "\n".join([l for l in self.output().split("\n")
                         if "already paused" not in l
                         and "Run RESUME" not in l])
        check(self.print_state() == "complete" and "!!" not in out
              and "Unknown command" not in out, "the print ended as '%s':\n%s"
              % (self.print_state(), out[-1500:]))
        self.check_clean()
        self.seen()
    # The waste bin gets full in a print ([indx_waste_bin]): the print is
    # paused when the purge is over, before its next line, and its question
    # goes on with it.  Not again in that print, but in the next one.
    def test_full_bin(self):
        api, sim = self.session.api, self.sim
        # (S20: the purge that is counted, 8.6 pellets)
        purge = "G12 S90\nG12 S20\nG12 S91\n"
        text = (START.replace("CHAMBER_VENT", ";") % ("",)
                + "M109 S215\nM83\n" + purge + "G1 X120 Y100 F9000\n"
                + "G4 P2000\n" + purge + "G1 X130 Y100 F9000\nM400\nP0\n")
        api.gcode_ok("WASTEBIN EMPTIED=1 CAPACITY=5")
        try:
            for name, answer in (("full1.gcode", "_WASTEBIN_GO_ON"),
                                 ("full2.gcode", "_WASTEBIN_EMPTIED")):
                pos = api.output_pos()
                self.start(name, text)
                wait_for(lambda: self.print_state() == "paused", 240.,
                         "the print to be paused for the bin", api)
                api.gcode_ok("M400", 60.)
                out, what = api.output_since(pos), "a full bin, " + answer
                check("The print is paused because the waste bin is full"
                      in out and "!!" not in out
                      and "Unknown command" not in out
                      and api.query("indx_waste_bin")['asking']
                      and self.changer()['tool'] == 0,
                      "%s: %s" % (what, out[-1500:]))
                wait_for(lambda: sim.target == 0, 2., "the nozzle to be off",
                         api)
                self.check_head_at((125., 190.), what, 0.3)
                self.check_clean()
                pos = api.output_pos()
                # (what the button that is shown sends: it has the number of
                # its warning)
                buttons = re.findall(r"action:prompt_footer_button [^|\n]*\|("
                                     + answer + r" [^|\n]*)", out)
                check(buttons, "%s: no button: %s" % (what, out[-1500:]))
                api.gcode_ok(buttons[-1], 180.)
                check(self.print_state() == "printing" and sim.target == 215
                      and not api.query("indx_waste_bin")['asking'],
                      "%s: the print is '%s', the nozzle at %d"
                      % (what, self.print_state(), sim.target))
                if answer == "_WASTEBIN_EMPTIED":
                    # (full again by the second purge of the same print)
                    wait_for(lambda: self.print_state() == "paused", 120.,
                             "the second pause", api)
                    api.gcode_ok("M400", 60.)
                    api.gcode_ok("RESUME", 180.)
                wait_for(lambda: self.print_state() not in (
                    "printing", "paused"), 180., "the print to end", api)
                out = api.output_since(pos)
                check(self.print_state() == "complete" and "!!" not in out
                      and "action:prompt_end" in out,
                      "%s: the print ended as '%s':\n%s"
                      % (what, self.print_state(), out[-1500:]))
                self.check_clean()
                self.seen()
        finally:
            api.gcode_ok("WASTEBIN EMPTIED=1 BIN=STANDARD")
    # With the vent closed no tool is changed: as before
    def test_cancel_closed(self):
        self.start("asa.gcode", START % ("ASA",) + "G1 X120 Y100 F9000\n"
                   + WAIT)
        wait_for(lambda: self.changer()['tool'] == 0
                 and abs(self.machine.position()[1] - 100.) < 0.2, 180.,
                 "the print to get to its place", self.session.api)
        self.seen()
        self.cancel("cancelled with a closed vent")
        check(self.seen() == [] and self.changer()['tool'] == 0,
              "a tool change with a closed vent")
        self.session.api.gcode_ok("P0", 60.)
        self.seen()
    # A print that is cancelled before it has homed Z, with the mesh of the
    # print before it still loaded: the vent is closed and the head goes to
    # the back, by a move of g-code that has a move of Z in it with a mesh
    # (#549: "Must home axis first", and the head stayed in front of the
    # docks).  The bed stays where it is: nobody knows where that is.
    def test_cancel_before_z(self):
        api = self.session.api
        what = "cancelled before Z is homed, with a mesh loaded"
        api.gcode_ok("BED_MESH_PROFILE LOAD=tilt")
        api.gcode_ok("M84")
        self.start("early.gcode", 'G28 X Y\nCHAMBER_VENT PRINT="PLA"\n'
                   'T0 S1\n' + WAIT)
        wait_for(lambda: self.changer()['tool'] == 0
                 and self.vent() == "open", 180.,
                 "the print to pick its tool", api)
        time.sleep(1.)
        homed = api.query("toolhead")['homed_axes']
        mesh = api.query("bed_mesh")['profile_name']
        check(homed == "xy" and mesh == "tilt", "%s: homed '%s', mesh '%s'"
              % (what, homed, mesh))
        self.cancel(what)
        events = self.seen()
        check(events[-4:] == ["parked in 0", "picked 3", "vent closed",
                              "parked in 3"], "%s: %s" % (what, events))
        check(self.vent() == "closed" and self.changer()['tool'] == -1,
              "%s: vent %s, tool %s" % (what, self.vent(),
                                        self.changer()['tool']))
        self.check_head_at(PARKED, what, 0.3)
        homed = api.query("toolhead")['homed_axes']
        mesh = api.query("bed_mesh")['profile_name']
        check(homed == "xy" and mesh == "", "%s, after it: homed '%s', mesh"
              " '%s'" % (what, homed, mesh))
    # How far the bed goes down is by the machine: after G92, and at its end
    def test_cancel_renamed(self):
        for z, down in ((90., 140.), (240., 269.)):
            self.start("renamed.gcode", START % ("ASA",)
                       + "G1 Z%.0f F1800\nG92 Z0\n" % (z,) + WAIT)
            wait_for(lambda: self.changer()['tool'] == 0 and abs(
                self.session.api.query("gcode_move")['gcode_position'][2])
                < 0.001 and self.session.api.query("gcode_move")[
                    'position'][2] > z - 1., 180., "the print to get to Z%.0f"
                % (z,), self.session.api)
            api = self.session.api
            # (the g-code is ahead of the bed)
            api.gcode_ok("M400", 60.)
            before = self.settled(self.machine.z_position)
            self.cancel("cancelled after G92")
            at = api.query("gcode_move")['position'][2]
            moved = self.settled(self.machine.z_position) - before
            check(abs(at - down) < 0.2 and abs(moved - (down - z)) < 0.2
                  and api.query("gcode_move")['absolute_coordinates'],
                  "cancelled at Z%.0f after G92: the bed is at %.2f, and not"
                  " at %.0f, and went %.2fmm down" % (z, at, down, moved))
            api.gcode_ok("P0", 60.)
            self.seen()
            self.check_clean()
    # A pause parks, lifts and pulls back by the machine, after a G92 of X,
    # Y and Z and at a flow and a speed of 150 % (#185, #192), and the
    # print goes on with all of that as it was.  (At the height of a first
    # layer: what comes out of the nozzle there is printed.  Before, the
    # lift of the pause went to "Z270", 4.5 mm below the sheet.)
    def test_pause_renamed(self):
        api = self.session.api
        # (hot: a cold nozzle pulls nothing back, and RESUME refuses it)
        self.start("shifted.gcode", START % ("PLA",) + "M109 S215\n"
                   + "G1 X120 Y100 Z0.5 F6000\nG92 X0 Y105 Z275\n"
                   + "M221 S150\nM220 S150\n" + WAIT)
        wait_for(lambda: abs(api.query("gcode_move")['gcode_position'][2]
                             - 275.) < 0.001, 180., "the print to get there",
                 api)
        api.gcode_ok("M400", 60.)
        z = self.settled(self.machine.z_position)
        e = api.query("toolhead")['position'][3]
        api.gcode_ok("PAUSE\nM400", 60.)
        check(self.print_state() == "paused", "the print is not paused")
        self.check_head_at((125., 190.), "a pause after G92", 0.3)
        lifted = self.settled(self.machine.z_position) - z
        back = e - api.query("toolhead")['position'][3]
        check(abs(lifted - 5.) < 0.2 and abs(back - 1.) < 0.05,
              "a pause after G92 and M221 S150 lifted %.2fmm and pulled"
              " %.2fmm back" % (lifted, back))
        api.gcode_ok("RESUME", 120.)
        api.gcode_ok("M400", 60.)
        move = api.query("gcode_move")
        check(abs(move['gcode_position'][2] - 275.) < 0.01
              and abs(move['gcode_position'][0]) < 0.01
              and abs(move['speed_factor'] - 1.5) < 0.001
              and abs(move['extrude_factor'] - 1.5) < 0.001,
              "the print after the pause: %s" % (move,))
        self.check_head_at((120., 100.), "the print after the pause", 0.3)
        self.cancel("cancelled after a pause after G92")
        api.gcode_ok("M221 S100\nM220 S100\nP0", 60.)
        self.seen()
        self.check_clean()
    # ... and after a SET_GCODE_OFFSET of X and Y, alone and after a G92
    # (#226): the park is the place of the machine (before, "X125 Y190" of
    # that offset was X260 Y130, through the wall of the waste bin), the
    # way back is to where the print was, and the print goes on with its
    # names and its offset
    def test_pause_offset(self):
        api, machine = self.session.api, self.machine
        # (what is run, X and Y of the machine less those of the names, and
        # the SET_GCODE_OFFSET of X and Y)
        for shift, base, offset in (
                ("SET_GCODE_OFFSET X=135 Y=-60", (135., -60.), (135., -60.)),
                ("G92 X0 Y105\nSET_GCODE_OFFSET X=135 Y=-60", (255., -65.),
                 (135., -60.))):
            what = "a pause after %s" % (shift.replace("\n", ", "),)
            self.start("offset.gcode", START % ("PLA",) + "M109 S215\n"
                       + "G1 X120 Y100 Z0.5 F6000\n" + shift + "\n" + WAIT)
            wait_for(lambda: abs(api.query("gcode_move")['homing_origin'][1]
                                 + 60.) < 0.001, 180.,
                     "the print to get there, for %s" % (what,), api)
            api.gcode_ok("M400", 60.)
            self.check_head_at((120., 100.), "the print before %s" % (what,),
                               0.3)
            with machine.lock:
                machine.max_wall_push = 0.
            api.gcode_ok("PAUSE\nM400", 60.)
            check(self.print_state() == "paused", "%s: the print is not"
                  " paused" % (what,))
            self.check_head_at((125., 190.), what, 0.3)
            self.check_clean()
            check(machine.max_wall_push == 0., "%s: the nozzle touched a"
                  " wall of the waste bin (%.2fmm)"
                  % (what, machine.max_wall_push))
            api.gcode_ok("RESUME", 120.)
            api.gcode_ok("M400", 60.)
            self.check_head_at((120., 100.), "the print after %s" % (what,),
                               0.3)
            move = api.query("gcode_move")
            got = [p - n for p, n in zip(move['position'][:2],
                                         move['gcode_position'][:2])]
            check(run_toolchanger_test.near(got, base, 0.01)
                  and run_toolchanger_test.near(move['homing_origin'][:2],
                                                offset, 0.001),
                  "the print after %s: %s" % (what, move))
            self.cancel("cancelled after %s" % (what,))
            api.gcode_ok("SET_GCODE_OFFSET X=0 Y=0\nP0", 60.)
            self.seen()
            self.check_clean()
    # A print that is paused after its P0 goes on with an empty head, from
    # where it was, and nothing is heated
    def test_pause_without_tool(self):
        api = self.session.api
        self.start("empty.gcode", START % ("PLA",) + "P0\nG1 X100 Y90 F6000\n"
                   + WAIT)
        wait_for(lambda: self.changer()['tool'] == -1
                 and run_toolchanger_test.near(self.machine.position(),
                                               (100., 90.), 0.3),
                 180., "the print to get there without a tool", api)
        api.gcode_ok("PAUSE\nM400", 60.)
        check(self.print_state() == "paused"
              and api.query("pause_resume")['paused_tool'] == -1,
              "a pause without a tool: %s" % (api.query("pause_resume"),))
        self.check_head_at((125., 190.), "a pause without a tool", 0.3)
        api.gcode_ok("RESUME", 120.)
        api.gcode_ok("M400", 60.)
        wait_for(lambda: self.print_state() == "printing", 10., "the print",
                 api)
        self.check_head_at((100., 90.), "the print without a tool", 0.3)
        check(self.changer()['tool'] == -1 and self.sim.target == 0,
              "tool %s, target %s" % (self.changer()['tool'],
                                      self.sim.target))
        self.cancel("cancelled without a tool")
    # The fan of the heat break stops in a print ([indx_heatbreak_fan] as
    # machine-common.cfg has it): the print is paused with its nozzle off,
    # and RESUME heats it again.  With a fan that still doesn't turn the
    # print goes on after that, and the message says so.
    def test_heatbreak_fan(self):
        api, sim = self.session.api, self.sim
        self.start("fan.gcode", START % ("PLA",) + "M109 S215\n"
                   + "G1 X120 Y100 Z0.5 F6000\n" + WAIT)
        wait_for(lambda: abs(self.machine.position()[1] - 100.) < 0.2
                 and abs(self.machine.position()[0] - 120.) < 0.2
                 and sim.target == 215, 180.,
                 "the print to get to its place", api)
        time.sleep(1.)
        check("heat break fan" not in self.output()
              and not api.query("indx_heatbreak_fan")['stalled'],
              "an alarm with a fan that turns")
        pos = api.output_pos()
        sim.heatbreak_fan_stalled = True
        wait_for(lambda: self.print_state() == "paused", 40.,
                 "the print to be paused for its fan", api)
        # (behind the script of the pause)
        api.gcode_ok("M400", 60.)
        what = "the pause for a fan that has stopped"
        out = api.output_since(pos)
        check("heat break fan on the tool head isn't turning" in out
              and "action:prompt_begin The heat break fan isn't turning"
              in out and "action:prompt_end" not in out,
              "%s: %s" % (what, out[-1500:]))
        wait_for(lambda: sim.target == 0, 2., "the nozzle to be off", api)
        self.check_head_at((125., 190.), what, 0.3)
        self.check_clean()
        pos = api.output_pos()
        api.gcode_ok("RESUME", 180.)
        check(sim.target == 215 and self.print_state() == "printing",
              "after %s: the print is '%s', the nozzle at %d"
              % (what, self.print_state(), sim.target))
        wait_for(lambda: "already been paused" in api.output_since(pos), 40.,
                 "the message after the resume", api)
        check(self.print_state() == "printing"
              and "action:prompt_end" in api.output_since(pos),
              "after the message: '%s', %s"
              % (self.print_state(), api.output_since(pos)[-1500:]))
        sim.heatbreak_fan_stalled = False
        wait_for(lambda: not api.query("indx_heatbreak_fan")['stalled'], 5.,
                 "the fan to turn", api)
        self.cancel("cancelled after %s" % (what,))
        api.gcode_ok("P0", 60.)
        self.seen()
        self.check_clean()
    # The print fan stops ([indx_fan_watch] as the stock configuration has
    # it): a message, and the print goes on
    def test_print_fan(self):
        api, sim = self.session.api, self.sim
        self.start("fan2.gcode", START % ("PLA",) + "M106\nM109 S215\n"
                   + "G1 X120 Y100 Z0.5 F6000\n" + WAIT)
        wait_for(lambda: sim.target == 215 and sim.fan_pwm == 255
                 and api.query("indx_head")['print_fan_rpm'], 180.,
                 "the print fan to turn", api)
        time.sleep(1.)
        watch = api.query("indx_fan_watch")
        check("print" in watch['fans'] and not watch['stopped'],
              "a fan that turns: %s" % (watch,))
        pos = api.output_pos()
        sim.print_fan_stalled = True
        wait_for(lambda: api.query("indx_fan_watch")['stopped'], 40.,
                 "the fan to be found", api)
        time.sleep(5.)
        out = api.output_since(pos)
        check(self.print_state() == "printing"
              and api.query("indx_fan_watch")['stopped'] == ["print"]
              and out.count("The print fan isn't turning") == 1
              and "!!" not in out, "the print is '%s': %s"
              % (self.print_state(), out[-1500:]))
        sim.print_fan_stalled = False
        wait_for(lambda: not api.query("indx_fan_watch")['stopped'], 5.,
                 "the fan to turn again", api)
        self.cancel("cancelled after a fan that had stopped")
        api.gcode_ok("P0", 60.)
        self.seen()
        self.check_clean()
    # An error in the print, and a tool change that failed
    def test_error(self):
        machine = self.machine
        self.start("error.gcode", START % ("PLA",) + "G4 P500\nG1 X999\n"
                   + WAIT)
        wait_for(lambda: self.print_state() not in ("printing", "standby"),
                 180., "the print to stop", self.session.api)
        time.sleep(3.)
        self.idle()
        out = self.output()
        check("stays open because the print stopped with an error" in out
              and self.vent() == "open" and self.changer()['tool'] == 0,
              "after an error: vent %s, %s" % (self.vent(), out[-1500:]))
        check(self.seen() == ["picked 3", "vent open", "parked in 3",
                              "picked 0"], "tool changes after an error")
        self.check_clean()
        # (and the next cancel is a cancel again)
        failed = self.session.api.query("gcode_macro _AFTER_CANCEL")['failed']
        check(not failed, "the error is remembered")
        self.start("again.gcode", "G4 P200\n" * 600)
        wait_for(lambda: self.print_state() == "printing", 10., "the print",
                 self.session.api)
        time.sleep(0.5)
        self.cancel("cancelled after a print that failed")
        # (the bed was at 100 from the first one: 50 further down)
        self.closed("cancelled after a print that failed", 150.)
        # A print that has the vent open and a pick that fails twice, in a
        # macro
        self.start("pick.gcode", START % ("PLA",) + "P0\nG4 P3000\n"
                   "PICK_IN_A_MACRO\n" + WAIT)
        wait_for(lambda: self.changer()['tool'] == -1 and "parked in 0"
                 in self.events_so_far(), 180., "tool 0 to be parked",
                 self.session.api)
        machine.fail_pickups = 10
        wait_for(lambda: self.print_state() not in ("printing", "standby"),
                 180., "the print to stop", self.session.api)
        time.sleep(3.)
        self.idle()
        machine.fail_pickups = 0
        check(self.vent() == "open" and "picked 3" not in self.seen(),
              "a tool was picked after a pick that failed")
        check("stays open" in self.output(), "no word of the vent: %s"
              % (self.output()[-1500:],))
        self.session.api.gcode_ok("M870 C", 120.)
        check(self.vent() == "closed", "M870 C after it")
        self.machine.take_violations()
    # A tool change that is a line of the print and fails, also after the
    # tries of the printer: the print waits, with the bed down and the head
    # away from the docks, until somebody says that it is to be tried again.
    # Then it goes on where it would have been
    def wait_for_change(self, what, title, asked=0, printer=None):
        api = self.session.api
        def is_asked():
            check(self.print_state() in ("printing", "paused"), "%s: the print"
                  " is '%s': %s" % (what, self.print_state(),
                                    self.output()[-1500:]))
            due = self.changer()['change_due']
            return due is not None and due['number'] > asked
        wait_for(is_asked, 240., "the question, %s" % (what,), printer)
        self.idle()
        due = self.changer()['change_due']
        check(self.print_state() == "paused" and not due['motors_off']
              and "action:prompt_begin " + title in self.output(),
              "%s: %s, %s" % (what, due, self.output()[-1500:]))
        self.check_head_at((125., 190.), what, 0.3)
        z = api.query("toolhead")['position'][2]
        check(z >= 50., "%s: the bed is at %.2f" % (what, z))
        self.check_clean()
        return due['number']
    def test_failed_change(self):
        api, machine = self.session.api, self.machine
        begin = START % ("PLA",) + "M104 S200\nG1 X120 Y100 F9000\nM400\n"
        in_place = lambda: (
            self.changer()['tool'] == 0
            and abs(machine.position()[1] - 100.) < 0.2
            and abs(machine.position()[0] - 120.) < 0.2)
        for kind, title in (("park", "Tool 0 wasn't parked"),
                            ("pick", "Tool 1 wasn't picked up"),
                            ("unknown", "Tool 0 wasn't parked")):
            what = "a failed change (%s)" % (kind,)
            self.start("change.gcode", begin + "G4 P3000\nT1\nG91\nG1 X20\n"
                       "G90\nM400\n" + "G4 P200\n" * 40 + "P0\n")
            wait_for(in_place, 180., "the print to get to its place", api)
            z = self.settled(machine.z_position)
            if kind == "park":
                machine.fail_parks = 100
            elif kind == "pick":
                machine.fail_pickups = 100
            else:
                self.sim.nozzle_unknown = True
            number = self.wait_for_change(what, title, printer=api)
            # Nothing else goes on with it
            for line in ("RESUME", "T1", "G28 X Y", "M600"):
                check(api.gcode(line, 60.) is not None, "%s: %s was not"
                      " refused" % (what, line))
            self.check_head_at((125., 190.), what + ", after them", 0.3)
            if kind == "pick":
                # Once more in vain
                api.gcode_ok("INDX_RETRY_CHANGE CHANGE=%d" % (number,), 240.)
                last, number = number, self.wait_for_change(
                    what + " once more", title, number, printer=api)
                self.gcode_error("INDX_RETRY_CHANGE CHANGE=%d" % (last,),
                                 "an earlier question")
            machine.fail_parks = machine.fail_pickups = 0
            self.sim.nozzle_unknown = False
            api.gcode_ok("INDX_RETRY_CHANGE CHANGE=%d" % (number,), 240.)
            check(self.changer()['change_due'] is None
                  and self.changer()['tool'] == 1, "%s: %s"
                  % (what, self.changer()))
            old, new = [self.changer()['offsets'][tool] for tool in (0, 1)]
            pos = [p + o - n for p, o, n in zip((140., 100.), old, new)]
            wait_for(lambda: run_toolchanger_test.near(
                machine.position(), pos, .2), 60., "the print to go on at"
                " %.2f, %.2f and not %.2f, %.2f" % (
                    tuple(pos) + machine.position()), api)
            up = self.settled(machine.z_position) - z
            check(abs(up - (old[2] - new[2])) < .05, "%s: the nozzle is"
                  " %.3fmm higher" % (what, up))
            wait_for(lambda: self.print_state() != "printing", 180.,
                     "the print to end", api)
            check(self.print_state() == "complete"
                  and machine.dock_nozzles == list(range(8)), "%s: '%s', %s"
                  % (what, self.print_state(), machine.dock_nozzles))
            self.check_clean()
            self.seen()
    # ... or until the print is canceled: no filament is moved then, as the
    # motor of the extruder would turn the lock of the nozzle that did not
    # come off, and no tool is changed
    def test_cancel_failed_change(self):
        api, machine = self.session.api, self.machine
        self.start("cancel_change.gcode", START % ("PLA",) + "M104 S200\n"
                   "G1 X120 Y100 F9000\nM400\nG4 P3000\nT1\n" + WAIT)
        wait_for(lambda: self.changer()['tool'] == 0
                 and abs(machine.position()[1] - 100.) < 0.2, 180.,
                 "the print to get to its place", api)
        machine.fail_parks = 100
        number = self.wait_for_change("before a cancel",
                                      "Tool 0 wasn't parked", printer=api)
        self.seen()
        e_pos = self.e_position()
        api.gcode_ok("_TOOL_CHANGE_CANCEL CHANGE=%d" % (number,), 60.)
        check(self.print_state() == "paused", "Cancel print didn't ask")
        api.gcode_ok("_TOOL_CHANGE_CANCEL CHANGE=%d SURE=1" % (number,), 120.)
        time.sleep(2.)
        self.idle()
        moved = self.e_position() - e_pos
        check(self.print_state() == "cancelled"
              and self.changer()['change_due'] is None and abs(moved) < .01
              and self.seen() == [] and self.changer()['tool'] == 0,
              "canceled: '%s', %s, the filament moved by %.2fmm"
              % (self.print_state(), self.changer(), moved))
        self.check_clean()
        machine.fail_parks = 0
        api.gcode_ok("P0", 120.)
        check(machine.dock_nozzles == list(range(8)), "%s"
              % (machine.dock_nozzles,))
        api.gcode_ok("M870 C", 120.)
        self.check_clean()
        self.seen()
    # Buttons of prompts that are over, pressed in a later print: they
    # leave its heater alone, and a filament change of an earlier pause is
    # not one of this
    def test_old_buttons(self):
        api = self.session.api
        m600 = lambda: api.query("gcode_macro M600")
        api.gcode_ok("COLD_PULL TOOL=1", 60.)
        # (no print starts while it waits for an answer, #297: its button
        # is one that an old screen shows)
        self.gcode_error("SDCARD_PRINT_FILE FILENAME=old.gcode",
                         "a cold pull is waiting for an answer")
        api.gcode_ok("_COLD_PULL_ABORT", 60.)
        # (a little filament into the waste bin first: the lock is tight and
        # the nozzle full before it is paused)
        self.feel_filament()
        self.start("old.gcode", START % ("ASA",) + "M109 S215\nM83\n"
                   "G12 S90\nG12 S30\nG1 E15 F180\nM400\nG12 S91\n"
                   "G1 X120 Y100 F9000\n" + WAIT)
        wait_for(lambda: self.changer()['tool'] == 0
                 and abs(self.machine.position()[1] - 100.) < 0.2,
                 240., "the print to get to its place", api)
        self.feel_filament(False)
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=COLD_PULL VARIABLE=step"
                     " VALUE='\"pick\"'")
        for script in ("_COLD_PULL_ABORT", "_COLD_PULL_ABORT",
                       "_LOAD_FILAMENT_ABORT", "_CHANGE_FILAMENT_ABORT"):
            api.gcode_ok(script, 60.)
            # (a target takes a moment to the head)
            time.sleep(1.)
            check(self.sim.target == 215 and self.print_state() == "printing"
                  and api.query("gcode_macro COLD_PULL")['step'] == "none",
                  "%s in a print: target %s" % (script, self.sim.target))
        api.gcode_ok("PAUSE", 60.)
        count = api.query("pause_resume")['pause_count']
        def set_m600(**values):
            for name, value in values.items():
                api.gcode_ok("SET_GCODE_VARIABLE MACRO=M600 VARIABLE=%s"
                             " VALUE=%s" % (name, value))
        set_m600(step="'\"loaded\"'", pause=count - 1, tool=0)
        place = self.settled(self.machine.position)
        self.gcode_error("_PRINT_CHANGE_RESUME PAUSE=%d" % (count - 1,),
                        "earlier pause")
        self.gcode_error("PAUSE", "already paused")
        self.check_head_at(place, "a button of an earlier pause", 0.05)
        # (these were errors that had to come: cancel() wants none)
        self.pos = api.output_pos()
        api.gcode_ok("RESUME", 120.)
        wait_for(lambda: self.print_state() == "printing", 10., "the print",
                 api)
        # ... and one that is cancelled takes its filament change with it,
        # and the prompt of that
        api.gcode_ok("PAUSE", 60.)
        set_m600(pause=count + 1, job=self.changer()['job'])
        pos = api.output_pos()
        self.cancel("cancelled in a filament change")
        check("action:prompt_end" in api.output_since(pos),
              "the prompt of the change stays")
        check(m600()['step'] == "", "a change is left: %s" % (m600(),))
        self.gcode_error("_PRINT_CHANGE_RESUME", "No filament change is"
                                                 " waiting")
        api.gcode_ok("P0", 60.)
        self.seen()
        self.check_clean()
    # A canceled object that is the last one of its tool in a layer, and a
    # tool change; then a pause while the g-code is inside such an object,
    # and a cancel.  The nozzle comes out of the waste bin by the way of the
    # cleaner (it went through the wall of it, for the way to the canceled
    # object), the pause parks it and the bed goes down after the cancel.
    # (The first layer is at 0.4 mm: Z is homed in the corner, the bed is not
    # measured, and it is up to 0.2 mm higher at the objects.)
    def test_canceled_object(self):
        api, machine = self.session.api, self.machine
        with open(os.path.join(filament.TEST_DIR, filament.PRINT_FILE)) as f:
            text = f.read()
        changes = []
        for mark in CHANGES:
            check(text.count(mark) == 1, "the print file changed")
            part = text.split(mark)[1]
            check(CHANGE_END in part, "the print file changed")
            changes.append(part.split(CHANGE_END)[0] + CHANGE_END)
        def square(name, x, y, z, back=True, wait=""):
            lines = ["EXCLUDE_OBJECT_START NAME=%s" % (name,)]
            lines += ["G1 E-.8 F2400"] * back
            lines += ["G1 X%.1f Y%.1f F21000" % (x, y), "G1 Z%.1f F720" % (z,),
                      "G1 E.8 F1800"]
            lines += ["G1 X%.1f Y%.1f E.7 F2700" % (x + dx, y + dy)
                      for dx, dy in ((20., 0.), (20., 20.))]
            lines += [wait] * bool(wait)
            lines += ["G1 X%.1f Y%.1f E.7 F2700" % (x + dx, y + dy)
                      for dx, dy in ((0., 20.), (0., 0.))]
            return "\n".join(lines + ["EXCLUDE_OBJECT_END NAME=%s" % (name,),
                                      ""])
        wait = "G4 P200\n" * 100
        self.feel_filament()
        for tool in filament.PRINT_TOOLS:
            self.push_filament(tool)
            with machine.lock:
                machine.get_filament(tool).retracted = 0.
        api.gcode_ok("SET_INDX_RETRACTED TOOL=0 DISTANCE=0")
        with machine.lock:
            machine.printed, machine.printed_box = {}, {}
            machine.print_top = {}
        self.start("canceled_object.gcode", START % ("PLA",)
                   + "M109 S215\nM83\nG12 S90\nG12 S30\nG1 E15 F180\nM400\n"
                   "G12 S91\nEXCLUDE_OBJECT NAME=corner\n"
                   + square("kept", 105., 95., .4)
                   + square("corner", 50., 30., .4) + "G1 E-.8 F2400\n"
                   + changes[0] + square("other", 130., 95., .4, back=False)
                   + square("corner", 50., 30., .4) + "G1 E-.8 F2400\n"
                   + changes[1] + square("kept", 105., 95., .6, back=False)
                   + square("corner", 50., 30., .6, wait=wait)
                   + square("kept", 105., 95., .8)
                   + square("corner", 50., 30., .8, wait=wait))
        def in_corner(z):
            check(self.print_state() == "printing", "the print is '%s': %s"
                  % (self.print_state(), self.output()[-1500:]))
            # (asked for at once: between two answers the print goes on, from
            # the corner of one layer into the next one)
            now = api.call("objects/query", {"objects": {
                "exclude_object": None, "gcode_move": None}})['status']
            return (now['exclude_object']['current_object'] == "CORNER"
                    and abs(now['gcode_move']['gcode_position'][2] - z)
                    < 0.001)
        def check_printed(what, first):
            api.gcode_ok("M400", 60.)
            self.check_clean()
            check(machine.spilled == 0., "%s: %.2fmm of filament spilled"
                  % (what, machine.spilled))
            for tool, x, want in ((0, 105., first), (1, 130., 2.8)):
                printed = machine.printed.get(tool, 0.)
                box = machine.printed_box.get(tool)
                check(abs(printed - want) < 0.5 and box is not None
                      and run_toolchanger_test.near(
                          box, (x, 95., x + 20., 115.), 1.),
                      "%s: tool %d printed %.2fmm at %s, and not %.2fmm at"
                      " %.0f, 95" % (what, tool, printed, box, want, x))
        wait_for(lambda: in_corner(.6), 400., "the canceled object of the"
                 " second layer", api)
        events = self.seen()
        check([e for e in events if e[:6] in ("parked", "picked")][-4:]
              == ["parked in 0", "picked 1", "parked in 1", "picked 0"],
              "the tool changes: %s" % (events,))
        check_printed("two tool changes after a canceled object", 5.6)
        z = self.settled(machine.z_position)
        api.gcode_ok("PAUSE\nM400", 60.)
        check(self.print_state() == "paused", "the print is not paused")
        self.check_head_at((125., 190.), "a pause in a canceled object", 0.3)
        lifted = self.settled(machine.z_position) - z
        check(abs(lifted - 5.) < 0.2, "a pause in a canceled object lifted"
              " the nozzle by %.2fmm" % (lifted,))
        # (M400: the way back from the place of the pause has begun)
        api.gcode_ok("RESUME\nM400", 120.)
        self.check_head_at((70., 50.), "the print after the pause", 1.)
        wait_for(lambda: in_corner(.8), 120., "the canceled object of the"
                 " third layer", api)
        check_printed("a pause in a canceled object", 8.4)
        self.feel_filament(False)
        self.cancel("cancelled in a canceled object")
        self.closed("cancelled in a canceled object")
        objects = api.query("exclude_object")
        check(objects['excluded_objects'] == objects['objects'] == [],
              "after the cancel: %s" % (objects,))
        print("     tool 0 printed %.2fmm, tool 1 %.2fmm; %.1fmm in the waste"
              " bin" % (machine.printed[0], machine.printed[1],
                        machine.bin_fill))
    def events_so_far(self):
        with self.machine.lock:
            events = list(self.machine.events)
            if "parked in 0" in events:
                self.machine.events = []
            return events
    def get_tests(self):
        # (last: it prints with the filament of two tools)
        return self.get_cancel_tests() + [self.test_canceled_object]
    def get_cancel_tests(self):
        # (the pause last: tool 0 has filament that is followed after it)
        return [self.test_startup, self.test_layer_pause,
                self.test_cancel, self.test_cancel_in_bin,
                self.test_cancel_heating, self.test_cancel_before_z,
                self.test_cancel_closed, self.test_cancel_renamed,
                self.test_pause_renamed, self.test_pause_offset,
                self.test_pause_without_tool,
                self.test_heatbreak_fan, self.test_print_fan,
                self.test_error,
                self.test_failed_change, self.test_cancel_failed_change,
                self.test_pause_in_bin, self.test_full_bin,
                self.test_old_buttons]

if __name__ == "__main__":
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_macro_cancel_")
