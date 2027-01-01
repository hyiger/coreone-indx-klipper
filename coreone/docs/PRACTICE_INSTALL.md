# What still has to be tried in the installation guide

The [installation guide](INSTALL.md) was written from setting up one printer by hand. This list is for
the practice installation: from Prusa's firmware and an empty Raspberry Pi to a first print, with only
the guide to go by. Confirm each point and delete its line, or correct the guide. When the list is
empty, the note at the top of the guide goes too.

**The printer, on Prusa's firmware**

- How an owner finds the revision (BOM ID) of the main board.
- Where the printer's menu shows the version of Prusa's firmware.
- Which port of the printer the USB cable to the Raspberry Pi goes into, with a picture.
- Prusa's firmware 9.2.0 on the head and the other boards. The first printer has a build of 9.1.0.

**The card**

- Imager 2 with the manifest of a real release: the double click, on Windows and on a Mac, the words
  of its questions, whether it offers SSH for this system, and how long writing takes.
- The card image itself: that a Raspberry Pi 4 and a Raspberry Pi 5 start from it, and take the name,
  the account and the Wi-Fi that Imager was given. No Raspberry Pi has been started from it.
- How long the first start takes until `http://<name>.local` answers.
- A network cable instead of Wi-Fi, without anything else to set up.
- An SSD. [Its section](INSTALL_SSH.md#an-ssd-instead-of-a-card) has the open points.

**The firmware**

- Flashing (step 3) as Prusa describes it: when to press the knob, the words on the screen, and the
  warning about firmware that isn't Prusa's, each on Prusa's firmware and on Klipper.
- The firmware file of a release. The first printer runs a build of 2026-12-12 that was made by hand.
  The program for the main board has had one small change since then.
- The hidden `._` file of a Mac on the stick: whether the printer minds it at all, and whether
  Cmd-Shift-. shows it.
- What the printer's screen shows after the flash and before the Raspberry Pi is connected.

**The setup**

- That "Set up this printer" comes up by itself on a new printer: on its own screen, in Mainsail, and
  in Dockside.
- The whole setup in one go on a printer that was never calibrated. On the first printer its parts ran
  one by one on 2026-12-18, from the printer's own screen: the self-test (all five checks passed), the
  heater test (passed, after its nozzle target was lowered from 290 to 280 °C), and the nine steps of
  the calibration.
- The optional parts. The tool offset sensor was found on the first printer. Not tried: finding the
  filter fan by its speed, enabling a part, uploading Prusa's `.bbf` (and the words of Mainsail's
  buttons there), the restart, and the setup coming back after it.
- The calibration from Dockside and from Mainsail, and its times with fewer than eight tools.
- The reset button: that it stops the printer at once with Klipper on it, and what Mainsail shows
  afterward.
- The configuration that the installation brings (`coreone/config`). The first printer has the same
  values in a file of its own, with an older homing script.

**The display and Dockside**

- The first start of an image with a display connected, the display going dark, and the screen next to
  a print. (On the first printer Dockside came up by itself, and touch lands where the finger is.)
- Dockside at `/dockside/` from an image. On the first printer it works since 2026-12-19.

**After the setup**

- The PrusaSlicer profile (step 6). Of the ready-made file: its import on Windows and on Linux, and a
  print on the printer. So far it was imported on a Mac and printed with in the simulator. The profile
  made by hand hasn't been tried at all. The first printer's was made with the script.
- "Updating" and `install.sh --check` on a Raspberry Pi. So far they have run in tests and in a
  container.
- Going back to Prusa's firmware, and that the head and the other boards work with it again.

**Pictures that need the printer**

- The parts laid out, and the port for the USB cable.
- The appendix on the board, the reset button, and the knob.
- The printer's screen while flashing.
- Dockside on the display next to the printer.
- A dock with its silver screw, and the head pushed into it.
- Raspberry Pi Imager's questions, with made-up names.
- PrusaSlicer's pages, with a profile that has no private address in it.
