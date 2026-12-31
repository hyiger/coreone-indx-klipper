#!/usr/bin/env python3
# A head that was put into a dock by hand (INDX_DOCK_CALIBRATE) is there
# until the motors have taken it out or somebody says that it is out
# (INDX_DOCK_ASIDE): also after the calibration was given up, after an
# error, and after a restart of klippy.  Nothing homes, moves a tool or
# starts a print before, whoever sends it.  The same for a tool change that
# is cut short in the last dock, whose way out of there is through the
# waste bin; one that comes to its end leaves no note, and writes no more
# than it did.
#
# And the moves into a dock that end at a stall are made as fast as they
# are meant to be, whatever velocity limit is set.
#
# With the tool changer, the table of the commands (indx_gate.py) and the
# homes as they are; the motors and the steps are made up.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, logging, os, sys, tempfile
from unittest import mock

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
import homing_override_test as homes
from extras import indx_chamber_vent, indx_gate, indx_toolchanger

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

# Whether the head may go over the bed from where it is, for a spool join
# whose tool change failed: from the front of the docks on, homed, and not
# while it may still be in one.  The status says the same (out_of_docks),
# for the homing script and for a screen: they went by a line that a dock
# which was calibrated a little in front of its place is beyond (#550)
def test_out_of_docks(state_file):
    bench = Changing(state_file, 3)
    tc, pos = bench.changer, bench.toolhead.pos
    # (what the status has besides)
    tc._init_stream()
    tc.notice, tc.finish_lock = None, 0.
    tc.extruded, tc.extruded_id = [0.] * 8, "0"
    def is_out(out, what):
        said = tc.get_status(0.).get('out_of_docks')
        check(tc.is_out_of_docks() == out and said is out, "%s: %s, and the"
              " status says %s" % (what, tc.is_out_of_docks(), said))
    tc.docks = [None] + list(tc.nominal_docks[1:])
    tc.docks[5] = (tc.docks[5][0], tc.docks[5][1] - 1.)
    front = tc.docks[3][1] + tc.safe_y_offset
    # (dock 5 has the smallest Y: from its front on the head is out, also
    # in front of the other docks and of one that is not calibrated)
    for x, y, out in ((111., front, True), (111., front - 1., True),
                      (111., front - 1.1, False),
                      (111., tc.docks[3][1], False), (125., 190., True),
                      (0., front - 1., True), (0., front - 1.1, False),
                      (185., front - 1., True), (185., front - 1.1, False)):
        pos[:2] = [x, y]
        is_out(out, "at X%s Y%s" % (x, y))
    # (after a change, one that went through, and one that failed)
    pos[:2] = [125., 80.]
    bench.ok("CHANGE", TO="4")
    is_out(True, "after a change: at %s" % (pos,))
    pos[:2] = [125., 80.]
    tc.head_in_dock = 7
    is_out(False, "it may still be in dock 7")
    tc.head_in_dock = None
    for axis in "xy":
        bench.toolhead.homed.discard(axis)
        check(not tc.is_xy_homed(), "%s is homed" % (axis,))
        is_out(False, "%s is not homed" % (axis,))
        bench.toolhead.homed.add(axis)
    check(tc.is_xy_homed(), "not homed again")
    is_out(True, "homed again")
    # A pick and a park at the last dock end with a step aside, in front of
    # the dock beside it: that one is not just where the last one is
    tc.docks[7] = (tc.docks[7][0], tc.docks[7][1] - 1.3)
    bench.ok("CHANGE")
    for params in ({'TO': "7"}, {}):
        bench.ok("CHANGE", **params)
        what = "after a %s of tool 7" % ("pick" if params else "park",)
        check(abs(pos[0] - (tc.docks[7][0] - tc.home_clearance)) < .001
              and abs(pos[1] - (tc.docks[7][1] + tc.safe_y_offset)) < .001,
              "%s: at %s" % (what, pos))
        is_out(True, "%s: at %s" % (what, pos))
    # A printer whose docks are not calibrated yet has them where they are
    # expected, and a klippy that has not connected knows of no head: the
    # status is asked then as well
    tc.docks = [None] * 8
    for y, out in ((front, True), (front - .1, False)):
        pos[:2] = [111., y]
        is_out(out, "no dock is calibrated, at Y%s" % (y,))
    pos[:2] = [125., 80.]
    toolhead, tc.toolhead = tc.toolhead, None
    said = tc.get_status(0.).get('out_of_docks')
    check(said is False, "before klippy has connected the status says %s"
          % (said,))
    tc.toolhead = toolhead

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
    # A file that is there and can't be read is no first start: what is in it
    # would be written over.  (No file at all is one.)
    with open(state_file, "w") as f:
        f.write('{"tool": 3}')
    for error, first in ((PermissionError(13, "denied"), False),
                         (OSError(5, "Input/output error"), False),
                         (FileNotFoundError(2, "no such file"), True)):
        def fails(*args):
            raise error
        with mock.patch.object(indx_toolchanger, "open", fails, create=True):
            try:
                state = bench.changer._read_state()
            except bench.printer.config_error as e:
                state = str(e)
        check(state == {'tool': None} if first
              else "Unable to read" in state, "%s: %s" % (error, state))
    os.unlink(state_file)

# A disk that is full when a tool change notes what it does
def test_not_noted(state_file):
    def full(tool, changing=False, dock=None):
        raise gcode.CommandError("Unable to write the state file")
    # At its beginning: nothing has moved, and the tool is still known
    for tool, params in ((3, {}), (3, {'TO': "5"}), (None, {'TO': "5"})):
        bench = Changing(state_file, tool)
        tc = bench.changer
        tc._write_state(tool)
        before, works = dict(tc.stored), tc._write_state
        with mock.patch.object(indx_toolchanger.os, "rename", side_effect=
                               OSError(28, "No space left on device")):
            error = bench.home("CHANGE", **params)
        check("Unable to write" in str(error) and tc.stored == before
              and not tc.is_unsaved, "%s, unsaved: %s, %s"
              % (error, tc.is_unsaved, tc.stored))
        del bench.moves[1:]
        tc._write_state = full
        error = bench.home("CHANGE", **params)
        check("Unable to write" in str(error) and not bench.moves[1:]
              and not bench.locked, "%s, moved: %s" % (error, bench.moves))
        check(tc.verified and tc.tool == tool and tc.stored == before
              and tc.head_in_dock is None,
              "tool %s: %s %s %s" % (tool, tc.verified, tc.tool, tc.stored))
        tc._write_state = works
        bench.ok("CHANGE", **params)
        to = int(params['TO']) if params else None
        check(tc.tool == to and tc.stored['tool'] == to,
              "after the disk had room: %s, %s" % (tc.tool, tc.stored))
    # At its end: the new tool is in the head, and used as that
    bench = Changing(state_file)
    tc = bench.changer
    rename, heats = os.rename, []
    def renames(path, to):
        if '"changing": false' in open(path).read():
            raise OSError(28, "No space left on device")
        rename(path, to)
    tc._set_heater, tc.targets = heats.append, [200. + t for t in range(8)]
    with mock.patch.object(indx_toolchanger.os, "rename", renames):
        error = bench.home("CHANGE", TO="5")
    check("Unable to write" in str(error) and tc.tool == 5 and tc.verified
          and tc.finish_lock == 1.2 and heats[-1:] == [205.],
          "%s: tool %s, %s, heater %s" % (error, tc.tool, tc.finish_lock,
                                          heats))
    # The same again moves nothing, and is in the file then (#519)
    check(tc._read_state()['tool'] is None, "written: %s"
          % (tc._read_state(),))
    moved = len(bench.moves)
    bench.ok("CHANGE", TO="5")
    check(len(bench.moves) == moved and tc._read_state() == {
        'tool': 5, 'changing': False, 'head_in_dock': None},
          "T5 again: %s" % (tc._read_state(),))
    # Klippy starts on a full disk.  The file is right, and T5 of the print that
    # follows has nothing to do
    bench = Changing(state_file, 5)
    tc = bench.changer
    tc._write_state(5)
    with mock.patch.object(indx_toolchanger.os, "rename", side_effect=
                           OSError(28, "No space left on device")):
        tc._startup_check(0.)
        moved = len(bench.moves)
        bench.ok("CHANGE", TO="5")
        check(len(bench.moves) == moved and tc.tool == 5, "moved")
        # A nozzle that somebody has put in: its lock is still to be tightened
        tc.finish_lock = 0.
        error = bench.home("INDX_SET_TOOL", TOOL="5")
        check("Unable to write" in str(error) and tc.tool == 5
              and tc.finish_lock == 1.2, "INDX_SET_TOOL: %s, %s" % (
                  error, tc.finish_lock))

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

# A tool changer whose picks and parks are the real ones, with a tool in
# the head or none.  writes: what was written, one after the other;
# stop(n): the power goes after the n-th move.
class Stopped(Exception):
    pass
class Changing(Bench):
    def __init__(self, state_file, tool=None):
        Bench.__init__(self, state_file)
        tc = self.changer
        tc.docks = dict(enumerate(tc.nominal_docks))
        tc.offsets = [(0., 0., 0.)] * 8
        tc.applied_offset, tc.targets = (0., 0., 0.), [0.] * 8
        tc.safe_y_offset, tc.unlock_y_offset = 28.6, 11.
        tc.travel_speed, tc.dock_speed, tc.open_head_speed = 300., 100., 250.
        tc.z_hop, tc.z_hop_speed, tc.home_clearance = 2., 10., 40.
        tc.bump_speed = tc.bump_current = None
        tc.bump_tolerance, tc.bump_retreat = .5, 25.
        tc.dock_dwell, tc.park_retries, tc.pickup_retries = 0., 2, 1
        tc.finish_lock_distance, tc.tool_mapping = 1.2, None
        tc.last_change = {'id': 0}
        tc.counts = {name: 0 for name in (
            'changes', 'print_picks', 'failed_changes', 'park_retries',
            'pickup_retries')}
        tc.e_stepper = tc.xy_steppers[0]
        tc.tool = tool
        class Quiet:
            state, status = "ready", {'nozzle_present': "present"}
            def set_temp(self, temp):
                pass
            def set_heater_inhibit(self, reason):
                pass
        tc.heater = tc.head = Quiet()
        nothing = lambda *args, **kwargs: None
        for name in ("_set_heater", "_enable_lock_motor", "_sync_bed_mesh",
                     "_open_head_moves"):
            setattr(tc, name, nothing)
        self.gcode.respond_info = nothing
        # The moves of the change alone, and where they end
        del tc._goto_dock_front, tc._move, tc._stall_move
        self.moves, self.stops_after = [], None
        self.toolhead.manual_move = self.move
        self.toolhead.get_status = lambda eventtime: {
            'homed_axes': "".join(sorted(self.toolhead.homed)),
            'axis_minimum': (-1., -34.5, -2.),
            'axis_maximum': (262., 206.5, 270.)}
        self.locked = []
        tc._lock_move = lambda dist, speed: self.locked.append(dist)
        for name in ("lock_distance", "unlock_distance", "lock_speed",
                     "partial_unlock_distance", "partial_unlock_speed",
                     "wiggle_distance", "wiggle_speed", "lock_current",
                     "wiggle_current"):
            setattr(tc, name, 1.)
        tc._nozzle_present = lambda expected: expected
        tc._is_printing = lambda: False
        self.writes, write = [], tc._write_state
        def noted(*args, **kwargs):
            write(*args, **kwargs)
            with open(state_file) as f:
                self.writes.append(json.load(f))
        tc._write_state = noted
        self.commands.update({
            'CHANGE': lambda gcmd: tc._change_tool(gcmd.get_int('TO', None)),
            'INDX_SET_TOOL': tc.cmd_INDX_SET_TOOL})
    def move(self, pos, speed):
        self.toolhead.pos[:len(pos)] = [
            old if new is None else new
            for old, new in zip(self.toolhead.pos, pos)]
        self.moves.append(tuple(self.toolhead.pos[:2]))
        if len(self.moves) == self.stops_after:
            raise Stopped()
    def in_dock(self, dock=7):
        x, y = self.toolhead.pos[:2]
        return abs(x - 37. * dock) < 1. and y < -.4 - .05

# What klippy finds that starts after a stop at each move of a change: the
# head is noted wherever it is in the last dock with a nozzle, and from
# there on nothing moves until somebody says that it is out
def test_change_cut_short(state_file):
    found = {}
    for tool, params in ((7, {}), (None, {'TO': "7"}), (7, {'TO': "2"}),
                         (2, {'TO': "7"}), (5, {'TO': "2"}),
                         (3, {'DOCK': "7"}), (3, {})):
        name = "INDX_PARK_NOZZLE" if tool == 3 else "CHANGE"
        dock = 7 if 7 in (tool, int(params.get('TO', 0)),
                          int(params.get('DOCK', 0))) else None
        what = "%s %s with tool %s" % (name, params, tool)
        stops = 0
        while True:
            stops += 1
            if os.path.exists(state_file):
                os.unlink(state_file)
            bench = Changing(state_file, tool)
            bench.changer._set_tool(tool)
            bench.stops_after = stops
            del bench.writes[:]
            homing = Homing(bench, lambda pos: pos)
            # (as at a shutdown: nothing is looked at or written any more)
            bench.printer.is_shutdown = lambda: (
                len(bench.moves) == bench.stops_after)
            error = None
            try:
                with homing:
                    error = bench.home(name, **params)
            except Stopped:
                pass
            check(error is None, "%s: %s" % (what, error))
            if len(bench.moves) < stops:
                break
            after = Bench(state_file)
            if bench.in_dock():
                after.held(7, "%s, stopped in dock 7" % (what,))
                after.ok("INDX_DOCK_ASIDE", DOCK="7")
                after.free("%s, and pushed out of dock 7" % (what,))
                found[what] = True
            else:
                check(after.changer.head_in_dock in (None, dock),
                      "%s: noted in dock %s" % (what, after.saved()))
        # It came to its end: no note, and as many writes as before (one
        # more where a nozzle is put into the last dock by its number,
        # which goes into it before the change begins)
        parts = 2 if params.get('TO') and tool is not None else 1
        want = 2 * parts
        if name == "INDX_PARK_NOZZLE":
            want = 3 + (dock is not None)
        check(len(bench.writes) == want, "%s writes %d times: %s"
              % (what, len(bench.writes), bench.writes))
        # (a nozzle parked by its number is in the dock from the first of
        # them to the last)
        check(name == "CHANGE" or [w.get('head_in_dock') for w in bench.writes]
              == [dock] * (want - 1) + [None], "%s writes %s"
              % (what, bench.writes))
        Bench(state_file).free("%s, to its end" % (what,))
    check(len(found) == 5, "stopped in dock 7 in %s" % (sorted(found),))

# The homing move into a dock, which ends where at() says
class Homing:
    speed = 50.
    def __init__(self, bench, at):
        self.bench, self.at = bench, at
        self.limits = []
    def HomingMove(self, printer, endstops):
        return self
    def homing_move(self, pos, speed, probe_pos=False, check_triggered=True):
        self.limits.append((speed, self.bench.toolhead.limits[0]))
        self.bench.move(self.at(pos), speed)
    def check_no_movement(self):
        return None
    def __enter__(self):
        self.real = indx_toolchanger.homing
        indx_toolchanger.homing = self
        rail = self.bench.toolhead.rails[1]
        rail.get_endstops, rail.get_homing_info = list, lambda: self
    def __exit__(self, *args):
        indx_toolchanger.homing = self.real

# An error, and klippy goes on: only a head that is still in there is held
def test_change_fails(state_file):
    def fails(*args):
        raise gcode.CommandError("no answer of a driver")
    for tool, params in ((7, {}), (None, {'TO': "7"})):
        bench = Changing(state_file, tool)
        bench.changer._lock_move = fails
        error = bench.home("CHANGE", **params)
        check("no answer" in str(error) and bench.in_dock(),
              "%s at %s" % (error, bench.toolhead.pos))
        bench.held(7, "an error in dock 7")
        # (the motors hold it there)
        error = bench.home("INDX_DOCK_ASIDE")
        check("motors were on" in str(error) and not bench.motors_on(),
              str(error))
        bench.ok("INDX_DOCK_ASIDE")
        bench.free("pushed out of dock 7")
        # In front of it, or in another dock: as it was
        for dock, name in ((7, "_nozzle_present"), (2, "_lock_move")):
            bench = Changing(state_file, dock)
            works = getattr(bench.changer, name)
            setattr(bench.changer, name, fails)
            error = bench.home("CHANGE")
            check("no answer" in str(error), str(error))
            check(bench.changer._read_state() == {
                'tool': None, 'changing': True, 'head_in_dock': None},
                  "an error: %s" % (bench.changer._read_state(),))
            setattr(bench.changer, name, works)
            bench.free("an error outside of dock 7")
    # Dock 7 is not free: the head has backed out of it by itself
    bench = Changing(state_file, 3)
    with Homing(bench, lambda pos: [pos[0], pos[1] + 11.] + pos[2:]):
        error = bench.home("INDX_PARK_NOZZLE", DOCK="7")
    check("Dock 7 isn't free" in str(error) and not bench.in_dock(),
          str(error))
    bench.free("dock 7 was not free")

# The motors feel a stall at the speed of a home, not at 30 mm/s
def test_velocity_limit(state_file):
    for limit in (30., 300.):
        for fails in (False, True):
            bench = Changing(state_file, 3)
            bench.toolhead.limits = limit, 5000.
            homing = Homing(bench, lambda pos: pos)
            if fails:
                def no_answer(pos):
                    raise gcode.CommandError("no answer of a driver")
                homing.at = no_answer
            with homing:
                error = bench.home("INDX_PARK_NOZZLE", DOCK="2")
                bench.changer._stall_move([74., -41., 0., 0.], 50.)
            check((error is not None) == fails, str(error))
            check(homing.limits == [(50., max(limit, 50.))] * 2,
                  "at a limit of %s: %s" % (limit, homing.limits))
            check(bench.toolhead.limits == (limit, 5000.), "it leaves %s"
                  % (bench.toolhead.limits,))

# Whoever measures at the extruder (indx_stuck_filament.py) is told when a
# tool change begins and when it is over, also when it fails: no turn of the
# lock is outside of that.  The lever of the chamber vent is two changes.
def test_change_event(state_file):
    def bench(tool, fails_at):
        if os.path.exists(state_file):
            os.unlink(state_file)
        bench = Changing(state_file, tool)
        told, turns = [], []
        bench.printer.register_event_handler("indx_toolchanger:change",
                                             told.append)
        def lock_move(dist, speed):
            turns.append(told[-1:] == [True])
            if len(turns) == fails_at:
                raise gcode.CommandError("no answer of a driver")
        bench.changer._lock_move = lock_move
        return bench, told, turns
    def over(what, error, fails_at, told, turns, changes=1):
        failed = fails_at is not None and len(turns) >= fails_at
        check((error is not None) == failed, "%s: %s" % (what, error))
        check(all(turns), "%s: the lock turns outside of it" % (what,))
        check(told == [True, False] * (len(told) // 2)
              and (0 < len(told) if failed else len(told) == 2 * changes),
              "%s: %s" % (what, told))
    for fails_at in (None, 1, 2, 3, 4, 5):
        for tool, params in ((3, {}), (None, {'TO': "3"}), (3, {'TO': "2"})):
            b, told, turns = bench(tool, fails_at)
            error = b.home("CHANGE", **params)
            check(turns, "the lock does not turn")
            over("tool %s to %s" % (tool, params), error, fails_at, told,
                 turns)
        b, told, turns = bench(3, fails_at)
        with Homing(b, lambda pos: pos):
            error = b.home("INDX_PARK_NOZZLE", DOCK="3")
        over("a nozzle that is parked", error, fails_at, told, turns)
        for tool, changes in ((0, 2), (None, 2), (3, 0)):
            b, told, turns = bench(tool, fails_at)
            b.printer.objects['indx_nozzle_cleaner'] = None
            vent = object.__new__(indx_chamber_vent.IndxChamberVent)
            vent.printer, vent.reactor = b.printer, b.changer.reactor
            vent.changer, vent.toolhead = b.changer, b.toolhead
            vent.name, vent.tool, vent.state = "vent", 3, None
            vent.speed, vent.accel, vent.approach_speed = 60., 1000., 130.
            vent.paths = {'open': indx_chamber_vent.DEFAULT_OPEN_PATH}
            error = None
            try:
                vent.move_vent('open')
            except gcode.CommandError as e:
                error = e
            over("the vent, tool %s" % (tool,), error, fails_at, told, turns,
                 changes)
    # The tool that is there already: no change
    b, told, turns = bench(3, None)
    check(b.home("CHANGE", TO="3") is None and not told and not turns,
          "no change: %s" % (told,))

def main():
    logging.disable(logging.CRITICAL)
    for test in (test_out_of_docks, test_abort, test_restart, test_accept,
                 test_accept_fails,
                 test_state_file, test_not_noted, test_commands,
                 test_change_cut_short,
                 test_change_fails, test_velocity_limit, test_change_event):
        with tempfile.TemporaryDirectory() as path:
            test(os.path.join(path, "indx_toolchanger.state"))
        print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
