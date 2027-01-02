#!/bin/bash
# Run the tests of the INDX head support. None of them needs a printer.
#
#   run_tests.sh [--sim] [--suites NAME,...] [--emu]
#                [--prusa /path/to/Prusa-Firmware-Buddy]
#
#   (always)   unit tests of src/indx_proto.c, of the hotend model, of
#              the tool mapping and spool joins, of the heater
#              self-test and of the answers to aux requests
#   --prusa    check the protocol code, the hotend model, the spool
#              joins, the tool offset measurement, the numbers of each
#              printer model (docks, waste bin, sensor, travel, motors,
#              chamber, input shaper) and the Cyphal code
#              against the Prusa firmware sources. The last one needs
#              "nnvg" (pip install nunavut; NNVG names it if it is not in
#              the PATH) and is skipped without it.
#   --suites   as --sim, but only the named suites of it (a list with
#              commas: head, extension, toolchanger, homing, tool_offset,
#              touch, stock_sensor, bed, filament, auto_retract, print,
#              filament_sensor, macro_filament, macros, macro_cancel,
#              calibration), so that they can run side by side on several
#              machines. Each takes 2 to 40 minutes.
#   --sim      test the screen (status screen and menu), build a
#              Linux-process micro-controller and run klippy and that
#              micro-controller against a simulated head, against a
#              simulated extension board on stock firmware, and then
#              against a simulated machine (tool changer, precise
#              homing, tool offset calibration, Z homing and bed
#              leveling, purging and wiping with filament, a print
#              with two tools, the filament sensors, the tool offset
#              sensor behind the stock extension board). Needs the python
#              modules of klippy (see scripts/klippy-requirements.txt)
#              and numpy; PYTHON selects the interpreter.
#   --emu      build the firmware of the two boards and run it in a CPU
#              emulator, against models of the STM32 peripherals that
#              the bus drivers of the port use (USART with DMA and the
#              RS-485 transceiver, FDCAN, USB). Needs arm-none-eabi-gcc
#              and the python modules "unicorn" and "pyelftools"; skipped
#              (with a note) without them. With --prusa the models are
#              checked as well: drivers from the Prusa firmware sources
#              that work on the real boards run in the same emulator.
set -e

TEST_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$TEST_DIR/../../.." && pwd)"
PYTHON="${PYTHON:-python3}"
RUN_SIM=0
RUN_EMU=0
PRUSA_DIR=""
SUITES=""
while [ $# -gt 0 ]; do
    case "$1" in
        --sim) RUN_SIM=1 ;;
        --suites) RUN_SIM=1; SUITES="$2"; shift ;;
        --emu) RUN_EMU=1 ;;
        --prusa) PRUSA_DIR="$2"; shift ;;
        *) echo "usage: $0 [--sim] [--suites NAME,...] [--emu] [--prusa DIR]" >&2
           exit 1 ;;
    esac
    shift
done
# The suites of --sim, in the order in which they run
ALL_SUITES="head extension toolchanger homing tool_offset touch stock_sensor"
ALL_SUITES="$ALL_SUITES bed filament auto_retract print filament_sensor"
ALL_SUITES="$ALL_SUITES macro_filament macros macro_cancel calibration"
for NAME in $(echo "$SUITES" | tr ',' ' '); do
    case " $ALL_SUITES " in
        *" $NAME "*) ;;
        *) echo "no suite '$NAME' (there are: $ALL_SUITES)" >&2; exit 1 ;;
    esac
done
# Is this suite to run?  (all of them without --suites)
want() {
    [ -z "$SUITES" ] && return 0
    case ",$SUITES," in *",$1,"*) return 0 ;; esac
    return 1
}

WORK_DIR="$(mktemp -d -t indx_test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "=== hotend model unit test"
"$PYTHON" "$TEST_DIR/hotend_model_test.py"

echo "=== HX71x channel unit test"
"$PYTHON" "$TEST_DIR/hx71x_channel_test.py"

echo "=== tool mapping unit test"
"$PYTHON" "$TEST_DIR/tool_mapping_test.py"
echo "=== which filament each tool has, unit test"
"$PYTHON" "$TEST_DIR/filament_spool_test.py"
echo "=== the spools that a load on the printer's screen can choose, unit test"
"$PYTHON" "$TEST_DIR/filament_stock_test.py"

echo "=== TCA6408A pins unit test"
"$PYTHON" "$TEST_DIR/tca6408a_pins_test.py"

echo "=== pressure advance estimator unit test"
"$PYTHON" "$TEST_DIR/pa_estimator_test.py"

echo "=== every command in every state of the printer unit test"
"$PYTHON" "$TEST_DIR/command_gate_test.py"

echo "=== every command at every question and pause, by what moves, unit test"
"$PYTHON" "$TEST_DIR/waiting_states_test.py"

echo "=== what goes across the bed from inside the nozzle cleaner unit test"
"$PYTHON" "$TEST_DIR/cleaner_exit_test.py"

echo "=== what ends with its print: mapping, joins, runout, unit test"
"$PYTHON" "$TEST_DIR/print_bound_test.py"

echo "=== whether a hand may be at a tool, asked in one place, unit test"
"$PYTHON" "$TEST_DIR/hands_on_test.py"

echo "=== a head that was left in a dock unit test"
"$PYTHON" "$TEST_DIR/head_in_dock_test.py"

echo "=== tool commands unit test"
"$PYTHON" "$TEST_DIR/tool_commands_test.py"
"$PYTHON" "$TEST_DIR/g29_phase_test.py"
"$PYTHON" "$TEST_DIR/purge_current_cancel_test.py"

echo "=== printer model unit test"
"$PYTHON" "$TEST_DIR/indx_model_test.py"

echo "=== nozzles unit test"
"$PYTHON" "$TEST_DIR/nozzles_test.py"

echo "=== bed mesh pause unit test"
"$PYTHON" "$TEST_DIR/bed_mesh_pause_test.py"

echo "=== heater self-test unit test"
"$PYTHON" "$TEST_DIR/heater_selftest_test.py"

echo "=== self-test unit tests"
"$PYTHON" "$TEST_DIR/selftest_test.py"
"$PYTHON" "$TEST_DIR/selftest_macros_test.py"
"$PYTHON" "$TEST_DIR/setup_macros_test.py"
"$PYTHON" "$TEST_DIR/setup_parts_test.py"
"$PYTHON" "$REPO_DIR/coreone/simulator/test_simulator.py"

echo "=== checker model unit test"
"$PYTHON" "$TEST_DIR/checker_model_test.py"

echo "=== auto retract heat wait unit test"
"$PYTHON" "$TEST_DIR/auto_retract_heat_test.py"
"$PYTHON" "$TEST_DIR/auto_retract_gcode_test.py"
"$PYTHON" "$TEST_DIR/extruded_count_test.py"
"$PYTHON" "$TEST_DIR/sd_error_cancel_test.py"
"$PYTHON" "$TEST_DIR/file_version_test.py"
echo "=== saved variables can be loaded again, unit test"
"$PYTHON" "$TEST_DIR/save_variables_test.py"
"$PYTHON" "$TEST_DIR/bad_values_test.py"

echo "=== the g-code of a host in reads that end anywhere, unit test"
"$PYTHON" "$TEST_DIR/gcode_input_test.py"

echo "=== release files privacy check unit test"
"$PYTHON" "$TEST_DIR/privacy_check_test.py"
echo "=== nothing of a printer or a home network in the repository"
"$PYTHON" "$REPO_DIR/coreone/image/privacy-check.py" --repo "$REPO_DIR"

echo "=== SWD image check unit test"
"$PYTHON" "$TEST_DIR/swd_image_check_test.py"
echo "=== the images that the tools for a .bbf take, unit test"
"$PYTHON" "$TEST_DIR/bbf_tools_test.py"
echo "=== files are written whole or not at all, unit test"
"$PYTHON" "$TEST_DIR/tool_files_test.py"

echo "=== printer models of the simulated machine unit test"
"$PYTHON" "$TEST_DIR/machine_sim_model_test.py"
echo "=== a blob on a nozzle of the simulated machine, unit test"
"$PYTHON" "$TEST_DIR/machine_sim_blob_test.py"
echo "=== reads of a log that rotates, unit test"
"$PYTHON" "$TEST_DIR/read_log_test.py"

echo "=== safe start of a home unit test"
"$PYTHON" "$TEST_DIR/safe_start_test.py"
"$PYTHON" "$TEST_DIR/home_shaper_test.py"
"$PYTHON" "$TEST_DIR/home_calibration_test.py"
"$PYTHON" "$TEST_DIR/touch_rest_test.py"
"$PYTHON" "$TEST_DIR/probe_rest_test.py"

echo "=== failed home unit test"
"$PYTHON" "$TEST_DIR/homing_override_test.py"

echo "=== lost micro-controller unit test"
"$PYTHON" "$TEST_DIR/lost_mcu_test.py"

echo "=== chamber protection unit test"
"$PYTHON" "$TEST_DIR/chamber_protection_test.py"
"$PYTHON" "$TEST_DIR/bed_wait_test.py"
"$PYTHON" "$TEST_DIR/wait_end_test.py"
"$PYTHON" "$TEST_DIR/heat_cancel_test.py"
"$PYTHON" "$TEST_DIR/sdcard_thread_test.py"
"$PYTHON" "$TEST_DIR/stuck_filament_test.py"
echo "=== the buzzer unit test"
"$PYTHON" "$TEST_DIR/beeper_test.py"
echo "=== what a touchscreen sets and moves by hand, unit test"
"$PYTHON" "$TEST_DIR/live_z_test.py"
"$PYTHON" "$TEST_DIR/screen_feed_test.py"
"$PYTHON" "$TEST_DIR/print_check_test.py"

echo "=== soft abort of a wait unit test"
"$PYTHON" "$TEST_DIR/abort_wait_test.py"
"$PYTHON" "$TEST_DIR/soft_abort_test.py"

echo "=== refused pressure advance pattern unit test"
"$PYTHON" "$TEST_DIR/pa_refused_test.py"

echo "=== the pause for a full waste bin unit test"
"$PYTHON" "$TEST_DIR/waste_bin_pause_test.py"

echo "=== the fans of a print unit test"
"$PYTHON" "$TEST_DIR/fan_watch_test.py"

echo "=== the script of a runout unit test"
"$PYTHON" "$TEST_DIR/runout_gcode_test.py"

echo "=== M600 in a host's print, and old buttons of its prompts unit test"
"$PYTHON" "$TEST_DIR/print_change_test.py"

echo "=== a tool change of a print that failed is tried again, unit test"
"$PYTHON" "$TEST_DIR/change_retry_test.py"

echo "=== a pause and a stop of a print that a host sends, unit test"
"$PYTHON" "$TEST_DIR/host_lines_test.py"
"$PYTHON" "$TEST_DIR/host_moves_test.py"

echo "=== a canceled object, and what the printer does by itself, unit test"
"$PYTHON" "$TEST_DIR/exclude_object_test.py"

echo "=== delayed g-code unit test"
"$PYTHON" "$TEST_DIR/delayed_gcode_test.py"

echo "=== old buttons of the calibration unit test"
"$PYTHON" "$TEST_DIR/calibration_buttons_test.py"

echo "=== the files that each macro file needs before it"
"$PYTHON" "$TEST_DIR/macro_deps_test.py"

echo "=== delayed print beside a host's print unit test"
"$PYTHON" "$TEST_DIR/print_after_host_test.py"

echo "=== the print job of the tool changer unit test"
"$PYTHON" "$TEST_DIR/print_job_test.py"
"$PYTHON" "$TEST_DIR/new_print_test.py"
"$PYTHON" "$TEST_DIR/print_state_rules_test.py"
echo "=== the waits of the simulator suites unit test"
"$PYTHON" "$TEST_DIR/print_wait_test.py"

echo "=== old buttons of loads, cold pulls and the cleanup of a cancel"
"$PYTHON" "$TEST_DIR/maintenance_buttons_test.py"

echo "=== numbers that no command can mean unit test"
"$PYTHON" "$TEST_DIR/number_params_test.py"

echo "=== loads, unloads and changes of a soft filament (TPU) unit test"
"$PYTHON" "$TEST_DIR/soft_filament_test.py"

echo "=== waste bin count unit test"
"$PYTHON" "$TEST_DIR/wastebin_macros_test.py"

echo "=== chamber filtration unit test"
"$PYTHON" "$TEST_DIR/chamber_filtration_test.py"

echo "=== tool offset Z probing line unit test"
"$PYTHON" "$TEST_DIR/tool_offset_line_test.py"

echo "=== tool offset end position unit test"
"$PYTHON" "$TEST_DIR/tool_offset_park_test.py"

echo "=== a sweep of the tool offset sensor without samples unit test"
"$PYTHON" "$TEST_DIR/tool_offset_capture_test.py"

echo "=== printer configuration test"
"$PYTHON" "$TEST_DIR/printer_config_test.py"

echo "=== mesh of the slicer's start g-code"
"$PYTHON" "$TEST_DIR/start_mesh_test.py"
echo "=== a file for another filament than its tool has, unit test"
"$PYTHON" "$TEST_DIR/start_filament_test.py"
echo "=== a print whose material isn't for the build sheet, unit test"
"$PYTHON" "$TEST_DIR/sheet_check_test.py"
echo "=== slicer profile unit test"
"$PYTHON" "$TEST_DIR/make_profile_test.py"
echo "=== ready-made slicer file unit test"
"$PYTHON" "$TEST_DIR/make_bundle_test.py"

echo "=== aux answer unit test"
"$PYTHON" "$TEST_DIR/aux_answer_test.py"
echo "=== the nozzle's target without klippy's main thread, unit test"
"$PYTHON" "$TEST_DIR/main_stall_test.py"

echo "=== telemetry collector unit test"
if [ -n "$PRUSA_DIR" ]; then
    "$PYTHON" "$TEST_DIR/telemetry_test.py" --prusa "$PRUSA_DIR"
else
    "$PYTHON" "$TEST_DIR/telemetry_test.py"
fi

echo "=== indx_proto unit test"
gcc -Wall -Werror -g -fsanitize=address,undefined -I"$REPO_DIR/src" \
    "$TEST_DIR/indx_proto_test.c" "$REPO_DIR/src/indx_proto.c" \
    -o "$WORK_DIR/indx_proto_test"
"$WORK_DIR/indx_proto_test"

if [ -n "$PRUSA_DIR" ]; then
    echo "=== check against the Prusa firmware sources"
    mkdir "$WORK_DIR/xcheck"
    "$PYTHON" "$TEST_DIR/prusa_xcheck.py" "$PRUSA_DIR" \
        --workdir "$WORK_DIR/xcheck"
    "$PYTHON" "$TEST_DIR/prusa_model_xcheck.py" "$PRUSA_DIR" \
        --workdir "$WORK_DIR/xcheck"
    "$PYTHON" "$TEST_DIR/prusa_sweep_xcheck.py" "$PRUSA_DIR" \
        --workdir "$WORK_DIR/xcheck"
    "$PYTHON" "$TEST_DIR/prusa_join_xcheck.py" "$PRUSA_DIR" \
        --workdir "$WORK_DIR/xcheck"
    "$PYTHON" "$TEST_DIR/prusa_machine_xcheck.py" "$PRUSA_DIR" \
        --workdir "$WORK_DIR/xcheck"
    NNVG="${NNVG:-nnvg}"
    if command -v "$NNVG" > /dev/null; then
        mkdir "$WORK_DIR/cyphal"
        "$PYTHON" "$TEST_DIR/prusa_cyphal_xcheck.py" "$PRUSA_DIR" \
            --workdir "$WORK_DIR/cyphal" --nnvg "$NNVG"
    else
        echo "SKIPPED prusa_cyphal_xcheck.py: no $NNVG (pip install nunavut)"
    fi
fi

if [ "$RUN_SIM" = 1 ]; then
    if want head; then
        echo "=== screen test"
        "$PYTHON" "$TEST_DIR/screen_ui_test.py"
        "$PYTHON" "$TEST_DIR/stock_menu_test.py"
        "$PYTHON" "$TEST_DIR/prompt_fit_test.py"
    fi

    echo "=== simulated micro-controller"
    SIM_DIR="$WORK_DIR/sim"
    mkdir "$SIM_DIR"
    cat > "$SIM_DIR/.config" <<CFG
CONFIG_LOW_LEVEL_OPTIONS=y
CONFIG_MACH_LINUX=y
CONFIG_WANT_INDX_HEAD=y
CONFIG_WANT_CANFD_PORT=y
CFG
    make -C "$REPO_DIR" KCONFIG_CONFIG="$SIM_DIR/.config" \
        OUT="$SIM_DIR/out/" olddefconfig > /dev/null
    make -C "$REPO_DIR" KCONFIG_CONFIG="$SIM_DIR/.config" \
        OUT="$SIM_DIR/out/" -j"$(nproc)" > "$SIM_DIR/build.log" 2>&1 \
        || { tail -n 30 "$SIM_DIR/build.log"; exit 1; }
    # ... and what stands in for the motors and the frame of the machine
    gcc -Wall -Werror -O2 -shared -fPIC "$TEST_DIR/gpio_sim.c" \
        -o "$SIM_DIR/gpio_sim.so" -ldl
    if want head; then
        echo "=== simulated head"
        # klippy's batch mode (no micro-controller, as in its regression tests)
        sed -e "s|@MCU_SERIAL@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            "$TEST_DIR/sim.cfg" > "$SIM_DIR/batch.cfg"
        printf '%s\n' "SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=200" \
            "M106 S128" "INDX_HEAD_STATUS" "INDX_HEAD_QUERY_NOZZLE" \
            "INDX_HEAD_CLEAR_FAULTS" "SET_INDX_HEAD_LED MODE=solid RED=1" \
            "SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=0" "M107" \
            > "$SIM_DIR/batch.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch.cfg" \
            -i "$SIM_DIR/batch.gcode" -o "$SIM_DIR/batch.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch.log" \
            || { tail -n 30 "$SIM_DIR/batch.log"; exit 1; }
        sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            "$TEST_DIR/sim_toolchanger.cfg" > "$SIM_DIR/batch_tc.cfg"
        printf '%s\n' "dock0_position: 2.3, -29.2" "dock1_position: 37, -28.5" \
            >> "$SIM_DIR/batch_tc.cfg"
        printf '%s\n' "G28" "M104 T0 S200" "T0" "G1 X100 Y100 Z5 F6000" \
            "G1 E-1 F1800" "T1" "M109 S210" "INDX_TOOLCHANGER_STATUS" \
            "SET_INDX_TOOL_OFFSET TOOL=0 Z=0.1" "T0 S1 L0 D0" \
            "G12" "G12 S20" "G12 S91" "INDX_CLEAN_TOOLS TOOLS=0,1 TEMP=200" \
            "M863 M P1 L0" "M863 E1" \
            "SET_INDX_TOOL_TEMPERATURE TOOL=0 TARGET=200" "INDX_PICK_TOOL TOOL=0" \
            "T0" "M863" "M864 J A1 B0" "M864" \
            "INDX_SPOOL_JOIN" "M864 R" "M863 R" "P0" \
            "TURN_OFF_HEATERS" "INDX_HOTEND_MODEL_STATUS" \
            > "$SIM_DIR/batch_tc.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_tc.cfg" \
            -i "$SIM_DIR/batch_tc.gcode" -o "$SIM_DIR/batch_tc.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_tc.log" \
            || { tail -n 30 "$SIM_DIR/batch_tc.log"; exit 1; }
        "$PYTHON" "$TEST_DIR/run_tool_offset_test.py" --print-config \
            | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            > "$SIM_DIR/batch_to.cfg"
        printf '%s\n' "G28 X Y" "SET_KINEMATIC_POSITION Z=10 SET_HOMED=z" "T1" \
            "TOOL_OFFSET_SENSOR_STATUS" "INDX_TOOL_OFFSET_CALIBRATE TOOLS=0 Z=0" \
            "G427" "SET_INDX_TOOL_OFFSET TOOL=1 X=0.1 Z=-0.1" "T1" \
            "G1 X100 Y100 Z5 F6000" "P0" \
            > "$SIM_DIR/batch_to.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_to.cfg" \
            -i "$SIM_DIR/batch_to.gcode" -o "$SIM_DIR/batch_to.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_to.log" \
            || { tail -n 30 "$SIM_DIR/batch_to.log"; exit 1; }
        # (a printer without the tool offset sensor: Z alone is measured)
        sed -e '/^\[tool_offset_sensor\]$/,/^$/d' "$SIM_DIR/batch_to.cfg" \
            > "$SIM_DIR/batch_toz.cfg"
        printf '%s\n' "G28 X Y" "SET_KINEMATIC_POSITION Z=10 SET_HOMED=z" "T1" \
            "INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1" \
            "INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1 XY=0 CLEAN=0" "P0" \
            > "$SIM_DIR/batch_toz.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_toz.cfg" \
            -i "$SIM_DIR/batch_toz.gcode" -o "$SIM_DIR/batch_toz.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_toz.log" \
            || { tail -n 30 "$SIM_DIR/batch_toz.log"; exit 1; }
        "$PYTHON" "$TEST_DIR/run_homing_test.py" --print-config \
            | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            > "$SIM_DIR/batch_home.cfg"
        printf '%s\n' "G28" "COREXY_HOME REFINE=0" "G1 X100 Y100 Z5 F6000" \
            > "$SIM_DIR/batch_home.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_home.cfg" \
            -i "$SIM_DIR/batch_home.gcode" -o "$SIM_DIR/batch_home.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_home.log" \
            || { tail -n 30 "$SIM_DIR/batch_home.log"; exit 1; }
        "$PYTHON" "$TEST_DIR/run_bed_test.py" --print-config \
            | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            > "$SIM_DIR/batch_bed.cfg"
        printf '%s\n' "G28 X Y" "T0" "G28" "BED_MESH_CALIBRATE" \
            "G1 X100 Y100 Z1 F6000" "G28 Z" "P0" \
            > "$SIM_DIR/batch_bed.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_bed.cfg" \
            -i "$SIM_DIR/batch_bed.gcode" -o "$SIM_DIR/batch_bed.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_bed.log" \
            || { tail -n 30 "$SIM_DIR/batch_bed.log"; exit 1; }
        # A print with two tools, as PrusaSlicer writes it with the profile
        # of coreone/slicer: every command of it is one that klippy takes
        "$PYTHON" "$TEST_DIR/run_print_test.py" --print-config \
            | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            > "$SIM_DIR/batch_print.cfg"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_print.cfg" \
            -i "$TEST_DIR/print_two_tools.gcode" \
            -o "$SIM_DIR/batch_print.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_print.log" \
            || { tail -n 30 "$SIM_DIR/batch_print.log"; exit 1; }
        if grep -q "Unknown command\|^!! " "$SIM_DIR/batch_print.log"; then
            grep "Unknown command\|^!! " "$SIM_DIR/batch_print.log" | sort -u \
                | head -n 20
            exit 1
        fi
        "$PYTHON" "$TEST_DIR/run_filament_sensor_test.py" --print-config \
            | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            > "$SIM_DIR/batch_fs.cfg"
        printf '%s\n' "G28 X Y" "INDX_FILAMENT_SENSORS" "STOCK_EXTENSION_STATUS" \
            "QUERY_FILAMENT_SENSOR SENSOR=tool3" \
            "SET_FILAMENT_SENSOR SENSOR=tool3 ENABLE=0" \
            > "$SIM_DIR/batch_fs.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_fs.cfg" \
            -i "$SIM_DIR/batch_fs.gcode" -o "$SIM_DIR/batch_fs.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_fs.log" \
            || { tail -n 30 "$SIM_DIR/batch_fs.log"; exit 1; }
        "$PYTHON" "$TEST_DIR/run_stock_sensor_test.py" --print-config \
            | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            > "$SIM_DIR/batch_ss.cfg"
        printf '%s\n' "G28 X Y" "STOCK_TOOL_OFFSET_SENSOR_STATUS" \
            "STOCK_EXTENSION_STATUS" \
            > "$SIM_DIR/batch_ss.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_ss.cfg" \
            -i "$SIM_DIR/batch_ss.gcode" -o "$SIM_DIR/batch_ss.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_ss.log" \
            || { tail -n 30 "$SIM_DIR/batch_ss.log"; exit 1; }
        "$PYTHON" "$TEST_DIR/run_touch_test.py" --print-config \
            | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
            -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
            -e "s|@BED_TEMP_FILE@|/tmp/none|" \
            -e "s|@GCODE_DIR@|$SIM_DIR|" \
            > "$SIM_DIR/batch_touch.cfg"
        printf '%s\n' "G28 X Y" "T0" "G1 X200 Y100 F6000" \
            "LOAD_CELL_TOUCH AXIS=X DISTANCE=5" \
            "LOAD_CELL_TOUCH AXIS=Y TARGET=95 SAMPLES=3" \
            > "$SIM_DIR/batch_touch.gcode"
        "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_touch.cfg" \
            -i "$SIM_DIR/batch_touch.gcode" -o "$SIM_DIR/batch_touch.serial" \
            -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_touch.log" \
            || { tail -n 30 "$SIM_DIR/batch_touch.log"; exit 1; }
        if grep -q "^!! \|Traceback" "$SIM_DIR/batch_touch.log"; then
            grep "^!! \|Traceback" -A5 "$SIM_DIR/batch_touch.log" | head -n 20
            exit 1
        fi
        echo "ok   batch mode"
        # Keep the logs of a failed run
        LOG_DIR="$(mktemp -d -t indx_sim_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_sim_test.py" --mcu "$SIM_DIR/out/klipper.elf" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want extension; then
        echo "=== simulated extension board on stock firmware"
        LOG_DIR="$(mktemp -d -t indx_extension_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_stock_extension_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --python "$PYTHON" \
            --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want toolchanger; then
        echo "=== simulated machine"
        LOG_DIR="$(mktemp -d -t indx_toolchanger_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_toolchanger_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want homing; then
        echo "=== simulated machine with precise homing"
        LOG_DIR="$(mktemp -d -t corexy_homing_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_homing_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want tool_offset; then
        echo "=== simulated machine with tool offset sensor"
        LOG_DIR="$(mktemp -d -t indx_tool_offset_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_tool_offset_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want touch; then
        echo "=== simulated machine, a touch of the nozzle from the side"
        LOG_DIR="$(mktemp -d -t indx_touch_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_touch_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want stock_sensor; then
        echo "=== simulated machine, tool offset sensor behind the stock extension board"
        LOG_DIR="$(mktemp -d -t indx_stock_sensor_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_stock_sensor_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want bed; then
        echo "=== simulated machine with a bed that is not flat"
        LOG_DIR="$(mktemp -d -t indx_bed_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_bed_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want filament; then
        echo "=== simulated machine with filament"
        LOG_DIR="$(mktemp -d -t indx_filament_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_filament_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want auto_retract; then
        echo "=== simulated machine with the automatic retraction"
        LOG_DIR="$(mktemp -d -t indx_retract_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_auto_retract_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want print; then
        echo "=== simulated machine that prints with two tools"
        LOG_DIR="$(mktemp -d -t indx_print_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_print_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want filament_sensor; then
        echo "=== simulated machine with the filament sensors of the tools"
        LOG_DIR="$(mktemp -d -t indx_fsensor_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_filament_sensor_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    # (the macros of coreone/macros)
    if want macro_filament; then
        echo "=== macros: filament, and its change in a print"
        LOG_DIR="$(mktemp -d -t indx_macro_filament_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_macro_filament_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want macros; then
        echo "=== macros as a set"
        "$PYTHON" "$TEST_DIR/macros_test.py"
        echo "=== macros: autoload, waste bin, a print that starts later"
        LOG_DIR="$(mktemp -d -t indx_macro_autoload_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_macro_autoload_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
        echo "=== macros: what a touchscreen moves"
        LOG_DIR="$(mktemp -d -t indx_macro_screen_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_macro_screen_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want macro_cancel; then
        echo "=== macros: a cancelled print"
        LOG_DIR="$(mktemp -d -t indx_macro_cancel_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_macro_cancel_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
    if want calibration; then
        echo "=== macros: the guided calibration"
        LOG_DIR="$(mktemp -d -t indx_calibration_logs.XXXXXX)"
        "$PYTHON" "$TEST_DIR/run_macro_calibration_test.py" \
            --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
            --python "$PYTHON" --workdir "$LOG_DIR"
        rm -rf "$LOG_DIR"
    fi
fi

if [ "$RUN_EMU" = 1 ]; then
    echo "=== firmware in the emulator"
    if ! command -v arm-none-eabi-gcc > /dev/null; then
        echo "SKIPPED run_emu_test.py: no arm-none-eabi-gcc"
    elif ! "$PYTHON" -c "import unicorn, elftools" 2> /dev/null; then
        echo "SKIPPED run_emu_test.py: no unicorn or elftools" \
            "(pip install unicorn pyelftools)"
    else
        EMU_DIR="$WORK_DIR/emu"
        mkdir -p "$EMU_DIR/f427" "$EMU_DIR/h503"
        # The xBuddy firmware of the printer, but with its console on
        # USART1 (there is no model of the USB controller of that chip)
        grep -v -e "CONFIG_USBSERIAL" -e "CONFIG_STM32_USB_PA11_PA12" \
            -e "CONFIG_STM32_SERIAL_USART1 " "$REPO_DIR/coreone/.config" \
            > "$EMU_DIR/f427/.config"
        printf '%s\n' "CONFIG_STM32_SERIAL_USART1=y" \
            "CONFIG_SERIAL_BAUD=1000000" >> "$EMU_DIR/f427/.config"
        # The firmware of the extension board as it is
        cp "$REPO_DIR/coreone/h5/.config-h503" "$EMU_DIR/h503/.config"
        for BOARD in f427 h503; do
            make -C "$REPO_DIR" KCONFIG_CONFIG="$EMU_DIR/$BOARD/.config" \
                OUT="$EMU_DIR/$BOARD/out/" olddefconfig > /dev/null
            make -C "$REPO_DIR" KCONFIG_CONFIG="$EMU_DIR/$BOARD/.config" \
                OUT="$EMU_DIR/$BOARD/out/" -j"$(nproc)" \
                > "$EMU_DIR/$BOARD/build.log" 2>&1 \
                || { tail -n 30 "$EMU_DIR/$BOARD/build.log"; exit 1; }
        done
        echo "=== printer configuration with the pins of the xBuddy"
        "$PYTHON" "$TEST_DIR/printer_config_test.py" \
            --dict "$EMU_DIR/f427/out/klipper.dict"
        "$PYTHON" "$TEST_DIR/run_emu_test.py" \
            --f427 "$EMU_DIR/f427/out/klipper.elf" \
            --h503 "$EMU_DIR/h503/out/klipper.elf"
        if [ -n "$PRUSA_DIR" ]; then
            echo "=== the emulator against drivers that work on the boards"
            "$PYTHON" "$TEST_DIR/prusa_hal_xcheck.py" "$PRUSA_DIR" \
                --f427 "$EMU_DIR/f427/out/klipper.elf" \
                --h503 "$EMU_DIR/h503/out/klipper.elf" \
                --workdir "$EMU_DIR"
        fi
    fi
fi
echo "=== all passed"
