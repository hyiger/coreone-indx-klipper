# Prusa's GPIO "hackerboard" (TCA6408A)

Prusa's GPIO board for the xBuddy is an eight-pin I/O expander, a TCA6408A, on the I2C bus of
the main board: I2C2 on PF1 (SCL) and PF0 (SDA), address 0x20. Prusa's firmware calls it
`io_expander2` and drives it with `M262` to `M268`. With `[tca6408a]` its pins are digital
outputs for other config sections of Klipper:

```ini
[tca6408a hackerboard]
i2c_bus: i2c2_PF1_PF0
#i2c_address: 32        # 0x20, the address of the board
#i2c_mcu: mcu
#enable_bits:           # see below

# A light on the first pin of the board: SET_PIN PIN=aux_light VALUE=1
[output_pin aux_light]
pin: hackerboard:P0
```

The pins are `P0` to `P7` of the chip named by the section (`hackerboard` here), with `!` in
front for a pin that is on when its level is low. The section has to come before the ones
that use its pins. Which pins of the board switch a load and which are logic level is in
Prusa's documentation of the board; what the chip puts out is a level, and a pin that is on is
a high level, as it is for Prusa's firmware (`M264`).

What to keep in mind:

- **On or off.** There is no pwm: a pin can be a `digital_out` (`[output_pin]` without
  `pwm: True`), and a section that asks for anything else (`[led]`, `[fan]`, an endstop) is a
  config error. A light on such a pin is not dimmed.
- **Inputs are not read.** A pin that no section uses stays an input, which is how the chip
  powers up: it is not driven. Buttons on the board (`M265` and the "press" actions of
  Prusa's firmware) have no counterpart here.
- **Only the pins in use are outputs.** The others are not touched, unless `enable_bits` names
  them: a bit that is set there makes its pin an output that is on from the start, for
  something that is to be on always.
- **No shutdown value.** After a shutdown of Klipper the chip keeps its levels: nothing on the
  micro-controller knows the chip, and it takes no command any more. So the pins are refused
  for anything that wants watching (a heater: `maximum_mcu_duration`). A `FIRMWARE_RESTART`
  does not reset the chip either; the start of klippy that follows writes what the sections
  start with.
- **A change comes at its print time**, as a write on the I2C bus that the host sends when
  the time has come (all pins are in one register, so the changes of several sections have to
  reach the chip in the order of their times): some milliseconds of slack, nothing for step
  timing.
- **A board that does not answer is a config error** ("the I/O expander does not answer"),
  not a shutdown, with a firmware that has the `i2c_transfer` command (every firmware built
  from this fork since its base). A write that fails later is logged once and shown as
  `error` of `printer["tca6408a hackerboard"]`, next to `output` (the levels) and `outputs`
  (which pins are outputs).
- **The bus is shared** with whatever else the xBuddy has on I2C2 (Prusa's firmware has its
  EEPROM and the USB-C controller there). Nothing of this fork uses those, and the addresses
  differ.

The same section drives the expander of the xBuddy extension board where that board runs this
fork's firmware (fan power and the power of the head's port): with no pin in use,
`enable_bits` is the level of all eight pins, which are all outputs then (default `0x38`). See
`OWNERS_GUIDE.md` and "Head power" in `INDX.md`.

Tested: `coreone/test/indx/tca6408a_pins_test.py` (the logic, with a bus that notes what it is
asked) and klippy in batch mode with the dictionary of the xBuddy firmware.

On the first printer (2026-12-13, a Core One with INDX, xBuddy firmware `v0.13.0-813`, the
configuration above): the board answers at the start, `SET_PIN PIN=aux_light VALUE=1` and
`VALUE=0` switch its first pin without an I2C error, and the LED strip on that pin lights the
chamber in the picture of the camera. The head and the extension board, which are polled on
another bus all the while, were not disturbed.
