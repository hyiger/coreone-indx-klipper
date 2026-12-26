#!/usr/bin/env python3
# A head that was put into a dock by hand (INDX_DOCK_CALIBRATE) is there
# until the motors have taken it out or somebody says that it is out
# (INDX_DOCK_ASIDE): also after the calibration was given up, after an
# error, and after a restart of klippy.  Nothing homes, moves a tool or
# starts a print before, whoever sends it.
#
# With the tool changer, the table of the commands (indx_gate.py) and the
# homes as they are; the motors and the steps are made up.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, logging, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
import homing_override_test as homes
from extras import indx_gate, indx_toolchanger

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# A printer whose state file is kept from one start to the next
class Bench(homes.DirectHomes):
    def __init__(self, state_file, homed="xy"):
        homes.DirectHomes.__init__(self, homed)
        tc = self.changer
        tc.state_file = state_file
        tc.stored = tc._read_state()
        tc.head_in_dock = tc.stored.get('head_in_dock')
        tc.tool, tc.verified, tc.unknown_nozzle = None, True, False
        tc.head_open = True
        tc._look = lambda fresh=True: None
        tc.get_change_waits = lambda fresh=True: None
        tc._get_left_change = lambda: None
        tc._ensure_xy_homed = lambda: None
        tc._goto_dock_front = lambda dock: self.did.append("front")
        tc._reset_gcode_position = lambda: None
        tc._move = lambda x=None, y=None, z=None, speed=None: (
            self.did.append("retreat" if y is None or y > 0. else "push"))
        tc.reactor = homes.Reactor()
        self.motors = self.printer.objects['stepper_enable']
        # (homed, but not after a restart with a hand on the head)
        self.motors.set_motors_enable(["stepper_x", "stepper_y"],
                                      tc.head_in_dock is None)
        self.commands.update({
            name: getattr(tc, "cmd_" + name) for name in (
                "INDX_DOCK_CALIBRATE", "INDX_DOCK_ACCEPT", "INDX_DOCK_ABORT",
                "INDX_DOCK_ASIDE", "INDX_PARK_NOZZLE")})
        tc.print_or_pause = lambda *args, **kwargs: False
        self.asked = 0
        def asks():
            self.asked += 1
        self.printer.register_event_handler("indx_beeper:asks", asks)
        del self.did[:]
    def ok(self, name, **params):
        error = self.home(name, **params)
        check(error is None, "%s %s: %s" % (name, params, error))
    def refused(self, name, text, **params):
        del self.did[:]
        error = self.home(name, **params)
        check(error is not None and text in error, "%s %s: %s"
              % (name, params, error))
        check(not self.did, "%s was refused after %s" % (name, self.did))
    def motors_on(self):
        return any(self.motors.steppers.values())
    # What a home, a tool change and a print that is to start say
    def held(self, dock, what):
        text = "still be in dock %d" % (dock,)
        for name in ("COREXY_HOME", "COREXY_HOME_CALIBRATE", "PRECISE_HOME",
                     "MSCNT_HOME", "INDX_PARK_NOZZLE"):
            self.refused(name, text)
        self.refused("INDX_DOCK_CALIBRATE", text, DOCK="5")
        try:
            self.changer._check_usable()
            check(False, "%s: a tool change" % (what,))
        except gcode.CommandError as e:
            check(text in str(e), "%s: %s" % (what, e))
        waits = self.changer.get_unfinished()
        check(waits is not None and text in waits and "INDX_DOCK_ASIDE"
              in waits, "%s: a print starts: %s" % (what, waits))
        check(self.changer.head_in_dock == dock and self.saved() == dock,
              "%s: %s, saved %s" % (what, self.changer.head_in_dock,
                                    self.saved()))
    def free(self, what):
        check(self.changer.head_in_dock is None and self.saved() is None
              and self.changer.get_unfinished() is None,
              "%s: still in dock %s, saved %s"
              % (what, self.changer.head_in_dock, self.saved()))
        self.changer._check_usable()
        del self.did[:]
        self.ok("COREXY_HOME")
        check("home" in self.did, "%s: no home" % (what,))
    def saved(self):
        with open(self.changer.state_file) as f:
            return json.load(f).get('head_in_dock')

def in_dock(state_file, dock=2):
    bench = Bench(state_file)
    bench.ok("INDX_DOCK_CALIBRATE", DOCK=str(dock))
    check(bench.changer.calibrating == dock and not bench.motors_on()
          and bench.saved() == dock, "the head is not out of hand")
    # (somebody has to push it: a beep, klippy/extras/indx_beeper.py)
    check(bench.asked == 1, "it asked %d times" % (bench.asked,))
    return bench

def test_abort(state_file):
    bench = in_dock(state_file)
    bench.refused("INDX_DOCK_ASIDE", "is being calibrated by hand")
    bench.refused("INDX_DOCK_ABORT", "dock 2 is the one waiting", DOCK="3")
    check(bench.changer.calibrating == 2, "another dock was given up")
    bench.ok("INDX_DOCK_ABORT", DOCK="2")
    bench.held(2, "given up")
    # Klippy starts anew: twice, as nobody has touched the head
    for i in range(2):
        bench = Bench(state_file)
        bench.held(2, "after a restart")
    bench.refused("INDX_DOCK_ASIDE", "dock 2 is the one waiting", DOCK="3")
    bench.held(2, "the answer about another dock")
    # Nobody has moved a head that the motors hold
    for motor in ("stepper_x", "stepper_y"):
        bench.motors.set_motors_enable([motor], True)
        del bench.did[:]
        error = bench.home("INDX_DOCK_ASIDE", DOCK="2")
        check("motors were on" in str(error) and bench.did == ["motors off"]
              and not bench.motors_on(), "%s on: %s, %s"
              % (motor, error, bench.did))
        bench.held(2, "the motors were on")
    bench.ok("INDX_DOCK_ASIDE", DOCK="2")
    bench.free("out of the dock")
    bench.ok("INDX_DOCK_ASIDE")
    Bench(state_file).free("... and after a restart")

# The power goes, or the cable, with a hand on the head
def test_restart(state_file):
    in_dock(state_file, 7)
    bench = Bench(state_file)
    check(bench.changer.calibrating is None, "it is still calibrated")
    bench.held(7, "a restart in the calibration")
    bench.ok("INDX_DOCK_ASIDE")
    bench.free("... and out of the dock")

def test_accept(state_file):
    bench = in_dock(state_file)
    bench.refused("INDX_DOCK_ACCEPT", "dock 2 is the one waiting", DOCK="3")
    # The motors were turned on: they go off again, and nothing is measured
    for motor in ("stepper_x", "stepper_y"):
        bench.motors.set_motors_enable([motor], True)
        del bench.did[:]
        error = bench.home("INDX_DOCK_ACCEPT", DOCK="2")
        check(error is not None and "motors were on" in error
              and bench.did == ["motors off"] and not bench.motors_on(),
              "%s on: %s, %s" % (motor, error, bench.did))
        check(bench.changer.calibrating == 2 and bench.saved() == 2,
              "the calibration is over")
    bench.ok("INDX_DOCK_ACCEPT", DOCK="2")
    check(2 in bench.changer.docks, "not measured")
    bench.free("measured")
    bench = in_dock(state_file)
    bench.ok("INDX_DOCK_ACCEPT")
    bench.free("measured, without the number")

def test_accept_fails(state_file):
    # Nothing was in the way: the head has backed out all the same
    bench = in_dock(state_file)
    bench.changer._stall_move = lambda pos, speed: False
    error = bench.home("INDX_DOCK_ACCEPT")
    check("didn't come to a stop" in str(error), str(error))
    bench.free("no stop in the dock")
    # An error on the way: it may be there yet, and is to be pushed out
    def fails(*args, **kwargs):
        raise gcode.CommandError("no answer of a driver")
    for step in ("_stall_move", "_move"):
        bench = in_dock(state_file)
        setattr(bench.changer, step, fails)
        error = bench.home("INDX_DOCK_ACCEPT")
        check("no answer" in str(error) and not bench.motors_on(),
              "%s: %s, motors %s" % (step, error, bench.motors.steppers))
        bench.held(2, "%s fails" % (step,))
        bench.ok("INDX_DOCK_ASIDE")

    # The printer is shut down on the way out: the wait for the moves ends
    # without an error, and the head may have come nowhere
    bench = in_dock(state_file)
    def shutdown():
        bench.printer.is_shutdown = lambda: True
    bench.toolhead.wait_moves = shutdown
    error = bench.home("INDX_DOCK_ACCEPT")
    check("printer shut down" in str(error) and bench.saved() == 2
          and 2 not in bench.changer.docks, "a shutdown on the way out: %s,"
          " saved %s" % (error, bench.saved()))
    Bench(state_file).held(2, "after a shutdown on the way out")

def test_state_file(state_file):
    # What cannot be noted does not begin
    bench = Bench(state_file)
    bench.changer.state_file = os.path.join(state_file, "no", "such")
    error = bench.home("INDX_DOCK_CALIBRATE", DOCK="2")
    check("Unable to write" in str(error) and bench.motors_on()
          and bench.changer.calibrating is None
          and bench.changer.head_in_dock is None,
          "%s, %s" % (error, bench.motors.steppers))
    # A tool that is noted meanwhile, and a file of before this
    bench = in_dock(state_file)
    bench.ok("INDX_DOCK_ABORT")
    bench.changer._write_state(3)
    check(bench.changer._read_state() == {
        'tool': 3, 'changing': False, 'head_in_dock': 2}, "the state")
    for text, want in (('{"tool": 3, "changing": false}', (3, None)),
                       ('{"tool": 3, "head_in_dock": 8}', (None, None)),
                       ('{"tool": 3, "head_in_dock": "2"}', (None, None))):
        with open(state_file, "w") as f:
            f.write(text)
        state = bench.changer._read_state()
        check((state.get('tool'), state.get('head_in_dock')) == want,
              "%s: %s" % (text, state))
    os.unlink(state_file)

# What somebody sends (indx_gate.py): only the calibration, whose question
# it is, and what ends it
def test_commands(state_file):
    bench = in_dock(state_file)
    bench.ok("INDX_DOCK_ABORT")
    gate = object.__new__(indx_gate.IndxGate)
    gate.printer, gate.gcode, gate.changer = (
        bench.printer, bench.gcode, bench.changer)
    bench.printer.objects['pause_resume'] = homes.Value()
    bench.changer.current_job = lambda fresh=True: (0, None, "none")
    gate.exceptions = {}
    gate.rules = rules = indx_gate.build_rules(8)
    asks = [name for name, (rule, may_wait) in rules.items()
            if indx_gate.ASIDE in may_wait]
    check("CALIBRATE_PRINTER" in asks and "_CAL_DOCK_ASIDE" in asks
          and not [n for n in asks if "CAL" not in n], "asks: %s" % (asks,))
    count = 0
    for name, (rule, may_wait) in rules.items():
        if rule not in (indx_gate.IDLE, indx_gate.ANSWER, indx_gate.HEAD,
                        indx_gate.PRINT):
            # (these do not move the head)
            continue
        reason = gate.refusal(name, None)
        check((reason is None) == (name in asks), "%s: %s" % (name, reason))
        check(reason is None or "still be in dock 2" in reason,
              "%s: %s" % (name, reason))
        count += 1
    check(rules["INDX_DOCK_ASIDE"][0] == indx_gate.FREE and count > 80,
          "%d commands" % (count,))

def main():
    logging.disable(logging.CRITICAL)
    for test in (test_abort, test_restart, test_accept, test_accept_fails,
                 test_state_file, test_commands):
        with tempfile.TemporaryDirectory() as path:
            test(os.path.join(path, "indx_toolchanger.state"))
        print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
