# A PrusaSlicer profile for a Core One with INDX on Klipper

> Tried in the simulator (`coreone/test/indx/run_print_test.py`) and on the first printer, with
> PLA: a Benchy cut into a checkerboard of four tools (2026-12-13, 886 tool changes, 5 h 41 min at
> 50 mm/s and 500 mm/s², no fault), and prints with all eight tools and 97 tool changes at the limits
> of the profile, 350 mm/s and 7000 mm/s², in about 35 minutes each.

Prusa's profile for the printer is written for Prusa's firmware: its start, tool change and end
g-code use commands that only that firmware has. This directory has those three sequences in a
form that Klipper with this fork takes, and a script that puts them into a configuration of
PrusaSlicer.

| File | What it is |
|---|---|
| `klipper_start.gcode`, `klipper_toolchange.gcode`, `klipper_end.gcode`, `klipper_before_layer.gcode`, `klipper_layer.gcode` | The g-code of the printer profile, in PrusaSlicer's own macro language |
| `coreone-indx-klipper.ini` | The ready-made printer profile, for PrusaSlicer to import |
| `make_bundle.py` | Makes that file out of Prusa's file of profiles |
| `make_profile.py` | Makes a configuration for Klipper out of one for Prusa's firmware |
| `make_multicolor_3mf.py` | Makes a model that is printed with several tools, to try tool changes with |

## The ready-made file

`coreone-indx-klipper.ini` is Prusa's printer profile **Prusa CORE One INDX 8T HF0.4 nozzle** with
all the changes of this page made. You don't need a command window for it.

1. PrusaSlicer needs Prusa's own profiles for the printer. If the CORE One INDX isn't in your list of
   printers yet, add it with **Configuration** > **Configuration Wizard**.
2. Open [coreone-indx-klipper.ini](coreone-indx-klipper.ini) and click the button that downloads the
   raw file (an arrow, at the top right of the text).
3. In PrusaSlicer, choose **File** > **Import** > **Import Config Bundle** and open that file.

PrusaSlicer now has the printer **Prusa CORE One INDX 8T HF0.4 nozzle (Klipper)** and has selected
it. Keep using Prusa's print and filament profiles.

> Tried with PrusaSlicer 2.9.8 from the command line (2026-12-30): with this profile in its
> configuration folder, PrusaSlicer comes to the same 381 settings as with the configuration that
> `make_profile.py` makes, and a plate that was sliced with it printed in the simulator.
> The import in PrusaSlicer's window was tried on a Mac (2026-12-31), with the simulator's copy of
> the file: it added the printer and the connection to the simulator.

If a new release says that this file or the g-code files have changed, import it again.

The file is a copy of Prusa's settings, from version 2.5.19 of their profiles: PrusaSlicer does
not let a profile of yours take the rest from Prusa's. When Prusa changes these settings, or when
one of the g-code files here changes, the copy stays as it was until somebody makes it again:

```
python3 make_bundle.py "<PrusaSlicer's configuration folder>/vendor/PrusaResearch.ini" coreone-indx-klipper.ini
```

(**Help** > **Show Configuration Folder** opens that folder.) That takes Prusa's settings but not
their g-code, which the files here replace: a change of Prusa's to that has to go into those files by
hand first. A third argument makes the file for another of Prusa's profiles, for example
`"Prusa CORE One INDX 4T HF0.4 nozzle"`. For the license, see
[below](#the-source-of-the-sequences-and-their-license).

The [simulator](../simulator/README.md) offers the same file with itself added as the printer to
send to.

## By hand, in PrusaSlicer

You don't need a command window for this. It makes the same changes as the script below, which made
the first printer's profile. **Doing it by hand hasn't been tried yet.** The names are those of
PrusaSlicer 2.9.8.

1. In PrusaSlicer, choose Prusa's printer profile for the Core One **INDX** with your nozzle. Switch
   the mode at the top right to **Expert**.
2. Open **Printer Settings** > **Machine limits** and set **How to apply limits** to **Use for time
   estimate**.
3. Under **General**, set **G-code flavor** to **Klipper** and turn off **Supports binary G-code**.
4. Under **Custom G-code**, replace the whole text of these five fields. Open each file, click the
   button that copies the raw file (two small squares, at the top right of the text), click into the
   field, select all of its text, and paste:

   | Field | File |
   |---|---|
   | **Start G-code** | [klipper_start.gcode](klipper_start.gcode) |
   | **End G-code** | [klipper_end.gcode](klipper_end.gcode) |
   | **Before layer change G-code** | [klipper_before_layer.gcode](klipper_before_layer.gcode) |
   | **After layer change G-code** | [klipper_layer.gcode](klipper_layer.gcode) |
   | **Tool change G-code** | [klipper_toolchange.gcode](klipper_toolchange.gcode) |

5. On the same page, replace the text of **Color Change G-code** with `M600`, and the text of **Pause
   Print G-code** with `PAUSE`.
6. Save the profile under a new name, for example with "(Klipper)" at the end. Prusa's profile stays as
   it is.

**To check it:** slice something small, export the G-code, and open the file in a text editor. You
should be able to read it, and one line should start with `SET_PRINT_STATS_INFO TOTAL_LAYER=`.

Keep using Prusa's print and filament profiles. If a new release says that these files have changed,
repeat step 4.

## Making the profile with the script

Export the configuration that you print with on Prusa's firmware (printer, print and filament
profile in one file), and convert it:

```
PrusaSlicer --printer-profile "Prusa CORE One INDX 8T HF0.4 nozzle" \
    --print-profile "0.20mm Balanced ★ @COREONEINDX HF0.4" \
    --material-profile "Generic PLA @COREONEINDX HF0.4" --save prusa.ini
python3 make_profile.py prusa.ini klipper.ini
```

("File > Export > Export Config" of PrusaSlicer writes the same kind of file.) Then either slice
with it from the command line (`PrusaSlicer --load klipper.ini --export-gcode model.3mf`), or
load it with "File > Import > Import Config" and save the printer profile that comes up under a
name of its own. The print and filament profiles of Prusa stay as they are: only the printer
profile differs.

What `make_profile.py` changes: the five g-code settings above, `gcode_flavor` (Klipper),
`binary_gcode` (off: Klipper reads text), `machine_limits_usage` (PrusaSlicer does not write
limits for Klipper), and the g-code of a pause (`PAUSE`) and of a colour change (`M600`).

**Layers, a pause and a colour change.** The start g-code tells Klipper how many layers the
print has and the g-code of a layer change which one is printed
(`SET_PRINT_STATS_INFO TOTAL_LAYER=`, `CURRENT_LAYER=`): Mainsail shows "layer 12 of 80", and
its `SET_PAUSE_AT_LAYER LAYER=<n>` and `SET_PAUSE_NEXT_LAYER` (mainsail.cfg) pause the print
there - before the first move of that layer. One that the print doesn't reach is cleared when
the print is over, so it doesn't pause the next print; set while nothing prints, it is for the
next print, unless you set it in the first seconds after a print (at most 5), before the
printer has seen that the print is over: then it is cleared with that print, and the console
says so. PrusaSlicer's "Add pause print" at a layer
writes `PAUSE`, and its "Add colour change" writes `M600`. In this port `M600` is a pause as
well. A printer whose configuration has a macro of that name gets what the macro does: the one
of [coreone/macros](../macros/README.md) unloads the tool that prints at the waste bin, asks for
the new filament, loads, purges and goes on. There is nothing that pauses at a height: a layer is what the
print status knows.

## A print that shows the tool offsets

`make_multicolor_3mf.py --checker NX,NY,NZ` cuts a model (`--stl`) or a block (`--block X,Y,Z`)
into cells that take turns between the tools along X, Y and Z, like a chess board in three
directions:

```
python3 make_multicolor_3mf.py block.3mf --block 40,40,4.8 --tools 1,2 --checker 2,2,2
python3 make_multicolor_3mf.py benchy.3mf --stl 3DBenchy.stl --tools 1,2 --checker 2,2,4
```

Two cells that touch never have the same tool, and every tool gets a cell with some of the model
in it - where that can not be done (more tools than cells, for one, or a model that leaves the
cells of a tool empty) the script says so and writes nothing. Tools and cells are whole numbers from
1 up, a size is three numbers over 0, and `--center X,Y` (where on the bed the middle of the model
goes) is two numbers. The output is a file of its own, not the `--stl` file. An `--stl` file (binary
or text) that is not whole, for one with a corner of a triangle missing, is refused with the place
where it breaks off, and an output that is there stays as it was. It prints which tools
each band of cells along Z has something to print for: a band of `NX` by `NY` cells has room for
that many at
most, so with two tools every layer has both, and with more a layer has some of them. A nozzle
that is not where its offset says shows where two cells meet: a seam across X has a step along Y on the walls that it crosses (and a gap
or a ridge along X in the seam itself), a seam across Y the other way round, a seam between two
heights shows both as a ledge around the model. Z shows on the bottom and on the top, where
cells of both tools lie side by side at one height: one of them pressed flatter into the sheet,
one higher under a finger. The block of the first line is 24 layers with a tool change in each
(about half an hour at 50 mm/s); it has no overhang, so it says nothing about the print fan -
the model of the second line does.

## What the sequences do

They are Prusa's, step for step, with these differences:

- **Left out of this profile**: the checks of printer and firmware (`M862.2` to `M862.6`,
  `M115 U`), the print area (`M555`: the mesh gets its area as parameters), stuck filament
  detection (`M591`), the chamber (`M141`, `M191`), the driver mode of the extruder (`M569`)
  and `G29 G`. Some of them are not Prusa's alone: a file sliced with Prusa's profile still gets
  the check of the printer model (`M862.2`, `M862.3`: `[indx_model]`, a warning for a file of
  another printer), the print area for the mesh (`M555`, `[indx_gcode]`), the switch of the
  stuck filament detection (`M591`: `[indx_stuck_filament]`) and the chamber
  (`M141`, `M191`: `[chamber_cooling]`), all in the stock configuration of `coreone/config`.
  The others do nothing there: `[indx_gcode]` takes them without a word, and `M115 U` is
  Klipper's `M115`, which reports its version. (PrusaSlicer writes an `M141` with the chamber
  temperature of the filament profile into every file by itself, also with this profile:
  `[chamber_cooling]` acts on it, and without that section it does nothing.) The table in
  "Printing from PrusaSlicer" of `coreone/docs/INDX.md` lists what each command does.
- **The vent of the chamber** is moved by Prusa's firmware itself at the start and at the end of
  a print. Here the start g-code names the filaments of the print (`CHAMBER_VENT
  PRINT="PLA,ASA,"`, after the first home), the end g-code says that it is over, and
  `[indx_chamber_vent]` of the printer configuration does the rest. Without that section both
  lines do nothing.
- **`M862.1`, the check of the nozzles, is Prusa's and is kept**: with `[indx_nozzles]` in the
  printer configuration a file that was sliced for another nozzle than a tool has (diameter,
  high flow, an abrasive filament in a nozzle that is not hardened) is stopped before anything
  is heated, and a tool whose nozzle was changed since its offsets were measured is told.
  Without that section the lines do nothing. See "The nozzle of each tool" in
  `coreone/docs/INDX.md`.
- **`SHEET_CHECK`, the check of the build sheet**, is this fork's too. The start g-code names the
  material that begins the print and the others, and the print ends before anything is heated or moved if
  the first one isn't for the sheet that was selected with `SET_SHEET`, or needs a glue stick on it. It
  also sets the Z offset of that sheet. It needs a `[sheets]` section, which is off in the `printer.cfg`
  of `coreone/config`; without it the line does nothing. See "The build sheet of a print" in
  `coreone/docs/INDX.md`.
- **`FILAMENT_CHECK`, the check of the filaments**, is this fork's. The start g-code names the
  filament type of each tool that the print uses (`FILAMENT_CHECK TOOL=0 MATERIAL="PCTG"`), and a
  tool that is recorded with another material ends the print before anything is heated or moved.
  Without it, a file that is printed straight from PrusaSlicer ("Upload and Print") is only found out
  by its extrusion: a screen that compares the materials before a start never gets to ask. It needs
  the `[filaments]` section of the printer configuration (`printer.cfg` of `coreone/config` has it);
  without that section the lines do nothing. Files that are already sliced don't have the lines:
  slice them again with the new profile. See "The filament that a file was sliced for" in
  `coreone/docs/INDX.md`.
- **`M574` and `M573 R` are Prusa's, and here they do something**: with
  `[indx_pressure_advance]` in the printer configuration (`machine.cfg` has it) the pressure
  advance of every tool of a print is measured with the load cell, in the waste bin, when the
  tool is first picked (under a minute a tool), and used in the place of the filament's `M572`.
  Without that section both do nothing. See "Pressure advance calibration" in
  `coreone/docs/INDX.md`.
- **The bed goes down by 50 mm at the end, and to 100 mm below the nozzle at least**, after the
  tool is parked and the head is out of the way, so that the sheet can be taken out: under a low
  print the docks are in the way of it otherwise. Prusa's profile for the Core One without INDX
  has the move by 50 mm ("Move bed down"); its profile for the INDX stops 1 mm above the print.
  Here it ends
  2 mm short of the end of Z, and is left out for a print that reaches up there: the offset of
  the last tool and the mesh are added to where the g-code says, and a move past the end of an
  axis is an error.
- **A print that is cancelled** does not get to its end g-code. With Mainsail's macros
  (`mainsail.cfg`) and the ones of [coreone/macros](../macros/README.md) the bed goes down then as
  well and the vent of the chamber is closed, and a pause parks over the back of the bed:
  Mainsail's default, 5 mm from the ends of X and Y, is behind the waste bin on this printer.
- **`INDX_RETRACT_FOR_PROBING` before the mesh and `INDX_AUTO_RETRACT` at the end**: Prusa's
  firmware empties a nozzle before it probes and pulls the filament back after a print by
  itself; here the g-code asks `[indx_auto_retract]` for it.
- **The tool offsets are not measured** at the start of a print (`G427` in Prusa's profile):
  the offsets are the ones of the printer configuration. Measure them before, with
  `INDX_TOOL_OFFSET_CALIBRATE` and `SAVE_CONFIG` (see `coreone/docs/INDX.md`); the sensor is
  reached with Prusa's firmware on the extension board as well (`[stock_tool_offset_sensor]`).
  It takes about five minutes for two tools, with nozzles that are cleaned and cooled to the
  probing temperature first, which is why the start g-code does not do it for every print.
- **The nozzle that probes the mesh is cleaned first** (`INDX_CLEAN_NOZZLE FOR_PROBING=1`):
  purged, wiped on the brush while what is on it is soft, and cooled to the temperature that
  its filament is probed at in `[filaments]` - 150 °C for PLA, where Prusa's `M109 R{probe_temp}`
  has 170. In Prusa's start that cleaning is a part of `G427`; without it the nozzle left a dot
  of filament at every point of the mesh on the first printer (lighter ones once the filament
  was pulled back before the mesh, but dots). It takes about two minutes and one purge.
- **The mesh** is one `BED_MESH_CALIBRATE` over the part of the bed that the first layer is on
  (four to seven points each way), where the firmware has four `G29`.
- **The lock of a tool that was picked** is tightened with `INDX_FINISH_LOCK`, where Prusa's
  profile has `G1 E1.6`. That extrusion comes while the nozzle is still below the lowest
  temperature for extruding: Prusa's firmware drops such a move, Klipper stops the print for it.
- `M190 S` for `M190 R`, `SET_STEPPER_ENABLE STEPPER=extruder ENABLE=0` for `M84 E`, `M400` for
  `G4 S0`, `G28 X Y` for `G28 XY`, and at the end `M84` for all motors.
- **Accelerations.** PrusaSlicer does not write the machine limits of a profile for Klipper, so
  the start g-code has the `M201` that sets the limit of the acceleration. With `[indx_gcode]`
  that limit, and the `max_accel` of the printer configuration, are what the `M204` of the
  print can not go beyond; Klipper by itself takes an `M204` for the acceleration whatever its
  configuration says. A printer that is set up to move slowly stays slow, and the time that
  the slicer estimates is then too short.
- **Speed and flow.** The start and the end g-code set both to 100 % (`M220`, `M221`), so that what
  somebody changed on a screen for one print is not in the next. `[indx_gcode]` does that as well,
  and sets the Z offset (`SET_GCODE_OFFSET Z=`, the "Live Z" of a screen) back to 0 before each print
  (with `[sheets]` to that of the active sheet).
  If all of your prints need one, put it into the start g-code, after `G28 Z`.

Kept as they are, and so needed in the printer configuration: `T<n>` and `P0` with `S`, `L` and
`D`, `G27 W3` (to the dock, with the filament pulled back on the way), `G12` and `G750`
(`[indx_nozzle_cleaner]`), `M109` with `R` and `C`, and from `[indx_gcode]` `M906 P` (the current
of the extruder for a purge), `M201` and `M204` (above) and `M572` (pressure advance, which
Prusa's filament profiles set as well) and `M106 P6` (the fan of the docks). The `M573 R` that
those profiles write after their `M572` is `[indx_pressure_advance]`'s (above); only without that
section does `[indx_gcode]` take it, for nothing.

**The fan of the docks** is run by the layer g-code, as in Prusa's profile: for a print with
more than one tool, at full speed from the second layer if PLA, PVA, BVOH, PVB or a flexible
filament is in it, else at `S100` from the fourth layer if PETG, CPE or PCTG is; not for a print
with one tool, and not for other materials. The end g-code turns it off. Without `[indx_gcode]`
Klipper takes `M106 P6` for the print fan.

## What the printer configuration needs

Besides the sections of `coreone/docs/INDX.md` ("Configuration", "Z homing and bed leveling"):

```ini
[extruder]
# A purge is a lot of filament on a short way
max_extrude_cross_section: 50
max_extrude_only_distance: 100

[exclude_object]        # PrusaSlicer names the objects of a print for Klipper
[gcode_arcs]            # Prusa's print profiles have "arc fitting" on: G2 and G3
resolution: 0.1
[indx_gcode]
[indx_auto_retract]     # an empty nozzle for the mesh, and after the print
[fan_generic dock_fan]  # the fan of the docks, see "Printing from PrusaSlicer" in INDX.md
pin: PE11
[virtual_sdcard]
path: ...
[pause_resume]
[heater_bed]
...
```

## The source of the sequences, and their license

The g-code files here are derived from Prusa Research's profile for the printer: PrusaSlicer's
"PrusaResearch" settings bundle, version 2.5.18, printer "Prusa CORE One INDX 8T HF0.4 nozzle".
They are Prusa Research's work with the changes listed above. The ready-made profile has the
settings of version 2.5.19 and the g-code of these files.

That bundle (`PrusaResearch.ini`) is part of PrusaSlicer's source tree
(`resources/profiles/`), which is distributed under the GNU AGPLv3; the version that has the
INDX printer is a later one of the same file, which PrusaSlicer downloads from Prusa's settings
repository, and that repository states no license of its own. The g-code files of this
directory (`klipper_*.gcode`), the ready-made profile (`coreone-indx-klipper.ini`), and the print
that was sliced with them (`coreone/test/indx/print_two_tools.gcode`) are passed on under the terms of the
[GNU AGPLv3](LICENSE.AGPL-3.0) on that understanding. The scripts are under the GNU GPLv3, as the rest of this fork.
