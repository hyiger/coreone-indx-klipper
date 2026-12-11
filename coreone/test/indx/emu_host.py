# A scripted Klipper host for firmware that runs in the emulator
#
# It speaks the host side of Klipper's message protocol (with the code
# of klippy/msgproto.py) over the emulated console, in the emulator's
# virtual time: a command is sent, the emulator runs until the firmware
# acknowledged it, and the messages of the firmware are collected with
# the time at which their last byte arrived.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, os, sys, zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))
                                , "..", "..", "..", "klippy"))
import msgproto

RETRANSMIT_TIME = 0.025

class HostError(Exception):
    pass

class KlipperHost:
    def __init__(self, emu, port):
        self.emu = emu
        self.port = port
        self.parser = msgproto.MessageParser()
        self.rx = bytearray()
        self.messages = []
        self.next_seq = 0
        self.mcu_seq = None
        self.bad_blocks = 0
        self.retransmits = 0
        self.config = {}
        # Messages get the time at which their last byte arrived
        port.listener = self.poll
    # Receiving
    def poll(self):
        self.rx += self.port.take()
        while 1:
            res = self.parser.check_packet(self.rx)
            if not res:
                return
            if res < 0:
                self.bad_blocks += 1
                del self.rx[:-res]
                continue
            block, self.rx = bytes(self.rx[:res]), self.rx[res:]
            self.mcu_seq = block[msgproto.MESSAGE_POS_SEQ] & 0x0f
            if res == msgproto.MESSAGE_MIN:
                continue
            params = self.parser.parse(block)
            params['#time'] = self.emu.time()
            self.messages.append(params)
    def run(self, duration):
        self.emu.run(duration)
        self.poll()
    def take(self, name=None):
        # Remove and return the collected messages (of one name)
        self.poll()
        res = [m for m in self.messages if name in (None, m['#name'])]
        self.messages = [m for m in self.messages if m not in res]
        return res
    def wait_for(self, name, timeout=1., **match):
        # Run until a message arrives; it is removed from the collection
        found = []
        def check():
            self.poll()
            for m in self.messages:
                if m['#name'] == name and all(m.get(k) == v
                                              for k, v in match.items()):
                    found.append(m)
                    return True
                if m['#name'] == 'shutdown' and name != 'shutdown':
                    raise HostError("The firmware shut down: %s"
                                    % (m.get('static_string_id'),))
            return False
        if not self.emu.run(until=check, max_duration=timeout):
            raise HostError("No '%s' message within %.3fs (at %s)"
                            % (name, timeout, self.emu.where(self.emu.pc)))
        self.messages.remove(found[0])
        return found[0]
    # Sending
    def send(self, *cmds, timeout=1.):
        payload = []
        for cmd in cmds:
            payload.extend(self.parser.create_command(cmd))
        block = [msgproto.MESSAGE_MIN + len(payload)
                 , self.next_seq | msgproto.MESSAGE_DEST] + payload
        block.extend(msgproto.crc16_ccitt(block))
        block.append(msgproto.MESSAGE_SYNC)
        expect = (self.next_seq + 1) & 0x0f
        def acked():
            self.poll()
            return self.mcu_seq == expect
        # Like klippy, send it again if no answer came within 25ms
        end = self.emu.time() + timeout
        while 1:
            self.port.send(bytes(block))
            wait = min(RETRANSMIT_TIME, end - self.emu.time())
            if self.emu.run(until=acked, max_duration=wait):
                break
            if self.emu.time() >= end - 1e-9 or self.emu.reset_requested:
                raise HostError(
                    "'%s' was not acknowledged within %.3fs (at %s)"
                    % (cmds[0], timeout, self.emu.where(self.emu.pc)))
            self.retransmits += 1
        self.next_seq = expect
    def query(self, cmd, response, timeout=1., **match):
        self.send(cmd, timeout=timeout)
        return self.wait_for(response, timeout=timeout, **match)
    # Start of a session
    def identify(self):
        data = b""
        while 1:
            params = self.query("identify offset=%d count=%d"
                                % (len(data), 40), "identify_response")
            if params['offset'] != len(data):
                raise HostError("Identify data out of order")
            if not params['data']:
                break
            data += params['data']
        self.load_identify(data)
    def load_identify(self, blob):
        self.identify_blob = blob
        self.parser.process_identify(blob)
        self.identify_data = json.loads(zlib.decompress(blob))
        self.config = self.identify_data.get('config', {})
    def clock(self):
        return self.query("get_clock", "clock")['clock']
