# Simulated extension board on Prusa's stock firmware
#
# What [stock_extension] talks to: the board's bootloader (at a fixed
# address) and, once that has started the firmware, the two Modbus
# register files of the firmware.  The board shares the bus of the
# simulated head (see head_sim.py, which hands every frame to
# handle_frame() first) and it switches the power of the head.
#
# The board is also the master of the CAN FD bus that the tool offset
# sensor hangs on.  Once it has found the sensor fit for use it serves
# the sensor's registers at an address of its own, and it queues the
# samples that the sensor streams for the printer to fetch (the
# "CyphalBridge" register file).  The queue is small, and the board
# halts when it overflows.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import hashlib, os, random, struct, sys, threading, time
from head_sim import add_crc, crc16, BL_PROTOCOL_VERSION

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(
    os.path.join(TEST_DIR, "..", "..", "..", "klippy", "extras")))
import cyphal_can as cy

BL_ADDRESS = 0x11
APP_ADDRESS = 0x21
HARDWARE_TYPE = 44
STATUS_ADDRESS = 0x8000
STATUS_REGS = 15
CONFIG_ADDRESS = 0x9000
CONFIG_REGS = 13
# The Cyphal nodes that the board knows, and the tool offset sensor
NODE_TABLE_ADDRESS = 0x8200
NODE_COUNT = 16
DIGEST_ADDRESS = 0x9200
DIGEST_REGS = 20
SENSOR_ADDRESS = 0xdf
SENSOR_STATUS_ADDRESS = 0x8000
SENSOR_CONFIG_ADDRESS = 0x9000
# The queue of the sensor's samples: a register file that is read as a
# whole (what is left in the queue, how many bytes follow, the bytes -
# two to a register, the low one first), and what the queue holds
BRIDGE_ADDRESS = 0x8100
BRIDGE_REGS = 122
BRIDGE_QUEUE_SIZE = 512
# The sensor: as sensor_sim.py has it
SENSOR_PERIOD_US = 3277
SENSOR_SAMPLES_PER_FRAME = 28
SENSOR_PERIOD_UNKNOWN_SAMPLES = 63
# Where the outputs are in the config registers
REG_HEAD_POWER = 9
# What the board says of a filament sensor of a tool (two bits each)
FS_UNINITIALIZED, FS_NO_FILAMENT, FS_HAS_FILAMENT, FS_DISCONNECTED = range(4)
FS_COUNT = 8

class ExtensionSim:
    def __init__(self):
        self.lock = threading.RLock()
        # Firmware image (only its hash matters)
        self.firmware = bytes(random.Random(2).getrandbits(8)
                              for i in range(4096))
        # Test controls
        self.silent = False
        self.hardware_type = HARDWARE_TYPE
        self.fingerprint_time = 0.6
        self.start_time = 0.3       # from the bootloader into the firmware
        self.reject_config = False
        # (takes its settings, and the answer gets lost)
        self.drop_config_answer = False
        self.temperature = 22.4
        self.fan_rpm = [0, 0, 0]
        self.filament_sensors = [FS_NO_FILAMENT] * FS_COUNT
        # The devices on the CAN FD bus of the board {node id: (name,
        # state)}, what the board asks the printer for - (file, salt)
        # and (file, offset) - and the tool offset sensor as the board
        # reports it (channel flags, errors) once it is "ready"
        self.nodes = {}
        self.digest_request = (0, 0)
        self.chunk_request = (0, 0)
        self.tool_offset_sensor = (0, 0)
        # The firmware that the tool offset sensor has: the board takes
        # the sensor into use when the printer shows it the digest of
        # that, and wants it flashed when it is shown another one
        self.sensor_firmware = bytes(random.Random(3).getrandbits(8)
                                     for i in range(3000))
        self.digest_writes = 0
        # The samples of the sensor.  What its coil sees is a function
        # of the test, called with the time and with how long ago the
        # sample was due.  The clock of the sensor is off (it measures
        # its sample period with it), a frame takes its time to the
        # board, and the board loses frames if told to.
        self.sensor_signal = lambda now, late: 0x400000
        # (how far the clock that the samples are taken by is behind
        # time.monotonic(): see machine_sim.py)
        self.sensor_clock_lag = lambda: 0.
        self.sensor_clock_scale = 1.008
        self.sensor_frame_time = 0.005
        self.sensor_frequency_field = False
        self.drop_sensor_frames = 0
        self.silent_bridge = False  # no answer to a read of the queue
        # The registers of the sensor: no answer at all, and writes that
        # are done but not acknowledged
        self.silent_sensor = False
        self.drop_sensor_acks = 0
        self.sensor_request_times = []  # also of what it did not answer
        # ... and a sensor that takes no request for this long after a
        # coil was switched on
        self.sensor_deaf_after_start = 0.
        # What the board says of the coils is this old (it has it from
        # what the sensor reports now and then)
        self.sensor_status_lag = 0.3
        self.sensor_config_log = []
        self.sensor_frames = 0
        self.bridge_reads = 0
        self.bridge_peak = 0        # the most that was in the queue
        self.halted = False         # the queue overflowed
        # Test observations
        self.app_starts = 0
        self.config_writes = 0
        self.status_reads = 0
        self.status_read_time = None
        self.app_requests = 0       # also those that it did not answer
        self.fingerprint_waits = 0  # asked while it calculated its hash
        self.head_power_time = None
        self.power_on()
    # A reset of the board: all outputs go to their safe state
    def power_on(self):
        with self.lock:
            self.mode = "bootloader"
            self.bl_salt = None
            self.bl_fingerprint_time = None
            self.late_answer = None     # (when, what)
            self.app_start_time = None
            self.config = [0] * CONFIG_REGS
            self.sensor_channels = (False, False)
            self.sensor_channel_log = [(0., (False, False))]
            self.sensor_deaf_until = 0.
            self.sensor_next = None
            self.sensor_buf = []
            self.sensor_sequence = self.sensor_samples = 0
            self.sensor_wire = []       # frames on their way [(when, msg)]
            self.bridge = []            # messages in the queue
    @property
    def head_power(self):
        with self.lock:
            return self.mode == "app" and bool(self.config[REG_HEAD_POWER])
    def _bl_reply(self, status, data=b''):
        return add_crc(bytes([BL_ADDRESS, status, len(data)]) + data)
    def _handle_bootloader(self, frame, now):
        cmd, data = frame[1], frame[2:-2]
        if self.bl_salt is not None and now < self.bl_fingerprint_time:
            self.fingerprint_waits += 1
            return None
        if cmd == 0x00:
            return self._bl_reply(0, struct.pack(">H", BL_PROTOCOL_VERSION))
        if cmd == 0x03:
            return self._bl_reply(0, struct.pack(
                ">BHII", self.hardware_type, 1, 0x129, len(self.firmware)))
        if cmd == 0x0f and len(data) == 4:
            # The bootloader is busy while it calculates, and answers
            # when it is done
            self.bl_salt = struct.unpack(">I", data)[0]
            self.bl_fingerprint_time = now + self.fingerprint_time
            self.late_answer = (self.bl_fingerprint_time, self._bl_reply(0))
            return None
        fingerprint = None
        if self.bl_salt is not None:
            fingerprint = hashlib.sha256(
                struct.pack("<I", self.bl_salt) + self.firmware).digest()
        if cmd == 0x0e and len(data) == 2:
            if fingerprint is None:
                return self._bl_reply(1)
            return self._bl_reply(0, fingerprint[data[0]:data[0] + data[1]])
        if cmd == 0x05 and len(data) == 36:
            salt = struct.unpack(">I", data[:4])[0]
            if (fingerprint is None or salt != self.bl_salt
                or data[4:] != fingerprint):
                return self._bl_reply(0, b'\x00')
            self.mode = "starting"
            self.app_start_time = now + self.start_time
            self.app_starts += 1
            return self._bl_reply(0, b'\x01')
        return self._bl_reply(2)
    def _exception(self, function, code):
        return add_crc(bytes([APP_ADDRESS, function | 0x80, code]))
    # The tool offset sensor: an address of its own, which the board
    # answers at once it has found the sensor fit for use
    def _handle_sensor(self, frame, now):
        function, data = frame[1], frame[2:-2]
        if (3, 3) not in self.nodes.values() or self.silent_sensor:
            return None
        if function == 0x04 and data == struct.pack(
                ">HH", SENSOR_STATUS_ADDRESS, 2):
            # (what a test set, and the coils that were switched on -
            # as they were a moment ago)
            flags, errors = self.tool_offset_sensor
            channels = [c for t, c in self.sensor_channel_log
                        if t <= now - self.sensor_status_lag][-1]
            flags |= channels[0] | (channels[1] << 1)
            return add_crc(bytes([SENSOR_ADDRESS, function, 4])
                           + struct.pack(">2H", flags, errors))
        if (function == 0x10 and len(data) == 9
            and data[:5] == struct.pack(">HHB", SENSOR_CONFIG_ADDRESS, 2, 4)):
            if now < self.sensor_deaf_until:
                return None
            channels = tuple(bool(v) for v in struct.unpack(">2H", data[5:]))
            self.sensor_config_log.append(channels)
            if channels != self.sensor_channels:
                self.sensor_channel_log.append((now, channels))
                if True in channels:
                    self.sensor_deaf_until = (
                        now + self.sensor_deaf_after_start)
                now -= self.sensor_clock_lag()
                self._flush_sensor(now)
                self.sensor_channels = channels
                self.sensor_samples = 0
                self.sensor_next = now if True in channels else None
            if self.drop_sensor_acks:
                self.drop_sensor_acks -= 1
                return None
            return add_crc(bytes([SENSOR_ADDRESS, function]) + data[:4])
        return add_crc(bytes([SENSOR_ADDRESS, function | 0x80, 2]))
    # The sensor sends what it has gathered
    def _flush_sensor(self, when):
        if not self.sensor_buf:
            return
        pace = SENSOR_PERIOD_US
        if self.sensor_frequency_field:
            pace = int(256e6 / SENSOR_PERIOD_US + .5)
        if self.sensor_samples <= SENSOR_PERIOD_UNKNOWN_SAMPLES:
            pace = 0
        payload = cy.tos_encode_data(self.sensor_sequence, pace,
                                     self.sensor_buf)
        self.sensor_sequence = (self.sensor_sequence + 1) & 0xff
        self.sensor_buf = []
        if self.drop_sensor_frames:
            self.drop_sensor_frames -= 1
            return
        port = cy.TOS_SUBJECT_DATA[1 if self.sensor_channels[1] else 0]
        self.sensor_wire.append((
            when + self.sensor_frame_time,
            bytes([len(payload), port & 0xff, port >> 8]) + payload))
    # What the sensor did up to now, and what of it has reached the
    # queue of the board
    def _run_sensor(self, real_now):
        now = real_now - self.sensor_clock_lag()
        period = SENSOR_PERIOD_US * 1e-6 * self.sensor_clock_scale
        while self.sensor_next is not None and self.sensor_next <= now:
            # (when it was due, by the clock of sensor_clock_lag)
            when = self.sensor_sample_time = self.sensor_next
            value = int(self.sensor_signal(real_now, now - when)) & 0x0fffffff
            buf = self.sensor_buf
            if buf and (len(buf) >= SENSOR_SAMPLES_PER_FRAME
                        or abs(value - buf[-1]) > 32767):
                self._flush_sensor(when)
            self.sensor_buf.append(value)
            self.sensor_samples += 1
            self.sensor_next = when + period
        while self.sensor_wire and self.sensor_wire[0][0] <= now:
            msg = self.sensor_wire.pop(0)[1]
            queued = sum([len(m) for m in self.bridge])
            if queued + len(msg) > BRIDGE_QUEUE_SIZE:
                # (the firmware calls abort())
                self.halted = True
                return
            self.bridge.append(msg)
            self.sensor_frames += 1
            self.bridge_peak = max(self.bridge_peak, queued + len(msg))
    def _read_bridge(self, function):
        size = (BRIDGE_REGS - 2) * 2
        data = b''
        while self.bridge and len(data) + len(self.bridge[0]) <= size:
            data += self.bridge.pop(0)
        self.bridge_reads += 1
        left = sum([len(m) for m in self.bridge])
        padded = data + b'\0' * (size - len(data))
        regs = [left, len(data)] + list(struct.unpack(
            "<%dH" % (BRIDGE_REGS - 2,), padded))
        return add_crc(bytes([APP_ADDRESS, function, BRIDGE_REGS * 2])
                       + struct.pack(">%dH" % (BRIDGE_REGS,), *regs))
    def _handle_modbus(self, frame, now):
        function, data = frame[1], frame[2:-2]
        if function == 0x04 and len(data) == 4:
            address, count = struct.unpack(">HH", data)
            if address == NODE_TABLE_ADDRESS and count == 1 + NODE_COUNT:
                regs = [1] + [0] * NODE_COUNT
                for node_id, (name, state) in self.nodes.items():
                    regs[1 + node_id] = name << 8 | state
                return add_crc(bytes([APP_ADDRESS, function, count * 2])
                               + struct.pack(">%dH" % (count,), *regs))
            if address == BRIDGE_ADDRESS and count == BRIDGE_REGS:
                if self.silent_bridge:
                    return None
                return self._read_bridge(function)
            if address != STATUS_ADDRESS or count != STATUS_REGS:
                return self._exception(function, 2)
            self.status_reads += 1
            self.status_read_time = now
            sensors = sum([state << (2 * i) for i, state
                           in enumerate(self.filament_sensors)])
            regs = (list(self.fan_rpm)
                    + [int(self.temperature * 10. + .5), 3, sensors]
                    + [self.chunk_request[0], self.chunk_request[1] & 0xffff,
                       self.chunk_request[1] >> 16,
                       self.digest_request[0],
                       self.digest_request[1] & 0xffff,
                       self.digest_request[1] >> 16]
                    + [0, 0, 1])
            return add_crc(bytes([APP_ADDRESS, function, count * 2])
                           + struct.pack(">%dH" % (count,), *regs))
        if function == 0x10 and len(data) >= 5:
            address, count, size = struct.unpack(">HHB", data[:5])
            if (address == DIGEST_ADDRESS and count == DIGEST_REGS
                and size == count * 2 and len(data) == 5 + size):
                regs = struct.unpack(">%dH" % (count,), data[5:])
                request = (regs[0], regs[1] | (regs[2] << 16))
                self.digest_writes += 1
                if request == self.digest_request and request[0] == 3:
                    digest = struct.pack("<16H", *regs[4:])
                    want = hashlib.sha256(
                        struct.pack("<I", request[1])
                        + self.sensor_firmware).digest()
                    node = [n for n, (name, state) in self.nodes.items()
                            if name == 3][0]
                    self.digest_request = (0, 0)
                    if regs[3] == 0 and digest == want:
                        self.nodes[node] = (3, 3)
                    elif regs[3] == 0:
                        self.nodes[node] = (3, 2)
                        self.chunk_request = (3, 0)
                return add_crc(bytes([APP_ADDRESS, function]) + data[:4])
            # The register file can only be written as a whole
            if (address != CONFIG_ADDRESS or count != CONFIG_REGS
                or size != count * 2 or len(data) != 5 + size
                or self.reject_config):
                return self._exception(function, 2)
            had_power = bool(self.config[REG_HEAD_POWER])
            self.config = list(struct.unpack(">%dH" % (count,), data[5:]))
            self.config_writes += 1
            if self.config[REG_HEAD_POWER] and not had_power:
                self.head_power_time = now
            if self.drop_config_answer:
                return None
            return add_crc(bytes([APP_ADDRESS, function]) + data[:4])
        return self._exception(function, 1)
    # Returns the answer of the board (None if the frame is not for it)
    def handle_frame(self, frame):
        now = time.monotonic()
        with self.lock:
            if self.mode == "starting" and now >= self.app_start_time:
                self.mode = "app"
            if frame[:1] == bytes([APP_ADDRESS]):
                self.app_requests += 1
            if self.mode == "app" and not self.halted:
                self._run_sensor(now)
            if (len(frame) < 4 or self.silent or self.halted
                or crc16(frame[:-2]) != frame[-2] | (frame[-1] << 8)):
                return None
            if self.mode == "bootloader" and frame[0] == BL_ADDRESS:
                return self._handle_bootloader(frame, now)
            if self.mode == "app" and frame[0] == APP_ADDRESS:
                return self._handle_modbus(frame, now)
            if self.mode == "app" and frame[0] == SENSOR_ADDRESS:
                self.sensor_request_times.append(now)
                return self._handle_sensor(frame, now)
            return None
