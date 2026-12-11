// Run the sweep sequencing of the tool offset measurement of a
// Prusa-Firmware-Buddy checkout
//
// prusa_sweep_xcheck.py cuts the state machine that decides which sweep
// to make next (single coil variant) out of contactless_offset.cpp for
// this file to include. The sweeps themselves are scripted. Requests on
// stdin, one line of results on stdout for each:
//
//   scan <x min> <x max> <y min> <y max> <bed size x> <coil x> <coil y>
//        <sweep x> <sweep y> <seed x> <seed y> <count>
//        <count outcomes: "f" (the sweep failed) or
//         "<position along the sweep>:<confidence>">
//     -> the sweeps that were made ("x|y:<center>:<cross>:<half width>")
//        and then "ok <x> <y>" or "fail"
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <algorithm>
#include <cmath>
#include <concepts>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <expected>
#include <optional>
#include <ratio>
#include <string>
#include <vector>

#define log_info(...) ((void)0)
#define log_error(...) ((void)0)
#define log_warning(...) ((void)0)
#define HAS_INDX() 1
#define HAS_INDX_HEAD() 0
#define TOOL_OFFSET_SENSOR_GEOMETRY_IS_SINGLE_COIL() 1
#define debug_report_scan_start(name) ((void)0)
#define debug_report_scan_result(name, confidence, offset) ((void)0)

// The machine (constants of the configuration in the firmware)
static float X_MIN_POS, X_MAX_POS, Y_MIN_POS, Y_MAX_POS, X_BED_SIZE;
static constexpr float X_MAX_OFFSET = XCHECK_MAX_OFFSET;
static constexpr float Y_MAX_OFFSET = XCHECK_MAX_OFFSET;

// As Marlin's: both "{ .x = 1, .y = 2 }" and "{ { { 1, 2 } } }" work
struct xy_pos_t {
    union {
        struct {
            float x, y;
        };
        float pos[2];
    };
};
static xy_pos_t operator+(const xy_pos_t &a, const xy_pos_t &b) {
    return xy_pos_t { .x = a.x + b.x, .y = a.y + b.y };
}
static xy_pos_t operator-(const xy_pos_t &a, const xy_pos_t &b) {
    return xy_pos_t { .x = a.x - b.x, .y = a.y - b.y };
}
struct xyz_pos_t {
    float x, y, z;
};

namespace tool_offset {
enum class FailureReason { sensor_failure, not_measured };
struct CoilAxis {
    xyz_pos_t position;
    float sensing_distance;
};
struct ProbingConfig {
    CoilAxis coil_x, coil_y;
    float sensing_speed_slow, sensing_speed_fast, sweep_rest_time;
    float symmetry_trim_fraction;
};
struct Sensor {
    enum class Error { NONE, OTHER };
    Error get_last_error() const { return Error::NONE; }
};
struct ToolOffset {
    float x, y, z;
};
} // namespace tool_offset

struct PositionEstimate {
    float position_mm;
};
struct TwoSpeedAnalysisResult {
    PositionEstimate estimate_all;
    float confidence;
};

struct LineMotionConfig;
static std::expected<TwoSpeedAnalysisResult, const char *> execute_and_analyze_sweep(
    const LineMotionConfig &config, tool_offset::Sensor &sensor, const char *label);

#include "prusa_scan_extract.ipp"

// The scripted sweeps
static std::vector<std::string> outcomes;
static size_t next_outcome;

static std::expected<TwoSpeedAnalysisResult, const char *> execute_and_analyze_sweep(
    const LineMotionConfig &config, tool_offset::Sensor &, const char *) {
    bool along_x = config.start.y == config.end.y;
    float center = along_x ? (config.start.x + config.end.x) / 2
                           : (config.start.y + config.end.y) / 2;
    float half = along_x ? (config.end.x - config.start.x) / 2
                         : (config.end.y - config.start.y) / 2;
    printf("%c:%.5f:%.5f:%.5f ", along_x ? 'x' : 'y', center,
        along_x ? config.start.y : config.start.x, half);
    if (next_outcome >= outcomes.size()) {
        return std::unexpected("script ended");
    }
    const std::string &outcome = outcomes[next_outcome++];
    if (outcome == "f") {
        return std::unexpected("failed");
    }
    TwoSpeedAnalysisResult res {};
    if (sscanf(outcome.c_str(), "%f:%f", &res.estimate_all.position_mm,
            &res.confidence)
        != 2) {
        exit(2);
    }
    return res;
}

int main() {
    char cmd[16];
    while (scanf("%15s", cmd) == 1) {
        if (strcmp(cmd, "scan")) {
            return 2;
        }
        float coil_x, coil_y, sweep_x, sweep_y, seed_x, seed_y;
        unsigned count;
        if (scanf("%f %f %f %f %f %f %f %f %f %f %f %u", &X_MIN_POS,
                &X_MAX_POS, &Y_MIN_POS, &Y_MAX_POS, &X_BED_SIZE, &coil_x,
                &coil_y, &sweep_x, &sweep_y, &seed_x, &seed_y, &count)
            != 12) {
            return 2;
        }
        outcomes.clear();
        next_outcome = 0;
        for (unsigned i = 0; i < count; i++) {
            char text[64];
            if (scanf("%63s", text) != 1) {
                return 2;
            }
            outcomes.push_back(text);
        }
        tool_offset::ProbingConfig config {};
        config.coil_x = { { coil_x, coil_y, 0 }, sweep_x };
        config.coil_y = { { coil_x, coil_y, 0 }, sweep_y };
        tool_offset::Sensor sensor;
        const auto res = measure_xy_via_fsm(config, sensor,
            tool_offset::ToolOffset { seed_x, seed_y, 0 });
        if (res.has_value()) {
            printf("ok %.5f %.5f\n", res->x, res->y);
        } else {
            printf("fail\n");
        }
        fflush(stdout);
    }
    return 0;
}
