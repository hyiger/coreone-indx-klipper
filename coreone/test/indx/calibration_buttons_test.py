#!/usr/bin/env python3
# The buttons of the guided calibration (coreone/macros/calibration.cfg)
# that are pressed late: a question stays on the screen when a print is
# started in the meantime.  No answer to it may save (that starts klippy
# anew), move, heat or forget anything then - also in a print that a host
# streams, or has paused, which print_stats does not see (#224).
#
# The macros are the real ones, and run here by a small stand-in for
# klippy: it writes down the commands that are no macros of that file.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, re, shlex
import jinja2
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
                 host=None, **cal):
        self.env = jinja2.Environment('{%', '%}', '{', '}',
                                      extensions=['jinja2.ext.do'])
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
                docks=[(0., 0.)] * 4 + [None] * 4,
                print_active=host is not None),
            'pause_resume': Status(is_paused=host == "paused"),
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
                           rawparams="", action_raise_error=self._refuse)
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

# All buttons of the file, with a value for what a template fills in
def get_buttons():
    with open(CONFIG) as f:
        found = re.findall(
            r'action:prompt_(?:footer_)?button [^|\n]*\|([^|"]+)', f.read())
    buttons = set()
    for command in found:
        command = re.sub(r'\{[^}]*\}', "bed", command.strip())
        buttons.add(re.sub(r'((?:FILAMENT|CLEAN|MISSING|BY|DIST)=)bed',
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
    check(len(buttons) >= 25 and "_CAL_SKIP" in buttons
          and "_CAL_SAVE" in buttons and "SAVE_CONFIG" not in buttons,
          "the buttons: %s" % (buttons,))
    count = 0
    order = Printer().status[CAL].order
    for command in buttons:
        for print_state, host in PRINTS:
            for step in ["none"] + order:
                for only in (False, True):
                    for variables in ({}, {'calibrate_screws': 1},
                                      {'calibrate_aside': 1}):
                        count += 1
                        printer, error, kept = press(
                            command, print_state=print_state, host=host,
                            pending=True, variables=variables, step=step,
                            only=only, dock=2)
                        what = "%s at '%s' while %s" % (
                            command, step, print_state if host is None
                            else "a host's print is " + host)
                        if command == "_CAL_STOP":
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
                        if command not in ("_CAL_CLOSE", "_CAL_LIST"):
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
    check(error is None and [l for l in printer.ran if "|_CAL_SAVE|" in l]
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

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
