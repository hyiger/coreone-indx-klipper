#!/usr/bin/env python3
# Run purging and wiping against a simulated machine with filament in it
#
# As run_bed_test.py, with filament in a nozzle (machine_sim.py): it
# only flows from a nozzle that is hot enough, what is pushed out goes
# into the waste bin or somewhere it should not, a hot nozzle oozes,
# some of it all stays hanging on the nozzle, the brush takes off what
# is soft - and a blob that has set is what the bed gets probed with.
#
#   run_filament_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, run_bed_test, run_toolchanger_test
from run_sim_test import Session, TestFailure, check, wait_for
from run_bed_test import Z_HOP
from run_tool_offset_test import PROBE_DEPTH

# The filament of the test: klippy has it as PLA (215C to print, wiped
# and probed at 150C), the simulated nozzle lets it flow from 170C and
# has a blob of it set below 120C
FILAMENT = "PLA"
PRINT_TEMP = 215.
MELT_TEMP = 170.
SOFT_TEMP = 120.
# What a purge of the firmware's sequence pushes out (mm of filament)
PURGE = 25.
# A blob of less than this is none (mm of filament)
CLEAN_BLOB = 0.01

# The pressure in the simulated nozzle follows the extruder with this
# delay (s), and the load cell sees this much of it (counts for every
# mm/s of filament: 150 g).  The calibration of the test goes between
# these feedrates (mm/s of filament; the simulated motor has a hundredth
# of a millimetre to a step, a slower flow is a few steps a plateau).
PRESSURE_TAU = 0.05
PRESSURE_COUNTS = 15000.
PA_FEEDRATE = 8.
PA_SLOW_FEEDRATE = 2.
# What comes out is that delay to within this (the simulated machine
# makes a step of its pressure every millisecond or two, and the
# computer of a test run has other things to do)
PA_TOLERANCE = 0.02

# The printer does not extrude with a cold nozzle (sim_toolchanger.cfg
# lets it, for tests that have no filament to mind), and takes the
# pattern of a pressure advance calibration
OLD_MIN_TEMP = "min_extrude_temp: 0\n"
NEW_MIN_TEMP = ("max_extrude_cross_section: 50\nmin_extrude_temp: %.0f\n"
                % (MELT_TEMP,))
PA_SECTION = "\n[indx_pressure_advance]\n"

def build_config(cfg):
    cfg = run_bed_test.build_config(cfg)
    check(cfg.count(OLD_MIN_TEMP) == 1, "sim_toolchanger.cfg changed")
    return cfg.replace(OLD_MIN_TEMP, NEW_MIN_TEMP) + PA_SECTION

class FilamentSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_bed_test.Tests):
    def __init__(self, args, workdir, session_class=FilamentSession):
        run_bed_test.Tests.__init__(self, args, workdir,
                                    session_class=session_class)
        self.max_blob = 0.
        self.probe_error = 0.
        self.sim.force_at_func = self.machine.pressure_force
    def filament(self):
        return self.machine.get_filament()
    def run_output(self, script, timeout=300.):
        api = self.session.api
        pos = api.output_pos()
        api.gcode_ok(script, timeout)
        return api.output_since(pos)
    def blob(self):
        with self.machine.lock:
            return self.filament().blob
    def temp(self):
        return self.sim.temp
    def heat(self, temp):
        self.session.api.gcode_ok("M109 S%.0f" % (temp,), 120.)
    # Heater off and the fan on, until the nozzle is below a temperature
    def cool(self, temp):
        api = self.session.api
        api.gcode_ok("M104 S0")
        api.gcode_ok("M106 S255")
        api.gcode_ok("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=%.0f"
                     % (temp,), 300.)
        api.gcode_ok("M107")
    # How far the nozzle itself is above the bed at the height that
    # klippy has it at after a home
    def nozzle_error(self):
        x, y, height = self.nozzle()
        # (what the bed feels is the blob, if one has set)
        height += self.machine.blob_height()
        return height - Z_HOP

    def test_startup(self):
        api, machine = self.session.api, self.machine
        run_bed_test.Tests.test_startup(self)
        api.gcode_ok("G28 X Y", 60.)
        api.gcode_ok("T0", 60.)
        self.set_true_offsets((0,))
        api.gcode_ok("SET_FILAMENT TYPE=%s TOOL=0" % (FILAMENT,))
        machine.set_filament(0, MELT_TEMP, SOFT_TEMP)
        # (what the tests extrude is so much more, not up to a place)
        api.gcode_ok("M83")
        self.home_all()
        self.home_height = self.nozzle_error()
        check(-PROBE_DEPTH < self.home_height < 0.,
              "the clean nozzle is %.3fmm from where Z has it"
              % (self.home_height,))
        self.check_clean()
    # Filament does not flow from a cold nozzle, and the printer does
    # not push it
    def test_cold(self):
        api, machine = self.session.api, self.machine
        check(self.temp() < MELT_TEMP, "the nozzle has %.0fC" % (self.temp(),))
        self.take_cleaner()
        e = machine.e_position()
        self.gcode_error("G12 S20", "minimum temp", 60.)
        api.gcode_ok("M400")
        check(abs(machine.e_position() - e) < 0.01,
              "the extruder went %.2fmm with a cold nozzle"
              % (machine.e_position() - e,))
        check(machine.bin_fill == 0. and self.blob() == 0.,
              "%.2fmm in the bin, a blob of %.3fmm"
              % (machine.bin_fill, self.blob()))
        api.gcode_ok("G12 S91", 60.)
        api.gcode_ok("G1 X120 Y100 F12000")
        self.check_clean()
    # A purge goes into the waste bin, and leaves something on the
    # nozzle that the brush takes off
    def test_purge(self):
        api, machine = self.session.api, self.machine
        self.heat(PRINT_TEMP)
        self.take_cleaner()
        # (the filament was not pulled back: it oozed while it got hot)
        before = self.blob()
        api.gcode_ok("G12 S20", 90.)
        api.gcode_ok("M400")
        purged, strokes = self.take_cleaner()
        check(abs(purged - PURGE) < 0.1 and abs(machine.bin_fill - PURGE) < 0.1
              and machine.spilled == 0.,
              "%.2fmm were purged, %.2fmm are in the bin and %.2fmm"
              " somewhere else" % (purged, machine.bin_fill, machine.spilled))
        # (what a purge leaves, and what oozed out on the way there and
        # since)
        left = before + PURGE * machine_sim.BLOB_SHARE
        blob = self.blob()
        check(left - 0.001 < blob < left + 0.25,
              "a blob of %.3fmm after a purge of %.1fmm (%d passes over the"
              " brush), it was %.3fmm before"
              % (blob, PURGE, strokes, before))
        # More passes take off more of it, as long as it is soft
        api.gcode_ok("M104 S%.0f" % (SOFT_TEMP + 20.,))
        api.gcode_ok("G12 S0", 90.)
        api.gcode_ok("M400")
        purged, strokes = self.take_cleaner()
        check(purged == 0. and strokes >= 4, "%.2fmm, %d passes"
              % (purged, strokes))
        check(self.blob() < blob, "a blob of %.3fmm after the brush, it was"
              " %.3fmm" % (self.blob(), blob))
        api.gcode_ok("G12 S91", 60.)
        api.gcode_ok("G1 X120 Y100 F12000")
        self.check_clean()
    # A hot nozzle oozes, unless the filament is pulled back
    def test_ooze(self):
        api, machine = self.session.api, self.machine
        self.heat(PRINT_TEMP)
        api.gcode_ok("M400")
        start = self.blob()
        time.sleep(4.)
        oozed = self.blob() - start
        check(0.5 * 4. * machine_sim.OOZE_RATE < oozed
              < 2. * 4. * machine_sim.OOZE_RATE,
              "%.3fmm oozed out of a hot nozzle in 4s" % (oozed,))
        api.gcode_ok("G1 E-1 F1800")
        api.gcode_ok("M400")
        time.sleep(0.2)
        start = self.blob()
        time.sleep(3.)
        check(self.blob() == start, "%.3fmm oozed out with the filament"
              " pulled back" % (self.blob() - start,))
        api.gcode_ok("G1 E1 F1800")
        api.gcode_ok("M400")
        self.max_blob = max(self.max_blob, self.blob())
        self.check_clean()
    # Filament that is pushed out anywhere but in the bin, or on the
    # bed, is a mess
    def test_spill(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("G1 X120 Y100 Z20 F12000")
        api.gcode_ok("G1 E5 F300")
        api.gcode_ok("M400")
        violations = machine.take_violations()
        check(len(violations) == 1 and "not into the waste bin"
              in violations[0], "extruded in the air: %s" % (violations,))
        check(abs(machine.spilled - 5.) < 0.1, "%.2fmm were spilled"
              % (machine.spilled,))
        with machine.lock:
            self.filament().spill_reported = False
        self.max_blob = max(self.max_blob, self.blob())
        self.check_clean()
    # What has set on a nozzle is what the bed is probed with: Z homes
    # too high by it.  A nozzle that is cleaned for probing first -
    # purged hot, wiped where the filament is soft, cooled down - homes
    # where a clean one does.
    def test_dirty_probe(self):
        api, machine = self.session.api, self.machine
        blob = self.blob()
        check(blob > 0.1, "the nozzle is clean (%.3fmm)" % (blob,))
        self.cool(SOFT_TEMP - 10.)
        height = machine.blob_height()
        check(height > 0.05, "the blob is %.3fmm high" % (height,))
        self.home_all()
        error = self.nozzle_error() - self.home_height
        check(abs(error - height) < 0.03,
              "Z homed %.3fmm from where a clean nozzle homes it, with a"
              " blob of %.3fmm on the nozzle" % (error, height))
        self.probe_error = error
        # Cleaned for probing
        api.gcode_ok("G1 X120 Y100 Z20 F12000")
        self.take_cleaner()
        fill = machine.bin_fill
        targets = self.watch_targets("INDX_CLEAN_NOZZLE FOR_PROBING=1", 400.)
        check(targets and max(targets) == int(PRINT_TEMP),
              "targets while cleaning: %s" % (targets,))
        purged, strokes = self.take_cleaner()
        check(abs(machine.bin_fill - fill - PURGE) < 0.1 and strokes > 10,
              "%.2fmm more in the bin, %d passes over the brush"
              % (machine.bin_fill - fill, strokes))
        check(self.blob() < CLEAN_BLOB, "a blob of %.3fmm is left on the"
              " nozzle" % (self.blob(),))
        self.home_all()
        error = self.nozzle_error() - self.home_height
        check(abs(error) < 0.03, "Z homed %.3fmm from where a clean nozzle"
              " homes it, after the nozzle was cleaned" % (error,))
        # ... and stays there once the nozzle is cold
        self.cool(SOFT_TEMP - 10.)
        self.home_all()
        error = self.nozzle_error() - self.home_height
        check(abs(error) < 0.03, "Z homed %.3fmm from where a clean nozzle"
              " homes it, with a cleaned nozzle that is cold" % (error,))
        check(machine.spilled < 5.1, "%.2fmm were spilled" % (machine.spilled,))
        self.check_clean()
    # The pressure advance of a nozzle is measured in the waste bin: the
    # lag of the force behind the flow, with a few values of pressure
    # advance, is zero at the delay of the nozzle
    def test_pressure_advance(self):
        api, machine = self.session.api, self.machine
        def status():
            return api.query("indx_pressure_advance")
        def advance():
            return api.query("extruder")['pressure_advance']
        def bin_y():
            return self.nozzle()[1] - machine_sim.CLEANER_ORIGIN[1]
        calibrate = ("INDX_PA_CALIBRATE TEMP=%.0f FEEDRATE=%.0f"
                     " SLOW_FEEDRATE=%.0f" % (PRINT_TEMP, PA_FEEDRATE,
                                              PA_SLOW_FEEDRATE))
        api.gcode_ok("G1 X120 Y100 Z20 F12000")
        api.gcode_ok("SET_PRESSURE_ADVANCE ADVANCE=0.011")
        self.take_cleaner()
        spilled = machine.spilled
        # A force that has nothing to do with the flow: no result, and
        # no error either
        machine.set_nozzle_pressure(None)
        fill = machine.bin_fill
        out = self.run_output(calibrate, 400.)
        check("was not calibrated: force does not follow the flow" in out,
              "without a pressure the calibration said '%s'" % (out,))
        now = status()
        check(now['results'][0] is None and not now['running']
              and now['failures'][0] == "force does not follow the flow",
              "after a calibration without a force: %s" % (now,))
        check(abs(advance() - 0.011) < 1e-6,
              "the pressure advance is %.4f after a calibration that"
              " failed" % (advance(),))
        check(machine.bin_fill - fill > PURGE
              and self.nozzle()[0] < machine_sim.BIN_WALL_X,
              "%.1fmm went into the bin, and the nozzle is at %s"
              % (machine.bin_fill - fill, self.nozzle()))
        # (for the count of the waste bin: what the patterns extruded,
        # without the purge that follows them)
        pattern = status()['bin_extruded']
        check(1. < pattern < machine.bin_fill - fill,
              "the patterns extruded %.1fmm by the count, %.1fmm went into"
              " the bin with the purge" % (pattern, machine.bin_fill - fill))
        # A nozzle whose pressure follows the extruder late
        machine.set_nozzle_pressure(PRESSURE_TAU, PRESSURE_COUNTS)
        result = None
        for attempt in range(3):
            out = self.run_output(calibrate, 400.)
            now = status()
            result = now['results'][0]
            if result is not None:
                break
            print("     attempt %d: %s" % (attempt + 1, out.strip()))
        check(result is not None, "no calibration came out: %s" % (now,))
        last = now['last']
        print("     pressure advance %.4f for a delay of %.3f (%s)" % (
            result, PRESSURE_TAU, ", ".join(
                ["%.3f: %+.1f ms" % (s['pressure_advance'], s['lag'] * 1000.)
                 for s in last['steps']])))
        check(abs(result - PRESSURE_TAU) < PA_TOLERANCE,
              "the pressure advance came out as %.4f, the nozzle is %.3fs"
              " late" % (result, PRESSURE_TAU))
        check("Pressure advance T0: %.4f" % (result,) in out,
              "the calibration said '%s'" % (out,))
        check(len(last['steps']) == 4 and last['steps'][0]['lag'] > 0.02
              and last['steps'][0]['pressure_advance'] == 0.,
              "the steps of the calibration: %s" % (last['steps'],))
        check(abs(advance() - 0.011) < 1e-6,
              "the pressure advance is %.4f after a calibration"
              % (advance(),))
        # M573 R puts the result in the place of what the slicer set,
        # unless the calibration is turned off
        api.gcode_ok("M572 S0.02")
        api.gcode_ok("M573 R")
        check(abs(advance() - result) < 1e-6,
              "M573 R left a pressure advance of %.4f" % (advance(),))
        api.gcode_ok("M573 S0")
        api.gcode_ok("M572 S0.02")
        api.gcode_ok("M573 R")
        check(abs(advance() - 0.02) < 1e-6,
              "M573 R set %.4f with the calibration off" % (advance(),))
        api.gcode_ok("M574 S0 V35 T%.0f F%.0f" % (PRINT_TEMP, PA_FEEDRATE))
        check(not status()['requested'][0],
              "M574 asked for a calibration that is turned off")
        api.gcode_ok("M573 S1")
        out = self.run_output("M573")
        check("calibration on" in out and "T0: %.4f" % (result,) in out,
              "M573 said '%s'" % (out,))
        # A print asks for it (M574), and it is made when the tool is
        # in the cleaner with its blob shaken off, about to purge; the
        # nozzle is at the purge position again afterwards
        api.gcode_ok("M574 S0 V35 T%.0f F%.0f L%.0f"
                     % (PRINT_TEMP, PA_FEEDRATE, PA_SLOW_FEEDRATE))
        check(status()['requested'][0], "M574 asked for nothing")
        api.gcode_ok("G12 S90", 60.)
        fill = machine.bin_fill
        for attempt in range(3):
            out = self.run_output("G12 S30", 400.)
            now = status()
            if now['results'][0] is not None:
                break
            check("was not calibrated" in out, "G12 S30 said '%s'" % (out,))
            api.gcode_ok("M574 S0 V35 T%.0f F%.0f L%.0f"
                         % (PRINT_TEMP, PA_FEEDRATE, PA_SLOW_FEEDRATE))
        check(now['results'][0] is not None and not now['requested'][0]
              and abs(now['results'][0] - PRESSURE_TAU) < PA_TOLERANCE,
              "after a calibration in the cleaner: %s" % (now,))
        check(abs(bin_y() - 87.) < 0.2,
              "the nozzle is at Y%.2f of the cleaner after it" % (bin_y(),))
        check(machine.bin_fill - fill > 10.,
              "%.1fmm went into the bin" % (machine.bin_fill - fill,))
        # (and once is enough)
        fill = machine.bin_fill
        api.gcode_ok("G12 S30", 60.)
        api.gcode_ok("M400")
        check(machine.bin_fill - fill < 0.1,
              "a second G12 S30 extruded %.1fmm" % (machine.bin_fill - fill,))
        api.gcode_ok("G12 S20", 90.)
        api.gcode_ok("G12 S91", 60.)
        api.gcode_ok("M104 S0")
        api.gcode_ok("SET_PRESSURE_ADVANCE ADVANCE=0")
        machine.set_nozzle_pressure(None)
        check(machine.spilled - spilled < 0.1,
              "%.2fmm were spilled" % (machine.spilled - spilled,))
        api.gcode_ok("G1 X120 Y100 F12000")
        self.check_clean()
    def get_tests(self):
        return [self.test_startup, self.test_cold, self.test_purge,
                self.test_ooze, self.test_spill, self.test_dirty_probe,
                self.test_pressure_advance]
    def run(self):
        try:
            return run_bed_test.Tests.run(self)
        finally:
            print("a blob of up to %.3fmm of filament was on the nozzle;"
                  " with one that had set, Z homed %.3fmm off"
                  % (self.max_blob, self.probe_error))

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_filament_")
