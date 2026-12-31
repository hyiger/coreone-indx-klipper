#!/bin/bash
# An update with coreone/install.sh as an owner runs it, in a home of its
# own: a Raspberry Pi whose installer is older than the version it installs
# (the one of origin/main, or of the commit before), a repository to update
# from, a Dockside, and stand-ins for Moonraker, sudo and systemctl.  The old
# installer hands over to the new one, which updates Dockside without sudo
# and checks the installation at its end.  And no print is interrupted: not
# one of a file, and not one that a host streams (#303).  An update that is
# cut off leaves a whole Klipper, or none that runs, the services of Filament
# DB go with Klipper, and what the check advises is a command that the
# installer takes, for the version that is there.  Run it as a user, not as
# root.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
[ "$(id -u)" != 0 ] || { echo "run this as a user, not as root"; exit 1; }
TMP="$(mktemp -d)"
SERVER=""
trap '[ -z "$SERVER" ] || kill "$SERVER" 2> /dev/null; rm -rf "$TMP"' EXIT
fail() { echo "FAIL $*"; [ ! -f "$TMP/out" ] || tail -n 40 "$TMP/out"; exit 1; }
ok()   { echo "ok   $*"; }
G=(git -c user.name=t -c user.email=t@example.com -c init.defaultBranch=main)

# An installer from before the hand-over: the one of 2026-12-19 on main
OLD="$(git -C "$ROOT" show 5c3e57a0:coreone/install.sh 2> /dev/null || true)"
[ -n "$OLD" ] || OLD="$(cat "$ROOT/coreone/install.sh")"

# A Dockside: the version on the Raspberry Pi, and the one of the update
DS="$TMP/dockside.git"
"${G[@]}" init -q "$DS"
mkdir -p "$DS/app" "$DS/pi"
echo one > "$DS/app/index.html"; echo one > "$DS/pi/install.sh"
"${G[@]}" -C "$DS" add . && "${G[@]}" -C "$DS" commit -qm one
DS_ONE="$(git -C "$DS" rev-parse HEAD)"
echo two > "$DS/app/index.html"
"${G[@]}" -C "$DS" commit -qam two
DS_TWO="$(git -C "$DS" rev-parse HEAD)"

# The repository to update from: what the installer needs of it, first with
# the old installer, then with this one (naming the new Dockside)
UP="$TMP/upstream"
"${G[@]}" init -q "$UP"
for F in coreone/config/printer.cfg coreone/host/requirements.txt \
         coreone/host/99-coreone-indx.rules scripts/klippy-requirements.txt \
         coreone/host/dockside-web.sh coreone/host/check-install.sh coreone/bbf-puppies.py \
         coreone/host/filament-db.sh coreone/host/filament_db_bridge.py coreone/host/nfc_reader.py; do
  mkdir -p "$UP/$(dirname "$F")"
  cp "$ROOT/$F" "$UP/$F"
done
printf '%s\n' "$OLD" > "$UP/coreone/install.sh"
sed -i.bak "s/^DOCKSIDE_COMMIT=\".*\"\$/DOCKSIDE_COMMIT=\"$DS_ONE\"/" "$UP/coreone/host/dockside-web.sh"
rm -f "$UP/coreone/host/dockside-web.sh.bak"
# (a large file, for the updates that are cut off below, and one that goes)
mkdir "$UP/klippy"
head -c 300000 /dev/zero | tr '\0' 1 > "$UP/klippy/large.py"
echo one > "$UP/klippy/gone.py"
"${G[@]}" -C "$UP" add . && "${G[@]}" -C "$UP" commit -qm old
# (one with the hand-over, older than the new one)
{ cat "$ROOT/coreone/install.sh"; echo "# (an older one)"; } > "$UP/coreone/install.sh"
"${G[@]}" -C "$UP" commit -qam mid
cp "$ROOT/coreone/install.sh" "$UP/coreone/install.sh"
sed -i.bak "s/^DOCKSIDE_COMMIT=\".*\"\$/DOCKSIDE_COMMIT=\"$DS_TWO\"/" "$UP/coreone/host/dockside-web.sh"
rm -f "$UP/coreone/host/dockside-web.sh.bak"
head -c 300000 /dev/zero | tr '\0' 2 > "$UP/klippy/large.py"
echo two > "$UP/klippy/added.py"; echo two > "$UP/klippy/zz.py"
rm "$UP/klippy/gone.py"
"${G[@]}" -C "$UP" add . && "${G[@]}" -C "$UP" commit -qm new
NEW="$(git -C "$UP" rev-parse HEAD)"

# The Raspberry Pi: MainsailOS's places, on the old version, Dockside served
H="$TMP/home"
mkdir -p "$H/klippy-env/bin" "$H/printer_data/config" "$H/mainsail"
git clone -q "$UP" "$H/klipper"
git -C "$H/klipper" checkout -q -B main HEAD~1
git clone -q "$DS" "$H/dockside"
git -C "$H/dockside" checkout -q -B main "$DS_ONE"
printf '#!/bin/sh\nexit 0\n' > "$H/klippy-env/bin/pip"
printf '#!/bin/sh\nexit 0\n' > "$H/klippy-env/bin/python"
chmod +x "$H/klippy-env/bin/"*
printf '[server]\nhost: 0.0.0.0\n' > "$H/printer_data/config/moonraker.conf"
printf 'klipper_mcu\nwebcamd\n' > "$H/printer_data/moonraker.asvc"
SITE="$TMP/mainsail.site"
printf 'server {\n    location / {\n        root %s/mainsail;\n    }\n}\n' "$H" > "$SITE"
sed -n '/^edit_site() {$/,/^}$/p' "$ROOT/coreone/host/dockside-web.sh" > "$TMP/edit_site.sh"
# shellcheck disable=SC1091
. "$TMP/edit_site.sh"
HOME_DIR="$H" edit_site add "$TMP/site.new"
cp "$TMP/site.new" "$SITE"
cp "$ROOT/coreone/host/99-coreone-indx.rules" "$TMP/udev.rule"

# Moonraker: answers, and writes down what it is told.  What Klipper says
# of its objects is in the file "status": a line for each time that it is
# asked, the HTTP status and the objects.  The last line stays.
cat > "$TMP/moonraker.py" <<'EOF'
import http.server, json, sys
LOG, STATUS = sys.argv[1:3]
def next_status():
    with open(STATUS) as f:
        lines = f.read().splitlines()
    if len(lines) > 1:
        with open(STATUS, "w") as f:
            f.write("\n".join(lines[1:]) + "\n")
    code, body = lines[0].split(" ", 1)
    return int(code), body
class Handler(http.server.BaseHTTPRequestHandler):
    def answer(self, body):
        data = json.dumps(body).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path.startswith("/printer/objects/query?"):
            code, body = next_status()
            if code == 200 and body.startswith("{"):
                # (as klippy: the objects that were asked for, and {} for
                # one that it does not have)
                there = json.loads(body)
                body = json.dumps({"result": {"status": {
                    name: there.get(name, {})
                    for name in self.path.split("?", 1)[1].split("&")}}})
            self.send_response(code); self.end_headers()
            self.wfile.write(body.encode())
        elif self.path == "/server/info":
            self.answer({"result": {}})
        else:
            self.send_response(404); self.end_headers()
    def do_POST(self):
        with open(LOG, "a") as f:
            f.write(self.path + "\n")
        self.answer({"result": "ok"})
    def log_message(self, *args):
        pass
server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()
EOF
# klipper <line of "status">...
klipper() { printf '%s\n' "$@" > "$TMP/status"; }
IDLE='200 {"print_stats": {"state": "standby"}}'
klipper "$IDLE"
python3 "$TMP/moonraker.py" "$TMP/moonraker.log" "$TMP/status" > "$TMP/port" &
SERVER=$!
disown "$SERVER"
for _ in $(seq 50); do [ -s "$TMP/port" ] && break; sleep 0.1; done
mkdir -p "$TMP/bin"
cat > "$TMP/bin/sudo" <<'EOF'
#!/bin/sh
echo "sudo $*" >> "$SUDO_LOG"
exit 0
EOF
printf '#!/bin/sh\nexit 3\n' > "$TMP/bin/systemctl"
# git: the real one.  The commands that are named in the file "cut" have no
# room for a file of more than 100 kB: they end with an error, or are killed
# with a "killed" in it (and leave what git leaves then)
GIT="$(command -v git)"
cat > "$TMP/bin/git" <<EOF
#!/bin/bash
CUT="$TMP/cut" WHAT="\$1"
[ "\$WHAT" != -C ] || WHAT="\$3"
if grep -qsx -- "\$WHAT" "\$CUT"; then
  grep -qx killed "\$CUT" || trap '' XFSZ
  ulimit -c 0; ulimit -f 100
fi
exec "$GIT" "\$@"
EOF
# (is another git at work?  Not one of this machine's: that is said here)
printf '#!/bin/sh\n[ -e "%s/git-runs" ]\n' "$TMP" > "$TMP/bin/pgrep"
chmod +x "$TMP/bin/"*

run() {
  : > "$TMP/sudo.log"
  (cd "$TMP" && env HOME="$H" PATH="$TMP/bin:$PATH" SUDO_LOG="$TMP/sudo.log" \
      COREONE_REPO_URL="$UP" COREONE_MOONRAKER="http://127.0.0.1:$(cat "$TMP/port")" \
      COREONE_UDEV_RULE="$TMP/udev.rule" COREONE_DOCKSIDE_UNIT="$TMP/dockside.service" \
      COREONE_DISPLAYS="$TMP/none/*" COREONE_STARTUP_WAIT=0 COREONE_HOME="$H" \
      COREONE_WEB=http://127.0.0.1:9 COREONE_XBUDDY="$TMP/xbuddy" \
      DOCKSIDE_TEST_URL="$DS" DOCKSIDE_TEST_HOME="$H" DOCKSIDE_SITE="$SITE" \
      COREONE_UNITS="$TMP/units" FILAMENT_DB_BRIDGE_UNIT="$TMP/units/filament-db-bridge.service" \
      FILAMENT_DB_QUADLET="$TMP/units/filament-db.container" FILAMENT_DB_ETC="$TMP/units/etc" \
      bash "$@") > "$TMP/out" 2>&1
}

# back [<commits before the new one>]: the Raspberry Pi on an older version
back() {
  git -C "$H/klipper" checkout -q -B main "$NEW~${1:-1}"
  git -C "$H/dockside" checkout -q -B main "$DS_ONE"
  : > "$TMP/moonraker.log"
}
checked() {
  grep -q "Checking the installation" "$TMP/out" && grep -q "^PROBLEM\|^OK" "$TMP/out"
}
says() { grep -q -- "$1" "$TMP/out" || fail "it does not say '$1'"; }

# 1. An installer from before the hand-over: it moves Klipper on and leaves
# Dockside, and the installer that is there then, run once more as the
# guide says, does the rest
back 2
cp "$H/klipper/coreone/install.sh" "$TMP/old-install.sh"
if ! grep -q "goes on" "$TMP/old-install.sh"; then
  run "$TMP/old-install.sh" --version main || fail "the update ended with an error"
  [ "$(git -C "$H/klipper" rev-parse HEAD)" = "$NEW" ] || fail "Klipper is not at the new version"
  run "$H/klipper/coreone/install.sh" --version main || fail "the second run ended with an error"
  [ "$(git -C "$H/dockside" rev-parse HEAD)" = "$DS_TWO" ] || fail "Dockside is not at the new version"
  checked || fail "the installation was not checked"
  [ ! -s "$TMP/sudo.log" ] || fail "sudo was asked: $(cat "$TMP/sudo.log")"
  ok "an installer from before: run once more, Dockside follows, without sudo, and it is checked"
  grep -qx dockside "$H/printer_data/moonraker.asvc" || fail "dockside is not in moonraker.asvc"
  grep -q "^/server/restart" "$TMP/moonraker.log" || fail "Moonraker was not restarted for it"
  ok "Moonraker may restart the display, and was restarted to know it"
else
  echo "skipped: an installer from before the hand-over (no history in this checkout)"
fi

# 2. An installer that has the hand-over and differs from the new one
back
{ cat "$ROOT/coreone/install.sh"; echo "# (an older one)"; } > "$TMP/old-install.sh"
run "$TMP/old-install.sh" --version main || fail "the update ended with an error"
[ "$(git -C "$H/klipper" rev-parse HEAD)" = "$NEW" ] || fail "Klipper is not at the new version"
grep -q "The installer of main goes on" "$TMP/out" || fail "the old installer did not hand over"
ok "an installer that differs moves Klipper on and hands over to the new one"
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$DS_TWO" ] || fail "Dockside is not at the new version"
! grep -v "udev" "$TMP/sudo.log" | grep -q . || fail "sudo was asked: $(cat "$TMP/sudo.log")"
checked || fail "the installation was not checked"
grep -q "pinned_commit: $NEW" "$H/printer_data/config/moonraker.conf" || fail "Klipper is not pinned"
ok "... and Dockside follows in the same run, without sudo; pinned and checked"

# 3. The .bbf of Prusa's named by a relative path: the installer that takes
# over finds it too, and puts it with the configuration files, where
# INDX_SETUP_SENSOR_FIRMWARE finds it and takes the file of the tool offset
# sensor out of it, after its check against what the printer ran.  The
# installer takes nothing out of it: the file of the sensor that is there
# stays, and the sensor is not switched on (#571).  (A .bbf made up here: a
# header, then the resources with the sensor's file of another version)
back
CFG="$H/printer_data/config/printer.cfg"
SENSOR="$H/printer_data/indx/fw-tool_offset_sensor.bin"
mkdir -p "$H/printer_data/indx"
printf 'the firmware that the sensor has' > "$SENSOR"
python3 - "$TMP/prusa.bbf" "$ROOT/coreone/bbf-puppies.py" <<'PYEOF'
import importlib.util, io, struct, sys, tarfile
out, tool = sys.argv[1:3]
spec = importlib.util.spec_from_file_location("bbf_puppies", tool)
bbf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bbf)
tar_bytes = io.BytesIO()
with tarfile.open(fileobj=tar_bytes, mode="w") as tar:
    data = b"the firmware of the sensor, of another version"
    info = tarfile.TarInfo("res/puppies/fw-tool_offset_sensor.bin")
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))
blob = bytearray(bbf.HEADER_SIZE)
struct.pack_into("<I", blob, bbf.FIRMWARE_SIZE_OFFSET, 0)
entry = tar_bytes.getvalue()
blob += bytes([bbf.TLV_RESOURCES_TARBALL]) + struct.pack("<I", len(entry)) + entry
open(out, "wb").write(blob)
PYEOF
run "$H/klipper/coreone/install.sh" --version main --prusa-bbf prusa.bbf \
  || fail "the update with a .bbf ended with an error"
grep -q "The installer of main goes on" "$TMP/out" || fail "it did not hand over"
[ "$(cat "$SENSOR")" = "the firmware that the sensor has" ] \
  || fail "the sensor's firmware file was replaced by the one of a .bbf that nothing checked"
grep -q '^#\[include .*coreone/config/tool_offset_sensor\.cfg\]' "$CFG" \
  || fail "the tool offset sensor was switched on for a .bbf that nothing checked"
cmp -s "$TMP/prusa.bbf" "$H/printer_data/config/prusa.bbf" \
  || fail "the .bbf is not with the configuration files"
ok "a .bbf named by a relative path is put with the configuration files, by the installer that takes over"
ok "... and nothing is taken out of it unchecked: the sensor's file and printer.cfg stay"
# Who takes the file out of it then: SETUP_PRINTER looks into a .bbf only as
# long as there is no file of the sensor.  With one there, the installer says
# that it stays, and names the command to type that replaces it
says "The file of the tool offset sensor that is there stays"
says "type INDX_SETUP_SENSOR_FIRMWARE in Mainsail's console"
! grep -q "SETUP_PRINTER.* takes the file" "$TMP/out" \
  || fail "it says that SETUP_PRINTER takes the sensor's file out of the .bbf, which it does not with a file there"
rm "$SENSOR"
run "$H/klipper/coreone/install.sh" --version main --prusa-bbf prusa.bbf \
  || fail "the run with a .bbf and no file of the sensor ended with an error"
says "SETUP_PRINTER (INDX_SETUP_SENSOR_FIRMWARE) takes the file of the tool offset sensor out of it"
! grep -q "that is there stays" "$TMP/out" || fail "it speaks of a file of the sensor, and there is none"
[ ! -e "$SENSOR" ] || fail "the installer wrote a file of the sensor itself"
printf 'the firmware that the sensor has' > "$SENSOR"
ok "... and it says who does: SETUP_PRINTER with no file of the sensor yet, the command to type with one there"
# (a file that is no firmware of Prusa's stops it before anything is changed)
back
BEFORE="$(git -C "$H/klipper" rev-parse HEAD)"
echo "no firmware" > "$TMP/other.bbf"
! run "$H/klipper/coreone/install.sh" --version main --prusa-bbf other.bbf \
  || fail "a file that is no .bbf of Prusa's was taken"
says "is not a firmware of Prusa's for a Core One with INDX"
[ "$(git -C "$H/klipper" rev-parse HEAD)" = "$BEFORE" ] && [ ! -e "$H/printer_data/config/other.bbf" ] \
  || fail "something was changed for a file that is no .bbf of Prusa's"
ok "a file that is no .bbf of Prusa's for INDX is refused before anything is changed"
# A new printer.cfg has the sensor on when its file is there: that one was set
# up before.  (The installer edits printer.cfg with GNU sed, as the Raspberry
# Pi has it)
if ! sed --version > /dev/null 2>&1; then
  echo "skipped: a new printer.cfg with the sensor's file there (this sed is not GNU sed)"
else
  run "$H/klipper/coreone/install.sh" --version main --new-config \
    || fail "the run with --new-config ended with an error"
  grep -q '^\[include .*coreone/config/tool_offset_sensor\.cfg\]' "$CFG" \
    || fail "the new printer.cfg does not have the sensor that was set up before"
  says "The tool offset sensor is on"
  ok "a new printer.cfg keeps the sensor on whose file is there"
fi

# 4. The older installer run where it is, in ~/klipper: the checkout puts
# the new one in its place before the two are compared
back
run "$H/klipper/coreone/install.sh" --version main || fail "the update ended with an error"
grep -q "The installer of main goes on" "$TMP/out" || fail "the installer in ~/klipper did not hand over"
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$DS_TWO" ] || fail "Dockside is not at the new version"
checked || fail "the installation was not checked"
ok "the older installer run in ~/klipper hands over too"

# 5. Again, by the installer that is there now: no hand-over, no sudo
run "$H/klipper/coreone/install.sh" --version main || fail "the run ended with an error"
! grep -q "goes on" "$TMP/out" || fail "the installer handed over to itself"
[ ! -s "$TMP/sudo.log" ] || fail "sudo was asked: $(cat "$TMP/sudo.log")"
ok "run again: no hand-over, no sudo"

# 6. What Klipper says and whether the installer goes on then: the check
# alone, out of the script
{
  grep -E '^(say|stop)\(\)' "$ROOT/coreone/install.sh"
  sed -n '/^check_no_print() {$/,/^}$/p' "$ROOT/coreone/install.sh"
} > "$TMP/check.sh"
grep -q '^check_no_print()' "$TMP/check.sh" || fail "no check_no_print in install.sh"
# goes|stops <--unchecked: 0 or 1> <what> <line of "status"> [<in the message>]
check() {
  klipper "$2"
  # shellcheck disable=SC1091,SC2034
  (MOONRAKER="http://127.0.0.1:$(cat "$TMP/port")" UNCHECKED="$1"
   . "$TMP/check.sh"; check_no_print) > "$TMP/out" 2>&1
}
goes()  { check "$1" "$3" || fail "$2: it does not go on (--unchecked: $1)"; }
stops() {
  ! check "$1" "$3" || fail "$2: it goes on (--unchecked: $1)"
  grep -q "$4" "$TMP/out" || fail "$2: it does not say why"
}
HOST='"job": 1, "job_source": "host", "print_active": true, "pause_without_print": false'
# (what a host's print and its pause are to Klipper)
HOST_PRINTS="200 {\"print_stats\": {\"state\": \"standby\"}, \"indx_toolchanger\": {$HOST, \"job_state\": \"printing\"}}"
HOST_PAUSED="200 {\"print_stats\": {\"state\": \"standby\"}, \"indx_toolchanger\": {$HOST, \"job_state\": \"paused\"}}"
for U in 0 1; do
  # (a Klipper without the tool changer, one whose tool changer tells of
  # no print yet, and this one)
  goes $U "stock Klipper" "$IDLE"
  goes $U "an older Klipper" '200 {"print_stats": {"state": "complete"}, "indx_toolchanger": {"state": "ready"}}'
  goes $U "idle" '200 {"print_stats": {"state": "standby"}, "indx_toolchanger": {"job": 3, "job_source": null, "job_state": "none", "print_active": false, "pause_without_print": false}}'
  goes $U "Klipper does not run" '503 {"error": {"code": 503, "message": "Klippy Host not connected"}}'
  for S in printing paused; do
    stops $U "a file, $S" "200 {\"print_stats\": {\"state\": \"$S\"}}" "a print is running.*'$S'"
    stops $U "a file, $S, of this Klipper" "200 {\"print_stats\": {\"state\": \"$S\"}, \"indx_toolchanger\": {\"job_source\": \"file\", \"job_state\": \"$S\", \"print_active\": true}}" "a print is running.*'$S'"
  done
  stops $U "a host prints" "$HOST_PRINTS" "a print of a host is running or paused"
  stops $U "a host has paused" "$HOST_PAUSED" "a print of a host is running or paused"
  # (a Klipper that has no print job yet, or no print_stats; and what is
  # left of a host's print after its file)
  stops $U "a host, older Klipper" '200 {"print_stats": {"state": "standby"}, "indx_toolchanger": {"print_active": true}}' "a print of a host"
  stops $U "a host, no print_stats" '200 {"indx_toolchanger": {"print_active": true}}' "a print of a host"
  stops $U "a host after its file" '200 {"print_stats": {"state": "complete"}, "indx_toolchanger": {"job_state": "none", "print_active": true, "pause_without_print": false}}' "a print of a host"
  stops $U "a pause with no print" '200 {"print_stats": {"state": "standby"}, "indx_toolchanger": {"job_state": "none", "print_active": true, "pause_without_print": true}}' "CLEAR_PAUSE"
done
# No answer that says it: only on the owner's word
for A in '200 not json' '200 {}' '404 {"error": {}}' '500 {"error": {}}'; do
  stops 0 "'$A'" "$A" "does not say whether a print runs"
  goes 1 "'$A'" "$A"
done
ok "whether a print runs: of a file, of a host, or not known"

# The files that it puts in place: whole or not at all, with a full disk (a
# stand-in for cat: a part of the file, and an error), also through a link
{
  grep -E '^(say|stop)\(\)' "$ROOT/coreone/install.sh"
  sed -n '/^put_file() {$/,/^}$/p' "$ROOT/coreone/install.sh"
} > "$TMP/put.sh"
grep -q '^put_file()' "$TMP/put.sh" || fail "no put_file in install.sh"
mkdir -p "$TMP/put" "$TMP/full"
# shellcheck disable=SC2016
printf '#!/bin/sh\nhead -c 9 "$1"\nexit 1\n' > "$TMP/full/cat"
chmod +x "$TMP/full/cat"
echo "the new configuration" > "$TMP/new.conf"
# put <directory of stand-ins> <file>
put() {
  # shellcheck disable=SC1091
  (set -e; PATH="$1:$PATH"; . "$TMP/put.sh"; put_file "$TMP/new.conf" "$2") > "$TMP/out" 2>&1
}
! put "$TMP/full" "$TMP/put/a.conf" || fail "a full disk went unnoticed"
[ -z "$(ls "$TMP/put")" ] || fail "half a new file is there: $(ls "$TMP/put")"
echo before > "$TMP/put/a.conf"
chmod 640 "$TMP/put/a.conf"
ln -s "$TMP/put/a.conf" "$TMP/link.conf"
for F in "$TMP/put/a.conf" "$TMP/link.conf"; do
  ! put "$TMP/full" "$F" || fail "a full disk went unnoticed"
  grep -q "it is as it was" "$TMP/out" || fail "it does not say what became of the file"
  [ "$(cat "$TMP/put/a.conf")" = before ] || fail "the file is '$(cat "$TMP/put/a.conf")'"
done
for F in "$TMP/link.conf" "$TMP/put/b.conf"; do
  put "$TMP/bin" "$F" || fail "put_file $F"
  cmp -s "$TMP/new.conf" "$F" || fail "$F is not the new one"
done
[ -L "$TMP/link.conf" ] && [ -n "$(find "$TMP/put/a.conf" -perm 640)" ] || fail "the link, or the mode of the file"
[ "$(cd "$TMP/put" && echo * .*new*)" = "a.conf b.conf .*new*" ] || fail "files left behind: $(ls "$TMP/put")"
ok "a file is put in place whole, or stays as it was"

# 7. The installer itself in a print of a host: nothing is fetched, or, for
# one that began since, Klipper is not stopped.  Also with --unchecked
for S in "$HOST_PRINTS" "$HOST_PAUSED"; do
  for OPTION in "" --unchecked; do
    for FIRST in 0 1; do
      back
      BEFORE="$(git -C "$H/klipper" rev-parse HEAD)"
      if [ "$FIRST" = 1 ]; then klipper "$S"; else klipper "$IDLE" "$S"; fi
      ! run "$ROOT/coreone/install.sh" --version main ${OPTION:+"$OPTION"} \
        || fail "it went on in a print of a host"
      grep -q "a print of a host is running or paused" "$TMP/out" || fail "it does not say why it stops"
      [ "$(grep -c "Fetching" "$TMP/out")" = "$((1 - FIRST))" ] || fail "it stopped at another place"
      [ ! -s "$TMP/moonraker.log" ] || fail "Moonraker was told $(cat "$TMP/moonraker.log")"
      ! grep -q systemctl "$TMP/sudo.log" || fail "sudo was asked: $(cat "$TMP/sudo.log")"
      [ "$(git -C "$H/klipper" rev-parse HEAD)" = "$BEFORE" ] || fail "Klipper was changed"
    done
  done
done
klipper "$IDLE"
run "$ROOT/coreone/install.sh" --version main || fail "the update after the print ended with an error"
grep -q "services/stop?service=klipper" "$TMP/moonraker.log" || fail "Klipper was not stopped for the update"
ok "a print of a host, running or paused, also one that began since: Klipper is not stopped"

# 8. The checkout is cut off: by an error (a full card), or with git killed
K="$H/klipper"
told()  { [ "$(sed -n 's|^/machine/services/\(.*\)?service=klipper$|\1|p' "$TMP/moonraker.log" | tr '\n' ' ')" = "$1" ] \
            || fail "Klipper was told: $(tr '\n' ' ' < "$TMP/moonraker.log")"; }
# whole <commit>: all of it, nothing more, and nothing left behind in .git
whole() {
  [ "$(git -C "$K" rev-parse HEAD)" = "$1" ] || fail "Klipper is at another version"
  [ -z "$(git -C "$K" status --porcelain)" ] || fail "Klipper is not whole: $(git -C "$K" status --porcelain)"
  for F in "$K/.git/"coreone-* "$K/.git/"*.lock; do
    [ ! -e "$F" ] || fail "left behind: $F"
  done
}
# (git is at the new version already when it could not write a file, and at
# the one of before when it was killed)
half() {
  case "$(git -C "$K" rev-parse HEAD)" in "$BEFORE"|"$NEW") ;; *) fail "Klipper is at another version" ;; esac
  if git -C "$K" diff --quiet HEAD || [ ! -e "$K/.git/coreone-checkout" ]; then
    fail "Klipper is not half updated, as it should be here"
  fi
}
# cut <git's commands with no room, and "killed">
cut() { printf '%s\n' "$@" > "$TMP/cut"; }
for HOW in error killed; do
  # The files of before are put back, and Klipper runs with them
  back
  BEFORE="$(git -C "$K" rev-parse HEAD)"
  cut checkout "$HOW"
  ! run "$K/coreone/install.sh" --version main || fail "a checkout that was cut off went unnoticed ($HOW)"
  ! grep -q "goes on" "$TMP/out" || fail "it went on after the checkout ($HOW)"
  whole "$BEFORE"
  told "stop start "
  says "are whole again"; says "It can be run again"
  cut nothing
  run "$K/coreone/install.sh" --version main || fail "the update can not be run again ($HOW)"
  whole "$NEW"

  # They can not be put back: Klipper stays off, and the check says it
  back
  cut checkout reset "$HOW"
  ! run "$K/coreone/install.sh" --version main || fail "a checkout that was cut off went unnoticed ($HOW)"
  half
  told "stop "
  says "KLIPPER STAYS OFF"
  ! grep -q "It can be run again" "$TMP/out" || fail "it says less than what is to be done"
  ! run "$ROOT/coreone/host/check-install.sh" || fail "the check takes a half Klipper for right"
  says "PROBLEM  an update of Klipper was cut off"

  # Something else was changed by hand since: that is not to be lost
  cp -p "$K/scripts/klippy-requirements.txt" "$TMP/not-mine"
  echo "# mine" >> "$K/scripts/klippy-requirements.txt"
  : > "$TMP/moonraker.log"
  ! run "$K/.git/coreone-install.sh" --version main || fail "a file changed by hand was lost"
  says "were changed by hand"
  tail -n 1 "$K/scripts/klippy-requirements.txt" | grep -qx "# mine" || fail "a file changed by hand was lost"
  half
  told ""
  cp -p "$TMP/not-mine" "$K/scripts/klippy-requirements.txt"

  # The download fails now: the files of before are put back, and Klipper runs
  mv "$UP" "$UP.away"
  cut nothing
  cp -R "$K" "$TMP/half"
  ! run "$K/.git/coreone-install.sh" --version main || fail "an update without its repository"
  mv "$UP.away" "$UP"
  whole "$BEFORE"
  told "start "
  rm -rf "$K"; mv "$TMP/half" "$K"

  # What the message said to type finishes it, with the lock of a killed git
  touch "$K/.git/index.lock" "$TMP/git-runs"
  : > "$TMP/moonraker.log"
  ! run "$K/.git/coreone-install.sh" --version main || fail "the lock of a git that runs was taken away"
  says "git is at work"
  half
  rm "$TMP/git-runs"
  SPARE="$(sed -n 's/^ *bash \(.*\)$/\1/p' "$TMP/out")"
  case "$SPARE" in */klipper/.git/"coreone-install.sh --version main") ;; *) fail "it says to type: $SPARE" ;; esac
  : > "$TMP/moonraker.log"
  # shellcheck disable=SC2086
  run $SPARE || fail "the update that was cut off can not be finished ($HOW)"
  says "This one finishes it first"
  whole "$NEW"
  told "stop stop start "       # (the new version's installer goes on: it stops it too)
done
ok "an update that is cut off: Klipper is whole again, or stays off, and the next run finishes it"

# The Raspberry Pi lost its power when git was done, before all of it was on
# the card
back
run "$K/coreone/install.sh" --version main || fail "the update ended with an error"
echo "$BEFORE $NEW" > "$K/.git/coreone-checkout"
: > "$K/klippy/added.py"
run "$K/coreone/install.sh" --version main || fail "after a loss of power it can not be run again"
whole "$NEW"
# ... or before this script had named where the commits are from
git -C "$K" remote remove origin
run "$K/coreone/install.sh" --version main || fail "what it fetched itself is taken for commits of the owner"
whole "$NEW"
# A note that says nothing, and a whole Klipper
: > "$K/.git/coreone-checkout"
run "$K/coreone/install.sh" --version main || fail "an empty note stops it"
whole "$NEW"
ok "a loss of power at the end of it: the next run finishes it"

# A file of the owner's where the new version has one stays
back
echo mine > "$K/klippy/added.py"
! run "$K/coreone/install.sh" --version main || fail "a file of the owner's was lost"
says "is in the way of the new version"; says "added.py"
[ "$(cat "$K/klippy/added.py")" = mine ] || fail "a file of the owner's was lost"
rm "$K/klippy/added.py"
whole "$BEFORE"
told "stop start "
ok "a file of the owner's in the way of the new version stops it, and stays"

# Another version than the one that was cut off: nothing of that one stays
cut checkout reset
back
! run "$K/coreone/install.sh" --version main || fail "a checkout that was cut off went unnoticed"
cut nothing
half
"${G[@]}" -C "$UP" rm -q klippy/added.py
"${G[@]}" -C "$UP" commit -qm newer
run "$K/.git/coreone-install.sh" --version main || fail "a newer version after one that was cut off"
[ ! -e "$K/klippy/added.py" ] || fail "a file of the version that was cut off is left"
whole "$(git -C "$UP" rev-parse HEAD)"
ok "a newer version after one that was cut off"

# 9. The services of Filament DB, where they are installed: renewed when they
# are older than Klipper, with sudo only then.  (The script itself, with
# stand-ins for root and systemd.  The bridge runs for 1000 s, or 0)
mkdir -p "$TMP/units" "$TMP/asroot"
cat > "$TMP/bin/systemctl" <<'EOF'
#!/bin/sh
case "$1" in is-active) exit 3 ;; show) echo 4711 ;; *) echo "systemctl $*" >> "$FDB_LOG" ;; esac
EOF
printf '#!/bin/sh\ncat "%s/runs-for"\n' "$TMP" > "$TMP/bin/ps"
cat > "$TMP/bin/sudo" <<EOF
#!/bin/sh
echo "sudo \$*" >> "\$SUDO_LOG"
[ -z "\${SUDO_FAIL:-}" ] || exit 1
case "\$*" in *filament-db.sh*) PATH="$TMP/asroot:\$PATH" "\$@" ;; esac
EOF
printf '#!/bin/sh\necho 0\n' > "$TMP/asroot/id"
chmod +x "$TMP/bin/"* "$TMP/asroot/id"
export FDB_LOG="$TMP/fdb.log"
NEW="$(git -C "$UP" rev-parse HEAD)"
# (the new version has another container)
sed -i.bak 's/^FILAMENT_DB_IMAGE=.*/FILAMENT_DB_IMAGE="ghcr.io\/example\/filament-db:2.0.0"/' "$UP/coreone/host/filament-db.sh"
rm "$UP/coreone/host/filament-db.sh.bak"
"${G[@]}" -C "$UP" commit -qam container
NEW="$(git -C "$UP" rev-parse HEAD)"
git -C "$K" fetch -q "$UP" main
UNIT="$TMP/units/filament-db-bridge.service" CONTAINER="$TMP/units/filament-db.container"
old_services() { echo "User=1000" > "$UNIT"; echo "Image=ghcr.io/example/filament-db:1.0.0" > "$CONTAINER"; }
services() { back; : > "$FDB_LOG"; echo "$1" > "$TMP/runs-for"; shift; run "$@" "$K/coreone/install.sh" --version main; }
UPDATE="sudo bash $K/coreone/host/filament-db.sh update"

services 1000 || fail "the update ended with an error"
! grep -q filament "$TMP/sudo.log" "$FDB_LOG" "$TMP/out" || fail "Filament DB was touched, and it is not installed"
old_services
services 1000 || fail "the update ended with an error"
[ "$(cat "$TMP/sudo.log")" = "$UPDATE" ] || fail "sudo was asked: $(cat "$TMP/sudo.log")"
grep -qx "Image=ghcr.io/example/filament-db:2.0.0" "$CONTAINER" || fail "the container is not the one of the new version"
grep -qx "User=1000" "$UNIT" || fail "the bridge has another user"
grep -q "^ExecStart=.*filament_db_bridge.py" "$UNIT" || fail "the bridge is not the one of the new version"
[ "$(tr '\n' ';' < "$FDB_LOG")" = "systemctl daemon-reload;systemctl restart filament-db-bridge;" ] || fail "systemd was told: $(cat "$FDB_LOG")"
echo 0 > "$TMP/runs-for"
: > "$FDB_LOG"
run "$K/coreone/install.sh" --version main || fail "the run ended with an error"
[ ! -s "$TMP/sudo.log" ] && [ ! -s "$FDB_LOG" ] || fail "asked again, with nothing old: $(cat "$TMP/sudo.log")"
says "OK       Filament DB and its bridge to Klipper are the version of this Klipper"
ok "the services of Filament DB go with Klipper, with sudo when they are older and not else"

old_services
export SUDO_FAIL=1
services 0 || fail "Klipper's update failed with the one of Filament DB"
unset SUDO_FAIL
[ "$(git -C "$K" rev-parse HEAD)" = "$NEW" ] || fail "Klipper is not at the new version"
says "Klipper itself is up to date"
says "To try once more, type this: sudo $K/coreone/host/filament-db.sh update"
says "PROBLEM  Filament DB or its bridge to Klipper is older than this Klipper"
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$DS_TWO" ] || fail "Dockside was left out"
ok "... and when that fails, the update goes on and says what to type"

# 10. What the check advises is typed as it says it, and does what it says and
# no more (#574).  The installer's command in what the check said last:
advised() {
  sed -n 's|.*~/klipper/\(coreone/install\.sh\( --version [^ ]*\)\{0,1\}\).*|\1|p' "$TMP/out" | head -n 1
}
rm -f "$UNIT" "$CONTAINER"
# A Klipper from main with a Dockside of another version: the installer takes
# the version that the check names (a commit of main has no name for it)
git -C "$H/dockside" checkout -q -B main "$DS_ONE"
run "$K/coreone/host/check-install.sh" || true
says "PROBLEM  Dockside is another version"
ADVISED="$(advised)"
[ -n "$ADVISED" ] || fail "the check names no command of the installer for it"
# shellcheck disable=SC2086
run "$K/"$ADVISED || fail "the installer does not take what the check advises: $ADVISED"
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$DS_TWO" ] || fail "Dockside is not at the version of Klipper"
ok "a Klipper from main: the installer takes the command that the check advises"

# A release, with a newer one published since.  The tags of both are where
# the check looks for them (#572): the one that was installed in refs/tags,
# all that were fetched in refs/coreone/tags
git -C "$UP" tag v0.13.0-indx.1 "$NEW~1"
git -C "$UP" tag v0.13.0-indx.2 "$NEW"
cat > "$TMP/releases.json" <<'EOF'
[{"tag_name": "v0.13.0-indx.2", "draft": false, "assets": [
    {"name": "coreone-indx-klipper-v0.13.0-indx.2.bbf", "state": "uploaded"}]},
 {"tag_name": "v0.13.0-indx.1", "draft": false, "assets": [
    {"name": "coreone-indx-klipper-v0.13.0-indx.1.bbf", "state": "uploaded"}]}]
EOF
export COREONE_RELEASES_URL="file://$TMP/releases.json"
run "$K/coreone/install.sh" --version v0.13.0-indx.1 || fail "the installation of a release ended with an error"
[ "$(git -C "$K" describe --always --tags)" = v0.13.0-indx.1 ] || fail "Klipper is not at the release"
TAGS="$(git -C "$K" for-each-ref --format='%(refname)' refs/tags refs/coreone/tags | tr '\n' ' ')"
[ "$TAGS" = "refs/coreone/tags/v0.13.0-indx.1 refs/coreone/tags/v0.13.0-indx.2 refs/tags/v0.13.0-indx.1 " ] \
  || fail "the tags of the releases are not where the check looks for them: $TAGS"
ok "a release: its tag is in refs/tags, and those of all releases in refs/coreone/tags"
# A display is connected later.  What the check advises for it leaves Klipper
# at its release
mkdir "$TMP/none"
echo connected > "$TMP/none/status"
run "$K/coreone/host/check-install.sh" || true
says "NOTE     a display is connected and Dockside is not installed for it"
ADVISED="$(advised)"
[ -n "$ADVISED" ] || fail "the check names no command of the installer for it"
# shellcheck disable=SC2086
run "$K/"$ADVISED || fail "the installer does not take what the check advises: $ADVISED"
[ "$(git -C "$K" describe --always --tags)" = v0.13.0-indx.1 ] \
  || fail "the command that the check advises put Klipper $(git -C "$K" describe --always --tags) in the place of v0.13.0-indx.1"
grep -qxF "sudo $H/dockside/pi/install.sh --control --unchecked" "$TMP/sudo.log" \
  || fail "Dockside was not installed for the display: $(cat "$TMP/sudo.log")"
ok "a release: what the check advises for a new display leaves Klipper at its release"
echo "PASSED"
