# Which printer this is, and the places on it that the macros move to
#
# Copyright (C) 2026  hyiger
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The port runs on a Core One with INDX.  Prusa builds the same head,
# docks and boards into the Core One L, a larger printer with a bed of
# its own kind; the numbers of a printer are in its configuration, and
# this section says which printer that configuration is for:
#
#   [indx_model]
#   model: coreone
#
# The macros of coreone/macros take the places that they move the head
# to from here (printer.indx_model), and not from numbers of their own:
# the middle of the bed, where a pause parks, where a print ends, the
# area that a touchscreen may move in.  The defaults are those of the
# Core One, as the macros had them.
#
# M862.3 and M862.2 of a g-code file name the printer that it was sliced
# for, by name and by number (Prusa's printer_model_data.hpp).  A file
# for another printer gets a warning, as Prusa's firmware gives one by
# default, and is not stopped.  M862.3 Q and M862.2 Q say which printer
# this is.
import re

# name: what M862.3 names; code: what M862.2 names; printer_type: the
# printer type of a .bbf for it (Prusa's CMakeLists.txt)
MODELS = {
    'coreone': {'title': "CORE One INDX", 'name': "COREONEINDX",
                'code': 360, 'printer_type': 7},
    'coreone_l': {'title': "CORE One L INDX", 'name': "COREONEL-INDX",
                  'code': 370, 'printer_type': 8},
}
SUPPORTED = ['coreone']

class IndxModel:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.model = config.getchoice('model', {m: m for m in MODELS},
                                      'coreone')
        if self.model not in SUPPORTED:
            raise config.error(
                "%s: model %s (the %s) isn't supported yet: this port only has"
                " its numbers from Prusa's firmware, and none of it has run on"
                " one of those printers"
                % (config.get_name(), self.model,
                   MODELS[self.model]['title']))
        self.info = MODELS[self.model]
        # The places of the macros
        def point(name, default):
            return list(config.getfloatlist(name, default, count=2))
        self.bed_center = point('bed_center', (125., 105.))
        self.pause_park = point('pause_park', (125., 190.))
        self.end_park = point('end_park', (242., 205.))
        # SCREEN_MOVE: the area, the head in the waste bin (beyond both),
        # and the X beyond which a move to the back would hit its wall
        self.screen_area = {
            'x': point('screen_area_x', (5., 240.)),
            'y': point('screen_area_y', (10., 200.)),
            'z': point('screen_area_z', (2., 265.))}
        # Every pause moves the head to pause_park: only a place over the
        # bed, clear of the docks and of the waste bin
        area_x, area_y = self.screen_area['x'], self.screen_area['y']
        if not (area_x[0] <= self.pause_park[0] <= area_x[1]
                and area_y[0] <= self.pause_park[1] <= area_y[1]):
            raise config.error(
                "%s: pause_park %g, %g is outside the area over the bed"
                " (screen_area_x %g, %g and screen_area_y %g, %g). Every pause"
                " moves the head there"
                % ((config.get_name(),) + tuple(self.pause_park)
                   + tuple(area_x) + tuple(area_y)))
        self.screen_in_bin = point('screen_in_bin', (249.5, 50.))
        self.screen_bin_wall_x = config.getfloat('screen_bin_wall_x', 245.)
        self.gcode.register_command('M862.3', self.cmd_M862_3,
                                    desc=self.cmd_M862_3_help)
        self.gcode.register_command('M862.2', self.cmd_M862_2,
                                    desc=self.cmd_M862_2_help)
    def _sliced_for(self, gcmd, what):
        gcmd.respond_info(
            "This g-code file was sliced for a different printer (%s). This"
            " printer is a %s. The file will run anyway, so check that it fits"
            " the bed, the docks and the tools." % (what, self.info['title']))
    # The parameters as written: klippy takes the letters of a name in
    # quotes for parameters of their own (M862.3 P"COREONEINDX").
    # Q, or the value of P (None: neither)
    def _parse(self, gcmd):
        line = gcmd.get_commandline().split(';', 1)[0]
        # (a numbered line of a host may end with its checksum, as in
        # get_raw_command_parameters() of gcode.py)
        if re.match(r'\s*N\s*\d', line, re.IGNORECASE):
            line = re.sub(r'\*\d+\s*$', '', line)
        m = re.search(r'M862\.[23](.*)$', line, re.IGNORECASE)
        rest = m.group(1) if m is not None else ""
        m = re.match(r'\s*(?:P\s*(?:"([^"]*)"?|(\S*))|(Q))', rest,
                     re.IGNORECASE)
        if m is None:
            return None, None
        if m.group(3) is not None:
            return True, None
        value = m.group(1) if m.group(1) is not None else m.group(2)
        return False, value.strip()
    cmd_M862_3_help = "Check the printer model that a g-code file is for"
    def cmd_M862_3(self, gcmd):
        query, name = self._parse(gcmd)
        if query:
            gcmd.respond_info('M862.3 P "%s"' % (self.info['name'],))
        elif name is not None and name != self.info['name']:
            self._sliced_for(gcmd, name)
    cmd_M862_2_help = "Check the printer code that a g-code file is for"
    def cmd_M862_2(self, gcmd):
        query, code = self._parse(gcmd)
        if query:
            gcmd.respond_info("M862.2 P %d" % (self.info['code'],))
            return
        if code is None:
            return
        try:
            same = int(code) == self.info['code']
        except ValueError:
            same = False
        if not same:
            self._sliced_for(gcmd, "code %s" % (code,))
    def get_status(self, eventtime):
        return {'model': self.model, 'title': self.info['title'],
                'name': self.info['name'], 'code': self.info['code'],
                'bed_center': list(self.bed_center),
                'pause_park': list(self.pause_park),
                'end_park': list(self.end_park),
                'screen_area': {k: list(v)
                                for k, v in self.screen_area.items()},
                'screen_in_bin': list(self.screen_in_bin),
                'screen_bin_wall_x': self.screen_bin_wall_x}

def load_config(config):
    return IndxModel(config)
