# Run user defined actions in place of a normal G28 homing command
#
# Copyright (C) 2018  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.

class HomingOverride:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.start_pos = [config.getfloat('set_position_' + a, None)
                          for a in 'xyz']
        self.axes = config.get('axes', 'XYZ').upper()
        gcode_macro = self.printer.load_object(config, 'gcode_macro')
        self.template = gcode_macro.load_template(config, 'gcode')
        self.in_script = False
        # The axes that the script took for homed without a home of them
        # (SET_KINEMATIC_POSITION, to get Z out of the way before X and Y
        # home)
        self.made_up = set()
        # The axes that were homed while the script ran (0 to 2)
        self.homed = set()
        for event in ("homing:home_rails_end", "homing:home_via_probe_end"):
            self.printer.register_event_handler(event, self._handle_home_end)
        self.printer.register_event_handler("force_move:set_homed",
                                            self._handle_set_homed)
        self.printer.load_object(config, 'homing')
        self.gcode = self.printer.lookup_object('gcode')
        self.prev_G28 = self.gcode.register_command("G28", None)
        self.gcode.register_command("G28", self.cmd_G28)
    def _get_kin_homed(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        eventtime = self.printer.get_reactor().monotonic()
        return kin, kin.get_status(eventtime)['homed_axes']
    def _handle_set_homed(self, set_homed, clear_homed):
        if self.in_script:
            homed = self._get_kin_homed()[1]
            self.made_up.update([a for a in set_homed if a not in homed])
            self.made_up.difference_update(clear_homed)
    def _handle_home_end(self, homing_state, rails):
        self.homed.update(homing_state.get_axes())
    def cmd_G28(self, gcmd):
        if self.in_script:
            # Was called recursively - invoke the real G28 command
            self.prev_G28(gcmd)
            axes = [a for a in 'xyz' if gcmd.get(a.upper(), None) is not None]
            self.made_up.difference_update(axes or 'xyz')
            return

        # if no axis is given as parameter we assume the override
        no_axis = True
        for axis in 'XYZ':
            if gcmd.get(axis, None) is not None:
                no_axis = False
                break

        if no_axis:
            override = True
        else:
            # check if we home an axis which needs the override
            override = False
            for axis in self.axes:
                if gcmd.get(axis, None) is not None:
                    override = True

        if not override:
            self.prev_G28(gcmd)
            return

        # Calculate forced position (if configured)
        toolhead = self.printer.lookup_object('toolhead')
        pos = toolhead.get_position()
        homing_axes = ""
        for axis, loc in enumerate(self.start_pos):
            if loc is not None:
                pos[axis] = loc
                homing_axes += "xyz"[axis]
        toolhead.set_position(pos, homing_axes=homing_axes)
        # Perform homing
        context = self.template.create_template_context()
        context['params'] = gcmd.get_command_parameters()
        context['rawparams'] = gcmd.get_raw_command_parameters()
        self.made_up.clear()
        self.homed.clear()
        # The script moves by the machine, whatever an old G92 or the X
        # and Y of a SET_GCODE_OFFSET have called its places (an axis
        # that is homed loses the G92 name, as it does without an
        # override; the others have it back after the script, and all
        # have the offset back)
        gcode_move = self.printer.lookup_object('gcode_move')
        names = gcode_move.suspend_names()
        asked = [i for i, a in enumerate('XYZ')
                 if no_axis or gcmd.get(a, None) is not None]
        try:
            self.in_script = True
            self.template.run_gcode_from_command(context)
        except self.printer.command_error:
            # The script did not get to where it takes back what it made
            # up.  What comes next (a print that is cancelled, and moves
            # the bed down) is not to go by it.
            kin, homed = self._get_kin_homed()
            kin.clear_homing_state("".join([a for a in homed
                                            if a in self.made_up]))
            raise
        finally:
            self.in_script = False
            gcode_move.restore_names(names, [
                i for i in range(3) if i not in asked and i not in self.homed])

def load_config(config):
    return HomingOverride(config)
