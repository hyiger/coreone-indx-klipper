#!/usr/bin/env python3
# Check the peripheral models of the emulator with drivers that are
# known to work on the real boards
#
# The models of stm32_emu.py are written from the reference manuals -
# by the same reading that wrote the drivers they are meant to test. To
# have a second opinion, this runs code that works on hardware on the
# same models:
#
#   STM32H503   The CAN FD driver and the clock setup of Prusa's
#               firmware for the xBuddy extension board (hal_pub.cpp,
#               hal_clock.cpp) on ST's HAL, unchanged, in a small
#               program (prusa_hal_xcheck_h5.cpp).
#   STM32F427   ST's HAL drivers for the USART and its DMA streams, set
#               up as Prusa's firmware for the xBuddy sets up the bus
#               of the tool heads (prusa_hal_xcheck_f4.c).
#
# The models must find no fault with that code, and it must work on
# them. Given the firmware images of the port (as for run_emu_test.py),
# the registers that the port's drivers set are compared with what the
# proven code sets.
#
#   prusa_hal_xcheck.py /path/to/Prusa-Firmware-Buddy [--h503 klipper.elf]
#                       [--f427 klipper.elf] [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, os, subprocess, sys, tempfile, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy", "extras"))
import cortexm_emu, stm32_emu
import run_emu_test
from run_emu_test import TestFailure, check

CMSIS = "lib/Drivers/CMSIS"
PROGRAMS = {
    'h503': {
        'main': "prusa_hal_xcheck_h5.cpp",
        'flags': ["-mcpu=cortex-m33", "-DSTM32H503xx"],
        'include': ["src/puppy/xbuddy_extension/config/hal",
                    "lib/Drivers/stm32h5xx_hal_driver/Inc",
                    CMSIS + "/Device/ST/STM32H5xx/Include",
                    CMSIS + "/Include",
                    "src/module/utils/byte_utils/include",
                    "src/puppy/xbuddy_extension"],
        'sources': ["lib/Drivers/stm32h5xx_hal_driver/Src/"
                    + "stm32h5xx_hal_%s.c" % (n,)
                    for n in ("fdcan", "gpio", "cortex")]
                   + ["src/puppy/xbuddy_extension/hal_pub.cpp",
                      "src/puppy/xbuddy_extension/hal_clock.cpp"],
    },
    'f427': {
        'main': "prusa_hal_xcheck_f4.c",
        'flags': ["-mcpu=cortex-m4", "-DSTM32F427xx"],
        'include': ["include/stm32f4_hal",
                    "lib/Drivers/stm32f4xx_hal_driver/Inc",
                    "lib/Drivers/stm32f4xx_hal_driver/Inc/Legacy",
                    CMSIS + "/Device/ST/STM32F4xx/Include",
                    CMSIS + "/Include"],
        'sources': ["lib/Drivers/stm32f4xx_hal_driver/Src/stm32f4xx_hal%s.c"
                    % (n,) for n in ("", "_uart", "_dma", "_gpio", "_cortex",
                                     "_rcc")],
    },
}

def run(cmd, what):
    res = subprocess.run(cmd, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, universal_newlines=True)
    if res.returncode:
        sys.stdout.write(res.stdout)
        print("FAIL " + what)
        sys.exit(1)

def build(prusa_dir, workdir, chip):
    prog = PROGRAMS[chip]
    out = os.path.join(workdir, "hal_" + chip)
    os.mkdir(out)
    flags = ["-mthumb", "-Os", "-g", "-ffunction-sections",
             "-fdata-sections", "-DUSE_HAL_DRIVER"] + prog['flags']
    for inc in prog['include']:
        flags += ["-I", os.path.join(prusa_dir, inc)]
    objs = []
    sources = ([(os.path.join(TEST_DIR, n), ["-Wall"])
                for n in ("prusa_hal_xcheck_start.c", prog['main'])]
               + [(os.path.join(prusa_dir, n), ["-w"])
                  for n in prog['sources']])
    for src, warn in sources:
        obj = os.path.join(out, os.path.basename(src) + ".o")
        if src.endswith(".cpp"):
            cmd = ["arm-none-eabi-g++", "-std=c++23", "-fno-exceptions",
                   "-fno-rtti"]
        else:
            cmd = ["arm-none-eabi-gcc", "-std=gnu11"]
        run(cmd + flags + warn + ["-c", src, "-o", obj], "compiling " + src)
        objs.append(obj)
    elf = os.path.join(out, "xcheck.elf")
    run(["arm-none-eabi-g++"] + flags
        + ["-nostartfiles", "--specs=nano.specs", "--specs=nosys.specs",
           "-Wl,--gc-sections", "-T",
           os.path.join(TEST_DIR, "prusa_hal_xcheck.ld")]
        + objs + ["-o", elf], "linking")
    return elf

class Program:
    # One of the programs in its chip
    def start(self):
        emu = self.emu
        emu.run(until=lambda: self.var('state') or self.var('failed')
                , max_duration=0.1)
        check(self.var('state') == 1 and not self.var('failed')
              , "The program did not start (state %d, failed 0x%x, at %s)"
              % (self.var('state'), self.var('failed'), emu.where(emu.pc)))
    def var(self, name):
        return self.emu.read_var('xcheck_' + name)
    def finish(self):
        emu = self.emu
        check(not emu.problems, "The models report: %s"
              % ("; ".join(emu.problems),))
        check(not self.var('failed'), "The program gave up (0x%x)"
              % (self.var('failed'),))
        used, size = emu.stack_use()
        check(used < size - 256, "Stack: %d of %d bytes used" % (used, size))


######################################################################
# STM32H503: FDCAN
######################################################################

ID_BURST, ID_USE_IRQ = 0x1fff0000, 0x1fff0001
# The registers that decide how the controller behaves on the bus
FDCAN_COMPARE = [('NBTP', None), ('RXGFC', None), ('TXBC', 'TFQM')]
FDCAN_CCCR_COMPARE = ['FDOE', 'BRSE', 'DAR', 'MON', 'TEST', 'ASM', 'TXP',
                      'EFBI', 'PXHD', 'NISO']

class H5Program(Program):
    def __init__(self, elf):
        self.chip = chip = stm32_emu.Stm32H503()
        self.emu = emu = chip.emu
        emu.load_elf(elf)
        emu.reset()
        self.bus = stm32_emu.CanBus(emu, run_emu_test.CAN_BITRATE)
        self.fdcan = chip.fdcan
        self.fdcan.connect(self.bus, 'PB6', 'PB5', 9, enable=('PC15', 0))
        self.peer = stm32_emu.CanNode(self.bus, "peer")
    def sent(self):
        # The frames that the program put on the bus
        return [(start, end, frame)
                for start, end, frame, node, res in self.bus.log
                if node is self.fdcan and res == 'ok']

class H5Tests:
    def __init__(self, args, elf):
        self.args = args
        self.elf = elf
    def tests(self):
        return [self.test_setup, self.test_frames, self.test_fifo_full
                , self.test_interrupt]
    def summary(self):
        return ("Prusa's hal_pub.cpp and hal_clock.cpp on ST's HAL, on the"
                " model of the STM32H503")

    def test_setup(self):
        p = H5Program(self.elf)
        p.start()
        rcc, fdcan = p.chip.rcc, p.fdcan
        check(rcc.sysclk == 240e6 and rcc.pclk == [30e6] * 3
              and rcc.fdcan_clk() == 48e6
              , "Clocks: system %d, peripherals %s, FDCAN %d"
              % (rcc.sysclk, rcc.pclk, rcc.fdcan_clk()))
        timing = fdcan.bit_timing()
        for name, value in run_emu_test.PRUSA_BIT_TIMING.items():
            check(timing[name] == value, "Bit timing: %s" % (timing,))
        p.emu.run(0.001)
        check(fdcan.on_bus, "The controller did not join the bus")
        p.finish()
        info = "%d bit/s, sample point %.1f%%" % (
            timing['bitrate'], timing['sample_point'] * 100.)
        if not self.args.h503:
            return info
        # The driver of the port must set the controller up the same way
        xb = run_emu_test.Extension(self.args.h503, None)
        xb.setup_can()
        theirs, ours = fdcan, xb.fdcan
        diff = []
        for reg, field in FDCAN_COMPARE:
            if field is None:
                a, b = theirs.regs.get(reg, 0), ours.regs.get(reg, 0)
            else:
                a, b = theirs.field(reg, field), ours.field(reg, field)
            if a != b:
                diff.append("%s%s: 0x%x, the port 0x%x"
                            % (reg, "." + field if field else "", a, b))
        for field in FDCAN_CCCR_COMPARE:
            bit = theirs.reg.bit('CCCR', field)
            if (theirs.cccr ^ ours.cccr) & bit:
                diff.append("CCCR.%s: %d, the port %d"
                            % (field, bool(theirs.cccr & bit)
                               , bool(ours.cccr & bit)))
        check(theirs.ckdiv == ours.ckdiv and theirs.bit_timing() ==
              ours.bit_timing(), "The port sets another bit timing: %s"
              % (ours.bit_timing(),))
        check(not diff, "The port sets the controller up differently: %s"
              % ("; ".join(diff),))
        for pin in ('PB5', 'PB6', 'PC15'):
            a, b = [(c.pin_mode(pin), c.pin_alt_function(pin)
                     , c.pin_level(pin)) for c in (p.chip, xb.chip)]
            check(a[0] == b[0] and (a[0] != 2 or a[1] == b[1])
                  and (a[0] != 1 or a[2] == b[2])
                  , "Pin %s: %s, the port %s" % (pin, a, b))
        return info + "; the port sets the same registers"

    def test_frames(self):
        # The peer is sending when the program starts: the controller
        # has to find its way into a busy bus
        p = H5Program(self.elf)
        frames = [(0x100 + n * 16, run_emu_test.can_test_data(n, n))
                  for n in stm32_emu.CAN_DLC_LEN]
        for can_id, data in frames:
            p.peer.send(stm32_emu.CanFrame(can_id, data))
        p.start()
        p.emu.run(until=lambda: len(p.peer.received) == len(frames)
                  , max_duration=0.5)
        got = [f for t, f in p.peer.received]
        check(len(got) == len(frames), "%d of %d frames came back"
              % (len(got), len(frames)))
        for frame, (can_id, data) in zip(got, frames):
            check(frame.can_id == can_id + 1 and frame.extended and frame.fd
                  and not frame.brs
                  and frame.data == bytes(b ^ 0xff for b in data)
                  , "Frame %x %s came back as %s"
                  % (can_id, data.hex(), frame))
        check((p.var('received'), p.var('sent'), p.var('refused'))
              == (len(frames), len(frames), 0)
              , "The program counts %d received, %d sent, %d refused"
              % (p.var('received'), p.var('sent'), p.var('refused')))
        check(p.fdcan.tec == 0 and p.fdcan.rec == 0, "Error counters %d/%d"
              % (p.fdcan.tec, p.fdcan.rec))
        p.finish()
        return "%d frames of every length there and back" % (len(frames),)

    def test_fifo_full(self):
        # The driver says so when the three places of the Tx fifo are
        # taken, and the frames leave in the order they were queued
        p = H5Program(self.elf)
        p.start()
        p.peer.send(stm32_emu.CanFrame(ID_BURST, bytes([8])))
        p.emu.run(0.02)
        sent = [f for start, end, f in p.sent()]
        check((p.var('sent'), p.var('refused')) == (3, 5)
              , "%d frames taken, %d refused" % (p.var('sent')
                                                 , p.var('refused')))
        check([f.data[0] for f in sent] == [0, 1, 2]
              and all(f.can_id == ID_BURST + 0x100 for f in sent)
              , "On the bus: %s" % (sent,))
        p.finish()
        return "3 of 8 frames taken, in order on the bus"

    def test_interrupt(self):
        p = H5Program(self.elf)
        p.start()
        p.peer.send(stm32_emu.CanFrame(ID_USE_IRQ))
        p.emu.run(until=lambda: p.var('state') == 2, max_duration=0.01)
        check(p.var('state') == 2, "No answer to the command")
        p.emu.run(0.001)
        check(p.emu.sleeping, "The program does not sleep")
        count = 5
        for i in range(count):
            p.peer.send(stm32_emu.CanFrame(0x200 + i, bytes([i] * 8)))
            p.emu.run(0.002 if i < 3 else 0.)
        p.emu.run(0.02)
        check(len(p.peer.received) == count and p.emu.sleeping
              , "%d of %d frames came back" % (len(p.peer.received), count))
        # The flag of the frames that were fetched without interrupt
        # is still set when the interrupt is enabled: one more
        irqs = p.var('irqs')
        check(2 <= irqs <= count + 1, "%d interrupts" % (irqs,))
        p.finish()
        return "%d frames announced by %d interrupts" % (count, irqs)


######################################################################
# STM32F427: USART6 with DMA on the RS-485 bus
######################################################################

# As in prusa_hal_xcheck_f4.c
F4_LENGTHS = [1, 2, 5, 24, 32, 7, 57, 64, 3, 61, 100, 31, 33, 0xff, 8, 200,
              16]
F4_NO_ANSWER = 0xff
# What decides how a stream moves data
DMA_COMPARE = ['CHSEL', 'DIR_0', 'DIR_1', 'PINC', 'MINC', 'PSIZE', 'MSIZE',
               'PFCTRL', 'DBM']

def f4_request(index):
    length = F4_LENGTHS[index]
    return bytes((length + index * 17 + j * 3) & 0xff for j in range(length))

class F4Device:
    # Answers with what it got, inverted
    def handle_frame(self, frame):
        if len(frame) == F4_NO_ANSWER:
            return None
        return bytes(b ^ 0xff for b in frame)

class F4Program(Program):
    def __init__(self, elf):
        self.chip = chip = stm32_emu.Stm32F427()
        self.emu = emu = chip.emu
        emu.load_elf(elf)
        emu.reset()
        self.usart = chip.peripheral('USART6')
        self.bus = stm32_emu.Rs485Bus(emu, chip, self.usart, 'PC6', 'PC7', 8
                                      , baud=run_emu_test.BUS_BAUD)
        self.bus.set_de('PB7')
        self.bus.device = F4Device()

class F4Tests:
    def __init__(self, args, elf):
        self.args = args
        self.elf = elf
    def tests(self):
        return [self.test_setup, self.test_exchanges]
    def summary(self):
        return ("ST's HAL for the USART and DMA, set up as in Prusa's"
                " firmware, on the model of the STM32F427")

    def test_setup(self):
        p = F4Program(self.elf)
        p.start()
        chip, rcc, usart = p.chip, p.chip.rcc, p.usart
        check(rcc.sysclk == 168e6 and rcc.pclk2 == 84e6
              , "Clocks: system %d, APB2 %d" % (rcc.sysclk, rcc.pclk2))
        baud = usart.baud()
        check(abs(baud - run_emu_test.BUS_BAUD) < 0.005 * baud
              , "%.0f baud" % (baud,))
        p.finish()
        info = "%.0f baud" % (baud,)
        if not self.args.f427:
            return info
        # The driver of the port, with the poller of the head running
        workdir = tempfile.mkdtemp(prefix="indx_hal_")
        xb = run_emu_test.XBuddy(self.args.f427, workdir)
        xb.setup_head()
        xb.host.run(0.05)
        check(not xb.problems(), "The models report: %s" % (xb.problems(),))
        ours = xb.usart
        B = usart.B
        frame_bits = B['M'] | B['PCE'] | B['OVER8']
        # (ST's code and the port round the divider differently: 364
        # and 365 for the 364.6 that 230400 baud asks for)
        check(abs(ours.brr - usart.brr) <= 1
              and not (ours.cr1 ^ usart.cr1) & frame_bits
              and ours.cr2 == usart.cr2
              , "USART6: BRR 0x%x CR1 0x%x CR2 0x%x, the port 0x%x 0x%x 0x%x"
              % (usart.brr, usart.cr1, usart.cr2, ours.brr, ours.cr1
                 , ours.cr2))
        diff = []
        for num in (1, 6):
            a, b = chip.dma2.streams[num], xb.chip.dma2.streams[num]
            D = chip.dma2.B
            for name in DMA_COMPARE:
                if (a.cr ^ b.cr) & D[name]:
                    diff.append("stream %d %s: 0x%x, the port 0x%x"
                                % (num, name, a.cr & D[name], b.cr & D[name]))
            if a.par != b.par or a.fcr & 7 != b.fcr & 7:
                diff.append("stream %d: PAR 0x%x FCR 0x%x, the port 0x%x"
                            " 0x%x" % (num, a.par, a.fcr, b.par, b.fcr))
        check(not diff, "The port sets the streams up differently: %s"
              % ("; ".join(diff),))
        for pin in ('PC6', 'PC7', 'PB7'):
            a, b = [(c.pin_mode(pin), c.pin_alt_function(pin))
                    for c in (chip, xb.chip)]
            check(a[0] == b[0] and (a[0] != 2 or a[1] == b[1])
                  , "Pin %s: %s, the port %s" % (pin, a, b))
        return info + "; the port: %.0f baud, same frame, streams and pins" % (
            ours.baud(),)

    def test_exchanges(self):
        p = F4Program(self.elf)
        p.start()
        p.emu.run(until=lambda: p.var('state') == 2 or p.var('failed')
                  , max_duration=2.)
        check(p.var('state') == 2, "The program did not finish (failed 0x%x,"
              " %d exchanges)" % (p.var('failed'), p.var('exchanges')))
        count = len(F4_LENGTHS)
        requests = [f for start, end, f in p.bus.requests]
        check(requests == [f4_request(i) for i in range(count)]
              , "The requests on the bus: %s"
              % ([r.hex() for r in requests],))
        res = tuple(p.var(n) for n in ('exchanges', 'timeouts', 'mismatches'
                                       , 'uart_errors'))
        check(res == (count - 1, 1, 0, 0)
              , "%d good exchanges, %d without answer, %d wrong, %d errors"
              % res)
        usart = p.usart
        check(usart.overruns == 0 and usart.rx_lost == 0
              and p.bus.lost_bytes == 0
              , "Receiver: %d overruns, %d and %d bytes lost"
              % (usart.overruns, usart.rx_lost, p.bus.lost_bytes))
        p.finish()
        return ("%d requests of 1 to 200 bytes answered, received through"
                " a ring of 64 bytes in %d pieces"
                % (count - 1, p.var('rx_events')))


######################################################################
# Startup
######################################################################

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prusa_dir")
    parser.add_argument("--f427", help="klipper.elf of the xBuddy board, to"
                        " compare (built as for run_emu_test.py)")
    parser.add_argument("--h503", help="klipper.elf of the extension board,"
                        " to compare")
    parser.add_argument("--workdir")
    parser.add_argument("--only", help="only run tests matching this text")
    parser.add_argument("--stop", action="store_true",
                        help="stop at the first failure")
    args = parser.parse_args()
    args.verbose = False
    workdir = args.workdir or tempfile.mkdtemp(prefix="indx_hal_")
    failed = run_emu_test.run_tests(
        H5Tests(args, build(args.prusa_dir, workdir, 'h503')), "hal h503"
        , args)
    failed += run_emu_test.run_tests(
        F4Tests(args, build(args.prusa_dir, workdir, 'f427')), "hal f427"
        , args)
    print("FAILED" if failed else "PASSED")
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
