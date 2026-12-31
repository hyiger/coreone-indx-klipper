#!/usr/bin/env python3
# Setting up without an editor (klippy/extras/indx_setup.py): what the
# printer has, the lines of printer.cfg, the firmware file of the tool
# offset sensor out of a .bbf.  Against a printer that is made up here.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import hashlib, io, json, os, re, struct, sys, tarfile, tempfile, time
from unittest import mock

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_setup as setup
import print_job_test as job

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class FakeReactor:
    def __init__(self):
        self.now = 0.
        self.steps = []
    def monotonic(self):
        return self.now
    def pause(self, waketime):
        dt = max(waketime - self.now, 0.05)
        self.now += dt
        for step in self.steps:
            step(dt)
        return self.now

class FakeMcu:
    def __init__(self):
        self.fileoutput = False
    def is_fileoutput(self):
        return self.fileoutput
    def estimated_print_time(self, eventtime):
        return eventtime

# The extension board: the devices on its bus, and a fan on its third
# output that comes up to its speed in two seconds (or none).  answers:
# whether it says anything when it is asked.
class FakeExtension:
    def __init__(self, reactor):
        class Bus:
            mcu = FakeMcu()
        self.bus = Bus()
        self.nodes = [(3, "tool_offset_sensor", "ready")]
        self.fan_top_rpm = 3400
        self.rpm = 0.
        self.outputs = [0] * 8
        self.requests = []
        self.firmware_fingerprint = None
        self.answers = True
        self.status_error = None
        self.last = None
        reactor.steps.append(self.step)
    def read_nodes(self):
        return self.nodes
    # (as the board's: the number of a register, 0 to 255)
    def set_output(self, index, print_time, pwm):
        check(type(pwm) is int and 0 <= pwm <= 255,
              "an output of the board is set to %r" % (pwm,))
        self.outputs[index] = pwm
        self.requests.append((index, pwm))
    def step(self, dt):
        goal = self.outputs[2] / 255. * self.fan_top_rpm
        change = max(self.fan_top_rpm, 1) * dt / 2.
        self.rpm += max(-change, min(change, goal - self.rpm))
    def read_status(self):
        if not self.answers:
            self.status_error = "no answer from the extension board"
            return None
        self.last = {'fan_rpm': [0, 0, int(self.rpm)]}
        return self.last
    # (as its section has it: what the board said last, if it says nothing)
    def poll_status(self, max_age):
        self.read_status()
        return self.last

class FakeGcode:
    def __init__(self):
        self.commands = {}
    def register_command(self, name, func, desc=None):
        self.commands[name] = func

class FakeGcmd:
    error = CommandError
    def __init__(self, params):
        self.params = params
        self.said = []
    def get(self, name, default=CommandError):
        if name in self.params:
            return str(self.params[name])
        if default is CommandError:
            raise CommandError("missing %s" % (name,))
        return default
    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params.get(name, default))
    def respond_info(self, text):
        self.said.append(text)

class FakePrinter:
    def __init__(self, config_file):
        self.reactor = FakeReactor()
        self.gcode = FakeGcode()
        self.state = "standby"
        self.pending = False
        self.handlers = {}
        printer = self
        class PrintStats:
            def get_status(self, eventtime):
                return {'state': printer.state}
        class ConfigFile:
            def get_status(self, eventtime):
                return {'save_config_pending': printer.pending}
        class Head:
            firmware_fingerprint = None
        self.objects = {'gcode': self.gcode, 'print_stats': PrintStats(),
                        'configfile': ConfigFile(), 'indx_head': Head(),
                        'stock_extension': FakeExtension(self.reactor)}
        self.config_file = config_file
    def get_reactor(self):
        return self.reactor
    def get_start_args(self):
        return {'config_file': self.config_file}
    def lookup_object(self, name, default=CommandError):
        if name in self.objects:
            return self.objects[name]
        if default is CommandError:
            raise CommandError("no %s" % (name,))
        return default
    def register_event_handler(self, event, callback):
        self.handlers[event] = callback

class FakeConfig:
    error = CommandError
    def __init__(self, printer, options):
        self.printer, self.options = printer, options
    def get_printer(self):
        return self.printer
    def get_name(self):
        return "indx_setup"
    def get(self, name, default=None):
        return self.options.get(name, default)
    def getfloat(self, name, default=None, minval=None, maxval=None):
        return float(self.options.get(name, default))
    def getint(self, name, default=None, minval=None):
        return int(self.options.get(name, default))

PRINTER_CFG = """# A printer
[include mainsail.cfg]
[include ../../klipper/coreone/config/machine.cfg]

# What not every printer has
#[include ../../klipper/coreone/config/tool_offset_sensor.cfg]
#[include ../../klipper/coreone/config/filtration.cfg]
#[include ../../klipper/coreone/config/gpio_board.cfg]

[mcu]
serial: /dev/coreone-xbuddy

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [input_shaper]
#*# shaper_freq_x = 60.0
"""

class Machine:
    def __init__(self, tmp, text=PRINTER_CFG):
        self.tmp = tmp
        self.config_dir = os.path.join(tmp, "config")
        os.makedirs(self.config_dir, exist_ok=True)
        self.cfg = os.path.join(self.config_dir, "printer.cfg")
        with open(self.cfg, "w") as f:
            f.write(text)
        self.firmware = os.path.join(tmp, "indx", "fw-tool_offset_sensor.bin")
        self.printer = FakePrinter(self.cfg)
        self.extension = self.printer.objects['stock_extension']
        self.setup = setup.IndxSetup(FakeConfig(self.printer, {
            'tool_offset_sensor_firmware': self.firmware,
            'prusa_firmware_directories': "%s, %s" % (
                self.config_dir, os.path.join(tmp, "nothing"))}))
        self.printer.handlers["klippy:ready"]()
    def run(self, name, **params):
        gcmd = FakeGcmd(params)
        self.printer.gcode.commands[name](gcmd)
        return " ".join(gcmd.said)
    def fails(self, name, **params):
        try:
            self.run(name, **params)
        except CommandError as e:
            return str(e)
        return None
    def status(self):
        return self.setup.get_status(self.printer.reactor.monotonic())
    def text(self):
        with open(self.cfg) as f:
            return f.read()

def test_lines():
    parts = setup.read_parts(PRINTER_CFG)
    check(parts == {'tool_offset_sensor': 'off', 'filtration': 'off',
                    'gpio_board': 'off'}, "the lines: %s" % (parts,))
    text = setup.switch_part(PRINTER_CFG, 'filtration', True)
    check(setup.read_parts(text)['filtration'] == 'on'
          and "\n[include ../../klipper/coreone/config/filtration.cfg]\n"
          in text and text.count("\n") == PRINTER_CFG.count("\n")
          and text.replace("\n[include ../../klipper/coreone/config/filt",
                           "\n#[include ../../klipper/coreone/config/filt")
          == PRINTER_CFG, "one line and nothing else changes")
    check(setup.switch_part(text, 'filtration', False) == PRINTER_CFG,
          "and back")
    # However the owner wrote it; and a file that has no such line
    other = "  [include /home/pi/klipper/coreone/config/gpio_board.cfg]  \n"
    check(setup.read_parts(other) == {'gpio_board': 'on'}
          and setup.switch_part(other, 'gpio_board', False)
          == "#[include /home/pi/klipper/coreone/config/gpio_board.cfg]\n"
          and setup.switch_part(other, 'filtration', True) is None,
          "another way to write it")
    check(setup.read_parts("[include my_filtration.cfg]\n"
                           "# see coreone/config/filtration.cfg\n") == {},
          "what only looks like it")

# A board that does not answer while the fan is looked for: nothing is known
# of the fan.  What the board said of that output when it last answered - a
# fan that stood, or one that a fan3_speed of [stock_extension] ran - is no
# answer to whether one turns now (#565)
def test_board_silent():
    for speed, rpm in ((0, 0.), (255, 3400.)):
        with tempfile.TemporaryDirectory() as tmp:
            m = Machine(tmp)
            m.extension.outputs[2], m.extension.rpm = speed, rpm
            m.extension.read_status()
            m.extension.answers = False
            m.extension.nodes = None
            m.run('INDX_SETUP_DETECT')
            status = m.status()
            check(status['sensor'] == "unknown"
                  and status['filter_fan'] == "unknown"
                  and status['filter_fan_rpm'] == 0
                  and m.extension.requests == [(2, 255), (2, speed)],
                  "a board that does not answer, which last told %d rpm:"
                  " the filter fan is '%s' (%d rpm), the sensor '%s'"
                  % (rpm, status['filter_fan'], status['filter_fan_rpm'],
                     status['sensor']))

def test_detect():
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        check(not m.status()['detected']
              and m.status()['parts']['filtration'] == 'off'
              and not m.status()['restart_needed'], "before: %s"
              % (m.status(),))
        said = m.run('INDX_SETUP_DETECT')
        status = m.status()
        check(status['detected'] and status['sensor'] == "ready"
              and status['filter_fan'] == "found"
              and status['filter_fan_rpm'] > 3000
              and status['sensor_firmware'] == "missing"
              and "tool offset sensor ready" in said, "found: %s" % (status,))
        # The fan was run, and is off again
        check(m.extension.requests == [(2, 255), (2, 0)]
              and m.extension.outputs[2] == 0, "the fan: %s"
              % (m.extension.requests,))
        # An output that [stock_extension] has set is as it was after it
        m.extension.outputs[2] = 77
        m.extension.requests = []
        m.run('INDX_SETUP_DETECT')
        check(m.extension.requests == [(2, 255), (2, 77)], "set before: %s"
              % (m.extension.requests,))
        m.extension.outputs[2] = 0
        # A printer with neither
        m.extension.nodes = []
        m.extension.fan_top_rpm = 0
        m.extension.rpm = 0.
        m.run('INDX_SETUP_DETECT')
        status = m.status()
        check(status['sensor'] == "absent"
              and status['filter_fan'] == "not found", "none: %s" % (status,))
        # A board that does not answer; a fan that is in use already is
        # not run
        m.extension.nodes = None
        m.printer.objects['fan_generic filtration_fan'] = object()
        m.extension.requests = []
        m.run('INDX_SETUP_DETECT')
        status = m.status()
        check(status['sensor'] == "unknown" and status['filter_fan'] == "on"
              and not m.extension.requests, "in use: %s" % (status,))
        # (printer.cfg says off and klippy runs it: a restart is due)
        check(status['restart_needed'], "an edited file: %s" % (status,))
        # The fan is switched off when reading the board fails
        del m.printer.objects['fan_generic filtration_fan']
        m.extension.requests = []
        def broken():
            raise CommandError("the bus")
        m.extension.read_status = broken
        check(m.fails('INDX_SETUP_DETECT') == "the bus"
              and m.extension.requests == [(2, 255), (2, 0)]
              and not m.status()['running'], "a failure: %s"
              % (m.extension.requests,))
        m.printer.state = "printing"
        check("print is running" in m.fails('INDX_SETUP_DETECT'),
              "while printing")

def test_part():
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        said = m.run('INDX_SETUP_PART', PART="filtration", ENABLE=1)
        backups = [n for n in os.listdir(m.config_dir)
                   if n.startswith("printer-")]
        check(setup.read_parts(m.text())['filtration'] == 'on'
              and len(backups) == 1 and "RESTART" in said
              and m.status()['restart_needed']
              and m.status()['parts']['filtration'] == 'on',
              "switched on: %s" % (said,))
        with open(os.path.join(m.config_dir, backups[0])) as f:
            check(f.read() == PRINTER_CFG, "the file that was there is kept")
        check("#*# shaper_freq_x = 60.0" in m.text(),
              "the saved calibrations stay")
        # Once more: nothing to do, no second copy
        said = m.run('INDX_SETUP_PART', PART="FILTRATION", ENABLE=1)
        check("already" in said and len(
            [n for n in os.listdir(m.config_dir)
             if n.startswith("printer-")]) == 1, "twice: %s" % (said,))
        m.run('INDX_SETUP_PART', PART="filtration", ENABLE=0)
        check(m.text() == PRINTER_CFG, "and off again")
        # The sensor only with its firmware file: klippy would not start
        failed = m.fails('INDX_SETUP_PART', PART="tool_offset_sensor")
        check(failed and "firmware file first" in failed
              and m.text() == PRINTER_CFG, "no firmware: %s" % (failed,))
        os.makedirs(os.path.dirname(m.firmware))
        with open(m.firmware, "wb") as f:
            f.write(b"firmware")
        m.run('INDX_SETUP_PART', PART="tool_offset_sensor")
        check(setup.read_parts(m.text())['tool_offset_sensor'] == 'on',
              "with the file")
        # What is refused
        check("must be one of" in m.fails('INDX_SETUP_PART', PART="lights"),
              "another part")
        m.printer.pending = True
        failed = m.fails('INDX_SETUP_PART', PART="gpio_board")
        check(failed and "SAVE_CONFIG" in failed, "unsaved: %s" % (failed,))
        m.printer.pending = False
        m.printer.state = "paused"
        check("running or paused" in m.fails(
            'INDX_SETUP_PART', PART="gpio_board"), "while paused")
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp, "[include mainsail.cfg]\n[mcu]\nserial: x\n")
        failed = m.fails('INDX_SETUP_PART', PART="filtration")
        check(failed and "has no line" in failed
              and m.status()['parts']['filtration'] == "no line"
              and not m.status()['restart_needed'],
              "a printer.cfg of another make: %s" % (failed,))

# Changes in the same second, with a file of that name there already: each
# keeps the file that it replaces, under the name that it says (#306)
def test_backups():
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        class Clock:
            def strftime(self, fmt):
                return time.strftime(fmt, (2026, 1, 2, 3, 4, 5, 4, 2, 0))
        setup.time = Clock()
        try:
            wanted = []
            for part, enable in (("filtration", 1), ("gpio_board", 1),
                                 ("filtration", 0)):
                before = m.text()
                said = m.run('INDX_SETUP_PART', PART=part, ENABLE=enable)
                name = re.search(r"was kept as ([^)]*)\)", said).group(1)
                wanted.append((name, before))
        finally:
            setup.time = time
        check([name for name, text in wanted]
              == ["printer-20260102_030405.cfg",
                  "printer-20260102_030405_2.cfg",
                  "printer-20260102_030405_3.cfg"]
              and wanted[0][1] == PRINTER_CFG, "the names: %s" % (
                  [name for name, text in wanted],))
        for name, text in wanted:
            with open(os.path.join(m.config_dir, name)) as f:
                check(f.read() == text, "%s is not what was there" % (name,))
        check(setup.read_parts(m.text()) == {
            'tool_offset_sensor': 'off', 'filtration': 'off',
            'gpio_board': 'on'}, "the changes: %s" % (m.text(),))
        check(sorted(os.listdir(m.config_dir)) == sorted(
            ["printer.cfg"] + [name for name, text in wanted]),
              "other files: %s" % (os.listdir(m.config_dir),))

# A file beside printer.cfg is somebody else's, whatever its name is (#516).  And
# a write that fails leaves nothing behind but the copy of printer.cfg
def test_neighbors():
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        names = ["printer.cfg" + end for end in (".setup", ".tmp", "~")]
        for name in names:
            with open(os.path.join(m.config_dir, name), "w") as f:
                f.write("mine")
        path = os.path.join(m.config_dir, "printer.cfg")
        os.chmod(path, 0o640)
        m.run('INDX_SETUP_PART', PART="filtration", ENABLE=1)
        replace, before = os.replace, m.text()
        def refuse(*args):
            raise OSError(28, "No space left on device")
        os.replace = refuse
        try:
            check("can't be written" in m.fails(
                'INDX_SETUP_PART', PART="filtration", ENABLE=0), "no error")
        finally:
            os.replace = replace
        check(m.text() == before and setup.read_parts(before)['filtration']
              == 'on' and os.stat(path).st_mode & 0o777 == 0o640,
              "printer.cfg after that: %s" % (m.text(),))
        for name in names:
            with open(os.path.join(m.config_dir, name)) as f:
                check(f.read() == "mine", "%s was written over" % (name,))
        others = [n for n in os.listdir(m.config_dir)
                  if n not in names + ["printer.cfg"]]
        check(len(others) == 2 and all([re.match(
            r"printer-\d+_\d+(_\d+)?\.cfg$", n) for n in others]),
              "other files: %s" % (others,))

def refused(module, name):
    return mock.patch.object(module, name, side_effect=OSError(
        28, "No space left on device"))

# A copy of printer.cfg that ended early is no copy: it is gone
def test_no_backup():
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        before = m.text()
        with refused(setup.shutil, 'copy2'):
            check("can't be written" in m.fails(
                'INDX_SETUP_PART', PART="filtration", ENABLE=1), "no error")
        check(os.listdir(m.config_dir) == ["printer.cfg"]
              and m.text() == before, "left behind: %s"
              % (os.listdir(m.config_dir),))

# Bytes that are no UTF-8, in printer.cfg or in a name: neither ends klippy,
# and the status can be sent
def test_no_text():
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        with open(m.cfg, "ab") as f:
            f.write(b"# M\xfcller\n")
        m.printer.handlers["klippy:ready"]()
        check(set(m.status()['parts'].values()) == {"no line"}
              and "can't be read" in m.fails(
                  'INDX_SETUP_PART', PART="filtration", ENABLE=1),
              "printer.cfg: %s" % (m.status(),))
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        # (not every file system takes such a name)
        name = os.fsdecode(b"M\xfcller.bbf")
        m.setup._find_bbf = lambda: [os.path.join(m.config_dir, name)]
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE')
        json.dumps(m.status(), ensure_ascii=False).encode()
        said.encode()
        check(m.status()['prusa_files'] == ["M\\xfcller.bbf"]
              and "M\\xfcller.bbf can't be read" in said, "%s, %s"
              % (m.status(), said))

# A print of a host, for which print_stats says "standby": the real tool
# changer knows of it, and of its pause (#302)
def test_host_print():
    with tempfile.TemporaryDirectory() as tmp:
        m, host = Machine(tmp), job.Machine()
        make_bbf(os.path.join(m.config_dir, "last.bbf"),
                 {"fw-tool_offset_sensor.bin": b"sensor"})
        m.printer.objects['indx_toolchanger'] = changer = host.changer
        pause_resume = host.objects['pause_resume']
        files = sorted(os.listdir(m.config_dir))
        commands = [('INDX_SETUP_DETECT', {}),
                    ('INDX_SETUP_PART', {'PART': "filtration"}),
                    ('INDX_SETUP_SENSOR_FIRMWARE', {'UNCHECKED': 1})]
        def refused(what, hint=False):
            check(m.printer.state == "standby", "print_stats")
            for name, params in commands:
                failed = m.fails(name, **params)
                check(failed and "print is running or paused" in failed
                      and ("CLEAR_PAUSE" in failed) == hint,
                      "%s with %s: %s" % (name, what, failed))
            check(m.extension.requests == [] and m.text() == PRINTER_CFG
                  and sorted(os.listdir(m.config_dir)) == files
                  and not os.path.exists(m.firmware)
                  and not m.status()['restart_needed'],
                  "something was done with %s" % (what,))
        # One that its host announced
        host.host_print('start')
        refused("a host's print")
        host.host_print('pause')
        check(changer.current_job() == (1, "host", "paused"), "the pause")
        refused("a host's pause")
        host.host_print('resume')
        pause_resume.is_paused = True
        refused("a pause of klippy in a host's print")
        pause_resume.is_paused = False
        host.host_print('end')
        # ... and one that is seen by its moves, also before the next check
        # of the stream (#299)
        host.host_streams()
        refused("a stream of moves")
        host.nozzle.target = 0.
        host.stops()
        host.poll()
        # A pause with no print, and how to end it
        pause_resume.is_paused = True
        refused("a pause with no print", hint=True)
        pause_resume.is_paused = False
        # A print of a file, as the tool changer sees it
        for state in ("printing", "paused"):
            host.objects['print_stats'].state = state
            refused("a file that is %s" % (state,))
        host.objects['print_stats'].state = "complete"
        for name, params in commands:
            check(m.fails(name, **params) is None, "%s after it" % (name,))
        check(setup.read_parts(m.text())['filtration'] == "on"
              and len(m.extension.requests) == 2
              and os.path.exists(m.firmware), "after the prints")

# A .bbf as Prusa packs it: header, firmware, and a tar archive of
# resources (TLV 9) with /puppies
def make_bbf(path, puppies):
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name, data in puppies.items():
            info = tarfile.TarInfo("res/puppies/" + name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    resources = archive.getvalue()
    firmware = b"\x55" * 100
    header = bytearray(64 + 512)
    struct.pack_into("<I", header, 64 + 32, len(firmware))
    with open(path, "wb") as f:
        f.write(bytes(header) + firmware + bytes([1]) + struct.pack("<I", 3)
                + b"abc" + bytes([9]) + struct.pack("<I", len(resources))
                + resources)

def fingerprint(salt, firmware):
    return (salt, hashlib.sha256(salt[::-1] + firmware).digest())

def test_firmware():
    last = {"fw-indx_head.bin": b"head 9.1", "fw-xbuddy-extension.bin":
            b"board 9.1", "fw-tool_offset_sensor.bin": b"sensor 9.1"}
    older = {"fw-indx_head.bin": b"head 8.0", "fw-xbuddy-extension.bin":
             b"board 8.0", "fw-tool_offset_sensor.bin": b"sensor 8.0"}
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE')
        check("no .bbf" in said and not os.path.exists(m.firmware)
              and m.status()['prusa_files'] == [], "nothing uploaded: %s"
              % (said,))
        make_bbf(os.path.join(m.config_dir, "a_older.bbf"), older)
        make_bbf(os.path.join(m.config_dir, "b_last.BBF"), last)
        make_bbf(os.path.join(m.config_dir, "c_core_one.bbf"),
                 {"fw-xbuddy-extension.bin": b"board 9.1"})
        with open(os.path.join(m.config_dir, "d_broken.bbf"), "wb") as f:
            f.write(b"not a firmware")
        # Nothing to check against: no file is taken ...
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE')
        check("can't be checked" in said and "Turn the printer off"
              in said and not os.path.exists(m.firmware)
              and len(m.status()['prusa_files']) == 4, "unchecked: %s"
              % (said,))
        # ... the one of the firmware that the head runs is
        m.printer.objects['indx_head'].firmware_fingerprint = fingerprint(
            b"\x01\x02\x03\x04", last["fw-indx_head.bin"])
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE')
        with open(m.firmware, "rb") as f:
            check(f.read() == b"sensor 9.1" and "b_last.BBF" in said
                  and "last ran" in said
                  and hashlib.sha256(b"sensor 9.1").hexdigest() in said
                  and m.status()['sensor_firmware'] == "there",
                  "the right one: %s" % (said,))
        # A file that can't be written leaves nothing behind
        os.remove(m.firmware)
        directory = os.path.dirname(m.firmware)
        with open(m.firmware + ".setup", "w") as f:
            f.write("mine")
        with refused(os, 'replace'):
            check("can't be written" in m.fails('INDX_SETUP_SENSOR_FIRMWARE'),
                  "a full disk")
        check(os.listdir(directory) == [os.path.basename(m.firmware)
                                        + ".setup"],
              "left behind: %s" % (os.listdir(directory),))
        m.run('INDX_SETUP_SENSOR_FIRMWARE')
        with open(m.firmware + ".setup") as f:
            check(f.read() == "mine" and os.path.exists(m.firmware),
                  "a file beside it")
        # Head and board must both be of it
        os.remove(m.firmware)
        m.extension.firmware_fingerprint = fingerprint(
            b"\x09\x08\x07\x06", older["fw-xbuddy-extension.bin"])
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE')
        check("a different version" in said and not os.path.exists(m.firmware),
              "head and board of two versions: %s" % (said,))
        m.extension.firmware_fingerprint = fingerprint(
            b"\x09\x08\x07\x06", last["fw-xbuddy-extension.bin"])
        # A file that is named, and one of another printer
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE',
                     FILE=os.path.join(m.config_dir, "a_older.bbf"))
        check("a different version" in said and not os.path.exists(m.firmware),
              "the older one: %s" % (said,))
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE',
                     FILE=os.path.join(m.config_dir, "c_core_one.bbf"))
        check("isn't for a Core One with INDX" in said, "no INDX: %s"
              % (said,))
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE',
                     FILE=os.path.join(m.config_dir, "d_broken.bbf"))
        check("can't be read" in said, "no firmware: %s" % (said,))
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        make_bbf(os.path.join(m.config_dir, "last.bbf"), last)
        said = m.run('INDX_SETUP_SENSOR_FIRMWARE', UNCHECKED=1)
        check("NOT checked" in said and os.path.exists(m.firmware),
              "on the owner's word: %s" % (said,))

def test_status():
    with tempfile.TemporaryDirectory() as tmp:
        m = Machine(tmp)
        # Moonraker asks many times a second: no file is read for it
        opened = []
        real_open = setup.open if hasattr(setup, "open") else open
        def counting_open(*args, **kwargs):
            opened.append(args[0])
            return real_open(*args, **kwargs)
        setup.open = counting_open
        try:
            for _ in range(5):
                m.status()
        finally:
            del setup.open
        check(not opened, "the status reads files: %s" % (opened,))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
