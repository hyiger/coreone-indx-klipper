# Parse gcode commands
#
# Copyright (C) 2016-2025  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, logging, collections, shlex, operator

class CommandError(Exception):
    pass

# Custom "tuple" class for coordinates - add easy access to x, y, z components
class Coord(tuple):
    __slots__ = ()
    def __new__(cls, t):
        if len(t) < 4:
            t = tuple(t) + (0,) * (4 - len(t))
        return tuple.__new__(cls, t)
    x = property(operator.itemgetter(0))
    y = property(operator.itemgetter(1))
    z = property(operator.itemgetter(2))
    e = property(operator.itemgetter(3))

# Class for handling gcode command parameters (gcmd)
class GCodeCommand:
    error = CommandError
    def __init__(self, gcode, command, commandline, params, need_ack):
        self._command = command
        self._commandline = commandline
        self._params = params
        self._need_ack = need_ack
        # Method wrappers
        self.respond_info = gcode.respond_info
        self.respond_raw = gcode.respond_raw
    def get_command(self):
        return self._command
    def get_commandline(self):
        return self._commandline
    def get_command_parameters(self):
        return self._params
    def get_raw_command_parameters(self):
        command = self._command
        origline = self._commandline
        param_start = len(command)
        param_end = len(origline)
        if origline[:param_start].upper() != command:
            # Skip any gcode line-number and ignore any trailing checksum
            param_start += origline.upper().find(command)
            end = origline.rfind('*')
            if end >= 0 and origline[end+1:].isdigit():
                param_end = end
        if origline[param_start:param_start+1].isspace():
            param_start += 1
        return origline[param_start:param_end]
    def ack(self, msg=None):
        if not self._need_ack:
            return False
        ok_msg = "ok"
        if msg:
            ok_msg = "ok %s" % (msg,)
        self.respond_raw(ok_msg)
        self._need_ack = False
        return True
    # Parameter parsing helpers
    class sentinel: pass
    def get(self, name, default=sentinel, parser=str, minval=None, maxval=None,
            above=None, below=None):
        value = self._params.get(name)
        if value is None:
            if default is self.sentinel:
                raise self.error("Error on '%s': missing %s"
                                 % (self._commandline, name))
            return default
        try:
            value = parser(value)
        except:
            raise self.error("Error on '%s': unable to parse %s"
                             % (self._commandline, value))
        if minval is not None and value < minval:
            raise self.error("Error on '%s': %s must have minimum of %s"
                             % (self._commandline, name, minval))
        if maxval is not None and value > maxval:
            raise self.error("Error on '%s': %s must have maximum of %s"
                             % (self._commandline, name, maxval))
        if above is not None and value <= above:
            raise self.error("Error on '%s': %s must be above %s"
                             % (self._commandline, name, above))
        if below is not None and value >= below:
            raise self.error("Error on '%s': %s must be below %s"
                             % (self._commandline, name, below))
        return value
    def get_int(self, name, default=sentinel, minval=None, maxval=None):
        return self.get(name, default, parser=int, minval=minval, maxval=maxval)
    # ("nan" would pass every limit of get(), and "inf" is no number that a
    # command could mean: neither can be parsed)
    def _parse_float(self, value):
        value = float(value)
        if value * 0. != 0.:
            raise ValueError("not a finite number")
        return value
    def get_float(self, name, default=sentinel, minval=None, maxval=None,
                  above=None, below=None):
        return self.get(name, default, parser=self._parse_float,
                        minval=minval, maxval=maxval, above=above, below=below)

# Parse and dispatch G-Code commands
class GCodeDispatch:
    error = CommandError
    Coord = Coord
    def __init__(self, printer):
        self.printer = printer
        self.is_fileinput = not not printer.get_start_args().get("debuginput")
        printer.register_event_handler("klippy:ready", self._handle_ready)
        printer.register_event_handler("klippy:shutdown", self._handle_shutdown)
        printer.register_event_handler("klippy:disconnect",
                                       self._handle_disconnect)
        # Command handling
        self.is_printer_ready = False
        self.mutex = printer.get_reactor().mutex()
        self.script_depth = 0
        self.output_callbacks = []
        self.base_gcode_handlers = self.gcode_handlers = {}
        self.ready_gcode_handlers = {}
        self.mux_commands = {}
        self.gcode_help = {}
        self.status_commands = {}
        # Register commands needed before config file is loaded
        handlers = ['M110', 'M112', 'M115',
                    'RESTART', 'FIRMWARE_RESTART', 'ECHO', 'STATUS', 'HELP']
        for cmd in handlers:
            func = getattr(self, 'cmd_' + cmd)
            desc = getattr(self, 'cmd_' + cmd + '_help', None)
            self.register_command(cmd, func, True, desc)
    def is_traditional_gcode(self, cmd):
        # A "traditional" g-code command is a letter and followed by a number
        try:
            cmd = cmd.upper().split()[0]
            val = float(cmd[1:])
            return cmd[0].isupper() and cmd[1].isdigit()
        except:
            return False
    def register_command(self, cmd, func, when_not_ready=False, desc=None):
        if func is None:
            old_cmd = self.ready_gcode_handlers.get(cmd)
            if cmd in self.ready_gcode_handlers:
                del self.ready_gcode_handlers[cmd]
            if cmd in self.base_gcode_handlers:
                del self.base_gcode_handlers[cmd]
            self._build_status_commands()
            return old_cmd
        if cmd in self.ready_gcode_handlers:
            raise self.printer.config_error(
                "gcode command %s already registered" % (cmd,))
        if not self.is_traditional_gcode(cmd):
            if (cmd.upper() != cmd or not cmd.replace('_', 'A').isalnum()
                or cmd[0].isdigit() or cmd[1:2].isdigit()):
                raise self.printer.config_error(
                    "Can't register '%s' as it is an invalid name" % (cmd,))
            origfunc = func
            func = lambda params: origfunc(self._get_extended_params(params))
        self.ready_gcode_handlers[cmd] = func
        if when_not_ready:
            self.base_gcode_handlers[cmd] = func
        if desc is not None:
            self.gcode_help[cmd] = desc
        self._build_status_commands()
    def register_mux_command(self, cmd, key, value, func, desc=None):
        prev = self.mux_commands.get(cmd)
        if prev is None:
            handler = lambda gcmd: self._cmd_mux(cmd, gcmd)
            self.register_command(cmd, handler, desc=desc)
            self.mux_commands[cmd] = prev = (key, {})
        prev_key, prev_values = prev
        if prev_key != key:
            raise self.printer.config_error(
                "mux command %s %s %s may have only one key (%s)" % (
                    cmd, key, value, prev_key))
        if value in prev_values:
            raise self.printer.config_error(
                "mux command %s %s %s already registered (%s)" % (
                    cmd, key, value, prev_values))
        prev_values[value] = func
    def get_command_help(self):
        return dict(self.gcode_help)
    def get_status(self, eventtime):
        return {'commands': self.status_commands}
    def _build_status_commands(self):
        commands = {cmd: {} for cmd in self.gcode_handlers}
        for cmd in self.gcode_help:
            if cmd in commands:
                commands[cmd]['help'] = self.gcode_help[cmd]
        self.status_commands = commands
    def register_output_handler(self, cb):
        self.output_callbacks.append(cb)
    def _handle_shutdown(self):
        if not self.is_printer_ready:
            return
        self.is_printer_ready = False
        self.gcode_handlers = self.base_gcode_handlers
        self._build_status_commands()
        self._respond_state("Shutdown")
    def _handle_disconnect(self):
        self._respond_state("Disconnect")
    def _handle_ready(self):
        self.is_printer_ready = True
        self.gcode_handlers = self.ready_gcode_handlers
        self._build_status_commands()
        self._respond_state("Ready")
    # Parse input into commands
    args_r = re.compile('([A-Z_]+|[A-Z*])')
    def _split_line(self, line, maxsplit=0):
        # Ignore comments and leading/trailing spaces
        line = line.strip()
        cpos = line.find(';')
        if cpos >= 0:
            line = line[:cpos]
        # Break line into parts and determine command
        parts = self.args_r.split(line.upper(), maxsplit)
        if ''.join(parts[:2]) == 'N':
            # Skip line number at start of command
            cmd = ''.join(parts[3:5]).strip()
        else:
            cmd = ''.join(parts[:3]).strip()
        return cmd, parts
    def _parse_line(self, line, need_ack=False):
        cmd, parts = self._split_line(line)
        # Build gcode "params" dictionary
        params = { parts[i]: parts[i+1].strip()
                   for i in range(1, len(parts), 2) }
        return GCodeCommand(self, cmd, line.strip(), params, need_ack)
    # The name of the command that a line is, spelled as its handler is
    # registered: for who has to know it before it has its turn.  (Three parts
    # are enough for that: a whole file may be asked about)
    def get_command_name(self, line):
        return self._split_line(line, 3)[0]
    # The one command that a script consists of, next to comments, or None:
    # for who has to know what it is before it has its turn
    def get_single_command(self, script):
        gcmds = [self._parse_line(line) for line in script.split('\n')]
        gcmds = [gcmd for gcmd in gcmds if gcmd.get_command()]
        return gcmds[0] if len(gcmds) == 1 else None
    def _process_commands(self, commands, need_ack=True):
        for line in commands:
            gcmd = self._parse_line(line, need_ack)
            cmd = gcmd.get_command()
            # Invoke handler for command
            handler = self.gcode_handlers.get(cmd, self.cmd_default)
            try:
                handler(gcmd)
            except self.error as e:
                # (what somebody ended on purpose is no error to show:
                # soft_cancel.py)
                if not getattr(e, 'is_asked', False):
                    self._respond_error(str(e))
                self.printer.send_event("gcode:command_error")
                if not need_ack:
                    raise
            except:
                msg = 'Internal error on command:"%s"' % (cmd,)
                logging.exception(msg)
                self.printer.invoke_shutdown(msg)
                self._respond_error(msg)
                if not need_ack:
                    raise
            gcmd.ack()
    # A line of the input that can not be run is an error of that line, with
    # the answer that each line of the input gets
    def refuse_line(self, line, msg):
        self._respond_error(msg)
        self.printer.send_event("gcode:command_error")
        self.skip_line(line)
    # ... and that answer alone, for one that is left out
    def skip_line(self, line):
        GCodeCommand(self, "", line, {}, True).ack()
    def run_script_from_command(self, script):
        # (what a command runs is told from what was sent: indx_gate.py)
        self.script_depth += 1
        try:
            self._process_commands(script.split('\n'), need_ack=False)
        finally:
            self.script_depth -= 1
    def run_script(self, script):
        with self.mutex:
            self._process_commands(script.split('\n'), need_ack=False)
    def get_mutex(self):
        return self.mutex
    # For a timer or a button, which hold the mutex themselves
    # (get_mutex): a script that is sent, not the steps of a command
    def run_script_in_mutex(self, script):
        self._process_commands(script.split('\n'), need_ack=False)
    def create_gcode_command(self, command, commandline, params):
        return GCodeCommand(self, command, commandline, params, False)
    # Response handling
    def respond_raw(self, msg):
        for cb in self.output_callbacks:
            cb(msg)
    def respond_info(self, msg, log=True):
        if log:
            logging.info(msg)
        lines = [l.strip() for l in msg.strip().split('\n')]
        self.respond_raw("// " + "\n// ".join(lines))
    def _respond_error(self, msg):
        logging.warning(msg)
        lines = msg.strip().split('\n')
        if len(lines) > 1:
            self.respond_info("\n".join(lines), log=False)
        self.respond_raw('!! %s' % (lines[0].strip(),))
        if self.is_fileinput:
            self.printer.request_exit('error_exit')
    def _respond_state(self, state):
        self.respond_info("Klipper state: %s" % (state,), log=False)
    # Parameter parsing helpers
    def _get_extended_params(self, gcmd):
        rawparams = gcmd.get_raw_command_parameters()
        # Extract args while allowing shell style quoting
        s = shlex.shlex(rawparams, posix=True)
        s.whitespace_split = True
        s.commenters = '#;'
        try:
            eparams = [earg.split('=', 1) for earg in s]
            eparams = { k.upper(): v for k, v in eparams }
        except ValueError as e:
            raise self.error("Malformed command '%s'"
                             % (gcmd.get_commandline(),))
        # Update gcmd with new parameters
        gcmd._params.clear()
        gcmd._params.update(eparams)
        return gcmd
    # G-Code special command handlers
    def cmd_default(self, gcmd):
        cmd = gcmd.get_command()
        if cmd == 'M105':
            # Don't warn about temperature requests when not ready
            gcmd.ack("T:0")
            return
        if cmd == 'M21':
            # Don't warn about sd card init when not ready
            return
        if not self.is_printer_ready:
            raise gcmd.error(self.printer.get_state_message()[0])
            return
        if not cmd:
            cmdline = gcmd.get_commandline()
            if cmdline:
                logging.debug(cmdline)
            return
        if ' ' in cmd:
            # Handle M117/M118 gcode with numeric and special characters
            realcmd = cmd.split()[0]
            if realcmd in ["M117", "M118", "M23"]:
                handler = self.gcode_handlers.get(realcmd, None)
                if handler is not None:
                    gcmd._command = realcmd
                    handler(gcmd)
                    return
        elif cmd in ['M140', 'M104'] and not gcmd.get_float('S', 0.):
            # Don't warn about requests to turn off heaters when not present
            return
        elif cmd == 'M107' or (cmd == 'M106' and (
                not gcmd.get_float('S', 1.) or self.is_fileinput)):
            # Don't warn about requests to turn off fan when fan not present
            return
        gcmd.respond_info('Unknown command:"%s"' % (cmd,))
    def _cmd_mux(self, command, gcmd):
        key, values = self.mux_commands[command]
        if None in values:
            key_param = gcmd.get(key, None)
        else:
            key_param = gcmd.get(key)
        if key_param not in values:
            keys = []
            guess = ""
            for value in values:
                if value is None:
                    continue
                keys.append("\'%s\'" % value)
                if len(key_param) and key_param in value:
                    guess = ". Did you mean \'%s\'?" % value
            if guess == "":
                guess = ". Options: %s" % (", ".join(k for k in keys))
            raise gcmd.error("The value '%s' is not valid for %s%s"
                             % (key_param, key, guess))
        values[key_param](gcmd)
    # Low-level G-Code commands that are needed before the config file is loaded
    def cmd_M110(self, gcmd):
        # Set Current Line Number
        pass
    def cmd_M112(self, gcmd):
        # Emergency Stop
        self.printer.invoke_shutdown("Shutdown due to M112 command")
    def cmd_M115(self, gcmd):
        # Get Firmware Version and Capabilities
        software_version = self.printer.get_start_args().get('software_version')
        kw = {"FIRMWARE_NAME": "Klipper", "FIRMWARE_VERSION": software_version}
        msg = " ".join(["%s:%s" % (k, v) for k, v in kw.items()])
        did_ack = gcmd.ack(msg)
        if not did_ack:
            gcmd.respond_info(msg)
    def request_restart(self, result):
        if self.is_printer_ready:
            toolhead = self.printer.lookup_object('toolhead')
            print_time = toolhead.get_last_move_time()
            if result == 'exit':
                logging.info("Exiting (print time %.3fs)" % (print_time,))
            self.printer.send_event("gcode:request_restart", print_time)
            toolhead.dwell(0.500)
            toolhead.wait_moves()
        self.printer.request_exit(result)
    cmd_RESTART_help = "Reload config file and restart host software"
    def cmd_RESTART(self, gcmd):
        self.request_restart('restart')
    cmd_FIRMWARE_RESTART_help = "Restart firmware, host, and reload config"
    def cmd_FIRMWARE_RESTART(self, gcmd):
        self.request_restart('firmware_restart')
    def cmd_ECHO(self, gcmd):
        gcmd.respond_info(gcmd.get_commandline(), log=False)
    cmd_STATUS_help = "Report the printer status"
    def cmd_STATUS(self, gcmd):
        if self.is_printer_ready:
            self._respond_state("Ready")
            return
        msg = self.printer.get_state_message()[0]
        msg = msg.rstrip() + "\nKlipper state: Not ready"
        raise gcmd.error(msg)
    cmd_HELP_help = "Report the list of available extended G-Code commands"
    def cmd_HELP(self, gcmd):
        cmdhelp = []
        if not self.is_printer_ready:
            cmdhelp.append("Printer is not ready - not all commands available.")
        cmdhelp.append("Available extended commands:")
        for cmd in sorted(self.gcode_handlers):
            if cmd in self.gcode_help:
                cmdhelp.append("%-10s: %s" % (cmd, self.gcode_help[cmd]))
        gcmd.respond_info("\n".join(cmdhelp), log=False)

# A line of the input whose command is not UTF-8 (with "\xNN" for a byte that
# is no text)
class InvalidLine(str):
    pass

# How many lines of a host may wait for their turn, and how many more are read
# meanwhile: those are only looked at for an M112.  (More than a host that
# waits for answers sends ahead.  All of them run, also if the script that wrote
# them has ended meanwhile)
MAX_LINES = 20
MAX_LINES_HELD = 1000
# ... and before a pause: as many as were read, or a line of the print would run
# where the head is parked (#517).  (A host with more of them on their way waits
# for no answer: it writes a whole file, and would never be paused)
MAX_LINES_AHEAD = MAX_LINES_HELD
# How long a host may take for its next line, once it reads an "ok", and how
# long to read at most until that long nothing came, or for the end of a line
# (seconds)
LAST_LINE_TIME = .100
READ_TIME = 3.

# Support reading gcode from a pseudo-tty interface
class GCodeIO:
    def __init__(self, printer):
        self.printer = printer
        self.gcode = printer.lookup_object('gcode')
        self.gcode_mutex = self.gcode.get_mutex()
        self.fd = printer.get_start_args().get("gcode_fd")
        self.reactor = printer.get_reactor()
        self.is_printer_ready = False
        self.is_processing_data = False
        self.is_fileinput = not not printer.get_start_args().get("debuginput")
        self.pipe_is_active = True
        self.fd_handle = None
        if not self.is_fileinput:
            self.gcode.register_output_handler(self._respond_raw)
            self.fd_handle = self.reactor.register_fd(self.fd,
                                                      self._process_data)
        self.partial_input = b""
        self.read_time = 0.
        self.pending_commands = []
        # Lines that were read while as many waited as may
        self.held_lines = []
        self.bytes_read = 0
        self.moves_read = 0
        # The moves that ran, and whether a line of this input runs now
        # (it holds the mutex: no command of the API runs meanwhile)
        self.moves_run = 0
        self.is_dispatching = False
        # (those lines, which of them runs, and whether they run inside of a
        # command that waits for them: run_sent_lines)
        self.dispatching, self.dispatch_pos = [], 0
        self.in_command = False
        self.max_lines = MAX_LINES
        # The lines that were read and that had their turn, and how many had
        # been read when the print of the host was last cancelled (with one
        # of which only the start was).  The commands of the host that end that,
        # if they are among those lines
        self.lines_read = self.lines_run = self.lines_cancelled = 0
        self.stop_ends = ()
        # The number of a line whose end hadn't come when a pause began
        self.late_line = None
        self.input_log = collections.deque([], 50)
        # Register event handlers
        printer.register_event_handler("klippy:ready", self._handle_ready)
        printer.register_event_handler("klippy:shutdown", self._handle_shutdown)
        printer.register_event_handler("klippy:analyze_shutdown",
                                       self._handle_analyze_shutdown)
        printer.register_event_handler("pause_resume:cancel_host_print",
                                       self._handle_cancel)
        printer.register_event_handler("gcode:command_error",
                                       self._handle_command_error)
    # A cancel that did not come with these lines (a line of the host that
    # cancels its print is followed by what the host wants then).  The host is
    # told after this
    def _handle_cancel(self):
        if not self.is_dispatching:
            self.cancel_lines()
    # None of the lines that a host has sent by now runs any more, nor does one
    # once its end comes of which only the start was read (#476).  (What was
    # sent before the host could know of it: before it is told.)  until: but for
    # these commands of the host, and what it has sent after the first of them
    def cancel_lines(self, until=()):
        self.read_sent(float('inf'))
        self.lines_cancelled = self.lines_read + bool(self.partial_input)
        self.stop_ends = until
    # Read what a host has sent and what is on its way: its next line goes out
    # for the "ok" of the last one.  (With the mutex of g-code, so that none
    # of it runs)  whole: and the end of a line that has begun.  (Not of one
    # that a host has left long ago)
    def read_sent(self, max_lines, whole=False):
        self.max_lines = max_lines
        self._take_lines()
        self._start_reading()
        now, count = self.reactor.monotonic(), None
        end = now + READ_TIME
        while (now < end and len(self.pending_commands) < max_lines
               and (count != self.bytes_read
                    or (whole and self.partial_input
                        and now < self.read_time + READ_TIME))):
            count = self.bytes_read
            now = self.reactor.pause(now + LAST_LINE_TIME)
        self.max_lines = MAX_LINES
    # For a pause that is none of these lines, and that is to come after those
    # that a host has sent by now
    def run_sent_lines(self):
        self.read_sent(MAX_LINES_AHEAD, whole=True)
        self.late_line = None
        if self.partial_input and not self.held_lines:
            self.late_line = self.lines_read + 1
        self.in_command = True
        try:
            self._run_lines()
        finally:
            self.in_command = False
    def _handle_ready(self):
        self.is_printer_ready = True
        if self.is_fileinput:
            self._start_reading()
    def _start_reading(self):
        if self.fd_handle is None:
            self.fd_handle = self.reactor.register_fd(self.fd,
                                                      self._process_data)
    def _handle_analyze_shutdown(self, msg, details):
        out = []
        out.append("Dumping gcode input %d blocks" % (len(self.input_log),))
        for eventtime, data in self.input_log:
            out.append("Read %f: %s" % (eventtime, repr(data)))
        logging.info("\n".join(out))
    def _handle_shutdown(self):
        if not self.is_printer_ready:
            return
        self.is_printer_ready = False
        if self.is_fileinput:
            self.printer.request_exit('error_exit')
    def _do_debuginput_exit(self):
        while not all(self.printer.send_event('gcode:debuginput_exit')):
            self.reactor.pause(self.reactor.monotonic() + 0.010)
        self.gcode.request_restart('exit')
    move_r = re.compile(r'^G0*[0-3]$')
    def _is_move(self, line):
        return self.move_r.match(self.gcode.get_command_name(line)) is not None
    # (whatever is behind the number that doesn't make it another one)
    m112_r = re.compile(r'^M112(?![0-9.])')
    def _is_m112(self, line):
        return ('112' in line and self.m112_r.match(
            self.gcode.get_command_name(line)) is not None)
    # (whole lines are decoded, as a read may end within a character.  What a
    # comment is made of doesn't matter: a line that is left out may be the T3
    # or the G90 of a print)
    def _decode_line(self, line):
        text = line.decode(errors='backslashreplace')
        try:
            line.partition(b';')[0].decode()
        except UnicodeDecodeError:
            return InvalidLine(text)
        return text
    def _process_data(self, eventtime):
        # Read input, separate by newline, and run it
        try:
            data = os.read(self.fd, 4096)
        except os.error:
            logging.exception("Read g-code")
            return
        self.input_log.append(
            (eventtime, str(data.decode(errors='surrogateescape'))))
        self.bytes_read += len(data)
        self.read_time = eventtime
        lines = data.split(b'\n')
        lines[0] = self.partial_input + lines[0]
        self.partial_input = lines.pop()
        lines = [self._decode_line(line) for line in lines]
        # (also those that are held back: a host that announces nothing is
        # known by them, and somebody may pause its print before they run)
        self.moves_read += len([l for l in lines if self._is_move(l)])
        self.held_lines.extend(lines)
        self._take_lines()
        self.pipe_is_active = True
        # Special handling for debug file input EOF
        if not data and self.is_fileinput:
            self.reactor.unregister_fd(self.fd_handle)
            self.fd_handle = None
            if not self.is_processing_data:
                self._do_debuginput_exit()
            return
        # Check for M112 out-of-order (a file for debugging is read ahead)
        if not self.is_fileinput or len(self.pending_commands) < MAX_LINES:
            for line in lines:
                if self._is_m112(line):
                    self.gcode.cmd_M112(None)
        if self.is_processing_data:
            if self._is_full():
                # Stop reading input
                self.reactor.unregister_fd(self.fd_handle)
                self.fd_handle = None
            return
        # Process commands
        self.is_processing_data = True
        while self.pending_commands:
            # (they may have run by the time that the mutex is free)
            with self.gcode_mutex:
                self._run_lines()
            self._take_lines()
            if not self.is_fileinput and not self._is_full():
                self._start_reading()
        self.is_processing_data = False
        self._start_reading()
    # (a file for debugging is read as its lines run)
    def _is_full(self):
        if self.is_fileinput:
            return len(self.pending_commands) >= MAX_LINES
        return len(self.held_lines) >= MAX_LINES_HELD
    # As many lines of those that were read as may wait for their turn
    def _take_lines(self):
        count = min(len(self.held_lines),
                    max(0, self.max_lines - len(self.pending_commands)))
        lines, self.held_lines[:count] = self.held_lines[:count], []
        self.lines_read += count
        self.pending_commands.extend(lines)
    # Run the lines that wait now (with the mutex of g-code), each as a
    # command that was sent, wherever this is called from
    def _run_lines(self):
        if not self.pending_commands:
            return
        self.dispatching, self.pending_commands = self.pending_commands, []
        self.is_dispatching = True
        depth, self.gcode.script_depth = self.gcode.script_depth, 0
        changer = self.printer.lookup_object('indx_toolchanger', None)
        skipped = []
        try:
            for i, line in enumerate(self.dispatching):
                self.dispatch_pos = i
                self.lines_run += 1
                if self._is_line_stopped(line):
                    self.gcode.skip_line(line)
                    skipped.append(line.strip())
                    if not len(skipped) % 100:
                        # (a whole file: klippy has more to do meanwhile)
                        self.reactor.pause(self.reactor.monotonic())
                    continue
                if isinstance(line, InvalidLine):
                    self.gcode.refuse_line(
                        line, "The line '%s' is not UTF-8, so it was not run"
                        % (line.strip(),))
                    continue
                if self.lines_run == self.late_line and changer.is_line_late(
                        line):
                    self.gcode.refuse_line(
                        line, "The print was paused before the end of the line"
                        " '%s' had come, so it can't go on" % (line.strip(),))
                    continue
                if self._is_move(line):
                    self.moves_run += 1
                self.gcode._process_commands([line])
        finally:
            self.gcode.script_depth = depth
            self.is_dispatching = False
            self.dispatching = []
            if changer is not None:
                changer.note_lines_over()
        if skipped:
            logging.info("Not run, as the print is being stopped (%d lines):"
                         " %s", len(skipped), "; ".join(skipped[:20]))
    # The commands that were read after the line that runs now, also the start
    # of one
    def get_waiting_lines(self):
        lines = (self.dispatching[self.dispatch_pos + 1:]
                 + self.pending_commands + self.held_lines
                 + [self.partial_input.decode(errors='backslashreplace')])
        # (a line number and its checksum alone are none)
        return [line for line in lines
                if self.gcode.get_command_name(line).partition('*')[0]]
    # (the rest of what a host sent of a print that is being stopped)
    def _is_line_stopped(self, line):
        if (self.lines_cancelled
            and self.gcode.get_command_name(line) in self.stop_ends):
            self.lines_cancelled = 0
        changer = self.printer.lookup_object('indx_toolchanger', None)
        return changer is not None and changer.is_line_stopped(
            line, self.lines_run <= self.lines_cancelled)
    # A line of this input ended with an error, and its answer is still to
    # come: whether the print of the host goes on.  (Not if that line itself
    # has stopped what was sent behind it)
    def _handle_command_error(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if (changer is None or not self.is_dispatching
            or self.gcode.script_depth
            or self.lines_run <= self.lines_cancelled):
            return
        changer.note_failed_line(self.dispatching[self.dispatch_pos],
                                 self.lines_run == self.late_line)
    # Whether an error is one to a host as well, which ends its print for it
    # (indx_toolchanger.py)
    def _is_error_for_host(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None or self.printer.is_shutdown():
            return True
        return changer.is_error_for_host(self.dispatching[self.dispatch_pos]
                                         if self.is_dispatching else None)
    def _respond_raw(self, msg):
        if msg.startswith("!!") and not self._is_error_for_host():
            msg = "//" + msg[2:]
        if self.pipe_is_active:
            try:
                os.write(self.fd, (msg+"\n").encode(errors='backslashreplace'))
            except os.error:
                logging.exception("Write g-code response")
                self.pipe_is_active = False
    def stats(self, eventtime):
        return False, "gcodein=%d" % (self.bytes_read,)

def add_early_printer_objects(printer):
    printer.add_object('gcode', GCodeDispatch(printer))
    printer.add_object('gcode_io', GCodeIO(printer))
