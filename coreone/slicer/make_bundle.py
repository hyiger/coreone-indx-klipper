#!/usr/bin/env python3
# Make the ready-made PrusaSlicer file for a Core One with INDX on Klipper
#
#   make_bundle.py PrusaResearch.ini coreone-indx-klipper.ini
#
# PrusaResearch.ini is Prusa's file of profiles as PrusaSlicer keeps it, in
# the folder "vendor" of its configuration ("Help > Show Configuration
# Folder").  The output is a configuration bundle with one printer
# profile: Prusa's for the printer, whole, with the g-code of the files
# next to this script and what else make_profile.py changes.  "File >
# Import > Import Config Bundle" of PrusaSlicer takes it.  Prusa's print
# and filament profiles go with it as they are.
#
# A profile of a user carries every setting: PrusaSlicer does not take
# the rest from the profile that "inherits" names (that line only says
# what it was made from).  So the output is a copy of Prusa's settings.
# Make it again when Prusa changes them, and when the g-code next to this
# script changes (make_bundle_test.py fails until then).  Prusa's own g-code
# is not taken: a change to that goes into the files next to this script.
#
# A third argument names another of Prusa's printer profiles, for example
# "Prusa CORE One INDX 4T HF0.4 nozzle".
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

SLICER_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SLICER_DIR)
import make_profile as mp

# The profile that the file of this directory is made from
PRINTER = "Prusa CORE One INDX 8T HF0.4 nozzle"
BUNDLE = "coreone-indx-klipper.ini"
# The name of the new profile is Prusa's with this behind it, as in
# make_profile.py
SUFFIX = " (Klipper)"
# What a section of Prusa's file has that a profile of a user does not,
# and the name of the profile, which PrusaSlicer sets itself
NOT_SETTINGS = ("inherits", "renamed_from", "printer_settings_id")

HEADER = """\
# PrusaSlicer profile for a Core One with INDX on Klipper
# (https://github.com/hyiger/coreone-indx-klipper, coreone/slicer).
# In PrusaSlicer: File > Import > Import Config Bundle.
#
# Made by make_bundle.py: do not edit it by hand.  The settings are those of
# Prusa Research's profile "%s"
# (PrusaResearch.ini %s, which PrusaSlicer downloads from Prusa), with the
# g-code of the files next to this one and the settings that Klipper needs.
# It is passed on under the GNU AGPL v3: coreone/slicer/README.md says more.
# Prusa's print and filament profiles stay as they are.
"""

# The sections of Prusa's file that are printer profiles, and its
# [vendor]: {name of the section: {setting: value as it is written}}
def read_sections(lines):
    sections = {}
    current = None
    for line in lines:
        text = line.strip()
        if text.startswith("[") and text.endswith("]"):
            name = text[1:-1]
            current = None
            if name == "vendor" or name.startswith("printer:"):
                current = sections.setdefault(name, {})
        elif current is not None and "=" in text and text[0] not in "#;":
            key, value = text.split("=", 1)
            current[key.strip()] = value.strip()
    return sections

# A profile with what it inherits: the profiles that it names, in their
# order, then its own settings
def flatten(sections, name, above=()):
    section = sections.get("printer:" + name)
    if section is None:
        raise SystemExit("make_bundle.py: Prusa's file has no printer"
                         " profile '%s'" % (name,))
    if name in above:
        raise SystemExit("make_bundle.py: the profile '%s' inherits itself"
                         % (name,))
    values = {}
    for parent in section.get("inherits", "").split(";"):
        if parent.strip():
            values.update(flatten(sections, parent.strip(), above + (name,)))
    values.update(section)
    return values

# The settings of the profile for Klipper
def convert(values):
    values = {key: value for key, value in values.items()
              if key not in NOT_SETTINGS}
    values.update(mp.SETTINGS)
    for key, name in mp.GCODE_FILES.items():
        values[key] = mp.escape(mp.read_gcode(name)).replace('\\"', '"')
    notes = values.get("printer_notes", "")
    if mp.NOTE not in notes:
        values["printer_notes"] = (notes + "\\n" if notes else "") + mp.NOTE
    return values

def make(lines, printer=PRINTER):
    sections = read_sections(lines)
    values = convert(flatten(sections, printer))
    version = sections.get("vendor", {}).get("config_version", "")
    out = [HEADER % (printer, version), "\n",
           "[printer:%s%s]\n" % (printer, SUFFIX),
           # (what the profile was made from: PrusaSlicer then marks the
           # settings that differ from Prusa's)
           "inherits = %s\n" % (printer,)]
    out += ["%s = %s\n" % (key, values[key]) for key in sorted(values)]
    # The profile that is chosen after the import
    out += ["\n", "[presets]\n", "printer = %s%s\n" % (printer, SUFFIX)]
    return out

def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if len(argv) not in (2, 3):
        raise SystemExit("usage: make_bundle.py PrusaResearch.ini %s"
                         " [name of Prusa's printer profile]" % (BUNDLE,))
    if os.path.exists(argv[1]) and os.path.samefile(argv[0], argv[1]):
        raise SystemExit("make_bundle.py: %s is the input as well: the"
                         " output needs a file of its own" % (argv[1],))
    with open(argv[0], encoding="utf-8") as f:
        lines = f.readlines()
    # (all of it is made before anything is written)
    mp.write_file(argv[1], make(lines, *argv[2:]))

if __name__ == "__main__":
    main()
