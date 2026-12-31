# Setting up a Core One with INDX without an editor: what the printer has
# of the parts that not every printer has, and switching them on
#
# Copyright (C) 2026  hyiger
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The printer.cfg of coreone/config has the parts that not every printer
# has as lines that are switched off:
#
#   #[include ../../klipper/coreone/config/filtration.cfg]
#
# INDX_SETUP_DETECT looks for them: the tool offset sensor among the
# devices that the extension board has found on its bus, the fan of the
# advanced filtration by running the third fan output of the board for a
# moment and reading its speed.  INDX_SETUP_PART takes the "#" of such a
# line away (or puts it there), as an owner would in an editor, and keeps
# the file that was there.  The change is there after a RESTART.
#
# The tool offset sensor needs the firmware file that Prusa's firmware
# has put on it ([stock_extension] has why).  INDX_SETUP_SENSOR_FIRMWARE
# takes it out of a .bbf of Prusa's that was uploaded to the printer - of
# the one whose firmware the head or the extension board runs, which they
# show by a fingerprint when klippy starts them.
import hashlib, importlib.util, logging, os, re, shutil, tempfile, time

PARTS = {'tool_offset_sensor': "tool_offset_sensor.cfg",
         'filtration': "filtration.cfg",
         'gpio_board': "gpio_board.cfg"}
# The object that is there when a part is on
PART_OBJECTS = {'tool_offset_sensor': "stock_tool_offset_sensor",
                'filtration': "fan_generic filtration_fan",
                'gpio_board': "tca6408a hackerboard"}
INCLUDE = r"^(#?)[ \t]*(\[include[ \t]+\S*coreone/config/%s\])[ \t]*$"
SENSOR_FILE = "fw-tool_offset_sensor.bin"
# The files of a .bbf that the head and the extension board run
HEAD_FILE, BOARD_FILE = "fw-indx_head.bin", "fw-xbuddy-extension.bin"
FILTER_FAN_PIN = 'fan3'
BBF_SIZE_MAX = 64 << 20

# coreone/bbf-puppies.py, which is a program of its own for the installer
def load_bbf_reader():
    path = os.path.join(os.path.dirname(__file__), "..", "..", "coreone",
                        "bbf-puppies.py")
    spec = importlib.util.spec_from_file_location("bbf_puppies", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

# The lines of a printer.cfg for the parts: {part: 'on' | 'off'}, without
# the parts that it has no line for
def read_parts(text):
    found = {}
    for part, filename in PARTS.items():
        matches = re.findall(INCLUDE % (re.escape(filename),), text,
                             re.MULTILINE)
        if matches:
            found[part] = 'off' if all([m[0] for m in matches]) else 'on'
    return found

# The text with the line of a part switched on or off (None: no such
# line).  The saved calibrations at the end of the file are not looked at.
def switch_part(text, part, enable):
    pattern = re.compile(INCLUDE % (re.escape(PARTS[part]),), re.MULTILINE)
    if pattern.search(text) is None:
        return None
    return pattern.sub(lambda m: ("" if enable else "#") + m.group(2), text)

class IndxSetup:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name()
        self.gcode = self.printer.lookup_object('gcode')
        self.config_file = self.printer.get_start_args().get('config_file')
        self.sensor_firmware = os.path.expanduser(config.get(
            'tool_offset_sensor_firmware',
            "~/printer_data/indx/" + SENSOR_FILE))
        # Where an uploaded .bbf of Prusa's is looked for
        self.bbf_directories = [
            os.path.expanduser(d.strip()) for d in config.get(
                'prusa_firmware_directories',
                "~/printer_data/config, ~/printer_data/gcodes").split(',')
            if d.strip()]
        self.fan_time = config.getfloat('filter_fan_time', 4., minval=1.,
                                        maxval=20.)
        self.fan_min_rpm = config.getint('filter_fan_min_rpm', 500,
                                         minval=1)
        self.running = False
        self.detected = False
        self.sensor = self.filter_fan = "unknown"
        self.filter_fan_rpm = 0
        self.restart_needed = False
        self.message = ""
        self.bbf_reader = None
        # What the files say, read when a command has run and not for
        # every status (Moonraker asks for that many times a second)
        self.parts = {part: "no line" for part in PARTS}
        self.files_changed = False
        self.sensor_firmware_state = "missing"
        self.prusa_files = []
        self.printer.register_event_handler("klippy:ready", self._refresh)
        self.gcode.register_command(
            'INDX_SETUP_DETECT', self.cmd_INDX_SETUP_DETECT,
            desc=self.cmd_INDX_SETUP_DETECT_help)
        self.gcode.register_command(
            'INDX_SETUP_PART', self.cmd_INDX_SETUP_PART,
            desc=self.cmd_INDX_SETUP_PART_help)
        self.gcode.register_command(
            'INDX_SETUP_SENSOR_FIRMWARE', self.cmd_INDX_SETUP_SENSOR_FIRMWARE,
            desc=self.cmd_INDX_SETUP_SENSOR_FIRMWARE_help)
    def _pause(self, delay):
        self.reactor.pause(self.reactor.monotonic() + delay)
    # A print that runs or is paused: of a file, or one that a host
    # streams line by line, which the tool changer knows of (print_stats
    # says "standby" for that).  (The line of this command itself, which
    # may come from the terminal of such a host, is no print; a run of
    # moves is, also since the last check of the stream, #299.)
    def _print_or_pause(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            return changer.print_or_pause()
        print_stats = self.printer.lookup_object('print_stats', None)
        return (print_stats is not None and print_stats.get_status(
            self.reactor.monotonic())['state'] in ("printing", "paused"))
    def _check_idle(self, gcmd):
        if self.running:
            raise gcmd.error("The setup is already checking the printer")
        if self._print_or_pause():
            changer = self.printer.lookup_object('indx_toolchanger', None)
            hint = changer.pause_hint(False) if changer is not None else ""
            raise gcmd.error("Not available while a print is running or"
                             " paused%s" % (hint,))
    def _say(self, gcmd, text):
        self.message = text
        logging.info("%s: %s", self.name, text)
        gcmd.respond_info(text)
    ##################################################################
    # What the printer has
    ##################################################################
    def _find_sensor(self, extension):
        nodes = extension.read_nodes()
        if nodes is None:
            return "unknown"
        for node_id, name, state in nodes:
            if name == "tool_offset_sensor":
                return state
        return "absent"
    # The fan of the filter is on the third fan output of the board.
    # Nothing else is: a printer without it has nothing on that plug.
    def _find_filter_fan(self, extension):
        if self.printer.lookup_object(PART_OBJECTS['filtration'],
                                      None) is not None:
            return "on", 0
        from . import stock_extension
        index = stock_extension.OUTPUT_PINS[FILTER_FAN_PIN]
        mcu = extension.bus.mcu
        if mcu.is_fileoutput():
            return "unknown", 0
        # (an output of the board is a number of its register, not a part
        # of one: what a pin of the board makes of "full")
        full = stock_extension.ExtensionPin(extension, index, False)._pwm(1.)
        def output(pwm):
            extension.set_output(index, mcu.estimated_print_time(
                self.reactor.monotonic()), pwm)
        # (what a fan3_speed of [stock_extension] has set comes back)
        before = extension.outputs[index]
        rpm, answered = 0, False
        output(full)
        try:
            endtime = self.reactor.monotonic() + self.fan_time
            while self.reactor.monotonic() < endtime:
                self._pause(0.5)
                # (the board is asked: what its section has kept of an
                # earlier answer is the speed from before the fan was run)
                status = extension.read_status()
                if status is not None:
                    answered = True
                    rpm = max(rpm, status['fan_rpm'][index])
        finally:
            output(before)
        if not answered:
            return "unknown", 0
        return ("found" if rpm >= self.fan_min_rpm else "not found"), rpm
    cmd_INDX_SETUP_DETECT_help = (
        "Look for the parts that not every printer has")
    def cmd_INDX_SETUP_DETECT(self, gcmd):
        self._check_idle(gcmd)
        extension = self.printer.lookup_object('stock_extension', None)
        self.running = True
        try:
            if extension is None:
                self.sensor = self.filter_fan = "unknown"
            else:
                self.sensor = self._find_sensor(extension)
                self.filter_fan, self.filter_fan_rpm = self._find_filter_fan(
                    extension)
        finally:
            self.running = False
        self.detected = True
        self._refresh()
        status = self.get_status(self.reactor.monotonic())
        self._say(gcmd, "Setup: tool offset sensor %s (in printer.cfg: %s, its"
                  " firmware file: %s), filter fan %s (%d rpm, in printer.cfg:"
                  " %s), GPIO board in printer.cfg: %s"
                  % (self.sensor, status['parts']['tool_offset_sensor'],
                     status['sensor_firmware'], self.filter_fan,
                     self.filter_fan_rpm, status['parts']['filtration'],
                     status['parts']['gpio_board']))
    ##################################################################
    # The lines of printer.cfg
    ##################################################################
    def _read_config(self):
        try:
            with open(self.config_file, "r") as f:
                return f.read()
        except (IOError, OSError, TypeError, ValueError):
            # (ValueError: it is no UTF-8)
            return None
    # Another content for a file: all of it, or none and an error.  (Beside it,
    # under a name that no other file has, until it is whole)
    def _replace_file(self, path, data):
        path = os.path.realpath(path)
        fd, temp = tempfile.mkstemp(".tmp", os.path.basename(path) + ".",
                                    os.path.dirname(path))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            # (one that is made has the mode of those that open() makes)
            mode = 0o644
            if os.path.exists(path):
                mode = os.stat(path).st_mode & 0o7777
            os.chmod(temp, mode)
            os.replace(temp, path)
        except BaseException:
            os.unlink(temp)
            raise
    # (the name of a file may be no text that can be sent)
    def _get_name(self, path):
        return os.fsencode(os.path.basename(path)).decode(
            errors='backslashreplace')
    def _refresh(self):
        text = self._read_config()
        found = read_parts(text) if text is not None else {}
        self.parts = {part: found.get(part, "no line") for part in PARTS}
        # A line that was changed, by this or in an editor, and is not
        # what klippy runs yet
        self.files_changed = any(
            [self.parts[part] != "no line" and (self.parts[part] == "on")
             != (self.printer.lookup_object(name, None) is not None)
             for part, name in PART_OBJECTS.items()])
        self.sensor_firmware_state = (
            "there" if os.path.isfile(self.sensor_firmware) else "missing")
        self.prusa_files = [self._get_name(n) for n in self._find_bbf()]
    # Keep the file that is there under a name with the time, as SAVE_CONFIG
    # does it, and never under one that a file has: the changes of one
    # second each have a number then (#306)
    def _backup_config(self):
        base, ext = os.path.splitext(self.config_file)
        base += time.strftime("-%Y%m%d_%H%M%S")
        backup, count = base + ext, 1
        while 1:
            try:
                open(backup, "x").close()
                break
            except FileExistsError:
                count += 1
                backup = "%s_%d%s" % (base, count, ext)
        try:
            shutil.copy2(self.config_file, backup)
        except OSError:
            # (half of it is no backup)
            os.unlink(backup)
            raise
        return backup
    cmd_INDX_SETUP_PART_help = (
        "Turn a part that not every printer has on or off in printer.cfg")
    def cmd_INDX_SETUP_PART(self, gcmd):
        self._check_idle(gcmd)
        part = gcmd.get('PART').lower()
        if part not in PARTS:
            raise gcmd.error("PART must be one of %s"
                             % (", ".join(sorted(PARTS)),))
        enable = gcmd.get_int('ENABLE', 1, minval=0, maxval=1)
        text = self._read_config()
        if text is None:
            raise gcmd.error("printer.cfg can't be read")
        wanted = 'on' if enable else 'off'
        if read_parts(text).get(part) == wanted:
            self._refresh()
            self._say(gcmd, "Setup: %s is already %s in printer.cfg"
                      % (part, wanted))
            return
        changed = switch_part(text, part, enable)
        if changed is None:
            raise gcmd.error(
                "printer.cfg has no line '[include ...coreone/config/%s]' for"
                " this part, so it isn't the one from coreone/config"
                % (PARTS[part],))
        if (enable and part == 'tool_offset_sensor'
            and not os.path.isfile(self.sensor_firmware)):
            raise gcmd.error(
                "The tool offset sensor needs its firmware file first. Run"
                " INDX_SETUP_SENSOR_FIRMWARE to extract it from the .bbf file"
                " of Prusa's firmware")
        configfile = self.printer.lookup_object('configfile')
        if configfile.get_status(self.reactor.monotonic()).get(
                'save_config_pending'):
            raise gcmd.error("A calibration hasn't been saved yet. Run"
                             " SAVE_CONFIG first (it restarts Klipper)")
        try:
            backup = self._backup_config()
            self._replace_file(self.config_file, changed.encode())
        except (IOError, OSError) as e:
            raise gcmd.error("printer.cfg can't be written: %s"
                             % (str(e),))
        self.restart_needed = True
        self._refresh()
        self._say(gcmd, "Setup: %s is now %s in printer.cfg (the previous file"
                  " was kept as %s). Run RESTART to use the new one"
                  % (part, wanted, os.path.basename(backup)))
    ##################################################################
    # The firmware file of the tool offset sensor
    ##################################################################
    # [(salt, fingerprint, name of the file in a .bbf)] of what klippy
    # has started since it runs
    def _fingerprints(self):
        res = []
        for name, filename in (('indx_head', HEAD_FILE),
                               ('stock_extension', BOARD_FILE)):
            obj = self.printer.lookup_object(name, None)
            known = getattr(obj, 'firmware_fingerprint', None)
            if known is not None:
                res.append((known[0], known[1], filename))
        return res
    def _find_bbf(self):
        names = []
        for directory in self.bbf_directories:
            try:
                entries = sorted(os.listdir(directory))
            except OSError:
                continue
            names += [os.path.join(directory, entry) for entry in entries
                      if entry.lower().endswith(".bbf")]
        return names
    cmd_INDX_SETUP_SENSOR_FIRMWARE_help = (
        "Extract the firmware file of the tool offset sensor from a .bbf file"
        " of Prusa's firmware")
    def cmd_INDX_SETUP_SENSOR_FIRMWARE(self, gcmd):
        self._check_idle(gcmd)
        unchecked = gcmd.get_int('UNCHECKED', 0, minval=0, maxval=1)
        filename = gcmd.get('FILE', None)
        if filename is not None:
            names = [os.path.expanduser(filename)]
        else:
            names = self._find_bbf()
        self._refresh()
        if not names:
            self._say(gcmd, "Setup: there's no .bbf file of Prusa's firmware"
                      " here. Upload the one that the printer last ran to the"
                      " configuration files")
            return
        if self.bbf_reader is None:
            self.bbf_reader = load_bbf_reader()
        fingerprints = self._fingerprints()
        chosen = None
        problems = []
        for name in names:
            short = self._get_name(name)
            try:
                if os.path.getsize(name) > BBF_SIZE_MAX:
                    raise ValueError("too large for a firmware file")
                puppies = self.bbf_reader.read_puppies(name)
            except Exception as e:
                problems.append("%s can't be read (%s)" % (short, str(e)))
                continue
            if SENSOR_FILE not in puppies:
                problems.append("%s has no firmware for the sensor (it isn't"
                                " for a Core One with INDX)"
                                % (short,))
                continue
            matches = [self.bbf_reader.fingerprint(salt, puppies[f]) == want
                       for salt, want, f in fingerprints if f in puppies]
            if matches and all(matches):
                chosen = (short, puppies[SENSOR_FILE], "it's the firmware that"
                          " the printer last ran")
                break
            if matches:
                problems.append("%s is a different version from the one the"
                                " printer last ran" % (short,))
            elif unchecked and chosen is None:
                chosen = (short, puppies[SENSOR_FILE], "NOT checked against"
                          " the firmware that the printer last ran")
            else:
                problems.append("%s can't be checked because Klipper hasn't"
                                " started the head or the board since Klipper"
                                " itself started. Turn the printer off and on"
                                " again"
                                % (short,))
        if chosen is None:
            self._say(gcmd, "Setup: no firmware file for the tool offset"
                      " sensor: " + "; ".join(problems))
            return
        short, firmware, how = chosen
        try:
            os.makedirs(os.path.dirname(self.sensor_firmware), exist_ok=True)
            self._replace_file(self.sensor_firmware, firmware)
        except (IOError, OSError) as e:
            raise gcmd.error("The firmware file can't be written: %s"
                             % (str(e),))
        self._refresh()
        self._say(gcmd, "Setup: the firmware file of the tool offset sensor"
                  " was extracted from %s (%s): %d bytes, sha256 %s"
                  % (short, how, len(firmware),
                     hashlib.sha256(firmware).hexdigest()))
    def get_status(self, eventtime):
        return {
            'running': self.running,
            'detected': self.detected,
            'sensor': self.sensor,
            'sensor_firmware': self.sensor_firmware_state,
            'filter_fan': self.filter_fan,
            'filter_fan_rpm': self.filter_fan_rpm,
            'parts': dict(self.parts),
            'restart_needed': self.restart_needed or self.files_changed,
            'prusa_files': list(self.prusa_files),
            'message': self.message,
        }

def load_config(config):
    return IndxSetup(config)
