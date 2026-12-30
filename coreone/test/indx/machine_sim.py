# A simulated INDX machine: a CoreXY frame, docks, the lock and nozzles
#
# The motors and the frame are in gpio_sim.c, which runs inside the
# Klipper micro-controller process and counts its steps.  This reads
# those counts and models what the head does with its nozzles - and
# notes everything a real machine would not survive.
#
# What is modelled is a guess from the sequences of Prusa's firmware
# (the lock moves with the extruder motor while the head is in a dock,
# a nozzle changes sides when the lock opens or closes with the head
# fully in). It checks the logic of the tool changer, not the mechanics.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math, mmap, os, random, threading, time

SIM_MAGIC = 0x494e4458
MAX_LINES = 64
MAX_DOCKS = 8

# The layout of "struct sim_state" (gpio_sim.c), in 32bit integers
OUT_LEVEL = 1
IN_LEVEL = OUT_LEVEL + MAX_LINES
STEPS_A, STEPS_B, STEPS_Z, STEPS_E, POS_A, POS_B, LOST_STEPS = range(
    IN_LEVEL + MAX_LINES, IN_LEVEL + MAX_LINES + 7)
STALL_A, STALL_B, X2_MIN, X2_MAX, Y2_MIN, Y2_MAX, DOCK_COUNT, DOCK_WINDOW2 = (
    range(LOST_STEPS + 1, LOST_STEPS + 9))
DOCK_X2 = DOCK_WINDOW2 + 1
DOCK_Y2 = DOCK_X2 + MAX_DOCKS
CLOCK_LOST_US = DOCK_Y2 + MAX_DOCKS
CLOCK_LOST_COUNT = CLOCK_LOST_US + 1
CLOCK_LAG_US = CLOCK_LOST_COUNT + 1
CLOCK_READ_US = CLOCK_LAG_US + 1
(OFF_A, OFF_B, CYCLE_STEPS, STALL_LOAD, STALL_JITTER, DRIVERS_RESTART,
 BLIND_ONCE, SINGLE_X2, SINGLE_Y2, HOME_SLIDE,
 HOME_SLID) = range(CLOCK_READ_US + 1, CLOCK_READ_US + 12)
CLOCK_TRACE_COUNT = HOME_SLID + 1
CLOCK_TRACE = CLOCK_TRACE_COUNT + 1
CLOCK_TRACE_SIZE = 256
BLOCK_COUNT = CLOCK_TRACE + 3 * CLOCK_TRACE_SIZE
BLOCKS = BLOCK_COUNT + 1
MAX_BLOCKS = 4
STALL_STUCK = BLOCKS + 4 * MAX_BLOCKS
MCU_STARTS = STALL_STUCK + 1
STEPS_UNTIL_US = MCU_STARTS + 1
STEP_COUNT = STEPS_UNTIL_US + 1
STEP_LOG = STEP_COUNT + 1
STEP_LOG_SIZE = 8192
STATE_SIZE = (STEP_LOG + 6 * STEP_LOG_SIZE) * 4
# What was known at a look at the clock (as in gpio_sim.c)
CLOCK_TRACE_KINDS = {1: "after its timer was due", 2: "before its timer",
                     3: "no timer set, no sleep", 4: "no timer set, slept"}
CLOCK_TRACE_DID_SLEEP = 16
# Lost time is made up for by a clock that is fast by one part in this
# many (as in gpio_sim.c)
CLOCK_RECOVER_DIV = 4.

# Lines (as in sim_toolchanger.cfg)
LINE_A_ENABLE, LINE_B_ENABLE = 11, 12
BUTTON_CLICK, BUTTON_UP, BUTTON_DOWN, BUTTON_BACK = 26, 27, 28, 29

# The printer that is simulated: INDX_SIM_MODEL in the environment of
# the process that imports this, "coreone" without it.  The numbers of
# the machine below are that model's (MODELS); what follows from them is
# worked out once, at the import.  Only the Core One's are what the
# configuration of the simulated machine (sim_toolchanger.cfg) has; the
# Core One L has no such configuration yet.
MODEL = os.environ.get("INDX_SIM_MODEL", "coreone")
# (where a part of the Core One L is "moved", it is the Core One's part,
# placed by Prusa's numbers for the L: nothing of it was measured on one)
def _moved(boxes, dx, dy):
    return tuple((x0 + dx, x1 + dx, y0 + dy, y1 + dy)
                 for x0, x1, y0, y1 in boxes)
MODELS = {}
MODELS['coreone'] = dict(
    # Steps per mm, and the steps of an electrical cycle of the X and Y
    # motors: four full steps (as in sim_toolchanger.cfg).  The simulated
    # motors step at a coarser scale than the printer's, the same for both
    # axes.
    xy_steps=25., xy_cycle_steps=32, z_steps=100.,
    # The frame - the head homes at the low end of X and the high end of Y
    frame=(-1., 262., -34.5, 208.),
    # Where the docks are expected (as in indx_toolchanger.py)
    dock_x=(2., 37., 72., 107., 154., 189., 224., 259.), dock_y=-29.,
    # The lever of the chamber's vent, beside the dock of tool 3 (a guess
    # from the moves of Prusa's firmware, as everything here).  With that
    # dock empty the head may be in its room (x0, x1, y0).  It opens the
    # vent when it comes from the right and the lever is in its way, and
    # closes it when it comes from the left, further in; and a little way
    # back does not take the lever along.
    vent=dict(tool=3, room=(106., 125., -12.5), front=-5.,
              opens=(119., 115.5, -6.5), closes=(110., 116.5, -11.)),
    # The sheet of a Core One with INDX (Prusa's X_BED_SIZE, Y_BED_SIZE): a
    # test that sets "bed_edges" to it has nothing to touch beside it
    bed_sheet=((0., 250.), (0., 205.5)),
    # The waste bin of the nozzle cleaner, where a nozzle can meet it: the
    # long wall between the bed and the bin, as high as the nozzle from its
    # front end to where it is cut down for the way in, and the front wall
    # (x0, x1, y0, y1; from the model of the part, placed by Prusa's
    # numbers for a Core One: the middle of the wall 6.03 left of the
    # cleaner's origin 260.35, 63.5, the wall 1.69 thick, the notch in it at
    # the origin's Y, the tray's back edge 95 behind it).
    cleaner_origin=(260.35, 63.5),
    bin_walls=((253.475, 255.165, 57.2, 158.5),
               (253.475, 264., 57.2, 58.9)),
    # The part beside the purge position, between the wall and the lane of
    # the cleaner, as touches found it on the first printer (2026-12-14):
    # from 87 to 93.5 behind the cleaner's origin, its face 1.95 from the
    # middle of the lane - a quarter of a millimetre from a nozzle that is
    # in the lane, and in the way of one that is not.  Only with
    # MachineSim.set_bin_part: the real one is rounded at both ends and
    # lets a nozzle past that is a little off the lane, which this block
    # would not.
    bin_part=(255.165, 260.35 - 1.95, 63.5 + 87., 63.5 + 93.5),
    # The tool offset sensor: a block next to the bed with a coil in it
    # (the coil a little off where Prusa's firmware expects it, 257, 9)
    sensor_position=(257.5, 8.6),
    sensor_block=((251., 263.), (-2., 20.)),
)
# The Core One L with INDX, from Prusa's sources (prusa_machine_xcheck.py
# lists them): the frame of its travel (-1 to 312, -36 to 276, with the
# Core One's 1.5 mm more at the back), its docks (Y -32: "needs to be
# validated" there), its sheet, the cleaner's origin and the sensor.
# Its X and Y motors have 200 steps where the Core One's have 400: at the
# same scale of the simulated motors half as many steps per mm, and an
# electrical cycle twice as long.  Z moves half as far per step (Prusa's
# 800 steps per mm against 400).  The bin, the part beside it and the block
# of the sensor are the Core One's, moved with the cleaner's origin and
# the sensor (Prusa anchors the cleaner's geometry to its origin,
# nozzle_cleaner.hpp).  Where the lever of the L's vent is in the way of
# the head is not known (Prusa's moves past it are other ones): no vent.
_L_ORIGIN = (310.325, 86.559)
_L_SENSOR = (307., 10.)
_core_one = MODELS['coreone']
_bin_dx = _L_ORIGIN[0] - _core_one['cleaner_origin'][0]
_bin_dy = _L_ORIGIN[1] - _core_one['cleaner_origin'][1]
_sensor_dx = _L_SENSOR[0] - 257.
_sensor_dy = _L_SENSOR[1] - 9.
MODELS['coreone_l'] = dict(
    xy_steps=12.5, xy_cycle_steps=32, z_steps=200.,
    frame=(-1., 312., -36., 277.5),
    dock_x=(25., 60., 95., 130., 180., 215., 250., 285.), dock_y=-32.,
    vent=None,
    bed_sheet=((0., 301.), (0., 275.)),
    cleaner_origin=_L_ORIGIN,
    bin_walls=_moved(_core_one['bin_walls'], _bin_dx, _bin_dy),
    bin_part=_moved((_core_one['bin_part'],), _bin_dx, _bin_dy)[0],
    sensor_position=(_core_one['sensor_position'][0] + _sensor_dx,
                     _core_one['sensor_position'][1] + _sensor_dy),
    sensor_block=tuple((a + d, b + d) for (a, b), d in zip(
        _core_one['sensor_block'], (_sensor_dx, _sensor_dy))),
)
if MODEL not in MODELS:
    raise ValueError("INDX_SIM_MODEL: no model %r (there are: %s)"
                     % (MODEL, ", ".join(sorted(MODELS))))
_m = MODELS[MODEL]

XY_STEPS = _m['xy_steps']
XY_CYCLE_STEPS = _m['xy_cycle_steps']
# How far a motor is behind when its stall line rises (steps).  The
# frame is that much smaller than the config has it: an owner sets
# position_endstop to where the printer homes, not to where the stop is.
STALL_STEPS = 2
Z_STEPS = _m['z_steps']
E_STEPS = 100.

X_MIN, X_MAX, Y_MIN, Y_MAX = _m['frame']

NOMINAL_DOCK_X = _m['dock_x']
NOMINAL_DOCK_Y = _m['dock_y']

# The head comes to a stop this far behind the place it parks at
DOCK_STOP_DEPTH = 1.
# A head this far in front of a dock is clear of everything
DOCK_CLEAR = 20.
# The lock follows the extruder motor up to here. It is also where a
# nozzle in the head meets one that is in the dock.
LOCK_ZONE = 11.
# How far motors may push against that before something breaks
MAX_NOZZLE_CRUSH = 1.
# The side play of a head in a dock, and what a nozzle needs
LANE_TOLERANCE = 1.2
SEAT_TOLERANCE = 0.3
# The lever of the chamber's vent (None: the model has none here)
VENT = _m['vent']
if VENT is not None:
    VENT_TOOL = VENT['tool']
    VENT_ROOM = VENT['room']
    VENT_FRONT = VENT['front']          # nothing of it is in front of this
    VENT_OPENS = VENT['opens']
    VENT_CLOSES = VENT['closes']
else:
    VENT_TOOL = VENT_ROOM = VENT_FRONT = VENT_OPENS = VENT_CLOSES = None
# The bed: where the Z motor is when a nozzle touches it at X=0, Y=0,
# and how much it is out of level (mm per mm)
BED_Z = -6.
BED_SLOPE = (0.0006, -0.0004)
BED_SHEET = _m['bed_sheet']
# How far a nozzle may be moved over the bed while it is pushed into it
MAX_NOZZLE_DRAG = 1.
# The load cell: counts per mm that a nozzle is pushed into something
NOZZLE_STIFFNESS = 300000.
MAX_NOZZLE_PUSH = 0.6
# For the report of a nozzle that was pushed too far: the load cell
# samples of the approach, from this far above what is below (mm)
APPROACH_HEIGHT = 1.
# The waste bin (see MODELS).  The nozzle is as wide there as Prusa takes
# it to be, and the wall gives as it did on the first printer (1.3 kg for
# a millimetre; the load cell of head_sim.py counts 100 to a gram).
BIN_WALLS = _m['bin_walls']
BIN_NOZZLE_RADIUS = 1.6
BIN_PART = _m['bin_part']
BIN_WALL_STIFFNESS = 130000.
MAX_WALL_PUSH = 0.5
# With "bin stops" (see MachineSim.set_bin_stops) the walls stop a head
# with a nozzle as the frame does, once the nozzle is this far in
BIN_STOP_PUSH = 0.1
# The tool offset sensor
SENSOR_POSITION = _m['sensor_position']
SENSOR_BLOCK = _m['sensor_block']
SENSOR_TOP = 0.35           # above the bed
COIL_BASE = 0x400000
COIL_AMPLITUDE = 250000.
COIL_WIDTH = 1.1
COIL_HEIGHT = 1.5
COIL_NOISE = 40.
# The nozzle cleaner: a bin next to the bed with a wall towards it. A
# nozzle gets in around the far end of the wall, where the brush is.
CLEANER_ORIGIN = _m['cleaner_origin']
BIN_WALL_X = CLEANER_ORIGIN[0] - 6.03
BIN_WALL_Y = (CLEANER_ORIGIN[1] - 8., CLEANER_ORIGIN[1] + 95.)
BIN_PURGE_Y = (CLEANER_ORIGIN[1] + 70., CLEANER_ORIGIN[1] + 96.)
BRUSH_X = (CLEANER_ORIGIN[0] - 9.5, CLEANER_ORIGIN[0] + 1.)
BRUSH_Y = CLEANER_ORIGIN[1] + 108.
# Filament in a nozzle, for a test that puts some in (set_filament).
# Of what is pushed out of a nozzle, this share stays hanging on it, up
# to BLOB_MAX (mm of filament).  A nozzle that is hot enough for its
# filament to flow oozes (mm of filament per second) unless the
# filament is pulled back by OOZE_STOP.  One pass over the brush takes
# WIPE_SHARE of a blob that is soft off, and nothing of one that has
# set.  A blob that has set makes the nozzle that much longer (mm per
# mm of filament in it): that is what the bed is probed with then.
FILAMENT_EPSILON = 1e-6
BLOB_SHARE = 0.02
BLOB_MAX = 1.5
OOZE_RATE = 0.02
OOZE_STOP = 0.6
WIPE_SHARE = 0.5
BLOB_HEIGHT = 0.5
# How far filament may be pushed against a nozzle that is too cold for
# it, and how far over the bed - or over what was printed there before,
# by the millimeter of the bed - a nozzle that extrudes is still
# printing.  Anything further up is extruded into the air.
COLD_PUSH = 0.5
PRINT_GAP = 0.6
# Up to this far over the bare bed it is the first layer of a print (a
# later layer gets to bare bed too, at the edge of what is below it)
FIRST_LAYER_MAX = 0.35
# The pressure in a nozzle (for a test that turns it on:
# set_nozzle_pressure) follows the feedrate of the extruder as a first
# order low pass, and the load cell sees it - which is what a pressure
# advance calibration measures.  So many updates of it are remembered
# (about a millisecond each), for a load cell sample that is made a
# little after its time.
PRESSURE_HISTORY = 1000
# Travel of the lock: open at zero
LOCK_RANGE = 12.
LOCK_SLACK = 0.5
# Extrusion that a fresh lock needs before it holds against a retraction
TIGHT_DISTANCE = 1.2

# The filament in one nozzle
class SimFilament:
    def __init__(self, melt_temp, soft_temp):
        # It flows above the one, and a blob of it is soft above the other
        self.melt_temp = melt_temp
        self.soft_temp = soft_temp
        # How far it is pulled back from the tip of the nozzle, and what
        # hangs on that tip (mm of filament)
        self.retracted = 0.
        self.blob = 0.
        self.cold_push = 0.
        self.cold_reported = self.spill_reported = False

class MachineSim:
    def __init__(self, state_path, head_sim, dock_errors, start=(120., 100.)):
        self.head_sim = head_sim
        with open(state_path, "wb") as f:
            f.write(bytes(STATE_SIZE))
        self.file = open(state_path, "r+b")
        self.map = mmap.mmap(self.file.fileno(), STATE_SIZE)
        self.mem = memoryview(self.map).cast('i')
        self.docks = [(x + ex, NOMINAL_DOCK_Y + ey) for x, (ex, ey)
                      in zip(NOMINAL_DOCK_X, dock_errors)]
        mem = self.mem
        inset = STALL_STEPS / XY_STEPS
        for index, mm in ((X2_MIN, X_MIN + inset), (X2_MAX, X_MAX - inset),
                          (Y2_MIN, Y_MIN + inset), (Y2_MAX, Y_MAX - inset)):
            mem[index] = self._to_steps2(mm)
        mem[CYCLE_STEPS] = XY_CYCLE_STEPS
        mem[STALL_LOAD] = STALL_STEPS
        mem[DOCK_COUNT] = len(self.docks)
        mem[DOCK_WINDOW2] = self._to_steps2(LANE_TOLERANCE)
        for i, (x, y) in enumerate(self.docks):
            mem[DOCK_X2 + i] = self._to_steps2(x)
            mem[DOCK_Y2 + i] = self._to_steps2(y - DOCK_STOP_DEPTH)
        self.blocked_lost = None
        self.cleaner_sides = None
        self.bin_shift = (0., 0.)
        self.fixed_phase = False
        self.coil_seen = None
        # What the nozzle cleaner saw: filament that went into the bin
        # (mm), and passes of a nozzle over the brush
        self.purged = 0.
        self.brush_strokes = 0
        self._set_position(*start)
        self._set_in_step()
        mem[0] = SIM_MAGIC
        self.lock = threading.RLock()
        # Each dock holds the nozzle of its number, the head is empty
        # and (as after power on) closed
        self.dock_nozzles = list(range(len(self.docks)))
        self.head_nozzle = None
        self.lock_pos = LOCK_RANGE
        self.tight_need = 0.
        self.stuck = False
        self.pushed = False
        # Filament by nozzle (see set_filament), what went into the
        # waste bin and what went somewhere else (mm of filament)
        self.filaments = {}
        self.filament_time = None
        # The pressure in the nozzle of the head (see PRESSURE_HISTORY):
        # its time constant (None: there is none), what the load cell
        # sees of it (counts per mm/s of filament), the pressure itself
        # (as the feedrate that it would settle at), and what it was
        self.pressure_tau = None
        self.pressure_counts = 0.
        self.pressure = 0.
        self.pressure_time = None
        self.pressure_history = []
        self.bin_fill = self.spilled = 0.
        # What was printed: how high it is by now over each millimeter
        # of the bed, and by nozzle how much filament went into it, the
        # box that it is in (x0, y0, x1, y1) and the lowest and highest
        # that the nozzle was over the bare bed while it printed there
        self.print_top = {}
        self.printed = {}
        self.printed_box = {}
        self.first_layer = {}
        # The bed (for a test to set): a function of x and y that is
        # added to its height, and where it ends (see BED_SHEET)
        self.bed_shape = None
        self.bed_edges = None
        self.drag_from = None
        self.dragged = self.empty_hit = False
        # The load cell samples since the nozzle came within
        # APPROACH_HEIGHT of what is below (None: it is not): when the
        # last one was made and how far the micro-controller's clock was
        # behind then, the longest time between two of them by the real
        # clock and by that one, and how late one was made
        self.approach = None
        # The deepest that a nozzle was in a wall of the waste bin (mm;
        # a test sets it back)
        self.max_wall_push = 0.
        self.wall_pushed = False
        self.bin_stops = False
        self.blocks = None
        self.bin_part = False
        self.seat_handled = False
        self.last_depth = None
        # The vent: None (there is no lever), "open" or "closed", and how
        # far to either side the head was since it moved the lever
        self.vent = None
        self.vent_range = None
        self.last_e = 0
        # The furthest that the extruder was (mm; a test sets it back)
        self.e_peak = 0.
        # Where each nozzle is relative to the head (x, y, z)
        self.nozzle_offsets = [(0., 0., 0.)] * len(self.docks)
        self.rnd = random.Random(2)
        # Test controls
        self.fail_pickups = self.fail_parks = 0
        # Test observations
        self.events = []
        self.violations = []
        # Where the head went: a test that sets this to a list gets a
        # point (x, y) for each place that the head came to
        self.path = None
        self.running = False
        self.thread = None
    def _to_steps2(self, mm):
        return int(round(mm * XY_STEPS * 2.))
    def _set_position(self, x, y):
        mem = self.mem
        mem[POS_A] = int(round((x + y) * XY_STEPS))
        mem[POS_B] = int(round((x - y) * XY_STEPS))
    # Have the motors be in step where the head is
    def _set_in_step(self):
        mem = self.mem
        mem[OFF_A] = mem[POS_A] - mem[STEPS_A]
        mem[OFF_B] = mem[POS_B] - mem[STEPS_B]
    # Where the motors A, B, Z and E are (steps), or were at a time that is
    # given (time.monotonic()).  Only the live simulator has the steps
    # that this takes (gpio_sim.c: log_step); it goes by when each step
    # was due, not by when a micro-controller that was kept waiting made
    # it.
    def motor_steps(self, when=None):
        mem = self.mem
        # (first the place, then the steps: one that is made meanwhile
        # is in the log by then)
        steps = mem[POS_A], mem[POS_B], mem[STEPS_Z], mem[STEPS_E]
        if when is None:
            return steps
        # The first step that was due later, and where they were before
        last = mem[STEP_COUNT] & 0xffffffff
        low, high = max(0, last - STEP_LOG_SIZE + 1), last
        while low < high:
            mid = (low + high) // 2
            at = STEP_LOG + 6 * (mid % STEP_LOG_SIZE)
            if mem[at] + mem[at + 1] * 1e-6 > when:
                high = mid
            else:
                low = mid + 1
        if low < last:
            at = STEP_LOG + 6 * (low % STEP_LOG_SIZE)
            steps = tuple(mem[at + 2:at + 6])
        return steps
    def position(self, when=None):
        a, b = self.motor_steps(when)[:2]
        return (a + b) / (2. * XY_STEPS), (a - b) / (2. * XY_STEPS)
    def z_position(self, when=None):
        return self.motor_steps(when)[2] / Z_STEPS
    # The nozzle in the head: (x, y, height above what is below it), or
    # None if there is none. The height is negative for a nozzle that
    # is pushed into the bed (the frame gives way).  (when: motor_steps)
    def nozzle_position(self, when=None):
        nozzle = self.head_nozzle
        if nozzle is None:
            return None
        ox, oy, oz = self.nozzle_offsets[nozzle]
        x, y = self.position(when)
        x += ox
        y += oy
        floor = self.bed_floor(x, y)
        if floor is None:
            # (nothing down there)
            return x, y, 1000.
        return (x, y, self.z_position(when) + oz - floor
                - self.blob_height())
    # Filament: a nozzle gets some, of a kind that flows above one
    # temperature and is soft above another
    def set_filament(self, nozzle, melt_temp=170., soft_temp=120.):
        with self.lock:
            self.filaments[nozzle] = SimFilament(melt_temp, soft_temp)
    def get_filament(self, nozzle=None):
        if nozzle is None:
            nozzle = self.head_nozzle
        return self.filaments.get(nozzle)
    # How much longer the nozzle in the head is for what has set on it
    def blob_height(self):
        filament = self.filaments.get(self.head_nozzle)
        if filament is None or self.head_sim.temp >= filament.soft_temp:
            return 0.
        return filament.blob * BLOB_HEIGHT
    def _note_printed(self, nozzle, x, y, height, top, out):
        self.printed[nozzle] = self.printed.get(nozzle, 0.) + out
        box = self.printed_box.get(nozzle)
        if box is None:
            self.printed_box[nozzle] = [x, y, x, y]
        else:
            box[0], box[1] = min(box[0], x), min(box[1], y)
            box[2], box[3] = max(box[2], x), max(box[3], y)
        if not top and height <= FIRST_LAYER_MAX:
            span = self.first_layer.get(nozzle)
            if span is None:
                self.first_layer[nozzle] = [height, height]
            else:
                span[0], span[1] = min(span[0], height), max(span[1], height)
    # A nozzle whose pressure follows the extruder with a delay of tau
    # seconds (None: no pressure), which the load cell sees with
    # counts_per_feedrate counts for every mm/s of filament
    def set_nozzle_pressure(self, tau, counts_per_feedrate=0.):
        with self.lock:
            self.pressure_tau = tau
            self.pressure_counts = counts_per_feedrate
            self.pressure = 0.
            self.pressure_time = None
            self.pressure_history = []
    def _update_pressure(self, delta_e, pushing, now=None):
        if now is None:
            now = time.monotonic()
        last, self.pressure_time = self.pressure_time, now
        tau = self.pressure_tau
        if tau is None or last is None or now <= last:
            return
        dt = now - last
        # Only hot filament that the motor has hold of builds pressure
        feedrate = 0.
        filament = self.filaments.get(self.head_nozzle)
        if (pushing and filament is not None and not filament.retracted
            and self.head_sim.temp >= filament.melt_temp):
            feedrate = delta_e / dt
        self.pressure += (feedrate - self.pressure) * dt / (tau + dt)
        history = self.pressure_history
        history.append((now, self.pressure))
        if len(history) > 2 * PRESSURE_HISTORY:
            self.pressure_history = history[-PRESSURE_HISTORY:]
    # What the load cell saw of that pressure at a time (for
    # head_sim.force_at_func, which is another thread: the history is
    # only ever appended to, or replaced)
    def pressure_force(self, when):
        history = self.pressure_history
        if self.pressure_tau is None or not history:
            return 0.
        i = len(history) - 1
        while i > 0 and history[i][0] > when:
            i -= 1
        before = history[i]
        if i + 1 >= len(history) or before[0] > when:
            return self.pressure_counts * before[1]
        after = history[i + 1]
        span = after[0] - before[0]
        part = (when - before[0]) / span if span > 0. else 0.
        return self.pressure_counts * (
            before[1] + (after[1] - before[1]) * part)
    # The extruder motor moved filament (not the lock), and time passed
    def _update_filament(self, delta_e):
        now = time.monotonic()
        last, self.filament_time = self.filament_time, now
        filament = self.filaments.get(self.head_nozzle)
        if filament is None:
            return
        temp = self.head_sim.temp
        if delta_e < 0.:
            filament.retracted -= delta_e
        elif delta_e > 0.:
            back = min(filament.retracted, delta_e)
            filament.retracted -= back
            out = delta_e - back
            # (the motor makes whole steps, the sums of their lengths
            # are not as exact)
            if filament.retracted < FILAMENT_EPSILON:
                filament.retracted = 0.
            if out < FILAMENT_EPSILON:
                out = 0.
            if out > 0. and temp < filament.melt_temp:
                filament.cold_push += out
                if (filament.cold_push > COLD_PUSH
                    and not filament.cold_reported):
                    filament.cold_reported = True
                    self._violation(
                        "filament was pushed into a nozzle of %.0fC, and"
                        " flows at %.0fC" % (temp, filament.melt_temp))
            elif out > 0.:
                filament.cold_push = 0.
                filament.cold_reported = False
                x, y, height = self.nozzle_position()
                cell = (int(math.floor(x)), int(math.floor(y)))
                top = self.print_top.get(cell, 0.)
                bin_x, bin_y = x - self.bin_shift[0], y - self.bin_shift[1]
                if (bin_x > BIN_WALL_X
                    and BIN_PURGE_Y[0] <= bin_y <= BIN_PURGE_Y[1]):
                    self.bin_fill += out
                elif height - top > PRINT_GAP:
                    self.spilled += out
                    if not filament.spill_reported:
                        filament.spill_reported = True
                        self._violation(
                            "filament was extruded at %.1f, %.1f, %.1fmm"
                            " above what is below: not into the waste bin"
                            % (x, y, min(height - top, 999.)))
                else:
                    self._note_printed(self.head_nozzle, x, y, height, top,
                                       out)
                    self.print_top[cell] = max(top, height)
                    # (what hangs on a nozzle that prints goes into the
                    # print with what it lays down)
                    filament.blob = max(0., filament.blob - out)
                    return
                # What comes out into the air does not all fall off
                filament.blob = min(BLOB_MAX,
                                    filament.blob + out * BLOB_SHARE)
        # (what oozes while the motor pushes is part of what it pushes)
        if (last is not None and not delta_e
            and temp >= filament.melt_temp
            and filament.retracted < OOZE_STOP):
            filament.blob = min(BLOB_MAX,
                                filament.blob + OOZE_RATE * (now - last))
    # Where the Z motor is when a nozzle touches what is below a place:
    # the bed, or the block of the tool offset sensor.  None where
    # there is nothing.
    def bed_floor(self, x, y):
        (x0, x1), (y0, y1) = SENSOR_BLOCK
        if x0 <= x <= x1 and y0 <= y <= y1:
            return BED_Z + SENSOR_TOP
        edges = self.bed_edges
        if edges is not None and not (edges[0][0] <= x <= edges[0][1]
                                      and edges[1][0] <= y <= edges[1][1]):
            return None
        floor = BED_Z + BED_SLOPE[0] * x + BED_SLOPE[1] * y
        if self.bed_shape is not None:
            floor += self.bed_shape(x, y)
        return floor
    # A load cell sample is made (head_sim.sample_time: when it was due)
    def _note_sample(self, nozzle):
        if nozzle is None or nozzle[2] >= APPROACH_HEIGHT:
            self.approach = None
            return
        now, lag = time.monotonic(), self.clock_lag()
        due = getattr(self.head_sim, 'sample_time', None)
        late = 0. if due is None else max(0., now - due)
        last = self.approach
        if last is None:
            self.approach = [now, lag, 0., 0., late]
            return
        gap = now - last[0]
        last[2] = max(last[2], gap)
        last[3] = max(last[3], gap - (lag - last[1]))
        last[4] = max(last[4], late)
        last[0], last[1] = now, lag
    def _approach_report(self):
        res = []
        if self.approach is not None:
            gap, mcu_gap, late = self.approach[2:]
            res.append("load cell samples up to %.1fms apart within %.0fmm,"
                       " %.1fms by the micro-controller's clock, made up to"
                       " %.1fms late" % (gap * 1e3, APPROACH_HEIGHT,
                                         mcu_gap * 1e3, late * 1e3))
        filament = self.filaments.get(self.head_nozzle)
        if filament is not None:
            res.append("nozzle %.0fC, a blob of %.2fmm, %s" % (
                self.head_sim.temp, filament.blob,
                "soft" if self.head_sim.temp >= filament.soft_temp
                else "set"))
        return "".join(["; " + r for r in res])
    # A nozzle that is pressed onto the bed while what hangs on it is
    # soft squeezes that away: it does not set below the tip (it did, in
    # a nozzle that cooled on the bed after a probe, #275)
    def _squash_blob(self):
        filament = self.filaments.get(self.head_nozzle)
        if (filament is None or not filament.blob
            or self.head_sim.temp < filament.soft_temp):
            return
        nozzle = self.nozzle_position()
        if nozzle is not None and nozzle[2] < 0.:
            filament.blob = 0.
    # What the load cell of the head sees (for head_sim.force_func), or
    # saw at a time (motor_steps)
    def nozzle_force(self, when=None):
        nozzle = self.nozzle_position(when)
        self._note_sample(nozzle)
        if nozzle is None:
            # An empty head feels nothing - and a bed that comes up to
            # where a nozzle would be does not stop for it
            x, y = self.position(when)
            floor = self.bed_floor(x, y)
            if (floor is not None and self.z_position(when) < floor
                and not self.empty_hit):
                self.empty_hit = True
                self._violation("the bed was moved up into a head without"
                                " a nozzle")
        side = self.wall_force(nozzle)
        if nozzle is None or nozzle[2] >= 0.:
            self.pushed = False
            self.drag_from = None
            self.dragged = False
            return side
        # A nozzle that is on the bed stays where it is
        if self.drag_from is None:
            self.drag_from = nozzle[:2]
        elif (not self.dragged and max(
                [abs(n - d) for n, d in zip(nozzle, self.drag_from)])
              > MAX_NOZZLE_DRAG):
            self.dragged = True
            self._violation("the nozzle was moved over the bed while it"
                            " was pushed %.2fmm into it" % (-nozzle[2],))
        if nozzle[2] < -MAX_NOZZLE_PUSH and not self.pushed:
            self.pushed = True
            self._violation("the nozzle was pushed %.2fmm into the bed at"
                            " %.1f, %.1f%s" % (-nozzle[2], nozzle[0],
                                               nozzle[1],
                                               self._approach_report()))
        return -nozzle[2] * NOZZLE_STIFFNESS + side
    # How far the nozzle is pushed into a wall of the waste bin (mm; 0
    # if it meets none), and what the load cell sees of that.  Only a
    # head with a nozzle reaches down to the walls.
    def wall_push(self, nozzle=False):
        if nozzle is False:
            nozzle = self.nozzle_position()
        if nozzle is None:
            return 0.
        x, y = nozzle[:2]
        push = 0.
        for x0, x1, y0, y1 in self.bin_walls():
            dx = max(x0 - x, 0., x - x1)
            dy = max(y0 - y, 0., y - y1)
            push = max(push, BIN_NOZZLE_RADIUS - math.hypot(dx, dy))
        return push
    # The walls of the bin where this machine has them: a cleaner is
    # not mounted to the tenth of a millimetre (set_bin_shift, which
    # moves the whole of it: the brush and where a purge lands too)
    def bin_walls(self):
        dx, dy = self.bin_shift
        walls = BIN_WALLS + ((BIN_PART,) if self.bin_part else ())
        return [(x0 + dx, x1 + dx, y0 + dy, y1 + dy)
                for x0, x1, y0, y1 in walls]
    def set_bin_part(self, enable):
        with self.lock:
            self.bin_part = enable
            self._update_blocks()
    def set_bin_shift(self, dx, dy):
        with self.lock:
            self.bin_shift = (dx, dy)
            self.cleaner_sides = None
            self._update_blocks()
    def wall_force(self, nozzle):
        push = self.wall_push(nozzle)
        self.max_wall_push = max(self.max_wall_push, push)
        if push <= 0.:
            self.wall_pushed = False
            return 0.
        if push > MAX_WALL_PUSH and not self.wall_pushed:
            self.wall_pushed = True
            self._violation("the nozzle was pushed %.2fmm into a wall of the"
                            " waste bin at %.1f, %.1f"
                            % (push, nozzle[0], nozzle[1]))
        return push * BIN_WALL_STIFFNESS
    # What the coil of the tool offset sensor sees (for sensor_sim).
    # late: how long ago the sample was due (seconds).  A sensor that is
    # kept waiting takes its samples late, all at once: each of them is
    # of where the nozzle was when it was due, which is taken to be on
    # an even way from where the sensor saw it the time before.
    def coil_signal(self, now, late=0.):
        value = COIL_BASE + self.rnd.gauss(0., COIL_NOISE)
        seen = self.coil_seen
        if seen is None or seen[1][0] != now:
            before = seen[1] if seen is not None else None
            seen = self.coil_seen = (before, (now, self.nozzle_position()))
        before, (when, nozzle) = seen
        if (late > 0. and nozzle is not None and before is not None
            and before[1] is not None and when > before[0]):
            back = min(1., late / (when - before[0]))
            nozzle = [n + (b - n) * back for n, b in zip(nozzle, before[1])]
        return value + self._coil_pull(nozzle)
    # ... of a nozzle at a place (None: there is none)
    def _coil_pull(self, nozzle):
        if nozzle is None:
            return 0.
        x, y, height = nozzle
        d2 = ((x - SENSOR_POSITION[0])**2 + (y - SENSOR_POSITION[1])**2)
        return (COIL_AMPLITUDE * math.exp(-.5 * d2 / COIL_WIDTH**2)
                * math.exp(-max(0., height) / COIL_HEIGHT))
    def e_position(self):
        return self.mem[STEPS_E] / E_STEPS
    def lost_steps(self):
        return self.mem[LOST_STEPS]
    # Time the micro-controller's clock did not count (seconds, events)
    def clock_lost(self):
        return self.mem[CLOCK_LOST_US] * 1e-6, self.mem[CLOCK_LOST_COUNT]
    # The last looks at that clock with a motor on, oldest first: by how
    # much it had gone on since the look before and how much time was
    # not counted (seconds), what was known then, and whether the
    # micro-controller had slept.  (Not of use while the motors turn:
    # the looks go on.)
    def clock_trace(self):
        total = self.mem[CLOCK_TRACE_COUNT] & 0xffffffff
        res = []
        for i in range(max(0, total - CLOCK_TRACE_SIZE), total):
            at = CLOCK_TRACE + 3 * (i % CLOCK_TRACE_SIZE)
            step_us, lost_us, kind = self.mem[at:at + 3]
            res.append((step_us * 1e-6, lost_us * 1e-6,
                        CLOCK_TRACE_KINDS.get(kind & 15, "?"),
                        bool(kind & CLOCK_TRACE_DID_SLEEP)))
        return res
    # ... and how far it is behind the real time now (seconds): what is
    # to keep time with the motion has to go by a clock that is as late
    def clock_lag(self):
        lag_us, read_us = self.mem[CLOCK_LAG_US], self.mem[CLOCK_READ_US]
        since_us = (int(time.monotonic() * 1e6) - read_us) & 0xffffffff
        if since_us >= 0x80000000:
            since_us = 0
        return max(0., lag_us - since_us / CLOCK_RECOVER_DIV) * 1e-6
    def motors_enabled(self):
        return bool(self.mem[OUT_LEVEL + LINE_A_ENABLE]
                    or self.mem[OUT_LEVEL + LINE_B_ENABLE])
    # What a user does: press a button of the screen
    def press_button(self, line, duration=0.1):
        self.mem[IN_LEVEL + line] = 1
        time.sleep(duration)
        self.mem[IN_LEVEL + line] = 0
        time.sleep(duration)
    # ... or move the head by hand (motors off).  Motors that are switched
    # on pull the head to the nearest place that fits the phase of their
    # drivers: up to half an electrical cycle of each (gpio_sim.c), which
    # is four times as much here as on the printer.  Only tests of the
    # phases ask for that ("fixed_phase").  Without it the motors are
    # taken to be in step wherever the head is put.
    def push_head(self, x, y):
        if self.motors_enabled():
            raise ValueError("the motors hold the head")
        with self.lock:
            self._set_position(x, y)
            if not self.fixed_phase:
                self._set_in_step()
            # (it is put there: no wall is in between)
            self.cleaner_sides = None
    # The place nearest to a given one where the motors are in step, on
    # the phases that their drivers have
    def nearest_in_step(self, x, y):
        mem = self.mem
        res = []
        for want, steps, off in (((x + y) * XY_STEPS, STEPS_A, OFF_A),
                                 ((x - y) * XY_STEPS, STEPS_B, OFF_B)):
            have = mem[steps] + mem[off]
            res.append(have + XY_CYCLE_STEPS * int(round(
                (want - have) / float(XY_CYCLE_STEPS))))
        return ((res[0] + res[1]) / (2. * XY_STEPS),
                (res[0] - res[1]) / (2. * XY_STEPS))
    # ... or what a crash does: motors that are in step again some
    # electrical cycles from where they were
    def skip_cycles(self, cycles_a, cycles_b):
        mem = self.mem
        with self.lock:
            for pos, off, cycles in ((POS_A, OFF_A, cycles_a),
                                     (POS_B, OFF_B, cycles_b)):
                mem[pos] += cycles * XY_CYCLE_STEPS
                mem[off] += cycles * XY_CYCLE_STEPS
    # Tests of homing: stalls that are noted late (by up to that many
    # steps), drivers that start anew with the micro-controller, and
    # stall lines that stay low the next time klippy measures
    def set_stall_jitter(self, steps):
        self.mem[STALL_JITTER] = steps
    def set_drivers_restart(self, enable):
        self.mem[DRIVERS_RESTART] = int(enable)
    def blind_next_measurement(self):
        self.mem[BLIND_ONCE] = 1
    # One motor does not find the stops where two do: while klippy
    # measures, the low stop of X and the high stop of Y are further out
    # by this much (mm; nearer, if negative)
    def set_single_motor_stops(self, x, y):
        self.mem[SINGLE_X2] = self._to_steps2(x)
        self.mem[SINGLE_Y2] = self._to_steps2(y)
    # The home of one axis moves the other: when X homes the head goes
    # along the stop of X towards the one of Y, by up to this many
    # electrical cycles of both motors (at random).  And how many cycles
    # it went in all.
    def set_home_slide(self, cycles):
        self.mem[HOME_SLIDE] = cycles
    def get_home_slid(self):
        return self.mem[HOME_SLID]
    # Where a head is that was put into a dock by hand
    def dock_seat(self, dock):
        x, y = self.docks[dock]
        return x, y - DOCK_STOP_DEPTH + 0.4
    def push_head_into_dock(self, dock):
        self.push_head(*self.dock_seat(dock))
    # Put a dock somewhere else
    def move_dock(self, dock, x, y):
        with self.lock:
            self.docks[dock] = (x, y)
            self.mem[DOCK_X2 + dock] = self._to_steps2(x)
            self._update_head()
    # ... or take the nozzle out of the head
    def remove_nozzle(self):
        with self.lock:
            self.head_nozzle = None
            self._update_head()
    # ... or take the nozzle out of a dock, or put one in
    def set_dock_nozzle(self, dock, nozzle):
        with self.lock:
            self.dock_nozzles[dock] = nozzle
            self._update_head()
    # ... or close the lock of an empty head
    def close_lock(self):
        with self.lock:
            self.lock_pos = LOCK_RANGE
    def insert_nozzle(self, nozzle):
        with self.lock:
            self.head_nozzle = nozzle
            self.lock_pos = LOCK_RANGE
            self.tight_need = 0.
            self._update_head()
    def take_violations(self):
        with self.lock:
            res = self.violations
            self.violations = []
            return res
    def _violation(self, msg):
        x, y = self.position()
        self.violations.append("%s (head at %.2f, %.2f)" % (msg, x, y))
    # Stall lines that are high whatever the motors do: the outputs of
    # drivers that are not set up
    def set_stall_stuck(self, enable):
        self.mem[STALL_STUCK] = int(enable)
    # The walls of the waste bin as stops of the head: without this a
    # nozzle goes through them (and the load cell and the list of
    # violations say so), with it the motors are held up as by the
    # frame.  For homes that start where the bin is in the way.
    def set_bin_stops(self, enable):
        with self.lock:
            self.bin_stops = enable
            self._update_head()
    def _update_blocks(self):
        mem = self.mem
        blocks = []
        if self.bin_stops and self.head_nozzle is not None:
            ox, oy, oz = self.nozzle_offsets[self.head_nozzle]
            grow = BIN_NOZZLE_RADIUS - BIN_STOP_PUSH
            for x0, x1, y0, y1 in self.bin_walls():
                blocks.append((x0 - grow - ox, x1 + grow - ox,
                               y0 - grow - oy, y1 + grow - oy))
        # Only what is new is written: this is called a thousand times a
        # second, and while the list is written there is no wall.  A head
        # that stood at one then would get into it, and from in there it is
        # let through.
        if blocks == self.blocks:
            return
        self.blocks = blocks
        mem[BLOCK_COUNT] = 0
        for i, block in enumerate(blocks[:MAX_BLOCKS]):
            for j, mm in enumerate(block):
                mem[BLOCKS + 4 * i + j] = self._to_steps2(mm)
        mem[BLOCK_COUNT] = len(blocks[:MAX_BLOCKS])
    def _update_head(self):
        self.head_sim.nozzle = self.head_nozzle is not None
        self._update_blocks()
        # A nozzle in the head does not get past one in a dock
        for i, (x, y) in enumerate(self.docks):
            stop = y - DOCK_STOP_DEPTH
            if (self.head_nozzle is not None
                and self.dock_nozzles[i] is not None):
                stop = y + LOCK_ZONE
            self.mem[DOCK_Y2 + i] = self._to_steps2(stop)
    def _update_cleaner(self, delta_e):
        nozzle = self.nozzle_position()
        if nozzle is None:
            self.cleaner_sides = None
            return
        # (where the nozzle is from where the cleaner is meant to be)
        x, y = nozzle[0] - self.bin_shift[0], nozzle[1] - self.bin_shift[1]
        # Which side of the wall and of the brush the nozzle is on (a
        # nozzle that is right on one of them has not changed sides)
        last = self.cleaner_sides
        if last is None:
            last = (x > BIN_WALL_X, y > BRUSH_Y)
        sides = (last[0] if x == BIN_WALL_X else x > BIN_WALL_X,
                 last[1] if y == BRUSH_Y else y > BRUSH_Y)
        self.cleaner_sides = sides
        if sides[0] != last[0] and BIN_WALL_Y[0] <= y <= BIN_WALL_Y[1]:
            self._violation("the nozzle went through the wall of the waste"
                            " bin")
        if sides[1] != last[1] and BRUSH_X[0] <= x <= BRUSH_X[1]:
            self.brush_strokes += 1
            # The brush takes off what is soft
            filament = self.filaments.get(self.head_nozzle)
            if (filament is not None
                and self.head_sim.temp >= filament.soft_temp):
                filament.blob *= 1. - WIPE_SHARE
        if x > BIN_WALL_X and BIN_PURGE_Y[0] <= y <= BIN_PURGE_Y[1]:
            self.purged += delta_e
    def set_vent(self, vent):
        if vent is not None and VENT is None:
            raise ValueError("the %s has no vent here" % (MODEL,))
        with self.lock:
            self.vent = vent
    # Whether the head is where the lever is, beside the dock.  Moves the
    # lever.
    def _update_vent(self, x, y):
        if VENT is None:
            return False
        x0, x1, y0 = VENT_ROOM
        if self.vent is None or not x0 <= x <= x1 or y >= VENT_FRONT:
            self.vent_range = None
            return False
        low, high = self.vent_range or (x, x)
        self.vent_range = low, high = min(low, x), max(high, x)
        turned = None
        if high >= VENT_OPENS[0] and x <= VENT_OPENS[1] and y <= VENT_OPENS[2]:
            turned = "open"
        elif (low <= VENT_CLOSES[0] and x >= VENT_CLOSES[1]
              and y <= VENT_CLOSES[2]):
            turned = "closed"
        if turned is not None:
            if self.head_nozzle != VENT_TOOL:
                self._violation("the lever of the vent met a head that does"
                                " not hold tool %d" % (VENT_TOOL,))
            self.vent = turned
            self.events.append("vent " + turned)
            self.vent_range = x, x
        return y >= y0 and self.dock_nozzles[VENT_TOOL] is None
    def _update(self):
        x, y = self.position()
        if self.path is not None and (not self.path
                                      or self.path[-1] != (x, y)):
            self.path.append((x, y))
        e = self.mem[STEPS_E]
        delta_e = (e - self.last_e) / E_STEPS
        self.last_e = e
        self.e_peak = max(self.e_peak, e / E_STEPS)
        self._squash_blob()
        self._update_cleaner(delta_e)
        dock = depth = None
        for i, (dock_x, dock_y) in enumerate(self.docks):
            if abs(x - dock_x) <= LANE_TOLERANCE:
                dock, depth = i, y - dock_y
        dock_edge = min([d[1] for d in self.docks]) + DOCK_CLEAR
        at_vent = self._update_vent(x, y)
        if dock is None:
            if y < dock_edge and not at_vent:
                if self.last_depth != "crash":
                    self._violation("the head hit the docks from the side")
                self.last_depth = "crash"
                return
            depth = DOCK_CLEAR
        last_depth = self.last_depth
        if last_depth is None or last_depth == "crash":
            last_depth = DOCK_CLEAR
        self.last_depth = depth
        in_dock = dock is not None and depth < DOCK_CLEAR
        dock_nozzle = self.dock_nozzles[dock] if in_dock else None
        # Things that come in the way of a head that goes into a dock
        if (in_dock and self.head_nozzle is not None
            and dock_nozzle is not None and depth <= LOCK_ZONE + 0.1):
            # Motors that go on after the nozzles met lose steps
            lost = self.mem[LOST_STEPS]
            if self.blocked_lost is None:
                self.blocked_lost = lost
            elif (lost - self.blocked_lost
                  > MAX_NOZZLE_CRUSH * 2. * XY_STEPS):
                self.blocked_lost = lost
                self._violation("a nozzle was pushed into dock %d, which"
                                " holds one" % (dock,))
        else:
            self.blocked_lost = None
        if in_dock and last_depth >= LOCK_ZONE / 2. > depth:
            if (self.head_nozzle is None and dock_nozzle is not None
                and self.lock_pos > LOCK_SLACK):
                self._violation("a closed head was pushed onto the nozzle"
                                " in dock %d" % (dock,))
        # The extruder motor
        if not (in_dock and depth <= LOCK_ZONE):
            self._update_filament(delta_e)
        self._update_pressure(delta_e, not (in_dock and depth <= LOCK_ZONE))
        if in_dock and depth <= LOCK_ZONE:
            self.lock_pos = max(0., min(LOCK_RANGE, self.lock_pos + delta_e))
        elif self.head_nozzle is not None and self.tight_need:
            if delta_e > 0.:
                self.tight_need = max(0., self.tight_need - delta_e)
                if not self.tight_need:
                    self.events.append("lock tight")
            elif delta_e < 0.:
                self._violation("a retraction opened the fresh lock - the"
                                " nozzle fell off")
                self.head_nozzle = None
        # A nozzle changes sides when the head is all the way in
        seated = (in_dock and depth <= SEAT_TOLERANCE
                  and abs(x - self.docks[dock][0]) <= SEAT_TOLERANCE)
        if not seated:
            if in_dock and depth > DOCK_STOP_DEPTH:
                self.seat_handled = False
            if (in_dock and depth > DOCK_STOP_DEPTH
                and self.head_nozzle is not None and not self.stuck
                and self.lock_pos < LOCK_RANGE - LOCK_SLACK):
                self._violation("the head left dock %d with a lock that was"
                                " not closed - the nozzle fell off" % (dock,))
                self.head_nozzle = None
        elif not self.seat_handled:
            if (self.lock_pos >= LOCK_RANGE - LOCK_SLACK
                and self.head_nozzle is None and dock_nozzle is not None):
                self.seat_handled = True
                if self.fail_pickups:
                    self.fail_pickups -= 1
                    self.events.append("pickup failed")
                else:
                    self.head_nozzle = dock_nozzle
                    self.dock_nozzles[dock] = None
                    self.tight_need = TIGHT_DISTANCE
                    self.stuck = False
                    self.events.append("picked %d" % (dock_nozzle,))
            elif (self.lock_pos <= LOCK_SLACK
                  and self.head_nozzle is not None and dock_nozzle is None):
                self.seat_handled = True
                if self.fail_parks:
                    self.fail_parks -= 1
                    self.stuck = True
                    self.events.append("park failed")
                else:
                    self.dock_nozzles[dock] = self.head_nozzle
                    self.head_nozzle = None
                    self.stuck = False
                    self.events.append("parked in %d" % (dock,))
        self._update_head()
    def _run(self):
        while self.running:
            with self.lock:
                self._update()
            time.sleep(0.001)
    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
    def stop(self):
        self.running = False
        if self.thread is not None:
            self.thread.join()
