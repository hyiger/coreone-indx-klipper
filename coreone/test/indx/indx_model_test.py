#!/usr/bin/env python3
# The printer model (klippy/extras/indx_model.py): its options, M862.3
# and M862.2, and the numbers of the Core One that the macros had before
# they took them from there; and the chamber correction with the two
# numbers that Prusa's firmware has per printer
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_model, chamber_cooling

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
    command = [w for w in line.split() if w.upper().startswith('M862')][0]
    model.printer.gcode.commands[command.upper()](gcmd)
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
        check("not supported yet" in str(e), "why the L is refused: %s"
              % (e,))
    try:
        indx_model.load_config(FakeConfig({'model': 'mk4'}))
        check(False, "a printer that is not known is taken")
    except ConfigError:
        pass
    print("ok   the options")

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
              and "CORE One INDX" in msgs[0] and "runs anyway" in msgs[0],
              "%s: %s" % (line, msgs))
    print("ok   M862.3 and M862.2")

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
    test_m862()
    test_macros()
    test_chamber_correction()
    print("PASSED")
