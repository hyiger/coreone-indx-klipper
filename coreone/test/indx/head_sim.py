#!/usr/bin/env python3
# Simulator of a Prusa INDX tool head on the RS-485 "puppy" bus
#
# It answers on a pseudo-tty the way the head does: first as the puppy
# bootloader and, once told to start its firmware, as the Modbus RTU
# slave of the head firmware (status and config registers, and the fifo
# with load cell samples).  It exists to exercise the real Klipper
# micro-controller and host code without hardware - see run_sim_test.py.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, hashlib, math, os, pty, random, select, struct, threading
import time, tty

BL_PROTOCOL_VERSION = 0x0302
BL_DEFAULT_ADDRESS = 0x00
HARDWARE_TYPE = 45
APP_ADDRESS = 0x22

STATUS_ADDRESS, STATUS_REGS = 0x8060, 26
CONFIG_ADDRESS, CONFIG_REGS = 0xE000, 13
FIFO_MAX_REGS = 31
LOADCELL_PERIOD_US = 1e6 / 366.
LOADCELL_QUEUE = 32
ACCEL_PERIOD_US = 625.
ACCEL_QUEUE = 128
ACCEL_BUFFER_OVERFLOW = 1 << 30
# What the accelerometer reads when the head is at rest: its y points
# down, and 2g is the full scale of 16 bits
ACCEL_1G = 16384
ACCEL_REST = (0, -ACCEL_1G, 0)
MAX_TARGET = 300
HEATER_POWER = 60.
# The head fades from one temperature compensation to the next
COMPENSATION_FADE_TIME = 6.

FAULT_NOZZLE_MAX_TEMP = 1 << 3
FAULT_WATCHDOG_RESET = 1 << 8
WATCHDOG_TIME = 0.95
# How often it is checked that this process is not kept waiting, and the
# wait that is counted (10 requests without an answer take some 0.1s)
STALL_PROBE_TIME = 0.002
STALL_NOTED_TIME = 0.050
FAULT_PIN_RESET = 1 << 9
FAULT_POWER_RESET = 1 << 10

def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc

def add_crc(frame):
    crc = crc16(frame)
    return bytes(frame) + bytes([crc & 0xff, crc >> 8])

class HeadSim:
    loadcell_capacity = LOADCELL_QUEUE

    def __init__(self, link_path, clock_offset_us=0, clock_drift=200e-6):
        self.lock = threading.RLock()
        self.master_fd, slave_fd = pty.openpty()
        tty.setraw(slave_fd)
        self.slave_fd = slave_fd
        if os.path.lexists(link_path):
            os.unlink(link_path)
        os.symlink(os.ttyname(slave_fd), link_path)
        # The head has a clock of its own
        self.clock_offset_us = clock_offset_us
        self.clock_scale = 1. + clock_drift
        self.start_time = time.monotonic()
        # Firmware image (only its hash matters)
        self.firmware = bytes(random.Random(1).getrandbits(8)
                              for i in range(4096))
        # Test controls
        self.silent = False
        self.drop_responses = 0
        self.drop_function = None   # lose one response to this function
        self.fail_function = None   # lose all requests of this function
        self.sticky_faults = 0      # faults that can not be cleared
        self.corrupt_responses = 0
        self.loadcell_stalled = False
        # What the load cell reads (ADC counts; see force_counts), what
        # it read before that, and when it changed (time.monotonic())
        self._force_counts = self._last_force_counts = 0
        self._force_time = 0.
        self.sample_time = None
        self.force_func = None      # what presses on the nozzle (counts)
        # ... and what did at a time (time.monotonic()) that is given:
        # for a force that is to be right to the millisecond
        self.force_at_func = None
        # What the accelerometer reads (16 bits per axis of the chip) at
        # a time of time.monotonic(), and how far its clock is off
        self.accel_func = lambda t: ACCEL_REST
        self.accel_rate_scale = 1.013
        self.accel_queue_size = ACCEL_QUEUE
        self.nozzle = True
        # (as with one that is stuck half way: the head can't tell)
        self.nozzle_unknown = False
        self.ambient = 25.
        self.feedrate = 0.          # filament through the nozzle (mm/s)
        self.heat_capacity = 6.1    # ... and the heat it takes (J/K/m)
        self.stuck_temp = None      # a reading that left the nozzle alone
        self.heater_efficiency = 1. # (a heater that is weak has less)
        self.heater_current_ma = 2100   # ... of the coil at full power
        self.heatbreak_fan_stalled = False
        self.print_fan_stalled = False
        # Test observations
        self.requests = {'status': 0, 'config': 0, 'fifo': 0, 'bootloader': 0}
        self.config_log = []
        self.app_starts = 0
        self.watchdog_resets = 0
        self.last_frame_time = time.monotonic()
        self.samples_made = 0
        self.samples_dropped = 0
        self.merged_requests = 0
        # What came over the bus last and what the head did (but for the
        # reads of the fifo, of which there are 500 a second): for the
        # report of a test that failed (see trace_lines())
        self.trace = collections.deque(maxlen=160)
        # The longest time between two reads of the fifo (the master
        # reads it every 2ms; the tests reset this)
        self.last_fifo_time = None
        self.last_fifo_gap = self.max_fifo_gap = 0.
        # The longest time this process was kept waiting, and how often
        # it was for long
        self.max_stall, self.stalls = 0., 0
        self.faults = FAULT_POWER_RESET
        # A board that switches the power of the head and shares its bus
        # (see extension_sim.py) - without one the head is always powered
        self.extension = None
        self.powered = True
        self.thread = None
        self.running = False
        self._power_on()
    def _power_on(self):
        self.mode = "bootloader"
        self.bl_address = BL_DEFAULT_ADDRESS
        self.bl_salt = None
        self.bl_fingerprint_time = None
        self.late_answer = None     # (when, what)
        self.app_start_time = None
        self.config = bytearray(CONFIG_REGS * 2)
        self.target = self.fan_pwm = 0
        self.selftest = False
        self.nozzle_token = 0
        self.nozzle_token_time = 0.
        self.loadcell_enabled = False
        self.loadcell_queue = []
        self.loadcell_next_us = None
        self.accel_enabled = False
        self.accel_queue = []
        self.accel_next_us = None
        self.accel_overflow = False
        self.accel_overflow_gap = 0.
        self.accel_made = self.accel_counter = 0
        # For how long the fifo had not been read at each gap that was
        # marked in the samples of the accelerometer (the tests reset
        # this)
        self.accel_gaps = []
        self.heater_pwm = 0
        self.energy_uj = 0.
        self.temp = self.ambient
        self.compensation = self.target_compensation = 0.
        self.last_thermal_time = time.monotonic()
        self.last_reading = None
        self.last_reading_time = 0.
    # Test controls
    def reset(self, fault=FAULT_PIN_RESET):
        with self.lock:
            faults = self.faults | fault
            self._power_on()
            self.faults = faults
            self.trace.append((time.monotonic(), "reset", "fault 0x%x"
                               % (fault,), ""))
    # The last of what the head saw, a line each, with the time in
    # seconds before "now"
    def trace_lines(self, now=None):
        if now is None:
            now = time.monotonic()
        with self.lock:
            return ["%9.3f %-10s %-22s %s" % (when - now, mode, what, result)
                    for when, mode, what, result in self.trace]
    def thermal_fault(self):
        # The head turns its heater off and resets itself
        self.reset(FAULT_NOZZLE_MAX_TEMP)
    def last_config(self):
        with self.lock:
            return dict(self.config_log[-1][1]) if self.config_log else None
    # Head clock
    def clock_us(self, now=None):
        if now is None:
            now = time.monotonic()
        return int((now - self.start_time) * 1e6 * self.clock_scale
                   + self.clock_offset_us)
    # Thermal model: a nozzle as klippy/extras/indx_hotend_model.py
    # expects one (induction heating, losses to the air, the print fan
    # and the filament), regulated on the compensated reading
    def reading(self):
        return self.temp if self.stuck_temp is None else self.stuck_temp
    def _update_thermal(self, now):
        total = now - self.last_thermal_time
        self.last_thermal_time = now
        while total > 0.:
            dt = min(total, 0.020)
            total -= dt
            fade = math.exp(-dt / COMPENSATION_FADE_TIME)
            self.compensation = (self.compensation * fade
                                 + self.target_compensation * (1. - fade))
            pwm = 0
            if self.mode == "app" and self.target > 0:
                error = self.target - (self.reading() - self.compensation)
                pwm = int(max(0., min(255., error * 100.)))
            self.heater_pwm = pwm
            power = HEATER_POWER * pwm / 255.
            self.energy_uj += power * dt * 1e6
            power *= self.heater_efficiency
            conductivity = (1. / 30. + math.sqrt(self.fan_pwm / 255.) / 145.
                            + self.heat_capacity * self.feedrate * 0.001)
            self.temp += ((power * 0.94 - conductivity
                           * (self.temp - self.ambient)) / 1.68 * dt)
    # The force on the load cell.  Samples are only made when the fifo
    # is read: one that was due before the force changed has the force
    # of that time.
    @property
    def force_counts(self):
        return self._force_counts
    @force_counts.setter
    def force_counts(self, value):
        self._last_force_counts = self._force_counts
        self._force_time = time.monotonic()
        self._force_counts = value
    # Load cell sampling
    def _update_loadcell(self, now_us):
        force_us = self.clock_us(self._force_time)
        if self.loadcell_next_us is None:
            self.loadcell_next_us = now_us
        while self.loadcell_next_us <= now_us:
            sample_us = self.loadcell_next_us
            self.loadcell_next_us += LOADCELL_PERIOD_US
            if self.loadcell_stalled:
                continue
            self.samples_made += 1
            if len(self.loadcell_queue) >= self.loadcell_capacity:
                self.samples_dropped += 1
                continue
            force = self._force_counts
            if sample_us < force_us:
                force = self._last_force_counts
            # (when the sample was due, time.monotonic(): it is made
            # now, for force_func)
            self.sample_time = (self.start_time
                                + (sample_us - self.clock_offset_us)
                                / (1e6 * self.clock_scale))
            if self.force_func is not None:
                force += self.force_func()
            if self.force_at_func is not None:
                force += self.force_at_func(self.sample_time)
            raw = int(force + random.gauss(0., 20.))
            self.loadcell_queue.append((int(sample_us) & 0xffffffff, raw))

    # Accelerometer sampling.  (The real head samples all the time and
    # throws away what it is not asked for.)
    def _update_accel(self, now_us):
        if not self.accel_enabled:
            return
        if self.accel_next_us is None:
            self.accel_next_us = now_us
        period_us = ACCEL_PERIOD_US / self.accel_rate_scale
        while self.accel_next_us <= now_us:
            sample_us = self.accel_next_us
            self.accel_next_us += period_us
            self.accel_made += 1
            if len(self.accel_queue) >= self.accel_queue_size:
                if not self.accel_overflow:
                    self.accel_overflow_gap = self.last_fifo_gap
                self.accel_overflow = True
                continue
            when = self.start_time + ((sample_us - self.clock_offset_us)
                                      * 1e-6 / self.clock_scale)
            x, y, z = [max(-0x8000, min(0x7fff, int(round(v))))
                       for v in self.accel_func(when)]
            sample = (((x & 0xffc0) >> 6) | ((y & 0xffc0) << 4)
                      | ((z & 0xffc0) << 14))
            if self.accel_overflow:
                sample |= ACCEL_BUFFER_OVERFLOW
                self.accel_overflow = False
                self.accel_gaps.append(self.accel_overflow_gap)
            self.accel_queue.append(sample)

    # Bootloader
    def _bl_reply(self, status, data=b''):
        return add_crc(bytes([self.bl_address, status, len(data)]) + data)
    def _handle_bootloader(self, frame, now):
        addr, cmd, data = frame[0], frame[1], frame[2:-2]
        if cmd == 0x01 and addr == BL_DEFAULT_ADDRESS:
            # Address assignment is not answered
            if self.bl_address == BL_DEFAULT_ADDRESS and len(data) == 2:
                self.bl_address = data[0]
            return None
        if addr != self.bl_address or addr == BL_DEFAULT_ADDRESS:
            return None
        if self.bl_salt is not None and now < self.bl_fingerprint_time:
            return None
        self.requests['bootloader'] += 1
        if cmd == 0x00:
            return self._bl_reply(0, struct.pack(">H", BL_PROTOCOL_VERSION))
        if cmd == 0x03:
            return self._bl_reply(0, struct.pack(
                ">BHII", HARDWARE_TYPE, 7, 0x00030003, len(self.firmware)))
        if cmd == 0x0f and len(data) == 4:
            # The bootloader is busy while it calculates, and answers
            # when it is done
            self.bl_salt = struct.unpack(">I", data)[0]
            self.bl_fingerprint_time = now + 0.6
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
            self.app_start_time = now + 0.030
            self.app_starts += 1
            return self._bl_reply(0, b'\x01')
        return self._bl_reply(2)

    # Head firmware
    def _status_registers(self, now):
        self._update_thermal(now)
        clock = self.clock_us(now) & 0xffffffff
        temps_valid = now > self.app_start_time + 0.3
        raw_c100 = nozzle_c100 = 2500
        rate_c100 = 0
        if temps_valid:
            reading = self.reading()
            raw_c100 = int(reading * 100.)
            nozzle_c100 = raw_c100 - int(self.compensation * 100.)
            if self.last_reading is not None and now > self.last_reading_time:
                rate = ((reading - self.last_reading)
                        / (now - self.last_reading_time))
                rate_c100 = int(max(-100., min(100., rate)) * 100.)
            self.last_reading, self.last_reading_time = reading, now
        nozzle_present = 0
        if (now > self.nozzle_token_time + 0.15
            and not self.nozzle_unknown):
            nozzle_present = 1 if self.nozzle else 2
        # (its speed can be read at full power only)
        fan_full = self.fan_pwm >= 250
        fan_rpm = 0
        if fan_full and not self.print_fan_stalled:
            fan_rpm = self.fan_pwm * 30
        hb_pwm = 0
        if self.target or self.temp > 50. or self.selftest:
            hb_pwm = 255
        hb_rpm = 0 if self.heatbreak_fan_stalled else hb_pwm * 40
        return struct.pack(
            ">HhhhHHHhhhHHHHHHHHHHHHHHhH",
            self.faults, raw_c100, nozzle_c100, rate_c100, self.heater_pwm,
            int(self.energy_uj) & 0xffff, (int(self.energy_uj) >> 16) & 0xffff,
            int(self.ambient * 100.), 38, 41,
            fan_rpm, self.fan_pwm, 3 if self.fan_pwm else 0,
            int(fan_rpm > 0 or not fan_full),
            hb_rpm, hb_pwm, 3 if hb_pwm else 0, int(hb_rpm > 0 or not hb_pwm),
            24100, clock & 0xffff, clock >> 16,
            nozzle_present, self.nozzle_token, int(temps_valid),
            80 if self.nozzle else 0,
            int(self.heater_current_ma * self.heater_pwm / 255.))
    def _apply_config(self, now):
        # The registers arrive high byte first; the head keeps them as
        # little-endian words that overlay its (packed) config struct.
        mem = bytearray(self.config)
        mem[0::2], mem[1::2] = self.config[1::2], self.config[0::2]
        (target, fan, pad, pr, pg, pb, sr, sg, sb, led_delay, led_mode,
         compensation, token, loadcell, accel, clear_faults, selftest
         ) = struct.unpack("<HBB3B3BHBxhHHHHH", mem)
        self._update_thermal(now)
        self.target = min(target, MAX_TARGET)
        self.selftest = bool(selftest)
        self.fan_pwm = fan
        self.target_compensation = compensation * .01
        if token != self.nozzle_token:
            self.nozzle_token = token
            self.nozzle_token_time = now
        if loadcell and not self.loadcell_enabled:
            self.loadcell_queue = []
        self.loadcell_enabled = bool(loadcell)
        if accel and not self.accel_enabled:
            self.accel_queue = []
            self.accel_next_us = None
            self.accel_overflow = False
        self.accel_enabled = bool(accel)
        self.faults = (self.faults & ~clear_faults) | self.sticky_faults
        self.config_log.append((now, {
            'target': target, 'fan': fan, 'led_mode': led_mode,
            'led_color': (pr, pg, pb), 'led_color2': (sr, sg, sb),
            'led_delay': led_delay, 'compensation': compensation,
            'token': token, 'loadcell': loadcell, 'accelerometer': accel,
            'clear_faults': clear_faults, 'selftest': selftest}))
    def _fifo_response(self, now):
        now_us = self.clock_us(now)
        self._update_loadcell(now_us)
        self._update_accel(now_us)
        stream = bytearray()
        limit = FIFO_MAX_REGS * 2
        encoded = True
        while encoded:
            encoded = False
            if len(self.accel_queue) >= 2 and len(stream) + 9 <= limit:
                # Samples of the accelerometer travel in pairs
                stream += struct.pack("<BII", 4, self.accel_queue.pop(0),
                                      self.accel_queue.pop(0))
                self.accel_counter += 2
                encoded = True
            if self.loadcell_queue and len(stream) + 9 <= limit:
                head_us, raw = self.loadcell_queue.pop(0)
                if self.loadcell_enabled:
                    stream += struct.pack("<BIi", 2, head_us, raw)
                encoded = True
            if self.accel_counter >= 100:
                # ... and now and then with the rate that the head measured
                self.accel_counter = 0
                if len(stream) + 5 <= limit:
                    rate = (1e6 / ACCEL_PERIOD_US * self.accel_rate_scale)
                    stream += struct.pack("<Bf", 5, rate)
                    encoded = True
        if len(stream) & 1:
            stream.append(0)
        regs = len(stream) // 2
        data = bytearray(stream)
        data[0::2], data[1::2] = stream[1::2], stream[0::2]
        return struct.pack(">HH", 2 + regs * 2, regs) + bytes(data)
    def _handle_modbus(self, frame, now):
        addr, func = frame[0], frame[1]
        if addr != APP_ADDRESS:
            return None
        def exception(code):
            return add_crc(bytes([addr, func | 0x80, code]))
        if func == 0x04 and len(frame) == 8:
            reg, count = struct.unpack(">HH", frame[2:6])
            self.requests['status'] += 1
            if reg < STATUS_ADDRESS or reg + count > STATUS_ADDRESS + STATUS_REGS:
                return exception(2)
            regs = self._status_registers(now)
            start = (reg - STATUS_ADDRESS) * 2
            return add_crc(bytes([addr, func, count * 2])
                           + regs[start:start + count * 2])
        if func == 0x10 and len(frame) >= 9:
            reg, count, nbytes = struct.unpack(">HHB", frame[2:7])
            self.requests['config'] += 1
            if (reg < CONFIG_ADDRESS or nbytes != count * 2
                or reg + count > CONFIG_ADDRESS + CONFIG_REGS
                or len(frame) != 9 + nbytes):
                return exception(2)
            start = (reg - CONFIG_ADDRESS) * 2
            self.config[start:start + nbytes] = frame[7:7 + nbytes]
            self._apply_config(now)
            return add_crc(frame[:6])
        if func == 0x18 and len(frame) == 6:
            self.requests['fifo'] += 1
            if self.last_fifo_time is not None:
                self.last_fifo_gap = now - self.last_fifo_time
                self.max_fifo_gap = max(self.max_fifo_gap,
                                        self.last_fifo_gap)
            self.last_fifo_time = now
            return add_crc(bytes([addr, func]) + self._fifo_response(now))
        return exception(1)

    # Bus handling
    # A simulation is not a real-time system: when this head is kept
    # waiting for longer than the master waits for an answer, it finds
    # requests in a row.  The master gave up on all but the last of
    # them, which is then the one to answer (and it is counted).
    def _last_request(self, frame):
        for size in (6, 8, 9 + CONFIG_REGS * 2):
            tail = frame[-size:]
            if (len(frame) > size and tail[0] == APP_ADDRESS
                and crc16(tail[:-2]) == tail[-2] | (tail[-1] << 8)):
                return tail
        return frame
    def _handle_frame(self, frame):
        now = time.monotonic()
        with self.lock:
            if self.mode == "starting" and now >= self.app_start_time:
                self.mode = "app"
            if (self.mode == "app" and len(frame) > 6
                and crc16(frame[:-2]) != frame[-2] | (frame[-1] << 8)):
                tail = self._last_request(frame)
                if tail is not frame:
                    self.merged_requests += 1
                    frame = tail
            if (len(frame) < 4 or self.silent
                or crc16(frame[:-2]) != frame[-2] | (frame[-1] << 8)):
                return None
            if frame[1] == self.fail_function:
                # These requests do not make it to the head
                return None
            if self.mode == "bootloader":
                resp = self._handle_bootloader(frame, now)
            elif self.mode == "app":
                resp = self._handle_modbus(frame, now)
            else:
                resp = None
            if not (self.mode == "app" and frame[1] == 0x18):
                self.trace.append((now, self.mode, "%d bytes %s"
                                   % (len(frame), frame[:4].hex()),
                                   "no answer" if resp is None
                                   else "answer %s" % (resp[:3].hex(),)))
            if resp is None:
                return None
            if self.drop_responses > 0:
                self.drop_responses -= 1
                return None
            if frame[1] == self.drop_function:
                self.drop_function = None
                return None
            if self.corrupt_responses > 0:
                self.corrupt_responses -= 1
                resp = bytearray(resp)
                resp[len(resp) // 2] ^= 0x10
            return bytes(resp)
    # The firmware restarts the head when its Modbus task has not seen a
    # frame for 900ms
    def _check_watchdog(self):
        with self.lock:
            now = time.monotonic()
            if not self.powered:
                return
            if self.mode == "starting" and now >= self.app_start_time:
                self.mode = "app"
                self.last_frame_time = max(self.last_frame_time,
                                           self.app_start_time)
            if (self.mode == "app"
                and now > self.last_frame_time + WATCHDOG_TIME):
                self.watchdog_resets += 1
                self.reset(FAULT_WATCHDOG_RESET)
    # Follow the power that the extension board gives to the head
    def _check_power(self):
        ext = self.extension
        powered = ext is None or ext.head_power
        with self.lock:
            if powered and not self.powered:
                self._power_on()
                self.faults = FAULT_POWER_RESET
                self.last_frame_time = time.monotonic()
            self.powered = powered
        return powered
    # An answer that a device (the head, or the board that powers it)
    # only gives some time after the request
    def _take_late_answer(self, dev):
        if dev is None:
            return None
        with dev.lock:
            late = dev.late_answer
            if late is None or time.monotonic() < late[0]:
                return None
            dev.late_answer = None
            return None if dev.silent else late[1]
    def _run(self):
        fd = self.master_fd
        while self.running:
            ext = self.extension
            powered = self._check_power()
            self._check_watchdog()
            for dev in (self, ext):
                late = self._take_late_answer(dev)
                if late is not None and (dev is ext or powered):
                    os.write(fd, late)
            if not select.select([fd], [], [], 0.02)[0]:
                continue
            frame = os.read(fd, 256)
            if ext is None:
                if self.silent:
                    # Nothing reaches the head
                    continue
                self.last_frame_time = time.monotonic()
            # A request ends when the line goes quiet
            while select.select([fd], [], [], 0.0003)[0]:
                frame += os.read(fd, 256)
            if ext is not None:
                resp = ext.handle_frame(frame)
                if resp is not None:
                    os.write(fd, resp)
                if not powered or self.silent:
                    continue
                self.last_frame_time = time.monotonic()
                if resp is not None:
                    continue
            resp = self._handle_frame(frame)
            if resp is not None:
                os.write(fd, resp)
    # How long this process is kept waiting (by the machine or by its
    # own other threads): a head that is kept waiting answers late or
    # not at all, which the master takes for a head that is gone
    def _watch_stalls(self):
        last = time.monotonic()
        while self.running:
            time.sleep(STALL_PROBE_TIME)
            now = time.monotonic()
            stall = now - last - STALL_PROBE_TIME
            last = now
            self.max_stall = max(self.max_stall, stall)
            if stall > STALL_NOTED_TIME:
                self.stalls += 1
    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.stall_thread = threading.Thread(target=self._watch_stalls,
                                             daemon=True)
        self.stall_thread.start()
    def stop(self):
        self.running = False
        if self.thread is not None:
            self.thread.join()
            self.stall_thread.join()

if __name__ == '__main__':
    import sys
    sim = HeadSim(sys.argv[1])
    sim.start()
    print("INDX head simulator on %s" % (sys.argv[1],))
    while 1:
        time.sleep(1.)
