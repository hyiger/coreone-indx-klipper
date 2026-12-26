# Installing Klipper on a Core One with INDX

> **Draft.** These steps are written from how the first printer was set up. On that printer the
> self-test, the heater test and all nine steps of the calibration have run from the printer's own
> screen (2026-12-18). Nobody has yet followed this page from Prusa's firmware to a first print
> with nothing else to go by. The places that still have to be tried are listed
> [at the end](#before-this-page-is-final). Until that list is empty, this is for people who can
> help themselves when a step does not go as written.
>
> **No release has been published yet.** Steps 2 and 3 need the two files of a release, so until
> the first one is on the [releases page](https://github.com/hyiger/coreone-indx-klipper/releases),
> this page can not be followed from the start. The files of a release have not run on a printer or
> a Raspberry Pi yet either: the first printer was set up by hand. If you know Klipper and do not
> want to wait, [Over SSH](INSTALL_SSH.md#while-there-is-no-release) says how to install without a
> release.

Klipper replaces the firmware of the printer's main board and moves the thinking to a Raspberry Pi
beside it. You operate the printer from a browser, on a computer, tablet or phone in your home
network. The printer's own screen and knob keep working for the questions of the setup.

**You can go back**, as far as is known: Prusa's firmware is put back with the same USB stick
([Going back](#going-back-to-prusas-firmware)). Nobody has done it from this Klipper yet. One step
can not be undone: breaking the "appendix" of the main board, which Prusa requires for any firmware
that is not theirs.

**What you give up.** Prusa's firmware does some things that this one does not: it goes on with a
print after a power cut, it notices a crash of the head and filament that is stuck, and it connects
to Prusa Connect. The printer's own network connection is not used: the Raspberry Pi has its own.

## Before you start

- **Time:** about an hour for steps 1 to 4, and about an hour and a half for the calibration in
  step 5, during which you stay at the printer. You can stop between any two steps.
- **No commands to type.** Everything up to the first print is done with Raspberry Pi Imager, the
  USB stick, the printer's own screen, a browser and PrusaSlicer. Only updates and a few extras use
  a command window ([Over SSH](INSTALL_SSH.md)).
- **Each step ends with "You should now see".** If you do not see that, the lines below it say
  what to do. If they do not help, stop there and ask in the
  [issues](https://github.com/hyiger/coreone-indx-klipper/issues): going on from a step that did
  not work makes the next one harder to put right.
- Have this page open on a second screen or a phone, or print it.

## What you need

- [ ] A **Prusa Core One with INDX**, working on Prusa's firmware, with its main board at revision
  (BOM id) 37 or above. Prusa's sources know two older ones, 12 and 14, and this firmware is wrong
  for those: the head would not start, and the fan of the docks would run all the time. If you can
  not find out which one you have, ask in the issues (the link is under "Before you start") before
  you break anything off. (A Core One without INDX needs
  [another project](https://github.com/packerlschupfer/coreone-firmware).)
- [ ] A **Raspberry Pi 4 or 5** with the power supply made for it (for a Raspberry Pi 5:
  Raspberry Pi's 27 W supply), and a **micro SD card** of 16 GB or more. A Raspberry Pi 5 can run
  from an SSD instead ([Over SSH](INSTALL_SSH.md#an-ssd-instead-of-a-card) says how).
- [ ] A **USB cable** from the Raspberry Pi to the printer, as short as it can be. One print on
  the first printer stopped when a cable of 3 m lost its connection.
- [ ] The **USB stick** that came with the printer, or any USB stick.
- [ ] A **computer**, Windows or Mac, in the same home network as the printer will be, with a slot
  or an adapter for the SD card.
- [ ] The **name and password of your Wi-Fi**. (A network cable from the Raspberry Pi to your
  router works as well, and then needs neither.)
- [ ] From the [release](https://github.com/hyiger/coreone-indx-klipper/releases) that you
  install, two files **of the same release** (there is no release yet: see the top of this page).
  Download both into one folder:
  - `coreone-indx-klipper-<version>.bbf`, the firmware for the printer,
  - `coreone-indx-klipper-<version>.rpi-imager-manifest`, which tells Imager where the system for
    the Raspberry Pi is.
- [ ] From Prusa, the firmware file (`.bbf`) **of the version that your printer runs now**. Only a
  printer with the tool offset sensor needs it, later in the setup, and everybody needs one to go
  back. The printer's menu shows the version in the information about the printer: write it down.
  On [Prusa's download page](https://help.prusa3d.com/downloads) choose the Core One **INDX**; what
  is not the newest is under **Older versions**. The first printer's boards have a build of
  version 9.1.0. No other version has been tried with this Klipper, 9.2.0 (December 2026) neither.

<!-- picture: the parts laid out: Raspberry Pi, card, cable, stick -->

## 1. Prepare the printer, on Prusa's firmware

1. **Put the tool away** from the printer's menu, so that the head is empty and every nozzle is in
   its dock.
2. **Unload the filament** from every tool, and take everything off the bed. The print sheet stays
   on it, and the waste bin and the nozzle cleaner stay fitted.
3. **Clean the outside of every nozzle.** The calibration in step 5 touches the sheet with them, and
   plastic on a nozzle spoils what it measures. Without filament in the tools the printer can not
   clean them itself then.
4. **Break the appendix** of the main board. This is permanent. Switch the printer off and pull its
   power plug before you open the box of the electronics. Then do it as Prusa's guide
   [for the Core One](https://help.prusa3d.com/article/flashing-custom-firmware-core-one-l-core-one-mk4-s-mk3-9-s-mk3-5-s_814967)
   describes it: a thin part of the board, marked with an exclamation mark, is broken off. (Prusa
   has another guide for the MINI, with another board: do not use that one.) Close the box before
   you plug the printer in again. Prusa's firmware still runs afterwards.

**You should now see:** an empty head, a nozzle in every dock, no filament in any tool, a clear
bed with its sheet, and the printer working as before on Prusa's firmware.

<!-- picture: where the appendix is on the board -->

## 2. Make the card for the Raspberry Pi

1. **Install Raspberry Pi Imager**, version 2 or newer, from
   [raspberrypi.com/software](https://www.raspberrypi.com/software/). On Windows, run the file you
   downloaded. On a Mac, open it and drag Imager into Applications.
2. Put the SD card into the computer.
3. **Double-click the `.rpi-imager-manifest` file.** Imager opens with "Core One with INDX,
   Klipper" as the system. If something else opens instead: start Imager yourself, and choose the
   file under **App Options**, **Content Repository**, **Use custom file**.
4. Choose your **Raspberry Pi**, the **system** ("Core One with INDX, Klipper") and the
   **storage** (your SD card; check its size so that you do not pick another disk).
5. Imager asks some questions. Answer them like this:
   - **Name** (hostname): a short name in small letters, without spaces, such as `printer`. It
     becomes the address of the printer. This page uses `printer`.
   - **Account**: a user name and a password of your own. **Write both down**: an update asks for
     them.
   - **Wi-Fi**: the name and password of your Wi-Fi, and your country.
   - **SSH** (remote access), if Imager asks: switch it on, with the password. Updates use it.
6. **Write.** Imager says that everything on the card will be erased: that is right for this card.
   Writing and checking take some minutes.

**You should now see:** Imager says that the card was written. Take it out of the computer and put
it into the Raspberry Pi. Do not power the Raspberry Pi yet.

- *Imager says that the file is not a valid manifest, or offers no "Core One with INDX":* the
  manifest and Imager do not fit. Check that Imager is version 2, and download the manifest again.
- *Imager stops while writing:* try another card or card reader. Cheap cards fail more often.

The system is [MainsailOS](https://docs.mainsail.xyz/mainsailos) with this Klipper already in it.
It contains nothing of another printer or person: every release is checked for that when it is
built.

## 3. Put the firmware on the printer

1. **Prepare the USB stick.** The stick that came with the printer is ready. Another one has to be
   formatted as FAT32, which erases it:
   - *Windows:* in File Explorer, right-click the stick, **Format**, file system **FAT32**,
     **Start**. Windows offers FAT32 only for sticks of 32 GB or less: use a small stick.
   - *Mac:* in **Disk Utility**, choose the stick, **Erase**, format **MS-DOS (FAT)**.
2. **Copy `coreone-indx-klipper-<version>.bbf` onto the stick**, as the only `.bbf` on it.
   *On a Mac* the Finder puts a hidden file beginning with `._` beside it: in the Finder window of
   the stick, press Cmd-Shift-. (full stop) to show hidden files, delete the one that begins with
   `._`, and press Cmd-Shift-. again. Then eject the stick.
3. Put the stick into the printer. Press the **reset button**, the small one beside the knob of the
   printer's screen. **When the printer's logo appears, press the knob once.**
4. The printer shows the file. Choose **FLASH** and press the knob. It warns that the firmware is
   not Prusa's, or that it could not be verified: that is expected here. Confirm it.

The printer offers a file by itself only when its version is newer than what it runs. This one says
1.0.0, so it has to be asked for with the knob. That is Prusa's own way to
[install an older version](https://help.prusa3d.com/article/how-to-downgrade-firmware-core-one-mk4-s-mk3-9-s-mk3-5-s-xl_725930).

- *The printer only starts as always:* the knob was pressed too early or too late. Press reset and
  try again. If it happens every time, format the stick again or take another one: Prusa says that
  some sticks work for prints and not for this.
- *Error #36611, or "Firmware/printer versions do not match":* the file is not one for a Core One
  with INDX. Nothing was changed. Check that the only `.bbf` on the stick is the one of step 2.
- *The printer refuses the file because it is not signed by Prusa:* the appendix is not broken
  through (step 1).

**You should now see:** the printer restarts, and its screen **keeps the last picture it showed**
and does not change. That is right: the new firmware draws nothing by itself. The screen is drawn
by the Raspberry Pi, so it comes alive in step 4, once the Raspberry Pi is connected.

**Flash only this file.** The extension board, the head and the tool offset sensor keep the
firmware that Prusa's firmware gave them; Klipper works with it.

<!-- picture: the printer's screen while flashing -->

## 4. Connect and open the printer in a browser

1. Connect the Raspberry Pi to the printer with the USB cable.
2. If you have the touch display for the Raspberry Pi, connect it now, before the power: see
   [A touchscreen on the Raspberry Pi](#a-touchscreen-on-the-raspberry-pi) below.
3. Power the Raspberry Pi, and **wait two minutes**. The first start takes longer than later ones:
   the system gives itself the name and the account that you chose in Imager.
4. On your computer, open the browser and go to **`http://printer.local`** (with the name you
   chose in Imager instead of `printer`).

**You should now see:** Mainsail, the page of the printer, with its temperatures and a console.
The printer's own screen now shows Klipper's status screen, and its knob works: the questions of
the setup can be answered with it. Some seconds later the printer asks **"Set up this printer"**
(step 5).

| Address | What it is |
|---|---|
| `http://printer.local` | **Mainsail**: everything, including the configuration files and the console |
| `http://printer.local/dockside/` | **Dockside**: a page made for a touchscreen, with the setup, the tools and the prints |

Both show the same printer. Use whichever you like; the setup below works in both, and on the
printer's own screen.

- *The browser does not find `http://printer.local`:* wait two more minutes. Make sure the
  computer is in the same home network. Phones and tablets with Android often can not open
  addresses that end in `.local`: use a computer, or the number address. Your router's page lists
  the devices in your network: the Raspberry Pi appears there with the name you chose, and with
  a number address: four numbers with dots between them. Type `http://` and that number into the
  browser instead.
- *The router does not list it after five minutes:* the Wi-Fi name or password given to Imager
  may be wrong. Write the card again, or use a network cable.
- *Mainsail opens and says that Klipper can not connect to the printer:* check that the printer is
  switched on and the USB cable is in at both ends. If it still does not connect, the flash of
  step 3 may not have worked: do step 3 again. Then press **FIRMWARE RESTART** in Mainsail.

<!-- picture: Mainsail and Dockside side by side -->

### A touchscreen on the Raspberry Pi

The image shows Dockside on a display that is connected to the Raspberry Pi itself, with nothing
to install. It is made for the Raspberry Pi Touch Display 2 (7 inch).

1. Switch the Raspberry Pi off and take its power away.
2. Connect the display as its leaflet shows: the flat cable to a `DISP` socket of the Raspberry
   Pi, the two power wires to 5V and GND.
3. Power the Raspberry Pi.

**You should now see:** Dockside on the display, a little after the system has started. Its
buttons move and heat the printer, and its STOP stops it, as the page in a browser does. If the
picture is upside down, [Over SSH](INSTALL_SSH.md#the-display) says how to turn it.

<!-- picture: Dockside on the display, beside the printer -->

### Your filaments from Filament DB (if you use it)

[Filament DB](https://github.com/hyiger/filament-db) keeps your filaments and spools. The image
has it ready on the Raspberry Pi, switched off: a printer without it works as before. It connects
to your own database (MongoDB Atlas) and answers on the Raspberry Pi only, not in the home
network. Moonraker gives your filaments and spools to the pages of the printer, and Dockside
has a **Filament DB** page for them. The printer's own screen asks for the vendor and the color too
when you push filament into an empty tool.

To switch it on you need the **connection string** of your database, which starts with
`mongodb+srv://`. In Atlas, allow the address of your home network under **Network Access**,
if it is not allowed yet. Then over SSH, on the Raspberry Pi:

    ~/klipper/coreone/host/filament-db.sh on

It asks for the connection string, which you paste; it is not shown, and it is kept where only
your account can read it. The first start downloads Filament DB, about 70 MB.
`~/klipper/coreone/host/filament-db.sh state` says when it answers. `off` switches it off and keeps
the connection string, `forget` also deletes it, and `connect` takes another one.

Another connection string counts once Filament DB was started with it, which `connect` and `on` do.
Until the Raspberry Pi can tell that it was, no filaments are shown and no print is recorded, so
that nothing of the old database is taken for the new one. If that takes longer than a minute or
two, switch Filament DB off and on.

**The filament your prints use** can be taken off your spools in Filament DB, if you switch it on
(it is off at first). At the end of each print, finished or cancelled, the printer records it
there: the grams each tool fed, on the spool that tool has. The grams come from what Klipper
counted that each tool fed, purges included, and the density of the filament in Filament DB. A
tool counts only when you picked its spool from Filament DB; one whose spool you changed during
the print is left out. A print is recorded only if the record of prints was already on when it
started; if you switch it off during a print, that print is not recorded, even if you switch it
on again before the end. The switch counts at once. If Moonraker cannot save it, the bridge tries
again until it is saved; only if the Raspberry Pi restarts before that does the old position come
back. Nothing is ever added to Filament DB but these records: no spools and no
filaments. You can delete a record in Filament DB, which puts its grams back. Weigh a spool now
and then to correct it. If Filament DB does not answer at the end of a print, or answers "not
now", the record waits and goes when it answers, on the spools it has then. While the record of
prints is switched off, nothing that waits is sent; switched on again within a week, it goes. If
a record was sent and the answer of Filament DB was lost, the printer looks in the print history
of Filament DB before it sends it again, even if you retired the spool in the meantime. If that
does not settle it, the record is not sent again, and the printer tells you to look at the
weights of the spools. A record goes only to the Filament DB that was connected when its print
started: connected to another one, it waits, and goes when you connect the first one again within
the week. A print that starts while there is no connection string is not recorded.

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

If your Filament DB is not the service that this installs (you start the bridge by hand, with
`--url`), nothing can tell the bridge when Filament DB was started with another connection
string. After a change of `connection.env`, restart Filament DB first and then the bridge: it
goes by the string that is there when it starts.

### Scan the spool with an NFC reader (if you have one)

Some spools carry an [OpenPrintTag](https://openprinttag.org), a sticker with a chip that says which
filament it is. With a reader on the Raspberry Pi you hold the spool to it when you load filament,
instead of choosing the type, the vendor and the color. Choosing by hand works as before, with or
without a reader.

**What to buy:** the **ACS ACR1552U** USB NFC reader. Others are not supported: many cheap readers
cannot read this kind of tag at all (it is NFC-V, also called ISO 15693). For a spool without a tag,
the desktop program of Filament DB can write one onto a blank **ICODE SLIX2** sticker with the same
reader. The printer itself never writes to a tag.

**Set it up**, once:

1. Plug the reader into a USB port of the Raspberry Pi. Put it where you can hold a spool to it, and
   leave no spool lying on it.
2. Over SSH, on the Raspberry Pi (this downloads about 170 kB from Debian):

       sudo ~/klipper/coreone/host/nfc-reader.sh install

3. Try it: run the line below and hold a spool to the reader. It prints the type, vendor, name and
   color. The printer does nothing by it. Ctrl-C ends it.

       ~/klipper/coreone/host/nfc-reader.sh test

On a Raspberry Pi that was not made from the image, the bridge has to be there too:
`sudo ~/klipper/coreone/host/filament-db.sh install` (see above). Filament DB itself may stay
switched off.

**Use it:**

1. Push the filament into the empty tool. The printer asks what it is, on its own screen, in
   Mainsail and in Dockside: **"Hold the spool to the reader, or choose the material:"**
2. Hold the side of the spool with the tag to the reader, for about two seconds.
3. The question now names the filament. If it is the right one, press **Load**. Nothing moves or
   heats before that.

**What it says when something is different:**

- **"This spool isn't in the inventory."** The tag was read, but Filament DB does not have that spool
  (or is switched off). The tool gets the type, vendor, name and color of the tag. The spool is not
  added to Filament DB, and a print does not take its grams off any spool.
- **"No settings for PCTG"** (or another material): choose the material whose temperatures it
  shall be loaded with. The tool still gets the scanned spool.
- **"That spool is already in tool 5."** The printer has noted that spool for another tool.
- **"The printer couldn't read the tag."** Take the spool away, then hold it there again, closer and still.
- **"That isn't an OpenPrintTag."** Choose the filament by hand.
- **Nothing happens:** a scan counts only while the printer asks. With filament in two tools it is for
  the one that the question names, and the other one is asked about next. A spool that lay on the
  reader when it was plugged in has to be taken away and held to it again. `nfc-reader.sh test` says
  whether the reader is found.

`sudo ~/klipper/coreone/host/nfc-reader.sh remove` takes the right to use the reader away again.

## 5. Set it up

Some seconds after its start, a printer that is not calibrated asks **"Set up this printer"**, on
its own screen, in Mainsail and in Dockside. Answer it on whichever you like: with the knob on the
printer, or with a click or a touch. **Start** begins.

If the question is gone, bring it back: in Mainsail, type `SETUP_PRINTER` into the field of the
**Console** and press Enter. (The same way, `CALIBRATE_PRINTER` brings back the calibration.)

**Stay beside the printer from here on, with the reset button within reach.** That is the small
button beside the knob of the printer's screen: it stops the printer at once, whatever it is
doing. Afterwards Mainsail says that the printer has lost its connection, and **FIRMWARE
RESTART** brings it back. The software has run on one printer. If the head goes somewhere it
should not, press it.

**Klipper restarts several times during the setup**, to save what it has measured. For some
seconds the printer's screen, Mainsail and Dockside then say that the printer is not ready. Wait:
the setup comes back by itself and goes on. Press nothing meanwhile.

The setup asks before each part. **Not now** puts it off; `SETUP_PRINTER` brings it back.

### The self-test

It takes about a minute. Nothing moves and nothing heats. The printer checks that its boards
answer, that the temperature sensors read something sensible, that the load cell is quiet, that
the filament sensors answer, and that every fan gets up to speed. Each fan runs at full speed for
a few seconds, so expect some noise.

**You should now see:** **"Self-test: no problems found"**, or which checks failed. Press
**Continue** to go on with the setup. (When a check failed there is no **Continue**: see below.)

From the result, **Test the heaters** tests the bed, and the nozzle if a tool is in the head.
Take everything off the bed first. The bed heats at full power for one minute; a bed that is warm
already is left to cool first, which can take a quarter of an hour. With the head empty, as after
step 1, the printer says that the nozzle test is skipped, and offers **Bed only**. To test a nozzle
as well, pick up a tool first; then **Bed and nozzle** takes that nozzle up to 280 °C for a moment,
and filament in it oozes out. On the first printer the nozzle took 13 seconds to get there.

A check that fails says what it found, and the console has the details. Do not go on to print
with a heater or a fan that failed: ask in the
[issues](https://github.com/hyiger/coreone-indx-klipper/issues), with what the console shows.

### The parts that not every printer has

The printer looks for the **tool offset sensor** and for the **fan of the advanced filtration**,
and shows a button for each one it found: **Enable sensor** and **Enable filter**. Press it to
switch the part on.

The tool offset sensor needs one file out of Prusa's firmware. If the printer asks for it:

1. In Mainsail, open **Machine**. Upload the `.bbf` of the Prusa firmware that your printer ran
   (the one from "What you need") into the configuration files there.
2. Press **Find file** in the setup.

The printer only accepts the file of the version that it really ran. If it says the file is
another version, download the right one from Prusa and upload that.

Then press **Restart**. (If you switched no part on, the button is **Continue** instead, and the
calibration starts without a restart.)

**You should now see:** Klipper restarts, and some seconds later the setup comes back by itself
and says which parts are on. Press **Calibrate** to go on.

### The calibration

Nine steps. Each one says what it will do and waits until you press **Start**. **Skip** leaves a
step out, and **Stop** ends the calibration; the printer remembers where it was, and
`CALIBRATE_PRINTER` goes on there next time. If you stop while a dock is being measured, the
motors are off and the printer says so: then push the head out of the docks to the middle of the
bed by hand before anything else, and press **It's in the middle**.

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

**You should now see:** **"The printer is calibrated"**.

- *A step says "That didn't work":* read what it says, put right what it names, and press **Try
  again**. On the first printer one home failed this way once and worked on the second try.
  **Stop** is always safe.

<!-- picture: a question of the calibration on the printer's screen, and the same in Dockside -->

## 6. Set up PrusaSlicer

Prusa's printer profile is written for Prusa's firmware and does not work with Klipper as it is.
**Do not print a file that was sliced for Prusa's firmware.**

1. **Make the profile for Klipper:** [By hand, in PrusaSlicer](../slicer/README.md#by-hand-in-prusaslicer)
   on the slicer page says what to change. This is done once.
2. **Tell PrusaSlicer where the printer is:** on the page with the model, press the cog beside the
   name of the printer and choose **Add physical printer**. Give it a name, choose the profile that
   you just saved, **Klipper (via Moonraker)** as the **Host Type**, and `printer.local` as the
   **Hostname, IP or URL** (with the name that you chose in Imager). Press **Test**, then **OK**.

**You should now see:** "Connection to Moonraker works correctly." after **Test**, and, once a model
is sliced, a button beside **Export G-code** that sends the file to the printer.

There is more about it in the
[wiki](https://github.com/hyiger/coreone-indx-klipper/wiki/Interfacing-PrusaSlicer-with-Klipper)
of this repository. Only its part about the Core One with INDX is for this printer: the
`PRINT_START` macros of the rest are for others.

## 7. The first print

1. Load filament into a tool: the tool's page in Dockside, or in Mainsail's console
   `LOAD_FILAMENT TOOL=0` (with the number of the tool; without `TOOL=` it loads the tool in the
   head, and the head is empty now).
2. Slice something small with one tool and send it.
3. **Watch the whole first print.** Watch the first tool change of your first print with two
   tools as well.

What has been printed on the first printer so far: PLA, with up to eight tools, and with 886 tool
changes in the longest print. Other materials have not been tried, PETG and TPU neither.

## Updating

A new release is two things, which always have to be of the same release: the system on the
Raspberry Pi, and the firmware on the printer. Do it when nothing is printing.

1. Download the `.bbf` of the new release, as in "What you need".
2. Open a command window to the Raspberry Pi ([Over SSH](INSTALL_SSH.md#opening-a-command-window)
   says how) and type, with the version of that release instead of `<version>`:

       ~/klipper/coreone/install.sh --version <version>

   It updates Klipper and Dockside together. When the part of Dockside that runs the display, or
   Filament DB, has changed, it asks for the password of your account on the Raspberry Pi (the one
   you chose in Imager): type it and press Enter. Nothing is shown while you type. It ends with a
   check: until you have done step 3, the check says that the printer's firmware is another version,
   or that it "does not fit this Klipper". That is expected.

   If it ends with "Done" and **no check after it**, the installer on your Raspberry Pi was an
   older one, which updates Klipper only. Type the same command once more: the new installer is
   there now, and it updates Dockside and checks.
3. Flash the new `.bbf` with the USB stick, as in step 3 of the installation: reset, and the knob
   when the logo appears. (The version that the printer compares is the same in every release.)
4. If Mainsail then says that Klipper is not ready, press **FIRMWARE RESTART**.

**You should now see:** `~/klipper/coreone/install.sh --check` ends with "Everything that was
looked at is right."

Name the version in step 2. Without it the script takes the newest release that there is, which
may be another one than your `.bbf`.

**Do not update Klipper from Mainsail's update page.** It shows Klipper as up to date on purpose.
"Hard recovery" there would install the official Klipper, which does not know the INDX.

## Going back to Prusa's firmware

**Not tried yet from this Klipper.** What speaks for it: Klipper does not touch the part of Prusa's
firmware that does this (the bootloader), nor the firmware of the head and of the other boards.

1. Take every other `.bbf` off the stick, and put Prusa's on it, the one for the Core One **INDX**.
2. Put the stick into the printer and press the reset button. Prusa's version is newer than the
   1.0.0 of this firmware, so the printer should offer it by itself: choose **FLASH**. If it does
   not, press reset again, and the knob once when the logo appears.
3. Unplug the Raspberry Pi.

Prusa's firmware then looks at the head, the extension board and the tool offset sensor, and gives
them its own firmware where it is not there. The appendix stays broken.

## When something does not work

| What you see | What to do |
|---|---|
| The browser does not find `http://printer.local` | See the end of step 4 |
| Mainsail opens and says that Klipper can not connect to the printer | The printer switched on, and the USB cable in at both ends. If that is right, do step 3 again. Then **FIRMWARE RESTART** |
| Mainsail shows an error in red after a start | Read it: it names the line of the configuration that Klipper does not accept |
| In the setup, Mainsail or Dockside suddenly says the printer is not ready | Klipper is restarting to save a measurement. Wait some seconds: the setup comes back by itself |
| A step of the calibration says "That didn't work" | Read what it says, put right what it names, and press **Try again**. **Stop** is always safe |
| The setup or the calibration is gone from the screen | `SETUP_PRINTER` or `CALIBRATE_PRINTER` in Mainsail's console brings it back, at the step where it was |
| The head is somewhere it should not be | Switch the printer off. After that the printer does not know where its head is: let it home before anything else |
| You do not know what is wrong | `~/klipper/coreone/install.sh --check` in a command window ([Over SSH](INSTALL_SSH.md#checking-the-installation)) looks at the Raspberry Pi, Klipper, the printer, Dockside and the display, and says in plain words what is not right |

Questions and reports: the
[issues](https://github.com/hyiger/coreone-indx-klipper/issues) of the repository. The lines of
`install.sh --check` help whoever answers.

## Before this page is final

To be tried in a practice install, from Prusa's firmware and an empty Raspberry Pi, with only this
page. Each point is either confirmed and its line removed, or the step is corrected:

- How an owner finds the revision (BOM id) of the main board.
- Which port of the printer the USB cable to the Raspberry Pi goes into, with a picture.
- Flashing (step 3) as Prusa describes it: when to press the knob, the words on the screen, and
  the warning about a firmware that is not Prusa's, each on Prusa's firmware and on Klipper.
- The firmware file of a release. The first printer runs a build of 2026-12-12, which was made by
  hand; the program for the main board has had one small change since then.
- The configuration that the installation brings (`coreone/config`). The first printer has the same
  values in a file of its own, with an older homing script.
- Prusa's firmware 9.2.0 on the head and the other boards. The first printer has a build of 9.1.0.
- Going back to Prusa's firmware, and that the head and the other boards work with it again.
- What the printer's screen shows after the flash and before the Raspberry Pi is connected.
- Where the printer's menu shows the version of Prusa's firmware.
- Imager 2 with the manifest of a real release: the double click, on Windows and on a Mac; the
  words of its questions, and whether it offers SSH for this system; how long writing takes.
- The hidden `._` file of a Mac on the stick: whether the printer minds it at all, and whether
  Cmd-Shift-. shows it.
- That a network cable instead of Wi-Fi works without anything else to set up.
- The SSD ([Over SSH](INSTALL_SSH.md#an-ssd-instead-of-a-card) has the open points).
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
  `dockside-web.sh` was run there (2026-12-19). Not tried from an image.
- "Updating" and `install.sh --check` on a Raspberry Pi: so far they have run in tests and in a
  container only.
- Uploading Prusa's `.bbf` in Mainsail: the words of its buttons.
- The profile for PrusaSlicer made by hand (step 6); the first printer's was made with the script.
  And whether a ready one should be part of a release, so that step 6 is a file to import.
- The pictures.
