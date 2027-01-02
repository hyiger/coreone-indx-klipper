# G-code that a slicer writes for a Prusa Core One with INDX
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# A profile of PrusaSlicer for the printer - the printer's start, tool
# change and end g-code, and the g-code that its filament profiles
# bring - is written for Prusa's firmware.  Klipper answers what it
# does not know with "Unknown command" and goes on, and takes some of
# what it does know for something else: "M84 E" turns all motors off,
# "M190 R60" sets the bed to zero, "M106 P6 S255" is the print fan at
# full speed.  This has the commands of such a file that mean something
# here, and takes the ones that mean nothing without a word:
#
#   M572 S<K> [W<s>]   pressure advance (SET_PRESSURE_ADVANCE)
#   M906 P<0|1|2>      the current of the extruder motor: as configured,
#                      at least purge_current, at most flexible_current
#                      (CANCEL_PRINT sets it back to as configured)
#   M84/M18 [X] [Y] [Z] [E]   only the motors that are named
#   M190 R<t>          set the bed and wait, also for it to cool down
#   M106 P6 S<0-255>   the fan of the docks (M107 P6: off); it is turned
#                      off when the print is over
#   M106 P<n>          another fan that is not the print fan: not there
#   M555 X Y W H       the part of the bed that is printed on
#   G29 P1             BED_MESH_CALIBRATE (on that part, if it was given)
#   M600, M601         PAUSE
#   M201 X<a> Y<a>     a limit of the acceleration
#   M204 S<a>          the acceleration, up to that limit and up to the
#                      max_accel of the printer configuration
#
# And each print starts at a speed and a flow of 100 % (M220, M221): what
# somebody set on a screen for the one before it, or what that one's file
# set, is not for the next.  Nor is a pause at a layer that Mainsail was
# asked for and the print before it did not get to.
#
# coreone/slicer has a profile that needs less of this.
import logging
from . import soft_cancel

# Of Prusa's firmware, with nothing to do here: checks of its firmware
# (M862.2 and M862.3, of the printer, are [indx_model]'s), its chamber,
# drivers and limits, its print timer, and the calibration of the
# pressure advance that it has.  Some of it has a section of its own,
# which a printer may have or not (and
# CHAMBER_VENT and SHEET_CHECK, which the profile of coreone/slicer has,
# are two of them: indx_chamber_vent.py, sheets.py).
IGNORED = [
    'M862.1', 'M862.4', 'M862.5', 'M862.6',
    'M573', 'M574', 'M569', 'M591', 'M141', 'M191', 'M142', 'M147', 'M148',
    'M870', 'CHAMBER_VENT', 'SHEET_CHECK',
    'M75', 'M76', 'M77', 'M17', 'M900', 'M203', 'M205', 'M302', 'M486',
]
# G29 of the firmware's mesh leveling: all but P1 are steps of what
# BED_MESH_CALIBRATE does in one
BED_TEMP_TOLERANCE = 2.
# The fan of the docks in Prusa's firmware (M106 P6), and the least that
# it gets there when it is to run at all
DOCK_FAN = 6
DOCK_FAN_MIN = 0.09
DOCK_FAN_CHECK_TIME = 1.
# Mainsail's "pause at next layer" and "pause at layer": variables of the
# SET_PRINT_STATS_INFO macro of its mainsail.cfg, and what its CANCEL_PRINT
# sets them to (SET_PAUSE_NEXT_LAYER ENABLE=0, SET_PAUSE_AT_LAYER ENABLE=0
# LAYER=0)
LAYER_PAUSE_MACRO = "gcode_macro SET_PRINT_STATS_INFO"
LAYER_PAUSES = (('pause_next_layer', {'enable': False}),
                ('pause_at_layer', {'enable': False, 'layer': 0}))

class IndxGcode:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.gcode = self.printer.lookup_object('gcode')
        self.changer = self.printer.load_object(config, 'indx_toolchanger')
        self.printer.load_object(config, 'indx_model')
        self.purge_current = config.getfloat('purge_current', 0.65, above=0.)
        self.flexible_current = config.getfloat('flexible_current', 0.45,
                                                above=0.)
        # The fan of the docks: a [fan_generic] section.  Without the
        # option it is [fan_generic dock_fan], if there is one.
        self.reactor = self.printer.get_reactor()
        self.dock_fan = None
        self.dock_fan_in_print = False
        self.dock_fan_timer = None
        dock_fan = config.get('dock_fan', None)
        if dock_fan is not None:
            self.dock_fan = self.printer.load_object(
                config, 'fan_generic ' + dock_fan)
        # The part of the bed that M555 named (x0, y0, x1, y1)
        self.print_area = None
        self.e_currents = None
        # The profile of M906 P that the extruder motor has (0: none)
        self.e_profile = 0
        # Accelerations: the firmware has a limit (M201) and what a print
        # asks for (M204), a slicer sets both, and Klipper's M204 is the
        # acceleration whatever the configuration says.  Here a print
        # gets what it asks for up to the limit, and never more than the
        # max_accel that the configuration has.
        self.config_accel = None
        self.accel_limit = self.accel_asked = None
        self.prev = {}
        self.ignored = {}
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self._watch_prints()
    # Speed, flow and the Z offset are those of one print (as in Prusa's
    # firmware, which sets the "Live adjust Z" of a printer with a load
    # cell back before every print).  They are set back when it is over,
    # and before the first line of the next one: when its file is loaded,
    # or when its host says that it begins (HOST_PRINT).  Never after that,
    # a file may set its own.
    def _watch_prints(self):
        for event, func in (
                ("virtual_sdcard:reset_file", self._handle_reset_file),
                ("indx_toolchanger:host_print", self._handle_host_print),
                ("indx_toolchanger:job", self._handle_job)):
            self.printer.register_event_handler(event, func)
    # (a host that hands its print to a file has begun it already)
    def _handle_reset_file(self):
        # (nor is the text on the display one of this print: what a load
        # that failed or a print that was canceled has left there)
        display = self.printer.lookup_object('display_status', None)
        if display is not None:
            display.message = None
        if self.changer.current_job(fresh=False)[1] != "host":
            self._reset_adjustments()
    # (a print of a host that is only seen by its moves has sent what it
    # wants by then: that one starts with what the one before it left when
    # it ended)
    def _handle_host_print(self, state, marked=False):
        if ((marked or state == "end")
            and self.changer.current_job(fresh=False)[1] != "file"):
            self._reset_adjustments()
    # The print is over.  (The job of a host also ends when a file takes
    # its print over, which is seen once the file prints: that is the same
    # print, and no end.  At the end of a host's own print
    # _handle_host_print sets the adjustments back.)
    def _handle_job(self, number, source, state, prev_state):
        if state != "none":
            return
        if source == "file":
            self._reset_adjustments()
        if source == "file" or self.changer.from_host is None:
            self._reset_layer_pauses()
    # (and the area that G29 probes, M555)
    def _reset_adjustments(self):
        self.print_area = None
        self._reset_factors()
        self._reset_z_offset()
    # (nothing moves: only what the height is called.  A printer with
    # [sheets] keeps an offset for the sheet that is on it)
    def _reset_z_offset(self):
        eventtime = self.reactor.monotonic()
        gcode_move = self.printer.lookup_object('gcode_move')
        offset = gcode_move.get_status(eventtime)['homing_origin'][2]
        sheets = self.printer.lookup_object('sheets', None)
        own = 0. if sheets is None else sheets.get_status(eventtime)['offset']
        if abs(offset - own) < .00005:
            return
        cmd, value = 'SET_GCODE_OFFSET', "%.4f" % (own,)
        gcode_move.cmd_SET_GCODE_OFFSET(self.gcode.create_gcode_command(
            cmd, cmd + " Z=" + value, {'Z': value}))
        self.gcode.respond_info(
            "The Z offset is back at %s for the next print (it was %.3f mm)"
            % ("0" if not own else "%.3f mm, that of the build sheet,"
               % (own,), offset))
    def _reset_factors(self):
        gcode_move = self.printer.lookup_object('gcode_move')
        status = gcode_move.get_status(self.reactor.monotonic())
        speed, flow = status['speed_factor'], status['extrude_factor']
        if abs(speed - 1.) < .0001 and abs(flow - 1.) < .0001:
            return
        for cmd, func in (('M220', gcode_move.cmd_M220),
                          ('M221', gcode_move.cmd_M221)):
            func(self.gcode.create_gcode_command(cmd, cmd + " S100",
                                                 {'S': "100"}))
        self.gcode.respond_info(
            "Speed and flow are back at 100%% for the next print (they were"
            " %.0f%% and %.0f%%)" % (speed * 100., flow * 100.))
    # A pause at a layer that Mainsail was asked for is for the print that
    # runs then.  Mainsail clears it when it has paused that print and when
    # the print is cancelled, but not at a normal end: left set, one that
    # the print did not get to would pause the next print, "at next layer"
    # at its first line, before it homes or heats.  So it goes with its
    # print, however that ends, on a printer that has Mainsail's macros.
    # Only then, and not when the next print is loaded: what is set before
    # a print starts is for that print.  (The print is over here once the
    # tool changer has seen that, at its next look at the job: at most 5 s
    # after the end, its LOST_TOOL_CHECK_TIME.  One that is set in between
    # goes with the print as well.  No rule for that: INDX.md says so.)
    def _reset_layer_pauses(self):
        macro = self.printer.lookup_object(LAYER_PAUSE_MACRO, None)
        if macro is None:
            return
        status = macro.get_status(self.reactor.monotonic())
        cmd, cleared = 'SET_GCODE_VARIABLE', False
        for name, off in LAYER_PAUSES:
            pause = status.get(name)
            # (a macro of that name may be somebody's own)
            if not isinstance(pause, dict) or not pause.get('enable'):
                continue
            macro.cmd_SET_GCODE_VARIABLE(self.gcode.create_gcode_command(
                cmd, cmd, {'VARIABLE': name,
                           'VALUE': repr(dict(pause, **off))}))
            cleared = True
        if cleared:
            self.gcode.respond_info(
                "The print is over, so the layer pause that it didn't reach"
                " (SET_PAUSE_NEXT_LAYER, SET_PAUSE_AT_LAYER) was cleared")
    # Other sections have their commands by the time klippy connects:
    # what is there is kept (or wrapped), what is not is added
    def _handle_connect(self):
        for cmd in IGNORED:
            self._register(cmd, self.cmd_ignored)
        self._register('M572', self.cmd_M572)
        self._register('M906', self.cmd_M906)
        self._register('M555', self.cmd_M555)
        self._register('G29', self.cmd_G29)
        self._register('M600', self.cmd_pause)
        self._register('M601', self.cmd_pause)
        self._register('M201', self.cmd_M201)
        toolhead = self.printer.lookup_object('toolhead')
        self.config_accel = toolhead.get_max_velocity()[1]
        self._wrap('M204', self.cmd_M204)
        self._wrap('M84', self.cmd_M84)
        self._wrap('M18', self.cmd_M84)
        self._wrap('M190', self.cmd_M190)
        self._wrap('CANCEL_PRINT', self.cmd_CANCEL_PRINT)
        if self.dock_fan is None:
            self.dock_fan = self.printer.lookup_object(
                'fan_generic dock_fan', None)
        if self.dock_fan is not None:
            self.dock_fan_timer = self.reactor.register_timer(
                self._check_dock_fan)
        for cmd, func in (('M106', self.cmd_M106), ('M107', self.cmd_M107)):
            if self._has_command(cmd):
                self._wrap(cmd, func)
            elif self.dock_fan is not None:
                # (a printer without [fan] has no M106 to wrap)
                self.gcode.register_command(cmd, func)
    def _has_command(self, cmd):
        return cmd in self.gcode.ready_gcode_handlers
    def _register(self, cmd, func):
        if not self._has_command(cmd):
            self.gcode.register_command(cmd, func)
    def _wrap(self, cmd, func):
        if not self._has_command(cmd):
            return
        self.prev[cmd] = self.gcode.register_command(cmd, None)
        self.gcode.register_command(cmd, func)
    def _run(self, script):
        self.gcode.run_script_from_command(script)
    def cmd_ignored(self, gcmd):
        cmd = gcmd.get_command()
        self.ignored[cmd] = self.ignored.get(cmd, 0) + 1
    def cmd_M572(self, gcmd):
        advance = gcmd.get_float('S', None, minval=0.)
        if advance is None:
            return
        script = "SET_PRESSURE_ADVANCE ADVANCE=%.6f" % (advance,)
        smooth_time = gcmd.get_float('W', None, minval=0.)
        if smooth_time is not None:
            script += " SMOOTH_TIME=%.6f" % (smooth_time,)
        self._run(script)
    # M906 P: Prusa's "motor current profile" (1 for a purge, 2 for a
    # flexible filament).  Without P it sets currents in mA, which is
    # the business of the driver's config section here.
    def cmd_M906(self, gcmd):
        profile = gcmd.get_int('P', None, minval=0, maxval=2)
        if profile is None:
            return
        changer = self.changer
        if self.e_currents is None:
            self.e_currents = changer._get_currents(
                [changer.e_stepper.get_name()])
        currents = self.e_currents
        if not currents:
            # (a motor without a driver that can be told)
            return
        changer.toolhead.wait_moves()
        orig = max([current for helper, current in currents.values()])
        if profile == 1:
            changer._set_currents(currents, max(orig, self.purge_current))
        elif profile == 2:
            changer._set_currents(currents, min(orig, self.flexible_current))
        else:
            changer._set_currents(currents)
        self.e_profile = profile
    # The current of a profile ends with its print, also with one that
    # is cancelled or stops with an error (on_error_gcode: CANCEL_PRINT)
    # before its M906 P0.  A driver that can not be told does not stop
    # the cancel.
    def cmd_CANCEL_PRINT(self, gcmd):
        if self.e_profile:
            try:
                self.changer._set_currents(self.e_currents)
                self.e_profile = 0
            except Exception:
                logging.exception("%s: extruder current", self.name)
                gcmd.respond_info(
                    "Couldn't restore the extruder motor current (see the"
                    " log). Run M906 P0 to restore it")
        self.prev['CANCEL_PRINT'](gcmd)
    # M84 with axes turns those motors off, not all of them.  (X or Y
    # is both motors of a CoreXY printer.)  An axis whose motor is off
    # is not homed any more; the extruder has no home to lose.
    def cmd_M84(self, gcmd):
        axes = [axis for axis in "XYZE" if gcmd.get(axis, None) is not None]
        if not axes:
            self.prev[gcmd.get_command()](gcmd)
            return
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        kin = toolhead.get_kinematics()
        names, clear = [], ""
        if 'X' in axes or 'Y' in axes:
            names += ['stepper_x', 'stepper_y']
            clear += "xy"
        if 'Z' in axes:
            names += [s.get_name() for s in kin.get_steppers()
                      if s.get_name().startswith('stepper_z')]
            clear += "z"
        if 'E' in axes:
            names.append(self.changer.e_stepper.get_name())
        stepper_enable = self.printer.lookup_object('stepper_enable')
        toolhead.dwell(0.100)
        stepper_enable.set_motors_enable(names, False)
        toolhead.dwell(0.100)
        if clear:
            kin.clear_homing_state(clear)
    # M190 R waits for the bed to cool down as well (S: only to heat up)
    def cmd_M190(self, gcmd):
        temp = gcmd.get_float('R', None, minval=0.)
        if temp is None or gcmd.get_float('S', None) is not None:
            self.prev['M190'](gcmd)
            return
        self._run("M140 S%.1f" % (temp,))
        if not temp or self.printer.get_start_args().get('debugoutput'):
            return
        # (no TEMPERATURE_WAIT: that knows nothing of a bed that is turned
        # off meanwhile, as in a chamber that is too hot - and the print
        # can only be stopped once this is over)
        heater = self.printer.lookup_object('heater_bed').heater
        pheaters = self.printer.lookup_object('heaters')
        toolhead = self.printer.lookup_object('toolhead')
        eventtime = self.reactor.monotonic()
        while not self.printer.is_shutdown():
            soft_cancel.check_abort(self.printer)
            cur, target = heater.get_temp(eventtime)
            if abs(cur - temp) <= BED_TEMP_TOLERANCE or not target:
                return
            toolhead.get_last_move_time()
            gcmd.respond_raw(pheaters._get_temp(eventtime))
            eventtime = self.reactor.pause(eventtime + 1.)
    # M106 P<n> is another fan than the print fan in Prusa's firmware.
    # 6 is the fan of the docks; the others are not in reach here.
    # (In a print: of a file, or of a host, which print_stats does not
    # know of.  A pause of klippy without either is none.)
    def _in_print(self, fresh=True):
        return self.changer.current_job(fresh)[2] != "none"
    def _set_dock_fan(self, value):
        if value:
            value = max(DOCK_FAN_MIN, min(1., value))
        self.dock_fan.fan.set_speed_from_command(value)
        # Prusa's firmware stops this fan when a print is over, whatever
        # the end g-code of the file says (and a print that is cancelled
        # does not get to its end g-code)
        now = self.reactor.monotonic()
        self.dock_fan_in_print = bool(value) and self._in_print()
        if self.dock_fan_in_print:
            self.reactor.update_timer(self.dock_fan_timer,
                                      now + DOCK_FAN_CHECK_TIME)
    def _check_dock_fan(self, eventtime):
        if not self.dock_fan_in_print:
            return self.reactor.NEVER
        if self._in_print(fresh=False):
            return eventtime + DOCK_FAN_CHECK_TIME
        self.dock_fan_in_print = False
        self.dock_fan.fan.set_speed(0.)
        return self.reactor.NEVER
    def _other_fan(self, gcmd, off):
        fan = gcmd.get_int('P', 0, minval=0)
        if fan == DOCK_FAN and self.dock_fan is not None:
            if off:
                self._set_dock_fan(0.)
            elif gcmd.get('R', None) is None:
                # (R: "as the firmware sees fit", which it does not do
                # for this fan)
                self._set_dock_fan(gcmd.get_float('S', 255., minval=0.)
                                   / 255.)
        return fan
    def _print_fan(self, gcmd, off):
        cmd = gcmd.get_command()
        if cmd in self.prev:
            self.prev[cmd](gcmd)
        elif not off:
            # As klippy answers what it does not have (to turn a fan off
            # that is not there is nothing to speak of)
            gcmd.respond_info('Unknown command:"%s"' % (cmd,))
    def cmd_M106(self, gcmd):
        if not self._other_fan(gcmd, False):
            self._print_fan(gcmd, not gcmd.get_float('S', 1.))
    def cmd_M107(self, gcmd):
        if not self._other_fan(gcmd, True):
            self._print_fan(gcmd, True)
    def _apply_accel(self):
        accel = self.accel_asked
        if accel is None:
            accel = self.config_accel
        if self.accel_limit is not None:
            accel = min(accel, self.accel_limit)
        accel = min(accel, self.config_accel)
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.set_max_velocities(None, accel, None, None)
    def cmd_M201(self, gcmd):
        limits = [gcmd.get_float(axis, None, above=0.) for axis in "XY"]
        limits = [limit for limit in limits if limit is not None]
        if not limits:
            return
        self.accel_limit = min(limits)
        self._apply_accel()
    def cmd_M204(self, gcmd):
        accel = gcmd.get_float('S', None, above=0.)
        if accel is None:
            # (as Klipper's own: the lower one of P and T)
            p = gcmd.get_float('P', None, above=0.)
            t = gcmd.get_float('T', None, above=0.)
            if p is None or t is None:
                self.prev['M204'](gcmd)
                return
            accel = min(p, t)
        self.accel_asked = accel
        self._apply_accel()
    def cmd_M555(self, gcmd):
        x, y = gcmd.get_float('X', None), gcmd.get_float('Y', None)
        w, h = gcmd.get_float('W', None), gcmd.get_float('H', None)
        if None in (x, y, w, h) or w <= 0. or h <= 0.:
            self.print_area = None
            return
        self.print_area = (x, y, x + w, y + h)
    def cmd_G29(self, gcmd):
        phase = gcmd.get_float('P', None, minval=0.)
        if phase is not None and 1. < phase < 2.:
            # (there are P3.2 and P3.13, but P1 has no parts)
            raise gcmd.error("G29 P%s: there is no such phase"
                             % (gcmd.get('P'),))
        if phase != 1.:
            # (waiting for the frame, filling in and switching on)
            return
        script = "BED_MESH_CALIBRATE"
        bed_mesh = self.printer.lookup_object('bed_mesh', None)
        if self.print_area is not None and bed_mesh is not None:
            # No further than the mesh of the configuration goes
            bmc = bed_mesh.bmc
            low, high = bmc.fit_area(
                self.print_area[:2], self.print_area[2:],
                (bmc.orig_config['x_count'], bmc.orig_config['y_count']))
            script += (" MESH_MIN=%.2f,%.2f MESH_MAX=%.2f,%.2f"
                       % tuple(low + high))
        self._run(script)
    def cmd_pause(self, gcmd):
        if self.printer.lookup_object('pause_resume', None) is None:
            raise gcmd.error("%s: there is no [pause_resume]"
                             % (gcmd.get_command(),))
        self._run("PAUSE")
    def get_status(self, eventtime):
        return {'print_area': self.print_area, 'ignored': self.ignored,
                'accel_limit': self.accel_limit}

def load_config(config):
    return IndxGcode(config)
