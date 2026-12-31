#!/usr/bin/env bash
# Look at the Raspberry Pi of a Core One with INDX and say, in plain words,
# whether its installation is right, and what to do where it is not.
# Nothing is changed, nothing is sent to the printer, and it needs no sudo.
#
#   ~/klipper/coreone/host/check-install.sh
#
# coreone/install.sh runs it at its end; "install.sh --check" runs it alone.
# Each line begins with OK, PROBLEM or NOTE.  It ends with 0 when there is
# no PROBLEM, and with 1 when there is.
set -uo pipefail

HOME_DIR="${COREONE_HOME:-$HOME}"
MOONRAKER="${COREONE_MOONRAKER:-http://127.0.0.1:7125}"
WEB="${COREONE_WEB:-http://127.0.0.1}"
XBUDDY="${COREONE_XBUDDY:-/dev/coreone-xbuddy}"
DISPLAYS="${COREONE_DISPLAYS:-/sys/class/drm/card*-*/status}"
UNITS="${COREONE_UNITS:-/etc/systemd/system}"
# (how long Klipper may take to reach the printer after a start)
STARTUP_WAIT="${COREONE_STARTUP_WAIT:-30}"
KLIPPER="$HOME_DIR/klipper"
DOCKSIDE="$HOME_DIR/dockside"

PROBLEMS=0
ok()      { echo "OK       $*"; }
note()    { echo "NOTE     $*"; }
problem() { echo "PROBLEM  $1"; shift; for L in "$@"; do echo "         $L"; done
            PROBLEMS=$((PROBLEMS + 1)); }

# A value out of Moonraker's answer: get <path> <key> <key>...
get() {
  local URL="$1"; shift
  curl -fsS -m 10 "$MOONRAKER$URL" 2> /dev/null | python3 -c '
import json, sys
try:
    v = json.load(sys.stdin)["result"]
    for k in sys.argv[1:]:
        v = v[k]
except Exception:
    sys.exit(1)
print(v if not isinstance(v, (dict, list)) else json.dumps(v))' "$@"
}

# The commit of a version as Klipper writes it (git describe --always
# --tags --dirty): the tag of a release (v0.13.0-indx.1), a commit after one
# (v0.13.0-indx.1-12-gabc1234), or a commit alone.  In full when ~/klipper
# knows it; nothing when it can not be told.  (A tag is in refs/tags when
# its release was installed here, and in refs/coreone/tags when the
# installer has fetched it)
commit_of() {
  local V="${1%%-dirty*}" C=""
  if [[ "$V" =~ -g([0-9a-f]{7,40})$ ]]; then C="${BASH_REMATCH[1]}"
  elif [[ "$V" =~ ^[0-9a-f]{7,40}$ ]]; then C="$V"
  fi
  if [ -n "$C" ]; then
    git -C "$KLIPPER" rev-parse -q --verify "$C^{commit}" 2> /dev/null || echo "$C"
  elif [ -n "$V" ]; then
    git -C "$KLIPPER" rev-parse -q --verify "refs/tags/$V^{commit}" 2> /dev/null \
      || git -C "$KLIPPER" rev-parse -q --verify "refs/coreone/tags/$V^{commit}" 2> /dev/null \
      || true
  fi
}
# The tag of a release, which is all that a release says of its version
RELEASE='^v[0-9.]+-indx\.[0-9]+$'

echo "The Raspberry Pi $(hostname 2> /dev/null || echo '?'), $(date '+%Y-%m-%d %H:%M')"

# --- Klipper on the Raspberry Pi ------------------------------------------

VERSION=""
if [ -d "$KLIPPER/.git" ]; then
  VERSION="$(git -C "$KLIPPER" describe --always --tags 2> /dev/null || echo '?')"
  if git -C "$KLIPPER" cat-file -e HEAD:coreone/install.sh 2> /dev/null; then
    ok "Klipper for the Core One with INDX is installed: $VERSION"
  else
    problem "$KLIPPER is another Klipper, not the one for the Core One with INDX" \
      "The installer puts the one for the Core One with INDX in its place, at its newest release:" \
      "curl -fLO https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/install.sh" \
      "bash install.sh"
  fi
  if [ -e "$KLIPPER/.git/coreone-checkout" ]; then
    problem "an update of Klipper was cut off: only a part of its new files is there" \
      "Type the command of the update again, but with this script:" \
      "bash $KLIPPER/.git/coreone-install.sh --version <version>"
  elif [ -n "$(git -C "$KLIPPER" status --porcelain --untracked-files=no 2> /dev/null)" ]; then
    note "files in $KLIPPER were changed by hand ('git status' there lists them); an update stops for them"
  fi
else
  problem "there is no Klipper in $KLIPPER" \
    "This Raspberry Pi was not made from the image of a release. The install guide says how"
fi
# What the installer is told where a line below advises it: the version that
# is here, as without one it takes the newest release.  A Klipper from main
# has no name that the installer takes: "main" is what main is today (#574)
AGAIN="--version $VERSION" TODAY=""
if ! [[ "$VERSION" =~ $RELEASE ]]; then
  AGAIN="--version main"
  TODAY=" (this also moves Klipper to today's main, which needs a new firmware file on the printer)"
fi

# --- Moonraker and Klipper ------------------------------------------------

STATE=""
if ! curl -fsS -m 10 -o /dev/null "$MOONRAKER/server/info" 2> /dev/null; then
  problem "Moonraker does not answer (it is what Mainsail and Dockside talk to)" \
    "Restart the Raspberry Pi: unplug it, wait ten seconds, plug it in again" \
    "If it stays like this: sudo systemctl status moonraker"
else
  ok "Moonraker answers"
  STATE="$(get /printer/info state || true)"
  WAITED=0
  while [ "$STATE" = startup ] && [ "$WAITED" -lt "$STARTUP_WAIT" ]; do
    sleep 2; WAITED=$((WAITED + 2))
    STATE="$(get /printer/info state || true)"
  done
  MESSAGE="$(get /printer/info state_message || true)"
  FIRST="$(printf '%s\n' "$MESSAGE" | sed -n '/./{p;q;}')"
  case "$STATE" in
    ready) ok "Klipper is ready" ;;
    "")    problem "Klipper does not answer Moonraker" \
             "In Mainsail: the button FIRMWARE RESTART, or restart the Raspberry Pi" ;;
    startup)
      problem "Klipper has not reached the printer in $STARTUP_WAIT seconds" \
        "Is the printer switched on, and the USB cable in at both ends?" \
        "Does the printer's own screen show Klipper's screen? If not, flash the firmware file" ;;
    *)
      case "$MESSAGE" in
        *"Unable to connect"*|*"Unable to open serial"*)
          problem "Klipper can not reach the printer: $FIRST" \
            "Is the printer switched on, and the USB cable in at both ends? Use a short cable" \
            "Does the printer's own screen show Klipper's screen? If not, flash the firmware file" \
            "Then, in Mainsail: FIRMWARE RESTART" ;;
        *"Protocol error"*|*"MCU error during connect"*)
          problem "the firmware on the printer does not fit this Klipper: $FIRST" \
            "Flash the firmware file of the same version as Klipper here ($VERSION)" \
            "Then, in Mainsail: FIRMWARE RESTART" ;;
        *)
          problem "Klipper is not ready ($STATE): $FIRST" \
            "Mainsail shows the whole message. Put right what it names, then FIRMWARE RESTART" ;;
      esac ;;
  esac
fi

# --- The printer ----------------------------------------------------------

if [ -e "$XBUDDY" ]; then
  ok "the printer is connected by USB ($XBUDDY)"
else
  problem "no printer on USB: $XBUDDY is not there" \
    "Is the printer switched on, and the USB cable in at both ends?" \
    "The printer shows up only with the firmware of this project on it: flash the firmware file"
fi

if [ "$STATE" = ready ]; then
  HOST_VERSION="$(get /printer/info software_version || true)"
  FW_VERSION="$(get '/printer/objects/query?mcu' status mcu mcu_version || true)"
  A="$(commit_of "$HOST_VERSION")" B="$(commit_of "$FW_VERSION")"
  # (a commit that ~/klipper does not know is compared by its first digits)
  N=$(( ${#A} < ${#B} ? ${#A} : ${#B} ))
  if [ -z "$FW_VERSION" ]; then
    note "the printer did not say which firmware it has"
  elif [ "${HOST_VERSION%%-dirty*}" = "${FW_VERSION%%-dirty*}" ]; then
    ok "the printer's firmware is the version of Klipper ($HOST_VERSION)"
  # (two releases with two names are two versions: no tag has to be known
  # here for that.  A card from the image has the tag of its own release only)
  elif { [ -z "$A" ] || [ -z "$B" ] || [ "$N" -lt 7 ]; } \
       && ! [[ "${HOST_VERSION%%-dirty*}" =~ $RELEASE && "${FW_VERSION%%-dirty*}" =~ $RELEASE ]]; then
    note "can not tell whether the firmware ($FW_VERSION) is the version of Klipper ($HOST_VERSION)"
  elif [ "$N" -ge 7 ] && [ "${A:0:$N}" = "${B:0:$N}" ]; then
    ok "the printer's firmware is the version of Klipper ($HOST_VERSION)"
  else
    problem "the printer's firmware ($FW_VERSION) is another version than Klipper ($HOST_VERSION)" \
      "Flash the firmware file of the version that is installed here: $VERSION" \
      "Until then the printer may do things differently from what this Klipper expects"
  fi
fi

# --- Dockside -------------------------------------------------------------

PIN="$(sed -n 's/^DOCKSIDE_COMMIT="\(.*\)"$/\1/p' "$KLIPPER/coreone/host/dockside-web.sh" 2> /dev/null || true)"
if [ ! -d "$DOCKSIDE/.git" ]; then
  note "Dockside is not installed (the page made for a touchscreen; Mainsail works without it)"
else
  HEAD="$(git -C "$DOCKSIDE" rev-parse HEAD 2> /dev/null || true)"
  if [ -n "$PIN" ] && [ "$HEAD" != "$PIN" ]; then
    problem "Dockside is another version than this Klipper's (${HEAD:0:7}, not ${PIN:0:7})" \
      "Its buttons may send commands that this Klipper does not know" \
      "Run ~/klipper/coreone/install.sh $AGAIN once more$TODAY"
  else
    ok "Dockside is the version of this Klipper (${HEAD:0:7})"
  fi
  if curl -fsS -m 10 -o /dev/null "$WEB/dockside/app/index.html" 2> /dev/null; then
    ok "Dockside opens in a browser: http://$(hostname 2> /dev/null || echo '<name>').local/dockside/"
  else
    problem "the web server does not serve Dockside at /dockside/" \
      "Type this: sudo $KLIPPER/coreone/host/dockside-web.sh" \
      "It has the web server serve Dockside again, at the version of this Klipper"
  fi
fi

# --- Filament DB ----------------------------------------------------------

# (the service that brings Filament DB and the NFC reader to Klipper)
FDB="$KLIPPER/coreone/host/filament-db.sh"
if [ -f "$UNITS/filament-db-bridge.service" ] && [ -f "$FDB" ]; then
  if ! OLD="$(FILAMENT_DB_BRIDGE_UNIT="$UNITS/filament-db-bridge.service" bash "$FDB" stale 2> /dev/null)"; then
    note "can not tell whether Filament DB and its bridge are the version of this Klipper"
  elif [ -n "$OLD" ]; then
    problem "Filament DB or its bridge to Klipper is older than this Klipper" \
      "Type this: sudo $FDB update"
  else
    ok "Filament DB and its bridge to Klipper are the version of this Klipper"
  fi
fi

# --- The display on the Raspberry Pi --------------------------------------

DISPLAY_CONNECTED=0
for F in $DISPLAYS; do
  [ -f "$F" ] && [ "$(cat "$F" 2> /dev/null)" = connected ] && DISPLAY_CONNECTED=1
done
if [ -f "$UNITS/dockside.service" ]; then
  if [ "$DISPLAY_CONNECTED" = 0 ]; then
    ok "no display is connected; Dockside comes up on one when it is (switch off first)"
  elif systemctl is-active -q dockside 2> /dev/null; then
    ok "Dockside runs on the display"
  else
    problem "a display is connected, and Dockside does not run on it" \
      "Restart the Raspberry Pi. If it stays dark: journalctl -t dockside -b"
  fi
elif [ "$DISPLAY_CONNECTED" = 1 ]; then
  note "a display is connected and Dockside is not installed for it: ~/klipper/coreone/install.sh $AGAIN does that$TODAY"
fi

# --- The Raspberry Pi itself ----------------------------------------------

if command -v vcgencmd > /dev/null; then
  T="$(vcgencmd get_throttled 2> /dev/null | sed -n 's/^throttled=//p')"
  if [ -n "$T" ] && (( T & 0x1 )); then
    problem "the Raspberry Pi gets too little power now" \
      "Use the power supply made for this Raspberry Pi (for a Raspberry Pi 5: the 27 W one)"
  elif [ -n "$T" ] && (( T & 0x10000 )); then
    problem "the Raspberry Pi got too little power since it started" \
      "Use the power supply made for this Raspberry Pi (for a Raspberry Pi 5: the 27 W one)"
  elif [ -n "$T" ]; then
    ok "the Raspberry Pi has enough power"
  fi
fi
FREE="$(df -Pm "$HOME_DIR" 2> /dev/null | awk 'NR == 2 { print $4 }')"
if [ -n "$FREE" ] && [ "$FREE" -lt 1024 ]; then
  problem "only $FREE MB are free on the card of the Raspberry Pi" \
    "Delete old print files in Mainsail (G-Code Files)"
elif [ -n "$FREE" ]; then
  ok "$((FREE / 1024)) GB are free on the Raspberry Pi"
fi
ADDRESSES="$(hostname -I 2> /dev/null | tr ' ' '\n' | grep -v ':' | grep . | tr '\n' ' ' || true)"
[ -z "$ADDRESSES" ] || note "addresses of this Raspberry Pi in your network: $ADDRESSES(http://<address>/ opens Mainsail when the name does not)"

echo
if [ "$PROBLEMS" = 0 ]; then
  echo "Everything that was looked at is right."
  exit 0
fi
echo "$PROBLEMS problem(s): see the lines that begin with PROBLEM."
exit 1
