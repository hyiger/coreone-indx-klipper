#!/bin/bash
# coreone/host/filament-db.sh as the user of Klipper: connect, on, off,
# forget and state, against a stand-in for Moonraker and for Filament DB on
# a port of this machine.  And install and update, with stand-ins for what
# they ask of the system.  Needs no root, no Podman and no network.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/../host/filament-db.sh"
TMP="$(mktemp -d)"
STUB_PID=""
trap '[ -z "$STUB_PID" ] || kill "$STUB_PID" 2> /dev/null; rm -rf "$TMP"' EXIT

ok()   { echo "ok   $*"; }
fail() { echo "FAIL $*"; exit 1; }

# Moonraker and Filament DB in one: POST /machine/services/<what> is noted
# in calls.txt, GET /api/filaments/types answers while answer.txt is there
cat > "$TMP/stub.py" <<'EOF'
import http.server, os, sys
d = sys.argv[1]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, body=b""):
        self.send_response(code); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        if self.path.startswith("/machine/services/"):
            with open(os.path.join(d, "calls.txt"), "a") as f: f.write(self.path + "\n")
            self.reply(200, b'{"result": "ok"}')
        else: self.reply(404)
    def do_GET(self):
        a = os.path.join(d, "answer.txt")
        if self.path == "/api/filaments/types" and os.path.exists(a):
            self.reply(200, open(a, "rb").read())
        elif self.path == "/":
            self.reply(200, b"<html></html>")
        else: self.reply(500)
s = http.server.HTTPServer(("127.0.0.1", 0), H)
open(os.path.join(d, "port"), "w").write(str(s.server_port))
s.serve_forever()
EOF
python3 "$TMP/stub.py" "$TMP" & STUB_PID=$!
for _ in $(seq 50); do [ -s "$TMP/port" ] && break; sleep 0.1; done
[ -s "$TMP/port" ] || fail "the stand-in did not start"
PORT="$(cat "$TMP/port")"

export FILAMENT_DB_ETC="$TMP/etc" FILAMENT_DB_MOONRAKER="http://127.0.0.1:$PORT" \
       FILAMENT_DB_URL="http://127.0.0.1:$PORT"
FDB() { "$SCRIPT" "$@" < "${IN:-/dev/null}" > "$TMP/out.txt" 2>&1; }
SECRET="mongodb+srv://someone:pa55word@cluster0.example.mongodb.net/filament-db?appName=Filaments"
CONN="$TMP/etc/connection.env"
calls() { tr '\n' ' ' < "$TMP/calls.txt" 2> /dev/null | sed 's/ $//'; }
says()  { grep -q -- "$1" "$TMP/out.txt" || { cat "$TMP/out.txt"; fail "$2: it does not say '$1'"; }; }
secret_not_said() { ! grep -q "pa55word" "$TMP/out.txt" || fail "$1: the connection string was printed"; }

# Not installed
! FDB on || fail "on without the install"
says "is not installed" "on without the install"
mkdir -m 700 "$TMP/etc"
ok "on and connect need the install first"

# connect: from the input, kept for this user alone, never printed
printf '%s\n' "$SECRET" > "$TMP/in.txt"
IN="$TMP/in.txt" FDB connect || { cat "$TMP/out.txt"; fail "connect"; }
secret_not_said connect
[ "$(cat "$CONN")" = "MONGODB_URI=$SECRET" ] || fail "connect wrote another file"
[ "$(stat -c '%a' "$CONN" 2> /dev/null || stat -f '%Lp' "$CONN")" = 600 ] || fail "the connection is not this user's alone"
[ ! -e "$TMP/calls.txt" ] || fail "connect while off: Moonraker was called ($(calls))"
ok "connect keeps the string in a file of this user alone, and does not print it"

# What connect refuses, and the string that is there stays
for BAD in "" "http://example.com/" "mongodb+srv://a b@example.net/x" "postgres://x"; do
  printf '%s\n' "$BAD" > "$TMP/in.txt"
  ! IN="$TMP/in.txt" FDB connect || fail "connect took '$BAD'"
  [ "$(cat "$CONN")" = "MONGODB_URI=$SECRET" ] || fail "a refused string ('$BAD') replaced the one that was there"
done
printf 'mongodb://filament-db.example:27017/filament-db\r\n' > "$TMP/in.txt"
IN="$TMP/in.txt" FDB connect || { cat "$TMP/out.txt"; fail "connect with a line end of Windows"; }
[ "$(cat "$CONN")" = "MONGODB_URI=mongodb://filament-db.example:27017/filament-db" ] \
  || fail "the line end of Windows is in the file"
printf '%s\n' "$SECRET" > "$TMP/in.txt"; IN="$TMP/in.txt" FDB connect
ok "connect refuses what is no connection string of MongoDB"

! FDB connect --verbose || fail "connect took an argument"
! FDB on "$SECRET" || fail "on took the connection string as an argument"
secret_not_said "on with an argument"
ok "the string is not taken from a command line"

# state while off
FDB state || fail "state while off"
says "off (the connection string is kept)" "state while off"

# on: the switch, and Moonraker starts the service
FDB on || { cat "$TMP/out.txt"; fail "on"; }
[ -e "$TMP/etc/on" ] || fail "on did not switch on"
[ "$(calls)" = "/machine/services/start?service=filament-db" ] || fail "on: Moonraker was called with $(calls)"
ok "on switches on, and has Moonraker start the service"

# state while on: not yet answering, then answering
! FDB state || fail "state said that it answers before it does"
says "not answering" "state before the database answers"
echo '["PLA", "PETG", "ASA"]' > "$TMP/answer.txt"
FDB state || { cat "$TMP/out.txt"; fail "state while it answers"; }
says "answering: 3 materials" "state while it answers"
ok "state tells starting, not answering and answering apart"

# connect while on: the service takes the new string
rm -f "$TMP/calls.txt"
IN="$TMP/in.txt" FDB connect
[ "$(calls)" = "/machine/services/restart?service=filament-db" ] || fail "connect while on: $(calls)"
ok "a new connection string while on restarts the service"

# off keeps the string, forget deletes it
rm -f "$TMP/calls.txt"
FDB off || fail "off"
[ ! -e "$TMP/etc/on" ] && [ -s "$CONN" ] || fail "off did not switch off, or took the string"
[ "$(calls)" = "/machine/services/stop?service=filament-db" ] || fail "off: $(calls)"
FDB forget || fail "forget"
[ ! -e "$CONN" ] || fail "forget did not delete the string"
FDB state && says "^off$" "state after forget"
! FDB on || fail "on without a connection string and without a terminal"
says "no connection string yet" "on without a connection string"
ok "off keeps the string, forget deletes it, on without one asks for connect"

# Moonraker not there
kill "$STUB_PID"; wait "$STUB_PID" 2> /dev/null || true; STUB_PID=""
IN="$TMP/in.txt" FDB connect
! FDB on || fail "on said it was on without Moonraker"
says "Moonraker did not start the service, and it stays off" "on without Moonraker"
[ ! -e "$TMP/etc/on" ] || fail "on left the switch on although the service did not start"
ok "on says so when Moonraker does not start the service, and stays off"

# The service that install writes (the function alone, out of the script)
sed -n '/^quadlet() {$/,/^}$/p' "$SCRIPT" > "$TMP/quadlet.sh"
grep -q "^quadlet" "$TMP/quadlet.sh" || fail "no quadlet function in the script"
# shellcheck disable=SC1091,SC2034  # (the variables are for quadlet)
eval "$(grep -E '^(FILAMENT_DB_IMAGE|PORT|UNIT)=' "$SCRIPT")"
ETC=/etc/filament-db CONNECTION=/etc/filament-db/connection.env SWITCH=/etc/filament-db/on
# shellcheck disable=SC1091
. "$TMP/quadlet.sh"
quadlet > "$TMP/service.container"
grep -qE "^Image=ghcr.io/hyiger/filament-db:1\.86\.0@sha256:[0-9a-f]{64}$" "$TMP/service.container" \
  || { cat "$TMP/service.container"; fail "the service has no Image= of the version and its digest"; }
for LINE in "DropCapability=all" "NoNewPrivileges=true" "PublishPort=127.0.0.1:3456:3000" \
    "EnvironmentFile=/etc/filament-db/connection.env" \
    "ConditionPathExists=/etc/filament-db/on" "ConditionPathExists=/etc/filament-db/connection.env" \
    "SuccessExitStatus=143" "WantedBy=multi-user.target"; do
  grep -qx "$LINE" "$TMP/service.container" || { cat "$TMP/service.container"; fail "the service has no '$LINE'"; }
done
! grep -E "^PublishPort=" "$TMP/service.container" | grep -qv "^PublishPort=127.0.0.1:" \
  || fail "the service answers on more than this machine"
ok "the service: the pinned version by digest, no capabilities, on this machine only, starts only when switched on"

# What remove leaves of Moonraker's list of services (that function alone,
# with stand-ins for the user and systemctl): the other ones, and all of
# it with a full disk (a stand-in for grep: a part of the list, an error)
{
  grep -E '^(say|stop)\(\)' "$SCRIPT"
  sed -n '/^remove_service() {$/,/^}$/p' "$SCRIPT"
} > "$TMP/remove.sh"
grep -q "^remove_service" "$TMP/remove.sh" || fail "no remove_service in the script"
mkdir -p "$TMP/account/printer_data" "$TMP/bin" "$TMP/full"
ASVC="$TMP/account/printer_data/moonraker.asvc"
printf '#!/bin/sh\necho "someone:x:1000:1000::%s:/bin/sh"\n' "$TMP/account" > "$TMP/bin/getent"
printf '#!/bin/sh\nexit 0\n' > "$TMP/bin/systemctl"
printf '#!/bin/sh\necho klip\nexit 2\n' > "$TMP/full/grep"
chmod +x "$TMP/bin/"* "$TMP/full/grep"
remove() {
  # shellcheck disable=SC1091,SC2034
  (set -e; PATH="$1:$TMP/bin:$PATH" UNIT=filament-db BRIDGE=b QUADLET="$TMP/q" BRIDGE_UNIT="$TMP/b"
   PENDING="$TMP/b.update"
   ETC="$TMP/none" CONNECTION="$TMP/none/c" SWITCH="$TMP/none/on"
   . "$TMP/remove.sh"; remove_service someone) > "$TMP/out.txt" 2>&1
}
printf 'klipper_mcu\nfilament-db\nwebcamd\n' > "$ASVC"
cp "$ASVC" "$TMP/list"
! remove "$TMP/full" || fail "remove: a full disk went unnoticed"
cmp -s "$ASVC" "$TMP/list" || fail "remove: half of the list is left: $(cat "$ASVC")"
remove "$TMP/bin" || { cat "$TMP/out.txt"; fail "remove"; }
[ "$(tr '\n' ' ' < "$ASVC")" = "klipper_mcu webcamd " ] || fail "remove: the list is $(cat "$ASVC")"
echo filament-db > "$ASVC"
remove "$TMP/bin" && [ -f "$ASVC" ] && [ ! -s "$ASVC" ] || fail "remove: a list of this service alone"
[ "$(ls "$TMP/account/printer_data")" = moonraker.asvc ] || fail "remove: files left behind"
ok "remove takes the service off the list of Moonraker, and leaves that whole"

# --- install and update, as root ------------------------------------------
# (the script in a folder of its own, next to programs of the bridge whose
# time is set here.  "someone" is whoever runs this test)
P="$TMP/program" ACCOUNT="$TMP/new account"
mkdir -p "$P" "$TMP/root" "$TMP/apt" "$TMP/tools" "$TMP/units" "$ACCOUNT/printer_data" \
  "$ACCOUNT/moonraker/moonraker/assets"
cp "$SCRIPT" "$P/filament-db.sh"
touch "$P/filament_db_bridge.py" "$P/nfc_reader.py"
printf 'klipper_mcu\nwebcamd\n' > "$ACCOUNT/moonraker/moonraker/assets/default_allowed_services"
MY_UID="$(id -u)" MY_GID="$(id -g)"
[ "$MY_UID" != 0 ] || MY_UID=1000 MY_GID=1000
export CALLS="$TMP/root.txt" APT="$TMP/apt" RUNS_FOR=0 RUNS_AS=4711 MY_UID MY_GID
cat > "$TMP/root/id" <<'EOF'
#!/bin/sh
case "$*" in
  -u) echo "${AS:-0}" ;;
  "-u someone") echo "$MY_UID" ;;
  "-g someone") echo "$MY_GID" ;;
  *) exit 1 ;;
esac
EOF
printf '#!/bin/sh\necho "someone:x:1:1::%s:/bin/sh"\n' "$ACCOUNT" > "$TMP/root/getent"
# (the bridge runs as process 4711, for $RUNS_FOR s)
cat > "$TMP/root/systemctl" <<'EOF'
#!/bin/sh
[ "$1" = show ] || { echo "systemctl $*" >> "$CALLS"; [ "$1 $2" != "${FAILS:-}" ]; exit; }
[ -z "${NO_SYSTEMD:-}" ] || exit 1
echo "$RUNS_AS"
EOF
cat > "$TMP/root/ps" <<'EOF'
#!/bin/sh
case "$*" in *4711) echo "   $RUNS_FOR" ;; *) exit 1 ;; esac
EOF
# (apt-get brings Podman)
cat > "$TMP/root/apt-get" <<'EOF'
#!/bin/sh
echo "apt-get $1" >> "$CALLS"
[ "$1" = install ] || exit 0
for C in podman nft; do echo '#!/bin/sh' > "$APT/$C"; chmod +x "$APT/$C"; done
EOF
chmod +x "$TMP/root/"*
# (and nothing else of this machine, which may have a Podman)
for C in awk bash cat chmod chown cmp cp cut date dirname grep install mkdir mv rm sed sh tail tr; do
  ln -s "$(command -v "$C")" "$TMP/tools/$C"
done
Q="$TMP/units/containers/filament-db.container" B="$TMP/units/bridge.service" E="$TMP/units/etc"
ROOT() {
  : > "$CALLS"
  /usr/bin/env -u SUDO_USER PATH="$TMP/root:$TMP/apt:$TMP/tools" FILAMENT_DB_ETC="$E" \
    FILAMENT_DB_QUADLET="$Q" FILAMENT_DB_BRIDGE_UNIT="$B" FILAMENT_DB_GENERATOR="$TMP/units/generator" \
    "$P/filament-db.sh" "$@" > "$TMP/out.txt" 2>&1
}
did() { tr '\n' ';' < "$CALLS"; }
# is <what stale has to say, a space behind each word>
is() {
  AS=1000 ROOT stale || { cat "$TMP/out.txt"; fail "stale"; }
  [ "$(tr '\n' ' ' < "$TMP/out.txt")" = "$1" ] || fail "stale says '$(cat "$TMP/out.txt")', not '$1'"
}

# A Podman that makes no service of the file: refused, and nothing is set up.
# One that was not there before is named
for WHAT in "Podman was installed for it" "Nothing was set up$"; do
  ! ROOT install --user someone || fail "install with a Podman that is too old"
  says "is too old for Filament DB" "install with a Podman that is too old"
  says "$WHAT" "install with a Podman that is too old"
  [ -z "$(ls "$TMP/units")$(ls "$ACCOUNT/printer_data")" ] \
    || fail "install with a Podman that is too old left files: $(ls "$TMP/units" "$ACCOUNT/printer_data")"
done
[ -z "$(did)" ] || fail "install with a Podman that is too old did: $(did)"
ok "install refuses a system whose Podman is too old, before it sets anything up"

printf '#!/bin/sh\n' > "$TMP/units/generator"
chmod +x "$TMP/units/generator"
is ""
! ROOT update || fail "update of what is not installed"
ROOT install --user someone || { cat "$TMP/out.txt"; fail "install"; }
[ "$(did)" = "systemctl enable filament-db-bridge;systemctl daemon-reload;systemctl restart filament-db-bridge;" ] \
  || fail "install did: $(did)"
[ "$(tr '\n' ' ' < "$ACCOUNT/printer_data/moonraker.asvc")" = "klipper_mcu webcamd filament-db " ] \
  || fail "install: Moonraker's list is $(cat "$ACCOUNT/printer_data/moonraker.asvc")"
grep -qx "User=$MY_UID" "$B" || fail "install: the bridge is not of its user"
is ""
ok "install sets up the service and the bridge, and none of it is old then"

# After an update of Klipper: what is old, and that alone.  The connection,
# the switch and Moonraker's list stay
cp "$Q" "$TMP/q.now"; cp "$B" "$TMP/b.now"
printf 'MONGODB_URI=%s\n' "$SECRET" > "$E/connection.env"
cp "$E/connection.env" "$TMP/c.now"; cp "$ACCOUNT/printer_data/moonraker.asvc" "$TMP/a.now"
UNITS="$(ls "$TMP/units")"
# renewed <what> <what stale says before> <on: 1 or 0> <what update asks of systemd> [<what stale says after>]
renewed() {
  if [ "$3" = 1 ]; then touch "$E/on"; else rm -f "$E/on"; fi
  is "$2"
  ! AS=1000 ROOT update || fail "$1: update without root"
  ROOT update || { cat "$TMP/out.txt"; fail "$1: update"; }
  [ "$(did)" = "$4" ] || fail "$1: update did '$(did)'"
  secret_not_said "$1"
  cmp -s "$Q" "$TMP/q.now" || fail "$1: the container is not of this version"
  cmp -s "$B" "$TMP/b.now" || fail "$1: the bridge's service is not of this version"
  cmp -s "$E/connection.env" "$TMP/c.now" || fail "$1: the connection string was changed"
  if [ -e "$E/on" ]; then [ "$3" = 1 ]; else [ "$3" = 0 ]; fi || fail "$1: it was switched"
  cmp -s "$ACCOUNT/printer_data/moonraker.asvc" "$TMP/a.now" || fail "$1: Moonraker's list was changed"
  [ "$(ls "$TMP/units/containers")" = filament-db.container ] && [ "$(ls "$TMP/units")" = "$UNITS" ] || fail "$1: files left behind"
  is "${5:-}"
}
RELOAD="systemctl daemon-reload;" BRIDGE_AGAIN="systemctl restart filament-db-bridge;"
old_container() { sed 's|^Image=.*|Image=ghcr.io/example/filament-db:1.0.0|' "$TMP/q.now" > "$Q"; }
renewed "nothing is old" "" 1 ""
old_container
renewed "another container, on" "container " 1 "${RELOAD}systemctl restart --no-block filament-db;"
old_container
renewed "another container, off" "container " 0 "$RELOAD"
echo "# (of before)" >> "$B"
renewed "another service of the bridge" "unit " 1 "$RELOAD$BRIDGE_AGAIN"
# (the stand-in for ps goes on saying that it runs since before)
for F in filament_db_bridge.py nfc_reader.py; do
  touch -t 202601010000 "$P/"*.py
  RUNS_FOR=100
  is ""
  touch "$P/$F"
  renewed "$F is new, and the bridge runs since before" "bridge " 1 "$RELOAD$BRIDGE_AGAIN" "bridge "
  RUNS_AS=0
  is ""
  RUNS_AS=4711 RUNS_FOR=0
  is ""
done
ok "update renews the container, the bridge and its program where they are old, and nothing else"

# systemd does not take it: the files are new then, and the next update still
# does all of it
for FAILS in "daemon-reload " "restart --no-block" "restart filament-db-bridge"; do
  touch "$E/on"
  old_container
  echo "# (of before)" >> "$B"
  ! FAILS="$FAILS" ROOT update || fail "update where systemctl $FAILS fails"
  cmp -s "$Q" "$TMP/q.now" || fail "systemctl $FAILS fails: the container is not of this version"
  renewed "after systemctl $FAILS failed" "container unit " 1 \
    "${RELOAD}systemctl restart --no-block filament-db;$BRIDGE_AGAIN"
done
ok "an update that systemd did not take is made again by the next one"

# What is the owner's own stays: no service of Filament DB, and a bridge that
# is not of a user by number (it would run as root)
rm "$Q"
is ""
grep -v "^User=" "$TMP/b.now" > "$B"
is ""
! NO_SYSTEMD=1 AS=1000 ROOT stale || fail "stale without an answer of systemd"
ok "what the owner took away or made is not old, and no answer is no 'nothing is old'"
echo "PASSED"
