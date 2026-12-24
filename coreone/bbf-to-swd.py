#!/usr/bin/env python3
# Convert a Core One Klipper BBF -> the raw [descriptor][firmware] flash image to
# SWD-write at 0x08020000 (Strategy B, all-SWD bootloader coexist).
#
# A BBF stores:   [64B sig][32B SHA][480B header][firmware]
# The IN-FLASH layout @0x08020000 is simply the BBF MINUS the 64B signature:
#   [32B SHA][480B header] = 512B descriptor, then firmware @0x08020200.
# (Verified 2026-06-12 by reading back what the bootloader itself wrote: the SHA is
# at descriptor offset 0x000, the header at 0x020 -- NOT header-then-SHA, which was a
# wrong guess in the original reverse-engineering and got the first SWD flash rejected
# with #31608.) The signature is NOT flashed (unsigned accepted via the appendix/PA13).
#
# What is checked of the BBF first: firmware_image.py, as in verify-bbf.py.
# The output is written whole or not at all, and never over the BBF.
import os, struct, sys
import firmware_image

def main(bbf_path, out_path):
    with open(bbf_path, 'rb') as f:
        data = f.read()
    if os.path.exists(out_path) and os.path.samefile(bbf_path, out_path):
        print(f"{out_path} is the BBF as well: the image needs a file of"
              " its own")
        return 1
    try:
        bbf = firmware_image.BBF(data)
    except ValueError as e:
        print(e); return 1
    # in-flash order: SHA THEN header = 512B (= BBF minus sig)
    descriptor = bbf.sha + bbf.header
    # [512B descriptor][firmware] @0x08020000
    image = descriptor + bbf.firmware

    checks = [("descriptor is 512 B", len(descriptor) == 512)]
    checks += bbf.checks()
    checks.append(("flash desc SHA @0x000 correct",
                   image[0:32] == bbf.sha_calc))
    for n, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {n}")
    if not all(ok for _, ok in checks):
        print("REFUSING to emit a bad flash image"); return 1
    firmware_image.write_file(out_path, image)
    msp, rst = struct.unpack('<II', bbf.firmware[:8])
    print(f"OK -> {out_path}")
    print(f"  {len(image)} B = 512B descriptor + {bbf.fw_len}B firmware, write to 0x08020000")
    print(f"  vectors MSP=0x{msp:08X} reset=0x{rst:08X}  sha256(hdr+fw)={bbf.sha.hex()[:16]}…")
    return 0

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: bbf-to-swd.py <in.bbf> <out-flash-image.bin>"); sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2]))
