#!/usr/bin/env python3
# The buttons of the guided calibration (coreone/macros/calibration.cfg)
# that are pressed late: a question stays on the screen when a print is
# started in the meantime.  No answer to it may save (that starts klippy
# anew), move, heat or forget anything then - also in a print that a host
# streams, or has paused, which print_stats does not see (#224).  And no
# button of an earlier question answers the one that is up (#331).
#
# The macros are the real ones, and run here by a small stand-in for
# klippy: it writes down the commands that are no macros of that file.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, re, shlex
import macros_test

CONFIG = macros_test.os.path.join(macros_test.MACRO_DIR, "calibration.cfg")
CAL = "gcode_macro CALIBRATE_PRINTER"
# What only talks to the screen and the console
HARMLESS = ["RESPOND", "M117"]

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Refused(Exception):
    pass

class Status(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)

class Printer:
    # configs: the files whose macros there are.  on: what a command
    # that is no macro does to the printer here {name: function(printer)}.
    # host: a print of a host, "printing" or "paused" (print_stats stays
    # at standby for it)
    def __init__(self, print_state="standby", pending=False, variables={},
                 homed="xyz", calibrating=None, configs=(CONFIG,), on={},
                 host=None, in_dock=None, **cal):
        self.env = macros_test.gcode_macro.create_environment()
        self.macros, self.status, self.on = {}, Status(), on
        # (the section of each macro, whose variables it reads as names)
        self.sections = {}
        for config in configs:
            parser = macros_test.read(config)
            for section in parser.sections():
                if section.startswith("delayed_gcode "):
                    self.macros["DELAYED " + section.split()[1]] = dict(
                        parser.items(section))['gcode']
                # (what the idle timeout runs: "[IDLE_TIMEOUT]")
                if section == "idle_timeout":
                    self.macros["[IDLE_TIMEOUT]"] = dict(
                        parser.items(section))['gcode']
                if not section.startswith("gcode_macro "):
                    continue
                items = dict(parser.items(section))
                self.macros[section.split()[1].upper()] = items['gcode']
                self.sections[section.split()[1].upper()] = section
                self.status[section] = Status(
                    {name[len("variable_"):]: ast.literal_eval(value)
                     for name, value in items.items()
                     if name.startswith("variable_")})
        if CAL in self.status:
            self.status[CAL].update(cal)
        self.variables = dict(variables)
        self.status.update({
            'print_stats': Status(state=print_state),
            'configfile': Status(save_config_pending=pending, settings={
                name: {} for name in ("indx_filament_sensors", "heater_bed",
                                      "indx_nozzle_cleaner", "input_shaper",
                                      "load_cell_touch", "indx_tool_offset",
                                      "resonance_tester")}),
            'save_variables': Status(variables=self.variables),
            'toolhead': Status(homed_axes=homed),
            'indx_toolchanger': Status(
                tool_count=8, tool=-1, calibrating=calibrating,
                head_in_dock=calibrating if in_dock is None else in_dock,
                # (the head is over the middle of the bed, see gcode_move)
                out_of_docks=(calibrating if in_dock is None
                              else in_dock) is None,
                docks=[(0., 0.)] * 4 + [None] * 4,
                print_active=host is not None, job=0, hands_on=None,
                job_state="none" if host is None else host),
            'indx_waste_bin': Status(asking=False),
            'pause_resume': Status(is_paused=host == "paused", pause_count=0,
                                   print_gone=False),
            'indx_head': Status(nozzle_present="absent"),
            'indx_nozzle_cleaner': Status(in_cleaner=False),
            'indx_model': Status(bed_center=[125., 105.]),
            'gcode_move': Status(position=Status(x=125., y=105., z=50.),
                                 gcode_position=Status(x=125., y=105.,
                                                       z=50.))})
        self.ran = []
    def _refuse(self, msg):
        raise Refused(msg)
    def run(self, script):
        for line in script.split("\n"):
            line = line.strip()
            if line:
                self._command(line)
        return self.ran
    def _command(self, line):
        name = line.split()[0].upper()
        params = {}
        if name in self.macros or name.startswith(("SET_GCODE", "SAVE_V")):
            params = dict([w.split("=", 1) for w in shlex.split(line)[1:]])
        if name in self.macros:
            context = dict(self.status.get(self.sections.get(name), {}))
            context.update(printer=self.status, params=Status(params),
                           rawparams=" ".join(line.split(None, 1)[1:]),
                           action_raise_error=self._refuse)
            self.run(self.env.from_string(self.macros[name]).render(
                **context))
            return
        self.ran.append(line)
        if name in self.on:
            self.on[name](self)
        if name == "SET_GCODE_VARIABLE":
            self.status["gcode_macro " + params['MACRO']][
                params['VARIABLE']] = ast.literal_eval(params['VALUE'])
        elif name == "SAVE_VARIABLE":
            self.variables[params['VARIABLE']] = ast.literal_eval(
                params['VALUE'])
    def effects(self):
        return [line for line in self.ran
                if line.split()[0] not in HARMLESS]

# All buttons of the file, with a value for what a template fills in (the
# number of the question that is up at first: 0)
def get_buttons(asked=0):
    with open(CONFIG) as f:
        found = re.findall(
            r'action:prompt_(?:footer_)?button [^|\n]*\|([^|"]+)', f.read())
    buttons = set()
    for command in found:
        command = command.replace("ASK={n}", "ASK=%d" % (asked,))
        command = re.sub(r'\{[^}]*\}', "bed", command.strip())
        buttons.add(re.sub(r'((?:FILAMENT|CLEAN|MISSING|DOCK|BY|DIST)=)bed',
                           r'\g<1>1', command))
    return sorted(buttons)

def press(command, **state):
    printer = Printer(**state)
    before = dict(printer.status[CAL])
    error = None
    try:
        printer.run(command)
    except Refused as e:
        error = str(e)
    kept = before == dict(printer.status[CAL])
    return printer, error, kept

# A print of a file that runs or is paused, and one of a host
PRINTS = [("printing", None), ("paused", None),
          ("standby", "printing"), ("standby", "paused")]

def test_all_buttons_in_a_print():
    buttons = get_buttons()
    check(len(buttons) >= 25 and "_CAL_SKIP ASK=0" in buttons
          and "_CAL_SAVE ASK=0" in buttons and "SAVE_CONFIG" not in buttons,
          "the buttons: %s" % (buttons,))
    count = 0
    order = Printer().status[CAL].order
    for command in buttons:
        for print_state, host in PRINTS:
            for step in ["none"] + order:
                for only in (False, True):
                    for variables, in_dock in (
                            ({}, None), ({'calibrate_screws': 1}, None),
                            ({}, 2)):
                        count += 1
                        printer, error, kept = press(
                            command, print_state=print_state, host=host,
                            pending=True, variables=variables, step=step,
                            only=only, dock=2, in_dock=in_dock)
                        what = "%s at '%s' while %s" % (
                            command, step, print_state if host is None
                            else "a host's print is " + host)
                        if command.split()[0] == "_CAL_CLOSE":
                            # (the question is over)
                            # (or it is about a dock that the head is not
                            # in, and nothing is done)
                            if "DOCK" in command:
                                check(error is not None and not printer.ran,
                                      "%s: %s" % (what, printer.ran))
                                continue
                            check(error is None and kept and [
                                l.split()[0] for l in printer.ran] == [
                                    "SAVE_VARIABLE", "RESPOND"],
                                  "%s: %s" % (what, printer.ran))
                            continue
                        if command.split()[0] == "_CAL_STOP":
                            # (it ends the calibration, and touches
                            # nothing of the print)
                            effects = [l for l in printer.effects()
                                       if not l.startswith(
                                           ("SET_GCODE_VARIABLE",
                                            "SAVE_VARIABLE"))]
                            check(not effects
                                  and printer.status[CAL].step == "none"
                                  and not [l for l in printer.ran
                                           if "_CAL_SAVE" in l],
                                  "%s: %s" % (what, printer.ran))
                            continue
                        check(not printer.effects() and kept
                              and printer.variables == variables,
                              "%s: %s" % (what, printer.ran))
                        check(error is not None and not printer.ran,
                              "%s: %s, %s" % (what, error, printer.ran))
    print("ok   %d buttons, pressed %d times in a print"
          % (len(buttons), count))

def test_leave_out():
    for only in (False, True):
        # It was measured before: saved
        printer, error, kept = press("_CAL_SKIP", pending=True, step="bed",
                                     only=only)
        check(error is None and printer.ran[-1] == "SAVE_CONFIG"
              and printer.variables['calibrate_resume']
              == ("done" if only else "next")
              and printer.variables.get('calibrate_next')
              == (None if only else "offsets"),
              "left out, with results: %s, %s" % (error, printer.ran))
        # Nothing to save: on to the next, or the end
        printer, error, kept = press("_CAL_SKIP", step="bed", only=only)
        check(error is None and "SAVE_CONFIG" not in printer.ran
              and printer.status[CAL].step == ("none" if only else "offsets"),
              "left out, without results: %s, %s" % (error, printer.ran))
    # After the print the question is answered as ever
    printer, error, kept = press("_CAL_SKIP", print_state="printing",
                                 pending=True, step="bed")
    check("print is running" in (error or ""), "in a print: %s" % (error,))
    for state in ("complete", "cancelled"):
        printer.status['print_stats']['state'] = state
        printer.ran = []
        printer.run("_CAL_SKIP")
        check(printer.ran[-1] == "SAVE_CONFIG", "%s: %s"
              % (state, printer.ran))
    # So after one of a host (#224)
    for host in ("printing", "paused"):
        printer, error, kept = press("_CAL_SKIP", host=host, pending=True,
                                     step="bed")
        check("print is running" in (error or "") and not printer.ran
              and kept, "a host's print is %s: %s, %s"
              % (host, error, printer.ran))
        idle(printer)
        printer.run("_CAL_SKIP")
        check(printer.ran[-1] == "SAVE_CONFIG", "after a host's print: %s"
              % (printer.ran,))

# A printer.cfg that can't be written: Klipper goes on, with a step that is
# not done.  It is asked about as any other error, and no later start of
# Klipper goes on with the step after it
def test_not_saved():
    def refuse(printer):
        raise Refused("Unable to write printer.cfg")
    for only in (False, True):
        printer, error, kept = press("_CAL_SKIP", pending=True, step="bed",
                                     only=only, on={'SAVE_CONFIG': refuse})
        cal = printer.status[CAL]
        check("Unable to write" in (error or "") and cal.running
              and [l for l in printer.ran if l.startswith(
                  "UPDATE_DELAYED_GCODE ID=_CAL_WATCH")][-1:]
              == ["UPDATE_DELAYED_GCODE ID=_CAL_WATCH DURATION=5"],
              "not saved: %s, %s" % (error, printer.ran))
        printer.ran = []
        printer.run("_CAL_WATCHED")
        printer.said = printer.ran
        title, buttons = question(printer)
        check("didn't work" in str(title) and "Try again" in buttons
              and "TURN_OFF_HEATERS" in printer.ran, "asked: %s, %s"
              % (title, printer.ran))
        # The next start, some time later
        later = Printer(variables=printer.variables, step="none")
        later.run("_CAL_RESUMED")
        check(not later.effects() and later.status[CAL].step == "none"
              and printer.variables.get('calibrate_next')
              == (None if only else "bed"), "the next start: %s, %s"
              % (later.ran, printer.variables))

# Its watch waits from the beginning of a step until the script of that is
# over, which is after SAVE_CONFIG: what was saved is no error of the step, and
# the next start of Klipper goes on
def test_saved():
    def saves(printer):
        printer.status['configfile']['save_config_pending'] = False
    for only in (False, True):
        for command, step in (("_CAL_HOME_MEASURE", "home"),
                              ("_CAL_SKIP", "bed")):
            printer, error, kept = press(command, pending=True, step=step,
                                         only=only, on={'SAVE_CONFIG': saves})
            check(error is None and "SAVE_CONFIG" in printer.ran, "%s: %s, %s"
                  % (command, error, printer.ran))
            before, printer.ran = dict(printer.variables), []
            printer.run("_CAL_WATCHED")
            check(not printer.ran and printer.variables == before,
                  "%s, then its watch: %s" % (command, printer.ran))
            later = Printer(variables=printer.variables, step="none")
            later.run("_CAL_RESUMED")
            check(later.status[CAL].step == (
                "none" if only else {'home': "docks", 'bed': "offsets"}[step])
                  and later.effects(), "%s, the next start: %s"
                  % (command, later.ran))

# The print of a host is over
def idle(printer):
    printer.status['indx_toolchanger']['print_active'] = False
    printer.status['pause_resume']['is_paused'] = False
    printer.ran = []

# The home of the first step, asked before a host began to print (#224)
def test_home_in_a_host_print():
    for host in ("printing", "paused"):
        printer, error, kept = press("_CAL_HOME_FIND", host=host,
                                     step="home")
        check(error is not None and not printer.ran and kept,
              "a host's print is %s: %s, %s" % (host, error, printer.ran))
        idle(printer)
        printer.run("_CAL_HOME_FIND")
        check("G28 X Y" in printer.ran, "after a host's print: %s"
              % (printer.ran,))

def test_save():
    printer, error, kept = press("_CAL_STOP", pending=True, step="bed")
    check(error is None and [l for l in printer.ran if "|_CAL_SAVE ASK=" in l]
          and "TURN_OFF_HEATERS" in printer.ran, "stopped: %s, %s"
          % (error, printer.ran))
    for pending in (True, False):
        printer, error, kept = press("_CAL_SAVE", pending=pending)
        check(error is None and ("SAVE_CONFIG" in printer.ran) == pending,
              "Save, pending %s: %s, %s" % (pending, error, printer.ran))

# A step that ended with an error
def test_watch():
    for state, host, off in (("standby", None, True),
                             ("printing", None, False),
                             ("standby", "printing", False),
                             ("standby", "paused", False)):
        printer, error, kept = press("_CAL_WATCHED", print_state=state,
                                     host=host, step="bed", running=True)
        check(error is None and ("TURN_OFF_HEATERS" in printer.ran) == off,
              "an error, then %s/%s: %s, %s"
              % (state, host, error, printer.ran))

######################################################################
# Buttons of a question that is not up any more (#331)
######################################################################

# The question that is up: its title and {label: command} of its buttons
def question(printer):
    title, buttons, shown = None, {}, False
    for line in printer.said:
        m = re.search(r'action:prompt_(\w+) ?(.*)"$', line)
        if m is None:
            continue
        kind, rest = m.groups()
        if kind in ("begin", "end"):
            title, buttons, shown = rest or None, {}, False
        elif kind in ("button", "footer_button"):
            buttons[rest.split("|")[0]] = rest.split("|")[1]
        elif kind == "show":
            shown = True
    return (title, buttons) if shown else (None, {})

def answer(printer, command):
    printer.ran = []
    try:
        printer.run(command)
    finally:
        printer.said += printer.ran

# A command that is refused for what it says, and that leaves everything as
# it was: the question, the head and what is remembered
REFUSALS = ("an earlier calibration prompt", "This button is for dock",
            "Answer that prompt first", "may be in a dock",
            "No dock is waiting for the head")

def stays(printer, command, what, texts=REFUSALS):
    before = (question(printer), dict(printer.status[CAL]),
              dict(printer.variables), list(printer.accepted))
    printer.ran = []
    try:
        printer.run(command)
        check(False, "%s: %s was taken: %s" % (what, command, printer.ran))
    except Refused as e:
        check([t for t in texts if t in str(e)], "%s: %s: %s"
              % (what, command, e))
    check(not printer.ran and before == (
        question(printer), dict(printer.status[CAL]),
        dict(printer.variables), printer.accepted),
          "%s: %s did %s" % (what, command, printer.ran))

# A printer whose docks are measured: fails has the docks that the head is
# not pushed into, stuck those that it does not get out of, accepted the
# ones that the motors were started for
def dock_printer(variables={}, fails=(), stuck=(), in_dock=None):
    def calibrate(printer):
        changer = printer.status['indx_toolchanger']
        if changer['head_in_dock'] is not None:
            raise Refused("The head may still be in dock %d"
                          % (changer['head_in_dock'],))
        changer['calibrating'] = changer['head_in_dock'] = int(
            printer.ran[-1].split("DOCK=")[1])
        printer.status['toolhead']['homed_axes'] = ""
    def over(printer):
        changer = printer.status['indx_toolchanger']
        dock, changer['calibrating'] = changer['calibrating'], None
        return dock
    def accept(printer):
        dock = over(printer)
        check("DOCK=" not in printer.ran[-1]
              or printer.ran[-1].endswith("DOCK=%d" % (dock,)),
              "dock %d: %s" % (dock, printer.ran[-1]))
        printer.accepted.append(dock)
        if dock in stuck:
            raise Refused("An error on the way out")
        printer.status['indx_toolchanger']['head_in_dock'] = None
        if dock in fails:
            raise Refused("The head didn't come to a stop")
        printer.status['toolhead']['homed_axes'] = "xy"
    def aside(printer):
        printer.status['indx_toolchanger']['head_in_dock'] = None
    printer = Printer(variables=variables, in_dock=in_dock, on={
        'INDX_DOCK_CALIBRATE': calibrate, 'INDX_DOCK_ACCEPT': accept,
        'INDX_DOCK_ABORT': over, 'INDX_DOCK_ASIDE': aside})
    printer.accepted, printer.said = [], []
    return printer

def at_docks(**kwargs):
    printer = dock_printer(**kwargs)
    answer(printer, "CALIBRATE_PRINTER STEP=docks")
    answer(printer, question(printer)[1]["Start"])
    asks_dock(printer, 0)
    return printer

def asks_dock(printer, dock):
    title, buttons = question(printer)
    check(title == "2 of 9: Push the head into dock %d" % (dock,)
          and sorted(buttons) == ["Measure", "Skip dock", "Stop"]
          and printer.status['indx_toolchanger'].calibrating == dock,
          "dock %d: %s" % (dock, (title, buttons)))
    return buttons

def test_dock_buttons_twice():
    # Measured: the next dock is asked for, with a hand on the head
    printer = at_docks()
    old = asks_dock(printer, 0)
    answer(printer, old["Measure"])
    check(printer.accepted == [0], "accepted %s" % (printer.accepted,))
    for label, command in old.items():
        stays(printer, command, "%s of dock 0 at dock 1" % (label,))
    asks_dock(printer, 1)
    # Left out: the head is still among the docks
    old = asks_dock(printer, 1)
    answer(printer, old["Skip dock"])
    title, middle = question(printer)
    check("Push the head to the middle" in title, title)
    for label, command in old.items():
        stays(printer, command, "%s of dock 1 after its skip" % (label,))
    answer(printer, middle["It's in the middle"])
    asks_dock(printer, 2)
    for label, command in list(old.items()) + list(middle.items()):
        stays(printer, command, "%s of before, at dock 2" % (label,))
    # The same question called up again
    old = asks_dock(printer, 2)
    answer(printer, "CALIBRATE_PRINTER")
    asks_dock(printer, 2)
    for label, command in old.items():
        stays(printer, command, "%s of dock 2, asked again" % (label,))
    # Stopped, and begun once more on the first dock
    answer(printer, asks_dock(printer, 2)["Stop"])
    check(printer.status['indx_toolchanger'].calibrating is None
          and printer.status[CAL].step == "none", "not stopped")
    answer(printer, "CALIBRATE_PRINTER STEP=docks")
    answer(printer, question(printer)[1]["It's in the middle"])
    first = question(printer)[1]
    answer(printer, first["Start"])
    now = asks_dock(printer, 0)
    stays(printer, first["Start"], "Start of the docks at dock 0")
    printer.accepted = []
    answer(printer, now["Measure"])
    check(printer.accepted == [0], "accepted %s" % (printer.accepted,))
    asks_dock(printer, 1)

# A dock that could not be measured, and is tried again
def test_dock_again():
    printer = at_docks(fails=(0,))
    old = asks_dock(printer, 0)
    try:
        answer(printer, old["Measure"])
        check(False, "an empty dock was measured")
    except Refused:
        pass
    # (the second press comes before the question about the error)
    stays(printer, old["Measure"], "Measure right after the error")
    answer(printer, "_CAL_WATCHED")
    title, error = question(printer)
    check("That didn't work" in title, title)
    stays(printer, old["Measure"], "Measure at the error")
    answer(printer, error["Try again"])
    asks_dock(printer, 0)
    for label, command in list(old.items()) + list(error.items()):
        stays(printer, command, "%s of before, at the same dock" % (label,))
    check(printer.accepted == [0], "accepted %s" % (printer.accepted,))

# One that the head did not get out of by itself: it is to be pushed out
# before that dock, or the next one, is tried
def test_dock_stuck():
    for label in ("Try again", "Skip"):
        printer = at_docks(stuck=(0,))
        try:
            answer(printer, asks_dock(printer, 0)["Measure"])
            check(False, "no error")
        except Refused:
            pass
        answer(printer, "_CAL_WATCHED")
        answer(printer, question(printer)[1][label])
        title, buttons = question(printer)
        check("Push the head to the middle" in title, "%s: %s"
              % (label, title))
        answer(printer, buttons["It's in the middle"])
        check(printer.status['indx_toolchanger'].head_in_dock is None,
              "%s: still in the dock" % (label,))

# Stopped with the head in a dock.  The question after it can say that the
# head is out; closed, or gone with a restart, the calibration asks again,
# whatever its step is
def test_stop_in_a_dock():
    printer = at_docks()
    answer(printer, asks_dock(printer, 0)["Stop"])
    changer = printer.status['indx_toolchanger']
    title, buttons = question(printer)
    check(changer.head_in_dock == 0 and "stopped" in title
          and sorted(buttons) == ["Close", "It's in the middle"],
          "stopped: %s, %s" % (title, buttons))
    answer(printer, buttons["It's in the middle"])
    check(changer.head_in_dock is None and question(printer)[0] is None
          and printer.ran[0] == "INDX_DOCK_ASIDE DOCK=0",
          "said to be in the middle: %s" % (printer.ran,))
    stays(printer, buttons["It's in the middle"], "pressed twice",
          ("isn't waiting in dock 0",))
    for step in Printer().status[CAL].order:
        printer = dock_printer(in_dock=3)
        printer.status['toolhead']['homed_axes'] = ""
        answer(printer, "CALIBRATE_PRINTER STEP=" + step)
        title, buttons = question(printer)
        check("Push the head to the middle" in title,
              "%s with the head in a dock: %s" % (step, title))
        answer(printer, buttons["It's in the middle"])
        check(printer.status['indx_toolchanger'].head_in_dock is None
              and "Push the head" not in question(printer)[0],
              "%s after that: %s" % (step, question(printer)[0]))

# A step that ended with an error does not run once more for a second press
# that comes before the question about it
def test_step_twice():
    def fail(printer):
        raise Refused("no contact")
    printer = dock_printer()
    printer.status['toolhead']['homed_axes'] = "xy"
    printer.on = {'INDX_PICK_TOOL': fail}
    answer(printer, "CALIBRATE_PRINTER STEP=height")
    old = question(printer)[1]
    try:
        answer(printer, old["Start"])
        check(False, "no error")
    except Refused as e:
        check("no contact" in str(e), str(e))
    stays(printer, old["Start"], "Start once more, after the error")
    answer(printer, "_CAL_WATCHED")
    stays(printer, old["Start"], "Start at the question about the error")
    stays(printer, old["Skip"], "Skip at the question about the error")
    answer(printer, question(printer)[1]["Skip"])
    check(printer.status[CAL].step == "sensors", "skipped to %s"
          % (printer.status[CAL].step,))
    stays(printer, old["Skip"], "Skip of the step before")

# Klipper starts anew, and the same way leads to the same dock: a screen that
# slept through all of that still shows the old question
def test_dock_after_restart():
    printer = at_docks()
    old = asks_dock(printer, 0)
    printer = at_docks(variables=printer.variables)
    for label, command in old.items():
        stays(printer, command, "%s of before the restart" % (label,))

# A dock that somebody chose in the console is not the one of the question
def test_dock_of_the_console():
    printer = at_docks()
    buttons = asks_dock(printer, 0)
    printer.run("INDX_DOCK_ABORT")
    printer.run("INDX_DOCK_ASIDE")
    printer.run("INDX_DOCK_CALIBRATE DOCK=3")
    for label in ("Measure", "Skip dock"):
        stays(printer, buttons[label], label, ("for dock 0",))
    # Typed without the number: the dock that waits
    answer(printer, "_CAL_DOCK_MEASURE")
    check(printer.accepted == [3], "accepted %s" % (printer.accepted,))

# Every button, with the number of the question before the one that is up
def test_all_buttons_of_before():
    count = 0
    buttons = [b for b in get_buttons(asked=4) if "ASK=" in b]
    check(buttons == get_buttons(asked=4), "a button without its number: %s"
          % (set(get_buttons(asked=4)) - set(buttons),))
    for command in buttons:
        for step in ["none"] + Printer().status[CAL].order:
            for calibrating in (None, 1):
                variables = {'calibrate_asked': 5}
                printer, error, kept = press(
                    command, variables=variables, step=step, pending=True,
                    calibrating=calibrating, dock=1)
                check(error is not None and not printer.ran and kept
                      and printer.variables == variables,
                      "%s at '%s': %s, %s" % (command, step, error,
                                              printer.ran))
                count += 1
    print("ok   %d old buttons, pressed %d times" % (len(buttons), count))

# The Stop of the question that is up works, whatever the question is
def test_stop_that_is_up():
    order = Printer().status[CAL].order
    for step in order:
        for variables, in_dock in (({}, None), ({}, 3),
                                   ({'calibrate_screws': 1}, None)):
            printer = dock_printer(variables=variables, in_dock=in_dock)
            printer.status['toolhead']['homed_axes'] = ""
            answer(printer, "CALIBRATE_PRINTER STEP=" + step)
            buttons = question(printer)[1]
            answer(printer, buttons["Stop"])
            check(printer.status[CAL].step == "none"
                  and "TURN_OFF_HEATERS" in printer.ran,
                  "Stop at %s: %s" % (step, printer.ran))
            stays(printer, buttons["Stop"], "Stop twice",
                  ("No calibration is waiting",))

# "Save" after a stop, when somebody closed that question
def test_save_after_close():
    printer = dock_printer()
    printer.status['configfile']['save_config_pending'] = True
    answer(printer, "CALIBRATE_PRINTER STEP=bed")
    answer(printer, question(printer)[1]["Stop"])
    buttons = question(printer)[1]
    answer(printer, buttons["Close"])
    check(question(printer)[0] is None, "still up")
    stays(printer, buttons["Save"], "Save after Close")

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
