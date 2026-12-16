#!/usr/bin/env bash
# Build the STM32H503 (xBuddy extension) Klipper port in-tree from this fork.
# Everything the Klipper image is built from is committed here: the
# MACH_STM32H5 target (src/stm32/stm32h5.c and the rest of src/stm32) and the
# STM32H5 CMSIS device headers (lib/stm32h5/include).  This script copies
# nothing into the source tree and applies no patch; the one file that it
# writes there is .config.  (The Prusa puppy bootloader is needed only for the
# combined autoboot image: see build-autoboot.sh.)
# Hardware-validated on a real Core One+ enclosure.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUDDY="$(cd "$HERE/../.." && pwd)"               # fork root = the Klipper tree itself
KLIPPER_DIR="${KLIPPER_DIR:-$BUDDY}"             # build in-tree (override to build elsewhere)
# Canonical compiler, pinned to match coreone/build.sh. The fork does NOT vendor a toolchain;
# this line used to be TOOLCHAIN=$BUDDY/.dependencies/gcc-arm-none-eabi-13.3.1 (present only in the
# pfb-klipper overlay), PATH'd in by a SILENT `[ -d ] &&` — so a fork build quietly used the system
# gcc. gcc is a real build input. The published .1 H503 images are 13.3.1 but are NOT reproducible
# from current source under EITHER compiler (tag frozen since + layout drift), so nothing is
# preserved by pinning 13.3.1 here; pin 14.2.1 for consistency with build.sh and the next release
# that builds H503 artifacts. (.1's 13.3.1 provenance is recorded on its release + in CHANGES.)
WANT_GCC="${WANT_GCC:-14.2.1}"

# Build variant: 'noboot' (default) = standalone app @0x08000000 for SWD flashing;
# 'boot' = puppy-app @0x08002000 chain-loaded by the Prusa-Bootloader-Puppy, padded
# to the 122,880 B RS-485 install slot (backlog 9b).
VARIANT="${1:-noboot}"
case "$VARIANT" in
    noboot) CONFIG_SRC="$HERE/.config-h503" ;;
    boot)   CONFIG_SRC="$HERE/.config-h503-boot" ;;
    *) echo "usage: build-h5.sh [noboot|boot]"; exit 1 ;;
esac
echo "=== build variant: $VARIANT (config: $(basename "$CONFIG_SRC")) ==="

# KLIPPER_DIR has to be the root of a git checkout (the version in the image
# comes from git).  A linked worktree is one: its .git is a file.
TOP="$(git -C "$KLIPPER_DIR" rev-parse --show-toplevel 2>/dev/null || true)"
[ -n "$TOP" ] && [ "$TOP" -ef "$KLIPPER_DIR" ] \
    || { echo "KLIPPER_DIR=$KLIPPER_DIR is not the root of a git checkout"; exit 1; }
[ -f "$KLIPPER_DIR/lib/stm32h5/include/stm32h503xx.h" ] && [ -f "$KLIPPER_DIR/src/stm32/stm32h5.c" ] \
    || { echo "KLIPPER_DIR=$KLIPPER_DIR has no STM32H5 target (this fork's lib/stm32h5 and src/stm32/stm32h5.c)"; exit 1; }

cd "$KLIPPER_DIR"
# Configure + build. NB: rm -rf out -- a plain `make` does NOT regenerate the
#    command dict when only DECL_ENUMERATION/DECL_COMMAND change (stale
#    compile_time_request.o), so always start clean for this small overlay build.
cp "$CONFIG_SRC" .config
# Resolve + pin the compiler — NO silent fallback (an absent/unexpected gcc aborts loudly, because a
# different gcc yields a different but valid-looking binary). Mirrors coreone/build.sh.
CC_BIN="$(command -v arm-none-eabi-gcc || true)"
[ -n "$CC_BIN" ] || { echo "FATAL: no arm-none-eabi-gcc on PATH." >&2; exit 2; }
GOT_GCC="$("$CC_BIN" -dumpfullversion 2>/dev/null || "$CC_BIN" -dumpversion)"
if [ "$GOT_GCC" != "$WANT_GCC" ]; then
  echo "FATAL: arm-none-eabi-gcc is $GOT_GCC ($CC_BIN); this fork pins $WANT_GCC (a different gcc" >&2
  echo "       yields a different binary). Install $WANT_GCC, or set WANT_GCC=$GOT_GCC to accept a" >&2
  echo "       NON-canonical build. Refusing to guess." >&2
  exit 2
fi
echo "toolchain: arm-none-eabi-gcc $GOT_GCC  ($CC_BIN)"
rm -rf out
make olddefconfig >/dev/null
make -j"$(nproc)"
echo "=== size ==="; arm-none-eabi-size out/klipper.elf
BASE="$(arm-none-eabi-objdump -h out/klipper.elf | awk '/\.text/{print $4; exit}')"
# For swd-flash.sh (swd-image-check.py), as build.sh does it for the F427:
# where this image was linked, and which image that is said of
write_layout() {
    printf 'vectors=0x%s sha256=%s\n' "$BASE" "$(sha256sum "$1" | cut -d' ' -f1)" > "$1.layout"
}
if [ "$VARIANT" = boot ]; then
    echo "built STM32H503 (puppy): .vector_table base = 0x$BASE (expect 08002000)"
    # Post-link pad: the Prusa-Bootloader-Puppy fingerprints a FIXED 122,880 B range
    # (0x08002000..0x08020000, incl the trailing 128 B FW_DESCRIPTOR), so the shipped
    # file MUST equal the flashed slot byte-for-byte. Pad the raw app .bin with zeros
    # up to the full slot; the top 128 B stay zero (the descriptor placeholder).
    PUPPY_BIN="out/klipper-h503-puppy.bin"
    python3 - "out/klipper.bin" "$PUPPY_BIN" <<'PYEOF'
import sys, struct, hashlib
src, dst = sys.argv[1], sys.argv[2]
TOTAL = 122880            # 0x1E000 = full H503 puppy app slot (incl 128 B descriptor)
DESC  = 128               # FW_DESCRIPTOR region at the tail (== FW_DESCRIPTOR_SIZE)
FW_TYPE = 12321           # FWDescriptor::StoredType::fw (crash_dump_shared.hpp)
data = open(src, "rb").read()
# Contract self-verify (fail loud before a bad image reaches the RS-485 install):
assert len(data) <= TOTAL - DESC, \
    f"app too big: {len(data)} B > {TOTAL-DESC} B usable (128 B reserved for FW_DESCRIPTOR)"
msp, rst = struct.unpack("<II", data[:8])
assert 0x20000000 <= msp <= 0x20008000, \
    f"bad initial MSP 0x{msp:08X} — vectors not at the chained-load base?"
assert 0x08002000 <= (rst & ~1) < 0x08020000, \
    f"reset vector 0x{rst:08X} outside puppy slot — wrong FLASH_START variant (need .config-h503-boot)"
# Pad to the full slot, then write a VALID FW_DESCRIPTOR into the last 128 B so the puppy
# bootloader's unsalted-fingerprint check passes and it AUTO-CHAINLOADS (no PUPPY_START).
# Mirrors Prusa-Firmware-Buddy/utils/gen_puppies_descriptor.py exactly: fingerprint =
# sha256(app excluding the 128 B descriptor); struct = stored_type(fw), dump_offset(0),
# fingerprint[32], dump_size(0), little-endian, zero-padded to 128.
padded = bytearray(data + b"\x00" * (TOTAL - len(data)))
assert len(padded) == TOTAL
fp = hashlib.sha256(bytes(padded[:TOTAL - DESC])).digest()
desc = struct.pack("<II", FW_TYPE, 0) + fp + struct.pack("<I", 0)
padded[TOTAL - DESC:] = desc + b"\x00" * (DESC - len(desc))
# self-check: the embedded fingerprint must equal sha256 over the final image body
assert bytes(padded[TOTAL-DESC+8 : TOTAL-DESC+40]) == hashlib.sha256(bytes(padded[:TOTAL-DESC])).digest(), \
    "FW_DESCRIPTOR fingerprint self-check failed"
open(dst, "wb").write(bytes(padded))
print(f"verified+padded: {len(data)} B app, vectors@0x08002000, descriptor written "
      f"(fp {fp.hex()[:16]}…) -> {len(padded)} B slot (headroom {TOTAL-DESC-len(data)} B)")
PYEOF
    # Copy to a stable path under the overlay (out/ gets wiped by the next build).
    STABLE="$HERE/klipper-h503-puppy.bin"
    cp "$PUPPY_BIN" "$STABLE"
    write_layout "$STABLE"
    echo "puppy binary: $STABLE"
    echo "  -> hand this path to the Buddy build: -DXBUDDY_EXTENSION_BINARY_PATH=$STABLE"
else
    echo "built STM32H503: .text base = 0x$BASE (expect 08000000, no-bootloader)"
    [ "$BASE" = 08000000 ] || { echo "ERROR: .text base 0x$BASE != 0x08000000 — wrong config (need .config-h503)"; exit 1; }
    # Emit a stable, self-checked .bin for SWD flashing @0x08000000 (out/ is wiped each build).
    NOBOOT_BIN="out/klipper-h503-0x08000000.bin"
    python3 - "out/klipper.bin" "$NOBOOT_BIN" <<'PYEOF'
import sys, struct
src, dst = sys.argv[1], sys.argv[2]
data = open(src, "rb").read()
msp, rst = struct.unpack("<II", data[:8])
assert 0x20000000 <= msp <= 0x20008000, \
    f"bad initial MSP 0x{msp:08X} — vectors not at the no-bootloader base?"
assert 0x08000000 <= (rst & ~1) < 0x08020000, \
    f"reset vector 0x{rst:08X} outside the no-bootloader region — wrong FLASH_START (need .config-h503)"
open(dst, "wb").write(data)
print(f"verified: {len(data)} B app, vectors@0x08000000 (MSP 0x{msp:08X}, reset 0x{rst:08X})")
PYEOF
    # Copy to a stable path under the overlay (out/ gets wiped by the next build).
    STABLE="$HERE/klipper-h503-noboot.bin"
    cp "$NOBOOT_BIN" "$STABLE"
    write_layout "$STABLE"
    echo "noboot binary: $STABLE"
    echo "NOT yet flashed — SWD to the H503 (J9/TP2-4) + RDP check + backup first."
fi
