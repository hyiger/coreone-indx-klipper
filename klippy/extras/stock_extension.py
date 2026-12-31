# Prusa's extension board (xBuddy extension) on its stock firmware
#
# The INDX head gets its power from a port of the extension board, and
# that port is off until the firmware of the board is told to turn it
# on.  This module does what the stock printer firmware does at its
# start: it gets the board from its bootloader into its firmware and
# writes the registers that set its outputs.  Nothing is flashed.
#
# The outputs are set while klippy connects.  After that the bus is
# the micro-controller's, which polls the head: what the board is asked
# then (its status, with the filament sensors of the tools - see
# [indx_filament_sensors]) and what it is told (its fans and leds, when
# another config section changes them) goes through [indx_head].
#
# The fans and the leds of the board are pwm pins for other sections:
#   [fan_generic chamber_fan]
#   pin: stock_extension:fan1
#   [led chamber_light]
#   white_pin: stock_extension:white_led
#
# The thermistor of the chamber hangs on the board:
#   [temperature_sensor chamber]
#   sensor_type: stock_extension
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import hashlib, logging, os, struct
from . import puppybus

ADDR_BOOTLOADER = puppybus.ADDR_XBE_BOOTLOADER
ADDR_APPLICATION = 0x21
HARDWARE_TYPE = 44
START_RETRIES = 40

MODBUS_READ_INPUT = 0x04
MODBUS_WRITE_MULTIPLE = 0x10
# The "Status" register file of the board (read only)
STATUS_ADDRESS = 0x8000
STATUS_REGS = 15
FAN_COUNT = 3
# The sensors of the tools ("side" sensors): two bits of a register each
FILAMENT_SENSOR_COUNT = 8
FILAMENT_SENSOR_STATES = {0: "uninitialized", 1: "no_filament",
                          2: "has_filament", 3: "disconnected"}
# What the board knows of the devices on its CAN FD bus (Cyphal nodes):
# a register for each node id, name << 8 | state.  The board is the
# master of that bus, and asks the printer for the digest of a
# device's firmware (and for the firmware, if that is not what the
# device has) before it does anything with it.
NODE_TABLE_ADDRESS = 0x8200
NODE_COUNT = 16
NODE_NAMES = {1: "ac_controller", 2: "nfc", 3: "tool_offset_sensor"}
NODE_STATES = {0: "unknown", 1: "verify", 2: "flash", 3: "ready"}
FILE_NAMES = {1: "the firmware of the ac controller",
              2: "the firmware of the nfc reader",
              3: "the firmware of the tool offset sensor"}
# The answer to a request for a digest: the request echoed, a status
# (0: here it is) and the 32 bytes of the SHA-256 over the salt and
# the file, two to a register, the low byte first
DIGEST_ADDRESS = 0x9200
DIGEST_REGS = 20
# How long a frame the micro-controller sends for klippy, crc and all:
# its PUPPYBUS_TXRX_MAX, and this before it had that
TXRX_MAX_BEFORE = 48
FILE_TOOL_OFFSET_SENSOR = 3
# The tool offset sensor is served by the board at an address of its own
ADDR_TOOL_OFFSET_SENSOR = 0xdf
TOS_STATUS_ADDRESS = 0x8000
TOS_CONFIG_ADDRESS = 0x9000
# The samples that the sensor streams wait in a queue of the board (512
# bytes; the board halts if it overflows).  A read of this register
# file takes them out: what is left in the queue, how many bytes
# follow, and those bytes - two to a register, the low one first.  They
# are messages: a length, the port (two bytes, the low one first) and
# that many bytes of what the sensor sent.
BRIDGE_ADDRESS = 0x8100
BRIDGE_REGS = 122
# How long the board has for an answer when the micro-controller asks
# it between two requests to the head: until it starts, and the bytes
AUX_TURNAROUND_TIME = 0.010
TOS_STATUS_REGS = 2
# The "Config" register file - it can only be written as a whole
CONFIG_ADDRESS = 0x9000
CONFIG_REGS = 13
# The outputs of the board that are a value from 0 to 255, by their
# place in that file - and by the name that another config section
# asks for one with (as a pwm pin)
OUTPUT_PINS = {'fan1': 0, 'fan2': 1, 'fan3': 2, 'white_led': 3,
               'led_red': 4, 'led_green': 5, 'led_blue': 6, 'led_white': 7}
OUTPUT_COUNT = 8
# The option of the section that sets an output which no other section
# uses
OUTPUT_OPTIONS = ['fan1_speed', 'fan2_speed', 'fan3_speed', 'white_led',
                  'rgbw_led', 'rgbw_led', 'rgbw_led', 'rgbw_led']
# The longest request that the micro-controller passes on to the board
# while it polls the head, crc and all (its INDX_REQ_MAX - a longer one
# is an error of the host to it, and it stops)
AUX_REQUEST_MAX = 35
# How long a change of an output waits for the next try when the board
# could not be told
OUTPUT_RETRY_TIME = 1.
OUTPUT_HOLD_TIME = 0.100

# The thermistor of the board as a temperature sensor: asks the board
# every report_time, unless somebody else did in that time.  A reading is
# passed on once, with the time at which the board was asked for it: one
# that is not to be had is not made up from the one before.
#
# A register of 0 is no reading.  The board's firmware has nothing below
# zero, and a thermistor that is unplugged or broken reads far below it
# (Prusa's printer firmware takes a 0 for a sensor fault as well).  It is
# passed on as the zero that a sensor without a reading has in klippy,
# and is no time at which there was a temperature.
class ExtensionTemperature:
    def __init__(self, config, extension):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.extension = extension
        self.report_time = config.getfloat('report_time', 5., minval=1.,
                                           maxval=60.)
        self.temp = self.min_temp = self.max_temp = 0.
        self.read_time = self.start_time = None
        self._callback = None
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        self.sample_timer = self.reactor.register_timer(self._sample)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
    def _handle_ready(self):
        self.reactor.update_timer(self.sample_timer, self.reactor.NOW)
    def setup_minmax(self, min_temp, max_temp):
        self.min_temp = min_temp
        self.max_temp = max_temp
    def setup_callback(self, cb):
        self._callback = cb
    def get_report_time_delta(self):
        return self.report_time
    # Since when there is no newer temperature, for what has to know
    # whether there still is one (chamber_protection.py): when the board
    # told the one that was passed on last, or before the first one when
    # the board was first asked (None: it is not asked).  Not when the
    # board was last read: others do that as well, and that temperature
    # is passed on later.
    def get_read_time(self):
        if self.read_time is None:
            return self.start_time
        return self.read_time
    def _sample(self, eventtime):
        status = self.extension.poll_status(self.report_time)
        now = self.reactor.monotonic()
        if self.start_time is None:
            self.start_time = now
        read_time = self.extension.status_time
        if status is None or read_time == self.read_time:
            # (not read yet, or no answer since)
            return now + self.report_time
        self.temp = status['temperature']
        if self.temp:
            self.read_time = read_time
        if self.temp < self.min_temp or self.temp > self.max_temp:
            self.printer.invoke_shutdown(
                "Extension board temperature %0.1f outside of %0.1f to %0.1f"
                % (self.temp, self.min_temp, self.max_temp))
        mcu = self.extension.bus.mcu
        self._callback(mcu.estimated_print_time(read_time), self.temp)
        return now + self.report_time

# An output of the board as a pwm pin of another config section (a fan,
# a led).  What is set here reaches the board when its time has come,
# and not to the millisecond: see StockExtension.set_output().
class ExtensionPin:
    def __init__(self, extension, index, invert):
        self.extension = extension
        self.index = index
        self.invert = invert
    def get_mcu(self):
        return self.extension.bus.mcu
    # The board keeps its outputs as they are when klippy or the
    # micro-controller is gone: nothing that has to be turned off then (a
    # heater asks for that with this) may hang on one
    def setup_max_duration(self, max_duration):
        if max_duration:
            raise self.extension.printer.config_error(
                "%s: the output '%s' is not suitable for a heater (the"
                " extension board leaves it on when the host goes away)"
                % (self.extension.name,
                   [name for name, index in OUTPUT_PINS.items()
                    if index == self.index][0]))
    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        pass
    def _pwm(self, value):
        value = max(0., min(1., value))
        if self.invert:
            value = 1. - value
        return int(value * 255. + .5)
    def setup_start_value(self, start_value, shutdown_value):
        self.extension.set_start_value(self.index, self._pwm(start_value))
    def set_pwm(self, print_time, value):
        self.extension.set_output(self.index, print_time, self._pwm(value))

# The registers of the status file
def decode_status(regs):
    return {
        'fan_rpm': list(regs[:FAN_COUNT]),
        'temperature': regs[3] * .1,
        'filament_sensor': regs[4],
        'filament_sensors': [(regs[5] >> (2 * i)) & 3
                             for i in range(FILAMENT_SENSOR_COUNT)],
        # What the board asks the printer for: a piece of a file (file,
        # offset) and the digest of one (file, salt); file 0 is nothing
        'chunk_request': [regs[6], regs[7] | (regs[8] << 16)],
        'digest_request': [regs[9], regs[10] | (regs[11] << 16)],
        'fan_power_fault': bool(regs[13]),
        'node_table_sequence': regs[14],
    }

class StockExtension:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.bus = printer.load_object(config, config.get('puppybus',
                                                          'puppybus'))
        if self.bus.port_control:
            raise config.error(
                "[%s] needs 'port_control: False' in [puppybus]: the"
                " extension board is powered through the extension port"
                % (self.name,))
        self.address = config.getint('address', ADDR_APPLICATION,
                                     minval=1, maxval=247)
        self.bootloader_address = config.getint(
            'bootloader_address', ADDR_BOOTLOADER, minval=1, maxval=247)
        # Outputs that are set once, at startup
        self.head_power = config.getboolean('head_power', True)
        self.port_nreset = config.getboolean('port_nreset', False)
        self.usb_power = config.getboolean('usb_power', False)
        # The fans and the leds (0 to 255 each, see OUTPUT_PINS): what
        # the config says of them, until a section that uses one as a
        # pin says otherwise
        fan_pwm = [
            int(config.getfloat('fan%d_speed' % (i + 1,), 0.,
                                minval=0., maxval=1.) * 255. + .5)
            for i in range(FAN_COUNT)]
        white_led = int(config.getfloat('white_led', 0., minval=0.,
                                        maxval=1.) * 255. + .5)
        rgbw = config.getfloatlist('rgbw_led', (0., 0., 0., 0.), count=4)
        if min(rgbw) < 0. or max(rgbw) > 1.:
            raise config.error("rgbw_led values of [%s] must be between 0"
                               " and 1" % (self.name,))
        self.outputs = fan_pwm + [white_led] + [int(v * 255. + .5)
                                                for v in rgbw]
        self.option_given = [config.get(option, None) is not None
                             for option in OUTPUT_OPTIONS]
        # What the board took last (None: not told yet), and why it
        # could not be told what it is to have.  After a write without
        # an answer nobody knows what the board has: it may have taken
        # the write and its answer was lost.
        self.written_outputs = None
        self.outputs_unknown = False
        self.output_error = None
        self.output_timer = self.reactor.register_timer(self._write_outputs)
        self.is_shutdown = False
        # One request at a time, where klippy itself has the bus (the
        # micro-controller answers a request by its kind, not by a
        # number)
        self.bus_mutex = self.reactor.mutex()
        ppins = printer.lookup_object('pins')
        ppins.register_chip('stock_extension', self)
        self.power_on_delay = config.getfloat('power_on_delay', 0.5,
                                              minval=0., maxval=5.)
        # The firmware that the tool offset sensor has, for the board to
        # be shown its digest (see _answer_digest).  It has to be the
        # very file: the board has a sensor with another firmware
        # flashed, which is not done here.
        self.sensor_firmware = None
        self.sensor_digest = "not asked for"
        filename = config.get('tool_offset_sensor_firmware', None)
        if filename is not None:
            try:
                with open(os.path.expanduser(filename), "rb") as f:
                    self.sensor_firmware = f.read()
            except (IOError, OSError) as e:
                raise config.error("[%s]: unable to read %s: %s"
                                   % (self.name, filename, str(e)))
            logging.info("%s: firmware of the tool offset sensor: %d bytes,"
                         " sha256 %s", self.name, len(self.sensor_firmware),
                         hashlib.sha256(self.sensor_firmware).hexdigest())
        self.digest_wait = config.getfloat('digest_wait', 5., minval=0.,
                                           maxval=30.)
        self.state = "startup"
        self.status_error = self.read_time = None
        self.boot_info = {}
        # (salt, fingerprint) of the firmware that was started from here
        self.firmware_fingerprint = None
        # What the board reported last (all keys from the start: a
        # subscription only sees the keys of the first status)
        self.status = decode_status([0] * STATUS_REGS)
        self.have_status = False
        self.status_time = None
        self.status_from_start = True
        # The devices on the bus of the board (read when asked for)
        self.nodes = []
        # A homing or probing move is in progress: the board is not asked
        # then (a request to it takes the place of one to the head).  Only
        # one runs at a time, so this is not a count: a move that fails at
        # its start has no end, and would hold the board for good.
        self.hold = False
        printer.register_event_handler("klippy:connect",
                                       self._handle_connect)
        printer.register_event_handler("homing:homing_move_begin",
                                       self._handle_homing_move_begin)
        printer.register_event_handler("homing:homing_move_end",
                                       self._handle_homing_move_end)
        printer.register_event_handler("gcode:command_error",
                                       self._handle_command_error)
        printer.register_event_handler("klippy:shutdown",
                                       self._handle_shutdown)
        pheaters = printer.load_object(config, 'heaters')
        pheaters.add_sensor_factory('stock_extension', self._create_sensor)
        gcode = printer.lookup_object('gcode')
        gcode.register_command("STOCK_EXTENSION_STATUS",
                               self.cmd_STOCK_EXTENSION_STATUS,
                               desc=self.cmd_STOCK_EXTENSION_STATUS_help)
    def _pause(self, delay):
        self.reactor.pause(self.reactor.monotonic() + delay)
    def _config_registers(self, outputs=None):
        if outputs is None:
            outputs = self.outputs
        return (list(outputs)
                + [int(self.usb_power), int(self.head_power),
                   int(self.port_nreset),
                   0,       # frequency of the white led (0: the default)
                   1])      # activity
    # The fans and the leds of the board as pins of other config sections
    def setup_pin(self, pin_type, pin_params):
        pin = pin_params['pin']
        if pin_type != 'pwm' or pin not in OUTPUT_PINS:
            raise self.printer.lookup_object('pins').error(
                "The extension board only has the pwm pins %s"
                % (", ".join(["'%s'" % (name,) for name in OUTPUT_PINS]),))
        index = OUTPUT_PINS[pin]
        if self.option_given[index]:
            raise self.printer.config_error(
                "Another section uses the extension board's pin '%s', and '%s'"
                " in [%s] sets the same output. Remove one of the two"
                % (pin, OUTPUT_OPTIONS[index], self.name))
        return ExtensionPin(self, index, pin_params['invert'])
    # What an output is to be from the start (called while the config
    # is read)
    def set_start_value(self, index, pwm):
        self.outputs[index] = pwm
    # A fan or a led of the board changes.  The board acts on what it
    # is told at once, so the change is held back until its time, and
    # then waits for the bus: it is one request among those to the
    # head, and none is made during a probing move.
    def set_output(self, index, print_time, pwm):
        curtime = self.reactor.monotonic()
        delay = print_time - self.bus.mcu.estimated_print_time(curtime)
        def apply(eventtime):
            if self.outputs[index] == pwm:
                return
            self.outputs[index] = pwm
            self.reactor.update_timer(self.output_timer, self.reactor.NOW)
        # (this may be another thread than the reactor's: a fan that
        # follows a temperature sensor of the micro-controller is set
        # from the thread that reads the serial port)
        self.reactor.register_async_callback(apply, curtime + max(0., delay))
    def _outputs_pending(self):
        return self.outputs_unknown or self.outputs != self.written_outputs
    # Tell the board its outputs (whoever has the bus).  Returns None,
    # or why that did not work.
    def _send_outputs(self, outputs):
        request = self._write_request(self.address, CONFIG_ADDRESS,
                                      self._config_registers(outputs))
        head = self.get_head()
        if head is None:
            # The bus is klippy's
            with self.bus_mutex:
                resp = self.bus.txrx(request)
            if (len(resp) == 8 and resp[:6] == request[:6]
                and puppybus.crc16_ibm(resp[:6]) == resp[6] | (resp[7] << 8)):
                return None
            return "no answer from the extension board"
        if not head.has_aux_requests():
            return ("the microcontroller's firmware is too old to send"
                    " anything to the board while it polls the head")
        if len(request) + 2 > AUX_REQUEST_MAX:
            return "the request is too long for the microcontroller"
        result, resp = head.aux_request(request, self._aux_time(8))
        if not result and resp == request[:6]:
            return None
        if result:
            return head.describe_aux_result(result)
        return "no answer from the extension board"
    def _write_outputs(self, eventtime):
        if (self.state != "ready" or self.is_shutdown
            or self.bus.mcu.is_fileoutput() or not self._outputs_pending()):
            return self.reactor.NEVER
        if self.hold:
            return eventtime + OUTPUT_HOLD_TIME
        outputs = list(self.outputs)
        try:
            error = self._send_outputs(outputs)
        except self.printer.command_error as e:
            error = str(e)
        if self.is_shutdown:
            return self.reactor.NEVER
        if error is not None:
            self.outputs_unknown = True
            if error != self.output_error:
                logging.warning("%s: the fans and leds of the board could"
                                " not be set: %s", self.name, error)
            self.output_error = error
            return self.reactor.monotonic() + OUTPUT_RETRY_TIME
        if self.output_error is not None:
            logging.info("%s: the fans and leds of the board are set again",
                         self.name)
        self.output_error = None
        self.written_outputs = outputs
        self.outputs_unknown = False
        # (another change may have come while this one was on its way)
        return self.reactor.NOW
    def _handle_shutdown(self):
        # The board keeps what it was told last: after a shutdown the
        # micro-controller passes nothing on.  (A reset of the
        # micro-controller takes the power of the board.)
        self.is_shutdown = True
    # Modbus requests to the firmware of the board (blocking)
    def _read_status(self, retries=1):
        request = struct.pack(">BBHH", self.address, MODBUS_READ_INPUT,
                              STATUS_ADDRESS, STATUS_REGS)
        size = 3 + STATUS_REGS * 2 + 2
        for i in range(retries):
            resp = self.bus.txrx(request)
            if (len(resp) == size
                and resp[:3] == request[:2] + bytes([STATUS_REGS * 2])
                and puppybus.crc16_ibm(resp[:-2])
                    == resp[-2] | (resp[-1] << 8)):
                return struct.unpack(">%dH" % (STATUS_REGS,), resp[3:-2])
            if i + 1 < retries:
                self._pause(0.100)
        return None
    def _write_config(self):
        regs = self._config_registers()
        header = struct.pack(">BBHH", self.address, MODBUS_WRITE_MULTIPLE,
                             CONFIG_ADDRESS, CONFIG_REGS)
        request = (header + bytes([CONFIG_REGS * 2])
                   + struct.pack(">%dH" % (CONFIG_REGS,), *regs))
        resp = b''
        for i in range(3):
            resp = self.bus.txrx(request)
            if (len(resp) == 8 and resp[:6] == header
                and puppybus.crc16_ibm(resp[:6]) == resp[6] | (resp[7] << 8)):
                return
            self._pause(0.050)
        raise self.printer.command_error(
            "the board didn't accept its settings (answer: %s)"
            % (resp.hex() or "none",))
    # Bootloader
    def _bl_command(self, cmd, data=b'', read_timeout=None):
        status, body = self.bus.bl_command(self.bootloader_address, cmd,
                                           data, read_timeout)
        if status != 0:
            raise self.printer.command_error(
                "bootloader command 0x%02x failed with status %s"
                % (cmd, puppybus.STATUS_NAMES.get(status, status)))
        return body
    # Get the board from its bootloader into its firmware.  The
    # bootloader only starts a firmware that the printer vouches for (by
    # presenting a salted hash of it).  It does not check a signature,
    # so the hash that the bootloader itself calculates is handed back.
    def _start_application(self):
        for i in range(10):
            try:
                body = self._bl_command(puppybus.BL_GET_PROTOCOL_VERSION)
                break
            except self.printer.command_error as e:
                if i == 9:
                    raise self.printer.command_error(
                        "neither the board's firmware nor its bootloader"
                        " answers (%s)" % (str(e),))
            self._pause(0.050)
        info = {}
        if len(body) >= 2:
            info['protocol'] = "0x%04x" % (struct.unpack(">H", body[:2])[0],)
        body = self._bl_command(puppybus.BL_GET_HARDWARE_INFO)
        if len(body) < 11:
            raise self.printer.command_error("invalid hardware info")
        hw_type, hw_rev, bl_ver, app_size = struct.unpack(">BHII", body[:11])
        info.update({'hardware_type': hw_type, 'hardware_revision': hw_rev,
                     'bootloader_version': bl_ver, 'firmware_size': app_size})
        self.boot_info = info
        logging.info("%s: bootloader %s", self.name, info)
        if hw_type != HARDWARE_TYPE:
            raise self.printer.command_error(
                "device at bootloader address %d is not an extension board"
                " (hardware type %d)" % (self.bootloader_address, hw_type))
        if not app_size:
            raise self.printer.command_error(
                "the board has no firmware (the stock printer firmware has to"
                " install it)")
        salt = os.urandom(4)
        fingerprint = puppybus.read_fingerprint(
            self.printer, self.bus, self.bootloader_address, salt)
        # (which firmware the board has can be told by this: it is the
        # SHA-256 of the salt and the firmware)
        logging.info("%s: fingerprint of the firmware of the board %s for"
                     " salt %s", self.name, fingerprint.hex(), salt.hex())
        self.firmware_fingerprint = (salt, fingerprint)
        body = self._bl_command(puppybus.BL_START_APPLICATION,
                                salt + fingerprint, read_timeout=100000)
        if not body or body[0] != 1:
            raise self.printer.command_error(
                "the bootloader refused to start the firmware")
    # A register file of the board, read while the bus is klippy's
    def _bus_read(self, address, file_address, count):
        request = struct.pack(">BBHH", address, MODBUS_READ_INPUT,
                              file_address, count)
        with self.bus_mutex:
            resp = self.bus.txrx(request)
        if (len(resp) == 3 + count * 2 + 2
            and resp[:3] == request[:2] + bytes([count * 2])
            and puppybus.crc16_ibm(resp[:-2]) == resp[-2] | (resp[-1] << 8)):
            return struct.unpack(">%dH" % (count,), resp[3:-2])
        return None
    # The board is the master of the CAN FD bus that the tool offset
    # sensor hangs on.  Before it does anything with the sensor it asks
    # the printer for the SHA-256 of a salt and the firmware that the
    # sensor is to have, and compares that with what the sensor says of
    # itself: the same, and the sensor is "ready"; another, and the
    # board restarts the sensor to have it flashed.  The request is
    # answered while klippy connects and the bus is its own: the answer
    # is too long for a request that the micro-controller passes on
    # while it polls the head.
    def _sensor_state(self):
        regs = self._bus_read(self.address, NODE_TABLE_ADDRESS,
                              1 + NODE_COUNT)
        if regs is None:
            return None
        for entry in regs[1:]:
            if entry >> 8 == FILE_TOOL_OFFSET_SENSOR:
                return NODE_STATES.get(entry & 0xff, "?")
        return "absent"
    def _answer_digest(self, started):
        endtime = self.reactor.monotonic() + self.digest_wait
        request = None
        while 1:
            state = self._sensor_state()
            regs = self._bus_read(self.address, STATUS_ADDRESS, STATUS_REGS)
            if regs is not None and regs[9] == FILE_TOOL_OFFSET_SENSOR:
                request = regs[9:12]
                break
            if state == "ready":
                self.sensor_digest = "not asked for (the sensor is ready)"
                return
            # (a board that was running has had its time to find the
            # sensor; one that was just started has not)
            if ((not started and state == "absent")
                or self.reactor.monotonic() >= endtime):
                self.sensor_digest = ("not asked for (tool offset sensor: %s)"
                                      % (state,))
                logging.info("%s: the board did not ask for the digest of"
                             " the firmware of the tool offset sensor (%s)",
                             self.name, state)
                return
            self._pause(0.200)
        salt = request[1] | (request[2] << 16)
        digest = hashlib.sha256(struct.pack("<I", salt)
                                + self.sensor_firmware).digest()
        header = struct.pack(">BBHH", self.address, MODBUS_WRITE_MULTIPLE,
                             DIGEST_ADDRESS, DIGEST_REGS)
        frame = (header + bytes([DIGEST_REGS * 2])
                 + struct.pack(">4H", request[0], request[1], request[2], 0)
                 + struct.pack(">16H", *struct.unpack("<16H", digest)))
        # (a micro-controller takes a frame that is too long for it as
        # an error of the host, and stops)
        limit = int(self.bus.mcu.get_constants().get(
            'PUPPYBUS_TXRX_MAX', TXRX_MAX_BEFORE))
        if len(frame) + 2 > limit:
            self.sensor_digest = (
                "not answered: the microcontroller's firmware takes %d bytes"
                " at most, but the answer has %d"
                % (limit, len(frame) + 2))
            logging.info("%s: digest of the firmware of the tool offset"
                         " sensor %s", self.name, self.sensor_digest)
            return
        resp = self.bus.txrx(frame)
        if not (len(resp) == 8 and resp[:6] == header
                and puppybus.crc16_ibm(resp[:6]) == resp[6] | (resp[7] << 8)):
            self.sensor_digest = "not accepted (answer: %s)" % (
                resp.hex() or "none",)
            logging.info("%s: the board did not take the digest of the"
                         " firmware of the tool offset sensor (%s)",
                         self.name, self.sensor_digest)
            return
        # What the board makes of it
        state = "verify"
        endtime = self.reactor.monotonic() + 2.
        while state == "verify" and self.reactor.monotonic() < endtime:
            self._pause(0.200)
            state = self._sensor_state() or "verify"
        self.sensor_digest = "answered (salt 0x%08x): the sensor is %s" % (
            salt, state)
        logging.info("%s: digest of the firmware of the tool offset sensor"
                     " %s", self.name, self.sensor_digest)
        if state == "flash":
            logging.warning(
                "%s: the board wants to flash the tool offset sensor: the"
                " file of tool_offset_sensor_firmware is not the firmware"
                " that the sensor has. Nothing is flashed from here.",
                self.name)
    def _start_board(self):
        # A micro-controller that was not reset may still poll the head
        if self.bus.runtime_user is not None:
            self.printer.lookup_object(self.bus.runtime_user).stop_polling()
        regs = self._read_status(2)
        was_running = regs is not None
        if not was_running:
            self._start_application()
            regs = self._read_status(START_RETRIES)
            if regs is None:
                raise self.printer.command_error(
                    "the board's firmware did not start")
        self.status = decode_status(regs)
        self.have_status = True
        self.status_time = self.reactor.monotonic()
        outputs = list(self.outputs)
        self._write_config()
        self.written_outputs = outputs
        self.outputs_unknown = False
        if self.sensor_firmware is not None:
            self._answer_digest(not was_running)
        logging.info("%s: %s, head power %s, %s", self.name,
                     "firmware was running" if was_running
                     else "firmware started",
                     "on" if self.head_power else "off", self.status)
        if self.head_power and not was_running:
            # Let the head power up before [indx_head] looks for it
            self._pause(self.power_on_delay)
        self.state = "ready"
    def _handle_connect(self):
        if self.bus.mcu.is_fileoutput():
            self.state = "ready"
            return
        try:
            self._start_board()
        except self.printer.command_error as e:
            raise self.printer.config_error(
                "The extension board didn't start: %s\nCheck that it's"
                " connected to the extension port and still has the firmware"
                " and the bootloader from the stock printer firmware."
                % (str(e),))
    # Who polls the head (and passes requests to the board on then)
    def get_head(self):
        if self.bus.runtime_user is None:
            return None
        return self.printer.lookup_object(self.bus.runtime_user, None)
    def _aux_time(self, size):
        return AUX_TURNAROUND_TIME + size * 10. / self.bus.baud
    # Read a register file of the board now, whoever has the bus.
    # Returns None if that is not to be had (and says why in
    # self.status_error).  self.read_time is the print time at which
    # the request had left the wire, where the micro-controller tells
    # (it does for an answer that takes more than one message).
    def _read_file(self, address, file_address, count):
        self.status_error = self.read_time = None
        if self.state != "ready" or self.bus.mcu.is_fileoutput():
            self.status_error = "the board is not started"
            return None
        head = self.get_head()
        request = struct.pack(">BBHH", address, MODBUS_READ_INPUT,
                              file_address, count)
        size = 3 + count * 2 + 2
        regs = None
        if head is None:
            limit = int(self.bus.mcu.get_constants().get(
                'PUPPYBUS_TXRX_MAX', TXRX_MAX_BEFORE))
            if size > limit:
                self.status_error = ("the answer has %d bytes, but the"
                                     " microcontroller takes only %d while the"
                                     " head isn't being polled"
                                     % (size, limit))
                return None
            for i in range(2):
                regs = self._bus_read(address, file_address, count)
                if regs is not None:
                    break
        elif size > head.get_aux_max():
            self.status_error = (
                "the answer has %d bytes, but the microcontroller's firmware"
                " passes on only %d (it's too old)"
                % (size, head.get_aux_max()))
        else:
            result, resp, self.read_time = head.aux_request(
                request, self._aux_time(size), with_time=True)
            if (not result and len(resp) == 3 + count * 2
                and resp[:3] == request[:2] + bytes([count * 2])):
                regs = struct.unpack(">%dH" % (count,), resp[3:])
            elif result:
                self.status_error = head.describe_aux_result(result)
        if regs is None and self.status_error is None:
            self.status_error = "no answer from the extension board"
        return regs
    # The request that writes a register file (without its crc)
    def _write_request(self, address, file_address, values):
        return (struct.pack(">BBHHB", address, MODBUS_WRITE_MULTIPLE,
                            file_address, len(values), len(values) * 2)
                + struct.pack(">%dH" % (len(values),), *values))
    # Write a register file of the board while the head is polled.
    # Returns False if that did not work (see self.status_error).
    def _write_file(self, address, file_address, values):
        self.status_error = None
        head = self.get_head()
        if (self.state != "ready" or head is None
            or self.bus.mcu.is_fileoutput()):
            self.status_error = "the board is not started"
            return False
        request = self._write_request(address, file_address, values)
        result, resp = head.aux_request(request, self._aux_time(8))
        if not result and resp == request[:6]:
            return True
        self.status_error = "no answer from the extension board"
        if result:
            self.status_error = head.describe_aux_result(result)
        return False
    # Ask the board for its status now.  Returns None if that is not to
    # be had.
    def read_status(self):
        regs = self._read_file(self.address, STATUS_ADDRESS, STATUS_REGS)
        if regs is None:
            return None
        self.status = decode_status(regs)
        self.have_status = True
        self.status_time = self.reactor.monotonic()
        self.status_from_start = False
        return self.status
    # The status for something that wants it now and then: what was
    # read last if that is no older than max_age (or if the board is
    # not to be asked right now), else what the board says.  None if
    # the board has not been read at all.
    def poll_status(self, max_age):
        age = None
        if self.status_time is not None:
            age = self.reactor.monotonic() - self.status_time
        if not self.hold and (age is None or age >= max_age):
            self.read_status()
        if not self.have_status:
            return None
        return self.status
    # The devices on the CAN FD bus of the board, as the board has
    # them: [(node id, name, state)], or None
    def read_nodes(self):
        regs = self._read_file(self.address, NODE_TABLE_ADDRESS,
                               1 + NODE_COUNT)
        if regs is None:
            return None
        nodes = []
        for node_id, entry in enumerate(regs[1:]):
            if entry >> 8:
                nodes.append((node_id, NODE_NAMES.get(entry >> 8, "?"),
                              NODE_STATES.get(entry & 0xff, "?")))
        self.nodes = nodes
        return nodes
    # The tool offset sensor, as the board reports it (it only does for
    # a sensor that it has found "ready")
    def read_tool_offset_sensor(self):
        regs = self._read_file(ADDR_TOOL_OFFSET_SENSOR, TOS_STATUS_ADDRESS,
                               TOS_STATUS_REGS)
        if regs is None:
            return None
        return {'channels': [bool(regs[0] & 1), bool(regs[0] & 2)],
                'fault': bool(regs[0] & 4), 'errors': regs[1]}
    # Which of its two coils the sensor measures and streams
    def write_tool_offset_sensor(self, ch0, ch1):
        return self._write_file(ADDR_TOOL_OFFSET_SENSOR, TOS_CONFIG_ADDRESS,
                                [int(bool(ch0)), int(bool(ch1))])
    # The request that turns the stream of the sensor off (for the
    # micro-controller to make by itself: see set_aux_final() in
    # indx_head.py)
    def get_sensor_off_request(self):
        return self._write_request(ADDR_TOOL_OFFSET_SENSOR,
                                   TOS_CONFIG_ADDRESS, [0, 0])
    # Take what the sensor has streamed out of the queue of the board.
    # Returns (messages [(port, payload)], bytes left in the queue,
    # print time of the read), or None.
    def read_bridge(self):
        regs = self._read_file(self.address, BRIDGE_ADDRESS, BRIDGE_REGS)
        if regs is None:
            return None
        data = struct.pack("<%dH" % (BRIDGE_REGS - 2,), *regs[2:])
        data = data[:regs[1]]
        messages = []
        while len(data) >= 3 and len(data) >= 3 + data[0]:
            messages.append((data[1] | (data[2] << 8), data[3:3 + data[0]]))
            data = data[3 + data[0]:]
        if data:
            self.status_error = "a message in the board's queue is cut short"
            return None
        return messages, regs[0], self.read_time
    def _handle_homing_move_begin(self, hmove):
        self.hold = True
        head = self.get_head()
        if head is not None and head.has_aux_requests():
            head.aux_wait_idle()
    def _handle_homing_move_end(self, hmove):
        self.hold = False
    # (homing moves are made by commands: a command that failed has none
    # in progress any more)
    def _handle_command_error(self):
        self.hold = False
    # The outputs as the board took them last (0 to 1 each), or as it
    # is to have them where it was not told yet
    def _output_values(self):
        outputs = self.written_outputs
        if outputs is None:
            outputs = self.outputs
        return [round(pwm / 255., 3) for pwm in outputs]
    def _create_sensor(self, config):
        return ExtensionTemperature(config, self)
    def get_status(self, eventtime):
        values = self._output_values()
        res = {'state': self.state, 'head_power': self.head_power,
               'nodes': [list(node) for node in self.nodes],
               'fan_speed': values[:FAN_COUNT], 'white_led': values[3],
               'rgbw_led': values[4:],
               'outputs_pending': self._outputs_pending()}
        res.update(self.status)
        return res
    cmd_STOCK_EXTENSION_STATUS_help = "Report the state of the extension board"
    def cmd_STOCK_EXTENSION_STATUS(self, gcmd):
        when = "now"
        if self.read_status() is None:
            if self.bus.runtime_user is None and self.state == "ready":
                raise gcmd.error("No answer from the extension board")
            # (the head is polled by a micro-controller with a firmware
            # that can not ask the board in between, or the board did
            # not answer)
            when = "at startup (%s)" % (self.status_error,)
            if not self.status_from_start:
                when = "%.0fs ago (%s)" % (
                    self.reactor.monotonic() - self.status_time,
                    self.status_error)
        status = self.status
        msg = ["Extension board: %s, head power %s"
               % (self.state, "on" if self.head_power else "off")]
        if self.have_status:
            # (a register of 0 is no temperature: ExtensionTemperature)
            temp = "no temperature (is the thermistor plugged in?)"
            if status['temperature']:
                temp = "%.1fC" % (status['temperature'],)
            msg.append(
                "%s: %s, fans %s rpm, filament sensor %d%s"
                % (when, temp,
                   "/".join(["%d" % (rpm,) for rpm in status['fan_rpm']]),
                   status['filament_sensor'],
                   ", fan power fault" if status['fan_power_fault'] else ""))
            msg.append("filament sensors of the tools: %s" % (", ".join(
                ["%d %s" % (i, FILAMENT_SENSOR_STATES[state])
                 for i, state in enumerate(status['filament_sensors'])]),))
        values = ["%.0f%%" % (value * 100.,)
                  for value in self._output_values()]
        pending = ""
        if self.state == "ready" and self._outputs_pending():
            pending = " - a change is not with the board yet"
            if self.output_error is not None:
                pending += " (%s)" % (self.output_error,)
        msg.append("outputs: fans %s, white led %s, rgbw led %s%s"
                   % ("/".join(values[:FAN_COUNT]), values[3],
                      "/".join(values[4:]), pending))
        if when == "now":
            msg.extend(self._describe_bus())
        if self.sensor_firmware is not None:
            msg.append("digest of the firmware of the tool offset sensor: %s"
                       % (self.sensor_digest,))
        if self.boot_info:
            msg.append("bootloader: %s" % (self.boot_info,))
        gcmd.respond_info("\n".join(msg))
    # The CAN FD bus of the board: what is on it, and what the board
    # wants of the printer for it
    def _describe_bus(self):
        msg = []
        status = self.status
        nodes = self.read_nodes()
        if nodes is None:
            return ["devices on the bus of the board: not read (%s)"
                    % (self.status_error,)]
        if not nodes:
            msg.append("devices on the bus of the board: none")
        for node_id, name, state in nodes:
            msg.append("device %d on the bus of the board: %s, %s"
                       % (node_id, name, state))
        file_id, salt = status['digest_request']
        if file_id:
            msg.append("the board asks for the digest of %s (salt 0x%08x)"
                       % (FILE_NAMES.get(file_id, "file %d" % (file_id,)),
                          salt))
        file_id, offset = status['chunk_request']
        if file_id:
            msg.append("the board asks for %s from byte %d on"
                       % (FILE_NAMES.get(file_id, "file %d" % (file_id,)),
                          offset))
        if ("tool_offset_sensor", "ready") in [n[1:] for n in nodes]:
            sensor = self.read_tool_offset_sensor()
            if sensor is None:
                msg.append("tool offset sensor: no status (%s)"
                           % (self.status_error,))
            else:
                channels = [str(i) for i, on in enumerate(sensor['channels'])
                            if on]
                msg.append("tool offset sensor: %s%s, errors 0x%04x" % (
                    "channel %s on" % (" and ".join(channels),)
                    if channels else "no channel on",
                    ", fault" if sensor['fault'] else "", sensor['errors']))
        return msg

def load_config(config):
    return StockExtension(config)
