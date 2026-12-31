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
# And the temperature that it goes by, with the sensor of the extension
# board and [chamber_cooling] as they run: a thermistor that is unplugged
# or broken, and the correction for a hot bed.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import (chamber_cooling, chamber_protection, indx_toolchanger,
                    pause_resume, stock_extension, temperature_sensor)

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
    board.start_time = None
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
        tc.unknown_nozzle, tc.notice = False, None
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

# The thermistor of the chamber on the extension board, with the code as
# it runs: the registers of the board's status, the sensor of the board,
# [temperature_sensor chamber], [chamber_protection] and [chamber_cooling],
# and one clock for the timers of all of them
class BoardReactor(FakeReactor):
    NOW = 0.
    def __init__(self):
        self.now, self.tick = 100., None
    def monotonic(self):
        return self.now
    def register_timer(self, callback, waketime=None):
        return callback
    def update_timer(self, timer, waketime):
        pass
    # (the timers run while a command waits)
    def pause(self, waketime):
        while self.now < waketime:
            self.tick()
        return self.now

# The board answers every request.  Its register has tenths of a degree,
# and 0 for a thermistor that is not there
class BoardExtension:
    class bus:
        class mcu:
            estimated_print_time = staticmethod(lambda eventtime: eventtime)
    def __init__(self, reactor, temp):
        self.reactor = reactor
        self.regs = [0] * stock_extension.STATUS_REGS
        self.status = self.status_time = None
        self.set_temperature(temp)
    def set_temperature(self, temp):
        self.regs[3] = int(temp * 10. + .5)
    def poll_status(self, max_age):
        self.status = stock_extension.decode_status(self.regs)
        self.status_time = self.reactor.monotonic()
        return self.status

class BoardHeaters(FakeHeaters):
    def setup_sensor(self, config):
        return config.board
    def register_sensor(self, config, sensor):
        pass

# (the bed as it is, beside the heater with its target)
class FakeBed:
    def __init__(self):
        self.temp = 25.
    def get_status(self, eventtime):
        return {'temperature': self.temp}

class BoardSdcard(FakeSdcard):
    def is_on_error_running(self):
        return False

class CommandError(Exception):
    pass

class BoardPrinter(FakePrinter):
    command_error = CommandError
    def __init__(self):
        FakePrinter.__init__(self)
        self.reactor = BoardReactor()
        self.shutdowns = []
        self.objects.update({'heaters': BoardHeaters(),
                             'virtual_sdcard': BoardSdcard(self),
                             'heater_bed': FakeBed()})
    def get_reactor(self):
        return self.reactor
    def get_start_args(self):
        return {}
    def invoke_shutdown(self, msg):
        self.shutdowns.append(msg)

class BoardConfig(FakeConfig):
    def __init__(self, printer, name, **options):
        FakeConfig.__init__(self, printer)
        self.name, self.options = name, options
    def get_name(self):
        return self.name
    def getlist(self, option):
        return self.options[option]
    def getfloat(self, option, default=None, **kwargs):
        return self.options.get(option, default)
    getboolean = getfloat

class ParamGcmd(FakeGcmd):
    def __init__(self, gcode, **params):
        FakeGcmd.__init__(self, gcode)
        self.params = params
    def get_float(self, name, default=None, **kwargs):
        return self.params.get(name, default)

class BoardMachine:
    def __init__(self, temp, cooling=True, **cooling_options):
        self.printer = printer = BoardPrinter()
        self.reactor = reactor = printer.reactor
        reactor.tick = self.tick
        self.extension = BoardExtension(reactor, temp)
        config = BoardConfig(printer, "temperature_sensor chamber")
        self.board = config.board = stock_extension.ExtensionTemperature(
            config, self.extension)
        self.sensor = temperature_sensor.PrinterSensorGeneric(config)
        printer.objects['temperature_sensor chamber'] = self.sensor
        self.guard = chamber_protection.ChamberProtection(BoardConfig(
            printer, "chamber_protection",
            fans=["fan_generic chamber_fans", "fan_generic filtration_fan"]))
        printer.objects['chamber_protection'] = self.guard
        self.cooling = None
        if cooling:
            self.cooling = chamber_cooling.ChamberCooling(BoardConfig(
                printer, "chamber_cooling", fans=["fan_generic chamber_fans"],
                **cooling_options))
            printer.objects['chamber_cooling'] = self.cooling
        # (klippy connects and is ready: the board is asked at once)
        for section in (self.guard, self.cooling):
            if section is not None:
                section._handle_connect()
        self.board._handle_ready()
        self.board._sample(reactor.now)
        self.gcode = printer.objects['gcode']
        self.said = self.gcode.said
        self.fans = printer.objects['fan_generic chamber_fans'].fan
        self.bed = printer.objects['heater_bed']
        self.bed_heater = printer.objects['heaters'].heaters['heater_bed']
    # A second: the board is asked every five, the sections look each one
    def tick(self):
        now = self.reactor.now = self.reactor.now + 1.
        if not now % 5.:
            self.board._sample(now)
        for section in (self.guard, self.cooling):
            if section is not None:
                section._step(now)
    def run(self, seconds):
        for i in range(int(seconds)):
            self.tick()
    def gcmd(self, **params):
        return ParamGcmd(self.gcode, **params)
    # What a status command says
    def status(self, section):
        if section is self.guard:
            section.cmd_CHAMBER_PROTECTION_STATUS(self.gcmd())
        else:
            section.cmd_CHAMBER_COOLING_STATUS(self.gcmd())
        return self.said.pop()

# (#554) A thermistor that is unplugged or broken: the board answers, and
# says 0.  That is no temperature of the chamber, and no "not yet" either:
# the chamber counts as one that is not read, as with a board that does not
# answer.  Klippy goes on, and says what there is.
def test_no_thermistor():
    # Not there when klippy starts
    m = BoardMachine(0.)
    guard, cooling, said = m.guard, m.cooling, m.said
    m.bed_heater.set_temp(110.)
    cooling.cmd_M141(m.gcmd(S=20.))
    m.run(60)
    check(guard.state == "ok" and guard.temperature is None and not said
          and cooling.temperature is None,
          "no thermistor, the first minute: %s, %s, %s, %s"
          % (guard.state, guard.temperature, cooling.temperature, said))
    m.run(1)
    check(guard.state == "overheating" and m.fans.power == 1.
          and guard.temperature is None and len(said) == 1
          and "sensor has given no reading for 61 seconds" in said[-1]
          and "chamber: no reading for 61s, overheating" in m.status(guard)
          and m.bed_heater.target == 110.,
          "no thermistor from the start, after 61 s: %s, fans %s, '%s', %s"
          % (guard.state, m.fans.power, m.status(guard), said))
    check("chamber: no reading, target 20C, fans held at full power"
          in m.status(cooling), "the status of the cooling without a"
          " thermistor: %s" % (m.status(cooling),))
    m.run(239)
    check(guard.state == "overheating" and m.bed_heater.target == 110.
          and len(said) == 1, "after 300 s: %s, %s" % (guard.state, said))
    m.run(1)
    check(guard.state == "critical" and m.bed_heater.target == 0.
          and "no reading for 301 seconds" in said[-1]
          and "That's critical: the heaters are off" in said[-1],
          "no thermistor from the start, after 301 s: %s, bed target %s, %s"
          % (guard.state, m.bed_heater.target, said))
    m.bed_heater.set_temp(110.)
    m.run(1)
    check(m.bed_heater.target == 0.
          and "still critical (no reading)" in said[-1],
          "a heater that is set without a thermistor: %s, %s"
          % (m.bed_heater.target, said[-1]))
    # M191 waits for no temperature that nothing reads
    start = m.reactor.now
    cooling.cmd_M191(m.gcmd(S=40.))
    check(m.reactor.now - start <= 1., "M191 S40 without a thermistor waited"
          " %.0f s: %s" % (m.reactor.now - start, said[-1]))
    check(not m.printer.shutdowns, "klippy was shut down: %s"
          % (m.printer.shutdowns,))
    # Plugged in: the reading decides again
    m.extension.set_temperature(30.)
    m.run(5)
    check(guard.state == "ok" and guard.temperature == 30.
          and cooling.temperature == 30. and "is back at 30C" in said[-1],
          "a thermistor that is plugged in: %s, %s, %s"
          % (guard.state, guard.temperature, said[-1]))
    # ... and an M191 that began before the chamber was critical ends
    # when it is
    m = BoardMachine(0.)
    m.run(10)
    start = m.reactor.now
    m.cooling.cmd_M191(m.gcmd(S=40.))
    check(m.reactor.now - start <= 300. and m.guard.state == "critical",
          "M191 S40 without a thermistor, begun after 10 s, waited %.0f s:"
          " %s, %s" % (m.reactor.now - start, m.guard.state, m.said[-1:]))
    # A wire that breaks later, under the fans of M141
    m = BoardMachine(45.)
    guard, cooling, said = m.guard, m.cooling, m.said
    m.bed_heater.set_temp(110.)
    cooling.cmd_M141(m.gcmd(S=40.))
    m.run(120)
    check(guard.state == "ok" and guard.temperature == 45.
          and abs(m.fans.power - 0.4) < 0.01 and not said,
          "a chamber of 45C with a target of 40C: %s, %s, fans %s"
          % (guard.state, guard.temperature, m.fans.power))
    # (the last reading stands for a minute, as with a board that does
    # not answer; nothing is regulated by a 0)
    m.extension.set_temperature(0.)
    m.run(30)
    check(guard.state == "ok" and guard.temperature == 45.
          and cooling.temperature is None and not said
          and abs(m.fans.power - 0.4) < 0.01
          and "chamber: no reading, target 40C" in m.status(cooling),
          "a thermistor that broke, after 30 s: %s, %s and %s, fans %s, '%s'"
          % (guard.state, guard.temperature, cooling.temperature,
             m.fans.power, m.status(cooling)))
    m.run(31)
    check(guard.state == "overheating" and m.fans.power == 1.
          and guard.temperature is None
          and "sensor has given no reading for 61 seconds" in said[-1]
          and "chamber: no reading for 61s, overheating" in m.status(guard)
          and "fans held at full power" in m.status(cooling)
          and m.bed_heater.target == 110.,
          "a thermistor that broke, after 61 s: %s, fans %s, %s, '%s', '%s'"
          % (guard.state, m.fans.power, said, m.status(guard),
             m.status(cooling)))
    m.run(240)
    check(guard.state == "critical" and m.bed_heater.target == 0.
          and not m.printer.shutdowns,
          "a thermistor that broke, after 301 s: %s, bed target %s"
          % (guard.state, m.bed_heater.target))
    # ... and in a chamber that is too hot: the 0 does not release the fans
    m = BoardMachine(61.)
    m.run(10)
    check(m.guard.state == "overheating" and m.fans.power == 1., "61C: %s"
          % (m.guard.state,))
    m.extension.set_temperature(0.)
    m.run(30)
    check(m.guard.state == "overheating" and m.fans.power == 1.
          and len(m.said) == 1,
          "a thermistor that broke in a hot chamber: %s, fans %s, %s"
          % (m.guard.state, m.fans.power, m.said))
    # What the board says of itself
    class Bus:
        runtime_user = None
    class Gcmd:
        said = None
        def respond_info(self, msg):
            self.said = msg
    board = object.__new__(stock_extension.StockExtension)
    board.bus, board.state, board.head_power = Bus(), "ready", True
    board.have_status, board.status_from_start = True, False
    board.written_outputs = board.outputs = [0] * stock_extension.OUTPUT_COUNT
    board.outputs_unknown, board.output_error = False, None
    board.sensor_firmware, board.boot_info = None, {}
    board._describe_bus = lambda: []
    for temp, want in ((31.5, "now: 31.5C, fans"),
                       (0., "now: no temperature (is the thermistor plugged"
                            " in?), fans")):
        regs = [0] * stock_extension.STATUS_REGS
        regs[3] = int(temp * 10. + .5)
        board.status = stock_extension.decode_status(regs)
        board.read_status = lambda: board.status
        gcmd = Gcmd()
        board.cmd_STOCK_EXTENSION_STATUS(gcmd)
        check(want in gcmd.said, "STOCK_EXTENSION_STATUS with %.1f in the"
              " register: %s" % (temp, gcmd.said))

# (#570) Under a hot bed the chamber is warmer than its thermistor, which
# is low in it, reads: Prusa's firmware goes by a corrected temperature,
# for its fans and for its protection.  [chamber_protection] goes by the
# one that [chamber_cooling] has, with its options.
def test_hot_bed():
    # The readings of the thermistor from which the chamber counts as
    # overheating and as critical
    def limits(m, bed):
        m.bed.temp = bed
        first = {}
        for tenths in range(500, 661):
            m.extension.set_temperature(tenths / 10.)
            m.run(5)
            first.setdefault(m.guard.state, tenths / 10.)
        return first.get("overheating"), first.get("critical")
    # ... and by the correction
    def corrected_limits(bed, **numbers):
        return tuple([
            min([tenths / 10. for tenths in range(500, 661)
                 if chamber_cooling.corrected_temperature(
                         tenths * .1, bed, **numbers) >= limit])
            for limit in (60., 65.)])
    check(corrected_limits(110.) == (57., 62.1)
          and corrected_limits(100.) == (57.6, 62.7)
          and corrected_limits(60.) == (60., 65.),
          "the correction of [chamber_cooling]: %s, %s, %s"
          % (corrected_limits(110.), corrected_limits(100.),
             corrected_limits(60.)))
    for what, bed, want, options in (
            ("", 110., (57., 62.1), {}), ("", 100., (57.6, 62.7), {}),
            ("", 60., (60., 65.), {}),
            # (as on a printer for which Prusa has another number)
            (", correction_gain: 12", 110.,
             corrected_limits(110., gain=12.), {'correction_gain': 12.}),
            (", bed_correction: False", 110., (60., 65.),
             {'bed_correction': False}),
            # (Prusa's numbers for a Core One)
            (", no [chamber_cooling]", 110., (57., 62.1),
             {'cooling': False})):
        m = BoardMachine(50., **options)
        got = limits(m, bed)
        check(got == want, "a bed of %.0fC%s: overheating and critical from a"
              " thermistor reading of %s, not of %s" % (bed, what, got, want))
    # One point, as the two sections tell it
    m = BoardMachine(63.)
    m.bed.temp = 110.
    m.bed_heater.set_temp(110.)
    m.run(10)
    both = "chamber: 65.9C (the thermistor reads 63.0C)"
    check(m.guard.state == "critical" and m.bed_heater.target == 0.
          and m.guard.temperature == m.cooling.temperature
          and both + ", critical" in m.status(m.guard)
          and both + ", target" in m.status(m.cooling)
          and "chamber is at 66C (the thermistor reads 63C)" in m.said[0],
          "63C under a bed of 110C: %s, bed target %s\n%s\n%s\n%s"
          % (m.guard.state, m.bed_heater.target, m.status(m.guard),
             m.status(m.cooling), m.said))

def run_all():
    main()
    print("ok   the fans and the heaters")
    test_host_print()
    print("ok   a print of a host")
    test_host_jobs()
    print("ok   two prints of a host in one critical spell")
    test_host_handoff()
    print("ok   a host's print handed to the SD card")
    test_no_thermistor()
    print("ok   a thermistor that is unplugged or broken")
    test_hot_bed()
    print("ok   the temperature that counts under a hot bed")
    print("PASSED")

if __name__ == "__main__":
    run_all()
