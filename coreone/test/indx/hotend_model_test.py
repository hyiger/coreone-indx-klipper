#!/usr/bin/env python3
# Tests of the INDX hotend model (klippy/extras/indx_hotend_model.py)
#
# The tests of the thermal model follow those of the Prusa firmware
# (tests/unit/feature/indx_hotend_temp_model/). The rest runs the model
# as klippy would, against a nozzle that is calculated here.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_hotend_model as hm
from extras import filaments as filaments_module

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))


######################################################################
# The thermal model on its own
######################################################################

class ModelInputs:
    def __init__(self, **kw):
        self.dt = hm.ACCUM_INTERVAL
        self.energy = 0
        self.nozzle_temp = self.board_temp = self.chamber_temp = 25.
        self.feedrate = self.fan = 0.
        self.heat_capacity = 6.1
        self.power = 0.
        self.update_nozzle_temp = True
        for name, value in kw.items():
            setattr(self, name, value)
    def step(self, model):
        updated = model.step(
            self.dt, self.energy, self.nozzle_temp, self.board_temp,
            self.feedrate, self.fan, self.chamber_temp, self.heat_capacity)
        self.energy = (self.energy + int(self.power * self.dt * 1e6)
                       ) & 0xffffffff
        if self.update_nozzle_temp:
            self.nozzle_temp = model.modelled_temp
        return updated

# Step the model until its temperature no longer changes
def converge(**kw):
    model = hm.HotendThermalModel()
    inputs = ModelInputs(**kw)
    prev = None
    for step in range(1000):
        check(inputs.step(model), "the model is updated on every step")
        temp = model.modelled_temp
        if step > 1 and abs(temp - prev) < 0.1:
            return temp
        prev = temp
    check(False, "the model converges (%r)" % (kw,))

def test_thermal_model():
    base = converge()
    check(abs(base - 25.) < 5., "a cold nozzle stays cold")
    slow = converge(power=10.)
    check(slow > base + 20., "heating raises the temperature")
    fast = converge(power=20.)
    check(fast > slow + 20., "more heating raises it more")
    burn = converge(power=60.)
    check(burn > 900., "full power without control gets very hot")
    burn_fan = converge(power=60., fan=1.)
    check(800. < burn_fan < burn, "the fan does not save it")
    slow_fan = converge(power=10., fan=128. / 255.)
    check(base < slow_fan < slow, "the fan cools")
    slow_filament = converge(power=10., feedrate=5.)
    check(base < slow_filament < slow, "filament cools")

def test_stuck_sensor():
    model = hm.HotendThermalModel()
    inputs = ModelInputs(power=20., update_nozzle_temp=False)
    for i in range(int(20. / inputs.dt)):
        inputs.step(model)
    check(model.modelled_temp > 200.,
          "the model heats up while the reading is stuck")

def test_convergence():
    for board_temp in (25., 50., 80.):
        for feedrate in (0., 10., 20., 30.):
            for fan in (0., 30. / 255., 128. / 255., 1.):
                for chamber_temp in (25., 47.):
                    for power in (0., 10., 20., 40.):
                        converge(board_temp=board_temp, feedrate=feedrate,
                                 fan=fan, chamber_temp=chamber_temp,
                                 power=power)

def test_nozzle_temp_effect():
    base = converge(power=20., board_temp=60.)
    stuck = converge(power=20., board_temp=60., update_nozzle_temp=False)
    diff = base - stuck
    check(abs(diff) > 2., "the reading has an effect on the model")
    check(abs(diff) < 40., "the reading has a small effect on the model")

def test_energy_wrap():
    a = converge(power=20.)
    b = converge(power=20., energy=0xffffffff - 12345678)
    check(abs(a - b) < 0.5, "the energy count may wrap")


######################################################################
# The compensation on its own
######################################################################

def settle(compensator, steps=100, **kw):
    args = dict(dt=0.1, chamber_temp=25., feedrate=0., temp=225.,
                temp_rate=0., fan=0., heat_capacity=6.1)
    args.update(kw)
    for i in range(steps):
        res = compensator.step(**args)
    return res

def test_compensation():
    comp = hm.HotendTempCompensator()
    check(settle(comp, temp=25.) == 0.,
          "no compensation at the temperature of the chamber")
    idle = settle(comp)
    # Heat break and filament, 15% of it
    want = 0.15 * 200. * (-11. * 1.7 / 160. - 0.12)
    check(abs(idle - want) < 1e-6, "compensation of an idle nozzle")
    check(-10. < idle < -5., "an idle nozzle reads too low")
    # (no more than the first step of the fan is seen in one step)
    fan = settle(comp, fan=1.)
    check(abs((fan - idle) - 0.15 * 200. * 17. * 1.7 / 200.) < 1e-6,
          "compensation of the fan")
    half_fan = settle(comp, fan=0.25)
    check(abs((half_fan - idle) - (fan - idle) * 0.5) < 1e-6,
          "the fan counts by the root of its power")
    # Extrusion: nothing up to a feedrate, then towards zero
    slow = settle(comp, feedrate=4.)
    check(slow == idle, "slow extrusion changes nothing")
    fast = settle(comp, feedrate=8.)
    no_filament_part = 0.15 * 200. * (-11. * 1.7 / 160.)
    check(idle < fast < no_filament_part,
          "fast extrusion reduces the compensation")
    for feedrate in (20., 45.):
        faster = settle(comp, feedrate=feedrate)
        check(abs(faster - no_filament_part) < 1e-9,
              "faster extrusion takes the share of the filament away")
    # The feedrate is smoothed
    comp.reset_state()
    settle(comp)
    first = settle(comp, steps=1, feedrate=20.)
    check(first == idle, "a short burst of extrusion changes nothing")
    # Another filament
    comp.reset_state()
    petg = settle(comp, feedrate=10., heat_capacity=4.3)
    comp.reset_state()
    pla = settle(comp, feedrate=10., heat_capacity=6.1)
    check(petg < pla, "a filament that takes less heat changes less")
    comp.reset_state()
    none = settle(comp, feedrate=45., heat_capacity=0.)
    check(none == idle, "no filament - no effect of the extruder")
    # Heating
    comp.reset_state()
    heating = settle(comp, temp_rate=30.)
    check(abs((heating - idle) - 0.15 * 0.5 * 1.17 * 1.7 * 30.) < 1e-6,
          "compensation while heating")
    check(settle(comp, temp_rate=-1e4) == -80.
          and settle(comp, temp_rate=1e4) == 80., "the compensation is limited")

def test_filament_table():
    cases = [("PLA", 6.1), ("pla", 6.1), ("PETG", 4.3), ("PETG-CF", 4.3),
             ("PA", 5.2), ("PA11CF", 5.2), ("PC", 4.9), ("PVA", 7.5),
             ("PC-CF", 4.9), ("PCTG", 5.8), ("PCTG-CF", 5.8), ("PPS", 5.8),
             ("PVB", 4.5), ("PP", 5.1), ("FLEX", 5.9), ("XYZ", 5.8),
             ("unknown", 5.8), (None, 5.8), ("", 5.8)]
    for name, want in cases:
        check(hm.lookup_heat_capacity(name) == want,
              "heat capacity of %r" % (name,))


######################################################################
# The model as it runs in klippy
######################################################################

class CommandError(Exception):
    pass

class FakeReactor:
    NEVER = 9999999999999999.
    def __init__(self):
        self.now = 100.
        self.callbacks = []
    def monotonic(self):
        return self.now
    def register_timer(self, callback, waketime):
        pass
    def register_callback(self, callback):
        self.callbacks.append(callback)
    def run_callbacks(self):
        callbacks, self.callbacks = self.callbacks, []
        for cb in callbacks:
            cb(self.now)

class FakeMcu:
    def is_fileoutput(self):
        return False

# A nozzle with the properties that the model expects of one
class FakeHead:
    def __init__(self, reactor):
        self.reactor = reactor
        self.mcu = FakeMcu()
        self.state = "ready"
        self.heater_inhibit = None
        self.status = {}
        self.compensation_log = []
        self.nozzle = True
        self.nozzle_query_fails = False
        self.queries = 0
        # Physics
        self.temp = self.chamber = self.board = 25.
        self.target = 0.
        self.energy = 4294000000   # (it wraps early on)
        self.fan = 0.
        self.heat_capacity = 6.1
        self.feedrate = 0.
        self.stuck_reading = None
        self.temps_valid = True
        self.target_comp = self.comp = 0.
        self.last_reading = 25.
    def set_heater_inhibit(self, reason):
        self.heater_inhibit = reason
    def set_temperature_compensation(self, degrees):
        self.target_comp = int(degrees * 100.) * .01
        self.compensation_log.append(self.target_comp)
    def query_nozzle(self, timeout=2.):
        self.queries += 1
        if self.nozzle_query_fails:
            raise CommandError("couldn't tell")
        self.status = dict(self.status,
                           nozzle_present=("absent", "present")[self.nozzle])
        return self.nozzle
    def advance(self, dt, read_time):
        # The fade of the head
        fade = math.exp(-dt / 6.)
        self.comp = self.comp * fade + (1. - fade) * self.target_comp
        reading = self.temp if self.stuck_reading is None else (
            self.stuck_reading)
        # Its regulation - on the compensated reading
        power = 0.
        if self.target and self.heater_inhibit is None:
            power = max(0., min(60., (self.target - (reading - self.comp))
                                * 20.))
        self.energy = (self.energy + int(power * dt * 1e6)) & 0xffffffff
        conductivity = (1. / 30. + math.sqrt(self.fan) / 145.
                        + self.heat_capacity * self.feedrate * 0.001)
        self.temp += (power * 0.94 - conductivity
                      * (self.temp - self.chamber)) / 1.68 * dt
        rate = (reading - self.last_reading) / dt
        self.last_reading = reading
        self.status = {
            'read_time': read_time, 'nozzle_temp': None,
            'nozzle_temp_raw': None, 'nozzle_temp_rate': None,
            'board_temp': self.board, 'energy': self.energy * 1e-6,
            'print_fan_speed': self.fan,
            'nozzle_present': ("absent", "present")[self.nozzle],
        }
        if self.temps_valid:
            self.status.update({
                'nozzle_temp': reading - self.comp, 'nozzle_temp_raw': reading,
                'nozzle_temp_rate': max(-100., min(100., rate))})

class FakeStepper:
    def __init__(self):
        self.steps = 123456
    def get_past_mcu_position(self, print_time):
        return self.steps
    def get_step_dist(self):
        return 0.0025

class FakeHeater:
    def __init__(self, head):
        self.head = head
    def set_temp(self, degrees):
        self.head.target = degrees

class FakeExtruderStepper:
    def __init__(self):
        self.stepper = FakeStepper()

class FakeExtruder:
    max_e_velocity = 50.
    def __init__(self, head):
        self.extruder_stepper = FakeExtruderStepper()
        self.heater = FakeHeater(head)
    def get_heater(self):
        return self.heater

class FakeChanger:
    def __init__(self):
        self.held = (True, 0)
        self.lost_notes = 0
        self.takes_over = True
    def get_held_tool(self):
        return self.held
    def note_lost_tool(self):
        self.lost_notes += 1
        if self.takes_over:
            self.held = (False, None)

class FakeSensor:
    def __init__(self):
        self.temperature = 0.
    def get_status(self, eventtime):
        return {'temperature': self.temperature}

class FakeGcode:
    def register_command(self, cmd, func, desc=None):
        pass

class FakePrinter:
    command_error = CommandError
    config_error = CommandError
    def __init__(self):
        self.reactor = FakeReactor()
        self.head = FakeHead(self.reactor)
        self.objects = {'gcode': FakeGcode(), 'indx_head': self.head,
                        'extruder': FakeExtruder(self.head)}
        self.shutdown_msg = None
    def get_reactor(self):
        return self.reactor
    def load_object(self, config, name):
        return self.objects[name]
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def register_event_handler(self, event, callback):
        pass
    def is_shutdown(self):
        return self.shutdown_msg is not None
    def invoke_shutdown(self, msg):
        if self.shutdown_msg is None:
            self.shutdown_msg = msg

class FakeConfig:
    def __init__(self, printer, options):
        self.printer = printer
        self.options = options
    def get_printer(self):
        return self.printer
    def get_name(self):
        return "indx_hotend_model"
    def get(self, name, default=None):
        return self.options.get(name, default)
    def getfloat(self, name, default=None, minval=None, maxval=None):
        return self.options.get(name, default)
    getboolean = get

def make_filaments(loaded, prev=None):
    # (the real thing, for the names it knows - without its setup)
    filaments = object.__new__(filaments_module.Filaments)
    filaments.overrides, filaments.old_names = {}, {}
    filaments.tools = len(loaded)
    filaments.loaded = [n or filaments_module.NONE for n in loaded]
    prev = prev or [None] * len(loaded)
    filaments.prev_material = [n or filaments_module.NONE for n in prev]
    filaments.spool = [None] * len(loaded)
    return filaments

class Bench:
    def __init__(self, changer=True, filaments=None, options={}):
        self.printer = printer = FakePrinter()
        self.head = printer.head
        self.reactor = printer.reactor
        self.extruder = printer.objects['extruder']
        self.stepper = self.extruder.extruder_stepper.stepper
        self.changer = None
        if changer:
            self.changer = printer.objects['indx_toolchanger'] = FakeChanger()
        if filaments is not None:
            printer.objects['filaments'] = filaments
        self.sensor = None
        if 'chamber_sensor' in options:
            self.sensor = FakeSensor()
            printer.objects[options['chamber_sensor']] = self.sensor
        self.model = hm.load_config(FakeConfig(printer, options))
        self.model._handle_connect()
        self.read_time = 50.
        self.e_remainder = 0.
        self.max_model_diff = 0.
    # Run for a while, with the extruder at a speed (mm/s)
    def run(self, duration, e_speed=0., dt=0.1):
        head = self.head
        for i in range(int(round(duration / dt))):
            self.reactor.now += dt
            self.read_time += dt
            steps = e_speed * dt / self.stepper.get_step_dist()
            steps += self.e_remainder
            self.stepper.steps += int(steps)
            self.e_remainder = steps - int(steps)
            head.advance(dt, self.read_time)
            self.model._step_event(self.reactor.now)
            self.reactor.run_callbacks()
            status = self.model.get_status(self.reactor.now)
            if status['modelled_temp'] is not None:
                self.max_model_diff = max(
                    self.max_model_diff, abs(status['modelled_temp']
                                             - status['reference_temp']))
    def status(self):
        return self.model.get_status(self.reactor.now)
    def heat(self, target=215.):
        self.head.target = target
        self.run(30.)
        check(abs(self.head.status['nozzle_temp'] - target) < 3.,
              "the nozzle heats to its target")

def test_run_print():
    bench = Bench(filaments=make_filaments(["PLA", "PETG"]))
    head, model = bench.head, bench.model
    bench.run(2.)
    check(bench.status()['active'] and bench.status()['tool'] == 0,
          "the model runs for the nozzle in the head")
    check(abs(bench.status()['compensation']) < 0.05
          and bench.status()['filament'] == "PLA"
          and bench.status()['heat_capacity'] == 6.1
          and bench.status()['chamber_temp'] == 25.,
          "state of a cold nozzle")
    bench.heat()
    comp = bench.status()['compensation']
    raw = head.status['nozzle_temp_raw']
    want = 0.15 * (raw - 25.) * (-11. * 1.7 / 160. - 0.12)
    check(abs(comp - want) < 0.05, "the compensation of an idle nozzle")
    check(abs(head.target_comp - comp) < 0.011,
          "the compensation is sent to the head")
    check(head.status['nozzle_temp'] > raw + 5.,
          "the head corrects its reading")
    # Print: extrude, retract, travel, unretract
    head.feedrate = 4.
    bench.run(10., e_speed=4.)
    check(abs(bench.status()['feedrate'] - 4.) < 0.01,
          "the feedrate of the extruder is followed")
    check(abs(bench.status()['compensation'] - comp) < 0.3,
          "slow extrusion does not change the compensation")
    head.feedrate = 0.
    bench.run(0.1, e_speed=-20.)
    check(bench.status()['feedrate'] == 0.,
          "a retraction is not an extrusion")
    bench.run(1.)
    bench.run(0.1, e_speed=20.)
    check(bench.status()['feedrate'] == 0.,
          "the way back from a retraction is not an extrusion")
    bench.run(0.1, e_speed=20.)
    check(abs(bench.status()['feedrate'] - 20.) < 0.01,
          "extrusion counts again after the retraction was made up")
    # A long retraction (an unload) counts for no more than the way to
    # the gears
    bench.run(2., e_speed=-30.)
    bench.run(0.5, e_speed=40.)
    check(bench.status()['feedrate'] == 0., "reload after an unload")
    bench.run(0.3, e_speed=40.)
    check(abs(bench.status()['feedrate'] - 40.) < 0.01,
          "extrusion after 27mm of reload")
    # Fast printing with the fan
    head.feedrate, head.fan = 25., 1.
    bench.run(20., e_speed=25.)
    fast_comp = bench.status()['compensation']
    check(fast_comp > comp + 5., "fast extrusion and fan: less compensation")
    check(abs(head.status['nozzle_temp'] - 215.) < 3.,
          "the nozzle keeps its temperature")
    # An impossible feedrate (a jump of the clock) is limited
    bench.run(0.1, e_speed=500.)
    check(bench.status()['feedrate'] == 50., "limit of the feedrate")
    head.feedrate, head.fan = 0., 0.
    head.target = 0.
    bench.run(60.)
    check(bench.printer.shutdown_msg is None
          and bench.status()['runaway_pending'] is False,
          "no thermal runaway in a normal print")
    check(bench.max_model_diff < 25.,
          "the model follows the nozzle (%.1f)" % (bench.max_model_diff,))
    check(head.heater_inhibit is None, "the heater was never stopped")

def test_tools_and_filaments():
    filaments = make_filaments(["PLA", None, None, "PEI-1010"],
                               [None, "PETG-CF", None, None])
    bench = Bench(filaments=filaments)
    bench.heat()
    comp = bench.status()['compensation']
    check(comp < -5., "compensation with a tool")
    # Park the tool
    count = len(bench.head.compensation_log)
    bench.changer.held = (False, None)
    bench.run(0.1)
    check(not bench.status()['active'] and bench.head.target_comp == 0.
          and bench.status()['compensation'] == 0.,
          "no compensation without a nozzle")
    bench.run(3.)
    check(bench.status()['modelled_temp'] is None,
          "no model without a nozzle")
    for tool, name, heat_capacity in [(1, "PETG", 4.3), (2, None, 5.8),
                                      (3, "PEI-1010", 5.8)]:
        bench.changer.held = (True, tool)
        bench.run(1.)
        status = bench.status()
        check(status['active'] and status['tool'] == tool
              and status['filament'] == name
              and status['heat_capacity'] == heat_capacity,
              "filament of tool %d" % (tool,))
        bench.run(2., e_speed=0.)
    # A nozzle that is not known
    bench.changer.held = (True, None)
    bench.run(1.)
    check(bench.status()['active'] and bench.status()['filament'] is None
          and bench.status()['heat_capacity'] == 5.8,
          "a nozzle that is not known")
    # The filament of a tool changes: the models start over
    bench.changer.held = (True, 0)
    bench.run(5., e_speed=10.)
    check(bench.model.compensator.feedrate > 9.,
          "the smoothed feedrate")
    filaments.loaded[0] = "ASA"
    bench.run(0.1, e_speed=10.)
    check(bench.status()['heat_capacity'] == 4.0
          and bench.model.compensator.feedrate < 2.,
          "another filament restarts the model")
    # No readings: no compensation
    bench.head.temps_valid = False
    bench.run(0.5)
    check(not bench.status()['active'] and bench.head.target_comp == 0.,
          "no compensation without readings")
    bench.head.temps_valid = True
    bench.run(0.2)
    check(bench.status()['active'], "the model restarts with the readings")
    bench.head.state = "startup"
    bench.run(0.2)
    check(not bench.status()['active'], "no model while the head starts")
    check(bench.printer.shutdown_msg is None, "no shutdown")
    # Without a tool changer, and without [filaments]
    bench = Bench(changer=False)
    bench.run(1.)
    status = bench.status()
    check(status['active'] and status['tool'] == 0
          and status['heat_capacity'] == 5.8, "a head without tool changer")
    # The temperature of the chamber
    bench = Bench(options={'chamber_sensor': "temperature_sensor chamber",
                           'chamber_temp': 30.})
    bench.run(1.)
    check(bench.status()['chamber_temp'] == 30.,
          "a chamber sensor without a reading")
    bench.sensor.temperature = 45.
    bench.head.chamber = 45.
    bench.heat()
    raw = bench.head.status['nozzle_temp_raw']
    want = 0.15 * (raw - 45.) * (-11. * 1.7 / 160. - 0.12)
    check(bench.status()['chamber_temp'] == 45.
          and abs(bench.status()['compensation'] - want) < 0.05,
          "the temperature of the chamber counts")

def run_until_shutdown(bench, duration):
    for i in range(int(duration * 10.)):
        bench.run(0.1)
        if bench.printer.shutdown_msg is not None:
            return (i + 1) * 0.1
    return None

def test_wrong_filament():
    # A print at the limit of the hotend, with a filament that is not
    # known or not the one that was told: that is no runaway
    for told, real in [(None, 6.1), ("PLA", 4.3), ("PETG", 6.1),
                       ("ABS", 6.1), (None, 7.5)]:
        bench = Bench(filaments=make_filaments([told]))
        bench.heat()
        bench.head.heat_capacity = real
        bench.head.feedrate, bench.head.fan = 12., 1.
        bench.run(60., e_speed=12.)
        check(bench.printer.shutdown_msg is None
              and not bench.status()['runaway_pending'],
              "no runaway with %r for %.1f (%.0f)"
              % (told, real, bench.max_model_diff))

def test_runaway():
    # A reading that is stuck: the head keeps heating
    bench = Bench()
    bench.head.stuck_reading = 30.
    bench.head.target = 215.
    took = run_until_shutdown(bench, 30.)
    check(took is not None, "a stuck reading is found")
    check("thermal runaway" in bench.printer.shutdown_msg
          and bench.head.queries == 1 and bench.head.target == 0.
          and bench.head.heater_inhibit is not None,
          "shutdown on a thermal runaway (%r)" % (bench.printer.shutdown_msg,))
    check(took < 10. and bench.head.temp < 330.,
          "the runaway is found in time (%.1fs, %.0fC)"
          % (took, bench.head.temp))
    # ... stuck in the middle of a print
    bench = Bench()
    bench.heat()
    bench.head.stuck_reading = 205.
    took = run_until_shutdown(bench, 30.)
    check(took is not None and bench.head.temp < 330.,
          "a reading that got stuck while hot is found")
    # The check can be turned off
    bench = Bench(options={'runaway_check': False})
    bench.head.stuck_reading = 30.
    bench.head.target = 215.
    check(run_until_shutdown(bench, 8.) is None
          and bench.head.heater_inhibit is None,
          "no check of the model if it is turned off")
    # The head can not tell if the nozzle is there
    bench = Bench()
    bench.head.stuck_reading = 30.
    bench.head.target = 215.
    bench.head.nozzle_query_fails = True
    check(run_until_shutdown(bench, 30.) is not None
          and "couldn't tell" in bench.printer.shutdown_msg,
          "shutdown if the nozzle can not be checked")
    # The nozzle fell off: the tool changer handles that
    bench = Bench()
    bench.head.stuck_reading = 30.
    bench.head.target = 215.
    bench.head.nozzle = False
    check(run_until_shutdown(bench, 30.) is None
          and bench.changer.lost_notes == 1,
          "a lost nozzle is left to the tool changer")
    check(not bench.status()['runaway_pending']
          and bench.head.heater_inhibit is None and bench.head.target == 0.,
          "the runaway is dropped with the nozzle")
    # ... but not for ever
    bench = Bench()
    bench.head.stuck_reading = 30.
    bench.head.target = 215.
    bench.head.nozzle = False
    bench.changer.takes_over = False
    took = run_until_shutdown(bench, 60.)
    check(took is not None and bench.changer.lost_notes == 1,
          "shutdown if the tool changer does not take over")
    check(bench.head.temp < 330., "the heater was off while waiting")
    # ... and not without a tool changer
    bench = Bench(changer=False)
    bench.head.stuck_reading = 30.
    bench.head.target = 215.
    bench.head.nozzle = False
    check(run_until_shutdown(bench, 30.) is not None,
          "shutdown on a lost nozzle without tool changer")

def main():
    logging.disable(logging.CRITICAL)
    tests = [test_thermal_model, test_stuck_sensor, test_convergence,
             test_nozzle_temp_effect, test_energy_wrap, test_compensation,
             test_filament_table, test_run_print, test_tools_and_filaments,
             test_wrong_filament, test_runaway]
    for test in tests:
        test()
        print("ok   %s" % (test.__name__[5:],))
    print("hotend model tests passed")

if __name__ == "__main__":
    main()
