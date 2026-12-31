#!/usr/bin/env python3
# What ends a wait that has g-code to itself when what it waits for can
# not happen any more (#384): a chamber that is too hot turns the heaters
# off at once, and cancels the print when g-code is free.  A lost nozzle
# turns its heater off at once, and pauses the print when g-code is free.
#
# And how a print ends that is to stop, by a soft abort or such a chamber:
# whatever waits ends (#400), no further line of the file runs (#398), and
# the print that comes after it is left alone (#399).
#
# This runs klippy's own reactor (in a time of its own), g-code, heaters,
# SD card, [pause_resume], [soft_cancel] and [chamber_protection].  One
# test goes over every loop of klippy/extras that waits: it asks whether
# it is to stop (get_stop_reason() of soft_cancel.py), or WAITS has the
# reason why it need not.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, logging, os, socket, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
EXTRAS_DIR = os.path.join(REPO_DIR, "klippy", "extras")
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
class FakeLib:
    get_monotonic = staticmethod(lambda: 0.)
sys.modules['chelper'] = chelper = type(sys)('chelper')
chelper.get_ffi = lambda: (None, FakeLib)

import gcode as klippy_gcode, reactor, toolhead
from extras import (chamber_protection, gcode_macro, heaters, indx_head,
                    indx_toolchanger, pause_resume, pid_calibrate,
                    print_stats, soft_cancel, virtual_sdcard)
import inline_executor

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# How long a wait is watched that goes on
LIMIT = 3600.

# The reactor of klippy, whose time goes on when there is nothing to do
class Reactor(reactor.SelectReactor):
    def __init__(self):
        reactor.SelectReactor.__init__(self)
        self.now = 1.
        self.monotonic = lambda: self.now
    def _setup_async_callbacks(self):
        pass
    def _dispatch_loop(self):
        while self._process:
            # (a timer may wait, and the time goes on meanwhile)
            delay = self._check_timers(self.now, False)
            self.now += max(1e-6, delay)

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
    def has_section(self, section):
        return False
    def get(self, option, default=None, **limits):
        return self.values.get(option, default)
    getfloat = getint = getboolean = get
    def getlist(self, option, default=None):
        return self.values.get(option, default)
    def getchoice(self, option, choices, default=None):
        return choices[self.get(option, default)]

# (a dwell waits until no more than a second is left of it, as that of
# klippy does)
class FakeToolhead:
    print_time = 0.
    def __init__(self, reactor):
        self.reactor = reactor
    def dwell(self, delay):
        self.print_time = delay + max(self.print_time,
                                      self.reactor.monotonic())
        self.reactor.pause(self.print_time - 1.)
    def get_last_move_time(self):
        return 0.
    def register_lookahead_callback(self, callback):
        pass
    # (nothing in here moves the head)
    def get_position(self):
        return [0., 0., 0., 0.]
    def get_status(self, eventtime):
        return {'homed_axes': "xyz"}

class FakeGcodeMove:
    class position:
        e = 0.
    def get_status(self, eventtime=None):
        return {'position': self.position, 'extrude_factor': 1.}

class FakeWebhooks:
    def __init__(self):
        self.endpoints = {}
    def register_endpoint(self, path, callback):
        self.endpoints[path] = callback

# The pin of a heater, and its sensor
class FakePin:
    power = 0.
    def __init__(self, printer):
        self.get_mcu = lambda: self
        self.printer = printer
    def estimated_print_time(self, eventtime):
        return eventtime
    def setup_cycle_time(self, cycle_time):
        pass
    setup_max_duration = setup_cycle_time
    def set_pwm(self, print_time, value):
        self.power = value

class FakeSensor:
    def setup_minmax(self, min_temp, max_temp):
        pass
    def setup_callback(self, callback):
        self.callback = callback
    def get_report_time_delta(self):
        return 0.3

# A sensor that nothing regulates
class Passive:
    temp = 25.
    def get_temp(self, eventtime):
        return self.temp, 0.

class FakeFan:
    class fan:
        max_power = 1.
        def get_status(eventtime):
            return {'speed': 1.}
        def set_speed(value, print_time=None):
            pass
        set_speed_from_command = set_speed

class Printer:
    config_error = ConfigError
    command_error = klippy_gcode.CommandError
    def __init__(self):
        self.reactor = Reactor()
        self.handlers = {}
        self.objects = {}
    def invoke_shutdown(self, msg):
        raise SystemExit("FAIL shutdown: %s" % (msg,))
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
        # (verify_heater: nothing here heats too little)
        return self.objects.setdefault(name, object())
    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)
    def send_event(self, event, *params):
        return [cb(*params) for cb in self.handlers.get(event, [])]

# A printer with a nozzle and a bed that heat by two degrees a second.
# soft: with [soft_cancel], which has a TEMPERATURE_WAIT of its own
class Machine:
    def __init__(self, soft=False, on_error=None, protection=True):
        self.printer = printer = Printer()
        self.reactor = printer.reactor
        self.objects = objects = printer.objects
        self.gcode = klippy_gcode.GCodeDispatch(printer)
        self.said = []
        self.gcode.register_output_handler(self.said.append)
        self.dir = tempfile.TemporaryDirectory()
        def config(section, **values):
            return FakeConfig(printer, section, **values)
        self.chamber, self.room = Passive(), Passive()
        objects.update({
            'gcode': self.gcode, 'toolhead': FakeToolhead(self.reactor),
            'gcode_move': FakeGcodeMove(), 'webhooks': FakeWebhooks(),
            'aio_executor': inline_executor.InlineDispatcher(),
            'pins': self, 'temperature_sensor chamber': self.chamber,
            'temperature_sensor room': self.room,
            'fan_generic fan': FakeFan()})
        objects['gcode_macro'] = gcode_macro.PrinterGCodeMacro(
            config("gcode_macro"))
        self.heaters = objects['heaters'] = heaters.PrinterHeaters(
            config("heaters"))
        self.heaters.setup_sensor = lambda config: FakeSensor()
        objects['pid_calibrate'] = pid_calibrate.PIDCalibrate(
            config("pid_calibrate"))
        self.pins = []
        for name in ("extruder", "heater_generic bed"):
            heater = self.heaters.setup_heater(config(
                name, min_temp=0., max_temp=300., control="pid", pid_Kp=20.,
                pid_Ki=.5, pid_Kd=100., heater_pin=name))
            objects.setdefault(name, heater)
            self.pins.append([heater, heater.mcu_pwm, 25.])
        self.nozzle, self.bed = [heater for heater, pin, t in self.pins]
        # (as the sections of the sensors do)
        for name in ("chamber", "room"):
            name = "temperature_sensor %s" % (name,)
            self.gcode.register_mux_command(
                'TEMPERATURE_WAIT', "SENSOR", name,
                self.heaters.cmd_TEMPERATURE_WAIT)
        objects['print_stats'] = self.stats = print_stats.PrintStats(
            config("print_stats"))
        self.sd = objects['virtual_sdcard'] = virtual_sdcard.VirtualSD(
            config("virtual_sdcard", path=self.dir.name,
                   **({'on_error_gcode': on_error} if on_error else {})))
        objects['pause_resume'] = self.resume = pause_resume.PauseResume(
            config("pause_resume"))
        if protection:
            objects['chamber_protection'] = self.guard = (
                chamber_protection.ChamberProtection(config(
                    "chamber_protection", fans=["fan_generic fan"],
                    sensor="temperature_sensor chamber")))
        if soft:
            objects['soft_cancel'] = self.cancel = soft_cancel.SoftCancel(
                config("soft_cancel"))
        printer.send_event("klippy:connect")
        # What runs: a mark of a file, and each CANCEL_PRINT and PAUSE
        self.ran = []
        self.gcode.register_command(
            "MARK", lambda gcmd: self.ran.append("MARK"))
        self.gcode.register_command("SLOW", self.cmd_SLOW)
        dwell = object.__new__(toolhead.ToolHeadCommandHelper)
        dwell.printer, dwell.toolhead = printer, objects['toolhead']
        self.gcode.register_command("G4", dwell.cmd_G4)
        for name in ("CANCEL_PRINT", "PAUSE"):
            self.count(name)
        self.reactor.register_timer(self.step, self.reactor.NOW)
    def count(self, name):
        func = self.gcode.register_command(name, None)
        def run(params):
            self.ran.append(name)
            func(params)
        self.gcode.ready_gcode_handlers[name] = run
    # A command that takes no notice of anything, and turns a heater on at
    # its end
    def cmd_SLOW(self, gcmd):
        self.reactor.pause(self.reactor.monotonic()
                           + gcmd.get_float('SECONDS', 5.))
        self.gcode.run_script_from_command(HEAT)
        self.ran.append("SLOW")
    def setup_pin(self, pin_type, name):
        return FakePin(self.printer)
    # The heaters, ten times a second
    def step(self, eventtime):
        for entry in self.pins:
            heater, pin, temp = entry
            entry[2] = temp + .2 * pin.power - .0002 * (temp - 25.)
            heater.stats(eventtime)
            heater.sensor.callback(eventtime, entry[2])
        return eventtime + .1
    def set_temp(self, heater, temp):
        for entry in self.pins:
            if entry[0] is heater:
                entry[2] = temp
        heater.smoothed_temp = temp
    def at(self, when, func):
        self.reactor.register_callback(lambda e: func(), when)
    # The chamber as it is from a time on
    def heat_chamber(self, when, temp=67.):
        self.at(when, lambda: setattr(self.chamber, 'temp', temp))
    # A command that the console sends at the start: when it ended (None:
    # it did not), and with which error.  (Not in step with the check of
    # the chamber, once a second: a wait that looks at its heater at the
    # moment that it is turned off would hide what turns it on again.)
    def send(self, script, when=2.4):
        result = {'end': None, 'error': None}
        def run():
            try:
                self.gcode.run_script(script)
            except self.gcode.error as e:
                result['error'] = str(e)
            result['end'] = self.reactor.now
        self.at(when, run)
        return result
    def write_file(self, name, *lines):
        with open(os.path.join(self.dir.name, name), "w") as f:
            f.write("\n".join(lines) + "\n")
    # A file that is printed from the start on
    def print_file(self, *lines):
        self.write_file("a.gcode", *lines)
        self.send("SDCARD_PRINT_FILE FILENAME=a.gcode")
    def abort(self, when):
        self.at(when, lambda: self.cancel._do_abort("test"))
    # What a print that was stopped leaves, and nothing that still stops
    def is_over(self, *states):
        return (self.stats.state in states and self.sd.current_file is None
                and not self.sd.is_active() and not self.nozzle.target_temp
                and not self.bed.target_temp and not self.gcode.mutex.test()
                and soft_cancel.get_stop_reason(self.printer) is None)
    # (klippy is ready once every macro of the test is there)
    def run(self, until):
        self.printer.send_event("klippy:ready")
        self.at(until, self.reactor.end)
        self.reactor.run()
        self.dir.cleanup()
    def state(self):
        return ("print '%s', ran %s, targets %.0f and %.0f, g-code %s, said %s"
                % (self.stats.state, self.ran, self.nozzle.target_temp,
                   self.bed.target_temp,
                   "held" if self.gcode.mutex.test() else "free",
                   self.said[-8:]))

HEAT = "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=215"
WAIT = "TEMPERATURE_WAIT SENSOR=extruder MINIMUM=210"
ROOM = "TEMPERATURE_WAIT SENSOR=\"temperature_sensor room\""

def machines(**params):
    for soft in (False, True):
        yield ("soft_cancel" if soft else "heaters"), Machine(soft, **params)

# The print of a file waits for its nozzle, and the chamber gets too hot:
# the wait ends with an error, the print is cancelled once - whatever it
# runs when it fails - and g-code is free.  Also if the chamber was
# cooler again before that, and for a wait that begins just then.
def test_chamber_stops_print():
    for on_error, state in ((None, "standby"), ("CANCEL_PRINT", "cancelled"),
                            ("MARK\nCANCEL_PRINT", "cancelled")):
        for when in (20., 2.5):
            for what, m in machines(on_error=on_error):
                m.print_file(HEAT, WAIT, "MARK", "MARK")
                m.heat_chamber(when)
                m.heat_chamber(when + 1.5, 50.)
                later = m.send("SET_HEATER_TEMPERATURE HEATER=extruder"
                               " TARGET=0", when + 10.)
                m.run(when + 20.)
                marks = 1 if on_error and "MARK" in on_error else 0
                check(m.ran.count("CANCEL_PRINT") == 1
                      and m.ran.count("MARK") == marks
                      and m.stats.state == state and not m.sd.is_active()
                      and m.sd.current_file is None
                      and not m.nozzle.target_temp and later['end']
                      and later['error'] is None
                      and any(["too hot" in s for s in m.said
                               if s.startswith("!!")])
                      and not m.guard.is_stopping_print(),
                      "%s: a critical chamber at %.1fs, on_error_gcode %s: %s"
                      % (what, when, on_error, m.state()))

# ... also where there is no CANCEL_PRINT, or one that fails: the file is
# unloaded all the same, and the next one can be printed
def test_chamber_without_cancel():
    def fails(params):
        raise klippy_gcode.CommandError("no")
    for handler in (None, fails):
        for what, m in machines():
            handlers = m.gcode.ready_gcode_handlers
            handlers.pop("CANCEL_PRINT")
            if handler is not None:
                handlers["CANCEL_PRINT"] = handler
            m.print_file(HEAT, WAIT, "MARK")
            m.heat_chamber(20.)
            m.heat_chamber(30., 40.)
            m.at(60., lambda: check(
                m.sd.current_file is None and not m.sd.is_active()
                and not m.ran and not m.nozzle.target_temp
                and not m.guard.is_stopping_print(),
                "%s, CANCEL_PRINT %s: %s" % (what, handler, m.state())))
            again = m.send("SDCARD_PRINT_FILE FILENAME=b.gcode", 70.)
            m.write_file("b.gcode", "MARK")
            m.run(80.)
            check(again['end'] and again['error'] is None
                  and m.ran == ["MARK"] and m.stats.state == "complete",
                  "%s, CANCEL_PRINT %s, the next file: %s, %s"
                  % (what, handler, again, m.state()))

# ... and the same without a print: the command ends with an error, and
# so does the next one, which a host has sent already.  Until the heater
# is on again.
def test_chamber_without_print():
    for what, m in machines():
        waits = [m.send(HEAT + "\n" + WAIT), m.send(WAIT, 15.)]
        m.heat_chamber(10.)
        m.heat_chamber(30., 40.)
        again = m.send(HEAT + "\n" + WAIT, 40.)
        m.run(400.)
        for wait in waits:
            check(wait['end'] and wait['end'] < 17.
                  and "got too hot" in wait['error'],
                  "%s: no print, a critical chamber: %s, %s"
                  % (what, wait, m.state()))
        check(again['end'] and again['error'] is None
              and m.nozzle.smoothed_temp >= 210. and not m.ran,
              "%s: a cool chamber again: %s, %s" % (what, again, m.state()))

# What waits on: a wait without a print, for something to cool down or for
# a sensor that nothing regulates, and one for a heater that is on
def test_waits_that_go_on():
    # (in a print that is to be cancelled none does, also not one for
    # something to cool down: the cancel needs g-code)
    for what, m in machines():
        m.set_temp(m.nozzle, 60.)
        m.print_file("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=30", "MARK")
        m.heat_chamber(10.)
        m.at(9., lambda: check(m.stats.state == "printing" and not m.ran,
                               "%s: cooling: %s" % (what, m.state())))
        m.run(15.)
        check(m.ran == ["CANCEL_PRINT"] and m.is_over("standby"),
              "%s: a nozzle that cools in a print that is stopped: %s"
              % (what, m.state()))
    # A sensor, with a chamber that is critical and no print to stop, and
    # with a print and a chamber that is not
    for hot, script in ((True, ROOM + " MINIMUM=30"),
                        (True, ROOM + " MAXIMUM=20"),
                        (True, "G4 P3600000"),
                        (False, ROOM + " MINIMUM=30")):
        for what, m in machines():
            wait = m.send(script)
            if hot:
                m.heat_chamber(10.)
            m.run(600.)
            check(wait['end'] is None, "%s: %s: %s" % (what, script, wait))
    # One that waits to get warm in a print that is to be cancelled does
    # not: nothing heats any more, and the cancel needs g-code
    for what, m in machines():
        m.print_file(HEAT, ROOM + " MINIMUM=30", "MARK")
        m.heat_chamber(10.)
        m.run(20.)
        check(m.ran == ["CANCEL_PRINT"] and m.stats.state == "standby",
              "%s: a sensor in a print that is stopped: %s"
              % (what, m.state()))
    # A heater that is on, and one that is off with nothing that keeps it
    # off (a command for that may be all that is missing: as it was)
    for what, m in machines():
        wait = m.send(HEAT + "\n" + WAIT)
        m.run(300.)
        check(wait['end'] and wait['error'] is None and wait['end'] > 80.,
              "%s: up to a temperature: %s" % (what, wait))
    for what, m in machines(protection=False):
        wait = m.send(WAIT)
        m.run(600.)
        check(wait['end'] is None, "%s: a heater that is off: %s"
              % (what, wait))

# A nozzle that is lost: the wait ends, and the print is paused before
# its next line - as with M109.  A wait that begins then is an error.
def test_lost_nozzle():
    for what, m in machines(on_error="CANCEL_PRINT"):
        head = object.__new__(indx_head.IndxHead)
        head.printer, head.heater_inhibit = m.printer, None
        head.state, head.fault_lockout = "ready", False
        head._guard_heater(m.nozzle)
        class Changer:
            printer, gcode, heater, busy = m.printer, m.gcode, m.nozzle, False
            counts, from_host, held = {'lost_nozzles': 0}, None, (True, 3)
            name, change_due = "changer", None
            def get_held_tool(self):
                return self.held
            def current_job(self, fresh=True):
                return 1, "file", "printing"
            def is_printing(self):
                return True
            def _set_tool(self, tool):
                self.held = (False, None)
        changer = Changer()
        changer.head = head
        lost = indx_toolchanger.IndxToolchanger._handle_lost_tool
        m.print_file(HEAT, WAIT, "MARK")
        m.at(20., lambda: lost(changer, 20.))
        wait = m.send(WAIT, 30.)
        m.run(40.)
        check(m.ran == ["PAUSE"] and m.stats.state == "paused"
              and m.resume.is_paused and changer.counts['lost_nozzles'] == 1,
              "%s: a lost nozzle: %s" % (what, m.state()))
        check(wait['end'] and "no nozzle" in wait['error'],
              "%s: a wait without a nozzle: %s" % (what, wait))

# SOFT_ABORT, which turns the heaters off as well
def test_soft_abort():
    m = Machine(True)
    m.print_file(HEAT, WAIT, "MARK")
    m.at(20., lambda: m.cancel._do_abort("test"))
    m.run(30.)
    check(m.ran == ["CANCEL_PRINT"] and m.stats.state == "standby"
          and not m.cancel.aborting, "SOFT_ABORT: %s" % (m.state(),))

# What stops a print: a soft abort, or a chamber that is critical
STOPS = {'soft abort': lambda m, when: m.abort(when),
         'chamber': lambda m, when: m.heat_chamber(when)}

# The command that runs takes no notice of the stop: no further line of the
# file runs all the same - also of one that has no other line, which is not
# complete then - and the print is cancelled once (#398)
def test_no_further_line():
    for name, stop in sorted(STOPS.items()):
        for more in ([], ["MARK"], [HEAT, "MARK"], ["MARK"] * 3000):
            m = Machine(True)
            m.print_file("SLOW", *more)
            stop(m, 5.)
            m.run(20.)
            check(m.ran == ["SLOW", "CANCEL_PRINT"]
                  and m.is_over("cancelled"),
                  "%s, %d lines more: %s" % (name, len(more), m.state()))
    # A file that aborts its own print, which must not wait for itself
    m = Machine(True)
    m.print_file(HEAT, "SOFT_ABORT", "MARK")
    m.run(20.)
    check(m.ran == ["CANCEL_PRINT"] and m.is_over("cancelled"),
          "SOFT_ABORT in a file: %s" % (m.state(),))
    # ... and a file that nothing stops
    for soft in (False, True):
        m = Machine(soft)
        m.print_file("SLOW", "MARK", "MARK")
        m.run(20.)
        check(m.ran == ["SLOW", "MARK", "MARK"]
              and m.stats.state == "complete" and m.nozzle.target_temp,
              "a print: %s" % (m.state(),))

# The pseudo-terminal of a host
class Peer:
    def __init__(self, m):
        self.m = m
        self.sock, self.own = socket.socketpair()
        self.sock.setblocking(False)
        self.own.setblocking(False)
        start_args = {'gcode_fd': self.own.fileno()}
        m.printer.get_start_args = lambda: start_args
        # (a socket that is polled by the time of the test, while klippy wants
        # to read it)
        self.callback = None
        m.reactor.register_fd = self.register_fd
        m.reactor.unregister_fd = lambda handle: self.register_fd(None, None)
        self.io = klippy_gcode.GCodeIO(m.printer)
        self.io._handle_ready()
        m.printer.get_start_args = lambda: {}
        m.reactor.register_timer(self.poll, m.reactor.NOW)
    def register_fd(self, fd, callback):
        self.callback = callback
        return self
    def poll(self, eventtime):
        if self.callback is None:
            return eventtime + .001
        try:
            self.own.recv(1, socket.MSG_PEEK)
        except BlockingIOError:
            return eventtime + .001
        # (also while a line of an earlier read runs)
        self.m.reactor.register_callback(self.callback)
        return eventtime + .001
    def send(self, when, *lines):
        data = "".join([line + "\n" for line in lines]).encode()
        self.m.at(when, lambda: self.sock.sendall(data))
# A tool changer that knows which print there is, and nothing else
def add_changer(m):
    tc = object.__new__(indx_toolchanger.IndxToolchanger)
    tc.printer, tc.reactor, tc.gcode = m.printer, m.reactor, m.gcode
    tc.calibrating, tc.tool = None, None
    tc.unknown_nozzle, tc.notice = False, None
    tc.toolhead = m.objects['toolhead']
    tc.name, tc.head_in_dock, tc.lost_tool = "indx_toolchanger", None, None
    tc.busy, tc.last_change = False, {'id': 0, 'completed': False}
    tc.counts = {'failed_changes': 0}
    tc._init_stream()
    # (what is read of the head, for a pause and its end)
    tc.get_print_tool = lambda: (None, None)
    tc.get_resume_problem = lambda tool, gcode_tool: None
    tc.is_in_bin = lambda: False
    tc._xy_homed = lambda eventtime: True
    m.objects.update(indx_toolchanger=tc, idle_timeout=FakeIdleTimeout())
    m.printer.register_event_handler("pause_resume:cancel_host_print",
                                     tc._close_host_print)
    return tc
# ... and one that prints what a host sends
def host_machine():
    m = Machine(True)
    # (klippy has its reader before any section)
    peer = Peer(m)
    m.objects['gcode_io'] = peer.io
    tc = add_changer(m)
    m.moved = []
    for name in ("G1", "M105"):
        m.gcode.register_command(name, None)
        m.gcode.register_command(
            name, lambda gcmd: m.moved.append(gcmd.get_commandline()))
    tc._start_host_print(True)
    return m, tc, peer

# (#445) The print of a host that is stopped: the lines that the host had sent
# by then are read, or are about to be.  None of them runs, each is answered,
# and the print is cancelled once.  What ends something, or asks for the
# state of the printer, does run
def test_no_further_line_of_a_host():
    more = [HEAT, "N12 G1 X80 Y65 F3000", "", "; a comment", "M105", "MARK",
            "PAUSE", "CANCEL_PRINT"]
    for stop, wait, late in (
            (lambda m: m.abort(2.7), ["G4 P6000"], False),
            (lambda m: m.abort(2.7), [HEAT, WAIT], False),
            (lambda m: m.abort(2.7), ["SLOW"], False),
            (lambda m: m.heat_chamber(2.7), ["SLOW"], False),
            (lambda m: None, ["SOFT_ABORT"], False),
            # (read while the first line still waits)
            (lambda m: m.abort(3.2), ["SLOW SECONDS=2"], True)):
        m, tc, peer = host_machine()
        if late:
            peer.send(2.4, *wait)
            peer.send(2.6, *more)
        else:
            peer.send(2.4, *(wait + more))
        stop(m)
        m.run(12.)
        ran = [r for r in m.ran if r != "SLOW"]
        what = "%s, late: %s" % (wait, late)
        check(ran == ["CANCEL_PRINT"] and m.moved == ["M105"]
              and not m.nozzle.target_temp and not m.cancel.aborting,
              "%s: moved %s, %s" % (what, m.moved, m.state()))
        said = "\n".join(m.said).split("\n")
        check(said.count("ok") == len(wait + more)
              and len([s for s in said if "action:cancel" in s]) == 1,
              "%s: the host was told %s" % (what, said))
    # The next print of the host, and a line that somebody types in its
    # terminal while a file is stopped, run
    m, tc, peer = host_machine()
    peer.send(2.4, "SOFT_ABORT", "MARK")
    m.at(4., lambda: tc._start_host_print(True))
    peer.send(4.1, HEAT, "G1 X1", "MARK")
    m.run(6.)
    check(m.ran == ["CANCEL_PRINT", "MARK"] and m.moved == ["G1 X1"]
          and m.nozzle.target_temp == 215.,
          "the next print of a host: moved %s, %s" % (m.moved, m.state()))

# A host that sends one line for each "ok", and once it reads "action:cancel"
# its own end of the print.  A screen cancels while a line runs: the next line
# of the print, sent for the "ok" of that one, does not run any more, and what
# the host sends for the cancel does, also if the host had nothing left to
# send.  A host that cancels its print itself goes on with its lines
def test_last_line_of_a_host():
    end = ["G1 X1", "HOST_PRINT STATE=end", "MARK"]
    for lines, moved in (
            (["SLOW SECONDS=2", "G1 X80 Y65", HEAT, "MARK"], ["G1 X1"]),
            (["SLOW SECONDS=2"], ["G1 X1"]),
            (["SLOW SECONDS=2", "CANCEL_PRINT", "G1 X80 Y65", "MARK"],
             ["G1 X80 Y65"])):
        m, tc, peer = host_machine()
        what, own_cancel = "%s" % (lines,), "CANCEL_PRINT" in lines
        left, sent = list(lines), []
        def send_next():
            if left:
                sent.append(left.pop(0))
                peer.send(m.reactor.now + .02, sent[-1])
        def hear(msg):
            for line in msg.split("\n"):
                if "action:cancel" in line and not own_cancel:
                    left[:] = end
                    if not sent:
                        send_next()
                elif line == "ok":
                    sent.pop(0)
                    send_next()
        m.gcode.register_output_handler(hear)
        m.gcode.register_command("HOST_PRINT", tc.cmd_HOST_PRINT)
        m.at(2.4, send_next)
        if not own_cancel:
            m.send("TURN_OFF_HEATERS\nCANCEL_PRINT", 3.)
        m.run(12.)
        check(m.ran == ["SLOW", "CANCEL_PRINT", "MARK"] and m.moved == moved
              and not left and not sent
              and (own_cancel or not m.nozzle.target_temp),
              "a host with %s: moved %s, %s" % (what, m.moved, m.state()))

# (#476) A line of which only the start was read when its print was canceled is
# one of those that the host had sent by then: it does not run once its end
# comes, wherever it was cut, and is answered once.  The next line is a new
# one.  Canceled by a screen, by a soft abort, and by a chamber that is too hot
def test_started_line_of_a_host():
    screen = lambda m, when: m.at(
        when, lambda: m.resume.run_sent("CANCEL_PRINT JOB=1"))
    def run(what, stop, before, start, end, moved, oks, twice=False):
        m, tc, peer = host_machine()
        def send(when, data):
            m.at(when, lambda: peer.sock.sendall(data))
        send(2.1, before + start[:len(start) // 2])
        send(2.13, start[len(start) // 2:])
        stop(m, 2.2)
        if twice:
            # (that print is over by then)
            m.at(3.4, lambda: m.resume.run_sent("CANCEL_PRINT"))
        # (cool again, so that nothing else turns the heater off)
        m.at(3.6, lambda: setattr(m.chamber, 'temp', 25.))
        send(4., end)
        m.at(4.5, lambda: check(
            m.moved == moved and not m.nozzle.target_temp,
            "%s, the end of the line: moved %s, %s"
            % (what, m.moved, m.state())))
        send(5., b"G1 X1\n" + HEAT.encode() + b"\n")
        m.run(6.)
        said = "\n".join(m.said).split("\n")
        check(m.moved == moved + ["G1 X1"] and m.nozzle.target_temp == 215.
              and tc.current_job()[2] == "none"
              and said.count("ok") == oks + 2
              and len([s for s in said if "action:cancel" in s]) == 1 + twice,
              "%s, the lines after it: moved %s, %s, %d ok" % (
                  what, m.moved, m.state(), said.count("ok")))
    stops = (("a screen", screen),
             ("SOFT_ABORT", lambda m, when: m.abort(when)),
             ("the chamber", lambda m, when: m.heat_chamber(when)))
    for name, stop in stops:
        for line in (HEAT, "N7 G1 X80 Y65 F3000 ; 20 \u00b0C"):
            line = line.encode()
            for i in range(1, len(line) + 1):
                run("%s, %s, cut at %d" % (name, line, i), stop, b"",
                    line[:i], line[i:] + b"\n", [], 1)
        # After a line that is complete, and before one more
        run(name + ", after a line", stop, b"M105\n", b"G1 X8", b"0\nM105\n",
            ["M105", "M105"], 3)
        # Nothing of a command was read yet, and never is
        for start in (b"  ", b"; a comm", b"\r"):
            run("%s, %s" % (name, start), stop, b"", start, b" G1 X80\n",
                [], 1)
        # What runs in a stop runs all the same
        run(name + ", M105", stop, b"", b"M10", b"5\n", ["M105"], 1)
        run(name + ", canceled twice", stop, b"", b"G1 X8", b"0\n", [], 1,
            twice=True)
        # (nothing was started: the next line is a new one)
        run(name + ", no start", stop, b"M105\n", b"", b"G1 X80\n",
            ["M105", "G1 X80"], 2)
    # A host that cancels its print itself goes on with its lines
    m, tc, peer = host_machine()
    m.at(2.1, lambda: peer.sock.sendall(b"CANCEL_PRINT\nG1 X8"))
    m.at(2.3, lambda: peer.sock.sendall(b"0\n"))
    m.run(3.)
    check(m.ran == ["CANCEL_PRINT"] and m.moved == ["G1 X80"],
          "canceled by the host: moved %s, %s" % (m.moved, m.state()))

class FakeIdleTimeout:
    def get_status(self, eventtime):
        return {'state': "Printing"}

# A print that is paused when it is to stop: cancelled as ever, also if it
# is told to go on just then
def test_paused():
    for name, stop in sorted(STOPS.items()):
        for pause, resume in (("PAUSE", "RESUME"), ("M25", "M24")):
            for again in (None, 10.0001, 10.02):
                m = Machine(True)
                m.print_file("SLOW", "MARK")
                m.send(pause, 5.)
                stop(m, 10.)
                if again:
                    m.send(resume, again)
                m.run(30.)
                ran = [r for r in m.ran if r != "PAUSE"]
                # (the chamber is looked at once a second: a print that
                # goes on before that is stopped later)
                if again and name == "chamber" and "MARK" in ran:
                    ran.remove("MARK")
                    check(m.stats.state == "complete", m.state())
                    continue
                check(ran == ["SLOW", "CANCEL_PRINT"]
                      and m.is_over("cancelled"),
                      "%s, paused by %s, %s at %s: %s"
                      % (name, pause, resume, again, m.state()))

# The print that comes after one that was stopped keeps its state and its
# heaters, and its waits do not end - or it is refused while the stop is
# not done, with a word about that (#399).  Started at any moment, the same
# file or another, and by one who tries until it is taken.
def test_next_print():
    starts = ("SDCARD_PRINT_FILE FILENAME=%s", "M23 %s\nM24",
              "SOFT_ABORT_RESET\nSDCARD_PRINT_FILE FILENAME=%s")
    refused = 0
    for name, stop in sorted(STOPS.items()):
        for on_error in (None, "CANCEL_PRINT"):
            for i, delay in enumerate((.0001, .01, .04, .0501, .06, .11, .6,
                                       1.2)):
                for file in ("a.gcode", "b.gcode"):
                    m = Machine(True, on_error=on_error)
                    m.write_file("b.gcode", HEAT, WAIT, "MARK")
                    m.print_file(HEAT, WAIT, "MARK")
                    # (not in step with what looks at the clock in between)
                    stop(m, 20. + i * .013)
                    tries = []
                    start = starts[i % len(starts)] % (file,)
                    def again():
                        tries.append(m.send(start, m.reactor.now))
                        m.at(m.reactor.now + .01, look)
                    def look():
                        if tries[-1]['end'] is None:
                            m.at(m.reactor.now + .01, look)
                        elif tries[-1]['error']:
                            again()
                    # (the chamber is looked at once a second, and one that
                    # stays critical would stop the next print as well)
                    def begin():
                        if soft_cancel.get_stop_reason(m.printer) is None:
                            m.at(m.reactor.now + .001, begin)
                            return
                        m.chamber.temp = 30.
                        m.at(m.reactor.now + delay, again)
                    m.at(20.0001, begin)
                    m.run(200.)
                    what = "%s, on_error_gcode %s, %s after %.4fs" % (
                        name, on_error, start, delay)
                    said = [t['error'] for t in tries if t['error']]
                    refused += len([e for e in said
                                    if "still being stopped" in e])
                    check(not [e for e in said if "SD busy" not in e
                               and "still being stopped" not in e],
                          "%s: %s" % (what, sorted(set(said))))
                    check(m.ran == ["CANCEL_PRINT", "MARK"]
                          and m.stats.state == "complete"
                          and m.nozzle.target_temp == 215.,
                          "%s: %s, %d tries" % (what, m.state(), len(tries)))
    check(refused, "no start was refused while a print was being stopped")

# A soak and a dwell end like every other wait, in a print and typed
# (#400), and take their time otherwise
def test_soak():
    for soak in ("SOAK_WAIT MINUTES=60", "SOAK_WAIT SECONDS=3600",
                 "G4 P3600000"):
        for name, stop in sorted(STOPS.items()):
            m = Machine(True, on_error="CANCEL_PRINT")
            m.print_file(HEAT, soak, "MARK")
            stop(m, 20.)
            m.run(25.)
            check(m.ran == ["CANCEL_PRINT"] and m.is_over("cancelled"),
                  "%s, %s: %s" % (soak, name, m.state()))
        # (typed: nothing is to be cancelled in a hot chamber)
        for name, stop in sorted(STOPS.items()):
            m = Machine(True)
            wait = m.send(soak)
            stop(m, 20.)
            m.run(LIMIT + 10.)
            if name == "chamber":
                check(wait['error'] is None and wait['end'] > LIMIT,
                      "%s without a print, %s: %s" % (soak, name, wait))
            else:
                check("Soft abort" in wait['error'] and wait['end'] < 23.,
                      "%s without a print, %s: %s" % (soak, name, wait))
    m = Machine()
    m.print_file(HEAT, "G4 P30500", "MARK")
    m.at(31.5, lambda: check(not m.ran, "G4: %s" % (m.state(),)))
    m.run(33.5)
    check(m.ran == ["MARK"] and m.stats.state == "complete"
          and m.nozzle.target_temp, "G4 of 30.5s: %s" % (m.state(),))

# What a stop runs itself may wait: a CANCEL_PRINT, on its own and in the
# on_error_gcode.  Also if both stops come at once.
def test_cleanup_may_wait():
    both = [STOPS['chamber'], STOPS['soft abort']]
    for name, stops in (("chamber", both[:1]), ("soft abort", both[1:]),
                        ("both", both)):
        for on_error in (None, "CANCEL_PRINT"):
            for line in (WAIT, "SLOW"):
                m = Machine(True, on_error=on_error)
                handlers = m.gcode.ready_gcode_handlers
                cancel, waits = handlers["CANCEL_PRINT"], []
                def run(params):
                    waits.append([m.reactor.now, None])
                    m.gcode.run_script_from_command(ROOM + " MAXIMUM=30")
                    waits[-1][1] = m.reactor.now
                    cancel(params)
                handlers["CANCEL_PRINT"] = run
                m.room.temp = 40.
                m.print_file(HEAT, line, "MARK")
                for stop in stops:
                    stop(m, 5.)
                m.at(60., lambda: setattr(m.room, 'temp', 25.))
                m.run(80.)
                check([r for r in m.ran if r != "SLOW"] == ["CANCEL_PRINT"]
                      and waits and waits[0][1] and waits[0][1] >= 60.
                      and m.is_over("standby", "cancelled"),
                      "%s, on_error_gcode %s, %s: a CANCEL_PRINT that waits:"
                      " %s, %s" % (name, on_error, line, waits, m.state()))

# A soft abort without a CANCEL_PRINT, or with one that fails: the file is
# unloaded all the same, and the next one can be printed
def test_soft_abort_without_cancel():
    def fails(params):
        raise klippy_gcode.CommandError("no")
    for handler in (None, fails):
        for line in (WAIT, "SLOW"):
            m = Machine(True)
            handlers = m.gcode.ready_gcode_handlers
            handlers.pop("CANCEL_PRINT")
            if handler is not None:
                handlers["CANCEL_PRINT"] = handler
            m.print_file(HEAT, line, "MARK")
            m.abort(5.)
            m.at(20., lambda: check(
                "MARK" not in m.ran and m.is_over("standby", "cancelled"),
                "CANCEL_PRINT %s, %s: %s" % (handler, line, m.state())))
            m.write_file("b.gcode", "MARK")
            again = m.send("SDCARD_PRINT_FILE FILENAME=b.gcode", 30.)
            m.run(40.)
            check(again['error'] is None and m.ran.count("MARK") == 1
                  and m.stats.state == "complete",
                  "CANCEL_PRINT %s, %s, the next file: %s, %s"
                  % (handler, line, again, m.state()))

# A chamber that was critical without a print, while g-code was busy: what
# is started before its g-code has its turn is stopped if the chamber still
# is critical, and left alone if it has cooled down
def test_chamber_that_has_cooled():
    for cool in (False, True):
        for what, m in machines():
            m.send("SLOW SECONDS=30")
            m.write_file("b.gcode", HEAT, "MARK", "SLOW")
            m.send("SDCARD_PRINT_FILE FILENAME=b.gcode", 5.)
            m.heat_chamber(10.)
            if cool:
                m.heat_chamber(20., 40.)
            m.run(60.)
            if cool:
                check(m.ran == ["SLOW", "MARK", "SLOW"]
                      and m.stats.state == "complete"
                      and m.nozzle.target_temp,
                      "%s: a chamber that has cooled: %s" % (what, m.state()))
            else:
                check(m.ran == ["SLOW", "CANCEL_PRINT"]
                      and m.is_over("cancelled"),
                      "%s: a chamber that is hot: %s" % (what, m.state()))

# PID_CALIBRATE switches its heater by itself: one that was turned off
# stays off, and the command ends (it went on to its end, and heated)
def test_pid_calibrate():
    for what, m in machines():
        cal = m.send("PID_CALIBRATE HEATER=bed TARGET=60")
        # (on its way up)
        m.heat_chamber(8.5)
        targets = []
        def look(eventtime):
            targets.append(m.bed.target_temp)
            return eventtime + .1
        m.reactor.register_timer(look, 9.1)
        m.run(60.)
        check(cal['end'] and cal['end'] < 11.
              and "interrupted" in cal['error'] and not any(targets),
              "%s: PID_CALIBRATE in a critical chamber: %s, targets %s"
              % (what, cal, sorted(set(targets))))
    # (... and it still calibrates)
    m = Machine()
    m.objects['configfile'] = config = type('', (), {})()
    stored = config.stored = {}
    config.set = lambda section, option, value: stored.update({option: value})
    cal = m.send("PID_CALIBRATE HEATER=bed TARGET=60")
    m.run(LIMIT)
    check(cal['end'] and cal['error'] is None and float(stored['pid_Kp']) > 0.,
          "PID_CALIBRATE: %s, %s" % (cal, stored))

# Every loop of klippy/extras that waits (with a pause in it).  g-code runs
# nothing else meanwhile, and what stops a print needs that: a loop asks
# whether it is to stop (a function of ASK), or it has a reason here why it
# need not.
ASK = ('check_abort', 'is_aborting', 'get_stop_reason')
BOUNDED = "seconds, or a few tries, end it"
TIMER = "it is in a timer or a callback, which does not hold g-code"
MOVES = "it ends with the moves that are queued"
WAITS = {
    'ads1x1x.py': {'sample': BOUNDED},
    'aht10.py': {'_make_measurement': BOUNDED},
    'bme280.py': {'_init_bmxx80': TIMER, '_sample_bme680': TIMER},
    'homing.py': {'multi_complete': TIMER},
    'hx71x.py': {'wait_for_channel_switch': BOUNDED},
    'hx71x_filament_sensor.py': {'_collect_avg': BOUNDED},
    'indx_head.py': {
        '_probe_application': BOUNDED, '_start_application': BOUNDED,
        '_start_head': BOUNDED, '_wait_config_ack': BOUNDED,
        '_query_stats': BOUNDED, 'query_nozzle': BOUNDED,
        'cmd_INDX_HEAD_CLEAR_FAULTS': BOUNDED},
    'indx_pressure_advance.py': {'_measure_step_response': BOUNDED},
    'indx_selftest.py': {'_full_power': BOUNDED},
    'indx_setup.py': {'_find_filter_fan': BOUNDED},
    'load_cell.py': {'_collect_until': BOUNDED},
    'motion_queuing.py': {'_await_flush_time': MOVES,
                          'drip_update_time': MOVES},
    'probe_eddy_current.py': {'_await_sensor_messages': BOUNDED},
    'puppybus.py': {'read_fingerprint': BOUNDED},
    'resonance_tester.py': {
        'run_test': "an error half way would leave its velocity limits"
                    " behind, and [input_shaper] off"},
    'shaper_calibrate.py': {
        'background_process_exec': "it ends with its process, which an error"
                                   " would leave behind"},
    'sht3x.py': {'_sample_sht3x': BOUNDED},
    'soft_cancel.py': {'_finish_abort': "the cleanup of a stop: " + TIMER},
    'stock_extension.py': {
        '_read_status': BOUNDED, '_write_config': BOUNDED,
        '_start_application': BOUNDED, '_answer_digest': BOUNDED},
    'stock_tool_offset_sensor.py': {
        'wait_ready': BOUNDED, 'start': BOUNDED, 'wait_capture': BOUNDED,
        'cmd_STOCK_TOOL_OFFSET_SENSOR_TEST': BOUNDED},
    'temperature_probe.py': {'collect_sample': MOVES},
    'tmc.py': {'_query_register': BOUNDED},
    'tool_offset_sensor.py': {'_wait': BOUNDED},
    'virtual_sdcard.py': {
        'do_pause': "it ends with the line of the file that runs"}}

PAUSES = ('pause', '_pause', 'sleep', 'wait', '_wait')

def calls(node, names):
    return [call for call in ast.walk(node) if isinstance(call, ast.Call)
            and getattr(call.func, 'attr', getattr(call.func, 'id', None))
            in names]

# The functions with a loop that waits: all of them, and those of a loop
# that does not ask
def find_waits(source):
    found, silent = set(), set()
    def visit(node, name):
        if isinstance(node, ast.FunctionDef):
            name = node.name
        if isinstance(node, (ast.While, ast.For)) and calls(node, PAUSES):
            found.add(name)
            if not calls(node, ASK):
                silent.add(name)
        for child in ast.iter_child_nodes(node):
            visit(child, name)
    visit(ast.parse(source), None)
    return found, silent

def read_extras():
    for name in sorted(os.listdir(EXTRAS_DIR)):
        if name.endswith('.py'):
            with open(os.path.join(EXTRAS_DIR, name), encoding="utf-8") as f:
                yield name, f.read()

def test_every_wait_asks():
    asking = 0
    for name, source in read_extras():
        found, silent = find_waits(source)
        known = set(WAITS.get(name, {}))
        check(not silent - known,
              "%s: %s waits in a loop and does not ask whether it is to stop"
              " (soft_cancel.check_abort()).  If it need not: WAITS here has"
              " the reasons" % (name, ", ".join(sorted(silent - known))))
        check(not known - silent, "%s: %s asks, or does not wait any more"
              % (name, ", ".join(sorted(known - silent))))
        asking += len(found - silent)
    check(asking > 10, "only %d loops ask" % (asking,))

# ... and so does each point that is probed
def test_every_probe_asks():
    found = []
    for name, source in read_extras():
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.FunctionDef):
                continue
            if not [call for call in calls(node, ('send_event',))
                    if getattr(call.args[0], 'value', None)
                    == "probe:update_results"]:
                continue
            found.append(name)
            check(calls(node, ASK), "%s: %s does not ask whether it is to"
                  " stop" % (name, node.name))
    check(sorted(found) == ["probe.py", "probe_eddy_current.py"],
          "what probes: %s" % (found,))

# The question has one place: nothing else looks at what it is made of
def test_one_question():
    for name, source in read_extras():
        if name == "soft_cancel.py":
            continue
        for node in ast.walk(ast.parse(source)):
            # (also by getattr())
            check(getattr(node, 'attr', getattr(node, 'value', None))
                  not in ('aborting', 'cleaning', 'soft_cancel'),
                  "%s:%d looks at [soft_cancel] itself"
                  % (name, getattr(node, 'lineno', 0)))
        check(not calls(ast.parse(source), ('is_stopping_print',)),
              "%s asks [chamber_protection] itself" % (name,))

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
