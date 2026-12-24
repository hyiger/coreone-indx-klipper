#!/usr/bin/env bash
# Out-of-band SOFT ABORT — the ONLY way to interrupt a macro that holds the gcode mutex.
#
# WHY THIS EXISTS. `SOFT_ABORT` as a GCODE COMMAND is itself queued gcode, so while a long
# macro is running it sits behind that macro and never executes. soft_cancel.py says so in its
# own registration ("Mutex-bound helpers (only useful when idle, or in a file)...
# out-of-band callers should use the soft_cancel/abort webhook") — but nothing in the tree ever
# called that webhook, so in practice the out-of-band path did not exist.
#
# Found the hard way 2026-09-26: LOADCELL_PA_PROBE was started at the wrong Z, `SOFT_ABORT` was
# sent via Moonraker, it queued, the sweep kept extruding, and it took an emergency stop (which
# shuts the MCU down and needs a FIRMWARE_RESTART) to stop a mess that a soft abort should have
# handled cleanly.
#
# The webhook is dispatched from the reactor and NOT under the gcode mutex — the same path
# emergency_stop uses — so it can flip the flag while a blocking macro still holds the lock.
# Klippy's UDS protocol is one JSON object per message, terminated by 0x03.
#
# The printer configuration needs a [soft_cancel] section (an empty one does):
# without it klippy has no soft_cancel/abort endpoint and an abort is refused.
# What it interrupts: the heater waits (M109, M190, M191), TEMPERATURE_WAIT,
# SOAK_WAIT, G4, the probes (G28 Z, BED_MESH_CALIBRATE), the waits for a
# temperature of the port's own modules (the nozzle cleaner, the tool offset
# calibration, the auto retraction, the heater self-test) and
# LOADCELL_PA_PROBE between two measurements. A plain move runs to its end
# first. A file takes no further line, and no other file can be started until
# the print is cancelled.
#
#   ./soft-abort.sh              # abort
#   ./soft-abort.sh --info       # is there an abort to send? (changes nothing)
#
# Exit status: 0 done (--info: the endpoint is there), 1 no socket or an
# error from klippy, 2 no reply in time, 3 a reply that is not the one asked
# for, 4 (--info) klippy runs without the soft_cancel/abort endpoint.
set -euo pipefail

SOCK="${KLIPPY_UDS:-$HOME/printer_data/comms/klippy.sock}"
MODE=abort
[ "${1:-}" = "--info" ] && MODE=info

[ -S "$SOCK" ] || { echo "no klippy socket at $SOCK (set KLIPPY_UDS=)" >&2; exit 1; }

python3 - "$SOCK" "$MODE" <<'PY'
import json, socket, sys
sock_path, mode = sys.argv[1], sys.argv[2]
ENDPOINT = "soft_cancel/abort"
# (--info asks for the list of endpoints and never sends an abort)
method = "list_endpoints" if mode == "info" else ENDPOINT
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(5.0)
s.connect(sock_path)
s.sendall(json.dumps({"id": 1, "method": method, "params": {}}).encode() + b"\x03")
buf = b""
try:
    while b"\x03" not in buf:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
except socket.timeout:
    if mode == "info":
        print("timed out waiting for the list of endpoints", file=sys.stderr)
    else:
        print("timed out waiting for a reply (the abort may still have landed)",
              file=sys.stderr)
    sys.exit(2)
for raw in buf.split(b"\x03"):
    if not raw.strip():
        continue
    msg = json.loads(raw)
    if msg.get("id") == 1:
        # klippy answers {"id":1,"result":...} or {"id":1,"error":...}
        if "error" in msg:
            print("ERROR:", msg["error"], file=sys.stderr); sys.exit(1)
        result = msg.get("result")
        if mode == "info":
            endpoints = (result or {}).get("endpoints", [])
            if ENDPOINT not in endpoints:
                print("klippy answers, but has no %s endpoint: add a"
                      " [soft_cancel] section to the printer configuration"
                      " and restart klippy" % (ENDPOINT,), file=sys.stderr)
                sys.exit(4)
            print("ok: %s is there (%d endpoints)" % (ENDPOINT, len(endpoints)))
            sys.exit(0)
        print("ok:", json.dumps(result)[:300])
        sys.exit(0)
print("no reply to id=1; raw:", buf[:200], file=sys.stderr)
sys.exit(3)
PY
