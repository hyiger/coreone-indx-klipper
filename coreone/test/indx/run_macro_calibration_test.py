#!/usr/bin/env python3
# Run the guided calibration (calibration.cfg of coreone/macros) on a
# simulated machine that nobody has calibrated
#
# The test is the person at the printer: it reads the questions, presses
# their buttons, and pushes the head into the docks by hand.
#
#   run_macro_calibration_test.py --mcu out/klipper.elf
#                                 --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, extension_sim
import run_macro_screen_test as screen
import run_macro_filament_test as filament
import run_bed_test, run_filament_sensor_test, run_homing_test
import run_print_test, run_toolchanger_test, run_touch_test
from run_macro_filament_test import sections, MACRO_DIR
from run_sim_test import Session, check, wait_for
from run_toolchanger_test import near

MIDDLE = (125., 105.)
# Which docks are measured here, and the nozzles of those tools
DOCKS = (0, 1, 2)
# How far the cleaner of this machine is from its place
BIN_SHIFT = (0.6, -0.5)
ORDER = ("home", "docks", "tools", "height", "sensors", "bin", "bed",
         "offsets", "shaper")
# The head of the test has an accelerometer, but no frame that shakes: that
# SHAPER_CALIBRATE is sent, with a tool over the middle of the bed, is what
# is looked at
SHAPER = """
[input_shaper]
shaper_freq_x: 50
shaper_freq_y: 40

[gcode_macro SHAPER_CALIBRATE]
rename_existing: SHAPER_CALIBRATE_BASE
variable_tool: -1
gcode:
    SET_GCODE_VARIABLE MACRO=SHAPER_CALIBRATE VARIABLE=tool VALUE={printer.indx_toolchanger.tool}
"""

def build_config(cfg):
    cfg = screen.build_config(cfg)
    # A printer that nothing is known of, with the precise home and the
    # touches of the printer's own configuration
    cfg, count = re.subn(r'(?m)^dock\d_position: .*\n', '', cfg)
    check(count >= len(DOCKS), "the config has no docks")
    plain = run_homing_test.PLAIN_HOME.replace("    G90\n", "")
    check(cfg.count(plain) == 1, "the home of run_bed_test.py changed")
    cfg = cfg.replace(plain, run_homing_test.PRECISE_HOME)
    marker = "# (the last section"
    check(cfg.count(marker) == 1, "sim_toolchanger.cfg changed")
    cfg = cfg.replace(marker, run_homing_test.HOMING_CONFIG + "\n"
                      + run_touch_test.TOUCH_SECTION
                      + run_filament_sensor_test.SENSOR_SECTIONS + marker)
    old = run_filament_sensor_test.OLD_FILAMENTS
    check(cfg.count(old) == 1, "sim_toolchanger.cfg changed")
    cfg = cfg.replace(old, run_filament_sensor_test.NEW_FILAMENTS)
    return cfg + SHAPER + "\n[indx_selftest]\n\n[indx_setup]\n\n" + sections(
        os.path.join(MACRO_DIR, "calibration.cfg")) + "\n" + sections(
        os.path.join(MACRO_DIR, "wastebin.cfg")) + "\n" + sections(
        os.path.join(MACRO_DIR, "selftest.cfg")) + "\n" + sections(
        os.path.join(MACRO_DIR, "setup.cfg"))

class CalibrationSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(screen.Tests):
    def __init__(self, args, workdir):
        orig, screen.ScreenSession = screen.ScreenSession, CalibrationSession
        screen.Tests.__init__(self, args, workdir)
        screen.ScreenSession = orig
        self.ext = extension_sim.ExtensionSim()
        self.sim.extension = self.ext
        self.machine.set_drivers_restart(True)
        self.machine.fixed_phase = True
        self.machine.set_bin_shift(*BIN_SHIFT)
        self.pos = 0
    # The bed follows its heater, also after a restart of klippy
    def _run_bed(self):
        last = time.monotonic()
        while not self.bed_stop.wait(0.2):
            now = time.monotonic()
            try:
                power = self.session.api.query("heater_bed")['power']
            except Exception:
                power = 0.
            self.bed_temp += ((run_print_test.BED_RATE * power
                               - (self.bed_temp - 25.) * 0.02) * (now - last))
            self.write_bed_temp()
            last = now
    def cal(self):
        return self.session.api.query("gcode_macro CALIBRATE_PRINTER")
    def saved(self, name):
        return self.session.api.query("save_variables")['variables'].get(name)
    # The question that is up: its title, texts and buttons
    def prompt(self):
        lines = [l for l in self.session.api.output_since(self.pos).split("\n")
                 if "action:prompt_" in l]
        title, text, buttons, shown = None, [], {}, False
        for line in lines:
            kind, _, rest = line.split("action:prompt_", 1)[1].partition(" ")
            if kind == "begin":
                title, text, buttons, shown = rest, [], {}, False
            elif kind == "text":
                text.append(rest)
            elif kind in ("button", "footer_button"):
                name, command = rest.split("|")[:2]
                buttons[name] = command
            elif kind == "show":
                shown = True
            elif kind == "end":
                title, text, buttons, shown = None, [], {}, False
        return (title, " ".join(text), buttons) if shown else (None, "", {})
    def asks(self, title, *buttons):
        got = self.prompt()
        check(got[0] is not None and title in got[0]
              and all([b in got[2] for b in buttons]),
              "the question should be '%s' with %s and is %s\n%s"
              % (title, buttons, got,
                 self.session.api.output_since(self.pos)[-1500:]))
        return got
    def press(self, button, timeout=600.):
        title, text, buttons = self.prompt()
        check(button in buttons, "there is no button '%s': %s"
              % (button, (title, buttons)))
        err = self.session.api.gcode(buttons[button], timeout)
        self.session.api.gcode_ok("M400", 60.)
        return err
    def press_ok(self, button, timeout=600.):
        err = self.press(button, timeout)
        check(err is None, "'%s' ended with: %s\n%s" % (
            button, err, self.session.api.output_since(self.pos)[-1500:]))
        self.check_clean()
    # A button that saves: klippy starts anew, and asks by itself
    def press_saves(self, button, timeout=600.):
        command = self.prompt()[2][button]
        old = self.session.api
        old.send("gcode/script", {"script": command})
        with old.cond:
            closed = old.cond.wait_for(lambda: old.closed, timeout)
        check(closed, "'%s' did not save anything: %s" % (
            button, old.output_since(self.pos)[-1500:]))
        self.check_clean()
        self.check_head_at(MIDDLE, "where '%s' left the head" % (button,), 0.5)
        self.session.reconnect()
        self.session.wait_state("ready")
        self.wait_checked()
        self.pos = 0
        check(not self.saved("calibrate_resume") or self.prompt()[0] is None,
              "the question came before klippy was ready")
        wait_for(lambda: self.prompt()[0], 30., "the next question")
    def step(self):
        return self.cal()['step']

    def test_startup(self):
        api = self.session.api
        self.session.wait_state("ready")
        status = self.wait_checked()
        check(status['docks'] == [None] * 8 and status['tool'] == -1,
              "state %s" % (status,))
        self.bed_thread = threading.Thread(target=self._run_bed, daemon=True)
        self.bed_thread.start()
        # A printer that nobody has calibrated offers its setup by itself
        wait_for(lambda: self.prompt()[0], 20., "the offer of the setup")
        title, text, buttons = self.asks(
            "Set up this printer", "Start", "Calibration only",
            "Don't ask again", "Not now")
        check("not been calibrated yet" in text, "the offer: %s" % (text,))
        self.press_ok("Not now")
        check(self.prompt()[0] is None and not self.saved("setup_asked"),
              "after 'Not now': %s" % (self.prompt(),))
        for script, text in (("CALIBRATE_PRINTER STEP=belts", "home, docks"),
                             ("_CAL_HOME_MEASURE", "isn't the current"
                                                   " calibration step"),
                             ("_CAL_DOCK_MEASURE", "isn't the current"
                                                   " calibration step"),
                             ("_CAL_DOCK_SKIP", "No dock is waiting"),
                             ("_CAL_SKIP", "No calibration is waiting"),
                             ("_CAL_STOP", "No calibration is waiting")):
            self.gcode_error(script, text)
        check(self.step() == "none", "step %s" % (self.step(),))
        self.check_clean()
    # The self-test, before anything is calibrated: nothing moves in it
    def test_selftest(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        before = self.settled(machine.position)
        api.gcode_ok("SELFTEST_PRINTER")
        title, text, buttons = self.asks("Self-test", "Start", "Close")
        check("Nothing will move" in text, "the text: %s" % (text,))
        self.press_ok("Start", 120.)
        status = api.query("indx_selftest")
        title, text, buttons = self.asks("Self-test: no problems found", "Run again",
                                         "Test the heaters", "Close")
        check(status['failed'] == [] and not status['running']
              and status['results']['boards'] == "passed"
              and status['results']['fans'] == "passed"
              and "print fan" in status['messages']['fans']
              and "heat break fan" in status['messages']['fans']
              and "extension board" in status['messages']['boards'],
              "the self-test: %s" % (status,))
        check("All good: boards" in text and "fans." in text,
              "the result: %s" % (text,))
        check(api.query("fan")['speed'] == 0.
              and api.query("extruder")['target'] == 0.
              and api.query("toolhead")['homed_axes'] == "",
              "after the self-test: fan %s, target %s" % (
                  api.query("fan"), api.query("extruder")['target']))
        self.check_head_at(before, "the self-test", 0.05)
        # A fan that does not turn, and a board that is gone
        sim.heatbreak_fan_stalled = True
        self.press_ok("Run again", 120.)
        sim.heatbreak_fan_stalled = False
        title, text, buttons = self.asks("Self-test: 1 of 5 failed", "Run again")
        check("Fans: FAILED" in text and "heat break fan isn't turning" in text
              and "before you print" in text, "a stalled fan: %s" % (text,))
        # The heaters are asked for by themselves; without a tool in the
        # head the nozzle is left out
        self.press_ok("Test the heaters")
        title, text, buttons = self.asks("Test the heaters", "Bed only",
                                         "Back")
        check("Bed and nozzle" not in buttons and "There's no tool in the head"
              in text, "the heater question: %s" % ((text, buttons),))
        self.press_ok("Back")
        self.asks("Self-test: 1 of 5 failed", "Close")
        self.press_ok("Close")
        check(self.prompt()[0] is None, "closed: %s" % (self.prompt(),))
        # Not in a print
        with open(os.path.join(self.gcode_dir, "st.gcode"), "w") as f:
            f.write("G4 P500\n" * 8)
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=st.gcode")
        wait_for(lambda: self.print_state() == "printing", 5., "the print",
                 api)
        for script in ("SELFTEST_PRINTER", "_ST_RUN", "INDX_SELFTEST"):
            self.gcode_error(script, "print")
        wait_for(lambda: self.print_state() == "complete", 30.,
                 "the end of the print", api)
        api.gcode_ok("SDCARD_RESET_FILE")
        self.check_clean()
    # The setup: the self-test, and from its result on to the calibration
    def test_setup(self):
        api = self.session.api
        api.gcode_ok("SETUP_PRINTER")
        self.asks("Set up this printer", "Start", "Not now")
        self.press_ok("Start", 120.)
        self.asks("Self-test: no problems found", "Continue", "Run again", "Close")
        # The parts that not every printer has.  This printer.cfg is not
        # the one of coreone/config: it has no line to switch on, so no
        # restart is asked for
        self.press_ok("Continue", 60.)
        title, text, buttons = self.asks("Optional parts", "Continue",
                                         "Close")
        setup = api.query("indx_setup")
        check(setup['detected'] and setup['sensor'] in ("absent", "ready")
              and setup['filter_fan'] in ("found", "not found")
              and setup['parts']['filtration'] == "no line"
              and not setup['restart_needed']
              and "Tool offset sensor" in text and "Filter fan"
              in text, "the parts: %s, %s" % (setup, text))
        self.press_ok("Continue")
        self.asks("Calibrate the printer", "Start", "One step", "Close")
        self.press_ok("Close")
        check(self.prompt()[0] is None and self.step() == "none"
              and api.query("gcode_macro SELFTEST_PRINTER")['next'] == "",
              "after the setup: %s" % (self.prompt(),))
        self.check_clean()
    # Beginning, with a look at everything that can be pressed instead
    def test_home(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("CALIBRATE_PRINTER")
        title, text, buttons = self.asks("Calibrate the printer", "Start",
                                         "One step", "Close")
        check("reset button" in text, "the text: %s" % (text,))
        self.press_ok("One step")
        check(len(self.asks("Which step?", "Close", "Docks")[2])
              == len(ORDER) + 1, "steps: %s" % (self.prompt(),))
        self.press_ok("Close")
        check(self.prompt()[0] is None and self.step() == "none",
              "after Close: %s" % (self.prompt(),))
        # A step that needs what was not done
        api.gcode_ok("CALIBRATE_PRINTER STEP=tools")
        self.asks("3 of 9: Tool change", "Start", "Skip", "Stop")
        err = self.press("Start")
        check(err is not None and "No docks are calibrated" in err,
              "tools without docks: %s" % (err,))
        wait_for(lambda: "didn't work" in (self.prompt()[0] or ""), 10.,
                 "the question after the error")
        self.asks("That didn't work", "Try again", "Skip", "Stop")
        self.press_ok("Try again")
        self.asks("Tool change", "Start")
        self.press_ok("Stop")
        check(self.prompt()[0] is None and self.step() == "none"
              and self.saved("calibrate_next") == "tools",
              "after Stop: %s, next %s" % (self.prompt(),
                                           self.saved("calibrate_next")))
        # What was stopped can go on, or begin again
        api.gcode_ok("CALIBRATE_PRINTER")
        self.asks("Calibration, next: Tool change", "Continue")
        self.press_ok("Start over")
        self.asks("1 of 9: Homing", "Lower bed 20 mm", "Start")
        self.gcode_error("CALIBRATE_PRINTER STEP=bed", "already at 'Homing'")
        # The bed goes down, and is not taken for homed after that
        # (with the names of places that an old print has left)
        z = machine.z_position()
        api.gcode_ok("G92 X50 Y50 Z32")
        self.press_ok("Lower bed 20 mm")
        self.asks("1 of 9: Homing", "Start")
        check(abs(machine.z_position() - z - 20.) < 0.05
              and api.query("toolhead")['homed_axes'] == "",
              "the bed went %.2fmm, homed: '%s'" % (
                  machine.z_position() - z,
                  api.query("toolhead")['homed_axes']))
        self.press_ok("Start")
        self.asks("Is the head at the back left?", "Yes, measure", "No, stop")
        # The question can be had again
        api.gcode_ok("CALIBRATE_PRINTER")
        self.asks("1 of 9: Homing", "Start")
        self.press_ok("Start")
        # (with the mesh of a print before, which wants to move Z along)
        api.gcode_ok("BED_MESH_PROFILE LOAD=slope")
        self.press_saves("Yes, measure")
        refine = self.session.api.query("corexy_home_refine")
        check(refine['calibrated'], "status %s" % (refine,))
        self.asks("2 of 9: Docks", "Start", "Skip", "Stop")
    def push(self, dock):
        wait_for(lambda: not self.machine.motors_enabled(), 2.,
                 "the motors to be turned off")
        # (the dock is moved to where the motors hold a head in it, as in
        # test_dock of run_homing_test.py)
        machine = self.machine
        dx, dy = machine.dock_seat(dock)
        seat = machine.nearest_in_step(dx, dy)
        x, y = machine.docks[dock]
        machine.move_dock(dock, seat[0] + x - dx, seat[1] + y - dy)
        machine.push_head_into_dock(dock)
    def middle(self):
        wait_for(lambda: not self.machine.motors_enabled(), 2.,
                 "the motors to be turned off")
        self.machine.push_head(*MIDDLE)
    def test_docks(self):
        machine = self.machine
        self.press_ok("Start")
        for dock in DOCKS:
            self.asks("Push the head into dock %d" % (dock,), "Measure",
                      "Skip dock", "Stop")
            if dock == 1:
                # Pressed without a head in the dock
                err = self.press("Measure")
                check(err is not None and "didn't come to a stop" in err,
                      "an empty dock: %s" % (err,))
                self.check_clean()
                wait_for(lambda: "didn't work" in (self.prompt()[0] or ""),
                         10., "the question after the error")
                self.press_ok("Try again")
                self.asks("Push the head into dock 1", "Measure")
                # ... and the question called up again is the same one
                self.session.api.gcode_ok("CALIBRATE_PRINTER")
                self.asks("Push the head into dock 1", "Measure")
            self.push(dock)
            measure = self.prompt()[2]["Measure"]
            self.press_ok("Measure")
            found = self.changer()['docks'][dock]
            check(near(found, machine.docks[dock], 0.15), "dock %d found at"
                  " %s, is at %s" % (dock, found, machine.docks[dock]))
            # The same press once more, when the next dock is asked for: the
            # motors stay off (#331)
            self.asks("Push the head into dock %d" % (dock + 1,), "Measure")
            wait_for(lambda: not machine.motors_enabled(), 2.,
                     "the motors to be turned off")
            self.gcode_error(measure, "button is for dock %d" % (dock,))
            self.asks("Push the head into dock %d" % (dock + 1,), "Measure")
            check(not machine.motors_enabled()
                  and self.changer()['calibrating'] == dock + 1,
                  "an old Measure at dock %d: %s"
                  % (dock + 1, self.changer()))
        # One that is left out: the head is inside of it
        self.asks("Push the head into dock 3", "Skip dock")
        self.push(3)
        self.press_ok("Skip dock")
        self.asks("Push the head to the middle", "It's in the middle", "Stop")
        check(not machine.motors_enabled(), "the motors hold the head")
        # Called up again it is the same question, and a button of an older
        # one, on another screen, does not home from in there
        self.session.api.gcode_ok("CALIBRATE_PRINTER")
        self.asks("Push the head to the middle", "It's in the middle", "Stop")
        self.gcode_error("_CAL_DOCKS_START MISSING=0", "may be in a dock")
        self.asks("Push the head to the middle", "It's in the middle", "Stop")
        check(not machine.motors_enabled()
              and self.session.api.query("toolhead")['homed_axes'] == ""
              and not self.cal()['running'],
              "something moved: %s" % (self.cal(),))
        self.middle()
        # (the last one is next: in front of the waste bin)
        self.session.api.gcode_ok("SET_GCODE_VARIABLE MACRO=CALIBRATE_PRINTER"
                                  " VARIABLE=dock VALUE=6")
        self.press_ok("It's in the middle")
        self.asks("Push the head into dock 7", "Skip dock")
        # Stopped there: nothing is homed until the head is elsewhere
        self.press_ok("Stop")
        title, text, buttons = self.asks("Calibration stopped", "Save", "Close")
        check("middle of the bed" in text and "not been saved" in text
              and not machine.motors_enabled() and self.step() == "none",
              "stopped in front of the last dock: %s" % (text,))
        self.middle()
        self.press_ok("Close")
        # ... and on again: only those that are missing
        self.session.api.gcode_ok("CALIBRATE_PRINTER")
        self.press_ok("Continue")
        self.asks("Push the head to the middle", "It's in the middle")
        self.press_ok("It's in the middle")
        check(self.changer()['head_in_dock'] is None,
              "still to be pushed aside")
        self.asks("2 of 9: Docks", "Missing only", "Start")
        self.press_ok("Missing only")
        self.asks("Push the head into dock 3", "Skip dock")
        self.press_ok("Skip dock")
        self.middle()
        self.session.api.gcode_ok("SET_GCODE_VARIABLE MACRO=CALIBRATE_PRINTER"
                                  " VARIABLE=dock VALUE=6")
        self.press_ok("It's in the middle")
        self.asks("Push the head into dock 7", "Skip dock")
        self.press_ok("Skip dock")
        self.middle()
        self.press_ok("It's in the middle")
        self.asks("Loosen the dock screws", "All loosened")
        self.press_saves("All loosened")
        docks = self.changer()['docks']
        check([d is not None for d in docks] == [i in DOCKS
                                                 for i in range(8)],
              "docks after the restart: %s" % (docks,))
        self.asks("3 of 9: Tool change", "Start")
    # Klipper starts anew while the head is in a dock: that it is there is
    # not forgotten, whatever step is chosen after that
    def test_dock_restart(self):
        self.press_ok("Stop")
        self.session.api.gcode_ok("CALIBRATE_PRINTER STEP=docks")
        self.press_ok("Missing only")
        self.asks("Push the head into dock 3", "Measure")
        self.push(3)
        old = self.session.api
        old.send("gcode/script", {"script": "RESTART"})
        with old.cond:
            check(old.cond.wait_for(lambda: old.closed, 30.), "no restart")
        self.session.reconnect()
        self.session.wait_state("ready")
        self.wait_checked()
        self.pos = 0
        api = self.session.api
        for i in range(2):
            api.gcode_ok("CALIBRATE_PRINTER STEP=tools")
            self.asks("Push the head to the middle", "It's in the middle")
            self.gcode_error("_CAL_TOOLS_FIRST", "may be in a dock")
            if not i:
                # Stopped right there: told again, and asked again after it
                self.press_ok("Stop")
                text = self.asks("Calibration stopped", "Close")[1]
                check("middle of the bed" in text, "the text: %s" % (text,))
        check(not self.machine.motors_enabled()
              and api.query("toolhead")['homed_axes'] == "",
              "something moved: %s" % (api.query("toolhead"),))
        self.middle()
        self.press_ok("It's in the middle")
        check(self.changer()['head_in_dock'] is None,
              "still to be pushed aside")
        # ... and neither are the screws of the docks
        self.asks("Loosen the dock screws", "All loosened", "Stop")
        self.gcode_error("_CAL_TOOLS_FIRST", "dock screws are still tight")
        self.press_ok("Stop")
        api.gcode_ok("CALIBRATE_PRINTER STEP=docks")
        self.asks("2 of 9: Docks", "Skip")
        self.press_ok("Skip")
        self.asks("Loosen the dock screws", "All loosened", "Stop")
        self.press_ok("Stop")
        api.gcode_ok("CALIBRATE_PRINTER STEP=tools")
        self.press_ok("All loosened")
        self.asks("3 of 9: Tool change", "Start", "Skip", "Stop")
        self.check_clean()
        # Left out after a dock that could not be measured: the screws are
        # tight, and no tool is fetched before they are loosened
        self.press_ok("Stop")
        api.gcode_ok("CALIBRATE_PRINTER STEP=docks")
        self.press_ok("Missing only")
        self.asks("Push the head into dock 3", "Measure")
        self.gcode_error("_CAL_SKIP", "Answer that prompt first")
        err = self.press("Measure")
        check(err is not None and "didn't come to a stop" in err,
              "an empty dock: %s" % (err,))
        self.check_clean()
        wait_for(lambda: "didn't work" in (self.prompt()[0] or ""), 10.,
                 "the question after the error")
        # (it was moved away from the docks: nobody has to push it)
        check(self.changer()['head_in_dock'] is None,
              "still noted in dock %s" % (self.changer()['head_in_dock'],))
        self.press_ok("Skip")
        for i in range(2):
            self.asks("Loosen the dock screws", "All loosened")
            api.gcode_ok("CALIBRATE_PRINTER")
        self.press_ok("All loosened")
        self.asks("3 of 9: Tool change", "Start", "Skip", "Stop")
        self.check_clean()
    def test_tools(self):
        self.take_events()
        self.press_ok("Start")
        check(self.seen() == ["picked 0", "parked in 0"],
              "the first tool")
        self.check_head_at(MIDDLE, "after the first tool", 0.5)
        self.asks("Did that go smoothly?", "Yes, continue",
                  "No, redo docks")
        self.press_ok("Yes, continue")
        check(self.seen() == ["picked 0", "parked in 0", "picked 1",
                              "parked in 1", "picked 2", "parked in 2"]
              and self.tool() == -1, "the other tools")
        self.asks("4 of 9: Bed height", "Start")
    def test_height(self):
        self.press_ok("Start")
        check(self.homed() == "xyz" and self.tool() == 0
              and abs(self.z() - 50.) < 0.1, "homed '%s', tool %s, Z %.2f"
              % (self.homed(), self.tool(), self.z()))
        self.check_head_at(MIDDLE, "after the home of Z", 0.5)
        self.asks("5 of 9: Filament sensors", "All empty",
                  "All loaded")
    # What other macros do while the calibration waits
    def test_others(self):
        api = self.session.api
        self.gcode_error("SCREEN_HOME", "the calibration is waiting")
        with open(os.path.join(self.gcode_dir, "later.gcode"), "w") as f:
            f.write("G4 P100\n")
        self.gcode_error("PRINT_AFTER FILE=later.gcode SECONDS=1",
                         "the calibration is waiting for an answer")
        time.sleep(3.)
        check(self.print_state() == "standby",
              "a delayed print in the calibration: %s" % (self.print_state(),))
        self.asks("5 of 9: Filament sensors")
        # ... nor does one that somebody starts (#297)
        self.gcode_error("SDCARD_PRINT_FILE FILENAME=later.gcode",
                         "the calibration is waiting for an answer")
        check(self.print_state() == "standby",
              "a print started in the calibration: %s"
              % (self.print_state(),))
        self.asks("5 of 9: Filament sensors")
        # ... nor one that a host streams, which is told so (#396)
        pos = api.output_pos()
        self.gcode_error("HOST_PRINT STATE=start",
                         "the calibration is waiting for an answer")
        check("action:cancel" in api.output_since(pos)
              and not self.changer()['host_print'],
              "a host's print began in the calibration")
        self.asks("5 of 9: Filament sensors", "Skip", "Stop")
        # A load that waits, and a button of the calibration
        api.gcode_ok("LOAD_FILAMENT TOOL=1 FILAMENT=PLA", 300.)
        self.gcode_error("_CAL_SENSORS_RUN FILAMENT=0", "is waiting for an"
                                                        " answer")
        api.gcode_ok("_LOAD_FILAMENT_ABORT", 300.)
        api.gcode_ok("CALIBRATE_PRINTER")
        self.asks("5 of 9: Filament sensors", "All empty")
        self.check_clean()
    def test_sensors(self):
        for tool in range(8):
            with self.ext.lock:
                self.ext.filament_sensors[tool] = (
                    extension_sim.FS_HAS_FILAMENT if tool % 2
                    else extension_sim.FS_NO_FILAMENT)
        self.session.api.gcode_ok("SCREEN_HOME" if self.step() == "none"
                                  else "_CAL_PARK", 120.)
        self.press_saves("All empty")
        wait_for(lambda: self.session.api.query("indx_filament_sensors")[
            'filament_detected'] == [False] * 8, 5., "sensors that see none")
        self.asks("6 of 9: Waste bin", "Standard bin",
                  "Extended bin", "Skip", "Stop")
    def test_bin(self):
        self.machine.max_wall_push = 0.
        # A nozzle that is still warm is left to cool
        self.sim.temp = 80.
        self.press_saves("Extended bin", 900.)
        check(self.saved("wastebin_capacity") == 150000., "the extended bin"
              " holds %s pellets" % (self.saved("wastebin_capacity"),))
        cleaner = self.session.api.query("indx_nozzle_cleaner")
        check(near(cleaner['origin_offset'], BIN_SHIFT, 0.15)
              and self.machine.max_wall_push < 0.3,
              "the cleaner: %s, %.2fmm in the wall"
              % (cleaner['origin_offset'], self.machine.max_wall_push))
        self.asks("7 of 9: Bed heater", "Start")
    def test_bed(self):
        cfg = self.session.api.query("configfile")['settings']['heater_bed']
        check(cfg['control'] == "watermark", "heater_bed: %s" % (cfg,))
        self.session.api.gcode_ok("_CAL_PARK")
        self.machine.push_head(*MIDDLE) if (
            not self.machine.motors_enabled()) else None
        self.press_saves("Start", 1200.)
        cfg = self.session.api.query("configfile")['settings']['heater_bed']
        check(cfg['control'] == "pid" and cfg['pid_kp'] > 0.,
              "heater_bed: %s" % (cfg,))
        check(self.session.api.query("heater_bed")['target'] == 0.,
              "the bed is still heated")
        self.asks("8 of 9: Nozzle offsets", "Nozzles are clean",
                  "Purge and wipe")
    def test_offsets(self):
        machine = self.machine
        self.press_saves("Nozzles are clean", 1800.)
        offsets = self.changer()['offsets']
        for tool in DOCKS[1:]:
            want = [a - b for a, b in zip(machine.nozzle_offsets[tool],
                                          machine.nozzle_offsets[0])]
            got = [a - b for a, b in zip(offsets[tool], offsets[0])]
            check(max([abs(a - b) for a, b in zip(want, got)]) < 0.08,
                  "tool %d is off tool 0 by %s, measured %s"
                  % (tool, want, got))
        self.asks("9 of 9: Vibrations", "Start")
    def test_shaper(self):
        api = self.session.api
        self.press_ok("Start")
        check(api.query("gcode_macro SHAPER_CALIBRATE")['tool'] >= 0,
              "SHAPER_CALIBRATE was not sent")
        self.asks("The printer is calibrated", "Close")
        self.press_ok("Close")
        check(self.step() == "none" and self.saved("calibrate_next") == "none"
              and not self.saved("calibrate_resume"),
              "after the end: %s" % (self.cal(),))
    # One step alone: it saves, and nothing follows
    def test_one(self):
        api = self.session.api
        api.gcode_ok("G28 X Y", 120.)
        api.gcode_ok("CALIBRATE_PRINTER")
        self.asks("Calibrate the printer", "Start")
        self.press_ok("One step")
        self.press_ok("Filament sensors")
        title = self.asks("Filament sensors", "All loaded")[0]
        check("of 9" not in title, "the title: %s" % (title,))
        api.gcode_ok("_CAL_PARK", 60.)
        self.press_saves("All loaded")
        self.asks("Step complete", "Close")
        self.press_ok("Close")
        # A printer that starts without that has no question
        self.restart_klippy()
        self.pos = 0
        # (nor is the setup offered: the docks are calibrated)
        time.sleep(13.)
        check(self.prompt()[0] is None and self.step() == "none",
              "a question after a restart: %s" % (self.prompt(),))
        self.check_clean()
    # A nozzle in the head that the printer does not know
    def test_unknown_nozzle(self):
        self.session.stop_klippy()
        self.machine.set_dock_nozzle(1, None)
        self.machine.insert_nozzle(1)
        self.restart_klippy({'tool': None, 'changing': False})
        self.pos = 0
        api = self.session.api
        api.gcode_ok("CALIBRATE_PRINTER STEP=docks")
        before = self.settled(self.machine.position)
        err = self.press("Start")
        check(err is not None and "doesn't know which one" in err,
              "docks with a nozzle in the head: %s" % (err,))
        self.check_head_at(before, "a refused step", 0.05)
        wait_for(lambda: "didn't work" in (self.prompt()[0] or ""), 10.,
                 "the question after the error")
        self.press_ok("Stop")
        self.check_clean()
    def get_tests(self):
        return [self.test_startup, self.test_selftest, self.test_setup,
                self.test_home,
                self.test_docks,
                self.test_dock_restart, self.test_tools, self.test_height,
                self.test_others, self.test_sensors, self.test_bin,
                self.test_bed,
                self.test_offsets, self.test_shaper, self.test_one,
                self.test_unknown_nozzle]
    def get_setup_tests(self):
        return [self.test_startup]

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    run_toolchanger_test.main(Tests, "indx_macro_calibration_")
