# A simulated tool offset sensor on the CAN FD port of the Klipper "linux
# process" micro-controller (src/linux/canfd_port.c)
#
# It behaves like the Cyphal node of Prusa's sensor as its sources
# describe it: a bootloader that asks for a node id and then either
# starts the application by itself, waits to be told to, or has none;
# and an application that asks for a node id again, publishes a
# heartbeat and a status, serves the "Config" service and streams the
# samples of its inductance converter while a channel is enabled.
#
# What the coil measures comes from a function of the test (see
# machine_sim.py for one that follows the nozzle).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, os, pty, random, select, struct, sys, threading
import time, tty

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(
    os.path.join(TEST_DIR, "..", "..", "..", "klippy", "extras")))
import cyphal_can as cy

SAMPLE_PERIOD_US = 3277
SAMPLES_PER_FRAME = 28
# The sensor has not measured its sample period for the first samples
PERIOD_UNKNOWN_SAMPLES = 63
HEARTBEAT_PERIOD = 1.0
STATUS_PERIOD = 0.25
MASTER_TIMEOUT = 3.0
BOOT_DELAY = 1.0
FAULT_HEARTBEAT_MISSING = 1 << 30
COMMAND_BAD_COMMAND = 3
COMMAND_FAILURE = 1

class SensorSim:
    # boot: "auto" (the bootloader starts the application after a
    # moment), "wait" (it waits to be told to), "none" (there is no
    # application) or "app" (no bootloader at all)
    # clock_lag: how far the clock that samples are taken by is behind
    # time.monotonic() (seconds) - see machine_sim.py
    # signal: what the coil sees now, called with the time and with how
    # long ago the sample was due (a simulation is no real-time system)
    def __init__(self, link_path, signal=None, boot="auto", seed=1,
                 clock_lag=None):
        self.master_fd, slave_fd = pty.openpty()
        tty.setraw(slave_fd)
        self.slave_fd = slave_fd
        if os.path.lexists(link_path):
            os.unlink(link_path)
        os.symlink(os.ttyname(slave_fd), link_path)
        self.signal = signal or (lambda now, late: 0x400000)
        self.clock_lag = clock_lag or (lambda: 0.)
        self.boot = boot
        self.rnd = random.Random(seed)
        self.unique_id = bytes(bytearray(
            [self.rnd.randrange(256) for i in range(12)])) + b'\0' * 4
        # The clock of the sensor is off (it measures its sample period
        # with it), and its samples are late
        self.clock_scale = 1.008
        self.delay_samples = 5
        self.frequency_field = False
        self.delay_line = collections.deque()
        self.reassembler = cy.Reassembler()
        self.rx_buf = b''
        self.running = False
        self.thread = None
        self.lock = threading.Lock()
        # Test knobs
        self.silent = False             # unplugged
        self.drop_data_frames = 0       # lose this many frames of samples
        self.sensor_errors = 0
        # ... a process that is kept waiting: every stall_period seconds
        # the sensor does nothing for stall_time
        self.stall_period = self.stall_time = 0.
        self.next_stall = 0.
        # Test observations
        self.config_log = []
        self.app_starts = 0
        self.frames_sent = 0
        self.master_heartbeats = 0
        self.allocations = 0
        self.commands = []
        self.max_sample_delay = 0.
        self._power_on(time.monotonic())
    def _power_on(self, now):
        self.in_app = self.boot == "app"
        self._start_node(now)
        self.boot_cancelled = self.boot == "wait"
    def _start_node(self, now):
        self.node_id = None
        self.start_time = now
        self.next_pnp = now + 0.05
        self.next_heartbeat = self.next_status = now
        self.boot_time = None
        self.transfer_ids = {}
        self.first_config = False
        self.channels = (False, False)
        self.faults = 0
        self.master_id = None
        self.master_time = now
        self.sample_buf = []
        self.sequence = 0
        self.sample_count = 0
        self.next_sample = None
        self.reassembler.reset()
        if self.in_app:
            self.app_starts += 1
    def reset(self):
        # The sensor resets itself (as after failures of its converter)
        with self.lock:
            self._power_on(time.monotonic())
    # Frames
    def _send_frame(self, can_id, data):
        if self.silent:
            return
        os.write(self.master_fd, struct.pack("<IB", can_id, len(data)) + data)
    def _send_transfer(self, can_id, payload, transfer_id=None):
        if transfer_id is None:
            transfer_id = self.transfer_ids.get(can_id, 0)
            self.transfer_ids[can_id] = (transfer_id + 1) & 31
        for frame in cy.make_frames(payload, transfer_id):
            self._send_frame(can_id, frame)
    def _send_message(self, subject, payload, priority=cy.PRIORITY_NOMINAL):
        self._send_transfer(cy.message_id(priority, subject, self.node_id),
                            payload)
    def _respond(self, transfer, payload):
        cid = transfer.can_id
        self._send_transfer(
            cy.service_id(cid.priority, cid.port, False, cid.source,
                          self.node_id), payload, transfer.transfer_id)
    # Requests
    def _handle_transfer(self, transfer, now):
        cid = transfer.can_id
        if not cid.is_service:
            if cid.anonymous:
                return
            if cid.port == cy.SUBJECT_PNP_ALLOCATION and self.node_id is None:
                node_id, unique_id = cy.decode_allocation(transfer.payload)
                if unique_id == self.unique_id and node_id <= cy.NODE_ID_MAX:
                    self.node_id = node_id
                    self.allocations += 1
                    self.master_id = cid.source
                    self.master_time = now
                    self.next_heartbeat = self.next_status = now
                    self.boot_time = now + BOOT_DELAY
            elif cid.port == cy.SUBJECT_HEARTBEAT:
                self.master_heartbeats += 1
                if cid.source == self.master_id:
                    self.master_time = now
            return
        if (self.node_id is None or not cid.is_request
            or cid.destination != self.node_id):
            return
        if cid.port == cy.SERVICE_GET_INFO:
            if not self.in_app:
                self.boot_cancelled = True
            self._respond(transfer, cy.encode_get_info_response(
                cy.TOS_NAME.encode(), self.unique_id))
        elif cid.port == cy.SERVICE_EXECUTE_COMMAND:
            command, param = cy.decode_execute_command(transfer.payload)
            self.commands.append(command)
            if command == cy.COMMAND_RESTART:
                self._power_on(now)
            elif self.in_app:
                self._respond(transfer, cy.encode_execute_command_response(
                    COMMAND_BAD_COMMAND))
            elif command == cy.COMMAND_START_APPLICATION:
                ok = self.boot != "none"
                self._respond(transfer, cy.encode_execute_command_response(
                    cy.COMMAND_STATUS_SUCCESS if ok else COMMAND_FAILURE))
                if ok:
                    self.in_app = True
                    self._start_node(now)
            else:
                self.boot_cancelled = True
                self._respond(transfer, cy.encode_execute_command_response(
                    COMMAND_BAD_COMMAND))
        elif cid.port == cy.TOS_SERVICE_CONFIG and self.in_app:
            channels = cy.tos_decode_config(transfer.payload)
            self.config_log.append(channels)
            self.master_id = cid.source
            if channels != self.channels:
                self._flush_samples()
                self.channels = channels
                self.sequence = self.sample_count = 0
                self.next_sample = None
                if True in channels:
                    self.next_sample = now - self.clock_lag()
            self.first_config = True
            self._respond(transfer, b'')
    # Samples
    def _flush_samples(self):
        if not self.sample_buf:
            return
        # What the sensor finds its pace to be: a period, or (with a
        # later firmware) a frequency
        pace = SAMPLE_PERIOD_US
        if self.frequency_field:
            pace = int(256e6 / SAMPLE_PERIOD_US + .5)
        if self.sample_count <= PERIOD_UNKNOWN_SAMPLES:
            pace = 0
        payload = cy.tos_encode_data(self.sequence, pace, self.sample_buf)
        self.sequence = (self.sequence + 1) & 0xff
        self.sample_buf = []
        if self.drop_data_frames:
            self.drop_data_frames -= 1
            return
        self.frames_sent += 1
        channel = 1 if self.channels[1] else 0
        self._send_message(cy.TOS_SUBJECT_DATA[channel], payload)
    def _take_sample(self, now, late):
        self.delay_line.append(int(self.signal(now, late)) & 0x0fffffff)
        while len(self.delay_line) > self.delay_samples + 1:
            self.delay_line.popleft()
        value = self.delay_line[0]
        buf = self.sample_buf
        if buf and (len(buf) >= SAMPLES_PER_FRAME
                    or abs(value - buf[-1]) > 32767):
            self._flush_samples()
        self.sample_buf.append(value)
        self.sample_count += 1
    # Regular work
    def _update(self, now):
        if self.node_id is None:
            if now >= self.next_pnp:
                self.next_pnp = now + 0.2 + 0.8 * self.rnd.random()
                payload = cy.encode_allocation(2, self.unique_id)
                self._send_transfer(cy.anonymous_message_id(
                    cy.PRIORITY_SLOW, cy.SUBJECT_PNP_ALLOCATION, payload),
                    payload)
            return
        uptime = int(now - self.start_time)
        if not self.in_app:
            if (self.boot == "auto" and not self.boot_cancelled
                and now >= self.boot_time):
                self.in_app = True
                self._start_node(now)
                return
            if now >= self.next_heartbeat:
                self.next_heartbeat = now + HEARTBEAT_PERIOD
                health = cy.HEALTH_NOMINAL
                if self.boot == "none":
                    health = cy.HEALTH_WARNING
                elif self.boot_cancelled:
                    health = cy.HEALTH_ADVISORY
                self._send_message(cy.SUBJECT_HEARTBEAT, cy.encode_heartbeat(
                    uptime, health, cy.MODE_SOFTWARE_UPDATE))
            return
        if self.first_config and now > self.master_time + MASTER_TIMEOUT:
            self.faults |= FAULT_HEARTBEAT_MISSING
        if now >= self.next_heartbeat:
            self.next_heartbeat = now + HEARTBEAT_PERIOD
            self._send_message(cy.SUBJECT_HEARTBEAT, cy.encode_heartbeat(
                uptime,
                cy.HEALTH_WARNING if self.faults else cy.HEALTH_NOMINAL,
                cy.MODE_OPERATIONAL if self.first_config
                else cy.MODE_INITIALIZATION))
        if now >= self.next_status:
            self.next_status = now + STATUS_PERIOD
            measuring = self.next_sample is not None
            self._send_message(cy.TOS_SUBJECT_STATUS, cy.tos_encode_status(
                self.faults, False, measuring and self.channels[0],
                measuring and self.channels[1], False, self.sensor_errors))
        sample_now = now - self.clock_lag()
        while (self.next_sample is not None
               and sample_now >= self.next_sample):
            late = sample_now - self.next_sample
            self.max_sample_delay = max(self.max_sample_delay, late)
            self._take_sample(now, late)
            self.next_sample += SAMPLE_PERIOD_US * 1e-6 * self.clock_scale
    def _next_time(self, now):
        if self.node_id is None:
            return self.next_pnp
        times = [self.next_heartbeat]
        if self.in_app:
            times.append(self.next_status)
            if self.next_sample is not None:
                times.append(self.next_sample + self.clock_lag())
        elif self.boot_time is not None:
            times.append(max(self.boot_time, now + 0.001))
        return min(times)
    def _handle_input(self, now):
        self.rx_buf += os.read(self.master_fd, 4096)
        while len(self.rx_buf) >= 5:
            can_id, size = struct.unpack("<IB", self.rx_buf[:5])
            if len(self.rx_buf) < 5 + size:
                break
            data = self.rx_buf[5:5 + size]
            self.rx_buf = self.rx_buf[5 + size:]
            if self.silent:
                continue
            transfer = self.reassembler.feed(can_id, data)
            if transfer is not None:
                self._handle_transfer(transfer, now)
    def _run(self):
        fd = self.master_fd
        while self.running:
            now = time.monotonic()
            with self.lock:
                delay = self._next_time(now) - now
            delay = max(0., min(delay, 0.02))
            ready = select.select([fd], [], [], delay)[0]
            now = time.monotonic()
            with self.lock:
                if ready:
                    self._handle_input(now)
                self._update(now)
            if self.stall_period and now >= self.next_stall:
                self.next_stall = now + self.stall_period
                time.sleep(self.stall_time)
    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
    def stop(self):
        self.running = False
        if self.thread is not None:
            self.thread.join()
