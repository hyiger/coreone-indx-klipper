#!/usr/bin/env python3
# Check the Cyphal/CAN helpers against the Prusa firmware sources
#
# Builds prusa_cyphal_xcheck.cpp with the copy of libcanard of a
# Prusa-Firmware-Buddy checkout and with the serialization code that
# nunavut generates from its DSDL definitions (with Prusa's templates),
# and compares what klippy/extras/cyphal_can.py makes of random
# transfers and messages with what that code makes of them - in both
# directions. Needs "nnvg" (pip install nunavut).
#
#   prusa_cyphal_xcheck.py /path/to/Prusa-Firmware-Buddy [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, binascii, os, random, re, shutil, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy", "extras"))
import cyphal_can as cy

DSDL_DIR = "src/can/data_types"
TEMPLATES = "src/can/nunavut_c_templates"
LIBCANARD = "lib/libcanard/libcanard"
PORT_IDS = "src/can/data_types/prusa3d/common/PortIds.0.1.dsdl"
NAMESPACES = ["uavcan", "prusa3d"]
ROUNDS = 300
KIND_MESSAGE, KIND_RESPONSE, KIND_REQUEST = range(3)

def fail(msg):
    print("FAIL " + msg)
    sys.exit(1)

def run(cmd, what):
    res = subprocess.run(cmd, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, universal_newlines=True)
    if res.returncode:
        sys.stdout.write(res.stdout)
        fail(what)

def build(prusa_dir, workdir, nnvg):
    gen = os.path.join(workdir, "gen")
    dsdl = os.path.join(prusa_dir, DSDL_DIR)
    common = [nnvg, "--target-language", "c", "--templates",
              os.path.join(prusa_dir, TEMPLATES), "--outdir", gen,
              "--target-endianness", "little"]
    run(common + ["--generate-support", "only"], "nnvg (support)")
    for ns in NAMESPACES:
        cmd = common + ["--generate-support", "never"]
        for other in NAMESPACES:
            cmd += ["--lookup-dir", os.path.join(dsdl, other)]
        run(cmd + [os.path.join(dsdl, ns)], "nnvg (%s)" % (ns,))
    exe = os.path.join(workdir, "cyphal_xcheck")
    canard = os.path.join(prusa_dir, LIBCANARD)
    obj = os.path.join(workdir, "canard.o")
    run(["gcc", "-std=c11", "-O1", "-c", "-I", canard,
         os.path.join(canard, "canard.c"), "-o", obj], "compiling libcanard")
    run(["g++", "-std=c++20", "-O1", "-Wall", "-I", gen, "-I", canard,
         os.path.join(TEST_DIR, "prusa_cyphal_xcheck.cpp"), obj, "-o", exe],
        "compiling")
    return exe

class Firmware:
    def __init__(self, exe):
        self.proc = subprocess.Popen([exe], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE,
                                     universal_newlines=True)
    def write(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
    def read(self):
        line = self.proc.stdout.readline()
        if not line:
            fail("the firmware code stopped")
        return line.split()
    def request(self, line):
        self.write(line)
        res = self.read()
        if res[0] == "error":
            fail("the firmware code refuses '%s': %s" % (line[:70], res))
        return res

def tohex(data):
    data = bytes(data)
    return binascii.hexlify(data).decode() if data else "-"

def fromhex(text):
    return b'' if text == "-" else binascii.unhexlify(text)

def rand_bytes(rnd, count):
    return bytes(bytearray([rnd.randrange(256) for i in range(count)]))

def check_constants(fw, prusa_dir):
    node_id_max, mtu, max_deltas, pnp = [int(v) for v in
                                         fw.request("constants")]
    with open(os.path.join(prusa_dir, PORT_IDS)) as f:
        ports = dict(re.findall(r"^uint16 (\w+) = (\d+)", f.read(), re.M))
    for name, here, theirs in [
            ("highest node id", cy.NODE_ID_MAX, node_id_max),
            ("mtu", cy.MTU, mtu),
            ("deltas per frame", cy.TOS_MAX_DELTAS, max_deltas),
            ("subject of the node id allocation",
             cy.SUBJECT_PNP_ALLOCATION, pnp),
            ("config service", cy.TOS_SERVICE_CONFIG,
             int(ports['SRV_TOOL_OFFSET_SENSOR_CONFIG'])),
            ("status subject", cy.TOS_SUBJECT_STATUS,
             int(ports['MSG_TOOL_OFFSET_SENSOR_STATUS'])),
            ("data subjects", cy.TOS_SUBJECT_DATA,
             (int(ports['MSG_TOOL_OFFSET_SENSOR_DATA_CH0']),
              int(ports['MSG_TOOL_OFFSET_SENSOR_DATA_CH1'])))]:
        if here != theirs:
            fail("%s: %s here, %s in the firmware" % (name, here, theirs))

# A random transfer: (kind, port, priority, source, destination,
# transfer id, payload) - source 255 stands for an anonymous node
def make_transfer(rnd, size=None):
    kind = rnd.choice([KIND_MESSAGE, KIND_MESSAGE, KIND_RESPONSE,
                       KIND_REQUEST])
    if size is None:
        size = rnd.choice([0, 1, 6, 7, 8, 9, 11, 18, 19, 23, 31, 47, 61, 62,
                           63, 64, 65, 100, 124, 125, 126, 127, 189, 300,
                           rnd.randrange(400), rnd.randrange(70)])
    source = rnd.randrange(cy.NODE_ID_MAX + 1)
    dest = rnd.randrange(cy.NODE_ID_MAX + 1)
    if kind == KIND_MESSAGE:
        port = rnd.choice([cy.SUBJECT_HEARTBEAT, cy.SUBJECT_PNP_ALLOCATION,
                           cy.TOS_SUBJECT_STATUS, rnd.randrange(8192)]
                          + list(cy.TOS_SUBJECT_DATA))
        if size < cy.MTU and not rnd.randrange(5):
            source = 255
    else:
        port = rnd.choice([cy.SERVICE_GET_INFO, cy.SERVICE_EXECUTE_COMMAND,
                           cy.TOS_SERVICE_CONFIG, rnd.randrange(512)])
        if dest == source:
            # (neither libcanard nor the code here listens to that)
            dest = (source + 1) % (cy.NODE_ID_MAX + 1)
    return (kind, port, rnd.randrange(8), source, dest, rnd.randrange(32),
            rand_bytes(rnd, size))

def our_frames(transfer):
    kind, port, priority, source, dest, tid, payload = transfer
    if kind != KIND_MESSAGE:
        can_id = cy.service_id(priority, port, kind == KIND_REQUEST, dest,
                               source)
    elif source == 255:
        can_id = cy.anonymous_message_id(priority, port, payload)
    else:
        can_id = cy.message_id(priority, port, source)
    return [(can_id, frame) for frame in cy.make_frames(payload, tid)]

def check_transfers(fw, rnd):
    frames_checked = 0
    for num in range(ROUNDS):
        transfer = make_transfer(rnd)
        kind, port, priority, source, dest, tid, payload = transfer
        where = "transfer %d (kind %d, port %d, %d bytes, from %d)" % (
            num, kind, port, len(payload), source)
        ours = our_frames(transfer)
        # Sending: the same frames as libcanard makes
        res = fw.request("tx %d %d %d %d %d %d %s" % (
            kind, port, priority, source, dest, tid, tohex(payload)))
        theirs = []
        for i in range(int(res[1])):
            can_id, data = fw.read()
            theirs.append((int(can_id, 16), fromhex(data)))
        if ours != theirs:
            fail("%s: the frames differ\n here:  %s\n there: %s" % (
                where, [(hex(i), tohex(d)) for i, d in ours],
                [(hex(i), tohex(d)) for i, d in theirs]))
        frames_checked += len(ours)
        # Receiving: libcanard takes our frames for what they are ...
        fw.write("rx %d %d %d %d" % (kind, port, dest, len(ours)))
        for can_id, data in ours:
            fw.write("%08x %s" % (can_id, tohex(data)))
        got = []
        while True:
            res = fw.read()
            if res[0] == "end":
                break
            got.append(res)
        if len(got) != 1:
            fail("%s: libcanard makes %d transfers of it" % (where, len(got)))
        padded = len(ours[0][1]) - 1 if len(ours) == 1 else None
        g_prio, g_source, g_tid, g_payload = (
            int(got[0][1]), int(got[0][2]), int(got[0][3]), fromhex(got[0][4]))
        if ((g_prio, g_tid) != (priority, tid)
            or g_source != (source if source != 255 else 255)
            or g_payload[:len(payload)] != payload):
            fail("%s: libcanard reads it as %s" % (where, got[0]))
        # ... and so does the code here (with the frames of another
        # transfer in between)
        reasm = cy.Reassembler()
        other = our_frames(make_transfer(rnd, rnd.choice([3, 200])))
        if other[0][0] & 0x03ffffff == ours[0][0] & 0x03ffffff:
            other = []
        done = []
        for i, (can_id, data) in enumerate(ours):
            for o_id, o_data in other[i:i + 1]:
                reasm.feed(o_id, o_data, 0.)
            res = reasm.feed(can_id, data, float(i))
            if res is not None:
                done.append(res)
        if len(done) != 1:
            fail("%s: %d transfers come out here" % (where, len(done)))
        cid = done[0].can_id
        if (done[0].payload != g_payload or done[0].transfer_id != tid
            or cid.priority != priority or cid.port != port
            or cid.is_service != (kind != KIND_MESSAGE)
            or cid.is_request != (kind == KIND_REQUEST)
            or cid.anonymous != (source == 255)
            or (source != 255 and cid.source != source)
            or (cid.is_service and cid.destination != dest)
            or done[0].time != 0.):
            fail("%s: read here as %s" % (where, done[0]))
        # A frame that is missing or out of place: no transfer
        if len(ours) > 2:
            reasm.reset()
            broken = list(ours)
            del broken[rnd.randrange(1, len(broken) - 1)]
            if [f for f in broken if reasm.feed(f[0], f[1]) is not None]:
                fail("%s: accepted with a frame missing" % (where,))
    return frames_checked

def check_types(fw, rnd):
    count = 0
    for num in range(ROUNDS):
        # Heartbeat
        fields = (rnd.randrange(1 << 32), rnd.randrange(4), rnd.randrange(8),
                  rnd.randrange(256))
        data = cy.encode_heartbeat(*fields)
        res = fw.request("des heartbeat %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser heartbeat %d %d %d %d" % fields)[0])
        hb = cy.decode_heartbeat(theirs)
        if (tuple(int(v) for v in res) != fields or data != theirs
            or (hb['uptime'], hb['health'], hb['mode'],
                hb['vendor_status']) != fields):
            fail("heartbeat %s: %s here, %s there" % (
                fields, tohex(data), tohex(theirs)))
        # Node id allocation
        node_id, uid = rnd.randrange(1 << 16), rand_bytes(rnd, 16)
        data = cy.encode_allocation(node_id, uid)
        res = fw.request("des alloc %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser alloc %d %s" % (node_id,
                                                         tohex(uid)))[0])
        if ((int(res[0]), fromhex(res[1])) != (node_id, uid)
            or data != theirs
            or cy.decode_allocation(theirs) != (node_id, uid)):
            fail("allocation %d %s: %s here, %s there" % (
                node_id, tohex(uid), tohex(data), tohex(theirs)))
        # Commands
        command = rnd.choice([0, 1, 65535, rnd.randrange(1 << 16)])
        param = rand_bytes(rnd, rnd.choice([0, 0, 4, rnd.randrange(60)]))
        data = cy.encode_execute_command(command, param)
        res = fw.request("des exec_req %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser exec_req %d %s" % (
            command, tohex(param)))[0])
        if ((int(res[0]), fromhex(res[1])) != (command, param)
            or data != theirs
            or cy.decode_execute_command(theirs) != (command, param)):
            fail("command %d %s: %s here, %s there" % (
                command, tohex(param), tohex(data), tohex(theirs)))
        status = rnd.randrange(256)
        output = rand_bytes(rnd, rnd.choice([0, 0, 32, rnd.randrange(47)]))
        data = cy.encode_execute_command_response(status, output)
        res = fw.request("des exec_resp %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser exec_resp %d %s" % (
            status, tohex(output)))[0])
        if ((int(res[0]), fromhex(res[1])) != (status, output)
            or data != theirs
            or cy.decode_execute_command_response(theirs) != (status,
                                                               output)):
            fail("command response %d %s: %s here, %s there" % (
                status, tohex(output), tohex(data), tohex(theirs)))
        # Node info
        name = rnd.choice([cy.TOS_NAME.encode(), b"x", b"",
                           b"a" * rnd.randrange(51)])
        uid = rand_bytes(rnd, 16)
        versions = tuple(rnd.randrange(256) for i in range(4))
        data = cy.encode_get_info_response(name, uid, versions[0:2],
                                           versions[2:4])
        res = fw.request("des getinfo %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser getinfo %s %s %d %d %d %d" % (
            (tohex(name), tohex(uid)) + versions))[0])
        info = cy.decode_get_info_response(theirs)
        if ((fromhex(res[0]), fromhex(res[1])) != (name, uid)
            or tuple(int(v) for v in res[2:]) != versions or data != theirs
            or info['name'] != name.decode() or info['unique_id'] != uid
            or info['hardware_version'] + info['software_version']
            != versions):
            fail("node info '%s': %s here, %s there" % (
                name, tohex(data), tohex(theirs)))
        # The sensor: configuration ...
        chans = (rnd.randrange(2), rnd.randrange(2))
        data = cy.tos_encode_config(*chans)
        res = fw.request("des config %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser config %d %d" % chans)[0])
        if (tuple(int(v) for v in res) != chans or data != theirs
            or cy.tos_decode_config(theirs) != tuple(bool(c) for c in chans)):
            fail("config %s: %s here, %s there" % (
                chans, tohex(data), tohex(theirs)))
        # ... status ...
        fields = (rnd.choice([0, 1 << 30, 1 << 26, rnd.randrange(1 << 32)]),
                  rnd.randrange(2), rnd.randrange(2), rnd.randrange(2),
                  rnd.randrange(2), rnd.choice([0, 1, 0x20,
                                                rnd.randrange(256)]))
        data = cy.tos_encode_status(*fields)
        res = fw.request("des status %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser status %d %d %d %d %d %d"
                                    % fields)[0])
        st = cy.tos_decode_status(theirs)
        if (tuple(int(v) for v in res) != fields or data != theirs
            or (st['faults'], st['time_sync_precise'], st['ch0_active'],
                st['ch1_active'], st['sensor_fault'], st['sensor_errors'])
            != fields):
            fail("status %s: %s here, %s there" % (
                fields, tohex(data), tohex(theirs)))
        # ... and samples
        sequence, period = rnd.randrange(256), rnd.choice(
            [0, 3277, rnd.randrange(1 << 24)])
        value = rnd.choice([0, 0x00ffffff, 0x0fffffff, -5,
                            rnd.randrange(1 << 28)])
        samples = [value]
        for i in range(rnd.choice([0, 1, 27, rnd.randrange(28)])):
            value += rnd.choice([0, -32768, 32767,
                                 rnd.randrange(-2000, 2000)])
            samples.append(value)
        data = cy.tos_encode_data(sequence, period, samples)
        res = fw.request("des data %s" % (tohex(data),))
        theirs = fromhex(fw.request("ser data %d %d %s" % (
            sequence, period, " ".join([str(s) for s in samples])))[0])
        if ([int(v) for v in res] != [sequence, period] + samples
            or data != theirs
            or cy.tos_decode_data(theirs) != (sequence, period, samples)):
            fail("data %d %d %s: %s here, %s there" % (
                sequence, period, samples, tohex(data), tohex(theirs)))
        if len(data) > cy.MTU - 1:
            fail("%d samples take %d bytes" % (len(samples), len(data)))
        # A message that was cut short reads as one with zeros at its end
        cut = rnd.randrange(len(data) + 1)
        res = fw.request("des data %s" % (tohex(data[:cut]),))
        ours = cy.tos_decode_data(data[:cut])
        if [int(v) for v in res] != [ours[0], ours[1]] + ours[2]:
            fail("data cut to %d bytes: %s here, %s there" % (cut, ours, res))
        count += 9
    return count

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prusa_dir")
    parser.add_argument("--workdir")
    parser.add_argument("--nnvg", default="nnvg")
    parser.add_argument("--seed", type=int, default=20261207)
    args = parser.parse_args()
    nnvg = shutil.which(args.nnvg)
    if nnvg is None:
        fail("'%s' not found (it is part of nunavut: pip install nunavut)"
             % (args.nnvg,))
    workdir = args.workdir or tempfile.mkdtemp(prefix="cyphal_xcheck.")
    fw = Firmware(build(args.prusa_dir, workdir, nnvg))
    check_constants(fw, args.prusa_dir)
    print("ok   node ids, port numbers and sizes as in the firmware")
    rnd = random.Random(args.seed)
    frames = check_transfers(fw, rnd)
    print("ok   %d transfers (%d frames) as libcanard sends and reads them"
          % (ROUNDS, frames))
    count = check_types(fw, rnd)
    print("ok   %d messages as the generated code of the firmware writes"
          " and reads them" % (count,))

if __name__ == '__main__':
    main()
