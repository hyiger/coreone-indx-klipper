# Installing Klipper on a Core One with INDX

> **Warning: nobody has followed this page from start to finish yet.**
>
> - The steps come from setting up one printer, by hand. The files of the
>   [first test release](https://github.com/hyiger/coreone-indx-klipper/releases) were built by GitHub.
>   Nobody has used them on a printer or a Raspberry Pi.
>   [What still has to be tried](PRACTICE_INSTALL.md) is listed on a page of its own.
> - If you go ahead, you're one of the first. Stay at the printer, and stop when something isn't as
>   this page says.
> - Step 1 has a part that can't be undone, and nobody has gone back to Prusa's firmware from this
>   Klipper yet. If you need your printer every day, wait for a later release.

Want the short version first? The [quick start](QUICKSTART.md) fits on one page, with pictures.

Klipper replaces the firmware on the printer's main board. A Raspberry Pi next to the printer does
the thinking, and you run the printer from a browser on your computer, tablet, or phone. The
printer's own screen and knob keep working.

## Before you decide

**You can go back to Prusa's firmware** with the same USB stick
([how](#going-back-to-prusas-firmware)), but nobody has done it from this Klipper yet. One step is
permanent: breaking off the "appendix" on the main board. Prusa requires that for any firmware that
isn't theirs.

**What you give up:**

- continuing a print after a power failure
- detecting that the head has crashed into something
- Prusa Connect
- the printer's own network connection (the Raspberry Pi has its own)

**What has been printed so far:** PLA, with up to eight tools and up to 886 tool changes in one
print, all on one printer. It has printed TPU too. PETG and other materials haven't been tried.

## Before you start

- **Set aside about two and a half hours:** one hour for steps 1 to 4, and an hour and a half for the
  calibration in step 5. You have to stay at the printer during the calibration. You can take a
  break between any two steps.
- **You don't have to type commands** before your first print. Updates and a few extras use a
  [command window](INSTALL_SSH.md).
- **Each step ends with "You should now see".** If you see something else, look at the notes below
  it. If they don't help, stop and ask in the
  [issues](https://github.com/hyiger/coreone-indx-klipper/issues) before you go on.

## What you need

**Hardware**

- [ ] A **Prusa Core One with INDX** that works on Prusa's firmware. The main board must be revision
  (BOM ID) 37 or later. On the two older revisions, 12 and 14, the head won't start with this
  firmware. If you can't tell which one you have, ask in the
  [issues](https://github.com/hyiger/coreone-indx-klipper/issues) before you break off anything.
  (For a Core One without INDX, use
  [coreone-firmware](https://github.com/packerlschupfer/coreone-firmware) instead.)
- [ ] **Eight tools.** With fewer, the configuration has to be changed by hand first, and nobody has
  tried it. Ask in the [issues](https://github.com/hyiger/coreone-indx-klipper/issues) before you
  start.
- [ ] A **Raspberry Pi 4 or 5** and its official power supply (27 W for a Raspberry Pi 5).
- [ ] A **microSD card**, 16 GB or larger. (A Raspberry Pi 5 can also run
  [from an SSD](INSTALL_SSH.md#an-ssd-instead-of-a-card).)
- [ ] A **short USB cable** from the Raspberry Pi to the printer. A 3 m cable lost its connection
  during a print on the first printer.
- [ ] A **USB stick**. The one that came with the printer is fine.
- [ ] A **Windows or Mac computer** on your home network, with a card reader.

**Files and passwords**

- [ ] Your **Wi-Fi name and password**, or a network cable to your router.
- [ ] Two files from the **same**
  [release](https://github.com/hyiger/coreone-indx-klipper/releases), in one folder. `<version>` is the
  name of the release, for example `v0.13.0-indx.1`:
  - `coreone-indx-klipper-<version>.bbf` is the firmware for the printer.
  - `coreone-indx-klipper-<version>.rpi-imager-manifest` tells Raspberry Pi Imager where to find the
    system for the Raspberry Pi.

  You don't need the other files of the release. Imager downloads the system by itself (about 2 GB).
- [ ] **Prusa's firmware file (`.bbf`) for the version your printer runs now.** You need it to go
  back, and to set up the tool offset sensor if your printer has one. Look up the version in the
  printer's menu and write it down. Then choose the Core One **INDX** on
  [Prusa's download page](https://help.prusa3d.com/downloads). Earlier versions are under **Older
  versions**. Only 9.1.0 has been tried with this Klipper, in a build that the first printer's owner
  made from Prusa's source code. The file that Prusa published and 9.2.0 haven't been. **If your
  printer runs 9.2.0,** [ask](https://github.com/hyiger/coreone-indx-klipper/issues) before you break
  off anything, or wait for a later release.

<!-- picture: the parts laid out: Raspberry Pi, card, cable, stick -->

## 1. Prepare the printer

Do this while the printer still runs Prusa's firmware.

1. **Unload the filament** from every tool.
2. **Put the tool away** from the printer's menu. The head must be empty, with every nozzle in its
   dock.
3. **Clean the outside of every nozzle.** The calibration touches the print sheet with them, and
   plastic on a nozzle makes the measurement wrong.
4. **Clear the bed.** Leave the print sheet on it, and leave the waste bin and nozzle cleaner
   installed.
5. **Try the card before you break off anything.** Nobody has started a Raspberry Pi from it yet. Do
   [step 2](#2-make-the-card-for-the-raspberry-pi), power on the Raspberry Pi without the printer, wait
   two minutes, and open `http://printer.local` on your computer. Mainsail must appear. It can't connect
   to the printer yet. If it doesn't appear, stop here: your printer is still as it was. (On a MainsailOS
   that you have already, `install.sh` must have ended with "Done".) Then shut the Raspberry Pi down.
6. **Break off the appendix.** This is permanent.
   1. Switch the printer off and unplug it.
   2. Follow [Prusa's guide for the Core One](https://help.prusa3d.com/article/flashing-custom-firmware-core-one-l-core-one-mk4-s-mk3-9-s-mk3-5-s_814967).
      The appendix is a thin part of the board marked with an exclamation mark. (Don't use Prusa's
      guide for the MINI. It has a different board.)
   3. Close the electronics box before you plug the printer in again.

**You should now see:** the printer working on Prusa's firmware as before, with an empty head, a
nozzle in every dock, no filament, and a clear bed.

<!-- picture: where the appendix is on the board -->

## 2. Make the card for the Raspberry Pi

1. Install **Raspberry Pi Imager**, version 2 or later, from
   [raspberrypi.com/software](https://www.raspberrypi.com/software/).
2. Put the microSD card into your computer.
3. **Double-click the `.rpi-imager-manifest` file.** Imager opens and offers "Core One with INDX,
   Klipper". If another program opens instead, start Imager yourself and choose the file under **App
   Options** > **Content Repository** > **Use custom file**.
4. Choose your **Raspberry Pi**, the system **Core One with INDX, Klipper**, and your card under
   **storage**. Check the size so that you don't erase the wrong disk.
5. Answer Imager's questions:

   | Question | Answer |
   |---|---|
   | Name (hostname) | A short lowercase name without spaces. It becomes the printer's address. This guide uses `printer` |
   | Account | A user name and password of your choice. **Write them down.** Updates ask for them |
   | Wi-Fi | Your Wi-Fi name, password, and country |
   | SSH (remote access) | On, with a password. Updates use it |

6. Choose **Write** and confirm that the card will be erased. This takes a few minutes.

**You should now see:** a message in Imager that the card was written. Put the card into the
Raspberry Pi. Power it on now only to try the card, as step 1 says, without the printer.

- *Imager doesn't accept the manifest, or doesn't offer the system:* check that Imager is version 2
  or later, then download the manifest again.
- *Imager stops while writing:* try another card or card reader.

The system is [MainsailOS](https://docs.mainsail.xyz/mainsailos) with this version of Klipper
installed.

## 3. Put the firmware on the printer

1. **Prepare the USB stick.** The stick that came with the printer is ready to use. Any other stick
   must be formatted as FAT32, which erases it:
   - *Windows:* right-click the stick in File Explorer, choose **Format**, then **FAT32**. The stick
     has to be 32 GB or smaller.
   - *Mac:* select the stick in **Disk Utility**, choose **Erase**, then **MS-DOS (FAT)**.
2. **Copy `coreone-indx-klipper-<version>.bbf` to the stick.** It must be the only `.bbf` file there.
   *On a Mac*, also delete the hidden copy that Finder makes. Press Cmd-Shift-. (period) to show
   hidden files, delete the file that starts with `._`, and press Cmd-Shift-. again.
3. Eject the stick and plug it into the printer.
4. Press the printer's **reset button**, the small button beside the knob. **When the logo appears,
   press the knob once.** If you don't, the printer starts as usual, because it only offers newer
   versions by itself.
5. Choose **FLASH**. The printer warns that the firmware isn't Prusa's. That's expected. Confirm it.

**You should now see:** the printer restarts, and its screen **freezes on the last picture**. That's
correct. The Raspberry Pi draws the screen from now on, so it comes back to life in step 4.

- *The printer starts as usual:* you pressed the knob too early or too late. Press reset and try
  again. If it keeps happening, format the stick again or try another one.
- *Error #36611, or "Firmware/printer versions do not match":* the file isn't for a Core One with
  INDX. Nothing was changed. Check the file on the stick.
- *The printer refuses the file because it isn't signed:* the appendix isn't broken all the way
  through. Go back to step 1.

**Flash only this one file.** The head, the extension board, and the tool offset sensor keep Prusa's
firmware, and Klipper works with it.

<!-- picture: the printer's screen while flashing -->

## 4. Connect the Raspberry Pi

1. Connect the Raspberry Pi to the printer with the USB cable.
2. If you have a touchscreen for the Raspberry Pi, [connect it now](#a-touchscreen-on-the-raspberry-pi).
3. Power on the Raspberry Pi and **wait two minutes**. The first start takes longer than later ones.
4. On your computer, open **`http://printer.local`** in a browser. If you chose another name in
   Imager, use that instead of `printer`.

**You should now see:** Mainsail, with the printer's temperatures. The printer's own screen works
again too, and after a few seconds it asks **"Set up this printer"**.

You can run the printer from any of these:

| Where | What it's for |
|---|---|
| **Dockside**, at `http://printer.local/dockside/` | Everyday use: tools, filament, prints, and setup, with large buttons made for a touchscreen |
| **Mainsail**, at `http://printer.local` | Everything, including the configuration files and the console |
| The **printer's own screen** and knob | Setup, loading filament, and answering the printer's questions |

**There's no password.** Anybody in your home network can run the printer, in Mainsail and at
`/dockside/`. Never make it reachable from the internet.

- *The browser can't find `http://printer.local`:* wait another two minutes, and make sure the
  computer is on the same network. Android phones often can't open `.local` addresses. Use a
  computer, or find the Raspberry Pi in your router's list of devices and enter `http://`
  followed by its IP address.
- *The router doesn't list it after five minutes.* Check the Wi-Fi settings and try a network
  cable first. **Writing the card again erases it.** Only do that for a fresh setup with nothing
  to keep, or after backing up the card.
- *Mainsail opens but can't connect to the printer:* check that the printer is on and that the USB
  cable is plugged in at both ends. Then press **FIRMWARE RESTART** in Mainsail. If that doesn't help,
  repeat step 3.

### A touchscreen on the Raspberry Pi

A Raspberry Pi Touch Display 2 (7 inch) shows Dockside with nothing to install, if you made the card
from the release. On a MainsailOS that you had already, type `~/klipper/coreone/install.sh --check`
after connecting the display, and then the command that it shows.

1. Switch off the Raspberry Pi and unplug it.
2. Connect the display as its leaflet shows: the flat cable to a `DISP` connector, and the two power
   wires to 5V and GND.
3. Power on the Raspberry Pi.

**You should now see:** Dockside on the display shortly after the start. If the picture is upside
down, [turn it](INSTALL_SSH.md#the-display).

<!-- picture: Dockside on the display, beside the printer -->

## 5. Set it up

The printer asks its way through the setup. Answer on the printer's screen, in Dockside, or in
Mainsail. The question is the same everywhere:

| On the printer's screen | In Dockside |
|---|---|
| <img src="pictures/screen-setup.png" alt="Set up this printer, on the printer's screen" width="380"> | <img src="https://raw.githubusercontent.com/hyiger/dockside/main/docs/tutorial/setup-offer.png" alt="Set up this printer, in Dockside" width="460"> |

On the printer's screen, turn the knob to choose a button and press it to confirm.

> **Stay at the printer from here on, with the reset button within reach.** The reset button is the
> small one beside the knob. If the head goes somewhere it shouldn't, press it. That should stop the
> printer at once, but it hasn't been confirmed with Klipper on the printer yet. If it doesn't stop,
> switch the printer off. To connect again, press **FIRMWARE RESTART** in Mainsail.

Klipper restarts several times during the setup to save what it measured. For a few seconds the
screens say that the printer isn't ready. Just wait. The setup continues by itself.

Press **Start** to begin. The other buttons:

- **Calibration only** skips the self-test and the check for optional parts.
- **Not now** closes the question. It comes back at the next start, until the docks are calibrated.
- **Don't ask again** closes it for good.

To open the setup yourself at any time, type `SETUP_PRINTER` in Mainsail's console.

### The self-test

<img src="pictures/screen-selftest.png" alt="Self-test: no problems found" width="380">

This takes about a minute. Nothing moves or heats up. The printer checks its boards, temperature
sensors, load cell, filament sensors, and fans. Each fan runs at full speed for a few seconds, so
expect some noise.

**You should now see:** **"Self-test: no problems found"**. Press **Continue**.

- **Test the heaters** checks the bed: it heats at full power for one minute. Clear the bed first. A
  bed that's already warm has to cool first, which can take 15 minutes. The nozzle test is skipped
  because the head is empty.
- **Run again** repeats the self-test.
- *A check failed:* the screen says which one, and the console has the details. There's no
  **Continue** then. Don't print with a heater or fan that failed. Ask in the
  [issues](https://github.com/hyiger/coreone-indx-klipper/issues), and include what the console
  shows.

### Optional parts

<img src="pictures/screen-parts.png" alt="Optional parts" width="380">

The printer checks for a **tool offset sensor** and a **filter fan**. Press **Enable filter**
if it found the fan. You may see **Restart** already. Finish the sensor steps before pressing it.

- **No sensor found** — Calibration will measure nozzle height only.
- **Sensor already enabled** — No further sensor setup is needed.
- **Sensor found** — If **Enable sensor** is already visible, go straight to step 3 below.
  Otherwise, follow all three steps.

1. Open **Machine** in Mainsail. Upload the Prusa `.bbf` your printer last ran
   (from [What you need](#what-you-need)) to the configuration files.
2. Press **Find file**. This extracts the sensor firmware from the matching file.
   Wait for **Enable sensor** to appear.
3. Press **Enable sensor**. Check that the printer says **Tool offset sensor: enabled.**

Press **Restart** once the parts you want are enabled, or **Continue** if nothing changed.
After a restart, check the list of enabled parts when setup returns. Press **Calibrate**.

### The calibration

<img src="pictures/screen-calibrate.png" alt="Step 2 of 9: Docks" width="380">

There are nine steps. Each one says what will happen and waits for you to press **Start**. On the
first printer they took about an hour and a half, with eight tools.

| | Step | What happens | About |
|---|---|---|---|
| 1 | Homing | The head moves to the back left corner, and you confirm that it's there. Then it taps the frame lightly many times to measure the corner. If the bed is close to the docks, press **Lower bed 20 mm** first | 15 min |
| 2 | Docks | You tighten the silver screw on every dock. Then you push the head into each dock by hand, and the printer measures it. At the end you loosen every screw by exactly one turn | 20 min |
| 3 | Tool change | The head picks up the first tool and puts it back while you watch. Then it does the same with the others | 2 min |
| 4 | Bed height | A nozzle touches the print sheet. The sheet must be clear | 1 min |
| 5 | Filament sensors | Nothing moves. You say whether all tools are empty or all are loaded. After step 1 they're all empty | 1 min |
| 6 | Waste bin | The head touches the bin from three sides with a cold nozzle. You say which bin you have | 2 min |
| 7 | Bed heater | Nothing moves. The bed heats up and cycles around 60 °C. It's hot afterward | 13 min |
| 8 | Nozzle offsets | Each nozzle touches the print sheet, and the tool offset sensor if there is one. The nozzles must be clean | 15 min |
| 9 | Vibrations | The head shakes left and right, then front to back. It's loud. Remove anything loose from the printer | 10 min |

In step 2, the motors switch off for each dock and the printer asks you to push the head in:

<img src="pictures/screen-dock.png" alt="Push the head into dock 7" width="380">

Let go of the head before you press **Measure**, because the motors start right away.

**You should now see:** **"The printer is calibrated"**.

- **Skip** leaves out a step. **Stop** ends the calibration, and the printer remembers where it was.
  Type `CALIBRATE_PRINTER` in Mainsail's console to go on. There, **One step** runs a single step
  again, and **Start over** begins from the first one.
- *You stopped while a dock was being measured:* the motors are off. Push the head to the middle of
  the bed by hand, then press **It's in the middle**.
- *"That didn't work":* the console says why. Fix that, then press **Try again**. On the first
  printer, homing failed once this way and worked on the second try.

## 6. Set up PrusaSlicer

Prusa's printer profile only works with Prusa's firmware. **Don't print a file that was sliced for
Prusa's firmware.**

1. **Get the printer profile for Klipper**, once. For Prusa's 0.4 mm high-flow nozzles,
   [import the ready-made file](../slicer/README.md#the-ready-made-file). For other nozzles,
   [change Prusa's profile by hand](../slicer/README.md#by-hand-in-prusaslicer).
2. **Connect PrusaSlicer to the printer.** On the **Plater** tab, click the gear next to the printer's
   name and choose **Add physical printer**. Then set:
   - the profile from step 1, with **(Klipper)** at the end of its name
   - **Host Type**: **Klipper (via Moonraker)**
   - **Hostname, IP or URL**: `printer.local`
3. Press **Test**, then **OK**.

**You should now see:** "Connection to Moonraker works correctly." After you slice a model, a button
next to **Export G-code** sends it to the printer.

The [wiki](https://github.com/hyiger/coreone-indx-klipper/wiki/Interfacing-PrusaSlicer-with-Klipper)
has more. Only its part about the Core One with INDX applies to this printer.

## 7. Your first print

1. **Load filament.** Push it into an empty tool until it stops. The printer notices and asks what it
   is.

   <img src="pictures/screen-offer.png" alt="Filament in tool 1: choose the material" width="380">

   Choose the material and follow the questions. At the end the printer asks whether filament came
   out of the nozzle. Answer **Yes** only if you saw it. If nothing came out, push the filament in
   further and press **Feed again**.
2. **Slice something small** in PLA that uses one tool, and send it. The prints that
   this guide is based on were in PLA.
3. **Watch the whole print.** Also watch the first tool change of your first print with two tools.

[Dockside's tutorial](https://github.com/hyiger/dockside/blob/main/docs/TUTORIAL.md) shows everyday
use: changing filament, starting prints, and what to do when the printer stops.

**Optional extras:** choose your own spools from Filament DB when you load, or scan them with an NFC
reader. See [Your filaments and spools](FILAMENTS.md).

## Updating

The system on the Raspberry Pi and the firmware on the printer must always come from the same
release. Update both when nothing is printing.

1. Download the `.bbf` of the new release.
2. Open a [command window](INSTALL_SSH.md#opening-a-command-window) to the Raspberry Pi and type this,
   with the version you downloaded, for example `v0.13.0-indx.2`:

       ~/klipper/coreone/install.sh --version <version>

   It updates Klipper and Dockside, and Filament DB if you have it. If the part that runs the display
   or Filament DB has changed, it asks for the password of your Raspberry Pi account. Nothing appears
   while you type a password. The check at the end says that the printer's firmware is another
   version, or that it "does not fit this Klipper". That's expected until you've done step 3.
3. Flash the new `.bbf` as in [step 3 of the installation](#3-put-the-firmware-on-the-printer).
4. If Mainsail says that Klipper isn't ready, press **FIRMWARE RESTART**.

**You should now see:** `~/klipper/coreone/install.sh --check` ends with "Everything that was looked
at is right."

- *It ends with "Done" but without a check:* your installer was an older one that updates only
  Klipper. Type the same command again.
- *The update was interrupted.* If the installer says **KLIPPER STAYS OFF**, leave Klipper
  stopped, keep the Pi on and follow the recovery command it prints. If the checkout is intact,
  repeat the original update command.
- *The installer is missing or incomplete after a power cut.* If the marker
  `~/klipper/.git/coreone-checkout` exists, use the saved installer with the **same release tag**
  you chose in step 2. Replace `<version>` with that tag.

      bash ~/klipper/.git/coreone-install.sh --version <version>

  If either the marker or the saved script is missing, or recovery fails, keep Klipper stopped and
  [ask for help](#when-something-doesnt-work). After recovery, finish steps 3 and 4 and
  run `~/klipper/coreone/install.sh --check` to confirm that the versions match.
- **Don't update Klipper from Mainsail's update page.** It shows Klipper as up to date on purpose.
  "Hard recovery" there would install the official Klipper, which doesn't know INDX.
- Mainsail shows another version number for Klipper, such as `v0.0.0-7449`. The right one is in the
  first lines of `install.sh --check`.

## Going back to Prusa's firmware

**Nobody has tried this return path from the INDX BBF yet.** That BBF keeps Prusa's
bootloader and leaves the head and extension board on stock firmware. If the bootloader
was replaced, stop and check the [installed layout](OWNERS_GUIDE.md#4-return-to-stock-prusa-firmware).

1. Put Prusa's `.bbf` for the Core One **INDX** on the USB stick, as the only `.bbf` there.
2. Plug the stick into the printer and press the reset button. The printer should offer the file.
   Choose **FLASH**. If it doesn't offer it, press reset again, and press the knob once when the logo
   appears.
3. Unplug the Raspberry Pi.

The appendix stays broken. Prusa's firmware runs without it.

## When something doesn't work

| What you see | What to do |
|---|---|
| The browser can't find `http://printer.local` | See the notes at the end of [step 4](#4-connect-the-raspberry-pi) |
| Mainsail can't connect to the printer | Check that the printer is on and the USB cable is plugged in at both ends. Press **FIRMWARE RESTART**. If that doesn't help, repeat step 3 |
| Mainsail shows a red error after a start | Read it. It names the line of the configuration that Klipper doesn't accept |
| The printer "isn't ready" during the setup | Klipper is saving a measurement. Wait a few seconds, and the setup comes back |
| The setup or calibration is gone from the screen | Type `SETUP_PRINTER` or `CALIBRATE_PRINTER` in Mainsail's console. It continues where it was |
| "That didn't work" | Read the console, fix what it says, and press **Try again**. **Stop** is always safe |
| The head is somewhere it shouldn't be | Press the reset button. Push the head to the middle of the bed by hand, then home before anything else |
| "Tool 7's filament is stuck", or "Tool 7 isn't feeding" | See [when a print stops because of its filament](FILAMENTS.md#when-a-print-stops-because-of-its-filament) |
| You don't know what's wrong | [Check the installation](INSTALL_SSH.md#checking-the-installation). It says in plain words what isn't right |

For questions and problems, open an
[issue](https://github.com/hyiger/coreone-indx-klipper/issues), and include the lines from the check.
