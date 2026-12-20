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
#
# and tells them of a change with an agent event ("state", "inventory").
# Filament DB is read only here, with GET, and only while its owner has it
# switched on (coreone/host/filament-db.sh on).  What was read last is kept
# in Moonraker's database (namespace "filament_db", key "inventory") and
# given out, marked as stale, while Filament DB does not answer.
#
#   filament_db_bridge.py [--socket <Moonraker's socket>] [--url <Filament DB>]
#
# coreone/host/filament-db.sh install makes it a service.
import argparse, asyncio, datetime, hashlib, http.client, json, logging, os, re
import subprocess, time, urllib.error, urllib.request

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
# What a connection string of MongoDB is, as filament-db.sh takes it
CONNECTION_RE = re.compile(r"^mongodb(\+srv)?://\S+$")
CONNECTION_MAX = 2048
KEEP = 3600         # s: the same inventory is kept again after this long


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
            "spools": spools,
        })
    items.sort(key=lambda x: (x["type"].lower(), x["vendor"].lower(),
                              x["name"].lower()))
    return items, without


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

    async def connect(self):
        reader, self.writer = await asyncio.open_unix_connection(
            self.path, limit=1 << 22)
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
                if "method" in msg:
                    if "id" in msg:
                        asyncio.ensure_future(self._answer(msg))
                    continue    # (a notification: nothing to do)
                fut = self.pending.pop(msg.get("id"), None)
                if fut is not None and not fut.done():
                    if "error" in msg:
                        fut.set_exception(MoonrakerError(msg["error"]))
                    else:
                        fut.set_result(msg.get("result"))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("Moonraker went away"))
            self.pending.clear()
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
        await self._send(msg)
        return await asyncio.wait_for(fut, timeout)

    def close(self):
        if self.writer is not None:
            self.writer.close()


class MoonrakerError(Exception):
    def __init__(self, err):
        super().__init__(err.get("message") if isinstance(err, dict) else err)
        self.code = err.get("code") if isinstance(err, dict) else None


class UnknownMethod(Exception):
    pass


def started_at(text):
    """Seconds of systemctl show --timestamp=unix ("@1766145600"), or None
    (not started, or no such unit)."""
    m = re.fullmatch(r"@(\d+)", (text or "").strip())
    return int(m.group(1)) if m else None


def service_started():
    """When the service of Filament DB started last (whole seconds), or None
    when that cannot be told (no systemd, or no such unit)."""
    try:
        r = subprocess.run(["systemctl", "show", SERVICE, "--property=ActiveEnterTimestamp",
                            "--timestamp=unix", "--value"], capture_output=True,
                           text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return started_at(r.stdout) if r.returncode == 0 else None


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


class BridgeError(Exception):
    pass


# --- the bridge ---------------------------------------------------------------

def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="seconds")


class Bridge:
    def __init__(self, socket_path, url, switch):
        self.url, self.switch = url.rstrip("/"), switch
        self.etc = os.path.dirname(switch)
        self.connection = os.path.join(self.etc, "connection.env")
        self.mr = Moonraker(socket_path, self.handle)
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
        self.service_started = service_started    # (a stand-in in the tests)
        self.kept_digest = None     # (of what is in Moonraker's database: a save that failed is no save)
        self.turn = 0       # counts the switches: a read of before one is not used
        # (switch, connect and forget one at a time: each ends what it
        # started, the service included, before the next one begins)
        self.switching = asyncio.Lock()
        # (the connection string as it was when the inventory was read: one
        # that filament-db.sh connect changed is a new database too)
        self.conn_stamp = self._conn_stamp()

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
        except (MoonrakerError, asyncio.TimeoutError) as e:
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
        new = self.connection + ".new"
        fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"MONGODB_URI={text}\n")
        os.replace(new, self.connection)
        logging.info("Filament DB: a new connection string")
        # (a restart that is refused, or whose answer does not come in time,
        # changes nothing here: the string in the file is the one, and what
        # Filament DB answers counts for it only once systemd shows that it
        # started after the file was written, see _read)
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
        # (what was read is of the database before: not given out, nor kept;
        # the list, fresh and the state change together, before anything
        # waits, so nothing sees "answering" with the list of no database)
        self.items, self.fetched_at, self.without = [], None, 0
        self.digest, self.fresh, self.error = None, False, None
        if self.state != "off":
            await self._set_state("connecting")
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

    async def _read(self, turn):
        # A connection string counts once Filament DB was seen to start after
        # it was written, whichever way it came (connect, filament-db.sh
        # connect, an edit): before, Filament DB still answers with the
        # database before, and nothing it says is taken for this one.
        started = await asyncio.to_thread(self.service_started)
        try:
            written = int(os.stat(self.connection).st_mtime)
        except OSError:
            written = None
        if started is not None and written is not None and started < written:
            if turn != self.turn or self.state == "off":
                return
            self.fresh = False
            self.error = ("Filament DB was not started again with the new connection "
                          "string yet: switch it off and on, or sudo systemctl restart "
                          f"{SERVICE}")
            self.next_read = time.monotonic() + RETRY[0]
            await self._set_state("connecting")
            return
        try:
            rows = await asyncio.to_thread(self._get, "/api/filaments")
            places = await asyncio.to_thread(self._get, "/api/locations")
            if not isinstance(rows, list) or not isinstance(places, list):
                raise ValueError("an answer that this bridge does not know")
            items, without = make_inventory(rows, places)
        except NET_ERRORS as e:
            # (what Filament DB says is not passed on: it could name the
            # database)
            if isinstance(e, urllib.error.HTTPError):
                why = (f"Filament DB answered {e.code}: it does not get to "
                       "its database (the connection string, or the network)")
            elif isinstance(e, (ValueError, http.client.HTTPException)):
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
                 "connection": self.conn_stamp}
        try:
            await self.mr.call("server.database.post_item", {
                "namespace": NAMESPACE, "key": KEY, "value": value})
            self.kept, self.kept_digest = time.monotonic(), self.digest
        except (MoonrakerError, ConnectionError, asyncio.TimeoutError) as e:
            logging.warning("the inventory is not kept in Moonraker: %s", e)
            self.kept_digest = False    # (none that a read gives: kept at the next)

    async def _load(self):
        try:
            r = await self.mr.call("server.database.get_item",
                                   {"namespace": NAMESPACE, "key": KEY})
        except MoonrakerError:
            r = None        # (none kept yet)
        v = (r or {}).get("value")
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

    async def _event(self, name, data):
        try:
            await self.mr.call("connection.send_event",
                               {"event": name, "data": data})
        except (MoonrakerError, ConnectionError, asyncio.TimeoutError) as e:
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
        await self.mr.call("server.connection.identify", {
            "client_name": AGENT, "version": VERSION, "type": "agent",
            "url": "https://github.com/hyiger/coreone-indx-klipper"})
        if not self.cache_loaded:
            await self._load()
        logging.info("connected to Moonraker")

    async def run(self, stop=None):
        wait = 0
        while stop is None or not stop.is_set():
            if not self.mr.connected():
                await asyncio.sleep(wait)
                try:
                    await self._connect()
                    wait = 0
                except (OSError, MoonrakerError, asyncio.TimeoutError) as e:
                    logging.info("Moonraker is not there yet: %s", e)
                    self.mr.close()
                    wait = min(max(wait * 2, 2), 30)
                    continue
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
                except Exception:
                    # (one round that went wrong does not end the bridge)
                    logging.exception("Filament DB: a read")
                    self.next_read = time.monotonic() + RETRY[1]
            try:
                await asyncio.wait_for(asyncio.shield(self.mr.reader_task),
                                       SWITCH_CHECK)
            except asyncio.TimeoutError:
                pass
        self.mr.close()


def main():
    p = argparse.ArgumentParser(description="Filament DB to Moonraker")
    p.add_argument("--socket", default=os.path.expanduser(
        "~/printer_data/comms/moonraker.sock"))
    p.add_argument("--url", default="http://127.0.0.1:3456")
    p.add_argument("--switch", default="/etc/filament-db/on")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(Bridge(a.socket, a.url, a.switch).run())


if __name__ == "__main__":
    main()
