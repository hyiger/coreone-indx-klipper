# coreone-firmware — a Klipper fork for the Prusa Core One+

> **About this file.** It comes from
> [coreone-firmware](https://github.com/packerlschupfer/coreone-firmware), the Core One port
> that this repository (`coreone-indx-klipper`) is built on, and describes that port: what it
> adds to Klipper and how it is built and flashed. That part holds here as well. Where this
> repository differs — its history, its releases, where the host runs — a note says so. For
> what this repository adds, see [README.md](README.md) and `coreone/docs/INDX.md`.

This repository is a **fork of [Klipper3d/klipper](https://github.com/Klipper3d/klipper)**
carrying the open-firmware port for the **Prusa Core One+** (STM32F427 xBuddy + STM32H503
xBuddy-extension). It is the single source of record for the port — the host (klippy) extras
**and** the MCU firmware live here together, on a pinned upstream base (in the original as a
**single squashed commit**; see [History model](#history-model) for this repository).

## What's in the fork
- **Base:** vanilla Klipper **v0.13.0-699** (`c707dd19214709dc23684b254a68e3bf69e4cfb3`), with
  eleven later fixes of upstream (listed in [CHANGES.md](CHANGES.md) under "Host timing").
- **What the port contains** (logical groupings — these are *not* separate commits in the
  original's public log):
  - vendored STM32H5 HAL/CMSIS for the H503
  - STM32F427 + STM32H503 platform support
  - HX717 load cell as Z-probe + extruder filament sensor
  - ILI9488 colour TFT display (SPI6 TX-DMA)
  - StallGuard sensorless homing, MSCNT homing + crash detection
  - phase-stepping (open-loop TMC2130 XDIRECT phase execution + cogging compensation)
  - PuppyBus RS-485 link to the H503 (used to *flash* it; at runtime the H503 is a
    second Klipper MCU on its own USB) + TCA6408A I/O expander
  - belt tuning, build sheets, soft cancel, mesh progress
  - INDX tool head support, tool changing, tool offset calibration, hotend temperature model and
    screen — added in this repository, not part of the original. Work in progress: it runs on
    one Core One with INDX since 2026-12-10, parts of it in simulation only — see
    `coreone/docs/INDX.md`
  - build wiring (Kconfig/Makefile) + `coreone/` build & flash tooling
- **Deliberately NOT in the fork:** printer *configuration* (`printer.cfg`, `boards/xbuddy.cfg`,
  `h5/extension.cfg`). Those carry the real serials and live host-side — for the original in
  **`coreone-host`** (ansible), which knows nothing of INDX — so this fork stays secret-free.
  What every Core One with INDX has in common is in the repository: the machine in
  `coreone/config` and the macros in `coreone/macros`, to be included from the `printer.cfg` of a
  printer.

## History model

**This repository** keeps its history: the commits of the original up to `de91147e`
(2026-11-28) are the base of `main`, and every change since is a pull request merged with a
merge commit. `main` is never force-pushed, and `CHANGES.md` names commits by their hash.
A release has the tag `v<Klipper version>-indx.<number>`. The rest of this section describes the
original.

The original's public log is deliberately **one commit** on top of the pinned base, not per-commit history. It is squashed on each release so that internal codenames and review labels never appear in a public repository. The pre-squash per-commit history is preserved on the branch `backup/pre-squash-42`, so the collapse is reversible.

Each release is an **immutable tag** (`v0.13.0-core-one.1`, `.2`, …) at its own squashed commit, with release assets attached to that tag. Tags are never moved, so a pinned tag always matches the binaries published against it. Sort tags with `git tag --sort=version:refname`; plain lexical sort mis-orders them past `.9`.

`main` is force-pushed on each release. If you fork, **base your work on a tag**, not on `main`.

## Build & flash
The `coreone/` directory holds the reproducible build/flash tooling:
- F427: `coreone/.config` → `make`; pack with `coreone/pack-bbf.sh` (needs a venv — see
  `coreone/requirements.txt`). For a Core One with INDX `coreone/build-release.sh` does both
  (`build.sh indx`, then `pack-bbf.sh`). A tag `v<Klipper version>-indx.<number>` makes GitHub
  build that file and the SD card image of the Raspberry Pi (`coreone/image`), and put them into a
  draft of a release (`.github/workflows/coreone-release.yaml`).
- H503: `coreone/h5/build-h5.sh` (everything it builds from is in the tree) /
  `coreone/h5/build-autoboot.sh` (needs the Prusa puppy bootloader source). Not needed for a
  Core One with INDX as this repository runs it: there the H503 keeps Prusa's firmware.
- Flashing: `coreone/flash.sh <profile>` (SWD / DFU / BBF / RS-485). See
  `coreone/docs/OWNERS_GUIDE.md`.

Prebuilt H503 images are **not committed** (they embed a version string and would drift from
source); build them with the scripts above, or download them from the matching **GitHub Release**
of the original (the releases of this repository have none).

## Deployment
(As the original has it. On a printer of this repository the host's `~/klipper` is updated by
`coreone/install.sh`, which also pins the version in `moonraker.conf`, not from Mainsail's
update manager: see [coreone/docs/INSTALL.md](coreone/docs/INSTALL.md#updating).)

The Pi clones this fork at `/home/pi/klipper` and tracks it via Moonraker
`[update_manager klipper]` (`git_repo`, `primary_branch: main`). Because it's a real fork with a
clean tree, Mainsail shows it up-to-date — no more "dirty". Pi provisioning (clone + any deploy
key) lives in `coreone-host`.

## Maintaining the fork
(In this repository a change is a pull request against `main`, merged with a merge commit;
the rule about overlays holds as it stands.)

- **Changes to the port** go here (edit `main`, commit, push). The Pi picks them up via
  `update_manager`. Do **not** re-introduce an overlay/apply-script — that's the divergence this
  fork was created to end.
- **Upgrading to newer upstream Klipper** is a normal `git rebase` onto the new tag, then
  rebuild + reflash both MCUs from the new base (host↔MCU versions must agree), then let the Pi
  pull. Sequence the reflash and the Pi pull in one printer-idle window to avoid version skew.
