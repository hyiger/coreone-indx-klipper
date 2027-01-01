#!/usr/bin/env python3
# The ready-made PrusaSlicer file of coreone/slicer/make_bundle.py: a
# printer profile of Prusa's file with all that it inherits, changed for
# Klipper as make_profile.py changes one, and the file of the repository
# made from the g-code that is next to it now
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import importlib.util, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
SLICER_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "slicer"))
spec = importlib.util.spec_from_file_location(
    "make_bundle", os.path.join(SLICER_DIR, "make_bundle.py"))
mb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mb)
mp = mb.mp

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# A file in the form of Prusa's: a profile that inherits two others, of
# which one inherits a third, and sections that are no printer profiles
VENDOR = """\
# Print profiles for a test

[vendor]
name = Somebody
config_version = 9.8.7

[print:*common*]
gcode_flavor = print profiles are left out

[printer:*common*]
printer_model = MODEL
gcode_flavor = marlin2
binary_gcode = 1
start_gcode = M17 ; theirs\\nG28
retract_length = 0.8
empty =
printer_notes = Don't remove the keywords\\nPRINTER_MODEL_TEST

[printer:*eight*]
inherits = *common*
nozzle_diameter = 0.4,0.4
retract_length = 1.2
renamed_from = "An old name"

[printer:*high flow*]
nozzle_high_flow = 1
max_layer_height = 0.3

[printer:Printer 8T]
# (the second one named wins over the first, and its own over both)
inherits = *eight*; *high flow*
printer_variant = HF0.4
max_layer_height = 0.32
equation = a=b

[printer:Loop]
inherits = Loop too

[printer:Loop too]
inherits = Loop

[filament:Printer 8T]
retract_length = filament profiles are left out
"""

def settings(lines, section):
    values, inside = {}, False
    for line in lines:
        text = line.rstrip("\n")
        if text.startswith("["):
            inside = text == "[%s]" % (section,)
        elif inside and " =" in text:
            key, value = text.split(" =", 1)
            values[key] = value.strip()
    return values

def error(*args):
    try:
        mb.make(*args)
    except SystemExit as e:
        return str(e)
    return None

def test_profile():
    lines = mb.make(VENDOR.splitlines(True), "Printer 8T")
    check(all(line.endswith("\n") for line in lines), "a line without an end")
    text = "".join(lines)
    check(text.count("\n[") == 2 and "9.8.7" in lines[0]
          and '"Printer 8T"' in lines[0], "the sections: %r" % (text[:400],))
    got = settings(lines, "printer:Printer 8T (Klipper)")
    want = {"inherits": "Printer 8T", "printer_model": "MODEL",
            "nozzle_diameter": "0.4,0.4", "retract_length": "1.2",
            "nozzle_high_flow": "1", "max_layer_height": "0.32",
            "printer_variant": "HF0.4", "empty": "", "equation": "a=b",
            "printer_notes": "Don't remove the keywords\\nPRINTER_MODEL_TEST"
                             "\\n" + mp.NOTE}
    want.update(mp.SETTINGS)
    for key, name in mp.GCODE_FILES.items():
        want[key] = mp.escape(mp.read_gcode(name)).replace('\\"', '"')
    check(got == want, "the profile: %r" % (
        {key: (got.get(key), want.get(key)) for key in set(got) | set(want)
         if got.get(key) != want.get(key)},))
    check(settings(lines, "presets") == {"printer": "Printer 8T (Klipper)"},
          "what is chosen after the import: %r" % (lines[-3:],))
    # The settings are in the order of PrusaSlicer's own files
    keys = [line.split(" =")[0] for line in lines
            if " =" in line and not line.startswith(("#", "inherits", "printer = "))]
    check(keys == sorted(keys), "the order of the settings")
    # Made from its own output, it is the same again
    again = settings(mb.make(
        ["[printer:Printer 8T]\n"]
        + ["%s = %s\n" % item for item in got.items() if item[0] != "inherits"],
        "Printer 8T"), "printer:Printer 8T (Klipper)")
    check(again == got, "made twice it differs")

def test_refused():
    lines = VENDOR.splitlines(True)
    err = error(lines, "Printer 4T")
    check(err is not None and "no printer profile 'Printer 4T'" in err,
          "a profile that is not there: %s" % (err,))
    err = error(lines, "Loop")
    check(err is not None and "inherits itself" in err, "a loop: %s" % (err,))
    err = error(lines[:lines.index("[printer:*high flow*]\n")]
                + lines[lines.index("[printer:Printer 8T]\n"):], "Printer 8T")
    check(err is not None and "no printer profile '*high flow*'" in err,
          "a parent that is not there: %s" % (err,))

def test_main():
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "in.ini"), os.path.join(tmp, "out.ini")
        with open(src, "w") as f:
            f.write(VENDOR)
        for argv in ([src], [src, dst, "Printer 8T", "more"], [src, src]):
            try:
                mb.main(argv)
            except SystemExit as e:
                check("usage" in str(e) or "input as well" in str(e), str(e))
            else:
                check(False, "%r was taken" % (argv,))
        with open(src) as f:
            check(f.read() == VENDOR, "the input was changed")
        mb.main([src, dst, "Printer 8T"])
        with open(dst) as f:
            check(f.read() == "".join(mb.make(VENDOR.splitlines(True), "Printer 8T")),
                  "the file that main() writes")
        check(sorted(os.listdir(tmp)) == ["in.ini", "out.ini"],
              "files left behind: %s" % (os.listdir(tmp),))

# The file of the repository: Prusa's profile for eight tools, with the
# g-code and the settings as they are in this directory now
def test_file_of_the_repository():
    path = os.path.join(SLICER_DIR, mb.BUNDLE)
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    hint = ("%s is not made from what is in coreone/slicer now: run"
            " make_bundle.py again (its first lines say how)" % (mb.BUNDLE,))
    got = settings(lines, "printer:%s%s" % (mb.PRINTER, mb.SUFFIX))
    check(got.get("inherits") == mb.PRINTER, "its profile: %r" % (lines[10:12],))
    for key, value in mp.SETTINGS.items():
        check(got.get(key) == value, "%s (%s)" % (hint, key))
    for key, name in mp.GCODE_FILES.items():
        check(got.get(key) == mp.escape(mp.read_gcode(name)).replace('\\"', '"'),
              "%s (%s, %s)" % (hint, key, name))
    check(mp.NOTE in got.get("printer_notes", "")
          and "PRINTER_MODEL_COREONE" in got["printer_notes"], hint + " (notes)")
    # Eight tools, and nothing that a profile of a user does not have
    check(len(got.get("nozzle_diameter", "").split(",")) == 8,
          "the nozzles: %r" % (got.get("nozzle_diameter"),))
    check(not set(got) & (set(mb.NOT_SETTINGS) - {"inherits"}),
          "settings of Prusa's file only: %r" % (sorted(set(got) & set(mb.NOT_SETTINGS)),))
    check(settings(lines, "presets") == {"printer": mb.PRINTER + mb.SUFFIX},
          "what is chosen after the import")
    # Made again from its own settings, it is the same file but for the
    # version of Prusa's file in its first lines
    again = mb.make(["[printer:%s]\n" % (mb.PRINTER,)]
                    + [line for line in lines if " =" in line
                       and not line.startswith(("#", "inherits =", "printer ="))])
    body = [line for line in lines if not line.startswith("#")]
    check([line for line in again if not line.startswith("#")] == body, hint)

def main():
    for test in (test_profile, test_refused, test_main,
                 test_file_of_the_repository):
        test()
        print("ok   %s" % (test.__name__,))

if __name__ == "__main__":
    main()
