# The configuration of a Core One with INDX

| File | What |
|---|---|
| `printer.cfg` | The owner's file: copied once, then changed on the printer. `SAVE_CONFIG` writes the calibrations into it |
| `machine.cfg` | The machine, the same for every Core One with INDX: the numbers of a Core One (motors, travel, homing, bed), and `machine-common.cfg`, which it includes. Included, not copied: it is updated with the code |
| `machine-common.cfg` | What Prusa's printers with INDX share: the pins of the xBuddy, the extension board, the head, the tools, the chamber. Included by the file of the printer model, not by `printer.cfg` |
| `tool_offset_sensor.cfg` | Optional: the tool offset sensor (needs a firmware file, see in it) |
| `filtration.cfg` | Optional: Prusa's advanced filtration |
| `gpio_board.cfg` | Optional: Prusa's GPIO board with an LED strip |

## Setting it up

`coreone/install.sh` does it on a MainsailOS installation, together with Klipper itself:

```
curl -fLO https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/install.sh
bash install.sh
```

- It puts the Klipper of this repository in the place of the one that is there (the last release
  that is published with its firmware file, `main` as long as there is none, or what `--version`
  names), installs the Python modules that it needs, and gives the xBuddy a fixed
  name, `/dev/coreone-xbuddy`.
- A `printer.cfg` that is not one for INDX is kept under another name, and the one from here takes
  its place. One that is for INDX stays as it is, so the script can be run again for an update.
- With `--prusa-bbf <file>`, the `.bbf` of the Prusa firmware that the printer ran last, it puts
  that file with the configuration files. When there is no file of the tool offset sensor yet,
  `SETUP_PRINTER` finds the `.bbf` there, checks that it is the firmware that the printer ran, and
  only then takes the sensor's file out of it ([INDX.md](../docs/INDX.md), "The parts that not
  every printer has"). A file of the sensor that is there stays, and the script says so:
  `INDX_SETUP_SENSOR_FIRMWARE`, typed in Mainsail's console, replaces it from the `.bbf` after the
  same check. The script itself takes nothing out of the `.bbf`, replaces no file of the sensor
  and does not switch the sensor on.
- It puts [Dockside](https://github.com/hyiger/dockside) at the version that belongs to this
  Klipper into `~/dockside`, has the web server serve it at `/dockside/`, and, when a display is
  connected to the Raspberry Pi, shows it there. Run again, it updates all of it with Klipper and
  restarts the display through Moonraker (`dockside` in `moonraker.asvc`). `--no-dockside`
  leaves Dockside as it is.
- It asks for the password of sudo only for what is new or changed outside the home directory:
  the rule with the name of the xBuddy, the lines of the web server, Dockside on the display, and
  the services of Filament DB, which it renews with Klipper where they are installed.
- At its end it checks the installation and says in plain words what is right and what is not:
  `coreone/host/check-install.sh`, also on its own as `install.sh --check`. Right after the
  installation it says that Klipper can not reach the printer, until the firmware file is
  flashed.
- It refuses while a print runs or is paused, of a file or of a host that streams it, and when
  something in `~/klipper` or `~/dockside` was changed by hand: a file, or a commit of the owner's
  that is on no remote and under no tag, which the update would drop. An update that was cut off
  is not that: Klipper is put back as it was, or stays off, and the next run finishes the update.

The parts that not every printer has are switched off in the `printer.cfg`. `SETUP_PRINTER` looks
for the tool offset sensor and the fan of the filter and switches them on, with questions and
without an editor ([INDX.md](../docs/INDX.md), "The parts that not every printer has"). The GPIO
board is `INDX_SETUP_PART PART=gpio_board ENABLE=1`, or the `#` in front of its line taken away.

**Update Klipper with this script, not from Mainsail**, and flash the firmware of the same version
with it. Mainsail shows Klipper as up to date: it is pinned to the version that was installed.
"Hard recovery" in Mainsail would put the official Klipper there, which knows no INDX.

By hand it is `cp ~/klipper/coreone/config/printer.cfg ~/printer_data/config/`, the `serial` of
`[mcu]` with the name that `ls /dev/serial/by-id` shows, and
`~/klippy-env/bin/pip install -r ~/klipper/coreone/host/requirements.txt`.

The xBuddy needs the firmware for INDX (see [INDX.md](../docs/INDX.md)). With the pins as they are
here it has to be an xBuddy with a BOM id of 37 or above.

**What is in `machine.cfg` and `machine-common.cfg` are the values of the first printer, the only one
that they were tried on.** That printer has them in a `printer.cfg` of its own, with an older homing
script: these files themselves have not run on a printer yet. Keep a hand at the reset button for the
first home and for the calibrations.

## Calibrating

`CALIBRATE_PRINTER` in Mainsail's console (or its button among the macros) goes through all of it
with questions, in an order in which each step has what it needs, and saves after each step. It can
be stopped and goes on later where it was. **Stay beside the printer with a hand at the reset
button**: see [the macros](../macros/README.md).

By hand, each described in [INDX.md](../docs/INDX.md), with `SAVE_CONFIG` after each:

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
