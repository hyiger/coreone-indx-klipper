# What a firmware image and a .bbf of a Core One have to be, for the tools
# that take one: swd-image-check.py (swd-flash.sh and flash-noboot.sh ask
# it), pack-bbf.sh, verify-bbf.py and bbf-to-swd.py.
#
#   python3 firmware_image.py <image.bin>
#                      is that a whole image for the place behind Prusa's
#                      bootloader?  (pack-bbf.sh, before it packs it)
#
# An image that was cut short still starts as it should: its stack pointer
# is RAM, and its reset vector is an address that a whole image would have.
# So the vectors are held against the bytes that are really there (and an
# address of a handler has to be one that the processor can run), and,
# where build.sh wrote "<image>.layout", the image against its SHA-256.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import hashlib, os, struct, sys, tempfile

RAM = {'f427': ((0x20000000, 0x20030000), (0x10000000, 0x10010000)),
       'h503': ((0x20000000, 0x20008000),)}

# The stack pointer, and the 15 system vectors behind it: reset, faults,
# SVCall, PendSV, SysTick.  Number 7 to 10 and 13 are reserved on both
# processors (7 is SecureFault where there is TrustZone, which the H503 has
# not): the core never reads them, and they are zero, or in a Klipper image
# its default handler.
VECTORS = 15
RESERVED_VECTORS = (7, 8, 9, 10, 13)
TABLE_SIZE = 4 * (1 + VECTORS)

def is_ram(target, value):
    return any(lo <= value <= hi for lo, hi in RAM[target])

# What is wrong with an image whose first byte sits at "addr" in the flash
# and whose vector table is "voff" bytes into it, as the end of a sentence
# that starts with its name; None if nothing is.  First what starts it...
def stack_problem(target, data, addr, voff=0):
    if len(data) < voff + TABLE_SIZE:
        return "is too small for an image at 0x%08X" % (addr,)
    msp = struct.unpack_from('<I', data, voff)[0]
    if not is_ram(target, msp):
        return ("is no image for 0x%08X: the stack word at +%d is 0x%08X,"
                " which is not RAM, so this is no vector table"
                % (addr, voff, msp))
    return None

# ... and then where its vectors point to (after stack_problem())
def vector_problem(data, addr, voff=0):
    vectors_at, end = addr + voff, addr + len(data)
    vectors = struct.unpack_from('<%dI' % (VECTORS,), data, voff + 4)
    if not vectors[0]:
        return "has no reset vector"
    for number, vector in enumerate(vectors, 1):
        if vector and not vectors_at <= (vector & ~1) < end:
            return ("was linked for another address, or is cut short:"
                    " vector %d is 0x%08X, outside of 0x%08X..0x%08X where"
                    " this image would sit" % (number, vector, vectors_at,
                                               end))
        # (a Cortex-M runs Thumb code only, and takes that from bit 0)
        if vector and not vector & 1 and number not in RESERVED_VECTORS:
            return ("has a broken vector table: vector %d is 0x%08X, without"
                    " the bit 0 that every handler has (Thumb)"
                    % (number, vector))
    return None

# ... and what build.sh says of it in "<image>.layout": the address of the
# vector table in the ELF, and the SHA-256 of the image
def layout_problem(path, data, vectors_at):
    with open(path + ".layout") as f:
        fields = dict(part.split("=", 1) for part in f.read().split())
    if fields.get("sha256") != hashlib.sha256(data).hexdigest():
        return "is not the image that %s.layout describes (another" \
               " SHA-256)" % (path,)
    linked = int(fields.get("vectors", "0"), 0)
    if linked != vectors_at:
        return ("was linked with its vectors at 0x%08X, and here they would"
                " be at 0x%08X" % (linked, vectors_at))
    return None

# A .bbf (utils/pack_fw.py, bbf_version 2):
#   [64B signature][32B SHA256][480B header][firmware][optional TLV...]
#   header = [4B fw_len][10B version][1B board][1B printer_type]
#            [1B bbf_version][1B printer_subversion][1B printer_version]
#            [461B pad]
#   SHA256 = sha256(header + firmware)   # (excludes signature, SHA, TLV)
# Prusa's bootloader puts the firmware at FIRMWARE_ADDR.
SIG, SHA, HDR = 64, 32, 480
HDR_OFF, FW_OFF = SIG + SHA, SIG + SHA + HDR
FIRMWARE_ADDR = 0x08020200
CORE_ONE = 7

class BBF:
    def __init__(self, data):
        if len(data) < FW_OFF + 8:
            raise ValueError("BBF too small")
        self.signature = data[:SIG]
        self.sha = data[SIG:HDR_OFF]
        self.header = data[HDR_OFF:FW_OFF]
        self.fw_len = struct.unpack_from('<I', self.header)[0]
        self.printer_type, self.bbf_version = self.header[15:17]
        self.printer_subversion, self.printer_version = self.header[17:19]
        self.firmware = data[FW_OFF:FW_OFF + self.fw_len]
        self.whole = 0 < self.fw_len <= len(data) - FW_OFF
        self.sha_calc = hashlib.sha256(self.header + self.firmware).digest()
        self.problem = (stack_problem('f427', self.firmware, FIRMWARE_ADDR)
                        or vector_problem(self.firmware, FIRMWARE_ADDR))
    # What it has to be: (what, is it so)
    def checks(self):
        vectors = "firmware vectors @ 0x%08X" % (FIRMWARE_ADDR,)
        if self.problem is not None:
            vectors += " (it %s)" % (self.problem,)
        return [
            ("printer_type == 7 (COREONE)", self.printer_type == CORE_ONE),
            ("bbf_version == 2", self.bbf_version == 2),
            ("fw_len within file & non-empty", self.whole),
            ("descriptor SHA == sha256(hdr+fw)", self.sha == self.sha_calc),
            (vectors, self.problem is None)]

# Write a file whole or not at all: a new one next to it, put in its place
# once it is written (as slicer/make_profile.py does)
def write_file(path, data):
    path = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path),
                               prefix=".%s." % (os.path.basename(path),))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        else:
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise

def main():
    if len(sys.argv) != 2:
        sys.exit("usage: firmware_image.py <image.bin>")
    path = sys.argv[1]
    with open(path, "rb") as f:
        data = f.read()
    problem = (stack_problem('f427', data, FIRMWARE_ADDR)
               or vector_problem(data, FIRMWARE_ADDR))
    if problem is None and os.path.exists(path + ".layout"):
        problem = layout_problem(path, data, FIRMWARE_ADDR)
    if problem is not None:
        sys.exit("ERROR: %s %s" % (path, problem))

if __name__ == "__main__":
    main()
