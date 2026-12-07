#!/usr/bin/env python3
# Check the tool offset sweep analysis against the Prusa firmware sources
#
# Cuts the analysis functions out of contactless_offset.cpp of a
# Prusa-Firmware-Buddy checkout, builds them with prusa_sweep_xcheck.cpp,
# runs the same (synthetic) sweeps through them and through
# klippy/extras/tool_offset_sweep.py and compares the results. Also
# compares the constants of the two.
#
#   prusa_sweep_xcheck.py /path/to/Prusa-Firmware-Buddy [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, math, os, random, re, struct, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy", "extras"))
import tool_offset_sweep as tos

SOURCE = "lib/Marlin/Marlin/src/feature/contactless_offset/contactless_offset.cpp"
PRUSA_INCLUDES = ["src/module/signal_processing/include",
                  "lib/sfl-library/include",
                  "lib/Marlin/Marlin/src/feature/contactless_offset"]
# The parts of the source that are built: (first line, line after the last)
EXTRACTS = [
    (r"^// Margin \(in samples\) added around each chunk",
     r"^static std::expected<TwoSpeedAnalysisResult, const char \*>"
     r" execute_and_analyze_sweep\($"),
    (r"^// Signal preprocessing: median filter",
     r"^static std::expected<TwoSpeedAnalysisResult, const char \*>"
     r" execute_and_analyze_sweep\($"),
]
# The same for the code that decides which sweep to make next
SCAN_EXTRACTS = [
    (r"^static constexpr uint8_t max_retries = ", r"^$"),
    (r"^struct LineMotionConfig \{$", r"^$"),
    (r"^constexpr const char \*sweep_name\(bool along_x\) \{$",
     r"^// RAII guard for the XY scans"),
]
SWEEPS = 80
SCANS = 3000
SCAN_TOLERANCE = 0.0005
# The firmware calculates with 32bit floats, and the motion it compares
# the peaks with is made of 1ms steps
# (in samples: the firmware places the peak between samples with sums
# of 32bit floats. Now and then two samples tie in them - with a signal
# that is flat around its peak the other one may then win, and take the
# peak along.)
PASS_TOLERANCE = 0.35
PASS_TIE_TOLERANCE = 1.25
PASS_TIES = 0.05
CONFIDENCE_TOLERANCE = 0.02
POSITION_TOLERANCE = 0.0005
# (the confidence in a position is one minus ten times the spread of
# its peaks in mm - and a 32bit float does not resolve a few um of
# spread at 10mm)
SPREAD_TOLERANCE = 0.05
DELAY_TOLERANCE = 0.0005
# The motion of the firmware is not quite the one it was asked for (a
# pass is a whole number of milliseconds)
TABLE_TOLERANCE = 0.012
# Where the firmware cuts the samples into passes depends on how its
# floats round, and the peak of a pass a little on where it was cut
SWEEP_PEAK_TOLERANCE = 0.005
SWEEP_POSITION_TOLERANCE = 0.025
# Two sums of the firmware are "the same" if they differ by this (it
# adds the small numbers of the noise to the large ones of the passes,
# and a 32bit float drops most of that)
FLOAT_TIE = 2e-3

def fail(msg):
    raise SystemExit("FAIL " + msg)

def extract(lines, first, last):
    start = [i for i, l in enumerate(lines) if re.match(first, l)]
    if len(start) != 1:
        fail("contactless_offset.cpp: %d lines match %r" % (len(start), first))
    end = [i for i, l in enumerate(lines)
           if i > start[0] and re.match(last, l)]
    if not end:
        fail("contactless_offset.cpp: nothing matches %r" % (last,))
    return lines[start[0]:end[0]]

def build(prusa_dir, workdir):
    with open(os.path.join(prusa_dir, SOURCE)) as f:
        lines = f.read().split('\n')
    with open(os.path.join(workdir, "prusa_sweep_extract.ipp"), "w") as f:
        for first, last in EXTRACTS:
            f.write('\n'.join(extract(lines, first, last)) + '\n')
    exe = os.path.join(workdir, "prusa_sweep_xcheck")
    cmd = ["g++", "-std=c++23", "-O2", "-Wall", "-Wno-unused-function",
           "-Wno-unused-variable",
           "-I" + workdir, "-I" + os.path.join(TEST_DIR, "xcheck_stubs")]
    cmd += ["-I" + os.path.join(prusa_dir, d) for d in PRUSA_INCLUDES]
    cmd += [os.path.join(TEST_DIR, "prusa_sweep_xcheck.cpp"), "-o", exe]
    subprocess.check_call(cmd)
    return exe, lines

def build_scan(lines, workdir):
    with open(os.path.join(workdir, "prusa_scan_extract.ipp"), "w") as f:
        for first, last in SCAN_EXTRACTS:
            f.write('\n'.join(extract(lines, first, last)) + '\n')
    exe = os.path.join(workdir, "prusa_scan_xcheck")
    subprocess.check_call([
        "g++", "-std=c++23", "-O2", "-Wall", "-Wno-unused-function",
        "-Wno-unused-variable", "-Wno-pedantic",
        "-DXCHECK_MAX_OFFSET=%r" % (tos.MAX_NOZZLE_OFFSET,), "-I" + workdir,
        os.path.join(TEST_DIR, "prusa_scan_xcheck.cpp"), "-o", exe])
    return exe

def check_constants(lines, prusa_dir):
    src = '\n'.join(lines)
    with open(os.path.join(prusa_dir, os.path.dirname(SOURCE),
                           "clo_config.cpp")) as f:
        config = f.read()
    def const(name, text=src):
        m = re.search(r"(?<!\w)%s\s*=\s*(-?[0-9.]+)f?\s*[;,]" % (name,), text)
        if m is None:
            fail("constant %s not found" % (name,))
        return float(m.group(1))
    checks = [
        ("preprocess_edge_margin", tos.PREPROCESS_EDGE_MARGIN, src),
        ("min_analysis_samples", tos.MIN_ANALYSIS_SAMPLES, src),
        ("signal_lowpass_cutoff_hz", tos.SIGNAL_LOWPASS_CUTOFF, src),
        ("decimate_factor", tos.COARSE_DECIMATION, src),
        ("search_radius", tos.TRIM_SEARCH_RADIUS, src),
        ("decimation", tos.ROUGH_DECIMATION, src),
        ("max_shift_s", tos.ROUGH_MAX_SHIFT, src),
        ("min_score_fraction", tos.ROUGH_MIN_SCORE_FRACTION, src),
        ("delay_search_step_s", tos.DELAY_SEARCH_STEP, src),
        ("min_velocity_mm_s", tos.MIN_VELOCITY, src),
        ("max_delay_fallback_s", tos.MAX_DELAY, src),
        ("max_spread_mm", tos.MAX_SPREAD, src),
        ("motion_sampling_freq", tos.TABLE_FREQ, src),
    ]
    for name, value, text in checks:
        if const(name, text) != value:
            fail("constant %s: %s here, %s in the firmware"
                 % (name, value, const(name, text)))
    return {'max_retries': const("max_retries"),
            'peak_width_mm': const("peak_width_mm"),
            'high_confidence_threshold': const("high_confidence_threshold"),
            'sensing_speed_slow': const(r"\.sensing_speed_slow", config),
            'sensing_speed_fast': const(r"\.sensing_speed_fast", config),
            'sweep_rest_time': const(r"\.sweep_rest_time", config),
            'symmetry_trim_fraction':
                const(r"\.symmetry_trim_fraction", config),
            'sensing_z': const(r"\.sensing_z", config),
            'safe_z_height': const(r"\.safe_z_height", config),
            'travel_z_height': const(r"\.travel_z_height", config),
            'max_safe_temp': const(r"\.max_safe_temp", config),
            'accel': const("float accel")}

# What a coil may make of a nozzle that passes at a distance
def response(rnd):
    width = rnd.uniform(0.5, 1.6)
    depth = rnd.uniform(2e5, 3e6)
    skew = rnd.uniform(-0.05, 0.05)
    shape = rnd.choice(["gauss", "lorentz", "saturated"])
    def calc(d):
        d = d / width
        if shape == "gauss":
            v = math.exp(-.5 * d * d)
        elif shape == "lorentz":
            v = 1. / (1. + d * d)
        else:
            v = min(0.6, math.exp(-.5 * d * d)) / 0.6
        return -depth * v * (1. + skew * math.tanh(d))
    return calc

def make_sweep(rnd, consts):
    distance = rnd.choice([6., 12., 16.])
    profile = tos.SweepProfile(
        consts['sweep_rest_time'], consts['accel'],
        consts['sensing_speed_slow'], consts['sensing_speed_fast'], distance)
    # (a whole number of microseconds, as the sensor reports it)
    # (3277: what the sensor of the Core One is set to)
    dt = rnd.choice([3277, 3277, 3277, 1639, 1024, 810, 512, 256]) * 1e-6
    kind = rnd.choice(["good"] * 6 + ["edge", "none", "noisy", "late"])
    coil = rnd.uniform(.25, .75) * distance
    noise = rnd.uniform(200., 4000.)
    start_offset = -rnd.uniform(0.02, 0.2)
    delay = rnd.uniform(0.001, 0.05)
    if kind == "edge":
        coil = rnd.choice([rnd.uniform(-1., .1 * distance),
                           rnd.uniform(.9 * distance, distance + 1.)])
    elif kind == "noisy":
        noise = rnd.uniform(2e4, 2e5)
    elif kind == "late":
        start_offset = rnd.uniform(0.1, 0.5)
    calc = response(rnd)
    base = rnd.uniform(2e7, 6e7)
    drift = rnd.uniform(-2000., 2000.)
    count = int((profile.total_time - start_offset + rnd.uniform(0., .1)) / dt)
    raw = []
    for i in range(count):
        t = start_offset + i * dt
        v = base + drift * t + rnd.gauss(0., noise)
        if kind != "none":
            v += calc(profile.calc_position(t - delay) - coil)
        if rnd.random() < 0.002:
            v += rnd.choice([-1., 1.]) * 5e6
        # (what a 32bit float keeps of it)
        raw.append(float(int(v) & ~3))
    return profile, dt, start_offset, raw

def f32(value):
    return struct.unpack('f', struct.pack('f', value))[0]

# The motion as the firmware makes it: a speed for every millisecond,
# in 32bit floats (SweepSpeedProfile::make_source, and the table that
# estimate_position_from_peaks makes of it)
def firmware_table(profile):
    freq = 1000.
    dt = f32(1. / freq)
    accel = f32(profile.accel)
    distance = f32(profile.distance)
    speeds = []
    def rest():
        speeds.extend([0.] * int(f32(f32(profile.rest_time) * freq)))
    def trapezoid(speed, sign):
        speed = f32(speed)
        accel_time = f32(speed / accel)
        accel_dist = f32(f32(f32(f32(.5 * accel) * accel_time) * accel_time))
        cruise_speed = speed
        if f32(2. * accel_dist) >= distance:
            accel_dist = f32(distance / 2.)
            accel_time = f32(math.sqrt(f32(f32(2. * accel_dist) / accel)))
            cruise_speed = f32(accel * accel_time)
        cruise_dist = f32(distance - f32(2. * accel_dist))
        cruise_time = f32(cruise_dist / cruise_speed) if cruise_speed else 0.
        accel_samples = int(f32(accel_time * freq))
        cruise_samples = int(f32(cruise_time * freq))
        step = f32(accel * dt)
        v = 0.
        for i in range(accel_samples):
            speeds.append(sign * v)
            v = f32(v + step)
        speeds.extend([sign * cruise_speed] * cruise_samples)
        v = cruise_speed
        for i in range(accel_samples):
            speeds.append(sign * v)
            v = f32(v - step)
    rest()
    for speed in (profile.speed1, profile.speed2):
        trapezoid(speed, 1.)
        rest()
        trapezoid(speed, -1.)
        rest()
    table = []
    pos = 0.
    for v in speeds:
        pos = f32(pos + f32(v * dt))
        table.append(pos)
    return table

# The sweeps of a measurement, with made up results: do the firmware
# and tool_offset_sweep.py ask for the same sweeps and end the same?
def check_scans(lines, workdir, rnd):
    firmware = Firmware(build_scan(lines, workdir))
    counts = {'found': 0, 'not found': 0, 'hunted': 0, 'moved': 0,
              'off limits': 0}
    for num in range(SCANS):
        sweep_sizes = (rnd.choice([4., 6., 8.]), rnd.choice([8., 12.]))
        axis_min = (rnd.choice([-1., 0.]), rnd.choice([-34.5, -4.]))
        axis_max = (rnd.choice([262., 261., 260., 258.5]),
                    rnd.choice([206.5, 20., 14.]))
        bed_edge = rnd.choice([250., 250., 252., 253.5])
        coil = (rnd.uniform(255., 259.5), rnd.uniform(1., 12.))
        seed = (rnd.uniform(-1., 1.), rnd.uniform(-1., 1.))
        # What the sweeps "find": (position, confidence) or None
        kind = rnd.random()
        script = []
        for i in range(tos.MAX_SCANS + 2):
            r = rnd.random()
            if r < (0.05, 0.25, 0.1)[int(kind * 3)]:
                script.append(None)
                continue
            if r < (0.25, 0.5, 0.85)[int(kind * 3)]:
                confidence = rnd.choice([0., round(rnd.uniform(0., 0.899), 3)])
            else:
                confidence = rnd.choice([0.9, round(rnd.uniform(0.901, 1.), 3)])
            script.append((round(rnd.uniform(0., 12.), 4), confidence))
        made = []
        todo = list(script)
        def sweep(along_x, center, cross_pos, half_width):
            made.append(("x" if along_x else "y", center, cross_pos,
                         half_width))
            outcome = todo.pop(0)
            if outcome is None:
                raise tos.SweepError("failed")
            return outcome
        scan, delta = tos.plan_scan(sweep, coil, sweep_sizes, axis_min,
                                    axis_max, bed_edge, seed)
        try:
            x, y = scan.run()
            result = (x - delta[0], y - delta[1])
        except tos.ScanError:
            result = None
        words = firmware.request("scan %s %d %s" % (
            ' '.join(["%r" % (v,) for v in (
                axis_min[0], axis_max[0], axis_min[1], axis_max[1], bed_edge,
                coil[0], coil[1], sweep_sizes[0], sweep_sizes[1], seed[0],
                seed[1])]), len(script),
            ' '.join(["f" if o is None else "%r:%r" % o for o in script])))
        where = "scan %d" % (num,)
        theirs = [w.split(':') for w in words if ':' in w]
        theirs = [(w[0],) + tuple([float(v) for v in w[1:]]) for w in theirs]
        if (len(theirs) != len(made)
            or [1 for a, b in zip(theirs, made) if a[0] != b[0]
                or max([abs(p - q) for p, q in zip(a[1:], b[1:])])
                > SCAN_TOLERANCE]):
            fail("%s: sweeps %s here, %s in the firmware"
                 % (where, made, theirs))
        end = words[len(theirs):]
        if result is None:
            if end != ["fail"]:
                fail("%s: nothing found here, the firmware: %s"
                     % (where, end))
            counts['not found'] += 1
        else:
            if (len(end) != 3 or end[0] != "ok"
                or abs(float(end[1]) - result[0]) > SCAN_TOLERANCE
                or abs(float(end[2]) - result[1]) > SCAN_TOLERANCE):
                fail("%s: %s here, the firmware: %s" % (where, result, end))
            counts['found'] += 1
        counts['hunted'] += scan.hunt_count > 0 or len(
            [1 for a, b in zip(made, made[1:]) if a[0] == b[0] == "y"]) > 1
        counts['moved'] += delta[0] != 0. or delta[1] != 0.
        counts['off limits'] += scan.scans < len(made) or not made or (
            made[0][0] != "x")
    firmware.close()
    return counts

class Firmware:
    def __init__(self, exe):
        self.proc = subprocess.Popen(
            [exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            universal_newlines=True)
    def request(self, line, samples=None):
        if samples is not None:
            line += " %d\n%s" % (len(samples),
                                 ' '.join(["%d" % (v,) for v in samples]))
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        return self.proc.stdout.readline().split()
    def close(self):
        self.proc.stdin.close()
        if self.proc.wait():
            fail("the firmware code failed")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prusa_dir")
    parser.add_argument("--workdir")
    parser.add_argument("--seed", type=int, default=20261207)
    args = parser.parse_args()
    workdir = args.workdir or tempfile.mkdtemp(prefix="sweep_xcheck.")
    exe, lines = build(args.prusa_dir, workdir)
    consts = check_constants(lines, args.prusa_dir)
    for name, value in (("max_retries", tos.MAX_RETRIES),
                        ("high_confidence_threshold", tos.HIGH_CONFIDENCE),
                        ("peak_width_mm", tos.BED_EDGE_CLEARANCE)):
        if consts[name] != value:
            fail("constant %s: %s here, %s in the firmware"
                 % (name, value, consts[name]))
    print("ok   constants of the sweep analysis")
    rnd = random.Random(args.seed)
    counts = check_scans(lines, workdir, rnd)
    print("ok   %d measurements with made up sweeps: the same sweeps and the"
          " same end as in the firmware (%s)" % (SCANS, ", ".join(
              ["%d %s" % (v, k) for k, v in sorted(counts.items())])))
    firmware = Firmware(exe)
    trim = consts['symmetry_trim_fraction']
    high = consts['high_confidence_threshold']
    found = found_both = found_firmware_only = found_here_only = passes = 0
    worst = [0., 0., 0.]
    ties = 0
    for num in range(SWEEPS):
        profile, dt, start_offset, raw = make_sweep(rnd, consts)
        where = "sweep %d (%d samples, dt %.6f)" % (num, len(raw), dt)
        motion = "%r %r %r %r %r" % (
            profile.rest_time, profile.accel, profile.speed1, profile.speed2,
            profile.distance)
        # Where the passes are: the firmware has to take a shift that
        # is (one of) the best here too
        theirs = firmware.request("rough %s %r" % (motion, dt), raw)[0]
        scores, k_search, min_score = tos.calc_alignment_scores(
            raw, dt, profile)
        shift = tos.find_rough_time_alignment(raw, dt, profile)
        if theirs != "none":
            k = int(theirs) // tos.ROUGH_DECIMATION
            score = scores[k + k_search]
            if (int(theirs) % tos.ROUGH_DECIMATION
                or score < max(scores) * (1. - FLOAT_TIE)
                or score < min_score * (1. - FLOAT_TIE)):
                fail("%s: the firmware finds the passes at %s, that scores"
                     " %.6g of %.6g here" % (where, theirs, score,
                                             max(scores)))
        elif shift is not None:
            # The firmware gives up if its best shift is at an end of
            # the range - and it may take any of the best ones
            limit = max(scores) * (1. - FLOAT_TIE)
            if (scores[1] < limit and scores[-2] < limit
                and max(scores) > min_score * (1. + FLOAT_TIE)):
                fail("%s: the firmware does not find the passes, they are at"
                     " %d here" % (where, shift))
        # The whole sweep
        res = tos.analyze_sweep(raw, dt, profile, start_offset, trim)
        theirs = [float(v) for v in firmware.request(
            "sweep %s %r %r %d %d" % (
                motion, trim, dt, 5000000, 5000000 + int(start_offset * 1e6)),
            raw)]
        if len(theirs) != 11:
            fail("%s: the firmware code gave %r" % (where, theirs))
        position, confidence, delay = theirs[8:]
        if confidence > high and res['confidence'] > high:
            found_both += 1
            for i, (peak_time, peak_confidence) in enumerate(res['peaks']):
                if abs(peak_time - theirs[2 * i]) > SWEEP_PEAK_TOLERANCE:
                    fail("%s: peak %d at %.6f here, %.6f in the firmware"
                         % (where, i, peak_time, theirs[2 * i]))
            if (abs(res['position'] - position) > SWEEP_POSITION_TOLERANCE
                or abs(res['delay'] - delay) > SWEEP_PEAK_TOLERANCE):
                fail("%s: position %.4f delay %.5f here, %.4f %.5f in the"
                     " firmware" % (where, res['position'], res['delay'],
                                    position, delay))
            worst[0] = max(worst[0], abs(res['position'] - position))
        elif confidence > high:
            found_firmware_only += 1
        if res['confidence'] <= high:
            continue
        if confidence <= high:
            found_here_only += 1
        found += 1
        # The passes one by one, as this code cuts them, and the
        # position that their peaks give
        peaks = []
        for chunk_start, chunk_end in tos.find_passes(raw, dt, profile,
                                                      start_offset):
            chunk_size = chunk_end - chunk_start
            theirs = [float(v) for v in firmware.request(
                "pass %r %r %d %d" % (trim, dt, chunk_start, chunk_size),
                raw)]
            peak = tos.detect_symmetry_peak(raw, chunk_start, chunk_size, dt,
                                            trim)
            peaks.append(peak)
            # A peak at the end of what is searched is no peak
            signal = tos.preprocess_signal(raw, chunk_start, chunk_size, dt)
            max_lag = min(len(signal) // 2, int(tos.MAX_LAG_TIME / dt))
            best_lag = tos.find_approx_symmetry_lag(
                signal, tos.calc_derivative(signal), max_lag)[1]
            if abs(best_lag) >= max_lag - 1:
                continue
            passes += 1
            diff = abs(peak[0] - theirs[0]) / dt
            if (diff > PASS_TIE_TOLERANCE
                or abs(peak[1] - theirs[1]) > CONFIDENCE_TOLERANCE):
                fail("%s, pass at %d+%d: peak %.6f/%.3f here,"
                     " %.6f/%.3f in the firmware"
                     % (where, chunk_start, chunk_size, peak[0], peak[1],
                        theirs[0], theirs[1]))
            if diff > PASS_TOLERANCE:
                ties += 1
                continue
            worst[2] = max(worst[2], diff)
        if peaks != res['peaks']:
            fail("%s: the passes do not give the peaks of the sweep" % (where,))
        theirs = [float(v) for v in firmware.request(
            "estimate %s %s" % (motion, ' '.join(["%r" % (p[0],)
                                                 for p in peaks])))]
        mine = tos.estimate_position_from_peaks(peaks, profile,
                                                firmware_table(profile))
        if (abs(mine[0] - theirs[0]) > POSITION_TOLERANCE
            or abs(mine[1] - theirs[1]) > SPREAD_TOLERANCE
            or abs(mine[2] - theirs[2]) > DELAY_TOLERANCE):
            fail("%s: position %.4f, confidence %.3f, delay %.5f here,"
                 " %.4f, %.3f, %.5f in the firmware"
                 % ((where,) + mine + tuple(theirs)))
        worst[1] = max(worst[1], abs(mine[0] - theirs[0]))
        # ... and with the motion as klippy would report it
        if abs(res['position'] - theirs[0]) > TABLE_TOLERANCE:
            fail("%s: position %.4f with the exact motion, %.4f in the"
                 " firmware" % (where, res['position'], theirs[0]))
    firmware.close()
    if found_both < SWEEPS // 3:
        fail("only %d sweeps of %d found the coil" % (found_both, SWEEPS))
    # (a sweep near the limit may go either way, but taking the middle
    # of the best shifts should find the coil more often)
    if found_firmware_only > found_here_only + 3:
        fail("%d sweeps found the coil in the firmware only, %d here only"
             % (found_firmware_only, found_here_only))
    if ties > PASS_TIES * passes:
        fail("%d passes of %d have their peak elsewhere in the firmware"
             % (ties, passes))
    print("ok   %d sweeps: the firmware finds the passes where this code"
          " would" % (SWEEPS,))
    print("ok   %d passes (within %.2f samples, %d ties) and %d positions"
          " (within %.2fum) as the firmware calculates them"
          % (passes, worst[2], ties, found, worst[1] * 1000.))
    print("ok   %d whole sweeps as in the firmware (within %.1fum; %d found"
          " the coil here only, %d there only)"
          % (found_both, worst[0] * 1000., found_here_only,
             found_firmware_only))

if __name__ == '__main__':
    main()
