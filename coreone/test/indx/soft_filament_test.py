#!/usr/bin/env python3
# A soft filament (TPU) in the macros that load, unload and change it
# (coreone/macros/filament.cfg): it is pulled out of the nozzle slowly in
# one go, with no ram, and fed at half the speed of another one, as in
# Prusa's firmware (standard_ramming_sequence_indx.cpp,
# standard_feedrates_indx.cpp).  And every other filament moves as before.
#
# The macros are the real ones, run by the stand-ins for klippy of
# maintenance_buttons_test.py and print_change_test.py; which filament is
# soft is what klippy/extras/filaments.py says.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import calibration_buttons_test as runner
import maintenance_buttons_test as maintenance
import print_change_test as change
from extras import filaments

check = runner.check
# Out of the nozzle: (mm, mm/s), of Prusa's firmware: the purge of an
# unload, the ram, and what is left of the 55 mm
PURGE = 2.
RAM = [(8, 25), (8, 20), (-20, 35), (-3, 1), (3, 2), (19, 30), (2, 10),
       (-20, 35), (-3, 2), (3, 2), (-6, 2), (-8, 6)]
OUT = {False: [(PURGE, 3)] + RAM + [(-21, 15)],
       True: [(PURGE, 1.5), (-50, 10), (-5, 7.5)]}
UNLOAD_LENGTH = 55.

# The moves of the extruder alone in what ran: (mm, mm/s)
def feeds(ran):
    res = []
    for line in ran:
        words = line.split()
        if words[0] == "G1" and words[1].startswith("E"):
            check(len(words) == 3 and words[2].startswith("F"), line)
            res.append((float(words[1][1:]), float(words[2][1:]) / 60.))
        elif words[0] == "FORCE_MOVE":
            params = dict([w.split("=") for w in words[1:]])
            check(params['STEPPER'] == "extruder", line)
            res.append((float(params['DISTANCE']),
                        float(params['VELOCITY'])))
    return res

# How far the tip of the filament is out of the nozzle at most, and at
# the end
def tip(moves):
    pos = most = 0.
    for dist, speed in moves:
        pos += dist
        most = max(most, pos)
    return most, pos

def status(name):
    # (the real parameters of a material, by the name that a user gives)
    fil = object.__new__(filaments.Filaments)
    fil.overrides, fil.old_names = {}, {}
    return bool(fil.params(name)['is_flexible'])

def test_which_is_soft():
    for name, soft in (("TPU", True), ("FLEX", True), ("TPE", True),
                       ("TPU-95A", True), ("FLEX-85A", True),
                       ("PLA", False), ("PETG", False), ("ASA", False),
                       ("PC", False), (filaments.NONE, False)):
        check(status(name) == soft, "%s is soft: %s" % (name, status(name)))

def make(soft, back=None, auto=False):
    printer = maintenance.make(tool=1)
    printer.status['filaments']['is_flexible'] = soft
    printer.status['indx_auto_retract'] = runner.Status(
        retracted=[back] * 8, auto=[auto] * 8)
    printer.status["gcode_macro WASTEBIN"] = runner.Status(purged=100.)
    return printer

def in_bin(printer):
    return printer.status["gcode_macro WASTEBIN"].purged - 100.

def test_unload():
    for soft in (False, True):
        # Nothing known of a retraction; one that the printer made by
        # itself, which it takes back by itself; one of a print
        for back, auto, first in ((None, False, []), (0., False, []),
                                  (8., True, []),
                                  (2.5, False, [(2.5, 7.5 if soft else 15)])):
            printer = make(soft, back, auto)
            printer.run("UNLOAD_FILAMENT TOOL=1")
            moves = feeds(printer.ran)
            what = "unload, soft %s, %s back (auto %s)" % (soft, back, auto)
            check(moves == first + OUT[soft], "%s: %s" % (what, moves))
            most, end = tip(OUT[soft])
            check(end - most == -UNLOAD_LENGTH and in_bin(printer) == most,
                  "%s: the tip at %s, %s in the bin" % (what, end,
                                                        in_bin(printer)))
            check("SET_INDX_RETRACTED TOOL=1 UNKNOWN=1" in printer.ran
                  and "CLEAR_FILAMENT TOOL=1" in printer.ran, what)

def test_load():
    for soft in (False, True):
        half = .5 if soft else 1.
        printer = make(soft)
        # (an empty tool: one that has filament already is fed slowly all
        # of the way, by the cleaner - test_load_meets_filament of
        # maintenance_buttons_test.py)
        printer.status['filaments'].loaded[1] = "---"
        printer.run("LOAD_FILAMENT TOOL=1 FILAMENT=PLA")
        check(not feeds(printer.ran), "it fed before Continue")
        printer.ran = []
        printer.run("_LOAD_FILAMENT_RUN")
        moves = feeds(printer.ran)
        check(moves == [(15., 10. * half), (25., 15. * half)]
              and "G12 S20" in printer.ran,
              "load, soft %s: %s" % (soft, printer.ran))

def test_print():
    for soft in (False, True):
        half = .5 if soft else 1.
        machine = change.Machine("printing")
        printer = change.Printer(machine)
        printer.status['filaments']['is_flexible'] = soft
        printer.run("M600")
        moves = feeds(printer.ran)
        # (the 1 mm of the pause first)
        check(moves == [(1., 15. * half)] + OUT[soft],
              "M600, soft %s: %s" % (soft, moves))
        load = printer.buttons()["_PRINT_CHANGE_LOAD"]
        printer.ran = []
        printer.run(load)
        moves = feeds(printer.ran)
        check(moves == [(15., 10. * half), (25., 15. * half)],
              "the load of M600, soft %s: %s" % (soft, moves))
        resume = printer.buttons()["_PRINT_CHANGE_RESUME"]
        # (a purge ends with nothing pulled back)
        printer.status['indx_auto_retract']['retracted'] = [0.] * 8
        printer.ran = []
        printer.run(resume)
        moves = feeds(printer.ran)
        check(moves == [(-1., 35. * half)],
              "Resume print of M600, soft %s: %s" % (soft, moves))

if __name__ == '__main__':
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("soft filament: all checks passed")
