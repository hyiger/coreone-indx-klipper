#!/usr/bin/env python3
# The first start of a printer (coreone/macros/setup.cfg): when the setup
# is offered by itself, and where its buttons lead.  The real macros, run
# by the stand-in for klippy of calibration_buttons_test.py.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os
import macros_test
import calibration_buttons_test as runner
import selftest_macros_test as selftest

CONFIGS = tuple(os.path.join(macros_test.MACRO_DIR, name) for name in (
    "setup.cfg", "selftest.cfg", "calibration.cfg"))
NO_DOCKS = [None] * 8

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def make(docks=NO_DOCKS, found=selftest.selftest(), **state):
    def run_test(printer):
        printer.status['indx_selftest'] = found
    printer = runner.Printer(configs=CONFIGS, on={'INDX_SELFTEST': run_test},
                             **state)
    printer.status['indx_selftest'] = selftest.selftest()
    printer.status['indx_heater_selftest'] = selftest.heaters()
    printer.status['indx_toolchanger']['docks'] = list(docks)
    return printer

def offer(printer):
    printer.ran = []
    printer.run(printer.macros["DELAYED _SETUP_FIRST_START"])
    return selftest.prompt(printer)[0]

def test_offer():
    # A printer that nobody has calibrated
    printer = make()
    check(offer(printer) == "Set up this printer", "a new printer: %s"
          % (printer.ran,))
    title, text, buttons = selftest.prompt(printer)
    check(sorted(buttons) == ["Calibration only", "Do not ask again",
                              "Not now", "Start"]
          and "not calibrated yet" in " ".join(text),
          "the offer: %s" % ((text, buttons),))
    selftest.check_lines(printer, "the offer")
    # ... and when it is not offered
    for what, change in (
            ("a dock is calibrated", lambda p: p.status[
                'indx_toolchanger'].update(docks=[(2., -29.)] + [None] * 7)),
            ("a calibration was begun", lambda p: p.variables.update(
                calibrate_next="docks")),
            ("a calibration goes on after a restart",
             lambda p: p.variables.update(calibrate_resume="next")),
            ("the screws of the docks are tight", lambda p: p.variables.update(
                calibrate_screws=1)),
            ("the head stands in a dock", lambda p: p.variables.update(
                calibrate_aside=1)),
            ("it was told not to", lambda p: p.variables.update(
                setup_asked=1)),
            ("a question of the calibration is up", lambda p: p.status[
                runner.CAL].update(step="home")),
            ("a dock is measured", lambda p: p.status[
                'indx_toolchanger'].update(calibrating=0)),
            ("a print runs", lambda p: p.status['print_stats'].update(
                state="printing")),
            ("a print is paused", lambda p: p.status['print_stats'].update(
                state="paused")),
            ("the self-test runs", lambda p: p.status.update(
                indx_selftest=selftest.selftest(running=True))),
            # (their question would be gone, and they would still wait)
            ("a cold pull waits", lambda p: p.status.update({
                "gcode_macro COLD_PULL": runner.Status(step="pick")})),
            ("a load waits", lambda p: p.status.update({
                "gcode_macro LOAD_FILAMENT": runner.Status(
                    waiting=True, check=False)})),
            ("a filament change waits", lambda p: p.status.update({
                "gcode_macro CHANGE_FILAMENT": runner.Status(waiting=True)})),
            ("several loads wait", lambda p: p.status.update({
                "gcode_macro _FILAMENT_QUEUE": runner.Status(
                    waiting=False, loads=[2, 3])}))):
        printer = make()
        change(printer)
        check(offer(printer) is None and not printer.ran,
              "offered although %s: %s" % (what, printer.ran))
    # A calibration that is over leaves "none" behind
    printer = make(variables={'calibrate_next': "none"})
    check(offer(printer) == "Set up this printer", "after 'none'")

def test_buttons():
    printer = make()
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Not now")
    check(selftest.prompt(printer)[0] is None and not printer.variables,
          "Not now: %s, %s" % (printer.ran, printer.variables))
    check(offer(printer) == "Set up this printer", "asked again later")
    selftest.press(printer, "Do not ask again")
    check(printer.variables == {'setup_asked': 1}
          and selftest.prompt(printer)[0] is None, "never: %s"
          % (printer.variables,))
    check(offer(printer) is None, "offered after 'Do not ask again'")
    # It is still there for who asks
    printer.ran = []
    printer.run("SETUP_PRINTER")
    check(selftest.prompt(printer)[0] == "Set up this printer", "by hand")
    selftest.press(printer, "Calibration only")
    title, text, buttons = selftest.prompt(printer)
    check(title == "Calibrate the printer" and "Start" in buttons,
          "the calibration alone: %s" % ((title, buttons),))

def test_flow():
    printer = make()
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    check("INDX_SELFTEST" in printer.ran, "ran %s" % (printer.ran,))
    title, text, buttons = selftest.prompt(printer)
    check(title == "Self-test: nothing found" and "Go on" in buttons,
          "after the self-test: %s" % ((title, buttons),))
    selftest.press(printer, "Go on")
    title, text, buttons = selftest.prompt(printer)
    check(title == "Calibrate the printer"
          and printer.status["gcode_macro SELFTEST_PRINTER"].next == "",
          "on to the calibration: %s" % ((title, buttons),))
    # A self-test by itself has no "Go on" after that
    printer.ran = []
    printer.run("_ST_RUN")
    check("Go on" not in selftest.prompt(printer)[2], "a later self-test")
    # A self-test that found something does not lead on
    printer = make(found=selftest.selftest(failed=("fans",)))
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    title, text, buttons = selftest.prompt(printer)
    check(title == "Self-test: 1 of 5 failed" and "Go on" not in buttons
          and "Again" in buttons, "a failure: %s" % ((title, buttons),))
    # Who closes the self-test has left the setup: a self-test later on
    # does not lead on to the calibration
    for leave in ("Close", "heaters"):
        printer = make()
        printer.run("SETUP_PRINTER")
        selftest.press(printer, "Start")
        check(printer.status["gcode_macro SELFTEST_PRINTER"].next
              == "_SETUP_CALIBRATE", "in the setup")
        if leave == "heaters":
            # (to the heaters and back: still in it)
            selftest.press(printer, "Test the heaters")
            selftest.press(printer, "Back")
            check("Go on" in selftest.prompt(printer)[2], "back from the"
                  " heaters: %s" % (selftest.prompt(printer)[2],))
            selftest.press(printer, "Again")
            check("Go on" in selftest.prompt(printer)[2], "after 'Again'")
        selftest.press(printer, "Close")
        check(printer.status["gcode_macro SELFTEST_PRINTER"].next == "",
              "closed: next is '%s'" % (printer.status[
                  "gcode_macro SELFTEST_PRINTER"].next,))
        printer.ran = []
        printer.run("SELFTEST_PRINTER")
        selftest.press(printer, "Start")
        check("Go on" not in selftest.prompt(printer)[2],
              "a self-test after a setup that was closed")
    # ... nor one that is asked for by its name while the setup's is up
    printer = make()
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    printer.ran = []
    printer.run("SELFTEST_PRINTER")
    selftest.press(printer, "Start")
    check("Go on" not in selftest.prompt(printer)[2], "a self-test by name")
    # A printer that is calibrated: once more, by hand
    printer = make(docks=[(2., -29.)] * 8)
    printer.run("SETUP_PRINTER")
    title, text, buttons = selftest.prompt(printer)
    check("once more" in " ".join(text) and "Do not ask again" not in buttons,
          "a calibrated printer: %s" % ((text, buttons),))

def test_refused():
    for state in ("printing", "paused"):
        for command in ("SETUP_PRINTER", "_SETUP_START", "_SETUP_CALIBRATE"):
            printer = make(print_state=state)
            try:
                printer.run(command)
                check(False, "%s while %s" % (command, state))
            except runner.Refused as e:
                check("print" in str(e) and not printer.ran, str(e))
    printer = make(step="docks")
    try:
        printer.run("SETUP_PRINTER")
        check(False, "with a question of the calibration up")
    except runner.Refused as e:
        check("CALIBRATE_PRINTER shows it" in str(e), str(e))
    printer = make()
    printer.status["gcode_macro COLD_PULL"] = runner.Status(step="pull")
    try:
        printer.run("SETUP_PRINTER")
        check(False, "with a cold pull that waits")
    except runner.Refused as e:
        check("waits for an answer" in str(e) and not printer.ran, str(e))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
