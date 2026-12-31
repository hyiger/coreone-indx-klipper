#!/usr/bin/env python3
# A print that starts later (coreone/macros/print_delay.cfg) and a print
# that a host streams to the pseudo-terminal of klippy (#222): the
# delayed print does not start while the host prints, also when that
# began after the last check of indx_toolchanger, and asks for a clear
# plate after it, also when it was over before the time came.  Commands
# that are sent to the API leave the delayed print alone.  Nor does it
# start while somebody may have a hand at the tools (#297), nor at a time
# that nobody asked for (#359).
#
# The macros are the real ones, run by the stand-in for klippy of
# calibration_buttons_test, and what they read of indx_toolchanger is
# what its real checks of the stream report.  So is the idle timeout
# (idle_timeout.cfg) in the pause of a host (#277).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys
import calibration_buttons_test as harness
from calibration_buttons_test import Status, check

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TEST_DIR, "..", "..", "..", "klippy"))
from extras import gc_tune, indx_toolchanger

CONFIG = os.path.join(harness.macros_test.MACRO_DIR, "print_delay.cfg")
IDLE_CONFIG = os.path.join(harness.macros_test.MACRO_DIR,
                           "idle_timeout.cfg")
PA = "gcode_macro PRINT_AFTER"
FILE = "later.gcode"
STARTED = 'SDCARD_PRINT_FILE FILENAME="%s" DUE=1' % (FILE,)
ASK = "action:prompt_begin Is the plate clear?"
BUSY = "wasn't started because a print is running"

class Reactor:
    now = 1000.
    def monotonic(self):
        return self.now

# The pseudo-terminal: what a host sent to it, and the moves of that
class GcodeIO:
    bytes_read = moves_read = 0
    is_processing_data = False

class IdleTimeout:
    state = "Idle"
    def get_status(self, eventtime):
        return {'state': self.state}

class PrintStats:
    state = "standby"
    job_count = 0
    def get_status(self, eventtime):
        return {'state': self.state, 'job_count': self.job_count}

class Toolhead:
    def __init__(self, homed_axes="xyz"):
        self.homed_axes = homed_axes
    def get_status(self, eventtime):
        return {'homed_axes': self.homed_axes}

# A macro of the configuration: its variables
class Macro:
    def __init__(self, variables):
        self.variables = variables
    def get_status(self, eventtime):
        return self.variables

class Machine:
    def __init__(self):
        self.reactor = Reactor()
        self.objects = {'gcode_io': GcodeIO(), 'idle_timeout': IdleTimeout(),
                        'print_stats': PrintStats(), 'toolhead': Toolhead()}
        # (what the idle timeout and HOST_PRINT heat and switch off)
        self.nozzle, self.bed = Heater(215.), Heater(60.)
        c = indx_toolchanger.IndxToolchanger.__new__(
            indx_toolchanger.IndxToolchanger)
        c.printer, c.reactor = self, self.reactor
        # (nobody says where the head is here)
        c.toolhead = None
        c.tool, c.tool_count = None, 4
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
        c._init_stream()
        self.changer = c
        self.events = []
        # The macros: what they read is that of the moment, as in klippy
        # each template reads the status when it is rendered
        machine = self
        class Printer(harness.Printer):
            def _command(self, line):
                machine.refresh()
                harness.Printer._command(self, line)
        # (with the calibration, which the delayed print waits for)
        self.printer = Printer(configs=(harness.CONFIG, CONFIG, IDLE_CONFIG),
                               on={'G28': self.moving, 'G1': self.moving,
                                   'M104': self._heat, 'M109': self._heat,
                                   'TURN_OFF_HEATERS': self._heaters_off,
                                   'M84': self._motors_off,
                                   'HOST_PRINT': self._host_print})
        self.printer.status['configfile']['settings']['idle_timeout'] = {
            'timeout': 600.}
        # (the g-code that the tool changer runs itself)
        class Gcode:
            def run_script_from_command(gcode, script):
                self.printer.run(script)
        c.gcode = Gcode()
        self.refresh()
    def lookup_object(self, name, default=None):
        if name.startswith("gcode_macro ") and name in self.printer.status:
            return Macro(self.printer.status[name])
        return self.objects.get(name, default)
    def send_event(self, event, *params):
        self.events.append((event,) + params)
    def refresh(self):
        stats = self.objects['print_stats']
        self.printer.status['print_stats'] = Status(
            state=stats.state, job_count=stats.job_count)
        self.printer.status['indx_toolchanger'] = Status(
            self.changer.get_status(self.reactor.now))
        self.printer.status['toolhead'] = Status(
            homed_axes=self.objects['toolhead'].homed_axes,
            extruder="extruder")
        self.printer.status['extruder'] = Status(target=self.nozzle.target)
        self.printer.status['indx_beeper'] = Status(enabled=True)
        self.printer.status['heater_bed'] = Status(target=self.bed.target)
    # The check of indx_toolchanger, every five seconds
    def poll(self):
        self.reactor.now += indx_toolchanger.LOST_TOOL_CHECK_TIME
        self.changer._lost_tool_event(self.reactor.now)
    # A host sends g-code, and the printer moves
    def host_streams(self, count=200):
        self.objects['gcode_io'].bytes_read += count
        self.objects['gcode_io'].moves_read += count // 4
        self.moving()
    # ... an idle one polls (M105, every few seconds)
    def host_polls(self):
        self.objects['gcode_io'].bytes_read += len("M105\n")
    def moving(self, printer=None):
        self.objects['idle_timeout'].state = "Printing"
    # (klippy's [idle_timeout] tells when it is no longer busy)
    def stops(self):
        idle_timeout = self.objects['idle_timeout']
        if idle_timeout.state == "Printing":
            idle_timeout.state = "Ready"
            self.changer._handle_not_busy(0.)
        idle_timeout.state = "Ready"
    # Nothing has happened for the time of [idle_timeout]: what its
    # g-code ran, but what only talks
    def idle(self):
        idle_timeout = self.objects['idle_timeout']
        idle_timeout.state = "Printing"
        out = [l for l in self.run("[IDLE_TIMEOUT]")
               if not l.startswith("RESPOND")]
        idle_timeout.state = "Idle"
        return out
    def _heat(self, printer):
        self.nozzle.target = float(
            re.search(r'S(\S+)', printer.ran[-1]).group(1))
    def _heaters_off(self, printer):
        self.nozzle.target = self.bed.target = 0.
    def _motors_off(self, printer):
        self.objects['toolhead'].homed_axes = ""
    def _host_print(self, printer):
        params = dict(w.split("=", 1) for w in printer.ran[-1].split()[1:])
        self.changer.cmd_HOST_PRINT(Gcmd(**params))
    def run(self, script):
        del self.printer.ran[:]
        self.printer.run(script)
        return list(self.printer.ran)
    def schedule(self):
        out = self.run("PRINT_AFTER FILE=%s MINUTES=10" % (FILE,))
        check(self.printer.status[PA].file == FILE
              and "UPDATE_DELAYED_GCODE ID=_PRINT_AFTER DURATION=600.0"
              in out, "not set: %s" % (out,))
    # Its time is over
    def fire(self):
        return self.run("_PRINT_AFTER_START ID=%d"
                        % (self.printer.status[PA].id,))
    def clear_button(self, out):
        found = re.findall(r'\|(_PRINT_AFTER_CLEAR ID=\d+ JOBS=\d+)\|',
                           "\n".join(out))
        check(len(found) == 1, "the button of the plate: %s" % (out,))
        return found[0]

def asked(out):
    question = any(ASK in line for line in out)
    check(("BEEPER NOW=1" in out) == question,
          "the question beeps, and nothing else does: %s" % (out,))
    return question and STARTED not in out

# The time comes after the host began to move the printer, before the
# next check: it is not started
def test_host_began_before_the_check():
    m = Machine()
    m.schedule()
    m.poll()
    m.host_streams()
    stream_count = m.changer.stream_count
    out = m.fire()
    check(STARTED not in out and any(BUSY in line for line in out)
          and not m.printer.status[PA].file,
          "started beside a host that began just now: %s" % (out,))
    # (what was looked at is still there for the next check)
    check(m.changer.stream_count == stream_count
          and m.changer._check_stream(), "the look at dispatch took what"
          " the check of the stream finds")

# ... nor after the check has seen it (as for #201)
def test_host_seen_by_the_check():
    m = Machine()
    m.schedule()
    m.host_streams()
    m.poll()
    out = m.fire()
    check(STARTED not in out and any(BUSY in line for line in out),
          "started beside a host that was seen: %s" % (out,))

# A print of a host that is over by then: it asks for a clear plate
def test_host_print_over():
    for seen_by in ("check", "status"):
        m = Machine()
        m.schedule()
        m.host_streams()
        if seen_by == "check":
            m.poll()
        else:
            # (a screen that looks at the printer, between two checks)
            m.changer.get_status(m.reactor.now)
        m.stops()
        m.poll()
        m.poll()
        check(not m.changer.get_status(m.reactor.now)['print_active'],
              "a host print that is over is active")
        out = m.fire()
        check(asked(out) and m.printer.status[PA].asking,
              "a host print seen by the %s, then the time: %s"
              % (seen_by, out))
        # ... and once somebody says that the plate is clear, it starts
        out = m.run(m.clear_button(out))
        check(STARTED in out, "not started on a clear plate: %s" % (out,))

# ... also when all of it came between two checks, and nobody looked at
# the status in the meantime: the printer that is no longer busy tells of
# it (#278).  With a heater on it may be a pause in the host: not started;
# with none it is over, and it asks for a clear plate.  A jog typed in the
# terminal of a host is still no print.
def test_host_print_between_checks():
    for heated in (True, False):
        m = Machine()
        m.schedule()
        if heated:
            m.objects['heaters'] = Heaters(Heater(215.))
        m.host_streams(200)
        m.stops()
        m.poll()
        m.poll()
        out = m.fire()
        check(m.changer.host_prints == 1 and STARTED not in out
              and (any(BUSY in line for line in out) if heated
                   else asked(out)),
              "a host print between two checks, heater %s: %d, %s"
              % ("on" if heated else "off", m.changer.host_prints, out))
    m = Machine()
    m.schedule()
    m.poll()
    m.objects['gcode_io'].moves_read += 1
    m.moving()
    m.stops()
    m.poll()
    out = m.fire()
    check(m.changer.host_prints == 0 and STARTED in out and not asked(out),
          "a jog of a host: %d, %s" % (m.changer.host_prints, out))

# An answer from before a print of a host: it asks again
def test_answer_before_a_host_print():
    m = Machine()
    m.schedule()
    stats = m.objects['print_stats']
    stats.job_count += 1
    out = m.fire()
    check(asked(out), "no question after a print of a file: %s" % (out,))
    button = m.clear_button(out)
    m.host_streams()
    m.poll()
    m.stops()
    m.poll()
    m.poll()
    out = m.run(button)
    check(asked(out) and m.printer.status[PA].asking
          and m.clear_button(out) != button,
          "an answer from before a host print started it: %s" % (out,))
    out = m.run(m.clear_button(out))
    check(STARTED in out, "not started on the new answer: %s" % (out,))

# Commands sent to the API move the printer but stream nothing: the
# delayed print starts as it would have
def test_api_commands():
    m = Machine()
    m.schedule()
    for script in ("G28", "G1 X10 Y10 F3000", "M105"):
        m.run(script)
        m.changer.get_status(m.reactor.now)
        m.poll()
    check(m.changer.get_status(m.reactor.now)['host_prints'] == 0,
          "API commands counted as a host print")
    m.stops()
    m.poll()
    m.poll()
    out = m.fire()
    check(STARTED in out and not asked(out)
          and not any(BUSY in line for line in out),
          "API commands kept the delayed print from starting: %s" % (out,))
    # ... also when they run as its time comes
    m = Machine()
    m.schedule()
    m.run("G28")
    out = m.fire()
    check(STARTED in out and not asked(out),
          "a move from the API at the time: %s" % (out,))

# A name that SDCARD_PRINT_FILE would refuse, or no time at all: refused
# at once, and the print that waits, or its question, still does (#337).
# So is a time with a part that is none, whatever the others are (#359)
def test_empty_name():
    def refused(m, line, what):
        before = dict(m.printer.status[PA])
        try:
            m.run(line)
        except Exception as e:
            check(what in str(e), "'%s': %s" % (line, e))
        else:
            check(False, "'%s' ran %s" % (line, m.printer.ran))
        check(dict(m.printer.status[PA]) == before
              and not any(line.startswith(("UPDATE_DELAYED_GCODE",
                                           "INDX_TOOL_MAPPING"))
                          or "prompt_end" in line for line in m.printer.ran),
              "'%s' changed %s to %s, ran %s"
              % (line, before, m.printer.status[PA], m.printer.ran))
    lines = [('PRINT_AFTER FILE=%s MINUTES=5' % (name,), "the name is empty")
             for name in ('""', '" "', '/', '"/ "')]
    for times, what in (
            ("MINUTES=nan", "MINUTES=nan isn't"),
            ("HOURS=1h MINUTES=1", "HOURS=1h isn't"),
            ("HOURS=1 MINUTES=5m", "MINUTES=5m isn't"),
            ("HOURS=1 SECONDS=1,5", "SECONDS=1,5 isn't"),
            ("MINUTES=5 SECONDS=x", "SECONDS=x isn't"),
            ("HOURS=inf MINUTES=1", "HOURS=inf isn't"),
            ("MINUTES=1 SECONDS=-inf", "SECONDS=-inf isn't"),
            ("HOURS=nan MINUTES=1", "HOURS=nan isn't"),
            ("HOURS=1 MINUTES=-30", "MINUTES=-30 isn't"),
            ("HOURS=1e999", "HOURS=1e999 isn't"),
            ('HOURS="" MINUTES=1', "HOURS= isn't"),
            ("", "more than 0"),
            ("HOURS=0 MINUTES=0", "more than 0"),
            ("HOURS=24 SECONDS=1", "at most 24 hours")):
        lines.append(("PRINT_AFTER FILE=b.gcode %s" % (times,), what))
    m = Machine()
    m.schedule()
    for line, what in lines:
        refused(m, line, what)
    out = m.fire()
    check(STARTED in out, "the one that waited: %s" % (out,))
    # ... also while it asks for a clear plate
    m = Machine()
    m.schedule()
    m.objects['print_stats'].job_count += 1
    button = m.clear_button(m.fire())
    for line, what in lines:
        refused(m, line, what)
    out = m.run(button)
    check(STARTED in out, "the one that asked: %s" % (out,))
    # A name with spaces is one, also in a folder
    for name in ("a b.gcode", "/sub dir/a b.gcode"):
        m = Machine()
        m.run('PRINT_AFTER FILE="%s" MINUTES=5' % (name,))
        out = m.fire()
        check('SDCARD_PRINT_FILE FILENAME="%s" DUE=1' % (name,) in out,
              "'%s': %s" % (name, out))

# The times that are taken: fractions too, and what is not given is 0
def test_times():
    for times, secs in (("HOURS=1.5", 5400.), ("MINUTES=.5", 30.),
                        ("HOURS=0 MINUTES=1 SECONDS=30.5", 90.5),
                        ("HOURS=24", 86400.), ("SECONDS=1", 1.),
                        ("HOURS=0.5 MINUTES=0.5 SECONDS=0", 1830.)):
        m = Machine()
        out = m.run("PRINT_AFTER FILE=%s %s" % (FILE, times))
        check("UPDATE_DELAYED_GCODE ID=_PRINT_AFTER DURATION=%s" % (secs,)
              in out and m.printer.status[PA].file == FILE,
              "%s: %s" % (times, out))
        check(STARTED in m.fire(), "%s: not started" % (times,))

# One print waits at a time.  A screen that looked, and says so with
# AFTER, replaces none that somebody else has set since (Dockside #251)
def test_one_waits():
    def refused(m, line, words):
        before = dict(m.printer.status[PA])
        try:
            m.run(line)
        except harness.Refused as e:
            check(words in str(e), "%s: said '%s'" % (line, e))
        else:
            check(False, "%s was taken" % (line,))
        # (the macro has said it before it did anything)
        check(before == dict(m.printer.status[PA]) and not m.printer.ran,
              "%s changed something: %s" % (line, m.printer.ran))
    m = Machine()
    after = "PRINT_AFTER FILE=other.gcode MINUTES=5 AFTER=%s"
    m.run(after % (m.printer.status[PA].id,))
    first = m.printer.status[PA].id
    check(m.printer.status[PA].file == "other.gcode" and first > 0,
          "with the number that was seen: %s" % (m.printer.status[PA],))
    # While it waits: with its number, and with the one before
    for seen in (first, 0):
        refused(m, after % (seen,),
                "the print of other.gcode is already waiting")
    # Dropped: the number is the last one's still, an older one is not
    m.run("PRINT_AFTER CANCEL=1 ID=%d" % (first,))
    refused(m, after % (0,), "another print has been scheduled")
    m.run(after % (first,))
    second = m.printer.status[PA].id
    check(second == first + 1, "its number: %s" % (second,))
    # It began and is over: a screen that saw nothing wait before it
    m.fire()
    refused(m, after % (first,), "another print has been scheduled")
    m.run(after % (second,))
    # Without AFTER, as it is typed: it takes the place, and says so
    out = m.run("PRINT_AFTER FILE=%s MINUTES=10" % (FILE,))
    check(m.printer.status[PA].file == FILE
          and "print of other.gcode was canceled" in "\n".join(out),
          "a print in the place of another one: %s" % (out,))
    out = Machine().run("PRINT_AFTER FILE=%s MINUTES=10" % (FILE,))
    check("was canceled" not in "\n".join(out), "nothing waited: %s" % (out,))

# The number of a new one can't be saved (a full disk): it is refused, and the
# one that waits still does, whose plate may be asked about by now (#478)
def test_number_not_saved():
    def full(printer):
        raise harness.Refused("Unable to save variable")
    for question in (False, True):
        m = Machine()
        m.schedule()
        if question:
            m.objects['print_stats'].job_count += 1
            check(asked(m.fire()), "the plate is not asked about")
        before = dict(m.printer.status[PA])
        m.printer.on['SAVE_VARIABLE'] = full
        try:
            m.run("PRINT_AFTER FILE=other.gcode MINUTES=5")
        except harness.Refused:
            pass
        else:
            check(False, "a print was set without a number")
        said = [line for line in m.printer.ran if line.startswith("RESPOND")]
        check(dict(m.printer.status[PA]) == before and not said,
              "the print that waited: %s, said %s"
              % (m.printer.status[PA], said))

# The tools that were mapped for it: put away, put back when it starts,
# and gone with a print that does not come
def test_mapping():
    def machine():
        m = Machine()
        m.map = m.printer.status['indx_tool_mapping'] = Status(
            enabled=True, joins=[], kept=False, kept_id=None)
        def put(printer):
            word, number = printer.ran[-1].split()[1:3]
            kept = word == "KEEP=1"
            m.map.update(kept=kept, enabled=word == "RESTORE=1",
                         kept_id=int(number[3:]) if kept else None)
        m.printer.on['INDX_TOOL_MAPPING'] = put
        return m
    sent = lambda out: [line.split()[1] for line in out
                        if line.startswith("INDX_TOOL_MAPPING")]
    told = "now belong to that print"
    m = machine()
    out = m.run("PRINT_AFTER FILE=%s MINUTES=10" % (FILE,))
    check(sent(out) == ["KEEP=1"] and told in "\n".join(out)
          and "INDX_TOOL_MAPPING KEEP=1 ID=%d" % (m.printer.status[PA].id,)
          in out, "set: %s" % (out,))
    out = m.fire()
    # (one command does both: a file that can not be started takes the
    # mapping along, print_bound_test.  With the number of the print: what
    # is kept for something else is not its own, sd_error_cancel_test)
    both = 'INDX_TOOL_MAPPING RESTORE=1 ID=1 FILENAME="%s"' % (FILE,)
    check(sent(out) == ["RESTORE=1"] and both in out and STARTED not in out,
          "started: %s" % (out,))
    # (nothing is mapped: nothing is said about it)
    m = machine()
    m.map.update(enabled=False)
    out = m.run("PRINT_AFTER FILE=%s MINUTES=10" % (FILE,))
    check(sent(out) == ["KEEP=1"] and told not in "\n".join(out),
          "set without a mapping: %s" % (out,))
    # Cancelled, or its time comes in another print or at a question
    def cancelled(m):
        return m.run("PRINT_AFTER CANCEL=1")
    def in_a_print(m):
        m.objects['print_stats'].state = "printing"
        m.objects['print_stats'].job_count += 1
        return m.fire()
    def at_a_question(m):
        m.changer.calibrating = 2
        return m.fire()
    for drop in (cancelled, in_a_print, at_a_question):
        m = machine()
        m.run("PRINT_AFTER FILE=%s MINUTES=10" % (FILE,))
        out = drop(m)
        check(sent(out) == ["DROP=1"] and STARTED not in out
              and "INDX_TOOL_MAPPING DROP=1 ID=1" in out
              and not m.map.kept, "%s: %s" % (drop.__name__, out))
    # The question about the plate keeps them
    m = machine()
    m.run("PRINT_AFTER FILE=%s MINUTES=10" % (FILE,))
    m.objects['print_stats'].job_count += 1
    out = m.fire()
    check(asked(out) and not sent(out) and m.map.kept, "asks: %s" % (out,))
    out = m.run(m.clear_button(out))
    check(sent(out) == ["RESTORE=1"] and both in out and STARTED not in out,
          "clear: %s" % (out,))

# A print of a host counts once, however often it is looked at
def test_counted_once():
    m = Machine()
    m.host_streams()
    for i in range(4):
        m.changer.get_status(m.reactor.now)
        m.host_streams()
        m.poll()
    m.stops()
    m.poll()
    m.poll()
    check(m.changer.get_status(m.reactor.now)['host_prints'] == 1,
          "one host print: %d" % (m.changer.host_prints,))
    m.host_streams()
    m.poll()
    check(m.changer.host_prints == 2, "the next host print: %d"
          % (m.changer.host_prints,))
    # A check that sees nothing new while the printer is still busy (a
    # long move, a host that is slow for a moment): the same print
    # (the review of #247)
    m.poll()
    m.host_streams()
    m.poll()
    check(m.changer.host_prints == 2, "a gap in the stream: %d"
          % (m.changer.host_prints,))

# An idle host that polls (M105) is no print, also when a poll waits for
# the mutex behind a command of the API (#257): a G28 of the console runs
# as the time comes, and the delayed print starts without a question
def test_polls_no_print():
    m = Machine()
    m.schedule()
    for i in range(3):
        m.host_polls()
        m.poll()
    io = m.objects['gcode_io']
    m.run("G28")
    m.host_polls()
    io.is_processing_data = True
    st = m.changer.get_status(m.reactor.now)
    check(not st['print_active'] and st['host_prints'] == 0,
          "polls and a G28 of the API: %s" % (st,))
    m.poll()
    io.is_processing_data = False
    m.stops()
    for i in range(3):
        m.host_polls()
        m.poll()
    check(m.changer.host_prints == 0, "polls counted as a print")
    out = m.fire()
    check(STARTED in out and not asked(out),
          "a host that polls kept the delayed print: %s" % (out,))

# GC_RECLAIM stops klippy for a moment, which a print does not stand
# (gc_tune.py): refused while a host prints, whether it announced its
# print or was noticed, and in its pause, but with FORCE=1 (#329)
def test_reclaim_in_a_host_print():
    class ReclaimGcmd(Gcmd):
        def get_int(self, name, default=None):
            return int(self.params.get(name, default))
        def respond_info(self, msg):
            pass
    def machine():
        res = Machine()
        res.objects['indx_toolchanger'] = res.changer
        return res
    tune = gc_tune.GCTune.__new__(gc_tune.GCTune)
    m = tune.printer = machine()
    tune._rf_n = tune._rf_frozen_added = 0
    ran = []
    tune._reclaim = lambda: ran.append(1) or (0, 0, 0., 0)
    def refused(**params):
        del ran[:]
        try:
            tune.cmd_GC_RECLAIM(ReclaimGcmd(**params))
        except Exception as e:
            check(not ran and "print is running or paused" in str(e),
                  "GC_RECLAIM: %s, ran %s" % (e, ran))
            return True
        check(ran, "GC_RECLAIM did nothing")
        return False
    check(not refused(), "GC_RECLAIM at idle")
    # A host that nobody announced, before and after the check sees it
    m.host_streams()
    check(refused() and not refused(FORCE=1), "a stream that began just now")
    m.poll()
    check(refused(), "a stream that was seen")
    m = tune.printer = machine()
    m.changer.cmd_HOST_PRINT(Gcmd(STATE="start"))
    check(refused(), "a print that its host announced")
    m.changer.cmd_HOST_PRINT(Gcmd(STATE="pause"))
    m.stops()
    m.poll()
    check(refused() and not refused(FORCE=1), "the pause of a host")
    m.changer.cmd_HOST_PRINT(Gcmd(STATE="end"))
    check(not refused(), "after the print of a host")

# A command typed in the terminal of such a host (review of #257): its
# own line, while it runs and after it has moved the head, is no print
def test_typed_command():
    for line, moves in (("_LOAD_FILAMENT_DONE", 0), ("G1 X10 F6000", 1),
                        ("G28", 0)):
        m = Machine()
        io = m.objects['gcode_io']
        m.stops()
        m.poll()
        io.bytes_read += len(line) + 1
        io.moves_read += moves
        io.is_processing_data = True
        m.moving()
        st = m.changer.get_status(m.reactor.now)
        check(not st['print_active'] and st['host_prints'] == 0
              and not m.changer.print_or_pause(),
              "%s typed in the terminal of a host: %s" % (line, st))
        m.poll()
        check(not m.changer.get_status(m.reactor.now)['print_active']
              and m.changer.host_prints == 0,
              "%s at the next check" % (line,))

# A host that says what its print does (HOST_PRINT, #257): the print is
# known from its first line on, a pause in the host alone keeps it, and
# it is counted once; it is over when the host says so
def test_host_says():
    m = Machine()
    m.schedule()
    c = m.changer
    m.run("G28")
    c.cmd_HOST_PRINT(Gcmd(STATE="start"))
    check(c.get_status(m.reactor.now)['print_active']
          and c.host_prints == 1 and c.from_host.marked
          and m.events[-1] == ("indx_toolchanger:host_print", "start",
                               True), "start: %s" % (m.events,))
    m.host_streams()
    m.poll()
    c.cmd_HOST_PRINT(Gcmd(STATE="pause"))
    m.stops()
    for i in range(20):
        m.poll()
    check(c.print_or_pause() and not c.is_printing()
          and c.get_status(m.reactor.now)['print_active'],
          "a pause that the host says")
    out = m.fire()
    check(STARTED not in out and any(BUSY in line for line in out),
          "started in the pause of a host: %s" % (out,))
    # Nothing happens for the idle timeout (#277): only the nozzle goes
    # off, and what it was heated to is noted.  The bed stays on, the
    # motors too, and so it is the same print, still paused; also after a
    # second timeout, which keeps what was noted.
    check(c.get_status(m.reactor.now)['host_paused'],
          "the pause is not in the status")
    toolhead = m.objects['toolhead']
    for count in (1, 2):
        out = m.idle()
        check(out == (["HOST_PRINT STATE=pause TEMP=215.0"]
                      if count == 1 else []) + ["M104 S0"]
              and m.nozzle.target == 0. and m.bed.target == 60.
              and toolhead.homed_axes == "xyz",
              "the idle timeout %d in the pause of a host: %s" % (count, out))
        for i in range(3):
            m.poll()
        st = c.get_status(m.reactor.now)
        check(st['print_active'] and st['host_paused'] and st['host_print']
              and c.host_prints == 1 and c.from_host.pause_temp == 215.
              and st['host_pause_temp'] == 215.,
              "after the idle timeout %d: %s" % (count, st))
    check(STARTED not in m.fire(), "started after the idle timeout")
    # Its resume heats the nozzle again, and waits, before the host goes on
    out = m.run("HOST_PRINT STATE=resume")
    check(out == ["HOST_PRINT STATE=resume", "M109 S215.0"]
          and m.nozzle.target == 215. and not c.from_host.paused
          and c.from_host.pause_temp == 0.
          and c.get_status(m.reactor.now)['host_pause_temp'] == 0.,
          "resume: %s" % (out,))
    m.host_streams()
    m.poll()
    check(c.is_printing() and c.host_prints == 1, "resume: %d"
          % (c.host_prints,))
    # ... once: a pause without the timeout does not heat
    m.run("HOST_PRINT STATE=pause")
    check(m.run("HOST_PRINT STATE=resume") == ["HOST_PRINT STATE=resume"],
          "resume without the idle timeout heated")
    c.cmd_HOST_PRINT(Gcmd(STATE="end"))
    check(not c.get_status(m.reactor.now)['print_active']
          and m.events[-1][:2] == ("indx_toolchanger:host_print", "end"),
          "end: %s" % (m.events,))
    # After its end the idle timeout switches off what is on, as always
    out = m.idle()
    check(out == ["TURN_OFF_HEATERS", "M84"] and m.bed.target == 0.
          and toolhead.homed_axes == "", "the idle timeout after the end:"
          " %s" % (out,))
    toolhead.homed_axes = "xyz"
    m.stops()
    m.poll()
    check(c.host_prints == 1, "counted again: %d" % (c.host_prints,))
    m.schedule()
    check(STARTED in m.fire(), "not started after the host's print")
    try:
        c.cmd_HOST_PRINT(Gcmd(STATE="over"))
    except Exception as e:
        check("HOST_PRINT STATE" in str(e), "the error: %s" % (e,))
    else:
        check(False, "STATE=over was taken")

# A pause in the host alone (OctoPrint's Pause: the stream stops, klippy
# is not told) is still a print, as long as the heaters are on (#261)
def test_host_pause_unsaid():
    m = Machine()
    m.schedule()
    heater = Heater(215.)
    m.objects['heaters'] = Heaters(heater)
    m.host_streams()
    m.poll()
    m.stops()
    for i in range(12):
        m.host_polls()
        m.poll()
    check(m.changer.get_status(m.reactor.now)['print_active'],
          "a pause in OctoPrint is no print")
    out = m.fire()
    check(STARTED not in out and any(BUSY in line for line in out),
          "started in a pause in OctoPrint: %s" % (out,))
    m.host_streams()
    m.poll()
    check(m.changer.host_prints == 1, "after Resume: %d"
          % (m.changer.host_prints,))
    # Its end: the heaters off, the printer idle
    heater.target = 0.
    m.stops()
    m.poll()
    check(not m.changer.get_status(m.reactor.now)['print_active'],
          "the host's print is not over")
    m.schedule()
    check(STARTED in m.fire(), "not started after the host's print")

# A pause of klippy with no print (PAUSE at idle) holds the place to go
# back to, and so the commands that move the head are refused, with how
# to end it (#262)
def test_bare_pause():
    m = Machine()
    resume = PauseResume()
    m.objects['pause_resume'] = resume
    st = m.changer.get_status(m.reactor.now)
    check(not st['print_active'] and not st['pause_without_print']
          and st['pause_hint'] == "", "no pause: %s" % (st,))
    resume.paused = True
    st = m.changer.get_status(m.reactor.now)
    check(st['print_active'] and st['pause_without_print']
          and "CLEAR_PAUSE" in st['pause_hint']
          and m.changer.print_or_pause()
          and not m.changer.print_or_pause(bare_pause=False),
          "a pause with no print: %s" % (st,))
    # ... and in a print of a host that klippy paused, it is a print
    m.host_streams()
    m.poll()
    m.stops()
    m.poll()
    st = m.changer.get_status(m.reactor.now)
    check(st['print_active'] and not st['pause_without_print']
          and m.changer.print_or_pause(bare_pause=False),
          "the pause of a host's print: %s" % (st,))

# Somebody may have a hand at the tools (#297): the delayed print is
# dropped, and the console says what waits and how to end it.  With
# macros that wait for nothing it starts, as without them.
def test_hands_on():
    idle = {"LOAD_FILAMENT": {'waiting': False, 'check': False},
            "CHANGE_FILAMENT": {'waiting': False},
            "_FILAMENT_QUEUE": {'waiting': False, 'loads': []},
            "COLD_PULL": {'step': "none"},
            "CALIBRATE_PRINTER": {'step': "none"}}
    def machine():
        m = Machine()
        for name, variables in idle.items():
            m.printer.status.setdefault("gcode_macro " + name,
                                        Status()).update(variables)
        m.schedule()
        return m
    for name, variable, value, want in (
            ("LOAD_FILAMENT", 'waiting', True, "_LOAD_FILAMENT_ABORT"),
            ("LOAD_FILAMENT", 'check', True, "_LOAD_FILAMENT_ABORT"),
            ("CHANGE_FILAMENT", 'waiting', True, "_CHANGE_FILAMENT_ABORT"),
            ("_FILAMENT_QUEUE", 'waiting', True, "_CHANGE_ALL_ABORT"),
            ("_FILAMENT_QUEUE", 'loads', ["TOOL=1 FILAMENT=PLA"],
             "_CHANGE_ALL_ABORT"),
            ("COLD_PULL", 'step', "filament", "_COLD_PULL_ABORT"),
            ("CALIBRATE_PRINTER", 'step', "docks", "_CAL_STOP"),
            (None, None, None, "INDX_DOCK_ABORT")):
        m = machine()
        if name is None:
            m.changer.calibrating = 2
        else:
            m.printer.status["gcode_macro " + name][variable] = value
        out = m.fire()
        said = "\n".join(out)
        check(STARTED not in out and "wasn't started" in said
              and ("dock 2 is being calibrated by hand" if name is None
                   else "is waiting for an answer") in said
              and want in said and not m.printer.status[PA].file,
              "%s %s=%s: %s" % (name, variable, value, out))
    for step in ("none", ""):
        m = machine()
        m.printer.status["gcode_macro COLD_PULL"]['step'] = step
        out = m.fire()
        check(m.changer.get_status(m.reactor.now)['hands_on'] is None
              and STARTED in out, "nothing waits, step '%s': %s"
              % (step, out))

# The dock screws are tight from the first dock of a calibration until
# somebody says that they are loosened, also after a stop: the docks can not
# give way, and nobody is there when a delayed print picks its first tool.
# No print is set then, and one that waited already does not start
def test_tight_screws():
    tight = "dock screws are still tight"
    for value in (None, 0, 1):
        m = Machine()
        if value is not None:
            m.printer.variables['calibrate_screws'] = value
        try:
            m.schedule()
        except harness.Refused as e:
            check(value == 1 and tight in str(e)
                  and not m.printer.status[PA].file and not [
                      line for line in m.printer.ran
                      if line.startswith(("UPDATE_DELAYED_GCODE",
                                          "SAVE_VARIABLE"))],
                  "refused with %s: %s, %s" % (value, e, m.printer.ran))
        else:
            check(value != 1, "a print was set with tight screws")
    # One that waits stays when another one is refused, and can be dropped
    m = Machine()
    m.schedule()
    m.printer.variables['calibrate_screws'] = 1
    before = dict(m.printer.status[PA])
    try:
        m.run("PRINT_AFTER FILE=other.gcode MINUTES=5")
    except harness.Refused:
        pass
    check(dict(m.printer.status[PA]) == before, "the print that waits: %s"
          % (m.printer.status[PA],))
    m.run("PRINT_AFTER CANCEL=1")
    check(not m.printer.status[PA].file, "it can't be dropped")
    # Its time comes, and also the answer about the plate comes to nothing
    for question in (False, True):
        m = Machine()
        m.schedule()
        run = m.fire
        if question:
            m.objects['print_stats'].job_count += 1
            button = m.clear_button(m.fire())
            run = lambda: m.run(button)
        m.printer.variables['calibrate_screws'] = 1
        out = run()
        said = "\n".join(out)
        check(STARTED not in out and tight in said and "TYPE=error" in said
              and not m.printer.status[PA].file
              and not m.printer.status[PA].asking,
              "its time comes, question %s: %s" % (question, out))
        # (the next one starts once they are loosened)
        m.printer.variables['calibrate_screws'] = 0
        m.schedule()
        check(STARTED in m.fire(), "after the screws")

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
    def respond_info(self, msg):
        pass
    def error(self, msg):
        return Exception(msg)

class Heater:
    def __init__(self, target):
        self.target = target
    def get_temp(self, eventtime):
        return self.target, self.target

class Heaters:
    def __init__(self, *heaters):
        self.heaters = dict(("heater%d" % (i,), h)
                            for i, h in enumerate(heaters))

class PauseResume:
    paused = False
    def get_status(self, eventtime):
        return {'is_paused': self.paused}

# A host says that its print begins before its G28 (OctoPrint's "Before
# print job starts"): motors that are off then are not its end, only once
# it has homed (the review of #270)
def test_host_says_before_home():
    class Toolhead:
        homed_axes = ""
        def get_status(self, eventtime):
            return {'homed_axes': self.homed_axes}
    m = Machine()
    c = m.changer
    toolhead = m.objects['toolhead'] = Toolhead()
    c.cmd_HOST_PRINT(Gcmd(STATE="start"))
    for i in range(3):
        m.poll()
    check(c.get_status(m.reactor.now)['print_active']
          and c.print_job.source == "host"
          and m.events[-1][1] == "start",
          "a print that its host began, before its home: %s" % (m.events,))
    toolhead.homed_axes = "xyz"
    m.host_streams()
    m.poll()
    m.stops()
    m.poll()
    check(c.print_job.source == "host", "a pause after the home ended it")
    # The end g-code turns the motors off: that is the end
    toolhead.homed_axes = ""
    m.poll()
    check(c.print_job.state == "none" and m.events[-1][1] == "end",
          "the motors off after the home: %s" % (m.events,))

# The question for the plate, on a screen that kept it over a restart of
# Klipper: the counts of the prints begin anew there, and its answer is not
# one about the plate of the print that waits now (#354)
def test_answer_before_a_restart():
    def question(name, variables):
        m = Machine()
        m.printer.variables.update(variables)
        m.run("PRINT_AFTER FILE=%s MINUTES=1" % (name,))
        m.objects['print_stats'].job_count += 1
        out = m.fire()
        check(asked(out), "no question for %s: %s" % (name, out))
        drop = re.findall(r'\|(PRINT_AFTER CANCEL=1 ID=\d+)\|',
                          "\n".join(out))
        check(len(drop) == 1, "the other button: %s" % (out,))
        return m, m.clear_button(out), drop[0]
    m, clear, drop = question("first.gcode", {})
    for name in ("second.gcode", "first.gcode"):
        m2, clear2, drop2 = question(name, m.printer.variables)
        check(clear.split()[2] == clear2.split()[2],
              "the counts of klippy: %s, %s" % (clear, clear2))
        for button in (clear, drop):
            before = dict(m2.printer.status[PA])
            m2.printer.ran = []
            try:
                m2.printer.run(button)
            except harness.Refused as e:
                check("no longer waiting" in str(e)
                      and not m2.printer.ran
                      and before == dict(m2.printer.status[PA]),
                      "%s at %s: %s, %s" % (button, name, e, m2.printer.ran))
                continue
            check(False, "%s was taken for %s: %s"
                  % (button, name, m2.printer.ran))
        start = 'SDCARD_PRINT_FILE FILENAME="%s" DUE=1' % (name,)
        out = m2.run(clear2)
        check(out.count(start) == 1, "%s: %s" % (clear2, out))
        # (once)
        try:
            m2.run(clear2)
        except harness.Refused:
            pass
        check(start not in m2.printer.ran, "%s twice" % (clear2,))
        # The other button drops the print that waits now
        m2, clear2, drop2 = question(name, m.printer.variables)
        m2.run(drop2)
        check(not m2.printer.status[PA].file, "%s: %s"
              % (drop2, m2.printer.ran))
    # Before there is a question again: the print that waits stays
    m2 = Machine()
    m2.printer.variables.update(m.printer.variables)
    m2.schedule()
    for button in (clear, drop):
        try:
            m2.run(button)
        except harness.Refused:
            continue
        check(False, "%s was taken before a question" % (button,))
    check(m2.printer.status[PA].file == FILE, "the print that waits")

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
