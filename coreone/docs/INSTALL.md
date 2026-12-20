# Installing Klipper on a Core One with INDX

> **Draft.** These steps are written from how the first printer was set up. On that printer the
> self-test, the heater test and all nine steps of the calibration have run from the printer's own
> screen (2026-12-18). Nobody has yet followed this page from Prusa's firmware to a first print
> with nothing else to go by. The places that still have to be tried are listed
> [at the end](#before-this-page-is-final). Until that list is empty, this is for people who can
> help themselves when a step does not go as written.

Klipper replaces the firmware of the printer's main board and moves the thinking to a Raspberry Pi
beside it. You operate the printer from a browser, on a computer, tablet or phone in your home
network. The printer's own screen and knob keep working for the questions of the setup.

**You can go back.** Prusa's firmware is put back with the same USB stick
([Going back](#going-back-to-prusas-firmware)). One step can not be undone: breaking the
"appendix" of the main board, which Prusa requires for any firmware that is not theirs.

## What you need

- A **Prusa Core One with INDX**, working on Prusa's firmware, with its main board at revision
  (BOM id) 37 or above.
- A **Raspberry Pi 4 or 5** with its power supply, and an SD card of 16 GB or more. A Raspberry
  Pi 5 can run from an SSD instead: see [an SSD instead of a card](#an-ssd-instead-of-a-card).
- A **USB cable** from the Raspberry Pi to the printer, as short as it can be. One print on the
  first printer stopped when a cable of 3 m lost its connection.
- The **USB stick** that came with the printer, or any stick formatted as FAT32.
- A computer with [Raspberry Pi Imager](https://www.raspberrypi.com/software/), version 2.
- From the [release](https://github.com/hyiger/coreone-indx-klipper/releases) that you install,
  two files **of the same release**:
  - `coreone-indx-klipper-<version>.bbf`, the firmware for the printer,
  - `coreone-indx-klipper-<version>.rpi-imager-manifest`, which tells Imager where the system for
    the Raspberry Pi is.
- From Prusa, the firmware file (`.bbf`) **of the version that your printer runs now**. Only a
  printer with the tool offset sensor needs it, later in the setup. Look the version up in the
  printer's menu before you start, and keep the file.

<!-- picture: the parts laid out: Raspberry Pi, card, cable, stick -->

## 1. Prepare the printer, on Prusa's firmware

1. **Put the tool away.** The calibration begins with an empty head and every nozzle in its dock.
2. **Unload the filament** from every tool, and clear the bed.
3. **Break the appendix** of the main board, as
   [Prusa's guide](https://help.prusa3d.com/article/zoiw36imrs-flashing-custom-firmware)
   describes it. This is permanent. Prusa's firmware still runs afterwards.

<!-- picture: where the appendix is on the board -->

## 2. Make the card for the Raspberry Pi

1. Install Raspberry Pi Imager 2 and double-click the `.rpi-imager-manifest` file. Imager opens
   with "Core One with INDX, Klipper" as the system. (Or in Imager: App Options, Content
   Repository, Use custom file.)
2. Choose your Raspberry Pi and the card.
3. Imager asks for a **name** for the Raspberry Pi, an **account** with a password, and your
   **Wi-Fi**. Write the name down: it becomes the address of the printer. This page uses
   `printer` as the name.
4. Write the card, put it into the Raspberry Pi, and do not power it yet.

The system is [MainsailOS](https://docs.mainsail.xyz/mainsailos) with this Klipper already in it.
It contains nothing of another printer or person: every release is checked for that when it is
built.

### An SSD instead of a card

A Raspberry Pi 5 has a connector for PCIe, and with an M.2 adapter on it ("M.2 HAT") it runs from
an NVMe SSD. That is faster than a card and wears far less. The first printer runs this way: a
Samsung 970 EVO (1 TB, 2280) on a Geekworm X1001 adapter. A Raspberry Pi 4 has no such connector.

**What you need more:** an M.2 adapter for the Raspberry Pi 5 with its flat cable, an NVMe SSD
(M.2, "M key"; a length that fits the adapter: Raspberry Pi's own takes the short ones, the
Geekworm X1001 of the first printer takes a 2280), and a power supply that is made for the Raspberry Pi 5. Raspberry Pi's own 27 W supply is
the safe choice.

**Getting the system onto the SSD.** Either way the SSD ends up as the card does in step 2: same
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

## 3. Put the firmware on the printer

1. Copy `coreone-indx-klipper-<version>.bbf` onto the USB stick, as the only `.bbf` on it.
   (On a Mac, delete the file beginning with `._` that appears beside it.)
2. Put the stick into the printer and flash the file from the printer's own menu, as you would a
   firmware of Prusa's.
3. When it is done, the printer's screen shows Klipper's status screen instead of Prusa's. The
   knob still works: the questions of the setup can be answered with it.

**Flash only this file.** The extension board, the head and the tool offset sensor keep the
firmware that Prusa's firmware gave them; Klipper works with it.

<!-- picture: the printer's screen while flashing, and Klipper's status screen -->

## 4. Connect and open the printer in a browser

1. Connect the Raspberry Pi to the printer with the USB cable, and power the Raspberry Pi.
2. Wait two minutes. The first start takes longer than later ones: the system gives itself the
   name and the account that you entered.
3. On a computer in the same network, open one of these:

| Address | What it is |
|---|---|
| `http://printer.local` | **Mainsail**: everything, including the configuration files and the console |
| `http://printer.local/dockside/` | **Dockside**: a page made for a touchscreen, with the setup, the tools and the prints |

Both show the same printer. Use whichever you like; the setup below works in both, and on the
printer's own screen.

<!-- picture: Mainsail and Dockside side by side -->

### A touchscreen on the Raspberry Pi

The image shows Dockside on a display that is connected to the Raspberry Pi itself, with nothing
to install. It is made for the Raspberry Pi Touch Display 2 (7 inch).

1. Switch the Raspberry Pi off and take its power away.
2. Connect the display as its leaflet shows: the flat cable to a `DISP` socket of the Raspberry
   Pi, the two power wires to 5V and GND.
3. Power the Raspberry Pi. Dockside comes up on the display when the system has started.

The screen may act on the printer, as the page in a browser may: its buttons move and heat, and
its STOP stops. If the picture is upside down, turn it, and the touch with it. Over SSH:

    sudo ~/dockside/pi/install.sh --turn 270

`--look-only` instead makes it a screen that only shows the printer. Without a display the
Raspberry Pi starts as before.

<!-- picture: Dockside on the display, beside the printer -->

### Your filaments from Filament DB (if you use it)

[Filament DB](https://github.com/hyiger/filament-db) keeps your filaments and spools. The image
has it ready on the Raspberry Pi, switched off: a printer without it works as before. It connects
to your own database (MongoDB Atlas) and answers on the Raspberry Pi only, not in the home
network. Moonraker gives your filaments and spools to the pages of the printer; Dockside
offers them in a later version.

To switch it on you need the **connection string** of your database, which starts with
`mongodb+srv://`. In Atlas, allow the address of your home network under **Network Access**,
if it is not allowed yet. Then over SSH, on the Raspberry Pi:

    ~/klipper/coreone/host/filament-db.sh on

It asks for the connection string, which you paste; it is not shown, and it is kept where only
your account can read it. The first start downloads Filament DB, about 70 MB.
`~/klipper/coreone/host/filament-db.sh state` says when it answers. `off` switches it off and keeps
the connection string, `forget` also deletes it, and `connect` takes another one.

**The filament your prints use** can be taken off your spools in Filament DB, if you switch it
on (it is off at first). At the end of each print, finished or cancelled, the printer records
it there: the grams each tool fed, on the spool that tool has. The grams come from what Klipper
counted that each tool fed, purges included, and the density of the filament in Filament DB. A
tool counts only when you picked its spool from Filament DB; one whose spool you changed during
the print is left out. Nothing is ever added to Filament DB but these records: no spools and no
filaments. You can delete a record in Filament DB, which puts its grams back. Weigh a spool now
and then to correct it. If Filament DB does not answer at the end of a print, or answers "not
now", the record waits and goes when it answers, on the spools it has then. While the record of
prints is switched off, nothing that waits is sent; switched on again within a week, it goes. A record goes only to the Filament DB that was connected
when its print started: connected to another one, it waits, and goes when you connect the first one again within the
week.

Who may switch it: whatever Moonraker lets control the printer, which by default is every
device in your home network, may also switch Filament DB on and off, give it a connection string
or delete that one, and switch the record of prints, through the bridge. That is the same trust as moving the printer. Dockside's
page that only looks (`/dockside/look`) does none of it, but that is the page's own rule, not the
printer's. The connection string is never given out again by the printer.

If Moonraker runs with `-v` (it then writes every request into `moonraker.log`, the file people
post when they ask for help), a connection string sent through it would be in that file.
Dockside does not send one then, and says so: give it over SSH with
`~/klipper/coreone/host/filament-db.sh connect`, which does not pass Moonraker.

On a Raspberry Pi that was not made from the image, install it once, then restart Moonraker
when the printer is idle:

    sudo ~/klipper/coreone/host/filament-db.sh install
    sudo systemctl restart moonraker

## 5. Set it up

Some seconds after its start, a printer that is not calibrated asks **"Set up this printer"**. If
the question is gone, type `SETUP_PRINTER` in Mainsail's console.

**Stay beside the printer from here on, with the reset button within reach.** That is the small
button beside the knob of the printer's screen: it stops the printer at once, whatever it is
doing. Afterwards Mainsail says that the printer has lost its connection, and **Firmware
restart** brings it back. The software has run on one printer. If the head goes somewhere it
should not, press it.

**Klipper restarts several times during the setup**, to save what it has measured. For some
seconds the printer's screen, Mainsail and Dockside then say that the printer is not ready. Wait:
the setup comes back by itself and goes on. Press nothing meanwhile.

The setup asks before each part. **Not now** puts it off; `SETUP_PRINTER` in Mainsail's console
brings it back.

### The self-test

It takes about a minute. Nothing moves and nothing heats. The printer checks that its boards
answer, that the temperature sensors read something sensible, that the load cell is quiet, that
the filament sensors answer, and that every fan gets up to speed. Each fan runs at full speed for
a few seconds, so expect some noise. At the end it says **"Self-test: no problems found"** or
which checks failed.

From the result, **Test the heaters** tests the bed and the nozzle. Take everything off the bed
first. The bed heats at full power for one minute; a bed that is warm already is left to cool
first, which can take a quarter of an hour. The nozzle of the tool in the head goes up to 280 °C
for a moment, and filament in it oozes out. On the first printer the nozzle took 13 seconds to get
there.

A check that fails says what it found, and the console has the details. Do not go on to print
with a heater or a fan that failed.

### The parts that not every printer has

The printer looks for the **tool offset sensor** and for the **fan of the advanced filtration**,
and shows a button for each one it found. Press it to switch the part on.

The tool offset sensor needs one file out of Prusa's firmware. If the printer asks for it:

1. In Mainsail, open **Machine** and upload the `.bbf` of the Prusa firmware that your printer ran
   (the one you kept in "What you need").
2. Press **Find file** in the setup.

The printer only accepts the file of the version that it really ran. If it says the file is
another version, download the right one from Prusa and upload that.

Then press **Restart**. Klipper restarts, and the setup comes back by itself.

### The calibration

Nine steps. Each one says what it will do and waits until you press **Start**. **Skip** leaves a
step out, and **Stop** ends the calibration; the printer remembers where it was, and
`CALIBRATE_PRINTER` goes on there next time. If you stop while a dock is being measured, the
motors are off and the printer says so: then push the head out of the docks to the middle of the
bed by hand before anything else.

On the first printer, with eight tools, the nine steps took about an hour and a half, with the
owner's pauses between them. The times below are from that run.

| | Step | What happens | About |
|---|---|---|---|
| 1 | Homing | The head homes to the back left corner, and the printer asks whether it is there. Then it taps the frame lightly many times, one motor at a time, to measure the corner precisely | 15 min |
| 2 | Docks | First you tighten the silver screw of every dock. For each dock the motors switch off, you push the head into the dock by hand and let go, and it is measured. At the end you loosen every silver screw by exactly one turn | 20 min |
| 3 | Tool change | The head picks up the first tool and puts it back while you watch; then every other tool | 2 min |
| 4 | Bed height | A nozzle touches the sheet. The sheet must be on the bed, with nothing on it | 1 min |
| 5 | Filament sensors | Nothing moves. You say whether every tool is empty or every tool is loaded | 1 min |
| 6 | Waste bin | With a cold nozzle the head feels the wall of the bin from three sides. You say which bin is fitted | 2 min |
| 7 | Bed heater | Nothing moves. The bed heats to 60 °C and swings above and below it. The bed is hot afterwards | 13 min |
| 8 | Nozzle offsets | Each tool is picked up; its nozzle touches the sheet and, if there is one, the tool offset sensor. The nozzles have to be clean: by hand, or the printer purges and wipes them | 15 min |
| 9 | Vibrations | The head shakes left and right, then front to back. It is loud: take anything loose off the printer | 10 min |

At the end the printer says **"The printer is calibrated"**.

<!-- picture: a question of the calibration on the printer's screen, and the same in Dockside -->

## 6. Set up PrusaSlicer

Prusa's printer profile is written for Prusa's firmware and does not work with Klipper as it is.
[The slicer page](../slicer/README.md) and the
[wiki](https://github.com/hyiger/coreone-indx-klipper/wiki/Interfacing-PrusaSlicer-with-Klipper)
describe how to make the profile for Klipper and how PrusaSlicer sends prints straight to the
printer.

## 7. The first print

1. Load filament into a tool: `LOAD_FILAMENT` in Mainsail, or the tool's page in Dockside.
2. Slice something small with one tool and send it.
3. **Watch the whole first print.** Watch the first tool change of your first print with two
   tools as well.

What has been printed on the first printer so far: PLA, with up to four tools and several hundred
tool changes in one print. Other materials have not been tried.

## Updating

A new release is two things, which always have to be of the same release:

1. On the Raspberry Pi, with the name of the release that you downloaded the `.bbf` of:

       ~/klipper/coreone/install.sh --version <version>

   Name the version. Without it the script takes the newest release that there is, which may be
   another one than your `.bbf`.
2. The `.bbf` of that release on the stick, flashed as in step 3.
3. Dockside, at the version that belongs to that release, and then the display if you have one:

       sudo ~/klipper/coreone/host/dockside-web.sh
       sudo systemctl restart dockside

   The script in step 1 does not update Dockside. Without this, Dockside stays at the version
   the image came with, and its buttons may send commands that the new release has changed.

**Do not update Klipper from Mainsail's update page.** It shows Klipper as up to date on purpose.
"Hard recovery" there would install the official Klipper, which does not know the INDX.

## Going back to Prusa's firmware

1. Put Prusa's `.bbf` on the stick and flash it from the printer's menu.
2. Unplug the Raspberry Pi.

Prusa's firmware then puts its own firmware on the head, the extension board and the tool offset
sensor again, and the printer is as it was. The appendix stays broken.

## When something does not work

| What you see | What to do |
|---|---|
| The browser does not find `http://printer.local` | Wait two more minutes after the first power-on. Try the address that your router shows for the Raspberry Pi. Check the Wi-Fi name and password that you gave Imager |
| Mainsail opens and says that Klipper can not connect to the printer | The USB cable, and whether the printer's screen shows Klipper's screen (step 3). Then `FIRMWARE_RESTART` |
| Mainsail shows an error in red after a start | Read it: it names the line of the configuration that Klipper does not accept |
| In the setup, Mainsail or Dockside suddenly says the printer is not ready | Klipper is restarting to save a measurement. Wait some seconds: the setup comes back by itself |
| A step of the calibration says "That did not work" | Read what it says, put right what it names, and press **Try again**. On the first printer one home failed this way once and worked on the second try. **Stop** is always safe |
| The setup or the calibration is gone from the screen | `SETUP_PRINTER` or `CALIBRATE_PRINTER` in Mainsail's console brings it back, at the step where it was |
| The head is somewhere it should not be | Switch the printer off. After that the printer does not know where its head is: let it home before anything else |

Questions and reports: the
[issues](https://github.com/hyiger/coreone-indx-klipper/issues) of the repository.

## Before this page is final

To be tried in a practice install, from Prusa's firmware and an empty Raspberry Pi, with only this
page. Each point is either confirmed and its line removed, or the step is corrected:

- How an owner finds the revision (BOM id) of the main board.
- Which port of the printer the USB cable to the Raspberry Pi goes into, with a picture.
- The exact words of the printer's menu for flashing, on Prusa's firmware and on Klipper's
  bootloader screen, and whether the printer asks to confirm a firmware that is not signed.
- What the printer's screen shows after the flash and before the Raspberry Pi is connected.
- Imager 2 with the manifest of a real release: the double click, on Windows and on a Mac.
- The SSD: writing it through a USB adapter, and writing it from Imager on the Raspberry Pi
  itself with the manifest (neither was tried with an image of this project; the first printer's
  SSD was set up before there was one). Which adapters need a line in `config.txt`, and which;
  the lengths of SSD that Raspberry Pi's own adapter takes.
- How long the first start of the Raspberry Pi takes until `http://<name>.local` answers.
- That "Set up this printer" comes up by itself on a new printer, on the printer's own screen, in
  Mainsail and in Dockside.
- The setup from start to end in one go, on a printer that was never calibrated. On the first
  printer its parts ran one by one, on 2026-12-18: the self-test (all five checks passed), the
  heater test (passed, after its nozzle target was lowered from 290 to 280 °C) and the nine
  steps of the calibration from the printer's own screen.
- The parts: on the first printer the tool offset sensor was found. Not tried: the fan of the
  filter found by its speed, switching a part on, the upload of Prusa's `.bbf`, the restart and
  the return of the setup.
- The calibration from Dockside and from Mainsail (only the printer's own screen so far), and
  its times on a printer with fewer than eight tools.
- The reset button: that it stops the printer at once with Klipper on it, and what Mainsail
  shows afterwards (not tried).
- The display on the Raspberry Pi. On the first printer Dockside came up on it by itself, the
  picture was upside down as that display is mounted (`--turn 270` put it right) and a touch
  lands where the finger is. Not tried: an image's own first start with a display connected,
  the light of the display when the screen goes dark, the screen beside a running print.
- Dockside in a browser at `/dockside/`: on the first printer it opens since
  `dockside-web.sh` was run there (2026-12-19). Not tried from an image, and not the update of
  Dockside as "Updating" describes it.
- Whether a ready profile for PrusaSlicer should be part of a release, so that step 6 is a file to
  import instead of a script to run.
- The pictures.
