#!/usr/bin/env python3
# Tests of the STM32 bus drivers of the port in an emulator
#
# The firmware images that "make" builds for the two boards run in a
# CPU emulator (cortexm_emu.py) against register-level models of the
# peripherals that the drivers of this port use (stm32_emu.py):
#
#   --f427 klipper.elf   the xBuddy firmware: src/stm32/puppybus.c on
#                        USART6 with DMA and the RS-485 transceiver, and
#                        on top of it the INDX head poller talking to the
#                        simulated head of head_sim.py
#   --h503 klipper.elf   the extension board firmware: src/stm32/
#                        canfd_port.c on FDCAN1, with the console on the
#                        emulated USB device controller
#
# Nothing here proves that the models match the chips - see README.md.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, os, random, struct, sys, tempfile, time, types

import cortexm_emu, emu_host, extension_sim, head_sim, sensor_sim, stm32_emu
import cyphal_can as cy

class TestFailure(Exception):
    pass

def check(cond, msg):
    if not cond:
        raise TestFailure(msg)

def swap_registers(data):
    out = bytearray(data)
    out[0::2], out[1::2] = data[1::2], data[0::2]
    return bytes(out)

HEAD_CONFIG_FORMAT = "<HBB3B3BHBxhHHHHH"

def head_config(target=0, fan=0, loadcell=1, clear_faults=0
                , accelerometer=0):
    return swap_registers(struct.pack(
        HEAD_CONFIG_FORMAT, target, fan, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0
        , loadcell, accelerometer, clear_faults, 0))


######################################################################
# xBuddy board
######################################################################

BUS_BAUD = 230400
# The console of the test build is a UART at the speed of a USB link
CONSOLE_BAUD = 1000000
BL_ADDRESS = 0x12

class EmuHead:
    # The simulated head, in the emulator's time
    def __init__(self, emu, workdir):
        self.emu = emu
        head_sim.time = types.SimpleNamespace(monotonic=emu.time)
        self.sim = head_sim.HeadSim(os.path.join(workdir, "head"))
        self.cut_response = None
        self.late = 0.
    def start_app(self):
        sim = self.sim
        sim.mode = "app"
        sim.app_start_time = self.emu.time() - 1.
        sim.last_frame_time = self.emu.time()
    def handle_frame(self, frame):
        sim = self.sim
        sim._check_watchdog()
        if sim.silent:
            return None
        sim.last_frame_time = self.emu.time()
        resp = sim._handle_frame(frame)
        if resp is not None and self.cut_response is not None:
            resp, self.cut_response = resp[:self.cut_response], None
        return resp

# What a blocking transfer takes and returns (PUPPYBUS_TXRX_MAX)
TXRX_MAX = 52

class EmuExtension:
    # The simulated extension board with its firmware running, in the
    # emulator's time, on the bus of the head
    def __init__(self, emu, head):
        extension_sim.time = types.SimpleNamespace(monotonic=emu.time)
        self.sim = extension_sim.ExtensionSim()
        self.sim.mode = "app"
        self.head = head
    def handle_frame(self, frame):
        resp = self.sim.handle_frame(frame)
        if resp is not None:
            return resp
        return self.head.handle_frame(frame)

class XBuddy:
    identify_blob = None
    def __init__(self, elf, workdir, verbose=False):
        self.chip = chip = stm32_emu.Stm32F427(verbose=verbose)
        self.emu = emu = chip.emu
        emu.load_elf(elf)
        # A bootloader starts the image; its vector table is not ours
        emu.reset(emu.sym('VectorTable'))
        usart1 = chip.peripheral('USART1')
        self.port = stm32_emu.UartHost(emu, chip, usart1, 'PA9', 'PA10', 7
                                       , CONSOLE_BAUD)
        self.host = host = emu_host.KlipperHost(emu, self.port)
        self.usart = chip.peripheral('USART6')
        self.bus = stm32_emu.Rs485Bus(emu, chip, self.usart, 'PC6', 'PC7', 8
                                      , baud=BUS_BAUD)
        self.bus.set_de('PB7')
        self.head = EmuHead(emu, workdir)
        self.bus.device = self.head
        self.pin_log = []
        chip.watch_pins(lambda pin: self.pin_log.append(
            (emu.cycles, pin, chip.pin_level(pin))))
        # Start the firmware
        host.run(0.005)
        check(len(host.take()) == 1, "The firmware did not start")
        if XBuddy.identify_blob is None:
            host.identify()
            XBuddy.identify_blob = host.identify_blob
        else:
            host.load_identify(XBuddy.identify_blob)
        self.freq = host.config['CLOCK_FREQ']
        self.next_config_seq = 0
    def ticks(self, seconds):
        return int(round(seconds * self.freq))
    def mcu_clock(self, cycles):
        return int(cycles - self.emu.cyccnt_base) & 0xffffffff
    def setup_bus(self, oids=4):
        self.host.send("allocate_oids count=%d" % (oids,))
        self.host.send("config_puppybus_bus de_pin=PB7 baud=%d de_tx_level=1"
                       % (BUS_BAUD,))
    def txrx(self, frame, read_timeout=20000, gap=2000, timeout=1.):
        res = self.host.query(
            "puppybus_txrx write=%s read_timeout=%d gap=%d"
            % (bytes(frame).hex(), read_timeout, gap)
            , "puppybus_response", timeout=timeout)
        self.txrx_time = res['#time']
        return res['read']
    def mark(self):
        # Forget the messages so far; returns the number of requests
        self.host.take()
        return len(self.bus.requests)
    def set_config(self, **kw):
        self.next_config_seq = seq = (self.next_config_seq + 1) & 0xff
        self.host.send("indx_head_set_config oid=0 seq=%d refresh=1 data=%s"
                       % (seq, head_config(**kw).hex()))
        return seq
    def start_polling(self, tick=0.0005, poll=0.002, status=0.050
                      , response=0.010, max_errors=10, report=30.):
        host = self.host
        host.send("indx_head_keepalive oid=0 report_ticks=%d"
                  % (self.ticks(report),))
        seq = self.set_config()
        host.send("query_indx_head_loadcell oid=0 enable=1")
        host.send("query_indx_head oid=0 tick_ticks=%d poll_ticks=%d"
                  " status_ticks=%d response_ticks=%d max_errors=%d"
                  % (self.ticks(tick), self.ticks(poll), self.ticks(status)
                     , self.ticks(response), max_errors))
        return seq
    def setup_head(self, accel=False, **kw):
        # The bus, the head (with its firmware running) and the poller
        self.setup_bus()
        self.host.send("config_indx_head oid=0 addr=%d max_duration=%d"
                       % (head_sim.APP_ADDRESS, self.ticks(5.)))
        if accel:
            self.host.send("config_indx_head_accel oid=1 head_oid=0")
        self.host.send("finalize_config crc=0")
        self.head.start_app()
        return self.start_polling(**kw)
    def stats(self):
        res = self.host.query("query_indx_head_stats oid=0"
                              , "indx_head_stats")
        # (the longest answer since the statistics were last read)
        self.longest_answer = res['max_response'] / self.freq
        return res['timeouts'], res['bad_frames'], res['exceptions']
    def answer_times(self, first_request=0):
        # From the end of each request to the end of its answer, as the
        # bus saw them (in seconds)
        hclk = self.emu.hclk
        ends = [end for start, end, frame
                in self.bus.requests[first_request:]]
        res = []
        for start, end, resp in self.bus.responses:
            sent = [e for e in ends if e <= start]
            if sent:
                res.append((end - sent[-1]) / hclk)
        return res
    # The bus as the test saw it
    def de_times(self, first_request=0):
        # For each request: how long the bus was driven before its first
        # bit and after its last stop bit (in seconds)
        hclk = self.emu.hclk
        log = self.bus.de_log
        res = []
        for start, end, frame in self.bus.requests[first_request:]:
            on = max([t for t, d in log if d and t <= start] + [-1])
            off = min([t for t, d in log if not d and t >= end - 1]
                      + [1 << 62])
            check(on >= 0 and off < 1 << 62
                  , "The bus was not driven around a request")
            res.append(((start - on) / hclk, (off - end) / hclk))
        return res
    def problems(self):
        return list(self.emu.problems)

def fifo_samples(responses):
    # The load cell samples in the fifo responses on the bus
    samples = []
    for start, end, resp in responses:
        if len(resp) < 8 or resp[1] != 0x18:
            continue
        regs = struct.unpack(">H", resp[4:6])[0]
        data = swap_registers(resp[6:6 + regs * 2])
        pos = 0
        while pos + 9 <= len(data) and data[pos] == 2:
            samples.append(struct.unpack("<Ii", data[pos + 1:pos + 9]))
            pos += 9
    return samples

def fifo_accel(resp):
    # The samples of the accelerometer in a fifo response
    samples = []
    regs = struct.unpack(">H", resp[4:6])[0]
    data = swap_registers(resp[6:6 + regs * 2])
    pos = 0
    while pos < len(data) and data[pos]:
        size = 5 if data[pos] == 5 else 9
        if data[pos] == 4:
            samples.extend(struct.unpack("<II", data[pos + 1:pos + 9]))
        pos += size
    return samples

class XBuddyTests:
    def __init__(self, args, workdir):
        self.args = args
        self.workdir = workdir
        self.sessions = 0
    def board(self):
        self.sessions += 1
        return XBuddy(self.args.f427, self.workdir, self.args.verbose)
    def finish(self, xb, expect_problems=()):
        # What every test checks at its end
        for problem in xb.problems():
            check(any(e in problem for e in expect_problems)
                  , "The models report: %s" % (problem,))
        used, size = xb.emu.stack_use()
        check(used < size - 256, "Stack: %d of %d bytes used" % (used, size))
        check(xb.chip.iwdg.longest < 0.25
              , "The watchdog was not fed for %.3fs" % (xb.chip.iwdg.longest,))
        self.stack = max(getattr(self, 'stack', 0), used)

    def test_boot(self):
        xb = self.board()
        rcc, emu, host = xb.chip.rcc, xb.emu, xb.host
        # The clocks as the registers set them up
        check(rcc.sysclk == 168e6 and rcc.hclk == xb.freq
              , "System clock %d (CLOCK_FREQ is %d)" % (rcc.hclk, xb.freq))
        check(rcc.usb_clk == 48e6, "USB clock %d" % (rcc.usb_clk,))
        check(emu.vtor == emu.sym('VectorTable'), "Vector table not set")
        # The clock of the firmware is the cycle counter
        clock = host.clock()
        now = xb.mcu_clock(emu.cycles)
        check(0 < now - clock < xb.ticks(0.002)
              , "get_clock %d at %d" % (clock, now))
        host.run(0.6)
        check(not host.take(), "Messages without a request")
        self.finish(xb)
        return "168MHz from the 12MHz crystal"

    def test_setup(self):
        xb = self.board()
        host, chip = xb.host, xb.chip
        xb.setup_bus()
        baud = xb.usart.baud()
        check(abs(baud - BUS_BAUD) < 0.005 * BUS_BAUD, "%.0f baud" % (baud,))
        check(chip.pin_mode('PB7') == 1 and chip.pin_level('PB7') == 0
              , "The bus is not released")
        for pin in ('PC6', 'PC7'):
            check(chip.pin_mode(pin) == 2 and chip.pin_alt_function(pin) == 8
                  , "%s is not a USART6 pin" % (pin,))
        res = host.query("puppybus_debug", "puppybus_debug_result")
        check(res['pclk'] == chip.rcc.pclk2
              , "pclk %d but the bus clock is %d"
              % (res['pclk'], chip.rcc.pclk2))
        check(res['txe'] == 1 and res['tc'] == 1 and res['fault_ok'] == 1
              , "Self test: %s" % (res,))
        check([f for s, e, f in xb.bus.requests] == [b'\x55']
              , "Self test byte: %s" % (xb.bus.requests,))
        self.finish(xb)
        return "%.0f baud (%+.2f%%)" % (baud, (baud / BUS_BAUD - 1.) * 100.)

    def test_blocking(self):
        # Transfers that the command handler waits for
        xb = self.board()
        emu, bus, sim = xb.emu, xb.bus, xb.head.sim
        xb.setup_bus()
        resp = xb.txrx(head_sim.add_crc(bytes([0, 1, BL_ADDRESS, 0]))
                       , read_timeout=3000)
        check(resp == b'' and sim.bl_address == BL_ADDRESS
              , "Address assignment: %s" % (resp,))
        request = head_sim.add_crc(bytes([BL_ADDRESS, 0]))
        for turnaround in (100e-6, 1e-3, 15e-3):
            bus.turnaround = turnaround
            resp = xb.txrx(request)
            check(resp == head_sim.add_crc(bytes([BL_ADDRESS, 0, 2, 3, 2]))
                  , "Protocol version after %.6fs: %s" % (turnaround, resp))
            check(bus.requests[-1][2] == request, "Request on the bus")
        bus.turnaround = 200e-6
        # A response that is longer than the buffer
        resp = xb.txrx(head_sim.add_crc(bytes([BL_ADDRESS, 3])))
        check(len(resp) == 16, "Hardware info: %s" % (resp,))
        xb.head.handle_frame = lambda frame: bytes(range(60))
        resp = xb.txrx(request)
        check(resp == bytes(range(TXRX_MAX)), "Long response: %s" % (resp,))
        # ... and the longest request that there is: the answer to the
        # extension board's request for a digest, 49 bytes (a command
        # with more than 51 does not fit in a message)
        longest = bytes(range(100, 100 + 49))
        xb.txrx(longest)
        check(bus.requests[-1][2] == longest, "The longest request: %s"
              % (bus.requests[-1][2],))
        # No response: the command returns after the timeout
        xb.head.handle_frame = lambda frame: None
        for read_timeout in (3000, 20000):
            resp = xb.txrx(request, read_timeout=read_timeout)
            waited = xb.txrx_time - emu.time(bus.requests[-1][1])
            check(resp == b'', "Response from nowhere: %s" % (resp,))
            check(read_timeout * 1e-6 <= waited < read_timeout * 1e-6 + 2e-3
                  , "Waited %.6fs for %dus" % (waited, read_timeout))
        times = xb.de_times()
        lead = min(t[0] for t in times)
        tail = max(t[1] for t in times)
        check(lead >= 15e-6, "Bus driven %.1fus before a request"
              % (lead * 1e6,))
        check(tail < 50e-6, "Bus driven %.1fus after a request"
              % (tail * 1e6,))
        self.finish(xb)
        return ("bus driven %.0fus before and %.0fus after a request"
                % (lead * 1e6, tail * 1e6))

    def test_port(self):
        # Power and reset of the extension port
        xb = self.board()
        host, chip, emu = xb.host, xb.chip, xb.emu
        host.send("config_puppybus de_pin=PB7 baud=%d pwr_pin=PG2"
                  " de_tx_level=1 reset_pin=PG8" % (BUS_BAUD,))
        check(chip.pin_level('PG2') == 0, "Port power is on")
        del xb.pin_log[:]
        host.send("puppybus_precharge precharge_ms=30", timeout=1.)
        pwr = [(t, level) for t, pin, level in xb.pin_log if pin == 'PG2']
        on = [(pwr[i + 1][0] - pwr[i][0]) / emu.hclk
              for i in range(0, len(pwr) - 1, 2)]
        check(len(on) == 400 and chip.pin_level('PG2') == 1
              , "%d precharge pulses" % (len(on),))
        check(4e-6 < min(on) and max(on) < 9e-6
              , "Precharge pulses of %.1fus to %.1fus"
              % (min(on) * 1e6, max(on) * 1e6))
        duration = (pwr[-1][0] - pwr[0][0]) / emu.hclk
        check(0.029 < duration < 0.035, "Precharge took %.4fs" % (duration,))
        host.send("puppybus_power on=0")
        check(chip.pin_level('PG2') == 0, "Port power stays on")
        host.send("puppybus_power on=1")
        # Reset and probe in one command
        del xb.pin_log[:]
        xb.head.sim.bl_address = BL_ADDRESS
        request = head_sim.add_crc(bytes([BL_ADDRESS, 0]))
        res = host.query(
            "puppybus_reset_probe reset_assert=1 reset_run=0 reset_us=1000"
            " boot_us=5000 write=%s read_timeout=20000 gap=2000"
            % (request.hex(),), "puppybus_reset_response")
        check(res['read'] == head_sim.add_crc(bytes([BL_ADDRESS, 0, 2, 3, 2]))
              , "Probe: %s" % (res,))
        rst = [(t, level) for t, pin, level in xb.pin_log if pin == 'PG8']
        check([level for t, level in rst] == [1, 0], "Reset: %s" % (rst,))
        pulse = (rst[1][0] - rst[0][0]) / emu.hclk
        boot = (xb.bus.requests[-1][0] - rst[1][0]) / emu.hclk
        check(0.001 <= pulse < 0.00101, "Reset pulse of %.6fs" % (pulse,))
        check(0.005 <= boot < 0.0051, "Probe %.6fs after the reset" % (boot,))
        self.finish(xb)
        return "%d power pulses in %.0fms" % (len(on), duration * 1e3)

    def _check_polling(self, xb, first_request, duration, clock_slack=3e-6):
        # Compare what the host was told with what was on the bus
        emu, bus, host = xb.emu, xb.bus, xb.host
        msgs = host.take()
        count = len(bus.requests) - first_request
        ends = {xb.mcu_clock(e): f for s, e, f in bus.requests}
        status = {}
        for m in msgs:
            if m['#name'] == 'indx_head_status':
                status.setdefault(m['clock'], {})[m['offset']] = m['data']
        check(abs(len(status) - duration / 0.050) <= 2
              , "%d status reports in %.3fs" % (len(status), duration))
        on_bus = [r[2] for r in bus.responses if r[2][1] == 0x04]
        slack = xb.ticks(clock_slack)
        for clock, parts in status.items():
            # The clock is the end of the request, as the timer saw it
            near = [c for c in ends if 0 <= clock - c < slack]
            check(near and ends[near[0]][1] == 0x04
                  , "Status clock %d is not the end of a status request"
                  % (clock,))
            check(sorted(parts) == [0, 26], "Half a status report")
            data = parts[0] + parts[26]
            check(any(r[3:-2] == data for r in on_bus)
                  , "Status data that was not on the bus")
        sent = fifo_samples(bus.responses)
        got = []
        bulk = [m for m in msgs if m['#name'] == 'sensor_bulk_data']
        gaps = ["%d after %d" % (b['sequence'], a['sequence'])
                for a, b in zip(bulk, bulk[1:])
                if b['sequence'] != (a['sequence'] + 1) & 0xffff]
        check(not gaps, "Load cell messages were lost on the way to the"
              " host: %s" % (", ".join(gaps),))
        for m in bulk:
            data = m['data']
            got.extend(struct.unpack("<Ii", data[i:i + 8])
                       for i in range(0, len(data), 8))
        check(len(got) > duration * 366. * 0.9 - 8
              , "%d load cell samples in %.3fs" % (len(got), duration))
        check(got[0] in sent, "A load cell sample that was not on the bus")
        idx = sent.index(got[0])
        check(got == sent[idx:idx + len(got)]
              and len(sent) - idx - len(got) < 8
              , "Load cell samples: %d for the host, %d on the bus"
              % (len(got), len(sent) - idx))
        return count, len(got)

    def test_polling(self):
        # The head poller on DMA transfers
        xb = self.board()
        seq = xb.setup_head()
        xb.host.wait_for("indx_head_config_ack", seq=seq)
        first = xb.mark()
        xb.host.run(2.)
        count, samples = self._check_polling(xb, first, 2.)
        check(xb.stats() == (0, 0, 0), "Errors: %s" % (xb.stats(),))
        sim = xb.head.sim
        # A stream request and its answer take about 2ms of bus time
        check(sim.watchdog_resets == 0 and sim.requests['fifo'] > 600
              , "Head: %s" % (sim.requests,))
        check(sim.samples_dropped == 0
              , "The head dropped %d samples" % (sim.samples_dropped,))
        check(xb.usart.overruns == 0 and xb.usart.rx_lost == 0
              , "Receiver: %d overruns, %d bytes lost"
              % (xb.usart.overruns, xb.usart.rx_lost))
        times = xb.de_times(first)
        lead, tail = min(t[0] for t in times), max(t[1] for t in times)
        check(lead >= 15e-6 and tail < 20e-6
              , "Bus driven %.1fus before and %.1fus after a request"
              % (lead * 1e6, tail * 1e6))
        self.finish(xb)
        return ("%d requests, %d samples, bus released %.1fus after a"
                " request" % (count, samples, tail * 1e6))

    def test_aux(self):
        # What the host asks another device of the bus (the extension
        # board) is sent between two requests to the head
        xb = self.board()
        bus, host, sim, emu = xb.bus, xb.host, xb.head.sim, xb.emu
        ext = EmuExtension(emu, xb.head)
        bus.device = ext
        board = extension_sim.APP_ADDRESS
        status = struct.pack(">BBHH", board, 0x04
                             , extension_sim.STATUS_ADDRESS
                             , extension_sim.STATUS_REGS)
        def request(frame, aux_id, response=0.010):
            return ("indx_head_aux_request oid=0 id=%d response_ticks=%d"
                    " data=%s" % (aux_id, xb.ticks(response)
                                  , head_sim.add_crc(frame).hex()))
        def answer(aux_id):
            return host.wait_for("indx_head_aux_response", id=aux_id
                                 , timeout=0.1)
        # Not while the head is not polled
        xb.setup_bus()
        host.send("config_indx_head oid=0 addr=%d max_duration=%d"
                  % (head_sim.APP_ADDRESS, xb.ticks(5.)))
        host.send("finalize_config crc=0")
        xb.head.start_app()
        host.send(request(status, 1))
        res = answer(1)
        check(res['result'] == -16 and not res['data'] and not bus.requests
              , "Without a poller: %s" % (res,))
        seq = xb.start_polling()
        host.wait_for("indx_head_config_ack", seq=seq)
        # The status of the board, while the head is polled as ever
        ext.sim.filament_sensors[3] = extension_sim.FS_HAS_FILAMENT
        first = xb.mark()
        start = emu.time()
        answers = []
        for i in range(8):
            host.send(request(status, 10 + i))
            res = answer(10 + i)
            check(res['result'] == 0, "Status %d of the board: %s" % (i, res))
            answers.append(res['data'])
            host.run(0.0437)
        on_bus = [r[2] for r in bus.responses if r[2][0] == board]
        check(answers == on_bus, "%d answers for the host, %d on the bus"
              % (len(answers), len(on_bus)))
        regs = struct.unpack(">%dH" % (extension_sim.STATUS_REGS,)
                             , answers[0][3:-2])
        check(regs[5] == 0x5555 + (1 << 6), "Sensors 0x%04x" % (regs[5],))
        duration = emu.time() - start
        self._check_polling(xb, first, duration)
        check(xb.stats() == (0, 0, 0), "Errors: %s" % (xb.stats(),))
        # How long the head waited for its turn (it is asked every 2ms)
        fifo = [s for s, e, f in bus.requests[first:]
                if f[0] == head_sim.APP_ADDRESS and f[1] == 0x18]
        gap = max(b - a for a, b in zip(fifo, fifo[1:])) / emu.hclk
        check(gap < 0.006, "The head was not asked for %.1fms" % (gap * 1e3,))
        # A request that the board refuses, one to a device that is not
        # there, and one while another is on its way
        host.send(request(status[:-1] + b"\x01", 30))
        res = answer(30)
        check(res['result'] == -3 and len(res['data']) == 5
              and res['data'][1] == 0x84, "A refused request: %s" % (res,))
        sent = emu.time()
        host.send(request(bytes([0x30]) + status[1:], 31, response=0.005))
        res = answer(31)
        check(res['result'] == 1 and not res['data']
              and 0.005 <= emu.time() - sent < 0.012
              , "No device: %s after %.1fms"
              % (res, (emu.time() - sent) * 1e3))
        host.send(request(status, 40), request(status, 41))
        late, res = answer(41), answer(40)
        check(late['result'] == -16 and res['result'] == 0
              , "Two requests at once: %s, %s" % (res, late))
        # ... and none of it is an error of the head
        first = xb.mark()
        host.run(0.3)
        self._check_polling(xb, first, 0.3)
        check(xb.stats() == (0, 0, 0) and sim.watchdog_resets == 0
              and sim.samples_dropped == 0
              , "Errors: %s, head %s" % (xb.stats(), sim.requests))
        self.finish(xb)
        return ("%d answers of the board; the head waited up to %.1fms for"
                " its turn" % (len(answers), gap * 1e3))

    def test_aux_long(self):
        # An answer of another device that is longer than a message (the
        # extension board hands the samples of the tool offset sensor
        # out 249 bytes at a time), the pause of the bus around such an
        # exchange, and the request that the firmware makes by itself
        # when the host stops asking
        xb = self.board()
        bus, host, sim, emu = xb.bus, xb.host, xb.head.sim, xb.emu
        ext = EmuExtension(emu, xb.head)
        bus.device = ext
        board = extension_sim.APP_ADDRESS
        ext.sim.nodes = {1: (3, 3)}
        bridge = head_sim.add_crc(struct.pack(
            ">BBHH", board, 0x04, extension_sim.BRIDGE_ADDRESS
            , extension_sim.BRIDGE_REGS))
        def channels(ch0, ch1):
            return head_sim.add_crc(struct.pack(
                ">BBHHBHH", extension_sim.SENSOR_ADDRESS, 0x10
                , extension_sim.SENSOR_CONFIG_ADDRESS, 2, 4, ch0, ch1))
        def request(frame, aux_id, response=0.025):
            return ("indx_head_aux_request oid=0 id=%d response_ticks=%d"
                    " data=%s" % (aux_id, xb.ticks(response), frame.hex()))
        def final(frame, timeout):
            return ("indx_head_aux_final oid=0 response_ticks=%d"
                    " timeout_ticks=%d data=%s"
                    % (xb.ticks(0.010), xb.ticks(timeout), frame.hex()))
        def answer(aux_id):
            # The answer as the host puts it together, and the clock
            # that came with its pieces
            res = host.wait_for("indx_head_aux_response", id=aux_id
                                , timeout=0.1)
            data, clocks = b"", set()
            for m in host.take("indx_head_aux_data"):
                check(m['id'] == aux_id and m['offset'] == len(data)
                      , "A piece out of place: %s after %d bytes"
                      % (m, len(data)))
                data += m['data']
                clocks.add(m['clock'])
            return res['result'], data + res['data'], clocks
        def sent(frame):
            return [(s, e) for s, e, f in bus.requests if f == frame]
        xb.setup_bus()
        host.send("config_indx_head oid=0 addr=%d max_duration=%d"
                  % (head_sim.APP_ADDRESS, xb.ticks(5.)))
        host.send("finalize_config crc=0")
        xb.head.start_app()
        seq = xb.start_polling()
        host.wait_for("indx_head_config_ack", seq=seq)
        off, on = channels(0, 0), channels(0, 1)
        # The sensor streams, and the host fetches what the board has
        host.send(final(off, 0.15))
        host.send(request(on, 1))
        result, data, clocks = answer(1)
        check(result == 0 and len(data) == 8 and not clocks
              and ext.sim.sensor_config_log == [(False, True)]
              , "The sensor was not started: %s %s %s"
              % (result, data.hex(), ext.sim.sensor_config_log))
        first = xb.mark()
        start = emu.time()
        samples, sequences, reads = [], [], 20
        for i in range(reads):
            host.run(0.047 + 0.003 * (i % 7))
            host.send(request(bridge, 10 + i))
            result, data, clocks = answer(10 + i)
            # (the host is there, and takes the samples)
            host.send(final(off, 0.15))
            on_bus = [r for r in bus.responses if r[2][:2] == bridge[:2]][-1]
            check(result == 0 and data == on_bus[2] and len(data) == 249
                  , "Read %d of the queue: result %d, %d bytes for the host"
                  " and %d on the bus" % (i, result, len(data)
                                          , len(on_bus[2])))
            asked = sent(bridge)[-1][1]
            check(len(clocks) == 1
                  and abs(((clocks.pop() - xb.mcu_clock(asked) + (1 << 31))
                           & 0xffffffff) - (1 << 31)) < xb.ticks(3e-6)
                  , "The clock of read %d is not that of its request" % (i,))
            regs = struct.unpack(">%dH" % (extension_sim.BRIDGE_REGS,)
                                 , data[3:-2])
            queue = struct.pack("<%dH" % (len(regs) - 2,), *regs[2:])[:regs[1]]
            check(regs[0] == 0, "%d bytes left in the queue" % (regs[0],))
            while queue:
                size, port = queue[0], queue[1] | (queue[2] << 8)
                check(port == cy.TOS_SUBJECT_DATA[1] and len(queue) >= 3 + size
                      , "A message of port %d, %d of %d bytes"
                      % (port, len(queue) - 3, size))
                seq, pace, values = cy.tos_decode_data(queue[3:3 + size])
                sequences.append(seq)
                samples.extend(values)
                queue = queue[3 + size:]
        duration = emu.time() - start
        # (all that the sensor sent: a frame is at most not yet full, and
        # one on its way)
        taken = duration / (extension_sim.SENSOR_PERIOD_US * 1e-6
                            * ext.sim.sensor_clock_scale)
        check(sequences == list(range(len(sequences)))
              and taken - 60 < len(samples) <= taken
              , "%d samples in %.2fs, frames %s" % (len(samples), duration
                                                    , sequences))
        # The head was polled as ever, and waited no longer for its turn
        # than such an answer takes
        self._check_polling(xb, first, duration)
        check(xb.stats() == (0, 0, 0) and sim.watchdog_resets == 0
              and sim.samples_dropped == 0
              , "Errors: %s, head %s" % (xb.stats(), sim.requests))
        fifo = [s for s, e, f in bus.requests[first:]
                if f[0] == head_sim.APP_ADDRESS and f[1] == 0x18]
        wait = max(b - a for a, b in zip(fifo, fifo[1:])) / emu.hclk
        check(wait < 0.020, "The head was not asked for %.1fms"
              % (wait * 1e3,))
        # The bus is quiet for a moment before the board is asked and
        # after it has answered
        events = sorted([(s, e, 0, f) for s, e, f in bus.requests[first:]]
                        + [(s, e, 1, f) for s, e, f in bus.responses
                           if s >= bus.requests[first][0]])
        quiet = []
        for (s0, e0, a0, f0), (s1, e1, a1, f1) in zip(events, events[1:]):
            if (a0, f0[0]) == (1, board) or (a1, f1[0]) == (0, board):
                quiet.append((s1 - e0) / emu.hclk)
        check(len(quiet) == 2 * reads and min(quiet) >= 0.0003
              , "%d pauses around the board's frames, the shortest %.0fus"
              % (len(quiet), min(quiet) * 1e6))
        # The host no longer renews the final request: the firmware
        # stops the sensor, once, before the queue of the board
        # overflows.  What else the host asks the board does not put
        # that off.
        status = head_sim.add_crc(struct.pack(
            ">BBHH", board, 0x04, extension_sim.STATUS_ADDRESS
            , extension_sim.STATUS_REGS))
        for i in range(2):
            host.send(request(status, 30 + i))
            check(answer(30 + i)[0] == 0, "The status of the board")
            host.run(0.045)
        check(len(ext.sim.sensor_config_log) == 1 and not sent(off)
              , "The final request came early: %s"
              % (ext.sim.sensor_config_log,))
        for i in range(2):
            host.send(request(status, 32 + i))
            check(answer(32 + i)[0] == 0, "The status of the board")
            host.run(0.045)
        check(ext.sim.sensor_config_log == [(False, True), (False, False)]
              and len(sent(off)) == 1
              , "The final request: %s, %d on the bus"
              % (ext.sim.sensor_config_log, len(sent(off))))
        host.run(0.5)
        check(len(sent(off)) == 1 and not ext.sim.halted
              and not host.take("indx_head_aux_response")
              , "After the final request: %d on the bus, board halted: %s"
              % (len(sent(off)), ext.sim.halted))
        # Without such a request there is none
        host.send(final(b"", 0.15))
        host.send(request(on, 40))
        check(answer(40)[0] == 0, "The sensor was not started again")
        host.run(0.3)
        check(len(sent(off)) == 1 and ext.sim.sensor_channels == (False, True)
              , "A final request that was taken back: %d on the bus"
              % (len(sent(off)),))
        # A shutdown: the heater of the head first, then the sensor
        host.send(final(off, 5.))
        host.send(request(bridge, 41))
        check(answer(41)[0] == 0, "The queue was not read")
        seq = xb.set_config(target=215)
        host.wait_for("indx_head_config_ack", seq=seq)
        mark = len(bus.requests)
        host.send("emergency_stop")
        host.wait_for("shutdown", timeout=0.2)
        host.run(0.1)
        after = [f for s, e, f in bus.requests[mark:]]
        writes = [i for i, f in enumerate(after)
                  if f[0] == head_sim.APP_ADDRESS and f[1] == 0x10]
        check(sim.target == 0 and len(sent(off)) == 2 and writes
              and off in after and after.index(off) == writes[0] + 1
              and ext.sim.sensor_channels == (False, False)
              , "After the shutdown: target %d, %d final requests, %s"
              % (sim.target, len(sent(off))
                 , [f[:2].hex() for f in after[:6]]))
        host.run(0.8)
        check(len(sent(off)) == 2 and not ext.sim.halted
              and sim.watchdog_resets == 0
              , "Later: %d final requests, board halted: %s"
              % (len(sent(off)), ext.sim.halted))
        self.finish(xb)
        return ("%d samples in %d reads of 249 bytes; the head waited up to"
                " %.1fms, the bus paused %.0fus around the board's frames"
                % (len(samples), reads, wait * 1e3, min(quiet) * 1e6))

    def test_accelerometer(self):
        # The samples of the accelerometer: forwarded as they are, next
        # to those of the load cell, and counted for the host
        xb = self.board()
        host, bus, sim = xb.host, xb.bus, xb.head.sim
        sim.accel_func = lambda t: (int(t * 1e5) % 30000 - 15000
                                    , int(t * 3.3e4) % 30000 - 15000
                                    , int(t * 7.7e4) % 30000 - 15000)
        seq = xb.setup_head(accel=True)
        host.wait_for("indx_head_config_ack", seq=seq)
        host.run(0.05)
        msgs = host.take('sensor_bulk_data')
        check(msgs and all(m['oid'] == 0 for m in msgs)
              , "Samples of an accelerometer that is off")
        host.wait_for("indx_head_config_ack"
                      , seq=xb.set_config(accelerometer=1))
        host.send("query_indx_head_accel oid=1 enable=1")
        res = host.query("query_indx_head_accel_status oid=1"
                         , "sensor_bulk_status")
        check(res['next_sequence'] == 0 and res['buffered'] == 0
              and res['possible_overflows'] == 0, "At the start: %s" % (res,))
        first = xb.mark()
        host.run(0.5)
        res = host.query("query_indx_head_accel_status oid=1"
                         , "sensor_bulk_status", oid=1)
        msgs = host.take('sensor_bulk_data')
        got = []
        for oid in (0, 1):
            bulk = [m for m in msgs if m['oid'] == oid]
            check(len(bulk) > 5
                  and all(b['sequence'] == (a['sequence'] + 1) & 0xffff
                          for a, b in zip(bulk, bulk[1:]))
                  , "Messages %d were lost on the way to the host" % (oid,))
            if oid:
                got = [v for m in bulk for v in struct.unpack(
                    "<%dI" % (len(m['data']) // 4,), m['data'])]
        check(all(len(m['data']) == 48 for m in msgs if m['oid'] == 1)
              , "Messages that are not full")
        # What was on the bus, by request
        requests = [(e, f) for s, e, f in bus.requests]
        answers = []
        for start, end, resp in bus.responses:
            if len(resp) < 8 or resp[1] != 0x18:
                continue
            request = max(e for e, f in requests if e <= start)
            answers.append((request, fifo_accel(resp)))
        sent = [v for request, samples in answers for v in samples]
        check(len(got) > 0.5 * 1600. * 0.9, "%d samples" % (len(got),))
        starts = [i for i in range(len(sent) - 8) if sent[i:i + 8] == got[:8]]
        check(len(starts) == 1, "The first samples are not those of the bus")
        idx = starts[0]
        check(got == sent[idx:idx + len(got)]
              , "The samples are not those of the bus")
        # The count is that of a fifo read, at the end of its request
        count = res['next_sequence'] * 12 + res['buffered'] // 4
        slack = xb.ticks(3e-6)
        near = [e for e, f in requests
                if 0 <= (res['clock'] - xb.mcu_clock(e)) & 0xffffffff < slack]
        check(len(near) == 1, "The clock %d is not the end of a request"
              % (res['clock'],))
        upto = sum(len(samples) for request, samples in answers
                   if request <= near[0])
        check(count == upto - idx and res['buffered'] % 4 == 0
              , "%d samples counted, %d on the bus" % (count, upto - idx))
        check((xb.emu.cycles - near[0]) / xb.emu.hclk < 0.004
              , "A count that is old")
        check(res['possible_overflows'] == 0 and xb.stats() == (0, 0, 0)
              , "Errors: %s, %s" % (res, xb.stats()))
        # A fifo read that fails is counted
        xb.head.cut_response = 9
        host.run(0.05)
        res = host.query("query_indx_head_accel_status oid=1"
                         , "sensor_bulk_status", oid=1)
        check(res['possible_overflows'] == 1, "A lost read: %s" % (res,))
        # Off again
        host.send("query_indx_head_accel oid=1 enable=0")
        host.take()
        host.run(0.05)
        check(all(m['oid'] == 0 for m in host.take('sensor_bulk_data'))
              , "Samples after the end")
        self.finish(xb)
        return "%d samples, %d counted at a fifo read" % (len(got), count)

    def test_bus_timing(self):
        # Heads that answer sooner or later, transceivers that echo, and
        # a receiver that does or does not see an idle line when enabled
        fastest = None
        lates = []
        for turnaround in (5e-6, 50e-6, 152e-6, 1e-3, 4e-3):
            for echo, idle in ((False, True), (True, False)):
                xb = self.board()
                xb.bus.turnaround = turnaround
                xb.bus.echo = echo
                xb.usart.idle_after_enable = idle
                xb.setup_head()
                xb.host.run(0.05)
                xb.stats()
                first = xb.mark()
                xb.host.run(0.4)
                self._check_polling(xb, first, 0.4)
                stats = xb.stats()
                check(stats == (0, 0, 0)
                      , "Errors with an answer after %.6fs: %s"
                      % (turnaround, stats))
                # The longest answer as the firmware reports it: taken
                # when the poller finds the answer, which it looks for
                # every 0.5ms
                on_bus = max(xb.answer_times(first))
                late = xb.longest_answer - on_bus
                check(-50e-6 < late < 0.0005 + 150e-6
                      , "An answer of %.6fs on the bus is reported as"
                      " %.6fs" % (on_bus, xb.longest_answer))
                lates.append(late)
                self.finish(xb)
        return ("answers 5us to 4ms after a request, reported %.0f to"
                " %.0fus late" % (min(lates) * 1e6, max(lates) * 1e6))

    def test_load(self):
        # Steppers at work: their timers hold off the bus interrupt
        xb = self.board()
        host = xb.host
        xb.setup_bus(oids=8)
        host.send("config_indx_head oid=0 addr=%d max_duration=%d"
                  % (head_sim.APP_ADDRESS, xb.ticks(5.)))
        pins = (('PD0', 'PD1'), ('PD2', 'PD3'), ('PD4', 'PD5'))
        for i, (step, direction) in enumerate(pins):
            host.send("config_stepper oid=%d step_pin=%s dir_pin=%s"
                      " invert_step=-1 step_pulse_ticks=0"
                      % (i + 1, step, direction))
        host.send("finalize_config crc=0")
        xb.head.start_app()
        xb.start_polling()
        xb.host.run(0.1)
        first = xb.mark()
        self.load_start = xb.emu.time()
        clock = host.clock() + xb.ticks(0.05)
        rates = (40000, 31000, 23000)
        for i, rate in enumerate(rates):
            host.send("reset_step_clock oid=%d clock=%d" % (i + 1, clock))
        steps = 0
        for chunk in range(8):
            for i, rate in enumerate(rates):
                count = rate // 16
                host.send("queue_step oid=%d interval=%d count=%d add=0"
                          % (i + 1, xb.freq // rate, count))
                steps += count
        start = xb.emu.time()
        xb.host.run(0.6)
        made = len([1 for t, pin, level in xb.pin_log
                    if pin in ('PD0', 'PD2', 'PD4')])
        check(made == steps, "%d of %d steps made" % (made, steps))
        self._check_polling(xb, first, xb.emu.time() - self.load_start
                            , clock_slack=100e-6)
        check(xb.stats() == (0, 0, 0), "Errors: %s" % (xb.stats(),))
        times = xb.de_times(first)
        tail = max(t[1] for t in times)
        # A head must stay quiet for 3.5 characters after a request
        check(tail < 3.5 * 10. / BUS_BAUD * 0.5
              , "Bus driven %.1fus after a request" % (tail * 1e6,))
        self.finish(xb)
        return ("%d steps/s: bus released %.1fus after a request at the"
                " latest" % (sum(rates), tail * 1e6))

    def test_errors(self):
        # Lost, cut, damaged and late answers
        xb = self.board()
        bus, sim, host = xb.bus, xb.head.sim, xb.host
        xb.setup_head(max_errors=6)
        host.run(0.2)
        check(xb.stats() == (0, 0, 0), "Errors: %s" % (xb.stats(),))
        # Lost answers end with the response timeout
        sim.drop_responses = 3
        host.run(0.2)
        check(xb.stats() == (3, 0, 0), "After lost answers: %s"
              % (xb.stats(),))
        # An answer that stops half way, and one with a flipped bit
        xb.head.cut_response = 5
        host.run(0.1)
        check(xb.stats() == (4, 0, 0), "After a cut answer: %s"
              % (xb.stats(),))
        sim.corrupt_responses = 2
        host.run(0.1)
        check(xb.stats() == (4, 2, 0), "After damaged answers: %s"
              % (xb.stats(),))
        # Noise while nothing is asked
        usart = xb.usart
        for i in range(3):
            xb.emu.after_s(0.0113 * (i + 1), lambda: usart.receive(
                0xa5, xb.emu.cycles - 10, error=True))
        host.run(0.1)
        first = xb.mark()
        host.run(0.5)
        self._check_polling(xb, first, 0.5)
        timeouts, bad_frames, exceptions = xb.stats()
        check(timeouts == 4 and bad_frames <= 5 and not exceptions
              , "After noise: %s" % (xb.stats(),))
        # Answers that come when the next request is on its way
        bus.turnaround = 0.0101
        host.run(0.025)
        bus.turnaround = 200e-6
        host.run(0.2)
        before = xb.stats()
        first = xb.mark()
        host.run(0.5)
        self._check_polling(xb, first, 0.5)
        check(xb.stats() == before and sim.watchdog_resets == 0
              , "Errors after the recovery: %s then %s"
              % (before, xb.stats()))
        self.finish(xb, expect_problems=("RS-485:", "receiver was enabled"))
        return "%d timeouts, %d bad frames" % (before[0], before[1])

    def test_lost_head(self):
        # A head that stops answering: shutdown, then keep trying
        xb = self.board()
        bus, sim, host, chip = xb.bus, xb.head.sim, xb.host, xb.chip
        xb.setup_head(max_errors=4)
        host.run(0.1)
        sim.silent = True
        msg = host.wait_for("shutdown", timeout=0.2)
        check(msg['static_string_id'] == "INDX head communication lost"
              , "Shutdown: %s" % (msg,))
        sim.silent = False
        xb.head.start_app()
        first = xb.mark()
        host.run(1.0)
        requests = bus.requests[first:]
        check(len(requests) >= 3 and all(f[1] == 0x10 for s, e, f in requests)
              , "%d requests after the shutdown" % (len(requests),))
        check(sim.watchdog_resets == 0 and sim.last_config()['target'] == 0
              , "The head was left alone")
        res = host.query("get_config", "config")
        check(res['is_shutdown'] == 1, "Not shut down: %s" % (res,))
        check(chip.pin_level('PB7') == 0, "The bus is driven")
        self.finish(xb)
        return "%d config writes in the second after" % (len(requests),)

    def test_shutdown(self):
        # A shutdown from a timer (an interrupt) at every stage of a
        # transfer: the request is not cut, the bus is released and the
        # head is told to stop heating
        stages = set()
        phases = 24
        for phase in range(phases):
            xb = self.board()
            host, bus, sim, emu = xb.host, xb.bus, xb.head.sim, xb.emu
            xb.setup_bus()
            host.send("config_indx_head oid=0 addr=%d max_duration=%d"
                      % (head_sim.APP_ADDRESS, xb.ticks(5.)))
            host.send("config_digital_out oid=1 pin=PD0 value=0"
                      " default_value=0 max_duration=%d" % (xb.ticks(0.02),))
            host.send("finalize_config crc=0")
            xb.head.start_app()
            xb.start_polling()
            seq = xb.set_config(target=215)
            host.wait_for("indx_head_config_ack", seq=seq)
            check(sim.target == 215, "The head is not heating")
            # The poller works at a 2ms pace: place the shutdown in it
            clock = host.clock() + xb.ticks(0.03 + phase * 0.002 / phases)
            host.send("queue_digital_out oid=1 clock=%d on_ticks=1"
                      % (clock,))
            msg = host.wait_for("shutdown", timeout=0.2)
            check(msg['static_string_id']
                  == "Missed scheduling of next digital out event"
                  , "Shutdown: %s" % (msg,))
            at = emu.cyccnt_base + msg['clock']
            for start, end, frame in bus.requests:
                if start <= at <= end:
                    stages.add("request")
            for start, end, frame in bus.responses:
                if start <= at <= end:
                    stages.add("answer")
            host.run(0.6)
            check(sim.target == 0 and sim.watchdog_resets == 0
                  , "The head heats on after the shutdown (target %d)"
                  % (sim.target,))
            check(xb.chip.pin_level('PB7') == 0, "The bus is driven")
            check(host.query("get_config", "config")['is_shutdown'] == 1
                  , "Not shut down")
            self.finish(xb)
        check(stages == {"request", "answer"}
              , "No shutdown during: %s"
              % (", ".join({"request", "answer"} - stages),))
        return "%d runs, during requests and answers too" % (phases,)

    def test_mixed(self):
        # Blocking commands while the poller runs, and a restart of it
        xb = self.board()
        host, bus = xb.host, xb.bus
        xb.setup_head()
        host.run(0.1)
        for i in range(5):
            host.run(0.0137)
            xb.txrx(head_sim.add_crc(bytes([head_sim.APP_ADDRESS
                                            , 0x18, 0, 0])))
        host.send("query_indx_head oid=0 tick_ticks=0 poll_ticks=0"
                  " status_ticks=0 response_ticks=0 max_errors=0")
        count = len(bus.requests)
        host.run(0.1)
        check(len(bus.requests) == count, "Requests after the poller stopped")
        xb.start_polling()
        host.run(0.1)
        before = xb.stats()
        first = xb.mark()
        host.run(0.5)
        self._check_polling(xb, first, 0.5)
        check(xb.stats() == before, "Errors: %s then %s"
              % (before, xb.stats()))
        self.finish(xb, expect_problems=("RS-485:", "receiver was enabled"))
        return "errors while they mixed: %s" % (before,)

    def tests(self):
        return [self.test_boot, self.test_setup, self.test_blocking
                , self.test_port, self.test_polling, self.test_aux
                , self.test_aux_long
                , self.test_accelerometer
                , self.test_bus_timing
                , self.test_load, self.test_errors, self.test_lost_head
                , self.test_shutdown, self.test_mixed]
    def summary(self):
        return ("%d boots of the firmware, at most %d bytes of stack used"
                % (self.sessions, getattr(self, 'stack', 0)))


######################################################################
# The extension board (STM32H503)
######################################################################

CAN_BITRATE = 125000
# What Prusa's firmware sets for 125kbit/s (hal_pub.cpp of the board)
PRUSA_BIT_TIMING = {'prescaler': 3, 'seg1': 111, 'seg2': 16, 'sjw': 16}
MASTER_NODE, SENSOR_NODE = 1, 5
# The longest frame that klippy/extras/tool_offset_sensor.py sends
HOST_MAX_SEND = 48

def can_test_data(length, seed):
    return bytes((seed * 7 + i * 13 + 1) & 0xff for i in range(length))

class EmuSensor(sensor_sim.SensorSim):
    # The tool offset sensor of sensor_sim.py as a node of the emulated
    # CAN bus, in the time of the emulator
    def __init__(self, emu, bus, workdir, **kw):
        self.emu = emu
        self.node = stm32_emu.CanNode(bus, "sensor")
        sensor_sim.SensorSim.__init__(
            self, os.path.join(workdir, "sensor_link"), **kw)
        self._power_on(emu.time())
        self.node.on_frame = self._frame
        self._tick()
    def _send_frame(self, can_id, data):
        if not self.silent:
            self.node.send(stm32_emu.CanFrame(can_id, data))
    def _frame(self, frame, now):
        if self.silent or not frame.extended:
            return
        transfer = self.reassembler.feed(frame.can_id, frame.data)
        if transfer is not None:
            self._handle_transfer(transfer, now)
    def _tick(self):
        now = self.emu.time()
        self._update(now)
        delay = min(max(self._next_time(now) - now, 0.0002), 0.02)
        self.emu.after_s(delay, self._tick)

class Extension:
    identify_blob = None
    def __init__(self, elf, workdir, verbose=False, bitrate=CAN_BITRATE
                 , poll_gap=20e-6):
        self.chip = chip = stm32_emu.Stm32H503(verbose=verbose)
        self.emu = emu = chip.emu
        emu.load_elf(elf)
        emu.reset()
        self.port = port = stm32_emu.UsbHost(emu, chip.usb, poll_gap=poll_gap)
        self.host = host = emu_host.KlipperHost(emu, port)
        self.bus = stm32_emu.CanBus(emu, bitrate)
        self.fdcan = chip.fdcan
        # PC15 switches the transceiver of the board on (low)
        self.fdcan.connect(self.bus, 'PB6', 'PB5', 9, enable=('PC15', 0))
        emu.run(until=lambda: port.configured or port.error
                , max_duration=1.)
        check(port.configured, "The USB host found no serial port: %s"
              % (port.error,))
        if Extension.identify_blob is None:
            host.identify()
            Extension.identify_blob = host.identify_blob
        else:
            host.load_identify(Extension.identify_blob)
            # Something to answer: the first packets go out in pairs
            host.clock()
        self.freq = host.config['CLOCK_FREQ']
        self.partial = None
    def ticks(self, seconds):
        return int(round(seconds * self.freq))
    def mcu_clock(self):
        return int(self.emu.cycles - self.emu.cyccnt_base) & 0xffffffff
    def clock_time(self, clock):
        # The time (of the emulator) of a clock value of the firmware
        return self.emu.time() - (((self.mcu_clock() - clock) & 0xffffffff)
                                  / float(self.freq))
    def setup_can(self, bitrate=CAN_BITRATE, transceiver=True):
        host = self.host
        host.send("allocate_oids count=2")
        host.send("config_canfd_port oid=0 bitrate=%d" % (bitrate,))
        if transceiver:
            host.send("config_digital_out oid=1 pin=PC15 value=0"
                      " default_value=1 max_duration=0")
        host.send("finalize_config crc=0")
        # The controller joins the bus after 11 bit times
        host.run(15. / bitrate)
    def can_send(self, *frames):
        self.host.send(*["canfd_port_send oid=0 id=%d data=%s"
                         % (can_id, bytes(data).hex())
                         for can_id, data in frames])
    def can_status(self):
        res = self.host.query("query_canfd_port_status oid=0"
                              , "canfd_port_status")
        hw = res['hw_status']
        return {'rx_lost': res['rx_lost'], 'tx_dropped': res['tx_dropped']
                , 'tec': hw & 0xff, 'rec': (hw >> 8) & 0x7f
                , 'passive': bool(hw & (1 << 16))
                , 'warning': bool(hw & (1 << 17))
                , 'bus_off': bool(hw & (1 << 18))}
    def frames(self):
        # The frames that the host was told of: (clock, id, data, time
        # of the last message)
        res = []
        for m in self.host.take("canfd_port_rx"):
            key = (m['clock'], m['id'], m['len'])
            if m['offset']:
                check(self.partial is not None and self.partial[0] == key
                      and len(self.partial[1]) == m['offset']
                      , "A piece of a frame without its start: %s" % (m,))
                data = self.partial[1] + m['data']
            else:
                check(self.partial is None, "A frame without its end")
                data = m['data']
            self.partial = None
            if len(data) < m['len']:
                self.partial = (key, data)
                continue
            check(len(data) == m['len'], "Too much data: %s" % (m,))
            res.append((m['clock'], m['id'], data, m['#time']))
        return res
    def bus_frames(self, sender=None, result='ok'):
        return [(start, end, frame) for start, end, frame, node, res
                in self.bus.log
                if res == result and (sender is None or node is sender)]
    def problems(self):
        return list(self.emu.problems)

class ExtensionTests:
    def __init__(self, args, workdir):
        self.args = args
        self.workdir = workdir
        self.sessions = 0
    def board(self, **kw):
        self.sessions += 1
        return Extension(self.args.h503, self.workdir, self.args.verbose
                         , **kw)
    def finish(self, xb, expect_problems=()):
        for problem in xb.problems():
            check(any(e in problem for e in expect_problems)
                  , "The models report: %s" % (problem,))
        used, size = xb.emu.stack_use()
        check(used < size - 128, "Stack: %d of %d bytes used" % (used, size))
        check(xb.host.bad_blocks == 0, "Damaged messages from the firmware")
        self.stack = max(getattr(self, 'stack', 0), used)

    def _check_shutdown(self, xb, reason):
        host = xb.host
        res = host.wait_for("shutdown", timeout=0.05)
        check(res.get('static_string_id') == reason, "Shutdown: %s" % (res,))
        host.take()
        check(host.query("get_config", "config")['is_shutdown'] == 1
              , "Not shut down")

    def test_boot(self):
        xb = self.board()
        rcc, emu, host, port = xb.chip.rcc, xb.emu, xb.host, xb.port
        check(rcc.sysclk == 240e6 and rcc.hclk == xb.freq
              , "System clock %d (CLOCK_FREQ is %d)" % (rcc.hclk, xb.freq))
        check(rcc.usb_clk() == 48e6, "USB clock %d" % (rcc.usb_clk(),))
        check(rcc.pclk == [30e6] * 3, "Peripheral clocks %s" % (rcc.pclk,))
        check(port.ids() == (0x1d50, 0x614e) and port.strings['serial']
              , "USB ids %04x:%04x, serial number %s"
              % (port.ids() + (port.strings['serial'],)))
        clock = host.clock()
        now = xb.mcu_clock()
        check(0 < now - clock < xb.ticks(0.002)
              , "get_clock %d at %d" % (clock, now))
        check(host.query("get_config", "config")['is_shutdown'] == 0
              , "Shut down")
        self.finish(xb)
        return ("240MHz from the 24MHz crystal, USB serial port \"%s\""
                % (port.strings['product'],))

    def test_usb(self):
        # Hosts that come back to an endpoint sooner or later, and
        # more data than a packet holds, both ways
        for poll_gap in (2e-6, 100e-6, 1e-3):
            xb = self.board(poll_gap=poll_gap)
            host, port = xb.host, xb.port
            host.identify()
            check(host.identify_blob == Extension.identify_blob
                  , "The identify data differs")
            # Commands and answers that take more than one packet
            first = host.clock()
            res = host.query("identify offset=0 count=40"
                             , "identify_response")
            host.send("identify offset=40 count=40", "get_clock"
                      , "get_clock", "get_clock")
            host.run(0.01)
            check(len(host.take("identify_response")) == 1
                  and len(host.take("clock")) == 3
                  , "Answers to four commands in a block")
            block = b"".join([
                self._block(host, ["debug_nop"] * 40 + ["get_clock"] * 4)
                for i in range(3)])
            check(len(block) > 128, "A short test")
            port.send(block)
            host.run(0.02)
            clocks = [m['clock'] for m in host.take("clock")]
            check(len(clocks) == 12 and clocks == sorted(clocks)
                  and clocks[0] > first
                  , "Answers to 12 commands: %s" % (clocks,))
            check(host.retransmits <= 1, "%d commands were sent again"
                  % (host.retransmits,))
            self.finish(xb)
        return "hosts that poll every 2us to 1ms"
    def _block(self, host, cmds):
        payload = []
        for cmd in cmds:
            payload.extend(host.parser.create_command(cmd))
        block = [emu_host.msgproto.MESSAGE_MIN + len(payload)
                 , host.next_seq | emu_host.msgproto.MESSAGE_DEST] + payload
        block.extend(emu_host.msgproto.crc16_ccitt(block))
        block.append(emu_host.msgproto.MESSAGE_SYNC)
        host.next_seq = (host.next_seq + 1) & 0x0f
        return bytes(block)

    def test_can_setup(self):
        xb = self.board()
        chip, fdcan, rcc = xb.chip, xb.fdcan, xb.chip.rcc
        xb.setup_can()
        timing = fdcan.bit_timing()
        check(timing['clock'] == 48e6 and rcc.get('CCIPR5', 'FDCANSEL') == 1
              , "Clock of the controller: %d Hz" % (timing['clock'],))
        check(all(timing[k] == v for k, v in PRUSA_BIT_TIMING.items())
              , "Bit timing %s" % (timing,))
        check(timing['bitrate'] == CAN_BITRATE
              and timing['sample_point'] == 0.875, "Bit timing %s" % (timing,))
        reg = fdcan.reg
        cccr = fdcan.read32(reg.off['CCCR'])
        # FD frames, no protocol exception handling - as Prusa's
        # firmware sets it - and nothing else
        check(cccr == reg.bit('CCCR', 'FDOE') | reg.bit('CCCR', 'PXHD')
              , "CCCR is 0x%x" % (cccr,))
        check(fdcan.field('RXGFC', 'ANFE') == 0
              and fdcan.field('RXGFC', 'ANFS') >= 2
              and fdcan.field('RXGFC', 'RRFE') and fdcan.field('RXGFC', 'RRFS')
              and not fdcan.field('RXGFC', 'LSS')
              and not fdcan.field('RXGFC', 'LSE')
              , "Filters: 0x%x" % (fdcan.regs['RXGFC'],))
        check(not fdcan.field('TXBC', 'TFQM'), "No transmit fifo")
        for pin in ('PB5', 'PB6'):
            check(chip.pin_mode(pin) == 2 and chip.pin_alt_function(pin) == 9
                  , "%s is not a pin of the controller" % (pin,))
        check(fdcan.on_bus and fdcan.listening(), "Not on the bus")
        status = xb.can_status()
        check(status == {'rx_lost': 0, 'tx_dropped': 0, 'tec': 0, 'rec': 0
                         , 'passive': False, 'warning': False
                         , 'bus_off': False}, "Status %s" % (status,))
        self.finish(xb)
        # Other bit rates
        rates = [250000, 500000, 1000000]
        for bitrate in rates:
            xb = self.board(bitrate=bitrate)
            xb.setup_can(bitrate)
            timing = xb.fdcan.bit_timing()
            check(timing['bitrate'] == bitrate
                  and timing['sample_point'] == 0.875
                  , "Bit timing for %d: %s" % (bitrate, timing))
            node = stm32_emu.CanNode(xb.bus)
            xb.can_send((0x123456, b"\x01\x02"))
            xb.host.run(0.002)
            check(len(node.received) == 1, "No frame at %d bit/s" % (bitrate,))
            self.finish(xb)
        # One that the clock of the controller can not make
        xb = self.board()
        xb.host.send("allocate_oids count=1")
        xb.host.send("config_canfd_port oid=0 bitrate=123456")
        self._check_shutdown(xb, "Unsupported canfd_port bitrate")
        self.finish(xb)
        return ("%d bit/s as Prusa's firmware sets it; %s too"
                % (CAN_BITRATE, ", ".join(str(r) for r in rates)))

    def test_can_receive(self):
        xb = self.board()
        host, bus = xb.host, xb.bus
        xb.setup_can()
        node = stm32_emu.CanNode(bus)
        Frame = stm32_emu.CanFrame
        sent = []
        for i, length in enumerate(stm32_emu.CAN_DLC_LEN):
            frame = Frame(0x1f000000 | (i * 0x10203), can_test_data(length, i))
            sent.append(frame)
            node.send(frame)
        # Frames that the port does not forward: 11 bit identifiers and
        # requests for a frame
        node.send(Frame(0x123, b"\x01\x02", extended=False))
        node.send(Frame(0x1234, b"", rtr=True, fd=False))
        # A frame in the classic format
        classic = Frame(0x00abcdef, b"\x11\x22\x33", fd=False)
        sent.append(classic)
        node.send(classic)
        host.run(0.2)
        check(not node.queue, "Frames that nothing acknowledged")
        got = xb.frames()
        check(len(got) == len(sent), "%d of %d frames arrived"
              % (len(got), len(sent)))
        on_bus = {id(frame): end for start, end, frame in xb.bus_frames(node)}
        latest = 0.
        for (clock, can_id, data, when), frame in zip(got, sent):
            check(can_id == frame.can_id and data == frame.data
                  , "Frame %s arrived as %x %s" % (frame, can_id, data.hex()))
            delay = xb.clock_time(clock) - on_bus[id(frame)]
            check(0. <= delay < 20e-6, "Frame %s got a time %.1fus after its"
                  " end" % (frame, delay * 1e6))
            latest = max(latest, delay)
        status = xb.can_status()
        check(status['rx_lost'] == 0 and status['rec'] == 0
              , "Status %s" % (status,))
        self.finish(xb)
        return ("all %d frame lengths; time of a frame at most %.1fus after"
                " its end" % (len(stm32_emu.CAN_DLC_LEN), latest * 1e6))

    def test_can_send(self):
        xb = self.board()
        host, bus = xb.host, xb.bus
        xb.setup_can()
        node = stm32_emu.CanNode(bus)
        sent = []
        # (a message to the micro-controller has no room for 64 bytes)
        lengths = [l for l in stm32_emu.CAN_DLC_LEN if l <= HOST_MAX_SEND]
        for i, length in enumerate(lengths):
            frame = (0x1e000000 | (i * 0x30201), can_test_data(length, i + 3))
            sent.append(frame)
            xb.can_send(frame)
            host.run(0.006)
        # As many as the controller holds, one right after the other
        burst = [(0x0c0ffee, bytes([i])) for i in range(3)]
        xb.can_send(*burst)
        sent.extend(burst)
        host.run(0.01)
        got = [frame for when, frame in node.received]
        check(len(got) == len(sent), "%d of %d frames on the bus"
              % (len(got), len(sent)))
        for frame, (can_id, data) in zip(got, sent):
            check(frame.can_id == can_id and frame.data == data
                  and frame.extended and frame.fd and not frame.brs
                  and not frame.rtr
                  , "Frame %x %s on the bus as %s"
                  % (can_id, data.hex(), frame))
        status = xb.can_status()
        check(status['tx_dropped'] == 0 and status['tec'] == 0
              , "Status %s" % (status,))
        check(not xb.frames(), "The port heard its own frames")
        # A length that no frame has
        xb.can_send((0x123, bytes(9)))
        self._check_shutdown(xb, "Invalid canfd_port frame length")
        self.finish(xb)
        return "frames of up to %d bytes" % (lengths[-1],)

    def test_can_traffic(self):
        # Both ways at once, as fast as the bus goes
        xb = self.board()
        host, bus = xb.host, xb.bus
        xb.setup_can()
        node = stm32_emu.CanNode(bus)
        Frame = stm32_emu.CanFrame
        to_host = [Frame(0x10000000 + i, can_test_data((i * 5) % 9, i))
                   for i in range(60)]
        to_host += [Frame(0x10000100 + i, can_test_data(64, i))
                    for i in range(20)]
        for frame in to_host:
            node.send(frame)
        to_bus = []
        for i in range(40):
            # A frame for every two that the port forwards: its fifo
            # holds three
            frame = (0x08000000 + i, can_test_data((i * 3) % 9, i + 9))
            to_bus.append(frame)
            xb.can_send(frame)
            end = len(bus.log) + 2
            xb.emu.run(until=lambda: len(bus.log) >= end, max_duration=0.1)
        host.run(0.2)
        got = xb.frames()
        check([(i, d) for c, i, d, w in got]
              == [(f.can_id, f.data) for f in to_host]
              , "%d of %d frames arrived (in order)"
              % (len(got), len(to_host)))
        check([(f.can_id, f.data) for w, f in node.received] == to_bus
              , "%d of %d frames sent (in order)"
              % (len(node.received), len(to_bus)))
        clocks = [xb.clock_time(c) for c, i, d, w in got]
        ends = [end for start, end, frame in xb.bus_frames(node)]
        worst = max(c - e for c, e in zip(clocks, ends))
        check(min(c - e for c, e in zip(clocks, ends)) >= 0. and worst < 50e-6
              , "Time of a frame up to %.1fus after its end" % (worst * 1e6,))
        status = xb.can_status()
        check(status['rx_lost'] == 0 and status['tx_dropped'] == 0
              and status['tec'] == 0 and status['rec'] == 0
              , "Status %s" % (status,))
        self.finish(xb)
        return "%d frames in, %d out" % (len(to_host), len(to_bus))

    def test_can_soak(self):
        # Random traffic both ways on a bus that destroys some frames
        rnd = random.Random(503)
        xb = self.board()
        host, bus = xb.host, xb.bus
        xb.setup_can()
        node = stm32_emu.CanNode(bus)
        to_host, to_bus = [], []
        errors = 0
        for i in range(400):
            action = rnd.random()
            if action < 0.45:
                frame = stm32_emu.CanFrame(
                    0x10000000 | (rnd.getrandbits(12) << 12) | i
                    , bytes(rnd.getrandbits(8) for j in range(
                        rnd.choice(stm32_emu.CAN_DLC_LEN))))
                to_host.append((frame.can_id, frame.data))
                node.send(frame)
            elif action < 0.85:
                if len(to_bus) - len(node.received) < 3:
                    frame = (0x08000000 | (rnd.getrandbits(12) << 12) | i
                             , bytes(rnd.getrandbits(8) for j in range(
                                 rnd.choice(stm32_emu.CAN_DLC_LEN[:15]))))
                    to_bus.append(frame)
                    xb.can_send(frame)
            elif action < 0.92 and not bus.corrupt:
                bus.corrupt = rnd.randrange(1, 4)
                errors += bus.corrupt
            host.run(rnd.uniform(0., 0.004))
        host.run(0.5)
        got = [(i, d) for c, i, d, w in xb.frames()]
        check(got == to_host, "%d of %d frames arrived (in order)"
              % (len(got), len(to_host)))
        check([(f.can_id, f.data) for w, f in node.received] == to_bus
              , "%d of %d frames sent (in order)"
              % (len(node.received), len(to_bus)))
        status = xb.can_status()
        check(status['rx_lost'] == 0 and status['tx_dropped'] == 0
              and not status['bus_off'], "Status %s" % (status,))
        destroyed = len(xb.bus_frames(result='error'))
        check(destroyed == errors, "%d of %d errors happened"
              % (destroyed, errors))
        self.finish(xb)
        return ("%d frames in, %d out, %d destroyed on the bus and sent again"
                % (len(to_host), len(to_bus), destroyed))

    def test_can_overflow(self):
        # A host that does not take what the port has for it
        xb = self.board()
        host, bus, port = xb.host, xb.bus, xb.port
        xb.setup_can()
        node = stm32_emu.CanNode(bus)
        port.set_reading(False)
        count = 30
        for i in range(count):
            node.send(stm32_emu.CanFrame(0x15000000 + i, bytes([i])))
        xb.emu.run(0.05)
        check(not node.queue and not host.take()
              , "The frames are not all sent")
        port.set_reading(True)
        host.run(0.02)
        got = xb.frames()
        status = xb.can_status()
        # The port counts the frames that it had no room for.  Those
        # that the console had no room for are lost without a trace
        # (see README.md).
        check(0 < len(got) < count and status['rx_lost'] < count
              , "%d frames arrived and %d are reported lost, of %d"
              % (len(got), status['rx_lost'], count))
        ids = [i - 0x15000000 for c, i, d, w in got]
        check(ids == sorted(ids) and all(d == bytes([i]) for i, (c, x, d, w)
                                         in zip(ids, got))
              , "Frames after the overflow: %s" % (ids,))
        # And all is well after it
        node.send(stm32_emu.CanFrame(0x15000100, b"\xaa\x55"))
        host.run(0.005)
        got2 = xb.frames()
        check(len(got2) == 1 and got2[0][2] == b"\xaa\x55"
              , "A frame after the overflow: %s" % (got2,))
        self.finish(xb)
        return ("%d of %d frames lost, %d of them counted by the port"
                % (count - len(got), count, status['rx_lost']))

    def test_can_alone(self):
        # Nothing on the bus acknowledges the frames
        xb = self.board()
        host, bus, fdcan = xb.host, xb.bus, xb.fdcan
        xb.setup_can()
        xb.can_send((0x111, b"\x01"), (0x112, b"\x02"))
        host.run(0.05)
        status = xb.can_status()
        check(status['passive'] and status['tec'] == 128
              and not status['bus_off'] and status['tx_dropped'] == 0
              , "Status with no other node: %s" % (status,))
        tries = len(xb.bus_frames(fdcan, 'noack'))
        check(tries > 16 and not xb.bus_frames(fdcan, 'ok')
              , "%d attempts on the bus" % (tries,))
        # More than the controller holds
        xb.can_send(*[(0x120 + i, bytes([i])) for i in range(5)])
        status = xb.can_status()
        check(status['tx_dropped'] == 4, "Status with a full fifo: %s"
              % (status,))
        # A while later the frames are given up
        host.run(0.15)
        status = xb.can_status()
        check(status['tx_dropped'] == 7, "Status after the time of the"
              " frames: %s" % (status,))
        last = max(end for start, end, frame in xb.bus_frames(fdcan, 'noack'))
        host.run(0.05)
        check(max(end for start, end, frame
                  in xb.bus_frames(fdcan, 'noack') + xb.bus_frames(
                      fdcan, 'aborted')) == last
              , "Attempts after the frames were given up")
        # Now a device is plugged in: it must not get the old frames
        node = stm32_emu.CanNode(bus)
        host.run(0.05)
        check(not node.received, "Old frames: %s" % (node.received,))
        xb.can_send((0x200, b"\x42"))
        host.run(0.02)
        check([(f.can_id, f.data) for w, f in node.received]
              == [(0x200, b"\x42")], "Frames: %s" % (node.received,))
        node.send(stm32_emu.CanFrame(0x300, b"\x24"))
        host.run(0.01)
        got = xb.frames()
        check(len(got) == 1 and got[0][1:3] == (0x300, b"\x24")
              , "Received: %s" % (got,))
        status = xb.can_status()
        check(status['tx_dropped'] == 7 and status['tec'] < 128
              and status['rx_lost'] == 0, "Status at the end: %s" % (status,))
        self.finish(xb)
        return ("%d attempts, then the frames were given up after %.0fms"
                % (tries, (last - xb.bus_frames(fdcan, 'noack')[0][0]) * 1e3))

    def test_can_bus_off(self):
        # A bus on which every frame is destroyed, for a while
        xb = self.board()
        host, bus, fdcan = xb.host, xb.bus, xb.fdcan
        xb.setup_can()
        node = stm32_emu.CanNode(bus)
        bus.corrupt = -1
        xb.can_send((0x111, b"\x01"))
        host.run(0.05)
        status = xb.can_status()
        check(status['bus_off'], "Status on a broken bus: %s" % (status,))
        tries = len(xb.bus_frames(fdcan, 'error'))
        check(tries == 32, "%d attempts before the controller gave up"
              % (tries,))
        # The bus is repaired
        bus.corrupt = 0
        host.run(0.2)
        status = xb.can_status()
        check(not status['bus_off'] and status['tec'] == 0
              and status['tx_dropped'] == 1
              , "Status on the repaired bus: %s" % (status,))
        check(not node.received, "An old frame: %s" % (node.received,))
        xb.can_send((0x222, b"\x02"))
        node.send(stm32_emu.CanFrame(0x333, b"\x03"))
        host.run(0.02)
        got = xb.frames()
        check([(f.can_id, f.data) for w, f in node.received]
              == [(0x222, b"\x02")] and len(got) == 1
              and got[0][1:3] == (0x333, b"\x03")
              , "After the repair: sent %s, received %s"
              % (node.received, got))
        self.finish(xb)
        return "off the bus after %d attempts, back on it by itself" % (tries,)

    def test_can_transceiver(self):
        # The transceiver of the board is off until PC15 is driven low
        xb = self.board()
        host, bus, fdcan = xb.host, xb.bus, xb.fdcan
        host.send("allocate_oids count=2")
        host.send("config_canfd_port oid=0 bitrate=%d" % (CAN_BITRATE,))
        host.send("finalize_config crc=0")
        node = stm32_emu.CanNode(bus)
        node.send(stm32_emu.CanFrame(0x100, b"\x01"))
        xb.can_send((0x111, b"\x01"))
        host.run(0.05)
        status = xb.can_status()
        check(status['bus_off'] and not node.received and not xb.frames()
              , "Status with the transceiver off: %s" % (status,))
        self.finish(xb, expect_problems=("transceiver",))
        return "nothing gets through, and the port reports \"bus off\""

    def test_sensor(self):
        # The traffic of the tool offset sensor, with the host side of
        # the protocol played by this test
        xb = self.board()
        host, bus, emu = xb.host, xb.bus, xb.emu
        xb.setup_can()
        signal = lambda now, late: 0x400000 + int(1000. * now)
        sensor = EmuSensor(emu, bus, self.workdir, signal=signal)
        reassembler = cy.Reassembler()
        tids = {}
        def send(can_id, payload):
            tid = tids.get(can_id, 0)
            tids[can_id] = (tid + 1) & cy.TRANSFER_ID_MASK
            frames = cy.make_frames(payload, tid)
            xb.can_send(*[(can_id, frame) for frame in frames])
        samples = []
        sequences = []
        stamps = []
        configured = False
        next_heartbeat = 0.
        end = emu.time() + 5.
        while emu.time() < end:
            host.run(0.005)
            now = emu.time()
            if now >= next_heartbeat:
                next_heartbeat = now + 1.
                send(cy.message_id(cy.PRIORITY_NOMINAL, cy.SUBJECT_HEARTBEAT
                                   , MASTER_NODE)
                     , cy.encode_heartbeat(int(now)))
            for clock, can_id, data, when in xb.frames():
                transfer = reassembler.feed(can_id, data)
                if transfer is None:
                    continue
                cid = transfer.can_id
                if cid.is_service:
                    continue
                if cid.anonymous and cid.port == cy.SUBJECT_PNP_ALLOCATION:
                    wanted, unique_id = cy.decode_allocation(transfer.payload)
                    send(cy.message_id(cy.PRIORITY_NOMINAL
                                       , cy.SUBJECT_PNP_ALLOCATION
                                       , MASTER_NODE)
                         , cy.encode_allocation(SENSOR_NODE, unique_id))
                    configured = False
                elif cid.port == cy.TOS_SUBJECT_STATUS and not configured:
                    configured = True
                    send(cy.service_id(cy.PRIORITY_NOMINAL
                                       , cy.TOS_SERVICE_CONFIG, True
                                       , SENSOR_NODE, MASTER_NODE)
                         , cy.tos_encode_config(True, False))
                elif cid.port == cy.TOS_SUBJECT_DATA[0]:
                    seq, period, values = cy.tos_decode_data(transfer.payload)
                    sequences.append(seq)
                    samples.extend(values)
                    stamps.append(xb.clock_time(clock))
        check(sensor.allocations == 2 and sensor.app_starts == 1
              and sensor.config_log == [(True, False)]
              and sensor.master_heartbeats >= 4
              , "Sensor: %d allocations, %d starts, config %s, %d heartbeats"
              % (sensor.allocations, sensor.app_starts, sensor.config_log
                 , sensor.master_heartbeats))
        check(len(sequences) >= 20 and len(sequences) >= sensor.frames_sent - 1
              and sequences == [i & 0xff for i in range(len(sequences))]
              , "%d of %d frames of samples: %s"
              % (len(sequences), sensor.frames_sent, sequences))
        steps = [b - a for a, b in zip(samples, samples[1:])]
        check(min(steps) >= 0 and max(steps) < 10, "Samples: %s" % (steps,))
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        period = (sensor_sim.SAMPLE_PERIOD_US * 1e-6 * sensor.clock_scale
                  * sensor_sim.SAMPLES_PER_FRAME)
        check(all(abs(gap - period) < 0.004 for gap in gaps)
              , "Frames of samples every %.1fms to %.1fms (the sensor sends"
              " one every %.1fms)" % (min(gaps) * 1e3, max(gaps) * 1e3
                                      , period * 1e3))
        status = xb.can_status()
        check(status['rx_lost'] == 0 and status['tx_dropped'] == 0
              and status['tec'] == 0 and status['rec'] == 0
              , "Status %s" % (status,))
        self.finish(xb)
        return ("%d samples in %d frames, one every %.1fms"
                % (len(samples), len(sequences), period * 1e3))

    def tests(self):
        return [self.test_boot, self.test_usb, self.test_can_setup
                , self.test_can_receive, self.test_can_send
                , self.test_can_traffic, self.test_can_soak
                , self.test_can_overflow
                , self.test_can_alone, self.test_can_bus_off
                , self.test_can_transceiver, self.test_sensor]
    def summary(self):
        return ("%d boots of the firmware, at most %d bytes of stack used"
                % (self.sessions, getattr(self, 'stack', 0)))


######################################################################
# Startup
######################################################################

def run_tests(suite, name, args):
    failed = 0
    for test in suite.tests():
        test_name = "%s %s" % (name, test.__name__[5:])
        if args.only and args.only not in test_name:
            continue
        start = time.monotonic()
        try:
            info = test()
        except (TestFailure, emu_host.HostError
                , cortexm_emu.EmuFault) as e:
            failed += 1
            print("FAIL %s: %s" % (test_name, e))
            if args.stop:
                break
        else:
            print("ok   %s (%.1fs)%s" % (test_name, time.monotonic() - start
                                       , ": " + info if info else ""))
        sys.stdout.flush()
    print("     %s: %s" % (name, suite.summary()))
    return failed

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--f427", help="klipper.elf of the xBuddy board"
                        " (built with a serial console on USART1)")
    parser.add_argument("--h503", help="klipper.elf of the extension board")
    parser.add_argument("--only", help="only run tests matching this text")
    parser.add_argument("--stop", action="store_true",
                        help="stop at the first failure")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    workdir = tempfile.mkdtemp(prefix="indx_emu_")
    failed = 0
    if args.f427:
        failed += run_tests(XBuddyTests(args, workdir), "xbuddy", args)
    if args.h503:
        failed += run_tests(ExtensionTests(args, workdir), "extension", args)
    print("FAILED" if failed else "PASSED")
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
