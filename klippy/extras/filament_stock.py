# The owner's spools: what a load on the printer's own screen can choose from
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The list is not Klipper's: whoever has an inventory sends it over
# Moonraker, as the bridge of Filament DB does
# (coreone/host/filament_db_bridge.py):
#
#   printer.filament_stock.set {"spools": [{"spool_id": ..,
#       "filament_id": .., "type": "PLA", "vendor": .., "name": ..,
#       "color": "#1f5fa8", "left_g": 740}, ...]}
#
# It takes the place of the list before; an empty one takes it away.  It is
# kept in memory only and has to be sent again after a restart of Klipper.
# Without a list a load asks for the material alone.
#
# The macros (coreone/macros/autoload.cfg) read it as
# printer.filament_stock.spools: the fields above as [filaments] keeps them
# (SET_FILAMENT VENDOR= NAME= ..), and vendor_key and label for a prompt.
#
# [filaments] loads this module; it has no section of its own.
import re
from . import filaments

# More than a shelf holds: a list that is longer is cut here
MAX_SPOOLS = 1000
# What ends a label in a prompt (action:prompt_button <label>|<g-code>)
PROMPT_DROP = re.compile(r'\|')

def _text(value):
    return PROMPT_DROP.sub(' ', value) if isinstance(value, str) else ''

def _label(name, vendor, material):
    # "Overture PLA Matte White" -> "Matte White": the vendor and the
    # material were chosen before it
    words = name.split()
    first = vendor.lower().split()
    if first and [w.lower() for w in words[:len(first)]] == first:
        words = words[len(first):]
    words = [w for w in words if w.upper() != material]
    return ' '.join(words) or name or vendor

class FilamentStock:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.spools = []
        self.printer.lookup_object('webhooks').register_endpoint(
            "filament_stock/set", self._handle_set)
    def _handle_set(self, web_request):
        spools = web_request.get('spools', types=(list,))
        self.spools = self.clean(spools)
        web_request.send({'spools': len(self.spools)})
    # The spools of a list that a prompt can offer and SET_FILAMENT take.
    # One without an id, a material or a name is left out.
    def clean(self, spools):
        out, seen = [], set()
        for raw in spools[:MAX_SPOOLS]:
            if not isinstance(raw, dict):
                continue
            sp = filaments.clean_spool(dict(
                raw, vendor=_text(raw.get('vendor')),
                name=_text(raw.get('name')))) or {}
            material = filaments.material_name(_text(raw.get('type')))
            spool_id = sp.get('spool_id')
            if (spool_id is None or spool_id in seen or 'name' not in sp
                or material == filaments.NONE):
                continue
            seen.add(spool_id)
            vendor, name = sp.get('vendor', ''), sp['name']
            left = raw.get('left_g')
            if type(left) not in (int, float) or not 0 <= left < 1e6:
                left = None
            out.append({
                'spool_id': spool_id, 'filament_id': sp.get('filament_id'),
                'type': material, 'vendor': vendor, 'name': name,
                'color': sp.get('color'),
                'left_g': None if left is None else int(round(left)),
                # (letters of any alphabet: one word of a G-code line)
                'vendor_key': re.sub(r'\W+', '_', vendor.lower()),
                'label': _label(name, vendor, material)})
        out.sort(key=lambda s: (s['vendor'].lower(), s['label'].lower(),
                                s['left_g'] or 0, s['spool_id']))
        return out
    def get_status(self, eventtime):
        return {'spools': self.spools}

def load_config(config):
    return FilamentStock(config)
