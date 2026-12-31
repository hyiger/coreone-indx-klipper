#!/usr/bin/env python3
# The print job of the INDX tool changer (klippy/extras/indx_toolchanger.py:
# PrintJob): one record of the print that runs or is paused, of a file
# (print_stats) or of a host that streams it to the pseudo-terminal, with
# a number for each print and one event for each change.  The edge cases
# of its life, each with the exact events that it sends:
#
# - a host that says when its print starts and ends (HOST_PRINT), and one
#   that is seen by its moves; polls and a jog are no print
# - a whole print of a host between two checks, and the end of one and
#   the start of the next between two checks
# - two prints of files back to back, and one that began and ended
#   between two looks
# - a host that hands its print to the virtual SD card (OctoPrint's Print
#   from SD)
# - a pause of the host, a PAUSE of klippy in a host's print, the idle
#   timeout in a host's pause, and the resume; a pause of a file; and how
#   many of them there were
# - a cancel, the motors turned off, and a restart of klippy in a print
# - a HOST_PRINT that is refused, which changes nothing
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TEST_DIR, "..", "..", "..", "klippy"))
from extras import indx_toolchanger, print_stats

JOB = indx_toolchanger.JOB_EVENT

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Reactor:
    now = 1000.
    def monotonic(self):
        return self.now

# The pseudo-terminal: the moves that a host sent to it, and that ran
class GcodeIO:
    moves_read = moves_run = 0
    is_dispatching = False

class IdleTimeout:
    state = "Idle"
    def get_status(self, eventtime):
        return {'state': self.state}

class PrintStats:
    state = "standby"
    job_count = pause_count = 0
    def get_status(self, eventtime):
        return {'state': self.state, 'job_count': self.job_count,
                'pause_count': self.pause_count}
    # (as print_stats.note_start of a new print)
    def start(self):
        self.state = "printing"
        self.job_count += 1

class PauseResume:
    is_paused = False
    def get_status(self, eventtime):
        return {'is_paused': self.is_paused}
    def resume_for_host(self, number):
        return not self.is_paused

class Toolhead:
    homed_axes = "xyz"
    def get_status(self, eventtime):
        return {'homed_axes': self.homed_axes}

class Heater:
    def __init__(self, target):
        self.target = target
    def get_temp(self, eventtime):
        return self.target, self.target

class Heaters:
    def __init__(self, *heaters):
        self.heaters = dict(("heater%d" % (i,), h)
                            for i, h in enumerate(heaters))

class Gcmd:
    def __init__(self, **params):
        self.params = params
    def get(self, name, default=None):
        return self.params.get(name, default)
    def get_float(self, name, default=None, minval=None):
        value = float(self.params.get(name, default))
        if minval is not None and value < minval:
            raise self.error("%s below %s" % (name, minval))
        return value
    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params.get(name, default))
    def respond_info(self, msg):
        pass
    def error(self, msg):
        return Exception(msg)

class Machine:
    def __init__(self):
        self.reactor = Reactor()
        self.nozzle = Heater(215.)
        self.objects = {
            'gcode_io': GcodeIO(), 'idle_timeout': IdleTimeout(),
            'print_stats': PrintStats(), 'pause_resume': PauseResume(),
            'toolhead': Toolhead(), 'heaters': Heaters(self.nozzle)}
        self.events = []
        # What a section that is sent the event reads then (None: nothing)
        self.on_event = None
        self.ran = []
        self.changer = self.start_klippy()
    # The tool changer of a klippy that starts
    def start_klippy(self):
        c = indx_toolchanger.IndxToolchanger.__new__(
            indx_toolchanger.IndxToolchanger)
        c.printer, c.reactor = self, self.reactor
        # (klippy has not connected: nobody knows where the head is)
        c.toolhead = None
        c.tool, c.tool_count = 0, 4
        c.verified = True
        c.unknown_nozzle = c.head_open = c.busy = False
        c.notice = c.calibrating = None
        c.finish_lock = 0.
        c.counts, c.last_change = {}, {}
        c.targets, c.docks = [0.] * 4, [None] * 4
        c.offsets = [(0., 0., 0.)] * 4
        c.extruded, c.extruded_id = [0.] * 4, "0000abcd"
        c.lost_count = 0
        c.heater = self.nozzle
        machine = self
        class Gcode:
            def run_script_from_command(gcode, script):
                machine.ran.append(script)
        c.gcode = Gcode()
        c._init_stream()
        return c
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def send_event(self, event, *params):
        if event != JOB:
            return
        self.events.append(params)
        if self.on_event is not None:
            self.on_event()
    # The events since this was last asked
    def took(self):
        events, self.events = self.events, []
        return events
    # The check of the tool changer, every five seconds
    def poll(self):
        self.reactor.now += indx_toolchanger.LOST_TOOL_CHECK_TIME
        self.changer._check_stream()
    # A host streams moves, and the printer is busy with them
    def host_streams(self, moves=50):
        self.objects['gcode_io'].moves_read += moves
        self.objects['gcode_io'].moves_run += moves
        self.objects['idle_timeout'].state = "Printing"
    # ... the printer is no longer busy ([idle_timeout] tells it)
    def stops(self):
        idle_timeout = self.objects['idle_timeout']
        if idle_timeout.state == "Printing":
            idle_timeout.state = "Ready"
            self.changer._handle_not_busy(0.)
    def host_print(self, state, **params):
        self.changer.cmd_HOST_PRINT(Gcmd(STATE=state, **params))
    def status(self):
        return self.changer.get_status(self.reactor.now)
    def look(self):
        return self.changer.current_job(fresh=False)

def expect(m, events, what):
    got = m.took()
    check(got == events, "%s: %s, not %s" % (what, got, events))

# HOST_PRINT: the print is a job from its start on, until its end
def test_host_markers():
    m = Machine()
    check(m.look() == (0, None, "none") and m.status()['job'] == 0,
          "before any print: %s" % (m.look(),))
    m.host_print('start')
    expect(m, [(1, "host", "printing", "none")], "start")
    st = m.status()
    check((st['job'], st['job_source'], st['job_state']) == (1, "host",
                                                             "printing")
          and st['host_print'] and st['print_active']
          and st['host_prints'] == 1, "the status: %s" % (st,))
    # (looks and checks that find the same send nothing)
    m.host_streams()
    for i in range(3):
        m.poll()
        m.status()
    expect(m, [], "the same print")
    m.host_print('end')
    expect(m, [(1, "host", "none", "printing")], "end")
    st = m.status()
    check((st['job'], st['job_source'], st['job_state']) == (1, None, "none")
          and not st['host_print'] and not st['print_active'],
          "the status after it: %s" % (st,))
    # (the moves of its end are no run of the next one)
    m.stops()
    m.poll()
    expect(m, [], "after the end")

# A host seen by its moves: a run of them while the printer is busy, up
# to date at a status read; polls and a jog are none.  Its end: the
# motors off after it homed.
def test_inferred():
    m = Machine()
    gcode_io = m.objects['gcode_io']
    # A jog, and a few typed lines
    m.host_streams(2)
    m.poll()
    m.stops()
    m.poll()
    expect(m, [], "a jog")
    m.host_streams(indx_toolchanger.HOST_PRINT_MOVES)
    st = m.status()
    expect(m, [(1, "host", "printing", "none")], "seen at a status read")
    check(st['job'] == 1 and st['job_state'] == "printing",
          "the status: %s" % (st,))
    # ... and the check that follows finds it as it is
    m.poll()
    expect(m, [], "the next check")
    # (a heater wait: nothing is sent, the nozzle is on)
    m.stops()
    for i in range(4):
        m.poll()
    expect(m, [], "a wait in the print")
    m.host_streams()
    m.poll()
    m.objects['toolhead'].homed_axes = ""
    m.stops()
    m.poll()
    expect(m, [(1, "host", "none", "printing")], "the motors off")
    check(gcode_io.moves_read > 0 and m.status()['host_prints'] == 1,
          "counted: %s" % (m.status(),))

# A print of a host that it sent all between two checks: begun when the
# printer is no longer busy, over at the next check (#278)
def test_host_between_checks():
    m = Machine()
    m.poll()
    m.host_streams()
    m.stops()
    expect(m, [(1, "host", "printing", "none")], "the run of moves")
    m.nozzle.target = 0.
    m.poll()
    expect(m, [(1, "host", "none", "printing")], "its end")
    # The end of one and the start of the next between two checks: two
    m.host_print('start')
    m.host_streams()
    m.host_print('end')
    m.host_print('start')
    m.poll()
    expect(m, [(2, "host", "printing", "none"),
               (2, "host", "none", "printing"),
               (3, "host", "printing", "none")],
           "end, then start")
    # ... also a start with no end before it
    m.host_print('start')
    expect(m, [(3, "host", "none", "printing"),
               (4, "host", "printing", "none")], "a start in a print")

# Prints of files: back to back between two looks, and one that began and
# ended between two looks, are each a job
def test_files():
    m = Machine()
    stats = m.objects['print_stats']
    stats.start()
    m.look()
    expect(m, [(1, "file", "printing", "none")], "the first file")
    # (complete, and the next one at once)
    stats.start()
    m.look()
    expect(m, [(1, "file", "none", "printing"),
               (2, "file", "printing", "none")], "back to back")
    # One more back to back, and it is over before the next look
    stats.start()
    stats.state = "complete"
    m.look()
    expect(m, [(2, "file", "none", "printing"),
               (3, "file", "printing", "none"),
               (3, "file", "none", "printing")],
           "a whole file between looks")
    m.look()
    expect(m, [], "nothing new")
    # A pause and its resume
    stats.start()
    m.look()
    stats.state = "paused"
    m.look()
    stats.state = "printing"
    m.look()
    expect(m, [(4, "file", "printing", "none"),
               (4, "file", "paused", "printing"),
               (4, "file", "printing", "paused")], "a pause of a file")
    # A cancel, also in a pause
    stats.state = "cancelled"
    m.poll()
    stats.start()
    stats.state = "paused"
    m.status()
    stats.state = "cancelled"
    m.status()
    expect(m, [(4, "file", "none", "printing"),
               (5, "file", "paused", "none"),
               (5, "file", "none", "paused")], "cancels")

# A host hands its print to the SD card (OctoPrint's Print from SD: its
# start script, then M23 and M24): the file is the next job.  What is
# left of the host's print after the file, until the host says that it
# ended, is no other job (still a print for print_active, as before).
# The next print of the host is.
def test_handoff():
    m = Machine()
    stats = m.objects['print_stats']
    m.host_print('start')
    m.objects['gcode_io'].is_dispatching = True
    check(m.changer.host_job(handoff=True) is None, "the hand-off refused")
    m.objects['gcode_io'].is_dispatching = False
    stats.start()
    m.host_streams(0)
    m.poll()
    expect(m, [(1, "host", "printing", "none"),
               (1, "host", "none", "printing"),
               (2, "file", "printing", "none")],
           "the hand-off")
    st = m.status()
    check(st['job_source'] == "file" and st['host_print'],
          "the status in the hand-off: %s" % (st,))
    stats.state = "complete"
    m.host_streams(0)
    for i in range(3):
        m.poll()
    st = m.status()
    expect(m, [(2, "file", "none", "printing")], "the end of the file")
    check(st['job'] == 2 and st['job_state'] == "none"
          and st['print_active'] and not st['pause_without_print']
          and st['host_print'] and st['host_prints'] == 1,
          "the status after the file: %s" % (st,))
    check(m.changer.host_job() == "running", "an SD start after the file")
    m.host_print('pause')
    m.host_print('resume')
    m.objects['pause_resume'].is_paused = True
    m.status()
    m.objects['pause_resume'].is_paused = False
    m.host_print('end')
    expect(m, [], "the rest of the host's print")
    check(not m.status()['print_active'], "the host's print after its end")
    # The next print of the host, and a file it hands that one to
    m.host_print('start')
    stats.start()
    m.status()
    expect(m, [(3, "host", "printing", "none"),
               (3, "host", "none", "printing"),
               (4, "file", "printing", "none")], "the next print")
    # A file that began and ended between two looks, in a hand-off
    stats.state = "complete"
    m.host_print('end')
    m.host_print('start')
    stats.start()
    stats.state = "complete"
    m.status()
    expect(m, [(4, "file", "none", "printing"),
               (5, "host", "printing", "none"),
               (5, "host", "none", "printing"),
               (6, "file", "printing", "none"),
               (6, "file", "none", "printing")],
           "a whole file in a hand-off")
    m.host_print('end')
    expect(m, [], "its end")

# Pauses of a host's print: its own (HOST_PRINT), one of klippy (PAUSE,
# M600), and the idle timeout in its own, which ends nothing
def test_host_pauses():
    m = Machine()
    pause_resume = m.objects['pause_resume']
    m.host_print('start')
    m.host_streams()
    m.poll()
    m.host_print('pause')
    m.stops()
    for i in range(3):
        m.poll()
    expect(m, [(1, "host", "printing", "none"),
               (1, "host", "paused", "printing")], "the host's pause")
    st = m.status()
    check(st['job_state'] == "paused" and st['host_paused']
          and st['print_active'] and not st['pause_without_print'],
          "the status in the pause: %s" % (st,))
    # The idle timeout: the nozzle off, its target noted
    m.objects['idle_timeout'].state = "Printing"
    m.host_print('pause', TEMP="215")
    m.nozzle.target = 0.
    m.objects['idle_timeout'].state = "Idle"
    for i in range(3):
        m.poll()
    expect(m, [], "the idle timeout in the pause")
    m.host_print('resume')
    check(m.ran == ["M109 S215.0"], "the resume heated: %s" % (m.ran,))
    m.nozzle.target = 215.
    expect(m, [(1, "host", "printing", "paused")], "the resume")
    # PAUSE of klippy in the host's print, then its RESUME
    m.host_streams()
    pause_resume.is_paused = True
    m.stops()
    m.poll()
    st = m.status()
    check(st['job_state'] == "paused" and not st['host_paused']
          and not st['pause_without_print'],
          "the status in klippy's pause: %s" % (st,))
    pause_resume.is_paused = False
    m.status()
    expect(m, [(1, "host", "paused", "printing"),
               (1, "host", "printing", "paused")], "klippy's pause")
    # The same in a print that is only seen by its moves
    m.host_print('end')
    m.took()
    m.host_streams()
    m.poll()
    pause_resume.is_paused = True
    m.stops()
    m.nozzle.target = 0.
    for i in range(3):
        m.poll()
    pause_resume.is_paused = False
    m.objects['toolhead'].homed_axes = ""
    m.poll()
    expect(m, [(2, "host", "printing", "none"),
               (2, "host", "paused", "printing"),
               (2, "host", "none", "paused")], "a pause, then a cancel")

# How many pauses there were, of files and of hosts together: the number of
# the pause that a print is in.  A pause in a pause is none of its own
def test_pause_count():
    m = Machine()
    stats, pause_resume = m.objects['print_stats'], m.objects['pause_resume']
    # (that of the pause first: it looks for itself)
    count = lambda: (m.changer.current_pause(), m.status()['pause'])[::-1]
    check(count() == (0, None), "before any: %s" % (count(),))
    # (with no print it is none)
    pause_resume.is_paused = True
    check(count() == (0, None), "a pause without a print: %s" % (count(),))
    pause_resume.is_paused = False
    m.host_print('start')
    m.host_streams()
    check(count() == (0, None), "a host prints: %s" % (count(),))
    m.host_print('pause')
    check(count() == (1, 1), "the host's pause: %s" % (count(),))
    m.host_print('pause')
    pause_resume.is_paused = True
    check(count() == (1, 1), "klippy's in that: %s" % (count(),))
    m.host_print('resume')
    check(count() == (1, 1), "still klippy's: %s" % (count(),))
    m.changer.note_host_resumed()
    pause_resume.is_paused = False
    check(count() == (1, None), "it goes on: %s" % (count(),))
    pause_resume.is_paused = True
    check(count() == (2, 2), "klippy's: %s" % (count(),))
    # (nobody looks while it goes on: the host pauses it at once)
    m.changer.note_host_resumed()
    pause_resume.is_paused = False
    m.host_print('pause')
    check(count() == (3, 3), "the host's, at once: %s" % (count(),))
    # The next print has begun paused
    m.host_print('end')
    pause_resume.is_paused = False
    check(count() == (3, None), "over: %s" % (count(),))
    # (print_stats counts those of a file, also what nobody has looked at)
    stats.start()
    stats.pause_count = 3
    check(count() == (6, None), "a file: %s" % (count(),))
    stats.state, stats.pause_count = "paused", 4
    check(count() == (7, 7), "a file's pause: %s" % (count(),))
    pause_resume.is_paused = True
    check(count() == (7, 7), "PAUSE after M25: %s" % (count(),))

# ... and print_stats itself: each time that a file stops, however short it
# ran, and not again while it is stopped.  Not over with a reset
def test_file_pauses():
    stats = print_stats.PrintStats.__new__(print_stats.PrintStats)
    stats.reactor, stats.job_count = Reactor(), 0
    stats.gcode_move = type("GcodeMove", (), {
        'get_status': lambda self, eventtime=None: {
            'position': type("Pos", (), {'e': 0.})(), 'extrude_factor': 1.}
        })()
    stats.reset()
    seen = []
    for do in ("start pause pause start pause start complete reset start pause"
               " cancel reset start error pause").split():
        getattr(stats, do if do == "reset" else "note_" + do)(
            *(["x"] if do == "error" else []))
        seen.append(stats.get_status(0.)['pause_count'])
    check(seen == [0, 1, 1, 1, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3],
          "print_stats: %s" % (seen,))

# A pause of klippy with no print is no job (#262)
def test_bare_pause():
    m = Machine()
    m.objects['pause_resume'].is_paused = True
    st = m.status()
    check(st['job_state'] == "none" and st['print_active']
          and st['pause_without_print'] and st['pause_hint'],
          "a pause with no print: %s" % (st,))
    check(m.changer.print_or_pause()
          and not m.changer.print_or_pause(bare_pause=False),
          "print_or_pause in a pause with no print")
    expect(m, [], "a pause with no print")

# A host that announced its print, before its home: motors that are off
# do not end it.  They do once it has homed.
def test_motors_off():
    m = Machine()
    m.objects['toolhead'].homed_axes = ""
    m.host_print('start')
    for i in range(3):
        m.poll()
    expect(m, [(1, "host", "printing", "none")], "before the home")
    m.objects['toolhead'].homed_axes = "xyz"
    m.host_streams()
    m.poll()
    m.stops()
    m.poll()
    m.objects['toolhead'].homed_axes = ""
    m.poll()
    expect(m, [(1, "host", "none", "printing")], "the motors off")

# A tool change of its print that failed: the printer itself gives up the
# place of X and Y, on its way to where the print waits or where nobody
# knows where the head is.  Only a host that switches the motors off while
# the head has a place ends the print, and with it the change.
def test_motors_off_for_a_change():
    m = Machine()
    c = m.changer
    m.host_print('start')
    m.host_streams()
    m.poll()
    m.stops()
    m.took()
    c.change_due = {'job': 1, 'to_tool': 2, 'dock': 1, 'kind': "park",
                    'number': 4, 'motors_off': False}
    toolhead = m.objects['toolhead']
    for busy, motors_off in ((True, False), (False, True)):
        c.busy, c.change_due['motors_off'] = busy, motors_off
        toolhead.homed_axes = "z"
        m.poll()
        check(m.look() == (1, "host", "printing"), "busy %s, motors off %s: %s"
              % (busy, motors_off, m.look()))
        toolhead.homed_axes = "xyz"
    check(m.status()['change_due'] == {
        'tool': 2, 'dock': 1, 'kind': "park", 'number': 4,
        'motors_off': True}, str(m.status()['change_due']))
    c.busy = c.change_due['motors_off'] = False
    m.poll()
    expect(m, [], "a tool change that failed")
    toolhead.homed_axes = ""
    m.poll()
    expect(m, [(1, "host", "none", "printing")], "the motors off by the host")

# Each change is sent once: also when a section that is sent it looks
# again then
def test_once():
    m = Machine()
    stats = m.objects['print_stats']
    seen = []
    def reads():
        seen.append(m.status()['job_state'])
        m.changer.print_or_pause()
    m.on_event = reads
    m.host_print('start')
    stats.start()
    m.status()
    stats.state = "complete"
    m.status()
    m.host_print('end')
    expect(m, [(1, "host", "printing", "none"),
               (1, "host", "none", "printing"),
               (2, "file", "printing", "none"),
               (2, "file", "none", "printing")],
           "with sections that look")
    check(seen == ["printing", "none", "printing", "none"],
          "what they read: %s" % (seen,))
    # A look of such a section that sees a change itself (a host that
    # began to stream): it is sent once the change before it is
    def streams():
        m.on_event = None
        m.host_streams()
        m.status()
    stats.start()
    m.look()
    m.took()
    m.on_event = streams
    stats.state = "complete"
    m.look()
    expect(m, [(3, "file", "none", "printing"),
               (4, "host", "printing", "none")], "a change in a change")
    check(m.look() == (4, "host", "printing"), "the record: %s"
          % (m.look(),))

# A restart of klippy in a host's print: the job of the klippy that
# starts is new, and its numbers start over (as print_stats.job_count)
def test_restart():
    m = Machine()
    m.host_print('start')
    m.host_streams()
    m.poll()
    expect(m, [(1, "host", "printing", "none")], "before the restart")
    m.changer = m.start_klippy()
    m.objects['gcode_io'] = GcodeIO()
    check(m.look() == (0, None, "none"), "after the restart: %s"
          % (m.look(),))
    m.host_streams()
    m.poll()
    expect(m, [(1, "host", "printing", "none")], "the print goes on")

# A HOST_PRINT that is refused changes nothing (#305): no job begins, the
# one that there is stays as it is, and nothing is sent.  At idle, in a
# print that is only seen by its moves, and in the pause of a marked one.
def test_refused_host_print():
    def record(m):
        host = m.changer.from_host
        st = m.status()
        return ([st[k] for k in ('job', 'job_source', 'job_state',
                                 'host_prints', 'host_paused',
                                 'print_active')],
                None if host is None else dict(vars(host)),
                m.changer.stream_count, m.changer.stream_run)
    def idle(m):
        pass
    def streams(m):
        m.host_streams()
        m.poll()
        m.host_streams(3)
    def paused(m):
        m.host_print('start')
        m.host_streams()
        m.host_print('pause', TEMP="215")
    for begin in (idle, streams, paused):
        for state in indx_toolchanger.HOST_PRINT_STATES + ("stop",):
            for temp in ("nan", "inf", "-5", "hot"):
                m = Machine()
                begin(m)
                before = record(m)
                m.took()
                what = "HOST_PRINT STATE=%s TEMP=%s, %s" % (
                    state, temp, begin.__name__)
                try:
                    m.host_print(state, TEMP=temp)
                except Exception:
                    pass
                else:
                    raise SystemExit("FAIL %s is not refused" % (what,))
                expect(m, [], what)
                check(record(m) == before and not m.ran,
                      "%s: %s, not %s, ran %s" % (what, record(m), before,
                                                  m.ran))

# INDX_DOCK_CALIBRATE between the start of an unannounced print and the
# next check of the stream: refused at the first look (#299).  An idle
# host that polls, or a jog of it, keeps nobody from it.
def test_dock_calibrate_between_checks():
    class Started(Exception):
        pass
    def calibrate(m):
        def started():
            raise Started()
        m.changer._check_usable = started
        try:
            m.changer.cmd_INDX_DOCK_CALIBRATE(Gcmd(DOCK="2"))
        except Started:
            return True
        except Exception as e:
            check("print is running or paused" in str(e), str(e))
            return False
        raise SystemExit("FAIL the calibration did nothing")
    m = Machine()
    m.poll()
    m.host_streams(indx_toolchanger.HOST_PRINT_MOVES + 2)
    check(not calibrate(m), "a calibration in a print that just began")
    expect(m, [(1, "host", "printing", "none")], "the look of the command")
    m.poll()
    expect(m, [], "the check after it")
    m = Machine()
    for moves in (0, 2, 0):
        m.host_streams(moves)
        check(calibrate(m), "a calibration beside an idle host")
        m.stops()
        m.poll()
    expect(m, [], "an idle host")

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
