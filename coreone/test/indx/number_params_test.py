#!/usr/bin/env python3
# The numbers that a person, a screen or a host gives to a command: one
# that is none, or that the command can not mean, is refused before
# anything of it has run (#385, #386, #387).
#
# 1. Each parameter of each macro that somebody may send, and of each
#    button of its prompts.  The parameters are found in the macros: a new
#    one is a 0 or a 1 here until the tables below say what it is, and a
#    new macro with a number fails until there is a way to it.  What comes
#    out of the macros is read by klippy's own parser: it takes the "E" of
#    "1e-05" for another word, and "nan" for the name of a parameter.
# 2. Each word of a move or a temperature that a macro fills in.
# 3. get_float() of klippy, which the modules read their numbers with, and
#    what a module makes a number of by itself.
# 4. The numbers of a sliced file are what they were.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, logging, os, re, shlex, sys, types
from unittest import mock

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
import macros_test
import calibration_buttons_test as runner
import command_gate_test as gate
import maintenance_buttons_test as maintenance
import selftest_macros_test as selftest
import setup_macros_test as setup

EXTRAS = os.path.join(REPO_DIR, "klippy", "extras")
Status = runner.Status

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

######################################################################
# The parameters of the macros
######################################################################

# The filament change of a print and what Mainsail's macros run are no part
# of this: print_change_test.py has their buttons
OTHERS = ("M600", "_PRINT_CHANGE_LOAD", "_PRINT_CHANGE_PURGE",
          "_PRINT_CHANGE_RESUME", "M24", "_CLIENT_VARIABLE")

def read_macros():
    macros = {}
    for config in gate.CONFIGS:
        parser = macros_test.read(config)
        for section in parser.sections():
            if section.startswith("gcode_macro "):
                macros[section.split()[1]] = dict(
                    parser.items(section))['gcode']
    return macros
MACROS = read_macros()

# What a macro reads of its parameters, also through a step that it gives
# all of them to
def get_params(name):
    text = MACROS[name]
    found = set(re.findall(r"\bparams\.([A-Z]\w*)", text))
    found |= set(re.findall(r"""["'](\w+)["'] (?:not )?in params\b""", text))
    for names in re.findall(r"in \[([^\]]*)\] if \w+ in params", text):
        found |= set(re.findall(r"""["'](\w+)["']""", names))
    check(re.search(r"params\[|params\.get|params\|", re.sub(
        r"in \[[^\]]*\] if \w+ in params.*?endfor", "", text, flags=re.S))
          is None, "%s: a parameter by a name that is not found here"
          % (name,))
    for step in re.findall(r"^\s*(\w+) [^\n]*\{rawparams\}", text, re.M):
        found |= get_params(step)
    return found

# Those that are no number
# (nor are the materials and the spools of a row: test_rows_of_loads of
# maintenance_buttons_test.py)
TEXTS = {"FILAMENT", "TYPE", "FILE", "STEP", "BIN", "PART", "AXES", "SPOOL",
         "FILAMENTS", "SPOOLS", "DO", "STATE"}
# ... but one that has the name of a text
FLAGS = {("_CAL_SENSORS_RUN", "FILAMENT")}
# The numbers of what is asked or offered: a button of anything else than
# what is up now does nothing, and what is no number is no such button
COUNTS = {"ASK", "LOAD", "CHANGE", "PULL", "OFFER", "RELEASE", "WARNING",
          "ID", "JOBS", "AFTER", "SCAN", "JOB", "PAUSE", "CHANGES"}
# (nothing at all is what a macro passes on if it was not given this)
MAY_BE_EMPTY = {"ASK", ("_CAL_DOCK_MEASURE", "DOCK"),
                ("_CAL_DOCK_SKIP", "DOCK"), ("_ST_HEAT_RUN", "TOOL")}
# (they only look: nothing is sent, but what is wrong has to be refused)
LOOKS = {"_PRINT_CHECK"}
# One of the 8 tools or docks, and several of them
TOOLS = {"TOOL", "DOCK"}
ROWS = {"TOOLS"}
# (whether the tool goes back into its dock)
FLAGS |= {(name, "DOCK") for name in (
    "UNLOAD_FILAMENT", "LOAD_FILAMENT", "PURGE_FILAMENT")}
FLAGS.add(("WASTEBIN", "PAUSE"))

# What becomes of a number that is taken, by what the printer was sent
def last(printer, command, letter):
    return [float(params[letter]) for name, params in read(printer.ran)
            if name == command and letter in params][-1]
def total(command):
    return lambda printer: sum(
        [float(params["E"]) for name, params in read(printer.ran)
         if name == command and "E" in params])
def heated(printer):
    while "Continue" in selftest.prompt(printer)[2]:
        selftest.press(printer, "Continue")
    return last(printer, "M109", "S")
def told(printer):
    if not [line for line in printer.ran if line.startswith("SET_NOZZLE")]:
        selftest.press(printer, "Continue")
    return last(printer, "SET_NOZZLE", "DIAMETER")
def moved(axis, place):
    return lambda printer: last(printer, "G1", axis) - place
def waits(seconds):
    return lambda printer: last(
        printer, "UPDATE_DELAYED_GCODE", "DURATION") / seconds
def bin_size(printer):
    return printer.variables['wastebin_capacity']
def looks_for(name):
    return lambda printer: last(printer, "_SDCARD_CHECK_START", name)

# Those that need not be whole: what is taken, what is out of range, and
# what becomes of the first
NOZZLES = (("0.1", "0.4", "1.8"), ("0.09", "1.81", "-0.4"), told)
FLOATS = {
    "TEMP": (("170", "215.5", "2.9e2"), ("169.9", "290.1", "-230"), heated),
    ("LOAD_FILAMENT", "NOZZLE"): NOZZLES,
    ("CHANGE_FILAMENT", "NOZZLE"): NOZZLES,
    ("PURGE_FILAMENT", "LENGTH"): (
        ("1", "25", "33.33", "1e2"), ("0.99", "100.01", "-25"),
        total("G750")),
    ("SCREEN_FEED", "LENGTH"): (
        ("10", "-60", "-10", "1.5", "-0.01", "0.001", "5e-1"),
        ("10.01", "-60.01", "0", "0.0004", "-0.00001"), total("G1")),
    ("SCREEN_MOVE", "X"): (("115", "-120", "0.01", "1e-1"),
                           ("115.1", "-120.1"), moved("X", 125.)),
    ("SCREEN_MOVE", "Y"): (("95", "-95", "-0.01", "1e-1"),
                           ("95.1", "-95.1"), moved("Y", 105.)),
    ("SCREEN_MOVE", "Z"): (("245", "-18", "0.01", "1e-1"),
                           ("245.1", "-18.1"), moved("Z", 20.)),
    ("SCREEN_LIVE_Z", "Z"): (
        ("-0.5", "1", "0", "0.025", "-1e-2", "-0.001"),
        ("-0.501", "1.001", "-5", "9999"),
        lambda printer: last(printer, "SET_GCODE_OFFSET", "Z")),
    # (the height that there is, and the most that a pull of 5 mm may leave)
    ("SCREEN_LIVE_Z", "FROM"): (("0", "0.001", "-1e-3"), ("0.1", "-0.1"),
                                None),
    ("SCREEN_FEED", "MAX_BACK"): (("50", "5", "5.5", "1e1"),
                                  ("4.9", "-5", "-1"), None),
    ("_PRINT_CHECK", "FAN"): (("0",), ("1", "-1", "0.5", "2"), None),
    # (it sees nothing in that tool)
    ("_PRINT_CHECK", "SENSOR"): (("0",), ("1", "-1", "0.5", "2", "00"), None),
    # (the nozzle that the machine has there)
    ("_PRINT_CHECK", "NOZZLE"): (("0.4", "0.40", "4e-1"),
                                 ("0.6", "0", "-0.4", "4"), None),
    ("PRINT_AFTER", "SIZE"): (
        ("0", "1", "12345678901"), ("-1", "1.5", "1.0", "1e3", "01"),
        looks_for("SIZE")),
    ("PRINT_AFTER", "MODIFIED"): (("0", "1766900000.1234567", "1e9"),
                                  ("-1",), looks_for("MODIFIED")),
    ("PRINT_AFTER", "SEEN"): (("0", "1766900000.123", "1e9"), ("-0.5",),
                              looks_for("SEEN")),
    ("PRINT_AFTER", "HOURS"): (("24", "0.001", "1.5"),
                               ("24.1", "-0.1", "0"), waits(3600.)),
    ("PRINT_AFTER", "MINUTES"): (("1440", "0.02", "5"),
                                 ("1440.1", "-1", "0"), waits(60.)),
    ("PRINT_AFTER", "SECONDS"): (("86400", "1", "30.5"),
                                 ("86401", "-1", "0.9"), waits(1.)),
    ("WASTEBIN", "CAPACITY"): (("1", "2500", "1e3"), ("0.9", "0", "-5"),
                               bin_size)}

# What nobody can mean with a number, and with a whole one
NO_NUMBERS = ["nan", "NaN", "inf", "-inf", "1e999", "", "yes", "1,5", "0x1"]
NOT_WHOLE = ["1.5", "1e-12", "0.5", "1.0", "1e0"]
TINY = "1e-12"

# What is taken for a parameter, and what is not: given is a value of it
# that is right
def get_values(macro, name, given):
    key = (macro, name)
    wrong = [value for value in NO_NUMBERS if value
             or not (name in MAY_BE_EMPTY or key in MAY_BE_EMPTY)]
    if key in FLOATS or name in FLOATS:
        good, bad, meant = FLOATS.get(key, FLOATS.get(name))
        return good, wrong + list(bad), meant
    if name in ROWS:
        return ["3", "1,2"], [
            value for value in NO_NUMBERS + NOT_WHOLE if value != "1,5"] + [
            "-1", "8", "1,8", "1,nan", "1,1", "1,", "1,2.5"], None
    wrong += NOT_WHOLE
    if key not in FLAGS and name in COUNTS:
        return [given], wrong + [str(int(given) + i) for i in (-1, 1)] + [
            "-1", given + ".5", given + ".0", "+" + given], None
    if key not in FLAGS and name in TOOLS:
        return [given], wrong + ["-1", "8", given + ".5", given + ".0"], None
    return ["0", "1"], wrong + ["-1", "2", "01"], None

######################################################################
# The printer, and the ways to each command
######################################################################

def make():
    maintenance.CONFIGS = gate.CONFIGS
    printer = maintenance.make(tool=1)
    st = printer.status
    st.update(maintenance.unload_printer_status())
    st['indx_model'].update(
        screen_area={'x': [5., 240.], 'y': [10., 200.], 'z': [2., 265.]},
        screen_in_bin=[249.5, 50.], screen_bin_wall_x=245.)
    st['extruder'].update(temperature=230.)
    st['indx_auto_retract'].update(bin_rams=0, back_at_least=[0.] * 8)
    st['indx_nozzles'] = Status(stale_offsets=[False] * 8, nozzles=[
        Status(diameter=0.4) for i in range(8)])
    st['indx_filament_sensors'] = Status(
        state="ok", filament_detected=[False] * 8, enabled=[True] * 8,
        sensors=["filament"] * 8)
    st['indx_toolchanger']['stats'] = Status(print_picks=0)
    st['indx_nozzle_cleaner']['sequence_counts'] = Status(purge_clean=0)
    st['indx_selftest'] = selftest.selftest()
    st['indx_heater_selftest'] = selftest.heaters()
    st['indx_setup'] = setup.parts()
    # (what a dock that is calibrated by hand is to its questions)
    changer = st['indx_toolchanger']
    printer.on.update({
        'INDX_DOCK_CALIBRATE': lambda p: changer.update(dict.fromkeys(
            ("calibrating", "head_in_dock"),
            int(re.search(r"DOCK=(\d+)", p.ran[-1]).group(1)))),
        'INDX_DOCK_ACCEPT': lambda p: changer.update(
            calibrating=None, head_in_dock=None),
        'INDX_DOCK_ABORT': lambda p: changer.update(calibrating=None),
        'INDX_DOCK_ASIDE': lambda p: changer.update(head_in_dock=None)})
    return printer

# What there is before a command
def empty_tool(printer):
    printer.status['filaments'].loaded[2] = "---"
def offer(printer):
    empty_tool(printer)
    maintenance.watch(printer)
    printer.status['indx_filament_sensors'].filament_detected[2] = True
    maintenance.watch(printer)
def held_to_the_reader(printer):
    printer.status['filament_stock'] = gate.SCANNED
def scanned(printer):
    offer(printer)
    held_to_the_reader(printer)
    maintenance.watch(printer)
def due_print(printer):
    printer.run("PRINT_AFTER FILE=a.gcode MINUTES=5")
    printer.status['print_stats'].job_count = 1
    printer.ran = []
    printer.run("_PRINT_AFTER_START ID=%d" % (
        printer.status["gcode_macro PRINT_AFTER"].id,))
def full_bin(printer):
    printer.variables['wastebin_fill'] = 5000.
    printer.run("_WASTEBIN_LOOK")
def bin_in_print(printer):
    printer.variables['wastebin_fill'] = 5000.
    printer.status['toolhead']['extruder'] = "extruder"
    printer.status['extruder'] = runner.Status(target=215.)
    printer.status["gcode_macro RESUME"] = runner.Status(idle_state=False)
    printer.status['indx_toolchanger'].update(job=1, job_state="printing")
    printer.status['pause_resume'].update(is_paused=True, pause_count=1)
    printer.run("_WASTEBIN_PURGED")
def row(printer):
    printer.status["gcode_macro _FILAMENT_QUEUE"]['loads'] = [
        "TOOL=2 FILAMENT=PLA"]
def failed_step(printer):
    printer.run("_CAL_GO STEP=bed")
    printer.status[runner.CAL].update(running=True)
    printer.ran = []
    printer.run("_CAL_WATCHED")
def held_nozzle(printer):
    printer.status['indx_head']['nozzle_present'] = "present"
def printing(printer):
    printer.status['print_stats']['state'] = "printing"
    printer.status['indx_toolchanger'].update(job=3, job_state="printing",
                                              job_source="file")
def paused(printer):
    printing(printer)
    printer.status['print_stats']['state'] = "paused"
    printer.status['indx_toolchanger'].update(job_state="paused", pause=4)
def recorded(printer):
    printer.status['filaments'].loaded[2] = "PETG"
    printer.status['filaments']['slots'] = [
        Status(material="PLA", changes=i) for i in range(8)]
    printer.status['filaments']['out'] = [False] * 8
def unknown_nozzle(printer):
    held_nozzle(printer)
    printer.status['indx_toolchanger']['tool'] = None
def docks_measured(printer):
    printer.status[runner.CAL].update(step="docks", dock=8)
def no_docks(printer):
    printer.status['indx_toolchanger']['docks'] = [None] * 8
def unsaved(printer):
    printer.run("_CAL_GO STEP=bed")
    printer.status['configfile']['save_config_pending'] = True
def dock_waits(printer):
    printer.run("_CAL_GO STEP=docks")
    printer.status['indx_toolchanger'].update(calibrating=3, head_in_dock=3)
def results(printer):
    printer.status["gcode_macro SELFTEST_PRINTER"].next = "CALIBRATE_PRINTER"
def heater_results(printer):
    printer.run("_ST_HEAT_RESULT")
def set_up(**found):
    def change(printer):
        printer.status['indx_setup'] = setup.parts(**found)
    return change
def change_failed(printer):
    printer.status['indx_toolchanger']['change_due'] = Status(
        tool=3, dock=3, kind="pick", number=7, motors_off=False)
def in_a_print(printer):
    printer.status['toolhead']['extruder'] = "extruder"
def nothing(printer):
    pass

# The commands that are typed, with a value that is right for each of their
# numbers (every number of a macro has to be in one of them or in a button),
# and what is there before
TYPED = [
    ("UNLOAD_FILAMENT TOOL=2 TEMP=230 DOCK=0", nothing),
    ("LOAD_FILAMENT TOOL=2 FILAMENT=PETG NOZZLE=0.4HF HARDENED=1 TEMP=230"
     " DOCK=0", nothing),
    ("LOAD_FILAMENT TOOL=2 FILAMENT=PLA QUEUED=1", row),
    ("LOAD_FILAMENT TOOL=2 SCAN=1", held_to_the_reader),
    ("CHANGE_FILAMENT TOOL=2 FILAMENT=PETG NOZZLE=0.25 HARDENED=0 TEMP=230",
     nothing),
    ("CHANGE_FILAMENT TOOL=2 HARDENED=1 TEMP=230", empty_tool),
    ("PURGE_FILAMENT TOOL=2 LENGTH=30 TEMP=230 DOCK=0", nothing),
    ("UNLOAD_ALL TOOLS=1,2", nothing), ("LOAD_ALL TOOLS=1,2", nothing),
    ("CHANGE_ALL TOOLS=1,2", nothing), ("COLD_PULL TOOL=2", nothing),
    ("AUTOLOAD ENABLE=1", nothing),
    ("WASTEBIN EMPTIED=1", nothing), ("WASTEBIN CAPACITY=2500", nothing),
    ("WASTEBIN BIN=EXTENDED EMPTIED=1", nothing),
    ("WASTEBIN PAUSE=0", nothing),
    ("PRINT_AFTER FILE=a.gcode HOURS=1", nothing),
    ("PRINT_AFTER FILE=a.gcode MINUTES=1", nothing),
    ("PRINT_AFTER FILE=a.gcode SECONDS=1", nothing),
    ("PRINT_AFTER FILE=a.gcode HOURS=0 MINUTES=1 SECONDS=0 CANCEL=0",
     nothing),
    ("PRINT_AFTER FILE=a.gcode MINUTES=1 AFTER=0", nothing),
    ("PRINT_AFTER FILE=a.gcode MINUTES=1 SIZE=12 MODIFIED=1766900000.5"
     " SEEN=1766900001.123", nothing),
    ("SCREEN_PICK TOOL=2", nothing), ("SCREEN_FEED TOOL=1 LENGTH=5", nothing),
    ("SCREEN_FEED TOOL=1 LENGTH=-5 MAX_BACK=50", nothing),
    ("SCREEN_MOVE X=1", nothing), ("SCREEN_MOVE Y=1", nothing),
    ("SCREEN_MOVE Z=1", nothing), ("SCREEN_LIVE_Z Z=0.05 JOB=3", printing),
    ("SCREEN_LIVE_Z Z=0.05 FROM=0", printing),
    ("_PRINT_CHECK JOB=3 FAN=0", printing),
    ("_PRINT_CHECK JOB=none JOBS=0", nothing),
    ("_PRINT_CHECK JOB=3 PAUSE=4", paused),
    ("_PRINT_CHECK JOB=none TOOL=2 TYPE=PETG CHANGES=2 SENSOR=0"
     " NOZZLE=0.4", recorded),
    ("_RELEASE_NOZZLE_RUN DOCK=1", held_nozzle)]
# The prompts, whose buttons are pressed one after the other: each of them
# has its own numbers
PROMPTS = [
    ("LOAD_FILAMENT TOOL=2", nothing), ("CHANGE_FILAMENT TOOL=2", nothing),
    ("CHANGE_ALL TOOLS=1,2", nothing), ("COLD_PULL TOOL=2", nothing),
    ("INDX_RELEASE_NOZZLE", held_nozzle),
    ("INDX_RELEASE_NOZZLE", unknown_nozzle),
    ("CALIBRATE_PRINTER", nothing), ("_CAL_SHOW", docks_measured),
    ("_CAL_STOP", unsaved), ("_CAL_STOP", dock_waits),
    ("SELFTEST_PRINTER", nothing),
    ("_ST_RESULT", results), ("SETUP_PRINTER", no_docks),
    ("_SETUP_PARTS_SHOW", set_up(sensor="found", filter_fan="found")),
    ("_SETUP_PARTS_SHOW", set_up(sensor="found", restart=True)),
    ("", offer), ("", scanned), ("", due_print), ("", full_bin),
    ("", bin_in_print),
    ("", failed_step), ("", heater_results),
    ("_FILAMENT_STUCK TOOL=2", in_a_print),
    ("_HEATBREAK_FAN_STALLED", in_a_print),
    ("_TOOL_CHANGE_ASK", change_failed)]
PROMPTS += [("_CAL_GO STEP=" + step, nothing) for step in make().status[
    runner.CAL].order]

# Templates that are compiled once: they are the same in every printer
class Templates:
    def __init__(self, env):
        self.env, self.compiled = env, {}
    def from_string(self, text):
        if text not in self.compiled:
            self.compiled[text] = self.env.from_string(text)
        return self.compiled[text]
TEMPLATES = Templates(make().env)

# A way to a command: what is there before, a line, and the labels of the
# buttons that are pressed after it.  Returns the printer at its end
def go(before, *steps):
    printer = make()
    printer.env = TEMPLATES
    before(printer)
    for i, step in enumerate(steps):
        if step:
            if i:
                step = selftest.prompt(printer)[2][step]
            printer.ran = []
            printer.run(step)
    return printer

# The commands that are run below, each with the way to it: those that are
# typed, and every button that leads to another macro or to other parameters
def get_commands():
    commands = [((before,), line) for line, before in TYPED]
    seen, ways = set(), [(before, line) for line, before in PROMPTS]
    while ways:
        way = ways.pop(0)
        buttons = selftest.prompt(go(*way))[2]
        for label, line in sorted(buttons.items()):
            words = line.split()
            kind = (words[0],) + tuple([w.split("=")[0] for w in words[1:]])
            if words[0] not in MACROS or kind in seen:
                continue
            seen.add(kind)
            commands.append((way, line))
            ways.append(way + (label,))
    return commands

######################################################################
# What klippy reads of a line
######################################################################

class Reader:
    def __init__(self):
        self.gcode, self.known = gcode.GCodeDispatch(self), set()
        self.gcode.is_printer_ready = True
        self.gcode.gcode_handlers = self.gcode.ready_gcode_handlers
        self.taken = None
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return gate.FakeReactor()
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        pass
    def _take(self, gcmd):
        self.taken = gcmd
    def read(self, line):
        name = line.split()[0].upper()
        if name not in self.known:
            self.known.add(name)
            self.gcode.register_command(name, None)
            self.gcode.register_command(name, self._take)
        self.taken = None
        self.gcode._process_commands([line], need_ack=False)
        return self.taken
READER = Reader()
TEXT_COMMANDS = ("M117", "M118")

class Misread(Exception):
    pass

# The commands of some lines with their parameters.  An error if klippy
# takes a line for something else than what is written there
def read(lines):
    commands = []
    for line in lines:
        name = line.split()[0]
        if name in TEXT_COMMANDS:
            continue
        gcmd = READER.read(line)
        params = dict(gcmd.get_command_parameters())
        if re.match(r"[A-Z]\d+(\.\d+)?$", name):
            meant = dict([(w[0], w[1:]) for w in line.split()])
            fine = [re.match(r"(-?(\d+\.?\d*|\.\d+))?$", value)
                    for value in params.values()]
        else:
            meant = dict([w.split("=", 1) for w in shlex.split(line)[1:]])
            fine = [is_finite(value) for value in params.values()]
        if gcmd.get_command() != name or params != meant or not all(fine):
            raise Misread("'%s' is read as %s %s"
                          % (line, gcmd.get_command(), params))
        commands.append((name, params))
    return commands

# (a text is no number that is not finite)
def is_finite(text):
    try:
        return abs(float(text)) < float("inf")
    except ValueError:
        return True

######################################################################
# 1. Every number of every macro
######################################################################

# Sends a line.  Returns why it was refused, and whether anything of it ran
# or changed: a move, a heater, a variable, a prompt
def send(printer, line):
    before = repr((printer.status, printer.variables))
    printer.ran, error = [], None
    try:
        printer.run(line)
    except runner.Refused as e:
        error = str(e)
    except Exception as e:
        # (a template that fails: an error of klippy, which says nothing
        # of the number)
        return "Error evaluating: %s" % (e,), True
    return error, (bool(printer.ran)
                   or before != repr((printer.status, printer.variables)))

def test_macros():
    public = [name for name, where in gate.macro_commands()[0].items()
              if name in MACROS and name not in OTHERS
              and not where.startswith("a timer")]
    missing = {(macro, name) for macro in public
               for name in get_params(macro) if name not in TEXTS
               or (macro, name) in FLAGS}
    check(len(missing) > 75, "the numbers: %s" % (sorted(missing),))
    wrong, taken, refused, done = [], 0, 0, set()
    for way, line in get_commands():
        macro = line.split()[0]
        params = dict([w.split("=", 1) for w in shlex.split(line)[1:]])
        for name, given in params.items():
            key = (macro, name)
            if key in done or (name in TEXTS and key not in FLAGS):
                continue
            check(name in get_params(macro), "%s: %s does not read %s"
                  % (line, macro, name))
            done.add(key)
            good, bad, meant = get_values(macro, name, given)
            def with_value(value):
                return " ".join([macro] + ['%s="%s"' % (
                    n, value if n == name else v) for n, v in params.items()])
            for value in good:
                taken += 1
                what, printer = with_value(value), go(*way)
                try:
                    error, ran = send(printer, what)
                    check(error is None and (ran or name in COUNTS
                                             or macro in LOOKS),
                          "%s: refused: %s" % (what, error))
                    read(printer.ran)
                    if meant is not None:
                        got = meant(printer)
                        if abs(got - float(value)) > 0.00051:
                            wrong.append("%s: became %s" % (what, got))
                except Misread as e:
                    wrong.append("%s: %s" % (what, e))
            printer = go(*way)
            for value in bad:
                refused += 1
                what = with_value(value)
                error, ran = send(printer, what)
                if macro in LOOKS and error is None:
                    wrong.append("%s: not refused" % (what,))
                if not ran:
                    continue
                # (a count of prints that is not the one of now: the
                # question is asked again)
                if name != "JOBS" or error is not None or (
                        selftest.prompt(printer)[0]
                        != "Is the plate clear?"):
                    wrong.append("%s: %s after %s" % (
                        what, "taken" if error is None else
                        "refused (%s)" % (error,), printer.ran[:3]))
                printer = go(*way)
            # What is too small for a move may be refused, or be nothing
            if meant is not None:
                what = with_value(TINY)
                error, ran = send(printer, what)
                try:
                    read(printer.ran)
                    if ran and (error is not None
                                or abs(meant(printer)) > 0.00051):
                        wrong.append("%s: %s, %s" % (what, error,
                                                     printer.ran))
                except Misread as e:
                    wrong.append("%s: %s" % (what, e))
    missing -= done
    check(not missing, "no way to these numbers above: %s"
          % (sorted(missing),))
    check(not wrong, "%d numbers:\n%s" % (len(wrong), "\n".join(wrong)))
    print("ok: %d numbers of %d macros: %d values taken, %d refused"
          % (len(done), len({macro for macro, name in done}), taken, refused))

######################################################################
# 2. The words of the moves and temperatures that macros fill in
######################################################################

# What may be filled in as it is, by the macro: none of them comes near to
# a number that is printed with an exponent (below 0.0001).  Anything else
# is rounded, to 4 places at the most, or is a whole number
CONFIGURED = [r"printer\.indx_model\.\w+\[\d\]", r"cp\.\w+( - 3| \* 1000)?"]
AS_THEY_ARE = {
    # (50 mm, or lower still)
    ("_SCREEN_ASIDE_RUN", "[printer.gcode_move.gcode_position.z, 50]|max"),
    ("_FILAMENT_STEP_BACK_RUN", "z"),
    # (20 mm below a bed that is at 0 or lower)
    ("_COLD_PULL_PARK_RUN", "z"),
    # (temperatures: _FILAMENT_TEMP_CHECK had them, or a filament has them)
    ("_UNLOAD_FILAMENT_RUN", "temp"), ("_LOAD_FILAMENT_FEED", "temp"),
    ("_PURGE_FILAMENT_RUN", "temp"), ("_PRINT_CHANGE_UNLOAD", "temp"),
    ("_COLD_PULL_FLUSH", "flush"), ("_COLD_PULL_PURGE", "flush"),
    ("_COLD_PULL_PACK", "flush"),
    # (rounded where they are set)
    ("_SCREEN_FEED_RUN", "length"), ("_FILAMENT_PURGE_RUN", "length"),
    ("_MACHINE_PLACES", "ns.axes")}

def test_words():
    found, wrong = 0, []
    for macro, text in MACROS.items():
        if macro in OTHERS:
            continue
        for line in text.split("\n"):
            line = re.sub(r"\{%.*?%\}", "", line).strip()
            if (not re.match(r"[GMT]\d", line)
                or line.split()[0] in TEXT_COMMANDS):
                continue
            for expr in re.findall(r"\{(.*?)\}", line):
                found += 1
                if (re.search(r"\|(int|round\([0-4]\))$", expr)
                    or re.match(r"\d+ if .* else \d+$", expr)
                    or [c for c in CONFIGURED if re.match(c + "$", expr)]
                    or (macro, expr) in AS_THEY_ARE):
                    continue
                wrong.append("%s: %s of '%s'" % (macro, expr, line))
    check(found > 40, "the words of the macros: %d" % (found,))
    check(not wrong, "words that klippy may read as something else (round"
          " them):\n%s" % ("\n".join(wrong),))
    print("ok: %d words that macros fill in" % (found,))

# What is left of a place after a G92 (the coordinates of g-code are not
# those of the machine): 0 is 1e-14 there
def test_residues():
    def places(at, called):
        def change(printer):
            move = printer.status['gcode_move']
            move.position = maintenance.Vec(at)
            move.gcode_position = maintenance.Vec(called)
            printer.status['toolhead']['homed_axes'] = 'xyz'
        return change
    tiny = [(a / 10., (a / 10. - c) + d) for a, c, d in (
        (1001, 125., 0.), (1003, 105., 0.), (701, 50., 0.))]
    done = 0
    for line in ("SCREEN_MOVE X=1.1", "SCREEN_MOVE Y=1.1", "SCREEN_MOVE Z=1.1",
                 "_CAL_PARK", "_CAL_BED_DOWN_BY", "_BED_DOWN_AFTER_CANCEL"):
        for i in range(200):
            # (each axis is called what makes its target nearly 0)
            at = [100. + i / 10., 50. + i / 10., 20. + i / 10.]
            to = {"_CAL_PARK": (125., 105., 50.),
                  "_CAL_BED_DOWN_BY": (0., 0., at[2] + 20.),
                  "_BED_DOWN_AFTER_CANCEL": (0., 0., max(at[2] + 50., 100.))
                  }.get(line, [a + 1.1 for a in at])
            called = [a - t for a, t in zip(at, to)]
            printer = go(places(at + [0.], called + [0.]), line)
            words = [params[axis] for name, params in read(printer.ran)
                     if name == "G1" for axis in "XYZ" if axis in params]
            check(words, "%s at %s: %s" % (line, at, printer.ran))
            check(not [w for w in words if abs(float(w)) > 0.00005],
                  "%s at %s, called %s: %s" % (line, at, called, words))
            done += 1
    print("ok: %d moves to a place that a G92 calls 0" % (done,))

######################################################################
# 3. The modules
######################################################################

def test_get_float():
    def get(value, *args, **limits):
        command = READER.read("SET_TEST" if value is None
                              else 'SET_TEST VALUE="%s"' % (value,))
        return command.get_float("VALUE", *args, **limits)
    for value in ("nan", "NaN", "-nan", "inf", "-inf", "infinity", "1e999",
                  "-1e999", "", "yes"):
        for limits in ({}, {'minval': 0., 'maxval': 10.}, {'above': 0.},
                       {'below': 10.}):
            try:
                got = get(value, 1., **limits)
            except gcode.CommandError as e:
                check("unable to parse %s" % (value,) in str(e)
                      and "'SET_TEST VALUE=" in str(e), "%s" % (e,))
                continue
            raise SystemExit("FAIL get_float took %s as %s" % (value, got))
    for value, meant in (("1", 1.), ("-0.25", -.25), ("1e-05", 1e-05),
                         ("+3.", 3.), ("1e300", 1e300), ("0", 0.)):
        check(get(value) == meant, "get_float of %s" % (value,))
    # A default is what the command says, also one without a limit
    # (TEMPERATURE_WAIT)
    for default in (None, 2.5, float("inf"), float("-inf")):
        check(get(None, default) == default, "a default of %s" % (default,))
    for value in ("nan", "inf", "1.5", "1e3", "yes", ""):
        try:
            READER.read('SET_TEST VALUE="%s"' % (value,)).get_int("VALUE")
        except gcode.CommandError:
            continue
        raise SystemExit("FAIL get_int took %s" % (value,))
    print("ok: get_float() takes numbers only")

# A number that a module makes by itself out of the text of a parameter:
# an error of int() or float() that is no error of the command shuts
# klippy down.  Found is the text of a parameter that goes, by any names,
# into one of these outside of a "try" for it
# (M865 of filaments.py does it with I, L and its values)
NOT_HERE = {"filaments.py"}
GET_TEXT = ("get", "get_commandline", "get_command_parameters",
            "get_raw_command_parameters")
def find_unguarded(source):
    def is_text(node, names):
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and sub.id in names:
                return True
            if (isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Attribute)
                and sub.func.attr in GET_TEXT
                and isinstance(sub.func.value, ast.Name)
                and sub.func.value.id == "gcmd"):
                return True
        return False
    def get_names(node, context=ast.Store):
        return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)
                and isinstance(n.ctx, context)}
    found = []
    for func in ast.walk(ast.parse(source)):
        if not isinstance(func, ast.FunctionDef):
            continue
        names, count = set(), -1
        while count != len(names):
            count = len(names)
            for node in ast.walk(func):
                if (isinstance(node, ast.Assign)
                    and is_text(node.value, names)):
                    for target in node.targets:
                        names |= get_names(target)
                elif (isinstance(node, (ast.For, ast.comprehension))
                      and is_text(node.iter, names)):
                    names |= get_names(node.target)
                elif (isinstance(node, ast.FunctionDef) and [
                        sub for sub in ast.walk(node)
                        if isinstance(sub, ast.Return) and sub.value
                        and is_text(sub.value, names)]):
                    names.add(node.name)
        guarded = set()
        for node in ast.walk(func):
            if isinstance(node, ast.Try) and [
                    h for h in node.handlers if h.type is None
                    or get_names(h.type, ast.Load) & {
                        "ValueError", "Exception"}]:
                for part in node.body:
                    guarded |= {id(sub) for sub in ast.walk(part)}
        for node in ast.walk(func):
            if not isinstance(node, ast.Call) or id(node) in guarded:
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", None))
            if (name in ("int", "float", "fromhex")
                and [arg for arg in node.args if is_text(arg, names)]):
                found.append(node.lineno)
    return sorted(set(found))

def test_modules():
    # (the search finds what it is for)
    lines = ["def cmd_X(self, gcmd):",
             "    text = gcmd.get('LIST', '')",
             "    return [int(part) for part in text.split(',')]"]
    check(find_unguarded("\n".join(lines)) == [3], "the search")
    lines[2:] = ["    try:", "        return float(text)",
                 "    except ValueError:", "        return gcmd.get_int('N')"]
    check(find_unguarded("\n".join(lines)) == [], "the search in a try")
    modules, wrong = 0, []
    for root, dirs, files in os.walk(EXTRAS):
        for name in sorted(files):
            module = os.path.relpath(os.path.join(root, name), EXTRAS)
            if (not name.endswith(".py") or module in NOT_HERE
                or re.split(r"[/.]", module)[0] in gate.KLIPPER):
                continue
            modules += 1
            with open(os.path.join(root, name), encoding="utf-8") as f:
                wrong += ["%s:%d" % (module, line)
                          for line in find_unguarded(f.read())]
    check(modules > 30, "%d modules" % (modules,))
    check(not wrong, "text of a parameter that shuts klippy down if it is no"
          " number: %s" % (", ".join(wrong),))
    print("ok: what %d modules make numbers of by themselves" % (modules,))

# What was not refused, was an error that shuts klippy down, or was refused
# after the head or a motor had been set going
def test_refused_by_modules():
    try:
        import numpy
    except ImportError:
        sys.modules['numpy'] = types.ModuleType('numpy')
    from extras import (indx_nozzle_cleaner, loadcell_pa_probe,
                        phase_cogging, phase_exec, puppybus)
    # (a module without its configuration, and what it does)
    def make_module(cls, **attrs):
        obj = cls.__new__(cls)
        obj.printer = mock.MagicMock()
        obj.__dict__.update(attrs)
        return obj, []
    def refused(func, line, text, done=()):
        try:
            func(READER.read(line))
        except gcode.CommandError as e:
            check(text in str(e), "%s: %s" % (line, e))
            check(not done, "%s ran before it was refused: %s"
                  % (line, done))
            return
        raise SystemExit("FAIL %s was taken" % (line,))
    # Text that was made a number without a look
    probe, done = make_module(
        loadcell_pa_probe.LoadcellPAProbe, reactor=mock.MagicMock())
    for value in ("nan", "0.02,inf", "0.02,x", "1e999", "-0.1", "0,02;1"):
        refused(probe.cmd_PROBE, 'LOADCELL_PA_PROBE PA_LIST="%s"' % (value,),
                "Invalid PA_LIST")
    cogging, done = make_module(phase_cogging.PhaseCogging)
    for name in ("rate", "velocity", "distance", "fixed_mag", "window_s",
                 "meas_freq", "meas_distance", "iterations", "probe_mag2",
                 "settle_s"):
        setattr(cogging, name, 1)
    cogging.method = cogging.proj_axis = "auto"
    cogging.motors, cogging.harmonics = ["stepper_x"], [1]
    cogging._get_accel = lambda: None
    cogging._pause_loadcell = done.append
    cogging.printer.lookup_object().get_status.return_value = {
        'homed_axes': 'xyz'}
    for value in ("nan", "2,x", "1.5", "2,"):
        refused(cogging.cmd_CAL, "CALIBRATE_PHASE_COGGING HARMONICS="
                + value, "Unable to parse HARMONICS", done)
    bus, done = make_module(puppybus.PuppyBus, runtime_user=None)
    bus.txrx = done.append
    for value in ("xyz", "0", "1.5"):
        refused(bus.cmd_PUPPY_RAW, "PUPPY_RAW CMD=1 DATA=" + value,
                "Unable to parse DATA", done)
        refused(bus.cmd_PUPPY_DISCOVER, "PUPPY_DISCOVER DATA=" + value,
                "Unable to parse DATA", done)
    # A number that was looked at too late
    cleaner, done = make_module(
        indx_nozzle_cleaner.IndxNozzleCleaner, running=None,
        reactor=mock.MagicMock(), changer=mock.MagicMock(tool=2))
    cleaner.changer.heater.get_temp.return_value = (25., 0.)
    cleaner.printer.lookup_object().get_nozzle().diameter = 0.4
    cleaner.is_inside_bin = lambda: done.append("a look") and False
    cleaner._check_homed = lambda: None
    cleaner._approach = lambda: done.append("a move")
    for value in ("0", "x", "1.5"):
        refused(cleaner.cmd_INDX_CLEANER_CALIBRATE,
                "INDX_CLEANER_CALIBRATE SAMPLES=" + value, "SAMPLES", done)
    motor, done = make_module(
        phase_exec.PhaseExec, mcu=mock.MagicMock(), tmc=None)
    motor.mcu.seconds_to_clock.return_value = 1000
    motor._engage_motor = lambda *args: done.append("the motor")
    motor._set_tmc_checks = lambda on: done.append("the checks")
    refused(motor.cmd_START, "PHASE_EXEC_START PAUSE_LOADCELL=yes",
            "PAUSE_LOADCELL", done)
    print("ok: modules refuse such numbers before anything runs")

# The filter "int" of the templates, whatever the version of Jinja: a
# macro sees its default for each text that is no number, and an error of
# Python for none
def test_int_filter():
    env = macros_test.gcode_macro.create_environment()
    for text, want in (("7", 7), ("-7", -7), ("1.5", 1), ("nan", -1),
                       ("inf", -1), ("-inf", -1), ("1e999", -1), ("", -1),
                       ("x", -1)):
        got = env.from_string("{value|int(-1)}").render(value=text)
        check(got == str(want), "'%s'|int(-1) is %s" % (text, got))
    print("ok: |int gives the default for what is no number")

######################################################################
# 4. A sliced file
######################################################################

def test_sliced_file():
    numbers = 0
    path = os.path.join(TEST_DIR, "print_two_tools.gcode")
    with open(path, encoding="utf-8") as f:
        lines = [line.split(";")[0].strip() for line in f]
    for line in lines:
        if not re.match(r"[GMT]\d", line) or line.startswith(TEXT_COMMANDS):
            continue
        gcmd = READER.read(line)
        for word in line.split()[1:]:
            if not re.match(r"[A-Z]-?[.\d]+$", word):
                continue
            check(gcmd.get_float(word[0]) == float(word[1:]),
                  "%s of '%s'" % (word, line))
            numbers += 1
    check(numbers > 1000, "%d numbers in the sliced file" % (numbers,))
    print("ok: %d numbers of a sliced file" % (numbers,))

def main():
    logging.disable(logging.CRITICAL)
    test_macros()
    test_words()
    test_residues()
    test_get_float()
    test_modules()
    test_refused_by_modules()
    test_int_filter()
    test_sliced_file()

if __name__ == '__main__':
    main()
