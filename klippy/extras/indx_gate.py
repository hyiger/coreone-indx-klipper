# Which command may run now: one check for all of them
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# Most of what goes wrong between a printer and the people at it is a
# command that comes at the wrong time: a button of a question that a
# screen still shows, a tool that is picked in a console while somebody
# pushes filament into another one, a calibration that is started in a
# print.  The macros and the modules each look for that themselves, and
# each new one had to know of all the others.  Here is one table of what
# the port has, with a rule for each command, and one place that looks at
# the printer.
#
# Only a command that somebody sends is checked: from the console, a
# button, a screen, a timer, a line of a print.  What such a command runs
# itself (a load picks its tool) is its own business, and moves (G0, G1)
# are not looked at at all.  The check is made when the turn of the
# command comes, not when it is sent.  What the printer does of its own
# accord counts as such steps: about a runout, a nozzle that was lost, or
# a chamber that is too hot.
#
# There is no section of its own: [indx_toolchanger] loads this.  The
# macros keep their own checks, which are finer (the number of a button,
# the step that is due).
#
# The rules:
#   IDLE    begins something of its own: no print, and nobody has a hand
#           at a tool
#   ANSWER  the button of a question: no print, and nothing else that was
#           begun since waits for an answer
#   HEAD    moves the head or feeds, and a print does it too: not while
#           somebody has a hand at a tool, and not from outside into a
#           file that prints, or that M25 paused and M24 goes on with from
#           where the head is.  What goes down to the bed (TO_THE_BED):
#           not in the pause of a print either
#   PRINT   belongs to a print that there is, which looks itself; with no
#           print it moves the head all the same: not while somebody has a
#           hand at a tool
#   CLEAR   ends a pause: not one whose print is still there
#   OWN     belongs to the print while there is one, which would be ruined
#           from outside: only a line of the print itself
#   FREE    no check here: it touches nothing, it ends something, or it
#           looks itself (the table says which)
#
# One thing is done and not only looked at: a command that goes across
# the bed by itself (ACROSS_THE_BED) has the nozzle taken out of the waste
# bin first, once it is let in.
#
# A command of the port that is not in the table fails the test
# coreone/test/indx/command_gate_test.py.

IDLE, ANSWER, HEAD, FREE = "idle", "answer", "head", "free"
PRINT, CLEAR, OWN = "print", "clear", "own"

# What waits for an answer, by the macro that asks (HANDS_ON_MACROS of
# indx_toolchanger.py), a dock that is calibrated by hand, a head that was
# left in one, and the filament change of a print
LOAD, CHANGE, SEVERAL = "LOAD_FILAMENT", "CHANGE_FILAMENT", "_FILAMENT_QUEUE"
PULL, CALIBRATION = "COLD_PULL", "CALIBRATE_PRINTER"
DOCK, ASIDE, PRINT_CHANGE = "dock", "aside", "M600"
# (the calibration, but only at a question that asks for filament itself:
# at another one there may be a hand at the docks or at the head)
CAL_LOADS = "a question of the calibration that asks for filament"

# rule, what may wait meanwhile, the commands.  (A question that may wait
# is one that the command answers, shows again, or is a step of.  None is
# replaced: whoever has a hand at the tool of the first one does not know
# of the second.  Its Abort ends it.)
TABLE = (
    # Filament
    (IDLE, (), "UNLOAD_FILAMENT UNLOAD_ALL PURGE_FILAMENT"),
    (IDLE, (CAL_LOADS,), "LOAD_FILAMENT LOAD_ALL"),
    (IDLE, (), "CHANGE_FILAMENT CHANGE_ALL"),
    # (the macro knows whether the cold pull that waits was left)
    (IDLE, (PULL, CAL_LOADS), "COLD_PULL"),
    (IDLE, (), "_AUTOLOAD_LOAD _AUTOLOAD_SPOOL"),
    (ANSWER, (LOAD, CHANGE, SEVERAL, CAL_LOADS),
     "_LOAD_FILAMENT_RUN _LOAD_FILAMENT_AGAIN _LOAD_FILAMENT_DONE"),
    (ANSWER, (CHANGE, SEVERAL),
     "_CHANGE_FILAMENT_LOAD _CHANGE_ALL_LOAD"),
    (ANSWER, (PULL, CAL_LOADS),
     "_COLD_PULL_PICK _COLD_PULL_FILAMENT _COLD_PULL_FLUSH"
     " _COLD_PULL_PURGE _COLD_PULL_PACK _COLD_PULL_PULL _COLD_PULL_DOCK"),
    # The touchscreen
    (IDLE, (), "SCREEN_HOME SCREEN_PICK SCREEN_PARK SCREEN_MOVE SCREEN_FEED"
     " INDX_RELEASE_NOZZLE _RELEASE_NOZZLE_RUN"),
    # The setup, the self-test and the calibration
    (IDLE, (), "SETUP_PRINTER _SETUP_START _SETUP_PARTS _SETUP_PART_ON"
     " _SETUP_FIRMWARE _SETUP_RESTART _SETUP_CALIBRATE"),
    (IDLE, (), "SELFTEST_PRINTER _ST_RUN _ST_NEXT _ST_HEAT_ASK _ST_HEAT_RUN"),
    # (which ask for a head that was left in a dock themselves)
    (IDLE, (CALIBRATION, DOCK, ASIDE), "CALIBRATE_PRINTER"),
    (ANSWER, (CALIBRATION, DOCK, ASIDE),
     "_CAL_LIST _CAL_GO _CAL_AGAIN _CAL_SKIP _CAL_SAVE _CAL_BED_DOWN"
     " _CAL_HOME_FIND _CAL_HOME_MEASURE _CAL_DOCKS_START _CAL_DOCK_MEASURE"
     " _CAL_DOCK_SKIP _CAL_DOCK_ASIDE _CAL_DOCKS_DONE _CAL_TOOLS_FIRST"
     " _CAL_TOOLS_REST _CAL_HEIGHT_RUN _CAL_SENSORS_RUN _CAL_BIN_RUN"
     " _CAL_BED_RUN _CAL_OFFSETS_RUN _CAL_SHAPER_RUN"),
    # What they run, as commands of its own
    (IDLE, (), "INDX_SELFTEST INDX_HEATER_SELFTEST INDX_SETUP_DETECT"
     " INDX_SETUP_PART INDX_SETUP_SENSOR_FIRMWARE INDX_CLEAN_TOOLS"
     " INDX_CLEANER_CALIBRATE INDX_FILAMENT_SENSOR_CALIBRATE"
     " INDX_DOCK_CALIBRATE COREXY_HOME_CALIBRATE COREXY_HOME_MEASURE"),
    # What the printer is measured with
    (IDLE, (), "BELT_TUNE CALIBRATE_PHASE_COGGING MSCNT_HOME_CALIBRATE"
     " MSCNT_SNAP_CALIBRATE CALIBRATE_HOMING_SGT SG_PROFILE"
     " LOADCELL_PA_PROBE STOCK_TOOL_OFFSET_SENSOR_TEST"),
    # The tool changer, the cleaner, homing and probing.  T0 to T<n> are
    # added to these.  (A start macro may measure the tools of its print.)
    (HEAD, (), "P0 G27 M1984 INDX_PICK_TOOL INDX_PARK_NOZZLE INDX_FINISH_LOCK"
     " G12 G750 INDX_CLEAN_NOZZLE INDX_RETRACT_FOR_PROBING INDX_AUTO_RETRACT"
     " M1705"
     " G427 INDX_TOOL_OFFSET_CALIBRATE INDX_TOOL_OFFSET_MEASURE"
     " INDX_PA_CALIBRATE M574"
     " G28 COREXY_HOME PRECISE_HOME MSCNT_HOME"
     " G29 BED_MESH_CALIBRATE LOAD_CELL_TOUCH NOZZLE_CLEAN_GATE"
     " PROBE PROBE_ACCURACY PROBE_CALIBRATE SHAPER_CALIBRATE TEST_RESONANCES"
     " INDX_SPOOL_JOIN"
     # (the lever of the vent is moved with a tool, #375)
     " M870 CHAMBER_VENT"),
    # A pause parks the head, and its end goes back and feeds
    (PRINT, (), "PAUSE M601 RESUME"),
    # Without its pause a print can not go back to where it was
    (CLEAR, (), "CLEAR_PAUSE"),
    # The tools of a print, its motors and its file, and klippy itself.
    # (What a screen sends to tidy up after one print may come when the next
    # one runs.  SAVE_CONFIG restarts klippy; RESTART and FIRMWARE_RESTART
    # are for a printer that is stuck, and always run)
    (OWN, (), "M863 INDX_TOOL_MAPPING INDX_ALLOW_FILAMENT M84 M18"
     " SET_STEPPER_ENABLE"
     " SDCARD_RESET_FILE SAVE_CONFIG"),
    # They end something: always, whatever else goes on
    (FREE, (), "_LOAD_FILAMENT_ABORT _CHANGE_FILAMENT_ABORT _CHANGE_ALL_ABORT"
     " _COLD_PULL_ABORT _COLD_PULL_FINISH _AUTOLOAD_DISMISS _CAL_STOP"
     " _CAL_CLOSE _ST_CLOSE _SETUP_LATER _SETUP_NEVER _PRINT_AFTER_CLEAR"
     " _FILAMENT_STUCK_CLOSE _HEATBREAK_FAN_CLOSE"
     " INDX_DOCK_ABORT INDX_DOCK_ASIDE"
     " CANCEL_PRINT SOFT_ABORT SOFT_ABORT_RESET"),
    # They know better themselves: the job and the pause that they belong
    # to, the dock that is measured
    (FREE, (), "M600 _PRINT_CHANGE_LOAD _PRINT_CHANGE_PURGE"
     " _PRINT_CHANGE_RESUME M24 PRINT_AFTER HOST_PRINT"
     " INDX_RETRY_CHANGE _TOOL_CHANGE_ASK _TOOL_CHANGE_CANCEL"
     " INDX_DOCK_ACCEPT GC_RECLAIM SDCARD_PRINT_FILE SCREEN_LIVE_Z"
     " _PRINT_CHECK _WASTEBIN_EMPTIED _WASTEBIN_EXTENDED _WASTEBIN_GO_ON"),
    # It makes a sound, and nothing else
    (FREE, (), "BEEPER"),
    # Timers, which look before they begin
    (FREE, (), "_AUTOLOAD_LOOK _AUTOLOAD_OFFER _AUTOLOAD_ASK"
     " _AUTOLOAD_SCANNED _AUTOLOAD_OVER _CAL_RESUMED _CAL_WATCHED"
     " _PAUSE_PARK_PLACE _PAUSE_LOW_LOOK _PRINT_AFTER_START _SETUP_OFFER"
     " _ST_HEAT_RESULT"
     " _AFTER_CANCEL_CLEANUP _WASTEBIN_LOOK _CHAMBER_LIGHT_FOLLOW"),
    # Nothing moves: what is noted, set, heated, waited for or reported
    (FREE, (), "AUTOLOAD _AUTOLOAD_CHECK WASTEBIN _ST_RESULT"
     " INDX_SET_TOOL INDX_TOOLCHANGER_STATUS SET_INDX_TOOL_OFFSET"
     " SET_INDX_TOOL_TEMPERATURE SET_HEATER_TEMPERATURE M104 M109 M190"
     " TEMPERATURE_WAIT SOAK_WAIT SET_INDX_CLEANER_ACCEL"
     " INDX_HEAD_STATUS INDX_HEAD_QUERY_NOZZLE INDX_HEAD_CLEAR_FAULTS"
     " SET_INDX_HEAD_LED INDX_HOTEND_MODEL_STATUS"
     " INDX_AUTO_RETRACT_STATUS SET_INDX_RETRACTED"
     " INDX_FILAMENT_SENSORS QUERY_FILAMENT_SENSOR SET_FILAMENT_SENSOR"
     " M864 M573 M572 M555 M862.1 M862.2 M862.3"
     " QUERY_NOZZLES SET_NOZZLE"
     " SET_FILAMENT CLEAR_FILAMENT QUERY_FILAMENT LIST_FILAMENTS"
     " SET_FILAMENT_SPOOL FILAMENT_PURGED FILAMENT_CHECK M865"
     " _FILAMENT_MATERIAL_CHECK _NOTE_FILAMENT_OUT"
     " SET_SHEET LIST_SHEETS APPLY_SHEET SHEET_SAVE_Z SHEET_CHECK"
     " M106 M107 M141 M191 SET_CHAMBER_TEMPERATURE CHAMBER_COOLING_STATUS"
     " CHAMBER_PROTECTION_STATUS CHAMBER_FILTRATION CHAMBER_FILTER_CHANGED"
     " M147 M148 M201 M204 M906"
     " STOCK_EXTENSION_STATUS STOCK_TOOL_OFFSET_SENSOR_STATUS"
     " TOOL_OFFSET_SENSOR_STATUS GC_TUNE_STATUS"
     " CRASH_DETECT ESTALL_DETECT ESTALL_BLOCK ESTALL_STATS M591"
     " FSENSOR_READ FSENSOR_CALIBRATE MSCNT_READ"
     " TOUCH_ENABLE TOUCH_STATUS TOUCH_TEST DISPLAY_HEALTH"
     " DISPLAY_WEDGE_TEST DUMP_DISPLAY_FB SET_DISPLAY_BACKLIGHT"
     " SET_MENU_CELLS"),
    # For the workbench: whoever types them knows what the printer does
    (FREE, (), "PUPPY_DEBUG PUPPY_DISCOVER PUPPY_FLASH PUPPY_FLASH_VERIFY"
     " PUPPY_HWINFO PUPPY_PININFO PUPPY_POWER PUPPY_PRECHARGE"
     " PUPPY_PROTO_VERSION PUPPY_RAW PUPPY_READ_FLASH PUPPY_START"
     " PHASE_CURRENT_INFO PHASE_DMA_STATS PHASE_EXEC_START PHASE_EXEC_STOP"
     " PHASE_EXEC_TRAJECTORY PHASE_SEG_STATS PHASE_SEG_TEST"
     " PHASE_SHAPE_STATS PHASE_SWEEP PHASE_TRAPQ_DISENGAGE"
     " PHASE_TRAPQ_ENGAGE PHASE_XY_CHECK SET_PHASE_BLEND SET_PHASE_COGGING"
     " SET_PHASE_CORRECTION SET_PHASE_IDLE SET_PHASE_KEEPALIVE"
     " SET_PHASE_LEAD PHASE_TEST_DISABLE PHASE_TEST_ENABLE"
     " PHASE_TEST_ROTATE PHASE_TEST_VECTOR"),
)

# What takes the nozzle down to the bed or to the sensor beside it, low over
# the middle of it, or against something: where the part of a paused print
# still is.  Refused in that pause whoever runs it, a macro too.  (Of G28
# only a home with Z.  X and Y are homed at the height that the head has.)
TO_THE_BED = frozenset(
    "G28 G29 BED_MESH_CALIBRATE LOAD_CELL_TOUCH NOZZLE_CLEAN_GATE"
    " PROBE PROBE_ACCURACY PROBE_CALIBRATE SHAPER_CALIBRATE TEST_RESONANCES"
    " G427 INDX_TOOL_OFFSET_CALIBRATE INDX_TOOL_OFFSET_MEASURE".split())

# What goes to places of its own over the bed, in a straight line from
# wherever the nozzle is.  From the waste bin that line is through the wall
# of the bin: the nozzle leaves by the cleaner's way first, as before a tool
# change, whoever runs the command.  (G29 P1 runs BED_MESH_CALIBRATE.  A
# home and the tool offset commands find their way themselves; a probe and
# a touch stay where the nozzle is, or go where they are told.)
ACROSS_THE_BED = frozenset(
    "BED_MESH_CALIBRATE SHAPER_CALIBRATE TEST_RESONANCES"
    " BELT_TUNE CALIBRATE_PHASE_COGGING".split())

def build_rules(tool_count):
    rules = {}
    for rule, may_wait, commands in TABLE:
        for command in commands.split():
            if command in rules:
                raise ValueError("%s has two rules" % (command,))
            rules[command] = (rule, may_wait)
    for tool in range(tool_count):
        rules["T%d" % (tool,)] = (HEAD, ())
    return rules

# Why a pause can not be cleared, and what ends it, or None.  A pause whose
# print is still there ends with the print or with its RESUME.  Cleared, a
# file would go on (M24) from where the pause has put the head, and out of
# the hands of who changes its filament (#373).  (The print of a host is
# paused in the host as well, and one that was cancelled there may leave its
# pause here: that one can be cleared, but not in the middle of a filament
# change.)  Without an INDX klippy clears any.
def get_clear_problem(printer, fresh=True):
    pause_resume = printer.lookup_object('pause_resume', None)
    changer = printer.lookup_object('indx_toolchanger', None)
    if pause_resume is None or changer is None:
        return None
    if changer.get_change_waits(fresh) is not None:
        return ("the print's filament change isn't finished. Answer its"
                " prompt, or run CANCEL_PRINT to end the print")
    if changer.get_change_due() is not None:
        return ("the print's tool change isn't finished. Answer its prompt, or"
                " run CANCEL_PRINT to end the print")
    if pause_resume.is_sd_paused() and not pause_resume.is_sd_print_gone():
        return ("the print is paused, not over. Run RESUME to continue it,"
                " or CANCEL_PRINT to end it")
    return None

class IndxGate:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.changer = None
        self.rules = {}
        # (what a macro has renamed: the command that it was)
        self.renamed = {}
        # What is allowed after all, of a command that its rule refuses
        # (each says for what, below)
        self.exceptions = {
            "UNLOAD_FILAMENT": self._unload_for_cold_pull,
            "INDX_PICK_TOOL": self._tool_of_cold_pull,
            "SCREEN_PICK": self._lost_nozzle,
            "M574": self._noted_only,
            "M870": self._vent_stays,
            "CHAMBER_VENT": self._vent_stays,
            "M863": self._mapping_report,
            "INDX_TOOL_MAPPING": self._mapping_dropped,
            "M84": self._not_the_axes,
            "M18": self._not_the_axes,
            "SET_STEPPER_ENABLE": self._no_axis,
            "SDCARD_RESET_FILE": self._no_file}
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
    # Once every module and macro has its commands, and the macros that
    # take the name of a command have it (klippy:connect)
    def _handle_ready(self):
        self.changer = self.printer.lookup_object('indx_toolchanger')
        self.rules = build_rules(self.changer.tool_count)
        handlers = self.gcode.ready_gcode_handlers
        for command, (rule, may_wait) in self.rules.items():
            if rule != FREE and command in handlers:
                handlers[command] = self._checked(command, handlers[command])
        # A command that a macro has taken the name of is still there with
        # another one (rename_existing), and does the same (#395)
        for name, macro in self.printer.lookup_objects('gcode_macro'):
            renamed = getattr(macro, 'rename_existing', None)
            if (renamed in handlers and renamed not in self.rules
                and self.rules.get(macro.alias, (FREE,))[0] != FREE):
                self.rules[renamed] = self.rules[macro.alias]
                self.renamed[renamed] = macro.alias
                handlers[renamed] = self._checked(renamed, handlers[renamed])
                if macro.alias in self.exceptions:
                    self.exceptions[renamed] = self.exceptions[macro.alias]
    def _checked(self, command, handler):
        def run(gcmd):
            if not self.gcode.script_depth:
                reason = self.refusal(command, gcmd)
            else:
                reason = self._part_on_bed(command, gcmd)
                if reason is not None:
                    reason = "%s: %s." % (command, reason)
            if reason is not None:
                raise gcmd.error(reason)
            if self.renamed.get(command, command) in ACROSS_THE_BED:
                self.changer._clear_bin(0.)
            handler(gcmd)
        return run
    # Why this command is not to run now, or None
    def refusal(self, command, gcmd):
        rule, may_wait = self.rules[command]
        exception = self.exceptions.get(command)
        job = self.changer.print_or_pause()
        # (a pause with no print is no print: whoever has a hand at a tool
        # still has it there)
        real_job = self.changer.print_or_pause(False, bare_pause=False)
        if rule == HEAD:
            reason = (self._head(real_job)
                      or self._part_on_bed(command, gcmd))
        elif rule == PRINT:
            reason = None if real_job else self._waits(())
        elif rule == CLEAR:
            reason = self._clear()
        elif rule == OWN:
            reason = self._own()
        elif job:
            reason = self._print()
        else:
            reason = self._waits(may_wait)
        if reason is None or (exception is not None and exception(gcmd)):
            return None
        if command.startswith('_'):
            # (a button: its command says nothing to who pressed it)
            return "Nothing was done: %s." % (reason,)
        return "%s: %s." % (command, reason)
    def _print(self):
        state = self.changer.current_job(False)[2]
        if state == "printing":
            return "not available while a print is running"
        if state == "paused":
            return ("not available while a print is paused. Resume or cancel"
                    " it first")
        return ("not available while the printer is paused%s"
                % (self.changer.pause_hint(False),))
    # Not while a hand may be at a tool or at the head, whoever sends it.
    # And a file that prints moves the head itself: what comes from
    # elsewhere in between is a mistake.  (The print of a host is not told
    # from what its user types there.)
    def _head(self, job):
        reason = self._waits(())
        if reason is not None and not (job and self._late_host_line()):
            return reason
        number, source, state = self.changer.current_job(False)
        if source != "file" or self._from_sd():
            return None
        if state == "printing":
            return ("a file is printing, and only the print can move the head."
                    " Run PAUSE first")
        if self._m24_goes_on():
            return ("the print is paused with M25, and M24 would continue it"
                    " from where the head is then. Run PAUSE first, and RESUME"
                    " to continue the print")
        return None
    # A file that M25 paused goes on from where the head is, with the tool
    # that is in it (#438).  Once M24 would be refused for one of these, the
    # commands that bring it back are let in.
    def _m24_goes_on(self):
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if pause_resume is not None and pause_resume.is_pause_held():
            return False
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        return sdcard is not None and sdcard.get_pause_problem() is None
    # The part of a paused print, of a file or of a host, is in the way of
    # all that goes down to the bed.  X and Y alone may be homed: PAUSE has
    # lifted the head off the part, and RESUME goes back to the place that it
    # noted.  Not so in the pause of an M25: the nozzle is still at the part,
    # and the print would go on from the corner where the home ends.  (That
    # one only for who sends it: a tool change that failed homes them too.)
    def _part_on_bed(self, command, gcmd):
        command = self.renamed.get(command, command)
        flat = command == "COREXY_HOME"
        if command == "G28":
            params = gcmd.get_command_parameters()
            flat = 'Z' not in params and ('X' in params or 'Y' in params)
        if not flat and command not in TO_THE_BED:
            return None
        source, state = self.changer.current_job(False)[1:]
        if state != "paused":
            return None
        if flat:
            pause_resume = self.printer.lookup_object('pause_resume', None)
            if (self.gcode.script_depth or source != "file"
                or pause_resume is None or pause_resume.is_paused):
                return None
            return ("not available while a print is paused with M25, because"
                    " M24 would continue it from where the head is then."
                    " Resume or cancel it first")
        return ("not available while a print is paused, because the print is"
                " still on the bed. Resume or cancel it first")
    # (A macro that cancels a print may clear its pause first: a step, which
    # is not refused.  Klippy keeps the pause until that print is gone,
    # cmd_CLEAR_PAUSE of pause_resume.py.)
    def _clear(self):
        return get_clear_problem(self.printer)
    # What is of the print that runs or is paused: from that print only.
    # (What is left of a host's print after the file that it handed it to
    # is none.  A line that somebody types in the terminal of a host is
    # not told from the lines of its print.)
    def _own(self):
        number, source, state = self.changer.current_job(False)
        if state == "none":
            return None
        if self._from_sd() if source == "file" else self._from_stream():
            return None
        return self._print()
    # Whether this is a line of the file that prints, or one that came to
    # the pseudo-terminal, as a host streams them
    def _from_sd(self):
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        return sdcard is not None and sdcard.is_cmd_from_sd()
    def _from_stream(self):
        gcode_io = self.printer.lookup_object('gcode_io', None)
        return getattr(gcode_io, 'is_dispatching', False)
    # The one thing that is let in at a question: a host may have sent a
    # line more of its print before it knew of the pause for its filament
    # change, and one that is lost would be missing in the print.  (Not in
    # the print of a file, which has no lines there, #401.)
    def _late_host_line(self):
        return (self.changer.current_job(False)[1:] == ("host", "paused")
                and self._from_stream()
                and self.changer.get_change_waits() is not None
                and self._waits((PRINT_CHANGE,)) is None)
    def _waits(self, may_wait):
        for name, waits in self.changer.get_questions():
            if name == CALIBRATION and CAL_LOADS in may_wait:
                if self._macro(CALIBRATION).get('takes_loads'):
                    continue
            if name not in may_wait:
                return waits
        return None
    def _macro(self, name):
        macro = self.printer.lookup_object("gcode_macro " + name, None)
        if macro is None:
            return {}
        return macro.get_status(self.printer.get_reactor().monotonic())
    # The tool that a command names, None for one that it does not.  (The
    # parameters are read once more by the command itself.)
    def _tool_param(self, gcmd):
        tool = self.gcode._get_extended_params(gcmd).get('TOOL', "").strip()
        # (a raised 2 is a digit as well, and no number)
        return int(tool) if tool.isdecimal() and len(tool) < 10 else None
    # The exceptions.  The first question of a cold pull asks for its tool
    # to be unloaded: nobody has a hand there yet.  (The calibration may ask
    # behind it, which lets a cold pull begin.)
    def _unload_for_cold_pull(self, gcmd):
        pull = self._macro(PULL)
        tool = self.changer.tool
        if 'TOOL' in gcmd.get_command_parameters():
            tool = self._tool_param(gcmd)
        return (pull.get('step') == "pick" and not self.changer.print_or_pause()
                and tool is not None and tool == pull.get('tool')
                and self._waits((PULL, CAL_LOADS)) is None)
    # A cold pull whose tool was put away says that this takes it again
    def _tool_of_cold_pull(self, gcmd):
        waiting = [name for name, waits in self.changer.get_questions()]
        return (not self.changer.print_or_pause() and PULL in waiting
                and self._waits((PULL, CAL_LOADS)) is None
                and self._tool_param(gcmd) == self._macro(PULL).get('tool'))
    # In the pause of a print whose nozzle was lost the head may get one,
    # but not where a hand may be: a filament change waits
    def _lost_nozzle(self, gcmd):
        pause_resume = self.printer.lookup_object('pause_resume', None)
        paused = (self.changer.current_job(False)[2] == "paused"
                  or (pause_resume is not None and pause_resume.is_paused))
        if not paused or self.changer.tool is not None:
            return False
        waits = self._waits(())
        if waits is not None:
            # (which says more than that the print is paused)
            raise gcmd.error("%s: %s." % (gcmd.get_command(), waits))
        return True
    # (measures only with I; otherwise it asks for a measurement later)
    def _noted_only(self, gcmd):
        return 'I' not in gcmd.get_command_parameters()
    # (says how the vent stands, or is told: the lever is not moved)
    def _vent_stays(self, gcmd):
        params = gcmd.get_command_parameters()
        if self.gcode.is_traditional_gcode(gcmd.get_command()):
            # (M870)
            return 'O' not in params and 'C' not in params
        params = self.gcode._get_extended_params(gcmd)
        return (params.get('PRINT', None) is None
                and params.get('PRINT_END', None) is None)
    # (M863 alone lists the mapping)
    def _mapping_report(self, gcmd):
        params = gcmd.get_command_parameters()
        return not any([p in params for p in "PLER"])
    # (what was put away for a print that starts later is not of this one)
    def _mapping_dropped(self, gcmd):
        params = self.gcode._get_extended_params(gcmd)
        params = params.get_command_parameters()
        return 'KEEP' not in params and 'RESTORE' not in params
    # The extruder has no position to lose: M84 E.  And the idle timeout
    # turns off what nobody uses, also in a print that has stalled.
    def _not_the_axes(self, gcmd):
        idle_timeout = self.printer.lookup_object('idle_timeout', None)
        if getattr(idle_timeout, 'timing_out', False):
            return True
        params = gcmd.get_command_parameters()
        return 'E' in params and not any([a in params for a in "XYZ"])
    def _no_axis(self, gcmd):
        params = self.gcode._get_extended_params(gcmd)
        return not params.get('STEPPER', '').startswith(
            ("stepper_x", "stepper_y", "stepper_z"))
    # (a print of a host has no file to lose)
    def _no_file(self, gcmd):
        return self.changer.current_job(False)[1] != "file"

def load_config(config):
    return IndxGate(config)
