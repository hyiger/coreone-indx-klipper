# Simulated extension board on Prusa's stock firmware
#
# What [stock_extension] talks to: the board's bootloader (at a fixed
# address) and, once that has started the firmware, the two Modbus
# register files of the firmware.  The board shares the bus of the
# simulated head (see head_sim.py, which hands every frame to
# handle_frame() first) and it switches the power of the head.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import hashlib, random, struct, threading, time
from head_sim import add_crc, crc16, BL_PROTOCOL_VERSION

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
    def _handle_sensor(self, frame):
        function, data = frame[1], frame[2:-2]
        if (3, 3) not in self.nodes.values():
            return None
        if function == 0x04 and data == struct.pack(">HH", 0x8000, 2):
            return add_crc(bytes([SENSOR_ADDRESS, function, 4])
                           + struct.pack(">2H", *self.tool_offset_sensor))
        return add_crc(bytes([SENSOR_ADDRESS, function | 0x80, 2]))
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
            if (len(frame) < 4 or self.silent
                or crc16(frame[:-2]) != frame[-2] | (frame[-1] << 8)):
                return None
            if self.mode == "bootloader" and frame[0] == BL_ADDRESS:
                return self._handle_bootloader(frame, now)
            if self.mode == "app" and frame[0] == APP_ADDRESS:
                return self._handle_modbus(frame, now)
            if self.mode == "app" and frame[0] == SENSOR_ADDRESS:
                return self._handle_sensor(frame)
            return None
