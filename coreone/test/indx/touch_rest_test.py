#!/usr/bin/env python3
# A touch of klippy/extras/load_cell_touch.py whose load cell is not at
# rest: a trigger before the head has moved is no contact, and the touch
# is made again after a rest.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, types

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
# (the trigger talks to a micro-controller: not needed here)
sys.modules['extras.trigger_analog'] = types.ModuleType('trigger_analog')
from extras import load_cell_touch

class CommandError(Exception):
    pass

# What the moves of a touch end with (as homing.py says it)
EARLY = "Probe triggered prior to movement"
NOTHING = "No trigger on probe after full movement"
LIMIT = "Error during homing probe: trigger analog error: RAW_RANGE"
BROKEN = "Load Cell not calibrated"
START = 100.
TARGET = 88.
REST = 4.

# The printer, its tool head, its g-code and its load cell in one.
# 'moves': what each move ends with, and where the head is after it
class Fake:
    command_error = CommandError
    def __init__(self, moves, shutdown=False):
        self.moves = list(moves)
        self.shutdown = shutdown
        self.pos = [START, 50., 5., 0.]
        self.dwells = []
        self.accel = 3000.
    def lookup_object(self, name):
        return self
    def get_reactor(self):
        return self
    def monotonic(self):
        return 0.
    def is_shutdown(self):
        return self.shutdown
    def get_status(self, eventtime):
        return {'homed_axes': "xy"}
    def get_position(self):
        return list(self.pos)
    def get_max_velocity(self):
        return 300., self.accel
    def set_max_velocities(self, velocity, accel, scv, mcr):
        self.accel = accel
    def dwell(self, delay):
        self.dwells.append(delay)
    def manual_move(self, pos, speed):
        self.pos[:len(pos)] = pos
    def wait_moves(self):
        pass
    def create_gcode_command(self, name, line, params):
        return params
    def touch_move(self, gcmd, pos, speed, endstop):
        assert pos[0] == TARGET, pos
        error, self.pos[0] = self.moves.pop(0)
        if error is not None:
            raise CommandError(error)
        return list(self.pos)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# One touch: (contact or the error, 'slow', how often it rested, the rest)
def touch(moves, retries=3, retreat=False, shutdown=False):
    fake = Fake(moves, shutdown)
    obj = object.__new__(load_cell_touch.LoadCellTouch)
    obj.printer = obj.probe = fake
    obj.name = "load_cell_touch"
    obj.endstops = {'x': None, 'y': None}
    obj.trigger_force, obj.force_limit = 80., 500.
    obj.speed, obj.retreat_speed, obj.accel = 3., 10., 500.
    obj.settle_time, obj.slow = 0.5, False
    obj.retries, obj.retry_rest = retries, REST
    try:
        res = obj.touch('x', TARGET, retreat=retreat)
    except CommandError as e:
        res = str(e)
    check(fake.accel == 3000., "the acceleration is %s after a touch"
          % (fake.accel,))
    return res, obj.slow, fake.dwells.count(REST), fake

def main():
    # A load cell that is at rest: one move
    for moves, want in (([(None, 95.)], (95., False, 0)),
                        ([(NOTHING, TARGET)], (None, False, 0)),
                        ([(LIMIT, 96.)], (96., True, 0))):
        check(touch(moves)[:3] == want, "%s: %s" % (moves, touch(moves)[:3]))
    # One that is not, and then is
    for early in (EARLY, LIMIT):
        for count in (1, 3):
            before = [(early, START)] * count
            res = touch(before + [(NOTHING, TARGET)])
            check(res[:3] == (None, False, count),
                  "%d times '%s', then nothing met: %s"
                  % (count, early, res[:3]))
            res = touch(before + [(None, 95.)], retreat=True)
            check(res[:3] == (95., False, count)
                  and res[3].pos[0] == START,
                  "%d times '%s', then a contact: %s, the head at %s"
                  % (count, early, res[:3], res[3].pos[0]))
        # One that does not come to rest: an error, and never a contact
        res = touch([(early, START)] * 4)
        check(res[0] == early and res[1] is False and res[2] == 3
              and not res[3].moves, "always '%s': %s" % (early, res[:3]))
        res = touch([(early, START)], retries=0)
        check(res[0] == early and res[2] == 0,
              "'%s' without retries: %s" % (early, res[:3]))
        # ... and no second move after a shutdown
        res = touch([(early, START)], shutdown=True)
        check(res[0] == early and res[2] == 0,
              "'%s' and a shutdown: %s" % (early, res[:3]))
    # Any other error ends the touch at once
    res = touch([(BROKEN, START)])
    check(res[0] == BROKEN and res[2] == 0, "'%s': %s" % (BROKEN, res[:3]))
    print("PASSED")

if __name__ == "__main__":
    main()
