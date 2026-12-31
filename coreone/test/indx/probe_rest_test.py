#!/usr/bin/env python3
# A home of Z, and a probe, with a load cell that is not at rest: it
# triggers before the bed has made a step, which is no contact, and the
# probe is made again after a rest (probing_move of
# klippy/extras/load_cell_probe.py).  The home, the homing move and its
# "prior to movement" are those of klippy/extras/homing.py.  And a home
# whose first pass triggered in the air: its second pass meets nothing,
# or something elsewhere, and the home is made again.  And the probe
# sessions of one run of klippy, a thousand and more of them (#559).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import bulk_sensor, homing, load_cell, load_cell_probe, probe
from extras import trigger_analog

STEP = 0.0025
START_Z = 270.
Z_MIN = -5.
REST = 4.
# (how long a wait may take to notice that it is over)
NOTICE = 0.5

EARLY = "Probe triggered prior to movement"
RAW_RANGE = "Trigger analog error: RAW_RANGE"

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class Value:
    def __init__(self, **args):
        self.__dict__.update(args)

class Gcmd:
    def __init__(self, machine):
        self.machine = machine
    def respond_info(self, msg, log=True):
        self.machine.messages.append(msg)

class Config:
    error = Exception
    def __init__(self, printer, options):
        self.printer, self.options = printer, options
    def get_printer(self):
        return self.printer
    def get_name(self):
        return "load_cell_probe"
    def getint(self, name, default, minval=None, above=None):
        return self.options.get(name, default)
    getfloat = getint

class Collector:
    collecting = True
    def stop_collecting(self):
        self.collecting = False

# The printer, its reactor, tool head, kinematics, Z motor and trigger.
# 'tries' has what each approach comes to: the steps that Z had made at
# the trigger and those it had made when it stopped, or an error and the
# steps before it, or None (nothing met).  'at': what happens at a time.
class Machine:
    command_error = CommandError
    def __init__(self, tries, at=None):
        self.tries, self.at = list(tries), at or {}
        self.now = 100.
        self.shutdown = False
        self.soft_cancel = Value(aborting=False)
        self.pos = [10., 10., START_Z, 0.]
        self.mcu_pos, self.trigger_pos, self.result = 5000, None, None
        self.tares, self.approaches = [], []
        self.collectors, self.messages = [], []
    # Printer
    def lookup_object(self, name, default=None):
        return {'toolhead': self, 'gcode': self, 'probe': self.probe,
                'homing': self.homing, 'soft_cancel': self.soft_cancel}.get(
                    name, default)
    def is_shutdown(self):
        return self.shutdown
    start_args = {}
    def get_start_args(self):
        return self.start_args
    def send_event(self, event, *args):
        pass
    # Reactor
    def get_reactor(self):
        return self
    def monotonic(self):
        return self.now
    def pause(self, waketime):
        self.now = max(self.now, waketime)
        for time in [t for t in self.at if t <= self.now]:
            self.at.pop(time)(self)
        return self.now
    # G-code
    def create_gcode_command(self, command, commandline, params):
        return Gcmd(self)
    def respond_info(self, msg, log=True):
        self.messages.append(msg)
    # Tool head
    def get_position(self):
        return list(self.pos)
    def set_position(self, pos, homing_axes=""):
        self.pos = list(pos)
    def move(self, pos, speed):
        self.mcu_pos += int(round((pos[2] - self.pos[2]) / STEP))
        self.pos = list(pos)
    def flush_step_generation(self):
        pass
    def get_last_move_time(self):
        return self.now
    def dwell(self, delay):
        self.now += delay
    def drip_move(self, pos, speed, completion):
        check(pos[2] == Z_MIN, "a probe down to %s" % (pos,))
        check(self.tries, "one more approach than expected")
        self.approaches.append((self.now, self.mcu_pos))
        self.result = self.tries.pop(0) or (0, 1000)
        self.trigger_pos = self.mcu_pos
        if not isinstance(self.result[0], str):
            self.trigger_pos -= self.result[0]
        self.mcu_pos -= self.result[1]
        self.pos = list(pos)
        self.now += 0.1
    # Kinematics
    def get_kinematics(self):
        return self
    def get_steppers(self):
        return [self]
    def calc_position(self, kin_spos):
        return [None, None, kin_spos['stepper_z']]
    # Z motor
    def get_name(self):
        return "stepper_z"
    def get_step_dist(self):
        return STEP
    def get_commanded_position(self):
        return self.pos[2]
    def calc_position_from_coord(self, coord):
        return coord[2]
    def get_mcu_position(self, cmd_pos=None):
        if cmd_pos is None:
            return self.mcu_pos
        return self.mcu_pos + int(round((cmd_pos - self.pos[2]) / STEP))
    def mcu_to_commanded_position(self, mcu_pos):
        return self.pos[2] + (mcu_pos - self.mcu_pos) * STEP
    def get_past_mcu_position(self, print_time):
        return self.trigger_pos
    # Trigger
    def get_mcu(self):
        return self
    def get_dispatch(self):
        return self
    def add_stepper(self, stepper):
        pass
    def home_start(self, print_time, sample_time, sample_count, rest_time,
                   triggered=True):
        return None
    def home_wait(self, home_end_time):
        if isinstance(self.result[0], str):
            raise CommandError(self.result[0])
        return 0. if self.result == (0, 1000) else self.now
    # Load cell
    def is_calibrated(self):
        return True
    def get_sensor(self):
        return None
    def get_probe_params(self, gcmd):
        return {'probe_speed': 8.}
    z_offset = 0.
    def get_offsets(self):
        return 0., 0., self.z_offset

class ProbingMove(load_cell_probe.LoadCellProbingMove):
    def _pause_and_tare(self, gcmd, from_tare=False):
        self._printer.now += 0.1
        self._printer.tares.append(self._printer.mcu_pos)
    def _start_collector(self):
        self._printer.collectors.append(Collector())
        return self._printer.collectors[-1]

def make(tries, at=None, options={}):
    machine = Machine(tries, at)
    config = Config(machine, options)
    pmove = ProbingMove(config, machine, machine, machine, None, None)
    tap = Value(run_tap=lambda gcmd: (pmove.probing_move(gcmd)[0], True))
    machine.probe = load_cell_probe.TapSession(config, tap, machine, None)
    if not options.get('no_home_retries'):
        machine.probe.get_home_retries = pmove.get_home_retries
    machine.homing = object.__new__(homing.PrinterHoming)
    machine.homing.printer = machine
    return machine

# A home of Z ("" or its error), and the printer after it
def home(tries, at=None, **options):
    machine = make(tries, at, options)
    # (the endstop of a probe is at its z_offset: HomingViaProbeHelper)
    machine.z_offset = z_offset = options.get('z_offset', 0.)
    machine.start_args = options.get('start_args', {})
    endstop = Value(get_position_endstop=lambda: z_offset)
    info = Value(speed=8., second_homing_speed=1.2, retract_dist=2.,
                 retract_speed=8.)
    rail = Value(get_endstops=lambda: [(endstop, "stepper_z")],
                 get_homing_info=lambda: info)
    try:
        homing.Homing(machine).home_rails([rail], [None, None, START_Z],
                                          [None, None, z_offset])
    except CommandError as e:
        return str(e), machine
    return "", machine

def check_tries(what, m, count):
    check(len(m.approaches) == count and not m.tries,
          "%s: %d approaches, %d not made" % (what, len(m.approaches),
                                              len(m.tries)))
    check(m.tares == [pos for t, pos in m.approaches],
          "%s: tared at %s, approaches %s" % (what, m.tares, m.approaches))

# A trigger before the first step, in the first and in the second pass
def test_home():
    first, second = (400, 402), (800, 800)
    error, m = home([first, second])
    check(not error and not m.messages, "at rest: %s %s" % (error, m.messages))
    check_tries("at rest", m, 2)
    end = m.pos[2], m.mcu_pos
    check(abs(end[0]) < 1e-9, "Z is %s after a home" % (end[0],))
    for count in (1, 3):
        early = [(0, 0)] * count
        for tries, num in ((early + [first, second], 0),
                           ([first] + early + [second], 1)):
            what = "%d early in pass %d" % (count, num + 1)
            error, m = home(tries)
            check(not error, "%s: %s" % (what, error))
            check_tries(what, m, count + 2)
            # All from the same place, each after a rest
            starts = m.approaches[num:num + count + 1]
            check(len(set([pos for t, pos in starts])) == 1,
                  "%s: approaches %s" % (what, m.approaches))
            for (t1, p1), (t2, p2) in zip(starts, starts[1:]):
                check(REST <= t2 - t1 < REST + NOTICE,
                      "%s: %.1fs between two" % (what, t2 - t1))
            check(abs(m.pos[2] - end[0]) < 1e-9 and m.mcu_pos == end[1],
                  "%s: Z ends at %s" % (what, m.pos[2]))
            check(len(m.messages) == count
                  and "(%d of 3)" % (count,) in m.messages[-1],
                  "%s: %s" % (what, m.messages))
            # Only what a probe that counts collected is still wanted
            check([c.collecting for c in m.collectors]
                  == [t[0] > 0 for t in tries],
                  "%s: a failed probe goes on collecting" % (what,))

# A load cell that does not come to rest (or a nozzle on a bed that pushes
# more and more): the error as ever, and not one step was made
def test_never_at_rest():
    for retries in (3, 1, 0):
        error, m = home([(0, 0)] * (retries + 1),
                        no_movement_retries=retries)
        check(error == EARLY, "never at rest: '%s'" % (error,))
        check_tries("never at rest", m, retries + 1)
        check(m.mcu_pos == 5000 and len(m.messages) == retries,
              "never at rest: Z moved to %d, %s" % (m.mcu_pos, m.messages))

# What is no trigger before the first step ends the home at once
def test_no_retry():
    for what, tries, want in (
            ("a step after the trigger", [(0, 1)], EARLY),
            ("the limit, at rest", [(RAW_RANGE, 0)], RAW_RANGE),
            ("the limit, on the way", [(RAW_RANGE, 300)], RAW_RANGE),
            ("nothing met", [None], "No trigger on probe")):
        error, m = home(tries)
        check(want in error, "%s: '%s'" % (what, error))
        check_tries(what, m, 1)
        check(not m.messages and not m.collectors[0].collecting,
              "%s: %s" % (what, m.messages))
    # ... also when it comes after a rest
    error, m = home([(0, 0), (RAW_RANGE, 0)])
    check(RAW_RANGE in error, "the limit after a rest: '%s'" % (error,))
    check_tries("the limit after a rest", m, 2)

# A first pass that triggered in the air: the second one meets nothing on
# its way down to Z_MIN, or it meets something elsewhere.  The home is made
# again from where Z is, and Z ends as after a home at the first try.
def test_passes_differ():
    first, second = (400, 402), (800, 800)
    air, high, low = None, (200, 200), (1500, 1500)
    for bad in ([air], [high], [low], [air, air], [high, air, low]):
        tries = [t for b in bad for t in (first, b)] + [first, second]
        what = "second passes %s" % (bad,)
        error, m = home(tries)
        check(not error, "%s: '%s'" % (what, error))
        check_tries(what, m, len(tries))
        check(abs(m.pos[2]) < 1e-9, "%s: Z is %s" % (what, m.pos[2]))
        check(len(m.messages) == len(bad)
              and "(%d of 3)" % (len(bad),) in m.messages[-1],
              "%s: %s" % (what, m.messages))
        for i, b in enumerate(bad):
            # Up to the next approach: nothing after a pass in the air,
            # and off the bed after one that met something
            up = m.approaches[2 * i + 2][1] - (
                m.approaches[2 * i + 1][1] - (b or (0, 1000))[1])
            check(up == (800 if b else 0), "%s: %d steps up" % (what, up))
    # Less than the tolerance is the same place, as ever
    for close in ((450, 450), (1150, 1150)):
        error, m = home([first, close])
        check(not error and not m.messages and abs(m.pos[2]) < 1e-9,
              "%s: %s %s" % (close, error, m.messages))
    error, m = home([first, close, first, second], home_retry_tolerance=.5)
    check(not error and len(m.messages) == 1, "a tolerance of 0.5: %s %s"
          % (error, m.messages))
    # A probe with an offset: how far apart the passes are does not change
    for z_offset in (-1.5, -.2, .7, 1.5):
        for tries, count in (([first, second], 0), ([first, close], 0),
                             ([first, (450, 450)], 0),
                             ([first, high, first, second], 1),
                             ([first, low, first, second], 1),
                             ([first, air, first, second], 1)):
            what = "z_offset %s, %s" % (z_offset, tries)
            error, m = home(tries, z_offset=z_offset)
            check(not error, "%s: '%s'" % (what, error))
            check_tries(what, m, len(tries))
            check(len(m.messages) == count and abs(m.pos[2] - z_offset) < 1e-9,
                  "%s: %s, Z %s" % (what, m.messages, m.pos[2]))
        error, m = home([first, high], z_offset=z_offset, home_retries=0)
        check("1.500mm apart" in error, "z_offset %s: '%s'"
              % (z_offset, error))
    # Batch mode has no probe: every pass ends where its move ends
    error, m = home([first, high], start_args={'debuginput': 'x.gcode'})
    check(not error, "batch mode: '%s'" % (error,))
    check_tries("batch mode", m, 2)
    check(not m.messages, "batch mode: %s" % (m.messages,))
    # In the end it is an error
    for retries in (2, 1, 0):
        for bad, want in ((air, homing.NO_TRIGGER), (high, "1.500mm apart")):
            error, m = home([first, bad] * (retries + 1),
                            home_retries=retries)
            check(want in error, "%d retries: '%s'" % (retries, error))
            check_tries("%d retries" % (retries,), m, 2 * retries + 2)
            check(len(m.messages) == retries, str(m.messages))
    # A first pass that meets nothing, and any other error, at once
    for last, want in ((air, homing.NO_TRIGGER), ((RAW_RANGE, 5), RAW_RANGE)):
        error, m = home([first, air, last])
        check(want in error, "a first pass after that: '%s'" % (error,))
        check_tries("a first pass after that", m, 3)
    error, m = home([first, (RAW_RANGE, 5)])
    check(RAW_RANGE in error, "the limit in the second pass: '%s'" % (error,))
    check_tries("the limit in the second pass", m, 2)
    # Another probe than a load cell: as it was
    error, m = home([first, air], no_home_retries=True)
    check(homing.NO_TRIGGER in error, "another probe: '%s'" % (error,))
    error, m = home([first, high], no_home_retries=True)
    check(not error and not m.messages and abs(m.pos[2]) < 1e-9,
          "another probe, passes apart: '%s'" % (error,))

# A shutdown and a soft abort end the rest
def test_rest_ends():
    def shutdown(machine):
        machine.shutdown = True
    def abort(machine):
        machine.soft_cancel.aborting = True
    for func, want in ((shutdown, "shutdown"), (abort, "Soft abort")):
        for when in (101., 103.):
            error, m = home([(0, 0)], {when: func})
            check(want in error, "%s: '%s'" % (want, error))
            check_tries(want, m, 1)
            check(m.now < when + NOTICE,
                  "%s at %.1f: over at %.1f" % (want, when, m.now))

# PROBE and a mesh go the same way
def test_probe():
    m = make([(0, 0), (400, 400)])
    m.probe.run_probe(Gcmd(m))
    res = m.probe.pull_probed_results()
    check(len(res) == 1 and abs(res[0].bed_z - (START_Z - 1.)) < 1e-9,
          "PROBE: %s" % (res,))
    check_tries("PROBE", m, 2)

# A tare of a TARE_TIME that is refused starts to collect nothing: every
# batch of the load cell would be kept for good (#334).  The collector,
# its batches and the parameters are the real ones.
class TareMachine(Machine):
    command_error = CommandError
    NEVER = 9e9
    def __init__(self):
        Machine.__init__(self, [])
        self.sent, self.timer = 0, None
        self.sensor = self
        self.probe = self.homing = None
        self.clients = bulk_sensor.BatchBulkHelper(self, self._batch,
                                                   batch_interval=.1)
    def add_client(self, client):
        self.clients.add_client(client)
    def get_collector(self):
        self.collectors.append(
            load_cell.LoadCellSampleCollector(self, self))
        return self.collectors[-1]
    # The sensor: a batch of ten samples of 0.01s, at rest at 500 counts
    def _batch(self, eventtime):
        self.sent += 1
        return {'data': [(self.now - (9 - i) * .01, 0., 500)
                         for i in range(10)], 'errors': 0, 'overflows': 0}
    def register_timer(self, callback, waketime):
        self.timer = callback
        return callback
    def unregister_timer(self, timer):
        self.timer = None
    def pause(self, waketime):
        self.now = max(self.now, waketime)
        if self.timer is not None:
            self.timer(self.now)
        return self.now
    def estimated_print_time(self, eventtime):
        return eventtime
    def is_fileoutput(self):
        return False
    def get_sensor(self):
        return self
    def get_samples_per_second(self):
        return 100.
    def get_status(self, eventtime):
        return {'errors': 0, 'overflows': 0}
    def get_counts_per_gram(self):
        return 100.
    def get_reference_tare_counts(self):
        return 0
    def get_range(self):
        return -(1 << 23), 1 << 23
    def tare(self, counts):
        self.tares.append(counts)
    # (the filter and the trigger of the MCU take what they are told)
    def update_from_command(self, gcmd):
        pass
    def get_sos_filter(self):
        return self
    def __getattr__(self, name):
        if name.startswith("set_"):
            return lambda *args: None
        raise AttributeError(name)

class TareGcmd(Gcmd):
    error = CommandError
    def __init__(self, machine, **params):
        Gcmd.__init__(self, machine)
        self.params = params
    def get_float(self, name, default, minval=None, maxval=None, above=None,
                  below=None):
        value = float(self.params.get(name, default))
        if not (minval or value) <= value <= (maxval or value):
            raise self.error("%s must be from %s to %s"
                             % (name, minval, maxval))
        return value

def test_refused_tare():
    m = TareMachine()
    options = Config(m, {})
    options.getboolean = options.getint
    options.getfloat = lambda name, default, *args: default
    helper = load_cell_probe.LoadCellProbeConfigHelper(options, m)
    pmove = load_cell_probe.LoadCellProbingMove(
        Config(m, {}), m, m, m, m, helper)
    for value in (2., .001):
        try:
            pmove._pause_and_tare(TareGcmd(m, TARE_TIME=value))
            check(False, "TARE_TIME=%s is taken" % (value,))
        except CommandError as e:
            check("TARE_TIME" in str(e), str(e))
        for i in range(3):
            m.pause(m.now + .1)
        check(not m.clients.client_cbs and not m.sent and not m.tares
              and not any(c.is_started or c._samples for c in m.collectors),
              "TARE_TIME=%s: %d clients, %d batches" % (
                  value, len(m.clients.client_cbs), m.sent))
    # The next one tares, and leaves nothing behind either
    try:
        import numpy
    except ImportError:
        print("(no numpy: the tare after a refused one is not tested)")
        return
    load_cell_probe.np = numpy
    pmove._pause_and_tare(TareGcmd(m, TARE_TIME=.2))
    m.pause(m.now + .1)
    check(m.tares == [500.] and m.sent and not m.clients.client_cbs
          and not m.collectors[-1]._samples, "a tare after that: %s, %d"
          " clients" % (m.tares, len(m.clients.client_cbs)))

# A part of the probe that a session asks nothing of
class Part:
    def __init__(self, *args, **kwargs):
        pass
    def __call__(self, *args, **kwargs):
        return Part()
    def __getattr__(self, name):
        return Part()
    def __getitem__(self, key):
        return Part()

class SessionPrinter:
    command_error = CommandError
    def __init__(self):
        self.handlers = {}
    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)
    def send_event(self, event):
        for callback in self.handlers.get(event, []):
            callback()
    def add_object(self, name, obj):
        pass

# The probe as klippy builds it at its start, with the sessions of
# probe.py and of TapSession.  Everything else is a Part
def make_probe():
    parts = [(load_cell, 'LoadCell'), (trigger_analog, 'MCU_trigger_analog'),
             (trigger_analog, 'MCU_SosFilter'),
             (probe, 'ProbeParameterHelper'), (probe, 'ProbeCommandHelper'),
             (probe, 'ProbeOffsetsHelper'), (probe, 'HomingViaProbeHelper')]
    parts += [(load_cell_probe, name) for name in (
        'LoadCellProbeConfigHelper', 'ContinuousTareFilterHelper',
        'LoadCellProbingMove', 'TappingMove', 'LoadCellProbeCommands')]
    real = [getattr(module, name) for module, name in parts]
    printer = SessionPrinter()
    config = Config(printer, {})
    config.getchoice = lambda name, choices: Part
    for module, name in parts:
        setattr(module, name, Part)
    try:
        return load_cell_probe.LoadCellPrinterProbe(config), printer
    finally:
        for (module, name), value in zip(parts, real):
            setattr(module, name, value)

# A home of Z, a mesh, a PROBE and a Z probe of the tool offsets open a
# probe session each, a print two, and klippy may run for months.  What
# shares the sensor of the load cell (register_session_hooks) yields it
# when a session starts and gets it back when it ends: once each, at the
# thousandth session as at the first, also when a command error ends
# the session, or when a session can not start (#559)
def test_sessions():
    try:
        import numpy
    except ImportError:
        print("(no numpy: the probe sessions are not tested)")
        return
    lcp, printer = make_probe()
    count = Value(suspend=0, resume=0)
    def suspend():
        count.suspend += 1
    def resume():
        count.resume += 1
    lcp.register_session_hooks(suspend, resume)
    ends, failed = [], None
    for num in range(1, 1201):
        session = lcp.start_probe_session(None)
        before = count.resume
        try:
            session.end_probe_session()
        except RecursionError:
            failed = num
            break
        ends.append(count.resume - before)
    check(failed is None and ends == [1] * 1200,
          "probe session %s of one run of klippy ended in a RecursionError;"
          " the ends of sessions 1 to 5 gave the sensor back %s times"
          % (failed, ends[:5]))
    check(count.suspend == 1200, "%d sessions took the sensor %d times"
          % (len(ends), count.suspend))
    # A command error ends the session that is open, and no other
    lcp.start_probe_session(None)
    for i in range(2):
        printer.send_event("gcode:command_error")
        check((count.suspend, count.resume) == (1201, 1201),
              "command error %d in a session: the sensor was taken %d times"
              " and given back %d times" % (i + 1, count.suspend,
                                            count.resume))
    # A session that can not start, as another one is open
    lcp.start_probe_session(None)
    try:
        lcp.start_probe_session(None)
        check(False, "a session started in a session")
    except CommandError as e:
        check("session mismatch" in str(e), str(e))
    printer.send_event("gcode:command_error")
    check((count.suspend, count.resume) == (1203, 1203),
          "a session that did not start: the sensor was taken %d times and"
          " given back %d times" % (count.suspend, count.resume))
    session = lcp.start_probe_session(None)
    session.end_probe_session()
    check((count.suspend, count.resume) == (1204, 1204),
          "the session after that: taken %d times, given back %d times"
          % (count.suspend, count.resume))

def main():
    # (the steppers of the machine are not looked up by their config)
    probe.lookup_minimum_z = lambda config: Z_MIN
    probe.LookupZSteppers = lambda config, add_stepper_cb: None
    test_home()
    test_never_at_rest()
    test_no_retry()
    test_passes_differ()
    test_rest_ends()
    test_probe()
    test_refused_tare()
    test_sessions()
    print("PASSED")

if __name__ == "__main__":
    main()
