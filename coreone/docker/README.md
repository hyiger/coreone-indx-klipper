# A Klipper host in containers

For a Mac that runs Docker Desktop and has the xBuddy on one of its USB ports. Docker Desktop
cannot give a container that port, so the port is carried over TCP: `serial_bridge.py serve`
runs on the computer itself and offers the port, and the `klipper` container joins it to a
pseudo terminal that klippy opens as its `serial`.

**Not on Windows as it is.** `serial_bridge.py serve` uses POSIX terminals and says so when it
is started with a Python for Windows; it has no backend for a COM port. (On a Linux host it
runs, but Docker there can give the container the device itself, and the bridge is not
needed.) A Windows setup would need that backend, or the board inside a Linux environment,
and neither is provided or tried here.

| Container | What | Reached at |
|---|---|---|
| `klipper` | klippy of this checkout, and the other end of the bridge | — |
| `moonraker` | Moonraker (from PyPI) | `http://localhost:7125` |
| `mainsail` | the Mainsail web interface | `http://localhost:8080` |

**This is for bringing a printer up, not yet for printing.** Every message to the board takes
the way through the bridge and Docker's network, and Klipper tolerates only so much delay and
jitter there ("Timer too close"). How much this setup adds on Docker Desktop is not measured:
the `srtt` and `rttvar` of the `Stats` lines in `klippy.log` say it (they are written while the
printer is busy). Checked on Linux against
the simulated micro-controller only (connect, commands from Mainsail, loss and return of the
board with `FIRMWARE_RESTART`) — not on macOS, and not with a real board. On a
Linux host, give the container the device instead (`devices:`), without the bridge.

## Use

In the top of the checkout, with the board on USB — find its port with
`ls /dev/cu.usbmodem*` (macOS):

```
python3 coreone/docker/serial_bridge.py serve /dev/cu.usbmodemXXXX
```

Leave that running. In another terminal:

```
cd coreone/docker
mkdir -p printer_data/config printer_data/logs
KLIPPER_VERSION=$(git describe --always --tags --long --dirty) docker compose up -d --build
```

Then open <http://localhost:8080>. The first start puts a `printer.cfg` with nothing but the
board into `printer_data/config/`; add the printer's sections there (or on Mainsail's Machine
page) and `RESTART`. `printer_data/` is not committed: a real configuration does not belong in
this repository.

- Logs: `printer_data/logs/klippy.log`, and `docker compose logs -f klipper` for the bridge.
- After a change of the host code: `docker compose up -d --build` again.
- Stop: `docker compose down` (the bridge with Ctrl-C).
- `FIRMWARE_RESTART` takes the board off the USB bus for some seconds (the bootloader runs
  first). Both ends of the bridge wait for it; nothing has to be restarted by hand.
- `python3 coreone/docker/serial_bridge_test.py` tests the bridge without a board: an end
  that takes nothing (the other direction goes on, nothing is lost, and an end that never
  takes anything again is given up after 30 s, so that both sides start over), a client
  that closes or resets its connection while the port is away (also after it had sent
  something), and the next client once the port is back.
- The web interface and Moonraker are offered to this computer only (`127.0.0.1` in
  `docker-compose.yml`), and so is the bridge: Moonraker trusts every client it sees, and the
  bridge is the printer's serial port. Think twice before opening either to the network.
