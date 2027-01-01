# Core One INDX simulator

Try this Klipper port without a printer, and without flashing anything. The
simulator runs the port's real Klipper code, its INDX macros and Moonraker
against a simulated Core One with eight tools. You get Dockside, the printer's
touchscreen, in your browser, and you can send prints to it from PrusaSlicer.
Nothing here can move or heat a real printer.

## Try it on your computer

These steps are for a Mac. [Other computers](#other-computers) are below.

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/)
   and open it once. It runs the simulator. You don't need an account for it.
2. Open **Terminal**, paste this line and press Return:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/simulator/try.sh | bash
   ```

   The first time, it downloads about 130 MB. Then your browser opens the
   simulator's page at <http://localhost:17125/>.
3. Click **Open Dockside**. For a first print, open **Files** there and print
   **demo-two-tools**. It takes about eight minutes, because the simulator
   heats, homes and probes at the speed of a real printer.

Everything in Dockside, including **STOP**, acts only on the simulated
printer. Tools 0 and 1 hold PLA. The other six are empty.

### Send prints from PrusaSlicer

1. On the simulator's page, click **Download the settings file**.
2. In PrusaSlicer, choose **File** > **Import** > **Import Config Bundle** and
   open that file. It adds the printer **Prusa CORE One INDX 8T HF0.4 nozzle
   (Klipper)** and the connection **INDX simulator**, and selects both.
3. Slice your model. Then click the small button next to **Export G-code**
   (its tip reads **Send to printer**) and choose **Upload and Print**.

PrusaSlicer needs Prusa's own profiles for the **CORE One INDX** with eight
tools and the 0.4 mm high-flow nozzle. If the printer isn't in your list yet,
add it first with **Configuration** > **Configuration Wizard**. Slice for PLA
on tools 0 and 1, unless you loaded other tools.

The file is the [ready-made profile](../slicer/README.md#the-ready-made-file)
of this port with the simulator added as the printer to send to. To connect
by hand instead, add a physical printer with the host type **Klipper (via
Moonraker)** and the host `localhost:17125`.

### Stop, start again, update, remove

| To | Do this |
| --- | --- |
| Stop | In Docker Desktop, open **Containers** and click the stop button next to **coreone-sim**. Uploaded files and settings are kept. |
| Start again | Click the start button there, then open <http://localhost:17125/>. |
| Update | Paste the line from step 2 again. Uploaded files and settings are kept. |
| Remove | Paste the line from step 2 with ` -s remove` at its end. This also deletes the uploaded files and settings. |

### Play the part of the hardware

These lines go into Terminal while the simulator runs.

| Line | What it does |
| --- | --- |
| `docker exec coreone-sim simctl insert 2` | Pushes filament into tool 2. Dockside then asks what it is. |
| `docker exec coreone-sim simctl remove 0` | Pulls the filament out of tool 0, as when a spool runs out |
| `docker exec coreone-sim simctl door open` | Opens the door. `door closed` closes it. |
| `docker exec coreone-sim simctl fan stalled` | Stops the fan of the nozzle. `fan ok` lets it run again. |
| `docker exec coreone-sim simctl fail-pick` | Makes the next three tool pickups fail |
| `docker exec coreone-sim simctl status` | Shows position, temperatures, events and warnings |

### If something goes wrong

| What you see | What to do |
| --- | --- |
| `Docker isn't installed` or `Docker isn't running` | Install Docker Desktop, open it, and wait until it has started. Then paste the line again. |
| The browser can't open the page | The simulator is stopped. Start it in Docker Desktop, or paste the line again. |
| A print stops with `Timer too close` | The computer was too busy for a moment. In Dockside, restart the firmware, then print again. It helps to close heavy programs and to keep a laptop plugged in. |
| `The simulator did not start` | Something else uses port 17125. Stop it, then paste the line again. |

### Other computers

The ready-made simulator comes for ARM chips (a Mac with an Apple chip, a
Raspberry Pi) and for Intel and AMD chips. Docker picks the right one.

- **Intel Mac:** the same steps. The Intel build passes the same timing test
  as the ARM build on GitHub's computers. It has not been tried on an Intel
  Mac yet.
- **Linux, also a Raspberry Pi with 64-bit Raspberry Pi OS:** the same line,
  once Docker is installed and your account can run `docker` without `sudo`
  ([how](https://docs.docker.com/engine/install/linux-postinstall/)). If it
  can't, the line says `Docker isn't running`. Without Docker Desktop, stop
  the simulator with `docker stop coreone-sim` and start it again with
  `docker start coreone-sim`. For a Pi that runs Dockside on its touchscreen,
  use [the Pi's guide](#beside-dockside-on-a-raspberry-pi) below.
- **Windows:** not tried yet. Install Docker Desktop, open **PowerShell**,
  and paste this one line. After about half a minute, open
  <http://localhost:17125/>.

  ```
  docker run -d --init --name coreone-sim --label org.coreone.simulator=1 -p 127.0.0.1:17125:8080 --cap-drop ALL --security-opt no-new-privileges --mount type=volume,src=coreone-sim-data,dst=/home/sim/coreone-sim-data ghcr.io/hyiger/coreone-indx-sim --web
  ```

  To update, run `docker rm -f coreone-sim`, then
  `docker pull ghcr.io/hyiger/coreone-indx-sim`, then the line again.
  Uploaded files and settings are kept.

### What it can't tell you

The simulator is good for trying Dockside, the macros, tool changes and whole
prints. It can't check print quality, real clearances or the calibration of
your printer, and its heating times are estimates.
[Timing and limits](#timing-and-limits) has the details.

## Beside Dockside on a Raspberry Pi

Run this fork's Klippy, Linux MCU, INDX macros, simulated hardware and Moonraker
on the same Pi as Dockside. Upload a sliced file and the firmware plans the
moves, heats, homes, probes, changes tools and extrudes in real time. Dockside
connects to Moonraker at `127.0.0.1:17125`. The physical printer normally uses
port 7125. Keep the simulator on its own port and data volume.

## Quick start on a 64-bit Pi

Use 64-bit Raspberry Pi OS (`uname -m` should show `aarch64`), Docker Engine
running locally, Python 3, curl and your normal login account with sudo.
Keep the real printer idle during installation, builds and tests. The
launcher uses sudo for Docker if required.

### From a checkout

Start here if you have no offline kit.

```sh
git clone https://github.com/hyiger/coreone-indx-klipper.git
cd coreone-indx-klipper
docker build --platform linux/arm64 --build-arg REVISION="$(git rev-parse HEAD)" \
  -t coreone-indx-sim:1.0.0-arm64 -f coreone/simulator/Dockerfile .
cd coreone/simulator
./pi.sh start
./pi.sh verify
```

The launcher uses the locally built image. The remaining commands assume
you are in the directory containing `pi.sh`.

### From an offline kit

If you already have `coreone-sim-pi-1.0.0.tar`, copy it to the Pi and run
these commands instead. The kit includes the ARM64 image.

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

Use Docker Desktop with Linux containers and Python 3. Both quick starts
work in Terminal. For a kit use `shasum -a 256 -c SHA256SUMS` for the
checksum step. If `curl -fsS http://127.0.0.1:17125/printer/info` cannot
reach the simulator from macOS, run `./pi.sh forward` in a separate Terminal
window and leave it open. This forwards HTTP and WebSocket connections over
Docker on the Mac's loopback address. It needs no Docker Desktop settings
change. Stop it with Ctrl-C. Use the browser link below with a local Dockside
server. The kiosk switch and restore commands apply only on a Pi.
[One address](#one-address-for-dockside-moonraker-and-a-slicer) below needs
neither the forward nor a Dockside server.

### Connect Dockside

When the original printer is idle, run the following as the kiosk user.

```sh
./pi.sh use
./pi.sh verify --demo
```

**If the original printer is disconnected** and you know it is idle, use
`./pi.sh use --offline` in place of `./pi.sh use`. The switch checks the
simulator identity and readiness and checks for SD, host-streamed and paused
jobs on the outgoing printer. A running command or a pending `PRINT_AFTER`
also blocks the switch. Wait for motion to finish and use `PRINT_AFTER CANCEL=1`
to remove a scheduled job. These guards apply even with `--offline`.
That flag accepts an unreachable service, a gateway failure (502, 503, 504)
or missing activity fields on an older printer. Check it is idle yourself first.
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

## One address for Dockside, Moonraker and a slicer

Started with `--web`, the container also serves a start page, Dockside and
Moonraker together on its port 8080. Publish that port on the computer's own
loopback address, and a browser or PrusaSlicer on the same computer reaches
all three at one address. This needs no Dockside server, no checkout of
Dockside and no `./pi.sh forward`, and the name `localhost` works.

```sh
docker run -d --init --name coreone-sim --label org.coreone.simulator=1 \
  -p 127.0.0.1:17125:8080 --cap-drop ALL --security-opt no-new-privileges \
  --mount type=volume,src=coreone-sim-data,dst=/home/sim/coreone-sim-data \
  coreone-indx-sim:1.0.0-arm64 --web
```

| Address | What it is |
| --- | --- |
| `http://localhost:17125/` | The start page, with the steps for PrusaSlicer |
| `http://localhost:17125/dockside/` | Dockside with controls |
| `http://localhost:17125/dockside/look` | Dockside, to look only |
| `http://localhost:17125/coreone-indx-simulator.ini` | PrusaSlicer's file: the profile of `coreone/slicer` and this address as the printer to send to |
| Everything else | Moonraker. In PrusaSlicer, the host type is **Klipper (via Moonraker)** and the host `localhost:17125`. |

`./pi.sh status`, `./pi.sh print FILE`, `./pi.sh stop` and the hardware
controls below work with this container too. A file list that is empty gets
`demo-two-tools.gcode`, to print from **Files** in Dockside. To check the
address from outside the container, run `python3 web_test.py`. Its last step
starts the demo print; `--no-print` leaves that out.

The image carries the Dockside that was newest when it was built, and
`/dockside/version` names its commit. Build with
`--build-arg DOCKSIDE_REF=<commit>` for another one. When you build it again
yourself, Docker can reuse the Dockside of the last time:
`--no-cache-filter dockside` gets the newest.

Moonraker trusts every caller of this port, as it trusts its own loopback.
Keep the `127.0.0.1:` in `-p`, so that only this computer reaches it. Only the
names `localhost`, `127.0.0.1` and `[::1]` get an answer. Never combine
`--web` with `--network host`: the port would be open to the whole network.
`./pi.sh start` does not turn it on. While the port is published, a second
simulator with host networking cannot start on the same computer, because
Docker holds port 17125.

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
| `./pi.sh dock 0`, `./pi.sh center` | Position the head manually with the motors off. Choose dock 0 through 7. |
| `./pi.sh chamber 62`, `./pi.sh chamber auto` | Override the chamber temperature in °C or resume the model. `./pi.sh chamber 0` is an unplugged thermistor: the board reports 0, which Klipper takes for no reading |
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
After an emergency stop or a Klipper configuration error, `restore` and
`stop` can proceed even if the simulator still shows an old paused job.
If the current kiosk already points elsewhere, `restore` leaves it alone
and prints the new location of the unused backup.

### Updating an existing simulator

1. Restore the kiosk if switched. Stop the idle simulator with the **old**
   launcher and remove the stopped container with `docker rm coreone-sim`.
   Keep the named volumes. If an older launcher cannot stop a failed
   simulator, confirm Klipper is in shutdown or error and run
   `docker stop coreone-sim`.
2. Rebuild from the updated checkout, or unpack and verify the new kit in
   another directory and run `docker load -i coreone-indx-sim-1.0.0-arm64.tar.gz`
   there. Use the filename shipped in that kit.
3. Run the new `./pi.sh start` with the original profile flag, then
   `./pi.sh verify`. The launcher refuses mismatched images and stale containers.

At each start the simulator rewrites `config/simulator-machine.cfg` from
the checkout and updates profile paths. Keep local changes in `printer.cfg`.
The first upgrade from a single-file profile saves a copy alongside it as
`printer.cfg.before-machine-split`. Compare any custom machine settings
with that backup. Setup selections and the Klipper SAVE_CONFIG block stay
in the main file.

### First-time setup testing

Start with `./pi.sh start --fresh` to use a separate `coreone-sim-setup` volume.
A new setup volume starts without calibrated docks or loaded filament and
with the tool-offset sensor waiting for setup. The stock extension board
provides discovery and sensor samples. The included sensor firmware is
synthetic test data. Keep it away from physical devices.

In the simulator console send `INDX_DOCK_CALIBRATE DOCK=0`. When prompted
to move the head by hand, run `./pi.sh dock 0` in a terminal. In the console
send `INDX_DOCK_ACCEPT` and wait for the coordinates. Repeat for the other
docks you want to use, then send `SAVE_CONFIG`. After Klipper reconnects,
try `G28`. For a prompt to move the head clear, use `./pi.sh center` while
the motors are off. For a native installation use `./simctl` with the same
data directory instead of `./pi.sh`.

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

The Linux MCU, Klippy and the virtual boards share a monotonic clock. A
desktop VM often pauses all of them for 30 to 90 ms. The virtual MCU can
replay scheduled pin edges after that, with a 250 ms limit on timer backlog.
The virtual pins log each motor step with the time it was due. A load-cell
reading gets the force at the position the motors had at its own time, and
a contact is timed by its reading, not by when that arrived. A pause while
homing or probing therefore does not change the height or end the job. The
simulator waits 250 ms for a response of the head or the extension board and
buffers 92 load-cell readings at 366 Hz. The MCU also waits 150 ms longer for
Klippy before it ends a homing move. Homing and probing only queue about
100 ms of motion, so a longer pause can still end in `Timer too close`. Run
`FIRMWARE_RESTART` and repeat the measurement without other heavy work.
Physical boards still time pulses from the actual pin transition. A heavily
loaded Pi or suspended VM can still miss deadlines and stop a print. Avoid
large Docker builds and system updates while measuring a job. Check
`dropped_samples`, the largest observed interval between head FIFO reads
(`max_fifo_gap_ms` since startup), and the logs. Coarse XY homing is used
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
Keep the physical printer idle. Run `./install.sh` from `coreone/simulator`
as your normal Pi user. The installer checks the local printer at port 7125
before installing or building. Use `--offline` only after confirming that
an unreachable or incompatible printer is idle. The installer adds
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
