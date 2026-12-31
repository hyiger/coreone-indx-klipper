#!/usr/bin/env bash
# Set up the Raspberry Pi of a Core One with INDX: a MainsailOS that has
# its own Klipper gets the one of this repository, the Python modules that
# it needs, the configuration of the printer and a fixed name for the
# xBuddy, and Dockside (the page made for a touchscreen) at the version that
# belongs to it, in a browser and on a display of the Raspberry Pi.  Run it
# again for another version: it updates all of it.  At its end it checks the
# installation (coreone/host/check-install.sh).
#
#   curl -fLO https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/install.sh
#   bash install.sh [options]
#
#   --version REF      a release (its tag), or "main" for what is newer than
#                      the last one.  Default: the last release that is
#                      published with its firmware file; "main" as long as
#                      there is none
#   --prusa-bbf FILE   the .bbf of the Prusa firmware that the printer ran
#                      last: it is put with the configuration files.  When
#                      there is no file of the tool offset sensor yet,
#                      SETUP_PRINTER checks that it is that one, and takes
#                      the file out of it
#   --new-config       replace a printer.cfg that is one for INDX already
#   --unchecked        go on when Moonraker does not say whether a print runs
#   --no-dockside      leave Dockside as it is
#   --check            only check the installation, change nothing
#   --image            for the build of an SD card image: nothing runs yet
#
# It is run by the user that Klipper runs as.  It asks for the password of
# sudo only where it has to: for the rule with the name of the xBuddy, for
# the lines of the web server for Dockside, for Dockside on a display, and for
# the services of Filament DB, each when it is new or changed.  It does not
# touch the printer: its firmware is flashed from a USB stick
# (coreone/docs/INSTALL.md).
set -euo pipefail
umask 022

REPO_URL="${COREONE_REPO_URL:-https://github.com/hyiger/coreone-indx-klipper.git}"
RELEASES_URL="${COREONE_RELEASES_URL:-https://api.github.com/repos/hyiger/coreone-indx-klipper/releases?per_page=100}"
MOONRAKER="${COREONE_MOONRAKER:-http://127.0.0.1:7125}"
KLIPPER="$HOME/klipper"
ENV_DIR="$HOME/klippy-env"
DATA="$HOME/printer_data"
CONFIG="$DATA/config"
RULE="${COREONE_UDEV_RULE:-/etc/udev/rules.d/99-coreone-indx.rules}"
DOCKSIDE_UNIT="${COREONE_DOCKSIDE_UNIT:-/etc/systemd/system/dockside.service}"
DOCKSIDE_DIR="$HOME/dockside"
BRIDGE_UNIT="${FILAMENT_DB_BRIDGE_UNIT:-/etc/systemd/system/filament-db-bridge.service}"
VERSION="" BBF="" NEW_CONFIG=0 UNCHECKED=0 IMAGE=0 DOCKSIDE=1 CHECK=0

say()  { echo "==> $*"; }
stop() { echo "ERROR: $*" >&2; exit 1; }
usage() { sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p;}' "${BASH_SOURCE[0]}"; }

api() { curl -fsS -m 10 "$@"; }

# put_file <new> <file>: the file becomes a copy of the new one, whole or not
# at all, as a full SD card would leave half of it.  It keeps its owner and
# its mode, and a link to it stays one
put_file() {
  local FILE
  FILE="$(readlink -f "$2" || echo "$2")"
  if ! { { [ ! -e "$FILE" ] || cp -p "$FILE" "$FILE.new"; } \
         && cat "$1" > "$FILE.new" && mv "$FILE.new" "$FILE"; }; then
    rm -f "$FILE.new"
    stop "$2 could not be written: it is as it was"
  fi
}

# (this file as it is now: the checkout can replace it before the hand-over
# below compares it with the installer of the version that is installed)
SELF_TEXT="$(cat "${BASH_SOURCE[0]}")"

# Nothing is changed under a print, of a file or of a host that streams it
# (as OctoPrint): print_stats says "standby" for that one, also in its
# pause, and the tool changer knows of it (#303).  A Klipper without the
# tool changer answers {} for it, and an older one does not have all of its
# fields.  (000: no answer, as for some seconds after a restart of
# Moonraker.  503: Klipper is not running, and so is no print)
check_no_print() {
  local ANSWER CODE STATE
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    ANSWER="$(curl -s -m 10 -w '\n%{http_code}' "$MOONRAKER/printer/objects/query?print_stats&indx_toolchanger" || true)"
    CODE="${ANSWER##*$'\n'}"
    [ "$CODE" = 000 ] && [ "$UNCHECKED" = 0 ] || break
    sleep 2
  done
  STATE="$(printf '%s' "${ANSWER%$'\n'*}" | python3 -c '
import json, sys
try:
    status = json.load(sys.stdin)["result"]["status"]
    state = (status.get("print_stats") or {}).get("state", "")
    changer = status.get("indx_toolchanger") or {}
    if state not in ("printing", "paused"):
        if changer.get("pause_without_print"):
            state = "pause"
        elif (changer.get("print_active")
              or changer.get("job_state") in ("printing", "paused")):
            state = "host"
    print(state)
except Exception:
    print("")')"
  case "$CODE:$STATE" in
    503:*|200:standby|200:complete|200:cancelled|200:error) ;;
    200:printing|200:paused) stop "a print is running (it is '$STATE')" ;;
    200:host) stop "a print of a host is running or paused" ;;
    200:pause) stop "Klipper is paused, without a print. CANCEL_PRINT or CLEAR_PAUSE ends that" ;;
    *) [ "$UNCHECKED" = 1 ] \
         || stop "Moonraker does not say whether a print runs. If none does, use --unchecked" ;;
  esac
}

# The last release that somebody can install: published (GitHub shows no
# others here), and with the firmware file that belongs to it.  A tag alone
# is not enough: the files are built after it, and tried before they are
# published.  Nothing if there is none; an error if GitHub does not say.
last_release() {
  curl -fsSL --retry 2 -m 30 "$RELEASES_URL" | python3 -c '
import json, re, sys
found = []
for release in json.load(sys.stdin):
    tag = release["tag_name"]
    m = re.match(r"v(\d+)\.(\d+)\.(\d+)-indx\.(\d+)$", tag)
    files = [a["name"] for a in release["assets"] if a["state"] == "uploaded"]
    if (m is not None and not release["draft"]
        and "coreone-indx-klipper-%s.bbf" % (tag,) in files):
        found.append(([int(v) for v in m.groups()], tag))
if found:
    print(max(found)[1])' 2> /dev/null
}

# Stop or start Klipper, by Moonraker, or with sudo if that does not answer
klipper_service() {
  api -X POST "$MOONRAKER/machine/services/$1?service=klipper" > /dev/null 2>&1 \
    || sudo systemctl "$1" klipper
}

# --- A checkout that is cut off -------------------------------------------
# By a full card, Ctrl-C, a closed SSH window or no power: a part of the files
# is new then, and git takes them for changed by hand.  So a checkout is noted
# in .git until all of it is on the card (NOTED: the commit of before, and the
# one that it goes to), with a copy of this script (SPARE), as the one in
# ~/klipper may be missing then.  dockside-web.sh does the same.  (No <<< and
# no << here: bash can need a file for them, and the card may be full)

# Was a checkout cut off?  WAS and GOAL are its two commits then.  Not when a
# file is changed too that it had no reason to change
cut_off() {
  local CHANGED ITS
  WAS="" GOAL=""
  [ ! -e "$NOTED" ] || read -r WAS GOAL < "$NOTED" || true
  [ -n "$GOAL" ] || return 1
  case "$(git rev-parse HEAD)" in "$WAS"|"$GOAL") ;; *) return 1 ;; esac
  CHANGED="$(git diff --name-only --no-renames HEAD -- \
             && git diff --name-only --no-renames --cached HEAD --)" \
    && ITS="$(git diff --name-only --no-renames "$WAS" "$GOAL" --)" || return 1
  [ -z "$(comm -23 <(printf '%s\n' "$CHANGED" | sort -u) <(printf '%s\n' "$ITS" | sort))" ]
}

# drop <commit> <commit>: away with the files that only the first one has
drop() {
  git diff -z --name-only --no-renames --diff-filter=D "$1" "$2" -- | xargs -0 rm -f --
}

# (a git that was killed leaves its lock)
unlock() {
  [ -e "$GIT_FILES/index.lock" ] || return 0
  ! pgrep -x git > /dev/null && rm -f "$GIT_FILES/index.lock"
}

# check_out <commit> [-f].  -f: the rest of one that was cut off, noted before.
# (With a full card git says that it could not write a file, and ends without
# an error, at the new commit: so the files are looked at)
check_out() {
  if [ $# = 1 ]; then
    printf '%s\n' "$SELF_TEXT" > "$SPARE"
    echo "$(git rev-parse HEAD) $1" > "$NOTED.new"
    mv "$NOTED.new" "$NOTED"
    sync
  fi
  git checkout -q "${@:2}" -B main "$1" && git diff --quiet HEAD -- || return 1
  sync
  rm -f "$NOTED" "$SPARE"
}

# The options as they were understood here, for another installer
options() {
  OPTS=()
  [ -z "$VERSION" ] || OPTS+=(--version "$VERSION")
  [ -z "$BBF" ] || OPTS+=(--prusa-bbf "$BBF")
  [ "$NEW_CONFIG" = 0 ] || OPTS+=(--new-config)
  [ "$UNCHECKED" = 0 ] || OPTS+=(--unchecked)
  [ "$DOCKSIDE" = 1 ] || OPTS+=(--no-dockside)
  [ "$IMAGE" = 0 ] || OPTS+=(--image)
}

# shellcheck disable=SC2329  # (for the trap "finish")
# The files of before again.  (First goes what the new version adds: that
# makes room on a full card)
put_back() {
  cut_off && unlock && drop "$GOAL" "$WAS" && git reset -q --hard "$WAS" \
    && git diff --quiet HEAD -- && sync && rm -f "$NOTED" "$SPARE"
}

# Is a display connected to the Raspberry Pi?
display_connected() {
  local F
  for F in ${COREONE_DISPLAYS:-/sys/class/drm/card*-*/status}; do
    [ "$(cat "$F" 2> /dev/null)" = connected ] && return 0
  done
  return 1
}

# Dockside at the version that this Klipper names (dockside-web.sh), in the
# web server and on the display.  What is new or changed there needs sudo,
# an update of the checkout alone does not
dockside() {
  local WEB="$KLIPPER/coreone/host/dockside-web.sh" BEFORE="" SHOWN="" HEAD RES=0
  # (the version that the display was last set up for: kept apart from the
  # checkout, so that a run after a failed one sets it up again)
  local MARK="$DOCKSIDE_DIR/.git/coreone-display"
  [ -f "$WEB" ] || { say "This version has no Dockside"; return 0; }
  BEFORE="$(git -C "$DOCKSIDE_DIR" rev-parse -q --verify HEAD 2> /dev/null || true)"
  # (a display that was set up by something else, as the image has it, shows
  # the checkout of before this run.  That is noted before the checkout moves:
  # a run after a failed one finds the new version there already, #573)
  if [ ! -f "$MARK" ] && [ -f "$DOCKSIDE_UNIT" ] && [ -n "$BEFORE" ]; then
    echo "$BEFORE" > "$MARK"
  fi
  SHOWN="$(cat "$MARK" 2> /dev/null || true)"
  say "Dockside"
  bash "$WEB" || RES=$?
  if [ "$RES" = 3 ]; then
    say "The web server gets the lines for Dockside (sudo)"
    sudo bash "$WEB" || stop "Dockside could not be set up in the web server"
  elif [ "$RES" != 0 ]; then
    stop "Dockside could not be updated"
  fi
  HEAD="$(git -C "$DOCKSIDE_DIR" rev-parse HEAD)"
  if [ -f "$DOCKSIDE_UNIT" ]; then
    if [ -z "$SHOWN" ] || ! git -C "$DOCKSIDE_DIR" diff --quiet "$SHOWN" HEAD -- pi/ 2> /dev/null; then
      say "Dockside on the display: its installer is new and runs again (sudo)"
      # (it keeps what /etc/dockside.conf says, and restarts the display)
      sudo "$DOCKSIDE_DIR/pi/install.sh" --unchecked \
        || stop "Dockside on the display could not be updated. Run this again to try once more"
    elif [ "$SHOWN" != "$HEAD" ]; then
      say "Dockside on the display starts again, with the new version"
      # (not restarted is not noted as shown: the next run tries it again)
      api -X POST "$MOONRAKER/machine/services/restart?service=dockside" > /dev/null 2>&1 \
        || sudo systemctl restart dockside \
        || { echo "The display shows the new version after the next start of the Raspberry Pi" >&2
             return 0; }
    fi
    echo "$HEAD" > "$MARK"
  elif display_connected; then
    say "Dockside on the display that is connected (sudo; it installs a browser: some minutes)"
    sudo "$DOCKSIDE_DIR/pi/install.sh" --control --unchecked \
      || stop "Dockside on the display could not be installed. Run this again to try once more"
    echo "$HEAD" > "$MARK"
  fi
}

# The services of Filament DB, which the image has, and the program that runs
# in one of them (its bridge to Moonraker, with the NFC reader) go with
# Klipper.  They are root's: sudo, but only when one is older.  Klipper is up to
# date without them, so nothing here ends the update
filament_db() {
  local FDB="$KLIPPER/coreone/host/filament-db.sh" OLD
  [ -f "$BRIDGE_UNIT" ] && [ -f "$FDB" ] || return 0
  if ! OLD="$(bash "$FDB" stale 2> /dev/null)"; then
    echo "Can not tell whether Filament DB and its bridge are up to date. They are after the next start of the Raspberry Pi" >&2
  elif [ -n "$OLD" ]; then
    say "Filament DB and its bridge to Klipper: the new version (sudo)"
    sudo bash "$FDB" update || {
      echo "Filament DB or its bridge is still the old version. Klipper itself is up to date." >&2
      echo "To try once more, type this: sudo $FDB update" >&2
    }
  fi
}

# (in a function, which bash reads to its end before it runs it: the
# checkout below can replace this very file)
main() {

while [ $# -gt 0 ]; do
  case "$1" in
    --version|--prusa-bbf)
      [ $# -ge 2 ] && [ -n "$2" ] || stop "$1 needs a value"
      case "$1" in --version) VERSION="$2" ;; *) BBF="$2" ;; esac
      shift ;;
    --new-config) NEW_CONFIG=1 ;;
    --unchecked)  UNCHECKED=1 ;;
    --no-dockside) DOCKSIDE=0 ;;
    --check)      CHECK=1 ;;
    --image)      IMAGE=1 ;;
    -h|--help)    usage; exit 0 ;;
    *) stop "there is no option '$1' (--help lists them)" ;;
  esac
  shift
done

if [ "$CHECK" = 1 ]; then
  [ -x "$KLIPPER/coreone/host/check-install.sh" ] \
    || stop "there is no coreone/host/check-install.sh in $KLIPPER: install first"
  exec "$KLIPPER/coreone/host/check-install.sh"
fi

# --- What has to be there, before anything is changed ---------------------

[ "$(id -u)" != 0 ] || stop "run this as the user that Klipper runs as, not as root"
for CMD in git curl python3 sudo; do
  command -v "$CMD" > /dev/null || stop "there is no '$CMD' on this machine"
done
[ -e "$KLIPPER/.git" ] && [ -x "$ENV_DIR/bin/python" ] && [ -d "$CONFIG" ] \
  || stop "this is for a MainsailOS: ~/klipper, ~/klippy-env and ~/printer_data/config have to be there"
if [ -n "$BBF" ]; then
  [ -f "$BBF" ] || stop "there is no file $BBF"
  BBF="$(realpath "$BBF")"
fi

cd "$KLIPPER"
GIT_FILES="$(git rev-parse --absolute-git-dir)"
NOTED="$GIT_FILES/coreone-checkout" SPARE="$GIT_FILES/coreone-install.sh" HALF=0
if cut_off; then
  HALF=1
  say "The last update was cut off. This one finishes it first"
else
  [ -z "$(git status --porcelain --untracked-files=no)" ] \
    || stop "files in $KLIPPER were changed by hand ('git status' there lists them): they would be lost"
  rm -f "$NOTED"
fi
# (refs/coreone: what this script fetched, also when it was cut off after that)
[ -z "$(git log --oneline -n 1 HEAD --branches --not --remotes --tags --glob='refs/coreone/*')" ] \
  || stop "there are commits in $KLIPPER that are nowhere else: they would be lost"

[ "$IMAGE" = 1 ] || check_no_print

# --- What is fetched, next to what runs -----------------------------------

TMP="$(mktemp -d)"
STOPPED=0
# shellcheck disable=SC2329  # (the trap below)
finish() {
  local RES=$?
  # (to its end, whatever fails, and also when Ctrl-C is pressed twice)
  set +e
  trap '' INT TERM HUP PIPE
  rm -rf "$TMP"
  rm -f "$NOTED.new"
  if [ ! -e "$NOTED" ]; then
    rm -f "$SPARE"
  elif put_back; then
    echo "The update was cut off. The files of Klipper are whole again: $(git describe --always --tags). Run the update again" >&2
    # (also one that an earlier run left off)
    STOPPED=$((1 - IMAGE))
  else
    # (a mix of two versions is not to move a printer)
    [ "$STOPPED$IMAGE" != 00 ] || klipper_service stop
    options
    echo
    echo "KLIPPER STAYS OFF: only a part of its new files is there, and the old ones could not be put back."
    echo "  1. Do not restart the Raspberry Pi yet. That would start Klipper."
    echo "  2. If the card is full, delete old print files in Mainsail (G-Code Files)."
    echo "  3. Type this. It finishes the update and starts Klipper:"
    printf '     bash'; printf ' %q' "$SPARE" ${OPTS[0]+"${OPTS[@]}"}; echo
    exit "$RES"
  fi >&2
  if [ "$STOPPED" = 1 ]; then
    klipper_service start \
      || echo "Klipper was not started: do it in Mainsail, or restart the Raspberry Pi" >&2
  fi
  [ "$RES" = 0 ] || echo "The installation ended before it was done. It can be run again." >&2
}
trap finish EXIT

say "Fetching the Klipper of $REPO_URL"
git fetch -q --no-tags --prune "$REPO_URL" "+refs/heads/main:refs/coreone/main" \
    "+refs/tags/*:refs/coreone/tags/*"
if [ -z "$VERSION" ]; then
  VERSION="$(last_release)" \
    || stop "GitHub does not say which releases there are. Try again later, or name one with --version"
  VERSION="${VERSION:-main}"
fi
case "$VERSION" in
  main)      WANTED="$(git rev-parse --verify refs/coreone/main)" ;;
  v*-indx.*) WANTED="$(git rev-parse -q --verify "refs/coreone/tags/$VERSION^{commit}")" \
               || stop "there is no release $VERSION" ;;
  *) stop "--version is the tag of a release (v...-indx.<number>) or 'main'" ;;
esac
for FILE in coreone/config/printer.cfg coreone/host/requirements.txt \
            coreone/host/99-coreone-indx.rules; do
  mkdir -p "$TMP/$(dirname "$FILE")"
  git show "$WANTED:$FILE" > "$TMP/$FILE" 2> /dev/null \
    || stop "$VERSION is older than this script: it has no $FILE"
done
git show "$WANTED:scripts/klippy-requirements.txt" > "$TMP/klippy-requirements.txt"

# (only looked at here, before anything is changed)
if [ -n "$BBF" ]; then
  git show "$WANTED:coreone/bbf-puppies.py" > "$TMP/bbf-puppies.py"
  mkdir "$TMP/puppies"
  python3 "$TMP/bbf-puppies.py" "$BBF" -x "$TMP/puppies" > /dev/null 2>&1 \
    && [ -s "$TMP/puppies/fw-tool_offset_sensor.bin" ] \
    || stop "$BBF is not a firmware of Prusa's for a Core One with INDX"
fi

say "Python modules"
"$ENV_DIR/bin/pip" install -q --disable-pip-version-check \
    -r "$TMP/klippy-requirements.txt" -r "$TMP/coreone/host/requirements.txt"

# --- The change -----------------------------------------------------------

if ! cmp -s "$TMP/coreone/host/99-coreone-indx.rules" "$RULE"; then
  say "A fixed name for the xBuddy, /dev/coreone-xbuddy (sudo)"
  sudo install -m 644 "$TMP/coreone/host/99-coreone-indx.rules" "$RULE"
  if [ "$IMAGE" = 0 ]; then
    sudo udevadm control --reload
    sudo udevadm trigger --subsystem-match=tty
  fi
fi

if [ "$IMAGE" = 0 ]; then
  # (a print can have been started since)
  check_no_print
  STOPPED=1
  klipper_service stop || stop "Klipper could not be stopped"
  ! systemctl is-active -q klipper || stop "Klipper was told to stop and still runs"
fi

say "Klipper $VERSION"
# (the branch is on the commit of the release.  The one of the official
# Klipper goes: "Soft recovery" in Mainsail would return to it.)
[ "$VERSION" = main ] || git update-ref "refs/tags/$VERSION" "refs/coreone/tags/$VERSION"
unlock || stop "git is at work in $KLIPPER. Wait a minute, then run this again"
if [ "$HALF" = 1 ]; then
  drop "$WAS" "$GOAL"
  check_out "$GOAL" -f
fi
# (a file of the owner's where the new version has one: git refuses that too,
# but here nothing is noted yet, and what is in the way later is this script's)
git read-tree -m -u -n HEAD "$WANTED" \
  || stop "a file in $KLIPPER is in the way of the new version (its name is above). Move it, then run this again"
check_out "$WANTED"
git remote remove origin 2> /dev/null || true
git remote add -t main origin "$REPO_URL"
git update-ref refs/remotes/origin/main refs/coreone/main
git branch -q --set-upstream-to=origin/main main
git branch -q -D master 2> /dev/null || true

# The rest is done as the installer of that version does it, which knows
# what that version needs: an installer that is older or newer than this
# one hands over to it, with the options as they were understood here (the
# path of the .bbf in full).  Klipper is stopped, and the new one finds it
# so; if that one fails, this one starts Klipper again on its way out.
NEW_INSTALL="$KLIPPER/coreone/install.sh"
if [ -z "${COREONE_INSTALL_HANDED:-}" ] && [ -f "$NEW_INSTALL" ] \
   && [ "$(cat "$NEW_INSTALL")" != "$SELF_TEXT" ]; then
  say "The installer of $VERSION goes on"
  options
  RES=0
  COREONE_INSTALL_HANDED=1 bash "$NEW_INSTALL" "${OPTS[@]}" || RES=$?
  # (that one has started Klipper, or tried to)
  [ "$RES" != 0 ] || STOPPED=0
  exit "$RES"
fi

# --- Configuration --------------------------------------------------------

CFG="$CONFIG/printer.cfg"
OURS=0 FRESH=0
if [ -f "$CFG" ] && grep -Eq '^\[(include .*coreone/config/machine\.cfg|indx_head)\]' "$CFG"; then
  OURS=1
fi
if [ "$OURS" = 1 ] && [ "$NEW_CONFIG" = 0 ]; then
  say "printer.cfg stays as it is"
else
  if [ -e "$CFG" ]; then
    KEPT="$CONFIG/printer-before-indx-$(date +%Y%m%d_%H%M%S).cfg"
    cp -p "$CFG" "$KEPT"
    say "The printer.cfg that was there is now $(basename "$KEPT")"
  fi
  sed 's|^serial: .*|serial: /dev/coreone-xbuddy|' "$TMP/coreone/config/printer.cfg" > "$CFG.new"
  mv "$CFG.new" "$CFG"
  FRESH=1
  say "printer.cfg is new"
fi

# The .bbf of Prusa's goes with the configuration files, under a name that
# ends in .bbf: INDX_SETUP_SENSOR_FIRMWARE looks there.  It takes the file of
# the tool offset sensor out of the .bbf whose firmware the head and the
# extension board show that they run, and only that tells that the sensor has
# the same file.  So nothing is taken out of it here, and a file of the
# sensor that is there stays (#571).  SETUP_PRINTER runs that command only
# as long as there is no such file: with one there, the owner types it
SENSOR="$DATA/indx/fw-tool_offset_sensor.bin"
if [ -n "$BBF" ]; then
  KEPT_BBF="$CONFIG/$(basename "$BBF" .bbf).bbf"
  cmp -s "$BBF" "$KEPT_BBF" || put_file "$BBF" "$KEPT_BBF"
  # (-f, as SETUP_PRINTER has it: a file of any size is one that is there)
  if [ -f "$SENSOR" ]; then
    say "$(basename "$KEPT_BBF") is with the configuration files now. The file of the tool offset sensor that is there stays as it is. To replace it with the one from this .bbf, type INDX_SETUP_SENSOR_FIRMWARE in Mainsail's console: it does so only if this .bbf is the firmware that the printer ran last"
  else
    say "$(basename "$KEPT_BBF") is with the configuration files now. SETUP_PRINTER (INDX_SETUP_SENSOR_FIRMWARE) takes the file of the tool offset sensor out of it, if it is the firmware that the printer ran last"
  fi
fi
# (a new printer.cfg gets the sensor that was set up before)
if [ "$FRESH" = 1 ] && [ -s "$SENSOR" ]; then
  if grep -q '^#\[include .*coreone/config/tool_offset_sensor\.cfg\]' "$CFG"; then
    sed -i 's|^#\(\[include .*coreone/config/tool_offset_sensor\.cfg\]\)|\1|' "$CFG"
  fi
  if grep -q '^\[include .*coreone/config/tool_offset_sensor\.cfg\]' "$CFG"; then
    say "The tool offset sensor is on"
  else
    say "The file of the tool offset sensor is $SENSOR (printer.cfg does not include tool_offset_sensor.cfg)"
  fi
fi

# Mainsail offers no other Klipper than the one that the printer's firmware
# belongs to: an update is this script and, with it, a new firmware file
MOON_CFG="$CONFIG/moonraker.conf"
MOON_RESTART=0
if [ -f "$MOON_CFG" ]; then
  python3 - "$MOON_CFG" "$WANTED" > "$TMP/moonraker.conf" <<'PYEOF'
import re, sys
BEGIN = "# >>> coreone/install.sh"
END = "# <<< coreone/install.sh"
with open(sys.argv[1]) as f:
    data = f.read()
data = re.sub(r"\n*" + BEGIN + r".*?" + END + r"\n?", "\n", data, flags=re.S)
if re.search(r"(?m)^\[update_manager klipper\]", data) is None:
    data = (data.rstrip("\n") + "\n\n" + BEGIN + "\n"
            "# Klipper has to match the firmware of the printer: it is updated by\n"
            "# that script, and not from Mainsail\n"
            "[update_manager klipper]\npinned_commit: " + sys.argv[2] + "\n"
            "report_anomalies: False\n" + END + "\n")
else:
    sys.stderr.write("moonraker.conf has an [update_manager klipper] of its own:"
                     " it stays as it is\n")
sys.stdout.write(data)
PYEOF
  if ! cmp -s "$TMP/moonraker.conf" "$MOON_CFG"; then
    put_file "$TMP/moonraker.conf" "$MOON_CFG"
    MOON_RESTART=1
  fi
fi

# Moonraker may restart the service of the display, so that an update needs
# no sudo for it (Moonraker reads this list when it starts)
ASVC="$DATA/moonraker.asvc"
# (Moonraker writes its own list there at its first start, and only when
# the file is not there: an image has none yet, and gets that list here)
ASVC_DEFAULTS="$HOME/moonraker/moonraker/assets/default_allowed_services"
if [ "$DOCKSIDE" = 1 ] && [ ! -f "$ASVC" ] && [ -f "$ASVC_DEFAULTS" ]; then
  put_file "$ASVC_DEFAULTS" "$ASVC"
fi
if [ "$DOCKSIDE" = 1 ] && [ -f "$ASVC" ] && ! grep -qx dockside "$ASVC"; then
  [ -z "$(tail -c 1 "$ASVC")" ] || echo >> "$ASVC"
  echo dockside >> "$ASVC"
  MOON_RESTART=1
fi

if [ "$IMAGE" = 0 ] && [ "$STOPPED" = 1 ]; then
  klipper_service start && STOPPED=0
fi
if [ "$IMAGE" = 0 ] && [ "$MOON_RESTART" = 1 ]; then
  api -X POST "$MOONRAKER/server/restart" > /dev/null || true
  # (it answers for a moment yet, and then not for some seconds)
  sleep 2
  for _ in $(seq 30); do
    curl -fs -m 10 -o /dev/null "$MOONRAKER/server/info" && break
    sleep 2
  done
fi

# --- Filament DB and Dockside ---------------------------------------------

[ "$IMAGE" = 1 ] || filament_db
[ "$IMAGE" = 1 ] || [ "$DOCKSIDE" = 0 ] || dockside

FIRMWARE="https://github.com/hyiger/coreone-indx-klipper/releases/tag/$VERSION"
[ "$VERSION" != main ] \
  || FIRMWARE="there is no file of this version: ~/klipper/coreone/build-release.sh makes one"
say "Done: Klipper $VERSION ($(git describe --always --tags))"
cat <<EOF

The firmware of the printer has to be of the same version:
  $FIRMWARE
How it gets on the printer, and what comes after: ~/klipper/coreone/docs/INSTALL.md

EOF
if [ "$IMAGE" = 0 ]; then
  say "Checking the installation"
  echo "(Until the firmware file is flashed, it says that Klipper can not reach the printer)"
  "$KLIPPER/coreone/host/check-install.sh" || true
fi
}

main "$@"
exit 0
