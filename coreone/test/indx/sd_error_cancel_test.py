#!/usr/bin/env python3
# The next print after one that stopped with an error: what the message of
# [virtual_sdcard] tells the user to do has to work with the CANCEL_PRINT
# of [pause_resume] (klippy/extras/virtual_sdcard.py, pause_resume.py).
# And a print that M25 paused: a PAUSE in it (M600), and the idle timeout
# (coreone/macros/idle_timeout.cfg) in it and in one that PAUSE paused,
# and the cancel of a host's print after an SD print that was paused.
# And no SD print on top of a host's print (#273), while klipper holds a
# pause (#296) or while somebody may have a hand at the tools (#297), and
# no print of a file without a name (#304).  And what else is on the SD
# card does not keep a file from being printed (#333, #338).  A file that
# was cut short since it was selected is an error, not the end (#355).
# And a print that is set for later (PRINT_AFTER): what would keep it from
# starting is refused when it is set, and a print that failed does not.  It
# starts with the tools that were kept for it (#482) and with the very file
# that it was set for (#483), or not at all, which is said before anything is
# done for it.  And a name in other capitals means a file only if there is
# one such file.
# And a RESUME that has nothing to resume (#325), or that comes in a
# filament change (#328), does nothing.  And the 1 mm of a pause is pulled
# back and pushed forth slowly with a flexible filament (#361).  And a print
# that is paused before its first layer, with its nozzle too cold to
# extrude, goes on as cold as it was, and clean after a filament change:
# not after a cleaning that failed, until M600 has made it again.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, contextlib, logging, os, re, shlex, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import (gcode_macro, indx_filament_sensors, indx_gate,
                    indx_nozzle_cleaner, indx_tool_mapping,
                    indx_toolchanger, virtual_sdcard, pause_resume,
                    print_stats)
import gcode as klippy_gcode
# (the stand-in for klippy that runs the real macros)
import calibration_buttons_test as harness
import inline_executor
# (... with the load, the change, the cold pull and the calibration)
import maintenance_buttons_test as maintenance_test
# (a critical chamber and SOFT_ABORT, which cancel a print of a host)
import chamber_protection_test as chamber_test
import abort_wait_test as abort_test

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

# (how often g-code is still busy when a print asks)
class FakeMutex:
    busy = 0
    def test(self):
        self.busy = max(0, self.busy - 1)
        return self.busy > 0
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False

class FakeGcode:
    error = CommandError
    def __init__(self):
        self.ran = []
        self.responses = []
        self.on_line = None
        self.script_depth = 0
        self.mutex = FakeMutex()
    def get_mutex(self):
        return self.mutex
    def run_script(self, script):
        self.ran.append(script)
        if self.on_line is not None:
            self.on_line(script)
        if script == "FAIL":
            raise CommandError("the command failed")
    run_script_from_command = run_script_in_mutex = run_script
    def respond_raw(self, msg):
        self.responses.append(msg)
    def respond_info(self, msg, log=True):
        self.responses.append(msg)

class FakeGcmd:
    error = CommandError
    def __init__(self, gcode, raw="", **params):
        self.gcode, self.raw, self.params = gcode, raw, params
    def get(self, name, default=None):
        return self.params.get(name, default)
    def get_float(self, name, default=None, minval=None, **kw):
        value = self.params.get(name, default)
        if value is None:
            return None
        value = float(value)
        if minval is not None and value < minval:
            raise ValueError("%s below %s" % (name, minval))
        return value
    def get_int(self, name, default=None, **kw):
        value = self.params.get(name, default)
        return value if value is None else int(value)
    def get_raw_command_parameters(self):
        return self.raw
    def respond_raw(self, msg):
        self.gcode.responses.append(msg)
    respond_info = respond_raw

# Timers run when the test says so
class FakeReactor:
    NOW, NEVER = 0., 9e99
    def __init__(self):
        self.now = 0.
        self.timers = []
    def monotonic(self):
        return self.now
    def pause(self, waketime):
        self.now += .001
        return self.now
    def register_timer(self, callback, waketime):
        self.timers.append(callback)
        return callback
    def unregister_timer(self, timer):
        pass
    def run(self):
        while self.timers:
            self.timers.pop(0)(self.now)

class FakePosition:
    e = 0.

class FakeGcodeMove:
    def get_status(self, eventtime=None):
        return {'position': FakePosition(), 'extrude_factor': 1.}

class FakeTemplate:
    def render(self):
        return "ON_ERROR"

class FakePrinter:
    def __init__(self):
        self.events = []
        self.objects = {}
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def is_shutdown(self):
        return False
    def send_event(self, event, *params):
        self.events.append(event)
        if event == "indx_toolchanger:host_print":
            self.objects['pause_resume'].handle_host_print(*params)
        elif (event in ("virtual_sdcard:reset_file",
                        "virtual_sdcard:cancel_file")
              and 'pause_resume' in self.objects):
            self.objects['pause_resume']._handle_print_gone()
        elif (event == "indx_toolchanger:job"
              and 'indx_tool_mapping' in self.objects):
            self.objects['indx_tool_mapping']._handle_job(*params)

class Machine:
    def __init__(self, sd_dir):
        self.printer = FakePrinter()
        self.gcode = FakeGcode()
        self.reactor = FakeReactor()
        self.printer.get_reactor = lambda: self.reactor
        stats = print_stats.PrintStats.__new__(print_stats.PrintStats)
        stats.gcode_move = FakeGcodeMove()
        stats.reactor = self.reactor
        stats.job_count = 0
        stats.reset()
        self.stats = stats
        sd = virtual_sdcard.VirtualSD.__new__(virtual_sdcard.VirtualSD)
        sd.printer, sd.gcode, sd.reactor = self.printer, self.gcode, self.reactor
        sd.sdcard_dirname = sd_dir
        sd.executor = inline_executor.InlineExecutor()
        sd.current_file = None
        sd.file_position = sd.file_size = sd.next_file_position = 0
        sd.print_stats = stats
        sd.must_pause_work = sd.cmd_from_sd = False
        sd.paused_by_file = False
        sd.pause_place = None
        sd.work_timer = None
        sd.on_error_gcode = FakeTemplate()
        sd.on_error_running = False
        self.sd = sd
        pr = pause_resume.PauseResume.__new__(pause_resume.PauseResume)
        pr.printer, pr.gcode, pr.v_sd = self.printer, self.gcode, sd
        pr.recover_velocity = 50.
        pr.is_paused = pr.sd_paused = pr.pause_command_sent = False
        pr.clear_asked = False
        pr.pause_count, pr.host_print = 0, None
        pr.print_tool, pr.in_bin = (None, None), False
        self.pr = self.printer.objects['pause_resume'] = pr
    def gcmd(self, raw="", **params):
        return FakeGcmd(self.gcode, raw, **params)
    def start(self, filename):
        self.sd.cmd_SDCARD_PRINT_FILE(self.gcmd(FILENAME=filename))
        self.reactor.run()
    def cancel(self):
        self.pr.cmd_CANCEL_PRINT(self.gcmd())

def refused(func, *args):
    try:
        func(*args)
    except CommandError as e:
        return str(e)
    return None

def test_error_then_cancel(m):
    m.start("bad.gcode")
    check(m.gcode.ran == ["G1 X1", "FAIL", "ON_ERROR"],
          "what a failing print runs: %s" % (m.gcode.ran,))
    check(m.stats.state == 'error' and not m.sd.is_active(),
          "state after a failed print: %s" % (m.stats.state,))
    msg = refused(m.sd.cmd_SDCARD_PRINT_FILE, m.gcmd(FILENAME="good.gcode"))
    check(msg is not None and "CANCEL_PRINT" in msg,
          "a failed job is not overwritten: %s" % (msg,))
    check(refused(m.sd.cmd_M23, m.gcmd(raw="good.gcode")) is not None,
          "M23 over a failed job")
    m.cancel()
    check(m.sd.current_file is None and m.stats.state == 'standby',
          "CANCEL_PRINT after an error: state %s" % (m.stats.state,))
    check("virtual_sdcard:reset_file" in m.printer.events, "reset_file event")
    check("action:cancel" in m.gcode.responses, "action:cancel for a host")
    del m.gcode.ran[:]
    m.start("good.gcode")
    check(m.gcode.ran == ["G1 X2", "G1 X3"] and m.stats.state == 'complete',
          "the next print: %s, %s" % (m.gcode.ran, m.stats.state))

def test_error_then_m23(m):
    # The same with M23 and M24, and with SDCARD_RESET_FILE
    m.start("bad.gcode")
    m.cancel()
    msg = refused(m.sd.cmd_M23, m.gcmd(raw="good.gcode"))
    check(msg is None, "M23 after CANCEL_PRINT: %s" % (msg,))
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    check(m.stats.state == 'complete', "M24: %s" % (m.stats.state,))
    m.start("bad.gcode")
    m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
    m.start("good.gcode")
    check(m.stats.state == 'complete', "after SDCARD_RESET_FILE")

def test_error_file_gone(m):
    # A failed job whose file something has closed already
    m.start("bad.gcode")
    m.sd.do_cancel()
    check(m.stats.state == 'error', "do_cancel() leaves the error state")
    m.cancel()
    check(refused(m.sd.cmd_SDCARD_PRINT_FILE,
                  m.gcmd(FILENAME="good.gcode")) is None, "the next print")

def test_paused_jobs(m):
    # PAUSE: the job is kept until CANCEL_PRINT, and is noted as cancelled
    def pause_at(script):
        if script == "G1 X2":
            m.pr.cmd_PAUSE(m.gcmd())
    m.gcode.on_line = pause_at
    m.start("good.gcode")
    m.gcode.on_line = None
    check(m.stats.state == 'paused' and m.pr.sd_paused, "PAUSE in a print")
    msg = refused(m.sd.cmd_SDCARD_PRINT_FILE, m.gcmd(FILENAME="bad.gcode"))
    # (it does not send anybody to a command that is refused then)
    check(msg is not None and "Use CANCEL_PRINT first" in msg
          and "SDCARD_RESET_FILE" not in msg,
          "a paused job is not overwritten: %s" % (msg,))
    m.cancel()
    check(m.stats.state == 'cancelled' and m.sd.current_file is None,
          "CANCEL_PRINT of a paused job: %s" % (m.stats.state,))
    # A failed print after that (pause_resume still has its sd_paused)
    m.start("bad.gcode")
    check(m.stats.state == 'error', "a failed print after a cancelled one")
    m.cancel()
    m.start("good.gcode")
    check(m.stats.state == 'complete', "the next print")

def test_paused_by_m25(m):
    def m25_at(script):
        if script == "G1 X2":
            m.sd.must_pause_work = True
    m.gcode.on_line = m25_at
    m.start("good.gcode")
    m.gcode.on_line = None
    check(m.stats.state == 'paused' and not m.pr.sd_paused, "M25 in a print")
    check(refused(m.sd.cmd_M23, m.gcmd(raw="bad.gcode")) is not None,
          "a job that M25 paused is not overwritten")
    m.cancel()
    check(m.stats.state == 'cancelled' and m.sd.current_file is None,
          "CANCEL_PRINT after M25: %s" % (m.stats.state,))
    m.start("good.gcode")
    check(m.stats.state == 'complete', "the next print")

def test_m24(m):
    # What PAUSE has paused only RESUME goes on with: the head is somewhere
    # else, and M24 would not bring it back
    pause = lambda script: script == "G1 X2" and m.pr.cmd_PAUSE(m.gcmd())
    m.gcode.on_line = pause
    m.start("good.gcode")
    m.gcode.on_line = None
    msg = refused(m.sd.cmd_M24, m.gcmd())
    m.reactor.run()
    check(msg is not None and "RESUME" in msg and m.stats.state == 'paused'
          and "G1 X3" not in m.gcode.ran, "M24 after PAUSE: %s, %s"
          % (msg, m.gcode.ran))
    m.pr.cmd_RESUME(m.gcmd())
    m.reactor.run()
    check(m.stats.state == 'complete' and m.gcode.ran[-1] == "G1 X3",
          "RESUME after that: %s" % (m.gcode.ran,))
    # ... also before the PAUSE has run that a sensor asked for
    m.gcode.on_line = lambda script: (
        script == "G1 X2" and m.pr.send_pause_command())
    m.start("good.gcode")
    m.gcode.on_line = None
    check(refused(m.sd.cmd_M24, m.gcmd()) is not None, "M24 before the PAUSE")
    # After a cancel, and after CLEAR_PAUSE, nothing is paused
    m.cancel()
    m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
    check(refused(m.sd.cmd_M24, m.gcmd()) is None, "M24 after a cancel")
    m.gcode.on_line = pause
    m.reactor.run()
    m.gcode.on_line = None
    m.pr.cmd_CLEAR_PAUSE(m.gcmd())
    check(refused(m.sd.cmd_M24, m.gcmd()) is None, "M24 after CLEAR_PAUSE")
    m.reactor.run()
    check(m.stats.state == 'complete', "the end: %s" % (m.stats.state,))
    # ... and without a file there is nothing to go on with, and no print
    # that fails
    m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
    for i in range(2):
        del m.gcode.ran[:]
        count = m.stats.job_count
        check(refused(m.sd.cmd_M24, m.gcmd()) is None, "M24 without a file")
        m.reactor.run()
        check(m.stats.state in ('standby', 'cancelled')
              and m.stats.job_count == count and not m.gcode.ran
              and not m.sd.is_active(), "M24 without a file: %s, %d jobs"
              " (were %d), ran %s" % (m.stats.state, m.stats.job_count, count,
                                      m.gcode.ran))
        # (after a cancel as well)
        m.gcode.on_line = pause
        m.start("good.gcode")
        m.gcode.on_line = None
        m.cancel()
    # M25 and M24 belong together
    m.gcode.on_line = lambda script: (
        script == "G1 X2" and setattr(m.sd, 'must_pause_work', True))
    m.start("good.gcode")
    m.gcode.on_line = None
    check(m.stats.state == 'paused'
          and refused(m.sd.cmd_M24, m.gcmd()) is None, "M24 after M25")
    m.reactor.run()
    check(m.stats.state == 'complete', "after M25: %s" % (m.stats.state,))

def test_unreadable(m):
    # A file that can not be read to its end: an error of the print, which
    # runs what an error runs, once
    name = os.path.join(m.sd.sdcard_dirname, "broken.gcode")
    with open(name, "wb") as f:
        f.write(b'M104 S210\n' + b';' + b' ' * 8180 + b'\n'
                + b'\xff\nM104 S0\n')
    def ended(what, ran):
        check(m.stats.state == 'error' and m.gcode.ran.count("ON_ERROR") == 1
              and "Unable to read the print file" in m.stats.error_message
              and any([r.startswith("!! Unable") for r in m.gcode.responses])
              and [r for r in m.gcode.ran if r[:1] != ";"]
              == ran + ["ON_ERROR"] and not m.sd.is_active(),
              "%s: %s '%s', ran %s" % (what, m.stats.state,
                                       m.stats.error_message,
                                       [r[:20] for r in m.gcode.ran]))
        del m.gcode.ran[:], m.gcode.responses[:]
        m.cancel()
        check(m.stats.state == 'standby', "a cancel after it")
        del m.gcode.ran[:], m.gcode.responses[:]
    open_real = m.sd._load_file
    def load(gcmd, filename, check_subdirs=False):
        open_real(gcmd, filename, check_subdirs)
        # (whatever the locale of the host is)
        m.sd.current_file.reconfigure(encoding="utf-8")
    m.sd._load_file = load
    m.start("broken.gcode")
    ended("bytes that are no text", ["M104 S210"])
    m.sd._load_file = open_real
    # The drive is gone: at the first read, at a later one, at a seek
    class Gone:
        name = "good.gcode"
        def __init__(self, reads, seeks=99):
            self.reads, self.seeks = reads, seeks
        def seek(self, pos):
            self.seeks -= 1
            if self.seeks < 0:
                raise IOError("Input/output error")
        def read(self, size):
            if not self.reads:
                raise IOError("Input/output error")
            return self.reads.pop(0)
        def close(self):
            pass
    def start(*args):
        m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
        m.sd.current_file = Gone(*args)
        m.sd.cmd_M24(m.gcmd())
        m.reactor.run()
    start([])
    ended("no read", [])
    start(["G1 X2\nG1 X3\nG1"])
    ended("the second read", ["G1 X2", "G1 X3"])
    start(["G1 X2\n"], 0)
    ended("the first seek", [])
    m.gcode.on_line = lambda script: (
        script == "G1 X2" and m.sd.set_file_position(0))
    start(["G1 X2\n"], 1)
    m.gcode.on_line = None
    ended("a seek of the print", ["G1 X2"])
    # A CANCEL_PRINT of that error does not wait for the print that runs it
    m.gcode.on_line = lambda script: (
        script == "ON_ERROR" and m.pr.cmd_CANCEL_PRINT(m.gcmd()))
    start([])
    m.gcode.on_line = None
    check(m.stats.state == 'cancelled' or m.stats.state == 'error',
          "cancelled by its error: %s" % (m.stats.state,))
    check(m.sd.current_file is None and not m.sd.is_active(), "still loaded")
    m.cancel()
    # Other g-code runs when the file fails: the print waits for that, and
    # when that pauses it, it is paused, and fails when it goes on
    del m.gcode.ran[:]
    m.gcode.mutex.busy = 5
    start([])
    ended("after other g-code", [])
    real_pause = m.reactor.pause
    def pause(waketime):
        m.sd.must_pause_work = True
        return real_pause(waketime)
    m.gcode.mutex.busy = 5
    m.reactor.pause = pause
    start([])
    m.reactor.pause = real_pause
    check(m.stats.state == 'paused' and not m.gcode.ran,
          "paused by other g-code: %s, %s" % (m.stats.state, m.gcode.ran))
    m.gcode.mutex.busy = 0
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    ended("after a pause", [])

def test_cut_short(m):
    # (#355) The file ends before the size that it had when it was selected:
    # an error of the print as a read that fails is, not its end
    path = os.path.join(m.sd.sdcard_dirname, "m25.gcode")
    with open(path) as f:
        others = f.read()       # (what the other tests print)
    text = "G1 X5\nM25\nG1 X80 Y90\nM104 S0\n"
    def write(text):
        with open(path, "wb") as f:
            f.write(text.encode())
    def go_on():
        m.sd.cmd_M24(m.gcmd())
        m.reactor.run()
    def ended(what, end, size, ran=(), after=10):
        errors = [r for r in m.gcode.responses if r.startswith("!!")]
        check(m.stats.state == 'error' and not m.sd.is_active()
              and m.gcode.ran == list(ran) + ["ON_ERROR"]
              and errors == ["!! " + m.stats.error_message]
              and "Unable to read the print file after byte %d:" % (after,)
              in errors[0] and "at byte %d, but it had %d " % (end, size)
              in errors[0] and "Done printing file" not in m.gcode.responses,
              "%s: %s '%s', ran %s, said %s"
              % (what, m.stats.state, m.stats.error_message, m.gcode.ran,
                 m.gcode.responses))
        m.cancel()
        check(m.stats.state == 'standby' and m.sd.current_file is None,
              "a cancel after it: %s" % (m.stats.state,))
        del m.gcode.ran[:], m.gcode.responses[:]
    def done(what, ran, size):
        check(m.stats.state == 'complete' and m.gcode.ran == ran
              and m.sd.current_file is None and not m.sd.is_active()
              and m.sd.file_position == size
              and m.gcode.responses[-1:] == ["Done printing file"]
              and not [r for r in m.gcode.responses if r.startswith("!!")],
              "%s: %s '%s', ran %s, said %s, at %d of %d"
              % (what, m.stats.state, m.stats.error_message, m.gcode.ran,
                 m.gcode.responses, m.sd.file_position, size))
        m.cancel()
        del m.gcode.ran[:], m.gcode.responses[:]
    # Cut in the pause: where the print stopped, before it, and after some
    # more lines.  Half a line that is left is not run.
    for size, end, ran, after in (
            (10, 10, [], 10), (3, 10, [], 10), (0, 10, [], 10),
            (21, 21, ["G1 X80 Y90"], 21), (17, 17, [], 10),
            (28, 28, ["G1 X80 Y90"], 21)):
        write(text)
        start_m25(m)
        os.truncate(path, size)
        go_on()
        ended("cut to %d" % (size,), end, len(text), ran, after)
    # ... and while it prints, behind what was read of it already
    filler = "; filler\n" * 2000
    write(filler + "M104 S0\n")
    m.gcode.on_line = lambda script: os.truncate(path, 8192 + 5)
    m.start("m25.gcode")
    m.gcode.on_line = None
    check(set(m.gcode.ran[:-1]) == set(["; filler"]), "the lines before")
    del m.gcode.ran[:-1]
    ended("cut in the print", 8197, len(filler) + 8, after=8190)
    # Other g-code pauses it as that is found: it fails when it goes on
    write(text)
    start_m25(m)
    os.truncate(path, 10)
    m.gcode.mutex.busy = 5
    real_pause = m.reactor.pause
    def pause(waketime):
        m.sd.must_pause_work = True
        return real_pause(waketime)
    m.reactor.pause = pause
    go_on()
    m.reactor.pause, m.gcode.mutex.busy = real_pause, 0
    check(m.stats.state == 'paused' and not m.gcode.ran,
          "paused by other g-code: %s, %s" % (m.stats.state, m.gcode.ran))
    go_on()
    ended("after a pause", 10, len(text))
    # What is a whole print.  Cut when all of it was read already:
    write(text)
    m.gcode.on_line = lambda script: (
        script == "G1 X5" and os.truncate(path, 0))
    m.start("m25.gcode")
    m.gcode.on_line = None
    done("cut after it was read", text.split("\n")[:-1], len(text))
    # ... text that is more bytes than letters, lines that end with CR LF,
    # with and without the last line's end, and a pause in it
    for text in ("; H\u00f6he 1 \u00b5m\nM25\nM117 \u6e29\u5ea6\n",
                 "G1 X5\r\nM25\r\nM117 H\u00f6he\r\n", "M25\r\n\r\n",
                 "M25\nG1 X1\r", "M25", ""):
        for data in (text, text.rstrip("\r\n")):
            write(data)
            size = len(data.encode())
            lines = data.split("\n")
            m.gcode.on_line = lambda script: (
                script.strip() == "M25" and m.sd.cmd_M25(m.gcmd()))
            load = m.sd._load_file
            def load_utf8(gcmd, filename, check_subdirs=False):
                load(gcmd, filename, check_subdirs)
                # (whatever the locale of the host is)
                m.sd.current_file.reconfigure(encoding="utf-8")
            m.sd._load_file = load_utf8
            m.start("m25.gcode")
            m.sd._load_file = load
            m.gcode.on_line = None
            if data:
                check(m.stats.state == 'paused', "%r: no pause" % (data,))
                go_on()
            done("%r" % (data,), lines if lines[-1] else lines[:-1], size)
    # ... a file that has grown since, and one that is selected at its end,
    # behind it or in its middle (M26), or skips there itself
    text = "G1 X5\nM25\nG1 X80 Y90\nM104 S0"
    write(text)
    start_m25(m)
    with open(path, "ab") as f:
        f.write(b"\nG1 X1\n")
    go_on()
    done("grown", ["G1 X80 Y90", "M104 S0", "G1 X1"], len(text) + 7)
    write(text)
    class M26(FakeGcmd):
        def get_int(self, name, default=None, minval=None):
            return int(self.params[name])
    for pos, ran in ((len(text), []), (len(text) + 50, []),
                     (21, ["M104 S0"])):
        m.sd.cmd_M23(m.gcmd(raw="m25.gcode"))
        m.sd.cmd_M26(M26(m.gcode, S=pos))
        go_on()
        done("M26 S%d" % (pos,), ran, max(pos, len(text)))
        m.gcode.on_line = lambda script: (
            script == "G1 X5" and m.sd.set_file_position(pos))
        m.start("m25.gcode")
        m.gcode.on_line = None
        done("a skip to %d" % (pos,), ["G1 X5"] + ran, max(pos, len(text)))
    write(others)

def test_untouched(m):
    # CANCEL_PRINT leaves a file alone that is loaded and not started, and
    # the record of a print that is over
    m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
    m.cancel()
    check(m.sd.current_file is not None and m.stats.state == 'standby',
          "a file that is selected stays selected")
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    m.cancel()
    check(m.stats.state == 'complete' and m.stats.filename == "good.gcode",
          "a finished print stays finished: %s" % (m.stats.state,))

def test_last_line(m):
    # A file whose last line does not end with a newline: that line runs
    # too, once, and the print is at the end of the file after it
    def write(data):
        with open(os.path.join(m.sd.sdcard_dirname, "end.gcode"), "wb") as f:
            f.write(data)
        del m.gcode.ran[:]
    long = b"; filler\n" * 1000
    umlaut = "; H\u00f6he\nM117 H\u00f6he".encode()
    for data, ran, state in (
            (b"G4 P100\nM104 S0\n", ["G4 P100", "M104 S0"], 'complete'),
            (b"G4 P100\nM104 S0", ["G4 P100", "M104 S0"], 'complete'),
            (b"M104 S0", ["M104 S0"], 'complete'),
            (b"", [], 'complete'),
            (b"G4 P100\nFAIL", ["G4 P100", "FAIL", "ON_ERROR"], 'error'),
            (umlaut, umlaut.decode().split("\n"), 'complete'),
            # (the file is read 8192 bytes at a time: one that ends right
            # there, and a last line that goes on behind it)
            (long[:8192 - 8] + b"\nM104 S0", None, 'complete'),
            (long[:8192 - 4] + b"\nM104 S0", None, 'complete')):
        write(data)
        m.start("end.gcode")
        if ran is None:
            ran = data.decode().split("\n")
        check(m.gcode.ran == ran and m.stats.state == state,
              "%d bytes, the end %r: the last lines were %s, %s"
              % (len(data), data[-20:], m.gcode.ran[-3:], m.stats.state))
        if state == 'complete':
            check(m.sd.file_position == len(data), "position %d of %d after"
                  " %r" % (m.sd.file_position, len(data), data[-20:]))
        m.cancel()
    # ... and a pause in front of it
    write(b"G4 P100\nM104 S0")
    def pause(script):
        if script == "G4 P100":
            m.pr.cmd_PAUSE(m.gcmd())
    m.gcode.on_line = pause
    m.start("end.gcode")
    m.gcode.on_line = None
    check(m.stats.state == 'paused', "a pause before the last line")
    m.pr.cmd_RESUME(m.gcmd())
    m.reactor.run()
    ran = [r for r in m.gcode.ran if "STATE" not in r]
    check(ran == ["G4 P100", "M104 S0"] and m.stats.state == 'complete',
          "after the pause: %s, %s" % (ran, m.stats.state))

def test_job_count(m):
    # Every print counts once: not a pause, not what becomes of the print
    # or of its file
    count = lambda: m.stats.get_status(0.)['job_count']
    check(count() == 0, "jobs at the start: %d" % (count(),))
    m.start("good.gcode")
    check(count() == 1, "jobs after a print: %d" % (count(),))
    m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
    check(count() == 1 and m.stats.filename == "", "jobs after a reset: %d"
          % (count(),))
    m.gcode.on_line = lambda script: (
        script == "G1 X2" and m.pr.cmd_PAUSE(m.gcmd()))
    m.start("good.gcode")
    m.gcode.on_line = None
    m.pr.cmd_RESUME(m.gcmd())
    m.reactor.run()
    check(m.stats.state == 'complete' and count() == 2,
          "jobs after a print that was paused: %d" % (count(),))
    m.start("bad.gcode")
    m.cancel()
    check(count() == 3, "jobs after a failed one: %d" % (count(),))

# PRINT_AFTER of print_delay.cfg, whose print starts hours later with nobody
# there: against the virtual sdcard and the tool changer of a Machine
class Later(harness.Printer):
    CONFIGS = [harness.CONFIG, os.path.join(harness.macros_test.MACRO_DIR,
                                            "print_delay.cfg")]
    MACRO = "gcode_macro PRINT_AFTER"
    def __init__(self, m, tc):
        self.m, self.tc = m, tc
        harness.Printer.__init__(self, configs=self.CONFIGS, on={
            name: lambda p, func=getattr(m.sd, "cmd_" + name):
                func(self._params())
            for name in ("_SDCARD_CHECK_START", "SDCARD_PRINT_FILE",
                         "SDCARD_RESET_FILE", "M23", "M24")})
        m.gcode.run_script_from_command = self.run
        for name in ("INDX_TOOL_MAPPING", "M863", "M864"):
            self.on[name] = lambda p, name=name: getattr(
                self.mapping, "cmd_" + name)(self._params())
        self.mapping = None
    # A macro in place of SDCARD_PRINT_FILE: the g-code of it, and what
    # happens while its M190 waits.  (The virtual sdcard has its step in front
    # of it: _handle_ready)
    def add_start_macro(self, script, meanwhile):
        self.macros["OWN_SDCARD_PRINT_FILE"] = script
        self.on["BASE_SDCARD_PRINT_FILE"] = self.on["SDCARD_PRINT_FILE"]
        self.on["M190"] = lambda p: meanwhile()
        self.m.sd.prev_print_file = lambda gcmd: self.run(
            "OWN_SDCARD_PRINT_FILE " + gcmd.get_raw_command_parameters())
        self.on["SDCARD_PRINT_FILE"] = (
            lambda p: self.m.sd.cmd_seen_SDCARD_PRINT_FILE(self._params()))
    # The parameters of the last command: A=1, or as M863 has them (A1)
    def _params(self):
        params = {}
        for word in shlex.split(self.ran[-1])[1:]:
            name, value = (word.split("=", 1) if "=" in word
                           else (word[:1], word[1:]))
            params[name] = value
        gcmd = self.m.gcmd(self.ran[-1].partition(" ")[2], **params)
        gcmd.get_command_parameters = lambda: params
        return gcmd
    # With an [indx_tool_mapping]
    def add_mapping(self):
        mapping = object.__new__(indx_tool_mapping.IndxToolMapping)
        mapping.printer, mapping.changer = self.m.printer, self.tc
        self.tc.tool_count = 8
        mapping.mapper = indx_tool_mapping.ToolMapper(8)
        mapping.joins = indx_tool_mapping.SpoolJoin(8)
        mapping.join_count = 0
        mapping.kept = mapping.kept_id = mapping.job = None
        later = self
        class Gcode:
            respond_info = self.m.gcode.respond_info
            def run_script_from_command(gcode, script):
                later.run(script)
        mapping.gcode = Gcode()
        self.mapping = self.m.printer.objects['indx_tool_mapping'] = mapping
    def _command(self, line):
        m, tc = self.m, self.tc
        if self.mapping is not None:
            self.status['indx_tool_mapping'] = harness.Status(
                self.mapping.get_status(0.))
        self.status['print_stats'] = harness.Status(
            state=m.stats.state, job_count=m.stats.job_count)
        self.status['indx_toolchanger'] = harness.Status(
            print_active=tc.print_or_pause(), hands_on=tc.get_hands_on(),
            host_prints=tc.host_prints)
        harness.Printer._command(self, line)
    def set(self, name="good.gcode"):
        del self.ran[:]
        self.run('PRINT_AFTER FILE="%s" HOURS=8' % (name,))
    # Its time has come
    def fire(self):
        del self.ran[:], self.m.gcode.ran[:]
        self.run("[LATER]")
        self.m.reactor.run()
    def run(self, script):
        if script == "[LATER]":
            script = "_PRINT_AFTER_START ID=%d" % (self.status[self.MACRO].id,)
        harness.Printer.run(self, script)

def test_delayed_print(m):
    sd_dir = m.sd.sdcard_dirname
    def machine():
        m = Machine(sd_dir)
        m.printer.objects['print_stats'] = m.stats
        tc = host_changer(m)
        return m, tc, Later(m, tc)
    printed = lambda m: (m.gcode.ran == ["G1 X2", "G1 X3"]
                         and m.stats.state == 'complete'
                         and m.stats.filename == "good.gcode")
    # A print that failed is still loaded, and nobody is there to close it
    m, tc, p = machine()
    m.start("bad.gcode")
    check(m.stats.state == 'error', "the failed print")
    p.set()
    check(m.stats.state == 'error' and m.sd.current_file is not None,
          "the failed print is there until the other one starts")
    p.fire()
    check(printed(m) and "SDCARD_RESET_FILE" in p.ran,
          "after a failed print: %s, %s" % (m.stats.state, p.ran))
    # ... also one that failed since: once the plate is clear
    m, tc, p = machine()
    p.set()
    m.start("bad.gcode")
    p.fire()
    check(p.status[p.MACRO].asking and m.stats.state == 'error'
          and not m.gcode.ran, "asks for the plate: %s" % (p.ran,))
    p.run("_PRINT_AFTER_CLEAR")
    m.reactor.run()
    check(printed(m), "a clear plate after a failed print: %s, %s"
          % (m.stats.state, p.ran))
    # (nothing is closed if nothing failed)
    m, tc, p = machine()
    m.start("good.gcode")
    p.set()
    p.fire()
    check(printed(m) and "SDCARD_RESET_FILE" not in p.ran,
          "after a good print: %s, %s" % (m.stats.state, p.ran))
    # What is known when it is set is said then, and changes nothing: not
    # the print that waits either
    logging.disable(logging.CRITICAL)
    try:
        for what, begin, name, said in (
                ("a file that is not there", None, "gone.gcode",
                 "can't open the file gone.gcode"),
                ("one of a folder", None, "/Sub dir/gone.gcode",
                 "can't open the file /Sub dir/gone.gcode"),
                ("a load that waits", ("LOAD_FILAMENT", "waiting"),
                 "good.gcode", "a filament load is waiting"),
                ("a cold pull", ("COLD_PULL", "step"), "good.gcode",
                 "a cold pull is waiting"),
                # (it waits for nobody's hand, but a start is refused)
                ("the rest of a row of loads", ("_FILAMENT_QUEUE", "loads"),
                 "good.gcode", "a load of several tools is waiting")):
            m, tc, p = machine()
            p.set("/good.gcode")
            before = dict(p.status[p.MACRO])
            if begin is not None:
                m.printer.objects["gcode_macro " + begin[0]] = FakeStatus(
                    **{begin[1]: "pull"})
            msg = refused(p.set, name)
            check(msg is not None and said in msg and p.ran[-1].startswith(
                      "_SDCARD_CHECK_START") and len(p.ran) == 1
                  and dict(p.status[p.MACRO]) == before,
                  "%s: '%s', ran %s" % (what, msg, p.ran))
            m.printer.objects.pop("gcode_macro " + (begin or [""])[0], None)
            p.fire()
            check(printed(m), "the print that waited beside %s: %s"
                  % (what, p.ran))
    finally:
        logging.disable(logging.NOTSET)

# (#482) A delayed print prints with the tools that were kept for it, or not
# at all: what was kept or mapped for something else stays as it is.  The
# printer has eight tools; the file asks for T0, which is tool 2 for it, and
# tool 3 takes over from that one.
MINE = "M863 M P2 L0\nM863 E1\nM864 J A2 B3"
OTHER = "M863 M P1 L0\nM863 E1"
def later_with_tools(sd_dir, mapping=True):
    m = Machine(sd_dir)
    m.printer.objects['print_stats'] = m.stats
    p = Later(m, host_changer(m))
    # (what the T0 of the file picks, with which joins)
    m.picks = []
    if mapping:
        p.add_mapping()
        p.run(MINE)
        m.gcode.on_line = lambda script: script == "T0" and m.picks.append(
            (p.mapping.map_tool(0), list(p.mapping.joins.joins)))
    p.set("tools.gcode")
    return m, p
def of_mapping(p):
    st = p.mapping.get_status(0.)
    return [st[name] for name in ('enabled', 'gcode_to_tool', 'joins', 'kept',
                                  'kept_id', 'kept_tools', 'kept_joins')]

def test_delayed_print_tools(m):
    sd_dir = m.sd.sdcard_dirname
    with open(os.path.join(sd_dir, "tools.gcode"), "w") as f:
        f.write("T0\nG1 X20\n")
    printed = lambda m: (m.gcode.ran == ["T0", "G1 X20"]
                         and m.stats.state == 'complete')
    mine = [(2, [(2, 3)])]
    # Nobody else keeps any; somebody maps for another print
    m, p = later_with_tools(sd_dir)
    p.run(OTHER)
    p.fire()
    check(printed(m) and m.picks == mine, "its own tools: %s, %s"
          % (m.picks, p.ran))
    # No [indx_tool_mapping]: nothing was kept, and it starts
    m, p = later_with_tools(sd_dir, mapping=False)
    p.fire()
    check(printed(m) and "DROP" not in "".join(p.ran),
          "without a tool mapping: %s" % (p.ran,))
    # What became of its tools while it waited
    for became, then in (
            ("replaced", OTHER + "\nINDX_TOOL_MAPPING KEEP=1 ID=77"),
            ("replaced, and mapped again", OTHER + "\nINDX_TOOL_MAPPING KEEP=1"
             " ID=77\nM863 M P5 L0\nM863 E1\nM864 J A5 B6"),
            ("dropped", "INDX_TOOL_MAPPING DROP=1"),
            ("dropped, and mapped again",
             "INDX_TOOL_MAPPING DROP=1\n" + OTHER),
            ("used", "INDX_TOOL_MAPPING RESTORE=1")):
        for asks in ("no", "before", "after"):
            m, p = later_with_tools(sd_dir)
            what = "%s, asks: %s" % (became, asks)
            if asks == "before":
                m.stats.job_count += 1
                p.tc.current_job()
                p.fire()
                check(p.status[p.MACRO].asking, "%s: %s" % (what, p.ran))
            p.run(then)
            before = of_mapping(p)
            if asks == "after":
                # (no question about the plate for a print that can't start)
                m.stats.job_count += 1
            if asks == "before":
                del p.ran[:]
                p.run("_PRINT_AFTER_CLEAR")
                m.reactor.run()
            else:
                p.fire()
            said = "\n".join(p.ran)
            if asks == "after":
                # (that print took what was mapped along)
                before = before[3:]
            check(not m.gcode.ran and m.stats.state == 'standby'
                  and "TYPE=error" in said and "wasn't started" in said
                  and "tool mapping was replaced or dropped" in said
                  and "schedule" in said and "prompt_begin" not in said,
                  "%s: ran %s, %s, picks %s"
                  % (what, m.gcode.ran, said, m.picks))
            check(of_mapping(p)[-len(before):] == before,
                  "%s: %s, was %s" % (what, of_mapping(p), before))
            check(not p.status[p.MACRO].file and not p.status[p.MACRO].asking,
                  "%s: it still waits" % (what,))
    # Canceled, or not started for another reason: that takes its own tools
    # along, and nobody else's
    def cancel(m, p):
        p.run("PRINT_AFTER CANCEL=1")
    def in_a_print(m, p):
        m.stats.state = 'printing'
        p.fire()
        m.stats.state = 'standby'
    def hands_on(m, p):
        m.printer.objects["gcode_macro LOAD_FILAMENT"] = FakeStatus(
            waiting=True)
        p.fire()
    def screws(m, p):
        p.variables['calibrate_screws'] = 1
        p.fire()
    for end in (cancel, in_a_print, hands_on, screws):
        m, p = later_with_tools(sd_dir)
        end(m, p)
        check(of_mapping(p)[3:] == [False, None, None, None]
              and not m.gcode.ran, "%s: %s, ran %s"
              % (end.__name__, of_mapping(p), m.gcode.ran))
        m, p = later_with_tools(sd_dir)
        p.run(OTHER + "\nINDX_TOOL_MAPPING KEEP=1 ID=77")
        before = of_mapping(p)
        end(m, p)
        check(of_mapping(p) == before and before[4] == 77
              and not m.gcode.ran, "%s, with the tools of another one: %s"
              % (end.__name__, of_mapping(p)))
        # (nothing waits any more)
        p.run("PRINT_AFTER CANCEL=1")
        check(of_mapping(p) == before, "canceled again: %s" % (of_mapping(p),))
    # Nothing was ever set: what somebody keeps is not dropped
    m = Machine(sd_dir)
    p = Later(m, host_changer(m))
    p.add_mapping()
    p.run(OTHER + "\nINDX_TOOL_MAPPING KEEP=1 ID=0\nPRINT_AFTER CANCEL=1")
    check(of_mapping(p)[3:5] == [True, 0], "PRINT_AFTER CANCEL=1 with no"
          " print: %s" % (of_mapping(p),))
    # Another delayed print in its place: that one's tools
    m, p = later_with_tools(sd_dir)
    p.run(OTHER)
    p.set("tools.gcode")
    check(of_mapping(p)[4] == p.status[p.MACRO].id == 2, "the second one's: %s"
          % (of_mapping(p),))
    p.fire()
    check(printed(m) and m.picks == [(1, [])], "the second one: %s, %s"
          % (m.picks, p.ran))
    # The file is gone: its tools go with it, and what is mapped stays
    m, p = later_with_tools(sd_dir)
    p.run(OTHER)
    now = of_mapping(p)[:3]
    os.remove(os.path.join(sd_dir, "tools.gcode"))
    logging.disable(logging.CRITICAL)
    msg = refused(p.fire)
    logging.disable(logging.NOTSET)
    check(msg is not None and of_mapping(p) == now + [False, None, None, None]
          and not m.gcode.ran, "the file is gone: '%s', %s"
          % (msg, of_mapping(p)))

# (#504) Its time has come, and a macro of somebody in place of
# SDCARD_PRINT_FILE starts no print, with an error or with a message: its tools
# are nobody's then, and what was mapped stays.  One that fails after the print
# has begun changes nothing about that print's tools
def test_delayed_print_not_begun(m):
    sd_dir = m.sd.sdcard_dirname
    write_file(sd_dir, "tools.gcode", "T0\nG1 X20\n")
    write_file(sd_dir, "next.gcode", "T0\nG1 X30\n")
    says = 'RESPOND TYPE=error MSG="Plate not ready"'
    fails = '{action_raise_error("Plate not ready")}'
    base = "BASE_SDCARD_PRINT_FILE {rawparams}"
    for what, script, starts in (
            ("only says so", says, False), ("nothing at all", "", False),
            ("waits, and says so", "M190 S60\n" + says, False),
            ("fails", fails, False),
            ("starts", base, True), ("waits, and starts", "M190 S60\n" + base,
                                     True),
            ("says so after the start", base + "\n" + says, True),
            ("fails after the start", base + "\nNOSUCH", True)):
        m, p = later_with_tools(sd_dir)
        p.run(OTHER)
        now = of_mapping(p)[:3]
        p.add_start_macro(script, lambda: None)
        def nosuch(p):
            raise m.gcode.error("Unknown command")
        p.on["NOSUCH"] = nosuch
        jobs = m.stats.job_count
        logging.disable(logging.CRITICAL)
        try:
            p.fire()
        except Exception as e:
            check("fails" in what, "%s: %r" % (what, e))
        logging.disable(logging.NOTSET)
        m.reactor.run()
        ran = ["T0", "G1 X20"] if starts else []
        check(m.gcode.ran == ran and m.stats.job_count == jobs + starts
              and m.picks == [(2, [(2, 3)])] * starts,
              "a macro that %s: ran %s, picks %s" % (what, m.gcode.ran,
                                                     m.picks))
        if starts:
            continue
        check(of_mapping(p) == now + [False, None, None, None],
              "a macro that %s: %s, was %s" % (what, of_mapping(p), now))
        # The next print is somebody else's
        p.on["SDCARD_PRINT_FILE"] = p.on["BASE_SDCARD_PRINT_FILE"]
        p.run('SDCARD_PRINT_FILE FILENAME="next.gcode"')
        m.reactor.run()
        check(m.gcode.ran == ["T0", "G1 X30"] and m.picks == [(1, [])],
              "a macro that %s, the next print: ran %s, picks %s"
              % (what, m.gcode.ran, m.picks))

# A screen sets a print and its tools in one script, in which it can't know the
# number yet: its KEEP=1 has none (Dockside, Start later)
def test_set_by_a_screen(m):
    sd_dir = m.sd.sdcard_dirname
    with open(os.path.join(sd_dir, "tools.gcode"), "w") as f:
        f.write("T0\nG1 X20\n")
    reset = "M863 R\nM864 R"
    keep = "\nINDX_TOOL_MAPPING KEEP=1\n"
    for what, tools, wanted in (
            ("as sliced", reset + keep, [(0, [])]),
            ("with tools that were chosen", reset + "\n" + MINE + keep + reset,
             [(2, [(2, 3)])])):
        def scheduled():
            m, p = later_with_tools(sd_dir)
            p.run("PRINT_AFTER CANCEL=1")
            # (what another screen had left)
            p.run(OTHER)
            p.run('PRINT_AFTER FILE="tools.gcode" MINUTES=60\n' + tools)
            check(of_mapping(p)[:3] == [False, list(range(8)), []]
                  and of_mapping(p)[4] == p.status[p.MACRO].id == 2,
                  "%s: %s" % (what, of_mapping(p)))
            return m, p
        for asks in (False, True):
            m, p = scheduled()
            m.stats.job_count += asks
            p.run(OTHER)
            p.fire()
            if asks:
                check(p.status[p.MACRO].asking and not m.gcode.ran,
                      "%s, another print since: %s" % (what, p.ran))
                p.run("_PRINT_AFTER_CLEAR")
                m.reactor.run()
            check(m.gcode.ran == ["T0", "G1 X20"] and m.picks == wanted
                  and m.stats.state == 'complete', "%s, asks %s: ran %s, picks"
                  " %s, %s" % (what, asks, m.gcode.ran, m.picks, p.ran))
        # Canceled: they go with it
        m, p = scheduled()
        p.run("PRINT_AFTER CANCEL=1")
        check(of_mapping(p)[3:] == [False, None, None, None],
              "%s, canceled: %s" % (what, of_mapping(p)))
        # Another number, or dropped and kept again: those of something else
        for other in ("KEEP=1 ID=77", "DROP=1" + keep.rstrip()):
            m, p = scheduled()
            p.run(OTHER + "\nINDX_TOOL_MAPPING " + other)
            before = of_mapping(p)
            p.fire()
            check(not m.gcode.ran and of_mapping(p) == before
                  and "wasn't started" in "\n".join(p.ran), "%s, %s: ran %s, %s"
                  % (what, other, m.gcode.ran, p.ran))

# (#483) A delayed print is one of the very file that it was set for: one
# whose name differs only in upper and lower case is another file.  (These
# tests need a disk that tells the two apart, as Linux has it.)
def write_file(sd_dir, name, text):
    os.makedirs(os.path.dirname(os.path.join(sd_dir, name)), exist_ok=True)
    with open(os.path.join(sd_dir, name), "w") as f:
        f.write(text)

def test_delayed_print_file(m):
    sd_dir = os.path.join(m.sd.sdcard_dirname, "delayed")
    def machine(mapping):
        m = Machine(sd_dir)
        m.printer.objects['print_stats'] = m.stats
        p = Later(m, host_changer(m))
        if mapping:
            p.add_mapping()
            p.run(MINE)
        return m, p
    # Its time has come, or somebody says that the plate is clear
    def start(m, p, asks):
        if asks:
            m.stats.job_count += 1
            p.fire()
            check(p.status[p.MACRO].asking, "no question: %s" % (p.ran,))
        def run():
            if not asks:
                p.fire()
            p.run("_PRINT_AFTER_CLEAR")
            m.reactor.run()
        return run if asks else p.fire
    logging.disable(logging.CRITICAL)
    for name, twin in (("later.gcode", "LATER.GCODE"),
                       ("/later.gcode", "Later.gcode"),
                       ("sub/later.gcode", "Sub/later.gcode")):
        for mapping in (False, True):
            for asks in (False, True):
                what = "%s, mapping %s, asks %s" % (name, mapping, asks)
                path = name.lstrip("/")
                write_file(sd_dir, path, "G1 X20\n")
                write_file(sd_dir, twin, "G1 X230\n")
                # Both are there
                m, p = machine(mapping)
                p.set(name)
                start(m, p, asks)()
                check(m.gcode.ran == ["G1 X20"] and m.stats.filename == path
                      and m.stats.state == 'complete',
                      "%s: ran %s" % (what, m.gcode.ran))
                # Its file goes away while it waits, or while it asks
                for late in ((False, True) if asks else (False,)):
                    write_file(sd_dir, path, "G1 X20\n")
                    m, p = machine(mapping)
                    p.set(name)
                    if late:
                        run = start(m, p, asks)
                    else:
                        # (it does not even ask, below)
                        m.stats.job_count += asks
                        run = p.fire
                    os.remove(os.path.join(sd_dir, path))
                    msg = refused(run)
                    check(msg is not None and name in msg and twin in msg
                          and not m.gcode.ran and m.stats.state == 'standby',
                          "%s, its file is gone: '%s', ran %s"
                          % (what, msg, m.gcode.ran))
                    check(not p.status[p.MACRO].file and (
                              not mapping or not of_mapping(p)[3]),
                          "%s: something of it is still there" % (what,))
                # That name can't be set either, and what waits still does
                write_file(sd_dir, twin, "G1 X230\n")
                m, p = machine(mapping)
                p.set(twin)
                before = dict(p.status[p.MACRO])
                msg = refused(p.set, name)
                check(msg is not None and name in msg and twin in msg
                      and before == dict(p.status[p.MACRO]),
                      "%s, set for a file that is not there: '%s'"
                      % (what, msg))
                os.remove(os.path.join(sd_dir, twin))
    # A file that was uploaded again under that name is the one that prints
    write_file(sd_dir, "later.gcode", "G1 X20\n")
    m, p = machine(True)
    p.set("later.gcode")
    write_file(sd_dir, "new", "G1 X30\n")
    os.replace(os.path.join(sd_dir, "new"),
               os.path.join(sd_dir, "later.gcode"))
    p.fire()
    check(m.gcode.ran == ["G1 X30"], "a new version: ran %s" % (m.gcode.ran,))
    # A link that leads nowhere by then is no file
    write_file(sd_dir, "target.gcode", "G1 X40\n")
    os.symlink("target.gcode", os.path.join(sd_dir, "link.gcode"))
    write_file(sd_dir, "LINK.gcode", "G1 X230\n")
    m, p = machine(True)
    p.set("link.gcode")
    os.remove(os.path.join(sd_dir, "target.gcode"))
    msg = refused(p.fire)
    check(msg is not None and "LINK.gcode" in msg and not m.gcode.ran,
          "a link: '%s', ran %s" % (msg, m.gcode.ran))
    logging.disable(logging.NOTSET)
    # A backslash would not come through the variable as it is
    write_file(sd_dir, "a\\x41.gcode", "G1 X50\n")
    write_file(sd_dir, "aA.gcode", "G1 X230\n")
    m, p = machine(False)
    try:
        p.set("a\\x41.gcode")
    except harness.Refused as e:
        check("backslash" in str(e) and not p.ran, "a backslash: %s" % (e,))
    else:
        p.fire()
        check(False, "a name with a backslash ran %s" % (m.gcode.ran,))

# What keeps a delayed print from starting is known before anything is done
# for it: nobody is asked to clear the plate, it is not said to start, and a
# failed print stays loaded.  One message says that it was not started, and
# why; its tools go, and what somebody has mapped stays
def test_delayed_print_declined(m):
    sd_dir = os.path.join(m.sd.sdcard_dirname, "declined")
    path = os.path.join(sd_dir, "later.gcode")
    def gone(m):
        os.remove(path)
    def only_similar(m):
        os.rename(path, os.path.join(sd_dir, "LATER.gcode"))
    def more_loads(m):
        m.printer.objects["gcode_macro _FILAMENT_QUEUE"] = FakeStatus(
            loads=["TOOL=1 FILAMENT=PLA"])
    def being_stopped(m):
        stop = m.printer.objects['soft_cancel'] = FakeStatus()
        stop.aborting = True
    logging.disable(logging.CRITICAL)
    for begin, said in (
            (gone, "can't open the file later.gcode. Check"),
            (only_similar, "has LATER.gcode, but upper and lower case"),
            (more_loads, "a load of several tools is waiting"),
            (being_stopped, "still being stopped (Soft abort)")):
        for mapping in (False, True):
            for failed in (False, True):
                for asks in ("no", "not yet", "asked", "asked, one since"):
                    what = "%s, mapping %s, failed print %s, asks: %s" % (
                        begin.__name__, mapping, failed, asks)
                    write_file(sd_dir, "later.gcode", "G1 X20\n")
                    write_file(sd_dir, "bad.gcode", "FAIL\n")
                    write_file(sd_dir, "good.gcode", "G1 X2\n")
                    m = Machine(sd_dir)
                    m.printer.objects['print_stats'] = m.stats
                    p = Later(m, host_changer(m))
                    if mapping:
                        p.add_mapping()
                        p.run(MINE)
                    other = "bad.gcode" if failed else "good.gcode"
                    if asks == "no":
                        m.start(other)
                    p.set("later.gcode")
                    if asks != "no":
                        m.start(other)
                    button = None
                    if asks.startswith("asked"):
                        p.fire()
                        button = re.search(r"_PRINT_AFTER_CLEAR ID=\d+ JOBS="
                                           r"\d+", "\n".join(p.ran)).group()
                    if asks == "asked, one since":
                        m.stats.job_count += 1
                    if mapping:
                        # (the mapping of a print ends with it)
                        p.tc.current_job()
                        p.run(OTHER)
                    begin(m)
                    before = sd_state(m), mapping and of_mapping(p)[:3]
                    del m.gcode.ran[:]
                    if button is None:
                        msg = refused(p.fire)
                    else:
                        del p.ran[:]
                        msg = refused(p.run, button)
                        m.reactor.run()
                    out = "\n".join(p.ran)
                    check(msg is not None and said in msg and msg.startswith(
                              "The delayed print of later.gcode wasn't"
                              " started. "), "%s: '%s'" % (what, msg))
                    check("prompt_begin" not in out and "clear?" not in out
                          and "clear now" not in out and "Starting" not in out
                          and "error" not in out and not m.gcode.ran,
                          "%s: %s, ran %s"
                          % (what, out, m.gcode.ran))
                    after = sd_state(m), mapping and of_mapping(p)[:3]
                    check(after == before, "%s: %s, was %s"
                          % (what, after, before))
                    st = p.status[p.MACRO]
                    check(not st.file and not st.asking and (
                              not mapping or of_mapping(p)[3:]
                              == [False, None, None, None]),
                          "%s: something of it is still there: %s"
                          % (what, st))
                    twin = os.path.join(sd_dir, "LATER.gcode")
                    if os.path.exists(twin):
                        os.remove(twin)
    logging.disable(logging.NOTSET)

# A macro in place of SDCARD_PRINT_FILE may wait before it starts the file,
# and that may go away meanwhile: the name still means that file, as long as
# the start of the delayed print runs, whatever is loaded before it (#515)
def test_checked_name(m):
    sd_dir = os.path.join(m.sd.sdcard_dirname, "checked")
    def machine(mapping=False):
        write_file(sd_dir, "sub/later.gcode", "G1 X20\n")
        write_file(sd_dir, "sub/LATER.GCODE", "G1 X230\n")
        write_file(sd_dir, "later.gcode", "G1 X20\n")
        write_file(sd_dir, "LATER.GCODE", "G1 X230\n")
        write_file(sd_dir, "other.gcode", "G1 X9\n")
        m = Machine(sd_dir)
        m.printer.objects['print_stats'] = m.stats
        p = Later(m, host_changer(m))
        if mapping:
            p.add_mapping()
            p.run(MINE)
        return m, p
    logging.disable(logging.CRITICAL)
    for name, script in (
            ("later.gcode", "M190 S60\nBASE_SDCARD_PRINT_FILE {rawparams}"),
            ("/later.gcode", "M190 S60\nM23 {params.FILENAME}\nM24"),
            ("later.gcode", "M23 other.gcode\nM190 S60\n"
             "M23 {params.FILENAME}\nM24"),
            ("later.gcode", "M190 S60\nM23 other.gcode\n"
             "M23 {params.FILENAME|upper}\nM24"),
            ("sub/later.gcode", "M23 other.gcode\nM190 S60\nM23 other.gcode\n"
             "BASE_SDCARD_PRINT_FILE {rawparams}"),
            ("sub/later.gcode",
             "M190 S60\nBASE_SDCARD_PRINT_FILE {rawparams}")):
        path = os.path.join(sd_dir, name.lstrip("/"))
        for mapping in (False, True):
            for asks in (False, True):
                for goes in (False, True):
                    what = "%s, mapping %s, asks %s, goes %s" % (
                        name, mapping, asks, goes)
                    m, p = machine(mapping)
                    p.add_start_macro(
                        script, lambda: goes and os.remove(path))
                    p.set(name)
                    if asks:
                        m.stats.job_count += 1
                        p.fire()
                    if mapping:
                        p.run(OTHER)
                        before = of_mapping(p)[:3]
                    msg = refused(*([p.run, "_PRINT_AFTER_CLEAR"] if asks
                                    else [p.fire]))
                    m.reactor.run()
                    check("M190 S60" in p.ran, "%s: %s" % (what, p.ran))
                    if not goes:
                        check(msg is None and m.gcode.ran == ["G1 X20"],
                              "%s: '%s', ran %s" % (what, msg, m.gcode.ran))
                        continue
                    check(msg is not None and name.lstrip("/") in msg
                          and "LATER.GCODE, but upper and lower" in msg
                          and not m.gcode.ran and m.sd.current_file is None
                          and m.stats.filename == "", "%s: '%s', ran %s (%s)"
                          % (what, msg, m.gcode.ran, m.stats.filename))
                    check(not mapping or of_mapping(p)
                          == before + [False, None, None, None],
                          "%s: %s" % (what, mapping and of_mapping(p)))
    # That is for this start alone: a name in other capitals is taken as always
    # while the delayed print waits, and after it, also after a refused one
    def send(p, command):
        msg = refused(p.run, command)
        p.m.reactor.run()
        return msg
    for command in ('SDCARD_PRINT_FILE FILENAME="later.gcode"',
                    "M23 later.gcode"):
        for then in ("nothing", "fired"):
            what = "%s, %s" % (command, then)
            m, p = machine()
            p.set("later.gcode")
            os.remove(os.path.join(sd_dir, "later.gcode"))
            if then == "fired":
                msg = refused(p.fire)
                check(msg is not None and "later.gcode. The" in msg
                      and "has LATER.GCODE" in msg
                      and m.sd.current_file is None and not m.gcode.ran,
                      "%s: '%s', ran %s" % (what, msg, m.gcode.ran))
            msg = send(p, command)
            check(msg is None and m.stats.filename == "LATER.GCODE",
                  "%s, the next one: '%s', %s" % (what, msg, m.stats.filename))
    # A name that was refused is none that was taken
    m, p = machine()
    os.remove(os.path.join(sd_dir, "later.gcode"))
    check(refused(p.set, "later.gcode") is not None
          and send(p, "M23 later.gcode") is None
          and m.stats.filename == "LATER.GCODE", "after a refused one: %s"
          % (m.stats.filename,))
    # (M23 has no files of folders, checked or not)
    m, p = machine()
    p.set("sub/later.gcode")
    check(send(p, "M23 sub/later.gcode") is not None
          and m.sd.current_file is None, "M23 of a folder")
    logging.disable(logging.NOTSET)

# M23 and SDCARD_PRINT_FILE: a name in capitals, as old hosts send it, means
# the one file that differs only in that.  With several it means none, and
# what is told is the file that is really there (#483)
def test_name_in_capitals(m):
    sd_dir = m.sd.sdcard_dirname = os.path.join(m.sd.sdcard_dirname, "case")
    write_file(sd_dir, "Part.gcode", "G1 X20\n")
    write_file(sd_dir, "Sub/Part.gcode", "G1 X30\n")
    logging.disable(logging.CRITICAL)
    def send(command, name):
        del m.gcode.ran[:], m.gcode.responses[:]
        if command == "M23":
            msg = refused(m.sd.cmd_M23, m.gcmd(raw=name))
            if msg is None:
                m.sd.cmd_M24(m.gcmd())
        else:
            msg = refused(m.sd.cmd_SDCARD_PRINT_FILE, m.gcmd(FILENAME=name))
        m.reactor.run()
        return msg
    for command, name, real, line in (
            ("M23", "Part.gcode", "Part.gcode", "G1 X20"),
            ("M23", "PART.GCODE", "Part.gcode", "G1 X20"),
            ("M23", "/part.gcode", "Part.gcode", "G1 X20"),
            ("SDCARD_PRINT_FILE", "PART.GCODE", "Part.gcode", "G1 X20"),
            ("SDCARD_PRINT_FILE", "/SUB/PART.GCODE", "Sub/Part.gcode",
             "G1 X30")):
        msg = send(command, name)
        check(msg is None and m.gcode.ran == [line]
              and "File opened:%s Size:7" % (real,) in m.gcode.responses
              and m.stats.filename == real, "%s %s: '%s', ran %s, told %s, %s"
              % (command, name, msg, m.gcode.ran, m.gcode.responses,
                 m.stats.filename))
    write_file(sd_dir, "PART.gcode", "G1 X230\n")
    write_file(sd_dir, "sub/part.gcode", "G1 X230\n")
    for command, name, names in (
            ("M23", "part.gcode", ("PART.gcode", "Part.gcode")),
            ("SDCARD_PRINT_FILE", "PART.GCODE", ("PART.gcode", "Part.gcode")),
            ("SDCARD_PRINT_FILE", "SUB/PART.GCODE",
             ("Sub/Part.gcode", "sub/part.gcode"))):
        msg = send(command, name)
        check(msg is not None and name in msg
              and all([other in msg for other in names])
              and not m.gcode.ran and m.sd.current_file is None
              and m.stats.filename == "", "%s %s of several: '%s', ran %s"
              % (command, name, msg, m.gcode.ran))
    # ... but one that has that very name
    for command, name, line in (("M23", "PART.gcode", "G1 X230"),
                                ("SDCARD_PRINT_FILE", "Part.gcode", "G1 X20")):
        check(send(command, name) is None and m.gcode.ran == [line]
              and m.stats.filename == name, "%s %s: ran %s"
              % (command, name, m.gcode.ran))
    logging.disable(logging.NOTSET)

# The macros of a print (Mainsail's PAUSE and RESUME, client.cfg, M600 of
# filament.cfg, idle_timeout.cfg) run by the stand-in of
# calibration_buttons_test.py, against the pause_resume and the virtual
# sdcard of a Machine.  What is no macro is written down, and changes what
# the macros read: the heaters, the motors, the waste bin.
Coord = collections.namedtuple('Coord', ('x', 'y', 'z', 'e'))
MACRO_FILES = [harness.macros_test.MAINSAIL_CFG] + [
    os.path.join(harness.macros_test.MACRO_DIR, name)
    for name in ("client.cfg", "filament.cfg", "idle_timeout.cfg")]

class Macros(harness.Printer):
    def __init__(self, m):
        self.m = m
        # (the print job of the tool changer: that of the file)
        self.job = indx_toolchanger.PrintJob(lambda *params: None)
        harness.Printer.__init__(self, configs=MACRO_FILES, on={
            "PAUSE_BASE": lambda p: m.pr.cmd_PAUSE(m.gcmd()),
            "RESUME_BASE": self._resume, "M24.1": self._m24,
            "_SDCARD_CHECK_RESUME":
                lambda p: m.sd.cmd__SDCARD_CHECK_RESUME(m.gcmd()),
            "M104": self._heat, "M109": self._heat,
            "TURN_OFF_HEATERS": self._off, "M84": self._motors_off,
            "G12": self._cleaner, "INDX_CLEAN_NOZZLE": self._for_probing,
            "G1": self._move})
        Status = harness.Status
        self.status.update({
            'toolhead': Status(homed_axes="xyz", extruder="extruder",
                               axis_maximum=Coord(250., 220., 270., 0.)),
            'extruder': Status(target=215., can_extrude=True),
            'heater_bed': Status(target=60.),
            'bed_mesh': Status(profile_name=""),
            'gcode_move': Status(position=Coord(80., 90., 5., 0.),
                                 homing_origin=Coord(0., 0., 0., 0.),
                                 gcode_position=Coord(80., 90., 5., 0.),
                                 absolute_coordinates=True,
                                 absolute_extrude=False),
            'indx_toolchanger': Status(tool=0, tool_count=8, state="ready"),
            'indx_nozzle_cleaner': Status(in_cleaner=False,
                                          probing_temp=None),
            'indx_model': Status(bed_center=[125., 105.],
                                 pause_park=[125., 190.]),
            'filaments': Status(known=True, nozzle=215.),
            'indx_auto_retract': Status(retracted=[None] * 8,
                                        auto=[False] * 8),
            'idle_timeout': Status(state="Ready"),
            'configfile': Status(settings={
                'extruder': {'min_extrude_temp': 170.},
                'pause_resume': {'recover_velocity': 50.},
                'idle_timeout': {'timeout': 600.},
                'printer': {'kinematics': "corexy"}})})
        self.configure_client()
    # The [gcode_macro _CLIENT_VARIABLE] of the configuration, with these
    # changes of printer.cfg.  (klippy's status has the values as text, and
    # the names in lower case.)
    def configure_client(self, **changes):
        parser = harness.macros_test.read(MACRO_FILES[1])
        name = "gcode_macro _CLIENT_VARIABLE"
        conf = dict(parser.items(name))
        conf.update(changes)
        self.status['configfile']['settings'][name.lower()] = conf
        self.status[name].update({
            option[len("variable_"):]: float(value)
            for option, value in changes.items()})
    # (what the macros read of the Machine, as it is at each command)
    def _command(self, line):
        Status = harness.Status
        self.status['pause_resume'] = Status(self.m.pr.get_status(0.))
        self.status['print_stats'] = Status(
            self.m.stats.get_status(self.m.reactor.monotonic()))
        extruder = self.status['extruder']
        extruder['can_extrude'] = extruder.target >= 170.
        self.job.update(self._find_job)
        self.status['indx_toolchanger'].update(
            job=self.job.number, job_state=self.job.state)
        harness.Printer._command(self, line)
    def _find_job(self):
        stats = self.m.stats
        if stats.state in ("printing", "paused"):
            return ("file", stats.job_count), stats.state, stats.job_count
        return None, "none", stats.job_count
    def _resume(self, p):
        velocity = re.search(r'VELOCITY=(\S+)', self.ran[-1]).group(1)
        self.m.pr.cmd_RESUME(self.m.gcmd(VELOCITY=velocity))
    def _m24(self, p):
        self.m.sd.cmd_M24(self.m.gcmd())
    def _heat(self, p):
        self.status['extruder']['target'] = float(
            re.search(r'S(\S+)', self.ran[-1]).group(1))
    def _off(self, p):
        self.status['extruder']['target'] = 0.
        self.status['heater_bed']['target'] = 0.
    def _motors_off(self, p):
        self.status['toolhead']['homed_axes'] = ""
    def _cleaner(self, p):
        if self.ran[-1] in ("G12 S90", "G12 S91"):
            self.status['indx_nozzle_cleaner'].update(
                in_cleaner=self.ran[-1] == "G12 S90", probing_temp=None)
    # (INDX_CLEAN_NOZZLE FOR_PROBING=1 ends outside the cleaner)
    def _for_probing(self, p):
        self.status['extruder']['target'] = 150.
        self.status['indx_nozzle_cleaner'].update(in_cleaner=False,
                                                  probing_temp=150.)
    # (klippy refuses an extrusion with a cold nozzle, and the print stops)
    def _move(self, p):
        check(" E" not in self.ran[-1]
              or self.status['extruder'].target >= 170.,
              "a cold extrusion: %s" % (self.ran,))
    # Nothing has happened for the timeout
    def idle(self):
        self.status['idle_timeout']['state'] = "Idle"
        del self.ran[:]
        self.run("[IDLE_TIMEOUT]")
        self.status['idle_timeout']['state'] = "Ready"
        return [l for l in self.ran if not l.startswith("RESPOND")]

# A file that pauses itself with M25, as a print that is paused from the
# console does
def start_m25(m):
    m.gcode.on_line = lambda script: (
        script == "M25" and m.sd.cmd_M25(m.gcmd()))
    m.start("m25.gcode")
    m.gcode.on_line = None
    check(m.stats.state == 'paused' and not m.pr.is_paused
          and not m.sd.is_active() and m.gcode.ran[-2:] == ["G1 X5", "M25"],
          "M25 in a print: %s, %s" % (m.stats.state, m.gcode.ran))
    del m.gcode.ran[:], m.gcode.responses[:]

# The rest of that file ran once, and the print is over
def ran_rest(m, what, before=()):
    ran = [r for r in m.gcode.ran if r != "SAVE_GCODE_STATE NAME=PAUSE_STATE"]
    check(ran == list(before) + ["G1 X80 Y90"] and m.stats.state == 'complete'
          and not m.pr.is_paused and not m.sd.is_active(),
          "%s: ran %s, %s" % (what, m.gcode.ran, m.stats.state))

def test_m600_after_m25(m):
    # (#221) The filament change in a print that M25 paused: its PAUSE is
    # the print's.  M24 does not start the file in the change, and the end
    # of the change brings the head back and goes on with it, once.
    p = Macros(m)
    start_m25(m)
    p.run("M600")
    check(p.status["gcode_macro M600"].step == "unloaded"
          and m.pr.is_paused and m.pr.sd_paused
          and "PAUSE_BASE" in p.ran and "action:paused" not in
          m.gcode.responses, "M600 after M25: %s, %s, %s"
          % (p.status["gcode_macro M600"].step, m.pr.get_status(0.),
             m.gcode.responses))
    for step in ("_PRINT_CHANGE_LOAD", "_PRINT_CHANGE_RESUME"):
        msg = refused(p.run, "M24")
        m.reactor.run()
        check(msg is not None and "RESUME" in msg
              and "G1 X80 Y90" not in m.gcode.ran
              and m.stats.state == 'paused', "M24 in the change: %s, %s"
              % (msg, m.gcode.ran))
        # (as its button sends it: with the pause of the change, #227)
        p.run("%s PAUSE=%d" % (step, p.status["gcode_macro M600"].pause))
    m.reactor.run()
    ran_rest(m, "the end of the change", [
        "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000"])
    check(p.ran[-1] == "RESUME_BASE VELOCITY=50.0", "the change ended with"
          " %s" % (p.ran[-3:],))
    # Nothing more after that
    del m.gcode.ran[:]
    p.run("M24")
    m.reactor.run()
    check(not m.gcode.ran and m.stats.state == 'complete', "M24 after the"
          " print: %s" % (m.gcode.ran,))

def test_pause_after_m25(m):
    # The same with PAUSE and RESUME of pause_resume, also while the PAUSE
    # that was asked for has not run yet (a sensor)
    start_m25(m)
    m.pr.send_pause_command()
    check(m.pr.sd_paused and refused(m.sd.cmd_M24, m.gcmd()) is not None,
          "M24 before the PAUSE")
    m.pr.cmd_PAUSE(m.gcmd())
    check(refused(m.sd.cmd_M24, m.gcmd()) is not None, "M24 after the PAUSE")
    m.reactor.run()
    check(m.stats.state == 'paused' and "action:paused"
          not in m.gcode.responses, "PAUSE after M25: %s, %s"
          % (m.stats.state, m.gcode.responses))
    m.pr.cmd_RESUME(m.gcmd())
    m.reactor.run()
    ran_rest(m, "RESUME", [
        "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000"])
    check("action:resumed" not in m.gcode.responses, "a host was told")
    # ... and CANCEL_PRINT of such a pause cancels the print
    start_m25(m)
    m.pr.cmd_PAUSE(m.gcmd())
    m.cancel()
    check(m.stats.state == 'cancelled' and m.sd.current_file is None
          and not m.pr.is_paused, "CANCEL_PRINT: %s" % (m.stats.state,))
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    check("G1 X80 Y90" not in m.gcode.ran, "M24 after the cancel")

def test_host_pause(m):
    # A print that a host streams is paused by the host, also while a file
    # is loaded that is not printed (selected, finished, failed)
    def host(what):
        del m.gcode.responses[:], m.gcode.ran[:]
        m.pr.cmd_PAUSE(m.gcmd())
        check(m.pr.is_paused and not m.pr.sd_paused
              and m.gcode.responses == ["action:paused"]
              and not m.pr.is_sd_paused(),
              "PAUSE of a host's print %s: %s" % (what, m.gcode.responses))
        m.pr.cmd_RESUME(m.gcmd())
        m.reactor.run()
        check("action:resumed" in m.gcode.responses and not m.pr.is_paused
              and not [r for r in m.gcode.ran if r.startswith("G1")],
              "RESUME of a host's print %s: %s, ran %s"
              % (what, m.gcode.responses, m.gcode.ran))
    host("without a file")
    m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
    host("with a file that is selected")
    m.start("good.gcode")
    host("after a print")
    m.cancel()
    m.start("bad.gcode")
    host("after a failed print")

def test_idle_timeout(m):
    # (#240) A print that is paused, by PAUSE or by M25, keeps the bed and
    # the motors when nothing happens for long; only the nozzle goes off,
    # and is heated again before the print goes on
    p = Macros(m)
    def kept(what, ran, resume):
        check(ran == ["SET_GCODE_VARIABLE MACRO=%s VARIABLE=%s" % (
                  resume, "idle_state VALUE=True" if resume == "RESUME"
                  else "temp VALUE=215.0")] + ran[1:]
              and ran[-1] == "M104 S0" and "TURN_OFF_HEATERS" not in ran
              and "M84" not in ran
              and p.status['heater_bed'].target == 60.
              and p.status['toolhead'].homed_axes == "xyz"
              and p.status['extruder'].target == 0., "the idle timeout %s:"
              " %s" % (what, ran))
    # PAUSE (Mainsail's), and RESUME
    m.gcode.on_line = lambda script: script == "G1 X5" and p.run("PAUSE")
    m.start("m25.gcode")
    m.gcode.on_line = None
    check(m.pr.is_paused and m.stats.state == 'paused', "PAUSE")
    kept("after PAUSE", p.idle(), "RESUME")
    del m.gcode.ran[:], p.ran[:]
    check(refused(p.run, "M24") is not None and "M109" not in str(p.ran),
          "M24 after PAUSE: %s" % (p.ran,))
    p.run("RESUME")
    m.reactor.run()
    check("M109 S215.0" in p.ran, "RESUME heated %s" % (p.ran,))
    ran_rest(m, "RESUME after the idle timeout", [
        "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000",
        "M25"])
    # M25, and M24; also after a second timeout, which finds the nozzle off
    for count in (1, 2):
        start_m25(m)
        kept("after M25", p.idle(), "M24")
        if count == 2:
            ran = p.idle()
            check(ran == ["M104 S0"]
                  and p.status["gcode_macro M24"].temp == 215.,
                  "the second timeout: %s, %s"
                  % (ran, p.status["gcode_macro M24"]))
        del p.ran[:]
        p.run("M24")
        m.reactor.run()
        heat = [l for l in p.ran if l.startswith(("M10", "M24"))]
        check(heat == ["M109 S215.0", "M24.1"]
              and p.status["gcode_macro M24"].temp == 0, "M24 after the idle"
              " timeout: %s" % (p.ran,))
        ran_rest(m, "M24 after the idle timeout")
    # M25 and M24 without a timeout, of another print, and after a PAUSE
    # (M600) since: nothing is heated
    start_m25(m)
    p.idle()
    m.cancel()
    start_m25(m)
    p.status['extruder']['target'] = 215.
    del p.ran[:]
    p.run("M24")
    m.reactor.run()
    check(p.ran == ["M24.1"], "M24 of another print: %s" % (p.ran,))
    ran_rest(m, "M24 of another print")
    start_m25(m)
    p.idle()
    m.pr.cmd_PAUSE(m.gcmd())
    p.run("M109 S215")
    p.run("RESUME")
    m.gcode.on_line = lambda script: (
        script == "G1 X80 Y90" and m.sd.cmd_M25(m.gcmd()))
    m.reactor.run()
    m.gcode.on_line = None
    del p.ran[:]
    p.run("M24")
    m.reactor.run()
    check(p.ran == ["M24.1"] and m.stats.state == 'complete',
          "M24 after a PAUSE: %s, %s" % (p.ran, m.stats.state))
    # Without a paused print: the heaters and the motors off
    for what in ("after the print", "after a cancel", "with nothing"):
        if what == "after a cancel":
            start_m25(m)
            m.cancel()
        elif what == "with nothing":
            m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
        p.status['extruder']['target'] = 215.
        p.status['heater_bed']['target'] = 60.
        p.status['toolhead']['homed_axes'] = "xyz"
        ran = p.idle()
        check(ran == ["TURN_OFF_HEATERS", "M84"]
              and p.status['heater_bed'].target == 0.
              and p.status['toolhead'].homed_axes == "", "idle %s (%s): %s"
              % (what, m.stats.state, ran))

def test_heatbreak_fan(m):
    # The fan of the heat break stops in a print ([indx_heatbreak_fan] of
    # machine-common.cfg runs its script; when, is tested in
    # stuck_filament_test.py): the print is paused and the nozzle goes off,
    # not the bed.  RESUME heats it again before the print goes on.
    p = Macros(m)
    def stalls(target):
        p.status['extruder']['target'] = target
        del p.ran[:]
        m.gcode.on_line = lambda script: (
            script == "G1 X5" and p.run("_HEATBREAK_FAN_STALLED"))
        m.start("m25.gcode")
        m.gcode.on_line = None
        del m.gcode.ran[:]
        check(m.pr.is_paused and m.stats.state == 'paused'
              and p.status['extruder'].target == 0.
              and p.status['heater_bed'].target == 60.
              and p.status['toolhead'].homed_axes == "xyz"
              and p.ran[-1].endswith("action:prompt_show\""),
              "a fan that has stopped: %s, ran %s" % (m.stats.state, p.ran))
        ran = [l for l in p.ran if l.startswith(("M10", "PAUSE"))]
        del p.ran[:]
        return ran
    # (also when nothing happens for long: the idle timeout changes nothing
    # in that)
    for idle in (False, True):
        check(stalls(215.) == ["PAUSE_BASE", "M104 S0"], "the heater")
        if idle:
            p.idle()
        check(refused(p.run, "M24") is not None, "M24 in the pause")
        del p.ran[:]
        p.run("RESUME")
        m.reactor.run()
        heat = [l for l in p.ran if l.startswith(("M10", "RESUME"))]
        check(heat == ["M109 S215.0", "RESUME_BASE VELOCITY=50.0"]
              and p.status['extruder'].target == 215.,
              "RESUME after it: %s" % (p.ran,))
        ran_rest(m, "RESUME after it", [
            "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000",
            "M25"])
    # A nozzle that was hot and not heated: nothing to switch off, and
    # RESUME tells to heat it, as always.  (The client's macro says so when
    # the nozzle is too cold by then, _RESUME_AT_BIN when it is still hot)
    check(stalls(0.) == ["PAUSE_BASE"], "a nozzle that is off")
    msg = None
    try:
        p.run("RESUME")
    except harness.Refused as e:
        msg = str(e)
    check(("at least 170 C" in str(msg) or "not hot enough" in str(p.ran))
          and "RESUME_BASE" not in str(p.ran) and m.pr.is_paused,
          "RESUME with the nozzle off: %s, ran %s" % (msg, p.ran))
    m.cancel()

def test_pause_after_m25_idle(m):
    # (#258) After M25 and the idle timeout the nozzle is off, and what it
    # was set to is noted in M24.  A PAUSE in that pause (M600, or PAUSE)
    # goes on at that temperature, also after a second timeout in it, and
    # the change of M600 runs at it, not at that of [filaments].
    p = Macros(m)
    p.status['filaments'] = harness.Status(known=False, nozzle=0.)
    resume = lambda: p.status["gcode_macro RESUME"]
    heated = []
    def note():
        heated.extend([l for l in p.ran if l.startswith(("M104", "M109"))])
        del p.ran[:]
    for path, timeouts, temp in (("M600", 2, 215.), ("PAUSE", 2, 215.),
                                 ("M600", 1, 250.), ("PAUSE", 1, 250.)):
        what = "%s after M25 and %d timeouts at %d C" % (path, timeouts,
                                                          temp)
        del heated[:]
        p.status['extruder']['target'] = temp
        start_m25(m)
        p.idle()
        check(p.status['extruder'].target == 0.
              and p.status["gcode_macro M24"].temp == temp,
              "%s: the timeout noted %s" % (what, p.status["gcode_macro M24"]))
        del p.ran[:]
        if path == "M600":
            p.run("M600")
            change = p.status["gcode_macro M600"]
            pause = change.pause
            check(change.temp == temp, "%s: the change is made at %s C"
                  % (what, change.temp))
            p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (pause,))
        else:
            p.run("PAUSE")
        last = resume().last_extruder_temp
        check(last['restore'] and last['temp'] == temp and resume().idle_state,
              "%s: RESUME restores %s, idle_state %s"
              % (what, last, resume().idle_state))
        note()
        if timeouts == 2:
            p.idle()
            del p.ran[:]
        if path == "M600":
            p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (pause,))
        else:
            p.run("RESUME")
        m.reactor.run()
        note()
        check(heated and set(heated) == set(["M109 S%.1f" % (temp,)])
              and p.status['extruder'].target == temp,
              "%s: heated %s, the print went on at %s C"
              % (what, heated, p.status['extruder'].target))
        ran_rest(m, what, [
            "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000"])
    # M600 finds the note itself, also with a user_pause_macro of its own
    client = p.status["gcode_macro _CLIENT_VARIABLE"]
    client['user_pause_macro'] = ""
    start_m25(m)
    p.idle()
    p.run("M600")
    check(p.status["gcode_macro M600"].temp == 250., "M600 without"
          " _PAUSE_AT_BIN: %s C" % (p.status["gcode_macro M600"].temp,))
    m.cancel()
    client['user_pause_macro'] = "_PAUSE_AT_BIN"
    # The note of a print that was cancelled is not that of a host's print
    # after it
    p.status['extruder']['target'] = 215.
    start_m25(m)
    p.idle()
    m.cancel()
    p.status['extruder']['target'] = 200.
    p.run("PAUSE")
    check(resume().last_extruder_temp['temp'] == 200.
          and not resume().idle_state and "action:paused" in
          m.gcode.responses, "PAUSE of a host after a cancelled print: %s,"
          " idle_state %s" % (resume().last_extruder_temp,
                              resume().idle_state))
    p.run("RESUME")
    check(not m.pr.is_paused and p.status['extruder'].target == 200.,
          "RESUME of the host's print")

def test_resume_cold(m):
    # (#258) A print does not go on with the nozzle off: RESUME after a
    # timeout "restores" what the nozzle was set to at the PAUSE, and that
    # was 0 here (switched off by hand after M25).  The client's macro says
    # so once the nozzle is cold, else _RESUME_AT_BIN
    p = Macros(m)
    start_m25(m)
    p.run("M104 S0")
    p.run("PAUSE")
    # (the timeout says what is to be done: nothing if the print had no tool)
    for tool, says in ((-1, "still on. RESUME continues the print."),
                       (0, "still on. Heat the nozzle to the print's temp")):
        m.pr.print_tool = (tool, None)
        p.idle()
        said = "\n".join(p.ran)
        check(says in said and "RESUME will heat" not in said,
              "the timeout with tool %d: %s" % (tool, p.ran))
    del p.ran[:]
    msg = None
    try:
        p.run("RESUME")
    except harness.Refused as e:
        msg = str(e)
    m.reactor.run()
    check(("at least 170 C" in str(msg) or "not hot enough" in str(p.ran))
          and "RESUME_BASE" not in str(p.ran) and m.pr.is_paused
          and "G1 X80 Y90" not in m.gcode.ran and m.stats.state == 'paused',
          "RESUME with the nozzle off: '%s', ran %s" % (msg, p.ran))
    # ... and goes on once it is heated
    p.run("M109 S215")
    p.run("RESUME")
    m.reactor.run()
    ran_rest(m, "RESUME after the nozzle was heated", [
        "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000"])
    # ... with the first RESUME, if it is heated before that: it stays as it
    # was set.  (As after a nozzle that the head has lost: it is off when the
    # print is paused, and somebody comes after the timeout)
    for timeouts in (1, 2):
        start_m25(m)
        p.run("M104 S0")
        p.run("PAUSE")
        for i in range(timeouts):
            p.idle()
            p.run("M109 S203")
        del p.ran[:]
        p.run("RESUME")
        m.reactor.run()
        check(p.status['extruder'].target == 203. and not m.pr.is_paused
              and not [l for l in p.ran if l.startswith("M10")],
              "RESUME of a nozzle that was heated after %d timeouts: %s"
              % (timeouts, p.ran))
        ran_rest(m, "RESUME of a nozzle that was heated", [
            "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000"])

# The start of a print as coreone/slicer has it.  Each of its lines that
# heats or cleans is run as the macros of the stand-in see it.
START = """M104 S100
M190 S60
INDX_CLEAN_NOZZLE FOR_PROBING=1
INDX_RETRACT_FOR_PROBING
BED_MESH_CALIBRATE
G4 P1
M104 S215
G1 X7
G1 X80 Y90
"""
# Run that print, and do something after one of its lines (as PAUSE does
# when it had to wait for that line).  layers: whether it tells them
def run_start(m, p, at, func, layers=True):
    seen = m.seen = {}
    def on_line(line):
        if line.startswith(("M104", "INDX_CLEAN_NOZZLE")):
            p.run(line)
        if line == "G1 X7" and layers:
            m.stats.info_current_layer = 1
        seen[line] = p.status['extruder'].target
        if line == at:
            m.gcode.on_line = follow
            func()
    # (what comes after it is only looked at)
    def follow(line):
        m.gcode.on_line = None
        try:
            on_line(line)
        finally:
            m.gcode.on_line = follow
    m.gcode.on_line = on_line
    m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
    if layers:
        real = m.stats.note_start
        def note_start():
            m.stats.info_total_layer, m.stats.info_current_layer = 3, 0
            m.stats.note_start = real
            real()
        m.stats.note_start = note_start
    p.status['extruder']['target'] = 0.
    p.status['indx_nozzle_cleaner'].update(in_cleaner=False,
                                           probing_temp=None)
    p.status["gcode_macro RESUME"]['idle_state'] = False
    m.start("start.gcode")

# The buttons of a filament change, with an idle timeout before each
def change_filament(p, idle, refused_resume=False):
    p.run("M600")
    check(p.status["gcode_macro M600"].temp == 215., "the change is made at"
          " %s C" % (p.status["gcode_macro M600"].temp,))
    for step in ("LOAD", "PURGE", "RESUME"):
        if idle:
            ran = list(p.ran)
            p.idle()
            p.ran[:0] = ran
        if refused_resume:
            # (somebody presses RESUME on another screen meanwhile)
            try:
                p.run("RESUME")
            except harness.Refused as e:
                check("filament change isn't finished" in str(e), str(e))
            else:
                check(False, "RESUME in the change: %s" % (p.ran,))
        p.run("_PRINT_CHANGE_%s PAUSE=%d" % (
            step, p.status["gcode_macro M600"].pause))

def pause_again(p):
    try:
        p.run("PAUSE")
    except harness.Refused as e:
        check("already paused" in str(e), str(e))
    else:
        check(False, "PAUSE in a pause: %s" % (p.ran,))

# A print that is paused while its bed heats up or is about to be measured
# has its nozzle at 100 or 150 C.  It goes on at that temperature: by
# RESUME, which refused it, and after M600, which left the nozzle hot and
# not wiped for the mesh (2026-12-25).
def test_pause_before_first_layer(m):
    p = Macros(m)
    clean = "INDX_CLEAN_NOZZLE FOR_PROBING=1"
    ways = {
        "RESUME": lambda: p.run("RESUME"),
        "RESUME after a timeout": lambda: (p.idle(), p.run("RESUME")),
        "PAUSE again and RESUME": lambda: (
            pause_again(p), p.run("RESUME")),
        "RESUME of a nozzle heated by hand": lambda: (
            p.run("M109 S230"), p.run("RESUME")),
        "RESUME of a nozzle turned off by hand": lambda: (
            p.run("M104 S0"), p.run("RESUME")),
        "M600": lambda: change_filament(p, False),
        "M600 with timeouts": lambda: change_filament(p, True),
        "M600 and RESUME in it": lambda: change_filament(p, False, True),
        "M600 with both": lambda: change_filament(p, True, True)}
    places = (("M190 S60", True, 100.), (clean, True, 150.),
              (clean, False, 150.), ("BED_MESH_CALIBRATE", True, 150.),
              ("BED_MESH_CALIBRATE", False, 150.))
    for at, layers, temp in places:
        for how in ("PAUSE", "M25 and PAUSE", "M25, a timeout and PAUSE"):
            for way, func in ways.items():
                what = "%s at %s, layers told: %s, then %s" % (how, at, layers,
                                                               way)
                def pause():
                    if how != "PAUSE":
                        m.sd.cmd_M25(m.gcmd())
                    else:
                        p.run("PAUSE")
                run_start(m, p, at, pause, layers)
                check(m.stats.state == 'paused', "%s: %s" % (
                    what, m.stats.state))
                if how != "PAUSE":
                    if "timeout" in how:
                        p.idle()
                    p.run("PAUSE")
                check(p.status["gcode_macro _PAUSE_AT_BIN"].low is True,
                      "%s: %s" % (what, p.status["gcode_macro"
                                                 " _PAUSE_AT_BIN"]))
                del p.ran[:]
                func()
                resumed = [l for l in p.ran if l.startswith("RESUME_BASE")]
                check(len(resumed) == 1 and not m.pr.is_paused
                      and p.status['extruder'].target == temp,
                      "%s: went on at %s C, ran %s"
                      % (what, p.status['extruder'].target, p.ran))
                # (wiped and cooled by the cleaner's own way, once)
                check(p.ran.count(clean) == (1 if "M600" in way else 0),
                      "%s: %s" % (what, p.ran))
                if "M600" in way:
                    after = p.ran[p.ran.index(clean):]
                    check(not [l for l in after if " E" in l
                               or l.startswith(("M104", "M109"))
                               and l != "M109 S%s" % (temp,)],
                          "%s: after the cleaning %s" % (what, after))
                m.reactor.run()
                check(m.stats.state == 'complete'
                      and m.seen["BED_MESH_CALIBRATE"] == 150.
                      and m.seen["G1 X7"] == 215., "%s: the print %s, %s"
                      % (what, m.stats.state, m.seen))
    # The next pause of the same print (its next purge fed nothing either)
    # is one like any other: no cleaning for a probe, and the filament back
    # as far as it was
    run_start(m, p, clean, lambda: p.run("PAUSE"))
    change_filament(p, False)
    m.gcode.on_line = None
    def on_line(line):
        if line.startswith("M104"):
            p.run(line)
        if line == "G1 X7":
            p.run("PAUSE")
    m.gcode.on_line = on_line
    m.stats.info_current_layer = 0
    m.reactor.run()
    m.gcode.on_line = None
    check(m.stats.state == 'paused'
          and p.status["gcode_macro _PAUSE_AT_BIN"].low is False,
          "the second pause: %s" % (p.status["gcode_macro _PAUSE_AT_BIN"],))
    del p.ran[:]
    change_filament(p, False)
    check(clean not in p.ran and "G1 E-1.0 F2100" in p.ran
          and p.status['extruder'].target == 215. and not m.pr.is_paused,
          "the change of the second pause: %s" % (p.ran,))
    m.reactor.run()
    check(m.stats.state == 'complete', "the end: %s" % (m.stats.state,))

# Mainsail's RESUME refuses while the runout_sensor of _CLIENT_VARIABLE sees
# no filament, and has then used up what lets it go on with a cold nozzle.
# With filament in the sensor the next one goes on (pull request 429)
def test_pause_before_first_layer_runout(m):
    p = Macros(m)
    watch = "UPDATE_DELAYED_GCODE ID=_PAUSE_LOW_WATCH DURATION=1"
    # (the delayed g-code, whether it has set the time of its next run)
    def watched():
        del p.ran[:]
        p.run("DELAYED__PAUSE_LOW_WATCH")
        return watch in p.ran
    p.macros["DELAYED__PAUSE_LOW_WATCH"] = p.macros["DELAYED _PAUSE_LOW_WATCH"]
    client = p.status["gcode_macro _CLIENT_VARIABLE"]
    clean = "INDX_CLEAN_NOZZLE FOR_PROBING=1"
    # Without such a sensor nothing is looked at
    run_start(m, p, clean, lambda: p.run("PAUSE"))
    check(watch not in p.ran, "no runout_sensor: %s" % (p.ran,))
    p.run("RESUME")
    m.reactor.run()
    client['runout_sensor'] = "filament_switch_sensor extra"
    sensor = harness.Status(enabled=True, filament_detected=False)
    p.status[client.runout_sensor] = sensor
    for at, temp in (("M190 S60", 100.), (clean, 150.)):
        for refused_first in (0, 1, 3):
            what = "%s, %d refused" % (at, refused_first)
            del p.ran[:]
            run_start(m, p, at, lambda: p.run("PAUSE"))
            check(watch in p.ran, "%s: %s" % (what, p.ran))
            sensor['filament_detected'] = False
            for i in range(refused_first):
                del p.ran[:]
                p.run("RESUME")
                check(m.pr.is_paused and "no filament" in str(p.ran)
                      and "not hot enough" not in str(p.ran),
                      "%s, RESUME %d: %s" % (what, i, p.ran))
                check(watched(), "%s: %s" % (what, p.ran))
            sensor['filament_detected'] = True
            del p.ran[:]
            p.run("RESUME")
            check(not m.pr.is_paused and p.status['extruder'].target == temp,
                  "%s: %s" % (what, p.ran))
            # (and the print that goes on is not looked at any more)
            check(not watched() and not p.ran, "%s: %s" % (what, p.ran))
            m.reactor.run()
            check(m.stats.state == 'complete', "%s: %s"
                  % (what, m.stats.state))
    # It has its turn after the RESUME that runs, which has taken the state
    # back by then: nothing is left of it for the next pause, or the next
    # print (#486)
    run_start(m, p, "M190 S60", lambda: p.run("PAUSE"))
    resume = p.status["gcode_macro RESUME"]
    resume['idle_state'] = False
    script = p.env.from_string(p.macros["DELAYED _PAUSE_LOW_WATCH"]).render(
        printer=p.status)
    resume['idle_state'] = True
    p.run("RESUME")
    check(not m.pr.is_paused and not resume.idle_state, "a RESUME: %s"
          % (p.ran,))
    del p.ran[:]
    p.run(script)
    check(not resume.idle_state and watch not in p.ran,
          "a look that waited for a RESUME: %s" % (p.ran,))
    m.reactor.run()
    # A pause after the first layer has begun is none of these
    run_start(m, p, "G1 X7", lambda: p.run("PAUSE"))
    check(not watched() and not p.ran
          and not p.status["gcode_macro RESUME"].idle_state,
          "a pause later in the print: %s" % (p.ran,))
    p.run("RESUME")
    m.reactor.run()

# ... but a nozzle that is off is refused before the first layer as well,
# and one that somebody has set too cold is refused after it (#258)
def test_pause_too_cold(m):
    p = Macros(m)
    # (line of the pause, what the nozzle is set to by hand, layers told,
    # the layer, what the cleaner has set it to for a probing before)
    for at, temp, layers, layer, probing in (
            ("M190 S60", 0., True, 0, None),
            ("INDX_CLEAN_NOZZLE FOR_PROBING=1", 0., True, 0, 150.),
            ("M190 S60", 100., False, None, None),
            ("G1 X7", 100., True, 1, None), ("G1 X7", 150., True, 2, None),
            ("G1 X7", 0., True, 1, 150.), ("G1 X7", 140., True, 1, 150.),
            ("G1 X7", 150., False, None, None)):
        for idle in (False, True):
            what = "%s C at %s, layer %s, timeout: %s" % (temp, at, layer,
                                                          idle)
            def pause():
                m.stats.info_current_layer = layer
                p.run("M104 S%s" % (temp,))
                p.status['indx_nozzle_cleaner']['probing_temp'] = probing
                p.run("PAUSE")
            run_start(m, p, at, pause, layers)
            check(p.status["gcode_macro _PAUSE_AT_BIN"].low is False,
                  "%s: %s" % (what, p.status["gcode_macro _PAUSE_AT_BIN"]))
            if idle:
                p.idle()
            del p.ran[:]
            msg = None
            try:
                p.run("RESUME")
            except harness.Refused as e:
                msg = str(e)
            check("RESUME_BASE" not in str(p.ran) and m.pr.is_paused
                  and ("at least 170 C" in msg if msg is not None
                       else "not hot enough" in str(p.ran)),
                  "%s: %s, %s" % (what, msg, p.ran))
            # (heated, it goes on, and so it does after M600: at the
            # temperature of the filament)
            if idle:
                p.run("M109 S215")
                p.run("RESUME")
            else:
                change_filament(p, False)
            check(not m.pr.is_paused and p.status['extruder'].target == 215.,
                  "%s, heated: %s" % (what, p.ran))
            m.reactor.run()
            check(m.stats.state == 'complete', "%s: %s"
                  % (what, m.stats.state))

# (#259) An SD print that was paused and then cancelled, or whose pause
# was cleared, leaves nothing behind that keeps a later CANCEL_PRINT of a
# host's print from telling the host: that of the console, that of a
# critical chamber, and that of SOFT_ABORT
def sd_pause(m, how):
    pause = lambda script: script == "G1 X2" and m.pr.cmd_PAUSE(m.gcmd())
    if how == "M25 and PAUSE":
        start_m25(m)
        m.pr.cmd_PAUSE(m.gcmd())
        m.cancel()
        return
    m.gcode.on_line = pause
    m.start("good.gcode")
    m.gcode.on_line = None
    check(m.pr.sd_paused and m.stats.state == 'paused', "%s" % (how,))
    if how == "CLEAR_PAUSE":
        m.pr.cmd_CLEAR_PAUSE(m.gcmd())
        m.sd.cmd_M24(m.gcmd())
        m.reactor.run()
        check(m.stats.state == 'complete', "M24 after CLEAR_PAUSE")
    else:
        m.cancel()

def chamber_cancel(printer, guard, tc):
    gcode = printer.objects['gcode']
    del gcode.said[:], gcode.ran[:]
    # (what the last check of the stream saw)
    tc._start_host_print(False)
    printer.objects['idle_timeout'].status['state'] = "Printing"
    printer.objects['heaters'].heaters['extruder'].set_temp(220.)
    printer.objects['temperature_sensor chamber'].temp = 67.
    guard._step(0.)
    check(guard.state == "critical" and gcode.ran.count("CANCEL_PRINT") == 1,
          "a critical chamber: %s, ran %s" % (guard.state, gcode.ran))
    return [s for s in gcode.said if s.startswith("action:")]

def soft_abort_cancel(m):
    class Gcode:
        def __init__(self):
            self.ran, self.said = [], []
            self.ready_gcode_handlers = {'CANCEL_PRINT': None}
        def respond_info(self, msg, log=True):
            self.said.append(msg)
        def get_mutex(self):
            return contextlib.nullcontext()
        def run_script_in_mutex(self, script):
            self.ran.append(script)
            if script == "CANCEL_PRINT":
                m.pr.cmd_CANCEL_PRINT(self)
    am = abort_test.Machine()
    gcode = am.cancel.gcode = Gcode()
    idle = chamber_test.FakeStatus(state="Printing")
    am.printer.objects.update({'print_stats': m.stats, 'idle_timeout': idle,
                               'pause_resume': m.pr})
    tc = object.__new__(indx_toolchanger.IndxToolchanger)
    tc.printer, tc.reactor = am.printer, am.reactor
    # (what the last check of the stream saw)
    tc._init_stream()
    tc._start_host_print(False)
    am.printer.objects['indx_toolchanger'] = tc
    am.cancel._do_abort("webhook")
    idle.status['state'] = "Ready"
    callbacks, am.reactor.callbacks = am.reactor.callbacks, []
    for callback in callbacks:
        callback(am.reactor.now)
    check(gcode.ran == ["CANCEL_PRINT"], "SOFT_ABORT ran %s" % (gcode.ran,))
    return [s for s in gcode.said if s.startswith("action:")]

def test_host_cancel_after_sd_pause(m):
    for by in ("CANCEL_PRINT", "chamber", "SOFT_ABORT"):
        for how in ("PAUSE", "M25 and PAUSE", "CLEAR_PAUSE"):
            m = Machine(m.sd.sdcard_dirname)
            if by == "chamber":
                printer, guard, tc = chamber_test.host_machine()
                pr = printer.objects['pause_resume']
                pr.printer, pr.v_sd, pr.recover_velocity = (
                    m.printer, m.sd, 50.)
                m.pr = m.printer.objects['pause_resume'] = pr
            sd_pause(m, how)
            state = m.stats.state
            check(not m.pr.is_paused, "paused after %s" % (how,))
            if by == "CANCEL_PRINT":
                del m.gcode.responses[:]
                m.cancel()
                told = m.gcode.responses
            elif by == "chamber":
                told = chamber_cancel(printer, guard, tc)
            else:
                told = soft_abort_cancel(m)
            check(told == ["action:cancel"] and m.stats.state == state,
                  "%s of a host's print after an SD print with %s: told"
                  " %s, the SD print is '%s' (was '%s')"
                  % (by, how, told, m.stats.state, state))

# (#273) A print that a host streams, with the INDX tool changer that
# knows of it: no SD print starts on top of it or in its pause, by
# SDCARD_PRINT_FILE or by M24 of a file selected before, and the same
# file starts after it.  A host that hands its print to the SD card
# (OctoPrint's Print from SD: its start script, then M23 and M24 on the
# pseudo-terminal) starts it, and goes on with it after its pause.
class FakeStatus:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return dict(self.status)

# (the moves that were read, those that ran, and whether a line of the
# pseudo-terminal runs)
class FakeGcodeIO:
    # (what the host has sent already)
    waiting_lines = ()
    def get_waiting_lines(self):
        return list(self.waiting_lines)
    moves_read = moves_run = 0
    is_dispatching = in_command = False
    def cancel_lines(self, until=()):
        self.waiting_lines = ()
    def run_sent_lines(self):
        pass

def host_changer(m):
    objects = m.printer.objects
    objects['gcode_io'] = FakeGcodeIO()
    objects['idle_timeout'] = FakeStatus(state="Ready")
    objects['toolhead'] = FakeStatus(homed_axes="xyz")
    tc = object.__new__(indx_toolchanger.IndxToolchanger)
    tc.printer, tc.reactor, tc.gcode = m.printer, m.reactor, m.gcode
    tc.calibrating = None
    # (tool 0 is in the head, see also put_tool)
    tc.tool, tc.verified, tc.unknown_nozzle = 0, True, False
    tc.lost_tool = tc.notice = tc.tool_mapping = None
    tc.last_change = {'id': 0, 'completed': False}
    tc._init_stream()
    objects['indx_toolchanger'] = tc
    return tc

def host_print(m, tc, state):
    tc.cmd_HOST_PRINT(m.gcmd(STATE=state))

# A HOST_PRINT that is refused: the host is told to stop, and no print
# has begun or gone on
def host_refused(m, tc, state, told, what, *words):
    before = tc.current_job(), tc.host_prints, sd_state(m)
    del m.gcode.responses[:]
    try:
        host_print(m, tc, state)
    except CommandError as e:
        check(all(word in str(e) for word in words), "HOST_PRINT STATE=%s %s:"
              " %s" % (state, what, e))
    else:
        check(False, "HOST_PRINT STATE=%s %s was taken" % (state, what))
    check(m.gcode.responses == ["action:" + told]
          and before == (tc.current_job(), tc.host_prints, sd_state(m)),
          "HOST_PRINT STATE=%s %s: told %s, %s" % (
              state, what, m.gcode.responses, tc.current_job()))

# What a start that is refused leaves alone: the job, the file that is
# selected, and the pause
def sd_state(m):
    return (m.stats.state, m.stats.filename, m.stats.job_count,
            m.sd.current_file, m.sd.file_position, m.sd.file_size,
            m.printer.events.count("virtual_sdcard:reset_file"),
            m.pr.is_paused, m.pr.sd_paused, m.pr.pause_command_sent,
            m.pr.pause_count)

# A start that is refused: nothing is loaded, reset or run
def sd_refused(m, func, what, *words):
    before = sd_state(m)
    del m.gcode.ran[:]
    msg = refused(func, m.gcmd(FILENAME="good.gcode"))
    m.reactor.run()
    check(msg is not None and all([w in msg for w in words])
          and not m.gcode.ran and not m.sd.is_active()
          and sd_state(m) == before,
          "%s: '%s', ran %s, %s, was %s"
          % (what, msg, m.gcode.ran, sd_state(m), before))

def test_host_print_sd_start(m):
    tc = host_changer(m)
    gcode_io = m.printer.objects['gcode_io']
    idle = m.printer.objects['idle_timeout']
    # A print that its host announced, not yet moving
    host_print(m, tc, "start")
    check(tc.print_or_pause() and m.stats.state == 'standby', "host print")
    sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE, "SDCARD_PRINT_FILE in a host's"
               " print", "streamed by a host", "running")
    # ... and moving: also from its pseudo-terminal
    idle.status['state'] = "Printing"
    gcode_io.moves_read += 30
    gcode_io.is_dispatching = True
    sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE, "SDCARD_PRINT_FILE in a host's"
               " print from its terminal", "running")
    gcode_io.is_dispatching = False
    # In its pause (M600: PAUSE, and the host's pause script)
    m.pr.cmd_PAUSE(m.gcmd())
    idle.status['state'] = "Ready"
    host_print(m, tc, "pause")
    sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE, "SDCARD_PRINT_FILE in a host's"
               " pause", "paused")
    check(m.pr.is_paused and not m.pr.sd_paused, "the host's pause is kept")
    m.pr.cmd_CLEAR_PAUSE(m.gcmd())
    host_print(m, tc, "end")
    # The same file after the end
    m.start("good.gcode")
    check(m.gcode.ran == ["G1 X2", "G1 X3"] and m.stats.state == 'complete',
          "the file after the host's print: %s, %s"
          % (m.gcode.ran, m.stats.state))
    # A print seen only by its moves, which ends with the motors off
    idle.status['state'] = "Printing"
    gcode_io.moves_read += 30
    sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE, "SDCARD_PRINT_FILE in a host's"
               " streamed print", "running")
    idle.status['state'] = "Ready"
    m.printer.objects['toolhead'].status['homed_axes'] = ""
    m.start("good.gcode")
    check(m.stats.state == 'complete'
          and tc.current_job(fresh=False)[2] == "none",
          "the file after the motors went off: %s" % (m.stats.state,))
    m.printer.objects['toolhead'].status['homed_axes'] = "xyz"

def test_host_print_m24(m):
    tc = host_changer(m)
    gcode_io = m.printer.objects['gcode_io']
    # A file selected before the host's print, and M24 in that print: from
    # the API, and from the host once it has moved
    m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
    host_print(m, tc, "start")
    sd_refused(m, m.sd.cmd_M24, "M24 of the API in a host's print",
               "running")
    gcode_io.moves_read += 1
    gcode_io.moves_run += 1
    gcode_io.is_dispatching = True
    sd_refused(m, m.sd.cmd_M24, "M24 of the host after a move", "running")
    host_print(m, tc, "pause")
    sd_refused(m, m.sd.cmd_M24, "M24 in the host's pause", "paused")
    gcode_io.is_dispatching = False
    host_print(m, tc, "end")
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    check(m.gcode.ran == ["G1 X2", "G1 X3"] and m.stats.state == 'complete',
          "M24 after the host's print: %s, %s" % (m.gcode.ran, m.stats.state))
    # An SD print that M25 paused goes on with M24, with the tool changer
    start_m25(m)
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    ran_rest(m, "M24 after M25 with the tool changer")

def test_host_hands_print_to_sd(m):
    # OctoPrint's Print from SD with the scripts of INDX.md: HOST_PRINT
    # STATE=start, M23, M24; M25 and STATE=pause; STATE=resume and M24;
    # STATE=end.  All of it on its pseudo-terminal.
    tc = host_changer(m)
    gcode_io = m.printer.objects['gcode_io']
    gcode_io.is_dispatching = True
    host_print(m, tc, "start")
    m.sd.cmd_M23(m.gcmd(raw="m25.gcode"))
    m.gcode.on_line = lambda script: (
        script == "M25" and m.sd.cmd_M25(m.gcmd()))
    msg = refused(m.sd.cmd_M24, m.gcmd())
    m.reactor.run()
    m.gcode.on_line = None
    check(msg is None and m.gcode.ran == ["G1 X5", "M25"]
          and m.stats.state == 'paused', "the host's M24 of its SD print:"
          " '%s', ran %s, %s" % (msg, m.gcode.ran, m.stats.state))
    host_print(m, tc, "pause")
    sd_refused(m, m.sd.cmd_M24, "M24 before the host's resume", "paused")
    host_print(m, tc, "resume")
    del m.gcode.ran[:]
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    ran_rest(m, "the host's M24 after its resume")
    host_print(m, tc, "end")
    check(tc.current_job(fresh=False)[2] == "none",
          "the host's print after its end")

# The same with the input handler of klippy (klippy/gcode.py), which
# reads a block of lines before it runs them, and runs them holding the
# mutex of the g-code: what a command of the API waits for
class PtyMutex:
    # (what runs while the API holds the mutex: before the input gets it)
    on_wait = None
    def __enter__(self):
        on_wait, self.on_wait = self.on_wait, None
        if on_wait is not None:
            on_wait()
    def __exit__(self, *args):
        pass

class PtyDispatch:
    script_depth = 0
    def __init__(self, m, tc):
        self.m, self.tc = m, tc
        self.mutex = PtyMutex()
        self.errors = []
    def get_mutex(self):
        return self.mutex
    def register_output_handler(self, callback):
        pass
    def get_command_name(self, line):
        return (line.split() + [""])[0].upper()
    def _process_commands(self, lines, need_ack=True):
        m = self.m
        for line in lines:
            words = line.split(None, 1) + [""]
            cmd, rest = words[0].upper(), words[1]
            try:
                if cmd == "HOST_PRINT":
                    self.tc.cmd_HOST_PRINT(m.gcmd(STATE=rest.split("=")[1]))
                elif cmd == "M23":
                    m.sd.cmd_M23(m.gcmd(raw=rest))
                elif cmd == "M24":
                    m.sd.cmd_M24(m.gcmd())
            except CommandError as e:
                self.errors.append("%s: %s" % (cmd, e))

class PtyPrinter:
    def __init__(self, gcode, fd):
        self.gcode, self.fd = gcode, fd
    def lookup_object(self, name, default=None):
        return self.gcode if name == 'gcode' else default
    def get_start_args(self):
        return {'gcode_fd': self.fd}
    def get_reactor(self):
        return self
    def register_fd(self, fd, callback):
        return callback
    def unregister_fd(self, handle):
        pass
    def register_event_handler(self, event, callback):
        pass

def test_host_hands_print_on_pty(m):
    tc = host_changer(m)
    dispatch = PtyDispatch(m, tc)
    rfd, wfd = os.pipe()
    try:
        io = klippy_gcode.GCodeIO(PtyPrinter(dispatch, rfd))
        m.printer.objects['gcode_io'] = io
        def send(data):
            del dispatch.errors[:]
            os.write(wfd, data.encode())
            io._process_data(0.)
            m.reactor.run()
        # OctoPrint's Print from SD
        send("HOST_PRINT STATE=start\nM23 good.gcode\nM24\n")
        check(not dispatch.errors and m.gcode.ran == ["G1 X2", "G1 X3"]
              and m.stats.state == 'complete', "Print from SD on the"
              " pseudo-terminal: %s, ran %s" % (dispatch.errors, m.gcode.ran))
        send("HOST_PRINT STATE=end\n")
        # A move read in the same block as the start and the M24 has run
        # before the M24
        del m.gcode.ran[:]
        m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
        send("HOST_PRINT STATE=start\nG1 X10\nM24\n")
        check(len(dispatch.errors) == 1 and "running" in dispatch.errors[0]
              and not m.gcode.ran and not m.sd.is_active(), "M24 after a"
              " move in the same block: %s, ran %s"
              % (dispatch.errors, m.gcode.ran))
        send("HOST_PRINT STATE=end\n")
        # An M24 of the API while a line of the host waits for the mutex
        send("HOST_PRINT STATE=start\n")
        msgs = []
        dispatch.mutex.on_wait = lambda: msgs.append(
            refused(m.sd.cmd_M24, m.gcmd()))
        send("M105\n")
        check(len(msgs) == 1 and msgs[0] is not None and "running" in msgs[0]
              and not m.gcode.ran and not m.sd.is_active(), "M24 of the API"
              " while the host's M105 waits: %s, ran %s" % (msgs, m.gcode.ran))
        send("HOST_PRINT STATE=end\n")
        m.sd.cmd_M24(m.gcmd())
        m.reactor.run()
        check(m.gcode.ran == ["G1 X2", "G1 X3"], "M24 after the end")
    finally:
        os.close(rfd)
        os.close(wfd)

# (#296) While klipper holds a pause no new print starts: the place that
# RESUME goes back to is that of another one, and somebody may handle the
# filament.  Not with M24 either, which says how to end such a pause and
# not to resume a print that is gone.
def hold_pause(m, tc, how):
    if how == "PAUSE at idle":
        m.pr.cmd_PAUSE(m.gcmd())
    elif how == "a PAUSE that was asked for":
        # (a runout in a host's print: the PAUSE itself comes later)
        m.pr.send_pause_command()
    elif how == "a host's print that is over":
        host_print(m, tc, "start")
        m.pr.cmd_PAUSE(m.gcmd())
        host_print(m, tc, "end")
        check(tc.pause_without_print(), "no pause left of a host's print")
    else:
        m.gcode.on_line = lambda script: (
            script == "G1 X2" and m.pr.cmd_PAUSE(m.gcmd()))
        m.start("good.gcode")
        m.gcode.on_line = None
        m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
        check(m.pr.is_sd_paused() and m.stats.state == 'standby',
              "SDCARD_RESET_FILE of a paused print")

def test_pause_sd_start(m):
    sd_dir = m.sd.sdcard_dirname
    good = ["G1 X2", "G1 X3"]
    for how in ("PAUSE at idle", "a PAUSE that was asked for",
                "a host's print that is over", "an SD print that was reset"):
        for end in ("CANCEL_PRINT", "CLEAR_PAUSE"):
            m = Machine(sd_dir)
            tc = host_changer(m)
            hold_pause(m, tc, how)
            words = ("Klipper is paused", "CANCEL_PRINT", "CLEAR_PAUSE")
            what = " with %s" % (how,)
            sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE,
                       "SDCARD_PRINT_FILE" + what, *words)
            # (selected only: that moves nothing)
            m.sd.cmd_M23(m.gcmd(raw="m25.gcode"))
            sd_refused(m, m.sd.cmd_M24, "M24" + what, *words)
            sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE,
                       "SDCARD_PRINT_FILE over a file" + what, *words)
            if end == "CANCEL_PRINT":
                m.cancel()
            else:
                m.pr.cmd_CLEAR_PAUSE(m.gcmd())
            del m.gcode.ran[:]
            m.start("good.gcode")
            check(m.gcode.ran == good and m.stats.state == 'complete',
                  "after %s%s: ran %s, %s"
                  % (end, what, m.gcode.ran, m.stats.state))
            m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
            m.sd.cmd_M24(m.gcmd())
            m.reactor.run()
            check(m.gcode.ran == good * 2, "M24 after %s%s: ran %s"
                  % (end, what, m.gcode.ran))
    # A host that hands its print to the SD card, with a PAUSE of klipper
    # before its first move
    m = Machine(sd_dir)
    tc = host_changer(m)
    m.printer.objects['gcode_io'].is_dispatching = True
    host_print(m, tc, "start")
    m.pr.cmd_PAUSE(m.gcmd())
    m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
    sd_refused(m, m.sd.cmd_M24, "the host's M24 after a PAUSE",
               "Klipper is paused", "CLEAR_PAUSE")
    m.pr.cmd_CLEAR_PAUSE(m.gcmd())
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    check(m.gcode.ran == good, "the host's M24 after CLEAR_PAUSE: %s"
          % (m.gcode.ran,))
    # Without the INDX tool changer a pause is one as well, and without
    # [pause_resume] there is none
    m = Machine(sd_dir)
    m.pr.cmd_PAUSE(m.gcmd())
    sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE, "without INDX", "paused")
    del m.printer.objects['pause_resume']
    del m.gcode.ran[:]
    m.start("good.gcode")
    check(m.gcode.ran == good, "without [pause_resume]: %s" % (m.gcode.ran,))

# (#296) RESUME goes on with the print that was paused and with no other:
# once that one was unloaded, the file that is selected now does not start,
# also not if it is the same one, and the head stays where it is (the place
# to go back to is of a print that is gone).
GONE = ("The print that was paused is gone", "CANCEL_PRINT", "CLEAR_PAUSE")

# A print of a file that PAUSE has paused, also after M25
def paused_print(m, how):
    if how == "M25 and PAUSE":
        start_m25(m)
        m.pr.cmd_PAUSE(m.gcmd())
    else:
        m.gcode.on_line = lambda script: (
            script == "G1 X2" and m.pr.cmd_PAUSE(m.gcmd()))
        m.start("good.gcode")
        m.gcode.on_line = None
    check(m.pr.is_sd_paused() and m.stats.state == 'paused', how)

def test_resume_of_a_print_that_is_gone(m):
    sd_dir = m.sd.sdcard_dirname
    good = ["G1 X2", "G1 X3"]
    for how, same in (("PAUSE", "good.gcode"),
                      ("M25 and PAUSE", "m25.gcode")):
        for selected in (None, "bad.gcode", same):
            for end in ("CANCEL_PRINT", "CLEAR_PAUSE"):
                m = Machine(sd_dir)
                host_changer(m)
                paused_print(m, how)
                m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
                if selected is not None:
                    m.sd.cmd_M23(m.gcmd(raw=selected))
                what = "RESUME after %s, SDCARD_RESET_FILE and M23 %s" % (
                    how, selected)
                for i in range(2):
                    sd_refused(m, m.pr.cmd_RESUME, what, *GONE)
                # Its pause ends as the message says, and prints start again
                if end == "CANCEL_PRINT":
                    m.cancel()
                else:
                    m.pr.cmd_CLEAR_PAUSE(m.gcmd())
                    check((m.sd.current_file is not None)
                          == (selected is not None),
                          "%s: the file after CLEAR_PAUSE" % (what,))
                m.start("good.gcode")
                check(m.gcode.ran == good and m.stats.state == 'complete',
                      "%s, %s: ran %s, %s"
                      % (what, end, m.gcode.ran, m.stats.state))
    # A print that is resumed without the RESUME command ([palette2])
    m = Machine(sd_dir)
    paused_print(m, "PAUSE")
    m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
    m.sd.cmd_M23(m.gcmd(raw="bad.gcode"))
    del m.gcode.ran[:]
    m.pr.send_resume_command()
    m.reactor.run()
    check(not m.gcode.ran and m.stats.state == 'standby',
          "send_resume_command ran %s" % (m.gcode.ran,))

# The commands of klippy (klippy/gcode.py) with those of [pause_resume],
# and with the RESUME of a client in place of klippy's, as Mainsail's
# (gcode_macro.py renames klippy's to RESUME_BASE), if there is one
def resume_dispatch(m, macros=None):
    dispatch = klippy_gcode.GCodeDispatch(DispatchPrinter())
    dispatch.register_output_handler(m.gcode.responses.append)
    for name in ("SAVE_GCODE_STATE", "RESTORE_GCODE_STATE"):
        dispatch.register_command(
            name, lambda gcmd: m.gcode.ran.append(gcmd.get_commandline()))
    m.pr.gcode = dispatch
    dispatch.register_command("PAUSE", m.pr.cmd_PAUSE)
    dispatch.register_command("RESUME", m.pr.cmd_RESUME, desc="klippy's")
    if macros is not None:
        macro = gcode_macro.GCodeMacro.__new__(gcode_macro.GCodeMacro)
        macro.gcode, macro.alias = dispatch, "RESUME"
        macro.rename_existing, macro.cmd_desc = "RESUME_BASE", "Mainsail's"
        macro.cmd = lambda gcmd: macros.run(gcmd.get_commandline())
        macro.handle_connect()
    m.pr.handle_ready()
    dispatch.is_printer_ready = True
    dispatch.gcode_handlers = dispatch.ready_gcode_handlers
    return dispatch

def test_resume_macro(m):
    sd_dir = m.sd.sdcard_dirname
    # Mainsail's RESUME heats the nozzle, takes it back into the waste bin
    # and feeds what the pause pulled back before it comes to klippy's:
    # nothing of that for a print that is gone
    for idle in (False, True):
        for selected in ("bad.gcode", "m25.gcode"):
            m = Machine(sd_dir)
            host_changer(m)
            p = Macros(m)
            dispatch = resume_dispatch(m, p)
            start_m25(m)
            p.status['indx_nozzle_cleaner']['in_cleaner'] = True
            p.run("PAUSE")
            if idle:
                p.idle()
            m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
            m.sd.cmd_M23(m.gcmd(raw=selected))
            variables = dict(p.status["gcode_macro RESUME"])
            before = sd_state(m)
            del p.ran[:], m.gcode.ran[:]
            msg = None
            try:
                dispatch.run_script_from_command("RESUME")
            except klippy_gcode.CommandError as e:
                msg = str(e)
            m.reactor.run()
            check(msg is not None and all([w in msg for w in GONE])
                  and not p.ran and not m.gcode.ran
                  and sd_state(m) == before
                  and dict(p.status["gcode_macro RESUME"]) == variables,
                  "Mainsail's RESUME, idle %s, M23 %s: '%s', ran %s, %s"
                  % (idle, selected, msg, p.ran, m.gcode.ran))
    # A print that is there goes on as it did, with Mainsail's RESUME and
    # with klippy's alone, and with what the command was given
    for macros in (True, False):
        for line, speed in (("RESUME", 50.), ("RESUME VELOCITY=20", 20.)):
            m = Machine(sd_dir)
            p = Macros(m)
            dispatch = resume_dispatch(m, p if macros else None)
            check(dispatch.get_command_help()["RESUME"]
                  == ("Mainsail's" if macros else "klippy's"), "the help")
            start_m25(m)
            p.run("PAUSE")
            del p.ran[:], m.gcode.ran[:]
            dispatch.run_script_from_command(line)
            m.reactor.run()
            ran_rest(m, "%s, Mainsail's %s" % (line, macros), [
                "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1"
                " MOVE_SPEED=%.4f" % (speed,)])
            check(("G1 E1.0 F2100.0" in p.ran) == macros,
                  "%s, Mainsail's %s: ran %s" % (line, macros, p.ran))
            # ... and without a pause it says so, and that is all
            del m.gcode.ran[:], m.gcode.responses[:]
            dispatch.run_script_from_command(line)
            check(not m.gcode.ran and "not paused"
                  in " ".join(m.gcode.responses), "%s without a pause: %s"
                  % (line, m.gcode.responses))
        # The print of a host, also with a file that was selected before
        # or during its pause
        for when in ("before", "in the pause"):
            m = Machine(sd_dir)
            tc = host_changer(m)
            p = Macros(m)
            dispatch = resume_dispatch(m, p if macros else None)
            if when == "before":
                m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
            host_print(m, tc, "start")
            p.run("PAUSE")
            if when != "before":
                m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
            del m.gcode.ran[:], m.gcode.responses[:]
            dispatch.run_script_from_command("RESUME")
            m.reactor.run()
            check(m.gcode.ran == ["RESTORE_GCODE_STATE NAME=PAUSE_STATE"
                                  " MOVE=1 MOVE_SPEED=50.0000"]
                  and "action:resumed" in " ".join(m.gcode.responses)
                  and not m.pr.is_paused and m.stats.state == 'standby',
                  "RESUME of a host's print, a file selected %s: ran %s, %s"
                  % (when, m.gcode.ran, m.gcode.responses))
    # A print that a host handed to the SD card, and that PAUSE (a runout,
    # M600) paused
    m = Machine(sd_dir)
    tc = host_changer(m)
    p = Macros(m)
    dispatch = resume_dispatch(m, p)
    m.printer.objects['gcode_io'].is_dispatching = True
    host_print(m, tc, "start")
    m.sd.cmd_M23(m.gcmd(raw="m25.gcode"))
    m.gcode.on_line = lambda script: script == "M25" and p.run("PAUSE")
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    m.gcode.on_line = None
    check(m.pr.is_sd_paused() and m.stats.state == 'paused',
          "PAUSE in the SD print of a host: %s" % (m.stats.state,))
    del m.gcode.ran[:]
    dispatch.run_script_from_command("RESUME")
    m.reactor.run()
    ran_rest(m, "RESUME of the SD print of a host", [
        "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000"])

# A machine with the INDX tool changer, Mainsail's RESUME in klippy's
# commands, and the macros of a print: a RESUME that one of them runs
# comes by klippy's as well, and the change of M600 and the tool changer
# have one print job
def resume_machine(sd_dir):
    m = Machine(sd_dir)
    tc = host_changer(m)
    p = Macros(m)
    p.job, p._find_job = tc.print_job, tc._find_job
    m.printer.objects.update(print_stats=m.stats, virtual_sdcard=m.sd)
    for section in ("gcode_macro M600", "gcode_macro _RESUME_EMPTY_HEAD",
                    "indx_nozzle_cleaner"):
        m.printer.objects[section] = FakeMacro(p, section)
    p.macros["CLIENT"] = p.macros.pop("RESUME")
    p.sections["CLIENT"] = p.sections.pop("RESUME")
    client = lambda line: harness.Printer.run(
        p, line.replace("RESUME", "CLIENT", 1))
    dispatch = resume_dispatch(m, collections.namedtuple(
        'Client', 'run')(client))
    p.on["RESUME"] = lambda p: dispatch.run_script_from_command(p.ran[-1])
    dispatch.register_command("_RESUME_EMPTY_HEAD", lambda gcmd:
                              harness.Printer.run(p, gcmd.get_commandline()))
    return m, tc, p, dispatch

# RESUME does nothing: no line of the client's macro runs, and nothing
# that it keeps changes.  Nor does klippy's own, sent by the name that the
# macro gave it (#395).  Returns what RESUME said.
def resume_declined(m, p, dispatch, what, *words):
    def state():
        return (sd_state(m), {name: dict(status)
                              for name, status in p.status.items()
                              if name.startswith("gcode_macro ")},
                dict(p.status['extruder']),
                dict(p.status['indx_nozzle_cleaner']))
    before = state()
    for name in ("RESUME_BASE", "RESUME"):
        del p.ran[:], m.gcode.ran[:], m.gcode.responses[:]
        msg = None
        try:
            dispatch._process_commands([name], need_ack=False)
        except klippy_gcode.CommandError as e:
            msg = str(e)
        m.reactor.run()
        said = " ".join([msg or ""] + m.gcode.responses)
        check(not p.ran and not m.gcode.ran and state() == before
              and all([w in said for w in words]),
              "%s %s: '%s', ran %s, %s, target %s" % (
                  name, what, said, p.ran, m.gcode.ran,
                  p.status['extruder'].target))
    return msg

# (#325) Without a pause there is nothing to resume, and klippy says so
# before Mainsail's macro heats, enters the waste bin or feeds.  It is no
# error, as it was none: "!!" ends the print of a host.
def test_resume_without_a_pause(m):
    sd_dir = m.sd.sdcard_dirname
    def declined(what):
        msg = resume_declined(m, p, dispatch, what, "Print is not paused")
        check(msg is None, "RESUME %s is an error: %s" % (what, msg))
    for idle in (False, True):
        after = " (the idle timeout ran: %s)" % (idle,)
        # A stale pause that CLEAR_PAUSE ended, as its refusal says
        m, tc, p, dispatch = resume_machine(sd_dir)
        declined("at idle")
        start_m25(m)
        p.status['indx_nozzle_cleaner']['in_cleaner'] = True
        p.run("PAUSE")
        if idle:
            p.idle()
        m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
        resume_declined(m, p, dispatch, "without its print" + after, *GONE)
        m.pr.cmd_CLEAR_PAUSE(m.gcmd())
        declined("after CLEAR_PAUSE" + after)
        # After a cancel
        m, tc, p, dispatch = resume_machine(sd_dir)
        start_m25(m)
        p.run("PAUSE")
        if idle:
            p.idle()
        m.cancel()
        declined("after a cancel" + after)
        # A second one, while the print goes on and after it
        m, tc, p, dispatch = resume_machine(sd_dir)
        start_m25(m)
        p.run("PAUSE")
        if idle:
            p.idle()
        dispatch.run_script_from_command("RESUME")
        check(m.sd.is_active() and "G1 E1.0 F2100.0" in p.ran,
              "RESUME%s: %s, ran %s" % (after, m.stats.state, p.ran))
        work, m.reactor.timers = m.reactor.timers, []
        declined("a second time" + after)
        m.reactor.timers = work
        m.reactor.run()
        ran_rest(m, "two RESUMEs" + after)
        declined("after the print" + after)
    # What RESUME never went on with: a print that M25 alone paused
    # (M24 does), and a PAUSE that has not run yet
    m, tc, p, dispatch = resume_machine(sd_dir)
    start_m25(m)
    declined("after M25")
    m.pr.send_pause_command()
    declined("before the PAUSE")
    p.run("PAUSE")
    dispatch.run_script_from_command("RESUME")
    m.reactor.run()
    ran_rest(m, "RESUME after that PAUSE", [
        "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=50.0000"])
    # A host that paused its print by itself goes on by itself; a PAUSE of
    # klippy in that print, also in the host's pause, has its RESUME, once
    m, tc, p, dispatch = resume_machine(sd_dir)
    host_print(m, tc, "start")
    declined("in a host's print")
    for paused in (False, True):
        if paused:
            host_print(m, tc, "pause")
            declined("in a host's own pause")
        p.run("PAUSE")
        del p.ran[:], m.gcode.responses[:]
        dispatch.run_script_from_command("RESUME")
        check("RESUME_BASE VELOCITY=50.0" in p.ran and not m.pr.is_paused
              and "action:resumed" in " ".join(m.gcode.responses),
              "RESUME of a host's print, paused by it %s: ran %s, %s"
              % (paused, p.ran, m.gcode.responses))
        declined("a second time in a host's print")

# (#328) A change of filament (M600) that still needs somebody: RESUME is
# refused at each of its steps, wherever the nozzle is
NOT_DONE = ("the filament change isn't finished", "M600")
LAST_MOVES = ("last moves", "waste bin", "M600", "G12 S91", "RESUME")

# A print that waits at a prompt of M600
def paused_change(sd_dir, how, step="unloaded"):
    m, tc, p, dispatch = resume_machine(sd_dir)
    if how == "a host's print":
        host_print(m, tc, "start")
        p.run("M600")
        # (the host's script for "action:paused")
        host_print(m, tc, "pause")
    elif how == "M25":
        start_m25(m)
        p.run("M600")
    else:
        m.gcode.on_line = lambda script: script == "M25" and p.run("M600")
        m.start("m25.gcode")
        m.gcode.on_line = None
    change = p.status["gcode_macro M600"]
    if step == "loaded":
        p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (change.pause,))
    check(change.step == step and m.pr.is_paused
          and p.status['indx_nozzle_cleaner'].in_cleaner,
          "M600 in %s: %s" % (how, change))
    return m, tc, p, dispatch, change

# The print goes on, once, from where it was
def goes_on(m, how, what):
    m.reactor.run()
    if how == "a host's print":
        check("action:resumed" in " ".join(m.gcode.responses)
              and not m.pr.is_paused, "%s in %s: %s"
              % (what, how, m.gcode.responses))
        return
    ran = [r for r in m.gcode.ran if "STATE" not in r]
    check(ran == ["G1 X80 Y90"] and m.stats.state == 'complete'
          and not m.pr.is_paused, "%s in %s: ran %s, %s"
          % (what, how, m.gcode.ran, m.stats.state))

def test_resume_in_a_filament_change(m):
    sd_dir = m.sd.sdcard_dirname
    for how in ("a file", "M25", "a host's print"):
        for step in ("unloaded", "loaded"):
            for idle in (False, True):
                m, tc, p, dispatch, change = paused_change(sd_dir, how, step)
                what = "at '%s' in %s, idle %s" % (step, how, idle)
                if idle:
                    p.idle()
                check(resume_declined(m, p, dispatch, what, *NOT_DONE)
                      is not None, "RESUME %s is no error" % (what,))
                # ... also with the nozzle out of the bin
                p.run("G12 S91")
                resume_declined(m, p, dispatch, what + ", out of the bin",
                                *NOT_DONE)
                # ... and after a load or an unload that stopped halfway
                change['step'] = step.replace("ed", "ing")
                resume_declined(m, p, dispatch, what + ", halfway",
                                *NOT_DONE)
                # ... and its host does not go on either
                if how == "a host's print":
                    host_refused(m, tc, "resume", "paused", what, *NOT_DONE)
                # M600 goes on with it, and the last button of the change
                # with the print
                p.run("M600")
                if change.step == "unloaded":
                    p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (change.pause,))
                del p.ran[:], m.gcode.ran[:], m.gcode.responses[:]
                p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
                goes_on(m, how, "the end of the change " + what)
                check(change.step == "" and p.ran[-1].startswith(
                    "RESUME_BASE"), "the change ended with %s, %s"
                    % (change, p.ran[-3:]))

# A tool change that came to its end (None: P0), and its nozzle, hot or not
def put_tool(tc, p, tool, target=215.):
    if tool is None:
        target = 0.
    tc.tool, tc.verified, tc.unknown_nozzle = tool, True, False
    tc.notice = None
    tc.last_change = {'id': tc.last_change['id'] + 1, 'completed': True}
    p.status['indx_toolchanger']['tool'] = -1 if tool is None else tool
    p.status['extruder'].update(target=target, can_extrude=target > 170.)

# A print that is paused with this in the head.  before: what happens in the
# print until then.  then: what the print does itself after its PAUSE
def paused_with(sd_dir, how, tool, then=None, before=None):
    m, tc, p, dispatch = resume_machine(sd_dir)
    put_tool(tc, p, tool)
    def pause(script=None):
        if before is not None:
            before(m, tc, p)
        p.run("PAUSE")
        if then is not None:
            then(m, tc, p)
    if how == "a host's print":
        host_print(m, tc, "start")
        pause()
        host_print(m, tc, "pause")
    elif how == "M25":
        start_m25(m)
        pause()
    else:
        m.gcode.on_line = lambda script: script == "M25" and pause()
        m.start("m25.gcode")
        m.gcode.on_line = None
    check(m.pr.is_paused, "%s is not paused" % (how,))
    del p.ran[:], m.gcode.ran[:], m.gcode.responses[:]
    return m, tc, p, dispatch
PRINTS = ("a file", "M25", "a host's print")

# RESUME goes on with the tool that the print was paused with, and with no
# other: it would draw the rest in another filament, or in the air.  Which
# one that is, it says before anything is heated or moved.
def test_resume_with_another_tool(m):
    sd_dir = m.sd.sdcard_dirname
    another = ("The print was paused with tool 5, and tool 2 is in the head.",
               "Pick tool 5", "INDX_PICK_TOOL TOOL=5")
    empty = ("The print was paused with tool 5, and there's no tool in the"
             " head.", "in dock 5", "INDX_PICK_TOOL TOOL=5")
    for how in PRINTS:
        m, tc, p, dispatch = paused_with(sd_dir, how, 5)
        status = m.pr.get_status(0.)
        check(status['paused_tool'] == 5, "%s: %s" % (how, status))
        put_tool(tc, p, 2)
        msg = resume_declined(m, p, dispatch, "with tool 2, " + how, *another)
        check(msg is not None, "%s: tool 2 is no error" % (how,))
        # (an empty head can't be heated)
        put_tool(tc, p, None)
        msg = resume_declined(m, p, dispatch, "without one, " + how, *empty)
        check(msg is not None and "M109" not in msg, "%s: %s" % (how, msg))
        tc.unknown_nozzle = True
        resume_declined(m, p, dispatch, "with an unknown one, " + how,
                        "doesn't know which nozzle", "INDX_PARK_NOZZLE")
        # The tool of the print is back
        put_tool(tc, p, 5)
        dispatch.run_script_from_command("RESUME")
        goes_on(m, how, "RESUME with the tool of the print")
        status = m.pr.get_status(0.)
        check(status['paused_tool'] is None and p.ran, "%s" % (status,))
    # The next pause is one of the tool that it has then
    m, tc, p, dispatch = paused_with(sd_dir, "M25", 5)
    put_tool(tc, p, 2)
    m.pr._forget_pause()
    p.run("PAUSE")
    check(m.pr.get_status(0.)['paused_tool'] == 2, "the next pause")
    # A printer without the tool changer
    m = Machine(sd_dir)
    start_m25(m)
    m.pr.cmd_PAUSE(m.gcmd())
    check(m.pr.get_status(0.)['paused_tool'] is None, "without INDX")
    m.pr.cmd_RESUME(m.gcmd())
    m.reactor.run()
    check(m.stats.state == 'complete', "RESUME without INDX")

# A nozzle that a print has lost is still the one that it goes on with
def test_resume_after_a_lost_nozzle(m):
    sd_dir = m.sd.sdcard_dirname
    m, tc, p, dispatch = resume_machine(sd_dir)
    put_tool(tc, p, 5)
    class Quiet:
        def __getattr__(self, name):
            return lambda *args: None
    tc.name, tc.busy, tc.counts = "changer", False, {'lost_nozzles': 0}
    tc.heater = tc.head = Quiet()
    tc.auto_retract = tc.state_file = tc.head_in_dock = None
    tc.home_clearance_docks = (7,)
    def on_line(script):
        if script == "M25":
            tc._handle_lost_tool(0.)
        elif script == "PAUSE":
            check(tc.tool is None, "the head still has tool %s" % (tc.tool,))
            p.status['indx_toolchanger']['tool'] = -1
            p.status['extruder'].update(target=0., can_extrude=False)
            p.run("PAUSE")
    m.gcode.on_line = on_line
    m.start("m25.gcode")
    m.gcode.on_line = None
    check(m.stats.state == 'paused' and tc.counts['lost_nozzles'] == 1
          and m.pr.get_status(0.)['paused_tool'] == 5
          and tc.get_print_tool() == (None, None),
          "a lost nozzle: %s, %s" % (m.pr.get_status(0.), tc.notice))
    msg = resume_declined(m, p, dispatch, "without the lost nozzle",
                          "paused with tool 5", "no tool in the head")
    check("M109" not in msg, msg)
    put_tool(tc, p, 2)
    resume_declined(m, p, dispatch, "with another one", "Pick tool 5")
    put_tool(tc, p, 5)
    del m.gcode.ran[:]
    dispatch.run_script_from_command("RESUME")
    goes_on(m, "a file", "RESUME with the nozzle that was lost")

# The print gets another tool in its pause on purpose: a spool join, its
# tool mapping, or a line that is the print's own
def test_resume_with_a_new_tool(m):
    sd_dir = m.sd.sdcard_dirname
    def mapped(m, tc, p):
        mapping = object.__new__(indx_tool_mapping.IndxToolMapping)
        mapping.mapper = indx_tool_mapping.ToolMapper(8)
        mapping.mapper.set_mapping(1, 5)
        mapping.mapper.set_enable(True)
        tc.tool_mapping = mapping
    for how in PRINTS:
        # T1 of the g-code is tool 5, and then tool 2
        m, tc, p, dispatch = paused_with(sd_dir, how, 5, before=mapped)
        put_tool(tc, p, 1)
        resume_declined(m, p, dispatch, "with tool 1", "Pick tool 5")
        put_tool(tc, p, 2)
        resume_declined(m, p, dispatch, "with tool 2", "Pick tool 5")
        tc.tool_mapping.mapper.set_mapping(1, 2)
        dispatch.run_script_from_command("RESUME")
        goes_on(m, how, "RESUME with the tool of the new mapping")
        # A join (do_join notes it: tool_mapping_test.py): tool 5 is empty
        m, tc, p, dispatch = paused_with(sd_dir, how, 5, before=mapped)
        put_tool(tc, p, 2)
        tc.tool_mapping.mapper.set_mapping(1, 2)
        m.pr.note_tool()
        put_tool(tc, p, 5)
        resume_declined(m, p, dispatch, "with the tool that ran out",
                        "paused with tool 2", "Pick tool 2")
        put_tool(tc, p, 2)
        dispatch.run_script_from_command("RESUME")
        goes_on(m, how, "RESUME after a join")
    # T<n> and P0 of the print itself, after its PAUSE
    def change(m, tc, p, tool):
        tc._change_tool = lambda tool, **params: put_tool(tc, p, tool)
        tc._map_tool = lambda tool: tool
        if tool is None:
            tc.cmd_P0(m.gcmd())
        else:
            tc.cmd_T(m.gcmd(), tool)
    def sent(m, tc, p, tool):
        # (a line that the host had sent before it knew of the pause)
        m.printer.objects['gcode_io'].is_dispatching = True
        change(m, tc, p, tool)
        m.printer.objects['gcode_io'].is_dispatching = False
    for how, own in (("a file", change), ("a host's print", sent)):
        for tool in (2, None):
            m, tc, p, dispatch = paused_with(
                sd_dir, how, 5, lambda m, tc, p: own(m, tc, p, tool))
            what = "tool %s that %s took" % (tool, how)
            check(m.pr.get_status(0.)['paused_tool']
                  == (-1 if tool is None else tool), what)
            dispatch.run_script_from_command("RESUME")
            goes_on(m, how, "RESUME with the " + what)
            # ... but not once somebody else sends it
            m, tc, p, dispatch = paused_with(sd_dir, how, 5)
            own(m, tc, p, tool)
            check(m.pr.get_status(0.)['paused_tool'] == 5,
                  "%s, from somebody" % (what,))
            resume_declined(m, p, dispatch, what + ", from somebody",
                            "paused with tool 5")

# A print that was paused with an empty head, after its P0 or before its
# first T<n>, goes on without a tool: nothing is heated and nothing is fed
def test_resume_without_a_tool(m):
    sd_dir = m.sd.sdcard_dirname
    def heats(p):
        return [l for l in p.ran if l.startswith(("M104", "M109"))
                and l != "M109 S0"]
    for how in PRINTS:
        for idle in (False, True):
            what = "%s, idle %s" % (how, idle)
            m, tc, p, dispatch = paused_with(sd_dir, how, None)
            check(m.pr.get_status(0.)['paused_tool'] == -1, what)
            if idle:
                p.idle()
                del p.ran[:]
            dispatch.run_script_from_command("RESUME")
            goes_on(m, how, "RESUME with an empty head, " + what)
            check(p.ran[-1].startswith("RESUME_BASE") and not heats(p)
                  and not [l for l in p.ran if l.startswith("G1 E")]
                  and p.status['extruder'].target == 0.,
                  "RESUME with an empty head, %s: ran %s" % (what, p.ran))
        # A tool that somebody picked in that pause: the print picks its
        # own.  It stays as hot as it is, and a cold one is refused as ever
        m, tc, p, dispatch = paused_with(sd_dir, how, None)
        put_tool(tc, p, 2, 100.)
        p.status['extruder']['can_extrude'] = True
        msg = None
        try:
            dispatch.run_script_from_command("RESUME")
        except Exception as e:
            msg = str(e)
        # (by _RESUME_AT_BIN, or by Mainsail's macro once it is cold)
        check(m.pr.is_paused and not heats(p)
              and ("can't resume yet" in (msg or "")
                   or "not hot enough" in str(p.ran)),
              "RESUME with a tool that cools down in %s: %s, ran %s"
              % (how, msg, p.ran))
        put_tool(tc, p, 2)
        del p.ran[:], m.gcode.ran[:]
        dispatch.run_script_from_command("RESUME")
        goes_on(m, how, "RESUME with a tool that was picked in the pause")
        check(p.status['extruder'].target == 215. and "M109 S0" not in p.ran,
              "a tool that was picked in the pause: ran %s" % (p.ran,))
    # A head that is empty and that no print has emptied: a tool change
    # that failed, or a nozzle that fell off before the pause
    def failed(m, tc, p):
        tc.last_change['completed'] = False
    def fell_off(m, tc, p):
        tc.notice = "The head lost the nozzle of T5"
    for before in (failed, fell_off):
        m, tc, p, dispatch = paused_with(sd_dir, "a host's print", None,
                                         before=before)
        msg = resume_declined(m, p, dispatch, before.__name__,
                              "no tool in the head", "INDX_PICK_TOOL")
        check("M109" not in msg, msg)
        # (nobody knows which one it was)
        put_tool(tc, p, 3)
        dispatch.run_script_from_command("RESUME")
        goes_on(m, "a host's print", "RESUME after " + before.__name__)

# The last moves of a change, after its last question, are interrupted:
# nobody is needed any more, and RESUME is the way on once the nozzle is
# out of the bin.  Or M600 asks its last question again, and goes on
def test_resume_after_interrupted_last_moves(m):
    sd_dir = m.sd.sdcard_dirname
    class Interrupted(Exception):
        pass
    for how in ("a file", "a host's print"):
        for at, again in (("M109", False), ("G12", False), ("G90", False),
                          ("M109", True), ("G12", True), ("G90", True)):
            # (a print that was paused in the bin goes on in there)
            for inside in (False, True):
                m, tc, p, dispatch, change = paused_change(sd_dir, how,
                                                           "loaded")
                m.pr.in_bin = inside
                on = dict(p.on)
                def stop(p):
                    raise Interrupted()
                p.on[at] = stop
                try:
                    p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
                except Interrupted:
                    pass
                p.on.clear()
                p.on.update(on)
                what = "after last moves that stopped at %s" % (at,)
                check(change.step == "resuming" and m.pr.is_paused, what)
                in_bin = p.status['indx_nozzle_cleaner'].in_cleaner
                check(in_bin == (at != "G90"), "%s: in the bin %s"
                      % (what, in_bin))
                if in_bin:
                    resume_declined(m, p, dispatch, what, *LAST_MOVES)
                if again:
                    p.run("M600")
                    check(change.step == "loaded" and m.pr.is_paused
                          and p.status['indx_nozzle_cleaner'].in_cleaner,
                          "M600 %s: %s, %s" % (what, change, p.ran))
                    resume_declined(m, p, dispatch, what + ", and M600",
                                    *NOT_DONE)
                elif in_bin:
                    p.run("G12 S91")
                del p.ran[:], m.gcode.ran[:], m.gcode.responses[:]
                if again:
                    p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
                else:
                    dispatch.run_script_from_command("RESUME")
                goes_on(m, how, "RESUME " + what)
                check(("G12 S90" in p.ran) == inside, "RESUME %s, paused in"
                      " the bin %s: %s" % (what, inside, p.ran))

# The cleaning for a probe as the cleaner makes it (prepare_for_probing of
# klippy/extras/indx_nozzle_cleaner.py), with the nozzle where the stand-in
# has it: in the bin, where the filament change took it, until the way out
# has run.  fails: what ends with an error, a sequence or "heat"
def real_cleaning(p):
    place = p.status['indx_nozzle_cleaner']
    class Heater:
        def get_temp(self, eventtime):
            target = p.status['extruder'].target
            return target, target
    class Heaters:
        def set_temperature(self, heater, temp, wait=False):
            if temp and obj.fails == "heat":
                raise CommandError("The INDX head stopped on a thermal"
                                   " fault")
            p.status['extruder']['target'] = temp
    class Changer:
        tool, heater = 0, Heater()
        def _check_usable(self):
            pass
    class Printer(FakePrinter):
        command_error = CommandError
        def get_start_args(self):
            return {}
    obj = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
    obj.printer, obj.reactor = Printer(), FakeReactor()
    obj.printer.objects['heaters'] = Heaters()
    obj.name, obj.changer = "indx_nozzle_cleaner", Changer()
    obj.probing_temp_limit, obj.default_cleaning_temp = 150., 220.
    obj.soft_temp_min, obj.purge_position_callback = 170., None
    obj.fails, obj.ran = None, []
    obj._check_homed = obj._approach = lambda: None
    obj._filament_params = lambda tool: None
    def run_sequence(name):
        obj.ran.append(name)
        if name == obj.fails:
            raise CommandError("%s failed" % (name,))
    obj.run_sequence = run_sequence
    def leave():
        obj.ran.append("leave")
        place.update(in_cleaner=False)
    obj._leave = leave
    def clean(p):
        obj.cmd_INDX_CLEAN_NOZZLE(FakeGcmd(None, FOR_PROBING=1))
        place.update(probing_temp=obj.probing[1])
    p.on["INDX_CLEAN_NOZZLE"] = clean
    return obj

# The last step of a filament change before the first layer is that
# cleaning (_PRINT_CHANGE_RESUME of filament.cfg).  One that fails - a head
# that takes no heat, a purge or a wipe that fails - leaves the nozzle in
# the bin and the change at its last step, and RESUME is held as after any
# last moves that were interrupted: the print does not go on to the mesh
# of its bed with a nozzle that was not purged, wiped and cooled.  M600
# asks its last question again, and after a cleaning that works the print
# goes on
def test_resume_after_a_failed_cleaning(m):
    sd_dir = m.sd.sdcard_dirname
    clean = "INDX_CLEAN_NOZZLE FOR_PROBING=1"
    for fails in ("heat", "purge_clean", "deep_clean"):
        m, tc, p, dispatch = resume_machine(sd_dir)
        # (paused at the cleaning of its start, with the nozzle at 150 C)
        run_start(m, p, clean, lambda: p.run("PAUSE"))
        change = p.status["gcode_macro M600"]
        p.run("M600")
        p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (change.pause,))
        at = p.status["gcode_macro _PAUSE_AT_BIN"]
        place = p.status['indx_nozzle_cleaner']
        check(m.stats.state == 'paused' and m.pr.is_paused
              and at.low is True and at.pause == change.pause
              and change.step == "loaded" and place.in_cleaner,
              "a change before the first layer: %s, %s" % (change, at))
        cleaner = real_cleaning(p)
        cleaner.fails = fails
        what = "after a cleaning in which %s failed" % (fails,)
        error = refused(p.run, "_PRINT_CHANGE_RESUME PAUSE=%d"
                        % (change.pause,))
        waits = tc.get_pause_waits(m.pr.pause_count)
        check(error is not None and p.ran[-1] == clean
              and change.step == "resuming" and m.pr.is_paused
              and place.in_cleaner and waits is not None,
              "the last step of the change %s: '%s', the change is at '%s',"
              " the nozzle is %s the bin, and RESUME is %s"
              % (what, error, change.step,
                 "in" if place.in_cleaner else "out of",
                 "held" if waits is not None else "not held"))
        resume_declined(m, p, dispatch, what, *LAST_MOVES)
        # M600 asks its last question again ...
        p.run("M600")
        check(change.step == "loaded" and m.pr.is_paused and place.in_cleaner,
              "M600 %s: %s, %s" % (what, change, p.ran))
        resume_declined(m, p, dispatch, what + ", and M600", *NOT_DONE)
        # ... and with a cleaning that works its last button goes on with
        # the print, which measures the bed with the nozzle as it has to be
        cleaner.fails = None
        del p.ran[:], cleaner.ran[:]
        p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
        resumed = [l for l in p.ran if l.startswith("RESUME_BASE")]
        check(len(resumed) == 1 and not m.pr.is_paused
              and change.step == "" and not place.in_cleaner
              and cleaner.ran[-1] == "leave"
              and p.status['extruder'].target == 150.,
              "the last button %s: ran %s, the cleaner %s, at %s C"
              % (what, p.ran, cleaner.ran, p.status['extruder'].target))
        m.reactor.run()
        check(m.stats.state == 'complete'
              and m.seen["BED_MESH_CALIBRATE"] == 150.
              and m.seen["G1 X7"] == 215., "the print %s: %s, %s"
              % (what, m.stats.state, m.seen))
        m.gcode.on_line = None

# (#438) A file that M25 paused goes on from where the head is: not from the
# waste bin, where somebody has cleaned the nozzle, and not with another
# tool.  Back where it was, it does.  And one that paused in the bin goes on
# in there
def test_m24_from_somewhere_else(m):
    sd_dir = m.sd.sdcard_dirname
    def paused(in_bin=False):
        m, tc, p, dispatch = resume_machine(sd_dir)
        p.status['indx_nozzle_cleaner']['in_cleaner'] = in_bin
        start_m25(m)
        return m, tc, p
    def declined(m, p, what, *words):
        before = sd_state(m)
        for send in (lambda: p.run("M24"), lambda: m.sd.cmd_M24(m.gcmd())):
            msg = refused(send)
            m.reactor.run()
            check(msg is not None and all([w in msg for w in words])
                  and sd_state(m) == before and not m.gcode.ran,
                  "M24 %s: %s, ran %s" % (what, msg, m.gcode.ran))
    def goes_on(m, p, what):
        p.run("M24")
        m.reactor.run()
        ran_rest(m, "M24 " + what)
    m, tc, p = paused()
    goes_on(m, p, "with nothing changed")
    m, tc, p = paused()
    check(m.sd.get_pause_problem() is None, "a problem with nothing changed")
    p.run("G12 S90")
    declined(m, p, "in the bin", "in the waste bin", "G12 S91")
    p.run("G12 S91")
    goes_on(m, p, "out of the bin again")
    m, tc, p = paused()
    put_tool(tc, p, 3)
    declined(m, p, "with another tool", "tool 0", "INDX_PICK_TOOL TOOL=0")
    put_tool(tc, p, 0)
    goes_on(m, p, "with its tool again")
    m, tc, p = paused(in_bin=True)
    goes_on(m, p, "of a print that is in the bin")
    m, tc, p = paused(in_bin=True)
    p.run("G12 S91")
    declined(m, p, "outside of the bin", "G12 S90")
    p.run("G12 S90")
    goes_on(m, p, "in the bin again")
    # A pause in that pause has a way back of its own
    m, tc, p, dispatch = resume_machine(sd_dir)
    start_m25(m)
    p.run("PAUSE")
    p.run("G12 S90")
    dispatch.run_script_from_command("RESUME")
    m.reactor.run()
    check("G12 S91" in p.ran and m.stats.state == 'complete',
          "RESUME after M25 and PAUSE: %s" % (p.ran,))

# (#443) The way back of RESUME is a straight line, not through the wall of
# the bin: klippy's own RESUME, by the name that the macro gave it, says so.
# The macro takes the nozzle out - or back in, for a print that was paused in
# there, also when a RESUME before this one had got it in and was refused
def test_resume_at_the_bin(m):
    sd_dir = m.sd.sdcard_dirname
    def paused(in_bin):
        m, tc, p, dispatch = resume_machine(sd_dir)
        m.gcode.on_line = lambda script: script == "M25" and p.run("PAUSE")
        p.status['indx_nozzle_cleaner']['in_cleaner'] = in_bin
        m.start("m25.gcode")
        m.gcode.on_line = None
        # (the pause parks outside)
        p.status['indx_nozzle_cleaner']['in_cleaner'] = False
        del p.ran[:], m.gcode.ran[:], m.gcode.responses[:]
        check(m.pr.is_paused and m.pr.get_status(0.)['paused_in_bin']
              == in_bin, "a pause: %s" % (m.pr.get_status(0.),))
        return m, p, dispatch
    def send(dispatch, line):
        try:
            dispatch._process_commands([line], need_ack=False)
        except (CommandError, klippy_gcode.CommandError) as e:
            return str(e)
    def base(m, p, dispatch, *words):
        msg = send(dispatch, "RESUME_BASE")
        check(msg is not None and all([w in msg for w in words])
              and not m.gcode.ran and m.pr.is_paused,
              "RESUME_BASE: %s, ran %s" % (msg, m.gcode.ran))
    moves = lambda p: [line for line in p.ran if line.startswith("G12")]
    for macro in (True, False):
        m, p, dispatch = paused(False)
        p.run("G12 S90")
        base(m, p, dispatch, "in the waste bin", "G12 S91")
        if not macro:
            p.run("G12 S91")
        del p.ran[:]
        msg = send(dispatch, "RESUME" if macro else "RESUME_BASE")
        check(msg is None, "RESUME was refused: %s" % (msg,))
        m.reactor.run()
        check(moves(p) == ["G12 S91"] * macro and m.stats.state == 'complete',
              "RESUME after a purge by hand: %s, print '%s'"
              % (p.ran, m.stats.state))
        m, p, dispatch = paused(True)
        base(m, p, dispatch, "G12 S90")
        if macro:
            # (refused once it was in there)
            def no(gcmd):
                raise CommandError("not yet")
            m.pr._check_way, check_way = no, m.pr._check_way
            msg = send(dispatch, "RESUME")
            check(msg == "not yet" and moves(p) == ["G12 S90"],
                  "a RESUME that is refused: %s, ran %s" % (msg, p.ran))
            m.pr._check_way = check_way
        else:
            p.run("G12 S90")
        del p.ran[:]
        msg = send(dispatch, "RESUME" if macro else "RESUME_BASE")
        check(msg is None, "RESUME was refused: %s" % (msg,))
        m.reactor.run()
        check(moves(p) == ["G12 S91", "G12 S90"] * macro
              and m.stats.state == 'complete' and not m.pr.is_paused,
              "RESUME of a print in the bin: %s, print '%s'"
              % (p.ran, m.stats.state))

# A change whose print its host ended or cancelled, or that began the next
# one in the same pause, is answered by nobody (#274): its RESUME would go
# back to the place of a print that is over.  And what is left of a change
# in an earlier pause counts for nothing.
def test_resume_after_the_print_of_a_change(m):
    sd_dir = m.sd.sdcard_dirname
    for again in (False, True):
        for out in (False, True):
            m, tc, p, dispatch, change = paused_change(sd_dir,
                                                       "a host's print")
            host_print(m, tc, "end")
            if again:
                # (nobody has answered it: there may be a hand there yet)
                host_refused(m, tc, "start", "cancel", "after the end of a"
                             " print in its change", "filament change of a"
                                                     " finished print",
                             "CLEAR_PAUSE")
            if out:
                p.run("G12 S91")
            resume_declined(m, p, dispatch, "after the host's end, a new"
                            " print %s, out of the bin %s" % (again, out),
                            *GONE)
            m.pr.cmd_CLEAR_PAUSE(m.gcmd())
            resume_declined(m, p, dispatch, "after that CLEAR_PAUSE",
                            "Print is not paused")
            host_print(m, tc, "start")
            p.run("G12 S91")
            p.run("PAUSE")
            check(change.step == "unloaded", "the old change: %s" % (change,))
            del m.gcode.responses[:]
            dispatch.run_script_from_command("RESUME")
            goes_on(m, "a host's print", "RESUME in the next pause")

# (#374) RESUME of a plain PAUSE, once the host has ended that print, also
# when it has begun the next one: nothing is heated, fed or moved back, and
# the host is not told to go on
def test_resume_after_a_host_print(m):
    sd_dir = m.sd.sdcard_dirname
    for idle in (False, True):
        for later in (["end"], ["end", "start"], ["start"],
                      ["pause", "end"], ["pause", "end", "start", "pause"]):
            m, tc, p, dispatch = resume_machine(sd_dir)
            host_print(m, tc, "start")
            p.run("PAUSE")
            if idle:
                p.idle()
            for state in later:
                host_print(m, tc, state)
            what = "of a host's print, idle %s, then %s" % (idle, later)
            resume_declined(m, p, dispatch, what, *GONE)
            m.pr.cmd_CLEAR_PAUSE(m.gcmd())
            resume_declined(m, p, dispatch, what + ", after CLEAR_PAUSE",
                            "Print is not paused")
            # The next pause is one of its own (in a print that has heated)
            if later[-1] == "end":
                host_print(m, tc, "start")
            p.status['extruder'].update(target=215., temperature=215.)
            p.run("PAUSE")
            del m.gcode.responses[:]
            dispatch.run_script_from_command("RESUME")
            goes_on(m, "a host's print", "RESUME in the next print")
    # The same print goes on, whatever its host said in between, also if
    # it is seen only after the pause
    for before, later in ((["start"], ["pause"]), (["start"], []), ([], []),
                          ([], ["pause"]), (["start", "pause"], ["pause"])):
        m, tc, p, dispatch = resume_machine(sd_dir)
        for state in before:
            host_print(m, tc, state)
        p.run("PAUSE")
        for state in later:
            host_print(m, tc, state)
        del m.gcode.responses[:]
        dispatch.run_script_from_command("RESUME")
        goes_on(m, "a host's print", "RESUME, the host said %s, PAUSE, %s"
                % (before, later))
    # ... but one that a host begins after a PAUSE at idle is another one,
    # and so is what is left of the one before
    for later in (["start"], ["pause", "end"]):
        m, tc, p, dispatch = resume_machine(sd_dir)
        p.run("PAUSE")
        for state in later:
            host_print(m, tc, state)
        resume_declined(m, p, dispatch, "of a PAUSE at idle, then %s"
                        % (later,), *GONE)

# A host that says of a print that was not seen before that it is paused, or
# goes on, after a PAUSE at idle and with X and Y not homed: the print is
# there, and it is the one of that pause.  (It was over again before the
# command had noted it, which stopped klippy)
def test_host_print_seen_in_its_pause(m):
    sd_dir = m.sd.sdcard_dirname
    for homed in ("", "xyz"):
        for state, job_state in (("pause", "paused"), ("resume", "printing")):
            m = Machine(sd_dir)
            tc = host_changer(m)
            m.printer.objects['toolhead'].status['homed_axes'] = homed
            m.pr.cmd_PAUSE(m.gcmd())
            host_print(m, tc, state)
            what = "STATE=%s, homed '%s'" % (state, homed)
            check(tc.host_prints == 1 and tc.from_host is not None
                  and tc.from_host.marked
                  and tc.from_host.paused == (state == "pause"),
                  "%s: no print, %s" % (what, tc.current_job()))
            check(m.pr.is_paused and m.pr.host_print == 1
                  and not m.pr.is_print_gone(),
                  "%s: the pause is of print %s" % (what, m.pr.host_print))
            host_print(m, tc, "end")
            check(tc.from_host is None and m.pr.is_print_gone(),
                  "%s: the print did not end" % (what,))

# The one check of klippy/extras/indx_gate.py, on the printer of a Machine:
# why a command that somebody sends would be refused now, or None
def gate_says(m, tc, command, **params):
    gate = indx_gate.IndxGate.__new__(indx_gate.IndxGate)
    gate.printer, gate.changer = m.printer, tc
    gate.rules, gate.exceptions = indx_gate.build_rules(8), {}
    return gate.refusal(command, m.gcmd(**params))

# (#372) A file that was told to print is a print from then on, also while
# the g-code that told it goes on: the rest of a script, a second command
# of the same request
def test_start_is_a_print_at_once(m):
    sd_dir = m.sd.sdcard_dirname
    good = ["G1 X2", "G1 X3"]
    begins = ("LOAD_FILAMENT", "CHANGE_FILAMENT", "COLD_PULL",
              "CALIBRATE_PRINTER", "INDX_DOCK_CALIBRATE", "T1")
    for how in ("SDCARD_PRINT_FILE", "M24"):
        for then in ("run", "reset", "M25"):
            m = Machine(sd_dir)
            tc = host_changer(m)
            add_maintenance(m)
            m.printer.objects['print_stats'] = m.stats
            m.printer.objects['virtual_sdcard'] = m.sd
            what = "%s, then %s" % (how, then)
            check(gate_says(m, tc, "LOAD_FILAMENT") is None, "at idle")
            if how == "M24":
                m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
                check(gate_says(m, tc, "LOAD_FILAMENT") is None,
                      "a file that is only selected")
                m.sd.cmd_M24(m.gcmd())
            else:
                m.sd.cmd_SDCARD_PRINT_FILE(m.gcmd(FILENAME="good.gcode"))
            check(not m.gcode.ran and m.sd.is_active()
                  and tc.current_job() == (1, "file", "printing")
                  and m.stats.job_count == 1, "%s: %s, job %s, ran %s"
                  % (what, m.stats.state, tc.current_job(), m.gcode.ran))
            for command in begins:
                check("print" in (gate_says(m, tc, command) or ""),
                      "%s: %s is let in" % (what, command))
            if then == "run":
                m.reactor.run()
                check(m.gcode.ran == good and m.stats.state == 'complete',
                      "%s: ran %s, %s" % (what, m.gcode.ran, m.stats.state))
            else:
                # (do_pause waits for the worker)
                m.reactor.pause = lambda waketime: m.reactor.run()
                if then == "reset":
                    m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
                else:
                    m.sd.cmd_M25(m.gcmd())
                    check(tc.current_job() == (1, "file", "paused"),
                          "%s: job %s" % (what, tc.current_job()))
                    # ... and M24 goes on with it, at once too
                    m.sd.cmd_M24(m.gcmd())
                    check(tc.current_job() == (1, "file", "printing"),
                          "%s, M24: job %s" % (what, tc.current_job()))
                    m.reactor.run()
                    check(m.gcode.ran == good, "%s: ran %s"
                          % (what, m.gcode.ran))
            check(tc.current_job()[2] == "none" and m.stats.job_count == 1
                  and gate_says(m, tc, "LOAD_FILAMENT") is None,
                  "%s, at the end: job %s, %d jobs, a load: %s"
                  % (what, tc.current_job(), m.stats.job_count,
                     gate_says(m, tc, "LOAD_FILAMENT")))
    # A file that is gone, or cut short, before its first line: a print
    # that failed, and the printer is free again
    m = Machine(sd_dir)
    tc = host_changer(m)
    m.printer.objects['print_stats'] = m.stats
    m.sd.cmd_SDCARD_PRINT_FILE(m.gcmd(FILENAME="good.gcode"))
    m.sd.file_size += 100
    m.sd.current_file.seek(0, os.SEEK_END)
    m.sd.file_position = m.sd.current_file.tell()
    m.reactor.run()
    check(m.stats.state == 'error' and tc.current_job()[2] == "none"
          and m.stats.job_count == 1, "a start that failed: %s, job %s"
          % (m.stats.state, tc.current_job()))

# (#373) The pause of a print that is still there is not cleared by a
# command, and stays if a macro clears it: a file would go on out of the
# waste bin through its wall, with a hand at the tool, and a PAUSE or an M600
# would park the head there.  It ends with that print.
def test_clear_pause(m):
    sd_dir = m.sd.sdcard_dirname
    for how in ("a file", "M25", "a host's print"):
        for step in ("unloaded", "loaded"):
            m, tc, p, dispatch, change = paused_change(sd_dir, how, step)
            what = "at '%s' in %s" % (step, how)
            said = gate_says(m, tc, "CLEAR_PAUSE") or ""
            check("isn't finished" in said and "CANCEL_PRINT" in said,
                  "CLEAR_PAUSE %s: '%s'" % (what, said))
            for end in ("cancel", "reset", "answer"):
                m, tc, p, dispatch, change = paused_change(sd_dir, how, step)
                del m.gcode.responses[:]
                m.pr.cmd_CLEAR_PAUSE(m.gcmd())
                check("The pause stays" in " ".join(m.gcode.responses)
                      and m.pr.is_paused and tc.get_hands_on() is not None,
                      "a macro's CLEAR_PAUSE %s: %s" % (
                          what, m.gcode.responses))
                resume_declined(m, p, dispatch, "after a macro's CLEAR_PAUSE "
                                + what, *NOT_DONE)
                if how != "a host's print":
                    sd_refused(m, m.sd.cmd_M24, "M24 after a macro's"
                               " CLEAR_PAUSE " + what, "PAUSE", "RESUME")
                check(p.status['indx_nozzle_cleaner'].in_cleaner, "the bin")
                if end == "answer":
                    # The change goes on as if nothing had been cleared
                    del m.gcode.ran[:], m.gcode.responses[:]
                    if step == "unloaded":
                        p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (change.pause,))
                    p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
                    goes_on(m, how, "the change after a macro's CLEAR_PAUSE")
                    continue
                if how == "a host's print":
                    host_print(m, tc, "end")
                elif end == "cancel":
                    m.cancel()
                else:
                    m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
                check(not m.pr.is_paused and tc.get_hands_on() is None,
                      "the pause %s after the %s" % (what, end))
                m.start("good.gcode")
                check(m.gcode.ran[-2:] == ["G1 X2", "G1 X3"],
                      "a print after that: %s" % (m.gcode.ran,))
    # A change whose last moves stopped, and that RESUME went on with, is
    # done: a later M25 of that print goes on with M24, also in the bin
    m, tc, p, dispatch, change = paused_change(sd_dir, "M25", "loaded")
    change['step'] = "resuming"
    p.run("G12 S91")
    dispatch.run_script_from_command("RESUME")
    m.sd.do_pause = lambda: None
    p.status['indx_nozzle_cleaner']['in_cleaner'] = True
    check(tc.get_change_waits() is None, "a change that is done")
    # A plain pause of a file: RESUME or a cancel ends it.  Once the file
    # is unloaded, and for a host's, CLEAR_PAUSE does
    for how in ("PAUSE", "M25 and PAUSE"):
        m = Machine(sd_dir)
        tc = host_changer(m)
        m.printer.objects['print_stats'] = m.stats
        paused_print(m, how)
        said = gate_says(m, tc, "CLEAR_PAUSE") or ""
        check("RESUME" in said and "CANCEL_PRINT" in said,
              "CLEAR_PAUSE after %s: '%s'" % (how, said))
        # (one that a macro clears stays, and RESUME goes on.  The next
        # pause is none that was cleared)
        m.pr.cmd_CLEAR_PAUSE(m.gcmd())
        check(m.pr.is_paused and refused(m.sd.cmd_M24, m.gcmd()) is not None,
              "a macro's CLEAR_PAUSE after %s" % (how,))
        m.pr.cmd_RESUME(m.gcmd())
        m.reactor.run()
        check(m.stats.state == 'complete' and not m.pr.is_paused,
              "RESUME after that: %s" % (m.stats.state,))
        paused_print(m, how)
        m.sd.cmd_SDCARD_RESET_FILE(m.gcmd())
        check(m.pr.is_paused and gate_says(m, tc, "CLEAR_PAUSE") is None,
              "CLEAR_PAUSE after %s and a reset" % (how,))
    for states in ([], ["start"], ["start", "pause"], ["start", "end"]):
        m = Machine(sd_dir)
        tc = host_changer(m)
        m.printer.objects['print_stats'] = m.stats
        for state in states[:1]:
            host_print(m, tc, state)
        m.pr.cmd_PAUSE(m.gcmd())
        for state in states[1:]:
            host_print(m, tc, state)
        check(gate_says(m, tc, "CLEAR_PAUSE") is None,
              "CLEAR_PAUSE of a host's %s" % (states,))

# (#361) All moves of the extruder alone, from the pause of a print to where
# it goes on: with a flexible filament none pushes or pulls faster than
# half of what another one is moved at, whichever macro makes it.  A speed
# in printer.cfg that is lower stays, and that of another filament is the
# one of the configuration again.
def extruder_moves(p):
    found = [re.match(r"G1 E(\S+) F(\S+)$", line) for line in p.ran]
    del p.ran[:]
    return [(float(m.group(1)), float(m.group(2)) / 60.)
            for m in found if m]

def test_soft_filament_client_moves(m):
    sd_dir = m.sd.sdcard_dirname
    for conf, retract, unretract in (
            ({}, 35., 35.),
            ({'variable_speed_retract': "10", 'variable_speed_unretract':
              "20.0"}, 10., 20.),
            ({'variable_speed_retract': "60.", 'variable_speed_unretract':
              "12.5"}, 60., 12.5)):
        for how in ("PAUSE", "M600", "M25 and M600", "M25 and PAUSE"):
            m, tc, p, dispatch = resume_machine(sd_dir)
            p.configure_client(**conf)
            p.status['extruder']['target'] = 240.
            # (one print after the other: nothing is left of the first)
            for soft in (True, False, True):
                p.status['filaments']['is_flexible'] = soft
                what = "%s, flexible %s, %s" % (how, soft, conf)
                command = how.split()[-1]
                if how.startswith("M25"):
                    start_m25(m)
                    del p.ran[:]
                    p.run(command)
                else:
                    del p.ran[:]
                    m.gcode.on_line = lambda script: (
                        script == "M25" and p.run(command))
                    m.start("m25.gcode")
                    m.gcode.on_line = None
                most = 17.5 if soft else 1000.
                moves = extruder_moves(p)
                check(m.pr.is_paused
                      and moves[0] == (-1., min(retract, most)),
                      "the pause of %s: %s" % (what, moves))
                if command == "M600":
                    check((moves[-2:] == [(-50., 10.), (-5., 7.5)]) == soft,
                          "the unload of %s: %s" % (what, moves))
                    change = p.status["gcode_macro M600"]
                    p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (change.pause,))
                    half = .5 if soft else 1.
                    check(extruder_moves(p) == [(15., 10. * half),
                                                (25., 15. * half)],
                          "the load of %s" % (what,))
                    p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
                    back = [(-1., 35. * half)]
                else:
                    dispatch.run_script_from_command("RESUME")
                    back = []
                moves = extruder_moves(p)
                check(moves == back + [(1., min(unretract, most))],
                      "the resume of %s: %s" % (what, moves))
                m.reactor.run()
                check(m.stats.state == 'complete', "the end of %s: %s"
                      % (what, m.stats.state))

# (#297) No print starts while somebody may have a hand at the tools or at
# the head: a load, a change or a cold pull that waits for an answer, the
# calibration, a dock that is calibrated by hand.  The macros are the real
# ones, and what the virtual SD card asks is what they keep.
class FakeMacro:
    def __init__(self, macros, section):
        self.macros, self.section = macros, section
    def get_status(self, eventtime):
        return self.macros.status[self.section]

def add_maintenance(m):
    p = maintenance_test.unload_printer()
    for section in p.status:
        if section.startswith("gcode_macro "):
            m.printer.objects[section] = FakeMacro(p, section)
    return p

HANDS_ON = [
    ("COLD_PULL TOOL=1", "a cold pull", "_COLD_PULL_ABORT"),
    ("COLD_PULL TOOL=1\n_COLD_PULL_PICK", "a cold pull",
     "_COLD_PULL_ABORT"),
    ("LOAD_FILAMENT TOOL=1", "a filament load", "_LOAD_FILAMENT_ABORT"),
    # (whether the filament came out)
    ("LOAD_FILAMENT TOOL=1\n_LOAD_FILAMENT_RUN", "a filament load",
     "_LOAD_FILAMENT_ABORT"),
    ("CHANGE_FILAMENT TOOL=1", "a filament change",
     "_CHANGE_FILAMENT_ABORT"),
    ("CHANGE_ALL TOOLS=0,1", "several tools", "_CHANGE_ALL_ABORT"),
    ("CALIBRATE_PRINTER STEP=home", "the calibration", "_CAL_STOP"),
    ("INDX_DOCK_CALIBRATE DOCK=2", "dock 2 is being calibrated by hand",
     "INDX_DOCK_ABORT")]

def test_hands_on_sd_start(m):
    sd_dir = m.sd.sdcard_dirname
    good = ["G1 X2", "G1 X3"]
    for begin, waits, end in HANDS_ON:
        m = Machine(sd_dir)
        tc = host_changer(m)
        p = add_maintenance(m)
        what = " after %s" % (begin.replace("\n", ", "),)
        # A file that was selected before
        m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
        if begin.startswith("INDX_"):
            tc.calibrating = 2
        else:
            p.run(begin)
        kept = {name: dict(status) for name, status in p.status.items()
                if name.startswith("gcode_macro ")}
        sd_refused(m, m.sd.cmd_M24, "M24" + what, waits, end)
        sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE,
                   "SDCARD_PRINT_FILE" + what, waits, end)
        # ... nor a print of a host, which may hand it to the SD card
        # (#396)
        host_refused(m, tc, "start", "cancel", what, waits, end)
        # ... nor one by the pause or resume of a print that was not seen:
        # PAUSE and M600 of a print are let in, and would move the head
        host_refused(m, tc, "pause", "paused", what, waits, end)
        host_refused(m, tc, "resume", "paused", what, waits, end)
        m.printer.objects['gcode_io'].is_dispatching = True
        sd_refused(m, m.sd.cmd_M24, "the host's M24" + what, waits, end)
        m.printer.objects['gcode_io'].is_dispatching = False
        host_print(m, tc, "end")
        check(kept == {name: dict(status) for name, status
                       in p.status.items() if name in kept},
              "a refusal%s changed what waits" % (what,))
        # Once it is over, that file and any other start
        if begin.startswith("INDX_"):
            tc.calibrating = None
        else:
            p.run(end)
        check(tc.get_hands_on() is None, "%s left '%s'"
              % (end, tc.get_hands_on()))
        m.sd.cmd_M24(m.gcmd())
        m.reactor.run()
        check(m.gcode.ran == good and m.stats.state == 'complete',
              "M24 after %s: ran %s, %s" % (end, m.gcode.ran, m.stats.state))
        m.start("good.gcode")
        check(m.gcode.ran == good * 2, "SDCARD_PRINT_FILE after %s: ran %s"
              % (end, m.gcode.ran))

# Nor while a hand puts a nozzle back that the head has lost, or with one in
# the head that nobody knows: the first moves of a print are a home and a
# tool change.  A print that waits for its time does not start either.
def test_lost_nozzle_sd_start(m):
    sd_dir = m.sd.sdcard_dirname
    good = ["G1 X2", "G1 X3"]
    def lost(tc):
        tc.tool, tc.notice = None, "The head lost the nozzle of T3"
    def unknown(tc):
        tc.tool, tc.unknown_nozzle = None, True
    for begin, waits, end in (
            (lost, "the head lost the nozzle of T3", "INDX_PICK_TOOL"),
            (unknown, "doesn't know which nozzle", "INDX_PARK_NOZZLE")):
        what = " with a nozzle that is %s" % (begin.__name__,)
        def machine():
            m = Machine(sd_dir)
            m.printer.objects['print_stats'] = m.stats
            tc = host_changer(m)
            return m, tc, Later(m, tc)
        m, tc, p = machine()
        m.sd.cmd_M23(m.gcmd(raw="good.gcode"))
        begin(tc)
        sd_refused(m, m.sd.cmd_M24, "M24" + what, waits, end)
        sd_refused(m, m.sd.cmd_SDCARD_PRINT_FILE, "SDCARD_PRINT_FILE" + what,
                   waits, end)
        host_refused(m, tc, "start", "cancel", what, waits, end)
        msg = refused(p.set)
        check(msg is not None and waits in msg and not p.status[p.MACRO].file,
              "PRINT_AFTER%s: %s" % (what, msg))
        # (as INDX_PICK_TOOL and INDX_SET_TOOL leave it)
        tc.tool, tc.unknown_nozzle, tc.notice = 3, False, None
        m.sd.cmd_M24(m.gcmd())
        m.reactor.run()
        check(m.gcode.ran == good and m.stats.state == 'complete',
              "M24 after%s: ran %s, %s" % (what, m.gcode.ran, m.stats.state))
        # It fell off while a print was waiting for its time
        m, tc, p = machine()
        p.set()
        begin(tc)
        msg = refused(p.fire)
        check(msg is not None and "good.gcode wasn't started" in msg
              and waits in msg and end in msg and not m.gcode.ran
              and m.stats.state == 'standby' and not p.status[p.MACRO].file,
              "a delayed print%s: %s, ran %s" % (what, msg, m.gcode.ran))

# The same as start_m25() with a file that a host hands to the SD card
def start_handed_m25(m, tc):
    gcode_io = m.printer.objects['gcode_io']
    gcode_io.is_dispatching = True
    host_print(m, tc, "start")
    m.sd.cmd_M23(m.gcmd(raw="m25.gcode"))
    m.gcode.on_line = lambda script: (
        script == "M25" and m.sd.cmd_M25(m.gcmd()))
    m.sd.cmd_M24(m.gcmd())
    m.reactor.run()
    m.gcode.on_line = None
    gcode_io.is_dispatching = False
    check(m.stats.state == 'paused' and tc.host_job() == "running",
          "M25 in a host's file: %s" % (m.stats.state,))
    del m.gcode.ran[:], m.gcode.responses[:]

# (#397) An M24 that is refused heats nothing, also after the idle timeout
# has switched the nozzle off in the M25: the temperature stays noted for
# the M24 that goes on with the print
def test_m24_refused_is_cold(m):
    sd_dir = m.sd.sdcard_dirname
    def change(m, tc, p):
        p.status["gcode_macro M600"].update(step="unloaded", job=tc.job.number)
    def host(*states):
        def begin(m, tc, p):
            for state in states:
                host_print(m, tc, state)
        return begin
    end = lambda m, tc, p: host_print(m, tc, "end")
    done = lambda m, tc, p: p.status["gcode_macro M600"].update(step="")
    class Aborting:
        aborting, cleaning = True, False
    def stop(m, tc, p):
        m.printer.objects['soft_cancel'] = Aborting()
    stopped = lambda m, tc, p: m.printer.objects.pop('soft_cancel')
    for what, begin, over, said in (
            ("a host prints", host("start"), end, "running"),
            ("a host's print is paused", host("start", "pause"), end,
             "paused"),
            ("a filament change is not done", change, done,
             "filament change"),
            ("a print is being stopped", stop, stopped, "being stopped")):
        m, tc, p, dispatch = resume_machine(sd_dir)
        tc.job = tc.print_job
        start_m25(m)
        p.status['extruder'].update(target=239.)
        p.idle()
        note = dict(p.status["gcode_macro M24"])
        check(p.status['extruder'].target == 0. and note['temp'] == 239.,
              "the timeout in the M25: %s" % (note,))
        begin(m, tc, p)
        position = m.sd.file_position
        for again in range(2):
            del p.ran[:]
            msg = refused(p.run, "M24")
            check(msg is not None and said in msg
                  and p.ran == ["_SDCARD_CHECK_RESUME"]
                  and p.status['extruder'].target == 0.
                  and dict(p.status["gcode_macro M24"]) == note
                  and m.stats.state == 'paused' and not m.sd.is_active()
                  and m.sd.file_position == position,
                  "M24 while %s: '%s', ran %s, %s"
                  % (what, msg, p.ran, p.status["gcode_macro M24"]))
        over(m, tc, p)
        del p.ran[:]
        p.run("M24")
        m.reactor.run()
        check([l for l in p.ran if l.startswith("M")]
              == ["M109 S239.0", "M24.1"]
              and p.status["gcode_macro M24"].temp == 0,
              "M24 after %s: %s" % (what, p.ran))
        ran_rest(m, "M24 after " + what)
    # The wait for the temperature that ends with an error (the nozzle is
    # lost, a soft abort): the next M24 heats again
    m, tc, p, dispatch = resume_machine(sd_dir)
    start_m25(m)
    p.idle()
    heat = p.on["M109"]
    def fail(p):
        raise CommandError("no heat")
    p.on["M109"] = fail
    check(refused(p.run, "M24") == "no heat"
          and p.status["gcode_macro M24"].temp == 215.
          and m.stats.state == 'paused', "an M24 whose wait ends: %s"
          % (p.status["gcode_macro M24"],))
    p.on["M109"] = heat
    p.run("M24")
    m.reactor.run()
    ran_rest(m, "the M24 after that")
    # The host itself goes on with the print that it handed to the SD card
    m, tc, p, dispatch = resume_machine(sd_dir)
    start_handed_m25(m, tc)
    p.idle()
    msg = refused(p.run, "M24")
    check(msg is not None and "running" in msg
          and p.status['extruder'].target == 0., "M24 of somebody else: %s,"
          " %s" % (msg, p.ran))
    m.printer.objects['gcode_io'].is_dispatching = True
    p.run("M24")
    m.reactor.run()
    check("M109 S215.0" in p.ran, "the host's M24: %s" % (p.ran,))
    ran_rest(m, "the host's M24 after the idle timeout")

# (#408) What klipper keeps of the pause of a print that its host has
# ended is not the next print's: no filament change begins on it, and
# PAUSE pauses the print that runs
def test_next_print_in_an_old_pause(m):
    sd_dir = m.sd.sdcard_dirname
    def old_pause(idle=True, *states):
        m, tc, p, dispatch = resume_machine(sd_dir)
        class Heater:
            def get_temp(self, eventtime):
                target = p.status['extruder'].target
                return target, target
        tc.heater, tc.gcode = Heater(), dispatch
        host_print(m, tc, "start")
        p.status['extruder'].update(target=239., temperature=239.)
        p.run("PAUSE")
        if idle:
            p.idle()
        for state in states or ("end", "start"):
            host_print(m, tc, state)
        p.status['extruder'].update(target=205., temperature=205.)
        del p.ran[:], m.gcode.responses[:]
        return m, tc, p, dispatch
    status = lambda m: m.pr.get_status(0.)
    for idle in (False, True):
        for states in (("end", "start"), ("start",)):
            what = "(idle %s, %s)" % (idle, states)
            m, tc, p, dispatch = old_pause(idle, *states)
            check(status(m)['print_gone'] and status(m)['is_paused']
                  and tc.current_job()[1:] == ("host", "printing"),
                  "the next print %s: %s, %s"
                  % (what, status(m), tc.current_job()))
            change = dict(p.status["gcode_macro M600"])
            for command in ("M600", "M600 TOOL=0"):
                try:
                    msg = p.run(command)
                except harness.Refused as e:
                    msg = str(e)
                check(msg is not None and "CLEAR_PAUSE" in msg and not p.ran
                      and dict(p.status["gcode_macro M600"]) == change
                      and p.status['extruder'].target == 205.,
                      "%s in the next print %s: '%s', ran %s"
                      % (command, what, msg, p.ran))
            # As it says, and as a runout does it: a pause of this print
            for command in ("CLEAR_PAUSE", "PAUSE", "send_pause_command"):
                m, tc, p, dispatch = old_pause(idle, *states)
                count = m.pr.pause_count
                if command == "CLEAR_PAUSE":
                    m.pr.cmd_CLEAR_PAUSE(m.gcmd())
                    check(not status(m)['is_paused']
                          and not status(m)['print_gone'], "CLEAR_PAUSE")
                else:
                    if command == "send_pause_command":
                        m.pr.send_pause_command()
                    p.run("PAUSE")
                    check(status(m) == {'is_paused': True, 'pause_count':
                                        count + 1, 'paused_tool': 0,
                                        'paused_in_bin': False,
                                        'print_gone': False,
                                        'cancel_job': None,
                                        'pause_job': None}
                          and "action:paused" in " ".join(m.gcode.responses)
                          and tc.current_job()[1:] == ("host", "paused"),
                          "%s in the next print %s: %s, %s"
                          % (command, what, status(m), tc.current_job()))
                p.run("M600")
                change = p.status["gcode_macro M600"]
                check(change.step == "unloaded" and change.temp == 205.
                      and change.pause == count + 1
                      and change.job == tc.current_job()[0]
                      and "M109 S239.0" not in p.ran,
                      "M600 after %s %s: %s" % (command, what, change))
                p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (change.pause,))
                del m.gcode.responses[:]
                p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
                goes_on(m, "a host's print", "the end of that change " + what)
    # A pause whose print is gone, with no print: PAUSE has nothing to do
    m, tc, p, dispatch = old_pause(True, "end")
    count = m.pr.pause_count
    m.pr.cmd_PAUSE(m.gcmd())
    check(m.pr.pause_count == count and status(m)['print_gone'],
          "PAUSE after the print: %s" % (status(m),))
    # ... and the idle timeout turns off what is left on
    check("TURN_OFF_HEATERS" in p.idle(), "the timeout after the print: %s"
          % (p.ran,))
    # The timeout in the pause that the next print has in its host: noted
    # for that one (HOST_PRINT STATE=resume), not for RESUME
    m, tc, p, dispatch = old_pause(False)
    host_print(m, tc, "pause")
    p.status['indx_toolchanger'].update(host_paused=True)
    check(p.idle() == ["HOST_PRINT STATE=pause TEMP=205.0", "M104 S0"],
          "the timeout in the host's pause: %s" % (p.ran,))
    # A PAUSE, or the change of M600, in that pause goes on at what was
    # noted, as in one of M25 (#258), and RESUME heats the nozzle to it.  One
    # without the timeout, and one in a later pause, does not
    p.status['filaments'] = harness.Status(known=False, nozzle=0.)
    # (as get_status() of the tool changer has them)
    look = lambda: p.status['indx_toolchanger'].update(
        host_paused=tc.from_host.paused,
        host_pause_temp=tc.from_host.pause_temp)
    for path in ("PAUSE", "M600"):
        for timeouts in (0, 1, 2):
            what = "%s in a host's pause, %d timeouts" % (path, timeouts)
            host_print(m, tc, "pause")
            p.status['extruder']['target'] = 205.
            for i in range(timeouts):
                look()
                if "HOST_PRINT STATE=pause TEMP=205.0" in p.idle():
                    tc.cmd_HOST_PRINT(m.gcmd(STATE="pause", TEMP=205.))
            look()
            check(p.status['indx_toolchanger']['host_pause_temp']
                  == (205. if timeouts else 0.), "%s: noted %s"
                  % (what, p.status['indx_toolchanger']))
            p.run(path)
            last = p.status["gcode_macro RESUME"]
            check(last.last_extruder_temp == {'restore': True, 'temp': 205.}
                  and bool(last.idle_state) == (timeouts > 0),
                  "%s: RESUME restores %s" % (what, last))
            if path == "M600":
                change = p.status["gcode_macro M600"]
                check(change.temp == 205., "%s: the change is made at %s C"
                      % (what, change.temp))
                p.run("_PRINT_CHANGE_LOAD PAUSE=%d" % (change.pause,))
                p.run("_PRINT_CHANGE_RESUME PAUSE=%d" % (change.pause,))
            else:
                p.run("RESUME")
            look()
            check(p.status['extruder'].target == 205.
                  and not status(m)['is_paused']
                  and tc.current_job()[1:] == ("host", "printing")
                  and not p.status['indx_toolchanger']['host_pause_temp'],
                  "%s: goes on at %s, %s" % (what, p.status['extruder'],
                                             tc.current_job()))
    # What a pause has left for a RESUME that never came, as the host has
    # canceled the print, is not that of the next one: a nozzle that is off at
    # its pause, and is heated by hand, stays as it was set
    for begins in ("pause", "resume"):
        m, tc, p, dispatch = resume_machine(sd_dir)
        p.status['filaments'] = harness.Status(known=False, nozzle=0.)
        host_print(m, tc, "start")
        p.status['extruder']['target'] = 205.
        if begins == "pause":
            host_print(m, tc, "pause")
            tc.cmd_HOST_PRINT(m.gcmd(STATE="pause", TEMP=205.))
            p.status['extruder']['target'] = 0.
        p.status['indx_toolchanger'].update(
            host_paused=tc.from_host.paused,
            host_pause_temp=tc.from_host.pause_temp)
        p.run("PAUSE")
        p.idle()
        check(p.status["gcode_macro RESUME"].idle_state, "the idle timeout")
        host_print(m, tc, "end")
        host_print(m, tc, "start")
        p.status['indx_toolchanger'].update(host_paused=False,
                                            host_pause_temp=0.)
        p.status['extruder']['target'] = 0.
        p.run("PAUSE")
        p.run("M109 S203")
        p.run("RESUME")
        check(p.status['extruder'].target == 203. and not status(m)['is_paused'],
              "RESUME in the print after one that was canceled in its host: %s,"
              " ran %s" % (p.status['extruder'], p.ran))
    # A PAUSE at idle is the pause of the print that is only seen later
    m, tc, p, dispatch = resume_machine(sd_dir)
    host_print(m, tc, "pause")
    p.run("PAUSE")
    check(not status(m)['print_gone']
          and tc.current_job()[1:] == ("host", "paused"),
          "a pause of the same print: %s, %s"
          % (status(m), tc.current_job()))
    # (which ends both, whoever paused it: test_host_resumes)
    host_print(m, tc, "resume")
    check(not status(m)['is_paused']
          and tc.current_job()[1:] == ("host", "printing"),
          "a resume of the same print: %s, %s"
          % (status(m), tc.current_job()))

# (#404) A file that M25 has paused is no print that a runout stops, also
# if a host handed it to the SD card and the printer still moves.  Once it
# goes on, the runout is found, once.
class NoFilament:
    state, enabled = "no_filament", True
    def __init__(self, tool):
        self.tool = tool
class RunoutGcode:
    create_template_context = dict
    def render(self, context):
        return "M600 TOOL=%d" % (context['tool'],)
# The filament sensors of a printer that moves, whose tools are all empty.
# Returns them, and their next look with what it asks for.
def runout_sensors(m, tc):
    tc.tool, tc.busy = 0, False
    tc.note_print_tool()
    m.printer.objects['idle_timeout'].status['state'] = "Printing"
    m.gcode.mutex = PtyMutex()
    m.reactor.register_callback = (
        lambda cb: m.reactor.register_timer(cb, 0.))
    s = object.__new__(indx_filament_sensors.IndxFilamentSensors)
    s.gcode, s.reactor, s.printer, s.name = (m.gcode, m.reactor, m.printer,
                                             "test")
    s.sensors = [NoFilament(tool) for tool in range(8)]
    s.handled, s.handled_job = set(), tc.current_job()[0]
    s.was_printing = True
    s.runout_gcode, s.runout_pause = RunoutGcode(), True
    def look():
        s._check_runout()
        work, m.reactor.timers = m.reactor.timers, []
        for callback in work:
            callback(0.)
    return s, look

def test_runout_in_m25(m):
    sd_dir = m.sd.sdcard_dirname
    for handed in (False, True):
        m, tc, p, dispatch = resume_machine(sd_dir)
        if handed:
            start_handed_m25(m, tc)
        else:
            start_m25(m)
        s, look = runout_sensors(m, tc)
        ran = lambda: [l for l in m.gcode.ran if "M600" in l]
        for i in range(3):
            look()
        what = "(handed over by a host: %s)" % (handed,)
        check(not ran() and tc.current_job()[1:] == ("file", "paused")
              and not m.pr.is_paused, "a runout in the M25 %s: %s, %s"
              % (what, m.gcode.ran, tc.current_job()))
        # A runout that was seen just before the M25, and has its turn now
        s.handled.add(0)
        s._runout(0, tc.current_job()[0])
        check(not ran() and 0 not in s.handled, "a runout seen before the"
              " M25 %s: %s" % (what, m.gcode.ran))
        # The operator may change the filament in it all the same
        # (test_m600_after_m25).  The print goes on, and is stopped once.
        m.stats.note_start()
        for i in range(3):
            look()
        check(ran() == ["M600 TOOL=0\nM400"], "the runout after the M24 %s:"
              " %s" % (what, m.gcode.ran))

# A line of the file has failed, and its on_error_gcode has not had its turn
# yet: that print is over, and its runout stops nothing
def test_runout_in_a_failing_file(m):
    m, tc, p, dispatch = resume_machine(m.sd.sdcard_dirname)
    s, look = runout_sensors(m, tc)
    m.gcode.mutex.test = lambda: False
    ran, seen = lambda: [l for l in m.gcode.ran if "M600" in l], []
    on_error = m.sd.on_error_gcode.render
    def render():
        seen.append(tc.is_printing())
        for i in range(3):
            look()
        seen.append(ran())
        return on_error()
    m.sd.on_error_gcode.render = render
    m.start("bad.gcode")
    check(seen == [False, []] and not ran()
          and m.stats.state == "error",
          "a runout as the file fails: %s, ran %s" % (seen, m.gcode.ran))

# (#408) The runout of a print that runs in the old pause of another one
# is found, and stops it: M600 is refused, and PAUSE pauses that print
def test_runout_in_an_old_pause(m):
    m, tc, p, dispatch = resume_machine(m.sd.sdcard_dirname)
    host_print(m, tc, "start")
    p.run("PAUSE")
    host_print(m, tc, "end")
    host_print(m, tc, "start")
    s, look = runout_sensors(m, tc)
    m.gcode.on_line = lambda script: p.run(script.split("\n")[0])
    del p.ran[:], m.gcode.ran[:]
    look()
    ran = lambda: [l for l in m.gcode.ran if "STATE" not in l]
    check(ran() == ["M600 TOOL=0\nM400", "PAUSE\nM400"]
          and not [l for l in p.ran if l.startswith("G12")]
          and tc.current_job()[1:] == ("host", "paused")
          and not m.pr.get_status(0.)['print_gone'] and s.handled == {0},
          "the runout: %s, %s, %s" % (m.gcode.ran, tc.current_job(), p.ran))
    look()
    check(len(ran()) == 2, "a second time: %s" % (m.gcode.ran,))

# (#304) A name that is missing or empty is an error of the command, as
# klippy's parser of commands tells it: klippy goes on, and the file that
# was selected stays selected
class DispatchPrinter:
    def __init__(self):
        self.shutdown = None
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return self
    def mutex(self):
        return None
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        pass
    def invoke_shutdown(self, msg):
        self.shutdown = msg

def test_no_filename(m):
    printer = DispatchPrinter()
    dispatch = klippy_gcode.GCodeDispatch(printer)
    for cmd in ("M23", "M24", "M26", "M27", "SDCARD_PRINT_FILE"):
        dispatch.register_command(cmd, getattr(m.sd, "cmd_" + cmd))
    dispatch.is_printer_ready = True
    dispatch.gcode_handlers = dispatch.ready_gcode_handlers
    def run(line):
        try:
            dispatch.run_script_from_command(line)
        except klippy_gcode.CommandError as e:
            return str(e)
        except Exception as e:
            check(False, "'%s': %r, shutdown '%s'"
                  % (line, e, printer.shutdown))
    logging.disable(logging.CRITICAL)
    os.makedirs(os.path.join(m.sd.sdcard_dirname, "sub"), exist_ok=True)
    with open(os.path.join(m.sd.sdcard_dirname, "sub", "a b.gcode"),
              "w") as f:
        f.write("G1 X7\n")
    check(run("M23 good.gcode") is None and run("M26 S6") is None,
          "M23 and M26")
    before = sd_state(m)
    for line in ('SDCARD_PRINT_FILE FILENAME=""',
                 'SDCARD_PRINT_FILE FILENAME=', 'SDCARD_PRINT_FILE',
                 'SDCARD_PRINT_FILE FILENAME=/',
                 'SDCARD_PRINT_FILE FILENAME=" "'):
        msg = run(line)
        m.reactor.run()
        check(msg is not None and "FILENAME" in msg
              and printer.shutdown is None and sd_state(m) == before
              and not m.gcode.ran, "'%s': '%s', shutdown '%s', %s, was %s"
              % (line, msg, printer.shutdown, sd_state(m), before))
    # What was selected goes on from there
    check(run("M24") is None, "M24 after that")
    m.reactor.run()
    check(m.gcode.ran == ["G1 X3"], "M24 after that ran %s" % (m.gcode.ran,))
    # A name in a folder, also with the slash that some hosts send
    for line in ('SDCARD_PRINT_FILE FILENAME="sub/a b.gcode"',
                 'SDCARD_PRINT_FILE FILENAME="/sub/a b.gcode"'):
        del m.gcode.ran[:]
        msg = run(line)
        m.reactor.run()
        check(msg is None and m.gcode.ran == ["G1 X7"]
              and m.stats.state == 'complete',
              "'%s': '%s', ran %s" % (line, msg, m.gcode.ran))
    # The other commands with nothing behind them: errors as well.  (A
    # M23 that fails leaves no file selected, so that the M24 that a host
    # sends after it does not print the one before.)
    for line in ("M23", "M23 /", "M26", "M26 S"):
        msg = run(line)
        check(msg is not None and printer.shutdown is None,
              "'%s': '%s', shutdown '%s'" % (line, msg, printer.shutdown))
    del m.gcode.ran[:]
    for line in ("M27", "M24"):
        check(run(line) is None, line)
    m.reactor.run()
    check(not m.gcode.ran and printer.shutdown is None,
          "M24 without a file ran %s" % (m.gcode.ran,))
    logging.disable(logging.NOTSET)

# (#333) An entry of the SD card that is not there when it is looked at -
# a link to a file that was deleted, a file that goes away while the list
# is made - is no reason to print nothing, and none to shut down.  (#338)
# And the extension is one in any case, as for M23.
def test_sd_file_list(m):
    # (its own folder: links that lead nowhere)
    sd_dir = m.sd.sdcard_dirname = os.path.join(m.sd.sdcard_dirname, "list")
    os.makedirs(os.path.join(sd_dir, "Sub"))
    names = ("good.gcode", "UPPER.GCODE", "Sub/Mixed.GCode", "Sub/b.GCO",
             "c.G", "going.gcode", "notes.txt", "Sub/PICTURE.PNG", "gcode.zip")
    for name in names:
        with open(os.path.join(sd_dir, name), "w") as f:
            f.write("G1 X2\n")
    for name in ("gone.gcode", "Sub/gone.gcode"):
        os.symlink(os.path.join(sd_dir, "nowhere.gcode"),
                   os.path.join(sd_dir, name))
    printer = DispatchPrinter()
    dispatch = klippy_gcode.GCodeDispatch(printer)
    for cmd in ("M20", "M23", "M24", "SDCARD_PRINT_FILE"):
        dispatch.register_command(cmd, getattr(m.sd, "cmd_" + cmd))
    dispatch.is_printer_ready = True
    dispatch.gcode_handlers = dispatch.ready_gcode_handlers
    def run(line):
        del m.gcode.ran[:]
        try:
            dispatch.run_script_from_command(line)
        except klippy_gcode.CommandError as e:
            return str(e)
        except Exception as e:
            check(False, "'%s': %r, shutdown '%s'"
                  % (line, e, printer.shutdown))
        m.reactor.run()
        return None
    logging.disable(logging.CRITICAL)
    # One goes away between the look at the folder and the one at it
    real = os.path.getsize
    def getsize(path):
        if os.path.basename(path) == "going.gcode":
            raise FileNotFoundError(path)
        return real(path)
    virtual_sdcard.os.path.getsize = getsize
    try:
        listed = [name for name, size in m.sd.get_file_list(True)]
        check(listed == ["c.G", "good.gcode", "Sub/b.GCO", "Sub/Mixed.GCode",
                         "UPPER.GCODE"], "the files: %s" % (listed,))
        check([name for name, size in m.sd.get_file_list()]
              == ["c.G", "gcode.zip", "good.gcode", "notes.txt",
                  "UPPER.GCODE"], "M20: %s" % (m.sd.get_file_list(),))
        for name in ("good.gcode", "UPPER.GCODE", "upper.gcode", "c.g",
                     "Sub/Mixed.GCode", "/sub/mixed.gcode", "Sub/b.GCO"):
            msg = run('SDCARD_PRINT_FILE FILENAME="%s"' % (name,))
            check(msg is None and m.gcode.ran == ["G1 X2"]
                  and m.stats.state == 'complete' and printer.shutdown is None,
                  "%s: '%s', ran %s" % (name, msg, m.gcode.ran))
        check(run("M23 UPPER.GCODE") is None and run("M24") is None
              and m.gcode.ran == ["G1 X2"], "M23: ran %s" % (m.gcode.ran,))
        # What is not there, or no g-code, is an error of the command
        for name in ("gone.gcode", "Sub/gone.gcode", "going.gcode",
                     "notes.txt", "Sub/PICTURE.PNG", "gcode.zip"):
            msg = run('SDCARD_PRINT_FILE FILENAME="%s"' % (name,))
            check(msg == "Unable to open file" and not m.gcode.ran
                  and printer.shutdown is None, "%s: '%s', ran %s, '%s'"
                  % (name, msg, m.gcode.ran, printer.shutdown))
    finally:
        virtual_sdcard.os.path.getsize = real
        logging.disable(logging.NOTSET)

def test_no_changer_sd_start(m):
    # Without the INDX tool changer nothing knows of a host's print: the
    # file starts as it always did
    m.start("good.gcode")
    check(m.stats.state == 'complete', "without INDX: %s" % (m.stats.state,))

def main():
    with tempfile.TemporaryDirectory() as sd_dir:
        for name, text in (("bad.gcode", "G1 X1\nFAIL\nG1 X9\n"),
                           ("good.gcode", "G1 X2\nG1 X3\n"),
                           ("m25.gcode", "G1 X5\nM25\nG1 X80 Y90\n"),
                           ("start.gcode", START)):
            with open(os.path.join(sd_dir, name), "w") as f:
                f.write(text)
        for name, func in sorted(globals().items()):
            if name.startswith("test_"):
                func(Machine(sd_dir))
                print("ok   %s" % (name,))
    print("PASSED")

if __name__ == '__main__':
    main()
