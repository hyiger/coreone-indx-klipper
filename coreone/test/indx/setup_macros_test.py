#!/usr/bin/env python3
# The first start of a printer (coreone/macros/setup.cfg): when the setup
# is offered by itself, and where its buttons lead.  The real macros, run
# by the stand-in for klippy of calibration_buttons_test.py.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re
import macros_test
import calibration_buttons_test as runner
import selftest_macros_test as selftest

CONFIGS = tuple(os.path.join(macros_test.MACRO_DIR, name) for name in (
    "setup.cfg", "selftest.cfg", "calibration.cfg"))
NO_DOCKS = [None] * 8

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# What [indx_setup] says: before it has looked, and what it then finds
def parts(sensor="unknown", filter_fan="unknown", firmware="missing",
          tool_offset_sensor="off", filtration="off", restart=False,
          message="", files=()):
    return runner.Status(
        running=False, detected=sensor != "unknown", sensor=sensor,
        sensor_firmware=firmware, filter_fan=filter_fan, filter_fan_rpm=0,
        parts=runner.Status(tool_offset_sensor=tool_offset_sensor,
                            filtration=filtration, gpio_board="off"),
        restart_needed=restart, prusa_files=list(files), message=message)

# has: what INDX_SETUP_DETECT finds.  bbf: what INDX_SETUP_SENSOR_FIRMWARE
# does with the uploaded file ("right", "wrong" or none there)
def make(docks=NO_DOCKS, found=selftest.selftest(), has=None, bbf=None,
         setup=True, **state):
    has = parts("absent", "not found") if has is None else has
    def run_test(printer):
        printer.status['indx_selftest'] = found
    def detect(printer):
        now = runner.Status(has)
        now['parts'] = printer.status['indx_setup'].parts
        now['restart_needed'] = printer.status['indx_setup'].restart_needed
        now['sensor_firmware'] = printer.status['indx_setup'].sensor_firmware
        printer.status['indx_setup'] = now
    def part(printer):
        m = re.match(r"INDX_SETUP_PART PART=(\w+) ENABLE=1$", printer.ran[-1])
        check(m, "how the part is switched: %s" % (printer.ran[-1],))
        if printer.status['configfile'].save_config_pending:
            printer._refuse("A calibration hasn't been saved yet")
        printer.status['indx_setup'].parts[m.group(1)] = "on"
        printer.status['indx_setup']['restart_needed'] = True
    def firmware(printer):
        now = printer.status['indx_setup']
        if bbf == "right":
            now['sensor_firmware'] = "there"
        now['prusa_files'] = ["firmware.bbf"] if bbf else []
        now['message'] = {
            "right": "Setup: the firmware file is taken out of firmware.bbf",
            "wrong": 'Setup: no firmware file; "firmware.bbf" is a'
                     ' different version from the one the printer last ran',
            None: "Setup: there's no .bbf file of Prusa's firmware here"}[bbf]
    printer = runner.Printer(configs=CONFIGS, on={
        'INDX_SELFTEST': run_test, 'INDX_SETUP_DETECT': detect,
        'INDX_SETUP_PART': part, 'INDX_SETUP_SENSOR_FIRMWARE': firmware},
                             **state)
    if setup:
        printer.status['indx_setup'] = parts()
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
    check(sorted(buttons) == ["Calibration only", "Don't ask again",
                              "Not now", "Start"]
          and "not been calibrated yet" in " ".join(text),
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
            ("dock screws are still tight", lambda p: p.variables.update(
                calibrate_screws=1)),
            ("the head stands in a dock", lambda p: p.status[
                'indx_toolchanger'].update(head_in_dock=2)),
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
            ("a host prints", lambda p: p.status['indx_toolchanger'].update(
                print_active=True)),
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

# What the setup keeps, without the number of the question that is up
def saved(printer):
    return {name: value for name, value in printer.variables.items()
            if name != 'selftest_asked'}

def test_buttons():
    printer = make()
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Not now")
    check(selftest.prompt(printer)[0] is None and not saved(printer),
          "Not now: %s, %s" % (printer.ran, saved(printer)))
    check(offer(printer) == "Set up this printer", "asked again later")
    selftest.press(printer, "Don't ask again")
    check(saved(printer) == {'setup_asked': 1}
          and selftest.prompt(printer)[0] is None, "never: %s"
          % (saved(printer),))
    check(offer(printer) is None, "offered after 'Don't ask again'")
    # It is still there for who asks
    printer.ran = []
    printer.run("SETUP_PRINTER")
    check(selftest.prompt(printer)[0] == "Set up this printer", "by hand")
    selftest.press(printer, "Calibration only")
    title, text, buttons = selftest.prompt(printer)
    check(title == "Calibrate the printer" and "Start" in buttons,
          "the calibration alone: %s" % ((title, buttons),))

# The buttons of the setup before its restart, on a screen that slept through
# it: Klipper has started anew, and the question is another one (#331)
def test_buttons_after_restart():
    seen = {}
    printer = make(has=parts("ready", "found"))
    for label in ("Start", "Continue", "Enable filter", "Restart"):
        if label == "Start":
            printer.run("SETUP_PRINTER")
        old = selftest.prompt(printer)[2]
        seen.update({command: name for name, command in old.items()})
        selftest.press(printer, label)
    check(printer.ran[-1] == "RESTART", "ran %s" % (printer.ran,))
    printer = make(variables=printer.variables, has=parts("ready", "on"))
    check(offer(printer) == "Set up this printer"
          and "Calibrate" in selftest.prompt(printer)[2], "not resumed")
    check(len(seen) >= 12, "buttons %s" % (seen,))
    for command, name in seen.items():
        selftest.stays(printer, command, "%s of before the restart" % (name,),
                       "an earlier prompt")
    selftest.press(printer, "Calibrate")
    check(selftest.prompt(printer)[0] == "Calibrate the printer",
          "on to the calibration")

def at_parts(**kwargs):
    printer = make(**kwargs)
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    selftest.press(printer, "Continue")
    return printer

# The parts that not every printer has: found, switched on, and on to
# the calibration after the restart that takes them into use
def test_parts():
    # The fan of the filter is there, the sensor with its firmware file
    printer = at_parts(has=parts("ready", "found"))
    printer.status['indx_setup']['sensor_firmware'] = "there"
    printer.run("_SETUP_PARTS_SHOW")
    title, text, buttons = selftest.prompt(printer)
    check(sorted(buttons) == ["Close", "Continue", "Enable filter", "Enable sensor"]
          and "found" in text[0] and "found and spinning" in text[1],
          "both found: %s" % ((text, buttons),))
    selftest.press(printer, "Enable filter")
    title, text, buttons = selftest.prompt(printer)
    check("INDX_SETUP_PART PART=filtration ENABLE=1" in printer.ran
          and sorted(buttons) == ["Close", "Enable sensor", "Restart"]
          and "enabled" in text[1] and "will restart" in text[-1],
          "the filter is on: %s" % ((text, buttons),))
    selftest.press(printer, "Enable sensor")
    title, text, buttons = selftest.prompt(printer)
    check(sorted(buttons) == ["Close", "Restart"]
          and "enabled" in text[0], "both on: %s" % ((text, buttons),))
    selftest.check_lines(printer, "the parts, switched on")
    selftest.press(printer, "Restart")
    check(printer.ran[-1] == "RESTART"
          and saved(printer) == {'setup_resume': "calibrate"}
          and selftest.prompt(printer)[0] is None, "the restart: %s, %s"
          % (printer.ran, saved(printer)))
    # ... after which the setup goes on, once
    printer.status['indx_setup']['restart_needed'] = False
    check(offer(printer) == "Set up this printer", "after the restart")
    title, text, buttons = selftest.prompt(printer)
    check(sorted(buttons) == ["Calibrate", "Not now"]
          and "Tool offset sensor: on. Filter fan: on." in text[0]
          and saved(printer) == {'setup_resume': ""},
          "what it says then: %s, %s" % (text, saved(printer)))
    selftest.check_lines(printer, "after the restart")
    selftest.press(printer, "Calibrate")
    check(selftest.prompt(printer)[0] == "Calibrate the printer",
          "on to the calibration")
    check(offer(printer) == "Set up this printer"
          and "Start" in selftest.prompt(printer)[2],
          "the next start has the usual offer")
    # A restart that something else follows on: it is not asked on top
    printer = make(variables={'setup_resume': "calibrate"})
    printer.status['print_stats'].update(state="printing")
    check(offer(printer) is None
          and saved(printer) == {'setup_resume': ""}, "busy: %s, %s"
          % (printer.ran, saved(printer)))
    # The sensor without its firmware file: the .bbf has to be there
    printer = at_parts(has=parts("verify", "not found"))
    title, text, buttons = selftest.prompt(printer)
    check(sorted(buttons) == ["Close", "Continue", "Find file"]
          and ".bbf" in text[0] and len(text) == 2,
          "no firmware file: %s" % ((text, buttons),))
    selftest.press(printer, "Find file")
    title, text, buttons = selftest.prompt(printer)
    check("INDX_SETUP_SENSOR_FIRMWARE" in printer.ran
          and "Find file" in buttons and len(text) == 2,
          "nothing uploaded: %s" % ((text, buttons),))
    for bbf, shown in (("wrong", "Find file"), ("right", "Enable sensor")):
        printer = at_parts(has=parts("verify", "not found"), bbf=bbf)
        selftest.press(printer, "Find file")
        title, text, buttons = selftest.prompt(printer)
        check(shown in buttons and ("a different version" in " ".join(text))
              == (bbf == "wrong"), "a %s file: %s" % (bbf, (text, buttons)))
        selftest.check_lines(printer, "a %s file" % (bbf,))
    # What the printer refuses leaves the question up
    printer = at_parts(has=parts("absent", "found"), pending=True)
    before = selftest.prompt(printer)
    try:
        selftest.press(printer, "Enable filter")
        check(False, "an unsaved calibration was not refused")
    except runner.Refused:
        pass
    check(not [l for l in printer.ran if "prompt_end" in l]
          and printer.status['indx_setup'].parts.filtration == "off",
          "refused: %s" % (printer.ran,))
    # A button that is old, with another part in it
    printer = at_parts()
    for line in ("_SETUP_PART_ON PART=gpio_board", "_SETUP_PART_ON"):
        try:
            printer.run(line)
            check(False, "'%s' was taken" % (line,))
        except runner.Refused:
            pass
    # No restart while a print runs
    printer = at_parts(has=parts("absent", "found"))
    selftest.press(printer, "Enable filter")
    printer.status['print_stats'].update(state="printing")
    try:
        selftest.press(printer, "Restart")
        check(False, "a restart in a print")
    except runner.Refused:
        pass
    check("RESTART" not in printer.ran and not saved(printer),
          "in a print: %s" % (printer.ran,))
    # ... nor while a host prints or has paused, which print_stats does not
    # see (#224): the same button restarts once that is over
    for host in ("printing", "paused"):
        printer = at_parts(has=parts("absent", "found"))
        selftest.press(printer, "Enable filter")
        printer.status['indx_toolchanger']['print_active'] = True
        printer.status['pause_resume']['is_paused'] = host == "paused"
        printer.ran = []
        try:
            printer.run("_SETUP_RESTART")
            check(False, "a restart while a host's print is %s" % (host,))
        except runner.Refused as e:
            check("print" in str(e), str(e))
        check(not printer.ran and not saved(printer),
              "a host's print is %s: %s" % (host, printer.ran))
        runner.idle(printer)
        printer.run("_SETUP_RESTART")
        check(printer.ran[-1] == "RESTART"
              and saved(printer) == {'setup_resume': "calibrate"},
              "after a host's print: %s" % (printer.ran,))
    # A printer.cfg of another make has no line to switch
    printer = at_parts(has=parts("ready", "found"))
    printer.status['indx_setup'].parts.update(
        tool_offset_sensor="no line", filtration="no line")
    printer.run("_SETUP_PARTS_SHOW")
    title, text, buttons = selftest.prompt(printer)
    check(sorted(buttons) == ["Close", "Continue"]
          and "no line" in text[0] and "no line" in text[1],
          "no lines: %s" % ((text, buttons),))
    # ... and one that has the filter written into it: the fan was not run
    # to look for it, and that is what the question says (the first printer,
    # 2026-12-18: it said "not looked for")
    printer = at_parts(has=parts("ready", "on"))
    printer.status['indx_setup'].parts.update(
        tool_offset_sensor="no line", filtration="no line")
    printer.run("_SETUP_PARTS_SHOW")
    title, text, buttons = selftest.prompt(printer)
    check(sorted(buttons) == ["Close", "Continue"]
          and "no line" in text[0] and "already in use" in text[1],
          "a filter that is configured by hand: %s" % ((text, buttons),))

def test_flow():
    printer = make()
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    check("INDX_SELFTEST" in printer.ran, "ran %s" % (printer.ran,))
    title, text, buttons = selftest.prompt(printer)
    check(title == "Self-test: no problems found" and "Continue" in buttons,
          "after the self-test: %s" % ((title, buttons),))
    selftest.press(printer, "Continue")
    title, text, buttons = selftest.prompt(printer)
    check(title == "Optional parts"
          and "INDX_SETUP_DETECT" in printer.ran
          and printer.status["gcode_macro SELFTEST_PRINTER"].next == "",
          "on to the parts: %s" % ((title, buttons),))
    selftest.check_lines(printer, "the parts")
    # A printer with neither of them: nothing to switch on, no restart
    check(sorted(buttons) == ["Close", "Continue"]
          and "not found" in text[0] and "not found" in text[1],
          "a printer without them: %s" % ((text, buttons),))
    selftest.press(printer, "Continue")
    title, text, buttons = selftest.prompt(printer)
    check(title == "Calibrate the printer" and "RESTART" not in printer.ran,
          "on to the calibration: %s" % ((title, buttons),))
    # A printer.cfg of before this: straight on to the calibration
    printer = make(setup=False)
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    selftest.press(printer, "Continue")
    check(selftest.prompt(printer)[0] == "Calibrate the printer"
          and "INDX_SETUP_DETECT" not in printer.ran,
          "without [indx_setup]: %s" % (printer.ran,))
    # A self-test by itself has no "Continue" after that
    printer.ran = []
    printer.run("_ST_RUN")
    check("Continue" not in selftest.prompt(printer)[2], "a later self-test")
    # A self-test that found something does not lead on
    printer = make(found=selftest.selftest(failed=("fans",)))
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    title, text, buttons = selftest.prompt(printer)
    check(title == "Self-test: 1 of 5 failed" and "Continue" not in buttons
          and "Run again" in buttons, "a failure: %s" % ((title, buttons),))
    # Who closes the self-test has left the setup: a self-test later on
    # does not lead on to the calibration
    for leave in ("Close", "heaters"):
        printer = make()
        printer.run("SETUP_PRINTER")
        selftest.press(printer, "Start")
        check(printer.status["gcode_macro SELFTEST_PRINTER"].next
              == "_SETUP_PARTS", "in the setup")
        if leave == "heaters":
            # (to the heaters and back: still in it)
            selftest.press(printer, "Test the heaters")
            selftest.press(printer, "Back")
            check("Continue" in selftest.prompt(printer)[2], "back from the"
                  " heaters: %s" % (selftest.prompt(printer)[2],))
            selftest.press(printer, "Run again")
            check("Continue" in selftest.prompt(printer)[2], "after 'Run again'")
        selftest.press(printer, "Close")
        check(printer.status["gcode_macro SELFTEST_PRINTER"].next == "",
              "closed: next is '%s'" % (printer.status[
                  "gcode_macro SELFTEST_PRINTER"].next,))
        printer.ran = []
        printer.run("SELFTEST_PRINTER")
        selftest.press(printer, "Start")
        check("Continue" not in selftest.prompt(printer)[2],
              "a self-test after a setup that was closed")
    # ... nor one that is asked for by its name while the setup's is up
    printer = make()
    printer.run("SETUP_PRINTER")
    selftest.press(printer, "Start")
    printer.ran = []
    printer.run("SELFTEST_PRINTER")
    selftest.press(printer, "Start")
    check("Continue" not in selftest.prompt(printer)[2], "a self-test by name")
    # A printer that is calibrated: once more, by hand
    printer = make(docks=[(2., -29.)] * 8)
    printer.run("SETUP_PRINTER")
    title, text, buttons = selftest.prompt(printer)
    check("setup again" in " ".join(text) and "Don't ask again" not in buttons,
          "a calibrated printer: %s" % ((text, buttons),))

def test_refused():
    for state, host in runner.PRINTS:
        for command in ("SETUP_PRINTER", "_SETUP_START", "_SETUP_CALIBRATE"):
            printer = make(print_state=state, host=host)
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
        check("CALIBRATE_PRINTER to see" in str(e), str(e))
    printer = make()
    printer.status["gcode_macro COLD_PULL"] = runner.Status(step="pull")
    try:
        printer.run("SETUP_PRINTER")
        check(False, "with a cold pull that waits")
    except runner.Refused as e:
        check("is waiting for an answer" in str(e) and not printer.ran, str(e))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
