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
#                      last: the file of the tool offset sensor is taken out
#                      of it, and the sensor turned on
#   --new-config       replace a printer.cfg that is one for INDX already
#   --unchecked        go on when Moonraker does not say whether a print runs
#   --no-dockside      leave Dockside as it is
#   --check            only check the installation, change nothing
#   --image            for the build of an SD card image: nothing runs yet
#
# It is run by the user that Klipper runs as.  It asks for the password of
# sudo only where it has to: for the rule with the name of the xBuddy, for
# the lines of the web server for Dockside, and for Dockside on a display,
# each when it is new or changed.  An update of an installation from the
# SD card image of a release needs none of them.  It does not touch the
# printer: its firmware is flashed from a USB stick (coreone/docs/INSTALL.md).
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
  SHOWN="$(cat "$MARK" 2> /dev/null || echo "$BEFORE")"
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
      api -X POST "$MOONRAKER/machine/services/restart?service=dockside" > /dev/null 2>&1 \
        || sudo systemctl restart dockside \
        || echo "The display shows the new version after the next start of the Raspberry Pi" >&2
    fi
    echo "$HEAD" > "$MARK"
  elif display_connected; then
    say "Dockside on the display that is connected (sudo; it installs a browser: some minutes)"
    sudo "$DOCKSIDE_DIR/pi/install.sh" --control --unchecked \
      || stop "Dockside on the display could not be installed. Run this again to try once more"
    echo "$HEAD" > "$MARK"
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
[ -z "$(git status --porcelain --untracked-files=no)" ] \
  || stop "files in $KLIPPER were changed by hand ('git status' there lists them): they would be lost"
[ -z "$(git log --oneline -n 1 HEAD --branches --not --remotes --tags)" ] \
  || stop "there are commits in $KLIPPER that are nowhere else: they would be lost"

[ "$IMAGE" = 1 ] || check_no_print

# --- What is fetched, next to what runs -----------------------------------

TMP="$(mktemp -d)"
STOPPED=0
# shellcheck disable=SC2329  # (the trap below)
finish() {
  local RES=$?
  rm -rf "$TMP"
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
git checkout -q -B main "$WANTED"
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
  HAND=(--version "$VERSION")
  [ -z "$BBF" ] || HAND+=(--prusa-bbf "$BBF")
  [ "$NEW_CONFIG" = 0 ] || HAND+=(--new-config)
  [ "$UNCHECKED" = 0 ] || HAND+=(--unchecked)
  [ "$DOCKSIDE" = 1 ] || HAND+=(--no-dockside)
  [ "$IMAGE" = 0 ] || HAND+=(--image)
  RES=0
  COREONE_INSTALL_HANDED=1 bash "$NEW_INSTALL" "${HAND[@]}" || RES=$?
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

SENSOR="$DATA/indx/fw-tool_offset_sensor.bin"
if [ -n "$BBF" ]; then
  mkdir -p "$DATA/indx"
  put_file "$TMP/puppies/fw-tool_offset_sensor.bin" "$SENSOR"
fi
# (a new printer.cfg gets the sensor that an earlier run has set up)
if [ -n "$BBF" ] || { [ "$FRESH" = 1 ] && [ -s "$SENSOR" ]; }; then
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

# --- Dockside -------------------------------------------------------------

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
