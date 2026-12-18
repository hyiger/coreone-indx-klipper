#!/usr/bin/env python3
# The questions of the self-test (coreone/macros/selftest.cfg): the real
# macros, run by the stand-in for klippy of calibration_buttons_test.py,
# with a self-test whose results are made up here
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re
import macros_test
import calibration_buttons_test as runner

CONFIGS = (os.path.join(macros_test.MACRO_DIR, "selftest.cfg"),
           os.path.join(macros_test.MACRO_DIR, "calibration.cfg"))
CHECKS = ["boards", "temperatures", "load_cell", "filament_sensors", "fans"]

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def selftest(failed=(), running=False):
    return runner.Status(
        running=running, checks=CHECKS, failed=list(failed),
        results={name: "failed" if name in failed else "passed"
                 for name in CHECKS},
        messages={name: ("the %s is wrong" if name in failed
                         else "the %s (1 to 2)") % (name.replace("_", " "),)
                  for name in CHECKS})

def heaters(bed="untested", nozzle="untested", running=False):
    return runner.Status(running=running, bed=bed, nozzle=nozzle,
                         bed_message="ended at 62C; fine" if bed != "untested"
                         else "", nozzle_message="", nozzle_target=280.)

def make(tool=-1, heater_section=True, next="", found=selftest(), **state):
    def run_test(printer):
        printer.status['indx_selftest'] = found
    printer = runner.Printer(configs=CONFIGS, on={'INDX_SELFTEST': run_test},
                             **state)
    printer.status['indx_selftest'] = selftest()
    printer.status['indx_selftest'].results = {
        name: "untested" for name in CHECKS}
    printer.status['indx_toolchanger'].tool = tool
    if heater_section:
        printer.status['indx_heater_selftest'] = heaters()
    printer.status["gcode_macro SELFTEST_PRINTER"].next = next
    return printer

# The question that is up: its title, texts and buttons {label: command}
def prompt(printer):
    title, text, buttons, shown = None, [], {}, False
    for line in printer.ran:
        m = re.match(r'RESPOND TYPE=command MSG="action:prompt_(\w+) ?(.*)"$',
                     line)
        if not m:
            continue
        kind, rest = m.groups()
        if kind == "begin":
            title, text, buttons, shown = rest, [], {}, False
        elif kind == "text":
            text.append(rest)
        elif kind in ("button", "footer_button"):
            buttons[rest.split("|")[0]] = rest.split("|")[1]
        elif kind == "show":
            shown = True
        elif kind == "end":
            title, text, buttons, shown = None, [], {}, False
    return (title, text, buttons) if shown else (None, [], {})

def press(printer, label):
    command = prompt(printer)[2][label]
    printer.ran = []
    printer.run(command)

# Every line is one that klippy takes as it is meant: a semicolon ends a
# command, and a text is between two quotes
def check_lines(printer, what):
    for line in printer.ran:
        check(';' not in line and line.count('"') in (0, 2),
              "%s sends '%s'" % (what, line))

def test_run():
    printer = make()
    printer.run("SELFTEST_PRINTER")
    title, text, buttons = prompt(printer)
    check(title == "Self-test" and sorted(buttons) == ["Close", "Start"]
          and "Nothing will move or heat up" in " ".join(text),
          "the first question: %s" % ((title, text, buttons),))
    check_lines(printer, "SELFTEST_PRINTER")
    press(printer, "Start")
    check("INDX_SELFTEST" in printer.ran, "ran %s" % (printer.ran,))
    title, text, buttons = prompt(printer)
    # (what each check found is in the console: the printer's own screen
    # has no room for five of those lines)
    check(title == "Self-test: no problems found"
          and text == ["All good: boards, temperatures, load cell, filament"
                       " sensors, fans.",
                       "The console shows what each check found."]
          and sorted(buttons) == ["Close", "Run again", "Test the heaters"],
          "the result: %s" % ((title, text, buttons),))
    check_lines(printer, "the result")
    press(printer, "Run again")
    check("INDX_SELFTEST" in printer.ran and prompt(printer)[0]
          == "Self-test: no problems found", "again: %s" % (printer.ran,))
    press(printer, "Close")
    check(prompt(printer)[0] is None, "closed")

def test_failed():
    printer = make(found=selftest(failed=("load_cell", "fans")),
                   next="CALIBRATE_PRINTER")
    printer.run("_ST_RUN")
    title, text, buttons = prompt(printer)
    check(title == "Self-test: 2 of 5 failed"
          and text[0] == "FAILED: load cell, fans."
          and text[1] == "Good: boards, temperatures, filament sensors."
          and "before you print" in text[-1] and "Continue" not in buttons
          and "Run again" in buttons, "failures: %s" % ((title, text, buttons),))
    check_lines(printer, "failures")
    # One check that failed is shown with what was wrong
    printer = make(found=selftest(failed=("fans",)))
    printer.run("_ST_RUN")
    title, text, buttons = prompt(printer)
    check(title == "Self-test: 1 of 5 failed"
          and text[0] == "Fans: FAILED. the fans is wrong"
          and text[1] == "Good: boards, temperatures, load cell, filament"
                         " sensors."
          and "before you print" in text[-1] and len(text) == 3,
          "one failure: %s" % ((title, text),))

def test_next():
    printer = make(next="CALIBRATE_PRINTER")
    printer.run("_ST_RUN")
    title, text, buttons = prompt(printer)
    check("Continue" in buttons, "buttons %s" % (buttons,))
    press(printer, "Continue")
    title, text, buttons = prompt(printer)
    check(title == "Calibrate the printer" and "Start" in buttons,
          "after the self-test: %s" % ((title, buttons),))
    # A printer without the heater test has no button for it
    printer = make(heater_section=False)
    printer.run("_ST_RUN")
    check(sorted(prompt(printer)[2]) == ["Close", "Run again"],
          "buttons %s" % (prompt(printer)[2],))

def test_heaters():
    for tool, nozzle in ((-1, False), (None, False), (2, True)):
        printer = make(tool=tool)
        printer.run("_ST_RUN")
        press(printer, "Test the heaters")
        title, text, buttons = prompt(printer)
        check(title == "Test the heaters" and "Bed only" in buttons
              and ("Bed and nozzle" in buttons) == nozzle
              and "Back" in buttons, "tool %s: %s" % (tool, (text, buttons)))
        check_lines(printer, "the heater question")
        # A button for the nozzle that is old: no tool, no nozzle test
        for asked in (0, 1):
            p2 = make(tool=tool)
            p2.run("_ST_HEAT_RUN NOZZLE=%d" % (asked,))
            check(p2.ran[-1] == "INDX_HEATER_SELFTEST BED=1 NOZZLE=%d"
                  % (1 if asked and nozzle else 0,)
                  and "UPDATE_DELAYED_GCODE ID=_ST_HEAT_SHOW DURATION=1"
                  in p2.ran, "tool %s, asked %d: %s" % (tool, asked, p2.ran))
        press(printer, "Back")
        check(prompt(printer)[0] == "Self-test: no problems found", "back")
    # What the test found, shown by the delayed g-code
    # (skipped: asked for and not done, as with a fan of the heat break
    # that does not turn - nothing that a screen may call good)
    for bed, nozzle, found in (("passed", "passed", "no problems found"),
                               ("passed", "untested", "no problems found"),
                               ("passed", "skipped", "NOT TESTED"),
                               ("skipped", "passed", "NOT TESTED"),
                               ("failed", "skipped", "FAILED"),
                               ("failed", "passed", "FAILED"),
                               ("passed", "failed", "FAILED")):
        printer = make(tool=2)
        printer.status['indx_heater_selftest'] = heaters(bed, nozzle)
        printer.run(printer.macros["DELAYED _ST_HEAT_SHOW"])
        title, text, buttons = prompt(printer)
        bed_word = {"failed": "FAILED", "skipped": "NOT TESTED"}.get(
            bed, "good")
        check(title == "Heaters: %s" % (found,)
              and text[0].startswith("Bed: %s. ended at 62C, fine"
                                     % (bed_word,))
              and ("Do not print" in text[-1]) == (found == "FAILED")
              and ("not been confirmed as working" in text[-1])
              == (found == "NOT TESTED")
              and len(text) == (2 if found == "no problems found" else 3)
              and sorted(buttons) == ["Back", "Close"],
              "heaters %s/%s: %s" % (bed, nozzle, (title, text, buttons)))
        check_lines(printer, "the heaters' result")

# Buttons that are pressed late, or at the wrong time
def test_refused():
    with open(CONFIGS[0]) as f:
        found = set(re.findall(
            r'action:prompt_(?:footer_)?button [^|\n]*\|([^|"]+)', f.read()))
    buttons = sorted([re.sub(r'\{[^}]*\}', "", b).strip() for b in found])
    check(len(buttons) >= 7 and "_ST_RUN" in buttons, "buttons %s"
          % (buttons,))
    shows = ("_ST_CLOSE", "_ST_RESULT")
    for state in ("printing", "paused"):
        for command in buttons + ["SELFTEST_PRINTER"]:
            printer = make(tool=2, next="CALIBRATE_PRINTER",
                           print_state=state)
            error = None
            try:
                printer.run(command)
            except runner.Refused as e:
                error = str(e)
            # (closing a question forgets what it was to lead on to, and
            # does nothing else)
            effects = [line for line in printer.effects()
                       if not line.startswith(
                           "SET_GCODE_VARIABLE MACRO=SELFTEST_PRINTER")]
            check(not effects and (
                command in shows or (error and "print" in error
                                     and not printer.ran)),
                "%s while %s: %s, %s" % (command, state, error, printer.ran))
    # ... while a test runs, or the calibration works
    for what, change in (
            ("the self-test", lambda p: p.status.update(
                indx_selftest=selftest(running=True))),
            ("the heater test", lambda p: p.status.update(
                indx_heater_selftest=heaters(running=True))),
            ("a dock that is measured", lambda p: setattr(
                p.status['indx_toolchanger'], 'calibrating', 3)),
            ("a step of the calibration", lambda p: setattr(
                p.status["gcode_macro CALIBRATE_PRINTER"], 'running', True))):
        for command in ("SELFTEST_PRINTER", "_ST_RUN", "_ST_HEAT_RUN NOZZLE=1"):
            printer = make(tool=2)
            change(printer)
            try:
                printer.run(command)
                check(False, "%s during %s: %s" % (command, what, printer.ran))
            except runner.Refused as e:
                check(not printer.ran, "%s during %s ran %s"
                      % (command, what, printer.ran))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
