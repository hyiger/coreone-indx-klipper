#!/usr/bin/env python3
# Verify a Core One Klipper BBF is contract-valid + Prusa-bootloader-installable.
# Catches silent breakage (wrong vector base, an image that was cut short, stale
# SHA, wrong printer type) before you waste a flash cycle. Run standalone or via
# pack-bbf.sh's self-verify gate.
#
# What is in a BBF, and what is checked of it: firmware_image.py.
import sys
import firmware_image

def main(path, want_pver=None):
    with open(path, 'rb') as f:
        data = f.read()
    try:
        bbf = firmware_image.BBF(data)
    except ValueError as e:
        print(e); return 1
    checks = bbf.checks()
    if want_pver is not None:
        checks.append(("printer_version == %d" % want_pver,
                       bbf.printer_version == want_pver))
    bad = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {n}")
    if bad:
        print("BBF INVALID ->", ", ".join(bad)); return 1
    signed = set(bbf.signature) != {0}
    print(f"BBF OK: COREONE v{bbf.printer_version}.{bbf.printer_subversion}, "
          f"firmware {bbf.fw_len} B @0x08020200, "
          f"{'SIGNED' if signed else 'unsigned (dev, bootloader-accepted)'}, "
          f"sha256(hdr+fw)={bbf.sha.hex()[:16]}…")
    return 0

if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        print("usage: verify-bbf.py <file.bbf> [printer version]"); sys.exit(2)
    sys.exit(main(sys.argv[1], *[int(v) for v in sys.argv[2:]]))
