# Sheet profiles: per-build-sheet first-layer Z offset, selectable + persistent,
# and whether the selected sheet suits the materials of a print.
#
# Each sheet stores a Live-Z DELTA from the probe's z_offset baseline (which stays
# frozen as the mechanical reference). SET_SHEET applies the active sheet's delta as a
# gcode offset (SET_GCODE_OFFSET); the start g-code re-applies it (SHEET_CHECK, or
# APPLY_SHEET) so every print starts at the selected sheet's calibrated squish;
# SHEET_SAVE_Z folds the current live babystep into the active sheet (while the print
# runs: [indx_gcode] sets the offset back to that of the sheet when it is over). Values
# persist in [save_variables] (no klippy restart -- unlike re-baking the probe z_offset).
#
# Selection is printer-side (the gcode can't know which sheet is clipped on). The
# active sheet + its offset are in get_status, so the LCD/Mainsail can show them.
#
# SHEET_CHECK holds the materials of a g-code file against the type of the sheet that
# was selected (RULES below), before anything is heated. Nothing senses the sheet: the
# check is as good as what SET_SHEET was told last, and until it was told once, no
# print is held against a sheet.
#
#   [sheets]
#   sheets: textured, smooth        # available sheet names (no spaces)
#   default_sheet: textured         # optional; defaults to the first listed
#   #type_<name>: smooth            # what a sheet is: textured, smooth, satin, nylon,
#   #                               # pp, or other (not checked). Default: its name, if
#   #                               # that is one of them, else other
#   #check: error                   # a sheet that the material of the first tool isn't
#   #                               # for: error, warn or off
import re
from . import filaments

# What Prusa says of a material on a sheet: fine, with a glue stick, or not at all.
# Any other text is what it asks for beyond that, which is told and refuses nothing.
OK, GLUE, NO = 'ok', 'glue', 'no'
TYPES = ('textured', 'smooth', 'satin', 'nylon', 'pp')
OTHER = 'other'
TYPE_NAMES = {'textured': "textured", 'smooth': "smooth PEI", 'satin': "satin",
              'nylon': "PA Nylon", 'pp': "PP"}

# The columns "Sheets" of Prusa's Filament Material Guide, as it was on 2027-01-01:
#   https://help.prusa3d.com/filament-material-guide
# None: it says nothing. A material that isn't here has no row there (PCTG, PET, PPS,
# PEBA...), and composites have an empty one. Two cells that are empty there are
# from the page of the sheet:
#   [1] https://help.prusa3d.com/article/special-pa-nylon-steel-sheet_341570
#   [2] https://help.prusa3d.com/article/satin-steel-sheet_196526 (which also calls a
#       flexible filament "fully compatible": told, not refused)
_TAPE = "PP tape on the sheet"
_PP_FIRST = "a first print with PP on a new sheet"
_GLUE_ADVISED = "a glue stick"
RULES = {
    #         textured smooth  satin          nylon    pp
    'PLA':   (OK,      OK,     OK,            NO,      _PP_FIRST),
    'PETG':  (OK,      GLUE,   OK,            OK,      OK),
    'ASA':   (GLUE,    GLUE,   OK,            NO,      OK),
    'ABS':   (GLUE,    GLUE,   OK,            NO,      OK),
    'PC':    (GLUE,    GLUE,   OK,            NO,      OK),
    'CPE':   (OK,      GLUE,   OK,            NO,      NO),
    'NGEN':  (OK,      GLUE,   OK,            NO,      NO),
    'PVA':   (OK,      OK,     OK,            NO,      OK),
    'BVOH':  (OK,      OK,     OK,            NO,      OK),
    'HIPS':  (OK,      OK,     OK,            NO,      NO),
    'PP':    (NO,      _TAPE,  None,          NO,      OK),
    'FLEX':  (OK,      GLUE,   _GLUE_ADVISED, None,    OK),    # [2]
    'PA':    (GLUE,    NO,     GLUE,          OK,      NO),    # [1]
    'PVB':   (NO,      OK,     OK,            NO,      OK),
}
# The filled ones: PETG-CF is a composite there, and no PETG
COMPOSITE = re.compile(r'CF|GF|WOOD|METAL')
ACTIONS = {'error': 'error', 'warn': 'warn', 'off': 'off'}

def find_rule(material, sheet_type):
    """What Prusa says of a material (a filament type of the slicer, or a
    variant of it: PLA+, PC Blend, PA12) on a sheet, or None"""
    # (a blank ends the name of the material: PC Blend is a PC)
    name = filaments.material_name('-'.join(material.split()))
    names = dict({n: n for n in RULES}, **filaments.ALIASES)
    # (with a letter behind it, it is another one: PCTG is no PC)
    found = [n for n in names if name.startswith(n)
             and not name[len(n):len(n) + 1].isalpha()]
    if not found or sheet_type not in TYPES:
        return None
    base = max(found, key=len)
    if COMPOSITE.search(name[len(base):]):
        return None
    return RULES[names[base]][TYPES.index(sheet_type)]

class Sheets:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        raw = config.get('sheets')
        self.names = [n.strip() for n in raw.replace(',', ' ').split() if n.strip()]
        if not self.names:
            raise config.error("[sheets] needs at least one sheet name")
        self.default = config.get('default_sheet', self.names[0])
        if self.default not in self.names:
            raise config.error(
                "[sheets] default_sheet '%s' not in sheets list" % (self.default,))
        types = {t: t for t in TYPES + (OTHER,)}
        self.types = {n: config.getchoice(
            'type_' + n.lower(), types, types.get(n.lower(), OTHER))
            for n in self.names}
        self.check = config.getchoice('check', ACTIONS, 'error')
        self.active = self.default
        # Whether somebody has selected the active one, and has said since that
        # there is a glue stick on it
        self.selected = self.glue = False
        self.offsets = {n: 0.0 for n in self.names}
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.gcode.register_command("SET_SHEET", self.cmd_SET_SHEET,
                                    desc="Select the active build sheet (NAME=, "
                                         "GLUE=1 if it has a glue stick on it)")
        self.gcode.register_command("SHEET_SAVE_Z", self.cmd_SHEET_SAVE_Z,
                                    desc="Save the current live Z offset to the active sheet")
        self.gcode.register_command("APPLY_SHEET", self.cmd_APPLY_SHEET,
                                    desc="Apply the active sheet's Z offset (used by PRINT_START)")
        self.gcode.register_command("LIST_SHEETS", self.cmd_LIST_SHEETS,
                                    desc="List build sheets and their saved Z offsets")
        self.gcode.register_command("SHEET_CHECK", self.cmd_SHEET_CHECK,
                                    desc="Hold the materials of a g-code file (FIRST=, "
                                         "MATERIALS=) against the active sheet, and "
                                         "apply its Z offset")

    def _var(self, name):
        return "sheet_" + name.lower()

    def _connect(self):
        # Load persisted offsets + active sheet from save_variables (if present).
        sv = self.printer.lookup_object('save_variables', None)
        if sv is None:
            return
        v = sv.allVariables
        for n in self.names:
            val = v.get(self._var(n))
            if val is not None:
                try:
                    self.offsets[n] = float(val)
                except (TypeError, ValueError):
                    pass
        a = v.get('sheet_active')
        if a in self.names:
            self.active = a
            self.selected = True
            # (kept by the name of the sheet: a version that knows nothing of it
            # may have selected another one since)
            self.glue = v.get('sheet_active_glue') == a

    def get_status(self, eventtime):
        return {
            'active': self.active,
            'offset': round(self.offsets.get(self.active, 0.0), 4),
            'available': list(self.names),
            'offsets': {n: round(o, 4) for n, o in self.offsets.items()},
            'types': dict(self.types),
            'selected': self.selected,
            'glue': self.glue,
        }

    def _apply(self, z):
        self.gcode.run_script_from_command("SET_GCODE_OFFSET Z=%.4f MOVE=0" % (z,))

    def _persist(self, var, value):
        # value is a numeric literal (e.g. -0.0450).
        self.gcode.run_script_from_command(
            "SAVE_VARIABLE VARIABLE=%s VALUE=%s" % (var, value))

    def cmd_SET_SHEET(self, gcmd):
        name = gcmd.get('NAME')
        if name not in self.names:
            raise gcmd.error("Unknown sheet '%s'. Available: %s"
                             % (name, ", ".join(self.names)))
        glue = bool(gcmd.get_int('GLUE', 0, minval=0, maxval=1))
        # (what can't be saved is not selected: the next start would have
        # the other one.  Both at once, or the glue would be of the other one)
        sv = self.printer.lookup_object('save_variables', None)
        if sv is not None:
            sv.save({'sheet_active': name,
                     'sheet_active_glue': name if glue else ''})
        self.active, self.glue, self.selected = name, glue, True
        self._apply(self.offsets[name])
        gcmd.respond_info("Sheet '%s' active%s (Z offset %.4f)"
                          % (name, ", with a glue stick on it" if glue else "",
                             self.offsets[name]))

    def cmd_APPLY_SHEET(self, gcmd):
        self._apply(self.offsets[self.active])

    def cmd_SHEET_SAVE_Z(self, gcmd):
        gm = self.printer.lookup_object('gcode_move')
        z = gm.get_status(self.printer.get_reactor().monotonic())['homing_origin'][2]
        self._persist(self._var(self.active), "%.4f" % (z,))
        self.offsets[self.active] = z
        gcmd.respond_info("Saved Z offset %.4f to sheet '%s'" % (z, self.active))

    def cmd_LIST_SHEETS(self, gcmd):
        lines = ["Build sheets (active: %s%s):"
                 % (self.active, "" if self.selected else ", not selected yet")]
        for n in self.names:
            mark = "*" if n == self.active else " "
            lines.append("%s %s: %.4f (%s%s)" % (
                mark, n, self.offsets[n], self.types[n],
                ", glue stick" if self.glue and n == self.active else ""))
        gcmd.respond_info("\n".join(lines))

    # The line of the start g-code: FIRST is the material of the tool that begins
    # the print, so that is on the sheet.  Of the others (MATERIALS, with commas) the
    # file doesn't tell which are: one that only prints higher up needs no sheet.
    def cmd_SHEET_CHECK(self, gcmd):
        if self.check != 'off':
            self._check(gcmd)
        self._apply(self.offsets[self.active])

    def _check(self, gcmd):
        first = gcmd.get('FIRST', '').strip()
        materials = [first] + gcmd.get('MATERIALS', '').split(',')
        # (each once, in this order)
        materials = list(dict.fromkeys(m.strip() for m in materials if m.strip()))
        if not materials:
            return
        if not self.selected:
            gcmd.respond_info("The build sheet wasn't checked, as none has been"
                              " selected yet. Run SET_SHEET NAME=<sheet> (%s)."
                              % (", ".join(self.names),))
            return
        sheet_type = self.types[self.active]
        if sheet_type == OTHER:
            return
        sheet = "'%s'" % (self.active,)
        if self.active.lower() != sheet_type:
            sheet += " (%s)" % (TYPE_NAMES[sheet_type],)
        for material in materials:
            rule = find_rule(material, sheet_type)
            if rule is None:
                gcmd.respond_info("Prusa's material guide doesn't say whether %s"
                                  " suits the build sheet %s, so that wasn't"
                                  " checked." % (material, sheet))
            elif rule == NO:
                self._unsuited(gcmd, material == first,
                    "WRONG SHEET: %s isn't for the build sheet %s that is"
                    " selected. If another sheet is on the bed, run SET_SHEET"
                    " NAME=<sheet> (%s)" % (material, sheet,
                                            ", ".join(self.names)))
            elif rule == GLUE and not self.glue:
                self._unsuited(gcmd, material == first,
                    "GLUE STICK NEEDED: %s needs one on the build sheet %s that"
                    " is selected. Once it's on, run SET_SHEET NAME=%s GLUE=1."
                    " If another sheet is on the bed, run SET_SHEET NAME=<sheet>"
                    " (%s)" % (material, sheet, self.active,
                               ", ".join(self.names)))
            elif rule not in (OK, GLUE):
                if rule == _GLUE_ADVISED and self.glue:
                    continue
                gcmd.respond_info("Warning: for %s on the build sheet %s Prusa"
                                  " advises %s." % (material, sheet, rule))

    def _unsuited(self, gcmd, is_first, msg):
        if is_first and self.check == 'error':
            raise gcmd.error(msg + ", then start the print again.")
        gcmd.respond_info("Warning: " + msg + ".")


def load_config(config):
    return Sheets(config)
