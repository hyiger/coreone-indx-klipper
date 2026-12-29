# Moonraker checks shared by simulator controls and the Dockside kiosk.
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
from pathlib import Path
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ADDRESS = "127.0.0.1:17125"
URL = "http://" + ADDRESS
ACTIVITY = ("/printer/objects/query?print_stats&indx_toolchanger=print_active,host_print"
            "&pause_resume=is_paused&virtual_sdcard=is_active&webhooks=state"
            "&idle_timeout=state&gcode_macro%20PRINT_AFTER=file")


def request(path, url=URL):
    with urlopen(url + path, timeout=4) as f:
        return json.load(f)["result"]


def require_idle(status, offline=False, restoring=False):
    if not isinstance(status, dict) or not status:
        raise SystemExit("Missing printer status")

    def field(name, key):
        obj = status.get(name)
        return obj.get(key) if isinstance(obj, dict) else None

    # A stopped simulator cannot resume its stale paused job. This exception
    # is only for returning the kiosk, never for uploading or testing.
    firmware = field("webhooks", "state")
    if restoring and firmware in ("error", "shutdown"):
        return
    state = field("print_stats", "state")
    flags = [field("indx_toolchanger", "print_active"),
             field("indx_toolchanger", "host_print"),
             field("pause_resume", "is_paused"), field("virtual_sdcard", "is_active")]
    motion = field("idle_timeout", "state")
    scheduled = field("gcode_macro PRINT_AFTER", "file")
    if state in ("printing", "paused") or any(flags):
        raise SystemExit("A job is running or paused. Finish or cancel it first.")
    if scheduled:
        raise SystemExit("A print is waiting. Run PRINT_AFTER CANCEL=1 first.")
    if motion == "Printing":
        raise SystemExit("The printer is busy. Wait for commands to finish.")
    if not offline and (state not in ("standby", "complete", "cancelled", "error")
                        or any(flag is not False for flag in flags)
                        or motion not in ("Idle", "Ready") or scheduled != ""
                        or firmware != "ready"):
        raise SystemExit("Cannot confirm that the printer is idle. Use --offline "
                         "only after independently confirming it is idle.")


def upload(path):
    if not path.is_file() or any(c in str(path.absolute()) for c in '"\\\r\n'):
        raise SystemExit("Specify an existing file with a simple path")
    # Stream the file from disk. A large slice can exhaust the Pi's RAM.
    reply = subprocess.check_output(
        ["curl", "--noproxy", "*", "-fsS", "-F", 'file=@"%s"' % path.absolute(),
         "-F", "root=gcodes", "-F", "print=true", URL + "/server/files/upload"])
    if not json.loads(reply).get("print_started"):
        raise SystemExit("Moonraker did not start the job: %s" % reply.decode())
    print("Started " + path.name)


def check_outgoing(address, offline):
    try:
        require_idle(request(ACTIVITY, "http://" + address)["status"],
                     offline=offline, restoring=address == ADDRESS)
    except HTTPError as error:
        if not offline or error.code not in (502, 503, 504):
            raise SystemExit("Cannot check %s (%s)" % (address, error))
    except (URLError, TimeoutError, ConnectionError) as error:
        if not offline:
            raise SystemExit("Cannot reach %s (%s). Use --offline only if the "
                             "printer is disconnected and idle." % (address, error))
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit("Cannot confirm %s is idle (%s)" % (address, error))


def switch(config, action, offline):
    import configparser
    if action == "install":
        check_outgoing("127.0.0.1:7125", offline)
        return
    cfg = configparser.ConfigParser(interpolation=None)
    with open(config) as f:
        cfg.read_file(f)
    address = cfg.get("dockside", "printer", fallback="127.0.0.1:7125")
    if action == "use" and address == ADDRESS:
        raise SystemExit("Dockside already points at the simulator")
    if action == "restore" and address != ADDRESS:
        print("already-restored")
        return
    check_outgoing(address, offline)
    if action == "use":
        if not cfg.has_section("dockside"):
            cfg.add_section("dockside")
        cfg["dockside"].update(printer=ADDRESS, control="yes")
        cfg.write(sys.stdout)


if __name__ == "__main__":
    if sys.argv[1] == "print":
        # Confirm the host reaches the same service as docker exec.
        info = request("/printer/info")
        if (info["config_file"] != "/home/sim/coreone-sim-data/config/printer.cfg"
                or info["state"] != "ready"):
            raise SystemExit("The simulator is not ready on this Pi")
        require_idle(request(ACTIVITY)["status"])
        upload(Path(sys.argv[2]))
    else:
        switch(sys.argv[1], sys.argv[2], sys.argv[3] == "yes")
