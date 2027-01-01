#!/usr/bin/env python3
# A tool change of a print that fails, also after the tries that the printer
# makes by itself (klippy/extras/indx_toolchanger.py, _pause_failed): the
# print is paused and asks (coreone/macros/tool_change.cfg).  Try again does
# the change once more and the print goes on, as if nothing had happened:
# every line of it is printed once, with the same nozzle, at the same place
# and as fast as in a print that nothing disturbs.
#
# The tool changer, gcode_move, the pause, the virtual SD card, the gate and
# the macros are the real ones.  Made up are the motors, the docks and the
# nozzles: which one is in the head and which in its dock, and what a hand
# does with them.  Never two nozzles in one place, no way sideways through
# the docks, no home from in there, and no move while somebody may have a
# hand at a dock.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, itertools, logging, os, socket, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TEST_DIR, "..", "..", "..", "klippy"))
import gcode
from extras import gcode_move, indx_nozzle_cleaner, indx_toolchanger
import maintenance_buttons_test as maintenance
import waiting_states_test as waiting

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

DOCK_Y, SAFE_Y, UNLOCK_Y = -29., 28.6, 11.
FRONT = DOCK_Y + SAFE_Y
# (how the motor of the lock turns: what tells a lock that closes from one
# that opens, below)
LOCK, UNLOCK = 10., 12.
# The front corner of the wall of a standard waste bin, where a nozzle meets
# it from outside (INDX.md)
BIN_X, BIN_Y = 252.4, 57.
OFFSETS = {2: (.1, -.2, .05), 3: (-.3, .15, -.1), 7: (.2, .2, .2)}

# X, Y, Z and E, the docks, and the nozzles in them and in the head
class Machine:
    rails = [None, None, None]
    def __init__(self, world):
        self.world = world
        self.reset()
    def reset(self):
        self.pos = [100., 100., 5., 0.]
        self.in_docks = {i: i for i in range(1, 8)}
        self.in_docks[0] = None
        self.in_head, self.motors_on, self.lock_open = 0, True, False
        # (somebody has pulled at the head: the motors have lost steps)
        self.lost_steps = False
        # How often something still fails.  (unknown: how often the head
        # can't tell whether there is a nozzle in it, in this half or at the
        # look before a repeat)
        self.fail_parks = self.fail_picks = 0
        # After how many homes of X and Y one fails, and after how many turns
        # of the lock in a dock its motor does
        self.homes_left = self.locks_left = None
        self.unknown, self.unknown_in = 0, None
        # (a dock with something in it that is no nozzle)
        self.blocked = None
        self.log, self.is_jog, self.faults = [], False, []
    # The toolhead
    @property
    def homed(self):
        return self.world.status['toolhead']['homed_axes']
    @homed.setter
    def homed(self, axes):
        self.world.status['toolhead']['homed_axes'] = "".join(
            [a for a in "xyz" if a in axes])
    def get_status(self, eventtime):
        return dict(self.world.status['toolhead'], position=maintenance.Vec(
            self.pos), axis_minimum=maintenance.Vec([-1., -34.5, -2., 0.]),
            axis_maximum=maintenance.Vec([262., 206.5, 270., 0.]))
    def get_kinematics(self):
        return self
    def clear_homing_state(self, axes):
        self.homed = [a for a in self.homed if a not in axes]
    def get_position(self):
        return list(self.pos)
    def get_last_move_time(self):
        return 0.
    def wait_moves(self):
        pass
    dwell = flush_step_generation = lambda self, *args: None
    def manual_move(self, pos, speed):
        self.move([old if new is None else new for old, new
                   in zip(self.pos, list(pos) + [None] * (4 - len(pos)))],
                  speed)
        self.world.send_event("toolhead:manual_move")
    # (kept as well: the virtual SD card catches every error of a line)
    def fault(self, what):
        self.faults.append(
            "%s: from %s, nozzle %s in the head, docks %s, after\n  %s"
            % (what, self.pos, self.in_head, self.in_docks,
               "\n  ".join([str(step) for step in self.log[-12:]])))
        raise SystemExit("FAIL " + self.faults[0])
    def move(self, newpos, speed):
        old, self.log = self.pos, self.log + [("move", list(newpos), speed)]
        for i, axis in enumerate("xyz"):
            if abs(newpos[i] - old[i]) > 1e-9 and axis not in self.homed:
                raise gcode.CommandError("Must home axis first: %s" % (axis,))
        state = self.world.state
        if (state.hands is not None and not state.answers and not self.is_jog
            and newpos[:3] != old[:3]):
            self.fault("a move while a hand may be at the docks")
        if min(old[1], newpos[1]) < FRONT - .06:
            if self.lost_steps:
                self.fault("into the docks, and nobody knows where they are")
            if abs(newpos[0] - old[0]) > .06:
                self.fault("sideways through the docks")
            dock = int(round(newpos[0] / 37.))
            if abs(newpos[0] - 37. * dock) > .06:
                self.fault("into no dock")
            if (newpos[1] < DOCK_Y + UNLOCK_Y - 1. and old[1] > newpos[1]
                and self.in_head is None and not self.lock_open
                and self.in_docks[dock] is not None):
                self.fault("a closed head onto nozzle %d" % (dock,))
            if newpos[1] < DOCK_Y + .5 and old[1] > newpos[1]:
                if dock == self.blocked:
                    self.fault("into what is in dock %d" % (dock,))
                if self.in_head is not None and dock != self.in_head:
                    self.fault("nozzle %d into dock %d" % (self.in_head, dock))
                if (self.in_head is not None
                    and self.in_docks[dock] is not None):
                    self.fault("two nozzles in dock %d" % (dock,))
        for i in range(101):
            x, y = [a + (b - a) * i / 100. for a, b
                    in zip(old[:2], newpos[:2])]
            if self.in_head is not None and x > BIN_X and y > BIN_Y:
                self.fault("into the wall of the waste bin")
        self.pos, self.motors_on = list(newpos), True
    # A move that may end at something
    def move_to_stall(self, pos, speed, check_triggered=True):
        dock = int(round(pos[0] / 37.))
        if dock == self.blocked or self.in_docks[dock] is not None:
            pos = [pos[0], pos[1] + 9.] + pos[2:]
        self.move(pos, speed)
    # The lock, which the motor of the extruder turns
    def lock(self, dist, speed):
        self.log = self.log + [("lock", dist)]
        dock = int(round(self.pos[0] / 37.))
        at_bottom = self.pos[1] < DOCK_Y + .5
        if self.locks_left is not None and at_bottom:
            self.locks_left -= 1
            if self.locks_left < 0:
                self.locks_left = None
                raise gcode.CommandError("The motor of the lock has a fault")
        if dist == LOCK:
            self.lock_open = False
        if dist == -UNLOCK and self.in_head is not None:
            if not at_bottom:
                self.fault("the nozzle falls off")
            if self.fail_parks:
                self.fail_parks -= 1
            else:
                self.in_docks[dock], self.in_head = self.in_head, None
                self.lock_open = True
        elif dist == -UNLOCK:
            self.lock_open = True
        elif (dist == LOCK and at_bottom and self.in_head is None
              and self.in_docks[dock] is not None):
            if self.fail_picks:
                self.fail_picks -= 1
            else:
                self.in_head, self.in_docks[dock] = self.in_docks[dock], None
    # The home of X and Y, and what it does to the names of the places, to
    # G91 and to the speed (as [homing_override] of machine.cfg)
    def home(self, gcmd):
        self.log = self.log + [("home",)]
        self.world.write_down(gcmd)
        axes = [a for a in "XYZ" if a in gcmd.get_command_parameters()]
        if self.pos[1] < FRONT - .06:
            self.fault("a home from in the docks")
        if self.pos[0] > 235. and self.pos[1] < 5.:
            self.fault("a home beside the last dock")
        self.world.gcode.run_script_from_command("G90\nG1 F600")
        if self.homes_left is not None:
            self.homes_left -= 1
            if self.homes_left < 0:
                self.homes_left = None
                self.clear_homing_state("xy")
                raise gcmd.error("No stall was found homing X")
        self.pos[:2], self.lost_steps = [125., 105.], False
        self.homed = self.homed + "".join(axes or "XYZ").lower()
        class State:
            get_axes = lambda self: ["XYZ".index(a) for a in axes or "XYZ"]
        self.world.send_event("homing:home_rails_end", State(), [])
    # The motors of X and Y ([stepper_enable])
    def set_motors_enable(self, names, enable):
        if "stepper_x" in names:
            self.motors_on = enable
            self.log = self.log + [("motors", enable)]
    # The head
    state, status = "ready", {'nozzle_present': "present"}
    def query_nozzle(self, timeout):
        step = (self.world.changer.step or ("look",))[0]
        if self.unknown and self.unknown_in == step:
            self.unknown -= 1
            self.status = {'nozzle_present': "unknown"}
            raise gcode.CommandError("The head can't tell")
        there = self.in_head is not None
        self.status = {'nozzle_present': "present" if there else "absent"}
        return there
    def set_heater_inhibit(self, reason):
        pass
    @property
    def mcu(self):
        return self
    def is_fileoutput(self):
        return False
    # What a hand does.  (It can push the head only without the motors)
    def push_head(self):
        check(not self.motors_on, "the motors hold the head")
        self.pos[:2] = [140., 90.]
    def put_back(self, dock):
        check(self.in_docks[dock] is None, "dock %d is taken" % (dock,))
        self.in_docks[dock], self.in_head = self.in_head, None
        self.lost_steps = True
    def put_in_head(self, dock):
        check(self.in_head is None, "there is a nozzle in the head")
        self.in_docks[dock], self.in_head = None, dock
        self.lost_steps, self.lock_open = True, False

class Motors:
    def __init__(self, machine):
        self.set_motors_enable = machine.set_motors_enable
        self.get_status = lambda eventtime: {'steppers': dict.fromkeys(
            ("stepper_x", "stepper_y"), machine.motors_on)}
class Stepper:
    def __init__(self, name):
        self.get_name = lambda: name
class Cleaner:
    def __init__(self, world):
        self.status = lambda: world.status['indx_nozzle_cleaner']
        self.world, self.changer = world, world.changer
    def get_status(self, eventtime):
        return self.status()
    def is_in_cleaner(self):
        return self.status()['in_cleaner']
    def clear_way(self, x):
        self.status()['in_cleaner'] = False
    # (the ways around the bin are the real ones)
    def _toolhead(self):
        return self.world.shop
    def get_origin(self):
        return indx_nozzle_cleaner.DEFAULT_ORIGIN
    get_way_back = indx_nozzle_cleaner.IndxNozzleCleaner.get_way_back
    head_position = indx_nozzle_cleaner.IndxNozzleCleaner.head_position
class Heater:
    short_name = "extruder"
    def __init__(self, world):
        self.world = world
    def set_temp(self, temp):
        self.world.status['extruder'].update(target=temp)
    def get_temp(self, eventtime):
        status = self.world.status['extruder']
        return status['temperature'], status['target']

Printed = collections.namedtuple('Printed', 'line nozzle place speed fed heat')

class World(waiting.World):
    def _add_failing_change(self):
        tc, m = self.changer, Machine.__new__(Machine)
        m.world, self.shop, self.printed = self, m, []
        nothing = lambda *args, **kwargs: None
        tc.__dict__.pop('_verify_state')
        tc.heater = self.objects['heaters'].heaters['extruder'] = Heater(self)
        tc.__dict__.update({name: .5 for name in (
            "partial_unlock_distance", "partial_unlock_speed",
            "wiggle_distance", "wiggle_speed", "lock_speed", "lock_current",
            "wiggle_current")})
        tc.__dict__.update(
            name="indx_toolchanger", toolhead=m, head=m, bed_mesh=None,
            docks=[(37. * i, DOCK_Y) for i in range(8)],
            offsets=[OFFSETS.get(i, (0.,) * 3) for i in range(8)],
            applied_offset=(0.,) * 3, targets=[200. + i for i in range(8)],
            safe_y_offset=SAFE_Y, unlock_y_offset=UNLOCK_Y,
            travel_speed=300., dock_speed=100., open_head_speed=250.,
            z_hop=2., z_hop_speed=10., home_clearance=40.,
            home_clearance_docks=(7,), home_if_needed=True,
            bump_speed=20., bump_current=None, bump_tolerance=.5,
            bump_retreat=25., dock_dwell=0., park_retries=2,
            pickup_retries=1, finish_lock_distance=0., nozzle_timeout=1.,
            lock_distance=LOCK, unlock_distance=UNLOCK, auto_retract=None,
            state_file=None, stored={'tool': 0}, _lock_move=m.lock,
            _move_to_stall=m.move_to_stall, e_stepper=Stepper("extruder"),
            xy_steppers=[Stepper("stepper_x"), Stepper("stepper_y")],
            lost_count=0, print_tool=(0, None), counts={name: 0 for name in (
                'changes', 'print_picks', 'failed_changes', 'park_retries',
                'pickup_retries', 'lost_nozzles')},
            _set_heater=lambda temp, wait=False: tc.heater.set_temp(temp))
        self.reactor.register_callback = (
            lambda callback: self.reactor.timers.append(callback))
        cleaner = Cleaner(self)
        tc._nozzle_cleaner = lambda: cleaner
        self.objects['stepper_enable'] = Motors(m)
        self.objects['toolhead'] = m
        self.gcode_move = move = self.objects['gcode_move'] = (
            gcode_move.GCodeMove(waiting.Config(self, "gcode_move")))
        tc.next_transform = move.set_move_transform(tc, force=True)
        move.hold_filament_callback = tc._is_filament_held
        for name in ("G0", "G1", "SAVE_GCODE_STATE", "RESTORE_GCODE_STATE"):
            real = self.gcode.register_command(name, None)
            self.gcode.register_command(name, self._and_note(real))
        commands = {"T%d" % (i,): (lambda gcmd, tool=i: tc.cmd_T(gcmd, tool))
                    for i in range(8)}
        commands.update({name: getattr(tc, "cmd_" + name) for name in (
            "P0", "INDX_PICK_TOOL", "INDX_SET_TOOL", "INDX_RETRY_CHANGE")},
                        G28=m.home)
        for name, func in commands.items():
            self.gcode.register_command(name, func)
    def _add_hardware(self):
        waiting.World._add_hardware(self)
        self.objects['toolhead'] = self.shop
        self.objects['indx_model'].pause_park = (125., 190.)
        self.shop.reset()
        self.register_event_handler("indx_beeper:needs_user", self._beep)
    def _beep(self):
        self.beeps += 1
    def write_down(self, gcmd):
        self._write_down(gcmd.get_commandline(), gcmd.get_command(),
                         gcmd.get_command_parameters())
    # A line of [gcode_move]; those of the print are kept
    def _and_note(self, func):
        def run(gcmd):
            self.write_down(gcmd)
            before, m = list(self.shop.pos), self.shop
            func(gcmd)
            if gcmd.get_command() == "G1" and not self.gcode.script_depth and (
                    self.machine.sd.is_cmd_from_sd()
                    or self.objects['gcode_io'].is_dispatching):
                self.printed.append(Printed(
                    gcmd.get_commandline(), m.in_head,
                    tuple([round(p, 6) for p in m.pos[:3]]),
                    round(self.gcode_move.speed, 6),
                    round(m.pos[3] - before[3], 6),
                    self.status['extruder']['target']))
        return run
    # The printer as it was switched on, homed and with tool 0
    def fresh(self, idle):
        self.restore(idle[0])
        self.gcode_move.__dict__.clear()
        self.gcode_move.__dict__.update(waiting.copied(idle[1]))
        self.shop.reset()
        self.shop.homed = "xyz"
        self.gcode_move.reset_last_position()
        self.printed = []
        self.status['extruder'].update(target=200., temperature=200.,
                                       can_extrude=True)
        self.beeps = 0
    def send(self, line, how="console"):
        found = waiting.World.send(self, line, how)
        check(not self.shop.faults, "%s: %s" % (line, self.shop.faults))
        return found
    def must(self, line, how="console"):
        error, sent = self.send(line, how)
        check(error is None, "%s: %s" % (line, error))
        return [s.name for s in sent]
    # (that another question closed, or somebody at a screen)
    def close_prompt(self):
        self.must('RESPOND TYPE=command MSG="action:prompt_end"')
        check(self.state.asked is None, "the prompt is still open")
    def refused(self, line, words):
        before = self.where()
        error, sent = self.send(line)
        check(error is not None and words in error, "%s: %s" % (line, error))
        check(self.where() == before, "%s was refused, after %s"
              % (line, self.shop.log[-6:]))
    def where(self):
        due = self.changer.change_due
        return (list(self.shop.pos), self.shop.in_head, len(self.shop.log),
                self.shop.motors_on, due and due['number'],
                len(self.printed), self.machine.pr.is_paused)
    def due(self):
        return self.changer.get_status(0.)['change_due']
    def press(self, label):
        asked = self.state.asked
        check(asked is not None and label in asked['buttons'],
              "no button '%s': %s" % (label, asked))
        self.must(asked['buttons'][label])

######################################################################
# The print
######################################################################

# Every kind of change, with places that are counted from the last one, a
# G92, a speed that is set once, a part cooling fan... and the tools that
# have an offset
LINES = """
G90
M83
G1 X100 Y80 Z5 F6000
G1 X110 E1 F1200
%s
G1 X120 E1
G1 X130 Y90 E.5
G91
G92 E0
G1 X-5 E.4
%s
G1 X-5 Y2 E.3
G1 Z.2
G90
G92 X50
G1 X55 E.2
M82
G92 E7
%s
G1 X60 E8
G1 X65 E8.5 F900
%s
G1 X70 E9
P0
G1 Z40 F600
""".strip()
CHANGES = ("T3", "T7", "T2", "T7")
STARTS_AT = 215.

class Play:
    def __init__(self, world, idle, kind, changes=CHANGES):
        self.world, self.kind = world, kind
        world.fresh(idle)
        self.lines = (LINES % changes).split("\n")
        if kind == "file":
            self.name = "print-%s.gcode" % ("-".join(changes).replace(" ", ""),)
            path = os.path.join(world.sd_dir, self.name)
            with open(path, "w") as f:
                f.write("\n".join(self.lines) + "\n")
    # Until its end, or until it is paused
    def go(self):
        world = self.world
        if self.kind == "file":
            world.must("SDCARD_PRINT_FILE FILENAME=" + self.name)
            return
        world.must("HOST_PRINT STATE=start", "host")
        self.go_on()
    # (a host goes on by itself once the printer has resumed; the file has)
    def go_on(self):
        world = self.world
        while (self.kind == "host" and self.lines
               and not world.machine.pr.is_paused):
            world.must(self.lines.pop(0), "host")
    def is_over(self):
        if self.kind == "host":
            return not self.lines and not self.world.machine.pr.is_paused
        return self.world.machine.stats.state == "complete"
    def paused(self, title, what, motors_off=False):
        world, asked = self.world, self.world.state.asked
        m, tc = world.shop, world.changer
        check(world.machine.pr.is_paused and not self.is_over(),
              "%s: the print is not paused, %s" % (what, world.printed[-1:]))
        check(tc.current_job() == (1, self.kind, "paused"), "%s: %s"
              % (what, tc.current_job()))
        check(asked is not None and asked['title'] == title, "%s: asked %s"
              % (what, asked))
        due = world.due()
        check(due['motors_off'] == motors_off and due['number'] > 0
              and ("Head is out" if motors_off else "Try again")
              in asked['buttons'], "%s: %s, %s" % (what, due, asked))
        if motors_off:
            check(not m.motors_on and m.homed == "z"
                  and tc.head_in_dock is not None, "%s: motors %s, homed %s"
                  % (what, m.motors_on, m.homed))
        else:
            check(m.pos[:2] == [125., 190.] and m.pos[2] >= 50.
                  and m.homed == "xyz" and tc.head_in_dock is None,
                  "%s: it waits at %s, homed %s" % (what, m.pos, m.homed))
        # (once for the pause, klippy/extras/indx_beeper.py: the file says
        # so itself)
        check(world.beeps == 1 and not tc.busy,
              "%s: %d beeps, busy %s" % (what, world.beeps, tc.busy))
    def like(self, undisturbed, what):
        world = self.world
        check(self.is_over(), "%s: the print isn't over: %s, asked %s" % (
            what, world.printed[-1:], world.state.asked))
        for was, is_now in itertools.zip_longest(undisturbed, world.printed):
            check(was == is_now, "%s: printed\n  %s\n  not\n  %s"
                  % (what, is_now, was))
        check(world.due() is None and world.state.asked is None
              and world.changer.head_in_dock is None, "%s: %s, %s, in dock %s"
              % (what, world.due(), world.state.asked,
                 world.changer.head_in_dock))
        check(world.shop.in_head is None and world.shop.in_docks
              == {i: i for i in range(8)}, "%s: the nozzles: %s, %s"
              % (what, world.shop.in_head, world.shop.in_docks))

######################################################################
# The tests
######################################################################

def get_undisturbed(world, idle, changes=CHANGES):
    found = {}
    for kind in ("file", "host"):
        play = Play(world, idle, kind, changes)
        play.go()
        play.like(world.printed, "undisturbed, " + kind)
        found[kind] = world.printed
        check([p.nozzle for p in world.printed] == [0] * 2 + [3] * 3 + [7] * 3
              + [2] * 2 + [7, None], str(world.printed))
    check(found["file"] == found["host"], "a host prints something else")
    return found["file"]

# What fails, and the title of the question.  nth: the change of the print,
# and how often the park or the pick of it fails
def fail_at(world, nth, **fails):
    tc, count = world.changer, [0]
    change = indx_toolchanger.IndxToolchanger._change_tool
    def counted(*args, **kwargs):
        if kwargs.get('repeat') is None:
            count[0] += 1
            if count[0] == nth:
                world.shop.__dict__.update(fails)
        return change(tc, *args, **kwargs)
    tc._change_tool = counted

TOOLS = (0, 3, 7, 2, 7, None)
def get_title(nth, kind):
    if kind == "park":
        return "Tool %d wasn't parked" % (TOOLS[nth - 1],)
    return "Tool %d wasn't picked up" % (TOOLS[nth],)

def each_change():
    for source in ("file", "host"):
        for nth in range(1, 6):
            for kind in ("park", "pick"):
                if TOOLS[nth] is not None or kind == "park":
                    yield source, nth, kind, "%s, change %d, %s" % (
                        source, nth, kind)
FAILS = {"park": {'fail_parks': 3}, "pick": {'fail_picks': 2}}

def test_try_again(world, idle, undisturbed, changes=CHANGES):
    for source, nth, kind, what in each_change():
        # (the tries that the printer makes by itself ask nobody)
        play = Play(world, idle, source, changes)
        fail_at(world, nth, **{name: count - 1 for name, count
                               in FAILS[kind].items()})
        play.go()
        play.like(undisturbed, what + ", its own tries")
        # One more, and it fails twice more after Try again
        play = Play(world, idle, source, changes)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        title = get_title(nth, kind)
        numbers = []
        for i in range(3):
            play.paused(title, what)
            numbers.append(world.due()['number'])
            check(world.due()['kind'] == kind, str(world.due()))
            # (a button of the question before)
            if i:
                for button in ("INDX_RETRY_CHANGE CHANGE=%d",
                               "_TOOL_CHANGE_CANCEL CHANGE=%d",
                               "_TOOL_CHANGE_CANCEL SURE=1 CHANGE=%d"):
                    world.refused(button % (numbers[-2],), "earlier question")
            if i < 2:
                world.shop.__dict__.update(FAILS[kind])
            world.press("Try again")
        check(numbers == sorted(set(numbers)), "%s: numbers %s"
              % (what, numbers))
        play.go_on()
        play.like(undisturbed, what)
        if undisturbed is not world.undisturbed:
            continue
        # (what the waste bin counts.  A host's are told by a printer that
        # is busy, which this one never is)
        check(world.changer.counts['print_picks'] == 4 or source == "host",
              "%s: %s" % (what, world.changer.counts))

# No question has the number of another one, whatever becomes of the count of
# the macros (question_asked): the buttons of an earlier one do nothing, also
# after a restart of klippy (#478)
def test_old_buttons(world, idle, undisturbed):
    objects, handlers = world.objects, world.gcode.ready_gcode_handlers
    save, saved = handlers["SAVE_VARIABLE"], objects['save_variables']
    change = indx_toolchanger.IndxToolchanger._change_tool
    for source, (count, fails) in itertools.product(("file", "host"), (
            ("lost at each start", 0), ("saved the second time", 1),
            ("never saved", 99), ("damaged", 0), ("gone", 0))):
        what = "%s, the count is %s" % (source, count)
        shown, fails = [], [fails]
        def failing_save(gcmd):
            if fails[0]:
                fails[0] -= 1
                raise gcmd.error("Unable to save variable")
            save(gcmd)
        # (each play begins with a start of klippy, and with the count that
        # it had at the first one)
        for start in range(3):
            play = Play(world, idle, source)
            handlers["SAVE_VARIABLE"] = failing_save
            if count == "damaged":
                world.variables['question_asked'] = ("six", None, [6])[start]
            elif count == "gone":
                del objects['save_variables']
            nth = itertools.count(1)
            def failing_change(*args, **kwargs):
                if kwargs.get('repeat') is None and next(nth) < 3:
                    world.shop.fail_parks = 3
                return change(world.changer, *args, **kwargs)
            world.changer._change_tool = failing_change
            play.go()
            for i in (1, 2):
                play.paused(get_title(i, "park"), what)
                number = world.due()['number']
                check(number not in shown, "%s: number %d again, after %s"
                      % (what, number, shown))
                for old, button in itertools.product(shown, (
                        "INDX_RETRY_CHANGE CHANGE=%d",
                        "_TOOL_CHANGE_CANCEL CHANGE=%d",
                        "_TOOL_CHANGE_CANCEL SURE=1 CHANGE=%d")):
                    world.refused(button % (old,), "earlier question")
                shown.append(number)
                world.beeps = 0
                world.press("Try again")
                play.go_on()
            play.like(undisturbed, what)
            handlers["SAVE_VARIABLE"] = save
            objects['save_variables'] = saved

# The same with changes that end at the dock (S1), do not lift the nozzle (L0)
# or leave it up there (D0)
def test_try_again_with_params(world, idle, undisturbed):
    for changes in (("T3 S1", "T7 D0", "T2 L0", "T7 S1 D0"),
                    ("T3 D0", "T7 S1", "T2 L0 D0", "T7 S1 L0")):
        test_try_again(world, idle, get_undisturbed(world, idle, changes),
                       changes)

# The head can't tell whether it holds a nozzle: no try is counted as done
def test_unknown(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        play = Play(world, idle, source)
        # (no other try of a pick then: that would open the lock, and the
        # nozzle may be in it)
        fail_at(world, nth, unknown=3 if kind == "park" else 1,
                unknown_in=kind)
        play.go()
        play.paused(get_title(nth, kind), what)
        if kind == "pick":
            # (somebody has to take it out)
            world.shop.unknown, world.shop.unknown_in = 1, "look"
            moved = len(world.shop.log)
            world.press("Try again")
            play.paused(get_title(nth, kind), what + ", still unknown")
            check(not [s for s in world.shop.log[moved:] if s[0] == "lock"],
                  "%s: the lock turned: %s" % (what, world.shop.log[moved:]))
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", unknown")

# Somebody puts the nozzle into its dock, or into the head
def test_by_hand(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        m, tool = world.shop, TOOLS[nth - 1 if kind == "park" else nth]
        if kind == "park":
            check(m.in_head == tool, "%s: %s in the head" % (what, m.in_head))
            m.put_back(tool)
        else:
            check(m.in_head is None, "%s: %s in the head" % (what, m.in_head))
            m.put_in_head(tool)
            # (it is parked before it is picked, and that fails)
            m.fail_parks = 3
            world.press("Try again")
            play.paused("Tool %d wasn't parked" % (tool,), what + ", stuck")
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", by hand")

# The printer notices by itself that the nozzle is out of the head: that is
# what was asked for, and no nozzle that a print has lost
def test_nozzle_is_out(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        if kind != "park":
            continue
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        tc = world.changer
        world.shop.put_back(TOOLS[nth - 1])
        world.shop.status = {'nozzle_present': "absent"}
        for i in range(indx_toolchanger.LOST_TOOL_CHECK_COUNT):
            check(tc.tool == TOOLS[nth - 1], "%s: %s" % (what, tc.tool))
            tc._lost_tool_event(0.)
        world.reactor.run()
        check(tc.tool is None and tc.notice is None and tc.lost_tool is None
              and not tc.counts['lost_nozzles'], "%s: tool %s, '%s', %s"
              % (what, tc.tool, tc.notice, tc.counts))
        play.paused(get_title(nth, kind), what + ", out of the head")
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", out of the head")

# The dock of a nozzle in the head is taken: it stops in front of it and asks
def test_dock_taken(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        if kind != "pick":
            continue
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        m, tool = world.shop, TOOLS[nth]
        m.put_in_head(tool)
        m.blocked = tool
        world.press("Try again")
        play.paused("Tool %d wasn't parked" % (tool,), what + ", taken")
        m.blocked = None
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", taken")

# X and Y can't be homed any more: the motors are off, a hand takes the head
# out of the docks, and nobody goes on before that
# (homes_left 0: between the printer's own tries.  1 or 2: on the way to where
# a pause parks.  locks_left: the head stays in the dock)
def test_head_is_out(world, idle, undisturbed):
    for (source, nth, kind, what), fails in itertools.product(
            each_change(), ("first home", "last home", "lock")):
        what = "%s, %s" % (what, fails)
        play = Play(world, idle, source)
        if fails == "lock":
            # (a pick comes after the park: that one turns it four times)
            turns = 0
            if kind == "pick" and TOOLS[nth - 1] is not None:
                turns = 4
            fail_at(world, nth, locks_left=turns)
        else:
            homes = 0
            if fails == "last home":
                homes = 2 if kind == "park" else 1
            fail_at(world, nth, homes_left=homes, **FAILS[kind])
        play.go()
        title = get_title(nth, kind)
        play.paused(title, what, motors_off=True)
        check(world.changer.tool == (TOOLS[nth - 1] if kind == "park"
                                     else None),
              "%s: tool %s" % (what, world.changer.tool))
        first = world.due()['number']
        # (somebody has switched them on: nobody has pushed the head)
        world.shop.motors_on = True
        before = len(world.shop.log)
        world.press("Head is out")
        play.paused(title, what + ", the motors on", motors_off=True)
        check(world.due()['number'] > first and not [
            step for step in world.shop.log[before:] if step[0] != "motors"],
              "%s: the motors were on, %s"
              % (what, world.shop.log[before:]))
        world.shop.push_head()
        world.press("Head is out")
        play.go_on()
        play.like(undisturbed, what + ", out by hand")

# ASK=1 only asks again: X and Y go off, also when they are off by the time
# that its turn comes, and nothing moves, turns the lock or is heated (what
# the motors do while they are off is the hand's business).  The answer after
# it is as good as one without it.
def test_ask_again(world, idle, undisturbed):
    m, tc = world.shop, world.changer
    ask = "INDX_RETRY_CHANGE CHANGE=%d ASK=1"
    set_motors, said = m.set_motors_enable, []
    world.gcode.register_output_handler(said.append)
    def asks(what, on):
        before = (list(m.pos), m.in_head, dict(m.in_docks), m.lock_open,
                  world.status['extruder']['target'], list(tc.targets),
                  tc.tool, tc.head_in_dock, len(world.printed))
        done, was_busy = len(m.log), []
        def look(names, enable):
            was_busy.append(tc.busy)
            set_motors(names, enable)
        m.set_motors_enable = look
        number, was_on = world.due()['number'], m.motors_on
        del said[:]
        world.must(ask % (number,))
        m.set_motors_enable = set_motors
        # (a screen tells its user by this line)
        check(("The X and Y motors were on" in " ".join(said))
              == (on and was_on), "%s: said %s" % (what, said))
        check((list(m.pos), m.in_head, dict(m.in_docks), m.lock_open,
               world.status['extruder']['target'], list(tc.targets), tc.tool,
               tc.head_in_dock, len(world.printed)) == before,
              "%s: asked again, and it was %s" % (what, before))
        check(m.log[done:] == [("motors", False)] * on and not any(was_busy)
              and not tc.busy, "%s: %s, busy %s"
              % (what, m.log[done:], was_busy))
        check(world.due()['number'] == number + 1 and world.machine.pr.is_paused
              and number + 1 in [int(line.split("CHANGE=")[1].split()[0])
                                 for line in world.state.asked[
                                     'buttons'].values()],
              "%s: %s, %s" % (what, world.due(), world.state.asked))
        for line in (ask, "INDX_RETRY_CHANGE CHANGE=%d"):
            world.refused(line % (number,), "earlier question")
    for source, nth, kind, what in each_change():
        play = Play(world, idle, source)
        turns = 4 if kind == "pick" and TOOLS[nth - 1] is not None else 0
        fail_at(world, nth, locks_left=turns)
        play.go()
        title = get_title(nth, kind)
        play.paused(title, what, motors_off=True)
        for value in ("2", "-1", "yes"):
            world.refused((ask % (world.due()['number'],))[:-1] + value, "ASK")
        # (somebody has switched them on, and homed or not; then they are off
        # already)
        for on, homed in ((True, "z"), (True, "xyz"), (False, "z")):
            m.motors_on, m.homed = on, homed
            asks("%s, on: %s, homed %s" % (what, on, homed), True)
            play.paused(title, what + ", asked again", motors_off=True)
        # A dock that is not known any more stays that
        world.must("INDX_DOCK_ASIDE DOCK=%d" % (tc.head_in_dock,))
        m.motors_on = True
        asks(what + ", no dock", True)
        check(tc.head_in_dock is None and m.homed == "z" and not m.motors_on
              and "Head is out" in world.state.asked['buttons'],
              "%s: no dock, %s, homed %s" % (what, tc.head_in_dock, m.homed))
        m.push_head()
        world.press("Head is out")
        play.go_on()
        play.like(undisturbed, what + ", asked again")
        # Where the head is known, only the question comes again
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        asks(what + ", Try again", False)
        play.paused(title, what + ", Try again, asked again")
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", Try again, asked again")
        world.refused(ask % (1,), "No tool change is waiting")

# Where the head and the bed are when somebody presses Try again is all the
# same: a jog may have left them anywhere
def test_jogs(world, idle, undisturbed):
    # (a place, as Dockside's arrows move the head, or a line)
    ways = ([(10., 20., 4.)], [(240., 5.)], [(111., 0.), (111., -15.)],
            [(259., 0.), (259., -10.)], [(240., 50.), (262., 50.)],
            [(240., 50.), (258., 54.)],
            [(None, None, 2.)],
            ["G91", "G1 X5"],
            ["M82"], ["G92 X0 Y0 Z0"], ["G1 X100 F60"], ["M220 S50"],
            ["SET_GCODE_OFFSET X=3 Y=2"])
    for source, nth, kind, what in each_change():
        if nth not in (1, 4):
            continue
        for lines in ways:
            play = Play(world, idle, source)
            fail_at(world, nth, **FAILS[kind])
            play.go()
            world.shop.is_jog = True
            for line in lines:
                if isinstance(line, tuple):
                    world.shop.manual_move(line, 50.)
                else:
                    world.must(line)
            world.shop.is_jog = False
            world.press("Try again")
            play.go_on()
            play.like(undisturbed, "%s, %s" % (what, lines))

# While it waits g-code moves no filament: its motor turns the lock
def test_no_filament(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        fed = world.shop.pos[3]
        world.shop.is_jog = True
        for line in ("G1 E5", "G1 E-5 F300", "G1 X100 E3", "M83", "G1 E2",
                     "G90", "M82", "G92 E1", "G1 E5"):
            world.must(line)
        # (as if a G92 had said so)
        says = world.gcode_move.get_status()['gcode_position'][3]
        check(says == 5., "%s: E is %s after G1 E5" % (what, says))
        world.shop.is_jog = False
        check(world.shop.pos[3] == fed, "%s: %s of filament"
              % (what, world.shop.pos[3] - fed))
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", G1 E meanwhile")

# The idle timeout switches the heaters off, and M84 the motors: the nozzle
# is heated again as the print had it, and nobody guesses where the head is
def test_idle_timeout(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        world.must("IDLE_TIMEOUT")
        world.changer.targets = [0.] * 8
        play.paused(get_title(nth, kind), what + ", idle timeout")
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", idle timeout")

# Cancel print asks once more, and ends the print
def test_cancel(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        title = get_title(nth, kind)
        world.press("Cancel print")
        check(world.state.asked['title'] == "Cancel the print?", what)
        world.press("Keep print")
        play.paused(title, what + ", kept")
        # (somebody has closed the question: Resume shows it again)
        world.close_prompt()
        world.refused("RESUME", "isn't")
        play.paused(title, what + ", asked again")
        world.press("Cancel print")
        printed = len(world.printed)
        world.press("Cancel print")
        check(world.due() is None and world.state.asked is None
              and world.changer.current_job()[2] == "none"
              and len(world.printed) == printed
              and not world.machine.pr.is_paused, "%s: canceled: %s, %s, %s"
              % (what, world.due(), world.state.asked,
                 world.changer.current_job()))

# A change that failed while the disk is full: the print is paused and asked
# about as ever, and goes on once there is room
def test_full_disk(world, idle, undisturbed):
    changer = indx_toolchanger.IndxToolchanger
    for source, nth, kind, what in each_change():
        play, tc = Play(world, idle, source), world.changer
        began, tried = [], []
        # (the motor of the lock, in the dock: as in test_head_is_out)
        turns = 4 if kind == "pick" and TOOLS[nth - 1] is not None else 0
        fail_at(world, nth, locks_left=turns)
        def write(*args, **kwargs):
            # (from the fault on: the beginning of that change is written)
            if world.shop.locks_left is not None:
                began.append(args)
            elif began:
                tried.append(args)
                raise world.gcode.error("Unable to write the state file")
        tc._write_state = write
        play.go()
        play.paused(get_title(nth, kind), what + ", a full disk",
                    motors_off=True)
        check(tried, what + ": nothing was to be written")
        tc._write_state = lambda *args, **kwargs: None
        world.shop.push_head()
        world.press("Head is out")
        play.go_on()
        play.like(undisturbed, what + ", a full disk")

# The host ends its print: the question waits until its pause is cleared, and
# keeps nothing warm
def test_host_ends(world, idle, undisturbed):
    for source, nth, kind, what in each_change():
        if source != "host":
            continue
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        number = world.due()['number']
        world.must("HOST_PRINT STATE=end", "host")
        for line in ("INDX_RETRY_CHANGE CHANGE=%d" % (number,),
                     "INDX_RETRY_CHANGE CHANGE=%d ASK=1" % (number,), "T1",
                     "G28", "HOST_PRINT STATE=start"):
            world.refused(line, "tool change of a finished print")
        ran = world.must("IDLE_TIMEOUT")
        check("TURN_OFF_HEATERS" in ran and "M84" in ran,
              "%s: the idle timeout after the print: %s" % (what, ran))
        world.must("CLEAR_PAUSE")
        check(world.due() is None and world.state.asked is None,
              "%s: the pause is over: %s" % (what, world.state.asked))
        world.must("G28")

# A host that has sent more of its print before the change was over gets the
# error, as it did before there was a question: those lines would run at the
# place of the pause.  What asks for the state of the printer, or ends the
# print, is none of them
def test_lines_ahead(world, idle, undisturbed):
    io = world.objects['gcode_io']
    for ahead, asks in (((), True), (("M105",), True),
                        (("N7 M105*32", "M114"), True),
                        (("HOST_PRINT STATE=end",), True),
                        (("G1 X5 E1",), False), (("M105", "G1 X5"), False),
                        (("N8 G1 X5*3", "M105"), False), (("G1",), False),
                        (("M104 S0",), False), (("T2",), False)):
        play = Play(world, idle, "host")
        fail_at(world, 1, fail_parks=3)
        io.waiting_lines = ahead
        world.must("HOST_PRINT STATE=start", "host")
        for line in play.lines[:4]:
            world.must(line, "host")
        error, sent = world.send(play.lines[4], "host")
        io.waiting_lines = ()
        check((error is None) == asks and (world.due() is not None) == asks
              and world.machine.pr.is_paused == asks,
              "%s sent ahead: %s, %s" % (ahead, error, world.due()))
        if not asks:
            check("Couldn't park tool 0" in error, error)

# The pseudo-terminal of the host, with the real reader of klippy
class Wire:
    def __init__(self, world):
        self.world = world
        self.peer, self.own = socket.socketpair()
        for sock in (self.peer, self.own):
            sock.setblocking(False)
        world.get_start_args = lambda: {'gcode_fd': self.own.fileno()}
        world.reactor.register_fd = lambda fd, callback: callback
        world.reactor.unregister_fd = lambda handle: None
        self.fake, self.cancels = world.objects['gcode_io'], 0
        self.io = world.objects['gcode_io'] = gcode.GCodeIO(world)
        world.register_event_handler("pause_resume:cancel_host_print",
                                     self._note_cancel)
        self.late, self.soon, self.pause = b"", [], world.reactor.pause
    # Lines that are still on their way when klippy waits for them (soon, each
    # in a read of its own)
    def _pause(self, waketime):
        if self.soon:
            self.peer.sendall(self.soon.pop(0))
            self.io._process_data(0.)
        return self.pause(waketime)
    # A fresh printer, that is busy (as one is that moves).  Before
    # a tool change is on its way to a dock more comes in (late)
    def fresh(self, idle):
        self.world.fresh(idle)
        self.world.reactor.pause = self._pause
        self.world.status['idle_timeout']['state'] = "Printing"
        self.io.moves_read = self.io.moves_run = self.cancels = 0
        self.read()
        front = self.world.changer._goto_dock_front
        def goto_dock_front(dock):
            late, self.late = self.late, b""
            if late:
                self.write(late)
            front(dock)
        self.world.changer._goto_dock_front = goto_dock_front
    def _note_cancel(self):
        self.cancels += 1
    def close(self):
        world = self.world
        world.objects['gcode_io'] = self.fake
        world.reactor.pause = self.pause
        for handler in (self._note_cancel, self.io._handle_cancel):
            world.handlers["pause_resume:cancel_host_print"].remove(handler)
        world.handlers["gcode:command_error"].clear()
        del world.get_start_args
        world.gcode.output_callbacks.remove(self.io._respond_raw)
        self.peer.close()
        self.own.close()
    # What the host sends is read at once.  Returns what it was told
    def write(self, *blocks):
        for block in blocks:
            self.peer.sendall(block)
            self.io._process_data(0.)
        check(not self.world.shop.faults, "%s" % (self.world.shop.faults,))
        self.world.changer.get_status(0.)
    def read(self):
        try:
            return self.peer.recv(1 << 20).decode().split("\n")[:-1]
        except BlockingIOError:
            return []

# The print of a host up to its first tool change
def start_on_wire(world, wire, idle):
    play = Play(world, idle, "host")
    wire.fresh(idle)
    wire.write(b"HOST_PRINT STATE=start\n"
               + "\n".join(play.lines[:4]).encode() + b"\n")
    wire.read()
    return play

# The print was stopped: the host heard the error, then once that it is to
# cancel, and then an answer to each of its lines.  None of them ran but those
# that do in every stop, and the next print is a clean one
def check_stopped(world, wire, what, words, count, ran=()):
    said, m, tc = wire.read(), world.shop, world.changer
    check(said.count("ok") == count
          and said.count("// action:cancel") == 1 and wire.cancels == 1
          and [s for s in said if s.startswith("!!") and words in s]
          and max([i for i, s in enumerate(said) if s.startswith("!!")])
          < said.index("// action:cancel") < said.index("ok"),
          "%s: the host was told %s, %d cancels" % (what, said, wire.cancels))
    check(tc.current_job()[2] == "none" and world.due() is None
          and not world.machine.pr.is_paused and world.state.asked is None,
          "%s: %s, %s" % (what, tc.current_job(), world.state.asked))
    names = [s.name for s in world.sent if s.name in ("M105", "M104")]
    check(names == list(ran), "%s: ran %s" % (what, names))
    # What the host sends for the cancel, and its next print
    world.sent = []
    wire.write(b"M104 S0\nHOST_PRINT STATE=end\n")
    m.__dict__.update(fail_parks=0, fail_picks=0, locks_left=None)
    before, job = len(world.printed), tc.current_job()[0]
    wire.write(b"HOST_PRINT STATE=start\nG28\nG90\nG1 X90 Y70\n",
               b"G1 X91\nG1 X92\n")
    check([s.name for s in world.sent if s.name == "M104"] == ["M104"]
          and tc.current_job() == (job + 1, "host", "printing")
          and [p.line for p in world.printed[before:]]
          == ["G1 X90 Y70", "G1 X91", "G1 X92"],
          "%s, the next print: %s, printed %s"
          % (what, tc.current_job(), world.printed[before:]))
    said = wire.read()
    check(said.count("ok") == 8 and wire.cancels == 1
          and not [s for s in said if "action:cancel" in s or "!!" in s],
          "%s, the next print: the host was told %s" % (what, said))

# (#481) A tool change of a host's print that fails and that nobody can be
# asked about - as the host has sent more lines, or as it was a step of a
# macro, or without the macros of the question - stops that print: none of the
# lines that were read by then runs, from a dock and with the wrong tool
def test_lines_behind_a_failed_change(world, idle, undisturbed):
    wire = Wire(world)
    tc, m = world.changer, world.shop
    handlers = world.gcode.ready_gcode_handlers
    handlers["SCRIPT"] = lambda gcmd: (
        world.gcode.run_script_from_command("T3"))
    ask = world.objects["gcode_macro _TOOL_CHANGE_ASK"]
    moves = b"G1 X120\nG1 X130 Y90\n"
    for kind, fails, words in (
            ("park", FAILS["park"], "Couldn't park tool 0"),
            ("pick", FAILS["pick"], "Couldn't pick up tool 3"),
            ("stuck", {'locks_left': 0}, "The motor of the lock"),
            # (refused before anything has moved: the wrong tool all the same)
            ("refused", None, "Dock 3 isn't calibrated")):
        for name, blocks, late, end, count, ran in (
                ("one read", [b"T3\n" + moves], b"", b"", 3, ()),
                ("a second read", [b"T3\n"], moves, b"", 3, ()),
                ("both", [b"T3\nG1 X120\n"], b"G1 X130 Y90\nM104 S210\n",
                 b"", 4, ()),
                ("the next reads", [b"T3\n"], b"", b"", 3, ()),
                ("a line that was started", [b"T3\nG1 X1"], b"2", b"0\n", 2,
                 ()),
                ("only the start of one", [b"T3\nG1 X12"], b"", b"0\n", 2,
                 ()),
                ("what runs in a stop", [b"T3\nM105\n" + moves + b"M1"],
                 b"05\n", b"", 5, ("M105", "M105")),
                ("a macro", [b"SCRIPT\n"], b"", b"", 1, ()),
                ("a macro, and lines", [b"SCRIPT\n" + moves], b"", b"", 3,
                 ()),
                ("no question", [b"T3\n"], b"", b"", 1, ())):
            what = "%s, %s" % (kind, name)
            if kind == "refused" and (late or name == "a second read"):
                continue
            # (what fails in a dock takes a while: they have come by then)
            if kind != "refused" and name == "the next reads":
                continue
            play = start_on_wire(world, wire, idle)
            printed, docks = len(world.printed), list(tc.docks)
            if name == "no question":
                del world.objects["gcode_macro _TOOL_CHANGE_ASK"]
            if fails is None:
                tc.docks[3] = None
            else:
                fail_at(world, 1, **fails)
            wire.late, world.sent = late, []
            if name == "the next reads":
                wire.soon = [b"G1 X120\n", b"G1 X130 Y90\n"]
            wire.write(*blocks)
            check(not wire.soon, "%s: not read" % (what,))
            place = list(m.pos)
            if end:
                wire.write(end)
            world.objects["gcode_macro _TOOL_CHANGE_ASK"] = ask
            tc.docks[:] = docks
            check(len(world.printed) == printed and m.pos == place,
                  "%s: printed %s, from %s to %s" % (
                      what, world.printed[printed:], place, m.pos))
            if kind == "stuck":
                # (a hand takes the head out)
                m.pos[:3] = [140., 90., 50.]
                world.gcode_move.reset_last_position()
                tc._note_in_dock(None)
                m.in_head = 0
                tc._set_tool(0)
                world.state.hands = None
            check_stopped(world, wire, what, words, count, ran)
    del handlers["SCRIPT"]
    wire.close()

# The same for every other line that fails and leaves the head somewhere else,
# or X and Y not homed.  One that has done nothing stops no print, nor does
# one of nobody's print.  A stop that is under way goes its own way
def test_lines_behind_a_failed_line(world, idle, undisturbed):
    wire = Wire(world)
    tc, m, gc = world.changer, world.shop, world.gcode
    def fail(*moves):
        for pos in moves:
            m.manual_move(pos, 100.)
        raise gc.error("It failed")
    # (a spool join changes the tool by itself, and goes back to the print)
    def join(gcmd):
        pos = list(m.pos)
        try:
            tc._change_tool(3)
        except gc.error:
            m.manual_move([None, 80.], 100.)
            m.manual_move(pos, 100.)
            raise
    def cancel_waits(gcmd):
        world.machine.pr.requests = [("CANCEL_PRINT", tc.current_job()[0])]
        fail([90., 90.])
    def shut_down(gcmd):
        world.is_shutdown = lambda: True
        fail([90., 90.])
    commands = {
        "JOIN": join, "CLEAN": lambda gcmd: fail([240., 90.]),
        "MEASURE": lambda gcmd: fail([None, None, 1.]), "CANCELED":
        cancel_waits, "NOTHING": lambda gcmd: fail(),
        # (a move of which the mesh has made a part, or an arc: #498.  And one
        # that is refused before it moves anything)
        "G2": lambda gcmd: fail([90., 90.]), "G3": lambda gcmd: fail(),
        "SHUT": shut_down,
        # (there and back again)
        "LOOK": lambda gcmd: fail([90., 90.], list(m.pos)),
        "SCRIPT": lambda gcmd: gc.run_script_from_command("CLEAN")}
    gc.ready_gcode_handlers.update(commands)
    more = b"\nG1 X120\nG1 X130 Y90\n"
    for line, words in (("JOIN", "Couldn't park tool 0"), ("CLEAN", "failed"),
                        ("MEASURE", "failed"), ("SCRIPT", "failed"),
                        ("N5 G2 X90 Y90 I5 J5", "failed"),
                        ("G28", "No stall")):
        play = start_on_wire(world, wire, idle)
        printed, world.sent = len(world.printed), []
        fail_at(world, 1, fail_parks=3)
        m.homes_left = 0 if line == "G28" else None
        wire.write(line.encode() + more)
        check(len(world.printed) == printed, "%s: printed %s"
              % (line, world.printed[printed:]))
        if line == "G28":
            m.homed = "xyz"
        check_stopped(world, wire, line, words, 3)
    # What goes on
    def goes_on(what, line, job, errors=1):
        before = len(world.printed)
        wire.write(line + more)
        said = wire.read()
        check([p.line for p in world.printed[before:]]
              == ["G1 X120", "G1 X130 Y90"] and tc.current_job() == job
              and wire.cancels == 0 and said.count("ok") == 3
              and "// action:cancel" not in said
              and len([s for s in said if s.startswith("!!")]) == errors,
              "%s: printed %s, %s, the host was told %s" % (
                  what, world.printed[before:], tc.current_job(), said))
    for line in (b"NOTHING", b"LOOK", b"\xff\xfe", b"HOST_PRINT STATE=x",
                 b"N5 G3 X90 Y90 I5 J5"):
        start_on_wire(world, wire, idle)
        goes_on(line, line, (1, "host", "printing"))
    for line in (b"T3", b"CLEAN", b"T3 S=x"):
        wire.fresh(idle)
        fail_at(world, 1, fail_parks=3)
        goes_on("no print, %s" % (line,), line, tc.current_job())
    # A cancel of a screen has the next turn: it tells the host itself
    start_on_wire(world, wire, idle)
    before = len(world.printed)
    wire.write(b"CANCELED" + more)
    check(len(world.printed) == before and wire.cancels == 0
          and "// action:cancel" not in wire.read(),
          "a cancel waits: printed %s, %d cancels"
          % (world.printed[before:], wire.cancels))
    world.machine.pr.requests = []
    # A host that cancels its print itself (without macros, and before it says
    # that it is over): what it sends then is for that, and runs to its end
    start_on_wire(world, wire, idle)
    world.sent = []
    wire.write(b"CANCEL_PRINT_BASE\nCLEAN\nM104 S0\n")
    said = wire.read()
    check("M104" in [s.name for s in world.sent] and wire.cancels == 1
          and said.count("// action:cancel") == 1 and said.count("ok") == 3,
          "canceled by the host: ran %s, the host was told %s"
          % ([s.name for s in world.sent], said))
    # Klippy has stopped, and said so
    start_on_wire(world, wire, idle)
    wire.write(b"SHUT\n")
    del world.is_shutdown
    check(wire.cancels == 0, "a shutdown: %d cancels" % (wire.cancels,))
    # A change that is refused before it begins, with one that failed before
    # it (in a print that is over): nothing of that one is asked
    start_on_wire(world, wire, idle)
    fail_at(world, 1, fail_parks=3)
    wire.write(b"JOIN\n", b"HOST_PRINT STATE=start\n", b"T3 S=x\n")
    check(world.due() is None and wire.cancels == 2, "a change that can't be"
          " read: %s, %d cancels" % (world.due(), wire.cancels))
    # A file has no lines here: it stops with the error
    wire.fresh(idle)
    play = Play(world, idle, "file")
    ask = world.objects.pop("gcode_macro _TOOL_CHANGE_ASK")
    fail_at(world, 1, fail_parks=3)
    play.go()
    world.objects["gcode_macro _TOOL_CHANGE_ASK"] = ask
    check(world.machine.stats.state == "error" and wire.cancels == 0
          and "// action:cancel" not in wire.read(), "a file: %s, %d cancels"
          % (world.machine.stats.state, wire.cancels))
    # A print that its host has not announced, seen by its moves: also when
    # nobody has looked since they came
    for line, asks in ((b"T3\n", True), (b"T3" + more, False),
                       (b"SCRIPT" + more, False)):
        wire.fresh(idle)
        moves = b"".join([b"G1 X%d Y80\n" % (90 + i,) for i in range(20)])
        fail_at(world, 1, fail_parks=3)
        os.write(wire.peer.fileno(), moves)
        wire.io._process_data(0.)
        before = len(world.printed)
        wire.write(line)
        check((world.due() is not None) == asks
              and wire.cancels == (not asks)
              and len(world.printed) == before, "a print that is not"
              " announced, %s: %s, %d cancels, printed %s" % (
                  line, world.due(), wire.cancels, world.printed[before:]))
    # A print that is not to go on, or not to start, while something waits for
    # a hand: nor do the lines run that the host has sent with that
    start_on_wire(world, wire, idle)
    fail_at(world, 1, fail_parks=3)
    wire.write(b"T3\n")
    for state, told in (("resume", "paused"), ("start", "cancel")):
        if state == "start":
            wire.write(b"HOST_PRINT STATE=end\n")
        check(world.due() is not None, "%s: nothing waits" % (state,))
        wire.read()
        before = world.where()
        wire.write(b"HOST_PRINT STATE=" + state.encode() + more)
        said = wire.read()
        check(world.where() == before and said.count("ok") == 3
              and [s for s in said if "action:" in s] == ["// action:" + told],
              "a %s that is refused: %s, the host was told %s"
              % (state, world.printed[-2:], said))
    for name in commands:
        del gc.ready_gcode_handlers[name]
    wire.close()

# (#500) A line that was to begin the print, or to let it go on, is refused,
# for whatever is wrong with it: the moves that the host has sent behind it
# don't run in the pause, nor while somebody may have a hand at a tool.  The
# host is told once, each line has its answer, and what it sends then runs
def test_refused_begin(world, idle, undisturbed):
    wire = Wire(world)
    tc, m, gc = world.changer, world.shop, world.gcode
    pr = world.machine.pr
    more = b"\nG1 X120\nG1 X130 Y90\n"
    begins = (b"RESUME", b"RESUME X", b"RESUME_BASE", b"N7 resume_base",
              b"RESUME_BASE X", b"HOST_PRINT STATE=resume",
              b"HOST_PRINT STATE=resume TEMP=-1", b"HOST_PRINT STATE=resume X",
              b"HOST_PRINT STATE=resume TEMP=hot", b"HOST_PRINT STATE=go",
              b"HOST_PRINT", b"\xff\xfe")
    starts = (b"HOST_PRINT STATE=start", b"HOST_PRINT STATE=start TEMP=-1",
              b"HOST_PRINT STATE=start X", b"HOST_PRINT STATE=start TEMP=x")
    def refused(what, line, told):
        printed, place = len(world.printed), world.where()
        wire.read()
        wire.write(line + more)
        said = wire.read()
        check(len(world.printed) == printed and world.where() == place
              and [s for s in said if "action:" in s] == ["// action:" + told]
              and said.count("ok") == 3, "%s, %s: printed %s, from %s to %s,"
              " the host was told %s" % (what, line, world.printed[printed:],
                                         place, world.where(), said))
    for line in begins + starts:
        ends = line in starts
        # A tool change has failed, and waits for a hand
        start_on_wire(world, wire, idle)
        fail_at(world, 1, fail_parks=3)
        wire.write(b"T3\n")
        if ends:
            wire.write(b"HOST_PRINT STATE=end\n")
        due = world.due()
        check(due is not None, "%s: nothing waits" % (line,))
        refused("a tool change waits", line, "cancel" if ends else "paused")
        check(world.due() == due, "%s: %s waits, was %s"
              % (line, world.due(), due))
        if ends:
            continue
        # The print is paused, and nothing waits: only what is wrong with the
        # line
        start_on_wire(world, wire, idle)
        wire.write(b"PAUSE\n")
        if line in (b"RESUME", b"RESUME_BASE", b"N7 resume_base",
                    b"HOST_PRINT STATE=resume"):
            tc.tool = 3
        refused("a pause", line, "paused")
        tc.tool = 0
        check(pr.is_paused and tc.current_job() == (1, "host", "paused"),
              "%s: %s" % (line, tc.current_job()))
        # A host moves the head in a pause as it likes: also behind a move that
        # is refused
        printed = len(world.printed)
        wire.write(b"G3 X90 Y90 I5 J5" + more)
        check([p.line for p in world.printed[printed:]]
              == ["G1 X120", "G1 X130 Y90"], "moves in a pause: %s, %s"
              % (world.printed[printed:], wire.read()))
        wire.read()
        # It goes on with the next one that is right
        printed = len(world.printed)
        wire.write(b"HOST_PRINT STATE=resume" + more)
        said = wire.read()
        check([p.line for p in world.printed[printed:]]
              == ["G1 X120", "G1 X130 Y90"]
              and tc.current_job() == (1, "host", "printing"),
              "%s, resumed later: %s, %s, told %s" % (
                  line, world.printed[printed:], tc.current_job(), said))
    # No print, and nothing that waits: a line that fails holds up nothing
    for line in starts[1:] + (b"RESUME X", b"NOSUCH"):
        wire.fresh(idle)
        printed = len(world.printed)
        wire.write(line + more)
        said = wire.read()
        check(len(world.printed) == printed + 2
              and not [s for s in said if "action:" in s],
              "no print, %s: %s, the host was told %s"
              % (line, world.printed[printed:], said))
    wire.close()

# The same for a line that repeats the change and fails again, or only asks
# again; for a pause whose print is over, for a file that is paused, and for a
# print that a host has not announced.  In none of them the head may move while
# somebody has a hand at a tool
def test_refused_in_other_pauses(world, idle, undisturbed):
    wire = Wire(world)
    tc, m, pr = world.changer, world.shop, world.machine.pr
    more = b"\nG1 X120\nG1 X130 Y90\n"
    # (where: what must be as it was)
    def stays(what, line, told, where=world.where):
        printed, place = len(world.printed), where()
        wire.read()
        wire.write(line + more)
        said = wire.read()
        check(len(world.printed) == printed and where() == place
              and [s for s in said if "action:" in s
                   and "prompt" not in s] == ["// action:" + told]
              and said.count("ok") == 3, "%s, %s: printed %s, from %s to %s,"
              " the host was told %s" % (what, line, world.printed[printed:],
                                         place, where(), said))
    for again in ("fails", "asks", "old button", "works"):
        start_on_wire(world, wire, idle)
        fail_at(world, 1, fail_parks=3)
        wire.write(b"T3\n")
        number = world.due()['number']
        line = b"INDX_RETRY_CHANGE CHANGE=%d" % (number,)
        printed = len(world.printed)
        # (that is the answer to the question)
        world.state.answers = again in ("fails", "works")
        if again == "works":
            wire.write(line + more)
            check([p.line for p in world.printed[printed:]]
                  == ["G1 X120", "G1 X130 Y90"] and world.due() is None
                  and tc.current_job() == (1, "host", "printing"),
                  "repeated by the host: %s, %s" % (world.printed[printed:],
                                                    wire.read()))
            continue
        if again == "fails":
            m.fail_parks = 3
        elif again == "asks":
            line += b" ASK=1"
        else:
            line = b"INDX_RETRY_CHANGE CHANGE=%d" % (number + 5,)
        # (the change that is repeated comes back to the same place)
        stays("repeated by the host, " + again, line, "paused",
              lambda: list(m.pos))
        check(world.due()['number'] == number + (again != "old button")
              and pr.is_paused, "%s: %s" % (again, world.due()))
    world.state.answers = False
    # The print of the pause is over
    for line in (b"RESUME", b"RESUME X", b"RESUME_BASE", b"HOST_PRINT",
                 b"HOST_PRINT STATE=start TEMP=-1"):
        start_on_wire(world, wire, idle)
        wire.write(b"PAUSE\n", b"HOST_PRINT STATE=end\n")
        check(tc.current_job()[2] == "none" and pr.is_paused,
              "a print that is over: %s" % (tc.current_job(),))
        if line in (b"RESUME", b"RESUME_BASE"):
            tc.tool = 3
        stays("a print that is over", line, "cancel")
        tc.tool = 0
    # Another line that fails then is one of the next print, which its host has
    # not announced: that begins all the same
    start_on_wire(world, wire, idle)
    wire.write(b"PAUSE\n", b"HOST_PRINT STATE=end\n")
    printed = len(world.printed)
    wire.read()
    wire.write(b"SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=nosuch"
               b" VALUE=1" + more)
    said = wire.read()
    check(tc.current_job()[2] == "none" and pr.is_paused
          and [p.line for p in world.printed[printed:]]
          == ["G1 X120", "G1 X130 Y90"]
          and not [s for s in said if "action:" in s and "prompt" not in s]
          and [s for s in said if s.startswith("!!")],
          "a start with an error, after a pause that is left: printed %s, the"
          " host was told %s" % (world.printed[printed:], said))
    # A file is paused, with a tool change that waits
    wire.fresh(idle)
    play = Play(world, idle, "file")
    fail_at(world, 1, fail_parks=3)
    play.go()
    due = world.due()
    check(due is not None and tc.current_job() == (1, "file", "paused"),
          "a file: %s, %s" % (due, tc.current_job()))
    for line in (b"RESUME X", b"T3", b"RESUME_BASE X",
                 b"INDX_RETRY_CHANGE CHANGE=%d ASK=1" % (due['number'],)):
        stays("a file is paused", line, "paused", lambda: list(m.pos))
    # A print that its host has not announced, seen by its moves while a load
    # waits for an answer: no line that fails is passed over
    for line in (b"T3", b"G28", b"RESUME X", b"HOST_PRINT STATE=start TEMP=-1"):
        wire.fresh(idle)
        error, sent = world.send("LOAD_FILAMENT TOOL=0 MATERIAL=PLA")
        check(error is None and tc.get_hands_on() is not None,
              "a load: %s, %s" % (error, tc.get_hands_on()))
        # (these run: nothing asks what a move is for)
        world.state.answers = True
        wire.write(b"".join([b"G1 X%d Y80\n" % (90 + i,) for i in range(20)]))
        world.state.answers = False
        check(tc.current_job()[1:] == ("host", "printing"),
              "not announced: %s" % (tc.current_job(),))
        stays("not announced, in a load", line, "cancel")
    wire.close()

# What else a line of a host may be that leaves its print where it can't go on
def test_other_lines(world, idle, undisturbed):
    wire = Wire(world)
    tc, m, gc = world.changer, world.shop, world.gcode
    pr, handlers = world.machine.pr, gc.ready_gcode_handlers
    more = b"\nG1 X120\nG1 X130 Y90\n"
    # A tool that doesn't exist, whichever command asks for it
    for line, words in ((b"INDX_PICK_TOOL TOOL=9", "maximum of 7"),
                        (b"INDX_PICK_TOOL TOOL=x", "unable to parse"),
                        (b"INDX_PICK_TOOL", "missing TOOL")):
        start_on_wire(world, wire, idle)
        printed, world.sent = len(world.printed), []
        wire.write(line + more)
        check(len(world.printed) == printed, "%s: printed %s"
              % (line, world.printed[printed:]))
        check_stopped(world, wire, line, words, 3)
    # A RESUME that is refused, that fails, or after which the print is still
    # paused: the host hears so, and what it sent with it doesn't run in the
    # pause.  It can resume the print later
    def fail(gcmd):
        raise gc.error("It failed")
    resume = pr.prev["RESUME"]
    for what, prev, tool in (("another tool", resume, 3),
                             ("a macro that fails", fail, 0),
                             ("a macro that only says so",
                              lambda gcmd: gcmd.respond_info("no"), 0)):
        for line in (b"RESUME", b"NEST"):
            start_on_wire(world, wire, idle)
            handlers["NEST"] = lambda gcmd: gc.run_script_from_command("RESUME")
            wire.write(b"PAUSE\n")
            wire.read()
            printed, place = len(world.printed), list(m.pos)
            pr.prev["RESUME"], tc.tool = prev, tool
            wire.soon = [b"G1 X131\n"]
            wire.write(line + more)
            pr.prev["RESUME"], tc.tool = resume, 0
            said = wire.read()
            check(world.printed[printed:] == [] and m.pos == place
                  and tc.current_job() == (1, "host", "paused")
                  and [s for s in said if "action:" in s]
                  == ["// action:paused"] and said.count("ok") == 4
                  and world.status['extruder']['target'],
                  "%s, %s: printed %s, %s, the host was told %s" % (
                      line, what, world.printed[printed:], tc.current_job(),
                      said))
            wire.write(b"RESUME" + more)
            check([p.line for p in world.printed[printed:]]
                  == ["G1 X120", "G1 X130 Y90"]
                  and tc.current_job() == (1, "host", "printing"),
                  "%s, %s, resumed later: %s, %s" % (
                      line, what, world.printed[printed:], wire.read()))
    # (one too many stops nothing, nor does one of a console)
    start_on_wire(world, wire, idle)
    printed = len(world.printed)
    wire.write(b"RESUME" + more)
    check(len(world.printed) == printed + 2, "a RESUME without a pause")
    wire.write(b"PAUSE\n")
    wire.read()
    tc.tool = 3
    error, sent = world.send("RESUME")
    tc.tool = 0
    check(error and "action:" not in "".join(wire.read()),
          "a RESUME of a console: %s" % (error,))
    # The same for one with HOST_PRINT whose nozzle doesn't heat up again
    start_on_wire(world, wire, idle)
    wire.write(b"HOST_PRINT STATE=pause\n")
    m109, tc.from_host.pause_temp = handlers["M109"], 210.
    handlers["M109"] = fail
    printed, ignored = len(world.printed), wire.read()
    wire.write(b"HOST_PRINT STATE=resume" + more)
    handlers["M109"], said = m109, wire.read()
    check(len(world.printed) == printed
          and tc.current_job() == (1, "host", "paused")
          and [s for s in said if "action:" in s] == ["// action:paused"],
          "STATE=resume that can't heat: printed %s, %s, the host was told %s"
          % (world.printed[printed:], tc.current_job(), said))
    # A tool change that fails among the lines that a pause waits for: that
    # is no time for a question, and there is no print to pause
    start_on_wire(world, wire, idle)
    fail_at(world, 1, fail_parks=3)
    printed, world.sent = len(world.printed), []
    wire.soon = [b"G1 X115\nT3\nG1 X120\n"]
    error, sent = world.send("PAUSE")
    said = wire.read()
    check([p.line for p in world.printed[printed:]] == ["G1 X115"]
          and tc.current_job()[2] == "none" and world.due() is None
          and world.state.asked is None and not pr.is_pause_held()
          and [s for s in said if "action:" in s]
          == ["// action:paused", "// action:cancel"]
          and [s for s in said if "already over" in s]
          and not world.status['extruder']['target'],
          "a change that fails before a pause: %s, %s, %s, %s" % (
              world.printed[printed:], tc.current_job(), world.due(), said))
    del handlers["NEST"]
    wire.close()

# A nozzle that is lost while a line of the host runs which then fails, or
# while its print is canceled: that print is over, and there is none to pause.
# The next one is none of that business
def test_lost_nozzle(world, idle, undisturbed):
    wire = Wire(world)
    tc, m, gc = world.changer, world.shop, world.gcode
    pr, handlers = world.machine.pr, gc.ready_gcode_handlers
    def clean(gcmd):
        m.manual_move([240., 90.], 100.)
        raise gc.error("The heater was turned off")
    handlers["CLEAN"] = clean
    moves = b"".join([b"G1 X%d Y80\n" % (90 + i,) for i in range(25)])
    announced = b"HOST_PRINT STATE=start\nG1 X90 Y80\n"
    get_mutex = gc.get_mutex
    tc.head.set_heater_inhibit = lambda reason: None
    # What runs before the mutex is free for the lost nozzle
    def lose(before):
        class Mutex:
            def __enter__(self):
                gc.get_mutex = get_mutex
                before()
            def __exit__(self, *args):
                pass
        gc.get_mutex = Mutex
        tc._handle_lost_tool(0.)
        gc.get_mutex = get_mutex
        check(tc.tool is None and tc.notice, "the nozzle isn't missed")
        tc._set_tool(0)
        tc.notice = None
    for what, lines, job, told in (
            ("a line that fails", [b"CLEAN\nG1 X120\n"], (1, None, "none"),
             ["cancel"]),
            ("a cancel", [b"CANCEL_PRINT_BASE\n"], (1, None, "none"),
             ["cancel"]),
            ("another print", [b"HOST_PRINT STATE=end\n", announced],
             (2, "host", "printing"), []),
            ("another print, not announced",
             [b"HOST_PRINT STATE=end\n", moves], (2, "host", "printing"), []),
            # (the print goes on: it is paused, with the tool that it had)
            ("a line", [b"G1 X120\n"], (1, "host", "paused"), ["paused"])):
        start_on_wire(world, wire, idle)
        lose(lambda: wire.write(*lines))
        said = [s[10:] for s in wire.read() if s.startswith("// action:")]
        check(tc.current_job() == job and said == told
              and pr.is_pause_held() == (job[2] == "paused")
              and not tc.pause_without_print(), "%s: %s, held %s, the host was"
              " told %s" % (what, tc.current_job(), pr.is_pause_held(), said))
        if pr.is_paused:
            check(pr.print_tool[0] == 0, "%s: paused with %s"
                  % (what, pr.print_tool))
            continue
        # The next print, or the one that runs, can be paused
        if job[2] == "none":
            wire.write(moves)
        error, sent = world.send("PAUSE")
        check(error is None and tc.current_job() == (2, "host", "paused"),
              "%s, the next print: %s, %s" % (what, error, tc.current_job()))
    # Seen before its host's print is known, and that it is one by then
    wire.fresh(idle)
    lose(lambda: wire.write(moves))
    check(tc.current_job() == (1, "host", "paused"),
          "in its first moves: %s" % (tc.current_job(),))
    del handlers["CLEAN"]
    wire.close()

# A nozzle that falls off with no print: one that waits for its time does not
# start before a pick or INDX_SET_TOOL has ended that.  A pick that fails has
# not: the hand is in there once more
def test_print_after_lost_nozzle(world, idle, undisturbed):
    tc, m = world.changer, world.shop
    name = "good.gcode"
    for what, seated, line, starts in (
            ("a nozzle that isn't back", False, None, False),
            ("a pick that fails", False, "INDX_PICK_TOOL TOOL=0", False),
            ("a pick", True, "INDX_PICK_TOOL TOOL=0", True),
            ("a head that stays empty", True, "INDX_SET_TOOL TOOL=-1", True)):
        world.fresh(idle)
        error, sent = world.send("PRINT_AFTER FILE=%s MINUTES=30" % (name,))
        check(error is None, "PRINT_AFTER: %s" % (error,))
        m.in_head, m.lock_open = None, False
        m.status = {'nozzle_present': "absent"}
        for i in range(2):
            tc._lost_tool_event(0.)
        world.reactor.run()
        check(tc.notice == "The head lost the nozzle of T0",
              "the nozzle isn't missed: %s" % (tc.notice,))
        if seated:
            m.in_docks[0] = 0
        if line is not None:
            error, sent = world.send(line)
            check((error is None) == starts, "%s: %s" % (what, error))
        # (looked at once more, as after a tool change that was cut short)
        tc.verified = False
        tc._verify_state()
        # Its time comes
        at, prints = len(m.log), world.machine.stats.job_count
        error = None
        try:
            world.gcode.run_script(
                world.timers["_PRINT_AFTER"].timer_gcode.render())
        except world.gcode.error as e:
            error = str(e)
        world.reactor.run()
        prints = world.machine.stats.job_count - prints
        check((error is None and prints == 1) if starts else
              (error is not None and "the head lost the nozzle of T0" in error
               and prints == 0 and len(m.log) == at),
              "a delayed print after %s: %s, %d prints, moved %s"
              % (what, error, prints, m.log[at:]))

# What closes its own prompt, or asks something, leaves this question alone
def test_other_prompts(world, idle, undisturbed):
    def macro(name):
        return world.objects["gcode_macro " + name].variables
    for source, nth, kind, what in each_change():
        if nth != 1:
            continue
        play = Play(world, idle, source)
        fail_at(world, nth, **FAILS[kind])
        play.go()
        title = get_title(nth, kind)
        world.must("_WASTEBIN_WARN FILL=3000 CAPACITY=3000")
        play.paused(title, what + ", the waste bin is full")
        macro("AUTOLOAD").update(asking=5)
        world.must("_AUTOLOAD_OVER")
        check(macro("AUTOLOAD")['asking'] == -1, "the offer isn't over")
        play.paused(title, what + ", an offer to load is over")
        macro("PRINT_AFTER").update(asking=True)
        world.must("PRINT_AFTER CANCEL=1")
        check(not macro("PRINT_AFTER")['asking'], "still asks for the plate")
        play.paused(title, what + ", no delayed print")
        # (the Close of the last message before it, of the last number that
        # the macros have saved)
        world.refused("_FILAMENT_STUCK_CLOSE WARNING=%d" % (
            world.variables['question_asked'],), "earlier message")
        world.press("Try again")
        play.go_on()
        play.like(undisturbed, what + ", other prompts")

# Who is not asked: a change that is no line of the print itself ends with
# its error, as does every one without the macros of the question
def test_who_is_asked(world, idle, undisturbed):
    def fails(what):
        check(not world.machine.pr.is_paused and world.due() is None
              and world.changer.change_due is None
              and world.state.asked is None, "%s: %s, %s" % (
                  what, world.due(), world.state.asked))
    world.fresh(idle)
    for line in ("T3", "INDX_PICK_TOOL TOOL=3", "P0"):
        world.shop.fail_parks = 3
        error, sent = world.send(line)
        check("Couldn't park tool 0" in str(error), "%s: %s" % (line, error))
        fails(line)
    # (a step of a macro: the rest of it could not be done later)
    for source in ("file", "host"):
        play = Play(world, idle, source, ("SCRIPT", "T7", "T2", "T7"))
        def script(gcmd):
            world.gcode.run_script_from_command("T3")
        world.gcode.ready_gcode_handlers["SCRIPT"] = script
        fail_at(world, 1, fail_parks=3)
        if source == "file":
            play.go()
            check(world.machine.stats.state == "error", "a macro in a file: %s"
                  % (world.machine.stats.state,))
        else:
            world.must("HOST_PRINT STATE=start", "host")
            for line in play.lines[:4]:
                world.must(line, "host")
            error, sent = world.send("SCRIPT", "host")
            check("Couldn't park" in str(error), "a macro of a host: %s"
                  % (error,))
        fails("a macro, " + source)
        del world.gcode.ready_gcode_handlers["SCRIPT"]
    # Without the question
    ask = world.objects.pop("gcode_macro _TOOL_CHANGE_ASK")
    play = Play(world, idle, "file")
    fail_at(world, 1, fail_parks=3)
    play.go()
    check(world.machine.stats.state == "error", "without the question: %s"
          % (world.machine.stats.state,))
    fails("without the question")
    world.objects["gcode_macro _TOOL_CHANGE_ASK"] = ask

def main():
    logging.disable(logging.CRITICAL)
    with tempfile.TemporaryDirectory() as sd_dir:
        for name in waiting.FILES:
            with open(os.path.join(sd_dir, name), "w") as f:
                f.write("G1 X1\n")
        world = World(sd_dir)
        world.sd_dir = sd_dir
        idle = world.save(), waiting.copied(world.gcode_move.__dict__)
        undisturbed = world.undisturbed = get_undisturbed(world, idle)
        only = sys.argv[1:]
        for name, func in sorted(globals().items()):
            if name.startswith("test_") and (not only or name in only):
                func(world, idle, undisturbed)
                print("ok   %s" % (name,))
    print("PASSED")

if __name__ == '__main__':
    main()
