#!/usr/bin/env python3
# The count of the waste bin (coreone/macros/wastebin.cfg): what the
# counters of klippy have at a look is added to the fill that is saved.
# The counters start at 0 with klippy, and so does the count of what was
# seen of them: a purge before the first look is a purge too (#228).
#
# The macros are the real ones, and run by the small stand-in for klippy
# of calibration_buttons_test.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import calibration_buttons_test as runner

CONFIG = runner.macros_test.os.path.join(runner.macros_test.MACRO_DIR,
                                         "wastebin.cfg")
WASTEBIN = "gcode_macro WASTEBIN"
PURGE = 8.6

check = runner.check

def make(fill=None):
    variables = {} if fill is None else {'wastebin_fill': fill}
    printer = runner.Printer(configs=(runner.CONFIG, CONFIG),
                             variables=variables)
    printer.status['indx_toolchanger']['stats'] = runner.Status(
        print_picks=0)
    printer.status['indx_nozzle_cleaner']['sequence_counts'] = (
        runner.Status(purge_clean=0))
    return printer

def counters(printer, picks=None, purges=None):
    if picks is not None:
        printer.status['indx_toolchanger'].stats['print_picks'] = picks
    if purges is not None:
        cleaner = printer.status['indx_nozzle_cleaner']
        cleaner.sequence_counts['purge_clean'] = purges

def look(printer):
    printer.ran = []
    printer.run("_WASTEBIN_LOOK")
    return printer.variables.get('wastebin_fill')

# A purge that was over before the first look
def test_first_look():
    printer = make()
    counters(printer, purges=1)
    fill = look(printer)
    check(fill is not None and abs(fill - PURGE) < 0.05,
          "a purge before the first look: %s" % (fill,))
    check(printer.status[WASTEBIN].last_purges == 1,
          "it is seen: %s" % (printer.status[WASTEBIN].last_purges,))
    counters(printer, purges=2)
    fill = look(printer)
    check(abs(fill - 2 * PURGE) < 0.05, "and the next one: %s" % (fill,))

# Nothing new: nothing is saved
def test_unchanged():
    printer = make(fill=100.0)
    counters(printer, purges=3)
    first = look(printer)
    check(abs(first - (100.0 + 3 * PURGE)) < 0.05,
          "three purges: %s" % (first,))
    look(printer)
    check(not [line for line in printer.ran
               if line.startswith("SAVE_VARIABLE")]
          and printer.variables['wastebin_fill'] == first,
          "a second look with nothing new: %s" % (printer.ran,))

# A start with nothing done: nothing is counted
def test_nothing():
    printer = make(fill=50.0)
    look(printer)
    check(printer.variables['wastebin_fill'] == 50.0
          and not [line for line in printer.ran
                   if line.startswith("SAVE_VARIABLE")],
          "nothing done: %s" % (printer.ran,))

# What an emptied bin set is not counted again (#125)
def test_emptied():
    printer = make(fill=500.0)
    counters(printer, picks=4, purges=2)
    printer.status['indx_nozzles'] = runner.Status(nozzles=[])
    printer.run("WASTEBIN EMPTIED=1")
    check(printer.variables['wastebin_fill'] == 0.0
          and printer.status[WASTEBIN].last_purges == 2
          and printer.status[WASTEBIN].last_picks == 4,
          "emptied: %s" % (printer.status[WASTEBIN],))
    look(printer)
    check(printer.variables['wastebin_fill'] == 0.0,
          "a look after it: %s" % (printer.variables,))
    counters(printer, purges=3)
    fill = look(printer)
    check(abs(fill - PURGE) < 0.05, "a purge after it: %s" % (fill,))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
