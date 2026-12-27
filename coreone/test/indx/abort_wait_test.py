#!/usr/bin/env python3
# A soft abort while a command of the port waits for a temperature in a
# loop of its own (check_abort of klippy/extras/soft_cancel.py)
#
# The abort turns the heaters off, and CANCEL_PRINT has its turn when the
# command that waits has ended.  A nozzle that cools down, and a chamber,
# take no notice of a heater that is off: without a look at the abort they
# are waited for to the end, if there is one.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import contextlib, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import (chamber_cooling, heater_bed, indx_auto_retract,
                    indx_gcode, indx_heater_selftest, indx_nozzle_cleaner,
                    indx_pressure_advance, indx_tool_offset,
                    indx_toolchanger, pause_resume, soft_cancel)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class StillWaiting(Exception):
    pass

ABORT_TIME = 5.

# It follows its target by a degree a second, in a room of 25C
class FakeHeater:
    min_temp, max_temp = 0., 300.
    def __init__(self, temp, target):
        self.temp, self.target = temp, target
        self.targets = []
    def set_temp(self, temp):
        self.target = temp
        self.targets.append(temp)
    def get_temp(self, eventtime):
        return self.temp, self.target
    def step(self, dt):
        goal = max(25., self.target)
        self.temp += max(-dt, min(dt, goal - self.temp))

class FakeHeaters:
    def __init__(self, heater):
        self.heaters = {'extruder': heater}
    def set_temperature(self, heater, temp, wait=False):
        heater.set_temp(temp)
    def _get_temp(self, eventtime):
        return "T:"

class FakeReactor:
    def __init__(self, heater):
        self.now, self.heater = 0., heater
        self.callbacks, self.at = [], {}
    def monotonic(self):
        return self.now
    def register_callback(self, callback, waketime=0.):
        self.callbacks.append(callback)
    def pause(self, waketime):
        waketime = max(waketime, self.now + .1)
        self.heater.step(waketime - self.now)
        self.now = waketime
        for when in sorted(self.at):
            if self.now >= when:
                self.at.pop(when)()
        if self.now > 7200.:
            raise StillWaiting()
        return self.now

class FakeToolhead:
    def get_last_move_time(self):
        return 0.
    def get_status(self, eventtime):
        return {'homed_axes': "xyz"}

class FakePrinter:
    command_error = CommandError
    def __init__(self, heater):
        self.objects = {'heaters': FakeHeaters(heater),
                        'toolhead': FakeToolhead()}
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def get_start_args(self):
        return {}
    def is_shutdown(self):
        return False
    def send_event(self, event, *params):
        pass

class FakeGcode:
    def __init__(self):
        self.msgs = []
    def respond_info(self, msg, log=True):
        self.msgs.append(msg)
    def run_script_from_command(self, script):
        pass

class FakeGcmd:
    error = CommandError
    def __init__(self, **params):
        self.params = params
    def get_float(self, name, default=None, **limits):
        value = self.params.get(name, default)
        return None if value is None else float(value)
    def get_int(self, name, default=None, **limits):
        value = self.params.get(name, default)
        return None if value is None else int(value)
    def respond_info(self, msg):
        pass
    def respond_raw(self, msg):
        pass

class FakeChanger:
    def __init__(self, heater):
        self.heater, self.tool = heater, 1
    def set_tool_offset(self, tool, offset, save=True):
        pass
    def _change_tool(self, tool, xy_return=True):
        pass

class Machine:
    def __init__(self, temp=220., target=220.):
        self.heater = heater = FakeHeater(temp, target)
        self.printer, self.reactor = FakePrinter(heater), FakeReactor(heater)
        self.gcode = FakeGcode()
        # The real abort, without a config and a webhook
        self.cancel = cancel = object.__new__(soft_cancel.SoftCancel)
        cancel.printer, cancel.reactor = self.printer, self.reactor
        cancel.aborting = cancel.cleaning = False
        cancel.pheaters = self.printer.objects['heaters']
        self.printer.objects['soft_cancel'] = cancel
    def make(self, cls, **attrs):
        obj = object.__new__(cls)
        obj.printer, obj.reactor = self.printer, self.reactor
        obj.gcode, obj.name = self.gcode, "test"
        obj.changer = FakeChanger(self.heater)
        for name, value in attrs.items():
            setattr(obj, name, value)
        return obj
    def toolchanger(self):
        class Head:
            def get_max_target_temp(self):
                return 290.
        return self.make(indx_toolchanger.IndxToolchanger, head=Head(),
                         heater=self.heater, tool=2, tool_count=8,
                         tool_mapping=None, targets=[0.] * 8)
    # Returns how long it took, and the error it ended with
    def run(self, func, abort=ABORT_TIME, at=None):
        if abort is not None:
            self.reactor.at[abort] = lambda: self.cancel._do_abort("test")
        self.reactor.at.update(at or {})
        error = None
        try:
            func()
        except CommandError as e:
            error = str(e)
        except StillWaiting:
            return None, None
        return self.reactor.now, error

def check_aborted(what, machine, took, error):
    check(took is not None and took <= ABORT_TIME + 1.1
          and error is not None and "Soft abort" in error
          and machine.heater.target == 0.,
          "%s: took %s, '%s', target %s"
          % (what, took, error, machine.heater.target))

def test_toolchanger():
    for what, temp, params in (
            ("M109 R150 from 220C", 220., {'R': 150}),
            ("M109 R150 from 25C", 25., {'R': 150}),
            ("M109 R10 in a room of 25C", 25., {'R': 10})):
        m = Machine(temp)
        obj = m.toolchanger()
        check_aborted(what, m,
                      *m.run(lambda: obj.cmd_M109(FakeGcmd(**params))))
    # (C: up to a temperature that the heater has a target for already)
    m = Machine(25., 215.)
    obj = m.toolchanger()
    check_aborted("M109 C200", m,
                  *m.run(lambda: obj.cmd_M109(FakeGcmd(C=200))))
    # Without an abort they are what they were
    for temp, target, params, least in ((220., 220., {'R': 150}, 60.),
                                        (25., 0., {'R': 150}, 100.),
                                        (25., 215., {'C': 200}, 150.)):
        m = Machine(temp, target)
        obj = m.toolchanger()
        took, error = m.run(lambda: obj.cmd_M109(FakeGcmd(**params)), None)
        check(error is None and took is not None and took >= least,
              "M109 %s from %.0fC: took %s, '%s'"
              % (params, temp, took, error))
    # A heater that something else turns off ends the wait, and the
    # command that follows has its turn
    for target in (150, 10):
        m = Machine()
        obj = m.toolchanger()
        took, error = m.run(lambda: obj.cmd_M109(FakeGcmd(R=target)), None,
                            {5.: lambda: m.heater.set_temp(0.)})
        check(error is None and took is not None and took <= 7.,
              "M109 R%d, turned off: took %s, '%s'" % (target, took, error))

def test_cleaner():
    for cooling, temp in ((True, 220.), (False, 25.)):
        m = Machine(temp)
        obj = m.make(indx_nozzle_cleaner.IndxNozzleCleaner)
        check_aborted("the cleaner, cooling %s" % (cooling,), m, *m.run(
            lambda: obj._wait_temp(150., cooling=cooling)))

def test_auto_retract():
    for cooling, temp in ((True, 220.), (False, 25.)):
        m = Machine(temp)
        obj = m.make(indx_auto_retract.IndxAutoRetract)
        check_aborted("the retraction, cooling %s" % (cooling,), m, *m.run(
            lambda: obj._wait_temp(150., cooling=cooling)))

def test_tool_offset():
    for temp in (220., 25.):
        m = Machine(temp)
        obj = m.make(indx_tool_offset.IndxToolOffset, probing_temp=150.)
        check_aborted("the temperature for probing from %.0fC" % (temp,), m,
                      *m.run(obj._reach_probing_temp))
    # A tool that could not be measured is measured again - but not after
    # an abort, and that leaves the heater off
    def measure(abort, at=None):
        m = Machine(220., 200.)
        obj = m.make(indx_tool_offset.IndxToolOffset, probing_temp=150.,
                     tool_retries=2)
        tries = []
        def measure_tool():
            tries.append(1)
            obj._reach_probing_temp()
            raise CommandError("no luck")
        took, error = m.run(lambda: obj._with_tool(
            1, (0., 0., 0.), False, measure_tool), abort, at)
        return m, took, error, len(tries)
    m, took, error, tries = measure(ABORT_TIME)
    check_aborted("a tool that is measured", m, took, error)
    check(tries == 1, "measured %d times after an abort" % (tries,))
    m, took, error, tries = measure(None)
    check(tries == 3 and "no luck" in error and m.heater.target == 200.,
          "measured %d times: '%s', target %s"
          % (tries, error, m.heater.target))

def test_pressure_advance():
    # The target is put back after a calibration, but not after an abort
    for abort, target in ((ABORT_TIME, 0.), (None, 200.)):
        m = Machine(25., 200.)
        cleaner = m.make(indx_nozzle_cleaner.IndxNozzleCleaner)
        cleaner._check_homed = cleaner._approach = cleaner._leave = (
            lambda: None)
        cleaner.run_sequence = lambda name: None
        changer = FakeChanger(m.heater)
        changer._check_usable = lambda: None
        obj = m.make(indx_pressure_advance.IndxPressureAdvance,
                     changer=changer, cleaner=cleaner, running=False)
        def calibrate(tool, request):
            cleaner._set_temp(215.)
            cleaner._wait_temp(215.)
            return 0.03
        obj._calibrate_and_store = calibrate
        took, error = m.run(lambda: obj.run_now(None), abort)
        check(m.heater.target == target and (error is None) == (not abort),
              "a calibration, abort %s: '%s', target %s"
              % (abort, error, m.heater.target))

def test_selftest():
    m = Machine()
    torn = []
    class Test:
        def running(self):
            return True
        def step(self, now):
            m.heater.set_temp(290.)
        def describe(self):
            return "test"
    obj = m.make(indx_heater_selftest.IndxHeaterSelftest)
    check_aborted("the heater self-test", m, *m.run(
        lambda: obj._run(FakeGcmd(), [Test()])))

def test_chamber():
    class Protection:
        state = "ok"
        def get_status(self, eventtime):
            return {'state': self.state}
    def wait(m, abort, **params):
        obj = m.make(chamber_cooling.ChamberCooling, protection=Protection(),
                     wait_tolerance=1., wait_timeout=1800.)
        obj._check_target = lambda gcmd, target: target
        obj._set_target = lambda target: None
        obj._read = lambda eventtime: 20. if 'S' in params else 50.
        return m.run(lambda: obj.cmd_M191(FakeGcmd(**params)), abort)
    for params in ({'S': 50}, {'R': 30}, {'C': 30}):
        m = Machine()
        check_aborted("M191 %s" % (params,), m, *wait(m, ABORT_TIME, **params))
        m = Machine()
        took, error = wait(m, None, **params)
        check(error is None and 1800. <= took <= 1802.,
              "M191 %s without an abort: %s, '%s'" % (params, took, error))

def test_bed():
    m = Machine(100., 100.)
    bed = object.__new__(heater_bed.PrinterHeaterBed)
    bed.heater = m.heater
    m.printer.objects['heater_bed'] = bed
    obj = m.make(indx_gcode.IndxGcode, prev={})
    obj._run = lambda script: m.heater.set_temp(60.)
    check_aborted("M190 R60", m, *m.run(
        lambda: obj.cmd_M190(FakeGcmd(R=60))))

# The cleanup after an abort (#239): CANCEL_PRINT for a print of a file,
# and for one that a host streams line by line as well - print_stats
# says "standby" for that, the tool changer knows of it - which that of
# [pause_resume] tells to stop.  Whose the abort is is noted when it is
# asked for: the wait that it ends, and the motion, tell of the host's
# print until then.  Without a print: the heaters off, and that is all.
def test_soft_abort_host():
    class Status:
        def __init__(self, **status):
            self.status = status
        def get_status(self, eventtime):
            return dict(self.status)
    class Gcode:
        def __init__(self):
            self.ran, self.said = [], []
            self.ready_gcode_handlers = {'CANCEL_PRINT': None}
        def respond_info(self, msg, log=True):
            self.said.append(msg)
        def get_mutex(self):
            return contextlib.nullcontext()
        def run_script_in_mutex(self, script):
            self.ran.append(script)
            if script == "CANCEL_PRINT":
                self.resume.cmd_CANCEL_PRINT(self)
    def machine(state="standby", streamed=False, idle="Ready",
                paused=False, changer=True, command=True):
        m = Machine()
        gcode = m.cancel.gcode = Gcode()
        if not command:
            gcode.ready_gcode_handlers = {}
        resume = gcode.resume = object.__new__(pause_resume.PauseResume)
        resume.clear_asked = False
        resume.printer = m.printer
        resume.gcode, resume.v_sd, resume.pause_count = gcode, None, 0
        resume.is_paused, resume.sd_paused = paused, False
        resume.pause_command_sent = paused
        resume.host_print, resume.print_tool = None, (None, None)
        resume.in_bin = False
        m.printer.objects.update({
            'print_stats': Status(state=state),
            'idle_timeout': Status(state=idle), 'pause_resume': resume})
        if changer:
            tc = object.__new__(indx_toolchanger.IndxToolchanger)
            tc.printer, tc.reactor = m.printer, m.reactor
            tc._init_stream()
            if streamed:
                # (what the last check of the stream saw)
                tc._start_host_print(False)
            m.printer.objects['indx_toolchanger'] = tc
        return m, gcode
    def abort(m, unwind=None):
        m.cancel._do_abort("webhook")
        check(m.heater.target == 0., "the heater is not off")
        if unwind is not None:
            unwind(m)
        callbacks, m.reactor.callbacks = m.reactor.callbacks, []
        for callback in callbacks:
            callback(m.reactor.now)
        check(not m.cancel.aborting
              and not getattr(m.cancel, 'host_print', False),
              "the abort is not over")
    def stop(m):
        # (what a wait that ends, and the motion, leave)
        m.printer.objects['idle_timeout'].status['state'] = "Ready"
    # A host that streams, and that has paused its print
    for what, kwargs in (("streams", {'streamed': True, 'idle': "Printing"}),
                         ("has paused", {'paused': True})):
        m, gcode = machine(**kwargs)
        resume = gcode.resume
        abort(m, stop)
        check(gcode.ran == ["CANCEL_PRINT"]
              and gcode.said == ["action:cancel"] and not resume.is_paused,
              "a host that %s: ran %s, said %s, paused %s"
              % (what, gcode.ran, gcode.said, resume.is_paused))
        # (the next abort is one of its own)
        stop(m)
        resume.is_paused = False
        abort(m)
        check(gcode.ran == ["CANCEL_PRINT", "TURN_OFF_HEATERS"],
              "an abort after it: %s" % (gcode.ran,))
    # Without CANCEL_PRINT the host is told directly
    m, gcode = machine(streamed=True, idle="Printing", command=False)
    abort(m)
    check(gcode.ran == ["TURN_OFF_HEATERS"]
          and gcode.said == ["action:cancel"],
          "no CANCEL_PRINT: ran %s, said %s" % (gcode.ran, gcode.said))
    # A print of a file is as it was
    m, gcode = machine(state="printing", idle="Printing")
    abort(m)
    check(gcode.ran == ["CANCEL_PRINT"], "a file: %s" % (gcode.ran,))
    # No print: a macro of the console (no stream), one right after a
    # move, and a printer without a tool changer
    for kwargs in ({}, {'idle': "Printing"},
                   {'changer': False, 'idle': "Printing", 'paused': True}):
        m, gcode = machine(**kwargs)
        abort(m)
        check(gcode.ran == ["TURN_OFF_HEATERS"] and not gcode.said,
              "no print, %s: ran %s, said %s"
              % (kwargs, gcode.ran, gcode.said))
    # ... also beside an idle host that polls (M105), whose poll waits
    # for the mutex that the M109 of the console holds (#257)
    class GcodeIO:
        bytes_read, moves_read, is_processing_data = 0, 0, False
    m, gcode = machine(idle="Printing")
    io = m.printer.objects['gcode_io'] = GcodeIO()
    io.bytes_read += len("M105\n")
    io.is_processing_data = True
    abort(m)
    check(gcode.ran == ["TURN_OFF_HEATERS"] and not gcode.said,
          "no print, a host polls: ran %s, said %s" % (gcode.ran, gcode.said))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
