# INDX tool head support (work in progress)

Support for the Prusa / Bondtech **INDX** tool head on a Core One: Klipper talks to the head the
way Prusa's firmware does, and the head keeps running its **stock Prusa firmware**.

> ⚠ **One printer runs this, since 2026-12-10**: a Core One with INDX and eight tools, its
> extension board on Prusa's stock firmware. It homes, calibrates its docks and its tool offsets,
> changes tools and prints from PrusaSlicer. The longest print, in PLA, had four tools and 886 tool
> changes, none failed, at 50 mm/s and 500 mm/s² (2026-12-13); prints with all eight tools, also in
> PLA, ran at 350 mm/s and 7000 mm/s² since then. It has printed TPU too. On 2026-12-18 it ran the
> guided self-test, the heater test and all nine steps of the guided calibration from its own
> screen. The last column of the table says what has run there. Everything else has only run
> against a simulated head and machine (below) and is checked against Prusa's own sources. What one
> printer shows is not what another one does: read
> [Not yet verified on hardware](#not-yet-verified-on-hardware) before powering a head with this.

## What works

All of it runs in simulation. "On the printer" is the first printer, as of 2026-12-23.

| Function | How | On the printer |
|---|---|---|
| Head start-up | Bootloader handshake (address assignment, fingerprint, start application), fault register read-out | yes |
| Nozzle heater | `heater_pin: indx_head:heater` — Klipper sends the target, the head runs its own control loop | yes |
| Temperatures | `sensor_type: indx_head` — nozzle (compensated or raw), ambient (TPiS), board, MCU | yes |
| Print fan | `pin: indx_head:print_fan`; RPM of both fans reported | yes |
| Heat break fan | `[indx_heatbreak_fan]`: the head runs this fan by itself; when it doesn't turn while the nozzle is hot, the print is paused and the nozzle goes off — see [Heat break fan](#heat-break-fan) | the fan and its speed: yes; the pause: no |
| Other fans | `[indx_fan_watch]`: the print, dock, chamber or filter fan doesn't turn in a print though it is on: a message, and the print goes on — see [Other fans](#other-fans) | no |
| Load cell | `sensor_type: indx_head` for `[load_cell]` / `[load_cell_probe]`; trigger evaluated on the xBuddy | yes |
| Nozzle presence | `INDX_HEAD_QUERY_NOZZLE` | yes |
| Tool changing | `[indx_toolchanger]`: `T0`…`T7`, `P0`, per-tool temperature targets and offsets — see [Tool changing](#tool-changing) | yes: all eight tools picked, parked and printed with (2026-12-14) |
| Dock calibration | `INDX_DOCK_CALIBRATE` / `INDX_DOCK_ACCEPT` | yes, all eight docks |
| Z homing and bed leveling | Klipper's `[load_cell_probe]` and `[bed_mesh]` with the nozzle as the probe; nothing is probed with an empty head — see [Z homing and bed leveling](#z-homing-and-bed-leveling) | yes |
| Precise homing | `[corexy_home_refine]`: `COREXY_HOME` homes X and Y against the frame and then finds the place of the head to the microstep, from the phase of the motors — see [Precise homing](#precise-homing) | yes |
| Tool offset calibration | `[indx_tool_offset]`: `INDX_TOOL_OFFSET_CALIBRATE` / `G427` measure where each nozzle is — Z with the load cell on the bed, X and Y with the tool offset sensor — see [Tool offset calibration](#tool-offset-calibration) | yes, all eight tools (2026-12-18) |
| Tool mapping, spool join | `[indx_tool_mapping]`: `M863`, `M864` and `INDX_SPOOL_JOIN` — the tools of a g-code file taken from other docks, and a second tool that goes on when the first runs out — see [Tool mapping and spool join](#tool-mapping-and-spool-join) | yes (2026-12-23) |
| Filament sensors | `[indx_filament_sensors]`: the sensors of the eight tools, read from the extension board while the head is polled; a runout starts the filament change (`M600` of the stock configuration), or joins a spool or pauses the print — see [Filament sensors](#filament-sensors) | yes; a runout with `M600` (2026-12-15) and with a joined spool (2026-12-23) |
| Beeper | `[indx_beeper]`: the buzzer of the xBuddy, three short beeps when a print stopped by itself and needs somebody, a long one when it is done, a short one when the printer has worked and now waits for an answer or for a hand; `BEEPER` — see [Beeper](#beeper) | no |
| Stuck filament | `[indx_stuck_filament]`: the load cell sees the pull of the extruder at a filament that does not come from its spool, or that a tool feeds nothing in its purge, and the print is paused; `M591` — see [Stuck filament](#stuck-filament). **Off** in the stock configuration | the pull was measured with a filament held by hand, and it paused the print (2026-12-25) |
| Printing from PrusaSlicer | `[indx_gcode]`, `G27`, `M109 R`/`C` and a printer profile for Klipper in `coreone/slicer` — see [Printing from PrusaSlicer](#printing-from-prusaslicer) | yes, with up to eight tools (2026-12-14) |
| Automatic retraction | `[indx_auto_retract]`: the nozzle of a tool that is not printing is kept empty — the filament is pulled back after a purge and a print and before the bed is probed, and pushed forth before the next extrusion — see [Automatic retraction](#automatic-retraction) | yes, in the prints since 2026-12-12 |
| Nozzle cleaner | `[indx_nozzle_cleaner]`: `G12`, `G750`, `INDX_CLEAN_NOZZLE`, `INDX_CLEAN_TOOLS` — purging into the waste bin, wiping on the brush, and a nozzle that is cleaned before it is measured — see [Nozzle cleaner](#nozzle-cleaner) | yes: the bin, the brush, a purge |
| Tool offset sensor | `[tool_offset_sensor]`: Klipper is the Cyphal master of the CAN FD bus of the extension board, which now forwards its frames | no: the printer reads the sensor through the board's stock firmware (`[stock_tool_offset_sensor]`) |
| Temperature compensation | `[indx_hotend_model]`: corrects the head's nozzle reading for extrusion, fan and heating — see [Hotend temperature model](#hotend-temperature-model) | no |
| Thermal runaway check | The same section: a model of the nozzle, fed with the energy the head reports, stops a heater whose reading cannot be right | no |
| Screen | The tool in the head, the tools and their filaments, tool changes, dock calibration and errors on the printer's screen and in its menu — see [Screen](#screen) | the status screen and the knob, and the questions of macros: the whole guided calibration was answered there; of the menu little |
| Accelerometer | `[indx_accelerometer]`: the accelerometer of the head, for `[resonance_tester]` and the `ACCELEROMETER_*` commands — see [Accelerometer](#accelerometer) | yes: the input shaper of the first printer was measured with it |
| The nozzle of each tool | `[indx_nozzles]`: the diameter and the kind of the nozzle of every tool (`SET_NOZZLE`), held against what a file was sliced for (`M862.1`), and which tools have offsets of another nozzle — see [The nozzle of each tool](#the-nozzle-of-each-tool) | partly: `SET_NOZZLE`, `M862.1` and `STALE=1` (2026-12-14); not yet a 0.25 mm nozzle measured, or a print with another nozzle |
| Pressure advance calibration | `[indx_pressure_advance]`: the pressure advance of a tool, measured with the load cell while it extrudes into the waste bin (`M574`, `M573`, `INDX_PA_CALIBRATE`) — see [Pressure advance calibration](#pressure-advance-calibration) | yes, at the start of prints since 2026-12-17 |
| Self-test | `[indx_selftest]`: `INDX_SELFTEST` checks the boards, the temperatures, the load cell, the filament sensors and the fans without moving or heating anything, and `SELFTEST_PRINTER` asks and shows it — see [Self-test](#self-test) | yes, all five checks passed (2026-12-18) |
| Heater self-test | `[indx_heater_selftest]`: `INDX_HEATER_SELFTEST` heats the nozzle and the bed and says whether they behave — see [Heater self-test](#heater-self-test) | yes, the bed and a nozzle passed (2026-12-18) |
| The parts that not every printer has | `[indx_setup]`: `INDX_SETUP_DETECT` looks for the tool offset sensor and the fan of the filter, `INDX_SETUP_PART` switches them on in `printer.cfg` — see [The parts that not every printer has](#the-parts-that-not-every-printer-has) | the search: the sensor was found; switching a part on, no |
| Guided setup and calibration | `SETUP_PRINTER` and `CALIBRATE_PRINTER` (`coreone/macros/setup.cfg`, `calibration.cfg`): the self-test, the parts and the nine calibrations of a new printer, with questions on the printer's screen, in Dockside and in Mainsail | the nine calibrations from the printer's screen (2026-12-18); the setup in one go on a new printer, no |
| Telemetry | Bus statistics and tool change times in the status, and a collector with a Grafana dashboard that runs next to Klipper — see [Telemetry](#telemetry) | no |
| Chamber protection | `[chamber_protection]`: the fans of the chamber at full power from 60 °C, the print stopped and the heaters off from 65 °C, as Prusa's firmware does it — see [Head power](#head-power) | no |
| Chamber temperature | `[chamber_cooling]`: `M141` and `M191`, and the fans of the chamber run towards the target as Prusa's firmware runs them — see [Head power](#head-power) | yes: `M141` by hand (2026-12-15) and in a print (2026-12-17) |
| Chamber filtration | `[chamber_filtration]`: the fan of the filter for filaments that need it, in a print and for a while after it, `M147`, `M148`, and the hours of the filter — see [Head power](#head-power) | no |
| Chamber vent | `[indx_chamber_vent]`: the lever of the vent, moved with tool 3 (`M870`), open or closed by the filaments of a print as in Prusa's firmware — see [Head power](#head-power) | yes: by hand (2026-12-15) and by a print (2026-12-17) |
| Fans and lights of the printer | `[stock_extension]`: the cooling fans of the chamber, the filtration fan, the white lights and the RGBW strip as pins of other sections, on an extension board with its stock firmware — see [Head power](#head-power) | yes |
| Head LEDs | `SET_INDX_HEAD_LED` | yes |
| Faults | Thermal faults shut Klipper down. A head that still reports one when Klipper starts keeps its heater locked out until acknowledged; a head that lost its power in between reports none, and is not locked out — see [Safety](#safety) | none has come up |

## What is not ported

- **Parts of Prusa's tool changer.** Docking, picking, dock calibration, tool offset calibration,
  the check that a dock is free before an unknown nozzle is parked in it, tool mapping, spool
  join and the nozzle cleaner with the calibration of its position are ported (below), and
  `coreone/macros` counts what goes into the waste bin and pauses a print when it is full
  (`wastebin.cfg`), and asks what to do when a tool change of a print has failed
  ([below](#a-tool-change-that-fails-in-a-print)). Not ported: the speed limits of stealth mode.
- **The filament procedures of Prusa's firmware** (load, unload, the change of a filament that
  ran out): they are g-code of the printer configuration. (The automatic retraction is
  [ported](#automatic-retraction).)
  The [sensors of the tools](#filament-sensors) are read, and a runout starts the filament
  change of the macros (`M600`), or joins a spool or pauses the print. [Stuck
  filament](#stuck-filament) pauses the print where that is switched on.
- **Parts of the hotend temperature model.** The compensation, the runaway check and the heater
  self-test are ported (below). Not ported: the look at the filament named in the G-code file
  when nothing is known about the filament in a tool.
- The self-test of the axes, and anything the self-test stores: the printer does not refuse to
  print because a test has not been run. (Fans, load cell, boards and sensors are in the port's own
  [self-test](#self-test).)
- The machine differences (motion limits that include the dock area and the waste bin, homing
  directions) are a matter of the printer configuration.
- Updating the firmware of the head or of the tool offset sensor. Use Prusa's firmware for that.

## Architecture

```
 klippy (host)                 xBuddy (STM32F427)                    INDX head (STM32C092)
 indx_head.py   --USB-->   indx_head.c  -- puppybus.c --RS-485-->   stock Prusa firmware
   targets, config            polls the head every 2ms              Modbus RTU server, 230400 8N1
   status, faults             load cell -> trigger_analog           heater control, fans, load cell
   load cell batches          heater watchdog, safe state
```

The head is a Modbus RTU server on the printer's RS-485 "puppy" bus. The xBuddy is the only master.
Polling runs **in the micro-controller**, not on the host, for two reasons: the load cell stream
must reach `trigger_analog` with millisecond latency for probing, and the heater must be turned off
when the host goes away.

One request is on the bus at a time. Load cell samples are fetched with a FIFO read (function
0x18); the status registers (0x8060, every 100ms) and the config registers (0xE000, on change and
once a second) are interleaved, each followed by a FIFO read.

The micro-controller only reports to a host that listens. The host tells so four times a second;
after a second without that (or when the host announces a restart) the head is still polled, but no
status or load cell data is sent. A micro-controller that kept sending while Klipper reconnects
(`RESTART`, or a restarted Klipper service) could stall the connection: the host takes such a
report for the acknowledgment of its first message, about one time in sixteen. Klipper tells that
it listens from its main thread, and from the thread that receives the reports as well when the
last time is more than a quarter of a second ago: the reports end with the Klipper process, not
with a main thread that is busy.

### Safety

The head's heater has no pin on the xBuddy, so Klipper's usual heater protections are rebuilt
around the bus:

- **Host watchdog.** A non-zero heater target must be confirmed by the host within
  `MAX_HEAT_TIME` (3s) or the micro-controller shuts down, exactly like a `heater_pin`. Only the
  heater's own update does that; fan or LED changes do not extend the time. The confirmation
  comes with the status reports of the head, in the thread that receives them, as that of a
  `heater_pin` comes with the readings of its sensor. So this heater does not shut the printer
  down either when Klipper's main thread is kept for some seconds (by a file that is written to
  a busy SD card): after 5s without that thread (`MAX_MAINTHREAD_TIME` of `heaters.py`) the
  target is taken from the head, and given back when the thread is back, not before. (The 5s
  are counted by the host's own estimate of the time as well as by the time of a report: the
  host follows the 32-bit clock of the xBuddy with the help of the main thread, and the time of
  a report alone would give the target back 12.8s into a stall that still goes on.) A Klipper
  that has stopped as a whole confirms nothing, and the micro-controller shuts down.
- **Bus watchdog.** `max_errors` failed requests of one kind in a row shut the micro-controller
  down. Each kind of request (load cell, status, config) is counted on its own, so a heater target
  that cannot be delivered is noticed even while the load cell is still being read.
- **Safe state.** After any shutdown the micro-controller keeps talking to the head, with target
  and fan zeroed (the head's own heat break fan logic keeps running). If the head does not confirm
  that within 250ms and a `reset_pin` is configured, the head is held in reset.
- **The head's own watchdog.** Going by Prusa's sources, the head's firmware restarts the head
  (heater off) when it sees no frame on the bus for 900ms. That is what covers a crashed or reset
  xBuddy when there is no `reset_pin`. It also means the bus must never go quiet for that long
  while the head is in use; after a shutdown the micro-controller therefore writes every 250ms.
  A `FIRMWARE_RESTART` usually takes longer than 900ms, so the head restarts with it and reports a
  `watchdog_reset`, which is acknowledged automatically. A head that is powered through the
  extension board (see "Head power") loses its power with the reset of the xBuddy instead, and
  reports a `power_reset`, acknowledged the same way.
- **Thermal faults.** The head stops and resets itself on its own thermal faults and keeps them
  latched while it has power. Klipper shuts down when one appears. A head that still reports the
  fault when Klipper starts keeps its heater locked out until `INDX_HEAD_CLEAR_FAULTS`, which only
  unlocks it if the head then reports the fault as gone. **The lockout holds only while the head
  keeps its power.** Going by Prusa's sources, a head without power forgets its faults, and the
  `FIRMWARE_RESTART` that the shutdown calls for takes the power of a head on the extension
  board, which is where the head of this printer is. After it nothing is latched and the nozzle
  heats again without `INDX_HEAD_CLEAR_FAULTS`; `klippy.log` has `latched faults: power_reset` for
  that start, as for any start after a loss of power, and nothing of the thermal fault. What is
  lost is the acknowledgment, not the protection: a fault whose cause is still there stops the
  head again. The shutdown is the only notice then: `INDX head fault: ...` if a status report of
  the head still carried the fault, `INDX head communication lost` if the head had reset itself
  before one did (the simulated head does).
- `[verify_heater]` works as usual, on the temperature reported by the head.

The head runs its own control loop. `control:` / PID settings of the heater section are not used,
and `PID_CALIBRATE` is refused for this heater.

## Configuration

[coreone/config](../config/README.md) has the configuration of the whole printer, ready to be
copied and included. What is below explains its sections. Those of the head:

```ini
[puppybus]
port_control: False     # only use the bus - the extension port stays powered

[indx_head]
#puppybus: puppybus
#address: 0x22
reset_pin: !PE9         # xBuddy BOM >= 37: low holds the head in reset
#status_interval: 0.1
#poll_interval: 0.002
#response_timeout: 0.010
#max_errors: 10
#led_mode: off          # off, solid, blinking, pulsing, match_nozzle_temp
#led_color: 1, 1, 1
#led_secondary_color: 0, 0, 0
#led_delay_ms: 1000

[extruder]
heater_pin: indx_head:heater
sensor_type: indx_head
#indx_head_sensor: nozzle    # nozzle, nozzle_raw, ambient, board, mcu
control: watermark           # required by Klipper, not used
min_temp: ...
max_temp: ...                # a target above 300 is refused whatever this is

[fan]
pin: indx_head:print_fan

[load_cell_probe]
sensor_type: indx_head
# counts_per_gram etc. as for any load cell probe

[temperature_sensor indx_board]
sensor_type: indx_head
indx_head_sensor: board

[indx_accelerometer]
#axes_map: x, z, -y     # as the chip sits in the head

[resonance_tester]
accel_chip: indx_accelerometer
# probe_points etc. as for any accelerometer
```

Also needed:

- The head is powered through the extension board, and that power is off until something turns
  it on. There are two ways, see "Head power" below. `[indx_head]` starts the head only after
  all other sections have connected, so the power is on by then.
- Configure `reset_pin`. Without it the only thing that stops the heater when the xBuddy itself
  crashes is the head's own watchdog (above), which has not been confirmed on hardware.
  The head should be held in reset from power-on as well: `coreone/build.sh indx` builds the
  xBuddy firmware that does it (`INITIAL_PINS="PG2,!PE9,!PE11"`; `!PE11` is the fan of the
  docks, off).
- All of this is for an xBuddy with a BOM id of 37 or above. Prusa's firmware also supports
  early boards with the ids 12 and 14, and inverts both outputs on them
  (`has_inverted_fans()`). There that image would leave the head out of reset and the dock fan
  on: build `coexist` with `PG2,PE9,PE11` instead, and write `reset_pin: PE9` and the pin of
  the dock fan inverted. Not tried on such a board.
- Remove the config sections that used the tool head pins of the Nextruder (heater, thermistor,
  fans, HX717 load cell).
- A firmware file for the USB stick has to be packed for the printer it goes to: the bootloader
  of a Core One with INDX refuses a file for a Core One with error #36611.
  `coreone/build-release.sh` builds and packs the file for INDX; for another image pack with
  `PRINTER_VERSION=10` (see `OWNERS_GUIDE.md`).

### The printer model

`[indx_model]` says which printer the configuration is for, and has the places of the bed that
the macros of `coreone/macros` move the head to; the defaults are the Core One's:

```ini
[indx_model]
#model: coreone                 # coreone; coreone_l is refused: not supported yet
#bed_center: 125, 105           # the middle of the bed (SCREEN_HOME, filament, cold pull)
#pause_park: 125, 190           # where a pause parks (PAUSE, M600, a load or unload)
#end_park: 242, 205             # where a cancelled print ends
#screen_area_x: 5, 240          # SCREEN_MOVE: where a touchscreen may move the head
#screen_area_y: 10, 200
#screen_area_z: 2, 265
#screen_in_bin: 249.5, 50       # beyond both, the head is in the waste bin
#screen_bin_wall_x: 245         # beyond this a move to the back would hit its wall
```

- `M862.3 P"<name>"` and `M862.2 P<code>` of a g-code file name the printer that it was sliced
  for (Prusa's `printer_model_data.hpp`: `COREONEINDX`, 360). A file for another printer gets a
  warning, as on Prusa's firmware by default, and is not stopped. `M862.3 Q` and `M862.2 Q` say
  which printer this is. The checksum that a host puts at the end of a numbered line (`*69`) is
  no part of the name or the code.
- `printer.indx_model` has `model`, `title`, `name`, `code` and the places above.
- `pause_park` is where every pause parks: `PAUSE` and `M600` of a print, and the unloads and
  changes of filament without one. A `variable_custom_park_x` or `variable_custom_park_y` of a
  `[gcode_macro _CLIENT_VARIABLE]` in `printer.cfg` (Mainsail's own setting) goes before it for
  the pauses of a print, X and Y each by itself. `pause_park` has to be over the bed, away from
  the docks at the front and the waste bin at the right: Klipper does not start with one that is
  outside of `screen_area_x` or `screen_area_y`. A place in `_CLIENT_VARIABLE` is not checked:
  keep it in the same area.
- The places are those of the machine in X and Y, whatever a `G92` or a `SET_GCODE_OFFSET` of a
  print or of the console calls them: the macros take both away for X and Y while they move
  there, and give them back afterwards (a pause at `RESUME`). The same goes for the line in front
  of the docks, Y2, that load, unload and the cold pull go down to from the waste bin before the
  tool goes to its dock. Z keeps the offset of `SET_GCODE_OFFSET`.
- The Core One L has the same boards, head and docks, but other numbers and a bed of its own
  kind; nothing of the port has run on one, so the model is refused for now.

### Head power

The head hangs on a port of the extension board. The board keeps that port without power until
its firmware is told otherwise, and after every reset of the xBuddy (a `FIRMWARE_RESTART`
included) the board starts over with the port off. A head that was without power knows nothing
of a thermal fault that it had stopped on (see "Safety"). What turns the port on depends on the
firmware of the board:

**The board runs this fork's Klipper firmware** (it was flashed, see `OWNERS_GUIDE.md`): add the
`mmu_power` output (bit 2) to `enable_bits` of `[tca6408a]`.

**The board still has Prusa's stock firmware** (nothing was flashed): add

```ini
[stock_extension]
#puppybus: puppybus
#head_power: True       # the power of the port that the head hangs on
#fan1_speed: 0          # the three fan outputs of the board, 0 to 1 - for a fan that
#fan2_speed: 0          # no other section uses as a pin (see below: fan2 is the cooling
#fan3_speed: 0          # fans of the chamber, fan3 the filtration fan, fan1 does nothing)
#white_led: 0           # the white led strip, 0 to 1 (the same goes for the leds)
#rgbw_led: 0, 0, 0, 0   # the RGBW led strip, 0 to 1 each
#usb_power: False       # the power of the board's USB port
#port_nreset: False     # the reset line of the port (Prusa's firmware leaves it low with INDX)
#power_on_delay: 0.5    # seconds between power and the first word to the head
#tool_offset_sensor_firmware:   # the firmware file that the tool offset sensor has (see below)
#digest_wait: 5         # seconds to wait for the board to ask for its digest, after a start

# The thermistor of the chamber hangs on the board
[temperature_sensor chamber]
sensor_type: stock_extension
#report_time: 5         # seconds between two readings
```

The fans and the leds of the board are pwm pins for other sections, which have to come after
`[stock_extension]` in the file: `stock_extension:fan1`, `fan2`, `fan3`, `white_led`, and
`led_red`, `led_green`, `led_blue`, `led_white` for the RGBW strip. With them the fans and the
lights are Klipper's own, changed while it runs:

```ini
[fan_generic filtration_fan]        # SET_FAN_SPEED FAN=filtration_fan SPEED=0.6
pin: stock_extension:fan3

[temperature_fan chamber_fans]      # on when the chamber is warmer than 55 °C
pin: stock_extension:fan2
sensor_type: stock_extension
control: watermark
min_temp: 0
max_temp: 90
target_temp: 55

[led chamber_light]                 # SET_LED LED=chamber_light WHITE=0.5
white_pin: stock_extension:white_led
initial_WHITE: 0.3

[led status_light]                  # SET_LED LED=status_light RED=1 GREEN=0.2
red_pin: stock_extension:led_red
green_pin: stock_extension:led_green
blue_pin: stock_extension:led_blue
white_pin: stock_extension:led_white
```

An output is either a pin of another section or set by its option in `[stock_extension]`
(`fan1_speed` and so on): both for one output is a config error. `printer.stock_extension` has
`fan_speed`, `white_led` and `rgbw_led` (0 to 1, as the board has them) next to `fan_rpm`, and
`outputs_pending` while a change has not reached the board; `STOCK_EXTENSION_STATUS` prints
them.

What hangs on them, going by the sources of the board's firmware and of Prusa's printer
firmware (`src/puppy/xbuddy_extension`, `src/feature/xbuddy_extension`):

| Pin | What |
|---|---|
| `fan2` | The two cooling fans of the chamber. They hang on one pwm signal, and their speeds are the first two of `fan_rpm` |
| `fan1` | Nothing of its own: the board sets that one signal from `fan1` and then from `fan2`, so what `fan2` says counts. Prusa's firmware writes the same value to both |
| `fan3` | The filtration fan, the third of `fan_rpm` |
| `white_led` | The white lights of the chamber |
| `led_red`, `led_green`, `led_blue`, `led_white` | The RGBW strip ("bed leds" in the sources; at the front of a Core One). One colour for the whole strip: its leds have no address of their own. Prusa's firmware gives it the colour of the status bar below the screen |

On the first printer (2026-12-13, the head polled all the while, no request to the head
lost) it is as the sources say: `fan2` runs two fans at once (about 4950 rpm at 0.5 and
8600 rpm at 1, and off at 0), `fan3` a third one (1925 rpm at 0.5, 3370 rpm at 1), `fan1`
moves nothing, `white_led` lights the chamber, and the RGBW strip at the front showed red,
green, blue, yellow, cyan and magenta as they were set. With `led_white` alone the strip
stayed dark: the board drives that channel like the other three, so it is the strip of this
printer that has nothing on it. White is `led_red`, `led_green` and `led_blue` together.

**A chamber that gets too hot** softens what the printer is made of and what it prints.
Prusa's firmware watches the thermistor of the board and overrides the fans
(`src/feature/chamber/fan_cooling.hpp`, `overheating_alarm.cpp`; the numbers are a Core
One's), and `[chamber_protection]` does the same with the fans that it is given. The
temperatures below are those that Prusa's firmware goes by (since 6.6.0): what the thermistor
reads, and a little more under a hot bed, as
[the temperature of the chamber](#the-temperature-of-the-chamber) has it. Under a bed of
110 °C the fans go to full power when the thermistor reads 57.0 °C, and the print is stopped
when it reads 62.1 °C.

```
[fan_generic chamber_fans]
pin: stock_extension:fan2

[fan_generic filtration_fan]
pin: stock_extension:fan3

[temperature_sensor chamber]
sensor_type: stock_extension

[chamber_protection]
fans: fan_generic chamber_fans, fan_generic filtration_fan
#sensor: temperature_sensor chamber
#overheating_temp: 60
#critical_temp: 65
#recovery_temp: 55
#max_reading_age: 60         # seconds
#critical_reading_age: 300
#overheating_gcode:
#critical_gcode:
```

- **From 60 °C** the fans run at full power, whatever they were set to. A fan that is set
  meanwhile stays at full power, and gets what it was set to last when it is released.
- **From 65 °C** all heaters are turned off as well, at once, and a print that runs or is paused
  is cancelled as soon as g-code is free (with `CANCEL_PRINT`, or directly on a printer that has
  no such command): a print that waits for a temperature keeps g-code to itself for as long as it
  waits, and the heaters are not left on for that. Whatever the print waits for (a temperature, up
  or down, a `SOAK_WAIT`, a long `G4`, the next point of a mesh) ends with an error then, so that
  the cancel has its turn, and no further line of its file runs. A wait without a print goes on,
  unless it is for a heater to reach a temperature. A `PID_CALIBRATE` ends as well. No other
  file can be started until the cancel is done ("The last print is still being stopped"). A print
  that is started while the chamber is critical is stopped again, and a heater that is set while
  it is critical is turned off again. That is also a print that a host streams line by line, as
  OctoPrint does (`print_stats` says `standby` for it, the tool changer knows of it):
  `CANCEL_PRINT` sends the host `action:cancel` and ends a pause of it - once, and again only for
  a print that the host starts after that one.
- **Below 55 °C** the fans are what they were set to again. A chamber that was critical stays
  that until then, however it cools down.
- **Without a reading for `max_reading_age` seconds** the chamber
  counts as overheating, and **after `critical_reading_age`** as critical: the last
  temperature is not taken for the one that there is. The fans hang on the same board and may
  not get to hear of it; the heaters do not. The next reading decides again, and a chamber that was
  too hot before that still has to cool below 55 °C. A board that
  misses an answer now and then, or is not asked during a homing move, is no matter.
- **A sensor without a reading** is a board that does not answer ("The chamber temperature
  hasn't been read for 61 seconds"), or a thermistor that is unplugged or broken ("The chamber
  sensor has given no reading for 61 seconds (is its thermistor plugged in?)"). The board says
  0 for such a thermistor, which is no temperature. Prusa's firmware stops with a MINTEMP error
  for it; here Klipper keeps running and the rule above holds, from the start of Klipper for a
  thermistor that was never there. So after five minutes no heater stays on until the
  thermistor reads again. Mainsail and the printer's screen show 0 °C for it, and
  `STOCK_EXTENSION_STATUS` says "no temperature".

It regulates nothing: below those temperatures the fans do what they are told
(`SET_FAN_SPEED`). The two g-code templates run once when a state begins, after what the
section does by itself, with `temperature` as a variable (the last one that was read, none
if there was none); one that fails is said and
changes nothing of the rest. A fan with a `max_power` is given that, and gets back what it
was asked for. `printer.chamber_protection` has
`state` (`ok`, `overheating`, `critical`), `temperature` (the one that counts; none without a
reading), `reading_age` and `held_fans`;
`CHAMBER_PROTECTION_STATUS` prints them, with what the thermistor reads where that is another
temperature. A sensor that doesn't know when it reads (any but the board's) does nothing
before its first reading, and a klippy that is shut down does nothing either: it can not run a
fan. A printer without `[chamber_cooling]` gets the correction for the bed with Prusa's numbers
for a Core One. ⚠ Simulated only.

<a id="the-temperature-of-the-chamber"></a>**The temperature of the chamber.** PrusaSlicer writes the temperature that a filament wants
the chamber to have into every file - `M141 S20` for PLA, from the filament profile - and
`M191` where a filament has a minimal one. A Core One has nothing that heats its chamber but
the bed, and the two fans that cool it. Prusa's firmware runs those fans towards the target,
and `[chamber_cooling]` does it the same way (`src/feature/chamber/fan_cooling.cpp`, the
regulator that a print starts with):

```
[chamber_cooling]
fans: fan_generic chamber_fans
#sensor: temperature_sensor chamber
#max_auto_speed: 0.4
#max_target: 55
#bed_correction: True
#correction_gain: 6
#correction_chamber_max: 60
#wait_tolerance: 3
#wait_timeout: 1800
```

- Once a second the power of the fans goes up by 1.5 of 255 for every degree that the
  chamber is above the target, and down by as much for every degree below it - never above
  `max_auto_speed` (40 %, the "Chamber Fan Max Control Limit" of the firmware's menu). Fans
  that run get 40 of 255 at least, and 100 to start with.
- **So with PLA the fans run at 40 % for all of a print**: its chamber is never at 20 °C.
  That is what a Core One on Prusa's firmware does, and what it sounds like.
- Without a target the fans are off and left alone (`SET_FAN_SPEED` is yours). A print that
  ends leaves no target - of a file, or one that a host streams line by line, paused or not,
  also when another print follows it at once. A target that is set without a print is for
  the next one. (When a print of a host ends, and what a pause made in the host alone is: see
  "A print of a host" under the tool changer. A pause with no print is no print here.) With a target the fans are this section's: what is set by hand is
  overwritten within a second.
- `M141 S<temperature>` sets the target (`S0`: none), at most `max_target` - 55 °C on a
  Core One, 5 below where the protection begins. `M191 S`, `R` or `C` sets it and waits for
  the chamber to get there from below, from either side or from above, to within
  `wait_tolerance`. It waits as `M190` does - nothing else runs meanwhile - and gives up
  after `wait_timeout` seconds with a message, where Prusa's firmware asks: the bed alone
  warms a chamber slowly, and may not get it there.
- The temperature that counts is the one that Prusa's firmware shows, regulates and protects
  by: the thermistor is low in the chamber, and under a bed that is hotter than it reads the
  chamber is taken to be a little warmer (35 °C under a bed of 60 °C count as 35.9 °C, 57 °C
  under a bed of 110 °C as 60.1 °C).
  `bed_correction: False` takes the thermistor as it is. `correction_gain` and
  `correction_chamber_max` are the two numbers of that correction that Prusa's firmware has per
  printer (`chamber.cpp`): 6 and 60 on a Core One. `[chamber_protection]` goes by the same
  temperature, with these options.
- A sensor without a reading (a thermistor that is unplugged or broken, see above) has no
  temperature: nothing is regulated, `CHAMBER_COOLING_STATUS` says "no reading", and `M191`
  goes on waiting until `[chamber_protection]` counts the chamber as critical, which ends it.
- A `[chamber_protection]` that holds the fans at full power comes first: it keeps what
  the fans are set to meanwhile, and the regulator has them again when they are released.

`printer.chamber_cooling` has `target`, `temperature`, `thermistor`, `speed` and `held`;
`CHAMBER_COOLING_STATUS` and `SET_CHAMBER_TEMPERATURE [TARGET=<temperature>]` print them.
Without the section `M141` and `M191` do nothing, as before. Not there yet: the ramp that
newer profiles ask for with `M106` (`N`, `G`), and a bed that is kept hot to warm the
chamber. On the first printer (2026-12-15) `M141 S20` in a chamber of 22 °C started both
fans at 1870 rpm, at 16 % and rising, and `M141 S0` stopped them; no print has shown it yet.

**The filter of the chamber.** ASA, ABS, PC, HIPS, PP and TPU give off fumes (`filtration`
of `[filaments]`). Prusa's firmware runs the fan of the filter for them, and
`[chamber_filtration]` does it the same way (`src/feature/chamber_filtration`):

```
[chamber_filtration]
fans: fan_generic filtration_fan
#print_speed: 0.4
#after_print_speed: 0.4
#after_print_time: 600        # seconds, 90 minutes at most
#always: False                # filter for every filament
#heater: extruder
#filter_life: 600             # hours; 0: do not count
#filter_warning: 100          # say it so many hours before
```

- From when a nozzle with such a filament is hot (5 °C above its preheat temperature, or
  within 5 °C of its nozzle temperature, and above 70 °C) until the print ends - also while
  no nozzle is hot for a while, in a tool change or a pause - and for ten minutes after that.
  A filament that is loaded without a print is filtered as long as its nozzle is hot, and the
  ten minutes after.
- `M147` filters for the rest of a print whatever the filament is, `M148` does not filter for
  the rest of it: the fan stops at once, unless the ten minutes after an earlier print still
  run. (In Prusa's firmware it goes on for ten minutes after an `M148` as well.) Both are for
  the print that runs or is paused - of a file, or one that a host streams line by line, as
  OctoPrint does, also through a pause made in OctoPrint alone - and end with it; given without
  a print, or in a pause with no print, they are for the next one.
  Without the section both do nothing.
- While it filters, the fan is this section's: what is set by hand is overwritten within a
  second. When it does not, the fan is left alone.
- The hours that the filter has run are counted and kept with `[save_variables]`: all that
  its fan runs, also to cool the chamber (below) or set by hand, as the air goes through the
  filter then too. (Prusa's firmware counts the filtration alone.) When it is due (Prusa
  rates its filter for 600 hours), or soon will be, the start and the end of a print say so.
  `CHAMBER_FILTER_CHANGED` starts a new count.

`printer.chamber_filtration` has `state` (`off`, `filtering`, `after`), `speed`, `override`,
`always`, `filter_hours`, `filter_life` and `filter_state`; `CHAMBER_FILTRATION [ALWAYS=<0|1>]`
prints them.

**A printer with Prusa's advanced filtration** has one fan for two things: the firmware
cools the chamber with the fan of the filter as well, at 70 % at most, and leaves the other
two off. That is

```
[chamber_cooling]
fans: fan_generic filtration_fan
max_auto_speed: 0.7
```

next to the section above. The fan then gets the more of what the two want, and a
`[chamber_protection]` that names all three fans comes before both. On the first printer
(2026-12-15) `M141 S15` in a chamber of 21 °C started the fan of the filter alone, up to
2009 rpm at 55 %; the filtration itself has only run in the simulator.

**The vent of the chamber.** The vent grille of a Core One has a lever, and on an INDX it is
the tube of tool 3 that moves it: Prusa's firmware picks that tool and makes a few moves
between its dock, which has to be empty for them, and the next one
(`src/marlin_stubs/feature/automatic_chamber_vents`). `[indx_chamber_vent]` makes the same
moves by the same rule (`Chamber::manage_ventilation_state`):

```
[indx_chamber_vent]
#control: automatic           # or manual, off
#tool: 3
#lever_offset: 0, 0           # mm, X and Y: moves all of the way past the lever
#max_open_temp: 45            # the warmest chamber that is had with an open vent
#close_after_print: True
#speed: 60
#accel: 1000
#approach_speed: 130
#open_path:                   # the ways of the head past the lever, a place (x, y) a
#close_path:                  #   line, from and to the front of the docks
```

- `M870 O` opens the vent and `M870 C` closes it: the tool in the head is parked, tool 3 is
  picked and passes the lever, and all is put back - the tool, the head to where it was (not
  into the waste bin), Z and the acceleration. (Prusa's firmware leaves the head at the
  docks.) That takes two tool changes, and nothing is retracted for it. X and Y are homed
  first if they are not.
- `CHAMBER_VENT PRINT="PLA,PETG"` sets it for a print of these filaments: closed if the
  chamber that one of them wants (`chamber_target` of `[filaments]`) is warmer than 45 °C -
  ASA, ABS, PC, HIPS, PA, PP - and open if not. Nothing moves if it is there already, or if
  nothing is known of the filaments. `CHAMBER_VENT PRINT_END=1` closes a vent that is open.
  The start and the end g-code of [coreone/slicer](../slicer/README.md) have both.
- The lever is moved with a tool, so nothing moves it while somebody may have a hand at one:
  while a load, a change, a cold pull or the calibration waits for an answer, or the filament
  change of the print itself (`M600`). `M870` and `CHAMBER_VENT PRINT=` are refused then, and
  `CHAMBER_VENT PRINT_END=1` says that the vent stays open. While a file prints, `M870` from a
  console is refused too.
- Where the vent is has no sensor, and is not known after a start of klippy: the first print
  sets it. `CHAMBER_VENT STATE=<open|closed>` tells that it was moved by hand.
- `control: manual` asks for it with a message instead, `off` leaves prints alone; `M870`
  works with all three, and `CHAMBER_VENT CONTROL=` changes it until the next start.

`printer.indx_chamber_vent` has `state` (`open`, `closed`, `unknown`), `control` and `tool`.
Without the section `M870` and `CHAMBER_VENT` do nothing. A printer whose `[indx_toolchanger]`
has fewer than four `tools` has no tool 3: there the section needs a `tool:` line that names
one of its tools, and Klipper doesn't start without it. On the first printer (2026-12-15)
`M870 O` opened the vent all the way (11.5 s with an empty head) and `M870 C` closed it (6.5 s),
with Prusa's places and no `lever_offset`; a print has only moved it in the simulation. **Watch
the first `M870` with a hand on the reset button**: it is a contact beside the docks.

While klippy connects, the section does what Prusa's firmware does at its start: it asks the
board's bootloader (bus address `0x11`) to start the firmware that is on the board, waits for
that firmware to answer (address `0x21`), and writes its settings register file, the power of
the port among them. The bootloader starts a firmware when the printer presents a salted hash
of it; it calculates that hash itself and checks no signature, so nothing has to be known
about the firmware and nothing is written to the board.

What to keep in mind:

- **A fan or a led changes a little late, and not during a probe.** The board has no clock that
  Klipper could set a change by: a change is held back on the host until its time and is then
  one request among those to the head (35 bytes, the longest that the micro-controller passes
  on; the whole settings file is written, since the board takes no part of it). That takes
  some ten milliseconds, and it waits while a homing or probing move runs. A board that does
  not answer is told again every second, and `STOCK_EXTENSION_STATUS` says so until it has
  taken the change. Good enough for a fan of the chamber and a light; not for anything that
  has to follow the print to the millisecond. A fan has no `tachometer_pin` here: its speed is
  in `fan_rpm` of the status.
- **After a shutdown of Klipper the fans and the leds stay as they were.** The
  micro-controller passes nothing on to the board any more, and the board keeps what it was
  told last (there is no `shutdown_value` for these pins). A `FIRMWARE_RESTART` takes the
  power of the board for a moment, which turns everything off; a `RESTART` writes what the
  sections start with. The same goes for a host that goes away: the fans run on.
- **`usb_power`, `head_power` and `port_nreset` are set once, at startup**, and have no pin.
- **A micro-controller that can not ask the board while it polls the head** (a firmware of
  before 2026-12-11, see the next point) can not tell it anything either: the outputs then
  stay at what they were at the start, and the status says that a change is pending.
- **The readings need a micro-controller that can ask for them.** The bus has one master, and
  while the head is polled (every 2ms) that is the micro-controller. A firmware built from this
  revision sends a request of the host to another device between two requests to the head
  (`indx_head_aux_request`); `STOCK_EXTENSION_STATUS` then reports the board as it is "now", and
  the [filament sensors](#filament-sensors) are read all the time. With an older firmware on
  the xBuddy the readings (chamber temperature, fan speeds, filament sensors) are those from
  startup, and the command says so. Without `[indx_head]` the board can be asked at any time.
- **The chamber sensor shows the thermistor as it reads.** `sensor_type: stock_extension`
  asks the board once in `report_time`, or takes what `[indx_filament_sensors]` read in that
  time, and does not ask during a probing move. Prusa's firmware adds a correction on a Core
  One that grows with the temperature of the bed (up to 6 °C; `chamber.cpp`):
  `[chamber_cooling]` and `[chamber_protection]` go by that corrected temperature, the sensor
  itself does not show it. A reading of 0 is none: that is what the board says for a
  thermistor that is unplugged or broken, and the sensor shows 0 °C then. With an older
  firmware on the xBuddy the sensor shows the reading from startup.
- **The fans are off unless the config turns them on.** The board's firmware runs them at the
  speeds in its settings, and this section writes 0 for a fan that the config does not name.
- **The CAN FD bus of the board is the board's.** Its stock firmware is the master of that bus
  (Cyphal), and hands the samples of the tool offset sensor on to the printer over the puppy
  bus - once the printer has shown it the digest of the firmware that the sensor is to have.
  Of that, `STOCK_EXTENSION_STATUS` reads what the board knows: the devices on the bus and
  their state (`verify`, `flash`, `ready`), what the board asks the printer for, and the
  channels of a sensor that is ready. `printer.stock_extension` has `nodes`, `digest_request`
  and `chunk_request`. The samples are fetched by `[stock_tool_offset_sensor]` (see
  [the sensor](#the-sensor)), which takes a firmware on the xBuddy that passes long answers of
  the board on.
- **The board takes the tool offset sensor into use once it is shown the digest of the sensor's
  firmware** - the SHA-256 of a salt of the board's and the file. With
  `tool_offset_sensor_firmware` the section answers that request while klippy connects (the
  answer is too long for later, while the head is polled), and the sensor is `ready`. **It has
  to be the very file that the sensor has.** Shown another digest, the board restarts the
  sensor to have it flashed, piece by piece - which is not done here: the sensor is then of no
  use until Prusa's firmware has been on the printer again. The file is in the firmware file
  of Prusa's that was on the printer last, and which one that was can be checked: klippy logs
  the fingerprints that the board and the head give of their own firmware when they are
  started (after a `FIRMWARE_RESTART`), and `coreone/bbf-puppies.py` tells whether a `.bbf`
  has the files that they belong to:

  ```
  grep "fingerprint of the firmware" klippy.log
  coreone/bbf-puppies.py firmware.bbf -c <salt>:<fingerprint> -c <salt>:<fingerprint>
  coreone/bbf-puppies.py firmware.bbf -x puppies     # writes puppies/fw-tool_offset_sensor.bin
  ```

  Without the option the request is left unanswered, and the sensor waits in `verify`. The
  same goes for an xBuddy with a firmware of before 2026-12-12: the answer is one byte longer
  than it sends for klippy, and `STOCK_EXTENSION_STATUS` says so.
- The stock firmware has no timeout that would turn the port off when nobody talks to it (it
  only marks itself "not healthy" on its CAN bus), as far as its sources show.
- A board that is not there, that is not an extension board, or that has no firmware stops
  klippy with a config error that says so.

Run on one Core One with INDX (2026-12-10; xBuddy on the coexist image with
`INITIAL_PINS="PG2,!PE9"`, extension board and head on the firmware that Prusa's firmware had
installed): the board's bootloader (version 297, protocol `0x0302`, hardware type 44) starts
the firmware, the firmware reports a plausible chamber temperature and takes the settings, and
with `reset_pin: !PE9` the head then starts at the first attempt (bootloader version 303,
hardware type 45) and is polled without a single bus error. After a `FIRMWARE_RESTART` the
board is in its bootloader again and the whole sequence runs again. The bootloader does not
answer the request to calculate its hash within 100ms: it is busy until the hash is done, and
so the hash is asked for a second later, as Prusa's firmware does (`[indx_head]` starts the
head the same way). Only communication was tried: no heating, no fan, no load cell.

### Commands

- `STOCK_EXTENSION_STATUS` — the state of an extension board on stock firmware, and its readings
  (see "Head power").
- `INDX_HEAD_STATUS` — state, temperatures, heater power and current, supply voltage, fan speeds,
  bus error counters, faults.
- `INDX_HEAD_CLEAR_FAULTS` — acknowledge latched faults (required to heat a head that still
  reports a thermal fault when Klipper starts; a head that lost its power reports none, see
  "Safety").
- `INDX_HEAD_QUERY_NOZZLE` — ask the head to re-check whether it holds a nozzle.
- `SET_INDX_HEAD_LED MODE= RED= GREEN= BLUE= RED2= GREEN2= BLUE2= DELAY=`

`printer.indx_head` carries the same data for macros.

The bus to the head is counted there as well: `bus_timeouts`, `bus_bad_frames` and
`bus_exceptions` since the firmware of the xBuddy started, `bus_response_time` (the longest that
the head took to answer a request during the last second, measured in the xBuddy) and
`bus_response_time_peak` (the longest since Klipper started the head), both in seconds, and
`status_reports` (reports that arrived from the xBuddy). All keys are there from the start; those that only a
running head can fill are `None` until then.

## Tool changing

`[indx_toolchanger]` follows the sequences of Prusa's firmware (`toolchanger_indx.cpp`,
`indx_dock_calibration.cpp`) and uses its numbers as defaults.

> ⚠ On the first printer every tool has been picked and parked many times, and a print with 886
> tool changes ran without one that failed (2026-12-13, `dock_speed: 50`, the docks calibrated
> on that printer). That says little about the next one: a wrong dock position, a lock that turns
> the other way or a missed step puts the head into the docks at speed. Read
> [Not yet verified on hardware](#not-yet-verified-on-hardware), and make the first tries slowly,
> with the docks empty and a hand on the reset button.

### How it works

The INDX has one head. Up to eight nozzles — the tools — wait in docks along the front of the
printer, each with its own filament. The head holds a nozzle with a lock that the **extruder
motor** drives while the head is pushed into a dock: extruding closes it, retracting opens it.
The head can tell *whether* it holds a nozzle, not *which* one.

| Step | Park (`P0`, or the first half of `T<n>`) | Pick (`T<n>`) |
|---|---|---|
| 1 | heater off | open the lock, if it is not known to be open: a little into the dock (`unlock_y_offset`) close it fully, then open it as in a park |
| 2 | to the front of the dock (`safe_y_offset`), then straight in | to the front of the dock, then straight in |
| 3 | wiggle the lock at low motor current, open it a little at full current, then all the way | close the lock |
| 4 | straight out | straight out |
| 5 | the head must report **no** nozzle | the head must report a nozzle |
| 6 | | heat to the target of this tool |

If the check in step 5 fails, X and Y are homed again and the step is repeated (`park_retries`,
`pickup_retries`). When that does not help either, the command fails: after a failed park the tool
still counts as being in the head (with a lock in an unknown position); after a failed pick the
head counts as empty. In a print the printer then asks what to do
([below](#a-tool-change-that-fails-in-a-print)).

A nozzle that is stuck half way reads as neither: the head "can't tell". After a park that counts as
a nozzle that is still there, and the park is repeated. After a pick the command fails at once: the
next try would begin by opening the lock, in front of the dock and with a nozzle that may hang in it.

A lock is only tight once the nozzle has seen a little extrusion (Prusa's "tool lock hack"). If the
first extruder move after a pick is a retraction, `finish_lock_distance` is extruded and retracted
ahead of it.

The lock moves do not go through the extruder's kinematics: the position of the extruder is not
changed by them and `min_extrude_temp` does not apply. If the extruder has a TMC driver section,
its run current is changed for them (`lock_current`, `wiggle_current`) and restored afterwards.

**Which tool is in the head** is kept in a file (`state_file`), written before and after every
change. At start-up, and after a change that did not finish, the file is compared with what the
head reports:

| File says | Head reports | Result |
|---|---|---|
| tool *n* | nozzle | tool *n* |
| tool *n* | no nozzle | no tool (reported) |
| no tool | no nozzle | no tool |
| no tool, or a change was under way | nozzle | **unknown nozzle** — tool changes are refused until it is parked with `INDX_PARK_NOZZLE DOCK=<n>` or told with `INDX_SET_TOOL TOOL=<n>` |

**A nozzle that is not known** is parked with `INDX_PARK_NOZZLE DOCK=<n>` (Prusa's `M1984`). The
head only knows that it holds a nozzle, so the dock is checked first, the way Prusa's firmware
does it: the head goes in front of the dock and then into it as a homing move — at the homing
speed of Y, with the Y end stop (the stall detection of the motors) watched. A nozzle in the dock
is in the way of the one in the head. If the head is stopped before it is all the way in, it backs
out, the command fails with "Dock *n* isn't free", the nozzle stays unknown and X and Y are no
longer homed (the motors lost steps). If nothing stops it, the nozzle is taken for the one of that
dock and parked there. With all other docks occupied, only the right dock can be free.

While a tool is selected the head is checked every five seconds; a nozzle that is gone for two
checks in a row turns the heater off, clears the tool and pauses a running print (with
`[pause_resume]` configured). A print is a file that the printer prints (`[virtual_sdcard]`), or
one that a host prints itself by sending its g-code to the pseudo-terminal of Klipper (OctoPrint):
that host is told to stop (`action:paused`). G-code of the API that is no print
(typed in Mainsail or Fluidd, a macro of a screen) pauses nothing: a pause that no print ends would
leave the next one "already paused". An `M109` or a `TEMPERATURE_WAIT` that waits for that nozzle
to heat up ends, so that the print can be paused; the nozzle cleaner and the tool offset
calibration end with an error when the heater is turned off while they heat the nozzle.

**No print starts after that until the nozzle is back**, neither one of a file (also one that was set
to start later, whose time comes then) nor one that a host announces with `HOST_PRINT`: somebody may
have a hand in the printer to put it back, and a print begins with a home and a tool change. Put the
nozzle into its dock, then pick it up (`INDX_PICK_TOOL TOOL=<n>`), or run `INDX_SET_TOOL TOOL=-1` if
the head should stay empty. A pick that fails changes nothing about that. With a nozzle in the head that is not known no print starts either.

#### A tool change that fails in a print

A `T<n>`, a `P0` or an `INDX_PICK_TOOL` that is a line of a print, from a file or from a host, and that
fails also after those tries, does not end the print (`coreone/macros/tool_change.cfg`; on the printer on 2026-12-28).
The print is paused, the bed goes down to at least 50 mm, X and Y are homed, the head goes to where a
pause parks it (X125 Y190), and the printer asks:

| Question | What to check | Buttons |
|---|---|---|
| "Tool *n* wasn't parked" | dock *n* is empty and clean; a nozzle that is loose or fell off goes into dock *n* | **Try again**, **Cancel print** |
| "Tool *n* wasn't picked up" | the nozzle sits straight in dock *n*, all the way down | **Try again**, **Cancel print** |
| either, when nobody knows where the head is | pull the head straight out of the dock and push it to the middle of the bed: the motors of X and Y are off | **Head is out**, **Cancel print** |

**Try again** homes X and Y, looks at what is in the head, does the tool change once more and continues
the print. The new nozzle ends where it would have been, and the speed, the relative or absolute moves
and what a `G92` said are those of the print. If the change fails again, the printer asks again, as often
as it takes. A nozzle that somebody has put into the head meanwhile is parked first, slowly, as an
unknown nozzle is (above): if its dock is taken, the printer says so and asks again. If the head can't
tell whether it holds a nozzle, take it out and put it into its dock.

While the question waits:

- `RESUME` is refused and shows the question again. So do not run `RESUME` after you have put a nozzle
  right: press **Try again**.
- Homing, tool changes, loads, `M600` and another print are refused. Jogs and heater targets work.
- G-code moves no filament (`G1 E` leaves the filament out and says so): the motor of the extruder turns
  the lock, and that of a nozzle that did not come off may be half open.
- After the idle timeout the nozzle is off and the bed stays warm. **Try again** heats the tool that is
  picked as the print had it. If the host has ended its print meanwhile (`HOST_PRINT STATE=end`), the
  idle timeout turns off the heaters and the motors.
- **Cancel print** asks once more. The head stays where it is after it, with the nozzle that did not come
  off still in it as tool *n*, and the vent of the chamber stays open if it was: `P0` tries to park it.

Limits: a tool change **inside a macro** still ends the print with the error, since the rest of the macro
could not be done later; so does every one without `tool_change.cfg`. So does one of a host that has
already sent more of its print before the tool change was over (OctoPrint waits for the `ok` of each line,
unless its setting for the lines it may send ahead is raised): those lines would run while the question
waits. The print of a host ends as [described below](#a-line-of-a-host-that-fails). After a restart of
Klipper the print is over, as every print is.

`printer.indx_toolchanger.change_due` is what waits, or none: `tool` (the one that the print wants, none
for a `P0`), `dock` and `kind` (`park` or `pick`: the half that failed, and its tool), `motors_off`, and
`number`, which each question counts up (0 until it is asked; the first one after a start of Klipper is
any large number, so none comes twice, and a full disk doesn't matter). `INDX_RETRY_CHANGE
CHANGE=<number>` is the button **Try again**; it does nothing for an earlier number. With `ASK=1` it only
asks again: X and Y are switched off, where the head has to be pushed by hand, and nothing moves. That is
for a screen whose user finds the head locked.

A line that a host sends and whose command is not UTF-8 text is not run. The host gets an error that
shows the line, and the `ok` that it waits for; the lines around it run. A comment may be anything.

**A print of a host** is seen in one of two ways:

- **By its moves.** A host prints when it sends a run of at least 20 moves (`G0` to `G3`) to the
  pseudo-terminal while the printer stays busy (`idle_timeout` "Printing"). Other lines don't
  count: an idle OctoPrint still sends `M105` every few seconds, and a command typed in its
  terminal, or a jog of its control tab, is a line or two. So the line of a macro typed there is
  no print either, while it runs and after it has moved the head. A run that the host sent all
  between two of the five-second checks counts too: Klipper tells when the printer is no longer
  busy, and the moves since the last check count then. The print is counted once
  (`host_prints`) and stays the same print through a long move, a heater wait, or a pause made in
  the host alone (OctoPrint's Pause just stops sending). It is over when the printer is idle with
  the X and Y motors off (the end g-code's `M84`, OctoPrint's cancel script, or the idle timeout),
  or idle with no heater on while Klipper has not paused it. A pause in OctoPrint keeps the
  heaters on, so it is not taken for the end. What this can't see: a pause in OctoPrint whose own
  script turns the heaters off counts as the end of the print, and the print after Resume is a new
  one. A print whose end g-code leaves a heater on and the motors on stays a print until the idle
  timeout turns them off.
- **By what the host says**, which is better: `HOST_PRINT STATE=start|pause|resume|end`. After
  `start` the print is known from its first line on, before any move, and it is over only on
  `end`, a `CANCEL_PRINT`, when the X and Y motors are turned off, or when a line of it
  [fails and leaves the head somewhere else](#a-line-of-a-host-that-fails). A `pause` is still a print
  (its chamber settings stay, maintenance commands are refused), but not one that runs: a filament
  sensor or a lost nozzle doesn't pause it again. When nothing happens for the idle timeout
  (10 minutes) in such a pause, the bed and the motors stay on and only the nozzle is switched
  off (`idle_timeout.cfg` of `coreone/macros`); `HOST_PRINT STATE=resume` then heats it to its
  temperature from before and waits before the host goes on. (The idle timeout notes that
  temperature with `HOST_PRINT STATE=pause TEMP=<target>`. A `PAUSE` or an `M600` at the printer in that
  pause takes it over: the print goes on at it, whatever the nozzle was set to since.) A `HOST_PRINT` with a `STATE` or a
  `TEMP` that is not valid is refused and changes nothing. For OctoPrint, put the lines in its
  GCODE scripts (Settings > GCODE Scripts):

  | Script | Line |
  |---|---|
  | Before print job starts | `HOST_PRINT STATE=start` |
  | After print job is paused | `HOST_PRINT STATE=pause` |
  | Before print job is resumed | `HOST_PRINT STATE=resume` |
  | After print job completes | `HOST_PRINT STATE=end` |
  | After print job is cancelled | `HOST_PRINT STATE=end` |

  Keep what these scripts already have (the cancel script turns the heaters and the motors off) and
  add the line to it.

  With these lines a pause that the printer made in that print (**Pause** on a screen, a runout, stuck
  filament, a full waste bin) can be ended at either end. **Resume** in OctoPrint sends
  `HOST_PRINT STATE=resume`, which runs `RESUME` then: it checks what it always checks and takes the head
  back. If it is refused, the print stays paused at both ends, and OctoPrint's terminal has the reason.
  `RESUME` at the printer tells OctoPrint to go on (`action:resumed`), also if the print was paused there
  as well. A pause that was only made in OctoPrint is ended there: `RESUME` at the printer has nothing to
  resume then. (Simulated only.)

  `STATE=start` is refused while somebody may have a hand at the tools, as the start of a file is
  (see below), and `STATE=resume` while the filament change of the print is not done. The error says
  what waits, and the host is told to cancel (`action:cancel`) or to stay paused (`action:paused`):
  what it would send next are moves, and those are not checked. `STATE=pause` is refused in the same
  way while something waits and no print is known: it would begin a print there, and a `PAUSE` or
  `M600` of that print would move the head. The pause of a print that is known is always taken.

While a print of a host runs or is paused, the virtual SD card starts no print of its own:
`SDCARD_PRINT_FILE`, and `M24` of a file selected with `M23` (before that print or during it), are
refused with "Cannot start an SD print while a print streamed by a host is running" (or "is
paused"). Nothing is reset or moved. The same file starts once the host's print is over. A resume
with `M24` of an SD print that `M25` paused works as before when no host prints. One exception keeps
OctoPrint's **Print from SD** working with the scripts above: a host that announced its print with
`HOST_PRINT STATE=start` (or `resume`) and no move of it has run since then, and then sends `M24`
itself on the pseudo-terminal, hands that print to the SD card, and the SD card prints it (it stays
the host's print until its `HOST_PRINT STATE=end`, so a pause and resume in OctoPrint work). An
`M24` from the API (Mainsail, Fluidd, a screen), also one that arrives while the host's own lines
wait to run, an `M24` after a move of the host has run (even one sent right before the `M24`), and
an `M24` while the host's print is paused (`HOST_PRINT STATE=pause` without a `resume` since) are
refused.

When such a print is stopped (`SOFT_ABORT`, a chamber that is too hot) or canceled at the printer, the
lines that the host had sent by then still wait in Klipper, or are on their way. Klipper reads until
nothing has come for 0.1 s (3 s at most), and only then tells the host (`action:cancel`). What it has
read is answered with `ok` and not run: no heater comes on again, and the head stays where the cancel
left it. A line of which only the start had arrived is one of them. `klippy.log` has how many there were
and the first of them ("Not run, as the print is being stopped").
`M105`, `M112`, `M114`, `M115`, `SOFT_ABORT`, `TURN_OFF_HEATERS`, `RESTART`, `FIRMWARE_RESTART` and
`HOST_PRINT STATE=end` do run. (Simulated only.)

<a id="a-line-of-a-host-that-fails"></a>**When a command in a streamed print fails.** A local
file stops on an error. A streaming host may send the next command anyway. Klipper stops the
print if continuing could send the head to the wrong place or put the operator at risk.

- A tool change failed without a prompt for the operator.
- The failed command moved the head or cleared X/Y homing. Examples include a failed home,
  purge, probe or spool join, and an arc (`G2` or `G3`) that ran partway before leaving the
  work area.
- A macro failed before it could restore the positioning mode (`G90`/`G91`), extrusion mode
  (`M82`/`M83`), origin (`G92`) or an offset.
- The operator may be handling the tools, for example while a filament load waits for an answer.

When Klipper stops the print, the host receives the error followed by `action:cancel`.
The heaters turn off and the head stays where it is. `HOST_PRINT STATE=end` has no further
effect. Klipper discards queued lines as described above, but still honors heater-off commands
(`M104 S0` and `M140 S0`). If the host already sent `CANCEL_PRINT`, Klipper runs it and the
commands that follow it. New commands from the host also run.

A move refused before the head moves does not trigger this stop. Neither does a relative move
(`G91`) that bed meshing split and only partly executed. This could be a jog during a pause
known only to the host. In a relative print, the missing distance shifts later moves. The stop
also does not apply after host cancellation or when no print is active.

**When a start or resume fails.** Klipper sends `action:paused` if the print remains paused.
If there is no print and the operator may be handling the tools, it sends `action:cancel`.
Examples include a refused `RESUME` or `RESUME_BASE`, an invalid `HOST_PRINT` parameter
and an `INDX_RETRY_CHANGE` that still needs an answer. A refused manual move during a
pause leaves the pause unchanged.

Klipper leaves the heater targets alone and discards queued lines up to `CANCEL_PRINT`.
If an unrelated command such as `G28` failed, Klipper can still run the next `RESUME` or
`HOST_PRINT`. It sends `action:resumed` if printing continues.

If Klipper still holds a pause from a finished job, only print or pause commands count
toward that old pause. Other lines belong to the next print. After the host resumes on its
own and sends 20 moves, an error that leaves the printer unchanged no longer pauses the print
again. These cases have been tested in simulation only.

**How OctoPrint sees errors.** OctoPrint can cancel a print or disconnect when it receives
`!!`, even during a pause. Klipper therefore distinguishes errors from messages on the host
connection. The screen and Moonraker still receive all these failures as errors.

| What failed | What the host receives |
|---|---|
| A command the host sent during normal streamed printing | Error (`!!`) |
| A screen or console action during a streamed print | Message (`//`) |
| A host command that leaves the print paused, such as a refused `RESUME` | Message (`//`) |
| A print line the host continued to send while Klipper was paused | Error (`!!`) because the print would miss that line |
| Any command after shutdown or during a local file print, including a file started by OctoPrint | Error (`!!`) |

These cases have been tested in simulation only.

**A host that sends lines ahead**, before the `ok` of the last one, is best told not to (in OctoPrint
that is the setting for unacknowledged lines). A failed tool change can't be asked about then and stops
the print, and every [pause](#a-pause-of-a-host-print) comes after those lines. Those behind a `PAUSE` or
`M600` line of its own run in that pause. A script that writes a whole file to the pseudo-terminal and
doesn't wait for any answer can be canceled, but not paused in order: what it writes runs on in the pause.
So does what a host sends that has more than 1000 lines on their way.

<a id="a-pause-of-a-host-print"></a>**When Klipper or the operator pauses a streamed print.**
A screen, console, filament runout or jam, heat break fan fault, lost nozzle or full waste bin
can trigger a pause while the host still has commands in flight.

1. Klipper sends `action:paused` to the host and reads until no new data arrives for 0.1 s.
   For a partial line, it waits up to 3 s for the rest.
2. Klipper runs the buffered lines before `PAUSE` saves the position and parks the head.
   A temperature wait delays the pause (“The print will pause after this step”).
3. `RESUME` continues with the next line. If a buffered command changed tools, the print
   continues with the new tool. In that case a screen-initiated `M600` reports that it
   skipped the filament change.

If those lines finish or stop the print, Klipper reports “That print is already over, so it
wasn't paused” and sends `action:resumed` so the host can proceed with another print.

Local files and a `PAUSE` outside a print need no such wait. If the head is in a dock or
in the waste bin, running the next line before parking could move it through a wall. In that
case the buffered lines run during the pause instead. The bin exception does not apply
when the print itself is purging there.

If a partial print line finishes only after the pause, Klipper refuses it, sends
`action:cancel` and turns off the heaters. Comments and pause commands are exempt.
A complete line sent after the 0.1 s quiet period can still run during the pause.
These cases have been tested in simulation only.

An `M112` works at once whenever it comes, also while another command runs and up to 1000 lines wait.

**Cancel, Pause and Resume of a screen while the printer heats.** A wait for a temperature (`M109`,
`M190`, `M191`, `TEMPERATURE_WAIT`, `SOAK_WAIT`, the waits in a tool change, a purge or a filament
change) keeps g-code to itself, and the command of a screen would only run after it. (Simulated only.)

- A **cancel** ends such a wait within a second, and then `CANCEL_PRINT` runs. The rest of the command
  that waited, and every other line of the file, is left out. The print counts as canceled, not as
  failed: `on_error_gcode` doesn't run. Who typed the wait in a console gets "Print canceled during heat
  wait". A move, a dwell (`G4`), a homing move and a mesh still go on to their end first.
- A **pause** ends `M190` and `M191` of a file at once. The bed and the chamber keep what they were
- A **pause** interrupts `M190` and `M191` in a local file immediately. The bed and chamber
  keep their targets. `RESUME` repeats the interrupted line. With a tool mounted, set a positive
  nozzle target before the wait, as the supplied slicer profile does. A recognized
  [startup pause](#startup-pause) can resume below extrusion temperature.
  step". That is also a pause of `M190` in the print of a host, or of a macro in its place.
- Each of them is **for the print that there was when it was sent**. If that print is over when its turn
  comes, nothing is done ("That print is already over, so it wasn't canceled"), and the next print is
  left alone ("Another print has started since, so it wasn't canceled. Try again if you mean this one",
  an error). While a cancel waits, a pause or a resume does nothing ("The print is being canceled, so it
  wasn't paused").
- A screen can name the print: `CANCEL_PRINT JOB=<n>`, `PAUSE JOB=<n>`, `RESUME JOB=<n>`, with the
  number in `printer.indx_toolchanger.job` (without the tool changer: `print_stats.job_count`). This is
  read only when the command is the whole script, but for comments, and the macro of that name doesn't
  get it. Other parameters (`RESUME JOB=<n> VELOCITY=50`) reach the command. A `JOB` that is no whole
  number is an error, and nothing is done.
- A **resume** is also for the pause that there was when it was sent. If somebody else lets the print go on
  and it is paused again before the resume gets its turn, that pause stays ("The print went on and was
  paused again since, so it wasn't resumed. Try again if you mean this pause", an error). A screen can name
  the pause that it shows, in the same way as the print: `RESUME JOB=<n> PAUSE=<m>`, with the number in
  `printer.indx_toolchanger.pause` (without the tool changer: `print_stats.pause_count`). Without `PAUSE` it
  is also for a pause that a screen has sent before it, as a command of its own, and that still waits for
  its turn. One without `PAUSE` that comes while the print isn't paused is for whatever pause there is when
  it gets its turn: only a number rules that out. With `FAN=0` it is refused if the heat break fan is known
  to stand still when it gets its turn, before it heats the nozzle ("The heat break fan isn't turning, so the
  print wasn't resumed. Check the fan first").

This is for what Moonraker, a screen of the printer (menu, touch) or another client of the API sends as
the one command of a script. What follows is for every `CANCEL_PRINT` and `PAUSE`, also one in a macro, in
a file or from the terminal of a host. (Simulated only.)

- If the `CANCEL_PRINT` macro fails, before the cancel in it or after that, the print is over all the
  same, its pause is too, and the heaters go off, unless the macro has begun the next print. (An
  `on_error_gcode` that fails turns them off as well.)
- A file whose last line has run may still take a moment to stop, and a macro in place of these commands
  may wait for something before it gets to the `PAUSE` or `CANCEL_PRINT` of Klipper. A print that comes
  to its end meanwhile is **complete**, and it stays that: nothing is canceled, no pause is held, and
  the next file can start at once. `PAUSE` and `CANCEL_PRINT` say so ("That print is already over, so it
  wasn't paused"); in a macro that is an error of `PAUSE`, so that the macro doesn't go on to park the
  head. The same for a pause that comes when a line of the file has failed.

A file counts as printing from the moment that its start is accepted, before its first line is read:
a command that is sent together with the start, or in the same script after it, finds a print that
runs.

`M23` and `SDCARD_PRINT_FILE` also take a name that differs from the file's only in upper and lower
case, as old hosts send it, if there is one such file. If there are several, the command is refused and
lists them. `File opened:` and `print_stats.filename` give the name of the file that was opened, not the
one that was sent. A delayed print (`PRINT_AFTER`) takes the exact name only, when it is set and when it
starts, also if a macro in place of `SDCARD_PRINT_FILE` waits before it starts the file: the name that a
delayed print was checked with means that very file until the next file is loaded. If a new version was
uploaded under that name meanwhile, that is what it prints, unless it was set with the version that somebody
has looked at (see below). If the file is gone when its time comes, the console says that the delayed print
wasn't started, and why: nobody is asked to clear the plate for it, and a failed print that is still loaded
stays loaded.

**Only the version of the file that somebody has seen.** A file can be replaced between the moment in which
somebody looks at it (its tools, its temperatures) and the start. `SDCARD_PRINT_FILE` and `PRINT_AFTER` take
up to three values that say which version is meant, and each one that is there is looked at:
`SIZE=<bytes>` and `MODIFIED=<time>` as Moonraker lists them (to 1 ms), and `SEEN=<time>`, the clock of the
printer right before the file was looked at. `SEEN` finds a file that was replaced by one of the same size
and with the same time: the system notes when a file was written, and nobody can set that. All times are in
seconds since 1970. It is the file that was opened to be printed that is looked at. If it is another one,
nothing is printed and no file is selected ("The file x.gcode has changed since it was checked, so it wasn't
printed. Check it again."). A macro in place of `SDCARD_PRINT_FILE` need not pass them on, and may take its
time, or use `M23` and `M24`: they are for the file with that name while the macro runs, and the file is
looked at when it is selected and when it starts. `PRINT_AFTER` looks at them when it is set, where a refusal
leaves another print that waits as it was, and again when the time has come and right before the start ("The
delayed print of x.gcode wasn't started: the file has changed since it was scheduled. Check it, then start or
schedule it again."). Simulated only.

A print from the virtual SD card (`SDCARD_PRINT_FILE`, or `M24` of a file selected with `M23`, also
the one that a host hands over) does not start in two more cases. The pause and the procedure that waits
stay as they were, and so does the selected file, unless the pause only begins while
`SDCARD_PRINT_FILE` opens its file: then no file is selected any more. The cases:

- **Klipper holds a pause**, of a print of a host that is over, of an SD print that a macro unloaded
  (`SDCARD_RESET_FILE`), or of a `PAUSE` typed at idle: "Cannot start an SD print while Klipper
  is paused. Run CANCEL_PRINT or CLEAR_PAUSE to end the pause." This needs no INDX.
- **Somebody may have a hand at the tools**: a filament load or change, the load of several tools,
  a cold pull or the guided calibration waits for an answer, or a dock is being calibrated by hand.
  The message says which one and how to end it, as in "Cannot start an SD print: a cold pull is
  waiting for an answer. Answer its prompt, or run _COLD_PULL_ABORT to end it." `printer.indx_toolchanger.hands_on`
  has that text (`None` when nothing waits), and a delayed print (`PRINT_AFTER`) goes by it too. A
  delayed print is also refused while the dock screws are tight, from the first dock that the guided
  calibration measures until **All loosened** (the saved variable `calibrate_screws`): it would pick
  its first tool from a dock that can't give way, with nobody there. One that was set before that
  doesn't start.

A paused SD print goes on as before: with `RESUME` after `PAUSE`, with `M24` after `M25`. `RESUME`
goes on with the print that was paused and with no other. If a macro unloaded that print since
(`SDCARD_RESET_FILE`; typed, that is refused in a pause), `RESUME` is refused, also when another file, or the same one again, is
selected: "The print that was paused is gone. Run CANCEL_PRINT or CLEAR_PAUSE to end the pause." The head
stays where it is, the selected file does not start, and Mainsail's `RESUME` does not heat the nozzle
or feed filament first. The same goes for the print of a host that Klipper paused: once the host has
said that it is over (`HOST_PRINT STATE=end`), or that the next one begins (`STATE=start`), `RESUME`
does nothing for the old pause.

`RESUME` does nothing at all, and no macro in its place (Mainsail's) heats, moves or feeds, in these
cases as well:

- **Klipper holds no pause**: after `CLEAR_PAUSE`, after a cancel, or a second time. It says "Print
  is not paused, resume aborted". That is no error, since a host that prints line by line may send
  one `RESUME` too many. A print that `M25` or the host alone paused goes on with `M24` or in the
  host, as before.
- **The filament change of the print (`M600`) is not done**, whether the nozzle is still in the waste
  bin or not: "Cannot resume the print: the filament change isn't finished. Answer its prompt, or
  run M600 to continue it." The last button of the change resumes the print. If what follows that button
  fails, `M600` brings the nozzle back into the bin and asks the last question again. (Or
  `G12 S91` takes the nozzle out of the bin, and then `RESUME` goes on with the print; before that it is
  refused and says so.) After a change whose print the host has ended,
  `CLEAR_PAUSE` ends the pause.
- **The nozzle is in the waste bin**, for Klipper's own `RESUME`: the way back is a straight line,
  and it would lead through the wall of the bin. The `RESUME` of `client.cfg` takes the nozzle out
  first (`G12 S91`), or back in for a print that was paused in there
  (`printer.pause_resume.paused_in_bin`). Without that macro the message says which of the two to run.
- **The tool of the print is not in the head**: "The print was paused with tool 5, and tool 2 is in
  the head. Pick tool 5 (INDX_PICK_TOOL TOOL=5), then resume." The rest would be printed in another
  filament, or in the air. Klipper notes the tool at each pause (`printer.pause_resume.paused_tool`,
  -1 for an empty head). It picks nothing by itself, since somebody may have a hand in the printer.
  After a nozzle that the print has lost, that is the lost one: put it back into its dock and pick it.

A paused print can get another tool on purpose, and `RESUME` goes on with that one: `INDX_SPOOL_JOIN`
in the pause, a tool mapping that gives its g-code tool another tool (`M863`, from the host that prints
or from a macro), and a `T<n>` or `P0` of the print itself, from the rest of a macro that paused it or
from a line that the host had sent behind its own `PAUSE`. (What somebody types in the terminal of a
host that does not send `HOST_PRINT STATE=pause` is not told from such a line.) A macro that parks the
tool in every pause has to pick it again before `RESUME`, not in it.

**A print that was paused with an empty head**, after its `P0` or before its first `T<n>`, goes on
without a tool: `RESUME` does not ask for a hot nozzle then, and heats and feeds nothing. Its next
`T<n>` picks and heats the nozzle. After a tool change that failed in a macro nobody knows which tool the
print needs: with an empty head `RESUME` asks for one, and goes on with whichever it gets. (One that is a
line of the print itself [asks what to do](#a-tool-change-that-fails-in-a-print).) A host that goes on
by itself after a pause of its own (`HOST_PRINT STATE=resume`) does not look at the tool. (Simulated
only.)

**`M24` after `M25` goes on from where the head is**: `M25` parks nothing, and notes no place to go back
to. So a command that moves the head or changes the tool (`T<n>`, `G12`, `G27`, a pick) is refused in
such a pause: "the print is paused with M25, and M24 would continue it from where the head is then. Run
PAUSE first, and RESUME to continue the print." After that `PAUSE` they work, and `RESUME` brings the
head back. If the print has another tool in the head all the same, or its nozzle was moved into the
waste bin or out of it, `M24` is refused and says what to do, and the commands for that are let in. Jogs
(`G1`) are not refused: move the head back before `M24`, or use `PAUSE` instead of `M25`. (Simulated
only.)

**A jog while a canceled object is left out.** The head waits where the last object ended, and Klipper's
place for the g-code is already further on, in the canceled object. A move that somebody sends then, in a
pause or not, starts from where the head is: `G91` moves by that much, and `G90` moves to the place that
was named, on the axes that were named. The next object is printed where it belongs. (Simulated only.)

Klipper's own `RESUME` is still there under the name that the macro gave it (`RESUME_BASE`), and is
refused in the same cases when somebody sends it.

`CLEAR_PAUSE` ends a pause whose print is gone, or that never had one. While the file that was paused
is still loaded it is refused, and so it is in the filament change of any print that is not done:
`RESUME` goes on with the print, `CANCEL_PRINT` ends it. (Without its pause the print could go on from
wherever the head is, with a hand still at the tool.) A macro may clear the pause as one of its steps,
as one that cancels the print by itself does. That is no error, and the macro goes on, but the pause
stays until the print is gone (`CANCEL_PRINT`, `SDCARD_RESET_FILE`, or the end that a host sends) and
then ends by itself. If the macro does not end the print, `RESUME` still continues it from where it stopped.

The pause of a print that is gone counts for no other print. While the next print of a host runs in it,
`M600` is refused before anything is heated or moved ("the print is over, but Klipper is still paused.
Run CLEAR_PAUSE to end that pause, then run M600 again."), `PAUSE` (also that of a runout) ends the old
pause and pauses the print that runs, and the idle timeout turns off what a print that is gone left on.
`printer.pause_resume.print_gone` says that the pause is such a one.

A pause of Klipper with no print (`pause_resume` paused, no file printing or paused, and no print
of a host seen) is **a pause with no print**: `PAUSE` typed at idle, or the pause that is left when
a host's print that Klipper had paused (`M600`) is cancelled in the host. It holds the place that
`RESUME` drives back to, so the commands that move the head are still refused, but the refusal says
how to get out: "there's no print, but the printer is still paused: run CANCEL_PRINT or CLEAR_PAUSE
to end that". It is no print for
`M600`, chamber cooling or filtration.

`printer.indx_toolchanger.print_active` is true while such a print runs or is paused, of a file or
of a host (`print_stats` stays at `standby` for a host's print, also in its pause), and in a pause
with no print. The macros of
`coreone/macros` take it for a print: the calibration, the self-test, the setup and its restart,
a load, an unload, a change, a purge (`LOAD_FILAMENT`, `UNLOAD_FILAMENT`,
`CHANGE_FILAMENT`, `PURGE_FILAMENT`, `LOAD_ALL`, `UNLOAD_ALL`, `CHANGE_ALL`) and a cold pull do not
begin then, and a question of theirs that is still on a screen is
refused - nothing homes, changes the tool, heats or cools, saves or restarts, and the same button
works once the print is over. A refused button also leaves the change as it was: the prompt stays
open, the change still waits, the tools of a `CHANGE_ALL` all stay queued, and a refused
`LOAD_ALL` queues nothing. An abort leaves the heaters of the print alone. Without a print, the
Abort of a load (`_LOAD_FILAMENT_ABORT`) turns the nozzle off, takes it out of the waste bin and
puts the tool into its dock, so keep clear of the head when you press it; a hot nozzle is wiped
first. For a load started with `LOAD_FILAMENT ... DOCK=0`, the abort leaves the tool in the
head, outside the bin. `[filaments]` gets the material when the filament is fed, after **Continue**:
a load that is aborted before that leaves the tool as it was, an empty one empty, and filament that
is pushed into it later is offered again. The question whether filament came out has an **Abort** as
well. A tool that was empty before the load counts as empty after it, whatever was fed, so that no
print takes it for a loaded one: `UNLOAD_FILAMENT TOOL=<n>` frees filament that is stuck in it, and a
load starts again from the beginning. A tool that had filament before the load keeps the material:
`CLEAR_FILAMENT TOOL=<n>` if there is none in it, or pull the filament out where a sensor sees it.
If the prompt waited until the
idle timeout turned X and Y off, or a step of the load ended with an error and the nozzle is not in
the bin, nothing is moved, and the message says how to dock the tool. A load of a tool that already
has filament in its nozzle heats the nozzle first and then feeds slowly all the way, as **Feed
again** does: the first push of a load is made with a cold nozzle, which is right for an empty one
and only grinds against filament that has set in it. The printer takes filament to be there if the
tool has filament in `[filaments]`, which is also so for a load that is started again after it has
fed (after the idle timeout at "Did filament come out?", say), or if it knows how far the tool's
filament is pulled back, as after a load that fed and was aborted. A tool that was unloaded is an
empty one again. `CHANGE_ALL` unloads a tool of its list that has nothing recorded if its sensor
sees filament, as `CHANGE_FILAMENT` does. Each button of a load,
of a change and of a cold pull carries the number of what it was shown for
(`_LOAD_FILAMENT_RUN LOAD=<n>`, `_CHANGE_FILAMENT_LOAD CHANGE=<n>`, `_CHANGE_ALL_LOAD CHANGE=<n>`,
`_COLD_PULL_PICK PULL=<n>`, and so their Abort): a button of an earlier one that another screen
still shows is refused and changes nothing, so it cannot move, feed or heat the tool of a later
one. The same command typed without the number answers the current one. The buttons of
`INDX_RELEASE_NOZZLE` (`RELEASE=<n>`), of a full waste bin (`WARNING=<n>`; the question of a paused
print also ends with that pause), of an autoload offer
(`OFFER=<n>`), of the filament change of a print (`CHANGE=<n>`), of a message about a print that was
paused (**Close**, `WARNING=<n>`: filament that is stuck, a tool that feeds nothing, the fan of the
heat break) and of a delayed print that asks for a
clear plate (`ID=<n>`) do the same. All of these numbers come from one count that is kept in
`[save_variables]` (`question_asked`), so none comes twice, also not after a restart of Klipper (a
number that can't be saved, as with a full disk, is an error, and nothing is asked): a
screen that reconnects and still shows a question from before it cannot answer the one that waits
now. In the setup, the self-test and the calibration every question has a
number of its own, and its buttons carry it (`_CAL_DOCK_MEASURE DOCK=<n> ASK=<n>`): a button that is
pressed twice, or on a screen that still shows an earlier question, is refused, so a second press of
**Measure** does not start the motors while you push the head into the next dock. Only one of a
load, a change and a cold pull can wait for an answer:
while it does the others do not begin, so finish or abort it first. Filament that is pushed into an
empty tool (`autoload.cfg`) is not offered to be loaded while a print of a file or of a host runs or
is paused, but once after it, and an offer that is answered in a print stays: the same button works
when the print is over. An offer that is still open when a print, a load of another tool, a change,
a cold pull or the calibration begins is shown again, with the same buttons: the prompt of the other
one has taken its place on the screens. The offer comes back once the other one waits for no step
and the printer is not moving. The last message of the other one may still be up then, and the
offer replaces it: "Cold pull complete", or "Calibration stopped" with its **Save** (`SAVE_CONFIG`
saves those measurements as well). A jog, a home or a heater that is set puts up no prompt and
brings no offer back, so what the offer shows by then stays: its list of spools, or the spool that
was scanned. After **Not now** it is not shown again. A material button of an offer looks at the
sensor and at the tool again: if
the filament was pulled out, the sensors do not answer or the tool has filament by now, it is
refused and nothing is picked, noted or closed.

**Which filament it is** comes after the material on the printer's own screen when the printer has
your [filaments from Filament DB](FILAMENTS.md#choose-your-own-spools-filament-db): first
the vendor, then the color or name. With one vendor the first question is left out, and two spools
of the same color show the grams that are left on them. The tool gets the vendor, name, color and
spool together with its material when the load feeds, as from Dockside. **Not listed** loads it with
the material alone, **Back** goes back one question, and **Not now** ends the offer. A spool that
another tool has is not offered. Without such a list, or with none of that material in it, the load
begins after the material. A page that asks this itself, as Dockside does, answers the offer with
`_AUTOLOAD_LOAD` without the `CHOOSE=1` of the printer's own buttons, and is not asked again.

**A spool that is held to an NFC reader** answers the same offer, if the Raspberry Pi has one
([Your filaments and spools](FILAMENTS.md#scan-a-spool-nfc-reader) says how to set it up). While an offer is up, also at
its question for the vendor or the color, the prompt then says which filament the tag names, and
**Load** loads it as if it was chosen by hand: a scan alone never moves or heats anything. **Another spool**
goes back to the materials. A spool of the inventory is noted with its number. For one that is not in
it, the tool gets the type, vendor, name and color of the tag and no spool, and nothing is added to
the inventory. A material that `[filaments]` does not know (PCTG, say) is asked for, and the tool gets
that material with the scanned spool. A tag that cannot be read, or that is no OpenPrintTag, is
said so, and the materials stay. Each scan takes the place of the one before, and the **Load** of an
earlier one is refused. With filament in two tools the scan is for the one that is asked about when the
spool is held to the reader: if the bridge has to look the spool up first and another question comes
up meanwhile, that scan does nothing, and the spool is held to it again. A number that several spools
of the inventory have chooses none of them: the tool gets the filament and no spool, and the log of
the bridge says so.
Without an offer, or once the load has begun, a scan changes nothing. One that comes while a print
runs or another question waits counts when that is over, if the offer is still up.

### Which command may run now

While a load, a change, a cold pull or the guided calibration waits for an answer, or a dock is
being calibrated by hand, somebody may have a hand at a tool. And in the middle of a print a
command from a console or a button can ruin it. One check looks at every command that is sent,
from a screen, a console, a timer or a file, when its turn comes
(`klippy/extras/indx_gate.py`, loaded by `[indx_toolchanger]`; there is nothing to configure):

| Commands | In a print or its pause | While something waits for an answer |
|---|---|---|
| Loads, unloads, changes, purges, cold pulls, `SCREEN_*`, the setup, the self-test, the calibration and each measurement of it (`COREXY_HOME_CALIBRATE`, `INDX_DOCK_CALIBRATE`, `INDX_CLEANER_CALIBRATE`, `INDX_FILAMENT_SENSOR_CALIBRATE`, ...), and the buttons of their questions | refused | refused, except the answer to the question itself, `COLD_PULL` and `CALIBRATE_PRINTER` once more (they show or explain their own question), and a load or a cold pull at the two questions of the calibration that ask for filament (filament sensors, nozzle offsets) |
| What a print does too: `T<n>`, `P0`, `G27`, `INDX_PICK_TOOL`, `INDX_PARK_NOZZLE`, `G28`, `COREXY_HOME`, `G12`, `INDX_CLEAN_NOZZLE`, `BED_MESH_CALIBRATE`, `G427`, `INDX_TOOL_OFFSET_CALIBRATE`, `INDX_PA_CALIBRATE`, `SHAPER_CALIBRATE`, `INDX_SPOOL_JOIN`, `M870 O` and `C`, `CHAMBER_VENT PRINT=` and `PRINT_END=1`, ... | taken from the file that prints, refused from anywhere else while it prints; taken in a pause, except for what goes down to the bed (see below) | refused, also in a print; and until the filament change of the print (`M600`) is done |
| `PAUSE`, `RESUME` and `M601` | taken | refused: with no print, `PAUSE` would park the head all the same |
| `CLEAR_PAUSE` | refused while the paused file is loaded or the filament change of the print is not done; as a step of a macro it waits until the print is gone | taken |
| What the print can not do without: its tool mapping (`M863` with a change, `INDX_TOOL_MAPPING KEEP=1` and `RESTORE=1`), the filaments that were allowed for it (`INDX_ALLOW_FILAMENT`), its motors (`M84`, `M18`, `SET_STEPPER_ENABLE`), its file (`SDCARD_RESET_FILE`), and Klipper itself (`SAVE_CONFIG`, which restarts it) | taken from the print itself, refused from anywhere else, also in its pause | taken |
| What ends something (every Abort, Close and Stop, `CANCEL_PRINT`), and what moves nothing (temperatures, settings, reports) | taken | taken |

A refusal changes nothing, leaves the open question open, and says what is going on and how to end
it: "T3: a filament load is waiting for an answer. Answer its prompt, or run _LOAD_FILAMENT_ABORT to
end it."
A load does not take the place of one that waits, and a change not that of another change: whoever has
a hand at the first tool does not know of the second. Abort the first one, then start the other. A
pause with no print (`PAUSE` at idle, or one that a host left) is no print here: what waits for an
answer still counts in it. The filament change of a print whose host ended it waits until
`CLEAR_PAUSE` or `CANCEL_PRINT` ends its pause.

**In the pause of a print the part is still on the bed.** Whatever goes down to the bed or to the
nozzle sensor beside it is therefore refused until the print is resumed or canceled: `G28` and
`G28 Z`, `G29`, `BED_MESH_CALIBRATE`, `PROBE`, `PROBE_ACCURACY`, `PROBE_CALIBRATE`, `G427`,
`INDX_TOOL_OFFSET_CALIBRATE`, `INDX_TOOL_OFFSET_MEASURE`, `NOZZLE_CLEAN_GATE`, `LOAD_CELL_TOUCH`,
and `SHAPER_CALIBRATE` and `TEST_RESONANCES`, which shake the head low over the middle of the bed.
This is also checked for the steps of a macro, so a macro of your own can't do it either. A home of
X and Y alone (`G28 X Y`, `COREXY_HOME`) is taken: `PAUSE` has lifted the head off the part, and
`RESUME` goes back to where the print was. After `M25` it is refused, because the head was not
lifted and `M24` would continue the print from the corner where the home ends.

**From the waste bin the straight way to the bed is through its wall.** A bed mesh and a
resonance test go to their first place in one line from wherever the nozzle is. Once such a
command is let in, the same check takes a nozzle that is in the nozzle cleaner out by the
cleaner's way first, as a tool change does: see [the nozzle cleaner](#nozzle-cleaner), "A tool
change knows the bin".

It does not matter who sends the command, whether Klipper still holds the pause, or by which name a
command is sent: what a macro renamed (`rename_existing`) has the rule of the command it was. The
one line that is let in beside an open question is one that a host sent for its own print before it
knew of the pause for the filament change; it would be missing in the print.

The row about what the print can not do without is there for what a screen sends to tidy up after
one print, and that comes when the next one runs already. Taken all the same: `M863` alone (it
lists the mapping), `M84 E` (the motor of the extruder, also by its name), `M84` of the idle timeout, and
`SDCARD_RESET_FILE` in the print of a host, which has no file. Spool joins (`M864`) may be made and
taken back in a print. Heaters are never refused: `TURN_OFF_HEATERS`, `M104 S0` and `M140 S0` turn
them off in any state. To end a print whose host has gone without a word, send `CANCEL_PRINT`.
`RESTART` and `FIRMWARE_RESTART` always run too, because they are what gets a stuck printer going
again. In a print they end it without asking.

Three things are taken after all: `UNLOAD_FILAMENT` of the tool that the first prompt of a cold pull
asks to be unloaded, `INDX_PICK_TOOL` of a cold pull's own tool (its next step says so if the tool
was put away), and `SCREEN_PICK` in the pause of a print whose nozzle was lost. Not while the filament
change of that print waits (`M600`), as a hand may be at the tool: put the nozzle back into its dock,
and `M600` picks it up and goes on with the change.

What the check does not see: moves (`G0`, `G1`), what a command runs itself (a macro of your own that
picks a tool is your macro's responsibility; `INDX_SPOOL_JOIN` and the lever of the vent look
themselves, whoever runs them), what the printer does of its own accord about a runout, a lost nozzle
or a chamber that is too hot, and whether a line of a host's stream belongs to its print or was typed
there. No print starts while a question is open, of a file or of a host that announces it
(`HOST_PRINT`).

`UNLOAD_ALL` and `PURGE_FILAMENT` follow the first row, and so does `INDX_CLEAN_TOOLS`. A second `COLD_PULL` is refused as well: answer the
prompt of the first one, or `_COLD_PULL_ABORT` ends it and turns its heater off. A cold pull that
was left does not stop a new one, which ends it first: its step ended with an error, the idle
timeout turned the printer off, or a print has begun since. A cold pull whose prompt is answered
after the idle timeout goes on: each step heats again, and the last one homes X and Y again. Z is
not homed then, and a move of X or Y through a bed mesh is a move of Z, which Klipper refuses
without a home: so that step clears the mesh that the last print has left, as a load and an unload
do.

The cleanup a second
after a cancel (`cancel.cfg`: the bed down, the vent closed, the head parked) moves nothing when
another print runs or is paused by then, or a load, a filament change, a cold pull, a calibration
or a self-test waits for an answer: the console says so, and that the vent stays open (`M870 C`
closes it). Another print is a print of a file that runs or is paused, or one that began, or a pause
that came, since the cancel (`_AFTER_CANCEL` notes `print_stats.job_count` plus `host_prints`, and
`pause_resume.pause_count`): the print that was cancelled still runs out its last moves in that
second. A cancelled print of a host is over for the tool changer at once: `CANCEL_PRINT` ends it,
before the host says `HOST_PRINT STATE=end`. A print that is canceled before it has homed Z (it
homes X and Y, moves the vent and picks its tool first) leaves the bed where it is, and the mesh of
the print before it is cleared before the head goes to the back, for the same reason.

**Temperatures** belong to tools. `M104`/`M109` with `T<n>` set the target of tool *n*; without `T`
they mean the tool in the head. Only that one is heated — a parked nozzle is cold, and the target
of a tool is applied when it is picked. `M109` for a parked tool does not wait.
`SET_HEATER_TEMPERATURE HEATER=extruder`, which is what Mainsail and Fluidd send, is `M104`
without a `T`: it sets the target of the tool in the head, and that target is kept with the tool.
`TURN_OFF_HEATERS` clears all targets. Without a nozzle in the head the heater can not be turned
on at all.

**Tool offsets** (`tool<n>_offset`: where nozzle *n* is relative to where the tool head is taken
to be) are applied as a move transform, so they do not touch `SET_GCODE_OFFSET`. After a change
the head returns to where the g-code position was, with the new offset — as far as the axes go:
at the end of an axis (right after homing, for one) the new nozzle may not reach the place of the
last one, and the head then stops at the limit, as it does in Prusa's firmware. Only the
differences between the tools matter; the [calibration](#tool-offset-calibration) measures them.

With a nozzle that is its own Z probe (`[load_cell_probe]`), the offset of the tool in the head is
the offset of the probe. Homing Z and every probe result take its Z into account: the bed is where
*the nozzle* touched it. Its X and Y are the X and Y offset of the probe: what probes a list of
points (`BED_MESH_CALIBRATE`, `Z_TILT_ADJUST`, …) puts the nozzle on them, and a probe result is
for the place of the nozzle. A bed mesh or a Z home is therefore right whichever tool it was made
with. (`PROBE_CALIBRATE`, if
it is used at all, wants a tool with a Z offset of zero.)

A `[bed_mesh]` is looked up where the nozzle is, not where the tool head is: the X/Y offset of the
tool in the head is kept as the offset of the mesh lookup (what `BED_MESH_OFFSET X= Y=` sets — a
value set by hand is replaced at the next tool change). Two tools at the same place of a print
get the same correction.

**Z** is raised by `z_hop` for a change and returned afterwards. Z is left alone when it is not
homed. X and Y are homed if needed (`home_if_needed`).

### Configuration

The coordinates must be those of Prusa's firmware for the default dock positions to fit: X homes at
the low end, Y at the high end, and `position_min` of Y has to reach the docks (Prusa: X from -1,
Y from -34.5; the docks are at Y -29).

```ini
[indx_toolchanger]
#tools: 8
#extruder: extruder
#state_file: <directory of printer.cfg>/indx_toolchanger.state
#dock_x: 2, 37, 72, 107, 154, 189, 224, 259   # where the docks are expected
#dock_y: -29
#dock_tolerance: 1.0        # a dock further away than this is not accepted
#dock0_position: x, y       # written by SAVE_CONFIG after a calibration
#tool0_offset: 0, 0, 0
#safe_y_offset: 28.6        # in front of a dock: clear of everything
#unlock_y_offset: 10.6      # in front of a dock: where an empty head is opened
#home_clearance_docks: 7    # docks in front of which a home is not safe: the
#                           # head steps to the left from there after a change
#home_clearance: 40         # by this much
#travel_speed: 300
#dock_speed: 100
#open_head_speed: 250
#z_hop: 2.0
#z_hop_speed: 10
#lock_distance: 12.3        # extruder mm
#unlock_distance: 11.2
#partial_unlock_distance: 1.3
#wiggle_distance: 0.27
#finish_lock_distance: 1.2
#lock_speed: 40
#partial_unlock_speed: 35
#wiggle_speed: 13.3
#lock_accel: 1250
#lock_current: 0.65         # A (RMS), needs a [tmc... extruder] section
#wiggle_current: 0.2
#dock_dwell: 0.150
#nozzle_timeout: 5.0
#park_retries: 2
#pickup_retries: 1
#home_if_needed: True
#bump_speed:                # the check that a dock is free; default:
#                           # homing_speed of stepper_y
#bump_current:              # X/Y motor current for it; default: unchanged
#bump_tolerance: 0.5        # a head stopped further from the dock was stopped
#bump_retreat: 25.0         # behind safe_y_offset, after a dock was not free
#calibration_current: 0.35  # X/Y motor current for the push into the dock
#calibration_speed:         # default: homing_speed of stepper_y
#calibration_backoff: 2.0
#calibration_push: 12.0
#calibration_retreat: 30.0
#calibration_y_correction: 1.0
```

The Core One L has other dock positions (`indx_dock_position_defaults.hpp` in Prusa's sources) and
a shorter `unlock_y_offset`; they are marked as provisional there and are not defaults here.

### Commands

- `T0`…`T7` — change to a tool. Prusa's parameters are understood: `S1` do not return in X/Y,
  `L0` no Z lift, `D0` do not return Z.
- `P0` — park the tool, same parameters.
- `M104` / `M109` with an optional `T<n>` — see above. `M109 R<temperature>` sets the target and
  waits for the nozzle to get there from either side (`S` only waits for it to heat up), and
  `M109 C<temperature>` waits for the nozzle to reach a temperature on its way up without
  changing the target — both as Prusa's start g-code uses them, and both only wait for the
  nozzle in the head.
- `G27 W3 [Z<mm>] [P<0|1|2>] [A<angle>] [R<mm>] [V<mm/s>]` — go to the front of the dock of the
  tool in the head, as the tool change of Prusa's slicer profile does before `T`: `Z` and `P`
  are the lift (`P2` by `Z`, `P1` to `Z`, `P0` to `Z` if the nozzle is below), `A` the angle of
  the ramp that Z is raised on while X and Y move, `R` a retraction that is made on the way and
  `V` its speed — the filament of a nozzle that is put away is pulled back on the move, so that
  nothing is left on the print. `A` is 0 to 90 degrees, the "Ramping slope angle" of the slicer.
  At 0 and at 90, and without `A`, there is no ramp, as in Prusa's firmware: Z is raised first,
  then X and Y move. Other `W` are an error.
- `INDX_FINISH_LOCK` — tighten the lock of a nozzle that was just picked, without extruding. The
  first extrusion after a pick does this by itself; Prusa's profile makes that extrusion
  (`G1 E1.6`) while the nozzle is still below the temperature that Klipper extrudes at.
- `INDX_PICK_TOOL TOOL=<n>` (with the parameters of `T`, as `S=1`, `L=0`, `D=0`) and
  `SET_INDX_TOOL_TEMPERATURE TOOL=<n> [TARGET=<temperature>]` — the same as `T<n>` and
  `M104 T<n>`, but always for tool *n* of the printer. `T` and `M104` are what a g-code file
  says, and go through the [tool mapping](#tool-mapping-and-spool-join) if there is one; these two
  are for menus and macros that name a dock.
- `INDX_SET_TOOL TOOL=<n>` — tell which tool is in the head (`-1`: none). Checked against the
  nozzle sensor. **Nothing checks that it is the right one**; a wrong number parks the nozzle in
  a dock that may be occupied.
- `INDX_PARK_NOZZLE [DOCK=<n>]`, or `M1984 [T<n>]` as in Prusa's firmware — park the nozzle that
  is in the head into dock *n*, after a check that the dock is free (above). The nozzle is tool
  *n* from then on. Without a dock: the one of the tool in the head, if that is known.
- `SET_INDX_TOOL_OFFSET TOOL=<n> [X=] [Y=] [Z=]`, then `SAVE_CONFIG`. The
  [calibration](#tool-offset-calibration) does this by itself.
- `INDX_TOOLCHANGER_STATUS`
- `INDX_DOCK_CALIBRATE DOCK=<n>`, `INDX_DOCK_ACCEPT`, `INDX_DOCK_ABORT`, `INDX_DOCK_ASIDE` — below.

`printer.indx_toolchanger` has `state` (`unchecked`, `ready`, `unknown_nozzle`), `tool` (-1: none),
`head_open`, `busy` (a tool change is under way), `notice` (a lost nozzle, until the head holds a
tool again or `INDX_SET_TOOL TOOL=-1` says that it stays empty), `targets`, `docks`, `offsets`, `calibrating`, `head_in_dock` (the dock that the head
was put into by hand, or that a tool change was cut short in, until it is out), `out_of_docks` (X
and Y are homed and the head is in front of the docks as they were calibrated - from the front
of the one with the smallest Y on, wherever along the row the head is: from there it may go on
over the bed; the homing script and `SCREEN_MOVE` ask this), and for a record of
how it does:

- `stats` — since Klipper started: `changes`, `print_picks` (the changes of them that fetched a
  tool for a print), `failed_changes` (a tool change that did not end with the tool that was
  asked for), `park_retries`, `pickup_retries`, `lost_nozzles`.
- `last_change` — `id` (counts up, 0: none yet), `from_tool`, `to_tool`, `completed`, and in
  seconds `duration`, `park_time` and `pickup_time`. A change that fails half way keeps the
  times of the parts that it did.
- `extruded` — per tool, the filament in mm that G-code has fed through it since Klipper started,
  retractions taken off, the purges of the nozzle cleaner and the rams of the automatic retraction
  (with what pushes the filament forth again) included; `extruded_id` is new at each
  start of Klipper. The difference between
  two readings with the same `extruded_id` is what the tools used in between: for a print, also
  with a tool mapping, a spool join, its purges, or a cancel.
- `print_active` — a print runs or is paused: a file, or a print that a host streams to the
  pseudo-terminal (see above), which `print_stats` does not see; and a pause with no print. It
  is up to date when it is read: a host that began to print since the last five-second check
  counts, and the read leaves that check as it was. G-code of the API moves the printer but is
  no print, and so is a line typed in the terminal of a host.
- `pause_without_print` — `print_active` is only a pause with no print (see above);
  `pause_hint` is then what a refusal adds: " (there's no print, but the printer is
  still paused: run CANCEL_PRINT or CLEAR_PAUSE to end that)", and empty otherwise.
- `hands_on` — somebody may have a hand at the tools: what waits for an answer (a load, a change, a
  cold pull, the calibration, a dock calibrated by hand, the filament change of a print) and how to
  end it, as a text for a refusal; `None` when nothing waits. No print starts then (see above).
- `host_print` — a print of a host runs or is paused.
- `host_paused` — that print is paused, as its host said with `HOST_PRINT STATE=pause`.
  `host_pause_temp` is what the idle timeout switched the nozzle off from in that pause, or 0.
- `host_prints` — how many prints of such a host there were since Klipper started, each counted
  once, also one that was over before anybody looked. `print_stats.job_count` counts those of
  files. A print that starts later (`PRINT_AFTER` of [coreone/macros](../macros/README.md))
  compares the sum of the two with the sum when it was set and when "Is the plate clear?" was
  shown: after a print of a host it asks again, also for an answer given before that print.
- `job`, `job_source`, `job_state` — the print job: one record of the print that runs or is
  paused, of a file or of a host. `job` is a number that goes up by one for every print of
  either source and is never used again while Klipper runs (it starts at 0 with Klipper, as
  `print_stats.job_count` does). A print that began and ended between two looks gets its
  number too, and two prints back to back are two. `job_source` is `file`, `host`, or `None`
  when there is no print. `job_state` is `printing`, `paused` (a pause of `print_stats`, a
  `HOST_PRINT STATE=pause`, or a `PAUSE` of Klipper in a host's print) or `none` (over,
  cancelled, or no print yet; a pause with no print is `none` as well). When a host hands its
  print to the SD card, the file is the next job. What is left of the host's print after the
  file, until its `HOST_PRINT STATE=end`, is no job of its own (`job_state` is `none`), but it
  is still a print for `print_active` and `host_print`, as before. Klipper sections get each change
  once, as the tool changer sees it, with the event `indx_toolchanger:job` (number, source,
  state, state before). Chamber cooling, filtration and protection, and `M600` of the macros,
  tell one print from the next by this number. The event `indx_toolchanger:change` says that a tool
  change begins (`True`, with nothing moving) and that it is over (`False`, also after an error).
- `pause` — a number that goes up by one with each pause of a print, whatever paused it: `PAUSE`, `M25`,
  `M600`, a sensor, or a host. While `job_state` is `paused` it is the number of that pause, and it tells
  one from the next of the same print. A print that is paused already isn't paused again. It is for
  comparing, not for counting: a file that is cancelled while it runs also takes a number, for example.
  `print_stats.pause_count` is the part of the files.

With a `[filaments]` section, the filament of the printer is the one of the tool in the head:
`printer.filaments.active_tool` follows the tool changer (-1 for an empty head or an unknown
nozzle), and `SET_FILAMENT` without `TOOL=` is for that tool. With an empty head it asks for
`TOOL=`.

**Which materials a tool can be loaded with.** `LOAD_FILAMENT`, `LOAD_ALL`, `CHANGE_FILAMENT`,
`CHANGE_ALL` and an autoload offer take a name of the list of `[filaments]`
(`printer.filaments.available`: the presets, `TPU`, `TPE`, `NYLON` and `POLYCARBONATE`, and your own
`[filaments NAME]` sections). They also take a preset, or one of those four, with more behind it
that does not begin with a letter: `PETG-CF`, `PLA+`, `PA6-CF`, `FLEX-85A`, `TPU-95A`. Such a name
is noted as it is written and has the temperatures and speeds of the material it begins with, so
`TPU-95A` is a flexible filament. A name that goes on with a letter is another material (`PCTG` is
not `PC`, `PAHT` is not `PA`): it is refused until it has a `[filaments NAME]` section of its own.
Such a section has the values that it gives and the defaults for the rest (no chamber temperature,
no filtration), and nothing of the material that its name begins with. Without one the printer
knows nothing about the material: a print with `PCTG` leaves the chamber vent as it is, and a file
that was sliced for `PCTG` is not one for a tool with `PC`. A name with a blank after its preset,
or with nothing between the two, is another material as well: `PC Blend` is noted without its
blank, as `PCBLEND`, and that and `PETGCF` no longer have the values of `PC` and of `PETG`. Write
`PC-BLEND` and `PETG-CF`. For a tool that has such a name saved from an earlier version, run
`SET_FILAMENT TOOL=<n> TYPE=<material>` once (`TYPE=PC-BLEND`, say): until then the printer has no
temperatures for it, and a print of a file that was sliced for `PC` stops at its start with
"FILAMENT MISMATCH". A
change without `FILAMENT=` gives a tool the material that it has. If that is one that cannot be
loaded (`SET_FILAMENT` notes any name), the change asks for `FILAMENT=`. All of this is checked, for
every tool of a `CHANGE_ALL`, before anything is picked, unloaded or noted.

`M865 S"<name>" T<nozzle> P<preheat> B<bed>` sets the temperatures of a material and keeps them, under
the name as it is written (`PLA+` is neither `PLA` nor `PLA-CF`); `M865 S"<name>" R` goes back to the
defaults. A temperature that is less than 5 °C below the `max_temp` of its heater is refused, and one
that was saved and is too high for the printer now is ignored when Klipper starts, which says so. In
a `[filaments NAME]` section it is an error of the configuration.

<a id="the-filament-that-a-file-was-sliced-for"></a>**The filament that a file was sliced for.** The
start g-code of `coreone/slicer` sends `FILAMENT_CHECK TOOL=<n> MATERIAL="<material>"` for every tool
that the print uses, after the nozzles are checked and before anything is heated or moved:

| The tool has | The print |
|---|---|
| The same material, also by its other name (`TPU` and `FLEX`) or as a variant of it (`PETG-CF` for a file for `PETG`) | goes on |
| Another material | ends with "FILAMENT MISMATCH" |
| None recorded, and none was ever taken out | goes on, and the tool is recorded with the material of the file; the console says so. If the file is then refused for another tool, the record is cleared again |
| None recorded, since its filament was taken out or ran out | ends with "FILAMENT UNKNOWN": something else may be in it now |

- `TOOL` is the tool of the file, as the `T` of `M862.1`: with a
  [tool mapping](#tool-mapping-and-spool-join) the tool that prints for it is looked at, and the message
  names that one. The tool of a spool join is looked at when it takes over.
- A material that the printer has no temperatures for is compared by its name. `LOAD_FILAMENT` refuses
  `PCTG` without a `[filaments PCTG]` section. A tool with PCTG that was loaded as `PETG` for that reason
  is refused for a file that was sliced for `PCTG`. Add the section and load it as `PCTG`. Or run
  `SET_FILAMENT TOOL=<n> TYPE=PCTG` after the load: that forgets which spool is in the tool, and the
  nozzle is cleaned at `default_cleaning_temp` before the mesh, as the printer has no temperature for it.
- `INDX_ALLOW_FILAMENT TOOL=<n> MATERIAL="<material of the file>"`, sent before the print, lets it go on all
  the same. It is for a screen that has asked ("Print anyway"). `TOOL` is the tool of the printer here. It
  holds for the next print only, for that material, and as long as the tool has the filament that it had
  then. `INDX_ALLOW_FILAMENT CLEAR=1` forgets what was allowed. `INDX_TOOL_MAPPING KEEP=1` puts it away with
  the tools of a print that starts later.
- `ON_MISMATCH=WARN` behind a `FILAMENT_CHECK` line makes it a warning, for every print of that file.
- A file that was sliced with an older start g-code has no such lines and isn't checked. Import the
  profile again and slice it again. Simulated only.

<a id="the-build-sheet-of-a-print"></a>**The build sheet of a print.** With a `[sheets]` section the
printer knows which build sheets there are and which one is on the bed: the one that somebody selected
last. Nothing senses the sheet, so the check is only as good as that.

```ini
[sheets]
sheets: textured, smooth, satin
#default_sheet: textured   # until one is selected (default: the first)
#type_textured: textured   # what a sheet is, if its name doesn't say it: textured, smooth, satin,
#                          # nylon, pp, or other (not checked)
#check: error              # a sheet that the first material of a print isn't for: error, warn or off
```

`SET_SHEET NAME=smooth` selects one, and it stays selected over a restart. `LIST_SHEETS` shows them. The
start g-code of `coreone/slicer` sends `SHEET_CHECK FIRST="<material>" MATERIALS="<material>,..."` after
the nozzles are checked and before anything is heated or moved. `FIRST` is the material of the tool that
begins the print. What is said of a material is from the columns "Sheets" of
[Prusa's Filament Material Guide](https://help.prusa3d.com/filament-material-guide), as it was on
2027-01-01:

| | textured | smooth PEI | satin | PA Nylon | PP |
|---|---|---|---|---|---|
| PLA | yes | yes | yes | no | told ¹ |
| PETG | yes | glue stick | yes | yes | yes |
| ASA, ABS, PC | glue stick | glue stick | yes | no | yes |
| CPE, NGEN | yes | glue stick | yes | no | no |
| PVA, BVOH | yes | yes | yes | no | yes |
| HIPS | yes | yes | yes | no | no |
| PP | no | told ² | – | no | yes |
| FLEX (TPU, TPE) | yes | glue stick | told ³ | – | yes |
| PA | glue stick | no | glue stick | yes ⁴ | no |
| PVB | no | yes | yes | no | yes |

¹ "First, print with PP". ² With PP tape. ³ The guide has nothing;
[the page of the sheet](https://help.prusa3d.com/article/satin-steel-sheet_196526) asks for a glue stick.
⁴ From [the page of the sheet](https://help.prusa3d.com/article/special-pa-nylon-steel-sheet_341570).

- **No:** the print ends with "WRONG SHEET". Select the sheet that is on the bed, or change it.
- **Glue stick:** the print ends with "GLUE STICK NEEDED". `SET_SHEET NAME=smooth GLUE=1` says that it's
  on. That holds for every print, also after a restart, until a sheet is selected again. Prusa warns that
  PETG and TPU can damage a
  [smooth sheet](https://help.prusa3d.com/article/flexible-steel-sheets-guidepost_2195) without it.
- **Told**, and **–** (the guide has nothing): a line in the console, and the print goes on. So it is for
  materials that the guide doesn't have (PCTG, PET, PPS, PEBA) and for composites (`PETG-CF`), whose row
  is empty there.
- **The materials of the other tools** never end a print: the file doesn't tell whether they touch the
  sheet or only print higher up. What isn't for the sheet is a warning.
- **No sheet selected yet**, or one of the type `other`: the print goes on. For the first of the two a
  line in the console says so.
- `SHEET_CHECK` sets the Z offset of the selected sheet too (`SHEET_SAVE_Z`), with `check: off` as well.
  Before, the first print after a start of Klipper went without it.
- Without a `[sheets]` section the line does nothing. A file that was sliced with an older start g-code
  doesn't have it. Simulated only.

`TEMP=` of `LOAD_FILAMENT`, `UNLOAD_FILAMENT`, `CHANGE_FILAMENT` and `PURGE_FILAMENT` is checked at
the same point: a number from `min_extrude_temp` to `max_temp` of `[extruder]`.

**Numbers that a command cannot mean** are refused in the same way, before anything moves, heats or is
noted: `HARDENED`, `DOCK`, `ENABLE`, `EMPTIED` and `CANCEL` of the macros are `0` or `1` and nothing
else (not `1.5`, `2` or `yes`), a tool is a whole number, and `nan` and `inf` are no numbers, for the
macros and for every command whose decimal numbers Klipper reads (`get_float`). `SCREEN_FEED` refuses
less than 0.001 mm.

**Filament by hand.** `SCREEN_FEED TOOL=<n> LENGTH=<mm>` turns the extruder of the tool in the head, and
the head stays where it is. It pushes up to 10 mm, to see what comes out of the nozzle. With a negative
length it pulls up to 60 mm, for a piece of filament that is left in a tool, as after a cold pull whose
strand didn't come out by hand. Repeat it if that isn't enough. The nozzle has to be hot, also for a tool
that is recorded as empty: heat it first, for example with
`SET_INDX_TOOL_TEMPERATURE TOOL=4 TARGET=215`. Filament that is 55 mm or more back from the nozzle, in one
pull or in several, is as far back as after `UNLOAD_FILAMENT`. The printer then records the tool as empty
and says so. A screen can read both limits, `max_push` and `max_pull`, from
`printer["gcode_macro SCREEN_FEED"]`. With `MAX_BACK=<mm>` a pull is refused if the filament of a loaded
tool would be further back than that after it. That is for a button that is tapped and is not meant to
unload the tool: another screen may have pulled at the filament since.

**Which filament a tool has**, beyond its material, as Prusa's filament slots keep it: its vendor,
its name and its colour, and the filament and spool of the owner's inventory (Filament DB) it is.
Pages and slicers read it per tool in `printer.filaments.slots`: `material`, `vendor`, `name`,
`color` (`#rrggbb`), `filament_id`, `spool_id`; the last five are `None` while nobody said.

- `SET_FILAMENT TOOL=<n> TYPE=<material> VENDOR="<vendor>" NAME="<name>" COLOR=<rrggbb>
  FILAMENT_ID=<id> SPOOL_ID=<id>` sets the material with its spool; each of the five is optional.
- `LOAD_FILAMENT TOOL=<n> SPOOL=<spool_id>` loads a spool of the inventory and notes all of it when
  the load feeds. The inventory is `printer.filament_stock.spools`: `spool_id`, `filament_id`,
  `type`, `vendor`, `name`, `color`, `left_g`, and for prompts `label` (the name without vendor and
  material) and `vendor_key`. The bridge of Filament DB sends it with the request
  `filament_stock/set` (in Moonraker `printer.filament_stock.set`, `{"spools": [...]}`, at most
  1000), which replaces the whole list. Klipper keeps it in memory only: it is empty after a start
  until the bridge sends it again, and while Filament DB is switched off.
- `LOAD_ALL TOOLS=<n,n,...>` and `CHANGE_ALL TOOLS=<n,n,...>` take a material and a spool for each of
  their tools: `FILAMENTS=<material,...>` and `SPOOLS=<spool_id,...>`, in the order of `TOOLS`, with as
  many entries. An empty entry (`SPOOLS=<spool_id>,,<spool_id>`) is a tool that has none there. All of it
  is checked before the first tool is picked. A printer that doesn't know these lists ignores them and
  loads one material into every tool: a screen offers them only where
  `printer["gcode_macro _FILAMENT_QUEUE"].per_tool` is there.
- `printer.filament_stock.reader` says whether an NFC reader is ready, and
  `printer.filament_stock.scan` what was held to it last: `number` (counted from 1; 0 before the
  first), `last` (the number of the last tag that was read, whose scan may still be to come: a question
  that comes up now takes only what is numbered after it), `match` (`spool`: one of the inventory; `filament`: only its filament is known there;
  `None`: from the tag alone), `spool` (the fields as above; `spool_id` only for a `spool`),
  `loadable` (whether a tool can be loaded with that material) and `problem` (`unreadable`,
  `not_openprinttag`, `not_filament`, or `None`). The bridge sends them with `filament_stock/reader`
  (`{"ready": true}`) and `filament_stock/scan` (`{"match": …, "spool": {…}}` or `{"problem": …}`, with
  the `number` that `filament_stock/scanning` gave out when the tag was read).
  `LOAD_FILAMENT TOOL=<n> SCAN=<number>` loads the last scan, as the button of the offer does; its
  `FILAMENT=` may be another material than that of the spool.
- `SET_FILAMENT_SPOOL TOOL=<n> …` the same five alone: the spool of the material that the tool has,
  after a load or for a new spool of the same material in a filament change. With none of them it
  forgets which spool it was. **A call names the whole spool**: what it leaves out is not kept from
  before (`SET_FILAMENT_SPOOL TOOL=0 COLOR=ff0000` leaves vendor, name and both ids empty), as a
  spool that went in is another one.
- **Whatever sets a tool's material forgets its spool**: `SET_FILAMENT` without the five, a load
  (`LOAD_FILAMENT` sets the material when it begins to feed), `M865 L`, a print that adopts its material, a removal that
  a filament sensor sees, `CLEAR_FILAMENT`. A tool that was loaded again holds a spool that nobody
  has named yet. A removal while a print runs or is paused, of a file or of a
  [host](#tool-changing), forgets nothing until the print is over: a filament change of the print
  puts another spool of the material in. If the filament is not back by the end of the print (it ran
  out), the tool is empty then. So it is with filament that is pulled out while a load asks whether
  filament came out. A `PAUSE` without a print is no print here.
- **A filament change of the print (`M600`) that is not finished leaves the tool empty.** From its
  unload on, `save_variables` has no material for the tool, so a restart of Klipper finds it empty.
  The tool is noted as out before the old filament is rammed and pulled back, not after: that pull
  can bring the end of a spool that ran out back to its sensor, which must not count as filament that
  somebody pushed in (`changes` stays as it is, so the spool is still charged if the print is canceled
  at the prompt), and an unload that stops halfway, or a restart of Klipper during it, is a change
  that is not finished too.
  `printer.filaments` still says what the tool had while the prompt waits, with `out` true for the
  tool, and the material counts again once the new filament is fed. If the print ends first (a
  cancel, also one of its host), the tool is empty at once.
- G-code takes `#` and `;` for a comment: a colour goes without its `#` (or quoted), and a name
  in quotes when it has spaces. A name loses `"`, `'`, `\`, `;`, `%` and control characters (they
  cannot be kept in `save_variables`) and is cut at 80 characters; an id is letters, digits, `-`
  and `_`, up to 64. It is kept across a restart (`fil_spool<n>` in `save_variables`).
  `QUERY_FILAMENT` and `LIST_FILAMENTS` say it.

### Dock calibration

A dock can only be used once its position has been measured (or entered as `dock<n>_position`).
The measurement lets the dock position the head, as Prusa's wizard does:

1. `INDX_DOCK_CALIBRATE DOCK=<n>` parks the tool if there is one, opens the lock, moves in front
   of where dock *n* is expected and turns the X and Y motors off.
2. Push the head into the dock by hand until it stops. Until `INDX_DOCK_ACCEPT` or
   `INDX_DOCK_ABORT`, nothing else homes the head: a `G28`, the commands that home without it
   (`COREXY_HOME`, `COREXY_HOME_CALIBRATE`, `COREXY_HOME_MEASURE`, and those of `[precise_home]`
   and `[mscnt_home]`), the screen's commands, a print from the virtual SD card and a delayed
   print (`PRINT_AFTER`) are refused, and a print that a host streams stops at its first home.
   Klipper's low-level commands check nothing: don't use `FORCE_MOVE`, `STEPPER_BUZZ`,
   `SET_STEPPER_ENABLE` or `SET_KINEMATIC_POSITION` with a hand on the head. (If the X or Y motor
   was turned on, `INDX_DOCK_ACCEPT` measures nothing: it turns them off again and asks for the
   head to be pushed in once more.)
3. `INDX_DOCK_ACCEPT` backs off by `calibration_backoff`, pushes `calibration_push` into the dock
   at `calibration_current` and expects the motors to stall there (the Y end stop of the
   configuration, i.e. sensorless homing). It then retreats, finds out where the head is and
   counts the motor steps between the two places. `calibration_y_correction` is added to the
   result.
4. A dock that is further than `dock_tolerance` from where it is expected is refused. Otherwise
   the position is used from now on, and `SAVE_CONFIG` keeps it.

**A calibration that is given up leaves the head where it was pushed.** The tool changer notes the
dock before it turns the motors off (`printer.indx_toolchanger.head_in_dock`, in its state file),
and the note stays over `INDX_DOCK_ABORT`, an error on the way out, a shutdown and a restart. While
it is there the same is refused as with a hand on the head: homes, tools, a file or a delayed print
that is to start. Push the head out of the docks, to the middle of the bed, and say so with
`INDX_DOCK_ASIDE` (or "Head out of dock" in the menu of the screen, under the docks; the guided
calibration asks by itself). A dock that was measured, or in which the head met no stop, clears the
note: the motors have taken the head out.

**A tool change that is cut short in the last dock leaves the same note** (an emergency stop, a
shutdown, the power, an error while the head is in there). Behind that dock stands the front wall of
the waste bin, and a home goes back first: with a nozzle in the head it would run into that wall. So
nothing homes after such a stop until the head was pushed straight out of the dock and to the
middle of the bed, and `INDX_DOCK_ASIDE` was sent. The note is part of what the tool changer writes
down when a pick or a park begins, and gone with what it writes when that has ended: a tool change
writes to the card as often as before (twice for the park, twice for the pick). Only a nozzle that
is parked by its number (`INDX_PARK_NOZZLE`) in the last dock is written down once more, before the
head goes in. The other docks (all that are not in `home_clearance_docks`) need no note: a home
leaves them by the back.

`INDX_DOCK_ACCEPT`, `INDX_DOCK_ABORT` and `INDX_DOCK_ASIDE` take `DOCK=<n>`, for the button of a
screen: they are refused when it is another dock that waits. `INDX_DOCK_ACCEPT` and
`INDX_DOCK_ASIDE` are also refused when a motor of X or Y was on, as nobody can have pushed the head
then: the motors go off, and the same question waits again.

**The steps from the dock only say where it is if none are lost on the way**, and a home
against the frame loses some: whole cycles of a motor that the other one pushes back while both
stand at a stop. On a first printer that was 16 cycles of one motor in a `G28` (5 mm of its
belt), every time, and none of the other: a dock that was measured twice came out at the same
place to 0.1 mm, 2.4 mm in X and 1.1 mm in Y from where Prusa's firmware expects it, and no
pick from it worked - the head met the nozzle 2 to 3 mm short and to one side. Prusa's wizard
measures the same way, with a home that is faster and whose stall detection is set per printer.
So with a calibrated [`[corexy_home_refine]`](#precise-homing) there is no home: the head goes
to the origin point of precise homing with the dock taken to be where it is expected, and the
measurement there, which loses no steps, makes that precise
(`COREXY_HOME COARSE=0 SEARCH=1`). It takes a dock that is up to `max_stop_offset` from where
it is expected. Without precise homing the head homes as before, and the docks are only as good
as that home.

**Tighten the silver screws of the docks before measuring, and loosen each by exactly one turn
afterwards**, as Prusa's wizard asks. A loose dock gives way sideways when the head is pushed in,
and the measurement records wherever it came to rest: on a first printer five loose docks read
+1, 0, +1, 0 and -1 mm from the expected X, while a tight dock repeated to 0.15 mm.

After a measurement at the last dock the head steps aside before it homes or reports a failed
measurement, as homing from in front of that dock runs into what is behind it.

### What to keep in mind

- Do not home X or Y with the head inside the dock area. Homing X moves sideways first. The tool
  changer backs out of a dock before it homes; a `G28` from anywhere else does not.
- Do not home with the head in front of the last dock either: a home goes back first, and what
  is beside and behind that dock is in the way. A tool change that would leave the head there
  (the last tool parked, or picked with nowhere to go back to) ends 40 mm to the side of it,
  so that the home after a restart or after the motors were off starts from a safe place.
  Prusa's firmware steps aside there before a home that it starts itself.
- An error in the middle of a change leaves the head where it was. The next command checks the
  nozzle sensor again before it does anything.
- The sequences rely on X/Y not having lost steps since homing. Nothing verifies the position in
  front of a dock.
- The check that a dock is free is a controlled collision of two nozzles, and only as gentle as
  the stall detection is quick. It is not made before an ordinary tool change — there the file
  says which dock is free. It needs a calibrated dock (Prusa's firmware also does it at the
  expected position of a dock that is not calibrated), and it trusts the move: a stall that is
  not detected reads as a free dock.

## Precise homing

`[corexy_home_refine]` follows the precise homing of Prusa's firmware (`homing_corexy.cpp`). A
printer that homes against its frame notes the stall of its motors a little earlier or later
each time, and its position is off by that much until the next home. A tool changer needs better
than that: on a first printer the head stood about 1 mm beside a docked nozzle after a home that
had started close to the frame, and did not pick it up.

> ⚠ This has run on one printer: two calibrations and some forty homes (see
> [Not yet verified on hardware](#not-yet-verified-on-hardware)). It runs one motor into the frame
> while the other one holds, on purpose and many times over, and it trusts the stall detection
> to stop each of those moves. Read [What to keep in mind](#what-to-keep-in-mind-1) first.

The fork has two older modules for the same end, `[mscnt_home]` and `[precise_home]`. They work
on one axis at a time: a home counts when a second one from a set distance travels that
distance, and the position is then moved to a calibrated phase of that axis's motor (the way of
Prusa's firmware on printers that are not CoreXY, `homing_cart.cpp`). They have run on a Core
One, and the comments in `mscnt_home.py` say what stays open there: a home that lands half a
cycle from the calibrated phase can not be told which way it is off, and is left as it is.
`[corexy_home_refine]` is the method that Prusa's firmware uses on the Core One itself, which
counts whole cycles from two stops. Use one or the other.

### How it works

A stepper motor that stands on a given phase of its electrical cycle (four full steps) can only
be at places that are a whole cycle apart: 0.3 mm of belt on a Core One. The frame does not
move, so those places do not either, and a coarse home is good enough to tell which of them the
head is on.

1. **Coarse home.** Each axis homes as Klipper does, twice: the second time from `retract_dist`,
   so that the stall is always noted after the same run-up. The axis that homes first (Y, which
   takes the head away from the docks) homes once before the other one and again, twice, after
   it: the home of one axis moves the other (see below). The head then goes to the *origin
   point*, `origin_offset` from both stops.
2. **Phase.** Both motors go to a set phase (MSCNT 896 of a TMC driver, which is a full step with
   the same current in both coils), each away from its stop.
3. **Measure.** One motor alone runs the head into the frame, once each way, while the other one
   holds. That moves the head diagonally: into one stop, and back into the other. Each pair of
   distances is taken at least three times, until two in a row agree to half a cycle (and a
   step); the first one is not used. A stall before the expected place is tried again (`measure_retries`). The
   stops are expected where the calibration found them, give or take `max_error`.
4. **Count.** The two distances give the place of the origin point between the stops, in cycles
   of each motor. Their fractions are the same on every home, as the frame and the motors are the
   same: the calibration has measured them. Without the fractions whole numbers are left — which
   of its places each motor is on.
5. **Check.** The same is measured at a second point, one cycle of one motor and three of the
   other away. If the two points do not give the same numbers, the axes are homed again
   (`retries`). They are also homed again if both points are close to the middle between two
   places (`unstable_retries`): the wrong one of them may have been taken, which is a cycle of
   the motor off (0.16 mm in X and in Y on the Core One).
6. **Position.** X and Y are set from the result, to the microstep. The position counts from
   where the one motor stalls, which is not quite where two motors stall in a coarse home: X and
   Y differ by a constant from what `G28` alone gives. Measure the docks (and anything else that
   was measured) again after turning this on. For the same reason the origin point of a precise
   home is not quite the one of a coarse home: a home that is made precise once more
   (`COARSE=0`) expects the stops `origin_offset` away there, and not where the calibration
   found them from a coarse home.

**The home of one axis moves the other.** When an axis homes, Klipper looks at the stall of one
motor only (`stepper_x` for X, `stepper_y` for Y), and until that is noted the two motors can
move the head along the stop that it stands at. On a first printer, homing Y and then X, one
motor met the left stop 4.7 to 6.2 mm from the origin point (5 mm from where both motors had
stalled) and the back one anywhere from under 2.1 to 5.5 mm, over 24 homes: the home of X had
moved the head towards the back by up to 3.4 mm, a different amount each time. Homing X and
then Y, the back stop was at 4.4 to 4.6 mm and the left one at 5.1 to 5.9 mm (4 homes). The
axis that homes last is the one that can be trusted, so the first one homes again
(`home_first_again`): with that the back stop was at 4.4 to 4.6 mm and the left one at 5.2 to
6.3 mm over ten homes.

The **calibration** (`COREXY_HOME_CALIBRATE`) first looks for the stops, as one motor does not
find them quite where two do (by some tenths of a millimeter on that printer, see above), and
as it has nothing else to go by. So the first measurement of a calibration takes a stop
anywhere within `max_stop_offset` of `origin_offset`, and everything after it expects the
stops where that found them. It then measures five points around the origin point, pass after pass, until each
is known to half a cycle with 95% confidence (two to ten passes), and takes the fraction that
fits all of them best. A point that moves by a cycle between passes, or points that are not on
one grid, fail it. `SAVE_CONFIG` keeps the result, which holds the distances to the stops as
well.

A coarse home does not land in one place (see above: the left stop at 5.2 to 6.3 mm over ten
homes), and a home is only made precise if it lands within `max_error` of where the
calibration expects the stops. So the calibration does not take its own home for all of
them: it homes `calibration_homes` times (five), looks which grid point each home landed on,
and counts from the grid point that most of them are around - next to the median at each
stop, so that one home that landed far off counts for one. That is the same grid, so no
position changes with it. It then says how far the furthest of its homes landed from that
point at each stop, and if that is more than 0.7 of `max_error`, what to set `max_error` to.
`max_error` is 1.5 mm by default: on the first printer the five homes of a calibration, and
nine homes after it, landed up to 0.95 mm from that point. What a home ends with does not
depend on it - the position comes from the measured stops - only how far from the expected
place a stop is still taken for one.
(On the first printer a calibration of one home took a home that had landed 1.2 mm from the
others at the left stop. The homes after it were at the edge of `max_error`, and one in three
failed with "a stop is further than expected" - or, before the input shaper was switched off
for the measurements, with "stepper_y moved during a measurement", which is the same stop
found while the measuring move slows down. A home that fails that way now names the
calibration, and the log has what each of its measuring moves read.)

The phase comes from the TMC driver of each motor (the same reading that `[endstop_phase]`
uses). A motor without a TMC section is taken to have started on phase zero with the
micro-controller.

### Configuration

```ini
[corexy_home_refine]
#home_y_first: True         # the order of the coarse home
#home_first_again: True     # the first axis homes again after the second,
#                           # which moves it
#retract_dist: 30           # where each axis homes from the second time (0: once)
#settle_time: 1.0           # wait before each coarse homing move
#speed: 50                  # moves between the measurements
#accel:                     # the acceleration of a home and its measurements
#                           # (default: the one the printer has just then)
#safe_start: False          # a head with a nozzle starts its home with a step
#                           # to the side that the load cell ends (see "A start
#                           # from anywhere" below; needs [load_cell_touch])
#safe_start_touch: 12       # that step (mm)
#safe_start_touch_speed: 20
#safe_start_current: 0.35   # the motor current of it, and of the feeling (A)
#safe_start_feel: False     # also feel the way with the motors:
#safe_start_speed:          #   default: the homing_speed of the first axis
#safe_start_backoff: 3      #   back from what stopped the head (mm)
#safe_start_sidestep: 40    #   towards the stop of the second axis (mm)
#origin_offset: 5           # the origin point, from both stops
#measure_speed:             # of the motor that measures (the head moves
#                           # at 0.7 times that); default: its homing_speed
#max_error: 1.5             # how far a coarse home may be from the one of
#                           # the calibration (mm at a stop)
#calibration_homes: 5       # how many homes a calibration looks at, to
#                           # count from where most of them land
#max_stop_offset: 3.0       # how far from origin_offset one motor may find
#                           # a stop (looked for by the calibration)
#measure_retries: 10
#retries: 6
#unstable_retries: 2        # homes that are made again because they are close to
#                           # the middle between two places (0: only report it)
#check_stops: True          # refuse a home while a stop reads as met with the
#                           # head at rest (see "A start from anywhere")
#measure_start_gcode:       # run before and after the measurements, for
#measure_end_gcode:         # motor currents and stall sensitivity
#calibrated_origin: a, b    # written by SAVE_CONFIG after a calibration

[homing_override]
axes: xy
gcode:
    COREXY_HOME
    {% if 'Z' in params or not ('X' in params or 'Y' in params) %}
        G28 Z
    {% endif %}
```

`stepper_x` and `stepper_y` need the same steps, and end stops that note a stall
(`tmc2130_stepper_x:virtual_endstop`). The motor that measures is the one that reaches both
home stops when it turns alone: `stepper_x` on a printer that homes X to the low and Y to the
high end. Its own stall line stops each measuring move.

The measuring moves are homing moves of one motor, so what the config does around homing
(`[homing_override]`, macros) does not happen around them. `measure_start_gcode` and
`measure_end_gcode` are the place for it — Prusa's firmware measures with more current on the
holding motor and its own stall sensitivity:

```ini
measure_start_gcode:
    SET_TMC_CURRENT STEPPER=stepper_y CURRENT=...
measure_end_gcode:
    SET_TMC_CURRENT STEPPER=stepper_y CURRENT=...
```

`origin_offset` has to leave room for the motor to reach `measure_speed` before the nearest
stop of the nearest point; the command says so if it does not.

### A start from anywhere

A home goes straight to the stop of its first axis from wherever the head is, at the full
current of the motors. On a Core One with INDX that is wrong from one place. The waste bin
beside the bed has, as high as a nozzle, a front wall and - from its front corner back - 60 mm
of a wall towards the bed: an L. A head with a nozzle that stands in front of the bin (where
the tool offset sensor and the last dock are) runs into the front wall on its way back. One
that stands inside the bin has its way back free and the other wall beside it. A head without
a nozzle passes over both. Klipper can not know where the head is: the motors were off, and
the head may have been pushed anywhere. Prusa's firmware homes straight back as well; what
keeps it out of the wall is that a print ends with its tool parked.

With `safe_start: True` a head with a nozzle starts its home with **a step to the side that
the load cell ends** (`[load_cell_touch]`): `safe_start_touch` (12 mm) towards the stop of the
second axis (left), at `safe_start_touch_speed` and `safe_start_current`. A nozzle that meets
something stops the head at about a tenth of a kilogram.

| The head starts | The step | The home then goes back |
|---|---|---|
| in front of the bin, or in line with its wall | 12 mm, nothing met | beside the bin, over the bed |
| inside the bin, in the lane of the cleaner | the wall ends it, or the silicone notch at the purge position does at once; the head goes back to where the step began | in that lane, which is the way of the cleaner out of the bin |
| anywhere else | 12 mm, or less at the left stop | from 12 mm to the left of where it was |
| with no nozzle in the head | none: there is nothing to feel with, and nothing that the bin could meet | from where it is |

- **The step is as long as the lane in front of the bin is wide**, from the outer face of the
  wall to the end of X: on the first printer the nozzle meets that face at X252.4 and X ends at
  262. A bin that is somewhere else wants another `safe_start_touch`.
- **Inside the bin only the lane of the cleaner is free.** At the purge position the nozzle
  stands in a V notch of silicone, which the filament is purged into so that it forms a ball
  (the owner of the first printer; Prusa's sources call the lane that of the "V-groove"). Its
  side towards the wall is a quarter of a millimetre from a nozzle that is in the lane
  (touches on that printer: 8 mm long, nothing within reach on the other side). So the head
  goes back to where its step began and not just off what it met: a nozzle that was in the
  lane - where a purge, a wipe or a cleaning that was cut short leaves it - is in it again. **Not covered: a nozzle that somebody put between the lane and the wall by
  hand**, in front of that notch. The step can not tell the wall from the notch, the home goes
  back from there as it would without the step, and into the notch.
- **A head in a dock** is not helped by this: the step is ended by the load cell or by motors
  that give at `safe_start_current`, and the home leaves the dock by the back as it always did.
  Behind the last dock that way ends at the front wall of the bin. A tool change that was cut
  short in there is on record, and no home begins until the head is
  [out of the dock](#dock-calibration); in front of that dock the step is enough. **Not
  covered: a head with a nozzle that somebody pushed into the last dock by hand**, with no
  calibration of it under way.
- `COREXY_HOME SAFE_START=0` leaves the step out, `SAFE_START=1` makes it where the config does
  not. The homes that a failed measurement repeats start from the origin point and do without.
- **Without a `[load_cell_touch]` (or with `safe_start_touch: 0`) there is no step, and no home
  that claims to have made it**: `safe_start: True` is refused when klippy starts, and
  `COREXY_HOME SAFE_START=1` moves nothing - unless the motors feel the way, see below.
- **A step that can not be made ends the home** (a load cell that is not calibrated, a sensor
  that reports an error): X and Y stay unhomed, and the message says that `SAFE_START=0` homes
  without it. Only a head that says it has no nozzle goes without the step.

**Feeling the way with the motors** (`safe_start_feel: True`, or `FEEL=1` on the command) is
for what no nozzle feels. After the step, at `safe_start_current` (0.35 A, what the dock
calibration stalls a head with): towards the stop of the first axis until a motor stalls,
`safe_start_backoff` back from that, and `safe_start_sidestep` towards the stop of the second
axis or until something ends it (a motor that stalls, or the load cell where there is a
nozzle). Then the home. A stall at that current is still a push of some kilograms, a move that
stalls early does no harm (the step to the side follows, and then the home), and it costs one
way back at homing speed before every home. Nothing on a Core One with INDX is known to need
it: at the back right, where Prusa's dock calibration steps aside "to avoid hardware collision
with motor during homing", an empty head of the first printer ran to the stop like anywhere
else.

**A stop that reads as met while the head stands still** makes every homing move end where it
starts. The home is then no home, and the moves between its parts - and those of the homes
that a failed measurement asks for - walk the head a step further each time, at the full
current of the motors, until something is in the way. `COREXY_HOME` looks at both stops before
it moves anything and refuses to home if one reads as met (`check_stops`, on by default; a
printer whose stops read as met at rest for a good reason turns it off). On a Core One the
stall outputs of the X and Y drivers read as met until they are set to push and pull: with
`driver_DIAG1_PUSHPULL: 1` in `[tmc2130 stepper_x]` and `[tmc2130 stepper_y]` they are from
the start. (A `SET_TMC_FIELD ... FIELD=diag1_pushpull` in a `[delayed_gcode]` sets them a
second after the start of Klipper, and not at all while a command runs. On the first printer
a home that was asked for within that second, on 2026-12-13, took the head from the middle of
the bed into the docks in four tries, 40 mm forward and 35 mm to the right each.)

`printer.corexy_home_refine` has `safe_starts` and `last_safe_start`: `touch` (whether
something was met, and after how many mm) and, with the feeling, `x` and `y` (whether a motor
stalled or the load cell ended the move, and after how many mm).

In the simulation: `test_safe_start` of `run_touch_test.py` (the step: a home from in front of
the bin goes through its front wall without it and beside the bin with it; from inside the
bin the wall ends the step; an empty head) and of `run_homing_test.py` (the feeling, with the
walls of the bin as stops of the simulated head: from the middle of the bed, in front of the
bin with and without a nozzle, the last dock, inside the bin, the left edge). The simulated
bin has its front wall 40 mm further forward than the first printer's (Y57 for Y97.5): there
are two bins, and Prusa's firmware knows both (`nozzle_cleaner.hpp`: the extended one is the
shorter, 40 mm closer to the blocks of the cleaner). The simulated printer has the standard
bin, the first printer the extended one.

On the first printer (2026-12-13, bed down, X and Y only):

- **The bin, by touches with a nozzle** (`LOAD_CELL_TOUCH`, 80 g): the front wall is met at
  Y97.5 (at X254.3; at 3, 10, 20 and 50 mm/s within 0.3 mm of each other - the load cell
  stops a head at homing speed), the wall towards the bed from the bed's side at X252.4 (at
  Y100, 110 and 130; nothing at Y95 or in front of it) and from inside at X257.2.
- **The step**: from the middle of the bed 12 mm, nothing met; from X254.3 Y20, in line with
  the wall, 12 mm with nothing met and then 186.5 mm back to the stop without a touch; from
  inside the bin (X258.5 Y120) the wall after 1.3 mm. All with the feeling after it.
- **The step and the home right after it (2026-12-14, tool 0, cold):** from X254.3 Y20 12 mm
  with nothing met, from the purge position inside the bin (reached by `eject_blob`) a contact
  after 0.33 mm; both homes precise at the first try. `safe_start: True` has been in that
  printer's configuration since. What ended the second step so early is the part beside the
  purge position: from the lane the nozzle meets it 0.24 to 0.75 mm to the left over 8 mm
  (most closely 3 mm behind the purge position), nothing within 1.1 mm to the right, and the
  wall 3.45 mm to the left in front of it. A guarded move back along the wall, 1 mm off it -
  the way of the home as it was then - ran into that part. The head going back to where the
  step began has run in the simulation only, as has the rest before a touch is made again.
- **The feeling, with an empty head**: six homes, from where the last print had left the head,
  the middle of the bed, the left edge, the front, the back right and X260 Y163. Each stalled
  where the frame is (to half a millimetre; none early over up to 201 mm), and each home that
  followed was precise at its first try.

### Commands

- `COREXY_HOME [REFINE=0] [COARSE=0 [SEARCH=1]]` — home X and Y, coarsely and then precisely.
  Without a calibration it homes coarsely and says so. `REFINE=0` leaves it at the coarse home.
  `COARSE=0` makes the home that there is precise, without homing again (and without a second
  try); a nozzle in the waste bin leaves it by the cleaner's way out first. With `SEARCH=1`
  the position may be off by up to `max_stop_offset`, as one that did
  not come from a home is: the stops are looked for as at the start of a calibration. No
  motor runs into the frame together with the other one then, so no step is lost - which is
  what the dock calibration needs.
- `COREXY_HOME_CALIBRATE [HOMES=5]` — home, find the stops, measure the fractions and home
  precisely with them; then home `HOMES` times in all and count from where most of those homes
  landed. It says where one motor found the stops and how far apart the homes landed.
  `SAVE_CONFIG` afterwards.
- `COREXY_HOME_MEASURE [SAMPLES=5] [HOME=0]` — home coarsely (unless `HOME=0`) and report the
  steps to each stop, `SAMPLES` times, how far apart they are in cycles and how far that is
  from the origin point. It changes nothing: this is the command to tune stall detection for
  one motor with. With `HOME=0` it measures from where the head is, which should be where a
  home left it. Two coarse homes give numbers that differ by whole cycles of the motors (as
  each home ends on another of their places); from one home they should be the same.

The status (`corexy_home_refine`) has `calibrated`, `origin`, `refined`, `unstable`, `grid` (the
whole numbers of the last home, relative to the calibration), `homes` and `failures`.

### Where it differs from Prusa's firmware

- The position is set from the distances to the stops. Prusa's firmware takes the place that the
  coarse home of the calibration had for the origin point.
- Prusa's firmware keeps a history of homes that were close to the middle between two places
  and calibrates again by itself when most of them were. Here such a home is made again
  (`unstable_retries`) and reported if it stays that way (`unstable`), and the calibration is a
  command.
- Prusa's firmware calibrates the stall sensitivity of the measuring moves per printer and
  raises the motor current when that fails. Here both are what the config sets.
- A new calibration is not compared with the one before it.
- Prusa's firmware expects one motor to find the stops `origin_offset` away, as two do, give or
  take what a coarse home may be off (and, for a long gantry that gives, a few cycles more on
  the far side). Here the calibration finds them, and a home expects them there.

### What to keep in mind

- **Stall detection has to work for one motor at `measure_speed`.** A stall that is not noted
  ends with the motor pushing the head into the frame for the rest of the move: at most
  `max_error` and one and a half cycles further than the stop was expected, plus the distance
  that the motor needs to get to speed. Where the stops have yet to be found (the first
  measurement of a calibration, and `COREXY_HOME_MEASURE` without one) that is
  `max_stop_offset` in place of `max_error`; at the other points of a calibration it is the
  one and a half cycles alone. Run `COREXY_HOME_MEASURE` with a hand on the reset button
  before anything else, and look at how far apart its numbers are: they have to stay within
  half a cycle.
- A driver looks for a stall once per full step, so the numbers of one direction come in
  steps of a quarter of a cycle. On the first printer they were spread over three such steps:
  0, 16, 17, 32 and 33 of 64 steps apart. Two measurements that are 33 steps apart count as
  agreeing for that reason. A sensitivity that leaves them closer together is the better one.
- **Give the home an acceleration of its own (`accel`) once the printer prints faster than it
  was calibrated.** A home and its measurements run at the acceleration that the printer has
  at that moment: the `max_accel` of the configuration, or what the last `M204` of a print
  left. A stall is felt differently at another acceleration, and the calibration was made at
  one. With `accel` every home, calibration and measurement runs at that value (or at the
  printer's, if that is lower) and puts back what it found, also when it ends with an error.
  Prusa's firmware homes a Core One at 1250 mm/s². The first printer was calibrated at 500 and
  homes at 500, with `max_accel: 7000` for its prints.
- **A velocity limit does not slow a home down.** The drivers report a stall only above a speed
  (`coolstep_threshold`, 33 mm/s here), so at `SET_VELOCITY_LIMIT VELOCITY=30` the motors would
  push on at the stops. A home, a calibration and a measurement run with at least the
  `max_velocity` of the configuration and put back what was set, also after an error; the check
  that a dock is free and the push into a dock that is calibrated do the same for their own speed.
- A stall is only noted at speed. A stop that one motor meets before it is at `measure_speed`
  can not be measured (the command says so): take a larger `origin_offset` then.
- One motor moves the head less than two do, and it moves it alone: the stall sensitivity that
  suits a coarse home is a start, not more. `measure_speed` is the speed of the belt, so stall
  detection that only works above a speed sees the same speed as in a coarse home.
- The measurements take X and Y out of their range on purpose (the position is shifted to the
  middle of the range meanwhile, and back). A command that fails in the middle leaves the
  position as the coarse home had it.
- The whole numbers only mean something as long as the belts have not skipped a tooth and the
  motors or drivers were not changed: calibrate again after work on either.
- Precise is not the same as true: the position repeats to the microstep, but where the stops
  are is still what `position_endstop` says.

## Z homing and bed leveling

> On the first printer (2026-12-11): Z homes with the nozzle, cold and at 120 °C, a mesh was
> probed cold over the whole sheet and at 170 °C around a print, the heights of two nozzles were
> measured, and "Home all" with an empty head picks tool 0 - all with the home below, at
> `homing_speed: 2` and `second_homing_speed: 1.2`, with `counts_per_gram: 78.125`,
> `trigger_force: 125`, `sensor_orientation: inverted` and `force_safety_limit_from_tare: True`
> in `[load_cell_probe]`. Read [What to keep in mind](#what-to-keep-in-mind-2) before the first
> home of another printer.
>
> Since 2026-12-19 the first approach of a home is at 8 mm/s (`homing_speed: 8`): from 100 mm
> below the nozzle the 2 mm/s of the bring-up took 50 seconds, and looked like a home that had
> stopped. Measured on the first printer with `PROBE PROBE_SPEED=`, two touches at each speed,
> cold, tool 4, at X10 Y10: 140 to 170 g over rest at 1.2 and 2 mm/s, 205 to 225 g at 4, 270
> to 315 g at 6, 355 g at 8, 350 g at 10, and 400 and 600 g at 12 (the limit is 2000 g). The
> touch that sets Z is the second one, at 1.2 mm/s as before: after three homes from 100, 60
> and 10 mm the sheet was found within 0.005 mm of Z 0.

The nozzle is the probe: the load cell of the head feels it touch the bed. Homing Z and a bed
mesh are Klipper's own (`[load_cell_probe]`, `endstop_pin: probe:z_virtual_endstop`,
`[bed_mesh]`); what the port has for them is the load cell of the head as the sensor, the
[offset of the tool in the head](#tool-changing) as the offset of the probe, and this:

- **Nothing is probed with an empty head.** A head without a nozzle has nothing to feel the bed
  with, and a bed that homes would go on up into the head. A probing move (`G28 Z`, `PROBE`,
  `BED_MESH_CALIBRATE`, the Z of the tool offset calibration) ends with an error before anything
  moves while the head reports that it holds no nozzle. Prusa's firmware picks a tool before it
  homes Z; the home below does the same, and for a `PROBE` by hand a tool has to be picked
  first.
- **A probe that triggers before the bed has moved is made again after a rest.** See
  [A load cell that is not at rest](#a-load-cell-that-is-not-at-rest).

### A home that is safe to start

What a home does is the `[homing_override]` of the printer configuration. With a nozzle that is
the probe it has to do more than home three axes:

```ini
[stepper_z]
endstop_pin: probe:z_virtual_endstop
position_min: -5            # how far a probe may go below where Z homed
homing_speed: 8             # the first approach
second_homing_speed: 1.2    # the touch that sets Z
homing_retract_dist: 2

[homing_override]
axes: xyz
gcode:
    {% set z_homed = 'z' in printer.toolhead.homed_axes %}
    {% set z_asked = 'Z' in params or not ('X' in params or 'Y' in params) %}
    G90
    {% if not z_homed %}
    SET_KINEMATIC_POSITION Z=0 SET_HOMED=z
    G1 Z3 F600
    {% elif printer.toolhead.position.z < 3 %}
    G1 Z3 F600
    {% endif %}
    {% set pos = printer.toolhead.position %}
    {% set xy_stay = 'Z' in params and 'X' not in params and 'Y' not in params
                     and 'x' in printer.toolhead.homed_axes and 'y' in printer.toolhead.homed_axes
                     and printer.indx_toolchanger.out_of_docks and (pos.x < 240 or pos.y < 30) %}
    {% if not xy_stay %}
    COREXY_HOME
    {% endif %}
    {% if z_asked %}
    {% if printer.indx_toolchanger.tool < 0 and printer.indx_head.nozzle_present != 'present' %}
    {% if not z_homed %}
    SET_KINEMATIC_POSITION SET_HOMED=z CLEAR_HOMED=z
    {% endif %}
    INDX_PICK_TOOL TOOL=0 S=1 L=0 D=0
    SET_KINEMATIC_POSITION SET_HOMED=z CLEAR_HOMED=z
    SET_KINEMATIC_POSITION Z=3 SET_HOMED=z
    {% endif %}
    G1 X10 Y10 F12000
    {% if xy_stay %}
    G4 P5000
    {% endif %}
    G28 Z
    G1 Z3 F600
    {% elif not z_homed %}
    SET_KINEMATIC_POSITION SET_HOMED=z CLEAR_HOMED=z
    {% endif %}
```

- **Z gets out of the way first.** A nozzle that stands on the bed (after a print, or because
  the printer was switched off like that) would be dragged over it by the home of X and Y, and
  a load cell that is tared with the nozzle on the bed feels nothing when the bed goes on up.
  Z is not known then, so it is taken for homed for as long as it is raised, and is not homed
  afterwards unless this home made it so. (`[safe_z_home]` does the same with its `z_hop`, but
  can not be had together with a `[homing_override]`; `SET_KINEMATIC_POSITION` needs
  `[force_move]` with `enable_force_move`.)
- **`axes: xyz`**, so that a `G28 Z` alone goes this way as well, and not straight down from
  wherever the head is.
- **A `G28 Z` leaves X and Y as they are if they are homed.** The start g-code of a print homes
  X and Y, picks the first tool and homes Z. To home all three again there is a second home
  right in front of dock 0: with `safe_start` its step to the side ended at the left stop, a
  knock at the start of every print, and on 2026-12-15 the load cell, which drifts after a
  pickup, ended a print there before it began. So the head goes on to where Z homes, and rests
  for five seconds before the probe. Not from where that way is not free, in a dock or beside
  and in the waste bin: there all is homed. Where the docks end is what the tool changer says
  (`out_of_docks` of its status), by the places that the docks were calibrated at: a pick ends
  `safe_y_offset` (28.6 mm) in front of its dock, wherever that is. The line is the front of
  the dock with the smallest Y, for the whole row: the head does not stay in front of the dock
  that it left - after the last one it steps aside, to in front of the dock beside it, and a
  screen jogs it along the row - and no two docks are calibrated at just the same Y. A fixed
  line at Y-1 stood there before, and a dock that was calibrated 0.6 mm or more in front of
  its expected place had every print home X and Y a second time.
- **An empty head picks tool 0 for the home of Z**, once X and Y are homed, as Prusa's firmware
  picks a tool before it homes Z. A print ends with its tool parked, so this is how "Home all"
  finds the printer afterwards. The made-up Z is taken back before the tool change, which then
  does not move Z (`L=0 D=0`); a tool change that fails leaves X and Y homed and Z not. It is
  the tool of the printer that is picked (`INDX_PICK_TOOL`), whatever a print has mapped its
  tools to: `T0` would go by that mapping. Once the tool is picked Z is made up again for the
  way to where it homes: the mesh of the last print may still be there, and a move through a
  mesh is a move of Z. A home that ends in between, with an error or a stop, leaves Z not homed,
  also when it was homed before. A head that holds a nozzle homes with it, and `G28 X Y` picks
  nothing. A pick that takes a second try homes X and Y between the two, as every pick does:
  inside this script that is `COREXY_HOME` once more, safe to start and precise. (A `G28` that
  a script of `[homing_override]` sends is Klipper's own plain home, each axis once, and the
  tool changer asked for that one there.)
- **Z homes where there is a bed**: X10 Y10 is the `Z_SAFE_HOMING` point of Prusa's firmware
  for a Core One with INDX. In front of the bed are the docks, to its right the tool offset
  sensor and the waste bin.
- **The moves of the script are in machine X and Y.** While it runs, `G92` and the X and Y of
  `SET_GCODE_OFFSET` do not apply (`homing_override.py`, `gcode_move.py`), so X10 Y10 is the
  machine's X10 Y10 even after `SET_GCODE_OFFSET Y=-30`, which would otherwise put it in the
  docks. The Z of `SET_GCODE_OFFSET` still applies to the moves of Z. Afterwards the offset is
  back as it was, and a `G92` is back on the axes that were not homed. `SCREEN_HOME` then moves
  to the middle of the bed in machine X and Y as well.

### A load cell that is not at rest

The load cell drifts for some seconds after a nozzle was picked. If its reading changes by more
than `trigger_force` between the tare and the first step of Z, faster than the drift filter takes
out, the probe triggers before anything has moved: "Probe triggered prior to movement". On the
first printer that ended a print at its `G28 Z` on 2026-12-23, six seconds after the pickup and
with the nozzle on its way from 26 to 120 °C, in spite of the five seconds of rest in the home
above.

Such a trigger is no contact, so the probe is made again: after a rest of 4 seconds, with a new
tare, from the same place, up to three times. The console says so each time ("The probe triggered
before anything moved, because the load cell is not at rest. Trying again after 4.0s (1 of 3)"). After that
it is the error that it was. This is in the probing move itself, so it holds for both passes of a
home of Z, for `PROBE`, for each point of a mesh, and for the probes of the tool offset
calibration. **Host-side, no reflash. Unit tests only so far.**

```ini
[load_cell_probe]
#no_movement_retries: 3   # 0: an error at once
#no_movement_rest: 4      # seconds before each of them
```

- **Only a trigger before the first step.** If a motor of Z is not at the very step where it
  was, the error stands. So do a reading beyond `force_safety_limit` ("RAW_RANGE") and every
  other error, at once.
- **A nozzle that already presses on the bed** and pushes more and more while nothing moves (it
  gets longer as it heats up) looks the same. The tries that end before a step do not push it
  any further. If the push has settled by the next try, that one goes on like any probe that
  starts from there: until `trigger_force` more than at its tare, and that is taken for the bed.
- A shutdown and a soft abort end the rest.

A trigger may also come later, while the bed is on its way up. On 2026-12-24 a print ended at its
`G28 Z` with "No trigger on probe after full movement": the first pass had triggered after 82 mm,
about 20 seconds after the pickup and with the bed still some 20 mm away from the nozzle, and the
second pass then found nothing on its 9 mm. What moved the load cell was not recorded. The same print, started again,
homed Z at the first try.

So the two passes of a home of Z have to agree. If the second one meets nothing, or something more
than 1 mm from where the first one triggered, Z is homed again from where it is, up to three times,
and the console says so. After that it is an error. Prusa's firmware does the same, up to ten times
and from 0.1 mm on; how far apart good passes are here is in `klippy.log` ("the passes of a home
via probe are ... apart"). A first pass that meets nothing, `RAW_RANGE` and any other error end the
home at once, as before. **Host-side, no reflash. Unit tests only so far.**

```ini
[load_cell_probe]
#home_retries: 3             # 0: an error at once
#home_retry_tolerance: 1.0   # mm between the two passes
```

### The mesh

Prusa's firmware probes seven by seven points of the sheet (250 by 205.5 mm; `GRID_MAJOR_POINTS`)
and fills in the rest:

```ini
[bed_mesh]
mesh_min: 10, 10
mesh_max: 240, 195
probe_count: 7, 7
algorithm: bicubic
horizontal_move_z: 5
```

Its speeds, for a `[load_cell_probe]`: Z homes at 19 mm/s, a probe goes down at 10 mm/s first
and at 1.2 mm/s for the measurement, 5 mm above the bed before the first point and 0.3 mm
between two of them. The first printer homes Z and probes its meshes with Klipper's load cell
probe; `coreone/config/machine-common.cfg` has the values it runs with: `speed: 1.2`,
`lift_speed: 5`, `sample_retract_dist: 2` and `trigger_force: 50`.

### What to keep in mind

- **+Z moves the bed down** on a Core One: a home of Z moves it up, towards the nozzle, and the
  only thing that stops it is the load cell. Try `LOAD_CELL_DIAGNOSTIC` and `LOAD_CELL_TEST_TAP`
  with a nozzle in the head first, then a `PROBE` from a few millimeters with a hand on the
  reset button, before the first `G28 Z`.
- A probe is as good as the nozzle is clean. Prusa's firmware heats the nozzle and wipes it
  before it probes; here `[indx_nozzle_cleaner]` does that for the tool offset calibration
  (`clean_before_measuring`) and nothing does it for a home or a mesh.
- Klipper's load cell probe tares before every probing move. A nozzle that already presses on
  something then reads as free. The home above raises Z first for that; a `PROBE` by hand does
  not.
- **The load cell of the head does not rest at one reading.** On the first printer it rested
  between 10.8 % and 17.2 % of its range within a day - after heating, after a wipe on the
  brush, after the head had been powered up again - and 5750 g from where it had been that
  morning. Klipper refuses a probe ("Trigger analog error: RAW_RANGE") when the reading is more
  than `force_safety_limit` (5000 g at most) from the `reference_tare_counts` of the
  configuration. With `force_safety_limit_from_tare: True` in `[load_cell_probe]` the limit is
  counted from the tare that is taken before each probing move instead, which is what Prusa's
  firmware does (it tares before every probe and clears the offset of the load cell when a
  nozzle is picked). The price: a load cell that has moved towards the end of its range is
  only noticed when the limit no longer fits into that range.
- A probe beside the bed finds nothing and ends at `position_min` with "No trigger on probe".
  Keep `position_min` of Z small: the -5 of the shipped configuration is what the probe of the
  tool offset sensor needs, whose top is below that of the sheet.
- Not ported: the detection of a missing sheet (Prusa's firmware probes at X0 Y0 for it), the
  check that the bed is not further out of level than 2 mm (`MBL_Z_DIFF_CALIB_WARNING_THRESHOLD`,
  after which it offers to align Z), and the bottom of Z, which Prusa's firmware finds with the
  stall detection of the Z driver.

### A touch from the side

`[load_cell_touch]` is a move that the load cell ends in another direction than down: along X or
along Y, slowly, until the nozzle meets something sideways. Prusa's firmware finds the wall of
the nozzle cleaner that way (`indx_nozzle_cleaner_calibration.cpp`); here it is the move alone,
for what will build on it (where the cleaner is, and a home that is safe wherever the head
starts). **Host-side, no reflash. In use on the first printer since 2026-12-12.**

```ini
[load_cell_touch]
#trigger_force: 80      # grams (a probe of the bed takes less: this is not set off by the
                        # start of the move)
#speed: 3               # mm/s
#retreat_speed: 10
#accel: 500             # mm/s^2 at most during a touch
#settle_time: 0.5       # seconds at rest before the load cell is zeroed
#retries: 3             # times that a touch is made again that triggered before the head
                        # had moved (the load cell was not at rest), and
#retry_rest: 4          # seconds at rest before that
#samples: 5             # touches of a measurement
#max_spread: 0.4        # mm that they may be apart (the lowest and the highest left out)
#force_limit: 500       # grams from the zero of a touch that end it whatever the trigger
                        # says (see "A force that builds up slowly" below)
```

The defaults are Prusa's for its touches of the cleaner.

- `LOAD_CELL_TOUCH AXIS=X|Y TARGET=<position>|DISTANCE=<mm> [SAMPLES=<n>] [SPEED=<mm/s>]
  [TRIGGER_FORCE=<g>] [FORCE_LIMIT=<g>]` — from where the nozzle is, towards the target (in the
  coordinates of `G1`) or over the distance (with its sign). Reports where the nozzle met
  something, or that nothing was met on the way, and goes back to where it started after each
  touch. With `SAMPLES` the median, and how far the touches were apart.
- For other modules: `touch(axis, target)` returns the position of the tool head at the contact
  (`None`: nothing met; `slow` says afterwards whether the limit of the force ended it) and
  `measure(axis, target)` the median and the spread of several.

What to know:

- **The load cell is zeroed right before every touch, and only the change counts.** Its reading
  at rest moves by hundreds of grams with where the head is: on the first printer −69 g at the
  front left of the bed, −340 g beside the cleaner, −284 g at the same place after a touch. On
  the way to the cleaner's wall it stayed within 3 g, and rose by 28 g and by 95 g in the two
  steps of 0.05 mm after the contact (about 1.3 kg for a millimetre: the wall gives).
- The move stops the motors of X and Y through an endstop of its own on the same trigger
  (`TriggerAnalogEndstop` in `trigger_analog.py`). The probe of the bed keeps its own, with the
  motors of Z: a homing move wants every motor of its endstop to have moved.
- It needs X and Y homed and a nozzle in the head, and it is not a home: what is met is not
  taken for anything. A touch that ends before the head has moved is not a contact: the load
  cell was not at rest (it drifts after a nozzle was picked, on the first printer by 200 g in
  the first seconds; on 2026-12-15 that ended a home there, and with it the print). It is made
  again after `retry_rest` seconds, `retries` times, and then it is an error ("Probe triggered
  prior to movement") - the load cell does not come to rest, or `trigger_force` is too low. A
  probe of the bed does [the same](#a-load-cell-that-is-not-at-rest), with settings of its own.
- Where the nozzle meets a wall is its centre, half its width short of the face. Touching a
  wall from both sides gives the middle of the wall whatever that width is, and the width
  with it (Prusa's trick for the cleaner).
- **A force that builds up slowly is not felt as a touch.** The trigger looks at the reading
  through the filter that takes the drift of a load cell out (`drift_filter_cutoff_frequency`),
  and what rises slowly is drift to it: a nozzle that goes up a slope, or into something that
  gives. On the first printer two touches of a part beside the purge position (one that asked
  for 250 g, one along its sloped front) went on to the 2 kg of `force_safety_limit` that way;
  a rigid wall at 3 mm/s is felt at 80 g, and only just at 250. So a touch has a limit of its
  own: `force_limit` grams from its zero, without the filter, stop the head as well. Such a
  touch is "slow": there is something, but the head stopped further on than where the nozzle
  met it. `LOAD_CELL_TOUCH` says so for a single touch; a measurement of several is an error
  then, with the nozzle back where it started; the moves that are there to guard (the step of a
  home, the crossings of the cleaner calibration) take it for what was met. Do not look for how
  stiff something is with a higher `TRIGGER_FORCE`.

## Tool mapping and spool join

`[indx_tool_mapping]` lets a print use other tools than the ones its g-code names, as Prusa's
firmware does (`tool_mapper.cpp`, `spool_join.cpp`, `M863`, `M864`):

- **Tool mapping.** The tool that the g-code asks for is taken from another dock: with tool 1
  mapped to dock 4, `T1` picks the nozzle of dock 4, and `M104 T1` / `M109 T1` set its target.
  `P0`, `INDX_SET_TOOL`, `INDX_PICK_TOOL`, `SET_INDX_TOOL_TEMPERATURE`, the menu of the screen,
  the calibrations and everything else that names a dock or a nozzle are not mapped.
- **Spool join.** Two tools carry the same filament. When the first one runs out, the print goes
  on with the second: the g-code tool of the first is mapped to the second (which switches the
  mapping on), the first is parked with its heater off, the second is picked with the target the
  first one had, purged, and returned to where the print stopped. A print whose nozzle is more than
  15 °C below the temperature of the filament, as the slicer has it right after each pick, purges at
  the temperature of the filament and gets its own back afterwards. Before the first layer, while the
  bed heats or is measured, the new nozzle is cleaned as at the start of a print: purged, wiped and
  cooled down again (`INDX_CLEAN_NOZZLE FOR_PROBING=1`). If the purge fails, the nozzle goes back over
  the print first, and then the print is paused.

### Configuration

`machine.cfg` has the section, and nothing is mapped or joined until somebody does it: Dockside
before a print, or `M863` and `M864`. Options of your own go into a section of the same name in
`printer.cfg`, after the includes. What a runout does with a join is in
[A spool join on a runout](#a-spool-join-on-a-runout).

```
[indx_tool_mapping]
#z_hop: 2.0             # a spool join lifts the nozzle off the print by this
#z_hop_speed: 10
#travel_speed: 300      # back to the print
#unload_gcode:          # a spool join: with the old tool still in the head
#purge_gcode:           # ... with the new tool in the head, at its temperature
#no_join_gcode:         # INDX_SPOOL_JOIN for a tool that no spool is joined to, or whose
#                       # join is declined. machine.cfg: M600 for a runout whose join
#                       # is declined
```

The three are templates as in `[gcode_macro]`; they get `old_tool`, `new_tool` and `temperature`.
`purge_gcode` is run once, when the new tool has reached its temperature; one that has nothing to do
this time still takes the place of the waste bin. Without a `purge_gcode`, a printer with an
`[indx_nozzle_cleaner]` section purges into the waste bin and wipes the nozzle (`enter_cleaner`,
`purge_clean`, `clean`, `exit_cleaner`); one without only waits for the temperature. `temperature`
is what the print has in `unload_gcode`, and what the nozzle purges at in `purge_gcode`. These two
may set a temperature of their own (`M104`): afterwards, and also when the join fails, the nozzle and
the stored target of its tool have the temperature of the print again, and the print goes on once a
nozzle that was left colder has reached it. A heater that `purge_gcode` turned off stays off, and so
does one that `unload_gcode` turned off if the join then fails with the old tool still in the head: a
new tool that is picked is always heated to the temperature of the print. What `no_join_gcode` sets
stays.

### Commands

- `M863 M P<tool> L<g-code tool>` — the g-code tool is served by this tool. A tool serves one
  g-code tool only: the one that had it before is left without a tool, and a `T` for it is an
  error until it gets one.
- `M863 E<0|1>` — switch the mapping on or off. Off, every g-code tool is the tool of the same
  number, and the table is kept — until a spool join: that one starts from no mapping when the
  mapping is off, so that switching it on changes the joined tool only.
- `M863 R` — back to no mapping, switched off. `M863` alone lists the mapping. While a print runs or
  is paused, only the print itself changes the mapping
  ([Which command may run now](#which-command-may-run-now)).
- `M864 J A<tool> B<tool>` — when tool A runs out, B goes on. Joins form chains as in the
  firmware: with "0, then 1" set, `A0 B2` means "1, then 2". A tool takes over from one other
  tool only, and no loops. **Join a tool that the file doesn't use itself**: a join takes the joined
  tool away from its own number, so a later `T` for that number is an error, which cancels the print.
- `M864 R` — no joins. `M864` alone lists them.
- `INDX_SPOOL_JOIN` — the filament of the tool in the head ran out: go on with the tool that is
  joined to it. If there is none, `no_join_gcode` runs (a `PAUSE`, for example); without one it
  is an error. It is refused while somebody may have a hand at that tool: a load, a change, a cold
  pull or the calibration waits for an answer, or the filament change (`M600`) of the print does.
  While a file prints, only the file and what notices the runout may send it; from a console,
  `PAUSE` comes first. The same goes for a joined tool whose nozzle is not what the file needs, with
  [`[indx_nozzles]`](#the-nozzle-of-each-tool): what `M862.1` asked of the g-code tool at the
  start of the file is held against the nozzle of the tool that would take over, with the same
  `check` (`error`: the join is declined before anything moves or is heated, and says why;
  `warn`: it goes on with a warning; `off`: no check). A tool whose nozzle was changed since its
  offsets were measured is held to `stale_offsets` the same way, as the file's own `M862.1` for
  it would be. When one check declines the join and the other only warns, the join is declined
  and both reasons are reported; the warning then does not say that the tool takes over. In a
  chain, each tool is held against what the file asked of the g-code tool it takes over.
  And the same goes for a joined tool with the wrong filament or none: its sensor sees no filament,
  or it is loaded with another material than the tool that ran out (`it has PETG, and tool 0 had PLA`).
  A sensor that is off or isn't read at the moment, and a tool whose material isn't known, decline
  nothing. `TPU` and `FLEX` are the same material, unless this printer has another nozzle or bed
  temperature for one of them (`M865`, `[filaments]`). Vendor and color are not looked at. Simulated
  only.
- `INDX_ALLOW_FILAMENT TOOL=<n> MATERIAL="<material>"` — the next print may use this tool for a file that
  was sliced for another material than it has: see
  [The filament that a file was sliced for](#the-filament-that-a-file-was-sliced-for). It is of one print,
  as the mapping and the joins are, and is put away and put back with them.
- `INDX_TOOL_MAPPING KEEP=1` puts the mapping and the joins away: there are none then.
  `RESTORE=1` puts them back, once, in the place of what there is, and `DROP=1` forgets them.
  `RESTORE=1 FILENAME="<name>"` starts that file (the exact name) with them; if no print begins with
  that, also when a `SDCARD_PRINT_FILE` macro of your own decides so without an error, they are
  forgotten, and the mapping that there was stays. (So such a macro has to start the print itself: one
  that leaves this to a timer starts it without them.) One mapping can be put away at a time:
  another `KEEP=1` takes its place. `ID=<n>` with `KEEP=1` gives it a number, and `RESTORE=1` and
  `DROP=1` with an `ID` touch only the one with that number: otherwise `RESTORE=1` is an error, and
  `DROP=1` does nothing. A `KEEP=1` without an `ID` leaves the number of what was put away before: it
  gives that print other tools, as a screen does that sends `PRINT_AFTER`, the tools and `KEEP=1` in
  one script. For a
  print that starts later (`PRINT_AFTER` of [coreone/macros](../macros/README.md)): it prints with
  the tools that were chosen for it, whatever somebody mapped while it waited, and a print that
  starts before it does not. If what was put away for it was dropped, or replaced under another
  number, it doesn't start,
  and the console says so. `printer.indx_tool_mapping.kept` says whether something is put away;
  `kept_tools` and `kept_joins` are the tools and the joins that this print will have, as
  `gcode_to_tool` and `joins`, and `kept_id` is the number of `KEEP=1 ID=<n>`: the `id` of
  `PRINT_AFTER`. All three are `None` when nothing is put away.

**The mapping and the joins are of one print.** What is set while nothing prints is for the next
print, of a file or of a host. When that print is over (done, cancelled, ended by an error, or by
its host), both are reset, and the console says so. Nobody has to send `M863 R` or `M864 R` after a
print, and one that comes late does not take the mapping of the next print along: `M863` is refused
then. A host that hands its print to the SD card (`HOST_PRINT`, `M23`, `M24`) goes on with the same
print. Something that maps while the end of the last print has not been noticed yet (Klipper looks
every five seconds) maps for the next one.

`printer.indx_tool_mapping` has `enabled`, `gcode_to_tool` (-1: none), `joins`, `join_count`, `kept`
and `job`: the number of the print that uses the mapping (`printer.indx_toolchanger.job`), `None`
while it is for the next one.

### Where it differs from Prusa's firmware

- **A join starts with `[indx_filament_sensors]`**, as in the firmware: when the sensor of the
  tool in the head reports a runout during a print and a spool is joined to that tool. A
  `runout_gcode` of your own comes first: it has to run `INDX_SPOOL_JOIN`
  ([A spool join on a runout](#a-spool-join-on-a-runout)). Without `[indx_filament_sensors]`
  nothing starts one by itself; `INDX_SPOOL_JOIN` is the command for whatever notices.
- There is no unload procedure: the old tool is parked as it is, with what is left of its
  filament, unless `unload_gcode` does something about it. The firmware unloads it, and restores
  the retraction the print had made; here the extruder position of the print is restored
  (`RESTORE_GCODE_STATE`) and the purge is what primes the new nozzle.
- A join that was made (`A0 B1`, and tool 0 ran out) stays in the table until the print ends.
- A spool join while the mapping is switched off drops the table that was stored (`M863 E0`
  keeps one). The firmware has no such case — its mapping is on whenever a print has one — and
  using a table that the print does not use would leave the tool of the print without a tool.
- The dialog of the firmware (which tool of the file is which dock, by filament type and color)
  is not there. `M863` / `M864` are what it would send.

### What to keep in mind

- A slicer that knows nothing of the mapping heats `T1` with `M104 T1` — which is mapped, so the
  right nozzle gets the target. A macro that works with `printer.indx_toolchanger.tool` sees the
  tool of the printer, not the one of the g-code, and must not hand that number to `T` or
  `M104 T`: `INDX_PICK_TOOL` and `SET_INDX_TOOL_TEMPERATURE` take it.
- The offsets, the filament (`[filaments]`) and the temperature model follow the tool of the
  printer, as they must.
- The spool join moves Z only if Z is homed, and returns in X and Y before it goes down.
- A joined tool needs the nozzle that the file was sliced for: with `[indx_nozzles]` and
  `check: error`, a 0.25 mm nozzle does not take over from a 0.4 mm one, and the runout is left
  to `no_join_gcode` or a pause. Without `M862.1` in the print (or before it: what an earlier
  print asked does not count), nothing is known of what it needs and the nozzle of a joined tool
  isn't looked at.

## Filament sensors

> On the first printer the eight sensors are read while Klipper runs (since 2026-12-11), and the
> filament of a tool was cut at the inlet in the middle of a print twice: with `M600`
> (2026-12-15) and with a joined spool (2026-12-23). Reading the sensors during a print needs
> **the xBuddy flashed** with a firmware built from this revision.

Each tool has a sensor where its filament goes into the printer (the "side" sensors of Prusa's
firmware; the head has none). They are wired to the extension board, which reports all eight in
one register of its status, two bits each: not read yet, no filament, filament, not connected.
`[indx_filament_sensors]` asks the board for its status twice a second and makes a filament
sensor of Klipper out of each of them — `filament_switch_sensor tool0` … `tool7`, which a
frontend shows and `QUERY_FILAMENT_SENSOR` / `SET_FILAMENT_SENSOR` work on.

The request to the board goes through the micro-controller, which sends it between two requests
to the head ([Head power](#head-power)). That keeps the head waiting for one exchange — the
request, and an answer of 35 bytes — so no request is made while a homing or probing move runs:
the load cell samples of the head are what such a move ends on.

**Which reading means "filament" differs from sensor to sensor**, so each has to be told once.
Until then a sensor is "not calibrated" and counts for nothing.

When the filament of **the tool in the head** runs out during a print (two readings in a row,
so within a second), the section's `runout_gcode` runs, if it has one. The one of `machine.cfg`
runs `INDX_SPOOL_JOIN` for a tool that a spool is [joined](#tool-mapping-and-spool-join) to, and
the print goes on with that one. For any other tool it runs `M600`:

- with [coreone/macros](../macros/README.md) (`indx.cfg`, which the `printer.cfg` of
  `coreone/config` includes), that is the guided filament change of `filament.cfg`: the print
  is paused, the nozzle goes to the waste bin, and prompts ask for the new filament;
- without the macros, it is a `PAUSE` (`[indx_gcode]`).

Without a `runout_gcode`:

- if a spool is [joined](#tool-mapping-and-spool-join) to that tool (`M864 J`, which needs
  `[indx_tool_mapping]`), the print goes on with it (`INDX_SPOOL_JOIN`), and is paused if that
  join fails;
- otherwise the print is paused (`PAUSE`).

A `runout_gcode` that fails pauses the print too (`pause_on_runout`, on by default). A print that
is resumed while the sensor still sees no filament is stopped again, the same way.

A runout that is seen in the last command of a print has no effect on the next print, which is
stopped only for a tool of its own. The sensor of a tool that waits in its dock stops nothing. The
runout counts, as above, when that tool is picked and still has no filament. Nor does that of a
tool that was merely left in the head when the print began, or that the printer picks by itself for
the lever of the chamber vent: a tool counts once the g-code of the print picks it (`T<n>`, also
when it is in the head already), feeds filament with it, or a spool join takes it. A print is a
file that the printer prints from its virtual SD card, or one that a host prints by sending its
g-code line by line (the host is told to stop: `action:paused`); g-code that a user types is none,
and a tool without filament can be moved about.

`M600` of the macros takes a print the same way (the print job of `printer.indx_toolchanger`,
`job_state`: a print of the virtual SD card or of a host, running or paused, but not a pause with
no print), so the guided change also runs in a
print that a host sends, after a runout or for a color change of the slicer, and `M600` again
in its pause shows the prompt again. A printer that prints nothing refuses `M600`
(`CHANGE_FILAMENT` is the change without a print). The buttons of the prompts carry the pause
and the print of their change, and its own number
(`_PRINT_CHANGE_LOAD PAUSE=<n> JOB=<j> CHANGE=<c>`, and so `_PRINT_CHANGE_PURGE` and
`_PRINT_CHANGE_RESUME`, where `JOB` is the `job` of the tool changer; typed without `JOB` or
`CHANGE`, a step takes those of the change that waits): a button of an earlier change, left on a
second screen, does nothing in a later one, also in the same pause, and also after a restart of
Klipper, which counts pauses and prints from the start again. A change also belongs to its
print: once the host has ended or canceled that print (Klipper still paused and homed) or started
another one in the pause, every button of the change is refused before it heats or moves
anything. The same goes for an SD print that a macro unloads in the pause (`SDCARD_RESET_FILE`), also one
that a host handed to the SD card, even before the host sends its `HOST_PRINT STATE=end`; `M600`
is refused then as well. A pause that the host announced
(`HOST_PRINT STATE=pause`) is still the print, and its buttons work. A cancel (`CANCEL_PRINT`) also
closes the prompt of the change on every screen. Simulated only.

`M600 TOOL=<n> CHANGE=<c>` only goes on with that change (`change` of `printer["gcode_macro M600"]`):
it is refused if that one is over, and begins none. `M600 JOB=<j>` is refused in another print. Both are
for a screen, whose command may wait for its turn until the change or the print is over. Simulated
only.

A printer that doesn't know one of these parameters ignores it without a word. So a screen sends them only
to one that lists them in `printer["gcode_macro _SCREEN_CHECK"].covers`: `job` (`JOB` of `CANCEL_PRINT`,
`PAUSE`, `RESUME`, `M600` and `EXCLUDE_OBJECT`), `change` (`CHANGE` of `M600`), `last_object` (with
`JOB`, `EXCLUDE_OBJECT` refuses the last object), `change_ask` (`ASK=1` of `INDX_RETRY_CHANGE`),
`print_check` (`_PRINT_CHECK`), `live_z_from` (`FROM` of `SCREEN_LIVE_Z`), `feed_max_back` (`MAX_BACK` of
`SCREEN_FEED`), `join_material` (a spool join looks at the filament of the next tool), `jobs` (`JOBS` of
`_PRINT_CHECK`), `pause` (`PAUSE` of `RESUME` and of `_PRINT_CHECK`), `file` (`SIZE`, `MODIFIED` and `SEEN` of
`SDCARD_PRINT_FILE` and `PRINT_AFTER`), `tool_record` (`TOOL`, `TYPE`, `CHANGES` and `SENSOR` of
`_PRINT_CHECK`), `tool_nozzle` (`NOZZLE` of `_PRINT_CHECK`) and `resume_fan` (`FAN=0` of `RESUME`).

Speed, flow, fans, temperatures and `M24` have no `JOB`: files and hosts send them too. A screen sends them
as a script of two lines, and the first one looks at the print in the moment in which the second one is
about to run:

```
_PRINT_CHECK JOB=<j> STATE=PRINTING,M25
M220 S110
```

(`RESUME` brings back the speed and the flow from before a `PAUSE`, so `PAUSE` isn't named for them.)

`JOB=<j>` is for that print only, and not while it is being canceled; `JOB=none` is for no print at all.
`STATE` names how the print may stand, one or more of `PRINTING`, `PAUSE` (`PAUSE` or `M600` stopped it, and
`RESUME` continues it) and `M25` (`M25` stopped its file, and `M24` continues it). A print that its host has
paused counts as `PRINTING`: nothing in the printer holds it. `FAN=0` refuses the script while the heat
break fan is known to stand still. If something doesn't fit, the error says what, and the rest of the script
isn't run. `CANCEL_PRINT`, `PAUSE` and `RESUME` have their own `JOB` and must stay scripts of one line, as
they are noted before their turn comes. Simulated only.

Three more things can have changed while a script waits, and `_PRINT_CHECK` looks at those that it is given:

- `JOBS=<n>`: how many prints there were, `print_stats.job_count` and `indx_toolchanger.host_prints` together.
  For a start: another print that has begun and was canceled in between may have left something on the plate
  that somebody has seen clear.
- `PAUSE=<n>`: the pause that the print is in (`indx_toolchanger.pause`), and not a later one. For what is
  sent in a pause, as `M24`. It is refused as well if the print is not paused.
- `TOOL=<n>` with `TYPE=<material>`, `CHANGES=<n>` and `SENSOR=0|1`: what is recorded for a tool
  (`filaments.loaded`, `filaments.slots[<n>].changes`), and what its filament sensor sees
  (`indx_filament_sensors.filament_detected`). For `SET_FILAMENT`, `CLEAR_FILAMENT` and an `UNLOAD_FILAMENT`
  that somebody asks for by what a screen shows: they write over what is recorded. `changes` goes up
  when a material is recorded for the tool, also the same one again, when its spool is another one, when it is
  emptied, and when filament comes back to the sensor after it left during a print or a load: it was
  pulled out and pushed in by hand, and may be another one. Filament that leaves is no change by itself.
  During a print or a load the record is kept while it is out (`SENSOR` tells that), so a spool that ran
  out counts as the one that the tool had, and with nothing printing the tool is emptied. It is also
  refused while a load of that tool waits for an answer, and while its filament is out for an `M600`.
  `NOZZLE=<mm>` is the diameter of its nozzle (`indx_nozzles.nozzles[<n>].diameter`): a new nozzle is no
  other filament and leaves `changes` as it is.

```
_PRINT_CHECK JOB=none TOOL=1 TYPE="PLA" CHANGES=12 SENSOR=1
CLEAR_FILAMENT TOOL=1
```

`M600` changes the filament at the temperature that the print has the nozzle at. If that is more than
15 °C below the nozzle temperature of the tool's filament in `[filaments]`, it takes the latter, and
gives the print its own temperature back at the end: after each pick of a tool the slicer first heats
to about 45 °C below the temperature it prints at (`coreone/slicer`), and before the first layer the
nozzle is as warm as for probing. A print that is up to 15 °C cooler than the preset is changed at
its own temperature. Simulated only.

### Configuration

```
[indx_filament_sensors]
#extension: stock_extension     # the section of the board
#poll_interval: 0.5
#pause_on_runout: True
#runout_gcode:                  # instead of the join and the pause; gets `tool`.
#                               # machine.cfg: the join, or M600. An empty one in a
#                               # later section takes that away (the join, or the pause)
#polarity: unknown, unknown, unknown, unknown, unknown, unknown, unknown, unknown
#                               # "normal" or "inverted" for each tool: written by
#                               # INDX_FILAMENT_SENSOR_CALIBRATE and SAVE_CONFIG

[filaments]                     # forgets what a tool had loaded when its filament is pulled out
                                # (in a print, or in the pause of one: once that is over)
sensor_tool0: filament_switch_sensor tool0
sensor_tool1: filament_switch_sensor tool1
# ...                           # (the printer.cfg of coreone/config has all eight)

[indx_head]
#aux_requests: True             # False: as with a firmware that has no such requests
```

### A spool join on a runout

With the stock configuration (`machine.cfg`), in a print:

- A tool with a joined spool (`M864 J A0 B1`, tool 0 runs out): the print goes on with tool 1.
- A tool without one: `M600`, the guided filament change.
- A join that is declined, because the nozzle of the other tool is not what the file needs, or because
  that tool is empty or has another material: the reason, then `M600`.
- A join that fails (the dock of the new tool is not known, a nozzle that isn't parked or picked up, an
  error on the way): the print is paused (`PAUSE`), with "The next step failed (see the log), so the print
  is paused". The head goes back over the print first, so that `RESUME` continues where the print stopped.
  Put the nozzle right, pick a tool (`INDX_PICK_TOOL TOOL=<n>`), heat it (`M109 S<temperature>`), then
  `RESUME`. After a nozzle that wasn't parked, run `P0` first: its lock may be half open.

For something else, do not edit `machine.cfg`: write the sections into `printer.cfg`, after the
includes. A section of the same name there changes the options that it names.

**Always the filament change, whatever is joined** (Dockside then offers no backup spool):

```
[include mainsail.cfg]
[include ../../klipper/coreone/config/machine.cfg]
[include ../../klipper/coreone/macros/indx.cfg]
# ...

[indx_filament_sensors]
runout_gcode:
    M600
```

**The join, and a plain pause where no spool is joined or the join is declined:**

```
[indx_tool_mapping]
no_join_gcode:

[indx_filament_sensors]
runout_gcode:
```

An empty `runout_gcode` is no script, and the section works as it does without one: the join,
else `PAUSE`, and `PAUSE` after a join that fails. `M600` in the pause still starts the guided
change. (With `pause_on_runout: False` as well, a runout without a join does nothing and the
print goes on without filament.)

The joins are made with `M864 J` - by hand before or during the print, or in the start g-code - and
end with the print ([Tool mapping and spool join](#tool-mapping-and-spool-join)): make them again
for the next one. A join in a print has run on the first printer, with an older form of these two
scripts (`runout_gcode: INDX_SPOOL_JOIN`, `no_join_gcode: M600`): on 2026-12-23 the filament of tool 0
was cut at the inlet in layer 9, and 37 s after the sensor had reported it tool 2 was printing the
next layer, with nobody touching the printer. Simulated only: the scripts of `machine.cfg` as they are
now, a join that is declined or fails, one before the first layer, and the pause.

**What is left of the old filament stays in the tool.** A join parks the tool as it is, and the
end of its filament is then inside the printer, past the sensor, where there may be nothing to
hold it by. Unload the tool after the print; if the end does not come out far enough, take the
tube off at the tool and pull the rest out there.

### Commands

- `INDX_FILAMENT_SENSORS` — what each sensor says, and whether that is from now or from the
  start of Klipper.
- `INDX_FILAMENT_SENSOR_CALIBRATE FILAMENT=<0|1> [TOOLS=<n>,<n>,...]` — tell the sensors what
  they see now: `FILAMENT=1` with filament in all of them (or in the ones named), `FILAMENT=0`
  with none. A sensor that is not connected, or that the board has not read yet, is left out
  and named. `SAVE_CONFIG` keeps the result.
- `QUERY_FILAMENT_SENSOR SENSOR=tool<n>`, `SET_FILAMENT_SENSOR SENSOR=tool<n> ENABLE=<0|1>` —
  as for any filament sensor of Klipper. A sensor that is switched off stops no print, and
  `[filaments]` forgets nothing for it.
- `STOCK_EXTENSION_STATUS` lists the eight readings as the board reports them.

`printer.indx_filament_sensors` has `state` (`ok`; `no_answer`: the board stopped answering,
and the sensors are what they were; `startup_only`: the firmware of the micro-controller can
not ask the board, the sensors are what they were when Klipper started), `sensors` (for each
tool `has_filament`, `no_filament`, `not_calibrated`, `uninitialized`, `disconnected` or
`unknown`), `filament_detected`, `enabled`, `runout_tool` and `runout_job`: the tool whose runout was
acted on last in the print that runs or is paused, and the number of that print
(`printer.indx_toolchanger.job`); both `None` when there was none in it, and with no print. Each
`filament_switch_sensor tool<n>` has `filament_detected`, `enabled` and `state`.

### Where it differs from Prusa's firmware

- The firmware learns the polarity in its self-test, sensor by sensor, with the filament put in
  and taken out. Here one command takes what is there for filament (or for none).
- A runout in the firmware starts its filament change (`M600`: unload, ask, load, purge), or
  its spool join. The stock configuration does the same
  ([A spool join on a runout](#a-spool-join-on-a-runout)). A configuration without a
  `runout_gcode` pauses the print, and what happens then is the `PAUSE` and `RESUME` of the
  printer configuration.
- The sensor is where the filament enters the printer. The print stops (or joins) when the end
  of the filament passes it; what is still in the tube to the nozzle is not printed.
- Not ported: the check for filament before a print starts, and the remapping of sensors to
  tools. Filament that is stuck has [a section of its own](#stuck-filament). Autoload is not
  part of this section: the macros of
  `coreone/macros/autoload.cfg` offer to load filament that is pushed into an empty tool.

### What to keep in mind

- **A sensor that was calibrated the wrong way** reports filament where there is none, and
  pauses a print that has filament. Calibrate with all filaments in (or all out), and look at
  `INDX_FILAMENT_SENSORS` afterwards.
- A sensor that drops off the board (`disconnected`), and a board that stops answering, keep
  what was known: neither is a runout, nor filament that was pulled out. `state` and the sensor's
  `state` tell.
- A board that does not answer keeps the bus for the 10ms that its answer may take, twice a
  second, and the head is not asked for anything in that time. No such request is made during a
  homing or probing move; the temperature and the samples for anything else arrive that much
  later.
- The register is read as Prusa's firmware of 2026 has it (the status of the board is 15
  registers, the sensors are the sixth). A firmware of the board with another layout is not
  recognized.

## Stuck filament

> **Off in the stock configuration.** On the first printer (2026-12-25, PLA) a filament held by hand
> paused the print twice, at 12.3 and 12.4 kg, and the print then went on to its end. A tool whose
> filament did not reach the gears was stopped at its first purge, at 0.4 kg, before it printed. The
> limit comes from the tools of that one printer. It has not run with other materials.

A tangled spool, or one that does not turn, holds the filament while the extruder goes on. The
nozzle runs empty, the filament sensor still sees filament, and the print goes on in the air.
`[indx_stuck_filament]` sees it by the load cell of the head, which feels how hard the extruder
pulls. A nozzle that is partly clogged can look the same: the extruder pulls, and the filament
hardly moves.

On the first printer the filament of a print was held by hand three times, twice for 15 seconds
and once for 30:

| | Pull on the head |
|---|---|
| The same print with nobody at the filament (5.3 mm/s of filament, 13 mm³/s) | 2.6 to 6.8 kg |
| Filament held | up to 13 to 18 kg: the gears slip, grip and slip again |
| 79 minutes of a print with several tools, each with a PLA of its own | up to 7.5 kg (tool 0), 9.3 kg (tool 1), 6.2 kg (tool 2) |

The tools differ, as each spool and tube has a drag of its own: tool 1 is pulled at with 3 kg
while its extruder stands still. A mean pull of more than `limit` over `window` seconds, in which
the extruder pushed, counts as stuck filament. The 12 kg of the default were passed in each of
the three holds, 0.2 to 0.4 s later than 10 kg, and never without one.

**What happens then.** The `stuck_gcode` runs, between two commands of the print. In the stock
configuration that is `_FILAMENT_STUCK` of [coreone/macros](../macros/README.md): the print is
paused as with `PAUSE`, and a message names the tool. Without a `stuck_gcode`, or when it fails,
the print is paused (`PAUSE`).

**What to look for.** The pull alone does not tell a held filament from a clogged nozzle. Turn the
spool by hand first:

- **It does not turn freely**, or the filament is caught on it or in the tube: free the filament,
  close the message, and resume the print.
- **It turns freely**: suspect the nozzle. The same tool is then likely to stop the print again
  soon after each resume. Do a cold pull (`COLD_PULL`) once the print is over or canceled: it
  does not run while a print is paused.

A filament that is still held stops the print again.

**Tool changes do not count.** The motor of the extruder turns the lock of the tools as well, and
that pulls the filament of the tool tight. In a print of 2026-12-26 the pull went from -2.6 to 7 kg
when a tool was picked, and stayed at 5.5 kg until it was put away. In the print before, tool 3 was
noted with 13.4 kg that way, picked only to open the chamber vent. So what is measured from the
beginning of a tool change to its end is neither a stuck filament nor part of the highest pull. A
filament that is stuck when the tool begins to print is found as ever.

What Klipper had already sent to the motors when the filament went tight is still carried out,
about a second of the print. The extruder slips meanwhile, so that piece gets too little
filament.

### A tool that feeds nothing

A filament that broke, that the gears have ground down, or that was never pushed in as far as the
gears is the other way round: the extruder turns and pulls at nothing. The sensor at the inlet
sees filament all the same. On 2026-12-25 a tool printed air for a quarter of an hour that way,
after its filament had been tangled in the print before.

That is looked for each time a tool purges into the waste bin, so before it prints. The pull has
to get higher than it was with the extruder at rest, by `min_pull` at the least. Only filament that
leaves the nozzle counts: what was pulled back before the purge comes forth to the tip again
first, 8 mm after a print or a cleaning and 9 mm after a tool change, and may do so without much
of a pull. [`[indx_auto_retract]`](#automatic-retraction) knows how far that is. Then 1 mm more is
left out, and each 2 mm that go in at 2.5 mm/s or faster are measured:

| Purges, PLA, 0.4 mm nozzles, 4 to 20 mm/s of filament | Pull over the one at rest |
|---|---|
| 92 of three tools that fed | 2.1 to 6.7 kg |
| 8 of the tool that did not | 0.5 kg at most |

One stretch of 2 mm with enough of a pull will do. A nozzle that is not full yet takes its time: in
the first purge of a tool that had waited for a day, on 2026-12-26, the pull went up by 0.8 kg at
first and by 4.4 kg after 30 mm. (Until then the first 2 mm alone counted, and that print was paused
although the tool did feed.) So nothing is said before the purge is over: when the extruder stops or
pulls back, when the nozzle leaves the bin, or after 20 mm that were measured.

If no stretch had it, the print is paused with the nozzle out of the waste bin, and a message asks to load
the tool again (`_FILAMENT_EMPTY`, with `M600` on its button). In the start of a print this can be
before the bed mesh: the nozzle is then cleaned for it once more after the change. The purges in the
pause are not judged, but the next one of the print is, so a tool that still feeds nothing stops the
print again. What is not checked:

- A purge that has less than about 3.5 mm of new filament, or that is slower. The first one of a
  tool in a print is long enough when the pressure advance is measured in it, as in the stock
  configuration. With `[indx_pressure_advance] calibrate_in_print: False` it is 6 to 7 mm, and how
  much of that is fast enough depends on the filament profile.
- A tool of which it is not known how far its filament is pulled back
  (`INDX_AUTO_RETRACT_STATUS`), until 25 mm have gone through it, and any tool without
  `[indx_auto_retract]`.
- A tool with a nozzle wider than 0.4 mm: its pressure has not been measured.
- A print with one tool after its start: it does not purge again.

### Configuration

To switch it on, write this into `printer.cfg`, after the includes:

```
[indx_stuck_filament]
enable: True
```

| Option | Default | |
|---|---|---|
| `enable` | `False` | Whether the detection of both is on when a print starts |
| `limit` | 12000 | The pull that no free filament needs (g) |
| `window` | 0.25 | The time that the pull is averaged over (s) |
| `min_pull` | 1000 | By how much the pull has to go up in a purge (g); 0: a tool that feeds nothing is not looked for |
| `stuck_gcode` | none: `PAUSE` | What to do about filament that is stuck; `{tool}` is the tool. The stock configuration has `_FILAMENT_STUCK TOOL={tool}` |
| `empty_gcode` | none: `PAUSE` | What to do about a tool that feeds nothing. The stock configuration has `_FILAMENT_EMPTY TOOL={tool}` |
| `load_cell` | `load_cell_probe` | The section of the load cell |

### Commands

- `M591 S1`, `M591 S0` — switch the detection on or off for the moves that follow, until the end
  of the print. What the filament was pulled with before the switch, or in the print before, never
  stops the print. `M591 R` goes back to what the configuration has. `M591` alone reports the state
  and the highest pull of each tool in the last print.

**To find out whether the limit suits your filaments**, leave the detection off and print. The
highest pull of each tool is noted all the same: `M591` shows it, and so does the log at the end
of a print (`highest pull in the print`). It should stay well below 12 kg. The same goes for the
lowest pull in a purge, which should stay well above 1 kg.

`printer.indx_stuck_filament` has `enabled`, `limit`, `min_pull`, `stuck_tool`, `stuck_job` and
`cause` (the tool that the pause is about, the number of its print, and `stuck` or `empty`, else
`None`), and for each tool `highest_pull` (g, 0: none noted) and `purge_pull` (the lowest one, g,
`None`: none noted).

### Where it differs from Prusa's firmware

- The firmware looks for the jerk of a gear that slips, a step in the force from one sample to
  the next, and not for the pull. In the record of the three holds its filter comes to 345,000
  at most, and it reports from 700,000 on. (For an INDX the firmware has its detection off by
  default.)
- `M591 P` does not save anything: the setting is that of the configuration. `M591 I` and `F` do
  nothing.

### What to keep in mind

- A soft filament (TPU), and one that the gears grip badly, may slip before the pull reaches the
  limit. It is not noticed then.
- A clogged nozzle has not been tried on purpose. On the first printer one tool stopped a print
  three times at the limit while its spool turned freely (2026-12-25): a partial clog is the
  likely cause, and has not been confirmed.
- A roll that turns hard, or a tight bend of the tube, adds to the pull. If the highest pull of a
  tool comes near the limit, look at the way of its filament first.

## Heat break fan

> New (2026-12-25), and **on** in the stock configuration. The pause has only been tested with a
> simulated head. How the real head reports a fan that has stopped comes from the sources of its
> firmware: nobody has stopped the fan of a printer yet.

The small fan on the head keeps the filament above the nozzle cold. Without it, that filament
goes soft and sticks, and the nozzle clogs some minutes into the print. The head runs the fan by
itself, at full power while the nozzle is heated or hotter than 50 °C and for two minutes after
that. It reports the speed and whether the fan turns, and it goes on heating when it doesn't.

`[indx_heatbreak_fan]` looks at those reports. When the nozzle is hot or heated, the fan is
switched on, and every report of ten seconds in a row says that it isn't turning, the message
"The heat break fan on the tool head isn't turning" appears. What happens then:

| | |
|---|---|
| In a print, of a file or of a host | The `stall_gcode` runs, between two commands of the print. In the stock configuration that is `_HEATBREAK_FAN_STALLED` of [coreone/macros](../macros/README.md): the print is paused as with `PAUSE`, the nozzle goes off (the bed stays on), a prompt says what to check, and the printer [beeps](#beeper). `RESUME` heats the nozzle again and continues the print |
| Without a print | The nozzle heater is turned off |
| In a pause that somebody else made | Only the message: the filament change, for one, needs its hot nozzle. If the fan still isn't turning ten seconds after the print goes on, the print is paused for it |

**A print is paused once for each stall.** If you resume with a fan that still isn't turning, a
message says so and the print goes on. Once the fan has turned, the next stall pauses the print
again, and so does the same stall in the next print.

A command that is running is finished first. The start of a print is one long command: a fan that
fails while the bed heats up gives its message at once, and the pause comes after the start. If
another print has begun by then, its fan has ten seconds of its own.

To check the fan between two prints, run `INDX_SELFTEST CHECKS=fans` (see
[Self-test](#self-test)). The first printer's read 13363 rpm there.

### Configuration

To switch it off, write this into `printer.cfg`, after the includes:

```
[indx_heatbreak_fan]
enable: False
```

| Option | Default | |
|---|---|---|
| `enable` | `True` | Whether the fan is looked at |
| `stall_time` | 10 | How long it may stand still (s, 3 to 60) |
| `stall_gcode` | none: `PAUSE` and `M104 S0` | What to do about it in a print. The stock configuration has `_HEATBREAK_FAN_STALLED`. After the default, the nozzle has to be heated by hand before `RESUME` |

`printer.indx_heatbreak_fan` has `enabled` and `stalled`.

### What is no stall

- A fan that is off because the nozzle is cold, and one that runs for the head's board alone.
- A fan that turns now and then: one good report in ten seconds is enough. A fan that turns
  slowly is good for the head, too: its firmware only tells whether it saw the fan turn at all.
- A head that isn't ready, or whose last report is older than a second.
- The [self-test](#self-test) and the [heater self-test](#heater-self-test), which run the fan
  themselves and say what they find.

### Where it differs from Prusa's firmware

The firmware (`marlin_server.cpp`) also warns, pauses a print and turns the nozzle off, whose
temperature the resume brings back. It does so at the first bad report, and also turns the nozzle
off in a pause. And it pauses a print again at each resume until the fan turns, where this one
lets it go on.

## Other fans

> New (2026-12-26), and **on** in the stock configuration. Only tested with simulated fans.

`[indx_fan_watch]` looks at the print fan, the dock fan, the two chamber fans and the fan of a filter
during a print. One that is switched on and hasn't turned for ten seconds gets a message, once in a
print, and **the print goes on**: a part may come out worse, but nothing clogs. Fans that your
printer doesn't have are left out.

| Fan | When it is looked at |
|---|---|
| Print | Only at full power. The head can't read its speed below that, so a print that never runs it at 100 % isn't watched. Shorter times at full power add up |
| Dock | From 30 % on |
| Chamber, filter | From 15 % on. One of the two chamber fans is enough for the message |

It never pauses, moves or switches anything, and it has no options. To check the fans between two
prints, run `INDX_SELFTEST CHECKS=fans`.

`printer.indx_fan_watch` has `fans` (those that are watched) and `stopped` (those that stand still
now). `printer.indx_head` has `print_fan_ok`, what the head says about its print fan.

**Where it differs from Prusa's firmware:** that one also warns about the fans of the docks, the
chamber and the filter, but it pauses the print when the print fan stops.

## Tool offset calibration

Every nozzle sits a little differently in the head. `[indx_tool_offset]` measures where, the way
Prusa's firmware does (`tool_offset_calibration.cpp`, `contactless_offset.cpp`), and stores the
result as the `tool<n>_offset` of `[indx_toolchanger]`. X and Y take the tool offset sensor; the
heights of the nozzles are measured on the bed and can be had without it (`XY=0` below).

### How it works

For each tool, one after the other:

1. The tool is picked and heated to `probing_temp` (or cooled to it with the print fan; heating
   ends when the target is reached, without a wait for the temperature to settle).
2. **Z** (two or more tools, unless `Z=0`): the nozzle probes the bed with the load cell at its own
   place on a line from `z_probe_start` to `z_probe_end`. The first tool also probes the far end
   of the line. Every other tool is compared with where those two points put the bed at its
   place, so a bed that is not level along the line does not count as a nozzle offset.
3. The nozzle probes the top of the tool offset sensor, a little beside the coil
   (`probe_y_shift`), and goes to `sensing_z` above it.
4. **X and Y**: the heaters of nozzle and bed are switched off (they disturb the sensor), the
   sensor is started, and the nozzle is swept over the coil: forth and back at `sweep_speed`,
   forth and back at `sweep_speed2`, with a rest before and after each pass. Each pass gives the
   time at which the signal is symmetric — the nozzle over the coil. How late the signal is, is
   not known; but a delay moves the peaks of the two speeds by different distances, so the
   position at which all four agree is the position of the coil, and the delay falls out. The
   sweeps are along X first, then along Y through the place that the X sweep found, until both
   agree with confidence. A sweep along Y that finds nothing steps through X to look for the
   coil. This is `klippy/extras/tool_offset_sweep.py`, with the steps and constants of the
   firmware.
5. The heaters get their targets back, the head rises to `safe_z_height`.

Two things guard the measurement of a nozzle that was just picked. On the first printer the
load cell of the head read 400 g more five minutes after a pickup than right after it, and the
tightening of the lock (which a print does with its first extrusion, or `INDX_FINISH_LOCK`) put
another 1.8 kg on it that took a minute to come to rest; a probe that started seconds after a
pickup ended in the air, 3.8 mm above the sensor.

- The lock of a nozzle that was picked for a measurement is made tight before it is measured
  (after the nozzle was heated, if it is), followed by `pick_settle_time`. A nozzle whose lock
  is not tight yet is not held as it is in a print.
- The probe of the sensor's top is compared with the last one: more than
  `sensor_top_tolerance` away, and it is made again, until two probes agree (four at most).

A third thing is done for every probe with the load cell of the head, here and anywhere else:
the motor of the extruder is switched off first (`stepper_off_for_probing: extruder` of
`[load_cell_probe]`; empty for none). It sits by the load cell, a tool change leaves it
energised, and with it a sample has 20 g of noise where it has 7 g without. Prusa's firmware
does the same before its probes, and its start g-code before the mesh (`M84 E`).

Neither replaces a load cell probe that ignores drift: see `drift_filter_cutoff_frequency` of
`[load_cell_probe]`, which is what Prusa's firmware does for its probes (a band of 2.4 to 19 Hz
and a threshold of 40 to 50 g, where the 125 g of its unfiltered mode are for its self-test).

Then the results are judged together:

- Nozzles that are more than `max_xy_spread` apart in X or Y (or `max_z_spread` in Z) are not
  believed: all tools are measured again (`pass_retries`), and if it stays that way the
  calibration fails and names the tool that is the furthest off.
- With `closing_check` (the default for `INDX_TOOL_OFFSET_CALIBRATE`, never for `G427`) the
  first tool is picked and measured in X and Y once more after the last one (it is not
  cleaned again, and its Z is not measured again). Its two
  measurements differ by how well a nozzle seats twice and by what moved in between: a machine
  that warms up, a sensor that is loose, steps that were lost. More than `max_closing_error`
  apart, and the pass is not believed either. The difference is reported
  (`Tool 0 measured again: ...`) and is `closing` in `last_result`; nothing is corrected by it.
- What all nozzles have in common is put down to the sensor: if their average is more than
  `sensor_position_update` away from zero, the position of the sensor is corrected
  (`calibrated_sensor_position`, kept by `SAVE_CONFIG`) and the offsets are reduced by it. An
  average beyond `sensor_position_error` is an error — the sensor is not where the configuration
  says.
- The first tool measured keeps its Z offset; the others are set relative to it. (Which is why
  a list that leaves tools out is refused when its first tool has got another nozzle since its
  Z was measured: see `REFERENCE` and `STALE` below.)

A calibration that fails changes nothing, and raises Z a little to get the nozzle clear.

**Where the head is afterwards.** A calibration and `INDX_TOOL_OFFSET_MEASURE` end with the
head at `end_position` (the middle of the X and Y travel unless it is set), also when they
fail: up to `travel_z_height`, along X, then in Y. The sensor is in front of the purge bin,
and a head that is left above it stays there until the motors switch off; a home from there
runs back into the bin (it did, on 2026-12-12). Only a head that a failed tool change left
in a dock is not moved - the message says so, and that is not a place to home from either.

### The sensor

The tool offset sensor is a board with a coil and an inductance converter, with Prusa's firmware
on it, on the CAN FD bus of the extension board ("PUB CAN"). In Prusa's firmware the extension
board is the master of that bus. Here it runs Klipper and only forwards frames
(`src/canfd_port.c`, `src/stm32/canfd_port.c`), and `klippy/extras/tool_offset_sensor.py` is the
master: it hands out node ids, has the bootloader of the sensor start its application, publishes
the heartbeat that the sensor watches, switches the measuring channel on and off and collects
the samples. The sample period is taken from when the frames arrive (by the clock of the
micro-controller), not from what the sensor says it is — the sensor measures it with its own
clock.

A restart of Klipper does not restart the sensor: it keeps its node id and is taken over as it
is. If Klipper was away for longer than the sensor waits for a heartbeat, the sensor reports
`heartbeat_missing` from then on, until it is powered off (`TOOL_OFFSET_SENSOR_STATUS` shows
it). Going by its sources that does not keep it from measuring.

`klippy/extras/cyphal_can.py` is the part of Cyphal/CAN that this takes, in Python. It is checked
against Prusa's libcanard and Prusa's generated message code.

**The extension board needs new firmware** for this (`coreone/h5/` — the CAN FD port is in the
build configurations there). With Prusa's firmware on the board the sensor is reached the way
Prusa's printer firmware reaches it — see "Behind the board on its stock firmware" below.

What the port does with frames it cannot move, as `TOOL_OFFSET_SENSOR_STATUS` reports it:

- Up to three frames wait in the controller to be sent. A frame that the host sends while three
  are waiting is dropped. Frames that are still waiting 100ms after the last one was handed over
  — nobody on the bus acknowledges, or the bus is disturbed — are dropped together. Both count in
  `tx_dropped`.
- After too many transmit errors the controller goes "bus off" and stops. The port restarts it
  within those 100ms; from there the controller is back after the idle time that CAN demands
  (some 11ms at 125kbit/s).
- A received frame that finds the three places of the receive fifo taken is lost and counted in
  `rx_lost`.
- A received frame that does not fit into what the board has waiting for the USB host is lost
  **without being counted**. That takes a burst of long frames faster than the host collects
  them (in the emulator: 30 frames of 64 bytes back to back); the sample stream of the sensor is
  one frame every 90ms or so. The sensor numbers its sample frames, and the capture notices a gap.
- The host sends at most 48 bytes of data in a frame. Everything the sensor is told fits in that.

#### Behind the board on its stock firmware

With Prusa's firmware on the extension board (`[stock_extension]`) the board is the master of
the sensor's bus, and `[stock_tool_offset_sensor]` is the sensor for the calibration (⚠ the
xBuddy needs the firmware of this revision). On the first printer since 2026-12-12:
calibrations of two and of four tools, the first tool measured again at the end 0.03 mm or
less from its first measurement:

- The board takes the sensor into use once klippy has shown it the digest of the sensor's
  firmware (`tool_offset_sensor_firmware` of `[stock_extension]`, see [head power](#head-power)).
  From then on it serves the sensor's registers at an address of its own (0xDF: which coil
  measures, faults) and queues the frames of samples that the sensor streams, for the printer to
  take out of a register file (`CyphalBridge`, 0x8100: 122 registers, an answer of 249 bytes).
- **The queue holds 512 bytes, which is what the sensor streams in two thirds of a second, and
  the board halts when it overflows** (`abort()` in its firmware; it has no watchdog, so it
  stays halted until it is reset: a `FIRMWARE_RESTART` does that, as the board starts over
  with the xBuddy; what a halted board does to the head's power was not tried). So the sensor
  only streams for the
  time of a measurement, klippy reads the queue about every 60 ms in that time, and the
  micro-controller holds the request that stops the stream, to make it by itself: when klippy
  has not read the queue for 0.3 s (klippy stalls, crashes or is stopped; what else it asks the
  board does not count), and when it shuts down (an emergency stop) — there after the request
  that turns the heater of the head off. A `RESTART` or `FIRMWARE_RESTART` stops the stream
  first. A stream is only over when the sensor has confirmed that it stopped: until then
  klippy reads the queue on, tells the sensor again and starts no other stream
  (`printer.stock_tool_offset_sensor.stopping`) - also for a sensor that was told to start and
  did not answer. A sensor that klippy finds streaming as it starts is stopped. What is left: a
  klippy that restarts or is killed while a sensor streams that can not be told to stop. The
  board then halts, the next start of klippy fails with a board that does not answer, and a
  `FIRMWARE_RESTART` starts the board anew.
- A read of the queue is an exchange of a dozen milliseconds on the bus of the head, in which
  the head is not asked for the samples of its load cell. The sensor does not stream during a
  probing move: one that starts stops the stream (and the measurement fails), and while it
  lasts the queue is not read even for a sensor that has not confirmed its stop.
- **The samples carry no time.** The sensor sends a frame when it is full (28 samples, 92 ms), so
  all samples of a read were taken before it, and the last of them just before it if their frame
  had only just arrived. Over the reads of a stream that gives the time of the first sample of
  a sweep to some milliseconds, and the time between two samples by the clock of the
  micro-controller - but only to those milliseconds over the length of the stream. The sensor
  tells that time too (as a period in microseconds with the firmware that came with printer
  firmware 9.1.0, as a frequency with Prusa's later sources — both are understood), and **on
  the first printer it was right to 0.04%** (3277 µs said, 3278.2 µs over the reads of thirty
  seconds; the reads of three seconds gave 3306.7). So the sensor is believed unless the reads
  say otherwise by more than they can be wrong. The delay that is left is found by the sweep
  itself, as the delay of the sensor always was.
- A stream does not start in the first eight seconds of klippy. On the first printer the
  screen is drawn then - half a megabyte to the micro-controller in three seconds - and a
  request to the board waited behind that for longer than its answer is waited for.
- What the board says of the sensor's coils is some tenths of a second old (seen on the first
  printer: "coil 1" right after a stream had stopped). "No coil measures" only counts as a
  sensor that stopped a second after it was told to.
- The micro-controller sends such a long answer to the host in pieces of 40 bytes
  (`indx_head_aux_data`), 1.5 ms apart, and leaves the bus alone for 0.3 ms before it asks the
  board and after the board has answered.

### Configuration

```ini
[tool_offset_sensor]
#mcu: extension             # the micro-controller of the extension board
#bitrate: 125000
#node_id: 0                 # of Klipper on the bus
#channel: 1                 # the channel of the sensor that has the coil
#enable_pin:                # see "Not yet verified on hardware"

# ... or, with Prusa's firmware on the extension board (not both):
[stock_tool_offset_sensor]
#extension: stock_extension
#channel: 1                 # the coil (INDX has the second one)
#read_interval: 0.06        # seconds between two reads of the board's queue

[indx_tool_offset]
#sensor_position: 257, 9    # the coil
#sensor_z: 0                # the top of the sensor
#calibrated_sensor_position: x, y   # written by SAVE_CONFIG after a calibration
#bed_edge_x: 250            # sweeps along X stay off the bed
#probe_y_shift: -3.2        # where the top of the sensor is probed, from the coil
#travel_z_height: 10        # above the sensor: on the way to it
#safe_z_height: 4           # ... before probing and after the sweeps
#sensing_z: 0.2             # ... during the sweeps
#sweep_x: 6
#sweep_y: 12
#sweep_speed: 20
#sweep_speed2: 30
#sweep_accel: 2000
#sweep_rest_time: 0.35
#symmetry_trim_fraction: 0.5
#max_safe_temp: 180         # the sensor is not approached with a hotter nozzle
#probing_temp: 150          # 0: leave the heater alone
#z_probe_start: 25, 5
#z_probe_end: 65, 5
#z_probe_height: 3
#measure_z: True
#probe_samples: 1
#probe_jitter: 0            # move each Z probe by up to this at random, along the line
#max_xy_spread: 0.4
#max_z_spread: 0.4
#sensor_position_update: 0.2
#sensor_position_error: 3.0
#tool_retries: 1            # measure a tool again that could not be measured
#pass_retries: 1            # measure all tools again if they do not agree
#pick_settle_time: 2        # rest after the lock of a nozzle that was just picked is made tight
#sensor_top_tolerance: 0.2  # a probe of the sensor's top further than this from the last is made again
#closing_check: True        # INDX_TOOL_OFFSET_CALIBRATE: the first tool once more at the end
#max_closing_error: 0.1     # how far that may be from its first measurement
#end_position: x, y         # where the head is left afterwards (default: the middle of X and Y)
#speed: 100
#z_speed: 10
```

The defaults are the constants of Prusa's firmware for the Core One, in its coordinates. Z must
be able to go a little below zero for the probe on the sensor (`position_min` of `stepper_z`).

### Commands

- `INDX_TOOL_OFFSET_CALIBRATE [TOOLS=<n>,<n>,...] [XY=0|1] [Z=0|1] [CLEAN=0|1] [CLOSE=0|1]
  [SAMPLES=<n>] [JITTER=<mm>] [DUMP=1] [REFERENCE=<n>] [STALE=1]` — measure the tools (default:
  every tool with a calibrated dock). `CLOSE=0` leaves out the closing measurement of the
  first tool (one tool change and one measurement less).
  **`REFERENCE=<n>` measures the tools against tool `n`, which keeps its offsets**: it is
  measured first, and what it reads off its offsets by is taken off the others (X and Y; Z
  is the difference to it). The tools that are not named and the place of the sensor stay as
  they are. That is how one tool is measured anew without the rest: a measurement of today
  is not one of last week - on the first printer all eight tools read 0.02 and 0.04 mm
  off together between two calibrations of one day. `STALE=1` measures, of the tools that are
  named, those whose nozzle was changed since their offsets were measured
  ([`[indx_nozzles]`](#the-nozzle-of-each-tool)), against the first tool that is up to date
  (or `REFERENCE`); with all of them stale it is a calibration of all, as without the option.
  **The tool that the others are measured against may not have got another nozzle since**:
  the reference, and without one the first tool of the list, which keeps its Z. After a nozzle
  change of that tool (`SET_NOZZLE`), `TOOLS=3,4` left tool 3 with the Z of its old nozzle, set
  tool 4 against that, and counted both as measured. Such a list is refused now, before
  anything moves, with what to do (`STALE=1`, or a `REFERENCE` that is up to date), and so is a
  reference whose nozzle was changed since any of its offsets was measured. It is taken when
  every tool with a calibrated dock is in the list, or when no other tool is up to date: all of
  them then count from that one. **A restart without `SAVE_CONFIG` is no nozzle change.** The
  tools that were measured since the last `SAVE_CONFIG` have the offsets of the configuration
  again after it and count as not up to date (`QUERY_NOZZLES` says so), with the nozzles that
  they had. That is how a start macro leaves the tools of its print every time, since it
  can't save: its `TOOLS=` line is taken at the next print as before, and measures them again.
  (The other side of it: a new nozzle that was measured with `STALE=1` and not saved has the
  offsets of the old one again after a restart, with no nozzle change noted any more. Such a
  list is taken then, too. See [After a nozzle was changed](#after-a-nozzle-was-changed),
  step 3.)
  **`XY=0` measures Z alone, on the bed, without the tool offset sensor** — what a printer can
  do whose sensor is out of reach; it is the default when the configuration has neither
  `[tool_offset_sensor]` nor `[stock_tool_offset_sensor]`, and X and Y stay what they were. Needs Z homed (X
  and Y are homed if needed) and takes about a minute per tool in the simulation, with little to
  heat. `CLEAN=1` purges and wipes every nozzle on the [nozzle cleaner](#nozzle-cleaner) before
  it is measured; that is the default with an `[indx_nozzle_cleaner]` section
  (`clean_before_measuring`), and it takes filament and a few minutes per tool.
  Afterwards the tool that was in the head is back in it, with the target it had.
  `SAVE_CONFIG` keeps the result. `DUMP=1` writes the samples of every sweep to
  `/tmp/tool_offset_sweep_*.csv`.
- `G427 [R<mm>] [P<n>]` — the same under the name of Prusa's firmware (`R`: jitter, `P`: probes
  per point; without a tool offset sensor it measures Z alone, too).
- `INDX_TOOL_OFFSET_MEASURE [REPEAT=<n>] [REPICK=0|1] [DUMP=1]` — steps 3 to 5 for the nozzle in
  the head, as it is: reports where the nozzle is relative to the tool head and changes nothing
  (but for the lock of a nozzle that was just picked, which is made tight first, as a print
  has it).
  With good offsets it reports the offset of the tool. `REPEAT=<n>` measures that often and
  reports the mean, how far the measurements are apart and their standard deviation (`samples`,
  `spread` and `deviation` in `last_result`): how well the sensor and the motion repeat with
  the nozzle as it sits. With `REPICK=1` the tool is parked and picked again before every
  measurement but the first, which adds how well the nozzle seats — the larger part in the
  inductive tool alignment of Bondtech's INDX Suite, whose numbers for two pickups of one tool
  are 0.023mm in X and 0.046mm in Y (5.2 sigma). The tool needs a calibrated dock for that, and
  a nozzle that is parked with molten filament in it oozes: measure cold.
- `TOOL_OFFSET_SENSOR_STATUS` — the nodes on the bus, the state and the faults of the sensor, the
  sample stream and the error counters of the CAN port.
- `STOCK_TOOL_OFFSET_SENSOR_STATUS` — with `[stock_tool_offset_sensor]`: what the extension board
  says of the sensor (and what is missing if it is not `ready`), which coil measures, and the
  last stream.
- `STOCK_TOOL_OFFSET_SENSOR_TEST [DURATION=<s>]` — has the sensor stream for a moment (3 s) and
  reports how many samples came, their pace and their values. **Nothing moves and nothing
  heats**: a first check of the whole path on a printer. A piece of metal held to the coil
  changes the values.

`printer.indx_tool_offset` has `running`, `sensor_position` and `last_result`;
`printer.tool_offset_sensor` has `state` (`offline`, `bootloader`, `no_firmware`, `starting`,
`ready`), `measuring`, `sample_period`, `faults` and `sensor_errors`;
`printer.stock_tool_offset_sensor` has `state` (of the board's table: `ready`, `verify`, `flash`,
`absent`, `no_board`), `started`, `stopping`, `frames`, `gaps` and `sample_period`. The `state` is
what the board said when it was last asked for it: when Klipper started, for a measurement, by
`STOCK_TOOL_OFFSET_SENSOR_STATUS` or by the self-test. To know what it is now, run one of the last two.

### Where it differs from Prusa's firmware

- **Without an `[indx_nozzle_cleaner]` section nothing cleans the nozzles.** Prusa's firmware
  measures Z at the start of a print, after its nozzle cleaner has purged and wiped each nozzle.
  With the section, the calibration does the same; without it (or with `CLEAN=0`) a nozzle is
  measured as it is: plastic on the tip is measured as nozzle. Clean the nozzles first, or
  measure X and Y only (`Z=0`) and leave Z to a later, cleaner moment.
- It is a command, not a part of the print start. A start macro can call it for the tools of the
  print (`TOOLS=`).
- No dialog offers "retry" after a nozzle has been cleaned by hand. A tool that can not be
  measured is tried again (`tool_retries`), then the calibration ends with the reason.
- A failed calibration restores the offsets it started with. The firmware keeps what was
  measured up to the failure.
- Tools that are not measured keep their offsets (the firmware sets them to zero), and follow a
  correction of the sensor position. For the same reason the first tool keeps its Z offset
  instead of being set to zero.
- The sample period comes from the arrival of the frames, and the sweeps are compared with the
  motion as Klipper planned it (its trapezoid queue), not with a profile calculated on the side.
- A sensor without firmware is reported, not flashed. The firmware also checks that the sensor
  runs the firmware version it ships with; nothing here does.

### What to keep in mind

- The nozzle goes to 0.2mm above a sensor whose height was probed a few millimeters beside the
  coil. A sensor that is tilted, or dirt on it, is in the way.
- Only X and Y sweeps that stay within the travel of the machine are made. With the sensor at the
  very end of X, as on the Core One, the sweep along X is moved inwards by what is missing, and
  the result is corrected for it.
- The offsets are relative to the calibrated position of the sensor, not to tool 0. A g-code
  position is the same place for every nozzle; where exactly that place is on the bed depends on
  the sensor position by the fraction of a millimeter that homing does not resolve anyway.
- A calibration with one tool has nothing to compare with: its X/Y offset is stored relative to
  the sensor position as it is known, and Z is not measured.

## Nozzle cleaner

Next to the bed of an INDX printer there is a waste bin with a brush on the way into it. A nozzle
purges into the bin and is wiped on the brush. `[indx_nozzle_cleaner]` ports what Prusa's
firmware does there (`nozzle_cleaner.cpp`, `tool_nozzle_cleaning.cpp`, `G750`, `G12`): the moves
are lists of `G750` commands ("sequences") in the coordinates of the cleaner, with Prusa's
numbers.

### Configuration

```
[indx_nozzle_cleaner]
#origin: 260.35, 63.5        # of the coordinates of the cleaner (Core One)
#origin_offset: 0, 0         # where this printer's cleaner is, relative to that
#                            # (INDX_CLEANER_CALIBRATE finds it)
#calibration_speed: 50       # between the touches of that calibration
#speed: 300                  # of a G750 without F
#z_speed: 10
#approach_z_lift: 3.0        # lift before the nozzle goes to the cleaner by itself
#purge_current: 0.65         # extruder current (A, RMS) for a purge; 0: unchanged
#flexible_speed_factor: 0.5  # "G750 ... L" with a flexible filament
#default_cleaning_temp: 220  # to purge a nozzle whose filament is not known
#default_wipe_temp: 250      # INDX_CLEAN_TOOLS for such a nozzle
#probing_temp_limit: 150     # a nozzle is no hotter than this when it is probed
#soft_temp_min: 170          # ... and no colder than this when it is wiped before
#clean_before_measuring: True   # the tool offset calibration cleans each nozzle
#clean_gcode:                # the sequences: Prusa's by default
#quick_clean_gcode:
#deep_clean_gcode:
#purge_clean_gcode:
#eject_blob_gcode:
#enter_cleaner_gcode:
#exit_cleaner_gcode:
#enter_cleaner_from_inside_gcode:
```

`origin` is the constant of Prusa's firmware for the Core One, in its coordinates. The travel of
the printer configuration has to include the bin.

### Commands

- `G750 [X<mm>] [Y<mm>] [E<mm>] [F<mm/s>] [L] [A]` — a move as in Prusa's firmware: `X` and `Y`
  are where the nozzle goes, relative to the origin of the cleaner (the offset of the tool is
  taken into account; the bed mesh and the g-code offsets are not), `E` is relative, `F` is in
  **mm/s** (the sequences ask for more than a printer does, and get its `max_velocity`), `L`
  slows the move down for a flexible filament, `A` does not wait for the move to end.
- `G12 [S<n>]` — run a sequence, with the numbers of the firmware: `0` `clean`, `1`
  `quick_clean`, `2` `deep_clean`, `20` `purge_clean` (purge 25mm into the bin, then pass the
  brush), `30` `eject_blob` (shake off what hangs on the nozzle), `90` `enter_cleaner`, `91`
  `exit_cleaner`.
- `INDX_CLEAN_NOZZLE [SEQUENCE=<name>]` — the same by name (default: `clean`).
- `INDX_CLEAN_NOZZLE FOR_PROBING=1` — what the tool offset calibration does with each nozzle:
  shake off the blob, heat to the printing temperature of the filament, purge, cool down with
  the fan to where the filament is still soft (its preheat temperature, `soft_temp_min` at
  least), wipe (`deep_clean`), cool down to the temperature for probing, wipe what came out
  meanwhile (`quick_clean`), leave the bin. Without a known filament: purge at
  `default_cleaning_temp`, wipe at `probing_temp_limit`.
- `INDX_CLEANER_CALIBRATE [SAMPLES=<n>]` — find the cleaner with the nozzle in the head, cold
  (`SAMPLES`: touches each time, default: that of `[load_cell_touch]`, 5). A nozzle that was just
  picked is locked tight first (`INDX_FINISH_LOCK`), and the load cell gets 5 s to come to rest. See
  [Where the cleaner is](#where-the-cleaner-is).
- `INDX_CLEAN_TOOLS [TOOLS=<n>,<n>,...] [TEMP=<°C>]` — pick the tools one after the other and
  wipe each nozzle hot (the printing temperature of its filament, or `TEMP`, or
  `default_wipe_temp`), without moving filament. The last one ends up in its dock, and all of
  them with the heater off. Not while a print runs or is paused (of a file, or one that a host
  streams): nothing would pick the tool of the print again. (The command itself, typed in the
  terminal of such a host, is no print; a run of at least 20 moves that the host sent is, from
  the last of them on.) Nor while a load, a change, a cold pull or a calibration waits for an
  answer. This is what `M1970` does in Prusa's firmware.

A sequence that works on the brush first goes into the bin if the nozzle is outside
(`enter_cleaner`), `enter_cleaner` from inside takes the short way, and `exit_cleaner` from
outside does nothing: a nozzle gets to the brush from inside the bin only. A purge is made with
a raised extruder current (`purge_current`, as the sequences of the firmware set it) and
tightens the tool lock if it is the first extrusion after a pick.

**A tool change knows the bin.** A park, a pick or the `G27 W3` of a print take the head to a
dock in a straight line from where it is, and for a nozzle at the bin that line is wrong in three
ways:

- **From inside the cleaner** - in the bin or at the brush - it is through the wall. The
  nozzle leaves by the cleaner's way out first (`exit_cleaner`, then the point in front of
  the bin's corner), and a change that returns to where it began (`T<n>` without `S1`) does
  not take the new nozzle back in: it stays in front of its dock.
- **From behind the cleaner** (further back than its brush, to the right of the lane beside
  the bin) the nozzle goes to the left first, to the line of that lane.
- **From the cleaner's exit to the last dock**, which is to the right of the bin's corner, it
  is through the wall of a standard bin and past the front end of the wall of the shorter,
  extended one with nothing to spare (by touches on the first printer the nozzle would overlap
  that corner by 0.4 mm; it has parked that way in every print with eight tools, and nobody
  heard it). The nozzle goes to the point in front of the corner first, as on its way into
  the cleaner.

The way to the tool offset sensor, which is in front of the bin, is made the same way: a
measurement that starts with the nozzle in the cleaner or at its exit
(`INDX_TOOL_OFFSET_MEASURE` after a `G12 S91`) went straight to the sensor, through the wall
of a standard bin - a calibration, which cleans the nozzle first, already left by the point in
front of the corner.

A head without a nozzle passes over the bin and goes straight. On the first printer the first
of these happened on 2026-12-14: a macro of the printer configuration wiped the nozzle and
sent `P0` without `G12 S91` between them, and the nozzle was dragged part of the way out of
the head by the wall. A slicer's g-code leaves the cleaner before it parks; what is typed, or
written into a macro, may not. ⚠ Simulated only.

**What goes across the bed by itself is taken out of the bin first.** A bed mesh
(`BED_MESH_CALIBRATE`, and with it `G29 P1` and the Calibrate button of a web interface) and a
resonance test (`SHAPER_CALIBRATE`, `TEST_RESONANCES`) go to their first place in one straight
line from wherever the nozzle is, and know nothing of the bin: from the brush, where `G12` and
`INDX_CLEAN_NOZZLE` leave the nozzle, the first move of a mesh went through the wall. Such a
command now takes the nozzle out
of the cleaner first, by the cleaner's way out, whoever sends it and also as a step of a macro
of your own (`klippy/extras/indx_gate.py`, `ACROSS_THE_BED`; `BELT_TUNE` and
`CALIBRATE_PHASE_COGGING` are in it too, for a printer that has those sections). A home that is
only made precise (`COREXY_HOME COARSE=0`) does the same before it goes to its corner. A command
that is refused moves nothing; one whose own check fails after that (a mesh with a parameter
that it does not take) has taken the nozzle out by then. What stays where the nozzle is, or goes
where it is told, is left alone: `PROBE`, `PROBE_ACCURACY`, `NOZZLE_CLEAN_GATE`, and
`LOAD_CELL_TOUCH`, which feels the walls of the bin from inside. So is a move of your own (`G1`),
and a home, which finds its way [by itself](#a-start-from-anywhere). ⚠ Unit test only
(`coreone/test/indx/cleaner_exit_test.py`, against the walls of the simulated bin): not run in
the simulated machine or on a printer.

`printer.indx_nozzle_cleaner` has `origin`, `running`, `sequence_counts`, `in_cleaner` (the
nozzle is in the waste bin or at the brush: `G12 S91` is its way out) and `probing_temp` (what
`FOR_PROBING=1` has set the nozzle in the head to, until it comes into the cleaner again; `None`
otherwise).

### Where the cleaner is

> Run on one printer (2026-12-14, with the extended bin, tool 0, cold): found at the first
> try, 0.51 mm to the right and 0.56 mm further back than where the cleaner is meant to be,
> the five touches of each of the three within 0.005 mm, the nozzle 3.42 mm wide where it met
> the wall. A print with eight tools and 97 changes went through the cleaner 51 times after
> it. The failures - a wall in the way, a cleaner that is too far off - have only happened on
> the simulated machine.

A cleaner is not mounted to the tenth of a millimetre, and the sequences are: a nozzle that
goes through the silicone a millimetre beside its groove is wiped on one side. `origin_offset`
is where this printer's cleaner is, and `INDX_CLEANER_CALIBRATE` finds it, as
`indx_nozzle_cleaner_calibration.cpp` of Prusa's firmware does - with
[`[load_cell_touch]`](#a-touch-from-the-side), five touches each time, 3 mm/s
and 80 g:

1. The wall of the bin towards the bed is touched from outside, out of the lane beside the
   bin (G750 X-12 Y77).
2. The nozzle goes around the end of that wall - up the lane to behind the tray, over to the
   lane of the V-groove, down - and touches the wall from inside. The middle between the two
   is where the cleaner is in X, whatever the radius of the nozzle; and the radius comes out
   of the two as well (it has to be between 1.0 and 2.1 mm: more is plastic on the nozzle).
3. The end of the wall, which is the back edge of the tray, is touched from behind, in line
   with the wall: less the radius, that is where the cleaner is in Y.

The cleaner may be up to 3 mm from its place in either direction - but only 2.4 mm further
back: the way around the end of the wall is 4 mm behind where that end is meant to be, and a
nozzle is 1.6 mm to its side. The two moves across the line of the wall are watched by the
load cell (20 mm/s), and a wall that is met there ends the calibration. `SAVE_CONFIG` keeps
what was found (`origin_offset`); a calibration that fails leaves what was there, and the
nozzle clear of the bin. It needs a tool in the head with a clean nozzle of 0.4 mm, below 50 °C with
the heater off - a hot nozzle marks the bin, and what is soft on it gives way - and X and Y
homed. `printer.indx_nozzle_cleaner` has `origin_offset` and `last_calibration`.

**Watch the first run on a printer.** The lanes that the nozzle takes are those of the
firmware, for a cleaner that is within those 3 mm; the touches and the two moves across the
line of the wall stop at 80 g, the moves along the lanes do not.

### A full waste bin

`WASTEBIN` (`wastebin.cfg` of [coreone/macros](../macros/README.md)) counts what goes into the bin.
When the count reaches the capacity in a print, `[indx_waste_bin]` pauses it (on the printer on
2026-12-28).

- **When:** the purge of a tool change is over, the nozzle is out of the bin (`G12 S91`), and the next
  line of the print has not run. This holds for a file and for a host's print. A print with one tool
  is only looked at after the purge at its start.
  With a host the pause comes [after the lines that it had sent by then](#a-pause-of-a-host-print), and
  none of them runs in it. If the nozzle is in the bin again when the bin is to be looked at, the pause
  comes after its next way out. If the print is paused then, or because the tool fed nothing in that purge
  (`[indx_stuck_filament]`), it comes when the print goes on.
- **What happens:** `PAUSE` parks the head, the nozzle heater goes off, the beeper sounds three times,
  and a question comes up. **Emptied** sets the count to 0 and goes on. **Go on anyway** goes on
  without that. **Extended bin** is there until somebody has said which bin the printer has. The
  nozzle heats up first, then the head moves, so take your hands out before you press a button.
- **Once in a print:** it isn't paused again for the same full bin. When the count was set to 0 and
  gets there again, it is.
- **From Mainsail or a console:** empty the bin, then `WASTEBIN EMPTIED=1` and `RESUME`. `RESUME` alone
  goes on without emptying it.
- **For prints that nobody watches:** `WASTEBIN PAUSE=0` leaves the pause out until `WASTEBIN PAUSE=1`,
  and a message says that the bin is full. The choice is kept (`wastebin_pause`).

`printer.indx_waste_bin` has `asking`: the print is paused for the bin, and its question is up. The
section is in `wastebin.cfg`; its one option, `purged_gcode`, is what runs after each of those purges.

### Where it differs from Prusa's firmware

- The calibration of the cleaner has the two touches of the firmware's, and nothing of its
  wizard: no step for the height of the cleaner (a screw), no placing of the head by hand
  where the load cell finds nothing, and it does not tell which of the two bins a printer has
  (the firmware sees that from where the head was placed by hand, 40 mm apart for the two;
  here `CALIBRATE_PRINTER` asks).
- The fill level of the waste bin is counted by a macro (`WASTEBIN` of
  [coreone/macros](../macros/README.md)), with the numbers of the firmware for the standard and
  for the extended bin. What the automatic retraction rams out with the nozzle in the bin is
  counted as there (2.8 pellets each time; `printer.indx_auto_retract.bin_rams`), and so are
  the patterns of the pressure advance calibration (a pellet for 10 mm;
  `printer.indx_pressure_advance.bin_extruded`); the ram of an unload counts by its 19 mm, the
  unload of a flexible filament, which has no ram, by the 2 mm it pushes out first.
- A full bin pauses the print, as there ([A full waste bin](#a-full-waste-bin)), with two
  differences: the nozzle doesn't purge once more before the print goes on, and a bin that was
  full before the print pauses it after its first purge. Not taken over: the check before a print
  whether its waste will fit.
- The automatic retraction after a purge (the firmware's `M1705`) is
  [`[indx_auto_retract]`](#automatic-retraction)'s: without that section `purge_clean` leaves
  the filament where the purge ended.
- `M1970` is not a command here (`INDX_CLEAN_TOOLS` is), `G12 R` is ignored, and the purge that
  the firmware makes when the power fails is not there.
- A sequence is refused with an error while X or Y are not homed; the firmware skips it without
  a word.
- `eject_blob` sets its own acceleration, as in the firmware (5000 mm/s²) — but no more than
  the `max_accel` of the printer configuration (`SET_INDX_CLEANER_ACCEL` in the sequence; a
  `SET_VELOCITY_LIMIT` there is not held back). The acceleration that was set before is back
  when the sequence ends.

### What to keep in mind

- **The moves trust the origin.** The way into the bin passes between its wall and the brush.
  With an `origin_offset` that is off by a few millimeters the nozzle meets one of them at the
  full speed of the printer. Try `G12 S90` and `G12 S91` slowly first (`SET_VELOCITY_LIMIT`).
- A nozzle that goes to the cleaner from a print is lifted by `approach_z_lift` only when a
  command does the approach (`FOR_PROBING=1`, `INDX_CLEAN_TOOLS`, the calibration, a spool
  join's lift). Those also leave the docks straight along Y and go around the corner of the bin
  when they come from beside it (the last docks are there), as the parking moves of the
  firmware do. `G12` moves in X and Y from where the nozzle is, as in the firmware: g-code that
  uses it lifts Z itself, and starts it from a place with a free way to the front of the bin.
- The temperatures of `FOR_PROBING=1` come from the `[filaments]` table (`nozzle` and `preheat`
  of the filament of the tool). A tool with the wrong filament set is purged at the wrong
  temperature.
- **`INDX_PA_CALIBRATE`, `M574 I`, `INDX_CLEAN_TOOLS`, and `INDX_AUTO_RETRACT` if it went over the
  bin itself, take the nozzle out of the cleaner after an error in there as well.** A head that
  takes no heat, a heater that is turned off, a wipe or a purge that fails: the nozzle goes out by
  the cleaner's exit, to the point in front of the corner of the bin, and then the error is told.
  Not after a shutdown, and if the way out fails as well the nozzle stays (the log says so).
  **`INDX_CLEAN_NOZZLE FOR_PROBING=1` leaves the nozzle where it stopped**, and so do `G427` and the
  tool offset calibration when their cleaning fails: it is also the last step of a filament change
  before the first layer ([Printing from PrusaSlicer](#printing-from-prusaslicer)), and `RESUME` is
  held while the nozzle of a change that didn't finish is in the bin ("Run M600 and answer its
  question again. Or run G12 S91 to move the nozzle out, then RESUME"). `G12`, `G750` and
  `INDX_CLEAN_NOZZLE SEQUENCE=` leave the nozzle where their sequence ends or stops as well, as
  does a load, a purge or a filament change that fails in the bin: `G12 S91` is the way out, and a
  tool change, `G27`, a pause and the moves of the screens take it by themselves. A jog from a
  console does not.

## Automatic retraction

> On the first printer the mesh of the first print, probed at 170 °C with a full nozzle, left a
> dot of filament at each of its points. The prints there since 2026-12-12 ran with this
> section, the longest with four tools and 886 tool changes. Whether the points of the mesh stay
> clean with it has not been looked at; the rest is what `run_auto_retract_test.py` shows on the
> simulated machine.

A nozzle that is hot and full oozes: on the bed when it is probed, in its dock, on the way.
Prusa's firmware keeps the nozzle of a tool that is not printing empty (`src/feature/auto_retract`,
`src/feature/filament_tracker`): it knows for every tool how far its filament is pulled back,
pulls it back by 8 mm after a print, a purge or a load and before the bed is probed, and pushes
it forth again before the next extrusion. `[indx_auto_retract]` is that.

```
[indx_auto_retract]
#default_temp: 215          # for a tool whose filament is not known ([filaments])
#state_file: ...            # default: indx_auto_retract.state beside the configuration
```

- `INDX_AUTO_RETRACT [PARK=0]` (`M1705 [N]`) — pull the filament of the tool in the head back, as
  after a print: at the temperature of its filament, over the waste bin unless `PARK=0`, forth
  by 8 mm at 8 mm/s (what the nozzle still holds goes into the bin), back by 8 at 80, forth and
  back by 1 at 24 — Prusa's sequence. The nozzle is where it was, and has the target it had,
  afterwards. Nothing happens for a tool that is retracted already, and for a flexible filament.
- `INDX_RETRACT_FOR_PROBING` — before the bed is probed: a nozzle that is known to hold less
  than 5 mm of air is heated to the temperature of its filament, the filament pulled back to
  8 mm, and the nozzle cooled down to the target it had (with the print fan). A nozzle that
  nothing is known of is left alone.
- `SET_INDX_RETRACTED TOOL=<n> DISTANCE=<mm> [AUTO=0]`, or `UNKNOWN=1` — tell it, after filament
  was loaded or moved by hand.
- `INDX_AUTO_RETRACT_STATUS` — what is known of each tool. `printer.indx_auto_retract` has
  `retracted` (mm, or null), `auto` and `by_gcode` (mm) for the eight tools, `back_at_least` (mm:
  `retracted`, or how far it was pulled back since that became unknown), and `bin_rams`:
  how often the sequence ran with the nozzle in the waste bin since Klipper started.

What is known of a tool is how far its filament is back from the tip of the nozzle, and whether
the printer is to push that forth: every move of the extruder that g-code makes is followed
(the tool changer passes them on), and what the printer pulled back itself is pushed forth
before the next extrusion, at 15 mm/s, without the g-code noticing. A retraction of the g-code
is the g-code's to undo — the tool change of the slicer profile pulls 8 mm back on the way to
the dock (`G27 ... R8`) and pushes them forth when the tool is back — but only within the print
that made it: what a print leaves pulled back is the printer's to push forth in the next one
(a new file on the virtual SD card, `HOST_PRINT STATE=start` of a host, the end of a host's
print, or a restart of Klipper). What g-code pulls back on top of
a retraction of the printer (`by_gcode`) stays the g-code's as well: a print that is paused
before its first extrusion after a purge has the 1 mm of the pause pushed forth by the resume,
and the printer pushes only its own 8 mm before that. (The lock of a nozzle that is tightened
ahead of a first retraction moves the filament forth and back too; that is the printer's own
move and counts for neither.) A tool is "not known" until it
is told, or until its filament has got 25 mm further forth than it was (retractions and their
ways back do not add up to that). A move that is refused - below the lowest temperature for
extruding, for one - counts for nothing.

With the section, the purge of the [nozzle cleaner](#nozzle-cleaner) ends with the retraction
(`M1705 N` in `purge_clean`, as in Prusa's firmware), so a nozzle that was cleaned for
measuring is empty when it is probed; and the profile of `coreone/slicer` asks for an empty
nozzle before its mesh and for the retraction at the end of a print.

### Where it differs from Prusa's firmware

- A retraction of the g-code while the printer's own is still to be pushed forth is added to
  it, and pushed forth with it. The firmware drops such a retraction. The filament ends up in
  the same place.
- A distance that is followed through a print is written to the state file at a tool change,
  at the end, and when g-code comes to rest after moves by hand - not with every move. Until
  then the file says "not known" for that tool, and that is what is left of it if Klipper
  stops in between.
- A print that is streamed by a host without `HOST_PRINT STATE=start` is seen only once it
  moves. What an earlier print of a file left pulled back is not pushed forth in it; what an
  earlier print of a host left is, as that one's end was seen.
- The firmware retracts after a load and before an unload. The load and unload of the macros
  ([`coreone/macros`](../macros/README.md#what-there-is): `LOAD_FILAMENT`, `UNLOAD_FILAMENT`)
  do so too: a load ends with the purge of the cleaner (`G12 S20`), which pulls the filament
  back with `M1705 N` once it has purged; an unload first takes what is pulled back into
  account, makes its own ram and pull, and then marks the distance of that tool as not known
  (`SET_INDX_RETRACTED UNKNOWN=1`). A flexible filament (TPU) is fed at half the speed and pulled
  out slowly in one go, with no ram, as in the firmware; simulated only. The 1 mm that a pause pulls
  back and `RESUME` pushes forth moves at 17.5 mm/s at most with such a filament, or at the
  `speed_retract` and `speed_unretract` of `_CLIENT_VARIABLE` if they are lower. A printer with
  `[indx_auto_retract]` but without those macros has no load or unload of its own: it pulls back
  only where the g-code or a purge of the cleaner asks for it.

### What to keep in mind

- **The first extrusion after a retraction is longer than the g-code says**, by what was pulled
  back, and happens where the nozzle is. The profile primes in the waste bin.
- The moves of the retraction are made with the motor alone, as the lock of a tool is turned:
  they are not limited by `max_extrude_only_distance`, are as fast as `max_extrude_only_velocity`
  allows at most, and need the nozzle to be hot enough to extrude.
- A filament that is pulled out and put in by hand is not noticed: `SET_INDX_RETRACTED`.

## Printing from PrusaSlicer

> On the first printer: boxes and a checkerboard block with two tools, and a Benchy with four (886
> tool changes, 5 h 41 min, no fault) at 50 mm/s and 500 mm/s² (2026-12-11 to 13); since then prints
> with up to eight tools at the 350 mm/s and 7000 mm/s² of the profile. All of these in PLA; the
> printer has printed TPU too. See `coreone/slicer/README.md`. `run_print_test.py` prints a file
> that PrusaSlicer made with the profile of `coreone/slicer` on the simulated machine.

Prusa's profile for the printer is written for Prusa's firmware. Klipper answers a command that
it does not know with "Unknown command" and goes on, and takes some of what it does know for
something else. There are two things for that:

- **`coreone/slicer`** has a printer profile for Klipper: Prusa's start, tool change and end
  g-code with the commands of this fork, and a script that puts it into a configuration of
  PrusaSlicer. See its `README.md`. This is the way to print.
- **`[indx_gcode]`** handles selected commands used by this profile, including `M572`,
  `M906 P`, `M201`, `M204` and `M106 P6`. It ignores some commands and rejects others.
  **Re-slice files made for Prusa firmware with the Klipper profile before printing.**
  The compatibility layer cannot make a stock file safe to run.

```
[indx_gcode]
#purge_current: 0.65        # M906 P1: the extruder gets at least this (A, RMS)
#flexible_current: 0.45     # M906 P2: ... at most this
#dock_fan: dock_fan         # M106 P6: the [fan_generic] section of the fan of the docks
```

What several of these do depends on the sections of the configuration: `[indx_gcode]` adds a
command only where no other section has it (below the table), so for those it is the fallback.
"Stock" is the configuration of `coreone/config`: `machine.cfg`, and the `printer.cfg` that
includes it and the macros.

| Command | What it does here |
|---|---|
| `M572 S<K> [W<s>]` | Pressure advance (`SET_PRESSURE_ADVANCE ADVANCE= SMOOTH_TIME=`) |
| `M906 P<0\|1\|2>` | The current of the extruder motor: as configured, raised for a purge, lowered for a flexible filament. Without `P` nothing: currents are the driver's section. `CANCEL_PRINT` (also that of a print that stops with an error) sets it back to as configured |
| `M84` / `M18` with `X`, `Y`, `Z`, `E` | Only the motors that are named are turned off (X or Y: both motors of the CoreXY). An axis whose motor is off is not homed any more. Without an axis: Klipper's own, all motors. In a print or its pause only `E`, but for the print itself |
| `M190 R<temperature>` | Set the bed and wait until it is there, also from above (`S`: Klipper's own). Both end when the bed is turned off meanwhile |
| `M106 P6 S<0–255>`, `M107 P6` | The fan of the docks, if the configuration has it (below). Not the print fan, which Klipper's own `M106` would take it for |
| `M106 P<n>`, `M107 P<n>` | Another fan that is not the print fan (the chamber, the filtration): nothing |
| `M555 X Y W H` | Remembers the part of the bed that is printed on, for this print |
| `G29 P1` | Runs `BED_MESH_CALIBRATE` on the specified area, limited to the configured mesh and at least 1 mm wide per probe |
| Other `G29` phases | A negative `P` or a value strictly between 1 and 2 (such as `P1.5`) raises an error and stops a file print. Other valid phases and `G29` without `P` do nothing |
| `M600` | Stock: the guided filament change of the macros (`filament.cfg`): the print is paused, the nozzle goes to the waste bin, prompts ask for the new filament. Without the macros: `PAUSE` |
| `M601` | `PAUSE` |
| `M201 X<a> Y<a>` | A limit of the acceleration (the lower of the two) |
| `M204 S<a>` (or `P` and `T`) | The acceleration, up to that limit and **up to the `max_accel` of the printer configuration**. Klipper's own `M204` sets whatever it is given |
| `M573`, `M574` | Stock: the pressure advance calibration of `[indx_pressure_advance]` (`machine.cfg`): `M574` asks for the calibration of a tool, `M573 R` uses its result, see [Pressure advance calibration](#pressure-advance-calibration). Nothing without that section |
| `M862.1` | Stock: the check of the nozzles of `[indx_nozzles]` (the `printer.cfg` of `coreone/config`), see [The nozzle of each tool](#the-nozzle-of-each-tool). Nothing without that section |
| `M862.2`, `M862.3` | Stock, and wherever `[indx_gcode]` is (it loads `[indx_model]`): the check of the printer model of `[indx_model]` (`machine.cfg`). A file for another printer gets a warning and runs; `Q` says which printer this is. See [The printer model](#the-printer-model) |
| `M141`, `M191` | Stock: the target of the chamber with `[chamber_cooling]` (`machine.cfg`). Nothing without it |
| `M147`, `M148` | Filter the chamber for this print, or do not, with `[chamber_filtration]` (`filtration.cfg`, optional). Nothing without it |
| `M870 O`, `M870 C` | Open or close the vent of the chamber with `[indx_chamber_vent]` (a line of the `printer.cfg` of `coreone/config`, to be switched on once dock 3 is calibrated). Nothing without it, and `CHAMBER_VENT` neither |
| `M591` | Stock: switches the detection of [stuck filament](#stuck-filament) on (`S1`), off (`S0`) or back to the configuration (`R`), with `[indx_stuck_filament]` (`machine.cfg`). Nothing without that section |
| `M862.4`–`M862.6`, `M569`, `M142`, `M75`–`M77`, `M17`, `M900`, `M203`, `M205`, `M302`, `M486` | Nothing (`printer.indx_gcode.ignored` counts them). |

A command that another section of the configuration already has is left to it; `M84`, `M18`,
`M190`, `M106` and `M107` are wrapped, and do what they did before for anything but the cases
above.

**The fan of the docks** blows over the nozzles that wait in their docks. It hangs on the print
fan output of the xBuddy itself, which is free because the print fan is on the head:

```
[fan_generic dock_fan]
pin: PE11
tachometer_pin: ^PE10
tachometer_ppr: 2

# The tachometer line is shared on the board; low selects this fan
[static_digital_output dock_fan_tach_select]
pins: !PF13
```

**The INDX firmware sets PE11 low at startup (`!PE11`), keeping the dock fan off.**
Omitting `[fan_generic dock_fan]` removes speed control. It does not provide continuous
cooling. With the supplied configuration, use `SET_FAN_SPEED FAN=dock_fan SPEED=1` by hand
or `M106 P6` in a print. On 2026-12-11 the fan was off after a restart and ran at about
5800 rpm at full speed on the test printer. `M106 P6` has only been tested in simulation.
Prusa's firmware follows `M106 P6`, applies a minimum speed of 9 % and turns the fan off when a
print is over. `[indx_gcode]` turns it off when a virtual SD print finishes, fails or is
cancelled, or when a streamed print ends. The fan keeps running through a pause.

The slicer determines when to run the fan. Prusa's profile and `coreone/slicer` turn it on at full
speed from the second layer for a print with more than one tool that has PLA, PVA, BVOH, PVB or
a flexible filament in it, at `S100` from the fourth layer for one with PETG, CPE or PCTG, and
not at all for a print with one tool or with other materials.

For a print from the slicer the configuration needs, besides the sections above:
`[virtual_sdcard]`, `[pause_resume]`, `[exclude_object]`, `[gcode_arcs]` (Prusa's print profiles
have arc fitting on, and Klipper knows `G2` and `G3` only with that section), a `[heater_bed]`,
and an `[extruder]` with `max_extrude_cross_section: 50` and `max_extrude_only_distance: 100` —
a purge is a lot of filament on a short way.

Of an object that was canceled in a print (`EXCLUDE_OBJECT`) only the lines of the file are left
out. What the printer does by itself is carried out, also while the file is inside of such an
object: a tool change with its purge in the waste bin, a home, and the steps of `PAUSE`, `M600`
and the other macros. `RESUME` goes to where the file goes on, and the rest of the object is still
left out. After a tool change, a visit to the waste bin or a home nothing is made up for the way to
a canceled object. (Before, the first `G0 Z` in the waste bin could take the nozzle through its
wall, and `PAUSE` and `M600` did not move.) With the print canceled the list of its objects is
empty. A screen sends `EXCLUDE_OBJECT NAME=<name> JOB=<j>`: that is refused in another print, and for
the last object that is left (cancel the print instead).

A configuration of your own also wants `[gc_tune]`, which `coreone/config/machine-common.cfg` has.
Klipper runs Python's garbage collection itself when it looks idle, also between the steps of a
homing or probing move, and those are sent only 0.1 s ahead. Without the section a full collection
took 0.055 to 0.09 s on a Raspberry Pi 5, and a print stopped with "Timer too close" in its bed
mesh when one took 0.24 s. `GC_TUNE_STATUS` says how late the host has been at most; without
`COLLECT=0` it times a full collection for that, so not during a print. `GC_RECLAIM` is refused
while a print runs or is paused, of a file or of a host.

### What to keep in mind

- **A file sliced for Prusa's firmware is not a file for this printer**, with or without
  `[indx_gcode]`. Its tool change tightens the lock with an extrusion at a temperature that
  Klipper refuses, and its start g-code measures the offsets of the tools before every print
  (`G427`): that takes `[indx_tool_offset]`, and for X and Y the tool offset sensor, which works with
  Prusa's firmware on the extension board as well (`tool_offset_sensor.cfg`). Slice with the profile
  of `coreone/slicer`.
- `M84 X` (or `Y`) takes the homing of X and Y away. Prusa's firmware keeps its position.
- **A print is paused with `PAUSE` (Mainsail's button, `M601`) or with `M25`**, and goes on
  with `RESUME` or `M24`, the one that belongs to it. `M25` only stops the file where it is;
  a `PAUSE` in such a print, as `M600` makes, belongs to the file, and `M24` is refused until
  its `RESUME` has brought the head back and goes on with the file. When nothing happens for
  the idle timeout (10 minutes) in either pause, the bed and the motors stay on and only the
  nozzle is switched off (`idle_timeout.cfg` of `coreone/macros`): `RESUME`, or `M24` after
  `M25`, heats it again and waits before the print goes on. A `PAUSE` (or `M600`) after such
  a timeout in an `M25` pause heats to the temperature the nozzle had before the timeout.
  During normal printing with a tool mounted, if `RESUME` refuses a target below
  `min_extrude_temp`, heat the nozzle to the print temperature and retry. A print paused
  with an empty head can resume with the head still empty. Without a paused print the
  idle timeout turns off the heaters and motors. (Simulated only.)
- <a id="startup-pause"></a>**A pause before the first layer** can have a positive nozzle
  target below the extrusion minimum. The nozzle typically waits at 100 to 120 °C while the bed
  heats up, then stays at the probing temperature (150 °C for PLA) from nozzle cleaning through
  bed meshing. `RESUME` restores that saved target, even after an idle timeout or if you heated
  the nozzle during the pause. There is no need to heat it to printing temperature first. After a
  filament change (`M600`, or **Load again** at a [tool that feeds nothing](#a-tool-that-feeds-nothing))
  the nozzle is hot and full. **Resume print** makes it ready for probing again then, as the start of
  the print does it: `INDX_CLEAN_NOZZLE FOR_PROBING=1`, 25 mm more in the waste bin. The macros know
  such a pause by `probing_temp` of the [nozzle cleaner](#nozzle-cleaner) and by the layers that the
  file told (`SET_PRINT_STATS_INFO`, in the profile of `coreone/slicer`). In a file
  that tells none, and in a print that a host streams, only the temperature for probing counts. A
  nozzle that is off is refused there too, and any one below `min_extrude_temp` once the first layer
  has begun. (Simulated only.)
- What a file asks of the chamber (`M141`, `M191`), of its nozzles (`M862.1`), of its filaments
  (`FILAMENT_CHECK`, `[filaments]`) and of the build sheet (`SHEET_CHECK`, `[sheets]`) is done where the configuration has the section for it, as that of
  `coreone/config` does; the filtration (`M147`,
  `M148`) is an optional part of it (`filtration.cfg`). The check of the printer model
  (`M862.2`, `M862.3`) is made, as a warning. The checks of the firmware (`M862.4` to `M862.6`)
  are ignored, not done.
- **Dock fan speed comes from the file**, independent of nozzle temperature. In the supplied
  configuration, `[indx_fan_watch]` checks the tachometer during a print at 30% speed or
  higher. After spin-up, ten seconds of stopped readings trigger a warning once per print.
  Printing continues. See [Other fans](#other-fans) for limits. Monitoring has only been
  tested in simulation.
- **The printer configuration has the last word on speed.** A move is never faster than
  `max_velocity`, and with `[indx_gcode]` a print never accelerates harder than `max_accel`,
  whatever the slicer asks for. `SET_VELOCITY_LIMIT` is not held back: it is the command to
  change either by hand. `M203` and `M205` are ignored.
- **Every print starts at 100 % speed and 100 % flow.** What you set on a screen for one print
  (`M220`, `M221`), or what its file set, ends with that print, and `[indx_gcode]` also sets both
  back when the next file is loaded or a host says that its print begins (`HOST_PRINT`). The
  console then says what they were. A file or a host that sends an `M220` of its own keeps it.
  A print of a host that does not say when it begins starts with what is set at that moment.
- **A pause at a layer ends with its print.** Mainsail's "pause at next layer" and "pause at
  layer" (`SET_PAUSE_NEXT_LAYER`, `SET_PAUSE_AT_LAYER` of `mainsail.cfg`) are for the print that
  runs. Mainsail clears them when they have paused it and when it is canceled. One that the print
  doesn't reach (set in its last layer, or for a layer that the file doesn't have) is cleared by
  `[indx_gcode]` when the print is over, however it ends, and the console says so: it would
  pause the next print, "at next layer" at its first line, before it homes or heats. One that
  you set while nothing prints is for the next print and stays, unless you set it in the first
  seconds after a print (at most 5), before the printer has seen that the print is over: then
  it goes with that print, and the console says so. Nothing is done on a printer without
  Mainsail's macros.

## Hotend temperature model

The head measures its nozzle without contact, at one spot between heat break and tip. What the
filament sees differs from that reading, by an amount that depends on how fast filament runs
through the nozzle, on the print fan and on how fast the nozzle is being heated. Prusa's firmware
estimates that difference on the *printer* and sends it to the head, which subtracts it from its
reading and regulates on the result. `[indx_hotend_model]` does the same, with Prusa's formulas and
numbers (`src/feature/indx_hotend_temp_model/`).

Without this section the compensation is zero and the head regulates on the bare reading. An idle
nozzle is then several degrees hotter than the same target gives with Prusa's firmware (about 7°C
at 215°C), so temperatures tuned there do not carry over.

> ⚠ Like everything else here this has only run against a simulated head. The check that the port
> *calculates* what Prusa's code calculates is thorough (see [Testing](#testing)); whether the
> inputs it gets on a printer are right is not verified at all.

### How it works

- The model runs ten times a second, on the latest status report of the head. It takes the
  reading without compensation and its slope, the print fan and the energy counter from that
  report, and the position of the extruder motor at the instant the report was read.
- **Extrusion** is what the extruder motor did since the last report. A retraction is not an
  extrusion, and neither is the way back from one — up to the 27mm after which the filament has
  left the gears.
- **The filament** matters through the heat it carries away. With a `[filaments]` section the
  material loaded in the tool (or, if there is none, the one that was) selects one of Prusa's
  values; `SET_FILAMENT TYPE=<name> TOOL=<n>` is how the printer learns it.
- **The chamber** temperature comes from `chamber_sensor`, or is taken to be `chamber_temp`.
- The result goes to the head whenever it changes (in steps of 0.01°C); the head fades from one
  value to the next by itself. `sensor_type: indx_head` keeps reporting the corrected temperature,
  and `indx_head_sensor: nozzle_raw` the bare reading.
- With `[indx_toolchanger]` the model belongs to the nozzle in the head: it starts over after
  every pick, and there is no compensation while the head is empty.

**Thermal runaway.** A second model adds up the energy the head reports to have put into its coil
and what the nozzle should lose to the air, the fan and the filament, and so arrives at a
temperature of its own. If that is above 200°C and more than 60°C above what the head measures,
the reading cannot be right — the sensor is stuck, or looks at something that is not the nozzle.
Then:

1. The heater is turned off at once, and stays off.
2. The head is asked to check for its nozzle again. A nozzle that fell off looks just like this.
3. A nozzle that is there, or a head that cannot tell: Klipper shuts down with
   `INDX hotend thermal runaway`.
4. No nozzle: that is left to the tool changer, which reports the lost tool and pauses a print. If
   it has not done so after 12 seconds (or there is no tool changer), Klipper shuts down.

This is in addition to Klipper's own `[verify_heater]` and to the limits of the head itself. A
model that is *colder* than the reading does nothing: that is not a danger.

### Configuration

```ini
[indx_hotend_model]
#extruder: extruder
#chamber_sensor:          # an object that reports a temperature, e.g. temperature_fan chamber
#chamber_temp: 25         # without chamber_sensor, or while it has no reading
#runaway_check: True      # False: compensation only
```

### Commands

- `INDX_HOTEND_MODEL_STATUS` — the compensation, the modelled and the measured temperature, the
  filament and the extrusion speed the model works with.

`printer.indx_hotend_model` carries the same (`active`, `tool`, `compensation`, `modelled_temp`,
`reference_temp`, `feedrate`, `filament`, `heat_capacity`, `chamber_temp`, `runaway_pending`).
`modelled_temp` next to `reference_temp` in a graph is the way to see how well the model fits a
printer before trusting its check.

### Where it differs from Prusa's firmware

- **A filament that is not known counts as an average one.** Prusa's firmware calculates without
  filament in that case. Klipper prints without being told what is loaded, and a model that does
  not count the heat leaving with the filament takes a fast print for a runaway.
- The time between two steps is the time between two status reads on the bus, not the time at
  which the printer got to look at them.
- A runaway ends in a Klipper shutdown, not in a dialog.

### What to keep in mind

- **The runaway check needs to know the filament about right.** If the printer believes in a
  filament that takes much less heat than the one that is printed (ABS set, PLA or PVA loaded),
  a long stretch at the flow limit of the hotend comes close to the threshold. Keep `[filaments]`
  in step with what is loaded, or leave the material unset.
- The extruder motor is all the model knows about extrusion. Filament that slips, or a clog, is
  heat the model expects to leave and that stays: the model runs cold, which is the harmless side.
- The check takes its time: with a reading that is stuck near room temperature and a heater at full
  power, the simulated nozzle is at about 210°C when the heater is stopped, and under 300°C if the
  reading gets stuck while it is hot.

## Self-test

`[indx_selftest]` (`klippy/extras/indx_selftest.py`) is what the printer can tell of itself without
moving and without heating. `INDX_SELFTEST [CHECKS=<name>,<name>...]` runs the checks one after the
other, says what each found, and keeps the results (`printer.indx_selftest`: `results`, `messages`,
`failed`). A check that fails is no error of the command: the others still run. It is refused while
a print runs or is paused, of a file or of a host that streams it, and in a pause with no print
(`print_active` of `[indx_toolchanger]`); without a tool changer, only `print_stats` is asked.

| Check | Passes when |
|---|---|
| `boards` | the head is ready, reports no fault and gets 21 to 26 V, and next to no request to it failed: one in a thousand, counting those without an answer, with a damaged one, and those it refused (the message says which); the extension board answers, powers the head and reports no fault of the power of its fans; the board lists the tool offset sensor as ready (each of the last two only where the printer has it) |
| `temperatures` | nozzle, head board, bed and chamber read something that can be true (5 C and up; warm from a print is fine) |
| `load_cell` | for 3 seconds it delivers its samples at its rate, and all of them are within 150 g of each other with nothing at the nozzle. A reading that doesn't change at all is a load cell that measures nothing, and fails |
| `filament_sensors` | the sensors of the tools answer (which tools have filament is told, and so is a sensor that is not calibrated yet: neither is a fault) |
| `fans` | every fan gets to its speed at full power within 10 seconds: the print fan (3000 rpm), each of the two chamber fans (4000), the fan of the advanced filtration (1500), the fan of the docks (3000), and the fan of the heat break. Each runs for some seconds and is then what it was. A section that runs a fan by itself meanwhile, as the filter's does for ten minutes after a print, doesn't spoil its test. A fan without a tachometer is named and not judged; a chamber fan or the filter fan whose speed the extension board doesn't report fails |

The speeds are well below what the first printer's fans run at (5900, 8500, 3400 and 5800 rpm).

What hangs on the extension board is asked of the board when its check runs: the board itself, the
tool offset sensor, the thermistor of the chamber, and the speeds of the chamber fans and the filter
fan. The status of their sections is what the board said when it was last asked, and stays that
after the board or the sensor has stopped answering (`printer.stock_extension` says `ready` from the
start of Klipper on, and `printer.stock_tool_offset_sensor` may have its `state` from then). So a
sensor that the board no longer lists as ready fails `boards`, and one whose first read got no
answer passes. A board that doesn't answer fails `boards`, the chamber has no reading and fails
`temperatures`, and its fans fail `fans` ("the speed of the chamber fans can't be read from the
extension board"): a fan that nobody has seen turning has not passed. One lost answer is enough
for each of these, since a check asks the board once before it judges: run the self-test again.

```
[indx_selftest]
#voltage_min: 21
#voltage_max: 26
#temp_min: 5
#chamber_max_temp: 80
#load_cell_time: 3
#load_cell_noise: 150          # g
#sample_rate_tolerance: 0.1
#fan_time: 10
#print_fan_min_rpm: 3000
#chamber_fan_min_rpm: 4000
#filtration_fan_min_rpm: 1500
#dock_fan_min_rpm: 3000
```

`SELFTEST_PRINTER` (`coreone/macros/selftest.cfg`) asks, runs `INDX_SELFTEST`, and shows the result
of each check as a prompt - on the printer's own screen, on a touchscreen and in Mainsail alike.
From there it offers the [heater self-test](#heater-self-test): the bed alone, or the bed and the
nozzle of the tool that is in the head. A heater test that could not be made - the fan of the
heat break does not turn, the heater did not cool down in time, or the test was refused before a
heater was tested, as with a head that is locked out after a thermal fault - is shown as
`NOT TESTED` with the reason, not as good. **Bed and nozzle** tests the nozzle that the question
named: with another tool in the head by then, or none, it is refused, and nothing heats. **Bed only** does not depend on the tool. While a
load, a filament change, a cold pull or the calibration waits for an answer, no question of the
self-test or the setup is asked or answered.

The axes, the docks and the tools are not part of it: `CALIBRATE_PRINTER` goes through them.

Both have run on the first printer (2026-12-18), from `SELFTEST_PRINTER`. The self-test passed
all five checks: the boards (the head at 23.0 V, the extension board, the tool offset sensor), the
temperatures (nozzle 21, head board 19, bed 20, chamber 20 °C), the load cell (366 samples a
second, quiet within 48 g), the filament sensors (filament in all eight tools) and the fans. For
the heater test, see [there](#heater-self-test).

## The parts that not every printer has

The tool offset sensor, the fan of the advanced filtration and the GPIO board are lines in
`printer.cfg` that are switched off (`#[include ...coreone/config/filtration.cfg]`). `[indx_setup]`,
which `coreone/config/machine-common.cfg` has, looks for them and switches them on, so that nobody needs an
editor for it:

- `INDX_SETUP_DETECT` looks for the tool offset sensor among the devices that the extension board
  has found on its bus, and for the fan of the filter by running the third fan output of the board
  for some seconds (`filter_fan_time`, 4) and reading its speed (`filter_fan_min_rpm`, 500). A fan
  that a section uses already is not run. If the board doesn't answer while the fan runs, the fan
  is `unknown`, as the sensor is: what the board said of that output before is no answer. Nothing
  looks for the GPIO board.
- `INDX_SETUP_PART PART=<tool_offset_sensor|filtration|gpio_board> ENABLE=<1|0>` takes the `#` of
  that line away, or puts it there, and changes nothing else. The file that was there is kept, with
  the time in its name, as `SAVE_CONFIG` does it; if a file has that name already (two changes in
  the same second), the name gets a number (`printer-20260102_030405_2.cfg`), so no copy is
  replaced. The command says which name it took. `RESTART` takes the change into use. It refuses
  while a calibration is not saved yet, for a `printer.cfg` that has no such line, and for the
  sensor as long as its firmware file is not there (klippy would not start).
- `INDX_SETUP_SENSOR_FIRMWARE [FILE=<.bbf>] [UNCHECKED=1]` takes that file out of a `.bbf` of
  Prusa's firmware: one that was uploaded to the configuration files (Mainsail, Machine) or lies
  among the prints (`prusa_firmware_directories`), and writes it to
  `~/printer_data/indx/fw-tool_offset_sensor.bin` (`tool_offset_sensor_firmware`). It has to be the
  `.bbf` that the printer ran last. That is checked: the head and the extension board show a
  fingerprint of their firmware when klippy starts them, and only a `.bbf` whose files give the
  same one is taken. If klippy has started neither since it runs (they were running already),
  switch the printer off and on; `UNCHECKED=1` takes the file without the check.

All three are refused while a print runs or is paused, of a file or of a host that streams it, and
in a pause with no print, as `INDX_SELFTEST` is: no fan is run and no file is written.

`printer.indx_setup` has `sensor` (`absent`, `unknown`, or what the board says of it: `verify`,
`flash`, `ready`), `sensor_firmware` (`there`, `missing`), `filter_fan` (`found`, `not found`, `on`,
`unknown`) with `filter_fan_rpm`, `parts` (`on`, `off` or `no line` for each), `restart_needed`,
`prusa_files` and the last `message`.

`SETUP_PRINTER` (`coreone/macros/setup.cfg`) asks for all of it between the self-test and the
calibration: what was found, a button for each part that can be switched on, and a restart after
which it goes on to the calibration.

On the first printer (2026-12-18) `INDX_SETUP_DETECT` found the tool offset sensor (`ready`). Its
fan of the filter was configured already (`on`), so the fan was not run, and its `printer.cfg`,
written by hand, has none of the lines (`no line`). ⚠ So the spin test of the fan, switching a
part on, `INDX_SETUP_SENSOR_FIRMWARE` and the restart have run in the simulator only.

## Heater self-test

`INDX_HEATER_SELFTEST` heats the nozzle in the head and the bed and judges how they do it, as
the heater part of Prusa's self-test does (`heaters_selftest.cpp`, and for the INDX nozzle
`indx_hotend.cpp`). It is a quick way to learn that a nozzle sits right in the head and that its
heater, the sensor and the model of the two agree — before a print finds out.

- **The nozzle** is heated to `nozzle_target_temp` like for a print, or to
  `nozzle_max_temp_margin` below the `max_temp` of the extruder if that is less: 280°C with the
  standard configuration. (At the limit itself the first tenth of a degree above the target
  shut the first printer down, 2026-12-18.) The test fails it if the
  head takes less current through the coil than a seated nozzle takes, or more than the coil
  should; if the temperature does not rise as it has to, or does not get to the target in
  `nozzle_heat_timeout`; and if the [hotend temperature model](#hotend-temperature-model) finds
  that the energy and the reading do not fit together. It passes once the temperature has been
  at the target for five seconds.
- **The bed** gets full power for `bed_heat_time`. After that its temperature must be between
  `bed_heat_min_temp` and `bed_heat_max_temp`: below, the heater is weak or the sensor is not on
  the bed; above, the same the other way around.
- Both run at the same time. A test turns its heater off when it starts, whatever target it
  had. A heater that is hotter than its `..._start_temp` cools down first (the nozzle with both
  fans) to `..._undercool_temp`; a test never starts on a hot heater, where it would say nothing.
- The heatbreak fan is checked first, for three seconds in the self-test mode of the head. The
  nozzle is not heated that far behind a fan that does not turn.

### Configuration

```
[indx_heater_selftest]
#cooldown_timeout: 900        # a heater that is still too hot after this is skipped
#nozzle_start_temp: 80
#nozzle_undercool_temp: 75
#nozzle_target_temp: 290
#nozzle_max_temp_margin: 10   # ... but this far below max_temp of the extruder
#nozzle_heat_timeout: 60
#heater_current_min: 1.7      # A through the coil at full power
#heater_current_max: 2.5
#nozzle_watch_period: 5       # the nozzle gains nozzle_watch_increase in this time,
#nozzle_watch_increase: 20    # ... or the test ends
#bed_heater: heater_bed
#bed_start_temp: 40
#bed_undercool_temp: 39
#bed_target_temp: 110         # no more than max_temp of the bed
#bed_heat_time: 60
#bed_heat_min_temp: 50
#bed_heat_max_temp: 75
#bed_watch_period: 45
#bed_watch_increase: 2
```

The defaults are the numbers of Prusa's firmware for the INDX head and the bed of a Core One.
The current window carries a note in Prusa's sources that it is yet to be tuned on hardware.

### Commands

- `INDX_HEATER_SELFTEST [NOZZLE=0|1] [BED=0|1] [TOOL=<n>]` — test both, or one. The nozzle that
  is tested is the one in the head, or tool `TOOL`, which is picked for it; with an empty head
  and no `TOOL`, the first tool with a calibrated dock. Not while a print runs or is paused
  (of a file, or one that a host streams), nor in a pause of Klipper without a print: the test turns the bed off and parks the tool,
  which the print needs as they were. Also not while something waits for somebody with a hand at a
  tool or at the head (a load, a filament change, a cold pull, the calibration, a dock that is
  being calibrated); the message says how to end that. The console shows
  a line every ten seconds (`Heater self-test: nozzle cooling down (132C), bed heating (45C)`)
  and the result of each heater; a heater that did not pass makes the command an error that
  says why.

`printer.indx_heater_selftest` has `running`, and for `nozzle` and `bed` the result of the last
test since the start of Klipper (`untested`, `passed`, `failed`, `skipped`) with its text
(`nozzle_message`, `bed_message`). `skipped` is a test that could not be made: a fan that does
not turn, a heater that did not cool down in time, a nozzle that left the head during the test.
So is a test that was refused once it had begun, before a heater was tested: the head is locked out
after a thermal fault (`INDX_HEAD_CLEAR_FAULTS`), holds a nozzle that nobody knows, or the tool for
the test could not be picked. The nozzle then has the reason as its text and the bed
`the test didn't start`, in the place of what an earlier test found: `SELFTEST_PRINTER` shows what
is kept a second after the command, whatever came of it. (A test that is refused because a print
runs, because something waits for an answer, or because a parameter is not what the command can
mean, as a `TOOL` that is no tool, changes nothing.) A test that stops after that, before its
result is there - a head that doesn't take its test mode - leaves each heater that it was asked
for as `failed`, with `the test didn't finish`. A heater whose temperature is not read for 30
seconds has failed.

### Where it differs from Prusa's firmware

- **Only what the test itself watches ends as a result.** The firmware turns its protections
  into the verdict of the test for its duration. Here the runaway check of the hotend model is
  taken over that way, and the test has a watch of its own for a heater that does not heat
  (Prusa's "heating failed" check, with Prusa's numbers for the nozzle) so that it has a verdict
  before Klipper's `[verify_heater]` gives up on the heater. A thermal fault of the head, a
  sensor out of range and `[verify_heater]` itself still shut Klipper down, test or not.
- A head that resets during the test is a shutdown, as everywhere in this port. The firmware
  starts the heating over.
- The result is kept in memory, not stored, and nothing depends on it.
- A heater that does not cool down is given up after `cooldown_timeout`. The firmware waits.
- The firmware skips the nozzle test if its fan self-test failed earlier. That self-test is not
  ported; the three seconds of fan check stand in for it.
- Its dialogs are those of `SELFTEST_PRINTER` (questions of a macro, on the printer's screen, in
  Dockside and in Mainsail); the menu of the screen has no entry for it.

### What to keep in mind

- **The test makes the nozzle nearly as hot as it gets, with filament in it.** Prusa's firmware
  heats to 290°C for a few seconds too; a filament that does not like it oozes and chars. Lower
  `nozzle_target_temp` if that matters more than testing the whole range.
- The bed test is 60 seconds of full power on a cold bed and ends around 60°C. Nothing may lie
  on the bed that minds.
- A failed test turns the heaters off and leaves the printer usable. What it found — a nozzle
  that takes little current — is still there: look at how the nozzle sits before the next print.
- `bed_heat_min_temp` and `bed_heat_max_temp` describe the bed of a Core One on its own power
  supply. Another bed, or another mains voltage, wants other numbers.

## Beeper

> The pin and the tone are those of Prusa's firmware. Heard on the printer (2026-12-25):
> `BEEPER TEST=1`, and the three short beeps of a print that stopped because its filament was stuck;
> on 2026-12-26 the one short beep. The volume of Prusa's firmware (0.35) was not loud enough there:
> of six beeps between 950 and 4000 Hz the one of 950 Hz at the full volume was picked.

The xBuddy has a buzzer, and `[indx_beeper]` uses it when the printer needs somebody.

| | When |
|---|---|
| Three short beeps | A print stopped by itself: a `PAUSE` or `M600` in its file, filament that ran out or [is stuck](#stuck-filament), a tool that feeds nothing, a [full waste bin](#a-full-waste-bin), a [heat break fan](#heat-break-fan) that isn't turning, a nozzle that the head lost, a chamber that got too hot, an error. Also when a print that was to start later asks whether the plate is clear |
| One long beep | A file was printed to its end |
| One short beep | The printer worked by itself for some seconds, and now waits for an answer or for a hand: "Push the filament into the tool", "Did filament come out of the nozzle?", a filament that can be pulled out after an unload, the steps of a filament change, a cold pull, the calibration, the self-test and the setup |

They come once the printer has done its part and waits: with `M600` after the unload, when the
filament can be pulled out. What somebody does at a screen or at the printer (a pause, a cancel)
does not beep. There is no second beep when nobody comes.

The short beep is for somebody who looked away while the printer was busy:

- It comes when a prompt came up while the printer worked (a command ran, or the head moved) and
  that took 3 to 4 seconds or longer, as soon as the head is at rest. It goes by the time and not by
  the macro, so the prompts of your own macros beep too.
- Pages that you click through do not beep, nor does the offer to load a tool that you just pushed
  filament into, nor a prompt that is only shown again.
- A prompt of a print that stopped by itself has the three beeps, and not this one as well.
- A question that comes up in the middle of a print that goes on, as that of a full waste bin with
  `WASTEBIN PAUSE=0`, beeps after 10 seconds without an answer.
- Several unloads in a row (`UNLOAD_ALL`, `CHANGE_ALL`) beep once, after the last one.
- When Klipper has restarted for the setup or the calibration, the question that goes on with it
  beeps.

A print that a host streams line by line beeps for what the printer stops, but not for a pause in
its own g-code or for its end: Klipper can not tell those from what somebody does at the host. Its
`M600` has the short beep, when the filament can be pulled out.

**After a shutdown of Klipper the printer is silent**, whatever the reason: nothing drives the
buzzer then. The beeps do not take part in the moves of a print, and never hold one up.

- `BEEPER ENABLE=<0|1>` switches it off or on. The printer keeps that (`beeper_enabled` in
  `[save_variables]`), also over a restart.
- `BEEPER TEST=1` beeps once, also when it is off. `BEEPER` alone says which it is.
- `BEEPER NOW=1` is for macros: three short beeps, unless it is off.
- `BEEPER ASK=1` is for macros that end with something to do by hand and have no prompt for it: the
  short beep, by the same rule as for a prompt.

```
[indx_beeper]
pin: PA0
#enable: True       # until BEEPER ENABLE was used once
#volume: 1.0        # above 0, up to 1 (Prusa's firmware has 0.35)
#frequency: 950     # Hz
```

`printer.indx_beeper` has `enabled`, `kept` (whether a restart keeps the switch) and how often it
beeped since the start: `needs_user` (three short beeps), `done` (the long one) and `question` (the
short one).

## Screen

The knob and the screen of the printer are enough to work the tool changer. Tools are numbered as
in G-code: `T0` is the first one.

### Menu

A printer with an `[indx_toolchanger]` section gets a **Tools** list at the end of the main menu
(`klippy/extras/display/menu_indx.cfg`). It is part of Klipper's menu, so it is there with the
text screen and with the graphical one (`ui: graphic`), and its sections can be overridden in the
printer configuration like those of `menu.cfg`.

| Line | Does |
|---|---|
| `Pick T0 PLA` … | `INDX_PICK_TOOL TOOL=<n>`. The tool in the head reads `T1 PETG in head`. |
| `Park T1` | `P0` |
| `Tool temps` → `T0:215` … | The target of each tool (`SET_INDX_TOOL_TEMPERATURE TOOL=<n>`); the tool in the head also shows its temperature. `All tools off`. |
| `Tool filaments` → `T0: PLA` … | Chooses the filament of a tool from the list of `[filaments]` (`SET_FILAMENT TOOL=<n>`); `---` clears it. Only with a `[filaments]` section. |
| `Nozzle in head` → `It's T0` …, `Head is empty`, `Park in dock 0` | `INDX_SET_TOOL`, and `INDX_PARK_NOZZLE` with the dock that is dialed in — for a nozzle that is not known, see [Tool changing](#tool-changing) |
| `Dock calibration` → `Calibrate dock 0` … | Starts the calibration of a dock; a dock that has a position reads `Recalibrate dock 0`. The line then reads `Accept dock 0`; push the head into the dock and click it. `Cancel calibration` ends it without a result, `Save & restart` (`SAVE_CONFIG`) keeps the positions. |

A line of `Tool temps` or `Tool filaments` is pressed, dialed with the knob and pressed again, and
that second press is the only way out of it. **Pressed again as it was, it sends nothing**: the tool
keeps its target, and its filament with the spool (`SET_FILAMENT` without a spool forgets which spool
it was). `Park in dock 0` and `Feed` are commands with a number: they run with the one that they
show.

"Ex0" in the *Temperature* and *Filament* lists of `menu.cfg` becomes the nozzle that is in the
head, whichever tool that is. Its target is not sent either when it is left as it was.

Other lines of `menu.cfg` are replaced as well, because they know nothing of the docks, the waste
bin, a print that a host streams, or the part that is still on the bed in a pause:

| List | On this printer |
|---|---|
| `Tune` | Only while a print runs, of a file or of a host. `Offset Z` goes 2 mm up or down at most, not 5 |
| `OctoPrint` | Only while a host prints or has paused its print |
| `SD Card` | `Start printing` for a file that was just selected. `Resume printing` sends `RESUME`, or `M24` for a print that `M25` paused. `Close failed print` (`SDCARD_RESET_FILE`) for a print that failed and is still loaded |
| `Control` | `Home All` and `Home X/Y` are `SCREEN_HOME`, which leaves the waste bin first; there is no home of Z alone. `Bed Mesh` homes first. The moves are `SCREEN_MOVE` (over the bed only, with the limits of `[indx_model]`) and `SCREEN_FEED` (the tool in the head, when it is hot, 10 mm at most) |
| `Filament` | `Unload T0` (`UNLOAD_FILAMENT`) for the tool in the head, and `Feed` (`SCREEN_FEED`). There is no line for a load: push filament into an empty tool, and the printer offers to load it |
| `Setup` | `Save config` says `Nothing to save` or `Save after print` when that is so. The PID tuning is for the bed only, and the calibration of a delta printer is left out |

`Offset Z` and `SCREEN_LIVE_Z` of a touchscreen are for the print that runs: the Z offset is back at 0
when the print is over, as it is before each print in Prusa's firmware, and so are speed and flow at
100 %. An offset that is set in a pause is gone after `RESUME`. What is to be kept (`SHEET_SAVE_Z` of
`[sheets]`, `Z_OFFSET_APPLY_PROBE`) has to be saved while the print runs. With `FROM=<mm>`, the height that
a screen shows, `SCREEN_LIVE_Z` is refused if another screen has changed it since.

A line of the menu that is left while it is dialed (drawn in blue; with `ui: text`, a `*` in front
of it) keeps the value of the knob. So that it does not go on from a value that was set back, the
menu ends that when a print begins, is paused, goes on or ends: the line shows what is set again,
and it has to be pressed once more to change it.

None of these moves the head, feeds filament, saves the configuration or restarts Klipper while a
print runs or is paused. The moves, the feeds and the unload need the macros of `coreone/macros`
(`screen.cfg`, `filament.cfg`) and are left out without them.

Lines that move the head are left out of a list that is opened while the printer moves.

**After a shutdown of Klipper the screen keeps its last picture, and the knob does nothing.** A
board that is shut down takes no drawing commands and no longer reads the knob, as with every
display of stock Klipper. What the screen shows then is from before: a print that seems to run, a
temperature. A web interface says why the printer shut down, and `FIRMWARE_RESTART` there (or the
power switch) brings the screen back.

With `backlight_timeout: <seconds>` in `[display]` the light of the screen goes off (or down to
`idle_brightness`) once the printer is at rest and the knob was not touched for that long. **A
press, or the first step of a turn, then only turns the light on**: nobody could read which line it
would run, so it reaches neither the menu nor a [prompt](#prompts). Further steps of the same turn
move the selection.

### Graphical status screen

`klippy/extras/ili9488_ui.py` draws a different status screen when there is a tool changer:

- The nozzle tile is named after the tool in the head and its filament (`T3  ASA`). An empty head
  has no temperature (`No nozzle`); a nozzle that is not known reads `NOZZLE ?`.
- A row of tools: each with its filament — or, where none is set, its target temperature, if it
  has one. The tool in the head is highlighted; a tool whose dock is not calibrated reads `unset`.
- With [`[indx_nozzles]`](#the-nozzle-of-each-tool) each tool has **its nozzle on a line of its
  own**, between its name and its filament: `0.4 HF` for a high flow nozzle of 0.4 mm, `0.4` for
  a plain one, `0.25`. It is in amber while the offsets of the tool are those of another nozzle
  (until `INDX_TOOL_OFFSET_CALIBRATE STALE=1`). The nozzle tile has it too (`T3  PLA  0.25`).
  The third line is made of a few pixels of the tiles, of the buttons and of the gaps between
  the rows; the panel of the job keeps its size. Without the section the row has the two lines
  it had.
- The header reads `Changing tool` or `Dock calibration` while the printer is not printing. For
  a print that a host streams it reads `Printing` or `Paused`, as for a file; the panel below
  keeps the position, because Klipper knows neither the name of that print nor how far it is.
- The line under the position (under the progress bar while printing) says what needs attention:
  the last error of a command (for 30 seconds), a lost nozzle (until the head holds a tool
  again), what to do next in a dock calibration, a nozzle that is not known. (Not why the printer
  shut down: the screen [keeps its last picture](#menu) then.)

An error of a command is also shown in place of the title of the menu for a few seconds, so that
a line of the menu that could not do its work says why. Both are there without a tool changer as
well.

The text screen is laid out by the printer configuration (`[display_data]`); the fields above
(`printer.indx_toolchanger`, `printer.filaments`) are what it would show.

### Prompts

A macro can ask something, with `RESPOND TYPE=command MSG="action:prompt_..."`: a web interface
then shows a dialog with a button for each answer (a filament load asks for the filament, and
whether it came out). With `ui: graphic` the screen of the printer shows the same dialog
(`klippy/extras/ili9488_prompt.py`), with or without a tool changer:

- **Turn the knob** to choose a button, **press it** to send the g-code of that button. A new
  dialog starts on its main button (the first one of the style `primary`), also when others are
  above it.
- **Hold the knob** to hide the dialog: the status screen and the menu are there again, and the
  line under the position says that a question waits. Hold it once more to see the dialog.
- It does not matter who answers, here or in the web interface: the macro ends the prompt and it
  is gone in both places.
- If the g-code of a button ends with an error the dialog stays, with the reason above its text.

A button may move the printer, so a press counts only for what somebody can have read: not in the
first second after a dialog came up, not when it turned on the light of a dark screen
(`backlight_timeout`), and not again while the g-code of a button runs. Up to four rows of buttons
are shown, the ones around the chosen button if there are more. The text screen (`ui: text`)
shows no prompts.

On the first printer (2026-12-18) all nine steps of `CALIBRATE_PRINTER` were answered with the
knob. Labels and texts that the screen cut off there were shortened, and
`coreone/test/indx/prompt_fit_test.py` now draws every prompt of the macros with the screen's code
and fails for one that does not fit. A prompt is drawn as soon as it changes, not at the next turn
of the status screen.

### What to keep in mind

- **The menu does what the commands do, with the same checks and no others.** `Pick` during a
  print pause changes the tool; nothing asks.
- Klipper's menu decides which lines a list has when the list is opened. The lines of the tool
  menu therefore change their text, not their number: `Park tool` with an empty head does nothing,
  `Not calibrating` and `Nothing to save` neither.
- Long filament names are cut in the row of tools (`PETG-CF` does not fit).

## The nozzle of each tool

> On a printer so far (2026-12-14): `[indx_nozzles]` with eight high flow nozzles of 0.4 mm
> and a print with them; then a nozzle of 0.25 mm in one tool and a plain one of 0.4 mm in
> another, each told with `SET_NOZZLE`: `M862.1` refused what was sliced for another diameter
> or for a high flow nozzle, took a file for a plain nozzle on a high flow one, and warned
> of the tool that was not measured; `INDX_TOOL_OFFSET_CALIBRATE STALE=1` measured the tool
> with the plain 0.4 mm nozzle against tool 0 (0.01 mm from its offsets of before in X and Y,
> 0.027 mm in Z) and left the other tools alone. Not yet: the measurement of the tool with
> the 0.25 mm nozzle, and a print with either.

A tool is a nozzle, and nozzles differ: in diameter, in whether they are made for a high flow,
in whether they stand an abrasive filament. Klipper has one `nozzle_diameter`, in `[extruder]`.
`[indx_nozzles]` keeps what each tool has, holds a g-code file against it, and knows which
tools have offsets that were measured with another nozzle than the one they have now.

```ini
[indx_nozzles]
#diameter: 0.4          # of a tool that nobody has told (default: the
#                       # nozzle_diameter of [extruder])
#high_flow: False
#hardened: False
#check: error           # a file that was sliced for another nozzle than its
#                       # tool has: error, warn or off
#stale_offsets: warn    # a file that uses a tool whose nozzle was changed
#                       # since its offsets were measured: error, warn or off
```

It keeps what it is told over restarts if the configuration has `[save_variables]` (as
`nozzle_tool<n>`), and says so if it has not. Set the three defaults to what the printer came
with: a file of Prusa's profiles for high flow nozzles is refused by a printer that takes its
nozzles for plain ones.

### Commands

- `SET_NOZZLE [TOOL=<n>] [DIAMETER=<mm>] [HIGH_FLOW=0|1] [HARDENED=0|1] [KEEP_OFFSET=1]` — tell
  which nozzle a tool has (default: the tool in the head; what is not named stays). **To tell
  it is to say that the nozzle was put there**: the offsets of the tool are those of the nozzle
  before, and the tool counts as not measured until its offsets are measured or set
  (`KEEP_OFFSET=1`: nothing was touched, the printer is only told what it has).
- `QUERY_NOZZLES` — the nozzle of every tool, and which tools are not measured.
- `M862.1 [T<tool>] P<diameter> [A<0|1>] [F<0|1>]` — what a file asks of the nozzle of a tool
  (of the file: through the [tool mapping](#tool-mapping-and-spool-join)), as Prusa's start
  g-code sends it for every tool of a print: the diameter it was sliced for, an abrasive
  filament (`A1`: the nozzle has to be hardened), a high flow nozzle (`F1`). A file for a
  plain nozzle is fine on a high flow one. `M862.1 Q` reports the nozzle. What a print asks
  with `T` is remembered for that g-code tool until that print is over (a line that is refused
  is not: what was asked before it stays): a
  [spool join](#tool-mapping-and-spool-join) holds the tool that takes over against it, with
  the same `check`. The next print, of a file or of a host, starts with nothing remembered, and
  so does a file that is loaded and a host that says `HOST_PRINT STATE=start` (while a file
  prints or is paused, `HOST_PRINT` changes nothing of what that file asked). Two things are
  kept (see "A print of a host"): what a host asks in its start g-code before Klipper sees its
  print by the moves, and what a host asks after `HOST_PRINT STATE=start` and before the `M24`
  that hands its print to the SD card, which is then asked of that file.
- `INDX_TOOL_OFFSET_CALIBRATE STALE=1 [TOOLS=<n>,...]` — measure the tools that are not
  measured, against a tool that is (see [Tool offset calibration](#tool-offset-calibration)).
- `printer.indx_nozzles` has `nozzles` (`diameter`, `high_flow`, `hardened` by tool), `told`,
  `stale_offsets` and `kept`.

### After a nozzle was changed

1. `SET_NOZZLE TOOL=3 DIAMETER=0.4 HIGH_FLOW=0` (a plain 0.4 mm nozzle for a soft filament, say).
2. `INDX_TOOL_OFFSET_CALIBRATE STALE=1`: tool 3 is measured against the first tool that is up
   to date. That tool keeps its offsets, and what it reads off by today - the home, the
   sensor, the warmth of the printer - is taken off what tool 3 reads. The other tools are
   not picked.
3. `SAVE_CONFIG`. Without it the next restart has the offsets of before, and the tool counts
   as not measured again: what was measured is kept beside the nozzle, and compared.

A list with that tool first (`INDX_TOOL_OFFSET_CALIBRATE TOOLS=3,4`) is not the same: the first
tool of a list keeps its Z, and the others are measured against it. It is refused while the Z
of tool 3 is not measured for its new nozzle and another tool is up to date, and says to use
`STALE=1`. That goes by the nozzle change that step 1 has noted, and step 2 ends it: after a
restart without step 3 the tool has the offsets of its old nozzle again and counts as not
measured, but such a list is taken. Run `STALE=1` again then, and save.

Offsets that are set by hand (`SET_INDX_TOOL_OFFSET`) count as measured: the axes that the
command names, and X and Y only when both were set since the nozzle was changed. X and Y on
the one hand and Z on the other are kept track of apart: a calibration with `Z=0` or `XY=0`
leaves the tool not measured in what it left out.

### What to keep in mind

- **A print does not measure a tool that is not measured.** It is told (or stopped, with
  `stale_offsets: error`) when the file names the tool; whether the start of a print should
  measure such tools by itself is not decided.
- The printer can not see a nozzle. A nozzle that was changed without a `SET_NOZZLE` is the
  nozzle of before to it.
- Klipper's own `nozzle_diameter` of `[extruder]` stays what the configuration says, whatever
  tool is in the head: it only matters for `max_extrude_cross_section`, which a printer with
  a nozzle cleaner sets by itself. The hotend model has nothing that depends on the nozzle.
- **A purge of the nozzle cleaner is slower through a narrow nozzle.** The sequences purge
  25 mm at 4 mm/s (9.6 mm³/s), which a nozzle of 0.25 mm does not let through. With
  `[indx_nozzles]` an extrusion of the cleaner with the nozzle at rest is made at the speed of
  the sequence times the area of the nozzle over that of a 0.4 mm one: 1.6 mm/s through
  0.25 mm; a nozzle of 0.4 mm or more gets what the sequence says. A high flow nozzle and a
  plain one of the same diameter get the same (Prusa's firmware has one purge for all as
  well). What a print purges at a tool change is the slicer's, by the filament's profile.
- The printer's [screen](#graphical-status-screen) shows the nozzle of every tool, and which
  tools are not measured. They are set from the console (`SET_NOZZLE`), not from its menu.

## Pressure advance calibration

> On the first printer (2026-12-13, PLA at 215 °C, between 0.5 and 5 mm/s of filament): the
> force on the nozzle changes by 1.2 to 2.8 kg between the two flows, the lag of the force
> falls in a line with the pressure advance, and the result is there in under a minute a tool.
> Tool 0 three times over: 0.025, 0.025, 0.026. Four tools from recordings of the same
> pattern: 0.028, 0.030, 0.032 and - a filament that takes twice the force - 0.046, where the
> slicer profile has 0.027 for all of them. Prints ask for it (`M574`) and use it (`M573 R`) since
> 2026-12-17: 0.0239 and 0.0285 for the two tools of the first one.

The pressure in a nozzle follows the extruder with a delay, and pressure advance makes the
extruder lead by a time: the right value is the one with which the force on the nozzle changes
exactly when the flow is commanded to. `[indx_pressure_advance]` measures that with the load
cell of the head. The method, its numbers and its two commands are those of
`src/feature/pressure_advance_calibration` of the firmware fork
[hyiger/Prusa-Firmware-Buddy](https://github.com/hyiger/Prusa-Firmware-Buddy) (`M573` and
`M574` there; Prusa's slicer profiles send both, and no firmware of Prusa's whose source is
published knows them).

```ini
[indx_pressure_advance]
#calibrate_in_print: True   # M574 of a print is followed, and M573 R uses the result
#cleaner_y: 77              # where on the lane of the cleaner the nozzle hangs free
#                           # (Y of a G750 move; the purge position is at 87)
#wiggle: 0.4                # the head goes back and forth by this much meanwhile
#lane_speed: 50
#prime_length: 5            # pushed through before the measurement (mm of filament)
#extruder_accel: 600        # of the extruder, between the two feedrates
#min_force_step: 10         # the force has to change by this much (g)
#load_cell_delay: 0.0017    # how old a sample of the load cell is by its time (s)
#load_cell: load_cell_probe
```

It needs `[indx_nozzle_cleaner]`, a load cell that is calibrated (`counts_per_gram`), and an
extruder that is allowed the pattern: `max_extrude_cross_section: 50` in `[extruder]` (the
command says what it needs if that is too little).

### How it works

- The tool in the head goes to the purge position of the cleaner and from there along the lane
  of the cleaner to `cleaner_y`, out of the silicone V-groove: nothing may touch the nozzle.
- It extrudes a pattern: a slow lead-in, then four times a fast and a slow leg (a tenth of the
  fast feedrate unless told otherwise), each long enough for the pressure to settle and for a
  plateau of 80 ms to average the force in. The head moves 0.4 mm back and forth meanwhile,
  because pressure advance only applies to a move of the head; each leg gets the acceleration
  of the head that makes the extruder accelerate at `extruder_accel`.
- For every change of the flow the lag is the time between the commanded change (from where
  the motor was in the plateaus before and after, less its lead) and the change of the force
  (from the force integrated between the two plateaus, whatever the shape of the change). The
  lag of a pattern is the mean of the changes up and the changes down.
- The first pattern is extruded without pressure advance, the second with that lag as the
  pressure advance, the others where a line through the lags so far crosses zero - which, after
  four patterns, is the result. The pressure advance that was set before is back afterwards.

A nozzle needs the less pressure advance the faster the filament flows: the result suits
prints that go about as fast as the calibration did (1 to 8 mm/s of filament).

### Commands

- `INDX_PA_CALIBRATE TEMP=<°C> FEEDRATE=<mm/s of filament> [SLOW_FEEDRATE=<mm/s>] [CYCLES=<n>]
  [STEPS=<n>] [Y=<mm>] [CURVES=1] [FIRST=<s> LAST=<s>]` — calibrate the tool in the head now:
  into the cleaner, the measurement, a purge and a wipe, and out again. `TEMP` is a temperature
  that the nozzle can be set to and extrudes at, from `min_extrude_temp` to `max_temp` of
  `[extruder]` (300 °C at most): another one is refused before anything moves. A calibration that
  ends with an error in the cleaner - a head that takes no heat, a purge that fails - takes the
  nozzle out of it before it tells the error. `CURVES=1` reports how
  the force follows the flow with every value tried (thousandths of the way from the force
  before a change to the settled one, a point every 10 ms); `FIRST` and `LAST` try `STEPS`
  values spread evenly between the two in the place of the search.
- `M574 [S<tool>] T<°C> F<mm/s of filament> [L<mm/s>] [C<n>] [N<n>] [Y<mm>] [D] [P<s> Q<s>]
  [I]` — ask for the calibration of a tool of a print (`S`: through the tool mapping). It is
  made the next time that tool is in the cleaner with its blob shaken off, about to purge
  (`G12 S30` of a tool change, or before the tool is measured). `I`: now, as
  `INDX_PA_CALIBRATE`, with the same limits for `T`. `V` is taken and means nothing, as in the
  firmware. Unlike in a move, `F` is in mm/s.
- `M573 R` — set the pressure advance to the calibrated one of the tool in the head, if it has
  one from this print: a slicer puts it after the `M572` of a filament. `M573 S0` / `S1` turns
  the calibration in a print off and on until the next restart; `M573` alone reports.
- `printer.indx_pressure_advance` has `enabled`, `running`, `results`, `failures` and
  `requested` by tool, and `last` with the lags of the last calibration.

A calibration that has no result says why ("force does not follow the flow", "measurements
disagree", "out of range", ...) and is no error: a print goes on with the pressure advance of
its slicer. That goes for a pattern that the extruder is not allowed to make as well
(`max_extrude_cross_section`); `INDX_PA_CALIBRATE` and `M574 I` end with an error then, which
says what to set. The results are forgotten when a file is loaded for a print, when a host says
`HOST_PRINT STATE=start`, and at the end of a print that a host streams. What a file asked for with `M574`
and didn't get to, as it was canceled, is forgotten with its end.

### Where it differs from the firmware

- **The lag may fall faster with the pressure advance: up to 2 s per s, where the firmware has
  1.5.** On the first printer it falls by 1.4 to 1.6 around the result, and with 1.5 one
  calibration in three took its own measurements for implausible, tried a value far off and
  ended with "measurements disagree". Why the lag falls faster than the one-for-one of a
  nozzle that is a plain delay is not known; the changes to the slow flow do it (1.6), not
  those to the fast one (1.1).
- The samples of a pattern are evaluated when it is over, not as they come.
- `M573 S` lasts until a restart (`calibrate_in_print` is what stays); the firmware stores it.
- Nothing is shown on the printer's screen, and nothing counts what went into the waste bin.
- The stall detection of the extruder that the firmware turns off for the pattern is not
  there to turn off.

### What to keep in mind

- **The flow matters.** `F` of Prusa's profile is the flow of an outer perimeter. A print
  whose infill flows twice as fast gets a pressure advance that is too high for that.
- The load cell reads 20 g of noise a sample with the extruder motor on. A filament or a
  nozzle that changes the force by less than `min_force_step` gets no result.
- A calibration extrudes 30 to 60 mm of filament into the bin, as a strand.
- The time of a load cell sample comes from the clock of the head, which Klipper follows; an
  offset between the two would shift every result by as much. The firmware's
  `load_cell_delay` is taken as it is, and nothing has been measured against a printed test.

## Accelerometer

The head carries an accelerometer (an AIS2IH that the head samples 1600 times a second, with a
range of ±2g). `[indx_accelerometer]` makes it an accelerometer as Klipper knows them:
`accel_chip: indx_accelerometer` in `[resonance_tester]` for `TEST_RESONANCES`,
`SHAPER_CALIBRATE` and `MEASURE_AXES_NOISE`, and the commands `ACCELEROMETER_MEASURE` and
`ACCELEROMETER_QUERY`. `printer.indx_accelerometer` has `errors`, `overflows` and `clipped` of
the last recording.

How it works:

- The head samples all the time. Told to (a config register), it adds the samples to the fifo
  that carries the load cell samples: pairs of them, each with 10 bits per axis and two flags
  for samples that it lost. The xBuddy forwards them as they are, as a second stream.
- The samples carry no time. The xBuddy notes how many it had received whenever a fifo read
  emptied the head's fifo, and the host fits those counts (with Klipper's own code for sensors
  that sample at a fixed rate, as for an ADXL345) to find the time of every sample. The rate is
  that of the chip's own clock, which neither the head nor the xBuddy knows.
- The axes are mapped as Prusa's firmware maps them: the chip is upright in the head, its x is
  the X of the printer, its z the Y, and its y points down. `axes_map` changes that.

What to keep in mind:

- One step of a reading is 38mm/s² (3.9mg), as with an ADXL345 — but the range is ±2g, of which
  gravity takes one on Z. A head that shakes harder is recorded as shaking at 2g. The console
  says so at the end of a recording that has such samples (and `clipped` counts them): repeat it
  with a lower `accel_per_hz`.
- The time of a sample is known to about one sample period (0.6ms). In the first half second
  of a recording the rate is still being found and times are off by up to a few ms, as with
  Klipper's other accelerometers.
- Samples that are lost (a fifo read that failed, or a head that was not read for 80ms) shift
  the times of the samples after them. Both are counted (`overflows`, `errors`) and logged.
- With both streams on, the RS-485 bus is busy nearly all the time, and the load cell samples
  reach the host in smaller messages (two full messages of samples do not fit in the transmit
  buffer of a serial console). Probing during a recording has not been tried.

## Telemetry

`coreone/telemetry/` has what it takes to watch a printer over days in Grafana: a collector
(`klipper_telemetry.py`), a dashboard, and a `docker-compose.yml` for InfluxDB and Grafana. See
`coreone/telemetry/README.md`.

- The collector is not a part of Klipper. It reads the status of the printer objects through
  Klipper's API socket once a second, as a web interface does, and writes them as InfluxDB line
  protocol: to an InfluxDB server, as UDP datagrams, or to the metric handler that comes with
  Prusa's firmware — a printer with Klipper and printers with Prusa's firmware can then be
  compared in one database. It needs Python 3 and nothing else, and no Moonraker.
- What Klipper adds for it is in the status of [`indx_head`](#commands) (errors on the bus and
  how long the head takes to answer) and of [`indx_toolchanger`](#commands-1) (counts, and the
  times of the last tool change). The collector writes each tool change once, as an event.
- The samples of the load cell and of the accelerometer are not recorded, only what
  `load_cell_probe` reports of them once a second.
- A password or a token for the database is read from the environment of the collector. There
  is none in this repository and none goes on a command line.

What to keep in mind:

- `bus_response_time` is the time from the end of the request to the end of the answer as the
  xBuddy sees it: it has the length of the answer in it (a fifo read with samples is longer than
  a status read) and, by up to some tens of microseconds, the time the interrupt took. The
  timeout of a request is `response_timeout` (10ms); an answer that is complete just as that
  runs out is still taken, so a value can be a little over it.
- The micro-controller forgets the longest answer when it is asked. A second program that sends
  `query_indx_head_stats` takes values away from Klipper's own record.
- Whether the numbers of a real head look like the simulated ones is not known: see below.

## Testing

Everything below runs without a printer. The SD card tests need a **case-sensitive
temporary directory** so `later.gcode` and `LATER.GCODE` are separate files. If necessary,
set `TMPDIR` to a writable directory on a case-sensitive volume. See the
[test instructions](../test/indx/README.md).

- `indx_proto_test.c` — the Modbus framing, CRC and FIFO parsing of the micro-controller code.
- `prusa_xcheck` — the same code, and the register packing of `indx_head.py`, against **Prusa's own
  Modbus server, register structs and FIFO encoder** compiled for the host from a
  Prusa-Firmware-Buddy checkout. This is what guards against a misread protocol and against a
  future Prusa firmware moving registers.
- `hotend_model_test.py` — the hotend temperature model: the test cases of Prusa's firmware for
  the thermal model, the terms of the compensation one by one, and the model as it runs in klippy
  against a calculated nozzle (a print with retractions, fan and fast extrusion; tools and
  filaments; wrong and unknown filaments; a stuck reading; a nozzle that falls off).
- `prusa_model_xcheck` — the same model against **Prusa's own code**: the compensation and the
  thermal model of a Prusa-Firmware-Buddy checkout are compiled for the host and run through some
  60000 steps of random histories next to the port. The two agree to within what 32 bit floats
  lose. The filament table and the thresholds are compared with the sources as well.
- `telemetry_test.py` — the collector by itself: the line protocol, the framing for Prusa's
  metric handler (compared with the strings in the handler's source, with a checkout), writes
  over HTTP with a server that is away for a while or does not answer, and a Klipper that restarts.
- `tool_mapping_test.py` — the tables of the tool mapping and of the spool joins: what a mapping
  does to the one it takes a tool from, chains of joins, loops, a spool taken out of a chain.
  With `[indx_nozzles]` (`nozzles_test.py`'s fakes): a join to a tool with another nozzle than
  `M862.1` asked for is declined before anything moves (also the second link of a chain, and
  with a mapping that was there before), goes on under `check: warn` and `off`, and a spare
  that fits takes over.
- `prusa_join_xcheck` — the spool joins against **Prusa's own code**: the functions are cut out
  of `spool_join.cpp`, compiled for the host and given 20000 random operations (add, take a
  spool out, remove a chain, reset) next to the port. After each one the two have to hold the
  same joins.
- `heater_selftest_test.py` — the logic of the heater self-test against calculated heaters, with
  a clock of its own: a good nozzle and a good bed, a hot start (cooldown, and a heater that
  does not cool down), too little and too much coil current, a heater that is dead, one that
  is weak, one that is slow, a runaway, a nozzle that leaves the head, a temperature that is
  disturbed while it settles, beds that end below and above the window.
- `screen_ui_test.py` — the screen. The graphical status screen draws, through its real drawing
  code, into a frame buffer that stands in for the micro-controller and the panel: every state
  above, every pixel drawn and none drawn twice, a screen that is updated bit by bit identical to
  one drawn from nothing, no text cut, and a printer without a tool changer pixel for pixel where
  its widgets were. The menu is run by Klipper's own menu code and clicked line by line against a
  model of the tool changer. `--preview DIR` writes pictures of the screens.
- `run_sim_test.py` — klippy and a Linux-process micro-controller against a simulated head:
  start-up through the bootloader, heating and target refresh, fan, nozzle query, LEDs, load cell
  timing over a head clock wrap, the accelerometer (a vibration and a push of known frequency
  and time, from a chip whose clock is off by 1.3%, lost reads, a head that shakes beyond 2g),
  taps, injected bus errors, emergency stop, firmware restart, host
  restart, a host that vanishes, a main thread that is kept busy while heating (4.5s without a
  shutdown, and the heater off after 5s of a longer one), host stall while heating, head going
  silent while heating, the head's bus watchdog, requests of one kind failing while others work,
  thermal fault and lock-out. `run_stock_extension_test.py` has the thermal fault of a head on
  the extension board: no lock-out after the `FIRMWARE_RESTART`. `main_stall_test.py` has the
  main thread away for a minute at the clock of the xBuddy, in a time of its own: the heater
  stays off from 5s on.
- `run_toolchanger_test.py` — the same, with a printer: the micro-controller gets simulated motors
  and end stops (`gpio_sim.c`), and `machine_sim.py` models docks that are not quite where they
  are expected, the lock and the nozzles. It reports what a machine would not survive — a head
  that goes sideways through the docks, a nozzle pushed into an occupied dock, a closed head pushed
  onto a nozzle, a nozzle that is carried off with an open lock. Covered: dock calibration (and a
  head that was not put in, a dock that is out of place, `SAVE_CONFIG`), picking, changing and
  parking with return moves, per-tool targets, offsets, the first retraction after a pick, failed
  picks and parks with their retries, restarts with a known, an unknown and a missing nozzle, an
  unknown nozzle sent to an occupied dock (the head has to stop at the nozzle in it, within a
  millimeter, and back out) and to its own, and a nozzle that is lost while a file is printed
  (the print has to pause). That the simulation notices a
  nozzle that is pushed on is checked too, with a nozzle that is told to be another one. The model of the mechanics is a guess from Prusa's sequences: these tests check
  the logic, not the numbers. The hotend model runs along: the compensation that arrives at the
  head and what the head makes of it, the filament of a tool, the extrusion speed as taken from
  the simulated motor (and a retraction that is not counted), parking and picking, a nozzle that
  falls off together with its reading, and a reading that is stuck (shutdown). The screen is there
  as well, as a character display with buttons that the test presses: a tool is picked and parked
  and a dock calibration started and given up from the menu, a tool without a dock and a tool
  change during a calibration are refused, and the filament follows the tool in the head.
  The nozzle cleaner: `machine_sim.py` has the bin, its wall and the brush, counts what is
  purged into the bin and the strokes over the brush, and reports a nozzle that goes through
  the wall or purges somewhere else. Covered: every sequence and its way in and out, the offset
  of the tool, a flexible filament, the cleaning before a measurement with its temperatures
  (purged hot, wiped soft, cooled for probing), `INDX_CLEAN_TOOLS`, and what is refused.
  Tool mapping and spool join: mapped `T` and `M104 T`, a tool without a mapping, the commands
  of the menu (which are not mapped), a join with a mapping that is stored but switched off, in
  the middle of a move sequence — the old tool parked cold, the new one picked with its target,
  purged into the bin and back at the place and the extruder position of the print, with an
  `unload_gcode` — a second join down the chain, no join, and the resets.
  The heater self-test: the simulated head got a coil current, a heater that can be weak and a
  heatbreak fan that can stall, and a bed is simulated next to it (a heater pin, and a
  temperature that the test calculates from the power Klipper puts on it). Covered: a pass of
  both with a hot nozzle to begin with (fan, cooldown, 290°C, off), too much and too little
  current, a stalled fan (the heater is never switched on), a weak heater (the model's runaway
  becomes the result and Klipper stays up), a weak and a dead bed, a tool picked for the test,
  and a nozzle that is pulled off while it heats.
- `run_homing_test.py` — precise homing, on the same simulated machine. Its motors
  (`gpio_sim.c`) are as real ones in what matters for homing against a frame: a motor that a
  stop holds up does not lose the step but stays behind and pushes, with more than half an
  electrical cycle between it and the head it skips a whole cycle, and its stall line rises when
  the push grows within a few steps (a head that rides along one stop is no stall at the other).
  The test has stalls noted up to a quarter of a cycle late, and drivers that keep their phase
  over a restart of Klipper as far as the simulated micro-controller does. Covered: a printer
  without a calibration (which homes coarsely and says so), `COREXY_HOME_MEASURE` with and
  without late stalls, the calibration and `SAVE_CONFIG`, precise homes from all over the bed
  that put the head on the same motor step every time while coarse homes of the same machine
  are some tenths of a millimeter apart, belts that skipped by whole cycles under a home that
  is then made precise, a home that is too far off for that, a measurement that fails and is
  tried again, and a dock that is measured and a tool that is fetched from it and put back with
  `G28` as the precise home, and a head that the home of X moves along its stop by up to three
  cycles each time (as on the printer: the homes stay precise, and coarse ones as close to each
  other as without). The dock is measured with that on: a home after it would put it
  millimeters off (7 mm in the test), so the test has there be none. A position that is too far
  off for `COARSE=0` is made precise with `SEARCH=1`. Last, stops that one motor finds elsewhere than two (the simulated
  frame moves them while klippy measures: one 2 mm further, one 3.5 mm nearer of 8 mm): the
  calibration finds them, says where, and the homes after it are precise again, with a position
  that counts from those stops. Motors that are switched on pull a head that was put into a dock by
  hand to the phase of their drivers, as real ones do: at most 0.16 mm on the printer, four
  times that with the coarse motors of the simulated machine, so the test puts its dock where
  the head stays.
- `run_bed_test` — the same machine with a bed that ends where the sheet of a Core One with
  INDX does and that is tilted, bowed and twisted, 0.58 mm from its lowest point to its
  highest. Z is not homed with an empty head (the simulated machine reports a bed that is
  moved up into one). A home raises Z before anything else moves and homes it with the nozzle
  at Prusa's place for that, also when it starts with the nozzle on the bed (the machine
  reports a nozzle that is moved over the bed while it is pushed into it) and with a tool
  whose nozzle sits lower. `BED_MESH_CALIBRATE` with seven by seven points came out within
  0.01 mm of the bed, and with that mesh the nozzle of either of two tools was within 0.01 mm
  of its height at eleven places, on the probed points and between them; without the mesh it
  is not. A probe beside the bed ends with an error.
- `run_filament_test.py` — the same machine with filament in a nozzle. The model is a simple
  one: filament flows from a nozzle above 170°C; what is pushed out lands in the waste bin, on
  the bed (or on what was printed there), or in the air, which the machine reports; a part of
  what comes out into the air stays on the nozzle, a hot nozzle that is not retracted oozes,
  the brush takes off half of a soft blob with each pass, and a blob that has set makes the
  nozzle longer for the bed. Checked: nothing is extruded into a cold nozzle; `G12 S20` purges
  25 mm into the bin; more passes over the brush leave less; a retraction stops the oozing;
  with a blob that has set, Z homes off by the height of that blob, and after
  `INDX_CLEAN_NOZZLE FOR_PROBING=1` it homes where a clean nozzle does, hot and cold.
- `run_print_test.py` — **a print with two tools, from a file that PrusaSlicer made** with the
  profile of `coreone/slicer` (`print_two_tools.gcode`: two boxes of three layers side by side,
  a tool change in each layer). klippy prints it from the virtual SD card on the simulated
  machine with a bed that heats and is not flat: home, mesh, the first tool primed in the
  bin, the layers, the end. The test reads the file for what each tool prints and purges and
  compares that with what came out of which nozzle where: each tool printed its box and no
  other place, the first layer is as high over the bed as it was sliced, the purges are in the
  bin and nothing is anywhere else, and the printer ends with all nozzles in their docks,
  heaters and motors off. The same file goes through klippy's batch mode in `run_tests.sh`,
  where an unknown command or an error is a failure.
- `run_filament_sensor_test.py` — the machine with a simulated extension board on the bus of
  the head, and on it the filament sensors of the tools, four of them of the opposite polarity.
  The board is asked at the pace that is set while the head is polled, without a failed request
  to the head; the sensors are calibrated with filament and without, and keep that over a
  `SAVE_CONFIG`; a filament that is pulled out is forgotten by `[filaments]`; with a board
  that does not answer, the head waits for its turn everywhere but in a probing move; a runout
  of the tool that prints pauses the print, again after a `RESUME` without filament, and not
  for another tool or without a print; with a joined spool the other tool takes over and the
  print ends; a sensor that is switched off stops nothing; a host that streams a print is told
  to stop, and moves that are typed are not paused; and with the requests through the
  micro-controller switched off (a firmware from before them) the sensors are those of the
  start.
- `prusa_sweep_xcheck` — the analysis of a sweep and the sequence of sweeps against **Prusa's own
  code**, cut out of `contactless_offset.cpp` and compiled for the host: made-up sweeps (signal
  shapes, noise, drift, delays, clipped and missing passes) through both, pass by pass and as a
  whole; and some thousand measurements with made-up sweep results, where both have to ask for
  the same sweeps in the same order and come to the same end.
- `prusa_cyphal_xcheck` — `cyphal_can.py` against **Prusa's libcanard and the message code that
  Prusa's build generates** from its DSDL files: frames and transfers in both directions (single
  and multi frame, interleaved, with a frame missing), every message type used here, and the node
  ids, port numbers and sizes of the firmware. Needs `nnvg` (the python package `nunavut`).
- `run_tool_offset_test.py` — the simulated machine again, with a bed that the nozzle can touch
  (the load cell feels it), nozzles that are not where the head is, and `sensor_sim.py`: a tool
  offset sensor as its sources describe it, on the CAN FD port of the micro-controller, with a
  coil that sees the simulated nozzle pass, a delay, and a clock that is off. Covered: node id
  allocation and start through the bootloader (one that starts by itself, one that waits, one
  without firmware), the heartbeat watch of the sensor, a sensor that is unplugged and back; Z
  homing with the nozzle; a measurement (with the heaters off for the sweeps and on again after,
  and the sensor switched off at the end), lost sample frames, a nozzle that is too hot; a
  calibration of three tools with a hot nozzle to begin with (cooled with the fan), after which
  the same g-code position is the same place for every nozzle and Z homes to the same height
  with each of them; the same with the nozzles cleaned first (`CLEAN=1`); `SAVE_CONFIG`; a nozzle that is far off and fine in the second pass; and a
  sensor that vanishes in the middle (nothing changed, head out of the way). Like the model of
  the docks, the bed, the coil and their numbers are made up: this checks the logic and the
  arithmetic. In it the nozzles come out to within 0.01mm of each other's true positions and
  the sensor to within 0.02mm of where it is, once the error of the simulated homing is taken
  off (the analysis, like the firmware's, puts a peak that is not in the middle of a short
  sweep up to 0.02mm off — the same for every nozzle).
  One scenario runs the telemetry collector against this klippy while the nozzle heats and the
  tools change, and checks the record: the tool changes as events with their times, the
  temperatures, the reports and answer times of the bus, and that every measurement and field
  that the Grafana dashboard asks for is there.
  A simulation is not a real-time system: a load cell probe that is aborted because samples
  came late is repeated by the test (and counted in its output), and the calibration repeats
  such a tool by itself (`tool_retries`). The simulated sensor takes its samples late when its
  process is kept waiting, of a nozzle that has moved on by a millimeter in 50ms. Each such
  sample is then worked out for where the nozzle was when it was due; one measurement runs with
  a sensor that is held up on purpose every 0.3s, and has to come out as the others.
- `run_stock_sensor_test.py` — the same machine and the same calibration, with the sensor
  **behind the simulated extension board on stock firmware** (`extension_sim.py` queues what
  the sensor streams, as Prusa's board does, and halts when its queue of 512 bytes overflows):
  klippy answers the board's request for the digest as it starts; the sensor streams with
  nothing moving - for three seconds, where its own word on its pace is taken, and for nine,
  where the reads show that the simulated sensor's clock is off and give the real pace to
  half a percent, with a sensor that tells a period and with one that tells a frequency; a
  frame that the board loses and a board that hands nothing out are errors; a nozzle is
  measured to the same tolerance as with the sensor on Klipper's own CAN port, also with frames
  lost on the way; three tools are calibrated; and after an emergency stop in the middle of a
  stream the micro-controller stops the sensor. A sensor that started without its answer
  reaching klippy is stopped; for one that can not be told to stop the queue is read on, no
  other stream starts, and it is stopped when it answers again; a
  sensor that streams as klippy starts is stopped, and a `FIRMWARE_RESTART` in the middle of
  a stream stops it first. The queue of the board never
  holds more than five frames, and the head sees no failed request.
- `run_emu_test.py` (`run_tests.sh --emu`) — **the firmware of the two boards, as it is built for
  them, in an emulated chip.** Everything above reaches the head and the sensor through drivers
  of the Linux micro-controller; the drivers of the printer (`src/stm32/puppybus.c`: USART6 with
  DMA and the RS-485 direction pin; `src/stm32/canfd_port.c`: FDCAN1) only run here. The ARM code
  is executed instruction by instruction against models of the peripherals' registers
  (`stm32_emu.py`), in a virtual time that follows the clock setup the firmware made. The
  simulated head sits on a modeled RS-485 bus, the simulated sensor on a modeled CAN bus with
  arbitration, acknowledge, error frames and error counters, and a modeled USB host enumerates
  the extension board. The models complain about what hardware would not forgive: a bus driven
  by two sides, a wrong baud rate or bit timing, a peripheral without clock or pins, registers
  written when they must not be, an overrun, a stack that overflows. Covered for the xBuddy:
  start-up; the bus as configured (230137 baud for the 230400 asked for); the blocking transfers
  of the flashing commands; polling a head with load cell stream, heater refresh and 94000
  steps per second of stepper load at the same time, with no sample lost; the accelerometer
  stream next to it, sample for sample what was on the bus and counted at the right fifo read;
  when the driver takes and releases the bus around a request; a request of the host to the
  extension board between the requests to the head (its answer as it was on the bus, a refused
  one, a device that is not there, two at once) with every sample of the head still arriving;
  an answer of the board of 249 bytes (the samples of the tool offset sensor), twenty of them:
  every one reaches the host whole, in pieces, with the clock of its request; the head waits
  14.5 ms for its turn at most and loses nothing; the bus is quiet for 0.3 ms or more before
  the board is asked and after it has answered; and the final request - made once, 0.15 s after the host
  renewed it last, whatever else the host asks the board, not at all when it was taken back,
  and after a shutdown right behind the write that turns the heater off;
  bus errors, a silent head, and a shutdown at two dozen
  points of a transfer. For the extension board: USB enumeration and hosts that poll at
  different paces; the bit timing, which is register for register the one Prusa's firmware sets
  on the same board; frames of every length both ways, with the noted arrival time within a
  microsecond of the end of the frame; random traffic with destroyed frames; overflow; a bus
  with nobody on it; bus off and the way back; the transceiver pin; and the sensor streaming
  samples. The models are written from the reference manuals by the same reading that wrote the
  drivers — see the notes on it below.
- `prusa_hal_xcheck.py` — the second opinion on those models: **code that works on the real
  boards, run in the same emulated chips.** For the extension board that is the CAN FD driver
  and the clock setup of Prusa's own firmware for it (`hal_pub.cpp`, `hal_clock.cpp`, on ST's
  HAL), compiled unchanged; for the xBuddy, ST's HAL drivers for the USART and its DMA streams
  with the settings of Prusa's firmware. The models must carry their traffic and must find no
  fault with them, and the registers that the drivers of this port leave behind are compared
  with theirs (bit timing, frame format, filters and fifo mode of the CAN controller; baud
  rate, frame format, DMA streams and channel of the USART; the pins).

## Not yet verified on hardware

This section was written before a printer ran the code and has grown with the first one. It is
kept as a record with its dates: the first list is of 2026-12-10 and 11, the second one of what
came after to 2026-12-13, the third one of 2026-12-18 and 19, the fourth one of 2026-12-15 and
23, and the paragraphs behind them say
what is open — on the first printer, or on any other one.

A first printer (a Core One with INDX, 2026-12-10, its extension board on stock firmware) has
run this much, cold and without filament:

- **The bus and the head.** `[stock_extension]` starts the board and powers the head at every
  start of Klipper. The head starts, reports its readings and is polled at 2ms without timeouts,
  bad frames or exceptions, at an answer time of just under 3ms. That covers the direction
  switching and the DMA mapping below as far as an idle head goes, and the reset polarity of PE9
  on that xBuddy. The longest answer is 23ms, once after each start and with no error counted:
  where that comes from is open. The LED follows its command. The load cell stream arrives at
  the expected 366 samples per second, and its reading goes *down* when the empty head is
  pressed upward.
- **The screen**: the graphical status screen comes up, and the knob is read
  (`click_pin: ^!PG3`). With `encoder_pins: ^PD13, ^PD12` it turned the wrong way; the printer
  now runs `^PD12, ^PD13`.
- **Motion**: the drivers of X, Y and Z over SPI, the directions and the steps
  (`full_steps_per_rotation: 400` and `rotation_distance: 31.5` for X and Y;
  `rotation_distance: 8` for Z, where a positive move takes the bed down).
- **Homing X and Y against the frame**, with two things that the config has to see to. The
  stall outputs of the drivers are open drain and read as triggered until `diag1_pushpull` is
  set (`driver_DIAG1_PUSHPULL: 1` in the sections of the two drivers; it was a `SET_TMC_FIELD`
  after start-up at first, which leaves a second in which a home goes wrong - see
  [A start from anywhere](#a-start-from-anywhere)). And the drivers run on a 16MHz clock where Klipper's
  `tmc2130.py` reckons with 13.2MHz: `coolstep_threshold` and every other speed of the driver
  are off by 21% unless they are corrected by hand. With stall detection that works above
  about 40mm/s and a homing speed of 50mm/s, homes that start in the middle of the bed repeat
  within 0.2 to 0.5mm. A home that starts a few millimeters from the frame can be a millimeter
  off.
- **The tool changer, as far as one tool.** The direction of the lock. Dock calibration of all
  eight docks: the stall in the dock is noted at `calibration_current`, a dock that was measured
  twice with its screws tight came out 0.15mm apart, and the docks are 0.7mm from Prusa's
  nominal positions on average and up to 1.6mm, which takes a larger `dock_tolerance` than the
  default. One pick and one park of a tool, with the nozzle detection reading right each time.
  A later pick failed twice, after a home that had started close to the frame: see
  [Precise homing](#precise-homing).
- **A dock measured with precise homing, and picks from it: all four failed.** Dock 0 came out
  at 4.36, -27.82 and at 4.36, -27.90 (2.4mm and 1.1mm from Prusa's default, which Prusa's
  firmware would refuse), with tight and with loosened screws. At 20mm/s the open head stood 2
  to 3mm short of its seat; at 50mm/s it met the nozzle to one side, one motor stalled and the
  other one took the head 3.9mm sideways. The steps that a home loses (below) explain the
  place: the dock calibration now does without a home, see
  [Dock calibration](#dock-calibration).
- **The eight docks measured without a home, and a pick and a park of every tool.** Dock 0 came
  out at 3.10, -29.00: 1.26mm (eight cycles of a motor) and 1.10mm from where the home had put
  it, and the open head, driven there at 20mm/s, sat on the nozzle as it does when it is pushed
  in by hand. All eight docks were found at the first try and are within 1.1mm of Prusa's
  positions (X: +1.10, +0.63, +1.10, +0.79, +0.63, +0.31, +0.47 and -0.16mm; Y: 0.00, +0.11,
  +0.62, +0.26, +0.25, +0.83, +0.63 and +1.06mm - the row of docks and the gantry are 1mm out
  of square over its length, as the measurements with a home had it as well). With the screws
  loosened by a turn, each of the eight tools was picked and parked four times at
  `dock_speed: 20` and once at `dock_speed: 50` (a pick in 4 seconds, a park in 3.5): eighty
  moves into a dock, none of them tried twice, and the nozzle detection read right every time.
- **A home that starts in front of the last dock is not safe**: seen in time, not tried. The
  home goes back (Y) first, as that of Prusa's firmware does on this printer
  (`HOME_Y_BEFORE_X`), the waste bin is beside that dock and the back of the printer behind it,
  and Prusa's firmware steps 40mm aside there before it homes ("to avoid hardware collision
  with motor during homing"). The tool changer did the same before a home after a dock
  measurement or a change that failed there - but the head also rested in front of that dock
  after the last tool was parked, and a first home after a restart, or once the motors have
  timed out, is an ordinary `G28`. A tool change no longer leaves the head there: see
  [What to keep in mind](#what-to-keep-in-mind).
- **The measurement of precise homing** (`COREXY_HOME_MEASURE`, 16 pairs of moves, at 50mm/s
  of belt with 0.55A and `sgt` -2 on the motor that measures and 0.9A on the one that holds).
  Every stall was noted, no step was lost, and from one home the numbers of each direction
  were within half a cycle (33 of 64 steps), in three steps of a full step. Two coarse homes,
  one from the middle of the bed and one from 5mm, gave numbers that differ by exactly five
  cycles of one motor and one of the other: the homes were 0.6mm and 0.9mm apart, and the
  measurement saw the same frame from both.
- **The calibration of precise homing**, twice (five and six passes, two and a half minutes,
  no measurement that had to be made again): the two came out 0.03 of a cycle apart, 0.01mm
  of belt, from two different coarse homes.
- **Precise homes**: six `G28` from all over the bed. All ended precise, with both points in
  agreement - but only with `max_error` at 2.5, and one of them homed twice. The coarse home
  was the reason: the back stop was between less than 2.1 and 5.5mm from the origin point over
  24 homes, and the left one between 4.7 and 6.2mm. With the order turned around (X, then Y;
  4 homes) the back stop was at 4.4 to 4.6mm and the left one at 5.1 to 5.9mm: the home of X
  moves Y, by up to 3.4mm. The first axis homes again after the second since
  (`home_first_again`). **A home loses steps:** two `G28` in a row ended at the same position
  to the microstep, with the step count of one motor 16 cycles (1024 steps, 5mm of belt) from
  where it was and the other one where it was. Whatever counts steps through a home is off by
  that. With `home_first_again`, four measured homes and six `G28` from all over the bed had
  the back stop at 4.4 to 4.6mm and the left one at 5.2 to 6.3mm, and the six `G28` all ended
  precise at the first try with `max_error` at its default of 1mm. Whether a precise home puts
  the head at the same place each time was not checked against anything but the method itself.

Up to there nothing had been heated, Z had not been homed and no filament had moved. Since then,
to 2026-12-13, the same printer has also run:

- **Heat, Z and the mesh.** The nozzle and the bed heated, Z homed with the nozzle, cold and
  hot, and the mesh probed: see [Z homing and bed leveling](#z-homing-and-bed-leveling).
- **The extruder and the filament.** Its direction, a load and an unload after Prusa's
  sequences, and the [filament sensors](#filament-sensors) read while Klipper runs, with a
  firmware on the xBuddy that asks the extension board between two requests to the head.
- **The nozzle cleaner**: the way into the bin, the brush and a hot purge, at 20 mm/s first
  and in prints since.
- **The tool offset sensor and the tool offsets**: the sensor behind the stock firmware of the
  extension board, and the calibration of four tools in X, Y and Z, which repeats to about
  0.01 mm: see [the sensor](#the-sensor).
- **Prints from PrusaSlicer** with two tools and with four, with
  [automatic retraction](#automatic-retraction): see
  [Printing from PrusaSlicer](#printing-from-prusaslicer).
- **The screen**: the status screen through whole prints.
- **The fans and the lights of the extension board**, switched while Klipper runs and the
  head is polled: see [Head power](#head-power).

On 2026-12-18 and 19 the same printer ran:

- **The guided self-test and the heater test**: all five checks passed, and the heaters passed
  once the nozzle's target was below its limit (the first try, at 290 °C, shut Klipper down at
  290.1 °C): see [Self-test](#self-test) and [Heater self-test](#heater-self-test).
- **The guided calibration**, all nine steps from the printer's own screen in about an hour and
  a half with eight tools: homing, the eight docks, the tool changes, the bed, the filament
  sensors, the waste bin, the bed heater, the offsets of all eight nozzles and the input shaper.
  The home before the last step failed once and worked when it was tried again; the reason was
  the calibration of precise homing of that morning (see [Precise homing](#precise-homing)).
- **The calibration of precise homing over five homes**, and 18 homes after it, all at the first
  try (nine with `max_error` 1, nine with 1.5).
- **Z homing at 8 mm/s** (`homing_speed`), with the force at contact measured at speeds from
  1.2 to 12 mm/s: see [Z homing and bed leveling](#z-homing-and-bed-leveling).
- **The search for the parts that not every printer has**: the tool offset sensor was found.

And on 2026-12-15 and 23:

- **A filament runout**, with the filament cut at the inlet in the middle of a print: with `M600`
  (paused, unloaded and at its question 28 s after the sensor was empty, then loaded by hand and
  resumed), and with a joined spool.
- **Tool mapping**: a print with two tools, with the first tool of the file taken from dock 2.
- **A spool join** in the middle of a layer, by command and by a runout: 34 s each from the
  start of the join to the end of the purge. See
  [A spool join on a runout](#a-spool-join-on-a-runout).

Not run on the printer at all: the hotend temperature model and its runaway check, the telemetry
collector, and an extension board on this fork's firmware with a head or a tool offset sensor on
it. One print stopped when the USB link to the xBuddy dropped (a cable of 3 m); with
another cable the same print ran to its end. Since 2026-12-23 one `FIRMWARE_RESTART` brings
Klipper back after a lost link or a micro-controller lost in a home (pull requests 321 and
324): that has unit tests only, and has not run on the printer.

What is in neither list stands as it is below.

The simulated head is written from a reading of Prusa's sources, and the emulated boards
(`run_tests.sh --emu`) from a reading of ST's reference manuals, checked with drivers that are
known to work on the boards as far as those drivers go (`prusa_hal_xcheck.py`). An error in a
reading that the driver shares is not found. They cannot show any of this:

- **RS-485 direction switching.** The driver releases the bus at "transmission complete" with no
  extra delay, and starts transmitting 20µs after enabling the driver. In the emulator the bus
  is released within a microsecond of the last stop bit and nothing collides, a shutdown in
  mid-transfer included. What the transceiver and the head make of those times is not modeled.
- **USART6 DMA mapping** on the xBuddy (DMA2 stream 6 / stream 1, channel 5), shared with nothing
  else in this fork as far as the sources show. Prusa's firmware uses the same streams and
  channel for the same bus (`hal_msp.cpp`); the cross-check compares them.
- **The xBuddy with its USB console.** The emulated xBuddy image talks to the host through
  USART1, as there is no model of the F4's USB: the interrupt load of the real console is not
  in those tests.
- **The bus is shared with the extension board.** Its Klipper firmware must leave its RS-485
  transceiver in receive. The head is assumed to be wired to the same bus through that board.
- **Head power and reset.** `mmu_power` on the extension board's I/O expander (the
  board's own Klipper firmware has not powered a head yet; `[stock_extension]` has), and the
  power-on state of PE9.
- **All timing**: the head's response times, 2ms polling next to a 100ms status read, the 10ms
  response timeout, load cell sample jitter, the 250ms safe-state timeout.
- **The reset fallback** after a shutdown (the Linux micro-controller used for the tests has no
  GPIO).
- **Load cell scale and polarity**, probing accuracy, and any filter settings.
- **The bootloader** of a real head. It is emulated from Prusa's client code; the real one is a
  binary.
- Whether a head with a latched thermal fault refuses to heat by itself, and that a head
  without power forgets such a fault (read from Prusa's sources, and simulated that way).
- The head's 900ms bus watchdog (read from the sources, emulated in the simulator).
- How fast the head answers. The xBuddy releases the bus and arms its receiver from an interrupt
  that other code can delay by 100µs or so; a head that answers faster than that loses the start
  of its response.
- A lost status or config frame during a probe delays the load cell samples by the response
  timeout, which is about as long as `trigger_analog` waits for samples: the probe may abort with a
  `MONITOR` error. Lost frames should be rare; if they are not, `response_timeout` wants tuning
  against the head's real response time.

- **The accelerometer**: how the chip sits in the head (taken from a comment in Prusa's
  sources), the rate of a real chip, and whether the bus keeps up with both streams of a real
  head, which answers slower than the simulated one.

Of the tool changer, one printer has shown that it works with the numbers below (the direction
of the lock, the stall in the dock, picks and parks of all eight tools, and 886 tool changes in
one print). What they are worth on another printer is open:

- **Every distance, speed and current of the lock and the docks.** They are Prusa's constants for
  the Core One, read from the sources, applied through Klipper's motion code instead of Marlin's.
- **The direction of the lock** (extruding closes it) depends on the extruder's `dir_pin`, which
  has to be the one of a working extruder.
- **The lock moves themselves**: they run with their own acceleration (`lock_accel`) and with the
  motor current changed through the TMC driver while the motor stands still.
- **The stall in the dock** during calibration relies on the sensorless homing of the printer
  configuration working at `calibration_current` and `calibration_speed`, over a 12mm move. Prusa
  tunes its own stall detection for this move; here it is whatever the Y end stop is configured
  to be.
- **The check that a dock is free**: that the stall detection of the Y end stop notices a nozzle
  that meets another one, at the homing speed and over the 28.6mm of that move, before something
  gives; where the two meet (the simulation assumes 11mm in front of the parking position); and
  that a head with a nozzle goes into an empty dock without tripping it. Prusa's sources carry a
  note that this move is yet to be tried on hardware with lower currents and speeds
  (`bump_current`, `bump_speed`).
- **Nozzle detection in and near a dock**, and how long the head needs for it.

Of precise homing, the measurement, the calibration and precise homes have run (see above).
What is open:

- **How often a home has to be made again** with `max_error` at its default. With 1 mm (the
  default until 2026-12-19) none of six did at first, then two of two that started at the origin
  point did (once each); after a calibration that had put a stop 1.3 mm off, one home in three
  failed (2026-12-18). After the calibration over five homes, 18 homes in a row needed no second
  try, nine of them with 1.5 mm, the default since. On another printer this is open.
- **Z on another printer.** The first printer homes Z and probes its mesh with the settings in
  [Z homing and bed leveling](#z-homing-and-bed-leveling), which also has the order to try
  things in. The simulated bed is stiff and cold, and its load cell is as good as its numbers:
  what a real nozzle with filament on it, a sheet that is not there, a bed that heats up or a
  load cell that drifts do to a probe is not in it, and was seen on that one printer only.
- **A home from the last dock.** With a nozzle in the head the way back is through the front wall
  of the waste bin. In front of the dock the step to the side of `safe_start` makes the way free;
  in the dock it can not. A tool change that is cut short in there (an emergency stop, the power)
  is on record, and nothing homes until the head was pushed out
  ([Dock calibration](#dock-calibration)). A head that got into that dock some other
  way, moved by hand with the motors off, is on no record: a `G28` does not know where the head
  is. (Simulated only.)
- **Tool changes at speed**: five rounds over all tools worked, the last one at 50 mm/s, which
  is as fast as the `max_velocity` of the bring-up lets it. Prusa's
  firmware goes into a dock at 100 mm/s and homes at 70 mm/s with a stall sensitivity of -2 on
  both motors and 1250 mm/s² ; the first printer is at 20, 50, 0 and -1, and 500.
- **A check of the gantry against the row of docks**, as Prusa's firmware has it
  (`indx_gantry_squareness.cpp`: the empty head stalls in the first and in the last dock, and
  more than 0.5 mm between the two is for the user to set right). The docks of the first
  printer are 1.06 mm apart in Y from the first to the last.
- **A check of a precise home against something else**: a dial gauge, or the docks.
- **Stall detection with one motor**, which the method stands on: over two calibrations and
  some forty homes every stall was noted, and the numbers of one direction were up to half a
  cycle and a step apart, which is as much as two measurements in a row may differ.
  Prusa's firmware calibrates the sensitivity for these moves on every printer (and tries
  -6 to -4 at 70mm/s where it homes with -2); here it is what the config sets.
- **The phase** that Klipper has for a motor (read from the driver's MSCNT when the motor is
  enabled and after every homing move) against where the motor stands, and the direction that
  goes with `dir_pin`. That two homes came out whole cycles apart speaks for it.
- **How much a real coarse home is off.** It has to stay within `max_error` of the home of the
  calibration. On the first printer Y was within 0.2 mm when it homed last (14 homes) and up
  to 3.4 mm off when it homed first; X was within 1.6 mm, whenever it homed (38 homes).
- The simulated motors skip by whole cycles and are stopped dead by the frame. Belts that
  stretch, a frame that gives, and a motor that bounces back are not in the model, other than
  as stops that are somewhere else for one motor and a head that the home of X moves by a
  number of cycles that the test sets.
- Whether the head survives a heater that is switched on right after a pick, as Prusa's firmware
  does it.
- The coordinates: the default dock positions are only right for a configuration with Prusa's
  origin.

Of the tool mapping and the spool join, the tables are Prusa's (and checked against Prusa's
code), and a mapped print and two joins with PLA went well on the first printer. Open:

- **How the seam of a join looks up close**: it was only seen on the camera in the chamber, which
  shows no flaw. The return is a straight move over the print at the height of the lift.
- **A join that fails** on a printer, and a join with other materials than PLA.

Of the filament sensors:

- **The register.** The board of the first printer reports the eight sensors where Prusa's
  sources of 2026 have them.
- **The request between the requests to the head** (`indx_head_aux_request`) on a real bus:
  it is on the first printer since 2026-12-11, and prints run with it. What the exchange does
  to the load cell samples was not measured.
- **A runout that only pauses** (`PAUSE`, no `runout_gcode`): where the head is then, and what
  the `PAUSE` of the printer configuration does there.

Of printing from PrusaSlicer, the first printer has printed PLA with up to eight tools, at the
speeds of the profile as well (see [Printing from PrusaSlicer](#printing-from-prusaslicer)). The
simulated print shows that klippy takes the file and that the nozzles end up where the file
sends them, not that plastic sticks. This printer has printed TPU too, with nothing noted about
it. Open on any other printer, and on this one with materials other than PLA:

- **The start**: Z homed and the bed probed with a nozzle that has old filament on it; how
  long the bed and the nozzle take; the prime in the bin.
- **The tool change**: the retraction on the way to the dock, the lock tightened without an
  extrusion (`INDX_FINISH_LOCK`), the purge of 4mm, and the wipe, at the speeds of the profile
  or at whatever the printer configuration allows.
- **The numbers of the profile** that the firmware took from its own tables and that are fixed
  in the g-code here (the retraction of a tool change, the place of the purge).
- **Tool offsets.** A print with several tools is as well aligned as the offsets are. Without
  the tool offset sensor only Z is measured (`XY=0`).

Of the nozzle cleaner, the sequences are Prusa's lists. On the first printer the way into the
bin, the brush and a hot purge ran at 20 mm/s, and prints use them at 50 mm/s. Beyond that:

- **Where the cleaner is.** `origin` is the constant of the firmware for a Core One in Prusa's
  coordinates, and the firmware adds an offset that it measures on every printer. The first
  moves into the bin belong to a slow printer and a hand on the reset button.
- **The speeds.** The sequences ask for 18000 and 21000mm/s, that is: for all the printer
  gives. The firmware limits them by its own maximum feedrates and accelerations; here it is
  `max_velocity` and `max_accel` of the printer configuration, which may be more.
- What 25mm of purge at 4mm/s and the wipes do to a real nozzle, and whether a nozzle is clean
  enough for a Z measurement afterwards — the reason for all of it.
- The temperatures of the cleaning before a measurement are those of Prusa's filament table;
  the times it takes to get from one to the next are not known.

Of the heater self-test, one run on the first printer (2026-12-18) gives the first numbers: the
nozzle of tool 0 got to 280 °C in 12.7 seconds, with 1.90 A through the coil and 280.2 °C at its
highest, and the bed was at 57 °C after its minute at full power. One run of one nozzle is not a
limit for others:

- **The coil current.** The head reports it the way the test reads it (the peak of
  `heater_current` during the test), and the first printer's nozzle took 1.90 A, inside the
  window of 1.7A to 2.5A. Prusa's own sources mark the window as to be tuned; a test that fails
  for 1.6A on a printer that prints well wants another limit, not another nozzle.
- **How fast a real nozzle and a real bed heat.** The simulated nozzle gets from 170°C to
  290°C in four seconds because its constants say so. The 20°C per 5 seconds of the watch and the 60
  seconds to the target are Prusa's; the 2°C per 45 seconds of the bed watch is a number of
  this port, chosen to be quicker than Klipper's `[verify_heater]` for the bed. If the bed of
  the printer has a `check_gain_time` below that, `[verify_heater]` wins and shuts down.
- **Full power on the bed** replaces the control of the bed heater for the time of the test
  and puts it back. With a PID bed the first seconds after the test start from an empty
  integrator.
- The self-test mode of the head: that the heatbreak fan runs in it and reports a speed within
  three seconds.

Of the [heat break fan](#heat-break-fan), only one that turns has been seen. What the head reports
of one that has stopped is read from its firmware's sources, and the pause that follows has not run on a printer.

Of the hotend temperature model, only the arithmetic is verified (the section is not in the
configuration of the first printer):

- **Whether the head's numbers mean what the model takes them for**: the energy counter (µJ, and
  that 94% of it reach the nozzle), the slope of the reading, the fan value. They are read from
  Prusa's sources; the simulated head produces them the way the model expects them.
- **The fit of the model to a real nozzle.** On the simulated nozzle, which is built from the same
  constants, model and reading stay within some 15°C of each other. On a printer nothing is known
  — watch `modelled_temp` against `reference_temp` through heating, a print and cooling before
  relying on the check, and set `runaway_check: False` if it stops prints.
- The position of the extruder motor is taken from Klipper's step history at the time of the
  status read; that this is what Prusa's firmware means by the live position of the motor,
  pressure advance included, is an assumption.
- That the head fades between compensations as its sources say (6 seconds), so that a
  compensation that changes ten times a second does no harm.

Of the tool offset calibration: the first printer measures all eight tools with the sensor behind
the stock firmware of the extension board (`[stock_tool_offset_sensor]`, see
[the sensor](#the-sensor)). The first three points below are about the other way to the sensor,
an extension board on this fork's firmware (`[tool_offset_sensor]`), which has not seen a
sensor; the rest is open on any other printer:

- **The CAN FD port of the extension board** (`src/stm32/canfd_port.c`): FDCAN1 on PB5/PB6 with
  the kernel clock from PLL1Q, 125kbit/s without bit rate switching, as read from Prusa's
  sources for that board. In the emulator the production image sets the same bit timing as
  Prusa's firmware (and the same frame format, filters and fifo mode), and frames leave and
  arrive on a modeled bus. Prusa's own driver for this controller works on the same model. What
  that driver does not use — the error counters, "bus off", emptying the fifos through
  configuration mode — is in the model as the documentation of the Bosch M_CAN core describes
  it. On a real bus, whether a frame leaves or arrives is still not known.
- **What switches the bus on.** Prusa's firmware drives PC15 of the extension board low at
  start-up ("enable"); the sources do not say what it enables. If the sensor stays `offline`,
  try `enable_pin: !extension:PC15` in `[tool_offset_sensor]`.
- **The sensor's side of Cyphal.** The frame format is checked against Prusa's libcanard. The
  behavior of the node — when it asks for an id, what its bootloader expects before it starts the
  application, that it wants a configuration before it reports "operational", the heartbeat it
  watches — is read from the sources of the application and from how the extension board treats
  it. The bootloader is a binary.
- **The signal.** `sensor_sim.py` makes a bump with noise. What the real coil makes of a real
  nozzle (shape, size, how it depends on height and temperature) only decides whether the
  analysis finds it; the analysis itself is Prusa's and checked against Prusa's code. Use
  `INDX_TOOL_OFFSET_MEASURE DUMP=1` and look at the files before trusting a result.
- **Timing.** The sample period is taken from the arrival of the frames; the delay of the samples
  is solved for. With an extension board on this fork's firmware neither was seen on a real bus
  (for the stock firmware see [the sensor](#the-sensor)).
- **The numbers of the machine**: where the sensor is, how high, where its top can be probed,
  and that all of it is within the travel of the printer configuration. They are the Core One
  constants of Prusa's firmware in Prusa's coordinates.
- **Probing with the load cell** on the bed and on the sensor: on the first printer only.
- Whether the sensor needs the "restart" or firmware check that Prusa's extension board
  firmware does when it starts.

Of the screen:

- **The graphical status screen** is on the panel of the first printer, through whole prints.
  Its drawing commands are the ones the screen of this fork already uses, and the amount drawn
  per update is limited the same way; what a tool change every few seconds costs on the bus
  while printing was not measured.
- The menu was run with buttons on a simulated character display. With the knob of the first
  printer little more than "Home all" has been tried.
- The menu and the status layout of the printer configuration (`coreone-host`) were not at hand.
  The **Tools** list is added to the main menu of `menu.cfg`; a configuration with a main menu of
  its own has to link it (`[menu __main __indx]`).

Suggested order on a printer: bus only (`INDX_HEAD_STATUS` with the heater section left out),
temperatures, fan, load cell readings (`LOAD_CELL_DIAGNOSTIC`), `LOAD_CELL_TEST_TAP`, then heating
with a hand on the reset button. For the tool changer: `INDX_HEAD_QUERY_NOZZLE` with and without
a nozzle, the lock moves on their own (`FORCE_MOVE STEPPER=extruder`) with the head held into an
empty dock, dock calibration, `P0` and `T<n>` at reduced `travel_speed` / `dock_speed`. For the temperature
model: first with `runaway_check: False`, and a look at `INDX_HOTEND_MODEL_STATUS` cold, hot,
while extruding and with the fan on. For the tool offsets: `TOOL_OFFSET_SENSOR_STATUS` until the
sensor is `ready`, a `PROBE` on the bed and by hand over the sensor, then
`INDX_TOOL_OFFSET_MEASURE DUMP=1` with a cold, clean nozzle and a look at the files, the same
again to see that it repeats, and only then a calibration (`CLEAN=0` until the cleaner is
known to be where the configuration says).
For the nozzle cleaner: `G12 S90` and `G12 S91` with a cold, empty head and
`SET_VELOCITY_LIMIT VELOCITY=20`, watching the wall of the bin and the brush; then the
sequences one by one, then hot with filament.
For the heater self-test: `INDX_HEATER_SELFTEST NOZZLE=0` and `BED=0` separately, a look at
`heater_current` in `INDX_HEAD_STATUS` while the nozzle heats, and `nozzle_target_temp`
lowered for the first run.
Tool mapping needs nothing but working tool changes; try a spool join with `INDX_SPOOL_JOIN`
by hand over an empty bed before a runout gets to call it.
