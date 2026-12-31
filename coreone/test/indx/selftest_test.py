#!/usr/bin/env python3
# The self-test of the printer (klippy/extras/indx_selftest.py): each of
# its checks against a printer that is made up here, sound and with one
# thing wrong at a time
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, threading

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_head, indx_selftest as st
from extras import stock_tool_offset_sensor
import print_job_test as job

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class FakeReactor:
    NEVER = 9e99
    def __init__(self):
        self.now = 0.
        self.steps = []
        self.callbacks = []
    def monotonic(self):
        return self.now
    def register_timer(self, callback, waketime=NEVER):
        return callback
    def register_callback(self, callback, waketime=0.):
        self.callbacks.append(callback)
    def pause(self, waketime):
        # (in pieces: samples come some at a time)
        left = max(waketime - self.now, 0.05)
        while left > 1e-9:
            dt = min(left, 0.25)
            left -= dt
            self.now += dt
            for step in self.steps:
                step(dt)
        return self.now

# A fan with a tachometer: it comes up to its speed in two seconds
class FakeFan:
    def __init__(self, top_rpm, tachometers=1):
        self.speed = 0.
        self.top_rpm, self.rpm = top_rpm, [0.] * tachometers
        self.stuck = [False] * tachometers
        self.requests = []
        self.fan = self
    def set_speed_from_command(self, value):
        self.speed = value
        # (the same again is nothing new)
        if self.requests[-1:] != [value]:
            self.requests.append(value)
    def step(self, dt):
        for i in range(len(self.rpm)):
            if self.rpm[i] is None:
                # (no tachometer)
                continue
            goal = 0. if self.stuck[i] else self.speed * self.top_rpm
            change = self.top_rpm * dt / 2.
            self.rpm[i] += max(-change, min(change, goal - self.rpm[i]))
    def get_status(self, eventtime):
        return {'speed': self.speed, 'rpm': self.rpm[0]}

class FakeMcu:
    def __init__(self):
        self.fileoutput = False
    def is_fileoutput(self):
        return self.fileoutput

class FakeHead:
    def __init__(self, machine):
        self.machine = machine
        self.mcu = FakeMcu()
        self.state = "ready"
        self.latched_faults = []
        self.voltage = 23.
        self.timeouts, self.reports = 1, 190000
        self.bad_frames = self.exceptions = 0
        self.selftest_mode = False
        self.modes = []
        self.heatbreak_stalled = False
        class Heater:
            max_temp = 300.
        self.heater = Heater()
        self.temps = {'nozzle_temp': 24., 'board_temp': 27.}
    @property
    def status(self):
        fan = self.machine.fans['fan']
        hb = 0 if (self.heatbreak_stalled or not self.selftest_mode) else 7000
        return {'print_fan_rpm': fan.rpm[0], 'heatbreak_fan_rpm': hb,
                'heatbreak_fan_speed': 1. if self.selftest_mode else 0.,
                'heatbreak_fan_ok': not self.heatbreak_stalled,
                'voltage': self.voltage}
    def set_selftest_mode(self, enable):
        self.selftest_mode = enable
        self.modes.append(enable)
    def get_status(self, eventtime):
        res = {'state': self.state, 'latched_faults': self.latched_faults,
               'voltage': self.voltage, 'bus_timeouts': self.timeouts,
               'bus_bad_frames': self.bad_frames,
               'bus_exceptions': self.exceptions,
               'status_reports': self.reports}
        res.update(self.temps)
        return res

class FakeObject:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return dict(self.status)

# The extension board.  What it says when it is asked (read_status,
# read_nodes) is one thing; what its section tells as its status is
# another: "ready" from the start of klippy on, and what the board said
# last - fresh while the board answers ([indx_filament_sensors] asks it
# twice a second), and as old as its last answer once it has stopped.
class FakeExtension:
    hold = False
    def __init__(self, machine):
        self.machine = machine
        self.head_power, self.fan_power_fault = True, False
        self.temperature = 24.
        self.nodes = [(3, "tool_offset_sensor", "ready")]
        self.answers = True
        # (how many of its next answers are lost on the way)
        self.lose = 0
        self.status_error = None
        self.reads = 0
        self.last = self._now()
    def _now(self):
        fans = self.machine.fans
        return {'fan_rpm': (fans['fan_generic chamber_fans'].rpm
                            + fans['fan_generic filtration_fan'].rpm),
                'fan_power_fault': self.fan_power_fault,
                'temperature': self.temperature}
    def go_silent(self):
        self.last = self._now()
        self.answers = False
    def _ask(self):
        self.reads += 1
        answers = self.answers and not self.lose
        self.lose = max(0, self.lose - 1)
        self.status_error = (None if answers
                             else "no answer from the extension board")
        return answers
    def read_status(self):
        if not self._ask():
            return None
        self.last = self._now()
        return self.last
    def read_nodes(self):
        return list(self.nodes) if self._ask() else None
    def read_tool_offset_sensor(self):
        if not self._ask():
            return None
        return {'channels': [False, False], 'fault': False, 'errors': 0}
    def get_status(self, eventtime):
        if self.answers:
            self.last = self._now()
        return dict(self.last, state="ready", head_power=self.head_power)

# The thermistor of the chamber hangs on that board
# ([temperature_sensor chamber] with sensor_type: stock_extension): it has
# the temperature that the board told last
class FakeChamber:
    def __init__(self, extension):
        class Sensor:
            pass
        self.sensor = Sensor()
        self.sensor.extension = extension
    def get_status(self, eventtime):
        return {'temperature': self.sensor.extension.get_status(eventtime)[
            'temperature']}

class FakeBed(FakeObject):
    class Heater:
        max_temp = 120.
    heater = Heater()

# A load cell: it hands its samples to who listens, as time goes by.  What
# it tells of its force is an average, as of the real one.
class FakeLoadCell(FakeObject):
    def __init__(self, machine):
        FakeObject.__init__(self, is_calibrated=True, errors=0, overflows=0,
                            sample_rate=366., measured_sample_rate=366.2,
                            force_g=-1100.)
        self.noise, self.rate, self.count = 20., 366., 0
        self.time, self.stop_at = 0., None
        self.spike_at = None
        self.losing = False
        self.clients = []
        self.owed = 0.
        self._load_cell = self
    def add_client(self, callback):
        self.clients.append(callback)
    def step(self, dt):
        rate = self.rate
        if self.stop_at is not None and self.time >= self.stop_at:
            rate = 0.
        self.owed += rate * dt
        rows = []
        while self.owed >= 1.:
            self.owed -= 1.
            self.count += 1
            self.time += 1. / rate
            force = -1100. + self.noise * (self.count % 2)
            if self.count == self.spike_at:
                force += 2000.
            rows.append((self.time, force, 0, 0))
        if self.losing:
            self.status['errors'] += 1
        if rows:
            self.clients = [c for c in self.clients if c({'data': rows})]

class FakePrinter:
    command_error = CommandError
    def __init__(self, reactor):
        self.reactor, self.objects, self.shutdown = reactor, {}, False
        self.handlers = {}
    def get_reactor(self):
        return self.reactor
    def lookup_object(self, name, default=CommandError):
        if name in self.objects:
            return self.objects[name]
        if default is CommandError:
            raise CommandError("no %s" % (name,))
        return default
    def load_object(self, config, name):
        return self.objects[name]
    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)
    def is_shutdown(self):
        return self.shutdown

class FakeConfig:
    def __init__(self, printer, name="indx_selftest", **values):
        self.printer, self.name, self.values = printer, name, values
    def get_printer(self):
        return self.printer
    def get_name(self):
        return self.name
    def get(self, name, default=None):
        return self.values.get(name, default)
    def getint(self, name, default=None, **limits):
        return int(self.values.get(name, default))
    def getfloat(self, name, default=None, **limits):
        return float(self.values.get(name, default))

class FakeGcode:
    def __init__(self):
        self.commands = {}
    def register_command(self, name, func, desc=None):
        self.commands[name] = func

class FakeGcmd:
    error = CommandError
    def __init__(self, **params):
        self.params, self.lines = params, []
    def get(self, name, default=None):
        return self.params.get(name, default)
    def respond_info(self, msg):
        self.lines.append(msg)

# A printer as the first one: all fans, the advanced filtration, the tool
# offset sensor (the real section of it, over the board that is made up
# here).  before_ready: what is so while klippy starts.
class Machine:
    def __init__(self, before_ready=None, **config):
        self.reactor = FakeReactor()
        self.printer = printer = FakePrinter(self.reactor)
        self.fans = {'fan': FakeFan(5900.),
                     'fan_generic chamber_fans': FakeFan(8500., 2),
                     'fan_generic filtration_fan': FakeFan(3400.),
                     'fan_generic dock_fan': FakeFan(5800.)}
        self.reactor.steps = [fan.step for fan in self.fans.values()]
        self.load_cell = FakeLoadCell(self)
        self.reactor.steps.append(self.load_cell.step)
        self.head = FakeHead(self)
        self.extension = FakeExtension(self)
        self.print_stats = FakeObject(state="standby")
        self.sensors = FakeObject(
            state="ok", sensors=["has_filament", "no_filament"] * 4,
            filament_detected=[True, False] * 4)
        printer.objects.update(self.fans)
        printer.objects.update({
            'gcode': FakeGcode(), 'indx_head': self.head,
            'stock_extension': self.extension,
            'heater_bed': FakeBed(temperature=23.),
            'temperature_sensor chamber': FakeChamber(self.extension),
            'load_cell_probe': self.load_cell,
            'indx_filament_sensors': self.sensors,
            'print_stats': self.print_stats})
        self.sensor = stock_tool_offset_sensor.StockToolOffsetSensor(
            FakeConfig(printer, "stock_tool_offset_sensor"))
        printer.objects['stock_tool_offset_sensor'] = self.sensor
        self.obj = st.IndxSelftest(FakeConfig(printer, **config))
        # klippy is ready: the sensor's section asks the board for it, once
        if before_ready is not None:
            before_ready(self)
        for callback in printer.handlers.get("klippy:ready", []):
            callback()
        callbacks, self.reactor.callbacks = self.reactor.callbacks, []
        for callback in callbacks:
            callback(self.reactor.monotonic())
    def run(self, **params):
        gcmd = FakeGcmd(**params)
        self.printer.objects['gcode'].commands['INDX_SELFTEST'](gcmd)
        return self.obj.get_status(0.), gcmd.lines

def one(name, change=None, **config):
    m = Machine(**config)
    if change is not None:
        change(m)
    status, lines = m.run(CHECKS=name)
    return m, status['results'][name], status['messages'][name]

def test_sound():
    m = Machine()
    status, lines = m.run()
    check(status['results'] == {name: "passed" for name in st.CHECKS}
          and status['failed'] == [] and not status['running']
          and lines[-1] == "Self-test: no problems found"
          and len(lines) == len(st.CHECKS) + 1,
          "a sound printer: %s\n%s" % (status, lines))
    msgs = status['messages']
    check("23.0 V" in msgs['boards'] and "extension board" in msgs['boards']
          and "tool offset sensor" in msgs['boards'], msgs['boards'])
    check("nozzle 24C" in msgs['temperatures']
          and "bed 23C" in msgs['temperatures']
          and "chamber 24C" in msgs['temperatures'], msgs['temperatures'])
    check("366 samples" in msgs['load_cell'], msgs['load_cell'])
    check(msgs['filament_sensors'] == "filament in tool 0, 2, 4, 6",
          msgs['filament_sensors'])
    check("print fan 5900 rpm" in msgs['fans']
          and "chamber fans 8500/8500 rpm" in msgs['fans']
          and "filter fan 3400 rpm" in msgs['fans']
          and "dock fan 5800 rpm" in msgs['fans']
          and "heat break fan 7000 rpm" in msgs['fans'], msgs['fans'])
    # Every fan was run and is what it was before, and the head is out of
    # its test mode
    for name, fan in m.fans.items():
        check(fan.requests == [1., 0.] and fan.speed == 0.,
              "%s was set to %s" % (name, fan.requests))
    check(m.head.modes == [True, False], "the head: %s" % (m.head.modes,))
    # No text has what would end the g-code command that shows it
    for msg in list(msgs.values()) + lines:
        check(';' not in msg and '"' not in msg, "the text '%s'" % (msg,))

# What hangs on the extension board is judged by what the board says when
# the self-test asks it, and not by what its sections have kept: the state
# of the tool offset sensor from the start of klippy, or what a board said
# before it stopped answering (#565)
def test_asked_now():
    # The sensor was ready when klippy started, and the board no longer
    # lists it
    m = Machine()
    check(m.sensor.get_status(0.)['state'] == "ready"
          and m.extension.reads == 2, "the start: %s, %d reads"
          % (m.sensor.get_status(0.), m.extension.reads))
    m.extension.nodes = []
    m.reactor.now += 600.
    status, lines = m.run(CHECKS="boards")
    result, msg = status['results']['boards'], status['messages']['boards']
    check(result == "failed"
          and "the tool offset sensor is not ready (absent)" in msg,
          "the sensor is gone since klippy started: boards %s, %s"
          % (result, msg))
    # The one read at the start got no answer, and the board has had the
    # sensor ready all the time
    def no_answer(m):
        m.extension.answers = False
    m = Machine(before_ready=no_answer)
    check(m.sensor.get_status(0.)['state'] == "no_board", "the start: %s"
          % (m.sensor.get_status(0.),))
    m.extension.answers = True
    for again in range(2):
        status, lines = m.run(CHECKS="boards")
        result = status['results']['boards']
        msg = status['messages']['boards']
        check(result == "passed" and "the tool offset sensor" in msg,
              "no answer to the read at the start: boards %s, %s"
              % (result, msg))
    # A board that has stopped answering, with its fans at full speed when
    # it last told: nothing of it is judged by what it said then
    m = Machine()
    for name in ('fan_generic chamber_fans', 'fan_generic filtration_fan'):
        fan = m.fans[name]
        fan.speed, fan.rpm = 1., [fan.top_rpm] * len(fan.rpm)
    m.extension.go_silent()
    m.fans['fan_generic chamber_fans'].stuck[1] = True
    m.reactor.now += 600.
    status, lines = m.run()
    results, msgs = status['results'], status['messages']
    check(results['boards'] == "failed"
          and "the extension board can't be read" in msgs['boards']
          and "the tool offset sensor is not ready (no_board)"
          in msgs['boards'], "a board that has stopped answering: boards"
          " %s, %s" % (results['boards'], msgs['boards']))
    check(results['temperatures'] == "failed"
          and "the chamber has no reading" in msgs['temperatures'],
          "a board that has stopped answering: temperatures %s, %s"
          % (results['temperatures'], msgs['temperatures']))
    # (a fan that nobody has seen turn has not passed: one of the two
    # chamber fans is stuck here)
    check(results['fans'] == "failed"
          and "the speed of the chamber fans can't be read" in msgs['fans']
          and "the speed of the filter fan can't be read" in msgs['fans']
          and "8500" not in msgs['fans'] and "3400" not in msgs['fans'],
          "a board that has stopped answering: fans %s, %s"
          % (results['fans'], msgs['fans']))
    check(status['failed'] == ["boards", "temperatures", "fans"]
          and lines[-1] == "Self-test: 3 of 5 checks failed",
          "a board that has stopped answering: %s, %s"
          % (status['failed'], lines[-1]))
    # One answer of the board is lost, the first one about the chamber
    # fans, and the board answers again after it: the stuck fan is not let
    # through as one that could not be judged
    m = Machine()
    m.fans['fan_generic chamber_fans'].stuck[1] = True
    m.extension.lose = 1
    status, lines = m.run(CHECKS="fans")
    result, msg = status['results']['fans'], status['messages']['fans']
    check(result == "failed" and status['failed'] == ["fans"]
          and "the speed of the chamber fans can't be read" in msg
          and "filter fan" not in msg
          and lines[-1] == "Self-test: 1 of 1 checks failed",
          "one lost answer about the chamber fans, one of them stuck: fans"
          " %s, %s, '%s'" % (result, msg, lines[-1]))

def test_boards():
    for what, change, text in (
            ("a head that starts", lambda m: setattr(m.head, 'state',
                                                     "startup"), "not ready"),
            ("a fault", lambda m: setattr(m.head, 'latched_faults',
                                          ["heater overcurrent"]),
             "heater overcurrent"),
            ("19 V", lambda m: setattr(m.head, 'voltage', 19.), "19.0 V"),
            ("28 V", lambda m: setattr(m.head, 'voltage', 28.), "28.0 V"),
            ("a bus that loses", lambda m: setattr(m.head, 'timeouts', 900),
             "900 of 190000 requests to the INDX head failed (900 got no"
             " answer)"),
            ("a bus with noise", lambda m: setattr(m.head, 'bad_frames',
                                                   60000),
             "60001 of 190000 requests to the INDX head failed (1 got no"
             " answer, 60000 got a damaged answer)"),
            ("a head that refuses", lambda m: setattr(m.head, 'exceptions',
                                                      190), "190 were refused"),
            # (none of the three is much by itself)
            ("a bit of each", lambda m: m.head.__dict__.update(
                timeouts=70, bad_frames=70, exceptions=70),
             "210 of 190000 requests to the INDX head failed (70 got no"
             " answer, 70 got a damaged answer, 70 were refused)"),
            ("an extension board that has stopped answering",
             lambda m: m.extension.go_silent(),
             "the extension board can't be read (no answer from the"
             " extension board)"),
            ("a head without power", lambda m: setattr(
                m.extension, 'head_power', False), "isn't powering"),
            ("the power of the fans", lambda m: setattr(
                m.extension, 'fan_power_fault', True), "power of its fans"),
            ("no tool offset sensor", lambda m: setattr(
                m.extension, 'nodes', []),
             "tool offset sensor is not ready (absent)"),
            ("a sensor that the board has not taken into use",
             lambda m: setattr(m.extension, 'nodes', [
                 (3, "tool_offset_sensor", "verify")]),
             "tool offset sensor is not ready (verify)")):
        m, result, msg = one("boards", change)
        check(result == "failed" and text in msg and ';' not in msg,
              "%s: %s, %s" % (what, result, msg))
    # A printer that has neither of the two boards behind the head
    def bare(m):
        del m.printer.objects['stock_extension']
        del m.printer.objects['stock_tool_offset_sensor']
    m, result, msg = one("boards", bare)
    check(result == "passed" and msg == "the head at 23.0 V",
          "the head alone: %s, %s" % (result, msg))
    # Some failures are nothing: five at the start of klippy, and one in a
    # thousand after that
    for counts in (dict(timeouts=5, reports=10),
                   dict(timeouts=2, bad_frames=2, exceptions=1, reports=10),
                   dict(timeouts=60, bad_frames=60, exceptions=60)):
        m, result, msg = one("boards", lambda m: m.head.__dict__.update(
            counts))
        check(result == "passed", "%s: %s, %s" % (counts, result, msg))

# The micro-controller counts from its own start, and a RESTART of klippy
# leaves it running: its old failures are none of the requests since then
def test_bus_counts():
    head = object.__new__(indx_head.IndxHead)
    head.lock, head.stats_count = threading.Lock(), 0
    head.bus_stats = dict(indx_head.NO_BUS_STATS)
    head.bus_counts_start = None
    head.mcu = FakeMcu()
    head.mcu.seconds_to_clock = lambda time: time * 1000.
    keys = ('bus_timeouts', 'bus_bad_frames', 'bus_exceptions')
    for counts, want in (((900, 40, 3), (0, 0, 0)), ((900, 40, 3), (0, 0, 0)),
                         ((902, 41, 3), (2, 1, 0)),
                         ((905, 41, 9), (5, 1, 6))):
        head._handle_stats(dict(zip(('timeouts', 'bad_frames', 'exceptions'),
                                    counts), max_response=3.))
        found = tuple([head.bus_stats[key] for key in keys])
        check(found == want, "%s counted: %s, not %s" % (counts, found, want))

def test_temperatures():
    for what, change, text in (
            ("no bed reading", lambda m: m.printer.objects[
                'heater_bed'].status.update(temperature=None),
             "bed has no reading"),
            ("a bed at -40", lambda m: m.printer.objects[
                'heater_bed'].status.update(temperature=-40.),
             "bed reads -40C"),
            ("a bed at 300", lambda m: m.printer.objects[
                'heater_bed'].status.update(temperature=300.),
             "bed reads 300C"),
            ("a nozzle at 2", lambda m: m.head.temps.update(nozzle_temp=2.),
             "nozzle reads 2C"),
            ("a chamber at 95", lambda m: setattr(
                m.extension, 'temperature', 95.), "chamber reads 95C")):
        m, result, msg = one("temperatures", change)
        check(result == "failed" and text in msg, "%s: %s, %s"
              % (what, result, msg))
    # A bed and a nozzle that are still warm from a print are fine
    def warm(m):
        m.printer.objects['heater_bed'].status.update(temperature=58.)
        m.head.temps.update(nozzle_temp=140.)
    m, result, msg = one("temperatures", warm)
    check(result == "passed" and "bed 58C" in msg, "warm: %s, %s"
          % (result, msg))

def test_load_cell():
    for what, change, text in (
            ("a loud one", lambda m: setattr(m.load_cell, 'noise', 400.),
             "changes by 400 g"),
            # (a sensor that sends, and measures nothing)
            ("a dead one", lambda m: setattr(m.load_cell, 'noise', 0.),
             "sent the same reading for 3 seconds"),
            ("a slow one", lambda m: setattr(m.load_cell, 'rate', 250.),
             "250 samples a second"),
            # (in the average that the load cell tells, a spike is gone)
            ("one spike", lambda m: setattr(m.load_cell, 'spike_at', 500),
             "changes by 20"),
            # (what it told last is still there, and its rate too)
            ("a stream that has stopped", lambda m: setattr(
                m.load_cell, 'rate', 0.), "samples for only 0.0 of 3 seconds"),
            ("a stream that stops", lambda m: setattr(
                m.load_cell, 'stop_at', 1.), "samples for only 1.0 of 3"
             " seconds"),
            ("not calibrated", lambda m: m.load_cell.status.update(
                is_calibrated=False), "not calibrated"),
            ("lost samples", lambda m: setattr(m.load_cell, 'losing', True),
             "lost samples")):
        m, result, msg = one("load_cell", change)
        check(result == "failed" and text in msg, "%s: %s, %s"
              % (what, result, msg))
    # No floor for the noise is made up: a reading that moves at all is fine
    m, result, msg = one("load_cell", lambda m: setattr(m.load_cell, 'noise',
                                                        .01))
    check(result == "passed", "a very quiet one: %s, %s" % (result, msg))
    m, result, msg = one("load_cell")
    check(result == "passed" and 2.9 <= m.reactor.now <= 3.6
          and "366 samples a second, steady within 20 g" in msg,
          "listened for %.1fs: %s" % (m.reactor.now, msg))
    # ... and nobody listens any more once it is over
    m.reactor.pause(m.reactor.now + 1.)
    check(not m.load_cell.clients, "still listening")
    m, result, msg = one("load_cell", lambda m: m.printer.objects.pop(
        'load_cell_probe'))
    check(result == "skipped", "no load cell: %s, %s" % (result, msg))

def test_filament_sensors():
    m, result, msg = one("filament_sensors", lambda m: m.sensors.status.update(
        state="extension board not ready"))
    check(result == "failed" and "extension board not ready" in msg,
          "%s, %s" % (result, msg))
    m, result, msg = one("filament_sensors", lambda m: m.sensors.status.update(
        sensors=["has_filament", "disconnected"] + ["no_filament"] * 6))
    check(result == "failed" and "tool 1 disconnected" in msg,
          "%s, %s" % (result, msg))
    # A new printer: its sensors are calibrated by the calibration
    m, result, msg = one("filament_sensors", lambda m: m.sensors.status.update(
        sensors=["not_calibrated"] * 8, filament_detected=[False] * 8))
    check(result == "passed" and msg == "they respond, but aren't calibrated"
          " yet", "a new printer: %s, %s" % (result, msg))
    m, result, msg = one("filament_sensors", lambda m: m.sensors.status.update(
        sensors=["has_filament", "not_calibrated"] + ["no_filament"] * 6))
    check(result == "passed" and msg == "filament in tool 0, tool 1 not"
          " calibrated yet", "one of them: %s, %s" % (result, msg))
    m, result, msg = one("filament_sensors", lambda m: m.sensors.status.update(
        sensors=["no_filament"] * 8, filament_detected=[False] * 8))
    check(result == "passed" and msg == "no tool has filament",
          "%s, %s" % (result, msg))
    m, result, msg = one("filament_sensors", lambda m: m.printer.objects.pop(
        'indx_filament_sensors'))
    check(result == "skipped", "%s, %s" % (result, msg))

def test_fans():
    for name, text in (('fan', "the print fan only reached 0 rpm"),
                       ('fan_generic filtration_fan',
                        "the filter fan only reached 0 rpm"),
                       ('fan_generic dock_fan',
                        "the dock fan only reached 0 rpm")):
        m, result, msg = one("fans", lambda m: m.fans[name].stuck.__setitem__(
            0, True))
        check(result == "failed" and text in msg and "at least" in msg,
              "%s stuck: %s, %s" % (name, result, msg))
        check(m.fans[name].requests == [1., 0.], "left at %s"
              % (m.fans[name].requests,))
    # One of the two chamber fans
    m, result, msg = one("fans", lambda m: m.fans[
        'fan_generic chamber_fans'].stuck.__setitem__(1, True))
    check(result == "failed"
          and "the chamber fans only reached 8500/0 rpm" in msg,
          "one chamber fan: %s, %s" % (result, msg))
    # A fan that is too slow, and what the configuration asks of it
    m, result, msg = one("fans", lambda m: setattr(m.fans['fan'], 'top_rpm',
                                                   2000.))
    check(result == "failed" and "2000 rpm" in msg, "%s, %s" % (result, msg))
    m, result, msg = one("fans", lambda m: setattr(m.fans['fan'], 'top_rpm',
                                                   2000.),
                         print_fan_min_rpm=1500.)
    check(result == "passed", "%s, %s" % (result, msg))
    # The fan of the heat break
    m, result, msg = one("fans", lambda m: setattr(m.head,
                                                   'heatbreak_stalled', True))
    check(result == "failed" and "heat break fan isn't turning" in msg
          and m.head.modes == [True, False], "%s, %s" % (result, msg))
    # A fan that ran is what it was
    def running(m):
        m.fans['fan_generic chamber_fans'].speed = 0.4
    m, result, msg = one("fans", running)
    check(result == "passed" and m.fans['fan_generic chamber_fans'].requests
          == [1., 0.4], "a fan that ran: %s" % (
              m.fans['fan_generic chamber_fans'].requests,))
    # Fans that their sections run by themselves meanwhile, as
    # [chamber_filtration] runs the filter for ten minutes after a print,
    # and [chamber_cooling] the chamber's: set back once a second
    for name, speed in (('fan_generic filtration_fan', .4),
                        ('fan_generic chamber_fans', 0.)):
        def section(m):
            fan, times = m.fans[name], []
            fan.speed = speed
            def step(dt):
                if m.reactor.now >= len(times):
                    times.append(m.reactor.now)
                    fan.speed = speed
            m.reactor.steps.append(step)
        m, result, msg = one("fans", section)
        check(result == "passed" and m.fans[name].speed == speed
              and m.fans[name].requests == [1., speed],
              "%s, which a section runs: %s, %s, left at %s"
              % (name, result, msg, m.fans[name].speed))
        # ... and a fan that is broken is not made good by it
        def broken(m):
            section(m)
            m.fans[name].stuck[0] = True
        m, result, msg = one("fans", broken)
        check(result == "failed" and "only reached 0" in msg,
              "%s, stuck: %s, %s" % (name, result, msg))
    # A printer without the filtration, and a fan without a tachometer
    def fewer(m):
        del m.printer.objects['fan_generic filtration_fan']
        m.fans['fan_generic dock_fan'].rpm[0] = None
    m, result, msg = one("fans", fewer)
    check(result == "passed" and "filter" not in msg
          and "dock fan (its speed can't be read)" in msg
          and m.fans['fan_generic dock_fan'].requests == [],
          "fewer fans: %s, %s" % (result, msg))
    # Without a printer (klippy's batch mode) nothing is waited for
    m, result, msg = one("fans", lambda m: setattr(m.head.mcu, 'fileoutput',
                                                   True))
    check(result == "skipped" and m.reactor.now == 0., "%s, %s"
          % (result, msg))

def test_command():
    m = Machine()
    m.print_stats.status['state'] = "printing"
    for state in ("printing", "paused"):
        m.print_stats.status['state'] = state
        try:
            m.run()
            check(False, "ran while %s" % (state,))
        except CommandError as e:
            check("print" in str(e), str(e))
    check(all(fan.requests == [] for fan in m.fans.values()),
          "a fan ran in a print")
    m.print_stats.status['state'] = "complete"
    for names in ("", "fans,motors", ","):
        try:
            m.run(CHECKS=names)
            check(False, "CHECKS=%s" % (names,))
        except CommandError as e:
            check("CHECKS must be a list of" in str(e), str(e))
    # Some of the checks: the others keep what they had
    status, lines = m.run(CHECKS="Boards, fans")
    check(status['results']['boards'] == "passed"
          and status['results']['fans'] == "passed"
          and status['results']['load_cell'] == "untested"
          and len(lines) == 3, "two checks: %s" % (status['results'],))
    m.head.voltage = 12.
    m.sensors.status['state'] = "no answer"
    status, lines = m.run()
    check(status['failed'] == ["boards", "filament_sensors"]
          and lines[-1] == "Self-test: 2 of 5 checks failed"
          and status['results']['fans'] == "passed",
          "two failures: %s\n%s" % (status, lines))

# A print of a host, for which print_stats says "standby": the real tool
# changer knows of it, and of its pause (#302)
def test_host_print():
    m, host = Machine(), job.Machine()
    m.printer.objects['indx_toolchanger'] = changer = host.changer
    pause_resume = host.objects['pause_resume']
    def refused(what):
        check(m.print_stats.status['state'] == "standby", "print_stats")
        try:
            m.run(CHECKS="fans")
        except CommandError as e:
            check("print is running or paused" in str(e), "%s: %s"
                  % (what, e))
            check(all(fan.requests == [] for fan in m.fans.values())
                  and m.head.modes == [] and m.reactor.now == 0.
                  and not m.obj.running, "%s: a fan ran" % (what,))
            return str(e)
        check(False, "ran with %s" % (what,))
    # One that its host announced
    host.host_print('start')
    refused("a host's print")
    host.host_print('pause')
    check(changer.current_job() == (1, "host", "paused"), "the pause")
    check("CLEAR_PAUSE" not in refused("a host's pause"), "the pause")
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
    check("CLEAR_PAUSE" in refused("a pause with no print"), "no hint")
    pause_resume.is_paused = False
    # A print of a file, as the tool changer sees it
    for state in ("printing", "paused"):
        host.objects['print_stats'].state = state
        refused("a file that is %s" % (state,))
    host.objects['print_stats'].state = "complete"
    status, lines = m.run(CHECKS="fans")
    check(status['results']['fans'] == "passed", "after it: %s" % (lines,))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
