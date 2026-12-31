#!/usr/bin/env python3
# The questions of the self-test (coreone/macros/selftest.cfg): the real
# macros, run by the stand-in for klippy of calibration_buttons_test.py,
# with a self-test whose results are made up here
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re
import macros_test
import calibration_buttons_test as runner
import heater_selftest_test as heater_test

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
              and ("hasn't been confirmed to work" in text[-1])
              == (found == "NOT TESTED")
              and len(text) == (2 if found == "no problems found" else 3)
              and sorted(buttons) == ["Back", "Close"],
              "heaters %s/%s: %s" % (bed, nozzle, (title, text, buttons)))
        check_lines(printer, "the heaters' result")

# A heater test that is refused when it has begun - the real command, with a
# head that is locked out after a thermal fault - and what the question
# says of it a second later: not tested, and why.  Not "no problems found",
# and not what an earlier test found of the bed (#566)
def test_heaters_refused():
    for before in ({}, {'bed': "passed"}):
        obj, error = heater_test.refused_test(before=before)
        def refuse(printer):
            printer.status['indx_heater_selftest'] = runner.Status(
                obj.get_status(0.))
            raise runner.Refused(error)
        printer = make(tool=2)
        printer.on['INDX_HEATER_SELFTEST'] = refuse
        printer.status['indx_heater_selftest'] = heaters(**before)
        printer.run("_ST_RUN")
        press(printer, "Test the heaters")
        try:
            press(printer, "Bed and nozzle")
            check(False, "the heater test was not refused")
        except runner.Refused as e:
            check("has faults" in str(e), "refused with: %s" % (e,))
        check("UPDATE_DELAYED_GCODE ID=_ST_HEAT_SHOW DURATION=1"
              in printer.ran, "no timer for the result: %s" % (printer.ran,))
        printer.run(printer.macros["DELAYED _ST_HEAT_SHOW"])
        title, text, buttons = prompt(printer)
        check(title == "Heaters: NOT TESTED"
              and text[0] == "Bed: NOT TESTED. the test didn't start"
              and text[1] == "Nozzle: NOT TESTED. " + error
              and "hasn't been confirmed to work" in text[-1]
              and len(text) == 3 and sorted(buttons) == ["Back", "Close"],
              "a heater test that was refused (%s), with the bed %s before"
              " it, is shown as '%s': %s"
              % (error, before.get('bed', "untested"), title, text))
        check_lines(printer, "a refused heater test")

# Buttons that are pressed late, or at the wrong time
def test_refused():
    with open(CONFIGS[0]) as f:
        found = set(re.findall(
            r'action:prompt_(?:footer_)?button [^|\n]*\|([^|"]+)', f.read()))
    # (the number of a question that is up: 0 before the first one)
    buttons = sorted([re.sub(r'\{tool\}', "2", b.replace("{n}", "0")).strip()
                      for b in found])
    check(len(buttons) >= 7 and "_ST_RUN ASK=0" in buttons
          and not [b for b in buttons if "ASK=0" not in b], "buttons %s"
          % (buttons,))
    shows = ("_ST_CLOSE ASK=0", "_ST_RESULT ASK=0")
    for state in ("printing", "paused"):
        for command in buttons + ["SELFTEST_PRINTER"]:
            printer = make(tool=2, next="CALIBRATE_PRINTER",
                           print_state=state)
            error = None
            try:
                printer.run(command)
            except runner.Refused as e:
                error = str(e)
            # (closing a question uses up its number and forgets what it
            # was to lead on to, and does nothing else)
            effects = [line for line in printer.effects()
                       if not line.startswith((
                           "SET_GCODE_VARIABLE MACRO=SELFTEST_PRINTER",
                           "SAVE_VARIABLE VARIABLE=selftest_asked "))]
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

# A button that is refused: the question that is up stays, and nothing runs
def stays(printer, command, what, text):
    before = prompt(printer), dict(printer.variables), dict(printer.status[
        "gcode_macro SELFTEST_PRINTER"]), len(printer.ran)
    try:
        printer.run(command)
        check(False, "%s: %s ran %s" % (what, command,
                                        printer.ran[before[3]:]))
    except runner.Refused as e:
        check(text in str(e), "%s: %s: %s" % (what, command, e))
    check(before == (prompt(printer), dict(printer.variables),
                     dict(printer.status["gcode_macro SELFTEST_PRINTER"]),
                     len(printer.ran)),
          "%s: %s ran %s" % (what, command, printer.ran[before[3]:]))

def at_heaters(tool=1):
    printer = make(tool=tool, next="CALIBRATE_PRINTER")
    printer.run("_ST_RUN")
    press(printer, "Test the heaters")
    check(prompt(printer)[0] == "Test the heaters", "no question")
    return printer

# The nozzle that was confirmed is tested, and no other one (#332)
def test_nozzle_of_the_question():
    for tool in (2, -1, None):
        printer = at_heaters()
        title, text, buttons = prompt(printer)
        check("nozzle of tool 1" in " ".join(text), "text %s" % (text,))
        printer.status['indx_toolchanger'].tool = tool
        stays(printer, buttons["Bed and nozzle"], "tool %s now" % (tool,),
              "for the nozzle of tool 1")
        # The bed alone was a choice of its own
        printer.run(buttons["Bed only"])
        check(printer.ran[-1] == "INDX_HEATER_SELFTEST BED=1 NOZZLE=0",
              "bed only: %s" % (printer.ran,))
    printer = at_heaters()
    press(printer, "Bed and nozzle")
    check(printer.ran[-1] == "INDX_HEATER_SELFTEST BED=1 NOZZLE=1",
          "bed and nozzle: %s" % (printer.ran,))

# Buttons of a question that is not up any more: pressed twice, or on a
# screen that still shows it
def test_earlier_question():
    printer = make(tool=1, next="CALIBRATE_PRINTER")
    printer.run("SELFTEST_PRINTER")
    seen = dict(prompt(printer)[2])
    printer.status["gcode_macro SELFTEST_PRINTER"].next = "CALIBRATE_PRINTER"
    for label in ("Start", "Test the heaters", "Back", "Run again",
                  "Test the heaters", "Bed and nozzle"):
        old = dict(prompt(printer)[2])
        printer.run(old[label])
        seen.update(old)
        for name, command in seen.items():
            stays(printer, command, "%s after %s" % (name, label),
                  "an earlier prompt")
    # ... also the same question with the same tool, asked anew
    printer.run(printer.macros["DELAYED _ST_HEAT_SHOW"])
    press(printer, "Back")
    press(printer, "Test the heaters")
    stays(printer, seen["Bed and nozzle"], "the question of before",
          "an earlier prompt")
    stays(printer, seen["Bed only"], "the question of before",
          "an earlier prompt")
    # The one that is up is answered, also without its number
    printer.run("_ST_HEAT_RUN NOZZLE=1")
    check(printer.ran[-1] == "INDX_HEATER_SELFTEST BED=1 NOZZLE=1",
          "typed: %s" % (printer.ran,))

# Something else waits for somebody with a hand at a tool or at the head:
# its question stays, and nothing heats (#332)
def test_hands_on():
    printer = at_heaters()
    printer.status['indx_toolchanger']['hands_on'] = (
        "a cold pull is waiting for an answer. Answer its prompt, or run"
        " _COLD_PULL_ABORT to end it")
    for label, command in prompt(printer)[2].items():
        stays(printer, command, label, "_COLD_PULL_ABORT")
    for command in ("SELFTEST_PRINTER", "_ST_RUN", "_ST_HEAT_ASK",
                    "_ST_HEAT_RUN NOZZLE=0", "_ST_HEAT_RUN NOZZLE=1"):
        stays(printer, command, "typed", "_COLD_PULL_ABORT")
    # The question is still there after it
    printer.status['indx_toolchanger']['hands_on'] = None
    press(printer, "Bed and nozzle")
    check(printer.ran[-1] == "INDX_HEATER_SELFTEST BED=1 NOZZLE=1",
          "after it: %s" % (printer.ran,))
    # The result of a test that has just ended does not take the
    # place of a question that came meanwhile
    printer.status['indx_toolchanger']['hands_on'] = (
        "a cold pull is waiting for an answer. Answer its prompt")
    printer.ran = []
    printer.run(printer.macros["DELAYED _ST_HEAT_SHOW"])
    check(not [line for line in printer.ran if "prompt" in line]
          and "Heaters: " in " ".join(printer.ran), "the result: %s"
          % (printer.ran,))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
