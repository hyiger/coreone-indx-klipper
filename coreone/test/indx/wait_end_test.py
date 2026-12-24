#!/usr/bin/env python3
# What ends a wait that has g-code to itself when what it waits for can
# not happen any more (#384): a chamber that is too hot turns the heaters
# off at once, and cancels the print when g-code is free.  A lost nozzle
# turns its heater off at once, and pauses the print when g-code is free.
#
# This runs klippy's own reactor (in a time of its own), g-code, heaters,
# SD card, [pause_resume], [soft_cancel] and [chamber_protection].  The
# last test lists every loop of klippy/extras that waits, with what ends
# it: a new one is not in the list.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, logging, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
EXTRAS_DIR = os.path.join(REPO_DIR, "klippy", "extras")
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
class FakeLib:
    get_monotonic = staticmethod(lambda: 0.)
sys.modules['chelper'] = chelper = type(sys)('chelper')
chelper.get_ffi = lambda: (None, FakeLib)

import gcode as klippy_gcode, reactor
from extras import (chamber_protection, gcode_macro, heaters, indx_head,
                    indx_toolchanger, pause_resume, pid_calibrate,
                    print_stats, soft_cancel, virtual_sdcard)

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
            self.now += max(1e-6, self._check_timers(self.now, False))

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

class FakeToolhead:
    def get_last_move_time(self):
        return 0.
    def register_lookahead_callback(self, callback):
        pass

class FakeGcodeMove:
    class position:
        e = 0.
    def get_status(self, eventtime=None):
        return {'position': self.position, 'extrude_factor': 1.}

class FakeWebhooks:
    def register_endpoint(self, path, callback):
        pass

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
            'gcode': self.gcode, 'toolhead': FakeToolhead(),
            'gcode_move': FakeGcodeMove(), 'webhooks': FakeWebhooks(),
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
        for name in ("CANCEL_PRINT", "PAUSE"):
            self.count(name)
        printer.send_event("klippy:ready")
        self.reactor.register_timer(self.step, self.reactor.NOW)
    def count(self, name):
        func = self.gcode.register_command(name, None)
        def run(params):
            self.ran.append(name)
            func(params)
        self.gcode.ready_gcode_handlers[name] = run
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
    # A file that is printed from the start on
    def print_file(self, *lines):
        with open(os.path.join(self.dir.name, "a.gcode"), "w") as f:
            f.write("\n".join(lines) + "\n")
        self.send("SDCARD_PRINT_FILE FILENAME=a.gcode")
    def run(self, until):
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
            with open(os.path.join(m.dir.name, "b.gcode"), "w") as f:
                f.write("MARK\n")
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

# What waits on: for something to cool down, for a sensor that nothing
# regulates, and for a heater that is on
def test_waits_that_go_on():
    room = "TEMPERATURE_WAIT SENSOR=\"temperature_sensor room\""
    # To cool down, in a print that is to be cancelled: it is, after it
    for what, m in machines():
        m.set_temp(m.nozzle, 60.)
        m.print_file("TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=50", "MARK")
        m.heat_chamber(10.)
        m.at(50., lambda: check(m.stats.state == "printing" and not m.ran,
                                "%s: cooling: %s" % (what, m.state())))
        m.run(LIMIT)
        check(m.ran == ["CANCEL_PRINT"] and m.stats.state == "cancelled",
              "%s: a nozzle that has cooled: %s" % (what, m.state()))
    for what, m in machines():
        m.room.temp = 40.
        m.print_file(room + " MAXIMUM=30", "G4 P1", "MARK")
        m.heat_chamber(10.)
        m.at(50., lambda: check(m.stats.state == "printing" and not m.ran,
                                "%s: a sensor: %s" % (what, m.state())))
        m.at(60., lambda: setattr(m.room, 'temp', 29.))
        m.run(70.)
        check(m.ran == ["CANCEL_PRINT"] and m.stats.state == "cancelled",
              "%s: a sensor that has cooled: %s" % (what, m.state()))
    # A sensor, with a chamber that is critical and no print to stop, and
    # with a print and a chamber that is not
    for hot, script in ((True, room + " MINIMUM=30"),
                        (True, room + " MAXIMUM=20"),
                        (False, room + " MINIMUM=30")):
        for what, m in machines():
            wait = m.send(script)
            if hot:
                m.heat_chamber(10.)
            m.run(600.)
            check(wait['end'] is None, "%s: %s: %s" % (what, script, wait))
    # One that waits to get warm in a print that is to be cancelled does
    # not: nothing heats any more, and the cancel needs g-code
    for what, m in machines():
        m.print_file(HEAT, room + " MINIMUM=30", "MARK")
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
            name = "changer"
            def get_held_tool(self):
                return self.held
            def _check_stream(self):
                return False
            def _is_printing(self, host):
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

# Every loop of klippy/extras that waits (a "while" with a pause in it):
# what ends it if its heater is turned off, its nozzle is lost, or the
# command is to be aborted.  g-code runs nothing else meanwhile, and what
# turned the heater off may wait for that.
BOUNDED = "a time or a number of tries that is fixed ends it"
TARGET = "a target of zero ends it, and SOFT_ABORT"
CHIP = "the sensor is done (in a timer: it does not hold g-code)"
WAITS = {
    'ads1x1x.py': {'sample': BOUNDED},
    'aht10.py': {'_make_measurement': BOUNDED},
    'bme280.py': {'_init_bmxx80': CHIP, '_sample_bme680': CHIP},
    'chamber_cooling.py': {
        'cmd_M191': "a critical chamber, wait_timeout, and SOFT_ABORT"},
    'heaters.py': {'_wait_for_temperature': TARGET,
                   'cmd_TEMPERATURE_WAIT': "TemperatureWaitCheck"},
    'hx71x.py': {'wait_for_channel_switch': BOUNDED},
    'hx71x_filament_sensor.py': {'_collect_avg': BOUNDED},
    'indx_auto_retract.py': {
        '_wait_temp': "TEMP_TIMEOUT, a target of zero, and SOFT_ABORT"},
    'indx_gcode.py': {'cmd_M190': TARGET},
    'indx_head.py': {
        '_start_head': BOUNDED, '_wait_config_ack': BOUNDED,
        '_query_stats': BOUNDED, 'query_nozzle': BOUNDED,
        'cmd_INDX_HEAD_CLEAR_FAULTS': BOUNDED},
    'indx_heater_selftest.py': {
        '_run': "each test by itself (heater_selftest_test.py), and"
                " SOFT_ABORT"},
    'indx_nozzle_cleaner.py': {
        '_wait_temp': "heating: a target of zero; cooling goes on without"
                      " one; SOFT_ABORT"},
    'indx_pressure_advance.py': {'_measure_step_response': BOUNDED},
    'indx_selftest.py': {'_run_fan': BOUNDED},
    'indx_setup.py': {'_find_filter_fan': BOUNDED},
    'indx_tool_offset.py': {
        '_wait_temp': "heating: a target of zero; cooling:"
                      " COOLDOWN_TIMEOUT; SOFT_ABORT"},
    'indx_toolchanger.py': {'_wait_nozzle': TARGET},
    'load_cell.py': {'_collect_until': BOUNDED},
    'load_cell_probe.py': {'_rest': BOUNDED},
    'motion_queuing.py': {'_await_flush_time': "the motion that is queued",
                          'drip_update_time': "the end of the move"},
    'palette2.py': {
        '_wait_for_heartbeat': "the first answer of the device (as upstream:"
                               " without one it has no end)"},
    'probe_eddy_current.py': {'_await_sensor_messages': BOUNDED},
    'shaper_calibrate.py': {'background_process_exec': "its process ends"},
    'sht3x.py': {'_sample_sht3x': BOUNDED},
    'soft_cancel.py': {'_wait_for_temperature': TARGET,
                       '_cmd_TEMPERATURE_WAIT': "TemperatureWaitCheck,"
                                                " and SOFT_ABORT",
                       '_cmd_SOAK_WAIT': "its time, and SOFT_ABORT"},
    'stock_extension.py': {'_answer_digest': BOUNDED},
    'stock_tool_offset_sensor.py': {
        'wait_ready': BOUNDED, 'start': BOUNDED, 'wait_capture': BOUNDED,
        'cmd_STOCK_TOOL_OFFSET_SENSOR_TEST': BOUNDED},
    'temperature_probe.py': {'collect_sample': "the moves that are queued"},
    'tmc.py': {'_query_register': BOUNDED},
    'tool_offset_sensor.py': {'_wait': BOUNDED},
    'virtual_sdcard.py': {
        'do_pause': "the line of the file that runs",
        'work_handler': "(a print: it does not hold g-code)"}}

PAUSES = ('pause', '_pause', 'sleep', 'wait', '_wait')

def find_waits(source):
    found = set()
    def visit(node, name):
        if isinstance(node, ast.FunctionDef):
            name = node.name
        if isinstance(node, ast.While):
            for call in ast.walk(node):
                if (isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in PAUSES):
                    found.add(name)
        for child in ast.iter_child_nodes(node):
            visit(child, name)
    visit(ast.parse(source), None)
    return found

def test_every_wait_is_known():
    for name in sorted(os.listdir(EXTRAS_DIR)):
        if not name.endswith('.py'):
            continue
        with open(os.path.join(EXTRAS_DIR, name), encoding="utf-8") as f:
            found = find_waits(f.read())
        known = set(WAITS.get(name, {}))
        check(not found - known,
              "%s: %s waits in a loop: what ends it when its heater is"
              " turned off (a critical chamber, a lost nozzle), and at"
              " SOFT_ABORT?  See WAITS here"
              % (name, ", ".join(sorted(found - known))))
        check(not known - found, "%s: %s does not wait any more"
              % (name, ", ".join(sorted(known - found))))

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
