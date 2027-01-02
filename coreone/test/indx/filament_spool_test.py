#!/usr/bin/env python3
# Tests of which filament each tool has beyond its material
# (klippy/extras/filaments.py: SET_FILAMENT VENDOR= NAME= COLOR= FILAMENT_ID=
# SPOOL_ID=, SET_FILAMENT_SPOOL, the status' slots), with the real
# save_variables and G-code's quoting as klippy does it, across a restart.
# And which names of a material a tool may be loaded with (#357): what a
# macro asks before it does anything (_FILAMENT_MATERIAL_CHECK).  What M865
# saves for a material, over a restart, and what the heaters can't reach.  And
# a write of the saved variables that fails.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import copy, logging, os, shlex, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
sys.path.insert(0, TEST_DIR)
import gcode as klippy_gcode
from extras import filaments as fm
from extras import indx_chamber_vent, indx_nozzle_cleaner
from extras import save_variables as sv_module
import print_job_test

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))
    print("ok   %s" % (what,))

class CommandError(Exception):
    pass

PARSER = object.__new__(klippy_gcode.GCodeDispatch)

class Gcmd:
    def __init__(self, line):
        self.line = line
        # As klippy: a ';' ends the line, then the parameters as a shell
        # would split them, with '#' and ';' for comments
        gcmd = PARSER._parse_line(line)
        self.command = gcmd.get_command()
        self.raw = gcmd.get_raw_command_parameters()
        raw = self.raw.split(';', 1)[0]
        s = shlex.shlex(raw, posix=True)
        s.whitespace_split = True
        s.commenters = '#;'
        # (an M-code such as M865 has none of these: it reads its line)
        self.params = {} if self.command.startswith('M') else {
            k.upper(): v for k, v in (a.split('=', 1) for a in s)}
        self.said = []
    _missing = object()
    def get(self, name, default=_missing):
        if name in self.params:
            return self.params[name]
        if default is self._missing:
            raise CommandError("missing %s" % (name,))
        return default
    def get_int(self, name, default=_missing, **kw):
        v = self.get(name, default)
        return v if v is None else int(v)
    def get_commandline(self):
        return self.line
    def get_raw_command_parameters(self):
        return self.raw
    def error(self, msg):
        return CommandError(msg)
    def respond_info(self, msg):
        self.said.append(msg)

class Printer:
    command_error = CommandError
    config_error = CommandError
    def __init__(self):
        self.objects, self.handlers = {}, {}
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def get_reactor(self):
        return None

class GCode:
    def __init__(self, printer):
        self.printer, self.commands, self.scripts = printer, {}, []
    def register_command(self, name, func, desc=None):
        self.commands[name] = func
    def run_script_from_command(self, script):
        self.scripts.append(script)
        return self.run(script)
    def run(self, line):
        g = Gcmd(line)
        self.commands[g.command](g)
        return g
    def respond_info(self, msg):
        pass

class Config:
    def __init__(self, printer, filename):
        self.printer, self.filename = printer, filename
    def get_printer(self):
        return self.printer
    def get(self, name, default=None):
        return self.filename
    def error(self, msg):
        return CommandError(msg)

# The heaters of a printer: the highest temperatures of its configuration
class Heater:
    def __init__(self, max_temp):
        self.max_temp, self.heater = max_temp, self
    def get_heater(self):
        return self

def start(varfile, tools=8, sections={}, extruder=290., bed=120.):
    """klippy, started: save_variables reads its file, filaments its variables"""
    printer = Printer()
    gcode = GCode(printer)
    printer.objects['gcode'] = gcode
    sv = sv_module.SaveVariables(Config(printer, varfile))
    printer.objects['save_variables'] = sv
    printer.objects['extruder'] = Heater(extruder)
    printer.objects['heater_bed'] = Heater(bed)
    f = object.__new__(fm.Filaments)
    f.printer, f.gcode, f.tools = printer, gcode, tools
    f.overrides = {name: dict(sections[name]) for name in sections}
    f.old_names, f.left_out = {}, []
    f.loaded = [fm.NONE] * tools
    f.swapped = [False] * tools
    f.prev_material = [fm.NONE] * tools
    f.mvs = [None] * tools
    f.spool = [None] * tools
    f.changes = [0] * tools
    f.sensors = [None] * tools
    f.out, f._gone = [False] * tools, [False] * tools
    f._out_unsaved = set()
    f._adopted = {}
    for name, func in (('SET_FILAMENT', f.cmd_SET_FILAMENT),
                       ('SET_FILAMENT_SPOOL', f.cmd_SET_FILAMENT_SPOOL),
                       ('CLEAR_FILAMENT', f.cmd_CLEAR_FILAMENT),
                       ('QUERY_FILAMENT', f.cmd_QUERY_FILAMENT),
                       ('LIST_FILAMENTS', f.cmd_LIST_FILAMENTS),
                       ('FILAMENT_CHECK', f.cmd_FILAMENT_CHECK),
                       ('_NOTE_FILAMENT_OUT', f.cmd__NOTE_FILAMENT_OUT),
                       ('_FILAMENT_MATERIAL_CHECK',
                        f.cmd__FILAMENT_MATERIAL_CHECK),
                       ('M865', f.cmd_M865)):
        gcode.register_command(name, func)
    f._handle_connect()
    return f, gcode

def fails(gcode, line):
    try:
        gcode.run(line)
    except CommandError as e:
        return str(e)
    return None

# (without the count of changes, which test_changes looks at)
def slot(f, tool):
    s = dict(f.get_status(0)['slots'][tool])
    del s['changes']
    return s

BLUE = ('SET_FILAMENT TOOL=2 TYPE=PLA VENDOR="Examplevendor" '
        'NAME="Examplevendor PLA Ocean Blue" COLOR=1F5FA8 '
        'FILAMENT_ID=6500000000000000000000a1 SPOOL_ID=6500000000000000000000a2')

# How often the spool of a tool changed, or its filament came back to a
# sensor that it had left in a print, where nothing is forgotten (#197).
# Filament that leaves is no change: a spool that ran out is charged for
# what it fed, which the record of used filament tells by this count (#555)
def test_changes(varfile):
    f, gcode = start(varfile)
    changes = lambda t: f.get_status(0)['slots'][t]['changes']
    gcode.run('SET_FILAMENT TOOL=3 TYPE=PLA SPOOL_ID=spool-a')
    n = changes(3)
    gcode.run('SET_FILAMENT_SPOOL TOOL=3 SPOOL_ID=spool-a')
    check(changes(3) == n, "the same spool once more is no change")
    gcode.run('SET_FILAMENT_SPOOL TOOL=3')
    gcode.run('SET_FILAMENT_SPOOL TOOL=3 SPOOL_ID=spool-a')
    check(changes(3) == n + 2 and slot(f, 3)['spool_id'] == 'spool-a',
          "a spool forgotten and named again: %d changes" % (changes(3) - n,))
    # What is recorded for a tool counts each time, also the same again and
    # without a spool (Dockside #330).  Just once, with a spool or without: the
    # record of used filament goes by that (test_charged of
    # print_change_test.py)
    for spool in ('', ' SPOOL_ID=spool-a'):
        for line, out in (
                ('SET_FILAMENT TOOL=3 TYPE=PLA', False),
                ('SET_FILAMENT TOOL=3 TYPE=PETG', False),
                ('CLEAR_FILAMENT TOOL=3', False),
                ('CLEAR_FILAMENT TOOL=3', True),
                ('_NOTE_FILAMENT_OUT TOOL=3 OUT=0', True)):
            gcode.run('SET_FILAMENT TOOL=3 TYPE=PLA' + spool)
            f.out[3] = out
            n, others = changes(3), [changes(t) for t in (2, 4)]
            gcode.run(line)
            # (what M600 has pulled out is not forgotten twice)
            is_counted = spool or not out or 'CLEAR' not in line
            check(changes(3) == n + bool(is_counted)
                  and [changes(t) for t in (2, 4)] == others,
                  "%s after a material%s: %d changes"
                  % (line, spool, changes(3) - n))
    # (nothing is recorded by these)
    for line in ('SET_FILAMENT_SPOOL TOOL=3', '_NOTE_FILAMENT_OUT TOOL=3 OUT=0',
                 'QUERY_FILAMENT TOOL=3'):
        gcode.run('SET_FILAMENT TOOL=3 TYPE=PLA')
        n = changes(3)
        gcode.run(line)
        check(changes(3) == n, "%s: %d changes" % (line, changes(3) - n))
    gcode.run('SET_FILAMENT TOOL=3 TYPE=PLA SPOOL_ID=spool-a')
    # The filament out of the sensor, in a print: nothing is forgotten, and
    # nothing is counted, however long it stays out.  Back in, it is one
    # change: it was pulled out and pushed in, and may be another one
    class Sensor:
        present = True
        def get_status(self, eventtime):
            return {'filament_detected': self.present}
    class Stats:
        state = 'printing'
        def get_status(self, eventtime):
            return {'state': self.state}
    sensor, stats = Sensor(), Stats()
    class Reactor:
        def monotonic(self):
            return 0.
    f.clear_on_removal = True
    f._sensor_objs = [None] * 8
    f._sensor_objs[3] = sensor
    f._present = [None] * 8
    f.printer.objects['print_stats'] = stats
    f.printer.get_reactor = lambda: Reactor()
    def sees(present):
        sensor.present = present
        for i in range(3):
            f._poll(0.)
    n = changes(3)
    sees(True)
    sees(False)
    check(changes(3) == n and slot(f, 3)['material'] == 'PLA'
          and slot(f, 3)['spool_id'] == 'spool-a',
          "filament out, in a print: %d changes, %s"
          % (changes(3) - n, slot(f, 3)))
    sees(True)
    check(changes(3) == n + 1 and slot(f, 3)['material'] == 'PLA'
          and slot(f, 3)['spool_id'] == 'spool-a',
          "... and in again: %d changes, %s" % (changes(3) - n, slot(f, 3)))
    # What M600 pulls out and the owner pushes in counts once, when the
    # change is over: after a runout as after an M600 of the file
    for ran_out in (False, True):
        n = changes(3)
        sees(not ran_out)
        gcode.run('_NOTE_FILAMENT_OUT TOOL=3 OUT=1')
        sees(False)
        sees(True)
        check(changes(3) == n, "out and in for M600%s: %d changes" % (
            " after a runout" if ran_out else "", changes(3) - n))
        gcode.run('_NOTE_FILAMENT_OUT TOOL=3 OUT=0')
        check(changes(3) == n + 1, "... and its change is over: %d changes"
              % (changes(3) - n,))
    # Still out when the print is over: the tool is forgotten then, and
    # that is the one change of a spool that ran out
    gcode.run('SET_FILAMENT_SPOOL TOOL=3 SPOOL_ID=spool-a')
    n = changes(3)
    sees(False)
    stats.state = 'complete'
    sees(False)
    check(changes(3) == n + 1 and slot(f, 3)['material'] == fm.NONE
          and slot(f, 3)['spool_id'] is None,
          "still out after the print: %d changes, %s"
          % (changes(3) - n, slot(f, 3)))
    # (in again later, it comes back to a tool that has nothing on record)
    sees(True)
    check(changes(3) == n + 1, "in again after that: %d changes"
          % (changes(3) - n,))
    print("ok   the changes of a spool are counted")

# The filament out of the sensor of tool 3: whether the tool still has its
# material and its spool then.  (Out of a print the printer forgets them.)
class PresenceSensor:
    present = True
    def get_status(self, eventtime):
        return {'filament_detected': self.present}

def kept_after_removal(varfile, objects, reactor, before=None):
    f, gcode = start(varfile)
    f.printer.objects.update(objects)
    f.printer.get_reactor = lambda: reactor
    f.clear_on_removal = True
    f._sensor_objs, f._present = [None] * 8, [None] * 8
    f._sensor_objs[3] = sensor = PresenceSensor()
    gcode.run('SET_FILAMENT TOOL=3 TYPE=PETG SPOOL_ID=spool-b')
    n = f.get_status(0)['slots'][3]['changes']
    if before is not None:
        before(f)
    f._poll(0.)
    sensor.present = False
    f._poll(0.)
    now = slot(f, 3)
    kept = (now['material'], now['spool_id']) == ('PETG', 'spool-b')
    forgotten = ((now['material'], now['spool_id'], f.swapped[3])
                 == (fm.NONE, None, True))
    # (what is kept is not counted while it is out: test_changes)
    if (kept == forgotten
        or f.get_status(0)['slots'][3]['changes'] != n + forgotten):
        raise SystemExit("FAIL half forgotten, or not counted once: %s"
                         % (f.get_status(0)['slots'][3],))
    return kept

# A print is one of a file or one that a host streams (#376), which
# print_stats does not know of: the tool changer does
def test_removal_in_print(varfile):
    def nothing(m):
        pass
    def file_prints(m):
        m.objects['print_stats'].start()
    def file_paused(m):
        file_prints(m)
        m.objects['print_stats'].state = "paused"
    def file_over(m):
        file_prints(m)
        m.look()
        m.objects['print_stats'].state = "complete"
    def announced(m):
        m.host_print('start')
    def seen(m):
        m.host_streams()
        m.poll()
    def host_paused(m):
        seen(m)
        m.host_print('pause')
    def klippy_paused(m):
        seen(m)
        m.objects['pause_resume'].is_paused = True
        m.stops()
        m.poll()
    def host_over(m):
        announced(m)
        m.host_streams()
        m.poll()
        m.host_print('end')
    def handed_over(m):
        announced(m)
        file_prints(m)
        m.look()
    def handed_over_ended(m):
        handed_over(m)
        m.objects['print_stats'].state = "complete"
    # (PAUSE typed at idle, or what a cancel in the host left: nobody
    # prints, so it is as at idle)
    def bare_pause(m):
        m.objects['pause_resume'].is_paused = True
    for prepare, kept in (
            (nothing, False), (file_prints, True), (file_paused, True),
            (file_over, False), (announced, True), (seen, True),
            (host_paused, True), (klippy_paused, True), (host_over, False),
            (handed_over, True), (handed_over_ended, False),
            (bare_pause, False)):
        m = print_job_test.Machine()
        prepare(m)
        got = kept_after_removal(varfile, {
            'indx_toolchanger': m.changer,
            'print_stats': m.objects['print_stats']}, m.reactor)
        check(got == kept, "%s: the filament is %s" % (
            prepare.__name__, "kept" if kept else "forgotten"))
    # A printer without the tool changer has print_stats alone
    for state, kept in (("standby", False), ("printing", True),
                        ("paused", True), ("complete", False)):
        m = print_job_test.Machine()
        m.objects['print_stats'].state = state
        got = kept_after_removal(
            varfile, {'print_stats': m.objects['print_stats']}, m.reactor)
        check(got == kept, "%s, without a tool changer: %s" % (
            state, "kept" if kept else "forgotten"))
    check(not kept_after_removal(varfile, {}, print_job_test.Reactor()),
          "with nothing that knows of prints: forgotten")

# The timer asks the tool changer only when filament left a sensor, and
# leaves the check of the host's stream to the changer
def test_removal_and_stream(varfile):
    m = print_job_test.Machine()
    m.host_streams()
    asked = []
    current_job = m.changer.current_job
    def note(fresh=True):
        asked.append(fresh)
        return current_job(fresh)
    m.changer.current_job = note
    stream = lambda: (m.changer.stream_count, m.changer.stream_run,
                      m.changer.host_prints, m.changer.from_host)
    before = stream()
    def polls(f):
        for i in range(5):
            f._poll(0.)
        check(asked == [], "nothing is asked while the filament stays")
    kept_after_removal(varfile, {'indx_toolchanger': m.changer}, m.reactor,
                       polls)
    check(asked == [False] and stream() == before,
          "one question, and the stream is as it was: %s, %s"
          % (asked, stream()))

# What has left the sensor in a print, or once a load has fed it, is looked
# at when that is over: it is back, or the tool is empty
def test_removal_is_judged_later(varfile):
    class LoadFilament:
        active, fed, tool = True, True, 3
        def get_status(self, eventtime):
            return {'active': self.active, 'fed': self.fed,
                    'tool': self.tool}
    def start_print(m, load):
        load.active = False
        m.objects['print_stats'].start()
    def end_print(m, load):
        m.objects['print_stats'].state = "complete"
    def pause(m, load):
        m.objects['print_stats'].state = "paused"
    def nothing(m, load):
        pass
    def confirmed(m, load):
        load.active = False
    def of_tool(m, load, tool=5):
        load.tool = tool
    for begin, stay, end in ((start_print, pause, end_print),
                             (nothing, nothing, confirmed),
                             (nothing, nothing, of_tool)):
        for back in (False, True):
            m, load = print_job_test.Machine(), LoadFilament()
            m.objects['gcode_macro LOAD_FILAMENT'] = load
            f, gcode = start(varfile)
            said = []
            gcode.respond_info = said.append
            f.printer.objects.update({
                'indx_toolchanger': m.changer,
                'print_stats': m.objects['print_stats']})
            f.printer.get_reactor = lambda: m.reactor
            f.clear_on_removal = True
            f._sensor_objs, f._present = [None] * 8, [None] * 8
            f._sensor_objs[3] = sensor = PresenceSensor()
            gcode.run('SET_FILAMENT TOOL=3 TYPE=PETG')
            n = f.changes[3]
            has = lambda: (f.loaded[3], f.swapped[3], len(said),
                           f.changes[3] - n)
            begin(m, load)
            f._poll(0.)
            sensor.present = False
            f._poll(0.)
            stay(m, load)
            for i in range(3):
                f._poll(0.)
            what = "%s, %s, back: %s" % (begin.__name__, end.__name__, back)
            check(has() == ('PETG', False, 0, 0), "kept meanwhile (%s): %s"
                  % (what, has()))
            sensor.present = back
            if back:
                f._poll(0.)
            end(m, load)
            for i in range(3):
                f._poll(0.)
            # (one change either way: back in, or forgotten)
            check(has() == (('PETG', False, 0, 1) if back
                            else (fm.NONE, True, 1, 1)),
                  "... and then (%s): %s" % (what, has()))
    # A load that has not fed yet: the filament is that of before
    m, load = print_job_test.Machine(), LoadFilament()
    load.fed = False
    m.objects['gcode_macro LOAD_FILAMENT'] = load
    check(not kept_after_removal(varfile, {'indx_toolchanger': m.changer},
                                 m.reactor), "before the load has fed")

# A sensor that has no reading, or is off, has seen nothing leave
def test_sensor_without_a_reading(varfile):
    class Sensor:
        st = {}
        def get_status(self, eventtime):
            return dict(self.st)
    def status(state, enabled=True):
        return {'filament_detected': state == "has_filament",
                'enabled': enabled, 'state': state}
    HAS, NONE = status("has_filament"), status("no_filament")
    # (not calibrated, not connected, not read yet, switched off)
    nothing = [status(s) for s in ("not_calibrated", "not_connected",
                                   "not_initialized")]
    nothing += [status("no_filament", False), {}]
    # (a [filament_switch_sensor] of its own says no state)
    plain = lambda present: {'filament_detected': present, 'enabled': True}
    for readings, kept in (
            ([HAS] + nothing + [HAS], True), ([HAS] + nothing, True),
            (nothing + [NONE], True), ([HAS] + nothing + [NONE], False),
            ([HAS, NONE], False), ([plain(True), plain(False)], False),
            ([plain(True), dict(plain(False), enabled=False)], True)):
        f, gcode = start(varfile)
        f.clear_on_removal = True
        f._sensor_objs, f._present = [None] * 8, [None] * 8
        f._sensor_objs[3] = sensor = Sensor()
        gcode.run('SET_FILAMENT TOOL=3 TYPE=PETG')
        n = f.changes[3]
        for sensor.st in readings:
            f._poll(0.)
        check((f.loaded[3] == 'PETG') == kept
              and (f.changes[3] == n) == kept, "%s after %s"
              % (f.loaded[3], [st.get('state', st) for st in readings]))

# What M600 notes (print_change_test.py has it in a print)
def test_filament_out(varfile):
    f, gcode = start(varfile)
    gcode.run('SET_FILAMENT TOOL=1 TYPE=PETG SPOOL_ID=spool-a')
    # (nothing is out: the material and the spool stay)
    gcode.run('_NOTE_FILAMENT_OUT TOOL=1 OUT=0')
    check(slot(f, 1)['spool_id'] == 'spool-a', "nothing was out")
    # The print has ended by then: there is no change to go on with
    gcode.run('_NOTE_FILAMENT_OUT TOOL=1 OUT=1')
    check(f.loaded[1] == fm.NONE and f.get_status(0)['out'] == [False] * 8
          and start(varfile)[0].loaded[1] == fm.NONE, "out, with no print")
    # In a print: what is told meanwhile holds, also at the end of the print
    f._printing = lambda: True
    for line, material, spool in (
            ('SET_FILAMENT TOOL=1 TYPE=PLA SPOOL_ID=spool-b', 'PLA',
             'spool-b'),
            ('CLEAR_FILAMENT TOOL=1', fm.NONE, None)):
        gcode.run('SET_FILAMENT TOOL=1 TYPE=PETG SPOOL_ID=spool-a')
        gcode.run('_NOTE_FILAMENT_OUT TOOL=1 OUT=1')
        check(f.out[1] and slot(f, 1)['spool_id'] == 'spool-a', "it is out")
        gcode.run(line)
        f._handle_job(1, "file", "none", "printing")
        for filaments in (f, start(varfile)[0]):
            check((slot(filaments, 1)['material'],
                   slot(filaments, 1)['spool_id']) == (material, spool)
                  and not filaments.out[1], "%s, while it is out" % (line,))

# The parameters that M865 saves are those of the same name after a restart,
# and those that an older version saved are read
def test_own_parameters(varfile):
    f, gcode = start(varfile)
    NAMES = ("PLA+", "MY_PLA", "PLA-CF", "PLA", "MY-PLA", "A_B+C-D")
    for i, name in enumerate(NAMES):
        gcode.run('M865 S"%s" T%d B%d A1' % (name, 200 + i, 50 + i))
    def has(f, name):
        p = f.params(name)
        return p['nozzle'], p['bed'], p['abrasive']
    f, gcode = start(varfile)
    for i, name in enumerate(NAMES):
        check(has(f, name) == (200 + i, 50 + i, True), "%s after a restart: %s"
              % (name, has(f, name)))
    check(sorted(f.overrides) == sorted(NAMES), "and no other name: %s"
          % (sorted(f.overrides),))
    gcode.run('M865 S"PLA+" R')
    gcode.run('M865 S"MY_PLA" R T210')
    f, gcode = start(varfile)
    check('PLA+' not in f.overrides and has(f, "PLA+") == has(f, "PLA")
          and f.overrides['MY_PLA'] == {'nozzle': 210}
          and has(f, "MY-PLA") == (204, 54, True),
          "R sets back one name: %s" % (f.overrides,))
    # As an older version saved them: PLA+, MY_PLA (or MY-PLA) and PETG-CF
    for old in ("fil_ovr_pla__nozzle VALUE=221",
                "fil_ovr_pla__abrasive VALUE=1",
                "fil_ovr_my_pla_nozzle VALUE=222",
                "fil_ovr_petg_cf_bed VALUE=81",
                "fil_ovr_petg_nozzle VALUE=231",
                "fil_ovr_asa_nozzle VALUE=None"):
        varfile_old = varfile + ".old"
        start(varfile_old)[1].run("SAVE_VARIABLE VARIABLE=" + old)
    def nozzles(f):
        return [f.params(n)['nozzle'] for n in ("PLA+", "MY_PLA", "MY-PLA",
                                                "PETG-CF", "PETG", "ASA")]
    f, gcode = start(varfile_old)
    check(nozzles(f) == [221, 222, 222, 231, 231, 260]
          and f.params("PETG-CF")['bed'] == 81
          and f.params("PLA+")['abrasive'] and f.known("MY_PLA")
          and f.params("PLA")['nozzle'] == 215,
          "what an older version saved: %s, %s" % (nozzles(f), f.overrides))
    # A change is saved under the name itself, with what was saved before
    # - at once as after the next start, where MY-PLA is no name any more
    gcode.run('M865 S"MY_PLA" B66')
    gcode.run('M865 S"PETG_CF" R')
    gcode.run('M865 S"PLA+" R')
    now = f.overrides, nozzles(f), f.known("MY-PLA"), f.known("PETG_CF")
    f, gcode = start(varfile_old)
    check(now == (f.overrides, nozzles(f), f.known("MY-PLA"),
                  f.known("PETG_CF")) and not now[2],
          "before and after a restart: %s, %s" % (now, f.overrides))
    check(f.overrides['MY_PLA'] == {'nozzle': 222, 'bed': 66}
          and 'MY-PLA' not in f.overrides and 'PLA+' not in f.overrides
          and nozzles(f)[3:5] == [231, 231],
          "changed and set back since: %s" % (f.overrides,))

# M865 takes what the next start takes, and no more; what is saved and is
# too high for this printer is left out, and told
def test_limits(varfile):
    f, gcode = start(varfile)
    for line, most in (('T286', 285), ('P286', 285), ('B116', 115),
                       ('R T286', 285), ('T200 B116', 115)):
        gcode.run('M865 S"PLA" T205 B55')
        before = (dict(f.overrides), dict(f.printer.objects[
            'save_variables'].allVariables))
        msg = fails(gcode, 'M865 S"PLA" ' + line) or ""
        check("a whole number from 0 to %d" % (most,) in msg
              and before == (f.overrides, f.printer.objects[
                  'save_variables'].allVariables),
              "M865 S\"PLA\" %s is refused: %s" % (line, msg))
    # (what stands behind it is no parameter: a comment, or a checksum)
    gcode.run('M865 S"PLA" T205 B55 ; the filament of tool 1, R to reset')
    check(f.overrides["PLA"] == {'nozzle': 205, 'bed': 55},
          "a comment: %s" % (f.overrides,))
    gcode.run('N12 M865 S"PLA" T206*71')
    check(f.overrides["PLA"] == {'nozzle': 206, 'bed': 55},
          "a checksum: %s" % (f.overrides,))
    # (no heater of the material: the chamber)
    gcode.run('M865 S"PLA" T285 P285 B115 E300')
    f, gcode = start(varfile)
    check(f.params("PLA")['nozzle'] == 285 and not f.left_out, "285 C")
    hotter = dict(extruder=310., bed=130.)
    f, gcode = start(varfile, **hotter)
    gcode.run('M865 S"PLA" T305 P305 B125 E300')
    f, gcode = start(varfile, **hotter)
    p = f.params("PLA")
    check((p['nozzle'], p['preheat'], p['bed'], p['chamber_max'])
          == (305, 305, 125, 300) and not f.left_out, "the highest that it"
          " takes, after a restart: %s" % (p,))
    # The same values on a printer that takes less, and what is no number
    gcode.run('M865 S"PETG" H40')
    gcode.run('SAVE_VARIABLE VARIABLE=fil_ovr_petg_nozzle VALUE=400')
    gcode.run('SAVE_VARIABLE VARIABLE=fil_set_petg_bed VALUE="\'hot\'"')
    f, gcode = start(varfile)
    said = []
    gcode.respond_info = said.append
    f._report_left_out()
    p, petg = f.params("PLA"), f.params("PETG")
    check((p['nozzle'], p['preheat'], p['bed'], p['chamber_max'])
          == (215, 150, 60, 300), "PLA has its defaults: %s" % (p,))
    check((petg['nozzle'], petg['bed'], petg['heatbreak'])
          == (230, 85, 40), "so has PETG, and what was right: %s" % (petg,))
    for words in ("nozzle setting for PLA (305)", "allows 285 C",
                  "preheat setting for PLA (305)", "allows 115 C",
                  "bed setting for PLA (125)", "nozzle setting for PETG (400)",
                  "bed setting for PETG (hot)"):
        check([m for m in said if words in m], "told: %s in %s"
              % (words, said))
    check(len(said) == 5, "each once: %s" % (said,))
    # (R clears it for good)
    for name in ("PLA", "PETG"):
        gcode.run('M865 S"%s" R' % (name,))
    f, gcode = start(varfile)
    check(not f.left_out and not f.overrides, "set back: %s, %s"
          % (f.left_out, f.overrides))
    # What the configuration has wrong is an error, as ever
    for section, words in (({'nozzle': 286}, "wants nozzle 286C but extruder"
                            " max_temp is 290C"),
                           ({'preheat': 286}, "wants nozzle 286C"),
                           ({'bed': 116}, "wants bed 116C but heater_bed"
                            " max_temp is 120C")):
        try:
            start(varfile + ".new", sections={'PLA': section})
            error = "nothing"
        except CommandError as e:
            error = str(e)
        check(words in error, "[filaments PLA] %s: %s" % (section, error))

# A command that is refused changes nothing: the flow of a file that is not
# printed is not that of the filament that is loaded, and M865 with a tool
# that there is not changes no parameters
def test_refused(varfile):
    f, gcode = start(varfile)
    flow = lambda: f._effective_mvs(1)
    gcode.run('SET_FILAMENT TOOL=1 TYPE=FLEX')
    check(flow() == 2.5, "a flexible filament flows at 2.5mm^3/s")
    msg = fails(gcode, 'FILAMENT_CHECK TOOL=1 MATERIAL=PLA MVS=15')
    check("FILAMENT MISMATCH" in (msg or "") and flow() == 2.5,
          "... also once a file for PLA was refused: %s" % (flow(),))
    gcode.run('FILAMENT_CHECK TOOL=1 MATERIAL=FLEX MVS=2')
    check(flow() == 2., "a file for it has its own: %s" % (flow(),))
    gcode.run('FILAMENT_CHECK TOOL=1 MATERIAL=PLA MVS=3 ON_MISMATCH=WARN')
    check(flow() == 3., "and so has one that is only warned of: %s"
          % (flow(),))
    # (one that is adopted, and a file without a material)
    gcode.run('CLEAR_FILAMENT TOOL=1')
    gcode.run('FILAMENT_CHECK TOOL=1 MATERIAL=PLA MVS=9')
    check(f.loaded[1] == 'PLA' and flow() == 9., "adopted with its flow")
    gcode.run('FILAMENT_CHECK TOOL=1 MVS=8')
    check(flow() == 8., "a file that names no material")
    # M865
    for line in ('M865 L8 S"PLA" T190', 'M865 L8 S"PLA" R',
                 'M865 L-1 S"PLA" T190', 'M865 LX S"PLA" T190',
                 'M865 L1.5 S"PLA" T190', 'M865 L S"PLA" T190',
                 'M865 I8 T190', 'M865 IX T190', 'M865 Inan', 'M865 I1.5',
                 # (also with one that is right before it)
                 'M865 S"PLA" THOT', 'M865 S"PLA" Tnan', 'M865 S"PLA" Tinf',
                 'M865 S"PLA" T-5', 'M865 S"PLA" T190.5',
                 'M865 S"PLA" E501', 'M865 S"PLA" T190 Bnan',
                 'M865 S"PLA" T190 F2', 'M865 S"PLA" T190 Ayes',
                 'M865 S"PLA" T190 G-1', 'M865 S"PLA" R T1e999'):
        gcode.run('M865 S"PLA" T205')
        before = (dict(f.overrides), list(f.loaded))
        check("a whole number from 0 to " in (fails(gcode, line) or "")
              and (f.overrides, f.loaded) == before
              and f.params('PLA')['nozzle'] == 205,
              "'%s' is refused and changes nothing" % (line,))
    f, gcode = start(varfile)
    check(f.params('PLA')['nozzle'] == 205, "nor after a restart")
    gcode.run('M865 S"PLA" T"215.0" B60 F1 A0')
    check([f.params('PLA')[p] for p in ('nozzle', 'bed', 'filtration',
                                        'abrasive')] == [215, 60, True, False],
          "M865 with parameters that are right: %s" % (f.params('PLA'),))
    gcode.run('M865 L7 S"PLA" T190')
    check(f.params('PLA')['nozzle'] == 190 and f.loaded[7] == 'PLA',
          "M865 with a tool that there is")

# What a tool may be loaded with: a name of the list, or one of its presets
# and aliases with more behind it that is no letter.  And the parameters are
# those of that preset.
def test_materials(varfile):
    f, gcode = start(varfile)
    f.overrides['WOOD'] = {'nozzle': 200}
    def refusal(name, more=""):
        return fails(gcode, '_FILAMENT_MATERIAL_CHECK TYPE="%s"%s'
                     % (name, more))
    for name, nozzle, soft in (
            ("PLA", 215, False), ("FLEX", 240, True), ("TPU", 240, True),
            ("NYLON", 285, False), ("WOOD", 200, False),
            ("PETG-CF", 230, False), ("PLA+", 215, False),
            ("PCTG", 260, False), ("pctg", 260, False),
            ("PCTG-CF", 260, False),
            ("PA6-CF", 285, False), ("PC-CF", 275, False),
            ("FLEX-85A", 240, True), ("TPU-95A", 240, True),
            ("TPE85", 240, True), ("NYLON-CF", 285, False),
            ("POLYCARBONATE_FR", 275, False), ("petg-cf", 230, False)):
        p = f.params(name.upper())
        check(refusal(name) is None and f.known(name) and
              (p['nozzle'], p['is_flexible']) == (nozzle, soft),
              "%s may be loaded, at %d C, flexible: %s"
              % (name, p['nozzle'], p['is_flexible']))
    # Another material, whatever its name begins with
    for name in ("PCTGX", "PPS", "PPS-CF", "PAHT-CF", "PLABLEND", "TPUX",
                 "NYLONX-CF", "EXAMPLE", "WOODY", "WOOD-CF"):
        msg = refusal(name) or ""
        check(msg == "LOAD_FILAMENT FILAMENT=%s: not a material in"
              " [filaments]. Choose one from LIST_FILAMENTS with FILAMENT=,"
              " or add a [filaments %s] section with its temperatures"
              % (name, name), "%s is refused: %s" % (name, msg))
    # What SET_FILAMENT would note as another name
    for name in ("", "---", "PLA 1", "PLA,PETG", "PETG.1", "PLA\u00df"):
        check("not a valid material name" in (refusal(name) or ""),
              "'%s' is refused" % (name,))
    # What was typed, and whose name it is
    check(refusal("PPS", " COMMAND=CHANGE_ALL TOOL=3").startswith(
        "CHANGE_ALL: tool 3 has 'PPS', which is not a material in"
        " [filaments]. Choose one from LIST_FILAMENTS"),
        "the material that a tool has")
    # With a section of its own it is one
    f.overrides['PPS'] = {'nozzle': 285}
    check(refusal("PPS") is None and f.params("PPS")['nozzle'] == 285,
          "PPS with a section of its own")
    # A section goes before the material that an alias stands for
    f.overrides['TPU-95A'] = {'nozzle': 225}
    p = f.params("TPU-95A")
    check(p['nozzle'] == 225 and p['is_flexible'] and p['mvs'] == 2.5,
          "TPU-95A with a section of its own")
    # What is noted all the same, and what the user is told to add (#362)
    said = gcode.run('SET_FILAMENT TOOL=2 TYPE=EXAMPLE').said
    check(said == ["Tool 2: 'EXAMPLE' was saved, but it isn't a known"
                   " material, so the printer has no temperatures for it."
                   " Add [filaments EXAMPLE], or set them with M865. Known:"
                   " ABS, ASA, FLEX, HIPS, PA, PC, PCTG, PETG, PLA, PP,"
                   " PVB"],
          "SET_FILAMENT of a name that is not known: %s" % (said,))
    said = gcode.run('SET_FILAMENT TOOL=2 TYPE=TPU-95A').said
    check("(parameters from FLEX)" in said[-1], "SET_FILAMENT TPU-95A")

# A name that begins like a preset and goes on with a letter is another
# material for all that goes by its parameters, as it is for a load (#563:
# PCTG, which was not in the table then, was PC, with the chamber and the
# filtration of PC, and PPS and PPA were PP).  What a print of it wants of the chamber vent is asked of the
# real klippy/extras/indx_chamber_vent.py.
def test_names_that_begin_like_a_preset(varfile):
    f, gcode = start(varfile)
    class VentPrinter:
        def lookup_object(self, name, default=None):
            return f if name == 'filaments' else default
    vent = object.__new__(indx_chamber_vent.IndxChamberVent)
    vent.printer, vent.max_open_temp = VentPrinter(), 45.
    def wanted(name):
        return vent._wanted_state([name])
    check(wanted("PETG") == ('open', 30) and wanted("PC") == ('closed', 75)
          and wanted("PC-CF") == ('closed', 75)
          and wanted("PP-GF") == ('closed', 60),
          "the chamber vent for a print of PETG, of PC and of their variants")
    for name, preset in (("PCTGX", "PCTG"), ("PPS", "PP"), ("PPA", "PP"),
                         ("PAHT", "PA"), ("PLABLEND", "PLA")):
        p = f.params(name)
        check(f.base_preset(name) is None and not f.known(name)
              and p == fm.FIELDS and wanted(name) == (None, None),
              "%s is not %s: base %s, nozzle %s, bed %s, chamber %s,"
              " filtration %s, and the vent for a print of it %s"
              % (name, preset, f.base_preset(name), p['nozzle'], p['bed'],
                 p['chamber_target'], p['filtration'], wanted(name)))
    said = gcode.run('SET_FILAMENT TOOL=2 TYPE=PPS').said
    check("isn't a known material" in said[-1]
          and "parameters from" not in said[-1],
          "SET_FILAMENT of PPS: %s" % (said,))
    # (a file that was sliced for it is no file for a tool with PP)
    gcode.run('SET_FILAMENT TOOL=3 TYPE=PP')
    msg = fails(gcode, 'FILAMENT_CHECK TOOL=3 MATERIAL=PPS') or ""
    check(msg.startswith("FILAMENT MISMATCH on tool 3"),
          "a file for PPS with PP in the tool: %s" % (msg,))
    # A section of its own has what it says and the defaults for the rest,
    # and nothing of the preset
    f.overrides['PPS'] = {'nozzle': 285, 'bed': 105}
    p = f.params("PPS")
    check(f.known("PPS") and f.base_preset("PPS") is None
          and p == dict(fm.FIELDS, nozzle=285, bed=105)
          and wanted("PPS") == (None, None),
          "[filaments PPS] with nozzle and bed: preheat %s, heat break %s,"
          " chamber %s to %s, filtration %s, and the vent %s"
          % (p['preheat'], p['heatbreak'], p['chamber_min'],
             p['chamber_target'], p['filtration'], wanted("PPS")))
    f.overrides['PPS']['chamber_target'] = 55
    check(wanted("PPS") == ('closed', 55),
          "[filaments PPS] with a chamber temperature: %s"
          % (wanted("PPS"),))

# PCTG is a material of its own: neither PC, whose name it begins with, nor
# PETG, as which it was loaded while it was not in the table.  What cleans
# its nozzle before a mesh is asked of the real indx_nozzle_cleaner.py.
def test_pctg(varfile):
    f, gcode = start(varfile)
    said = gcode.run('SET_FILAMENT TOOL=2 TYPE=PCTG').said
    check(said == ["Tool 2: PCTG -- nozzle 260C, bed 85C, probe 170C,"
                   " chamber 40C"], "SET_FILAMENT of PCTG: %s" % (said,))
    p = f.params("PCTG")
    check(f.base_preset("PCTG") == "PCTG"
          and f.base_preset("PCTG-CF") == "PCTG"
          and f.base_preset("PC-CF") == "PC"
          and not (p['filtration'] or p['abrasive'] or p['is_flexible']),
          "whose parameters PCTG has: %s" % (p,))
    for other in ("PC", "PETG"):
        check(not f.is_same("PCTG", other) and not f.is_same(other, "PCTG"),
              "PCTG is not %s" % (other,))
    # A file for it, and one for another, and the other way round
    fails_on = lambda tool, material: fails(
        gcode, 'FILAMENT_CHECK TOOL=%d MATERIAL=%s' % (tool, material))
    check(fails_on(2, "PCTG") is None, "a file for PCTG with PCTG")
    for tool, other in ((3, "PETG"), (4, "PC")):
        gcode.run('SET_FILAMENT TOOL=%d TYPE=%s' % (tool, other))
        for msg in (fails_on(tool, "PCTG"), fails_on(2, other)):
            check((msg or "").startswith("FILAMENT MISMATCH on tool"),
                  "PCTG and %s: %s" % (other, msg))
    class FakePrinter:
        def lookup_object(self, name, default=None):
            return f if name == 'filaments' else default
        def get_reactor(self):
            return self
        def monotonic(self):
            return 0.
    # The vent opens for it (a chamber of 40 C), and is closed with PC
    vent = object.__new__(indx_chamber_vent.IndxChamberVent)
    vent.printer, vent.max_open_temp = FakePrinter(), 45.
    check(vent._wanted_state(["PCTG"]) == ('open', 40)
          and vent._wanted_state(["PCTG", "PC"]) == ('closed', 75),
          "the vent for PCTG: %s" % (vent._wanted_state(["PCTG"]),))
    # Its nozzle is cleaned at its own temperature, not at the default one
    cleaner = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
    cleaner.printer = cleaner.reactor = FakePrinter()
    got = cleaner._filament_params(2)
    check(got is not None and (got['nozzle'], got['preheat']) == (260, 170),
          "what the nozzle cleaner knows of PCTG: %s" % (got,))
    # A section that an owner has for it goes before the table
    f.overrides['PCTG'] = {'nozzle': 255}
    p = f.params("PCTG")
    check((p['nozzle'], p['bed'], p['chamber_target']) == (255, 85, 40),
          "[filaments PCTG] with a nozzle temperature: %s" % (p,))

# A disk that is full, or that fails in the middle of a write (some tell it
# only when the file is closed): an error, and what was saved before is still
# there after a restart, and nothing beside it.  With it go the numbers of the
# questions, which would come again from 1 (#478)
def test_failed_write(varfile):
    f, gcode = start(varfile)
    gcode.run('SAVE_VARIABLE VARIABLE=question_asked VALUE=41')
    gcode.run('SET_FILAMENT TOOL=2 TYPE=PETG COLOR=112233')
    saved = lambda f: dict(f.printer.objects['save_variables'].allVariables)
    files = lambda: sorted(os.listdir(os.path.dirname(varfile)))
    before = saved(f), files()
    for fits, closes in ((0, True), (20, True), (99999, False)):
        class FullDisk:
            def __init__(self, name, mode="r"):
                self.f, self.fits = open(name, mode), fits
            def write(self, text):
                self.f.write(text[:self.fits])
                self.fits -= len(text)
                if self.fits < 0:
                    raise OSError(28, "No space left on device")
            def close(self):
                written = self.fits != fits
                self.f.close()
                if written and not closes:
                    raise OSError(28, "No space left on device")
            def __getattr__(self, name):
                return getattr(self.f, name)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.close()
            def __iter__(self):
                return iter(self.f)
        sv_module.open = FullDisk
        logging.disable(logging.CRITICAL)
        try:
            msg = fails(gcode, 'SAVE_VARIABLE VARIABLE=question_asked VALUE=42')
        finally:
            del sv_module.open
            logging.disable(logging.NOTSET)
        check(msg == "Unable to save variable"
              and (saved(f), files()) == before,
              "a write that fails after %d letters: %s, %s, %s"
              % (fits, msg, saved(f), files()))
        f, gcode = start(varfile)
        check(saved(f) == before[0], "%d variables after a restart, before it"
              " %d" % (len(saved(f)), len(before[0])))
    gcode.run('SAVE_VARIABLE VARIABLE=question_asked VALUE=42')
    check(saved(start(varfile)[0]) == dict(before[0], question_asked=42)
          and files() == before[1], "the next write: %s" % (files(),))
    # (somebody has deleted it since)
    os.unlink(varfile)
    gcode.run('SAVE_VARIABLE VARIABLE=question_asked VALUE=43')
    check(saved(start(varfile)[0]) == dict(before[0], question_asked=43)
          and files() == before[1], "a write without the file: %s" % (files(),))

# What a command records of a tool or of a material is saved in one go: if that
# fails nothing is another one, neither here nor after a restart, and the same
# command once more does it (#519)
def test_failed_records(varfile):
    prepared = ('SET_FILAMENT TOOL=2 TYPE=PLA SPOOL_ID=old COLOR=112233',
                'SET_FILAMENT TOOL=5 TYPE=PETG', 'M865 S"PLA" T211 B61',
                'M865 S"OWN" T231')
    rename = os.rename
    def refuse(*args):
        raise OSError(28, "No space left on device")
    def look(f):
        return (f.get_status(0)['slots'], list(f.swapped), list(f.prev_material),
                {n: f.params(n) for n in ("PLA", "OWN", "PETG")}, f.overrides)
    # (what klippy doesn't keep: the changes, and the material before)
    def kept(state):
        return ([{k: v for k, v in s.items() if k != 'changes'}
                 for s in state[0]], state[1], state[3])
    for line in ('SET_FILAMENT_SPOOL TOOL=2 SPOOL_ID=new',
                 'SET_FILAMENT_SPOOL TOOL=2', 'SET_FILAMENT TOOL=2 TYPE=PETG',
                 'SET_FILAMENT TOOL=2 TYPE=PLA',
                 'SET_FILAMENT TOOL=2 TYPE=PETG SPOOL_ID=new',
                 'SET_FILAMENT TOOL=2 TYPE=---', 'CLEAR_FILAMENT TOOL=2',
                 'FILAMENT_CHECK TOOL=3 MATERIAL=PETG', 'M865 S"PLA" T215 B65',
                 'M865 S"PLA" R', 'M865 S"PLA" R T217', 'M865 S"OWN" R',
                 'M865 L2 S"PETG"'):
        if os.path.exists(varfile):
            os.unlink(varfile)
        f, gcode = start(varfile)
        for first in prepared:
            gcode.run(first)
        before = copy.deepcopy(look(f))
        with open(varfile) as saved:
            text = saved.read()
        logging.disable(logging.CRITICAL)
        os.rename = refuse
        try:
            for i in range(2):
                msg = fails(gcode, line)
                check(msg == "Unable to save variable" and look(f) == before,
                      "%s can't be saved: %s, %s" % (line, msg, look(f)))
        finally:
            os.rename = rename
            logging.disable(logging.NOTSET)
        with open(varfile) as saved:
            check(saved.read() == text, "%s: the file is another one" % (line,))
        check(kept(look(start(varfile)[0])) == kept(before),
              "%s, not saved, after a restart" % (line,))
        # The same line again, now that it can be saved
        gcode.run(line)
        after = look(f)
        check(kept(after) != kept(before) or line == prepared[0],
              "%s once more does nothing" % (line,))
        check(kept(look(start(varfile)[0])) == kept(after),
              "%s once more, after a restart: %s, not %s" % (
                  line, kept(look(start(varfile)[0])), kept(after)))

# Filament that leaves its sensor is noticed by a timer, and an error there
# shuts klippy down: it is told, and saved as soon as that is possible
def test_removal_not_saved(varfile):
    f, gcode = start(varfile)
    said, sensor = [], PresenceSensor()
    gcode.respond_info = said.append
    f.printer.get_reactor = lambda: None
    f._printing = lambda: False
    f._loading = lambda tool: False
    f.clear_on_removal = True
    f._sensor_objs, f._present = [None] * 8, [None] * 8
    f._sensor_objs[3] = sensor
    gcode.run('SET_FILAMENT TOOL=3 TYPE=PETG SPOOL_ID=spool-b')
    rename = os.rename
    def refuse(*args):
        raise OSError(28, "No space left on device")
    f._poll(0.)
    sensor.present = False
    logging.disable(logging.CRITICAL)
    os.rename = refuse
    try:
        for i in range(1, 100):
            f._poll(i * 2.)
    finally:
        os.rename = rename
        logging.disable(logging.NOTSET)
    check(len(said) == 2 and "can't save" in said[0]
          and "forgot 'PETG'" in said[1]
          and slot(f, 3)['material'] == fm.NONE and f.swapped[3]
          and slot(start(varfile)[0], 3)['spool_id'] == 'spool-b',
          "a removal that can't be saved: %s, %s" % (said, slot(f, 3)))
    # The next filament is in before the disk has room: nobody knows what it is
    sensor.present = True
    for i in range(100, 140):
        f._poll(i * 2.)
    again = start(varfile)[0]
    check(len(said) == 2 and not f._out_unsaved
          and slot(f, 3)['material'] == fm.NONE and f.swapped[3]
          and slot(again, 3) == slot(f, 3) and again.swapped[3],
          "it is saved later: %s, %s" % (said[2:], slot(again, 3)))

# What M600 has pulled out: a full disk doesn't stop the change, and the tool is
# saved as empty later, whether the print is over by then or not - but not one
# that has the new filament
def test_out_not_saved(varfile):
    rename = os.rename
    def refuse(*args):
        raise OSError(28, "No space left on device")
    for then in ("nothing", "over", "loaded", "another"):
        if os.path.exists(varfile):
            os.unlink(varfile)
        f, gcode = start(varfile)
        f._printing, f.clear_on_removal = lambda: True, False
        gcode.run('SET_FILAMENT TOOL=2 TYPE=PLA SPOOL_ID=old')
        logging.disable(logging.CRITICAL)
        os.rename = refuse
        try:
            gcode.run('_NOTE_FILAMENT_OUT TOOL=2 OUT=1')
            f._poll(2.)
            if then == "over":
                f._handle_job(1, "file", "none", "printing")
        finally:
            os.rename = rename
            logging.disable(logging.NOTSET)
        check(f.out[2] == (then != "over") and slot(start(varfile)[0], 2)[
            'spool_id'] == 'old', "%s: %s" % (then, slot(f, 2)))
        if then == "loaded":
            gcode.run('_NOTE_FILAMENT_OUT TOOL=2 OUT=0')
        elif then == "another":
            gcode.run('SET_FILAMENT TOOL=2 TYPE=PETG SPOOL_ID=new')
        for i in range(2, 40):
            f._poll(i * 2.)
        check(not f._out_unsaved, "%s: not saved" % (then,))
        found = slot(start(varfile)[0], 2)
        wanted = {"loaded": ('PLA', None), "another": ('PETG', 'new')}.get(
            then, (fm.NONE, None))
        check((found['material'], found['spool_id']) == wanted,
              "%s, after a restart: %s" % (then, found))

# The file may be a link to one that is kept elsewhere, in a backup or a git
# checkout: each write goes there, and the link stays.  So does what its owner
# lets others do with it
def test_linked_file():
    with tempfile.TemporaryDirectory() as tmp:
        config, kept = os.path.join(tmp, "config"), os.path.join(tmp, "kept")
        for name in (config, kept):
            os.mkdir(name)
        varfile = os.path.join(config, "variables.cfg")
        for link, target in ((False, varfile),
                             (True, os.path.join(kept, "saved.cfg"))):
            if link:
                os.unlink(varfile)
                os.symlink(os.path.join("..", "kept", "saved.cfg"), varfile)
            f, gcode = start(varfile)
            for mode in (0o600, 0o664):
                os.chmod(target, mode)
                gcode.run('SAVE_VARIABLE VARIABLE=a VALUE=%d' % (mode,))
                with open(target) as saved:
                    text = saved.read()
                check(os.path.islink(varfile) == link
                      and "a = %d\n" % (mode,) in text
                      and os.stat(target).st_mode & 0o777 == mode
                      and os.listdir(config) == ["variables.cfg"]
                      and os.listdir(kept) == ["saved.cfg"] * link,
                      "a write to the file (a link: %s, mode %o): %s, %o"
                      % (link, mode, text.split(),
                         os.stat(target).st_mode & 0o777))

def main():
    tmp = tempfile.mkdtemp()
    varfile = os.path.join(tmp, "variables.cfg")
    f, gcode = start(varfile)

    # The status: a slot per tool, nothing named yet
    st = f.get_status(0)
    check(len(st['slots']) == 8 and st['slots'][0] == {
        'material': fm.NONE, 'vendor': None, 'name': None, 'color': None,
        'filament_id': None, 'spool_id': None, 'changes': 0},
          "a slot per tool, empty at first")

    # SET_FILAMENT with the spool, as Dockside sends it
    g = gcode.run(BLUE)
    check(slot(f, 2) == {'material': 'PLA', 'vendor': 'Examplevendor',
                         'name': 'Examplevendor PLA Ocean Blue', 'color': '#1f5fa8',
                         'filament_id': '6500000000000000000000a1',
                         'spool_id': '6500000000000000000000a2'},
          "SET_FILAMENT names the spool with the material")
    check("Examplevendor PLA Ocean Blue (#1f5fa8)" in g.said[-1], "and says so")
    check(slot(f, 1)['vendor'] is None, "the other tools keep theirs")
    # (a quoted colour with its '#' is the same)
    gcode.run('SET_FILAMENT TOOL=3 TYPE=PETG COLOR="#112233" VENDOR=Othervendor')
    check(slot(f, 3)['color'] == '#112233' and slot(f, 3)['name'] is None,
          "a quoted #colour, and fields that were not given stay empty")

    # Kept across a restart, through save_variables' file
    f, gcode = start(varfile)
    check(slot(f, 2)['name'] == 'Examplevendor PLA Ocean Blue'
          and slot(f, 2)['spool_id'] == '6500000000000000000000a2'
          and slot(f, 3)['vendor'] == 'Othervendor', "kept across a restart")

    # Whatever sets the material forgets the spool
    gcode.run('SET_FILAMENT TOOL=2 TYPE=PLA')
    check(slot(f, 2)['material'] == 'PLA' and slot(f, 2)['vendor'] is None,
          "SET_FILAMENT without a spool: the same material, no spool")
    gcode.run(BLUE)
    gcode.run('M865 L2 S"PETG"')
    check(slot(f, 2)['material'] == 'PETG' and slot(f, 2)['spool_id'] is None,
          "M865 L forgets it")
    gcode.run(BLUE)
    f._set(2, fm.NONE, swapped=True)            # (the sensor saw it go)
    check(slot(f, 2)['material'] == fm.NONE and slot(f, 2)['name'] is None,
          "a removal forgets it")
    gcode.run(BLUE)
    gcode.run('CLEAR_FILAMENT TOOL=2')
    check(slot(f, 2)['name'] is None, "CLEAR_FILAMENT forgets it")
    f, gcode = start(varfile)
    check(slot(f, 2)['name'] is None, "and it stays forgotten after a restart")

    # SET_FILAMENT_SPOOL: the spool alone, the material as it is
    gcode.run('SET_FILAMENT TOOL=4 TYPE=ASA')
    g = gcode.run('SET_FILAMENT_SPOOL TOOL=4 VENDOR="Othervendor" NAME="Othervendor ASA White"'
                  ' COLOR=f4f4f4 SPOOL_ID=s-4')
    check(slot(f, 4) == {'material': 'ASA', 'vendor': 'Othervendor',
                         'name': 'Othervendor ASA White', 'color': '#f4f4f4',
                         'filament_id': None, 'spool_id': 's-4'},
          "SET_FILAMENT_SPOOL names the spool of the material that is there")
    gcode.run('SET_FILAMENT_SPOOL TOOL=4 COLOR=ff0000')
    check(slot(f, 4) == {'material': 'ASA', 'vendor': None, 'name': None,
                         'color': '#ff0000', 'filament_id': None, 'spool_id': None},
          "a call names the whole spool: what it leaves out is not kept")
    gcode.run('SET_FILAMENT_SPOOL TOOL=4')
    check(slot(f, 4)['material'] == 'ASA' and slot(f, 4)['vendor'] is None,
          "SET_FILAMENT_SPOOL with nothing forgets it, the material stays")
    check("no material recorded" in (
        fails(gcode, 'SET_FILAMENT_SPOOL TOOL=5 VENDOR=X') or ""),
          "no spool for a tool without a material")
    check("needs a material" in (fails(gcode, 'SET_FILAMENT TOOL=5 TYPE=--- VENDOR=X') or ""),
          "no spool with TYPE=---")

    # What is not a colour or an id is refused; names lose what cannot be kept
    check(fails(gcode, 'SET_FILAMENT_SPOOL TOOL=4 COLOR=blue') is not None,
          "COLOR=blue is refused")
    check(fails(gcode, 'SET_FILAMENT_SPOOL TOOL=4 SPOOL_ID="a b"') is not None,
          "an id with a space is refused")
    check(fails(gcode, 'SET_FILAMENT_SPOOL TOOL=4 COLOR=#1f5fa8') is None
          and slot(f, 4)['color'] is None,
          "an unquoted #colour is a comment to G-code: nothing is set")
    gcode.run('SET_FILAMENT_SPOOL TOOL=4 VENDOR="Tést \\"Quoted\\" O\'Brien" '
              'NAME="PETG 20% CF \\\\ x \x7f\x01  end"')
    sp = slot(f, 4)
    check(sp['vendor'] == 'Tést Quoted OBrien' and sp['name'] == 'PETG 20 CF x end',
          "names keep letters of any language, lose quotes, %, \\ and controls")
    gcode.run('SET_FILAMENT_SPOOL TOOL=4 NAME="%s"' % ("x" * 200,))
    check(len(slot(f, 4)['name']) == fm.SPOOL_TEXT_MAX, "a long name is cut")
    gcode.run('SET_FILAMENT_SPOOL TOOL=4 VENDOR="Testvendor" NAME="Testvendor PLA — Original"')
    f, gcode = start(varfile)
    check(slot(f, 4)['name'] == 'Testvendor PLA — Original'
          and slot(f, 4)['vendor'] == 'Testvendor',
          "a name with a dash of Filament DB is kept across a restart")

    # A spool that was kept for a tool whose material is gone is not taken up
    sv = f.printer.lookup_object('save_variables')
    gcode.run('SAVE_VARIABLE VARIABLE=fil_tool6 VALUE="\'---\'"')
    gcode.run('SAVE_VARIABLE VARIABLE=fil_spool6 VALUE="{\'vendor\': \'Stale\'}"')
    f, gcode = start(varfile)
    check(slot(f, 6)['vendor'] is None, "no spool without its material after a restart")

    # LIST_FILAMENTS and QUERY_FILAMENT say it
    gcode.run(BLUE)
    out = gcode.run('LIST_FILAMENTS').said[-1]
    check("tool 2: PLA -- Examplevendor Examplevendor PLA Ocean Blue (#1f5fa8)" in out,
          "LIST_FILAMENTS names the spool")
    out = gcode.run('QUERY_FILAMENT TOOL=2').said[-1]
    check(out.startswith("Tool 2: PLA -- Examplevendor"), "QUERY_FILAMENT names it")

    # A print that adopts its material has no spool for it
    gcode.run('CLEAR_FILAMENT TOOL=2')
    gcode.run('FILAMENT_CHECK TOOL=2 MATERIAL=PETG')
    check(slot(f, 2) == {'material': 'PETG', 'vendor': None, 'name': None, 'color': None,
                         'filament_id': None, 'spool_id': None},
          "a material adopted from the G-code has no spool")
    test_changes(os.path.join(tmp, "changes.cfg"))
    test_removal_in_print(os.path.join(tmp, "removal.cfg"))
    test_removal_and_stream(os.path.join(tmp, "stream.cfg"))
    test_removal_is_judged_later(os.path.join(tmp, "later.cfg"))
    test_sensor_without_a_reading(os.path.join(tmp, "reading.cfg"))
    test_filament_out(os.path.join(tmp, "out.cfg"))
    test_own_parameters(os.path.join(tmp, "own.cfg"))
    test_limits(os.path.join(tmp, "limits.cfg"))
    test_refused(os.path.join(tmp, "refused.cfg"))
    test_materials(os.path.join(tmp, "materials.cfg"))
    test_names_that_begin_like_a_preset(os.path.join(tmp, "begin.cfg"))
    test_pctg(os.path.join(tmp, "pctg.cfg"))
    test_failed_write(os.path.join(tmp, "write.cfg"))
    test_failed_records(os.path.join(tmp, "records.cfg"))
    test_removal_not_saved(os.path.join(tmp, "not_saved.cfg"))
    test_out_not_saved(os.path.join(tmp, "out_not_saved.cfg"))
    test_linked_file()
    print("PASSED")

if __name__ == '__main__':
    main()
