#!/usr/bin/env python3
# Tests of the collector that records the status of Klipper for Grafana
# (coreone/telemetry/klipper_telemetry.py): the line protocol that it
# writes, what it makes of a status, and its three ways out - against a
# Klipper, a metric handler and an InfluxDB server that are made up here
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import base64, http.client, http.server, inspect, io, json, logging, os
import random, re, socket, subprocess, sys, tempfile, threading, time
import urllib.error, urllib.request

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "coreone", "telemetry"))
import klipper_telemetry as kt

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))


######################################################################
# A reader of line protocol, written from its description
######################################################################

def split_unescaped(text, seps):
    # The parts of "text" between the characters of "seps" that are not
    # escaped and not inside a quoted string, with the separators
    parts, part, found = [], "", []
    quoted = False
    pos = 0
    while pos < len(text):
        char = text[pos]
        if char == "\\" and pos + 1 < len(text):
            part += text[pos:pos + 2]
            pos += 2
            continue
        if char == '"':
            quoted = not quoted
        elif char in seps and not quoted:
            parts.append(part)
            found.append(char)
            part = ""
            pos += 1
            continue
        part += char
        pos += 1
    check(not quoted, "a string that does not end: %r" % (text,))
    parts.append(part)
    return parts, found

def unescape(text):
    return re.sub(r"\\(.)", r"\1", text)

def parse_line(line):
    check("\n" not in line and line == line.strip(), "line %r" % (line,))
    parts, seps = split_unescaped(line, " ")
    check(len(parts) == 3 and "" not in parts,
          "not three parts: %r" % (line,))
    series, tag_seps = split_unescaped(parts[0], ",")
    check("" not in series, "an empty tag: %r" % (line,))
    tags = {}
    for tag in series[1:]:
        pair, eq = split_unescaped(tag, "=")
        check(len(pair) == 2 and pair[0] and pair[1], "tag %r" % (tag,))
        check(unescape(pair[0]) not in tags, "a tag twice: %r" % (line,))
        tags[unescape(pair[0])] = unescape(pair[1])
    check(sorted(tags) == [unescape(t.split("=")[0]) for t in series[1:]]
          or len(tags) < 2, "tags are not sorted: %r" % (line,))
    fields = {}
    for field in split_unescaped(parts[1], ",")[0]:
        pair, eq = split_unescaped(field, "=")
        check(len(pair) == 2 and pair[0] and pair[1], "field %r" % (field,))
        key, value = unescape(pair[0]), pair[1]
        check(key not in fields, "a field twice: %r" % (line,))
        if value.startswith('"'):
            check(value.endswith('"') and len(value) >= 2,
                  "string %r" % (value,))
            fields[key] = unescape(value[1:-1])
        else:
            check(re.match(r"^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$", value),
                  "a value that is not a float: %r" % (value,))
            fields[key] = float(value)
    check(re.match(r"^-?\d+$", parts[2]), "timestamp %r" % (parts[2],))
    return unescape(series[0]), tags, fields, int(parts[2])

def merge_lines(lines):
    # The points of some lines: {(measurement, tags, time): fields}
    points = {}
    for line in lines:
        measurement, tags, fields, timestamp = parse_line(line)
        key = (measurement, tuple(sorted(tags.items())), timestamp)
        merged = points.setdefault(key, {})
        check(not set(merged) & set(fields), "a field twice in %s" % (key,))
        merged.update(fields)
    return points


######################################################################
# The line protocol
######################################################################

def test_flatten():
    status = {
        'temp': 215.5, 'count': 3, 'on': True, 'off': False, 'none': None,
        'state': "ready", 'long': "x" * 65, 'nan': float('nan'),
        'inf': float('inf'), 'list': [1, 2.5, None, "a"],
        'nested': {'a': {'b': [7]}, 'deep': {'a': {'b': {'c': [1]}}}},
        'pairs': [[1, 2], [3, 4]], 'many': list(range(33)),
        'big': dict([(str(i), i) for i in range(33)]), 'empty': [],
    }
    fields = kt.flatten(status)
    want = {
        'temp': "215.5", 'count': "3.0", 'on': "1", 'off': "0",
        'state': '"ready"', 'list_0': "1.0", 'list_1': "2.5",
        'list_3': '"a"', 'nested_a_b_0': "7.0", 'pairs_0_0': "1.0",
        'pairs_0_1': "2.0", 'pairs_1_0': "3.0", 'pairs_1_1': "4.0",
    }
    check(fields == want, "fields %s" % (fields,))
    # A status with many values is taken whole (only what is inside it
    # can be too large)
    wide = dict([("v%d" % (i,), i) for i in range(50)])
    check(len(kt.flatten(wide)) == 50, "a wide status")
    check(kt.flatten(5.) == {} and kt.flatten(None) == {}, "no dict")

def test_format():
    point = kt.Point("klipper_fan", {'printer': "core one", 'name': "a=b,c"},
                     {'speed': "0.5", 'a b': '"q\\"x\\\\"', 'k=v,w': "1"},
                     1700000000.123456789)
    lines = kt.format_point(point, 17)
    check(lines == ['klipper_fan,name=a\\=b\\,c,printer=core\\ one'
                    ' a\\ b="q\\"x\\\\",k\\=v\\,w=1,speed=0.5 17'],
          "line %s" % (lines,))
    measurement, tags, fields, timestamp = parse_line(lines[0])
    check(measurement == "klipper_fan" and timestamp == 17
          and tags == {'printer': "core one", 'name': "a=b,c"}
          and fields == {'speed': 0.5, 'a b': 'q"x\\', 'k=v,w': 1.},
          "read back: %s %s" % (tags, fields))
    # Strings: what would break a line is taken out
    check(kt.format_value('a"b\\c\nd') == '"a\\"b\\\\c d"', "a string")
    check(kt.format_value(1e-05) == "1e-05"
          and kt.format_value(-3) == "-3.0", "numbers")
    parse_line("m v=%s 0" % (kt.format_value(1e-05),))
    parse_line("m v=%s 0" % (kt.format_value(1e+22),))
    # Nanoseconds, as a database takes them
    lines = kt.format_points([point])
    check(parse_line(lines[0])[3] == 1700000000123456768
          or abs(parse_line(lines[0])[3] - 1700000000123456789) < 1000,
          "time %s" % (lines,))
    # A point that is too long for a line comes in parts
    fields = dict([("field_%02d" % (i,), repr(i * 1.5)) for i in range(60)])
    point = kt.Point("klipper_indx_head", {'printer': "p"}, fields, 5.)
    lines = kt.format_point(point, 99, 200)
    check(len(lines) >= 5 and max([len(l) for l in lines]) <= 200,
          "%d lines of up to %d characters"
          % (len(lines), max([len(l) for l in lines])))
    points = merge_lines(lines)
    check(list(points.keys()) == [("klipper_indx_head", (('printer', "p"),),
                                   99)]
          and list(points.values())[0]
          == dict([(k, float(v)) for k, v in fields.items()]),
          "the parts do not make the point")
    # ... and lines in as few datagrams as they fit in
    datagrams = kt.pack_lines(lines, 500)
    check(max([len(d) for d in datagrams]) <= 500
          and "".join(datagrams) == "".join([l + "\n" for l in lines])
          and len(datagrams) < len(lines), "datagrams")


######################################################################
# From status to points
######################################################################

STATUS = {
    'indx_head': {'state': "ready", 'nozzle_temp': 214.9, 'read_time': 55.5,
                  'nozzle_token': 7, 'faults': [], 'bus_timeouts': 2,
                  'heatbreak_fan_ok': True, 'nozzle_temp_rate': None},
    'indx_toolchanger': {
        'tool': 1, 'busy': False, 'notice': None,
        'targets': [0., 215.], 'offsets': [[0., 0., 0.], [.1, -.2, .05]],
        'stats': {'changes': 4, 'failed_changes': 0},
        'last_change': {'id': 4, 'from_tool': 0, 'to_tool': 1,
                        'completed': True, 'duration': 14.5,
                        'park_time': 6.25, 'pickup_time': 7.}},
    'temperature_sensor chamber air': {'temperature': 31.5},
    'mcu': {'mcu_version': "v0.13", 'mcu_constants': {'CLOCK_FREQ': 1},
            'last_stats': {'mcu_awake': 0.01, 'freq': 180000000}},
    'webhooks': {'state': "ready", 'state_message': "Printer is ready"},
}

def by_measurement(points):
    res = {}
    for point in points:
        check((point.measurement, point.tags.get('name')) not in res,
              "a measurement twice")
        res[(point.measurement, point.tags.get('name'))] = point
    return res

def test_recorder():
    recorder = kt.StatusRecorder("core one")
    points = by_measurement(recorder.get_points(STATUS, 100.))
    check(sorted(points, key=str) == sorted([
        ("klipper_indx_head", None), ("klipper_indx_toolchanger", None),
        ("klipper_temperature_sensor", "chamber air"),
        ("klipper_mcu", "mcu"), ("klipper_webhooks", None)],
        key=str), "measurements %s" % (sorted(points, key=str),))
    head = points[("klipper_indx_head", None)]
    check(head.fields == {'state': '"ready"', 'nozzle_temp': "214.9",
                          'bus_timeouts': "2.0", 'heatbreak_fan_ok': "1"}
          and head.tags == {'printer': "core one"}
          and head.timestamp == 100., "the head: %s" % (head.fields,))
    changer = points[("klipper_indx_toolchanger", None)]
    check(changer.fields == {
        'tool': "1.0", 'busy': "0", 'targets_0': "0.0", 'targets_1': "215.0",
        'offsets_0_0': "0.0", 'offsets_0_1': "0.0", 'offsets_0_2': "0.0",
        'offsets_1_0': "0.1", 'offsets_1_1': "-0.2", 'offsets_1_2': "0.05",
        'stats_changes': "4.0", 'stats_failed_changes': "0.0"},
          "the tool changer: %s" % (changer.fields,))
    check(points[("klipper_temperature_sensor", "chamber air")].tags
          == {'printer': "core one", 'name': "chamber air"}, "the name tag")
    check(points[("klipper_mcu", "mcu")].fields
          == {'last_stats_mcu_awake': "0.01",
              'last_stats_freq': "180000000.0"}, "the mcu")
    # A tool change is recorded once, when it has happened - not the
    # one that was found at the start
    status = json.loads(json.dumps(STATUS))
    check(not [p for p in recorder.get_points(status, 101.)
               if p.measurement == "klipper_indx_tool_change"],
          "a tool change without a tool change")
    status['indx_toolchanger']['last_change'].update(
        {'id': 5, 'from_tool': 1, 'to_tool': -1, 'completed': False,
         'pickup_time': 0.})
    events = [p for p in recorder.get_points(status, 102.)
              if p.measurement == "klipper_indx_tool_change"]
    check(len(events) == 1 and events[0].fields == {
        'from_tool': "1.0", 'to_tool': "-1.0", 'completed': "0",
        'duration': "14.5", 'park_time': "6.25", 'pickup_time': "0.0"}
          and events[0].timestamp == 102.
          and events[0].tags == {'printer': "core one"},
          "the tool change: %s" % ([e.fields for e in events],))
    check(not [p for p in recorder.get_points(status, 103.)
               if p.measurement == "klipper_indx_tool_change"],
          "a tool change twice")
    # After a restart of Klipper the count starts anew
    recorder.reset_events()
    status['indx_toolchanger']['last_change']['id'] = 0
    recorder.get_points(status, 104.)
    status['indx_toolchanger']['last_change']['id'] = 1
    check(len([p for p in recorder.get_points(status, 105.)
               if p.measurement == "klipper_indx_tool_change"]) == 1,
          "the first tool change after a restart")
    # Everything that is written can be read
    for line in kt.format_points(recorder.get_points(STATUS, 106.)):
        parse_line(line)

def test_select():
    available = ["gcode", "configfile", "mcu", "mcu h503", "extruder",
                 "temperature_sensor chamber", "temperature_sensor board",
                 "indx_head", "tmc2130 stepper_x", "bed_mesh", "fan"]
    selected = kt.select_objects(available, kt.DEFAULT_OBJECTS)
    check(selected == ["mcu", "mcu h503", "extruder",
                       "temperature_sensor chamber",
                       "temperature_sensor board", "indx_head", "fan"],
          "selected %s" % (selected,))
    selected = kt.select_objects(
        available, ["tmc2130 *", "bed_mesh", "mcu *", "extruder"],
        ["mcu h503", "extruder"])
    check(selected == ["tmc2130 stepper_x", "bed_mesh"],
          "selected %s" % (selected,))
    check(kt.select_objects(available, kt.DEFAULT_OBJECTS,
                            ["temperature_sensor *", "mcu *"])
          == ["mcu", "extruder", "indx_head", "fan"], "excluded kinds")


######################################################################
# A Klipper that is made up
######################################################################

class FakeKlippy:
    def __init__(self, path):
        self.path = path
        self.status = json.loads(json.dumps(STATUS))
        self.queries = 0
        self.lock = threading.Lock()
        self.sock = self.conn = self.thread = None
        self.stopping = False
    def start(self):
        self.stopping = False
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(1)
        self.thread = threading.Thread(target=self._serve, args=(self.sock,),
                                       daemon=True)
        self.thread.start()
    # After this nothing listens and nothing answers: the thread that
    # serves is told to stop, woken wherever it waits, and waited for.
    # (It owns the connection and closes it; a shutdown() of a connection
    # that the other side has closed already is an error on macOS.)
    def stop(self):
        self.stopping = True
        with self.lock:
            conn = self.conn
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        try:
            # (out of accept(), which the close of a socket does not end
            # everywhere)
            wake = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            wake.connect(self.path)
            wake.close()
        except OSError:
            pass
        self.thread.join(5.)
        check(not self.thread.is_alive(), "the made up Klipper does not stop")
        self.sock.close()
        os.unlink(self.path)
        self.sock = self.thread = None
    def _serve(self, sock):
        while not self.stopping:
            try:
                conn, addr = sock.accept()
            except OSError:
                return
            with self.lock:
                self.conn = conn
            try:
                if not self.stopping:
                    self._talk(conn)
            finally:
                with self.lock:
                    self.conn = None
                conn.close()
    def _talk(self, conn):
        buf = b""
        while 1:
            try:
                data = conn.recv(4096)
            except OSError:
                return
            if not data:
                return
            buf += data
            while b"\x03" in buf:
                msg, buf = buf.split(b"\x03", 1)
                try:
                    conn.sendall(self._handle(json.loads(msg)))
                except OSError:
                    return
    def _handle(self, req):
        with self.lock:
            if req['method'] == "objects/list":
                result = {'objects': list(self.status) + ["gcode"]}
            elif req['method'] == "objects/query":
                self.queries += 1
                wanted = req['params']['objects']
                check(all([v is None for v in wanted.values()]),
                      "the query asks for single values")
                result = {'eventtime': 5.,
                          'status': dict([(n, self.status.get(n, {}))
                                          for n in wanted])}
            else:
                return json.dumps({'id': req['id'], 'error': {
                    'error': "WebRequestError",
                    'message': "no such method"}}).encode() + b"\x03"
        # (with a message in between that is not the answer)
        return (json.dumps({'key': 1, 'params': {}}).encode() + b"\x03"
                + json.dumps({'id': req['id'], 'result': result}).encode()
                + b"\x03")

class UdpSink:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.address = "127.0.0.1:%d" % (self.sock.getsockname()[1],)
    def take(self, duration=0.):
        datagrams = []
        endtime = time.monotonic() + duration
        while 1:
            try:
                datagrams.append(self.sock.recv(65536).decode())
            except socket.timeout:
                if time.monotonic() >= endtime:
                    return datagrams
    def lines(self, duration=0.):
        lines = []
        for datagram in self.take(duration):
            check(len(datagram.encode()) <= kt.MAX_DATAGRAM,
                  "a datagram of %d bytes" % (len(datagram.encode()),))
            check(datagram.endswith("\n"), "a datagram that ends in a line")
            lines.extend(datagram.splitlines())
        return lines

def wait_for(func, timeout, what):
    endtime = time.monotonic() + timeout
    while not func():
        check(time.monotonic() < endtime, "timeout waiting for " + what)
        time.sleep(0.02)

def connected_values(lines):
    return [f['connected'] for m, t, f, ts in map(parse_line, lines)
            if m == "klipper_collector"]

KEPT_SINKS = []

def test_collector(tmpdir):
    path = os.path.join(tmpdir, "klippy.sock")
    klippy = FakeKlippy(path)
    klippy.start()
    sink = UdpSink()
    # (the collector below runs until the tests end and goes on sending: the
    # port stays taken, or the sink of a later test may be given it)
    KEPT_SINKS.append(sink)
    recorder = kt.StatusRecorder("core one")
    # One sample
    collector = kt.Collector(path, [kt.UdpOutput(sink.address)], recorder,
                             kt.DEFAULT_OBJECTS, interval=0.1)
    start = time.time()
    collector.run(1)
    points = merge_lines(sink.lines(0.1))
    measurements = sorted([key[0] for key in points])
    check(measurements == ["klipper_collector", "klipper_indx_head",
                           "klipper_indx_toolchanger", "klipper_mcu",
                           "klipper_temperature_sensor", "klipper_webhooks"],
          "measurements %s" % (measurements,))
    for (measurement, tags, timestamp), fields in points.items():
        check(dict(tags)['printer'] == "core one"
              and start - 0.1 < timestamp * 1e-9 < time.time() + 0.1,
              "tags %s, time %s" % (tags, timestamp))
        if measurement == "klipper_collector":
            check(fields == {'connected': 1., 'objects': 5.},
                  "the collector's own point: %s" % (fields,))
        elif measurement == "klipper_indx_head":
            check(fields['nozzle_temp'] == 214.9
                  and fields['state'] == "ready", "the head: %s" % (fields,))
    # Without a Klipper there is nothing to take a sample of
    klippy.stop()
    try:
        collector.run(1)
        check(False, "a sample without a Klipper")
    except kt.KlippyError as e:
        pass
    # A record that goes on: at its pace, through a restart of Klipper,
    # and with the tool changes that happen meanwhile
    klippy.start()
    sink.take(0.1)
    kt.RECONNECT_TIME = 0.1
    thread = threading.Thread(target=collector.run, daemon=True)
    thread.start()
    time.sleep(1.05)
    lines = sink.lines()
    values = connected_values(lines)
    check(9 <= len(values) <= 12 and set(values) == {1.},
          "%d samples in a second at 10 a second" % (len(values),))
    check(not [l for l in lines if "klipper_indx_tool_change" in l],
          "a tool change that was not seen happening")
    with klippy.lock:
        klippy.status['indx_toolchanger']['last_change'].update(
            {'id': 5, 'duration': 9.5})
    wait_for(lambda: [l for l in sink.lines()
                      if "klipper_indx_tool_change" in l], 1.,
             "the tool change")
    time.sleep(0.3)
    check(not [l for l in sink.lines() if "klipper_indx_tool_change" in l],
          "the tool change again")
    klippy.stop()
    wait_for(lambda: 0. in connected_values(sink.lines()), 2.,
             "the record of the lost connection")
    klippy = FakeKlippy(path)
    klippy.status['indx_head']['nozzle_temp'] = 50.
    klippy.start()
    def recorded_again():
        points = merge_lines(sink.lines())
        return [f for k, f in points.items() if k[0] == "klipper_indx_head"
                and f['nozzle_temp'] == 50.]
    wait_for(recorded_again, 2., "the record after a restart")
    check(thread.is_alive(), "the collector ended")
    klippy.stop()
    return len(measurements)


######################################################################
# The metric handler of Prusa's firmware
######################################################################

# How utils/metrics/collect.py of Prusa-Firmware-Buddy takes a datagram
# apart
SYSLOG_RE = re.compile(
    r'<(?P<PRI>\d+)>1\s+(?P<TM>\S+)\s+(?P<HOST>\S+)'
    r'\s+(?P<APP>\S+)\s+(?P<PROCID>\S+)\s+(?P<SD>\S+)'
    r'\s+(?P<MSGID>\S+)\s+(?P<MSG>.*)', re.MULTILINE | re.DOTALL)
METRIC_NAME_RE = re.compile(r'^[a-zA-Z_0-9]+$')

def test_prusa_metrics(prusa_dir=None):
    if prusa_dir is not None:
        # ... if it still does
        with open(os.path.join(prusa_dir, "utils", "metrics",
                               "collect.py")) as f:
            source = f.read()
        for part in (r"r'<(?P<PRI>\d+)>1\s+(?P<TM>\S+)\s+(?P<HOST>\S+)'",
                     r"r'\s+(?P<APP>\S+)\s+(?P<PROCID>\S+)\s+(?P<SD>\S+)'",
                     r"r'\s+(?P<MSGID>\S+)\s+(?P<MSG>.*)'",
                     "match.groupdict()['APP'] == 'buddy'",
                     "header, serialized_points = msg.split(maxsplit=1)",
                     "assert self.version in [2, 3, 4]",
                     "return timedelta(microseconds=int(timestamp))",
                     "r'^[a-zA-Z_0-9]+$'"):
            check(part in source, "Prusa's metric handler no longer has %r"
                  % (part,))
    sink = UdpSink()
    output = kt.PrusaMetricsOutput(sink.address, "core one / 1")
    recorder = kt.StatusRecorder("core one")
    # (a status that needs more than one datagram)
    status = json.loads(json.dumps(STATUS))
    for i in range(12):
        status["temperature_sensor s%d" % (i,)] = dict(
            [("value_%02d" % (j,), i + j * 0.5) for j in range(20)])
    sent = []
    for i in range(3):
        now = time.time()
        points = recorder.get_points(status, now)
        points.append(kt.Point("klipper_late", {}, {'v': "1"}, now + 0.25))
        sent.append(points)
        output.write(points)
        time.sleep(0.5)
    datagrams = sink.take(0.1)
    check(len(datagrams) > 6, "%d datagrams" % (len(datagrams),))
    msg_ids, times, got = [], [], [{}, {}, {}]
    for datagram in datagrams:
        check(len(datagram.encode()) <= kt.MAX_DATAGRAM,
              "a datagram of %d bytes" % (len(datagram.encode()),))
        match = SYSLOG_RE.fullmatch(datagram)
        check(match is not None and match.group('APP') == "buddy"
              and match.group('HOST') == "core_one___1",
              "the header of %r" % (datagram[:80],))
        header, lines = match.group('MSG').strip().split(maxsplit=1)
        header = dict([v.split('=') for v in header.split(',')])
        check(sorted(header) == ["msg", "tm", "v"] and header['v'] == "4",
              "header %s" % (header,))
        msg_ids.append(int(header['msg']))
        times.append(int(header['tm']))
        for line in lines.splitlines():
            measurement, tags, fields, diff_us = parse_line(line)
            check(METRIC_NAME_RE.match(measurement), measurement)
            check(diff_us in (0, 250000), "a point %dus after the header"
                  % (diff_us,))
            # (which of the three writes a datagram is of: they were
            # half a second apart)
            batch = min(range(3), key=lambda b: abs(
                times[-1] - times[0] - b * 500000))
            key = (measurement, tuple(sorted(tags.items())), diff_us)
            merged = got[batch].setdefault(key, {})
            check(not set(merged) & set(fields), "a field twice")
            merged.update(fields)
    check(msg_ids == list(range(len(datagrams))), "numbers %s" % (msg_ids,))
    # The time of the header counts up, and tells the handler how far
    # apart the points of two datagrams are
    steps = sorted(set([b - a for a, b in zip(times, times[1:])]))
    check(times[0] >= 0 and steps[0] == 0
          and all([s == 0 or 450000 < s < 650000 for s in steps]),
          "times of the headers: %s" % (times,))
    for points, batch in zip(sent, got):
        want = {}
        for point in points:
            diff_us = int(round((point.timestamp - points[0].timestamp)
                                * 1e6))
            want[(point.measurement, tuple(sorted(point.tags.items())),
                  diff_us)] = dict([
                      (k, json.loads(v)) for k, v in point.fields.items()])
        check(batch == want, "the points of a write did not arrive")
    return len(datagrams)


######################################################################
# The size of a datagram: in bytes, whatever the names are
######################################################################

# What an output for datagrams sends of these points: their bytes
def datagrams_of(output, points):
    sent = []
    output.send = lambda datagrams: sent.extend(
        [datagram.encode() for datagram in datagrams])
    output.write(points)
    return sent

def udp_outputs(printer_name):
    yield kt.UdpOutput("127.0.0.1:9")
    output = kt.PrusaMetricsOutput("127.0.0.1:9", printer_name)
    # (the header gets longer with the number of the message)
    output.msg_id = 9995
    yield output

# Each datagram is within the limit and made of whole lines, and all of the
# fields arrive but those that have to be left out.  Returns the largest.
def check_datagrams(output, points, left_out=()):
    sent = datagrams_of(output, points)
    lines = []
    for datagram in sent:
        check(len(datagram) <= kt.MAX_DATAGRAM, "%s: a datagram of %d bytes"
              % (type(output).__name__, len(datagram)))
        text = datagram.decode()
        if isinstance(output, kt.PrusaMetricsOutput):
            match = SYSLOG_RE.fullmatch(text)
            check(match is not None, "the header of %r" % (text[:80],))
            text = match.group('MSG').split(maxsplit=1)[1]
        check(text.endswith("\n"), "a datagram that ends in a line")
        lines.extend(text[:-1].split("\n"))
    got = {}
    for (measurement, tags, timestamp), fields in merge_lines(lines).items():
        got[(measurement, dict(tags).get('name'))] = set(fields)
    want = {}
    for point in points:
        fields = set(point.fields) - set(left_out)
        if fields:
            want[(point.measurement, point.tags.get('name'))] = fields
    check(got == want, "%s: the fields that arrived: %s, not %s"
          % (type(output).__name__, got, want))
    return max([len(datagram) for datagram in sent] or [0])

def test_datagram_size():
    # A long name in Chinese, and the status of eight tools
    status = json.loads(json.dumps(STATUS))
    status['print_stats'] = {'filename': "\u82b1\u74f6" * 27 + ".gcode",
                             'state': "printing", 'print_duration': 1234.5}
    status['indx_toolchanger'].update({
        'targets': [215.] * 8,
        'offsets': [[.125 * i, -.25 * i, .0625] for i in range(8)],
        'extruded': [1234.5 + i for i in range(8)]})
    names = ["Printer", "K\u00fcche", "\u82b1\u74f6" * 20,
             "\U0001f338 " * 30, "a\udcff\udcfe", "p" * 300]
    largest = 0
    for name in names:
        points = kt.StatusRecorder(name).get_points(status, time.time())
        for output in udp_outputs(name):
            largest = max(largest, check_datagrams(output, points))
    # Statuses of all kinds, with characters of 1 to 4 bytes and those that
    # are written with a backslash
    rnd = random.Random(383)
    names = "ab0 ,=\\\u00fc\u82b1\U0001f338"
    def text(most, chars=names):
        return "x" + "".join([rnd.choice(chars)
                              for i in range(rnd.randrange(most))]) + "x"
    for i in range(150):
        status = {"kind%d %s" % (j, text(20)): dict([
            ("%02d%s" % (k, text(30)),
             rnd.choice([text(63, names + "\"\n\udcff"), 1.5, True, [1, 2]]))
            for k in range(rnd.randrange(1, 40))]) for j in range(4)}
        points = kt.StatusRecorder(text(40)).get_points(status, time.time())
        for output in udp_outputs(text(60)):
            largest = max(largest, check_datagrams(output, points))
    check(kt.MAX_DATAGRAM - 10 <= largest, "the largest has %d bytes only"
          % (largest,))
    # A field that fills a datagram to the last byte is sent, and one that
    # is a byte longer is left out: the others of its point arrive
    for output in udp_outputs("Printer"):
        def fits(length):
            point = kt.Point("klipper_x", {'printer': "p"},
                             {'a': "1.0", "\u82b1" + "y" * length: "2.0"}, 5.)
            output.msg_id = 100
            sent = datagrams_of(output, [point])
            return b"yyy" in b"".join(sent), sent, point
        length = max([n for n in range(1000, 1200) if fits(n)[0]])
        found, sent, point = fits(length)
        check(max([len(d) for d in sent]) == kt.MAX_DATAGRAM,
              "the longest field: %d bytes" % (max([len(d) for d in sent]),))
        check_datagrams(output, [point])
        found, sent, point = fits(length + 1)
        check_datagrams(output, [point], [k for k in point.fields if k != 'a'])
        # ... and with names that leave no room for any field, nothing
        point.tags = {'printer': "\u82b1" * 500}
        check(datagrams_of(output, [point]) == [], "a point without room")
        # (a line for a database over HTTP has no limit)
        check(len(kt.format_points([point])) == 1, "left out without a limit")
    return largest


######################################################################
# An InfluxDB server
######################################################################

class FakeInflux:
    def __init__(self):
        self.requests = []
        # The codes of the answers to come, then 204; and whether they end
        # before their length
        self.answers = []
        self.cut = False
        # Where an answer from 300 to 399 leads to: a page that is there
        self.location = None
        fake = self
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                fake.requests.append((self.path, dict(self.headers.items()),
                                      None, 200))
                self.send_response(200)
                self.send_header('Content-Length', '5')
                self.end_headers()
                self.wfile.write(b"login")
            def do_POST(self):
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length).decode()
                code = fake.answers.pop(0) if fake.answers else 204
                fake.requests.append((self.path, dict(self.headers.items()),
                                      body, code))
                self.send_response(code)
                self.send_header('Content-Length', '64' if fake.cut else '5')
                if fake.location is not None and 300 <= code < 400:
                    self.send_header('Location', fake.location)
                self.end_headers()
                self.wfile.write(b"hello")
                self.close_connection = True
            def log_message(self, *args):
                pass
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/" % (self.server.server_address[1],)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
    def stop(self):
        self.server.shutdown()
        self.server.server_close()

def test_influx():
    influx = FakeInflux()
    points = [kt.Point("klipper_fan", {'printer': "p"}, {'speed': "0.5"},
                       100. + i) for i in range(5)]
    # InfluxDB 1.x: a database, and a name and password if it wants them
    output = kt.InfluxOutput(influx.url, database="buddy", username="me",
                             password="secret word")
    output.write(points[:2])
    path, headers, body, code = influx.requests.pop()
    check(path == "/write?db=buddy&precision=ns", "path %s" % (path,))
    check(headers['Authorization'] == "Basic "
          + base64.b64encode(b"me:secret word").decode(), "authorization")
    check(body == "klipper_fan,printer=p speed=0.5 100000000000\n"
          "klipper_fan,printer=p speed=0.5 101000000000\n",
          "body %r" % (body,))
    # InfluxDB 2.x: a bucket, an organization and a token
    output = kt.InfluxOutput(influx.url, bucket="printers", org="my org",
                             token="t0ken")
    output.write(points[:1])
    path, headers, body, code = influx.requests.pop()
    check(path == "/api/v2/write?bucket=printers&precision=ns&org=my+org"
          and headers['Authorization'] == "Token t0ken", "path %s" % (path,))
    # What a server can not take now is kept, and sent in order later
    influx.answers = [503]
    output.write(points[1:2])
    check(len(output.backlog) == 1 and output.failing, "nothing kept")
    influx.answers = [500]
    output.write(points[2:3])
    check(len(output.backlog) == 2, "kept %d" % (len(output.backlog),))
    output.write(points[3:4])
    bodies = [body for path, headers, body, code in influx.requests
              if code == 204]
    check([parse_line(b.strip())[3] for b in bodies]
          == [101000000000, 102000000000, 103000000000]
          and not output.backlog and not output.failing,
          "sent later: %s" % (bodies,))
    # What a server refuses is not sent again
    del influx.requests[:]
    influx.answers = [400]
    output.write(points[4:5])
    check(not output.backlog and len(influx.requests) == 1,
          "a refused batch was kept")
    # A server that is not there
    influx.stop()
    output.timeout = 0.5
    for i in range(kt.MAX_BACKLOG + 5):
        output.backlog.append("x")
    output.write(points[:1])
    check(len(output.backlog) == kt.MAX_BACKLOG and output.failing,
          "the backlog holds %d" % (len(output.backlog),))


# Every answer that is an error: a batch that the server can not read or
# finds too large is dropped, and all else keeps it (408: the server did not
# get all of it in time, #406).  What is kept is sent again before what came
# after it, each sample with its own time, and nothing else is sent: a
# redirect leads nowhere, and with the token least of all.
def test_answers():
    codes = [int(code) for code in http.HTTPStatus if code >= 300]
    check(len(codes) > 40 and {301, 307, 401, 403, 404, 408, 425, 429, 503}
          < set(codes), "the codes: %s" % (codes,))
    points = [kt.Point("klipper_fan", {}, {'speed': "0.5"}, 100. + i)
              for i in range(3)]
    influx = FakeInflux()
    for code in codes:
        for location in ((None, "/login") if code < 400 else (None,)):
            influx.requests, influx.location = [], location
            output = kt.InfluxOutput(influx.url, bucket="b", token="t0ken")
            influx.answers = [code, code]
            for point in points:
                output.write([point])
            sent = [(body and parse_line(body.strip())[3] // 10**9, answer)
                    for path, headers, body, answer in influx.requests]
            want = [(100, code), (100, code), (100, 204), (101, 204),
                    (102, 204)]
            if code in (400, 413, 422):
                want = [(100, code), (101, code), (102, 204)]
            check(sent == want and not output.backlog and not output.failing
                  and not output.refusing, "%d, to %s: sent %s"
                  % (code, location, sent))
    influx.stop()
    return len(codes)


######################################################################
# What goes wrong with an output
######################################################################

# An answer that is cut short, with any code: what the server did not say
# that it took is kept, the others get their samples, and all is sent later
def test_cut_short(tmpdir):
    for code in (200, 204, 429, 503):
        influx = FakeInflux()
        output = kt.InfluxOutput(influx.url, database="d")
        points = [kt.Point("klipper_fan", {}, {'speed': "0.5"}, 100. + i)
                  for i in range(4)]
        influx.answers, influx.cut = [code, code], True
        output.write(points[:1])
        output.write(points[1:2])
        # (a 204 has no text: it is whole)
        check(len(output.backlog) == (0 if code == 204 else 2),
              "%d: %d batches kept" % (code, len(output.backlog)))
        influx.cut, before = False, len(influx.requests)
        output.write(points[2:3])
        bodies = [parse_line(r[2].strip())[3] // 10**9
                  for r in influx.requests[before:]]
        check(bodies == ([102] if code == 204 else [100, 101, 102])
              and not output.backlog and not output.failing,
              "%d: sent later: %s" % (code, bodies))
        # What is refused is refused, however much of the reason came
        influx.answers, influx.cut = [400], True
        output.write(points[3:4])
        check(not output.backlog and output.refusing, "a refused batch")
        influx.stop()
    # The whole collector
    path = os.path.join(tmpdir, "klippy2.sock")
    klippy = FakeKlippy(path)
    klippy.start()
    influx, sink = FakeInflux(), UdpSink()
    KEPT_SINKS.append(sink)
    influx.answers, influx.cut = [503] * 1000, True
    output = kt.InfluxOutput(influx.url, database="d")
    collector = kt.Collector(path, [output, kt.UdpOutput(sink.address)],
                             kt.StatusRecorder("p"), kt.DEFAULT_OBJECTS,
                             interval=0.1)
    thread = threading.Thread(target=collector.run, daemon=True)
    thread.start()
    wait_for(lambda: len(output.backlog) >= 3, 5., "batches that are kept")
    sink.take()
    wait_for(lambda: connected_values(sink.lines()), 2., "the other output")
    kept = len(output.backlog)
    influx.answers, influx.cut = [], False
    wait_for(lambda: not output.backlog and not output.failing, 5.,
             "the batches that were kept")
    times = [parse_line(r[2].splitlines()[0])[3] for r in influx.requests
             if r[3] == 204]
    check(len(times) >= kept and times == sorted(set(times)),
          "each batch once, in their order: %s" % (times,))
    check(thread.is_alive() and collector.connected, "the collector ended")

# A server that takes the connection and never answers: asleep, busy, or
# behind a firewall that drops packets.  A write to it waits, here for
# longer than this test does.  The samples are taken all the same and the
# other output gets them meanwhile, and the server gets them later, each
# once and in their order (#576).  (How fast they come is not measured: a
# machine that stands still for a moment is no fault of the collector.)
def test_no_answer(tmpdir):
    path = os.path.join(tmpdir, "klippy3.sock")
    klippy = FakeKlippy(path)
    klippy.start()
    hole = socket.socket()
    hole.bind(("127.0.0.1", 0))
    hole.listen(50)
    # (the samples that an output got, each by its time as a line has it,
    # however many of them a write had: an output that was busy gets those
    # that waited at once)
    class Other:
        def __init__(self):
            self.taken = []
        def write(self, points):
            self.taken.extend([int(round(p.timestamp * 1e9)) for p in points
                               if p.measurement == "klipper_collector"])
    other, count = Other(), 40
    output = kt.InfluxOutput("http://127.0.0.1:%d" % (hole.getsockname()[1],),
                             database="d", timeout=60.)
    collector = kt.Collector(path, [output, other], kt.StatusRecorder("p"),
                             kt.DEFAULT_OBJECTS, interval=0.1)
    thread = threading.Thread(target=collector.run, args=(count,),
                              daemon=True)
    thread.start()
    wait_for(lambda: len(other.taken) >= 12 and output.backlog, 10.,
             "12 samples for the other output while the write to the"
             " database waits")
    check(len(output.backlog) == 1 and not output.failing,
          "the write to the database did not wait: %d batches, failing %s"
          % (len(output.backlog), output.failing))
    # The database answers again, and the write that waited ends: nothing
    # listens any more where it went
    influx = FakeInflux()
    output.url = influx.url + "write?db=d&precision=ns"
    hole.close()
    thread.join(20.)
    check(not thread.is_alive(), "the record does not end")
    taken = [parse_line(line)[3] for r in influx.requests if r[3] == 204
             for line in r[2].splitlines()
             if line.startswith("klipper_collector")]
    # (in the order in which they were taken, which is that of the other
    # output: not by what the clock said)
    check(len(other.taken) == count and len(set(other.taken)) == count
          and taken == other.taken and not output.backlog,
          "%d samples for the other output, and for the database %d, each"
          " once and in their order: %s, %s" % (len(other.taken), len(taken),
                                                other.taken, taken))
    # A record that ends has written what it took, however long that takes
    class Slow(Other):
        def write(self, points):
            time.sleep(0.3)
            Other.write(self, points)
    slow = Slow()
    kt.Collector(path, [slow], kt.StatusRecorder("p"),
                 kt.DEFAULT_OBJECTS).run(1)
    check(len(slow.taken) == 1, "a sample that is not written at the end")
    klippy.stop()
    influx.stop()

# The systemd unit takes the user name and the password of the database, or
# its token, from a file.  Moonraker gives every file of its folders
# (~/printer_data) to each device that it trusts, by default the whole home
# network: the file is none of those, and the README names the same one
# (#577)
def test_unit_file():
    folder = os.path.dirname(kt.__file__)
    with open(os.path.join(folder, "klipper-telemetry.service"),
              encoding="utf-8") as f:
        unit = f.read()
    with open(os.path.join(folder, "README.md"), encoding="utf-8") as f:
        readme = f.read()
    files = re.findall(r"^EnvironmentFile=-?(\S+)$", unit, re.M)
    check(len(files) == 1 and files[0].startswith("/etc/"),
          "the unit file keeps the password of the database in %s, which"
          " Moonraker serves" % (files,))
    check(files[0] in readme, "the README does not name %s" % (files[0],))

# All that the network can come up with
def net_errors():
    found = [c for c in vars(http.client).values()
             if inspect.isclass(c) and issubclass(c, http.client.HTTPException)]
    check(len(found) > 8, "the errors of http.client: %s" % (found,))
    made = {http.client.IncompleteRead: (b"part", 60),
            http.client.UnknownProtocol: ("HTTP/9",),
            http.client.LineTooLong: ("header line",),
            http.client.BadStatusLine: ("?",)}
    for c in found:
        yield c(*made.get(c, ()))
    for e in (urllib.error.URLError("no route"), ConnectionResetError(),
              BrokenPipeError(), socket.timeout("late"),
              socket.gaierror(8, "?"), OSError(5, "?"),
              ValueError("Invalid header value b't0ken'"),
              UnicodeEncodeError("idna", "", 0, 1, "label empty")):
        yield e

class FailingBody(io.BytesIO):
    def __init__(self, error):
        io.BytesIO.__init__(self)
        self.error = error
    def read(self, *args):
        raise self.error

# Every way out, with every error: none of them ends the record, or keeps a
# sample from the output after it
def test_failing_outputs():
    point = kt.Point("klipper_fan", {'printer': "p"}, {'speed': "0.5"}, 100.)
    class Last:
        def __init__(self):
            self.taken = 0
        def write(self, points):
            self.taken += 1
    opener = urllib.request.OpenerDirector
    urlopen, getaddrinfo = opener.open, socket.getaddrinfo
    stdout, warning = sys.stdout, logging.warning
    said = []
    logging.warning = lambda msg, *args: said.append(msg % args)
    # (all that the module has: a new one is not forgotten here)
    makers = {'StdoutOutput': kt.StdoutOutput,
              'UdpOutput': lambda: kt.UdpOutput("printer.example:9"),
              'PrusaMetricsOutput':
              lambda: kt.PrusaMetricsOutput("printer.example:9", "p"),
              'InfluxOutput': lambda: kt.InfluxOutput(
                  "http://127.0.0.1:9", database="d", token="t0ken")}
    classes = [name for name, c in vars(kt).items()
               if inspect.isclass(c) and hasattr(c, "write")]
    check(sorted(classes) == sorted(makers), "the outputs: %s" % (classes,))
    count = 0
    try:
        for name in classes:
            for error in net_errors():
                bodies = [None]
                if name == 'InfluxOutput':
                    bodies = [None, 503, 429, 408, 401, 302, 400]
                for code in bodies:
                    def fail(*args, **kwargs):
                        if code is None:
                            raise error
                        raise urllib.error.HTTPError(
                            "http://127.0.0.1", code, "?", {},
                            FailingBody(error))
                    class Closed:
                        write = flush = fail
                    opener.open = socket.getaddrinfo = fail
                    output, last = makers[name](), Last()
                    collector = kt.Collector("", [output, last], None, [])
                    if name == 'StdoutOutput':
                        sys.stdout = Closed
                    # (each output has a thread that writes to it: until
                    # that is done)
                    for i in range(2):
                        collector._write([point])
                        collector._flush()
                    sys.stdout = stdout
                    what = "%s, %r, %s" % (name, error, code)
                    check(last.taken == 2, "a sample is missing: " + what)
                    if name == 'InfluxOutput':
                        check(len(output.backlog) == (0 if code == 400 else 2),
                              "%d batches kept: %s"
                              % (len(output.backlog), what))
                    # Standard output that nobody reads is let go
                    gone = (name == 'StdoutOutput'
                            and isinstance(error, BrokenPipeError))
                    check((output in [w.output for w in collector.writers])
                          != gone, what)
                    count += 1
        check(said and not [m for m in said if "t0ken" in m],
              "the token is said: %s" % (said,))
        # ... and with no other output that is the end
        error, code = BrokenPipeError(), None
        sys.stdout = Closed
        try:
            collector = kt.Collector("", [kt.StdoutOutput()], None, [])
            collector._write([point])
            collector._flush()
            ended = False
        except SystemExit:
            ended = True
        sys.stdout = stdout
        check(ended, "goes on without an output")
    finally:
        opener.open, socket.getaddrinfo = urlopen, getaddrinfo
        sys.stdout, logging.warning = stdout, warning
    return count

# What Klipper's socket can say, and is no status: the collector tries again
def test_odd_answers(tmpdir):
    path = os.path.join(tmpdir, "odd.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    for answer in (b"[1]\x03", b"5\x03", b"null\x03", b'"id"\x03',
                   b"\xff\x03", b"{\x03", b"", b'{"id": 1',
                   b'{"id": 1, "error": 5}\x03',
                   b'{"id": 1, "result": null}\x03',
                   b'{"id": 1, "result": [1]}\x03'):
        client = kt.KlippyClient(path)
        conn, addr = server.accept()
        conn.sendall(answer)
        conn.shutdown(socket.SHUT_WR)
        try:
            res = client.call("objects/list")
            raise SystemExit("FAIL %r is taken as %r" % (answer, res))
        except (OSError, kt.KlippyError):
            pass
        client.close()
        conn.close()
    server.close()

def test_arguments():
    for args in (["--interval", "nan", "--stdout"],
                 ["--interval", "inf", "--stdout"],
                 ["--interval", "0", "--stdout"],
                 ["--influx", "127.0.0.1:8086", "--database", "d"]):
        res = subprocess.run([sys.executable, kt.__file__, "--socket",
                              "/nothing/here", "--once"] + args,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        check(res.returncode == 2 and args[0].encode() in res.stdout,
              "%s: %s" % (args, res.stdout.decode()))

if __name__ == "__main__":
    prusa_dir = None
    if len(sys.argv) > 2 and sys.argv[1] == "--prusa":
        prusa_dir = sys.argv[2]
    # The collector logs the failures that the tests below provoke
    logging.disable(logging.CRITICAL)
    test_flatten()
    test_format()
    print("ok   telemetry: line protocol")
    test_recorder()
    test_select()
    print("ok   telemetry: status to points")
    with tempfile.TemporaryDirectory() as tmpdir:
        count = test_collector(tmpdir)
    print("ok   telemetry: collector (%d measurements, a restart of Klipper)"
          % (count,))
    count = test_prusa_metrics(prusa_dir)
    print("ok   telemetry: Prusa's metric handler (%d datagrams%s)"
          % (count, "" if prusa_dir is None
             else ", framing compared with its source"))
    print("ok   telemetry: the size of datagrams (up to %d bytes)"
          % (test_datagram_size(),))
    test_influx()
    print("ok   telemetry: InfluxDB over HTTP (%d answers that are errors)"
          % (test_answers(),))
    with tempfile.TemporaryDirectory() as tmpdir:
        test_cut_short(tmpdir)
        test_odd_answers(tmpdir)
        test_no_answer(tmpdir)
    print("ok   telemetry: outputs that fail (%d ways)"
          % (test_failing_outputs(),))
    test_arguments()
    test_unit_file()
    print("ok   telemetry: arguments, and the unit file")
