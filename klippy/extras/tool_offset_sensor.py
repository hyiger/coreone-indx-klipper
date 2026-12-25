# Support for Prusa's contactless tool offset sensor (Cyphal over CAN FD)
#
# Copyright (C) 2026
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import mcu
from . import cyphal_can

# The sensor is a small board with a coil (two on some printers) and an
# LDC1612 inductance to digital converter.  It runs Prusa's own firmware
# and is a Cyphal node on the CAN FD bus of the xBuddy extension board
# ("PUB CAN").  In Prusa's firmware the extension board is the master of
# that bus.  Here the board runs Klipper and only forwards frames (see
# src/canfd_port.c) - this code is the master:
#  - it hands out node ids (nodes ask for one when they start),
#  - it has the bootloader of a node start its application,
#  - it keeps publishing a heartbeat, which the nodes watch,
#  - and it turns the measuring channel of the sensor on and off and
#    collects the samples that the sensor then streams.
# It can not put firmware on a sensor - that takes Prusa's firmware.

SENSOR_NAME = cyphal_can.TOS_NAME
SUBJECT_DATA = cyphal_can.TOS_SUBJECT_DATA
SUBJECT_STATUS = cyphal_can.TOS_SUBJECT_STATUS
SERVICE_CONFIG = cyphal_can.TOS_SERVICE_CONFIG
SAMPLE_MASK = 0x0fffffff

SHARED_FAULTS = {26: "can", 30: "heartbeat_missing"}
SENSOR_ERRORS = ("underrange", "overrange", "watchdog", "amplitude_high",
                 "amplitude_low", "zero_count")

HEARTBEAT_TIME = 0.5
UPDATE_TIME = 0.1
OFFLINE_TIME = 3.0
COMMAND_TIME = 1.0
CONFIG_TIME = 0.25
INFO_TRIES = 3
# Frames of at most this size fit in one message to the micro-controller
MAX_SEND = 48
# Frames of samples that tell the sample period by when they arrive,
# and how far that may be from what the sensor says
MIN_FIT_FRAMES = 12
MAX_FIT_DEVIATION = 0.03


def describe_bits(mask, names):
    if isinstance(names, dict):
        names = [names.get(i, "bit%d" % (i,)) for i in range(32)]
    return [name for i, name in enumerate(names) if mask & (1 << i)]


######################################################################
# The CAN FD port of a micro-controller
######################################################################

class CanFdPort:
    def __init__(self, config, mcu, callback):
        self.mcu = mcu
        self.callback = callback
        self.bitrate = config.getint('bitrate', 125000, minval=10000,
                                     maxval=1000000)
        self.oid = mcu.create_oid()
        self.cmd_queue = mcu.alloc_command_queue()
        self.send_cmd = self.status_cmd = None
        self.pending = None
        self.bad_messages = 0
        mcu.register_config_callback(self._build_config)
    def _build_config(self):
        mcu = self.mcu
        mcu.add_config_cmd("config_canfd_port oid=%d bitrate=%d"
                           % (self.oid, self.bitrate))
        self.send_cmd = mcu.lookup_command(
            "canfd_port_send oid=%c id=%u data=%*s", cq=self.cmd_queue)
        self.status_cmd = mcu.lookup_query_command(
            "query_canfd_port_status oid=%c",
            "canfd_port_status oid=%c rx_lost=%u tx_dropped=%u hw_status=%u",
            oid=self.oid, cq=self.cmd_queue)
        mcu.register_serial_response(
            self._handle_rx, "canfd_port_rx oid=%c clock=%u id=%u len=%c"
            " offset=%c data=%*s", self.oid)
    def _handle_rx(self, params):
        # This is called from a background thread.  A long frame arrives
        # in two messages that carry the same clock.
        clock, offset, data = params['clock'], params['offset'], params['data']
        pending = self.pending
        self.pending = None
        if offset:
            if (pending is None or pending[0] != (clock, params['id'])
                or len(pending[1]) != offset):
                self.bad_messages += 1
                return
            data = pending[1] + data
        elif pending is not None:
            self.bad_messages += 1
        if len(data) < params['len']:
            self.pending = ((clock, params['id']), data)
            return
        mcu_clock = self.mcu.clock32_to_clock64(clock)
        self.callback(self.mcu.clock_to_print_time(mcu_clock), params['id'],
                      data)
    def send(self, can_id, data):
        if len(data) > MAX_SEND:
            raise ValueError("Frame too long")
        self.send_cmd.send([self.oid, can_id, data])
    def query_status(self):
        params = self.status_cmd.send([self.oid])
        hw = params['hw_status']
        state = "ok"
        if hw & (1 << 18):
            state = "bus_off"
        elif hw & (1 << 16):
            state = "error_passive"
        elif hw & (1 << 17):
            state = "warning"
        return {'rx_lost': params['rx_lost'],
                'tx_dropped': params['tx_dropped'], 'bus_state': state,
                'tx_errors': hw & 0xff, 'rx_errors': (hw >> 8) & 0x7f}


######################################################################
# Collected samples
######################################################################

# The samples of one stretch of the stream, with the time of each
class Capture:
    def __init__(self, bitrate):
        self.bitrate = bitrate
        self.frames = []
        self.lost = False
        self.last_period = 0
    def add_frame(self, time, size, period, samples):
        self.frames.append((time, size, period, samples))
    def get_last_time(self):
        if not self.frames:
            return 0.
        return self.frames[-1][0]
    def _calc_period(self, ends):
        frames = self.frames
        periods = [f[2] for f in frames if f[2]]
        reported = self.last_period
        if periods:
            reported = sum(periods) / len(periods)
        if len(frames) < MIN_FIT_FRAMES:
            return reported
        # The sensor measures the period with its own clock. The frames
        # arrive by the clock of the micro-controller, and in the long
        # run that tells it better.
        half = len(frames) // 2
        slopes = sorted([
            (frames[i + half][0] - frames[i][0]) / (ends[i + half] - ends[i])
            for i in range(len(frames) - half)])
        fit = slopes[len(slopes) // 2]
        if reported and abs(fit - reported) > MAX_FIT_DEVIATION * reported:
            return reported
        return fit
    # Returns (samples, time between samples, time of the first sample)
    def get_samples(self):
        samples = []
        ends = []
        for time, size, period, frame_samples in self.frames:
            samples.extend(frame_samples)
            ends.append(len(samples))
        dt = self._calc_period(ends)
        if dt <= 0.:
            return samples, 0., 0.
        # The sensor sends a frame as it takes the first sample that no
        # longer fits, and the frame then takes its time on the wire
        starts = []
        for (time, size, period, frame_samples), end in zip(self.frames,
                                                           ends):
            wire_time = (8. * size + 70.) * 1.1 / self.bitrate
            starts.append(time - wire_time - end * dt)
        starts.sort()
        return samples, dt, starts[len(starts) // 2]


######################################################################
# The master of the bus and the sensor on it
######################################################################

class RemoteNode:
    def __init__(self, node_id, unique_id):
        self.node_id = node_id
        self.unique_id = unique_id
        self.name = None
        self.heartbeat = None
        self.heartbeat_time = self.command_time = self.info_time = 0.
        self.info_tries = 0
        self.start_sent = self.no_application = False
        self.is_sensor = False
    def is_alive(self):
        return self.heartbeat is not None
    def in_bootloader(self):
        return (self.heartbeat is not None
                and self.heartbeat['mode'] == cyphal_can.MODE_SOFTWARE_UPDATE)

class ToolOffsetSensor:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.mcu = mcu.get_printer_mcu(printer, config.get('mcu', 'extension'))
        self.port = CanFdPort(config, self.mcu, self._handle_frame_bg)
        self.node_id = config.getint('node_id', 0, minval=0,
                                     maxval=cyphal_can.NODE_ID_MAX)
        self.channel = config.getint('channel', 1, minval=0, maxval=1)
        # The sensor (the bus, in fact) may have to be switched on
        self.enable_pin = None
        enable_pin = config.get('enable_pin', None)
        if enable_pin is not None:
            ppins = printer.lookup_object('pins')
            self.enable_pin = ppins.setup_pin('digital_out', enable_pin)
            self.enable_pin.setup_max_duration(0.)
            self.enable_pin.setup_start_value(1, 1)
        # State
        self.reassembler = cyphal_can.Reassembler()
        self.nodes = {}
        self.sensor = None
        self.transfer_ids = {}
        self.start_time = self.heartbeat_time = 0.
        self.is_shutdown = False
        self.timer = None
        self.status = None
        self.status_time = 0.
        self.wanted_config = self.acked_config = None
        self.config_request = None
        self.config_time = 0.
        self.stream_sequence = None
        self.stream_frames = self.stream_gaps = 0
        self.last_period = 0
        self.capture = None
        self.unknown_frames = 0
        printer.register_event_handler("klippy:connect", self._handle_connect)
        printer.register_event_handler("klippy:shutdown",
                                       self._handle_shutdown)
        gcode = printer.lookup_object('gcode')
        gcode.register_command("TOOL_OFFSET_SENSOR_STATUS",
                               self.cmd_TOOL_OFFSET_SENSOR_STATUS,
                               desc=self.cmd_TOOL_OFFSET_SENSOR_STATUS_help)
    def _handle_connect(self):
        if self.mcu.is_fileoutput():
            return
        now = self.reactor.monotonic()
        self.start_time = now
        self.timer = self.reactor.register_timer(self._update_event, now)
    def _handle_shutdown(self):
        self.is_shutdown = True
    # Sending
    def _next_transfer_id(self, key):
        tid = self.transfer_ids.get(key, 0)
        self.transfer_ids[key] = (tid + 1) & cyphal_can.TRANSFER_ID_MASK
        return tid
    def _send_transfer(self, can_id, payload):
        tid = self._next_transfer_id(can_id)
        for frame in cyphal_can.make_frames(payload, tid):
            self.port.send(can_id, frame)
        return tid
    def _send_message(self, subject, payload):
        can_id = cyphal_can.message_id(cyphal_can.PRIORITY_NOMINAL, subject,
                                       self.node_id)
        return self._send_transfer(can_id, payload)
    def _send_request(self, service, node, payload):
        can_id = cyphal_can.service_id(cyphal_can.PRIORITY_NOMINAL, service,
                                       True, node.node_id, self.node_id)
        return self._send_transfer(can_id, payload)
    # Receiving
    def _handle_frame_bg(self, time, can_id, data):
        # This is called from a background thread
        self.reactor.register_async_callback(
            (lambda e: self._handle_frame(time, can_id, data)))
    def _handle_frame(self, time, can_id, data):
        if self.is_shutdown:
            return
        transfer = self.reassembler.feed(can_id, data, time)
        if transfer is None:
            return
        cid = transfer.can_id
        now = self.reactor.monotonic()
        if cid.is_service:
            if cid.is_request or cid.destination != self.node_id:
                return
            node = self.nodes.get(cid.source)
            if node is None:
                return
            if cid.port == cyphal_can.SERVICE_GET_INFO:
                self._handle_info(node, transfer.payload)
            elif cid.port == cyphal_can.SERVICE_EXECUTE_COMMAND:
                self._handle_command_response(node, transfer.payload)
            elif cid.port == SERVICE_CONFIG:
                self._handle_config_response(node, transfer.transfer_id)
            return
        if cid.anonymous:
            if cid.port == cyphal_can.SUBJECT_PNP_ALLOCATION:
                self._handle_allocation_request(transfer.payload)
            return
        node = self.nodes.get(cid.source)
        if node is None:
            if (cid.port != cyphal_can.SUBJECT_HEARTBEAT
                or cid.source == self.node_id):
                self.unknown_frames += 1
                return
            # A node that got its id before Klipper was restarted (the
            # micro-controller and the bus stay up through that)
            node = self.nodes[cid.source] = RemoteNode(cid.source, None)
            logging.info("%s: node %d is on the bus already", self.name,
                         node.node_id)
        if cid.port == cyphal_can.SUBJECT_HEARTBEAT:
            self._handle_heartbeat(node, transfer.payload, now)
        elif cid.port == SUBJECT_STATUS:
            self._note_sensor(node)
            self.status = cyphal_can.tos_decode_status(transfer.payload)
            self.status_time = now
        elif cid.port == SUBJECT_DATA[self.channel]:
            if node is self.sensor:
                self._handle_data(transfer.payload, time, len(data))
    def _handle_allocation_request(self, payload):
        wanted, unique_id = cyphal_can.decode_allocation(payload)
        node = None
        for n in self.nodes.values():
            if n.unique_id == unique_id:
                node = n
        if node is None:
            free = [i for i in range(1, cyphal_can.NODE_ID_MAX + 1)
                    if i != self.node_id and i not in self.nodes]
            if not free:
                logging.info("%s: no node id left for a new node", self.name)
                return
            node = self.nodes[free[0]] = RemoteNode(free[0], unique_id)
            logging.info("%s: node %s gets id %d", self.name,
                         "".join(["%02x" % (b,) for b in
                                  bytearray(unique_id)]), node.node_id)
        else:
            # The node started over (its application asks again after
            # its bootloader did) - what was known about it is stale
            self._forget_heartbeat(node)
        self._send_message(cyphal_can.SUBJECT_PNP_ALLOCATION,
                           cyphal_can.encode_allocation(node.node_id,
                                                        unique_id))
    def _forget_heartbeat(self, node):
        node.heartbeat = None
        node.start_sent = False
        if node is self.sensor:
            self._note_sensor_restart()
    def _note_sensor_restart(self):
        self.acked_config = self.config_request = None
        self.status = None
        self.stream_sequence = None
        if self.capture is not None:
            self.capture.lost = True
    def _note_sensor(self, node):
        if node.is_sensor:
            return
        node.is_sensor = True
        if self.sensor is None or not self.sensor.is_alive():
            if self.sensor is not None:
                # (it came back under another id)
                self.sensor.is_sensor = False
                self._note_sensor_restart()
            self.sensor = node
            logging.info("%s: the sensor is node %d", self.name,
                         node.node_id)
    def _handle_heartbeat(self, node, payload, now):
        heartbeat = cyphal_can.decode_heartbeat(payload)
        prev = node.heartbeat
        if (prev is not None
            and (heartbeat['uptime'] < prev['uptime']
                 or (heartbeat['mode'] == cyphal_can.MODE_SOFTWARE_UPDATE)
                 != (prev['mode'] == cyphal_can.MODE_SOFTWARE_UPDATE))):
            self._forget_heartbeat(node)
        node.heartbeat = heartbeat
        node.heartbeat_time = now
        if not node.in_bootloader():
            node.no_application = False
    def _handle_info(self, node, payload):
        info = cyphal_can.decode_get_info_response(payload)
        if node.name != info['name']:
            logging.info("%s: node %d is '%s'", self.name, node.node_id,
                         info['name'])
        node.name = info['name']
        if node.unique_id is None:
            node.unique_id = info['unique_id']
        if node.name == SENSOR_NAME:
            self._note_sensor(node)
    def _handle_command_response(self, node, payload):
        status, output = cyphal_can.decode_execute_command_response(payload)
        if status != cyphal_can.COMMAND_STATUS_SUCCESS:
            logging.info("%s: node %d refused a command (status %d)",
                         self.name, node.node_id, status)
            return
        if node.in_bootloader():
            node.start_sent = True
    def _handle_config_response(self, node, transfer_id):
        request = self.config_request
        if node is not self.sensor or request is None:
            return
        if request[0] == transfer_id:
            self.acked_config = request[1]
            self.config_request = None
    def _handle_data(self, payload, time, size):
        sequence, pace, samples = cyphal_can.tos_decode_data(payload)
        period = cyphal_can.tos_sample_period(pace)
        samples = [s & SAMPLE_MASK for s in samples]
        prev = self.stream_sequence
        self.stream_sequence = sequence
        self.stream_frames += 1
        if period:
            self.last_period = period
        gap = prev is not None and sequence != ((prev + 1) & 0xff)
        if gap:
            self.stream_gaps += 1
        capture = self.capture
        if capture is not None:
            if gap and capture.frames:
                capture.lost = True
            capture.add_frame(time, size, period, samples)
    # Regular work
    def _update_node(self, node, now):
        if not node.is_alive():
            return
        if now > node.heartbeat_time + OFFLINE_TIME:
            logging.info("%s: node %d went silent", self.name, node.node_id)
            self._forget_heartbeat(node)
            return
        if node.name is None and node.info_tries < INFO_TRIES:
            if now > node.info_time + COMMAND_TIME:
                node.info_time = now
                node.info_tries += 1
                self._send_request(cyphal_can.SERVICE_GET_INFO, node, b'')
        if not node.in_bootloader():
            return
        # A bootloader starts the application by itself, unless it was
        # disturbed while it waited (or if there is nothing to start)
        health = node.heartbeat['health']
        if health == cyphal_can.HEALTH_WARNING:
            if not node.no_application:
                logging.info("%s: node %d has no firmware to start",
                             self.name, node.node_id)
            node.no_application = True
        elif health == cyphal_can.HEALTH_ADVISORY:
            if now > node.command_time + COMMAND_TIME:
                node.command_time = now
                if node.start_sent:
                    # It was told to before, and it is still there
                    node.no_application = True
                self._send_request(
                    cyphal_can.SERVICE_EXECUTE_COMMAND, node,
                    cyphal_can.encode_execute_command(
                        cyphal_can.COMMAND_START_APPLICATION))
    def _update_config(self, now):
        sensor = self.sensor
        if sensor is None or not sensor.is_alive() or sensor.in_bootloader():
            return
        wanted = self.wanted_config
        if wanted is None:
            # The sensor waits for a first configuration
            wanted = self.wanted_config = (False, False)
        if wanted == self.acked_config:
            return
        if now < self.config_time + CONFIG_TIME:
            return
        self.config_time = now
        tid = self._send_request(SERVICE_CONFIG, sensor,
                                 cyphal_can.tos_encode_config(*wanted))
        self.config_request = (tid, wanted)
    def _update_event(self, eventtime):
        if self.is_shutdown:
            return self.reactor.NEVER
        if eventtime >= self.heartbeat_time + HEARTBEAT_TIME:
            self.heartbeat_time = eventtime
            self._send_message(
                cyphal_can.SUBJECT_HEARTBEAT,
                cyphal_can.encode_heartbeat(int(eventtime - self.start_time)))
        for node in list(self.nodes.values()):
            self._update_node(node, eventtime)
        self._update_config(eventtime)
        return eventtime + UPDATE_TIME
    # Interface for the code that measures
    def get_state(self):
        sensor = self.sensor
        if sensor is None or not sensor.is_alive():
            waiting = [n for n in self.nodes.values() if n.in_bootloader()]
            if [n for n in waiting if n.no_application]:
                return "no_firmware"
            if waiting:
                return "bootloader"
            return "offline"
        if sensor.in_bootloader():
            if sensor.no_application:
                return "no_firmware"
            return "bootloader"
        if self.acked_config is None:
            return "starting"
        return "ready"
    def _state_error(self):
        state = self.get_state()
        if state == "no_firmware":
            return ("The tool offset sensor has no (valid) firmware. It can"
                    " only be installed by Prusa's printer firmware.")
        if state == "offline":
            return ("The tool offset sensor does not answer. Check that it"
                    " is connected.")
        return "The tool offset sensor is not ready (%s)" % (state,)
    def _wait(self, condition, timeout):
        end = self.reactor.monotonic() + timeout
        while not condition():
            if self.is_shutdown or self.reactor.monotonic() > end:
                return False
            self.reactor.pause(self.reactor.monotonic() + 0.02)
        return True
    def wait_ready(self, timeout=5.):
        if not self._wait((lambda: self.get_state() == "ready"), timeout):
            raise self.printer.command_error(self._state_error())
    # Have the sensor measure - returns once samples arrive
    def start(self, timeout=3.):
        self.wait_ready()
        wanted = (self.channel == 0, self.channel == 1)
        self.stream_sequence = None
        frames = self.stream_frames
        self.wanted_config = wanted
        if not self._wait((lambda: self.acked_config == wanted
                           and self.stream_frames > frames), timeout):
            self.wanted_config = (False, False)
            raise self.printer.command_error(
                "The tool offset sensor does not send any samples%s"
                % (self._describe_trouble(),))
    def stop(self, timeout=1.):
        wanted = self.wanted_config = (False, False)
        self.capture = None
        self._wait((lambda: self.acked_config == wanted
                    or self.get_state() != "ready"), timeout)
    def is_started(self):
        return (self.wanted_config is not None and True in self.wanted_config
                and self.acked_config == self.wanted_config)
    def start_capture(self):
        self.capture = Capture(self.port.bitrate)
        self.capture.last_period = self.last_period
    # Wait for the samples up to a print time
    def wait_capture(self, print_time, timeout=2.):
        capture = self.capture
        def arrived():
            return (capture is not self.capture or capture.lost
                    or capture.get_last_time() >= print_time)
        est_print_time = self.mcu.estimated_print_time(
            self.reactor.monotonic())
        self._wait(arrived, max(0., print_time - est_print_time) + timeout)
    # Returns (samples, time between samples, print time of the first
    # sample) - raises an error if samples were lost
    def finish_capture(self):
        capture = self.capture
        self.capture = None
        if capture is None:
            raise self.printer.command_error(
                "The tool offset sensor was stopped")
        if capture.lost or not self.is_started():
            raise self.printer.command_error(
                "Samples of the tool offset sensor were lost%s"
                % (self._describe_trouble(),))
        if not capture.frames:
            # (none before wait_capture() gave up)
            raise self.printer.command_error(
                "The tool offset sensor sent no samples%s"
                % (self._describe_trouble(),))
        return capture.get_samples()
    def _describe_trouble(self):
        status = self.status
        if status is None:
            return ""
        trouble = describe_bits(status['faults'], SHARED_FAULTS)
        trouble += describe_bits(status['sensor_errors'], SENSOR_ERRORS)
        if status['sensor_fault']:
            trouble.append("no_converter")
        if not trouble:
            return ""
        return " (it reports: %s)" % (", ".join(trouble),)
    def get_status(self, eventtime):
        sensor = self.sensor
        status = self.status or {}
        res = {'state': self.get_state(),
               'node_id': None if sensor is None else sensor.node_id,
               'measuring': self.is_started(),
               'sample_period': self.last_period,
               'faults': describe_bits(status.get('faults', 0),
                                       SHARED_FAULTS),
               'sensor_errors': describe_bits(status.get('sensor_errors', 0),
                                              SENSOR_ERRORS)}
        return res
    cmd_TOOL_OFFSET_SENSOR_STATUS_help = (
        "Report the state of the tool offset sensor and of its CAN bus")
    def cmd_TOOL_OFFSET_SENSOR_STATUS(self, gcmd):
        lines = ["Tool offset sensor: %s" % (self.get_state(),)]
        for node in sorted(self.nodes.values(), key=lambda n: n.node_id):
            if node.heartbeat is None:
                state = "silent"
            else:
                hb = node.heartbeat
                state = "%s, health %s, up %ds" % (
                    cyphal_can.MODES.get(hb['mode'], hb['mode']),
                    cyphal_can.HEALTHS[hb['health']], hb['uptime'])
            lines.append("node %d%s: %s (%s)" % (
                node.node_id, " (the sensor)" if node is self.sensor else "",
                node.name or "name not known", state))
        if not self.nodes:
            lines.append("no node asked for an id")
        status = self.status
        if status is not None:
            lines.append("sensor status: channels %s%s, faults: %s,"
                         " errors: %s" % (
                             "0" if status['ch0_active'] else "-",
                             "1" if status['ch1_active'] else "-",
                             ", ".join(describe_bits(status['faults'],
                                                     SHARED_FAULTS))
                             or "none",
                             ", ".join(
                                 describe_bits(status['sensor_errors'],
                                               SENSOR_ERRORS)
                                 + (["no_converter"]
                                    if status['sensor_fault'] else []))
                             or "none"))
        lines.append("stream: %d frames, %d gaps, sample period %dus" % (
            self.stream_frames, self.stream_gaps, self.last_period * 1e6))
        if not self.mcu.is_fileoutput():
            port = self.port.query_status()
            lines.append(
                "bus: %s, %d frames lost on receive, %d not sent, error"
                " counters %d/%d" % (
                    port['bus_state'], port['rx_lost'], port['tx_dropped'],
                    port['tx_errors'], port['rx_errors']))
        gcmd.respond_info("\n".join(lines))

def load_config(config):
    return ToolOffsetSensor(config)
