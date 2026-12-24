#!/usr/bin/env python3
# The firmware of the "puppies" in a firmware file of Prusa's
#
#   bbf-puppies.py firmware.bbf                 list them
#   bbf-puppies.py firmware.bbf -x DIR          write them to DIR
#   bbf-puppies.py firmware.bbf -c SALT:FINGERPRINT [-c ...]
#                                               which of them a device has
#
# A .bbf for a Core One with INDX carries the firmware of the extension
# board, of the INDX head and of the tool offset sensor: a tar archive
# of resources (TLV 9) with /puppies/fw-*.bin.  The printer firmware
# installs them, and from then on has a device show that it runs the
# same file: the SHA-256 of a salt and the firmware.
#
# klippy logs that fingerprint with its salt when it starts the board
# and the head ("fingerprint of the firmware of the board ... for salt
# ..."), and -c tells which file of a .bbf it belongs to - and with
# that which firmware file of Prusa's a printer was on.  The file of
# the tool offset sensor out of the same .bbf is what [stock_extension]
# needs as tool_offset_sensor_firmware.
#
# (A program of its own: coreone/install.sh runs it without the files that
# are next to it here.)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, hashlib, io, os, struct, sys, tarfile, tempfile

HEADER_SIZE = 64 + 512
FIRMWARE_SIZE_OFFSET = 64 + 32
TLV_RESOURCES_TARBALL = 9

def read_puppies(path):
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < HEADER_SIZE:
        raise ValueError("%s is too short for a .bbf" % (path,))
    pos = HEADER_SIZE + struct.unpack_from("<I", data, FIRMWARE_SIZE_OFFSET)[0]
    puppies = {}
    while pos + 5 <= len(data):
        kind, size = data[pos], struct.unpack_from("<I", data, pos + 1)[0]
        entry = data[pos + 5:pos + 5 + size]
        pos += 5 + size
        if kind != TLV_RESOURCES_TARBALL:
            continue
        if len(entry) < size:
            raise ValueError("%s is cut short" % (path,))
        with tarfile.open(fileobj=io.BytesIO(entry)) as tar:
            for member in tar.getmembers():
                if member.isfile() and "/puppies/" in "/" + member.name:
                    name = os.path.basename(member.name)
                    puppies[name] = tar.extractfile(member).read()
    return puppies

# The salt as klippy logs it: the four bytes that it sent.  The device
# hashes them as a number of its own, low byte first.
def fingerprint(salt, firmware):
    return hashlib.sha256(salt[::-1] + firmware).digest()

# (as klippy logs them: 4 bytes and a SHA-256)
def salt_and_fingerprint(text):
    try:
        salt, want = [bytes.fromhex(part) for part in text.split(":")]
    except ValueError:
        salt = want = b""
    if len(salt) != 4 or len(want) != 32:
        raise argparse.ArgumentTypeError(
            "%r is not SALT:FINGERPRINT, 8 and 64 hex digits" % (text,))
    return salt, want

# Whole or not at all, as firmware_image.py writes: what is there is taken
# for the firmware of a sensor
def write_file(path, data):
    path = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path),
                               prefix=".%s." % (os.path.basename(path),))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise

def main():
    parser = argparse.ArgumentParser(
        description="The firmware of the puppies in a .bbf of Prusa's")
    parser.add_argument("bbf")
    parser.add_argument("-x", "--extract", metavar="DIR",
                        help="write the files to this directory")
    parser.add_argument("-c", "--check", metavar="SALT:FINGERPRINT",
                        action="append", default=[],
                        type=salt_and_fingerprint,
                        help="a fingerprint from klippy's log (hex)")
    args = parser.parse_args()
    puppies = read_puppies(args.bbf)
    if not puppies:
        sys.exit("%s has no /puppies in a resources archive" % (args.bbf,))
    for name in sorted(puppies):
        firmware = puppies[name]
        print("%-32s %7d bytes  sha256 %s" % (
            name, len(firmware), hashlib.sha256(firmware).hexdigest()))
        if args.extract:
            os.makedirs(args.extract, exist_ok=True)
            write_file(os.path.join(args.extract, name), firmware)
    failed = False
    for salt, want in args.check:
        names = [name for name in sorted(puppies)
                 if fingerprint(salt, puppies[name]) == want]
        print("salt %s: %s" % (salt.hex(), ", ".join(names) if names
                               else "none of the files of this .bbf"))
        failed = failed or not names
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
