# The vent of the chamber of a Prusa Core One, moved with an INDX tool
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The vent grille of a Core One is opened and closed with a lever.  With
# an INDX it is the tube of the fourth tool, T3, that moves it: the head
# picks that tool, makes a few moves between its dock - which has to be
# empty for them - and the next one, and puts the tool away again.  The
# moves and the rule are those of Prusa's firmware
# (src/marlin_stubs/feature/automatic_chamber_vents, Chamber::
# manage_ventilation_state):
#   - a print of filaments that want a chamber of 45C at most (PLA,
#     PETG, TPU) has the vent open, one with a filament that wants a
#     warmer one (ASA, ABS, PC, PA, PP) has it closed;
#   - after a print a vent that is open is closed;
#   - where the vent is is not known after a start: the first print sets
#     it whatever it was.
#
#   [indx_chamber_vent]
#   #control: automatic
#   #tool: 3
#   #lever_offset: 0, 0
#   #max_open_temp: 45
#   #close_after_print: True
#   #speed: 60
#   #accel: 1000
#   #approach_speed: 130
#   #open_path: / #close_path: (see DEFAULT_OPEN_PATH)
#
#   M870 O | C                    open or close the vent
#   CHAMBER_VENT PRINT=<filaments>   for a print of these (PLA,PETG)
#   CHAMBER_VENT PRINT_END=1      after a print
#   CHAMBER_VENT STATE=<open|closed>  it was moved by hand: no motion
#   CHAMBER_VENT [CONTROL=<automatic|manual|off>]   say how it stands
#
# control: "manual" asks for the vent to be moved by hand where
# "automatic" moves it, "off" does nothing with PRINT and PRINT_END.
# M870 moves the lever with all three.
#
# The positions are the head's, and fixed in the printer as the lever is.
# lever_offset moves all of them, for a lever that is not quite there.
import logging

# The head's way past the lever (x, y).  It begins and ends in front of
# the docks; the first place is gone to at approach_speed
DEFAULT_OPEN_PATH = ((123., 0.), (123., -7.), (120., -7.5), (115., -7.5),
                     (117., -7.5), (117., 0.))
DEFAULT_CLOSE_PATH = ((108., 0.), (108., -11.5), (117., -11.5),
                      (115., -11.5), (115., 0.))
CONTROLS = ('automatic', 'manual', 'off')
STATES = ('open', 'closed')

class IndxChamberVent:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.name = config.get_name()
        self.changer = self.printer.load_object(config, 'indx_toolchanger')
        self.control = config.getchoice('control', list(CONTROLS),
                                        'automatic')
        last_tool = self.changer.tool_count - 1
        self.tool = config.getint('tool', 3, minval=0, maxval=last_tool)
        # (a default is not held against the limits)
        if self.tool > last_tool:
            raise config.error(
                "[%s] moves the vent's lever with tool %d unless 'tool' names"
                " another one, and this printer's last tool is %d ('tools' in"
                " [indx_toolchanger])" % (self.name, self.tool, last_tool))
        self.speed = config.getfloat('speed', 60., above=0.)
        self.accel = config.getfloat('accel', 1000., above=0.)
        self.approach_speed = config.getfloat('approach_speed', 130.,
                                              above=0.)
        self.max_open_temp = config.getfloat('max_open_temp', 45.)
        self.close_after_print = config.getboolean('close_after_print', True)
        offset = config.getfloatlist('lever_offset', (0., 0.), count=2)
        self.paths = {}
        for state, option, default in (
                ('open', 'open_path', DEFAULT_OPEN_PATH),
                ('closed', 'close_path', DEFAULT_CLOSE_PATH)):
            path = config.getlists(option, default, seps=(',', '\n'),
                                   count=2, parser=float)
            if len(path) < 2:
                raise config.error("%s: %s isn't a valid path"
                                   % (self.name, option))
            # It begins and ends in front of the docks
            safe_y = min(path[0][1], path[-1][1])
            if safe_y < max([p[1] for p in path]):
                raise config.error(
                    "%s: %s must begin and end in front of the docks"
                    % (self.name, option))
            self.paths[state] = [(x + offset[0], y + offset[1])
                                 for x, y in path]
        self.toolhead = None
        # Where the vent is (None: not known)
        self.state = None
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self.gcode.register_command("M870", self.cmd_M870,
                                    desc=self.cmd_M870_help)
        self.gcode.register_command("CHAMBER_VENT", self.cmd_CHAMBER_VENT,
                                    desc=self.cmd_CHAMBER_VENT_help)
    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        ranges = [rail.get_range()
                  for rail in self.toolhead.get_kinematics().rails[:2]]
        for path in self.paths.values():
            for pos in path:
                if not all([low <= p <= high
                            for p, (low, high) in zip(pos, ranges)]):
                    raise self.printer.config_error(
                        "%s: the path to the lever leaves the printer's travel"
                        " range at %.1f, %.1f" % ((self.name,) + pos))

    # Moving the lever
    def _move(self, x, y, speed):
        self.toolhead.manual_move([x, y], speed)
    def _pass_lever(self, state):
        path = self.paths[state]
        toolhead = self.toolhead
        # (the head is in front of the dock of the tool: first out to the
        # line of the way, then along the docks)
        pos = toolhead.get_position()
        if pos[1] < path[0][1]:
            self._move(None, path[0][1], self.approach_speed)
        self._move(path[0][0], path[0][1], self.approach_speed)
        # Whatever the print has set the acceleration to
        accel = toolhead.get_max_velocity()[1]
        toolhead.set_max_velocities(None, min(accel, self.accel), None, None)
        try:
            for x, y in path[1:]:
                self._move(x, y, self.speed)
        finally:
            toolhead.set_max_velocities(None, accel, None, None)
        toolhead.wait_moves()
    def move_vent(self, state):
        changer, toolhead = self.changer, self.toolhead
        changer._check_usable()
        dock = changer._get_dock(self.tool)
        toolhead.wait_moves()
        changer._ensure_xy_homed()
        previous = changer.tool
        # Back to where the head was - as after a tool change, and not
        # into the waste bin
        start = None
        if previous is not None:
            cleaner = self.printer.lookup_object('indx_nozzle_cleaner', None)
            if cleaner is None or not cleaner.blocks_way(dock[0]):
                start = toolhead.get_position()
        z_homed = 'z' in changer._homed_axes()
        start_z = toolhead.get_position()[2]
        logging.info("%s: %s, with tool %d (in the head: %s)", self.name,
                     state, self.tool, previous)
        self.state = None
        try:
            if previous == self.tool:
                if z_homed:
                    kin_status = toolhead.get_kinematics().get_status(
                        self.reactor.monotonic())
                    lift_z = min(start_z + changer.z_hop,
                                 kin_status['axis_maximum'][2])
                    if lift_z > start_z:
                        toolhead.manual_move([None, None, lift_z],
                                             changer.z_hop_speed)
                changer._goto_dock_front(dock)
            else:
                changer._change_tool(self.tool, xy_return=False,
                                     z_return=False)
            # (its dock is empty now: the head passes in front of it)
            self._pass_lever(state)
            self.state = state
            if previous != self.tool:
                changer._change_tool(previous, xy_return=False, lift=False,
                                     z_return=False)
            if start is not None:
                self._move(start[0], start[1], changer.travel_speed)
            if z_homed:
                toolhead.manual_move([None, None, start_z],
                                     changer.z_hop_speed)
            toolhead.wait_moves()
        finally:
            changer._reset_gcode_position()

    # What a print wants (Chamber::manage_ventilation_state)
    def _wanted_state(self, types):
        filaments = self.printer.lookup_object('filaments', None)
        if filaments is None:
            return None, None
        temps = []
        for name in types:
            if not filaments.known(name):
                continue
            temp = filaments.params(name)['chamber_target']
            if temp is not None:
                temps.append(temp)
        if not temps:
            # Nothing is known of them: the vent stays as it is
            return None, None
        return ('closed' if max(temps) > self.max_open_temp else 'open',
                max(temps))
    def _start_print(self, gcmd, types, state, temp):
        if state is None or state == self.state or self.control == 'off':
            return
        if self.control == 'manual':
            gcmd.respond_info(
                "The chamber vent should be %s for this print (%s: chamber at"
                " %.0fC)" % (state, ", ".join(types), temp))
            # (asked for once, as Prusa's firmware does)
            self.state = state
            return
        self.move_vent(state)
    def _end_print(self, gcmd):
        if (self.control != 'automatic' or not self.close_after_print
            or self.state != 'open'):
            return
        # (no error: this is one of the last steps of a print, and the
        # others are to run)
        waits = self.changer.get_hands_on()
        if waits is not None:
            gcmd.respond_info("The chamber vent stays open: %s. Run M870 C to"
                              " close it." % (waits,))
            return
        self.move_vent('closed')

    # Commands
    cmd_M870_help = "Open (O) or close (C) the chamber vent"
    def cmd_M870(self, gcmd):
        params = gcmd.get_command_parameters()
        if 'O' in params and 'C' in params:
            raise gcmd.error("M870 takes either O or C, not both")
        if 'O' not in params and 'C' not in params:
            return
        waits = self.changer.get_hands_on()
        if waits is not None:
            raise gcmd.error("M870: %s." % (waits,))
        self.move_vent('open' if 'O' in params else 'closed')
    cmd_CHAMBER_VENT_help = (
        "Set the chamber vent for a print, or report its status")
    def cmd_CHAMBER_VENT(self, gcmd):
        control = gcmd.get('CONTROL', self.control).lower()
        if control not in CONTROLS:
            raise gcmd.error("CONTROL must be one of %s"
                             % (", ".join(CONTROLS),))
        state = gcmd.get('STATE', None)
        if state is None:
            state = self.state
        elif state.lower() in STATES:
            state = state.lower()
        else:
            raise gcmd.error("STATE must be one of %s" % (", ".join(STATES),))
        types = gcmd.get('PRINT', None)
        print_end = gcmd.get_int('PRINT_END', 0)
        if types is not None:
            # (each once)
            types = list(dict.fromkeys(
                [t.strip().upper() for t in types.split(',') if t.strip()]))
            wanted, temp = self._wanted_state(types)
            waits = self.changer.get_hands_on()
            if (waits is not None and control == 'automatic'
                and wanted not in (None, state)):
                raise gcmd.error("CHAMBER_VENT: %s." % (waits,))
        # (all of it is right, and it may be done: only now is anything
        # changed)
        self.control, self.state = control, state
        if types is not None:
            self._start_print(gcmd, types, wanted, temp)
            return
        if print_end:
            self._end_print(gcmd)
            return
        gcmd.respond_info(
            "chamber vent: %s, control: %s"
            % ("unknown" if self.state is None else self.state,
               self.control))
    def get_status(self, eventtime):
        return {'state': 'unknown' if self.state is None else self.state,
                'control': self.control, 'tool': self.tool}

def load_config(config):
    return IndxChamberVent(config)
