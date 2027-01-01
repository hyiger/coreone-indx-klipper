#!/usr/bin/env python3
# The rule of [chamber_filtration], and the fan that it shares with
# [chamber_cooling] (klippy/extras/chamber_filtration.py)
#
# With a clock of its own: ten minutes after a print are ten minutes.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import chamber_cooling, chamber_filtration, filaments
from extras import indx_toolchanger

FILTER_FAN = 'fan_generic filtration_fan'

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeFan:
    def __init__(self):
        self.speed = 0.
    def set_speed(self, value, print_time=None):
        self.speed = value
    def get_status(self, eventtime):
        return {'speed': self.speed, 'rpm': None}

class FakeFanSection:
    def __init__(self):
        self.fan = FakeFan()

class FakeSensor:
    measured_min = 20.
    def __init__(self):
        self.temp, self.target = 25., 0.
    def get_temp(self, eventtime):
        return self.temp, self.target

class FakeHeaters:
    def __init__(self, nozzle):
        self.nozzle = nozzle
        self.heaters = {'extruder': nozzle}
    def lookup_heater(self, name):
        check(name == 'extruder', "the heater '%s'" % (name,))
        return self.nozzle

class FakeFilaments:
    def __init__(self):
        self.tool, self.loaded = 0, ['PLA', 'ASA', '---']
    def get_status(self, eventtime):
        return {'active_tool': self.tool, 'loaded': list(self.loaded)}
    def known(self, name):
        return name in filaments.PRESETS
    def params(self, name):
        return dict(filaments.FIELDS, **filaments.PRESETS[name])

class FakePrintStats:
    def __init__(self):
        self.state, self.start = "standby", 0.
        self.job_count = 0
    def get_status(self, eventtime):
        return {'state': self.state, 'total_duration':
                eventtime - self.start if self.state != "standby" else 0.,
                'job_count': self.job_count}

# What the tool changer knows of a print that a host streams line by
# line (print_stats says "standby" for it): running or paused.  Its print
# job is the real one.
class FakeChanger(indx_toolchanger.IndxToolchanger):
    # host: a print of a host that the last look at the stream saw.
    # typed: g-code that came since, as a line typed in the terminal of
    # a host is, which only a fresh look sees
    # bare: a pause of klippy with no print (#262)
    def __init__(self, printer):
        self.printer, self.reactor = printer, printer.reactor
        self.calibrating = None
        self.unknown_nozzle, self.notice = False, None
        self._init_stream()
        self.host = self.typed = self.bare = False
    def _look(self, fresh=True):
        seen = self.host or (fresh and self.typed)
        if seen and self.from_host is None:
            self._start_host_print(False)
        elif not seen and self.from_host is not None:
            self._end_host_print()
        self._update_job()
    def _klippy_paused(self, eventtime, own=False):
        return self.bare

class FakeSaveVariables:
    def __init__(self):
        self.allVariables = {}

class FakeGcode:
    def __init__(self, printer):
        self.printer = printer
        self.said, self.commands = [], {}
    def register_command(self, cmd, func, desc=None):
        self.commands[cmd] = func
    def respond_info(self, msg):
        self.said.append(msg)
    def run_script(self, script):
        parts = dict([p.split('=') for p in script.split()[1:]])
        self.printer.objects['save_variables'].allVariables[
            parts['VARIABLE']] = float(parts['VALUE'])
    run_script_from_command = run_script

class FakeGcmd:
    def __init__(self, gcode, params):
        self.gcode, self.params = gcode, params
    def get_float(self, name, default=None, **kwargs):
        return float(self.params.get(name, default)) if (
            name in self.params) else default
    def get_int(self, name, default=None, **kwargs):
        return int(self.params[name]) if name in self.params else default
    def respond_info(self, msg):
        self.gcode.said.append(msg)

class FakeReactor:
    def __init__(self):
        self.now = 1000.
    def monotonic(self):
        return self.now
    def register_callback(self, callback):
        callback(self.now)

class FakePrinter:
    config_error = Exception
    def __init__(self):
        self.reactor = FakeReactor()
        self.nozzle = FakeSensor()
        self.objects = {
            'heaters': FakeHeaters(self.nozzle), 'filaments': FakeFilaments(),
            'print_stats': FakePrintStats(),
            'save_variables': FakeSaveVariables(),
            'temperature_sensor chamber': FakeSensor(),
            FILTER_FAN: FakeFanSection()}
        self.objects['gcode'] = FakeGcode(self)
        self.objects['indx_toolchanger'] = FakeChanger(self)
    def get_reactor(self):
        return self.reactor
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        pass
    def is_shutdown(self):
        return False

class FakeConfig:
    error = Exception
    def __init__(self, printer, name, options={}):
        self.printer, self.name, self.options = printer, name, options
    def get_printer(self):
        return self.printer
    def get_name(self):
        return self.name
    def get(self, option, default=None, **kwargs):
        return self.options.get(option, default)
    def getlist(self, option):
        return [FILTER_FAN]
    getfloat = getboolean = get

class Machine:
    def __init__(self, options={}, cooling=False, used=0.):
        self.printer = printer = FakePrinter()
        printer.objects['save_variables'].allVariables[
            chamber_filtration.VARIABLE] = used
        self.cooling = None
        self.rule = chamber_filtration.ChamberFiltration(
            FakeConfig(printer, 'chamber_filtration', options))
        printer.objects['chamber_filtration'] = self.rule
        if cooling:
            self.cooling = chamber_cooling.ChamberCooling(
                FakeConfig(printer, 'chamber_cooling',
                           {'max_auto_speed': 0.7, 'bed_correction': False}))
            printer.objects['chamber_cooling'] = self.cooling
            self.cooling._handle_connect()
        self.rule._handle_connect()
        self.gcode = printer.objects['gcode']
        self.fan = printer.objects[FILTER_FAN].fan
        self.stats = printer.objects['print_stats']
        self.changer = printer.objects['indx_toolchanger']
        self.filaments = printer.objects['filaments']
        self.chamber = printer.objects['temperature_sensor chamber']
    def run(self, seconds):
        for i in range(int(seconds)):
            self.printer.reactor.now += 1.
            for module in (self.cooling, self.rule):
                if module is not None:
                    module._step(self.printer.reactor.now)
    def command(self, name, **params):
        self.gcode.commands[name](FakeGcmd(self.gcode, params))
    def nozzle(self, temp):
        self.printer.nozzle.temp = temp
    def start_print(self):
        self.stats.state = "printing"
        self.stats.start = self.printer.reactor.now
        self.stats.job_count += 1
    def saved(self):
        return self.printer.objects['save_variables'].allVariables[
            chamber_filtration.VARIABLE]

def test_need():
    need = chamber_filtration.needs_filtration
    asa = dict(filaments.FIELDS, **filaments.PRESETS['ASA'])
    pla = dict(filaments.FIELDS, **filaments.PRESETS['PLA'])
    check(need(260., asa, False, None) and need(176., asa, False, None)
          and not need(174., asa, False, None)
          and not need(25., asa, False, None), "ASA")
    check(not need(215., pla, False, None) and need(215., pla, True, None)
          and need(215., pla, False, True) and not need(60., pla, True, True),
          "PLA")
    check(not need(260., asa, True, False), "M148")
    # A filament whose preheat temperature is above its nozzle's
    odd = dict(pla, preheat=300., filtration=True)
    check(need(211., odd, False, None) and not need(205., odd, False, None),
          "an odd preheat temperature")

def test_print():
    m = Machine()
    # PLA: the fan is left alone
    m.run(5)
    check(m.rule.used == 0., "the filter at rest: %s s" % (m.rule.used,))
    m.fan.speed = 0.25
    m.nozzle(215.)
    m.start_print()
    m.run(30)
    check(m.fan.speed == 0.25 and m.rule.speed == 0., "PLA: the fan is at %s"
          % (m.fan.speed,))
    # ASA: from the hot nozzle to the end of the print, also while no
    # nozzle is hot, and for ten minutes after it
    m.filaments.tool = 1
    m.nozzle(100.)
    m.run(5)
    check(m.fan.speed == 0.25, "ASA that is not hot yet: %s" % (m.fan.speed,))
    m.nozzle(260.)
    m.run(2)
    check(m.fan.speed == 0.4, "ASA: the fan is at %s" % (m.fan.speed,))
    m.filaments.tool = -1
    m.nozzle(30.)
    m.run(3600)
    check(m.fan.speed == 0.4 and m.rule.rule.state == "filtering",
          "ASA, a long pause with an empty head: %s" % (m.fan.speed,))
    # (a fan that is set meanwhile is taken back)
    m.fan.speed = 0.
    m.run(1)
    check(m.fan.speed == 0.4, "a fan that was set by hand: %s"
          % (m.fan.speed,))
    m.stats.state = "complete"
    m.run(598)
    check(m.fan.speed == 0.4 and m.rule.rule.state == "after",
          "ten minutes after the print: %s" % (m.fan.speed,))
    m.command('CHAMBER_FILTRATION')
    check("on for another 0 min (40%)" in m.gcode.said[-1],
          "the report: %s" % (m.gcode.said[-1],))
    m.run(5)
    check(m.fan.speed == 0. and m.rule.rule.state == "off",
          "after ten minutes: %s" % (m.fan.speed,))
    # What ran was counted - 3600 seconds, 600 after the print and 37
    # before - and is saved
    check(4225. < m.rule.used < 4245. and abs(m.saved() - m.rule.used) < 1.,
          "the filter ran for %s s, saved %s" % (m.rule.used, m.saved()))
    # ... and left alone from then on
    m.fan.speed = 0.3
    m.run(10)
    check(m.fan.speed == 0.3, "the fan after all of it: %s" % (m.fan.speed,))

# A print of PLA that starts within a second of the end of one of ASA
def test_jobs():
    m = Machine({'after_print_time': 0.})
    m.filaments.tool = 1
    m.nozzle(260.)
    m.start_print()
    m.run(20)
    check(m.fan.speed == 0.4, "ASA: %s" % (m.fan.speed,))
    m.filaments.tool = 0
    m.nozzle(215.)
    m.run(5)
    check(m.fan.speed == 0.4, "ASA and PLA in one print: %s" % (m.fan.speed,))
    m.start_print()
    m.run(2)
    check(m.fan.speed == 0., "the next print, of PLA: %s" % (m.fan.speed,))

def test_override():
    m = Machine()
    m.nozzle(215.)
    m.start_print()
    m.run(5)
    m.command('M147')
    m.run(2)
    check(m.fan.speed == 0.4, "M147 with PLA: %s" % (m.fan.speed,))
    m.command('M148')
    m.run(2)
    check(m.fan.speed == 0. and m.rule.get_status(0.)['override'] == "off",
          "M148: %s" % (m.fan.speed,))
    m.stats.state = "complete"
    m.run(2)
    check(m.rule.override is None and m.fan.speed == 0.,
          "M148 after its print")
    # One of a print that starts and ends between two checks
    m.start_print()
    m.command('M147')
    m.stats.state = "complete"
    m.run(2)
    check(m.rule.override is None, "M147 of a short print")
    # One without a print stays for the next
    m.command('M148')
    m.run(5)
    check(m.rule.override is False, "M148 without a print")
    m.start_print()
    m.run(30)
    check(m.rule.override is False, "M148 in the print after it")
    # ... and not for the one after that, also if it starts before the
    # next check: ASA is filtered again
    m.filaments.tool = 1
    m.nozzle(260.)
    m.run(5)
    check(m.fan.speed == 0., "ASA with M148: %s" % (m.fan.speed,))
    m.start_print()
    m.run(2)
    check(m.rule.override is None and m.fan.speed == 0.4,
          "the print after the one with M148: %s, %s"
          % (m.rule.override, m.fan.speed))
    # One that the next print gives itself is its own (the ten minutes
    # after the print before still run)
    m.start_print()
    m.command('M148')
    m.run(605)
    check(m.rule.override is False and m.fan.speed == 0.,
          "M148 at the start of the next print: %s, %s"
          % (m.rule.override, m.fan.speed))

# M148 in a print that is filtered, with the ten minutes after a print
# as they are: off at once, unless they are those of the print before
def test_override_after():
    m = Machine()
    m.filaments.tool = 1
    m.nozzle(260.)
    m.start_print()
    m.run(100)
    m.command('M148')
    m.run(2)
    check(m.fan.speed == 0. and m.rule.rule.state == "off",
          "M148 in a print of ASA: %s" % (m.fan.speed,))
    m.stats.state = "complete"
    m.nozzle(30.)
    m.run(2)
    check(m.fan.speed == 0., "after that print: %s" % (m.fan.speed,))
    # A print of ASA, two minutes, and the next one with M148 after it
    # was filtered for a minute: what is left of the ten minutes
    m.nozzle(260.)
    m.start_print()
    m.run(100)
    m.stats.state = "complete"
    m.nozzle(30.)
    m.run(120)
    m.nozzle(260.)
    m.start_print()
    m.run(60)
    m.command('M148')
    m.run(415)
    check(m.fan.speed == 0.4 and m.rule.rule.state == "after",
          "what is left after the print before: %s" % (m.fan.speed,))
    m.run(10)
    check(m.fan.speed == 0., "ten minutes after the print before: %s"
          % (m.fan.speed,))
    # A nozzle that was hot before the print: that is not this print's
    m = Machine()
    m.filaments.tool = 1
    m.nozzle(260.)
    m.run(30)
    m.start_print()
    m.command('M148')
    m.run(300)
    check(m.fan.speed == 0.4, "a load before the print: %s" % (m.fan.speed,))
    m.run(305)
    check(m.fan.speed == 0., "ten minutes after the load: %s"
          % (m.fan.speed,))

# The fan of a filter that also cools (chamber_cooling.py)
def test_shared():
    m = Machine(cooling=True)
    m.chamber.temp = 30.
    m.filaments.tool = 1
    m.nozzle(260.)
    m.start_print()
    m.run(3)
    check(m.fan.speed == 0.4, "filtering without a target: %s"
          % (m.fan.speed,))
    # A chamber that is too warm for its target: more than the filter
    m.command('M141', S=20)
    m.run(30)
    check(abs(m.fan.speed - 0.7) < 0.01, "cooling and filtering: %s"
          % (m.fan.speed,))
    # One that is not: the filter's least
    m.chamber.temp = 15.
    m.run(60)
    check(m.fan.speed == 0.4, "filtering in a cool chamber: %s"
          % (m.fan.speed,))
    # The end of the print takes the target, not the filter
    m.stats.state = "complete"
    m.nozzle(30.)
    m.run(1)
    check(m.cooling.target is None and m.fan.speed == 0.4,
          "right after the print: target %s, fan %s"
          % (m.cooling.target, m.fan.speed))
    m.run(605)
    check(m.fan.speed == 0., "ten minutes after: %s" % (m.fan.speed,))
    # PLA: the fan only cools
    m.filaments.tool = 0
    m.nozzle(215.)
    m.chamber.temp = 30.
    m.start_print()
    m.command('M141', S=20)
    used = m.rule.used
    m.run(30)
    check(abs(m.fan.speed - 0.7) < 0.01 and m.rule.speed == 0.,
          "PLA: %s" % (m.fan.speed,))
    m.stats.state = "complete"
    m.run(2)
    check(m.fan.speed == 0., "after PLA: %s" % (m.fan.speed,))
    # (that went through the filter as well)
    check(28. <= m.rule.used - used <= 32.
          and abs(m.saved() - m.rule.used) < 1.,
          "the filter cooled for %s s, saved %s"
          % (m.rule.used - used, m.saved()))

# M147, M148 and M141 of a print that a host streams are that print's
# (#235), as those of a file: they end with it, paused or not, and the
# next print - of a file or of the host - is as it would be without
def test_host():
    # M148 in the stream, then a file of ASA
    m = Machine()
    m.changer.host = True
    m.run(5)
    m.command('M148')
    m.run(10)
    m.changer.host = False
    m.run(3)
    check(m.rule.override is None, "M148 after the print of the host: %s"
          % (m.rule.override,))
    m.filaments.tool = 1
    m.nozzle(260.)
    m.start_print()
    m.run(20)
    check(m.fan.speed == 0.4, "a file after the print of the host: %s"
          % (m.fan.speed,))
    # ... and the next print of the host after one of the host
    m = Machine({'after_print_time': 0.})
    m.changer.host = True
    m.run(5)
    m.command('M148')
    m.run(10)
    m.changer.host = False
    m.run(3)
    m.filaments.tool = 1
    m.nozzle(260.)
    m.changer.host = True
    m.run(20)
    check(m.rule.override is None and m.fan.speed == 0.4,
          "the next print of the host: %s, %s"
          % (m.rule.override, m.fan.speed))
    # A file that follows the host's print within a second is another
    m.command('M148')
    m.run(2)
    check(m.fan.speed == 0., "M148 in the print of the host: %s"
          % (m.fan.speed,))
    m.start_print()
    m.run(1)
    m.changer.host = False
    m.run(2)
    check(m.rule.override is None and m.fan.speed == 0.4,
          "a file right after the print of the host: %s, %s"
          % (m.rule.override, m.fan.speed))
    m.stats.state = "complete"
    m.nozzle(30.)
    m.run(2)
    # M148 without a print is for the next one, the host's as well, and
    # ends with it
    m.command('M148')
    m.run(5)
    m.nozzle(260.)
    m.changer.host = True
    m.run(30)
    check(m.rule.override is False and m.fan.speed == 0.,
          "M148 before the print of the host: %s, %s"
          % (m.rule.override, m.fan.speed))
    m.changer.host = False
    m.run(2)
    m.changer.host = True
    m.run(2)
    check(m.rule.override is None and m.fan.speed == 0.4,
          "the print after that: %s, %s" % (m.rule.override, m.fan.speed))
    # A long pause of a print of the host that is filtered: until the
    # print ends (the tool changer counts the pause of the host's print)
    m = Machine()
    m.filaments.tool = 1
    m.nozzle(260.)
    m.changer.host = True
    m.run(20)
    check(m.fan.speed == 0.4, "ASA of the host: %s" % (m.fan.speed,))
    m.filaments.tool = -1
    m.nozzle(30.)
    m.run(3600)
    check(m.fan.speed == 0.4 and m.rule.rule.state == "filtering",
          "a long pause of the host's print: %s" % (m.fan.speed,))
    m.changer.host = False
    m.run(2)
    check(m.fan.speed == 0.4 and m.rule.rule.state == "after",
          "after the host's print: %s" % (m.fan.speed,))
    m.run(605)
    check(m.fan.speed == 0., "ten minutes after: %s" % (m.fan.speed,))
    # The target of the chamber: of the host's print, and a file that
    # follows it at once has none of it
    m = Machine(cooling=True)
    m.chamber.temp = 30.
    m.changer.host = True
    m.run(3)
    m.command('M141', S=20)
    m.run(10)
    check(m.cooling.target == 20., "M141 of the host: %s"
          % (m.cooling.target,))
    m.changer.host = False
    m.run(2)
    check(m.cooling.target is None, "after the host's print: %s"
          % (m.cooling.target,))
    m.changer.host = True
    m.run(3)
    m.command('M141', S=20)
    m.run(3)
    m.start_print()
    m.run(2)
    check(m.cooling.target is None, "a file right after the host's"
          " print: %s" % (m.cooling.target,))
    m.stats.state = "complete"
    m.changer.host = False
    m.run(2)
    # ... and one without a print is for the next one, and ends with it
    m.command('M141', S=20)
    m.run(5)
    check(m.cooling.target == 20., "M141 without a print: %s"
          % (m.cooling.target,))
    m.changer.host = True
    m.run(5)
    check(m.cooling.target == 20., "... in the host's print: %s"
          % (m.cooling.target,))
    m.changer.host = False
    m.run(2)
    check(m.cooling.target is None, "... after it: %s"
          % (m.cooling.target,))
    # Typed in the terminal of a host, with no print: M141, M147 and M148
    # are for the next print, their own line is no print of the host
    # (the review of #248)
    m = Machine(cooling=True)
    m.chamber.temp = 30.
    m.changer.typed = True
    m.command('M141', S=20)
    m.command('M148')
    m.run(1)
    m.changer.typed = False
    m.run(5)
    check(m.cooling.target == 20. and m.rule.override is False,
          "typed in a terminal: %s, %s" % (m.cooling.target,
                                           m.rule.override))

# The real tool changer, and what it has of a host: the moves and other
# lines that came to the pseudo-terminal, how busy the printer is, and a
# pause of klippy
class FakeGcodeIO:
    bytes_read = moves_read = 0
    is_processing_data = False

class FakeStatus:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return dict(self.status)

def real_changer(m):
    p = m.printer
    p.objects.update({'gcode_io': FakeGcodeIO(),
                      'idle_timeout': FakeStatus(state="Ready"),
                      'pause_resume': FakeStatus(is_paused=False)})
    c = indx_toolchanger.IndxToolchanger.__new__(
        indx_toolchanger.IndxToolchanger)
    c.printer, c.reactor = p, p.reactor
    c.calibrating = c.notice = None
    c._init_stream()
    c.busy, c.verified, c.tool, c.unknown_nozzle = False, True, None, False
    c.lost_count = 0
    p.objects['indx_toolchanger'] = m.changer = c
    return c

# Seconds of a printer with a host on its pseudo-terminal, which polls
# (M105) every five seconds, as an idle OctoPrint does, and sends moves
# while it prints; the tool changer checks the stream every five seconds
def host_run(m, seconds, moves=0, polls=True):
    io = m.printer.objects['gcode_io']
    for i in range(int(seconds)):
        io.moves_read += moves
        io.bytes_read += 30 * moves
        if int(m.printer.reactor.now) % 5 == 0:
            if polls:
                io.bytes_read += len("M105\n")
            m.changer._lost_tool_event(m.printer.reactor.now)
        m.run(1)

# An idle host's polls, also one that waits behind a console macro, are
# no print (#257): M141 and M148 for the next print are kept through a
# console G28
def test_host_polls():
    m = Machine(cooling=True)
    changer = real_changer(m)
    io = m.printer.objects['gcode_io']
    idle = m.printer.objects['idle_timeout']
    m.chamber.temp = 30.
    host_run(m, 10)
    m.command('M141', S=20)
    m.command('M148')
    host_run(m, 5)
    # A G28 of the console, behind which a poll waits for the mutex
    idle.status['state'] = "Printing"
    io.is_processing_data = True
    host_run(m, 20)
    io.is_processing_data = False
    idle.status['state'] = "Ready"
    host_run(m, 10)
    check(m.cooling.target == 20. and m.rule.override is False
          and changer.host_prints == 0
          and not [s for s in m.gcode.said if "over" in s],
          "a console G28 beside a host that polls: %s, %s, %d, %s"
          % (m.cooling.target, m.rule.override, changer.host_prints,
             m.gcode.said))

# A pause in OctoPrint alone (the stream stops, klippy is not told) is
# still the host's print (#261): its M141 and M147 are kept, and after
# Resume it is the same print.  It is over when the printer is idle
# with no heater on.
def test_host_pause():
    m = Machine(cooling=True)
    changer = real_changer(m)
    idle = m.printer.objects['idle_timeout']
    m.chamber.temp = 30.
    m.filaments.tool = 1
    m.nozzle(260.)
    m.printer.nozzle.target = 260.
    idle.status['state'] = "Printing"
    host_run(m, 10, moves=10)
    m.command('M141', S=20)
    m.command('M147')
    host_run(m, 20, moves=10)
    job = m.rule.job_count
    check(m.cooling.target == 20. and m.rule.override is True
          and changer.host_prints == 1,
          "the host's print: %s, %s, %d" % (m.cooling.target,
                                            m.rule.override,
                                            changer.host_prints))
    idle.status['state'] = "Ready"
    host_run(m, 60)
    check(m.cooling.target == 20. and m.rule.override is True
          and changer.print_or_pause(),
          "a pause in OctoPrint: %s, %s" % (m.cooling.target,
                                            m.rule.override))
    idle.status['state'] = "Printing"
    host_run(m, 20, moves=10)
    check(m.cooling.target == 20. and m.rule.override is True
          and m.rule.job_count == job and changer.host_prints == 1,
          "after Resume: %s, %s, job %d of %d, %d"
          % (m.cooling.target, m.rule.override, m.rule.job_count, job,
             changer.host_prints))
    # The end g-code: the heaters off, and the printer idle
    m.printer.nozzle.target = 0.
    idle.status['state'] = "Ready"
    host_run(m, 10)
    check(m.cooling.target is None and m.rule.override is None
          and not changer.print_or_pause(),
          "after the print: %s, %s" % (m.cooling.target, m.rule.override))

# A pause of klippy with no print (PAUSE typed at idle) is no print for
# the chamber (#262): M141 and M148 for the next print outlast it
def test_bare_pause():
    m = Machine(cooling=True)
    changer = real_changer(m)
    resume = m.printer.objects['pause_resume']
    m.chamber.temp = 30.
    resume.status['is_paused'] = True
    host_run(m, 5)
    m.command('M141', S=20)
    m.command('M148')
    host_run(m, 5)
    check(changer.print_or_pause() and not changer.print_or_pause(
        bare_pause=False), "the pause")
    resume.status['is_paused'] = False
    host_run(m, 10)
    check(m.cooling.target == 20. and m.rule.override is False,
          "after a pause with no print: %s, %s"
          % (m.cooling.target, m.rule.override))

# HOST_PRINT of a host, as its own scripts send it
class FakeStateGcmd:
    def __init__(self, state):
        self.state = state
    def get(self, name, default=None):
        return self.state
    def get_float(self, name, default=None, minval=None):
        return default

# Two prints that follow each other with no check between them, of the
# same source (#276): M148 and M141 of the first are not the second's
def test_same_source():
    m = Machine(cooling=True)
    changer = real_changer(m)
    def host_print(state):
        changer.cmd_HOST_PRINT(FakeStateGcmd(state))
    m.chamber.temp = 30.
    host_print('start')
    m.command('M148')
    m.command('M141', S=40)
    m.run(4)
    host_print('end')
    host_print('start')
    m.filaments.tool = 1
    m.nozzle(260.)
    m.run(11)
    check(changer.host_prints == 2 and m.rule.override is None
          and m.cooling.target is None and m.fan.speed == 0.4,
          "the next print of the host: %d prints, %s, %s, %s"
          % (changer.host_prints, m.rule.override, m.cooling.target,
             m.fan.speed))
    # ... an M141 without a print is still for the next one
    host_print('end')
    m.run(2)
    m.command('M141', S=40)
    m.run(2)
    host_print('start')
    m.run(5)
    check(m.cooling.target == 40., "M141 before the print of the host: %s"
          % (m.cooling.target,))
    host_print('end')
    host_print('start')
    m.run(2)
    check(m.cooling.target is None, "... and not in the one after it: %s"
          % (m.cooling.target,))
    # Two files
    m = Machine(cooling=True)
    m.chamber.temp = 30.
    m.start_print()
    m.command('M148')
    m.command('M141', S=40)
    m.run(4)
    m.start_print()
    m.run(2)
    check(m.rule.override is None and m.cooling.target is None,
          "the next file: %s, %s" % (m.rule.override, m.cooling.target))
    # ... with an M141 for the next one
    m.stats.state = "complete"
    m.run(2)
    m.command('M141', S=40)
    m.run(2)
    m.start_print()
    m.run(5)
    check(m.cooling.target == 40., "M141 before the file: %s"
          % (m.cooling.target,))
    m.start_print()
    m.run(2)
    check(m.cooling.target is None, "... and not in the one after it: %s"
          % (m.cooling.target,))

def test_filter():
    hour = 3600.
    for used, state, words in ((499., "ok", None),
                               (501., "due soon",
                                "It will need changing soon."),
                               (601., "due", "It's time to change it.")):
        m = Machine(used=used * hour)
        check(m.rule.get_status(0.)['filter_state'] == state,
              "%d hours: %s" % (used, m.rule.get_status(0.)))
        m.start_print()
        m.run(2)
        said = [s for s in m.gcode.said if "chamber filter has run" in s]
        check(len(said) == (words is not None)
              and (words is None or words in said[0]),
              "%d hours, said: %s" % (used, said))
    m.command('CHAMBER_FILTER_CHANGED')
    check(m.rule.used == 0. and m.saved() == 0.
          and m.rule.get_status(0.)['filter_state'] == "ok",
          "a new filter: %s" % (m.rule.get_status(0.),))
    # What can't be saved is not shown: the hours are still those of before
    m = Machine(used=3600.)
    def refuse(script):
        raise ValueError("Unable to save variable")
    m.gcode.run_script_from_command = refuse
    try:
        m.command('CHAMBER_FILTER_CHANGED')
        check(False, "a new filter that can't be saved")
    except ValueError:
        pass
    check(m.rule.used == m.saved() == 3600., "a new filter that isn't saved:"
          " %s, %s" % (m.rule.used, m.saved()))
    # Hours that can't be saved are saved later, and not tried again at once
    m = Machine(used=3600.)
    save, tried = m.gcode.run_script, []
    def full(script):
        tried.append(m.printer.reactor.now)
        raise ValueError("Unable to save variable")
    m.gcode.run_script = full
    m.filaments.tool = 1
    m.nozzle(260.)
    m.start_print()
    m.run(chamber_filtration.SAVE_INTERVAL + 150)
    waits = [b - a for a, b in zip(tried, tried[1:])]
    check(len(tried) == 3 and min(waits) >= 60. and m.saved() == 3600.,
          "a full disk, tried at %s" % (tried,))
    m.gcode.run_script = save
    m.run(60)
    check(m.saved() > 3600. + chamber_filtration.SAVE_INTERVAL
          and m.rule.unsaved < 60., "after the disk had room: %s, %s"
          % (m.saved(), m.rule.unsaved))
    # A setting that was written by hand is no reason not to start
    check(Machine(used="much").rule.used == 0., "hours that are no number")

def main():
    for test in (test_need, test_print, test_jobs, test_override,
                 test_override_after, test_shared, test_host,
                 test_host_polls, test_host_pause, test_bare_pause,
                 test_same_source, test_filter):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
