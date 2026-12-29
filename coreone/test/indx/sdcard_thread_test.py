#!/usr/bin/env python3
# The file of a print is read by a thread (aio_executor.py), so that a disk
# that is slow to answer holds up neither the moves nor the heaters.  The
# rest of virtual_sdcard.py is to work with that as it did: errors of the
# disk, files that got shorter, a pause and a cancel while a read is on its
# way, and what the log gets when klippy shuts down.  And a print that comes
# to its end while a cancel or a pause waits for it to stop: it is complete.
#
# This runs klippy's own reactor, in real time, with its g-code, its SD
# card, [print_stats] and [aio_executor].  Only the disk is slow.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import errno, io, logging, os, sys, tempfile, threading, time, types

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(TEST_DIR)))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode as klippy_gcode, reactor
from extras import (aio_executor, filament_switch_sensor, gcode_macro,
                    indx_filament_sensors, pause_resume, print_stats,
                    virtual_sdcard)

# How long the disk takes for a read (s), and how long a loaded machine may
# take until klippy has its next turn
SLOW = .25
TURN = 2.
# More than two reads of virtual_sdcard.py
LINES = 3000

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class ConfigError(Exception):
    pass

class FakeConfig:
    error = ConfigError
    def __init__(self, printer, section, **values):
        self.printer, self.section = printer, section
        self.values = values
    def get_printer(self):
        return self.printer
    def get_name(self):
        return self.section
    def get(self, option, default=None, **limits):
        return self.values.get(option, default)
    getfloat = get

class FakeGcodeMove:
    class position:
        e = 0.
    def get_status(self, eventtime=None):
        return {'position': self.position, 'extrude_factor': 1.}

class FakeWebhooks:
    def register_endpoint(self, path, callback):
        pass

class Printer:
    config_error = ConfigError
    command_error = klippy_gcode.CommandError
    MODULES = {'gcode_macro': gcode_macro, 'print_stats': print_stats,
               'aio_executor': aio_executor}
    def __init__(self):
        self.reactor = reactor.Reactor()
        self.handlers, self.shutdowns = {}, []
        self.objects = {'gcode_move': FakeGcodeMove(),
                        'webhooks': FakeWebhooks()}
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return self.reactor
    def is_shutdown(self):
        return bool(self.shutdowns)
    def invoke_shutdown(self, msg):
        self.shutdowns.append(msg)
    def get_state_message(self):
        return "ready", "ready"
    def lookup_object(self, name, default=ConfigError):
        if default is ConfigError and name not in self.objects:
            raise ConfigError("no %s" % (name,))
        return self.objects.get(name, default)
    def load_object(self, config, name):
        if name not in self.objects:
            self.objects[name] = self.MODULES[name].load_config(
                FakeConfig(self, name))
        return self.objects[name]
    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)
    def send_event(self, event, *params):
        return [cb(*params) for cb in self.handlers.get(event, [])]

# A file on a disk that is slow, and that may fail from a byte on
class SlowFile(io.FileIO):
    disk = None
    def readinto(self, buf):
        self.disk.readers.add(threading.current_thread())
        self.disk.reads += 1
        self.disk.hold(self.disk.reads)
        time.sleep(self.disk.slow)
        if self.disk.watch:
            self.disk.wait_turn()
        if self.disk.bad is not None and self.tell() >= self.disk.bad:
            raise OSError(errno.EIO, "Input/output error")
        return io.FileIO.readinto(self, buf)
    def close(self):
        was_open = not self.closed
        if was_open:
            self.disk.hold("close")
        io.FileIO.close(self)
        if was_open and self.disk.close_fails:
            self.disk.failed_closes += 1
            raise OSError(errno.EIO, "close failed")

class Disk:
    close_fails, failed_closes = False, 0
    def __init__(self, slow=SLOW, bad=None, hold_at=None, watch=False):
        self.slow, self.bad, self.watch = slow, bad, watch
        # What else klippy did (Machine.tick), and the reads that held it up
        self.turns, self.held_up = 0, []
        self.reads, self.readers = 0, set()
        # (the read by its number, or "close", that takes until release())
        self.hold_at, self.held, self.go_on = hold_at, False, threading.Event()
    def hold(self, what):
        if what == self.hold_at and not self.held:
            self.held = True
            self.go_on.wait(20.)
    def release(self):
        self.go_on.set()
    # A read is not over before klippy has done something else: that comes by
    # itself, however slow the machine is, unless klippy waits for this read
    def wait_turn(self):
        turns, end = self.turns, time.monotonic() + TURN
        while self.turns == turns:
            if time.monotonic() > end:
                self.held_up.append(self.reads)
                return
            time.sleep(.001)
    # (the open() of the module "io" that virtual_sdcard.py sees)
    def open(self, name, mode, **kwargs):
        if mode != 'rb':
            # (as it was read before: by the reactor itself)
            f = SlowFile(name, 'rb')
            f.disk = self
            return io.TextIOWrapper(io.BufferedReader(f), newline='')
        f = SlowFile(name, 'rb')
        f.disk = self
        return f if 'buffering' in kwargs else io.BufferedReader(f)
    def __getattr__(self, name):
        return getattr(io, name)

class Machine:
    def __init__(self, **disk):
        self.printer = printer = Printer()
        self.reactor = printer.reactor
        self.disk = virtual_sdcard.io = Disk(**disk)
        self.gcode = klippy_gcode.GCodeDispatch(printer)
        printer.objects['gcode'] = self.gcode
        self.said, self.ran = [], []
        self.gcode.register_output_handler(self.said.append)
        self.gcode.register_command(
            "MARK", lambda gcmd: self.ran.append(gcmd.get_int('N')))
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "a.gcode")
        self.write_file(LINES)
        self.sd = virtual_sdcard.VirtualSD(FakeConfig(
            printer, "virtual_sdcard", path=self.dir.name,
            on_error_gcode="MARK N=-1"))
        self.stats = printer.objects['print_stats']
        printer.send_event("klippy:connect")
        printer.send_event("klippy:ready")
        # What else klippy has to do: every 5 ms
        self.reactor.register_timer(self.tick, self.reactor.NOW)
    def tick(self, eventtime):
        self.disk.turns += 1
        return self.reactor.monotonic() + .005
    def write_file(self, count):
        with open(self.path, "w") as f:
            f.write("".join(["MARK N=%d\n" % (i,) for i in range(count)]))
    # Runs func(), then klippy is asked to end
    def run(self, func):
        errors = []
        def script(eventtime):
            try:
                func()
            except BaseException as e:
                errors.append(e)
            self.printer.send_event("klippy:disconnect")
            self.reactor.end()
        self.reactor.register_callback(script)
        self.reactor.run()
        self.reactor.finalize()
        self.dir.cleanup()
        virtual_sdcard.io = io
        if errors:
            raise errors[0]
    def wait(self, func, what, limit=20.):
        end = self.reactor.monotonic() + limit
        while not func():
            check(self.reactor.monotonic() < end, "%s: %s, %s" % (
                what, self.stats.state, self.said[-3:]))
            self.reactor.pause(self.reactor.monotonic() + .002)
    def start(self):
        self.gcode.run_script("SDCARD_PRINT_FILE FILENAME=a.gcode")
    # Until a read of the disk is on its way (the last one: count)
    def wait_read(self, count):
        self.wait(lambda: self.disk.reads >= count, "read %d" % (count,))
    def is_over(self):
        return self.sd.work_timer is None

# A slow disk: every line runs once, in its order, and nothing else waits
def test_slow_disk():
    m = Machine(watch=True)
    def script():
        m.start()
        m.wait(m.is_over, "the end of the print")
        check(m.stats.state == "complete", m.stats.state)
        check(m.ran == list(range(LINES)), "ran %d lines" % (len(m.ran),))
        check(m.sd.current_file is None and m.disk.reads > 3,
              "%d reads" % (m.disk.reads,))
        check(not m.disk.held_up, "klippy waited for the reads %s"
              % (m.disk.held_up,))
        check(threading.current_thread() not in m.disk.readers
              and len(m.disk.readers) == 1, "who read: %s" % (m.disk.readers,))
    m.run(script)

# The disk fails within the print: that is an error of the print
def test_disk_fails():
    m = Machine(slow=.05, bad=16384, watch=True)
    def script():
        m.start()
        m.wait(m.is_over, "the end of the print")
        check(m.stats.state == "error", m.stats.state)
        check(m.ran and m.ran[-1] == -1
              and m.ran[:-1] == list(range(len(m.ran) - 1)),
              "ran %s" % (m.ran[-3:],))
        said = [t for t in m.said if t.startswith("!! Unable to read the"
                                                  " print file after byte")]
        check(len(said) == 1 and "Input/output error" in said[0],
              "said %s" % (m.said,))
        check(not m.disk.held_up, "klippy waited for the reads %s"
              % (m.disk.held_up,))
    m.run(script)

# The file has lost its end since it was selected
def test_file_got_shorter():
    m = Machine(slow=.05)
    def script():
        m.start()
        m.wait_read(2)
        m.write_file(LINES // 2)
        m.wait(m.is_over, "the end of the print")
        check(m.stats.state == "error", m.stats.state)
        check([t for t in m.said if "the file ended at byte" in t],
              "said %s" % (m.said,))
    m.run(script)

# No such file
def test_no_file():
    m = Machine(slow=0.)
    def script():
        try:
            m.gcode.run_script("SDCARD_PRINT_FILE FILENAME=b.gcode")
        except m.gcode.error as e:
            check(str(e) == "Unable to open file", "said %s" % (e,))
        else:
            check(False, "a file that is not there was opened")
        check(m.sd.current_file is None, "a file is open")
    m.run(script)

# A pause while a read is on its way: it holds, and the print goes on with
# the line that is due
# An error when a file is closed (#513): all of it was read by then.  A print
# that has run to its end is complete, and klippy goes on
def test_close_fails():
    for text in ("MARK N=0\n", "MARK N=0", "", "MARK N=0\nMARK N=1"):
        m = Machine(slow=.002)
        with open(m.path, "w") as f:
            f.write(text)
        lines = list(range(text.count("MARK")))
        def script():
            m.disk.close_fails = True
            for count in (1, 2):
                m.start()
                m.wait(m.is_over, "the end of the print")
                check(m.stats.state == "complete" and m.sd.current_file is None
                      and m.ran == lines * count and m.disk.failed_closes
                      == count and not m.printer.shutdowns,
                      "%r, print %d: %s, ran %s, %d closes failed" % (
                          text, count, m.stats.state, m.ran,
                          m.disk.failed_closes))
                check(len([s for s in m.said if "Done printing" in s]) == count,
                      "%r, print %d: said %s" % (text, count, m.said))
        m.run(script)
    # ... and one that is stopped, or a file that is only taken away again
    m = Machine(slow=.002)
    def script():
        m.disk.close_fails = True
        m.start()
        m.wait(lambda: m.ran, "the first line")
        m.sd.do_cancel()
        m.wait(m.is_over, "the end of the canceled print")
        check(m.stats.state == "cancelled" and m.sd.current_file is None
              and m.disk.failed_closes == 1, "canceled: %s, %d" % (
                  m.stats.state, m.disk.failed_closes))
        for line, count in (("M23 a.gcode", 1), ("SDCARD_RESET_FILE", 2),
                            ("M23 a.gcode", 2), ("M23 a.gcode", 3),
                            ("_SDCARD_CHECK_START FILENAME=a.gcode", 4)):
            m.gcode.run_script(line)
            check(m.disk.failed_closes == count
                  and (m.sd.current_file is None) == ("RESET" in line),
                  "%s: %d closes failed, %s" % (line, m.disk.failed_closes,
                                                m.sd.current_file))
        del m.ran[:]
        m.write_file(3)
        m.start()
        m.wait(m.is_over, "the end of the next print")
        check(m.stats.state == "complete" and m.ran == [0, 1, 2]
              and not m.printer.shutdowns, "the next print: %s, %s"
              % (m.stats.state, m.ran))
    m.run(script)
    print("ok   a file that can't be closed")

def test_pause_in_a_read():
    m = Machine()
    def script():
        m.start()
        m.wait_read(3)
        count = len(m.ran)
        m.sd.do_pause()
        check(m.is_over() and m.stats.state == "paused", m.stats.state)
        paused = len(m.ran)
        check(count <= paused < LINES, "%d lines ran" % (paused,))
        m.reactor.pause(m.reactor.monotonic() + 2. * SLOW)
        check(len(m.ran) == paused, "the print went on while it is paused")
        m.sd.do_resume()
        m.wait(m.is_over, "the end of the print")
        check(m.stats.state == "complete" and m.ran == list(range(LINES)),
              "%s, %d lines" % (m.stats.state, len(m.ran)))
    m.run(script)

# A cancel while a read is on its way: no further line runs, and the file
# is closed.  The next print is not that one.
def test_cancel_in_a_read():
    m = Machine()
    def script():
        m.start()
        m.wait_read(3)
        m.sd.do_cancel()
        count = len(m.ran)
        check(m.is_over() and m.sd.current_file is None
              and m.stats.state == "cancelled", m.stats.state)
        m.reactor.pause(m.reactor.monotonic() + 2. * SLOW)
        check(len(m.ran) == count < LINES, "the print went on")
        m.ran = []
        m.disk.slow = 0.
        m.start()
        m.wait(m.is_over, "the end of the print")
        check(m.stats.state == "complete" and m.ran == list(range(LINES)),
              "%s, %d lines" % (m.stats.state, len(m.ran)))
    m.run(script)

# klippy shuts down in a print: its handler may not wait, and the log gets
# the lines around the one that ran
class LogHandler(logging.Handler):
    def __init__(self):
        logging.Handler.__init__(self)
        self.lines = []
    def emit(self, record):
        self.lines.append(record.getMessage())
    def __enter__(self):
        logging.disable(logging.NOTSET)
        logging.getLogger().addHandler(self)
        logging.getLogger().setLevel(logging.INFO)
        return self
    def __exit__(self, type=None, value=None, tb=None):
        logging.getLogger().removeHandler(self)
        logging.disable(logging.CRITICAL)
    def sdcard(self):
        return [t for t in self.lines if t.startswith("Virtual sdcard (")]

def shut_down(m):
    with m.reactor.assert_no_pause():
        m.printer.send_event("klippy:analyze_shutdown", "a test", {})

def test_shutdown():
    m = Machine(slow=0.)
    m.gcode.register_command("STOP_HERE", lambda gcmd: shut_down(m))
    with open(m.path, "a") as f:
        f.write("STOP_HERE\nMARK N=9999\n")
    def script():
        with LogHandler() as log:
            m.start()
            m.wait(m.is_over, "the end of the print")
            m.wait(log.sdcard, "the log")
        check(9999 not in m.ran, "the print went on")
        said = log.sdcard()
        check(len(said) == 1 and "MARK N=2999" in said[0]
              and "STOP_HERE" in said[0].split("Upcoming")[1],
              "logged %s" % (log.lines,))
    m.run(script)

# ... and while a read of the print is on its way, which keeps the file
# object of the print to itself
def test_shutdown_in_a_read():
    m = Machine()
    def script():
        m.start()
        m.wait_read(3)
        with LogHandler() as log:
            m.reactor.pause(m.reactor.monotonic() + SLOW / 4.)
            check(not m.is_over(), "no read is on its way")
            shut_down(m)
            m.wait(m.is_over, "the end of the print")
            m.wait(log.sdcard, "the log")
        next_line = "MARK N=%d\\n" % (len(m.ran),)
        said = log.sdcard()
        check(len(said) == 1 and not m.ran[-1:] == [LINES - 1]
              and next_line in said[0].split("Upcoming")[1],
              "logged %s" % (log.lines,))
    m.run(script)

# klippy ends in the middle of a print: its threads end, and the file can
# still be closed
def test_end_in_a_print():
    before = threading.active_count()
    m = Machine(slow=.05)
    def script():
        m.start()
        m.wait_read(2)
        m.sd.do_pause()
        check(threading.active_count() == before + 1, "no thread reads")
    m.run(script)
    check(threading.active_count() == before, "a thread is left: %s"
          % (threading.enumerate(),))
    m.sd.current_file.close()

# The same with [pause_resume], and what a client has in place of its
# commands, also with a step first that lets the print run on (M400, a G4):
# %s is the command of [pause_resume]
CLIENT = {"PAUSE": "MARK N=100\n%s\nMARK N=101",
          "CANCEL_PRINT": "MARK N=200\n%s\nMARK N=201"}
SLOW_CLIENT = {name: "SLOW\n" + script for name, script in CLIENT.items()}
NOT_CANCELED = "That print is already over, so it wasn't canceled"
NOT_PAUSED = "That print is already over, so it wasn't paused"
RAN_OUT = "Tool 0 ran out of filament"
class PauseMachine(Machine):
    def __init__(self, client={}, **disk):
        Machine.__init__(self, **disk)
        self.resume = pause_resume.PauseResume(FakeConfig(
            self.printer, "pause_resume"))
        self.printer.objects.update(pause_resume=self.resume,
                                    virtual_sdcard=self.sd)
        self.resume.handle_connect()
        for name in ("SAVE_GCODE_STATE", "RESTORE_GCODE_STATE", "M400"):
            self.gcode.register_command(name, lambda gcmd: None)
        self.gcode.register_command("FAIL", self.cmd_FAIL)
        self.gcode.register_command("SLOW", lambda gcmd: self.reactor.pause(
            self.reactor.monotonic() + .1))
        for name, script in client.items():
            self.add_macro(name, script)
        # (a macro of the printer that cancels or pauses, as M600 does)
        for name in CLIENT:
            self.gcode.register_command("STEP_" + name, lambda gcmd, name=name:
                self.gcode.run_script_from_command(name + "\nMARK N=102"))
        # How each print ended, and what was told of that
        self.ends, self.events = [], []
        note_finish = self.stats._note_finish
        def note(state, error_message=""):
            if self.stats.print_start_time is not None:
                self.ends.append(state)
            note_finish(state, error_message)
        self.stats._note_finish = note
        for event in ("virtual_sdcard:cancel_file", "indx_beeper:print_done",
                      "pause_resume:cancel_host_print",
                      "indx_beeper:needs_user"):
            self.printer.register_event_handler(
                event, lambda event=event: self.events.append(
                    event.split(":")[1]))
    def add_macro(self, name, script):
        base = self.gcode.register_command(name, None)
        self.gcode.register_command("BASE_" + name, base)
        self.gcode.register_command(
            name, lambda gcmd: self.gcode.run_script_from_command(
                script % ("BASE_" + name,)))
    # (klippy is ready once every macro of the test is there)
    def run(self, func):
        def script():
            self.resume.handle_ready()
            func()
        Machine.run(self, script)
    # (a line that takes a while and fails then)
    def cmd_FAIL(self, gcmd):
        self.reactor.pause(self.reactor.monotonic() + .1)
        raise gcmd.error("a command that fails")
    # What somebody does while the print runs, each in a greenlet of its
    # own.  Returns the errors
    def do(self, *actions):
        errors, done = [], []
        def act(action):
            try:
                action()
            except self.gcode.error as e:
                errors.append(str(e))
            done.append(action)
        for action in actions:
            self.reactor.register_callback(lambda e, a=action: act(a))
        # (they wait for the disk by then)
        self.reactor.pause(self.reactor.monotonic() + .005)
        self.disk.release()
        self.wait(lambda: len(done) == len(actions), "what was sent")
        self.wait(self.is_over, "the end of the print")
        return errors
    def sent(self, script):
        return lambda: self.resume.run_sent(script)
    def typed(self, script):
        return lambda: self.gcode.run_script(script)
    # A filament sensor: the pause at once, and its command later
    def runs_out(self):
        class Config(FakeConfig):
            getboolean = FakeConfig.get
        class Template:
            def render(self):
                return "MARK N=300"
        self.printer.objects['gcode_macro'].load_template = (
            lambda config, option, default='': Template())
        sensor = filament_switch_sensor.RunoutHelper(Config(
            self.printer, "filament_switch_sensor x", pause_delay=.01))
        sensor._runout_event_handler(self.reactor.monotonic())
        check(sensor.min_event_systime < self.reactor.NEVER,
              "the sensor is off")
    # The same of a tool of the INDX: with a runout_gcode, or without
    def tool_runs_out(self, script=None):
        s = object.__new__(indx_filament_sensors.IndxFilamentSensors)
        s.printer, s.reactor, s.gcode = self.printer, self.reactor, self.gcode
        s.name, s.handled, s.runout_pause = "sensors", {0}, True
        s.sensors = [types.SimpleNamespace(state="no_filament", enabled=True)]
        s._tool_in_head = lambda: 0
        s.runout_gcode = None
        if script is not None:
            s.runout_gcode = types.SimpleNamespace(
                create_template_context=dict, render=lambda context: script)
        s._runout(0, s._job_number())
    # The next print starts at once, and runs to its end
    def check_next(self, what):
        self.disk.bad = None
        self.write_file(3)
        self.ran, self.ends, self.events = [], [], []
        self.start()
        self.wait(self.is_over, "the end of the next print")
        check(self.ran == [0, 1, 2] and self.stats.state == "complete"
              and self.ends == ["complete"]
              and self.events == ["print_done"] and not self.printer.shutdowns,
              "%s: the next print: %s, %s, %s" % (
                  what, self.ran, self.ends, self.events))
    def told(self, msg):
        return len([s for s in self.said if s.endswith(msg)])
    def state(self):
        return ("%s, ran %s, ends %s, events %s, paused %s, said %s"
                % (self.stats.state, self.ran[-6:], self.ends, self.events,
                   (self.resume.is_paused, self.resume.is_pause_held()),
                   self.said[-3:]))

# (the text of the file, and the read after which it is at its end)
FILES = {'a print': ("MARK N=0\nMARK N=1\n", 3), 'an empty file': ("", 1),
         'no newline at its end': ("MARK N=0\nMARK N=1", 4)}
# The print is at the end of its file, and is still busy with that: the last
# read, or the close
def at_the_end(name, client, in_close):
    text, reads = FILES[name]
    m = PauseMachine(client, slow=0., hold_at="close" if in_close else reads)
    with open(m.path, "w") as f:
        f.write(text)
    def start():
        m.start()
        m.wait(lambda: m.disk.held, "the end of the file")
        return [int(n) for n in text.replace("MARK N=", "").split()]
    return m, start

# What somebody does then finds a print that is complete once it has its
# turn: it stays that, no pause is held, and the next print starts (#480)
def test_end_in_a_wait():
    def reset(m):
        return m.typed("SDCARD_RESET_FILE")
    actions = (
        # (what is done, what is told, whether the print is "complete" then)
        ("a cancel of a screen", lambda m: [m.sent("CANCEL_PRINT")],
         NOT_CANCELED),
        ("a cancel with its number", lambda m: [m.sent("CANCEL_PRINT JOB=1")],
         NOT_CANCELED),
        ("a cancel", lambda m: [m.typed("CANCEL_PRINT")], NOT_CANCELED),
        ("a pause of a screen", lambda m: [m.sent("PAUSE")], NOT_PAUSED),
        ("a pause", lambda m: [m.typed("PAUSE")], NOT_PAUSED),
        ("a pause of a macro", lambda m: [m.typed("STEP_PAUSE")], NOT_PAUSED),
        ("a cancel of a macro", lambda m: [m.sent("STEP_CANCEL_PRINT")],
         NOT_CANCELED),
        ("a runout", lambda m: [m.runs_out], None),
        # (its script fails before the print is over, after that, or as there
        # is none to pause)
        ("a runout of a tool", lambda m: [m.tool_runs_out], RAN_OUT),
        ("a runout, a script that fails at once", lambda m: [
            lambda: m.tool_runs_out("MARK")], RAN_OUT),
        ("a runout, a script that fails later", lambda m: [
            lambda: m.tool_runs_out("FAIL")], RAN_OUT),
        ("a runout, a script that pauses", lambda m: [
            lambda: m.tool_runs_out("STEP_PAUSE")], RAN_OUT),
        ("a runout of a tool and a pause", lambda m: [
            m.tool_runs_out, m.sent("PAUSE")], NOT_PAUSED),
        ("M25", lambda m: [m.typed("M25")], None),
        ("SDCARD_RESET_FILE", lambda m: [reset(m)], None),
        ("a pause and a cancel", lambda m: [
            m.sent("PAUSE"), m.sent("CANCEL_PRINT")], None),
        ("two cancels", lambda m: [
            m.sent("CANCEL_PRINT"), m.sent("CANCEL_PRINT")], NOT_CANCELED),
        ("two pauses", lambda m: [m.sent("PAUSE"), m.sent("PAUSE")],
         NOT_PAUSED),
        ("a runout and a pause", lambda m: [m.runs_out, m.sent("PAUSE")],
         NOT_PAUSED),
        ("M25 and a cancel", lambda m: [m.typed("M25"),
                                        m.sent("CANCEL_PRINT")], None),
        ("a cancel and a reset", lambda m: [m.sent("CANCEL_PRINT"),
                                            reset(m)], NOT_CANCELED))
    for name in FILES:
        for client in ({}, CLIENT, SLOW_CLIENT):
            if client is SLOW_CLIENT and name != 'a print':
                continue
            for in_close in (False, True):
                for action, make, told in actions:
                    what = "%s, %s%s%s" % (
                        action, name, ["", ", client", ", slow client"][
                            [{}, CLIENT, SLOW_CLIENT].index(client)],
                        ", in the close" if in_close else "")
                    m, start = at_the_end(name, client, in_close)
                    def script():
                        lines = start()
                        errors = m.do(*make(m))
                        state = "complete"
                        if "reset" in action.lower():
                            state = "standby"
                        # (a macro of the client goes no further, as it
                        # would park the head for a pause)
                        check(m.stats.state == state
                              and m.ends == ["complete"]
                              and m.events == ["print_done"]
                              and not m.resume.is_pause_held()
                              and not m.printer.shutdowns
                              and [n for n in m.ran if n < 100] == lines
                              and 101 not in m.ran and 300 not in m.ran
                              and (102 in m.ran)
                              == (action == "a cancel of a macro")
                              and not m.told("action:cancel")
                              and not m.told("action:paused")
                              and not m.told("so the print is paused")
                              and m.sd.current_file is None
                              and (told is None or m.told(told)),
                              "%s: %s, %s" % (what, errors, m.state()))
                        check([e for e in errors if e != NOT_PAUSED] == []
                              and (not errors or client
                                   or "macro" in action),
                              "%s: errors %s" % (what, errors))
                        m.check_next(what)
                    m.run(script)

# ... also if that starts before the sensor looks again: the pause was not for
# that one
def test_next_print_in_a_wait():
    m, start = at_the_end('a print', {}, False)
    def script():
        start()
        def start_next():
            if m.ends == ["complete"]:
                # (by itself, as fast as can be: nobody waits for the disk)
                with open(m.path, "w") as f:
                    f.write("MARK N=5\nSLOW\nMARK N=6\n")
                m.sd.current_file = io.open(m.path, newline='')
                m.sd.file_position = 0
                m.sd.file_size = os.path.getsize(m.path)
                m.stats.set_current_file("a.gcode")
                m.sd.do_resume()
        m.printer.register_event_handler("indx_beeper:print_done", start_next)
        paused = []
        def pause():
            paused.append(m.resume.send_pause_command())
        m.do(m.runs_out, pause)
        check(m.ran == [0, 1, 5, 6] and m.ends == ["complete"] * 2
              and paused == [False] and not m.resume.is_pause_held(),
              m.state())
    m.run(script)

# The disk fails while a cancel waits, or a pause: the print is canceled, or
# paused (and the file is read again when it goes on)
def test_disk_fails_in_a_wait():
    for client in ({}, CLIENT, SLOW_CLIENT):
        for action, state in (("CANCEL_PRINT", "cancelled"),
                              ("PAUSE", "paused"), ("M25", "paused")):
            m = PauseMachine(client, slow=0., hold_at=3)
            def script():
                m.start()
                m.wait(lambda: m.disk.held, "the third read")
                m.disk.bad = 0
                errors = m.do(m.sent(action))
                check(m.stats.state == state and not errors
                      and m.ends == ["cancelled"] * (state == "cancelled")
                      and m.resume.is_paused == (action == "PAUSE")
                      and not m.printer.shutdowns,
                      "%s: %s" % (action, m.state()))
                if state == "paused":
                    m.do(m.sent("CANCEL_PRINT"))
                    check(m.ends == ["cancelled"]
                          and m.stats.state == "cancelled",
                          "%s, then a cancel: %s" % (action, m.state()))
                m.check_next(action)
            m.run(script)

# A line of the file fails, and a pause or a cancel has its turn before what
# such a print runs: no pause is held by a print that failed, and a cancel
# is one
def test_failed_line_in_a_wait():
    for client, script in (({}, None), (CLIENT, None), (SLOW_CLIENT, None),
                           ({}, "CANCEL_PRINT"), (CLIENT, "CANCEL_PRINT")):
        for action, make, state in (
                ("a pause of a screen", lambda m: m.sent("PAUSE"), "error"),
                ("a pause", lambda m: m.typed("PAUSE"), "error"),
                ("M25", lambda m: m.typed("M25"), "error"),
                ("a runout", lambda m: m.runs_out, "error"),
                ("a runout of a tool", lambda m: m.tool_runs_out, "error"),
                ("a runout, a script that fails", lambda m:
                    lambda: m.tool_runs_out("MARK"), "error"),
                ("a cancel", lambda m: m.sent("CANCEL_PRINT"), "cancelled")):
            m = PauseMachine(client, slow=0.)
            with open(m.path, "w") as f:
                f.write("MARK N=0\nFAIL\nMARK N=1\n")
            if script is not None:
                # (the on_error_gcode of coreone/macros/cancel.cfg)
                m.sd.on_error_gcode.render = lambda: "MARK N=-1\n" + script
                state = "cancelled"
            def run():
                m.start()
                m.wait(lambda: m.sd.cmd_from_sd and m.ran, "the line")
                errors = m.do(make(m))
                check(m.stats.state == state and m.ends == [state]
                      and not m.resume.is_pause_held() and -1 in m.ran
                      and not [n for n in (1, 101, 300) if n in m.ran]
                      and not m.printer.shutdowns
                      and not m.told(NOT_CANCELED)
                      and not m.told("so the print is paused"),
                      "%s: %s, %s" % (action, errors, m.state()))
                # (it goes on with nothing)
                m.do(m.sent("RESUME"))
                check(1 not in m.ran and m.stats.state == state,
                      "%s, then RESUME: %s" % (action, m.state()))
                if state == "error":
                    m.do(m.sent("CANCEL_PRINT"))
                m.check_next(action)
            m.run(run)

# A pause that begins while the file of the next print is opened (a sensor
# waits for no g-code), or a soft abort: that print doesn't start, as with any
# other pause.  And it is not selected: no M24 prints it later
def test_stop_in_a_start():
    def pause(m):
        m.resume.send_pause_command()
        return lambda: m.gcode.run_script("CLEAR_PAUSE")
    def abort(m):
        m.printer.objects['soft_cancel'] = soft = types.SimpleNamespace(
            aborting=True)
        return lambda: setattr(soft, 'aborting', False)
    for stop, said in ((pause, "while Klipper is paused"),
                       (abort, "still being stopped")):
        m = PauseMachine(slow=0., hold_at="close")
        m.write_file(3)
        def script():
            m.gcode.run_script("M23 a.gcode")
            ends = []
            def act():
                m.wait(lambda: m.disk.held, "the close")
                ends.append(stop(m))
                m.disk.go_on.set()
            m.disk.release = lambda: None
            errors = m.do(m.typed("SDCARD_PRINT_FILE FILENAME=a.gcode"), act)
            check(len(errors) == 1 and said in errors[0]
                  and m.stats.state == "standby"
                  and m.sd.current_file is None,
                  "%s, %s" % (errors, m.state()))
            ends[0]()
            m.do(m.typed("M24"))
            check(not m.ran and m.stats.job_count == 0,
                  "M24 after %s: %s" % (said, m.state()))
            m.check_next(said)
        m.run(script)

# A macro of the file that cancels its print and goes on to a pause: there is
# no print left to pause, and nothing holds up the next one
def test_pause_after_a_cancel():
    for client in ({}, CLIENT, SLOW_CLIENT):
        m = PauseMachine(client, slow=0.)
        with open(m.path, "w") as f:
            f.write("MARK N=0\nBOTH\nMARK N=1\n")
        m.gcode.register_command("BOTH", lambda gcmd:
            m.gcode.run_script_from_command("CANCEL_PRINT\nPAUSE\nMARK N=102"))
        def script():
            m.start()
            m.wait(m.is_over, "the end of the print")
            check(m.stats.state == "cancelled" and m.ends == ["cancelled"]
                  and not m.resume.is_pause_held() and m.told(NOT_PAUSED)
                  and not [n for n in (1, 101, 102) if n in m.ran],
                  m.state())
            m.check_next("a pause after a cancel")
        m.run(script)

# klippy shuts down while a print that a line of its own has canceled closes
# its file
def test_shutdown_in_a_close():
    m = PauseMachine(slow=0., hold_at="close")
    with open(m.path, "w") as f:
        f.write("CANCEL_PRINT\nMARK N=1\n")
    def script():
        m.start()
        m.wait(lambda: m.disk.held, "the close")
        check(not m.is_over(), "the print is over")
        shut_down(m)
        m.disk.release()
        m.wait(m.is_over, "the end of the print")
        check(m.ends == ["cancelled"] and not m.ran, m.state())
    m.run(script)

def main():
    # (each error of a file that is printed is logged)
    logging.disable(logging.CRITICAL)
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
