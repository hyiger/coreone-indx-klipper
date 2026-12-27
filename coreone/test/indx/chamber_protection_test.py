#!/usr/bin/env python3
# The fans of [chamber_protection] against requests that reach a fan
# while it is held (klippy/extras/chamber_protection.py)
#
# A fan of klippy is set in two ways: at once, or by a command, which is
# given to the fan when its time in the print has come.  A command that
# was made before the chamber got hot can reach its fan after that, past
# anything that looks at what the fan is asked for.  The simulated
# machine can not make that happen at a given moment; this does, with a
# fan that keeps what commands ask for until it is told to give it out.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import (chamber_protection, indx_toolchanger, pause_resume,
                    stock_extension)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# The fan of klippy/extras/fan.py, as far as it matters: its power is
# what it was asked for times max_power, and a command waits
class FakeFan:
    def __init__(self, max_power=1.):
        self.max_power = max_power
        self.power = 0.
        self.queued = []
    def _apply_speed(self, value):
        self.power = max(0., min(self.max_power, value * self.max_power))
    def set_speed(self, value, print_time=None):
        self._apply_speed(value)
    def set_speed_from_command(self, value):
        self.queued.append(value)
    # (the time of the commands has come: past whoever watches the two
    # ways above)
    def flush(self):
        queued, self.queued = self.queued, []
        for value in queued:
            self._apply_speed(value)
    def get_status(self, eventtime):
        return {'speed': self.power, 'rpm': None}

class FakeFanSection:
    def __init__(self, max_power=1.):
        self.fan = FakeFan(max_power)

# (and the sensor of the extension board behind it, which knows when it
# read)
class FakeBoardSensor:
    def __init__(self):
        self.read_time = 0.
    def get_read_time(self):
        return self.read_time
    def get_report_time_delta(self):
        return 5.

class FakeSensor:
    measured_min = 20.
    def __init__(self):
        self.temp = 30.
        self.sensor = FakeBoardSensor()
    def get_temp(self, eventtime):
        return self.temp, 0.

class FakeHeater:
    def __init__(self):
        self.target = 0.
    def get_temp(self, eventtime):
        return 25., self.target
    def set_temp(self, temp):
        self.target = temp

class FakeHeaters:
    def __init__(self):
        self.heaters = {'extruder': FakeHeater(), 'heater_bed': FakeHeater()}
    def turn_off_all_heaters(self, print_time=0.):
        for heater in self.heaters.values():
            heater.set_temp(0.)

class FakeMutex:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False

# G-code: CANCEL_PRINT is a command of it or not, and stops the print
# or - a macro of that name that does not - leaves it running
class FakeGcode:
    def __init__(self, printer):
        self.printer = printer
        self.said = []
        self.ran = []
        self.ready_gcode_handlers = {}
        self.cancel_works = True
    def register_command(self, cmd, func, desc=None):
        pass
    def respond_info(self, msg):
        self.said.append(msg)
    def get_mutex(self):
        return FakeMutex()
    def run_script_from_command(self, script):
        self.ran.append(script)
        if script == "CANCEL_PRINT" and self.cancel_works:
            self.printer.objects['print_stats'].state = "cancelled"

class FakePrintStats:
    def __init__(self):
        self.state = "standby"
        self.job_count = 0
    def get_status(self, eventtime):
        return {'state': self.state, 'job_count': self.job_count}
    # (a print begins, as print_stats.note_start has it)
    def start(self):
        self.state = "printing"
        self.job_count += 1

class FakeSdcard:
    def __init__(self, printer):
        self.printer = printer
        self.cancels = 0
    # (no command of a file runs here, see wait_end_test.py)
    def is_active(self):
        return False
    def is_cmd_from_sd(self):
        return False
    def do_cancel(self):
        self.cancels += 1
        self.printer.objects['print_stats'].state = "cancelled"

# (what is put off is done at once)
class FakeReactor:
    def monotonic(self):
        return 0.
    def register_callback(self, callback):
        callback(0.)
    def pause(self, waketime):
        return waketime

class FakeTemplate:
    def create_template_context(self):
        return {}
    def render(self, context):
        return ""

class FakeGcodeMacro:
    def load_template(self, config, name, default=None):
        return FakeTemplate()

class ConfigError(Exception):
    pass

class FakePrinter:
    config_error = ConfigError
    def __init__(self):
        self.objects = {
            'gcode': FakeGcode(self), 'heaters': FakeHeaters(),
            'print_stats': FakePrintStats(),
            'virtual_sdcard': FakeSdcard(self),
            'gcode_macro': FakeGcodeMacro(),
            'temperature_sensor chamber': FakeSensor(),
            'fan_generic chamber_fans': FakeFanSection(),
            'fan_generic filtration_fan': FakeFanSection(0.8)}
    def get_reactor(self):
        return FakeReactor()
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def load_object(self, config, name):
        return self.objects[name]
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        pass
    def is_shutdown(self):
        return False

class FakeConfig:
    error = ConfigError
    def __init__(self, printer):
        self.printer = printer
    def get_printer(self):
        return self.printer
    def get_name(self):
        return "chamber_protection"
    def get(self, option, default=None):
        return default
    def getlist(self, option):
        return ["fan_generic chamber_fans", "fan_generic filtration_fan"]
    def getfloat(self, option, default=None, **kwargs):
        return default

def main():
    printer = FakePrinter()
    guard = chamber_protection.ChamberProtection(FakeConfig(printer))
    guard._handle_connect()
    sensor = printer.objects['temperature_sensor chamber']
    fans = printer.objects['fan_generic chamber_fans'].fan
    filtration = printer.objects['fan_generic filtration_fan'].fan
    heaters = printer.objects['heaters'].heaters
    def step(temp):
        sensor.temp = temp
        guard._step(0.)
    # Fans that are set, in a chamber that is not hot
    fans.set_speed(0.3)
    filtration.set_speed_from_command(0.5)
    filtration.flush()
    step(30.)
    check(guard.state == "ok" and fans.power == 0.3
          and abs(filtration.power - 0.4) < 1e-9 and not guard.wanted,
          "a cool chamber: %s, fans %s, %s"
          % (guard.state, fans.power, filtration.power))
    # A command for less that was made before the chamber got hot, and
    # reaches its fan after
    fans.set_speed_from_command(0.)
    step(61.)
    check(guard.state == "overheating" and fans.power == 1.
          and abs(filtration.power - 0.8) < 1e-9
          and guard.wanted['fan_generic chamber_fans'] == 0.3
          and abs(guard.wanted['fan_generic filtration_fan'] - 0.5) < 1e-9,
          "a hot chamber: fans %s, %s, wanted %s"
          % (fans.power, filtration.power, guard.wanted))
    fans.flush()
    check(fans.power == 0., "the command did not reach the fan")
    step(61.)
    check(fans.power == 1. and guard.wanted['fan_generic chamber_fans'] == 0.,
          "after a command that came late: fan %s, wanted %s"
          % (fans.power, guard.wanted))
    # ... and stays: a fan that is at full power is not written again
    step(61.)
    check(fans.power == 1. and abs(filtration.power - 0.8) < 1e-9,
          "a second check: fans %s, %s" % (fans.power, filtration.power))
    # What a fan is asked for while it is held is kept, not given to it:
    # for less, for full power, either way of being set
    fans.set_speed_from_command(0.6)
    filtration.set_speed(1.)
    check(not fans.queued and fans.power == 1.
          and abs(filtration.power - 0.8) < 1e-9
          and guard.wanted == {'fan_generic chamber_fans': 0.6,
                               'fan_generic filtration_fan': 1.},
          "requests for held fans: queued %s, fans %s, %s, wanted %s"
          % (fans.queued, fans.power, filtration.power, guard.wanted))
    # An older command that comes late now does not count for more than
    # what was asked for since
    fans._apply_speed(0.2)
    step(58.)
    check(fans.power == 1. and guard.wanted['fan_generic chamber_fans'] == 0.6
          and guard.state == "overheating",
          "an old command after a new request: fan %s, wanted %s"
          % (fans.power, guard.wanted))
    # Released: each fan gets what it was asked for last
    step(54.)
    check(guard.state == "ok" and not guard.wanted and not guard.asked
          and fans.power == 0.6 and abs(filtration.power - 0.8) < 1e-9,
          "after the chamber cooled: %s, fans %s, %s"
          % (guard.state, fans.power, filtration.power))
    fans.set_speed(0.25)
    check(fans.power == 0.25, "a fan that is free: %s" % (fans.power,))
    # A critical chamber: no heater is on, and none that is set again
    heaters['heater_bed'].set_temp(100.)
    step(66.)
    check(guard.state == "critical" and heaters['heater_bed'].target == 0.
          and fans.power == 1.,
          "a critical chamber: %s, bed target %s, fan %s"
          % (guard.state, heaters['heater_bed'].target, fans.power))
    heaters['extruder'].set_temp(215.)
    step(62.)
    said = printer.objects['gcode'].said
    check(guard.state == "critical" and heaters['extruder'].target == 0.
          and "that was turned on is off again" in said[-1],
          "a heater that was set in a critical chamber: target %s, %s"
          % (heaters['extruder'].target, said[-1:]))
    step(50.)
    check(guard.state == "ok" and fans.power == 0.25,
          "after a critical chamber: %s, fan %s" % (guard.state, fans.power))
    # A print in a critical chamber is stopped: by CANCEL_PRINT where
    # there is one that does it, and directly where there is none, or
    # one that leaves the print running
    gcode = printer.objects['gcode']
    stats = printer.objects['print_stats']
    sdcard = printer.objects['virtual_sdcard']
    for has_command, works, want_ran, want_cancels in (
            (False, True, False, 1), (True, True, True, 0),
            (True, False, True, 1)):
        gcode.ready_gcode_handlers = ({'CANCEL_PRINT': None} if has_command
                                      else {})
        gcode.cancel_works = works
        gcode.ran, sdcard.cancels = [], 0
        stats.state = "printing"
        heaters['heater_bed'].set_temp(100.)
        step(66.)
        check(stats.state == "cancelled"
              and ("CANCEL_PRINT" in gcode.ran) == want_ran
              and sdcard.cancels == want_cancels
              and heaters['heater_bed'].target == 0.,
              "a print in a critical chamber, CANCEL_PRINT %s: print '%s',"
              " ran %s, %d direct, bed target %s"
              % (("that works" if works else "that does not") if has_command
                 else "unknown", stats.state, gcode.ran, sdcard.cancels,
                 heaters['heater_bed'].target))
        step(50.)
    # A sensor that stops reading: the last temperature is not taken for
    # the one that there is
    said[:] = []
    fans.set_speed(0.25)
    gcode.ready_gcode_handlers = {'CANCEL_PRINT': None}
    gcode.cancel_works = True
    stats.state = "printing"
    heaters['heater_bed'].set_temp(100.)
    sensor.temp, sensor.sensor.read_time = 50., 1000.
    def at(now):
        guard._step(now)
        return guard.state, fans.power, heaters['heater_bed'].target
    check(at(1001.) == ("ok", 0.25, 100.) and at(1059.) == ("ok", 0.25, 100.)
          and guard.temperature == 50., "a reading that is a minute old")
    check(at(1061.) == ("overheating", 1., 100.) and guard.temperature is None
          and "hasn't been read for 61 seconds" in said[-1]
          and stats.state == "printing",
          "no reading for more than a minute: %s, %s" % (at(1061.), said))
    count = len(said)
    check(at(1200.) == ("overheating", 1., 100.) and len(said) == count,
          "still no reading: %s" % (said,))
    check(at(1301.) == ("critical", 1., 0.) and stats.state == "cancelled"
          and "hasn't been read for 301 seconds. That's critical" in said[-1],
          "no reading for five minutes: %s, print '%s', %s"
          % (at(1301.), stats.state, said))
    heaters['extruder'].set_temp(215.)
    at(1310.)
    check(heaters['extruder'].target == 0.
          and "still critical (no reading)" in said[-1],
          "a heater that is set without a reading: %s" % (said[-1],))
    # ... and one that comes back decides again
    sensor.sensor.read_time = 1400.
    check(at(1401.)[:2] == ("ok", 0.25) and guard.temperature == 50.
          and "is back at 50C" in said[-1],
          "a reading after all: %s, %s" % (at(1401.), said[-1]))
    sensor.temp, sensor.sensor.read_time = 61., 1410.
    check(at(1411.)[0] == "overheating", "a hot chamber after it")
    at(1500.)
    sensor.sensor.read_time = 1510.
    check(at(1511.)[0] == "overheating" and guard.temperature == 61.,
          "a chamber that was and is hot: %s" % (guard.state,))
    sensor.temp, sensor.sensor.read_time = 50., 1520.
    check(at(1521.)[:2] == ("ok", 0.25), "cool at last: %s" % (at(1521.),))
    # A chamber that was critical has to cool down, whether it was read all
    # the time or not
    for gap in (61., 301.):
        now = 2000. + gap
        sensor.temp, sensor.sensor.read_time = 66., now
        check(at(now)[0] == "critical", "66C: %s" % (guard.state,))
        check(at(now + gap)[0] == "critical", "%.0fs without a reading: %s"
              % (gap, guard.state))
        for temp, want in ((62., "critical"), (58., "critical"), (54., "ok")):
            heaters['heater_bed'].set_temp(100.)
            now += gap
            sensor.temp, sensor.sensor.read_time = temp, now
            state, fan, bed = at(now)
            check(state == want and bed == (100. if want == "ok" else 0.)
                  and fan == (0.25 if want == "ok" else 1.),
                  "%.0fC after %.0fs without a reading: %s, fan %s, bed %s"
                  % (temp, gap, state, fan, bed))
    # ... and one that was overheating as well
    sensor.temp, sensor.sensor.read_time = 61., 3000.
    at(3000.)
    check(at(3301.)[0] == "critical", "lost while it was too hot")
    sensor.temp, sensor.sensor.read_time = 58., 3310.
    check(at(3310.)[0] == "overheating", "58C after 61C and a gap: %s"
          % (guard.state,))
    sensor.temp, sensor.sensor.read_time = 50., 3320.
    check(at(3320.)[0] == "ok", "cool again: %s" % (guard.state,))
    # The sensor of the board itself: somebody else reads the board (the
    # filament sensors do), and the temperature of that is passed on later.
    # Until then there is the old one, and no new time with it
    board = object.__new__(stock_extension.ExtensionTemperature)
    class Extension:
        status_time, status = 4000., {'temperature': 38.}
        def poll_status(self, max_age):
            return self.status
    class Bus:
        class mcu:
            estimated_print_time = staticmethod(lambda eventtime: eventtime)
    extension = board.extension = Extension()
    extension.bus = Bus
    board.printer, board.reactor = printer, FakeReactor()
    board.report_time, board.read_time = 5., None
    board.min_temp, board.max_temp = 0., 100.
    board.setup_callback(lambda t, temp: setattr(sensor, 'temp', temp))
    sensor.sensor = board
    check(at(4000.)[0] == "ok" and guard.reading_age is None,
          "before the first reading")
    board._sample(4000.)
    check(at(4001.)[0] == "ok" and guard.temperature == 38., "38C")
    heaters['heater_bed'].set_temp(100.)
    check(at(4301.) == ("critical", 1., 0.), "the board is gone: %s"
          % (guard.state,))
    extension.status_time, extension.status = 4302., {'temperature': 68.}
    heaters['heater_bed'].set_temp(100.)
    check(at(4302.) == ("critical", 1., 0.) and guard.temperature is None,
          "a new time with an old temperature: %s" % (guard.state,))
    board._sample(4305.)
    check(at(4305.)[0] == "critical" and guard.temperature == 68.,
          "68C: %s" % (guard.state,))
    extension.status_time, extension.status = 4310., {'temperature': 50.}
    board._sample(4310.)
    check(at(4310.)[0] == "ok", "50C: %s" % (guard.state,))
    # A sensor that does not know when it read is as it was
    sensor.sensor = object()
    check(at(99999.)[0] == "ok" and guard.reading_age is None,
          "a sensor without times: %s" % (guard.state,))

# A print that a host streams line by line (#223): print_stats says
# "standby" for it, the tool changer knows of it.  CANCEL_PRINT is that of
# [pause_resume], which tells the host.
class FakeStatus:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return dict(self.status)

class FakeGcodeIO:
    bytes_read = moves_read = 0
    is_processing_data = False

class FakeGcmd:
    def __init__(self, gcode):
        self.gcode = gcode
    def respond_info(self, msg):
        self.gcode.said.append(msg)

def host_machine(changer=True, command=True):
    printer = FakePrinter()
    gcode = printer.objects['gcode']
    printer.objects.update({
        'idle_timeout': FakeStatus(state="Ready"),
        'gcode_io': FakeGcodeIO()})
    resume = object.__new__(pause_resume.PauseResume)
    resume.clear_asked = False
    resume.printer = printer
    resume.gcode, resume.v_sd = gcode, None
    resume.is_paused = resume.sd_paused = resume.pause_command_sent = False
    resume.pause_count, resume.print_tool = 0, (None, None)
    resume.in_bin = False
    printer.objects['pause_resume'] = resume
    tc = None
    if changer:
        tc = object.__new__(indx_toolchanger.IndxToolchanger)
        tc.printer, tc.reactor = printer, FakeReactor()
        tc.calibrating = None
        tc._init_stream()
        printer.objects['indx_toolchanger'] = tc
    if command:
        gcode.ready_gcode_handlers = {'CANCEL_PRINT': None}
    run = gcode.run_script_from_command
    def run_script(script):
        if script == "CANCEL_PRINT":
            gcode.ran.append(script)
            resume.cmd_CANCEL_PRINT(FakeGcmd(gcode))
            return
        run(script)
    gcode.run_script_from_command = run_script
    guard = chamber_protection.ChamberProtection(FakeConfig(printer))
    guard._handle_connect()
    return printer, guard, tc

def test_host_print():
    printer, guard, tc = host_machine()
    gcode, resume = printer.objects['gcode'], printer.objects['pause_resume']
    idle, nozzle = (printer.objects['idle_timeout'],
                    printer.objects['heaters'].heaters['extruder'])
    gcode_io = printer.objects['gcode_io']
    sensor = printer.objects['temperature_sensor chamber']
    def step(temp):
        sensor.temp = temp
        guard._step(0.)
    def stream(on):
        # (what the last check of the stream saw)
        if on and tc.from_host is None:
            tc._start_host_print(False)
        idle.status['state'] = "Printing" if on else "Ready"
    def cancels():
        return (gcode.ran.count("CANCEL_PRINT"),
                gcode.said.count("action:cancel"))
    # A host that streams: told to stop once, the heaters off at once
    stream(True)
    nozzle.set_temp(220.)
    step(67.)
    check(guard.state == "critical" and nozzle.target == 0.
          and cancels() == (1, 1)
          and "the print is stopped" in gcode.said[-2],
          "a print of a host in a critical chamber: target %s, %s, %s"
          % (nozzle.target, cancels(), gcode.said))
    # ... and not again every second while it goes on; a heater that it
    # sets is turned off again
    for i in range(5):
        nozzle.set_temp(220.)
        step(67.)
    check(cancels() == (1, 1) and nozzle.target == 0.
          and "that was turned on is off again" in gcode.said[-1],
          "a host that goes on: %s, target %s" % (cancels(), nozzle.target))
    # A print that it starts after that one is told as well
    stream(False)
    step(67.)
    stream(True)
    step(67.)
    check(cancels() == (2, 2), "the next print of the host: %s"
          % (cancels(),))
    stream(False)
    step(50.)
    check(guard.state == "ok", "cool again: %s" % (guard.state,))
    # A stream that starts while the chamber is critical: g-code that
    # arrived since the tool changer last looked counts at once
    step(67.)
    check(cancels() == (2, 2), "critical without a print: %s"
          % (cancels(),))
    idle.status['state'] = "Printing"
    gcode_io.bytes_read += 400
    gcode_io.moves_read += 100
    step(67.)
    check(cancels() == (3, 3), "a stream that starts in a critical"
          " chamber: %s" % (cancels(),))
    step(67.)
    check(cancels() == (3, 3), "... once: %s" % (cancels(),))
    # (the print is over: the host stops, and the checks of the tool
    # changer see the printer idle with its heaters off)
    stream(False)
    for i in range(2):
        tc._check_stream()
    check(tc.print_job.state == "none", "the host's print is not over")
    step(50.)
    # A paused print of a host: told to stop, and the pause is over
    resume.is_paused = True
    step(67.)
    check(cancels() == (4, 4) and not resume.is_paused,
          "a paused print of a host: %s, paused %s"
          % (cancels(), resume.is_paused))
    step(50.)
    # Commands of a console (not the stream of a host) are no print
    idle.status['state'] = "Printing"
    step(67.)
    step(67.)
    check(cancels() == (4, 4), "a console command: %s" % (cancels(),))
    # ... also beside an idle host that polls (M105), one of whose polls
    # waits for the mutex behind the console command (#257), and a jog
    # later in the same critical spell
    gcode_io.bytes_read += 5
    gcode_io.is_processing_data = True
    step(67.)
    gcode_io.is_processing_data = False
    idle.status['state'] = "Ready"
    tc._check_stream()
    step(67.)
    idle.status['state'] = "Printing"
    gcode_io.bytes_read += 5
    step(67.)
    check(cancels() == (4, 4), "a console command beside a host that"
          " polls: %s" % (cancels(),))
    idle.status['state'] = "Ready"
    step(50.)
    # A print of a file is as it was: CANCEL_PRINT, and directly where
    # that leaves it running
    stats, sdcard = printer.objects['print_stats'], printer.objects[
        'virtual_sdcard']
    stats.state = "printing"
    step(67.)
    check(stats.state == "cancelled" and sdcard.cancels == 1
          and cancels() == (5, 5),
          "a print of a file: '%s', %d direct, %s"
          % (stats.state, sdcard.cancels, cancels()))
    step(50.)
    # Without CANCEL_PRINT the host is told directly
    printer, guard, tc = host_machine(command=False)
    gcode, idle = printer.objects['gcode'], printer.objects['idle_timeout']
    sensor = printer.objects['temperature_sensor chamber']
    tc._start_host_print(False)
    idle.status['state'] = "Printing"
    for i in range(3):
        sensor.temp = 67.
        guard._step(0.)
    check(gcode.said.count("action:cancel") == 1
          and "CANCEL_PRINT" not in gcode.ran,
          "no CANCEL_PRINT: %s, ran %s" % (gcode.said, gcode.ran))
    # Without a tool changer nothing knows of the host's print
    printer, guard, tc = host_machine(changer=False)
    gcode, idle = printer.objects['gcode'], printer.objects['idle_timeout']
    sensor = printer.objects['temperature_sensor chamber']
    idle.status['state'] = "Printing"
    printer.objects['gcode_io'].moves_read = 100
    sensor.temp = 67.
    guard._step(0.)
    check("CANCEL_PRINT" not in gcode.ran
          and "action:cancel" not in gcode.said,
          "without a tool changer: ran %s" % (gcode.ran,))

# HOST_PRINT of a host, as its own scripts send it
class FakeStateGcmd(FakeGcmd):
    def __init__(self, gcode, state):
        FakeGcmd.__init__(self, gcode)
        self.state = state
    def get(self, name, default=None):
        return self.state
    def get_float(self, name, default=None, minval=None):
        return default

# Two prints of a host, one right after the other, in one critical spell
# (#272): the second is told to stop as well, and each of them once
def test_host_jobs():
    printer, guard, tc = host_machine()
    gcode, idle = printer.objects['gcode'], printer.objects['idle_timeout']
    sensor = printer.objects['temperature_sensor chamber']
    def host_print(state):
        tc.cmd_HOST_PRINT(FakeStateGcmd(gcode, state))
    def step():
        sensor.temp = 67.
        guard._step(0.)
    host_print('start')
    idle.status['state'] = "Printing"
    step()
    check(gcode.said.count("action:cancel") == 1, "the first print: %s"
          % (gcode.said,))
    step()
    # (the end of one and the start of the next between two checks)
    host_print('end')
    host_print('start')
    for i in range(3):
        step()
    check(tc.host_prints == 2 and gcode.said.count("action:cancel") == 2,
          "the next print of the host, in the same second: %d prints, %s"
          % (tc.host_prints, gcode.said))

# A host that hands its print to the SD card (OctoPrint's Print from SD)
# in a critical chamber: that print is told to stop once.  What is left
# of the host's print after the file, until its HOST_PRINT STATE=end, is
# no other print; the next print of the host is.
def test_host_handoff():
    printer, guard, tc = host_machine()
    gcode, idle = printer.objects['gcode'], printer.objects['idle_timeout']
    stats = printer.objects['print_stats']
    sensor = printer.objects['temperature_sensor chamber']
    def host_print(state):
        tc.cmd_HOST_PRINT(FakeStateGcmd(gcode, state))
    def step(temp=67.):
        sensor.temp = temp
        guard._step(0.)
    def cancels():
        return gcode.ran.count("CANCEL_PRINT")
    host_print('start')
    stats.start()
    idle.status['state'] = "Printing"
    step()
    check(cancels() == 1 and stats.state == "cancelled",
          "the file of the hand-off: %d, '%s'" % (cancels(), stats.state))
    # (the host's cancel script comes later)
    idle.status['state'] = "Ready"
    for i in range(5):
        step()
    check(cancels() == 1 and tc.print_job.number == 2,
          "after the file of the hand-off: %d, job %d"
          % (cancels(), tc.print_job.number))
    host_print('end')
    step(50.)
    # ... the same with a file that ended before the chamber was critical
    host_print('start')
    stats.start()
    step(50.)
    stats.state = "complete"
    for i in range(3):
        step()
    check(cancels() == 1, "after a file that ended: %d" % (cancels(),))
    host_print('end')
    # The next print of the host is another print
    host_print('start')
    step()
    check(cancels() == 2, "the next print of the host: %d" % (cancels(),))

def run_all():
    main()
    print("ok   the fans and the heaters")
    test_host_print()
    print("ok   a print of a host")
    test_host_jobs()
    print("ok   two prints of a host in one critical spell")
    test_host_handoff()
    print("ok   a host's print handed to the SD card")
    print("PASSED")

if __name__ == "__main__":
    run_all()
