# coreone-indx-klipper — Klipper for the Prusa Core One with INDX

**Klipper on a Prusa Core One with the INDX tool changer and up to eight tools.** You flash one
board, connect a Raspberry Pi with a USB cable, and answer the printer's questions. The INDX head, the
extension board, and the tool offset sensor keep Prusa's firmware.

> ⚠️ **Work in progress, on one printer, with a first [test release](https://github.com/hyiger/coreone-indx-klipper/releases).**
> Nobody has set up a printer from its files yet. The first printer prints PLA with all eight tools at
> the full speeds of its slicer profile, and it has printed TPU. Other materials haven't been tried. See
> [Status](#status). This project isn't affiliated with or endorsed by Prusa Research or Bondtech.
> Custom firmware is at your own risk.

| I want to… | Go to |
|---|---|
| Install it | [Quick start](coreone/docs/QUICKSTART.md), or the full [installation guide](coreone/docs/INSTALL.md) |
| Learn everyday use, with pictures | [Dockside's tutorial](https://github.com/hyiger/dockside/blob/main/docs/TUTORIAL.md) |
| Slice for it | [PrusaSlicer profile](coreone/slicer/README.md) |
| Try it without a printer, on your computer | [Core One INDX simulator](coreone/simulator/README.md): one line starts a simulated printer with Dockside, and PrusaSlicer can print to it |
| Test Dockside and sliced prints on a Pi without a printer | [The simulator beside Dockside on a Pi](coreone/simulator/README.md#beside-dockside-on-a-raspberry-pi) |
| Load, change, and scan filament | [Your filaments and spools](coreone/docs/FILAMENTS.md) |
| Look up a command or a setting | [INDX.md](coreone/docs/INDX.md), the reference |
| Ask or report something | [Issues](https://github.com/hyiger/coreone-indx-klipper/issues) |

**If your Core One has no INDX**, use
[coreone-firmware](https://github.com/packerlschupfer/coreone-firmware), the project this one is built
on.

## How it works

INDX has one head that picks up one of eight nozzles ("tools") from docks at the front of the printer.
Under Prusa's firmware, the main board (xBuddy) runs everything and talks to the head over an RS-485
bus. This port puts Klipper in its place and leaves the rest of the electronics alone:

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

- **Only the xBuddy is flashed**, with an image that starts behind Prusa's bootloader.
- **To go back**, you flash Prusa's `.bbf` from a USB stick. (Nobody has done that from this Klipper
  yet.) One change is permanent: the broken appendix of the xBuddy, which Prusa requires for any custom
  firmware.

## What you can do with it

- **Print with up to eight tools** from PrusaSlicer, with a [profile for Klipper](coreone/slicer/README.md).
- **Set it up without editing files.** The printer asks its way through a self-test, a check for
  optional parts, and a nine-step calibration of the docks, bed, and nozzles.
- **Run it from anywhere at home**: from [Dockside](https://github.com/hyiger/dockside), a page made for
  touchscreens, from Mainsail, or with the printer's own screen and knob.
- **Load and change filament with guidance**, in and between prints. Push filament into an empty tool,
  and the printer offers to load it. With [Filament DB](https://github.com/hyiger/filament-db) or an NFC
  reader, it knows the brand, color, and spool.
- **Keep printing when a spool runs out**, on another tool with the same filament (spool join), or after
  a guided change.
- **Start a print later**, and take the tools of a file from other docks (tool mapping).
- **Let the printer calibrate itself**: precise homing, bed mesh with the nozzle, tool offsets, input
  shaping with the head's accelerometer, and pressure advance with the load cell.

[INDX.md](coreone/docs/INDX.md) describes each function: how it works, how to configure it, and where
it differs from Prusa's firmware.

## Status

Everything here is the record of one printer: a Core One with INDX and eight tools, a Raspberry Pi 5,
and PLA. It has printed TPU too, but the prints in the table were in PLA.

**Has worked on the printer**

| | |
|---|---|
| **Prints** | A four-color Benchy with 886 tool changes and none failed (2026-12-13, 5 h 41 min at 50 mm/s). Prints with all eight tools and 97 tool changes at 350 mm/s and 7000 mm/s², about 35 minutes each |
| **Boards** | The head and the extension board on Prusa's firmware: heater, fans, temperatures, load cell, nozzle detection, filament sensors, lights, chamber fans, and vent |
| **Calibration** | All nine steps from the printer's own screen, the self-test, and the heater test (2026-12-18) |
| **Filament** | Load, unload, filament change in a print, cold pull, runout with a change (2026-12-15), and runout that goes on with a second tool (2026-12-23) |
| **Loading by spool** | Choosing a spool from Filament DB and scanning one with an NFC reader, from Dockside and from the printer's own screen (2026-12-25) |
| **When something goes wrong** | A print pauses, asks, and the printer beeps when a tool is missing from its dock or the waste bin is full (2026-12-28), and when the filament is stuck or a tool feeds nothing (2026-12-25). The last two checks are [off until you switch them on](coreone/docs/FILAMENTS.md#switch-these-two-checks-on) |
| **Print control** | Pause and resume, cancel, starting a print later, and tool mapping |
| **Screens** | Dockside on a Raspberry Pi Touch Display 2 and in a browser, and the printer's own screen |

**Not tried on a printer yet**

- **PETG, ASA, and PC**
- **Installing from the release files.** GitHub built the firmware file and the card image. Neither has
  been used on a printer or a Raspberry Pi.
- **What changed in Klipper since the last print on the printer** (2026-12-28), also in homing, the nozzle
  heater, and loading filament. It has only run in tests and in the simulator.
- **Installing on a MainsailOS that was there before.** It has only run in a container.
- **The setup and the calibration from Dockside or Mainsail.** On the first printer, the questions were
  answered on the printer's own screen.
- **The configuration that a release installs** ([coreone/config](coreone/config/README.md)). The first
  printer has the same values in a file of its own, with an older homing script.
- **A Raspberry Pi 4, a printer with fewer than eight tools, and nozzles other than 0.4 mm**
- **Going back to Prusa's firmware**
- **Chamber protection and the filter.** `[chamber_protection]` and `[chamber_filtration]` have only run in
  the simulator.
- **The hotend temperature model** (`[indx_hotend_model]`), which corrects the nozzle temperature as
  Prusa's firmware does. It's off. Without it, an idle nozzle is about 7 °C hotter at 215 °C than with
  Prusa's firmware.
- **Phase stepping**, inherited from the original project. It's off.

**What Prusa's firmware does and this doesn't:** continuing a print after a power failure, detecting that
the head has crashed, and Prusa Connect.

**Before you home:** if you pushed the head by hand and a nozzle is between the nozzle cleaner and the wall
of the waste bin, or inside a dock, push the head to the middle of the bed first.

**Use a short, good USB cable.** One print was lost when a 3 m cable dropped the connection.

## Requirements

- A **Prusa Core One with INDX**, with an xBuddy board of revision (BOM ID) 37 or later. The other boards
  need Prusa's firmware 9.1.0. The first printer has a build of it that its owner made from Prusa's source
  code. The one that Prusa published and 9.2.0 (December 2026) haven't been tried.
- A **Raspberry Pi 4 or 5**. The first printer uses a Raspberry Pi 5.
- A **short USB cable** and a **USB stick**.

You don't need a debug probe or a soldering iron, unless you want to develop on the boards or recover one
that no longer starts.

## Installation

The [installation guide](coreone/docs/INSTALL.md) goes from Prusa's firmware to a first print without typing
commands. In short:

1. Put the tool away, unload the filament, and break off the appendix.
2. Write the card for the Raspberry Pi with Raspberry Pi Imager.
3. Flash the printer's main board from a USB stick.
4. Connect both with a USB cable.
5. Answer the printer's questions: self-test, optional parts, calibration.
6. Set up PrusaSlicer.

The files for steps 2 and 3 are on the [releases page](https://github.com/hyiger/coreone-indx-klipper/releases).
**This is a first test release.** Read the note at the top of the guide before you start. To add this to a
MainsailOS you already have, see
[this page](coreone/docs/INSTALL_SSH.md#installing-on-a-mainsailos-that-you-have-already).

**Don't flash the extension board.** This setup needs Prusa's firmware on it.

## Where this comes from

| Layer | Repository | What it brings |
|---|---|---|
| Klipper | [Klipper3d/klipper](https://github.com/Klipper3d/klipper), v0.13.0-699 (`c707dd19`) | The firmware and host software all of this runs on |
| The Core One port | [packerlschupfer/coreone-firmware](https://github.com/packerlschupfer/coreone-firmware), at `de91147e` (2026-11-28, after its release `v0.13.0-core-one.4`) | Klipper on the xBuddy: sensorless homing, the load cell as a Z probe, the ILI9488 screen, phase stepping, the RS-485 bus, and the build and flash tools in `coreone/` |
| This repository | `hyiger/coreone-indx-klipper` | INDX: the head, tool changing, calibration, the stock extension board, filament handling, the guided setup, a slicer profile, and a simulated printer to test it all on |

The history of the original is kept: its commits are the base of `main`. Its changes after `de91147e`
aren't merged here.

The original makes the extension board a second Klipper board with its own USB cable. Here that board keeps
Prusa's firmware, because the INDX head and the tool offset sensor are connected through it. The original's
way is still in the code, but it hasn't been tried on this printer. Questions about the base port belong in
the original project, and questions about INDX on Klipper belong here.

## Testing

Every change goes through these tests on GitHub before it's merged. See
[coreone/test/indx/README.md](coreone/test/indx/README.md):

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
| [coreone/docs/QUICKSTART.md](coreone/docs/QUICKSTART.md) | The installation and a first print with Dockside, short and with pictures |
| [coreone/docs/INSTALL.md](coreone/docs/INSTALL.md) | The installation, from Prusa's firmware to a first print |
| [coreone/docs/INSTALL_SSH.md](coreone/docs/INSTALL_SSH.md) | What needs a command window: updates, the display, an SSD, an existing MainsailOS |
| [coreone/docs/FILAMENTS.md](coreone/docs/FILAMENTS.md) | Loading filament, Filament DB, the NFC reader, and prints that stop because of their filament |
| [coreone/docs/PRACTICE_INSTALL.md](coreone/docs/PRACTICE_INSTALL.md) | What still has to be tried in the installation guide |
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
  [Buddy firmware](https://github.com/prusa3d/Prusa-Firmware-Buddy) whose behavior this port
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
**Bitstream Vera** fonts. That third-party font license is reproduced verbatim in
[`klippy/extras/display/font_aa.LICENSE`](klippy/extras/display/font_aa.LICENSE).
