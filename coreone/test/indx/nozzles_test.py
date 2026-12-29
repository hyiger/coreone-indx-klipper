#!/usr/bin/env python3
# The nozzle of each tool (klippy/extras/indx_nozzles.py), and the tool
# offsets of some tools measured against one that keeps what it has
# (klippy/extras/indx_tool_offset.py), with a printer that is only
# what these two ask of it
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
sys.path.insert(0, TEST_DIR)
from extras import indx_nozzles, indx_tool_mapping, indx_tool_offset
import print_job_test

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class FakeGcmd:
    def __init__(self, command, **params):
        self.command = command
        self.params = dict([(k, str(v)) for k, v in params.items()])
        self.messages = []
    error = CommandError
    def get_command(self):
        return self.command
    def get_command_parameters(self):
        return self.params
    def get(self, name, default=None):
        return self.params.get(name, default)
    def _number(self, name, default, parser, minval=None, maxval=None,
                above=None):
        if name not in self.params:
            return default
        value = parser(self.params[name])
        if ((minval is not None and value < minval)
            or (maxval is not None and value > maxval)
            or (above is not None and value <= above)):
            raise CommandError("%s: %s=%s is out of range"
                               % (self.command, name, self.params[name]))
        return value
    def get_int(self, name, default=None, **limits):
        return self._number(name, default, int, **limits)
    def get_float(self, name, default=None, **limits):
        return self._number(name, default, float, **limits)
    def respond_info(self, msg, log=True):
        self.messages.append(msg)

# As [save_variables] keeps them: what is read again after a restart
class FakeSaveVariables:
    def __init__(self):
        self.allVariables = {}
        self.full, self.saves = False, 0
    def save(self, values):
        self.saves += 1
        if self.full:
            raise CommandError("Unable to save variable")
        self.allVariables.update({
            name: ast.literal_eval(repr(value))
            for name, value in values.items()})

class FakeGcode:
    def __init__(self, printer):
        self.printer = printer
        self.commands = {}
        self.messages = []
    def register_command(self, cmd, func, desc=None):
        self.commands[cmd] = func
    def respond_info(self, msg, log=True):
        self.messages.append(msg)

class FakeConfigfile:
    def __init__(self):
        self.values = {}
    def set(self, section, option, value):
        self.values[(section, option)] = value

class FakeMapping:
    def __init__(self):
        self.table = {}
    def map_tool(self, gcode_tool):
        return self.table.get(gcode_tool, gcode_tool)

class FakeChanger:
    def __init__(self, printer, count=8):
        self.printer = printer
        self.name = "indx_toolchanger"
        self.tool_count = count
        self.tool = None
        self.offsets = [(0., 0., 0.)] * count
        self.docks = [(10. * i, 0.) for i in range(count)]
        self.mapping = FakeMapping()
        self.saved = {}
    def _map_tool(self, gcode_tool):
        return self.mapping.map_tool(gcode_tool)
    # (no print: JobMachine has the real print job)
    def current_job(self, fresh=True):
        return 0, None, "none"
    def set_tool_offset(self, tool, offset, save=True):
        self.offsets[tool] = tuple(offset)
        if save:
            self.saved[tool] = tuple(offset)

class FakePrinter:
    command_error = CommandError
    config_error = CommandError
    def __init__(self, save=True):
        self.objects = {}
        self.handlers = {}
        self.objects['gcode'] = FakeGcode(self)
        self.objects['indx_toolchanger'] = FakeChanger(self)
        self.objects['configfile'] = FakeConfigfile()
        if save:
            self.objects['save_variables'] = FakeSaveVariables()
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def load_object(self, config, name):
        return self.objects[name]
    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)
    def send_event(self, event, *params):
        return [cb(*params) for cb in self.handlers.get(event, [])]

class FakeConfig:
    def __init__(self, printer, options=None, name="indx_nozzles"):
        self.printer = printer
        self.options = options or {}
        self.name = name
    error = CommandError
    def get_printer(self):
        return self.printer
    def get_name(self):
        return self.name
    def getsection(self, section):
        return FakeConfig(self.printer, {'nozzle_diameter': 0.4}, section)
    def getfloat(self, option, default=None, **limits):
        return float(self.options.get(option, default))
    def getboolean(self, option, default=None):
        return bool(self.options.get(option, default))
    def getchoice(self, option, choices, default=None):
        return choices[self.options.get(option, default)]

def make(options=None, save=True, kept=None):
    printer = FakePrinter(save)
    if kept:
        printer.objects['save_variables'].allVariables.update(kept)
    nozzles = indx_nozzles.IndxNozzles(FakeConfig(printer, options))
    printer.objects['indx_nozzles'] = nozzles
    printer.send_event("klippy:connect")
    return printer, nozzles, printer.objects['indx_toolchanger']

def run(printer, command, **params):
    gcmd = FakeGcmd(command, **params)
    printer.objects['gcode'].commands[command](gcmd)
    return "\n".join(gcmd.messages)

def fails(printer, command, text, **params):
    try:
        out = run(printer, command, **params)
    except CommandError as e:
        check(text in str(e), "'%s' failed with '%s' and not with '%s'"
              % (command, e, text))
        return
    check(False, "'%s' did not fail (it said '%s')" % (command, out))

def status(nozzles):
    return nozzles.get_status(0.)

def test_defaults():
    printer, nozzles, changer = make()
    now = status(nozzles)
    check(len(now['nozzles']) == 8 and now['kept']
          and now['nozzles'][3] == {'diameter': 0.4, 'high_flow': False,
                                    'hardened': False}
          and not any(now['stale_offsets']) and not any(now['told']),
          "a printer that was told nothing: %s" % (now,))
    printer, nozzles, changer = make({'diameter': 0.6, 'high_flow': True})
    check(status(nozzles)['nozzles'][0] == {
        'diameter': 0.6, 'high_flow': True, 'hardened': False},
          "the nozzle of the configuration")
    out = run(printer, "QUERY_NOZZLES")
    check(out.count("\n") == 7 and "Tool 0: 0.60 mm, high flow"
          " (configured default" in out, "QUERY_NOZZLES said '%s'" % (out,))

def test_set_nozzle():
    printer, nozzles, changer = make()
    fails(printer, "SET_NOZZLE", "which tool?")
    changer.tool = 3
    out = run(printer, "SET_NOZZLE", DIAMETER=0.25)
    check("Tool 3 has a nozzle of 0.25 mm." in out
          and "INDX_TOOL_OFFSET_CALIBRATE STALE=1" in out,
          "SET_NOZZLE said '%s'" % (out,))
    out = run(printer, "SET_NOZZLE", TOOL=5, HIGH_FLOW=1, HARDENED=1,
              KEEP_OFFSET=1)
    check("Tool 5 has a nozzle of 0.40 mm, high flow, hardened." == out,
          "SET_NOZZLE said '%s'" % (out,))
    now = status(nozzles)
    check(now['stale_offsets'] == [False, False, False, True, False,
                                   False, False, False]
          and now['told'][3] and now['told'][5] and not now['told'][0],
          "after two SET_NOZZLE: %s" % (now,))
    check(nozzles.stale_tools() == [3], "stale_tools")
    fails(printer, "SET_NOZZLE", "there is no tool", TOOL=8)
    fails(printer, "SET_NOZZLE", "out of range", TOOL=1, DIAMETER=0)
    # What is kept is what the next start has
    kept = dict(printer.objects['save_variables'].allVariables)
    check(kept == {'nozzle_tool3': [0.25, 0, 0, 1, 1, None],
                   'nozzle_tool5': [0.4, 1, 1, 0, 0, None]},
          "kept: %s" % (kept,))
    printer, nozzles, changer = make(kept=kept)
    now = status(nozzles)
    check(now['nozzles'][3]['diameter'] == 0.25
          and now['nozzles'][5] == {'diameter': 0.4, 'high_flow': True,
                                    'hardened': True}
          and nozzles.stale_tools() == [3] and now['told'][3],
          "after a restart: %s" % (now,))
    out = run(printer, "QUERY_NOZZLES")
    check("Tool 3: 0.25 mm - its nozzle has been changed since its offsets"
          " were measured" in out, "QUERY_NOZZLES said '%s'" % (out,))
    # Something else under the name is no reason to stop
    printer, nozzles, changer = make(kept={'nozzle_tool1': "0.6",
                                           'nozzle_tool2': [0, 0, 0, 0, 0,
                                                            None]})
    check(status(nozzles)['nozzles'][1]['diameter'] == 0.4
          and status(nozzles)['nozzles'][2]['diameter'] == 0.4,
          "what was kept is not a nozzle")
    # Without [save_variables] it works until the restart, and says so
    printer, nozzles, changer = make(save=False)
    out = run(printer, "SET_NOZZLE", TOOL=0, DIAMETER=0.6)
    check("forgotten at the next restart" in out and not status(nozzles)['kept']
          and status(nozzles)['nozzles'][0]['diameter'] == 0.6,
          "without save_variables: '%s'" % (out,))

def test_stale():
    printer, nozzles, changer = make()
    changer.offsets[2] = (0.1, 0.2, 0.3)
    run(printer, "SET_NOZZLE", TOOL=2, DIAMETER=0.6)
    check(nozzles.is_stale(2), "a nozzle that was changed")
    # Its offsets are measured: up to date, and kept as measured
    changer.offsets[2] = (0.15, 0.25, 0.35)
    printer.send_event("indx_tool_offset:calibrated", [2, 9])
    check(not nozzles.is_stale(2), "after a calibration")
    kept = dict(printer.objects['save_variables'].allVariables)
    check(kept['nozzle_tool2'] == [0.6, 0, 0, 0, 0, [0.15, 0.25, 0.35]],
          "kept: %s" % (kept,))
    # A restart with a SAVE_CONFIG has them, one without has the old ones
    printer, nozzles, changer = make(kept=kept)
    changer.offsets[2] = (0.15, 0.25, 0.35)
    check(not nozzles.is_stale(2), "after a restart with the offsets")
    changer.offsets[2] = (0.1, 0.2, 0.3)
    check(nozzles.is_stale(2) and "restarted without SAVE_CONFIG"
          in run(printer, "QUERY_NOZZLES"),
          "after a restart without the offsets")
    # Offsets that are set by hand are vouched for
    changer.offsets[2] = (0.12, 0.2, 0.3)
    printer.send_event("indx_toolchanger:offset_set", 2)
    check(not nozzles.is_stale(2), "offsets that were set by hand")
    # A tool that nothing is known of has the offsets it has
    check(not nozzles.is_stale(0), "a tool that was never measured")
    # What is measured of a new nozzle is what is up to date: X and Y
    # alone leave its Z that of the nozzle before, and the other way
    run(printer, "SET_NOZZLE", TOOL=4)
    printer.send_event("indx_tool_offset:calibrated", [4], True, False,
                       (0., 0.))
    check(nozzles.is_stale(4) and "since its Z offset was measured"
          in run(printer, "QUERY_NOZZLES"), "X and Y alone were measured")
    kept = dict(printer.objects['save_variables'].allVariables)
    check(kept['nozzle_tool4'][3:5] == [0, 1], "kept: %s" % (kept,))
    printer.send_event("indx_tool_offset:calibrated", [4], False, True,
                       (0., 0.))
    check(not nozzles.is_stale(4), "Z was measured as well")
    run(printer, "SET_NOZZLE", TOOL=4)
    printer.send_event("indx_tool_offset:calibrated", [4], False, True,
                       (0., 0.))
    check(nozzles.is_stale(4) and "since its X and Y offsets were measured"
          in run(printer, "QUERY_NOZZLES"), "Z alone was measured")
    printer.send_event("indx_toolchanger:offset_set", 4)
    check(not nozzles.is_stale(4), "offsets set by hand vouch for all")
    # ... of the axes that were set, and for no others: X and Y are one
    # thing, up to date when both were set
    run(printer, "SET_NOZZLE", TOOL=4)
    for axes, left in (("X", "its offsets were measured"),
                       ("", "its offsets were measured"),
                       ("Z", "its X and Y offsets were measured"),
                       ("X", "its X and Y offsets were measured"),
                       ("Y", None)):
        printer.send_event("indx_toolchanger:offset_set", 4, axes)
        out = run(printer, "QUERY_NOZZLES")
        check(nozzles.is_stale(4) == (left is not None)
              and (left is None or "changed since " + left in out),
              "after '%s' was set by hand: %s" % (axes, out))
    # (what was set for the nozzle before does not count for the next)
    run(printer, "SET_NOZZLE", TOOL=4)
    printer.send_event("indx_toolchanger:offset_set", 4, "Y")
    check(nozzles.changed_xy[4] and nozzles.changed_z[4],
          "Y alone, with another nozzle")
    # ... and is remembered over the restart that it takes to save it
    for first, second, value in (("X", "Y", 2), ("Y", "X", 3)):
        run(printer, "SET_NOZZLE", TOOL=4)
        printer.send_event("indx_toolchanger:offset_set", 4, first)
        kept = dict(printer.objects['save_variables'].allVariables)
        check(kept['nozzle_tool4'][3:5] == [value, 1], "%s was set, kept: %s"
              % (first, kept['nozzle_tool4']))
        other = make(kept=kept)
        check(other[1].is_stale(4), "%s alone, after a restart" % (first,))
        other[0].send_event("indx_toolchanger:offset_set", 4, second + "Z")
        check(not other[1].is_stale(4) and other[0].objects[
            'save_variables'].allVariables['nozzle_tool4'][3:5] == [0, 0],
              "%s, a restart, and the others" % (first,))
    # One axis of a nozzle that is the same: that one is what is kept
    changer.offsets[6] = (0.1, 0.2, 0.3)
    printer.send_event("indx_tool_offset:calibrated", [6])
    changer.offsets[6] = (0.15, 0.2, 0.3)
    printer.send_event("indx_toolchanger:offset_set", 6, "X")
    check(not nozzles.is_stale(6), "X alone, with the same nozzle")
    changer.offsets[6] = (0.1, 0.2, 0.35)
    printer.send_event("indx_toolchanger:offset_set", 6, "Z")
    check(nozzles.is_stale(6) and nozzles.measured[6] == (0.15, 0.2, 0.35),
          "Z alone, with an X that is not the one that was set: %s"
          % (nozzles.measured[6],))
    # A tool that a restart left with other offsets than were measured
    # is not made good by a measurement of its Z alone ...
    changer.offsets[5] = (0.3, 0.3, 0.3)
    printer.send_event("indx_tool_offset:calibrated", [5])
    changer.offsets[5] = (0.1, 0.1, 0.1)
    check(nozzles.is_stale(5), "offsets of before a calibration")
    changer.offsets[5] = (0.1, 0.1, 0.33)
    printer.send_event("indx_tool_offset:calibrated", [5], False, True,
                       (0., 0.))
    check(nozzles.is_stale(5), "X and Y of before, after Z was measured")
    kept = printer.objects['save_variables'].allVariables
    check(kept['nozzle_tool5'][5] == [0.3, 0.3, 0.33],
          "kept: %s" % (kept['nozzle_tool5'],))
    # ... nor by one of X and Y alone, but by both
    changer.offsets[5] = (0.31, 0.29, 0.1)
    printer.send_event("indx_tool_offset:calibrated", [5], True, False,
                       (0., 0.))
    check(nozzles.is_stale(5), "Z of before, after X and Y were measured")
    changer.offsets[5] = (0.31, 0.29, 0.33)
    check(not nozzles.is_stale(5), "what was measured, in two parts")

# A calibration of some tools that finds the sensor elsewhere moves the
# offsets of all the others along: those are still the measured ones
def test_sensor_moved():
    printer, nozzles, changer = make()
    for tool in range(4):
        changer.offsets[tool] = (0.1 * tool, 0.2, 0.3)
    printer.send_event("indx_tool_offset:calibrated", [0, 1, 2, 3])
    # Tool 3 is restarted into other offsets: stale, and it stays so
    changer.offsets[3] = (0.5, 0.5, 0.5)
    check(nozzles.stale_tools() == [3], "before: %s" % (nozzles.stale_tools(),))
    shift = (0.06, -0.04)
    for tool in (2, 3):
        x, y, z = changer.offsets[tool]
        changer.offsets[tool] = (x - shift[0], y - shift[1], z)
    changer.offsets[0] = (0.01, 0.19, 0.3)
    changer.offsets[1] = (0.12, 0.21, 0.31)
    printer.send_event("indx_tool_offset:calibrated", [0, 1], True, True,
                       shift)
    check(nozzles.stale_tools() == [3],
          "after the sensor moved: %s" % (nozzles.stale_tools(),))
    kept = printer.objects['save_variables'].allVariables
    check(near(kept['nozzle_tool2'][5], (0.2 - 0.06, 0.2 + 0.04, 0.3)),
          "kept of a tool that was moved along: %s" % (kept['nozzle_tool2'],))

# A full disk: every way to change what is kept of a tool says so, and what the
# printer has then is what the next start finds; the same again keeps it (#519)
def test_not_saved():
    def everything(nozzles, changer):
        return ([(n.diameter, n.high_flow, n.hardened)
                 for n in nozzles.nozzles], nozzles.told, nozzles.changed_xy,
                nozzles.changed_z,
                [m and tuple([round(v, 4) for v in m])
                 for m in nozzles.measured],
                # (it only counts for a nozzle that was changed)
                [changed and sorted(axes) for axes, changed
                 in zip(nozzles.vouched, nozzles.changed_xy)],
                nozzles.stale_tools())
    calibrated = "indx_tool_offset:calibrated"
    for what, change in (
            ("SET_NOZZLE", lambda p: run(p, "SET_NOZZLE", TOOL=1,
                                         DIAMETER=0.6)),
            ("a calibration", lambda p: p.send_event(
                calibrated, [1, 3, 9], True, True, (0.06, -0.04))),
            ("X and Y of one tool", lambda p: p.send_event(
                calibrated, [1], True, False, (0., 0.))),
            ("X by hand", lambda p: p.send_event(
                "indx_toolchanger:offset_set", 1, "X")),
            ("all by hand", lambda p: p.send_event(
                "indx_toolchanger:offset_set", 1))):
        printer, nozzles, changer = make()
        for tool in range(4):
            changer.offsets[tool] = (0.1 * tool, 0.2, 0.3)
        printer.send_event(calibrated, [0, 1, 2, 3])
        run(printer, "SET_NOZZLE", TOOL=1, DIAMETER=0.8, HARDENED=1)
        changer.offsets[1] = (0.7, 0.8, 0.9)
        save = printer.objects['save_variables']
        before = repr(everything(nozzles, changer))
        kept, saves = repr(save.allVariables), save.saves
        save.full = True
        try:
            change(printer)
            error = None
        except CommandError as e:
            error = e
        check("Unable to save" in str(error), "%s: %s" % (what, error))
        check(repr(everything(nozzles, changer)) == before
              and repr(save.allVariables) == kept,
              "%s, a full disk: %s and not %s"
              % (what, everything(nozzles, changer), before))
        save.full = False
        change(printer)
        check(save.saves == saves + 2, "%s was saved %d times"
              % (what, save.saves - saves - 1))
        check(repr(everything(nozzles, changer)) != before, "%s: nothing"
              % (what,))
        after, started, other = make(kept=save.allVariables)
        other.offsets = list(changer.offsets)
        nozzles.told = started.told
        check(repr(everything(started, other))
              == repr(everything(nozzles, changer)),
              "%s, after a restart: %s and not %s"
              % (what, everything(started, other),
                 everything(nozzles, changer)))

def test_file_check():
    printer, nozzles, changer = make()
    run(printer, "SET_NOZZLE", TOOL=1, DIAMETER=0.4, HIGH_FLOW=1,
        KEEP_OFFSET=1)
    check(run(printer, "M862.1", T=1, P=0.4, A=0, F=1) == "",
          "a file that fits")
    check(run(printer, "M862.1", T=1, P="0.40", F=0) == "",
          "a file for a plain nozzle on a high flow one")
    fails(printer, "M862.1", "Tool 1 nozzle mismatch: the file needs"
          " 0.60 mm, but 0.40 mm, high flow is installed.", T=1, P=0.6, F=1)
    fails(printer, "M862.1", "Tool 0 nozzle mismatch: the file needs high"
          " flow, but", T=0, P=0.4, F=1)
    fails(printer, "M862.1", "needs hardened (abrasive filament), but", T=1,
          P=0.4, A=1, F=1)
    fails(printer, "M862.1", "needs 0.60 mm, high flow, but", T=0, P=0.6, F=1)
    fails(printer, "M862.1", "which tool?", P=0.4)
    changer.tool = 1
    check(run(printer, "M862.1", P=0.4) == "", "the tool in the head")
    check("Tool 1: 0.40 mm, high flow" == run(printer, "M862.1", Q=""),
          "M862.1 Q")
    # The tool of a file is a tool of the printer through the mapping
    changer.mapping.table = {0: 1}
    check(run(printer, "M862.1", T=0, P=0.4, F=1) == "", "a mapped tool")
    changer.mapping.table = {}
    # A tool that the printer does not have is an error of the file, with
    # the mapping itself behind it, on and off.  (Any other error than that
    # of a command would stop klippy.)
    fake, mapping = changer.mapping, object.__new__(
        indx_tool_mapping.IndxToolMapping)
    mapping.printer, mapping.changer = printer, changer
    mapping.mapper = indx_tool_mapping.ToolMapper(8)
    changer.mapping = mapping
    for enable in (False, True):
        mapping.mapper.set_enable(enable)
        for tool in (8, 9, 100):
            fails(printer, "M862.1", "there is no tool %d" % (tool,), T=tool,
                  P=0.4)
            try:
                mapping.map_tool(tool)
                check(False, "tool %d was mapped" % (tool,))
            except CommandError as e:
                check("no tool %d" % (tool,) in str(e), str(e))
        check(run(printer, "M862.1", T=1, P=0.4, F=1) == "", "tool 1")
    mapping.mapper.set_mapping(0, 1)
    check(run(printer, "M862.1", T=0, P=0.4, F=1) == "", "tool 0 is tool 1")
    fails(printer, "M862.1", "Tool 1 isn't mapped", T=1, P=0.4)
    changer.mapping = fake
    # A tool with stale offsets: a warning, an error, or nothing
    run(printer, "SET_NOZZLE", TOOL=1)
    out = run(printer, "M862.1", T=1, P=0.4, F=1)
    check(out.startswith("Warning: Tool 1: its nozzle has been changed"),
          "stale offsets: '%s'" % (out,))
    printer, nozzles, changer = make({'stale_offsets': 'error',
                                      'check': 'warn'})
    out = run(printer, "M862.1", T=2, P=0.6)
    check(out.startswith("Warning: Tool 2 nozzle mismatch: the file needs"
                         " 0.60 mm"), "check: warn: '%s'" % (out,))
    run(printer, "SET_NOZZLE", TOOL=2)
    fails(printer, "M862.1", "its nozzle has been changed", T=2, P=0.4)
    printer, nozzles, changer = make({'stale_offsets': 'off',
                                      'check': 'off'})
    run(printer, "SET_NOZZLE", TOOL=2)
    check(run(printer, "M862.1", T=2, P=0.6, F=1, A=1) == "",
          "both checks off")

# The part of [indx_tool_offset] that turns measurements into offsets
class FakeOffset:
    _apply = indx_tool_offset.IndxToolOffset._apply
    _stale_tools = indx_tool_offset.IndxToolOffset._stale_tools
    def __init__(self, printer):
        self.printer = printer
        self.changer = printer.objects['indx_toolchanger']
        self.gcode = printer.objects['gcode']
        self.name = "indx_tool_offset"
        self.sensor_position = (256., 9.)
        self.sensor_position_update = 0.05

def near(a, b):
    return max([abs(x - y) for x, y in zip(a, b)]) < 1e-9

def test_reference():
    printer, nozzles, changer = make()
    offset = FakeOffset(printer)
    previous = [(0.01 * t, -0.01 * t, 0.1 * t) for t in range(8)]
    for tool, value in enumerate(previous):
        changer.offsets[tool] = value
    # Tool 3 has a new nozzle, 0.2 and -0.1 from where the old one was
    # and 0.05 longer; today everything reads 0.04 and -0.03 off
    state = {'tools': [0, 3], 'previous': list(previous),
             'measure_xy': True, 'reference': 0}
    results = {0: (0.04, -0.03, 0.), 3: (0.03 + 0.2 + 0.04, -0.03 - 0.1 - 0.03,
                                         0.3 + 0.05)}
    # (a tool has no offsets while it is measured)
    for tool in state['tools']:
        changer.set_tool_offset(tool, (0., 0., 0.), save=False)
    check(offset._apply(results, state) == (0., 0.),
          "a measurement against a reference moves no other tool")
    check(near(changer.offsets[3], (0.23, -0.13, 0.35)),
          "tool 3 against tool 0: %s" % (changer.offsets[3],))
    check(changer.offsets[0] == previous[0]
          and all([changer.offsets[t] == previous[t]
                   for t in (1, 2, 4, 5, 6, 7)])
          and offset.sensor_position == (256., 9.) and list(changer.saved) == [3],
          "the reference, the other tools and the sensor are as they were")
    # Z alone, against another reference
    for tool, value in enumerate(previous):
        changer.offsets[tool] = value
    state = {'tools': [2, 5], 'previous': list(previous),
             'measure_xy': False, 'reference': 2}
    for tool in state['tools']:
        changer.set_tool_offset(tool, previous[tool][:2] + (0.,), save=False)
    offset._apply({2: (None, None, 0.), 5: (None, None, 0.4)}, state)
    check(near(changer.offsets[5], (0.05, -0.05, 0.2 + 0.4))
          and changer.offsets[2] == previous[2],
          "Z of tool 5 against tool 2: %s, %s" % (changer.offsets[5],
                                                  changer.offsets[2]))
    # Without a reference nothing has changed: what all tools have in
    # common is put down to the sensor
    for tool, value in enumerate(previous):
        changer.offsets[tool] = value
    state = {'tools': [0, 1], 'previous': list(previous),
             'measure_xy': True, 'reference': None}
    shift = offset._apply({0: (0.2, 0., 0.), 1: (0.4, 0., 0.1)}, state)
    check(near(changer.offsets[0], (-0.1, 0., 0.))
          and near(changer.offsets[1], (0.1, 0., 0.1))
          and near(shift, (0.3, 0.))
          and near(changer.offsets[5], (0.05 - 0.3, -0.05, 0.5))
          and near(offset.sensor_position, (255.7, 9.)),
          "without a reference: %s %s %s" % (
              changer.offsets[0], changer.offsets[1], offset.sensor_position))

def test_stale_tools():
    printer, nozzles, changer = make()
    offset = FakeOffset(printer)
    gcmd = FakeGcmd("INDX_TOOL_OFFSET_CALIBRATE")
    check(offset._stale_tools(gcmd, list(range(8)), None) == ([], None),
          "nothing is stale")
    run(printer, "SET_NOZZLE", TOOL=3)
    run(printer, "SET_NOZZLE", TOOL=6)
    check(offset._stale_tools(gcmd, list(range(8)), None) == ([3, 6], 0),
          "two stale tools, against the first that is not")
    check(offset._stale_tools(gcmd, [1, 3], None) == ([3], 0),
          "of the tools that are named")
    check(offset._stale_tools(gcmd, list(range(8)), 5) == ([3, 6], 5),
          "a reference that is named")
    try:
        offset._stale_tools(gcmd, list(range(8)), 6)
    except CommandError as e:
        check("can't be the reference" in str(e), str(e))
    else:
        check(False, "a stale reference was taken")
    # The first tool that is not stale and has a dock
    run(printer, "SET_NOZZLE", TOOL=0)
    changer.docks[1] = None
    check(offset._stale_tools(gcmd, list(range(8)), None) == ([0, 3, 6], 2),
          "the reference is the first tool that can be one")
    # All stale: all are measured, as without the option
    for tool in range(8):
        run(printer, "SET_NOZZLE", TOOL=tool)
    check(offset._stale_tools(gcmd, list(range(8)), None)
          == (list(range(8)), None), "all tools are stale")
    del printer.objects['indx_nozzles']
    try:
        offset._stale_tools(gcmd, [0], None)
    except CommandError as e:
        check("needs [indx_nozzles]" in str(e), str(e))
    else:
        check(False, "STALE=1 without [indx_nozzles]")

# A diameter that is no number is refused (#208), and one that can not
# be saved leaves what the tool had: the M862.1 check still works
def test_not_a_number():
    printer, nozzles, changer = make()
    fails(printer, "M862.1", "the file needs 0.80 mm", T=0, P=0.8)
    for value in ("nan", "NaN"):
        fails(printer, "SET_NOZZLE", "isn't a number", TOOL=0, DIAMETER=value,
              KEEP_OFFSET=1)
    check(status(nozzles)['nozzles'][0]['diameter'] == 0.4
          and not status(nozzles)['told'][0], "a NaN changed tool 0")
    fails(printer, "M862.1", "the file needs 0.80 mm", T=0, P=0.8)
    # A save that fails
    printer.objects['save_variables'].full = True
    fails(printer, "SET_NOZZLE", "Unable to save", TOOL=0, DIAMETER=0.6)
    now = status(nozzles)
    check(now['nozzles'][0]['diameter'] == 0.4 and not now['told'][0]
          and not now['stale_offsets'][0],
          "a failed save changed tool 0: %s" % (now,))
    # ... and a NaN that was kept is not taken at a restart
    printer, nozzles, changer = make(
        kept={'nozzle_tool0': [float("nan"), 0, 0, 0, 0, None]})
    check(status(nozzles)['nozzles'][0]['diameter'] == 0.4
          and not status(nozzles)['told'][0], "a kept NaN was taken")

# What M862.1 asked is that of one print, also of one that a host streams
# (#265), which loads no file: two of them in a row, the nozzles changed
# between them, and the second one has no M862.1 lines
def test_host_prints():
    printer, nozzles, changer = make({'check': 'warn'})
    HOST = "indx_toolchanger:host_print"
    # Print A, seen by its moves after the M862.1 of its start g-code
    run(printer, "M862.1", T=0, P=0.6)
    printer.send_event(HOST, "start", False)
    check(0 in nozzles.required, "the start took A's own: %s"
          % (nozzles.required,))
    # (a file reset meanwhile, as CANCEL_PRINT has, keeps them)
    printer.send_event("virtual_sdcard:reset_file")
    check(0 in nozzles.required, "a file reset in a host's print")
    printer.send_event(HOST, "end", False)
    # Print B, on 0.4 mm nozzles: a join to tool 1 is not refused
    printer.send_event(HOST, "start", False)
    check(not nozzles.required and nozzles.check_join(0, 0, 1),
          "print B has A's: %s" % (nozzles.required,))
    printer.send_event(HOST, "end", False)
    # A host that says that its print starts (HOST_PRINT): what came
    # before, as of a file, is of another print
    run(printer, "M862.1", T=0, P=0.6)
    printer.send_event(HOST, "start", True)
    check(not nozzles.required, "a print that a host announced: %s"
          % (nozzles.required,))
    run(printer, "M862.1", T=1, P=0.4)
    printer.send_event(HOST, "end", True)
    check(not nozzles.required, "after it: %s" % (nozzles.required,))
    # ... and a file is as it was
    run(printer, "M862.1", T=0, P=0.6)
    printer.send_event("virtual_sdcard:reset_file")
    check(not nozzles.required, "a file reset: %s" % (nozzles.required,))

# The nozzles with the real print job of the tool changer
# (print_job_test.py), prints of files and of a host: tool 0 hardened,
# tool 1 not
class JobMachine(print_job_test.Machine):
    def __init__(self):
        self.fake = FakePrinter()
        print_job_test.Machine.__init__(self)
        self.changer.tool_mapping = None
        self.fake.objects['indx_toolchanger'] = self.changer
        self.nozzles = indx_nozzles.IndxNozzles(FakeConfig(self.fake))
        run(self.fake, "SET_NOZZLE", TOOL=0, HARDENED=1, KEEP_OFFSET=1)
    def send_event(self, event, *params):
        self.fake.send_event(event, *params)
    # What a print asks of tool 0: a hardened nozzle
    def asks(self):
        run(self.fake, "M862.1", T=0, P=0.4, A=1)
    # A file is loaded (M23), begins and is over
    def loads(self):
        self.objects['print_stats'].state = "standby"
        self.send_event("virtual_sdcard:reset_file")
    def file_starts(self):
        self.objects['print_stats'].start()
        self.objects['idle_timeout'].state = "Printing"
    def file_ends(self):
        self.objects['print_stats'].state = "complete"
    # The print of a host that did not say so is seen by its moves...
    def seen(self):
        self.host_streams()
        self.poll()
        check(self.look()[1:] == ("host", "printing"),
              "the host's print is not seen: %s" % (self.look(),))
    # ... and is over: the heaters off, the printer idle
    def host_stops(self):
        self.nozzle.target = 0.
        self.stops()
    # Whether tool 1 may take over from tool 0
    def expect(self, joins, what):
        check(self.nozzles.check_join(0, 0, 1) == joins,
              "%s: a join to tool 1 is %s (%s)" % (
                  what, "declined" if joins else "not declined",
                  self.nozzles.required))

# What a file asked is not asked of the print that a host streams after
# it (#308), whether the host says that it begins or not, and whether the
# end of the file was seen before it or not
def test_file_then_host():
    for polled in (True, False):
        for marked in (False, True):
            for asks in (False, True):
                what = "after a file (%s, %s, %s)" % (
                    "polled" if polled else "at once",
                    "announced" if marked else "seen by its moves",
                    "M862.1" if asks else "no M862.1")
                m = JobMachine()
                m.loads()
                m.file_starts()
                m.asks()
                m.poll()
                m.expect(False, "the file")
                m.file_ends()
                if polled:
                    m.poll()
                if marked:
                    m.host_print('start')
                # (its start g-code, before its first moves)
                if asks:
                    m.asks()
                m.seen()
                m.expect(not asks, "a host's print " + what)
                m.poll()
                m.expect(not asks, "the same print " + what)

# What a host asked is not asked of the file after it
def test_host_then_file():
    for marked in (False, True):
        m = JobMachine()
        if marked:
            m.host_print('start')
        m.asks()
        m.seen()
        m.expect(False, "a host's print")
        if marked:
            m.host_print('end')
        m.host_stops()
        m.poll()
        m.loads()
        m.file_starts()
        m.poll()
        m.expect(True, "a file after a host's print")

# Two files, the second one at once
def test_file_then_file():
    for asks in (False, True):
        m = JobMachine()
        m.loads()
        m.file_starts()
        m.asks()
        m.file_ends()
        m.loads()
        m.file_starts()
        if asks:
            m.asks()
        m.poll()
        m.expect(not asks, "the second file")
        m.file_ends()
        m.poll()
        m.expect(True, "after the second file")

# Two prints of a host.  The start g-code of the second one comes before
# the first one was seen to be over.
def test_host_then_host():
    for marked in (False, True):
        for asks in (False, True):
            m = JobMachine()
            if marked:
                m.host_print('start')
            m.asks()
            m.seen()
            if marked:
                m.host_print('end')
            m.host_stops()
            if marked:
                m.host_print('start')
            if asks:
                m.asks()
            m.poll()
            m.nozzle.target = 215.
            m.seen()
            check(m.look()[0] == 2, "not two prints: %s" % (m.look(),))
            m.expect(not asks, "the host's second print")

# A host that hands its print to the SD card (HOST_PRINT STATE=start, M23,
# M24): what it asked before is asked of the file.  It is that file's
# then: also when the host says that its print is over while the file
# prints, and not of a second file of the same print of the host.
def test_handoff():
    # (what is left of a file before it is not)
    m = JobMachine()
    m.loads()
    m.file_starts()
    m.asks()
    m.file_ends()
    m.host_print('start')
    m.loads()
    m.file_starts()
    m.poll()
    m.expect(True, "the hand-off after another file")
    for host_ends in (False, True):
        m = JobMachine()
        m.host_print('start')
        m.asks()
        m.loads()
        m.expect(False, "the file is loaded")
        m.file_starts()
        m.poll()
        check(m.look() == (2, "file", "printing"), "no hand-off: %s"
              % (m.look(),))
        m.expect(False, "the file that a host handed over")
        if host_ends:
            m.host_print('end')
            m.poll()
            m.expect(False, "the file after the end of the host's print")
        m.file_ends()
        m.loads()
        m.file_starts()
        m.poll()
        m.expect(True, "the next file")

# M862.1 of the start g-code of a print that its host did not announce,
# before anything of it is seen: kept when the print is seen, by its moves
# or by the host's first word on it, which is a pause
def test_before_host_seen():
    m = JobMachine()
    m.poll()
    m.asks()
    for i in range(3):
        m.poll()
    m.host_streams(5)
    m.poll()
    check(m.look()[2] == "none", "seen too early: %s" % (m.look(),))
    m.expect(False, "before the print is seen")
    m.seen()
    m.expect(False, "once it is seen")
    m = JobMachine()
    m.asks()
    m.host_streams(5)
    m.host_print('pause')
    check(m.look() == (1, "host", "paused"), "no pause: %s" % (m.look(),))
    m.expect(False, "a print that its host pauses first")
    m.host_print('end')
    m.expect(True, "after its end")

# HOST_PRINT while a file prints or is paused is about no print of its own:
# what the file asked stays (#379).  Without it, or once the file is over,
# a host that says that it begins starts with nothing.
def test_host_marks_in_file():
    for paused in (False, True):
        for states in (('start',), ('end',), ('start', 'end'),
                       ('start', 'start'), ('pause', 'end')):
            what = "%s in a %s file" % (", ".join(states),
                                        "paused" if paused else "printing")
            m = JobMachine()
            m.loads()
            m.file_starts()
            m.asks()
            if paused:
                m.objects['print_stats'].state = "paused"
            for state in states:
                m.host_print(state)
                m.expect(False, what)
            m.poll()
            check(m.look()[1] == "file", "no file any more: %s, %s"
                  % (what, m.look()))
            m.expect(False, "later, " + what)
            m.file_ends()
            m.poll()
            m.expect(True, "the end of the file, " + what)
            # What a host asks after its next start is its own
            m.host_print('start')
            m.asks()
            m.host_print('start')
            m.expect(True, "the next start, " + what)

# A requirement of M862.1 that is refused is none (#378): what was asked
# before stays, and with it whether a tool may take over
def test_refused_requirement():
    def make_stale():
        printer, nozzles, changer = make({'stale_offsets': 'error'})
        run(printer, "SET_NOZZLE", TOOL=0, HARDENED=1)
        return printer, nozzles
    # The nozzle: nothing was asked before, then something
    printer, nozzles, changer = make()
    fails(printer, "M862.1", "nozzle mismatch", T=0, P=0.6)
    check(nozzles.required == {} and nozzles.check_join(0, 0, 1),
          "a refused M862.1 is remembered: %s" % (nozzles.required,))
    run(printer, "M862.1", T=0, P=0.4)
    for params in ({'P': 0.6}, {'P': 0.4, 'A': 1}, {'F': 1}):
        fails(printer, "M862.1", "nozzle mismatch", T=0, **params)
        check(nozzles.required == {0: (0.4, False, False)}
              and nozzles.check_join(0, 0, 1),
              "a refused M862.1 (%s) is remembered: %s"
              % (params, nozzles.required))
    # The offsets of its nozzle
    printer, nozzles = make_stale()
    fails(printer, "M862.1", "Tool 0", T=0, P=0.4, A=1)
    check(nozzles.required == {}, "one of a tool that was not measured is"
          " remembered: %s" % (nozzles.required,))
    # What is out of range, and a tool that there is not
    printer, nozzles, changer = make()
    run(printer, "M862.1", T=0, P=0.4)
    for params in ({'T': 0, 'P': 0.}, {'T': 0, 'P': 0.6, 'F': 2},
                   {'T': 9, 'P': 0.4}):
        fails(printer, "M862.1", "", **params)
    # ... and a question changes nothing
    run(printer, "M862.1", T=0, Q="")
    run(printer, "M862.1", T=0, P=0.6, Q="")
    check(nozzles.required == {0: (0.4, False, False)},
          "after a query: %s" % (nozzles.required,))
    # One that is only warned of is what the print goes on with
    for options in ({'check': 'warn'}, {'check': 'off'}):
        printer, nozzles, changer = make(options)
        out = run(printer, "M862.1", T=0, P=0.6)
        check(("mismatch" in out) == (options['check'] == 'warn')
              and nozzles.required == {0: (0.6, False, False)},
              "with %s: '%s', %s" % (options, out, nozzles.required))
    # A line that did not come from the file that prints: the last one
    # that passed holds, whoever sent it
    m = JobMachine()
    m.loads()
    m.file_starts()
    m.asks()
    try:
        run(m.fake, "M862.1", T=0, P=0.6)
    except CommandError:
        pass
    m.expect(False, "the file, after a line that was refused")
    run(m.fake, "M862.1", T=0, P=0.4)
    m.expect(True, "the file, after a line that passed")

if __name__ == "__main__":
    for test in (test_defaults, test_set_nozzle, test_stale,
                 test_sensor_moved, test_not_saved, test_file_check,
                 test_reference,
                 test_stale_tools, test_not_a_number, test_host_prints,
                 test_file_then_host, test_host_then_file,
                 test_file_then_file, test_host_then_host, test_handoff,
                 test_before_host_seen, test_host_marks_in_file,
                 test_refused_requirement):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")
