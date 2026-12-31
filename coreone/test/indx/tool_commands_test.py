#!/usr/bin/env python3
# Commands of the INDX modules that a file or a button sends, where they
# have nothing to do, nothing to do it with, or fail half way: M109 R0,
# G427 without a tool offset sensor, INDX_CLEAN_NOZZLE FOR_PROBING=1;
# INDX_CLEAN_TOOLS and M870 in a print or while somebody may have a hand
# at the tools; a vent whose tool the printer does not have;
# SET_INDX_HEAD_LED and INDX_CLEANER_CALIBRATE with a value
# that is out of range; G27 W3 with the angle of a slicer that wants no
# ramp (klippy/extras/indx_toolchanger.py,
# indx_tool_offset.py, indx_nozzle_cleaner.py, indx_chamber_vent.py,
# indx_head.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import threading
import configfile
import gcode as klippy_gcode
from extras import indx_toolchanger, indx_tool_offset, indx_nozzle_cleaner
from extras import indx_head, indx_chamber_vent

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class StillWaiting(Exception):
    pass

# A nozzle that follows its target by 5C a second, in a room of 25C
class FakeHeater:
    min_temp = 0.
    def __init__(self, temp=25., target=0.):
        self.temp, self.target = temp, target
        self.targets = []
    def get_temp(self, eventtime):
        return self.temp, self.target
    def step(self):
        goal = max(25., self.target)
        self.temp += max(-5., min(5., goal - self.temp))

class FakeReactor:
    def __init__(self, heater):
        self.now, self.heater = 0., heater
    def monotonic(self):
        return self.now
    def pause(self, waketime):
        self.now = max(waketime, self.now + 1.)
        self.heater.step()
        if self.now > 3600.:
            raise StillWaiting()
        return self.now

class FakeHeaters:
    def set_temperature(self, heater, temp, wait=False):
        heater.target = temp
        heater.targets.append(temp)

class FakePrinter:
    command_error = CommandError
    def __init__(self):
        self.objects = {'heaters': FakeHeaters()}
        self.shutdown = False
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def get_start_args(self):
        return {}
    def is_shutdown(self):
        return self.shutdown
    def send_event(self, event, *params):
        pass

class FakeGcmd:
    error = CommandError
    def __init__(self, **params):
        self.params = params
    def get(self, name, default=None):
        return self.params.get(name, default)
    def get_float(self, name, default=None, **limits):
        value = self.params.get(name, default)
        return None if value is None else float(value)
    def get_int(self, name, default=None, **limits):
        value = self.params.get(name, default)
        return None if value is None else int(value)

def test_m109():
    def wait(heater, **params):
        obj = object.__new__(indx_toolchanger.IndxToolchanger)
        obj.printer, obj.reactor = FakePrinter(), FakeReactor(heater)
        obj.heater, obj.tool, obj.tool_count = heater, 2, 8
        obj.tool_mapping, obj.targets = None, [0.] * 8
        class Head:
            def get_max_target_temp(self):
                return 290.
        obj.head = Head()
        try:
            obj.cmd_M109(FakeGcmd(**params))
        except StillWaiting:
            return None, obj.targets
        return obj.reactor.now, obj.targets
    # R0: off, and on with it - cold or hot
    for temp in (25., 215.):
        heater = FakeHeater(temp, 215.)
        took, targets = wait(heater, R=0)
        check(took == 0. and heater.target == 0. and targets[2] == 0.,
              "M109 R0 at %.0fC took %s, target %s" % (temp, took,
                                                       heater.target))
    # Down to a temperature, and up to it
    for temp in (215., 25.):
        heater = FakeHeater(temp, 215.)
        took, targets = wait(heater, R=150)
        check(took and abs(heater.temp - 150.) <= 5. and targets[2] == 150.,
              "M109 R150 from %.0fC took %s, at %.0fC" % (temp, took,
                                                          heater.temp))
    # A tool in its dock: its target, and no wait
    for target in (0., 150.):
        heater = FakeHeater(215., 215.)
        took, targets = wait(heater, R=target, T=1)
        check(took == 0. and heater.target == 215. and targets[1] == target,
              "M109 R%.0f for a tool in its dock: %s, %s"
              % (target, took, targets))

def test_g427():
    def axes(sensor, command, **params):
        obj = object.__new__(indx_tool_offset.IndxToolOffset)
        class Changer:
            tool_count = 8
            docks = [(0., 0.)] * 3 + [None] * 5
        obj.printer, obj.changer, obj.sensor = FakePrinter(), Changer(), sensor
        obj.name = "indx_tool_offset"
        obj.measure_z, obj.probe_jitter, obj.probe_samples = True, 0., 1
        obj.closing_check, obj.running = True, False
        got = {}
        real = obj._calibrate
        def calibrate(tools, measure_z, jitter, samples, clean=None,
                      measure_xy=True, closing=False, reference=None):
            got.update(tools=tools, z=measure_z, xy=measure_xy,
                       jitter=jitter, samples=samples, closing=closing)
            if len(tools) < 2 and not measure_xy:
                real(tools, measure_z, jitter, samples, clean, measure_xy,
                     closing, reference)
        obj._calibrate = calibrate
        getattr(obj, "cmd_" + command)(FakeGcmd(**params))
        return got
    for command in ("G427", "INDX_TOOL_OFFSET_CALIBRATE"):
        for sensor in (None, object()):
            got = axes(sensor, command)
            check(got['xy'] == (sensor is not None) and got['z']
                  and got['tools'] == [0, 1, 2], "%s %s a sensor: %s"
                  % (command, "with" if sensor else "without", got))
    got = axes(None, "G427", R=2., P=3)
    check(got['jitter'] == 2. and got['samples'] == 3 and not got['closing'],
          "the parameters of G427: %s" % (got,))
    try:
        axes(None, "G427", TOOLS="1")
        check(False, "one tool and no sensor")
    except CommandError as e:
        check("only Z is left to measure" in str(e), "one tool: %s" % (e,))

ORDER = ['eject_blob', 'purge_clean', 'deep_clean']
def make_clean():
    def clean(before, fails=None, off=None, at=None, filament=None,
              limit=170.):
        heater = FakeHeater(25., before)
        obj = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
        class Changer:
            tool = 1
        changer = obj.changer = Changer()
        changer.heater = heater
        obj.printer, obj.reactor = FakePrinter(), FakeReactor(heater)
        obj.probing_temp_limit, obj.default_cleaning_temp = limit, 220.
        obj.soft_temp_min = 170.
        obj.purge_position_callback = None
        obj._check_homed = obj._approach = lambda: None
        obj._filament_params = lambda tool: filament
        ran, fan, left = [], [0.3], []
        def leave():
            if off == 'leave':
                heater.target = 0.
            if fails == 'leave':
                raise CommandError("leave failed")
            left.append(1)
        obj._leave = leave
        # (what happens while the nozzle cools down for probing)
        if at is not None:
            pause = obj.reactor.pause
            def pause_at(waketime):
                if ran[-1:] == ['deep_clean']:
                    at(obj, heater)
                return pause(waketime)
            obj.reactor.pause = pause_at
        def set_fan(speed):
            previous, fan[0] = fan[0], speed
            return previous
        obj._set_fan = set_fan
        def run_sequence(name):
            ran.append(name)
            if name == off:
                heater.target = 0.
            if name == fails:
                raise CommandError("%s failed" % (name,))
        obj.run_sequence = run_sequence
        error = None
        try:
            obj.prepare_for_probing(1)
        except CommandError as e:
            error = str(e)
        return error, ran, heater, fan[0], left
    return clean

def test_clean_for_probing():
    clean = make_clean()
    for before in (0., 150.):
        error, ran, heater, fan, left = clean(before)
        check(error is None and ran == ORDER and heater.target == 170.
              and max(heater.targets) == 220. and heater.temp <= 173.
              and fan == 0.3 and left,
              "a cleaning: %s, ran %s, targets %s, fan %s"
              % (error, ran, heater.targets, fan))
        # One that fails leaves no temperature of its own behind
        for fails in ORDER:
            error, ran, heater, fan, left = clean(before, fails=fails)
            check(error == fails + " failed" and ran[-1] == fails
                  and heater.target == before and fan == 0.3 and not left,
                  "%s failed: %s, target %s (was %s), fan %s"
                  % (fails, error, heater.target, before, fan))
        # A heater that something else has turned off is not turned on
        for fails in (None, 'purge_clean', 'deep_clean'):
            for off in ('purge_clean', 'deep_clean'):
                if fails is not None and fails != off:
                    continue
                error, ran, heater, fan, left = clean(before, fails, off)
                check(error is not None and heater.target == 0.
                      and ran[-1] == off and fan == 0.3 and not left,
                      "turned off in %s: %s, target %s, fan %s"
                      % (off, error, heater.target, fan))

# ... and the last part of it: down to the temperature for probing, and
# out of the cleaner
def test_clean_for_probing_end():
    clean = make_clean()
    def fail(obj, heater):
        raise CommandError("wait failed")
    def turn_off(obj, heater):
        heater.target = 0.
    def shut_down(obj, heater):
        obj.printer.shutdown = True
        raise CommandError("wait failed")
    def abort(obj, heater):
        # (as SoftCancel does it)
        class SoftCancel:
            aborting = True
        obj.printer.objects['soft_cancel'] = SoftCancel()
        heater.target = 0.
    # (wiped hotter than it is probed)
    hot = {'nozzle': 260., 'preheat': 220.}
    LAST = ORDER + ['quick_clean']
    for before in (0., 150.):
        for what, params, error, target, order in (
                ("the way out fails", {'fails': 'leave'}, "leave failed",
                 before, LAST),
                ("the last wipe fails", {'fails': 'quick_clean'},
                 "quick_clean failed", before, LAST),
                ("the wait fails", {'at': fail}, "wait failed", before,
                 ORDER),
                ("turned off, and the way out fails",
                 {'fails': 'leave', 'off': 'leave'}, "leave failed", 0.,
                 LAST),
                ("a shutdown", {'at': shut_down}, "wait failed", 170.,
                 ORDER),
                ("a soft abort", {'at': abort},
                 "Soft abort during heat wait", 0., ORDER)):
            got, ran, heater, fan, left = clean(before, filament=hot,
                                                **params)
            # (after a shutdown nothing is set any more, the fan neither)
            check(got == error and ran == order and heater.target == target
                  and fan == (1. if what == "a shutdown" else 0.3)
                  and not left,
                  "%s: %s, ran %s, target %s (was %s), fan %s"
                  % (what, got, ran, heater.target, before, fan))
        # Nothing turns a heater on again that something else turned off
        got, ran, heater, fan, left = clean(before, at=turn_off,
                                            filament=hot)
        check(got is None and heater.target == 0. and left and ran == LAST,
              "turned off while it cools down: %s, target %s"
              % (got, heater.target))

# The temperatures, and the wipes: a filament is wiped where it is soft,
# and once more when the nozzle has cooled down for probing since
def test_clean_for_probing_temperatures():
    clean = make_clean()
    for what, filament, limit, targets, last_wipe in (
            ("PLA", {'nozzle': 215., 'preheat': 150.}, 150.,
             [215., 170., 150.], True),
            ("ASA", {'nozzle': 260., 'preheat': 170.}, 150.,
             [260., 170., 150.], True),
            ("a filament that prints at 160C",
             {'nozzle': 160., 'preheat': 150.}, 150., [160., 160., 150.],
             True),
            ("PC, probed as hot as it is wiped",
             {'nozzle': 275., 'preheat': 170.}, 170., [275., 170., 170.],
             False),
            ("a filament that is not known", None, 150.,
             [220., 150., 150.], False)):
        got, ran, heater, fan, left = clean(0., filament=filament,
                                            limit=limit)
        check(got is None and heater.targets == targets and left
              and ran == ORDER + (['quick_clean'] if last_wipe else [])
              and heater.temp <= targets[-1] + 3. and fan == 0.3,
              "%s: %s, targets %s, ran %s, at %.0fC, fan %s"
              % (what, got, heater.targets, ran, heater.temp, fan))
    temps = indx_nozzle_cleaner.cleaner_temperatures
    check(temps(215., 150., 150.) == (150., 150.)
          and temps(215., 150., 150., 170.) == (170., 150.)
          and temps(260., 170., 150., 170.) == (170., 150.)
          and temps(160., 150., 150., 170.) == (160., 150.),
          "the temperatures of a cleaning")

# INDX_DOCK_CALIBRATE is refused in a print and in a pause of one, of a
# file or of a host (#189): it would park the tool and turn the motors off.
# Also in one of a host that began since the last check of its stream
# (moves: what came since then, #299).
def test_dock_calibrate_in_print():
    class Status:
        def __init__(self, **status):
            self.status = status
        def get_status(self, eventtime):
            return self.status
    class GcodeIO:
        moves_read = 0
    class Started(Exception):
        pass
    def calibrate(state="standby", paused=False, streamed=False,
                  idle="Ready", moves=0):
        printer = FakePrinter()
        gcode_io = GcodeIO()
        printer.objects.update({
            'print_stats': Status(state=state),
            'pause_resume': Status(is_paused=paused),
            'idle_timeout': Status(state=idle), 'gcode_io': gcode_io})
        tc = indx_toolchanger.IndxToolchanger.__new__(
            indx_toolchanger.IndxToolchanger)
        tc.printer, tc.tool_count = printer, 8
        tc.reactor = FakeReactor(FakeHeater())
        tc._init_stream()
        if streamed:
            # (what the last check of the stream saw)
            tc._start_host_print(False)
        gcode_io.moves_read += moves
        def started():
            raise Started()
        tc._check_usable = started
        try:
            tc.cmd_INDX_DOCK_CALIBRATE(FakeGcmd(DOCK=2))
        except CommandError as e:
            check("print is running or paused" in str(e), "error %s" % (e,))
            # (a pause with no print says how to end it, #262)
            check(("CLEAR_PAUSE" in str(e)) == (paused and state not in (
                "printing", "paused") and not streamed), "error %s" % (e,))
            return False
        except Started:
            return True
        raise SystemExit("FAIL the calibration did nothing")
    check(calibrate(), "a calibration with no print is refused")
    check(calibrate(idle="Printing"), "a calibration right after a move"
          " (no print) is refused")
    # Typed in the terminal of a host, after a G28 or a few moves there;
    # and moves of a print that is over
    for kwargs in ({'moves': 3, 'idle': "Printing"}, {'moves': 22}):
        check(calibrate(**kwargs), "a calibration with no print is refused:"
              " %s" % (kwargs,))
    for kwargs in ({'state': "printing", 'idle': "Printing"},
                   {'state': "paused"}, {'paused': True},
                   {'streamed': True, 'idle': "Printing"},
                   {'moves': 22, 'idle': "Printing"}):
        check(not calibrate(**kwargs),
              "a calibration in a print: %s" % (kwargs,))

# INDX_CLEAN_TOOLS wipes each nozzle hot and leaves the cleaner.  One whose
# nozzle can't be heated - a head that is locked out after a thermal fault -
# or whose wipe fails does not leave the nozzle at the brush, and no heat on
# (#567)
def test_clean_tools_error():
    class Refusing(FakeHeaters):
        def set_temperature(self, heater, temp, wait=False):
            if temp and heater.lockout:
                raise CommandError("The INDX head stopped on a thermal fault")
            FakeHeaters.set_temperature(self, heater, temp, wait)
    def clean(fails=None, lockout=False):
        heater = FakeHeater(25., 0.)
        heater.lockout = lockout
        ran = []
        class Changer:
            tool, targets = None, [0.] * 8
            def _check_usable(self):
                pass
            def _get_dock(self, tool):
                pass
            def _change_tool(self, tool, xy_return=True):
                self.tool = tool
                ran.append("park" if tool is None else "pick %d" % (tool,))
        obj = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
        obj.printer, obj.reactor = FakePrinter(), FakeReactor(heater)
        obj.printer.objects['heaters'] = Refusing()
        obj.name, obj.changer = "cleaner", Changer()
        obj.changer.heater = heater
        obj.default_wipe_temp = 250.
        obj._filament_params = lambda tool: None
        obj._check_homed = lambda: None
        obj._approach = lambda: ran.append("approach")
        obj._leave = lambda: ran.append("leave")
        def run_sequence(name):
            ran.append(name)
            if name == fails:
                raise CommandError("%s failed" % (name,))
        obj.run_sequence = run_sequence
        error = None
        try:
            obj.clean_tools([1, 2])
        except CommandError as e:
            error = str(e)
        return error, ran, heater
    one = ["approach", "enter_cleaner", "deep_clean", "leave"]
    error, ran, heater = clean()
    check(error is None and heater.target == 0.
          and ran == ["pick 1"] + one + ["pick 2"] + one + ["park"],
          "a cleaning of two tools: %s, %s" % (error, ran))
    for what, kwargs, text, done in (
            ("a head that takes no heat", {'lockout': True},
             "thermal fault", ["enter_cleaner"]),
            ("a wipe that fails", {'fails': "deep_clean"},
             "deep_clean failed", ["enter_cleaner", "deep_clean"])):
        error, ran, heater = clean(**kwargs)
        check(error is not None and text in error and heater.target == 0.
              and ran == ["pick 1", "approach"] + done + ["leave"],
              "%s: '%s', and the cleaner did %s"
              % (what, error, ran[2:]))

# INDX_CLEAN_TOOLS is refused in a print and in a pause of one, of a
# file or of a host (#236), before it changes anything: it parks the
# tools cold, and nothing picks the one of the print again.  (moves: what
# a host sent since the last check of its stream, #299)
def test_clean_tools_in_print():
    class Status:
        def __init__(self, **status):
            self.status = status
        def get_status(self, eventtime):
            return self.status
    class GcodeIO:
        moves_read = 0
    class Started(Exception):
        pass
    class Head:
        def get_max_target_temp(self):
            return 290.
    def clean(state="standby", paused=False, streamed=False, idle="Ready",
              moves=0, **params):
        printer = FakePrinter()
        gcode_io = GcodeIO()
        printer.objects.update({
            'print_stats': Status(state=state),
            'pause_resume': Status(is_paused=paused),
            'idle_timeout': Status(state=idle), 'gcode_io': gcode_io})
        heater = FakeHeater(215., 215.)
        tc = object.__new__(indx_toolchanger.IndxToolchanger)
        tc.printer, tc.reactor = printer, FakeReactor(heater)
        tc._init_stream()
        if streamed:
            # (what the last check of the stream saw)
            tc._start_host_print(False)
        gcode_io.moves_read += moves
        tc.tool, tc.tool_count, tc.heater, tc.head = 0, 8, heater, Head()
        tc.targets, tc.calibrating = [215.] + [0.] * 7, None
        obj = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
        obj.printer, obj.reactor, obj.changer = printer, tc.reactor, tc
        def started(tools, temp):
            raise Started()
        obj.clean_tools = started
        try:
            obj.cmd_INDX_CLEAN_TOOLS(FakeGcmd(**params))
        except CommandError as e:
            check("print is running or paused" in str(e), "error %s" % (e,))
            check(tc.tool == 0 and tc.targets[0] == 215.
                  and heater.target == 215. and not heater.targets,
                  "a refused cleaning changed something")
            return False
        except Started:
            return True
        raise SystemExit("FAIL the cleaning did nothing")
    check(clean() and clean(TOOLS="0,1"), "a cleaning with no print is"
          " refused")
    check(clean(idle="Printing"), "a cleaning right after a move (no"
          " print) is refused")
    # Typed in the terminal of a host after a G28 or a few moves that the
    # last check did not see: that is no print (the review of #248)
    check(clean(moves=3, idle="Printing"), "a cleaning that came from"
          " the terminal of a host is refused")
    for kwargs in ({'state': "printing", 'idle': "Printing"},
                   {'state': "paused", 'paused': True}, {'paused': True},
                   {'streamed': True, 'idle': "Printing"},
                   {'moves': 100, 'idle': "Printing", 'streamed': True},
                   {'moves': 22, 'idle': "Printing"},
                   {'state': "paused", 'TOOLS': "0,1"}):
        check(not clean(**kwargs), "a cleaning in a print: %s" % (kwargs,))

# INDX_CLEAN_TOOLS and M870 pick a tool: not while somebody may have a hand
# at one, or at the head (#326).  (M870 of a print moves the vent: nobody
# has a hand there then)
def test_hands_on():
    class Status:
        def __init__(self, **status):
            self.status = status
        def get_status(self, eventtime):
            return self.status
    class GcodeIO:
        moves_read = 0
    class Gcmd(FakeGcmd):
        def get_command_parameters(self):
            return self.params
    def run(command, step="none", calibrating=None, state="standby"):
        printer = FakePrinter()
        printer.objects.update({
            'print_stats': Status(state=state),
            'pause_resume': Status(is_paused=False),
            'idle_timeout': Status(state="Ready"), 'gcode_io': GcodeIO(),
            'gcode_macro COLD_PULL': Status(step=step)})
        tc = object.__new__(indx_toolchanger.IndxToolchanger)
        tc.printer, tc.reactor = printer, FakeReactor(FakeHeater())
        tc._init_stream()
        tc.tool, tc.tool_count, tc.calibrating = 0, 8, calibrating
        class Head:
            def get_max_target_temp(self):
                return 290.
        tc.heater, tc.head = FakeHeater(), Head()
        done = []
        if command == "M870":
            obj = object.__new__(indx_chamber_vent.IndxChamberVent)
            obj.move_vent = done.append
            func, gcmd = obj.cmd_M870, Gcmd(C="")
        else:
            obj = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
            obj.clean_tools = lambda tools, temp: done.append(tools)
            func, gcmd = obj.cmd_INDX_CLEAN_TOOLS, Gcmd(TOOLS="0,1",
                                                        TEMP=200)
        obj.printer, obj.reactor, obj.changer = printer, tc.reactor, tc
        try:
            func(gcmd)
        except CommandError as e:
            check(not done, "%s ran and was refused" % (command,))
            return str(e)
        check(done, "%s did nothing" % (command,))
        return None
    for command in ("INDX_CLEAN_TOOLS", "M870"):
        check(run(command) is None, "%s with nothing that waits" % (command,))
        for step in ("pick", "filament", "dock"):
            error = run(command, step=step)
            check(error and error.startswith(command + ": a cold pull is"
                                                       " waiting")
                  and "_COLD_PULL_ABORT to end it" in error,
                  "%s at '%s' of a cold pull: %s" % (command, step, error))
        error = run(command, calibrating=2)
        check(error and "dock 2 is being calibrated by hand" in error,
              "%s with a hand at a dock: %s" % (command, error))
    check(run("M870", state="printing") is None,
          "M870 of a print is refused")
    # (also in a print: nobody has said that the hand is gone)
    error = run("M870", step="filament", state="printing")
    check(error and error.startswith("M870: a cold pull is waiting"),
          "M870 of a print at a cold pull: %s" % (error,))

# (#375) The lever of the vent is moved with a tool: by M870 and by the
# start and the end of a print (CHAMBER_VENT PRINT, PRINT_END).  None of
# them does that while somebody may have a hand at a tool: at the question
# of a load, a cold pull or a dock, also in a pause with no print, and in
# the filament change of the print itself.
def test_vent_and_hands():
    class Status:
        def __init__(self, **status):
            self.status = status
        def get_status(self, eventtime):
            return self.status
    class GcodeIO:
        moves_read = 0
    class Gcmd(FakeGcmd):
        def get_command_parameters(self):
            return self.params
    class Filaments:
        def known(self, name):
            return True
        def params(self, name):
            return {'chamber_target': {"PLA": 20., "ASA": 55.}[name]}
    COLD_PULL = {'gcode_macro COLD_PULL': Status(step="filament")}
    DONE_CHANGE = Status(step="resuming", job=1, pause=1)
    CHANGE = Status(step="unloaded", job=1, pause=1)
    def vent(state="standby", is_paused=False, calibrating=None, **objects):
        printer = FakePrinter()
        printer.objects.update({
            'print_stats': Status(state=state, job_count=1),
            'pause_resume': Status(is_paused=is_paused, pause_count=1),
            'idle_timeout': Status(state="Ready"), 'gcode_io': GcodeIO(),
            'filaments': Filaments()})
        printer.objects.update(objects)
        tc = object.__new__(indx_toolchanger.IndxToolchanger)
        tc.printer, tc.reactor = printer, FakeReactor(FakeHeater())
        tc._init_stream()
        tc.tool, tc.tool_count, tc.calibrating = 0, 8, calibrating
        obj = object.__new__(indx_chamber_vent.IndxChamberVent)
        obj.printer, obj.reactor, obj.changer = printer, tc.reactor, tc
        obj.control, obj.close_after_print = "automatic", True
        obj.max_open_temp, obj.state, obj.tool = 45., "closed", 3
        obj.moved = []
        def move_vent(state):
            obj.moved.append(state)
            obj.state = state
        obj.move_vent = move_vent
        return obj
    # What each does: (the vent before, the command, where it goes)
    ways = (("closed", "M870 O", lambda v, g: v.cmd_M870(g), {'O': ""},
             "open"),
            ("open", "M870 C", lambda v, g: v.cmd_M870(g), {'C': ""},
             "closed"),
            ("closed", "CHAMBER_VENT PRINT", lambda v, g: v.cmd_CHAMBER_VENT(
                g), {'PRINT': "PLA"}, "open"),
            ("open", "CHAMBER_VENT PRINT", lambda v, g: v.cmd_CHAMBER_VENT(g),
             {'PRINT': "PLA,ASA"}, "closed"),
            ("open", "CHAMBER_VENT PRINT_END",
             lambda v, g: v.cmd_CHAMBER_VENT(g), {'PRINT_END': 1}, "closed"))
    # (what is so, whether somebody may have a hand there)
    places = (
        ({}, None),
        (COLD_PULL, "a cold pull is waiting"),
        ({'calibrating': 2}, "dock 2 is being calibrated by hand"),
        (dict(COLD_PULL, is_paused=True), "a cold pull is waiting"),
        ({'is_paused': True}, None),
        # In a print as well: nobody has said that the hand is gone
        ({'state': "printing"}, None),
        (dict(COLD_PULL, state="printing"), "a cold pull is waiting"),
        (dict(COLD_PULL, state="paused", is_paused=True),
         "a cold pull is waiting"),
        # In its own filament change, until its last moves
        ({'state': "paused", 'is_paused': True,
          'gcode_macro M600': CHANGE}, "the filament change isn't finished"),
        ({'state': "paused", 'gcode_macro M600': CHANGE},
         "the filament change isn't finished"),
        ({'state': "paused", 'is_paused': True,
          'gcode_macro M600': DONE_CHANGE}, None),
        # ... and not in that of a print before this one
        ({'state': "printing", 'gcode_macro M600': Status(
            step="unloaded", job=0, pause=1)}, None))
    for before, name, run, params, to in ways:
        for place, waits in places:
            obj = vent(**place)
            obj.state = before
            what = "%s with %s" % (name, sorted(place))
            gcmd, error = Gcmd(**params), None
            said = []
            gcmd.respond_info = lambda msg, log=True: said.append(msg)
            try:
                run(obj, gcmd)
            except CommandError as e:
                error = str(e)
            if waits is None:
                check(error is None and obj.moved == [to], "%s: %s, moved %s"
                      % (what, error, obj.moved))
                continue
            check(not obj.moved and obj.state == before,
                  "%s moved the lever: %s" % (what, obj.moved))
            # The end of a print goes on with its other steps
            told = " ".join(said) if "PRINT_END" in name else error or ""
            check(waits in told and (error is None) == ("PRINT_END" in name),
                  "%s: %s, said %s" % (what, error, said))
    # How it stands is told, and noted, at any time.  A command with
    # something wrong in it changes nothing, and neither does one that may
    # not move the lever now
    obj = vent(**COLD_PULL)
    for params, state, control in (
            ({}, "closed", "automatic"),
            ({'STATE': "Open"}, "open", "automatic"),
            ({'CONTROL': "Manual"}, "open", "manual"),
            ({'CONTROL': "off", 'STATE': "ajar"}, "open", "manual"),
            ({'CONTROL': "never", 'STATE': "closed"}, "open", "manual"),
            ({'CONTROL': "automatic", 'STATE': "closed", 'PRINT': "PLA"},
             "open", "manual"),
            ({'CONTROL': "automatic", 'PRINT': "PLA"}, "open", "automatic"),
            ({'PRINT': "ASA"}, "open", "automatic"),
            ({'CONTROL': "off", 'PRINT': "ASA"}, "open", "off")):
        gcmd, error = Gcmd(**params), None
        gcmd.respond_info = lambda msg, log=True: None
        try:
            obj.cmd_CHAMBER_VENT(gcmd)
        except CommandError as e:
            error = str(e)
        wrong = params in (
            {'CONTROL': "off", 'STATE': "ajar"},
            {'CONTROL': "never", 'STATE': "closed"}, {'PRINT': "ASA"},
            {'CONTROL': "automatic", 'STATE': "closed", 'PRINT': "PLA"})
        check((obj.state, obj.control) == (state, control) and not obj.moved
              and (error is not None) == wrong, "CHAMBER_VENT %s: %s, %s, %s"
              % (params, obj.state, obj.control, error))

# (#578) The lever of the vent is moved with tool 3, unless the section
# names another one.  A printer with fewer than four tools has no tool 3:
# its section is refused when klippy starts, as one that names that tool
# is - and not taken, to end its first command (at each start of a print)
# with an error that is none of a command, which stops klippy.
def test_vent_tool_count():
    class Changer:
        tool = None
        def __init__(self, count):
            self.tool_count = count
            self.docks = [(x, -29.) for x in
                          indx_toolchanger.DEFAULT_DOCK_X[:count]]
        _get_dock = indx_toolchanger.IndxToolchanger._get_dock
        def _check_usable(self):
            pass
        def get_hands_on(self):
            return None
        # (as far as this goes: the dock of the tool is looked up before)
        def _ensure_xy_homed(self):
            raise CommandError("not homed")
    class Toolhead:
        def wait_moves(self):
            pass
    class Gcode:
        def __init__(self):
            self.commands = {}
        def register_command(self, name, func, desc=None):
            self.commands[name] = func
    class Printer(FakePrinter):
        config_error = configfile.error
        def __init__(self, count):
            FakePrinter.__init__(self)
            self.objects['gcode'] = Gcode()
            self.changer = Changer(count)
        def get_reactor(self):
            return None
        def load_object(self, config, name):
            return self.changer
        def register_event_handler(self, event, callback):
            pass
    class Gcmd(FakeGcmd):
        def get_command_parameters(self):
            return self.params
    # The section as the configuration has it, read as klippy reads it
    def start(count, options=""):
        printer = Printer(count)
        fileconfig = configfile.ConfigFileReader().build_fileconfig(
            "[indx_chamber_vent]\n" + options, "printer.cfg")
        try:
            vent = indx_chamber_vent.load_config(configfile.ConfigWrapper(
                printer, fileconfig, {}, "indx_chamber_vent"))
        except configfile.error as e:
            return None, str(e)
        # (what its first command comes to)
        vent.toolhead = Toolhead()
        try:
            printer.objects['gcode'].commands['M870'](Gcmd(O=""))
        except CommandError as e:
            return vent, "refused: %s" % (e,)
        except Exception as e:
            return vent, "%s: %s" % (type(e).__name__, e)
        return vent, "done"
    for count in (8, 4):
        vent, result = start(count)
        check(vent is not None and vent.tool == 3
              and result == "refused: not homed",
              "a vent without 'tool' on a printer with %d tools: %s"
              % (count, result))
    for count in (3, 2, 1):
        vent, result = start(count)
        check(vent is None and "tool 3" in result
              and "last tool is %d" % (count - 1,) in result,
              "a vent without 'tool' on a printer with %d tools: %s"
              % (count, "refused at the start: %s" % (result,) if vent is None
                 else "taken at the start, with tool %d; M870 O then: %s"
                 % (vent.tool, result)))
    vent, result = start(3, "tool: 3\n")
    check(vent is None and "must have maximum of 2" in result,
          "'tool: 3' on a printer with 3 tools: %s" % (result,))
    vent, result = start(3, "tool: 2\n")
    check(vent is not None and vent.tool == 2
          and result == "refused: not homed",
          "'tool: 2' on a printer with 3 tools: %s" % (result,))

# Numbers that are no numbers (#193, #195): klippy's get_float takes
# "nan" and "inf", and every range check is false for a NaN
NAN, INF = float("nan"), float("inf")
def test_not_a_number():
    def changer():
        tc = indx_toolchanger.IndxToolchanger.__new__(
            indx_toolchanger.IndxToolchanger)
        tc.printer, tc.tool_count, tc.tool = FakePrinter(), 8, 0
        tc.targets = [0.] * 8
        tc.offsets = [(0., 0., 0.)] * 8
        tc.heated = []
        tc._set_heater = lambda temp, wait=False: tc.heated.append(temp)
        tc._map_tool = lambda tool: tool
        tc.events = []
        tc.printer.send_event = lambda *args: tc.events.append(args)
        return tc
    def refused(func, gcmd, text):
        try:
            func(gcmd)
        except CommandError as e:
            check(text in str(e), "%s: %s" % (gcmd.params, e))
            return
        raise SystemExit("FAIL %s was taken" % (gcmd.params,))
    for value in (NAN, INF, -INF):
        tc = changer()
        refused(tc.cmd_SET_INDX_TOOL_TEMPERATURE,
                FakeGcmd(TARGET=value, TOOL=3), "not a number")
        refused(tc.cmd_SET_HEATER_TEMPERATURE, FakeGcmd(TARGET=value),
                "not a number")
        refused(tc.cmd_M104, FakeGcmd(S=value), "not a number")
        for p in ('C', 'R'):
            refused(tc.cmd_M109, FakeGcmd(**{p: value}), "not a number")
        check(tc.targets == [0.] * 8 and not tc.heated,
              "a target of %s was kept: %s, %s"
              % (value, tc.targets, tc.heated))
        tc = changer()
        refused(tc.cmd_SET_INDX_TOOL_OFFSET, FakeGcmd(TOOL=1, Z=value),
                "isn't three numbers")
        refused(tc.cmd_SET_INDX_TOOL_OFFSET,
                FakeGcmd(TOOL=1, X=0.1, Y=value), "isn't three numbers")
        check(tc.offsets[1] == (0., 0., 0.) and not tc.events,
              "an offset of %s: %s, %s" % (value, tc.offsets[1], tc.events))
    # The head: a NaN is no heat, and is not taken as a target
    head = indx_head.IndxHead.__new__(indx_head.IndxHead)
    head.state, head.fault_lockout, head.heater_inhibit = "ready", False, None
    head.is_shutdown, head.lock = False, threading.Lock()
    head.cfg_target, head.last_refresh_time, head.status = 0, 0., {}
    head.reactor = FakeReactor(FakeHeater())
    head.sent = []
    head._send_config = lambda refresh=False: head.sent.append(
        head.cfg_target)
    head.note_heater_target(215.)
    head.note_heater_target(NAN)
    check(head.sent == [215, 0] and head.cfg_target == 0,
          "the head after a NaN target: %s" % (head.sent,))
    class Heater:
        set = []
        def set_temp(self, degrees):
            self.set.append(degrees)
        def set_control(self, control):
            pass
    head.printer = FakePrinter()
    heater = Heater()
    head._guard_heater(heater)
    for value in (NAN, INF):
        try:
            heater.set_temp(value)
        except CommandError as e:
            check("not a number" in str(e) or "above" in str(e), str(e))
        else:
            raise SystemExit("FAIL the head heater took %s" % (value,))
    heater.set_temp(0.)
    check(heater.set == [0.], "the head heater was set to %s" % (heater.set,))

# Parameters that are out of range: none of the command is done then.  Not
# the half of the LEDs that came before (it would go to the head with
# whatever is sent next), and no way into the bin (#378)
class LimitGcmd(FakeGcmd):
    def _limited(self, name, value, minval=None, maxval=None):
        if value is not None and (
                (minval is not None and value < minval)
                or (maxval is not None and value > maxval)):
            raise CommandError("%s is out of range" % (name,))
        return value
    def get_float(self, name, default=None, **limits):
        return self._limited(name, FakeGcmd.get_float(self, name, default),
                             **limits)
    def get_int(self, name, default=None, **limits):
        return self._limited(name, FakeGcmd.get_int(self, name, default),
                             **limits)

def test_refused_leds():
    head = object.__new__(indx_head.IndxHead)
    head._check_ready = lambda: None
    sent = []
    leds = lambda: (head.cfg_led_mode, head.cfg_led_color,
                    head.cfg_led_color2, head.cfg_led_delay)
    head._update_config = lambda: sent.append(leds())
    before = (head.cfg_led_mode, head.cfg_led_color, head.cfg_led_color2,
              head.cfg_led_delay) = (indx_head.LED_MODES['solid'],
                                     (1., 1., 1.), (0., 0., 0.), 500)
    for params in ({'MODE': "solid", 'RED': 2.}, {'MODE': "none"},
                   {'MODE': "pulsing", 'RED': 0.5, 'GREEN2': 2.},
                   {'MODE': "pulsing", 'BLUE': 0., 'DELAY': 70000}):
        try:
            head.cmd_SET_INDX_HEAD_LED(LimitGcmd(**params))
        except CommandError:
            check(leds() == before and not sent, "%s is refused, and the"
                  " LEDs are %s" % (params, leds()))
        else:
            check(False, "%s is not refused" % (params,))
    head.cmd_SET_INDX_HEAD_LED(LimitGcmd(MODE="Pulsing", RED=0.5, BLUE2=1.,
                                         DELAY=100))
    check(sent == [(indx_head.LED_MODES['pulsing'], (0.5, 1., 1.),
                    (0., 0., 1.), 100)], "the LEDs: %s" % (sent,))

def test_refused_cleaner_calibration():
    class Tip:
        def has_tip(self):
            return True
    class Changer:
        tool = 0
        heater = FakeHeater()
        def _check_usable(self):
            pass
    for inside in (False, True):
        obj = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
        obj.printer = FakePrinter()
        obj.printer.objects['load_cell_touch'] = Tip()
        obj.changer, obj.running = Changer(), None
        obj.reactor = FakeReactor(obj.changer.heater)
        moves = []
        obj._check_homed = lambda: None
        obj.is_inside_bin = lambda: inside
        obj.run_sequence = moves.append
        obj._approach = lambda: moves.append("approach")
        try:
            obj.cmd_INDX_CLEANER_CALIBRATE(LimitGcmd(SAMPLES=0))
        except CommandError as e:
            check("SAMPLES" in str(e) and not moves,
                  "SAMPLES=0: %s, moves %s" % (e, moves))
        else:
            check(False, "SAMPLES=0 is not refused")

# A nozzle that was just picked is made tight before the bin is felt with
# it, over the bed, and the load cell gets time to come to rest
def test_cleaner_calibration_lock():
    class Tip:
        def has_tip(self):
            return True
    for pending in (False, True):
        moves = []
        class Changer:
            tool = 0
            heater = FakeHeater()
            def _check_usable(self):
                pass
            def tighten_lock(self):
                if pending:
                    moves.append("tight")
                return pending
        class Toolhead:
            def dwell(self, delay):
                moves.append("dwell")
        obj = object.__new__(indx_nozzle_cleaner.IndxNozzleCleaner)
        obj.printer = FakePrinter()
        obj.printer.objects['load_cell_touch'] = Tip()
        obj.changer, obj.running = Changer(), None
        obj.reactor = FakeReactor(obj.changer.heater)
        obj.origin_offset = (0., 0.)
        obj._check_homed = lambda: None
        obj.is_inside_bin = lambda: False
        obj._approach = lambda: moves.append("approach")
        obj._toolhead = Toolhead
        def calibrate(touch, samples):
            moves.append("feel")
            raise CommandError("enough")
        obj._calibrate = calibrate
        obj.printer.is_shutdown = lambda: True
        obj.printer.command_error = CommandError
        try:
            obj.cmd_INDX_CLEANER_CALIBRATE(LimitGcmd())
        except CommandError as e:
            check(str(e) == "enough", "the calibration: %s" % (e,))
        want = ["approach"] + (["tight", "dwell"] if pending else [])
        check(moves == want + ["feel"], "a lock to tighten: %s, moves %s"
              % (pending, moves))

# G27 W3, the way to the dock in the tool change of a print, with the angle
# that the slicer has for its ramp ("Ramping slope angle": 0 to 90 degrees,
# and 0 unless a profile says otherwise).  Prusa's firmware and the slicer
# make no ramp at 0, as at 90: Z first, then the way.  Here 0 was an error,
# and that of a line of the file, so the print ended at its first tool
# change (#558).  The parameters are read by klippy's own reader.
def test_g27_slope():
    START, FRONT = [120., 100., 5., 0.], [2., -19.]
    Z_SPEED, SPEED = 10., 300.
    def g27(words):
        tc = object.__new__(indx_toolchanger.IndxToolchanger)
        tc.printer, tc.reactor = FakePrinter(), FakeReactor(FakeHeater())
        tc._check_usable = lambda: None
        tc._homed_axes = lambda: "xyz"
        tc._reset_gcode_position = lambda: None
        tc.tool, tc.unknown_nozzle, tc.busy = 0, False, False
        tc.docks = [(FRONT[0], FRONT[1] - 10.)]
        tc.safe_y_offset, tc.applied_offset = 10., (0., 0., 0.)
        tc.z_hop_speed, tc.travel_speed = Z_SPEED, SPEED
        class Toolhead:
            def wait_moves(self):
                pass
            def get_kinematics(self):
                return self
            def get_status(self, eventtime):
                return {'axis_maximum': [250., 220., 270.]}
        tc.toolhead = Toolhead()
        at, moves = [list(START)], []
        tc.get_position = lambda: list(at[0])
        def move(pos, speed):
            moves.append(([round(p, 6) for p in pos], round(speed, 6)))
            at[0] = list(pos)
        tc.move = move
        line = "G27 " + words
        params = {word[0]: word[1:] for word in words.split()}
        class Respond:
            def respond_info(self, msg, log=True):
                pass
            respond_raw = respond_info
        try:
            tc.cmd_G27(klippy_gcode.GCodeCommand(Respond(), "G27", line,
                                                 params, False))
        except klippy_gcode.CommandError as e:
            check(not moves and not tc.busy, "%s is refused after %s"
                  % (line, moves))
            return str(e)
        check(not tc.busy and at[0] == FRONT + [moves[-1][0][2],
                                                -float(params.get('R', 0.))],
              "%s ends at %s" % (line, at[0]))
        return moves
    # No ramp: up where the nozzle is, then to the dock with the retraction
    up = (START[:2] + [5.8, 0.], Z_SPEED)
    straight = g27("W3 Z0.8 P2 R8 V30")
    check(straight[0] == up and len(straight) == 3
          and straight[-1] == (FRONT + [5.8, -8.], SPEED),
          "G27 without A: %s" % (straight,))
    for angle in ("0", "0.0", "90"):
        moves = g27("W3 Z0.8 P2 R8 V30 A" + angle)
        check(moves == straight, "G27 with A%s: %s, and without a ramp it"
              " is %s" % (angle, moves, straight))
    # (what PrusaSlicer has for both by itself: no lift, and no ramp)
    moves = g27("W3 Z0 P2 R8 V30 A0")
    check(moves == [(pos[:2] + [5., pos[3]], speed)
                    for pos, speed in straight[1:]],
          "G27 with Z0 and A0: %s" % (moves,))
    # A ramp: Z goes up on the way, the steeper the sooner it is up
    done = []
    for angle in ("1", "30", "89.9"):
        moves = g27("W3 Z0.8 P2 R8 V30 A" + angle)
        first, speed = moves[0]
        check(first[2:] != START[2:] and first[0] < START[0]
              and first[1] < START[1] and speed == SPEED
              and moves[-1] == straight[-1]
              and [pos[2] for pos, speed in moves[1:]] == [5.8] * 2,
              "G27 with A%s: %s" % (angle, moves))
        done.append(START[0] - first[0])
    check(done[0] > done[1] > done[2] > 0., "how far the ramps go: %s"
          % (done,))
    # Out of range, and no number
    for angle in ("-1", "90.1", "nan", ""):
        error = g27("W3 Z0.8 P2 R8 V30 A" + angle)
        check(isinstance(error, str), "G27 with A%s is taken: %s"
              % (angle, error))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
