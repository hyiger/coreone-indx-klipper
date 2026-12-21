#!/usr/bin/env python3
# Check the numbers of each printer model against the Prusa firmware
# sources: where the docks are, the waste bin, the tool offset sensor,
# the travel and the motors, the chamber, the input shaper, and how
# Prusa's firmware names the printer.
#
# Prusa's headers have these per printer, under PRINTER_IS_PRUSA_COREONE()
# and PRINTER_IS_PRUSA_COREONEL().  Each is put through the C preprocessor
# for one printer (without its own #include lines, with the printer
# configuration in front of it, as the firmware has it), and the values
# are read from what remains.
#
# The Core One's numbers are compared with those of the port: the
# configuration of coreone/config (machine.cfg with what it includes) and
# the defaults in klippy/extras.  A number that the port has from the
# first printer, or for a reason of its own, is listed with that reason
# and not failed; any other difference fails.  The Core One L has no
# configuration in the port yet: its numbers are listed, as the ones that
# such a configuration has to start from.
#
#   prusa_machine_xcheck.py /path/to/Prusa-Firmware-Buddy [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, configparser, math, os, re, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
CONFIG_DIR = os.path.join(REPO_DIR, "coreone", "config")
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import (indx_toolchanger, indx_nozzle_cleaner, indx_tool_offset,
                    chamber_cooling, chamber_protection, indx_model)

# PRINTER_TYPE of printers.h (and of a .bbf); version 10 is INDX
MODELS = {'coreone': 7, 'coreone_l': 8}
CONFIGURATION = {'coreone': "include/marlin/Configuration_COREONE%s.h",
                 'coreone_l': "include/marlin/Configuration_COREONEL%s.h"}
# The options of the build that the headers ask for (ProjectOptions.cmake
# of a printer with INDX): all on but the MMU and the XL's enclosure
OPTIONS_OFF = ['HAS_MMU2', 'XL_ENCLOSURE_SUPPORT']
DOCKS = "lib/Marlin/Marlin/src/module/prusa/indx_dock_position_defaults.hpp"
TOOLCHANGER = "lib/Marlin/Marlin/src/module/prusa/toolchanger_utils.h"
SENSOR = "lib/Marlin/Marlin/src/feature/contactless_offset/clo_config.hpp"
SHAPER = "lib/Marlin/Marlin/src/feature/input_shaper/input_shaper_config.hpp"
CHAMBER = "src/feature/chamber/chamber.cpp"
MODEL_DATA = "include/common/printer_model_data.hpp"
STORE = "src/persistent_stores/store_instances/config_store/store_c_api.cpp"
MACROS = ["lib/Marlin/Marlin/src/core/macros.h",
          "lib/Marlin/Marlin/src/core/drivers.h"]
PRUSA_MODEL = {'coreone': 'coreone_indx', 'coreone_l': 'coreonel_indx'}

def fail(msg):
    raise SystemExit("FAIL " + msg)

class Prusa:
    def __init__(self, prusa_dir, workdir):
        self.dir = prusa_dir
        self.workdir = workdir
        with open(os.path.join(prusa_dir, "include", "printers.h")) as f:
            self.printers = strip(f.read())
        # ENABLED(), EITHER() and the rest of Marlin's
        self.macros = "\n".join(self.read_stripped(m) for m in MACROS)
    def read_stripped(self, path):
        return strip(self.read(path))
    def read(self, path):
        with open(os.path.join(self.dir, path)) as f:
            return f.read()
    # The text of the files for one model, through the preprocessor, and
    # the values of the macros that are asked for (as their expansion)
    def preprocess(self, model, paths, macros=()):
        options = set()
        texts = []
        for path in paths:
            text = self.read(path)
            for line in re.findall(r'(?m)^\s*#\s*(?:el)?if\b.*$', text):
                options.update(re.findall(r'\b([A-Z][A-Z0-9_]*)\(\)', line))
            texts.append(strip(text))
        lines = ["#define PRINTER_TYPE %d" % (MODELS[model],),
                 "#define PRINTER_VERSION 10", self.printers, self.macros]
        for option in sorted(options):
            if not option.startswith("PRINTER_IS_"):
                lines.append("#define %s() %d"
                             % (option, option not in OPTIONS_OFF))
        lines += texts
        lines += ['@@ "%s" @@ %s @@' % (m, m) for m in macros]
        src = os.path.join(self.workdir, "machine_%s.c" % (model,))
        with open(src, "w") as f:
            f.write("\n".join(lines) + "\n")
        out = subprocess.run(["cc", "-E", "-P", "-w", "-x", "c", src],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True)
        if out.returncode:
            fail("the preprocessor on %s: %s" % (paths, out.stderr[-2000:]))
        values = {}
        for m in macros:
            found = re.search(r'@@ "%s" @@ (.*?) @@' % (m,), out.stdout,
                              re.S)
            if found is None:
                fail("%s: no %s" % (model, m))
            values[m] = found.group(1).strip()
        return out.stdout, values
    def configuration(self, model, macros):
        paths = [CONFIGURATION[model] % ("",), CONFIGURATION[model] % ("_adv",)]
        return self.preprocess(model, paths, macros)[1]

# A file without its #include lines (the firmware's headers are not here)
# and without what would stop the preprocessor
def strip(text):
    return "\n".join(
        l for l in text.split("\n")
        if not re.match(r'\s*#\s*(include|pragma|error|warning)\b', l))

# A C expression of numbers as a value: a number, or a list of them
def number(expr, what):
    expr = re.sub(r'(?<=[0-9.])f\b', '', expr.strip())
    expr = expr.replace('{', '[').replace('}', ']')
    if re.search(r'[A-Za-z_]', expr):
        fail("%s is no number: %s" % (what, expr))
    try:
        return eval(expr, {"__builtins__": {}})
    except Exception as e:
        fail("%s: %s (%s)" % (what, expr, e))

def constexpr(text, name, what):
    m = re.search(r'\b%s\s*=\s*([^;]+);' % (name,), text)
    if m is None:
        fail("%s: no %s" % (what, name))
    return number(m.group(1), "%s %s" % (what, name))

# Prusa's numbers of one model
def prusa_values(prusa, model):
    res = {}
    macros = ["X_MIN_POS", "X_MAX_POS", "Y_MIN_POS", "Y_MAX_POS",
              "X_BED_SIZE", "Y_BED_SIZE", "Z_SIZE", "DEFAULT_Z_MAX_POS",
              "DEFAULT_MAX_FEEDRATE", "DEFAULT_MAX_ACCELERATION",
              "HWLIMIT_STEALTH_MAX_FEEDRATE",
              "HWLIMIT_STEALTH_MAX_ACCELERATION",
              "HOMING_FEEDRATE_Z", "X_CURRENT", "Y_CURRENT", "Z_CURRENT",
              "X_MICROSTEPS", "Y_MICROSTEPS", "Z_MICROSTEPS",
              "AXIS_STEPS_PER_UNIT_2GT_XY", "AXIS_STEPS_PER_UNIT_15GT_XY",
              "DEFAULT_AXIS_STEPS_PER_UNIT_Z",
              "X_NOZZLE_CLEANER_ORIGIN", "Y_NOZZLE_CLEANER_ORIGIN"]
    values = prusa.configuration(model, macros)
    conf = {m: number(v, "%s %s" % (model, m)) for m, v in values.items()}
    res['x_range'] = [conf['X_MIN_POS'], conf['X_MAX_POS']]
    res['y_range'] = [conf['Y_MIN_POS'], conf['Y_MAX_POS']]
    res['bed'] = [conf['X_BED_SIZE'], conf['Y_BED_SIZE']]
    res['z_max'] = conf['DEFAULT_Z_MAX_POS']
    res['z_size'] = conf['Z_SIZE']
    feedrate, accel = conf['DEFAULT_MAX_FEEDRATE'], conf['DEFAULT_MAX_ACCELERATION']
    check(feedrate[0] == feedrate[1] and accel[0] == accel[1],
          "%s: X and Y have other limits" % (model,))
    res['xy_max_velocity'], res['z_max_velocity'] = feedrate[0], feedrate[2]
    res['xy_max_accel'], res['z_max_accel'] = accel[0], accel[2]
    # (Z in stealth mode, where Prusa's firmware runs it slower)
    res['z_stealth_velocity'] = conf['HWLIMIT_STEALTH_MAX_FEEDRATE'][2]
    res['z_stealth_accel'] = conf['HWLIMIT_STEALTH_MAX_ACCELERATION'][2]
    res['z_homing_speed'] = conf['HOMING_FEEDRATE_Z'] / 60.
    res['xy_current'] = [conf['X_CURRENT'] / 1000., conf['Y_CURRENT'] / 1000.]
    res['z_current'] = conf['Z_CURRENT'] / 1000.
    res['xy_microsteps'] = [conf['X_MICROSTEPS'], conf['Y_MICROSTEPS']]
    # (full steps of the motor per mm: Marlin counts microsteps.  X and Y
    # depend on the belts, which Prusa's firmware has as a setting: the
    # port's are the 1.5GT ones)
    res['xy_full_steps_per_mm'] = (conf['AXIS_STEPS_PER_UNIT_15GT_XY']
                                   / conf['X_MICROSTEPS'])
    res['xy_full_steps_per_mm_2gt'] = (conf['AXIS_STEPS_PER_UNIT_2GT_XY']
                                       / conf['X_MICROSTEPS'])
    res['z_full_steps_per_mm'] = (conf['DEFAULT_AXIS_STEPS_PER_UNIT_Z']
                                  / conf['Z_MICROSTEPS'])
    res['cleaner_origin'] = [conf['X_NOZZLE_CLEANER_ORIGIN'],
                             conf['Y_NOZZLE_CLEANER_ORIGIN']]
    # The motors of X and Y: a Core One has 0.9 degree ones
    # (store_c_api.cpp, has_400step_xy_motors), a Core One L does not
    pre, _ = prusa.preprocess(model, [STORE])
    found = re.search(r'has_400step_xy_motors\(\)\s*\{(.*?)\n\}', pre, re.S)
    if found is None:
        fail("store_c_api.cpp: no has_400step_xy_motors()")
    res['xy_full_steps'] = 400 if re.search(r'return\s+true', found.group(1)) \
        else 200
    # Docks, and the head in front of them
    pre, _ = prusa.preprocess(model, [DOCKS])
    res['dock_x'] = number(re.search(r'x_mm\s*=\s*(\{[^}]*\})', pre).group(1),
                           "dock x")
    res['dock_y'] = constexpr(pre, "y_mm", "dock")
    pre, _ = prusa.preprocess(model, [CONFIGURATION[model] % ("",),
                                      TOOLCHANGER])
    res['safe_y_offset'] = constexpr(pre, "DOCK_SAFE_Y_OFFSET", "toolchanger")
    res['unlock_y_offset'] = constexpr(pre, "DOCK_UNLOCK_Y_OFFSET",
                                       "toolchanger")
    # The tool offset sensor
    pre, _ = prusa.preprocess(model, [CONFIGURATION[model] % ("",),
                                      CONFIGURATION[model] % ("_adv",),
                                      SENSOR])
    res['sensor'] = number(constexpr_text(pre, "default_sensor_position"),
                           "sensor")
    # The input shaper
    pre, _ = prusa.preprocess(model, [SHAPER])
    shaper = []
    for name in ("axis_x_default", "axis_y_default"):
        block = re.search(r'\b%s\s*\{(.*?)\};' % (name,), pre, re.S)
        if block is None:
            fail("input_shaper_config.hpp: no %s" % (name,))
        shaper.append((re.search(r'\.type = Type::(\w+)', block.group(1))
                       .group(1),
                       number(re.search(r'\.frequency = ([0-9.f]+)',
                                        block.group(1)).group(1), name)))
    res['shaper'] = shaper
    # The chamber: its highest temperature (the fans run at full power
    # from there, the print stops 5 above), the most a target may be,
    # and the gain of the correction under a hot bed
    pre, _ = prusa.preprocess(model, [CHAMBER])
    maxtemp = constexpr(pre, "chamber_maxtemp", "chamber")
    margin = constexpr(pre, "chamber_maxtemp_safety_margin", "chamber")
    gain = re.findall(r'offset = ([0-9.]+)f? / \(\(bed_max', pre)
    if len(gain) != 1:
        fail("chamber.cpp: the gain of the correction is %s" % (gain,))
    res['chamber'] = {'max': maxtemp, 'max_target': maxtemp - margin,
                      'gain': number(gain[0], "chamber gain")}
    # How the firmware names the printer
    text = prusa.read(MODEL_DATA)
    block = re.search(r'\.model = PrinterModel::%s,(.*?)\n\s*\},'
                      % (PRUSA_MODEL[model],), text, re.S)
    if block is None:
        fail("printer_model_data.hpp: no %s" % (PRUSA_MODEL[model],))
    block = block.group(1)
    res['name'] = re.search(r'\.id_str = "([^"]*)"', block).group(1)
    res['code'] = int(re.search(r'\.gcode_check_code = (\d+)', block)
                      .group(1))
    res['printer_type'] = int(re.search(r'\.version = \{ (\d+),', block)
                              .group(1))
    return res

def constexpr_text(text, name):
    m = re.search(r'\b%s\s*=\s*(\{[^;]*\})\s*;' % (name,), text)
    if m is None:
        fail("no %s" % (name,))
    return m.group(1)

# The configuration of a model, as klippy merges it: the includes first,
# then what the file adds
def read_config(name, config=None):
    if config is None:
        config = configparser.RawConfigParser(
            strict=False, inline_comment_prefixes=("#", ";"))
    path = os.path.join(CONFIG_DIR, name)
    with open(path) as f:
        text = f.read()
    for inc in re.findall(r'(?m)^\[include ([^\]]+)\]', text):
        read_config(inc, config)
    text = re.sub(r'(?m)^\[include [^\]]+\]\n', '', text)
    config.read_string(text, path)
    return config

def port_values(config_name):
    config = read_config(config_name)
    def getf(section, option, default=None):
        if not config.has_option(section, option):
            return default
        return float(config.get(section, option))
    res = {}
    res['x_range'] = [getf('stepper_x', 'position_min'),
                      getf('stepper_x', 'position_max')]
    res['y_range'] = [getf('stepper_y', 'position_min'),
                      getf('stepper_y', 'position_max')]
    res['z_max'] = getf('stepper_z', 'position_max')
    res['xy_max_velocity'] = getf('printer', 'max_velocity')
    res['z_max_velocity'] = getf('printer', 'max_z_velocity')
    res['xy_max_accel'] = getf('printer', 'max_accel')
    res['z_max_accel'] = getf('printer', 'max_z_accel')
    res['z_homing_speed'] = getf('stepper_z', 'homing_speed')
    res['xy_current'] = [getf('tmc2130 stepper_x', 'run_current'),
                         getf('tmc2130 stepper_y', 'run_current')]
    res['z_current'] = getf('tmc2130 stepper_z', 'run_current')
    res['xy_microsteps'] = [getf('stepper_x', 'microsteps'),
                            getf('stepper_y', 'microsteps')]
    res['xy_full_steps'] = getf('stepper_x', 'full_steps_per_rotation', 200.)
    steps = [getf(s, 'full_steps_per_rotation', 200.)
             / getf(s, 'rotation_distance')
             for s in ('stepper_x', 'stepper_y', 'stepper_z')]
    check(abs(steps[0] - steps[1]) < 1e-6, "X and Y step differently")
    res['xy_full_steps_per_mm'] = steps[0]
    res['z_full_steps_per_mm'] = steps[2]
    check(res['xy_full_steps'] == getf('stepper_y', 'full_steps_per_rotation',
                                       200.), "X and Y have other motors")
    res['dock_x'] = list(indx_toolchanger.DEFAULT_DOCK_X)
    res['dock_y'] = indx_toolchanger.DEFAULT_DOCK_Y
    res['safe_y_offset'] = indx_toolchanger.DEFAULT_SAFE_Y_OFFSET
    res['unlock_y_offset'] = indx_toolchanger.DEFAULT_UNLOCK_Y_OFFSET
    res['cleaner_origin'] = list(indx_nozzle_cleaner.DEFAULT_ORIGIN)
    res['sensor'] = list(indx_tool_offset.DEFAULT_SENSOR_POSITION)
    res['chamber'] = {'max': chamber_protection.DEFAULT_OVERHEATING_TEMP,
                      'max_target': chamber_cooling.DEFAULT_MAX_TARGET,
                      'gain': chamber_cooling.CORRECTION_GAIN}
    check(chamber_cooling.CORRECTION_CHAMBER_MAX
          == chamber_protection.DEFAULT_OVERHEATING_TEMP,
          "the chamber's highest temperature: %s in the correction, %s in"
          " the protection" % (chamber_cooling.CORRECTION_CHAMBER_MAX,
                               chamber_protection.DEFAULT_OVERHEATING_TEMP))
    with open(os.path.join(CONFIG_DIR, "printer.cfg")) as f:
        printer = configparser.RawConfigParser(
            strict=False, inline_comment_prefixes=("#", ";"))
        printer.read_string(f.read())
    res['shaper'] = [(printer.get('input_shaper', 'shaper_type_' + a),
                      float(printer.get('input_shaper', 'shaper_freq_' + a)))
                     for a in 'xy']
    res['bed'] = None
    res['z_size'] = None
    return res, config

def check(cond, what):
    if not cond:
        fail(what)

# Where the port's Core One differs from Prusa's, and what is known of
# why (machine.cfg).  Only these may differ; they are listed each time.
CORE_ONE_DIFFERS = {
    'xy_max_accel': "what the slicer profile asks for at most"
                    " (machine.cfg)",
    # (these two: checked to be Prusa's limits in stealth mode)
    'z_max_velocity': "Prusa's limit of Z in stealth mode"
                      " (HWLIMIT_STEALTH_MAX_FEEDRATE); the port's choice on"
                      " the first printer",
    'z_max_accel': "Prusa's limit of Z in stealth mode"
                   " (HWLIMIT_STEALTH_MAX_ACCELERATION); the port's choice on"
                   " the first printer",
    'xy_microsteps': "the port steps X and Y at 16 microsteps, Prusa's"
                     " firmware at 8 (X_MICROSTEPS, Configuration_COREONE"
                     "_adv.h); the steps per mm are the same",
    'z_homing_speed': "the first approach of the nozzle to the sheet, from"
                      " the force measured with the load cell on the first"
                      " printer (machine.cfg)",
    'z_max': "the port's own, 5 mm short of Prusa's; why is not written"
             " down",
}
# (what is no number of the port: Prusa's only, for the record)
PRUSA_ONLY = ['bed', 'z_size', 'xy_full_steps_per_mm_2gt',
              'z_stealth_velocity', 'z_stealth_accel']

def same(a, b):
    if isinstance(a, (list, tuple)):
        return (isinstance(b, (list, tuple)) and len(a) == len(b)
                and all(same(x, y) for x, y in zip(a, b)))
    if isinstance(a, dict):
        return (isinstance(b, dict) and sorted(a) == sorted(b)
                and all(same(a[k], b[k]) for k in a))
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return abs(a - b) < 1e-4

def show(v):
    if isinstance(v, float):
        return "%g" % (v,)
    if isinstance(v, (list, tuple)):
        return "(" + ", ".join(show(x) for x in v) + ")"
    if isinstance(v, dict):
        return ", ".join("%s %s" % (k, show(v[k])) for k in sorted(v))
    return str(v)

def compare(model, prusa, port, differs):
    failed = []
    for key in sorted(prusa):
        if key in PRUSA_ONLY or key in ('name', 'code', 'printer_type'):
            continue
        if key not in port:
            failed.append("%s: the port has no %s" % (model, key))
            continue
        if same(prusa[key], port[key]):
            print("ok   %-16s %s" % (key, show(port[key])))
        elif key in differs:
            print("note %-16s port %s, Prusa %s: %s"
                  % (key, show(port[key]), show(prusa[key]), differs[key]))
        else:
            failed.append("%s %s: port %s, Prusa %s"
                          % (model, key, show(port[key]), show(prusa[key])))
    return failed

def check_names(model, prusa):
    info = indx_model.MODELS[model]
    for key in ('name', 'code', 'printer_type'):
        check(info[key] == prusa[key], "%s %s: [indx_model] %s, Prusa %s"
              % (model, key, info[key], prusa[key]))
    print("ok   %s is %s, code %d, printer type %d"
          % (model, prusa['name'], prusa['code'], prusa['printer_type']))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prusa_dir")
    parser.add_argument("--workdir")
    args = parser.parse_args()
    workdir = args.workdir or tempfile.mkdtemp(prefix="machine_xcheck.")
    os.makedirs(workdir, exist_ok=True)
    prusa = Prusa(os.path.abspath(args.prusa_dir), workdir)
    values = {m: prusa_values(prusa, m) for m in MODELS}
    # The Core One: the port against Prusa
    print("=== Core One with INDX: machine.cfg and the defaults of the port")
    port, config = port_values("machine.cfg")
    failed = compare('coreone', values['coreone'], port, CORE_ONE_DIFFERS)
    for key, stealth in (('z_max_velocity', 'z_stealth_velocity'),
                         ('z_max_accel', 'z_stealth_accel')):
        if not same(port[key], values['coreone'][stealth]):
            failed.append("coreone %s: port %s, Prusa's stealth mode %s - the"
                          " note says they are the same"
                          % (key, show(port[key]),
                             show(values['coreone'][stealth])))
    for model in MODELS:
        check_names(model, values[model])
    # The Core One L: what a configuration of it starts from
    print("=== Core One L with INDX: Prusa's numbers (no configuration of the"
          " port yet)")
    for key in sorted(values['coreone_l']):
        print("     %-16s %s" % (key, show(values['coreone_l'][key])))
    if failed:
        for line in failed:
            print("FAIL " + line)
        raise SystemExit(1)
    print("PASSED")

if __name__ == "__main__":
    main()
