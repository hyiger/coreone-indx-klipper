#!/usr/bin/env python3
# Tests of the collector that records the status of Klipper for Grafana
# (coreone/telemetry/klipper_telemetry.py): the line protocol that it
# writes, what it makes of a status, and its three ways out - against a
# Klipper, a metric handler and an InfluxDB server that are made up here
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import base64, http.server, json, logging, os, re, socket, sys, tempfile
import threading
import time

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
            check(len(datagram) <= kt.MAX_DATAGRAM, "a datagram of %d bytes"
                  % (len(datagram),))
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
        check(len(datagram) <= kt.MAX_DATAGRAM, "a datagram of %d bytes"
              % (len(datagram),))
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
# An InfluxDB server
######################################################################

class FakeInflux:
    def __init__(self):
        self.requests = []
        self.answers = []
        fake = self
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length).decode()
                code = fake.answers.pop(0) if fake.answers else 204
                fake.requests.append((self.path, dict(self.headers.items()),
                                      body, code))
                self.send_response(code)
                self.send_header('Content-Length', '5')
                self.end_headers()
                self.wfile.write(b"hello")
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
    test_influx()
    print("ok   telemetry: InfluxDB over HTTP")
