#!/bin/bash
# An update with coreone/install.sh as an owner runs it, in a home of its
# own: a Raspberry Pi whose installer is older than the version it installs
# (the one of origin/main, or of the commit before), a repository to update
# from, a Dockside, and stand-ins for Moonraker, sudo and systemctl.  The old
# installer hands over to the new one, which updates Dockside without sudo
# and checks the installation at its end.  And no print is interrupted: not
# one of a file, and not one that a host streams (#303).  Run it as a user,
# not as root.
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
         coreone/host/dockside-web.sh coreone/host/check-install.sh coreone/bbf-puppies.py; do
  mkdir -p "$UP/$(dirname "$F")"
  cp "$ROOT/$F" "$UP/$F"
done
printf '%s\n' "$OLD" > "$UP/coreone/install.sh"
sed -i.bak "s/^DOCKSIDE_COMMIT=\".*\"\$/DOCKSIDE_COMMIT=\"$DS_ONE\"/" "$UP/coreone/host/dockside-web.sh"
rm -f "$UP/coreone/host/dockside-web.sh.bak"
"${G[@]}" -C "$UP" add . && "${G[@]}" -C "$UP" commit -qm old
# (one with the hand-over, older than the new one)
{ cat "$ROOT/coreone/install.sh"; echo "# (an older one)"; } > "$UP/coreone/install.sh"
"${G[@]}" -C "$UP" commit -qam mid
cp "$ROOT/coreone/install.sh" "$UP/coreone/install.sh"
sed -i.bak "s/^DOCKSIDE_COMMIT=\".*\"\$/DOCKSIDE_COMMIT=\"$DS_TWO\"/" "$UP/coreone/host/dockside-web.sh"
rm -f "$UP/coreone/host/dockside-web.sh.bak"
"${G[@]}" -C "$UP" commit -qam new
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
chmod +x "$TMP/bin/"*

run() {
  : > "$TMP/sudo.log"
  (cd "$TMP" && env HOME="$H" PATH="$TMP/bin:$PATH" SUDO_LOG="$TMP/sudo.log" \
      COREONE_REPO_URL="$UP" COREONE_MOONRAKER="http://127.0.0.1:$(cat "$TMP/port")" \
      COREONE_UDEV_RULE="$TMP/udev.rule" COREONE_DOCKSIDE_UNIT="$TMP/dockside.service" \
      COREONE_DISPLAYS="$TMP/none/*" COREONE_STARTUP_WAIT=0 COREONE_HOME="$H" \
      COREONE_WEB=http://127.0.0.1:9 COREONE_XBUDDY="$TMP/xbuddy" \
      DOCKSIDE_TEST_URL="$DS" DOCKSIDE_TEST_HOME="$H" DOCKSIDE_SITE="$SITE" \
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
# over finds it too, and puts the file of the tool offset sensor in place
# (a .bbf made up here: a header, then the resources with that file).  The
# installer edits printer.cfg with GNU sed, as the Raspberry Pi has it
if ! sed --version > /dev/null 2>&1; then
  echo "skipped: a .bbf named by a relative path (this sed is not GNU sed)"
else
back
python3 - "$TMP/prusa.bbf" "$ROOT/coreone/bbf-puppies.py" <<'PYEOF'
import importlib.util, io, struct, sys, tarfile
out, tool = sys.argv[1:3]
spec = importlib.util.spec_from_file_location("bbf_puppies", tool)
bbf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bbf)
tar_bytes = io.BytesIO()
with tarfile.open(fileobj=tar_bytes, mode="w") as tar:
    data = b"the firmware of the sensor"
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
cmp -s <(printf 'the firmware of the sensor') "$H/printer_data/indx/fw-tool_offset_sensor.bin" \
  || fail "the file of the tool offset sensor is not in place"
ok "a .bbf named by a relative path is found by the installer that takes over"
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
echo "PASSED"
