# Telemetry for Grafana

`klipper_telemetry.py` records what a running Klipper reports about itself — the status that a
web interface shows — as time series, and `grafana/` holds a dashboard for a Core One with the
INDX tool changer.

Nothing of this runs inside Klipper. The collector is a program of its own that reads Klipper's
API socket, the way Moonraker does, and it works with or without Moonraker. It needs Python 3 and
nothing else. Klipper itself only publishes a few more numbers in its status (below), which
macros and web interfaces see as well.

**Not tried on a printer.** The collector, the dashboard and both ways of sending were run
against the simulated machine of `coreone/test/indx/`, a real InfluxDB 1.8, a real Grafana, and
the unchanged metric handler of Prusa-Firmware-Buddy. The numbers of a real head (how long it
takes to answer, how often a frame is lost) are not known yet.

## Quick start

On a PC or a server on the network (not necessarily the host of the printer):

```bash
cd coreone/telemetry
docker compose up -d
```

That starts InfluxDB 1.8 (port 8086, database `klipper`) and Grafana (port 3000) with the data
source and the dashboard *Klipper: Core One with INDX* already set up. Neither asks for a
password as it comes: set them up properly before the ports are reachable from anywhere but your
own network.

On the host of the printer:

```bash
~/klipper/coreone/telemetry/klipper_telemetry.py --printer coreone \
    --influx http://SERVER:8086 --database klipper
```

`--list-objects` shows what the printer has and what would be recorded; `--stdout --once` prints
one sample. `klipper-telemetry.service` is a systemd unit to keep it running.

The collector reconnects when Klipper restarts, and keeps up to ten minutes of samples while the
database cannot be reached.

## Where the record goes

| Option | For |
|---|---|
| `--influx URL --database NAME` | InfluxDB 1.x (what `docker-compose.yml` starts) |
| `--influx URL --bucket NAME --org NAME` | InfluxDB 2.x. The dashboard here uses InfluxQL, which a 2.x server only answers for a bucket that has a database mapping |
| `--udp HOST:PORT` | Line protocol in UDP datagrams: Telegraf's `socket_listener`, or InfluxDB 1.x with its UDP input switched on |
| `--prusa-metrics HOST:PORT` | The metric handler that comes with Prusa's firmware (`utils/metrics` of Prusa-Firmware-Buddy), in the framing the firmware uses. A printer with Klipper then lands in the same database as printers with Prusa's firmware, next to their metrics, as measurements named `klipper_...` |
| `--stdout` | Standard output |

Several may be given at once.

**User name, password, token.** They are read from the environment — `INFLUX_USERNAME` and
`INFLUX_PASSWORD` (1.x), `INFLUX_TOKEN` (2.x) — and from nowhere else: not from the command
line, where every user of the host can read them, and not from a file in this repository. With
the systemd unit they go into the file that `EnvironmentFile` names.

## What is recorded

Once a second (`--interval`), the status of every printer object in the list at the top of
`klipper_telemetry.py` that the printer has; `--object` adds one (`--object "tmc2130 *"` adds
every section of a kind), `--exclude` removes one, `--no-defaults` starts from nothing.

A printer object becomes a measurement `klipper_<kind>`: `[indx_head]` is `klipper_indx_head`,
`[temperature_sensor chamber]` is `klipper_temperature_sensor` with the tag `name=chamber`.
Every point has the tag `printer`. Fields are the keys of the status; nested ones are joined
with `_` (`stats_changes`, `last_stats_mcu_awake`, `position_0`). Numbers are written as
floats, true and false as 1 and 0, short strings as strings. Long strings, long lists and what
never changes (the constants of a micro-controller) are left out.

`klipper_collector` has `connected` (1 or 0) and the number of objects, so that a gap in the
record can be told from a printer that was off.

A tool change is an event and not a state: each one is written once, as a point of
`klipper_indx_tool_change` with `from_tool`, `to_tool`, `completed`, `duration`, `park_time` and
`pickup_time`.

### What Klipper publishes for this

`printer.indx_head`:

| Key | |
|---|---|
| `bus_timeouts`, `bus_bad_frames`, `bus_exceptions` | Requests to the head without an answer, answers that were not valid frames, answers that were Modbus exceptions — counted by the xBuddy since its firmware started (a `FIRMWARE_RESTART` starts them again, a `RESTART` does not) |
| `bus_response_time` | The longest that the head took to answer a request during the last second, in seconds. It is measured in the micro-controller, from the end of the request to the end of the answer |
| `bus_response_time_peak` | The longest since Klipper started the head |
| `status_reports` | How many status reports arrived from the micro-controller (the rate says whether the poll runs) |

`INDX_HEAD_STATUS` prints the counters and the peak as well.

`printer.indx_toolchanger`:

| Key | |
|---|---|
| `stats.changes`, `stats.failed_changes` | Tool changes since Klipper started, and how many of them did not end with the tool that was asked for |
| `stats.park_retries`, `stats.pickup_retries` | How often parking or picking up was tried again |
| `stats.lost_nozzles` | How often a nozzle went missing from the head |
| `last_change` | The last tool change: `id` (counts up), `from_tool`, `to_tool`, `completed`, `duration`, `park_time`, `pickup_time` (seconds) |

### What is not recorded

The samples of the load cell (some 366 a second) and of the accelerometer. A database of time series
at one sample a second is the wrong place for them, and reading them through the same socket
would compete with the print. `load_cell_probe` reports the force, its range and the sample rate
once a second; that is recorded. For the raw samples use Klipper's own tools
(the API endpoints `load_cell/dump_force` and
`indx_accelerometer/dump_indx_accelerometer`, the resonance measurement).

## The dashboard

`grafana/dashboards/klipper-indx.json`, queries in InfluxQL, one variable for the printer:

- **INDX head** — nozzle temperature with the raw reading, the model and the target; heater power
  and current; fans; the temperatures of the board; the temperature compensation.
- **Bus to the head** — errors per second, the longest answer, reports and load cell samples per
  second, the force on the load cell, lost samples.
- **Tool changer** — the tool in the head, each tool change with its duration and how much of it
  was parking and picking up, the counts.
- **Klipper** — load of the micro-controllers, retransmissions, and whether the collector had a
  connection.

In a Grafana of your own: add an InfluxDB data source (InfluxQL) for the database and import the
file.

## Tests

`coreone/test/indx/telemetry_test.py` checks the collector by itself (line protocol, the framing
for Prusa's handler, the HTTP writes with a backlog, reconnecting). `run_tool_offset_test.py`
runs it against the simulated printer through a print-like sequence with tool changes, and
checks that every field that the dashboard asks for is in the record.
