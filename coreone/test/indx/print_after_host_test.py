#!/usr/bin/env python3
# A print that starts later (coreone/macros/print_delay.cfg) and a print
# that a host streams to the pseudo-terminal of klippy (#222): the
# delayed print does not start while the host prints, also when that
# began after the last check of indx_toolchanger, and asks for a clear
# plate after it, also when it was over before the time came.  Commands
# that are sent to the API leave the delayed print alone.
#
# The macros are the real ones, run by the stand-in for klippy of
# calibration_buttons_test, and what they read of indx_toolchanger is
# what its real checks of the stream report.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys
import calibration_buttons_test as harness
from calibration_buttons_test import Status, check

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TEST_DIR, "..", "..", "..", "klippy"))
from extras import indx_toolchanger

CONFIG = os.path.join(harness.macros_test.MACRO_DIR, "print_delay.cfg")
PA = "gcode_macro PRINT_AFTER"
FILE = "later.gcode"
STARTED = 'SDCARD_PRINT_FILE FILENAME="%s"' % (FILE,)
ASK = "action:prompt_begin Is the plate clear?"
BUSY = "was not started: a print is running"

class Reactor:
    now = 1000.
    def monotonic(self):
        return self.now

# The pseudo-terminal: what a host sent to it
class GcodeIO:
    bytes_read = 0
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

class Machine:
    def __init__(self):
        self.reactor = Reactor()
        self.objects = {'gcode_io': GcodeIO(), 'idle_timeout': IdleTimeout(),
                        'print_stats': PrintStats()}
        c = indx_toolchanger.IndxToolchanger.__new__(
            indx_toolchanger.IndxToolchanger)
        c.printer, c.reactor = self, self.reactor
        c.tool, c.tool_count = None, 4
        c.verified = True
        c.unknown_nozzle = c.head_open = c.busy = False
        c.notice = c.calibrating = None
        c.finish_lock = 0.
        c.counts, c.last_change = {}, {}
        c.targets, c.docks = [0.] * 4, [None] * 4
        c.offsets = [(0., 0., 0.)] * 4
        c.extruded, c.extruded_id = [0.] * 4, "0000abcd"
        c.lost_count = c.stream_count = c.host_prints = 0
        c.streamed = c.host_printing = False
        self.changer = c
        # The macros: what they read is that of the moment, as in klippy
        # each template reads the status when it is rendered
        machine = self
        class Printer(harness.Printer):
            def _command(self, line):
                machine.refresh()
                harness.Printer._command(self, line)
        # (with the calibration, which the delayed print waits for)
        self.printer = Printer(configs=(harness.CONFIG, CONFIG), on={
            'G28': self.moving, 'G1': self.moving})
        self.refresh()
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def refresh(self):
        stats = self.objects['print_stats']
        self.printer.status['print_stats'] = Status(
            state=stats.state, job_count=stats.job_count)
        self.printer.status['indx_toolchanger'] = Status(
            self.changer.get_status(self.reactor.now))
    # The check of indx_toolchanger, every five seconds
    def poll(self):
        self.reactor.now += indx_toolchanger.LOST_TOOL_CHECK_TIME
        self.changer._lost_tool_event(self.reactor.now)
    # A host sends g-code, and the printer moves
    def host_streams(self, count=200):
        self.objects['gcode_io'].bytes_read += count
        self.moving()
    def moving(self, printer=None):
        self.objects['idle_timeout'].state = "Printing"
    def stops(self):
        self.objects['idle_timeout'].state = "Ready"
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
    return any(ASK in line for line in out) and STARTED not in out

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

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
