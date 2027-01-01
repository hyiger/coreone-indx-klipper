# Prusa Core One+ — Klipper firmware: owner's guide

> **Core One with INDX** — Use the [INDX installation guide](INSTALL.md) and its
> [return to stock procedure](INSTALL.md#going-back-to-prusas-firmware). The INDX BBF
> uses the F427 `coexist` layout and keeps Prusa's USB-stick bootloader. **Leave the
> H503 extension board on Prusa's firmware.** The tested configuration uses
> `[stock_extension]` over RS-485. The legacy restore profiles below expect different files.

This guide comes from the [original Core One port](https://github.com/packerlschupfer/coreone-firmware)
for printers without INDX. It describes two independent controllers, the F427 main board
and the H503 extension board. The INDX-specific BBF is described in section 3.

> The original port uses `coreone/flash.sh <profile>`. Run it without arguments to list
> the legacy profiles. INDX owners should use the model-specific guide linked above.

> ⚠️ **F427 prerequisite — break the appendix seal first.** On a factory Core One+ the
> F427 only accepts signed Prusa firmware **and its SWD is blocked**, because the
> "appendix" (a breakaway PCB tab on the xBuddy, tied to **PA13 / SWDIO**) is intact —
> while attached it loads the SWD line, so an ST-Link can't connect. **Snap it off** to
> enable *both* unsigned firmware and SWD; this is required for **every** F427 path below
> (USB-BBF and SWD). One-way mod — follow Prusa's guide:
> <https://help.prusa3d.com/article/flashing-custom-firmware-core-one-l-core-one-mk4-s-mk3-9-s-mk3-5-s_814967>. The H503 needs
> no such step. Its [product state must be checked separately](#h503-safety).

> 🔧 **SWD tooling.** Any SWD path needs a **genuine STLINK-V3** *and* the **STM32CubeIDE build of
> OpenOCD** (`0.12.0+dev.stcubeide…`, the STMicroelectronics fork — `apt` package `openocd` from ST,
> or STM32CubeIDE's bundled copy). **Mainline OpenOCD has no `stm32h5x` target**, so the H503 will
> not connect with it. And on the **F427** the SWD/JTAG debug header (**J21**) is **unpopulated from
> the factory** — you must solder a 1.27 mm 2×5 Cortex-debug connector (e.g. **Samtec
> FTSH-105-01-L-DV-K-A-P-TR**) to it to attach the probe. The no-tools paths (F427 USB-BBF, H503
> RS-485) avoid SWD entirely.

---

## 1. The configurations

### F427 "main" — choose by boot mode
| Image | What it is | How you flash it | Recovery |
|---|---|---|---|
| **coexist** | Klipper app at `0x08020200` behind the stock Prusa bootloader | USB stick or SWD | USB stick if the bootloader is intact |
| **noboot** | Self-contained Klipper (@0x08000000), no Prusa bootloader | SWD only | SWD only |

The RS-485 master is compiled into **both** F427 images but stays inert unless
`[puppybus]` is in your `printer.cfg`. So "USB extension" vs "RS-485 extension" is a
**config** choice, not a different firmware.

### H503 extension board on a printer without INDX

> **Before any full-image write**, read the [H503 safety requirements](#h503-safety).
> Both `usb` and `autoboot` replace the factory bootloader.

| Image | What it is | Flash / update | Runtime |
|---|---|---|---|
| **autoboot** | Modified bootloader at `0x08000000` and Klipper app at `0x08002000` | Initial combined image via SWD, later app updates via RS-485 | Starts the USB enclosure controller automatically |
| **usb** | Standalone Klipper app at `0x08000000` | SWD with the checks below. The legacy DFU procedure is unverified | Starts the USB enclosure controller automatically |
| **rs485** | Factory bootloader at `0x08000000` and Klipper app at `0x08002000` | App only over RS-485 | Test only. After a power cycle the board returns to its bootloader |

On the original port, all three layouts expose the enclosure as `[mcu extension]` over the
H503's own USB connection. The `rs485` layout requires a manual start after each reset.
The modified `autoboot` bootloader starts a valid app after about three seconds of bus
inactivity. The original project tested automatic startup and a full `PUPPY_REFLASH` update
on hardware. It deferred using RS-485 at runtime because of clock synchronization limits
on the polled half-duplex link.

---

## 2. Which do I want?

For **INDX**, use the [INDX BBF](INSTALL.md#3-put-the-firmware-on-the-printer) on the main
board and keep the extension board stock.

For the **original port without INDX**, `f427-coexist-bbf` preserves USB-stick recovery.
On the H503, `rs485` can test an app while retaining the factory bootloader. The `usb` and
`autoboot` layouts start the enclosure controller automatically but replace that bootloader.
Check the [H503 prerequisites](#h503-safety) first.

**Updating the H503 over RS-485 (autoboot image, no ST-Link):** copy `h5/puppybus-flash.cfg` over
`printer.cfg`, `FIRMWARE_RESTART` (drops PG2 → H503 powers off), then `PUPPY_REFLASH
FILE=/tmp/klipper-h503-puppy.bin` (it powers the H503 up, catches the bootloader in its idle window,
streams the app, and the H503 auto-chainloads), then restore your normal `printer.cfg`.

---

## 3. Flashing (no-tools paths first)

**F427 coexist via USB stick for the original port without INDX** — `flash.sh f427-coexist-bbf`
Builds + packs `out/klipper.bbf`. Copy it to a FAT32 stick as `firmware.bbf`, insert,
press reset, accept the "custom firmware / verification failed" prompt (unsigned is
expected). No tools.

On a **Core One with INDX** the bootloader expects another printer version in the BBF (10, as
Prusa's `COREONE_INDX` firmware has it) and refuses the default with error **#36611**
("Firmware/printer versions do not match"). `coreone/build-release.sh` builds and packs the file
for it, `coreone/out/release/coreone-indx-klipper-<version>.bbf`. (The same file can be downloaded from the
[releases](https://github.com/hyiger/coreone-indx-klipper/releases).) Its version is 1.0.0, older than
any of Prusa's, so the bootloader does not offer it by itself: after the reset, press the knob once
when the printer's logo appears, and choose **FLASH**. The firmware in it is the
coexist one, with two more pins set from power-on (`build.sh indx`: the head in reset, the dock
fan off). An image that is already built is packed with `PRINTER_VERSION=10 pack-bbf.sh <image>`.

`pack-bbf.sh` refuses an image that is not whole or was linked for another place: every vector of
it has to point into the bytes that are there, the address of a handler has to have its lowest bit
set (Thumb code, the only kind that these processors run), and an image with a `.layout` file from
`build.sh` has to be the one that file describes. `verify-bbf.py` and `bbf-to-swd.py` look at the
vectors of the firmware in a `.bbf` in the same way. When one of them refuses, the file it would
have written stays as it was.

After the flash the screen goes on showing the bootloader's last picture: the firmware draws
nothing by itself, the display is driven from the Klipper host once it connects. Whether the
firmware runs is seen on USB — the board enumerates as `usb-Klipper_stm32f427xx_…`, and
`identify.py` gets its version.

**F427 via SWD** — The `noboot` option removes USB-stick recovery.
The profiles are `flash.sh f427-coexist-swd` and `flash.sh f427-noboot-swd`.
Both require a genuine STLINK-V3 with NRST wired (running Klipper hijacks the SWD pins, so the
flasher connects under reset). coexist writes @0x08020000 (never the bootloader); noboot
writes @0x08000000.

**H503 USB via SWD** — `flash.sh h503-usb-swd` is for the original port only.
Check the [H503 prerequisites](#h503-safety) before proceeding. The board needs power
from the F427's PG2 rail throughout the operation.

**H503 over RS-485 (no tools)** — `flash.sh h503-rs485`
Only if your F427 already runs Klipper with `[puppybus]`. Builds the puppy image; you then
run `PUPPY_FLASH` + `PUPPY_START` in the Klipper console — works on the factory bootloader
(verified). The H503 then runs the enclosure as an `[mcu extension]` over its own USB.

---

## 4. Return to stock Prusa firmware

**Core One INDX with the INDX BBF installed** — Follow
[Going back to Prusa's firmware](INSTALL.md#going-back-to-prusas-firmware) with the matching
stock Core One **INDX** BBF saved before installation. This return path is still untested.
Leave the H503 alone. If the F427 bootloader was replaced, stop and check the layout below.

**Original port only** — The restore helpers expect files from the original setup.

- **F427 with Prusa's bootloader intact** — A `coexist` installation can use a USB stick.
  `flash.sh restore-f427-bbf` expects the legacy `$HOME/git/firmware_stock_6.5.3.bbf`.
  It does not select a file for your model.
- **F427 with `noboot`** — USB-stick recovery is gone. Restoring the bootloader and firmware
  requires SWD and a compatible full backup.
- **H503 with `rs485`** — The factory bootloader at `0x08000000` remains intact. The app starts
  at `0x08002000`. Stock Buddy can reload the app.
- **H503 with `usb` or `autoboot`** — Restoring the factory bootloader requires a verified full
  backup and the [H503 safety checks](#h503-safety).

The legacy `restore-f427-swd` and `restore-h503-swd` profiles check specific backup files
(`full_flash_stock.bin` and `h503_stock_full.bin`) against fixed checksums. They accept only
the expected images. Stop if your backup is missing or fails validation.

---

## 5. If something goes wrong

- Identify the layout already on the board before attempting recovery. A USB stick requires
  a working Prusa bootloader. The F427 `noboot` flasher removes it.
- If you're unsure which layout is installed or lack the required backup, stop and ask for
  help. See [return to stock](#4-return-to-stock-prusa-firmware) for the prerequisites.

---

## Before you print on anything but a Gen1 / 2GT Core One

This port is **developed and tested on a Gen1 Core One (2GT belts, no nozzle cleaner)**. Two
machine-variant differences are *not* captured by the firmware and will bite other variants.
Neither is flashing-related — both matter the first time you print or home.

### Belt pitch → XY scale (affects Gen2, INDX, and any kit-converted machine)
Prusa ships **two belt types**, and XY steps/mm depend on which you have. Upstream removed the
compile-time default and made it a runtime hardware flag, so there is **no single correct value to
inherit**:

| Belt | `rotation_distance` | Ships on |
|---|---|---|
| **2GT** (16T pulley × 2.0 mm) | **32** *(this port's value)* | Gen1 Core One |
| **1.5GT** (21T pulley × 1.5 mm) | **31.5** | Gen2 Core One, INDX, kit-converted machines |

`rotation_distance` is mm per motor revolution, so it's microstep-independent (these match Prusa's
own 100.0 / 101.587 steps/mm at their 8 µsteps vs our 16).

> ⚠️ **A 1.5GT machine left at 32 prints 1.587 % oversized in both X and Y** — ~3.2 mm on a 200 mm
> part. It's consistent and linear, so it reads like filament shrinkage or a flow/calibration
> problem and can sit undiagnosed. Go by **generation/variant, not purchase date**: check the belt
> tooth pitch physically, or read the printer's own hardware-config page, and set `rotation_distance`
> on **both** `[stepper_x]` and `[stepper_y]` to match. (Changing only one axis skews every print
> instead of scaling it — harder to spot.) Anything derived from XY steps is belt-specific too: re-run
> XY homing calibration, belt tuning and the XY selftest after a change; don't carry them across.

### Gen2 nozzle-cleaner pad clearance — UNVALIDATED here
Gen2 also ships a **nozzle-cleaner pad** physically in front of the bed, which this config knows
nothing about, and the clearance is tight. Prusa keeps `Y_MIN_POS = -19` on Gen2 with the pad
fitted; the pad is ~7 mm wide in Y and firmware uses only a 3 mm band of it. If that band is centred
the pad spans roughly **Y -18.5 .. -11.5**, i.e. about **0.5 mm of clearance** against a `-19`
endstop — and Prusa's firmware doesn't guarantee the band is centred, so the physical edge could sit
closer. The exposed motion is **Y homing with X parked between ~166.5 and ~196.5** (over the pad).
Our `G28` jogs Y+15 before homing X, which clears the X *sweep* — but that jog predates cleaners
(it's for the vent/grille) and does nothing for the Y move itself.

> ⚠️ **Do not run this config on a Gen2 Core One without first checking Y homing by hand, slowly,
> ready to cut power — specifically with X inside that band.** The number that would close this is the
> pad's physical Y extent measured on a **Gen2 base Core One** (firmware doesn't state it). This is
> **not** an INDX concern — INDX uses a different cleaner (a wiper block at Y +63.5, no lite pad), so
> "nothing near Y -19" on an INDX would be a false all-clear for Gen2.

---

## Safety

### H503 safety

**INDX owners should leave the H503 on stock firmware.** For a full-image write or restore
on the original port, stop unless both conditions hold.

1. The H503 product state is confirmed **Open** for this board. For SWD,
   `coreone/swd-flash.sh` runs `coreone/h5/check-rdp.sh` immediately before each write,
   including a restore. If the check fails or cannot read the state, stop.
2. You have a verified, restorable backup of the complete factory image for this board,
   including its bootloader. Confirm this yourself before replacing it. The product-state
   check cannot verify your backup.

The [legacy USB DFU notes](h503_dfu_flashing.md) do not establish equivalent checks.
Do not use them to write or restore an image.

### Image and power checks

- **Never mass-erase** either MCU.
- F427 coexist needs a valid 512-byte descriptor; the tooling builds it (a raw image to
  0x08020200 is rejected by the bootloader as error #31608).
- **One flash, then confirm it boots** before any second flash (back-to-back SWD writes
  trap the chip mid-reset; only a power-cycle recovers).
- **An F427 image goes only to the address it was linked for.** The three layouts (no
  bootloader at `0x08000000`, behind Katapult at `0x08008000`, behind Prusa's bootloader at
  `0x08020200`) all start with a valid stack pointer, so `swd-flash.sh` and
  `flash-noboot.sh` ask `swd-image-check.py`: the `.layout` file that `build.sh` writes next
  to each image says where it was linked (and of which file that is said, by SHA-256); for
  an image without one, the image's own vector base is looked for in it. Vectors that point
  outside the image at the address of the write (linked for another address, or cut short), a
  handler without the Thumb bit (both checks are in `firmware_image.py`, as for a `.bbf`), or an
  image whose layout cannot be told, stop the script before the probe is used.
  `SWD_ALLOW_UNVERIFIED=1` is for an image that is not a Klipper build and that you know belongs
  there. The same holds for the H503: `klipper-h503-noboot.bin` and the combined image of `h5/build-autoboot.sh` go to
  `0x08000000`, and `klipper-h503-puppy.bin` - the app behind the puppy bootloader, for
  RS-485 - is refused there: it would overwrite the bootloader.
- The H503 is powered only by the F427's PG2 rail — don't reset the F427 mid-H503-flash.

---

## Verification on the original hardware

1. Two tested H503 boards reported an Open product state. This observation does not
   establish the state of any other board or validate the legacy DFU procedure.
2. **Stock puppy bootloader accepts our UNSIGNED app over RS-485 — CONFIRMED.** Tested on a pristine
   factory **v297** bootloader: the full 122880 B `PUPPY_FLASH` + the salted-fingerprint `PUPPY_START`
   were both accepted (`fingerprint_match=1`, then it jumped to the app). This result
   applies to the tested hardware.
