# The nozzle of each tool of a printer with an INDX head
#
# A tool is a nozzle, and nozzles differ: in diameter, in whether they
# are made for a high flow, in whether they stand an abrasive filament.
# Klipper has one nozzle_diameter, in [extruder].  This keeps what each
# tool has (SET_NOZZLE, kept over restarts with [save_variables]), holds
# the nozzles that a g-code file was sliced for against it (M862.1, as
# Prusa's start g-code sends it for every tool of a print, and later
# against the tool that a spool join gives one of them to), and knows
# which tools have offsets that were measured with another nozzle than
# the one they have now.
#
#   [indx_nozzles]
#   #diameter: 0.4       # of a tool that nobody has told (default: the
#   #                    # nozzle_diameter of [extruder])
#   #high_flow: False
#   #hardened: False
#   #check: error        # a file that was sliced for another nozzle than
#   #                    # the tool has: error, warn or off
#   #stale_offsets: warn # a file that uses a tool whose nozzle was changed
#   #                    # since its offsets were measured: error, warn, off
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math

DIAMETER_TOLERANCE = 0.001
# Offsets that differ by less are the same (the configuration keeps
# three decimals)
OFFSET_TOLERANCE = 0.0006
ACTIONS = {'error': 'error', 'warn': 'warn', 'off': 'off'}

class Nozzle:
    def __init__(self, diameter, high_flow, hardened):
        self.diameter = diameter
        self.high_flow = high_flow
        self.hardened = hardened
    def describe(self):
        words = ["%.2f mm" % (self.diameter,)]
        if self.high_flow:
            words.append("high flow")
        if self.hardened:
            words.append("hardened")
        return ", ".join(words)
    def get_status(self):
        return {'diameter': self.diameter, 'high_flow': self.high_flow,
                'hardened': self.hardened}

# How one axis of X and Y that was set by hand since the nozzle was
# changed is kept (see _var)
VOUCHED_XY = {2: 'X', 3: 'Y'}

class IndxNozzles:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.name = config.get_name()
        self.gcode = printer.lookup_object('gcode')
        self.changer = printer.load_object(config, 'indx_toolchanger')
        default_diameter = config.getsection('extruder').getfloat(
            'nozzle_diameter', 0.4, above=0., note_valid=False)
        self.default = (
            config.getfloat('diameter', default_diameter, above=0.),
            config.getboolean('high_flow', False),
            config.getboolean('hardened', False))
        self.check = config.getchoice('check', ACTIONS, 'error')
        self.stale_check = config.getchoice('stale_offsets', ACTIONS, 'warn')
        count = self.changer.tool_count
        self.nozzles = [Nozzle(*self.default) for i in range(count)]
        # A nozzle that was put in since the offsets of its tool were
        # measured (in X and Y, and in Z: they can be measured apart),
        # and the offsets that the tool had when they were last measured
        # (None: not known).  Measured offsets only last with a
        # SAVE_CONFIG: after a restart without one a tool has the
        # offsets of before again, and that is how it shows.
        self.changed_xy = [False] * count
        self.changed_z = [False] * count
        self.measured = [None] * count
        # The axes that were set by hand since the nozzle was changed
        self.vouched = [set() for i in range(count)]
        self.told = [False] * count
        # What the print asks of the nozzle of each of its tools (M862.1
        # T<n>, by the tool of the file): (diameter or None, high flow,
        # abrasive).  A spool join holds the tool that takes over
        # against it.  It is that of one print, of a file or of a host:
        # the next one starts with nothing (#265, #308).  Only a file
        # that a host hands its print to (HOST_PRINT, M23, M24) keeps
        # what the host asked before.
        self.required = {}
        self.host_printing = False
        self.save_variables = None
        printer.register_event_handler("klippy:connect",
                                       self._handle_connect)
        printer.register_event_handler("virtual_sdcard:reset_file",
                                       self._handle_reset_file)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
        printer.register_event_handler("indx_toolchanger:host_print",
                                       self._handle_host_print)
        printer.register_event_handler("indx_tool_offset:calibrated",
                                       self._handle_calibrated)
        printer.register_event_handler("indx_toolchanger:offset_set",
                                       self._handle_offset_set)
        self.gcode.register_command("SET_NOZZLE", self.cmd_SET_NOZZLE,
                                    desc=self.cmd_SET_NOZZLE_help)
        self.gcode.register_command("QUERY_NOZZLES", self.cmd_QUERY_NOZZLES,
                                    desc=self.cmd_QUERY_NOZZLES_help)
        self.gcode.register_command("M862.1", self.cmd_M862_1,
                                    desc=self.cmd_M862_1_help)
    # What is kept of a tool: [diameter, high flow, hardened, changed since
    # X and Y were measured (2: X was set by hand since, 3: Y was), changed
    # since Z was, the measured offsets or None]
    def _var(self, tool):
        return 'nozzle_tool%d' % (tool,)
    def _handle_connect(self):
        self.save_variables = self.printer.lookup_object('save_variables',
                                                         None)
        if self.save_variables is None:
            return
        saved = self.save_variables.allVariables
        for tool in range(len(self.nozzles)):
            value = saved.get(self._var(tool))
            try:
                (diameter, high_flow, hardened, changed_xy, changed_z,
                 measured) = value
                nozzle = Nozzle(float(diameter), bool(high_flow),
                                bool(hardened))
                if measured is not None:
                    measured = tuple([float(v) for v in measured])
                    if len(measured) != 3:
                        raise ValueError
                if not (math.isfinite(nozzle.diameter)
                        and nozzle.diameter > 0.):
                    raise ValueError
            except (TypeError, ValueError):
                if value is not None:
                    logging.warning("%s: what was kept of tool %d is not"
                                    " understood: %r", self.name, tool, value)
                continue
            self.nozzles[tool] = nozzle
            self.changed_xy[tool] = bool(changed_xy)
            self.vouched[tool] = set(VOUCHED_XY.get(changed_xy, ""))
            self.changed_z[tool] = bool(changed_z)
            self.measured[tool] = measured
            self.told[tool] = True
    # A file is loaded, or unloaded (not while a host prints: its own
    # M862.1 lines are kept, also for a file that it hands its print to)
    def _handle_reset_file(self):
        if not self.host_printing:
            self.required.clear()
    # The print of a file is over.  (The job of a host is also over when
    # a file takes it over: see _handle_host_print for its print.)
    def _handle_job(self, number, source, state, prev_state):
        if source == "file" and state == "none":
            self.required.clear()
    # A print of a host begins or ends.  One that its host announced
    # (HOST_PRINT) begins before its first line; one that is only seen
    # by its moves is seen after the M862.1 lines of its start g-code,
    # which are kept.  While a file prints or is paused, neither is about
    # the print that there is: what the file asked stays (a host that
    # hands its print to a file ends its own, #379).
    def _handle_host_print(self, state, marked=False):
        self.host_printing = state == "start"
        if ((marked or state == "end")
            and self.changer.current_job(fresh=False)[1] != "file"):
            self.required.clear()
    def _get_value(self, tool):
        nozzle = self.nozzles[tool]
        measured = self.measured[tool]
        if measured is not None:
            measured = [round(v, 4) for v in measured]
        changed_xy = int(self.changed_xy[tool])
        if changed_xy:
            for value, axis in VOUCHED_XY.items():
                if axis in self.vouched[tool]:
                    changed_xy = value
        return [round(nozzle.diameter, 3), int(nozzle.high_flow),
                int(nozzle.hardened), changed_xy, int(self.changed_z[tool]),
                measured]
    # What can change of the tools, and keep what has changed of these: all of
    # it, or all is as it was before, as the next start finds it (#519)
    def _get_state(self):
        return [list(self.nozzles), list(self.told), list(self.changed_xy),
                list(self.changed_z), list(self.measured),
                [set(axes) for axes in self.vouched]]
    def _persist(self, tools, before):
        if self.save_variables is None:
            return
        try:
            self.save_variables.save({self._var(tool): self._get_value(tool)
                                      for tool in tools})
        except self.printer.command_error:
            (self.nozzles, self.told, self.changed_xy, self.changed_z,
             self.measured, self.vouched) = before
            raise
    def get_nozzle(self, tool):
        return self.nozzles[tool]
    # Whether the offsets of a tool are of another nozzle than it has
    def is_stale(self, tool):
        if self.changed_xy[tool] or self.changed_z[tool]:
            return True
        measured = self.measured[tool]
        if measured is None:
            return False
        offsets = self.changer.offsets[tool]
        return max([abs(m - o) for m, o in zip(measured, offsets)]) \
            > OFFSET_TOLERANCE
    def stale_tools(self):
        return [t for t in range(len(self.nozzles)) if self.is_stale(t)]
    # Whether a nozzle was put into a tool since its Z offset was measured,
    # or (xy) since any of its offsets was.  Less than is_stale: offsets
    # that a restart without SAVE_CONFIG has brought back are older ones of
    # the nozzle that the tool has.
    def is_changed(self, tool, xy=True):
        return self.changed_z[tool] or (xy and self.changed_xy[tool])
    # The offsets of these tools were measured (indx_tool_offset.py):
    # in X and Y, in Z, or both.  shift: by how much the X and Y of
    # every other tool were moved along (what all nozzles had in common
    # was put down to the sensor) - those are the offsets that were
    # measured for them still, in other numbers.
    def _handle_calibrated(self, tools, measure_xy=True, measure_z=True,
                           shift=(0., 0.)):
        before = self._get_state()
        tools = [t for t in tools if 0 <= t < len(self.nozzles)]
        moved = []
        if shift[0] or shift[1]:
            moved = [t for t, measured in enumerate(self.measured)
                     if measured is not None and t not in tools]
        for tool in moved:
            x, y, z = self.measured[tool]
            self.measured[tool] = (x - shift[0], y - shift[1], z)
        for tool in tools:
            if measure_xy:
                self.changed_xy[tool] = False
            if measure_z:
                self.changed_z[tool] = False
            # (only what was measured is new: an axis that was left
            # out keeps what was measured of it before, if anything)
            offsets = tuple(self.changer.offsets[tool])
            measured = self.measured[tool]
            if measured is not None:
                offsets = ((offsets[:2] if measure_xy else measured[:2])
                           + ((offsets[2],) if measure_z
                              else (measured[2],)))
            self.measured[tool] = offsets
        self._persist(tools + moved, before)
    # ... or set by hand (SET_INDX_TOOL_OFFSET): somebody vouches, for
    # the axes that were given.  X and Y are up to date when both were
    # set since the nozzle was changed, together or one after the other.
    def _handle_offset_set(self, tool, axes="XYZ"):
        if not axes or not 0 <= tool < len(self.nozzles):
            return
        before = self._get_state()
        vouched = self.vouched[tool]
        vouched.update(axes)
        if 'X' in vouched and 'Y' in vouched:
            self.changed_xy[tool] = False
        if 'Z' in vouched:
            self.changed_z[tool] = False
        offsets = tuple(self.changer.offsets[tool])
        measured = self.measured[tool]
        if measured is not None:
            offsets = tuple([o if a in axes else m for a, o, m
                             in zip("XYZ", offsets, measured)])
        self.measured[tool] = offsets
        self._persist([tool], before)
    def _why_stale(self, tool):
        axes = [name for name, changed in (
            ("X and Y", self.changed_xy[tool]), ("Z", self.changed_z[tool]))
                if changed]
        if len(axes) == 2:
            return ("its nozzle has been changed since its offsets were"
                    " measured")
        if axes:
            return ("its nozzle has been changed since its %s offset%s"
                    " measured"
                    % (axes[0], " was" if axes[0] == "Z" else "s were"))
        return ("its offsets aren't the ones measured with this nozzle (the"
                " printer restarted without SAVE_CONFIG)")
    def _get_tool(self, gcmd, name, mapped=False):
        tool = gcmd.get_int(name, None, minval=0)
        if tool is None:
            tool = self.changer.tool
            if tool is None:
                raise gcmd.error("%s: which tool? Add %s=<n>"
                                 % (gcmd.get_command(), name))
            return tool
        # (a file may ask for a tool that is not there: no error of the
        # mapping, which has none for it)
        if mapped and tool < len(self.nozzles):
            tool = self.changer._map_tool(tool)
        if tool is None or not 0 <= tool < len(self.nozzles):
            raise gcmd.error("%s: there is no tool %s"
                             % (gcmd.get_command(), gcmd.get(name)))
        return tool
    cmd_SET_NOZZLE_help = "Set which nozzle a tool of the INDX head has"
    def cmd_SET_NOZZLE(self, gcmd):
        tool = self._get_tool(gcmd, 'TOOL')
        old = self.nozzles[tool]
        nozzle = Nozzle(
            gcmd.get_float('DIAMETER', old.diameter, above=0., maxval=2.),
            bool(gcmd.get_int('HIGH_FLOW', old.high_flow, minval=0,
                              maxval=1)),
            bool(gcmd.get_int('HARDENED', old.hardened, minval=0,
                              maxval=1)))
        # To tell what a tool has is to say that it was put there: the
        # offsets of the tool are those of the nozzle before, unless
        # the printer is told that nothing was touched
        keep = gcmd.get_int('KEEP_OFFSET', 0, minval=0, maxval=1)
        # (get_float takes "nan", and a NaN passes its limits: a diameter
        # that is no number would let every M862.1 check pass)
        if not math.isfinite(nozzle.diameter):
            raise gcmd.error("SET_NOZZLE: DIAMETER=%s isn't a number"
                             % (gcmd.get('DIAMETER'),))
        # What the tool had stays if it can not be kept
        before = self._get_state()
        self.nozzles[tool] = nozzle
        self.told[tool] = True
        if not keep:
            self.changed_xy[tool] = self.changed_z[tool] = True
            self.vouched[tool] = set()
        self._persist([tool], before)
        msg = "Tool %d has a nozzle of %s." % (tool, nozzle.describe())
        if self.is_stale(tool):
            msg += (" Its offsets were measured with a different nozzle."
                    " Measure them again (INDX_TOOL_OFFSET_CALIBRATE STALE=1),"
                    " then run SAVE_CONFIG.")
        if self.save_variables is None:
            msg += (" Without [save_variables], this will be forgotten at the"
                    " next restart.")
        gcmd.respond_info(msg)
    cmd_QUERY_NOZZLES_help = "Report the nozzles of the INDX tools"
    def cmd_QUERY_NOZZLES(self, gcmd):
        lines = []
        for tool, nozzle in enumerate(self.nozzles):
            line = "Tool %d: %s" % (tool, nozzle.describe())
            if not self.told[tool]:
                line += " (configured default, not set with SET_NOZZLE)"
            if self.is_stale(tool):
                line += " - %s" % (self._why_stale(tool),)
            lines.append(line)
        gcmd.respond_info("\n".join(lines))
    # What a file asks of the nozzle of a tool, as Prusa's firmware has
    # it: P - the diameter that it was sliced for, F - sliced for a high
    # flow nozzle, A - its filament is abrasive; T - the tool (of the
    # file: through the tool mapping), Q - report
    cmd_M862_1_help = "Check the nozzle of a tool against a g-code file"
    def cmd_M862_1(self, gcmd):
        params = gcmd.get_command_parameters()
        tool = self._get_tool(gcmd, 'T', mapped=True)
        nozzle = self.nozzles[tool]
        if 'Q' in params:
            gcmd.respond_info("Tool %d: %s" % (tool, nozzle.describe()))
            return
        required = (gcmd.get_float('P', None, above=0.),
                    bool(gcmd.get_int('F', 0, minval=0, maxval=1)),
                    bool(gcmd.get_int('A', 0, minval=0, maxval=1)))
        gcode_tool = gcmd.get_int('T', None, minval=0)
        needs = self._needs(nozzle, required)
        if needs and self.check != 'off':
            self._report(gcmd, self.check, "Tool %d nozzle mismatch: the file"
                         " needs %s, but %s is installed. If you changed the"
                         " nozzle, set it with SET_NOZZLE."
                         % (tool, ", ".join(needs), nozzle.describe()))
        if self.is_stale(tool) and self.stale_check != 'off':
            self._report(gcmd, self.stale_check, "Tool %d: %s. Measure them"
                         " again (INDX_TOOL_OFFSET_CALIBRATE STALE=1), then"
                         " run SAVE_CONFIG." % (tool, self._why_stale(tool)))
        # Remembered once nothing refused it (#378), for the tool of the
        # file, which a spool join may give to another tool later.
        # (Without T it is the one in the head, not known.)
        if gcode_tool is not None:
            # (the end of the print before may not have been seen yet: it
            # would take this along)
            self.changer.current_job()
            self.required[gcode_tool] = required
    # What a file needs and a nozzle has not
    def _needs(self, nozzle, required):
        diameter, high_flow, abrasive = required
        needs = []
        if (diameter is not None
            and abs(diameter - nozzle.diameter) > DIAMETER_TOLERANCE):
            needs.append("%.2f mm" % (diameter,))
        if high_flow and not nozzle.high_flow:
            needs.append("high flow")
        if abrasive and not nozzle.hardened:
            needs.append("hardened (abrasive filament)")
        return needs
    # For a spool join (indx_tool_mapping.py): may this tool take over
    # the tool of the file that old_tool printed for?  What M862.1 asked
    # of that tool holds for it as well, with the same checks: its
    # nozzle (check) and offsets measured with that nozzle
    # (stale_offsets, #263).  False: it may not, nothing has been done
    # yet.  no_join: something else declines this join, so no warning may
    # say that the tool takes over.
    def check_join(self, gcode_tool, old_tool, tool, no_join=False):
        required = self.required.get(gcode_tool)
        if required is None or not 0 <= tool < len(self.nozzles):
            return True
        nozzle = self.nozzles[tool]
        found = []
        needs = self._needs(nozzle, required)
        if needs and self.check != 'off':
            found.append((self.check,
                          "Tool %d nozzle mismatch: the file needs %s, but %s"
                          " is installed." % (tool, ", ".join(needs),
                                                 nozzle.describe()),
                          " If you changed the nozzle, set it with"
                          " SET_NOZZLE."))
        if self.is_stale(tool) and self.stale_check != 'off':
            found.append((self.stale_check,
                          "Tool %d: %s." % (tool, self._why_stale(tool)),
                          " Measure them again (INDX_TOOL_OFFSET_CALIBRATE"
                          " STALE=1), then run SAVE_CONFIG."))
        # (one error declines the join: a warning then does not say
        # that the tool takes over, #283)
        declined = any(action == 'error' for action, msg, hint in found)
        for action, msg, hint in found:
            if action == 'error':
                self.gcode.respond_info("%s It can't take over for tool"
                                        " %d.%s" % (msg, old_tool, hint))
            elif declined or no_join:
                self.gcode.respond_info("Warning: %s%s" % (msg, hint))
            else:
                self.gcode.respond_info("Warning: %s It's taking over for tool"
                                        " %d anyway." % (msg, old_tool))
        return not declined
    def _report(self, gcmd, action, msg):
        if action == 'error':
            raise gcmd.error(msg)
        gcmd.respond_info("Warning: " + msg)
    def get_status(self, eventtime):
        return {'nozzles': [n.get_status() for n in self.nozzles],
                'told': list(self.told),
                'stale_offsets': [self.is_stale(t)
                                  for t in range(len(self.nozzles))],
                'kept': self.save_variables is not None}

def load_config(config):
    return IndxNozzles(config)
