#!/usr/bin/env python3
# The file of a print is read by a thread (aio_executor.py), so that a disk
# that is slow to answer holds up neither the moves nor the heaters.  The
# rest of virtual_sdcard.py is to work with that as it did: errors of the
# disk, files that got shorter, a pause and a cancel while a read is on its
# way, and what the log gets when klippy shuts down.
#
# This runs klippy's own reactor, in real time, with its g-code, its SD
# card, [print_stats] and [aio_executor].  Only the disk is slow.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import errno, io, logging, os, sys, tempfile, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(TEST_DIR)))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode as klippy_gcode, reactor
from extras import aio_executor, gcode_macro, print_stats, virtual_sdcard

# How long the disk takes for a read (s), and how long nothing else may
# have to wait meanwhile
SLOW = .25
HELD_UP = .1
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
        self.handlers = {}
        self.objects = {'gcode_move': FakeGcodeMove(),
                        'webhooks': FakeWebhooks()}
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return self.reactor
    def is_shutdown(self):
        return False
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
        time.sleep(self.disk.slow)
        if self.disk.bad is not None and self.tell() >= self.disk.bad:
            raise OSError(errno.EIO, "Input/output error")
        return io.FileIO.readinto(self, buf)

class Disk:
    def __init__(self, slow=SLOW, bad=None):
        self.slow, self.bad = slow, bad
        self.reads, self.readers = 0, set()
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
        # What else klippy has to do: every 5 ms (the longest time that it
        # did not get to that)
        self.held_up, self.last = 0., None
        self.reactor.register_timer(self.tick, self.reactor.NOW)
    def tick(self, eventtime):
        now = self.reactor.monotonic()
        if self.last is not None:
            self.held_up = max(self.held_up, now - self.last)
        self.last = now
        return now + .005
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
    m = Machine()
    def script():
        m.start()
        m.wait(m.is_over, "the end of the print")
        check(m.stats.state == "complete", m.stats.state)
        check(m.ran == list(range(LINES)), "ran %d lines" % (len(m.ran),))
        check(m.sd.current_file is None and m.disk.reads > 3,
              "%d reads" % (m.disk.reads,))
        check(m.held_up < HELD_UP, "klippy was held up for %.3fs"
              % (m.held_up,))
        check(threading.current_thread() not in m.disk.readers
              and len(m.disk.readers) == 1, "who read: %s" % (m.disk.readers,))
    m.run(script)

# The disk fails within the print: that is an error of the print
def test_disk_fails():
    m = Machine(slow=.05, bad=16384)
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
        check(m.held_up < HELD_UP, "held up for %.3fs" % (m.held_up,))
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
