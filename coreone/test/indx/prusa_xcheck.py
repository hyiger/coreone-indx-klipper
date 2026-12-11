#!/usr/bin/env python3
# Check the INDX head protocol code against the Prusa firmware sources
#
# Builds prusa_xcheck.cpp together with the Modbus server, the register
# definitions and the fifo encoder of a Prusa-Firmware-Buddy checkout, and
# uses the result to check src/indx_proto.c and the register packing in
# klippy/extras/indx_head.py.
#
#   prusa_xcheck.py /path/to/Prusa-Firmware-Buddy [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, os, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))

PRUSA_INCLUDES = [
    "src/module/modbus/modbus/include", "src/module/indx_head/include",
    "src/module/fifo_coder/include", "src/module/fifo_coder/encoder/include",
    "src/module/peripheries/accelerometer/include",
    "src/module/coding/crc/include", "src/module/utils/byte_utils/include",
    "src/module/utils/bsod", "src/module/utils/buddy_utils"]
PRUSA_SOURCES = [
    "src/module/modbus/modbus/src/modbus/modbus.cpp",
    "src/module/modbus/modbus/src/modbus/traits.cpp",
    "src/module/fifo_coder/encoder/src/fifo_encoder.cpp"]

def build(prusa_dir, workdir):
    src_dir = os.path.join(REPO_DIR, "src")
    obj = os.path.join(workdir, "indx_proto.o")
    exe = os.path.join(workdir, "prusa_xcheck")
    subprocess.check_call([
        "gcc", "-c", "-O1", "-Wall", "-Werror", "-I" + src_dir,
        os.path.join(src_dir, "indx_proto.c"), "-o", obj])
    cmd = ["g++", "-std=c++23", "-O1", "-Wall", "-I" + src_dir]
    cmd += ["-I" + os.path.join(prusa_dir, d) for d in PRUSA_INCLUDES]
    cmd += [os.path.join(TEST_DIR, "prusa_xcheck.cpp")]
    cmd += [os.path.join(prusa_dir, f) for f in PRUSA_SOURCES]
    subprocess.check_call(cmd + [obj, "-o", exe])
    return exe

def run(exe, *args):
    out = subprocess.check_output([exe] + list(args)).decode()
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)

def check_equal(what, got, want):
    if got != want:
        raise SystemExit("FAIL %s: %r instead of %r" % (what, got, want))

def check_config(exe, indx_head):
    cases = [
        dict(target=0, fan=0, led_color=(0, 0, 0), led_color2=(0, 0, 0),
             led_delay=0, led_mode=0, compensation_c100=0, nozzle_token=0),
        dict(target=215, fan=128, led_color=(255, 128, 1),
             led_color2=(2, 3, 254), led_delay=300, led_mode=3,
             compensation_c100=-1234, nozzle_token=0xbeef,
             loadcell=1, accelerometer=0, clear_faults=0x0700, selftest=0),
        dict(target=300, fan=255, led_color=(17, 34, 51),
             led_color2=(68, 85, 102), led_delay=65535, led_mode=4,
             compensation_c100=32767, nozzle_token=1,
             loadcell=0, accelerometer=1, clear_faults=0x7fff, selftest=1),
    ]
    defaults = dict(loadcell=1, accelerometer=0, clear_faults=0, selftest=0)
    for case in cases:
        wire = indx_head.encode_config(**case)
        check_equal("config size", len(wire), 26)
        got = run(exe, "config", wire.hex())
        want = dict(defaults, fan_padding=0)
        want.update(case)
        for name, value in want.items():
            if isinstance(value, tuple):
                value = ",".join([str(v) for v in value])
            check_equal("config register '%s'" % (name,), got[name],
                        str(value))

def check_status(exe, indx_head):
    ref = run(exe, "status")
    data = bytes.fromhex(ref.pop("data"))
    check_equal("status size", len(data), indx_head.STATUS_SIZE)
    fields = indx_head.decode_status(data)
    check_equal("status fields", sorted(fields), sorted(ref))
    for name, value in fields.items():
        check_equal("status register '%s'" % (name,), str(value), ref[name])
    # Fault bits
    check_equal("fault names", indx_head.decode_faults(int(ref["fault_status"])),
                ["nozzle_max_temp", "pin_reset"])

def check_accel(exe, indx_accelerometer):
    # The scale of the accelerometer (the layout of a sample is in
    # Prusa's sources only as code of the head and of the printer that
    # do not compile without the rest of the firmware)
    ref = run(exe, "accel")
    scale = indx_accelerometer.SCALE
    for name, units in (("scale", 1), ("full", -512)):
        want = float(ref[name]) * 1000.
        if abs(units * scale - want) > 1e-3:
            raise SystemExit("FAIL accelerometer %s: %r instead of %r"
                             % (name, units * scale, want))
    check_equal("accelerometer sample",
                indx_accelerometer.unpack_sample(
                    (0x200 << 20) | (0x1ff << 10) | 0x3ff), (-1, 511, -512))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prusa_dir", help="Prusa-Firmware-Buddy checkout")
    parser.add_argument("--workdir", help="directory for the build")
    args = parser.parse_args()
    workdir = args.workdir
    if workdir is None:
        workdir = tempfile.mkdtemp(prefix="indx_xcheck_")
    os.makedirs(workdir, exist_ok=True)
    exe = build(os.path.abspath(args.prusa_dir), workdir)
    subprocess.check_call([exe])
    from extras import indx_head, indx_accelerometer
    check_config(exe, indx_head)
    check_status(exe, indx_head)
    check_accel(exe, indx_accelerometer)
    print("indx_head.py agrees with the Prusa sources")

if __name__ == "__main__":
    main()
