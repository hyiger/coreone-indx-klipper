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

On the computer that keeps the record:

```bash
cd coreone/telemetry
docker compose up -d
```

That starts InfluxDB 1.8 (port 8086, database `klipper`) and Grafana (port 3000) with the data
source and the dashboard *Klipper: Core One with INDX* already set up.

- **The database has no users as it comes: whoever reaches port 8086 can write to it and read
  it.** So it is offered to that computer only (`127.0.0.1:8086`), not to the network.
- Grafana is offered to the network and asks for a login: `admin` / `admin` the first time,
  and then for a new password. Give it one.

With the collector on the same computer (the host of the printer, or a PC that runs Klipper):

```bash
~/klipper/coreone/telemetry/klipper_telemetry.py --printer coreone \
    --influx http://127.0.0.1:8086 --database klipper
```

### The record on another computer than the printer's host

Two ways. Both were run here with the containers; the collector's writer was run against the
second, not a whole collector on a printer's host.

**An SSH tunnel** (nothing more is opened; not tried here). The quick start as it is on the
server, and on the host of the printer a tunnel to it and the collector through the tunnel:

```bash
ssh -N -L 8086:127.0.0.1:8086 USER@SERVER &
~/klipper/coreone/telemetry/klipper_telemetry.py --printer coreone \
    --influx http://127.0.0.1:8086 --database klipper
```

**Users and passwords, and one address of the network.** On the server:

```bash
cd coreone/telemetry
cp remote.env.example .env      # then set the address and the four passwords in it
chmod 600 .env
docker compose -f docker-compose.yml -f docker-compose.remote.yml up -d
```

`docker-compose.remote.yml` turns on InfluxDB's authentication, makes three users (`admin`;
`collector`, who may only write; `grafana`, who may only read and whom the provisioned data
source uses), sets the password of Grafana's own `admin`, and has InfluxDB listen on
`INFLUX_LISTEN` as well: one address of the server, the one in the network that the printer's
host is in. It does not start while a value is missing. On the host of the printer the user
and the password come from the environment (see below):

```bash
INFLUX_USERNAME=collector INFLUX_PASSWORD=... \
    ~/klipper/coreone/telemetry/klipper_telemetry.py --printer coreone \
    --influx http://SERVER:8086 --database klipper
```

What this does and does not do:

- Without a user, or with a wrong password, nothing can be written or read, and no user can be
  made (checked: 401). `grafana` cannot write (403), `collector` cannot read.
- The password still crosses the network as it is: this is HTTP. Use it in a network of your
  own; for anything else take the tunnel, or put a TLS proxy in front. A firewall rule that
  lets only the printer's host reach port 8086 costs nothing.
- **InfluxDB makes the users only when it starts with an empty volume.** A database that was
  started with the plain quick start has none, and with authentication on and no users InfluxDB
  lets the first client that comes make itself the administrator (checked). So for a database
  that has a record already, make the users first, while it is local only, and start it with
  the second file after that:

  ```bash
  docker compose exec influxdb influx -execute "CREATE USER admin WITH PASSWORD '...' WITH ALL PRIVILEGES"
  docker compose exec influxdb influx -execute "CREATE USER collector WITH PASSWORD '...'"
  docker compose exec influxdb influx -execute "GRANT WRITE ON klipper TO collector"
  docker compose exec influxdb influx -execute "CREATE USER grafana WITH PASSWORD '...'"
  docker compose exec influxdb influx -execute "GRANT READ ON klipper TO grafana"
  ```

  with the passwords of `.env`. (Or throw the record away: `docker compose down -v`.)
- **Grafana takes the password of its `admin` from `.env` only when it starts with an empty
  volume, too.** One that was started with the plain quick start keeps the password it has -
  `admin` if it was never changed - whatever `.env` says (checked). Set it once, with both
  files up:

  ```bash
  docker compose -f docker-compose.yml -f docker-compose.remote.yml exec grafana \
      grafana cli admin reset-admin-password 'the GRAFANA_ADMIN_PASSWORD of .env'
  ```

`--list-objects` shows what the printer has and what would be recorded; `--stdout --once` prints
one sample. `klipper-telemetry.service` is a systemd unit to keep it running.

The collector reconnects when Klipper restarts, and keeps the last ten minutes of samples while
the database cannot be reached, does not answer or does not take them: a server that is asleep or
behind a firewall, a time-out of the server (408), one that is busy, an address that redirects or is
wrong, a user or a token that it does not know yet. They are sent again in their order, with the
times they were taken at. Only what the database cannot read or finds too large (400, 413, 422) is
dropped. A write whose answer is cut short counts as one that failed: it is sent again, and the
database keeps one point for each time stamp.

Each output is written to by a thread of its own. While a write waits, for the five seconds that a
server gets to answer or for a name that is not looked up, the samples are still taken at their
pace, and the other outputs get them at once. Those that the waiting output has not got yet go to it
in one write when it is free again. For the database 600 such writes are kept: ten minutes of
samples, or more while each write waits for an answer that does not come.

## Where the record goes

| Option | For |
|---|---|
| `--influx URL --database NAME` | InfluxDB 1.x (what `docker-compose.yml` starts) |
| `--influx URL --bucket NAME --org NAME` | InfluxDB 2.x. The dashboard here uses InfluxQL, which a 2.x server only answers for a bucket that has a database mapping |
| `--udp HOST:PORT` | Line protocol in UDP datagrams: Telegraf's `socket_listener`, or InfluxDB 1.x with its UDP input switched on |
| `--prusa-metrics HOST:PORT` | The metric handler that comes with Prusa's firmware (`utils/metrics` of Prusa-Firmware-Buddy), in the framing the firmware uses. A printer with Klipper then lands in the same database as printers with Prusa's firmware, next to their metrics, as measurements named `klipper_...` |
| `--stdout` | Standard output |

Several may be given at once; one that fails or waits does not stop the others or hold them up.

A UDP datagram has at most 1200 bytes, the separators, the line end and the header for Prusa's
handler included, so that it fits into one network packet. A point that is longer is sent in
several lines with the same time stamp. A field that does not fit into a datagram by itself is
left out, and the collector says so once. Both ways over UDP work like this; a write to
`--influx` has no such limit.

**User name, password, token.** They are read from the environment — `INFLUX_USERNAME` and
`INFLUX_PASSWORD` (1.x), `INFLUX_TOKEN` (2.x) — and from nowhere else: not from the command
line, where every user of the host can read them, and not from a file in this repository. With
the systemd unit they go into the file that `EnvironmentFile` names, `/etc/klipper-telemetry.env`,
one `NAME=value` on each line. It belongs to root, and nobody else can read it; systemd reads it
before it starts the collector as its user:

```bash
sudo install -m 600 /dev/null /etc/klipper-telemetry.env
sudoedit /etc/klipper-telemetry.env
```

Don't keep them in `~/printer_data`. Moonraker gives every file of its folders to each device that
it trusts, which is the whole home network by default: the file is listed on Mainsail's Machine
page, and it goes into every backup of that folder.

**If you set the unit up before December 30, 2026,** it names `~/printer_data/config/telemetry.env`.
Move that file, name the new one in your copy of the unit, and restart the collector:

```bash
sudo install -m 600 -o root -g root ~/printer_data/config/telemetry.env /etc/klipper-telemetry.env
rm ~/printer_data/config/telemetry.env
sudo sed -i 's|^EnvironmentFile=.*|EnvironmentFile=-/etc/klipper-telemetry.env|' \
    /etc/systemd/system/klipper-telemetry.service
sudo systemctl daemon-reload
sudo systemctl restart klipper-telemetry
```

Then change the password or the token, in the database and in the new file: every device on your
network could read the old one, and backups of the config folder still have it. For the `collector`
of the setup above, on the server:

```bash
docker compose exec influxdb influx -username admin -password 'the INFLUX_ADMIN_PASSWORD of .env' \
    -execute "SET PASSWORD FOR collector = 'a new password'"
```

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
for Prusa's handler, the HTTP writes with a backlog, a server that does not answer, reconnecting,
where the unit file keeps the password). `run_tool_offset_test.py`
runs it against the simulated printer through a print-like sequence with tool changes, and
checks that every field that the dashboard asks for is in the record.
