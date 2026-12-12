# Helpers for talking Cyphal/CAN to the nodes of a Prusa printer
#
# Copyright (C) 2026
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, struct

# This is the small part of Cyphal/CAN (the transport of the OpenCyphal
# specification, v1.0) that is needed to be the only "master" of a few
# nodes that run Prusa's firmware: identifiers, transfers that are
# split over frames, and the handful of data types involved.  Nothing
# here depends on Klipper.

PRIORITY_NOMINAL = 4
PRIORITY_SLOW = 6
# Prusa's nodes take node ids up to 15 only (a change to libcanard)
NODE_ID_MAX = 15
NODE_ID_WIRE_MAX = 127
MTU = 64
# The data lengths that a CAN FD frame can have
FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)

SUBJECT_HEARTBEAT = 7509
SUBJECT_PNP_ALLOCATION = 8165
SERVICE_GET_INFO = 430
SERVICE_EXECUTE_COMMAND = 435

HEALTH_NOMINAL, HEALTH_ADVISORY, HEALTH_CAUTION, HEALTH_WARNING = range(4)
MODE_OPERATIONAL, MODE_INITIALIZATION, MODE_MAINTENANCE = range(3)
MODE_SOFTWARE_UPDATE = 3
MODES = {MODE_OPERATIONAL: "operational",
         MODE_INITIALIZATION: "initialization",
         MODE_MAINTENANCE: "maintenance",
         MODE_SOFTWARE_UPDATE: "software_update"}
HEALTHS = {HEALTH_NOMINAL: "nominal", HEALTH_ADVISORY: "advisory",
           HEALTH_CAUTION: "caution", HEALTH_WARNING: "warning"}

# Commands of uavcan.node.ExecuteCommand (the first one is a command of
# Prusa's bootloaders)
COMMAND_START_APPLICATION = 0
COMMAND_RESTART = 65535
COMMAND_STATUS_SUCCESS = 0

TAIL_START, TAIL_END, TAIL_TOGGLE = 0x80, 0x40, 0x20
TRANSFER_ID_MASK = 0x1f


######################################################################
# CAN identifiers
######################################################################

CanId = collections.namedtuple('CanId', [
    'priority', 'is_service', 'is_request', 'port', 'source', 'destination',
    'anonymous'])

def message_id(priority, subject, source):
    return (priority << 26) | (3 << 21) | (subject << 8) | source

# An anonymous message carries a pseudo node id - a few bits that
# depend on its content, so that two such frames seldom collide
def anonymous_message_id(priority, subject, payload):
    return (message_id(priority, subject, crc16(payload) & NODE_ID_MAX)
            | (1 << 24))

def service_id(priority, service, is_request, destination, source):
    return ((priority << 26) | (1 << 25) | (bool(is_request) << 24)
            | (service << 14) | (destination << 7) | source)

# Take apart a 29-bit identifier - returns None if it is not valid
def parse_id(can_id):
    priority = (can_id >> 26) & 7
    source = can_id & 0x7f
    if can_id & (1 << 23):
        return None
    if can_id & (1 << 25):
        destination = (can_id >> 7) & 0x7f
        if destination == source:
            return None
        return CanId(priority, True, bool(can_id & (1 << 24)),
                     (can_id >> 14) & 0x1ff, source, destination, False)
    if can_id & (1 << 7):
        return None
    return CanId(priority, False, False, (can_id >> 8) & 0x1fff, source,
                 None, bool(can_id & (1 << 24)))


######################################################################
# Transfers
######################################################################

# CRC-16/CCITT-FALSE
def crc16(data, crc=0xffff):
    for b in bytearray(data):
        crc ^= b << 8
        for i in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xffff
            else:
                crc = (crc << 1) & 0xffff
    return crc

def _round_up(length):
    for l in FD_LENGTHS:
        if l >= length:
            return l
    raise ValueError("Too long for a CAN FD frame")

# Split the payload of a transfer into the data of its frames
def make_frames(payload, transfer_id, mtu=MTU):
    payload = bytes(payload)
    tid = transfer_id & TRANSFER_ID_MASK
    if len(payload) < mtu:
        # A single frame: the payload, padding and the tail byte
        size = _round_up(len(payload) + 1)
        pad = b'\0' * (size - 1 - len(payload))
        return [payload + pad
                + bytes(bytearray([TAIL_START | TAIL_END | TAIL_TOGGLE | tid]))]
    # Several frames: a crc follows the payload (and it covers the
    # padding that the last frame may need in front of it)
    per_frame = mtu - 1
    total = len(payload) + 2
    last = total % per_frame
    if last:
        pad = _round_up(last + 1) - 1 - last
        payload += b'\0' * pad
    crc = crc16(payload)
    data = payload + bytes(bytearray([crc >> 8, crc & 0xff]))
    frames = []
    toggle = TAIL_TOGGLE
    for pos in range(0, len(data), per_frame):
        tail = toggle | tid
        if not pos:
            tail |= TAIL_START
        if pos + per_frame >= len(data):
            tail |= TAIL_END
        frames.append(data[pos:pos + per_frame] + bytes(bytearray([tail])))
        toggle ^= TAIL_TOGGLE
    return frames

Transfer = collections.namedtuple('Transfer', [
    'can_id', 'transfer_id', 'payload', 'time'])

# Puts the frames of transfers back together.  A node sends a transfer
# with a given identifier one frame after the other, so one session per
# identifier is all that it takes.
class Reassembler:
    def __init__(self, max_size=1024):
        self.max_size = max_size
        self.sessions = {}
    def reset(self):
        self.sessions.clear()
    # Returns a Transfer once a frame completes one (else None).  The
    # time of a transfer is the time of its first frame.
    def feed(self, can_id, data, time=None):
        data = bytes(data)
        cid = parse_id(can_id)
        if cid is None or not data:
            return None
        tail = bytearray(data[-1:])[0]
        tid = tail & TRANSFER_ID_MASK
        key = can_id & 0x03ffffff
        if tail & TAIL_START:
            if not tail & TAIL_TOGGLE:
                # Not this version of the protocol
                self.sessions.pop(key, None)
                return None
            if tail & TAIL_END:
                self.sessions.pop(key, None)
                return Transfer(cid, tid, data[:-1], time)
            if cid.anonymous:
                return None
            self.sessions[key] = [tid, TAIL_TOGGLE, [data[:-1]],
                                  len(data) - 1, time]
            return None
        session = self.sessions.get(key)
        if session is None:
            return None
        session[1] ^= TAIL_TOGGLE
        session[3] += len(data) - 1
        if (session[0] != tid or (tail & TAIL_TOGGLE) != session[1]
            or session[3] > self.max_size + 2):
            del self.sessions[key]
            return None
        session[2].append(data[:-1])
        if not tail & TAIL_END:
            return None
        del self.sessions[key]
        payload = b''.join(session[2])
        if len(payload) < 2 or crc16(payload):
            return None
        return Transfer(cid, tid, payload[:-2], session[4])


######################################################################
# Data types
######################################################################

# A payload that is shorter than expected stands for one with zeros at
# its end ("implicit zero extension")
def _extend(data, size):
    data = bytes(data)
    return data + b'\0' * (size - len(data))

# uavcan.node.Heartbeat.1.0
def encode_heartbeat(uptime, health=HEALTH_NOMINAL, mode=MODE_OPERATIONAL,
                     vendor_status=0):
    return struct.pack("<IBBB", uptime & 0xffffffff, health & 3, mode & 7,
                       vendor_status & 0xff)

def decode_heartbeat(data):
    uptime, health, mode, vendor = struct.unpack("<IBBB", _extend(data, 7)[:7])
    return {'uptime': uptime, 'health': health & 3, 'mode': mode & 7,
            'vendor_status': vendor}

# uavcan.pnp.NodeIDAllocationData.2.0
def encode_allocation(node_id, unique_id):
    return struct.pack("<H16s", node_id, bytes(unique_id))

def decode_allocation(data):
    node_id, unique_id = struct.unpack("<H16s", _extend(data, 18)[:18])
    return node_id, unique_id

# uavcan.node.ExecuteCommand.1.3
def encode_execute_command(command, parameter=b''):
    parameter = bytes(parameter)
    return struct.pack("<HB", command, len(parameter)) + parameter

def decode_execute_command(data):
    command, count = struct.unpack("<HB", _extend(data, 3)[:3])
    return command, bytes(data[3:3 + count])

def encode_execute_command_response(status, output=b''):
    output = bytes(output)
    return struct.pack("<BB", status, len(output)) + output

def decode_execute_command_response(data):
    status, count = struct.unpack("<BB", _extend(data, 2)[:2])
    return status, bytes(data[2:2 + count])

# uavcan.node.GetInfo.1.0 (the request is empty)
def encode_get_info_response(name, unique_id, hardware_version=(0, 0),
                             software_version=(0, 0)):
    name = bytes(name)
    return (struct.pack("<BBBBBBQ16sB", 1, 0, hardware_version[0],
                        hardware_version[1], software_version[0],
                        software_version[1], 0, bytes(unique_id), len(name))
            + name + b'\0\0')

def decode_get_info_response(data):
    data = _extend(data, 31)
    fields = struct.unpack("<BBBBBBQ16sB", data[:31])
    return {'protocol_version': fields[0:2], 'hardware_version': fields[2:4],
            'software_version': fields[4:6], 'unique_id': fields[7],
            'name': data[31:31 + min(fields[8], 50)].decode('ascii', 'replace')}


######################################################################
# Data types of Prusa's tool offset sensor
######################################################################

TOS_NAME = "cz.prusa3d.honeybee.tool_offset_sensor"
TOS_SUBJECT_DATA = (900, 902)
TOS_SUBJECT_STATUS = 901
TOS_SERVICE_CONFIG = 90
TOS_MAX_DELTAS = 27

# prusa3d.tool_offset_sensor.Config.1.0 (the response is empty)
def tos_encode_config(ch0_enabled, ch1_enabled):
    return struct.pack("<B", bool(ch0_enabled) | (bool(ch1_enabled) << 1))

def tos_decode_config(data):
    value = bytearray(data[:1] or b'\0')[0]
    return bool(value & 1), bool(value & 2)

# prusa3d.tool_offset_sensor.Status.1.0
def tos_encode_status(faults=0, time_sync_precise=False, ch0_active=False,
                      ch1_active=False, sensor_fault=False, sensor_errors=0):
    flags = (bool(time_sync_precise) | (bool(ch0_active) << 1)
             | (bool(ch1_active) << 2) | (bool(sensor_fault) << 3))
    return struct.pack("<IH", faults, flags | ((sensor_errors & 0xff) << 7))

def tos_decode_status(data):
    data = bytes(data) + b'\0' * 6
    faults, flags = struct.unpack("<IH", data[:6])
    return {'faults': faults, 'time_sync_precise': bool(flags & 1),
            'ch0_active': bool(flags & 2), 'ch1_active': bool(flags & 4),
            'sensor_fault': bool(flags & 8),
            'sensor_errors': (flags >> 7) & 0xff}

# prusa3d.tool_offset_sensor.Data.1.0: the pace at which the sensor
# finds that it takes its samples (0 while it does not know), a sample
# and the steps to the samples that follow it.  The pace is 24 bits:
# the time between two samples in microseconds in the firmware that
# came with printer firmware 9.1.0 ("period_microsecond"), and the
# samples in a second in 16.8 fixed point in Prusa's later sources
# ("frequency") - see tos_sample_period().
def tos_encode_data(sequence, pace, samples):
    deltas = [b - a for a, b in zip(samples, samples[1:])]
    return (struct.pack("<I", (sequence & 0xff) | (pace << 8))
            + struct.pack("<iB%dh" % (len(deltas),), samples[0], len(deltas),
                          *deltas))

def tos_decode_data(data):
    data = _extend(data, 9)
    head, sample, count = struct.unpack("<IiB", data[:9])
    count = min(count, TOS_MAX_DELTAS)
    data = _extend(data, 9 + 2 * count)
    samples = [sample]
    for delta in struct.unpack("<%dh" % (count,), data[9:9 + 2 * count]):
        sample += delta
        samples.append(sample)
    return head & 0xff, head >> 8, samples

# The time between two samples (seconds) that such a pace stands for;
# 0 is "not known".  A sensor that takes between 100 and 5000 samples
# a second says 200 to 10000 as a period and 25600 to 1280000 as a
# frequency, so the number tells which of the two it is.
TOS_MIN_FREQUENCY = 100 << 8
def tos_sample_period(pace):
    if not pace:
        return 0.
    if pace >= TOS_MIN_FREQUENCY:
        return 256. / pace
    return pace * 1e-6
