# Filament profiles: what material is loaded in each tool, and the parameters
# that material implies (nozzle / preheat / bed / chamber temps, filtration...).
#
# WHY THIS EXISTS
# ---------------
# Klipper has no material concept at all. Before this module the printer knew only
# that filament was PRESENT (the HX717 ch-B extruder sensor) -- never WHAT. Material
# was inferred from numbers inside PRINT_START ("EXTRUDER>=240 means it's a hot
# material", "CHAMBER>=45 means it needs a warm enclosure"), and LOAD/UNLOAD_FILAMENT
# used a single hardcoded 220/215 C compromise for every material on the shelf.
#
# This is the Klipper port of Prusa's model:
#   src/common/filament.cpp        -- the preset parameter table (numbers copied verbatim)
#   src/common/filament.hpp        -- FilamentTypeParameters, PresetFilamentType
#   config_store().get/set_filament_type(physical_extruder)  -- PER-TOOL loaded material
#   marlin_print_preview.cpp:241   -- check_correct_filament_type (the gcode-vs-loaded gate)
#     NOTE: upstream DELETED that function (BFW-8307, c484450b8). The behaviour survives
#     but moved into `gcode_compatibility` reporting through a CompatibilityReport, which
#     aggregates the filament check with the other gcode-compat checks. Our FILAMENT_CHECK
#     is modelled on the older standalone shape -- fine, but do not go looking for
#     check_correct_filament_type in a current checkout, it is not there.
#   filament_sensors_handler.cpp:286 -- sensor says gone -> stored type reverts to none
#   src/marlin_stubs/M865.cpp      -- the M865 gcode (compat implemented below)
#
# INDX-READY BY CONSTRUCTION (this is why the state is per-tool even though we have
# one tool today). The INDX toolchanger is 8 bare nozzles, and Prusa's own filament
# state was ALREADY per-extruder -- get_filament_type() takes a physical_extruder.
# Building this global today would mean rewriting it later, so:
#   * every piece of loaded-material state is a list indexed by tool (tools: 1 now, 8 on INDX)
#   * "no tool selected" is a first-class state (INDX idles at NoTool, and many M-codes
#     must keep working there), exposed as active_tool = -1
#   * machine-global values (bed, chamber) are RECONCILED across all loaded tools by
#     _reduce() rather than read off one tool -- with one tool that's an identity, with
#     eight it's the thing that stops two materials fighting over one bed
#   * the presence signal is looked up BY OBJECT NAME per tool (sensor_tool0: ...), not
#     hardcoded to our HX717 sensor. On INDX presence moves to 8x TMP1826 1-Wire bits
#     reported by the xBuddy Extension -- that becomes a config line, not a code change.
#
#   [filaments]
#   tools: 1                                        # physical tool count (INDX: 8)
#   sensor_tool0: hx71x_filament_sensor extruder    # optional presence source for tool 0
#   clear_on_removal: True                          # revert to unknown when filament leaves
#
# User materials / overriding a preset's numbers: either M865 (persisted) or a config
# section, e.g.
#
#   [filaments PETG-CF]
#   nozzle: 240
#   bed: 90
#   abrasive: True

import logging, re

# --- Prusa's preset table, ported verbatim from src/common/filament.cpp ------------
# (but for PCTG and for `preheat`, see below)
# Its own comment: "These temperatures correspond to slicer defaults for MBL."
#
# ONE DELIBERATE DIVERGENCE -- `preheat`. Prusa's FilamentTypeParameters defaults
# nozzle_preheat_temperature to 170 for everything and only states it explicitly for PC
# and FLEX (both 170 on a loadcell machine). Our PRINT_START has always used a LOWER
# 150 for cooler materials, because we probe with the nozzle TOUCHING the bed and 170 on
# PLA oozes onto the loadcell. The values below reproduce our existing rule exactly
# (170 if nozzle >= 240 else 150), which also happens to agree with Prusa on the two
# materials Prusa pins by hand. Do not "fix" these to 170 without re-testing the mesh.
#
# PCTG is NOT in Prusa's table: their firmware has no such preset. Its numbers are those
# of Prusa's PrusaSlicer profiles for it (PrusaResearch.ini 2.5.20, '3D-Fuel Pro PCTG',
# 'Spectrum PCTG' and 'Fiberlogy PCTG', each '@COREONE'), and where a profile has no such
# number, those of PETG above:
#   nozzle 260         temperature: 260, 260 and 265
#   preheat 170        probe_temp of the start g-code of 'CORE One INDX' (and our rule)
#   bed 85             first_layer_bed_temperature: 80, 85 and 90
#   chamber_target 40  chamber_temperature: 40 in all three
#   mvs 10             filament_max_volumetric_speed, 0.4 nozzle: 10, 12 and 12
#   heatbreak 60       as PETG: the profiles give both the same (M142 S36)
#   chamber_min, _max  as PETG: no profile has a limit (chamber_minimal_temperature 0)
# No profile of them is abrasive, and the profiles say nothing of filtration: off, as
# for PETG.
#
# `mvs` is NOT from Prusa's table -- it is our own fallback max volumetric speed,
# used to bound the LOAD_FILAMENT purge rate when the slicer does not send MVS=.
# Deliberately conservative: it is only a floor-safe guess, and the purge is capped
# at 3 mm/s regardless, so it only ever matters for the low-MVS materials.
PRESETS = {
    #        nozzle preheat  bed  hbrk  ch_min ch_max ch_tgt  filt   abras  is_flexible
    'PLA':  dict(nozzle=215, preheat=150, bed=60,  heatbreak=45, mvs=15.,
                 chamber_min=15, chamber_max=38, chamber_target=20),
    'PETG': dict(nozzle=230, preheat=150, bed=85,  heatbreak=60, mvs=12.,
                 chamber_min=15, chamber_max=45, chamber_target=30),
    'PCTG': dict(nozzle=260, preheat=170, bed=85,  heatbreak=60, mvs=10.,
                 chamber_min=15, chamber_max=45, chamber_target=40),
    'ASA':  dict(nozzle=260, preheat=170, bed=100, heatbreak=65, mvs=12.,
                 chamber_min=40, chamber_max=75, chamber_target=70, filtration=True),
    'PC':   dict(nozzle=275, preheat=170, bed=100, heatbreak=65, mvs=12.,
                 chamber_min=40, chamber_max=80, chamber_target=75, filtration=True),
    'PVB':  dict(nozzle=215, preheat=150, bed=75, mvs=8.,
                 chamber_min=15, chamber_max=38, chamber_target=20),
    'ABS':  dict(nozzle=255, preheat=170, bed=100, heatbreak=65, mvs=12.,
                 chamber_min=40, chamber_max=75, chamber_target=70, filtration=True),
    'HIPS': dict(nozzle=220, preheat=150, bed=100, mvs=12.,
                 chamber_min=40, chamber_max=75, chamber_target=70, filtration=True),
    'PP':   dict(nozzle=240, preheat=170, bed=100, mvs=8.,
                 chamber_min=30, chamber_max=70, chamber_target=60, filtration=True),
    # FLEX/TPU is the material this matters for: its real MVS is ~2.5, so the
    # otherwise-safe 3 mm/s purge would be nearly 3x over its limit.
    'FLEX': dict(nozzle=240, preheat=170, bed=50, mvs=2.5,
                 chamber_min=15, chamber_max=40, chamber_target=25, filtration=True,
                 is_flexible=True),
    'PA':   dict(nozzle=285, preheat=170, bed=100, mvs=10.,
                 chamber_min=40, chamber_max=70, chamber_target=65),
}

# Field defaults -- mirrors FilamentTypeParameters' member initialisers.
FIELDS = {
    'nozzle': 215, 'preheat': 170, 'bed': 60, 'heatbreak': 45,
    'chamber_min': None, 'chamber_max': None, 'chamber_target': None,
    'filtration': False, 'abrasive': False, 'is_flexible': False,   # is_flexible: material PROPERTY
    'mvs': 12.,
}
NUMERIC = ('nozzle', 'preheat', 'bed', 'heatbreak',
           'chamber_min', 'chamber_max', 'chamber_target')
FLOAT = ('mvs',)
BOOLEAN = ('filtration', 'abrasive', 'is_flexible')
# `is_flexible` is upstream's FINAL name and, more importantly, its final SEMANTICS:
# a material PROPERTY, not a policy. It flip-flopped upstream (do_not_autoretract ->
# is_flexible -> do_not_auto_retract -> is_flexible, src/common/filament.hpp:128).
# Consumers DERIVE behaviour from it -- "skip auto-retract", "do not yank it through the
# gears during a tip-forming unload" -- rather than the flag naming one of those actions.

# 1.75mm filament cross-section: mm3/s -> mm/s of filament.
FILAMENT_AREA = 2.405
# The rate LOAD_FILAMENT/M600 purge at when MVS imposes no tighter limit. Validated
# no-smoke 2026-07-26; Prusa's own Core One purge rate.
PURGE_RATE_CAP = 3.0
# Headroom under MVS for the purge -- MVS is a sustained-print limit, and a purge into
# air with a cold-ish path is the worst case for it.
PURGE_MVS_MARGIN = 0.8
# Purge length for a normal load/prime vs one that must clear a DIFFERENT material out of
# the melt zone.
#
# CHANGE = 60, and this one is MEASURED, not inferred. On a real PLA->PETG change on this
# machine (2026-08-30) the operator watched the extrudate through a 100mm hand purge and
# the colour transitioned at ~30mm. 60 is 2x that -- deliberate margin over an observed
# transition, not a guess. Consistent with the other data point: the 20mm auto-purge was
# visibly insufficient, which it would be, sitting below the 30mm transition.
# ⚠ Do NOT "correct" this upward to match Prusa. Stock Buddy purges 80mm on EVERY load
# (ADVANCED_PAUSE_PURGE_LENGTH 40, doubled for high-flow; Core One defaults high-flow),
# then prompts "Is color correct? / Purge more" in unbounded 80mm steps -- one fixed 80mm
# with no prompt on a headless build. Their 80 is larger because it is INDISCRIMINATE: no
# reload-vs-change distinction anywhere in their tree, and no per-machine observation. We
# have both, so we can be tighter on purpose.
#
# NORMAL = 20: a same-material re-prime has nothing to flush. Prusa still spends 80mm here
# because it cannot tell the material is unchanged; we track that (prev_material) and skip
# work it cannot skip. The load moves already push 60mm (40 slow + 20 fast) before the
# purge starts, and nothing observed suggests 20mm is short.
PURGE_LEN_NORMAL = 20.
PURGE_LEN_CHANGE = 60.

# M865 letter -> field, from src/marlin_stubs/M865.cpp's documented parameter block.
M865_FIELDS = {
    'T': 'nozzle', 'P': 'preheat', 'B': 'bed', 'H': 'heatbreak',
    'C': 'chamber_target', 'D': 'chamber_min', 'E': 'chamber_max',
    'F': 'filtration', 'A': 'abrasive', 'G': 'is_flexible',
}
# How long a removal that could not be saved waits for the next try (s)
SAVE_RETRY_TIME = 60.
# The highest temperature that M865 takes (C), if no heater takes less
M865_MAX_TEMP = 500
# What M865 has set is kept by save_variables under OVR_VAR, the name as it
# is, '_' and the field.  Until 2026-12 it was OLD_OVR_VAR, with '_' for all in
# the name that is no letter or digit: PLA+ and MY_PLA came back as other names.
OVR_VAR, OLD_OVR_VAR = 'fil_set_', 'fil_ovr_'

# Names that mean an existing preset under a different label. Our machine profile
# renders TPU as FLEX (Prusa's vendor profile sets filament_type=FLEX), but a human
# typing SET_FILAMENT or picking off the LCD will say TPU, so accept both.
ALIASES = {'TPU': 'FLEX', 'TPE': 'FLEX', 'NYLON': 'PA', 'POLYCARBONATE': 'PC'}

# Which filament a tool has beyond its material: vendor, name and colour, as
# Prusa's filament slots keep them per tool, and the filament and spool of the
# owner's inventory (Filament DB) they came from.  Set with the material
# (SET_FILAMENT ... VENDOR= NAME= COLOR= FILAMENT_ID= SPOOL_ID=) or on its own
# (SET_FILAMENT_SPOOL); whatever sets a tool's material forgets it, as a tool
# that was loaded again holds a spool that nobody has named yet.
SPOOL_FIELDS = ('vendor', 'name', 'color', 'filament_id', 'spool_id')
SPOOL_PARAMS = {'VENDOR': 'vendor', 'NAME': 'name', 'COLOR': 'color',
                'FILAMENT_ID': 'filament_id', 'SPOOL_ID': 'spool_id'}
# What a name cannot hold: G-code ends a line at ';', save_variables cannot
# store '%', and quotes and backslashes would break the stored value.
SPOOL_TEXT_DROP = re.compile(r'[\x00-\x1f\x7f"\'\\;%]')
SPOOL_TEXT_MAX = 80
SPOOL_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
# (G-code takes '#' for a comment: a colour comes as 1f5fa8, or quoted)
SPOOL_COLOR_RE = re.compile(r'^#?([0-9A-Fa-f]{6})$')

NONE = '---'          # Prusa's own name for "nothing loaded" (none_filament_parameters)
NO_TOOL = -1          # INDX idles here; Marlin calls it NoTool


def material_name(raw):
    """A material as it is noted: PLA for 'pla ', NONE for nothing."""
    name = re.sub(r'[^A-Za-z0-9+_-]', '', (raw or '').strip()).upper()
    return name or NONE


def clean_spool(raw):
    """The fields of a spool as they may be kept: names without what G-code and
    save_variables cannot carry, ids of letters, digits, '-' and '_', a colour
    as #rrggbb. A field that is not like that is left out. None when nothing is
    left."""
    out = {}
    for f in SPOOL_FIELDS:
        v = raw.get(f)
        if v is None:
            continue
        v = str(v).strip()
        if f in ('vendor', 'name'):
            v = ' '.join(SPOOL_TEXT_DROP.sub('', v).split())[:SPOOL_TEXT_MAX]
        elif f == 'color':
            m = SPOOL_COLOR_RE.match(v)
            v = '#' + m.group(1).lower() if m else ''
        elif not SPOOL_ID_RE.match(v):
            v = ''
        if v:
            out[f] = v
    return out or None


class Filaments:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.tools = config.getint('tools', 1, minval=1, maxval=8)
        self.clear_on_removal = config.getboolean('clear_on_removal', True)
        # Presence source per tool, by object name. Absent -> that tool never
        # auto-clears (which is the safe direction: we keep believing the last
        # thing we were told rather than silently forgetting it).
        self.sensors = [config.get('sensor_tool%d' % (i,), None)
                        for i in range(self.tools)]
        self._sensor_objs = [None] * self.tools
        self._present = [None] * self.tools
        # gone[tool]: its filament left the sensor and is not back, which was
        # in a print or in a load: looked at once that is over
        self._gone = [False] * self.tools

        # loaded[tool] = material name, or NONE when nothing/unknown is loaded.
        self.loaded = [NONE] * self.tools
        # swapped[tool]: the record was cleared BY A REMOVAL, so something may now be
        # loaded that nobody has identified. Distinct from NONE-because-never-known,
        # and the distinction is load-bearing -- see cmd_FILAMENT_CHECK.
        self.swapped = [False] * self.tools
        # prev_material[tool]: the last REAL material this tool held before the current
        # one. Kept across the NONE interlude that a removal creates, which is the whole
        # point -- at SET_FILAMENT time the outgoing material has already been cleared by
        # the sensor, so without this we could not tell a material CHANGE (PLA -> PETG,
        # needs a long purge to clear the old melt) from a reload of the SAME material
        # (needs only the standard prime). Cleared by FILAMENT_PURGED once a load has
        # actually purged for it.
        self.prev_material = [NONE] * self.tools
        # Per-print MVS from the slicer (FILAMENT_CHECK MVS=). NOT persisted -- it
        # arrives with every print and is more current than any table we hold.
        self.mvs = [None] * self.tools
        # spool[tool]: which filament it is (SPOOL_FIELDS), or None when nobody
        # said. Persisted, and forgotten whenever the tool's material is set.
        self.spool = [None] * self.tools
        # changes[tool]: how often its material was set or forgotten, also the
        # same again, or its spool was, or its filament came back to a sensor
        # that it had left in a print or in a load, where nothing is forgotten
        # (pulled out and pushed in by hand: it may be another one).  Not when
        # it leaves: a spool that ran out fed all that the tool used.  Not
        # persisted: what counts is that it moved between two looks, as at the
        # start and the end of a print (the record of used filament: a spool
        # that changed in between is not charged).
        self.changes = [0] * self.tools
        # out[tool]: M600 has pulled its filament out, and the new one is not
        # fed yet. What is kept over a restart says "empty" then, while loaded
        # and spool stay as they are: the load of the change goes by them, and
        # so does a screen that asks for a spool of the same material. If the
        # print is over first, the tool is empty.
        self.out = [False] * self.tools
        # (tools of which that could not be saved)
        self._out_unsaved = set()
        # adopted[tool]: the print that runs gave it its material, as none was
        # recorded (the value: what prev_material was). See _check.
        self._adopted = {}
        # Per-material parameter overrides (M865 / [filaments NAME] sections).
        self.overrides = {}
        # What was saved under OLD_OVR_VAR: the name with '-' for all that is no
        # letter or digit -> the name in overrides
        self.old_names = {}
        # Saved values that this printer can't heat to: told once it is ready
        self.left_out = []
        # NOTE the prefix is 'filaments ', not 'filament ': Klipper resolves a section
        # `[filament X]` to a module named filament.py, which does not exist. Prefix
        # sections have to share this module's own name.
        for c in config.get_prefix_sections('filaments '):
            self._load_override_section(c)

        self.printer.register_event_handler("klippy:connect", self._handle_connect)
        self.printer.register_event_handler("klippy:ready", self._handle_ready)
        self.printer.register_event_handler("indx_toolchanger:job",
                                            self._handle_job)

        self.gcode.register_command(
            "SET_FILAMENT", self.cmd_SET_FILAMENT,
            desc="Set which material is loaded (TYPE=, optional TOOL=)")
        self.gcode.register_command(
            "FILAMENT_PURGED", self.cmd_FILAMENT_PURGED,
            desc="Clear the material-change purge flag (LOAD_FILAMENT calls this after purging)")
        self.gcode.register_command(
            "CLEAR_FILAMENT", self.cmd_CLEAR_FILAMENT,
            desc="Forget the loaded material for a tool (optional TOOL=)")
        self.gcode.register_command(
            "QUERY_FILAMENT", self.cmd_QUERY_FILAMENT,
            desc="Report the loaded material and its parameters")
        self.gcode.register_command(
            "LIST_FILAMENTS", self.cmd_LIST_FILAMENTS,
            desc="List known materials and what is loaded where")
        self.gcode.register_command(
            "FILAMENT_CHECK", self.cmd_FILAMENT_CHECK,
            desc="Compare the material of a g-code file with what is loaded, "
                 "for a tool of the file (TOOL=, MATERIAL=)")
        self.gcode.register_command(
            "SET_FILAMENT_SPOOL", self.cmd_SET_FILAMENT_SPOOL,
            desc="Set which filament a tool's material is: VENDOR= NAME= "
                 "COLOR= FILAMENT_ID= SPOOL_ID= (optional TOOL=; none of "
                 "them: forget it)")
        self.gcode.register_command(
            "M865", self.cmd_M865,
            desc="Prusa M865: manage filament types and their parameters")
        self.gcode.register_command(
            "_NOTE_FILAMENT_OUT", self.cmd__NOTE_FILAMENT_OUT,
            desc="Note that M600 has pulled out a tool's filament (OUT=1) or "
                 "feeds the new one (OUT=0)")
        self.gcode.register_command(
            "_FILAMENT_MATERIAL_CHECK", self.cmd__FILAMENT_MATERIAL_CHECK,
            desc="Raise an error if a material can't be loaded into a tool")

    # --- material name handling ---------------------------------------------------
    def _normalise(self, raw):
        """PLA/petg/'PETG-CF' -> a known preset name where possible.

        Slicer profiles carry names like PETG-CF, PLA+, PA6-CF. A preset or an
        alias with more behind it that is no letter (_is_variant) gets those to
        the right parameters instead of dropping them to unknown. A name that
        goes on with a letter is another material, here as for a load: PCTG
        took the chamber and the filtration of PC by its first two letters, and
        the chamber vent closed for it (#563). An unmatched name is still
        REMEMBERED verbatim -- it has no parameters, but it can still catch a
        gcode-vs-loaded mismatch, which is the higher-value half of knowing what
        is loaded.
        """
        name = material_name(raw)
        if name == NONE:
            return NONE, None
        # ORDER IS LOAD-BEARING. This used to read `if name in self.overrides or name in
        # PRESETS`, which made an override on a NON-preset name return itself as the base --
        # and `params()` then found that base absent from PRESETS and never applied it. So
        # `[filaments TPU] nozzle: 215` silently detached TPU from FLEX: is_flexible True->False
        # (losing the slow load/unload cap AND the capped PAUSE retract) and mvs 2.5->12.0,
        # ~5x over TPU's real limit. Same for `[filaments PETG-CF]`, which lost PETG's bed 85.
        # The docstring at params() has always CLAIMED overrides layer onto the base preset;
        # for alias and prefix names it did not. Resolve the base FIRST, then let params()
        # layer overrides on top -- which is what it already does.
        if name in PRESETS:
            return name, name
        if name in ALIASES:
            return name, ALIASES[name]
        # (a preset or an alias as the variant that a load takes: PETG-CF,
        # TPU-95A)
        cands = {p: p for p in PRESETS if self._is_variant(name, p)}
        cands.update({a: p for a, p in ALIASES.items()
                      if self._is_variant(name, a)})
        if cands:
            return name, cands[max(cands, key=len)]
        # A wholly NOVEL override name has no base preset to inherit, so it keeps itself as
        # base and params() gives it DEFAULTS + its own values. That is the mechanism working
        # as intended -- but it means a FLEXIBLE material defined this way must set
        # is_flexible and mvs explicitly, or it is handled as a rigid one.
        if self._own_name(name) is not None:
            return name, name
        return name, None

    def _is_variant(self, name, of):
        """PETG-CF, PLA+, PA6-CF of PETG, PLA, PA: no letter follows. (With one
        it is another material: PCTG is no PC, PPS no PP, PAHT no PA.)"""
        return (name.startswith(of) and name != of
                and not name[len(of)].isalpha())

    def why_not_loadable(self, raw):
        """None if a tool may be loaded with a material of this name, else what
        is wrong with it. (SET_FILAMENT notes any name: this is for what heats
        and feeds by it.)"""
        name, _ = self._normalise(raw)
        if name == NONE or name != raw.upper():
            # (what SET_FILAMENT would note is another name)
            return ("not a valid material name (only letters, digits, '+', "
                    "'-' and '_')")
        if name in self._available() or any(
                self._is_variant(name, known)
                for known in list(PRESETS) + list(ALIASES)):
            return None
        return ("not a material in [filaments]. Choose one from "
                "LIST_FILAMENTS with FILAMENT=, or add a [filaments %s] "
                "section with its temperatures" % (name,))

    def _available(self):
        """The names that a menu offers"""
        return sorted(set(PRESETS) | set(self.overrides) | set(ALIASES))

    def params(self, name):
        """Merged parameters for a material name: defaults <- preset <- overrides."""
        _, base = self._normalise(name)
        p = dict(FIELDS)
        if base in PRESETS:
            p.update(PRESETS[base])
        # An override may target the alias (PETG-CF) or the base preset (PETG);
        # the more specific one wins.
        for key in (base, name):
            own = self._own_name(key) if key else None
            if own is not None:
                p.update(self.overrides[own])
        return p

    def _own_name(self, name):
        """The name in overrides that has a material's own parameters, or None.
        (Those of an older version count for each name that they may be of.)"""
        if name in self.overrides:
            return name
        return self.old_names.get(re.sub(r'[^A-Z0-9]', '-', name))

    def base_preset(self, name):
        """The preset a material name takes its parameters from, None if there is none."""
        _, base = self._normalise(name)
        return base if base in PRESETS else None

    def get_material(self, tool):
        """What is loaded in a tool, None if that is not known."""
        if not 0 <= tool < self.tools or self.loaded[tool] == NONE:
            return None
        return self.loaded[tool]

    def is_same(self, a, b):
        """Whether two materials are the same: one name, or two for one material (TPU
        is FLEX) unless this printer has another nozzle or bed temperature for one."""
        if a == b:
            return True
        if ALIASES.get(a, a) != ALIASES.get(b, b):
            return False
        pa, pb = self.params(a), self.params(b)
        return (pa['nozzle'], pa['bed']) == (pb['nozzle'], pb['bed'])

    def known(self, name):
        _, base = self._normalise(name)
        return base is not None or self._own_name(name) is not None

    # --- config / persistence -----------------------------------------------------
    def _load_override_section(self, c):
        name = c.get_name().split(None, 1)[1].strip().upper()
        ovr = {}
        for f in NUMERIC:
            v = c.getint(f, None)
            if v is not None:
                ovr[f] = v
        for f in FLOAT:
            v = c.getfloat(f, None)
            if v is not None:
                ovr[f] = v
        for f in BOOLEAN:
            v = c.getboolean(f, None)
            if v is not None:
                ovr[f] = v
        self.overrides.setdefault(name, {}).update(ovr)

    def _var_tool(self, tool):
        return 'fil_tool%d' % (tool,)

    def _var_swapped(self, tool):
        return 'fil_swapped%d' % (tool,)

    def _var_spool(self, tool):
        return 'fil_spool%d' % (tool,)

    def _var_ovr(self, name, field):
        return '%s%s_%s' % (OVR_VAR, name.lower(), field)

    def _old_var_ovr(self, name, field):
        return '%s%s_%s' % (OLD_OVR_VAR,
                            re.sub(r'[^A-Za-z0-9]', '_', name).lower(), field)

    def _save(self, values):
        """Save these variables: all of them, or none and an error. What is shown
        is changed after that, and is what the next start finds (#519)."""
        sv = self.printer.lookup_object('save_variables', None)
        if sv is not None:
            sv.save(values)

    def _handle_connect(self):
        sv = self.printer.lookup_object('save_variables', None)
        if sv is not None:
            v = sv.allVariables
            for i in range(self.tools):
                val = v.get(self._var_tool(i))
                if isinstance(val, str) and val:
                    self.loaded[i] = val.upper()
                # Must persist: a swap followed by a power cycle is exactly the case
                # where the printer would otherwise forget that it does not know.
                self.swapped[i] = bool(v.get(self._var_swapped(i), 0))
                sp = v.get(self._var_spool(i))
                if isinstance(sp, dict) and self.loaded[i] != NONE:
                    self.spool[i] = clean_spool(sp)
            # Restore persisted per-material overrides (M865-set).
            self._restore_overrides(v)
        # Safety: a preset must not ask for more than the heaters can deliver.
        # Prusa does this at compile time (temperatures_are_within_spec static_assert);
        # here it is a connect-time check. Read from the heater objects, NOT from
        # configfile's status 'settings' -- that is built from access_tracking and is
        # not populated yet this early.
        # (What M865 has saved was looked at before: it does not stop klippy.)
        limits = self._limits()
        for name in list(PRESETS) + list(self.overrides):
            p = self.params(name)
            nozzle = max(p['nozzle'], p['preheat'])
            if nozzle > limits.get('nozzle', nozzle):
                raise self.printer.config_error(
                    "[filaments] '%s' wants nozzle %dC but extruder max_temp"
                    " is %.0fC"
                    % (name, nozzle, limits['nozzle'] + 5))
            if p['bed'] > limits.get('bed', p['bed']):
                raise self.printer.config_error(
                    "[filaments] '%s' wants bed %dC but heater_bed max_temp"
                    " is %.0fC"
                    % (name, p['bed'], limits['bed'] + 5))

    def _limits(self):
        """The highest temperature that a material may ask for, by field: 5C
        below max_temp. (A heater that is not there limits nothing.)"""
        out = {}
        try:
            emax = self.printer.lookup_object('extruder').get_heater().max_temp
            out['nozzle'] = out['preheat'] = emax - 5
        except Exception:
            pass
        try:
            bed = self.printer.lookup_object('heater_bed')
            out['bed'] = bed.heater.max_temp - 5
        except Exception:
            pass
        return out

    def _restore_overrides(self, variables):
        limits = self._limits()
        # (what is saved under the name as it is comes last: it is the newer)
        for prefix in (OLD_OVR_VAR, OVR_VAR):
            for key, val in sorted(variables.items()):
                if not key.startswith(prefix):
                    continue
                if val is None:
                    continue      # tombstone written by `M865 R`: cleared
                body = key[len(prefix):]
                f = next((f for f in FIELDS if body.endswith('_' + f)), None)
                if f is None:
                    continue
                mat = body[:-(len(f) + 1)].upper()
                old = None
                if prefix == OLD_OVR_VAR:
                    old = mat.replace('_', '-')
                    # (PLA+ and ABS+ are names, PLA- is none)
                    mat = old[:-1] + '+' if old.endswith('-') else old
                if (not isinstance(val, (int, float))
                        or val > limits.get(f, val)):
                    self.left_out.append((mat, f, val))
                    continue
                self.overrides.setdefault(mat, {})[f] = val
                if old is not None:
                    self.old_names[old] = mat

    def _handle_ready(self):
        for i, sname in enumerate(self.sensors):
            if sname:
                self._sensor_objs[i] = self.printer.lookup_object(sname, None)
                if self._sensor_objs[i] is None:
                    raise self.printer.config_error(
                        "[filaments] sensor_tool%d: no such object '%s'" % (i, sname))
        reactor = self.printer.get_reactor()
        reactor.register_timer(self._poll, reactor.monotonic() + 2.)
        self._report_left_out()

    def _report_left_out(self):
        limits = self._limits()
        for name, field, val in self.left_out:
            msg = ("The saved %s setting for %s (%s) was ignored because this "
                   "printer allows %d C at most. Set it again with M865, or "
                   "run M865 S\"%s\" R to go back to the defaults."
                   % (field, name, val, limits[field], name)
                   if isinstance(val, (int, float)) else
                   "The saved %s setting for %s (%s) was ignored because it "
                   "isn't a number. Set it again with M865."
                   % (field, name, val))
            logging.info("filaments: %s", msg)
            self.gcode.respond_info(msg)

    # --- presence tracking ---------------------------------------------------------
    _save_time = 0.             # a removal that could not be saved waits until then

    def _poll(self, eventtime):
        """Prusa reverts a tool's stored type to none when its sensor says the filament
        left (filament_sensors_handler.cpp:286). Same idea, with two guards:

        1. IDLE ONLY. Our tool-0 sensor shares the loadcell's HX717 and is mode-switched
           (ch B idle, ch A while probing), so mid-print readings are not trustworthy
           enough to erase state on. A false 'absent' during a print would silently
           forget the material and take the chamber/bed reconciliation with it.
           (A print of a file or of a host, running or paused: see _printing.)
           What left in a print and is not back when it is over is forgotten
           then: a spool that ran out. So is what left after a load has fed it,
           before "Feed again": see _loading.
        2. A tool with no configured sensor never auto-clears, and what a sensor
           without a reading says counts for nothing: see _sees_filament.

        Insert does NOT auto-set a material -- the printer cannot see colour or type, so
        it waits to be told (SET_FILAMENT / the LCD menu / PRINT_START's MATERIAL=).

        What is out, by this or by M600, and could not be saved, is saved later.
        """
        if self._out_unsaved and eventtime >= self._save_time:
            try:
                for tool in list(self._out_unsaved):
                    self._save_out(tool)
            except self.printer.command_error:
                self._save_time = eventtime + SAVE_RETRY_TIME
        if self.clear_on_removal:
            for i, obj in enumerate(self._sensor_objs):
                if obj is None:
                    continue
                present = self._sees_filament(obj, eventtime)
                if present is None:
                    continue
                prev, self._present[i] = self._present[i], present
                if present:
                    # Back at a sensor that it had left in a print or in a
                    # load: one change, as it may be another filament.  (What
                    # left and stays out is none: it ran out, and is forgotten
                    # below.  What M600 has out counts once its change is
                    # over.  It says so before it pulls the filament back,
                    # which can bring the end of one that ran out to the
                    # sensor again)
                    if self._gone[i] and not self.out[i]:
                        self.changes[i] += 1
                    self._gone[i] = False
                elif prev:
                    self._gone[i] = True
                if not self._gone[i] or self.loaded[i] == NONE:
                    self._gone[i] = False
                elif not self._printing() and not self._loading(i):
                    gone = self.loaded[i]
                    # swapped=True: whatever goes in next is UNIDENTIFIED, and the
                    # printer must not later guess it from a gcode file.
                    try:
                        self._set(i, NONE, swapped=True)
                    except self.printer.command_error as e:
                        # (an error of a timer would shut klippy down. It is out
                        # all the same, also if the next one is in soon)
                        self._set(i, NONE, swapped=True, save=False)
                        self._out_unsaved.add(i)
                        self._save_time = eventtime + SAVE_RETRY_TIME
                        self.gcode.respond_info(
                            "The printer can't save that tool %d is empty: %s. "
                            "It will try again in a minute." % (i, e))
                    self.gcode.respond_info(
                        "Filament was removed from tool %d or ran out, so the "
                        "printer forgot '%s'. LOAD_FILAMENT sets the new "
                        "material. If you load without it, run SET_FILAMENT "
                        "TYPE=<material> afterward." % (i, gone))
        return eventtime + 2.

    def _sees_filament(self, obj, eventtime):
        """Whether a sensor sees filament, None if nobody knows: it is off, or
        it says itself that it has no reading (those of
        [indx_filament_sensors]: not calibrated, not connected, not read yet).
        """
        try:
            st = obj.get_status(eventtime)
            present = bool(st['filament_detected'])
        except Exception:
            return None
        if (not st.get('enabled', True)
                or st.get('state', 'has_filament') not in ('has_filament',
                                                           'no_filament')):
            return None
        return present

    def _loading(self, tool):
        """Whether LOAD_FILAMENT has fed this tool and is not done: before "Feed
        again" the filament may be out for a moment, for a new tip, and what the
        load has noted holds."""
        changer = self.printer.lookup_object('indx_toolchanger', None)
        return changer is not None and changer.get_fed_tool() == tool

    def _handle_job(self, number, source, state, prev_state):
        """A print that is over with a filament change that was not finished:
        the tool is empty. (It is saved as that already, by
        cmd__NOTE_FILAMENT_OUT. Nothing is written here: whatever looks at the
        job can send this, a status as well.)"""
        if state != 'none':
            return
        self._adopted.clear()
        for tool in range(self.tools):
            if self.out[tool]:
                self._set(tool, NONE, save=False)
                self.gcode.respond_info(
                    "The filament change of tool %d wasn't finished, so the "
                    "tool is now recorded as empty." % (tool,))

    def _printing(self):
        """Whether a print runs or is paused: one of a file, or one that a host streams
        line by line. print_stats says 'standby' for that one, [indx_toolchanger] knows
        of it (#376). A pause of klippy with no print at all is none: nobody prints."""
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            # (fresh=False: this is asked by a timer, and the check of the host's
            # stream is the changer's own)
            return changer.current_job(fresh=False)[2] != 'none'
        ps = self.printer.lookup_object('print_stats', None)
        if ps is None:
            return False
        eventtime = self.printer.get_reactor().monotonic()
        try:
            return ps.get_status(eventtime)['state'] in ('printing', 'paused')
        except Exception:
            return False

    def _set(self, tool, name, swapped=False, save=True, spool=None):
        sp = clean_spool(spool) if spool else None
        if save:
            self._save({self._var_tool(tool): name, self._var_spool(tool): sp,
                        self._var_swapped(tool): int(swapped)})
            self._out_unsaved.discard(tool)
        if self.loaded[tool] != name:
            self.mvs[tool] = None      # a slicer MVS belongs to the material it came with
            # Remember the outgoing material, but ONLY when it was a real one -- a removal
            # sets NONE, and overwriting with NONE there would erase exactly the fact we
            # need (that PLA was in the machine before PETG went in).
            if self.loaded[tool] != NONE:
                self.prev_material[tool] = self.loaded[tool]
        self.loaded[tool] = name
        self._adopted.pop(tool, None)
        was_out = self.out[tool]
        self.out[tool] = self._gone[tool] = False
        self.swapped[tool] = swapped
        # (a material that is set is a spool that was not named with it.  It is
        # one change, also where none was named before.  Not a tool that is
        # empty as nothing came after what M600 pulled out: that one's spool
        # may be forgotten already, as a screen asks for the next one, and is
        # charged for the print if it is one change in all, see usage_of of
        # filament_db_bridge.py)
        if self.spool[tool] is not None or not (was_out and name == NONE):
            self.changes[tool] += 1
        self.spool[tool] = sp
        if sp is not None:
            self.changes[tool] += 1

    # --- which filament ------------------------------------------------------------
    def _spool_from(self, gcmd):
        """The spool fields of a command, as given (None: none of them given)."""
        given = {f: gcmd.get(p, None) for p, f in SPOOL_PARAMS.items()}
        if all(v is None for v in given.values()):
            return None
        bad = [p for p, f in SPOOL_PARAMS.items()
               if f in ('color', 'filament_id', 'spool_id') and given[f]
               and not (SPOOL_COLOR_RE if f == 'color' else SPOOL_ID_RE)
               .match(given[f].strip())]
        if bad:
            raise gcmd.error("%s isn't a color (rrggbb) or an ID (letters, "
                             "digits, - and _)" % (", ".join(bad),))
        return given

    def _set_spool(self, tool, raw):
        sp = clean_spool(raw) if raw else None
        if sp == self.spool[tool]:
            return
        self._save({self._var_spool(tool): sp})
        self.spool[tool] = sp
        self.changes[tool] += 1

    def _spool_text(self, tool):
        sp = self.spool[tool]
        if not sp:
            return ""
        what = " ".join(x for x in (sp.get('vendor'), sp.get('name')) if x)
        return " -- %s%s" % (what or "a spool",
                             " (%s)" % sp['color'] if sp.get('color') else "")

    def _slots(self):
        """Per tool, what it holds: the material and which filament it is."""
        out = []
        for i in range(self.tools):
            sp = self.spool[i] or {}
            d = {'material': self.loaded[i], 'changes': self.changes[i]}
            for f in SPOOL_FIELDS:
                d[f] = sp.get(f)
            out.append(d)
        return out

    # --- purge rate ------------------------------------------------------------------
    def _effective_mvs(self, tool):
        """Best available max volumetric speed for a tool, mm3/s.

        Preference: the slicer's per-print MVS (most current) > the material's table
        value > the global default. See _sane_mvs for why the slicer's value is not
        trusted blindly.
        """
        if tool != NO_TOOL and self.mvs[tool] is not None:
            return self.mvs[tool]
        name = NONE if tool == NO_TOOL else self.loaded[tool]
        return self.params(name)['mvs'] if name != NONE else FIELDS['mvs']

    def _sane_mvs(self, raw):
        """Filter a slicer-supplied MVS. Returns None if it should be ignored.

        Two documented OrcaSlicer quirks (from the slicer chat, 2026-08-30):
          0    means "no limit" in Orca, NOT zero speed -- so it tells us nothing.
          >=100 is the flow-calibration placeholder (Orca temporarily writes 200 into
               the filament profile and it can persist to the file), not a material limit.
        """
        try:
            v = float(raw)
        except (TypeError, ValueError):
            return None
        return v if 0. < v < 100. else None

    def purge_rate(self, tool=None):
        """Filament feed rate for a purge, mm/s -- min(3 mm/s, 80% of MVS).

        The 3 mm/s cap is the validated no-smoke rate and is what almost every
        material lands on. The MVS term only bites for genuinely slow materials:
        FLEX at MVS 2.5 comes out at ~0.83 mm/s, where the flat 3 mm/s would have
        been ~2.9x over its limit.
        """
        if tool is None:
            tool = self.active_tool()
        limit = PURGE_MVS_MARGIN * self._effective_mvs(tool) / FILAMENT_AREA
        return min(PURGE_RATE_CAP, limit)

    def safe_purge_rate(self):
        """The slowest rate ANY known material needs -- for purging something we cannot
        identify (a load with no TYPE=, after a swap).

        The generic default is wrong here. We cannot rule out FLEX/TPU (MVS 2.5), and the
        3 mm/s cap is ~2.9x over its limit. Purging too slow costs seconds; purging too
        fast smokes or jams. So when we do not know, assume the most demanding material.
        """
        mvs = [self.params(n)['mvs']
               for n in list(PRESETS) + list(self.overrides)]
        return min(PURGE_RATE_CAP,
                   PURGE_MVS_MARGIN * min(mvs or [FIELDS['mvs']]) / FILAMENT_AREA)

    # --- tool selection ------------------------------------------------------------
    def active_tool(self):
        """Which physical tool is selected.

        THE INDX SEAM. With one tool and no tool changer the answer is always 0. With
        an [indx_toolchanger] it is the tool whose nozzle is in the head, and NO_TOOL
        when the head is empty or holds a nozzle of unknown identity -- INDX idles with
        no nozzle picked up and the LCD/menus and plain M-codes have to keep working in
        that state.
        """
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            tool = changer.get_held_tool()[1]
            if tool is None or tool >= self.tools:
                return NO_TOOL
            return tool
        return 0 if self.tools == 1 else self._active_tool

    _active_tool = 0

    def _resolve_tool(self, gcmd, allow_none=False):
        t = gcmd.get_int('TOOL', self.active_tool())
        if t == NO_TOOL and allow_none:
            return t
        if t == NO_TOOL and gcmd.get('TOOL', None) is None:
            raise gcmd.error("No tool is selected. Add TOOL=<0..%d>"
                             % (self.tools - 1,))
        if t < 0 or t >= self.tools:
            raise gcmd.error("TOOL=%d is out of range (0..%d)"
                             % (t, self.tools - 1))
        return t

    # --- machine-global reconciliation ---------------------------------------------
    def _reduce(self):
        """Collapse every loaded tool's parameters into the machine-wide values.

        With one tool this is an identity and the rules below never actually fire.
        They exist so INDX does not need this rewritten: there is one bed and one
        chamber, and eight tools can disagree about them.

          bed / chamber_min / chamber_target -> MAX  (the neediest material wins;
              running ABS at PLA's bed temp warps it)
          chamber_max                        -> MIN  (the vent ceiling belongs to the
              most heat-sensitive material loaded; PLA in the chamber caps it at 38
              even if ASA would tolerate 75)
          filtration / abrasive              -> ANY

        Those two chamber rules can collide: ASA wants >=40 and PLA cannot exceed 38,
        so loading both leaves an EMPTY window (min 40 > max 38) -- the materials are
        genuinely not co-printable in one chamber. Rather than emit a nonsense target,
        that is flagged as chamber_conflict for the caller to refuse on. Unreachable
        with one tool; it is here so INDX cannot inherit the silent-nonsense version.
        """
        mats = [n for n in self.loaded if n != NONE]
        out = {'bed': None, 'chamber_min': None, 'chamber_max': None,
               'chamber_target': None, 'filtration': False, 'abrasive': False,
               'chamber_conflict': False}
        for n in mats:
            p = self.params(n)
            for f, op in (('bed', max), ('chamber_min', max),
                          ('chamber_target', max), ('chamber_max', min)):
                v = p.get(f)
                if v is None:
                    continue
                out[f] = v if out[f] is None else op(out[f], v)
            out['filtration'] = out['filtration'] or p['filtration']
            out['abrasive'] = out['abrasive'] or p['abrasive']
        lo, hi = out['chamber_min'], out['chamber_max']
        if lo is not None and hi is not None and lo > hi:
            out['chamber_conflict'] = True
            # Keep the target inside the ceiling so nothing downstream commands a
            # temperature the coolest-running material cannot survive.
            out['chamber_target'] = hi
        return out

    def get_status(self, eventtime):
        tool = self.active_tool()
        name = NONE if tool == NO_TOOL else self.loaded[tool]
        p = self.params(name) if name != NONE else dict(FIELDS)
        # === STATE FIELDS -- READ THIS TABLE BEFORE KEYING A UI OFF ANY OF THEM ===
        # There are FOUR states, not two, and the obvious-looking field is the wrong one:
        #
        #   situation                | name          | material_unknown | must_declare | has_params
        #   -------------------------|---------------|------------------|--------------|-----------
        #   material loaded          | PLA           | False            | False        | True
        #   cold start/CLEAR_FILAMENT| ---           | True             | False        | False
        #   filament physically gone | ---           | True             | **True**     | False
        #   loaded, no preset for it | PEI-1010-CF   | False            | False        | **False**
        #
        # The last row is the trap, and it already produced a wrong badge in the Mainsail UI:
        # an unrecognised name IS recorded (the printer knows exactly what is loaded and will
        # display it) but we have no parameters for it. So:
        #   * "do we know what is loaded?"          -> material_unknown   (NOT has_parameters)
        #   * "will a print refuse to start?"       -> must_declare_material
        #   * "do we have temps for this material?" -> has_parameters  -- a WEAKER, different
        #     warning; word it "no profile for <name>", never "material not set", because a
        #     name IS present and the useful action is a [filaments <NAME>] section or M865.
        # FILAMENT_CHECK itself branches on `loaded == NONE` and then the swapped flag; it
        # never consults has_parameters at all.
        unknown = (name == NONE)
        st = {
            'active_tool': tool,
            'name': name,                       # active tool's material (LCD reads this)
            # --- the three fields to actually use ---
            'material_unknown': unknown,        # nothing recorded for this tool
            'must_declare_material': (tool != NO_TOOL and self.swapped[tool]),
            'has_parameters': self.known(name),
            # --- DEPRECATED ALIASES, kept so already-shipped consumers do not silently break.
            # Both were misread in practice: `known` reads as "we know what is loaded" but means
            # "we have parameters", and `awaiting_material` reads as "material unknown" but means
            # the much narrower "it was removed and nobody said what replaced it". A consumer
            # keying on either alone is wrong in at least one of the four states above. Prefer
            # the three fields above; these two may be removed once no consumer uses them.
            'known': self.known(name),                                    # -> has_parameters
            'awaiting_material': (tool != NO_TOOL and self.swapped[tool]),  # -> must_declare_material
            'loaded': list(self.loaded),        # per-tool, INDX-ready
            # per tool: M600 has pulled its filament out, and the new one is not
            # fed yet. (loaded says what the tool had, and gets again.)
            'out': list(self.out),
            # per tool: {material, vendor, name, color, filament_id, spool_id}; the
            # last five are None while nobody said which filament it is
            'slots': self._slots(),
            # ALIASES belong here: SET_FILAMENT TYPE=TPU has always worked, but TPU was
            # absent from this list, so Mainsail's material panel and the LCD menu -- both
            # of which render exactly this -- could not OFFER it. The list was claiming to
            # be the selectable names while omitting valid ones. (Prefix matches like
            # PETG-CF stay out: they are open-ended and cannot be enumerated.
            # A load takes them all the same: why_not_loadable.)
            'available': self._available(),
            'tools': self.tools,
            # Active tool's parameters, flattened for easy Jinja access.
            'nozzle': p['nozzle'],
            'load_temp': p['nozzle'],           # Prusa loads at the material's nozzle temp
            'preheat': p['preheat'],            # probe / MBL temp
            'heatbreak': p['heatbreak'],
            'is_flexible': p['is_flexible'],
            # A material CHANGE needs far more purge than a reload: the old material is
            # still in the melt zone and the hot end holds ~roughly this much. 20mm (the
            # standard prime) leaves a PLA/PETG blend in the first cm of the next print.
            'material_changed': self._material_changed(tool),
            'purge_len': (PURGE_LEN_CHANGE if self._material_changed(tool)
                          else PURGE_LEN_NORMAL),
            'mvs': round(self._effective_mvs(tool), 2),
            # Ready to drop straight into a `G1 E.. F{...}` -- mm/min, not mm/s.
            'purge_feedrate': int(round(self.purge_rate(tool) * 60.)),
            # Use this one whenever the material being loaded is NOT known.
            'safe_purge_feedrate': int(round(self.safe_purge_rate() * 60.)),
        }
        st.update(self._reduce())               # bed / chamber_* / filtration / abrasive
        return st

    # --- commands ------------------------------------------------------------------
    def cmd_SET_FILAMENT(self, gcmd):
        raw = gcmd.get('TYPE')
        tool = self._resolve_tool(gcmd)
        spool = self._spool_from(gcmd)
        name, base = self._normalise(raw)
        if name == NONE:
            if spool is not None:
                raise gcmd.error("Tool %d: a spool needs a material (TYPE=)" % (tool,))
            self._set(tool, NONE)
            gcmd.respond_info("Tool %d: material cleared" % (tool,))
            return
        self._set(tool, name, spool=spool)
        p = self.params(name)
        if base is None and name not in self.overrides:
            gcmd.respond_info(
                "Tool %d: '%s'%s was saved, but it isn't a known material, so "
                "the printer has no temperatures for it. Add [filaments %s], "
                "or set them with M865. Known: %s"
                % (tool, name, self._spool_text(tool), name,
                   ", ".join(sorted(PRESETS))))
            return
        via = "" if base == name else " (parameters from %s)" % (base,)
        gcmd.respond_info(
            "Tool %d: %s%s%s -- nozzle %dC, bed %dC, probe %dC%s"
            % (tool, name, via, self._spool_text(tool), p['nozzle'], p['bed'],
               p['preheat'], ", chamber %dC" % p['chamber_target']
               if p['chamber_target'] is not None else ""))

    def cmd__FILAMENT_MATERIAL_CHECK(self, gcmd):
        """For the macros of a load or a change, before anything is done:
        TYPE=<name>, COMMAND=<what was typed>, and TOOL=<n> if the name is what
        that tool has noted"""
        name = gcmd.get('TYPE')
        reason = self.why_not_loadable(name)
        if reason is None:
            return
        command = gcmd.get('COMMAND', "LOAD_FILAMENT")
        tool = gcmd.get('TOOL', None)
        if tool is not None:
            raise gcmd.error("%s: tool %s has '%s', which is %s"
                             % (command, tool, name, reason))
        raise gcmd.error("%s FILAMENT=%s: %s" % (command, name, reason))

    def cmd_SET_FILAMENT_SPOOL(self, gcmd):
        """Which filament a tool's material is: after a load, or a new spool of the
        same material in a filament change. The material stays as it is; none of
        the fields forgets which one it was. A call names the whole spool: a
        field it leaves out is empty afterwards, not kept from before."""
        tool = self._resolve_tool(gcmd)
        spool = self._spool_from(gcmd)
        if spool is not None and self.loaded[tool] == NONE:
            raise gcmd.error("Tool %d has no material recorded. Run "
                             "SET_FILAMENT TYPE=<material> first" % (tool,))
        self._set_spool(tool, spool)
        if self.spool[tool] is None:
            gcmd.respond_info("Tool %d: %s, no spool set"
                              % (tool, self.loaded[tool]))
        else:
            gcmd.respond_info("Tool %d: %s%s"
                              % (tool, self.loaded[tool], self._spool_text(tool)))

    def _material_changed(self, tool):
        """True when the material now recorded differs from the last real one this tool
        held -- i.e. a genuine change rather than a reload of the same spool/material."""
        if tool == NO_TOOL:
            return False
        cur, prev = self.loaded[tool], self.prev_material[tool]
        if cur == NONE or prev == NONE:
            return False
        _, cb = self._normalise(cur)
        _, pb = self._normalise(prev)
        # PETG-CF after PETG is not a material change worth a long purge.
        if cb is not None and cb == pb:
            return False
        return cur != prev

    def cmd_FILAMENT_PURGED(self, gcmd):
        """Acknowledge that a load has purged for the material change, so the next load
        goes back to the normal prime length. Called by LOAD_FILAMENT after its purge."""
        tool = self._resolve_tool(gcmd)
        self.prev_material[tool] = NONE

    def cmd_CLEAR_FILAMENT(self, gcmd):
        """Explicit 'I do not know' -- and the escape hatch out of the swapped state.

        Clearing by hand resets to never-known, so the next print may adopt its
        material from the gcode again. That is deliberate: an automatic clear (the
        sensor saw filament leave) must NOT be adoptable, but a person saying "start
        over" is a considered instruction, not a guess.
        """
        tool = self._resolve_tool(gcmd)
        was_swapped = self.swapped[tool]
        self._set(tool, NONE)
        gcmd.respond_info(
            "Tool %d: material cleared%s"
            % (tool, " (the next print may take its material from the g-code)"
               if was_swapped else ""))

    def cmd__NOTE_FILAMENT_OUT(self, gcmd):
        """For M600. OUT=1: it pulls the filament out of the tool now (sent
        before its ram, see _poll). A restart from here on finds the tool
        empty, and so does the end of the print (_handle_job). OUT=0: it
        feeds the new filament now, another spool of the same material."""
        tool = self._resolve_tool(gcmd)
        if not gcmd.get_int('OUT', 1, minval=0, maxval=1):
            if self.out[tool]:
                self._set(tool, self.loaded[tool])
        elif self.loaded[tool] != NONE:
            if not self._printing():
                # (the print ended meanwhile: there is no change to go on with)
                self._set(tool, NONE)
                return
            self.out[tool] = True
            self._out_unsaved.add(tool)
            try:
                self._save_out(tool)
            except self.printer.command_error as e:
                # (the change goes on: it is out, and _poll saves it later)
                gcmd.respond_info(
                    "The printer can't save that tool %d is empty: %s. It will "
                    "try again in a minute." % (tool, e))

    def _save_out(self, tool):
        self._save({self._var_tool(tool): NONE, self._var_spool(tool): None,
                    self._var_swapped(tool): int(self.swapped[tool])})
        self._out_unsaved.discard(tool)

    def cmd_QUERY_FILAMENT(self, gcmd):
        tool = self._resolve_tool(gcmd, allow_none=True)
        if tool == NO_TOOL:
            gcmd.respond_info("No tool selected")
            return
        name = self.loaded[tool]
        if name == NONE:
            gcmd.respond_info(
                "Tool %d: no material recorded. Set it with SET_FILAMENT "
                "TYPE=<material>."
                % (tool,))
            return
        p = self.params(name)
        gcmd.respond_info("Tool %d: %s%s\n%s" % (tool, name, self._spool_text(tool),
                                                 self._describe(p)))

    def _describe(self, p):
        ch = ("chamber %s/%s/%s (min/target/max)"
              % tuple('-' if p[f] is None else p[f]
                      for f in ('chamber_min', 'chamber_target', 'chamber_max')))
        flags = [f for f in BOOLEAN if p[f]]
        return ("  nozzle %dC  preheat %dC  bed %dC  heatbreak %dC\n  %s%s"
                % (p['nozzle'], p['preheat'], p['bed'], p['heatbreak'], ch,
                   ("\n  " + ", ".join(flags)) if flags else ""))

    def cmd_LIST_FILAMENTS(self, gcmd):
        lines = ["Loaded:"]
        for i in range(self.tools):
            lines.append("  tool %d: %s%s%s"
                         % (i, self.loaded[i], self._spool_text(i),
                            "" if i != self.active_tool() else "   <- active"))
        red = self._reduce()
        if red['bed'] is not None:
            lines.append("Machine targets from loaded material(s): bed %s, chamber %s"
                         % (red['bed'], red['chamber_target']))
        lines.append("Known materials:")
        for n in sorted(set(list(PRESETS) + list(self.overrides))):
            p = self.params(n)
            lines.append("  %-6s nozzle %3d  bed %3d  probe %3d%s"
                         % (n, p['nozzle'], p['bed'], p['preheat'],
                            "  (custom)" if n in self.overrides else ""))
        gcmd.respond_info("\n".join(lines))

    def cmd_FILAMENT_CHECK(self, gcmd):
        """The gcode-vs-loaded gate -- Prusa's check_correct_filament_type
        (marlin_print_preview.cpp:241). The start g-code of coreone/slicer sends it for
        every tool of a print, before anything is heated.

        Three outcomes, chosen so this can never make things worse than not knowing:
          never recorded   -> ADOPT the gcode's material and say so. No user action
              needed, and it is strictly more information than we had before: what
              cleans the nozzle for the mesh goes by it. (Recorded and then taken out
              is another case: refused, see _check.)
          match            -> silent.
          mismatch         -> ABORT by default (this is the whole point: PETG gcode
              on loaded PLA). ON_MISMATCH=WARN downgrades it, and so does somebody
              who was asked before the print (INDX_ALLOW_FILAMENT).
        TOOL= is the tool of the file, as the T of M862.1: the one that prints for it
        (M863) is looked at. The one that a spool join adds is not: that one is looked
        at when it takes over (indx_tool_mapping.py).
        """
        tool = self._tool_of_file(gcmd)
        # Applied after the check, NOT here: _set() drops a stale MVS when the material
        # changes, so recording it first would let the adopt path wipe it. And a file that
        # is refused says nothing of the filament that stays loaded: its MVS is not that
        # filament's (a PLA file would have the FLEX purged at the rate of PLA).
        mvs = self._sane_mvs(gcmd.get('MVS', None))
        self._check(gcmd, tool)
        if mvs is not None:
            self.mvs[tool] = mvs

    def _tool_of_file(self, gcmd):
        """The tool of the printer that prints for TOOL=, a tool of the g-code"""
        tool = self._resolve_tool(gcmd)
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None or gcmd.get('TOOL', None) is None:
            return tool
        # (the end of the print before may not have been seen yet: what was set
        # for that one, or adopted in it, is not of this one)
        changer.current_job()
        tool = changer._map_tool(tool)
        if tool >= self.tools:
            raise gcmd.error("[filaments] has no tool %d" % (tool,))
        return tool

    def _is_allowed(self, tool, want, have):
        """Whether somebody was asked before this print, and wants it all the same"""
        mapping = self.printer.lookup_object('indx_tool_mapping', None)
        return (mapping is not None
                and mapping.is_filament_allowed(tool, want, have))

    def _refuse(self, gcmd, msg):
        """An error for a file that is not printed. What it told of its other tools
        until now goes with it: nobody has said that they have that material."""
        for tool, prev in list(self._adopted.items()):
            name = self.loaded[tool]
            try:
                self._set(tool, NONE)
            except self.printer.command_error:
                # (it stays as it is saved)
                logging.exception("filaments: tool %d not cleared", tool)
                continue
            self.prev_material[tool] = prev
            gcmd.respond_info("The print doesn't start, so the material of tool "
                              "%d ('%s', from the g-code) was cleared again."
                              % (tool, name))
        raise gcmd.error(msg)

    def _check(self, gcmd, tool):
        raw = gcmd.get('MATERIAL', None)
        if raw is None:
            return                                   # slicer hasn't been updated yet
        want, _ = self._normalise(raw)
        if want == NONE:
            return
        have = self.loaded[tool]
        anyway = None
        if gcmd.get('ON_MISMATCH', 'ABORT').upper() == 'WARN':
            anyway = "ON_MISMATCH=WARN"
        elif self._is_allowed(tool, want, have):
            anyway = "INDX_ALLOW_FILAMENT"
        if have == NONE:
            # TWO DIFFERENT KINDS OF "NOTHING RECORDED", and conflating them was a real
            # hole (caught in review by the slicer chat, 2026-08-30):
            #
            #   never known   -- cold start, no filament event ever seen. Adopting the
            #                    gcode's material is strictly more information than we
            #                    had, and cannot contradict anything.
            #   swapped       -- the sensor saw filament LEAVE, so something physically
            #                    changed and nobody said what went back in. Adopting
            #                    here would rubber-stamp the guess at precisely the
            #                    moment a mismatch is most likely: pull PLA, insert PLA
            #                    again, send an ASA file -> adopt ASA -> heat to 269C
            #                    with PLA in the hotend. That is the exact accident
            #                    this whole command exists to prevent, and prints 2..n
            #                    would have been protected while print 1 was not.
            #
            # The sensor is presence-only (HX717 ch B) and can never identify the new
            # material, so after a swap the printer must be TOLD, not left to infer.
            if self.swapped[tool]:
                msg = ("FILAMENT UNKNOWN on tool %d: its filament was "
                       "changed, but the printer wasn't told what was loaded. "
                       "The g-code is sliced for %s. If that's what you "
                       "loaded, run SET_FILAMENT TOOL=%d TYPE=%s, then start "
                       "the print again."
                       % (tool, want, tool, want))
                if anyway is not None:
                    self._set(tool, want)
                    gcmd.respond_info(msg + "  [%s: using it anyway]"
                                      % (anyway,))
                    return
                self._refuse(gcmd, msg)
            prev = self.prev_material[tool]
            self._set(tool, want)
            if self.printer.lookup_object('indx_toolchanger', None) is not None:
                # (without one there is one tool, and nothing tells when a
                # print is over)
                self._adopted[tool] = prev
            gcmd.respond_info(
                "Filament: no material was recorded for tool %d, so '%s' was "
                "taken from the g-code. If that's wrong, cancel the print and "
                "run SET_FILAMENT TOOL=%d TYPE=<material>."
                % (tool, want, tool))
            return
        if have == want:
            return
        # PETG-CF loaded vs PETG in the gcode is not a mismatch worth aborting on.
        _, hb = self._normalise(have)
        _, wb = self._normalise(want)
        if hb is not None and hb == wb:
            gcmd.respond_info("Filament: the g-code asks for %s, and %s is "
                              "loaded. The base material is the same, so the "
                              "print continues." % (want, have))
            return
        msg = ("FILAMENT MISMATCH on tool %d: the g-code was sliced for %s, "
               "but %s is loaded. Load %s (or run SET_FILAMENT TOOL=%d TYPE=%s "
               "if the printer is wrong), then start the print again."
               % (tool, want, have, want, tool, want))
        if anyway is not None:
            gcmd.respond_info(msg + "  [%s: continuing anyway]" % (anyway,))
            return
        self._refuse(gcmd, msg)

    # --- Prusa M865 compatibility ---------------------------------------------------
    def cmd_M865(self, gcmd):
        """M865: manage filament parameters -- src/marlin_stubs/M865.cpp.

        Supported: S<name> select, I<ix> select what tool ix has loaded, L<ix> set
        tool ix's loaded material, R reset to defaults, and the parameter letters
        T/P/B/H/C/D/E/F/A/G. Prusa quotes names (S"PETG"); Klipper's parser has no
        quoting, so the raw parameters are parsed here (up to a comment) and both
        forms are accepted.

        Not supported: U<ix> (user filament slots) and X (ad-hoc pending type) --
        those index Prusa's fixed-size EEPROM slot arrays. Here a material is just a
        name, so `M865 S<name> T<temp>` covers what they were for.
        """
        line = gcmd.get_raw_command_parameters().split(';', 1)[0]
        def opt(letter):
            m = re.search(r'(?:^|\s)%s"?([^"\s]*)"?' % (letter,), line, re.I)
            return m.group(1) if m else None
        # (what is no number, or none that is meant here, is refused: Python's own
        # error for it would shut klippy down)
        def whole(letter, value, low, high):
            try:
                number = float(value)
                if number == int(number) and low <= number <= high:
                    return int(number)
            except (ValueError, OverflowError):
                pass
            raise gcmd.error("M865 %s%s isn't valid. Use a whole number from "
                             "%d to %d"
                             % (letter, value, low, high))

        sel = opt('S')
        idx = opt('I')
        lslot = opt('L')
        name = None
        if idx is not None:
            name = self.loaded[whole('I', idx, 0, self.tools - 1)]
        elif sel:
            name, _ = self._normalise(sel)
        elif lslot is not None:
            raise gcmd.error("M865 L needs a material: M865 L<tool> S<name>")
        if name is None:
            gcmd.respond_info("M865: no filament selected. Use S<name>, or "
                              "I<tool> for the filament loaded in a tool.")
            return
        if name == NONE:
            raise gcmd.error("M865: there's no material to change (the tool "
                             "is empty)")
        # (before anything changes: a command that is refused changes no parameters)
        if lslot is not None:
            tool = whole('L', lslot, 0, self.tools - 1)

        reset = bool(re.search(r'(?:^|\s)R(?:\s|$)', line, re.I))
        prev = dict(self.overrides.get(self._own_name(name), {}))
        ovr = {} if reset else dict(prev)
        # (the next start would refuse more than the heaters take)
        limits = self._limits()
        touched = False
        for letter, field in M865_FIELDS.items():
            v = opt(letter)
            if v is None or v == '':
                continue
            ovr[field] = (bool(whole(letter, v, 0, 1)) if field in BOOLEAN
                          else whole(letter, v, 0,
                                     min(limits.get(field, M865_MAX_TEMP),
                                         M865_MAX_TEMP)))
            touched = True
        if touched or reset:
            values = {self._var_ovr(name, field):
                      int(val) if field in BOOLEAN else val
                      for field, val in ovr.items()}
            # R drops fields, so any previously persisted one that survives into no
            # override must be tombstoned -- otherwise it comes straight back on the
            # next klippy start and `M865 R` silently does nothing across a restart.
            # (By what is saved: a value that was left out at the start is no
            # override. And what an older version saved is all replaced.)
            sv = self.printer.lookup_object('save_variables', None)
            saved = {} if sv is None else sv.allVariables
            # (the name that those of an older version were restored under)
            old_name = re.sub(r'[^A-Z0-9]', '-', name)
            old = self.old_names.get(old_name)
            restored = dict(self.overrides.get(old, {})) if old != name else {}
            for field in FIELDS:
                if (field not in ovr
                        and saved.get(self._var_ovr(name, field)) is not None):
                    values[self._var_ovr(name, field)] = None
                if saved.get(self._old_var_ovr(name, field)) is not None:
                    values[self._old_var_ovr(name, field)] = None
                    restored.pop(field, None)
            self._save(values)
            self.old_names.pop(old_name, None)
            changed = {old: restored, name: ovr}
            for key, params in changed.items():
                if params:
                    self.overrides[key] = params
                else:
                    self.overrides.pop(key, None)

        if lslot is not None:
            self._set(tool, name)
        gcmd.respond_info("M865 %s%s\n%s"
                          % (name,
                             "" if lslot is None else " -> tool %d" % (tool,),
                             self._describe(self.params(name))))


def load_config(config):
    # (the owner's spools, if somebody sends them: printer.filament_stock)
    config.get_printer().load_object(config, 'filament_stock')
    return Filaments(config)


def load_config_prefix(config):
    # [filaments <NAME>] sections are consumed by [filaments] itself; this
    # exists so Klipper does not reject them as an unknown section type.
    return config.get_printer().load_object(config, 'filaments')
