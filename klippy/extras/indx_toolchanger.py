# Tool changing for the Prusa / Bondtech INDX
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The INDX has one head and up to eight nozzles ("tools") that wait in
# docks along the front of the printer.  The head locks a nozzle with
# the extruder motor: pushed into a dock, extruding closes the lock and
# retracting opens it.  The head can only tell if it holds a nozzle, not
# which one, so the tool that was picked last is kept in a file.
#
# The sequences and their numbers follow Prusa's firmware
# (toolchanger_indx.cpp, indx_dock_calibration.cpp).
import os, json, logging, math, random
from . import homing, soft_cancel

# Position of the docks of a Core One (indx_dock_position_defaults.hpp)
DEFAULT_DOCK_X = (2., 37., 72., 107., 154., 189., 224., 259.)
DEFAULT_DOCK_Y = -29.
MAX_TOOLS = len(DEFAULT_DOCK_X)
# In front of a dock: clear of everything, and where an empty head is
# opened (toolchanger_utils.h)
DEFAULT_SAFE_Y_OFFSET = 28.6
DEFAULT_UNLOCK_Y_OFFSET = 10.6

# The last dock of a Core One sits at the end of the X travel, beside the
# waste bin - the head has to leave that corner before it can home
# (options home_clearance_docks and home_clearance)
HOME_CLEARANCE_DOCKS = (MAX_TOOLS - 1,)
HOME_CLEARANCE = 40.

# How far down the bed is at least while a failed tool change waits for
# somebody
CHANGE_WAIT_Z = 50.

EPSILON = 0.05
# M109 R and M109 C: how close to a temperature the nozzle counts as
# there, and how often it is looked at
WAIT_TEMP_TOLERANCE = 3.
WAIT_TEMP_INTERVAL = 0.25
# A head that a hand or a tool change that was cut short has left in a
# dock, and that nobody has taken out: what waits, for a refusal
IN_DOCK_WAITS = (
    "the head may still be in dock %d. Push it straight out of the dock and to"
    " the middle of the bed, then run INDX_DOCK_ASIDE")
UNKNOWN_NOZZLE_HELP = (
    "Run INDX_PARK_NOZZLE DOCK=<n> to park it in its dock (the printer checks"
    " that the dock is free first), or INDX_SET_TOOL TOOL=<n> to say which one"
    " it is.")
LOST_NOZZLE_HELP = (
    "Put it back in its dock. Then pick it up with INDX_PICK_TOOL TOOL=<n>, or"
    " run INDX_SET_TOOL TOOL=-1 if the head should stay empty.")
LOST_TOOL_CHECK_TIME = 5.
LOST_TOOL_CHECK_COUNT = 2
# How many moves (G0 to G3) a host sends to the pseudo-terminal, one
# after the other while the printer stays busy, before that is taken for
# a print of it: a command typed in its terminal, or a jog, is one or a
# few, and its polls (M105) are no moves at all
HOST_PRINT_MOVES = 20
# What still runs of the lines of such a print once it is being stopped: a
# question for the state of the printer, and what ends something.  (Not
# CANCEL_PRINT, which the stop ends with itself.)
RUNS_IN_A_STOP = (
    'M112', 'M105', 'M114', 'M115', 'SOFT_ABORT', 'SOFT_ABORT_RESET',
    'TURN_OFF_HEATERS', 'RESTART', 'FIRMWARE_RESTART', 'HOST_PRINT END')
# What a host sends about a pause, and not as a part of its print (also by the
# names that its own macros give the commands of klippy)
ABOUT_A_PAUSE = ('RESUME', 'HOST_PRINT', 'PAUSE', 'M600', 'CANCEL_PRINT',
                 'M601', 'RESUME_BASE', 'PAUSE_BASE', 'CANCEL_PRINT_BASE',
                 'INDX_RETRY_CHANGE')
MOVES = ('G0', 'G1', 'G2', 'G3')
# (to add to a refusal "while a print is running or paused")
PAUSE_HINT = (
    " (there's no print, but the printer is still paused: run CANCEL_PRINT or"
    " CLEAR_PAUSE to end that)")
HOST_PRINT_STATES = ('start', 'pause', 'resume', 'end')

# The macros (coreone/macros) that wait for an answer while somebody may
# have a hand at a tool or at the head: the variables that say so (one
# that is true, that names a step or that has loads left), and what waits
# and how to end it, for a refusal.  See get_hands_on().
HANDS_ON_MACROS = (
    ("LOAD_FILAMENT", ("waiting", "check"),
     "a filament load is waiting for an answer. Answer its prompt, or run"
     " _LOAD_FILAMENT_ABORT to end it"),
    ("CHANGE_FILAMENT", ("waiting",),
     "a filament change is waiting for an answer. Answer its prompt, or run"
     " _CHANGE_FILAMENT_ABORT to end it"),
    ("_FILAMENT_QUEUE", ("waiting", "loads"),
     "a load of several tools is waiting for an answer. Answer its prompt, or"
     " run _CHANGE_ALL_ABORT to end it"),
    ("COLD_PULL", ("step",),
     "a cold pull is waiting for an answer. Answer its prompt, or run"
     " _COLD_PULL_ABORT to end it"),
    ("CALIBRATE_PRINTER", ("step",),
     "the calibration is waiting for an answer. Run CALIBRATE_PRINTER to see"
     " its prompt again, or _CAL_STOP to end it"))

# The print job: one record of the print that runs or is paused, for the
# sections and macros that have to know which print it is.  A print of
# a file (print_stats knows of it) or of a host that streams it line by
# line (print_stats says "standby" for that: the tool changer sees it,
# below).  Each print gets the next number, of either source, also one
# that began and ended between two looks, and two that follow each
# other at once are two: the first one ends, then the next one begins.
# A number is not used again while klippy runs.  (It starts at 0 with
# klippy, as print_stats.job_count does: what kept a number, a macro
# variable or a timer, starts over with it.)
#
# Each change is sent once, as it is seen, with JOB_EVENT: (number,
# source, state, the state before).  source: "file" or "host"; state:
# "printing", "paused" or "none" (over).
JOB_EVENT = "indx_toolchanger:job"
class PrintJob:
    def __init__(self, send_event):
        self.send_event = send_event
        self.number = 0
        self.source = None
        self.state = "none"
        # How often a print of a host was paused, by the host or by klippy.
        # (print_stats counts the pauses of a file itself: one that ends and
        # another one that begins between two looks are two)
        self.host_pauses = 0
        # What the print is to its source: ("file", the job_count of
        # print_stats) or ("host", the number of that print of the
        # host); None while there is none.  And how many prints of a
        # file print_stats had begun at the last look.
        self.key = None
        self.file_count = None
        # The print of a host whose job ended last: a file that it
        # handed its print to ended it, and what is left of it after the
        # file (until its host says that it ended) is no other print
        self.ended_host = None
        self.changing = self.again = False
    def _set(self, state):
        prev, self.state = self.state, state
        source = self.source
        if state == "none":
            self.source = None
        elif state == "paused" and source == "host":
            self.host_pauses += 1
        self.send_event(JOB_EVENT, self.number, source, state, prev)
    def _start(self, source, state):
        self.number += 1
        self.source = source
        self._set(state)
    def _end(self):
        if self.state != "none":
            self._set("none")
    # Bring it up to date: look() finds the print (key, None for none),
    # its state, and the job_count of print_stats.  A section that is
    # sent a change and looks again then finds the record as it is, and
    # what it changed is looked at once that change is sent.
    def update(self, look):
        if self.changing:
            self.again = True
            return
        self.changing = True
        try:
            self.again = True
            while self.again:
                self.again = False
                self._observe(*look())
        finally:
            self.changing = False
    def _observe(self, key, state, file_count):
        if key is not None and key == self.ended_host:
            key, state = None, "none"
        # (prints of a file that began and ended since the last look)
        missed = 0
        if file_count is not None and self.file_count is not None:
            missed = file_count - self.file_count
            if key is not None and key[0] == "file" and key != self.key:
                missed -= 1
        if file_count is not None:
            self.file_count = file_count
        if key != self.key or missed > 0:
            if self.key is not None and self.key[0] == "host":
                self.ended_host = self.key
                if key == self.key:
                    key, state = None, "none"
            self.key = key
            self._end()
            for i in range(missed):
                self._start("file", "printing")
                self._end()
            if key is not None:
                self._start(key[0], state)
        elif key is not None and state != self.state:
            self._set(state)

# A tool change begins (True), with nothing moving, and is over (False),
# also after an error: its last moves may still be queued then.  In between
# the motor of the extruder turns the lock, and that is no extrusion.
CHANGE_EVENT = "indx_toolchanger:change"

# A print of a host, as the tool changer sees it
class HostPrint:
    def __init__(self, number, marked, homed):
        # (how many prints of a host there were with this one)
        self.number = number
        # Its host said that it began (HOST_PRINT; it ends when the host
        # says so), and that it is paused
        self.marked = marked
        self.paused = False
        # What the nozzle was heated to in that pause, when
        # [idle_timeout] switched it off (idle_timeout.cfg): resume
        # heats it again (#277)
        self.pause_temp = 0.
        # Whether X and Y were homed in it: only then are motors that
        # are off its end (a host says that it begins before its G28)
        self.homed = homed
        # The moves that had run from the pseudo-terminal at its last
        # HOST_PRINT start or resume
        self.mark_moves = None

class IndxToolchanger:
    # A tool change of the print that failed and is still to be done (see
    # _pause_failed), and the half of a change that runs or that failed:
    # ("park" or "pick", its tool)
    change_due = step = None
    # The dock that the head was put into by hand, from when the motors
    # go off until it is out of there, by the motors or because somebody
    # says so (INDX_DOCK_ASIDE): also after the calibration was given up,
    # and over a restart (it is part of the stored state).  None: no dock
    head_in_dock = None
    # The number of a print job and the tool that it uses (note_print_tool)
    print_tool = None
    # What there was before the line of the pseudo-terminal that runs, for
    # when it fails (note_failed_line).  None: its tool change has failed
    line_start = None
    # Whether the last thing that a host was told about its print is that it
    # stays paused (cmd_HOST_PRINT)
    told_paused = False
    # Whether that line began in a pause (is_error_for_host), and how many moves
    # of the host had run when that pause began (_has_gone_on)
    line_in_pause = False
    moves_at_pause = 0
    # Whether the last one that ran left the nozzle in the waste bin
    line_in_bin = False
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.name = config.get_name()
        self.head = self.printer.load_object(config, 'indx_head')
        self.force_move = self.printer.load_object(config, 'force_move')
        self.extruder_name = config.get('extruder', 'extruder')
        self.tool_count = config.getint('tools', MAX_TOOLS, minval=1,
                                        maxval=MAX_TOOLS)
        # Docks
        self.nominal_docks = list(zip(
            config.getfloatlist('dock_x', DEFAULT_DOCK_X[:self.tool_count],
                                count=self.tool_count),
            [config.getfloat('dock_y', DEFAULT_DOCK_Y)] * self.tool_count))
        self.dock_tolerance = config.getfloat('dock_tolerance', 1.,
                                              minval=0.)
        self.docks = []
        for i, nominal in enumerate(self.nominal_docks):
            pos = config.getfloatlist('dock%d_position' % (i,), None, count=2)
            if pos is not None:
                pos = tuple(pos)
                if not self._is_near_nominal(i, pos):
                    raise config.error(
                        "dock%d_position (%.3f, %.3f) is more than %.1fmm"
                        " away from where dock %d is expected (%.3f, %.3f)"
                        % (i, pos[0], pos[1], self.dock_tolerance, i,
                           nominal[0], nominal[1]))
            self.docks.append(pos)
        self.offsets = [tuple(config.getfloatlist('tool%d_offset' % (i,),
                                                  (0., 0., 0.), count=3))
                        for i in range(self.tool_count)]
        for i, offset in enumerate(self.offsets):
            if not all([math.isfinite(v) for v in offset]):
                raise config.error(
                    "tool%d_offset in [%s] isn't three numbers: %s (measure it"
                    " again, or set it with SET_INDX_TOOL_OFFSET)"
                    % (i, config.get_name(), ", ".join(map(str, offset))))
        # Distances in front of a dock (the dock position is where the
        # head sits fully in the dock)
        self.safe_y_offset = config.getfloat(
            'safe_y_offset', DEFAULT_SAFE_Y_OFFSET, above=0.)
        self.unlock_y_offset = config.getfloat(
            'unlock_y_offset', DEFAULT_UNLOCK_Y_OFFSET, minval=0.,
            maxval=self.safe_y_offset)
        # The docks in front of which a home is not safe, and how far to
        # the left the head steps from there
        self.home_clearance_docks = config.getintlist(
            'home_clearance_docks', HOME_CLEARANCE_DOCKS)
        for dock in self.home_clearance_docks:
            if not 0 <= dock < MAX_TOOLS:
                raise config.error("home_clearance_docks: there is no dock %d"
                                   % (dock,))
        self.home_clearance = config.getfloat('home_clearance',
                                              HOME_CLEARANCE, minval=0.)
        # Speeds
        self.travel_speed = config.getfloat('travel_speed', 300., above=0.)
        self.dock_speed = config.getfloat('dock_speed', 100., above=0.)
        self.open_head_speed = config.getfloat('open_head_speed', 250.,
                                               above=0.)
        self.z_hop = config.getfloat('z_hop', 2., minval=0.)
        self.z_hop_speed = config.getfloat('z_hop_speed', 10., above=0.)
        # The lock (extruder motor)
        self.lock_distance = config.getfloat('lock_distance', 12.3, above=0.)
        self.unlock_distance = config.getfloat('unlock_distance', 11.2,
                                               above=0.)
        self.partial_unlock_distance = config.getfloat(
            'partial_unlock_distance', 1.3, above=0.)
        self.wiggle_distance = config.getfloat('wiggle_distance', 0.27,
                                               minval=0.)
        self.finish_lock_distance = config.getfloat('finish_lock_distance',
                                                    1.2, minval=0.)
        self.lock_speed = config.getfloat('lock_speed', 40., above=0.)
        self.partial_unlock_speed = config.getfloat('partial_unlock_speed',
                                                    35., above=0.)
        self.wiggle_speed = config.getfloat('wiggle_speed', 13.3, above=0.)
        self.lock_accel = config.getfloat('lock_accel', 1250., minval=0.)
        self.lock_current = config.getfloat('lock_current', 0.65, above=0.)
        self.wiggle_current = config.getfloat('wiggle_current', 0.2,
                                              above=0.)
        self.dock_dwell = config.getfloat('dock_dwell', 0.150, minval=0.)
        # Checks
        self.nozzle_timeout = config.getfloat('nozzle_timeout', 5., above=0.)
        self.park_retries = config.getint('park_retries', 2, minval=0)
        self.pickup_retries = config.getint('pickup_retries', 1, minval=0)
        self.home_if_needed = config.getboolean('home_if_needed', True)
        # The check that a dock is free (a move into it that stops when
        # the Y motors stall)
        self.bump_speed = config.getfloat('bump_speed', None, above=0.)
        self.bump_current = config.getfloat('bump_current', None, above=0.)
        self.bump_tolerance = config.getfloat('bump_tolerance', 0.5,
                                              above=0.)
        self.bump_retreat = config.getfloat('bump_retreat', 25., minval=0.)
        # Dock calibration
        self.calibration_current = config.getfloat('calibration_current',
                                                   0.35, above=0.)
        self.calibration_speed = config.getfloat('calibration_speed', None,
                                                 above=0.)
        self.calibration_backoff = config.getfloat('calibration_backoff', 2.,
                                                   above=0.)
        self.calibration_push = config.getfloat(
            'calibration_push', 12., above=self.calibration_backoff)
        self.calibration_retreat = config.getfloat('calibration_retreat',
                                                   30., above=0.)
        self.calibration_y_correction = config.getfloat(
            'calibration_y_correction', 1.)
        self.calibrating = None
        # State
        is_fileoutput = (self.printer.get_start_args().get('debugoutput')
                         is not None)
        config_dir = os.path.dirname(
            self.printer.get_start_args().get('config_file', ''))
        self.state_file = os.path.expanduser(config.get(
            'state_file', os.path.join(config_dir, 'indx_toolchanger.state')))
        if is_fileoutput:
            self.state_file = None
        self.stored = self._read_state()
        self.head_in_dock = self.stored.get('head_in_dock')
        self.tool = None
        self.verified = self.unknown_nozzle = self.head_open = False
        self.busy = False
        self.notice = None
        self.lost_count = 0
        # (the tool of a nozzle that was lost, while its print is paused)
        self.lost_tool = None
        # How the last tool change began (see _change_tool)
        self.begun = None
        self._init_stream()
        # What a record of the printer wants to know (see get_status;
        # not "stats", which klippy calls for its log)
        self.counts = {'changes': 0, 'print_picks': 0,
                       'failed_changes': 0, 'park_retries': 0,
                      'pickup_retries': 0, 'lost_nozzles': 0}
        self.last_change = {'id': 0, 'from_tool': -1, 'to_tool': -1,
                            'completed': False, 'duration': 0.,
                            'park_time': 0., 'pickup_time': 0.}
        self.targets = [0.] * self.tool_count
        # The filament that g-code has fed through each tool since klippy
        # started, in mm.  What a print used is the difference between
        # its start and its end; extruded_id is new at each start of
        # klippy, so that a count that started over is not mistaken for
        # one that went on.
        self.extruded = [0.] * self.tool_count
        self.extruded_id = "%08x" % (random.SystemRandom().getrandbits(32),)
        self.applied_offset = (0., 0., 0.)
        stored_tool = self.stored.get('tool')
        if stored_tool is not None:
            self.applied_offset = self.offsets[stored_tool]
        self.finish_lock = 0.
        self.tool_mapping = None
        self.toolhead = self.extruder = self.heater = self.e_stepper = None
        self.bed_mesh = None
        self.next_transform = None
        # [indx_auto_retract], if there is one: it follows the filament
        self.auto_retract = None
        self.head.set_heater_inhibit(
            "The INDX tool changer hasn't checked the head yet")
        # Register with the printer
        self.printer.register_event_handler("klippy:mcu_identify",
                                            self._handle_mcu_identify)
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
        self.printer.register_event_handler("pause_resume:cancel_host_print",
                                            self._close_host_print)
        self.printer.register_event_handler("idle_timeout:ready",
                                            self._handle_not_busy)
        for i in range(self.tool_count):
            self.gcode.register_command(
                "T%d" % (i,), (lambda gcmd, tool=i: self.cmd_T(gcmd, tool)),
                desc=self.cmd_T_help)
        self.gcode.register_command("P0", self.cmd_P0, desc=self.cmd_P0_help)
        self.gcode.register_command("M1984", self.cmd_M1984,
                                    desc=self.cmd_INDX_PARK_NOZZLE_help)
        self.gcode.register_command("G27", self.cmd_G27,
                                    desc=self.cmd_G27_help)
        for cmd in ["INDX_SET_TOOL", "INDX_PARK_NOZZLE", "INDX_PICK_TOOL",
                    "INDX_FINISH_LOCK",
                    "SET_INDX_TOOL_TEMPERATURE", "INDX_TOOLCHANGER_STATUS",
                    "SET_INDX_TOOL_OFFSET", "INDX_DOCK_CALIBRATE",
                    "INDX_DOCK_ACCEPT", "INDX_DOCK_ABORT", "INDX_DOCK_ASIDE",
                    "INDX_RETRY_CHANGE", "HOST_PRINT"]:
            self.gcode.register_command(
                cmd, getattr(self, "cmd_" + cmd),
                desc=getattr(self, "cmd_" + cmd + "_help"))

    # Setup
    def _handle_mcu_identify(self):
        # The temperature commands - taken over before any gcode_macro
        # gets to rename them
        self.gcode.register_command("M104", None)
        self.gcode.register_command("M109", None)
        self.gcode.register_command("M104", self.cmd_M104)
        self.gcode.register_command("M109", self.cmd_M109)
    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        self.extruder = self.printer.lookup_object(self.extruder_name, None)
        if (self.extruder is None
            or getattr(self.extruder, 'extruder_stepper', None) is None):
            raise self.printer.config_error(
                "%s needs an [%s] with a stepper"
                % (self.name, self.extruder_name))
        self.heater = self.extruder.get_heater()
        self.e_stepper = self.extruder.extruder_stepper.stepper
        kin = self.toolhead.get_kinematics()
        if not hasattr(kin, 'rails') or not hasattr(kin, 'calc_position'):
            raise self.printer.config_error(
                "%s does not support this kinematics" % (self.name,))
        self.xy_steppers = [s for rail in kin.rails[:2]
                            for s in rail.get_steppers()]
        # "Turn off all heaters" also drops what the parked tools are
        # to be heated to
        pheaters = self.printer.lookup_object('heaters')
        orig_turn_off = pheaters.turn_off_all_heaters
        def turn_off_all_heaters(print_time=0.):
            self.targets = [0.] * self.tool_count
            orig_turn_off(print_time)
        pheaters.turn_off_all_heaters = turn_off_all_heaters
        # SET_HEATER_TEMPERATURE for the heater of the head (what the web
        # interfaces send) is a target of the tool in the head, too
        key, handlers = self.gcode.mux_commands["SET_HEATER_TEMPERATURE"]
        handlers[self.heater.short_name] = self.cmd_SET_HEATER_TEMPERATURE
        gcode_move = self.printer.lookup_object('gcode_move')
        self.next_transform = gcode_move.set_move_transform(self, force=True)
        gcode_move.hold_filament_callback = self._is_filament_held
        self._setup_probe_offset()
        self._setup_bed_mesh()
    def _setup_bed_mesh(self):
        # The bed mesh gets the position of the tool head, but it is the
        # nozzle that prints: look the mesh up where the nozzle is (what
        # BED_MESH_OFFSET is for), whatever mesh is loaded
        self.bed_mesh = bed_mesh = self.printer.lookup_object('bed_mesh',
                                                              None)
        if bed_mesh is None:
            return
        orig_set_mesh = bed_mesh.set_mesh
        def set_mesh(mesh):
            orig_set_mesh(mesh)
            if self._sync_bed_mesh():
                self._reset_gcode_position()
        bed_mesh.set_mesh = set_mesh
        self._sync_bed_mesh()
    def _sync_bed_mesh(self):
        z_mesh = getattr(self.bed_mesh, 'z_mesh', None)
        if z_mesh is None:
            return False
        offsets = list(self.applied_offset[:2])
        if z_mesh.mesh_offsets == offsets:
            return False
        z_mesh.set_mesh_offsets(offsets)
        return True
    def _setup_probe_offset(self):
        # A nozzle that is the probe (load cell) touches the bed where
        # and when the nozzle is there, not the tool head: the offset of
        # the tool is the offset of the probe.  Homing and every probe
        # result take its Z into account, and what probes a list of
        # points (a bed mesh) puts the nozzle on them.
        probe = self.printer.lookup_object('probe', None)
        offsets_helper = getattr(probe, '_probe_offsets', None)
        if offsets_helper is None or not hasattr(probe, '_tapping_move'):
            return
        orig_get_offsets = offsets_helper.get_offsets
        def get_offsets(gcmd=None):
            x, y, z = orig_get_offsets(gcmd)
            tool_x, tool_y, tool_z = self.applied_offset
            return x + tool_x, y + tool_y, z - tool_z
        offsets_helper.get_offsets = get_offsets
    def _handle_ready(self):
        self.reactor.register_callback(self._startup_check)
        self.reactor.register_timer(
            self._lost_tool_event,
            self.reactor.monotonic() + LOST_TOOL_CHECK_TIME)
    def _startup_check(self, eventtime):
        with self.gcode.get_mutex():
            try:
                self._verify_state()
            except self.printer.command_error as e:
                logging.info("%s: unable to check the head: %s",
                             self.name, str(e))
                # (the next start makes the same of that file)
                self.is_unsaved = False

    # The tool offset - a move transform, so that the offset of the
    # g-code (SET_GCODE_OFFSET) is left to the user
    def get_position(self):
        pos = list(self.next_transform.get_position())
        for i, offset in enumerate(self.applied_offset):
            pos[i] += offset
        return pos
    def set_auto_retract(self, auto_retract):
        self.auto_retract = auto_retract
    # A move of the extruder that g-code is about to make, and one that
    # it has made
    def prepare_e_move(self, delta_e):
        if self.auto_retract is not None and delta_e:
            self.auto_retract.prepare_move(delta_e)
    # (own: not one of g-code, but what the printer does by itself)
    def note_e_move(self, delta_e, own=False):
        if self.auto_retract is not None and delta_e:
            self.auto_retract.note_move(delta_e, own)
        if not own:
            if delta_e > 0.:
                self.print_tool = (self.print_job.number, self.tool)
            # What g-code moves and the purges of the nozzle cleaner (its
            # moves do not pass this transform) fed.  The motor moves of
            # the lock (own) are left out.
            self.count_fed(delta_e)
    # Filament that went through the tool in the head: g-code's, and the
    # moves of the motor alone that feed or pull back filament (the rams
    # of [indx_auto_retract] and what pushes it forth again).  Retractions
    # count too: what is pulled back and pushed forth again comes to
    # nothing.
    def count_fed(self, delta_e):
        if self.tool is not None and delta_e:
            self.extruded[self.tool] += delta_e
    def move(self, newpos, speed):
        delta_e = newpos[3] - self.toolhead.get_position()[3]
        self.prepare_e_move(delta_e)
        extruded = 0.
        if self.finish_lock:
            extruded = self._track_extrusion(newpos[3])
        pos = list(newpos)
        for i, offset in enumerate(self.applied_offset):
            pos[i] -= offset
        self.next_transform.move(pos, speed)
        # (only now: a move that is refused extrudes nothing)
        self.note_extruded(extruded)
        self.note_e_move(delta_e)
    # What a move that was made has extruded, for the lock of a nozzle
    # that was just picked
    def note_extruded(self, extruded):
        self.finish_lock = max(0., self.finish_lock - extruded)
    def _track_extrusion(self, new_e):
        # A lock is only tight after the nozzle saw some extrusion.  If a
        # retraction comes first then extrude (and retract) ahead of it -
        # the nozzle could fall off otherwise.  Returns what the move
        # extrudes.
        delta_e = new_e - self.toolhead.get_position()[3]
        if delta_e >= 0.:
            return delta_e
        dist = self.finish_lock
        self.finish_lock = 0.
        self._enable_lock_motor()
        self._lock_move(dist, self.lock_speed)
        self._lock_move(-dist, self.lock_speed)
        # (filament went forth and back with that)
        self.note_e_move(dist, own=True)
        self.note_e_move(-dist, own=True)
        return 0.

    # Stored state
    def _read_state(self):
        if self.state_file is None:
            return {'tool': None}
        try:
            with open(self.state_file) as f:
                data = json.load(f)
            tool = data.get('tool')
            if tool is not None and tool not in range(self.tool_count):
                raise ValueError("no such tool")
            in_dock = data.get('head_in_dock')
            if in_dock is not None and in_dock not in range(self.tool_count):
                raise ValueError("no such dock")
            return {'tool': tool, 'changing': bool(data.get('changing')),
                    'head_in_dock': in_dock}
        except FileNotFoundError:
            # First start
            return {'tool': None}
        except OSError as e:
            # (no first start: the next write would be over what is in there)
            raise self.printer.config_error("Unable to read %s: %s"
                                            % (self.state_file, str(e)))
        except (ValueError, AttributeError):
            logging.exception("%s: unable to read %s", self.name,
                              self.state_file)
            return {'tool': None, 'changing': True}
    # (dock: the one that the head goes into.  A home out of the last one
    # runs a nozzle into the waste bin, so klippy finds that one noted as
    # head_in_dock if it is stopped before the next write: at the end of
    # a pick or a park, with the head in front of the dock.  From there a
    # home finds its way, see safe_start of corexy_home_refine.py.)
    # is_unsaved: the last write failed, and the file is of before
    is_unsaved = False
    def _write_state(self, tool, changing=False, dock=None):
        if self.auto_retract is not None:
            # (how far the filament of each tool is pulled back)
            self.auto_retract.save()
        self.stored = {'tool': tool, 'changing': changing}
        if self.head_in_dock is not None:
            dock = self.head_in_dock
        elif dock not in self.home_clearance_docks:
            dock = None
        if dock is not None:
            self.stored['head_in_dock'] = dock
        if self.state_file is None:
            return
        tmpname = self.state_file + ".tmp"
        try:
            with open(tmpname, "w") as f:
                json.dump(self.stored, f)
                f.flush()
                os.fsync(f.fileno())
            os.rename(tmpname, self.state_file)
            self.is_unsaved = False
        except (IOError, OSError) as e:
            self.is_unsaved = True
            raise self.printer.command_error(
                "Unable to write %s: %s" % (self.state_file, str(e)))
    # A pick or a park begins.  If that can't be written nothing has moved,
    # and what is in the head is still known
    def _note_change(self, dock_id):
        before = self.stored, self.is_unsaved
        try:
            self._write_state(None, changing=True, dock=dock_id)
        except self.printer.command_error:
            self.stored, self.is_unsaved = before
            raise
        self.verified = False
    def _set_tool(self, tool, head_open=False, dock=None):
        self.tool = tool
        self.verified = True
        self.unknown_nozzle = False
        self.head_open = head_open
        self.lost_count = 0
        if tool is None:
            self.heater.set_temp(0.)
            self.head.set_heater_inhibit("There is no nozzle in the INDX head")
        else:
            # (after a pick that failed, one that was lost is still missing)
            self.notice = None
            self.head.set_heater_inhibit(None)
            if self.applied_offset != self.offsets[tool]:
                self.applied_offset = self.offsets[tool]
                self._sync_bed_mesh()
                self._reset_gcode_position()
        self._write_state(tool, dock=dock)
    def _reset_gcode_position(self):
        self.printer.lookup_object('gcode_move').reset_last_position()
    def _nozzle_present(self, expected):
        if self.head.mcu.is_fileoutput():
            return expected
        self.toolhead.wait_moves()
        return self.head.query_nozzle(self.nozzle_timeout)
    # The same, or None if the head can't tell: Prusa's firmware says that a
    # nozzle which is stuck half way reads like that (verify_nozzle_state of
    # toolchanger_indx.cpp)
    def _read_nozzle(self, expected):
        try:
            return self._nozzle_present(expected)
        except self.printer.command_error:
            if (self.printer.is_shutdown() or self.head.state != "ready"
                or self.head.status.get('nozzle_present') != "unknown"):
                raise
            return None
    # Find out what is in the head - at the start, and after a tool
    # change that did not come to its end
    def _verify_state(self):
        if self.verified:
            return
        if self.head.state != "ready":
            raise self.printer.command_error("The INDX head is not ready")
        stored_tool = self.stored.get('tool')
        if self.stored.get('changing'):
            stored_tool = None
        present = self._nozzle_present(stored_tool is not None)
        if present and stored_tool is None:
            # A nozzle that nothing is known about
            self.tool = None
            self.unknown_nozzle = self.verified = True
            self.head_open = False
            self.head.set_heater_inhibit(None)
            self.gcode.respond_info(
                "The INDX head is holding a nozzle, but the printer doesn't"
                " know which one. " + UNKNOWN_NOZZLE_HELP)
            return
        if stored_tool is not None and not present:
            self.gcode.respond_info(
                "Tool %d was in the INDX head, but there is no nozzle in it"
                " now." % (stored_tool,))
            stored_tool = None
        self._set_tool(stored_tool if present else None)
    def _check_usable(self):
        if self.calibrating is not None:
            raise self.printer.command_error(
                "Dock %d is being calibrated. Run INDX_DOCK_ACCEPT or"
                " INDX_DOCK_ABORT first" % (self.calibrating,))
        self._check_not_in_dock()
        self._verify_state()
        if self.unknown_nozzle:
            raise self.printer.command_error(
                "The INDX head is holding a nozzle, but the printer doesn't"
                " know which one. " + UNKNOWN_NOZZLE_HELP)
    # Not while a dock is calibrated by hand: the X and Y motors are off
    # and the head is in somebody's hand.  For the commands that home
    # without the G28 of machine.cfg, which checks the same.  (The home
    # of INDX_DOCK_ACCEPT itself is made while the changer is busy.)
    def check_not_by_hand(self):
        if self.calibrating is not None and not self.busy:
            raise self.printer.command_error(
                "You can't do this while dock %d is being calibrated by hand."
                " Run INDX_DOCK_ACCEPT or INDX_DOCK_ABORT first"
                % (self.calibrating,))
        if not self.busy:
            self._check_not_in_dock()
    # Nor once the calibration was given up, or a tool change was cut
    # short in the last dock, until somebody says that the head is out of
    # there: nobody else knows
    def _check_not_in_dock(self):
        if self.head_in_dock is not None:
            waits = IN_DOCK_WAITS % (self.head_in_dock,)
            raise self.printer.command_error(
                waits[0].upper() + waits[1:])
    # What is in the head: (there is a nozzle, its tool if that is known)
    def get_held_tool(self):
        has_nozzle = self.verified and (self.tool is not None
                                        or self.unknown_nozzle)
        return has_nozzle, self.tool
    # What a pause notes of its print ([pause_resume]): the tool that it
    # goes on with, and the tool of the g-code that this one serves.  -1:
    # no tool, as after a P0 or before the first one.  None: nobody knows,
    # as after a tool change that failed.
    def get_print_tool(self):
        # (unless a line that its host had sent ahead has picked another one)
        tool = self.lost_tool if self.tool is None else None
        if tool is None:
            change = self.last_change
            if (not self.verified or self.unknown_nozzle
                or (change['id'] and not change['completed'])):
                return None, None
            tool = self.tool
        if tool is None:
            # (or a nozzle fell off that no print was seen to have)
            return (-1 if self.notice is None else None), None
        if self.tool_mapping is None:
            return tool, tool
        return tool, self.tool_mapping.get_gcode_tool(tool)
    # Why that print can't go on with what is in the head now, and what to
    # do, or None.  Nothing is picked for it: a hand may be in the printer.
    # (The tool that its g-code tool was mapped to in the pause is right.)
    def get_resume_problem(self, tool, gcode_tool):
        self._verify_state()
        if self.unknown_nozzle:
            if tool is None:
                return None
            return ("The printer doesn't know which nozzle is in the head. "
                    + UNKNOWN_NOZZLE_HELP)
        if self.tool is None:
            if tool == -1:
                return None
            if tool is None:
                return ("There's no tool in the head. Pick the tool that was"
                        " printing (INDX_PICK_TOOL TOOL=<n>), then resume.")
            return ("The print was paused with tool %d, and there's no tool in"
                    " the head. Make sure the nozzle is in dock %d, pick tool"
                    " %d (INDX_PICK_TOOL TOOL=%d), then resume."
                    % (tool, tool, tool, tool))
        if tool in (None, -1, self.tool):
            return None
        if (gcode_tool is not None and self.tool_mapping is not None
            and self.tool_mapping.get_tool(gcode_tool) == self.tool):
            return None
        return ("The print was paused with tool %d, and tool %d is in the"
                " head. Pick tool %d (INDX_PICK_TOOL TOOL=%d), then resume."
                % (tool, self.tool, tool, tool))
    # Whether the nozzle is in the waste bin (or at its brush), which it
    # enters by G12 S90 and leaves by G12 S91 only
    def is_in_bin(self):
        cleaner = self._nozzle_cleaner()
        return cleaner is not None and bool(cleaner.get_status(
            self.reactor.monotonic())['in_cleaner'])
    # Why the head can't go straight back to a print that was paused with
    # the nozzle in the bin or not, and what to do, or None: the straight
    # line leads through the wall of the bin (#438, #443)
    def get_bin_problem(self, was_in_bin):
        in_bin = self.is_in_bin()
        if in_bin and not was_in_bin:
            return ("The nozzle is in the waste bin. Run G12 S91 to move it"
                    " out, then resume.")
        if was_in_bin and not in_bin:
            return ("The print was paused with the nozzle in the waste bin, and"
                    " it isn't there now. Run G12 S90 to move it back in, then"
                    " resume.")
        return None
    # A T<n> or P0 in a pause that is the print's own: from the rest of a
    # macro that paused it, or from a line that its host had sent behind its
    # own PAUSE or M600.  (After a HOST_PRINT STATE=pause it is somebody at the
    # terminal of the host.)
    def _note_print_change(self):
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if pause_resume is None or not pause_resume.is_paused:
            return
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        gcode_io = self.printer.lookup_object('gcode_io', None)
        host = self.from_host
        if ((sdcard is not None and sdcard.is_cmd_from_sd())
            or (host is not None and not host.paused
                and pause_resume.host_print is not None
                and getattr(gcode_io, 'is_dispatching', False))):
            pause_resume.note_tool()
    # Something else found that the nozzle is gone
    def note_lost_tool(self):
        if self.head.status.get('nozzle_present') == "absent":
            self._handle_lost_tool(self.reactor.monotonic())
    # What a host that prints a file itself tells by its stream: it sends
    # the g-code line by line to the pseudo-terminal of klippy (and not to
    # the API, as a command that its user types there, or as a host that
    # has the printer print a file).  Only moves count, and only a run of
    # them: an idle host still polls (M105), and a command typed in its
    # terminal is a line or two.
    def _init_stream(self):
        # The moves that the pseudo-terminal had at the last check, and
        # how many came in a row while the printer was busy
        self.stream_count = self.stream_run = 0
        # The prints of a host that were seen (#222), and the one that
        # runs or is paused (a HostPrint), or None
        self.host_prints = 0
        self.from_host = None
        # The print job, of a file or of a host (PrintJob)
        self.print_job = PrintJob(self.printer.send_event)
    def _stream_moves(self):
        gcode_io = self.printer.lookup_object('gcode_io', None)
        return getattr(gcode_io, 'moves_read', 0)
    # Whether a host streams a print: since this was last asked, every
    # five seconds
    def _check_stream(self):
        last_count = self.stream_count
        self.stream_count = self._stream_moves()
        printing = self._note_host_print(self.stream_count - last_count,
                                         True)
        self._update_job()
        return printing
    # The printer is no longer busy (idle_timeout "Ready"): the moves that
    # came since the last check came while it was.  A host that sent all
    # of its print between two checks printed too (#278).
    def _handle_not_busy(self, print_time):
        last_count = self.stream_count
        self.stream_count = self._stream_moves()
        self._note_host_print(self.stream_count - last_count, True, True)
        self._update_job()
    # A look at the print job for a section or a macro that asks.  fresh:
    # the moves that came since the last check count too, without a
    # change to what the next check finds.  (A print that a host has
    # just begun is not up to five seconds late for a print that is due
    # now, or for a command that would park its tool, #299.)  A command
    # that was typed in the terminal of such a host, after a G28 or a
    # jog there, is no print by that: only a run of moves is.
    def _look(self, fresh=True):
        if fresh:
            self._note_host_print(self._stream_moves() - self.stream_count)
        self._update_job()
        if self.change_due is not None:
            self._drop_change()
    # Whether a host prints now: it streams moves while the printer is
    # busy.  Each print of a host is counted once, also if it ended
    # before anybody asked.  (A command that is sent to the API moves
    # the printer, but streams nothing.)  A print that is counted stays
    # that one until it is over (_host_print_over): a long move, a host
    # that is slow for a moment, or one that pauses by itself (as
    # OctoPrint's Pause does: it stops sending), sends nothing for a
    # while.
    def _note_host_print(self, moves, keep=False, busy=None):
        eventtime = self.reactor.monotonic()
        if busy is None:
            idle_timeout = self.printer.lookup_object('idle_timeout', None)
            busy = (idle_timeout is not None and idle_timeout.get_status(
                eventtime)['state'] == "Printing")
        run = self.stream_run + moves if busy else 0
        if keep:
            self.stream_run = run
        printing = busy and moves > 0 and run >= HOST_PRINT_MOVES
        host = self.from_host
        if host is not None and self._xy_homed(eventtime):
            host.homed = True
        if printing and host is None:
            self._start_host_print(False)
        elif (host is not None and not busy
              and self._host_print_over(eventtime)):
            self._end_host_print()
        return printing
    # Whether the print of a host is over, with the printer not busy:
    # the motors are off (as at the end of a print, after a cancel in
    # OctoPrint, or after [idle_timeout]), or - when the host did not say
    # that it began - klippy has not paused it and no heater is on.  (A
    # pause in the host alone keeps the heaters on.)
    def _host_print_over(self, eventtime):
        host = self.from_host
        if not self._xy_homed(eventtime):
            # (motors off after the print homed; not yet homed, a print
            # that its host said began is still to come)
            if self.change_due is not None and (
                    self.busy or self.change_due['motors_off']):
                # (the printer itself has given them up)
                return False
            return host.homed or not host.marked
        if host.marked:
            return False
        if self._klippy_paused(eventtime, own=True):
            return False
        pheaters = self.printer.lookup_object('heaters', None)
        if pheaters is None:
            return True
        return not any([heater.get_temp(eventtime)[1] > 0.
                        for heater in pheaters.heaters.values()])
    def _xy_homed(self, eventtime):
        toolhead = self.printer.lookup_object('toolhead', None)
        if toolhead is None:
            return True
        homed = toolhead.get_status(eventtime)['homed_axes']
        return 'x' in homed and 'y' in homed
    # Whether klippy holds a pause.  own: one of the print of the host
    # that there is, not what is left of the pause of one before (#408)
    def _klippy_paused(self, eventtime, own=False):
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if pause_resume is None:
            return False
        status = pause_resume.get_status(eventtime)
        return status['is_paused'] and not (own and status.get('print_gone'))
    # (marked: its host said so with HOST_PRINT.  begins: that it begins now,
    # and not that it was there already.  It is noted as marked before
    # anybody is told of it: who looks at it then would find a print that is
    # over, with X and Y not homed or all heaters off)
    def _start_host_print(self, marked, begins=None):
        if self.from_host is not None:
            self._end_host_print()
        self.host_prints += 1
        self.from_host = HostPrint(self.host_prints, marked,
                                   self._xy_homed(self.reactor.monotonic()))
        self._update_job()
        self.printer.send_event("indx_toolchanger:host_print", "start",
                                marked if begins is None else begins)
    # (what was read of it by now is no run of moves of the next print)
    def _close_host_print(self):
        if self.from_host is not None:
            self._end_host_print()
        self.stream_count = self._stream_moves()
        self.stream_run = 0
        self._update_job()
    def _end_host_print(self):
        marked = self.from_host.marked
        self.from_host = None
        self.stream_run = 0
        self._update_job()
        self.printer.send_event("indx_toolchanger:host_print", "end",
                                marked)
    # The print job as it is now: a file that print_stats prints or has
    # paused, else a print of a host.  (A host that hands its print to
    # the virtual SD card, below, has the file's from then on; what is
    # left of its own after the file is another one.)  Paused: as
    # print_stats says, or for a host's as the host said, or by klippy
    # (PAUSE, M600).
    def _update_job(self):
        self.print_job.update(self._find_job)
    def _find_job(self):
        eventtime = self.reactor.monotonic()
        print_stats = self.printer.lookup_object('print_stats', None)
        file_count = None
        if print_stats is not None:
            status = print_stats.get_status(eventtime)
            file_count = status.get('job_count')
            if status['state'] in ("printing", "paused"):
                return ("file", file_count), status['state'], file_count
        host = self.from_host
        if host is None:
            return None, "none", file_count
        state = "printing"
        if host.paused or self._klippy_paused(eventtime, own=True):
            state = "paused"
        return ("host", host.number), state, file_count
    # The print job for other sections: (number, source, state), as in
    # PrintJob, up to date (see _look)
    def current_job(self, fresh=True):
        self._look(fresh)
        job = self.print_job
        return job.number, job.source, job.state
    # How many pauses of prints there were since klippy started, whatever
    # paused them (PAUSE, M25, M600, a sensor, a host), and a file that stops
    # for its cancel.  A print that is paused already is not paused again.
    def _count_pauses(self):
        count = self.print_job.host_pauses
        print_stats = self.printer.lookup_object('print_stats', None)
        if print_stats is not None:
            status = print_stats.get_status(self.reactor.monotonic())
            count += status.get('pause_count', 0)
        return count
    # The number of the pause that the print is in now, or None: it tells
    # that one from the next one of the same print.  (is_due: a file is in one
    # that is counted in a moment)
    def current_pause(self, is_due=False):
        self._look(False)
        if is_due:
            return self._count_pauses() + 1
        if self.print_job.state != "paused":
            return None
        return self._count_pauses()
    # Whether what somebody saw in a print (job: what current_job() gave then)
    # still is about the one that there is, for who had to wait since: the
    # mutex of g-code may take that long.  Without a print it was: whether
    # there is still none
    def is_same_job(self, job):
        number, source, state = self.current_job()
        return number == job[0] and (state == "none") == (job[2] == "none")
    # Whether there is a print to pause: a file that the printer prints,
    # or one of such a host that is not paused - then as a filament
    # sensor of klippy tells it, by a printer that is moving.  A file
    # that is paused is the print, also for a host that handed it over
    # (#404).  A file with a line that has failed is none any more, also while
    # its on_error_gcode still waits for its turn.
    def _is_printing(self):
        eventtime = self.reactor.monotonic()
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        if getattr(sdcard, 'failing', False):
            return False
        print_stats = self.printer.lookup_object('print_stats', None)
        if print_stats is not None:
            state = print_stats.get_status(eventtime)['state']
            if state in ("printing", "paused"):
                return state == "printing"
        if self.from_host is None or self.from_host.paused:
            return False
        idle_timeout = self.printer.lookup_object('idle_timeout', None)
        return (idle_timeout is not None
                and idle_timeout.get_status(eventtime)['state'] == "Printing")
    # Whether a host that has said that it prints has nothing to send now (it
    # is slow): the printer is idle then, and the next line may come any time
    def _is_host_waiting(self):
        return (self.from_host is not None and self.from_host.marked
                and self.current_job(False)[1:] == ("host", "printing"))
    # For other sections, as the filament sensors
    def is_printing(self):
        self._update_job()
        return self._is_printing()
    # The tool in the head is one that the print uses: its g-code picked it
    # (T<n>, also when it was in the head already), or a spool join did.  So
    # is one that g-code feeds filament with (note_e_move): a print without
    # a T<n>, or one of a host that was taken for a print only after it.
    # One that was merely left in the head before the print is not, nor one
    # that the printer picks by itself (for the lever of the chamber vent):
    # that it has no filament stops nobody's print.
    def note_print_tool(self):
        self._look()
        self.print_tool = (self.print_job.number, self.tool)
    def is_print_tool(self, tool):
        self._update_job()
        return self.print_tool == (self.print_job.number, tool)
    # A print that runs or is paused: of a file, or of a host - also
    # what is left of a host's print after the file that it handed it
    # to, which is no job of its own, until its host says that it ended.
    # And a pause of klippy with neither (bare_pause): PAUSE typed at
    # idle, or one that is left of a print that a host cancelled.  That
    # holds the place to go back to, but it is no print (#262).
    def _print_or_pause(self, bare_pause=True):
        if self.print_job.state != "none" or self.from_host is not None:
            return True
        return bare_pause and self._klippy_paused(self.reactor.monotonic())
    # For other sections, which have to know of a print that a host
    # streams line by line as well: print_stats says "standby" for that.
    # (They may look more often than this checks the stream.)  fresh: as
    # for _look.  bare_pause: a pause with no print counts.
    def print_or_pause(self, fresh=True, bare_pause=True):
        self._look(fresh)
        return self._print_or_pause(bare_pause)
    # A pause of klippy with no print, and what a refusal "while a print
    # is running or paused" adds for it: how to end it
    def pause_without_print(self, fresh=True):
        self._look(fresh)
        return self._print_or_pause() and not self._print_or_pause(False)
    def pause_hint(self, fresh=True):
        return PAUSE_HINT if self.pause_without_print(fresh) else ""
    # Whether a print of a host runs or is paused, for a print of the
    # virtual SD card that is to start or go on: that would be a second
    # job (#273).  None, "running" or "paused".  handoff (M24): a host
    # that announced its print and has sent no move since, and that
    # sends the M24 itself, hands its print to the SD card (OctoPrint's
    # Print from SD: its start script, then M23 and M24).
    def host_job(self, handoff=False):
        self._look()
        host = self.from_host
        if host is None:
            return None
        if host.paused:
            return "paused"
        # (moves that ran, not that were read: a move read with the M24
        # has run before it; and the M24 is a line of the pseudo-terminal
        # itself, not one of the API while such a line waits)
        gcode_io = self.printer.lookup_object('gcode_io', None)
        if (handoff and host.marked
            and getattr(gcode_io, 'moves_run', 0) == host.mark_moves
            and getattr(gcode_io, 'is_dispatching', False)):
            return None
        return "running"
    # Whether a line of the pseudo-terminal is not to run any more: it is one
    # of a print of a host (or of what somebody typed there) that is being
    # stopped, or was cancelled when the line waited for its turn (#445).
    # The host learns of it only then (action:cancel).  (GCodeIO asks right
    # before each line runs)
    def is_line_stopped(self, line, cancelled=False):
        if ((cancelled or (soft_cancel.is_aborting(self.printer)
                           and self.current_job(False)[1] != "file"))
            and not self._runs_in_a_stop(line)
            and not self._is_heater_off(line)):
            return True
        self.line_start = self._get_line_start()
        self.line_in_pause = (
            (self.from_host is not None and self.from_host.paused)
            or getattr(self.printer.lookup_object('pause_resume', None),
                       'is_paused', False))
        if not self.line_in_pause:
            self.moves_at_pause = self._count_moves()
        return False
    def _count_moves(self):
        return getattr(self.printer.lookup_object('gcode_io', None),
                       'moves_run', 0)
    # Whether the host prints on in a pause of klippy: it was resumed there
    # alone, or this is its next print and the pause one that nobody has ended.
    # (Fewer moves may be a jog)
    def _has_gone_on(self):
        return self._count_moves() - self.moves_at_pause >= HOST_PRINT_MOVES
    def _runs_in_a_stop(self, line):
        name = self.gcode.get_command_name(line)
        if name == 'HOST_PRINT':
            gcmd = self.gcode.get_single_command(line)
            try:
                self.gcode._get_extended_params(gcmd)
            except self.printer.command_error:
                return False
            name += " " + gcmd.get('STATE', "").upper()
        return name in RUNS_IN_A_STOP
    # (the end of a host's print may be behind a line that failed)
    def _is_heater_off(self, line):
        gcmd = self.gcode.get_single_command(line)
        if gcmd is None or gcmd.get_command() not in ('M104', 'M140'):
            return False
        try:
            return gcmd.get_float('S', 0.) == 0.
        except self.printer.command_error:
            return False
    # Whether an error is one to the host as well: of this line of it, or None
    # for one of somebody else (a button of a screen, a timer).  OctoPrint ends
    # its print for it, whatever it was about: it cancels it, or disconnects,
    # also while it pauses or resumes (it counts as paused once the line that
    # it waits for has its "ok").  So the error of somebody else is a message
    # to it, and so is one of its own that leaves the print paused, as of a
    # RESUME that is refused.  A line of the print that ran in the pause all
    # the same, as of a host that goes on by itself, is missing in the print.
    # (A file that a host prints from the SD card ends with its error)
    def is_error_for_host(self, line):
        source, state = self.current_job(False)[1:]
        if source == "file":
            return True
        if line is None:
            return False
        return (state != "paused"
                or (self.line_in_pause and self.gcode.get_command_name(line)
                    not in ABOUT_A_PAUSE))
    # Those that waited have run: where they left the nozzle the next one
    # goes on from
    def note_lines_over(self):
        self.line_in_bin = self.toolhead is not None and self.is_in_bin()
    # Whether that is still so, for a pause that lets the next lines run first.
    # (A script for a runout, say, may have failed in the waste bin or in a
    # dock.  The pause takes the nozzle out of the bin by its exit, and a line
    # of the print would lead through the wall)
    def is_at_print(self):
        return (self.head_in_dock is None
                and (self.line_in_bin or not self.is_in_bin()))
    # Where a line begins, and how its numbers count: G91, M83 and G92.  (A
    # tool change that failed may have taken the head back to its place.
    # Before klippy is ready there is no head, and no print)
    def _get_line_start(self):
        if self.toolhead is None:
            return None, None, None
        pos = self.toolhead.get_position()
        move = self.printer.lookup_object('gcode_move', None)
        absolute_extrude = getattr(move, 'absolute_extrude', True)
        base = list(getattr(move, 'base_position', (0., 0., 0., 0.)))
        zero = place = None
        if absolute_extrude:
            zero = getattr(move, 'zero_count', 0)
            place = round((pos[3] - base[3])
                          / getattr(move, 'extrude_factor', 1.), 6)
        return ((pos[:3], self._homed_axes(), self.counts['failed_changes'],
                 getattr(move, 'absolute_coord', True), absolute_extrude,
                 base[:3]), zero, place)
    # Whether the next line would begin somewhere else than this one did.
    # (Filament that was fed is no other place, but for a G92 with it)
    def _has_left_place(self):
        if self.line_start is None:
            return True
        (then, zero, place), now = self.line_start, self._get_line_start()
        return then != now[0] or (zero != now[1] and place != now[2])
    # Whether a line of the print whose end came late, after a pause had begun,
    # would run in that pause: from where the head is parked, and not at its
    # place in the print, which can't go on without it (#497)
    # (an empty line or a comment is nothing that could be missing)
    def is_line_late(self, line):
        name = self.gcode.get_command_name(line)
        return (self.line_in_pause and name != ""
                and self.current_job(False)[1:] == ("host", "paused")
                and not self._runs_in_a_stop(line)
                and name not in ABOUT_A_PAUSE)
    # That line has failed, and the host was told.  Its next lines go on from
    # where the print was.  If this one has moved the head and left it
    # somewhere - at a dock, in the waste bin, down at the bed, not homed, or
    # on the way of an arc that leads out of the work area (#498) - if it has
    # left G91 or a G92 behind, or if a tool change failed in it, they can't:
    # the print is stopped, and no line runs that was read by now (#481).
    # (A move that is refused as a whole stops nothing, nor does one of G91 of
    # which the mesh of the bed has made a part: it may be a jog, in a pause
    # that the host has told nobody of.)
    # Nor do they run while a print is paused, or while somebody may have a hand
    # at a tool: the line that failed was to begin the print or to let it go on,
    # whatever is wrong with it (#500).  What was sent behind it about that
    # pause does: it is no part of a print, unless that line was about the pause
    # as well.  (While klippy still holds the pause of a print that is gone,
    # only a line of that kind counts: any other is one of the next print.  The
    # same if the host prints on in the pause: it is not to be paused again for
    # a line that changes nothing.)
    # (A stop or a cancel that is under way does that itself.  A move is none
    # of these: a host may move the head in a pause of its own.)
    def note_failed_line(self, line, is_late=False):
        if self.printer.is_shutdown() or soft_cancel.is_aborting(self.printer):
            return
        source, state = self.current_job()[1:]
        now = self.reactor.monotonic()
        name = self.gcode.get_command_name(line)
        if (source, state) == ("host", "printing"):
            is_jog = name in MOVES and not getattr(
                self.printer.lookup_object('gcode_move', None),
                'absolute_coord', True)
            if ((self._has_left_place() and not is_jog)
                or self.get_hands_on() is not None):
                self._stop_host_print()
        elif is_late and self.is_line_late(line):
            self._stop_host_print()
        elif name in MOVES:
            return
        elif (state == "paused" and name not in ABOUT_A_PAUSE
              and self.get_unfinished() is None and self._has_gone_on()
              and not self._has_left_place()):
            return
        elif (state == "paused" or self.get_unfinished() is not None
              or (name in ABOUT_A_PAUSE and self._klippy_paused(now))):
            # (a print that was paused before it had a run of moves is not
            # known yet, and may go on)
            is_print = state != "none" or self._klippy_paused(now, own=True)
            self._stop_host("paused" if is_print else "cancel",
                            ('CANCEL_PRINT',) if name in ABOUT_A_PAUSE
                            else ABOUT_A_PAUSE)
    def _stop_host_print(self):
        logging.info("%s: the print of the host is stopped", self.name)
        # (what turns them off may be among the lines that are left out)
        self.printer.lookup_object('heaters').turn_off_all_heaters()
        self._stop_host("cancel")
        try:
            self.printer.send_event("pause_resume:cancel_host_print")
        except Exception:
            # (an error in here would stop klippy)
            logging.exception("%s: the end of the host's print", self.name)
    # A line of the host fails, and its print can't go on: what it has sent
    # after that line was sent before it could know.  (until: what of that ends
    # the stop, and runs)
    def _stop_host(self, action, until=('CANCEL_PRINT',)):
        gcode_io = self.printer.lookup_object('gcode_io', None)
        if getattr(gcode_io, 'is_dispatching', False):
            gcode_io.cancel_lines(until)
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if pause_resume is not None and action == "cancel":
            pause_resume.note_host_canceled()
        self.told_paused = action == "paused"
        self.gcode.respond_info("action:%s" % (action,))
    # A line of the host was to let its print go on, and klippy still holds
    # the pause: its next lines are for a print that goes on
    def note_still_paused(self):
        gcode_io = self.printer.lookup_object('gcode_io', None)
        if (getattr(gcode_io, 'is_dispatching', False)
            and not self.printer.is_shutdown()
            and self.current_job(False)[2] == "paused"):
            self._stop_host("paused")
    # RESUME has told the host to go on, which it does without a word: a pause
    # of its own (after which somebody changed the filament here, say) is over
    # as well
    def note_host_resumed(self):
        if self.from_host is not None:
            self.from_host.paused, self.from_host.pause_temp = False, 0.
            self._update_job()
    # The print of a host that runs or is paused, by its number (as
    # host_prints counts them), or None: for a pause, that belongs to it
    # (look: it may have begun or ended since the last look)
    def get_host_print(self, look=True):
        if look:
            self._look()
        return None if self.from_host is None else self.from_host.number
    # Whether somebody may have a hand at a tool or at the head: None, or
    # what waits for them, and how to end it.  All that moves the head or a
    # tool, or lets something else move it, asks here and nowhere else, and
    # goes by what waits alone: not by who asks (a host, a console, a macro),
    # by whether a print is announced or by whether klippy holds its pause
    # (#395, #396, #401, #402).  No print starts while something waits, of a
    # file (#297) or of a host, so what waits in a print is its own.
    def get_hands_on(self):
        for name, waits in self.get_questions():
            return waits
        return None
    # The same before a print starts, for which what is left of a row of
    # loads after one that failed counts too.  (It waits for nobody's hand,
    # but it would go on after the print.)
    def get_unfinished(self, fresh=True):
        for name, waits in self.get_questions(rows=True, fresh=fresh):
            return waits
        return None
    # The same for the start of a print, which has to wait for a nozzle that
    # the head has lost as well: somebody puts that back by hand.  (What
    # picks it up again, or says what is in the head, does not ask this.)
    def get_start_problem(self):
        waits = self.get_unfinished()
        if waits is None and self.unknown_nozzle:
            waits = ("the printer doesn't know which nozzle is in the head. "
                     + UNKNOWN_NOZZLE_HELP[:-1])
        elif waits is None and self.notice is not None:
            waits = "%s%s. %s" % (self.notice[0].lower(), self.notice[1:],
                                  LOST_NOZZLE_HELP[:-1])
        return waits
    # The same for each that waits, the innermost first: (its macro, or
    # "dock" for a dock that is calibrated by hand, "aside" for a head
    # that was left in one; what waits, and how to end it).  (A macro that
    # the configuration does not have waits for nothing.)  fresh: as for
    # _look.
    def get_questions(self, rows=False, fresh=True):
        eventtime = self.reactor.monotonic()
        questions = []
        waits = self.get_change_waits(fresh)
        if waits is None:
            waits = self._get_left_change()
        if waits is not None:
            questions.append(("M600", waits))
        # (looked at last: the print that it belongs to may just have ended)
        waits = self._get_due_text()
        if waits is not None:
            questions.insert(0, ("change", waits))
        for name, variables, waits in HANDS_ON_MACROS:
            macro = self.printer.lookup_object("gcode_macro " + name, None)
            if macro is None:
                continue
            status = macro.get_status(eventtime)
            for variable in variables:
                value = status.get(variable)
                if (value and str(value).lower() != "none"
                    and (rows or variable != "loads")):
                    questions.append((name, waits))
                    break
        if self.calibrating is not None:
            questions.append((
                "dock", "dock %d is being calibrated by hand. Run"
                " INDX_DOCK_ACCEPT or INDX_DOCK_ABORT to end that"
                % (self.calibrating,)))
        elif self.head_in_dock is not None:
            questions.append(("aside",
                              IN_DOCK_WAITS % (self.head_in_dock,)))
        return questions
    # The tool that LOAD_FILAMENT has fed and is not done with (it asks
    # whether filament came out, or feeds again), or None
    def get_fed_tool(self):
        macro = self.printer.lookup_object("gcode_macro LOAD_FILAMENT", None)
        if macro is None:
            return None
        status = macro.get_status(self.reactor.monotonic())
        if status.get('active') and status.get('fed'):
            return status.get('tool')
        return None
    # Whether the pause of klippy with this number (pause_count) still
    # waits for the filament change of its print (M600), wherever the
    # nozzle is: None, or why and how it goes on, for the refusal of
    # RESUME (#328).
    def get_pause_waits(self, pause_count):
        waits = self.get_change_waits()
        if waits is not None:
            return waits
        change = self._get_change()
        if not change.get('step') or change.get('pause') != pause_count:
            return None
        number, source, state = self.current_job()
        if state == "none" or change.get('job') != number:
            # (a host ended its print, or began the next one, #274)
            return ("the print that the filament change belongs to is over."
                    " Run CLEAR_PAUSE to end the pause")
        # The last moves of a change, once its prompt was answered, need
        # nobody: only the way out of the bin is left, if they stopped
        # (M600 does them again)
        cleaner = self._nozzle_cleaner()
        if cleaner is not None and cleaner.get_status(
                self.reactor.monotonic())['in_cleaner']:
            return ("the last moves of the filament change were interrupted,"
                    " and the nozzle is in the waste bin. Run M600 and answer"
                    " its question again. Or run G12 S91 to move the nozzle"
                    " out, then RESUME to continue the print")
        return None
    def _get_change(self):
        macro = self.printer.lookup_object("gcode_macro M600", None)
        if macro is None:
            return {}
        return macro.get_status(self.reactor.monotonic())
    # Whether the filament change of the print that there is now needs
    # somebody yet, and a hand may be at its tool: None, or what waits.
    # (Whether klippy still holds its pause or not: a macro may have
    # cleared that, #373.)
    def get_change_waits(self, fresh=True):
        change = self._get_change()
        number, source, state = self.current_job(fresh)
        if (change.get('step') in (None, "", "resuming") or state == "none"
            or change.get('job') != number):
            return None
        return ("the filament change isn't finished. Answer its prompt, or run"
                " M600 to continue it")
    # The filament change of a print that is over, as its host said, while
    # klippy still holds the pause of that change: nobody has answered it,
    # and the nozzle is where it was.  None, or what waits.
    def _get_left_change(self):
        change = self._get_change()
        eventtime = self.reactor.monotonic()
        if (change.get('step') in (None, "", "resuming")
            or not self._klippy_paused(eventtime)):
            return None
        pause_resume = self.printer.lookup_object('pause_resume')
        status = pause_resume.get_status(eventtime)
        if change.get('pause') != status['pause_count']:
            return None
        return ("the filament change of a finished print is still waiting for"
                " an answer. Run CLEAR_PAUSE or CANCEL_PRINT to end it")
    # A host that streams a print may say when it starts, is paused,
    # resumed and ends (its own scripts, as OctoPrint's GCODE scripts):
    # then the print is known from its first line on, also through a
    # pause in the host that stops the stream, until it ends.  TEMP of a
    # pause: what the nozzle was heated to before [idle_timeout] switched
    # it off (idle_timeout.cfg); resume heats it to that again (#277).
    cmd_HOST_PRINT_help = ("Tell the printer that a print streamed by a host"
                           " is starting, pausing, resuming or ending")
    def cmd_HOST_PRINT(self, gcmd):
        state = gcmd.get('STATE').lower()
        if state not in HOST_PRINT_STATES:
            raise gcmd.error("HOST_PRINT STATE must be one of %s"
                             % (", ".join(HOST_PRINT_STATES),))
        # (before anything changes: a command that is refused begins and
        # marks no print, #305)
        pause_temp = gcmd.get_float('TEMP', 0., minval=0.)
        if not math.isfinite(pause_temp):
            raise gcmd.error("HOST_PRINT: TEMP=%s isn't a number"
                             % (pause_temp,))
        gcode_io = self.printer.lookup_object('gcode_io', None)
        pause_resume = self.printer.lookup_object('pause_resume', None)
        moves_run = getattr(gcode_io, 'moves_run', 0)
        # Not while somebody may have a hand at a tool, as for a print of
        # a file.  The host is told to stop as well: what it would send
        # next are moves, which nothing else looks at.
        if state == 'start':
            waits, told = self.get_start_problem(), "cancel"
        elif state == 'resume' or (state == 'pause'
                                   and self.from_host is None):
            # (a pause of a print that was not seen yet would begin one
            # here: PAUSE and M600 of a print are let in, and the buttons
            # of what waits are not)
            waits, told = self.get_hands_on(), "paused"
        else:
            waits = None
        if waits is not None:
            self._stop_host(told)
            raise gcmd.error("HOST_PRINT STATE=%s: %s." % (state, waits))
        if state == 'start':
            self._start_host_print(True)
            self.from_host.mark_moves = moves_run
        elif state == 'end':
            self._close_host_print()
            return
        else:
            # (a print that was not seen yet: the host says that it runs,
            # not that it begins now)
            if self.from_host is None:
                self._start_host_print(True, begins=False)
            host = self.from_host
            host.marked = True
            if state == 'resume':
                host.mark_moves = moves_run
            if state == 'pause':
                if pause_temp > 0.:
                    host.pause_temp = pause_temp
            elif host.pause_temp > 0.:
                # (a target that was set higher in the pause stays)
                eventtime = self.reactor.monotonic()
                temp = max(self.heater.get_temp(eventtime)[1],
                           host.pause_temp)
                gcmd.respond_info("Heating the nozzle back to %d C before the"
                                  " print continues" % (round(temp),))
                try:
                    self.gcode.run_script_from_command("M109 S%.1f" % (temp,))
                except self.printer.command_error:
                    self.note_still_paused()
                    raise
                host.pause_temp = 0.
            # (a pause of klippy: RESUME checks what has to be right for the
            # print to go on, takes the head back, and says why if it doesn't)
            was_held = pause_resume is not None and pause_resume.is_paused
            if (state == 'resume' and pause_resume is not None
                and not pause_resume.resume_for_host(host.number)):
                return
            # (a pause of klippy that is over by now was another one)
            self._update_job()
            host.paused = state == 'pause'
            # (a line that it had sent before this one has failed, and it was
            # told that its print stays paused.  A RESUME that has ended the
            # pause has said that itself)
            if (state == 'resume' and self.told_paused
                and not (was_held and not pause_resume.is_paused)):
                self.gcode.respond_info("action:resumed")
        self.told_paused = False
        self._update_job()
    def _lost_tool_event(self, eventtime):
        self._check_stream()
        if (self.busy or not self.get_held_tool()[0]
            or self.head.state != "ready"
            or self.head.status.get('nozzle_present') != "absent"):
            self.lost_count = 0
            return eventtime + LOST_TOOL_CHECK_TIME
        self.lost_count += 1
        if self.lost_count >= LOST_TOOL_CHECK_COUNT:
            self.reactor.register_callback(self._handle_lost_tool)
        return eventtime + LOST_TOOL_CHECK_TIME
    def _handle_lost_tool(self, eventtime):
        held = self.get_held_tool()
        if self.busy or not held[0]:
            return
        # (before the wait below, which may be for that g-code: its print may be
        # over then, and the next one looks at the head itself)
        number, source, state = self.current_job()
        # Stop heating at once - the rest has to wait for the g-code
        # that is running
        self.heater.set_temp(0.)
        self.head.set_heater_inhibit("There is no nozzle in the INDX head")
        with self.gcode.get_mutex():
            if (self.busy or self.get_held_tool() != held
                or self.printer.is_shutdown()):
                return
            if self.change_due is not None:
                # The nozzle that couldn't be parked is out of the head: that
                # is what the prompt asks for
                self._take_out(held[1])
                return
            self.counts['lost_nozzles'] += 1
            try:
                self._set_tool(None)
            except self.printer.command_error as e:
                logging.exception("%s: lost tool", self.name)
            self.gcode.respond_raw(
                "!! The INDX head lost its nozzle (%s)"
                % ("the printer didn't know which one" if held[1] is None
                   else "tool %d" % (held[1],),))
            # For a screen - stays until the head holds a tool again
            self.notice = "The head lost its nozzle"
            if held[1] is not None:
                self.notice = "The head lost the nozzle of T%d" % (held[1],)
            pause_resume = self.printer.lookup_object('pause_resume', None)
            if (pause_resume is not None
                and (self.is_printing() or self._is_host_waiting())
                and (state == "none"
                     or self.current_job(False)[0] == number)):
                # (the pause notes the tool, which is the print's)
                self.lost_tool = held[1]
                try:
                    # (the mutex of g-code is held here)
                    self.gcode.run_script_from_command("PAUSE")
                except self.printer.command_error as e:
                    logging.exception("%s: pause", self.name)
                finally:
                    self.lost_tool = None
                if pause_resume.is_paused:
                    self.printer.send_event("indx_beeper:needs_user")

    # Temperatures - each tool has its own target, but only the nozzle
    # in the head is heated
    def _set_heater(self, temp, wait=False):
        pheaters = self.printer.lookup_object('heaters')
        pheaters.set_temperature(self.heater, temp, wait)
    def cmd_M104(self, gcmd, wait=False):
        temp = gcmd.get_float('S', 0.)
        tool = self._map_tool(gcmd.get_int('T', None, minval=0,
                                           maxval=self.tool_count - 1))
        self._set_target(gcmd, tool, temp, wait)
    # M109 as in Prusa's firmware: S sets the target and waits for the
    # nozzle to heat up to it, R waits for it to cool down to it as
    # well, and C waits for the nozzle to get to a temperature on its
    # way up without a change of the target.  (Without these two a
    # "M109 C200" would be a target of zero: the g-code of a tool change
    # is full of them.)
    def cmd_M109(self, gcmd):
        tool = self._map_tool(gcmd.get_int('T', None, minval=0,
                                           maxval=self.tool_count - 1))
        in_head = tool is None or tool == self.tool
        reach = gcmd.get_float('C', None)
        cool = gcmd.get_float('R', None)
        for name, value in (('C', reach), ('R', cool)):
            if value is not None and not math.isfinite(value):
                raise gcmd.error("M109 %s%s: not a number" % (name, value))
        if gcmd.get_float('S', None) is not None or (reach is None
                                                     and cool is None):
            self.cmd_M104(gcmd, wait=True)
        elif cool is not None:
            self._set_target(gcmd, tool, cool, False)
            # (R0 turns the heater off, and there is nothing to wait for)
            if in_head and cool > 0.:
                self._wait_nozzle(cool, both_ways=True)
        elif in_head:
            self._wait_nozzle(reach, both_ways=False)
    def _wait_nozzle(self, temp, both_ways):
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        while not self.printer.is_shutdown():
            soft_cancel.check_abort(self.printer)
            now = self.reactor.monotonic()
            cur, target = self.heater.get_temp(now)
            if cur >= temp - WAIT_TEMP_TOLERANCE and (
                    not both_ways or cur <= temp + WAIT_TEMP_TOLERANCE):
                return
            if not target or (cur < temp
                              and target < temp - WAIT_TEMP_TOLERANCE):
                # It is not being heated to there, or was turned off
                # while it cooled down: nothing to wait for
                return
            self.reactor.pause(now + WAIT_TEMP_INTERVAL)
        raise self.printer.command_error("Printer is shutdown")
    cmd_SET_INDX_TOOL_TEMPERATURE_help = (
        "Set the temperature of a tool of the printer")
    def cmd_SET_INDX_TOOL_TEMPERATURE(self, gcmd):
        # Unlike M104, this is not for the tool of a g-code file: no
        # tool mapping
        temp = gcmd.get_float('TARGET', 0.)
        tool = gcmd.get_int('TOOL', None, minval=0,
                            maxval=self.tool_count - 1)
        self._set_target(gcmd, tool, temp, False)
    def cmd_SET_HEATER_TEMPERATURE(self, gcmd):
        self._set_target(gcmd, None, gcmd.get_float('TARGET', 0.), False)
    def _set_target(self, gcmd, tool, temp, wait):
        # (klippy's get_float takes "nan" and "inf", and every range
        # check is false for a NaN: the head would be asked for its
        # highest target)
        if not math.isfinite(temp):
            raise gcmd.error("Requested temperature (%s) is not a number"
                             % (temp,))
        if tool is None:
            tool = self.tool
        if tool is None or tool != self.tool:
            max_temp = self.head.get_max_target_temp()
            if temp and (temp < self.heater.min_temp or temp > max_temp):
                raise gcmd.error(
                    "Requested temperature (%.1f) out of range (%.1f:%.1f)"
                    % (temp, self.heater.min_temp, max_temp))
            if tool is not None:
                self.targets[tool] = temp
            elif temp and not self.unknown_nozzle:
                raise gcmd.error("There is no nozzle in the INDX head")
            else:
                # A nozzle that is not known has no target to keep
                self._set_heater(temp, wait)
            return
        self._set_heater(temp, wait)
        self.targets[tool] = temp

    # Motion helpers
    def _move(self, x=None, y=None, z=None, speed=None):
        self.toolhead.manual_move([x, y, z], speed)
    def _homed_axes(self):
        curtime = self.reactor.monotonic()
        return self.toolhead.get_status(curtime)['homed_axes']
    # (the homing script of the printer moves with G90 and at its own speed:
    # what the print has said of these stays)
    def _home_xy(self):
        gcode_move = self.printer.lookup_object('gcode_move')
        absolute, speed = gcode_move.absolute_coord, gcode_move.speed
        # While the homing script itself runs - it picks tool 0 for a home
        # of Z, and a pick that is tried again homes - a G28 is klippy's
        # own: each axis once, with no safe start and nothing measured.
        # The home of that script is COREXY_HOME, where there is one
        script = "G28 X Y"
        override = self.printer.lookup_object('homing_override', None)
        if (override is not None and override.in_script
            and self.printer.lookup_object('corexy_home_refine',
                                           None) is not None):
            script = "COREXY_HOME"
        try:
            self.gcode.run_script_from_command(script)
        finally:
            gcode_move.absolute_coord, gcode_move.speed = absolute, speed
    def _ensure_xy_homed(self):
        homed_axes = self._homed_axes()
        if 'x' in homed_axes and 'y' in homed_axes:
            return
        if not self.home_if_needed:
            raise self.printer.command_error("Must home X and Y first")
        self._home_xy()
    # In front of the last dock the head has the waste bin beside it
    # and the back of the printer behind it, and a home goes back first.
    # A head that is left there is homed into that once the motors have
    # been off or klippy has started anew - an ordinary G28, that knows
    # nothing of where the head is.  Prusa's firmware steps aside there
    # before it homes (ensure_tool_homeable); here the head does not
    # stay there after a tool change.
    def _leave_last_dock(self):
        pos = self.toolhead.get_position()
        self._move(x=pos[0] - self.home_clearance,
                   speed=self.travel_speed)
    def _rehome_xy(self, tool):
        # After a failed attempt - the motors may have lost steps
        pos = self.toolhead.get_position()
        if tool in self.home_clearance_docks:
            self._move(x=pos[0] - self.home_clearance,
                       speed=self.travel_speed)
        # (what a G92 of the print has called the places of X and Y is lost
        # with a home, and nobody has asked for this one)
        gcode_move = self.printer.lookup_object('gcode_move')
        names = gcode_move.base_position[:2]
        try:
            self._home_xy()
        finally:
            gcode_move.base_position[:2] = names
    def _get_dock(self, tool):
        dock = self.docks[tool]
        if dock is None:
            raise self.printer.command_error(
                "Dock %d isn't calibrated. Run INDX_DOCK_CALIBRATE DOCK=%d"
                " first"
                % (tool, tool))
        return dock
    def _is_near_nominal(self, tool, pos):
        return all([abs(p - n) <= self.dock_tolerance + EPSILON
                    for p, n in zip(pos, self.nominal_docks[tool])])
    def is_xy_homed(self):
        homed_axes = self._homed_axes()
        return 'x' in homed_axes and 'y' in homed_axes
    # Whether the head may go from where it is to over the bed: known where
    # it is, and not in a dock.  By the docks as they were calibrated (with
    # none of them calibrated yet, by where they are expected): from the
    # front of the one with the smallest Y on, wherever along X the head
    # is.  A pick or a park ends at the front of its own dock, and the head
    # goes on along the docks from there - the step aside from the last
    # one, a jog - past docks whose front is a little further on: it is in
    # none of those for that.  (As _park_head of indx_tool_offset.py has
    # it.)
    def is_out_of_docks(self):
        if self.head_in_dock is not None or not self.is_xy_homed():
            return False
        pos = self.toolhead.get_position()
        docks = [dock for dock in self.docks if dock is not None]
        front = min([dock[1] for dock in docks or self.nominal_docks])
        return pos[1] >= front + self.safe_y_offset - EPSILON
    # A nozzle that is in the waste bin, or beside it, does not get to
    # where it is to go in a straight line (indx_nozzle_cleaner.py,
    # clear_way).  A head without a nozzle passes over the bin.
    def _has_nozzle(self):
        return self.tool is not None or self.unknown_nozzle
    def _nozzle_cleaner(self):
        return self.printer.lookup_object('indx_nozzle_cleaner', None)
    def _clear_bin(self, target_x):
        cleaner = self._nozzle_cleaner()
        if cleaner is not None and self._has_nozzle():
            cleaner.clear_way(target_x)
    def _goto_dock_front(self, dock):
        self._clear_bin(dock[0])
        # The docks may only be approached and left straight along Y
        safe_y = dock[1] + self.safe_y_offset
        pos = self.toolhead.get_position()
        if pos[1] < safe_y - EPSILON and abs(pos[0] - dock[0]) > EPSILON:
            self._move(y=safe_y, speed=self.dock_speed)
        self._move(x=dock[0], y=safe_y, speed=self.travel_speed)

    # The lock
    def _lookup_tmc(self, stepper_name):
        for name, obj in self.printer.lookup_objects():
            parts = name.split()
            if (len(parts) == 2 and parts[0].startswith('tmc')
                and parts[1] == stepper_name):
                # The current helper has no public way to it
                cmdhelper = getattr(getattr(obj, 'get_status', None),
                                    '__self__', None)
                return getattr(cmdhelper, 'current_helper', None)
        return None
    def _get_currents(self, stepper_names):
        res = {}
        for name in stepper_names:
            helper = self._lookup_tmc(name)
            if helper is not None:
                res[name] = (helper, helper.get_current()[0])
        return res
    def _set_currents(self, currents, current=None):
        # Set (or, with no current given, restore) the motor current
        self.toolhead.flush_step_generation()
        print_time = self.toolhead.get_last_move_time()
        for helper, orig_current in currents.values():
            run_current = orig_current
            if current is not None:
                run_current = min(current, helper.get_current()[3])
            helper.set_current(run_current, helper.get_current()[2],
                               print_time)
    def _enable_lock_motor(self):
        stepper_enable = self.printer.lookup_object('stepper_enable')
        stepper_enable.set_motors_enable([self.e_stepper.get_name()], True)
    def _lock_move(self, dist, speed):
        # Moves the motor alone: the position of the extruder is kept,
        # and so is its minimum temperature left out of it
        if dist:
            self.force_move.manual_move(self.e_stepper, dist, speed,
                                        self.lock_accel)
    def _wiggle_and_partial_unlock(self, currents):
        self._set_currents(currents, self.wiggle_current)
        self._lock_move(-self.wiggle_distance, self.wiggle_speed)
        self._lock_move(self.wiggle_distance, self.wiggle_speed)
        self._set_currents(currents, self.lock_current)
        self._lock_move(-self.partial_unlock_distance,
                        self.partial_unlock_speed)
    def _park_moves(self, dock, in_dock=False):
        if not in_dock:
            self._goto_dock_front(dock)
            self._move(y=dock[1], speed=self.dock_speed)
        self._enable_lock_motor()
        currents = self._get_currents([self.e_stepper.get_name()])
        try:
            self._wiggle_and_partial_unlock(currents)
            self._lock_move(-self.unlock_distance, self.lock_speed)
        finally:
            self._set_currents(currents)
        self.toolhead.dwell(self.dock_dwell)
        self._move(y=dock[1] + self.safe_y_offset, speed=self.dock_speed)
    def _open_head_moves(self, dock):
        # Open the lock of an empty head - a little into the dock, where
        # the lock is held but a nozzle in the dock is not yet touched
        self._goto_dock_front(dock)
        self._move(y=dock[1] + self.unlock_y_offset,
                   speed=self.open_head_speed)
        self.toolhead.dwell(self.dock_dwell)
        self._enable_lock_motor()
        currents = self._get_currents([self.e_stepper.get_name()])
        try:
            self._set_currents(currents, self.lock_current)
            self._lock_move(self.lock_distance, self.lock_speed)
            self._wiggle_and_partial_unlock(currents)
            self._lock_move(-self.unlock_distance, self.lock_speed)
        finally:
            self._set_currents(currents)
        self.toolhead.dwell(self.dock_dwell)
        self._move(y=dock[1] + self.safe_y_offset,
                   speed=self.open_head_speed)
        self.toolhead.wait_moves()
        self.head_open = True
    def _pickup_moves(self, dock):
        self._goto_dock_front(dock)
        self._move(y=dock[1], speed=self.dock_speed)
        self._enable_lock_motor()
        currents = self._get_currents([self.e_stepper.get_name()])
        try:
            self._set_currents(currents, self.lock_current)
            self._lock_move(self.lock_distance, self.lock_speed)
        finally:
            self._set_currents(currents)
        self.head_open = False
        self.toolhead.dwell(self.dock_dwell)
        self._move(y=dock[1] + self.safe_y_offset, speed=self.dock_speed)

    # Tool changes
    def _park(self, tool, in_dock=False):
        dock = self._get_dock(tool)
        self._note_change(tool)
        self._set_heater(0.)
        for attempt in range(1 + self.park_retries):
            if attempt:
                self.gcode.respond_info(
                    "Tool %d is still in the INDX head. Parking it again."
                    % (tool,))
                self.counts['park_retries'] += 1
                self._rehome_xy(tool)
            self._park_moves(dock, in_dock and not attempt)
            if self._read_nozzle(False) is False:
                break
        else:
            # The lock may be anywhere between open and closed now
            self._set_tool(tool)
            raise self.printer.command_error(
                "Couldn't park tool %d. The INDX head is still holding a"
                " nozzle. Check the head and dock %d before you continue."
                % (tool, tool))
        self._set_tool(None, head_open=True)
    def _pickup(self, tool):
        dock = self._get_dock(tool)
        self._note_change(tool)
        for attempt in range(1 + self.pickup_retries):
            if attempt:
                self.gcode.respond_info(
                    "The INDX head didn't pick up tool %d. Trying again."
                    % (tool,))
                self.counts['pickup_retries'] += 1
                self._rehome_xy(tool)
            if not self.head_open:
                self._open_head_moves(dock)
            self._pickup_moves(dock)
            # (an error if the head can't tell: the nozzle may hang in it half
            # way, and another try would open the lock above the dock)
            if self._nozzle_present(True):
                break
        else:
            self._set_tool(None)
            raise self.printer.command_error(
                "Couldn't pick up tool %d. There is no nozzle in the INDX"
                " head. Check that dock %d holds a nozzle." % (tool, tool))
        try:
            self._set_tool(tool)
        finally:
            # (it is in the head, also if that can't be written)
            self.finish_lock = self.finish_lock_distance
            self._set_heater(self.targets[tool])
    # (repeat: a change of the print that failed is done again, change_due.
    # It ends where the first one would have, wherever the head is now.)
    def _change_tool(self, new_tool, xy_return=True, lift=True,
                     z_return=True, repeat=None):
        self.step = None
        self._check_usable()
        old_tool = self.tool
        if new_tool == old_tool and repeat is None:
            if self.is_unsaved:
                self._write_state(old_tool)
            return
        # Do not start what can not be finished
        for tool in (old_tool, new_tool):
            if tool is not None:
                self._get_dock(tool)
        self.toolhead.wait_moves()
        self._ensure_xy_homed()
        # (a nozzle that starts in the cleaner is not taken back into
        # it: the way back would be a straight line as well)
        cleaner = self._nozzle_cleaner()
        if repeat is not None:
            xy_return = repeat['xy_return']
        elif (xy_return and cleaner is not None and self._has_nozzle()
              and cleaner.is_in_cleaner()):
            xy_return = False
        self.busy = True
        change = {'id': self.last_change['id'] + 1,
                  'from_tool': -1 if old_tool is None else old_tool,
                  'to_tool': -1 if new_tool is None else new_tool,
                  'completed': False, 'duration': 0.,
                  'park_time': 0., 'pickup_time': 0.}
        start_time = self.reactor.monotonic()
        try:
            self.printer.send_event(CHANGE_EVENT, True)
            z_homed = 'z' in self._homed_axes()
            begun = repeat
            if repeat is None:
                begun = self.begun = {
                    'pos': self.toolhead.get_position(), 'tool': old_tool,
                    'offset': self.applied_offset, 'z_homed': z_homed,
                    'xy_return': xy_return}
            start_pos = begun['pos']
            # Where the head has to be to get the new nozzle to where
            # the old one is
            new_offset = begun['offset']
            if new_tool is not None:
                new_offset = self.offsets[new_tool]
            end_pos = [s + old - new for s, old, new
                       in zip(start_pos, begun['offset'], new_offset)]
            # ... as far as the axes go
            kin_status = self.toolhead.get_kinematics().get_status(
                self.reactor.monotonic())
            end_pos = [min(max(pos, low), high) for pos, low, high
                       in zip(end_pos, kin_status['axis_minimum'],
                              kin_status['axis_maximum'])]
            if z_homed:
                lift_z = max(start_pos[2], end_pos[2])
                if lift:
                    lift_z += self.z_hop
                lift_z = min(lift_z, kin_status['axis_maximum'][2])
                if lift_z > self.toolhead.get_position()[2]:
                    self._move(z=lift_z, speed=self.z_hop_speed)
            # (in a repeat what is in the head is put away first, also if it
            # is the tool that is wanted: how far its lock is closed nobody
            # knows)
            at_dock = old_tool
            if old_tool is not None:
                self._change_step(change, "park", old_tool)
            elif new_tool is None:
                # (a hand has put it away: to where the park would have ended)
                at_dock = repeat['dock']
                self._goto_dock_front(self._get_dock(at_dock))
            if new_tool is not None:
                self._change_step(change, "pick", new_tool)
                at_dock = new_tool
                if xy_return and begun['tool'] is not None:
                    way = [(end_pos[0], end_pos[1])]
                    if cleaner is not None:
                        way = cleaner.get_way_back(*way[0])
                    for x, y in way:
                        self._move(x=x, y=y, speed=self.travel_speed)
                    at_dock = None
            if at_dock in self.home_clearance_docks:
                self._leave_last_dock()
            if z_homed and z_return:
                self._move(z=end_pos[2], speed=self.z_hop_speed)
            elif z_homed and repeat is not None:
                # (the bed went down for the wait)
                self._move(z=lift_z, speed=self.z_hop_speed)
            self.toolhead.wait_moves()
            change['completed'] = True
        except Exception:
            self._note_left_in_dock()
            raise
        finally:
            self.busy = False
            self.printer.send_event(CHANGE_EVENT, False)
            change['duration'] = self.reactor.monotonic() - start_time
            self.last_change = change
            self.counts['changes' if change['completed']
                       else 'failed_changes'] += 1
            if (change['completed'] and new_tool is not None
                and (repeat is not None or self._is_printing())):
                # (a print parks the last tool with a change of its own)
                self.counts['print_picks'] += 1
            self._reset_gcode_position()
    # (step stays as it is after an error in here, and only then)
    def _change_step(self, change, kind, tool):
        self.step = (kind, tool)
        if kind == "park":
            self._timed(change, 'park_time', self._park, tool)
        else:
            self._timed(change, 'pickup_time', self._pickup, tool)
        self.step = None
    # How long a part of a tool change took, with the way to the dock and
    # the check of the nozzle (also noted when that part failed)
    def _timed(self, change, key, func, tool):
        start_time = self.reactor.monotonic()
        try:
            func(tool)
        finally:
            change[key] = self.reactor.monotonic() - start_time
    # The tools that g-code names may be mapped to other tools
    # (indx_tool_mapping.py)
    def set_tool_mapping(self, tool_mapping):
        self.tool_mapping = tool_mapping
    def _map_tool(self, gcode_tool):
        if self.tool_mapping is None or gcode_tool is None:
            return gcode_tool
        return self.tool_mapping.map_tool(gcode_tool)
    def _get_change_params(self, gcmd):
        # As in Prusa's firmware: S1 - stay at the dock, L0 - no Z lift,
        # D0 - do not return Z
        return {'xy_return': not gcmd.get_int('S', 0),
                'lift': bool(gcmd.get_int('L', 2)),
                'z_return': bool(gcmd.get_int('D', 1))}
    cmd_T_help = "Pick up a tool with the INDX head"
    def cmd_T(self, gcmd, tool):
        if self._change_for(gcmd, lambda: self._map_tool(tool)):
            self.note_print_tool()
            self._note_print_change()
    cmd_INDX_PICK_TOOL_help = (
        "Pick up a tool with the INDX head, by its number on the printer")
    def cmd_INDX_PICK_TOOL(self, gcmd):
        # Unlike T<n>, this is not for the tool of a g-code file: no tool
        # mapping
        self._change_for(gcmd, lambda: gcmd.get_int(
            'TOOL', minval=0, maxval=self.tool_count - 1))
    cmd_P0_help = "Park the tool that is in the INDX head"
    def cmd_P0(self, gcmd):
        if self._change_for(gcmd, lambda: None):
            self._note_print_change()

    # A tool change of a print that failed, after the tries that it makes by
    # itself.  (Prusa's firmware asks then, too: its command waits for the
    # answer.  Here that would keep g-code from the buttons of the question,
    # from CANCEL_PRINT and from the idle timeout.)  The line of the print
    # ends without an error, the print is paused, and what is left to do is
    # kept (change_due) until INDX_RETRY_CHANGE has done it or the print is
    # over.
    #
    # Whether this is a line of the print itself: the rest of a macro could
    # not be done later
    def _is_print_line(self):
        if (self.gcode.script_depth or self.printer.is_shutdown()
            or self.head.state != "ready"
            or soft_cancel.is_aborting(self.printer)):
            return False
        number, source, state = self.current_job(False)
        if state != "printing":
            return False
        if source == "file":
            sdcard = self.printer.lookup_object('virtual_sdcard')
            return (sdcard.is_cmd_from_sd()
                    and not sdcard.is_on_error_running())
        # (a host that has sent more of its print already, before the `ok` of
        # this line: that would run at the wrong place, or be lost.  Or a
        # pause that waits for this line, and is no pause for a question)
        gcode_io = self.printer.lookup_object('gcode_io', None)
        return (gcode_io is not None and gcode_io.is_dispatching
                and not gcode_io.in_command
                and not [line for line in gcode_io.get_waiting_lines()
                         if not self._runs_in_a_stop(line)])
    # False: it failed, and the print waits.  (With an error a print of a
    # host doesn't go on either, see note_failed_line, also if get_tool says
    # that there is no such tool)
    def _change_for(self, gcmd, get_tool):
        # (what is left of a change before this one that failed)
        self.step = None
        try:
            params = self._get_change_params(gcmd)
            tool = get_tool()
            self._change_tool(tool, **params)
        except self.printer.command_error as e:
            self.line_start = None
            if (self.step is None or not self._is_print_line()
                or self.printer.lookup_object('pause_resume', None) is None
                or self.printer.lookup_object(
                    'gcode_macro _TOOL_CHANGE_ASK', None) is None):
                raise
            self._pause_failed(gcmd, tool, params, str(e))
            return False
        return True
    def _pause_failed(self, gcmd, tool, params, error):
        number, source, state = self.current_job(False)
        # (motors_off: also while the head is on its way, as X and Y are
        # given up for its home, which would end the print of a host)
        due = dict(self.begun, job=number, to_tool=tool, params=params,
                   targets=list(self.targets), number=0, motors_off=True,
                   pause=None)
        self._settle_change(due)
        self.gcode.respond_info(error)
        self.change_due = due
        try:
            # (the PAUSE of klippy: the macro of a client pulls filament
            # back, with the motor that turns the lock)
            pause_resume = self.printer.lookup_object('pause_resume')
            pause_resume.cmd_PAUSE(gcmd)
            due['pause'] = pause_resume.pause_count
            self._ask_change()
        except Exception:
            self.change_due = None
            raise
        if source == "host":
            self.printer.send_event("indx_beeper:needs_user")
    # Which half failed, and what is in the head after it: still the tool
    # that was to be parked (its lock may be anywhere), or nothing
    def _settle_change(self, due):
        if self.step is not None:
            due['kind'], due['dock'] = self.step
            self.step = None
        if not self.verified:
            try:
                self._set_tool(due['dock'] if due['kind'] == "park" else None)
            except self.printer.command_error:
                # (a full disk is asked about as well)
                logging.exception("%s: the tool wasn't noted", self.name)
    def _ask_change(self):
        due = self.change_due
        self._settle_change(due)
        due['motors_off'] = True
        if self.head_in_dock is not None or not self._step_aside(due):
            # Nobody knows where the head is.  A hand takes it out of the
            # docks, and nothing homes before that, also after a restart
            if self.head_in_dock is None:
                try:
                    self._note_in_dock(due['dock'])
                except self.printer.command_error:
                    logging.exception("%s: the dock wasn't noted", self.name)
                    self.head_in_dock = due['dock']
            self._release_xy()
        else:
            due['motors_off'] = False
        self._ask_again()
    def _ask_again(self):
        self.change_due['number'] = self._next_question()
        self.gcode.run_script_from_command("_TOOL_CHANGE_ASK")
    # A hand can push the head, and nobody knows then where it is
    def _release_xy(self):
        self._set_xy_motors(False)
        self.toolhead.wait_moves()
        self.toolhead.get_kinematics().clear_homing_state("xy")
    # The number of a question, in its buttons: a button that a screen kept is
    # of no later one, also after a restart.  (Those of the macros are counted
    # in a file, question_asked, and a macro whose write fails asks nothing.
    # This has to ask, with a full disk too, so it needs no file: each start
    # of klippy begins at another number, #478.)
    last_question = None
    def _next_question(self):
        if self.last_question is None:
            self.last_question = random.SystemRandom().randrange(10**9, 10**12)
        self.last_question += 1
        return self.last_question
    # The bed down, so that hands get to the docks and to the head
    def _lower_bed(self, due):
        if 'z' not in self._homed_axes():
            return
        max_z = self.toolhead.get_kinematics().get_status(
            self.reactor.monotonic())['axis_maximum'][2]
        z = min(max(due['pos'][2] + 10., CHANGE_WAIT_Z), max_z - 1.)
        if z > self.toolhead.get_position()[2]:
            self._move(z=z, speed=self.z_hop_speed)
    # (not fast: how well a nozzle is held is not known.  From beside the
    # waste bin around its corner)
    def _goto_pause_park(self):
        way = [self.printer.lookup_object('indx_model').pause_park]
        cleaner = self._nozzle_cleaner()
        if cleaner is not None:
            way = cleaner.get_way_back(*way[0])
        for x, y in way:
            self._move(x=x, y=y, speed=self.dock_speed)
        self.toolhead.wait_moves()
    # A home, as between two tries (the motors may have lost steps), and from
    # there to where a pause parks the head.  False: the head is in a dock,
    # or X and Y can't be homed
    def _step_aside(self, due):
        homed_axes = self._homed_axes()
        dock = self.docks[due['dock']]
        pos = self.toolhead.get_position()
        if 'x' not in homed_axes or 'y' not in homed_axes:
            # (_bump_to_dock found the dock taken, and is out of there)
            if not due.get('dock_taken'):
                return False
        elif pos[1] < dock[1] + self.safe_y_offset - EPSILON:
            return False
        self.busy = True
        try:
            self._lower_bed(due)
            if ('x' in homed_axes and 'y' in homed_axes
                and abs(pos[0] - dock[0]) <= EPSILON):
                self._rehome_xy(due['dock'])
            else:
                self._home_xy()
            self._goto_pause_park()
        except self.printer.command_error:
            if (self.printer.is_shutdown()
                or soft_cancel.is_aborting(self.printer)):
                raise
            logging.exception("%s: not out of the docks", self.name)
            return False
        finally:
            self.busy = False
            self._reset_gcode_position()
        return True
    # A jog may have left the head and the bed anywhere: the bed down,
    # straight out of a dock, out of the waste bin by its exit, and home from
    # where a pause parks.  (Not homed: a hand has put the head over the
    # middle of the bed, and has said so.)
    def _make_room(self, due):
        self.busy = True
        try:
            self._lower_bed(due)
            homed_axes = self._homed_axes()
            if 'x' in homed_axes and 'y' in homed_axes:
                front = self.docks[due['dock']][1] + self.safe_y_offset
                if self.toolhead.get_position()[1] < front - EPSILON:
                    self._move(y=front, speed=self.dock_speed)
                cleaner = self._nozzle_cleaner()
                if cleaner is not None:
                    cleaner.clear_way(0.)
                self._goto_pause_park()
            self._home_xy()
        finally:
            self.busy = False
            self._reset_gcode_position()
    # What is in the head now: a hand may have been there
    def _look_at_nozzle(self):
        present = self._read_nozzle(self._has_nozzle())
        if present is None and not self._has_nozzle():
            raise self.printer.command_error(
                "The INDX head can't tell if it's holding a nozzle. If there"
                " is one in it, take it out and put it in its dock.")
        if present is False and self._has_nozzle():
            self._set_tool(None)
        elif present and not self._has_nozzle():
            self.unknown_nozzle = True
    # A nozzle that a hand has put into the head goes to the dock that the
    # question named, slowly, as something may be in there
    def _park_unknown(self, gcmd, due):
        self.step = ("park", due['dock'])
        try:
            self._park_nozzle(gcmd, due['dock'])
        except self.printer.command_error:
            # (it is: the head is back in front of it, and only its place is
            # lost)
            due['dock_taken'] = (self.unknown_nozzle and self.verified
                                 and 'x' not in self._homed_axes())
            raise
        self.step = None
    cmd_INDX_RETRY_CHANGE_help = (
        "Repeat the tool change that failed in the paused print, then continue"
        " the print")
    # A host goes on with its next lines, whatever came of it
    def cmd_INDX_RETRY_CHANGE(self, gcmd):
        try:
            self._retry_change(gcmd)
        finally:
            if self.change_due is not None:
                self.note_still_paused()
    def _retry_change(self, gcmd):
        self._look()
        due = self.change_due
        if due is None:
            raise gcmd.error("No tool change is waiting to be repeated")
        if gcmd.get_int('CHANGE', due['number']) != due['number']:
            raise gcmd.error("Nothing was done. That button belongs to an"
                             " earlier question. Use the current prompt")
        if self.get_change_due() is None:
            raise gcmd.error("Nothing was done: %s" % (self._get_due_text(),))
        if gcmd.get_int('ASK', 0, minval=0, maxval=1):
            # Only the question once more, for a screen that sees X or Y on
            # while a hand has to pull the head out: nothing moves, also when
            # they are off by now (without ASK that would be the answer that
            # the head is out)
            if due['motors_off']:
                self._tell_if_xy_on(gcmd)
                self._release_xy()
            self._ask_again()
            return
        pause_resume = self.printer.lookup_object('pause_resume')
        if not pause_resume.is_paused:
            raise gcmd.error("The pause of this print was cleared, so the print"
                             " can't continue. Run CANCEL_PRINT to end it")
        homed_axes = self._homed_axes()
        if due['z_homed'] and 'z' not in homed_axes:
            raise gcmd.error("Z isn't homed anymore, so the print can't"
                             " continue. Run CANCEL_PRINT to end it")
        due['dock_taken'] = False
        if due['motors_off']:
            if self._tell_if_xy_on(gcmd):
                # (then nobody has pushed the head)
                self._ask_change()
                return
            if self.head_in_dock is not None:
                self._note_in_dock(None)
        elif 'x' not in homed_axes or 'y' not in homed_axes:
            # Somebody has switched the motors off: is the head in a dock?
            self._ask_change()
            return
        gcmd.respond_info("action:prompt_end")
        gcmd.respond_info("Repeating the tool change")
        # (the idle timeout has set them to 0)
        self.targets = [now or then for now, then
                        in zip(self.targets, due['targets'])]
        try:
            self._settle_change(due)
            self._make_room(due)
            self._look_at_nozzle()
            if self.unknown_nozzle:
                self._park_unknown(gcmd, due)
            self._change_tool(due['to_tool'], repeat=due, **due['params'])
        except self.printer.command_error as e:
            if (self.change_due is not due or self.printer.is_shutdown()
                or soft_cancel.is_aborting(self.printer)):
                raise
            # (as text: a host may end its print for an error)
            gcmd.respond_info(str(e))
            self._ask_change()
            return
        # How the g-code of the print counts, which the homes have changed,
        # and from where it goes on
        self.gcode.run_script_from_command(
            "RESTORE_GCODE_STATE NAME=PAUSE_STATE")
        self.change_due = None
        if due['to_tool'] is not None:
            self.note_print_tool()
        pause_resume.note_place()
        pause_resume.cmd_RESUME(gcmd)
    def _tell_if_xy_on(self, gcmd):
        if not self._xy_motors_on():
            return False
        gcmd.respond_info("The X and Y motors were on, so the head couldn't be"
                          " pushed. They're off now.")
        return True
    # The tool change that the print there is now waits for, or None
    def get_change_due(self):
        due = self.change_due
        if due is None or self._is_change_over(due, *self.current_job(False)):
            return None
        return due
    def _is_change_over(self, due, number, source, state):
        return state == "none" or number != due['job']
    # None, or what waits.  (As for a filament change: when its print is over,
    # as its host said, and klippy still holds the pause, nobody has answered
    # it, and a hand may be at the dock.)
    def _get_due_text(self):
        due = self.change_due
        if due is None:
            return None
        if self._is_change_over(due, *self.current_job(False)):
            return ("the tool change of a finished print is still waiting for"
                    " an answer. Run CLEAR_PAUSE or CANCEL_PRINT to end it")
        if due['to_tool'] is None:
            what = "tool %d isn't parked yet" % (due['dock'],)
        else:
            what = "the change to tool %d isn't finished" % (due['to_tool'],)
        return (what + ". Answer its prompt, or run INDX_RETRY_CHANGE to try it"
                " again")
    # The question once more, for who has closed it
    def show_change_prompt(self):
        if self.change_due is not None:
            self.gcode.run_script_from_command("_TOOL_CHANGE_ASK")
    # The print is over, or another one runs, and so is the pause: the question
    # of its change is closed
    def _drop_change(self):
        due, job = self.change_due, self.print_job
        if not self._is_change_over(due, job.number, job.source, job.state) or (
                due['pause'] is not None
                and self._klippy_paused(self.reactor.monotonic())
                and self.printer.lookup_object('pause_resume').pause_count
                == due['pause']):
            return
        self.change_due = None
        self.gcode.respond_info("action:prompt_end")
    def _take_out(self, tool):
        try:
            self._set_tool(None)
        except self.printer.command_error:
            logging.exception("%s: a nozzle was taken out", self.name)
        self.gcode.respond_info(
            "The nozzle is out of the INDX head" if tool is None else
            "The nozzle of tool %d is out of the INDX head" % (tool,))
    # While a change waits g-code moves no filament (gcode_move.py): the lock
    # of a nozzle that did not come off may be half open, and the extruder
    # would turn it, also in a cancel, which pulls some back
    def _is_filament_held(self, params):
        if self.change_due is None:
            return False
        gcode_io = self.printer.lookup_object('gcode_io', None)
        if (not self.gcode.script_depth
            and not getattr(gcode_io, 'is_dispatching', False)
            and not [axis for axis in 'XYZ' if axis in params]):
            self.gcode.respond_info("No filament was moved, because the tool"
                                    " change isn't finished")
        return True
    # G27 of Prusa's firmware, as far as a tool change in a print uses
    # it: W3 - to the front of the dock of the tool in the head.  Z and
    # P are the lift (P2: by Z; P1: to Z; P0: to Z if it is below), A
    # the angle of the ramp that Z is raised on while X and Y move, R a
    # retraction that is made on the way and V its speed.  The filament
    # of a nozzle that is put away is pulled back like this: on the
    # move, so that nothing is left behind on the print.  A is 0 to 90
    # degrees, as the slicer has it (0 unless a profile sets it).  At 0
    # and at 90 there is no ramp, as in Prusa's firmware: Z first, then
    # the way.
    cmd_G27_help = "Go to the dock of the tool in the INDX head (W3)"
    def cmd_G27(self, gcmd):
        if gcmd.get_int('W', 0) != 3:
            raise gcmd.error("G27 only supports W3 here. It moves to the front"
                             " of the dock of the tool in the INDX head")
        self._check_usable()
        if self.tool is None:
            return
        dock = self._get_dock(self.tool)
        homed = self._homed_axes()
        if 'x' not in homed or 'y' not in homed:
            raise gcmd.error("Must home X and Y first")
        lift = gcmd.get_float('Z', 0., minval=0.)
        lift_mode = gcmd.get_int('P', 0, minval=0, maxval=2)
        angle = gcmd.get_float('A', 90., minval=0., maxval=90.)
        retract = gcmd.get_float('R', 0., minval=0.)
        retract_speed = gcmd.get_float('V', 40., above=0.)
        self.toolhead.wait_moves()
        start = self.get_position()
        end = list(start)
        for i in (0, 1):
            end[i] = dock[i] + self.applied_offset[i]
        end[1] += self.safe_y_offset
        if 'z' in homed:
            kin_status = self.toolhead.get_kinematics().get_status(
                self.reactor.monotonic())
            top = kin_status['axis_maximum'][2] + self.applied_offset[2]
            if lift_mode == 2:
                end[2] = min(start[2] + lift, top)
            elif lift_mode == 1 or start[2] < lift:
                end[2] = min(lift, top)
        end[3] = start[3] - retract
        speed = self.travel_speed
        self.busy = True
        try:
            cleaner = self._nozzle_cleaner()
            if (cleaner is not None and self._has_nozzle()
                and cleaner.blocks_way(dock[0])):
                # The way is around the waste bin, and not the straight
                # line that Z is raised and the filament pulled back
                # along: up and back first, where the nozzle is - it may
                # be over a print - and then the way
                if end[2] != start[2]:
                    self.move(start[:2] + [end[2], start[3]],
                              self.z_hop_speed)
                if retract:
                    self.move(start[:2] + [end[2], end[3]], retract_speed)
                    retract = 0.
                self.toolhead.wait_moves()
                self._clear_bin(dock[0])
                start = self.get_position()
                end[2:] = start[2:]
            dist = math.hypot(end[0] - start[0], end[1] - start[1])
            if dist < EPSILON:
                # Already there: up, and the retraction by itself
                if end[2] != start[2]:
                    self.move(end[:3] + [start[3]], self.z_hop_speed)
                if retract:
                    self.move(end, retract_speed)
                return
            # How far along the way Z is up and the filament is back
            ramp = 0.
            if end[2] != start[2] and 0. < angle < 90.:
                ramp = min(1., (end[2] - start[2])
                           / math.tan(math.radians(angle)) / dist)
            elif end[2] != start[2]:
                self.move(start[:2] + [end[2], start[3]], self.z_hop_speed)
            back = 0.
            if retract:
                back = retract / retract_speed * speed / dist
                if back > 1.:
                    # A short way: slower, so that the filament is back
                    # at the end of it
                    speed /= back
                    back = 1.
            last = 0.
            for part in sorted(set([ramp, back, 1.])):
                if part <= last:
                    continue
                pos = [start[0] + (end[0] - start[0]) * part,
                       start[1] + (end[1] - start[1]) * part,
                       end[2] if not ramp else start[2]
                       + (end[2] - start[2]) * min(1., part / ramp),
                       start[3] if not back else start[3]
                       - retract * min(1., part / back)]
                self.move(pos, speed)
                last = part
        finally:
            self.busy = False
            self.toolhead.wait_moves()
            self._reset_gcode_position()
    # The lock of a nozzle that was just picked is only tight after the
    # motor has gone on for a little (finish_lock_distance).  The first
    # extrusion does that, and a retraction that comes first is made to
    # do it (_track_extrusion).  A tool change in a print wants it tight
    # before the nozzle is shaken in the waste bin, and has a nozzle
    # there that is not hot enough for an extrusion: this is the move of
    # the motor alone, with the filament pulled back as the g-code of
    # the tool change had left it.  (Prusa's profile has "G1 E1.6" for
    # it, which its firmware drops when the nozzle is too cold.)
    cmd_INDX_FINISH_LOCK_help = "Tighten the lock of the nozzle in the head"
    def cmd_INDX_FINISH_LOCK(self, gcmd):
        self._check_usable()
        self.tighten_lock()
    # (also for what measures a nozzle that was just picked: a lock that
    # is not tight yet holds the nozzle differently, and making it tight
    # puts about 1.8 kg on the load cell of the head)  Returns whether
    # there was something to tighten.
    def tighten_lock(self):
        if self.tool is None or not self.finish_lock:
            return False
        self.toolhead.wait_moves()
        dist = self.finish_lock
        self.finish_lock = 0.
        self._enable_lock_motor()
        currents = self._get_currents([self.e_stepper.get_name()])
        try:
            self._set_currents(currents, self.lock_current)
            self._lock_move(dist, self.lock_speed)
        finally:
            self._set_currents(currents)
        # (filament went forth with that; what the printer has pulled
        # back stays its own to push forth)
        self.note_e_move(dist, own=True)
        return True
    cmd_INDX_SET_TOOL_help = "Set which tool is in the INDX head"
    def cmd_INDX_SET_TOOL(self, gcmd):
        tool = gcmd.get_int('TOOL', minval=-1, maxval=self.tool_count - 1)
        if tool < 0:
            tool = None
        if self.calibrating is not None:
            raise gcmd.error("A dock is being calibrated")
        if self.head.state != "ready":
            raise gcmd.error("The INDX head is not ready")
        self.toolhead.wait_moves()
        present = self._nozzle_present(tool is not None)
        if present and tool is None:
            raise gcmd.error("There is a nozzle in the INDX head")
        if not present and tool is not None:
            raise gcmd.error("There is no nozzle in the INDX head")
        # (also if the head stays empty)
        self.notice = None
        try:
            self._set_tool(tool)
        finally:
            if tool is not None:
                self.finish_lock = self.finish_lock_distance
    # A move that ends where the motors stall.  They feel that at the
    # speed of a home, and not far below it: whatever velocity limit is
    # set, the move is as fast as it is to be.
    def _move_to_stall(self, pos, speed, check_triggered=True):
        velocity = self.toolhead.get_max_velocity()[0]
        y_rail = self.toolhead.get_kinematics().rails[1]
        hmove = homing.HomingMove(self.printer, y_rail.get_endstops())
        self.toolhead.set_max_velocities(max(velocity, speed),
                                         None, None, None)
        try:
            hmove.homing_move(pos, speed, probe_pos=True,
                              check_triggered=check_triggered)
        finally:
            self.toolhead.set_max_velocities(velocity, None, None, None)
        return hmove
    # Find out if a dock is free: go into it with the nozzle that is in
    # the head, and see if something stops the head on the way. Returns
    # with the head in the dock if it is free, and in front of it with X
    # and Y no longer homed if it is not.
    def _bump_to_dock(self, tool, dock):
        kin = self.toolhead.get_kinematics()
        y_rail = kin.rails[1]
        speed = self.bump_speed
        if speed is None:
            speed = y_rail.get_homing_info().speed
        self._goto_dock_front(dock)
        self.toolhead.wait_moves()
        pos = self.toolhead.get_position()
        currents = {}
        if self.bump_current is not None:
            currents = self._get_currents(
                [s.get_name() for s in self.xy_steppers])
        try:
            self._set_currents(currents, self.bump_current)
            # A move that comes to its end is the good case here
            self._move_to_stall([pos[0], dock[1], pos[2], pos[3]], speed,
                                check_triggered=False)
        finally:
            self._set_currents(currents)
        # The position is the one the motors were stopped at
        pos = self.toolhead.get_position()
        if pos[1] <= dock[1] + self.bump_tolerance:
            self._move(y=dock[1], speed=speed)
            return True
        logging.info("%s: the head was stopped %.3fmm in front of dock %d",
                     self.name, pos[1] - dock[1], tool)
        self._move(y=dock[1] + self.safe_y_offset + self.bump_retreat,
                   speed=self.dock_speed)
        if tool in self.home_clearance_docks:
            self._move(x=pos[0] - self.home_clearance,
                       speed=self.travel_speed)
        self.toolhead.wait_moves()
        # The motors lost steps
        kin.clear_homing_state("xy")
        return False
    cmd_INDX_PARK_NOZZLE_help = ("Park the nozzle from the INDX head in a"
                                 " dock, if the dock is free")
    def cmd_INDX_PARK_NOZZLE(self, gcmd):
        tool = gcmd.get_int('DOCK', None, minval=0,
                            maxval=self.tool_count - 1)
        self._park_nozzle(gcmd, tool)
    def cmd_M1984(self, gcmd):
        # As in Prusa's firmware: T - the dock
        tool = gcmd.get_int('T', None, minval=0, maxval=self.tool_count - 1)
        self._park_nozzle(gcmd, tool)
    def _park_nozzle(self, gcmd, tool):
        if self.calibrating is not None:
            raise gcmd.error("A dock is being calibrated")
        self._check_not_in_dock()
        self._verify_state()
        if not self.get_held_tool()[0]:
            raise gcmd.error("There is no nozzle in the INDX head")
        if tool is None:
            tool = self.tool
        if tool is None:
            raise gcmd.error(
                "The printer doesn't know which nozzle is in the INDX head."
                " Say which dock to park it in (INDX_PARK_NOZZLE DOCK=<n>)")
        dock = self._get_dock(tool)
        self.toolhead.wait_moves()
        self._ensure_xy_homed()
        self.busy = True
        try:
            self.printer.send_event(CHANGE_EVENT, True)
            pos = self.toolhead.get_position()
            if 'z' in self._homed_axes():
                kin_status = self.toolhead.get_kinematics().get_status(
                    self.reactor.monotonic())
                lift_z = min(pos[2] + self.z_hop,
                             kin_status['axis_maximum'][2])
                if lift_z > pos[2]:
                    self._move(z=lift_z, speed=self.z_hop_speed)
            if tool in self.home_clearance_docks:
                self._write_state(self.stored.get('tool'),
                                  bool(self.stored.get('changing')), tool)
            if not self._bump_to_dock(tool, dock):
                raise gcmd.error(
                    "Dock %d isn't free. Something stopped the INDX head on"
                    " its way in. The nozzle is still in the head. X and Y"
                    " must be homed again." % (tool,))
            # The nozzle is the one of this dock from now on
            self._set_tool(tool, dock=tool)
            self._park(tool, in_dock=True)
            if tool in self.home_clearance_docks:
                self._leave_last_dock()
            self.toolhead.wait_moves()
        except Exception:
            self._note_left_in_dock()
            raise
        finally:
            self.busy = False
            self.printer.send_event(CHANGE_EVENT, False)
            self._reset_gcode_position()
        gcmd.respond_info("The nozzle is in dock %d" % (tool,))
    cmd_INDX_TOOLCHANGER_STATUS_help = "Report the state of the INDX tools"
    def cmd_INDX_TOOLCHANGER_STATUS(self, gcmd):
        if not self.verified:
            msg = ["INDX head: not checked yet"]
        elif self.unknown_nozzle:
            msg = ["INDX head: holding an unknown nozzle"]
        elif self.tool is None:
            msg = ["INDX head: empty, lock %s"
                   % ("open" if self.head_open else "may not be open",)]
        else:
            msg = ["INDX head: tool %d" % (self.tool,)]
        for i, dock in enumerate(self.docks):
            if dock is None:
                pos = "not calibrated"
            else:
                pos = "x=%.3f y=%.3f" % dock
            msg.append("dock %d: %s, tool offset %.3f,%.3f,%.3f, target %.0f"
                       % ((i, pos) + self.offsets[i] + (self.targets[i],)))
        gcmd.respond_info("\n".join(msg))
    # Set the offset of a tool (save: have SAVE_CONFIG store it)
    def set_tool_offset(self, tool, offset, save=True):
        offset = tuple(offset)
        # (a NaN passes every limit of the motion and would make the
        # moves of the tool undefined)
        if len(offset) != 3 or not all([math.isfinite(v) for v in offset]):
            raise self.printer.command_error(
                "The offset of tool %d isn't three numbers: %s"
                % (tool, ", ".join(map(str, offset))))
        self.offsets[tool] = offset
        if save:
            configfile = self.printer.lookup_object('configfile')
            configfile.set(self.name, 'tool%d_offset' % (tool,),
                           "%.3f, %.3f, %.3f" % offset)
        if (tool == self.tool and self.verified
            and offset != self.applied_offset):
            self.toolhead.wait_moves()
            self.applied_offset = offset
            self._sync_bed_mesh()
            self._reset_gcode_position()
    cmd_SET_INDX_TOOL_OFFSET_help = "Set the nozzle offset of an INDX tool"
    def cmd_SET_INDX_TOOL_OFFSET(self, gcmd):
        tool = gcmd.get_int('TOOL', minval=0, maxval=self.tool_count - 1)
        offset = tuple([gcmd.get_float(axis, prev) for axis, prev
                        in zip("XYZ", self.offsets[tool])])
        self.set_tool_offset(tool, offset)
        # (somebody vouches for these offsets, and for no others:
        # indx_nozzles.py)
        params = gcmd.get_command_parameters()
        self.printer.send_event("indx_toolchanger:offset_set", tool,
                                "".join([a for a in "XYZ" if a in params]))
        gcmd.respond_info(
            "Tool %d offset: %.3f, %.3f, %.3f\nThe SAVE_CONFIG command will"
            " update the printer config file and restart the printer."
            % ((tool,) + offset))

    # Dock calibration.  The head is put into the dock by hand (so the
    # dock sets the position, not the other way round), pushes into it
    # until the motors stall, and then counts the steps to the place
    # where it homes.
    def _set_xy_motors(self, enable):
        stepper_enable = self.printer.lookup_object('stepper_enable')
        stepper_enable.set_motors_enable(
            [s.get_name() for s in self.xy_steppers], enable)
    def _xy_motors_on(self):
        stepper_enable = self.printer.lookup_object('stepper_enable')
        steppers = stepper_enable.get_status(None)['steppers']
        return any([steppers[s.get_name()] for s in self.xy_steppers])
    # Note that the head is in a dock, or (None) out of it
    def _note_in_dock(self, dock_id):
        prev, self.head_in_dock = self.head_in_dock, dock_id
        try:
            self._write_state(self.stored.get('tool'),
                              bool(self.stored.get('changing')))
        except self.printer.command_error:
            self.head_in_dock = prev
            raise
    # A pick or a park has ended with an error, and the note that it made
    # is still there: is the head in the dock?  (After a shutdown nobody
    # knows how far it has come, and the note stays as it is.)
    def _note_left_in_dock(self):
        dock_id = self.stored.get('head_in_dock')
        if dock_id is None:
            return
        self.toolhead.wait_moves()
        if self.printer.is_shutdown():
            return
        front = self.docks[dock_id][1] + self.safe_y_offset
        if self.toolhead.get_position()[1] >= front - EPSILON:
            dock_id = None
        try:
            self._note_in_dock(dock_id)
        except self.printer.command_error:
            logging.exception("%s: the dock wasn't noted", self.name)
    # An answer about one dock is none about another: a button that a
    # screen kept may be of the dock before
    def _check_dock_param(self, gcmd, dock_id):
        dock = gcmd.get_int('DOCK', None, minval=0,
                            maxval=self.tool_count - 1)
        if dock is not None and dock != dock_id:
            raise gcmd.error("Nothing was done. That was for dock %d, but dock"
                             " %d is the one waiting" % (dock, dock_id))
    def _end_calibration(self):
        self.calibrating = None
        self.toolhead.get_kinematics().clear_homing_state("xy")
    cmd_INDX_DOCK_CALIBRATE_help = "Find the position of an INDX dock"
    def cmd_INDX_DOCK_CALIBRATE(self, gcmd):
        dock_id = gcmd.get_int('DOCK', minval=0, maxval=self.tool_count - 1)
        # Not in a print, and not in a pause of one: the calibration parks
        # the tool and turns the X and Y motors off, and the print can not
        # go on after that.  (A menu that was opened before the print
        # began still offers it.)  Also not in one that a host began
        # since the last check of its stream (#299).
        if self.print_or_pause():
            raise gcmd.error("Not available while a print is running or"
                             " paused. Cancel it first%s"
                             % (self.pause_hint(False),))
        self._check_usable()
        if self.tool is not None:
            self._change_tool(None)
        self.toolhead.wait_moves()
        self._ensure_xy_homed()
        nominal = self.nominal_docks[dock_id]
        self.busy = True
        try:
            if not self.head_open:
                # A closed head does not fit over a nozzle in the dock
                dock = self.docks[dock_id]
                if dock is None:
                    dock = nominal
                self._open_head_moves(dock)
            self._goto_dock_front(nominal)
            self.toolhead.wait_moves()
        finally:
            self.busy = False
            self._reset_gcode_position()
        # (noted before there can be a hand on the head)
        self._note_in_dock(dock_id)
        self._set_xy_motors(False)
        self.toolhead.wait_moves()
        self.toolhead.get_kinematics().clear_homing_state("xy")
        self.calibrating = dock_id
        gcmd.respond_info(
            "The X and Y motors are off. Push the head into dock %d by hand"
            " until it stops, then run INDX_DOCK_ACCEPT (or INDX_DOCK_ABORT to"
            " cancel)." % (dock_id,))
        self.printer.send_event("indx_beeper:asks")
    cmd_INDX_DOCK_ABORT_help = "Cancel the calibration of an INDX dock"
    def cmd_INDX_DOCK_ABORT(self, gcmd):
        if self.calibrating is None:
            raise gcmd.error("No dock is being calibrated")
        self._check_dock_param(gcmd, self.calibrating)
        self._end_calibration()
        gcmd.respond_info(
            "Dock calibration canceled. The X and Y motors are off. Push the"
            " head out of the docks to the middle of the bed, then run"
            " INDX_DOCK_ASIDE. The printer won't home until you do.")
    # Somebody says that the head is out of the dock that it was put into
    cmd_INDX_DOCK_ASIDE_help = ("Confirm that the head was pushed out of the"
                                " docks to the middle of the bed")
    def cmd_INDX_DOCK_ASIDE(self, gcmd):
        if self.calibrating is not None:
            raise gcmd.error(
                "Dock %d is being calibrated by hand. Run INDX_DOCK_ACCEPT or"
                " INDX_DOCK_ABORT first" % (self.calibrating,))
        if self.head_in_dock is None:
            gcmd.respond_info("As far as the printer knows, the head isn't in"
                              " a dock")
            return
        self._check_dock_param(gcmd, self.head_in_dock)
        # (as for INDX_DOCK_ACCEPT)
        if self._xy_motors_on():
            self._set_xy_motors(False)
            raise gcmd.error(
                "The X and Y motors were on, so the head couldn't be pushed"
                " out of dock %d. They're off now. Push the head to the middle"
                " of the bed, then run INDX_DOCK_ASIDE"
                % (self.head_in_dock,))
        self._note_in_dock(None)
        gcmd.respond_info("The head is out of the docks. X and Y must be homed"
                          " again.")
    def _stall_move(self, pos, speed):
        try:
            hmove = self._move_to_stall(pos, speed)
        except self.printer.command_error as e:
            if self.printer.is_shutdown():
                raise
            return False
        return hmove.check_no_movement() is None
    def _get_xy_steps(self):
        self.toolhead.flush_step_generation()
        return {s.get_name(): s.get_mcu_position() for s in self.xy_steppers}
    # Where the head is, after it was in a dock: the way from the dock
    # to here is counted in steps of the motors.  A home loses steps -
    # whole cycles of a motor that the other one pushes back while both
    # stand at a stop - and a dock then comes out that much off (1.3 to
    # 2.5mm in X and in Y on a first printer, which had every pick
    # fail).  Precise homing makes the position precise without a home,
    # with moves that lose no steps.  Without it there is only the home.
    def _locate_xy(self, gcmd, dock_id):
        refine = self.printer.lookup_object('corexy_home_refine', None)
        try:
            if refine is None or not refine.locate(gcmd):
                self._home_xy()
            return
        except self.printer.command_error as e:
            if self.printer.is_shutdown():
                raise
            error = str(e)
        self._home_xy()
        raise gcmd.error(
            "Dock %d wasn't measured because the head wasn't found where that"
            " dock is expected (%s). Start over with INDX_DOCK_CALIBRATE."
            % (dock_id, error))
    cmd_INDX_DOCK_ACCEPT_help = (
        "Measure the INDX dock that the head was pushed into")
    def cmd_INDX_DOCK_ACCEPT(self, gcmd):
        dock_id = self.calibrating
        if dock_id is None:
            raise gcmd.error("No dock is being calibrated. Start with"
                             " INDX_DOCK_CALIBRATE")
        self._check_dock_param(gcmd, dock_id)
        # Somebody turned them on since (SET_STEPPER_ENABLE): a head that
        # the motors hold is not where a hand has pushed it
        if self._xy_motors_on():
            self._set_xy_motors(False)
            raise gcmd.error(
                "Dock %d wasn't measured. The X and Y motors were on, so the"
                " head couldn't be pushed. They're off now. Push the head into"
                " the dock until it stops, then run INDX_DOCK_ACCEPT"
                % (dock_id,))
        nominal = self.nominal_docks[dock_id]
        kin = self.toolhead.get_kinematics()
        y_rail = kin.rails[1]
        speed = self.calibration_speed
        if speed is None:
            speed = y_rail.get_homing_info().speed
        self.busy = True
        currents = {}
        try:
            # Nothing is known about the position - make one up that
            # leaves room for the moves
            self._set_xy_motors(True)
            pos = self.toolhead.get_position()
            pos[0] = nominal[0]
            pos[1] = max(nominal[1], y_rail.get_range()[0]
                         + self.calibration_push)
            self.toolhead.set_position(pos, homing_axes="xy")
            currents = self._get_currents(
                [s.get_name() for s in self.xy_steppers])
            self._set_currents(currents, self.calibration_current)
            self._move(y=pos[1] + self.calibration_backoff, speed=speed)
            stalled = self._stall_move(
                [pos[0], pos[1] + self.calibration_backoff
                 - self.calibration_push, pos[2], pos[3]], speed)
            self.toolhead.dwell(0.200)
            dock_steps = self._get_xy_steps()
            self._set_currents(currents)
            currents = {}
            # The head is in the dock, so it is about where that dock is
            # expected - close enough for precise homing to find out
            # where without a home (see _locate_xy)
            pos = self.toolhead.get_position()
            pos[0] = nominal[0]
            pos[1] = nominal[1] - self.calibration_y_correction
            self.toolhead.set_position(pos, homing_axes="xy")
            # Leave the docks before anything else
            self._move(y=pos[1] + self.calibration_retreat, speed=speed)
            if dock_id in self.home_clearance_docks:
                # Also after a failure: the next homing starts from where
                # the head is left
                self._move(x=pos[0] - self.home_clearance, speed=speed)
            self.toolhead.wait_moves()
            # (which returns at a shutdown as well: nobody knows then how
            # far the head has come)
            if self.printer.is_shutdown():
                raise self.printer.command_error(
                    "The printer shut down on the way out of dock %d"
                    % (dock_id,))
            self._note_in_dock(None)
            if not stalled:
                raise gcmd.error(
                    "The head didn't come to a stop in dock %d. Start over"
                    " with INDX_DOCK_CALIBRATE." % (dock_id,))
            self._locate_xy(gcmd, dock_id)
            home_steps = self._get_xy_steps()
            home_pos = self.toolhead.get_position()
        except Exception:
            self._end_calibration()
            if self.head_in_dock is not None and not self.printer.is_shutdown():
                # (it did not get out: somebody has to push it)
                self._set_xy_motors(False)
            raise
        finally:
            self.busy = False
            self._set_currents(currents)
            self._reset_gcode_position()
        self.calibrating = None
        # The way from the dock to here, in steps of the motors
        travel = {s.get_name(): ((home_steps[s.get_name()]
                                  - dock_steps[s.get_name()])
                                 * s.get_step_dist())
                  for s in self.xy_steppers}
        for s in kin.get_steppers():
            travel.setdefault(s.get_name(), 0.)
        travel_pos = kin.calc_position(travel)
        dock = (home_pos[0] - travel_pos[0],
                home_pos[1] - travel_pos[1] + self.calibration_y_correction)
        if not self._is_near_nominal(dock_id, dock):
            raise gcmd.error(
                "Dock %d was found at x=%.3f y=%.3f, more than %.1fmm away"
                " from where it is expected (x=%.3f y=%.3f). Nothing was"
                " saved. Check the dock, and that you used the right one."
                % (dock_id, dock[0], dock[1], self.dock_tolerance,
                   nominal[0], nominal[1]))
        self.docks[dock_id] = dock
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.name, 'dock%d_position' % (dock_id,),
                       "%.3f, %.3f" % dock)
        gcmd.respond_info(
            "Dock %d: x=%.3f y=%.3f\nThe SAVE_CONFIG command will update the"
            " printer config file and restart the printer."
            % (dock_id, dock[0], dock[1]))

    def _get_due_status(self):
        due = self.change_due
        if due is None:
            return None
        return {'tool': -1 if due['to_tool'] is None else due['to_tool'],
                'dock': due['dock'], 'kind': due['kind'],
                'number': due['number'], 'motors_off': due['motors_off']}
    def get_status(self, eventtime):
        # (a print of a host that began since the last check, #222)
        self._look()
        job = self.print_job
        print_active = self._print_or_pause()
        bare_pause = print_active and not self._print_or_pause(False)
        host = self.from_host
        state = "unchecked"
        if self.verified:
            state = "unknown_nozzle" if self.unknown_nozzle else "ready"
        return {'state': state,
                'tool': -1 if self.tool is None else self.tool,
                'head_open': self.head_open,
                'busy': self.busy,
                'notice': self.notice,
                'tool_count': self.tool_count,
                'targets': list(self.targets),
                'docks': [list(d) if d is not None else None
                          for d in self.docks],
                'offsets': [list(o) for o in self.offsets],
                'calibrating': self.calibrating,
                # The dock that the head was put into by hand, or that a
                # change was cut short in, until it is out of there: also
                # after the calibration was given up, and after a restart
                'head_in_dock': self.head_in_dock,
                # Whether the head is where it may go on to over the bed: X
                # and Y homed, and in front of the docks as they were
                # calibrated.  (For a macro, which reads this once, before
                # its first command: what a step of its own changes of it,
                # it does not see.)
                'out_of_docks': (self.toolhead is not None
                                 and self.is_out_of_docks()),
                # What waits for somebody who may have a hand at the
                # tools, and how to end it (a text), or None
                'hands_on': self.get_unfinished(fresh=False),
                'stats': dict(self.counts),
                'last_change': dict(self.last_change),
                # A tool change of the print that failed and waits to be
                # repeated: the tool that the print wants (-1: none), the
                # dock and the half ("park" or "pick") that failed, the number
                # of the question (0: it is still to come), and whether the
                # head has to be pushed out of the docks by hand.  Or None
                'change_due': self._get_due_status(),
                'lock_pending': bool(self.finish_lock),
                'extruded': [round(e, 1) for e in self.extruded],
                'extruded_id': self.extruded_id,
                # The print job (PrintJob): its number, "file", "host" or
                # None, and "printing", "paused" or "none"
                'job': job.number,
                'job_source': job.source,
                'job_state': job.state,
                # ... and how many pauses there were since klippy started: the
                # number of the one that it is in while it is "paused"
                'pause': self._count_pauses(),
                # A print that runs or is paused: of a file, and also of a
                # host that streams it to the pseudo-terminal, which
                # print_stats does not see (#201).  And a pause with no
                # print, which holds a place to go back to (#262): that
                # is pause_without_print as well, and pause_hint is what
                # a refusal adds for it.  (The line of a macro, typed in
                # the terminal of such a host, is no print, #257.)
                'print_active': print_active,
                'pause_without_print': bare_pause,
                'pause_hint': PAUSE_HINT if bare_pause else "",
                # Whether a print of a host runs or is paused, and how
                # many there were since klippy started; print_stats
                # counts those of files (#222)
                'host_print': host is not None,
                'host_prints': self.host_prints,
                # ... and whether its host said that it is paused (#277)
                'host_paused': host is not None and host.paused,
                # ... and what the idle timeout switched off in that pause
                'host_pause_temp': 0. if host is None else host.pause_temp}

def load_config(config):
    # (which commands may run now: a table of all of them)
    config.get_printer().load_object(config, 'indx_gate')
    return IndxToolchanger(config)
