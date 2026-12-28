#!/usr/bin/env python3
# A value that a command can't use is an error of that command, and nothing
# else: no other error of Python, which would stop klippy, no value in the
# status that can't be sent to a client, which stops it as well, and none that
# is saved and can't be loaded at the next start (#499, #501).
#
# With klippy's own g-code and the real modules, on the machine of
# wait_end_test.py, which stops the test when a command shuts klippy down.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, types

import wait_end_test as base
from wait_end_test import check
from extras import (bed_mesh, exclude_object, gcode_macro, indx_gate, load_cell,
                    output_pin, resonance_tester, skew_correction, tuning_tower)
import webhooks

class Config(base.FakeConfig):
    def get_prefix_options(self, prefix):
        return [name for name in self.values if name.startswith(prefix)]

def machine():
    m = base.Machine(protection=False)
    m.printer.send_event("klippy:ready")
    m.said.clear()
    return m

# (the error of that line, or None)
def run(m, line):
    try:
        m.gcode.run_script(line)
    except m.gcode.error as e:
        return str(e)

# Values that somebody may type, or that a macro may make of others
LITERALS = ("abc", "[1,", "(", "''", "' 1'", "1e999", "-1e999", "[1e999]",
            "2+3j", "{(1, 2): 3}", "{None: 1}", "{1, 2}", "{[]: 1}", "b'x'",
            "nan", "1/0", "9" * 40, "[" * 300 + "]" * 300, "-" * 5000 + "1",
            "'\\\\ud800'", "'\\\\x'", "\x00")
def quote(value):
    return '"%s"' % (value.replace('"', '\\"'),)

def test_macro_variables():
    m = machine()
    macro = gcode_macro.GCodeMacro(Config(
        m.printer, "gcode_macro KEEPS", gcode="", variable_a="1",
        variable_b="'text'"))
    first, saved = dict(macro.get_status(0.)), 0
    for value in LITERALS:
        error = run(m, "SET_GCODE_VARIABLE MACRO=KEEPS VARIABLE=a VALUE=%s"
                    % (quote(value),))
        status = macro.get_status(0.)
        webhooks.json_dumps(status)
        check(error is None or status == first and "Unable to parse" in error,
              "%.40s: '%s', %s" % (value, error, status))
        saved += error is None
        macro.variables = dict(first)
    check(saved < len(LITERALS) / 2, "%d values are saved" % (saved,))
    for value in ("5", "'x'", "[1, {'a': None}]", "(1, 2)", "1.5", "''"):
        error = run(m, "SET_GCODE_VARIABLE MACRO=KEEPS VARIABLE=a VALUE=%s"
                    % (quote(value),))
        check(error is None, "%s: '%s'" % (value, error))

# (a pin or a LED that shows a template: its parameters)
def test_template_parameters():
    m = machine()
    te = object.__new__(output_pin.PrinterTemplateEvaluator)
    te.templates = {'glow': types.SimpleNamespace(
        get_params=lambda: {'param_a': 1})}
    shown = []
    te._activate_template = lambda *args: shown.append(args[2])
    te._activate_timer = lambda: None
    m.gcode.register_command("SHOW", lambda gcmd: te.set_template(gcmd, None))
    for value in LITERALS:
        error = run(m, "SHOW TEMPLATE=glow PARAM_A=%s" % (quote(value),))
        check(error is None or "Unable to parse" in error, "%.40s: '%s'"
              % (value, error))
    del shown[:]
    check(run(m, "SHOW TEMPLATE=glow PARAM_A=5") is None
          and shown == [{'param_a': 5}], "a good one: %s" % (shown,))

SHAPES = ("abc", "[", "[1,2", "nan,", "'a'", "[[1,2],[3,]]", "{", "1 2", "\x00",
          "[" * 100000)
def make_objects(m):
    m.objects['tuning_tower'] = types.SimpleNamespace(is_active=lambda: False)
    return exclude_object.ExcludeObject(base.FakeConfig(
        m.printer, "exclude_object"))
def test_objects():
    m = machine()
    objects = make_objects(m)
    for param in ("CENTER", "POLYGON"):
        for value in SHAPES:
            error = run(m, "EXCLUDE_OBJECT_DEFINE NAME=cube %s=%s"
                        % (param, quote(value)))
            check(error and "'CUBE'" in error.upper()
                  and objects.get_status()['objects'] == [],
                  "%s=%.20s: '%s', %s" % (param, value, error,
                                          objects.get_status()))
    error = run(m, "EXCLUDE_OBJECT_DEFINE NAME=cube CENTER=5,6"
                " POLYGON=[[1,2],[9,2],[9,10]]")
    check(error is None and objects.get_status()['objects'] == [
        {'name': "CUBE", 'center': [5, 6],
         'polygon': [[1, 2], [9, 2], [9, 10]]}],
          "a good one: '%s', %s" % (error, objects.get_status()))
    webhooks.json_dumps(objects.get_status())

# The mesh of the place where the print is: of an object without an outline
# nobody knows where that is
def test_adaptive_mesh():
    good = "EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[50,60],[70,60],[70,90]]"
    for shape, adapted in (
            ("", False), ("CENTER=60,60", False), ("POLYGON=[]", False),
            ("POLYGON=5", False), ("POLYGON=null", False),
            ("POLYGON=[1,2]", False), ("POLYGON=[[1]]", False),
            ('POLYGON=\'[["a","b"]]\'', False), ("POLYGON=[[NaN,1]]", False),
            ("POLYGON=[[1e999,1]]", False), ("POLYGON=[{}]", False),
            ("POLYGON=[[%s,1]]" % ("9" * 400,), False),
            ("POLYGON=[[20,30],[40,30],[40,50]]", True)):
        m = machine()
        m.objects['exclude_object'] = make_objects(m)
        calibrate = object.__new__(bed_mesh.BedMeshCalibrate)
        calibrate.printer, calibrate.adaptive_margin = m.printer, 5.
        calibrate.radius = None
        calibrate.orig_config = {'mesh_min': (10., 10.), 'mesh_max':
                                 (240., 200.), 'x_count': 7, 'y_count': 7,
                                 'algo': 'bicubic'}
        calibrate.mesh_config = {'x_count': 7, 'y_count': 7}
        calibrate.mesh_min, calibrate.mesh_max = (10., 10.), (240., 200.)
        result = []
        m.gcode.register_command("ADAPT", lambda gcmd: result.append(
            calibrate.set_adaptive_mesh(gcmd)))
        errors = [run(m, line) for line in (
            good, "EXCLUDE_OBJECT_DEFINE NAME=b " + shape, "ADAPT ADAPTIVE=1")]
        area = tuple(calibrate.mesh_min) + tuple(calibrate.mesh_max)
        check(errors == [None] * 3 and result == [adapted]
              and area == ((15., 25., 75., 95.) if adapted
                           else (10., 10., 240., 200.)),
              "%.40s: %s, %s, %s, said %s" % (shape, errors, result, area,
                                              m.said))
        if not adapted:
            check([s for s in m.said if "'B' has no outline" in s],
                  "%.40s: said %s" % (shape, m.said))

def test_mesh_parameters():
    m = machine()
    seen = []
    m.gcode.register_command("COORD", lambda gcmd: seen.append(
        bed_mesh.parse_gcmd_coord(gcmd, "MESH_MIN")))
    for value in ("nan,1", "1,inf", "-inf,1", "1e999,1", "a,b", "1", "1,2,3",
                  "", ","):
        error = run(m, "COORD MESH_MIN=%s" % (value,))
        check(error and not seen, "MESH_MIN=%s: '%s', %s"
              % (value, error, seen))
    check(run(m, "COORD MESH_MIN=1.5,-2") is None and seen == [(1.5, -2.)],
          "MESH_MIN=1.5,-2: %s" % (seen,))

# A name becomes that of a section of the config file, which a "#" would cut:
# klippy didn't start with that any more
def test_profile_names():
    m = machine()
    profiles = object.__new__(bed_mesh.ProfileManager)
    profiles.printer, profiles.gcode, done = m.printer, m.gcode, []
    profiles.save_profile = lambda name: done.append(name)
    profiles.load_profile = profiles.remove_profile = profiles.save_profile
    skew = object.__new__(skew_correction.PrinterSkew)
    skew.printer, skew.name, skew.skew_profiles = m.printer, "skew", {}
    skew.xy_factor = skew.xz_factor = skew.yz_factor = 0.
    m.objects['configfile'] = types.SimpleNamespace(
        set=lambda section, name, value: done.append(section))
    m.gcode.register_command("BED_MESH_PROFILE", profiles.cmd_BED_MESH_PROFILE)
    m.gcode.register_command("SKEW_PROFILE", skew.cmd_SKEW_PROFILE)
    calibrate = object.__new__(bed_mesh.BedMeshCalibrate)
    calibrate.printer = m.printer
    m.gcode.register_command("BED_MESH_CALIBRATE",
                             calibrate.cmd_BED_MESH_CALIBRATE)
    for command in ("BED_MESH_PROFILE SAVE", "SKEW_PROFILE SAVE",
                    "BED_MESH_CALIBRATE PROFILE"):
        for name in ("PLA #1", "#", "a#"):
            error = run(m, '%s="%s"' % (command, name))
            check(error and "'#'" in error and not done, "%s=%s: '%s', %s"
                  % (command, name, error, done))
    # (without a name it is the section of the module, a second time)
    for command in ("SKEW_PROFILE SAVE", "BED_MESH_PROFILE SAVE",
                    "BED_MESH_CALIBRATE PROFILE"):
        for name in ("", " "):
            error = run(m, '%s="%s"' % (command, name))
            check(error and not done, "%s='%s': '%s', %s"
                  % (command, name, error, done))
    for command in ("BED_MESH_PROFILE SAVE", "BED_MESH_PROFILE LOAD",
                    "BED_MESH_PROFILE REMOVE", "SKEW_PROFILE SAVE"):
        del done[:]
        error = run(m, command + '="PLA 1"')
        check(error is None and done, "%s: '%s', %s" % (command, error, done))
    # (one that is there from before can be loaded and removed)
    del done[:]
    check(run(m, 'BED_MESH_PROFILE REMOVE="PLA #1"') is None and done,
          "an old name can't be removed")

def test_resonances():
    m = machine()
    seen = []
    m.gcode.register_command("AXIS", lambda gcmd: seen.append(
        resonance_tester._parse_axis(gcmd, gcmd.get('AXIS'))))
    for axis in ("0,0", "0,0,0", "nan,1", "inf,1", "1,-inf", "1e300,1", "a,b",
                 "1", "1,2,3,4", "", "e"):
        error = run(m, "AXIS AXIS=%s" % (axis,))
        check(error and not seen, "AXIS=%s: '%s', %s" % (axis, error, seen))
    for axis in ("x", "1,1", "1,-1,0.5"):
        check(run(m, "AXIS AXIS=" + axis) is None, "AXIS=" + axis)
    test = resonance_tester.VibrationPulseTestGenerator(base.FakeConfig(
        m.printer, "resonance_tester", min_freq=5., max_freq=135.,
        max_freq_z=100., accel_per_hz=60., accel_per_hz_z=15., hz_per_sec=1.))
    m.gcode.register_command("SWEEP", lambda gcmd: (
        test.prepare_test(gcmd, False), seen.append(test.gen_test())))
    for params in ("FREQ_START=200", "FREQ_START=50 FREQ_END=40",
                   "FREQ_START=0"):
        del seen[:]
        error = run(m, "SWEEP " + params)
        check(error and not seen, "%s: '%s'" % (params, error))
    check(run(m, "SWEEP FREQ_START=50 FREQ_END=51") is None and seen[0],
          "a short sweep: %s" % (seen,))

# A load cell that reads the same with a weight as without
def test_load_cell():
    m = machine()
    cell = types.SimpleNamespace(
        counts=5000, avg_counts=lambda: cell.counts,
        counts_to_percent=lambda counts: counts * 100. / 8388608,
        saturation_range=lambda: (-8388608, 8388607))
    load_cell.LoadCellGuidedCalibrationHelper(m.printer, cell)
    check(run(m, "TARE") is None, "TARE")
    error = run(m, "CALIBRATE GRAMS=100")
    check(error and "readings are the same" in error, "CALIBRATE: '%s'"
          % (error,))
    cell.counts = 500000
    error = run(m, "CALIBRATE GRAMS=100")
    check(error is None, "CALIBRATE with a weight: '%s'" % (error,))

def test_tuning_tower():
    m = machine()
    ran = []
    for name in ("SET", "M900"):
        m.gcode.register_command(name, lambda gcmd: ran.append(
            gcmd.get_commandline()))
    # (the moves go nowhere)
    below = types.SimpleNamespace(get_position=lambda: [0.] * 4,
                                  move=lambda newpos, speed: None)
    m.objects['gcode_move'] = types.SimpleNamespace(
        set_move_transform=lambda transform, force=False: below,
        get_status=lambda: {'gcode_position': types.SimpleNamespace(z=0.)})
    tower = tuning_tower.TuningTower(base.FakeConfig(m.printer, "tuning_tower"))
    for params, want in (
            ('COMMAND="SET NAME=50%" PARAMETER=A',
             "SET NAME=50% A=1.500000000"),
            ('COMMAND=SET PARAMETER="B%s"', "SET B%s=1.500000000"),
            ("COMMAND=M900 PARAMETER=K", "M900 K1.500000000")):
        del ran[:]
        error = run(m, "TUNING_TOWER START=1.5 FACTOR=0.1 " + params)
        tower.move([1., 0., 0., 1.], 50.)
        check(error is None and ran == [want], "%s: '%s', ran %s"
              % (params, error, ran))

# Three lengths in the wrong order, or none that is a length
def test_skew():
    m = machine()
    skew = object.__new__(skew_correction.PrinterSkew)
    skew.printer = m.printer
    skew.xy_factor = skew.xz_factor = skew.yz_factor = 0.
    m.gcode.register_command("SET_SKEW", skew.cmd_SET_SKEW)
    m.gcode.register_command("CALC_MEASURED_SKEW", skew.cmd_CALC_MEASURED_SKEW)
    right = "140.4,142.8,99.8"
    for lengths in ("99.8,140.4,142.8", "140.4,99.8,142.8", "140.4,142.8,0",
                    "0,0,0", "1e999,1,1", "nan,1,1", "1e300,1e300,1"):
        error = run(m, "SET_SKEW XZ=%s XY=%s" % (right, lengths))
        check(error and "diagonals" in error
              and skew.xy_factor == skew.xz_factor == 0.,
              "SET_SKEW XY=%s: '%s', %s" % (lengths, error, vars(skew)))
        ac, bd, ad = lengths.split(",")
        error = run(m, "CALC_MEASURED_SKEW AC=%s BD=%s AD=%s" % (ac, bd, ad))
        check(error, "CALC_MEASURED_SKEW %s: no error" % (lengths,))
    error = run(m, "SET_SKEW XY=" + right)
    check(error is None and .016 < abs(skew.xy_factor) < .018,
          "SET_SKEW XY=%s: '%s', %s" % (right, error, skew.xy_factor))

# A file whose name is no text (from another computer) is in the list
def test_file_names():
    m = machine()
    # (macOS has no such names)
    names = ["a.gcode", os.fsdecode(b"b\xff.gcode")]
    m.sd.get_file_list = lambda check_subdirs=False: [
        (name, 5) for name in names]
    error = run(m, "M20")
    said = "\n".join(m.said)
    check(error is None and "a.gcode 5" in said and "b\\xff.gcode 5" in said,
          "M20: '%s', %s" % (error, m.said))
    said.encode()

# The tool of a command, as the check of what may run now reads it
def test_tool_numbers():
    m = machine()
    gate = object.__new__(indx_gate.IndxGate)
    gate.gcode, seen = m.gcode, []
    m.gcode.register_command("UNLOAD", lambda gcmd: seen.append(
        gate._tool_param(gcmd)))
    for tool, number in (("3", 3), (" 3 ", 3), ("\u00b2", None), ("-1", None),
                         ("x", None), ("", None), ("9" * 5000, None)):
        del seen[:]
        error = run(m, 'UNLOAD TOOL="%s"' % (tool,))
        check(error is None and seen == [number], "TOOL=%.20s: '%s', %s"
              % (tool, error, seen))

def main():
    base.logging.disable(base.logging.CRITICAL)
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == '__main__':
    main()
