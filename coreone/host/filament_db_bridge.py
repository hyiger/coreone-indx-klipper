#!/usr/bin/env python3
# Filament DB to Moonraker: the owner's filament inventory for Dockside and
# whatever else talks to Moonraker, without reaching Filament DB itself.
#
# A Moonraker agent (its "extensions" component): it connects to
# Moonraker's Unix socket and answers, for any client of Moonraker,
#
#   server.extensions.request {"agent": "filament_db", "method": ...}
#
#   status      whether Filament DB is switched on, and answers
#   inventory   the filaments that have spools, with the spools, as
#               {"refresh": true}: read from Filament DB first
#   refresh     read Filament DB now, then the status
#   switch      {"on": true|false}: switch Filament DB on or off, as
#               "filament-db.sh on" and "off" do
#   connect     {"connection_string": "mongodb+srv://..."}: the database
#               it connects to; it is kept for Filament DB alone and never
#               given out again (status says only whether there is one)
#   forget      switch it off and delete the connection string
#   record      {"on": true|false}: record the filament that each print used
#               in Filament DB, or not (off at first).  It counts at once;
#               "saved": false in the record part of a status says that
#               Moonraker did not keep it yet, and a restart of this bridge
#               would bring back the one before: it is saved again until
#               Moonraker takes it, which the event "state" then tells
#
# and tells them of a change with an agent event ("state", "inventory",
# "recorded").  Filament DB is read with GET, and only while its owner has it
# switched on (coreone/host/filament-db.sh on).  What was read last is kept
# in Moonraker's database (namespace "filament_db", key "inventory") and
# given out, marked as stale, while Filament DB does not answer.
#
# Klipper gets the spools of it too (printer.filament_stock.set, see
# klippy/extras/filament_stock.py), for a load that is started at the
# printer's own screen: after each change, and each time that Klipper starts.
# While Filament DB is off it gets an empty list.  A Klipper that does not
# know that request does without.
#
# With an NFC reader (coreone/host/nfc-reader.sh, nfc_reader.py) it also
# gives Klipper the spool that somebody holds to it, for a load that asks for
# its filament (printer.filament_stock.scan): the spool of the inventory with
# the number that is on the tag, or what the tag says of its filament when
# there is none, or no Filament DB.  Whether there is a reader is in the
# status, as nfc: "ready", "no_reader", "no_service" (no pcscd), "denied" or
# null (this bridge was started without).
#
# A connection string that changed counts once Filament DB runs with it.
# systemd says when: another instance of the service than the one that ran
# when the change was seen, or one that began after the file was written, to
# the microsecond.  Until then nothing is read, given out or recorded, also
# while systemd does not say (it is asked again).  Seen once, it holds as long
# as the file stays, and is kept with the inventory: a start of this bridge
# with the same file does not wait.  Where Filament DB is not this service (no
# systemd, or no such unit) nothing can say it: the string that is there when
# this bridge starts counts, and one that changes later counts when Filament
# DB and then this bridge were started again.
#
# The one thing written to Filament DB is the record of a print, and only
# with "record" on: at the end of a print, POST /api/print-history with the
# grams that each tool used, each on the spool of Filament DB that the tool
# has (printer.filaments.slots).  Filament DB takes them off those spools; it
# can be undone there (deleting the print).  The grams are what Klipper
# counted that each tool fed (printer.indx_toolchanger.extruded, start to
# end), with the density of the filament in Filament DB.  Every usage names
# its spool, and only a spool that is in the inventory: nothing is ever made
# in Filament DB (a usage without a spool can make one there).  A tool is
# left out when its spool is not known, or changed during the print (one
# that ran out did not: it is charged for what it fed).  Only a
# print that started with "record" on, and during which it was not switched
# off, is recorded.  A record that Filament DB does not take yet waits in
# Moonraker's database (key "record") and goes when it answers; one that was
# sent and whose answer was lost is first looked up in the print history as it
# was sent, also when a spool of it was retired since.  A record, one that
# waits or one that is done, is told from that of every other print by
# Moonraker's number of its job together with the time of its start
# (same_print): Moonraker gives a number out again once the newest jobs of
# its history were deleted.
#
#   filament_db_bridge.py [--socket <Moonraker's socket>] [--url <Filament DB>]
#
# coreone/host/filament-db.sh install makes it a service.
import argparse, asyncio, collections, datetime, hashlib, hmac, http.client
import json, logging, os, random, re, subprocess, time
import urllib.error, urllib.parse, urllib.request
import nfc_reader

AGENT = "filament_db"
VERSION = "1"
NAMESPACE = "filament_db"
KEY = "inventory"
# What can go wrong with an answer of Filament DB, short of a status: no
# answer, one that is cut off (http.client.IncompleteRead), one that is no
# JSON.  None of it ends the bridge.
NET_ERRORS = (OSError, ValueError, http.client.HTTPException)
POLL = 300          # s between reads of Filament DB while it answers
RETRY = (15, 300)   # s after a read that failed: first, at most
SWITCH_CHECK = 10   # s between looks at the switch
TIMEOUT = 20        # s for an answer of Filament DB
SERVICE_TIMEOUT = 60    # s that Moonraker gets to start, stop or restart it
SERVICE = "filament-db"   # what Moonraker starts and stops (coreone/host/filament-db.sh)
# s that the time of a file can be before the change of it: it is that of the
# kernel's last tick (100 or more in a second)
FILE_TICK = 0.01
# The most bytes of one message of Moonraker (its own limit for this socket)
MESSAGE_MAX = 20 * 1024 * 1024
# What a connection string of MongoDB is, as filament-db.sh takes it
CONNECTION_RE = re.compile(r"^mongodb(\+srv)?://\S+$")
CONNECTION_MAX = 2048
LABEL_MAX = 200     # what Filament DB takes as the label of a print, see cut()
KEEP = 3600         # s: the same inventory is kept again after this long
SCAN_READ = 6       # s that a scan waits for a new read of Filament DB
# Characters of a name on a tag that may have been cut off there: Filament DB
# writes 31, and the specification of OpenPrintTag allows 63
TAG_CUTS = (31, 63)
RECORD_KEY = "record"
RECORD_MIN_MM = 0.5     # less than this through a tool: it was not used
RECORD_WAIT = 7 * 86400  # s that a record waits for Filament DB at most
RECORD_DONE = 50        # the prints that are remembered as recorded
# The most of its print history that Filament DB gives in one answer (newest
# first by startedAt; it has no pages)
HISTORY_LIMIT = 1000
# Answers of Filament DB to a record that say "not now": it waits
RECORD_LATER = (408, 409, 425, 429, 502, 503, 504)
FILAMENT_DIAMETER = 1.75  # mm, if Klipper does not say
# A print whose database is not known goes to none (#301)
NO_DB = "it is not known which Filament DB was connected when it started"


# --- the inventory, out of Filament DB's list ------------------------------

def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

def make_inventory(rows, locations):
    """The filaments of GET /api/filaments that have a spool in use, each with
    those spools.  A template (a filament with variants) holds no stock and
    is left out, as are retired spools.  What a variant leaves empty is its
    template's (Filament DB's list mostly gives it resolved already)."""
    by_id = {r.get("_id"): r for r in rows if isinstance(r, dict)}
    places = {l.get("_id"): l.get("name") for l in locations
              if isinstance(l, dict)}
    items, without = [], 0
    for r in rows:
        if not isinstance(r, dict) or r.get("hasVariants"):
            continue
        parent = by_id.get(r.get("parentId")) or {}
        def field(k):
            v = r.get(k)
            return parent.get(k) if v is None else v
        tare = _num(field("spoolWeight"))
        spools = []
        for s in r.get("spools") or []:
            if not isinstance(s, dict) or s.get("retired"):
                continue
            gross = _num(s.get("totalWeight"))
            left = None
            if gross is not None and tare is not None:
                left = max(0, round(gross - tare))
            spools.append({
                "id": s.get("_id"),
                "instance_id": s.get("instanceId") or None,
                "label": s.get("label") or "",
                "weight_g": gross,
                "left_g": left,
                "location": places.get(s.get("locationId")),
            })
        if not spools:
            without += 1
            continue
        items.append({
            "id": r.get("_id"),
            "name": r.get("name") or "",
            "vendor": field("vendor") or "",
            "type": field("type") or "",
            "color": field("color"),
            "parent_id": r.get("parentId"),
            "spool_weight_g": tare,
            "net_weight_g": _num(field("netFilamentWeight")),
            "density": _num(field("density")),
            "spools": spools,
        })
    items.sort(key=lambda x: (x["type"].lower(), x["vendor"].lower(),
                              x["name"].lower()))
    return items, without


def make_stock(items):
    """The spools of an inventory as Klipper takes them (one entry each).
    (The kept one may be of another version of this bridge: what it does not
    have is None.)"""
    return [{"spool_id": s.get("id"), "filament_id": x.get("id"),
             "type": x.get("type"), "vendor": x.get("vendor"),
             "name": x.get("name"), "color": x.get("color"),
             "left_g": s.get("left_g")}
            for x in items for s in x.get("spools") or []]


def match_tag(items, tag):
    """What an inventory knows of a tag (nfc_reader.decode), as Klipper takes
    it: the spool that has its number, or else the filament that is called
    the same, or else what the tag itself says.  A spool is never guessed: the
    grams of a print go to it.  So a number that several of them have says no
    spool, but their filament if it is one."""
    number = tag["instance_id"].lower()
    have = [(item, sp) for item in items for sp in item.get("spools") or []
            if number and (sp.get("instance_id") or "").lower() == number]
    if len(have) == 1:
        return {"match": "spool", "spool": make_stock(
            [dict(have[0][0], spools=[have[0][1]])])[0]}
    def words(text):
        return " ".join((text or "").split()).lower()
    def called(text, tagged, cut):
        return words(text) == tagged or (
            cut and len(tagged) in TAG_CUTS and words(text).startswith(tagged))
    name, vendor, same = words(tag["name"]), words(tag["vendor"]), []
    # (as it is written there, or else as far as the tag has it)
    for cut in (False, True):
        same = same or [x for x in items if name and vendor
                        and called(x.get("name"), name, cut)
                        and called(x.get("vendor"), vendor, cut)]
    if have:
        logging.warning("NFC: %d spools of the inventory have the number of "
                        "this tag, so none is chosen", len(have))
        if all(item is have[0][0] for item, sp in have):
            same = [have[0][0]]
    if len(same) == 1:
        spool = make_stock([dict(same[0], spools=[{}])])[0]
        return {"match": "filament", "spool": spool}
    return {"match": None, "spool": {
        k: tag[k] for k in ("type", "vendor", "name", "color")}}


# --- what a print used ----------------------------------------------------------

def same_print(a, b):
    """Whether two notes of a print ({"job": Moonraker's number of it,
    "started": the time of its start, ...}: a record that waits, one of
    those that are done) are of the same print.  The number alone does not
    say that: Moonraker counts on from the newest job that its history has,
    so after that one was deleted there (or all of them) the next print gets
    a number that an earlier one had.  (What an older bridge kept as done is
    the number alone, a text: of no print that comes now.)"""
    return (isinstance(a, dict) and isinstance(b, dict)
            and a.get("job") == b.get("job")
            and a.get("started") == b.get("started"))


def usage_of(start, end, items, diameter=FILAMENT_DIAMETER):
    """What each tool used between two readings of Klipper (start and end of
    a print: {"id", "extruded": [mm per tool], "slots": [{"spool_id", ...}]}),
    on the spools of the inventory.  Returns the usages and why tools that
    fed filament are left out."""
    if not start.get("id") or start.get("id") != end.get("id"):
        return [], ["Klipper started again during the print: what the tools "
                    "fed is not known"]
    spools = {}
    for item in items:
        for sp in item.get("spools") or []:
            spools[sp.get("id")] = (item, sp)
    area = 3.141592653589793 * (diameter / 2.) ** 2
    usage, skipped = [], []
    e0, e1 = start.get("extruded") or [], end.get("extruded") or []
    s0, s1 = start.get("slots") or [], end.get("slots") or []
    for tool in range(min(len(e0), len(e1))):
        mm = (_num(e1[tool]) or 0.) - (_num(e0[tool]) or 0.)
        if mm < RECORD_MIN_MM:
            continue
        a = (s0[tool] if tool < len(s0) else None) or {}
        b = (s1[tool] if tool < len(s1) else None) or {}
        spool_id = a.get("spool_id")
        if not spool_id:
            skipped.append(f"T{tool}: no spool of Filament DB")
            continue
        # (also a spool that was changed and put back, or one whose
        # filament was pulled out and pushed in again: [filaments] counts)
        # What was taken out once and is empty since - a print cancelled at the
        # prompt of its M600, or a spool that ran out while a joined tool
        # went on - fed all of it from that spool.  (Filament that leaves
        # its sensor is not counted: a spool that ran out is as it was
        # until its tool is forgotten, after the print.)
        emptied = (b.get("material") == "---" and not b.get("spool_id")
                   and b.get("changes") == (_num(a.get("changes")) or 0) + 1)
        if not emptied and (b.get("spool_id") != spool_id
                            or a.get("changes") != b.get("changes")):
            skipped.append(f"T{tool}: its spool changed during the print")
            continue
        found = spools.get(spool_id)
        if found is None:
            skipped.append(f"T{tool}: its spool is not in Filament DB "
                           "(deleted or retired)")
            continue
        item, sp = found
        density = item.get("density")
        if not density or density <= 0:
            skipped.append(f"T{tool}: Filament DB has no density for "
                           f"{item.get('name') or 'its filament'}")
            continue
        grams = round(mm * area / 1000. * density, 1)
        if grams < 0.1:
            continue
        usage.append({"tool": tool, "filamentId": item["id"], "spoolId": spool_id,
                      "grams": grams, "mm": round(mm, 1),
                      "label": " ".join(x for x in (item.get("name"),
                                                     sp.get("label")) if x)})
    return usage, skipped


def cut(text, most):
    """The text up to "most" characters as Filament DB counts them (as
    JavaScript does: one beyond U+FFFF is two), and none of them in half."""
    units = text.encode("utf-16-le", "replace")[:2 * most]
    return units.decode("utf-16-le", "ignore")


def record_body(rec, printer):
    """The POST of /api/print-history for a record that waits (printer: the
    id of this printer, see record_mark)."""
    tools = ", ".join(f"T{u['tool']} {u['grams']:g} g" for u in rec["usage"])
    body = {
        "jobLabel": cut(os.path.basename(rec.get("file") or "") or "print",
                        LABEL_MAX),
        "source": "other",
        "notes": f"{mark_of(rec, printer)}: {tools}",
        "usage": [{"filamentId": u["filamentId"], "spoolId": u["spoolId"],
                   "grams": u["grams"]} for u in rec["usage"]],
    }
    started = _started_at(rec.get("started"))
    if started:
        body["startedAt"] = started
    return body


def _started_at(started):
    """The start of a print as it is sent: an ISO time, to the second.  None
    if Moonraker did not say when it started."""
    if not _num(started):
        return None
    return datetime.datetime.fromtimestamp(
        started, datetime.timezone.utc).isoformat(timespec="seconds")


def _time_of(text):
    """Seconds of an ISO time of Filament DB, or None."""
    try:
        t = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return t.timestamp()


def _history_row(r):
    """Whether r is a record of Filament DB's print history: what the lookup
    of a record reads, and what every record has (notes may be missing)."""
    return (isinstance(r, dict) and isinstance(r.get("_id"), str)
            and isinstance(r.get("startedAt"), str)
            and isinstance(r.get("usage"), list)
            and isinstance(r.get("notes", ""), (str, type(None))))


def record_mark(job, started, printer):
    """What the record of a print starts with in Filament DB: the id of this
    printer (Moonraker's job ids are of one printer, and printers can share
    a Filament DB), the job id, and the start of the print, as a job id
    comes again after jobs were deleted in Moonraker (see same_print).  With
    no start it is the job alone."""
    at = _started_at(started)
    return (f"Recorded by the printer {printer} (Moonraker job {job}"
            + (f", started {at})" if at else ")"))


def mark_of(rec, printer):
    """The mark of a record that waits: it is kept with it, so that the
    record is looked up in Filament DB by what it was sent with.  One that a
    bridge before this made has none kept, and was sent with the job alone."""
    return rec.get("mark") or record_mark(rec["job"], None, printer)


def new_printer_id():
    return "%08x" % (random.SystemRandom().getrandbits(32),)
# --- whether Moonraker writes every request to its log ----------------------

def moonraker_logs_requests(proc="/proc"):
    """True when Moonraker runs with -v (--verbose): it then writes every
    request it gets, with its parameters, to moonraker.log, a connection
    string too (it leaves out only its own passwords).  None when it is not
    found.  It writes a request when it gets it, before this bridge sees it:
    so a client has to know this before it sends one (status gives it)."""
    try:
        pids = [d for d in os.listdir(proc) if d.isdigit()]
    except OSError:
        return None
    for pid in pids:
        try:
            with open(os.path.join(proc, pid, "cmdline"), "rb") as f:
                argv = [a.decode("utf-8", "replace")
                        for a in f.read().split(b"\0") if a]
        except OSError:
            continue
        # python -m moonraker [its options], or .../moonraker.py [its options]
        start = None
        for i, a in enumerate(argv):
            if (a == "moonraker" and i and argv[i - 1] == "-m") \
                    or a.endswith("/moonraker.py") or a == "moonraker.py":
                start = i + 1
                break
        if start is None:
            continue
        for a in argv[start:]:
            if a == "--verbose" or re.match(r"^-[a-z]*v[a-z]*$", a):
                return True
        return False
    return None


# --- Moonraker, over its Unix socket ---------------------------------------

class Moonraker:
    """JSON-RPC both ways: requests of this agent to Moonraker, and those
    that Moonraker passes on from its clients."""
    def __init__(self, path, handler):
        self.path, self.handler = path, handler
        self.writer, self.pending, self.next_id = None, {}, 1
        self.notify = None      # (method, params) of a notification

    async def connect(self):
        reader, self.writer = await asyncio.open_unix_connection(
            self.path, limit=MESSAGE_MAX)
        self.reader_task = asyncio.ensure_future(self._read(reader))

    def connected(self):
        return self.writer is not None and not self.reader_task.done()

    async def _read(self, reader):
        try:
            while True:
                data = await reader.readuntil(b"\x03")
                try:
                    msg = json.loads(data[:-1].decode("utf-8"))
                except ValueError:
                    logging.warning("Moonraker sent what is no JSON")
                    continue
                if not isinstance(msg, dict):
                    continue
                if "method" in msg:
                    if "id" in msg:
                        asyncio.ensure_future(self._answer(msg))
                    if self.notify is not None:
                        asyncio.ensure_future(self.notify(msg["method"],
                                                          msg.get("params")))
                    continue
                fut = self.pending.pop(msg.get("id"), None)
                if fut is not None and not fut.done():
                    if "error" in msg:
                        fut.set_exception(MoonrakerError(msg["error"]))
                    else:
                        fut.set_result(msg.get("result"))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                OSError) as e:
            # (whatever ends it: the bridge connects again)
            logging.info("the connection to Moonraker ended: %s",
                         type(e).__name__)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("Moonraker went away"))
            self.pending.clear()
            self.close()
            self.writer = None

    async def _answer(self, msg):
        try:
            result = await self.handler(msg["method"], msg.get("params"))
            out = {"jsonrpc": "2.0", "result": result, "id": msg["id"]}
        except UnknownMethod as e:
            out = {"jsonrpc": "2.0", "id": msg["id"],
                   "error": {"code": -32601, "message": str(e)}}
        except BridgeError as e:
            out = {"jsonrpc": "2.0", "id": msg["id"],
                   "error": {"code": 400, "message": str(e)}}
        except Exception as e:
            logging.exception("answering %s", msg.get("method"))
            out = {"jsonrpc": "2.0", "id": msg["id"],
                   "error": {"code": -32000, "message": str(e)}}
        await self._send(out)

    async def _send(self, obj):
        if self.writer is None:
            raise ConnectionError("not connected to Moonraker")
        self.writer.write(json.dumps(obj).encode() + b"\x03")
        await self.writer.drain()

    async def call(self, method, params=None, timeout=30):
        fut = asyncio.get_running_loop().create_future()
        rid, self.next_id = self.next_id, self.next_id + 1
        self.pending[rid] = fut
        msg = {"jsonrpc": "2.0", "method": method, "id": rid}
        if params is not None:
            msg["params"] = params
        try:
            await self._send(msg)
            return await asyncio.wait_for(fut, timeout)
        finally:
            # (whatever became of it: an answer that comes later is for
            # nobody.  The reader took it out already if one came)
            self.pending.pop(rid, None)

    def close(self):
        if self.writer is not None:
            self.writer.close()


class MoonrakerError(Exception):
    def __init__(self, err):
        super().__init__(err.get("message") if isinstance(err, dict) else err)
        self.code = err.get("code") if isinstance(err, dict) else None


# What a request to Moonraker can end with, short of an answer: an error, no
# answer in time, or a connection that is gone, in whichever way
MR_ERRORS = (MoonrakerError, OSError, asyncio.TimeoutError)


def nothing_kept(e):
    """Whether an error of server.database.get_item says that nothing is kept
    under that key, or one of a request to Klipper that it has no such request.
    Moonraker answers 404 over HTTP, and over JSON-RPC - its Unix socket, which
    this bridge uses - it turns that 404 into -32601 (moonraker/common.py).  Any
    other error is no answer."""
    return e.code in (404, -32601)


class UnknownMethod(Exception):
    pass


# The service of Filament DB as systemd has it: "instance" is another one at
# each start ("" while it does not run), and "began" is when that start began,
# before it read the connection string (s)
Run = collections.namedtuple("Run", ("instance", "began"))
# (Filament DB is not this service here: nothing says when it started)
NO_SERVICE = Run(None, None)


def run_of(text):
    """The Run in an answer of systemctl show, or None: it does not say."""
    props = dict(line.split("=", 1) for line in text.splitlines()
                 if "=" in line)
    state, at = props.get("ActiveState"), props.get("InactiveExitTimestamp")
    if props.get("LoadState") == "not-found" and not at:
        return NO_SERVICE
    if state in ("inactive", "failed"):
        return Run("", None)
    instance = props.get("InvocationID") or at
    if not state or not instance:
        return None
    m = re.fullmatch(r"\w+ (\S+) (\S+\.\d{6}) UTC", at or "")
    try:
        began = m and datetime.datetime.fromisoformat(
            f"{m.group(1)}T{m.group(2)}+00:00").timestamp()
    except ValueError:
        began = None
    return Run(instance, began)


def service_run(booted="/run/systemd/system"):
    """The Run of the service of Filament DB now, NO_SERVICE, or None when
    systemd does not say (which is no answer: it is asked again)."""
    if not os.path.isdir(booted):       # (as sd_booted(3) tells it)
        return NO_SERVICE
    try:
        r = subprocess.run(
            ["systemctl", "show", SERVICE, "--timestamp=us+utc", "--property="
             "LoadState,ActiveState,InvocationID,InactiveExitTimestamp"],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return run_of(r.stdout) if r.returncode == 0 else None


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _write_secret(path, data):
    """For nobody else to read, and whole or not at all: nothing of it is left
    in another file."""
    new = path + ".new"
    # (one that is there may be for others to read)
    _remove(new)
    try:
        fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(new, path)
    except BaseException:
        _remove(new)
        raise


class BridgeError(Exception):
    pass


class HistoryUnreadable(Exception):
    """An answer of the print history that is not a list of records."""


# --- the bridge ---------------------------------------------------------------

def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="seconds")


class Bridge:
    def __init__(self, socket_path, url, switch, reader=None):
        self.url, self.switch = url.rstrip("/"), switch
        self.etc = os.path.dirname(switch)
        self.connection = os.path.join(self.etc, "connection.env")
        self.mr = Moonraker(socket_path, self.handle)
        self.mr.notify = self.notified
        self.items, self.fetched_at, self.without = [], None, 0
        self.digest = None
        self.state = "off"          # off, connecting, answering, unreachable
        self.error = None
        self.fresh = False          # the items were read in this run, last time
        self.cache_loaded = False
        self.next_read = 0.
        self.failures = 0
        self.reading = None
        self.kept = 0.
        self.service_run = service_run    # (a stand-in in the tests)
        self.kept_digest = None     # (of what is in Moonraker's database: a save that failed is no save)
        # (what Klipper was given last, None: it has to be given again; when
        # to try that once more after a fault, and how long to wait then)
        self.stock_given, self.stock_again, self.stock_wait = None, None, 0
        # The NFC reader (a class as nfc_reader.Reader, or None: without one),
        # what it is now, what Klipper was told of it last (None: it has to be
        # told again), and the number of the last tag: only that one counts
        self.reader, self.nfc = reader, None
        self.nfc_given, self.scans = None, 0
        # The record of used filament (Moonraker's database, key "record")
        self.rec = {"on": False, "started": None, "pending": [], "last": None,
                    "done": [], "printer": new_printer_id()}
        # (until what is kept of the record was read: nothing of it is
        # changed, nor written over in Moonraker's database)
        self.record_loaded = False
        # (counts the turns of the record switch: a print start that came
        # before one, and was not read yet, is not used, #281, #330)
        self.record_turn = 0
        # (the saves of the record, counted: how many were sent, the newest
        # one that Moonraker took, and whether one failed that the loop has
        # to make good, #356)
        self.record_saves = self.record_saved = 0
        self.record_failed = False
        self.recording = asyncio.Lock()
        # (the notifications of prints, one at a time and in the order they
        # came: a short print does not end before its start was read)
        self.lifecycle = asyncio.Lock()
        self.turn = 0       # counts the switches: a read of before one is not used
        # (switch, connect and forget one at a time: each ends what it
        # started, the service included, before the next one begins)
        self.switching = asyncio.Lock()
        # (the connection string as it was when the inventory was read: one
        # that filament-db.sh connect changed is a new database too)
        self.conn_stamp = self._conn_stamp()
        # (whether Filament DB was seen to run with that string: true from
        # then on, as each later start has it too; without a file there is
        # none to wait for.  Whether it changed in this run, and the instance
        # that ran then, None: not known, see _not_adopted)
        self.adopted = self.conn_stamp is None
        self.changed, self.before = False, None

    # what clients ask
    def status(self):
        on = self.state != "off"
        return {
            "enabled": on,
            "state": self.state,
            "error": self.error,
            "stale": on and not self.fresh,
            "fetched_at": self.fetched_at,
            "filaments": len(self.items) if on else 0,
            "spools": sum(len(x["spools"]) for x in self.items) if on else 0,
            "filaments_without_spools": self.without if on else 0,
            # (the switch can be used: filament-db.sh install was run)
            "installed": os.path.isdir(self.etc) and os.access(self.etc, os.W_OK),
            "connection": self._has_connection(),
            "record": {"on": bool(self.rec["on"]),
                       "pending": len(self.rec["pending"]),
                       "printing": self.rec["started"] is not None,
                       "last": self.rec["last"],
                       # (false: it is as said here, but a restart of this
                       # bridge would bring back the one before)
                       "saved": not self._record_unsaved()},
            "nfc": self.nfc,
            # (then a connection string sent through Moonraker would be in
            # its log: a client does not send one, filament-db.sh connect does
            # it over SSH)
            "moonraker_logs_requests": moonraker_logs_requests(),
        }

    def _conn_stamp(self):
        """Which connection file it is (a new one at each connect, and at
        each edit): its inode and time, nothing of what is in it."""
        try:
            st = os.stat(self.connection)
        except OSError:
            return None
        return [st.st_ino, st.st_mtime_ns]

    def _has_connection(self):
        try:
            return os.path.getsize(self.connection) > 0
        except OSError:
            return False

    async def handle(self, method, params):
        if method == "status":
            return self.status()
        if method == "refresh":
            if self.state != "off":
                await self.read()
            return self.status()
        if method == "inventory":
            p = params if isinstance(params, dict) else {}
            if p.get("refresh") and self.state != "off":
                await self.read()
            out = self.status()
            out["items"] = self.items if self.state != "off" else []
            return out
        if method == "switch":
            p = params if isinstance(params, dict) else {}
            if not isinstance(p.get("on"), bool):
                raise BridgeError('switch takes {"on": true} or {"on": false}')
            async with self.switching:
                await self._switch(p["on"])
            return self.status()
        if method == "connect":
            p = params if isinstance(params, dict) else {}
            async with self.switching:
                await self._connect_to(p.get("connection_string"))
            return self.status()
        if method == "forget":
            async with self.switching:
                # (the string first: whatever happens to the switch, it is gone)
                _remove(self.connection + ".old")
                _remove(self.connection + ".new")
                try:
                    os.remove(self.connection)
                except FileNotFoundError:
                    pass
                except OSError as e:
                    raise BridgeError("the connection string was not deleted: "
                                      f"{e.strerror}")
                try:
                    await self._switch(False)
                except BridgeError as e:
                    raise BridgeError(f"the connection string is deleted, but {e}")
            return self.status()
        if method == "record":
            p = params if isinstance(params, dict) else {}
            if not isinstance(p.get("on"), bool):
                raise BridgeError('record takes {"on": true} or {"on": false}')
            if not self.record_loaded:
                raise BridgeError("the record of prints is not read from Moonraker "
                                  "yet: try again in a moment")
            if p["on"] != self.rec["on"]:
                self.record_turn += 1
            self.rec["on"] = p["on"]
            if not p["on"]:
                self.rec["started"] = None
            logging.info("recording used filament: %s", "on" if p["on"] else "off")
            await self._keep_record()
            await self._event("state", self.status())
            return self.status()
        raise UnknownMethod(f"{AGENT} has no method {method}")

    # The switch and the connection, as filament-db.sh has them
    def _installed(self):
        if not (os.path.isdir(self.etc) and os.access(self.etc, os.W_OK)):
            raise BridgeError("Filament DB is not installed on this Raspberry Pi "
                              "(sudo ~/klipper/coreone/host/filament-db.sh install)")

    async def _service(self, verb):
        try:
            await self.mr.call(f"machine.services.{verb}", {"service": SERVICE},
                               SERVICE_TIMEOUT)
        except MR_ERRORS as e:
            raise BridgeError(f"Moonraker did not {verb} Filament DB: {e} (was it "
                              "restarted after the install?)")

    async def _switch(self, on):
        self._installed()
        self.turn += 1
        turn = self.turn
        if on:
            if not self._has_connection():
                raise BridgeError("there is no connection string yet")
            with open(self.switch, "w"):
                pass
            try:
                await self._service("start")
            except BridgeError:
                # (not on, then: else it would start at the next boot; unless
                # a switch after this one decided meanwhile)
                if turn == self.turn:
                    try:
                        os.remove(self.switch)
                    except OSError:
                        pass
                raise
            if turn != self.turn:
                return      # (switched again while it started: that one decides)
            if self.state == "off":
                self.next_read = 0
                await self._set_state("connecting")
        else:
            try:
                os.remove(self.switch)
            except FileNotFoundError:
                pass
            self.fresh, self.error = False, None
            await self._set_state("off")
            await self._service("stop")

    async def _connect_to(self, text):
        self._installed()
        if not isinstance(text, str):
            raise BridgeError("connect takes {\"connection_string\": \"mongodb+srv://...\"}")
        text = text.strip()
        if len(text) > CONNECTION_MAX or not CONNECTION_RE.match(text):
            # (what was sent is not said back: it can hold a password)
            raise BridgeError("that is no connection string of MongoDB: it starts "
                              "with mongodb+srv:// or mongodb:// and has no spaces")
        _write_secret(self.connection, f"MONGODB_URI={text}\n".encode())
        logging.info("Filament DB: a new connection string")
        # (a restart that is refused, or whose answer does not come in time,
        # changes nothing here: the string in the file is the one, and what
        # Filament DB answers counts for it only once systemd shows that it
        # started after the file was written, see _not_adopted)
        try:
            await self._new_database(restart=True)
        except BridgeError as e:
            raise BridgeError(f"{e}: the new connection string is kept, and nothing is "
                              "read with it until Filament DB was started with it")

    async def _new_database(self, restart):
        """The connection string changed (by connect, or filament-db.sh
        connect, which restarts the service itself).  Under self.switching."""
        self.turn += 1
        self.conn_stamp = self._conn_stamp()
        self.adopted, self.changed, self.before = False, True, None
        # (what was read is of the database before: not given out, nor kept;
        # the list, fresh and the state change together, before anything
        # waits, so nothing sees "answering" with the list of no database)
        self.items, self.fetched_at, self.without = [], None, 0
        self.digest, self.fresh, self.error = None, False, None
        if self.state != "off":
            await self._set_state("connecting")
        # (the one that runs now may have the string before; whichever comes
        # after it has this one)
        run = await asyncio.to_thread(self.service_run)
        self.before = run and run.instance
        await self._keep()
        if self.state != "off":
            await self._event("inventory", {"filaments": 0})
        if restart and os.path.exists(self.switch):
            await self._service("restart")
        # (the service takes a while to start)
        self.next_read = time.monotonic() + RETRY[0]

    # Filament DB
    def _get(self, path):
        req = urllib.request.Request(self.url + path,
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.load(r)

    async def read(self):
        """Read Filament DB, once at a time, and not while a switch or a new
        connection string is under way (that would read the database before)."""
        if self.reading is None or self.reading.done():
            async with self.switching:
                if self.state == "off" or not os.path.exists(self.switch):
                    return      # (switched off while it waited)
                if self.reading is None or self.reading.done():
                    self.reading = asyncio.ensure_future(self._read(self.turn))
        await asyncio.shield(self.reading)

    async def _not_adopted(self, turn):
        """Why nothing that Filament DB says is taken for the connection
        string in the file, or None when it runs with that one.  A string
        counts once Filament DB was seen to start after it was written,
        whichever way it came (connect, filament-db.sh connect, an edit):
        before, it still answers with the database before."""
        if self._conn_stamp() != self.conn_stamp:
            return "the connection string changed just now"
        if self.adopted:
            return None
        run = await asyncio.to_thread(self.service_run)
        if turn != self.turn:
            return "switched, or connected, meanwhile"
        try:
            st = os.stat(self.connection)
        except OSError:
            return "there is no connection string any more"
        if run is None:
            return ("systemd does not say yet whether Filament DB was started "
                    "with the new connection string")
        if run == NO_SERVICE:
            if self.changed:
                return (f"Filament DB is not the service {SERVICE} here, so "
                        "nothing says whether it was started with the new "
                        "connection string: start it again, and then the "
                        "bridge")
        else:
            # (the time of the change too, not only of what is in it: the new
            # file is written next to the one before, and then takes its place)
            written = max(st.st_mtime, st.st_ctime) + FILE_TICK
            other = self.before is not None and run.instance != self.before
            if self.before is None:
                self.before = run.instance
            if not run.instance or not (other or (
                    run.began is not None and run.began >= written)):
                return ("Filament DB was not started again with the new "
                        "connection string yet: switch it off and on, or sudo "
                        f"systemctl restart {SERVICE}")
        self.adopted = True
        self.kept_digest = False    # (kept with the next read)
        return None

    async def _read(self, turn):
        why = await self._not_adopted(turn)
        if turn != self.turn or self.state == "off":
            return
        if why:
            self.fresh, self.error = False, why
            self.next_read = time.monotonic() + RETRY[0]
            await self._set_state("connecting")
            return
        try:
            rows = await asyncio.to_thread(self._get, "/api/filaments")
            places = await asyncio.to_thread(self._get, "/api/locations")
            if not isinstance(rows, list) or not isinstance(places, list):
                raise ValueError("an answer that this bridge does not know")
            items, without = make_inventory(rows, places)
        except NET_ERRORS + (AttributeError, TypeError) as e:
            # (the last two: a list whose rows are of another shape.  What
            # Filament DB says is not passed on: it could name the database)
            if isinstance(e, urllib.error.HTTPError):
                why = (f"Filament DB answered {e.code}: it does not get to "
                       "its database (the connection string, or the network)")
            elif isinstance(e, (ValueError, http.client.HTTPException,
                                AttributeError, TypeError)):
                why = "Filament DB gave an answer that this bridge does not know"
            else:
                why = "Filament DB does not answer (starting, or not running)"
            if turn != self.turn or self.state == "off":
                return      # (switched meanwhile: this read says nothing of now)
            self.failures += 1
            self.next_read = time.monotonic() + min(
                RETRY[0] * 2 ** (self.failures - 1), RETRY[1])
            self.fresh, self.error = False, why
            await self._set_state("unreachable")
            return
        if turn != self.turn or self.state == "off":
            return
        if self._conn_stamp() != self.conn_stamp:
            # (changed while it was read: it may be of either database, and
            # the loop begins with the new one)
            self.fresh = False
            return
        self.failures, self.fresh, self.error = 0, True, None
        self.next_read = time.monotonic() + POLL
        self.fetched_at, self.without = _now(), without
        digest = hashlib.sha256(json.dumps(items, sort_keys=True)
                                .encode()).hexdigest()
        changed = digest != self.digest
        # (the new list first: a client that hears "answering" gets it)
        self.items, self.digest = items, digest
        await self._set_state("answering")
        # (when what is kept is not this, also after a save that failed, and
        # now and then when nothing changed: the time it was read)
        if digest != self.kept_digest or time.monotonic() - self.kept >= KEEP:
            await self._keep()
        if changed:
            await self._event("inventory", {"filaments": len(items)})

    # Moonraker's database: the inventory for when Filament DB does not answer
    async def _keep(self):
        # (with the connection it was read through: one kept of another
        # database is not given out after a restart)
        value = {"fetched_at": self.fetched_at, "items": self.items,
                 "filaments_without_spools": self.without,
                 "connection": self.conn_stamp, "adopted": self.adopted,
                 "before": self.before}
        try:
            await self.mr.call("server.database.post_item", {
                "namespace": NAMESPACE, "key": KEY, "value": value})
            self.kept, self.kept_digest = time.monotonic(), self.digest
        except MR_ERRORS as e:
            logging.warning("the inventory is not kept in Moonraker: %s", e)
            self.kept_digest = False    # (none that a read gives: kept at the next)

    # Klipper's list of the spools
    async def _give_stock(self):
        items = self.items if self.state != "off" else []
        if self.stock_given != items:
            self.stock_wait = 0
        elif self.stock_again is None or time.monotonic() < self.stock_again:
            return
        # (before it is sent: a Klipper that starts meanwhile gets it again)
        self.stock_given, self.stock_again = items, None
        try:
            await self.mr.call("printer.filament_stock.set",
                               {"spools": make_stock(items)}, 10)
        except MR_ERRORS as e:
            if isinstance(e, MoonrakerError) and nothing_kept(e):
                # (a Klipper of a version without it: asked again when it
                # was started again)
                logging.info("this Klipper takes no list of spools: %s", e)
                return
            # (not taken, or nobody knows: the same list once more, later)
            if not self.stock_wait:
                logging.info("Klipper did not take the list of spools, which "
                             "is tried again: %s", e)
            self.stock_wait = min(max(self.stock_wait * 2, RETRY[0]), RETRY[1])
            self.stock_again = time.monotonic() + self.stock_wait
        except Exception:
            # (a list that nobody can send does not end the bridge)
            logging.exception("the list of spools for Klipper")

    # The NFC reader.  (Its calls come from a thread of its own)
    def _start_reader(self):
        loop, tasks = asyncio.get_running_loop(), set()
        def begin(handler, args):
            # (asyncio itself keeps no task that nobody waits for)
            task = asyncio.ensure_future(handler(*args))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        def later(handler):
            def call(*args):
                try:
                    loop.call_soon_threadsafe(begin, handler, args)
                except RuntimeError:
                    pass        # (the bridge ends)
            return call
        self.reader = self.reader(later(self._nfc_state), later(self._scanned))
        self.reader.start()

    async def _nfc_state(self, state):
        logging.info("NFC reader: %s", state)
        self.nfc = state
        if self.mr.connected():
            await self._give_reader()
            await self._event("state", self.status())

    async def _give_reader(self):
        """Whether there is a reader, to Klipper: its question says so."""
        ready = self.nfc == nfc_reader.READY
        if self.nfc is None or self.nfc_given == ready:
            return
        # (before it is sent, as the list of spools)
        self.nfc_given = ready
        try:
            await self.mr.call("printer.filament_stock.reader",
                               {"ready": ready}, 10)
        except MR_ERRORS as e:
            if not (isinstance(e, MoonrakerError) and nothing_kept(e)):
                self.nfc_given = None       # (again at the next look)

    async def _scanned(self, tag, problem):
        """A tag was held to the reader."""
        self.scans += 1
        scan = self.scans
        # (Klipper counts it now: what asks for a spool after this is not
        # what it is for, however long the rest takes)
        try:
            number = (await self.mr.call("printer.filament_stock.scanning",
                                         {}, 10)).get("number")
        except MR_ERRORS as e:
            if not (isinstance(e, MoonrakerError) and nothing_kept(e)):
                logging.info("Klipper did not take the scan: %s", e)
                return
            number = None       # (a Klipper of a version without it)
        if tag is None:
            logging.info("NFC: a tag that says nothing: %s", problem)
            out = {"problem": problem}
        else:
            out = self._match(tag)
            if out["match"] != "spool" and self.state == "answering":
                # (a spool that was entered just now)
                try:
                    await asyncio.wait_for(self.read(), SCAN_READ)
                except asyncio.TimeoutError:
                    pass
                except Exception:
                    logging.exception("Filament DB: a read for a scan")
                out = self._match(tag)
            logging.info("NFC: a tag, %s", {
                "spool": "a spool of the inventory",
                "filament": "a filament of the inventory, not which spool"
                }.get(out["match"], "none of the inventory"))
        if scan != self.scans:
            return      # (another one was held to it meanwhile)
        if number is not None:
            out["number"] = number
        # (once: a scan that Klipper does not take is made again by hand)
        try:
            await self.mr.call("printer.filament_stock.scan", out, 10)
        except MR_ERRORS as e:
            logging.info("Klipper did not take the scan: %s", e)

    def _match(self, tag):
        return match_tag(self.items if self.state != "off" else [], tag)

    async def _load(self):
        try:
            r = await self.mr.call("server.database.get_item",
                                   {"namespace": NAMESPACE, "key": KEY})
        except MoonrakerError as e:
            if not nothing_kept(e):
                raise       # (not read: again after the next connect)
            r = None        # (none kept yet)
        v = (r or {}).get("value")
        if isinstance(v, dict) and isinstance(v.get("adopted"), bool) \
                and v.get("connection") == self.conn_stamp:
            # (one that a bridge kept before it knew "adopted" says nothing)
            self.adopted, self.before = v["adopted"], v.get("before")
        if isinstance(v, dict) and isinstance(v.get("items"), list) \
                and v.get("connection") != self._conn_stamp():
            logging.info("Filament DB: what is kept is of another connection "
                         "string, not used")
        elif isinstance(v, dict) and isinstance(v.get("items"), list) \
                and self.digest is None:
            self.items = v["items"]
            self.fetched_at = v.get("fetched_at")
            self.without = v.get("filaments_without_spools") or 0
            self.digest = hashlib.sha256(json.dumps(
                self.items, sort_keys=True).encode()).hexdigest()
            self.kept_digest = self.digest
        self.cache_loaded = True

    # The record of used filament
    async def notified(self, method, params):
        if method == "notify_klippy_ready":
            self.stock_given = self.nfc_given = None
            return
        if method != "notify_history_changed" or not isinstance(params, list) \
                or not params or not isinstance(params[0], dict):
            return
        action, job = params[0].get("action"), params[0].get("job")
        if not isinstance(job, dict) or not isinstance(job.get("job_id"), str) \
                or not self.record_loaded:
            return
        # (each notification is a task of its own, started in the order they
        # came; the lock lets them in in that order, for Klipper's readings at
        # the start and the end of a print only: inside it nothing else is
        # waited for, and what is kept, told, worked out and sent comes after
        # it, as steps, so it does not hold up the reading of the next one)
        after = []
        try:
            # (a print belongs to the database that is connected when it
            # starts: its spools are of that one.  So before the lock and
            # Klipper are waited for: another one may be connected meanwhile,
            # #301.  And it is counted only if the record is on as it starts,
            # and is not switched before its start was read, #330)
            db, turn = None, self.record_turn
            if action == "added":
                if not self.rec["on"]:
                    return
                db = self._db_id()
            async with self.lifecycle:
                if action == "added":
                    after = await self._print_started(job, db, turn)
                elif action == "finished":
                    after = await self._print_finished(job)
        except Exception:
            logging.exception("the record of used filament, at %s", action)
        for step in after or []:
            try:
                await step()
            except Exception:
                logging.exception("the record of used filament, at %s", action)

    async def _klipper(self):
        """What Klipper counted per tool, and the spools of the tools."""
        r = await self.mr.call("printer.objects.query", {"objects": {
            "indx_toolchanger": ["extruded", "extruded_id"],
            "filaments": ["slots"], "configfile": ["settings"]}})
        st = (r or {}).get("status") or {}
        tc, fil = st.get("indx_toolchanger") or {}, st.get("filaments") or {}
        ext = ((st.get("configfile") or {}).get("settings") or {}).get("extruder") or {}
        diameter = _num(ext.get("filament_diameter")) or FILAMENT_DIAMETER
        slots = [{"spool_id": (x or {}).get("spool_id"),
                  "filament_id": (x or {}).get("filament_id"),
                  "material": (x or {}).get("material"),
                  "changes": (x or {}).get("changes")}
                 for x in (fil.get("slots") or [])]
        return {"id": tc.get("extruded_id"), "extruded": tc.get("extruded"),
                "slots": slots, "diameter": diameter}

    # (Klipper is read at once at the start and the end of a print, not after
    # a record that is being sent: the tools go on feeding meanwhile.  Both
    # run under self.lifecycle and wait for nothing but Klipper; they give the
    # steps that come after the lock)
    async def _print_started(self, job, db, turn):
        if turn == self.record_turn:
            k = await self._klipper()
        if turn != self.record_turn:
            # (the record was switched off while this start waited for the
            # lock, #330, or while Klipper was read, #281, and maybe on again:
            # this print is not counted)
            logging.info("print %s started: not counted, the record was "
                         "switched meanwhile", job["job_id"])
            return []
        if k["id"] is None or not isinstance(k["extruded"], list):
            self._last(job, "nothing", "this Klipper does not count the "
                       "filament per tool (printer.indx_toolchanger.extruded)")
            return [self._keep_record]
        self.rec["started"] = dict(k, job=job["job_id"], file=job.get("filename"),
                                   started=_num(job.get("start_time")), db=db)
        logging.info("print %s started: counting its filament", job["job_id"])
        return [self._keep_record]

    async def _print_finished(self, job):
        start, self.rec["started"] = self.rec["started"], None
        if not self.rec["on"]:
            return [self._keep_record]
        # (by the number alone: a start that is read replaces the one that
        # is kept, so a number that comes again, see same_print, finds the
        # start of its own print here)
        if start is None or start.get("job") != job["job_id"]:
            self._last(job, "nothing", "the bridge did not see this print start")
            return self._told(self.rec["last"])
        if not start.get("db"):
            # (no connection string then: not on the spools of a database
            # that was connected later, #301)
            self._last(job, "nothing", NO_DB)
            logging.info("print %s is not recorded: %s", job["job_id"], NO_DB)
            return self._told(self.rec["last"])
        try:
            end = await self._klipper()
        except MR_ERRORS:
            self._last(job, "nothing", "Klipper did not say what the tools fed")
            return self._told(self.rec["last"])
        return [lambda: self._record_print(job, start, end)]

    def _told(self, last):
        """The steps after a print that has nothing to record."""
        return [self._keep_record, lambda: self._event("recorded", last)]

    async def _record_print(self, job, start, end):
        """The record of a print, from what Klipper counted, to wait or to go."""
        if self.state != "off":
            await self.read()
        mark = record_mark(job["job_id"], start.get("started"),
                           self.rec["printer"])
        async with self.recording:
            if not self.fresh or not self._same_connection(start):
                # (Filament DB does not answer, or what is kept is of before, or
                # the database connected is not the one of the print's start:
                # its spools and their filaments are worked out when that one
                # answers, from what Klipper counted)
                rec = {"job": job["job_id"], "file": start.get("file"),
                       "started": start.get("started"), "mark": mark,
                       "usage": [], "skipped": [],
                       "counted": {"start": start, "end": end}, "attempts": 0,
                       "status": job.get("status"), "queued": time.time(),
                       "db": start["db"]}
                self._drop(rec)
                self.rec["pending"].append(rec)
                self._last(job, "waiting", "waits for Filament DB")
                usage = skipped = None
            else:
                usage, skipped = usage_of(start, end, self.items, start.get("diameter")
                                          or FILAMENT_DIAMETER)
            if usage is None:
                pass
            elif not usage:
                self._last(job, "nothing", "no tool fed filament of a known spool"
                           if not skipped else "; ".join(skipped), skipped=skipped)
            else:
                rec = {"job": job["job_id"], "file": start.get("file"),
                       "started": start.get("started"), "mark": mark,
                       "usage": usage,
                       "skipped": skipped, "attempts": 0, "status": job.get("status"),
                       "queued": time.time(), "db": start["db"]}
                self._drop(rec)
                self.rec["pending"].append(rec)
                self._last(job, "waiting", "waits for Filament DB", usage=usage,
                           skipped=skipped)
            await self._keep_record()
        last = self.rec["last"]
        await self._send_pending()
        if self.rec["last"] is last:
            # (not sent yet, or nothing to send)
            await self._event("recorded", last)

    def _last(self, job, result, message, usage=(), skipped=()):
        """What became of the last print (job: Moonraker's, or a record)."""
        self.rec["last"] = {
            "job": job.get("job_id") or job.get("job"),
            "file": os.path.basename(job.get("filename") or job.get("file")
                                     or "") or None,
            "status": job.get("status"),
            "at": _now(), "result": result, "message": message,
            "tools": [{"tool": u["tool"], "grams": u["grams"], "label": u["label"]}
                      for u in usage],
            "skipped": list(skipped)}

    def _post(self, path, body):
        req = urllib.request.Request(
            self.url + path, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json",
                     "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.load(r)

    def _already_there(self, rec):
        """A record whose answer was lost may be in Filament DB already: True,
        False only when its print history shows that it is not (all of it
        came, or a print older than this one did, which comes after it), and
        None when it does not tell.  An answer that is no list of records
        raises HistoryUnreadable: it rules nothing out."""
        # (any filament of the record finds it: one that is still in the
        # inventory if there is one, as the others may have been deleted)
        ids = [u["filamentId"] for u in rec["usage"]]
        known = {x.get("id") for x in self.items}
        filament = next((i for i in ids if i in known), ids[0])
        rows = self._get(f"/api/print-history?limit={HISTORY_LIMIT}&filamentId="
                         + urllib.parse.quote(filament))
        if not isinstance(rows, list) or not all(map(_history_row, rows)):
            # (an answer of another shape tells nothing, also not that the
            # print is not there: it is asked again later; Filament DB
            # answers a list of records, and an error as an object, #282)
            raise HistoryUnreadable("the print history has an answer of "
                                    "another shape")
        mark = mark_of(rec, self.rec["printer"])
        if any(str(r.get("notes") or "").startswith(mark) for r in rows):
            return True
        if len(rows) < HISTORY_LIMIT:
            return False
        started = _num(rec.get("started"))
        if started is not None:
            ours = int(started)     # (as it was sent: to the second)
            if any((_time_of(r.get("startedAt")) or ours) < ours for r in rows):
                return False
        return None

    async def _send_pending(self):
        """The records that wait, to Filament DB, while it answers and the
        record of prints is on (off: they wait, and go when it is on again,
        within the week)."""
        if self.state != "answering" or not self.rec["pending"] or not self.rec["on"]:
            return
        last = self.rec["last"]
        # (and with the lock of switch, connect and forget: no database comes
        # in between the checks of a record and its POST; nothing that holds
        # that lock takes the one of the record)
        async with self.recording, self.switching:
            for rec in list(self.rec["pending"]):
                if not self.rec["on"] or self.state != "answering" or not self.fresh:
                    # (the record or Filament DB switched off while it waited
                    # for the lock: a 500 of a stopping service would drop it)
                    break
                if self._conn_stamp() != self.conn_stamp:
                    # (filament-db.sh connect: the inventory here is still of
                    # the database before, which may not have its spools, #301)
                    break
                if any(same_print(d, rec) for d in self.rec["done"]):
                    self._drop(rec)
                    continue
                known = rec.get("db")
                other = known != self._db_id()
                if (not known or
                        time.time() - (rec.get("queued") or 0) > RECORD_WAIT):
                    self._drop(rec)
                    if not known:
                        why = NO_DB
                    elif other:
                        why = "its Filament DB was not connected for a week"
                    else:
                        why = "Filament DB did not answer for a week"
                    if rec.get("attempts"):
                        # (a try of it went out, and its answer may have been
                        # lost: Filament DB may have it, #264)
                        msg = (why + ", and it may have this print already: "
                               "look at the weights of its spools")
                        self._last(rec, "unsure", msg, usage=rec["usage"],
                                   skipped=rec.get("skipped", []))
                        logging.warning("print %s: %s", rec["job"], msg)
                    else:
                        self._last(rec, "dropped", why + ": not recorded",
                                   usage=rec["usage"])
                    continue
                if other:
                    # (counted on the spools of another database: it waits for
                    # that one, and is not checked against this one)
                    continue
                counted = rec.get("counted")
                if counted:
                    # (counted while Filament DB did not answer: on its spools now)
                    if not self.fresh:
                        break
                    start = counted.get("start") or {}
                    rec["usage"], rec["skipped"] = usage_of(
                        start, counted.get("end") or {}, self.items,
                        start.get("diameter") or FILAMENT_DIAMETER)
                    del rec["counted"]
                    if not rec["usage"]:
                        self._drop(rec)
                        self._last(rec, "nothing", "; ".join(rec["skipped"]) or
                                   "no tool fed filament of a known spool",
                                   skipped=rec["skipped"])
                        continue
                there = False
                if rec["attempts"]:
                    # (as it was sent, before its spools are looked at: one
                    # that was retired since does not undo a record that
                    # Filament DB took, #335.  Only a failed lookup: nothing
                    # was written, so it waits)
                    try:
                        there = await asyncio.to_thread(self._already_there, rec)
                    except NET_ERRORS + (HistoryUnreadable,) as e:
                        logging.info("print %s waits: Filament DB's print history "
                                     "was not read (%s)", rec["job"], type(e).__name__)
                        break
                    if not self.rec["on"]:
                        break   # (the record was switched off meanwhile: it waits)
                    if not there and not self._same_connection(rec):
                        break   # (maybe the history of another database, #301)
                if there is None:
                    # (it may have gone, and sending it again could take its
                    # grams off twice)
                    self._drop(rec)
                    msg = ("Filament DB may have it already, and its print history "
                           "does not say: look at the weights of its spools")
                    self._last(rec, "unsure", msg, usage=rec["usage"],
                               skipped=rec.get("skipped", []))
                    logging.warning("print %s: %s", rec["job"], msg)
                    continue
                if not there:
                    # (a spool may have been deleted or retired since)
                    usage, gone = [], []
                    ids = {sp.get("id") for x in self.items
                           for sp in x.get("spools") or []}
                    for u in rec["usage"]:
                        (usage if u["spoolId"] in ids else gone).append(u)
                    rec["skipped"] = rec.get("skipped", []) + [
                        f"T{u['tool']}: its spool is not in Filament DB "
                        "(deleted or retired)" for u in gone]
                    rec["usage"] = usage
                    if not usage:
                        self._drop(rec)
                        self._last(rec, "nothing", "; ".join(rec["skipped"]),
                                   skipped=rec["skipped"])
                        continue
                try:
                    if not there:
                        if self.state != "answering" or not self.rec["on"]:
                            break   # (switched off meanwhile)
                        rec["attempts"] += 1
                        if not await self._keep_record():
                            # (only a try that is kept is sent: after a restart
                            # it is looked up in the print history first, so it
                            # does not go twice)
                            rec["attempts"] -= 1
                            logging.info("print %s waits: Moonraker did not keep "
                                         "its try", rec["job"])
                            break
                        # (and the connection file as it is now, not as this
                        # bridge knew it: filament-db.sh connect does not take
                        # its lock; nothing is waited for from here to the POST)
                        # (and the record of prints may have been switched
                        # off while its try was kept: it waits until it is on)
                        if (self.state != "answering" or not self.rec["on"]
                                or not self._same_connection(rec)):
                            break   # (its try is kept: it is looked up next time)
                        await asyncio.to_thread(self._post, "/api/print-history",
                                                record_body(rec, self.rec["printer"]))
                    result = "recorded"
                except urllib.error.HTTPError as e:
                    if e.code == 409:
                        continue        # (a change at the same time: again later)
                    if e.code in RECORD_LATER:
                        # (nothing was written: it waits, and the next try looks
                        # in the print history first)
                        logging.info("print %s waits: Filament DB answered %d",
                                     rec["job"], e.code)
                        break
                    self._drop(rec)
                    if e.code == 500:
                        msg = ("Filament DB could not record it, and maybe not undo "
                               "all of it: look at the weights of its spools")
                    else:
                        msg = f"Filament DB did not take it ({e.code})"
                    self._last(rec, "refused", msg, usage=rec["usage"],
                               skipped=rec["skipped"])
                    logging.warning("print %s: %s", rec["job"], msg)
                    continue
                except NET_ERRORS as e:
                    # (no answer, or one cut off: it may have gone, and the next
                    # try looks in the print history first)
                    logging.info("print %s waits for Filament DB: %s", rec["job"],
                                 type(e).__name__)
                    break
                self._drop(rec)
                self.rec["done"] = (self.rec["done"] + [
                    {"job": rec["job"], "started": rec.get("started")}
                ])[-RECORD_DONE:]
                self._last(rec, result, "recorded in Filament DB", usage=rec["usage"],
                           skipped=rec.get("skipped", []))
                logging.info("print %s recorded: %s", rec["job"], ", ".join(
                    f"T{u['tool']} {u['grams']:g} g" for u in rec["usage"]))
            await self._keep_record()
        if self.rec["last"] is not last:
            await self._event("recorded", self.rec["last"])
            # (the spools have other weights now)
            await self.read()

    def _drop(self, rec):
        self.rec["pending"] = [p for p in self.rec["pending"]
                               if not same_print(p, rec)]

    async def _keep_record(self):
        """Returns whether Moonraker kept it."""
        if not self.record_loaded:
            return False
        # (what is sent is the record as it is now: the call waits for
        # nothing before that)
        self.record_saves += 1
        save = self.record_saves
        try:
            await self.mr.call("server.database.post_item", {
                "namespace": NAMESPACE, "key": RECORD_KEY, "value": self.rec})
        except MR_ERRORS as e:
            if not self.record_failed:
                logging.warning("the record of used filament is not kept, and "
                                "is saved again until it is: %s",
                                str(e) or type(e).__name__)
            self.record_failed = True
            return False
        self.record_saved = max(self.record_saved, save)
        return True

    def _record_unsaved(self):
        """Whether a save of the record failed, and Moonraker took none of
        the record as it is now since."""
        return self.record_failed and self.record_saved < self.record_saves

    async def _save_again(self):
        """After a save of the record that failed: the record as it is now,
        whatever became of that one (no answer in time does not say that it
        was not written), and the clients hear when it is kept."""
        if self._record_unsaved():
            await self._keep_record()
        if self.record_saved == self.record_saves:
            self.record_failed = False
            logging.info("the record of used filament is kept again")
            await self._event("state", self.status())

    async def _load_record(self):
        # (a connection lost meanwhile raises: it is read again after the
        # next connect)
        try:
            r = await self.mr.call("server.database.get_item",
                                   {"namespace": NAMESPACE, "key": RECORD_KEY})
        except MoonrakerError as e:
            # (only a key that is not there is none kept: any other error is
            # read again after the next connect, and nothing is written over)
            if not nothing_kept(e):
                raise
            r = None    # (none kept yet)
        v = (r or {}).get("value")
        self.record_loaded = True
        if not isinstance(v, dict) or not re.fullmatch(r"[0-9a-f]{8}",
                                                       str(v.get("printer"))):
            # (this printer's id is kept from now on)
            if isinstance(v, dict):
                self._take_record(v)
            await self._keep_record()
            return
        self.rec["printer"] = v["printer"]
        self._take_record(v)

    def _same_connection(self, rec):
        """Whether the connection file is still the one this bridge read the
        inventory through, and of the record's database."""
        if self._conn_stamp() != self.conn_stamp:
            return False
        return rec["db"] == self._db_id()

    def _db_id(self):
        """Which database the connection string is: an HMAC of it under a key
        of this bridge (kept next to it, as private as it), so the same string
        again is the same database and nothing of it can be read out of the
        id.  None without a string."""
        stamp = self._conn_stamp()
        if getattr(self, "_db_id_of", (None,))[0] == stamp and stamp is not None:
            return self._db_id_of[1]
        try:
            with open(self.connection, "rb") as f:
                text = f.read().strip()
        except OSError:
            return None
        path = os.path.join(self.etc, "bridge.key")
        try:
            with open(path, "rb") as f:
                key = f.read()
        except FileNotFoundError:
            key = b""
        if len(key) < 32:
            key = os.urandom(32)
            _write_secret(path, key)
        db = hmac.new(key, text, hashlib.sha256).hexdigest()[:16]
        self._db_id_of = (stamp, db)
        return db

    def _take_record(self, v):
        self.rec["on"] = v.get("on") is True
        for k in ("pending", "done"):
            if isinstance(v.get(k), list):
                self.rec[k] = [x for x in v[k] if isinstance(x, (dict, str))]
        for k in ("started", "last"):
            if isinstance(v.get(k), dict):
                self.rec[k] = v[k]

    async def _event(self, name, data):
        try:
            await self.mr.call("connection.send_event",
                               {"event": name, "data": data})
        except MR_ERRORS as e:
            logging.warning("the event %s did not go out: %s", name, e)

    async def _set_state(self, state):
        if state != self.state:
            logging.info("Filament DB: %s%s", state,
                         f" ({self.error})" if self.error else "")
            self.state = state
            if self.mr.connected():
                await self._event("state", self.status())

    # running
    async def _connect(self):
        await self.mr.connect()
        self.stock_given = self.nfc_given = None
        await self.mr.call("server.connection.identify", {
            "client_name": AGENT, "version": VERSION, "type": "agent",
            "url": "https://github.com/hyiger/coreone-indx-klipper"})
        if not self.cache_loaded:
            await self._load()
        # (once in a run: what is here is newer than what is kept, #356)
        if not self.record_loaded:
            await self._load_record()
        logging.info("connected to Moonraker")

    async def run(self, stop=None):
        wait = 0
        if self.reader is not None:
            self._start_reader()
        while stop is None or not stop.is_set():
            if not self.mr.connected():
                await asyncio.sleep(wait)
                try:
                    await self._connect()
                    wait = 0
                except MR_ERRORS as e:
                    logging.info("Moonraker is not there yet: %s", e)
                    self.mr.close()
                    wait = min(max(wait * 2, 2), 30)
                    continue
            if self.record_failed:
                await self._save_again()
            if self._conn_stamp() != self.conn_stamp:
                async with self.switching:
                    if self._conn_stamp() != self.conn_stamp:
                        logging.info("Filament DB: the connection string changed")
                        await self._new_database(restart=False)
            # (the switch as filament-db.sh on and off set it; a switch of a
            # client is not overtaken by this)
            if os.path.exists(self.switch) != (self.state != "off"):
                async with self.switching:
                    on = os.path.exists(self.switch)
                    if not on and self.state != "off":
                        self.turn += 1
                        self.fresh, self.error = False, None
                        await self._set_state("off")
                    elif on and self.state == "off":
                        self.next_read = 0
                        await self._set_state("connecting")
            on = os.path.exists(self.switch)
            if on and time.monotonic() >= self.next_read:
                try:
                    await self.read()
                    await self._send_pending()
                except Exception:
                    # (one round that went wrong does not end the bridge)
                    logging.exception("Filament DB: a read, or a record sent")
                    self.next_read = time.monotonic() + RETRY[1]
            if self.mr.connected():
                await self._give_stock()
                await self._give_reader()
            try:
                await asyncio.wait_for(asyncio.shield(self.mr.reader_task),
                                       SWITCH_CHECK)
            except asyncio.TimeoutError:
                pass
        if self.reader is not None:
            self.reader.stop()
        self.mr.close()


def main():
    p = argparse.ArgumentParser(description="Filament DB to Moonraker")
    p.add_argument("--socket", default=os.path.expanduser(
        "~/printer_data/comms/moonraker.sock"))
    p.add_argument("--url", default="http://127.0.0.1:3456")
    p.add_argument("--switch", default="/etc/filament-db/on")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(Bridge(a.socket, a.url, a.switch,
                       reader=nfc_reader.Reader).run())


if __name__ == "__main__":
    main()
