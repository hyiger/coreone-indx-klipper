#!/usr/bin/env bash
# swd_flash_test.sh — what swd-flash.sh refuses before it touches a probe, with
# a stand-in for openocd (no hardware; Linux, as the script itself).
#
#   coreone/test/swd_flash_test.sh
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
# A stand-in for the ST build of OpenOCD: it notes how it was called, and
# answers a read of FLASH_OPTSR_CUR with $FAKE_OPTSR (nothing if that is empty)
cat > "$T/bin/openocd" <<'FAKE'
#!/usr/bin/env bash
if [ "${1:-}" = "--version" ]; then echo "Open On-Chip Debugger (STMicroelectronics)"; exit 0; fi
echo "$*" >> "$OPENOCD_LOG"
case "$*" in *"mdw 0x40022050"*) [ -n "${FAKE_OPTSR:-}" ] && echo "0x40022050: $FAKE_OPTSR" ;; esac
exit 0
FAKE
chmod +x "$T/bin/openocd"
export PATH="$T/bin:$PATH" OPENOCD_LOG="$T/openocd.log" STLINK_SERIAL=TESTPROBE

# An image as Klipper links one: a stack pointer, system vectors that point into
# it, and its own base as a word (SCB->VTOR).  "none": no such word.
image() {  # image <file> <linked at> <names base: own|none|0x...> [descriptor bytes]
  python3 - "$@" <<'PY'
import struct, sys
path, linked, names = sys.argv[1], int(sys.argv[2], 0), sys.argv[3]
pad = int(sys.argv[4]) if len(sys.argv) > 4 else 0
size = 0x9000
body = bytearray(size)
struct.pack_into('<I', body, 0, 0x20020000)
for i in range(1, 16):
    struct.pack_into('<I', body, 4 * i, (linked + 0x8000 + 16 * i) | 1)
if names != "none":
    struct.pack_into('<I', body, 0x400, linked if names == "own" else int(names, 0))
open(path, 'wb').write(bytes(pad) + bytes(body))
PY
}

fails=0
check() {  # check <what> <want: flashed|refused> <command...>
  local what="$1" want="$2"; shift 2
  : > "$OPENOCD_LOG"
  "$@" > "$T/out" 2>&1; local rc=$?
  local got=refused; grep -qE "program |write_image" "$OPENOCD_LOG" && got=flashed
  if [ "$got" != "$want" ] || { [ "$want" = flashed ] && [ $rc -ne 0 ]; } \
     || { [ "$want" = refused ] && [ $rc -eq 0 ]; }; then
    echo "FAIL $what: wanted $want, got $got (exit $rc)"; sed 's/^/    /' "$T/out" | tail -4
    fails=$((fails + 1))
  else
    echo "ok   $what"
  fi
}

image "$T/noboot.bin"   0x08000000 own
image "$T/katapult.bin" 0x08008000 own
image "$T/coexist.bin"  0x08020200 own 512
image "$T/plain.bin"    0x08000000 none
image "$T/odd.bin"      0x08008000 0x08000000

# #24: an image goes only where it was linked for
check "a no-boot image at 0x08000000"              flashed "$HERE/swd-flash.sh" f427 "$T/noboot.bin"
check "a Katapult app at 0x08000000"               refused "$HERE/swd-flash.sh" f427 "$T/katapult.bin"
check "a Katapult app behind Katapult"             flashed "$HERE/swd-flash.sh" f427-katapult "$T/katapult.bin"
check "a no-boot image behind Katapult"            refused "$HERE/swd-flash.sh" f427-katapult "$T/noboot.bin"
check "a coexist image behind Prusa's bootloader"  flashed "$HERE/swd-flash.sh" f427-coexist "$T/coexist.bin"
check "a no-boot image behind Prusa's bootloader"  refused "$HERE/swd-flash.sh" f427-coexist "$T/noboot.bin"
check "a coexist image at 0x08000000"              refused "$HERE/swd-flash.sh" f427 "$T/coexist.bin"
# (its vectors fit 0x08008000, but it names the base of another layout)
check "an image that names another layout's base"  refused "$HERE/swd-flash.sh" f427-katapult "$T/odd.bin"
check "an image that names no base"                refused "$HERE/swd-flash.sh" f427 "$T/plain.bin"
check "... with SWD_ALLOW_UNVERIFIED=1"            flashed env SWD_ALLOW_UNVERIFIED=1 "$HERE/swd-flash.sh" f427 "$T/plain.bin"
# What build.sh says of an image counts for more than what the image says
sum() { sha256sum "$1" | cut -d' ' -f1; }
echo "vectors=0x08000000 sha256=$(sum "$T/plain.bin")" > "$T/plain.bin.layout"
check "an image with a matching .layout"           flashed "$HERE/swd-flash.sh" f427 "$T/plain.bin"
echo "vectors=0x08008000 sha256=$(sum "$T/plain.bin")" > "$T/plain.bin.layout"
check "a .layout for another address"              refused "$HERE/swd-flash.sh" f427 "$T/plain.bin"
echo "vectors=0x08000000 sha256=$(sum "$T/noboot.bin")" > "$T/plain.bin.layout"
check "a .layout of another image"                 refused "$HERE/swd-flash.sh" f427 "$T/plain.bin"
rm "$T/plain.bin.layout"
# flash-noboot.sh writes to the same place
check "flash-noboot.sh, a no-boot image"           flashed "$HERE/flash-noboot.sh" "$T/noboot.bin"
check "flash-noboot.sh, a Katapult app"            refused "$HERE/flash-noboot.sh" "$T/katapult.bin"
printf 'not an image' > "$T/short.bin"
check "a file that is no image"                    refused "$HERE/swd-flash.sh" f427 "$T/short.bin"

# #25: the H503 is written only in the Open product state, whoever calls
# (its image is told by where it was linked as well: the app behind the puppy
# bootloader does not get as far as that state, see swd_image_check_test.py)
h503_image() {  # h503_image <file> <linked at>
  python3 - "$@" <<'PY'
import struct, sys
linked = int(sys.argv[2], 0)
body = bytearray(0x4000); struct.pack_into('<II', body, 0, 0x20008000, linked | 0x201)
struct.pack_into('<I', body, 0x400, linked)
open(sys.argv[1], 'wb').write(bytes(body))
PY
}
h503_image "$T/h503.bin"  0x08000000
h503_image "$T/puppy.bin" 0x08002000
check "the H503's app at the place of its bootloader" refused env FAKE_OPTSR=0000ed00 "$HERE/swd-flash.sh" h503 "$T/puppy.bin"
check "the H503, product state unreadable"         refused env FAKE_OPTSR= "$HERE/swd-flash.sh" h503 "$T/h503.bin"
check "the H503, product state not Open"           refused env FAKE_OPTSR=0000b400 "$HERE/swd-flash.sh" h503 "$T/h503.bin"
check "the H503, product state Open"               flashed env FAKE_OPTSR=0000ed00 "$HERE/swd-flash.sh" h503 "$T/h503.bin"
# ... and the state is read with the probe that writes, before the write
if ! awk '/mdw 0x40022050/{seen=1} /program /{exit !seen}' "$OPENOCD_LOG" \
   || grep -v "adapter serial TESTPROBE" "$OPENOCD_LOG" | grep -q .; then
  echo "FAIL the order or the probe of the H503 calls:"; sed 's/^/    /' "$OPENOCD_LOG"; fails=$((fails + 1))
else
  echo "ok   the H503's state is read first, with the same probe"
fi

[ $fails -eq 0 ] && { echo "PASSED"; exit 0; }
echo "FAILED ($fails)"; exit 1
