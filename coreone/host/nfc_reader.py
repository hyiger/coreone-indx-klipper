#!/usr/bin/env python3
# An NFC reader on the Raspberry Pi: which filament is it that somebody holds
# to it?  Reads the OpenPrintTag (https://openprinttag.org) of a spool.
#
# The bridge of Filament DB (filament_db_bridge.py) runs this and gives what
# it reads to Klipper, for a load that asks for its filament.  Nothing here
# knows of Klipper or Filament DB, and nothing is ever written to a tag.
#
# The reader is an ACS ACR1552U, over PC/SC: the service pcscd, which
# coreone/host/nfc-reader.sh install puts there.  Its library is called with
# ctypes, so this needs no package of Python.  The tag is an NFC-V one (ISO
# 15693); the reader passes the commands of that on (FF FB, as Filament DB's
# own desktop program has it).
#
#   nfc_reader.py    says what the reader sees, until Ctrl-C (a test of it)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ctypes, logging, struct, threading, time

# What the reader can be, as the bridge tells it
READY = "ready"             # a reader is there, and waits for a tag
NO_READER = "no_reader"     # pcscd runs, and sees none
NO_SERVICE = "no_service"   # no pcscd (nfc-reader.sh install)
DENIED = "denied"           # pcscd does not let this user (the same)

# Why a tag says nothing
UNREADABLE = "unreadable"           # taken away too early, or too far away
NOT_OPENPRINTTAG = "not_openprinttag"
NOT_FILAMENT = "not_filament"       # the OpenPrintTag of a resin


class TagError(Exception):
    """A tag that says nothing: its text is one of the three above."""


class Again(TagError):
    """The same, but it may say something at the next try."""


# --- the OpenPrintTag -------------------------------------------------------

MIME = b"application/vnd.openprinttag"
# Keys of its main region (main_fields.yaml of the specification)
INSTANCE_ID, CLASS, TYPE, NAME, BRAND = 5, 8, 9, 10, 11
COLORS = (19, 20, 21, 22, 23, 24)   # the primary one, then the others
ABBREVIATION = 52
# material_type_enum.yaml, by its number
TYPES = ("PLA", "PETG", "TPU", "ABS", "ASA", "PC", "PCTG", "PP", "PA6",
         "PA11", "PA12", "PA66", "CPE", "TPE", "HIPS", "PHA", "PET", "PEI",
         "PBT", "PVB", "PVA", "PEKK", "PEEK", "BVOH", "TPC", "PPS", "PPSU",
         "PVC", "PEBA", "PVDF", "PPA", "PCL", "PES", "PMMA", "POM", "PPE",
         "PS", "PSU", "TPI", "SBS", "OBC", "EVA")
TEXT_MAX = 128


class Cut(Exception):
    """The data ends in the middle of something."""


BREAK = object()        # the end of a map or a list without a length


def cbor(data, at, depth=0):
    """The CBOR item of data at a place, and the place after it."""
    if depth > 8:
        raise ValueError("nested too deep")
    def take(n):
        nonlocal at
        if at + n > len(data):
            raise Cut()
        at += n
        return data[at - n:at]
    first = take(1)[0]
    major, low = first >> 5, first & 31
    if low < 24:
        arg = low
    elif low < 28:
        raw = take(1 << (low - 24))
        arg = int.from_bytes(raw, "big")
    elif low == 31 and major in (2, 3, 4, 5, 7):
        arg = None
    else:
        raise ValueError("no CBOR")
    if major == 0:
        return arg, at
    if major == 1:
        return -1 - arg, at
    if major in (2, 3):
        if arg is None:
            raise ValueError("a text in pieces")
        raw = bytes(take(arg))
        return (raw if major == 2 else raw.decode("utf-8", "replace")), at
    if major in (4, 5):
        items = []
        want = None if arg is None else arg * (major - 3)
        while want is None or len(items) < want:
            item, at = cbor(data, at, depth + 1)
            if item is BREAK:
                if want is not None or (major == 5 and len(items) % 2):
                    raise ValueError("an end that is none")
                break
            items.append(item)
        if major == 4:
            return items, at
        keys = items[::2]
        if any(isinstance(k, (dict, list)) for k in keys):
            raise ValueError("a key that is none")
        return dict(zip(keys, items[1::2])), at
    if major == 6:
        return cbor(data, at, depth + 1)
    if arg is None:
        return BREAK, at
    if low in (25, 26, 27):
        return struct.unpack({25: ">e", 26: ">f", 27: ">d"}[low], raw)[0], at
    return {20: False, 21: True}.get(arg), at


def records(memory):
    """The NDEF records of the memory of an NFC-V tag: (kind, type, payload,
    how long the payload is).  One that is cut off has what there is of its
    payload; Cut, if not even its beginning is there."""
    if memory[0] not in (0xe1, 0xe2):
        return
    at, message, whole = 4 if memory[2] else 8, None, 0
    while message is None:
        if at < len(memory) and memory[at] in (0x00, 0xfe):
            if memory[at] == 0xfe:
                return
            at += 1
            continue
        if at + 4 > len(memory):
            raise Cut()
        tag, size, at = memory[at], memory[at + 1], at + 2
        if size == 0xff:
            size, at = int.from_bytes(memory[at:at + 2], "big"), at + 2
        if tag == 0x03:
            message, whole = memory[at:at + size], size
        at += size
    at = 0
    while at < whole:
        head = message[at:at + 7]
        long = 0 if head and head[0] & 0x10 else 3
        with_id = 1 if head and head[0] & 0x08 else 0
        first = at + 3 + long + with_id
        if first > len(message):
            raise Cut()
        size = int.from_bytes(message[at + 2:at + 3 + long], "big")
        payload = (first + message[at + 1]
                   + (message[first - 1] if with_id else 0))
        if payload > len(message):
            raise Cut()
        yield (head[0] & 7, bytes(message[first:first + message[at + 1]]),
               message[payload:payload + size], size)
        at = payload + size
        if head[0] & 0x40:
            return


def _text(value):
    return " ".join(value.split())[:TEXT_MAX] if isinstance(value, str) else ""


def _type(main):
    """PLA, or PLA-CF if the abbreviation of a PLA says so."""
    number = main.get(TYPE)
    base = (TYPES[number] if type(number) is int and 0 <= number < len(TYPES)
            else "")
    short = _text(main.get(ABBREVIATION)).upper().replace(" ", "")
    if not base:
        return short
    rest = short[len(base):]
    if short.startswith(base) and rest and not rest[0].isalpha():
        return short
    return base


def decode(memory):
    """What an OpenPrintTag says of its filament: type, vendor, name, color
    (#rrggbb or None) and instance_id, the number of the spool ("" for what it
    leaves out).  Raises TagError for a tag that is none, and Cut for one that
    was not read to the end of what counts."""
    payload, size = next(((p, s) for kind, name, p, s in records(memory)
                          if kind == 2 and name.lower() == MIME), (None, 0))
    if payload is None:
        raise TagError(NOT_OPENPRINTTAG)
    try:
        meta, at = cbor(payload, 0)
        if not isinstance(meta, dict):
            raise ValueError("no meta region")
        # (where the main region begins, if it says so: else after this one.
        # The tag can say anything: True and -1 are places to Python too)
        place = meta.get(0, at)
        if type(place) is not int or not at <= place < size:
            raise ValueError("a main region outside the payload")
        main, _ = cbor(payload, place)
        if not isinstance(main, dict):
            raise ValueError("no main region")
    except (ValueError, OverflowError, RecursionError):
        raise TagError(NOT_OPENPRINTTAG)
    if main.get(CLASS, 0) != 0:
        raise TagError(NOT_FILAMENT)
    color = next((c for c in map(main.get, COLORS)
                  if isinstance(c, bytes) and len(c) in (3, 4)), None)
    return {"type": _type(main), "vendor": _text(main.get(BRAND)),
            "name": _text(main.get(NAME)),
            "color": None if color is None else "#" + color[:3].hex(),
            "instance_id": _text(main.get(INSTANCE_ID))}


# --- PC/SC ------------------------------------------------------------------

NO_SERVICE_CODES = (0x8010001d, 0x8010001e)     # none, stopped
DENIED_CODE = 0x8010006a
NO_READERS_CODES = (0x8010002e, 0x80100017)     # none, one that has gone
TIMEOUT_CODE = 0x8010000a
STATE_UNAWARE, STATE_CHANGED, STATE_PRESENT = 0x0, 0x2, 0x20


class PcscError(Exception):
    def __init__(self, code):
        Exception.__init__(self, "PC/SC 0x%08x" % (code,))
        self.code = code


class _ReaderState(ctypes.Structure):
    # (DWORD of pcsc-lite is an unsigned long, on Linux)
    _fields_ = [("name", ctypes.c_char_p), ("user", ctypes.c_void_p),
                ("current", ctypes.c_ulong), ("event", ctypes.c_ulong),
                ("atr_size", ctypes.c_ulong), ("atr", ctypes.c_ubyte * 33)]


class _IoRequest(ctypes.Structure):
    _fields_ = [("protocol", ctypes.c_ulong), ("size", ctypes.c_ulong)]


class Pcsc:
    """A connection to pcscd, and what this needs of it."""
    def __init__(self):
        try:
            self.lib = ctypes.CDLL("libpcsclite.so.1")
        except OSError:
            raise PcscError(NO_SERVICE_CODES[0])
        for name in ("EstablishContext", "ReleaseContext", "ListReaders",
                     "GetStatusChange", "Connect", "Disconnect", "Transmit"):
            getattr(self.lib, "SCard" + name).restype = ctypes.c_long
        self.context = ctypes.c_long()
        self._call("EstablishContext", ctypes.c_ulong(2), None, None,
                   ctypes.byref(self.context))

    def _call(self, name, *args):
        code = getattr(self.lib, "SCard" + name)(*args) & 0xffffffff
        if code:
            raise PcscError(code)

    def close(self):
        try:
            self._call("ReleaseContext", self.context)
        except PcscError:
            pass

    def readers(self):
        """The names of the readers for tags.  (The ACR1552U has a second
        slot, for a chip within it: "SAM".)"""
        size = ctypes.c_ulong()
        try:
            self._call("ListReaders", self.context, None, None,
                       ctypes.byref(size))
            names = ctypes.create_string_buffer(size.value + 1)
            self._call("ListReaders", self.context, None, names,
                       ctypes.byref(size))
        except PcscError as e:
            if e.code in NO_READERS_CODES:
                return []
            raise
        return [n for n in names.raw[:size.value].split(b"\0")
                if n and b"SAM" not in n]

    def wait(self, states, timeout):
        """Waits up to so many s for a change of {reader: its state}, and
        returns the states then."""
        rows = (_ReaderState * len(states))()
        for row, (name, state) in zip(rows, states.items()):
            row.name, row.current = name, state
        try:
            self._call("GetStatusChange", self.context,
                       ctypes.c_ulong(int(timeout * 1000)), rows,
                       ctypes.c_ulong(len(rows)))
        except PcscError as e:
            if e.code != TIMEOUT_CODE:
                raise
            return dict(states)
        return {row.name: row.event & ~STATE_CHANGED for row in rows}

    def connect(self, reader):
        """The tag at a reader, shared with whoever else asks it."""
        return Card(self, reader)


class Card:
    def __init__(self, pcsc, reader):
        self.pcsc, self.handle = pcsc, ctypes.c_long()
        protocol = ctypes.c_ulong()
        pcsc._call("Connect", pcsc.context, ctypes.c_char_p(reader),
                   ctypes.c_ulong(2), ctypes.c_ulong(3),
                   ctypes.byref(self.handle), ctypes.byref(protocol))
        self.request = _IoRequest(protocol.value, ctypes.sizeof(_IoRequest))

    def transmit(self, command):
        answer = ctypes.create_string_buffer(264)
        size = ctypes.c_ulong(len(answer))
        self.pcsc._call("Transmit", self.handle, ctypes.byref(self.request),
                        ctypes.c_char_p(bytes(command)),
                        ctypes.c_ulong(len(command)), None, answer,
                        ctypes.byref(size))
        return answer.raw[:size.value]

    def close(self):
        try:
            self.pcsc._call("Disconnect", self.handle, ctypes.c_ulong(0))
        except PcscError:
            pass


# --- a tag at the reader ----------------------------------------------------

BLOCK = 4               # bytes
BLOCKS_MAX = 256        # what the number of a block can say


def read_block(card, number):
    """A block of an NFC-V tag, or None if it does not answer that."""
    answer = card.transmit([0xff, 0xfb, 0x00, 0x00, 0x02, 0x20, number])
    if len(answer) != BLOCK + 2 or answer[-2:] != b"\x90\x00":
        return None
    return answer[:-2]


def read_tag(card):
    """What the tag says, see decode.  It is read only as far as it has to be:
    the filament comes first, and then a part for the writes of a printer."""
    memory = read_block(card, 0)
    if memory is None:
        raise Again(NOT_OPENPRINTTAG)
    # (its size, in the third byte; 0: a larger one, which says it elsewhere)
    blocks = min(memory[2] * 2 or BLOCKS_MAX, BLOCKS_MAX)
    for number in range(1, blocks):
        # (twice: a spool in somebody's hand)
        block = read_block(card, number) or read_block(card, number)
        if block is None:
            raise Again(UNREADABLE)
        memory += block
        if number % 8 == 7:
            try:
                return decode(memory)
            except Cut:
                pass
    try:
        return decode(memory)
    except Cut:
        # (all of it was read, and what it begins does not end)
        raise TagError(NOT_OPENPRINTTAG)


class Reader(threading.Thread):
    """Watches the reader for as long as the program runs: it can be plugged
    in and pulled out, and pcscd can be installed or started again meanwhile.

    on_state(state) is called when that is another one (READY, NO_READER,
    NO_SERVICE, DENIED), and on_tag(tag, problem) once for each tag that is
    put to it: what it says (see decode), or None and why not.  Both in this
    thread.  A tag that lies there when the reader or this program starts is
    not one that somebody holds to it: it counts when it is put there again."""
    AGAIN = 10.             # s until pcscd is tried again
    LOOK = 1.               # s between two looks for readers
    # s before each try at a tag: one that comes near does not answer at once
    TRIES = (0.1, 0.3, 0.5, 0.7, 1., 1.)
    BACK = 1.5              # s a tag may be away between two tries
    SAME = 2.               # s: a tag that was away for less was never away

    def __init__(self, on_state, on_tag, pcsc=Pcsc):
        threading.Thread.__init__(self, name="nfc_reader", daemon=True)
        self.on_state, self.on_tag, self.pcsc = on_state, on_tag, pcsc
        self.state, self.ending = None, threading.Event()
        # What was read last, and when that was still there
        self.last, self.seen = None, 0.

    def stop(self):
        self.ending.set()

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.on_state(state)

    def run(self):
        while not self.ending.is_set():
            pcsc = None
            try:
                pcsc = self.pcsc()
                self._watch(pcsc)
            except PcscError as e:
                self._set(DENIED if e.code == DENIED_CODE else
                          NO_SERVICE if e.code in NO_SERVICE_CODES
                          else NO_READER)
                logging.debug("NFC reader: %s", e)
            except Exception:
                logging.exception("the NFC reader")
                self._set(NO_READER)
            finally:
                if pcsc is not None:
                    pcsc.close()
            self.ending.wait(self.AGAIN)

    def _watch(self, pcsc):
        states = {}
        while not self.ending.is_set():
            names = pcsc.readers()
            self._set(READY if names else NO_READER)
            if not names:
                states = {}
                self.ending.wait(self.LOOK)
                continue
            # (one that is new: as it is now, whatever lies on it)
            new = {n: STATE_UNAWARE for n in names if n not in states}
            if new:
                states.update(pcsc.wait(new, 0.))
            states = {n: states[n] for n in names}
            before, states = states, pcsc.wait(states, self.LOOK)
            for name in names:
                # (pcscd counts what comes and goes in the upper half of a
                # state: it may have been another one between two looks)
                if states[name] & STATE_PRESENT and (
                        not before[name] & STATE_PRESENT
                        or before[name] >> 16 != states[name] >> 16):
                    states[name] = self._tag(pcsc, name)
                elif states[name] & STATE_PRESENT:
                    self.seen = time.monotonic()

    def _back(self, pcsc, name):
        """The state of the reader with a tag at it, or after BACK s without
        one.  A tag that is lost while it is read is mostly one in somebody's
        hand, and there again a moment later.  And pcscd says that there is
        none as soon as one command did not reach it, before it has looked."""
        end = time.monotonic() + self.BACK
        state = pcsc.wait({name: STATE_UNAWARE}, 0.)[name]
        while not state & STATE_PRESENT and not self.ending.is_set():
            left = end - time.monotonic()
            if left <= 0.:
                break
            state = pcsc.wait({name: state}, min(left, self.LOOK))[name]
        return state

    def _tag(self, pcsc, name):
        """Reads the tag that was put to a reader, and tells of it.  Returns
        the state of the reader that it was read in."""
        problem, state = UNREADABLE, STATE_UNAWARE
        for wait in self.TRIES:
            if self.ending.wait(wait):
                return state
            state = self._back(pcsc, name)
            if not state & STATE_PRESENT:
                # (gone: that was all there is to read)
                problem = UNREADABLE
                break
            try:
                card = pcsc.connect(name)
                try:
                    tag = read_tag(card)
                finally:
                    card.close()
                now = time.monotonic()
                same = tag == self.last and now - self.seen < self.SAME
                self.last, self.seen = tag, now
                if not same:
                    self.on_tag(tag, None)
                return state
            except Again as e:
                problem = str(e)
            except TagError as e:
                problem = str(e)
                break
            except PcscError as e:
                logging.debug("a tag: %s", e)
                problem = UNREADABLE
        self.last = None
        self.on_tag(None, problem)
        return state


def main():
    logging.basicConfig(level=logging.DEBUG, format="%(message)s")
    said = {READY: "The reader is ready: hold a spool to it.",
            NO_READER: "No reader is plugged in.",
            NO_SERVICE: "The service pcscd does not run: sudo "
                        "~/klipper/coreone/host/nfc-reader.sh install",
            DENIED: "This user may not use the reader: sudo "
                    "~/klipper/coreone/host/nfc-reader.sh install"}
    def tag(tag, problem):
        print("Nothing: %s" % (problem,) if tag is None else
              "%(type)s, %(vendor)s, %(name)s, %(color)s" % tag, flush=True)
    class Second(Reader):
        # The bridge reads the same tag, and the commands of two programs take
        # turns: this one begins when the bridge is done, or each would take
        # twice as long
        TRIES = (1.5,) + Reader.TRIES[1:]
    Second(lambda state: print(said[state], flush=True), tag).start()
    try:
        while True:
            time.sleep(1.)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
