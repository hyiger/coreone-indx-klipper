#!/usr/bin/env python3
# Run a print with two tools against a simulated machine
#
# As run_filament_test.py, with a bed that heats and a file that
# PrusaSlicer made with the profile of coreone/slicer: klippy prints it
# from start to end - homing, the mesh, the first tool primed in the
# waste bin, three layers with a tool change in each, the end - and
# the simulated machine tells what came out of which nozzle where.
#
#   run_print_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, shutil, sys, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, run_bed_test, run_filament_test, run_toolchanger_test
from run_sim_test import Session, TestFailure, check, wait_for
from run_filament_test import MELT_TEMP, SOFT_TEMP, FILAMENT, PURGE
from run_tool_offset_test import PROBE_DEPTH

# The file, and what is in it: two boxes side by side around the middle
# of the bed (see its first lines), the first tool has the left one
PRINT_FILE = "print_two_tools.gcode"
PRINT_TOOLS = (0, 1)
# How each tool begins its first purge in it
FIRST_PURGE = "G1 E1.6 F1200\n"
BOX_SIZE = (20., 20., 0.6)
PRINT_CENTER = (125., 102.)
LAYER_HEIGHT = 0.2
# How far the filament of a nozzle is pulled back at the end of a print
# (FULL_RETRACT of indx_auto_retract.py)
AUTO_RETRACT = 8.
# How far the end g-code lowers the bed below the top of the print
END_BED_DOWN = 50.
# ... and how far below the nozzle at least (a low print: the sheet has
# to come out under the docks)
END_BED_LOW = 100.
# What the first tool prints around the boxes before it starts on them
SKIRT_MARGIN = 8.
# How the load cell sees the extruder pull at the filament (counts for
# each mm/s, 100 of them are 1 g; the pull is negative), and how late (s)
PULL_COUNTS = -50000.
PRESSURE_TAU = 0.05
# How far the bed of the test heats per second at full power
BED_RATE = 12.
# The lock of a nozzle that was picked is made tight by this much of
# the extruder motor (finish_lock_distance of indx_toolchanger.py)
FINISH_LOCK = 1.2

# The bed of the printer: a heater of that name, that may get as hot as
# the printer's ([filaments] holds its table against that)
BED_CONFIG = (("[heater_generic test_bed]\n", "[heater_bed]\n"),
              ("[verify_heater test_bed]\n", "[verify_heater heater_bed]\n"),
              ("bed_heater: test_bed\n", "bed_heater: heater_bed\n"),
              ("max_power: 0.8\nmin_temp: 0\nmax_temp: 100\n",
               "max_power: 0.8\nmin_temp: 0\nmax_temp: 120\n"))
# A purge is a lot of filament on a short way (run_filament_test.py
# has max_extrude_cross_section for that), and the file names its
# objects and has arcs (G2, G3: "arc fitting" of the print profile)
OLD_EXTRUDER = "min_extrude_temp: %.0f\n" % (MELT_TEMP,)
NEW_EXTRUDER = (OLD_EXTRUDER
                + "max_extrude_only_distance: 100\n\n[exclude_object]\n\n"
                "[gcode_arcs]\nresolution: 0.1\n")

def build_config(cfg):
    cfg = run_filament_test.build_config(cfg)
    for old, new in BED_CONFIG + ((OLD_EXTRUDER, NEW_EXTRUDER),):
        check(cfg.count(old) == 1, "sim_toolchanger.cfg changed")
        cfg = cfg.replace(old, new)
    # The pressure advance of the tools is not measured in this print
    # (run_filament_test.py does that): what the file extrudes is what
    # is counted
    old = run_filament_test.PA_SECTION
    check(cfg.count(old) == 1, "the config of run_filament_test.py changed")
    cfg = cfg.replace(old, old + "calibrate_in_print: False\n")
    # (the profile empties a nozzle before the mesh and after the print)
    # (and a tool that feeds nothing in its purge pauses the print)
    return (cfg + "\n[indx_auto_retract]\n"
            "\n[indx_stuck_filament]\nenable: True\n"
            "\n[indx_beeper]\npin: gpio17\n\n[respond]\n")

class PrintSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

# What a g-code file of the profile does with its filament: by tool,
# how much it prints and how much it purges in the waste bin (mm of
# filament), and how often it changes the tool.  The filament of a
# nozzle is pulled back and pushed forth, and only what goes past the
# tip of the nozzle is printed or purged - as in machine_sim.py.
def read_print(path):
    printed, purged, retracted = {}, {}, {}
    tool, in_bin, fresh, changes = None, False, False, 0
    def push(dist):
        back = retracted.get(tool, 0.)
        if dist < 0.:
            retracted[tool] = back - dist
            return
        take = min(back, dist)
        retracted[tool] = back - take
        where = purged if in_bin else printed
        where[tool] = where.get(tool, 0.) + dist - take
    with open(path) as f:
        for line in f:
            line = line.split(";", 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            cmd = parts[0].upper()
            params = {p[0].upper(): p[1:] for p in parts[1:] if len(p) > 1}
            if re.match(r"T\d+$", cmd):
                if int(cmd[1:]) != tool:
                    changes += 1
                    fresh = True
                tool = int(cmd[1:])
            elif cmd == "P0":
                tool = None
            elif cmd == "G12":
                code = int(params.get('S', "0"))
                if code == 90:
                    in_bin = True
                elif code == 91:
                    in_bin = False
            elif cmd == "G27" and tool is not None:
                push(-float(params.get('R', "0")))
                fresh = False
            elif cmd == "INDX_FINISH_LOCK" and tool is not None and fresh:
                push(FINISH_LOCK)
                fresh = False
            elif (cmd == "INDX_CLEAN_NOZZLE" and tool is not None
                  and "FOR_PROBING=1" in [p.upper() for p in parts[1:]]):
                # Before the mesh: a purge in the waste bin (which
                # makes the lock of a nozzle that was just picked tight),
                # and the filament pulled back - forth by as much first,
                # which is purged as well.  What is pulled back is
                # pushed forth again before the next extrusion, by
                # itself: the file knows nothing of it.
                was_in_bin, in_bin = in_bin, True
                push(PURGE + AUTO_RETRACT)
                in_bin = was_in_bin
                fresh = False
            elif cmd == "INDX_AUTO_RETRACT" and tool is not None:
                # In the waste bin: forth by what "retracted" is - which
                # purges what is not needed to get to the tip of the
                # nozzle - and back by as much
                was_in_bin, in_bin = in_bin, True
                push(AUTO_RETRACT)
                push(-AUTO_RETRACT)
                in_bin = was_in_bin
            elif cmd in ("G0", "G1") and 'E' in params and tool is not None:
                dist = float(params['E'])
                if dist > 0.:
                    fresh = False
                push(dist)
    return printed, purged, changes

class Tests(run_filament_test.Tests):
    def __init__(self, args, workdir):
        run_filament_test.Tests.__init__(self, args, workdir,
                                         session_class=PrintSession)
        self.machine.bed_shape = run_bed_test.bed_shape
        self.bed_stop = threading.Event()
        self.bed_thread = None
        self.print_time = 0.
    # The bed follows its heater
    def _run_bed(self):
        api = self.session.api
        last = time.monotonic()
        while not self.bed_stop.wait(0.2):
            now = time.monotonic()
            try:
                power = api.query("heater_bed")['power']
            except Exception:
                # (klippy is on its way down, or up again)
                power = 0.
            self.bed_temp += ((BED_RATE * power - (self.bed_temp - 25.) * 0.02)
                              * (now - last))
            self.write_bed_temp()
            last = now
    def print_state(self):
        return self.session.api.query("print_stats")['state']
    def dock_fan(self):
        return self.session.api.query("fan_generic dock_fan")['speed']

    def test_startup(self):
        api, machine = self.session.api, self.machine
        run_bed_test.Tests.test_startup(self)
        self.bed_thread = threading.Thread(target=self._run_bed, daemon=True)
        self.bed_thread.start()
        self.set_true_offsets(PRINT_TOOLS)
        for tool in PRINT_TOOLS:
            api.gcode_ok("SET_FILAMENT TYPE=%s TOOL=%d" % (FILAMENT, tool))
            machine.set_filament(tool, MELT_TEMP, SOFT_TEMP)
        self.check_clean()
    # A tool that has another filament than the file was sliced for: the
    # print ends in its start g-code, with nothing heated, homed or picked
    def test_wrong_filament(self):
        api, machine = self.session.api, self.machine
        shutil.copy(os.path.join(TEST_DIR, PRINT_FILE),
                    os.path.join(self.gcode_dir, PRINT_FILE))
        tool = PRINT_TOOLS[1]
        api.gcode_ok("M84")
        api.gcode_ok("SET_FILAMENT TYPE=PCTG TOOL=%d" % (tool,))
        heated = []
        def ended():
            heated.append((self.sim.target, api.query("heater_bed")['target'],
                           sum(self.changer()['targets'])))
            return self.print_state() != "printing"
        changes = self.changer()['stats']['changes']
        pos = api.output_pos()
        api.gcode("SDCARD_PRINT_FILE FILENAME=%s" % (PRINT_FILE,), 30.)
        wait_for(ended, 30., "the print to be refused", api)
        ended()
        out = api.output_since(pos)
        check(self.print_state() == "error"
              and "FILAMENT MISMATCH on tool %d" % (tool,) in out
              and "PCTG is loaded" in out,
              "a tool with another filament: the print is '%s'\n%s"
              % (self.print_state(), out[-1000:]))
        check(max(heated) == (0, 0., 0.), "it heated: %s" % (heated,))
        check(api.query("toolhead")['homed_axes'] == ""
              and self.changer()['stats']['changes'] == changes
              and not machine.printed, "it moved: %s, %s"
              % (api.query("toolhead")['homed_axes'], self.changer()))
        # (a print that ended with an error is put away by hand, before the
        # next file can be loaded)
        api.gcode_ok("SDCARD_RESET_FILE")
        api.gcode_ok("SET_FILAMENT TYPE=%s TOOL=%d" % (FILAMENT, tool))
        self.check_clean()
    # The whole print, as klippy runs it from the file
    def test_print(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        path = os.path.join(TEST_DIR, PRINT_FILE)
        shutil.copy(path, os.path.join(self.gcode_dir, PRINT_FILE))
        want_printed, want_purged, want_changes = read_print(path)
        check(sorted(want_printed) == list(PRINT_TOOLS) and want_changes >= 4,
              "the file prints %s and purges %s with %d tool changes"
              % (want_printed, want_purged, want_changes))
        stats = self.changer()['stats']
        start = time.monotonic()
        pos = api.output_pos()
        # (the load cell sees the filament being pushed, as it is on the
        # printer: some 0.5 kg for each mm/s)
        machine.set_nozzle_pressure(PRESSURE_TAU, PULL_COUNTS)
        # (the filament of the first tool is known to be at the tip of its
        # nozzle, as after a load; of the other one nothing is known)
        api.gcode_ok("SET_INDX_RETRACTED TOOL=%d DISTANCE=0"
                     % (PRINT_TOOLS[0],))
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=%s" % (PRINT_FILE,), 30.)
        dock_fan = []
        def ended():
            dock_fan.append(self.dock_fan())
            return self.print_state() != "printing"
        wait_for(ended, 1200., "the print to end", api)
        self.print_time = time.monotonic() - start
        out = api.output_since(pos)
        check(self.print_state() == "complete" and "!!" not in out,
              "the print ended as '%s':\n%s"
              % (self.print_state(), out[-2000:]))
        check("Unknown command" not in out,
              "the file has g-code that klippy does not know:\n%s"
              % ("\n".join([l for l in out.split("\n")
                            if "Unknown command" in l][:10]),))
        api.gcode_ok("M400")
        self.check_clean()
        machine.set_nozzle_pressure(None)
        beeper = api.query("indx_beeper")
        check(beeper['done'] == 1 and beeper['needs_user'] == 0,
              "the beeps of the print: %s" % (beeper,))
        # The first tool was seen to feed, when it was cleaned for the
        # mesh and in the purges of the file.  (Those of the second one
        # say nothing until its filament is known: 25 mm of it.)
        feed = api.query("indx_stuck_filament")
        pulls = [feed['purge_pull'][tool] for tool in PRINT_TOOLS]
        check(feed['enabled'] and feed['cause'] is None
              and pulls[0] is not None
              and all([pull > 1.5 * feed['min_pull'] for pull in pulls
                       if pull is not None]),
              "the purges of the print: %s" % (feed,))
        # The file told its layers (the print status of Klipper)
        info = api.query("print_stats")['info']
        layers = int(round(BOX_SIZE[2] / LAYER_HEIGHT))
        check(info == {'total_layer': layers, 'current_layer': layers},
              "the layers of the print status: %s" % (info,))
        # Each tool printed its box, and what the file has for it
        x0 = PRINT_CENTER[0] - BOX_SIZE[0]
        y0 = PRINT_CENTER[1] - .5 * BOX_SIZE[1]
        for i, tool in enumerate(PRINT_TOOLS):
            printed = machine.printed.get(tool, 0.)
            want = want_printed[tool]
            check(abs(printed - want) <= max(0.5, 0.01 * want),
                  "tool %d printed %.2fmm of filament, the file has %.2fmm"
                  % (tool, printed, want))
            margin = SKIRT_MARGIN if not i else 0.6
            low = (x0 + i * BOX_SIZE[0] - margin, y0 - margin)
            high = (x0 + (i + 1) * BOX_SIZE[0] + margin,
                    y0 + BOX_SIZE[1] + margin)
            if not i:
                # (the skirt goes around both boxes)
                high = (x0 + len(PRINT_TOOLS) * BOX_SIZE[0] + margin, high[1])
            box = machine.printed_box[tool]
            check(low[0] <= box[0] and low[1] <= box[1]
                  and box[2] <= high[0] and box[3] <= high[1],
                  "tool %d printed from %.1f, %.1f to %.1f, %.1f, its box is"
                  " from %.1f, %.1f to %.1f, %.1f"
                  % ((tool,) + tuple(box) + low + high))
            # The first layer is as high over a bed that is not flat as
            # it is meant to be (Z was homed with a probe, that ends a
            # little in the bed)
            lowest, highest = machine.first_layer[tool]
            check(LAYER_HEIGHT - PROBE_DEPTH - 0.04 < lowest
                  and highest < LAYER_HEIGHT + 0.04,
                  "the nozzle of tool %d was %.3f to %.3fmm over the bed in"
                  " the first layer of %.2fmm"
                  % (tool, lowest, highest, LAYER_HEIGHT))
        top = max(machine.print_top.values())
        check(abs(top - BOX_SIZE[2]) < PROBE_DEPTH + 0.04,
              "the print is %.3fmm high and not %.2f" % (top, BOX_SIZE[2]))
        # What was purged is in the waste bin, and nothing is anywhere
        # else
        want = sum(want_purged.values())
        check(abs(machine.bin_fill - want) <= 0.5 and machine.spilled == 0.,
              "%.2fmm of filament are in the waste bin and %.2fmm somewhere"
              " else; the file purges %.2fmm"
              % (machine.bin_fill, machine.spilled, want))
        # The printer is as the end of the file leaves it
        status = self.changer()
        check(status['tool'] == -1 and machine.head_nozzle is None
              and machine.dock_nozzles == list(range(8)),
              "after the print: %s, nozzles %s"
              % (status, machine.dock_nozzles))
        changes = status['stats']['changes'] - stats['changes']
        check(status['stats']['failed_changes'] == stats['failed_changes']
              and changes >= want_changes,
              "%d tool changes for the %d of the file: %s"
              % (changes, want_changes, status['stats']))
        check(sim.target == 0 and api.query("heater_bed")['target'] == 0.
              and status['targets'] == [0.] * 8,
              "heaters after the print: nozzle %d, bed %s, tools %s"
              % (sim.target, api.query("heater_bed")['target'],
                 status['targets']))
        check(not machine.motors_enabled(), "the motors are on")
        # ... with the filament of the last tool pulled back (the other
        # one was on its way to its dock, after the retraction that the
        # print had made before)
        retracted = api.query("indx_auto_retract")['retracted']
        known = [r for r in retracted if r is not None]
        check(len(known) == len(PRINT_TOOLS)
              and min(known) > AUTO_RETRACT - 0.01
              and max(known) < AUTO_RETRACT + 2.,
              "filament pulled back after the print: %s" % (retracted,))
        # ... with the bed lowered, for the sheet to be taken out
        # (in the coordinates of the g-code: the mesh is in between)
        z = api.query("gcode_move")['gcode_position'][2]
        want = max(BOX_SIZE[2] + END_BED_DOWN, END_BED_LOW)
        check(abs(z - want) < 0.05,
              "the bed is %.2fmm below the head after the print, not %.2f"
              % (z, want))
        # Two tools with PLA: the fan of the docks ran (from the second
        # layer on), and the end of the file turned it off
        check(dock_fan[0] == 0. and max(dock_fan) == 1.
              and self.dock_fan() == 0.,
              "the fan of the docks was at %s at the start of the print, at"
              " up to %s in it and is at %s now"
              % (dock_fan[0], max(dock_fan), self.dock_fan()))
        self.max_blob = max([machine.get_filament(tool).blob
                             for tool in PRINT_TOOLS])
        print("     the print took %.0fs: %s printed, %.1fmm purged, %d tool"
              " changes" % (self.print_time,
                            ", ".join(["%.1fmm" % (machine.printed[t],)
                                       for t in PRINT_TOOLS]),
                            machine.bin_fill, changes))
    # A tool that feeds nothing: the load cell sees no pull in its first
    # purge, and the print is paused before anything is printed.  (That
    # purge has to be as long as it is with the measurement of the
    # pressure advance, which the config of this test has off.)
    def test_empty(self):
        api, machine = self.session.api, self.machine
        def feed():
            return api.query("indx_stuck_filament")
        with open(os.path.join(TEST_DIR, PRINT_FILE)) as f:
            text = f.read()
        check(FIRST_PURGE in text, "the first purge of the file changed")
        with open(os.path.join(self.gcode_dir, "empty.gcode"), "w") as f:
            f.write(text.replace(FIRST_PURGE, FIRST_PURGE + "G1 E12 F1200\n",
                                 1))
        printed = dict(machine.printed)
        pos = api.output_pos()
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=empty.gcode", 30.)
        wait_for(lambda: self.print_state() != "printing", 600.,
                 "the print to be paused", api)
        out = api.output_since(pos)
        check(self.print_state() == "paused" and "isn't feeding" in out
              and feed()['cause'] == "empty"
              and feed()['stuck_tool'] == PRINT_TOOLS[0],
              "a tool that feeds nothing: the print is '%s', %s\n%s"
              % (self.print_state(), feed(), out[-1000:]))
        wait_for(lambda: api.query("indx_beeper")['needs_user'] == 1, 8.,
                 "the beeps of that pause")
        check(machine.printed == printed, "it printed before that: %s, then"
              " %s" % (printed, machine.printed))
        api.gcode_ok("CANCEL_PRINT", 60.)
        wait_for(lambda: feed()['cause'] is None, 8.,
                 "the end of the print to be seen")
        self.check_clean()
    # A file that leaves the fan of the docks on: it is turned off when
    # the print is over, as Prusa's firmware does it - not while the
    # print is paused, and also when it is cancelled then
    def test_dock_fan(self):
        api = self.session.api
        for name, lines in (("fan.gcode", 10), ("fan_long.gcode", 600)):
            with open(os.path.join(self.gcode_dir, name), "w") as f:
                f.write("M106 P6 S255\n" + "G4 P200\n" * lines)
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=fan.gcode", 30.)
        wait_for(lambda: self.dock_fan() == 1., 10., "the fan of the docks",
                 api)
        wait_for(lambda: self.print_state() == "complete", 30.,
                 "the print to end", api)
        wait_for(lambda: self.dock_fan() == 0., 5.,
                 "the fan of the docks to stop after the print")
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=fan_long.gcode", 30.)
        wait_for(lambda: self.dock_fan() == 1., 10., "the fan of the docks",
                 api)
        api.gcode_ok("PAUSE", 30.)
        check(self.print_state() == "paused", "the print is '%s' after"
              " PAUSE" % (self.print_state(),))
        time.sleep(3.)
        check(self.dock_fan() == 1., "the fan of the docks is at %s while"
              " the print is paused" % (self.dock_fan(),))
        # (what tidies up after one print does not end another one)
        err = api.gcode("SDCARD_RESET_FILE", 30.)
        check(err is not None and "print is paused" in err
              and self.print_state() == "paused",
              "SDCARD_RESET_FILE in a pause: %s, '%s'"
              % (err, self.print_state()))
        api.gcode_ok("CANCEL_PRINT", 30.)
        wait_for(lambda: self.dock_fan() == 0., 5.,
                 "the fan of the docks to stop after CANCEL_PRINT")
        self.check_clean()
    # A question of a macro beeps when it comes after the printer has
    # worked, once that is over; one that comes at once does not
    def test_question(self):
        api = self.session.api
        def ask(title, work=""):
            api.gcode_ok(work + "\n".join(
                ['RESPOND TYPE=command MSG="action:prompt_%s"' % (line,)
                 for line in ("end", "begin " + title, "show")]))
        def beeps():
            return api.query("indx_beeper")['question']
        count = beeps()
        # (the five seconds are still to come when the prompt is there)
        ask("After some work", "G4 P5000\n")
        check(beeps() == count, "it beeps before the printer waits")
        wait_for(lambda: beeps() == count + 1, 12., "the beep of a question")
        ask("At once")
        time.sleep(3.)
        check(beeps() == count + 1, "a question that came at once: %d beeps"
              % (beeps() - count,))
        self.check_clean()
    def get_tests(self):
        return [self.test_startup, self.test_wrong_filament,
                self.test_print, self.test_empty,
                self.test_dock_fan, self.test_question]
    def run(self):
        try:
            return run_filament_test.Tests.run(self)
        finally:
            self.bed_stop.set()

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_print_")
