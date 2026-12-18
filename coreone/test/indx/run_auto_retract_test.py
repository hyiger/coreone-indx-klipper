#!/usr/bin/env python3
# Run the automatic retraction against a simulated machine with filament
#
# As run_filament_test.py, with [indx_auto_retract]: klippy knows how far
# the filament of a tool is pulled back from the tip of its nozzle, pulls
# it back after a purge, before the bed is probed and when it is told
# to, and pushes it forth before the next extrusion - what Prusa's
# firmware does to keep a nozzle that is not printing empty.
#
#   run_auto_retract_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, run_filament_test, run_toolchanger_test
from run_sim_test import Session, TestFailure, check, wait_for
from run_filament_test import FILAMENT, PRINT_TEMP, PURGE

# How far "retracted" is (mm of filament), and what the sequence that
# gets a nozzle there pushes out of it first
FULL_RETRACT = 8.
SEQUENCE_OUT = 8.
# The temperature that the filament of the test is probed at
PROBING_TEMP = 150.

def build_config(cfg):
    return run_filament_test.build_config(cfg) + "\n[indx_auto_retract]\n"

class RetractSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_filament_test.Tests):
    def __init__(self, args, workdir):
        run_filament_test.Tests.__init__(self, args, workdir,
                                         session_class=RetractSession)
    def state(self):
        status = self.session.api.query("indx_auto_retract")
        return status['retracted'][0], status['auto'][0]
    def sim_retracted(self):
        with self.machine.lock:
            return self.filament().retracted
    # What klippy has for tool 0, and where its filament is
    def check_state(self, dist, auto, msg):
        self.session.api.gcode_ok("M400")
        got, got_auto = self.state()
        if dist is None:
            check(got is None, "klippy has the filament %s back %s, and can"
                  " not know" % (got, msg))
            return
        check(got is not None and abs(got - dist) < 0.01
              and got_auto == auto,
              "klippy has the filament %s back (to be pushed forth: %s) %s,"
              " not %.1f (%s)" % (got, got_auto, msg, dist, auto))
        sim = self.sim_retracted()
        check(abs(sim - dist) < 0.05, "the filament is %.2fmm back in the"
              " nozzle %s, klippy has %.2f" % (sim, msg, dist))
    def moved(self, script, timeout=60.):
        e = self.e_position()
        self.session.api.gcode_ok(script, timeout)
        self.session.api.gcode_ok("M400")
        return self.e_position() - e
    def in_bin(self):
        x, y, height = self.machine.nozzle_position()
        return x > machine_sim.BIN_WALL_X

    def test_startup(self):
        run_filament_test.Tests.test_startup(self)
        # Nothing is known of a nozzle at first, and nothing is done to
        # one that nothing is known of
        self.check_state(None, False, "at the start")
        targets = self.watch_targets("INDX_RETRACT_FOR_PROBING", 60.)
        check(not any(targets), "targets for a nozzle that nothing is known"
              " of: %s" % (targets,))
        self.check_state(None, False, "after INDX_RETRACT_FOR_PROBING")
        self.check_clean()
    # A purge fills the nozzle, and the sequence of the cleaner pulls
    # the filament back after it (M1705): nothing oozes from then on
    def test_purge(self):
        api, machine = self.session.api, self.machine
        self.heat(PRINT_TEMP)
        # What the g-code of a print pulls back and pushes forth, time
        # and again, does not fill a nozzle that nothing is known of:
        # the filament has to get further than it was
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("G750 Y87 F21000")
        api.gcode_ok("\n".join(["G1 E-0.8 F1800", "G1 E0.8 F1800"] * 35),
                     120.)
        self.check_state(None, False, "after 35 retractions and their ways"
                         " back")
        self.take_cleaner()
        fill = machine.bin_fill
        rams = api.query("indx_auto_retract")['bin_rams']
        moved = self.moved("G12 S20", 120.)
        # (for the count of the waste bin: the ram of the retraction ended
        # in the bin)
        check(api.query("indx_auto_retract")['bin_rams'] == rams + 1,
              "the rams in the bin after a purge: %s, %s before"
              % (api.query("indx_auto_retract")['bin_rams'], rams))
        # (The first of those retractions came to a lock that had not
        # been tightened: the tool changer pushed the filament forth
        # and back for it, which left it that far back)
        want = PURGE - machine_sim.TIGHT_DISTANCE + SEQUENCE_OUT
        check(abs(machine.bin_fill - fill - want) < 0.2
              and machine.spilled == 0.,
              "%.2fmm are in the bin after a purge of %.0fmm and the"
              " retraction, %.2fmm somewhere else; %.2fmm are expected"
              % (machine.bin_fill - fill, PURGE, machine.spilled, want))
        check(abs(moved - PURGE) < 0.05, "the extruder is %.2fmm from where"
              " it was, after a purge of %.0fmm" % (moved, PURGE))
        self.check_state(FULL_RETRACT, True, "after a purge")
        check(self.temp() > PRINT_TEMP - 10., "the nozzle has %.0fC"
              % (self.temp(),))
        time.sleep(0.2)
        start = self.blob()
        time.sleep(3.)
        check(self.blob() == start, "%.3fmm oozed out of a hot nozzle with"
              " the filament pulled back" % (self.blob() - start,))
        self.check_clean()
    # The next extrusion starts where the filament is at the tip again.
    # What a print pulls back and pushes forth itself is followed, and
    # left to it - within that print.
    def test_deretract(self):
        api, machine = self.session.api, self.machine
        check(self.in_bin(), "the nozzle is not in the bin")
        fill = machine.bin_fill
        moved = self.moved("G1 E5 F300")
        check(abs(moved - FULL_RETRACT - 5.) < 0.05
              and abs(machine.bin_fill - fill - 5.) < 0.1,
              "the extruder went %.2fmm for G1 E5 with the filament %.0fmm"
              " back, %.2fmm came out" % (moved, FULL_RETRACT,
                                          machine.bin_fill - fill))
        self.check_state(0., False, "after an extrusion")
        # A print that is paused before its first extrusion after a purge:
        # the 1mm that the pause pulls back is the one that the resume
        # pushes forth, and nothing leaves the nozzle
        api.gcode_ok("INDX_AUTO_RETRACT PARK=0", 120.)
        self.check_state(FULL_RETRACT, True, "after INDX_AUTO_RETRACT")
        fill = machine.bin_fill
        moved = self.moved("G1 E-1 F2100")
        self.check_state(FULL_RETRACT + 1., True, "after the 1mm of a pause")
        moved += self.moved("G1 E1 F2100")
        check(abs(moved - FULL_RETRACT) < 0.05
              and abs(machine.bin_fill - fill) < 0.1,
              "the extruder went %.2fmm for a pause and a resume with the"
              " filament %.0fmm back, %.2fmm came out"
              % (moved, FULL_RETRACT, machine.bin_fill - fill))
        self.check_state(0., False, "after the 1mm of a resume")
        # A retraction of the g-code, and its way back
        moved = self.moved("G1 E-0.8 F1800")
        self.check_state(0.8, False, "after G1 E-0.8")
        moved += self.moved("G1 E0.8 F1800")
        check(abs(moved) < 0.02, "the extruder is %.2fmm from where it was"
              " after a retraction and its way back" % (moved,))
        self.check_state(0., False, "after G1 E0.8")
        # ... as long as the tool change of a slicer makes it (G27 R8,
        # and "G1 E8" when the tool is back)
        moved = self.moved("G1 E-8 F1800")
        self.check_state(FULL_RETRACT, False, "after G1 E-8")
        moved += self.moved("G1 E8 F900")
        check(abs(moved) < 0.02, "the extruder is %.2fmm from where it was"
              " after 8mm back and forth" % (moved,))
        self.check_state(0., False, "after G1 E8")
        # What a print leaves pulled back is pushed forth before the
        # first extrusion of the next one
        self.moved("G1 E-8 F1800")
        api.gcode_ok("SDCARD_RESET_FILE")
        self.check_state(FULL_RETRACT, True, "after the end of a print")
        fill = machine.bin_fill
        moved = self.moved("G1 E2 F300")
        check(abs(moved - FULL_RETRACT - 2.) < 0.05
              and abs(machine.bin_fill - fill - 2.) < 0.1,
              "the extruder went %.2fmm for G1 E2 in a new print, %.2fmm"
              " came out" % (moved, machine.bin_fill - fill))
        self.check_state(0., False, "after the first extrusion of a print")
        self.check_clean()
    # Before the bed is probed: a nozzle that is known to be full is
    # heated to where its filament moves, emptied, and cooled down again
    def test_probing(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("G12 S91", 60.)
        api.gcode_ok("G1 X120 Y100 F12000")
        api.gcode_ok("M104 S%.0f" % (PROBING_TEMP,))
        api.gcode_ok("M106 S255")
        api.gcode_ok("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=%.0f"
                     % (PROBING_TEMP + 3.,), 300.)
        api.gcode_ok("M107")
        e = self.e_position()
        targets = self.watch_targets("INDX_RETRACT_FOR_PROBING", 300.)
        api.gcode_ok("M400")
        check(targets and max(targets) == int(PRINT_TEMP)
              and targets[-1] == int(PROBING_TEMP),
              "targets while the nozzle was emptied: %s" % (targets,))
        check(abs(self.e_position() - e + FULL_RETRACT) < 0.05,
              "the extruder went %.2fmm" % (self.e_position() - e,))
        self.check_state(FULL_RETRACT, True, "before probing")
        check(self.temp() < PROBING_TEMP + 5., "the nozzle has %.0fC"
              % (self.temp(),))
        check(api.query("fan")['speed'] == 0., "the print fan is left on")
        # A nozzle that is empty already is left alone
        e = self.e_position()
        targets = self.watch_targets("INDX_RETRACT_FOR_PROBING", 60.)
        check(not [t for t in targets if t != int(PROBING_TEMP)]
              and abs(self.e_position() - e) < 0.01,
              "an empty nozzle: targets %s, the extruder went %.2fmm"
              % (targets, self.e_position() - e))
        self.home_all()
        api.gcode_ok("M104 S0")
        # A move that is refused moves no filament, and counts for
        # nothing: here the nozzle is too cold for it
        self.cool(run_filament_test.MELT_TEMP - 20.)
        self.gcode_error("G1 E-2 F300", "minimum temp")
        self.gcode_error("G1 E2 F300", "minimum temp")
        self.check_state(FULL_RETRACT, True, "after moves that were"
                         " refused")
        self.check_clean()
    # At the end of a print: the nozzle goes to the waste bin for it
    def test_end(self):
        api, machine = self.session.api, self.machine
        # (already empty: nothing to do, and no way to go)
        api.gcode_ok("G1 X120 Y100 Z5 F12000")
        moved = self.moved("INDX_AUTO_RETRACT", 120.)
        check(abs(moved) < 0.01 and not self.in_bin(),
              "an empty nozzle: the extruder went %.2fmm" % (moved,))
        # A full one
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("G750 Y87 F21000")
        self.heat(PRINT_TEMP)
        self.moved("G1 E1 F300")
        self.check_state(0., False, "after an extrusion")
        api.gcode_ok("G12 S91", 60.)
        api.gcode_ok("G1 X120 Y100 Z5 F12000")
        api.gcode_ok("M104 S0")
        fill = machine.bin_fill
        e = self.e_position()
        targets = self.watch_targets("INDX_AUTO_RETRACT", 300.)
        api.gcode_ok("M400")
        check(targets and max(targets) == int(PRINT_TEMP)
              and targets[-1] == 0,
              "targets of INDX_AUTO_RETRACT: %s" % (targets,))
        check(abs(machine.bin_fill - fill - SEQUENCE_OUT) < 0.2
              and machine.spilled < 5.1,
              "%.2fmm are in the bin after the retraction, %.2fmm"
              " somewhere else" % (machine.bin_fill - fill, machine.spilled))
        check(abs(self.e_position() - e) < 0.05 and not self.in_bin(),
              "the extruder is %.2fmm from where it was, the nozzle at"
              " %s" % (self.e_position() - e, self.machine.nozzle_position()))
        self.check_state(FULL_RETRACT, True, "after INDX_AUTO_RETRACT")
        self.check_clean()
    # A nozzle that was just picked: its lock is only tight after some
    # extrusion, and a motor that turns back before that opens it.  The
    # retraction before probing tightens it first, as the tool changer
    # does ahead of a retraction of g-code.
    def test_fresh_lock(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("G750 Y87 F21000")
        self.heat(PRINT_TEMP)
        self.moved("G1 E1 F300")
        self.check_state(0., False, "with a full nozzle")
        api.gcode_ok("G12 S91", 60.)
        api.gcode_ok("P0", 90.)
        api.gcode_ok("T0", 90.)
        check(self.changer()['tool'] == 0, "tool 0 was not picked")
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("G750 Y87 F21000")
        fill = machine.bin_fill
        moved = self.moved("INDX_RETRACT_FOR_PROBING", 300.)
        tight = machine_sim.TIGHT_DISTANCE
        check(abs(moved + FULL_RETRACT - tight) < 0.05
              and abs(machine.bin_fill - fill - tight) < 0.1,
              "the extruder went %.2fmm for a nozzle that was just picked,"
              " %.2fmm came out" % (moved, machine.bin_fill - fill))
        self.check_state(FULL_RETRACT, True, "after the retraction of a"
                         " nozzle that was just picked")
        api.gcode_ok("G12 S91", 60.)
        # The lock can be tightened by a command as well (the tool
        # change of the slicer profile does): the filament goes forth
        # with it, and what is still to be pushed forth is less
        api.gcode_ok("P0", 90.)
        api.gcode_ok("T0", 90.)
        moved = self.moved("INDX_FINISH_LOCK")
        check(abs(moved - tight) < 0.05, "the extruder went %.2fmm for"
              " INDX_FINISH_LOCK" % (moved,))
        self.check_state(FULL_RETRACT - tight, True, "after"
                         " INDX_FINISH_LOCK")
        api.gcode_ok("G1 X120 Y100 Z5 F12000")
        api.gcode_ok("M104 S0")
        # (the micro-controller minds a klippy that goes away while the
        # head still has a target)
        wait_for(lambda: self.sim.target == 0, 5., "the heater to be off")
        self.check_clean()
    # It is kept over a restart of klippy
    def test_restart(self):
        api = self.session.api
        # (what was followed last is written once g-code is at rest)
        wait_for(lambda: api.query("idle_timeout")['state'] != "Printing",
                 10., "g-code to come to rest")
        time.sleep(0.5)
        self.restart_klippy()
        api = self.session.api
        # (what the test before left: pulled back, less what tightened
        # the lock)
        left = FULL_RETRACT - machine_sim.TIGHT_DISTANCE
        got, auto = self.state()
        check(got is not None and abs(got - left) < 0.01 and auto,
              "klippy has the filament %s back (to be pushed forth: %s)"
              " after a restart" % (got, auto))
        # What is told by hand: a filament that was loaded, or one that
        # nothing is known of
        api.gcode_ok("SET_INDX_RETRACTED TOOL=0 UNKNOWN=1")
        check(self.state() == (None, False), "after UNKNOWN=1: %s"
              % (self.state(),))
        api.gcode_ok("SET_INDX_RETRACTED TOOL=0 DISTANCE=%.1f" % (left,))
        self.check_state(left, True, "after SET_INDX_RETRACTED")
        # A flexible filament is not pulled back by the printer: it
        # might get tangled in the extruder
        api.gcode_ok("SET_FILAMENT TYPE=FLEX TOOL=0")
        api.gcode_ok("SET_INDX_RETRACTED TOOL=0 DISTANCE=0")
        e = self.e_position()
        targets = self.watch_targets("INDX_AUTO_RETRACT PARK=0", 60.)
        targets += self.watch_targets("INDX_RETRACT_FOR_PROBING", 60.)
        check(not any(targets) and abs(self.e_position() - e) < 0.01,
              "a flexible filament: targets %s, the extruder went %.2fmm"
              % (targets, self.e_position() - e))
        api.gcode_ok("SET_FILAMENT TYPE=%s TOOL=0" % (FILAMENT,))
        self.check_clean()
        # A nozzle that is lost while it is heated for a retraction: the
        # tool changer turns the heater off, and the wait for it ends -
        # it would hold up what is to be done about the nozzle
        result = []
        thread = threading.Thread(
            target=lambda: result.append(
                api.gcode("INDX_RETRACT_FOR_PROBING", 120.)), daemon=True)
        thread.start()
        wait_for(lambda: self.sim.target == int(PRINT_TEMP), 10.,
                 "the nozzle to be heated")
        self.machine.remove_nozzle()
        thread.join(40.)
        check(not thread.is_alive() and result and result[0] is not None
              and "turned off" in result[0],
              "INDX_RETRACT_FOR_PROBING with a nozzle that was lost: %s"
              % (result,))
        wait_for(lambda: self.changer()['tool'] == -1, 5., "the tool state")
        check(self.sim.target == 0, "the heater has a target of %s after"
              " the nozzle was lost" % (self.sim.target,))
    def get_tests(self):
        return [self.test_startup, self.test_purge, self.test_deretract,
                self.test_probing, self.test_end, self.test_fresh_lock,
                self.test_restart]

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_retract_")
