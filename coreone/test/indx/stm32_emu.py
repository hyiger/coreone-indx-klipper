# Register-level models of STM32 peripherals for the firmware tests
#
# These models stand in for the hardware that the drivers of the port
# talk to: the clock tree, the pins, the USART with its DMA streams on
# the STM32F427 of the xBuddy board, and the FDCAN and USB controllers
# of the STM32H503 on the extension board.  They follow the reference
# manuals (RM0090, RM0492) and keep to what those say a driver may rely
# on: where a driver does something the manual forbids (a peripheral
# used with its clock off, a protected register written while it is
# locked, a DMA stream started with its event flags still set, ...) the
# model records a "problem" rather than doing what the driver hoped for.
#
# The register offsets, bit positions, addresses and interrupt numbers
# are read from the chip vendor's header files in lib/, not typed in.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, os, re, struct

from cortexm_emu import CortexM, Peripheral, Storage

LIB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__))
                       , "..", "..", "..", "lib")


######################################################################
# Vendor header files
######################################################################

class Header:
    # Just enough of a C preprocessor to read a CMSIS device header
    def __init__(self, path):
        self.raw = {}
        self.cache = {}
        self.irqs = {}
        self.structs = {}
        define_re = re.compile(r"#define\s+(\w+)\s+(.*?)\s*(/\*.*)?$")
        irq_re = re.compile(r"\s*(\w+)_IRQn\s*=\s*(-?\d+)")
        field_re = re.compile(
            r"\s*(?:__IOM?|__IM?|__OM?)?\s*(uint(?:8|16|32)_t)\s+(\w+)"
            r"(?:\[(\w+)\])?\s*;")
        fields = None
        with open(path, encoding="latin-1") as f:
            for line in f:
                m = define_re.match(line)
                if m is not None:
                    self.raw.setdefault(m.group(1), m.group(2))
                    continue
                m = irq_re.match(line)
                if m is not None:
                    self.irqs[m.group(1)] = int(m.group(2))
                    continue
                if line.startswith("typedef struct"):
                    fields = []
                    continue
                if fields is None:
                    continue
                m = field_re.match(line)
                if m is not None:
                    fields.append(m.groups())
                    continue
                m = re.match(r"}\s*(\w+)\s*;", line)
                if m is not None:
                    self.structs[m.group(1)] = fields
                    fields = None
    def get(self, name):
        if name not in self.cache:
            expr = self.raw[name]
            expr = re.sub(r"\b(0x[0-9A-Fa-f]+|\d+)[uUlL]+\b", r"\1", expr)
            expr = re.sub(r"\([A-Za-z_]\w*\s*\*?\)", "", expr)
            expr = re.sub(r"\b[A-Za-z_]\w*\b"
                          , lambda m: str(self.get(m.group(0))), expr)
            self.cache[name] = int(eval(expr, {"__builtins__": {}}))
        return self.cache[name]
    def field(self, name):
        # (position, mask before shifting)
        pos = self.get(name + "_Pos")
        return pos, self.get(name + "_Msk") >> pos
    def offsets(self, struct_name):
        # Register name -> offset
        res, pos = {}, 0
        for ctype, name, count in self.structs[struct_name]:
            size = int(ctype[4:-2]) // 8
            pos = (pos + size - 1) & ~(size - 1)
            res[name] = pos
            if count is None:
                count = 1
            elif count.isdigit():
                count = int(count)
            else:
                count = self.get(count)
            pos += size * count
        return res

class Regs:
    # Access to the fields of a set of registers by their vendor names
    def __init__(self, header, prefix, struct_name):
        self.header = header
        self.prefix = prefix
        self.off = header.offsets(struct_name)
        self.names = {off: name for name, off in self.off.items()}
        self.fields = {}
    def _field(self, reg, field):
        key = (reg, field)
        if key not in self.fields:
            self.fields[key] = self.header.field(
                "%s_%s_%s" % (self.prefix, reg, field))
        return self.fields[key]
    def get(self, value, reg, field):
        pos, mask = self._field(reg, field)
        return (value >> pos) & mask
    def bit(self, reg, field):
        pos, mask = self._field(reg, field)
        return mask << pos
    def put(self, reg, field, value):
        pos, mask = self._field(reg, field)
        return (value & mask) << pos

def pin_name(port, num):
    return "P%s%d" % (chr(ord('A') + port), num)

def parse_pin(name):
    return ord(name[1]) - ord('A'), int(name[2:])


######################################################################
# Pins
######################################################################

class Gpio(Peripheral):
    def __init__(self, emu, base, port, header, chip):
        self.name = "GPIO%s" % (chr(ord('A') + port),)
        self.port = port
        self.chip = chip
        self.r = header.offsets("GPIO_TypeDef")
        self.regs = {off: 0 for off in self.r.values()}
        self.inputs = {}
        Peripheral.__init__(self, emu, base)
    def mode(self, num):
        return (self.regs[self.r['MODER']] >> (num * 2)) & 3
    def alt_function(self, num):
        afr = (self.regs.get(self.r['AFR'], 0)
               | (self.regs.get(self.r['AFR'] + 4, 0) << 32))
        return (afr >> (num * 4)) & 0xf
    def pull(self, num):
        return (self.regs[self.r['PUPDR']] >> (num * 2)) & 3
    def output(self, num):
        return (self.regs[self.r['ODR']] >> num) & 1
    def level(self, num):
        # The level on the pin
        if self.mode(num) == 1:
            return self.output(num)
        if num in self.inputs:
            return self.inputs[num]
        return 1 if self.pull(num) == 1 else 0
    def read32(self, off):
        if off == self.r['IDR']:
            return sum(self.level(i) << i for i in range(16))
        return self.regs.get(off, 0)
    def _set_odr(self, odr):
        old = self.regs[self.r['ODR']]
        self.regs[self.r['ODR']] = odr
        for num in range(16):
            if (old ^ odr) & (1 << num):
                self.chip.pin_changed(self.port, num)
    def write32(self, off, value):
        r = self.r
        odr = self.regs[r['ODR']]
        if off == r['BSRR']:
            self._set_odr((odr & ~(value >> 16) | value) & 0xffff)
        elif off == r.get('BRR'):
            self._set_odr(odr & ~value & 0xffff)
        elif off == r['ODR']:
            self._set_odr(value & 0xffff)
        elif off != r['IDR']:
            was = [self.level(i) for i in range(16)]
            self.regs[off] = value
            for num in range(16):
                if self.level(num) != was[num]:
                    self.chip.pin_changed(self.port, num)


######################################################################
# Serial lines
######################################################################

class Usart(Peripheral):
    # The USART of the STM32F2/F4 chips (status and data registers)
    def __init__(self, emu, base, name, header, chip, irqn):
        self.name = name
        self.chip = chip
        self.irqn = irqn
        self.reg = Regs(header, "USART", "USART_TypeDef")
        self.B = {n: self.reg.bit(r, n) for r, n in (
            ('SR', 'PE'), ('SR', 'FE'), ('SR', 'NE'), ('SR', 'ORE')
            , ('SR', 'IDLE'), ('SR', 'RXNE'), ('SR', 'TC'), ('SR', 'TXE')
            , ('CR1', 'RE'), ('CR1', 'TE'), ('CR1', 'IDLEIE')
            , ('CR1', 'RXNEIE'), ('CR1', 'TCIE'), ('CR1', 'TXEIE')
            , ('CR1', 'PEIE'), ('CR1', 'M'), ('CR1', 'PCE'), ('CR1', 'UE')
            , ('CR1', 'OVER8'), ('CR3', 'EIE'), ('CR3', 'DMAR')
            , ('CR3', 'DMAT'), ('CR3', 'HDSEL'))}
        B = self.B
        self.sr = B['TC'] | B['TXE']
        self.sr_seen = 0
        self.brr = self.cr1 = self.cr2 = self.cr3 = 0
        self.rdr = 0
        self.tdr = None
        self.shifting = False
        self.rx_since = None
        self.idle_gen = 0
        self.line = None
        self.tx_dma = self.rx_dma = None
        # Model options (things that the manual leaves open)
        self.idle_after_enable = True
        # Observations
        self.overruns = self.rx_lost = 0
        Peripheral.__init__(self, emu, base)
        emu.name_irq(irqn, name)
    # Timing
    def bit_cycles(self):
        if not self.brr:
            return None
        div = self.brr
        if self.cr1 & self.B['OVER8']:
            div = ((div & ~0xf) | ((div & 7) << 1)) / 2.
        return div * self.emu.hclk / self.chip.pclk(self.base)
    def baud(self):
        cycles = self.bit_cycles()
        return self.emu.hclk / cycles if cycles else 0.
    def frame_cycles(self):
        return self.bit_cycles() * 10
    def receiving(self):
        B = self.B
        return bool(self.cr1 & B['UE'] and self.cr1 & B['RE'])
    # Registers
    def _update_irq(self):
        B, sr, cr1 = self.B, self.sr, self.cr1
        level = ((sr & (B['RXNE'] | B['ORE']) and cr1 & B['RXNEIE'])
                 or (sr & B['TC'] and cr1 & B['TCIE'])
                 or (sr & B['TXE'] and cr1 & B['TXEIE'])
                 or (sr & B['IDLE'] and cr1 & B['IDLEIE'])
                 or (sr & B['PE'] and cr1 & B['PEIE'])
                 or (sr & (B['FE'] | B['NE'] | B['ORE'])
                     and self.cr3 & B['EIE'] and self.cr3 & B['DMAR']))
        self.emu.set_irq(self.irqn, bool(level))
    def read32(self, off):
        r, B = self.reg.off, self.B
        if off == r['SR']:
            self.sr_seen = self.sr
            return self.sr
        if off == r['DR']:
            # Reading the data after the status clears the error and
            # idle flags that the status showed
            self.sr &= ~(self.sr_seen & (B['PE'] | B['FE'] | B['NE']
                                         | B['ORE'] | B['IDLE']))
            self.sr &= ~B['RXNE']
            self.sr_seen = 0
            self._update_irq()
            return self.rdr
        if off == r['BRR']:
            return self.brr
        if off == r['CR1']:
            return self.cr1
        if off == r['CR2']:
            return self.cr2
        if off == r['CR3']:
            return self.cr3
        return 0
    def write32(self, off, value):
        r, B = self.reg.off, self.B
        if off == r['SR']:
            # Only a zero written to these flags does something
            self.sr &= value | ~(B['TC'] | B['RXNE'])
        elif off == r['DR']:
            if not self.sr & B['TXE']:
                self.problem("Data written while the transmit register"
                             " is full")
            if self.sr_seen & B['TC']:
                self.sr &= ~B['TC']
            self.sr_seen = 0
            self.tdr = value & 0xff
            self.sr &= ~B['TXE']
            self._tx_next()
        elif off == r['BRR']:
            self.brr = value & 0xffff
        elif off == r['CR1']:
            was = self.cr1
            self.cr1 = value
            if (was ^ value) & B['RE']:
                if value & B['RE']:
                    self.rx_since = self.emu.cycles
                    if getattr(self.line, 'check_receiver', None):
                        self.line.check_receiver()
                    if self.idle_after_enable and self.brr:
                        self._arm_idle()
                else:
                    self.rx_since = None
                    self.idle_gen += 1
            if value & (B['M'] | B['PCE']):
                self.problem("Only 8N1 frames are modeled")
            self._tx_next()
        elif off == r['CR2']:
            self.cr2 = value
        elif off == r['CR3']:
            self.cr3 = value
            if value & B['HDSEL']:
                self.problem("Half-duplex mode is not modeled")
            self._tx_next()
            self._rx_dma()
        self._update_irq()
    # Transmitter
    def _tx_next(self):
        B = self.B
        ready = self.cr1 & B['UE'] and self.cr1 & B['TE']
        if (self.tdr is None and self.sr & B['TXE'] and ready
            and self.cr3 & B['DMAT'] and self.tx_dma is not None):
            # The DMA stream answers the request for data
            self.tx_dma.request()
        if self.tdr is None or self.shifting or not ready:
            return
        byte, self.tdr = self.tdr, None
        self.sr |= B['TXE']
        self.sr &= ~B['TC']
        self.shifting = True
        start = self.emu.cycles
        end = start + self.frame_cycles()
        if self.line is not None:
            self.line.mcu_sends(self, byte, start, end)
        self.emu.at(end, self._tx_done)
        self._update_irq()
        self._tx_next()
    def _tx_done(self):
        self.shifting = False
        if self.tdr is None:
            self.sr |= self.B['TC']
        self._tx_next()
        self._update_irq()
    # Receiver
    def _arm_idle(self):
        self.idle_gen += 1
        gen = self.idle_gen
        self.emu.after(self.frame_cycles(), lambda: self._idle(gen))
    def _idle(self, gen):
        if gen != self.idle_gen or self.rx_since is None:
            return
        self.sr |= self.B['IDLE']
        self._update_irq()
    def receive(self, byte, start, last=True, error=False):
        # A byte arrived on the pin (called at the end of its stop bit)
        B = self.B
        self.idle_gen += 1
        if not self.cr1 & B['UE'] or self.rx_since is None:
            self.rx_lost += 1
            return
        if self.rx_since > start:
            # The receiver was enabled in the middle of the byte
            self.rx_lost += 1
            self.problem("The receiver was enabled while a byte was"
                         " arriving")
            return
        if error:
            self.sr |= B['FE']
        if self.sr & B['RXNE']:
            self.sr |= B['ORE']
            self.overruns += 1
        else:
            self.rdr = byte
            self.sr |= B['RXNE']
        if last:
            self._arm_idle()
        self._rx_dma()
        self._update_irq()
    def _rx_dma(self):
        if (self.sr & self.B['RXNE'] and self.cr3 & self.B['DMAR']
            and self.rx_dma is not None):
            self.rx_dma.request()

# The peripheral requests that the DMA streams of the STM32F4 serve
# (RM0090, table 43) - only those of the modeled peripherals
F4_DMA2_REQUESTS = {
    (1, 5): ('USART6', 'rx'), (2, 5): ('USART6', 'rx'),
    (6, 5): ('USART6', 'tx'), (7, 5): ('USART6', 'tx'),
    (2, 4): ('USART1', 'rx'), (5, 4): ('USART1', 'rx'),
    (7, 4): ('USART1', 'tx'),
}

class DmaStream:
    def __init__(self, dma, num):
        self.dma = dma
        self.num = num
        self.cr = self.ndtr = self.par = self.m0ar = self.fcr = 0
        self.fcr = 0x21
        self.mem_pos = self.count = 0
        self.client = None
        self.transfers = 0
    def request(self):
        # The peripheral wants a byte moved
        dma, emu = self.dma, self.dma.emu
        B = dma.B
        if not self.cr & B['EN'] or not self.ndtr:
            return
        # (The peripheral may ask again while its register is accessed)
        addr = self.m0ar + self.mem_pos
        if self.cr & B['MINC']:
            self.mem_pos += 1
        self.ndtr -= 1
        self.transfers += 1
        to_periph = self.cr & B['DIR_0']
        flags = 0
        if self.ndtr == self.count // 2:
            flags |= dma.F_HT
        if not self.ndtr:
            flags |= dma.F_TC
            if self.cr & B['CIRC']:
                self.ndtr = self.count
                self.mem_pos = 0
            else:
                self.cr &= ~B['EN']
                self._detach()
        if flags:
            dma.set_flags(self.num, flags)
        if to_periph:
            emu.bus_write(self.par, 4, emu.read_mem(addr, 1)[0])
        else:
            emu.uc.mem_write(addr, bytes([emu.bus_read(self.par, 4) & 0xff]))
    def _detach(self):
        if self.client is not None:
            usart, direction = self.client
            setattr(usart, direction + "_dma", None)
            self.client = None
    def write(self, name, value):
        dma = self.dma
        B = dma.B
        if name != 'CR':
            if self.cr & B['EN']:
                dma.problem("Stream %d: %s written while the stream is"
                            " enabled" % (self.num, name))
                return
            if name == 'NDTR':
                self.ndtr = value & 0xffff
            elif name == 'PAR':
                self.par = value
            elif name == 'M0AR':
                self.m0ar = value
            elif name == 'FCR':
                self.fcr = value
                dma.update_irq(self.num)
            return
        was = self.cr
        if (was & B['EN'] and value & B['EN']
            and (was ^ value) & ~(B['EN'] | dma.cr_irq_bits)):
            dma.problem("Stream %d: configuration changed while the stream"
                        " is enabled" % (self.num,))
            return
        if was & B['EN'] and not value & B['EN']:
            # A stream that software stops reports "transfer complete"
            self.cr = value
            dma.set_flags(self.num, dma.F_TC)
            self._detach()
            return
        self.cr = value
        dma.update_irq(self.num)
        if not value & B['EN'] or was & B['EN']:
            return
        if dma.flags(self.num):
            self.cr &= ~B['EN']
            dma.problem("Stream %d: enabled with its event flags set"
                        " (the stream would not start)" % (self.num,))
            return
        if (value & (B['PINC'] | B['PSIZE'] | B['MSIZE'] | B['DBM']
                     | B['PFCTRL'] | B['DIR_1'])
            or self.fcr & dma.fcr_dmdis):
            dma.problem("Stream %d: only byte transfers in direct mode"
                        " are modeled" % (self.num,))
        channel = (value & B['CHSEL']) >> dma.chsel_pos
        target = dma.requests.get((self.num, channel))
        if target is None:
            dma.problem("Stream %d: no modeled peripheral requests"
                        " channel %d" % (self.num, channel))
            return
        usart = dma.chip.peripheral(target[0])
        direction = target[1]
        if (direction == 'tx') != bool(value & B['DIR_0']):
            dma.problem("Stream %d: the transfer direction does not match"
                        " the %s request of %s"
                        % (self.num, direction, usart.name))
        if self.par != usart.base + usart.reg.off['DR']:
            dma.problem("Stream %d: the peripheral address 0x%08x is not"
                        " the data register of %s"
                        % (self.num, self.par, usart.name))
        self.mem_pos = 0
        self.count = self.ndtr
        self.client = (usart, direction)
        setattr(usart, direction + "_dma", self)
        if direction == 'tx':
            usart._tx_next()
        else:
            usart._rx_dma()

class Dma(Peripheral):
    # The DMA controller of the STM32F2/F4 chips
    F_FE, F_DME, F_TE, F_HT, F_TC = 1, 4, 8, 16, 32
    FLAG_SHIFTS = (0, 6, 16, 22)
    def __init__(self, emu, base, name, header, chip, requests, irqs):
        self.name = name
        self.chip = chip
        self.requests = requests
        self.irqs = irqs
        self.r = header.offsets("DMA_TypeDef")
        self.sr_off = header.offsets("DMA_Stream_TypeDef")
        self.sr_names = {off: n for n, off in self.sr_off.items()}
        self.stream_size = max(self.sr_off.values()) + 4
        reg = Regs(header, "DMA", "DMA_Stream_TypeDef")
        self.B = {n: header.get("DMA_SxCR_" + n) for n in (
            'EN', 'DIR_0', 'DIR_1', 'CIRC', 'PINC', 'MINC', 'PSIZE'
            , 'MSIZE', 'DBM', 'PFCTRL', 'CHSEL', 'TCIE', 'HTIE', 'TEIE'
            , 'DMEIE')}
        self.cr_irq_bits = sum(self.B[n] for n in ('TCIE', 'HTIE', 'TEIE'
                                                   , 'DMEIE'))
        self.fcr_feie = header.get("DMA_SxFCR_FEIE")
        self.chsel_pos = header.get("DMA_SxCR_CHSEL_Pos")
        self.fcr_dmdis = header.get("DMA_SxFCR_DMDIS")
        self.streams = [DmaStream(self, i) for i in range(8)]
        self.isr = [0, 0]
        Peripheral.__init__(self, emu, base)
    def flags(self, num):
        return (self.isr[num >> 2] >> self.FLAG_SHIFTS[num & 3]) & 0x3d
    def set_flags(self, num, flags):
        self.isr[num >> 2] |= flags << self.FLAG_SHIFTS[num & 3]
        self.update_irq(num)
    def update_irq(self, num):
        B, stream, flags = self.B, self.streams[num], self.flags(num)
        level = ((flags & self.F_TC and stream.cr & B['TCIE'])
                 or (flags & self.F_HT and stream.cr & B['HTIE'])
                 or (flags & self.F_TE and stream.cr & B['TEIE'])
                 or (flags & self.F_DME and stream.cr & B['DMEIE'])
                 or (flags & self.F_FE and stream.fcr & self.fcr_feie))
        self.emu.set_irq(self.irqs[num], bool(level))
    def _stream(self, off):
        first = self.r['HIFCR'] + 4
        if off < first:
            return None, None
        num, reg = divmod(off - first, self.stream_size)
        if num >= 8:
            return None, None
        return self.streams[num], self.sr_names.get(reg)
    def read32(self, off):
        if off == self.r['LISR']:
            return self.isr[0]
        if off == self.r['HISR']:
            return self.isr[1]
        stream, name = self._stream(off)
        if stream is None:
            return 0
        return {'CR': stream.cr, 'NDTR': stream.ndtr, 'PAR': stream.par
                , 'M0AR': stream.m0ar, 'FCR': stream.fcr}.get(name, 0)
    def write32(self, off, value):
        if off == self.r['LIFCR']:
            self.isr[0] &= ~value
            for num in range(4):
                self.update_irq(num)
        elif off == self.r['HIFCR']:
            self.isr[1] &= ~value
            for num in range(4, 8):
                self.update_irq(num)
        else:
            stream, name = self._stream(off)
            if stream is not None and name is not None:
                stream.write(name, value)

class Rs485Bus:
    # The half-duplex bus between a USART (with the transceiver that a
    # pin switches to "drive") and one other device.  The device is an
    # object with a handle_frame(data) method that returns the response.
    def __init__(self, emu, chip, usart, tx_pin, rx_pin, alt_function
                 , baud=230400):
        self.emu = emu
        self.chip = chip
        self.usart = usart
        self.tx_pin, self.rx_pin = tx_pin, rx_pin
        self.alt_function = alt_function
        self.baud = baud
        self.de_pin = None
        self.de_active = 1
        self.device = None
        # How long the device takes to answer a request (from the end of
        # its last stop bit) and how long a gap ends a request for it
        self.turnaround = 200e-6
        self.frame_gap = 1.5 * 10. / baud
        # The transceiver may repeat what is sent on its receive pin
        self.echo = False
        # While it drives the bus the transceiver lets go of the receive
        # pin.  Prusa's firmware notes that some xBuddy boards pull that
        # pin down: a receiver that is on then reads a break.
        self.rx_pulled_down = True
        # Observations
        self.frame = bytearray()
        self.frame_start = None
        self.frame_gen = 0
        self.requests = []
        self.responses = []
        self.de_log = []
        self.device_busy_until = 0
        self.lost_bytes = 0
        self.pins_checked = False
        usart.line = self
        chip.watch_pins(self._pin_changed)
    def set_de(self, pin, active=1):
        self.de_pin, self.de_active = pin, active
    def driving(self):
        return (self.de_pin is not None
                and self.chip.pin_mode(self.de_pin) == 1
                and self.chip.pin_level(self.de_pin) == self.de_active)
    def _pin_changed(self, pin):
        if pin != self.de_pin:
            return
        self.de_log.append((self.emu.cycles, self.driving()))
        self.check_receiver()
        if self.usart.shifting and not self.driving():
            self.emu.problem("RS-485: the bus was released while a byte"
                             " was being sent")
        if self.driving() and self.emu.cycles < self.device_busy_until:
            self.emu.problem("RS-485: the bus was driven while the device"
                             " was answering")
    def check_receiver(self):
        if (self.rx_pulled_down and not self.echo and self.driving()
            and self.usart.receiving()):
            self.emu.problem("RS-485: the receiver is on while the"
                             " transceiver drives the bus (it reads a break"
                             " on boards that pull the receive pin down)")
    def _check_pins(self):
        if self.pins_checked:
            return
        self.pins_checked = True
        for pin in (self.tx_pin, self.rx_pin):
            if (self.chip.pin_mode(pin) != 2
                or self.chip.pin_alt_function(pin) != self.alt_function):
                self.emu.problem("%s: pin %s is not set to alternate"
                                 " function %d"
                                 % (self.usart.name, pin, self.alt_function))
    def mcu_sends(self, usart, byte, start, end):
        emu = self.emu
        self._check_pins()
        if not self.driving():
            self.lost_bytes += 1
            emu.problem("RS-485: a byte was sent while the bus was not"
                        " driven")
            return
        if start < self.device_busy_until:
            # (the device does not listen while it sends)
            self.lost_bytes += 1
            emu.problem("RS-485: a byte was sent while the device was"
                        " answering")
            return
        baud = usart.baud()
        if abs(baud - self.baud) > 0.02 * self.baud:
            emu.problem("RS-485: bytes are sent at %d baud, not %d"
                        % (baud, self.baud))
            return
        if not self.frame:
            self.frame_start = start
        self.frame.append(byte)
        self.frame_gen += 1
        gen = self.frame_gen
        emu.at(end, lambda: self._byte_end(gen, byte, start, end))
    def _byte_end(self, gen, byte, start, end):
        if not self.driving():
            self.emu.problem("RS-485: the bus was released before the end"
                             " of a byte")
        if self.echo:
            self.usart.receive(byte, start, last=(gen == self.frame_gen))
        self.emu.after_s(self.frame_gap, lambda: self._frame_end(gen, end))
    def _frame_end(self, gen, end):
        if gen != self.frame_gen:
            return
        frame, self.frame = bytes(self.frame), bytearray()
        self.requests.append((self.frame_start, end, frame))
        if self.device is None:
            return
        resp = self.device.handle_frame(frame)
        if not resp:
            return
        emu = self.emu
        start = max(emu.cycles, end + int(self.turnaround * emu.hclk))
        byte_cycles = 10. * emu.hclk / self.baud
        self.device_busy_until = start + int(byte_cycles * len(resp)) + 1
        self.responses.append((start, self.device_busy_until, bytes(resp)))
        for i, byte in enumerate(resp):
            b_start = start + int(i * byte_cycles)
            b_end = start + int((i + 1) * byte_cycles)
            emu.at(b_end, (lambda byte=byte, b_start=b_start
                           , last=(i == len(resp) - 1):
                           self._device_byte(byte, b_start, last)))
    def _device_byte(self, byte, start, last):
        collision = any(t >= start and driving for t, driving in self.de_log
                        if t <= self.emu.cycles) or self.driving()
        if collision:
            self.emu.problem("RS-485: the device answered while the bus was"
                             " still driven")
        self.usart.receive(byte, start, last=last, error=collision)

class UartHost:
    # The far end of a console UART: sends and collects bytes
    def __init__(self, emu, chip, usart, tx_pin, rx_pin, alt_function
                 , baud):
        self.emu = emu
        self.chip = chip
        self.usart = usart
        self.pins = (tx_pin, rx_pin)
        self.alt_function = alt_function
        self.baud = baud
        self.received = bytearray()
        self.listener = None
        self.send_free = 0
        self.pins_checked = False
        usart.line = self
    def _byte(self, byte):
        self.received.append(byte)
        if self.listener is not None:
            self.listener()
    def mcu_sends(self, usart, byte, start, end):
        if not self.pins_checked:
            self.pins_checked = True
            for pin in self.pins:
                if (self.chip.pin_mode(pin) != 2
                    or self.chip.pin_alt_function(pin) != self.alt_function):
                    self.emu.problem("%s: pin %s is not set to alternate"
                                     " function %d" % (usart.name, pin
                                                       , self.alt_function))
            baud = usart.baud()
            if abs(baud - self.baud) > 0.02 * self.baud:
                self.emu.problem("%s: the console runs at %d baud, not %d"
                                 % (usart.name, baud, self.baud))
        self.emu.at(end, lambda: self._byte(byte))
    def send(self, data):
        emu = self.emu
        byte_cycles = 10. * emu.hclk / self.baud
        start = max(emu.cycles, self.send_free)
        for i, byte in enumerate(data):
            b_start = start + int(i * byte_cycles)
            emu.at(start + int((i + 1) * byte_cycles)
                   , (lambda byte=byte, b_start=b_start
                      , last=(i == len(data) - 1):
                      self.usart.receive(byte, b_start, last=last)))
        self.send_free = start + int(len(data) * byte_cycles) + 1
    def take(self):
        data, self.received = bytes(self.received), bytearray()
        return data


######################################################################
# STM32F427 (the xBuddy board)
######################################################################

class RccF4(Peripheral):
    name = "RCC"
    HSI = 16000000
    def __init__(self, emu, base, header, chip, hse):
        self.chip = chip
        self.hse = hse
        self.reg = Regs(header, "RCC", "RCC_TypeDef")
        r = self.reg.off
        self.regs = {off: 0 for off in r.values()}
        self.regs[r['CR']] = self.reg.bit('CR', 'HSION')
        self.regs[r['PLLCFGR']] = 0x24003010
        self.sysclk = self.hclk = self.pclk1 = self.pclk2 = self.HSI
        self.usb_clk = 0
        Peripheral.__init__(self, emu, base)
    def read32(self, off):
        reg, r = self.reg, self.reg.off
        value = self.regs.get(off, 0)
        if off == r['CR']:
            # The oscillators and the PLL are ready as soon as they are on
            for on, rdy in (('HSION', 'HSIRDY'), ('HSEON', 'HSERDY')
                            , ('PLLON', 'PLLRDY')):
                if value & reg.bit('CR', on):
                    value |= reg.bit('CR', rdy)
        elif off == r['CFGR']:
            value |= reg.put('CFGR', 'SWS', reg.get(value, 'CFGR', 'SW'))
        return value
    def write32(self, off, value):
        self.regs[off] = value
        self._update()
    def enabled(self, reg, field):
        return bool(self.regs[self.reg.off[reg]] & self.reg.bit(reg, field))
    def _update(self):
        reg, r = self.reg, self.reg.off
        cr, cfgr = self.regs[r['CR']], self.regs[r['CFGR']]
        pllcfgr = self.regs[r['PLLCFGR']]
        src = self.hse if reg.get(pllcfgr, 'PLLCFGR', 'PLLSRC') else self.HSI
        pllm = reg.get(pllcfgr, 'PLLCFGR', 'PLLM')
        vco = src / pllm * reg.get(pllcfgr, 'PLLCFGR', 'PLLN') if pllm else 0
        pll = vco / ((reg.get(pllcfgr, 'PLLCFGR', 'PLLP') + 1) * 2)
        pllq = reg.get(pllcfgr, 'PLLCFGR', 'PLLQ')
        self.usb_clk = vco / pllq if pllq else 0
        sw = reg.get(cfgr, 'CFGR', 'SW')
        if sw == 2:
            if not cr & reg.bit('CR', 'PLLON'):
                self.problem("The system clock is switched to a PLL that"
                             " is off")
            if pllm and not 0.95e6 <= src / pllm <= 2.1e6:
                self.problem("PLL input of %d Hz" % (src / pllm,))
            if not 100e6 <= vco <= 432e6:
                self.problem("PLL VCO at %d Hz" % (vco,))
            sysclk = pll
        elif sw == 1:
            if not cr & reg.bit('CR', 'HSEON'):
                self.problem("The system clock is switched to a crystal"
                             " oscillator that is off")
            sysclk = self.hse
        else:
            sysclk = self.HSI
        hpre = reg.get(cfgr, 'CFGR', 'HPRE')
        hclk = sysclk / (1, 2, 4, 8, 16, 64, 128, 256, 512)[
            hpre - 7 if hpre >= 8 else 0]
        def apb(code):
            return hclk / (2 << (code - 4) if code >= 4 else 1)
        self.sysclk, self.hclk = sysclk, hclk
        self.pclk1 = apb(reg.get(cfgr, 'CFGR', 'PPRE1'))
        self.pclk2 = apb(reg.get(cfgr, 'CFGR', 'PPRE2'))
        if hclk != self.emu.hclk:
            # A wait state is needed for every 30MHz (at 2.7V to 3.6V)
            latency = self.chip.flash.regs.get(0, 0) & 0xf
            if hclk > 30e6 * (latency + 1):
                self.problem("%d Hz with %d flash wait states"
                             % (hclk, latency))
            if hclk > 168e6 and not self.chip.overdrive():
                self.problem("%d Hz without over-drive" % (hclk,))
            if self.pclk1 > 45e6 or self.pclk2 > 90e6:
                self.problem("Peripheral clocks of %d Hz and %d Hz"
                             % (self.pclk1, self.pclk2))
            self.emu.set_hclk(hclk)

class Iwdg(Peripheral):
    # The independent watchdog: the chip resets if it is not fed in time
    name = "IWDG"
    LSI = 32000.
    def __init__(self, emu, base):
        self.pr = 0
        self.rlr = 0xfff
        self.unlocked = False
        self.running = False
        self.gen = 0
        self.longest = 0.
        self.last_feed = None
        Peripheral.__init__(self, emu, base)
    def timeout(self):
        return (self.rlr + 1) * (4 << min(self.pr, 6)) / self.LSI
    def _feed(self):
        now = self.emu.time()
        if self.last_feed is not None:
            self.longest = max(self.longest, now - self.last_feed)
        self.last_feed = now
        self.gen += 1
        gen = self.gen
        self.emu.after_s(self.timeout(), lambda: self._expire(gen))
    def _expire(self, gen):
        if gen == self.gen and self.running:
            self.problem("The watchdog was not fed for %.3fs: the chip"
                         " resets" % (self.timeout(),))
    def read32(self, off):
        return {4: self.pr, 8: self.rlr}.get(off, 0)
    def write32(self, off, value):
        if off == 0:
            if value == 0x5555:
                self.unlocked = True
            elif value == 0xCCCC:
                self.running = True
                self._feed()
            elif value == 0xAAAA:
                self.unlocked = False
                if self.running:
                    self._feed()
        elif off in (4, 8):
            if not self.unlocked:
                self.problem("Watchdog registers written while locked")
            elif off == 4:
                self.pr = value & 7
            else:
                self.rlr = value & 0xfff

class Chip:
    # What the models of one chip share
    def __init__(self, emu, header):
        self.emu = emu
        self.header = header
        self.by_name = {}
        self.gpios = {}
        self.pin_watchers = []
    def add(self, per):
        self.by_name[per.name] = per
        return per
    def peripheral(self, name):
        return self.by_name[name]
    def add_gpios(self, count):
        for port in range(count):
            name = "GPIO%s" % (chr(ord('A') + port),)
            gpio = Gpio(self.emu, self.header.get(name + "_BASE"), port
                        , self.header, self)
            self.gpios[port] = self.add(gpio)
    # Pins by name
    def pin_mode(self, pin):
        port, num = parse_pin(pin)
        return self.gpios[port].mode(num)
    def pin_alt_function(self, pin):
        port, num = parse_pin(pin)
        return self.gpios[port].alt_function(num)
    def pin_level(self, pin):
        port, num = parse_pin(pin)
        return self.gpios[port].level(num)
    def set_input(self, pin, level):
        port, num = parse_pin(pin)
        self.gpios[port].inputs[num] = level
    def watch_pins(self, callback):
        self.pin_watchers.append(callback)
    def pin_changed(self, port, num):
        name = pin_name(port, num)
        for callback in self.pin_watchers:
            callback(name)

class Stm32F427(Chip):
    # The STM32F427 as it sits on the xBuddy board
    HEADER = os.path.join(LIB_DIR, "stm32f4", "include", "stm32f427xx.h")
    def __init__(self, hse=12000000, verbose=False):
        header = Header(self.HEADER)
        emu = CortexM('cortex-m4', flash=(0x08000000, 0x200000)
                      , rams=[(0x20000000, 0x30000), (0x10000000, 0x10000)]
                      , roms=[(0x1FFF7A10, bytes(range(0x30, 0x3c)))]
                      , bitband=True, verbose=verbose)
        Chip.__init__(self, emu, header)
        get = header.get
        self.rcc = rcc = self.add(RccF4(emu, get("RCC_BASE"), header
                                        , self, hse))
        self.flash = Storage(emu, get("FLASH_R_BASE"), "FLASH")
        self.pwr = Storage(emu, get("PWR_BASE"), "PWR")
        self.pwr.clock = lambda: rcc.enabled('APB1ENR', 'PWREN')
        self.add_gpios(11)
        for port, gpio in self.gpios.items():
            gpio.clock = (lambda port=port: bool(
                rcc.regs[rcc.reg.off['AHB1ENR']] & (1 << port)))
        for name, bus in (('USART1', 'APB2ENR'), ('USART6', 'APB2ENR')
                          , ('USART2', 'APB1ENR'), ('USART3', 'APB1ENR')):
            usart = self.add(Usart(emu, get(name + "_BASE"), name, header
                                   , self, header.irqs[name]))
            usart.clock = (lambda bus=bus, name=name:
                           rcc.enabled(bus, name + "EN"))
        self.dma2 = self.add(Dma(
            emu, get("DMA2_BASE"), "DMA2", header, self, F4_DMA2_REQUESTS
            , [header.irqs["DMA2_Stream%d" % (i,)] for i in range(8)]))
        self.dma2.clock = lambda: rcc.enabled('AHB1ENR', 'DMA2EN')
        self.iwdg = self.add(Iwdg(emu, get("IWDG_BASE")))
    def overdrive(self):
        return bool(self.pwr.regs.get(0, 0) & (1 << 16))
    def pclk(self, base):
        if base >= self.header.get("AHB1PERIPH_BASE"):
            return self.rcc.hclk
        if base >= self.header.get("APB2PERIPH_BASE"):
            return self.rcc.pclk2
        return self.rcc.pclk1


######################################################################
# CAN bus
######################################################################

CAN_DLC_LEN = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)

class CanFrame:
    def __init__(self, can_id, data=b"", extended=True, fd=True, brs=False
                 , rtr=False):
        self.can_id = can_id
        self.extended = extended
        self.fd = fd
        self.brs = brs
        self.rtr = rtr
        self.dlc = min(i for i, l in enumerate(CAN_DLC_LEN)
                       if l >= len(data))
        size = CAN_DLC_LEN[self.dlc] if fd else min(self.dlc, 8)
        self.data = bytes(data) + bytes(size - len(data))
        self.bits = self.ack_slot = None
    def __repr__(self):
        return "<%s%s %x %s>" % ("fd" if self.fd else "can"
                                 , "" if self.extended else " std"
                                 , self.can_id, self.data.hex())
    def arbitration_key(self):
        # The frame with the lowest key gets the bus
        if self.extended:
            return (self.can_id >> 18, 1, 1, self.can_id & 0x3ffff
                    , int(self.rtr and not self.fd))
        return (self.can_id, int(self.rtr and not self.fd), 0, 0, 0)
    def bit_count(self):
        # The length of the frame on the bus, with its stuff bits
        if self.bits is not None:
            return self.bits
        bits = [0]
        def put(value, width):
            bits.extend((value >> i) & 1 for i in range(width - 1, -1, -1))
        rtr = int(self.rtr and not self.fd)
        if self.extended:
            put(self.can_id >> 18, 11)
            put(3, 2)
            put(self.can_id & 0x3ffff, 18)
            put(rtr, 1)
            if not self.fd:
                put(0, 1)
        else:
            put(self.can_id, 11)
            put(rtr, 1)
            put(0, 1)
        if self.fd:
            put(1, 1)
            put(0, 1)
            put(int(self.brs), 1)
            put(0, 1)
        else:
            put(0, 1)
        put(self.dlc, 4)
        if not rtr:
            for byte in self.data:
                put(byte, 8)
        if not self.fd:
            crc = 0
            for bit in bits:
                top = bit ^ (crc >> 14)
                crc = (crc << 1) & 0x7fff
                if top:
                    crc ^= 0x4599
            put(crc, 15)
        count, run, last = 1, 1, bits[0]
        for bit in bits[1:]:
            if run == 5:
                count += 1
                last ^= 1
                run = 1
            count += 1
            if bit == last:
                run += 1
            else:
                run, last = 1, bit
        if self.fd:
            # Stuff count and CRC, with a fixed stuff bit every 4 bits
            crc_bits = 4 + (17 if len(self.data) <= 16 else 21)
            count += crc_bits + (crc_bits + 3) // 4
        # CRC delimiter, ACK slot, ACK delimiter, end of frame
        self.ack_slot = count + 1
        self.bits = count + 10
        return self.bits

class CanBusWait:
    # A controller that waits for sequences of 11 recessive bits: one
    # before it takes part, 129 on its way back from "bus off".  The end
    # of every frame is such a sequence (the last bits of the frame and
    # the intermission), and so is every 11 bit times of an idle bus.
    def __init__(self, bus, count, callback):
        self.bus = bus
        self.need = count
        self.callback = callback
        self.seq = bus.bits(11)
        self.mark = bus.emu.time()
        self.timer_gen = 0
        bus.waits.append(self)
        if not bus.busy:
            self.idle()
    def _fire(self):
        self.timer_gen += 1
        self.bus.waits.remove(self)
        self.callback()
    def idle(self):
        self.timer_gen += 1
        gen = self.timer_gen
        delay = self.mark + self.need * self.seq - self.bus.emu.time()
        self.bus.emu.after_s(max(0., delay), lambda: gen == self.timer_gen
                             and self._fire())
    def frame_start(self, now):
        self.timer_gen += 1
        self.need -= int((now - self.mark) / self.seq + 1e-6)
    def frame_end(self, now):
        # Called at the end of the intermission
        if now - self.mark >= self.seq * (1. - 1e-6):
            self.need -= 1
            self.mark = now
            if self.need <= 0:
                self._fire()

class CanBus:
    # Whole frames on a wire: who sends next, how long a frame takes,
    # who acknowledges it, and what an error does
    IFS_BITS = 3
    ERROR_BITS = 6 + 8
    def __init__(self, emu, bitrate=125000):
        self.emu = emu
        self.bitrate = bitrate
        self.nodes = []
        self.busy = False
        self.current = None
        self.gen = 0
        self.waits = []
        # The number of frames to destroy (-1: all of them)
        self.corrupt = 0
        # (start, end, frame, sender, result)
        self.log = []
    def bits(self, count):
        return count / float(self.bitrate)
    def attach(self, node):
        self.nodes.append(node)
        node.bus = self
    def when_recessive(self, count, callback):
        CanBusWait(self, count, callback)
    def request(self):
        # A node has a frame to send
        if not self.busy:
            self._arbitrate()
    def _arbitrate(self):
        best = None
        for node in self.nodes:
            frame = node.tx_frame()
            if frame is None:
                continue
            key = frame.arbitration_key()
            if best is None or key < best[0]:
                best = (key, node, frame)
        if best is None:
            self.busy = False
            for wait in list(self.waits):
                wait.idle()
            return
        self.busy = True
        for wait in list(self.waits):
            wait.frame_start(self.emu.time())
        key, node, frame = best
        self.gen += 1
        gen = self.gen
        frame.bit_count()
        self.current = (node, frame, self.emu.time())
        node.tx_start(frame)
        if self.corrupt:
            if self.corrupt > 0:
                self.corrupt -= 1
            self.emu.after_s(self.bits(frame.ack_slot // 2)
                             , lambda: self._error(gen, 'error'))
        else:
            self.emu.after_s(self.bits(frame.ack_slot)
                             , lambda: self._ack_slot(gen))
    def _listeners(self, sender):
        return [n for n in self.nodes if n is not sender and n.listening()]
    def _ack_slot(self, gen):
        if gen != self.gen:
            return
        node, frame, start = self.current
        listeners = self._listeners(node)
        if not listeners:
            self._error(gen, 'noack')
            return
        self.emu.after_s(self.bits(frame.bits - frame.ack_slot)
                         , lambda: self._frame_end(gen, listeners))
    def _frame_end(self, gen, listeners):
        if gen != self.gen:
            return
        node, frame, start = self.current
        now = self.emu.time()
        self.log.append((start, now, frame, node, 'ok'))
        self.current = None
        self.emu.after_s(self.bits(self.IFS_BITS), lambda: self._idle(gen))
        node.tx_result('ok', frame)
        for listener in listeners:
            listener.rx_frame(frame, now)
    def _error(self, gen, result):
        # An error frame follows what there was of the frame
        if gen != self.gen:
            return
        node, frame, start = self.current
        listeners = self._listeners(node) if result == 'error' else []
        self.emu.after_s(self.bits(1 + self.ERROR_BITS)
                         , lambda: self._error_end(gen, result, listeners))
    def _error_end(self, gen, result, listeners):
        if gen != self.gen:
            return
        node, frame, start = self.current
        self.log.append((start, self.emu.time(), frame, node, result))
        self.current = None
        self.emu.after_s(self.bits(self.IFS_BITS), lambda: self._idle(gen))
        node.tx_result(result, frame)
        for listener in listeners:
            listener.rx_error()
    def abort(self, node):
        # The sender leaves the bus in the middle of its frame
        if self.current is None or self.current[0] is not node:
            return
        node, frame, start = self.current
        self.log.append((start, self.emu.time(), frame, node, 'aborted'))
        self.current = None
        self.gen += 1
        gen = self.gen
        for listener in self._listeners(node):
            listener.rx_error()
        self.emu.after_s(self.bits(self.ERROR_BITS + self.IFS_BITS)
                         , lambda: self._idle(gen))
    def _idle(self, gen):
        if gen == self.gen:
            for wait in list(self.waits):
                wait.frame_end(self.emu.time())
            self._arbitrate()

class CanNode:
    # A device on the bus that is not emulated at the register level
    def __init__(self, bus, name="node"):
        self.name = name
        self.queue = []
        self.received = []
        self.on_frame = None
        self.active = True
        self.rx_errors = 0
        bus.attach(self)
    def send(self, frame):
        self.queue.append(frame)
        self.bus.request()
    def tx_frame(self):
        return self.queue[0] if self.active and self.queue else None
    def tx_start(self, frame):
        pass
    def tx_result(self, result, frame):
        if result == 'ok':
            self.queue.pop(0)
    def listening(self):
        return self.active
    def rx_frame(self, frame, time):
        self.received.append((time, frame))
        if self.on_frame is not None:
            self.on_frame(frame, time)
    def rx_error(self):
        self.rx_errors += 1


######################################################################
# FDCAN (the Bosch M_CAN core with the fixed message RAM of ST)
######################################################################

class FdcanRam(Peripheral):
    name = "FDCAN message RAM"
    SIZE = 0x350
    def __init__(self, emu, base, fdcan):
        self.fdcan = fdcan
        # Nothing clears this memory at power-on
        self.words = [0xDEADBEEF] * (self.SIZE // 4)
        Peripheral.__init__(self, emu, base)
    def read32(self, off):
        if off >= self.SIZE:
            self.problem("Read behind the message RAM")
            return 0
        return self.words[off >> 2]
    def write32(self, off, value):
        if off >= self.SIZE:
            self.problem("Write behind the message RAM")
            return
        self.fdcan.ram_written(off)
        self.words[off >> 2] = value

class Fdcan(Peripheral):
    RAM_RXF = (0x0B0, 0x188)
    RAM_TXB = 0x278
    ELEMENT = 72
    FIFO_SIZE = 3
    IR_GROUPS = (('RXFIFO0', ('RF0N', 'RF0F', 'RF0L'))
                 , ('RXFIFO1', ('RF1N', 'RF1F', 'RF1L'))
                 , ('SMSG', ('TCF', 'TC', 'HPM'))
                 , ('TFERR', ('TEFL', 'TEFF', 'TEFN', 'TFE'))
                 , ('MISC', ('TOO', 'MRAF', 'TSW'))
                 , ('BERR', ('EP', 'ELO'))
                 , ('PERR', ('ARA', 'PED', 'PEA', 'WDI', 'BO', 'EW')))
    PROTECTED = ('DBTP', 'TEST', 'RWD', 'NBTP', 'TSCC', 'TOCC', 'TDCR'
                 , 'RXGFC', 'XIDAM', 'TXBC')
    RESET = {'DBTP': 0x00000A33, 'NBTP': 0x06000A03, 'TOCC': 0xFFFF0000
             , 'XIDAM': 0x1FFFFFFF}
    def __init__(self, emu, base, name, header, chip, irqs, kernel_clock):
        self.name = name
        self.chip = chip
        self.irqs = irqs
        self.kernel_clock = kernel_clock
        self.reg = reg = Regs(header, "FDCAN", "FDCAN_GlobalTypeDef")
        self.r = reg.off
        self.reg_names = reg.names
        self.ckdiv_off = header.get("FDCAN_CONFIG_BASE") - base
        self.ckdiv = 0
        self.INIT, self.CCE = reg.bit('CCCR', 'INIT'), reg.bit('CCCR', 'CCE')
        self.cccr_protected = sum(reg.bit('CCCR', f) for f in (
            'ASM', 'MON', 'DAR', 'TEST', 'FDOE', 'BRSE', 'PXHD', 'EFBI'
            , 'TXP', 'NISO'))
        self.cccr_rw = self.cccr_protected | reg.bit('CCCR', 'CSR')
        self.ir_bits = {}
        self.groups = []
        for group, flags in self.IR_GROUPS:
            mask = 0
            for flag in flags:
                self.ir_bits[flag] = reg.bit('IR', flag)
                mask |= self.ir_bits[flag]
            self.groups.append((reg.bit('ILS', group), mask))
        self.ram = FdcanRam(emu, header.get("SRAMCAN_BASE"), self)
        self.bus = None
        self.pins = None
        self.enable = None
        self._power_on()
        Peripheral.__init__(self, emu, base)
    def _power_on(self):
        self.regs = dict(self.RESET)
        self.cccr = self.INIT
        self.init = True
        self.init_gen = self.join_gen = self.local_gen = 0
        self.on_bus = False
        self.ir = 0
        self.tec = self.rec = 0
        self.lec = 7
        self.bus_off = False
        self.suspend_until = 0.
        self.sending = None
        self._reset_fifos()
    def _reset_fifos(self):
        self.rx = [{'put': 0, 'get': 0, 'fill': 0} for i in range(2)]
        self.tx_put = 0
        self.tx_order = []
        self.txbrp = self.txbto = self.txbcf = self.tx_cancel = 0
    def connect(self, bus, tx_pin, rx_pin, alt_function, enable=None):
        # "enable" is the pin (and its level) that switches the
        # transceiver on, if the board has one
        self.pins = (tx_pin, rx_pin, alt_function)
        self.enable = enable
        bus.attach(self)
    def connected(self):
        if self.pins is None:
            return False
        tx_pin, rx_pin, alt_function = self.pins
        chip = self.chip
        for pin in (tx_pin, rx_pin):
            if (chip.pin_mode(pin) != 2
                or chip.pin_alt_function(pin) != alt_function):
                return False
        if self.enable is not None:
            pin, level = self.enable
            if chip.pin_mode(pin) != 1 or chip.pin_level(pin) != level:
                return False
        return True
    # Registers
    def field(self, reg, field):
        return self.reg.get(self.regs.get(reg, 0), reg, field)
    def bit_timing(self):
        clock = self.kernel_clock()
        pdiv = self.ckdiv & 0xf
        clock /= (pdiv * 2 if pdiv else 1)
        seg1 = self.field('NBTP', 'NTSEG1') + 1
        seg2 = self.field('NBTP', 'NTSEG2') + 1
        brp = self.field('NBTP', 'NBRP') + 1
        return {'clock': clock, 'prescaler': brp, 'seg1': seg1, 'seg2': seg2
                , 'sjw': self.field('NBTP', 'NSJW') + 1
                , 'bitrate': clock / (brp * (1. + seg1 + seg2))
                , 'sample_point': (1. + seg1) / (1. + seg1 + seg2)}
    def _set_ir(self, *flags):
        for flag in flags:
            self.ir |= self.ir_bits[flag]
        self._update_irq()
    def _update_irq(self):
        active = self.ir & self.regs.get('IE', 0)
        ils, ile = self.regs.get('ILS', 0), self.regs.get('ILE', 0)
        lines = [False, False]
        for bit, mask in self.groups:
            if active & mask:
                lines[bool(ils & bit)] = True
        for i in range(2):
            self.emu.set_irq(self.irqs[i], lines[i] and bool(ile & (1 << i)))
    def read32(self, off):
        if off == self.ckdiv_off:
            return self.ckdiv
        name = self.reg_names.get(off)
        reg = self.reg
        if name == 'CCCR':
            return (self.cccr & ~self.INIT) | (self.INIT if self.init else 0)
        if name == 'ENDN':
            return 0x87654321
        if name == 'ECR':
            return (reg.put('ECR', 'TEC', min(self.tec, 255))
                    | reg.put('ECR', 'REC', min(self.rec, 127))
                    | (reg.bit('ECR', 'RP') if self.rec >= 128 else 0))
        if name == 'PSR':
            if not self.on_bus:
                act = 0
            elif self.sending is not None:
                act = 3
            else:
                act = 2 if self.bus.busy else 1
            value = (reg.put('PSR', 'LEC', self.lec)
                     | reg.put('PSR', 'ACT', act) | reg.put('PSR', 'DLEC', 7))
            if self.tec >= 128 or self.rec >= 128:
                value |= reg.bit('PSR', 'EP')
            if self.tec >= 96 or self.rec >= 96:
                value |= reg.bit('PSR', 'EW')
            if self.bus_off:
                value |= reg.bit('PSR', 'BO')
            self.lec = 7
            return value
        if name == 'IR':
            return self.ir
        if name in ('RXF0S', 'RXF1S'):
            n = int(name[3])
            f = self.rx[n]
            lost = self.ir & self.ir_bits['RF%dL' % (n,)]
            return (f['fill'] | f['get'] << 8 | f['put'] << 16
                    | (f['fill'] == self.FIFO_SIZE) << 24 | bool(lost) << 25)
        if name == 'TXFQS':
            if self.field('TXBC', 'TFQM'):
                free = [i for i in range(self.FIFO_SIZE)
                        if not self.txbrp & (1 << i)]
                return ((free[0] if free else 0) << 16) | (not free) << 21
            count = len(self.tx_order)
            get = self.tx_order[0] if count else self.tx_put
            return ((self.FIFO_SIZE - count) | get << 8 | self.tx_put << 16
                    | (count == self.FIFO_SIZE) << 21)
        if name == 'TXBRP':
            return self.txbrp
        if name == 'TXBTO':
            return self.txbto
        if name == 'TXBCF':
            return self.txbcf
        return self.regs.get(name, 0)
    def _config_open(self, name):
        if self.init and self.cccr & self.CCE:
            return True
        self.problem("%s written while it is write-protected (it needs"
                     " INIT and CCE)" % (name,))
        return False
    def write32(self, off, value):
        if off == self.ckdiv_off:
            if self._config_open("CKDIV"):
                self.ckdiv = value & 0xf
            return
        name = self.reg_names.get(off)
        if name == 'CCCR':
            self._write_cccr(value)
        elif name in self.PROTECTED:
            if self._config_open(name):
                self.regs[name] = value
        elif name == 'IR':
            self.ir &= ~value
            self._update_irq()
        elif name in ('IE', 'ILS', 'ILE', 'TXBTIE', 'TXBCIE'):
            self.regs[name] = value
            self._update_irq()
        elif name in ('RXF0A', 'RXF1A'):
            self._rx_ack(int(name[3]), value & 7)
        elif name == 'TXBAR':
            self._tx_add(value & 7)
        elif name == 'TXBCR':
            self._tx_cancel_request(value & 7)
        else:
            self.problem("Write to register 0x%x (%s)" % (off, name))
    def _write_cccr(self, value):
        want_init = bool(value & self.INIT)
        had_cce = bool(self.cccr & self.CCE)
        cce = bool(value & self.CCE)
        if cce and not had_cce:
            if not self.init:
                self.problem("CCE set while the controller is not in INIT")
                cce = False
            else:
                # This is what empties the fifos
                self._reset_fifos()
        config = value & self.cccr_rw
        changed = (config ^ self.cccr) & self.cccr_protected
        if changed and not (self.init and had_cce):
            self.problem("Protected bits of CCCR changed (0x%x) without"
                         " INIT and CCE" % (changed,))
            config = ((config & ~self.cccr_protected)
                      | (self.cccr & self.cccr_protected))
        self.cccr = (config | (self.CCE if cce else 0)
                     | (self.INIT if want_init else 0))
        # The bit crosses to the clock of the CAN core and back
        self.init_gen += 1
        gen = self.init_gen
        if want_init == self.init:
            return
        clock = self.kernel_clock()
        if not clock:
            self.problem("INIT written with no kernel clock: the controller"
                         " will not follow")
            return
        self.emu.after_s(3. / clock + 2. / self.chip.pclk(self.base)
                         , lambda: self._init_done(gen, want_init))
    def _init_done(self, gen, want_init):
        if gen != self.init_gen or want_init == self.init:
            return
        if want_init:
            self.init = True
            self._leave_bus()
            return
        self.cccr &= ~self.CCE
        self.init = False
        self._join_bus()
    def _leave_bus(self):
        self.on_bus = False
        self.join_gen += 1
        self.local_gen += 1
        if self.sending is not None:
            self.sending = None
            if self.bus is not None:
                self.bus.abort(self)
    def _join_bus(self):
        timing = self.bit_timing()
        bus = self.bus
        if bus is None:
            return
        if abs(timing['bitrate'] - bus.bitrate) > 0.005 * bus.bitrate:
            self.problem("%.1f bit/s on a bus that runs at %d"
                         % (timing['bitrate'], bus.bitrate))
        if timing['sjw'] > min(timing['seg1'], timing['seg2']):
            self.problem("The synchronization jump width is larger than a"
                         " phase segment")
        # A node joins after 11 recessive bits (129 times that after it
        # went "bus off")
        self.join_gen += 1
        gen = self.join_gen
        def joined():
            if gen != self.join_gen:
                return
            if self.bus_off:
                self.bus_off = False
                self.tec = self.rec = 0
                self._set_ir('BO')
            self.on_bus = True
            self._tx_kick()
        bus.when_recessive(129 if self.bus_off else 1, joined)
    # Receiving
    def listening(self):
        return self.on_bus and self.connected()
    def rx_error(self):
        self.rec += 1
        self.lec = 2
        self._error_state()
    def rx_frame(self, frame, time):
        if self.rec >= 128:
            self.rec = 127
        elif self.rec:
            self.rec -= 1
        self.lec = 0
        self._error_state()
        if frame.fd and not self.cccr & self.reg.bit('CCCR', 'FDOE'):
            self.problem("An FD frame arrived with FD operation disabled")
            return
        if self.field('RXGFC', 'LSS') or self.field('RXGFC', 'LSE'):
            self.problem("Filter lists are not modeled")
        if frame.extended:
            reject, accept = 'RRFE', self.field('RXGFC', 'ANFE')
        else:
            reject, accept = 'RRFS', self.field('RXGFC', 'ANFS')
        if (frame.rtr and self.field('RXGFC', reject)) or accept > 1:
            return
        f = self.rx[accept]
        if f['fill'] == self.FIFO_SIZE:
            if not self.field('RXGFC', 'F%dOM' % (accept,)):
                self._set_ir('RF%dL' % (accept,))
                return
            f['get'] = (f['get'] + 1) % self.FIFO_SIZE
            f['fill'] -= 1
        can_id = frame.can_id if frame.extended else frame.can_id << 18
        words = [can_id | frame.rtr << 29 | frame.extended << 30
                 , frame.dlc << 16 | frame.brs << 20 | frame.fd << 21
                 | 1 << 31]
        data = frame.data + bytes(-len(frame.data) % 4)
        words.extend(struct.unpack("<%dI" % (len(data) // 4,), data))
        pos = (self.RAM_RXF[accept] + f['put'] * self.ELEMENT) // 4
        self.ram.words[pos:pos + len(words)] = words
        f['put'] = (f['put'] + 1) % self.FIFO_SIZE
        f['fill'] += 1
        flags = ['RF%dN' % (accept,)]
        if f['fill'] == self.FIFO_SIZE:
            flags.append('RF%dF' % (accept,))
        self._set_ir(*flags)
    def _rx_ack(self, n, index):
        f = self.rx[n]
        count = (index - f['get']) % self.FIFO_SIZE + 1
        if index >= self.FIFO_SIZE or count > f['fill']:
            self.problem("Rx fifo %d: element %d acknowledged with %d"
                         " elements from %d on in it"
                         % (n, index, f['fill'], f['get']))
            return
        f['get'] = (index + 1) % self.FIFO_SIZE
        f['fill'] -= count
    # Sending
    def ram_written(self, off):
        index = (off - self.RAM_TXB) // self.ELEMENT
        if 0 <= index < self.FIFO_SIZE and self.txbrp & (1 << index):
            self.problem("Tx buffer %d written while its transmission is"
                         " pending" % (index,))
    def _tx_add(self, bits):
        queue_mode = self.field('TXBC', 'TFQM')
        for index in range(self.FIFO_SIZE):
            if not bits & (1 << index):
                continue
            if self.txbrp & (1 << index):
                self.problem("Transmission of buffer %d requested while it"
                             " is pending: ignored" % (index,))
                continue
            if not queue_mode and index != self.tx_put:
                self.problem("Transmission of buffer %d requested with the"
                             " put index of the fifo at %d"
                             % (index, self.tx_put))
            self.txbrp |= 1 << index
            self.txbto &= ~(1 << index)
            self.txbcf &= ~(1 << index)
            self.tx_order.append(index)
            self.tx_put = (self.tx_put + 1) % self.FIFO_SIZE
        self._tx_kick()
    def _tx_cancel_request(self, bits):
        if not self.field('TXBC', 'TFQM'):
            self.problem("TXBCR written: transmit cancellation is not"
                         " intended for Tx fifo operation")
        for index in range(self.FIFO_SIZE):
            if not bits & self.txbrp & (1 << index):
                continue
            if index == self.sending:
                # It ends with the attempt that is on the bus
                self.tx_cancel |= 1 << index
            else:
                self._tx_remove(index, cancelled=True)
    def _tx_remove(self, index, cancelled=False):
        self.txbrp &= ~(1 << index)
        self.tx_cancel &= ~(1 << index)
        self.tx_order.remove(index)
        flags = []
        if cancelled:
            self.txbcf |= 1 << index
            if self.regs.get('TXBCIE', 0) & (1 << index):
                flags.append('TCF')
        else:
            self.txbto |= 1 << index
            if self.regs.get('TXBTIE', 0) & (1 << index):
                flags.append('TC')
        if not self.tx_order:
            flags.append('TFE')
        self._set_ir(*flags)
    def _tx_element(self, index):
        pos = (self.RAM_TXB + index * self.ELEMENT) // 4
        words = self.ram.words[pos:pos + self.ELEMENT // 4]
        t0, t1 = words[0], words[1]
        extended = bool(t0 & (1 << 30))
        can_id = t0 & 0x1fffffff if extended else (t0 >> 18) & 0x7ff
        fd = bool(t1 & (1 << 21)
                  and self.cccr & self.reg.bit('CCCR', 'FDOE'))
        brs = bool(fd and t1 & (1 << 20)
                   and self.cccr & self.reg.bit('CCCR', 'BRSE'))
        dlc = (t1 >> 16) & 0xf
        size = CAN_DLC_LEN[dlc] if fd else min(dlc, 8)
        data = struct.pack("<16I", *words[2:18])[:size]
        return CanFrame(can_id, data, extended=extended, fd=fd, brs=brs
                        , rtr=bool(t0 & (1 << 29)))
    def _tx_next(self):
        if not self.tx_order:
            return None
        if not self.field('TXBC', 'TFQM'):
            return self.tx_order[0]
        return min(self.tx_order, key=lambda index: (
            self._tx_element(index).arbitration_key(), index))
    def _tx_kick(self):
        if not self.on_bus or not self.tx_order or self.sending is not None:
            return
        if self.connected():
            self.bus.request()
            return
        # What the controller sends does not come back on its Rx pin
        self.problem("A frame is sent with the pins or the transceiver not"
                     " set up")
        self.local_gen += 1
        gen = self.local_gen
        self.sending = self._tx_next()
        def failed():
            if gen == self.local_gen:
                self.tx_result('bit', None)
        self.emu.after_s(self.bus.bits(1 + CanBus.ERROR_BITS
                                       + CanBus.IFS_BITS), failed)
    def tx_frame(self):
        if (not self.on_bus or not self.connected()
            or self.emu.time() < self.suspend_until):
            return None
        index = self._tx_next()
        if index is None:
            return None
        self.tx_candidate = index
        return self._tx_element(index)
    def tx_start(self, frame):
        self.sending = self.tx_candidate
    def tx_result(self, result, frame):
        index, self.sending = self.sending, None
        if index is None:
            return
        if result == 'ok':
            if self.tec:
                self.tec -= 1
            self.lec = 0
            self._tx_remove(index)
            self._error_state()
            return
        passive = self.tec >= 128
        if result == 'noack':
            self.lec = 3
            # A lone node stays "error passive": it does not go bus off
            if not passive:
                self.tec += 8
        else:
            self.lec = 4
            self.tec += 8
        self._error_state()
        if self.tec > 255:
            self.bus_off = True
            self.init = True
            self.cccr |= self.INIT
            self.init_gen += 1
            self.on_bus = False
            self.join_gen += 1
            self._set_ir('BO')
            return
        if self.tx_cancel & (1 << index):
            self._tx_remove(index, cancelled=True)
        elif self.cccr & self.reg.bit('CCCR', 'DAR'):
            self._tx_remove(index, cancelled=True)
        if passive:
            # "Suspend transmission": 8 bits more than the others wait
            bus = self.bus
            wait = bus.bits(CanBus.IFS_BITS + 8)
            self.suspend_until = self.emu.time() + wait
            self.emu.after_s(wait + bus.bits(0.01), self._tx_kick)
        elif not self.connected():
            self._tx_kick()
    def _error_state(self):
        state = (self.tec >= 96 or self.rec >= 96
                 , self.tec >= 128 or self.rec >= 128)
        old = getattr(self, 'error_state', (False, False))
        self.error_state = state
        flags = []
        if state[0] != old[0]:
            flags.append('EW')
        if state[1] != old[1]:
            flags.append('EP')
        if flags:
            self._set_ir(*flags)


######################################################################
# USB device controller (the "USB_DRD_FS" block) and a host for it
######################################################################

class UsbPma(Peripheral):
    # The packet memory: buffer descriptors and buffers
    name = "USB packet memory"
    SIZE = 2048
    def __init__(self, emu, base):
        self.words = [0] * (self.SIZE // 4)
        Peripheral.__init__(self, emu, base)
    def read32(self, off):
        if off >= self.SIZE:
            self.problem("Read behind the packet memory")
            return 0
        return self.words[off >> 2]
    def write32(self, off, value):
        if off >= self.SIZE:
            self.problem("Write behind the packet memory")
            return
        self.words[off >> 2] = value
    def get(self, addr, count):
        if addr & 3 or addr + count > self.SIZE:
            self.problem("A buffer at 0x%x with %d bytes" % (addr, count))
            return bytes(count)
        first, last = addr >> 2, (addr + count + 3) >> 2
        data = struct.pack("<%dI" % (last - first,), *self.words[first:last])
        return data[:count]
    def put(self, addr, data):
        if addr & 3 or addr + len(data) > self.SIZE:
            self.problem("A buffer at 0x%x with %d bytes" % (addr, len(data)))
            return
        first = addr >> 2
        for i in range(0, len(data), 4):
            chunk = data[i:i + 4]
            old = struct.pack("<I", self.words[first + i // 4])
            self.words[first + i // 4] = struct.unpack(
                "<I", chunk + old[len(chunk):])[0]

class UsbDrd(Peripheral):
    name = "USB"
    DISABLED, STALL, NAK, VALID = range(4)
    CONTROL = 1
    def __init__(self, emu, base, header, chip, irqn, kernel_clock):
        self.chip = chip
        self.irqn = irqn
        self.kernel_clock = kernel_clock
        self.r = header.offsets("USB_DRD_TypeDef")
        self.reg_names = {off: name for name, off in self.r.items()}
        get = header.get
        self.VTRX, self.VTTX = get("USB_CHEP_VTRX"), get("USB_CHEP_VTTX")
        self.DTOG_RX = get("USB_CHEP_DTOG_RX")
        self.DTOG_TX = get("USB_CHEP_DTOG_TX")
        self.STRX, self.STTX = get("USB_CHEP_RX_STRX"), get("USB_CHEP_TX_STTX")
        self.strx_pos = get("USB_CHEP_RX_STRX_Pos")
        self.sttx_pos = get("USB_CHEP_TX_STTX_Pos")
        self.SETUP, self.KIND = get("USB_CHEP_SETUP"), get("USB_CHEP_KIND")
        self.UTYPE, self.utype_pos = (get("USB_CHEP_UTYPE")
                                      , get("USB_CHEP_UTYPE_Pos"))
        self.ADDR = get("USB_CHEP_ADDR")
        self.USBRST, self.PDWN = get("USB_CNTR_USBRST"), get("USB_CNTR_PDWN")
        self.CTR, self.DIR = get("USB_ISTR_CTR"), get("USB_ISTR_DIR")
        self.RESET, self.PMAOVR = get("USB_ISTR_RESET"), get("USB_ISTR_PMAOVR")
        self.EF, self.DPPU = get("USB_DADDR_EF"), get("USB_BCDR_DPPU")
        self.pma = UsbPma(emu, get("USB_DRD_PMAADDR"))
        self.host = None
        self.chep = [0] * 8
        self.blocked = [False] * 8
        self.cntr = self.USBRST | self.PDWN
        self.istr = self.daddr = self.bcdr = 0
        Peripheral.__init__(self, emu, base)
    # Registers
    def _core_reset(self):
        self.chep = [0] * 8
        self.blocked = [False] * 8
        self.istr = self.daddr = 0
    def _is_dbuf(self, value):
        return bool(value & self.KIND) and not value & self.UTYPE
    def _istr(self):
        value = self.istr
        best = None
        for n, chep in enumerate(self.chep):
            if chep & (self.VTRX | self.VTTX):
                key = (not self._is_dbuf(chep), n)
                if best is None or key < best:
                    best = key
        if best is not None:
            n = best[1]
            value |= self.CTR | n
            if self.chep[n] & self.VTRX:
                value |= self.DIR
        return value
    def _update_irq(self):
        self.emu.set_irq(self.irqn, bool(self._istr() & self.cntr & 0x3ff00))
    def read32(self, off):
        if off < 0x20:
            return self.chep[off >> 2]
        name = self.reg_names.get(off)
        if name == 'CNTR':
            return self.cntr
        if name == 'ISTR':
            return self._istr()
        if name == 'FNR':
            return int(self.emu.time() * 1000.) & 0x7ff
        if name == 'DADDR':
            return self.daddr
        if name == 'BCDR':
            return self.bcdr
        return 0
    def write32(self, off, value):
        if off < 0x20:
            self._write_chep(off >> 2, value)
            if self.host is not None:
                self.host.device_changed()
            return
        name = self.reg_names.get(off)
        if name == 'CNTR':
            self.cntr = value
            if value & self.USBRST:
                self._core_reset()
            self._update_irq()
        elif name == 'ISTR':
            # Flags are cleared by writing 0 to them
            self.istr &= value
            self._update_irq()
        elif name == 'DADDR':
            self.daddr = value & 0xff
        elif name == 'BCDR':
            old, self.bcdr = self.bcdr, value
            if (old ^ value) & self.DPPU:
                self._pullup(bool(value & self.DPPU))
        elif name != 'LPMCSR':
            self.problem("Write to register 0x%x" % (off,))
        if self.host is not None:
            self.host.device_changed()
    def _pullup(self, on):
        if on:
            clock = self.kernel_clock()
            if abs(clock - 48e6) > 0.0025 * 48e6:
                self.problem("A clock of %d Hz (USB needs 48MHz to 0.25%%)"
                             % (clock,))
        if self.host is not None:
            self.host.pullup_changed(on)
    def _write_chep(self, n, value):
        if self.cntr & self.USBRST:
            self.problem("Endpoint register written with the controller"
                         " held in reset")
            return
        old = self.chep[n]
        rw = self.ADDR | self.KIND | self.UTYPE
        toggle = self.DTOG_RX | self.STRX | self.DTOG_TX | self.STTX
        flags = self.VTRX | self.VTTX
        new = ((value & rw) | ((old ^ value) & toggle)
               | (old & value & flags) | (old & self.SETUP))
        self.chep[n] = new
        if self._is_dbuf(new):
            # The application gives a buffer back by toggling "SW_BUF":
            # the toggle bit of the direction that is not used
            if new & self.STTX:
                swapped = (old ^ new) & self.DTOG_RX
            else:
                swapped = (old ^ new) & self.DTOG_TX
            if swapped:
                self.blocked[n] = not self._dbuf_differ(new)
        else:
            self.blocked[n] = False
        self._update_irq()
    def _dbuf_differ(self, chep):
        return bool(chep & self.DTOG_RX) != bool(chep & self.DTOG_TX)
    # Buffer descriptors
    def _desc(self, n, second):
        return self.pma.words[n * 2 + second]
    def _set_count(self, n, second, count):
        index = n * 2 + second
        self.pma.words[index] = ((self.pma.words[index] & ~(0x3ff << 16))
                                 | (count << 16))
    def _rx_store(self, n, second, data):
        desc = self._desc(n, second)
        blocks = (desc >> 26) & 0x1f
        size = (blocks + 1) * 32 if desc & (1 << 31) else blocks * 2
        if len(data) > size:
            self.problem("Endpoint register %d: %d bytes arrived for a"
                         " buffer of %d" % (n, len(data), size))
            self.istr |= self.PMAOVR
            data = data[:size]
        self.pma.put(desc & 0xffff, data)
        self._set_count(n, second, len(data))
    # The bus (called by the host model)
    def bus_reset(self):
        if self.cntr & (self.USBRST | self.PDWN):
            return
        self._core_reset()
        self.istr |= self.RESET
        self._update_irq()
    def _find(self, addr, ep, rx):
        if self.cntr & (self.USBRST | self.PDWN) or not self.daddr & self.EF:
            return None
        if (self.daddr & 0x7f) != addr:
            return None
        for n, chep in enumerate(self.chep):
            if (chep & self.ADDR) == ep and chep & (self.STRX if rx
                                                    else self.STTX):
                return n
        return None
    def _stat(self, n, rx):
        if rx:
            return (self.chep[n] & self.STRX) >> self.strx_pos
        return (self.chep[n] & self.STTX) >> self.sttx_pos
    def _set_stat(self, n, rx, stat):
        if rx:
            self.chep[n] = ((self.chep[n] & ~self.STRX)
                            | (stat << self.strx_pos))
        else:
            self.chep[n] = ((self.chep[n] & ~self.STTX)
                            | (stat << self.sttx_pos))
    def host_setup(self, addr, ep, data):
        # Returns True if the device acknowledged
        n = self._find(addr, ep, True)
        if n is None:
            return False
        chep = self.chep[n]
        if ((chep & self.UTYPE) >> self.utype_pos != self.CONTROL
            or chep & self.VTRX):
            # A setup packet is dropped while the last one is not read
            return False
        self._rx_store(n, 1, data)
        self._set_stat(n, True, self.NAK)
        self._set_stat(n, False, self.NAK)
        self.chep[n] |= (self.SETUP | self.VTRX | self.DTOG_RX
                         | self.DTOG_TX)
        self._update_irq()
        return True
    def host_out(self, addr, ep, pid, data):
        # Returns 'ack', 'nak', 'stall' or None
        n = self._find(addr, ep, True)
        if n is None:
            return None
        chep = self.chep[n]
        stat = self._stat(n, True)
        if stat == self.STALL:
            return 'stall'
        if stat != self.VALID or (self._is_dbuf(chep) and self.blocked[n]):
            return 'nak'
        expected = bool(chep & self.DTOG_RX)
        if bool(pid) != expected:
            # A repeated packet: acknowledged again and dropped
            return 'ack'
        if self._is_dbuf(chep):
            self._rx_store(n, int(expected), data)
            self.chep[n] ^= self.DTOG_RX
            self.chep[n] |= self.VTRX
            self.blocked[n] = not self._dbuf_differ(self.chep[n])
        else:
            if (chep & self.KIND and data
                and (chep & self.UTYPE) >> self.utype_pos == self.CONTROL):
                # "STATUS_OUT": only an empty packet is expected
                self._set_stat(n, True, self.STALL)
                return 'stall'
            self._rx_store(n, 1, data)
            self.chep[n] ^= self.DTOG_RX
            self.chep[n] = (self.chep[n] | self.VTRX) & ~self.SETUP
            self._set_stat(n, True, self.NAK)
        self._update_irq()
        return 'ack'
    def host_in(self, addr, ep):
        # Returns (pid, data), 'nak', 'stall' or None
        n = self._find(addr, ep, False)
        if n is None:
            return None
        chep = self.chep[n]
        stat = self._stat(n, False)
        if stat == self.STALL:
            return 'stall'
        if stat != self.VALID or (self._is_dbuf(chep) and self.blocked[n]):
            return 'nak'
        pid = int(bool(chep & self.DTOG_TX))
        second = pid if self._is_dbuf(chep) else 0
        desc = self._desc(n, second)
        data = self.pma.get(desc & 0xffff, (desc >> 16) & 0x3ff)
        self.chep[n] ^= self.DTOG_TX
        self.chep[n] |= self.VTTX
        if self._is_dbuf(chep):
            self.blocked[n] = not self._dbuf_differ(self.chep[n])
        else:
            self._set_stat(n, False, self.NAK)
        self._update_irq()
        return pid, data

class UsbError(Exception):
    pass

class UsbHost:
    # A host with a serial port ("CDC ACM") driver.  It has the same
    # interface as the far end of a console UART.
    ADDRESS = 5
    def __init__(self, emu, usb, poll_gap=20e-6):
        self.emu = emu
        self.usb = usb
        # The time after which the host comes back to an endpoint that
        # was not ready
        self.poll_gap = poll_gap
        self.received = bytearray()
        self.listener = None
        self.reading = True
        self.out_packets = []
        self.busy = False
        self.task = None
        self.parked = None
        self.retry_pending = False
        self.configured = False
        self.error = None
        self.address = 0
        self.ep0_size = 8
        self.device = self.config = None
        self.strings = {}
        self.bulk_in = self.bulk_out = None
        self.in_toggle = self.out_toggle = 0
        self.in_wait = self.out_wait = False
        self.last_was_out = False
        self.transactions = 0
        self.naks = 0
        usb.host = self
    # The serial port
    def send(self, data):
        for i in range(0, len(data), 64):
            self.out_packets.append(bytes(data[i:i + 64]))
        self._kick()
    def take(self):
        data, self.received = bytes(self.received), bytearray()
        return data
    # Transactions
    def _time(self, data_bytes, handshake=True):
        # Token, data packet and handshake at 12Mbit/s
        bits = 35 + 4
        if data_bytes is not None:
            bits += 35 + 8 * data_bytes + 4
        if handshake:
            bits += 19 + 4
        return bits / 12e6
    def _start(self, kind, ep, data=None, pid=0):
        self.busy = True
        if kind == 'in':
            duration = self._time(None)
        else:
            duration = self._time(len(data))
        self.emu.after_s(duration, lambda: self._finish(kind, ep, data, pid))
    def _finish(self, kind, ep, data, pid):
        usb = self.usb
        self.transactions += 1
        if kind == 'setup':
            res = usb.host_setup(self.address, ep, data)
        elif kind == 'out':
            res = usb.host_out(self.address, ep, pid, data)
        else:
            res = usb.host_in(self.address, ep)
            if isinstance(res, tuple):
                # The data packet itself takes time too
                self.emu.after_s(self._time(len(res[1])) - self._time(None)
                                 , lambda: self._done(kind, ep, res))
                return
        self._done(kind, ep, res)
    def _done(self, kind, ep, res):
        self.busy = False
        if res == 'nak':
            self.naks += 1
        if self.task is not None:
            self._task_step(res)
        elif kind == 'out':
            if res == 'ack':
                self.out_packets.pop(0)
                self.out_toggle ^= 1
            elif res == 'nak':
                self.out_wait = True
            else:
                self._fail("Bulk out: %s" % (res,))
        else:
            if isinstance(res, tuple):
                pid, data = res
                if pid != self.in_toggle:
                    self.emu.problem("USB: a bulk packet with the wrong"
                                     " data toggle")
                else:
                    self.in_toggle ^= 1
                    self.received += data
                    if data and self.listener is not None:
                        self.listener()
            elif res == 'nak':
                self.in_wait = True
            else:
                self._fail("Bulk in: %s" % (res,))
        self._kick()
    def _fail(self, msg):
        if self.error is None:
            self.error = msg
            self.emu.problem("USB host: %s" % (msg,))
        self.configured = False
        self.task = None
    def device_changed(self):
        # The firmware wrote a register: an endpoint may be ready now
        if self.retry_pending:
            return
        if not (self.parked is not None or self.in_wait or self.out_wait):
            return
        self.retry_pending = True
        self.emu.after_s(self.poll_gap, self._retry)
    def _retry(self):
        self.retry_pending = False
        self.in_wait = self.out_wait = False
        if self.parked is not None and not self.busy:
            parked, self.parked = self.parked, None
            self._start(*parked)
            return
        self._kick()
    def _kick(self):
        if self.busy or not self.configured or self.task is not None:
            return
        can_out = bool(self.out_packets) and not self.out_wait
        can_in = self.reading and not self.in_wait
        if can_out and (not can_in or not self.last_was_out):
            self.last_was_out = True
            self._start('out', self.bulk_out, self.out_packets[0]
                        , self.out_toggle)
        elif can_in:
            self.last_was_out = False
            self._start('in', self.bulk_in)
    def set_reading(self, reading):
        self.reading = reading
        self._kick()
    # Enumeration
    def pullup_changed(self, on):
        if on and self.task is None and not self.configured:
            self.task = self._enumerate()
            self._task_step(None)
        elif not on:
            self.task = None
            self.configured = False
    def _task_step(self, res):
        try:
            step = self.task.send(res)
        except StopIteration:
            self.task = None
            self._kick()
            return
        except UsbError as e:
            self._fail(str(e))
            return
        if step[0] == 'delay':
            self.emu.after_s(step[1], lambda: self.task is not None
                             and self._task_step(None))
        else:
            self._start(*step)
    def _transact(self, *step):
        # A transaction of a control transfer, repeated while the
        # device answers "not ready"
        tries = 0
        while 1:
            res = yield step
            if res == 'nak':
                # Wait for the firmware to do something
                self.parked = step
                tries += 1
                if tries > 1000:
                    raise UsbError("The device stays busy")
                res = yield ('delay', 1.)
                continue
            return res
    def _control(self, request_type, request, value, index, length=0
                 , data=b""):
        setup = struct.pack("<BBHHH", request_type, request, value, index
                            , length if request_type & 0x80 else len(data))
        for i in range(3):
            res = yield ('setup', 0, setup)
            if res:
                break
            yield ('delay', 0.001)
        else:
            raise UsbError("No answer to a setup packet (request 0x%02x)"
                           % (request,))
        result = b""
        if request_type & 0x80:
            while len(result) < length:
                res = yield from self._transact('in', 0)
                if not isinstance(res, tuple):
                    raise UsbError("Request 0x%02x value 0x%04x: %s"
                                   % (request, value, res))
                result += res[1]
                if len(res[1]) < self.ep0_size:
                    break
            res = yield from self._transact('out', 0, b"", 1)
            if res != 'ack':
                raise UsbError("Request 0x%02x: status stage %s"
                               % (request, res))
            return result[:length]
        pid = 1
        for i in range(0, len(data), self.ep0_size):
            res = yield from self._transact('out', 0
                                            , data[i:i + self.ep0_size], pid)
            if res != 'ack':
                raise UsbError("Request 0x%02x: data stage %s"
                               % (request, res))
            pid ^= 1
        res = yield from self._transact('in', 0)
        if not isinstance(res, tuple) or res[1]:
            raise UsbError("Request 0x%02x value 0x%04x: status stage %s"
                           % (request, value, res))
        return b""
    def _get_descriptor(self, kind, index, length, lang=0):
        return self._control(0x80, 6, (kind << 8) | index, lang, length)
    def _get_string(self, index):
        if not index:
            return None
        head = yield from self._get_descriptor(3, index, 2, 0x0409)
        data = yield from self._get_descriptor(3, index, head[0], 0x0409)
        return data[2:].decode('utf-16-le')
    def _enumerate(self):
        usb = self.usb
        # Debounce, then a reset of the bus
        yield ('delay', 0.010)
        usb.bus_reset()
        yield ('delay', 0.010)
        self.address = 0
        self.ep0_size = 8
        head = yield from self._get_descriptor(1, 0, 8)
        self.ep0_size = head[7]
        yield from self._control(0x00, 5, self.ADDRESS, 0)
        yield ('delay', 0.002)
        self.address = self.ADDRESS
        self.device = dev = yield from self._get_descriptor(1, 0, 18)
        head = yield from self._get_descriptor(2, 0, 9)
        total = struct.unpack("<H", head[2:4])[0]
        self.config = config = yield from self._get_descriptor(2, 0, total)
        for name, index in (('manufacturer', dev[14]), ('product', dev[15])
                            , ('serial', dev[16])):
            self.strings[name] = yield from self._get_string(index)
        pos = 0
        while pos + 2 <= len(config):
            length, kind = config[pos], config[pos + 1]
            if kind == 5 and (config[pos + 3] & 3) == 2:
                if config[pos + 2] & 0x80:
                    self.bulk_in = config[pos + 2] & 0x0f
                else:
                    self.bulk_out = config[pos + 2]
            pos += max(length, 2)
        if self.bulk_in is None or self.bulk_out is None:
            raise UsbError("No bulk endpoints in the configuration")
        yield from self._control(0x00, 9, config[5], 0)
        # 115200 baud, 8 data bits (SET_LINE_CODING); DTR and RTS on
        yield from self._control(0x21, 0x20, 0, 0, data=struct.pack(
            "<IBBB", 115200, 0, 0, 8))
        yield from self._control(0x21, 0x22, 3, 0)
        self.in_toggle = self.out_toggle = 0
        self.configured = True
    def ids(self):
        return struct.unpack("<HH", self.device[8:12])


######################################################################
# STM32H503 (the xBuddy extension board)
######################################################################

class RccH5(Peripheral):
    name = "RCC"
    HSI, CSI, HSI48 = 64000000., 4000000., 48000000.
    def __init__(self, emu, base, header, chip, hse):
        self.chip = chip
        self.hse = float(hse)
        self.reg = reg = Regs(header, "RCC", "RCC_TypeDef")
        r = reg.off
        self.regs = {off: 0 for off in r.values()}
        self.regs[r['CR']] = reg.bit('CR', 'HSION') | reg.put('CR', 'HSIDIV', 1)
        self.sysclk = self.hclk = self.HSI / 2
        self.pclk = [self.hclk] * 3
        Peripheral.__init__(self, emu, base)
    def read32(self, off):
        reg, r = self.reg, self.reg.off
        value = self.regs.get(off, 0)
        if off == r['CR']:
            for on, rdy in (('HSION', 'HSIRDY'), ('CSION', 'CSIRDY')
                            , ('HSI48ON', 'HSI48RDY'), ('HSEON', 'HSERDY')
                            , ('PLL1ON', 'PLL1RDY'), ('PLL2ON', 'PLL2RDY')):
                if value & reg.bit('CR', on):
                    value |= reg.bit('CR', rdy)
            value |= reg.bit('CR', 'HSIDIVF')
        elif off == r['CFGR1']:
            value |= reg.put('CFGR1', 'SWS', reg.get(value, 'CFGR1', 'SW'))
        return value
    def write32(self, off, value):
        self.regs[off] = value
        self._update()
    def get(self, reg, field):
        return self.reg.get(self.regs[self.reg.off[reg]], reg, field)
    def enabled(self, reg, field):
        return bool(self.get(reg, field))
    def _hsi(self):
        return self.HSI / (1 << self.get('CR', 'HSIDIV'))
    def _pll1_vco(self):
        src = (0., self._hsi(), self.CSI, self.hse)[
            self.get('PLL1CFGR', 'PLL1SRC')]
        m = self.get('PLL1CFGR', 'PLL1M')
        if not m or not src:
            return 0., 0.
        return src / m, src / m * (self.get('PLL1DIVR', 'PLL1N') + 1)
    def pll1(self, output):
        if not self.enabled('CR', 'PLL1ON') or not self.enabled(
                'PLL1CFGR', 'PLL1%sEN' % (output,)):
            return 0.
        ref, vco = self._pll1_vco()
        return vco / (self.get('PLL1DIVR', 'PLL1' + output) + 1)
    def usb_clk(self):
        sel = self.get('CCIPR4', 'USBSEL')
        if sel == 1:
            return self.pll1('Q')
        if sel == 3 and self.enabled('CR', 'HSI48ON'):
            return self.HSI48
        return 0.
    def fdcan_clk(self):
        sel = self.get('CCIPR5', 'FDCANSEL')
        if sel == 0 and self.enabled('CR', 'HSEON'):
            return self.hse
        if sel == 1:
            return self.pll1('Q')
        return 0.
    def _update(self):
        sw = self.get('CFGR1', 'SW')
        if sw == 3:
            sysclk = self.pll1('P')
            ref, vco = self._pll1_vco()
            if not sysclk:
                self.problem("The system clock is switched to a PLL output"
                             " that is off")
            low = 1e6 * (1 << self.get('PLL1CFGR', 'PLL1RGE'))
            if not low <= ref <= 2 * low:
                self.problem("PLL input of %d Hz with the range set to"
                             " %d-%d MHz" % (ref, low / 1e6, low / 5e5))
            if self.get('PLL1CFGR', 'PLL1VCOSEL'):
                vco_range = (150e6, 420e6)
            else:
                vco_range = (192e6, 836e6)
            if not vco_range[0] <= vco <= vco_range[1]:
                self.problem("PLL VCO at %d Hz" % (vco,))
            if not self.get('PLL1DIVR', 'PLL1P') & 1:
                self.problem("An odd division of the PLL for the system"
                             " clock")
        elif sw == 2:
            if not self.enabled('CR', 'HSEON'):
                self.problem("The system clock is switched to a crystal"
                             " oscillator that is off")
            sysclk = self.hse
        elif sw == 1:
            sysclk = self.CSI
        else:
            sysclk = self._hsi()
        hpre = self.get('CFGR2', 'HPRE')
        hclk = sysclk / (1, 2, 4, 8, 16, 64, 128, 256, 512)[
            hpre - 7 if hpre >= 8 else 0]
        def apb(code):
            return hclk / (2 << (code - 4) if code >= 4 else 1)
        self.sysclk, self.hclk = sysclk, hclk
        self.pclk = [apb(self.get('CFGR2', 'PPRE%d' % (i,)))
                     for i in (1, 2, 3)]
        if hclk and hclk != self.emu.hclk:
            vos = self.chip.voltage_scale()
            limit = (100e6, 150e6, 200e6, 250e6)[vos]
            if hclk > limit:
                self.problem("%d Hz at voltage scale %d (up to %d MHz)"
                             % (hclk, 3 - vos, limit / 1e6))
            # A wait state for every 42MHz (at voltage scale 0)
            latency = self.chip.flash.regs.get(0, 0) & 0xf
            if vos == 3 and hclk > 42e6 * (latency + 1):
                self.problem("%d Hz with %d flash wait states"
                             % (hclk, latency))
            self.emu.set_hclk(hclk)

class PwrH5(Peripheral):
    name = "PWR"
    def __init__(self, emu, base, header):
        self.reg = Regs(header, "PWR", "PWR_TypeDef")
        self.regs = {}
        Peripheral.__init__(self, emu, base)
    def vos(self):
        return self.reg.get(self.regs.get(self.reg.off['VOSCR'], 0)
                            , 'VOSCR', 'VOS')
    def read32(self, off):
        reg = self.reg
        if off == reg.off['VOSSR']:
            return (reg.bit('VOSSR', 'VOSRDY') | reg.bit('VOSSR', 'ACTVOSRDY')
                    | reg.put('VOSSR', 'ACTVOS', self.vos()))
        return self.regs.get(off, 0)
    def write32(self, off, value):
        self.regs[off] = value

class Stm32H503(Chip):
    # The STM32H503 as it sits on the xBuddy extension board
    HEADER = os.path.join(LIB_DIR, "stm32h5", "include", "stm32h503xx.h")
    def __init__(self, hse=24000000, verbose=False):
        header = Header(self.HEADER)
        get = header.get
        emu = CortexM('cortex-m33', flash=(0x08000000, 0x20000)
                      , rams=[(0x20000000, 0x8000)]
                      , roms=[(get("UID_BASE"), bytes(range(0x50, 0x5c)))]
                      , verbose=verbose)
        Chip.__init__(self, emu, header)
        self.rcc = rcc = self.add(RccH5(emu, get("RCC_BASE"), header
                                        , self, hse))
        emu.set_hclk(rcc.hclk)
        self.flash = Storage(emu, get("FLASH_R_BASE"), "FLASH")
        self.pwr = self.add(PwrH5(emu, get("PWR_BASE"), header))
        self.crs = Storage(emu, get("CRS_BASE"), "CRS")
        self.crs.clock = lambda: rcc.enabled('APB1LENR', 'CRSEN')
        self.add_gpios(4)
        self.gpios[7] = self.add(Gpio(emu, get("GPIOH_BASE"), 7, header
                                      , self))
        for port, gpio in self.gpios.items():
            gpio.clock = (lambda port=port: bool(
                rcc.regs[rcc.reg.off['AHB2ENR']] & (1 << port)))
        irqs = header.irqs
        self.usb = self.add(UsbDrd(emu, get("USB_DRD_FS_BASE"), header, self
                                   , irqs['USB_DRD_FS'], rcc.usb_clk))
        self.usb.clock = lambda: rcc.enabled('APB2ENR', 'USBEN')
        self.usb.pma.clock = self.usb.clock
        self.fdcan = self.add(Fdcan(
            emu, get("FDCAN1_BASE"), "FDCAN1", header, self
            , (irqs['FDCAN1_IT0'], irqs['FDCAN1_IT1']), rcc.fdcan_clk))
        self.fdcan.clock = lambda: rcc.enabled('APB1HENR', 'FDCANEN')
        self.fdcan.ram.clock = self.fdcan.clock
        self.iwdg = self.add(Iwdg(emu, get("IWDG_BASE")))
        for name, irqn in irqs.items():
            if irqn >= 0:
                emu.name_irq(irqn, name)
    def voltage_scale(self):
        return self.pwr.vos()
    def pclk(self, base):
        get = self.header.get
        if base >= get("APB3PERIPH_BASE"):
            return self.rcc.pclk[2]
        if base >= get("AHB1PERIPH_BASE"):
            return self.rcc.hclk
        if base >= get("APB2PERIPH_BASE"):
            return self.rcc.pclk[1]
        return self.rcc.pclk[0]
