#!/usr/bin/env bash
# Make the SD card image of a Core One with INDX out of one of MainsailOS:
# the same, after coreone/install.sh was run in it.
#
# Usage: sudo coreone/image/build.sh <image> <version>
#
#   <image>    a MainsailOS image for the Raspberry Pi (arm64), unpacked.
#              It is changed
#   <version>  the tag of a release, or "main" for the commit that is
#              checked out here
#
# It needs a machine with an arm64 processor, as it runs what is in the
# image (GitHub has them: .github/workflows/coreone-image.yaml).  Nothing is
# started in it, and nothing of this machine gets into the image.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
REPO_URL="https://github.com/hyiger/coreone-indx-klipper.git"
# shellcheck source=coreone/image/mount-image.sh
. "$HERE/mount-image.sh"

[ $# = 2 ] && [ -f "$1" ] || { echo "usage: build.sh <image> <version>" >&2; exit 1; }
[ "$(id -u)" = 0 ] || { echo "ERROR: this needs root" >&2; exit 1; }
IMAGE="$(realpath "$1")"
VERSION="$2"
# (the checkout belongs to another user than root)
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="*"
# (before the image is changed)
COMMIT="$(git -C "$REPO" rev-parse -q --verify \
    "$(if [ "$VERSION" = main ]; then echo HEAD; else echo "refs/tags/$VERSION"; fi)^{commit}")" \
  || { echo "ERROR: there is no release $VERSION here" >&2; exit 1; }

echo "=== a GB and a half more for the root partition"
truncate -s +1536M "$IMAGE"
echo ", +" | sfdisk -q --no-reread -N 2 "$IMAGE"
LOOP="$(losetup --find --show --partscan "$IMAGE")"
udevadm settle
e2fsck -fp "${LOOP}p2" || [ $? -le 1 ]
resize2fs "${LOOP}p2"
losetup --detach "$LOOP"

WORK="$(mktemp -d)"
mount_image "$IMAGE" "$WORK/image"

echo "=== coreone/install.sh in the image"
# (the commits by a file: the one that is checked out need not be on GitHub
# yet)
mkdir "$MOUNT_DIR/tmp/coreone"
git -C "$REPO" update-ref refs/coreone-image/heads/main "$COMMIT"
git init -q --bare "$WORK/repo.git"
git -C "$REPO" push -q "$WORK/repo.git" refs/coreone-image/heads/main:refs/heads/main
[ "$VERSION" = main ] \
  || git -C "$REPO" push -q "$WORK/repo.git" "refs/tags/$VERSION:refs/tags/$VERSION"
git -C "$REPO" update-ref -d refs/coreone-image/heads/main
git -C "$WORK/repo.git" bundle create -q "$MOUNT_DIR/tmp/coreone/repo.bundle" --all
cp "$REPO/coreone/install.sh" "$MOUNT_DIR/tmp/coreone/"
# (with the rule there the script needs no sudo, which asks for a password
# in this image as on the printer)
install -m 644 "$REPO/coreone/host/99-coreone-indx.rules" "$MOUNT_DIR/etc/udev/rules.d/"
# (names are looked up as on this machine)
RESOLV="$MOUNT_DIR/etc/resolv.conf"
cp /etc/resolv.conf "$MOUNT_DIR/run/resolv.conf.build"
if [ -L "$RESOLV" ]; then
  mkdir -p "$MOUNT_DIR$(dirname "$(readlink -m "/etc/$(readlink "$RESOLV")" | sed 's|^/var/run|/run|')")"
  # (a link into /run, which is not in the image)
  chroot "$MOUNT_DIR" cp /run/resolv.conf.build /etc/resolv.conf
else
  [ -e "$RESOLV" ] || touch "$RESOLV"
  mount --bind "$MOUNT_DIR/run/resolv.conf.build" "$RESOLV"
fi
in_image pi env COREONE_REPO_URL=/tmp/coreone/repo.bundle PIP_NO_CACHE_DIR=1 \
    bash /tmp/coreone/install.sh --image --version "$VERSION"
in_image pi git -C /home/pi/klipper remote set-url origin "$REPO_URL"
echo "=== Dockside, for a browser in the home network"
cp "$REPO/coreone/host/dockside-web.sh" "$MOUNT_DIR/tmp/coreone/"
chroot "$MOUNT_DIR" env LC_ALL=C.UTF-8 bash /tmp/coreone/dockside-web.sh --user pi --image
echo "=== Dockside on a display of the Raspberry Pi itself"
# (Dockside's own installer: a browser and what shows it, and a service that
# is skipped as long as no display is connected.  It may act on the
# printer, as the page in a browser may)
chroot "$MOUNT_DIR" env LC_ALL=C.UTF-8 bash /home/pi/dockside/pi/install.sh \
    --user pi --image --control
echo "=== Filament DB, off until its owner switches it on"
# (Podman and the service; the container comes at the first start)
cp "$REPO/coreone/host/filament-db.sh" "$MOUNT_DIR/tmp/coreone/"
chroot "$MOUNT_DIR" env LC_ALL=C.UTF-8 bash /tmp/coreone/filament-db.sh install --user pi --image
df -h "$MOUNT_DIR"
# (git wrote who made the checkouts into their logs: the account at the
# name of this machine)
in_image pi bash -c 'rm -rf ~/klipper/.git/logs ~/dockside/.git/logs'
in_image pi bash -c 'rm -f ~/printer_data/config/printer-before-indx-*.cfg'
echo "coreone-indx-klipper $VERSION $(git -C "$REPO" rev-parse HEAD)" \
    > "$MOUNT_DIR/etc/coreone-indx-release"

sync
# (what was deleted is zeros after this, and takes no space when packed)
fstrim "$MOUNT_DIR" || true
unmount_image
rm -rf "$WORK"
echo "OK -> $IMAGE"
