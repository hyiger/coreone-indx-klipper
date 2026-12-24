#!/usr/bin/env bash
# Build what a release of this repository has for the printer: the firmware of
# the xBuddy of a Core One with INDX, as a .bbf for the USB stick, and its
# checksum.  The extension board, the head and the tool offset sensor keep the
# firmware of Prusa, there is nothing to build for them.
#
# Usage: ./build-release.sh [directory]     (default: out/release)
#
# The version that the firmware reports, and the name of the file, are what
# "git describe" says of the commit: the name of the tag for a release.  GitHub
# runs this for a tag (.github/workflows/coreone-release.yaml) in a container
# with the compiler that build.sh pins.  Another machine with that compiler
# makes the same program.  Its file can differ in the text that names the
# compiler and the binutils (Debian numbers their packages for each
# architecture), and so in the checksum: coreone/tools/fwdict.py shows it.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${1:-$HERE/out/release}"

cd "$HERE/.."
# (a change that is not committed would be in the file and in no commit, and
# puts the time and the name of the machine into the version)
[ -z "$(git status --porcelain --untracked-files=no)" ] \
  || { echo "ERROR: there are changes that are not committed" >&2; exit 1; }
VERSION="$(git describe --always --tags)"

"$HERE/build.sh" indx
"$HERE/pack-bbf.sh" "$HERE/out/klipper-indx.bin"

mkdir -p "$DEST"
DEST="$(cd "$DEST" && pwd)"
NAME="coreone-indx-klipper-$VERSION.bbf"
cp "$HERE/out/klipper-indx.bbf" "$DEST/$NAME.new"
mv "$DEST/$NAME.new" "$DEST/$NAME"
(cd "$DEST" && sha256sum "$NAME" > "$NAME.sha256" && cat "$NAME.sha256")
echo "OK -> $DEST/$NAME"
