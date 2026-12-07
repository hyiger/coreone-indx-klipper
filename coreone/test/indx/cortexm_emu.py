# Emulator of an ARM Cortex-M micro-controller for the firmware tests
#
# The firmware image (the ELF file that "make" produces for the real
# board) runs unchanged in the Unicorn CPU emulator.  This file adds
# what Unicorn does not have: the interrupt controller with the
# exception entry and return, the SysTick and DWT cycle counters, and a
# bus for register-level models of the chip's peripherals (see
# stm32_emu.py).
#
# Time is virtual.  It advances with the code that runs (one cycle per
# 16 bits of code, which is a fair average for a Cortex-M4 but no more
# than that) and jumps to the next event while the processor sleeps, so
# everything a peripheral does happens at an exact, reproducible time.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import bisect, heapq, struct

from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS,
                     UC_HOOK_BLOCK, UC_HOOK_INTR, UC_PROT_READ, UC_PROT_EXEC)
from unicorn import arm_const as A
from elftools.elf.elffile import ELFFile

CPU_MODELS = {
    'cortex-m4': A.UC_CPU_ARM_CORTEX_M4,
    'cortex-m33': A.UC_CPU_ARM_CORTEX_M33,
}

EXC_HARDFAULT, EXC_SYSTICK, EXC_IRQ0 = 3, 15, 16
# Cycles that the processor takes to enter and to leave an exception
EXC_ENTRY_CYCLES = EXC_EXIT_CYCLES = 12

# The interrupt numbers that Unicorn reports (qemu's EXCP_*)
QEMU_EXCP = {1: "undefined instruction", 2: "svc", 3: "prefetch abort",
             4: "data abort", 7: "breakpoint", 8: "exception return"}
QEMU_EXCP_EXIT = 8

SCS_BASE = 0xE000E000
BITBAND_REGION, BITBAND_ALIAS = 0x40000000, 0x42000000
BITBAND_ALIAS_END = 0x44000000
DWT_BASE = 0xE0001000

class EmuFault(Exception):
    pass

class Peripheral:
    # A block of registers.  A model overrides read32() and write32();
    # narrower accesses are served from those.
    name = "?"
    span = 0x400
    # Called to find if the bus clock of the peripheral is enabled
    clock = None
    def __init__(self, emu, base):
        self.emu = emu
        self.base = base
        emu.add_peripheral(self)
    def problem(self, msg):
        self.emu.problem("%s: %s" % (self.name, msg))
    def read32(self, off):
        return 0
    def write32(self, off, value):
        pass
    def read(self, off, size):
        value = self.read32(off & ~3)
        if size == 4 and not off & 3:
            return value
        return (value >> ((off & 3) * 8)) & ((1 << (size * 8)) - 1)
    def write(self, off, size, value):
        if size == 4 and not off & 3:
            self.write32(off, value)
            return
        self.problem("%d byte write to register 0x%x" % (size, off))

class Storage(Peripheral):
    # Registers that just keep what is written to them
    def __init__(self, emu, base, name, span=0x400, reset={}):
        self.name = name
        self.span = span
        self.regs = dict(reset)
        Peripheral.__init__(self, emu, base)
    def read32(self, off):
        return self.regs.get(off, 0)
    def write32(self, off, value):
        self.regs[off] = value
    def write(self, off, size, value):
        shift = (off & 3) * 8
        mask = ((1 << (size * 8)) - 1) << shift
        old = self.regs.get(off & ~3, 0)
        self.regs[off & ~3] = (old & ~mask) | ((value << shift) & mask)

class CortexM:
    def __init__(self, cpu, flash, rams, roms=(), prio_bits=4, has_fpu=True
                 , bitband=False, verbose=False):
        self.verbose = verbose
        # The Cortex-M3 and M4 show every bit of the first megabyte of
        # the peripherals as a word of its own
        self.bitband = bitband
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(CPU_MODELS[cpu])
        self.flash = flash
        self.rams = rams
        uc.mem_map(flash[0], flash[1], UC_PROT_READ | UC_PROT_EXEC)
        for base, size in rams:
            uc.mem_map(base, size)
        for base, data in roms:
            uc.mem_map(base & ~0xfff, 0x1000, UC_PROT_READ)
            uc.mem_write(base, data)
        self.has_fpu = has_fpu
        if has_fpu:
            uc.reg_write(A.UC_ARM_REG_C1_C0_2, 0xf << 20)
            uc.reg_write(A.UC_ARM_REG_FPEXC, 0x40000000)
        # Time
        self.cycles = 0
        self.hclk = 16000000.
        self.time_base = (0, 0.)
        self.events = []
        self.event_seq = 0
        self.next_stop = 0
        # Peripherals
        self.pmap = {}
        self.peripherals = []
        self.unmodeled = {}
        self.problems = []
        self.problem_set = set()
        uc.mmio_map(0x40000000, 0x20000000, self._mmio_read, 0x40000000
                    , self._mmio_write, 0x40000000)
        uc.mmio_map(0xE0000000, 0x100000, self._mmio_read, 0xE0000000
                    , self._mmio_write, 0xE0000000)
        # Interrupt controller
        self.prio_shift = 8 - prio_bits
        self.prio_mask = (0xff << self.prio_shift) & 0xff
        self.prio = [0] * (EXC_IRQ0 + 496)
        self.enabled = set(range(1, 16))
        self.pending = set()
        self.level = set()
        self.active = []
        self.irq_names = {EXC_SYSTICK: "SysTick"}
        self.irq_counts = {}
        self.vtor = flash[0]
        self.irq_dirty = False
        self.poll_mask = None
        self.intr = None
        self.sleeping = False
        self.stopped_for = None
        self.reset_requested = False
        self.pc = 0
        # SysTick and the cycle counter
        self.st_ctrl = self.st_load = 0
        self.st_cur, self.st_cycle, self.st_gen = 0, 0, 0
        self.st_flag = False
        self.demcr = self.dwt_ctrl = 0
        self.cyccnt_base = self.cyccnt_held = 0
        self.scs = {}
        self.symbols = {}
        self.sym_addrs = []
        self.sym_names = []
        uc.hook_add(UC_HOOK_BLOCK, self._block_hook)
        uc.hook_add(UC_HOOK_INTR, self._intr_hook)

    # Firmware image
    def load_elf(self, path):
        with open(path, 'rb') as f:
            elf = ELFFile(f)
            for seg in elf.iter_segments():
                if seg['p_type'] != 'PT_LOAD' or not seg['p_filesz']:
                    continue
                self.uc.mem_write(seg['p_paddr'], seg.data())
            symtab = elf.get_section_by_name('.symtab')
            funcs = []
            for sym in symtab.iter_symbols():
                if not sym.name or sym.name.startswith('$'):
                    continue
                self.symbols[sym.name] = (sym['st_value'], sym['st_size'])
                if sym['st_info']['type'] == 'STT_FUNC':
                    funcs.append((sym['st_value'] & ~1, sym.name))
        funcs.sort()
        self.sym_addrs = [a for a, n in funcs]
        self.sym_names = [n for a, n in funcs]
    def reset(self, vector_table=None):
        # Start at the reset vector (of an image that a bootloader starts)
        if vector_table is None:
            vector_table = self.vtor
        sp, pc = struct.unpack("<II", self.uc.mem_read(vector_table, 8))
        self.uc.reg_write(A.UC_ARM_REG_SP, sp)
        self.uc.reg_write(A.UC_ARM_REG_XPSR, 0x01000000)
        self.pc = pc & ~1
    def sym(self, name):
        return self.symbols[name][0]
    def where(self, addr):
        idx = bisect.bisect_right(self.sym_addrs, addr) - 1
        if idx < 0:
            return "0x%08x" % (addr,)
        return "%s+0x%x" % (self.sym_names[idx], addr - self.sym_addrs[idx])
    def read_mem(self, addr, size):
        return bytes(self.uc.mem_read(addr, size))
    def read_u32(self, addr):
        return struct.unpack("<I", self.uc.mem_read(addr, 4))[0]
    def read_var(self, name, fmt="<I"):
        return struct.unpack(fmt, self.uc.mem_read(
            self.sym(name), struct.calcsize(fmt)))[0]
    def stack_use(self, start="_stack_start", end="_stack_end"
                  , paint=0xC0FFEE00):
        # The untouched part of the stack still holds zeros, or the
        # pattern that the firmware painted it with at startup
        start, end = self.sym(start), self.sym(end)
        words = struct.unpack("<%dI" % ((end - start) // 4,)
                              , self.read_mem(start, end - start))
        unused = 0
        while unused < len(words) and words[unused] in (0, paint):
            unused += 1
        return end - start - unused * 4, end - start

    # Problems that a model found in what the firmware does
    def problem(self, msg):
        if msg in self.problem_set:
            return
        self.problem_set.add(msg)
        self.problems.append("%.6f: %s (at %s)" % (
            self.time(), msg, self.where(self.uc.reg_read(A.UC_ARM_REG_PC))))
        if self.verbose:
            print("PROBLEM", self.problems[-1])
    def log(self, msg):
        if self.verbose:
            print("%.6f: %s" % (self.time(), msg))

    # Time and events
    def set_hclk(self, hclk):
        if hclk == self.hclk:
            return
        self.time_base = (self.cycles, self.time())
        self.hclk = float(hclk)
    def time(self, cycles=None):
        if cycles is None:
            cycles = self.cycles
        base_cycles, base_time = self.time_base
        return base_time + (cycles - base_cycles) / self.hclk
    def at(self, cycles, func):
        cycles = int(cycles)
        self.event_seq += 1
        heapq.heappush(self.events, (cycles, self.event_seq, func))
        if cycles < self.next_stop:
            self.next_stop = cycles
    def after(self, delay_cycles, func):
        self.at(self.cycles + max(0, int(round(delay_cycles))), func)
    def after_s(self, delay, func):
        self.after(delay * self.hclk, func)

    # Peripheral bus
    def add_peripheral(self, per):
        self.peripherals.append(per)
        for block in range(per.base >> 10, (per.base + per.span + 0x3ff) >> 10):
            if block in self.pmap:
                raise ValueError("Peripherals overlap at 0x%x" % (per.base,))
            self.pmap[block] = per
    def _lookup(self, addr):
        per = self.pmap.get(addr >> 10)
        if per is not None and per.clock is not None and not per.clock():
            self.problem("%s is used while its clock is off" % (per.name,))
        return per
    def _bitband(self, addr):
        index = (addr - BITBAND_ALIAS) >> 2
        target = BITBAND_REGION + (index >> 3)
        return target & ~3, (index & 7) + (target & 3) * 8
    def bus_read(self, addr, size):
        if addr >= 0xE0000000:
            return self._scs_read(addr, size)
        if self.bitband and BITBAND_ALIAS <= addr < BITBAND_ALIAS_END:
            target, bit = self._bitband(addr)
            return (self.bus_read(target, 4) >> bit) & 1
        per = self._lookup(addr)
        if per is None:
            value = self.unmodeled.setdefault(addr & ~3, 0)
            return (value >> ((addr & 3) * 8)) & ((1 << (size * 8)) - 1)
        return per.read(addr - per.base, size)
    def bus_write(self, addr, size, value):
        if addr >= 0xE0000000:
            self._scs_write(addr, size, value)
            return
        if self.bitband and BITBAND_ALIAS <= addr < BITBAND_ALIAS_END:
            # The processor reads the word, changes the bit and writes
            target, bit = self._bitband(addr)
            word = self.bus_read(target, 4) & ~(1 << bit)
            self.bus_write(target, 4, word | ((value & 1) << bit))
            return
        per = self._lookup(addr)
        if per is None:
            shift = (addr & 3) * 8
            mask = ((1 << (size * 8)) - 1) << shift
            old = self.unmodeled.get(addr & ~3, 0)
            self.unmodeled[addr & ~3] = (old & ~mask) | ((value << shift)
                                                         & mask)
            return
        per.write(addr - per.base, size, value)
    def _mmio_read(self, uc, offset, size, base):
        return self.bus_read(base + offset, size)
    def _mmio_write(self, uc, offset, size, value, base):
        self.bus_write(base + offset, size, value)

    # System control space (interrupt controller, SysTick, cycle counter)
    def _systick_value(self):
        if not self.st_ctrl & 1:
            return self.st_cur
        return max(0, self.st_cur - (self.cycles - self.st_cycle))
    def _systick_start(self, value):
        self.st_cur, self.st_cycle = value, self.cycles
        self.st_gen += 1
        if value and self.st_ctrl & 1:
            gen = self.st_gen
            self.after(value, lambda: self._systick_zero(gen))
    def _systick_zero(self, gen):
        if gen != self.st_gen:
            return
        self.st_flag = True
        if self.st_ctrl & 2:
            self.set_pending(EXC_SYSTICK)
        # The counter loads the reload value on the next clock
        self._systick_start(self.st_load + 1 if self.st_load else 0)
    def _scs_read32(self, addr):
        if addr == SCS_BASE + 0x10:
            value = self.st_ctrl | (self.st_flag << 16)
            self.st_flag = False
            return value
        if addr == SCS_BASE + 0x14:
            return self.st_load
        if addr == SCS_BASE + 0x18:
            return self._systick_value()
        if addr == DWT_BASE + 0x04:
            if not self.dwt_ctrl & 1:
                return self.cyccnt_held
            return (self.cycles - self.cyccnt_base) & 0xffffffff
        if addr == DWT_BASE:
            return self.dwt_ctrl | 0x40000000
        if addr == SCS_BASE + 0xDFC:
            return self.demcr
        if addr == SCS_BASE + 0xD04:
            # ICSR
            value = self.active[-1] if self.active else 0
            if len(self.active) <= 1:
                value |= 1 << 11
            best = self._best_pending()
            if best is not None:
                value |= best << 12
            if any(e >= EXC_IRQ0 for e in self.pending):
                value |= 1 << 22
            if EXC_SYSTICK in self.pending:
                value |= 1 << 26
            return value
        if addr == SCS_BASE + 0xD08:
            return self.vtor
        if SCS_BASE + 0x100 <= addr < SCS_BASE + 0x400:
            # Interrupt enable, pending and active bits
            group, first = (addr - SCS_BASE) >> 7, (addr & 0x7f) * 8 + EXC_IRQ0
            which = {2: self.enabled, 3: self.enabled, 4: self.pending
                     , 5: self.pending, 6: set(self.active)}.get(group, ())
            return sum(1 << i for i in range(32) if first + i in which)
        if SCS_BASE + 0x400 <= addr < SCS_BASE + 0x5F0:
            first = addr - (SCS_BASE + 0x400) + EXC_IRQ0
            return sum(self.prio[first + i] << (i * 8) for i in range(4))
        if SCS_BASE + 0xD18 <= addr < SCS_BASE + 0xD24:
            first = addr - (SCS_BASE + 0xD18) + 4
            return sum(self.prio[first + i] << (i * 8) for i in range(4))
        return self.scs.get(addr, 0)
    def _scs_read(self, addr, size):
        value = self._scs_read32(addr & ~3)
        return (value >> ((addr & 3) * 8)) & ((1 << (size * 8)) - 1)
    def _scs_write(self, addr, size, value):
        if SCS_BASE + 0x400 <= addr < SCS_BASE + 0x5F0:
            first = addr - (SCS_BASE + 0x400) + EXC_IRQ0
        elif SCS_BASE + 0xD18 <= addr < SCS_BASE + 0xD24:
            first = addr - (SCS_BASE + 0xD18) + 4
        else:
            first = None
        if first is not None:
            # Priorities (these are written as bytes)
            for i in range(size):
                self.prio[first + i] = (value >> (i * 8)) & self.prio_mask
            self.irq_dirty = True
            return
        if size != 4 or addr & 3:
            self.problem("%d byte write to system register 0x%x"
                         % (size, addr))
            return
        if addr == SCS_BASE + 0x10:
            was = self.st_ctrl
            self.st_ctrl = value & 7
            if not value & 4:
                self.problem("SysTick on the external clock is not modeled")
            if (was ^ value) & 1:
                if value & 1:
                    self._systick_start(self.st_cur or self.st_load)
                else:
                    self.st_cur = max(0, self.st_cur
                                      - (self.cycles - self.st_cycle))
                    self.st_gen += 1
        elif addr == SCS_BASE + 0x14:
            self.st_load = value & 0xffffff
        elif addr == SCS_BASE + 0x18:
            # Any write clears the counter, which then loads the
            # reload value on the next clock
            self.st_flag = False
            self._systick_start(self.st_load)
        elif addr == DWT_BASE + 0x04:
            self.cyccnt_held = value
            self.cyccnt_base = self.cycles - value
        elif addr == DWT_BASE:
            if value & 1 and not self.demcr & (1 << 24):
                self.problem("Cycle counter enabled without TRCENA")
            if (value ^ self.dwt_ctrl) & 1:
                if value & 1:
                    self.cyccnt_base = self.cycles - self.cyccnt_held
                else:
                    self.cyccnt_held = ((self.cycles - self.cyccnt_base)
                                        & 0xffffffff)
            self.dwt_ctrl = value
        elif addr == SCS_BASE + 0xDFC:
            self.demcr = value
        elif addr == SCS_BASE + 0xD04:
            if value & (1 << 26):
                self.set_pending(EXC_SYSTICK)
            if value & (1 << 25):
                self.pending.discard(EXC_SYSTICK)
        elif addr == SCS_BASE + 0xD08:
            self.vtor = value
        elif addr == SCS_BASE + 0xD0C:
            if value >> 16 == 0x05FA and value & 4:
                self.reset_requested = True
                self.irq_dirty = True
            self.scs[addr] = value & 0xffff
        elif SCS_BASE + 0x100 <= addr < SCS_BASE + 0x300:
            group, first = (addr - SCS_BASE) >> 7, (addr & 0x7f) * 8 + EXC_IRQ0
            nums = [first + i for i in range(32) if value & (1 << i)]
            if group == 2:
                self.enabled.update(nums)
            elif group == 3:
                self.enabled.difference_update(nums)
            elif group == 4:
                self.pending.update(nums)
            else:
                # A level that is still asserted is latched again
                self.pending.difference_update(
                    n for n in nums if n not in self.level)
            self.irq_dirty = True
        else:
            self.scs[addr] = value

    # Interrupts
    def name_irq(self, irqn, name):
        self.irq_names[irqn + EXC_IRQ0] = name
    def set_irq(self, irqn, level):
        # The interrupt line of a peripheral: a rising level is latched
        exc = irqn + EXC_IRQ0
        if level:
            if exc not in self.level:
                self.level.add(exc)
                self.set_pending(exc)
        else:
            self.level.discard(exc)
    def set_pending(self, exc):
        if exc not in self.pending:
            self.pending.add(exc)
            self.irq_dirty = True
    def _best_pending(self):
        best = None
        for exc in self.pending:
            if exc in self.enabled and (
                    best is None
                    or (self.prio[exc], exc) < (self.prio[best], best)):
                best = exc
        return best
    def _masks(self):
        return (self.uc.reg_read(A.UC_ARM_REG_BASEPRI) & 0xff
                , self.uc.reg_read(A.UC_ARM_REG_PRIMASK) & 1)
    def _check_irqs(self):
        # Take the best pending exception if nothing holds it off
        self.irq_dirty = False
        self.poll_mask = None
        best = self._best_pending()
        if best is None:
            return
        prio = self.prio[best]
        active_prio = min([self.prio[e] for e in self.active] + [256])
        if prio >= active_prio:
            return
        basepri, primask = masks = self._masks()
        if self.sleeping:
            # An interrupt wakes the processor even if PRIMASK holds it
            # off; it is then taken once PRIMASK is cleared.
            if basepri and prio >= basepri:
                return
            self.sleeping = False
        if primask or (basepri and prio >= basepri):
            # Watch for the firmware to drop the mask
            self.poll_mask = masks
            return
        self._enter(best)
    def _enter(self, exc):
        uc = self.uc
        sp = uc.reg_read(A.UC_ARM_REG_SP)
        xpsr = uc.reg_read(A.UC_ARM_REG_XPSR)
        control = uc.reg_read(A.UC_ARM_REG_CONTROL)
        has_fp = self.has_fpu and bool(control & 4)
        align = bool(sp & 4)
        sp = (sp - (0x68 if has_fp else 0x20)) & ~4
        regs = [uc.reg_read(r) for r in (
            A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2
            , A.UC_ARM_REG_R3, A.UC_ARM_REG_R12, A.UC_ARM_REG_LR)]
        regs += [self.pc | 1, (xpsr | 0x01000000) | (align << 9)]
        frame = struct.pack("<8I", *regs)
        if has_fp:
            for i in range(8):
                frame += struct.pack("<Q", uc.reg_read(A.UC_ARM_REG_D0 + i))
            frame += struct.pack("<II", uc.reg_read(A.UC_ARM_REG_FPSCR), 0)
            uc.reg_write(A.UC_ARM_REG_CONTROL, control & ~4)
        try:
            uc.mem_write(sp, frame)
        except UcError:
            raise EmuFault("Stack overflow on entry to %s (sp=0x%08x)"
                           % (self.irq_names.get(exc, exc), sp))
        uc.reg_write(A.UC_ARM_REG_SP, sp)
        lr = 0xfffffff1 if self.active else 0xfffffff9
        if has_fp:
            lr &= ~0x10
        uc.reg_write(A.UC_ARM_REG_LR, lr)
        # The flags stay; the IT state is cleared
        uc.reg_write(A.UC_ARM_REG_XPSR
                     , (xpsr & 0xf80f0000) | 0x01000000 | exc)
        self.pc = self.read_u32(self.vtor + 4 * exc) & ~1
        self.pending.discard(exc)
        self.active.append(exc)
        self.irq_counts[exc] = self.irq_counts.get(exc, 0) + 1
        self.cycles += EXC_ENTRY_CYCLES
        self.irq_dirty = True
    def _exc_return(self, magic):
        uc = self.uc
        if not self.active:
            raise EmuFault("Exception return in thread mode")
        exc = self.active.pop()
        sp = uc.reg_read(A.UC_ARM_REG_SP)
        regs = struct.unpack("<8I", uc.mem_read(sp, 32))
        for reg, value in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1
                               , A.UC_ARM_REG_R2, A.UC_ARM_REG_R3
                               , A.UC_ARM_REG_R12, A.UC_ARM_REG_LR), regs):
            uc.reg_write(reg, value)
        self.pc, xpsr = regs[6] & ~1, regs[7]
        sp += 0x20
        if self.has_fpu:
            control = uc.reg_read(A.UC_ARM_REG_CONTROL) & ~4
            if not magic & 0x10:
                fp = struct.unpack("<8QII", uc.mem_read(sp, 0x48))
                for i in range(8):
                    uc.reg_write(A.UC_ARM_REG_D0 + i, fp[i])
                uc.reg_write(A.UC_ARM_REG_FPSCR, fp[8])
                control |= 4
                sp += 0x48
            uc.reg_write(A.UC_ARM_REG_CONTROL, control)
        if xpsr & (1 << 9):
            sp += 4
        uc.reg_write(A.UC_ARM_REG_SP, sp)
        uc.reg_write(A.UC_ARM_REG_XPSR, xpsr & ~(1 << 9))
        to = xpsr & 0x1ff
        if to != (self.active[-1] if self.active else 0):
            if not to:
                self.problem("Return to thread mode with exceptions active")
                del self.active[:]
            else:
                raise EmuFault("Exception return to exception %d" % (to,))
        if exc in self.level:
            # The line of the peripheral is still asserted
            self.pending.add(exc)
        self.cycles += EXC_EXIT_CYCLES
        self.irq_dirty = True

    # Execution
    def _block_hook(self, uc, addr, size, user_data):
        if self.irq_dirty:
            self.stopped_for = "irq"
            uc.emu_stop()
            return
        if self.poll_mask is not None and self._masks() != self.poll_mask:
            self.irq_dirty = True
            self.stopped_for = "irq"
            uc.emu_stop()
            return
        cycles = self.cycles + (size >> 1)
        if cycles >= self.next_stop:
            # This block runs after the event that is due
            self.cycles = max(self.cycles, self.next_stop)
            self.stopped_for = "event"
            uc.emu_stop()
            return
        self.cycles = cycles
    def _intr_hook(self, uc, intno, user_data):
        self.intr = intno
        uc.emu_stop()
    def _fault(self, msg):
        uc = self.uc
        raise EmuFault(
            "%s at %s (pc=0x%08x lr=%s sp=0x%08x, exceptions %s, time %.6f)"
            % (msg, self.where(uc.reg_read(A.UC_ARM_REG_PC))
               , uc.reg_read(A.UC_ARM_REG_PC)
               , self.where(uc.reg_read(A.UC_ARM_REG_LR))
               , uc.reg_read(A.UC_ARM_REG_SP)
               , [self.irq_names.get(e, e) for e in self.active]
               , self.time()))
    def run(self, duration=None, until=None, max_duration=None):
        # Run the firmware for a time (in seconds) or until a condition
        # holds.  Returns False if "until" did not come to hold in time.
        if duration is None:
            duration = max_duration if max_duration is not None else 10.
        end_time = self.time() + duration
        uc = self.uc
        while 1:
            while self.events and self.events[0][0] <= self.cycles:
                heapq.heappop(self.events)[2]()
            if until is not None and until():
                return True
            if self.reset_requested:
                return False
            end = self.cycles + int(round((end_time - self.time())
                                          * self.hclk))
            if self.cycles >= end:
                return until is None
            if self.irq_dirty or self.sleeping:
                self._check_irqs()
            self.next_stop = min(end, self.events[0][0]
                                 if self.events else end)
            if self.sleeping:
                self.cycles = max(self.cycles, self.next_stop)
                continue
            self.intr = self.stopped_for = None
            try:
                uc.emu_start(self.pc | 1, 0)
            except UcError as e:
                self._fault(str(e))
            self.pc = uc.reg_read(A.UC_ARM_REG_PC) & ~1
            if self.intr is not None:
                if self.intr != QEMU_EXCP_EXIT:
                    self._fault(QEMU_EXCP.get(self.intr, "exception %d"
                                              % (self.intr,)))
                self._exc_return(self.pc)
            elif self.stopped_for is None:
                # Only a "wait for interrupt" makes the emulator return
                insn = struct.unpack("<H", uc.mem_read(self.pc - 2, 2))[0]
                if insn != 0xbf30:
                    self._fault("Emulation stopped")
                self.sleeping = True
