#!/usr/bin/env python3
# Tests of the owner's spools that the printer's own screen can offer
# (klippy/extras/filament_stock.py): what is taken from a list that comes
# over Moonraker, how a spool is called in a prompt, and that what a load
# notes of it is what [filaments] keeps (SET_FILAMENT, with G-code's
# quoting).  And what is kept of a spool that was held to an NFC reader.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import filament_spool_test
from extras import filament_stock, filaments
check = filament_spool_test.check

class Refused(Exception):
    pass

NEEDED = object()
class Request:
    error = Refused
    def __init__(self, params):
        self.params, self.sent = params, None
    def get(self, item, default=NEEDED, types=None):
        if item not in self.params and default is not NEEDED:
            return default
        value = self.params[item]
        if types is not None and type(value) not in types:
            raise ValueError("Invalid Argument Type [%s]" % (item,))
        return value
    def send(self, data):
        self.sent = data

class Webhooks:
    def __init__(self):
        self.endpoints = {}
    def register_endpoint(self, path, callback):
        self.endpoints[path] = callback

class Config:
    def __init__(self):
        self.webhooks = Webhooks()
        self.filaments = object.__new__(filaments.Filaments)
        self.filaments.overrides, self.filaments.old_names = {}, {}
    def get_printer(self):
        return self
    def lookup_object(self, name, default=None):
        return {'webhooks': self.webhooks,
                'filaments': self.filaments}.get(name, default)
    def ask(self, path, params):
        request = Request(json.loads(json.dumps(params)))
        self.webhooks.endpoints["filament_stock/" + path](request)
        return request.sent

# The list as Moonraker passes it on: through JSON
def stock(spools):
    config = Config()
    st = filament_stock.load_config(config)
    st.ask = config.ask
    st.config = config
    sent = st.ask("set", {'spools': spools})
    check(sent == {'spools': len(st.spools)}, "the answer: %s" % (sent,))
    return st

# The status with a scan, as the bridge gives it to Klipper
def scanned(st, **params):
    st.ask("scan", params)
    return st.get_status(0.)['scan']

def stock_status(**params):
    st = stock([])
    scanned(st, **params)
    return st.get_status(0.)

def spool(spool_id, name, vendor="Examplevendor", material="PLA", **more):
    return dict({'spool_id': spool_id, 'filament_id': "f1", 'type': material,
                 'vendor': vendor, 'name': name, 'color': "#1f5fa8",
                 'left_g': 740}, **more)

def test_labels():
    for name, vendor, want in (
            ("Examplevendor PLA Ocean Blue", "Examplevendor", "Ocean Blue"),
            ("examplevendor pla Matte White", "Examplevendor", "Matte White"),
            ("Two Words PLA Red", "Two Words", "Red"),
            ("Series PLA Dark Grey", "Examplevendor", "Series Dark Grey"),
            # (nothing left: better the whole name than none)
            ("Examplevendor PLA", "Examplevendor", "Examplevendor PLA"),
            ("Red", "", "Red")):
        got = stock([spool("s1", name, vendor)]).spools[0]
        check((got['label'], got['name']) == (want, name),
              "%s is called %s: %s" % (name, want, got))

def test_what_is_taken():
    st = stock([
        spool("s2", "Zebra"), spool("s1", "apple"),
        spool("s3", 'A "b" \\c;d|e%f\n', vendor="3D | Example"),
        spool("s4", "PETG one", material="petg "),
        # Not one that a load could note
        "x", None, {}, spool("s1", "twice"), spool(None, "no id"),
        spool("bad id", "bad id"), spool("s5", ""), spool("s6", None),
        spool("s7", "no material", material=None),
        spool("s8", "no material", material=7),
        # (what is wrong with a field takes the field away, not the spool)
        spool("s9", "odd", vendor=["x"], color="blue", left_g="much",
              filament_id="a b", material="ASA")])
    got = {s['spool_id']: s for s in st.spools}
    check(sorted(got) == ["s1", "s2", "s3", "s4", "s9"],
          "the spools: %s" % (sorted(got),))
    check((got["s3"]['name'], got["s3"]['vendor'], got["s3"]['vendor_key'])
          == ("A b cd ef", "3D Example", "3d_example"),
          "what a prompt or G-code can not hold: %s" % (got["s3"],))
    check(got["s4"]['type'] == "PETG", "the material: %s" % (got["s4"],))
    check((got["s9"]['vendor'], got["s9"]['color'], got["s9"]['left_g'],
           got["s9"]['filament_id']) == ("", None, None, None),
          "odd fields: %s" % (got["s9"],))
    check([s['spool_id'] for s in st.spools] == ["s9", "s3", "s1", "s4",
                                                 "s2"],
          "by vendor and label: %s" % ([s['spool_id'] for s in st.spools],))
    keys = [stock([spool("s1", "Red", vendor)]).spools[0]['vendor_key']
            for vendor in ("", "3D | Example", "\u041f\u0440\u0438\u043c\u0435\u0440",
                           "\u4f8b\u5b50")]
    check(len(set(keys)) == 4 and not [k for k in keys if " " in k],
          "a key for each vendor: %s" % (keys,))
    check(st.get_status(0.) == {
        'spools': st.spools, 'reader': False,
        'scan': {'number': 0, 'last': 0, 'match': None, 'problem': None,
                 'spool': None, 'loadable': False}}, "the status: %s"
          % (st.get_status(0.),))
    for left, want in ((0, 0), (12.6, 13), (-1, None), (True, None),
                       (float("inf"), None), (float("nan"), None)):
        got = stock([spool("s1", "Red", left_g=left)]).spools[0]['left_g']
        check(got == want, "%s g left: %s" % (left, got))

def test_replaced():
    config = Config()
    st = filament_stock.load_config(config)
    check(st.get_status(0.)['spools'] == [], "none at first")
    send = lambda spools: config.webhooks.endpoints["filament_stock/set"](
        Request({'spools': spools}))
    send([spool("s1", "Red"), spool("s2", "Blue")])
    send([spool("s3", "Green")])
    check([s['spool_id'] for s in st.spools] == ["s3"], "the new list alone")
    try:
        send("x")
    except ValueError:
        pass
    check([s['spool_id'] for s in st.spools] == ["s3"], "no list: refused")
    send([])
    check(st.spools == [], "an empty one")
    send([spool("s%d" % (i,), "Red") for i in range(5000)])
    check(len(st.spools) == filament_stock.MAX_SPOOLS, "a list without end")

# What a load says to SET_FILAMENT (filament.cfg) is what the tool has then
def test_noted():
    with tempfile.TemporaryDirectory() as folder:
        fil, gcode = filament_spool_test.start(
            os.path.join(folder, "vars.cfg"))
        for sp in stock([spool("s1", "Series #1 (matte) 'x' & {y}"),
                         spool("s2", "Red", vendor="", color=None,
                               filament_id=None)]).spools:
            gcode.run('SET_FILAMENT TYPE=PLA TOOL=1 VENDOR="%s" NAME="%s"'
                      ' COLOR="%s" FILAMENT_ID=%s SPOOL_ID=%s'
                      % (sp['vendor'], sp['name'], sp['color'] or '',
                         sp['filament_id'] or '', sp['spool_id']))
            slot = fil.get_status(0.)['slots'][1]
            for field in filaments.SPOOL_FIELDS:
                check(slot[field] == (sp[field] or None),
                      "%s of %s: %r, not %r" % (field, sp['spool_id'],
                                                slot[field], sp[field]))

def test_scan():
    st = stock([])
    config = st.config
    def scan(want, what, **params):
        got = scanned(st, **params)
        for key, value in want.items():
            have = got[key] if key in got else got['spool'][key]
            check(have == value, "%s: %s is %r, not %r"
                  % (what, key, have, value))
        return got
    one = spool("s1", "Examplevendor PLA Ocean Blue")
    first = scan({'number': 1, 'match': "spool", 'problem': None,
                  'loadable': True, 'spool_id': "s1", 'filament_id': "f1",
                  'type': "PLA", 'vendor': "Examplevendor",
                  'name': "Examplevendor PLA Ocean Blue",
                  'color': "#1f5fa8", 'left_g': 740,
                  'label': "Ocean Blue"},
                 "one of the inventory", match="spool", spool=one)
    # (the same one again is another scan; a status that was given out stays)
    scan({'number': 2, 'spool_id': "s1"}, "again", match="spool", spool=one)
    check(first['number'] == 1, "a status that changes: %s" % (first,))
    # Only a spool of the inventory has a number there
    scan({'match': "filament", 'spool_id': None, 'filament_id': "f1",
          'left_g': None, 'loadable': True}, "the filament alone",
         match="filament", spool=one)
    scan({'match': "filament", 'spool_id': None}, "a spool without an id",
         match="spool", spool=dict(one, spool_id=None))
    tag = {'type': "PETG", 'vendor': "Examplevendor", 'name': "Black",
           'color': None}
    for match in (None, "spool", "filament", "x", 7):
        scan({'match': None, 'spool_id': None, 'filament_id': None,
              'type': "PETG", 'name': "Black", 'color': None,
              'loadable': True}, "the tag alone, %s" % (match,),
             match=match, spool=tag)
    # What it leaves out, and what no prompt or G-code can hold
    scan({'type': "", 'vendor': "", 'name': "", 'label': "", 'color': None,
          'loadable': False}, "a tag that says little", match=None, spool={})
    scan({'type': "PLA", 'name': "A b cd ef", 'color': None},
         "odd fields", match=None,
         spool=dict(tag, type=" pla", name='A "b" \\c;d|e%f\n', color="red"))
    # What a tool can be loaded with: also PLA with fibers, but not every
    # material that there is
    for material, loadable in (("PLA-CF", True), ("ASA", True),
                               ("PCTG", True), ("PPS", False), ("---", False), (None, False)):
        scan({'loadable': loadable}, "%s" % (material,), match="spool",
             spool=dict(one, type=material))
    config.filaments.overrides = {'PPS': {}}
    scan({'loadable': True}, "PPS with a section", match="spool",
         spool=dict(one, type="PPS"))
    config.filaments = None
    scan({'loadable': False}, "without [filaments]", match="spool", spool=one)
    # A tag that says nothing
    number = st.get_status(0.)['scan']['number']
    for i, (said, want) in enumerate((
            ("unreadable", "unreadable"), ("not_filament", "not_filament"),
            ("not_openprinttag", "not_openprinttag"), ("x", "unreadable"))):
        scan({'number': number + i + 1, 'problem': want, 'match': None,
              'loadable': False}, said, problem=said, match="spool",
             spool=one)
        check(st.get_status(0.)['scan']['spool'] is None, "%s: a spool"
              % (said,))
    # A tag that was read before the bridge knew whose it is: its number is
    # of then, and one that is late, or of another Klipper, is none
    last = st.get_status(0.)['scan']
    check(last['last'] == last['number'], "the last one: %s" % (last,))
    n = last['number'] + 1
    check(config.ask("scanning", {}) == {'number': n}, "its number")
    now = st.get_status(0.)['scan']
    check(now == dict(last, last=n) and last['last'] == n - 1,
          "a tag that was only read: %s" % (now,))
    check(config.ask("scanning", {}) == {'number': n + 1}, "the next")
    scan({'number': n, 'last': n + 1, 'spool_id': "s1"}, "the first of two",
         match="spool", spool=one, number=n)
    scan({'number': n + 1, 'last': n + 1}, "the second", match="spool",
         spool=one, number=n + 1)
    scan({'number': n + 2, 'last': n + 2}, "one without a number",
         match="spool", spool=one)
    scan({'number': n + 3, 'last': n + 3}, "... or with none",
         match="spool", spool=one, number=None)
    for number in (0, n, n + 3, n + 4, -1):
        try:
            config.ask("scan", {'match': "spool", 'spool': one,
                                'number': number})
        except Refused:
            pass
        else:
            check(False, "scan %d was taken" % (number,))
    # Nothing that could be shown: refused, and no scan
    before = st.get_status(0.)
    for params in ({}, {'match': "spool"}, {'spool': None}, {'spool': "x"},
                   {'spool': [one]}):
        try:
            config.ask("scan", params)
        except Refused:
            pass
        else:
            check(False, "%s was taken" % (params,))
        check(st.get_status(0.) == before, "%s: %s"
              % (params, st.get_status(0.)))
    # Whether there is a reader
    for ready in (True, False, True):
        check(config.ask("reader", {'ready': ready}) == {'ready': ready}
              and st.get_status(0.)['reader'] is ready, "a reader")
    try:
        config.ask("reader", {'ready': "yes"})
    except ValueError:
        pass
    check(st.get_status(0.)['reader'] is True, "no answer whether there is")
    # (the list of spools is another matter)
    config.ask("set", {'spools': []})
    check(st.get_status(0.)['scan'] == before['scan'], "the list took it")

def main():
    test_labels()
    test_scan()
    test_what_is_taken()
    test_replaced()
    test_noted()
    print("filament_stock_test: ok")

if __name__ == '__main__':
    main()
