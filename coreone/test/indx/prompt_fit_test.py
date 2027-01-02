#!/usr/bin/env python3
# Do the questions of the macros fit on the printer's own screen?
#
# The first printer, 2026-12-18: "The nozzles are..", "Purge and wipe t..".
# A label that is too wide for its button is cut there, and so is a text
# that has more lines than there is room for.  This draws the prompts of
# coreone/macros with the code of the screen (klippy/extras/ili9488_ui.py)
# and tells which button, title or text is cut.
#
# The prompts of the calibration, the setup and the self-test are the ones
# that the real macros make, run by the stand-in for klippy of
# calibration_buttons_test.py, each in the states that change what it
# shows.  Those of the other files are read from the files, with all the
# lines that a condition can add.
#
# Needs what screen_ui_test.py needs (the python modules of klippy).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, tempfile
import macros_test
import calibration_buttons_test as runner
import filament_stock_test
import maintenance_buttons_test as maintenance
import selftest_macros_test as selftest
import setup_macros_test as setup
import screen_ui_test as screen

ui = screen.ui
CAL = runner.CAL
STATIC = ("filament.cfg", "autoload.cfg", "print_delay.cfg", "screen.cfg",
          "wastebin.cfg", "cold_pull.cfg")
ACTION = re.compile(r'RESPOND TYPE=command MSG="action:prompt_(\w+) ?(.*)"$')

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# The prompt that a printer shows: what RESPOND said last, as the lines
# that the screen is told
def shown(printer):
    prompt, done = None, None
    for line in printer.ran:
        m = ACTION.match(line.strip())
        if not m:
            continue
        kind, args = m.groups()
        if kind == "begin":
            prompt = ["begin " + args]
        elif kind == "end":
            prompt = done = None
        elif prompt is not None and kind == "show":
            done = prompt
        elif prompt is not None:
            prompt.append("%s %s" % (kind, args))
    return done

# What is cut when the screen draws it: [(what, text, as drawn)]
def cut(prompt):
    pp = screen.PromptPrinter(loaded=["PLA"] * 8)
    screen.say(pp.printer, *(prompt + ["show"]))
    buttons = len([a for a in prompt if "button " in a.split("|")[0]])
    found = {}
    # (the chosen button is drawn in another colour, not in another size:
    # one look is enough, but a prompt with many rows scrolls)
    for i in range(buttons + 1):
        pp.printer.flush()
        for key, sig in pp.printer.ui.shown.items():
            if not key.startswith("prompt.") or len(sig) != 10:
                continue
            x, y, w, h, text, font, fg, bg, align, pad = sig
            drawn = ui.get_font(font).fit(text, w - 2 * pad)
            if drawn != text and text != "Please wait":
                what = ("text" if key.startswith("prompt.text") else "title"
                        if key == "prompt.title" else "button")
                found[(what, text)] = drawn
        pp.key('down', 0.01)
    return [(what, text, drawn) for (what, text), drawn in found.items()]

######################################################################
# The prompts
######################################################################

def calibration_printer(settings=(), wastebin=True, **state):
    printer = runner.Printer(**state)
    for name in settings:
        printer.status['configfile'].settings[name] = {}
    if wastebin:
        printer.status["gcode_macro WASTEBIN"] = runner.Status(bins={})
    return printer

def calibration_prompts():
    order = runner.Printer().status[CAL].order
    yield "calibration, new", calibration_printer(), "CALIBRATE_PRINTER"
    for step in order[1:]:
        yield ("calibration, begun (%s)" % (step,), calibration_printer(
            variables={'calibrate_next': step}), "CALIBRATE_PRINTER")
    yield "calibration, one step", calibration_printer(), "_CAL_LIST"
    for step in order:
        for wastebin in (True, False):
            for settings in ((), ("stock_tool_offset_sensor",
                                  "tool_offset_sensor")):
                yield ("step %s%s%s" % (step, "" if wastebin else ", no count",
                                        ", sensor" if settings else ""),
                       calibration_printer(settings, wastebin, step=step),
                       "_CAL_SHOW")
    for docks in ([None] * 8, [(0., 0.)] * 4 + [None] * 4):
        printer = calibration_printer(step="docks")
        printer.status['indx_toolchanger']['docks'] = docks
        yield "step docks, %d done" % (len([d for d in docks if d]),), \
            printer, "_CAL_SHOW"
    yield "a dock", calibration_printer(step="docks", calibrating=7,
                                        dock=7), "_CAL_SHOW"
    yield "head aside", calibration_printer(
        step="tools", homed="", in_dock=2), "_CAL_SHOW"
    yield "the screws", calibration_printer(
        step="tools", variables={'calibrate_screws': 1}), "_CAL_SHOW"
    yield "home found", calibration_printer(step="home"), "_CAL_HOME_FIND"
    yield "first tool", calibration_printer(step="tools"), "_CAL_TOOLS_FIRST"
    for pending in (False, True):
        for homed in ("xyz", ""):
            yield ("stopped%s%s" % (", unsaved" if pending else "",
                                    "" if homed else ", motors off"),
                   calibration_printer(step="docks", pending=pending,
                                       homed=homed), "_CAL_STOP")

# The messages of the self-test are what the printer found: as long as the
# ones of the first printer
FOUND = {"boards": "the head at 23.0 V, the extension board, the tool"
                   " offset sensor",
         "temperatures": "nozzle 21C, head board 19C, bed 20C, chamber 20C",
         "load_cell": "366 samples a second, steady within 48 g",
         "filament_sensors": "filament in tool 0, 1, 2, 3, 4, 5, 6, 7",
         "fans": "print fan 5876 rpm, chamber fans 8210/8012 rpm, filter fan"
                 " 3297 rpm, dock fan 5802 rpm, heat break fan 13363 rpm"}

def selftest_prompts():
    for failed in ((), ("fans",), ("boards", "load_cell", "fans")):
        for tool in (2, -1):
            found = selftest.selftest(failed)
            found['messages'] = dict(FOUND)
            printer = selftest.make(tool=tool, found=found)
            printer.run("SELFTEST_PRINTER")
            yield "self-test, start", printer
            selftest.press(printer, "Start")
            yield "self-test, %d failed" % (len(failed),), printer
            selftest.press(printer, "Test the heaters")
            yield "heaters, tool %d" % (tool,), printer
    # (in the setup it goes on from there: one button more)
    found = selftest.selftest()
    found['messages'] = dict(FOUND)
    printer = selftest.make(next="_SETUP_PARTS", found=found)
    printer.run("SELFTEST_PRINTER")
    printer.status["gcode_macro SELFTEST_PRINTER"].next = "_SETUP_PARTS"
    selftest.press(printer, "Start")
    yield "self-test in the setup, 0 failed", printer
    for bed, nozzle in (("passed", "passed"), ("failed", "passed"),
                        ("skipped", "failed"), ("passed", "skipped")):
        printer = selftest.make(tool=2)
        heaters = selftest.heaters(bed, nozzle)
        heaters['bed_message'] = ("57C after 60s at full power (50C to 75C"
                                  " is expected)")
        heaters['nozzle_message'] = "280C after 12.7s, coil current 1.90A"
        printer.status['indx_heater_selftest'] = heaters
        printer.run(printer.macros["DELAYED _ST_HEAT_SHOW"])
        yield "heaters: %s, %s" % (bed, nozzle), printer
    # A test that was refused: what the real command keeps of it
    obj, error = selftest.heater_test.refused_test()
    printer = selftest.make(tool=2)
    printer.status['indx_heater_selftest'] = runner.Status(obj.get_status(0.))
    printer.run(printer.macros["DELAYED _ST_HEAT_SHOW"])
    yield "heaters: refused", printer

def setup_prompts():
    printer = setup.make()
    setup.offer(printer)
    yield "setup, a new printer", printer
    printer = setup.make(docks=[(2., -29.)] * 8)
    printer.run("SETUP_PRINTER")
    yield "setup, once more", printer
    for sensor, fan, firmware in (
            ("ready", "found", "missing"), ("ready", "found", "there"),
            ("absent", "not found", "missing"),
            ("unknown", "unknown", "missing"), ("ready", "on", "missing")):
        printer = setup.at_parts(has=setup.parts(sensor, fan,
                                                 firmware=firmware))
        yield "parts: %s, %s, %s" % (sensor, fan, firmware), printer
        if fan == "found":
            selftest.press(printer, "Enable filter")
            yield "parts, filter on", printer
    printer = setup.at_parts(has=setup.parts("ready", "on"))
    printer.status['indx_setup'].parts.update(
        tool_offset_sensor="no line", filtration="no line")
    printer.run("_SETUP_PARTS_SHOW")
    yield "parts, a printer.cfg without their lines", printer
    printer = setup.make(variables={'setup_resume': "calibrate"})
    printer.run(printer.macros["DELAYED _SETUP_FIRST_START"])
    yield "setup, after the restart", printer

# Which filament it is (autoload.cfg): an inventory of a hundred spools,
# with names as long as those of makers are
COLORS = ("Black", "Jet Black", "Ocean Blue", "Galaxy Silver Glitter",
          "Natural Transparent", "High Speed Matte Pastel Peanut",
          "Tough Recycled Dark Slate Grey Metallic")
VENDORS = ("Exa", "Examplevendor", "Another Example", "Example Polymers 3D",
           "The Example Filament Works", "Third")
def stock_prompts():
    spools = [filament_stock_test.spool(
        "s%d" % (n,), "%s %s %s" % (vendor, material, color), vendor,
        material, left_g=1000 - n)
        for n, (vendor, material, color) in enumerate(
            [(v, m, c) for m in ("PLA", "PETG") for v in VENDORS
             for c in COLORS + ("Black",)] + [("Exa", "TPU", "Black")])]
    with tempfile.TemporaryDirectory() as folder:
        printer, offer = maintenance.stock_printer(folder, spools)
        yield "which one, no choice", printer
        vendors = maintenance.press(printer, offer["PLA"])
        yield "which vendor", printer
        for vendor in VENDORS:
            maintenance.press(printer, vendors[vendor])
            yield "which one, " + vendor, printer
        printer.status['filament_stock']['spools'] = []
        maintenance.press(printer, vendors["Exa"])
        yield "which one, none left", printer

# What was held to the NFC reader while the offer is up, and every way that
# it can be none (the longest names are those that a tag has room for)
def scanned_prompts():
    reader = {'reader': True}
    spool = filament_stock_test.spool
    long = spool("s1", "Tough Recycled Dark Slate Grey M",
                 "The Example Filament Works of 3D")
    cases = [("one of the inventory", {'match': "spool", 'spool': spool(
        "s1", "%s PLA %s" % (vendor, color), vendor)})
        for vendor in VENDORS for color in COLORS]
    for material in ("PLA", "PCTG", "PPS", ""):
        for match in ("spool", "filament", None):
            cases.append(("%s, %s" % (material or "no material", match),
                          {'match': match, 'spool': dict(
                              long, type=material)}))
    cases += [(problem, {'problem': problem})
              for problem in filament_stock_test.filament_stock.PROBLEMS]
    with tempfile.TemporaryDirectory() as folder:
        printer, offer = maintenance.stock_printer(folder, [], **reader)
        yield "an offer with a reader", printer
        for name, params in cases:
            maintenance.scan(printer, **params)
            yield "scanned: " + name, printer
        printer.materials._set_spool(3, {'spool_id': "s1"})
        printer.on['SET_FILAMENT']()
        maintenance.scan(printer, match="spool", spool=long)
        yield "scanned: in another tool", printer

# A tool change that failed: each of its questions
def change_prompts():
    for kind in ("park", "pick"):
        for motors_off in (False, True):
            printer = maintenance.make(tool=1)
            printer.status["gcode_macro _PAUSE_AT_BIN"] = runner.Status(
                pause=0)
            printer.status['indx_toolchanger']['change_due'] = runner.Status(
                tool=3, dock=3, kind=kind, number=7, motors_off=motors_off)
            printer.run("_TOOL_CHANGE_ASK")
            yield "%s failed, motors off %s" % (kind, motors_off), printer
    printer.run("_TOOL_CHANGE_CANCEL CHANGE=7")
    yield "cancel after a tool change that failed", printer

# The two of a full bin, with the numbers of an extended one and all buttons
def waste_bin_prompts():
    path = os.path.join(macros_test.MACRO_DIR, "wastebin.cfg")
    for name, command in (("a full bin", "_WASTEBIN_WARN"),
                          ("a full bin in a print", "_WASTEBIN_ASK")):
        for pause in (0, 1):
            printer = runner.Printer(configs=(runner.CONFIG, path),
                                     variables={'wastebin_pause': pause})
            printer.status['pause_resume']['is_paused'] = True
            # (the nozzle of a print that is paused goes off)
            printer.status['toolhead']['extruder'] = "extruder"
            printer.status['extruder'] = runner.Status(target=215.)
            printer.status["gcode_macro RESUME"] = runner.Status()
            printer.run(command + " FILL=150012 CAPACITY=150000")
            yield "wastebin.cfg, %s, pause %d" % (name, pause), printer

# (of texts that are alternatives, {% if %} and {% else %}, each one)
def static_prompts(path):
    prompt, others = None, []
    with open(path) as f:
        for line in f:
            if (re.match(r"\s*\{% (elif|else)\b", line) and prompt
                    and prompt[-1].startswith("text ")):
                others.append((len(prompt) - 1, prompt.pop()))
            m = re.search(r'action:prompt_(\w+)\s?(.*?)"\s*$', line.rstrip())
            if not m:
                continue
            kind, args = m.groups()
            # (what a template fills in: the longest that it can be)
            args = re.sub(r"\{type\}", "PETG", args)
            args = re.sub(r"\{[^{}]*file[^{}]*\}", "a_file_name.gcode", args)
            args = re.sub(r"\{[^{}]*\}", "7", args)
            if kind == "begin":
                prompt, others = ["begin " + args], []
            elif prompt is not None and kind == "show":
                yield prompt[0][6:], prompt
                for i, text in others:
                    yield prompt[0][6:], prompt[:i] + [text] + prompt[i + 1:]
                prompt = None
            elif prompt is not None and kind != "end":
                prompt.append("%s %s" % (kind, args))

def all_prompts():
    for name, printer, command in calibration_prompts():
        try:
            printer.run(command)
        except runner.Refused as e:
            check(False, "%s: %s is refused: %s" % (name, command, e))
        prompt = shown(printer)
        # (a calibration that is stopped with nothing to save and the head
        # in its place has nothing to ask)
        check(prompt is not None or command == "_CAL_STOP",
              "%s: %s shows no prompt (%s)" % (name, command,
                                               printer.ran[-3:]))
        if prompt is not None:
            yield "calibration.cfg, " + name, prompt
    for prompts in (selftest_prompts(), setup_prompts(), stock_prompts(),
                    scanned_prompts(), waste_bin_prompts(),
                    change_prompts()):
        # (a printer goes on to its next prompt after this one)
        for name, printer in prompts:
            prompt = shown(printer)
            check(prompt is not None, "%s shows no prompt (%s)"
                  % (name, printer.ran[-3:]))
            yield name, prompt
    for name in STATIC:
        for title, prompt in static_prompts(
                os.path.join(macros_test.MACRO_DIR, name)):
            yield "%s, %s" % (name, title), prompt

def main():
    bad = count = 0
    seen = set()
    for name, prompt in all_prompts():
        key = tuple(prompt)
        if key in seen:
            continue
        seen.add(key)
        count += 1
        for what, text, drawn in cut(prompt):
            bad += 1
            print("CUT  %-44s %-6s %s -> %s" % (name[:44], what, text[:40],
                                                drawn[-30:]))
    check(not bad, "%d of the texts of %d prompts are cut on the printer's"
          " screen" % (bad, count))
    print("ok   %d prompts fit on the printer's screen" % (count,))

if __name__ == "__main__":
    main()
