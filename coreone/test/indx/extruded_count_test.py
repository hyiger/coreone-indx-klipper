#!/usr/bin/env python3
# The filament that g-code feeds through each tool, as the INDX tool
# changer counts it (klippy/extras/indx_toolchanger.py: move, get_status)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_toolchanger, indx_auto_retract

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))
    print("ok   %s" % (what,))

class FakeToolhead:
    def __init__(self):
        self.pos = [0., 0., 0., 0.]
    def get_position(self):
        return list(self.pos)
    # (for the status of the tool changer: nothing is homed here)
    def get_status(self, eventtime):
        return {'homed_axes': ""}

# What comes after the tool changer: it takes a move, or refuses it
class FakeNext:
    def __init__(self, toolhead):
        self.toolhead = toolhead
        self.refuse = False
    def move(self, pos, speed):
        if self.refuse:
            raise Exception("Move out of range")
        self.toolhead.pos = list(pos)

def make(tools=3):
    changer = object.__new__(indx_toolchanger.IndxToolchanger)
    changer.toolhead = FakeToolhead()
    changer.next_transform = FakeNext(changer.toolhead)
    changer.applied_offset = (0., 0., 0.)
    changer.finish_lock = 0.
    changer.auto_retract = None
    changer.print_job = indx_toolchanger.PrintJob(lambda *args: None)
    changer.tool = None
    changer.tool_count = tools
    changer.extruded = [0.] * tools
    changer.extruded_id = "0badcafe"
    return changer

def move_e(changer, e):
    pos = changer.toolhead.get_position()
    pos[3] = e
    changer.move(pos, 10.)

def main():
    changer = make()
    # No nozzle in the head: nothing to count against
    move_e(changer, 5.)
    check(changer.extruded == [0., 0., 0.], "nothing counted without a tool")
    changer.tool = 1
    move_e(changer, 15.)
    move_e(changer, 14.2)
    move_e(changer, 15.)
    move_e(changer, 40.)
    check(abs(changer.extruded[1] - 35.) < 1e-9
          and changer.extruded[0] == changer.extruded[2] == 0.,
          "tool 1: 35mm, with a retraction that came back: %r"
          % (changer.extruded,))
    # G92 E0 and the like set the position, not by a move: not counted
    changer.toolhead.pos[3] = 0.
    changer.tool = 2
    move_e(changer, 2.5)
    check(abs(changer.extruded[2] - 2.5) < 1e-9,
          "tool 2 from a new position: %r" % (changer.extruded,))
    # A move that is refused extrudes nothing
    changer.next_transform.refuse = True
    try:
        move_e(changer, 50.)
    except Exception:
        pass
    changer.next_transform.refuse = False
    check(abs(changer.extruded[2] - 2.5) < 1e-9,
          "a refused move is not counted: %r" % (changer.extruded,))
    # A move of X and Y only
    pos = changer.toolhead.get_position()
    pos[0] = 30.
    changer.move(pos, 100.)
    check(abs(changer.extruded[2] - 2.5) < 1e-9, "a travel move is not counted")
    # A purge of the nozzle cleaner (its moves do not pass the transform)
    changer.note_e_move(12.)
    check(abs(changer.extruded[2] - 14.5) < 1e-9,
          "a purge of the cleaner is counted: %r" % (changer.extruded,))
    # The motor moves of the lock are not
    changer.note_e_move(3., own=True)
    changer.note_e_move(-3., own=True)
    changer.note_e_move(2., own=True)
    check(abs(changer.extruded[2] - 14.5) < 1e-9,
          "the moves of the lock are not: %r" % (changer.extruded,))
    # The moves of the motor alone of [indx_auto_retract]: the ram (out
    # and back: nothing), and what pushes the 8mm forth again
    ar = object.__new__(indx_auto_retract.IndxAutoRetract)
    ar.changer = changer
    motor = []
    changer._enable_lock_motor = lambda: None
    changer._lock_move = lambda dist, speed: motor.append(dist)
    changer.note_extruded = lambda dist: None
    class Extruder:
        max_e_velocity = 100.
    changer.extruder = Extruder()
    for step, speed in indx_auto_retract.RETRACT_SEQUENCE:
        ar._move(step, speed)
    check(abs(changer.extruded[2] - 14.5) < 1e-9 and len(motor) == 4,
          "a ram feeds nothing in all: %r" % (changer.extruded,))
    ar._move(indx_auto_retract.FULL_RETRACT, indx_auto_retract.DERETRACT_SPEED)
    move_e(changer, changer.toolhead.get_position()[3] + 1.)
    check(abs(changer.extruded[2] - 23.5) < 1e-9,
          "after a ram, 8mm forth again and 1mm of g-code: 9mm: %r"
          % (changer.extruded,))
    # What the printer reports
    changer.verified = True
    changer.unknown_nozzle = changer.head_open = changer.busy = False
    changer.notice = None
    changer.targets = [0.] * 3
    changer.docks = [None] * 3
    changer.offsets = [(0., 0., 0.)] * 3
    changer.calibrating = False
    changer.counts = {}
    changer.last_change = {}
    # (for print_active: no print)
    class NoPrint:
        def lookup_object(self, name, default=None):
            return default
        def monotonic(self):
            return 0.
        def send_event(self, event, *params):
            pass
    changer.printer = changer.reactor = NoPrint()
    changer._init_stream()
    changer.extruded[0] = 1234.5678
    status = changer.get_status(0.)
    check(status['extruded'] == [1234.6, 35., 23.5]
          and status['extruded_id'] == "0badcafe",
          "reported per tool, to 0.1mm: %r" % (status['extruded'],))
    print("PASS extruded count")

if __name__ == '__main__':
    main()
