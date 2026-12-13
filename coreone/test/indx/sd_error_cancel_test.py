#!/usr/bin/env python3
# The next print after one that stopped with an error: what the message of
# [virtual_sdcard] tells the user to do has to work with the CANCEL_PRINT
# of [pause_resume] (klippy/extras/virtual_sdcard.py, pause_resume.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import virtual_sdcard, pause_resume, print_stats

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class FakeMutex:
    def test(self):
        return False

class FakeGcode:
    error = CommandError
    def __init__(self):
        self.ran = []
        self.responses = []
        self.on_line = None
    def get_mutex(self):
        return FakeMutex()
    def run_script(self, script):
        self.ran.append(script)
        if self.on_line is not None:
            self.on_line(script)
        if script == "FAIL":
            raise CommandError("the command failed")
    run_script_from_command = run_script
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
    def send_event(self, event, *params):
        self.events.append(event)

class Machine:
    def __init__(self, sd_dir):
        self.printer = FakePrinter()
        self.gcode = FakeGcode()
        self.reactor = FakeReactor()
        stats = print_stats.PrintStats.__new__(print_stats.PrintStats)
        stats.gcode_move = FakeGcodeMove()
        stats.reactor = self.reactor
        stats.reset()
        self.stats = stats
        sd = virtual_sdcard.VirtualSD.__new__(virtual_sdcard.VirtualSD)
        sd.printer, sd.gcode, sd.reactor = self.printer, self.gcode, self.reactor
        sd.sdcard_dirname = sd_dir
        sd.current_file = None
        sd.file_position = sd.file_size = sd.next_file_position = 0
        sd.print_stats = stats
        sd.must_pause_work = sd.cmd_from_sd = False
        sd.work_timer = None
        sd.on_error_gcode = FakeTemplate()
        self.sd = sd
        pr = pause_resume.PauseResume.__new__(pause_resume.PauseResume)
        pr.printer, pr.gcode, pr.v_sd = self.printer, self.gcode, sd
        pr.recover_velocity = 50.
        pr.is_paused = pr.sd_paused = pr.pause_command_sent = False
        self.pr = pr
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
    check(refused(m.sd.cmd_SDCARD_PRINT_FILE,
                  m.gcmd(FILENAME="bad.gcode")) is not None,
          "a paused job is not overwritten")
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

def main():
    with tempfile.TemporaryDirectory() as sd_dir:
        for name, text in (("bad.gcode", "G1 X1\nFAIL\nG1 X9\n"),
                           ("good.gcode", "G1 X2\nG1 X3\n")):
            with open(os.path.join(sd_dir, name), "w") as f:
                f.write(text)
        for name, func in sorted(globals().items()):
            if name.startswith("test_"):
                func(Machine(sd_dir))
                print("ok   %s" % (name,))
    print("PASSED")

if __name__ == '__main__':
    main()
