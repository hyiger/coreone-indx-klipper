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
# With an NFC reader on the Raspberry Pi the same bridge says which spool was
# held to it:
#
#   printer.filament_stock.reader {"ready": true}
#   printer.filament_stock.scanning {}   (-> {"number": 3})
#   printer.filament_stock.scan {"match": "spool", "spool": {one as above},
#                                "number": 3}
#   printer.filament_stock.scan {"problem": "unreadable"}
#
# match: "spool" for one of the inventory, "filament" when only its filament
# is known there, null for one that the tag alone describes; the last two have
# no spool_id.  number: what "scanning" answered when the tag was read, which
# comes before the bridge asks whose it is (that may take seconds); without
# it the scan is one of now.  problem: "unreadable" (taken away too early), or
# "not_openprinttag" and "not_filament" (the tag of a resin).  It is only kept
# here, as printer.filament_stock.scan: number (which scan, counted from 1; 0
# before the first), last (the number of the last tag that was read: a scan up
# to that one was made before now, also if it comes later), match, problem,
# spool (as in spools, or None) and loadable (whether a tool may be loaded
# with that material).  A load that asks for its filament takes it from
# there; a scan does nothing by itself.
#
# [filaments] loads this module; it has no section of its own.
import re
from . import filaments

# More than a shelf holds: a list that is longer is cut here
MAX_SPOOLS = 1000
MATCHES = ('spool', 'filament')
PROBLEMS = ('unreadable', 'not_openprinttag', 'not_filament')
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

# A spool as the macros read it, or None for one that is none.  (Only a
# scanned one may lack its id, its name and its material.)
def _spool(raw, scanned=False):
    if not isinstance(raw, dict):
        return None
    sp = filaments.clean_spool(dict(
        raw, vendor=_text(raw.get('vendor')),
        name=_text(raw.get('name')))) or {}
    material = filaments.material_name(_text(raw.get('type')))
    if material == filaments.NONE:
        material = ''
    spool_id = sp.get('spool_id')
    vendor, name = sp.get('vendor', ''), sp.get('name', '')
    if not scanned and (spool_id is None or not name or not material):
        return None
    left = raw.get('left_g')
    if type(left) not in (int, float) or not 0 <= left < 1e6:
        left = None
    return {
        'spool_id': spool_id, 'filament_id': sp.get('filament_id'),
        'type': material, 'vendor': vendor, 'name': name,
        'color': sp.get('color'),
        'left_g': None if left is None else int(round(left)),
        # (letters of any alphabet: one word of a G-code line)
        'vendor_key': re.sub(r'\W+', '_', vendor.lower()),
        'label': _label(name, vendor, material)}

class FilamentStock:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.spools = []
        self.reader = False
        self.scan = {'number': 0, 'last': 0, 'match': None, 'problem': None,
                     'spool': None, 'loadable': False}
        webhooks = self.printer.lookup_object('webhooks')
        webhooks.register_endpoint("filament_stock/set", self._handle_set)
        webhooks.register_endpoint("filament_stock/reader",
                                   self._handle_reader)
        webhooks.register_endpoint("filament_stock/scanning",
                                   self._handle_scanning)
        webhooks.register_endpoint("filament_stock/scan", self._handle_scan)
    def _handle_set(self, web_request):
        spools = web_request.get('spools', types=(list,))
        self.spools = self.clean(spools)
        web_request.send({'spools': len(self.spools)})
    def _handle_reader(self, web_request):
        self.reader = web_request.get('ready', types=(bool,))
        web_request.send({'ready': self.reader})
    # A tag was read.  (A status that was given out stays as it is.)
    def _handle_scanning(self, web_request):
        self.scan = dict(self.scan, last=self.scan['last'] + 1)
        web_request.send({'number': self.scan['last']})
    def _handle_scan(self, web_request):
        problem = web_request.get('problem', None)
        match = web_request.get('match', None)
        spool = _spool(web_request.get('spool', None), scanned=True)
        if problem is None and spool is None:
            raise web_request.error("filament_stock/scan: neither a spool nor"
                                    " a problem")
        if problem is not None:
            problem = problem if problem in PROBLEMS else PROBLEMS[0]
            match = spool = None
        elif match not in MATCHES or spool['spool_id'] is None:
            # (only a spool of the inventory has a number there)
            match = 'filament' if spool['filament_id'] else None
            spool['spool_id'] = spool['left_g'] = None
        elif match != 'spool':
            spool['spool_id'] = spool['left_g'] = None
        last = self.scan['last']
        number = web_request.get('number', None, types=(int, type(None)))
        if number is None:
            number = last = last + 1
        elif not self.scan['number'] < number <= last:
            # (from before a restart, or a newer one was here first)
            raise web_request.error("filament_stock/scan: nobody waits for"
                                    " scan %d" % (number,))
        fil = self.printer.lookup_object('filaments', None)
        self.scan = {
            'number': number, 'last': last, 'match': match,
            'problem': problem, 'spool': spool,
            'loadable': (spool is not None and fil is not None
                         and fil.why_not_loadable(spool['type']) is None)}
        web_request.send({'number': self.scan['number']})
    # The spools of a list that a prompt can offer and SET_FILAMENT take.
    # One without an id, a material or a name is left out.
    def clean(self, spools):
        out, seen = [], set()
        for raw in spools[:MAX_SPOOLS]:
            sp = _spool(raw)
            if sp is None or sp['spool_id'] in seen:
                continue
            seen.add(sp['spool_id'])
            out.append(sp)
        out.sort(key=lambda s: (s['vendor'].lower(), s['label'].lower(),
                                s['left_g'] or 0, s['spool_id']))
        return out
    def get_status(self, eventtime):
        return {'spools': self.spools, 'reader': self.reader,
                'scan': self.scan}

def load_config(config):
    return FilamentStock(config)
