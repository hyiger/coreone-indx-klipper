# Core One INDX simulator for the Dockside Pi

Run this fork's Klippy, Linux MCU, INDX macros, simulated hardware and Moonraker
on the same Pi as Dockside. Upload a sliced file and the firmware plans the
moves, heats, homes, probes, changes tools and extrudes in real time. Dockside
connects to Moonraker at `127.0.0.1:17125`. The physical printer normally uses
port 7125. Keep the simulator on its own port and data volume.

## Quick start on a 64-bit Pi

Use 64-bit Raspberry Pi OS (`uname -m` should show `aarch64`), Docker Engine
running locally, Python 3, curl and your normal login account with sudo.
Install those before leaving for your trip. The kit includes the ARM64 image.
It can start offline. The launcher uses sudo for Docker if required.

Copy `coreone-sim-pi-1.0.0.tar` to the Pi, then run these commands on the Pi.

```sh
tar xf coreone-sim-pi-1.0.0.tar
cd coreone-sim-pi
sha256sum -c SHA256SUMS
./pi.sh start
./pi.sh verify
```

The first start loads `coreone-indx-sim-1.0.0-arm64.tar.gz`, creates the
`coreone-sim` container with a named volume `coreone-sim-data`, and waits
for the firmware. Later starts reuse it. Docker restarts it at boot unless
you stopped it. Verification sends M115 on the virtual serial port, then
times a five-second dwell and planner drain through Moonraker. A result
near 5.3 seconds is normal. Verification and uploads require an idle printer.

### Apple silicon

Use Docker Desktop with Linux containers, Python 3 and the same ARM64 kit.
Run the quick start in Terminal with `shasum -a 256 -c SHA256SUMS` for the
checksum step. If `curl -fsS http://127.0.0.1:17125/printer/info` cannot
reach the simulator from macOS, run `./pi.sh forward` in a separate Terminal
window and leave it open. This forwards HTTP and WebSocket connections over
Docker on the Mac's loopback address. It needs no Docker Desktop settings
change. Stop it with Ctrl-C. Use the browser link below with a local Dockside
server. The kiosk switch and restore commands apply only on a Pi.

### Connect Dockside

When the original printer is idle, run the following as the kiosk user.

```sh
./pi.sh use
./pi.sh verify --demo
```

**If the original printer is disconnected** and you know it is idle, use
`./pi.sh use --offline` in place of `./pi.sh use`. The switch checks the
simulator identity and readiness and checks for SD, host-streamed and paused
jobs on the outgoing printer. An active job blocks the switch even with
`--offline`. The flag permits an unreachable service or an HTTP 503 response.
The helper saves the original `/etc/dockside.conf.before-coreone-sim`, keeps
the rotation, enables controls and restarts `dockside.service`. While switched,
**STOP controls only the simulator**. Keep the backup until you switch back.

For a quick screen test without editing the kiosk configuration, use a browser
on the Pi and [open Dockside with simulator controls](http://127.0.0.1:8127/app/?printer=127.0.0.1:17125&control=1).
You can restart Dockside during a simulated job. The print keeps running.

The included PrusaSlicer example prints three layers with T0 and T1.
Allow roughly eight minutes for a cold start including homing, heating,
probing, cleaning and pressure advance measurement. `verify --demo` checks
elapsed time, both tools, filament use, layers, final park and heater targets.
`./pi.sh demo` starts the same file and returns immediately. Use
`./pi.sh clear-bed` between completed jobs.

### Send your own sliced file

Use a text `.gcode` file from the Core One INDX Klipper profile (see
`coreone/slicer/README.md` in the source). Eight 0.4 mm high-flow nozzles
are configured. PLA is loaded on T0 and T1. To load more, use
`./pi.sh insert 2` to trip the next sensor and load it in Dockside. Match
tools, nozzles and materials to the slice. Give each job a unique filename
if keeping earlier uploads.

```sh
./pi.sh status
./pi.sh print /path/to/part.gcode
```

For a laptop or slicer, forward the simulator port over SSH. Replace the
login and host name. Keep this terminal open during the upload.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:17125:127.0.0.1:17125 user@pi.local
```

In another terminal check that `config_file` is
`/home/sim/coreone-sim-data/config/printer.cfg` and the printer is idle.
Then upload to Moonraker or use a separate slicer profile with the same URL.

```sh
curl -fsS http://127.0.0.1:17125/printer/info
curl -fsS -F 'file=@part.gcode' -F root=gcodes -F print=true \
  http://127.0.0.1:17125/server/files/upload
```

Omit `-F print=true` to choose the file in Dockside later. Closing the
tunnel after upload leaves the job running. The simulator uses Linux host
networking with Moonraker bound to loopback and trusts local clients.
Leave the listener on loopback. The container runs as UID 10001 with all
capabilities dropped. No USB devices, printer directories, Docker socket
or privileged mode are required.

## Virtual serial port

Dockside uses Moonraker's WebSocket. For a separate serial client on the Pi,
run `./pi.sh serial` in its own terminal. Open the resulting
`~/.local/share/coreone-sim/gcode` as a raw serial port in another program.
Send `M115` with a newline to identify Klipper. Keep a single client on
the console, close it before verification and stop the bridge with Ctrl-C.
Restart the bridge after restarting the container. The MCU port is reserved
for Klippy.

## Hardware controls and diagnostics

| Pi command | Effect |
| --- | --- |
| `./pi.sh status` | Position, temperatures, flow, retraction, events, warnings and job state. A null job indicates unavailable job information. |
| `./pi.sh remove 0`, `./pi.sh insert 0` | Remove or insert filament at a sensor, T0 through T7 |
| `./pi.sh door open`, `./pi.sh door closed` | Operate the door switch |
| `./pi.sh chamber 62`, `./pi.sh chamber auto` | Override the chamber temperature in °C or resume the model |
| `./pi.sh fan stalled`, `./pi.sh fan ok` | Stall or restore the heatbreak fan |
| `./pi.sh fail-pick` | Obstruct the next three pickup attempts |
| `./pi.sh clear-bed` | Remove the previous model from the virtual build plate |
| `./pi.sh logs` | Show recent container output |

For the Klippy log, run
`docker exec coreone-sim tail -n 60 /home/sim/coreone-sim-data/logs/klippy.log`.
After an emergency stop use Dockside's firmware restart. A container restart
interrupts a print, resets the virtual hardware and clears the bed. Uploaded
files, configuration, calibration, saved variables and parked filament
retraction persist. Use `docker restart coreone-sim` only when a reset is
intended. Logs, G-code, database and configuration live in the named volume.

### Switch back

Finish or cancel the simulated job, then restore the kiosk **before** stopping
the simulator. Confirm the real printer address and control permission before
sending commands. Skip restore if you only used a browser.

```sh
./pi.sh restore
./pi.sh stop
```

If the simulator is already unreachable and you know the job is over, use
`./pi.sh restore --offline`. Stopping the container keeps its volume.

### First-time setup testing

Start with `./pi.sh start --fresh` to use a separate `coreone-sim-setup` volume.
A new setup volume starts without calibrated docks or loaded filament and
with the tool-offset sensor waiting for setup. The stock extension board
provides discovery and sensor samples. The included sensor firmware is
synthetic test data. Keep it away from physical devices.

Only one instance can use port 17125. To change profiles, first restore the
kiosk if necessary, run `./pi.sh stop`, then `docker rm coreone-sim`. This
removes the stopped container and keeps both named volumes. Start again
with or without `--fresh` to select the desired volume. The flag only seeds
an empty volume.

## Timing and limits

The virtual GPIO observes actual step and direction pulses. The simulator
models CoreXY motion, locks, tool pickup, extrusion, load-cell forces, a
non-flat bed and a chamber. Each parked nozzle cools independently. Material
flow draws heat from the selected nozzle. Bed heating follows the MCU PWM
at an initial 0.68 °C/s with a four-second thermistor lag. The heater,
chamber and cooling assumptions are approximations. Compare with a timed
print on your own printer before relying on finish-time estimates.

The Linux MCU and Klippy share a monotonic clock. The simulator allows
50 ms for a head response and one FIFO of buffered load-cell samples
(92 samples at 366 Hz, about 250 ms) for probe monitoring. The virtual
Linux MCU replays pin edges in scheduled order after a delay. Its timer
dispatcher allows 250 ms of backlog to accommodate VM scheduling pauses.
Physical boards still time pulses from the actual pin transition. A heavily
loaded Pi or suspended VM can still miss deadlines and stop a print. Avoid
large Docker builds and system updates while measuring a job. Check
`dropped_samples` and the logs. Coarse XY homing is used
until precise homing is calibrated. There is no physical LCD, TMC driver,
camera, NFC reader or actual printing surface. This simulator cannot validate
physical calibration, collision clearance or print quality.

## Build from source or run without Docker

The kit includes a source archive and the license. From the extracted
repository root, build for a 64-bit Pi and run the regression tests with

```sh
docker build --platform linux/arm64 -t coreone-indx-sim:1.0.0-arm64 \
  -f coreone/simulator/Dockerfile .
docker run --rm --entrypoint python3 coreone-indx-sim:1.0.0-arm64 \
  coreone/simulator/test_simulator.py
```

For a native install on a separate checkout, stop the Docker instance first.
Run `./install.sh` from `coreone/simulator` as your normal Pi user. It installs
dependencies, builds a Linux MCU and the Klippy helper, and enables
`coreone-sim.service`. No firmware flash is needed. Use `./verify.py`,
`./dockside.sh use`, `./simctl demo`, `./simctl print FILE`, `./simctl status`
and `./dockside.sh restore` directly. Native data lives in
`~/coreone-sim-data`. The stable G-code console is `comms/gcode`, Klippy's
MCU is `comms/mcu`, Moonraker uses `comms/klippy.sock`, and the head and
stock extension share `comms/puppybus` under this directory.

For a native development profile, stop the unit first with
`sudo systemctl stop coreone-sim`, then run

```sh
base="$HOME/.local/share/coreone-sim"
"$base/klippy/bin/python" run.py --build "$base/build" \
  --moon-python "$base/moon/bin/python" --bed-rate 0.68 \
  --data ~/coreone-sim-setup --fresh
```

In another shell use `./simctl --data ~/coreone-sim-setup status`,
`./verify.py --data ~/coreone-sim-setup` and
`./dockside.sh use --data ~/coreone-sim-setup`. Restore before stopping
the profile. Use `journalctl -u coreone-sim -b -n 60` for service logs,
and `sudo systemctl disable --now coreone-sim` to leave the native unit off.
