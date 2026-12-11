// Stands in for CMSIS-DSP when parts of the Prusa sources are built for
// a check on the host
#pragma once
#include <cmath>
static inline float arm_sin_f32(float x) { return std::sin(x); }
static inline float arm_cos_f32(float x) { return std::cos(x); }
static inline void arm_sqrt_f32(float x, float *out) { *out = std::sqrt(x); }
static inline void arm_atan2_f32(float y, float x, float *out) {
    *out = std::atan2(y, x);
}
