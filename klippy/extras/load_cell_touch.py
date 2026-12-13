# A touch of the nozzle from the side, felt by the load cell
#
# [load_cell_probe] moves the bed up until the nozzle meets it.  The
# same load cell feels a nozzle that meets something sideways (Prusa's
# firmware finds the wall of the nozzle cleaner of an INDX printer that
# way: indx_nozzle_cleaner_calibration.cpp).  This module is that move:
# along X or along Y, slowly, from where the head is towards a target,
# until the load cell triggers.
#
#   [load_cell_touch]
#
# The load cell does not rest at one reading - on the first printer it
# read 270 g less beside the cleaner than at the front left of the bed,
# and 60 g more after a touch than before it - so it is zeroed right
# before every touch, and only the change during the move counts.  There
# the reading stayed within 3 g on the way to the wall of the cleaner,
# and rose by 28 g and by 95 g in the two steps of 0.05 mm that followed.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import trigger_analog

AXES = ("x", "y")
NO_TRIGGER = "No trigger on"

class LoadCellTouch:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.name = config.get_name()
        self.probe = printer.load_object(config, 'load_cell_probe')
        # The defaults are Prusa's for its touches of the cleaner (80 g
        # where a probe of the bed takes 40: "so the firm tray edge is
        # not triggered prematurely on approach vibration", 3 mm/s, an
        # acceleration that does not jolt a load cell that was just
        # zeroed, half a second for the head to come to rest, five
        # touches that may differ by 0.4 mm with one left out at each
        # end)
        self.trigger_force = config.getfloat('trigger_force', 80., above=0.)
        self.speed = config.getfloat('speed', 3., above=0.)
        self.retreat_speed = config.getfloat('retreat_speed', 10., above=0.)
        self.accel = config.getfloat('accel', 500., above=0.)
        self.settle_time = config.getfloat('settle_time', 0.5, minval=0.)
        self.samples = config.getint('samples', 5, minval=1)
        self.max_spread = config.getfloat('max_spread', 0.4, above=0.)
        # An endstop for each axis, with the steppers that move along it
        # (both of them, on a corexy machine)
        ta = self.probe.get_trigger_analog()
        self.endstops = {axis: trigger_analog.TriggerAnalogEndstop(ta)
                         for axis in AXES}
        self.last_result = {}
        printer.register_event_handler('klippy:mcu_identify',
                                       self._handle_mcu_identify)
        gcode = printer.lookup_object('gcode')
        gcode.register_command("LOAD_CELL_TOUCH", self.cmd_LOAD_CELL_TOUCH,
                               desc=self.cmd_LOAD_CELL_TOUCH_help)
    def _handle_mcu_identify(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        for axis, endstop in self.endstops.items():
            for stepper in kin.get_steppers():
                if stepper.is_active_axis(axis):
                    endstop.add_stepper(stepper)
    def _error(self, msg):
        return self.printer.command_error(msg)
    # Whether there is something to touch with.  False only where the
    # sensor of the load cell says that there is not (an INDX head
    # without a nozzle); a load cell that can not be used for another
    # reason is for touch() to complain about.
    def has_tip(self):
        has_probe_tip = getattr(self.probe.get_sensor(), 'has_probe_tip',
                                None)
        return has_probe_tip is None or bool(has_probe_tip())
    # One touch: from where the head is, along 'axis' ("x" or "y") to
    # 'target' at most.  Returns where the head was when the load cell
    # triggered (the position on that axis), or None if nothing was met
    # on the way.  With 'retreat' the head goes back to where it
    # started; without, it stays where it stopped - against what it met.
    def touch(self, axis, target, speed=None, trigger_force=None,
              retreat=True):
        if axis not in AXES:
            raise self._error("A touch is along X or along Y")
        toolhead = self.printer.lookup_object('toolhead')
        curtime = self.printer.get_reactor().monotonic()
        homed = toolhead.get_status(curtime)['homed_axes']
        if 'x' not in homed or 'y' not in homed:
            raise self._error("Must home X and Y before a touch")
        if speed is None:
            speed = self.speed
        if trigger_force is None:
            trigger_force = self.trigger_force
        idx = AXES.index(axis)
        start = toolhead.get_position()
        if abs(target - start[idx]) < 0.01:
            raise self._error("The head is where the touch is to end")
        pos = list(start)
        pos[idx] = target
        gcode = self.printer.lookup_object('gcode')
        gcmd = gcode.create_gcode_command(
            "LOAD_CELL_TOUCH", "LOAD_CELL_TOUCH",
            {'TRIGGER_FORCE': "%.3f" % (trigger_force,)})
        max_accel = toolhead.get_max_velocity()[1]
        toolhead.set_max_velocities(None, min(max_accel, self.accel),
                                    None, None)
        contact = None
        try:
            # (the head at rest, then the zero of the load cell)
            toolhead.dwell(self.settle_time)
            try:
                epos = self.probe.touch_move(gcmd, pos, speed,
                                             self.endstops[axis])
                contact = epos[idx]
            except self.printer.command_error as e:
                if NO_TRIGGER not in str(e) or self.printer.is_shutdown():
                    raise
            if retreat:
                toolhead.manual_move(start[:3], self.retreat_speed)
                toolhead.wait_moves()
        finally:
            toolhead.set_max_velocities(None, max_accel, None, None)
        return contact
    # Several touches, each from where the head is now and back to it.
    # Returns (median, spread, contacts): the spread is that of the
    # contacts without the lowest and the highest one (of four or more).
    # None if a touch met nothing.
    def measure(self, axis, target, samples=None, speed=None,
                trigger_force=None):
        if samples is None:
            samples = self.samples
        contacts = []
        for i in range(samples):
            contact = self.touch(axis, target, speed, trigger_force)
            if contact is None:
                return None
            contacts.append(contact)
        ordered = sorted(contacts)
        median = ordered[len(ordered) // 2]
        if not len(ordered) % 2:
            median = .5 * (median + ordered[len(ordered) // 2 - 1])
        trimmed = ordered[1:-1] if len(ordered) >= 4 else ordered
        return median, trimmed[-1] - trimmed[0], contacts
    # How far the coordinates of g-code are from those of the tool head
    # on an axis (a tool offset, a G92): the command takes and gives
    # positions as G1 does
    def _gcode_offset(self, idx):
        toolhead = self.printer.lookup_object('toolhead')
        gcode_move = self.printer.lookup_object('gcode_move')
        gcode_pos = gcode_move.get_status()['gcode_position']
        return gcode_pos[idx] - toolhead.get_position()[idx]
    def get_status(self, eventtime):
        return {'last_result': self.last_result}
    cmd_LOAD_CELL_TOUCH_help = (
        "Move along X or Y until the nozzle meets something")
    def cmd_LOAD_CELL_TOUCH(self, gcmd):
        axis = gcmd.get('AXIS').lower()
        if axis not in AXES:
            raise gcmd.error("AXIS is X or Y")
        idx = AXES.index(axis)
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        offset = self._gcode_offset(idx)
        start = toolhead.get_position()[idx] + offset
        target = gcmd.get_float('TARGET', None)
        distance = gcmd.get_float('DISTANCE', None)
        if (target is None) == (distance is None):
            raise gcmd.error("Give TARGET (a position) or DISTANCE (from"
                             " here, with its sign)")
        if target is None:
            target = start + distance
        samples = gcmd.get_int('SAMPLES', 1, minval=1, maxval=20)
        speed = gcmd.get_float('SPEED', self.speed, above=0.)
        force = gcmd.get_float('TRIGGER_FORCE', self.trigger_force, above=0.)
        res = self.measure(axis, target - offset, samples, speed, force)
        if res is not None:
            res = (res[0] + offset, res[1], [c + offset for c in res[2]])
        name = axis.upper()
        if res is None:
            self.last_result = {'axis': axis, 'position': None,
                                'spread': 0., 'samples': samples}
            gcmd.respond_info("Nothing met the nozzle from %s%.3f to %s%.3f"
                              % (name, start, name, target))
            return
        median, spread, contacts = res
        self.last_result = {'axis': axis, 'position': median,
                            'spread': spread, 'samples': samples}
        logging.info("%s: along %s from %.3f: contacts %s", self.name, name,
                     start, ", ".join(["%.4f" % (c,) for c in contacts]))
        if samples == 1:
            gcmd.respond_info("touch: the nozzle met something at %s%.3f"
                              % (name, median))
        else:
            gcmd.respond_info(
                "touch: the nozzle met something at %s%.3f (%d touches,"
                " %.3fmm apart%s)" % (
                    name, median, samples, spread,
                    "" if spread <= self.max_spread else
                    " - more than the %.2fmm of max_spread"
                    % (self.max_spread,)))

def load_config(config):
    return LoadCellTouch(config)
