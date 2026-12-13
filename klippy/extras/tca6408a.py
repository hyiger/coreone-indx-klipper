# TCA6408A I2C GPIO expander
#
# Two boards of a Prusa printer carry one:
#
# - The xBuddy extension, where it gates the power of the three fans and
#   of the MMU port.  Klipper's [fan] can't reach an I2C expander, so the
#   enable bits are driven at connect (mirroring Prusa's enable_fans():
#   write Output reg then set all pins as outputs).  With the fans
#   enabled here, the actual speed is just the hardware PWM on the TIM3
#   pins.  Bit map (from src/puppy/xbuddy_extension/hal.cpp): b5=fan1_en,
#   b4=fan2_en, b3=fan3_en, b2=mmu_power.
#
#     [tca6408a extension_fans]
#     i2c_mcu: extension
#     i2c_bus: i2c2_PB10_PB13   # hardware I2C2 (SDA on PB13, AF4)
#     enable_bits: 0x38         # b5|b4|b3 = all three fans on
#
#   Validated on hardware 2026-06-07 (hardware I2C2 PB10/PB13 on the H503).
#
# - Prusa's GPIO "hackerboard" on the xBuddy (I2C2 on PF1/PF0, address
#   0x20 - io_expander2 of Prusa's firmware, M262 to M268 there).  Its
#   pins are digital outputs for other config sections:
#
#     [tca6408a hackerboard]
#     i2c_bus: i2c2_PF1_PF0
#
#     [output_pin aux_light]
#     pin: hackerboard:P0
#
# A pin that a section uses is an output.  The other pins are left as
# inputs (which is how the chip powers up), unless enable_bits names
# them.  With no pin in use, enable_bits is as it always was: the levels
# of all eight pins, which are all outputs then (default 0x38).
#
# Registers: 0=Input, 1=Output, 2=Polarity, 3=Config (1 = input).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import bus

TCA6408A_REG_INPUT = 0
TCA6408A_REG_OUTPUT = 1
TCA6408A_REG_CONFIG = 3
PIN_COUNT = 8
LEGACY_ENABLE_BITS = 0x38
I2C_RESPONSE = "i2c_response oid=%c i2c_bus_status=%c response=%*s"

# A pin of the chip as a digital output of another config section
class TCA6408APin:
    def __init__(self, chip, index, invert):
        self.chip = chip
        self.mask = 1 << index
        self.invert = invert
        # (as for a pin of a micro-controller: a section that does not
        # say otherwise wants the pin watched)
        self.max_duration = 2.
    def get_mcu(self):
        return self.chip.mcu
    def setup_max_duration(self, max_duration):
        self.max_duration = max_duration
    def setup_start_value(self, start_value, shutdown_value):
        # (there is no shutdown value: see TCA6408A._handle_shutdown)
        self.chip.set_start_value(self.mask, bool(start_value) ^ self.invert)
    def set_digital(self, print_time, value):
        self.chip.set_pin(self.mask, bool(value) ^ self.invert, print_time)

class TCA6408A:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name()
        self.i2c = bus.MCU_I2C_from_config(config, default_addr=0x20,
                                           default_speed=100000)
        self.mcu = self.i2c.get_mcu()
        # enable_bits accepts hex (e.g. 0x38) or decimal
        self.enable_bits = config.get('enable_bits', None)
        if self.enable_bits is not None:
            try:
                self.enable_bits = int(self.enable_bits, 0)
            except ValueError:
                raise config.error("enable_bits of section '%s' is not a"
                                   " number" % (self.name,))
            if not 0 <= self.enable_bits <= 255:
                raise config.error("enable_bits must be 0-255 in section '%s'"
                                   % (self.name,))
        # The pins that other sections use, their levels, and what the
        # two registers of the chip were written with
        self.pins = []
        self.claimed = 0
        self.output = 0
        self.config_reg = 0xff
        self.error = None
        self.is_shutdown = False
        name_parts = self.name.split()
        if len(name_parts) > 1:
            ppins = self.printer.lookup_object('pins')
            ppins.register_chip(name_parts[1], self)
        self.printer.register_event_handler("klippy:connect",
                                            self.handle_connect)
        self.printer.register_event_handler("klippy:shutdown",
                                            self._handle_shutdown)
    # Pins for other config sections: P0 to P7, digital outputs
    def setup_pin(self, pin_type, pin_params):
        pin = pin_params['pin']
        ppins = self.printer.lookup_object('pins')
        index = None
        if len(pin) == 2 and pin[0] in "Pp" and pin[1].isdigit():
            index = int(pin[1])
        if index is None or index >= PIN_COUNT:
            raise ppins.error("%s: no pin '%s' (it has P0 to P%d)"
                              % (self.name, pin, PIN_COUNT - 1))
        if pin_type != 'digital_out':
            raise ppins.error(
                "%s: the pin '%s' can only be a digital output (it is on or"
                " off: there is no pwm, and inputs are not read)"
                % (self.name, pin))
        if pin_params['pullup']:
            raise ppins.error("%s: the pin '%s' has no pull-up to turn on"
                              % (self.name, pin))
        self.claimed |= 1 << index
        mcu_pin = TCA6408APin(self, index, pin_params['invert'])
        self.pins.append((pin, mcu_pin))
        # (the level of a pin that nobody has set yet)
        self.set_start_value(1 << index, bool(pin_params['invert']))
        return mcu_pin
    def set_start_value(self, mask, level):
        self.output = (self.output | mask) if level else (self.output & ~mask)
    # One exchange with the chip: (answer, None), or (None, why not).
    # A chip that does not answer is an error to tell, where the
    # micro-controller says so, and not a reason to stop the printer.
    def _transfer(self, write, read_len=0):
        i2c = self.i2c
        cmd = getattr(i2c, 'i2c_transfer_cmd', None)
        if cmd is None or self.mcu.is_fileoutput():
            # (a micro-controller of before the i2c_transfer command
            # stops by itself when the chip does not answer)
            if read_len:
                params = i2c.i2c_read(write, read_len)
                if self.mcu.is_fileoutput():
                    return b'\0' * read_len, None
                return bytes(bytearray(params['response'])), None
            i2c.i2c_write(write)
            return b'', None
        try:
            params = cmd.send([i2c.get_oid(), write, read_len])
        except Exception as e:
            # (no answer of the micro-controller in time)
            return None, str(e)
        finally:
            self._watch_writes()
        if params["i2c_bus_status"] != "SUCCESS":
            return None, "I2C error %s" % (params["i2c_bus_status"],)
        return bytes(bytearray(params['response'])), None
    # The writes that follow a print time get no answer that somebody
    # waits for: note one that failed.  (An exchange with an answer puts
    # its own handler in the place of this one, and takes it away.)
    def _watch_writes(self):
        if getattr(self.i2c, 'i2c_transfer_cmd', None) is None:
            return
        self.mcu.register_serial_response(self._handle_write_status,
                                          I2C_RESPONSE, self.i2c.get_oid())
    def _handle_write_status(self, params):
        # This is called from a background thread
        status = params["i2c_bus_status"]
        if status == "SUCCESS":
            self.error = None
            return
        if self.error is None:
            logging.error("%s: a pin could not be set: I2C error %s",
                          self.name, status)
        self.error = "I2C error %s" % (status,)
    def handle_connect(self):
        for pin, mcu_pin in self.pins:
            if mcu_pin.max_duration:
                raise self.printer.config_error(
                    "%s: the pin '%s' is not suitable for a heater (nothing"
                    " turns it off when the host goes away)"
                    % (self.name, pin))
        if self.claimed:
            # The pins in use, and those that enable_bits names
            outputs = self.claimed | (self.enable_bits or 0)
            self.output |= (self.enable_bits or 0) & ~self.claimed
        else:
            # As it always was: all eight are outputs
            outputs = 0xff
            self.output = self.enable_bits
            if self.output is None:
                self.output = LEGACY_ENABLE_BITS
        self.config_reg = ~outputs & 0xff
        # Is the chip there?
        resp, error = self._transfer([TCA6408A_REG_CONFIG], 1)
        # The levels first, then the directions: a pin becomes an
        # output with its level already set
        if error is None:
            resp, error = self._transfer([TCA6408A_REG_OUTPUT, self.output])
        if error is None:
            resp, error = self._transfer([TCA6408A_REG_CONFIG,
                                          self.config_reg])
        if error is None:
            resp, error = self._transfer([TCA6408A_REG_OUTPUT], 1)
        if error is not None:
            raise self.printer.config_error(
                "%s: the I/O expander does not answer (%s). Check that the"
                " board is plugged in, and i2c_bus and i2c_address of the"
                " section." % (self.name, error))
        if not self.mcu.is_fileoutput() and resp[0] != self.output:
            logging.warning("%s: read-back 0x%02x != written 0x%02x",
                            self.name, resp[0], self.output)
        logging.info("%s: outputs 0x%02x, levels 0x%02x", self.name,
                     outputs, self.output)
    # A pin changes at a print time.  All pins are in one register, and
    # the sections that use them are not asked in the order of their
    # print times: so a change is held back here until its time has
    # come, and the register is written then with the levels of that
    # moment.  (That is also what makes this safe to call from another
    # thread than the reactor's.)
    def set_pin(self, mask, level, print_time):
        if self.mcu.is_fileoutput():
            # (no clock to wait by: klippy writes a file of commands)
            self.set_start_value(mask, level)
            self._write_output()
            return
        curtime = self.reactor.monotonic()
        delay = print_time - self.mcu.estimated_print_time(curtime)
        def apply(eventtime):
            self.set_start_value(mask, level)
            self._write_output()
        self.reactor.register_async_callback(apply, curtime + max(0., delay))
    def _write_output(self):
        if self.is_shutdown:
            return
        i2c = self.i2c
        data = [TCA6408A_REG_OUTPUT, self.output]
        if getattr(i2c, 'i2c_transfer_cmd', None) is None:
            i2c.i2c_write_noack(data)
        else:
            i2c.i2c_write_only_cmd.send([i2c.get_oid(), data, 0])
    def _handle_shutdown(self):
        # The chip keeps its levels: the micro-controller has no rule
        # for it, and takes no command for it any more.  A reset of the
        # chip's power turns all pins into inputs.
        self.is_shutdown = True
    def get_status(self, eventtime):
        return {'output': self.output, 'outputs': ~self.config_reg & 0xff,
                'error': self.error}

def load_config_prefix(config):
    return TCA6408A(config)
