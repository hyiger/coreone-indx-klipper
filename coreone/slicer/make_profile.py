#!/usr/bin/env python3
# Make a PrusaSlicer configuration for a Core One with INDX on Klipper
#
#   make_profile.py prusa.ini klipper.ini
#
# prusa.ini is a configuration of PrusaSlicer for the printer on Prusa's
# firmware, with all of its settings in one file - what "File > Export >
# Export Config" writes, or
#
#   PrusaSlicer --printer-profile "Prusa CORE One INDX 8T HF0.4 nozzle" \
#       --print-profile "0.20mm Balanced ★ @COREONEINDX HF0.4" \
#       --material-profile "Generic PLA @COREONEINDX HF0.4" --save prusa.ini
#
# klipper.ini is the same with the g-code of the printer replaced by the
# files next to this script, and with what else Klipper needs changed
# ("File > Import > Import Config" takes it, and so does --load).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

SLICER_DIR = os.path.dirname(os.path.abspath(__file__))

# The g-code of the printer, by setting
GCODE_FILES = {
    'start_gcode': "klipper_start.gcode",
    'toolchange_gcode': "klipper_toolchange.gcode",
    'end_gcode': "klipper_end.gcode",
    'before_layer_gcode': "klipper_before_layer.gcode",
    'layer_gcode': "klipper_layer.gcode",
}
# Other settings: Klipper's g-code, in a file that can be read, and a
# pause where Prusa's firmware has commands of its own.  A colour change
# is M600: a pause as well ([indx_gcode]), unless the printer
# configuration has a macro of that name that changes the filament.
SETTINGS = {
    'gcode_flavor': "klipper",
    'binary_gcode': "0",
    # (PrusaSlicer does not write machine limits for Klipper: they are
    # the printer configuration's)
    'machine_limits_usage': "time_estimate_only",
    'color_change_gcode': "M600",
    'pause_print_gcode': "PAUSE",
}
# The keywords of the printer notes that tie Prusa's print and filament
# profiles to the printer stay; this is added to them
NOTE = "KLIPPER (coreone-indx-klipper)"

# A value of a configuration file: one line, with these escapes
def escape(text):
    return (text.replace("\\", "\\\\").replace("\n", "\\n")
            .replace("\r", "").replace('"', '\\"'))

def read_gcode(name):
    with open(os.path.join(SLICER_DIR, name)) as f:
        return f.read().rstrip("\n")

def convert(lines):
    values = dict(SETTINGS)
    for key, name in GCODE_FILES.items():
        values[key] = escape(read_gcode(name)).replace('\\"', '"')
    seen = set()
    out = []
    for line in lines:
        text = line.rstrip("\n")
        key = text.split(" =", 1)[0] if " =" in text else None
        if key in values:
            seen.add(key)
            text = "%s = %s" % (key, values[key])
        elif key == 'printer_notes' and NOTE not in text:
            text += "\\n" + NOTE
        elif key in ('printer_settings_id', 'physical_printer_settings_id'):
            value = text.split(" =", 1)[1].strip()
            if key == 'printer_settings_id' and value:
                text = "%s = %s (Klipper)" % (key, value)
        out.append(text + "\n")
    missing = sorted(set(values) - seen)
    if missing:
        raise SystemExit("not a whole configuration: it has no %s"
                         % (", ".join(missing),))
    return out

def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: make_profile.py prusa.ini klipper.ini")
    with open(sys.argv[1]) as f:
        lines = f.readlines()
    with open(sys.argv[2], "w") as f:
        f.writelines(convert(lines))

if __name__ == "__main__":
    main()
