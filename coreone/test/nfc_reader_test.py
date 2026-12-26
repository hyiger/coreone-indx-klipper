#!/usr/bin/env python3
# coreone/host/nfc_reader.py: what it reads from an OpenPrintTag (all of
# them invented, and made here), and when it says so, with a stand-in for
# pcscd whose reader is unplugged and whose tags are taken away.  Needs
# nothing but Python.
import os, struct, sys, threading, time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "host"))
import nfc_reader as nfc


# --- tags -------------------------------------------------------------------

def cbor(value, endless=False):
    """CBOR as a tag has it.  endless: maps and lists without a length."""
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        if n < 256:
            return bytes([major << 5 | 24, n])
        return bytes([major << 5 | 25]) + n.to_bytes(2, "big")
    if value is None or isinstance(value, bool):
        return {None: b"\xf6", True: b"\xf5", False: b"\xf4"}[value]
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, float):
        return b"\xf9" + struct.pack(">e", value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode())) + value.encode()
    items = (list(value) if isinstance(value, (list, tuple))
             else [x for pair in value.items() for x in pair])
    major = 4 if isinstance(value, (list, tuple)) else 5
    body = b"".join(cbor(x, endless) for x in items)
    if endless:
        return bytes([major << 5 | 31]) + body + b"\xff"
    return head(major, len(items) // (major - 3)) + body


def record(mime, payload, first=True, last=True, short=None, ident=b""):
    """A record of NDEF; mime None: an empty one."""
    short = len(payload) < 256 if short is None else short
    head = ((0x80 if first else 0) | (0x40 if last else 0)
            | (0x10 if short else 0) | (0x08 if ident else 0)
            | (0 if mime is None else 2))
    size = (bytes([len(payload)]) if short
            else len(payload).to_bytes(4, "big"))
    return (bytes([head, len(mime or b"")]) + size
            + (bytes([len(ident)]) if ident else b"") + (mime or b"")
            + ident + payload)


def memory(message, blocks=80, before=b""):
    """The memory of an NFC-V tag with that NDEF message."""
    size = (bytes([len(message)]) if len(message) < 255
            else b"\xff" + len(message).to_bytes(2, "big"))
    out = (bytes([0xe1, 0x40, blocks // 2, 0x01]) + before + b"\x03" + size
           + message + b"\xfe")
    return out + b"\0" * (blocks * 4 - len(out))


BLUE = {nfc.CLASS: 0, nfc.TYPE: 0, nfc.NAME: "PLA Ocean Blue",
        nfc.BRAND: "Examplevendor", nfc.INSTANCE_ID: "aa00000001",
        nfc.COLORS[0]: b"\x1f\x5f\xa8\xff", 16: 1000, 29: 1.24}
SAID = {"type": "PLA", "vendor": "Examplevendor", "name": "PLA Ocean Blue",
        "color": "#1f5fa8", "instance_id": "aa00000001"}


def payload(main, endless=False, meta=None, aux=40):
    """An OpenPrintTag: the meta region, the main one, and room for what a
    printer writes."""
    meta = {2: 200} if meta is None else meta
    return cbor(meta) + cbor(main, endless) + b"\0" * aux


def tag(main=BLUE, **more):
    return memory(record(nfc.MIME, payload(main, **more)))


class DecodeTest(unittest.TestCase):
    def says(self, data, **want):
        self.assertEqual(nfc.decode(data), dict(SAID, **want))

    def nothing(self, data, why):
        with self.assertRaises(nfc.TagError) as e:
            nfc.decode(data)
        self.assertEqual(str(e.exception), why)

    def test_a_spool(self):
        self.says(tag())
        self.says(tag(endless=True))

    def test_what_is_left_out(self):
        self.assertEqual(nfc.decode(tag({})), {
            "type": "", "vendor": "", "name": "", "color": None,
            "instance_id": ""})
        # (a kind of value that it can not be)
        self.assertEqual(nfc.decode(tag({
            nfc.TYPE: "PLA", nfc.NAME: 7, nfc.BRAND: b"x",
            nfc.INSTANCE_ID: 12, nfc.COLORS[0]: "red"})), {
            "type": "", "vendor": "", "name": "", "color": None,
            "instance_id": ""})

    def test_material(self):
        for number, short, want in (
                (0, None, "PLA"), (1, None, "PETG"), (2, None, "TPU"),
                (4, None, "ASA"), (5, None, "PC"), (6, None, "PCTG"),
                (0, "PLA-CF", "PLA-CF"), (1, "petg-gf", "PETG-GF"),
                # (another word than its material: that)
                (0, "PLA", "PLA"), (0, "Silk", "PLA"), (5, "PCTG", "PC"),
                (None, "PA-CF", "PA-CF"), (None, None, ""),
                (len(nfc.TYPES), None, ""), (-1, None, ""), (True, None, "")):
            main = {k: v for k, v in ((nfc.TYPE, number),
                                      (nfc.ABBREVIATION, short))
                    if v is not None}
            self.assertEqual(nfc.decode(tag(main))["type"], want,
                             (number, short))

    def test_color(self):
        first, second = nfc.COLORS[:2]
        for colors, want in (({first: b"\x01\x02\x03"}, "#010203"),
                             ({second: b"\xff\0\0\x80"}, "#ff0000"),
                             ({first: b"\x01\x02"}, None), ({}, None)):
            main = {k: v for k, v in BLUE.items() if k != first}
            self.says(tag({**main, **colors}), color=want)

    def test_names(self):
        self.says(tag({**BLUE, nfc.NAME: " Matte  Wei\u00df\n"}),
                  name="Matte Wei\u00df")
        long = nfc.decode(tag({**BLUE, nfc.NAME: "x" * 200}))
        self.assertEqual(len(long["name"]), nfc.TEXT_MAX)

    def test_other_records_and_blocks(self):
        opt = payload(BLUE)
        # After another record, or before one; a long one, and with an id
        for message in (
                record(b"text/plain", b"hello", last=False)
                + record(nfc.MIME, opt, first=False),
                record(None, b"", last=False)
                + record(nfc.MIME, opt, first=False),
                record(nfc.MIME, opt, last=False)
                + record(b"text/plain", b"hello", first=False),
                record(nfc.MIME, opt, short=False),
                record(nfc.MIME, opt, ident=b"id"),
                record(nfc.MIME.upper(), opt)):
            self.says(memory(message))
        # (what comes before the message: nothing, and a block of a maker)
        self.says(memory(record(nfc.MIME, opt), before=b"\0\0\xfd\x02ab"))
        # (a message of more than 254 bytes)
        self.says(memory(record(nfc.MIME, payload(BLUE, aux=200))))

    def test_place_of_the_main_region(self):
        meta = {0: 12, 2: 200}
        data = cbor(meta)
        self.assertLess(len(data), 12)
        data += b"\xff" * (12 - len(data)) + cbor(BLUE)
        self.says(memory(record(nfc.MIME, data)))

    # A place that is none: before the payload, in the meta region, behind the
    # end, or no number.  (True is 1, and -1 the last byte, to Python)
    def test_no_place_of_the_main_region(self):
        for place in (-1, -2, -1000, 0, 1, True, False, None, "12", b"\x0c",
                      1.0, 5000, 0xffff):
            for aux in (0, 40):
                with self.subTest(place=place, aux=aux):
                    self.nothing(tag(meta={0: place, 2: 200}, aux=aux),
                                 nfc.NOT_OPENPRINTTAG)
        # (the first byte behind the payload)
        for main in (BLUE, {}):
            size = len(cbor({0: 100})) + len(cbor(main))
            self.nothing(tag(main, meta={0: max(size, 24)}, aux=0),
                         nfc.NOT_OPENPRINTTAG)

    # Every length and place that a tag gives, with any number in it
    def test_lengths_that_are_none(self):
        opt = payload(BLUE)
        for major in range(8):
            for size, low in ((1, 24), (2, 25), (4, 26), (8, 27)):
                for value in (0, 1, 0x7f, 0x80, 0xff):
                    odd = bytes([major << 5 | low]) + bytes([value]) * size
                    for data in (odd + opt, cbor({}) + odd + cbor(BLUE),
                                 b"\xa1\x00" + odd + cbor(BLUE)):
                        try:
                            nfc.decode(memory(record(nfc.MIME, data)))
                        except (nfc.TagError, nfc.Cut):
                            pass

    def test_none(self):
        for what, data in (
                ("blank", b"\0" * 320), ("erased", b"\xff" * 320),
                ("formatted", memory(b"")),
                ("an empty record", memory(record(None, b""))),
                ("a link", memory(b"\xd1\x01\x0c\x55\x04example.com")),
                ("another MIME", memory(record(b"text/plain", b"hello"))),
                ("no CBOR", memory(record(nfc.MIME, b"\x1c" * 40))),
                ("no map", memory(record(nfc.MIME, cbor([1]) + cbor(BLUE)))),
                ("no main region", memory(record(
                    nfc.MIME, cbor({}) + cbor("x")))),
                ("a list as a key", memory(record(
                    nfc.MIME, cbor({}) + b"\xa1\x80\x01"))),
                ("nested", memory(record(nfc.MIME, b"\x81" * 200)))):
            with self.subTest(what):
                self.nothing(data, nfc.NOT_OPENPRINTTAG)

    def test_resin(self):
        self.nothing(tag({**BLUE, nfc.CLASS: 1}), nfc.NOT_FILAMENT)

    # Whatever is there of a tag: all that counts, or that it is not all
    def test_cut_off(self):
        whole = tag()
        cuts = 0
        for size in range(4, len(whole), 4):
            try:
                got = nfc.decode(whole[:size])
            except nfc.Cut:
                cuts += 1
                continue
            self.assertEqual(got, SAID, size)
        self.assertGreater(cuts, 15)
        self.assertLess(cuts, 40)

    # Bytes that were read wrong are no crash
    def test_any_bytes(self):
        whole = bytearray(tag())
        for at in range(len(whole)):
            for value in (0, 1, 0x1f, 0x5f, 0x7f, 0x9f, 0xbf, 0xff):
                data = bytearray(whole)
                data[at] = value
                try:
                    got = nfc.decode(bytes(data))
                except (nfc.TagError, nfc.Cut):
                    continue
                self.assertEqual(sorted(got), sorted(SAID))


# --- the reader ---------------------------------------------------------------

EMPTY = 0x10            # the state of a reader without a tag


class Card:
    """A tag at the reader.  ends: from that block on it does not answer
    (that many times: fails)"""
    def __init__(self, data, ends=None, fails=0, dead=0):
        self.data, self.ends, self.fails = data, ends, fails
        self.dead = dead        # so many tries to connect go wrong
        self.asked = []

    def transmit(self, command):
        assert list(command[:6]) == [0xff, 0xfb, 0, 0, 2, 0x20], command
        number = command[6]
        self.asked.append(number)
        if self.ends is not None and number >= self.ends:
            if self.fails is None:
                return b"\x63\x00"
            if self.fails > 0:
                self.fails -= 1
                return b"\x63\x00"
        return bytes(self.data[number * 4:number * 4 + 4]) + b"\x90\x00"

    def close(self):
        pass


class Desk:
    """What there is: pcscd, a reader, a tag at it."""
    def __init__(self):
        self.lock = threading.Condition()
        self.fault = None       # the code of what pcscd answers
        self.names, self.card = [b"Example Reader PICC"], None
        self.contexts = self.count = 0
        self.empty = threading.Event()  # the reader is watched, with no tag

    def put(self, **what):
        with self.lock:
            for key, value in what.items():
                setattr(self, key, value)
            # (pcscd counts what comes and goes)
            self.count += "card" in what
            self.lock.notify_all()

    def pcsc(self):
        if self.fault:
            raise nfc.PcscError(self.fault)
        self.contexts += 1
        return Pcsc(self)


class Pcsc:
    def __init__(self, desk):
        self.desk = desk

    def _ok(self):
        if self.desk.fault:
            raise nfc.PcscError(self.desk.fault)

    def readers(self):
        self._ok()
        return list(self.desk.names)

    def _state(self, name):
        if name not in self.desk.names:
            raise nfc.PcscError(0x80100017)
        return (EMPTY if self.desk.card is None else nfc.STATE_PRESENT
                ) | self.desk.count << 16

    def wait(self, states, timeout):
        if any(state & EMPTY for state in states.values()):
            self.desk.empty.set()
        with self.desk.lock:
            def now():
                self._ok()
                return {n: self._state(n) for n in states}
            self.desk.lock.wait_for(lambda: now() != states, timeout)
            return now()

    def connect(self, name):
        self._ok()
        card = self.desk.card
        if card is None or card.dead:
            if card is not None:
                card.dead -= 1
            raise nfc.PcscError(0x80100069)
        return card

    def close(self):
        self.desk.contexts -= 1


class ReadTest(unittest.TestCase):
    def test_only_what_counts(self):
        card = Card(tag())
        self.assertEqual(nfc.read_tag(card), SAID)
        self.assertLess(max(card.asked), 40)
        self.assertEqual(len(card.asked), max(card.asked) + 1)

    def test_a_block_twice(self):
        self.assertEqual(nfc.read_tag(Card(tag(), ends=5, fails=1)), SAID)
        with self.assertRaises(nfc.Again) as e:
            nfc.read_tag(Card(tag(), ends=5, fails=2))
        self.assertEqual(str(e.exception), nfc.UNREADABLE)

    # A card of another kind (a bank's) does not know the command
    def test_another_kind(self):
        with self.assertRaises(nfc.Again) as e:
            nfc.read_tag(Card(b"", ends=0, fails=None))
        self.assertEqual(str(e.exception), nfc.NOT_OPENPRINTTAG)

    def test_a_tag_that_ends_too_early(self):
        # (a message that says it is longer than the tag)
        data = bytearray(tag())
        data[2] = 8         # 16 blocks
        with self.assertRaises(nfc.TagError) as e:
            nfc.read_tag(Card(bytes(data[:64])))
        self.assertEqual(str(e.exception), nfc.NOT_OPENPRINTTAG)


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.desk, self.said = Desk(), []

    def start(self):
        class Quick(nfc.Reader):
            AGAIN, LOOK, BACK = 0.05, 0.02, 0.2
            TRIES = (0.005,) * 6
        self.reader = Quick(lambda state: self.said.append(state),
                            lambda t, problem: self.said.append(
                                problem or t["name"]), self.desk.pcsc)
        self.reader.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.reader.stop()
        self.reader.join(5)
        self.assertFalse(self.reader.is_alive())
        self.assertEqual(self.desk.contexts, 0, "a connection was left open")

    def until(self, *want):
        end = time.monotonic() + 5
        while self.said != list(want) and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual(self.said, list(want))

    def quiet(self, seconds=0.15):
        """Nothing more is said."""
        before = list(self.said)
        time.sleep(seconds)
        self.assertEqual(self.said, before)

    def idle(self):
        """The reader waits for a tag (not only: it is there)."""
        self.desk.empty.clear()
        self.assertTrue(self.desk.empty.wait(5))

    def away(self):
        """No tag is at it, and that for long."""
        self.desk.put(card=None)
        self.idle()
        self.reader.seen -= self.reader.SAME

    def test_a_tag_counts_once(self):
        self.start()
        self.until("ready")
        self.idle()
        self.desk.put(card=Card(tag()))
        self.until("ready", "PLA Ocean Blue")
        self.quiet()
        # Away and there again: another scan
        self.away()
        self.desk.put(card=Card(tag()))
        self.until("ready", "PLA Ocean Blue", "PLA Ocean Blue")
        # Another one, with no time between them
        red = {**BLUE, nfc.NAME: "Red"}
        self.desk.put(card=None)
        self.idle()
        self.desk.put(card=Card(tag(red)))
        self.until("ready", "PLA Ocean Blue", "PLA Ocean Blue", "Red")

    # A hand that is not quiet: away for a moment is not away
    def test_a_tag_that_wobbles(self):
        self.start()
        self.until("ready")
        self.idle()
        card = Card(tag())
        for i in range(4):
            self.desk.put(card=card)
            time.sleep(0.05)
            self.until("ready", "PLA Ocean Blue")
            self.desk.put(card=None)
            self.idle()
        self.quiet()

    # What lies there when the reader or the program starts was not held to it
    def test_a_tag_that_was_there(self):
        self.desk.put(card=Card(tag()))
        self.start()
        self.until("ready")
        self.quiet()
        self.away()
        self.desk.put(card=Card(tag()))
        self.until("ready", "PLA Ocean Blue")

    def test_unplugged_and_plugged_in(self):
        names = self.desk.names
        self.desk.put(names=[])
        self.start()
        self.until("no_reader")
        self.desk.put(names=names)
        self.until("no_reader", "ready")
        self.desk.put(names=[])
        self.until("no_reader", "ready", "no_reader")
        self.desk.put(card=Card(tag()))
        self.quiet()
        self.desk.put(card=None)
        self.desk.put(names=names)
        self.until("no_reader", "ready", "no_reader", "ready")
        self.idle()
        self.desk.put(card=Card(tag()))
        self.until("no_reader", "ready", "no_reader", "ready",
                   "PLA Ocean Blue")
        # (while a tag is at it)
        self.desk.put(names=[], card=None)
        self.until("no_reader", "ready", "no_reader", "ready",
                   "PLA Ocean Blue", "no_reader")

    def test_no_pcscd_and_no_right(self):
        self.desk.put(fault=0x8010001d)
        self.start()
        self.until("no_service")
        self.quiet()
        self.desk.put(fault=0x8010006a)
        self.until("no_service", "denied")
        self.desk.put(fault=None)
        self.until("no_service", "denied", "ready")
        # (pcscd is stopped, while it is watched)
        self.desk.put(fault=0x8010001e)
        self.until("no_service", "denied", "ready", "no_service")
        self.desk.put(fault=None)
        self.until("no_service", "denied", "ready", "no_service", "ready")

    def test_a_tag_that_says_nothing(self):
        self.start()
        self.until("ready")
        self.idle()
        want = ["ready"]
        for card, problem in (
                (Card(memory(record(b"text/plain", b"hello"))),
                 nfc.NOT_OPENPRINTTAG),
                (Card(b"", ends=0, fails=None), nfc.NOT_OPENPRINTTAG),
                (Card(tag(meta={0: -1})), nfc.NOT_OPENPRINTTAG),
                (Card(tag(), ends=9, fails=None), nfc.UNREADABLE),
                (Card(tag({**BLUE, nfc.CLASS: 1})), nfc.NOT_FILAMENT)):
            self.desk.put(card=card)
            want.append(problem)
            self.until(*want)
            self.quiet(0.05)
            self.away()

    # One that comes near does not answer at once
    def test_the_first_tries_go_wrong(self):
        self.start()
        self.until("ready")
        self.idle()
        self.desk.put(card=Card(tag(), dead=2))
        self.until("ready", "PLA Ocean Blue")
        self.away()
        self.desk.put(card=Card(tag(), ends=0, fails=1))
        self.until("ready", "PLA Ocean Blue", "PLA Ocean Blue")

    # ... or was only passed by
    def test_gone_before_it_was_read(self):
        class Passing(Card):
            def transmit(card, command):
                if command[6] == 6:
                    self.desk.put(card=None)
                    raise nfc.PcscError(0x80100069)
                return Card.transmit(card, command)
        self.start()
        self.until("ready")
        self.idle()
        self.desk.put(card=Passing(tag()))
        self.until("ready", nfc.UNREADABLE)
        self.quiet()

    # ... or was lost for a moment, in somebody's hand.  (One command that
    # does not reach it is enough for pcscd to say that there is none.)
    def test_lost_while_it_is_read(self):
        class Shaky(Card):
            lost = 0
            def transmit(card, command):
                if command[6] == 6 and card.lost < 3:
                    card.lost += 1
                    self.desk.put(card=None)
                    threading.Timer(0.03, self.desk.put, (), {"card": card}).start()
                    raise nfc.PcscError(0x8010000c)
                return Card.transmit(card, command)
        self.start()
        self.until("ready")
        self.idle()
        self.desk.put(card=Shaky(tag()))
        self.until("ready", "PLA Ocean Blue")
        self.quiet()

    # Another spool while the first one is told of: nobody looked in between
    def test_another_one_between_two_looks(self):
        self.start()
        self.until("ready")
        self.idle()
        tell = self.reader.on_tag
        def slow(t, problem):
            tell(t, problem)
            if len(self.said) == 2:
                self.desk.put(card=None)
                self.desk.put(card=Card(tag({**BLUE, nfc.NAME: "Red"})))
        self.reader.on_tag = slow
        self.desk.put(card=Card(tag()))
        self.until("ready", "PLA Ocean Blue", "Red")
        self.quiet()

    # Anything that is not foreseen does not end it
    def test_a_fault(self):
        class Odd(Card):
            def transmit(card, command):
                raise RuntimeError("odd")
        self.start()
        self.until("ready")
        self.idle()
        with self.assertLogs(level="ERROR"):
            self.desk.put(card=Odd(tag()))
            self.until("ready", "no_reader", "ready")
        self.away()
        self.desk.put(card=Card(tag()))
        self.until("ready", "no_reader", "ready", "PLA Ocean Blue")


class LibraryTest(unittest.TestCase):
    # The second slot of the reader is not one for tags
    def test_slots(self):
        names = (b"Example ACR1552 [Example PICC] 00 00\0"
                 b"Example ACR1552 [Example SAM] 01 00\0\0")
        pcsc = object.__new__(nfc.Pcsc)
        pcsc.context = None
        def call(name, context, groups, out, size):
            if out is not None:
                out.raw = names
            size._obj.value = len(names)
        pcsc._call = call
        self.assertEqual(pcsc.readers(), [names.split(b"\0")[0]])
        def none(*args):
            raise nfc.PcscError(0x8010002e)
        pcsc._call = none
        self.assertEqual(pcsc.readers(), [])


if __name__ == "__main__":
    unittest.main()
