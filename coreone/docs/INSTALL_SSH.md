# Over SSH: updates, the display, and other extras

The [installation guide](INSTALL.md) gets you to a first print without typing commands. This page has
what does need them: updating, turning the display's picture, using an SSD, and installing on a
MainsailOS you already have. You type each command into a **command window** that's connected to the
Raspberry Pi. That connection is called SSH.

## Opening a command window

You need the name and the account that you gave Raspberry Pi Imager in step 2 of the guide. This page
uses `printer` as the name and `anna` as the account. Use your own.

1. Open a command program on your computer:
   - *Windows:* open the Start menu, type `PowerShell`, and open **Windows PowerShell**.
   - *Mac:* open **Terminal**, in Applications > Utilities.
2. Type this and press Enter:

       ssh anna@printer.local

3. The first time, it asks `Are you sure you want to continue connecting (yes/no/[fingerprint])?`.
   Type `yes` and press Enter.
4. Type the password of the account and press Enter. **Nothing appears while you type it.** That's
   normal.

**You should now see:** a line such as `anna@printer:~ $`. Commands you type there run on the Raspberry
Pi. Type `exit` to close the connection.

- *"Could not resolve hostname"* — Use the Pi's IP address in place of `printer.local`.
  Step 4 of the guide explains how to find it.
- *"Connection refused"* — Wait for the Pi to finish starting. Check its IP address in the router
  and make sure you're connecting to the right Pi. If you have a local console, check whether
  [SSH is enabled](https://www.raspberrypi.com/documentation/computers/remote-access.html#ssh).
  **Rewriting the card erases it.** Reserve that for a fresh installation with nothing to
  keep, or back up the existing card first.
- *"Permission denied":* the account or password isn't the one you gave Imager.

Commands that start with `sudo` may ask for the same password again.

## Checking the installation

    ~/klipper/coreone/install.sh --check

This looks at the Raspberry Pi, Klipper, the printer, Dockside, and the display. It changes nothing. A
line that starts with `PROBLEM` says what's wrong, and the lines below it say what to do. For example:

    OK       Klipper for the Core One with INDX is installed: v0.13.0-indx.2
    OK       Moonraker answers
    PROBLEM  the printer's firmware (v0.13.0-indx.1) is another version than Klipper (v0.13.0-indx.2)
             Flash the firmware file of the version that is installed here: v0.13.0-indx.2
             Until then the printer may do things differently from what this Klipper expects
    OK       Dockside opens in a browser: http://printer.local/dockside/

When you ask for help in the [issues](https://github.com/hyiger/coreone-indx-klipper/issues), include
these lines. Everybody can read them there, so leave out the one with the addresses.

## Updating

As the guide says under [Updating](INSTALL.md#updating):

    ~/klipper/coreone/install.sh --version <version>

Then flash the firmware file of the same release
([step 3 of the guide](INSTALL.md#3-put-the-firmware-on-the-printer)).

The script updates Klipper and Dockside, restarts the display if there is one, and ends with the check
above.

- **It won't run during a print**, including a paused one or one that a host such as OctoPrint sends.
  The `--unchecked` option doesn't change that. It's only for when the script can't tell whether a print
  is running.
- *It says that a print is paused, but there is none:* type `CANCEL_PRINT` or `CLEAR_PAUSE` in
  Mainsail's console.
- *It ends without the check:* the script on your Raspberry Pi is from before 2026-12-20 and updated only
  Klipper. Type the same command again.

## The display

The image shows Dockside on a display that's connected to the Raspberry Pi (step 4 of the guide). You can
change two things:

- **Turn the picture** if it's upside down or on its side. Touch turns with it. The first printer needed
  270:

      sudo ~/dockside/pi/install.sh --turn 270

  The options are 0, 90, 180, and 270.
- **Make it view-only**, so that its buttons can't move, heat, or stop anything:

      sudo ~/dockside/pi/install.sh --look-only

  To undo that, use `--control` instead of `--look-only`.

[Dockside's own page](https://github.com/hyiger/dockside/blob/main/pi/README.md) has more.

<a id="installing-on-a-mainsailos-that-you-have-already"></a>

## Installing on an existing MainsailOS system

Back up your configuration first. If the installer recognizes an existing INDX `printer.cfg`,
it normally leaves that file in place without making a copy. To update an existing INDX
installation, see [Updating](INSTALL.md#updating).

### First installation on a Pi without an INDX configuration

**Nobody has done this on a Raspberry Pi yet.** The script has only run in a container.

Use a Raspberry Pi with MainsailOS 3 (64-bit) and nothing else that you need. The script replaces its
Klipper. If there's a `printer.cfg`, it's kept under another name. If you have a touchscreen for the
Raspberry Pi, connect it first, with the Raspberry Pi switched off.

When the installer replaces an existing file, it saves the old one as
`printer-before-indx-YYYYMMDD_HHMMSS.cfg`. Run these commands on the Pi.

    curl -fLO https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/install.sh
    bash install.sh

This installs Klipper from the newest release, Dockside for the browser, and Dockside on the display if one
is connected. It asks for your password when it needs to change something outside your home directory.
When it says "Done", do [step 1](INSTALL.md#1-prepare-the-printer) of the guide, and go on with
[step 3](INSTALL.md#3-put-the-firmware-on-the-printer), using the firmware file of the **same release**. The
script shows the address of that release. [coreone/config/README.md](../config/README.md#setting-it-up)
describes what the script does and its options.

### `main` instead of a release

**This is for people who know Klipper.** `main` changes every day, and there's no firmware file of it to
download. The Raspberry Pi can build one.

1. Write a card with plain [MainsailOS](https://docs.mainsail.xyz/mainsailos) (64-bit, version 3), start
   the Raspberry Pi from it, and type:

       curl -fLO https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/install.sh
       bash install.sh --version main

2. Build the firmware file on the Raspberry Pi:

       sudo apt install python3-ecdsa gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi
       ~/klipper/coreone/build-release.sh

   This takes a minute or two. The last line says where the `.bbf` file is, in
   `~/klipper/coreone/out/release/`. The script stops if the compiler is the wrong version. MainsailOS 3
   has the right one.
3. Copy the file to your computer. Type this in a command window **on your computer**, not the one that's
   connected to the Raspberry Pi:

       scp "anna@printer.local:klipper/coreone/out/release/*.bbf" .

4. Continue with steps 1 and 3 of the guide, using this file.

After each update with `install.sh --version main`, build and flash the file again. The two belong
together. (So far only step 2 has been tried, in a Debian 13 container on 2026-12-25.)

## An SSD instead of a card

A Raspberry Pi 5 can run from an NVMe SSD on an M.2 adapter ("M.2 HAT"). It's faster than a card and lasts
longer. The first printer runs this way, with a Samsung 970 EVO (1 TB, 2280) on a Geekworm X1001 adapter. A
Raspberry Pi 4 doesn't have the connector for it.

**What you need in addition:** an M.2 adapter for the Raspberry Pi 5 with its flat cable, and an NVMe SSD
(M.2, "M key") in a length that fits the adapter. Raspberry Pi's own adapter takes the short ones. Use
Raspberry Pi's 27 W power supply.

**1. Write the system to the SSD**, with the same manifest and answers as for
[the card](INSTALL.md#2-make-the-card-for-the-raspberry-pi):

- *With a USB adapter for M.2 NVMe SSDs:* connect the SSD to your computer and write it with Imager,
  choosing the SSD as the storage.
- *Without one:* mount the SSD on the Raspberry Pi first. Write a card with plain Raspberry Pi OS (with
  desktop) and start from it, with a screen, keyboard, and mouse connected. Run Imager there with the
  manifest, and choose the SSD as the storage.

**2. Mount the SSD.** Unplug the Raspberry Pi. Connect the flat cable to the PCIe connector and the adapter,
close both latches, and screw the SSD down.

**3. Start from it.** Take the card out. A Raspberry Pi 5 without a card starts from the SSD by itself. The
first printer needed no other change. At its first start, the system expands to fill the whole SSD.

- *It doesn't start:* the Raspberry Pi's boot software may be too old. Start from a card with Raspberry Pi
  OS, run `sudo rpi-eeprom-update -a`, restart, and try again without the card.
- *The adapter isn't found:* adapters that follow Raspberry Pi's "HAT+" standard are found automatically.
  Others may need a line in `config.txt` on the SSD's first partition. See the adapter's instructions.
- *You want to leave a card in:* run `sudo raspi-config` and choose **Advanced Options** > **Boot Order** >
  **NVMe/USB boot**.

**Don't switch the connector to "Gen 3".** It's faster, but Raspberry Pi says that the Raspberry Pi 5 isn't
certified for it and that connections might be unstable. A printer doesn't need the speed.

Raspberry Pi's page about its adapter: [M.2 HAT+](https://www.raspberrypi.com/documentation/accessories/m2-hat-plus.html).

<!-- picture: a Raspberry Pi 5 with the M.2 adapter and SSD fitted, the flat cable visible -->

**Not tried yet** with an image of this project: writing the SSD through a USB adapter, writing it from
Imager on the Raspberry Pi itself, which adapters need a line in `config.txt`, and which SSD lengths
Raspberry Pi's own adapter takes.
