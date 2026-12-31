# F427 isolated bring-up configs

These are **single-purpose, minimal** Klipper configs used during Phase-2 hardware
bring-up to exercise one subsystem at a time (SPI comms, motion, sensorless homing,
extruder driver) without the full machine. They were written as throwaway snapshots,
so treat them as **scratch tools, not the source of truth**.

> **Canonical hardware = `../boards/xbuddy.cfg`** (consumed via `../printer.cfg`).
> If a value here disagrees with `xbuddy.cfg` — currents, SGT, rotation_distance,
> position_endstop, chopper timing, the ADC fix — `xbuddy.cfg` is right. Do **not**
> copy values out of these test files into the real config. The normal bring-up
> runbook (`../../docs/klipper_f427_bringup.md`) uses `printer.cfg`, not these.
>
> In this repository `xbuddy.cfg`, `printer.cfg` and the `klipper_*.md` docs named here are not
> there: they belong to the original port. The machine of a Core One with INDX is in
> [`../config/`](../config/README.md).

## Files

| File | Purpose | Notes |
|---|---|---|
| `tmc-spi-test.cfg` | Prove SPI3a + CS wiring — `DUMP_TMC` each driver. No motion. | low current, dummy `^PG2/3/4` endstops |
| `motion.cfg` | Basic per-axis motion via `FORCE_MOVE`/`G1`. | near-duplicate of `corexy.cfg` |
| `corexy.cfg` | CoreXY direction check (an 'X' move turns both motors). | + `[force_move]` |
| `etmc.cfg` | Extruder TMC driver — `DUMP_TMC STEPPER=extruder` + jog. | |
| `estall.cfg` | **Loadcell clog detector + HX717 channel interleave.** Arms `[estall_detect]`, verifies ch A (e-stall) + ch B (presence) stay live together, trips the FIR on a hand-induced force edge. | **placeholder HX717 pins** — fill from `xbuddy.cfg`; in-file bench procedure |
| `homing.cfg` | **Sensorless X/Y homing + live SGT tuning.** Has the **`diag1_pushpull` fix** and the verified `SGT X=1/Y=0`. | the one to trust for homing |
| `sensorless.cfg` | **SUPERSEDED** — broken early snapshot; redirects to `homing.cfg`. | do not use |
| `puppybus.cfg` | RS-485 extension first-contact probe. | abandoned approach (`../../docs/klipper_puppybus.md`) |
| `indx/` | Tests of the INDX tool head support against a simulated head — no printer needed. | see `indx/README.md` |
| `shaper_golden/` | Checks of the input shaping on the micro-controller against known results. | see `shaper_golden/README.md` |
| `check_install_test.sh` | `../host/check-install.sh` (`install.sh --check`): what it says, and its exit code, for a printer that is right and for each thing that can be wrong. | stand-ins for Moonraker, the web server and `/sys` |
| `install_version_test.sh` | Which release `../install.sh` takes when none is named. | release lists from a file |
| `install_update_test.sh` | An update with `../install.sh`: an older installer hands over to the new one, which updates Dockside and the services of Filament DB; one that is cut off, by a full card or with git killed; and the installer's commands that the check advises, typed as it says them. | stand-ins for Moonraker, sudo, systemctl and git |
| `install_dockside_test.sh` | Dockside in an update: `../host/dockside-web.sh`, also with a full disk or a checkout that is cut off, and the installer's Dockside step. | a Dockside repository of its own |
| `filament_db_test.sh` | `../host/filament-db.sh`: connect, on, off, forget and state, what `remove` leaves of Moonraker's list of services, and what `install` and `update` do. | no root, no Podman, no network |
| `filament_db_bridge_test.py` | `../host/filament_db_bridge.py`: the inventory it makes, the bridge as a Moonraker agent, and the record of each print, also of one whose job number Moonraker has used before. | Python only |
| `nfc_reader_test.py` | `../host/nfc_reader.py`: what an OpenPrintTag says, and a reader that is unplugged and whose tags are taken away. | a stand-in for `pcscd`; Python only |
| `nfc_reader_install_test.sh` | `../host/nfc-reader.sh`: what `install` and `remove` do. | stand-ins for apt-get and systemctl; no root, no reader |
| `swd_flash_test.sh` | What `../swd-flash.sh` refuses before it touches a probe. | a stand-in for openocd; Linux |
| `ci_suites_test.py` | Every suite of `indx/run_tests.sh` runs in exactly one CI job, and every test function of its tests is called. | |
| `dump_tmc.py` | Helper to dump TMC2130 registers. | |

## Known staleness (why xbuddy.cfg wins)
- **Currents** vary (0.5 / 0.70) — these were torque experiments; verified run
  currents are X 0.55 / Y 0.45 / Z 0.6 / E 0.45.
- **No chopper timing** (`CHOPPER_PRUSAMK3_24V` → TOFF3/HSTRT5/HEND1) and **no ADC
  sample-time fix** — both live only in the real build. Sensorless SGT tuned on a
  test config may shift once those are in.
- Several **headers were copy-pasted** ("SPI comms test"); the table above is
  authoritative over any in-file header.
</content>
</invoke>
