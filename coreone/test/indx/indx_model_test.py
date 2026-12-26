#!/usr/bin/env python3
# The printer model (klippy/extras/indx_model.py): its options, M862.3
# and M862.2, and the numbers of the Core One that the macros had before
# they took them from there, with the moves of a pause to one of them; and
# the chamber correction with the two numbers that Prusa's firmware has
# per printer
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_model, chamber_cooling
# (Mainsail's PAUSE, client.cfg and M600, run by a stand-in for klippy)
import calibration_buttons_test as harness
import sd_error_cancel_test as pause_test

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class ConfigError(Exception):
    pass

class FakeGcode:
    def __init__(self):
        self.commands = {}
    def register_command(self, cmd, func, desc=None):
        check(cmd not in self.commands, "%s registered twice" % (cmd,))
        self.commands[cmd] = func

class FakePrinter:
    def __init__(self):
        self.gcode = FakeGcode()
    def lookup_object(self, name, default=None):
        check(name == 'gcode', "looked up %s" % (name,))
        return self.gcode

class FakeConfig:
    error = ConfigError
    def __init__(self, options):
        self.printer = FakePrinter()
        self.options = options
    def get_printer(self):
        return self.printer
    def get_name(self):
        return "indx_model"
    def getchoice(self, name, choices, default):
        value = self.options.get(name, default)
        if value not in choices:
            raise ConfigError("%s: %s is no choice" % (name, value))
        return choices[value]
    def getfloat(self, name, default):
        return float(self.options.get(name, default))
    def getfloatlist(self, name, default, count):
        if name not in self.options:
            return default
        values = [float(v) for v in self.options[name].split(',')]
        if len(values) != count:
            raise ConfigError("%s: %d values" % (name, count))
        return values

# (the handlers read the line as it was written)
class FakeGcmd:
    def __init__(self, line):
        self.line = line
        self.messages = []
    def get_commandline(self):
        return self.line
    def respond_info(self, msg, log=True):
        self.messages.append(msg)

def run(model, line):
    gcmd = FakeGcmd(line)
    command = re.search(r'M862\.\d', line.upper()).group(0)
    model.printer.gcode.commands[command](gcmd)
    return gcmd.messages

def test_defaults():
    model = indx_model.load_config(FakeConfig({}))
    status = model.get_status(0.)
    check(status['model'] == 'coreone' and status['name'] == "COREONEINDX"
          and status['code'] == 360, "a Core One by default: %s" % (status,))
    # (what the macros had as numbers of their own)
    check(status['bed_center'] == [125., 105.]
          and status['pause_park'] == [125., 190.]
          and status['end_park'] == [242., 205.]
          and status['screen_area'] == {'x': [5., 240.], 'y': [10., 200.],
                                        'z': [2., 265.]}
          and status['screen_in_bin'] == [249.5, 50.]
          and status['screen_bin_wall_x'] == 245., "the places: %s"
          % (status,))
    check(sorted(model.printer.gcode.commands) == ['M862.2', 'M862.3'],
          "the commands")
    print("ok   the defaults")

def test_options():
    model = indx_model.load_config(FakeConfig({
        'model': 'coreone', 'bed_center': "150, 137",
        'screen_area_x': "5, 290", 'screen_bin_wall_x': "295"}))
    status = model.get_status(0.)
    check(status['bed_center'] == [150., 137.]
          and status['screen_area']['x'] == [5., 290.]
          and status['screen_area']['y'] == [10., 200.]
          and status['screen_bin_wall_x'] == 295., "options: %s" % (status,))
    try:
        indx_model.load_config(FakeConfig({'model': 'coreone_l'}))
        check(False, "a Core One L is taken")
    except ConfigError as e:
        check("isn't supported yet" in str(e), "why the L is refused: %s"
              % (e,))
    try:
        indx_model.load_config(FakeConfig({'model': 'mk4'}))
        check(False, "a printer that is not known is taken")
    except ConfigError:
        pass
    print("ok   the options")

# Every pause moves the head to pause_park: only a place over the bed is
# taken, inside of screen_area_x and screen_area_y or on their edges
def test_pause_park_area():
    wide = {'screen_area_x': "5, 290"}
    for value, options in (("110, 175", {}), ("5, 10", {}), ("240, 200", {}),
                           ("5, 200", {}), ("240, 10", {}),
                           ("290, 190", wide)):
        model = indx_model.load_config(FakeConfig(
            dict(options, pause_park=value)))
        check(model.get_status(0.)['pause_park']
              == [float(v) for v in value.split(',')],
              "pause_park %s: %s" % (value, model.get_status(0.)))
    for value, options, area in (
            ("4.9, 190", {}, "5, 240"), ("240.1, 190", {}, "5, 240"),
            ("125, 9.9", {}, "5, 240"), ("125, 200.1", {}, "5, 240"),
            ("250, 2", {}, "5, 240"), ("nan, 190", {}, "5, 240"),
            ("290.1, 190", wide, "5, 290")):
        try:
            indx_model.load_config(FakeConfig(
                dict(options, pause_park=value)))
        except ConfigError as e:
            check("pause_park %s " % (value,) in str(e)
                  and "screen_area_x %s and screen_area_y 10, 200" % (area,)
                  in str(e), "why pause_park %s is refused: %s" % (value, e))
            continue
        check(False, "pause_park %s is taken" % (value,))
    print("ok   the area of pause_park")

def test_m862():
    model = indx_model.load_config(FakeConfig({}))
    check(run(model, 'M862.3 Q') == ['M862.3 P "COREONEINDX"'], "M862.3 Q")
    check(run(model, 'm862.2 q') == ['M862.2 P 360'], "M862.2 Q")
    # (as Prusa's profiles write it, and as by hand)
    for line in ('M862.3 P "COREONEINDX"', 'M862.3 P"COREONEINDX"',
                 'M862.3 PCOREONEINDX', 'M862.3 P "COREONEINDX" ; printer',
                 'N12 M862.3 P "COREONEINDX"'):
        check(run(model, line) == [], line)
    check(run(model, 'M862.2 P360') == [] and run(model, 'M862.2 P 360') == [],
          "M862.2 P360")
    check(run(model, 'M862.3') == [] and run(model, 'M862.2') == [],
          "without P")
    for line, what in (
            ('M862.3 P "COREONEL-INDX"', "COREONEL-INDX"),
            ('M862.3 P"COREONE"', "COREONE"),
            ('M862.3 P "coreoneindx"', "coreoneindx"),
            ('M862.2 P370', "code 370"),
            ('M862.2 Px', "code x")):
        msgs = run(model, line)
        check(len(msgs) == 1 and ("(%s)" % (what,)) in msgs[0]
              and "CORE One INDX" in msgs[0] and "will run anyway" in msgs[0],
              "%s: %s" % (line, msgs))
    print("ok   M862.3 and M862.2")

# A line as a host sends it: its number before it, the checksum of all of
# it behind it
def numbered(number, line):
    line = "N%d %s" % (number, line)
    checksum = 0
    for c in line:
        checksum ^= ord(c)
    return "%s*%d" % (line, checksum)

# The checksum is no part of the name or of the number (#310)
def test_m862_checksum():
    model = indx_model.load_config(FakeConfig({}))
    check(numbered(12, "M862.2 P360") == "N12 M862.2 P360*69"
          and numbered(13, "M862.3 PCOREONEINDX")
          == "N13 M862.3 PCOREONEINDX*52", "the checksum of the test")
    for line in ("M862.2 P360", "M862.2 P 360", "M862.2 P360 ",
                 "m862.2 p360", "M862.2", "M862.2 P360 ; printer",
                 "M862.3 PCOREONEINDX", 'M862.3 P"COREONEINDX"',
                 'M862.3 P "COREONEINDX"', 'M862.3 P"COREONEINDX',
                 "M862.3 PCOREONEINDX ; printer", "M862.3"):
        for sent in (numbered(12, line), numbered(12, line) + " ; printer"):
            check(run(model, sent) == [], "%s: %s" % (sent, run(model, sent)))
    check(run(model, numbered(1, "M862.3 Q")) == ['M862.3 P "COREONEINDX"']
          and run(model, numbered(1, "M862.2 Q")) == ["M862.2 P 360"],
          "Q with a checksum")
    for line, what in (
            (numbered(12, "M862.2 P370"), "code 370"),
            (numbered(12, "M862.2 P360x"), "code 360x"),
            (numbered(13, "M862.3 PCOREONE"), "COREONE"),
            (numbered(14, 'M862.3 P"COREONEL-INDX"'), "COREONEL-INDX"),
            (numbered(14, 'M862.3 P"COREONE*5"'), "COREONE*5"),
            # (klippy takes it for a checksum in a numbered line only)
            ("M862.3 PCOREONEINDX*52", "COREONEINDX*52")):
        msgs = run(model, line)
        check(len(msgs) == 1 and ("(%s)" % (what,)) in msgs[0],
              "%s: %s" % (line, msgs))
    print("ok   M862.3 and M862.2 with a checksum")

# The macros take these places from printer.indx_model, and no number of
# the Core One is left in them where one was
def test_macros():
    macro_dir = os.path.join(REPO_DIR, "coreone", "macros")
    text = ""
    for name in sorted(os.listdir(macro_dir)):
        if name.endswith(".cfg"):
            with open(os.path.join(macro_dir, name)) as f:
                text += f.read()
    for pattern in (r'G1 X125 Y105', r'G1 X125 Y190', r'G1 X242 Y205',
                    r'\{125 \+', r"'x': \(5, 240\)", r'pos\.x > 249\.5',
                    r'd\.x > 245', r'pos\.x <= 240'):
        check(re.search(pattern, text) is None,
              "a number of the Core One in the macros: %s" % (pattern,))
    for name in ('bed_center', 'pause_park', 'end_park', 'screen_area',
                 'screen_in_bin', 'screen_bin_wall_x'):
        check(name in text, "the macros do not use %s" % (name,))
    print("ok   the macros")

# The macros of a pause with [indx_model] of these options, and with these
# variables of a _CLIENT_VARIABLE in printer.cfg.  The G1 move the head.
# started: what runs by itself after the start has run.
class PausePrinter(pause_test.Macros):
    def __init__(self, machine, options, client, started=True):
        pause_test.Macros.__init__(self, machine)
        self.on["G1"] = self._move
        model = indx_model.load_config(FakeConfig(options))
        self.status['indx_model'] = harness.Status(model.get_status(0.))
        self.status["gcode_macro _CLIENT_VARIABLE"].update(client)
        if started:
            self.run(self.macros.get("DELAYED _PAUSE_PARK_START", ""))
        self.at = None
    def _move(self, printer):
        # (klippy passes over an "XNone": nothing moves)
        words = dict(re.findall(r' ([XY])(-?[\d.]+)', self.ran[-1]))
        if words:
            self.at = (float(words['X']), float(words['Y']))
            move = self.status['gcode_move']
            move['gcode_position'] = move.gcode_position._replace(
                x=self.at[0], y=self.at[1])
    # A print that runs this
    def in_print(self, script):
        gcode = self.m.gcode
        gcode.on_line = lambda line: line == "G1 X2" and self.run(script)
        self.m.start("good.gcode")
        gcode.on_line = None
        check(self.m.stats.state == 'paused' and self.m.pr.is_paused,
              "%s in a print: %s" % (script, self.m.stats.state))
    # The rest of a filament change: where the head is at the RESUME
    def finish_change(self):
        pause = self.status["gcode_macro M600"].pause
        self.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (pause,))
        places = []
        self.on["RESUME_BASE"] = lambda p: places.append(self.at)
        self.at = None
        self.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (pause,))
        check(len(places) == 1, "the RESUME of a change: %s" % (places,))
        return places[0]

# PAUSE and M600 park at pause_park, also a change whose nozzle somebody
# had taken into the waste bin in the pause; a place in a _CLIENT_VARIABLE
# of printer.cfg goes before it, X and Y each by itself (#309)
def test_pause_park():
    park = {'pause_park': "110, 175"}
    for options, client, place in (
            ({}, {}, (125., 190.)), (park, {}, (110., 175.)),
            (park, {'custom_park_x': 100., 'custom_park_y': 150.},
             (100., 150.)),
            (park, {'custom_park_y': 190.}, (110., 190.)),
            (park, {'custom_park_x': 0.}, (0., 175.))):
        what = "%s, %s" % (options, client)
        with tempfile.TemporaryDirectory() as sd_dir:
            with open(os.path.join(sd_dir, "good.gcode"), "w") as f:
                f.write("G1 X2\nG1 X3\n")
            make = lambda: PausePrinter(pause_test.Machine(sd_dir), options,
                                        client)
            p = make()
            p.in_print("PAUSE")
            check(p.at == place, "%s: PAUSE parks at %s" % (what, p.at))
            # (somebody purges by hand, and changes the filament then)
            p.run("G12 S90")
            p.run("M600")
            check(p.finish_change() == place, "%s: a change with the nozzle"
                  " in the waste bin ends at %s" % (what, p.at))
            p = make()
            p.in_print("M600")
            change = p.status["gcode_macro M600"]
            check((change.x, change.y) == place, "%s: M600 parks at %s"
                  % (what, (change.x, change.y)))
            check(p.finish_change() == place, "%s: M600 ends at %s"
                  % (what, p.at))
            # A cancel that parks (park_at_cancel) goes there as well
            p = make()
            p.status["gcode_macro _CLIENT_VARIABLE"]['park_at_cancel'] = True
            p.run("CANCEL_PRINT")
            check(p.at == place, "%s: CANCEL_PRINT parks at %s"
                  % (what, p.at))
            # A pause that comes before the place was filled in after the
            # start, or when that has failed, parks there too
            p = PausePrinter(pause_test.Machine(sd_dir), options, client,
                             started=False)
            p.in_print("PAUSE")
            check(p.at == place, "%s: PAUSE right after the start parks at"
                  " %s" % (what, p.at))
            # (M600 with a user_pause_macro that fills nothing in)
            p.status["gcode_macro _CLIENT_VARIABLE"].update(
                {'custom_park_x': None, 'custom_park_y': None}, **client)
            p.run("G12 S90")
            p.run("M600")
            check(p.finish_change() == place, "%s: a change with no place"
                  " filled in ends at %s" % (what, p.at))
    print("ok   the place of a pause")

def test_chamber_correction():
    corrected = chamber_cooling.corrected_temperature
    check(corrected(35., 60.) == corrected(35., 60., 6., 60.),
          "the Core One's numbers are the default")
    # (Prusa's chamber.cpp for the Core One L: 8 and 65, a stronger
    # correction; this checks the formula takes them, not that they fit)
    core_one, l = corrected(35., 60.), corrected(35., 60., 8., 65.)
    check(35. < core_one < l, "the correction with 8 and 65: %.3f, %.3f"
          % (core_one, l))
    print("ok   the chamber correction")

if __name__ == "__main__":
    test_defaults()
    test_options()
    test_pause_park_area()
    test_m862()
    test_m862_checksum()
    test_macros()
    test_pause_park()
    test_chamber_correction()
    print("PASSED")
