#!/usr/bin/env python3
# Unit test of how indx_head.py puts the answer to an aux request
# together (see assemble_aux_answer)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_head as ih, puppybus

failures = []

def check(cond, msg):
    if not cond:
        failures.append(msg)

def with_crc(frame):
    crc = puppybus.crc16_ibm(frame)
    return frame + bytes([crc & 0xff, crc >> 8])

# What the micro-controller sends for an answer: pieces of 40 bytes
# and the rest
def split(aux_id, clock, answer):
    pieces = []
    pos = 0
    while len(answer) - pos > 40:
        pieces.append((aux_id, clock, pos, answer[pos:pos + 40]))
        pos += 40
    return pieces, answer[pos:]

def main():
    short = with_crc(bytes([0x21, 0x04, 30]) + bytes(range(30)))
    long = with_crc(bytes([0x21, 0x04, 244])
                    + bytes([(i * 7 + 3) & 0xff for i in range(244)]))
    medium = with_crc(bytes([0x21, 0x04, 44]) + bytes(range(44)))
    # An answer of one message, and one of seven
    pieces, data = split(5, 1234, short)
    check(not pieces and ih.assemble_aux_answer(5, pieces, 0, data)
          == (0, short[:-2], None), "a short answer")
    pieces, data = split(5, 1234, long)
    check(len(pieces) == 6 and len(data) == 9
          and ih.assemble_aux_answer(5, pieces, 0, data)
          == (0, long[:-2], 1234), "a long answer")
    # Pieces of a request that was given up do not count
    stale = [(4, 99, 0, b'\x55' * 40), (4, 99, 40, b'\x55' * 40)]
    check(ih.assemble_aux_answer(5, stale + pieces, 0, data)
          == (0, long[:-2], 1234), "pieces of an earlier request")
    # A piece that is missing: the first, one in the middle, the last,
    # all of them
    for lost in ([0], [3], [5], list(range(6))):
        left = [p for i, p in enumerate(pieces) if i not in lost]
        check(ih.assemble_aux_answer(5, left, 0, data)
              == (ih.AUX_LOST, b'', None), "pieces %s lost" % (lost,))
    # ... of an answer that is hardly longer than a message, too: what
    # is left of it is no answer
    pieces, data = split(6, 77, medium)
    check(len(pieces) == 1 and ih.assemble_aux_answer(6, pieces, 0, data)
          == (0, medium[:-2], 77), "an answer of two messages")
    check(ih.assemble_aux_answer(6, [], 0, data)
          == (ih.AUX_LOST, b'', None), "its only piece lost")
    # What is no valid answer is passed on as it is, with its result
    check(ih.assemble_aux_answer(7, [], 1, b'') == (1, b'', None),
          "no answer")
    check(ih.assemble_aux_answer(7, [], -5, short[:-1] + b'\x00')
          == (-5, short[:-2], None), "an answer with a wrong checksum")
    refused = with_crc(bytes([0x21, 0x84, 2]))
    check(ih.assemble_aux_answer(7, [], ih.AUX_EXCEPTION, refused)
          == (ih.AUX_EXCEPTION, refused[:-2], None), "a refused request")
    if failures:
        for msg in failures:
            print("FAIL %s" % (msg,))
        sys.exit(1)
    print("aux answers: all checks passed")

if __name__ == "__main__":
    main()
