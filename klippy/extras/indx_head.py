# Support for the Prusa INDX tool head (stock firmware, Modbus over RS-485)
#
# Copyright (C) 2026
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math, os, struct, threading
from . import bulk_sensor, heaters, puppybus

# The head keeps running Prusa's own firmware.  It is a Modbus RTU slave
# on the "puppy" bus of the xBuddy board and it regulates its induction
# heater itself: the host only writes a target temperature into a block
# of "config" registers and reads measurements from a block of "status"
# registers.  The micro-controller polls the head (see src/indx_head.c)
# and enforces that the heater is turned off if this code goes away.

ADDR_APPLICATION = 0x22
ADDR_BOOTLOADER = puppybus.ADDR_FIRST + 8
HARDWARE_TYPE = 45


MODBUS_READ_INPUT = 0x04
STATUS_ADDRESS = 0x8060
STATUS_FORMAT = ">HhhhHHHhhhHHHHHHHHHHHHHHhH"
STATUS_FIELDS = (
    "fault_status", "nozzle_temp_uncompensated_c100", "nozzle_temp_c100",
    "nozzle_temp_rate_c100", "heater_pwm", "energy_uj_lo", "energy_uj_hi",
    "ambient_temp_c100", "board_temp", "mcu_temp",
    "print_fan_rpm", "print_fan_pwm", "print_fan_state", "print_fan_rpm_ok",
    "heatbreak_fan_rpm", "heatbreak_fan_pwm", "heatbreak_fan_state",
    "heatbreak_fan_rpm_ok", "voltage_mv", "time_sync_lo", "time_sync_hi",
    "nozzle_present", "nozzle_invalidation_ack", "temps_valid",
    "ringdown_decay", "heater_current_ma")
STATUS_SIZE = struct.calcsize(STATUS_FORMAT)
# The config registers as they are stored in the (little-endian) head
CONFIG_FORMAT = "<HBB3B3BHBxhHHHHH"
CONFIG_SIZE = struct.calcsize(CONFIG_FORMAT)

FAULTS = (
    "undefined_error", "nozzle_min_temp", "tpis_invalid_timeout",
    "nozzle_max_temp", "hard_fault", "stack_overflow", "assert_failed",
    "loadcell_crc_mismatch", "watchdog_reset", "pin_reset", "power_reset",
    "board_min_temp", "board_max_temp", "tpis_ambient_min_temp",
    "tpis_ambient_max_temp")
# The head turns its heater off and resets itself on these.  They stay
# latched over a head reset, so that a head that stopped on a thermal
# fault is not simply heated up again.  Not without power: a head that
# lost it reports power_reset and nothing else (it is powered through
# the extension board, which a FIRMWARE_RESTART leaves without power
# for a moment - see "Safety" in coreone/docs/INDX.md).
THERMAL_FAULTS = (
    "nozzle_min_temp", "tpis_invalid_timeout", "nozzle_max_temp",
    "board_min_temp", "board_max_temp", "tpis_ambient_min_temp",
    "tpis_ambient_max_temp")
THERMAL_FAULT_MASK = sum([1 << FAULTS.index(f) for f in THERMAL_FAULTS])

NOZZLE_PRESENCE = {0: "unknown", 1: "present", 2: "absent"}
LED_MODES = {"off": 0, "solid": 1, "blinking": 2, "pulsing": 3,
             "match_nozzle_temp": 4}
MAX_TARGET_TEMP = 300
# The head answers within a few milliseconds (the simulator raises this)
MAX_RESPONSE_TIMEOUT = 0.050

LOADCELL_SAMPLE_RATE = 366.
LOADCELL_UPDATE_INTERVAL = 0.10
# Resend a heater target this often (the mcu turns the heater off if it
# is not refreshed within heaters.MAX_HEAT_TIME)
HEATER_REFRESH_TIME = 0.25 * heaters.MAX_HEAT_TIME
# The mcu only reports to a host that keeps telling that it listens
KEEPALIVE_TIME = 0.250
REPORT_TIME = 1.0
# The statistics of the bus are read with every nth keepalive
STATS_KEEPALIVES = 4
NO_BUS_STATS = {'bus_timeouts': 0, 'bus_bad_frames': 0, 'bus_exceptions': 0,
                'bus_response_time': 0., 'bus_response_time_peak': 0.}

# Requests to other devices of the bus (aux_request): how long their
# answer may take, how much longer the micro-controller may take to
# tell, and what can come of it besides a valid answer (0)
AUX_RESPONSE_TIME = 0.010
AUX_HOST_TIME = 0.250
AUX_EXCEPTION = -3
AUX_NOT_SENT = -16
AUX_NO_REPLY = -17
AUX_NO_FIRMWARE = -18
AUX_LOST = -19
# How long an answer the micro-controller passes on: its
# INDX_HEAD_AUX_MAX, and this before it had that
AUX_MAX_BEFORE = 40
AUX_RESULTS = {
    1: "no answer", -1: "an answer from another address",
    -2: "an answer to another request", AUX_EXCEPTION: "request refused",
    -4: "a malformed answer", -5: "an answer with a wrong checksum",
    AUX_NOT_SENT: "the head is not polled",
    AUX_NO_REPLY: "the micro-controller did not answer",
    AUX_NO_FIRMWARE: "the firmware of the micro-controller is too old",
    AUX_LOST: "a part of the answer did not reach the host",
}

# The answer to an aux request from the messages that it came in:
# 'pieces' are the indx_head_aux_data messages (id, clock, offset,
# data), and 'data' is what indx_head_aux_response had - the end of the
# answer.  Returns (result, answer without its checksum, clock of the
# request or None).
def assemble_aux_answer(aux_id, pieces, result, data):
    head = b''
    clock = None
    for piece_id, piece_clock, offset, piece in pieces:
        if piece_id != aux_id:
            # (late, of a request that was given up)
            continue
        if offset != len(head):
            return AUX_LOST, b'', None
        head += piece
        clock = piece_clock
    answer = head + data
    # A valid answer is whole (the micro-controller checked it as it
    # came from the bus), and a console may drop a message: with pieces
    # missing - all of them, too - the checksum is not that of what is
    # here
    if (not result and (len(answer) < 4
                        or puppybus.crc16_ibm(answer[:-2])
                        != answer[-2] | (answer[-1] << 8))):
        return AUX_LOST, b'', None
    return result, answer[:-2], clock

# What get_status() reports of the head before the head has reported it
NO_STATUS = dict.fromkeys([
    'protocol', 'hardware_type', 'hardware_revision', 'bootloader_version',
    'firmware_size', 'read_time', 'nozzle_temp', 'nozzle_temp_raw',
    'nozzle_temp_rate', 'ambient_temp', 'board_temp', 'mcu_temp',
    'heater_power', 'heater_current', 'energy', 'print_fan_rpm',
    'print_fan_speed', 'print_fan_ok', 'heatbreak_fan_rpm',
    'heatbreak_fan_speed', 'heatbreak_fan_ok', 'voltage',
    'nozzle_present', 'nozzle_token', 'ringdown_decay'])

# Check if config sequence number "seq" is at or past "want" (they wrap)
def seq_reached(seq, want):
    return ((seq - want) & 0xff) < 0x80

def decode_faults(mask):
    return [name for i, name in enumerate(FAULTS) if mask & (1 << i)]

def encode_faults(names):
    return sum([1 << FAULTS.index(name) for name in names])

# Swap the bytes of each 16bit register (registers travel high byte first)
def swap_registers(data):
    data = bytearray(data)
    data[0::2], data[1::2] = data[1::2], data[0::2]
    return bytes(data)

# Build the config registers as they are sent to the head
def encode_config(target, fan, led_color, led_color2, led_delay, led_mode,
                  compensation_c100, nozzle_token, loadcell=1,
                  accelerometer=0, clear_faults=0, selftest=0):
    data = struct.pack(
        CONFIG_FORMAT, target, fan, 0,
        led_color[0], led_color[1], led_color[2],
        led_color2[0], led_color2[1], led_color2[2],
        led_delay, led_mode, compensation_c100, nozzle_token,
        loadcell, accelerometer, clear_faults, selftest)
    return swap_registers(data)

# Decode the status registers as they are sent by the head
def decode_status(data):
    return dict(zip(STATUS_FIELDS, struct.unpack(STATUS_FORMAT, data)))

def parse_color(config, name, default):
    color = config.getfloatlist(name, default, count=3)
    for c in color:
        if c < 0. or c > 1.:
            raise config.error("Option '%s' in section '%s' must be"
                               " between 0.0 and 1.0"
                               % (name, config.get_name()))
    return tuple(color)


######################################################################
# Virtual pins, temperature sensors and heater control
######################################################################

# The "heater pin" - the head does its own regulation, so there is no
# real output to drive (the target is tracked by IndxHeaterControl).
class IndxHeaterPin:
    def __init__(self, head):
        self.head = head
    def get_mcu(self):
        return self.head.mcu
    def setup_max_duration(self, max_duration):
        pass
    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        pass
    def setup_start_value(self, start_value, shutdown_value):
        pass
    def set_pwm(self, print_time, value):
        pass

# The print fan on the head
class IndxFanPin(IndxHeaterPin):
    def set_pwm(self, print_time, value):
        self.head.set_print_fan(print_time, value)

# Replaces the control algorithm of the heater that is on the head
class IndxHeaterControl:
    def __init__(self, head, heater):
        self.head = head
        self.heater = heater
    def temperature_update(self, read_time, temp, target_temp):
        # Don't heat if the main thread is no longer looking after things.
        # The time of the report does not say that alone: it follows the
        # 32-bit clock of the mcu from the answers to clock queries, which
        # the main thread asks for.  Without them it is 2^31 ticks back
        # after 12.8s (at the 168MHz of the xBuddy) and would give the
        # target back to a heater that nobody looks after.  The host's
        # estimate of the present time, which verify_mainthread_time is
        # made of, does not wrap.  (This is called from the background
        # thread of the reports; the estimate is plain arithmetic on
        # values that are replaced as a whole.)
        main_time = getattr(self.heater, 'verify_mainthread_time', None)
        if main_time is not None:
            head = self.head
            now = head.mcu.estimated_print_time(head.reactor.monotonic())
            if max(read_time, now) > main_time:
                target_temp = 0.
        power = self.head.note_heater_target(target_temp)
        # Only informational - shows up as the heater "power"
        self.heater.set_pwm(read_time, power)
    def check_busy(self, eventtime, smoothed_temp, target_temp):
        # There is nothing to wait for with a heater that is off: a
        # target that is taken away (a lost nozzle) ends a wait for it
        return (target_temp > 0. and abs(target_temp - smoothed_temp)
                > heaters.PID_SETTLE_DELTA)

class IndxTemperatureSensor:
    def __init__(self, head, config):
        self.head = head
        self.name = config.get_name()
        channels = {"nozzle": "nozzle_temp", "nozzle_raw": "nozzle_temp_raw",
                    "ambient": "ambient_temp", "board": "board_temp",
                    "mcu": "mcu_temp"}
        self.channel = config.getchoice('indx_head_sensor', channels,
                                        'nozzle')
        self.min_temp = self.max_temp = None
        self.callback = None
        head.temp_sensors.append(self)
    def setup_minmax(self, min_temp, max_temp):
        self.min_temp = min_temp
        self.max_temp = max_temp
    def setup_callback(self, cb):
        self.callback = cb
    def get_report_time_delta(self):
        return self.head.status_interval
    # Called (from a background thread) on each status report
    def note_status(self, read_time, status):
        temp = status.get(self.channel)
        if temp is None:
            return
        if (self.min_temp is not None
            and (temp < self.min_temp or temp > self.max_temp)):
            self.head.printer.invoke_async_shutdown(
                "INDX head %s temperature %.1f outside range of %.1f-%.1f"
                % (self.channel, temp, self.min_temp, self.max_temp))
        if self.callback is not None:
            self.callback(read_time, temp)


######################################################################
# Load cell
######################################################################

# A sensor for [load_cell] / [load_cell_probe].  The head samples its
# ADC on its own and tags every sample with its own clock, which is
# translated here to print time.
class IndxLoadCell:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.name = config.get_name().split()[-1]
        self.head = head = printer.load_object(config, 'indx_head')
        self.mcu = head.mcu
        self.overflows = 0
        self.last_head_time = None
        self.measured_rate = 0.
        self.max_sample_gap = 1.5e6 / LOADCELL_SAMPLE_RATE
        self.unpack_from = struct.Struct("<Ii").unpack_from
        # The motor of the extruder sits by the load cell.  While it is
        # energised - and a tool change leaves it so - a sample has three
        # times the noise (20 g to 7 g on the first printer), so it is
        # switched off before a probing move.  Prusa's firmware does the
        # same: "Disable E steppers to reduce noise on loadcell"
        # (G425.cpp), disable_e_steppers() in probe.cpp.
        self.quiet_stepper = config.get('stepper_off_for_probing',
                                        "extruder").strip()
        self.bulk_queue = bulk_sensor.BulkDataQueue(self.mcu, oid=head.oid)
        self.batch_bulk = bulk_sensor.BatchBulkHelper(
            printer, self._process_batch, self._start_measurements,
            self._finish_measurements, LOADCELL_UPDATE_INTERVAL)
        self.query_cmd = None
        self.mcu.register_config_callback(self._build_config)
    def _build_config(self):
        self.query_cmd = self.mcu.lookup_command(
            "query_indx_head_loadcell oid=%c enable=%c",
            cq=self.head.cmd_queue)
    def setup_trigger_analog(self, trigger_analog_oid):
        self.mcu.add_config_cmd(
            "indx_head_attach_trigger_analog oid=%d trigger_analog_oid=%d"
            % (self.head.oid, trigger_analog_oid), is_init=True)
    def get_mcu(self):
        return self.mcu
    # (for load_cell_probe.py, before a probing move)  The load cell
    # feels the bed through the nozzle.  A head without one has nothing
    # to probe with: the bed would be run into the head itself.
    # Prusa's firmware picks a tool before it homes Z.
    # (for load_cell_touch.py)  False only where the head says that it
    # has no nozzle: then there is nothing to feel with, and nothing of
    # the head that reaches as far down as a nozzle does
    def has_probe_tip(self):
        status = self.head.status or {}
        return status.get('nozzle_present') != "absent"
    def check_can_probe(self):
        status = self.head.status or {}
        if status.get('nozzle_present') == "absent":
            raise self.printer.command_error(
                "There is no nozzle in the INDX head, so the bed can't be"
                " probed. Pick up a tool first.")
        self._quiet_motor()
    # ... and it is to hear as little else as can be (see quiet_stepper)
    def _quiet_motor(self):
        if not self.quiet_stepper:
            return
        stepper_enable = self.printer.lookup_object('stepper_enable', None)
        if (stepper_enable is None
            or self.quiet_stepper not in stepper_enable.get_steppers()):
            return
        stepper_enable.set_motors_enable([self.quiet_stepper], False)
    def get_samples_per_second(self):
        return LOADCELL_SAMPLE_RATE
    def get_range(self):
        # The head forwards the (negated) reading of a 24bit ADC
        return -0x800000, 0x7FFFFF
    def lookup_sensor_error(self, error_code):
        if error_code == 0:
            return "Lost communication with the INDX head"
        return "Unknown INDX head error %d" % (error_code,)
    def add_client(self, callback):
        self.batch_bulk.add_client(callback)
    def get_status(self, eventtime):
        return {'errors': 0, 'overflows': self.overflows,
                'sample_rate': LOADCELL_SAMPLE_RATE,
                'measured_sample_rate': round(self.measured_rate, 2)}
    def _start_measurements(self):
        self.overflows = 0
        self.last_head_time = None
        self.bulk_queue.clear_queue()
        self.query_cmd.send([self.head.oid, 1])
        logging.info("indx_head starting '%s' measurements", self.name)
    def _finish_measurements(self):
        # don't use serial connection after shutdown
        if self.printer.is_shutdown():
            return
        self.query_cmd.send_wait_ack([self.head.oid, 0])
        self.bulk_queue.clear_queue()
        logging.info("indx_head finished '%s' measurements", self.name)
    def _process_batch(self, eventtime):
        raw_samples = self.bulk_queue.pull_queue()
        samples = []
        time_sync = self.head.get_head_time_sync()
        if raw_samples and time_sync is not None:
            unpack_from = self.unpack_from
            adc_factor = 1. / (1 << 23)
            max_gap = self.max_sample_gap
            last_head_time = self.last_head_time
            for params in raw_samples:
                data = params['data']
                for i in range(len(data) // 8):
                    head_clock, raw = unpack_from(data, i * 8)
                    head_time = time_sync.extend_head_clock(head_clock)
                    if (last_head_time is not None
                        and head_time - last_head_time > max_gap):
                        # Some samples never made it here
                        self.overflows += 1
                    last_head_time = head_time
                    ptime = time_sync.head_time_to_print_time(head_time)
                    samples.append((round(ptime, 6), raw,
                                    round(raw * adc_factor, 9)))
            if len(samples) > 1:
                duration = last_head_time - time_sync.extend_head_clock(
                    unpack_from(raw_samples[0]['data'], 0)[0])
                if duration > 0.:
                    self.measured_rate = (len(samples) - 1) * 1e6 / duration
            self.last_head_time = last_head_time
            self.head.note_last_sample_time(last_head_time)
        return {'data': samples, 'errors': 0, 'overflows': self.overflows}

INDX_HEAD_SENSOR_TYPES = {
    "indx_head": IndxLoadCell
}

# A snapshot of the head clock to print time translation
class HeadTimeSync:
    def __init__(self, ref_head_time, time_translation):
        self.ref_head_time = ref_head_time
        self.base_time, self.base_head_time, self.inv_freq = time_translation
    # Convert the 32bit microsecond counter of the head to a 64bit one
    def extend_head_clock(self, head_clock):
        ref = self.ref_head_time
        diff = (head_clock - ref) & 0xffffffff
        diff -= (diff & 0x80000000) << 1
        return ref + diff
    def head_time_to_print_time(self, head_time):
        return self.base_time + (head_time - self.base_head_time) * self.inv_freq


######################################################################
# The head itself
######################################################################

class IndxHead:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.bus = printer.load_object(config, config.get('puppybus',
                                                          'puppybus'))
        if self.bus.port_control:
            raise config.error(
                "[indx_head] needs 'port_control: False' in [puppybus]: the"
                " head is powered through the extension port")
        self.bus.runtime_user = self.name
        self.mcu = mcu = self.bus.mcu
        self.oid = mcu.create_oid()
        self.address = config.getint('address', ADDR_APPLICATION,
                                     minval=1, maxval=247)
        self.bootloader_address = config.getint(
            'bootloader_address', ADDR_BOOTLOADER, minval=1, maxval=247)
        self.heater_name = config.get('heater', 'extruder')
        # Ask other devices of the bus through the micro-controller
        # while it polls the head (off: as with a firmware that has no
        # such thing)
        self.use_aux = config.getboolean('aux_requests', True)
        # Reset pin
        self.reset_pin = self.reset_asserted = None
        reset_pin = config.get('reset_pin', None)
        if reset_pin is not None:
            ppins = printer.lookup_object('pins')
            pin_params = ppins.lookup_pin(reset_pin, can_invert=True)
            if pin_params['chip'] is not mcu:
                raise config.error("The INDX head reset_pin must be on the"
                                   " same mcu as its bus")
            self.reset_pin = pin_params['pin']
            self.reset_asserted = 0 if pin_params['invert'] else 1
        # Polling
        self.tick_interval = config.getfloat('tick_interval', 0.0005,
                                             minval=0.0001, maxval=0.005)
        self.poll_interval = config.getfloat('poll_interval', 0.002,
                                             minval=0.001, maxval=0.010)
        self.status_interval = config.getfloat('status_interval', 0.100,
                                               minval=0.020, maxval=0.500)
        self.response_timeout = config.getfloat(
            'response_timeout', 0.010, minval=0.005,
            maxval=MAX_RESPONSE_TIMEOUT)
        self.max_errors = config.getint('max_errors', 10, minval=1,
                                        maxval=255)
        # Config registers
        self.lock = threading.Lock()
        self.cfg_target = 0
        self.cfg_fan = 0
        self.cfg_compensation = 0
        self.cfg_token = 0
        self.cfg_clear_faults = 0
        self.cfg_accelerometer = 0
        self.cfg_selftest = 0
        self.cfg_led_mode = config.getchoice('led_mode', LED_MODES, 'off')
        self.cfg_led_color = parse_color(config, 'led_color', (1., 1., 1.))
        self.cfg_led_color2 = parse_color(config, 'led_secondary_color',
                                          (0., 0., 0.))
        self.cfg_led_delay = config.getint('led_delay_ms', 1000, minval=0,
                                           maxval=65535)
        self.config_seq = 0
        self.acked_seq = None
        self.last_refresh_time = 0.
        self.clear_faults_seq = None
        self.keepalive_cmd = self.keepalive_timer = None
        self.last_keepalive_time = 0.
        # State
        self.state = "startup"
        self.is_shutdown = False
        self.status = {}
        self.status_count = 0
        self.pending_status = None
        self.latched_faults = 0
        self.known_faults = 0
        self.reported_faults = 0
        self.fault_lockout = False
        self.heater_inhibit = None
        self.boot_info = {}
        # (salt, fingerprint) of the firmware that was started from here
        self.firmware_fingerprint = None
        self.bus_stats = dict(NO_BUS_STATS)
        # What the mcu had counted when klippy started: after a RESTART it
        # counts on, while the status reports are counted from there
        self.bus_counts_start = None
        self.stats_count = self.stats_skip = 0
        self.temp_sensors = []
        self.heater = None
        # Head clock tracking
        self.clock_sync = bulk_sensor.ClockSyncRegression(
            mcu, self.status_interval * 2. * 1e6)
        self.sync_count = 0
        self.head_time = 0
        # Setup mcu
        self.cmd_queue = mcu.alloc_command_queue()
        self.query_cmd = self.set_config_cmd = self.set_reset_cmd = None
        self.stats_cmd = None
        # Requests to other devices of the bus (see aux_request)
        self.aux_cmd = self.aux_completion = self.aux_final_cmd = None
        self.aux_id = 0
        self.aux_max = AUX_MAX_BEFORE
        self.aux_pieces = []
        self.aux_mutex = self.reactor.mutex()
        mcu.register_config_callback(self._build_config)
        # Register as a provider of pins and temperature sensors
        ppins = printer.lookup_object('pins')
        ppins.register_chip('indx_head', self)
        pheaters = printer.load_object(config, 'heaters')
        pheaters.add_sensor_factory('indx_head', self._create_sensor)
        # Event handlers
        printer.register_event_handler("klippy:mcu_identify",
                                       self._handle_mcu_identify)
        printer.register_event_handler("klippy:shutdown",
                                       self._handle_shutdown)
        printer.register_event_handler("gcode:request_restart",
                                       self._handle_request_restart)
        # Commands
        gcode = printer.lookup_object('gcode')
        gcode.register_command("INDX_HEAD_STATUS", self.cmd_INDX_HEAD_STATUS,
                               desc=self.cmd_INDX_HEAD_STATUS_help)
        gcode.register_command("INDX_HEAD_CLEAR_FAULTS",
                               self.cmd_INDX_HEAD_CLEAR_FAULTS,
                               desc=self.cmd_INDX_HEAD_CLEAR_FAULTS_help)
        gcode.register_command("INDX_HEAD_QUERY_NOZZLE",
                               self.cmd_INDX_HEAD_QUERY_NOZZLE,
                               desc=self.cmd_INDX_HEAD_QUERY_NOZZLE_help)
        gcode.register_command("SET_INDX_HEAD_LED",
                               self.cmd_SET_INDX_HEAD_LED,
                               desc=self.cmd_SET_INDX_HEAD_LED_help)
    def _build_config(self):
        mcu = self.mcu
        max_duration = mcu.seconds_to_clock(heaters.MAX_HEAT_TIME)
        mcu.add_config_cmd("config_indx_head oid=%d addr=%d max_duration=%d"
                           % (self.oid, self.address, max_duration))
        if self.reset_pin is not None:
            mcu.add_config_cmd(
                "config_indx_head_reset oid=%d pin=%s asserted=%d"
                % (self.oid, self.reset_pin, self.reset_asserted))
            self.set_reset_cmd = mcu.lookup_command(
                "indx_head_set_reset oid=%c asserted=%c", cq=self.cmd_queue)
        self.query_cmd = mcu.lookup_command(
            "query_indx_head oid=%c tick_ticks=%u poll_ticks=%u"
            " status_ticks=%u response_ticks=%u max_errors=%c",
            cq=self.cmd_queue)
        self.set_config_cmd = mcu.lookup_command(
            "indx_head_set_config oid=%c seq=%c refresh=%c data=%*s",
            cq=self.cmd_queue)
        self.keepalive_cmd = mcu.lookup_command(
            "indx_head_keepalive oid=%c report_ticks=%u", cq=self.cmd_queue)
        self.stats_cmd = mcu.lookup_command(
            "query_indx_head_stats oid=%c", cq=self.cmd_queue)
        mcu.register_serial_response(
            self._handle_stats,
            "indx_head_stats oid=%c timeouts=%u bad_frames=%u exceptions=%u"
            " max_response=%u", self.oid)
        mcu.register_serial_response(
            self._handle_status,
            "indx_head_status oid=%c clock=%u offset=%c data=%*s", self.oid)
        mcu.register_serial_response(
            self._handle_config_ack, "indx_head_config_ack oid=%c seq=%c",
            self.oid)
        # (not in the firmware of a micro-controller that was flashed
        # before there was such a thing)
        if self.use_aux:
            self.aux_cmd = mcu.try_lookup_command(
                "indx_head_aux_request oid=%c id=%c response_ticks=%u"
                " data=%*s")
        if self.aux_cmd is not None:
            mcu.register_serial_response(
                self._handle_aux_response,
                "indx_head_aux_response oid=%c id=%c result=%i data=%*s",
                self.oid)
            # (longer answers and the final request came later still)
            self.aux_final_cmd = mcu.try_lookup_command(
                "indx_head_aux_final oid=%c response_ticks=%u"
                " timeout_ticks=%u data=%*s")
        if self.aux_final_cmd is not None:
            self.aux_max = int(mcu.get_constants().get('INDX_HEAD_AUX_MAX',
                                                       AUX_MAX_BEFORE))
            mcu.register_serial_response(
                self._handle_aux_data,
                "indx_head_aux_data oid=%c id=%c clock=%u offset=%c"
                " data=%*s", self.oid)
    # Pins and sensors offered to other config sections
    def setup_pin(self, pin_type, pin_params):
        pin = pin_params['pin']
        if pin_type != 'pwm' or pin not in ('heater', 'print_fan'):
            raise self.printer.lookup_object('pins').error(
                "The INDX head only has the pwm pins 'heater' and"
                " 'print_fan'")
        if pin == 'heater':
            return IndxHeaterPin(self)
        return IndxFanPin(self)
    def _create_sensor(self, config):
        return IndxTemperatureSensor(self, config)

    # Startup
    def _handle_mcu_identify(self):
        # The head is powered by another config section during the
        # "connect" event - register now so that the handler here runs
        # after the handlers that were registered while reading the config.
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
    def _handle_connect(self):
        pheaters = self.printer.lookup_object('heaters')
        try:
            self.heater = heater = pheaters.lookup_heater(self.heater_name)
        except self.printer.config_error as e:
            self.heater = heater = None
        if heater is not None:
            if not isinstance(heater.mcu_pwm, IndxHeaterPin):
                raise self.printer.config_error(
                    "Heater '%s' must use 'heater_pin: indx_head:heater'"
                    % (self.heater_name,))
            heater.set_control(IndxHeaterControl(self, heater))
            self._guard_heater(heater)
        if self.mcu.is_fileoutput():
            # Batch mode - there is no head to wait for
            with self.lock:
                self._send_config()
            self._start_polling()
            self.state = "ready"
            return
        try:
            self._start_head()
        except self.printer.command_error as e:
            # What was said to the mcu and what it said, with the times:
            # the log of a start that failed is all there is to go by
            try:
                logging.info("indx_head: the start failed (%s)\n%s", e,
                             self.mcu._serial.dump_debug())
            except Exception:
                logging.exception("indx_head: no dump of the messages")
            raise self.printer.config_error(
                "Unable to start the INDX head: %s\nCheck that the head is"
                " powered and that its reset_pin is correct." % (str(e),))
    # The highest target that can be asked for.  The head takes none
    # above MAX_TARGET_TEMP, whatever max_temp of the heater is (which
    # may leave room for an overshoot).
    def get_max_target_temp(self):
        if self.heater is None:
            return float(MAX_TARGET_TEMP)
        return min(self.heater.max_temp, float(MAX_TARGET_TEMP))
    # Refuse a target that the head does not take, and to heat a head
    # that has reported a thermal fault
    def _guard_heater(self, heater):
        orig_set_temp = heater.set_temp
        def set_temp(degrees):
            if degrees:
                # (the head would be sent its highest target and the
                # heater would wait for one that is never reached; a NaN
                # passes every comparison)
                if not math.isfinite(degrees):
                    raise self.printer.command_error(
                        "Requested temperature (%s) is not a number"
                        % (degrees,))
                if degrees > MAX_TARGET_TEMP:
                    raise self.printer.command_error(
                        "Requested temperature (%.1f) is above the INDX head's"
                        " limit (%d)"
                        % (degrees, MAX_TARGET_TEMP))
                if self.fault_lockout:
                    raise self.printer.command_error(
                        "The INDX head stopped on a thermal fault (%s). Fix"
                        " the cause, then run INDX_HEAD_CLEAR_FAULTS."
                        % (", ".join(decode_faults(self.latched_faults)),))
                if self.state != "ready":
                    raise self.printer.command_error(
                        "The INDX head is not ready")
                if self.heater_inhibit is not None:
                    raise self.printer.command_error(self.heater_inhibit)
            orig_set_temp(degrees)
        heater.set_temp = set_temp
        heater.get_inhibit = lambda: self.heater_inhibit
        # The head does its own regulation (no PID_CALIBRATE)
        def set_control(control):
            raise self.printer.command_error(
                "The INDX head regulates its own heater, so its control can't"
                " be replaced or calibrated")
        heater.set_control = set_control
    def _pause(self, delay):
        self.reactor.pause(self.reactor.monotonic() + delay)
    def _bl_command(self, cmd, data=b'', read_timeout=None):
        status, body = self.bus.bl_command(self.bootloader_address, cmd,
                                           data, read_timeout)
        if status != 0:
            raise self.printer.command_error(
                "bootloader command 0x%02x failed with status %s"
                % (cmd, puppybus.STATUS_NAMES.get(status, status)))
        return body
    # Read the fault register of the running head firmware (using
    # the blocking bus commands - the head is not being polled yet)
    def _probe_application(self, retries):
        request = struct.pack(">BBHH", self.address, MODBUS_READ_INPUT,
                              STATUS_ADDRESS, 1)
        for i in range(retries):
            resp = self.bus.txrx(request)
            if (len(resp) == 7 and resp[:3] == request[:2] + b'\x02'
                and puppybus.crc16_ibm(resp[:5]) == resp[5] | (resp[6] << 8)):
                return (resp[3] << 8) | resp[4]
            self._pause(0.050)
        return None
    # Get the head from its bootloader into its firmware.  The bootloader
    # only starts a firmware that the printer vouches for (by presenting
    # a salted hash of it).  It does not check a signature, so the hash
    # that the bootloader itself calculates is simply handed back to it.
    def _start_application(self):
        bus = self.bus
        addr = self.bootloader_address
        for i in range(10):
            # A bootloader without an address listens on the default one
            bus.txrx(bytes([puppybus.ADDR_DEFAULT, puppybus.BL_SET_ADDRESS,
                            addr, 0]), read_timeout=2000)
            try:
                body = self._bl_command(puppybus.BL_GET_PROTOCOL_VERSION)
                break
            except self.printer.command_error as e:
                if i == 9:
                    raise self.printer.command_error(
                        "no answer from the head's bootloader (%s)"
                        % (str(e),))
            self._pause(0.050)
        info = {'protocol': "0x%04x" % (struct.unpack(">H", body[:2])[0],)}
        body = self._bl_command(puppybus.BL_GET_HARDWARE_INFO)
        if len(body) < 11:
            raise self.printer.command_error("invalid hardware info")
        hw_type, hw_rev, bl_ver, app_size = struct.unpack(">BHII", body[:11])
        info.update({'hardware_type': hw_type, 'hardware_revision': hw_rev,
                     'bootloader_version': bl_ver, 'firmware_size': app_size})
        self.boot_info = info
        logging.info("indx_head: bootloader %s", info)
        if hw_type != HARDWARE_TYPE:
            raise self.printer.command_error(
                "device at bootloader address %d is not an INDX head"
                " (hardware type %d)" % (addr, hw_type))
        if not app_size:
            raise self.printer.command_error(
                "the head has no firmware (it must be installed by the"
                " stock printer firmware)")
        salt = os.urandom(4)
        fingerprint = puppybus.read_fingerprint(self.printer, bus, addr, salt)
        logging.info("%s: fingerprint of the firmware of the head %s for"
                     " salt %s", self.name, fingerprint.hex(), salt.hex())
        self.firmware_fingerprint = (salt, fingerprint)
        body = self._bl_command(puppybus.BL_START_APPLICATION,
                                salt + fingerprint, read_timeout=100000)
        if not body or body[0] != 1:
            raise self.printer.command_error(
                "the bootloader refused to start the firmware")
    def _send_keepalive(self):
        # Must be called with self.lock held
        self.last_keepalive_time = self.reactor.monotonic()
        self.keepalive_cmd.send(
            [self.oid, self.mcu.seconds_to_clock(REPORT_TIME)])
    def _keepalive_event(self, eventtime):
        if self.is_shutdown or self.keepalive_timer is None:
            return self.reactor.NEVER
        with self.lock:
            self._send_keepalive()
        self.stats_skip = (self.stats_skip + 1) % STATS_KEEPALIVES
        if not self.stats_skip:
            self.stats_cmd.send([self.oid])
        return eventtime + KEEPALIVE_TIME
    # The timer above belongs to the main thread, which a blocking call
    # (a file that is written to a busy disk) can keep for seconds.
    # Without a keepalive the mcu stops reporting, the target of the
    # heater is no longer refreshed (see note_heater_target) and the mcu
    # shuts down.  So each report renews a keepalive that is due as well.
    # This is called from the background thread that the refresh of the
    # target comes from: the reports go on for as long as this process
    # lives, and a heater that the main thread no longer looks after is
    # turned off by IndxHeaterControl, as heaters.py does for a pin.
    def _renew_keepalive(self):
        with self.lock:
            if (self.keepalive_timer is not None and not self.is_shutdown
                and self.reactor.monotonic()
                > self.last_keepalive_time + KEEPALIVE_TIME):
                self._send_keepalive()
    def _start_polling(self):
        s2c = self.mcu.seconds_to_clock
        with self.lock:
            self._send_keepalive()
        if self.keepalive_timer is None and not self.mcu.is_fileoutput():
            self.keepalive_timer = self.reactor.register_timer(
                self._keepalive_event,
                self.reactor.monotonic() + KEEPALIVE_TIME)
        self.query_cmd.send([
            self.oid, s2c(self.tick_interval), s2c(self.poll_interval),
            s2c(self.status_interval), s2c(self.response_timeout),
            self.max_errors])
    # Stop a poller that a previous host session left running (for a
    # section that uses the bus before the head is started)
    def stop_polling(self):
        self.query_cmd.send([self.oid, 0, 0, 0, 0, 0])
    def _start_head(self):
        self.state = "startup"
        faults = None
        if self.set_reset_cmd is not None:
            # Always start from a head reset (this also stops any polling
            # left over from a previous host session)
            self.set_reset_cmd.send([self.oid, 1])
            self._pause(0.010)
            self.set_reset_cmd.send([self.oid, 0])
            self._pause(0.020)
        else:
            self.query_cmd.send([self.oid, 0, 0, 0, 0, 0])
            faults = self._probe_application(2)
        if faults is None:
            self._start_application()
            faults = self._probe_application(20)
            if faults is None:
                raise self.printer.command_error(
                    "the head's firmware did not start")
        # Faults from before this session
        self.latched_faults = faults
        names = decode_faults(faults)
        if names:
            logging.info("indx_head: latched faults: %s", ", ".join(names))
        clear_faults = faults
        self.known_faults = faults & THERMAL_FAULT_MASK
        if self.known_faults:
            self.fault_lockout = True
            clear_faults = 0
        # Start polling
        with self.lock:
            self.cfg_target = self.cfg_fan = 0
            self.cfg_clear_faults = clear_faults
            self.clear_faults_seq = self.acked_seq = None
            self.sync_count = self.status_count = 0
            self.pending_status = None
            self.bus_stats = dict(NO_BUS_STATS)
            self.bus_counts_start = None
            seq = self._send_config()
        self._start_polling()
        self._wait_config_ack(seq)
        endtime = self.reactor.monotonic() + 2.
        while self.status_count < 2:
            if self.reactor.monotonic() > endtime:
                raise self.printer.command_error("no status from the head")
            self._pause(0.010)
        if not self.fault_lockout:
            self.latched_faults = 0
        self.state = "ready"
        logging.info("indx_head: ready")
    def _handle_shutdown(self):
        # The mcu turns the heater off by itself
        self.is_shutdown = True
        self.state = "shutdown"
    def _handle_request_restart(self, print_time):
        if self.state == "ready":
            self.note_heater_target(0.)
        # A mcu that is not reset keeps polling the head.  It must not
        # send reports while the next host session connects.  (With the
        # lock: a report that arrives now renews nothing after this.)
        if self.keepalive_timer is not None and not self.is_shutdown:
            self.reactor.unregister_timer(self.keepalive_timer)
            with self.lock:
                self.keepalive_timer = None
                self.keepalive_cmd.send([self.oid, 0])

    # Config registers
    def _send_config(self, refresh=False):
        # Must be called with self.lock held.  Only a config sent with
        # "refresh" extends the time that the mcu lets the heater stay on.
        led = [int(c * 255. + .5)
               for c in self.cfg_led_color + self.cfg_led_color2]
        data = encode_config(
            self.cfg_target, self.cfg_fan, led[:3], led[3:],
            self.cfg_led_delay, self.cfg_led_mode, self.cfg_compensation,
            self.cfg_token, accelerometer=self.cfg_accelerometer,
            clear_faults=self.cfg_clear_faults, selftest=self.cfg_selftest)
        self.config_seq = seq = (self.config_seq + 1) & 0xff
        # The mcu only sends the latest config - so a request to clear
        # faults stays in until a config that carried it has arrived
        if self.cfg_clear_faults and self.clear_faults_seq is None:
            self.clear_faults_seq = seq
        if refresh:
            self.last_refresh_time = self.reactor.monotonic()
        self.set_config_cmd.send([self.oid, seq, int(refresh), data])
        return seq
    def _update_config(self):
        if self.is_shutdown or self.state == "startup":
            return None
        with self.lock:
            return self._send_config()
    def _wait_config_ack(self, seq, timeout=1.):
        if self.mcu.is_fileoutput():
            return
        endtime = self.reactor.monotonic() + timeout
        while 1:
            # (a later config replaces one that was not yet sent)
            acked = self.acked_seq
            if acked is not None and seq_reached(acked, seq):
                return
            if self.is_shutdown or self.reactor.monotonic() > endtime:
                raise self.printer.command_error(
                    "the INDX head didn't accept its settings")
            self._pause(0.005)
    def _handle_config_ack(self, params):
        # This is called from a background thread
        seq = params['seq']
        with self.lock:
            if (self.clear_faults_seq is not None
                and seq_reached(seq, self.clear_faults_seq)):
                self.cfg_clear_faults = 0
                self.clear_faults_seq = None
        self.acked_seq = seq
    # Other devices of the bus.  While the head is polled, the bus is
    # the micro-controller's: it sends a request to another device
    # between two requests to the head, and hands back the answer.
    # 'frame' is a Modbus request without its crc.  Returns (result,
    # answer without crc): result is 0 for a valid answer, AUX_EXCEPTION
    # for an exception response, and anything else (see AUX_RESULTS)
    # means that there is no answer to speak of.  With 'with_time' it
    # returns a third value: the print time at which the request had
    # left the wire (None if the micro-controller did not tell: it does
    # for an answer that needs more than one message).
    def has_aux_requests(self):
        return self.aux_cmd is not None
    # The longest answer (crc and all) that the micro-controller passes
    # on
    def get_aux_max(self):
        return self.aux_max
    def describe_aux_result(self, result):
        return AUX_RESULTS.get(result, "result %d" % (result,))
    # Wait for a request that is on its way (before something that must
    # not be delayed by one starts)
    def aux_wait_idle(self):
        with self.aux_mutex:
            pass
    def aux_request(self, frame, response_time=AUX_RESPONSE_TIME,
                    with_time=False):
        result, data, clock = self._aux_request(frame, response_time)
        if not with_time:
            return result, data
        if clock is None:
            return result, data, None
        mcu = self.mcu
        return result, data, mcu.clock_to_print_time(
            mcu.clock32_to_clock64(clock))
    def _aux_request(self, frame, response_time):
        if self.aux_cmd is None:
            return AUX_NO_FIRMWARE, b'', None
        if (self.is_shutdown or self.state != "ready"
            or self.mcu.is_fileoutput()):
            return AUX_NOT_SENT, b'', None
        crc = puppybus.crc16_ibm(frame)
        data = list(frame) + [crc & 0xff, crc >> 8]
        with self.aux_mutex:
            self.aux_id = aux_id = (self.aux_id + 1) & 0xff
            self.aux_pieces = pieces = []
            self.aux_completion = completion = self.reactor.completion()
            self.aux_cmd.send([self.oid, aux_id,
                               self.mcu.seconds_to_clock(response_time),
                               data])
            params = completion.wait(self.reactor.monotonic() + response_time
                                     + AUX_HOST_TIME)
            self.aux_completion = None
        if params is None:
            return AUX_NO_REPLY, b'', None
        return assemble_aux_answer(aux_id, pieces, params['result'],
                                   bytes(params['data']))
    def _handle_aux_response(self, params):
        # This is called from a background thread
        completion = self.aux_completion
        if completion is not None and params['id'] == self.aux_id:
            self.reactor.async_complete(completion, params)
    def _handle_aux_data(self, params):
        # This is called from a background thread
        self.aux_pieces.append((params['id'], params['clock'],
                                params['offset'], bytes(params['data'])))
    # A request that the micro-controller makes by itself: when this
    # was not called again for 'timeout' seconds, and when it shuts
    # down.  It is for what only klippy keeps in check (see
    # stock_tool_offset_sensor.py), which calls this for as long as it
    # does.  None: no such request any more.  Returns False if the
    # micro-controller has no such thing.
    def has_aux_final(self):
        return self.aux_final_cmd is not None
    def set_aux_final(self, frame, timeout=0.,
                      response_time=AUX_RESPONSE_TIME):
        if self.aux_final_cmd is None:
            return False
        data = []
        if frame is not None:
            crc = puppybus.crc16_ibm(frame)
            data = list(frame) + [crc & 0xff, crc >> 8]
        s2c = self.mcu.seconds_to_clock
        self.aux_final_cmd.send([self.oid, s2c(response_time), s2c(timeout),
                                 data])
        return True
    # Called (from a background thread) with the target of the heater -
    # returns the current heater power
    def note_heater_target(self, target_temp):
        # (min() of a NaN gives MAX_TARGET_TEMP: a target that is no
        # number is no heat)
        if not math.isfinite(target_temp):
            target_temp = 0.
        target = int(max(0., min(MAX_TARGET_TEMP, target_temp)) + .5)
        if (self.state != "ready" or self.fault_lockout
            or self.heater_inhibit is not None):
            target = 0
        if not self.is_shutdown and self.state != "startup":
            with self.lock:
                if (target != self.cfg_target or
                    (target and self.reactor.monotonic()
                     > self.last_refresh_time + HEATER_REFRESH_TIME)):
                    self.cfg_target = target
                    self._send_config(refresh=True)
        return self.status.get('heater_power', 0.)
    # Keep the heater off, for a reason to tell the user (None: heat)
    def set_heater_inhibit(self, reason):
        self.heater_inhibit = reason
    def set_print_fan(self, print_time, value):
        pwm = int(max(0., min(1., value)) * 255. + .5)
        def apply(eventtime):
            self.cfg_fan = pwm
            self._update_config()
        # The head acts on a request at once - so hold it back until due
        curtime = self.reactor.monotonic()
        delay = print_time - self.mcu.estimated_print_time(curtime)
        if delay <= 0.020:
            apply(curtime)
        else:
            self.reactor.register_callback(apply, curtime + delay)
    # What the head is to subtract from its nozzle temperature reading
    def set_temperature_compensation(self, degrees):
        compensation = int(max(-327., min(327., degrees)) * 100.)
        if compensation != self.cfg_compensation:
            self.cfg_compensation = compensation
            self._update_config()

    # Have the head send the samples of its accelerometer (or not)
    def set_accelerometer(self, enable):
        self.cfg_accelerometer = int(bool(enable))
        seq = self._update_config()
        if seq is not None and enable:
            self._wait_config_ack(seq)

    # In its self-test mode the head runs the fan of its heat break, even
    # if nothing is hot
    def set_selftest_mode(self, enable):
        self.cfg_selftest = int(bool(enable))
        seq = self._update_config()
        if seq is not None and enable:
            self._wait_config_ack(seq)

    # Status reports
    def _handle_status(self, params):
        # This is called from a background thread.  The status arrives
        # in two messages that carry the same clock.
        self._renew_keepalive()
        clock, offset, data = params['clock'], params['offset'], params['data']
        if not offset:
            self.pending_status = (clock, data)
            return
        pending = self.pending_status
        self.pending_status = None
        if pending is None or pending[0] != clock:
            return
        data = pending[1] + data
        if len(data) != STATUS_SIZE:
            return
        fields = decode_status(data)
        mcu_clock = self.mcu.clock32_to_clock64(clock)
        read_time = self.mcu.clock_to_print_time(mcu_clock)
        # Track the clock of the head
        head_clock = (fields['time_sync_hi'] << 16) | fields['time_sync_lo']
        with self.lock:
            if not self.sync_count:
                self.head_time = head_clock
                self.clock_sync.reset(mcu_clock, head_clock)
            else:
                diff = (head_clock - self.head_time) & 0xffffffff
                self.head_time += diff
                self.clock_sync.update(mcu_clock, self.head_time)
            self.sync_count += 1
        # Publish
        faults = fields['fault_status']
        temps_valid = bool(fields['temps_valid'])
        status = {
            'read_time': read_time,
            'nozzle_temp': None, 'nozzle_temp_raw': None,
            'nozzle_temp_rate': None, 'ambient_temp': None,
            'board_temp': float(fields['board_temp']),
            'mcu_temp': float(fields['mcu_temp']),
            'heater_power': fields['heater_pwm'] / 255.,
            'heater_current': fields['heater_current_ma'] * .001,
            'energy': ((fields['energy_uj_hi'] << 16)
                       | fields['energy_uj_lo']) * 1e-6,
            'print_fan_rpm': fields['print_fan_rpm'],
            'print_fan_speed': fields['print_fan_pwm'] / 255.,
            'print_fan_ok': bool(fields['print_fan_rpm_ok']),
            'heatbreak_fan_rpm': fields['heatbreak_fan_rpm'],
            'heatbreak_fan_speed': fields['heatbreak_fan_pwm'] / 255.,
            'heatbreak_fan_ok': bool(fields['heatbreak_fan_rpm_ok']),
            'voltage': fields['voltage_mv'] * .001,
            'nozzle_present': NOZZLE_PRESENCE.get(fields['nozzle_present'],
                                                  "unknown"),
            'nozzle_token': fields['nozzle_invalidation_ack'],
            'ringdown_decay': fields['ringdown_decay'] * .001,
            'faults': decode_faults(faults),
        }
        if temps_valid:
            status['nozzle_temp'] = fields['nozzle_temp_c100'] * .01
            status['nozzle_temp_raw'] = (
                fields['nozzle_temp_uncompensated_c100'] * .01)
            status['nozzle_temp_rate'] = fields['nozzle_temp_rate_c100'] * .01
            status['ambient_temp'] = fields['ambient_temp_c100'] * .01
        self.status = status
        self.status_count += 1
        if self.state != "ready":
            return
        # Thermal faults found at startup stay set on the head until
        # they are acknowledged with INDX_HEAD_CLEAR_FAULTS (a status
        # report read before that may still arrive after it).
        with self.lock:
            self.known_faults &= faults
            new_faults = faults & ~self.known_faults
        if new_faults & THERMAL_FAULT_MASK:
            self.printer.invoke_async_shutdown(
                "INDX head fault: %s"
                % (", ".join(decode_faults(new_faults)),))
        elif new_faults:
            # Not a reason to stop - note it and acknowledge it
            if new_faults != self.reported_faults:
                logging.warning("indx_head: fault reported: %s",
                                ", ".join(decode_faults(new_faults)))
            with self.lock:
                if not self.cfg_clear_faults & new_faults:
                    self.cfg_clear_faults |= new_faults
                    self._send_config()
        self.reported_faults = new_faults
        for sensor in self.temp_sensors:
            sensor.note_status(read_time, status)
    # Statistics of the bus, as the mcu counts them
    def _handle_stats(self, params):
        # This is called from a background thread.  The mcu reports the
        # longest answer since the last report.
        response_time = (params['max_response']
                         / self.mcu.seconds_to_clock(1.))
        counts = (params['timeouts'], params['bad_frames'],
                  params['exceptions'])
        with self.lock:
            if self.bus_counts_start is None:
                self.bus_counts_start = counts
            timeouts, bad_frames, exceptions = [
                (count - start) & 0xffffffff
                for count, start in zip(counts, self.bus_counts_start)]
            self.bus_stats = {
                'bus_timeouts': timeouts,
                'bus_bad_frames': bad_frames,
                'bus_exceptions': exceptions,
                'bus_response_time': response_time,
                'bus_response_time_peak': max(
                    response_time, self.bus_stats['bus_response_time_peak'])}
            self.stats_count += 1
    def _query_stats(self, timeout=1.):
        count = self.stats_count
        self.stats_cmd.send([self.oid])
        endtime = self.reactor.monotonic() + timeout
        while (self.stats_count == count and not self.is_shutdown
               and not self.mcu.is_fileoutput()
               and self.reactor.monotonic() < endtime):
            self._pause(0.005)
        return self.bus_stats
    # Head clock translation (for the load cell)
    def get_head_time_sync(self):
        with self.lock:
            if self.sync_count < 2:
                return None
            try:
                translation = self.clock_sync.get_time_translation()
            except ZeroDivisionError:
                return None
            return HeadTimeSync(self.head_time, translation)
    def note_last_sample_time(self, head_time):
        with self.lock:
            if self.sync_count >= 2:
                self.clock_sync.set_last_chip_clock(head_time)

    # Nozzle detection
    def query_nozzle(self, timeout=2.):
        # Have the head measure anew - it reports the token back along
        # with the first result that was obtained after it got the token.
        with self.lock:
            self.cfg_token = token = (self.cfg_token % 0xffff) + 1
            seq = self._send_config()
        self._wait_config_ack(seq)
        if self.mcu.is_fileoutput():
            return True
        endtime = self.reactor.monotonic() + timeout
        while 1:
            status = self.status
            # (the result for a later request is just as good)
            acked = status.get('nozzle_token')
            if (acked and ((acked - token) % 0xffff
                           <= (self.cfg_token - token) % 0xffff)
                and status.get('nozzle_present') != "unknown"):
                return status['nozzle_present'] == "present"
            if self.is_shutdown or self.reactor.monotonic() > endtime:
                raise self.printer.command_error(
                    "The INDX head couldn't tell if a nozzle is present")
            self._pause(0.020)

    # Commands
    def _check_ready(self):
        if self.state != "ready":
            raise self.printer.command_error("The INDX head is not ready")
    cmd_INDX_HEAD_STATUS_help = "Report the state of the INDX head"
    def cmd_INDX_HEAD_STATUS(self, gcmd):
        status = self.get_status(self.reactor.monotonic())
        msg = ["INDX head: %s" % (status['state'],)]
        if self.state == "ready" and self.status:
            stats = self._query_stats()
            msg.append("nozzle: %s (%s)" % (
                "%.1fC" % (status['nozzle_temp'],)
                if status['nozzle_temp'] is not None else "no reading",
                status['nozzle_present']))
            msg.append("heater: power %.0f%% current %.2fA supply %.1fV" % (
                status['heater_power'] * 100., status['heater_current'],
                status['voltage']))
            msg.append("board: %.0fC mcu: %.0fC" % (status['board_temp'],
                                                    status['mcu_temp']))
            msg.append("print fan: %d rpm, heat break fan: %d rpm" % (
                status['print_fan_rpm'], status['heatbreak_fan_rpm']))
            msg.append("bus errors: %d timeouts, %d bad frames,"
                       " %d exceptions" % (stats['bus_timeouts'],
                                           stats['bus_bad_frames'],
                                           stats['bus_exceptions']))
            msg.append("longest answer: %.1fms"
                       % (stats['bus_response_time_peak'] * 1000.,))
        faults = status['faults'] + status['latched_faults']
        if faults:
            msg.append("faults: %s" % (", ".join(faults),))
        gcmd.respond_info("\n".join(msg))
    cmd_INDX_HEAD_CLEAR_FAULTS_help = "Acknowledge faults of the INDX head"
    def cmd_INDX_HEAD_CLEAR_FAULTS(self, gcmd):
        self._check_ready()
        faults = self.latched_faults
        with self.lock:
            self.cfg_clear_faults = 0x7fff
            seq = self._send_config()
        self._wait_config_ack(seq)
        if not self.mcu.is_fileoutput():
            # Only believe a status that was read after the faults were
            # cleared - a fault whose cause persists comes right back.
            count = self.status_count
            endtime = self.reactor.monotonic() + 1.
            while self.status_count == count:
                if self.is_shutdown or self.reactor.monotonic() > endtime:
                    raise gcmd.error("No status from the INDX head")
                self._pause(0.010)
            remaining = (encode_faults(self.status.get('faults', []))
                         & THERMAL_FAULT_MASK)
            if remaining:
                raise gcmd.error(
                    "The INDX head still reports: %s"
                    % (", ".join(decode_faults(remaining)),))
        with self.lock:
            self.latched_faults = 0
            self.known_faults = 0
            self.fault_lockout = False
        gcmd.respond_info("INDX head faults cleared: %s"
                          % (", ".join(decode_faults(faults)) or "none",))
    cmd_INDX_HEAD_QUERY_NOZZLE_help = (
        "Check if the INDX head is holding a nozzle")
    def cmd_INDX_HEAD_QUERY_NOZZLE(self, gcmd):
        self._check_ready()
        present = self.query_nozzle()
        gcmd.respond_info("INDX head nozzle: %s"
                          % ("present" if present else "absent",))
    cmd_SET_INDX_HEAD_LED_help = "Set the LEDs of the INDX head"
    def cmd_SET_INDX_HEAD_LED(self, gcmd):
        self._check_ready()
        led_mode = self.cfg_led_mode
        mode = gcmd.get('MODE', None)
        if mode is not None:
            if mode.lower() not in LED_MODES:
                raise gcmd.error("MODE must be one of: %s"
                                 % (", ".join(sorted(LED_MODES)),))
            led_mode = LED_MODES[mode.lower()]
        def get_color(suffix, default):
            return tuple([gcmd.get_float(n + suffix, d, minval=0., maxval=1.)
                          for n, d in zip(("RED", "GREEN", "BLUE"), default)])
        color = get_color("", self.cfg_led_color)
        color2 = get_color("2", self.cfg_led_color2)
        delay = gcmd.get_int('DELAY', self.cfg_led_delay,
                             minval=0, maxval=65535)
        # (all of it, or nothing if one is refused: what is set here goes
        # to the head with whatever is sent to it next)
        self.cfg_led_mode = led_mode
        self.cfg_led_color, self.cfg_led_color2 = color, color2
        self.cfg_led_delay = delay
        self._update_config()
    def get_status(self, eventtime):
        # (every key is there from the start: a client that subscribes
        # to the status is only told of the keys that it found then)
        res = dict(NO_STATUS)
        res.update({'state': self.state,
                    'latched_faults': decode_faults(self.latched_faults),
                    'faults': [], 'target': self.cfg_target,
                    'status_reports': self.status_count})
        res.update(self.boot_info)
        res.update(self.bus_stats)
        res.update(self.status)
        return res

def load_config(config):
    return IndxHead(config)
