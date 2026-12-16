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

unmount_image() {
  [ -z "$MOUNT_DIR" ] || ! mountpoint -q "$MOUNT_DIR" || umount --recursive "$MOUNT_DIR"
  [ -z "$MOUNT_DIR" ] || ! mountpoint -q "$MOUNT_DIR.parts" || umount --recursive "$MOUNT_DIR.parts"
  [ -z "$MOUNT_LOOP" ] || losetup --detach "$MOUNT_LOOP"
  MOUNT_DIR="" MOUNT_LOOP=""
}

# in_image <user> <command ...>
in_image() {
  local NAME="$1"
  shift
  chroot "$MOUNT_DIR" sudo -u "$NAME" -H env LC_ALL=C.UTF-8 "$@"
}
