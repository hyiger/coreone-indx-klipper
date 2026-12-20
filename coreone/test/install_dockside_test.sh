#!/bin/bash
# Dockside in an update: coreone/host/dockside-web.sh run without sudo, and
# the step "dockside" of coreone/install.sh, with a Dockside repository of
# its own and stand-ins for sudo and Moonraker.  Run it as a user, not as
# root.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
WEB="$HERE/../host/dockside-web.sh"
INSTALL="$HERE/../install.sh"
[ "$(id -u)" != 0 ] || { echo "run this as a user, not as root"; exit 1; }
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fail() { echo "FAIL $*"; exit 1; }
ok()   { echo "ok   $*"; }
G=(git -c user.name=t -c user.email=t@example.com -c init.defaultBranch=main)

# A Dockside: one, then a change of its page, then one of the display's installer
SRC="$TMP/dockside.git"
"${G[@]}" init -q "$SRC"
mkdir -p "$SRC/app" "$SRC/pi"
echo one > "$SRC/app/index.html"; echo one > "$SRC/pi/install.sh"
"${G[@]}" -C "$SRC" add . && "${G[@]}" -C "$SRC" commit -qm one
ONE="$(git -C "$SRC" rev-parse HEAD)"
echo two > "$SRC/app/index.html"
"${G[@]}" -C "$SRC" commit -qam page
PAGE="$(git -C "$SRC" rev-parse HEAD)"
echo three > "$SRC/pi/install.sh"
"${G[@]}" -C "$SRC" commit -qam installer
INSTALLER="$(git -C "$SRC" rev-parse HEAD)"

# --- dockside-web.sh without sudo -----------------------------------------

H="$TMP/home"
mkdir -p "$H/mainsail"
SITE="$TMP/mainsail.site"
printf 'server {\n    listen 80;\n\n    location / {\n        root %s/mainsail;\n    }\n}\n' "$H" > "$SITE"
cp "$SITE" "$TMP/site.before"
export DOCKSIDE_TEST_URL="$SRC" DOCKSIDE_TEST_HOME="$H" DOCKSIDE_SITE="$SITE"

RES=0
DOCKSIDE_TEST_COMMIT="$ONE" bash "$WEB" > "$TMP/out" 2>&1 || RES=$?
[ "$RES" = 3 ] || { cat "$TMP/out"; fail "a web server without Dockside: exit $RES, not 3"; }
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$ONE" ] || fail "the first checkout is not at its version"
cmp -s "$SITE" "$TMP/site.before" || fail "the web server's file was changed without root"
grep -qF "sudo" "$TMP/out" || fail "it does not say that sudo is needed"
ok "no lines in the web server yet: Dockside is fetched, and it ends with 3 for sudo"

# The web server's file as the run with sudo writes it
sed -n '/^edit_site() {$/,/^}$/p' "$WEB" > "$TMP/edit_site.sh"
grep -q '^edit_site' "$TMP/edit_site.sh" || fail "no edit_site in dockside-web.sh"
# shellcheck disable=SC1091
. "$TMP/edit_site.sh"
HOME_DIR="$H" edit_site add "$TMP/site.new"
grep -q 'location /dockside/app/' "$TMP/site.new" || fail "edit_site wrote no Dockside"
cp "$TMP/site.new" "$SITE"

DOCKSIDE_TEST_COMMIT="$PAGE" bash "$WEB" > "$TMP/out" 2>&1 || { cat "$TMP/out"; fail "an update without sudo failed"; }
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$PAGE" ] || fail "the update is not at its version"
cmp -s "$SITE" "$TMP/site.new" || fail "the web server's file was changed"
ok "an update: the checkout moves on, without sudo"

echo changed > "$H/dockside/app/index.html"
! DOCKSIDE_TEST_COMMIT="$INSTALLER" bash "$WEB" > "$TMP/out" 2>&1 || fail "a file changed by hand was lost"
grep -q "changed by hand" "$TMP/out" || { cat "$TMP/out"; fail "it does not say why it stops"; }
git -C "$H/dockside" checkout -q -- app/index.html
ok "a file changed by hand stops it"

! bash "$WEB" --image > /dev/null 2>&1 || fail "--image ran without root"
! bash "$WEB" --remove > /dev/null 2>&1 || fail "--remove ran without root"
ok "--image and --remove need root"

# --- the step "dockside" of install.sh ------------------------------------

{
  grep -E '^(say|stop)\(\)' "$INSTALL"
  sed -n '/^display_connected() {$/,/^}$/p; /^dockside() {$/,/^}$/p' "$INSTALL"
} > "$TMP/steps.sh"
grep -q '^dockside()' "$TMP/steps.sh" || fail "no step dockside in install.sh"
# shellcheck disable=SC1091
. "$TMP/steps.sh"

# (stand-ins: dockside-web.sh checks out $TARGET and ends with $WEB_EXIT,
# or 0 under sudo; sudo and Moonraker write down what they are asked)
KLIPPER="$TMP/klipper"
mkdir -p "$KLIPPER/coreone/host" "$TMP/bin" "$TMP/drm/card1-DSI-2"
cat > "$KLIPPER/coreone/host/dockside-web.sh" <<'EOF'
#!/bin/bash
[ -d "$DOCKSIDE_DIR/.git" ] || git clone -q "$SRC" "$DOCKSIDE_DIR"
git -C "$DOCKSIDE_DIR" checkout -q "$TARGET"
exit "${WEB_EXIT:-0}"
EOF
cat > "$TMP/bin/sudo" <<'EOF'
#!/bin/bash
echo "sudo $*" >> "$LOG"
[ -z "${SUDO_FAIL:-}" ] || exit 1
[ "$1 $2" != "bash $KLIPPER/coreone/host/dockside-web.sh" ] || WEB_EXIT=0 "$@"
EOF
chmod +x "$TMP/bin/sudo"
api() { echo "moonraker $*" >> "$LOG"; }
export PATH="$TMP/bin:$PATH" SRC KLIPPER LOG="$TMP/log" COREONE_DISPLAYS="$TMP/drm/card*-*/status"
DOCKSIDE_DIR="$TMP/dockside"
export DOCKSIDE_DIR
DOCKSIDE_UNIT="$TMP/dockside.service"
# shellcheck disable=SC2034  # (for the step)
MOONRAKER=http://moonraker
echo disconnected > "$TMP/drm/card1-DSI-2/status"

# step <what> <version> <exit of dockside-web.sh> <lines that the log must be>...
step() {
  local WHAT="$1"
  export TARGET="$2" WEB_EXIT="$3"
  shift 3
  : > "$LOG"
  (dockside) > "$TMP/out" 2>&1 || { cat "$TMP/out"; fail "$WHAT: the step failed"; }
  printf '%s\n' "$@" | grep . > "$TMP/want" || true
  cmp -s "$TMP/want" "$LOG" || { echo "--- asked:"; cat "$LOG"; echo "--- not:"; cat "$TMP/want"; fail "$WHAT"; }
  [ "$(git -C "$DOCKSIDE_DIR" rev-parse HEAD)" = "$TARGET" ] || fail "$WHAT: not at its version"
  ok "$WHAT"
}

step "new: the web server's lines with sudo, no display" "$ONE" 3 \
  "sudo bash $KLIPPER/coreone/host/dockside-web.sh"
step "the same version again: nothing to ask" "$ONE" 0
echo connected > "$TMP/drm/card1-DSI-2/status"
step "a display is connected: Dockside is installed on it" "$ONE" 0 \
  "sudo $DOCKSIDE_DIR/pi/install.sh --control --unchecked"
touch "$DOCKSIDE_UNIT"
step "a new page: Moonraker restarts the display, no sudo" "$PAGE" 0 \
  "moonraker -X POST http://moonraker/machine/services/restart?service=dockside"
export TARGET="$INSTALLER" WEB_EXIT=0
: > "$LOG"
! (export SUDO_FAIL=1; dockside) > "$TMP/out" 2>&1 || fail "a failed installer of the display went unnoticed"
grep -q "Run this again" "$TMP/out" || { cat "$TMP/out"; fail "it does not say to run it again"; }
ok "a new installer of the display that fails stops it, and says to run it again"
step "... and the run after it sets the display up, though the checkout is there already" \
  "$INSTALLER" 0 "sudo $DOCKSIDE_DIR/pi/install.sh --unchecked"
step "the display's service and the same version: nothing" "$INSTALLER" 0

export TARGET="$ONE" WEB_EXIT=1
! (dockside) > "$TMP/out" 2>&1 || fail "a failed dockside-web.sh went unnoticed"
grep -q "Dockside could not be updated" "$TMP/out" || { cat "$TMP/out"; fail "no reason given"; }
ok "a failed dockside-web.sh stops the installation"
echo "PASSED"
