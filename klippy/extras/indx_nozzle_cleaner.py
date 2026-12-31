# The nozzle cleaner and waste bin of an INDX printer
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# Next to the bed there is a bin with a brush on its way in: a nozzle
# purges into the bin and is wiped on the brush.  What the nozzle does
# there is a list of moves ("sequence") in the coordinates of the
# cleaner, made with the G750 command.
#
# The sequences, their numbers and the positions follow Prusa's firmware
# (nozzle_cleaner.cpp, tool_nozzle_cleaning.cpp, G750.cpp, G12.cpp).
import logging
from . import soft_cancel

# The origin of the cleaner of a Core One (Configuration_COREONE.h)
DEFAULT_ORIGIN = (260.35, 63.5)
# Relative to the origin (nozzle_cleaner.hpp): the corner of the area of
# the bin, and where a nozzle passes the brush on its way to the bin
WASTEBIN_SAFE_POINT = (-10.35, -8.)
BRUSH_AVOID_Y = 101.
# The nozzle that the purges of the sequences are made for (25 mm at
# 4 mm/s: 9.6 mm3/s).  A narrower one gets less, by its area.
PURGE_NOZZLE = 0.4
# Behind the cleaner (the strokes over its brush end at 118.5): from
# there a straight line to the left passes behind the wall of the bin
CLEANER_BACK_Y = 125.
EPSILON = 0.01
# Where the cleaner is found with the load cell (INDX_CLEANER_CALIBRATE;
# nozzle_cleaner.hpp and indx_nozzle_cleaner_calibration.cpp of Prusa's
# firmware), relative to the origin.  The wall of the bin towards the
# bed is touched from both sides at WALL_TOUCH_Y: from outside out of
# the lane at WALL_ENTRY_X, no further than WALL_PROBE_MAX_X, and from
# inside out of the lane of the V-groove (X0), no further than the
# middle of the wall.  The end of that wall - the back edge of the tray
# - is touched from behind, out of PURGE_ENTRY_Y, no further than
# PURGE_PROBE_MIN_Y.
WALL_TOUCH_Y = 77.
WALL_ENTRY_X = -12.
WALL_PROBE_MAX_X = -2.
WALL_THICKNESS = 1.69
WALL_MIDDLE_X = -6.03
PURGE_BACK_Y = 95.
PURGE_PROBE_MIN_Y = PURGE_BACK_Y - 3.
PURGE_ENTRY_Y = PURGE_BACK_Y + 4.
# The radius of a nozzle where it meets the wall: what it is taken for
# before it is measured, and what a measurement may give (more: plastic
# on the nozzle, or a wall that is met high up the cone; less: touches
# that are too close together to be two faces of the wall)
NOZZLE_RADIUS_ESTIMATE = 1.6
NOZZLE_RADIUS_MIN = 1.0
NOZZLE_RADIUS_MAX = 2.1
# The cleaner may be this far from where it is meant to be (mm)
CALIBRATION_TOLERANCE = 3.
# The nozzle that the calibration is made for (mm), and what it may be
# hot at the most (a hot nozzle marks the bin, and what is soft on it
# gives way)
CALIBRATION_NOZZLE = 0.4
CALIBRATION_MAX_TEMP = 50.
# How long the load cell needs to come to rest once a lock was made tight
LOCK_SETTLE_TIME = 5.
# The way around the end of the wall is 4 mm behind where that end is
# meant to be, and a nozzle is 1.6 mm to its side: with a cleaner that
# is further back than it should be by more than the rest, the end of
# the wall is in the way.  Where the cleaner is in Y is not known when
# that way is taken, so the load cell watches the two moves across the
# line of the wall, at this speed (mm/s).
CALIBRATION_GUARD_SPEED = 20.
# A nozzle is at a temperature when it gets there, or stays this close
# below it for this long; one that cools down may end this much above
# (as in indx_tool_offset.py)
TEMP_WINDOW = 1.
TEMP_RESIDENCY_TIME = 5.
TEMP_TOLERANCE = 3.

# Prusa's sequences.  Left out of them: the switch to a higher extruder
# current (G750 does that for an extrusion by itself).  The automatic
# retraction after a purge (M1705) is [indx_auto_retract]'s: without
# that section it is left out as well.
SEQUENCES = {
    'clean': """
        G750 X0.0 Y118.5 F18000
        G750 Y98.5 F18000
        G750 X-0.5 Y118.5 F18000
        G750 X-0.1 Y98.5 F18000
        G750 X-1.5 Y118.5 F18000
        G750 X-2 Y98.5 F18000
        G750 X-2 Y118.5 F18000
        G750 X0 Y96.5 F18000
    """,
    'quick_clean': """
        G750 Y98.5 X0
        G750 Y118.5 X-1.0
        G750 Y98.5 X-2.0
    """,
    'deep_clean': """
        G750 Y98.5 F21000
        G750 Y118.5 F21000
        G750 Y98.5 F21000
        G750 Y118.5 F21000
        G750 Y98.5 F21000
        G750 Y118.5 F21000
        G750 Y92.0 F21000
        G750 Y118.5 F21000
        G750 Y98.5 X0.15 F21000
        G750 Y118.5 X-0.35 F21000
        G750 Y98.5 X-0.85 F21000
        G750 Y118.5 X-1.35 F21000
        G750 Y98.5 X-1.85 F21000
        G750 Y118.5 X-2.35 F21000
        G750 Y98.5 X-2.85 F21000
        G750 Y118.5 X-3.35 F21000
        G750 Y98.5 X-3.85 F21000
        G750 Y118.5 X-4.35 F21000
        G750 Y98.5 X-4.85 F21000
        G750 Y118.5 X-5.35 F21000
        G750 Y98.5 X-5.85 F21000
        G750 Y118.5 X-6.35 F21000
        G750 Y98.5 X-6.85 F21000
        G750 Y118.5 X-7.35 F21000
        G750 Y98.5 X-7.85
        G750 X-9 F21000
    """,
    'purge_clean': """
        G750 Y86 F21000 A
        G750 Y93 F21000 A
        G750 Y83 F21000 A
        G750 Y93 F21000 A
        G750 Y76 F21000 A
        G750 Y93 F21000 A
        G750 Y87 F21000
        G750 E25 F4 L
        M400
        M1705 N
        G750 Y98.5 F21000
        G750 Y91.5 F21000
    """,
    'eject_blob': """
        SET_INDX_CLEANER_ACCEL ACCEL=5000
        G750 X0 F21000 A
        G750 Y86 F21000 A
        G750 Y93 F21000 A
        G750 Y83 F21000 A
        G750 Y93 F21000 A
        G750 Y76 F21000 A
        G750 Y93 F21000 A
        G750 Y86.5 F21000 A
        G750 Y101.5 F21000 A
        G750 Y79.5 F21000 A
        G750 Y93.5 F21000 A
        G750 Y83.5 F21000 A
        G750 Y87 F21000
    """,
    'enter_cleaner': """
        G750 X-12 F21000 A
        G750 Y99.5 F21000 A
        G750 X0 F21000 A
    """,
    'exit_cleaner': """
        G750 Y99.5 F21000 A
        G750 X-12 F21000 A
    """,
    'enter_cleaner_from_inside': """
        G750 Y98.5 F21000 A
        G750 X0 F21000 A
    """,
}
# The numbers of G12 S<n>
G12_SEQUENCES = {0: 'clean', 1: 'quick_clean', 2: 'deep_clean',
                 20: 'purge_clean', 30: 'eject_blob', 90: 'enter_cleaner',
                 91: 'exit_cleaner'}

# The temperatures of a nozzle that is cleaned before it is measured
# (nozzle_cleaner_temperatures.hpp): wiped where the filament is soft,
# then cooled down for probing.  soft_temp_min: no colder than this for
# the wipe (Prusa's firmware has 170C as the preheat temperature of a
# filament like PLA, and wipes there; here such a filament is probed at
# 150C, and the strand that a nozzle draws while it cools down from a
# purge is stiff by then: the brush bends it and leaves it on).
def cleaner_temperatures(nozzle_temp, preheat_temp, z_probing_limit,
                         soft_temp_min=0.):
    z_probing = min(preheat_temp, z_probing_limit)
    soft_temp = max(preheat_temp, z_probing_limit, soft_temp_min)
    return max(z_probing, min(nozzle_temp, soft_temp)), z_probing

def clean_script(script):
    return "\n".join([line.strip() for line in script.split('\n')
                      if line.strip()])

class IndxNozzleCleaner:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name()
        self.gcode = self.printer.lookup_object('gcode')
        self.changer = self.printer.load_object(config, 'indx_toolchanger')
        self.origin = tuple(config.getfloatlist('origin', DEFAULT_ORIGIN,
                                                count=2))
        self.origin_offset = tuple(config.getfloatlist(
            'origin_offset', (0., 0.), count=2))
        self.speed = config.getfloat('speed', 300., above=0.)
        self.z_speed = config.getfloat('z_speed', 10., above=0.)
        self.approach_z_lift = config.getfloat('approach_z_lift', 3.,
                                               minval=0.)
        self.purge_current = config.getfloat('purge_current', 0.65,
                                             minval=0.)
        self.flexible_speed_factor = config.getfloat(
            'flexible_speed_factor', 0.5, above=0., maxval=1.)
        # Temperatures for a nozzle whose filament is not known
        self.default_cleaning_temp = config.getfloat('default_cleaning_temp',
                                                     220., minval=0.)
        self.default_wipe_temp = config.getfloat('default_wipe_temp', 250.,
                                                 minval=0.)
        self.soft_temp_min = config.getfloat('soft_temp_min', 170., minval=0.)
        self.probing_temp_limit = config.getfloat('probing_temp_limit', 150.,
                                                  minval=0.)
        self.clean_before_measuring = config.getboolean(
            'clean_before_measuring', True)
        # Between the touches of a calibration (mm/s)
        self.calibration_speed = config.getfloat('calibration_speed', 50.,
                                                 above=0.)
        self.last_calibration = None
        self.sequences = {}
        for name, script in SEQUENCES.items():
            self.sequences[name] = clean_script(
                config.get(name + '_gcode', script))
        self.sequence_counts = {name: 0 for name in self.sequences}
        self.running = None
        self.gcode.register_command("G750", self.cmd_G750,
                                    desc=self.cmd_G750_help)
        self.gcode.register_command("G12", self.cmd_G12,
                                    desc=self.cmd_G12_help)
        self.gcode.register_command(
            "SET_INDX_CLEANER_ACCEL", self.cmd_SET_INDX_CLEANER_ACCEL,
            desc=self.cmd_SET_INDX_CLEANER_ACCEL_help)
        # The max_accel of the printer configuration
        self.config_accel = None
        self.purge_position_callback = None
        # The tool whose nozzle was made ready for probing, and what it is
        # set to for that: until a nozzle comes into the cleaner again
        self.probing = None
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        for cmd in ["INDX_CLEAN_NOZZLE", "INDX_CLEAN_TOOLS",
                    "INDX_CLEANER_CALIBRATE"]:
            self.gcode.register_command(
                cmd, getattr(self, "cmd_" + cmd),
                desc=getattr(self, "cmd_" + cmd + "_help"))
    def _toolhead(self):
        return self.printer.lookup_object('toolhead')
    def _error(self, msg):
        return self.printer.command_error(msg)
    def get_origin(self):
        return (self.origin[0] + self.origin_offset[0],
                self.origin[1] + self.origin_offset[1])
    # The position of the tool head that puts the nozzle at a place of
    # the cleaner
    def head_position(self, x=None, y=None):
        origin = self.get_origin()
        offset = self.changer.applied_offset
        return (None if x is None else x + origin[0] - offset[0],
                None if y is None else y + origin[1] - offset[1])
    def _check_homed(self):
        toolhead = self._toolhead()
        homed_axes = toolhead.get_status(self.reactor.monotonic())[
            'homed_axes']
        if 'x' not in homed_axes or 'y' not in homed_axes:
            raise self._error("X and Y must be homed before the nozzle cleaner"
                              " can be used")
    def is_inside_bin(self):
        # (where the nozzle is)
        pos = self._toolhead().get_position()
        offset = self.changer.applied_offset
        origin = self.get_origin()
        return (pos[0] + offset[0]
                > origin[0] + WASTEBIN_SAFE_POINT[0] + EPSILON
                and pos[1] + offset[1]
                > origin[1] + WASTEBIN_SAFE_POINT[1] + EPSILON)
    def _filament_params(self, tool):
        filaments = self.printer.lookup_object('filaments', None)
        if filaments is None or tool is None:
            return None
        loaded = filaments.get_status(self.reactor.monotonic())['loaded']
        if tool >= len(loaded) or not filaments.known(loaded[tool]):
            return None
        return filaments.params(loaded[tool])
    # G750
    def _extruder_currents(self):
        if not self.purge_current:
            return {}
        return self.changer._get_currents(
            [self.changer.e_stepper.get_name()])
    cmd_G750_help = "Move in the coordinates of the nozzle cleaner"
    def cmd_G750(self, gcmd):
        # As in Prusa's firmware: X, Y - relative to the origin of the
        # cleaner, E - relative, F - mm/s, L - slower for a flexible
        # filament, A - do not wait for the move
        params = gcmd.get_command_parameters()
        x = gcmd.get_float('X', None)
        y = gcmd.get_float('Y', None)
        e = gcmd.get_float('E', None)
        speed = gcmd.get_float('F', self.speed, above=0.)
        if 'L' in params:
            filament = self._filament_params(self.changer.tool)
            if filament is not None and filament['is_flexible']:
                speed *= self.flexible_speed_factor
        self.move(x, y, e, speed, wait='A' not in params)
    # The move of G750, also for other modules: x and y from the origin
    # of the cleaner, e relative, speed in mm/s.  purge_current: with
    # the current of a purge for an extrusion (which is then waited
    # for, whatever wait says).
    def move(self, x=None, y=None, e=None, speed=None, wait=True,
             purge_current=True):
        toolhead = self._toolhead()
        if speed is None:
            speed = self.speed
        if x is not None or y is not None:
            self._check_homed()
        pos = list(toolhead.get_position())
        target = self.head_position(x, y) + (None, None)
        newpos = [p if t is None else t for p, t in zip(pos, target)]
        gcode_move = self.printer.lookup_object('gcode_move')
        currents = {}
        extruded = 0.
        if e is not None:
            newpos[3] += e
            if e > 0. and x is None and y is None:
                speed *= self._purge_speed_factor()
            if purge_current:
                currents = self._extruder_currents()
            self.changer.prepare_e_move(e)
            if self.changer.finish_lock:
                # The first extrusion after a pick tightens the lock
                extruded = self.changer._track_extrusion(newpos[3])
        try:
            if currents:
                helper, current = list(currents.values())[0]
                self.changer._set_currents(
                    currents, max(current, self.purge_current))
            # Past the tool offset and the bed mesh: the bin is not on
            # the bed
            toolhead.manual_move(newpos, speed)
            # (this move does not pass the tool changer, which counts
            # the extrusion otherwise)
            self.changer.note_extruded(extruded)
            if e is not None:
                self.changer.note_e_move(e)
            if wait or currents:
                toolhead.wait_moves()
        finally:
            if currents:
                self.changer._set_currents(currents)
            gcode_move.reset_last_position()
    # A purge - an extrusion with the nozzle at rest - through a nozzle
    # that is narrower than the one the sequences were written for:
    # slower by the area of the nozzle, which [indx_nozzles] knows.
    # (0.25 mm: 1.6 mm/s where a 0.4 mm nozzle gets 4.)
    def _purge_speed_factor(self):
        nozzles = self.printer.lookup_object('indx_nozzles', None)
        tool = self.changer.tool
        if nozzles is None or tool is None:
            return 1.
        diameter = nozzles.get_nozzle(tool).diameter
        return min(1., (diameter / PURGE_NOZZLE)**2)
    # Sequences
    def run_sequence(self, name):
        if name not in self.sequences:
            raise self._error("No nozzle cleaner sequence '%s'" % (name,))
        self._check_homed()
        if self.running is not None:
            raise self._error("The nozzle cleaner is running '%s'"
                              % (self.running,))
        self.probing = None
        # A nozzle only gets to the brush from inside the bin
        if name == 'enter_cleaner':
            if self.is_inside_bin():
                name = 'enter_cleaner_from_inside'
        elif name == 'exit_cleaner':
            if not self.is_inside_bin():
                return
            self.printer.send_event("indx_nozzle_cleaner:leaves_bin")
        elif name != 'enter_cleaner_from_inside':
            if not self.is_inside_bin():
                self.run_sequence('enter_cleaner')
        toolhead = self._toolhead()
        max_accel = toolhead.get_max_velocity()[1]
        self.running = name
        script = self.sequences[name]
        if self.printer.lookup_object('indx_auto_retract', None) is None:
            # (M1705: the automatic retraction of Prusa's firmware)
            script = "\n".join([line for line in script.split('\n')
                                if not line.startswith("M1705")])
        try:
            self.gcode.run_script_from_command(script)
            toolhead.wait_moves()
        finally:
            self.running = None
            if (toolhead.get_max_velocity()[1] != max_accel
                and not self.printer.is_shutdown()):
                self.gcode.run_script_from_command(
                    "SET_VELOCITY_LIMIT ACCEL=%.3f" % (max_accel,))
        self.sequence_counts[name] += 1
    def _handle_connect(self):
        self.config_accel = self._toolhead().get_max_velocity()[1]
    # The acceleration of a sequence (the one that shakes a blob off a
    # nozzle has its own): what it asks for, but no more than the
    # printer configuration has.  What was set before is back when the
    # sequence ends.
    cmd_SET_INDX_CLEANER_ACCEL_help = (
        "Set the acceleration of a sequence of the nozzle cleaner")
    def cmd_SET_INDX_CLEANER_ACCEL(self, gcmd):
        accel = gcmd.get_float('ACCEL', above=0.)
        if self.running is None:
            raise gcmd.error("SET_INDX_CLEANER_ACCEL only works in the"
                             " sequences of the nozzle cleaner")
        if self.config_accel is not None:
            accel = min(accel, self.config_accel)
        self._toolhead().set_max_velocities(None, accel, None, None)
    cmd_G12_help = "Clean the nozzle on the nozzle cleaner"
    def cmd_G12(self, gcmd):
        number = gcmd.get_int('S', 0)
        if number not in G12_SEQUENCES:
            raise gcmd.error("G12 S%d: unknown sequence" % (number,))
        name = G12_SEQUENCES[number]
        if name == 'exit_cleaner' and self.is_inside_bin():
            # The purge of a tool change is over.  (Sent before the way
            # out: what waits for the g-code now gets it right after this
            # command, before the next line of a file.)
            self.printer.send_event("indx_nozzle_cleaner:purge_over")
        self.run_sequence(name)
        if name == 'eject_blob':
            self._at_purge_position()
    cmd_INDX_CLEAN_NOZZLE_help = "Run a sequence of the nozzle cleaner"
    def cmd_INDX_CLEAN_NOZZLE(self, gcmd):
        if gcmd.get_int('FOR_PROBING', 0, minval=0, maxval=1):
            # Purge, wipe and cool down, as before a measurement
            self.changer._check_usable()
            if self.changer.tool is None:
                raise gcmd.error("There is no tool in the INDX head")
            self.prepare_for_probing(self.changer.tool)
            return
        name = gcmd.get('SEQUENCE', 'clean').lower()
        if name not in self.sequences:
            raise gcmd.error("Unknown sequence '%s'. Choose one of: %s"
                             % (name, ", ".join(sorted(self.sequences))))
        self.run_sequence(name)
    # A tool is at the purge position with its blob shaken off, about
    # to purge (a tool change of a print, or before a measurement): the
    # place and the time for what needs a nozzle that extrudes into the
    # bin (indx_pressure_advance.py).  The nozzle has to be there again
    # afterwards.
    def set_purge_position_callback(self, callback):
        self.purge_position_callback = callback
    def _at_purge_position(self):
        self.printer.send_event("indx_nozzle_cleaner:purge_position")
        if self.purge_position_callback is not None:
            self.purge_position_callback()
    # Things that are made of sequences
    def _heaters(self):
        return self.printer.lookup_object('heaters')
    def _set_temp(self, temp, wait=False):
        self._heaters().set_temperature(self.changer.heater, temp, wait)
    def _get_target(self):
        return self.changer.heater.get_temp(self.reactor.monotonic())[1]
    def _check_heated(self):
        if (not self._get_target() and self.printer.get_start_args().get(
                'debugoutput') is None):
            raise self._error("The INDX head's heater was turned off while the"
                              " nozzle was being cleaned")
    # Heating ends when the temperature gets to the target (or stays
    # just below it), without a wait for it to settle
    def _wait_temp(self, target, cooling=False):
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        heater = self.changer.heater
        near_since = None
        while not self.printer.is_shutdown():
            soft_cancel.check_abort(self.printer)
            now = self.reactor.monotonic()
            temp, heater_target = heater.get_temp(now)
            if cooling:
                if temp <= target + TEMP_TOLERANCE:
                    return
            elif temp >= target:
                return
            elif not heater_target:
                # (a lost nozzle, for one - and this wait holds up what
                # has to be done about it)
                raise self._error("The INDX head's heater was turned off while"
                                  " the nozzle was heating")
            elif temp < target - TEMP_WINDOW:
                near_since = None
            elif near_since is None:
                near_since = now
            elif now >= near_since + TEMP_RESIDENCY_TIME:
                return
            self.reactor.pause(now + 0.25)
        raise self._error("Printer is shutdown")
    def _approach(self):
        # In front of the bin, at a height that clears a print
        toolhead = self._toolhead()
        if self.is_inside_bin():
            return
        pos = toolhead.get_position()
        homed_axes = toolhead.get_status(self.reactor.monotonic())[
            'homed_axes']
        if 'z' in homed_axes and self.approach_z_lift:
            kin_status = toolhead.get_kinematics().get_status(
                self.reactor.monotonic())
            z = min(pos[2] + self.approach_z_lift,
                    kin_status['axis_maximum'][2])
            if z > pos[2]:
                toolhead.manual_move([None, None, z], self.z_speed)
        # (out of the docks first, straight along Y)
        changer = self.changer
        dock_safe_y = (max([d[1] for d in changer.nominal_docks])
                       + changer.safe_y_offset)
        if pos[1] < dock_safe_y - EPSILON:
            toolhead.manual_move([None, dock_safe_y], changer.dock_speed)
        x, y = self.head_position(WASTEBIN_SAFE_POINT[0], BRUSH_AVOID_Y)
        if toolhead.get_position()[0] > x + EPSILON:
            # From beside the bin (the last docks are there): around its
            # corner, not through its wall
            toolhead.manual_move([x, None], self.speed)
        toolhead.manual_move([x, y], self.speed)
        self.printer.lookup_object('gcode_move').reset_last_position()
    def _leave(self):
        if not self.is_inside_bin():
            return
        self.run_sequence('exit_cleaner')
        toolhead = self._toolhead()
        x, y = self.head_position(*WASTEBIN_SAFE_POINT)
        toolhead.manual_move([x, y], self.speed)
        toolhead.wait_moves()
        self.printer.lookup_object('gcode_move').reset_last_position()
    # For a command that takes a nozzle into the cleaner and is to leave it
    # outside, when that ends with an error in there: the nozzle is not
    # left in the bin, where a jog from a console would begin behind its
    # wall.  The error that led here is the one to tell: one of the way out
    # is only noted, and the nozzle stays where it is.  (Not for
    # prepare_for_probing, which is the last step of a filament change
    # before the first layer as well: see there.)
    def leave_after_error(self):
        if self.printer.is_shutdown():
            return
        try:
            self._leave()
        except self.printer.command_error:
            logging.exception("%s: not out of the cleaner", self.name)
    # For what takes a nozzle from where it is to somewhere else in a
    # straight line and knows nothing of the bin (a tool change, G27):
    #  - a nozzle in the cleaner - in the bin or at the brush - leaves
    #    by the cleaner's way out;
    #  - one behind the cleaner goes to the left of it first, where the
    #    way to the front passes the wall on its outside;
    #  - one that is on its way to the right of the bin's corner (the
    #    last dock is there) goes to the point in front of that corner
    #    first: from the cleaner's exit the straight line to that dock
    #    is through the wall, or past its front end with nothing to
    #    spare.
    def _zone(self):
        pos = self._toolhead().get_position()
        offset = self.changer.applied_offset
        origin = self.get_origin()
        x = pos[0] + offset[0] - origin[0]
        y = pos[1] + offset[1] - origin[1]
        if (x <= WASTEBIN_SAFE_POINT[0] + EPSILON
            or y <= WASTEBIN_SAFE_POINT[1] + EPSILON):
            return None
        return 'cleaner' if y < CLEANER_BACK_Y else 'behind'
    def is_in_cleaner(self):
        return self._zone() == 'cleaner'
    # Whether the way of a nozzle to target_x is not the straight line:
    # for what has to lift the nozzle, or pull its filament back, before
    # anything moves sideways (G27 over a print)
    def blocks_way(self, target_x):
        toolhead = self._toolhead()
        homed_axes = toolhead.get_status(self.reactor.monotonic())[
            'homed_axes']
        if 'x' not in homed_axes or 'y' not in homed_axes:
            return False
        if self._zone() is not None:
            return True
        x, y = self.head_position(*WASTEBIN_SAFE_POINT)
        return (target_x > x + EPSILON
                and toolhead.get_position()[1] > y + EPSILON)
    def clear_way(self, target_x):
        if not self.blocks_way(target_x):
            return
        toolhead = self._toolhead()
        zone = self._zone()
        if zone == 'cleaner':
            # (ends at the point in front of the corner)
            self._leave()
            return
        x, y = self.head_position(*WASTEBIN_SAFE_POINT)
        if zone == 'behind':
            toolhead.manual_move([x, None], self.speed)
        if target_x > x + EPSILON and toolhead.get_position()[1] > y + EPSILON:
            toolhead.manual_move([x, y], self.speed)
        toolhead.wait_moves()
        self.printer.lookup_object('gcode_move').reset_last_position()
    # The way of the head from the front of a dock back to x, y, where the
    # nozzle of the last tool was (a tool change that returns): the
    # places that it goes by.  The straight line from the last dock to
    # anywhere further back passes the corner of the bin, and one to
    # behind the cleaner its wall.  (Into the cleaner a tool change does
    # not go back: it ends in front of the corner.)
    def get_way_back(self, x, y):
        pos = self._toolhead().get_position()
        safe_x, safe_y = self.head_position(*WASTEBIN_SAFE_POINT)
        back_y = self.head_position(y=CLEANER_BACK_Y)[1]
        if y <= safe_y + EPSILON:
            return [(x, y)]
        if x > safe_x + EPSILON and y < back_y:
            return [(safe_x, safe_y)]
        way = [(x, y)]
        if x > safe_x + EPSILON:
            way.insert(0, (safe_x, y))
        if pos[0] > safe_x + EPSILON:
            way.insert(0, (safe_x, safe_y))
        return way
    # Back to a place where the nozzle was before it went somewhere else
    # (a spool join): where that is, for return_to_place, and the way to
    # it from wherever the nozzle is then - with another tool, whose
    # nozzle goes to the same place.  Into the cleaner by its way in.
    def get_place(self):
        pos = self._toolhead().get_position()
        offset = self.changer.applied_offset
        return (pos[0] + offset[0], pos[1] + offset[1],
                self.is_in_cleaner())
    def return_to_place(self, place):
        toolhead = self._toolhead()
        offset = self.changer.applied_offset
        x, y = place[0] - offset[0], place[1] - offset[1]
        if place[2]:
            if self._zone() == 'behind':
                self.clear_way(self.head_position(WASTEBIN_SAFE_POINT[0])[0])
            self.run_sequence('enter_cleaner')
            way = [(x, y)]
        else:
            self.clear_way(x)
            way = self.get_way_back(x, y)
        for x, y in way:
            toolhead.manual_move([x, y], self.speed)
        toolhead.wait_moves()
        self.printer.lookup_object('gcode_move').reset_last_position()
    def _set_fan(self, speed):
        fan = self.printer.lookup_object('fan', None)
        if fan is None:
            return None
        previous = fan.get_status(self.reactor.monotonic())['speed']
        self.gcode.run_script_from_command("M106 S%d" % (speed * 255. + .5,))
        return previous
    # Before a nozzle is measured (tool offset calibration): purge,
    # then wipe it while what the purge left on it is still soft.
    # Leaves the nozzle outside the cleaner at the temperature for
    # probing.  If something fails on the way the heater and the fan are
    # what they were before - but a heater that was turned off meanwhile
    # (a lost nozzle, a chamber that is too hot) stays off.  The nozzle
    # stays where it stopped: by a nozzle that is still in the bin the
    # RESUME of a print knows that the last step of its filament change
    # did not come to its end (get_pause_waits of indx_toolchanger.py).
    def prepare_for_probing(self, tool):
        if self.changer.tool != tool:
            raise self._error("Tool %d isn't in the INDX head, so it can't be"
                              " cleaned" % (tool,))
        self._check_homed()
        filament = self._filament_params(tool)
        if filament is not None:
            cleaning = float(filament['nozzle'])
            wipe, probing = cleaner_temperatures(
                cleaning, float(filament['preheat']),
                self.probing_temp_limit, self.soft_temp_min)
        else:
            cleaning = self.default_cleaning_temp
            wipe = probing = self.probing_temp_limit
        self._approach()
        self.run_sequence('eject_blob')
        self._at_purge_position()
        before = self._get_target()
        fan_speed = None
        try:
            self._set_temp(cleaning)
            self._wait_temp(cleaning)
            self.run_sequence('purge_clean')
            self._check_heated()
            self._set_temp(wipe)
            fan_speed = self._set_fan(1.)
            self._wait_temp(wipe, cooling=True)
            self.run_sequence('deep_clean')
            self._check_heated()
            self._set_temp(probing)
            # (the fan stays on until then: the sooner the nozzle is
            # there, the less comes out of it on the way)
            self._wait_temp(probing, cooling=True)
            if fan_speed is not None:
                self._set_fan(fan_speed)
                fan_speed = None
            if probing < wipe:
                # What came out while it cooled down after the wipe
                # hangs on the nozzle, and would be probed with
                self.run_sequence('quick_clean')
            self._leave()
            self.probing = (tool, probing)
        except:
            if not self.printer.is_shutdown():
                if self._get_target():
                    self._set_temp(before)
                if fan_speed is not None:
                    self._set_fan(fan_speed)
            raise
    # Wipe the nozzles of tools, one after the other, hot and without
    # moving filament.  The last one ends up in its dock with the heater
    # off.
    def clean_tools(self, tools, temp=None):
        changer = self.changer
        changer._check_usable()
        for tool in tools:
            changer._get_dock(tool)
        for tool in tools:
            changer._change_tool(tool, xy_return=False)
            self._check_homed()
            self._approach()
            self.run_sequence('enter_cleaner')
            target = temp
            if target is None:
                filament = self._filament_params(tool)
                target = self.default_wipe_temp
                if filament is not None:
                    target = float(filament['nozzle'])
            try:
                self._set_temp(target)
                self._wait_temp(target)
                self.run_sequence('deep_clean')
            except self.printer.command_error:
                # (a nozzle that takes no heat, a wipe that fails: not
                # left at the brush)
                self.leave_after_error()
                raise
            finally:
                if not self.printer.is_shutdown():
                    self._set_temp(0.)
                    changer.targets[tool] = 0.
            self._leave()
        changer._change_tool(None, xy_return=False)
    cmd_INDX_CLEAN_TOOLS_help = ("Pick up tools one after another and wipe"
                                 " their hot nozzles on the nozzle cleaner")
    def cmd_INDX_CLEAN_TOOLS(self, gcmd):
        changer = self.changer
        # The tools end up in their docks and cold: not in a print, and
        # not in a pause of one either (nothing picks the tool again).
        # (The line of this command itself, which may come from the
        # terminal of a host, is no print; a run of moves is, also since
        # the last check of the stream, #299.)
        if changer.print_or_pause():
            raise gcmd.error("Not available while a print is running or"
                             " paused%s" % (changer.pause_hint(False),))
        # Nor while somebody may have a hand at a tool (#326)
        waits = changer.get_hands_on()
        if waits is not None:
            raise gcmd.error("INDX_CLEAN_TOOLS: %s." % (waits,))
        tools = gcmd.get('TOOLS', None)
        if tools is None:
            if changer.tool is None:
                raise gcmd.error("No tool to clean. Add TOOLS=<n>,<n>...")
            tools = [changer.tool]
        else:
            try:
                tools = sorted(set([int(t) for t in tools.split(',')]))
            except ValueError:
                raise gcmd.error("Unable to parse TOOLS")
            if not tools or min(tools) < 0 or max(tools) >= changer.tool_count:
                raise gcmd.error("No such tool")
        heater = changer.heater
        temp = gcmd.get_float('TEMP', None, minval=heater.min_temp,
                              maxval=changer.head.get_max_target_temp())
        self.clean_tools(tools, temp)
    # Find the cleaner with the load cell, as Prusa's firmware does: the
    # wall of the bin from both sides (its middle is where the cleaner
    # is in X, whatever the radius of the nozzle - which comes out of
    # it as well), then the end of that wall from behind (where the
    # cleaner is in Y).  Everything here is where the cleaner is meant
    # to be: what was found before does not count.
    cmd_INDX_CLEANER_CALIBRATE_help = (
        "Find the nozzle cleaner with the nozzle in the INDX head")
    def cmd_INDX_CLEANER_CALIBRATE(self, gcmd):
        touch = self.printer.lookup_object('load_cell_touch', None)
        if touch is None:
            raise gcmd.error("Finding the cleaner needs [load_cell_touch]")
        changer = self.changer
        changer._check_usable()
        tool = changer.tool
        if tool is None or not touch.has_tip():
            raise gcmd.error("Finding the cleaner needs a nozzle in the INDX"
                             " head")
        self._check_homed()
        if self.running is not None:
            raise gcmd.error("The nozzle cleaner is running '%s'"
                             % (self.running,))
        nozzles = self.printer.lookup_object('indx_nozzles', None)
        if nozzles is not None:
            diameter = nozzles.get_nozzle(tool).diameter
            if abs(diameter - CALIBRATION_NOZZLE) > 0.001:
                raise gcmd.error(
                    "Finding the cleaner needs a %.1f mm nozzle, but tool %d"
                    " has a %.2f mm one"
                    % (CALIBRATION_NOZZLE, tool, diameter))
        samples = gcmd.get_int('SAMPLES', None, minval=1)
        temp, target = changer.heater.get_temp(self.reactor.monotonic())
        if target or temp > CALIBRATION_MAX_TEMP:
            raise gcmd.error(
                "The nozzle is at %.0fC. Finding the cleaner needs a cold"
                " nozzle (below %.0fC, heater off)"
                % (temp, CALIBRATION_MAX_TEMP))
        # Out of the bin, or to in front of it, with what is known of
        # where it is
        if self.is_inside_bin():
            self.run_sequence('exit_cleaner')
        else:
            self._approach()
        # (a lock that is not tight yet holds the nozzle differently, and
        # what makes it tight pushes on the load cell for some seconds)
        if changer.tighten_lock():
            self._toolhead().dwell(LOCK_SETTLE_TIME)
        previous = self.origin_offset
        self.origin_offset = (0., 0.)
        self.running = 'calibration'
        try:
            result = self._calibrate(touch, samples)
        except self.printer.command_error:
            self.origin_offset = previous
            raise
        finally:
            self.running = None
            if not self.printer.is_shutdown():
                self.printer.lookup_object('gcode_move').reset_last_position()
        offset = (result['offset_x'], result['offset_y'])
        self.origin_offset = offset
        self.last_calibration = result
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.name, 'origin_offset', "%.3f, %.3f" % offset)
        gcmd.respond_info(
            "The nozzle cleaner is %.2fmm in X and %.2fmm in Y from where it"
            " should be (the nozzle was %.2fmm wide where it touched the wall,"
            " and the touches were up to %.2fmm apart). Run SAVE_CONFIG to"
            " keep this." % (offset + (2. * result['nozzle_radius'],
                                  result['spread'])))
    def _calibrate(self, touch, samples=None):
        toolhead = self._toolhead()
        speed = self.calibration_speed
        def move(x=None, y=None):
            hx, hy = self.head_position(x, y)
            toolhead.manual_move([hx, hy], speed)
            toolhead.wait_moves()
        # What a touch found, as a place of the nozzle from the origin
        def measure(axis, target, what):
            head = self.head_position(*((target, None) if axis == 'x'
                                        else (None, target)))
            idx = "xy".index(axis)
            res = touch.measure(axis, head[idx], samples)
            if res is None:
                raise self._error("The cleaner wasn't found: the nozzle didn't"
                                  " touch %s" % (what,))
            median, spread, contacts = res
            if spread > touch.max_spread:
                raise self._error(
                    "The cleaner wasn't found: the touches of %s were %.2fmm"
                    " apart (at most %.2fmm is allowed)"
                    % (what, spread, touch.max_spread))
            origin = self.get_origin()[idx]
            return (median + self.changer.applied_offset[idx] - origin,
                    spread)
        # A move in X across the line of the wall, behind its end: felt
        # by the load cell, and given up where something is met
        def cross(x):
            start = toolhead.get_position()
            contact = touch.touch('x', self.head_position(x, None)[0],
                                  speed=CALIBRATION_GUARD_SPEED,
                                  retreat=False)
            if contact is None:
                return
            toolhead.manual_move(start[:3], speed)
            toolhead.wait_moves()
            raise self._error(
                "The cleaner wasn't found: the end of the bin's wall is in the"
                " way. The cleaner is more than %.1fmm further back than it"
                " should be."
                % (PURGE_ENTRY_Y - PURGE_BACK_Y - NOZZLE_RADIUS_ESTIMATE,))
        def check_offset(value, axis):
            if abs(value) > CALIBRATION_TOLERANCE:
                raise self._error(
                    "The cleaner wasn't found: it seems to be %.2fmm in %s"
                    " from where it should be (at most %.1fmm is allowed)"
                    % (value, axis, CALIBRATION_TOLERANCE))
        # In front of the wall, down the lane that is clear of it: X
        # first, then Y
        move(x=WALL_ENTRY_X)
        move(y=WALL_TOUCH_Y)
        outer, outer_spread = measure('x', WALL_PROBE_MAX_X,
                                      "the outside of the wall")
        # Where the cleaner is by that touch alone, with the radius that
        # a nozzle is taken to have: good enough for the way around the
        # wall and for where the touch from inside has to end
        estimate = outer - (WALL_MIDDLE_X - .5 * WALL_THICKNESS
                            - NOZZLE_RADIUS_ESTIMATE)
        check_offset(estimate, "X")
        # Around the end of the wall to its other side: up the lane to
        # behind the tray, over to the lane of the V-groove, and down
        move(y=PURGE_ENTRY_Y)
        cross(estimate)
        move(y=WALL_TOUCH_Y)
        try:
            # (the middle of the nozzle never gets past that of the wall)
            inner, inner_spread = measure('x', WALL_MIDDLE_X + estimate,
                                          "the inside of the wall")
        finally:
            # Out of the bin again, whatever came of it
            if not self.printer.is_shutdown():
                move(y=PURGE_ENTRY_Y)
        middle = .5 * (outer + inner)
        radius = .5 * (inner - outer - WALL_THICKNESS)
        offset_x = middle - WALL_MIDDLE_X
        if radius > NOZZLE_RADIUS_MAX:
            raise self._error(
                "The cleaner wasn't found: the nozzle measured %.2fmm wide"
                " where it touched the wall (at most %.1fmm is allowed)."
                " Either there's plastic on the nozzle, or the wall is too"
                " high. Clean the nozzle and check the height of the cleaner."
                % (2. * radius, 2. * NOZZLE_RADIUS_MAX))
        if radius < NOZZLE_RADIUS_MIN:
            raise self._error(
                "The cleaner wasn't found: the nozzle measured %.2fmm wide"
                " where it touched the wall (at least %.1fmm is expected)."
                " Check the height of the cleaner."
                % (2. * radius, 2. * NOZZLE_RADIUS_MIN))
        check_offset(offset_x, "X")
        # The end of the wall, from behind: the middle of the nozzle
        # stops its radius short of it
        cross(middle)
        try:
            back, back_spread = measure('y', PURGE_PROBE_MIN_Y,
                                        "the end of the wall")
            offset_y = back - radius - PURGE_BACK_Y
            check_offset(offset_y, "Y")
        finally:
            # Aside, to the lane beside the bin, along the line that was
            # crossed on the way in - also when the end of the wall was
            # not where it may be: the nozzle is not left over the wall
            if not self.printer.is_shutdown():
                move(x=WALL_ENTRY_X)
        return {'offset_x': offset_x, 'offset_y': offset_y,
                'nozzle_radius': radius, 'wall_middle': middle,
                'spread': max(outer_spread, inner_spread, back_spread)}
    def get_status(self, eventtime):
        # Whether the nozzle is in the cleaner, which it leaves by G12 S91
        # only (as far as it is known where the head is)
        homed_axes = self._toolhead().get_status(eventtime)['homed_axes']
        in_cleaner = ('x' in homed_axes and 'y' in homed_axes
                      and self.is_in_cleaner())
        # What the nozzle in the head is set to for probing, if nothing was
        # done with it since: a pause has to know that (client.cfg)
        probing_temp = None
        if self.probing is not None and self.probing[0] == self.changer.tool:
            probing_temp = self.probing[1]
        return {'in_cleaner': in_cleaner, 'probing_temp': probing_temp,
                'origin': list(self.get_origin()),
                'origin_offset': list(self.origin_offset),
                'running': self.running,
                'sequence_counts': dict(self.sequence_counts),
                'last_calibration': self.last_calibration}

def load_config(config):
    return IndxNozzleCleaner(config)
