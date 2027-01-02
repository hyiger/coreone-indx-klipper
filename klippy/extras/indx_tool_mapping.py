# Tool mapping and spool join for the INDX tool changer
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# Tool mapping: the tool that a g-code file asks for ("T1") is taken from
# another dock.  Spool join: when the filament of a tool runs out, the
# print goes on with another tool.  Both follow Prusa's firmware
# (tool_mapper.cpp, spool_join.cpp, M863, M864).
#
# Both are of one print, as there: what is set before it is used by the
# next print, of a file or of a host, and is gone when that one is over,
# however it ended.  So is a third thing that is told before a print: that
# a tool may print with another filament than the file asks for
# (INDX_ALLOW_FILAMENT, for the FILAMENT_CHECK of filaments.py).
import logging
from . import filaments, indx_toolchanger, soft_cancel

# The tools that the g-code of a print names -> the tools of the printer
class ToolMapper:
    def __init__(self, count):
        self.count = count
        self.reset()
    def reset(self):
        self.enabled = False
        self.gcode_to_tool = list(range(self.count))
    def set_enable(self, enable):
        self.enabled = bool(enable)
    def is_enabled(self):
        return self.enabled
    def set_mapping(self, gcode_tool, tool):
        if (gcode_tool not in range(self.count)
            or tool not in range(self.count)):
            return False
        # A tool serves one g-code tool only
        old = self.to_gcode(tool)
        if old is not None:
            self.gcode_to_tool[old] = None
        self.gcode_to_tool[gcode_tool] = tool
        return True
    def set_unassigned(self, gcode_tool):
        self.gcode_to_tool[gcode_tool] = None
    def set_all_unassigned(self):
        self.gcode_to_tool = [None] * self.count
    # The tool of a g-code tool (None: not mapped)
    def to_tool(self, gcode_tool, ignore_enabled=False):
        if ignore_enabled or self.enabled:
            return self.gcode_to_tool[gcode_tool]
        return gcode_tool
    # The g-code tool that a tool serves (None: none)
    def to_gcode(self, tool):
        for gcode_tool, mapped in enumerate(self.gcode_to_tool):
            if mapped == tool:
                return gcode_tool
        return None

# Which tool goes on when the filament of another one runs out
class SpoolJoin:
    def __init__(self, count):
        self.count = count
        self.reset()
    def reset(self):
        # (spool_1, spool_2): spool_2 goes on when spool_1 runs out
        self.joins = []
    def add_join(self, spool_1, spool_2):
        if (len(self.joins) >= self.count - 1
            or spool_1 not in range(self.count)
            or spool_2 not in range(self.count) or spool_1 == spool_2):
            return False
        # A join is added to the end of a chain: with 0 -> 1 there, a
        # new 0 -> 2 becomes 1 -> 2
        spool_1 = self.get_last_spool_2_from_chain(spool_1)
        # No loops
        if (self.get_first_spool_1_from_chain(spool_2)
            == self.get_first_spool_1_from_chain(spool_1)):
            return False
        if spool_1 == spool_2:
            return False
        # A spool takes over from one other spool only
        if spool_2 in [s2 for s1, s2 in self.joins]:
            return False
        self.joins.append((spool_1, spool_2))
        return True
    def _find(self, spool):
        preceding = followup = None
        for i, (spool_1, spool_2) in enumerate(self.joins):
            if spool_1 == spool:
                followup = i
            elif spool_2 == spool:
                preceding = i
        return preceding, followup
    # Take a spool out of its chain, the rest of the chain stays
    def reroute_joins_containing(self, spool):
        preceding, followup = self._find(spool)
        if preceding is not None and followup is not None:
            self.joins[preceding] = (self.joins[preceding][0],
                                     self.joins[followup][1])
            del self.joins[followup]
        elif preceding is not None:
            del self.joins[preceding]
        elif followup is not None:
            del self.joins[followup]
        else:
            return False
        return True
    # Remove the chain that a spool is part of
    def remove_join_chain_containing(self, spool):
        first = self.get_first_spool_1_from_chain(spool)
        chain = [first]
        while self.get_spool_2(chain[-1]) is not None:
            chain.append(self.get_spool_2(chain[-1]))
        if len(chain) < 2:
            return False
        self.joins = [j for j in self.joins if j[0] not in chain]
        return True
    def get_last_spool_2_from_chain(self, spool_1):
        joins = dict(self.joins)
        while spool_1 in joins:
            spool_1 = joins[spool_1]
        return spool_1
    def get_first_spool_1_from_chain(self, spool_2):
        joins = {s2: s1 for s1, s2 in self.joins}
        while spool_2 in joins:
            spool_2 = joins[spool_2]
        return spool_2
    def get_spool_2(self, spool_1):
        return dict(self.joins).get(spool_1)

class IndxToolMapping:
    # By tool of the printer: (the material that the file may ask for, what
    # the tool had when somebody said so).  Never changed in place: what is
    # kept for a later print is this very table.
    allowed = {}
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.gcode = self.printer.lookup_object('gcode')
        self.changer = self.printer.load_object(config, 'indx_toolchanger')
        count = self.changer.tool_count
        self.mapper = ToolMapper(count)
        self.joins = SpoolJoin(count)
        self.z_hop = config.getfloat('z_hop', 2., minval=0.)
        self.z_hop_speed = config.getfloat('z_hop_speed', 10., above=0.)
        self.travel_speed = config.getfloat('travel_speed', 300., above=0.)
        gcode_macro = self.printer.load_object(config, 'gcode_macro')
        self.unload_gcode = gcode_macro.load_template(
            config, 'unload_gcode', '')
        self.purge_gcode = gcode_macro.load_template(
            config, 'purge_gcode', '')
        # (whether there is one: to run it would be to act on it)
        self.has_purge_gcode = bool(config.get('purge_gcode', '').strip())
        self.no_join_gcode = gcode_macro.load_template(
            config, 'no_join_gcode', '')
        self.join_count = 0
        # The tool that the last join was declined for, and why (None: its
        # nozzle, and check_join has said what about it)
        self.declined = self.declined_for = None
        # The mapping and the joins that a print which starts later was
        # set with (PRINT_AFTER): mapping on, its table, the joins, and
        # which filaments were allowed for it
        self.kept = self.kept_id = None
        # The number of the print that uses them (PrintJob of the tool
        # changer), None while they are for the next one
        self.job = None
        self.changer.set_tool_mapping(self)
        self.printer.register_event_handler("indx_toolchanger:job",
                                            self._handle_job)
        self.gcode.register_command("M863", self.cmd_M863,
                                    desc=self.cmd_M863_help)
        self.gcode.register_command("M864", self.cmd_M864,
                                    desc=self.cmd_M864_help)
        self.gcode.register_command("INDX_SPOOL_JOIN",
                                    self.cmd_INDX_SPOOL_JOIN,
                                    desc=self.cmd_INDX_SPOOL_JOIN_help)
        self.gcode.register_command("INDX_TOOL_MAPPING",
                                    self.cmd_INDX_TOOL_MAPPING,
                                    desc=self.cmd_INDX_TOOL_MAPPING_help)
        self.gcode.register_command("INDX_ALLOW_FILAMENT",
                                    self.cmd_INDX_ALLOW_FILAMENT,
                                    desc=self.cmd_INDX_ALLOW_FILAMENT_help)
    # A print begins, changes or ends.  With its end go its mapping and
    # its joins: nobody has to send that, late, into the next print.  (The
    # job of a host also ends where it hands its print to a file: that is
    # the same print.)
    def _handle_job(self, number, source, state, prev_state):
        if state != "none":
            self.job = number
            return
        if source == "host" and self.changer.from_host is not None:
            return
        self.job = None
        if self._reset():
            self.gcode.respond_info(
                "The print is over, so its tool mapping and spool joins (M863,"
                " M864) were cleared")
    # Returns whether there was something that a print would have used
    def _reset(self):
        used = self.mapper.is_enabled() or bool(self.joins.joins)
        self.mapper.reset()
        self.joins.reset()
        self.allowed = {}
        return used
    # The end of the print before may not have been seen yet: it would
    # take along what is set now, or leave what is not of this print
    def _look(self):
        self.changer.current_job()
    # For the tool changer: the tool that a g-code means
    def map_tool(self, gcode_tool):
        if gcode_tool not in range(self.mapper.count):
            raise self.printer.command_error("There is no tool %d"
                                             % (gcode_tool,))
        self._look()
        tool = self.mapper.to_tool(gcode_tool)
        if tool is None:
            raise self.printer.command_error(
                "Tool %d isn't mapped to a tool of the printer (M863)"
                % (gcode_tool,))
        return tool
    # For the pause of a print: the g-code tool that a tool serves, and the
    # tool that a g-code tool has now (None: none)
    def get_gcode_tool(self, tool):
        return self.mapper.to_gcode(tool) if self.mapper.is_enabled() else tool
    def get_tool(self, gcode_tool):
        return self.mapper.to_tool(gcode_tool)
    # For [filaments]: may this tool print what was sliced for "want", with
    # what it has?  Only what somebody was asked about: not once the tool has
    # another filament than it had then.
    def is_filament_allowed(self, tool, want, have):
        self._look()
        return self.allowed.get(tool) == (want, have)
    def _get_tool(self, gcmd, name):
        return gcmd.get_int(name, minval=0,
                            maxval=self.changer.tool_count - 1)
    cmd_M863_help = "Map the tools of the g-code to the tools of the printer"
    def cmd_M863(self, gcmd):
        # As in Prusa's firmware: "M863 M P<tool> L<g-code tool>",
        # "M863 E<0|1>", "M863 R"
        params = gcmd.get_command_parameters()
        self._look()
        if 'M' in params and 'P' in params and 'L' in params:
            gcode_tool = self._get_tool(gcmd, 'L')
            tool = self._get_tool(gcmd, 'P')
            if not self.mapper.set_mapping(gcode_tool, tool):
                raise gcmd.error("Invalid mapping")
        elif 'E' in params:
            self.mapper.set_enable(gcmd.get_int('E', minval=0, maxval=1))
        elif 'R' in params:
            self.mapper.reset()
        else:
            msg = ["Tool mapping:"]
            for i in range(self.changer.tool_count):
                tool = self.mapper.to_tool(i, True)
                msg.append("  Tool %d -> %s"
                           % (i, "<none>" if tool is None else "%d" % (tool,)))
            msg.append("Enabled: %d" % (self.mapper.is_enabled(),))
            gcmd.respond_info("\n".join(msg))
    cmd_M864_help = "Join spools: set which tool takes over when one runs out"
    def cmd_M864(self, gcmd):
        # As in Prusa's firmware: "M864 J A<tool> B<tool>", "M864 R"
        params = gcmd.get_command_parameters()
        self._look()
        if 'J' in params and 'A' in params and 'B' in params:
            spool_1 = self._get_tool(gcmd, 'A')
            spool_2 = self._get_tool(gcmd, 'B')
            if not self.joins.add_join(spool_1, spool_2):
                raise gcmd.error("Invalid join")
        elif 'R' in params:
            self.joins.reset()
        else:
            msg = ["Spool joins:"]
            for spool_1, spool_2 in self.joins.joins:
                msg.append("  When tool %d runs out, tool %d takes over"
                           % (spool_1, spool_2))
            gcmd.respond_info("\n".join(msg))
    # For a screen that asks before it starts a print: "T0 has PLA, and the
    # file is for PCTG.  Print anyway?"  TOOL is the tool of the printer, as
    # the screen names it.
    cmd_INDX_ALLOW_FILAMENT_help = (
        "Let the next print use a tool whose filament isn't the one that the"
        " file was sliced for (TOOL=, MATERIAL= of the file), or forget all"
        " of these (CLEAR=1)")
    def cmd_INDX_ALLOW_FILAMENT(self, gcmd):
        self._look()
        if gcmd.get_int('CLEAR', 0, minval=0, maxval=1):
            self.allowed = {}
            return
        tool = self._get_tool(gcmd, 'TOOL')
        want = filaments.material_name(gcmd.get('MATERIAL'))
        if want == filaments.NONE:
            raise gcmd.error("INDX_ALLOW_FILAMENT needs MATERIAL=<the material"
                             " of the file>")
        loaded = self.printer.lookup_object('filaments', None)
        if loaded is None:
            raise gcmd.error("INDX_ALLOW_FILAMENT needs a [filaments] section")
        have = loaded.get_material(tool) or filaments.NONE
        self.allowed = {**self.allowed, tool: (want, have)}
        gcmd.respond_info(
            "The next print may use tool %d for %s. The tool has %s."
            % (tool, want, "no material recorded" if have == filaments.NONE
               else have))
    # Whether the print has its nozzle as low as before the first layer:
    # too cold to extrude, or as the bed is probed with (or it is off)
    def _is_low(self, cleaner, temp):
        eventtime = self.printer.get_reactor().monotonic()
        return (temp < max(self.changer.heater.min_extrude_temp, 150.)
                or temp == cleaner.get_status(eventtime)['probing_temp'])
    # What the new tool purges at.  After each pick the slicer has the
    # nozzle some 45 C below what it prints at (175 C for PLA): then it is
    # the temperature of the filament, as M600 has it (_PRINT_CHANGE_UNLOAD
    # in filament.cfg)
    def _get_purge_temp(self, cleaner, tool, temp, low):
        filament = cleaner._filament_params(tool)
        if filament is None:
            return cleaner.default_cleaning_temp if low else temp
        if temp >= filament['nozzle'] - 15.:
            return temp
        return float(filament['nozzle'])
    def _purge(self, cleaner, tool, low, temp, purge_temp, context):
        if self.has_purge_gcode:
            self._wait_for_temperature(purge_temp)
            self._run_template(self.purge_gcode,
                               dict(context, temperature=purge_temp))
        elif cleaner is None:
            self._wait_for_temperature(temp)
        elif low:
            # The bed may be measured next: purged, wiped and cooled down,
            # as the start of a print does it
            cleaner.prepare_for_probing(tool)
        else:
            cleaner.run_sequence("enter_cleaner")
            self._wait_for_temperature(purge_temp)
            # (for [indx_stuck_filament]: whether anything comes out)
            self.printer.send_event("indx_nozzle_cleaner:purge_position")
            cleaner.run_sequence("purge_clean")
            cleaner.run_sequence("clean")
            cleaner.run_sequence("exit_cleaner")
    # The print gets its own temperature back, whatever a script has set by
    # then (an M104 sets the target of the tool too, #487).  A heater that was
    # turned off meanwhile stays off, also by what stops the print.  A print
    # that goes on (done) waits for a nozzle that is colder, and for one that
    # is hotter only before the first layer: the bed may be measured next.
    def _restore_temp(self, temp, low, done=False):
        changer = self.changer
        tool, heater = changer.tool, changer.heater
        if (tool is None or self.printer.is_shutdown()
            or soft_cancel.is_aborting(self.printer)):
            return
        nozzle, target = heater.get_temp(
            self.printer.get_reactor().monotonic())
        if target or changer.targets[tool]:
            changer.targets[tool] = temp
        cold = nozzle < temp - indx_toolchanger.WAIT_TEMP_TOLERANCE
        wait = done and (cold or bool(low and temp and self.has_purge_gcode))
        if target and (low or wait or target != temp):
            pheaters = self.printer.lookup_object('heaters')
            pheaters.set_temperature(heater, temp, wait)
    # Back to the print: over it first, then down.  (A print that purges is
    # in the waste bin, and so may be a purge_gcode: not through its wall)
    def _return_to_print(self, cleaner, place, pos, z_homed, state_name):
        if cleaner is not None:
            cleaner.return_to_place(place)
        self.gcode.run_script_from_command(
            "G90\nG0 X%.3f Y%.3f F%d" % (pos[0], pos[1],
                                        self.travel_speed * 60.))
        if z_homed:
            self.gcode.run_script_from_command(
                "G0 Z%.3f F%d" % (pos[2], self.z_hop_speed * 60.))
        # The extruder is where the print left it
        self.gcode.run_script_from_command(
            "RESTORE_GCODE_STATE NAME=%s" % (state_name,))
        self.printer.lookup_object('toolhead').wait_moves()
    # The same after a step that failed.  The pause that follows keeps where
    # the head is as the place that the print goes on from: not the front of
    # a dock, with the nozzle lifted, nor the waste bin, whose wall the next
    # line of the file knows nothing of
    def _return_after_error(self, back, position):
        if (self.printer.is_shutdown()
            or soft_cancel.is_aborting(self.printer)):
            return
        try:
            if self.changer.is_out_of_docks():
                self._return_to_print(*back)
            elif not self.changer.is_xy_homed():
                # (only the pause is told: nobody knows where the head is)
                self.gcode.run_script_from_command(
                    "RESTORE_GCODE_STATE NAME=%s" % (back[-1],))
                gcode_move = self.printer.lookup_object('gcode_move')
                gcode_move.last_position[:3] = position[:3]
        except self.printer.command_error:
            logging.exception("%s: not back at the print", self.name)
    # What is in the new tool, as far as the printer knows: None, or why it
    # can't go on for the one that ran out.  (That one, and not the tool that
    # the file names: after a join before this one these are two.)
    def _find_wrong_filament(self, old_tool, new_tool):
        sensors = self.printer.lookup_object('indx_filament_sensors', None)
        if sensors is not None and sensors.is_empty(new_tool):
            return "its sensor sees no filament"
        filaments = self.printer.lookup_object('filaments', None)
        if filaments is None:
            return None
        old, new = [filaments.get_material(t) for t in (old_tool, new_tool)]
        if old is None or new is None or filaments.is_same(old, new):
            return None
        return "it has %s, and tool %d had %s" % (new, old_tool, old)
    # Go on with the tool that is joined to the one in the head.  Returns
    # False if there is none, if its nozzle is not the one that the file
    # needs, or if it is empty or has another material.
    def do_join(self):
        self.declined = self.declined_for = None
        changer = self.changer
        job = changer.current_job()
        toolhead = self.printer.lookup_object('toolhead')
        changer._check_usable()
        old_tool = changer.tool
        if old_tool is None:
            raise self.printer.command_error(
                "There is no tool in the INDX head to join a spool to")
        new_tool = self.joins.get_spool_2(old_tool)
        if new_tool is None:
            return False
        # Know that the change can be made before anything is changed
        changer._get_dock(old_tool)
        changer._get_dock(new_tool)
        # The mapping of the join: it is used once the new tool is in the
        # head, and until then the one that there is stays as it is
        joined = ToolMapper(self.mapper.count)
        if self.mapper.is_enabled():
            joined.gcode_to_tool = list(self.mapper.gcode_to_tool)
        # (a mapping that is switched off does not count: the g-code
        # names the tools of the printer.  The join switches the mapping
        # on, and that must change this one tool only.)
        gcode_tool = joined.to_gcode(old_tool)
        if gcode_tool is None:
            return False
        # The next "T" of the g-code means the new tool
        if not joined.set_mapping(gcode_tool, new_tool):
            return False
        joined.set_enable(True)
        # The nozzle of the new tool is held against what the file asked
        # of its tool (M862.1, [indx_nozzles]), before anything moves or
        # is heated: a join that is declined leaves the runout to
        # no_join_gcode, or to a pause
        # (and so does its filament)
        why = self._find_wrong_filament(old_tool, new_tool)
        nozzles = self.printer.lookup_object('indx_nozzles', None)
        if nozzles is not None and not nozzles.check_join(
                gcode_tool, old_tool, new_tool, why is not None):
            logging.info("%s: spool join from %d to %d declined: nozzle",
                         self.name, old_tool, new_tool)
            self.declined = new_tool
            return False
        if why is not None:
            logging.info("%s: spool join from %d to %d declined: %s",
                         self.name, old_tool, new_tool, why)
            self.declined, self.declined_for = new_tool, why
            return False
        logging.info("%s: spool join from %d to %d", self.name, old_tool,
                     new_tool)
        self.gcode.respond_info("Joining spools: tool %d is taking over for"
                                " tool %d"
                                % (new_tool, old_tool))
        toolhead.wait_moves()
        state_name = "_indx_spool_join"
        self.gcode.run_script_from_command(
            "SAVE_GCODE_STATE NAME=%s" % (state_name,))
        gcode_move = self.printer.lookup_object('gcode_move')
        # Where the nozzle is, as the g-code sees it
        gcode_status = gcode_move.get_status()
        return_pos = gcode_status['gcode_position']
        position = gcode_status['position']
        cleaner = self.printer.lookup_object('indx_nozzle_cleaner', None)
        temp = purge_temp = changer.targets[old_tool]
        place, low = None, False
        if cleaner is not None:
            # (the cleaner forgets what it had set for a probe when it is
            # used again)
            place, low = cleaner.get_place(), self._is_low(cleaner, temp)
            purge_temp = self._get_purge_temp(cleaner, new_tool, temp, low)
        targets = (changer.targets[old_tool], changer.targets[new_tool])
        # Only the nozzle in the head is heated: the new one gets its
        # target when it is picked
        changer.targets[new_tool] = temp
        context = {'old_tool': old_tool, 'new_tool': new_tool,
                   'temperature': temp}
        exchanged = False
        homed_axes = toolhead.get_status(
            self.printer.get_reactor().monotonic())['homed_axes']
        z_homed = 'z' in homed_axes
        back = (cleaner, place, return_pos, z_homed, state_name)
        try:
            if z_homed and self.z_hop:
                kin_status = toolhead.get_kinematics().get_status(
                    self.printer.get_reactor().monotonic())
                pos = toolhead.get_position()
                lift_z = min(pos[2] + self.z_hop,
                             kin_status['axis_maximum'][2])
                if lift_z > pos[2]:
                    toolhead.manual_move([None, None, lift_z],
                                         self.z_hop_speed)
                gcode_move.reset_last_position()
            self._run_template(self.unload_gcode, context)
            changer.targets[old_tool] = 0.
            changer._change_tool(new_tool, xy_return=False, lift=False,
                                z_return=False)
            exchanged = True
            changer.note_print_tool()
        except Exception:
            # (what the unload_gcode has set)
            self._restore_temp(temp, False)
            self._return_after_error(back, position)
            raise
        finally:
            # A change that failed may still have got the new tool into
            # the head.  Otherwise the old tool is still there, or in its
            # dock, or nobody knows (the next tool change looks): the
            # mapping and the targets are what they were.
            # (A file comes to its end without g-code, also meanwhile: the
            # mapping of that print is gone, and the next one has its own)
            if (exchanged or (changer.verified
                              and changer.tool == new_tool)):
                if changer.is_same_job(job):
                    self.mapper.gcode_to_tool = joined.gcode_to_tool
                    self.mapper.set_enable(True)
                # (a paused print goes on with the new tool)
                pause_resume = self.printer.lookup_object('pause_resume', None)
                if pause_resume is not None and exchanged:
                    pause_resume.note_tool()
                sdcard = self.printer.lookup_object('virtual_sdcard', None)
                if (sdcard is not None and exchanged
                    and sdcard.is_job_paused()):
                    sdcard.note_pause_tool()
            else:
                changer.targets[old_tool], changer.targets[new_tool] = targets
        try:
            self._purge(cleaner, new_tool, low, temp, purge_temp, context)
            self._restore_temp(temp, low, done=True)
        except Exception:
            # (the pause keeps the temperature as well: not what the tool
            # purged at)
            self._restore_temp(temp, low)
            self._return_after_error(back, position)
            raise
        self._return_to_print(*back)
        self.join_count += 1
        self.gcode.respond_info("Spools joined: now printing with tool %d"
                                % (new_tool,))
        return True
    def _context(self, context):
        res = self.unload_gcode.create_template_context()
        res.update(context)
        return res
    def _run_template(self, template, context):
        script = template.render(self._context(context))
        if script.strip():
            self.gcode.run_script_from_command(script)
    def _wait_for_temperature(self, temp):
        if temp:
            pheaters = self.printer.lookup_object('heaters')
            pheaters.set_temperature(self.changer.heater, temp, True)
    cmd_INDX_SPOOL_JOIN_help = ("Switch to the tool that is joined to the one"
                                " in the INDX head (when its filament has run"
                                " out)")
    # Not while somebody has a hand at the tool in the head, before
    # anything is lifted or changed (#353).  Whoever runs it: a macro is
    # not looked at by indx_gate.py.  (After a runout, what fails here
    # pauses the print.)
    def _check_hands_on(self):
        waits = self.changer.get_hands_on()
        if waits is not None:
            raise self.printer.command_error(
                "INDX_SPOOL_JOIN: %s." % (waits,))
    def cmd_INDX_SPOOL_JOIN(self, gcmd):
        self._check_hands_on()
        if self.do_join():
            return
        tool = self.changer.tool
        if self.declined is not None:
            msg = ("Tool %d can't take over for tool %d"
                   % (self.declined, tool))
            if self.declined_for is not None:
                msg += ": " + self.declined_for
        else:
            msg = "No spool is joined to tool %d" % (tool,)
        script = self.no_join_gcode.render(
            self._context({'old_tool': tool, 'new_tool': None,
                           'temperature': self.changer.targets[tool]}))
        if script.strip():
            gcmd.respond_info(msg)
            self.gcode.run_script_from_command(script)
            return
        if self.declined is None:
            msg += " (M864)"
        raise gcmd.error(msg)
    # A print that starts later is to print with the tools that were
    # chosen for it, and no other print is: KEEP=1 puts away what there
    # is, RESTORE=1 puts that back, once, whatever was mapped or joined in
    # between, and DROP=1 forgets it.  (M863 can not say all of it: a
    # g-code tool without a tool, whose own tool nobody else has.)  ID=<n>
    # with KEEP is the number of that print (variable "id" of
    # PRINT_AFTER), for a screen that looks whose tools are kept.  With
    # RESTORE and DROP it says whose are meant: those of another number
    # are not put back, and stay (#482).  KEEP without it changes the tools
    # of the one that has some: a screen that sets a print and its tools in
    # one script can't know the number in there.
    # FILENAME=<name> with RESTORE starts that file, too: if it can't be
    # started, what was kept goes with it, and what there was stays (#439).
    # SIZE, MODIFIED and SEEN say which version of the file is meant
    # (virtual_sdcard.py).
    cmd_INDX_TOOL_MAPPING_help = (
        "Set the tool mapping and the spool joins aside for a print that"
        " starts later (KEEP=1), put them back (RESTORE=1), or forget them"
        " (DROP=1)")
    def cmd_INDX_TOOL_MAPPING(self, gcmd):
        self._look()
        number = gcmd.get_int('ID', None, minval=0)
        is_other = number is not None and number != self.kept_id
        if gcmd.get_int('KEEP', 0, minval=0, maxval=1):
            if number is not None or self.kept is None:
                self.kept_id = number
            self.kept = self._get_all()
            self._reset()
        elif gcmd.get_int('DROP', 0, minval=0, maxval=1):
            if not is_other:
                self.kept = self.kept_id = None
        elif gcmd.get_int('RESTORE', 0, minval=0, maxval=1):
            if self.kept is None:
                raise gcmd.error("No tool mapping was set aside."
                                 " INDX_TOOL_MAPPING KEEP=1 does that")
            if is_other:
                raise gcmd.error(
                    "The tool mapping that is set aside isn't the one with"
                    " ID=%d, so nothing was changed. Check the ID."
                    % (number,))
            filename = gcmd.get('FILENAME', None)
            seen = [(name, value) for name, value in (
                ('SIZE', gcmd.get_int('SIZE', None, minval=0)),
                ('MODIFIED', gcmd.get_float('MODIFIED', None)),
                ('SEEN', gcmd.get_float('SEEN', None))) if value is not None]
            before, kept = self._get_all(), self.kept
            self.kept = self.kept_id = None
            self._set_all(kept)
            if filename is not None:
                self._start_file(filename, seen, before)
        else:
            raise gcmd.error("INDX_TOOL_MAPPING needs KEEP=1, RESTORE=1 or"
                             " DROP=1")
    def _get_all(self):
        return (self.mapper.enabled, list(self.mapper.gcode_to_tool),
                list(self.joins.joins), self.allowed)
    def _set_all(self, state):
        enabled, table, joins, self.allowed = state
        self.mapper.enabled = enabled
        self.mapper.gcode_to_tool = list(table)
        self.joins.joins = list(joins)
    def _start_file(self, filename, seen, before):
        number = self.changer.current_job()[0]
        seen = seen + [('DUE', 1)]
        try:
            # (the very file, or none: SDCARD_PRINT_FILE also takes one
            # whose name differs in upper and lower case, #483)
            self.gcode.run_script_from_command(
                '_SDCARD_CHECK_START FILENAME="%s"\n'
                'SDCARD_PRINT_FILE FILENAME="%s"%s' % (
                    filename, filename,
                    "".join([" %s=%r" % item for item in seen])))
        finally:
            # (a macro of that name may fail after the print has begun: the
            # tools are that print's.  Or it starts none, and says so in a
            # message: then they are nobody's, #504)
            if self.changer.current_job()[0] == number:
                self._set_all(before)
    def get_status(self, eventtime):
        # What is kept, as that print will have it (a mapping that is
        # switched off changes no tool)
        kept_tools = kept_joins = None
        if self.kept is not None:
            enabled, table, joins, allowed = self.kept
            kept_tools = [-1 if t is None else t for t in table]
            if not enabled:
                kept_tools = list(range(self.mapper.count))
            kept_joins = [list(j) for j in joins]
        return {'enabled': self.mapper.is_enabled(),
                'gcode_to_tool': [-1 if t is None else t
                                  for t in self.mapper.gcode_to_tool],
                'joins': [list(j) for j in self.joins.joins],
                'join_count': self.join_count,
                'kept': self.kept is not None,
                'kept_id': self.kept_id,
                'kept_tools': kept_tools,
                'kept_joins': kept_joins,
                'job': self.job}

def load_config(config):
    return IndxToolMapping(config)
