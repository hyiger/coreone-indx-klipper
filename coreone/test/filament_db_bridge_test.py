#!/usr/bin/env python3
# coreone/host/filament_db_bridge.py: the inventory it makes out of Filament
# DB's list, and the bridge as a Moonraker agent, against a stand-in for
# Moonraker (its Unix socket) and one for Filament DB (HTTP on a port of this
# machine).  Needs nothing but Python.
import ast, asyncio, copy, http.client, http.server, inspect, json, logging, os
import shutil, subprocess, sys, tempfile, threading, time
import urllib.error, urllib.parse
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "host"))
import filament_db_bridge as fb


# --- Filament DB's list, as it gives it (invented filaments) ---------------

TEMPLATE = {"_id": "t1", "name": "Examplevendor PLA", "vendor": "Examplevendor",
            "type": "PLA", "color": None, "parentId": None, "spoolWeight": 210,
            "netFilamentWeight": 1000, "density": 1.24, "hasVariants": True,
            "spools": []}
VARIANT = {"_id": "v1", "name": "Examplevendor PLA Ocean Blue", "vendor": None,
           "type": None, "color": "#1f5fa8", "parentId": "t1",
           "spoolWeight": None, "netFilamentWeight": None, "hasVariants": False,
           "spools": [
               {"_id": "s1", "instanceId": "aa00000001", "label": "Roll 1",
                "totalWeight": 1150, "retired": False, "locationId": "l1"},
               {"_id": "s2", "instanceId": "aa00000002", "label": "",
                "totalWeight": 150, "retired": False, "locationId": None},
               {"_id": "s3", "instanceId": "aa00000003", "label": "Roll 3",
                "totalWeight": 900, "retired": True, "locationId": None}]}
NO_TARE = {"_id": "f2", "name": "Othervendor PETG Black", "vendor": "Othervendor",
           "type": "PETG", "color": "#111111", "parentId": None,
           "spoolWeight": None, "hasVariants": False,
           "spools": [{"_id": "s4", "totalWeight": 800, "retired": False}]}
NO_STOCK = {"_id": "f3", "name": "Othervendor ASA White", "vendor": "Othervendor",
            "type": "ASA", "color": "#f4f4f4", "parentId": None,
            "hasVariants": False, "spools": []}
ALL_RETIRED = {"_id": "f4", "name": "Othervendor ABS Red", "vendor": "Othervendor",
               "type": "ABS", "parentId": None, "hasVariants": False,
               "spools": [{"_id": "s5", "totalWeight": 300, "retired": True}]}
ROWS = [NO_STOCK, VARIANT, TEMPLATE, NO_TARE, ALL_RETIRED]
PLACES = [{"_id": "l1", "name": "Drybox A"}]


class LogTest(unittest.TestCase):
    def proc(self, *cmdlines):
        d = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, d)
        os.mkdir(os.path.join(d, "self"))
        for pid, argv in enumerate(cmdlines, 100):
            os.mkdir(os.path.join(d, str(pid)))
            with open(os.path.join(d, str(pid), "cmdline"), "wb") as f:
                f.write(b"\0".join(a.encode() for a in argv) + b"\0")
        return d

    def test_moonraker_logs_requests(self):
        py = "/home/pi/moonraker-env/bin/python"
        other = ["/usr/bin/python3", "-v", "something.py"]
        self.assertIs(fb.moonraker_logs_requests(self.proc(other, [py, "-m", "moonraker"])), False)
        self.assertIs(fb.moonraker_logs_requests(self.proc([py, "-m", "moonraker", "-v"])), True)
        self.assertIs(fb.moonraker_logs_requests(self.proc(
            [py, "/home/pi/moonraker/moonraker/moonraker.py", "-d", "/x", "--verbose"])), True)
        self.assertIs(fb.moonraker_logs_requests(self.proc([py, "-m", "moonraker", "-nv"])), True)
        self.assertIsNone(fb.moonraker_logs_requests(self.proc(other)))
        self.assertIsNone(fb.moonraker_logs_requests("/nothing-here"))


class InventoryTest(unittest.TestCase):
    def test_inventory(self):
        items, without = fb.make_inventory(ROWS, PLACES)
        self.assertEqual([x["id"] for x in items], ["f2", "v1"])   # PETG, PLA
        self.assertEqual(without, 2)        # no stock, all retired; not the template
        pla = items[1]
        # (what the variant leaves empty is the template's)
        self.assertEqual((pla["vendor"], pla["type"], pla["spool_weight_g"],
                          pla["net_weight_g"]), ("Examplevendor", "PLA", 210, 1000))
        self.assertEqual((pla["parent_id"], pla["density"]), ("t1", 1.24))
        self.assertEqual([s["id"] for s in pla["spools"]], ["s1", "s2"])
        s1, s2 = pla["spools"]
        self.assertEqual((s1["weight_g"], s1["left_g"], s1["location"], s1["label"],
                          s1["instance_id"]), (1150, 940, "Drybox A", "Roll 1",
                                               "aa00000001"))
        self.assertEqual((s2["left_g"], s2["location"]), (0, None))  # below the tare
        petg = items[0]
        self.assertIsNone(petg["spools"][0]["left_g"])     # no tare: not known
        self.assertEqual(petg["spools"][0]["weight_g"], 800)

    def test_odd_rows(self):
        items, without = fb.make_inventory(
            ["x", None, {"_id": "f", "hasVariants": False,
                         "spools": [None, {"_id": "s", "totalWeight": "800"}]}], [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["spools"][0]["weight_g"], None)
        self.assertEqual((items[0]["name"], items[0]["vendor"]), ("", ""))


# --- a tag of the NFC reader ------------------------------------------------

TAG = {"type": "PLA", "vendor": "Examplevendor", "name": "Examplevendor PLA Ocean",
       "color": "#1f5fa8", "instance_id": ""}


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.items, _ = fb.make_inventory(ROWS, PLACES)

    def match(self, items=None, **tag):
        return fb.match_tag(self.items if items is None else items,
                            dict(TAG, **tag))

    def test_the_spool(self):
        # (what the inventory says of it, not what the tag does)
        for number in ("aa00000001", "AA00000001"):
            self.assertEqual(
                self.match(instance_id=number, type="PETG", name="Old name"),
                {"match": "spool", "spool": {
                    "spool_id": "s1", "filament_id": "v1", "type": "PLA",
                    "vendor": "Examplevendor", "name": "Examplevendor PLA Ocean Blue",
                    "color": "#1f5fa8", "left_g": 940}})

    # A number that several spools have (#447): none of them, in any order
    def test_a_number_that_several_have(self):
        def rows(numbers, turned=False, retired=()):
            # (s1 and s2 are of one filament, the third is of another)
            out = copy.deepcopy(ROWS)
            got = [sp for r in out for sp in r.get("spools") or []
                   if sp.get("_id") in numbers]
            self.assertEqual(len(got), len(numbers))
            for sp in got:
                sp["instanceId"] = numbers[sp["_id"]]
                if sp["_id"] in retired:
                    sp["retired"] = True
            items, _ = fb.make_inventory(out, PLACES)
            if turned:
                items = [dict(x, spools=x["spools"][::-1]) for x in items[::-1]]
            return items
        mine = {"s1": "aa00000001", "s2": "AA00000001"}
        for turned in (False, True):
            # (the filament is known, whatever the tag calls it)
            for name in ("Examplevendor PLA Ocean Blue", "Old name"):
                with self.assertLogs(level="WARNING") as log:
                    got = self.match(rows(mine, turned),
                                     instance_id="aa00000001", name=name)
                self.assertEqual((got["match"], got["spool"]["filament_id"],
                                  got["spool"]["spool_id"]),
                                 ("filament", "v1", None))
                self.assertNotIn("0000001", "".join(log.output))
            # Of two filaments: the one that the tag names, or neither
            other = {"s1": "aa00000001", "s4": "aa00000001"}
            for name, want in (("Examplevendor PLA Ocean Blue", "v1"),
                               ("Old name", None)):
                with self.assertLogs(level="WARNING"):
                    got = self.match(rows(other, turned),
                                     instance_id="AA00000001", name=name)
                self.assertEqual((got["spool"].get("filament_id"),
                                  got["spool"].get("spool_id")), (want, None))
            # One alone, in other letters, and one whose namesake is retired
            for numbers, retired in (({"s1": "aA00000001"}, ()),
                                     (mine, ("s2",))):
                got = self.match(rows(numbers, turned, retired),
                                 instance_id="Aa00000001")
                self.assertEqual((got["match"], got["spool"]["spool_id"]),
                                 ("spool", "s1"))

    def test_the_filament_alone(self):
        want = {"match": "filament", "spool": {
            "spool_id": None, "filament_id": "v1", "type": "PLA",
            "vendor": "Examplevendor", "name": "Examplevendor PLA Ocean Blue",
            "color": "#1f5fa8", "left_g": None}}
        for number in ("", "bb00000001"):
            self.assertEqual(self.match(
                instance_id=number, name="examplevendor  PLA Ocean Blue"), want)
        # (never one of its spools, also when there is one only)
        self.assertEqual(self.match(vendor="Othervendor", name="Othervendor PETG Black")
                         ["spool"]["spool_id"], None)

    def test_a_name_that_the_tag_cut(self):
        name = "Examplevendor PLA Ocean Blue Glitter Matte"
        rows = [dict(self.items[1], name=name)]
        self.assertEqual(self.match(rows, name=name[:31])["match"], "filament")
        self.assertIsNone(self.match(rows, name=name[:30])["match"])
        # (a tag with all of the name is not cut: another end is another one)
        self.assertIsNone(self.match(
            rows, name="Examplevendor PLA Ocean Blue Glitter Glossy")["match"])
        self.assertEqual(self.match(rows, name=name)["match"], "filament")
        # Two that are called the same up to there: neither
        rows.append(dict(rows[0], id="v9", name=name[:31] + " and another end"))
        self.assertIsNone(self.match(rows, name=name[:31])["match"])
        # ... but the one that has just that name, or the whole of it
        self.assertEqual(self.match(rows, name=name)["spool"]["filament_id"], "v1")
        rows.append(dict(rows[0], id="v10", name=name[:31]))
        self.assertEqual(self.match(rows, name=name[:31])["spool"]["filament_id"], "v10")
        # A longer tag, cut where the specification ends, and a vendor
        long = "Examplevendor PLA " + "Ocean Blue " * 6
        rows = [dict(self.items[1], name=long, vendor="The Example Filament Works of the World")]
        self.assertEqual(self.match(rows, name=long[:63], vendor=rows[0]["vendor"][:31])
                         ["match"], "filament")

    def test_the_tag_alone(self):
        want = {"match": None, "spool": {k: TAG[k] for k in (
            "type", "vendor", "name", "color")}}
        self.assertEqual(self.match(), want)
        self.assertEqual(self.match([], instance_id="aa00000001"), want)
        # A retired spool is not in the inventory, and no name matches none
        self.assertIsNone(self.match(instance_id="aa00000003")["match"])
        rows = [dict(self.items[1], name="", vendor="", spools=[{"id": "k1"}])]
        self.assertIsNone(self.match(rows, name="", vendor="")["match"])
        self.assertIsNone(self.match(rows, instance_id="")["match"])

    def test_no_number_in_the_answer(self):
        for tag in (self.match(instance_id="aa00000001"),
                    self.match(instance_id="bb00000001")):
            self.assertNotIn("0000001", json.dumps(tag))


# --- what a print used -----------------------------------------------------

def reading(kid, extruded, spools):
    return {"id": kid, "extruded": extruded,
            "slots": [{"spool_id": s, "filament_id": None} for s in spools]}


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.items, _ = fb.make_inventory(ROWS, PLACES)

    def test_usage(self):
        start = reading("k1", [100., 0., 50., 7.], ["s1", "s4", "s2", None])
        end = reading("k1", [1100., 0.3, 350., 9000.], ["s1", "s4", "s9", None])
        usage, skipped = fb.usage_of(start, end, self.items)
        # 1000 mm of 1.75 mm at 1.24 g/cm3 (the template's): 2.98 g
        self.assertEqual(usage, [{"tool": 0, "filamentId": "v1", "spoolId": "s1",
                                  "grams": 3.0, "mm": 1000.0,
                                  "label": "Examplevendor PLA Ocean Blue Roll 1"}])
        # T1 fed nothing to speak of; T2's spool changed; T3 has none
        self.assertEqual(skipped, ["T2: its spool changed during the print",
                                   "T3: no spool of Filament DB"])

    # A spool that was changed and put back, or whose filament was pulled
    # out and pushed in (an M600, #197): [filaments] counts the changes,
    # and a count that moved is a spool that changed.  A Klipper without
    # the count (None at both ends) is as before.
    def test_spool_changed_and_back(self):
        start = reading("k1", [100.], ["s1"])
        end = reading("k1", [1100.], ["s1"])
        start["slots"][0]["changes"], end["slots"][0]["changes"] = 4, 6
        usage, skipped = fb.usage_of(start, end, self.items)
        self.assertEqual(usage, [])
        self.assertEqual(skipped, ["T0: its spool changed during the print"])
        end["slots"][0]["changes"] = 4
        usage, _ = fb.usage_of(start, end, self.items)
        self.assertEqual([u["spoolId"] for u in usage], ["s1"])

    # A print that is cancelled while M600 waits for the new filament: the
    # tool is empty then, and the old spool fed all that was used
    def test_cancelled_in_a_filament_change(self):
        start = reading("k1", [100.], ["s1"])
        end = reading("k1", [1100.], [None])
        for material, changes, want in (("---", 5, ["s1"]), ("---", 6, []),
                                        ("PLA", 5, []), (None, 5, [])):
            start["slots"][0]["changes"] = 4
            end["slots"][0].update(material=material, changes=changes)
            usage, skipped = fb.usage_of(start, end, self.items)
            self.assertEqual([u["spoolId"] for u in usage], want)
            self.assertEqual(len(skipped), 1 - len(want))

    def test_left_out(self):
        start = reading("k1", [0., 0.], ["s4", "s3"])
        end = reading("k1", [500., 500.], ["s4", "s3"])
        usage, skipped = fb.usage_of(start, end, self.items)
        self.assertEqual(usage, [])
        # (no density for the PETG; s3 is retired: not in the inventory)
        self.assertEqual(skipped, ["T0: Filament DB has no density for Othervendor PETG Black",
                                   "T1: its spool is not in Filament DB (deleted or retired)"])

    def test_klipper_started_again(self):
        usage, skipped = fb.usage_of(reading("k1", [0.], ["s1"]),
                                     reading("k2", [900.], ["s1"]), self.items)
        self.assertEqual(usage, [])
        self.assertIn("Klipper started again", skipped[0])
        usage, _ = fb.usage_of(reading(None, [0.], ["s1"]),
                               reading(None, [900.], ["s1"]), self.items)
        self.assertEqual(usage, [])

    def test_body(self):
        rec = {"job": "00002A", "file": "gcodes/sub/Part one.gcode", "started": 1766145600,
               "usage": [{"tool": 0, "filamentId": "v1", "spoolId": "s1", "grams": 3.0},
                         {"tool": 2, "filamentId": "v1", "spoolId": "s2", "grams": 0.5}]}
        body = fb.record_body(rec, "0000abcd")
        self.assertEqual(body, {
            "jobLabel": "Part one.gcode", "source": "other",
            "startedAt": "2025-12-19T12:00:00+00:00",
            "notes": "Recorded by the printer 0000abcd (Moonraker job 00002A): T0 3 g, T2 0.5 g",
            "usage": [{"filamentId": "v1", "spoolId": "s1", "grams": 3.0},
                      {"filamentId": "v1", "spoolId": "s2", "grams": 0.5}]})
        # (that was a record as a bridge before #556 made it: marked with the
        # job alone.  One of now has its mark, with the start of the print)
        mark = fb.record_mark("00002A", 1766145600.7, "0000abcd")
        self.assertEqual(
            fb.record_body(dict(rec, mark=mark), "0000abcd")["notes"],
            "Recorded by the printer 0000abcd (Moonraker job 00002A, started "
            "2025-12-19T12:00:00+00:00): T0 3 g, T2 0.5 g")
        self.assertEqual(
            fb.record_mark("00002A", None, "0000abcd"),
            "Recorded by the printer 0000abcd (Moonraker job 00002A)")
        # A name as long as Filament DB takes it: 200 of JavaScript's
        # characters, where one beyond U+FFFF counts as two
        for name, want in (("x" * 201, "x" * 200), ("\u82b1" * 80, None),
                           ("\U0001f338" * 101, "\U0001f338" * 100),
                           ("x" + "\U0001f338" * 100, "x" + "\U0001f338" * 99),
                           ("a\udcff.gcode", "a?.gcode"), ("", "print")):
            label = fb.record_body(dict(rec, file=name), "0000abcd")["jobLabel"]
            self.assertEqual(label, name if want is None else want)
            self.assertLessEqual(len(label.encode("utf-16-le")) // 2, 200)
        # Every usage names its spool: Filament DB makes none
        self.assertTrue(all(u.get("spoolId") for u in body["usage"]))


# --- stand-ins ------------------------------------------------------------

class FilamentDB:
    """GET /api/filaments and /api/locations, or 500 with a body that names
    the database, or nothing at all (mode)."""
    def __init__(self):
        self.mode, self.rows, self.gets = "ok", list(ROWS), []
        self.posted, self.post_mode, self.history_mode = [], "ok", "ok"
        self.history_body = None    # (bytes: the answer of the print history, 200)
        self.delay = 0.     # s before an answer
        fdb = self
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                fdb.gets.append(self.path)
                if fdb.delay:
                    time.sleep(fdb.delay)
                if fdb.mode == "short":
                    # (an answer cut off before its Content-Length)
                    body = json.dumps(fdb.rows).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body) + 50))
                    self.end_headers()
                    self.wfile.write(body)
                    self.close_connection = True
                    return
                if fdb.mode == "error":
                    body, code = b"MongoServerSelectionError: secret-cluster.example.net", 500
                elif self.path == "/api/filaments":
                    body, code = json.dumps(fdb.rows).encode(), 200
                elif self.path == "/api/locations":
                    body, code = json.dumps(PLACES).encode(), 200
                elif self.path.startswith("/api/print-history?"):
                    # (as Filament DB: of one filament, newest first, at most limit)
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    fid, limit = q.get("filamentId", [None])[0], int(q.get("limit", [100])[0])
                    rows = [r for r in fdb.posted if fid is None or any(
                        u.get("filamentId") == fid for u in r.get("usage") or [])]
                    rows.sort(key=lambda r: r.get("startedAt") or "", reverse=True)
                    body, code = ((json.dumps(rows[:limit]).encode(), 200)
                                  if fdb.history_mode == "ok" else (b"{}", 500))
                    if fdb.history_body is not None:
                        body, code = fdb.history_body, 200
                else:
                    body, code = b"", 404
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def do_POST(self):
                fdb.gets.append("POST " + self.path)
                n = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(n) or b"null")
                if self.path != "/api/print-history" or fdb.mode != "ok":
                    code = 404 if fdb.mode == "ok" else 500
                elif fdb.post_mode in ("ok", "lost", "short"):
                    fdb.posted.append(dict(data, _id="ph%d" % len(fdb.posted)))
                    if fdb.post_mode == "short":
                        # (taken, and the answer cut off before its length)
                        body = json.dumps(fdb.posted[-1]).encode()
                        self.send_response(201)
                        self.send_header("Content-Length", str(len(body) + 50))
                        self.end_headers()
                        self.wfile.write(body)
                        self.close_connection = True
                        return
                    if fdb.post_mode == "lost":
                        # (taken, but the answer does not get back)
                        self.close_connection = True
                        return
                    code = 201
                else:
                    code = int(fdb.post_mode)
                body = json.dumps(fdb.posted[-1] if code == 201 else
                                  {"error": "no"}).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def do_PUT(self): fdb.gets.append("PUT " + self.path)
            do_DELETE = do_PUT
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


class Moonraker:
    """Its Unix socket: identify, the database, events, and a way to call the
    agent as Moonraker does for server.extensions.request."""
    def __init__(self, path):
        self.path, self.db, self.events, self.identified = path, {}, [], []
        self.services, self.refuse = [], set()
        self.klipper = {}       # printer.objects.query: object -> its status
        # What came of the NFC reader: whether there is one, and the scans.
        # None: a Klipper without it; and how many are refused first
        # (last: the number of the last tag that was read, None for a Klipper
        # that counts none before its scan; numbers: those that came with scans)
        self.reader, self.scans, self.reader_refused = [], [], 0
        self.last, self.numbers = 0, []
        # The lists of printer.filament_stock.set; None: a Klipper without it.
        # And how many of them are refused first, as while Klipper is busy
        self.stock, self.stock_refused = [], 0
        self.refuse_keys = set()    # (namespace, key) that the database does not take
        self.drop_at_get = set()    # (namespace, key): the connection goes, once
        self.error_at_get = set()   # (namespace, key): a 500, once
        self.slow = {}      # last word of a method (start, send_event): s before the answer
        self.on_service = None      # called with the verb of machine.services
        # The service of Filament DB as systemd has it, how often it was
        # started, and how often systemd was asked
        self.run, self.starts, self.asked = fb.Run("", None), 0, 0
        self.slow_keys = {}         # (namespace, key) of post_item: s before the answer
        self.writer, self.pending, self.next_id = None, {}, 1000
        self.connected = asyncio.Event()

    async def start(self):
        self.server = await asyncio.start_unix_server(self._client, self.path)

    def start_service(self, began=None):
        """The service of Filament DB started (again): another instance.
        (filament-db.sh and Moonraker take longer than a tick of the kernel
        from the writing of the string to the start)"""
        self.starts += 1
        if began is None:
            began = time.time() + 2 * fb.FILE_TICK
        self.run = fb.Run("instance%d" % (self.starts,), began)

    def service_run(self):
        self.asked += 1
        return self.run

    async def _later(self, writer, out, delay):
        await asyncio.sleep(delay)
        try:
            writer.write(json.dumps(out).encode() + b"\x03")
            await writer.drain()
        except (ConnectionError, RuntimeError):
            pass        # (the connection went meanwhile, at the end of a test)

    async def _client(self, reader, writer):
        self.writer = writer
        try:
            while True:
                msg = json.loads((await reader.readuntil(b"\x03"))[:-1])
                if "method" not in msg:
                    fut = self.pending.pop(msg["id"], None)
                    if fut:
                        fut.set_result(msg)
                    continue
                m, p = msg["method"], msg.get("params") or {}
                if m == "server.connection.identify":
                    self.identified.append(p)
                    self.connected.set()
                    out = {"result": {"connection_id": 1}}
                elif m == "server.database.get_item":
                    k = (p["namespace"], p["key"])
                    if k in self.drop_at_get:
                        self.drop_at_get.discard(k)
                        self.drop()
                        return
                    if k in self.error_at_get:
                        self.error_at_get.discard(k)
                        out = {"error": {"code": 500, "message": "database busy"},
                               "jsonrpc": "2.0", "id": msg["id"]}
                        writer.write(json.dumps(out).encode() + b"\x03")
                        await writer.drain()
                        continue
                    out = ({"result": {"namespace": k[0], "key": k[1],
                                       "value": self.db[k]}} if k in self.db
                           # (as Moonraker answers it over its socket: its 404
                           # becomes -32601 in JSON-RPC)
                           else {"error": {"code": -32601,
                                           "message": "Key not found"}})
                elif m == "server.database.post_item":
                    if (p["namespace"], p["key"]) in self.refuse_keys:
                        out = {"error": {"code": 500, "message": "not kept"}}
                    else:
                        self.db[(p["namespace"], p["key"])] = p["value"]
                        out = {"result": {}}
                elif m.startswith("machine.services."):
                    verb = m.rsplit(".", 1)[1]
                    self.services.append((verb, p.get("service")))
                    if verb not in self.refuse:
                        # (a start of one that runs does nothing)
                        if verb == "stop":
                            self.run = fb.Run("", None)
                        elif verb == "restart" or not self.run.instance:
                            self.start_service()
                    if self.on_service:
                        self.on_service(verb)
                    out = ({"error": {"code": 400, "message": "not allowed"}}
                           if verb in self.refuse else {"result": "ok"})
                elif m == "printer.objects.query":
                    out = {"result": {"eventtime": 1., "status": {
                        k: v for k, v in self.klipper.items() if k in p["objects"]}}}
                elif m == "printer.filament_stock.set" and self.stock_refused:
                    self.stock_refused -= 1
                    out = {"error": {"code": 503, "message": "Klippy Request Timed Out"}}
                elif m == "printer.filament_stock.set" and self.stock is not None:
                    self.stock.append(p["spools"])
                    out = {"result": {"spools": len(p["spools"])}}
                elif m == "printer.filament_stock.reader" and self.reader_refused:
                    self.reader_refused -= 1
                    out = {"error": {"code": 503, "message": "Klippy Request Timed Out"}}
                elif m == "printer.filament_stock.reader" and self.reader is not None:
                    self.reader.append(p["ready"])
                    out = {"result": {"ready": p["ready"]}}
                elif m == "printer.filament_stock.scanning" and None not in (
                        self.scans, self.last):
                    self.last += 1
                    out = {"result": {"number": self.last}}
                elif m == "printer.filament_stock.scan" and self.scans is not None:
                    self.numbers.append(p.pop("number", None))
                    self.scans.append(p)
                    out = {"result": {"number": len(self.scans)}}
                elif m == "connection.send_event":
                    self.events.append((p["event"], p.get("data")))
                    out = {"result": "ok"}
                else:
                    out = {"error": {"code": -32601, "message": "no " + m}}
                out.update(jsonrpc="2.0", id=msg["id"])
                delay = self.slow.get(m.rsplit(".", 1)[1])
                if m == "server.database.post_item":
                    delay = self.slow_keys.get((p["namespace"], p["key"]), delay)
                if delay:
                    asyncio.ensure_future(self._later(writer, out, delay))
                    continue
                writer.write(json.dumps(out).encode() + b"\x03")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            # (a connection left open is waited for by the server's
            # wait_closed, from Python 3.12 on)
            writer.close()

    async def call_agent(self, method, params=None):
        fut = asyncio.get_running_loop().create_future()
        rid, self.next_id = self.next_id, self.next_id + 1
        self.pending[rid] = fut
        msg = {"jsonrpc": "2.0", "method": method, "id": rid}
        if params:
            msg["params"] = params
        self.writer.write(json.dumps(msg).encode() + b"\x03")
        await self.writer.drain()
        return await asyncio.wait_for(fut, 10)

    async def notify(self, method, *params):
        msg = {"jsonrpc": "2.0", "method": method, "params": list(params)}
        self.writer.write(json.dumps(msg).encode() + b"\x03")
        await self.writer.drain()

    def drop(self):
        self.connected.clear()
        self.writer.close()

    async def close(self):
        self.server.close()
        await self.server.wait_closed()


async def until(cond, what, timeout=5):
    for _ in range(int(timeout / 0.02)):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("not in time: " + what)


# (#360) A request of the bridge to Moonraker is forgotten when it is over,
# however it ended: a connection that stays open and loses answers does not
# make the list of them grow.
class CallTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mr, self.sent = fb.Moonraker("unused", None), []
        self.send_error = None
        async def send(obj):
            self.sent.append(obj)
            if self.send_error is not None:
                raise self.send_error
        self.mr._send = send
        self.reader = asyncio.StreamReader()
        self.task = asyncio.ensure_future(self.mr._read(self.reader))
        # (one that waits all the time, for its own answer)
        self.other = asyncio.ensure_future(self.mr.call("other"))
        await until(lambda: self.sent, "the other request")
        self.other_id = self.sent.pop()["id"]

    async def asyncTearDown(self):
        self.answer(self.other_id, "for the other")
        self.assertEqual(await asyncio.wait_for(self.other, 5),
                         "for the other")
        self.assertEqual(self.mr.pending, {})
        self.reader.feed_eof()
        await asyncio.wait_for(self.task, 5)

    def answer(self, rid, result):
        self.reader.feed_data(json.dumps(
            {"jsonrpc": "2.0", "id": rid, "result": result}).encode() + b"\x03")

    async def test_no_answer(self):
        for i in range(25):
            with self.assertRaises(asyncio.TimeoutError):
                await self.mr.call("get", timeout=0.001)
        self.assertEqual(list(self.mr.pending), [self.other_id])
        # The answers come after all: nobody waits for them, and the next
        # request gets its own
        for msg in self.sent:
            self.answer(msg["id"], "late")
        call = asyncio.ensure_future(self.mr.call("get"))
        await until(lambda: len(self.sent) == 26, "the next request")
        self.answer(self.sent[-1]["id"], "in time")
        self.assertEqual(await asyncio.wait_for(call, 5), "in time")
        self.assertEqual(list(self.mr.pending), [self.other_id])

    async def test_its_caller_is_cancelled(self):
        call = asyncio.ensure_future(self.mr.call("get"))
        await until(lambda: self.sent, "the request")
        call.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await call
        self.assertEqual(list(self.mr.pending), [self.other_id])

    async def test_not_sent(self):
        self.send_error = ConnectionError("not connected")
        with self.assertRaises(ConnectionError):
            await self.mr.call("get")
        self.assertEqual(list(self.mr.pending), [self.other_id])

    async def test_an_error_for_an_answer(self):
        call = asyncio.ensure_future(self.mr.call("get"))
        await until(lambda: self.sent, "the request")
        self.reader.feed_data(json.dumps(
            {"jsonrpc": "2.0", "id": self.sent[0]["id"],
             "error": {"code": 400, "message": "no"}}).encode() + b"\x03")
        with self.assertRaises(fb.MoonrakerError):
            await asyncio.wait_for(call, 5)
        self.assertEqual(list(self.mr.pending), [self.other_id])


class BridgeTest(unittest.IsolatedAsyncioTestCase):
    READER = None

    async def asyncSetUp(self):
        fb.SWITCH_CHECK, fb.RETRY, fb.POLL = 0.05, (0.05, 0.2), 0.3
        # (a short path: a Unix socket's may have about 100 characters)
        self.dir = tempfile.mkdtemp(dir="/tmp")
        self.switch = os.path.join(self.dir, "on")
        self.fdb = FilamentDB()
        self.mr = Moonraker(os.path.join(self.dir, "mr.sock"))
        await self.mr.start()
        self.bridge = fb.Bridge(self.mr.path, self.fdb.url, self.switch,
                                self.READER)
        self.bridge.service_run = self.mr.service_run
        self.stop = asyncio.Event()
        self.task = asyncio.ensure_future(self.bridge.run(self.stop))
        await asyncio.wait_for(self.mr.connected.wait(), 5)

    async def asyncTearDown(self):
        self.stop.set()
        await asyncio.wait_for(self.task, 5)
        await self.mr.close()
        self.fdb.close()
        shutil.rmtree(self.dir)

    async def ask(self, method, params=None):
        r = await self.mr.call_agent(method, params)
        self.assertNotIn("error", r, r)
        return r["result"]

    def switch_on(self):
        """filament-db.sh on"""
        open(self.switch, "w").close()
        self.mr.start_service()

    async def test_identifies_as_agent(self):
        self.assertEqual(self.mr.identified[0]["type"], "agent")
        self.assertEqual(self.mr.identified[0]["client_name"], "filament_db")
        r = await self.mr.call_agent("nothing")
        self.assertEqual(r["error"]["code"], -32601)

    async def test_off_reads_nothing(self):
        st = await self.ask("status")
        self.assertEqual((st["enabled"], st["state"], st["filaments"]), (False, "off", 0))
        inv = await self.ask("inventory", {"refresh": True})
        self.assertEqual(inv["items"], [])
        await asyncio.sleep(0.3)
        self.assertEqual(self.fdb.gets, [], "Filament DB was asked while off")

    async def test_on_reads_keeps_and_tells(self):
        self.switch_on()
        # (told last, after "answering" and once it is kept: #441)
        told = ("inventory", {"filaments": 2})
        await until(lambda: told in self.mr.events, "the inventory is told")
        self.assertEqual(self.bridge.state, "answering")
        inv = await self.ask("inventory")
        self.assertEqual((inv["enabled"], inv["stale"], inv["filaments"], inv["spools"],
                          inv["filaments_without_spools"]), (True, False, 2, 3, 2))
        self.assertEqual([x["id"] for x in inv["items"]], ["f2", "v1"])
        kept = self.mr.db[("filament_db", "inventory")]
        self.assertEqual(kept["items"], inv["items"])
        self.assertEqual(self.mr.events.count(told), 1)
        self.assertEqual([e[1]["state"] for e in self.mr.events if e[0] == "state"],
                         ["connecting", "answering"])
        # (Filament DB is only read)
        self.assertTrue(all(g.startswith("/api/") for g in self.fdb.gets), self.fdb.gets)
        # A change in Filament DB comes with the next read, and is told
        n = len(self.mr.events)
        self.fdb.rows = [VARIANT, TEMPLATE]
        inv = await self.ask("inventory", {"refresh": True})
        self.assertEqual([x["id"] for x in inv["items"]], ["v1"])
        self.assertIn(("inventory", {"filaments": 1}), self.mr.events[n:])
        # Off: nothing is given out, and nothing is read
        os.remove(self.switch)
        await until(lambda: self.bridge.state == "off", "off")
        gets = len(self.fdb.gets)
        st = await self.ask("refresh")
        self.assertEqual((st["enabled"], st["filaments"]), (False, 0))
        await asyncio.sleep(0.4)
        self.assertEqual(len(self.fdb.gets), gets, "Filament DB was read while off")

    # Klipper gets the spools for its own screen: when they changed, when it
    # started, and none of them while Filament DB is off
    async def test_klipper_gets_the_spools(self):
        await until(lambda: self.mr.stock == [[]], "none while it is off")
        self.switch_on()
        await until(lambda: len(self.mr.stock) == 2, "the list")
        self.assertEqual(self.mr.stock[1], [
            {"spool_id": "s4", "filament_id": "f2", "type": "PETG",
             "vendor": "Othervendor", "name": "Othervendor PETG Black",
             "color": "#111111", "left_g": None},
            {"spool_id": "s1", "filament_id": "v1", "type": "PLA",
             "vendor": "Examplevendor", "name": "Examplevendor PLA Ocean Blue",
             "color": "#1f5fa8", "left_g": 940},
            {"spool_id": "s2", "filament_id": "v1", "type": "PLA",
             "vendor": "Examplevendor", "name": "Examplevendor PLA Ocean Blue",
             "color": "#1f5fa8", "left_g": 0}])
        # (read again and again, and the same: not sent again)
        reads = len(self.fdb.gets)
        await until(lambda: len(self.fdb.gets) >= reads + 4, "two more reads")
        self.assertEqual(len(self.mr.stock), 2)
        await self.mr.notify("notify_klippy_ready")
        await until(lambda: len(self.mr.stock) == 3, "again after a start")
        self.assertEqual(self.mr.stock[2], self.mr.stock[1])
        self.fdb.rows = [VARIANT, TEMPLATE]
        await until(lambda: len(self.mr.stock) == 4, "the change")
        self.assertEqual([s["spool_id"] for s in self.mr.stock[3]], ["s1", "s2"])
        os.remove(self.switch)
        await until(lambda: len(self.mr.stock) == 5, "off")
        self.assertEqual(self.mr.stock[4], [])

    # A list that can not be made does not end the bridge
    async def test_an_odd_inventory_and_klipper(self):
        await until(lambda: self.mr.stock == [[]], "none while it is off")
        self.switch_on()
        await until(lambda: len(self.mr.stock) == 2, "the list")
        with self.assertLogs(level="ERROR"):
            self.bridge.items = ["x"]
            await until(lambda: self.bridge.stock_given == ["x"], "the odd one")
        self.fdb.rows = [VARIANT, TEMPLATE]
        await until(lambda: len(self.mr.stock) == 3, "the next one")
        self.assertEqual(len(self.mr.stock[2]), 2)

    # A Klipper that does not know the list, or does not run: the bridge goes
    # on, and does not ask it again and again
    async def test_a_klipper_without_the_list(self):
        self.mr.stock = None
        with self.assertLogs(level="INFO") as log:
            self.switch_on()
            await until(lambda: self.bridge.state == "answering", "answering")
            reads = len(self.fdb.gets)
            await until(lambda: len(self.fdb.gets) >= reads + 4, "more reads")
        said = [x for x in log.output if "takes no list" in x]
        self.assertIn(len(said), (1, 2), said)
        self.mr.stock = []
        await self.mr.notify("notify_klippy_ready")
        await until(lambda: len(self.mr.stock) == 1, "the list, once it can")
        self.assertEqual(len(self.mr.stock[0]), 3)

    # A list that was not taken is given again, though nothing changed: the
    # spools, and the empty one of a Filament DB that is off
    async def test_a_list_that_klipper_did_not_take(self):
        await until(lambda: self.mr.stock == [[]], "none while it is off")
        self.mr.stock_refused = 3
        with self.assertLogs(level="INFO") as log:
            self.switch_on()
            await until(lambda: len(self.mr.stock) == 2, "the list, at last")
        self.assertEqual((self.mr.stock_refused, len(self.mr.stock[1])), (0, 3))
        said = [x for x in log.output if "is tried again" in x]
        self.assertIn(len(said), (1, 2), said)
        self.mr.stock_refused = 2
        os.remove(self.switch)
        await until(lambda: len(self.mr.stock) == 3, "the empty one, at last")
        self.assertEqual((self.mr.stock_refused, self.mr.stock[2]), (0, []))
        # (once it was taken, it is not sent again)
        await asyncio.sleep(0.5)
        self.assertEqual(len(self.mr.stock), 3)

    # Without a reader (as here) Klipper hears nothing of one
    async def test_without_a_reader(self):
        await until(lambda: self.mr.stock == [[]], "the list")
        await asyncio.sleep(0.2)
        self.assertEqual((self.mr.reader, self.mr.scans), ([], []))
        self.assertIsNone((await self.ask("status"))["nfc"])

    async def test_unreachable_gives_the_kept_one(self):
        # What was kept before this start
        self.mr.db[("filament_db", "inventory")] = {
            "fetched_at": "2026-12-01T10:00:00+00:00", "filaments_without_spools": 0,
            "items": [{"id": "old", "name": "Kept", "vendor": "", "type": "PLA",
                       "spools": [{"id": "k1"}]}]}
        self.mr.drop()      # (the bridge reads it at its next connection)
        self.bridge.cache_loaded = False
        await asyncio.wait_for(self.mr.connected.wait(), 5)
        self.fdb.mode = "error"
        self.switch_on()
        await until(lambda: self.bridge.state == "unreachable", "unreachable")
        inv = await self.ask("inventory")
        self.assertEqual((inv["state"], inv["stale"], inv["fetched_at"]),
                         ("unreachable", True, "2026-12-01T10:00:00+00:00"))
        self.assertEqual([x["id"] for x in inv["items"]], ["old"])
        # (Klipper gets the kept one too: this is one of a bridge that kept
        # less of each filament)
        await until(lambda: self.mr.stock and [
            s["spool_id"] for s in self.mr.stock[-1]] == ["k1"],
                    "the kept list for Klipper")
        self.assertEqual(self.mr.stock[-1][0]["color"], None)
        self.assertIn("500", inv["error"])
        self.assertNotIn("secret-cluster", json.dumps(inv), "Filament DB's words were passed on")
        # It tries again, and gets there when Filament DB answers
        self.fdb.mode = "ok"
        await until(lambda: self.bridge.state == "answering", "answering again")
        inv = await self.ask("inventory")
        self.assertEqual((inv["stale"], inv["error"]), (False, None))
        self.assertEqual([x["id"] for x in inv["items"]], ["f2", "v1"])

    async def test_kept_of_another_database(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        kept = {"fetched_at": "2026-12-01T10:00:00+00:00", "filaments_without_spools": 0,
                "items": [{"id": "old", "name": "Kept", "vendor": "", "type": "PLA",
                           "spools": [{"id": "k1"}]}]}
        async def start_with(connection):
            self.mr.db[("filament_db", "inventory")] = dict(kept, connection=connection)
            self.bridge.items, self.bridge.digest = [], None
            self.mr.drop()
            self.bridge.cache_loaded = False
            await until(lambda: self.bridge.cache_loaded, "read at the start")
            return [x["id"] for x in self.bridge.items]
        # filament-db.sh connect changed the string while the bridge was not
        # running: what is kept is of the database before
        self.assertEqual(await start_with([1, 2]), [])
        # (and one of this connection is used)
        self.assertEqual(await start_with(self.bridge._conn_stamp()), ["old"])
        # Nothing in it says what the string is
        self.assertNotIn("example", json.dumps(self.mr.db[("filament_db", "inventory")]))

    async def test_a_restart_refused_or_late(self):
        conn = os.path.join(self.dir, "connection.env")
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.state == "answering", "answering")
        # Refused: Filament DB goes on with the database before; the new
        # string is kept, and nothing is read for it
        self.mr.refuse = {"restart"}
        r = await self.mr.call_agent("connect", {"connection_string": "mongodb://example/other"})
        self.mr.refuse = set()
        self.assertIn("nothing is read with it until", r["error"]["message"])
        self.assertNotIn("other", r["error"]["message"])
        self.assertEqual(open(conn).read(), "MONGODB_URI=mongodb://example/other\n")
        await until(lambda: self.bridge.error and "not started again" in self.bridge.error,
                    "said", timeout=5)
        self.assertEqual((self.bridge.items, self.bridge.state), ([], "connecting"))
        # Started again by hand: read
        self.mr.start_service()
        await until(lambda: self.bridge.state == "answering" and self.bridge.items,
                    "read with it", timeout=5)
        # A restart that is done, but whose answer comes too late: the same
        # rule finds that it started with the new string
        self.addCleanup(setattr, fb, "SERVICE_TIMEOUT", fb.SERVICE_TIMEOUT)
        fb.SERVICE_TIMEOUT = 0.3
        self.mr.slow = {"restart": 1.0}
        r = await self.mr.call_agent("connect", {"connection_string": "mongodb://example/third"})
        self.mr.slow = {}
        self.assertIn("error", r)
        self.assertEqual(open(conn).read(), "MONGODB_URI=mongodb://example/third\n")
        await until(lambda: self.bridge.state == "answering" and self.bridge.items
                    and self.mr.db[("filament_db", "inventory")]["connection"]
                    == self.bridge._conn_stamp(), "read and kept with it", timeout=5)

    async def test_an_answer_cut_off(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        self.fdb.mode = "short"
        self.switch_on()
        await until(lambda: self.bridge.state == "unreachable", "unreachable, not ended")
        self.assertIn("does not know", self.bridge.error)
        self.fdb.mode = "ok"
        await until(lambda: self.bridge.state == "answering", "answering again", timeout=5)

    async def test_a_save_that_failed_is_made_again(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        self.switch_on()
        kept = lambda: [x["id"] for x in
                        self.mr.db[("filament_db", "inventory")]["items"]]
        await until(lambda: "v1" in kept(), "read and kept")
        # A filament less in Filament DB, and Moonraker does not keep it now
        self.mr.refuse_keys = {("filament_db", "inventory")}
        self.fdb.rows = [r for r in self.fdb.rows if r["_id"] != "v1"]
        await until(lambda: [x["id"] for x in self.bridge.items] == ["f2"], "read")
        self.assertIn("v1", kept())
        # It takes it again: the next read of the same list keeps it
        self.mr.refuse_keys = set()
        await until(lambda: kept() == ["f2"], "kept at the next read", timeout=5)

    async def test_switch_and_connect(self):
        conn = os.path.join(self.dir, "connection.env")
        secret = "mongodb+srv://someone:pa55word@cluster0.example.mongodb.net/db"
        st = await self.ask("status")
        self.assertEqual((st["installed"], st["connection"]), (True, False))
        # Not on without a connection string
        r = await self.mr.call_agent("switch", {"on": True})
        self.assertIn("no connection string", r["error"]["message"])
        self.assertFalse(os.path.exists(self.switch))
        # What is no connection string is refused, and not said back
        for bad in ("http://example.com/", "mongodb+srv://a b@x/db", "", 5):
            r = await self.mr.call_agent("connect", {"connection_string": bad})
            self.assertIn("error", r, bad)
            self.assertNotIn("a b@x", r["error"]["message"])
        self.assertFalse(os.path.exists(conn))
        # A good one is kept for this user alone, and never given out
        st = await self.ask("connect", {"connection_string": secret})
        self.assertEqual(open(conn).read(), "MONGODB_URI=%s\n" % (secret,))
        self.assertEqual(os.stat(conn).st_mode & 0o777, 0o600)
        self.assertTrue(st["connection"])
        self.assertNotIn("pa55word", json.dumps(st))
        self.assertEqual(self.mr.services, [], "connect while off started something")
        # On: the switch, Moonraker starts it, and it is read
        st = await self.ask("switch", {"on": True})
        self.assertTrue(os.path.exists(self.switch))
        self.assertEqual(self.mr.services, [("start", "filament-db")])
        self.assertEqual(st["state"], "connecting")
        await until(lambda: self.bridge.state == "answering", "answering")
        # A new string while on: Moonraker restarts it
        await self.ask("connect", {"connection_string": secret + "2"})
        self.assertEqual(self.mr.services[-1], ("restart", "filament-db"))
        # Off, and forget
        st = await self.ask("switch", {"on": False})
        self.assertEqual((st["enabled"], st["connection"]), (False, True))
        self.assertFalse(os.path.exists(self.switch))
        self.assertEqual(self.mr.services[-1], ("stop", "filament-db"))
        st = await self.ask("forget")
        self.assertFalse(st["connection"] or os.path.exists(conn))
        r = await self.mr.call_agent("switch", {"on": "yes"})
        self.assertIn("error", r)
        # Without the install there is nothing to switch
        self.bridge.etc = os.path.join(self.dir, "missing")
        r = await self.mr.call_agent("switch", {"on": True})
        self.assertIn("not installed", r["error"]["message"])
        self.assertFalse((await self.ask("status"))["installed"])

    # The record of used filament
    def klipper(self, kid, extruded, spools):
        self.mr.klipper = {
            "indx_toolchanger": {"extruded": extruded, "extruded_id": kid},
            "filaments": {"slots": [{"material": "PLA", "spool_id": s,
                                     "filament_id": None} for s in spools]},
            "configfile": {"settings": {"extruder": {"filament_diameter": 1.75}}}}

    async def a_print(self, job_id, extruded_end, status="completed",
                      started=1766145600.0):
        job = {"job_id": job_id, "filename": "parts/bracket.gcode",
               "start_time": started, "status": "in_progress"}
        await self.mr.notify("notify_history_changed", {"action": "added", "job": job})
        await until(lambda: [(self.bridge.rec["started"] or {}).get(k)
                             for k in ("job", "started")] == [job_id, started],
                    "the start of the print")
        self.mr.klipper["indx_toolchanger"]["extruded"] = extruded_end
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status=status)})

    async def record_on(self):
        conn = os.path.join(self.dir, "connection.env")
        with open(conn, "w") as f:
            f.write("MONGODB_URI=mongodb://example\n")
        self.switch_on()
        # (and the first read is over: what asks for one meanwhile gets that)
        await until(lambda: self.bridge.state == "answering"
                    and self.bridge.reading.done(), "answering")
        st = await self.ask("record", {"on": True})
        self.assertEqual(st["record"], {"on": True, "pending": 0, "printing": False,
                                        "last": None, "saved": True})

    async def test_record_a_print(self):
        await self.record_on()
        self.klipper("k1", [10., 20., 30.], ["s1", "s4", None])
        await self.a_print("00000A", [1010., 520., 30.], status="cancelled")
        await until(lambda: self.fdb.posted, "the record in Filament DB")
        posted = self.fdb.posted[0]
        self.assertEqual(posted["usage"], [{"filamentId": "v1", "spoolId": "s1",
                                            "grams": 3.0}])
        self.assertEqual((posted["jobLabel"], posted["source"]), ("bracket.gcode", "other"))
        self.assertEqual(
            posted["notes"], "Recorded by the printer %s (Moonraker job "
            "00000A, started 2025-12-19T12:00:00+00:00): T0 3 g"
            % (self.bridge.rec["printer"],))
        await until(lambda: (self.bridge.rec["last"] or {}).get("result") == "recorded",
                    "recorded")
        # (kept and said after that)
        await until(lambda: any(e == "recorded" for e, d in self.mr.events),
                    "its event")
        st = await self.ask("status")
        last = st["record"]["last"]
        self.assertEqual((last["job"], last["file"], last["status"], last["tools"]),
                         ("00000A", "bracket.gcode", "cancelled",
                          [{"tool": 0, "grams": 3.0,
                            "label": "Examplevendor PLA Ocean Blue Roll 1"}]))
        self.assertEqual(last["skipped"],
                         ["T1: Filament DB has no density for Othervendor PETG Black"])
        self.assertEqual(st["record"]["pending"], 0)
        self.assertIn(("recorded", last), self.mr.events)
        kept = self.mr.db[("filament_db", "record")]
        self.assertEqual((kept["on"], kept["pending"], kept["started"]),
                         (True, [], None))
        self.assertEqual(kept["done"],
                         [{"job": "00000A", "started": 1766145600.0}])
        # Nothing else was written to Filament DB
        self.assertEqual([g for g in self.fdb.gets if not g.startswith("/api/")],
                         ["POST /api/print-history"])

    async def test_record_waits_and_goes_once(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        # Filament DB takes it, but its answer is lost
        self.fdb.post_mode = "lost"
        await self.a_print("00000B", [1000., 0., 0.])
        await until(lambda: self.fdb.posted, "the first try")
        await until(lambda: self.bridge.state == "answering" and
                    not self.bridge.recording.locked(), "after the first try")
        self.assertEqual(self.bridge.rec["pending"][0]["attempts"], 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "waiting")
        # A lookup in the print history that fails keeps it waiting
        self.fdb.post_mode, self.fdb.history_mode = "ok", "error"
        await until(lambda: sum(g.startswith("/api/print-history?") for g in self.fdb.gets) >= 2,
                    "looked up twice", timeout=8)
        self.assertEqual(len(self.bridge.rec["pending"]), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "waiting")
        # The next try finds it there and does not send it again
        self.fdb.history_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(len(self.fdb.posted), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        self.assertEqual(self.bridge.rec["done"],
                         [{"job": "00000B", "started": 1766145600.0}])

    async def test_record_waits_for_the_spools(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", "s9", None])
        # Filament DB does not answer when the print ends: what Klipper counted
        # waits, and no spool is taken as deleted
        self.fdb.mode = "error"
        self.bridge.items = []      # (and nothing kept from before)
        await self.a_print("000011", [1000., 400., 0.])
        await until(lambda: (self.bridge.rec["last"] or {}).get("job") == "000011",
                    "the end of the print")
        self.assertEqual(self.bridge.rec["last"]["result"], "waiting")
        self.assertEqual(len(self.bridge.rec["pending"]), 1)
        self.assertIn("counted", self.bridge.rec["pending"][0])
        self.assertEqual(self.fdb.posted, [])
        # It answers again: on its spools of now
        self.fdb.mode = "ok"
        await until(lambda: self.fdb.posted, "the record in Filament DB", timeout=8)
        self.assertEqual(self.fdb.posted[0]["usage"], [{"filamentId": "v1",
                                                        "spoolId": "s1", "grams": 3.0}])
        await until(lambda: (self.bridge.rec["last"] or {}).get("result") == "recorded",
                    "recorded")
        self.assertEqual(self.bridge.rec["last"]["skipped"],
                         ["T1: its spool is not in Filament DB (deleted or retired)"])
        self.assertEqual(self.bridge.rec["pending"], [])

    async def test_record_waits_after_a_503(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"
        await self.a_print("000012", [1000., 0., 0.])
        await until(lambda: any(g == "POST /api/print-history" for g in self.fdb.gets),
                    "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        self.assertEqual(len(self.bridge.rec["pending"]), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "waiting")
        self.fdb.post_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(len(self.fdb.posted), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")

    async def test_record_off_keeps_it_waiting(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.mode = "error"
        await self.a_print("000013", [1000., 0., 0.])
        await until(lambda: (self.bridge.rec["last"] or {}).get("job") == "000013",
                    "the end of the print")
        await self.ask("record", {"on": False})
        self.fdb.mode = "ok"
        await until(lambda: self.bridge.state == "answering", "answering again")
        await asyncio.sleep(1.)         # (some reads: POLL is 0.3 s here)
        self.assertEqual((self.fdb.posted, len(self.bridge.rec["pending"])), ([], 1))
        # On again: it goes
        await self.ask("record", {"on": True})
        await until(lambda: self.fdb.posted, "sent when on again", timeout=8)
        self.assertEqual(self.fdb.posted[0]["usage"][0]["spoolId"], "s1")

    async def test_record_off_while_its_try_is_kept(self):
        # (#229) switched off while the try is written to Moonraker: no POST
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        keep, armed = self.bridge._keep_record, [True]
        async def keep_record():
            if armed[0] and any(r["attempts"] for r in self.bridge.rec["pending"]):
                armed[0] = False
                await self.bridge.handle("record", {"on": False})
            return await keep()
        self.bridge._keep_record = keep_record
        await self.a_print("000041", [1000., 0., 0.])
        await until(lambda: not armed[0], "switched off during the write")
        await until(lambda: not self.bridge.recording.locked(), "after the try")
        await asyncio.sleep(1.)
        self.assertEqual((self.fdb.posted, len(self.bridge.rec["pending"])), ([], 1))
        # On again: looked up, and sent once
        await self.ask("record", {"on": True})
        await until(lambda: not self.bridge.rec["pending"], "sent when on again",
                    timeout=8)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")

    async def test_record_off_while_the_history_is_read(self):
        # (#229) switched off while a retry looks in the print history
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"
        await self.a_print("000042", [1000., 0., 0.])
        await until(lambda: any(g == "POST /api/print-history" for g in self.fdb.gets),
                    "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        loop, there, armed = asyncio.get_running_loop(), self.bridge._already_there, [True]
        def already_there(rec):
            if armed[0]:
                armed[0] = False
                asyncio.run_coroutine_threadsafe(
                    self.bridge.handle("record", {"on": False}), loop).result(5)
            return there(rec)
        self.bridge._already_there = already_there
        self.fdb.post_mode = "ok"
        await until(lambda: not armed[0], "switched off during the lookup", timeout=8)
        await until(lambda: not self.bridge.recording.locked(), "after the lookup")
        await asyncio.sleep(1.)
        self.assertEqual((self.fdb.posted, len(self.bridge.rec["pending"])), ([], 1))
        await self.ask("record", {"on": True})
        await until(lambda: not self.bridge.rec["pending"], "sent when on again",
                    timeout=8)
        self.assertEqual(len(self.fdb.posted), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")

    async def test_record_off_while_a_start_is_read(self):
        # (#281) switched off while Klipper is read at a print's start, and on
        # again before it ends (after the reading, or during it): that print
        # is not counted, and the next one is
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        read, held = self.bridge._klipper, asyncio.Event()
        async def klipper():
            k = await read()
            await held.wait()
            return k
        self.bridge._klipper = klipper
        for job_id, cycle in (("000045", False), ("000046", True)):
            held.clear()
            job = {"job_id": job_id, "filename": "parts/bracket.gcode",
                   "start_time": 1766145600.0, "status": "in_progress"}
            self.mr.klipper["indx_toolchanger"]["extruded"] = [0., 0., 0.]
            await self.mr.notify("notify_history_changed",
                                 {"action": "added", "job": job})
            await until(self.bridge.lifecycle.locked, "the start is read")
            st = await self.bridge.handle("record", {"on": False})
            self.assertEqual((st["record"]["on"], st["record"]["printing"]),
                             (False, False))
            if cycle:
                await self.bridge.handle("record", {"on": True})
            held.set()
            await until(lambda: not self.bridge.lifecycle.locked(), "read")
            st = await self.bridge.handle("record", {"on": True})
            self.assertFalse(st["record"]["printing"], job_id)
            self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
            await self.mr.notify("notify_history_changed", {
                "action": "finished", "job": dict(job, status="completed")})
            await until(lambda: (self.bridge.rec["last"] or {}).get("job")
                        == job_id, "its end")
            self.assertEqual(self.bridge.rec["last"]["result"], "nothing")
            self.assertEqual((self.fdb.posted, self.bridge.rec["pending"]),
                             ([], []), job_id)
        # The next print, with the record on: counted and sent
        self.bridge._klipper = read
        self.mr.klipper["indx_toolchanger"]["extruded"] = [0., 0., 0.]
        await self.a_print("000047", [1000., 0., 0.])
        await until(lambda: (self.bridge.rec["last"] or {}).get("result")
                    == "recorded", "recorded")
        self.assertEqual(len(self.fdb.posted), 1)
        self.assertIn("(Moonraker job 000047, ", self.fdb.posted[0]["notes"])

    async def test_record_switched_while_a_start_waits(self):
        # (#330) the start of a print comes while the reading of the one before
        # holds the lock, and the record is switched before it gets it: the
        # print is not counted when the record was off as it came, or was
        # switched off meanwhile, and the next one is
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        for job_id, before, meanwhile in (("000048", [False], [True]),
                                          ("000049", [], [False, True])):
            job = {"job_id": job_id, "filename": "parts/bracket.gcode",
                   "start_time": 1766145600.0, "status": "in_progress"}
            self.mr.klipper["indx_toolchanger"]["extruded"] = [0., 0., 0.]
            async with self.bridge.lifecycle:
                for on in before:
                    await self.ask("record", {"on": on})
                await self.mr.notify("notify_history_changed",
                                     {"action": "added", "job": job})
                # (over the same socket: the bridge has the start by then)
                for on in meanwhile:
                    await self.ask("record", {"on": on})
            await asyncio.sleep(0.2)
            st = await self.ask("status")
            self.assertEqual((st["record"]["on"], st["record"]["printing"]),
                             (True, False), job_id)
            self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
            await self.mr.notify("notify_history_changed", {
                "action": "finished", "job": dict(job, status="completed")})
            await until(lambda: (self.bridge.rec["last"] or {}).get("job")
                        == job_id, "its end")
            self.assertEqual(self.bridge.rec["last"]["result"], "nothing")
            self.assertEqual((self.fdb.posted, self.bridge.rec["pending"]),
                             ([], []), job_id)
        # The next print, which waits for the lock with nothing switched
        self.mr.klipper["indx_toolchanger"]["extruded"] = [0., 0., 0.]
        job = dict(job, job_id="000050")
        async with self.bridge.lifecycle:
            await self.mr.notify("notify_history_changed",
                                 {"action": "added", "job": job})
            await self.ask("record", {"on": True})      # (on as before)
        await until(lambda: (self.bridge.rec["started"] or {}).get("job")
                    == "000050", "the start of the next")
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="completed")})
        await until(lambda: (self.bridge.rec["last"] or {}).get("result")
                    == "recorded", "recorded")
        self.assertEqual(self.posts(), 1)
        self.assertIn("(Moonraker job 000050, ", self.fdb.posted[0]["notes"])

    async def retired_after_a_try(self, job_id, post_mode, t1=None):
        """A print of 1000 mm on s1 (and on t1) whose first try ends with
        post_mode, and s1 retired since: the inventory was read without it,
        and the print history was not read yet."""
        self.klipper("k1", [0., 0., 0.], ["s1", t1, None])
        self.fdb.post_mode, self.fdb.history_mode = post_mode, "error"
        posts = self.posts()
        await self.a_print(job_id, [1000., 1000. if t1 else 0., 0.])
        await until(lambda: self.posts() > posts, "the first try")
        await until(lambda: not self.bridge.recording.locked(),
                    "after the first try")
        rows = json.loads(json.dumps(self.fdb.rows))
        for r in rows:
            for sp in r["spools"]:
                sp["retired"] = sp["retired"] or sp["_id"] == "s1"
        self.fdb.rows = rows
        await until(lambda: not self.s1_in_use(), "the inventory without it",
                    timeout=8)
        looked = len(self.lookups())
        await until(lambda: len(self.lookups()) > looked + 1,
                    "looked for in the print history", timeout=8)
        await until(lambda: not self.bridge.recording.locked(), "after it")
        # A print history that is not read tells nothing: it waits, whole
        self.assertEqual([(p["job"], p["attempts"], p["skipped"])
                          for p in self.bridge.rec["pending"]],
                         [(job_id, 1, [])], self.bridge.rec["last"])
        self.assertEqual(self.bridge.rec["last"]["result"], "waiting")
        self.fdb.post_mode = "ok"
        return posts + 1

    def s1_in_use(self):
        return any(sp["id"] == "s1" for x in self.bridge.items
                   for sp in x["spools"])

    def lookups(self):
        return [g for g in self.fdb.gets
                if g.startswith("/api/print-history?")]

    T0_ROLL_1 = [{"tool": 0, "grams": 3.0,
                  "label": "Examplevendor PLA Ocean Blue Roll 1"}]
    T0_GONE = "T0: its spool is not in Filament DB (deleted or retired)"

    async def test_a_spool_retired_after_a_lost_answer(self):
        # (#335) taken, its answer lost, and its spool retired before it was
        # found in the print history: that has it, so it is recorded
        self.fdb.rows = [VARIANT, TEMPLATE]
        await self.record_on()
        posts = await self.retired_after_a_try("000071", "lost")
        self.fdb.history_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "found", timeout=8)
        last = self.bridge.rec["last"]
        self.assertEqual((last["job"], last["result"], last["tools"]),
                         ("000071", "recorded", self.T0_ROLL_1))
        self.assertEqual(last["skipped"], [])
        self.assertEqual(self.bridge.rec["done"],
                         [{"job": "000071", "started": 1766145600.0}])
        self.assertEqual((self.posts(), len(self.fdb.posted)), (posts, 1))

    async def test_a_spool_retired_and_a_history_that_does_not_tell(self):
        # (#335) ... and a print history that never tells: unsure, with what
        # was sent, right away or after a week
        self.addCleanup(setattr, fb, "HISTORY_LIMIT", fb.HISTORY_LIMIT)
        self.fdb.rows = [VARIANT, TEMPLATE]
        await self.record_on()
        rows = self.fdb.rows
        for job_id, week in (("000072", False), ("000073", True)):
            self.fdb.rows, self.fdb.history_body = rows, None
            await until(self.s1_in_use, "s1 in use", timeout=8)
            posts = await self.retired_after_a_try(job_id, "lost")
            if week:
                self.bridge.rec["pending"][0]["queued"] -= 8 * 86400
            else:
                # (a full answer, of newer prints)
                fb.HISTORY_LIMIT = 1
                self.fdb.history_body = json.dumps([{
                    "_id": "n0", "startedAt": "2026-12-20T10:00:00Z",
                    "usage": []}]).encode()
                self.fdb.history_mode = "ok"
            await until(lambda: not self.bridge.rec["pending"], "dropped",
                        timeout=8)
            last = self.bridge.rec["last"]
            self.assertEqual((last["job"], last["result"], last["tools"]),
                             (job_id, "unsure", self.T0_ROLL_1))
            self.assertIn("weights of its spools", last["message"])
            self.assertEqual(self.posts(), posts)

    async def test_a_spool_retired_and_nothing_taken(self):
        # (#335) a try that Filament DB did not take, as its print history
        # shows, and a print that was never tried: nothing on a retired spool
        self.fdb.rows = [VARIANT, TEMPLATE]
        await self.record_on()
        rows = self.fdb.rows
        posts = await self.retired_after_a_try("000074", "503")
        self.fdb.history_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "dropped",
                    timeout=8)
        last = self.bridge.rec["last"]
        self.assertEqual((last["job"], last["result"], last["tools"]),
                         ("000074", "nothing", []))
        self.assertEqual(last["skipped"], [self.T0_GONE])
        self.assertEqual((self.posts(), self.fdb.posted), (posts, []))
        # Never tried: Moonraker does not keep its try
        self.fdb.rows = rows
        await until(self.s1_in_use, "s1 in use", timeout=8)
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.mr.refuse_keys = {("filament_db", "record")}
        await self.a_print("000075", [1000., 0., 0.])
        await until(lambda: self.bridge.rec["pending"]
                    and not self.bridge.recording.locked(), "it waits")
        rec = self.bridge.rec["pending"][0]
        self.assertEqual((rec["attempts"], len(rec["usage"])), (0, 1))
        looked, self.fdb.rows = len(self.lookups()), []
        await until(lambda: not self.bridge.rec["pending"], "dropped",
                    timeout=8)
        self.mr.refuse_keys = set()
        last = self.bridge.rec["last"]
        self.assertEqual((last["job"], last["result"], last["skipped"]),
                         ("000075", "nothing", [self.T0_GONE]))
        self.assertEqual((self.posts(), len(self.lookups())), (posts, looked))

    async def test_one_of_two_spools_retired_after_a_try(self):
        # (#335) two tools, the spool of the first retired after a try: what
        # was taken is said whole, and what was not goes without that spool.
        # It is looked for by a filament that is still in use, as before
        self.fdb.rows = rows = [
            dict(VARIANT, spools=VARIANT["spools"][:1]), TEMPLATE,
            dict(NO_TARE, density=1.27)]
        await self.record_on()
        for job_id, post_mode, tools in (("000076", "lost", [0, 1]),
                                         ("000077", "503", [1])):
            self.fdb.rows = rows
            await until(self.s1_in_use, "s1 in use", timeout=8)
            posts = await self.retired_after_a_try(job_id, post_mode, "s4")
            self.fdb.history_mode = "ok"
            await until(lambda: not self.bridge.rec["pending"], "settled",
                        timeout=8)
            last = self.bridge.rec["last"]
            self.assertEqual((last["job"], last["result"],
                              [t["tool"] for t in last["tools"]]),
                             (job_id, "recorded", tools))
            self.assertEqual(last["skipped"],
                             [] if 0 in tools else [self.T0_GONE])
            self.assertIn("filamentId=f2", self.lookups()[-1])
            # (sent again only when it was not taken)
            self.assertEqual(self.posts(), posts + (post_mode == "503"))
            self.assertEqual([u["spoolId"] for u in
                              self.fdb.posted[-1]["usage"]],
                             ["s1", "s4"] if 0 in tools else ["s4"])
        self.assertEqual(len(self.fdb.posted), 2)

    async def test_history_of_another_shape(self):
        # (#230) taken, its answer lost, and the print history answers 200 in
        # a shape that tells nothing: it is not sent again, but waits
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "lost"
        await self.a_print("000043", [1000., 0., 0.])
        await until(lambda: self.fdb.posted, "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        self.fdb.post_mode = "ok"
        for body in (b"{}", b"null", b'{"error":"busy"}', b"[null]",
                     b'{"a":[],"b":[]}', b'{"errors":[]}',
                     b'[{"error":"busy"}]', b"[{}]",
                     b'{"results":[],"error":"busy"}',
                     b'{"data":[],"total":0}',
                     b'[{"_id":"ph9","startedAt":null,"usage":[]}]'):
            self.fdb.history_body = body
            looked = sum(g.startswith("/api/print-history?") for g in self.fdb.gets)
            await until(lambda: sum(g.startswith("/api/print-history?")
                                    for g in self.fdb.gets) > looked,
                        "a lookup with %r" % (body,), timeout=8)
            await until(lambda: not self.bridge.recording.locked(), "after it")
            self.assertEqual(self.fdb.gets.count("POST /api/print-history"), 1, body)
            self.assertEqual(len(self.bridge.rec["pending"]), 1, body)
        # A history that can be read again: it is found there, not sent again
        self.fdb.history_body = None
        await until(lambda: not self.bridge.rec["pending"], "found", timeout=8)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")

    async def test_a_week_after_a_try(self):
        # (#264) a try went out and its answer was lost; for a week its
        # lookups tell nothing: Filament DB may have it, so it ends unsure
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "lost"
        await self.a_print("000044", [1000., 0., 0.])
        await until(lambda: self.fdb.posted, "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        self.fdb.post_mode, self.fdb.history_body = "ok", b"{}"
        self.bridge.rec["pending"][0]["queued"] -= 8 * 86400
        await until(lambda: not self.bridge.rec["pending"], "dropped", timeout=10)
        last = self.bridge.rec["last"]
        self.assertEqual(last["result"], "unsure")
        self.assertIn("weights of its spools", last["message"])
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), 1)
        # ... and one that never went out is not recorded, and says so
        self.fdb.mode = "error"
        await self.a_print("000045", [2000., 0., 0.])
        await until(lambda: (self.bridge.rec["last"] or {}).get("job") == "000045",
                    "the end of the print")
        self.assertEqual(self.bridge.rec["pending"][0]["attempts"], 0)
        self.bridge.rec["pending"][0]["queued"] -= 8 * 86400
        self.fdb.mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "dropped", timeout=10)
        self.assertEqual(self.bridge.rec["last"]["result"], "dropped")
        self.assertIn("not recorded", self.bridge.rec["last"]["message"])

    async def test_record_sent_only_after_its_try_is_kept(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.mode = "error"
        await self.a_print("000014", [1000., 0., 0.])
        await until(lambda: (self.bridge.rec["last"] or {}).get("job") == "000014",
                    "the end of the print")
        # Moonraker does not keep it now: nothing goes to Filament DB
        self.mr.refuse_keys = {("filament_db", "record")}
        self.fdb.mode = "ok"
        await until(lambda: self.bridge.state == "answering", "answering again")
        await asyncio.sleep(1.)
        self.assertEqual(self.fdb.posted, [])
        self.assertEqual(self.bridge.rec["pending"][0]["attempts"], 0)
        self.mr.refuse_keys = set()
        await until(lambda: self.fdb.posted, "sent once it is kept", timeout=8)
        await until(lambda: not self.bridge.rec["pending"], "done")
        self.assertEqual(len(self.fdb.posted), 1)

    async def test_another_printer_with_the_same_job(self):
        await self.record_on()
        # A record of another printer that shares this Filament DB, of a job
        # with the same id
        # with the same id (and one in the form without a printer, which is
        # what two printers had in common before)
        other = {"usage": [{"filamentId": "v1", "spoolId": "s9", "grams": 3.0}],
                 "startedAt": "2025-12-19T12:00:00+00:00"}
        self.fdb.posted += [
            dict(other, _id="ph0", notes=
                 "Recorded by the printer ffffffff (Moonraker job 000015): T0 3 g"),
            dict(other, _id="ph1", notes=
                 "Recorded by the printer (Moonraker job 000015): T0 3 g")]
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"      # (a first try, so it is looked up)
        await self.a_print("000015", [1000., 0., 0.])
        await until(lambda: any(g == "POST /api/print-history" for g in self.fdb.gets),
                    "the first try")
        self.fdb.post_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(len(self.fdb.posted), 3, "taken for another printer's")
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")

    # (#556) Moonraker numbers a job one higher than the newest job of its
    # history.  Once the owner has deleted that one in Mainsail, or all of
    # them, the next print has the number of an earlier print.  It is another
    # print, by the time of its start: recorded, and not taken for the one
    # that is done, here or in Filament DB's print history
    DAY_LATER = 1766232000.0
    BOTH = [("2025-12-19T12:00:00+00:00", 3.0),
            ("2025-12-20T12:00:00+00:00", 6.0)]

    def sent(self):
        return [(p["startedAt"], p["usage"][0]["grams"])
                for p in self.fdb.posted]

    async def test_a_job_number_used_again(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        await self.a_print("00000A", [1000., 0., 0.])
        await until(lambda: (self.bridge.rec["last"] or {}).get("result")
                    == "recorded", "the first print")
        # The next print gets that number again, a day later: 2 m.  Its first
        # try is not taken, so it is looked up in the print history, which
        # has the first print's record under the same job
        self.fdb.post_mode = "503"
        await self.a_print("00000A", [3000., 0., 0.], started=self.DAY_LATER)
        await until(lambda: self.bridge.rec["last"]["result"] == "waiting"
                    and not self.bridge.recording.locked()
                    and (self.posts() == 2 or not self.bridge.rec["pending"]),
                    "the first try of the second print")
        self.assertEqual(
            [(p["started"], p["attempts"] > 0)
             for p in self.bridge.rec["pending"]], [(self.DAY_LATER, True)],
            "the second print (2 m, 6 g of s1) does not wait to be sent: "
            "done %s, last %s" % (self.bridge.rec["done"],
                                  self.bridge.rec["last"]))
        self.fdb.post_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(self.sent(), self.BOTH,
                         "the second print is not in Filament DB: %s"
                         % (self.bridge.rec["last"],))
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        self.assertEqual(self.bridge.rec["done"], [
            {"job": "00000A", "started": 1766145600.0},
            {"job": "00000A", "started": self.DAY_LATER}])
        self.assertEqual(
            [p["notes"].split(": ")[0] for p in self.fdb.posted],
            ["Recorded by the printer %s (Moonraker job 00000A, started %s)"
             % (self.bridge.rec["printer"], at) for at, grams in self.BOTH])
        # What a bridge before this kept as done is the number alone: it is
        # of no print that comes now, and stays as it is
        self.bridge.rec["done"] = ["00000A"]
        await self.a_print("00000A", [4000., 0., 0.],
                           started=self.DAY_LATER + 86400.)
        await until(lambda: len(self.fdb.posted) == 3, "the third print")
        await until(lambda: not self.bridge.recording.locked(), "after it")
        self.assertEqual(self.bridge.rec["done"], [
            "00000A", {"job": "00000A", "started": self.DAY_LATER + 86400.}])

    # A record that a bridge before this made and sent, and whose answer was
    # lost: it has no mark kept, and is found in the print history as it was
    # sent then, with the job alone.  It is not sent again
    async def test_a_record_that_an_older_bridge_sent(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode, self.fdb.history_mode = "lost", "error"
        await self.a_print("00000A", [1000., 0., 0.])
        await until(lambda: self.fdb.posted, "taken")
        await until(lambda: not self.bridge.recording.locked(),
                    "after its try")
        rec, = self.bridge.rec["pending"]
        rec.pop("mark", None)
        self.fdb.posted[0]["notes"] = (
            "Recorded by the printer %s (Moonraker job 00000A): T0 3 g"
            % (self.bridge.rec["printer"],))
        self.fdb.post_mode = self.fdb.history_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "found", timeout=8)
        self.assertEqual((self.posts(), self.bridge.rec["last"]["result"]),
                         (1, "recorded"))

    # ... a record that still waits is not replaced by that of the next
    # print: both go, each once
    async def test_a_job_number_used_again_while_its_record_waits(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"
        await self.a_print("00000A", [1000., 0., 0.])
        await until(lambda: self.posts() == 1, "the first try")
        await until(lambda: not self.bridge.recording.locked(),
                    "after the first try")
        await self.a_print("00000A", [3000., 0., 0.], started=self.DAY_LATER)
        await until(lambda: any(p["started"] == self.DAY_LATER
                                for p in self.bridge.rec["pending"]),
                    "the record of the second print")
        await until(lambda: not self.bridge.recording.locked(), "after it")
        self.assertEqual([p["started"] for p in self.bridge.rec["pending"]],
                         [1766145600.0, self.DAY_LATER])
        self.fdb.post_mode = "ok"
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(self.sent(), self.BOTH)

    async def test_record_loaded_after_a_lost_connection(self):
        printer = self.bridge.rec["printer"]
        await until(lambda: ("filament_db", "record") in self.mr.db, "kept at the start")
        self.assertEqual(self.mr.db[("filament_db", "record")]["printer"], printer,
                         "this printer's id is kept")
        self.mr.db[("filament_db", "record")] = {
            "on": True, "started": None, "printer": "0000abcd", "last": None,
            "pending": [{"job": "000016", "usage": [], "attempts": 0}], "done": []}
        # Moonraker goes away while the record is read, at a start
        self.mr.drop_at_get = {("filament_db", "record")}
        self.mr.drop()
        self.bridge.cache_loaded = self.bridge.record_loaded = False
        await until(lambda: self.bridge.record_loaded, "read after the next connect",
                    timeout=8)
        self.assertEqual((self.bridge.rec["on"], self.bridge.rec["printer"],
                          len(self.bridge.rec["pending"])), (True, "0000abcd", 1))
        # Until then a change was refused, and nothing written over
        self.assertEqual(self.mr.db[("filament_db", "record")]["pending"][0]["job"],
                         "000016")

    async def test_no_record_sent_after_filament_db_is_off(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        # A record on its spools already, that waits after a 503
        self.fdb.post_mode = "503"
        await self.a_print("000017", [1000., 0., 0.])
        await until(lambda: any(g == "POST /api/print-history" for g in self.fdb.gets),
                    "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        # The bridge's sender waits for the lock while Filament DB is switched
        # off (whose stopping service would answer 500)
        async with self.bridge.recording:
            await asyncio.sleep(0.6)        # (the loop reads, and its sender waits)
            await self.ask("switch", {"on": False})
            self.fdb.post_mode = "500"
            posts = self.fdb.gets.count("POST /api/print-history")
        await asyncio.sleep(0.5)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), posts,
                         "sent with Filament DB off")
        self.assertEqual(len(self.bridge.rec["pending"]), 1)

    async def test_history_that_does_not_tell(self):
        self.addCleanup(setattr, fb, "HISTORY_LIMIT", getattr(fb, "HISTORY_LIMIT", 1000))
        fb.HISTORY_LIMIT = 3
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        # Filament DB takes it, but its answer is lost
        self.fdb.post_mode = "lost"
        await self.a_print("000018", [1000., 0., 0.])
        await until(lambda: self.fdb.posted, "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        # Newer prints of other printers fill what one answer of the print
        # history gives (HISTORY_LIMIT, 3 here): this print's is not in it
        for i in range(3):
            self.fdb.posted.append({"_id": "n%d" % i, "startedAt": "2026-12-2%dT10:00:00Z" % i,
                                    "notes": "Recorded by the printer ffffffff (Moonraker job 0000%02d)" % i,
                                    "usage": [{"filamentId": "v1", "spoolId": "s9", "grams": 1.0}]})
        self.fdb.post_mode = "ok"
        await until(lambda: (self.bridge.rec["last"] or {}).get("result") == "unsure",
                    "not sent again, and said", timeout=8)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), 1)
        self.assertEqual(self.bridge.rec["pending"], [])
        self.assertIn("weights of its spools", self.bridge.rec["last"]["message"])

    async def test_a_post_answer_cut_off(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "short"
        # Taken, and the answer cut off: a wait as any (not an error that a
        # catch-all of the loop takes); the next round looks it up, finds it,
        # and does not send it again
        with self.assertNoLogs(level="ERROR"):
            await self.a_print("000019", [1000., 0., 0.])
            await until(lambda: self.fdb.posted, "taken")
            await until(lambda: not self.bridge.rec["pending"], "found", timeout=8)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), 1)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")

    async def test_a_record_waits_for_its_own_database(self):
        await self.record_on()          # (connected to mongodb://example)
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"
        await self.a_print("000020", [1000., 0., 0.])
        await until(lambda: any(g == "POST /api/print-history" for g in self.fdb.gets),
                    "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        db = self.bridge.rec["pending"][0].get("db")
        # Another database: the record is neither sent to it nor checked against it
        posts = self.fdb.gets.count("POST /api/print-history")
        self.fdb.post_mode = "ok"
        await self.ask("connect", {"connection_string": "mongodb://example/other"})
        await until(lambda: self.bridge.state == "answering", "answering", timeout=5)
        await asyncio.sleep(1.)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), posts)
        self.assertEqual([p["job"] for p in self.bridge.rec["pending"]], ["000020"])
        # Back to the first one (the same string, a new file): it goes
        await self.ask("connect", {"connection_string": "mongodb://example"})
        await until(lambda: not self.bridge.rec["pending"], "sent to its own", timeout=8)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        # Nothing of the string in the id, and its key as private as the string
        self.assertTrue(db and "example" not in db, db)
        key = os.path.join(self.dir, "bridge.key")
        self.assertEqual(os.stat(key).st_mode & 0o777, 0o600)

    async def test_a_print_belongs_to_the_database_of_its_start(self):
        await self.record_on()          # (connected to mongodb://example)
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        job = {"job_id": "000021", "filename": "parts/bracket.gcode",
               "start_time": 1766145600.0, "status": "in_progress"}
        await self.mr.notify("notify_history_changed", {"action": "added", "job": job})
        await until(lambda: (self.bridge.rec["started"] or {}).get("job") == "000021",
                    "the start of the print")
        first = self.bridge._db_id()
        self.assertEqual(self.bridge.rec["started"]["db"], first)
        # Another database is connected during the print, one without its
        # spools (the stand-in answers with it from its restart on, and with
        # the first one again from the next)
        rows, restarts = self.fdb.rows, []
        def restart(verb):
            if verb == "restart":
                restarts.append(verb)
                self.fdb.rows = [] if len(restarts) == 1 else rows
        self.mr.on_service = restart
        await self.ask("connect", {"connection_string": "mongodb://example/other"})
        await until(lambda: self.bridge.state == "answering", "answering", timeout=5)
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="completed")})
        await until(lambda: (self.bridge.rec["last"] or {}).get("job") == "000021",
                    "the end of the print")
        await asyncio.sleep(1.)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), 0,
                         "sent to the database connected at its end: %r" % (
                             (first, self.bridge._db_id(), self.fdb.posted,
                              self.bridge.rec["last"]),))
        # The one of its start again: it goes there
        self.assertEqual([p["job"] for p in self.bridge.rec["pending"]], ["000021"],
                         "taken as not in Filament DB")
        await self.ask("connect", {"connection_string": "mongodb://example"})
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        self.assertEqual(self.fdb.posted[0]["usage"][0]["spoolId"], "s1")

    def connection_over_ssh(self, text, written=None):
        # filament-db.sh connect: it takes no lock of the bridge
        conn = os.path.join(self.dir, "connection.env")
        with open(conn + ".new", "w") as f:
            f.write("MONGODB_URI=%s\n" % (text,))
        if written is not None:
            os.utime(conn + ".new", (written, written))
        os.replace(conn + ".new", conn)

    def posts(self):
        return self.fdb.gets.count("POST /api/print-history")

    async def ends_on_another_database(self, job, first):
        """Its end at 1000 mm with another database connected, which has the
        same spool ids: nothing goes there, and it goes when the database of
        its start (first, its id) is connected again."""
        posts = self.posts()
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="completed")})
        await until(lambda: (self.bridge.rec["last"] or {}).get("job")
                    == job["job_id"], "the end of the print")
        await until(lambda: self.bridge.state == "answering", "answering")
        await asyncio.sleep(0.6)        # (some reads: POLL is 0.3 s here)
        self.assertEqual(self.posts(), posts, "sent to the other database")
        self.assertEqual([(p["job"], p["db"])
                          for p in self.bridge.rec["pending"]],
                         [(job["job_id"], first)])
        self.assertEqual(self.bridge.rec["last"]["result"], "waiting")
        await self.ask("connect", {"connection_string": "mongodb://example"})
        self.assertEqual(self.bridge._db_id(), first)
        await until(lambda: not self.bridge.rec["pending"], "sent to its own",
                    timeout=8)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        self.assertEqual(self.posts(), posts + 1)
        self.assertEqual(self.fdb.posted[-1]["usage"], [
            {"filamentId": "v1", "spoolId": "s1", "grams": 3.0}])

    async def test_another_database_while_a_start_is_read(self):
        # (#301) another database is connected while Klipper is read at a
        # print's start, or while that reading waits for the one of the print
        # before: the print is of the database that was connected as it began
        await self.record_on()          # (connected to mongodb://example)
        first = self.bridge._db_id()
        read, held = self.bridge._klipper, asyncio.Event()
        async def klipper():
            k = await read()
            await held.wait()
            return k
        self.bridge._klipper = klipper
        for job_id, waits in (("000061", False), ("000062", True)):
            held.clear()
            self.klipper("k1", [0., 0., 0.], ["s1", None, None])
            job = {"job_id": job_id, "filename": "parts/bracket.gcode",
                   "start_time": 1766145600.0, "status": "in_progress"}
            if waits:
                await self.bridge.lifecycle.acquire()
            await self.mr.notify("notify_history_changed",
                                 {"action": "added", "job": job})
            if waits:
                await until(lambda: self.bridge.lifecycle._waiters,
                            "the start waits")
            else:
                await until(self.bridge.lifecycle.locked, "the start is read")
            await self.ask("connect", {
                "connection_string": "mongodb://example/other"})
            await until(lambda: self.bridge.state == "answering", "answering")
            self.assertNotEqual(self.bridge._db_id(), first)
            if waits:
                self.bridge.lifecycle.release()
            held.set()
            await until(lambda: (self.bridge.rec["started"] or {}).get("job")
                        == job_id, "the start of the print")
            self.assertEqual(self.bridge.rec["started"]["db"], first, job_id)
            await self.ends_on_another_database(job, first)
            await until(lambda: self.bridge.state == "answering", "answering")

    async def test_another_database_while_an_end_is_read(self):
        # (#301) ... and while Klipper is read at its end
        await self.record_on()          # (connected to mongodb://example)
        first = self.bridge._db_id()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        job = {"job_id": "000063", "filename": "parts/bracket.gcode",
               "start_time": 1766145600.0, "status": "in_progress"}
        await self.mr.notify("notify_history_changed",
                             {"action": "added", "job": job})
        await until(lambda: (self.bridge.rec["started"] or {}).get("job")
                    == "000063", "the start of the print")
        read = self.bridge._klipper
        async def klipper():
            k = await read()
            await self.bridge.handle("connect", {
                "connection_string": "mongodb://example/other"})
            await until(lambda: self.bridge.state == "answering", "answering")
            return k
        self.bridge._klipper = klipper
        await self.ends_on_another_database(job, first)

    async def test_no_database_at_a_start(self):
        # (#301) no connection string as the print begins, one before it ends:
        # it is not known whose spools they are, so nothing is recorded
        await self.record_on()
        await self.ask("forget")
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        job = {"job_id": "000064", "filename": "parts/bracket.gcode",
               "start_time": 1766145600.0, "status": "in_progress"}
        await self.mr.notify("notify_history_changed",
                             {"action": "added", "job": job})
        await until(lambda: (self.bridge.rec["started"] or {}).get("job")
                    == "000064", "the start of the print")
        await self.ask("connect", {
            "connection_string": "mongodb://example/other"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.state == "answering", "answering")
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="completed")})
        await until(lambda: (self.bridge.rec["last"] or {}).get("job")
                    == "000064", "the end of the print")
        await asyncio.sleep(0.6)
        self.assertEqual(self.posts(), 0)
        last = self.bridge.rec["last"]
        self.assertEqual(last["result"], "nothing")
        self.assertIn("not known which Filament DB", last["message"])
        self.assertIn(("recorded", last), self.mr.events)
        # ... nor is one that waits since a version that did not say
        self.bridge.rec["pending"] = [{
            "job": "000065", "file": "x.gcode", "started": 1766145600.0,
            "usage": [{"tool": 0, "filamentId": "v1", "spoolId": "s1",
                       "grams": 3.0, "mm": 1000.0, "label": "Roll 1"}],
            "skipped": [], "attempts": 0, "status": "completed",
            "queued": time.time(), "db": None}]
        await until(lambda: not self.bridge.rec["pending"], "dropped",
                    timeout=8)
        self.assertEqual(self.posts(), 0)
        last = self.bridge.rec["last"]
        self.assertEqual((last["job"], last["result"]), ("000065", "dropped"))
        self.assertIn("not known which Filament DB", last["message"])

    async def test_its_database_comes_back_over_ssh(self):
        # (#301) a print waits for its database, and filament-db.sh connect
        # puts that one's string in place; until the bridge has seen it, the
        # inventory is the other one's (without its spool): the print is not
        # worked out with that, and goes on its own spools
        await self.record_on()          # (connected to mongodb://example)
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.mode = "error"
        await self.a_print("000066", [1000., 0., 0.])
        await until(lambda: self.bridge.rec["pending"], "waits")
        self.fdb.mode, rows, self.fdb.rows = "ok", self.fdb.rows, [NO_TARE]
        await self.ask("connect", {
            "connection_string": "mongodb://example/other"})
        await until(lambda: self.bridge.fresh, "the other one read")
        await until(lambda: not self.bridge.recording.locked(), "looked at")
        self.connection_over_ssh("mongodb://example")
        await self.bridge._send_pending()
        self.assertEqual([p["job"] for p in self.bridge.rec["pending"]],
                         ["000066"], self.bridge.rec["last"])
        self.assertIn("counted", self.bridge.rec["pending"][0])
        self.assertEqual(self.posts(), 0)
        # (the script restarted the service, which has its spools again)
        self.fdb.rows = rows
        self.mr.start_service()
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        self.assertEqual(self.fdb.posted[0]["usage"], [
            {"filamentId": "v1", "spoolId": "s1", "grams": 3.0}])

    async def test_an_end_before_the_new_string_is_seen(self):
        # (#301) a print that began and ended since such a connect, before the
        # bridge has seen it: not worked out with the inventory of before
        await self.record_on()          # (connected to mongodb://example)
        rows, self.fdb.rows = self.fdb.rows, [NO_TARE]
        await self.bridge.read()
        async def read():
            pass        # (one of the database before was under way)
        self.connection_over_ssh("mongodb://example/other")
        start = dict(reading("k1", [0.], ["s1"]), db=self.bridge._db_id(),
                     job="000068", file="x.gcode", started=1766145600.0)
        end = reading("k1", [1000.], ["s1"])
        self.bridge.read, read = read, self.bridge.read
        await self.bridge._record_print(
            {"job_id": "000068", "status": "completed"}, start, end)
        self.bridge.read = read
        self.assertEqual(self.bridge.rec["last"]["result"], "waiting",
                         self.bridge.rec["last"])
        self.fdb.rows = rows
        self.mr.start_service()
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        self.assertEqual(self.fdb.posted[0]["usage"], [
            {"filamentId": "v1", "spoolId": "s1", "grams": 3.0}])

    async def test_another_database_while_the_history_is_read(self):
        # (#301) filament-db.sh connect puts another string in place while a
        # retry looks in the print history: what that one says is not of the
        # print's database, and the print waits on
        self.addCleanup(setattr, fb, "HISTORY_LIMIT", fb.HISTORY_LIMIT)
        fb.HISTORY_LIMIT = 1
        await self.record_on()          # (connected to mongodb://example)
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"
        await self.a_print("000067", [1000., 0., 0.])
        await until(self.posts, "the first try")
        await until(lambda: not self.bridge.recording.locked(),
                    "after the first try")
        there, looked = self.bridge._already_there, []
        def already_there(rec):
            if not looked:
                looked.append(rec["job"])
                self.connection_over_ssh("mongodb://example/other")
                # (its newest record is newer: it does not tell of this one)
                self.fdb.history_body = json.dumps([{
                    "_id": "n0", "startedAt": "2026-12-20T10:00:00Z",
                    "usage": []}]).encode()
            return there(rec)
        self.bridge._already_there = already_there
        posts = self.posts()
        await until(lambda: looked and not self.bridge.recording.locked(),
                    "looked up", timeout=8)
        await asyncio.sleep(0.6)
        self.assertEqual([p["job"] for p in self.bridge.rec["pending"]],
                         ["000067"], self.bridge.rec["last"])
        self.assertEqual(self.posts(), posts)
        # Its own again: looked up there, and sent
        self.fdb.history_body, self.fdb.post_mode = None, "ok"
        await self.ask("connect", {"connection_string": "mongodb://example"})
        await until(lambda: not self.bridge.rec["pending"], "sent", timeout=8)
        self.assertEqual(self.bridge.rec["last"]["result"], "recorded")
        self.assertEqual(len(self.fdb.posted), 1)

    async def test_no_connect_between_the_checks_and_the_post(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"
        await self.a_print("000022", [1000., 0., 0.])
        await until(lambda: "POST /api/print-history" in self.fdb.gets, "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        # The next try: its save is slow, and meanwhile another database is
        # connected and read (a restart is marked where Filament DB sees it)
        self.mr.on_service = lambda verb: verb == "restart" and self.fdb.gets.append("RESTART")
        self.mr.slow_keys = {("filament_db", "record"): 1.5}
        self.fdb.post_mode = "ok"
        await until(lambda: self.bridge.recording.locked(), "the sender at work")
        await asyncio.sleep(0.1)
        conn = asyncio.ensure_future(self.mr.call_agent(
            "connect", {"connection_string": "mongodb://example/other"}))
        await asyncio.sleep(0.2)
        await self.mr.call_agent("refresh")
        await conn
        await until(lambda: "RESTART" in self.fdb.gets and not self.bridge.rec["pending"]
                    and not self.bridge.recording.locked(), "connected, and the record through",
                    timeout=8)
        self.mr.slow_keys = {}
        posts = [i for i, g in enumerate(self.fdb.gets) if g == "POST /api/print-history"]
        self.assertTrue(all(i < self.fdb.gets.index("RESTART") for i in posts),
                        "sent to the database connected after its checks: %r"
                        % (self.fdb.gets,))

    async def test_a_print_that_ends_before_its_start_was_read(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        job = {"job_id": "000023", "filename": "parts/clip.gcode",
               "start_time": 1766145600.0, "status": "in_progress"}
        # Klipper is slow to answer at the start, and the print is short
        self.mr.slow = {"query": 0.5}
        await self.mr.notify("notify_history_changed", {"action": "added", "job": job})
        await asyncio.sleep(0.05)
        self.mr.klipper = json.loads(json.dumps(self.mr.klipper))
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="completed")})
        await until(lambda: (self.bridge.rec["last"] or {}).get("job") == "000023"
                    and not getattr(self.bridge, "lifecycle", asyncio.Lock()).locked(),
                    "both handled", timeout=5)
        await asyncio.sleep(0.6)        # (and a start that came late, if any)
        self.mr.slow = {}
        self.assertIsNone(self.bridge.rec["started"], "it reads as still printing")
        await until(lambda: (self.bridge.rec["last"] or {}).get("result") == "recorded",
                    "recorded", timeout=5)

    async def test_the_next_print_starts_while_one_is_recorded(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        job = {"job_id": "000024", "filename": "parts/clip.gcode",
               "start_time": 1766145600.0, "status": "in_progress"}
        await self.mr.notify("notify_history_changed", {"action": "added", "job": job})
        await until(lambda: (self.bridge.rec["started"] or {}).get("job") == "000024",
                    "the start of the first")
        # Its end, with the keeping of its record slow
        self.mr.slow_keys = {("filament_db", "record"): 1.0}
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="completed")})
        await asyncio.sleep(0.2)
        # The next print starts meanwhile: Klipper is read at once, not after
        # the record of the one before (and then the tools feed on)
        await self.mr.notify("notify_history_changed", {"action": "added", "job": {
            "job_id": "000025", "filename": "x.gcode", "start_time": 1766146000.0,
            "status": "in_progress"}})
        await asyncio.sleep(0.3)
        self.mr.klipper = json.loads(json.dumps(self.mr.klipper))
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1500., 0., 0.]
        await until(lambda: (self.bridge.rec["started"] or {}).get("job") == "000025",
                    "the start of the next", timeout=5)
        self.mr.slow_keys = {}
        self.assertEqual(self.bridge.rec["started"]["extruded"], [1000., 0., 0.],
                         "read after the record of the print before")
        await until(lambda: any(p.get("jobLabel") == "clip.gcode" for p in self.fdb.posted),
                    "the first recorded", timeout=8)

    async def test_an_error_at_the_start_is_not_none_kept(self):
        kept = {"on": True, "started": None, "printer": "0000abcd", "last": None,
                "pending": [{"job": "000026", "usage": [], "attempts": 0}], "done": []}
        self.mr.db[("filament_db", "record")] = dict(kept)
        # Moonraker's database answers the read of the record with an error
        # that is not "not found", at a start
        self.mr.error_at_get = {("filament_db", "record")}
        self.mr.drop()
        self.bridge.cache_loaded = self.bridge.record_loaded = False
        await until(lambda: self.bridge.record_loaded, "read at a later connect", timeout=8)
        self.assertEqual((self.bridge.rec["on"], self.bridge.rec["printer"],
                          [p["job"] for p in self.bridge.rec["pending"]]),
                         (True, "0000abcd", ["000026"]))
        self.assertEqual(self.mr.db[("filament_db", "record")]["pending"][0]["job"],
                         "000026", "written over with nothing")
        self.assertTrue(self.mr.db[("filament_db", "record")]["on"], "switched off")

    async def test_a_short_print_while_its_start_is_kept(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        job = {"job_id": "000027", "filename": "parts/clip.gcode",
               "start_time": 1766145600.0, "status": "in_progress"}
        # The keeping of the start is slow; the print ends at once, at 1000,
        # and then the next one feeds on to 1500
        self.mr.slow_keys = {("filament_db", "record"): 1.0}
        await self.mr.notify("notify_history_changed", {"action": "added", "job": job})
        await until(lambda: (self.bridge.rec["started"] or {}).get("job") == "000027",
                    "its start read")
        self.mr.klipper = json.loads(json.dumps(self.mr.klipper))
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="cancelled")})
        await asyncio.sleep(0.3)
        self.mr.klipper = json.loads(json.dumps(self.mr.klipper))
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1500., 0., 0.]
        await until(lambda: self.fdb.posted, "recorded", timeout=8)
        self.mr.slow_keys = {}
        self.assertEqual(self.fdb.posted[0]["usage"][0]["grams"], 3.0,
                         "its end read after the keeping of its start")

    async def test_a_string_changed_over_ssh_while_a_record_is_sent(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "503"
        await self.a_print("000028", [1000., 0., 0.])
        await until(lambda: "POST /api/print-history" in self.fdb.gets, "the first try")
        await until(lambda: not self.bridge.recording.locked(), "after the first try")
        posts = self.fdb.gets.count("POST /api/print-history")
        # The next try, its save slow; meanwhile filament-db.sh connect puts
        # another string in place (it takes no lock of the bridge)
        self.mr.slow_keys = {("filament_db", "record"): 1.0}
        self.fdb.post_mode = "ok"
        await until(lambda: self.bridge.recording.locked(), "the sender at work")
        await asyncio.sleep(0.2)
        conn = os.path.join(self.dir, "connection.env")
        with open(conn + ".new", "w") as f:
            f.write("MONGODB_URI=mongodb://example/other\n")
        os.replace(conn + ".new", conn)
        await until(lambda: not self.bridge.recording.locked(), "the try let go", timeout=5)
        self.mr.slow_keys = {}
        await asyncio.sleep(0.5)
        self.assertEqual(self.fdb.gets.count("POST /api/print-history"), posts,
                         "sent with another string in place")
        self.assertEqual([p["job"] for p in self.bridge.rec["pending"]], ["000028"])

    async def test_start_read_while_a_record_is_sent(self):
        await self.record_on()
        self.klipper("k1", [5., 0., 0.], ["s1", None, None])
        async with self.bridge.recording:   # (as while a record goes out)
            await self.mr.notify("notify_history_changed", {"action": "added", "job": {
                "job_id": "000010", "filename": "x.gcode", "start_time": 1.}})
            await until(lambda: (self.bridge.rec["started"] or {}).get("job") == "000010",
                        "read at the start, not after the record")
            self.assertEqual(self.bridge.rec["started"]["extruded"], [5., 0., 0.])

    async def test_record_refused_and_off(self):
        await self.record_on()
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.fdb.post_mode = "400"
        await self.a_print("00000C", [1000., 0., 0.])
        await until(lambda: (self.bridge.rec["last"] or {}).get("result") == "refused",
                    "refused")
        self.assertEqual(self.bridge.rec["pending"], [])
        self.assertIn("400", self.bridge.rec["last"]["message"])
        # Klipper started again during a print: nothing
        self.fdb.post_mode = "ok"
        await self.mr.notify("notify_history_changed", {"action": "added", "job": {
            "job_id": "00000D", "filename": "x.gcode", "start_time": 1.}})
        await until(lambda: (self.bridge.rec["started"] or {}).get("job") == "00000D",
                    "the start")
        self.klipper("k2", [500., 0., 0.], ["s1", None, None])
        await self.mr.notify("notify_history_changed", {"action": "finished", "job": {
            "job_id": "00000D", "filename": "x.gcode", "status": "completed"}})
        await until(lambda: self.bridge.rec["last"]["job"] == "00000D", "the end")
        self.assertEqual(self.bridge.rec["last"]["result"], "nothing")
        # Off: a print is not even counted
        st = await self.ask("record", {"on": False})
        self.assertFalse(st["record"]["on"])
        await self.mr.notify("notify_history_changed", {"action": "added", "job": {
            "job_id": "00000E", "filename": "x.gcode", "start_time": 1.}})
        await asyncio.sleep(0.3)
        self.assertIsNone(self.bridge.rec["started"])
        self.assertEqual(self.fdb.posted, [])
        r = await self.mr.call_agent("record", {"on": 1})
        self.assertIn("error", r)

    async def test_record_kept_across_a_restart(self):
        self.mr.db[("filament_db", "record")] = {
            "on": True, "started": {"job": "00000F", "id": "k1"}, "pending": [],
            "last": None, "done": ["000001"]}
        self.mr.drop()
        self.bridge.cache_loaded = self.bridge.record_loaded = False
        await asyncio.wait_for(self.mr.connected.wait(), 5)
        await until(lambda: self.bridge.record_loaded and self.bridge.rec["on"], "loaded")
        st = await self.ask("status")
        self.assertEqual((st["record"]["on"], st["record"]["printing"]), (True, True))
        self.assertEqual(self.bridge.rec["done"], ["000001"])
    # (#356) The record switched while Moonraker does not keep it: it counts
    # here at once, the answer and the status say that it is not kept, and it
    # is saved again until it is, which outlasts a restart of the bridge.
    RECORD = ("filament_db", "record")

    async def restart(self):
        """The service of the bridge started again."""
        self.stop.set()
        await asyncio.wait_for(self.task, 5)
        self.mr.connected.clear()
        self.bridge = fb.Bridge(self.mr.path, self.fdb.url, self.switch)
        self.bridge.service_run = self.mr.service_run
        self.stop = asyncio.Event()
        self.task = asyncio.ensure_future(self.bridge.run(self.stop))
        await until(lambda: self.bridge.record_loaded, "the record read")

    def short_saves(self, seconds):
        """Moonraker gets this long to answer a save."""
        call = self.bridge.mr.call
        async def short(method, params=None, timeout=30):
            if method == "server.database.post_item":
                timeout = seconds
            return await call(method, params, timeout)
        self.bridge.mr.call = short

    async def start_a_print(self, job_id):
        job = {"job_id": job_id, "filename": "parts/bracket.gcode",
               "start_time": 1766145600.0, "status": "in_progress"}
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        await self.mr.notify("notify_history_changed",
                             {"action": "added", "job": job})
        await until(lambda: ((self.mr.db.get(self.RECORD) or {}).get("started")
                             or {}).get("job") == job_id, "its start kept")
        return job

    async def end_the_print(self, job):
        self.mr.klipper = json.loads(json.dumps(self.mr.klipper))
        self.mr.klipper["indx_toolchanger"]["extruded"] = [1000., 0., 0.]
        await self.mr.notify("notify_history_changed", {
            "action": "finished", "job": dict(job, status="completed")})

    def saved_told(self, n, on):
        """An event after the first n says that the record is kept."""
        return any(e == "state" and d["record"]["saved"]
                   and d["record"]["on"] is on for e, d in self.mr.events[n:])

    async def off_is_kept(self, job, n):
        """It is kept now: also after a restart, and that print is not sent."""
        await until(lambda: self.saved_told(n, False), "told that it is kept")
        kept = self.mr.db[self.RECORD]
        self.assertEqual((kept["on"], kept["started"]), (False, None))
        rec = (await self.ask("status"))["record"]
        self.assertEqual((rec["on"], rec["saved"]), (False, True))
        printer = self.bridge.rec["printer"]
        await self.restart()
        await until(lambda: self.bridge.state == "answering", "answering")
        rec = (await self.ask("status"))["record"]
        self.assertEqual((rec["on"], rec["printing"], rec["saved"]),
                         (False, False, True))
        self.assertEqual(self.bridge.rec["printer"], printer)
        await self.end_the_print(job)
        await self.ask("record", {"on": True})
        await asyncio.sleep(0.6)
        self.assertEqual((self.fdb.posted, self.bridge.rec["pending"]),
                         ([], []))

    async def test_off_that_moonraker_refuses(self):
        await self.record_on()
        job = await self.start_a_print("000061")
        self.mr.refuse_keys, n = {self.RECORD}, len(self.mr.events)
        with self.assertLogs(level="WARNING") as log:
            st = await self.ask("record", {"on": False})
            # (tried again all the time, and said once)
            await asyncio.sleep(0.4)
        self.assertEqual((st["record"]["on"], st["record"]["printing"],
                          st["record"]["saved"]), (False, False, False))
        self.assertIn(("state", st), self.mr.events[n:])
        self.assertEqual(len([r for r in log.records
                              if "is not kept" in r.getMessage()]), 1)
        self.assertTrue(self.mr.db[self.RECORD]["on"], "not kept yet")
        self.assertFalse(self.saved_told(n, False))
        rec = (await self.ask("status"))["record"]
        self.assertEqual((rec["on"], rec["saved"]), (False, False))
        self.mr.refuse_keys = set()
        await self.off_is_kept(job, n)

    async def off_without_an_answer(self, job_id, written):
        await self.record_on()
        await self.start_a_print(job_id)
        self.short_saves(0.1)
        self.mr.slow_keys = {self.RECORD: 0.5}
        self.mr.refuse_keys = set() if written else {self.RECORD}
        n = len(self.mr.events)
        st = await self.ask("record", {"on": False})
        self.assertEqual((st["record"]["on"], st["record"]["saved"]),
                         (False, False))
        self.assertIs(self.mr.db[self.RECORD]["on"], not written)
        await asyncio.sleep(0.3)
        self.assertFalse(self.saved_told(n, False))
        self.mr.slow_keys, self.mr.refuse_keys = {}, set()
        await until(lambda: self.saved_told(n, False), "kept")
        self.assertEqual(self.mr.db[self.RECORD],
                         json.loads(json.dumps(self.bridge.rec)))
        await self.restart()
        rec = self.bridge.rec
        self.assertEqual((rec["on"], rec["started"]), (False, None))

    async def test_off_that_times_out(self):
        await self.off_without_an_answer("000062", False)

    async def test_off_that_times_out_and_was_written(self):
        # (only its answer is late: what is written again is the same)
        await self.off_without_an_answer("000063", True)

    async def test_on_that_moonraker_refuses(self):
        await self.record_on()
        await self.ask("record", {"on": False})
        self.mr.refuse_keys = {self.RECORD}
        n = len(self.mr.events)
        st = await self.ask("record", {"on": True})
        self.assertEqual((st["record"]["on"], st["record"]["saved"]),
                         (True, False))
        await asyncio.sleep(0.2)
        self.assertFalse(self.mr.db[self.RECORD]["on"], "not kept yet")
        self.mr.refuse_keys = set()
        await until(lambda: self.saved_told(n, True), "told that it is kept")
        self.assertTrue(self.mr.db[self.RECORD]["on"])
        await self.restart()
        rec = (await self.ask("status"))["record"]
        self.assertEqual((rec["on"], rec["saved"]), (True, True))
        # The record is on: a print is counted and recorded
        await until(lambda: self.bridge.state == "answering", "answering")
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        await self.a_print("000064", [1000., 0., 0.])
        await until(lambda: self.fdb.posted, "recorded")

    async def test_off_while_moonraker_goes_away(self):
        # The connection goes with the save under way: after the next connect
        # the old record in Moonraker is not taken over the one here
        await self.record_on()
        job = await self.start_a_print("000065")
        keep, dropped = self.bridge._keep_record, []
        async def keep_record():
            if not dropped:
                dropped.append(dict(self.mr.db[self.RECORD]))
                self.mr.refuse_keys = {self.RECORD}
                self.mr.slow_keys = {self.RECORD: 0.5}
                asyncio.get_running_loop().call_later(0.1, self.mr.drop)
            return await keep()
        self.bridge._keep_record = keep_record
        n = len(self.mr.events)
        st = (await self.bridge.handle("record", {"on": False}))["record"]
        self.assertEqual((st["on"], st["printing"], st["saved"]),
                         (False, False, False))
        self.assertTrue(dropped[0]["on"] and self.mr.db[self.RECORD]["on"])
        await asyncio.wait_for(self.mr.connected.wait(), 5)
        rec = (await self.ask("status"))["record"]
        self.assertEqual((rec["on"], rec["printing"], rec["saved"]),
                         (False, False, False))
        self.mr.slow_keys, self.mr.refuse_keys = {}, set()
        await self.off_is_kept(job, n)

    async def test_a_later_save_makes_a_failed_one_good(self):
        # Switched twice, the first one refused: the second is kept, and its
        # answer says so
        await self.record_on()
        fb.SWITCH_CHECK = 60    # (not the loop)
        await asyncio.sleep(0.2)
        self.mr.refuse_keys = {self.RECORD}
        st = await self.ask("record", {"on": False})
        self.assertFalse(st["record"]["saved"])
        self.mr.refuse_keys = set()
        st = await self.ask("record", {"on": True})
        self.assertEqual((st["record"]["on"], st["record"]["saved"]),
                         (True, True))
        self.assertTrue(self.mr.db[self.RECORD]["on"])
        self.mr.drop()          # (which ends the wait of the loop)

    async def test_switch_faults(self):
        conn = os.path.join(self.dir, "connection.env")
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        # A start that Moonraker refuses leaves it off, not on at the next boot
        self.mr.refuse = {"start"}
        r = await self.mr.call_agent("switch", {"on": True})
        self.assertIn("did not start", r["error"]["message"])
        self.assertFalse(os.path.exists(self.switch))
        self.assertEqual((await self.ask("status"))["state"], "off")
        # A string that can't be written: the one of before holds, and the new one
        # is in no other file.  (Nor in one that an older version has left, which
        # may be for others to read)
        for name in ("replace", "fdopen"):
            with open(conn + ".new", "w") as f:
                f.write("mongodb://example/older")
            with mock.patch.object(fb.os, name, side_effect=OSError(28, "full")):
                r = await self.mr.call_agent("connect", {
                    "connection_string": "mongodb://example/new"})
            self.assertIn("error", r)
            self.assertNotIn("example/new", json.dumps(r))
            self.assertEqual(open(conn).read(), "MONGODB_URI=mongodb://example/db\n")
            self.assertFalse(os.path.exists(conn + ".new"), name)
        with open(conn + ".new", "w") as f:
            f.write("mongodb://example/older")
        # Forget deletes the string even when the stop is refused
        self.mr.refuse = {"stop"}
        r = await self.mr.call_agent("forget")
        self.assertIn("the connection string is deleted, but", r["error"]["message"])
        self.assertFalse(os.path.exists(conn))
        self.assertFalse(os.path.exists(conn + ".new"))

    async def test_off_while_it_starts(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        self.mr.slow = {"start": 0.6}
        on = asyncio.ensure_future(self.mr.call_agent("switch", {"on": True}))
        await until(lambda: ("start", "filament-db") in self.mr.services, "the start")
        await self.ask("switch", {"on": False})
        await on
        st = await self.ask("status")
        self.assertEqual((st["state"], st["enabled"]), ("off", False))
        self.assertFalse(os.path.exists(self.switch))
        # (and a start that fails after a later on leaves that one on)
        self.mr.slow, self.mr.refuse = {"start": 0.6}, {"start"}
        first = asyncio.ensure_future(self.mr.call_agent("switch", {"on": True}))
        await until(lambda: self.mr.services.count(("start", "filament-db")) == 2,
                    "the second start")
        self.mr.slow, self.mr.refuse = {}, set()
        await self.ask("switch", {"on": True})
        await first
        self.assertTrue(os.path.exists(self.switch))
        self.assertTrue((await self.ask("status"))["enabled"])

    async def test_on_while_it_stops(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        # (the off waits on its event "state", and sends the stop after it)
        self.mr.slow = {"send_event": 0.6}
        n = len(self.mr.services)
        off = asyncio.ensure_future(self.mr.call_agent("switch", {"on": False}))
        await until(lambda: self.bridge.state == "off", "off")
        on = asyncio.ensure_future(self.mr.call_agent("switch", {"on": True}))
        await off
        await on
        self.mr.slow = {}
        # (the on came last: the service is started after the stop, and on)
        self.assertEqual(self.mr.services[n:], [("stop", "filament-db"),
                                                 ("start", "filament-db")])
        self.assertTrue(os.path.exists(self.switch))
        self.assertTrue((await self.ask("status"))["enabled"])

    async def test_another_database(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.state == "answering", "answering")
        self.assertTrue((await self.ask("inventory"))["items"])
        self.fdb.delay = 0.6        # (the next read takes a while)
        await self.ask("connect", {"connection_string": "mongodb://example/other"})
        inv = await self.ask("inventory")
        self.assertEqual((inv["items"], inv["stale"], inv["state"]), ([], True, "connecting"))
        self.assertEqual(self.mr.db[("filament_db", "inventory")]["items"], [])
        self.assertIn(("inventory", {"filaments": 0}), self.mr.events)

    async def test_no_read_of_the_database_before(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.state == "answering", "answering")
        self.assertTrue(self.bridge.items)
        # The other database has no filaments: from its restart on, Filament
        # DB answers with it
        def restart(verb):
            if verb == "restart":
                self.fdb.rows = []
        self.mr.on_service = restart
        self.mr.slow = {"post_item": 0.5}       # (connect keeps the emptied list)
        turn = self.bridge.turn
        conn = asyncio.ensure_future(self.mr.call_agent(
            "connect", {"connection_string": "mongodb://example/other"}))
        await until(lambda: self.bridge.turn > turn, "the connect under way")
        await self.ask("refresh")
        await conn
        self.mr.slow = {}
        self.assertEqual(self.bridge.items, [], "a read of the database before")
        self.assertIn(("restart", "filament-db"), self.mr.services)

    async def test_connected_over_ssh(self):
        # filament-db.sh connect: another string, the service restarted by it
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.state == "answering", "answering")
        n = len(self.mr.services)
        conn = os.path.join(self.dir, "connection.env")
        with open(conn + ".new", "w") as f:
            f.write("MONGODB_URI=mongodb://example/other\n")
        os.replace(conn + ".new", conn)
        await until(lambda: ("inventory", {"filaments": 0}) in self.mr.events,
                    "the inventory of before dropped, and said")
        self.assertEqual(self.mr.services[n:], [], "the bridge restarted it too")
        self.mr.start_service()     # (the script restarted it)
        await until(lambda: self.bridge.state == "answering" and self.bridge.items,
                    "read again", timeout=5)

    async def test_not_started_with_the_new_string(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.state == "answering", "answering")
        # filament-db.sh connect: a new string, and its restart refused: the
        # service runs on with the database before (started before the file)
        conn = os.path.join(self.dir, "connection.env")
        with open(conn + ".new", "w") as f:
            f.write("MONGODB_URI=mongodb://example/other\n")
        os.replace(conn + ".new", conn)
        await until(lambda: self.bridge.error and "not started again" in self.bridge.error,
                    "said", timeout=5)
        await asyncio.sleep(0.5)
        self.assertEqual((self.bridge.items, self.bridge.fresh, self.bridge.state),
                         ([], False, "connecting"))
        self.assertEqual(self.mr.db[("filament_db", "inventory")]["items"], [])
        # Started again: now it is read
        self.mr.start_service()
        await until(lambda: self.bridge.state == "answering" and self.bridge.items,
                    "read with it", timeout=5)

    # (#380) What Filament DB says is of the database before until it was
    # seen to start with the new string.  "Began" is when the service that
    # answers began, in seconds after the file was written; None: systemd
    # does not say
    async def new_string_over_ssh(self, began, seen=True, text="other"):
        """Another string, and the service that answers since: the one that
        ran before if "seen", else one that the bridge did not see."""
        old, run = self.bridge.conn_stamp, self.mr.run
        # (the bridge notices it when all is in place)
        async with self.bridge.switching:
            self.connection_over_ssh("mongodb://example/" + text)
            at = os.stat(self.bridge.connection)
            if began is None:
                self.mr.run = None
            else:
                began += max(at.st_mtime, at.st_ctime)
                self.mr.run = (run if seen else fb.Run("new", None))._replace(
                    began=began)
            self.fdb.gets.clear()
            self.mr.events.clear()
        await until(lambda: self.bridge.conn_stamp != old, "noticed")

    async def nothing_of_before(self, why):
        """Nothing is read, given out as of now, kept, or sent.  Returns the
        print that waits."""
        await until(lambda: self.bridge.error, "the reason")
        self.assertIn(why, self.bridge.error)
        self.klipper("k1", [0., 0., 0.], ["s1", None, None])
        self.prints = getattr(self, "prints", 0) + 1
        job = "0008%02d" % (self.prints,)
        await self.a_print(job, [1000., 0., 0.])
        await until(lambda: job in [p["job"] for p in
                                    self.bridge.rec["pending"]], "it waits")
        inv = await self.ask("inventory", {"refresh": True})
        self.assertEqual((inv["items"], inv["stale"], inv["state"],
                          inv["fetched_at"]), ([], True, "connecting", None))
        await asyncio.sleep(0.3)
        self.assertEqual(self.fdb.gets, [])
        kept = self.mr.db[("filament_db", "inventory")]
        self.assertEqual((kept["items"], kept["adopted"]), ([], False))
        self.assertFalse(any(e == "state" and d["state"] == "answering"
                             for e, d in self.mr.events))
        return job

    async def connected(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await self.ask("record", {"on": True})
        await self.said_answering()

    async def said_answering(self):
        # (the event: it is still on its way when the state is there, and
        # would come after the events were cleared)
        await until(lambda: any(e == "state" and d["state"] == "answering"
                                for e, d in self.mr.events), "answering")

    async def test_not_proven_is_not_started(self):
        await self.connected()
        for i, (began, why) in enumerate((
                (-60., "not started again"),
                (-0.4, "not started again"),    # (maybe the same second)
                (-0.001, "not started again"),
                # (the time of the file is the one of the last tick: this
                # start can be before it was written)
                (0.004, "not started again"),
                (None, "does not say"))):
            with self.subTest(began=began):
                await self.new_string_over_ssh(began, text="other%d" % (i,))
                job = await self.nothing_of_before(why)
        # Started with it, in the same second: read, and it goes on from there
        self.mr.start_service(began=time.time() + 0.05)
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")
        await until(lambda: self.mr.db[("filament_db", "inventory")]["adopted"],
                    "kept")
        kept = self.mr.db[("filament_db", "inventory")]
        self.assertEqual(len(kept["items"]), 2)
        # (the print of this string goes, and none of those before)
        await until(lambda: self.fdb.posted, "recorded")
        await asyncio.sleep(0.3)
        self.assertEqual([p["notes"].split("job ")[1][:6] for p in
                          self.fdb.posted], [job])
        self.assertEqual(len(self.bridge.rec["pending"]), i)

    async def test_started_before_it_was_noticed(self):
        # filament-db.sh connect had it restarted within the second, and the
        # bridge sees both at once: the time says it
        await self.connected()
        await self.new_string_over_ssh(0.05, seen=False)
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")
        self.assertTrue(self.bridge.adopted)

    async def test_written_before_it_was_put_in_place(self):
        # The new file has its text before it takes the place of the one
        # before: a service that began in between has the string before
        await self.connected()
        old = self.bridge.conn_stamp
        async with self.bridge.switching:
            self.connection_over_ssh("mongodb://example/other",
                                     written=time.time() - 100.)
            self.mr.run = fb.Run("instance9", time.time() - 50.)
            self.fdb.gets.clear()
            self.mr.events.clear()
        await until(lambda: self.bridge.conn_stamp != old, "noticed")
        await self.nothing_of_before("not started again")

    async def test_another_instance_whatever_the_clock_says(self):
        # The clock is set back meanwhile: the restart is another instance
        await self.connected()
        await self.new_string_over_ssh(-60.)
        await self.nothing_of_before("not started again")
        self.mr.start_service(began=time.time() - 3600.)
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")
        # ... also when it did not run at all as the string came
        await self.ask("switch", {"on": False})
        await self.ask("connect", {"connection_string": "mongodb://example/3"})
        self.assertEqual(self.bridge.before, "")
        self.mr.start_service(began=time.time() - 3600.)
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")

    async def test_systemd_does_not_say_at_first(self):
        # Not as the string comes, nor when it is restarted: then it does
        await self.connected()
        self.mr.run = None
        self.mr.on_service = lambda verb: setattr(self.mr, "run", None)
        await self.ask("connect", {"connection_string": "mongodb://example/2"})
        self.fdb.gets.clear()
        self.mr.events.clear()
        await self.nothing_of_before("does not say")
        self.mr.run = fb.Run("later", None)     # (nor when it began)
        await until(lambda: "not started again" in self.bridge.error, "why")
        self.assertEqual(self.fdb.gets, [])
        self.mr.run = fb.Run("later", time.time() + 0.05)
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")

    async def test_adopted_across_a_restart_of_the_bridge(self):
        await self.connected()
        await until(lambda: self.mr.db[("filament_db", "inventory")]["adopted"],
                    "kept")
        # The same file: read at once, and systemd is not asked (it does not
        # say, or its clock was behind as the service started)
        self.mr.run, asked = fb.Run("instance1", 5.), self.mr.asked
        self.mr.events.clear()
        await self.restart()
        await self.said_answering()
        self.assertTrue(self.bridge.fresh, "read at once")
        self.assertEqual(self.mr.asked, asked)
        # A string that is not in use yet is not after the restart either ...
        await self.new_string_over_ssh(-60.)
        await self.nothing_of_before("not started again")
        await self.restart()
        await self.nothing_of_before("not started again")
        # ... and the instance that ran as it came is still known: one that
        # started while the bridge was not there is another
        self.stop.set()
        await asyncio.wait_for(self.task, 5)
        self.mr.start_service(began=5.)
        await self.restart()
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")

    async def test_the_first_start_of_the_bridge(self):
        # Nothing is kept, or by a bridge that did not know of this: a file
        # that is older than the service is read at once
        await self.connected()
        key = ("filament_db", "inventory")
        # (a bridge saves after it is fresh: what is put there before that
        # would be overwritten)
        saved = lambda: self.mr.db.get(key, {}).get("adopted")
        await until(saved, "kept")
        kept = dict(self.mr.db[key])
        del kept["adopted"], kept["before"]
        for value in (None, kept):
            self.stop.set()
            await asyncio.wait_for(self.task, 5)
            self.mr.db.pop(key)
            if value:
                self.mr.db[key] = value
            asked = self.mr.asked
            await self.restart()
            await until(saved, "read and kept")
            self.assertTrue(self.bridge.fresh)
            self.assertGreater(self.mr.asked, asked)
        # A file that changed while the bridge was not there, and the service
        # was not started with it: not taken
        self.stop.set()
        await asyncio.wait_for(self.task, 5)
        self.connection_over_ssh("mongodb://example/other")
        self.fdb.gets.clear()
        await self.restart()
        await until(lambda: self.bridge.error, "the reason")
        self.assertIn("not started again", self.bridge.error)
        self.assertEqual((self.fdb.gets, self.bridge.items), ([], []))

    async def test_where_there_is_no_such_service(self):
        # No systemd, or Filament DB run in another way: the string that is
        # there at the start of the bridge counts, a later one after the next
        self.mr.run = fb.NO_SERVICE
        with open(self.bridge.connection, "w") as f:
            f.write("MONGODB_URI=mongodb://example\n")
        open(self.switch, "w").close()
        await self.restart()
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")
        await self.ask("record", {"on": True})
        old = self.bridge.conn_stamp
        self.connection_over_ssh("mongodb://example/other")
        await until(lambda: self.bridge.conn_stamp != old, "noticed")
        self.fdb.gets.clear()
        self.mr.events.clear()
        await self.nothing_of_before("and then the bridge")
        await self.restart()
        await until(lambda: self.bridge.fresh and self.bridge.items, "read")

    async def test_the_string_changes_while_it_is_read(self):
        await self.connected()
        get, fresh = self.bridge._get, []
        def changed_meanwhile(path):
            rows = get(path)
            if path == "/api/locations" and not fresh:
                fresh.append(self.bridge.conn_stamp)
                self.connection_over_ssh("mongodb://example/other")
            return rows
        fb.SWITCH_CHECK = 60        # (not noticed by the loop)
        await asyncio.sleep(0.2)
        self.bridge._get = changed_meanwhile
        self.fdb.rows = [VARIANT, TEMPLATE]
        inv = await self.ask("inventory", {"refresh": True})
        self.assertEqual((len(fresh), inv["stale"], inv["filaments"]),
                         (1, True, 2))
        n = len(self.fdb.gets)
        inv = await self.ask("inventory", {"refresh": True})
        self.assertEqual((inv["stale"], inv["state"]), (True, "connecting"))
        self.assertEqual(len(self.fdb.gets), n, "read before it was noticed")
        self.mr.drop()          # (which ends the wait of the loop)

    async def test_the_string_goes_away(self):
        await self.connected()
        os.remove(self.bridge.connection)
        await until(lambda: self.bridge.error, "the reason")
        self.assertIn("no connection string", self.bridge.error)
        self.fdb.gets.clear()
        inv = await self.ask("inventory", {"refresh": True})
        self.assertEqual((inv["items"], inv["stale"], self.fdb.gets),
                         ([], True, []))

    async def test_nothing_says_the_string(self):
        # (what is logged, told, kept and answered on all of these ways)
        with self.assertLogs(level="DEBUG") as log:
            logging.getLogger("asyncio").setLevel(logging.WARNING)
            await self.connected()
            await self.new_string_over_ssh(-60., text="pa55word")
            await self.nothing_of_before("not started again")
            self.mr.refuse = {"restart"}
            r = await self.mr.call_agent("connect", {
                "connection_string": "mongodb://example/pa55word"})
            self.mr.refuse = set()
            self.mr.start_service()
            await until(lambda: self.bridge.fresh, "read")
        told = json.dumps([log.output, r, self.mr.events,
                           await self.ask("status"),
                           [v for v in self.mr.db.values()]])
        self.assertNotIn("pa55word", told)
        self.assertNotIn("mongodb://", told)

    # What systemctl show prints (systemd 257 of Debian 13; invented ids)
    SHOWN = ("LoadState=loaded\nActiveState=%s\n"
             "InactiveExitTimestamp=%s\nInvocationID=%s\n")

    def test_run_of(self):
        at, instance = "Thu 2026-12-24 16:11:57.103157 UTC", "0a1b" * 8
        run = fb.run_of(self.SHOWN % ("active", at, instance))
        self.assertEqual(run.instance, instance)
        self.assertAlmostEqual(run.began, 1798128717.103157, places=5)
        self.assertEqual(fb.run_of(self.SHOWN % ("activating", at, instance)),
                         run)
        # It does not run: never started, stopped, or failed
        for state in ("inactive", "failed"):
            self.assertEqual(fb.run_of(self.SHOWN % (state, "", "")),
                             fb.Run("", None))
        self.assertEqual(fb.run_of(self.SHOWN % ("failed", at, instance)),
                         fb.Run("", None))
        # No such unit; one whose file is gone and that still runs is one
        gone = self.SHOWN.replace("loaded", "not-found")
        self.assertIs(fb.run_of(gone % ("inactive", "", "")), fb.NO_SERVICE)
        self.assertEqual(fb.run_of(gone % ("active", at, instance)), run)
        # A time that is none is not known; without an id the time is one
        for bad in ("n/a", "", "Thu 2026-12-24 16:11:57 UTC",
                    "Thu 2026-99-24 16:11:57.103157 UTC", "@1766145600"):
            self.assertEqual(fb.run_of(self.SHOWN % ("active", bad, instance)),
                             fb.Run(instance, None), bad)
        self.assertEqual(fb.run_of(self.SHOWN % ("active", at, "")).instance,
                         at)
        for bad in ("", "\n", "Failed to connect to bus", "LoadState=loaded",
                    self.SHOWN % ("active", "", ""), "ActiveState=\n"):
            self.assertIsNone(fb.run_of(bad), bad)

    def test_service_run(self):
        # With a systemctl that is made up
        old = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        os.environ["PATH"] = self.dir + os.pathsep + old
        def shows(script):
            path = os.path.join(self.dir, "systemctl")
            with open(path, "w") as f:
                f.write("#!/bin/sh\n" + script)
            os.chmod(path, 0o755)
            return fb.service_run(booted=self.dir)
        at = "Thu 2026-12-24 16:11:57.103157 UTC"
        text = self.SHOWN % ("active", at, "0a1b" * 8)
        run = shows('echo "$@" > %s/args\ncat << EOF\n%sEOF\n'
                    % (self.dir, text))
        self.assertEqual(run, fb.run_of(text))
        with open(os.path.join(self.dir, "args")) as f:
            args = f.read()
        for word in ("show filament-db ", "us+utc", "InvocationID",
                     "InactiveExitTimestamp", "ActiveState", "LoadState"):
            self.assertIn(word, args)
        # Not now: an error, one that is killed, no text, none that can run
        self.assertIsNone(shows("cat << EOF\n%sEOF\nexit 1\n" % (text,)))
        self.assertIsNone(shows("kill -9 $$\n"))
        self.assertIsNone(shows("printf '\\377\\376'\n"))
        os.environ["PATH"] = os.path.join(self.dir, "nothing")
        self.assertIsNone(fb.service_run(booted=self.dir))
        run, subprocess.run = subprocess.run, None
        self.addCleanup(setattr, subprocess, "run", run)
        def late(*args, **kwargs):
            raise subprocess.TimeoutExpired("systemctl", kwargs["timeout"])
        subprocess.run = late
        self.assertIsNone(fb.service_run(booted=self.dir))
        # No systemd: it is not even asked
        self.assertIs(fb.service_run(booted=self.dir + "/none"), fb.NO_SERVICE)

    async def test_no_read_after_an_off(self):
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.bridge.state == "answering", "answering")
        self.mr.slow = {"stop": 0.6}
        off = asyncio.ensure_future(self.mr.call_agent("switch", {"on": False}))
        await until(lambda: self.bridge.state == "off", "off, the stop under way")
        n = len(self.fdb.gets)
        # (a refresh as it came in before the off: it waits for the off)
        await asyncio.gather(off, self.bridge.read())
        self.mr.slow = {}
        self.assertEqual(self.fdb.gets[n:], [], "read while off")

    async def test_a_read_after_off_says_nothing(self):
        self.fdb.delay = 0.6
        await self.ask("connect", {"connection_string": "mongodb://example/db"})
        await self.ask("switch", {"on": True})
        await until(lambda: self.fdb.gets, "a read under way")
        await self.ask("switch", {"on": False})
        n = len(self.mr.events)
        await asyncio.sleep(1.5)
        self.assertEqual(self.bridge.state, "off")
        self.assertFalse(any(e[0] == "state" and e[1].get("enabled")
                             for e in self.mr.events[n:]), self.mr.events[n:])

    # Whatever a connection or an answer ends with, the bridge goes on
    async def test_what_moonraker_can_send(self):
        self.addCleanup(setattr, fb, "MESSAGE_MAX", fb.MESSAGE_MAX)
        fb.MESSAGE_MAX = 1000
        self.mr.drop()
        await asyncio.wait_for(self.mr.connected.wait(), 5)
        # No JSON, no object, and an answer nobody waits for: read on
        for data in (b"{", b"\xff", b"5", b"null", b"[1]", b'"method"',
                     b'{"id": 5}'):
            self.mr.writer.write(data + b"\x03")
        self.assertEqual((await self.ask("status"))["state"], "off")
        self.assertEqual(len(self.mr.identified), 2)
        # A message over the limit: another connection, and the old one closed
        await asyncio.sleep(0.2)    # (while the bridge waits in its loop)
        self.mr.connected.clear()
        old = self.mr.writer
        old.write(b" " * 5000)
        await asyncio.wait_for(self.mr.connected.wait(), 5)
        self.assertEqual((await self.ask("status"))["state"], "off")
        self.assertEqual(len(self.mr.identified), 3)
        await asyncio.wait_for(old.wait_closed(), 5)
        self.assertFalse(self.task.done())

    async def test_a_connection_that_ends_in_any_way(self):
        for e in (OSError(5, "Input/output error"), TimeoutError("late"),
                  BrokenPipeError(), ConnectionResetError()):
            await asyncio.sleep(0.2)
            n = len(self.mr.identified)
            frame = self.bridge.mr.reader_task.get_coro().cr_frame
            frame.f_locals["reader"].set_exception(e)
            await until(lambda: len(self.mr.identified) > n, "connected again")
            self.assertEqual((await self.ask("status"))["state"], "off")
        self.assertFalse(self.task.done())

    async def test_rows_of_another_shape(self):
        await self.connected()
        for rows in ([dict(VARIANT, name=5)], [dict(VARIANT, _id={"a": 1})],
                     [dict(VARIANT, spools=7)], [dict(VARIANT, type=["PLA"])]):
            self.fdb.rows = rows
            await until(lambda: self.bridge.state == "unreachable", rows)
            self.assertIn("does not know", self.bridge.error)
            self.assertTrue((await self.ask("status"))["stale"])
            self.fdb.rows = list(ROWS)
            await until(lambda: self.bridge.fresh, "read again")

    def test_every_way_filament_db_can_fail(self):
        # (all that http.client and urllib have, and what a socket raises)
        found = [c for m in (http.client, urllib.error)
                 for c in vars(m).values()
                 if inspect.isclass(c) and issubclass(c, Exception)]
        self.assertGreater(len(found), 12)
        for c in found + [ConnectionError, TimeoutError, UnicodeError,
                          json.JSONDecodeError]:
            self.assertTrue(issubclass(c, fb.NET_ERRORS), c)

    def test_every_request_to_moonraker_can_fail_in_any_way(self):
        # Each place of the source that waits for something, and handles one
        # of these, handles all of them (by name: a new one that does not
        # fails here)
        for c in (fb.MoonrakerError, ConnectionResetError, BrokenPipeError,
                  OSError, TimeoutError, asyncio.TimeoutError):
            self.assertTrue(issubclass(c, fb.MR_ERRORS), c)
        with open(fb.__file__) as f:
            source = f.read()
        handled = []
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Try) and any(
                    isinstance(n, ast.Await) for part in node.body
                    for n in ast.walk(part)):
                handled += [(h.lineno, " ".join(ast.get_source_segment(
                    source, h.type).split()), ast.get_source_segment(source, h))
                    for h in node.handlers]
        some = [(line, what) for line, what, body in handled if any(
                    name in what for name in ("MoonrakerError", "OSError",
                                              "ConnectionError", "Timeout"))
                # (the reader of the connection: all that ends it)
                and what != "(asyncio.IncompleteReadError, "
                            "asyncio.LimitOverrunError, OSError)"
                # (nothing is kept: any other error goes on to _connect)
                and not (what == "MoonrakerError" and "nothing_kept" in body
                         and "raise" in body)
                # (the end of a wait of the loop)
                and not (what == "asyncio.TimeoutError"
                         and body.endswith("pass"))]
        self.assertEqual(some, [], "not every error is handled there")
        self.assertGreaterEqual([w for l, w, b in handled].count("MR_ERRORS"),
                                6)

    async def test_moonraker_comes_back(self):
        self.mr.drop()
        await asyncio.wait_for(self.mr.connected.wait(), 5)
        self.assertEqual(len(self.mr.identified), 2)
        st = await self.ask("status")
        self.assertEqual(st["state"], "off")


# --- the bridge with an NFC reader ------------------------------------------

class NfcReader:
    """nfc_reader.Reader without the thread: a test says what it sees."""
    def __init__(self, on_state, on_tag):
        self.on_state, self.on_tag = on_state, on_tag
        self.running = None

    def start(self):
        self.running = True

    def stop(self):
        self.running = False


class NfcTest(unittest.IsolatedAsyncioTestCase):
    READER = NfcReader
    asyncSetUp, asyncTearDown = BridgeTest.asyncSetUp, BridgeTest.asyncTearDown
    ask, switch_on = BridgeTest.ask, BridgeTest.switch_on

    KNOWN = dict(TAG, instance_id="aa00000001")
    NEW = dict(TAG, instance_id="bb00000001")
    ALONE = {"match": None, "spool": {k: TAG[k] for k in (
        "type", "vendor", "name", "color")}}

    async def says(self, state):
        # (from a thread, as the reader has one)
        await asyncio.to_thread(self.bridge.reader.on_state, state)

    async def scan(self, tag, problem=None):
        await asyncio.to_thread(self.bridge.reader.on_tag, tag, problem)

    async def answering(self):
        self.switch_on()
        # (and no read under way: a scan waits for that one, not for its own)
        await until(lambda: self.bridge.state == "answering"
                    and self.bridge.reading.done(), "answering")

    async def scans(self, n):
        await until(lambda: len(self.mr.scans) >= n, "scan %d" % (n,))
        self.assertEqual(len(self.mr.scans), n)
        return self.mr.scans[-1]

    def slow_filament_db(self, seconds, until=None):
        """Filament DB takes so long to answer, or until that is set."""
        get, self.asked = self.bridge._get, 0
        def slow(path):
            self.asked += 1
            time.sleep(seconds) if until is None else until.wait(seconds)
            return get(path)
        self.bridge._get = slow

    async def test_the_state_of_the_reader(self):
        self.assertTrue(self.bridge.reader.running)
        self.assertIsNone((await self.ask("status"))["nfc"])
        await self.says("ready")
        await until(lambda: self.mr.reader == [True], "ready")
        await until(lambda: any(e == "state" and d["nfc"] == "ready"
                                for e, d in self.mr.events), "the event")
        self.assertEqual((await self.ask("status"))["nfc"], "ready")
        await asyncio.sleep(0.3)
        self.assertEqual(self.mr.reader, [True], "told again and again")
        # Unplugged, and what else is no reader: one word for Klipper
        await self.says("no_reader")
        await until(lambda: self.mr.reader == [True, False], "unplugged")
        for state in ("no_service", "denied"):
            await self.says(state)
            await until(lambda: self.bridge.nfc == state, state)
            self.assertEqual((await self.ask("status"))["nfc"], state)
        await asyncio.sleep(0.2)
        self.assertEqual(self.mr.reader, [True, False])
        # Klipper, and Moonraker, started again
        await self.says("ready")
        await until(lambda: len(self.mr.reader) == 3, "plugged in")
        await self.mr.notify("notify_klippy_ready")
        await until(lambda: len(self.mr.reader) == 4, "a start of Klipper")
        self.mr.drop()
        await until(lambda: len(self.mr.reader) == 5, "a start of Moonraker", 10)
        self.assertEqual(self.mr.reader[2:], [True] * 3)

    async def test_a_klipper_that_does_not_take_it(self):
        self.mr.reader_refused = 2
        await self.says("ready")
        await until(lambda: self.mr.reader == [True], "the third time")
        # One without it: asked once, and a scan does no harm
        self.mr.reader = self.mr.scans = None
        calls, call = [], self.bridge.mr.call
        async def counted(method, *args):
            calls.append(method)
            return await call(method, *args)
        self.bridge.mr.call = counted
        await self.mr.notify("notify_klippy_ready")
        await until(lambda: "printer.filament_stock.reader" in calls, "asked")
        with self.assertLogs(level="INFO") as log:
            await self.scan(TAG)
            await until(lambda: any("did not take the scan" in x
                                    for x in log.output), "the scan")
        await asyncio.sleep(0.3)
        self.assertEqual([calls.count("printer.filament_stock." + x)
                          for x in ("reader", "scan")], [1, 1])
        # (nothing is kept of it for a Klipper that has it)
        self.mr.reader, self.mr.scans = [], []
        await self.mr.notify("notify_klippy_ready")
        await until(lambda: self.mr.reader == [True], "a new Klipper")
        self.assertEqual(self.mr.scans, [])

    async def test_a_spool_of_the_inventory(self):
        await self.answering()
        gets = len(self.fdb.gets)
        with self.assertLogs(level="INFO") as log:
            await self.scan(self.KNOWN)
            got = await self.scans(1)
        self.assertEqual((got["match"], got["spool"]["spool_id"],
                          got["spool"]["name"], got["spool"]["left_g"]),
                         ("spool", "s1", "Examplevendor PLA Ocean Blue", 940))
        self.assertLessEqual(len(self.fdb.gets), gets + 2)
        # (the same again is another scan)
        await self.scan(self.KNOWN)
        await self.scans(2)
        # The number of a tag is in no log, answer or event
        for text in log.output + [json.dumps(self.mr.scans)]:
            self.assertNotIn("0000001", text)

    # One that Filament DB got a minute ago: it is asked once more
    async def test_a_spool_that_is_new_there(self):
        await self.answering()
        fb.POLL = 60
        await self.ask("refresh")
        self.fdb.rows = [dict(NO_TARE, spools=[
            {"_id": "s8", "instanceId": "bb00000001", "totalWeight": 800,
             "retired": False}])]
        await self.scan(self.NEW)
        got = await self.scans(1)
        self.assertEqual((got["match"], got["spool"]["spool_id"]), ("spool", "s8"))

    # One that it does not know: what the tag says, and nothing is written
    async def test_a_spool_that_nobody_knows(self):
        await self.answering()
        await self.scan(self.NEW)
        self.assertEqual(await self.scans(1), self.ALONE)
        await self.scan(dict(self.NEW, name="Examplevendor PLA Ocean Blue"))
        got = await self.scans(2)
        self.assertEqual((got["match"], got["spool"]["filament_id"],
                          got["spool"]["spool_id"]), ("filament", "v1", None))
        self.assertEqual([g for g in self.fdb.gets if not g.startswith("/api/")], [])
        self.assertEqual(self.fdb.posted, [])

    async def test_filament_db_is_off(self):
        await self.scan(self.KNOWN)
        self.assertEqual(await self.scans(1), self.ALONE)
        # (also when it was on before)
        await self.answering()
        os.remove(self.switch)
        await until(lambda: self.bridge.state == "off", "off")
        gets = len(self.fdb.gets)
        await self.scan(self.KNOWN)
        self.assertEqual(await self.scans(2), self.ALONE)
        self.assertEqual(len(self.fdb.gets), gets)

    async def test_filament_db_does_not_answer(self):
        await self.answering()
        self.fdb.mode = "error"
        await until(lambda: self.bridge.state == "unreachable", "unreachable")
        await self.scan(self.KNOWN)
        self.assertEqual((await self.scans(1))["spool"]["spool_id"], "s1")
        await self.scan(self.NEW)
        self.assertEqual(await self.scans(2), self.ALONE)

    # It answers late: the load is not kept waiting for it
    async def test_a_slow_filament_db(self):
        await self.answering()
        before, fb.SCAN_READ = fb.SCAN_READ, 0.2
        self.addCleanup(setattr, fb, "SCAN_READ", before)
        self.slow_filament_db(0.6)
        await self.scan(self.NEW)
        self.assertEqual(await self.scans(1), self.ALONE)
        self.assertGreater(self.asked, 0)
        # (and the bridge goes on)
        await until(lambda: self.asked >= 4, "the next reads")
        self.assertEqual(self.bridge.state, "answering")

    # Another spool is held to it while the first is looked up
    async def test_the_last_one_counts(self):
        await self.answering()
        both = threading.Event()
        self.slow_filament_db(5., both)
        await self.scan(self.NEW)
        await until(lambda: self.asked, "the first is looked up")
        await self.scan(self.KNOWN)
        both.set()
        self.assertEqual((await self.scans(1))["spool"]["spool_id"], "s1")
        await asyncio.sleep(1)
        await self.scans(1)

    # Klipper counts a tag when it is read, before anybody looks it up (#440)
    async def test_its_number(self):
        await self.answering()
        ready = threading.Event()
        self.slow_filament_db(5., ready)
        await self.scan(self.NEW)
        await until(lambda: self.asked, "it is looked up")
        self.assertEqual((self.mr.last, self.mr.scans), (1, []))
        ready.set()
        await self.scans(1)
        await self.scan(self.KNOWN)
        await self.scans(2)
        await self.scan(None, "unreadable")
        await self.scans(3)
        self.assertEqual(self.mr.numbers, [1, 2, 3])
        # A Klipper that counts none before its scan gets it as before
        self.mr.last = None
        await self.scan(self.KNOWN)
        self.assertEqual((await self.scans(4))["spool"]["spool_id"], "s1")
        self.assertEqual(self.mr.numbers[3:], [None])

    async def test_a_tag_that_says_nothing(self):
        for i, problem in enumerate(("unreadable", "not_openprinttag",
                                     "not_filament")):
            await self.scan(None, problem)
            self.assertEqual(await self.scans(i + 1), {"problem": problem})

    # While Moonraker is away: dropped, and not told later
    async def test_a_scan_that_nobody_takes(self):
        await self.says("ready")
        await until(lambda: self.mr.reader == [True], "ready")
        call = self.bridge.mr.call
        async def gone(method, *args):
            raise ConnectionError("not connected")
        self.bridge.mr.call = gone
        with self.assertLogs(level="INFO") as log:
            await self.scan(self.KNOWN)
            await until(lambda: any("did not take the scan" in x
                                    for x in log.output), "dropped")
        self.bridge.mr.call = call
        self.mr.drop()
        await until(lambda: self.mr.reader == [True, True], "there again", 10)
        await asyncio.sleep(0.2)
        self.assertEqual(self.mr.scans, [])
        await self.scan(self.KNOWN)
        await self.scans(1)

    async def test_the_end(self):
        reader = self.bridge.reader
        self.stop.set()
        await asyncio.wait_for(self.task, 5)
        self.assertFalse(reader.running)
        # (what it says then is for nobody)
        await self.says("no_reader")


if __name__ == "__main__":
    unittest.main(verbosity=2)
