#!/usr/bin/env bash
# Filament DB (https://github.com/hyiger/filament-db) on the Raspberry Pi of
# the printer, as a service that is off until its owner switches it on.  It
# runs the published container of Filament DB with Podman and has it connect
# to the owner's own database (MongoDB Atlas, or any MongoDB).  It answers on
# this Raspberry Pi only (127.0.0.1:3456): what is in the home network gets
# to it through Moonraker.
#
# Once, as root (the SD card image has this done):
#
#   sudo coreone/host/filament-db.sh install    Podman and the service, off,
#                                               and the bridge to Moonraker
#   sudo coreone/host/filament-db.sh update     after an update of Klipper:
#                                               what is older here than it, and
#                                               only that (install.sh does it)
#   sudo coreone/host/filament-db.sh remove     the services and the
#                                               connection go (Podman stays)
#     --user <name>   for another user than the one that calls sudo
#     --image         in the build of an SD card image: nothing runs there
#
# Then as the user of Klipper, without sudo:
#
#   coreone/host/filament-db.sh connect  take the connection string: typed
#                                        (not shown), or from its input
#   coreone/host/filament-db.sh on       switch it on (asks for the
#                                        connection string if there is none)
#   coreone/host/filament-db.sh off      switch it off; the connection stays
#   coreone/host/filament-db.sh forget   switch it off and delete the
#                                        connection string
#   coreone/host/filament-db.sh state    off, starting, answering or not
#   coreone/host/filament-db.sh stale    what is older here than this Klipper, a
#                                        word each: "container", "unit" (of the
#                                        bridge), "bridge" (the one that runs)
#
# The connection string is kept in /etc/filament-db/connection.env, which
# only this user and root can read.  It is never on a command line, never
# printed, and never in a log of this script.  Moonraker starts and stops
# the service (it may: the service is in its moonraker.asvc), so the user
# needs no sudo for on and off.
#
# The bridge (filament_db_bridge.py, the service filament-db-bridge) gives
# what is in Filament DB to the clients of Moonraker; it runs always, and
# reads Filament DB only while it is switched on.
set -euo pipefail
# (systemd reads what this writes in /etc, and the user compares it)
umask 022

# The version of Filament DB that belongs to this Klipper: by its digest too,
# so that the container is the one that was tried (the tag only says which)
FILAMENT_DB_IMAGE="ghcr.io/hyiger/filament-db:1.86.0@sha256:c2f961c90325bcd0d4547ec9c90a612df98e0a7877504f5839443a18afdfe12b"
PORT=3456
UNIT=filament-db
BRIDGE=filament-db-bridge
BRIDGE_UNIT="${FILAMENT_DB_BRIDGE_UNIT:-/etc/systemd/system/$BRIDGE.service}"
ETC="${FILAMENT_DB_ETC:-/etc/filament-db}"
QUADLET="${FILAMENT_DB_QUADLET:-/etc/containers/systemd/$UNIT.container}"
MOONRAKER="${FILAMENT_DB_MOONRAKER:-http://127.0.0.1:7125}"
URL="${FILAMENT_DB_URL:-http://127.0.0.1:$PORT}"
CONNECTION="$ETC/connection.env"
SWITCH="$ETC/on"
# What an update still has to renew, a word each as "stale" has them: until all
# of it is done, and systemd has taken it
PENDING="$BRIDGE_UNIT.update"
# What makes a service out of $QUADLET: Podman has it from 4.4 on
GENERATOR="${FILAMENT_DB_GENERATOR:-/usr/lib/systemd/system-generators/podman-system-generator}"
# (the program of the bridge is next to this file, and the one of the reader)
HERE="$(cd "$(dirname "$0")" && pwd)"

stop() { echo "ERROR: $*" >&2; exit 1; }
say()  { echo "=== $*"; }
usage() { sed -n '2,/^set -euo/{/^#/s/^# \{0,1\}//p;}' "$0"; }

# --- as root ----------------------------------------------------------------

quadlet() {
  cat <<EOF
# Filament DB, made by coreone/host/filament-db.sh: run it again rather than
# change this file.  The service starts only when its owner switched it on
# ($SWITCH, by "filament-db.sh on").
[Unit]
Description=Filament DB (coreone/host/filament-db.sh)
Wants=network-online.target
After=network-online.target
ConditionPathExists=$SWITCH
ConditionPathExists=$CONNECTION

[Container]
ContainerName=$UNIT
Image=$FILAMENT_DB_IMAGE
PublishPort=127.0.0.1:$PORT:3000
EnvironmentFile=$CONNECTION
# (it runs as root: it gets no capabilities, and none it could gain)
DropCapability=all
NoNewPrivileges=true

[Service]
# (the first start downloads the container, about 70 MB)
TimeoutStartSec=900
# (how Filament DB ends when it is stopped: switched off is no failure)
SuccessExitStatus=143
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
}

# The bridge, as the user of Klipper (by number, with that user's home, as
# MainsailOS gives the account another name at the first start)
bridge_unit() {
  cat <<EOF
# The bridge from Filament DB to Moonraker, made by coreone/host/filament-db.sh:
# run it again rather than change this file.
[Unit]
Description=Filament DB to Moonraker (coreone/host/filament_db_bridge.py)
After=moonraker.service

[Service]
User=$1
ExecStart=/bin/sh -c 'exec /usr/bin/python3 "\$\$HOME/klipper/coreone/host/filament_db_bridge.py"'
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
}

# Podman, one that can make the service: nothing else is changed before
install_podman() {
  local NEW=""
  if ! command -v podman > /dev/null || ! command -v nft > /dev/null; then
    say "Podman"
    command -v podman > /dev/null \
      || NEW=" (Podman was installed for it. 'sudo apt-get remove podman' takes it away again)"
    apt-get update -q
    # (what it needs for this one service, run as root: about 190 MB on
    # Debian 13, where its recommended packages make it 460 MB; nftables
    # for the port of the container)
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
      podman nftables
  fi
  [ -x "$GENERATOR" ] \
    || stop "the system of this Raspberry Pi is too old for Filament DB: its Podman can not run it as a service. It takes MainsailOS 3 (Debian 13). Nothing was set up$NEW"
}

install_service() {
  local NAME="$1" IMAGE="$2" HOME_DIR ASVC DEFAULTS
  HOME_DIR="$(getent passwd "$NAME" | cut -d: -f6)"
  [ -n "$HOME_DIR" ] && [ -d "$HOME_DIR" ] || stop "the user '$NAME' has no home"
  ASVC="$HOME_DIR/printer_data/moonraker.asvc"
  # (Moonraker writes its own list there at its first start, and only when
  # the file is not there: an image has none yet, and gets that list here)
  DEFAULTS="$HOME_DIR/moonraker/moonraker/assets/default_allowed_services"
  [ -f "$ASVC" ] || { [ -f "$DEFAULTS" ] && [ -d "$(dirname "$ASVC")" ]; } \
    || stop "neither $ASVC nor $DEFAULTS is there: this is for Moonraker as MainsailOS installs it"
  install_podman
  if [ ! -f "$ASVC" ]; then
    install -m 644 -o "$(id -u "$NAME")" -g "$(id -g "$NAME")" "$DEFAULTS" "$ASVC.new"
    mv "$ASVC.new" "$ASVC"
  fi
  say "The service, off: $FILAMENT_DB_IMAGE"
  mkdir -p "$(dirname "$QUADLET")"
  quadlet > "$QUADLET.new"
  mv "$QUADLET.new" "$QUADLET"
  # (the user's by number: MainsailOS gives the account another name at the
  # first start, and its number stays)
  install -d -m 700 -o "$(id -u "$NAME")" -g "$(id -g "$NAME")" "$ETC"
  # (Moonraker may start and stop what is named there)
  grep -qx "$UNIT" "$ASVC" || { [ -z "$(tail -c 1 "$ASVC")" ] || echo >> "$ASVC"; echo "$UNIT" >> "$ASVC"; }
  chown "$(id -u "$NAME"):$(id -g "$NAME")" "$ASVC"
  say "The bridge to Moonraker"
  bridge_unit "$(id -u "$NAME")" > "$BRIDGE_UNIT.new"
  mv "$BRIDGE_UNIT.new" "$BRIDGE_UNIT"
  systemctl enable "$BRIDGE" 2> /dev/null
  if [ "$IMAGE" = 0 ]; then
    systemctl daemon-reload
    systemctl restart "$BRIDGE"
    rm -f "$PENDING"
    say "Installed. Moonraker takes the service on at its next start:"
    say "  sudo systemctl restart moonraker   (when the printer is idle)"
    say "Then switch it on: $(dirname "$0")/filament-db.sh on"
  fi
}

# The user whose service the bridge is, by number as in the file that is
# there.  Nothing for another file: that one is somebody's own
unit_user() { sed -n 's/^User=\([1-9][0-9]*\)$/\1/p' "$BRIDGE_UNIT"; }

# What is older here than this version of Klipper.  (A service of Filament DB
# that its owner took away stays away, and a bridge that does not run starts
# with the program that is there)
stale() {
  [ -f "$BRIDGE_UNIT" ] || return 0
  # (also what an update began and did not get done: the files are new then)
  { [ ! -f "$PENDING" ] || cat "$PENDING"; older; } | awk '!seen[$0]++'
}
older() {
  local PID AGE F
  if [ -f "$QUADLET" ] && ! cmp -s <(quadlet) "$QUADLET"; then echo container; fi
  if [ -n "$(unit_user)" ] && ! cmp -s <(bridge_unit "$(unit_user)") "$BRIDGE_UNIT"; then
    echo unit
  fi
  PID="$(systemctl show -p MainPID --value "$BRIDGE" 2> /dev/null)" \
    || stop "systemd does not say whether the bridge runs"
  [ "${PID:-0}" != 0 ] || return 0
  AGE="$(ps -o etimes= -p "$PID" 2> /dev/null | tr -d ' ' || true)"
  [ -n "$AGE" ] || return 0
  for F in filament_db_bridge.py nfc_reader.py; do
    if [ $(($(date +%s) - AGE)) -lt "$(date -r "$HERE/$F" +%s)" ]; then echo bridge; break; fi
  done
}

# The connection string, the switch and Moonraker's list stay as they are
update_service() {
  local OLD
  [ -f "$BRIDGE_UNIT" ] || stop "the bridge of Filament DB is not installed: sudo $0 install"
  OLD="$(stale)"
  [ -n "$OLD" ] || { say "Filament DB and its bridge are of this version"; return 0; }
  echo "$OLD" > "$PENDING.new"
  mv "$PENDING.new" "$PENDING"
  if grep -qx container <<< "$OLD"; then
    say "The service: $FILAMENT_DB_IMAGE"
    quadlet > "$QUADLET.new"
    mv "$QUADLET.new" "$QUADLET"
  fi
  if grep -qx unit <<< "$OLD"; then
    bridge_unit "$(unit_user)" > "$BRIDGE_UNIT.new"
    mv "$BRIDGE_UNIT.new" "$BRIDGE_UNIT"
  fi
  systemctl daemon-reload
  if grep -qx container <<< "$OLD" && [ -e "$SWITCH" ]; then
    # (not waited for: the start downloads the container)
    systemctl restart --no-block "$UNIT"
    say "Filament DB starts again. It downloads its new version first (about 70 MB)"
  fi
  if grep -qx -e unit -e bridge <<< "$OLD"; then
    systemctl restart "$BRIDGE"
    say "The bridge to Moonraker runs in its new version"
  fi
  rm -f "$PENDING"
}

remove_service() {
  local NAME="$1" HOME_DIR ASVC
  HOME_DIR="$(getent passwd "$NAME" | cut -d: -f6)"
  ASVC="$HOME_DIR/printer_data/moonraker.asvc"
  systemctl stop "$UNIT" 2> /dev/null || true
  systemctl disable --now "$BRIDGE" 2> /dev/null || true
  rm -f "$QUADLET" "$BRIDGE_UNIT" "$PENDING"
  # (only what this script made, and the folder when nothing else is in it:
  # FILAMENT_DB_ETC can name any folder)
  rm -f "$CONNECTION" "$CONNECTION.new" "$CONNECTION.old" "$SWITCH" "$ETC/bridge.key" \
    "$ETC/bridge.key.new"
  rmdir "$ETC" 2> /dev/null || true
  if [ -f "$ASVC" ]; then
    # (whole or not at all: a full SD card would leave half of the list.
    # grep ends with 1 when nothing is left of it)
    if ! { cp -p "$ASVC" "$ASVC.new" \
           && { grep -vx "$UNIT" "$ASVC" > "$ASVC.new" || [ $? = 1 ]; } \
           && mv "$ASVC.new" "$ASVC"; }; then
      rm -f "$ASVC.new"
      stop "$ASVC could not be written: it is as it was"
    fi
  fi
  systemctl daemon-reload
  say "Filament DB and its bridge are not on this Raspberry Pi any more (Podman stays, and the container until 'sudo podman image prune -a')"
}

# --- as the user ------------------------------------------------------------

# Moonraker starts and stops the service: start or stop
moonraker_service() {
  curl -fsS -m 30 -X POST "$MOONRAKER/machine/services/$1?service=$UNIT" > /dev/null 2>&1
}

# The connection string, from the input (a pipe) or typed without being shown
read_connection() {
  local LINE=""
  if [ -t 0 ]; then
    printf 'Connection string of your database (mongodb+srv://...), not shown: ' >&2
    IFS= read -rs LINE || true
    echo >&2
  else
    IFS= read -r LINE || true
  fi
  LINE="${LINE%$'\r'}"
  case "$LINE" in
    mongodb://?*|mongodb+srv://?*) ;;
    "") stop "no connection string" ;;
    *) stop "that is no connection string of MongoDB: it starts with mongodb+srv:// or mongodb://" ;;
  esac
  case "$LINE" in
    *[[:space:]]*) stop "the connection string has a space in it" ;;
  esac
  printf '%s' "$LINE"
}

installed() {
  [ -d "$ETC" ] && [ -w "$ETC" ] \
    || stop "Filament DB is not installed for this user: sudo $0 install"
}

connect() {
  installed
  local C
  C="$(read_connection)"
  (umask 077; printf 'MONGODB_URI=%s\n' "$C" > "$CONNECTION.new")
  mv "$CONNECTION.new" "$CONNECTION"
  say "The connection string is kept in $CONNECTION"
  # (a service that runs takes the new one)
  [ ! -e "$SWITCH" ] || moonraker_service restart \
    || echo "Moonraker did not restart the service: it takes the new one at its next start" >&2
}

switch_on() {
  installed
  if [ ! -s "$CONNECTION" ]; then
    [ -t 0 ] || stop "there is no connection string yet: $0 connect"
    connect
  fi
  touch "$SWITCH"
  if ! moonraker_service start; then
    # (not on, then: else it would start at the next boot)
    rm -f "$SWITCH"
    stop "Moonraker did not start the service, and it stays off (is Moonraker running, and was it restarted after the install?)"
  fi
  say "Switched on. The first start downloads Filament DB: '$0 state' says when it answers"
}

switch_off() {
  rm -f "$SWITCH"
  moonraker_service stop || echo "Moonraker did not stop the service: it stops at the next start" >&2
  say "Switched off"
}

# One line: off, starting, answering, or not answering and why
state() {
  if [ ! -e "$SWITCH" ]; then
    if [ -s "$CONNECTION" ]; then echo "off (the connection string is kept)"; else echo "off"; fi
    return 0
  fi
  local OUT
  if OUT="$(curl -fsS -m 20 "$URL/api/filaments/types" 2> /dev/null)"; then
    echo "answering: $(python3 -c 'import json,sys; t=json.load(sys.stdin); print(len(t), "materials")' <<< "$OUT" 2> /dev/null || echo "an answer this script does not know")"
    return 0
  fi
  if curl -sS -m 20 -o /dev/null "$URL/" 2> /dev/null; then
    echo "not answering: Filament DB runs but does not get to its database (the connection string, or the network)"
  else
    echo "starting, or not running ('systemctl status $UNIT' says which)"
  fi
  return 1
}

# ----------------------------------------------------------------------------

CMD="${1:-}"
[ $# -gt 0 ] && shift
case "$CMD" in
  install|remove)
    NAME="${SUDO_USER:-}" IMAGE=0
    while [ $# -gt 0 ]; do
      case "$1" in
        --user)  [ $# -ge 2 ] || stop "--user needs a name"; NAME="$2"; shift ;;
        --image) IMAGE=1 ;;
        *) stop "unknown: $1 (see --help)" ;;
      esac
      shift
    done
    [ "$(id -u)" = 0 ] || stop "$CMD needs root: sudo $0 $CMD"
    [ -n "$NAME" ] && [ "$NAME" != root ] \
      || stop "whose? Run it with sudo as the user of Klipper, or with --user"
    if [ "$CMD" = install ]; then install_service "$NAME" "$IMAGE"; else remove_service "$NAME"; fi
    ;;
  update)
    [ $# = 0 ] || stop "update takes nothing more"
    [ "$(id -u)" = 0 ] || stop "update needs root: sudo $0 update"
    update_service
    ;;
  stale)
    [ $# = 0 ] || stop "stale takes nothing more"
    stale
    ;;
  connect|on|off|forget|state)
    [ $# = 0 ] || stop "$CMD takes nothing more (the connection string comes from the input)"
    [ "$(id -u)" != 0 ] || stop "as the user of Klipper, without sudo"
    case "$CMD" in
      connect) connect ;;
      on)     switch_on ;;
      off)    switch_off ;;
      forget) switch_off; rm -f "$CONNECTION"; say "The connection string is deleted" ;;
      state)  state ;;
    esac
    ;;
  -h|--help) usage ;;
  *) usage >&2; exit 1 ;;
esac
