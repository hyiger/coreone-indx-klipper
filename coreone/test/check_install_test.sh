#!/bin/bash
# coreone/host/check-install.sh against a Moonraker, a web server, a home and
# a /sys of its own: what it says, and with which exit code, for a printer
# that is right and for each thing that can be wrong.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
CHECK="$HERE/../host/check-install.sh"
TMP="$(mktemp -d)"
SERVER=""
trap '[ -z "$SERVER" ] || kill "$SERVER" 2> /dev/null; rm -rf "$TMP"' EXIT

# A web server that answers each path with what $TMP/answers.json says for
# it (read again for each request), and 404 for any other
cat > "$TMP/server.py" <<'EOF'
import http.server, json, sys
ANSWERS = sys.argv[1]
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        with open(ANSWERS) as f:
            answers = json.load(f)
        body = answers.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body).encode() if not isinstance(body, str) else body.encode()
        self.send_response(200); self.end_headers(); self.wfile.write(data)
    def log_message(self, *args):
        pass
server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()
EOF
echo '{}' > "$TMP/answers.json"
python3 "$TMP/server.py" "$TMP/answers.json" > "$TMP/port" &
SERVER=$!
for _ in $(seq 50); do [ -s "$TMP/port" ] && break; sleep 0.1; done
PORT="$(cat "$TMP/port")"

# The home: a Klipper of this project and a Dockside at the version it names
H="$TMP/home"
mkdir -p "$H/klipper/coreone/host" "$H/dockside/app"
git -C "$H/dockside" init -q
echo page > "$H/dockside/app/index.html"
git -C "$H/dockside" add . && git -C "$H/dockside" -c user.name=t -c user.email=t@example.com commit -qm one
PIN="$(git -C "$H/dockside" rev-parse HEAD)"
echo "#!/bin/bash" > "$H/klipper/coreone/install.sh"
echo "DOCKSIDE_COMMIT=\"$PIN\"" > "$H/klipper/coreone/host/dockside-web.sh"
git -C "$H/klipper" init -q
git -C "$H/klipper" add . && git -C "$H/klipper" -c user.name=t -c user.email=t@example.com commit -qm one
# (the tags as the installer leaves them: the releases that it fetched in
# refs/coreone/tags, and in refs/tags only the one that it installed)
git -C "$H/klipper" update-ref refs/coreone/tags/v0.13.0-indx.0 HEAD
echo "#!/bin/bash" > "$H/klipper/coreone/host/check-install.sh"
git -C "$H/klipper" add . && git -C "$H/klipper" -c user.name=t -c user.email=t@example.com commit -qm two
git -C "$H/klipper" tag v0.13.0-indx.1
git -C "$H/klipper" update-ref refs/coreone/tags/v0.13.0-indx.1 HEAD
COMMIT="$(git -C "$H/klipper" rev-parse --short=9 HEAD)"
touch "$TMP/xbuddy"
mkdir -p "$TMP/drm/card1-DSI-2" "$TMP/units" "$TMP/bin"
echo disconnected > "$TMP/drm/card1-DSI-2/status"
# (programs of the Raspberry Pi, as they answer there)
cat > "$TMP/bin/vcgencmd" <<'EOF'
#!/bin/sh
echo "throttled=${THROTTLED:-0x0}"
EOF
cat > "$TMP/bin/systemctl" <<'EOF'
#!/bin/sh
[ "${DOCKSIDE_ACTIVE:-1}" = 1 ]
EOF
chmod +x "$TMP/bin/"*

export COREONE_HOME="$H" COREONE_MOONRAKER="http://127.0.0.1:$PORT" \
  COREONE_WEB="http://127.0.0.1:$PORT" COREONE_XBUDDY="$TMP/xbuddy" \
  COREONE_DISPLAYS="$TMP/drm/card*-*/status" COREONE_UNITS="$TMP/units" \
  COREONE_STARTUP_WAIT=2 PATH="$TMP/bin:$PATH"

# answers <state> <state message> <firmware version> [<Klipper's version>]
# (NO_PAGE: the web server does not serve Dockside)
answers() {
  python3 - "$TMP/answers.json" "$1" "$2" "$3" "${4:-v0.13.0-1-g$COMMIT}" <<'EOF'
import json, os, sys
out, state, message, firmware, host = sys.argv[1:6]
answers = {
    "/server/info": {"result": {"klippy_state": state}},
    "/printer/info": {"result": {"state": state, "state_message": message,
                                 "software_version": host}},
    "/printer/objects/query?mcu": {"result": {"status": {"mcu": {
        "mcu_version": firmware}}}},
    "/dockside/app/index.html": "page",
}
if os.environ.get("NO_PAGE"):
    del answers["/dockside/app/index.html"]
json.dump(answers, open(out, "w"))
EOF
}

# expect <exit code> <what> <text that must be in the output>...
expect() {
  local WANT="$1" WHAT="$2" GOT=0
  shift 2
  "$CHECK" > "$TMP/out" 2>&1 || GOT=$?
  [ "$GOT" = "$WANT" ] || { cat "$TMP/out"; echo "FAIL $WHAT: exit $GOT, not $WANT"; exit 1; }
  for T in "$@"; do
    grep -qF -- "$T" "$TMP/out" || { cat "$TMP/out"; echo "FAIL $WHAT: no '$T'"; exit 1; }
  done
  # (whatever it advises: the installer only with a version that it takes.
  # Alone it would put the newest release in the place of this Klipper, #574)
  ! grep -F '~/klipper/coreone/install.sh' "$TMP/out" \
      | grep -qvE 'install\.sh --version (main|v[0-9.]+-indx\.[0-9]+)( |$)' \
    || { cat "$TMP/out"; echo "FAIL $WHAT: the installer is named without a version that it takes"; exit 1; }
  echo "ok   $WHAT"
}
# from_main / from_release: Klipper as "--version main" leaves it (the tag of
# the official Klipper behind it, and none of a release on it), and back
from_main()    { git -C "$H/klipper" tag -d v0.13.0-indx.1 > /dev/null; git -C "$H/klipper" tag v0.13.0 HEAD~1; }
from_release() { git -C "$H/klipper" tag -d v0.13.0 > /dev/null; git -C "$H/klipper" tag v0.13.0-indx.1; }
TODAY="(this also moves Klipper to today's main, which needs a new firmware file on the printer)"

GOOD="v0.13.0-1-g$COMMIT"
answers ready "Printer is ready" "$GOOD"
expect 0 "all of it right" "OK       Klipper for the Core One with INDX is installed: v0.13.0-indx.1" \
  "OK       Klipper is ready" "OK       the printer's firmware is the version of Klipper" \
  "OK       Dockside is the version of this Klipper" "OK       Dockside opens in a browser" \
  "Everything that was looked at is right."
! grep -q PROBLEM "$TMP/out" || { cat "$TMP/out"; echo "FAIL a PROBLEM when all is right"; exit 1; }

answers ready "Printer is ready" "v0.13.0-1-g0123456ab"
expect 1 "the firmware of another version" \
  "PROBLEM  the printer's firmware (v0.13.0-1-g0123456ab) is another version" \
  "Flash the firmware file of the version that is installed here: v0.13.0-indx.1"

answers ready "Printer is ready" "${COMMIT:0:7}"
expect 0 "a firmware that names its commit alone (a build without tags)" \
  "OK       the printer's firmware is the version of Klipper"

answers ready "Printer is ready" "?"
expect 0 "a firmware that names no commit" "NOTE     can not tell whether the firmware"

# (a release: Klipper and its firmware both say the tag)
answers ready "Printer is ready" v0.13.0-indx.1 v0.13.0-indx.1
expect 0 "the same release" "OK       the printer's firmware is the version of Klipper (v0.13.0-indx.1)"
# (two releases are two versions by their names: the one before, which was
# fetched and never installed here, and one that this Raspberry Pi has never
# heard of, as on a card from the image)
answers ready "Printer is ready" v0.13.0-indx.0 v0.13.0-indx.1
expect 1 "the firmware of the release before" \
  "PROBLEM  the printer's firmware (v0.13.0-indx.0) is another version than Klipper (v0.13.0-indx.1)"
answers ready "Printer is ready" "v0.13.0-indx.1" "v0.13.0-indx.1-dirty"
expect 0 "the release, with files changed by hand here" "OK       the printer's firmware is the version of Klipper"
answers ready "Printer is ready" "${COMMIT:0:7}" v0.13.0-indx.1
expect 0 "the release's commit alone in the firmware" "OK       the printer's firmware is the version of Klipper"
answers ready "Printer is ready" v0.13.0-indx.9 v0.13.0-indx.1
expect 1 "the firmware of a release that this checkout does not know" \
  "PROBLEM  the printer's firmware (v0.13.0-indx.9) is another version than Klipper (v0.13.0-indx.1)"
# (a Klipper from main says its commit: the tag of the firmware's release is
# looked up, also among those that were only fetched)
answers ready "Printer is ready" v0.13.0-indx.0
expect 1 "the firmware of a release under a Klipper from main" \
  "PROBLEM  the printer's firmware (v0.13.0-indx.0) is another version than Klipper ($GOOD)"
git -C "$H/klipper" update-ref refs/coreone/tags/v0.13.0-indx.2 HEAD
answers ready "Printer is ready" v0.13.0-indx.2
expect 0 "the firmware of the release that main is at" \
  "OK       the printer's firmware is the version of Klipper ($GOOD)"
git -C "$H/klipper" update-ref -d refs/coreone/tags/v0.13.0-indx.2
answers ready "Printer is ready" v0.13.0-indx.9
expect 0 "an unknown release under a Klipper from main" "NOTE     can not tell whether the firmware"

answers error "mcu 'mcu': Unable to connect
Once the underlying issue is corrected, use the \"RESTART\"" "$GOOD"
expect 1 "Klipper can not reach the board" \
  "PROBLEM  Klipper can not reach the printer: mcu 'mcu': Unable to connect" "USB cable"

answers error "Protocol error" "$GOOD"
expect 1 "a firmware that does not fit" "PROBLEM  the firmware on the printer does not fit this Klipper" \
  "Flash the firmware file of the same version as Klipper here (v0.13.0-indx.1)"

answers startup "Printer is not ready" "$GOOD"
expect 1 "Klipper still starting after the wait" "PROBLEM  Klipper has not reached the printer in 2 seconds"

answers error "Option 'x' is not valid in section 'y'" "$GOOD"
expect 1 "any other error, by its first line" "PROBLEM  Klipper is not ready (error): Option 'x' is not valid"

answers ready "Printer is ready" "$GOOD"
rm "$TMP/xbuddy"
expect 1 "no printer on USB" "PROBLEM  no printer on USB"
touch "$TMP/xbuddy"

echo "DOCKSIDE_COMMIT=\"0123456789abcdef0123456789abcdef01234567\"" > "$H/klipper/coreone/host/dockside-web.sh"
expect 1 "Dockside of another version" "PROBLEM  Dockside is another version than this Klipper's" \
  "Run ~/klipper/coreone/install.sh --version v0.13.0-indx.1 once more"
grep -qF "NOTE     files in $H/klipper were changed by hand" "$TMP/out" \
  || { cat "$TMP/out"; echo "FAIL a changed file is not named"; exit 1; }
echo "ok   ... and a file of Klipper changed by hand is named"
# (a Klipper from main says "v0.13.0-1-g<commit>" of itself, which the
# installer does not take: its name there is "main", and that is today's)
from_main
expect 1 "Dockside of another version, with a Klipper from main" \
  "Run ~/klipper/coreone/install.sh --version main once more $TODAY"
from_release
echo "0123 4567" > "$H/klipper/.git/coreone-checkout"
expect 1 "an update of Klipper that was cut off" "PROBLEM  an update of Klipper was cut off" \
  "bash $H/klipper/.git/coreone-install.sh --version"
! grep -q "changed by hand" "$TMP/out" || { cat "$TMP/out"; echo "FAIL ... taken for changed by hand"; exit 1; }
rm "$H/klipper/.git/coreone-checkout"
git -C "$H/klipper" checkout -q -- coreone/host/dockside-web.sh

# (filament-db.sh of this Klipper says what is old, or that it can not tell)
FDB="$H/klipper/coreone/host/filament-db.sh"
cat > "$FDB" <<'EOF'
[ "$1 $FILAMENT_DB_BRIDGE_UNIT" = "stale $COREONE_UNITS/filament-db-bridge.service" ] || echo "asked: $*"
[ -z "${STALE:-}" ] || echo "$STALE"
[ -z "${UNKNOWN:-}" ]
EOF
STALE=bridge expect 0 "no bridge of Filament DB installed" "Everything that was looked at is right."
! grep -q "Filament DB" "$TMP/out" || { cat "$TMP/out"; echo "FAIL ... and it is named"; exit 1; }
touch "$TMP/units/filament-db-bridge.service"
expect 0 "the bridge of Filament DB" "OK       Filament DB and its bridge to Klipper are the version of this Klipper"
STALE=bridge expect 1 "an older bridge of Filament DB" \
  "PROBLEM  Filament DB or its bridge to Klipper is older than this Klipper" "Type this: sudo $FDB update"
UNKNOWN=1 expect 0 "a bridge of an unknown age" "NOTE     can not tell whether Filament DB and its bridge"
rm "$TMP/units/filament-db-bridge.service" "$FDB"

NO_PAGE=1 answers ready "Printer is ready" "$GOOD"
expect 1 "a web server that does not serve Dockside" \
  "PROBLEM  the web server does not serve Dockside at /dockside/" \
  "Type this: sudo $H/klipper/coreone/host/dockside-web.sh"
answers ready "Printer is ready" "$GOOD"

touch "$TMP/units/dockside.service"
expect 0 "the display's service, no display" "OK       no display is connected"
echo connected > "$TMP/drm/card1-DSI-2/status"
expect 0 "a display, and Dockside on it" "OK       Dockside runs on the display"
DOCKSIDE_ACTIVE=0 expect 1 "a display, and Dockside not on it" \
  "PROBLEM  a display is connected, and Dockside does not run on it"
rm "$TMP/units/dockside.service"
expect 0 "a display without the service" \
  "NOTE     a display is connected and Dockside is not installed for it: ~/klipper/coreone/install.sh --version v0.13.0-indx.1 does that"
from_main
expect 0 "a display without the service, with a Klipper from main" \
  "Dockside is not installed for it: ~/klipper/coreone/install.sh --version main does that $TODAY"
from_release
echo disconnected > "$TMP/drm/card1-DSI-2/status"

THROTTLED=0x50005 expect 1 "too little power now" "PROBLEM  the Raspberry Pi gets too little power now"
THROTTLED=0x50000 expect 1 "too little power since the start" "PROBLEM  the Raspberry Pi got too little power since it started"

# (the official Klipper in ~/klipper has no installer to name: the one of the
# install guide, which takes the newest release, is right there)
git -C "$H/klipper" rm -q --cached coreone/install.sh
git -C "$H/klipper" -c user.name=t -c user.email=t@example.com commit -qm "another Klipper"
expect 1 "another Klipper in ~/klipper" "PROBLEM  $H/klipper is another Klipper" \
  "curl -fLO https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/install.sh" \
  "bash install.sh"
git -C "$H/klipper" reset -q --hard HEAD~1

kill "$SERVER"; wait "$SERVER" 2> /dev/null || true; SERVER=""
expect 1 "no Moonraker" "PROBLEM  Moonraker does not answer"
echo "PASSED"
