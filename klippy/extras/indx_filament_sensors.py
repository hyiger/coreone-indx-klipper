# The filament sensors of the tools of a Prusa INDX
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# Each tool has a sensor where its filament enters the printer (Prusa's
# "side" sensors; the head has none).  They hang on the extension board,
# which reports all eight in one register of its status: two bits each -
# not read yet, no filament, filament, not connected.  Which of the two
# readings means "filament" differs from sensor to sensor, so each has
# to be told once (INDX_FILAMENT_SENSOR_CALIBRATE).
#
# The board is asked through [stock_extension] - while the head is
# polled that takes a micro-controller whose firmware can ask another
# device of the bus in between (indx_head_aux_request).  With an older
# firmware the sensors are read once, when klippy starts.
#
# Each sensor is an object as [filament_switch_sensor] makes one
# ("filament_switch_sensor tool0" ...): QUERY_FILAMENT_SENSOR and
# SET_FILAMENT_SENSOR work on it, a frontend shows it, and [filaments]
# takes it as "sensor_tool0".
#
# When the filament of the tool in the head runs out during a print,
# the print goes on with the tool whose spool is joined to it
# ([indx_tool_mapping], M864 J) or is paused.
import logging
from . import stock_extension

SENSOR_COUNT = stock_extension.FILAMENT_SENSOR_COUNT
RAW_NO_FILAMENT, RAW_HAS_FILAMENT = 1, 2
POLARITIES = {'normal': False, 'inverted': True, 'unknown': None}
# Readings in a row that a change takes
DEBOUNCE = 2
# Polls in a row without an answer that are worth a word
MAX_ERRORS = 10

class ToolSensor:
    def __init__(self, parent, tool):
        self.parent = parent
        self.tool = tool
        self.name = "tool%d" % (tool,)
        self.enabled = True
        # What the board said last (None: nothing of use)
        self.raw = None
        self.state = "unknown"
        # The last that is known, and what a reading has to repeat to
        # change it
        self.detected = False
        self.pending = None
        self.pending_count = 0
        gcode = parent.gcode
        gcode.register_mux_command(
            "QUERY_FILAMENT_SENSOR", "SENSOR", self.name,
            self.cmd_QUERY_FILAMENT_SENSOR,
            desc=self.cmd_QUERY_FILAMENT_SENSOR_help)
        gcode.register_mux_command(
            "SET_FILAMENT_SENSOR", "SENSOR", self.name,
            self.cmd_SET_FILAMENT_SENSOR,
            desc=self.cmd_SET_FILAMENT_SENSOR_help)
    def note_raw(self, raw, polarity):
        if raw not in (RAW_NO_FILAMENT, RAW_HAS_FILAMENT):
            # Not a reading: what was known stays
            self.raw = self.pending = None
            self.state = stock_extension.FILAMENT_SENSOR_STATES[raw]
            return
        self.raw = raw
        if polarity is None:
            self.pending = None
            self.state = "not_calibrated"
            return
        present = (raw == RAW_HAS_FILAMENT) != polarity
        first = self.state not in ("has_filament", "no_filament")
        if present != self.pending:
            self.pending = present
            self.pending_count = 0
        self.pending_count += 1
        if first or self.pending_count >= DEBOUNCE:
            self.detected = present
            self.state = "has_filament" if present else "no_filament"
    def get_status(self, eventtime):
        return {'filament_detected': self.detected, 'enabled': self.enabled,
                'state': self.state}
    cmd_QUERY_FILAMENT_SENSOR_help = "Query the status of the Filament Sensor"
    def cmd_QUERY_FILAMENT_SENSOR(self, gcmd):
        gcmd.respond_info("Filament Sensor %s: %s"
                          % (self.name, self.parent.describe(self)))
    cmd_SET_FILAMENT_SENSOR_help = "Sets the filament sensor on/off"
    def cmd_SET_FILAMENT_SENSOR(self, gcmd):
        self.enabled = bool(gcmd.get_int("ENABLE", 1))

# The script of a runout, or None.  An empty runout_gcode, as a later
# section that takes away the one of machine.cfg has it, is none: a
# script that does nothing would let the print go on without filament,
# with neither the spool join nor the pause.
def load_runout_gcode(config):
    if not config.get('runout_gcode', '').strip():
        return None
    gcode_macro = config.get_printer().load_object(config, 'gcode_macro')
    return gcode_macro.load_template(config, 'runout_gcode')

class IndxFilamentSensors:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.gcode = printer.lookup_object('gcode')
        self.extension = printer.load_object(
            config, config.get('extension', 'stock_extension'))
        self.poll_interval = config.getfloat('poll_interval', 0.5,
                                             minval=0.1, maxval=10.)
        names = config.getlist('polarity', ['unknown'] * SENSOR_COUNT,
                               count=SENSOR_COUNT)
        for name in names:
            if name not in POLARITIES:
                raise config.error(
                    "polarity in [%s] must be 'normal', 'inverted' or"
                    " 'unknown' for each of the %d tools, not '%s'"
                    % (self.name, SENSOR_COUNT, name))
        self.polarity = [POLARITIES[name] for name in names]
        self.runout_pause = config.getboolean('pause_on_runout', True)
        if self.runout_pause:
            printer.load_object(config, 'pause_resume')
        self.runout_gcode = load_runout_gcode(config)
        self.sensors = [ToolSensor(self, tool)
                        for tool in range(SENSOR_COUNT)]
        for sensor in self.sensors:
            printer.add_object("filament_switch_sensor %s" % (sensor.name,),
                               sensor)
        # "startup", "ok", "no_answer", or "startup_only" (the firmware
        # of the micro-controller can not ask the board later on)
        self.state = "startup"
        self.errors = 0
        self.poll_timer = None
        # Moves that end on a sensor of the head are not to be delayed
        # (set while one runs, as the hold of stock_extension.py)
        self.hold = False
        self.head = None
        # Tools whose runout was acted on, and in which print (its number:
        # PrintJob of the tool changer), and the one it was for last in the
        # print that runs, with the number of that one
        self.handled, self.handled_job = set(), None
        self.runout_tool = self.runout_job = None
        self.was_printing = False
        printer.register_event_handler("klippy:ready", self._handle_ready)
        printer.register_event_handler("klippy:shutdown",
                                       self._handle_shutdown)
        printer.register_event_handler("homing:homing_move_begin",
                                       self._handle_homing_move_begin)
        printer.register_event_handler("homing:homing_move_end",
                                       self._handle_homing_move_end)
        printer.register_event_handler("gcode:command_error",
                                       self._handle_command_error)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
        self.gcode.register_command(
            "INDX_FILAMENT_SENSORS", self.cmd_INDX_FILAMENT_SENSORS,
            desc=self.cmd_INDX_FILAMENT_SENSORS_help)
        self.gcode.register_command(
            "INDX_FILAMENT_SENSOR_CALIBRATE",
            self.cmd_INDX_FILAMENT_SENSOR_CALIBRATE,
            desc=self.cmd_INDX_FILAMENT_SENSOR_CALIBRATE_help)
    def _handle_ready(self):
        ext = self.extension
        if ext.bus.mcu.is_fileoutput():
            return
        if ext.have_status:
            # What the board said when it was started
            self._note_raw(ext.status['filament_sensors'])
        user = ext.bus.runtime_user
        if user is not None:
            self.head = self.printer.lookup_object(user, None)
        if self.head is not None and not self.head.has_aux_requests():
            self.state = "startup_only"
            logging.info(
                "%s: the firmware of the micro-controller can not ask the"
                " extension board while the head is polled - the sensors"
                " were read once", self.name)
            return
        self.poll_timer = self.reactor.register_timer(
            self._poll_event, self.reactor.monotonic() + self.poll_interval)
    def _handle_shutdown(self):
        if self.poll_timer is not None:
            self.reactor.update_timer(self.poll_timer, self.reactor.NEVER)
    def _handle_homing_move_begin(self, hmove):
        self.hold = True
        if self.head is not None and self.poll_timer is not None:
            self.head.aux_wait_idle()
    def _handle_homing_move_end(self, hmove):
        self.hold = False
    def _handle_command_error(self):
        self.hold = False
    # A runout says nothing about the print after the one that it was in
    def _handle_job(self, number, source, state, prev_state):
        if state == "none" or number != self.runout_job:
            self.runout_tool = self.runout_job = None
    def _note_raw(self, raw):
        for sensor, value, polarity in zip(self.sensors, raw, self.polarity):
            sensor.note_raw(value, polarity)
    def _poll_event(self, eventtime):
        if not self.hold and not self.printer.is_shutdown():
            try:
                self._poll()
            except Exception:
                # (a sensor that can not be read stops nothing)
                logging.exception("%s: poll", self.name)
        return self.reactor.monotonic() + self.poll_interval
    def _poll(self):
        status = self.extension.read_status()
        if status is not None:
            self.errors = 0
            self.state = "ok"
            self._note_raw(status['filament_sensors'])
        else:
            self.errors += 1
            if self.errors == MAX_ERRORS:
                self.state = "no_answer"
                logging.info("%s: no status from the extension board (%s)",
                             self.name, self.extension.status_error)
        self._check_runout()
    # "printing", "paused", or something else.  A print is a file that
    # the printer prints, or one that a host prints by sending its
    # g-code (the tool changer tells those from g-code that a user
    # types).
    def _print_state(self):
        now = self.reactor.monotonic()
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            # (its pause, not one that is left of the print before, #408)
            if changer.current_job(False)[2] == "paused":
                return "paused"
            return "printing" if changer.is_printing() else "standby"
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if (pause_resume is not None
            and pause_resume.get_status(now)['is_paused']):
            return "paused"
        print_stats = self.printer.lookup_object('print_stats', None)
        if print_stats is None:
            return "standby"
        return print_stats.get_status(now)['state']
    def _tool_in_head(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None or changer.tool is None:
            return None
        return changer.tool if changer.tool < SENSOR_COUNT else None
    def _job_number(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        return None if changer is None else changer.current_job(False)[0]
    # Did the filament of the tool that prints run out?
    def _check_runout(self):
        state = self._print_state()
        printing = state == "printing"
        job = self._job_number()
        if (state not in ("printing", "paused") or job != self.handled_job
            or (printing and not self.was_printing)):
            # A print that starts, or goes on after a pause, is stopped
            # again if the tool is (still) without filament
            self.handled.clear()
        self.was_printing, self.handled_job = printing, job
        for sensor in self.sensors:
            if sensor.state == "has_filament":
                self.handled.discard(sensor.tool)
        tool = self._tool_in_head()
        if not printing or tool is None or tool in self.handled:
            return
        sensor = self.sensors[tool]
        if sensor.state != "no_filament" or not sensor.enabled:
            return
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None and (changer.busy
                                    or not changer.is_print_tool(tool)):
            # (a tool change is under way, or the print has not used the
            # tool yet: one that was left in the head before it.  It is
            # looked at again once it is clear which one prints)
            return
        self.handled.add(tool)
        self.reactor.register_callback(lambda e: self._runout(tool, job))
    def _runout(self, tool, job):
        # (an error in a callback of the reactor would stop klippy)
        try:
            # Between two commands of the print
            with self.gcode.get_mutex():
                handled = self._handle_runout(tool, job)
            if handled and self._print_state() == "paused":
                self.printer.send_event("indx_beeper:needs_user")
        except Exception:
            logging.exception("%s: runout of tool %d", self.name, tool)
    # (True: it did run out, and something was done about it)
    def _handle_runout(self, tool, job):
        # What was seen may be over by now: this had to wait for the
        # command that was running, which may have been a tool change, or
        # the last one of the print (what the next one needs is seen by the
        # next look, #486)
        if self._job_number() != job:
            return False
        sensor = self.sensors[tool]
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if (self._tool_in_head() != tool or sensor.state != "no_filament"
            or not sensor.enabled or self._print_state() != "printing"
            or (changer is not None and not changer.is_print_tool(tool))):
            self.handled.discard(tool)
            return False
        self.runout_tool, self.runout_job = tool, job
        logging.info("%s: the filament of tool %d ran out", self.name, tool)
        self.gcode.respond_info("Tool %d ran out of filament" % (tool,))
        pause_resume = self.printer.lookup_object('pause_resume', None)
        mapping = self.printer.lookup_object('indx_tool_mapping', None)
        script = None
        try:
            if self.runout_gcode is not None:
                context = self.runout_gcode.create_template_context()
                context['tool'] = tool
                script = self.runout_gcode.render(context)
            elif (mapping is not None
                  and mapping.joins.get_spool_2(tool) is not None):
                script = "INDX_SPOOL_JOIN"
            elif self.runout_pause:
                script = "PAUSE"
                if not pause_resume.send_pause_command():
                    # (the print came to its end before it could stop)
                    return False
            else:
                script = ""
            self.gcode.run_script_from_command(script + "\nM400")
            return True
        except Exception as e:
            if getattr(e, 'is_asked', False):
                # (the print is being canceled: that has the next turn)
                return True
            logging.exception("%s: runout script", self.name)
        # A join (or a script) that failed must not leave the print going
        # on without filament.  (One that is over by now, or before it could
        # stop, has nothing to pause.  Its PAUSE fails for that, and a host
        # may have begun its next print in it, #502)
        if (script == "PAUSE" or not self.runout_pause
            or self.printer.is_shutdown() or self._job_number() != job
            or self._print_state() not in ("printing", "paused")
            or not pause_resume.send_pause_command()):
            return True
        self.gcode.respond_info(
            "The next step failed (see the log), so the print is paused")
        try:
            self.gcode.run_script_from_command("PAUSE\nM400")
        except Exception:
            logging.exception("%s: pause after a failed runout script",
                              self.name)
        return True
    # For a spool join: a sensor that is off or has no reading says nothing,
    # nor does what they said when klippy started ("startup_only") or before
    # the board stopped to answer
    def is_empty(self, tool):
        return (self.state == "ok" and tool < len(self.sensors)
                and self.sensors[tool].enabled
                and self.sensors[tool].state == "no_filament")
    def describe(self, sensor):
        text = {"has_filament": "filament detected",
                "no_filament": "filament not detected",
                "not_calibrated": "not calibrated"
                " (INDX_FILAMENT_SENSOR_CALIBRATE)",
                "uninitialized": "not read by the extension board yet",
                "disconnected": "not connected",
                "unknown": "not read yet"}[sensor.state]
        if not sensor.enabled:
            text += ", switched off"
        return text
    cmd_INDX_FILAMENT_SENSORS_help = ("Report the filament sensors of the"
                                      " tools")
    def cmd_INDX_FILAMENT_SENSORS(self, gcmd):
        when = {"ok": "now", "startup": "when Klipper started",
                "no_answer": "before the extension board stopped answering",
                "startup_only": "when Klipper started (the microcontroller's"
                " firmware is too old to read them later)"}[self.state]
        msg = ["Filament sensors, as read %s:" % (when,)]
        for sensor in self.sensors:
            msg.append("tool %d: %s" % (sensor.tool, self.describe(sensor)))
        gcmd.respond_info("\n".join(msg))
    cmd_INDX_FILAMENT_SENSOR_CALIBRATE_help = (
        "Calibrate the filament sensors with what the tools hold now"
        " (FILAMENT=1: filament, 0: none)")
    def cmd_INDX_FILAMENT_SENSOR_CALIBRATE(self, gcmd):
        filament = bool(gcmd.get_int('FILAMENT', minval=0, maxval=1))
        tools = list(range(SENSOR_COUNT))
        if gcmd.get('TOOLS', None) is not None:
            try:
                tools = sorted(set([int(t) for t in
                                    gcmd.get('TOOLS').split(',')]))
            except ValueError:
                raise gcmd.error("TOOLS must be a list of tool numbers")
            if not tools or tools[0] < 0 or tools[-1] >= SENSOR_COUNT:
                raise gcmd.error("Tool numbers go from 0 to %d"
                                 % (SENSOR_COUNT - 1,))
        when = ""
        if self.poll_timer is not None:
            status = self.extension.read_status()
            if status is None:
                raise gcmd.error("No status from the extension board (%s)"
                                 % (self.extension.status_error,))
        elif self.extension.have_status:
            # (a micro-controller that can not ask the board later on)
            status = self.extension.status
            when = " when Klipper started"
        else:
            raise gcmd.error("The extension board wasn't read")
        raw = status['filament_sensors']
        done, skipped = [], []
        for tool in tools:
            if raw[tool] not in (RAW_NO_FILAMENT, RAW_HAS_FILAMENT):
                skipped.append("tool %d (%s)" % (
                    tool, stock_extension.FILAMENT_SENSOR_STATES[raw[tool]]))
                continue
            self.polarity[tool] = (raw[tool] == RAW_HAS_FILAMENT) != filament
            done.append(tool)
        self._note_raw(raw)
        names = {value: name for name, value in POLARITIES.items()}
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.name, 'polarity',
                       ", ".join([names[p] for p in self.polarity]))
        msg = []
        if done:
            msg.append(
                "The sensor readings of tool %s%s now count as %s."
                % (", ".join(["%d" % (t,) for t in done]), when,
                   "filament" if filament else "no filament"))
            msg.append("The SAVE_CONFIG command will update the printer"
                       " config file\nwith that and restart the printer.")
        if skipped:
            msg.append("Not calibrated because there's no reading: %s"
                       % (", ".join(skipped),))
        gcmd.respond_info("\n".join(msg))
    def get_status(self, eventtime):
        return {'state': self.state,
                'sensors': [s.state for s in self.sensors],
                'filament_detected': [s.detected for s in self.sensors],
                'enabled': [s.enabled for s in self.sensors],
                'runout_tool': self.runout_tool,
                'runout_job': self.runout_job}

def load_config(config):
    return IndxFilamentSensors(config)
