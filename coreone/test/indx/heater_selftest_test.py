#!/usr/bin/env python3
# Tests of the heater self-test (klippy/extras/indx_heater_selftest.py):
# its two tests, against heaters that are calculated here
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
from extras import indx_heater_selftest as hs
from extras import indx_toolchanger

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

STEP = 0.1
NOZZLE_PARAMS = {
    'start_temp': 80., 'undercool_temp': 75., 'target_temp': 290.,
    'heat_timeout': 60., 'current_min': 1.7, 'current_max': 2.5,
    'watch_period': 5., 'watch_increase': 20., 'cooldown_timeout': 900.}
BED_PARAMS = {
    'start_temp': 40., 'undercool_temp': 39., 'target_temp': 110.,
    'heat_time': 60., 'heat_min_temp': 50., 'heat_max_temp': 75.,
    'watch_period': 45., 'watch_increase': 2., 'cooldown_timeout': 900.}

# A heater: it gains "rate" degrees per second while it heats (less as
# it gets to its target, if it is regulated), and loses some to the air
class FakeHeater:
    def __init__(self, temp=25., rate=30., regulated=True):
        self.temp = temp
        self.rate = rate
        self.regulated = regulated
        self.loss = 0.02
        self.target = 0.
        self.targets = []
        self.reading = True
        self.log = []
        # Nozzle
        self.current = 2.1
        self.cooling = self.engaged = False
        self.trip = None
        self.present = True
        self.held = True
        # Bed
        self.full_power = False
    def advance(self, dt):
        power = 0.
        if self.target > 0.:
            power = 1.
            if self.regulated and not self.full_power:
                power = max(0., min(1., (self.target - self.temp) * 0.2))
        self.power = power
        loss = self.loss * (4. if self.cooling else 1.)
        self.temp += (self.rate * power - loss * (self.temp - 25.)) * dt
    # What the tests ask for
    def get_temp(self):
        return self.temp if self.reading else None
    def set_target(self, temp):
        if not self.targets or self.targets[-1] != temp:
            self.targets.append(temp)
        self.target = temp
    def get_current(self):
        return self.current * self.power
    def set_cooling(self, enable):
        self.log.append("cooling %d" % (enable,))
        self.cooling = enable
    def engage(self):
        self.log.append("engage")
        self.engaged = True
    def disengage(self):
        self.log.append("disengage")
        self.engaged = False
    def get_trip(self):
        return self.trip
    def nozzle_present(self):
        return self.present
    def tool_held(self):
        return self.held
    def set_full_power(self, enable):
        self.log.append("full power %d" % (enable,))
        self.full_power = enable

# Run a test to its end.  Returns the time that it took.
def run(test, heater, events={}, limit=2000.):
    now = 1000.
    events = dict(events)
    while test.running():
        for when in sorted(events):
            if now - 1000. >= when:
                events.pop(when)()
        heater.advance(STEP)
        test.step(now)
        now += STEP
        check(now < 1000. + limit, "the test does not end (%s)"
              % (test.describe(),))
    # (a test that is over leaves its heater alone)
    test.step(now)
    test.teardown()
    return now - 1000.

def test_watch():
    watch = hs.HeaterWatch(20., 5., 24.)
    check(not watch.update(0., 25.), "a watch that is not armed")
    watch.arm(290.)
    check(not watch.update(0., 25.) and not watch.update(4.9, 25.),
          "a watch within its time")
    check(not watch.update(5., 45.) and not watch.update(9.9, 45.),
          "a heater that gains enough")
    check(watch.update(10., 64.9) and watch.update(10.1, 64.9),
          "a heater that gains too little")
    # Near the target there is nothing to gain
    watch.arm(290.)
    check(not watch.update(0., 250.) and not watch.update(5., 270.),
          "a heater that gains enough")
    check(watch.state == "disarmed" and not watch.update(100., 20.),
          "the watch is over near the target")
    watch.arm(290.)
    check(not watch.update(0., 265.9) and watch.state == "watching",
          "a watch that starts just far enough from the target")
    watch.arm(290.)
    check(not watch.update(0., 266.) and watch.state == "disarmed",
          "a watch that starts near the target")
    watch.arm(0.)
    check(watch.state == "disarmed", "no target, no watch")

def nozzle_test(**kw):
    heater = FakeHeater(**kw)
    return hs.NozzleTest(dict(NOZZLE_PARAMS), heater), heater

def test_nozzle():
    # A heater that works
    test, heater = nozzle_test()
    pass_time = took = run(test, heater)
    check(test.result == hs.PASSED, "nozzle: %s" % (test.message,))
    check(heater.targets == [0., 290., 0.] and not heater.engaged
          and heater.log == ["engage", "disengage"], "log %s" % (heater.log,))
    check("290C after" in test.message and "2.10A" in test.message
          and 10. < took < 30., "message '%s' after %.1fs"
          % (test.message, took))
    # A hot nozzle is cooled down first, and nothing judges it meanwhile
    test, heater = nozzle_test(temp=200.)
    heater.trip = "ignored"
    events = {5.: lambda: check(test.stage == "cooldown" and heater.cooling
                                and not heater.engaged
                                and heater.targets == [0.],
                                "the cooldown"),
              6.: lambda: setattr(heater, 'trip', None)}
    run(test, heater, events)
    check(test.result == hs.PASSED, "hot nozzle: %s" % (test.message,))
    check(heater.log == ["cooling 1", "cooling 0", "engage", "disengage"]
          and heater.targets == [0., 290., 0.], "log %s" % (heater.log,))
    # ... and so is one that is being heated: the test turns it off
    test, heater = nozzle_test(temp=200.)
    heater.target = 220.
    took = run(test, heater)
    check(test.result == hs.PASSED and took < 200.
          and heater.targets == [0., 290., 0.],
          "a nozzle that is heated: %s after %.0fs" % (test.message, took))
    # ... but not for ever
    test, heater = nozzle_test(temp=200.)
    heater.loss = 0.
    took = run(test, heater)
    check(test.result == hs.SKIPPED and "still at 200C" in test.message
          and abs(took - 900.) < 1. and not heater.cooling
          and heater.targets == [0.], "a nozzle that stays hot: %s"
          % (test.message,))
    # No reading: wait for one
    test, heater = nozzle_test()
    heater.reading = False
    events = {3.: lambda: check(test.stage == "setup", "no reading"),
              4.: lambda: setattr(heater, 'reading', True)}
    run(test, heater, events)
    check(test.result == hs.PASSED, "late reading: %s" % (test.message,))
    # ... but not for ever: neither at the start nor while it cools down
    for make, temp in ((nozzle_test, 25.), (nozzle_test, 200.),
                       (bed_test, 25.), (bed_test, 60.)):
        for at in (0., 2.):
            test, heater = make(temp=temp)
            heater.loss = 0.0001
            heater.rate = 0. if temp > 40. else heater.rate
            events = {at: lambda: setattr(heater, 'reading', False)}
            took = run(test, heater, events)
            check(test.result == hs.FAILED and took < at + 31.
                  and heater.target == 0.,
                  "no reading from %.0fs on, at %.0fC: %s after %.0fs"
                  % (at, temp, test.message, took))
    # A nozzle that leaves the head is not waited for, read or not
    for temp, reading in ((25., False), (200., True), (200., False)):
        test, heater = nozzle_test(temp=temp)
        heater.reading = reading
        took = run(test, heater, {5.: lambda: setattr(heater, 'held', False)})
        check(test.result == hs.SKIPPED and "left the head" in test.message
              and abs(took - 5.) < 0.3 and heater.target == 0.
              and not heater.cooling,
              "a nozzle that left at %.0fC, read %s: %s after %.1fs"
              % (temp, reading, test.message, took))
    # The coil takes too much current: off at once
    test, heater = nozzle_test()
    heater.current = 2.6
    took = run(test, heater)
    check(test.result == hs.FAILED and "drew 2.60A" in test.message
          and took < 0.5 and heater.target == 0. and not heater.engaged,
          "too much current: %s" % (test.message,))
    # ... or too little, which is only known at the end
    test, heater = nozzle_test()
    heater.current = 1.6
    run(test, heater)
    check(test.result == hs.FAILED and "drew only 1.60A" in test.message
          and heater.temp > 250., "too little current: %s" % (test.message,))
    # A heater that does not heat, or too slowly
    test, heater = nozzle_test(rate=0.)
    took = run(test, heater)
    check(test.result == hs.FAILED and "isn't heating" in test.message
          and abs(took - 5.) < 0.3, "a dead heater: %s after %.1fs"
          % (test.message, took))
    test, heater = nozzle_test(rate=3.)
    took = run(test, heater)
    check(test.result == hs.FAILED and "isn't heating" in test.message
          and took < 11., "a weak heater: %s" % (test.message,))
    # One that is fast enough for that, but does not get there in time
    test, heater = nozzle_test(rate=6.)
    heater.loss = 0.
    events = {20.: lambda: setattr(heater, 'rate', 0.)}
    test.watch.temp_increase = 0.
    took = run(test, heater, events)
    check(test.result == hs.FAILED and "didn't reach 290C in 60s"
          in test.message, "a slow heater: %s" % (test.message,))
    # Thermal protection: its verdict is the result
    test, heater = nozzle_test()
    events = {4.: lambda: setattr(heater, 'trip', "thermal runaway")}
    took = run(test, heater, events)
    check(test.result == hs.FAILED and test.message == "thermal runaway"
          and took < 4.3 and heater.target == 0.,
          "a trip: %s" % (test.message,))
    # ... unless the nozzle is gone: that is no broken heater
    test, heater = nozzle_test()
    def lose():
        heater.trip, heater.present = "thermal runaway", False
    run(test, heater, {4.: lose})
    check(test.result == hs.SKIPPED and "left the head" in test.message,
          "a trip without a nozzle: %s" % (test.message,))
    test, heater = nozzle_test()
    run(test, heater, {4.: lambda: setattr(heater, 'held', False)})
    check(test.result == hs.SKIPPED and "left the head" in test.message
          and heater.target == 0. and not heater.engaged,
          "a lost nozzle: %s" % (test.message,))
    # A nozzle that leaves its target has to settle again
    test, heater = nozzle_test()
    def disturb():
        check(test.residency_start is not None, "no residency")
        heater.temp -= 10.
    took = run(test, heater, {pass_time - 2.: disturb})
    check(test.result == hs.PASSED and took > pass_time + 2.,
          "a disturbed nozzle: %.1fs and not %.1fs" % (took, pass_time))

def bed_test(**kw):
    kw.setdefault('rate', 0.4)
    kw.setdefault('regulated', False)
    heater = FakeHeater(**kw)
    heater.loss = 0.002
    return hs.BedTest(dict(BED_PARAMS), heater), heater

def test_bed():
    test, heater = bed_test()
    took = run(test, heater)
    check(test.result == hs.PASSED, "bed: %s" % (test.message,))
    check(heater.targets == [0., 110., 0.] and not heater.full_power
          and heater.log == ["full power 1", "full power 0"],
          "log %s" % (heater.log,))
    check("C after 60s at full power" in test.message
          and 50. < heater.temp < 75., "message '%s'" % (test.message,))
    # A warm bed is waited for
    test, heater = bed_test(temp=45.)
    heater.loss = 0.02
    events = {5.: lambda: check(test.stage == "cooldown"
                                and heater.targets == [0.], "the cooldown"),
              30.: lambda: setattr(heater, 'loss', 0.002)}
    run(test, heater, events)
    check(test.result == hs.PASSED, "warm bed: %s" % (test.message,))
    # ... and so is one that is being heated: the test turns it off
    test, heater = bed_test(temp=45.)
    heater.target = 60.
    took = run(test, heater)
    check(test.result == hs.PASSED and took < 600.
          and heater.targets == [0., 110., 0.],
          "a bed that is heated: %s after %.0fs" % (test.message, took))
    # Too little or too much heat in the time
    test, heater = bed_test(rate=0.12)
    run(test, heater)
    check(test.result == hs.FAILED and "50C to 75C is expected"
          in test.message and heater.temp < 50. and not heater.full_power
          and heater.target == 0., "a weak bed: %s" % (test.message,))
    test, heater = bed_test(rate=0.8)
    run(test, heater)
    check(test.result == hs.FAILED and heater.temp > 75.,
          "a strong bed: %s" % (test.message,))
    # None at all
    test, heater = bed_test(rate=0.)
    took = run(test, heater)
    check(test.result == hs.FAILED and "isn't heating (less than 2C in 45s)"
          in test.message and abs(took - 45.) < 0.3
          and not heater.full_power, "a dead bed: %s" % (test.message,))
    # A test that is given up
    test, heater = bed_test()
    for i in range(300):
        heater.advance(STEP)
        test.step(1000. + i * STEP)
    check(test.stage in ("preheat", "heat") and heater.full_power, "stage")
    test.teardown()
    test.teardown()
    check(heater.target == 0. and heater.log
          == ["full power 1", "full power 0"], "teardown: %s" % (heater.log,))

# The target of the nozzle stays below the highest temperature that the
# nozzle may have: at that limit itself the first tenth of a degree above
# the target shuts the printer down (the first printer, 2026-12-18)
class FakeHead:
    def __init__(self, max_target):
        self.max_target = max_target
    def get_max_target_temp(self):
        return self.max_target

def test_target_below_limit():
    obj = object.__new__(hs.IndxHeaterSelftest)
    obj.running = False
    obj.results = {"nozzle": None, "bed": None}
    obj.messages = {"nozzle": "", "bed": ""}
    for target, margin, limit, want in (
            (290., 10., 290., 280.), (290., 10., 320., 290.),
            (250., 10., 290., 250.), (290., 0., 290., 290.),
            (290., 10., 285., 275.)):
        obj.nozzle_params = dict(NOZZLE_PARAMS, target_temp=target,
                                 max_temp_margin=margin)
        obj.head = FakeHead(limit)
        got = obj._get_nozzle_params()['target_temp']
        check(got == want, "a target of %.0fC with a limit of %.0fC and a"
              " margin of %.0fC is %.0fC, not %.0fC"
              % (target, limit, margin, got, want))
        check(obj.get_status(0.)['nozzle_target'] == want, "the status")
        check(obj.nozzle_params['target_temp'] == target,
              "the configured target is changed")

# The test is refused in a print and in a pause of one, of a file or of
# a host (#236), before it changes anything: it turns the bed off and
# parks the tool, which the print needs as they were when it is resumed.
# So it is while somebody may have a hand at a tool or at the head (#332)
def test_refused_in_print():
    class CommandError(Exception):
        pass
    class Started(Exception):
        pass
    class Status:
        def __init__(self, **status):
            self.status = status
        def get_status(self, eventtime):
            return self.status
    class GcodeIO:
        moves_read = 0
    class Reactor:
        def monotonic(self):
            return 0.
    class Printer:
        def __init__(self, objects):
            self.objects = objects
        def lookup_object(self, name, default=None):
            return self.objects.get(name, default)
        def send_event(self, event, *params):
            pass
    class Gcmd:
        error = CommandError
        def get_int(self, name, default=None, **limits):
            return {'NOZZLE': 0}.get(name, default)
    def selftest(state="standby", paused=False, streamed=False,
                 idle="Ready", changer=True, moves=0, calibrating=None,
                 macros={}, refusal="print is running or paused"):
        gcode_io = GcodeIO()
        printer = Printer({
            'print_stats': Status(state=state),
            'pause_resume': Status(is_paused=paused),
            'idle_timeout': Status(state=idle), 'gcode_io': gcode_io})
        for name, status in macros.items():
            printer.objects["gcode_macro " + name] = Status(**status)
        if changer:
            tc = object.__new__(indx_toolchanger.IndxToolchanger)
            tc.printer, tc.reactor = printer, Reactor()
            tc._init_stream()
            tc.calibrating = calibrating
            if streamed:
                # (what the last check of the stream saw)
                tc._start_host_print(False)
            printer.objects['indx_toolchanger'] = tc
        # (what a host sent since then)
        gcode_io.moves_read += moves
        obj = object.__new__(hs.IndxHeaterSelftest)
        obj.printer, obj.reactor, obj.running = printer, Reactor(), False
        # (the bed is the first thing that it looks at)
        def started():
            raise Started()
        obj._lookup_bed = started
        try:
            obj.cmd_INDX_HEATER_SELFTEST(Gcmd())
        except CommandError as e:
            check(refusal in str(e) and not obj.running, "error %s" % (e,))
            return False
        except Started:
            return True
        raise SystemExit("FAIL the test did nothing")
    check(selftest() and selftest(idle="Printing")
          and selftest(changer=False), "a test with no print is refused")
    # Typed in the terminal of a host after a G28 or a few moves that the
    # last check did not see: that is no print (the review of #248)
    check(selftest(moves=3, idle="Printing"), "a test that came from"
          " the terminal of a host is refused")
    for kwargs in ({'state': "printing", 'idle': "Printing"},
                   {'state': "paused", 'paused': True}, {'paused': True},
                   {'streamed': True, 'idle': "Printing"},
                   # (a print that began since the last check, #299)
                   {'moves': 22, 'idle': "Printing"},
                   {'state': "paused", 'changer': False},
                   {'state': "printing", 'changer': False}):
        check(not selftest(**kwargs), "a test in a print: %s" % (kwargs,))
    # Something waits for hands-on work, and how to end it is told
    waiting = {'LOAD_FILAMENT': {'waiting': False, 'check': False},
               'COLD_PULL': {'step': "none"},
               'CALIBRATE_PRINTER': {'step': "none"}}
    check(selftest(macros=waiting), "a test while nothing waits is refused")
    for name, status, refusal in (
            ('LOAD_FILAMENT', {'waiting': True}, "_LOAD_FILAMENT_ABORT"),
            ('COLD_PULL', {'step': "pull"}, "_COLD_PULL_ABORT"),
            ('CALIBRATE_PRINTER', {'step': "docks"}, "_CAL_STOP")):
        check(not selftest(macros=dict(waiting, **{name: status}),
                           refusal=refusal), "a test while %s waits" % (name,))
    check(not selftest(calibrating=2, refusal="INDX_DOCK_ABORT"),
          "a test while a dock is measured")

# A test that is refused when it has begun, before a heater is tested - the
# head is locked out after a thermal fault, or holds a nozzle that nobody
# knows - has tested nothing.  That is kept for the heaters that it was
# asked for, with the reason, in the place of what an earlier test found:
# the question of selftest.cfg shows what is kept a second after its
# command, whatever came of that (#566).  Returns the section and the error
# of its command, which klippy's own parser has read.  (no_mode: a head
# that doesn't take the mode of the test, once the test has begun.)
def refused_test(lockout=True, unknown=False, no_mode=False, before={},
                 **params):
    CommandError = gcode.CommandError
    class Status:
        def get_status(self, eventtime):
            return {'state': "standby"}
    class Reactor:
        def monotonic(self):
            return 0.
    class Changer:
        tool_count = 8
        def print_or_pause(self):
            return False
        def get_hands_on(self):
            return None
        def _check_usable(self):
            if unknown:
                raise CommandError("The INDX head is holding a nozzle, but"
                                   " the printer doesn't know which one")
        def get_held_tool(self):
            return True, 2
    class Printer:
        command_error = CommandError
        objects = {'print_stats': Status(), 'indx_toolchanger': Changer()}
        def lookup_object(self, name, default=None):
            return self.objects.get(name, default)
        def is_shutdown(self):
            return False
    class Head:
        state, fault_lockout, heater = "ready", lockout, object()
        def set_selftest_mode(self, enable):
            # (indx_head.py, when its settings are not acknowledged)
            if enable and no_mode:
                raise CommandError("the INDX head didn't accept its"
                                   " settings")
        def get_max_target_temp(self):
            return 290.
    class Bed:
        max_temp = 120.
    class Gcode:
        def respond_info(self, msg, log=True):
            pass
        respond_raw = respond_info
    command = "INDX_HEATER_SELFTEST"
    params = {key: str(value) for key, value in params.items()}
    gcmd = gcode.GCodeCommand(Gcode(), command, " ".join(
        [command] + ["%s=%s" % param for param in sorted(params.items())]),
                              params, False)
    obj = object.__new__(hs.IndxHeaterSelftest)
    obj.printer, obj.reactor, obj.running = Printer(), Reactor(), False
    obj.name, obj.head = "indx_heater_selftest", Head()
    obj.nozzle_params = dict(NOZZLE_PARAMS, max_temp_margin=10.)
    obj.bed_params = dict(BED_PARAMS)
    obj.results = {"nozzle": before.get('nozzle'), "bed": before.get('bed')}
    obj.messages = {name: "found %s earlier" % (result,)
                    for name, result in before.items()}
    for name in obj.results:
        obj.messages.setdefault(name, "")
    obj._lookup_bed = Bed
    try:
        obj.cmd_INDX_HEATER_SELFTEST(gcmd)
    except CommandError as e:
        return obj, str(e)
    raise SystemExit("FAIL the heater test was not refused")

def test_refused_before_a_test():
    for what, kwargs, reason in (
            ("a head that is locked out", {}, "The INDX head has faults"),
            ("a nozzle that nobody knows",
             {'lockout': False, 'unknown': True},
             "doesn't know which one")):
        for before in ({}, {'bed': "passed", 'nozzle': "failed"}):
            obj, error = refused_test(before=before, **kwargs)
            status = obj.get_status(0.)
            check(reason in error and not status['running']
                  and (status['bed'], status['nozzle']) == ("skipped",) * 2
                  and status['bed_message'] == "the test didn't start"
                  and status['nozzle_message'] == error,
                  "%s, after %s: '%s', and the section has the bed as %s"
                  " (%s) and the nozzle as %s (%s)"
                  % (what, before or "no test", error, status['bed'],
                     status['bed_message'], status['nozzle'],
                     status['nozzle_message']))
    # A heater that was not asked for keeps what it had
    obj, error = refused_test(before={'bed': "passed"}, BED=0)
    status = obj.get_status(0.)
    check((status['bed'], status['bed_message'], status['nozzle'])
          == ("passed", "found passed earlier", "skipped"),
          "the nozzle alone: %s" % (status,))
    # A TOOL that is no tool is a parameter that the command can't mean, as
    # a BED=2 is: no test has begun, and what was kept stays, whatever
    # state the head is in
    kept = {'bed': "passed", 'nozzle': "passed"}
    for params, reason in (({'TOOL': 8}, "TOOL must have maximum of 7"),
                           ({'TOOL': -1}, "TOOL must have minimum of 0"),
                           ({'TOOL': "two"}, "unable to parse two"),
                           ({'BED': 2}, "BED must have maximum of 1")):
        for lockout in (False, True):
            obj, error = refused_test(lockout=lockout, before=kept, **params)
            status = obj.get_status(0.)
            check(reason in error and not status['running']
                  and (status['bed'], status['nozzle']) == ("passed",) * 2
                  and status['bed_message'] == status['nozzle_message']
                  == "found passed earlier",
                  "%s after a test that passed, head locked out %s: '%s',"
                  " and the section has the bed as %s (%s) and the nozzle"
                  " as %s (%s)"
                  % (params, lockout, error, status['bed'],
                     status['bed_message'], status['nozzle'],
                     status['nozzle_message']))
    # A head that doesn't take the mode of the test: the test has begun,
    # and neither heater keeps what an earlier test found of it
    for before in (kept, {}):
        obj, error = refused_test(lockout=False, no_mode=True, before=before)
        status = obj.get_status(0.)
        check("didn't accept its settings" in error and not status['running']
              and (status['bed'], status['nozzle']) == ("failed",) * 2
              and status['bed_message'] == status['nozzle_message']
              == "the test didn't finish",
              "a head that doesn't take the test mode, after %s: '%s', and"
              " the section has the bed as %s (%s) and the nozzle as %s (%s)"
              % (before or "no test", error, status['bed'],
                 status['bed_message'], status['nozzle'],
                 status['nozzle_message']))

if __name__ == "__main__":
    test_refused_in_print()
    print("ok   refused in a print and in a pause of one")
    test_refused_before_a_test()
    print("ok   refused before a heater is tested")
    test_target_below_limit()
    print("ok   the nozzle's target stays below its limit")
    test_watch()
    print("ok   heating watch")
    test_nozzle()
    print("ok   nozzle heater test")
    test_bed()
    print("ok   bed heater test")
