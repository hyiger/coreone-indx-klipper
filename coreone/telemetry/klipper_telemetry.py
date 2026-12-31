#!/usr/bin/env python3
# Record the status of a running Klipper for Grafana
#
# Reads what the printer objects report (as a web interface does) through
# Klipper's API socket, and writes it as InfluxDB line protocol: to an
# InfluxDB server, as UDP datagrams, to the metric handler that comes
# with Prusa's firmware (utils/metrics of Prusa-Firmware-Buddy), or to
# standard output.  See README.md next to this file.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, base64, collections, http.client, json, logging, math, os
import socket, sys, threading, time, urllib.error, urllib.parse
import urllib.request

# The printer objects that are recorded if the printer has them.  A name
# that ends in " *" stands for every config section of that kind.
DEFAULT_OBJECTS = [
    "webhooks", "print_stats", "virtual_sdcard", "pause_resume",
    "idle_timeout", "toolhead", "motion_report", "gcode_move",
    "extruder", "heater_bed", "fan", "heater_generic *", "fan_generic *",
    "heater_fan *", "controller_fan *", "temperature_fan *",
    "temperature_sensor *", "mcu", "mcu *", "system_stats",
    "indx_head", "indx_toolchanger", "indx_hotend_model",
    "indx_tool_mapping", "indx_tool_offset", "indx_nozzle_cleaner",
    "indx_heater_selftest", "indx_accelerometer", "tool_offset_sensor",
    "load_cell_probe", "load_cell", "load_cell *",
]

# Parts of a status that are not recorded: what never changes while
# Klipper runs, and what is recorded as an event instead (see EVENTS)
SKIP_FIELDS = {
    "mcu": ["mcu_constants", "mcu_build_versions", "mcu_version", "app"],
    "indx_toolchanger": ["last_change"],
    "indx_head": ["read_time", "nozzle_token"],
}

# Parts of a status that describe something that happened once.  Each
# is written as a point of its own when its "id" changes.
EVENTS = {
    "indx_toolchanger": {"last_change": "klipper_indx_tool_change"},
}

# What is too large to be a value of a time series
MAX_STRING = 64
MAX_ITEMS = 32
MAX_DEPTH = 4

# The largest datagram that is sent, in bytes (it has to pass any network
# whole)
MAX_DATAGRAM = 1200
# How many batches are kept while an InfluxDB server can not be reached,
# and how many samples wait for an output that is still writing
MAX_BACKLOG = 600
RECONNECT_TIME = 2.


######################################################################
# InfluxDB line protocol
######################################################################

class Point:
    def __init__(self, measurement, tags, fields, timestamp):
        self.measurement = measurement
        self.tags = tags
        self.fields = fields
        # Seconds since the epoch
        self.timestamp = timestamp

# The name of a file that is no UTF-8 comes with characters that nothing can
# encode
def clean(text):
    return text.encode("utf-8", "replace").decode("utf-8")

# What a text takes in a datagram (a character is up to 4 bytes)
def size(text):
    return len(text.encode("utf-8"))

def escape_name(name, chars=", "):
    name = clean(name).replace("\\", "\\\\")
    for char in chars:
        name = name.replace(char, "\\" + char)
    return name.replace("\n", " ")

# Every number is written as a float, so that a value that is whole at
# one time and not at another never changes the type of its field (a
# database refuses the point then).
def format_value(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        value = float(value)
        if not math.isfinite(value):
            return None
        return repr(value)
    if isinstance(value, str):
        if len(value) > MAX_STRING:
            return None
        value = clean(value).replace("\\", "\\\\").replace('"', '\\"')
        return '"%s"' % (value.replace("\n", " ").replace("\r", " "),)
    return None

# The values of a status as fields: {'a': {'b': [1, 2]}} -> a_b_0, a_b_1
def flatten(value, prefix="", depth=0, fields=None):
    if fields is None:
        fields = {}
    if isinstance(value, dict):
        items = [(str(k), v) for k, v in value.items()]
    elif isinstance(value, (list, tuple)):
        items = [(str(i), v) for i, v in enumerate(value)]
    else:
        formatted = format_value(value)
        if formatted is not None and prefix:
            fields[prefix] = formatted
        return fields
    if depth and (len(items) > MAX_ITEMS or depth >= MAX_DEPTH):
        return fields
    for key, item in items:
        flatten(item, prefix + "_" + key if prefix else key, depth + 1,
                fields)
    return fields

# Fields that no datagram has room for (each is said once)
left_out = set()

# The lines of a point.  A point that is longer than "max_len" bytes is
# split into lines with some of its fields each: a database puts lines of
# the same series and time back together.  A field that is too long by
# itself is left out: half a value or half a name would be another one.
def format_point(point, timestamp, max_len=None):
    head = escape_name(point.measurement)
    for key in sorted(point.tags):
        head += ",%s=%s" % (escape_name(key, ",= "),
                            escape_name(point.tags[key], ",= "))
    tail = "" if timestamp is None else " %d" % (timestamp,)
    room = None if max_len is None else max_len - size(head + tail) - 1
    lines = []
    fields = ""
    for key in sorted(point.fields):
        field = "%s=%s" % (escape_name(key, ",= "), point.fields[key])
        if room is not None and size(field) > room:
            if (point.measurement, key) not in left_out:
                logging.warning("%s: '%s' is too long for a datagram, and is"
                                " left out", point.measurement, key)
            left_out.add((point.measurement, key))
            continue
        if fields and room is not None and size(fields + field) + 1 > room:
            lines.append("%s %s%s" % (head, fields, tail))
            fields = ""
        fields += "," + field if fields else field
    if fields:
        lines.append("%s %s%s" % (head, fields, tail))
    return lines

def format_points(points, max_len=None):
    lines = []
    for point in points:
        lines.extend(format_point(point, int(round(point.timestamp * 1e9)),
                                  max_len))
    return lines

# Lines packed into as few datagrams of "max_len" bytes as they fit in
def pack_lines(lines, max_len):
    datagrams = []
    data = ""
    for line in lines:
        if data and size(data) + size(line) + 1 > max_len:
            datagrams.append(data)
            data = ""
        data += line + "\n"
    if data:
        datagrams.append(data)
    return datagrams


######################################################################
# Where the points go
######################################################################

# What a server or the way to it can come up with, beside an answer: an
# answer that is cut short is no OSError, and neither is a name that can not
# be looked up as it is
NET_ERRORS = (OSError, ValueError, http.client.HTTPException)

def parse_address(address):
    host, sep, port = address.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise ValueError("'%s' is not a HOST:PORT" % (address,))
    return host.strip("[]"), int(port)

class StdoutOutput:
    def write(self, points):
        for line in format_points(points):
            sys.stdout.write(line + "\n")
        sys.stdout.flush()

# Plain line protocol in UDP datagrams (the UDP input of InfluxDB 1.x,
# the socket_listener of Telegraf, ...)
class UdpOutput:
    def __init__(self, address):
        self.address = parse_address(address)
        self.sock = None
    def send(self, datagrams):
        try:
            if self.sock is None:
                info = socket.getaddrinfo(self.address[0], self.address[1],
                                          type=socket.SOCK_DGRAM)[0]
                self.sock = socket.socket(info[0], socket.SOCK_DGRAM)
                self.sock.connect(info[4])
            for datagram in datagrams:
                self.sock.send(datagram.encode())
        except NET_ERRORS as e:
            # (also what a "port unreachable" of an earlier datagram
            # turns up as)
            logging.debug("udp %s: %s", self.address, e)
            if self.sock is not None:
                self.sock.close()
            self.sock = None
    def write(self, points):
        self.send(pack_lines(format_points(points, MAX_DATAGRAM - 1),
                             MAX_DATAGRAM))

# The metric handler of Prusa's firmware: syslog datagrams that start
# with the number of the message and a time in microseconds that only
# has to count up; the time of each point is given from there.
class PrusaMetricsOutput(UdpOutput):
    HEADER = "<14>1 - %s buddy - - - msg=%d,tm=%d,v=4 "
    def __init__(self, address, printer_name):
        UdpOutput.__init__(self, address)
        self.host = "".join([c if c.isalnum() or c in "-_.:" else "_"
                             for c in printer_name]) or "klipper"
        self.msg_id = 0
        self.start_time = time.monotonic()
    def write(self, points):
        if not points:
            return
        ref_time = min([p.timestamp for p in points])
        ref_us = int((time.monotonic() - self.start_time) * 1e6)
        ref_us -= int(max(0., time.time() - ref_time) * 1e6)
        ref_us = max(0, ref_us)
        # (with the highest number that a message of these can have: each
        # has one field at least)
        room = MAX_DATAGRAM - size(self.HEADER % (
            self.host, self.msg_id + sum([len(p.fields) for p in points]),
            ref_us))
        lines = []
        for point in points:
            diff_us = int(round((point.timestamp - ref_time) * 1e6))
            lines.extend(format_point(point, diff_us, room - 1))
        datagrams = []
        for data in pack_lines(lines, room):
            datagrams.append(self.HEADER % (self.host, self.msg_id, ref_us)
                             + data)
            self.msg_id += 1
        self.send(datagrams)

# The answers with which a server refuses the batch itself: it can not read
# it (400, 422) or it is too large (413), and will not take it later either.
# Every other error is about the server, the way to it or the setup, and
# goes away without a change of the batch: 408, 425, 429 and 5xx, a wrong
# address (a redirect, 404), a user or a token that is not there yet (401,
# 403).  Those are bounded by the backlog.
REFUSED = (400, 413, 422)

# A redirect is an error like the others: urllib would follow it with a GET
# that has no batch in it, and take the page that it gets for a success (and
# would send the token wherever it leads)
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

# The HTTP write API of InfluxDB: 1.x with a database, 2.x and later
# with a bucket and an organization
class InfluxOutput:
    def __init__(self, url, database=None, bucket=None, org=None,
                 username=None, password=None, token=None, timeout=5.):
        url = url.rstrip("/")
        if bucket is not None:
            query = {"bucket": bucket, "precision": "ns"}
            if org is not None:
                query["org"] = org
            self.url = url + "/api/v2/write?" + urllib.parse.urlencode(query)
        else:
            query = {"db": database, "precision": "ns"}
            self.url = url + "/write?" + urllib.parse.urlencode(query)
        self.headers = {"Content-Type": "text/plain; charset=utf-8"}
        if token:
            self.headers["Authorization"] = "Token " + token
        elif username:
            auth = "%s:%s" % (username, password or "")
            self.headers["Authorization"] = (
                "Basic " + base64.b64encode(auth.encode()).decode())
        self.timeout = timeout
        self.opener = urllib.request.build_opener(NoRedirect)
        self.backlog = collections.deque(maxlen=MAX_BACKLOG)
        # Whether the last write failed (the batch is kept), and whether
        # the server refused the last batch (it is not)
        self.failing = self.refusing = False
    def _post(self, body):
        req = urllib.request.Request(self.url, data=body.encode(),
                                     headers=self.headers, method="POST")
        with self.opener.open(req, timeout=self.timeout) as resp:
            resp.read()
    # What the server says of an error.  The code of it stands without that:
    # the text can be cut short, or not come at all.
    def _detail(self, error):
        try:
            text = error.read()
        except http.client.IncompleteRead as e:
            text = e.partial
        except NET_ERRORS:
            text = b""
        return text.decode(errors="replace").strip()[:300]
    def write(self, points):
        lines = format_points(points)
        if lines:
            self.backlog.append("\n".join(lines) + "\n")
        while self.backlog:
            try:
                self._post(self.backlog[0])
            except urllib.error.HTTPError as e:
                detail = self._detail(e)
                if e.code in REFUSED:
                    if not self.refusing:
                        logging.warning("influxdb refuses what it is sent"
                                        " (%d): %s", e.code, detail)
                    self.refusing = True
                    self.backlog.popleft()
                    continue
                self._note_failure("%d %s" % (e.code, detail or e.reason))
                return
            except NET_ERRORS as e:
                # (also an answer that was cut short: whether the batch was
                # written is not known, and written again it is the same.
                # The text of another error can have the token in it)
                self._note_failure(str(e) if isinstance(e, OSError)
                                   else type(e).__name__)
                return
            self.backlog.popleft()
            if self.failing or self.refusing:
                logging.info("influxdb: writing again")
            self.failing = self.refusing = False
    def _note_failure(self, msg):
        if not self.failing:
            logging.warning("influxdb: %s (keeping up to %d batches)",
                            msg, MAX_BACKLOG)
        self.failing = True


######################################################################
# Klipper's API socket
######################################################################

class KlippyError(Exception):
    pass

class KlippyClient:
    def __init__(self, path, timeout=5.):
        self.timeout = timeout
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        try:
            self.sock.connect(path)
        except OSError:
            self.sock.close()
            raise
        self.buffer = b""
        self.next_id = 0
    def close(self):
        self.sock.close()
    def call(self, method, params={}):
        self.next_id += 1
        req = {"id": self.next_id, "method": method, "params": params}
        self.sock.sendall(json.dumps(req).encode() + b"\x03")
        endtime = time.monotonic() + self.timeout
        while 1:
            while b"\x03" not in self.buffer:
                if time.monotonic() > endtime:
                    raise KlippyError("no answer to '%s'" % (method,))
                data = self.sock.recv(65536)
                if not data:
                    raise KlippyError("Klipper closed the connection")
                self.buffer += data
            msg, self.buffer = self.buffer.split(b"\x03", 1)
            try:
                msg = json.loads(msg)
            except ValueError:
                raise KlippyError("an answer that is not JSON")
            if not isinstance(msg, dict):
                raise KlippyError("an answer that is not an object")
            if msg.get("id") != self.next_id:
                continue
            if "error" in msg:
                raise KlippyError("'%s': %s" % (method, msg["error"]))
            result = msg.get("result", {})
            if not isinstance(result, dict):
                raise KlippyError("an answer that is not an object")
            return result


######################################################################
# From status to points
######################################################################

def select_objects(available, wanted, excluded=()):
    selected = []
    for name in available:
        kind = name.split()[0]
        if name in excluded or (name != kind and kind + " *" in excluded):
            continue
        if name in wanted or (name != kind and kind + " *" in wanted):
            selected.append(name)
    return selected

class StatusRecorder:
    def __init__(self, printer_name):
        self.printer_name = printer_name
        # The last event that was seen of each kind (None: the next one
        # is only noted - it happened before this record started)
        self.event_ids = {}
    def reset_events(self):
        self.event_ids = {}
    def _tags(self, name):
        tags = {"printer": self.printer_name}
        parts = name.split(None, 1)
        if len(parts) > 1:
            tags["name"] = parts[1]
        elif name == "mcu":
            # (so that each micro-controller has a name)
            tags["name"] = name
        return tags
    def get_points(self, status, timestamp):
        points = []
        for name in sorted(status):
            values = status[name]
            if not isinstance(values, dict):
                continue
            kind = name.split()[0]
            tags = self._tags(name)
            events = EVENTS.get(kind, {})
            skip = SKIP_FIELDS.get(kind, [])
            for key, measurement in events.items():
                event = values.get(key)
                if not isinstance(event, dict) or "id" not in event:
                    continue
                last_id = self.event_ids.get((name, key))
                self.event_ids[(name, key)] = event["id"]
                if last_id is None or last_id == event["id"]:
                    continue
                fields = flatten({k: v for k, v in event.items()
                                  if k != "id"})
                if fields:
                    points.append(Point(measurement, tags, fields,
                                        timestamp))
            fields = flatten({k: v for k, v in values.items()
                              if k not in skip and k not in events})
            if fields:
                points.append(Point("klipper_" + kind, tags, fields,
                                    timestamp))
        return points
    def get_collector_point(self, connected, objects, timestamp):
        fields = {"connected": format_value(connected),
                  "objects": format_value(objects)}
        return Point("klipper_collector", {"printer": self.printer_name},
                     fields, timestamp)

# An output and the thread that writes to it.  A write can wait: for a
# server that does not answer, for a name that nobody looks up, for a reader
# of standard output that does not read.  In a thread of its own it keeps no
# sample from being taken, and none from the other outputs.  The samples
# that are taken meanwhile wait here, the last MAX_BACKLOG of them, and go
# in one write when that one is over.  What goes wrong with an output does
# not end the record either.
class OutputThread:
    def __init__(self, output):
        self.output = output
        self.lock = threading.Lock()
        self.waiting = collections.deque(maxlen=MAX_BACKLOG)
        # (None: nothing waits, and the thread has ended)
        self.thread = None
        # Whether the last write failed (it is said once), and whether
        # nobody reads the output any more
        self.failing = self.gone = False
    def add(self, points):
        with self.lock:
            self.waiting.append(points)
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
    def _run(self):
        while 1:
            with self.lock:
                if not self.waiting or self.gone:
                    self.thread = None
                    return
                points = [p for sample in self.waiting for p in sample]
                self.waiting.clear()
            try:
                self.output.write(points)
                self.failing = False
            except BrokenPipeError:
                # (whoever read standard output has gone for good)
                self.gone = True
            except Exception:
                if not self.failing:
                    logging.exception("%s did not take a sample (said once)",
                                      type(self.output).__name__)
                self.failing = True
    # Wait until all that was added is written
    def flush(self):
        thread = self.thread
        while thread is not None:
            thread.join()
            thread = self.thread

class Collector:
    def __init__(self, socket_path, outputs, recorder, wanted, excluded=(),
                 interval=1.):
        self.socket_path = socket_path
        self.writers = [OutputThread(output) for output in outputs]
        self.recorder = recorder
        self.wanted = wanted
        self.excluded = excluded
        self.interval = interval
        self.connected = None
    def _write(self, points):
        self._drop_gone()
        for writer in self.writers:
            writer.add(points)
    # An output that nobody reads any more is let go, and with no other
    # one that is the end
    def _drop_gone(self):
        for writer in [w for w in self.writers if w.gone]:
            self.writers.remove(writer)
            if not self.writers:
                sys.exit("nobody reads standard output any more")
            logging.warning("nobody reads standard output any more")
    # Wait until every output has what was taken
    def _flush(self):
        for writer in self.writers:
            writer.flush()
        self._drop_gone()
    def _note_connected(self, connected, msg):
        if connected != self.connected:
            logging.info(msg)
        self.connected = connected
    # Record until the connection is lost (or "count" samples are taken)
    def _record(self, client, count):
        available = client.call("objects/list").get("objects", [])
        objects = select_objects(available, self.wanted, self.excluded)
        self._note_connected(True, "recording %d of %d printer objects"
                             % (len(objects), len(available)))
        self.recorder.reset_events()
        query = {"objects": {name: None for name in objects}}
        next_time = time.monotonic()
        while count is None or count > 0:
            status = {}
            if objects:
                status = client.call("objects/query", query).get("status", {})
            now = time.time()
            points = self.recorder.get_points(status, now)
            points.append(self.recorder.get_collector_point(
                True, len(objects), now))
            self._write(points)
            if count is not None:
                count -= 1
                if not count:
                    break
            next_time = max(next_time + self.interval,
                            time.monotonic() - self.interval)
            time.sleep(max(0., next_time - time.monotonic()))
    def run(self, count=None):
        while 1:
            client = None
            try:
                client = KlippyClient(self.socket_path)
                self._record(client, count)
                # (a record that ends here is written before it does)
                self._flush()
                return
            except (OSError, KlippyError) as e:
                self._note_connected(False, "no connection to Klipper at %s"
                                     " (%s) - trying again"
                                     % (self.socket_path, e))
            finally:
                if client is not None:
                    client.close()
            if count is not None:
                raise KlippyError("could not read the status of Klipper")
            self._write([self.recorder.get_collector_point(
                False, 0, time.time())])
            time.sleep(RECONNECT_TIME)


######################################################################
# Startup
######################################################################

def main():
    parser = argparse.ArgumentParser(
        description="Record the status of a running Klipper as InfluxDB"
        " line protocol (for Grafana)")
    parser.add_argument(
        "--socket", default="~/printer_data/comms/klippy.sock",
        help="Klipper's API socket (default: %(default)s)")
    parser.add_argument("--interval", type=float, default=1.,
                        help="seconds between two samples (default: 1)")
    parser.add_argument("--printer", default=socket.gethostname(),
                        help="name of the printer in the 'printer' tag"
                        " (default: the name of this host)")
    parser.add_argument("--object", action="append", default=[],
                        help="a printer object to record as well ('NAME *'"
                        " for every section of a kind); may be repeated")
    parser.add_argument("--exclude", action="append", default=[],
                        help="a printer object not to record; may be"
                        " repeated")
    parser.add_argument("--no-defaults", action="store_true",
                        help="only record the objects named with --object")
    parser.add_argument("--list-objects", action="store_true",
                        help="list the printer objects and which of them"
                        " would be recorded, and exit")
    parser.add_argument("--stdout", action="store_true",
                        help="write the lines to standard output")
    parser.add_argument("--udp", metavar="HOST:PORT", action="append",
                        default=[], help="send the lines in UDP datagrams")
    parser.add_argument("--prusa-metrics", metavar="HOST:PORT",
                        action="append", default=[],
                        help="send to the metric handler of Prusa's firmware"
                        " (utils/metrics of Prusa-Firmware-Buddy)")
    parser.add_argument("--influx", metavar="URL",
                        help="write to an InfluxDB server, e.g."
                        " http://192.168.1.10:8086")
    parser.add_argument("--database", help="InfluxDB 1.x: the database")
    parser.add_argument("--bucket", help="InfluxDB 2.x: the bucket")
    parser.add_argument("--org", help="InfluxDB 2.x: the organization")
    parser.add_argument("--once", action="store_true",
                        help="take one sample and exit")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(message)s", stream=sys.stderr)
    if not 0.1 <= args.interval < float("inf"):
        parser.error("--interval can not be less than 0.1")
    socket_path = os.path.expanduser(args.socket)
    wanted = list(args.object)
    if not args.no_defaults:
        wanted = DEFAULT_OBJECTS + wanted
    if args.list_objects:
        client = KlippyClient(socket_path)
        available = client.call("objects/list").get("objects", [])
        selected = select_objects(available, wanted, args.exclude)
        for name in sorted(available):
            print("%s %s" % ("*" if name in selected else " ", name))
        return
    outputs = []
    try:
        if args.stdout:
            outputs.append(StdoutOutput())
        for address in args.udp:
            outputs.append(UdpOutput(address))
        for address in args.prusa_metrics:
            outputs.append(PrusaMetricsOutput(address, args.printer))
    except ValueError as e:
        parser.error(str(e))
    if args.influx:
        if (args.database is None) == (args.bucket is None):
            parser.error("--influx needs either --database or --bucket")
        if not args.influx.startswith(("http://", "https://")):
            parser.error("--influx takes an address with http:// or https://")
        # Credentials are not taken from the command line, where every
        # user of the host can read them
        outputs.append(InfluxOutput(
            args.influx, args.database, args.bucket, args.org,
            os.environ.get("INFLUX_USERNAME"),
            os.environ.get("INFLUX_PASSWORD"),
            os.environ.get("INFLUX_TOKEN")))
    if not outputs:
        parser.error("nowhere to write to: give --influx, --udp,"
                     " --prusa-metrics or --stdout")
    collector = Collector(socket_path, outputs, StatusRecorder(args.printer),
                          wanted, args.exclude, args.interval)
    try:
        collector.run(1 if args.once else None)
    except KlippyError as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        pass

if __name__ == '__main__':
    main()
