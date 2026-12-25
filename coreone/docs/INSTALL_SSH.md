# Over SSH: updates, the display, and other things

The [install guide](INSTALL.md) needs no commands up to the first print. What is on this page does:
an update, turning the picture of the display, the SSD, and installing on a MainsailOS that you
have already. Each command is typed into a **command window** that is connected to the Raspberry
Pi: that is what SSH is.

## Opening a command window

You need the name of the Raspberry Pi and the account you gave Imager (in step 2 of the guide).
This page uses `printer` as the name and `anna` as the account: use your own.

1. Open the program for commands:
   - *Windows:* the Start menu, type `PowerShell`, open **Windows PowerShell**.
   - *Mac:* **Terminal**, in Applications, Utilities.
2. Type this and press Enter:

       ssh anna@printer.local

3. The first time it asks `Are you sure you want to continue connecting (yes/no/[fingerprint])?`.
   Type `yes` and press Enter.
4. It asks for the password of the account. Type it and press Enter. **Nothing appears while you
   type it**: no dots, no stars. That is how it should be.

**You should now see:** a line such as `anna@printer:~ $`. Commands typed there run on the
Raspberry Pi. `exit` closes the connection.

- *"Could not resolve hostname":* the name is not found in your network. Use the number address
  of the Raspberry Pi from your router's page instead of `printer.local`, as in step 4 of the
  guide: `ssh anna@` and that number.
- *"Connection refused":* SSH is off on this Raspberry Pi. Write the card again, with SSH
  switched on in Imager's questions.
- *"Permission denied":* the account or the password is not the one you gave Imager.

Commands that begin with `sudo` ask for the password of the account once more, in the same way.

## Checking the installation

    ~/klipper/coreone/install.sh --check

It looks at the Raspberry Pi, Klipper, the printer, Dockside and the display, changes nothing, and
says for each thing whether it is right. A line that begins with `PROBLEM` says what is wrong, and
the lines under it what to do. For example:

    OK       Klipper for the Core One with INDX is installed: v0.13.0-indx.1
    OK       Moonraker answers
    PROBLEM  the printer's firmware (v0.13.0-indx.0-0-g1a2b3c4) is another version than Klipper (v0.13.0-indx.1-0-g5d6e7f8)
             Flash the firmware file of the version that is installed here: v0.13.0-indx.1
             Until then the printer may do things differently from what this Klipper expects
    OK       Dockside opens in a browser: http://printer.local/dockside/

When you ask for help in the [issues](https://github.com/hyiger/coreone-indx-klipper/issues),
copy these lines into your question.

## Updating

As the guide's [Updating](INSTALL.md#updating) says:

    ~/klipper/coreone/install.sh --version <version>

and then the firmware file of that release with the USB stick
([step 3 of the guide](INSTALL.md#3-put-the-firmware-on-the-printer)). The script updates Klipper and
Dockside, restarts the display if there is one, and ends with the check above. It stops, and
does not touch the Klipper that runs, while a print runs or is paused, also one that a host such
as OctoPrint streams. `--unchecked` does not change that: it is for when nothing says whether a
print runs. If Klipper is paused without a print, `CANCEL_PRINT` or `CLEAR_PAUSE` in the console
ends that first.

The script that runs is the one on the Raspberry Pi. Once it has fetched the new version, it
hands over to that version's script, which knows what the new version needs. A script from
before 2026-12-20 can not do that: it updates Klipper only and ends without the check. Then type
the same command once more.

## The display

The image shows Dockside on a display that is connected to the Raspberry Pi (step 4 of the guide).
Two things are changed with a command:

- **The picture is upside down**, or on its side: turn it, and the touch with it. On the first
  printer the display was mounted so that it needed 270:

      sudo ~/dockside/pi/install.sh --turn 270

  The numbers are 0, 90, 180 and 270. Try another one if the picture is not right yet.
- **A screen that only shows the printer**, whose buttons can not move, heat or stop anything:

      sudo ~/dockside/pi/install.sh --look-only

  `--control` makes it act again.

Without a display the Raspberry Pi starts as before. Dockside's
[own page](https://github.com/hyiger/dockside/blob/main/pi/README.md) has the rest.

## Installing on a MainsailOS that you have already

On a Raspberry Pi with MainsailOS and nothing else of value on it (it replaces the Klipper there,
and keeps a `printer.cfg` that is there under another name):

    curl -fLO https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/install.sh
    bash install.sh

It installs the Klipper of the newest release (while there is none, the newest version of
`main`), Dockside for a browser and, when a display is
connected, on the display. It asks for the password of the account where it has to change
something outside your home directory. Then go on with step 3 of the guide (the firmware file of
the **same release**). [coreone/config/README.md](../config/README.md#setting-it-up) describes
what it does and its options.

### While there is no release

There is no firmware file to download then, and the script installs the newest version of `main`.
The Raspberry Pi can make the file that fits it. This is for people who know Klipper: `main`
changes every day, and the firmware file that it makes has not run on a printer yet (the first one
runs a build of 2026-12-12).

1. Make a card with plain [MainsailOS](https://docs.mainsail.xyz/mainsailos) for a Raspberry Pi (64
   bit, version 3), start the Raspberry Pi with it, and run the two commands above on it.
2. Make the firmware file, on the Raspberry Pi:

       sudo apt install python3-ecdsa gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi
       ~/klipper/coreone/build-release.sh

   Its last line says where the file is: `~/klipper/coreone/out/release/`, with a name that ends in
   `.bbf`. It takes a minute or two. The script stops if the compiler is not the version that it
   wants; the one of Debian 13, which MainsailOS 3 has, is the right one.
3. Copy it to your computer, in a command window **of the computer** (not the one on the
   Raspberry Pi):

       scp "anna@printer.local:klipper/coreone/out/release/*.bbf" .

4. Go on with steps 1 and 3 of the guide, with this file.

After an update with `install.sh --version main`, make the file again and flash it: the two belong
together. (Tried so far: step 2, in a container with Debian 13 on 2026-12-25.)

## An SSD instead of a card

A Raspberry Pi 5 has a connector for PCIe, and with an M.2 adapter on it ("M.2 HAT") it runs from
an NVMe SSD. That is faster than a card and wears far less. The first printer runs this way: a
Samsung 970 EVO (1 TB, 2280) on a Geekworm X1001 adapter. A Raspberry Pi 4 has no such connector.

**What you need more:** an M.2 adapter for the Raspberry Pi 5 with its flat cable, an NVMe SSD
(M.2, "M key"; a length that fits the adapter: Raspberry Pi's own takes the short ones, the
Geekworm X1001 of the first printer takes a 2280), and a power supply that is made for the Raspberry Pi 5. Raspberry Pi's own 27 W supply is
the safe choice.

**Getting the system onto the SSD.** Either way the SSD ends up as the card does in
[step 2 of the guide](INSTALL.md#2-make-the-card-for-the-raspberry-pi): same
manifest, same questions of Imager.

- *With a USB adapter for M.2 NVMe SSDs:* put the SSD into the adapter, plug it into your
  computer, and write it with Imager exactly as you would the card, choosing the SSD as the
  storage. Then fit it to the Raspberry Pi.
- *Without one:* fit the SSD to the Raspberry Pi first. Write a card with plain Raspberry Pi OS
  (with desktop), start the Raspberry Pi from it with a screen, keyboard and mouse, and run Imager
  there with the manifest of the release, choosing the SSD as the storage. Then switch off and
  take the card out.

**Fitting it.** With the Raspberry Pi switched off and without power: the flat cable into the
PCIe connector of the Raspberry Pi and into the adapter, both latches closed, the SSD screwed
down on the adapter.

**Starting from it.** Take the card out. A Raspberry Pi 5 without a card starts from the SSD by
itself. On the first printer nothing had to be changed for it: no line in `config.txt`, the order
of starting as the Raspberry Pi came with, and its start-up program of June 2025.

- An adapter that follows Raspberry Pi's "HAT+" standard is found by itself. One that does not
  may need a line in `config.txt` on the SSD's first partition: its maker's instructions say
  which.
- If it does not start, the Raspberry Pi's own start-up program may be too old. Start once from a
  card with Raspberry Pi OS, run `sudo rpi-eeprom-update -a`, restart, and try again without the
  card.
- If you want to leave a card in: `sudo raspi-config`, Advanced Options, Boot Order, "NVMe/USB
  boot" puts the SSD first.

**Leave the speed of the connector as it is.** It can be set to "Gen 3", which is faster.
Raspberry Pi says of it that the Raspberry Pi 5 is not certified for that speed and that such
connections might be unstable. A printer has no use for the difference.

At its first start the system spreads itself over the whole SSD, as it does on a card.

More about the adapter, from Raspberry Pi:
[M.2 HAT+](https://www.raspberrypi.com/documentation/accessories/m2-hat-plus.html).

<!-- picture: a Raspberry Pi 5 with the M.2 adapter and SSD fitted, the flat cable visible -->

**Not tried yet** with an image of this project (the first printer's SSD was set up before there
was one): writing the SSD through a USB adapter, and writing it from Imager on the Raspberry Pi
itself with the manifest; which adapters need a line in `config.txt`, and which; the lengths of
SSD that Raspberry Pi's own adapter takes.
