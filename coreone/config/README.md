# The configuration of a Core One with INDX

| File | What |
|---|---|
| `printer.cfg` | The owner's file: copied once, then changed on the printer. `SAVE_CONFIG` writes the calibrations into it |
| `machine.cfg` | The machine, the same for every Core One with INDX: motors, homing, bed, head, tools, chamber. Included, not copied: it is updated with the code |
| `tool_offset_sensor.cfg` | Optional: the tool offset sensor (needs a firmware file, see in it) |
| `filtration.cfg` | Optional: Prusa's advanced filtration |
| `gpio_board.cfg` | Optional: Prusa's GPIO board with an LED strip |

## Setting it up

On a MainsailOS installation whose `~/klipper` is this repository:

```
cp ~/klipper/coreone/config/printer.cfg ~/printer_data/config/printer.cfg
```

(This replaces the `printer.cfg` that is there.) Then, in the copy:

1. the `serial` of `[mcu]`, with the name that `ls /dev/serial/by-id` shows,
2. the `#` away in front of the parts that the printer has.

The xBuddy needs the firmware for INDX (see [INDX.md](../docs/INDX.md)). With the pins as they are
here it has to be an xBuddy with a BOM id of 37 or above.

**What is in `machine.cfg` is what the first printer runs, and it has run on that one only.** Keep a
hand at the power switch for the first home and for the calibrations.

## Calibrating

In this order, each described in [INDX.md](../docs/INDX.md), with `SAVE_CONFIG` after each:

1. `COREXY_HOME_MEASURE`, then `COREXY_HOME_CALIBRATE`: precise homing
2. `INDX_DOCK_CALIBRATE DOCK=<n>` for each dock
3. `INDX_CLEANER_CALIBRATE`: the waste bin, with a cold tool in the head
4. `INDX_FILAMENT_SENSOR_CALIBRATE FILAMENT=0` with no filament in any tool (or `FILAMENT=1`
   with filament in all of them)
5. `PID_CALIBRATE HEATER=heater_bed TARGET=60`
6. `INDX_TOOL_OFFSET_CALIBRATE`
7. `SHAPER_CALIBRATE`, with a tool in the head

Until a dock is calibrated no tool is taken from it or put into it: `G28 X Y` works before that,
while a `G28` with an empty head homes X and Y and then says that dock 0 is not calibrated.

## Changing something

A section of the same name in `printer.cfg`, after the includes, changes the options that it has
and leaves the rest:

```ini
[printer]
max_accel: 4000
```

An option that a calibration saves does not belong into an included file: `SAVE_CONFIG` refuses to
save then. `coreone/test/indx/printer_config_test.py` checks that, and that klippy takes all of it
with the pins of the xBuddy's firmware.
