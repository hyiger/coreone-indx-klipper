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
echo one > "$SRC/app/gone.js"; head -c 300000 /dev/zero | tr '\0' 1 > "$SRC/app/large.js"
"${G[@]}" -C "$SRC" add . && "${G[@]}" -C "$SRC" commit -qm one
ONE="$(git -C "$SRC" rev-parse HEAD)"
echo two > "$SRC/app/index.html"
# (and a large file, for a checkout that is cut off, and one that goes)
head -c 300000 /dev/zero | tr '\0' 2 > "$SRC/app/large.js"
git -C "$SRC" mv app/gone.js app/zz.js
"${G[@]}" -C "$SRC" add . && "${G[@]}" -C "$SRC" commit -qm page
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

# A change that the owner committed there: the update would take main off it,
# and it would be on no branch any more.  Refused as in ~/klipper, also for
# the version that is installed (#575)
echo "my own button" >> "$H/dockside/app/index.html"
"${G[@]}" -C "$H/dockside" commit -qam "the owner's change"
MINE="$(git -C "$H/dockside" rev-parse HEAD)"
for PIN in "$PAGE" "$INSTALLER"; do
  RES=0
  DOCKSIDE_TEST_COMMIT="$PIN" bash "$WEB" > "$TMP/out" 2>&1 || RES=$?
  [ "$(git -C "$H/dockside" rev-parse main)" = "$MINE" ] \
    || { cat "$TMP/out"; fail "a commit of the owner's was taken off main (exit $RES), and is on no branch"; }
  [ "$RES" = 1 ] || { cat "$TMP/out"; fail "commits of the owner's: exit $RES, not 1"; }
  grep -qF "there are commits in $H/dockside that are nowhere else: they would be lost" "$TMP/out" \
    || { cat "$TMP/out"; fail "it does not say why it stops"; }
done
grep -q "my own button" "$H/dockside/app/index.html" || fail "the owner's page was replaced"
ok "commits of the owner's that are nowhere else stop it, with the words of the installer"
# (the update moves main wherever HEAD is: the owner's commit on it counts
# also when the version itself is what is checked out, and main is not)
git -C "$H/dockside" checkout -q --detach "$INSTALLER"
RES=0
DOCKSIDE_TEST_COMMIT="$INSTALLER" bash "$WEB" > "$TMP/out" 2>&1 || RES=$?
[ "$(git -C "$H/dockside" rev-parse main)" = "$MINE" ] \
  || { cat "$TMP/out"; fail "a commit of the owner's was taken off a main that is not checked out (exit $RES)"; }
[ "$RES" = 1 ] || { cat "$TMP/out"; fail "commits of the owner's on a main that is not checked out: exit $RES, not 1"; }
ok "... also on a main that is not checked out"
git -C "$H/dockside" checkout -q main
# (what the script fetched itself is not the owner's: a clone from before
# the version that is checked out has that one from no remote)
git -C "$H/dockside" reset -q --hard "$PAGE"
git -C "$H/dockside" remote remove origin
DOCKSIDE_TEST_COMMIT="$INSTALLER" bash "$WEB" > "$TMP/out" 2>&1 \
  || { cat "$TMP/out"; fail "what it fetched itself is taken for commits of the owner"; }
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$INSTALLER" ] || fail "the update is not at its version"
DOCKSIDE_TEST_COMMIT="$PAGE" bash "$WEB" > "$TMP/out" 2>&1 \
  || { cat "$TMP/out"; fail "an older version: what it fetched itself is taken for commits of the owner"; }
[ "$(git -C "$H/dockside" rev-parse HEAD)" = "$PAGE" ] || fail "the older version is not checked out"
ok "... and what it fetched itself is not taken for them"

# A checkout that is cut off: git's command of that name in the file "cut" has
# no room for the large file, or is killed there with a "killed" in it
mkdir "$TMP/cutting"
cat > "$TMP/cutting/git" <<EOF
#!/bin/bash
if grep -qsx -- "\$3" "$TMP/cut"; then
  grep -qx killed "$TMP/cut" || trap '' XFSZ
  ulimit -c 0; ulimit -f 100
fi
exec "$(command -v git)" "\$@"
EOF
printf '#!/bin/sh\n[ -e "%s/git-runs" ]\n' "$TMP" > "$TMP/cutting/pgrep"
chmod +x "$TMP/cutting/"*
D="$H/dockside"
web() { DOCKSIDE_TEST_COMMIT="$1" PATH="$TMP/cutting:$PATH" bash "$WEB" > "$TMP/out" 2>&1; }
whole() {
  if [ "$(git -C "$D" rev-parse HEAD)" != "$1" ] || [ -n "$(git -C "$D" status --porcelain)" ] \
     || [ -e "$D/.git/coreone-checkout" ] || [ -e "$D/.git/index.lock" ]; then
    cat "$TMP/out"
    fail "Dockside is not whole: $2"
  fi
}
for HOW in error killed; do
  rm -rf "$D"
  printf 'checkout\n%s\n' "$HOW" > "$TMP/cut"
  ! web "$ONE" || fail "a first checkout that was cut off went unnoticed ($HOW)"
  grep -q "Then run this again" "$TMP/out" || { cat "$TMP/out"; fail "it does not say what to do"; }
  rm "$TMP/cut"
  web "$ONE" || { cat "$TMP/out"; fail "a first checkout that was cut off can not be finished ($HOW)"; }
  whole "$ONE" "the first checkout, $HOW"

  printf 'checkout\n%s\n' "$HOW" > "$TMP/cut"
  ! web "$PAGE" || fail "an update that was cut off went unnoticed ($HOW)"
  rm "$TMP/cut"
  ! git -C "$D" diff --quiet HEAD || fail "the update was not cut off ($HOW)"
  cp -p "$D/pi/install.sh" "$TMP/not-mine"
  echo mine >> "$D/pi/install.sh"
  ! web "$PAGE" || fail "a file changed by hand was lost ($HOW)"
  grep -q "changed by hand" "$TMP/out" || { cat "$TMP/out"; fail "it does not say why it stops"; }
  cp -p "$TMP/not-mine" "$D/pi/install.sh"
  touch "$D/.git/index.lock" "$TMP/git-runs"
  ! web "$PAGE" || fail "the lock of a git that runs was taken away"
  rm "$TMP/git-runs"
  web "$INSTALLER" || { cat "$TMP/out"; fail "an update that was cut off can not be finished ($HOW)"; }
  whole "$INSTALLER" "an update, $HOW"
done
# (what an installer of before left of a clone that was cut off)
rm -rf "$D"
git clone -q --no-checkout "$SRC" "$D"
mkdir "$D/app"
echo half > "$D/app/index.html"
web "$PAGE" || { cat "$TMP/out"; fail "a clone that was cut off can not be finished"; }
whole "$PAGE" "a clone that was cut off"
ok "a checkout that is cut off, the first or an update: it says so, and the next run finishes it"

git -C "$D" checkout -q -B main "$ONE"
echo mine > "$D/app/zz.js"
! web "$PAGE" || fail "a file of the owner's was lost"
grep -q "is in the way of the new version" "$TMP/out" || { cat "$TMP/out"; fail "it does not say why it stops"; }
[ "$(cat "$D/app/zz.js")" = mine ] || fail "a file of the owner's was lost"
rm "$D/app/zz.js"
web "$PAGE" || { cat "$TMP/out"; fail "an update after that"; }
whole "$PAGE" "an update"
ok "a file of the owner's in the way of the new version stops it, and stays"

! bash "$WEB" --image > /dev/null 2>&1 || fail "--image ran without root"
! bash "$WEB" --remove > /dev/null 2>&1 || fail "--remove ran without root"
ok "--image and --remove need root"

# --- the web server's file, as the run with sudo puts it in place ---------

{
  grep -E '^(say|stop)\(\)' "$WEB"
  sed -n '/^install_site() {$/,/^}$/p' "$WEB"
} > "$TMP/install_site.sh"
grep -q '^install_site()' "$TMP/install_site.sh" || fail "no install_site in dockside-web.sh"
SITES="$TMP/sites"
mkdir -p "$SITES" "$TMP/nginx" "$TMP/full"
# shellcheck disable=SC2016
printf '#!/bin/sh\nexit "${NGINX_EXIT:-0}"\n' > "$TMP/nginx/nginx"
# (a full disk: a part of the file, and an error)
# shellcheck disable=SC2016
printf '#!/bin/sh\nhead -c 9 "$1"\nexit 1\n' > "$TMP/full/cat"
chmod +x "$TMP/nginx/nginx" "$TMP/full/cat"
# site <directory of stand-ins>: install_site with a new file there
site() {
  echo "the site of before" > "$SITES/mainsail"
  chmod 640 "$SITES/mainsail"
  echo "the new site" > "${SITE_NAME:-$SITES/mainsail}.dockside"
  # shellcheck disable=SC1091,SC2030,SC2034
  (set -e; PATH="$1:$TMP/nginx:$PATH" SITE="${SITE_NAME:-$SITES/mainsail}" IMAGE=1
   . "$TMP/install_site.sh"; install_site) > "$TMP/out" 2>&1
}
stays() {
  [ "$(cat "$SITES/mainsail")" = "the site of before" ] || fail "$1: the web server's file is '$(cat "$SITES/mainsail")'"
  [ "$(ls "$SITES")" = mainsail ] || fail "$1: files left behind: $(ls "$SITES")"
  grep -q "is as it was" "$TMP/out" || { cat "$TMP/out"; fail "$1: it does not say so"; }
}
site "$TMP/bin" || { cat "$TMP/out"; fail "the web server's file was not put in place"; }
[ "$(cat "$SITES/mainsail")" = "the new site" ] && [ "$(ls "$SITES")" = mainsail ] \
  || fail "the web server's file is not the new one: $(ls "$SITES")"
[ -n "$(find "$SITES/mainsail" -perm 640)" ] || fail "the web server's file has another mode"
! site "$TMP/full" || fail "a full disk went unnoticed"
stays "a full disk"
! NGINX_EXIT=1 site "$TMP/bin" || fail "a file that the web server does not take went unnoticed"
stays "a file that the web server does not take"
ln -s "$SITES/mainsail" "$TMP/link.site"
SITE_NAME="$TMP/link.site" site "$TMP/bin" || { cat "$TMP/out"; fail "the web server's file by a link"; }
[ -L "$TMP/link.site" ] && [ "$(cat "$SITES/mainsail")" = "the new site" ] || fail "the link to the web server's file"
ok "the web server's file: the new one or the one of before, whole"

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
api() { echo "moonraker $*" >> "$LOG"; [ -z "${API_FAIL:-}" ]; }
# shellcheck disable=SC2031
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
[ ! -e "$DOCKSIDE_DIR/.git/coreone-display" ] || fail "a version was noted for a display that is not set up"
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

# A card from the image: its build has put Dockside there and has set the
# display up, and nothing has noted for which version.  The first update
# changes the display's installer, and sudo fails for it (#573)
rm -rf "$DOCKSIDE_DIR"
git clone -q "$SRC" "$DOCKSIDE_DIR"
git -C "$DOCKSIDE_DIR" checkout -q "$PAGE"
export TARGET="$INSTALLER" WEB_EXIT=0
: > "$LOG"
! (export SUDO_FAIL=1; dockside) > "$TMP/out" 2>&1 || fail "a failed installer of the display went unnoticed, on a card from the image"
grep -q "Run this again" "$TMP/out" || { cat "$TMP/out"; fail "it does not say to run it again"; }
step "a card from the image: the run after a first update that failed sets the display up" \
  "$INSTALLER" 0 "sudo $DOCKSIDE_DIR/pi/install.sh --unchecked"
step "... and the run after that one has nothing to do" "$INSTALLER" 0

# A display that can not be restarted now, by Moonraker or with sudo: that is
# said and the installation goes on.  The version is not noted as shown, so
# the run after it restarts the display
step "an older version, with the display's installer of that one" "$ONE" 0 \
  "sudo $DOCKSIDE_DIR/pi/install.sh --unchecked"
export TARGET="$PAGE" WEB_EXIT=0
: > "$LOG"
(export API_FAIL=1 SUDO_FAIL=1; dockside) > "$TMP/out" 2>&1 \
  || { cat "$TMP/out"; fail "a display that could not be restarted stopped the installation"; }
grep -q "after the next start of the Raspberry Pi" "$TMP/out" \
  || { cat "$TMP/out"; fail "it does not say when the display shows the new version"; }
ok "a display that can not be restarted now: it says so, and the installation goes on"
step "... and the run after it restarts the display" "$PAGE" 0 \
  "moonraker -X POST http://moonraker/machine/services/restart?service=dockside"

export TARGET="$ONE" WEB_EXIT=1
! (dockside) > "$TMP/out" 2>&1 || fail "a failed dockside-web.sh went unnoticed"
grep -q "Dockside could not be updated" "$TMP/out" || { cat "$TMP/out"; fail "no reason given"; }
ok "a failed dockside-web.sh stops the installation"
echo "PASSED"
