# Find a nozzle in the signal of an inductive tool offset sensor
#
# The nozzle is swept over the coil of the sensor four times: forth and
# back at one speed, forth and back at another. The signal of a pass is
# (roughly) symmetric around the place where the nozzle is over the
# coil, so every pass gives the time of one "peak". The delay of the
# sensor is not known, but it moves the peaks of the two speeds by
# different distances - the position at which the four peaks agree is
# the position of the coil, and the delay comes with it.
#
# This is the analysis of Prusa's firmware (contactless_offset.cpp of
# Prusa-Firmware-Buddy), with the same steps and the same constants.
#
# Copyright (C) 2026  hyiger
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math, operator

# Samples added around a pass that keep the edges of the filters out
PREPROCESS_EDGE_MARGIN = 10
MIN_ANALYSIS_SAMPLES = 100
SIGNAL_LOWPASS_CUTOFF = 50.
COARSE_DECIMATION = 8
TRIM_SEARCH_RADIUS = 5
MAX_LAG_TIME = 0.5
ROUGH_DECIMATION = 4
ROUGH_MAX_SHIFT = 0.5
ROUGH_MIN_SCORE_FRACTION = 0.5
ROUGH_PLATEAU = 0.001
DELAY_SEARCH_STEP = 0.0001
MIN_VELOCITY = 1.
MAX_DELAY = 0.5
MAX_SPREAD = 0.1
TABLE_FREQ = 1000.

class SweepError(Exception):
    pass


######################################################################
# Filters
######################################################################

# A median of five that hands the first five samples through
class MedianFilter5:
    def __init__(self):
        self.buf = [0.] * 5
        self.pos = self.count = 0
    def filter(self, value):
        self.buf[self.pos] = value
        self.pos = (self.pos + 1) % 5
        if self.count < 5:
            self.count += 1
            return value
        return sorted(self.buf)[2]

def median_filter(values):
    filt = MedianFilter5()
    return [filt.filter(v) for v in values]

# Zero mean and unit variance; returns (mean, standard deviation)
def normalize(buf, epsilon=1e-10):
    n = len(buf)
    if not n:
        return 0., 0.
    mean = math.fsum(buf) / n
    std_dev = math.sqrt(math.fsum([(v - mean)**2 for v in buf]) / n)
    if std_dev < epsilon:
        return mean, std_dev
    buf[:] = [(v - mean) / std_dev for v in buf]
    return mean, std_dev

def linear_detrend(buf):
    n = len(buf)
    if n < 2:
        return
    sx = n * (n - 1) / 2.
    sxx = (n - 1) * n * (2 * n - 1) / 6.
    sy = math.fsum(buf)
    sxy = math.fsum([i * v for i, v in enumerate(buf)])
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-10:
        return
    slope = (n * sxy - sx * sy) / denom
    intercept = (sy - slope * sx) / n
    buf[:] = [v - (intercept + slope * i) for i, v in enumerate(buf)]

def butterworth_lowpass(cutoff, sample_rate):
    c = math.tan(math.pi * cutoff / sample_rate)
    c2 = c * c
    a0 = 1. + math.sqrt(2.) * c + c2
    return (c2 / a0, 2. * c2 / a0, c2 / a0,
            2. * (c2 - 1.) / a0, (1. - math.sqrt(2.) * c + c2) / a0)

def biquad(buf, coeffs):
    b0, b1, b2, a1, a2 = coeffs
    state1 = state2 = 0.
    out = []
    for v in buf:
        res = b0 * v + state1
        state1 = b1 * v - a1 * res + state2
        state2 = b2 * v - a2 * res
        out.append(res)
    return out

# Filter forth and back; the ends are extended (mirrored through the
# end points) so that the filter has settled when it gets to the data
def zero_phase_lowpass(buf, sample_rate, cutoff):
    n = len(buf)
    if n < 2:
        return
    coeffs = butterworth_lowpass(cutoff, sample_rate)
    tau_samples = int(sample_rate / (2. * math.pi * cutoff))
    pad = min(10 * tau_samples, n - 1)
    first, last = buf[0], buf[-1]
    padded = ([2. * first - buf[i] for i in range(pad, 0, -1)] + buf
              + [2. * last - buf[n - 1 - i] for i in range(1, pad + 1)])
    padded = biquad(padded, coeffs)
    padded.reverse()
    padded = biquad(padded, coeffs)
    padded.reverse()
    buf[:] = padded[pad:pad + n]

def decimate_average(buf, factor):
    return [math.fsum(buf[i * factor:(i + 1) * factor]) / factor
            for i in range(len(buf) // factor)]

# The correlation of a signal with its mirror image, shifted by lag
def symmetry_correlation(buf, lag):
    n = len(buf)
    lo = max(0, -lag)
    hi = min(n - 1, n - 1 - lag)
    if hi < lo:
        return 0.
    j_hi = n - 1 - lag - lo
    j_lo = n - 1 - lag - hi
    mirrored = buf[j_lo:j_hi + 1]
    mirrored.reverse()
    return sum(map(operator.mul, buf[lo:hi + 1], mirrored))

def parabolic_peak_offset(y0, y1, y2):
    denom = y0 - 2. * y1 + y2
    if denom > -1e-10:
        return 0.
    return (y0 - y2) / (2. * denom)


######################################################################
# The motion
######################################################################

def calc_pass_time(speed, accel, distance):
    if speed <= 0. or accel <= 0. or distance <= 0.:
        return 0.
    accel_t = speed / accel
    accel_d = .5 * accel * accel_t**2
    if 2. * accel_d >= distance:
        return 2. * math.sqrt(distance / accel)
    return 2. * accel_t + (distance - 2. * accel_d) / speed

# rest, forth, rest, back, rest, forth (faster), rest, back, rest
class SweepProfile:
    def __init__(self, rest_time, accel, speed1, speed2, distance):
        self.rest_time = rest_time
        self.accel = accel
        self.speed1 = speed1
        self.speed2 = speed2
        self.distance = distance
        self.pass_time1 = calc_pass_time(speed1, accel, distance)
        self.pass_time2 = calc_pass_time(speed2, accel, distance)
        self.total_time = (5. * rest_time + 2. * self.pass_time1
                           + 2. * self.pass_time2)
    def get_pass_starts(self):
        r, pt1, pt2 = self.rest_time, self.pass_time1, self.pass_time2
        return [r, 2. * r + pt1, 3. * r + 2. * pt1, 4. * r + 2. * pt1 + pt2]
    def get_pass_times(self):
        return [self.pass_time1, self.pass_time1,
                self.pass_time2, self.pass_time2]
    def get_expected_peak_times(self):
        return [start + .5 * pass_time for start, pass_time
                in zip(self.get_pass_starts(), self.get_pass_times())]
    def calc_position(self, time):
        pos = 0.
        for i, (start, pass_time) in enumerate(zip(self.get_pass_starts(),
                                                   self.get_pass_times())):
            t = time - start
            if t <= 0.:
                break
            speed = self.speed2 if i >= 2 else self.speed1
            d = self._calc_pass_distance(min(t, pass_time), speed, pass_time)
            pos += -d if i & 1 else d
        return pos
    def _calc_pass_distance(self, t, speed, pass_time):
        accel_t = speed / self.accel
        if 2. * (.5 * self.accel * accel_t**2) >= self.distance:
            accel_t = .5 * pass_time
        cruise_v = self.accel * accel_t
        cruise_t = pass_time - 2. * accel_t
        if t < accel_t:
            return .5 * self.accel * t**2
        d = .5 * self.accel * accel_t**2
        if t < accel_t + cruise_t:
            return d + cruise_v * (t - accel_t)
        d += cruise_v * cruise_t
        t -= accel_t + cruise_t
        return d + cruise_v * t - .5 * self.accel * t**2
    # The position (distance from the start of the sweep) every 1/freq
    def make_position_table(self, freq=TABLE_FREQ):
        count = int(self.total_time * freq)
        return [self.calc_position((i + 1) / freq) for i in range(count)]


######################################################################
# The peak of a pass
######################################################################

# Clean up the signal of a pass; None if there is no signal in it
def preprocess_signal(raw, chunk_start, chunk_size, dt):
    margin_before = min(PREPROCESS_EDGE_MARGIN, chunk_start)
    margin_after = min(PREPROCESS_EDGE_MARGIN,
                       len(raw) - (chunk_start + chunk_size))
    ext = raw[chunk_start - margin_before
              :chunk_start + chunk_size + margin_after]
    # A median filter delays; averaged with one run backwards it does not
    fwd = median_filter(ext)
    bwd = median_filter(ext[::-1])
    bwd.reverse()
    signal = [(f + b) * .5 for f, b in zip(fwd, bwd)]
    mean, std_dev = normalize(signal)
    if std_dev < 1e-10:
        return None
    zero_phase_lowpass(signal, 1. / dt, SIGNAL_LOWPASS_CUTOFF)
    linear_detrend(signal)
    return signal[margin_before:len(signal) - margin_after]

def calc_derivative(signal):
    deriv = [b - a for a, b in zip(signal, signal[1:])]
    normalize(deriv)
    return deriv

# The value of a symmetric signal correlates with its mirror image, its
# derivative with the negative of it
class SymmetryScore:
    def __init__(self, value, deriv):
        self.value = value
        self.deriv = deriv
        self.cache = {}
    def get(self, lag):
        res = self.cache.get(lag)
        if res is None:
            res = self.cache[lag] = (symmetry_correlation(self.value, lag),
                                     -symmetry_correlation(self.deriv, lag))
        return res
    # The lag with the best score, both parts scaled to their maximum
    def find_best_lag(self, lag_min, lag_max):
        lags = range(lag_min, lag_max + 1)
        max_val = max([abs(self.get(lag)[0]) for lag in lags])
        max_der = max([abs(self.get(lag)[1]) for lag in lags])
        inv_val = 1. / max_val if max_val > 1e-10 else 0.
        inv_der = 1. / max_der if max_der > 1e-10 else 0.
        best_lag, best = lag_min, -float('inf')
        for lag in lags:
            cv, cd = self.get(lag)
            combined = cv * inv_val + cd * inv_der
            if combined > best:
                best_lag, best = lag, combined
        return best_lag, best
    def refine_lag(self, best_lag, max_lag):
        if best_lag - 1 < -max_lag or best_lag + 1 > max_lag:
            return float(best_lag)
        lags = (best_lag - 1, best_lag, best_lag + 1)
        max_val = max([abs(self.get(lag)[0]) for lag in lags])
        max_der = max([abs(self.get(lag)[1]) for lag in lags])
        inv_val = 1. / max_val if max_val > 1e-10 else 0.
        inv_der = 1. / max_der if max_der > 1e-10 else 0.
        y0, y1, y2 = [self.get(lag)[0] * inv_val + self.get(lag)[1] * inv_der
                      for lag in lags]
        return best_lag + parabolic_peak_offset(y0, y1, y2)

def find_approx_symmetry_lag(signal, deriv, max_lag):
    coarse = SymmetryScore(decimate_average(signal, COARSE_DECIMATION),
                           decimate_average(deriv, COARSE_DECIMATION))
    max_lag_ds = max_lag // COARSE_DECIMATION
    coarse_best, coarse_score = coarse.find_best_lag(-max_lag_ds, max_lag_ds)
    fine_center = coarse_best * COARSE_DECIMATION
    fine_radius = 2 * COARSE_DECIMATION
    fine_min = max(fine_center - fine_radius, -max_lag)
    fine_max = min(fine_center + fine_radius, max_lag)
    score = SymmetryScore(signal, deriv)
    best_lag, best = score.find_best_lag(fine_min, fine_max)
    return score, best_lag, best

# Look again at the middle of the pass only - tails that are flat or
# saturated pull the peak. Returns (lag, score) for the whole signal.
def refine_with_trimmed_window(signal, deriv, pass1_lag, dt, trim_fraction):
    if not (0. < trim_fraction < 1.):
        return None
    n = len(signal)
    axis = (n - 1. - pass1_lag) * .5
    n_kept = int(n * trim_fraction + .5)
    if n_kept < 4:
        n_kept = min(n, 4)
    n_kept = min(n_kept, n)
    start = int(axis - (n_kept - 1) * .5 + .5)
    start = max(0, start)
    if start + n_kept > n:
        start = n - n_kept
    trimmed = signal[start:start + n_kept]
    d_end = min(start + n_kept, len(deriv))
    trimmed_deriv = deriv[min(start, d_end):d_end]
    if n_kept < 4 or len(trimmed_deriv) < 4:
        return None
    max_lag = min(n_kept // 2, int(MAX_LAG_TIME / dt))
    score = SymmetryScore(trimmed, trimmed_deriv)
    best_lag, best = score.find_best_lag(max(-TRIM_SEARCH_RADIUS, -max_lag),
                                         min(TRIM_SEARCH_RADIUS, max_lag))
    refined = score.refine_lag(best_lag, max_lag)
    return (n - 2 * start - n_kept) + refined, best

# Returns (time of the peak, confidence 0..1)
def detect_symmetry_peak(raw, chunk_start, chunk_size, dt, trim_fraction):
    start_time = chunk_start * dt
    if chunk_size < 10:
        return start_time + (chunk_size // 2) * dt, 0.
    signal = preprocess_signal(raw, chunk_start, chunk_size, dt)
    if signal is None:
        return start_time + (chunk_size // 2) * dt, 0.
    deriv = calc_derivative(signal)
    n = len(signal)
    max_lag = min(n // 2, int(MAX_LAG_TIME / dt))
    score, best_lag, best = find_approx_symmetry_lag(signal, deriv, max_lag)
    refined_lag = score.refine_lag(best_lag, max_lag)
    trimmed = refine_with_trimmed_window(signal, deriv, best_lag, dt,
                                         trim_fraction)
    if trimmed is not None:
        refined_lag, best = trimmed
    center = max(0., min(n - 1., (n - 1 - refined_lag) / 2.))
    return start_time + center * dt, max(0., min(1., best / 2.))


######################################################################
# The four passes
######################################################################

def seconds_to_samples(seconds, dt):
    return int(seconds / dt + .5)

# How much of the signal is in the four passes if the motion started
# k (decimated) samples into it? Returns the scores for k from
# -k_search to k_search, k_search, and the score that a shift needs.
def calc_alignment_scores(raw, dt, profile):
    dec = ROUGH_DECIMATION
    dt_dec = dt * dec
    n_dec = len(raw) // dec
    energy = decimate_average(median_filter(raw), dec)
    linear_detrend(energy)
    energy = [v * v for v in energy]
    sums = [0.]
    for v in energy:
        sums.append(sums[-1] + v)
    centers = [seconds_to_samples(t, dt_dec)
               for t in profile.get_expected_peak_times()]
    hw1 = max(1, seconds_to_samples(profile.pass_time1 / 2., dt_dec))
    hw2 = max(1, seconds_to_samples(profile.pass_time2 / 2., dt_dec))
    half_widths = [hw1, hw1, hw2, hw2]
    k_search = seconds_to_samples(ROUGH_MAX_SHIFT, dt_dec)
    scores = []
    for k in range(-k_search, k_search + 1):
        s = 0.
        for center, hw in zip(centers, half_widths):
            j0 = max(0, center + k - hw)
            j1 = min(n_dec, center + k + hw)
            if j1 > j0:
                s += sums[j1] - sums[j0]
        scores.append(s)
    # Needed: half way from "evenly spread" to "all of it in the passes"
    taps_total = 4. * (hw1 + hw2)
    baseline = math.fsum(energy) * (taps_total / n_dec)
    max_score = n_dec / taps_total
    min_score = baseline * (1. + ROUGH_MIN_SCORE_FRACTION * (max_score - 1.))
    if baseline <= 1e-10:
        min_score = float('inf')
    return scores, k_search, min_score

# Where are the passes in the samples? Shift the pattern of the motion
# to where most of the signal is. Returns the shift in samples, or None.
def find_rough_time_alignment(raw, dt, profile):
    scores, k_search, min_score = calc_alignment_scores(raw, dt, profile)
    s_best = max(scores)
    # Every shift that has the passes in their windows scores the same,
    # but for the noise (the firmware takes whichever of them the
    # rounding of its floats favors): take the middle one
    first = last = scores.index(s_best)
    limit = s_best - ROUGH_PLATEAU * abs(s_best)
    while first > 0 and scores[first - 1] >= limit:
        first -= 1
    while last < len(scores) - 1 and scores[last + 1] >= limit:
        last += 1
    k_best = (first + last) // 2 - k_search
    # At the end of the range: the real place is likely outside of it
    if abs(k_best) >= k_search - 1 or s_best < min_score:
        return None
    return k_best * ROUGH_DECIMATION

# Returns the (first sample, end) of the four passes. start_offset is
# the time of the first sample relative to the start of the motion (it
# is used when the signal does not tell where the passes are).
def find_passes(raw, dt, profile, start_offset):
    n = len(raw)
    margin = PREPROCESS_EDGE_MARGIN
    rough_offset = find_rough_time_alignment(raw, dt, profile)
    if rough_offset is not None:
        peaks = [int(t / dt) + rough_offset
                 for t in profile.get_expected_peak_times()]
        # (as C: the division truncates, a negative index is very large)
        bounds = [int((a + b) / 2.) for a, b in zip(peaks, peaks[1:])]
        bounds = [min(b, n) if b >= 0 else n for b in bounds]
        starts = [min(margin, n)] + bounds
        ends = bounds + [n - margin if n > margin else n]
        return list(zip(starts, ends))
    starts, ends = [], []
    for start, pass_time in zip(profile.get_pass_starts(),
                                profile.get_pass_times()):
        start_s = start - start_offset
        end_s = start + pass_time - start_offset
        starts.append(min(int(start_s / dt) if start_s > 0. else 0, n))
        ends.append(min(int(end_s / dt) if end_s > 0. else 0, n))
    starts[0] = max(starts[0], margin)
    if ends[3] > margin:
        ends[3] = min(ends[3], n - margin)
    return list(zip(starts, ends))

# Returns [(peak time, confidence)] of the four passes
def detect_four_peaks(raw, dt, profile, start_offset, trim_fraction):
    n = len(raw)
    res = []
    for chunk_start, chunk_end in find_passes(raw, dt, profile, start_offset):
        chunk_size = max(0, chunk_end - chunk_start)
        if not chunk_size or chunk_start >= n:
            res.append((chunk_start * dt + chunk_size * dt / 2., 0.))
            continue
        res.append(detect_symmetry_peak(raw, chunk_start, chunk_size, dt,
                                        trim_fraction))
    return res


######################################################################
# The position
######################################################################

# Find the delay at which the peaks are closest to one position.
# Returns (position, delay, variance of the positions).
def estimate_position(peak_times, weights, table, freq, total_time,
                      max_delay):
    tau_lower = max(-max_delay, max(peak_times) - total_time)
    tau_upper = min(max_delay, min(peak_times))
    if tau_upper <= tau_lower:
        tau_lower, tau_upper = -max_delay, max_delay
    table_size = len(table)
    if table_size < 2:
        return 0., 0., float('inf')
    best = (0., 0., float('inf'))
    for step in range(int(tau_lower / DELAY_SEARCH_STEP),
                      int(tau_upper / DELAY_SEARCH_STEP) + 1):
        tau = step * DELAY_SEARCH_STEP
        sum_w = sum_wpos = sum_wpos_sq = 0.
        for peak_time, w in zip(peak_times, weights):
            aligned = peak_time - tau
            if aligned < 0. or aligned > total_time:
                break
            fidx = aligned * freq
            idx = min(int(fidx), table_size - 2)
            diff = table[idx + 1] - table[idx]
            # A peak in a rest tells nothing about the position
            if abs(diff) * freq < MIN_VELOCITY:
                break
            pos = table[idx] + (fidx - idx) * diff
            sum_w += w
            sum_wpos += w * pos
            sum_wpos_sq += w * pos * pos
        else:
            if sum_w > 0.:
                mean_pos = sum_wpos / sum_w
                variance = sum_wpos_sq / sum_w - mean_pos**2
                if variance < best[2]:
                    best = (mean_pos, tau, variance)
    return best

# Returns (position along the sweep, confidence 0..1, delay)
def estimate_position_from_peaks(peaks, profile, table, freq=TABLE_FREQ):
    peak_times = [p[0] for p in peaks]
    max_delay = max(MAX_DELAY, profile.total_time * .1)
    # The slow passes resolve the position better
    w_slow = 1. / profile.speed1 if profile.speed1 > 0. else 1.
    w_fast = 1. / profile.speed2 if profile.speed2 > 0. else 1.
    position, delay, variance = estimate_position(
        peak_times, [w_slow, w_slow, w_fast, w_fast], table, freq,
        profile.total_time, max_delay)
    spread = math.sqrt(max(0., variance / 4.))
    confidence = max(0., 1. - spread / MAX_SPREAD)
    return position, confidence, delay

# The whole analysis of one sweep. raw: the samples of the sensor, dt:
# their period, table: the position along the sweep every 1/freq from
# the start of the motion (default: the ideal one of the profile).
def analyze_sweep(raw, dt, profile, start_offset=0., trim_fraction=.5,
                  table=None, freq=TABLE_FREQ):
    if len(raw) < MIN_ANALYSIS_SAMPLES:
        raise SweepError("Insufficient samples for analysis")
    if dt <= 0.:
        raise SweepError("Invalid sampling frequency")
    peaks = detect_four_peaks(raw, dt, profile, start_offset, trim_fraction)
    if table is None:
        table = profile.make_position_table(freq)
    position, confidence, delay = estimate_position_from_peaks(
        peaks, profile, table, freq)
    return {'position': position, 'confidence': confidence, 'delay': delay,
            'peaks': peaks}


######################################################################
# Which sweeps to make
######################################################################

HIGH_CONFIDENCE = 0.9
MAX_RETRIES = 3
MAX_SCANS = 14
HUNT_STEPS = 10

SCAN_X, SCAN_Y, SCAN_X_KNOWN_Y, SCAN_Y_KNOWN_X, SCAN_DONE = range(5)
SWEEP_FAILED, SWEEP_WEAK, SWEEP_GOOD = range(3)

class ScanError(Exception):
    pass

# Find the nozzle in both axes: a sweep along X, then one along Y
# through the place that the first one found, and so on until both
# agree. This is the state machine of Prusa's firmware (the single coil
# variant of contactless_offset.cpp).
#
# sweep_func(along_x, center, cross_pos, half_width) sweeps from center
# - half_width to center + half_width with the other axis at cross_pos.
# It returns (position along the sweep, confidence) and may raise a
# SweepError. Positions are those of the tool head, and the result is
# how far the nozzle is from where the tool head is (scan_center is
# where the head would have the nozzle over the coil if that was zero).
class OffsetScan:
    def __init__(self, sweep_func, scan_center, sweep_sizes, limits,
                 seed=(0., 0.)):
        self.sweep_func = sweep_func
        self.scan_center = scan_center
        self.sweep_sizes = sweep_sizes
        self.limits = limits
        # Where the other axis goes during a sweep
        self.cross_offset = list(seed)
        self.results = [(0., 0.), (0., 0.)]
        self.retry_count = self.hunt_count = 0
        self.scans = 0
        self.last_error = None
    def _scan(self, axis):
        center = self.scan_center[axis]
        half_width = self.sweep_sizes[axis] / 2.
        cross_pos = self.scan_center[1 - axis] - self.cross_offset[1 - axis]
        low, high = self.limits[axis]
        self.results[axis] = (0., 0.)
        if center - half_width < low or center + half_width > high:
            # (the hunt along the other axis may bring it back)
            return SWEEP_WEAK
        self.scans += 1
        try:
            position, confidence = self.sweep_func(
                axis == 0, center, cross_pos, half_width)
        except SweepError as e:
            self.last_error = str(e)
            return SWEEP_FAILED
        offset = half_width - position
        self.results[axis] = (offset, confidence)
        if confidence < HIGH_CONFIDENCE:
            return SWEEP_WEAK
        self.cross_offset[axis] = offset
        return SWEEP_GOOD
    def _proceed(self, state):
        self.retry_count = self.hunt_count = 0
        return state
    def _retry(self, state):
        self.retry_count += 1
        if self.retry_count > MAX_RETRIES:
            return SCAN_DONE
        return state
    def _hunt(self, state):
        # Nothing along Y: the sweep is probably not over the coil.
        # Step through the range of X.
        if self.hunt_count > HUNT_STEPS:
            return SCAN_DONE
        sweep_x = self.sweep_sizes[0]
        self.cross_offset[0] = (self.hunt_count * (sweep_x / HUNT_STEPS)
                                - sweep_x / 2.)
        self.hunt_count += 1
        return state
    def _next_state(self, state, event):
        if state == SCAN_X:
            if event == SWEEP_FAILED:
                return self._retry(state)
            if event == SWEEP_WEAK:
                # Y has the longer sweep and the better chance
                return self._proceed(SCAN_Y)
            return self._proceed(SCAN_Y_KNOWN_X)
        if state == SCAN_Y:
            if event == SWEEP_FAILED:
                return self._retry(state)
            if event == SWEEP_WEAK:
                return self._hunt(state)
            return self._proceed(SCAN_X_KNOWN_Y)
        if event == SWEEP_GOOD:
            return self._proceed(SCAN_DONE)
        return self._retry(state)
    # Returns the offset (x, y) or raises a ScanError
    def run(self):
        state = SCAN_X
        for i in range(MAX_SCANS):
            if state == SCAN_DONE:
                break
            axis = 0 if state in (SCAN_X, SCAN_X_KNOWN_Y) else 1
            state = self._next_state(state, self._scan(axis))
        else:
            raise ScanError("too many sweeps")
        (x, x_confidence), (y, y_confidence) = self.results
        if x_confidence > HIGH_CONFIDENCE and y_confidence > HIGH_CONFIDENCE:
            return x, y
        raise ScanError("no clear signal")

# The nozzle may be this far from where it is thought to be when the
# coil is looked for (as X/Y_MIN/MAX_OFFSET of the firmware)
MAX_NOZZLE_OFFSET = 1.
# The nozzle stays this far off the bed during a sweep along X
BED_EDGE_CLEARANCE = 0.6

# Where to sweep for a coil at coil_position: an OffsetScan and what to
# subtract from its result. Sweeps that would reach the end of an axis
# are moved, and the result with them. seed is where the nozzle is
# expected to be (relative to the tool head).
def plan_scan(sweep_func, coil_position, sweep_sizes, axis_min, axis_max,
              bed_edge_x, seed=(0., 0.)):
    center, limits = [], []
    for axis in range(2):
        half = sweep_sizes[axis] / 2.
        low = axis_min[axis] + half + MAX_NOZZLE_OFFSET
        high = axis_max[axis] - half - MAX_NOZZLE_OFFSET
        # (as std::clamp)
        center.append(low if coil_position[axis] < low
                      else min(high, coil_position[axis]))
        limits.append((axis_min[axis], axis_max[axis]))
    limits[0] = (bed_edge_x + BED_EDGE_CLEARANCE, axis_max[0])
    delta = [c - p for c, p in zip(center, coil_position)]
    seed = [max(-MAX_NOZZLE_OFFSET, min(MAX_NOZZLE_OFFSET, s)) + d
            for s, d in zip(seed, delta)]
    return OffsetScan(sweep_func, center, sweep_sizes, limits, seed), delta
