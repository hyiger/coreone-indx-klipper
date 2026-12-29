#!/usr/bin/env python3
# Where [indx_tool_offset] leaves the tool head when a measurement is over
# (klippy/extras/indx_tool_offset.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_tool_offset as to

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

AXIS_MIN, AXIS_MAX = (-1., -34.5, -5.), (262., 206.5, 270.)
# The purge bin of the Core One: nothing goes through it
BIN = ((253., 57.), (262., 187.))
# The way out of it, as the cleaner has it: back past the end of its
# wall, to the left, and to the front
WAY_OUT = ((None, 192.), (248., None), (None, 50.))

class FakeKinematics:
    def get_status(self, eventtime):
        return {'axis_minimum': AXIS_MIN, 'axis_maximum': AXIS_MAX}

class FakeToolhead:
    def __init__(self, pos, homed="xyz"):
        self.pos = list(pos)
        self.homed = homed
        self.moves = []
        self.fail_moves = False
    def get_position(self):
        return list(self.pos) + [0.]
    def get_status(self, eventtime):
        return {'homed_axes': self.homed}
    def get_kinematics(self):
        return FakeKinematics()
    def manual_move(self, coord, speed):
        if self.fail_moves:
            raise CommandError("Move out of range")
        start = list(self.pos)
        for axis, value in enumerate(coord):
            if value is not None:
                self.pos[axis] = value
        self.moves.append((start, list(self.pos)))

class FakeReactor:
    def monotonic(self):
        return 0.

class FakeGcode:
    def __init__(self):
        self.messages = []
    def respond_info(self, msg, log=True):
        self.messages.append(msg)

class FakePrinter:
    command_error = CommandError
    def __init__(self):
        self.shutdown = False
    def is_shutdown(self):
        return self.shutdown

class FakeChanger:
    safe_y_offset = 28.6
    def __init__(self, toolhead):
        self.toolhead = toolhead
        self.docks = [(2.3, -29.2), (37., -28.5), None, (250.6, -28.9)]
        self.cleared = []
    def _homed_axes(self):
        return self.toolhead.homed
    # (what the changer and the cleaner do for a nozzle in the bin; the
    # lane in it is further right than its wall)
    def _clear_bin(self, target_x):
        self.cleared.append((target_x, len(self.toolhead.moves)))
        x, y = self.toolhead.pos[:2]
        if x > BIN[0][0] and BIN[0][1] <= y <= BIN[1][1]:
            for coord in WAY_OUT:
                self.toolhead.manual_move(coord, None)

def make(pos, end_position=None, homed="xyz"):
    obj = object.__new__(to.IndxToolOffset)
    obj.printer = FakePrinter()
    obj.reactor = FakeReactor()
    obj.gcode = FakeGcode()
    obj.name = "indx_tool_offset"
    obj.toolhead = FakeToolhead(pos, homed)
    obj.changer = FakeChanger(obj.toolhead)
    obj.end_position = end_position
    obj.sensor_z, obj.travel_z_height = -2.2, 10.
    obj.speed, obj.z_speed = 100., 10.
    return obj

def through_bin(start, end):
    # Does a straight move in X and Y touch the bin?
    for i in range(201):
        x = start[0] + (end[0] - start[0]) * i / 200.
        y = start[1] + (end[1] - start[1]) * i / 200.
        if BIN[0][0] <= x <= BIN[1][0] and BIN[0][1] <= y <= BIN[1][1]:
            return True
    return False

def test_from_the_sensor():
    # Above the sensor, in front of the bin: up, along X, then in Y
    obj = make((256.7, 6.6, 1.8))
    obj._park_head()
    th = obj.toolhead
    check(th.pos == [130.5, 86., 7.8], "the head ends at %s" % (th.pos,))
    check(len(th.moves) == 3, "moves: %s" % (th.moves,))
    up, along_x, in_y = th.moves
    check(up[1][:2] == up[0][:2] and up[1][2] == 7.8, "first up: %s" % (up,))
    check(along_x[1][1] == along_x[0][1] and along_x[1][0] == 130.5,
          "then along X: %s" % (along_x,))
    check(in_y[1][0] == in_y[0][0] and in_y[1][1] == 86.,
          "then in Y: %s" % (in_y,))
    check(not [m for m in th.moves if through_bin(m[0], m[1])],
          "a move through the bin: %s" % (th.moves,))
    # ... where the one straight move would have been fine here, but
    # not from everywhere that a measurement ends
    check(through_bin((256.7, 6.6), (256.7, 100.)),
          "the test's own bin is not where a move in Y first would hit it")

def test_places():
    # From everywhere a measurement ends, to wherever it is told to go
    starts = [(256.7, 6.6, 1.8), (25., 5., 3.), (65., 45., 3.),
              (2.3, -0.6, 20.), (250.6, -0.3, 12.), (37., 0.1, 5.)]
    for end in (None, (125., 100.), (20., 180.), (240., 30.)):
        for start in starts:
            obj = make(start, end)
            obj._park_head()
            th = obj.toolhead
            want = list(end) if end is not None else [130.5, 86.]
            check(th.pos[:2] == want, "from %s the head ends at %s, not %s"
                  % (start, th.pos, want))
            check(th.pos[2] >= 7.8 and th.pos[2] >= start[2],
                  "from %s the head is at Z%.1f" % (start, th.pos[2]))
            check(not [m for m in th.moves if through_bin(m[0], m[1])],
                  "from %s to %s through the bin: %s" % (start, end, th.moves))
            check(not obj.gcode.messages, "a message: %s" % (obj.gcode.messages,))
    # A head that is high enough is not lowered
    obj = make((256.7, 6.6, 40.))
    obj._park_head()
    check(obj.toolhead.pos[2] == 40. and len(obj.toolhead.moves) == 2,
          "a head at Z40: %s" % (obj.toolhead.moves,))

def test_from_the_bin():
    # A cleaning that failed leaves the nozzle in the lane of the bin: up,
    # by the way out, and only then along X
    for end in (None, (20., 180.)):
        obj = make((260.35, 150., 3.), end)
        obj._park_head()
        th = obj.toolhead
        want = list(end) if end is not None else [130.5, 86.]
        check(th.pos[:2] == want, "from the bin the head ends at %s"
              % (th.pos,))
        check(obj.changer.cleared == [(want[0], 1)],
              "the way out was not taken before the head went sideways: %s,"
              " %s" % (obj.changer.cleared, th.moves))
        crossed = [m for m in th.moves if m[0][0] != m[1][0]
                   and through_bin(m[0], m[1])]
        check(not crossed, "sideways through the bin: %s" % (crossed,))
    # A way out that fails: nothing is moved sideways after it
    obj = make((260.35, 150., 20.))
    obj.toolhead.fail_moves = True
    obj._park_head_after_error()
    check(not obj.toolhead.moves, "moved after the way out failed: %s"
          % (obj.toolhead.moves,))

def test_not_moved():
    # In a dock (a tool change that failed there): no move, and a word
    obj = make((37., -20., 5.))
    obj._park_head()
    check(not obj.toolhead.moves, "a head in a dock was moved: %s"
          % (obj.toolhead.moves,))
    check(len(obj.gcode.messages) == 1 and "dock" in obj.gcode.messages[0],
          "the message: %s" % (obj.gcode.messages,))
    # Not homed, or shut down: nothing
    for homed in ("", "xy", "z"):
        obj = make((256.7, 6.6, 1.8), homed=homed)
        obj._park_head()
        check(not obj.toolhead.moves, "moved with %r homed" % (homed,))
    obj = make((256.7, 6.6, 1.8))
    obj.printer.shutdown = True
    obj._park_head()
    check(not obj.toolhead.moves, "moved after a shutdown")

def test_after_error():
    # After a failure the head is moved away as well, and a move that
    # fails then does not take the place of what went wrong
    obj = make((256.7, 6.6, 1.8))
    obj._park_head_after_error()
    check(obj.toolhead.pos[:2] == [130.5, 86.], "after an error: %s"
          % (obj.toolhead.pos,))
    obj = make((256.7, 6.6, 1.8))
    obj.toolhead.fail_moves = True
    obj._park_head_after_error()
    try:
        obj._park_head()
        check(False, "a move that fails is not reported")
    except CommandError:
        pass

# What was measured can't be kept (a full disk): the tool of before is picked
# up, the head is parked and the offsets are told, and then the error
def test_not_kept():
    done, error = [], CommandError("Unable to save variable")
    class Changer:
        tool, offsets = 4, [(0., 0., 0.)] * 8
        _check_usable = _ensure_xy_homed = _get_dock = (
            lambda self, tool=None: None)
        def _homed_axes(self):
            return "xyz"
        def _change_tool(self, tool, xy_return):
            done.append(tool)
            if is_full:
                raise CommandError("Unable to write the state file")
    class Printer(FakePrinter):
        def lookup_object(self, name, default=None):
            return default
        def get_start_args(self):
            return {'debugoutput': "x"}
        def send_event(self, event, *args):
            done.append(event)
            if error is not None:
                raise error
    obj = to.IndxToolOffset.__new__(to.IndxToolOffset)
    obj.__dict__.update(
        printer=Printer(), changer=Changer(), gcode=FakeGcode(),
        running=False, sensor=object(), pass_retries=0,
        sensor_position=(1., 2.), _run_pass=lambda state: {},
        _check_pass=lambda *args: None, _apply=lambda *args: (0., 0.),
        _park_head=lambda: done.append("parked"))
    # (is_full: nor can the tool change be written that takes the first tool)
    for wanted, is_full in ((error, False), (error, True), (None, True),
                            (None, False)):
        error, found = wanted, None
        del done[:], obj.gcode.messages[:]
        try:
            obj._calibrate([0, 1], True, 0., 1)
        except CommandError as e:
            found = e
        check((found is wanted or wanted is None and is_full
               and "state file" in str(found))
              and "SAVE_CONFIG" in obj.gcode.messages[-1]
              and done == ["indx_tool_offset:calibrated", 4, "parked"]
              and not obj.running, "%s: %s, %s, %s"
              % (wanted, found, done, obj.gcode.messages))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == '__main__':
    main()
