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
| Head LEDs | `SET_INDX_HEAD_LED` |
| Faults | Thermal faults shut Klipper down and lock the heater out until acknowledged |

## What is not ported

- **Tool changing.** Docking, picking, dock calibration and everything else in Prusa's
  `toolchanger_indx` — this port drives one head with whatever nozzle is in it.
- **Hotend temperature compensation.** Prusa's firmware runs a thermal model on the *printer*
  (`indx_hotend_temp_model`) that corrects the head's temperature reading for extrusion rate, fan
  speed and chamber temperature, and uses the same model as a safety check. Here the compensation
  sent to the head is always zero (`set_temperature_compensation()` exists for a later port). Expect
  the reported nozzle temperature to differ from Prusa's firmware while extruding fast or with the
  fan on.
- **Accelerometer** stream of the head.
- The other INDX additions to the printer (per-tool filament sensors, tool-offset sensor) and the
  machine differences (dock area, motion limits).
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

Suggested order on a printer: bus only (`INDX_HEAD_STATUS` with the heater section left out),
temperatures, fan, load cell readings (`LOAD_CELL_DIAGNOSTIC`), `LOAD_CELL_TEST_TAP`, then heating
with a hand on the power switch.
