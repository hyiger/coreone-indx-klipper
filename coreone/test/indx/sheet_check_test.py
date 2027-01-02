#!/usr/bin/env python3
# A print whose material isn't for the build sheet that was selected ends in
# its start g-code, before anything is heated or moved: the SHEET_CHECK line
# of coreone/slicer/klipper_start.gcode, run with the real [sheets] and
# [save_variables], klippy's own g-code and configuration.
#
# - where the line is, and that nothing that heats or moves is before it
# - what Prusa's material guide says, for the names that a slicer has
# - the first material ends the print, the others are only told
# - a glue stick is noted for a sheet until one is selected again, also over
#   a restart, and not if that can't be saved
# - no sheet selected, or one of another kind: the print goes on
# - the Z offset of the sheet is set at the start of a print, also of the
#   first one after a restart, and not by a print that is refused
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import configparser, errno, os, re, tempfile

import save_variables_test as saved
from wait_end_test import check
import configfile
from extras import indx_gcode, sheets

START = os.path.join(saved.base.REPO_DIR, "coreone", "slicer",
                     "klipper_start.gcode")
NAMES = "textured, smooth, satin, nylon, pp"
COMMANDS = ("SET_SHEET", "SHEET_SAVE_Z", "APPLY_SHEET", "LIST_SHEETS",
            "SHEET_CHECK")

def test_line(path):
    with open(START) as f:
        lines = f.read().split("\n")
    found = [i for i, line in enumerate(lines) if "SHEET_CHECK" in line]
    check([lines[i] for i in found]
          == ['SHEET_CHECK FIRST="{filament_type[initial_tool]}"'
              ' MATERIALS="{used_types}"'], "the line: %s" % (found,))
    for tool in range(8):
        line = ('{if is_extruder_used[%d]}{used_types = used_types +'
                ' filament_type[%d] + ","}{endif}' % (tool, tool))
        check(lines.count(line) == 1 and lines.index(line) < found[0],
              "tool %d isn't in the list of materials" % (tool,))
    # Before all that heats, moves or picks a tool, and before the filaments:
    # a file that is refused here has told nothing of those
    does = re.compile(r"(\{[^}]*\})*(G0|G1|G12|G28|M104|M109|M140|M190|T\d|"
                      r"T\{|CHAMBER_VENT|INDX_|BED_MESH|FILAMENT_CHECK)")
    first = min(i for i, line in enumerate(lines) if does.match(line))
    check(found[0] < first, "line %d is before the check: %s"
          % (first + 1, lines[first]))
    # A printer without the section: nothing, not "unknown command"
    check("SHEET_CHECK" in indx_gcode.IGNORED, "without [sheets]")

# klippy with [sheets], started as often as it takes
class World:
    def __init__(self, path, **options):
        self.saved = saved.saved_with_first(path)
        self.options = dict({'sheets': NAMES}, **options)
        self.m = m = self.saved.m
        self.z, self.said = None, []
        m.gcode.register_command("SET_GCODE_OFFSET", None)
        m.gcode.register_command("SET_GCODE_OFFSET", self._offset)
        m.objects['gcode_move'] = self
        m.gcode.respond_info = lambda msg, log=True: self.said.append(msg)
        self.restart()
    def _offset(self, gcmd):
        self.z = gcmd.get_float('Z')
    def get_status(self, eventtime=None):
        return {'homing_origin': [0., 0., self.z, 0.]}
    def restart(self):
        for name in COMMANDS:
            self.m.gcode.register_command(name, None)
        self.saved.start()
        self.m.objects['save_variables'] = self.saved.vars
        fileconfig = configparser.RawConfigParser()
        fileconfig.read_dict({'sheets': self.options})
        self.sheets = sheets.load_config(configfile.ConfigWrapper(
            self.m.printer, fileconfig, {}, 'sheets'))
        self.sheets._connect()
        self.z = 0.
    def status(self):
        return self.sheets.get_status(0.)
    # Returns the error of a line, or None; what it says is in said
    def run(self, line):
        del self.said[:]
        return self.saved.run(line)
    def ok(self, line):
        why = self.run(line)
        check(why is None, "%s: %s" % (line, why))
    def start(self, *materials):
        return self.run('SHEET_CHECK FIRST="%s" MATERIALS="%s,"'
                        % (materials[0], ",".join(materials)))
    def prints(self, *materials, **kwargs):
        why, says = self.start(*materials), kwargs.get('says', ())
        check(why is None, "%s on %s: refused, %s"
              % (materials, self.status()['active'], why))
        check(len(self.said) == len(says)
              and all(w in s for w, s in zip(says, self.said)),
              "%s on %s: said %s" % (materials, self.status()['active'],
                                     self.said))
    def refused(self, *materials, **kwargs):
        why = self.start(*materials)
        check(why is not None and all(w in why for w in kwargs['words']),
              "%s on %s: %s" % (materials, self.status()['active'], why))

# The guide, as the names of a slicer find it.  (ok, glue, no, told: it
# goes on, with a line that says something)
GUIDE = {
    "textured": {"ok": ["PLA", "PETG", "FLEX", "TPU 95A", "CPE", "HIPS"],
                 "glue": ["ASA", "ABS", "PC", "PA", "NYLON", "PA12"],
                 "no": ["PP", "PVB"],
                 "told": ["PCTG", "PET", "PEBA", "PETG-CF", "PA6-GF"]},
    "smooth": {"ok": ["PLA", "PLA+", "pla", "PVB", "PVA", "BVOH"],
               "glue": ["PETG", "FLEX", "TPU", "ASA", "ABS", "PC", "PC Blend",
                        "CPE", "NGEN"],
               "no": ["PA", "PA6"],
               "told": ["PP", "PCTG", "PPS", "PLA-CF"]},
    "satin": {"ok": ["PLA", "PETG", "ASA", "ABS", "PC", "PVB"],
              "glue": ["PA"], "no": [], "told": ["FLEX", "PP"]},
    "nylon": {"ok": ["PA", "PETG"], "glue": [],
              "no": ["PLA", "ASA", "ABS", "PC", "PP"], "told": ["FLEX"]},
    "pp": {"ok": ["PP", "PETG", "FLEX", "ASA"], "glue": [],
           "no": ["PA", "CPE", "HIPS"], "told": ["PLA"]},
}

def test_guide(path):
    w = World(path)
    for sheet, kinds in GUIDE.items():
        w.ok("SET_SHEET NAME=%s" % (sheet,))
        for material in kinds["ok"]:
            w.prints(material)
        for material in kinds["told"]:
            w.prints(material, says=[material])
        for material in kinds["no"]:
            w.refused(material, words=["WRONG SHEET", material,
                                       "'%s'" % (sheet,), "SET_SHEET NAME="])
        for material in kinds["glue"]:
            w.refused(material, words=[
                "GLUE STICK NEEDED", material,
                "SET_SHEET NAME=%s GLUE=1" % (sheet,)])
    check(all(len(row) == len(sheets.TYPES) for row in sheets.RULES.values()),
          "a row that isn't whole")

def test_other_tools(path):
    w = World(path)
    w.ok("SET_SHEET NAME=smooth")
    w.prints("PLA", "PA", says=["Warning: WRONG SHEET: PA"])
    w.prints("PLA", "PETG", says=["Warning: GLUE STICK NEEDED: PETG"])
    w.prints("PLA", "PLA", "PVA")
    w.refused("PETG", "PLA", words=["PETG"])
    # A line without materials, or one that only names the first
    w.ok("SHEET_CHECK")
    w.ok('SHEET_CHECK FIRST="" MATERIALS=""')
    check(w.run('SHEET_CHECK FIRST="PA"') is not None, "only the first")

def test_glue(path):
    w = World(path)
    w.ok("SET_SHEET NAME=smooth")
    w.refused("PETG", words=["GLUE STICK"])
    # What the message says to do does it, for each print until a sheet is
    # selected again
    w.ok("SET_SHEET NAME=smooth GLUE=1")
    check(w.status()['glue'] is True and "glue stick" in w.said[-1], w.said)
    for i in range(2):
        w.prints("PETG")
        w.restart()
    w.refused("PA", words=["WRONG SHEET"])
    w.ok("LIST_SHEETS")
    check("* smooth: 0.0000 (smooth, glue stick)" in w.said[0], w.said)
    w.ok("SET_SHEET NAME=smooth")
    w.refused("PETG", words=["GLUE STICK"])
    w.ok("SET_SHEET NAME=satin GLUE=1")
    w.prints("FLEX")
    w.ok("SET_SHEET NAME=smooth")
    w.restart()
    w.refused("PETG", words=["GLUE STICK"])
    for value in ("2", "-1", "yes"):
        check(w.run("SET_SHEET NAME=smooth GLUE=%s" % (value,)) is not None
              and not w.status()['glue'], "GLUE=%s" % (value,))
    # What can't be saved isn't noted
    rename = os.rename
    def refuse(*args):
        raise OSError(errno.ENOSPC, "No space left on device")
    os.rename = refuse
    try:
        check(w.run("SET_SHEET NAME=smooth GLUE=1")
              == "Unable to save variable", "saved on a full disk")
    finally:
        os.rename = rename
    w.refused("PETG", words=["GLUE STICK"])
    # A version that knows nothing of the glue has selected another sheet
    w.ok("SET_SHEET NAME=smooth GLUE=1")
    w.ok("SAVE_VARIABLE VARIABLE=sheet_active VALUE=\"'textured'\"")
    w.restart()
    check(w.status()['active'] == 'textured' and not w.status()['glue'],
          "the glue of another sheet: %s" % (w.status(),))

def test_not_selected(path):
    w = World(path, default_sheet="smooth")
    w.prints("PA", says=["wasn't checked, as none has been selected"])
    check(not w.status()['selected'], "selected")
    w.ok("SET_SHEET NAME=smooth")
    w.restart()
    w.refused("PA", words=["WRONG SHEET"])
    # The one that was selected isn't in the configuration any more
    w.options['sheets'], w.options['default_sheet'] = "satin", "satin"
    w.restart()
    w.prints("PVB", says=["wasn't checked"])

def test_config(path):
    w = World(path, sheets="Mine G10", type_mine="smooth")
    check(w.status()['types'] == {'Mine': "smooth", 'G10': "other"},
          "types: %s" % (w.status(),))
    w.ok("SET_SHEET NAME=G10")
    w.prints("PA")
    w.ok("SET_SHEET NAME=Mine")
    w.refused("PA", words=["'Mine' (smooth PEI)"])
    w = World(path, check="warn")
    w.ok("SET_SHEET NAME=smooth")
    w.prints("PA", says=["Warning: WRONG SHEET"])
    w.prints("PETG", says=["Warning: GLUE STICK"])
    w = World(path, check="off")
    w.ok("SET_SHEET NAME=smooth")
    w.prints("PA")
    for options in ({'check': "maybe"}, {'type_smooth': "glass"}):
        try:
            World(path, **options)
        except configfile.error as e:
            check(list(options)[0] in str(e), str(e))
        else:
            check(False, "taken: %s" % (options,))

def test_offset(path):
    w = World(path)
    w.ok("SET_SHEET NAME=textured")
    w.z = -.05
    w.ok("SHEET_SAVE_Z")
    w.ok("SET_SHEET NAME=smooth")
    check(w.z == 0., "the offset of smooth: %s" % (w.z,))
    w.ok("SET_SHEET NAME=textured")
    w.restart()
    check(w.z == 0., "klippy starts without one")
    w.refused("PVB", words=["WRONG SHEET"])
    check(w.z == 0., "set by a print that was refused: %s" % (w.z,))
    w.prints("PLA")
    check(w.z == -.05, "the first print after a restart: %s" % (w.z,))
    for check_option in ("warn", "off"):
        w.options['check'] = check_option
        w.restart()
        w.start("PVB")
        check(w.z == -.05, "check: %s: %s" % (check_option, w.z))

if __name__ == '__main__':
    saved.base.logging.disable(saved.base.logging.CRITICAL)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "variables.cfg")
        for name, func in sorted(globals().items()):
            if name.startswith("test_"):
                func(path)
                print("ok   %s" % (name,))
    print("PASSED")
