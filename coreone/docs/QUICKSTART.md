# Quick start: Klipper on a Core One with INDX

> **Warning: this is a first test release, and nobody has followed these steps from start to finish
> yet.** This page is the short version. Read the note at the top of the
> [installation guide](INSTALL.md) before you start. The guide also has every detail and what to do when
> a step doesn't work.

**You need:** a Core One with INDX and eight tools on Prusa's firmware 9.1.0 (9.2.0 hasn't been tried:
[ask first](INSTALL.md#what-you-need)), a Raspberry Pi 4 or 5 with its power supply, a microSD card of 16 GB or more, a short USB cable, a USB stick, and a computer on your
Wi-Fi. The printer's main board must be revision 37 or later. If you can't tell,
[ask first](INSTALL.md#what-you-need).

**Download** the `.bbf` and the `.rpi-imager-manifest` file from the same
[release](https://github.com/hyiger/coreone-indx-klipper/releases). Also download Prusa's `.bbf` for
the version your printer runs now, so that you can go back.

**Prepare the printer** while it still runs Prusa's firmware: unload the filament, put every tool in its
dock from the printer's menu, clean the nozzles, and clear the bed.

**Try the card before you break off anything.** Make it (step 1 below), start the Raspberry Pi without the
printer, wait two minutes, and open **`http://printer.local`**. Mainsail must appear. It can't connect to
the printer yet. Shut the Raspberry Pi down again. Then unplug the printer and break off the "appendix" on
the main board ([how](INSTALL.md#1-prepare-the-printer)). **That can't be undone.**

## Install

**1. Make the card.** Double-click the `.rpi-imager-manifest` file. In Raspberry Pi Imager (version 2
or later), choose your Raspberry Pi, the system **Core One with INDX, Klipper**, and the card. Name
the printer `printer`, choose a user name and password (write them down), enter your Wi-Fi, and turn
SSH on. Write the card and put it into the Raspberry Pi.

**2. Flash the printer.** Copy the release's `.bbf` onto the USB stick as its only `.bbf`, and plug
it into the printer. (On a Mac, delete the hidden copy too:
[how](INSTALL.md#3-put-the-firmware-on-the-printer).) Press the reset button next to the knob, press the knob once when the logo
appears, and choose **FLASH**. The printer restarts and its screen freezes. That's expected.

**3. Connect.** Plug the Raspberry Pi into the printer with the USB cable, power it on, and wait two
minutes. Then open **`http://printer.local/dockside/`** in a browser. There's no password: anybody in your
home network can run the printer, so never make it reachable from the internet.

<img src="pictures/qs-home.png" alt="Dockside's Home page with eight tools" width="640">

**4. Set it up.** After a few seconds the printer asks **"Set up this printer"**. Press **Start**.
It runs a self-test, looks for optional parts, and then calibrates in nine steps, each of which you
start yourself. That takes about an hour and a half. **Stay at the printer with your hand near the
reset button.** It should stop the printer at once, but that hasn't been confirmed with Klipper on the
printer yet. If it doesn't, switch the printer off.

<img src="pictures/qs-setup.png" alt="Set up this printer: Start" width="640">

<img src="pictures/qs-calibrate.png" alt="Calibration, step 1 of 9: Homing" width="640">

**You're done when** Dockside says **"The printer is calibrated"**. To check the installation,
open a [command window](INSTALL_SSH.md#opening-a-command-window) on the Raspberry Pi and run
`~/klipper/coreone/install.sh --check`.

The picture shows example output. Your Klipper version, Dockside revision and hardware checks
may differ.

<img src="pictures/qs-term-check.png" alt="install.sh --check: everything that was looked at is right" width="720">

## Your first print with Dockside

**1. Load filament.** On Home, tap an empty tool, then **Load**.

<img src="pictures/qs-tool.png" alt="Tool 6 is empty: Load" width="640">

Choose the material and color. Then **hold** the **Load tool** button until it starts.

<img src="pictures/qs-load.png" alt="Load tool 6: hold to start" width="640">

Push the filament into the tool until Dockside says **Filament detected at the inlet**, and press
**Continue**. The printer heats up and feeds it. Answer **Yes** only if you saw filament come out of
the nozzle.

<img src="pictures/qs-push.png" alt="Push the filament in: filament detected at the inlet" width="640">

**2. Slice and send.** Prusa's own printer profile doesn't work with Klipper. Import the Klipper
profile once ([how](INSTALL.md#6-set-up-prusaslicer)), slice something small in PLA with one tool, and
send it to `printer.local`. Of the other materials, only TPU has been tried.

**3. Print.** Tap **Files**, then your file. Dockside shows which tool prints what. **Hold**
**Start print**.

<img src="pictures/qs-file.png" alt="A file in Dockside: hold Start print" width="640">

**Watch the whole first print.** **Pause**, **Adjust** (speed, flow, cooling), and **Cancel print**
are on the same page.

<img src="pictures/qs-print.png" alt="A print at 25 percent" width="640">

**4. Clear the plate.** When the print is done, take it off and tap **Plate is clear**. The next
print can't start until you do.

<img src="pictures/qs-plate.png" alt="Remove the print from the plate" width="640">

[Dockside's tour](https://github.com/hyiger/dockside/blob/main/docs/TUTORIAL.md) shows the rest:
changing filament, several tools, questions from the printer, and STOP.

## Updating

1. Wait for the printer to be idle. Download the new `.bbf` from the
   [release page](https://github.com/hyiger/coreone-indx-klipper/releases).
2. Open a [command window](INSTALL_SSH.md#opening-a-command-window) on the Raspberry Pi.
   Replace `<version>`, including the brackets, with the tag of that release. Run the command
   and enter your Pi password if prompted.

       ~/klipper/coreone/install.sh --version <version>

3. Flash the `.bbf` from that same release as in step 2 of the installation.
4. Run `~/klipper/coreone/install.sh --check` again to confirm the versions match.

See [Updating](INSTALL.md#updating) for the full procedure and recovery after an interruption.
Use the installer above for Klipper. Mainsail's update page would install upstream Klipper,
which lacks INDX support.

The picture uses an example tag. Use the tag of your downloaded release.

<img src="pictures/qs-term-update.png" alt="Example of the installer updating Klipper and Dockside" width="720">

---

The command-window pictures on this page are drawn from the scripts' own words, with an example
version (`coreone/docs/pictures/terminal_pictures.py`). The Dockside pictures come from Dockside's
simulated printer, at the version this Klipper installs
(`coreone/docs/pictures/dockside_pictures.mjs`).
