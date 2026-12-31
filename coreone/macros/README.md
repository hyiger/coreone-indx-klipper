# Macros for a Core One with INDX

Filament, the filament change in a print, the cold pull and what else a printer of this port is
used with day by day: g-code macros for the printer's configuration, with prompts in Mainsail.
They are the ones that the first printer runs.

## Setting them up

In `printer.cfg`, after Mainsail's own macros:

```ini
[include mainsail.cfg]
[include ../../klipper/coreone/macros/indx.cfg]

[force_move]
enable_force_move: True

[save_variables]
filename: ~/printer_data/config/variables.cfg
```

The path goes from the directory of `printer.cfg` to the checkout that Klipper runs from, so
that the macros are always the ones that belong to the code. (It is the one of a MainsailOS
installation; an absolute path does as well.) `[force_move]` and `[save_variables]` only if the
configuration does not have them yet.

They need the INDX sections of [INDX.md](../docs/INDX.md) - `[indx_toolchanger]`,
`[indx_gcode]`, `[indx_nozzle_cleaner]`, `[indx_auto_retract]`, `[filaments]` - and the
`[homing_override]` described there ("A home that is safe to start").
`[indx_filament_sensors]`, `[indx_nozzles]` and `[indx_chamber_vent]` are used if they are there
(`autoload.cfg` and the change after a runout need the sensors).

- **To change something, do not edit the files here**: the next update of the checkout would
  stumble over it. A section of the same name in `printer.cfg` after the include changes the
  options that it has and leaves the rest, for example
  ```ini
  [gcode_macro AUTOLOAD]
  variable_enabled: False
  ```
- **To leave files out**, include the ones you want instead of `indx.cfg`, as in
  [Only some of the files](#only-some-of-the-files).
- **A filament that runs out** starts the filament change, `M600`, unless a second spool is joined to
  that tool (`M864`, or Dockside before the print) and has filament of the same material: then the print
  goes on with that one. Both are set
  in `machine.cfg` of `coreone/config`. "A spool join on a runout" in
  [INDX.md](../docs/INDX.md#a-spool-join-on-a-runout) shows how to change it.
- **A filament that is stuck** (a tangled spool, or a nozzle that is partly clogged) pauses the
  print and says which tool it is and what to check, with `_FILAMENT_STUCK` of `filament.cfg`. So does **a tool that feeds nothing** when it purges,
  with `_FILAMENT_EMPTY`, which offers to load it again. Both are off until you switch them on:
  see "Stuck filament" in [INDX.md](../docs/INDX.md#stuck-filament).
- **The heat break fan** on the head keeps the filament above the nozzle cold. When it doesn't
  turn for ten seconds in a print, `_HEATBREAK_FAN_STALLED` of `filament.cfg` pauses the print and turns
  the nozzle off. Check the fan for debris, then its wiring. `RESUME` heats the nozzle again. This
  is on: see "Heat break fan" in [INDX.md](../docs/INDX.md#heat-break-fan).
- **The printer beeps** when a print stopped by itself and needs you, once when it is done, and
  when it has worked for a while and now waits for your answer or your hand, as in a load.
  `BEEPER ENABLE=0` switches that off: see "Beeper" in [INDX.md](../docs/INDX.md#beeper).

### Only some of the files

Include them in place of `indx.cfg`, after `mainsail.cfg`, with `client.cfg` and `filament.cfg`
first. The least that works:

```ini
[include mainsail.cfg]
[include ../../klipper/coreone/macros/client.cfg]
[include ../../klipper/coreone/macros/filament.cfg]
[include ../../klipper/coreone/macros/cancel.cfg]
```

`client.cfg` makes `_AFTER_CANCEL` of `cancel.cfg` the macro that Mainsail's `CANCEL_PRINT`
runs. Without `cancel.cfg` that is an unknown command at every cancel (Klipper says so and goes
on), and nothing is done after a cancel: the bed stays where it is. To leave `cancel.cfg` out,
take the hook away, after the includes:

```ini
[gcode_macro _CLIENT_VARIABLE]
variable_user_cancel_macro: ""
```

Then add what you want, with what it needs before it. Each file names that at its top
("Needs:"):

| File | Files before it | Sections |
|---|---|---|
| `client.cfg` | `mainsail.cfg`, `filament.cfg` (the moves of a pause by the printer); `cancel.cfg` for its cancel hook, or the hook taken away (above) | `[indx_toolchanger]`, `[indx_nozzle_cleaner]`, `[indx_model]`, `[filaments]` |
| `filament.cfg` | `client.cfg` (the pause pulls the filament 1 mm back, and `M600` counts on it) | `[respond]`, `[force_move]` with `enable_force_move`, `[indx_toolchanger]`, `[indx_gcode]` (it loads `[indx_model]`), `[indx_nozzle_cleaner]`, `[indx_auto_retract]`, `[filaments]`, `[save_variables]` |
| `tool_change.cfg` | `client.cfg` (a pause that comes while its question waits is told that the print is paused) | `[respond]`, `[pause_resume]`, `[indx_toolchanger]` |
| `cancel.cfg` | `mainsail.cfg`, `client.cfg`, `filament.cfg` | the INDX sections; `[indx_chamber_vent]` if there is one (without it the bed goes down and that is all) |
| `autoload.cfg` | `filament.cfg` | `[respond]`, `[indx_filament_sensors]`, `[filaments]`, `[save_variables]` |
| `cold_pull.cfg` | `filament.cfg` (its `_MACHINE_BEGIN` and `_MACHINE_END`: the park, the purge and the packing of the cold pull; its `_FILAMENT_PROMPT_OVER`: Abort and Finish; its `_FILAMENT_NO_MESH`: the last step after the idle timeout) | as `filament.cfg` |
| `idle_timeout.cfg` | `mainsail.cfg` (its `RESUME` heats the nozzle again) | `[respond]`, `[virtual_sdcard]` (its `M24` is wrapped) |
| `wastebin.cfg` | `mainsail.cfg` (the pause for a full bin turns the nozzle off, and its `RESUME` heats it again) | `[respond]`, `[save_variables]`, `[pause_resume]`, `[indx_toolchanger]`, `[indx_nozzle_cleaner]`; it has `[indx_waste_bin]` itself |
| `print_delay.cfg` | - | `[respond]`, `[save_variables]`, `[virtual_sdcard]`, `[indx_toolchanger]` (whether a print runs, also one that a host streams); `[indx_tool_mapping]` if there is one |
| `screen.cfg` | `filament.cfg`, `cold_pull.cfg` | the INDX sections, `[save_variables]` |
| `calibration.cfg` | - (with `wastebin.cfg` it also asks which bin there is) | `[respond]`, `[force_move]` with `enable_force_move`, `[save_variables]`, the `[homing_override]` of `machine.cfg`, the INDX sections |
| `selftest.cfg` | - | `[respond]`, `[save_variables]`, `[indx_selftest]`; `[indx_heater_selftest]` for the heater test |
| `setup.cfg` | `selftest.cfg` and `calibration.cfg` | `[save_variables]`; `[indx_setup]` for the parts that not every printer has (without it, the setup goes on to the calibration) |

The stock configuration has all of these sections: `machine.cfg` the INDX ones, `[force_move]`,
`[save_variables]` and `[homing_override]`; `mainsail.cfg` `[respond]` and `[virtual_sdcard]`; the `printer.cfg` of `coreone/config` `[filaments]`, and
`[indx_chamber_vent]` as a line to switch on. Where a file only looks whether a prompt of another
file waits, it does without that file: the table has the files whose macros are run.

## What there is

| File | Commands | On the first printer |
|---|---|---|
| `filament.cfg` | `LOAD_FILAMENT`, `UNLOAD_FILAMENT`, `CHANGE_FILAMENT` `[TOOL=<n>]`: the procedures of Prusa's firmware, in the waste bin. A flexible filament (TPU) is fed at half the speed and pulled out slowly, without the ram | yes; TPU simulated only |
| | `M600 [TOOL=<n>]`: the filament change in a print, also after a runout and for a colour change from the slicer. With `TOOL` only if that tool is in the head. Before the first layer the nozzle is cleaned and cooled for the bed mesh again after it (simulated only) | yes; `TOOL` simulated only |
| | `PURGE_FILAMENT`; `LOAD_ALL`, `UNLOAD_ALL`, `CHANGE_ALL` `[TOOLS=<n,n,...>]`. `LOAD_ALL` and `CHANGE_ALL` take one `FILAMENT=<material>` for all, or `FILAMENTS=<material,...>` and `SPOOLS=<spool_id,...>` with one entry for each tool | simulated only |
| `cold_pull.cfg` | `COLD_PULL TOOL=<n>`: a guided cold pull | yes |
| `autoload.cfg` | Filament that is pushed into an empty tool is offered to be loaded. With your filaments from Filament DB it asks for the vendor and the color after the material. `AUTOLOAD ENABLE=0` turns it off | yes, with vendor and color, and with a spool held to an NFC reader, from the printer's own screen too (2026-12-25) |
| `wastebin.cfg` | `WASTEBIN`: how full the waste bin is, by count. `WASTEBIN BIN=EXTENDED` once on a printer with the extended bin (150000 pellets and not 3000, as in Prusa's firmware), `WASTEBIN EMPTIED=1` after it was emptied. A full bin pauses a print once, after the purge that filled it, and asks; `WASTEBIN PAUSE=0` leaves that out ([A full waste bin](../docs/INDX.md#a-full-waste-bin)) | yes |
| `idle_timeout.cfg` | A print that is paused for long, by `PAUSE`, by `M25`, or by a host that said so (`HOST_PRINT STATE=pause`), keeps the bed and the motors on, and only the nozzle goes off. `M24` heats it again after `M25`, as `RESUME` does after `PAUSE` and `HOST_PRINT STATE=resume` after a host's pause, and so does the `RESUME` of a `PAUSE` (or `M600`) that follows the `M25` (`client.cfg` reads what `M24` noted). `RESUME` does not go on with the nozzle set below `min_extrude_temp`, except before the first layer, where the print had it that low: it goes on at that temperature | simulated only |
| `tool_change.cfg` | A line of a print that can't park or pick a tool, also after the printer's own tries, pauses the print and asks: **Try again** repeats the tool change and continues the print, **Cancel print** ends it. Without this file such a print is cancelled | on the printer on 2026-12-28 |
| `cancel.cfg` | After a cancelled print the bed goes down and the vent of the chamber is closed | yes (2026-12-17) |
| `print_delay.cfg` | `PRINT_AFTER FILE=<name> HOURS=<h>`: a print that starts later, with the tool mapping and the spool joins that it was set with (a print that starts before it has none of them). It starts the file with exactly that name, and with those tools, or not at all: the console says why, and nobody is asked to clear the plate first. One waits at a time: another `PRINT_AFTER` takes its place and says so, and `AFTER=<id>` (`printer["gcode_macro PRINT_AFTER"].id`, as a screen last saw it) refuses that. `SIZE=<bytes> MODIFIED=<time> SEEN=<time>` say which version of the file somebody has looked at, and no other one prints then ([how](../docs/INDX.md#how-it-works)). If another print ran since (also one that a host streamed), it asks whether the plate is clear. What would keep it from starting is refused right away: a file that can't be opened, a load, a filament change, a cold pull or a calibration that waits for an answer, or dock screws that are still tight from the calibration. A print that failed and is still loaded doesn't: it is closed when the delayed print starts | yes: a print that started later, and one that was taken back (2026-12-23) |
| `screen.cfg` | `SCREEN_HOME`, `SCREEN_PICK`, `SCREEN_PARK`, `SCREEN_MOVE`: what a touchscreen may send without knowing where the head is. `SCREEN_FEED`: filament by hand, up to 10 mm forth or 60 mm back (what is then as far back as after an unload counts as unloaded; `MAX_BACK=<mm>` refuses a pull that leaves it further back than that) | yes (2026-12-23); `SCREEN_FEED` simulated only |
| | `SCREEN_LIVE_Z Z=<mm> [JOB=<n>] [FROM=<mm>]`: the nozzle height of the print that runs, from 0.5 mm closer to the bed to 1 mm away from it (`Z=-0.05` is 0.05 mm closer than without). Not in a pause. If the nozzle can't go there (out of range), the height stays as it was, and so it does if it isn't `FROM` any more. The next print starts at 0 again | simulated only |
| | `_PRINT_CHECK JOB=<n> [STATE=<state>,...] [FAN=0]`: the first line of a screen's script that is for one print. The rest runs only if that print is still there, and stands as it is named. `JOBS=<n>`, `PAUSE=<n>` and `TOOL=<n> [TYPE=<material>] [CHANGES=<n>] [SENSOR=0\|1]` ask for no other print since, for the same pause, and for a tool that is still recorded as somebody saw it ([which commands need it](../docs/INDX.md#filament-sensors)) | simulated only |
| | `INDX_RELEASE_NOZZLE`: "Release stuck nozzle" of Prusa's menu, with prompts | simulated only |
| `calibration.cfg` | `CALIBRATE_PRINTER [STEP=<name>]`: every calibration of a new printer, one after the other, with questions: homing, docks, tools, height of the bed, filament sensors, waste bin, heater of the bed, nozzle offsets, vibrations. It saves after each step, and goes on by itself after the restart | yes: all nine steps from the printer's own screen, on the first printer (2026-12-18) |
| `selftest.cfg` | `SELFTEST_PRINTER`: the printer checks its boards, sensors, load cell and fans, and shows what it found; from there the heaters can be tested. Nothing moves | yes, with the heater test |
| `setup.cfg` | `SETUP_PRINTER`: the self-test, the parts that not every printer has (tool offset sensor, fan of the filter: found and switched on in `printer.cfg`) and then the calibration, for a new printer. A printer without a calibrated dock offers it by itself after a start | its parts one by one: the self-test, the search for the parts (the tool offset sensor found), the calibration. Not tried: a part switched on, the question after a start, all of it in one go |
| `client.cfg` | The settings of Mainsail's macros: where a pause parks (`pause_park` of `[indx_model]`, or a `custom_park_x` and `custom_park_y` of your own `_CLIENT_VARIABLE`), what a cancelled print runs. A print that is paused while its nozzle purges in the waste bin leaves the bin by the cleaner's way, and goes back in by it. The 1 mm that a pause pulls back and pushes forth is slower with a flexible filament (17.5 mm/s at most) | the settings; the way out of the bin and the speed for a flexible filament simulated only |

Each file says at its top what its commands do, and with which moves.

**The first time, stay beside the printer** with a hand on the reset button: the loads and the
changes take a hot nozzle into the waste bin. Calibrate the docks and find the cleaner
(`INDX_CLEANER_CALIBRATE`) before.

## Writing more of them

- A nozzle that is in the waste bin leaves it by `G12 S91` and nothing else
  (`printer.indx_nozzle_cleaner.in_cleaner` says whether it is there). A tool change knows that
  way, a `G1` does not: on the first printer a macro took a nozzle through the wall.
- A macro reads the state of the printer once, when it begins. What is true only after a move or
  a tool change belongs into a macro of its own that is called after it. A `[delayed_gcode]` is
  read when its time comes, also while another command runs: what it decides belongs into a macro
  that it calls.
- There is one prompt at a time. What comes up by itself looks first whether something else waits
  for an answer.
- After a command of a letter and a number klippy leaves the `=` at the value: `M600 TOOL=1`
  has `=1` in `params.TOOL`.
- The name of a macro has no digit after a letter unless it is a g-code (`_M600_X` is read as
  `_M600`).

They are tested in the simulated machine: `coreone/test/indx/run_tests.sh --suites
macro_filament,macros,macro_cancel` (see [the tests](../test/indx/README.md)).
