#!/usr/bin/env bash
# Look at an image that build.sh made, as its owner gets it: with an account
# of their own name, which MainsailOS gives to the one of the image at the
# first start.  What this writes is thrown away.
#
# Usage: sudo coreone/image/check.sh <image>
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=coreone/image/mount-image.sh
. "$HERE/mount-image.sh"
NEW=anna

[ $# = 1 ] && [ -f "$1" ] || { echo "usage: check.sh <image>" >&2; exit 1; }
[ "$(id -u)" = 0 ] || { echo "ERROR: this needs root" >&2; exit 1; }
WORK="$(mktemp -d)"
mount_image "$(realpath "$1")" "$WORK/image" --throwaway

ok()   { echo "ok   $*"; }
fail() { echo "FAIL $*" >&2; exit 1; }

cat "$MOUNT_DIR/etc/coreone-indx-release" "$MOUNT_DIR/etc/mainsailos-release"
# (the text of a release names them: they are the ones of MainsailOS)
echo "Moonraker $(in_image pi git -C /home/pi/moonraker describe --always --tags)"
echo "Mainsail $(cat "$MOUNT_DIR/home/pi/mainsail/.version")"
[ ! -e "$MOUNT_DIR/tmp/coreone" ] || fail "files of the build are left"
! chroot "$MOUNT_DIR" sudo -u pi sudo -n true 2> /dev/null \
  || fail "sudo does not ask for a password"
ok "sudo asks for a password"
[ -z "$(find "$MOUNT_DIR/etc/ssh" -name 'ssh_host_*_key')" ] \
  || fail "the image has the ssh host keys of every printer"
ok "no ssh host keys"
# Nothing of a person, of a printer or of the machine that built it
python3 "$HERE/privacy-check.py" --image-root "$MOUNT_DIR" \
  || fail "the image has what belongs to a person or to a printer"

# As Raspberry Pi Imager writes it
cat > "$MOUNT_DIR/boot/firmware/user-data" <<EOF
#cloud-config
hostname: printer
users:
- name: $NEW
  groups: users,adm,dialout,sudo,plugdev
  shell: /bin/bash
  lock_passwd: false
  passwd: "\$5\$salt\$hash"
EOF
chroot "$MOUNT_DIR" /usr/local/sbin/mainsailos-prerename
# (its services are not started in here, and it can not restart this)
chroot "$MOUNT_DIR" /usr/local/sbin/mainsailos-postrename > "$WORK/postrename.log" 2>&1 || true
[ -f "$MOUNT_DIR/var/lib/mainsailos/postrename.done" ] \
  || { cat "$WORK/postrename.log"; fail "the account was not renamed"; }
[ -d "$MOUNT_DIR/home/$NEW/klipper" ] && [ ! -e "$MOUNT_DIR/home/pi" ] \
  || fail "the home directory was not renamed"
LEFT="$(grep -rIl "/home/pi\b" "$MOUNT_DIR/home/$NEW/printer_data" \
    "$MOUNT_DIR/home/$NEW/klippy-env/bin" "$MOUNT_DIR/home/$NEW/klipper/.git/config" \
    "$MOUNT_DIR/etc/systemd/system" "$MOUNT_DIR/etc/nginx" || true)"
[ -z "$LEFT" ] || fail "these still have /home/pi in them: $LEFT"
ok "the account is renamed, with all of its paths"

K="/home/$NEW/klipper"
[ -z "$(in_image "$NEW" git -C "$K" status --porcelain)" ] || fail "the checkout is not clean"
[ "$(in_image "$NEW" git -C "$K" rev-parse --abbrev-ref HEAD)" = main ] || fail "not on main"
COMMIT="$(in_image "$NEW" git -C "$K" rev-parse HEAD)"
grep -qx "pinned_commit: $COMMIT" "$MOUNT_DIR/home/$NEW/printer_data/config/moonraker.conf" \
  || fail "Moonraker does not have Klipper pinned to $COMMIT"
grep -q " $COMMIT\$" "$MOUNT_DIR/etc/coreone-indx-release" || fail "another commit than the release"
chroot "$MOUNT_DIR" udevadm verify /etc/udev/rules.d/99-coreone-indx.rules > /dev/null \
  || fail "the udev rule"
ok "Klipper is $COMMIT, and pinned"

# Dockside for a browser: the page at the version that this Klipper names,
# and the web server serves it from the home that was renamed
DOCKSIDE="$(sed -n 's/^DOCKSIDE_COMMIT="\(.*\)"$/\1/p' "$HERE/../host/dockside-web.sh")"
[ -n "$DOCKSIDE" ] || fail "dockside-web.sh names no version"
[ -f "$MOUNT_DIR/home/$NEW/dockside/app/index.html" ] || fail "Dockside is not in the image"
[ "$(in_image "$NEW" git -C "/home/$NEW/dockside" rev-parse HEAD)" = "$DOCKSIDE" ] \
  || fail "Dockside is another version than $DOCKSIDE"
[ -z "$(in_image "$NEW" git -C "/home/$NEW/dockside" status --porcelain)" ] \
  || fail "the checkout of Dockside is not clean"
grep -q "^ *alias /home/$NEW/mainsail/../dockside/app/;" "$MOUNT_DIR/etc/nginx/sites-available/mainsail" \
  || fail "the web server does not serve Dockside from /home/$NEW"
chroot "$MOUNT_DIR" nginx -t -q || fail "the web server does not take its configuration"
ok "Dockside is $DOCKSIDE, and the web server serves it"

# Dockside on a display of the Raspberry Pi: its service is on, and finds
# its user and its files after the account got the new name
UNIT="$MOUNT_DIR/etc/systemd/system/dockside.service"
[ -f "$UNIT" ] || fail "the service of the display is not in the image"
[ -L "$MOUNT_DIR/etc/systemd/system/multi-user.target.wants/dockside.service" ] \
  || fail "the service of the display is not switched on"
grep -qx "User=$(chroot "$MOUNT_DIR" id -u "$NEW")" "$UNIT" \
  || fail "the service of the display does not run as $NEW"
for P in cage chromium wlr-randr; do
  chroot "$MOUNT_DIR" sh -c "command -v $P" > /dev/null || fail "$P is not in the image"
done
for G in video render; do
  [[ " $(chroot "$MOUNT_DIR" id -nG "$NEW") " == *" $G "* ]] \
    || fail "$NEW is not in the group $G"
done
# (what the service starts, run as systemd does: as that user, with its home)
START="$(sed -n "s/^ExecStart=\/bin\/sh -c 'exec \(.*\)'\$/\1/p" "$UNIT" | sed 's/\$\$/$/g')"
[ -n "$START" ] || fail "the service of the display starts in a way that this does not know"
[ "$(in_image "$NEW" sh -c "$START --show")" = "127.0.0.1:7125 yes 90" ] \
  || fail "the program of the display does not start for $NEW: $START"
grep -qx dockside "$MOUNT_DIR/home/$NEW/printer_data/moonraker.asvc" \
  || fail "Moonraker may not restart the display (dockside in moonraker.asvc), so an update would need sudo"
ok "Dockside comes up on a display of the Raspberry Pi, and may act on the printer"

# Filament DB: Podman and the service, which is off, has no connection, and
# which Moonraker may start and stop after the account got the new name
FDB_IMAGE="$(sed -n 's/^FILAMENT_DB_IMAGE="\(.*\)"$/\1/p' "$HERE/../host/filament-db.sh")"
[ -n "$FDB_IMAGE" ] || fail "filament-db.sh names no version"
chroot "$MOUNT_DIR" sh -c "command -v podman" > /dev/null || fail "podman is not in the image"
chroot "$MOUNT_DIR" sh -c "command -v nft" > /dev/null || fail "nft is not in the image (Podman needs it for the port)"
grep -qx "Image=$FDB_IMAGE" "$MOUNT_DIR/etc/containers/systemd/filament-db.container" \
  || fail "the service of Filament DB is not in the image, or for another version than $FDB_IMAGE"
[ "$(stat -c '%u %a' "$MOUNT_DIR/etc/filament-db")" = "$(chroot "$MOUNT_DIR" id -u "$NEW") 700" ] \
  || fail "/etc/filament-db is not $NEW's alone"
[ -z "$(ls -A "$MOUNT_DIR/etc/filament-db")" ] || fail "Filament DB is switched on, or has a connection"
grep -qx filament-db "$MOUNT_DIR/home/$NEW/printer_data/moonraker.asvc" \
  || fail "Moonraker may not start and stop Filament DB"
# (and what Moonraker allows of itself is still allowed)
while read -r SVC; do
  [ -z "$SVC" ] || grep -qx "$SVC" "$MOUNT_DIR/home/$NEW/printer_data/moonraker.asvc" \
    || fail "Moonraker's own $SVC is not in moonraker.asvc any more"
done < "$MOUNT_DIR/home/$NEW/moonraker/moonraker/assets/default_allowed_services"
# (the service as systemd makes it at the start, out of that file)
chroot "$MOUNT_DIR" /usr/lib/systemd/system-generators/podman-system-generator --dryrun \
    > "$WORK/quadlet.txt" 2>&1 || { cat "$WORK/quadlet.txt"; fail "Podman does not take the service"; }
grep -q -- "127.0.0.1:3456:3000" "$WORK/quadlet.txt" && grep -q "ConditionPathExists=/etc/filament-db/on" "$WORK/quadlet.txt" \
  || { cat "$WORK/quadlet.txt"; fail "the service of Filament DB is not made as it should be"; }
ok "Filament DB $FDB_IMAGE is there, off, and answers on the Raspberry Pi only"
# The bridge to Moonraker: on, as the renamed account, and what it starts is there
BUNIT="$MOUNT_DIR/etc/systemd/system/filament-db-bridge.service"
[ -f "$BUNIT" ] || fail "the bridge of Filament DB is not in the image"
[ -L "$MOUNT_DIR/etc/systemd/system/multi-user.target.wants/filament-db-bridge.service" ] \
  || fail "the bridge of Filament DB is not switched on"
grep -qx "User=$(chroot "$MOUNT_DIR" id -u "$NEW")" "$BUNIT" \
  || fail "the bridge of Filament DB does not run as $NEW"
BSTART="$(sed -n "s/^ExecStart=\/bin\/sh -c 'exec \(.*\)'\$/\1/p" "$BUNIT" | sed 's/\$\$/$/g')"
[ -n "$BSTART" ] || fail "the bridge of Filament DB starts in a way that this does not know"
in_image "$NEW" sh -c "$BSTART --help" > /dev/null \
  || fail "the bridge of Filament DB does not start for $NEW: $BSTART"
ok "the bridge of Filament DB to Moonraker runs as $NEW"

# The compiler for the printer's firmware is in MainsailOS
in_image "$NEW" bash -c "cd ~/klipper && coreone/build.sh indx" > "$WORK/build.log" 2>&1 \
  || { tail -n 20 "$WORK/build.log"; fail "the firmware can not be built"; }
ok "the firmware can be built: $(tail -n 1 "$WORK/build.log")"
# klippy with the printer.cfg as it is there, in batch mode (no printer)
in_image "$NEW" bash -c 'cd /tmp && printf "INDX_HEAD_STATUS\nG28 X Y\n" > t.gcode \
    && ~/klippy-env/bin/python ~/klipper/klippy/klippy.py ~/printer_data/config/printer.cfg \
       -i t.gcode -o serial -d ~/klipper/out/klipper.dict -l klippy.log' \
  || { tail -n 30 "$MOUNT_DIR/tmp/klippy.log"; fail "klippy does not take the printer.cfg"; }
ok "klippy takes the printer.cfg"
in_image "$NEW" bash -c 'cd /tmp && ~/klippy-env/bin/python \
    ~/klipper/coreone/test/indx/printer_config_test.py --dict ~/klipper/out/klipper.dict'
echo "PASSED"
