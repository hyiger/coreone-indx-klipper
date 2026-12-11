// Run the hotend temperature model of a Prusa-Firmware-Buddy checkout
//
// Reads one step per line from stdin and writes what Prusa's code makes
// of it, for prusa_model_xcheck.py to compare with what
// klippy/extras/indx_hotend_model.py makes of the same steps.
//
//   reset
//   step <dt> <energy_uJ> <temp_raw> <temp> <temp_rate> <board_temp>
//        <feedrate> <fan_pwm> <chamber_temp> <heat_capacity>
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <cstdint>
#include <cstdio>
#include <cstring>

#include <feature/indx_hotend_temp_model/indx_hotend_temp_compensation.hpp>
#include <feature/indx_hotend_temp_model/indx_hotend_thermal_model.hpp>

int main() {
    indx_hotend_temp_compensation::HotendTempCompensator compensator;
    indx::HotendThermalModel model;
    char line[256];
    while (fgets(line, sizeof(line), stdin)) {
        if (!strncmp(line, "reset", 5)) {
            compensator.reset_state();
            model.reset_state();
            continue;
        }
        float dt, temp_raw, temp, temp_rate, board, feedrate, chamber;
        float heat_capacity;
        unsigned energy, fan_pwm;
        if (sscanf(line, "step %f %u %f %f %f %f %f %u %f %f", &dt, &energy,
                &temp_raw, &temp, &temp_rate, &board, &feedrate, &fan_pwm,
                &chamber, &heat_capacity)
            != 10) {
            fprintf(stderr, "bad line: %s", line);
            return 1;
        }
        const indx::FilamentParameters filament {
            .linear_heat_capacity_J_C_m = heat_capacity,
        };
        const float compensation = compensator.step({
            .dt_s = dt,
            .chamber_temperature_c = chamber,
            .extruder_feedrate_mm_s = feedrate,
            .hotend_temp_readout_c = temp_raw,
            .hotend_temp_readout_dt_c_s = temp_rate,
            .print_fan_pwm = uint8_t(fan_pwm),
            .filament = filament,
        });
        // (the same reference temperature as in hotend_temp_model.cpp)
        const float ref_temp = temp_raw * 0.5f + temp * 0.5f;
        const bool updated = model.step({
            .dt_s = dt,
            .hotend_energy_consumed_uJ = uint32_t(energy),
            .nozzle_temp_C = ref_temp,
            .board_temp_C = board,
            .extruder_feedrate_mm_s = feedrate,
            .print_fan_pwm = uint8_t(fan_pwm),
            .chamber_temp_C = chamber,
            .filament = filament,
        });
        printf("%.6f %d %.6f\n", double(compensation), int(updated),
            double(model.modelled_nozzle_temp_C()));
    }
    return 0;
}
