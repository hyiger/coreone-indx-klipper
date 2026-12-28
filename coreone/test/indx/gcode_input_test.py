#!/usr/bin/env python3
# The g-code that a host sends to the pseudo-terminal (GCodeIO of
# klippy/gcode.py), read in blocks that end anywhere (#377)
#
# A read may end within a character of a comment (the degree sign is two
# bytes): no line is lost by that, and each gets its answer, which a host
# waits for before it sends the next one.  A line whose command is no text is
# an error of its own, and the lines around it run.  The counters of the
# moves (the tool changer tells a host's print by them) and what else the
# input does - M112 out of order, no more input while many lines wait, a
# line that is not complete yet - are the same for every split.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, socket, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path[:0] = [os.path.join(REPO_DIR, name) for name in ("klippy", "scripts")]
import gcode as klippy_gcode, logextract

DEGREE = "\u00b0".encode()

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeMutex:
    def __enter__(self):
        pass
    def __exit__(self, *args):
        pass

class FakeToolhead:
    def get_last_move_time(self):
        return 0.
    def dwell(self, delay):
        pass
    def wait_moves(self):
        pass

class FakePrinter:
    config_error = Exception
    def __init__(self, fd, **start_args):
        self.start_args = dict(start_args, gcode_fd=fd)
        self.objects = {'toolhead': FakeToolhead()}
        self.events, self.shutdowns, self.exits = [], [], []
        # (the reactor: whether the input is read)
        self.reading = False
    def get_start_args(self):
        return self.start_args
    def get_reactor(self):
        return self
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        self.events.append(event)
        return []
    def invoke_shutdown(self, msg):
        self.shutdowns.append(msg)
    def request_exit(self, result):
        self.exits.append(result)
    def get_state_message(self):
        return "ready", "ready"
    # The reactor
    def mutex(self):
        return FakeMutex()
    def register_fd(self, fd, callback):
        check(not self.reading, "the input is read twice")
        self.reading = True
        return callback
    def unregister_fd(self, handle):
        self.reading = False

# The real dispatcher and the real input, and a host at the other end
class Host:
    def __init__(self, **start_args):
        self.sock, self.klippy_sock = socket.socketpair()
        self.klippy_sock.setblocking(False)
        self.sock.setblocking(False)
        self.printer = printer = FakePrinter(self.klippy_sock.fileno(),
                                             **start_args)
        self.gcode = gcode = klippy_gcode.GCodeDispatch(printer)
        printer.objects['gcode'] = gcode
        self.io = klippy_gcode.GCodeIO(printer)
        self.ran, self.received = [], b""
        # (what a command does while it runs)
        self.on_run = {}
        for cmd in ("G1", "M104", "M117"):
            gcode.register_command(cmd, self.run)
        gcode._handle_ready()
        self.io._handle_ready()
        self.answers()
    def close(self):
        self.sock.close()
        self.klippy_sock.close()
    def run(self, gcmd):
        line = gcmd.get_commandline()
        self.ran.append(line)
        # (a host reads all the time: on Linux a socket holds some 280
        # answers, and klippy drops what does not go out)
        self.receive()
        if line in self.on_run:
            self.on_run[line]()
    # The host sends blocks, and klippy reads each by itself
    def send(self, *blocks):
        for block in blocks:
            self.sock.sendall(block)
            self.io._process_data(0.)
    def receive(self):
        while 1:
            try:
                self.received += self.sock.recv(65536)
            except BlockingIOError:
                return
    def answers(self):
        self.receive()
        data, self.received = self.received, b""
        return data.decode().split("\n")[:-1]
    # What came of the input: the lines that ran, the answers, and the
    # moves that were read and that ran
    def result(self):
        ran, self.ran = self.ran, []
        return ran, self.answers(), self.io.moves_read, self.io.moves_run

def run_blocks(*blocks):
    host = Host()
    try:
        host.send(*blocks)
        return host.result()
    finally:
        host.close()

# The reproduction of the issue, and every split of a text with characters
# of two, three and four bytes in one, two and three places
def test_splits():
    ran, answers, moves_read, moves_run = run_blocks(
        b'G1 X2\n; temp \xc2', b'\xb0C\nM104 S0\n', b'M105\n')
    check(ran == ["G1 X2", "M104 S0"] and moves_read == moves_run == 1
          and answers == ["ok"] * 3 + ["ok T:0"],
          "three reads: ran %s, answers %s, moves %d, %d"
          % (ran, answers, moves_read, moves_run))
    text = ("G1 X1 ; 210 \u00b0C\nM117 \u20ac \U0001f600 \u00b0\n"
            "N3 G0 X2*7\nG1 X3\n").encode()
    whole = run_blocks(text)
    # (G0 is not known to this dispatcher, and is a move all the same)
    check(whole[0] == ["G1 X1 ; 210 \u00b0C",
                       "M117 \u20ac \U0001f600 \u00b0", "G1 X3"]
          and whole[1] == ["ok", "ok", '// Unknown command:"G0"', "ok", "ok"]
          and whole[2:] == (3, 3), "one read: %s" % (whole,))
    for i in range(1, len(text)):
        for j in range(i, len(text)):
            blocks = [b for b in (text[:i], text[i:j], text[j:]) if b]
            res = run_blocks(*blocks)
            check(res == whole, "split at %d and %d: %s" % (i, j, res))
    res = run_blocks(*[text[i:i+1] for i in range(len(text))])
    check(res == whole, "byte by byte: %s" % (res,))

# A character at the end of what is read at once (4096 bytes)
def test_read_limit():
    for at in (4093, 4094, 4095, 4096, 4097):
        # (the first byte of the degree sign is at this place)
        lines = [b"G1 X%d" % (i,) for i in range(300)]
        text = b"\n".join(lines) + b"\n;"
        text += b" " * (at - len(text)) + DEGREE + b"C\nM104 S0\nG1 X9\n"
        check(text.index(DEGREE) == at, "the text of the test")
        host = Host()
        try:
            host.sock.sendall(text)
            for i in range(2):
                host.io._process_data(0.)
            res = host.result()
        finally:
            host.close()
        check(res == ([l.decode() for l in lines] + ["M104 S0", "G1 X9"],
                      ["ok"] * 303, 301, 301),
              "a character at byte %d: %d lines ran, %d answers, moves"
              " %d, %d" % (at, len(res[0]), len(res[1]), res[2], res[3]))

# A comment may be no text (a degree sign of another encoding, say): the line
# is none the worse for it, and runs
def test_comment():
    lines = [b"G1 X5 ; 20\xb0C", b"M104 S200 ;\xff", b"; \xfcber", b"G1 X6"]
    want = ["G1 X5 ; 20\\xb0C", "M104 S200 ;\\xff", "G1 X6"]
    text = b"\n".join(lines) + b"\n"
    for i in range(len(text)):
        host = Host()
        try:
            host.send(*[b for b in (text[:i], text[i:]) if b])
            res = host.result()
            events = host.printer.events
        finally:
            host.close()
        check(res == (want, ["ok"] * 4, 2, 2) and not events,
              "a comment that is no text, split at %d: %s, %s"
              % (i, res, events))

# A command that is no text: an error and an answer of that line, whatever
# reads it came in, and the others run
def test_invalid():
    for bad, shown in ((b"G1 X5\xb0 ; there", "G1 X5\\xb0 ; there"),
                       (b"M104 S\xff", "M104 S\\xff"),
                       (b"\xc2", "\\xc2"),
                       ("\u00b0 ".encode() + b"\xc2\r", "\u00b0 \\xc2")):
        text = (b"G1 X1 ;" + DEGREE + b"\n" + bad + b"\nG1 X2\nM105\n")
        want = (["G1 X1 ;\u00b0", "G1 X2"],
                ["ok", "!! The line '%s' is not UTF-8, so it was not run"
                 % (shown,), "ok", "ok", "ok T:0"])
        for i in range(len(text)):
            host = Host()
            try:
                host.send(*[b for b in (text[:i], text[i:]) if b])
                res = host.result()
                events = host.printer.events
            finally:
                host.close()
            # (that move was read, and did not run)
            check(res[:2] == want and res[3] == 2
                  and res[2] == 2 + bad.startswith(b"G1")
                  and events == ["gcode:command_error"],
                  "%s, split at %d: %s, %s" % (bad, i, res, events))
    # Bytes that are no text and have no end yet are waited for
    host = Host()
    try:
        host.send(b"M104 S1\n\xff\xfe")
        check(host.result()[:2] == (["M104 S1"], ["ok"]),
              "a line without its end")
        host.send(b"\nM104 S2\n")
        ran, answers = host.result()[:2]
        check(ran == ["M104 S2"] and len(answers) == 3
              and answers[0].startswith("!! "), "its end: %s, %s"
              % (ran, answers))
    finally:
        host.close()

# A line that is not complete stays until its end comes
def test_partial_line():
    host = Host()
    try:
        host.send(b"G1 X1\nG1 X2")
        check(host.result() == (["G1 X1"], ["ok"], 1, 1), "half a line")
        host.send(b"3 ;", DEGREE[:1])
        check(host.result() == ([], [], 1, 1), "more of it")
        host.send(DEGREE[1:] + b"\n")
        check(host.result() == (["G1 X23 ;\u00b0"], ["ok"], 2, 2),
              "all of it")
        check(host.io.bytes_read == len(b"G1 X1\nG1 X23 ;\n") + len(DEGREE),
              "%d bytes read" % (host.io.bytes_read,))
    finally:
        host.close()

# What a host has sent after the line that runs (the tool changer asks)
def test_waiting_lines():
    host, waiting = Host(), []
    host.on_run["G1 X1 ; a"] = lambda: (
        waiting.append(host.io.get_waiting_lines()),
        host.send(b"M104 S1\n\nM1"),
        waiting.append(host.io.get_waiting_lines()))
    host.on_run["G1 X3"] = lambda: waiting.append(host.io.get_waiting_lines())
    try:
        host.send(b"G1 X1 ; a\n ; b\nG1 X2\nG1 X3\n")
    finally:
        host.close()
    # (the commandline is what a handler sees of it)
    check(waiting == [["G1 X2", "G1 X3"], ["G1 X2", "G1 X3", "M104 S1", "M1"],
                      ["M104 S1", "M1"]], "what waits: %s" % (waiting,))
    check(host.io.get_waiting_lines() == ["M1"], "after them: %s"
          % (host.io.get_waiting_lines(),))

# What comes in while a command runs (one that waits for a temperature
# lets the input be read): an M112 stops the printer at once, however it is
# spelled and however many lines wait (#503)
def test_busy():
    for m112 in (b"M112\n", b"N7 m112 ; hot " + DEGREE + b"\n",
                 b"M112 ;\xb0\n", b"M112;hot\n", b"N7 M112*45\n",
                 b"  N25 M112\n", b"\t M112 \n", b"N 7 M112\n", b"N7M112\r\n",
                 b" n-1  m112*3\n", b"M112 S1\n"):
        # (what the dispatcher makes of that line)
        host = Host()
        host.send(m112)
        check(host.printer.shutdowns, "%s is no M112" % (m112,))
        host.close()
        for waiting in (0, 18, 19, 20, 21, 200):
            for i in range(1, len(m112)) if not waiting else (1, len(m112)):
                host = Host()
                stops = []
                def wait():
                    for n in range(waiting):
                        host.send(b"M104 S%d\n" % (n,))
                    stops.append(len(host.printer.shutdowns))
                    host.send(*[b for b in (m112[:i], m112[i:]) if b])
                    stops.append(len(host.printer.shutdowns))
                host.on_run["G1 X1"] = wait
                try:
                    host.send(b"G1 X1\nG1 X2\n")
                finally:
                    host.close()
                check(stops == [0, 1], "%s while a command runs and %d lines"
                      " wait, split at %d: %s" % (m112, waiting, i, stops))
    # What is none
    host = Host()
    host.on_run["G1 X1"] = lambda: host.send(
        b"M117 M112\n; M112\nM1120\nM112.1\nG1 X112\nM104 S112\nN112 G1 X3\n"
        b"M11", b"\n")
    host.send(b"G1 X1\n")
    check(not host.printer.shutdowns, "no M112: %s" % (host.printer.shutdowns,))
    host.close()

# Lines beyond those that may wait are read, and are nothing else than that
# before it is their turn: none is lost, none runs twice or out of order.  With
# very many the reading stops until enough of them ran
def test_many_lines():
    limit = klippy_gcode.MAX_LINES_HELD
    for count, held, whole in ((19, limit, False), (20, limit, False),
                               (21, limit, False), (300, limit, False),
                               (300, limit, True), (300, 50, False),
                               (300, 50, True)):
        what = "%d lines, %d may be held, in one read: %s" % (count, held,
                                                              whole)
        klippy_gcode.MAX_LINES_HELD = held
        lines = ["G1 X%d" % (i,) for i in range(count)]
        host = Host()
        left, seen = [(line + "\n").encode() for line in lines], []
        if whole:
            left = [b"".join(left)]
        # (klippy reads only while it wants to)
        def send():
            while left and host.printer.reading:
                host.send(left.pop(0))
        def wait():
            send()
            seen.append((host.io.moves_read, len(host.io.pending_commands),
                         host.printer.reading, not left,
                         len(host.io.get_waiting_lines())))
        host.on_run["M104 S1"] = wait
        host.on_run.update({line: send for line in lines})
        try:
            host.send(b"M104 S1\n")
            ran, answers, moves_read, moves_run = host.result()
            reading = host.printer.reading
        finally:
            host.close()
            klippy_gcode.MAX_LINES_HELD = limit
        check(ran == ["M104 S1"] + lines and answers == ["ok"] * (count + 1)
              and moves_read == moves_run == count and reading,
              "%s: ran %d (%s...), %d answers, moves %d, %d, reading: %s"
              % (what, len(ran), ran[:30], len(answers), moves_read,
                 moves_run, reading))
        waits = min(count, klippy_gcode.MAX_LINES)
        full = count - waits >= held
        # (the moves count once they are read: a host that announces no print
        # is known by them)
        known = count if whole or not full else waits + held
        check(seen == [(known, waits, not full, whole or not full, known)],
              "%s: while the first line runs: %s" % (what, seen))

# The name of a command is the one that its handler is looked up with, however
# the line is spelled and whatever is behind it
def test_command_names():
    host = Host()
    names = ["", " ", ";", "; G1", "G1", "g1x5y6", " G1 X5 ; G2", "N7",
             "N7*41", "N7 G1 X5*12", "n 7 m105", "N7 ; there", "G01 X1",
             "G 1 X1", "M112", "M112 5", "M112(stop)", "M1120", "M112.1", "*",
             "T0", "T 0", "X", "1", "-", "_A", "HOST_PRINT STATE=end",
             "host_print", "N5 RESUME",
             "RESUME_BASE", "SET_PIN PIN=x VALUE=1", "M117 G1", "G1 X1 N5",
             "\u00b2", "G\u00b2", "M104S0T1", "G1;X", "NN", "N", "N N7 G1"]
    try:
        for name in names:
            res = host.gcode.get_command_name(name)
            command = host.gcode._parse_line(name).get_command()
            check(res == command, "'%s': %r, not %r" % (name, res, command))
    finally:
        host.close()

# An M112 is one whatever is behind it, unless that is part of its number
def test_m112():
    for line, stops in ((b"M112", 1), (b"M112(stop)", 1), (b"M112,", 1),
                        (b"m112\xff", 1), (b"N5 M112*36", 1),
                        (b"M112 ; now", 1), (b"M1120", 0), (b"M112.1", 0),
                        (b"; M112", 0), (b"M117 M112", 0)):
        host = Host()
        host.on_run["G1 X1"] = lambda: host.send(line + b"\n")
        try:
            host.send(b"G1 X1\n")
            check((len(host.printer.shutdowns) > 0) == stops,
                  "%s: %s" % (line, host.printer.shutdowns))
        finally:
            host.close()

# A file that klippy reads by itself (its regression tests): it ends with
# its last line, and an error in it stops klippy
def test_file_input():
    def run_file(text):
        rfd, wfd = os.pipe()
        host = Host(debuginput="test.gcode")
        host.io.fd = rfd
        try:
            for i in range(0, len(text), 5):
                os.write(wfd, text[i:i+5])
                host.io._process_data(0.)
            os.close(wfd)
            check(host.printer.reading and not host.answers(),
                  "the file is not read")
            host.io._process_data(0.)
            return host.ran, host.printer.exits
        finally:
            os.close(rfd)
            host.close()
    res = run_file(b"G1 X1 ;" + DEGREE + b"\n;" + DEGREE * 6 + b"\nG1 X2\n")
    check(res == (["G1 X1 ;\u00b0", "G1 X2"], ['exit']),
          "a file: %s" % (res,))
    res = run_file(b"G1 X1 ;\xb0\nG1 X2\xb0\nG1 X3\n")
    res = ([line.split(" ;")[0] for line in res[0]], res[1])
    check(res == (["G1 X1", "G1 X3"], ['error_exit', 'exit']),
          "a file that is no text: %s" % (res,))

# What klippy writes to its log at a shutdown is one line of text for a
# read, whatever the bytes, and scripts/logextract.py makes the same bytes
# of it again
def test_input_log():
    host = Host()
    lines = []
    info, logging.info = logging.info, lines.append
    blocks = b"G1 X1 ;\xc2", b"\xb0\n\xff\n"
    try:
        host.send(*blocks)
        host.io._handle_analyze_shutdown("", {})
    finally:
        logging.info = info
        host.close()
    check(lines == ["Dumping gcode input 2 blocks\n"
                    "Read 0.000000: 'G1 X1 ;\\udcc2'\n"
                    "Read 0.000000: '\\udcb0\\n\\udcff\\n'"]
          and lines[0].isascii(), "the log: %s" % (lines,))
    with tempfile.TemporaryDirectory() as path:
        stream = logextract.GCodeStream(7, os.path.join(path, "klippy.log"))
        for number, line in enumerate(lines[0].split("\n")[1:]):
            check(stream.parse_line(number, line)[0], "not read: %s" % (line,))
        stream.get_lines()
        with open(stream.gcode_filename, "rb") as f:
            data = f.read()
    check(data == b"".join(blocks), "the g-code of the log: %s" % (data,))

def main():
    logging.disable(logging.CRITICAL)
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
