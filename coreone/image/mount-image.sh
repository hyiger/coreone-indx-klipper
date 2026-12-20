# The image of an SD card as a directory, for build.sh and check.sh (to be
# sourced; needs root, and a machine of the image's own architecture)

MOUNT_DIR="" MOUNT_LOOP=""

# mount_image <image> <directory> [--throwaway]
# Boot and root partition of a Raspberry Pi image, with what a chroot needs.
# With --throwaway what is written goes to memory and not into the image.
mount_image() {
  local IMAGE="$1" RO="" LOW
  MOUNT_DIR="$2"
  mkdir -p "$MOUNT_DIR"
  trap unmount_image EXIT
  [ "${3:-}" != --throwaway ] || RO=--read-only
  MOUNT_LOOP="$(losetup --find --show --partscan $RO "$IMAGE")"
  udevadm settle
  if [ -n "$RO" ]; then
    LOW="$MOUNT_DIR.parts"
    mkdir -p "$LOW"
    mount -t tmpfs tmpfs "$LOW"
    mkdir "$LOW/root" "$LOW/boot" "$LOW/new" "$LOW/work"
    mount -o ro,noload "${MOUNT_LOOP}p2" "$LOW/root"
    mount -o ro "${MOUNT_LOOP}p1" "$LOW/boot"
    mount -t overlay overlay "$MOUNT_DIR" \
        -o "lowerdir=$LOW/root,upperdir=$LOW/new,workdir=$LOW/work"
    # (a FAT can not be the lower one of an overlay: a copy)
    mount -t tmpfs tmpfs "$MOUNT_DIR/boot/firmware"
    cp -r "$LOW/boot/." "$MOUNT_DIR/boot/firmware/"
  else
    mount "${MOUNT_LOOP}p2" "$MOUNT_DIR"
    mount "${MOUNT_LOOP}p1" "$MOUNT_DIR/boot/firmware"
  fi
  mount -t proc proc "$MOUNT_DIR/proc"
  mount -t sysfs -o ro sysfs "$MOUNT_DIR/sys"
  mount --bind /dev "$MOUNT_DIR/dev"
  mount --bind /dev/pts "$MOUNT_DIR/dev/pts"
  mount -t tmpfs tmpfs "$MOUNT_DIR/run"
  mount -t tmpfs tmpfs "$MOUNT_DIR/tmp"
  chmod 1777 "$MOUNT_DIR/tmp"
}

# unmount_tree <directory> [--lazy]
# A program that has just ended in the chroot keeps the directory busy for
# a moment: a check that had passed every point failed here with "target is
# busy" (2026-12-20).  So it is tried for ten seconds.  After that it says
# what holds the directory, and fails - or, with --lazy (nothing was written
# into the image), lets the kernel unmount it when it is free.
unmount_tree() {
  local DIR="$1" TRY
  mountpoint -q "$DIR" || return 0
  for TRY in 1 2 3 4 5 6 7 8 9 10; do
    umount --recursive "$DIR" 2> /dev/null && return 0
    sleep 1
  done
  echo "umount: $DIR is still busy after ten seconds. What holds it:" >&2
  { command -v fuser > /dev/null && fuser -vm "$DIR"; } >&2 || true
  if [ "${2:-}" = --lazy ]; then
    umount --recursive --lazy "$DIR"
  else
    umount --recursive "$DIR"
  fi
}

unmount_image() {
  local LAZY=""
  # (a throwaway mount: what was written is in memory, not in the image)
  [ -z "$MOUNT_DIR" ] || ! mountpoint -q "$MOUNT_DIR.parts" || LAZY=--lazy
  [ -z "$MOUNT_DIR" ] || unmount_tree "$MOUNT_DIR" $LAZY
  [ -z "$MOUNT_DIR" ] || unmount_tree "$MOUNT_DIR.parts" $LAZY
  [ -z "$MOUNT_LOOP" ] || losetup --detach "$MOUNT_LOOP"
  MOUNT_DIR="" MOUNT_LOOP=""
}

# in_image <user> <command ...>
in_image() {
  local NAME="$1"
  shift
  chroot "$MOUNT_DIR" sudo -u "$NAME" -H env LC_ALL=C.UTF-8 "$@"
}
