# INDX tool head support (work in progress)

Support for the Prusa / Bondtech **INDX** tool head on a Core One: Klipper talks to the head the
way Prusa's firmware does, and the head keeps running its **stock Prusa firmware**.

> ⚠ **Nothing in this document has run on hardware yet.** The code builds for the xBuddy and passes
> its tests against a simulated head (below). The protocol code is also checked against Prusa's own
> sources. Everything electrical and everything about timing on the real bus is unproven — see
> [Not yet verified on hardware](#not-yet-verified-on-hardware) before powering a head with it.

## What works (in simulation)

| Function | How |
|---|---|
| Head start-up | Bootloader handshake (address assignment, fingerprint, start application), fault register read-out |
| Nozzle heater | `heater_pin: indx_head:heater` — Klipper sends the target, the head runs its own control loop |
| Temperatures | `sensor_type: indx_head` — nozzle (compensated or raw), ambient (TPiS), board, MCU |
| Print fan | `pin: indx_head:print_fan`; RPM of both fans reported |
| Load cell | `sensor_type: indx_head` for `[load_cell]` / `[load_cell_probe]`; trigger evaluated on the xBuddy |
| Nozzle presence | `INDX_HEAD_QUERY_NOZZLE` |
| Tool changing | `[indx_toolchanger]`: `T0`…`T7`, `P0`, per-tool temperature targets and offsets — see [Tool changing](#tool-changing) |
| Dock calibration | `INDX_DOCK_CALIBRATE` / `INDX_DOCK_ACCEPT` |
| Head LEDs | `SET_INDX_HEAD_LED` |
| Faults | Thermal faults shut Klipper down and lock the heater out until acknowledged |

## What is not ported

- **Parts of Prusa's tool changer.** Docking, picking and dock calibration are ported (below).
  Not ported: the tool offset calibration (offsets are set by hand), the check that a dock is
  free before an unknown nozzle is parked in it, tool mapping and spool join, the speed limits of
  stealth mode, anything about the nozzle cleaner and waste bin, and the dialogs — an error here
  ends the command (and with it a print) with a message.
- **Hotend temperature compensation.** Prusa's firmware runs a thermal model on the *printer*
  (`indx_hotend_temp_model`) that corrects the head's temperature reading for extrusion rate, fan
  speed and chamber temperature, and uses the same model as a safety check. Here the compensation
  sent to the head is always zero (`set_temperature_compensation()` exists for a later port). Expect
  the reported nozzle temperature to differ from Prusa's firmware while extruding fast or with the
  fan on.
- **Accelerometer** stream of the head.
- The other INDX additions to the printer (per-tool filament sensors, tool-offset sensor). The
  machine differences (motion limits that include the dock area, homing directions) are a matter
  of the printer configuration.
- Updating the head's firmware. Use Prusa's firmware for that.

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
report for the acknowledgment of its first message, about one time in sixteen.

### Safety

The head's heater has no pin on the xBuddy, so Klipper's usual heater protections are rebuilt
around the bus:

- **Host watchdog.** A non-zero heater target must be confirmed by the host within
  `MAX_HEAT_TIME` (3s) or the micro-controller shuts down, exactly like a `heater_pin`. Only the
  heater's own update does that; fan or LED changes do not extend the time.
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
  `watchdog_reset`, which is acknowledged automatically.
- **Thermal faults.** The head stops and resets itself on its own thermal faults and keeps them
  latched. Klipper shuts down when one appears. After a restart the heater stays locked out until
  `INDX_HEAD_CLEAR_FAULTS`, which only unlocks it if the head then reports the fault as gone.
- `[verify_heater]` works as usual, on the temperature reported by the head.

The head runs its own control loop. `control:` / PID settings of the heater section are not used,
and `PID_CALIBRATE` is refused for this heater.

## Configuration

Printer configuration lives outside of this repository (see `FORK.md`). The sections involved:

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
max_temp: ...

[fan]
pin: indx_head:print_fan

[load_cell_probe]
sensor_type: indx_head
# counts_per_gram etc. as for any load cell probe

[temperature_sensor indx_board]
sensor_type: indx_head
indx_head_sensor: board
```

Also needed:

- The head is powered through the extension board: add the `mmu_power` output (bit 2) to
  `enable_bits` of `[tca6408a]`. `[indx_head]` starts the head only after all other sections have
  connected, so the power is on by then.
- Configure `reset_pin`. Without it the only thing that stops the heater when the xBuddy itself
  crashes is the head's own watchdog (above), which has not been confirmed on hardware.
  `reset_pin` should hold the head in reset from power-on. Add `!PE9` to `INITIAL_PINS` in the
  xBuddy build config (on BOM < 37 boards the polarity is the opposite).
- Remove the config sections that used the tool head pins of the Nextruder (heater, thermistor,
  fans, HX717 load cell).

### Commands

- `INDX_HEAD_STATUS` — state, temperatures, heater power and current, supply voltage, fan speeds,
  bus error counters, faults.
- `INDX_HEAD_CLEAR_FAULTS` — acknowledge latched faults (required after a thermal fault).
- `INDX_HEAD_QUERY_NOZZLE` — ask the head to re-check whether it holds a nozzle.
- `SET_INDX_HEAD_LED MODE= RED= GREEN= BLUE= RED2= GREEN2= BLUE2= DELAY=`

`printer.indx_head` carries the same data for macros.

## Tool changing

`[indx_toolchanger]` follows the sequences of Prusa's firmware (`toolchanger_indx.cpp`,
`indx_dock_calibration.cpp`) and uses its numbers as defaults.

> ⚠ This has only ever moved a **simulated** machine. A wrong dock position, a lock that turns the
> other way or a missed step puts the head into the docks at speed. Read
> [Not yet verified on hardware](#not-yet-verified-on-hardware), and make the first tries slowly,
> with the docks empty and a hand on the power switch.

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
head counts as empty.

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
| no tool, or a change was under way | nozzle | **unknown nozzle** — tool changes are refused until `INDX_SET_TOOL TOOL=<n>` |

While a tool is selected the head is checked every five seconds; a nozzle that is gone for two
checks in a row turns the heater off, clears the tool and pauses a running print.

**Temperatures** belong to tools. `M104`/`M109` with `T<n>` set the target of tool *n*; without `T`
they mean the tool in the head. Only that one is heated — a parked nozzle is cold, and the target
of a tool is applied when it is picked. `M109` for a parked tool does not wait.
`TURN_OFF_HEATERS` clears all targets. Without a nozzle in the head the heater can not be turned
on at all.

**Tool offsets** (`tool<n>_offset`, the position of nozzle *n* relative to nozzle 0) are applied
as a move transform, so they do not touch `SET_GCODE_OFFSET`. After a change the head returns to
where the g-code position was, with the new offset.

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
- `M104` / `M109` with an optional `T<n>` — see above.
- `INDX_SET_TOOL TOOL=<n>` — tell which tool is in the head (`-1`: none). Checked against the
  nozzle sensor. **Nothing checks that it is the right one**; a wrong number parks the nozzle in
  a dock that may be occupied.
- `SET_INDX_TOOL_OFFSET TOOL=<n> [X=] [Y=] [Z=]`, then `SAVE_CONFIG`.
- `INDX_TOOLCHANGER_STATUS`
- `INDX_DOCK_CALIBRATE DOCK=<n>`, `INDX_DOCK_ACCEPT`, `INDX_DOCK_ABORT` — below.

`printer.indx_toolchanger` has `state` (`unchecked`, `ready`, `unknown_nozzle`), `tool` (-1: none),
`head_open`, `targets`, `docks`, `offsets` and `calibrating`.

### Dock calibration

A dock can only be used once its position has been measured (or entered as `dock<n>_position`).
The measurement lets the dock position the head, as Prusa's wizard does:

1. `INDX_DOCK_CALIBRATE DOCK=<n>` parks the tool if there is one, opens the lock, moves in front
   of where dock *n* is expected and turns the X and Y motors off.
2. Push the head into the dock by hand until it stops.
3. `INDX_DOCK_ACCEPT` backs off by `calibration_backoff`, pushes `calibration_push` into the dock
   at `calibration_current` and expects the motors to stall there (the Y end stop of the
   configuration, i.e. sensorless homing). It then retreats, homes X and Y and counts the motor
   steps between the two places. `calibration_y_correction` is added to the result.
4. A dock that is further than `dock_tolerance` from where it is expected is refused. Otherwise
   the position is used from now on, and `SAVE_CONFIG` keeps it.

Prusa's wizard also has the user tighten the dock screws before and loosen them again afterwards;
follow Prusa's instructions for the mechanical side.

### What to keep in mind

- Do not home X or Y with the head inside the dock area. Homing X moves sideways first. The tool
  changer backs out of a dock before it homes; a `G28` from anywhere else does not.
- An error in the middle of a change leaves the head where it was. The next command checks the
  nozzle sensor again before it does anything.
- The sequences rely on X/Y not having lost steps since homing. Nothing verifies the position in
  front of a dock.

## Testing

Everything below runs without a printer. See `coreone/test/indx/README.md`.

- `indx_proto_test.c` — the Modbus framing, CRC and FIFO parsing of the micro-controller code.
- `prusa_xcheck` — the same code, and the register packing of `indx_head.py`, against **Prusa's own
  Modbus server, register structs and FIFO encoder** compiled for the host from a
  Prusa-Firmware-Buddy checkout. This is what guards against a misread protocol and against a
  future Prusa firmware moving registers.
- `run_sim_test.py` — klippy and a Linux-process micro-controller against a simulated head:
  start-up through the bootloader, heating and target refresh, fan, nozzle query, LEDs, load cell
  timing over a head clock wrap, taps, injected bus errors, emergency stop, firmware restart, host
  restart, a host that vanishes, host stall while heating, head going silent while heating, the
  head's bus watchdog, requests of one kind failing while others work, thermal fault and lock-out.
- `run_toolchanger_test.py` — the same, with a printer: the micro-controller gets simulated motors
  and end stops (`gpio_sim.c`), and `machine_sim.py` models docks that are not quite where they
  are expected, the lock and the nozzles. It reports what a machine would not survive — a head
  that goes sideways through the docks, a nozzle pushed into an occupied dock, a closed head pushed
  onto a nozzle, a nozzle that is carried off with an open lock. Covered: dock calibration (and a
  head that was not put in, a dock that is out of place, `SAVE_CONFIG`), picking, changing and
  parking with return moves, per-tool targets, offsets, the first retraction after a pick, failed
  picks and parks with their retries, restarts with a known, an unknown and a missing nozzle, and
  a lost nozzle. The model of the mechanics is a guess from Prusa's sequences: these tests check
  the logic, not the numbers.

## Not yet verified on hardware

The simulated head is written from a reading of Prusa's sources. It cannot show any of this:

- **RS-485 direction switching.** The driver releases the bus at "transmission complete" with no
  extra delay, and starts transmitting 20µs after enabling the driver.
- **USART6 DMA mapping** on the xBuddy (DMA2 stream 6 / stream 1, channel 5), shared with nothing
  else in this fork as far as the sources show.
- **The bus is shared with the extension board.** Its Klipper firmware must leave its RS-485
  transceiver in receive. The head is assumed to be wired to the same bus through that board.
- **Head power and reset.** `mmu_power` on the extension board's I/O expander, and the polarity and
  power-on state of PE9.
- **All timing**: the head's response times, 2ms polling next to a 100ms status read, the 10ms
  response timeout, load cell sample jitter, the 250ms safe-state timeout.
- **The reset fallback** after a shutdown (the Linux micro-controller used for the tests has no
  GPIO).
- **Load cell scale and polarity**, probing accuracy, and any filter settings.
- **The bootloader** of a real head. It is emulated from Prusa's client code; the real one is a
  binary.
- Whether a head with a latched thermal fault refuses to heat by itself.
- The head's 900ms bus watchdog (read from the sources, emulated in the simulator).
- How fast the head answers. The xBuddy releases the bus and arms its receiver from an interrupt
  that other code can delay by 100µs or so; a head that answers faster than that loses the start
  of its response.
- A lost status or config frame during a probe delays the load cell samples by the response
  timeout, which is about as long as `trigger_analog` waits for samples: the probe may abort with a
  `MONITOR` error. Lost frames should be rare; if they are not, `response_timeout` wants tuning
  against the head's real response time.

Of the tool changer, nothing is verified but its logic:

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
- **Nozzle detection in and near a dock**, and how long the head needs for it.
- Whether the head survives a heater that is switched on right after a pick, as Prusa's firmware
  does it.
- The coordinates: the default dock positions are only right for a configuration with Prusa's
  origin.

Suggested order on a printer: bus only (`INDX_HEAD_STATUS` with the heater section left out),
temperatures, fan, load cell readings (`LOAD_CELL_DIAGNOSTIC`), `LOAD_CELL_TEST_TAP`, then heating
with a hand on the power switch. For the tool changer: `INDX_HEAD_QUERY_NOZZLE` with and without
a nozzle, the lock moves on their own (`FORCE_MOVE STEPPER=extruder`) with the head held into an
empty dock, dock calibration, `P0` and `T<n>` at reduced `travel_speed` / `dock_speed`.
