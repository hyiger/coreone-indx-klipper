#!/usr/bin/env python3
# The pins of a TCA6408A I/O expander (Prusa's GPIO "hackerboard", the
# fan switches of the xBuddy extension) as digital outputs of other
# config sections: klippy/extras/tca6408a.py with an I2C bus that only
# notes what it is asked
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
# (bus.py imports the code that talks to a micro-controller and, with
# it, python modules that klippy needs and this test does not)
for name in ("serial", "cffi", "greenlet"):
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = type(sys)(name)
from extras import tca6408a

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeError(Exception):
    pass

# A reactor that runs what it is handed when the test says so, in the
# order of the times
class FakeReactor:
    def __init__(self):
        self.now = 100.
        self.callbacks = []
    def monotonic(self):
        return self.now
    def register_async_callback(self, callback, waketime=0.):
        self.callbacks.append((waketime, len(self.callbacks), callback))
    def run(self, until=None):
        self.callbacks.sort()
        while self.callbacks and (until is None
                                  or self.callbacks[0][0] <= until):
            waketime, seq, callback = self.callbacks.pop(0)
            self.now = max(self.now, waketime)
            callback(self.now)
        if until is not None:
            self.now = max(self.now, until)

class FakeMcu:
    def __init__(self, reactor):
        self.handlers = {}
        self.reactor = reactor
        self.fileoutput = False
    def is_fileoutput(self):
        return self.fileoutput
    # (the print time is the time of the reactor less 100 seconds)
    def estimated_print_time(self, eventtime):
        return eventtime - 100.
    def register_serial_response(self, callback, msg, oid=None):
        self.handlers[(msg, oid)] = callback

# The chip: two registers that can be written and read back
class FakeChip:
    def __init__(self):
        self.regs = {0: 0, 1: 0xff, 2: 0, 3: 0xff}
        self.present = True
        self.log = []
    def transfer(self, write, read_len):
        self.log.append((list(write), read_len))
        if not self.present:
            return "NACK", b''
        if read_len:
            return "SUCCESS", bytes([self.regs[write[0]]])
        self.regs[write[0]] = write[1]
        return "SUCCESS", b''

class FakeCommand:
    def __init__(self, i2c, wait):
        self.i2c, self.wait = i2c, wait
        self.sent = []
    def send(self, data=(), minclock=0, reqclock=0, retry=True):
        oid, write, read_len = data
        status, resp = self.i2c.chip.transfer(write, read_len)
        self.sent.append((list(write), minclock, reqclock))
        params = {'i2c_bus_status': status, 'response': resp}
        if self.wait:
            return params
        # (the answer to a command that nobody waits for goes to
        # whoever registered for it)
        handler = self.i2c.mcu.handlers.get((tca6408a.I2C_RESPONSE, oid))
        if handler is not None:
            handler(params)

class FakeI2C:
    def __init__(self, mcu, chip, transfer_api=True):
        self.mcu, self.chip = mcu, chip
        self.noack = []
        if transfer_api:
            self.i2c_transfer_cmd = FakeCommand(self, True)
            self.i2c_write_only_cmd = FakeCommand(self, False)
        else:
            self.i2c_transfer_cmd = None
    def get_mcu(self):
        return self.mcu
    def get_oid(self):
        return 3
    # The commands of a micro-controller of before i2c_transfer (and
    # what klippy uses when it writes a file of commands)
    def i2c_write(self, data, minclock=0, reqclock=0, retry=True):
        self.chip.transfer(data, 0)
    def i2c_read(self, write, read_len, retry=True):
        status, resp = self.chip.transfer(write, read_len)
        if self.mcu.fileoutput:
            return None
        return {'response': resp}
    def i2c_write_noack(self, data, minclock=0, reqclock=0):
        self.chip.transfer(data, 0)
        self.noack.append((list(data), minclock, reqclock))

class FakePins:
    error = FakeError
    def __init__(self):
        self.chips = {}
    def register_chip(self, name, chip):
        self.chips[name] = chip

class FakePrinter:
    config_error = command_error = FakeError
    def __init__(self):
        self.pins = FakePins()
        self.reactor = FakeReactor()
        self.handlers = {}
    def get_reactor(self):
        return self.reactor
    def lookup_object(self, name, default=None):
        return {'pins': self.pins}.get(name, default)
    def register_event_handler(self, event, callback):
        self.handlers[event] = callback

class FakeConfig:
    error = FakeError
    def __init__(self, printer, name, **options):
        self.printer, self.name, self.options = printer, name, options
    def get_printer(self):
        return self.printer
    def get_name(self):
        return self.name
    def get(self, name, default=None):
        return self.options.get(name, default)

def make(name="tca6408a hackerboard", transfer_api=True, **options):
    printer = FakePrinter()
    chip = FakeChip()
    i2c = FakeI2C(FakeMcu(printer.reactor), chip, transfer_api)
    tca6408a.bus.MCU_I2C_from_config = (
        lambda config, default_addr=None, default_speed=100000: i2c)
    expander = tca6408a.TCA6408A(FakeConfig(printer, name, **options))
    return printer, chip, i2c, expander

def pin(expander, name, pin_type='digital_out', invert=0, pullup=0):
    return expander.setup_pin(pin_type, {'pin': name, 'invert': invert,
                                         'pullup': pullup})

def output_pin(expander, name, start=0, invert=0):
    mcu_pin = pin(expander, name, invert=invert)
    mcu_pin.setup_max_duration(0.)
    mcu_pin.setup_start_value(start, 0)
    return mcu_pin

def raises(func, text, what):
    try:
        func()
    except FakeError as e:
        check(text in str(e), "%s: the error names '%s': %s"
              % (what, text, e))
        return
    raise SystemExit("FAIL %s: no error" % (what,))

def test_hackerboard():
    printer, chip, i2c, expander = make()
    check(printer.pins.chips == {'hackerboard': expander},
          "the chip has the name of its section")
    light = output_pin(expander, "P0")
    printer.handlers["klippy:connect"]()
    # The chip is asked whether it is there; then the levels, then the
    # directions (only the pin in use is an output); then a look
    check(chip.log == [([3], 1), ([1, 0x00], 0), ([3, 0xfe], 0), ([1], 1)],
          "start of the chip: %s" % (chip.log,))
    check(chip.regs[1] == 0x00 and chip.regs[3] == 0xfe,
          "registers after the start: %s" % (chip.regs,))
    # A change waits for its print time
    reactor = printer.reactor
    light.set_digital(10., 1)
    reactor.run(until=109.9)
    check(chip.regs[1] == 0x00, "the pin is not on before its time")
    reactor.run(until=110.)
    check(chip.regs[1] == 0x01 and chip.regs[3] == 0xfe,
          "the pin is on: %s" % (chip.regs,))
    check(i2c.i2c_write_only_cmd.sent == [([1, 0x01], 0, 0)],
          "one write for it: %s" % (i2c.i2c_write_only_cmd.sent,))
    light.set_digital(12.5, 0)
    reactor.run()
    check(chip.regs[1] == 0x00 and reactor.now == 112.5,
          "the pin is off at its time: %s at %.1f"
          % (chip.regs, reactor.now))
    status = expander.get_status(0.)
    check(status == {'output': 0, 'outputs': 0x01, 'error': None},
          "status: %s" % (status,))

def test_several_pins():
    printer, chip, i2c, expander = make(enable_bits="0x84")
    a = output_pin(expander, "P1", start=1)
    b = output_pin(expander, "p3", invert=1)
    printer.handlers["klippy:connect"]()
    # P1 starts on, P3 is inverted (off is a high level), and
    # enable_bits makes P2 and P7 outputs that are on
    check(chip.regs[1] == 0x8e and chip.regs[3] == 0x71,
          "levels 0x%02x, directions 0x%02x" % (chip.regs[1], chip.regs[3]))
    b.set_digital(1., 1)
    printer.reactor.run()
    check(chip.regs[1] == 0x86, "an inverted pin that is on: 0x%02x"
          % (chip.regs[1],))
    a.set_digital(2., 0)
    printer.reactor.run()
    check(chip.regs[1] == 0x84, "the other pins keep their levels: 0x%02x"
          % (chip.regs[1],))
    # The sections are not asked in the order of their print times: a
    # later change of one pin that is handed over first must not come
    # with an earlier change of another one
    writes = len(i2c.i2c_write_only_cmd.sent)
    a.set_digital(20., 1)
    b.set_digital(15., 0)
    printer.reactor.run(until=115.)
    check(chip.regs[1] == 0x8c, "the earlier change alone at its time:"
          " 0x%02x" % (chip.regs[1],))
    printer.reactor.run()
    check(chip.regs[1] == 0x8e
          and [w[0] for w in i2c.i2c_write_only_cmd.sent[writes:]]
              == [[1, 0x8c], [1, 0x8e]],
          "two changes in the order of their times: %s"
          % (i2c.i2c_write_only_cmd.sent[writes:],))

def test_legacy():
    # No pin in use: all eight are outputs, as before
    printer, chip, i2c, expander = make("tca6408a extension_fans")
    printer.handlers["klippy:connect"]()
    check(chip.regs[1] == 0x38 and chip.regs[3] == 0x00,
          "default of a section without pins: %s" % (chip.regs,))
    printer, chip, i2c, expander = make("tca6408a extension_fans",
                                        enable_bits="0x3c")
    printer.handlers["klippy:connect"]()
    check(chip.regs[1] == 0x3c and chip.regs[3] == 0x00,
          "enable_bits of a section without pins: %s" % (chip.regs,))
    raises(lambda: make(enable_bits="256"), "0-255", "enable_bits too large")
    raises(lambda: make(enable_bits="fans"), "not a number",
           "enable_bits that is no number")

def test_no_chip():
    printer, chip, i2c, expander = make()
    output_pin(expander, "P0")
    chip.present = False
    raises(printer.handlers["klippy:connect"], "does not answer (I2C error"
           " NACK)", "a chip that is not there")
    check(chip.log == [([3], 1)], "nothing is written to a chip that does"
          " not answer: %s" % (chip.log,))

def test_write_fails_later():
    printer, chip, i2c, expander = make()
    light = output_pin(expander, "P0")
    printer.handlers["klippy:connect"]()
    chip.present = False
    light.set_digital(5., 1)
    printer.reactor.run()
    check(expander.get_status(0.)['error'] == "I2C error NACK",
          "a write that fails is in the status: %s"
          % (expander.get_status(0.),))
    chip.present = True
    light.set_digital(6., 1)
    printer.reactor.run()
    check(expander.get_status(0.)['error'] is None and chip.regs[1] == 1,
          "and gone with the next one that works")
    printer.handlers["klippy:shutdown"]()
    writes = len(chip.log)
    light.set_digital(7., 0)
    printer.reactor.run()
    check(len(chip.log) == writes, "nothing is sent after a shutdown")

def test_refused_pins():
    printer, chip, i2c, expander = make()
    raises(lambda: pin(expander, "P8"), "no pin 'P8'", "a ninth pin")
    raises(lambda: pin(expander, "fan"), "no pin 'fan'", "a pin by a name")
    raises(lambda: pin(expander, "P0", pin_type='pwm'),
           "only be a digital output", "a pwm pin")
    raises(lambda: pin(expander, "P4", pin_type='endstop'),
           "only be a digital output", "an input")
    raises(lambda: pin(expander, "P0", pullup=1), "no pull-up", "a pull-up")
    # A section that does not say that the pin may stay on (a heater)
    printer, chip, i2c, expander = make()
    pin(expander, "P0")
    raises(printer.handlers["klippy:connect"], "not suitable for a heater",
           "a pin with a maximum duration")
    check(chip.log == [], "nothing is sent for it: %s" % (chip.log,))

def test_old_commands():
    # A micro-controller of before the i2c_transfer command
    printer, chip, i2c, expander = make(transfer_api=False)
    light = output_pin(expander, "P0", start=1)
    printer.handlers["klippy:connect"]()
    check(chip.regs[1] == 0x01 and chip.regs[3] == 0xfe,
          "registers after the start: %s" % (chip.regs,))
    light.set_digital(3., 0)
    printer.reactor.run()
    check(chip.regs[1] == 0x00 and i2c.noack == [([1, 0x00], 0, 0)],
          "a write with the old command: %s" % (i2c.noack,))

def test_file_output():
    # klippy with a file of commands for its output: there is no clock
    # to hold a change back by, and nothing answers
    printer, chip, i2c, expander = make()
    i2c.mcu.fileoutput = True
    light = output_pin(expander, "P0")
    printer.handlers["klippy:connect"]()
    check(chip.regs[3] == 0xfe, "the start is written: %s" % (chip.regs,))
    light.set_digital(50., 1)
    check(chip.regs[1] == 0x01 and not printer.reactor.callbacks,
          "a change is written at once: %s" % (chip.regs,))

def main():
    # (a write that fails is logged, and one of the tests makes one)
    logging.disable(logging.CRITICAL)
    for test in (test_hackerboard, test_several_pins, test_legacy,
                 test_no_chip, test_write_fails_later, test_refused_pins,
                 test_old_commands, test_file_output):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
