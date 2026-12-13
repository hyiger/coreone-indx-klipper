#!/usr/bin/env python3
# swd-image-check.py — refuse an image that does not belong at the address
# swd-flash.sh is about to write it to.  Reads the file only.
#
#   swd-image-check.py <f427|h503> <image.bin> <write address> <vector offset>
#                      [known]
#
# "known": the image was verified by its SHA-256 (Prusa's stock dumps), so
# only its vectors are looked at, not where it was linked.
#
# exit 0 = the image fits that address; anything else = do not flash.
#
# Why: every F427 layout has a valid stack pointer in its first word, so
# that word says nothing about where an image was linked.  A Klipper app
# linked for Katapult (vectors at 0x08008000) written at 0x08000000 would
# replace the bootloader with code whose vectors point elsewhere.
#
# What is checked for the F427:
#  - the stack pointer is RAM, and every system vector (reset, faults,
#    SVCall, PendSV, SysTick) points into the image as it will sit in flash;
#  - where the image was linked.  From "<image>.layout" if build.sh wrote
#    one (it has the address of the vector table from the ELF and the
#    SHA-256 of the image); else from the image itself: Klipper sets
#    SCB->VTOR to its vector table, so the image holds its own base as a
#    word, and not that of another layout.  An image that names another
#    layout's base is refused; one that names none is refused unless
#    SWD_ALLOW_UNVERIFIED=1 says that the operator knows what it is.
import hashlib, os, struct, sys

F427_BASES = {0x08000000: "no bootloader (0x08000000)",
              0x08008000: "Katapult (0x08008000)",
              0x08020200: "behind Prusa's bootloader (0x08020200)"}
RAM = {'f427': ((0x20000000, 0x20030000), (0x10000000, 0x10010000)),
       'h503': ((0x20000000, 0x20008000),)}

def refuse(msg):
    sys.exit("SAFETY ABORT: " + msg + " Refusing to flash.")

def main():
    target, img = sys.argv[1], sys.argv[2]
    addr, voff = int(sys.argv[3], 0), int(sys.argv[4], 0)
    data = open(img, 'rb').read()
    if len(data) < voff + 64:
        refuse("%s is too small for an image at 0x%08X." % (img, addr))
    msp = struct.unpack_from('<I', data, voff)[0]
    if not any(lo <= msp <= hi for lo, hi in RAM[target]):
        refuse("%s: the stack word at +%d is 0x%08X, which is not RAM - this"
               " is no vector table for 0x%08X." % (img, voff, msp, addr))
    if target != 'f427':
        return
    vectors_at, end = addr + voff, addr + len(data)
    vectors = struct.unpack_from('<15I', data, voff + 4)
    if not vectors[0]:
        refuse("%s has no reset vector." % (img,))
    for number, vector in enumerate(vectors, 1):
        if vector and not vectors_at <= (vector & ~1) < end:
            refuse("%s: vector %d is 0x%08X, outside of 0x%08X..0x%08X where"
                   " this image would sit - it was linked for another"
                   " address." % (img, number, vector, vectors_at, end))
    if sys.argv[5:] == ["known"]:
        return
    # Where it was linked
    sidecar = img + ".layout"
    if os.path.exists(sidecar):
        fields = dict(part.split("=", 1)
                      for part in open(sidecar).read().split())
        if fields.get("sha256") != hashlib.sha256(data).hexdigest():
            refuse("%s does not describe %s (another SHA-256)."
                   % (sidecar, img))
        linked = int(fields.get("vectors", "0"), 0)
        if linked != vectors_at:
            refuse("%s was linked with its vectors at 0x%08X, and this write"
                   " puts them at 0x%08X." % (img, linked, vectors_at))
        return
    words = set(struct.unpack_from('<%dI' % ((len(data) - voff) // 4,),
                                   data, voff))
    named = sorted(base for base in F427_BASES if base in words)
    if named == [vectors_at]:
        return
    others = [base for base in named if base != vectors_at]
    if others and vectors_at not in named:
        refuse("%s looks like an image for %s, and this write is for vectors"
               " at 0x%08X." % (img, F427_BASES[others[0]], vectors_at))
    if os.environ.get("SWD_ALLOW_UNVERIFIED") == "1":
        sys.stderr.write("WARNING: where %s was linked could not be told"
                         " (SWD_ALLOW_UNVERIFIED=1: flashing anyway)\n"
                         % (img,))
        return
    refuse("where %s was linked can not be told from it, and there is no"
           " %s. Build it with build.sh, or set SWD_ALLOW_UNVERIFIED=1 if"
           " you know that it belongs at 0x%08X." % (img, sidecar, addr))

if __name__ == "__main__":
    main()
