#!/usr/bin/env python3
# What belongs to one print ends with it: its tool mapping and its spool
# joins (klippy/extras/indx_tool_mapping.py) and its runout
# (klippy/extras/indx_filament_sensors.py), with the real print job of
# the tool changer.
#
# - each end of a print, of a file and of a host, and what is no end: a
#   pause, and a host that hands its print to the SD card
# - what is mapped right after the end, before the tool changer has seen
#   it, is the next print's; and a print that starts without a mapping
#   right after one that had one does not get that
# - what is put away for a print that starts later is not for one before,
#   nor for one after it if that print can not start, and what has another
#   number is not touched
# - a runout is one of the print that runs, or none
# - and one of a tool that the print uses: not of the one that was left in
#   the head before its first T<n>
# - one that was seen in a print and has its turn in the next one is of
#   neither (#486)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TEST_DIR, "..", "..", "..", "klippy"))
from extras import indx_filament_sensors, indx_tool_mapping
import print_job_test

SWAPPED = [2, 1, -1, 3]
NONE = [0, 1, 2, 3]

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Refused(Exception):
    pass

class Gcode:
    def __init__(self):
        self.said, self.ran, self.start = [], [], None
    def register_command(self, name, func, desc=None):
        pass
    def respond_info(self, msg, log=True):
        self.said.append(msg)
    def run_script_from_command(self, script):
        self.ran.append(script)
        self.start()

class Gcmd:
    error = Refused
    def __init__(self, **params):
        self.params = params
    def get_command_parameters(self):
        return self.params
    def get_int(self, name, default=None, minval=None, maxval=None):
        value = self.params.get(name, default)
        return value if value is None else int(value)
    def get_float(self, name, default=None):
        value = self.params.get(name, default)
        return value if value is None else float(value)
    def get(self, name, default=None):
        return self.params.get(name, default)
    def respond_info(self, msg):
        pass

# The configuration, of a printer without any macros
class Config:
    error = Refused
    def __init__(self, machine):
        self.machine = machine
    def get_printer(self):
        return self.machine
    def get_name(self):
        return "indx_tool_mapping"
    def get(self, name, default=None):
        return default
    def getfloat(self, name, default=None, **limits):
        return default

class Machine(print_job_test.Machine):
    command_error = Refused
    def __init__(self):
        self.handlers = {}
        self.gcode = Gcode()
        print_job_test.Machine.__init__(self)
        self.objects.update({
            'gcode': self.gcode, 'indx_toolchanger': self.changer,
            'gcode_macro': type("Macros", (), {
                'load_template': lambda self, config, name, default="": None
            })()})
        self.mapping = indx_tool_mapping.IndxToolMapping(Config(self))
        self.stats = self.objects['print_stats']
        # The sensors, as they are once klippy runs
        s = indx_filament_sensors.IndxFilamentSensors.__new__(
            indx_filament_sensors.IndxFilamentSensors)
        s.printer, s.reactor, s.name = self, self.reactor, "sensors"
        s.state, s.gcode, s.hold = "ok", self.gcode, 0
        s.handled, s.handled_job, s.was_printing = set(), None, False
        s.runout_tool = s.runout_job = None
        s.runout_gcode, s.runout_pause = None, False
        s.sensors = [type("Sensor", (), {
            'state': "has_filament", 'detected': True, 'enabled': True,
            'tool': tool})() for tool in range(4)]
        self.sensors = s
        self.register_event_handler("indx_toolchanger:job", s._handle_job)
    def load_object(self, config, name):
        return self.objects[name]
    def is_shutdown(self):
        return False
    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)
    def send_event(self, event, *params):
        print_job_test.Machine.send_event(self, event, *params)
        for callback in self.handlers.get(event, []):
            callback(*params)
    def m863(self, **params):
        self.mapping.cmd_M863(Gcmd(**params))
    def m864(self, **params):
        self.mapping.cmd_M864(Gcmd(**params))
    def tool_mapping(self, **params):
        self.mapping.cmd_INDX_TOOL_MAPPING(Gcmd(**params))
    # A screen or a start g-code maps for a print: tool 0 is tool 2, and
    # tool 3 goes on when that one runs out
    def map(self):
        self.m863(M="", P=2, L=0)
        self.m863(E=1)
        self.m864(J="", A=2, B=3)
    def state(self):
        st = self.mapping.get_status(self.reactor.now)
        return st['enabled'], st['gcode_to_tool'], st['joins']
    def mapped(self, what):
        check(self.state() == (True, SWAPPED, [[2, 3]]),
              "%s: the mapping is gone: %s" % (what, self.state()))
        check(self.mapping.map_tool(0) == 2, "%s: tool 0" % (what,))
    def unmapped(self, what):
        check(self.mapping.map_tool(0) == 0, "%s: tool 0 is tool %s"
              % (what, self.mapping.map_tool(0)))
        check(self.state() == (False, NONE, []),
              "%s: there is still a mapping: %s" % (what, self.state()))
    def number(self):
        return self.mapping.get_status(self.reactor.now)['job']
    def told(self):
        said, self.gcode.said = self.gcode.said, []
        return len([msg for msg in said if "The print is over" in msg])

# The mapping of a file lasts as long as its print, whatever ends it
def test_file():
    for end in ("complete", "cancelled", "error", "standby"):
        m = Machine()
        m.map()
        check(m.number() is None, "a mapping for a print to come: %s"
              % (m.number(),))
        for i in range(3):
            m.poll()
        m.mapped("before the print")
        m.stats.start()
        m.poll()
        m.mapped("in the print")
        check(m.number() == m.look()[0] == 1, "its number: %s" % (m.number(),))
        for state in ("paused", "printing", "paused"):
            m.stats.state = state
            m.poll()
            m.mapped("a file that is %s" % (state,))
            check(m.number() == 1, "its number, %s" % (state,))
        check(m.told() == 0, "an end was told in the print")
        m.stats.state = end
        m.poll()
        m.unmapped("after a print that ended '%s'" % (end,))
        check(m.number() is None and m.told() == 1, "the end '%s' is told"
              " once" % (end,))
        # The next one is as it was sliced, and nothing is told of it
        m.stats.start()
        m.poll()
        m.unmapped("the print after '%s'" % (end,))
        m.stats.state = "complete"
        m.poll()
        check(m.told() == 0, "the end of a print without a mapping")

# Nobody has looked since the end: what is mapped then is the next
# print's, and what is left of the one before is not
def test_between_two_looks():
    m = Machine()
    m.map()
    m.stats.start()
    m.poll()
    m.stats.state = "complete"
    # (a screen maps for the next print at once, with other tools)
    m.m863(M="", P=1, L=3)
    m.m863(E=1)
    m.m864(J="", A=0, B=2)
    want = (True, [0, -1, 2, 1], [[0, 2]])
    check(m.state() == want, "mapped after the end: %s" % (m.state(),))
    m.stats.start()
    m.poll()
    check(m.state() == want and m.number() == 2,
          "in the next print: %s" % (m.state(),))
    # The next print starts right after the last line of this one, with
    # no mapping: its first tool is its own
    m.stats.state = "complete"
    m.stats.start()
    check(m.mapping.map_tool(3) == 3, "tool 3 of the print after")
    m.unmapped("back to back")
    # A join alone
    m.stats.state = "complete"
    m.m864(J="", A=0, B=1)
    check(m.state()[2] == [[0, 1]], "a join after the end")
    # A short print that nobody has seen takes the mapping along
    m.map()
    m.stats.start()
    m.stats.state = "complete"
    m.unmapped("after a print between two looks")

# A print of a host: its own end, one that it does not tell, the next one
def test_host():
    m = Machine()
    m.map()
    m.host_print('start')
    m.host_streams()
    m.poll()
    m.mapped("a host prints")
    check(m.number() == 1, "its number")
    m.host_print('pause')
    m.mapped("a pause of the host")
    m.host_print('resume')
    m.host_print('end')
    m.unmapped("its end")
    m.map()
    m.host_print('start')
    m.poll()
    m.mapped("the next one")
    # (it ends with the start of another one)
    m.host_print('start')
    m.unmapped("a start without an end before it")
    m.host_print('end')
    # One that is only seen by its moves, after the lines that map
    m.map()
    m.host_streams()
    m.poll()
    check(m.look()[1:] == ("host", "printing"), "a print by its moves")
    m.mapped("a print that is seen by its moves")
    m.stops()
    m.nozzle.target = 0.
    m.poll()
    m.unmapped("its heaters are off")

# A host that hands its print to the SD card: one print, with the end of
# the file
def test_handoff():
    for looked in (True, False):
        m = Machine()
        m.host_print('start')
        m.map()
        m.stats.start()
        if looked:
            m.poll()
        m.mapped("the file of a host")
        check(m.look()[1] == "file" and m.number() == m.look()[0] == 2,
              "the number of the file: %s" % (m.number(),))
        check(m.told() == 0, "the hand-off is no end")
        m.stats.state = "complete"
        m.unmapped("the end of that file")
        check(m.told() == 1, "the end is told")
        m.host_print('end')
        m.unmapped("the end of the host's")

# What is put away for a print that starts later is not used before, and
# what is mapped in between does not come with it
def test_put_away():
    m = Machine()
    m.map()
    m.tool_mapping(KEEP=1)
    m.unmapped("while it waits")
    check(m.mapping.get_status(0.)['kept'], "nothing was put away")
    m.stats.start()
    m.poll()
    m.unmapped("another print meanwhile")
    m.stats.state = "complete"
    m.m863(M="", P=1, L=3)
    m.m863(E=1)
    m.tool_mapping(RESTORE=1)
    m.mapped("put back")
    m.stats.start()
    m.poll()
    m.mapped("in its print")
    m.stats.state = "complete"
    m.poll()
    m.unmapped("after its print")
    # Dropped with its print
    m.map()
    m.tool_mapping(KEEP=1)
    m.tool_mapping(DROP=1)
    check(not m.mapping.get_status(0.)['kept'], "it was not dropped")
    try:
        m.tool_mapping(RESTORE=1)
    except Refused:
        pass
    else:
        check(False, "what was dropped came back")
    m.unmapped("dropped")

# Whoever says whose it is (ID) gets that, or nothing: what is put away for
# something else stays, and so does what is mapped (#482)
def test_put_away_for_another():
    def state(m):
        return m.state(), m.mapping.kept, m.mapping.kept_id
    for kept in ({'ID': 77}, {}, None):
        for params in ({}, {'FILENAME': "a file.gcode"}):
            m = Machine()
            m.gcode.start = m.stats.start
            m.map()
            if kept is not None:
                m.tool_mapping(KEEP=1, **kept)
            m.m863(M="", P=1, L=3)
            m.m863(E=1)
            before = state(m)
            m.tool_mapping(DROP=1, ID=5)
            check(state(m) == before, "%s: DROP took %s, was %s"
                  % (kept, state(m), before))
            try:
                m.tool_mapping(RESTORE=1, ID=5, **params)
            except Refused as e:
                check(kept is None or "nothing was changed" in str(e),
                      "%s: %s" % (kept, e))
            else:
                check(False, "%s: that of another one was put back" % (kept,))
            check(state(m) == before and not m.gcode.ran,
                  "%s, %s: RESTORE took %s, was %s, ran %s"
                  % (kept, params, state(m), before, m.gcode.ran))
    # The right number, and none at all
    for params in ({'ID': 77}, {}):
        m = Machine()
        m.map()
        m.tool_mapping(KEEP=1, ID=77)
        m.tool_mapping(RESTORE=1, **params)
        m.mapped("put back, %s" % (params,))
        m.tool_mapping(KEEP=1, ID=77)
        m.tool_mapping(DROP=1, **params)
        check(m.mapping.kept is None and m.mapping.kept_id is None,
              "not dropped, %s" % (params,))

# A runout is one of the print that runs: not of the one before
def test_runout():
    m = Machine()
    def status():
        st = m.sensors.get_status(m.reactor.now)
        return st['runout_tool'], st['runout_job']
    def runs_out(tool):
        m.changer.tool = tool
        m.objects['idle_timeout'].state = "Printing"
        m.sensors.sensors[tool].state = "no_filament"
        m.changer.note_print_tool()
        m.sensors._handle_runout(tool, m.look()[0])
        m.sensors.sensors[tool].state = "has_filament"
    m.gcode.run_script_from_command = lambda script: None
    check(status() == (None, None), "at the start: %s" % (status(),))
    m.stats.start()
    m.poll()
    runs_out(0)
    check(status() == (0, 1), "tool 0 ran out: %s" % (status(),))
    for state in ("paused", "printing"):
        m.stats.state = state
        m.poll()
        check(status() == (0, 1), "%s: %s" % (state, status()))
    runs_out(3)
    check(status() == (3, 1), "tool 3 ran out: %s" % (status(),))
    m.stats.state = "complete"
    m.poll()
    check(status() == (None, None), "after the print: %s" % (status(),))
    # Back to back, and in the second one before anybody looked
    m.stats.start()
    m.poll()
    runs_out(1)
    m.stats.state = "complete"
    m.stats.start()
    m.poll()
    check(status() == (None, None), "the next print: %s" % (status(),))
    m.stats.state = "complete"
    m.stats.start()
    runs_out(2)
    check(status() == (2, m.look()[0]), "a runout before a look: %s"
          % (status(),))
    m.poll()
    check(status()[0] == 2, "... stays: %s" % (status(),))

# The filament sensors stop a print for a tool that it uses.  One that was
# left in the head, or that the printer picks by itself for the vent, may be
# empty.  (Every tool is, here.)
def runout_machine():
    m = Machine()
    m.changer.tool_mapping = m.changer.auto_retract = None
    m.changer.tool = 0
    def change_tool(tool, **params):
        m.changer.tool = tool
    m.changer._change_tool = change_tool
    m.reactor.register_callback = lambda func: None
    for sensor in m.sensors.sensors:
        sensor.state = "no_filament"
    # What a look of the sensors stops the print for
    def stops():
        m.sensors._check_runout()
        return sorted(m.sensors.handled)
    m.stops_for = stops
    m.pick = lambda tool: m.changer.cmd_T(Gcmd(), tool)
    return m

def test_tool_of_a_file():
    m = runout_machine()
    m.stats.start()
    check(m.stops_for() == [], "tool 0 was left in the head")
    # (the lever of the vent, before the first pick)
    m.changer._change_tool(3)
    check(m.stops_for() == [], "tool 3 opened the vent")
    m.pick(1)
    check(m.stops_for() == [1], "the first pick: %s" % (m.sensors.handled,))
    # In the middle of the print the lever is moved once more
    m.changer._change_tool(3)
    check(m.stops_for() == [1], "the vent in the print")
    m.changer._change_tool(1)
    m.sensors.handled.clear()
    check(m.stops_for() == [1], "the tool is back")
    # The next print begins with that tool in the head
    m.stats.state = "complete"
    check(m.stops_for() == [], "after the print")
    m.stats.start()
    check(m.stops_for() == [], "the next print: tool 1 is left from before")
    # ... which it picks (T1), as the slicer has it
    m.pick(1)
    check(m.stops_for() == [1], "T1 with tool 1 in the head")

# A runout has its turn between two commands, and that may be in the next
# print (#486): it is not one of that print, whose own is found all the same
def test_late_runout():
    def print_of(m, host):
        if host:
            m.host_print('start')
            m.objects['idle_timeout'].state = "Printing"
        else:
            m.stats.start()
    def over(m, host):
        if host:
            m.host_print('end')
        else:
            m.stats.state = "complete"
    for hosts in ((False, False), (True, True), (True, False),
                  (False, True)):
        # (looks at the sensors after the first print, and in the next one)
        for between, since in ((0, 0), (2, 0), (0, 1), (2, 2)):
            for uses in (False, True):
                m = runout_machine()
                waits = []
                m.reactor.register_callback = waits.append
                m.changer.busy = False
                def its_turn():
                    del m.gcode.ran[:], m.gcode.said[:]
                    due, waits[:] = waits[:], []
                    for callback in due:
                        callback(m.reactor.now)
                    return [l for l in m.gcode.ran if "M600" in l]
                m.gcode.start = lambda: None
                m.gcode.get_mutex = Mutex
                m.sensors.runout_gcode = M600
                what = "prints of hosts %s, looks %s, tool used %s" % (
                    hosts, (between, since), uses)
                print_of(m, hosts[0])
                m.pick(1)
                check(m.stops_for() == [1] and len(waits) == 1,
                      "%s: the first print: %s" % (what, waits))
                over(m, hosts[0])
                for i in range(between):
                    m.stops_for()
                print_of(m, hosts[1])
                number = m.look()[0]
                if uses:
                    m.pick(1)
                for i in range(since):
                    m.stops_for()
                own = uses and since
                check(len(waits) == 1 + bool(own), "%s: %d wait"
                      % (what, len(waits)))
                ran = its_turn()
                st = m.sensors.get_status(m.reactor.now)
                check(len(ran) == bool(own)
                      and st['runout_job'] == (number if own else None)
                      and st['runout_tool'] == (1 if own else None)
                      and bool(m.gcode.said) == bool(own),
                      "%s: the runout of the first print ran %s, %s, said %s"
                      % (what, ran, st, m.gcode.said))
                if own:
                    continue
                # The print picks the tool that is empty: a runout of its own
                m.pick(1)
                check(m.stops_for() == [1] and len(its_turn()) == 1
                      and m.sensors.runout_job == number,
                      "%s: its own runout, %s" % (what, m.sensors.runout_job))
    # In the same print, with its tool, also after a pause
    m = runout_machine()
    waits = []
    m.reactor.register_callback = waits.append
    m.gcode.start, m.gcode.get_mutex = lambda: None, Mutex
    m.sensors.runout_gcode = M600
    m.stats.start()
    m.pick(1)
    m.stops_for()
    m.stats.state = "paused"
    m.stats.state = "printing"
    waits[0](m.reactor.now)
    check(m.gcode.ran == ["M600\nM400"], "in its print: %s" % (m.gcode.ran,))
    # The print has picked another tool, and the vent took the empty one
    m = runout_machine()
    m.gcode.start, m.gcode.get_mutex = lambda: None, Mutex
    m.reactor.register_callback = waits.append
    m.sensors.runout_gcode = M600
    m.stats.start()
    m.pick(1)
    m.stops_for()
    m.pick(2)
    m.changer._change_tool(1)
    waits[-1](m.reactor.now)
    check(not m.gcode.ran and not m.sensors.handled, "a tool that the print"
          " no longer has: %s" % (m.gcode.ran,))

# The script of a runout takes its time and fails: the print is paused, if it
# is still there.  (A pause without a print would be held.
# sdcard_thread_test.py has the print that ends as it stops)
def test_failed_script():
    def start(m, host):
        if host:
            m.host_print('start')
            m.objects['idle_timeout'].state = "Printing"
        else:
            m.stats.start()
    def end(m, host):
        if host:
            m.host_print('end')
        else:
            m.stats.state = "complete"
    def paused(m, host):
        m.objects['pause_resume'].is_paused = True
        m.stats.state = "standby" if host else "paused"
    for host in (False, True):
        for what, happens, pauses in (
                ("still runs", lambda m, host: None, True),
                ("is paused by then", paused, True),
                ("is over by then", end, False)):
            m = runout_machine()
            m.gcode.get_mutex = Mutex
            held, m.sensors.runout_gcode = [], M600
            m.sensors.runout_pause = True
            m.objects['pause_resume'].send_pause_command = (
                lambda: held.append(True) or True)
            def fails():
                if m.gcode.ran[-1].startswith("M600"):
                    happens(m, host)
                    raise Refused("M600")
            m.gcode.start = fails
            start(m, host)
            m.pick(1)
            m.sensors._runout(1, m.look()[0])
            check(m.gcode.ran == ["M600\nM400"] + ["PAUSE\nM400"] * pauses
                  and len(held) == pauses
                  and ("so the print is paused" in m.gcode.said[-1])
                  == pauses, "the script fails and the print (of a host: %s)"
                  " %s: ran %s, said %s" % (host, what, m.gcode.ran,
                                            m.gcode.said))

class Mutex:
    def __enter__(self):
        pass
    def __exit__(self, *args):
        pass

class M600:
    create_template_context = dict
    @staticmethod
    def render(context):
        return "M600"

# A print without a T<n> uses what is in the head once it feeds
def test_print_without_a_pick():
    m = runout_machine()
    m.stats.start()
    check(m.stops_for() == [], "nothing was fed")
    # (a retraction, and what the lock of the nozzle or a ram moves)
    m.changer.note_e_move(-1.)
    m.changer.note_e_move(1.2, own=True)
    m.changer.count_fed(5.)
    check(m.stops_for() == [], "still nothing by g-code")
    m.changer.note_e_move(.02)
    check(m.stops_for() == [0], "tool 0 prints: %s" % (m.sensors.handled,))

# A print of a host is known some seconds late: its T<n> came before that
def test_tool_of_a_host():
    for announced in (False, True):
        m = runout_machine()
        if announced:
            m.host_print('start')
        m.objects['idle_timeout'].state = "Printing"
        m.pick(2)
        m.host_streams()
        m.poll()
        check(m.look()[1:] == ("host", "printing"), "the host prints")
        check(m.stops_for() == ([2] if announced else []),
              "T2, announced %s: %s" % (announced, m.sensors.handled))
        m.changer.note_e_move(.02)
        check(m.stops_for() == [2], "tool 2 prints, announced %s"
              % (announced,))

# The print that starts later, with its file (#439): the mapping that was
# kept for it is active once it begins, and only then
def test_later_file():
    other = (True, [0, -1, 2, 1], [[0, 2]])
    def waits(mapped_since):
        m = Machine()
        m.map()
        m.tool_mapping(KEEP=1, ID=5)
        m.unmapped("while it waits")
        if mapped_since:
            m.m863(M="", P=1, L=3)
            m.m863(E=1)
            m.m864(J="", A=0, B=2)
            check(m.state() == other, "mapped since: %s" % (m.state(),))
        return m
    def gone():
        raise Refused("Unable to open file")
    for mapped_since in (False, True):
        m = waits(mapped_since)
        m.gcode.start = m.stats.start
        m.tool_mapping(RESTORE=1, FILENAME="a file.gcode")
        # (the very file, #483: sd_error_cancel_test)
        check(m.gcode.ran == ['_SDCARD_CHECK_START FILENAME="a file.gcode"\n'
                              'SDCARD_PRINT_FILE FILENAME="a file.gcode"'
                              ' DUE=1'],
              "ran %s" % (m.gcode.ran,))
        m.mapped("in the print that waited")
        # (and that version of it)
        del m.gcode.ran[:]
        m.stats.state = "complete"
        m.poll()
        m = waits(mapped_since)
        m.gcode.start = m.stats.start
        m.tool_mapping(RESTORE=1, FILENAME="a.gcode", SIZE="12",
                       MODIFIED="1700000000.1234567", SEEN="1700000001")
        check(m.gcode.ran == ['_SDCARD_CHECK_START FILENAME="a.gcode"\n'
                              'SDCARD_PRINT_FILE FILENAME="a.gcode" SIZE=12'
                              ' MODIFIED=1700000000.1234567'
                              ' SEEN=1700000001.0 DUE=1'],
              "a version of it: ran %s" % (m.gcode.ran,))
        m.mapped("in the print that waited, of a version")
        m.poll()
        m.mapped("in the print that waited, seen")
        m.stats.state = "complete"
        m.poll()
        m.unmapped("after it")
        # The file is gone: the next print is as it was mapped, or not
        m = waits(mapped_since)
        m.gcode.start = gone
        try:
            m.tool_mapping(RESTORE=1, FILENAME="later.gcode")
        except Refused as e:
            check("Unable to open" in str(e), "it says %s" % (e,))
        else:
            check(False, "a file that is gone was started")
        st = m.mapping.get_status(m.reactor.now)
        check(not st['kept'] and st['kept_id'] is None, "still kept: %s"
              % (st,))
        for what in ("no print", "the next print"):
            if mapped_since:
                check(m.state() == other and m.mapping.map_tool(3) == 1,
                      "%s, mapped since: %s" % (what, m.state()))
            else:
                m.unmapped(what)
            m.stats.start()
            m.poll()
        # A macro of that name that fails once the print has begun
        m = waits(mapped_since)
        def late():
            m.stats.start()
            raise Refused("something else")
        m.gcode.start = late
        try:
            m.tool_mapping(RESTORE=1, FILENAME="later.gcode")
        except Refused:
            pass
        m.mapped("in a print that began all the same")

def main():
    # (each script that fails is logged)
    logging.disable(logging.CRITICAL)
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
