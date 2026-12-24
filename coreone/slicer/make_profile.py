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
import os, sys, tempfile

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
    # (PrusaSlicer ends every line: this file was cut short, and a speed of
    # "300" may be a "3" in it)
    if lines and not lines[-1].endswith("\n"):
        raise SystemExit("not a whole configuration: it ends in the middle"
                         " of a line, '%s'" % (lines[-1][:60],))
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

# Write a file whole or not at all: a new file next to it, put in its
# place once it is written.  (A file that was there stays as it was when
# anything fails - also when it is the file that was read.)
def write_file(path, lines):
    path = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path),
                               prefix=".%s." % (os.path.basename(path),))
    try:
        with os.fdopen(fd, "w") as f:
            f.writelines(lines)
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        else:
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise

def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if len(argv) != 2:
        raise SystemExit("usage: make_profile.py prusa.ini klipper.ini")
    if os.path.exists(argv[1]) and os.path.samefile(argv[0], argv[1]):
        raise SystemExit("make_profile.py: %s is the input as well: the"
                         " output needs a file of its own" % (argv[1],))
    with open(argv[0]) as f:
        lines = f.readlines()
    # (all of it is converted before anything is written)
    write_file(argv[1], convert(lines))

if __name__ == "__main__":
    main()
