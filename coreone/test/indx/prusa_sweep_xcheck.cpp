// Run the tool offset sweep analysis of a Prusa-Firmware-Buddy checkout
//
// prusa_sweep_xcheck.py cuts the analysis functions out of
// contactless_offset.cpp (they are static, and the file around them
// needs all of Marlin) for this file to include. Requests on stdin,
// one line of results on stdout for each:
//
//   sweep <rest> <accel> <speed1> <speed2> <distance> <trim fraction>
//         <sample period> <motion start us> <first sample us> <count>
//   <count sample values>
//     -> time and confidence of the four peaks, position, confidence,
//        delay
//   rough <rest> <accel> <speed1> <speed2> <distance> <sample period>
//         <count>
//   <count sample values>
//     -> where the passes are: the shift in samples, or "none"
//   pass <trim fraction> <sample period> <first sample of the pass>
//        <samples in the pass> <count>
//   <count sample values>
//     -> time and confidence of the peak of the pass
//   estimate <rest> <accel> <speed1> <speed2> <distance> <4 peak times>
//     -> position, confidence, delay
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <expected>
#include <limits>
#include <optional>
#include <ratio>
#include <tuple>

#include <sfl/segmented_vector.hpp>
#include <signal_processing/analysis.hpp>
#include <signal_processing/filters.hpp>
#include <signal_processing/generators.hpp>
#include <signal_processing/pipeline.hpp>

#define TOOL_OFFSET_DEBUG() 0
#define log_info(...) ((void)0)
#define log_error(...) ((void)0)
#define log_warning(...) ((void)0)
static inline uint32_t ticks_us() { return 0; }
struct xy_pos_t {
    float x, y;
};

#include "prusa_sweep_extract.ipp"

static bool read_samples(RawSamples &raw, unsigned count, uint32_t first_us,
    float period) {
    for (unsigned i = 0; i < count; i++) {
        float value;
        if (scanf("%f", &value) != 1) {
            return false;
        }
        raw.push_back({ uint32_t(first_us + i * double(period) * 1e6), value });
    }
    return true;
}

int main() {
    char request[16];
    while (scanf("%15s", request) == 1) {
        RawSamples raw;
        if (!strcmp(request, "pass")) {
            float trim, period;
            unsigned chunk_start, chunk_size, count;
            if (scanf("%f %f %u %u %u", &trim, &period, &chunk_start,
                    &chunk_size, &count)
                    != 5
                || !read_samples(raw, count, 0, period)) {
                return 1;
            }
            const auto peak = detect_symmetry_peak(raw, chunk_start,
                chunk_size, float(chunk_start) * period, period, trim,
                "xcheck", 1);
            printf("%.7f %.6f\n", double(peak.peak_time_s),
                double(peak.confidence));
            fflush(stdout);
            continue;
        }
        if (!strcmp(request, "rough")) {
            float rest, accel, speed1, speed2, distance, period;
            unsigned count;
            if (scanf("%f %f %f %f %f %f %u", &rest, &accel, &speed1, &speed2,
                    &distance, &period, &count)
                    != 7
                || !read_samples(raw, count, 0, period)) {
                return 1;
            }
            const SweepSpeedProfile profile { rest, accel, speed1, speed2,
                distance };
            const auto shift = find_rough_time_alignment(raw, period, profile,
                "xcheck");
            if (shift.has_value()) {
                printf("%d\n", *shift);
            } else {
                printf("none\n");
            }
            fflush(stdout);
            continue;
        }
        if (!strcmp(request, "estimate")) {
            float rest, accel, speed1, speed2, distance, t[4];
            if (scanf("%f %f %f %f %f %f %f %f %f", &rest, &accel, &speed1,
                    &speed2, &distance, &t[0], &t[1], &t[2], &t[3])
                != 9) {
                return 1;
            }
            const SweepSpeedProfile profile { rest, accel, speed1, speed2,
                distance };
            const FourPassPeaks peaks { { t[0], 1.f, 2.f }, { t[1], 1.f, 2.f },
                { t[2], 1.f, 2.f }, { t[3], 1.f, 2.f } };
            const auto res = estimate_position_from_peaks(peaks, profile,
                1000.0f);
            printf("%.6f %.6f %.6f\n", double(res.estimate_all.position_mm),
                double(res.confidence),
                double(res.estimate_all.time_offset_s));
            fflush(stdout);
            continue;
        }
        float rest, accel, speed1, speed2, distance, trim, period;
        unsigned motion_start_us, first_us, count;
        if (strcmp(request, "sweep")
            || scanf("%f %f %f %f %f %f %f %u %u %u", &rest, &accel, &speed1,
                   &speed2, &distance, &trim, &period, &motion_start_us,
                   &first_us, &count)
                != 10
            || !read_samples(raw, count, first_us, period)) {
            return 1;
        }
        const SweepSpeedProfile profile { rest, accel, speed1, speed2,
            distance };
        const auto peaks = analyze_twospeed_sweep(raw, 1.0f / period, profile,
            motion_start_us, trim, "xcheck");
        if (!peaks.has_value()) {
            printf("error %s\n", peaks.error());
            fflush(stdout);
            continue;
        }
        const auto res = estimate_position_from_peaks(*peaks, profile, 1000.0f);
        for (const auto &p : { peaks->pass1, peaks->pass2, peaks->pass3,
                 peaks->pass4 }) {
            printf("%.7f %.6f ", double(p.peak_time_s), double(p.confidence));
        }
        printf("%.6f %.6f %.6f\n", double(res.estimate_all.position_mm),
            double(res.confidence), double(res.estimate_all.time_offset_s));
        fflush(stdout);
    }
    return 0;
}
