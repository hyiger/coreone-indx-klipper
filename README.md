# coreone-indx-klipper — Klipper for the Prusa Core One with INDX

> **Klipper on a Prusa Core One with the INDX tool changer**, eight tools. The printer's main
> board (xBuddy) runs Klipper; the INDX head, the extension board and the tool offset sensor
> keep **Prusa's stock firmware**, and Klipper talks to them the way Prusa's firmware does.
>
> This repository is built on **[coreone-firmware](https://github.com/packerlschupfer/coreone-firmware)**
> by packerlschupfer, the Klipper port for the Core One / Core One+, which in turn is a fork of
> **[Klipper](https://github.com/Klipper3d/klipper)** (GPLv3). See
> [Where this comes from](#where-this-comes-from).
>
> ⚠️ **Work in progress, on one printer.** It has printed with all eight tools at the speeds of
> its slicer profile; a good part of the machine is not tuned or not tried yet — see [Status](#status). It is not
> affiliated with or endorsed by Prusa Research or Bondtech. Custom firmware is at your own
> risk.

## What this is

A Core One with INDX has one tool head that picks one of eight nozzles ("tools") from docks at
the front of the printer. Under Prusa's firmware the xBuddy board runs everything and talks to
the head over the printer's RS-485 bus. This port puts Klipper in the xBuddy's place and leaves
the rest of the electronics alone:

```
 klippy (host)                 xBuddy (STM32F427)                    INDX head (STM32C092)
 Raspberry Pi   --USB-->   Klipper firmware     --RS-485-->         stock Prusa firmware
   motion planning            polls the head every 2 ms              heater control, fans,
   tool changes, offsets      load cell trigger, heater watchdog     load cell, nozzle detection
   slicer g-code              drivers, bed, screen
                                    |
                                    +--RS-485-->  extension board (stock Prusa firmware)
                                                  head power, chamber thermistor, fans, LEDs,
                                                  filament sensors, tool offset sensor (CAN FD)
```

- **One board is flashed**: the xBuddy, with an image that starts behind Prusa's bootloader.
  Nothing is written to the head, the extension board or the tool offset sensor.
- **One USB cable** goes from the host to the xBuddy.
- **Going back to Prusa's firmware** is flashing Prusa's `.bbf` from a USB stick, as with any
  firmware update. (It has not been done from this Klipper yet.) The one permanent change is the
  broken appendix of the xBuddy (see [Installation](#installation)).

## Where this comes from

| Layer | Repository | What it brings |
|---|---|---|
| Klipper | [Klipper3d/klipper](https://github.com/Klipper3d/klipper), v0.13.0-699 (`c707dd19`) | The firmware and host software all of this runs on |
| The Core One port | [packerlschupfer/coreone-firmware](https://github.com/packerlschupfer/coreone-firmware), at `de91147e` (2026-11-28, after its release `v0.13.0-core-one.4`) | Klipper on the xBuddy and on the extension board: the STM32F427 and STM32H503 targets, sensorless homing, the load cell as a Z probe, the ILI9488 screen, phase stepping, the RS-485 "puppy" bus, and the build and flash tooling in `coreone/` |
| This repository | `hyiger/coreone-indx-klipper` | INDX: the head, tool changing, dock and tool offset calibration, the stock extension board, filament sensors, a slicer profile, and a simulated printer to test it all on |

The history of the original is kept: its commits are the base of `main`, and every change made
here is a merge on top of them. The original has gone on since `de91147e`; its later changes
are not merged here.

**How the two differ in use.** The original runs a Core One *without* INDX and makes the
extension board a second Klipper micro-controller on its own USB cable. Here the extension
board keeps Prusa's firmware and is reached over the RS-485 bus (`[stock_extension]`), since
the INDX head hangs on a port of that board and the tool offset sensor on its CAN bus. The
original's way is still in the code and `coreone/docs/INDX.md` covers both, but it has not been
tried on this printer.

**If your Core One has no INDX, use the original**: it is the project with releases, prebuilt
images, a host setup ([coreone-host](https://github.com/packerlschupfer/coreone-host)), a
longer record of prints and a community. Questions about the base port belong there; questions
about INDX on Klipper belong here.

## Status

All of this is one printer's record: a Core One with INDX and eight tools, a Raspberry Pi 5,
PLA.

**Has run on the printer**

- The head on its stock firmware: start-up, heater, fans, temperatures, LED, load cell,
  nozzle detection — polled every 2 ms without bus errors.
- The extension board on its stock firmware: head power, chamber temperature, the filament
  sensors of the tools, USB power, the tool offset sensor, and its fans and the white light
  switched while Klipper runs.
- Homing of X and Y against the frame with a precise landing, Z homing and the bed mesh with
  the nozzle as the probe.
- Dock calibration of all eight docks; every tool picked and parked repeatedly.
- Tool offset calibration (X, Y and Z) of all eight tools.
- Prints sliced with PrusaSlicer and the profile in `coreone/slicer`. The longest: a
  four-colour Benchy on 2026-12-13 with **886 tool changes and none failed**, in 5 h 41 min,
  still at 50 mm/s. Test prints with all eight tools and 97 changes since then ran with the
  limits of the profile, 350 mm/s and 7000 mm/s², in about 35 minutes each.
- Input shaping, measured with the accelerometer in the head, and pressure advance, measured
  with the load cell.
- A home from in front of the waste bin and from inside it, with a nozzle in the head; the
  nozzle cleaner found with the load cell; the vent of the chamber opened and closed by hand
  (`M870`).
- The fans of the chamber and its vent in a print: `[chamber_cooling]` ran the fans towards the
  temperature that the file asked for, and the vent opened at the start and closed at the end by
  itself (2026-12-17).
- Load, unload, the filament change of a print (`M600`) and the guided cold pull of
  `coreone/macros`.
- A pause and going on, a print that starts later (2026-12-23), and a cancelled print, after which
  the bed goes down and the tool goes back to its dock (2026-12-17).
- A runout during a print: the filament change (2026-12-15), and a second tool that goes on
  with a joined spool (2026-12-23). Tool mapping, which takes the tools of a file from other
  docks (2026-12-23).
- The guided setup's parts, one by one: the self-test, the heater test, the search for the parts
  that not every printer has, and all nine steps of the calibration from the printer's own
  screen (2026-12-18).
- Dockside on a Raspberry Pi Touch Display 2 on the Raspberry Pi, and in a browser at
  `/dockside/`.

**Not there yet**

- **A home from two places.** An empty head passes over the waste bin, and a head with a nozzle
  starts its home with a step away from it. Not covered is a nozzle that was pushed by hand
  between the lane of the nozzle cleaner and the wall of the bin, and a home from inside a dock
  has not been tried on the printer: move the head by hand first then.
- **A chamber that is too hot, and the filter**: `[chamber_protection]` (fans at full power, then
  the print stopped) and `[chamber_filtration]` (the fan of the filter) follow Prusa's firmware and
  have run in the simulator only.
- **What Prusa's firmware does and this setup does not**: going on with a print after a power cut,
  noticing a crash of the head or filament that is stuck, and Prusa Connect. (The original has a
  detection of crashes and clogs; the configuration here does not use it.)
- **Phase stepping**, inherited from the original, is not enabled on this printer and has
  never been tried with INDX. The same goes for the other features of the original that the
  list above does not name.
- **Materials other than PLA.**
- **A release.** The repository has an installer for the Raspberry Pi, a `printer.cfg` to
  copy, and GitHub builds a firmware file and an SD card image of them. None of these has been
  used on a printer yet, and nothing is published: until then the installer takes `main`, and
  the firmware is
  [built on the Raspberry Pi](coreone/docs/INSTALL_SSH.md#while-there-is-no-release).

One print was lost to a USB link that dropped (a 3 m cable); the same print then ran through
on another cable. Use a short, good USB cable between the host and the xBuddy.

## What the INDX support covers

Each line is a section of **[coreone/docs/INDX.md](coreone/docs/INDX.md)**, which says how it
works, how it is configured, where it differs from Prusa's firmware and what to keep in mind.

- **The head** (`[indx_head]`): heater, temperatures, fans, load cell, nozzle detection, LEDs,
  accelerometer, faults; polled in the micro-controller, with a watchdog on the heater.
- **The extension board on stock firmware** (`[stock_extension]`): head power, the chamber
  thermistor, the chamber fans, the filtration fan and the lights as pins that other sections
  change while Klipper runs, and the tool offset sensor on the board's CAN bus.
- **Tool changing** (`[indx_toolchanger]`): `T0`…`T7`, per-tool temperatures and offsets, dock
  calibration.
- **Precise homing** (`[corexy_home_refine]`): X and Y to the microstep, from the phase of the
  motors.
- **Z homing and bed leveling** with the nozzle on the load cell.
- **Tool offset calibration** (`[indx_tool_offset]`, `G427`): Z on the bed, X and Y on the
  tool offset sensor.
- **Filament**: the sensors of the eight tools, runout, tool mapping and spool join (`M863`,
  `M864`), automatic retraction of a tool that is not printing, the nozzle cleaner.
- **The hotend temperature model**: the compensation and the thermal runaway check of Prusa's
  firmware, and a heater self-test.
- **Printing from PrusaSlicer**: the g-code Prusa's profile writes, and a profile for Klipper
  — see [coreone/slicer](coreone/slicer/README.md).
- **Macros**: load, unload, the filament change in a print (`M600`), a guided cold pull,
  filament that is loaded when it is pushed in — see [coreone/macros](coreone/macros/README.md).
- **Screen and telemetry**: the tools on the printer's screen; bus statistics and tool change
  times for Grafana — see [coreone/telemetry](coreone/telemetry/README.md).

Where the port copies a behaviour of Prusa's firmware, it is checked against Prusa's own
sources (below).

## What is inherited from coreone-firmware

The base port, unchanged in what it does: Klipper on the STM32F427 xBuddy behind Prusa's
bootloader, sensorless homing with a microstep-accurate landing, the HX717 load cell as Z
probe, clog and crash detection, phase stepping with input shaping on the micro-controller,
the ILI9488 colour screen, the STM32H503 target for the extension board, and the build, pack
and flash scripts in `coreone/`. The original's
[README](https://github.com/packerlschupfer/coreone-firmware#readme) describes these features
and what they need; [FORK.md](FORK.md), [coreone/README.md](coreone/README.md) and
[coreone/docs/OWNERS_GUIDE.md](coreone/docs/OWNERS_GUIDE.md) in this repository are its
documents for building and flashing.

## Requirements

- **Printer:** a Prusa Core One with INDX, as Prusa's firmware left it: the head, the
  extension board and the tool offset sensor run the firmware that Prusa's firmware installed
  (a 9.1.0 build on the printer this was developed on; Prusa's 9.2.0 of December 2026 has not
  been tried).
- **Host:** a Raspberry Pi 5 with Klipper, Moonraker and Mainsail (MainsailOS) is what is
  used. The original's README has measurements on what smaller hosts can do.
- **A short USB cable** from the host to the xBuddy, and a USB stick to flash from.
- **The appendix of the xBuddy broken off** — Prusa's own requirement for any custom firmware.

No debug probe and no soldering are needed for this. They are needed to develop on the boards
or to recover one that does not start; the original's README has the shopping list.

## Installation

**What is described here has run on one printer**: it is for people who are at home with Klipper
and can read a `klippy.log`. [coreone/docs/INSTALL.md](coreone/docs/INSTALL.md) is the draft of a
guide in plain steps, from Prusa's firmware to the first print, with no commands to type;
[coreone/docs/INSTALL_SSH.md](coreone/docs/INSTALL_SSH.md) has what needs a command window
(updates, the display, an SSD, an existing MainsailOS). In outline:

1. **Break the appendix** of the xBuddy, once
   ([Prusa's guide for the Core One](https://help.prusa3d.com/article/flashing-custom-firmware-core-one-l-core-one-mk4-s-mk3-9-s-mk3-5-s_814967)).
   It is permanent; Prusa's firmware still runs afterwards. And have Prusa's firmware put the tool
   away: the calibration begins with an empty head and every nozzle in its dock.
2. **Make the SD card** for the Raspberry Pi. (As long as there is no release: the image of
   MainsailOS itself, and then `coreone/install.sh` on it.) A
   [release](https://github.com/hyiger/coreone-indx-klipper/releases) has a file
   `....rpi-imager-manifest`: with [Raspberry Pi Imager](https://www.raspberrypi.com/software/) 2
   installed, a double click on it opens Imager with the system for this printer, and it asks for
   the Wi-Fi, a name for the Raspberry Pi and your account. (Or choose the file in Imager: App
   Options, Content Repository, Use custom file.) The system is
   [MainsailOS](https://docs.mainsail.xyz/mainsailos) with the Klipper of this repository in it.
   An existing MainsailOS is turned into the same by `coreone/install.sh`, see
   [coreone/config](coreone/config/README.md).
3. **Flash the xBuddy**: the `.bbf` of the *same* release on a USB stick, the reset button, the knob
   once when the printer's logo appears, and **FLASH**. (The printer offers a file by itself only
   when its version is newer than what it runs; this one is 1.0.0.) It is packed for a Core One with
   INDX, whose bootloader refuses a file made for a Core One, and is for an xBuddy with a BOM id of 37 or above ([INDX.md](coreone/docs/INDX.md)
   has what is different on an early revision of the board). `coreone/build-release.sh` builds it
   on the Raspberry Pi as well ([INSTALL_SSH.md](coreone/docs/INSTALL_SSH.md#while-there-is-no-release)
   has the commands). **Do not flash the extension
   board**: the setup described here needs Prusa's firmware on it.
4. **Connect both** with the USB cable, and open `http://<name>.local` in a browser: Mainsail.
5. **Set it up**: a printer that is not calibrated asks "Set up this printer" some seconds after
   its start (`SETUP_PRINTER` brings the question up again). It runs a self-test in which nothing
   moves, and then looks for the parts that not every printer has - the tool offset sensor, the
   fan of the advanced filtration - and switches on what it finds; nobody has to edit the
   `printer.cfg` for that. The tool offset sensor needs a file out of Prusa's firmware: upload
   the `.bbf` that the printer ran last to the configuration files (Mainsail, Machine), and the
   setup takes it from there. `coreone/docs/INDX.md` describes every section of the
   configuration.
6. **Calibrate**: the setup goes on to `CALIBRATE_PRINTER`, which asks its way through homing,
   docks, tools, bed height, filament sensors, waste bin, bed heater, nozzle offsets and
   vibrations. Stay beside the
   printer, with a hand on the reset button ([coreone/config](coreone/config/README.md) has the
   steps by hand).

To return to Prusa's firmware, flash Prusa's `.bbf` from the stick in the same way
([not tried yet](coreone/docs/INSTALL.md#going-back-to-prusas-firmware)).

The image has [Dockside](https://github.com/hyiger/dockside) too, a page made for a touchscreen
with the questions of the setup, the tools and the prints on it: `http://<name>.local/dockside/`
in a browser (`/dockside/look` shows the printer and can not act on it). On a MainsailOS that
`coreone/install.sh` turns into this, the same script installs Dockside too, for the browser and
on a display that is connected.

With a Raspberry Pi Touch Display 2 connected to the Raspberry Pi, the image shows Dockside on
it by itself after the start, and it may act on the printer there. `sudo
~/dockside/pi/install.sh --look-only` makes it a screen that only shows the printer (its
[README](https://github.com/hyiger/dockside/blob/main/pi/README.md) has the rest).

## Slicing

Prusa's profile for the printer is written for Prusa's firmware. `coreone/slicer` has the
start, tool change and end g-code in a form that Klipper takes, a script that makes a Klipper
configuration out of Prusa's, and one that makes multi-colour test models. The profile can be made
[by hand in PrusaSlicer](coreone/slicer/README.md#by-hand-in-prusaslicer) as well. See
[coreone/slicer/README.md](coreone/slicer/README.md).

## Testing

Most of the port was written and tested before it ran on a printer, and every change still
goes through the same tests — see [coreone/test/indx/README.md](coreone/test/indx/README.md):

- **A simulated printer**: Klipper's own micro-controller code built for Linux, with a
  simulated head, extension board, tool offset sensor and machine behind it. Whole procedures
  run on it: homing, dock calibration, tool changes, tool offset calibration, a sliced print.
- **Emulated boards** that run the firmware as it is built for the xBuddy and the extension
  board.
- **Cross-checks against Prusa's sources**: the bus protocol, the hotend temperature model,
  the spool joins and more are compiled from a checkout of Prusa-Firmware-Buddy and run next
  to the port.
- **GitHub Actions** runs the unit tests, the firmware builds, the simulator suites and the
  emulator on every pull request (`.github/workflows/coreone-test.yaml`).

## Documents

| | |
|---|---|
| [coreone/docs/INDX.md](coreone/docs/INDX.md) | The INDX support: every function, its configuration and commands |
| [coreone/slicer/README.md](coreone/slicer/README.md) | The PrusaSlicer profile and the test models |
| [coreone/config/README.md](coreone/config/README.md) | The configuration of a printer: the file to copy, and what it includes |
| [coreone/macros/README.md](coreone/macros/README.md) | The macros: setting them up, what they do, what has run on a printer |
| [coreone/test/indx/README.md](coreone/test/indx/README.md) | The simulator, the emulator and the cross-checks |
| [coreone/telemetry/README.md](coreone/telemetry/README.md) | The telemetry collector and its Grafana dashboard |
| [coreone/docker/README.md](coreone/docker/README.md) | A Klipper host in containers |
| [coreone/docs/GPIO_HACKERBOARD.md](coreone/docs/GPIO_HACKERBOARD.md) | Prusa's GPIO board on the xBuddy: its pins as outputs |
| [FORK.md](FORK.md), [coreone/README.md](coreone/README.md), [coreone/docs/OWNERS_GUIDE.md](coreone/docs/OWNERS_GUIDE.md) | From the original: what the base port contains, building, flashing, returning to stock |
| [CHANGES.md](CHANGES.md) | Every modification to Klipper, dated (GPLv3 §5) |

## Credits

- **[Klipper](https://github.com/Klipper3d/klipper)** by Kevin O'Connor and contributors — the
  firmware all of this is built on. Its documentation is at
  [klipper3d.org](https://www.klipper3d.org/).
- **[coreone-firmware](https://github.com/packerlschupfer/coreone-firmware)** by
  packerlschupfer — the Core One port this repository starts from. Without it there would be
  no Klipper on an xBuddy to add INDX to.
- **Prusa Research** — the Core One, and the open
  [Buddy firmware](https://github.com/prusa3d/Prusa-Firmware-Buddy) whose behaviour this port
  follows and whose sources it is checked against.
- **Bondtech** — INDX, and the [INDX Suite](https://github.com/BondtechAB/INDX) for Klipper,
  read as a reference for procedures.
- The phase-execution timer pattern of the original is adapted from Argo's Snapmaker-U1
  executor.

## License

**GPLv3**, unchanged from upstream Klipper — see [COPYING](COPYING). Upstream's copyright
notices and license headers are retained. The modifications are disclosed in
[CHANGES.md](CHANGES.md) per GPLv3 §5.

The ILI9488 graphical UI bundles anti-aliased font bitmaps
(`klippy/extras/display/font_aa.py`) rendered from the **DejaVu** fonts, which derive from the
**Bitstream Vera** fonts. That third-party font licence is reproduced verbatim in
[`klippy/extras/display/font_aa.LICENSE`](klippy/extras/display/font_aa.LICENSE).
