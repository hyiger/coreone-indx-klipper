#!/bin/bash
# Run the tests of the INDX head support. None of them needs a printer.
#
#   run_tests.sh [--sim] [--prusa /path/to/Prusa-Firmware-Buddy]
#
#   (always)   unit tests of src/indx_proto.c and of the hotend model
#   --prusa    check the protocol code, the hotend model, the tool offset
#              measurement and the Cyphal code against the Prusa firmware
#              sources. The last one needs "nnvg" (pip install nunavut;
#              NNVG names it if it is not in the PATH) and is skipped
#              without it.
#   --sim      test the screen (status screen and menu), build a
#              Linux-process micro-controller and run klippy and that
#              micro-controller against a simulated head, and then
#              against a simulated machine (tool changer, tool offset
#              calibration). Needs the python modules of klippy (see
#              scripts/klippy-requirements.txt) and numpy; PYTHON selects
#              the interpreter.
set -e

TEST_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$TEST_DIR/../../.." && pwd)"
PYTHON="${PYTHON:-python3}"
RUN_SIM=0
PRUSA_DIR=""
while [ $# -gt 0 ]; do
    case "$1" in
        --sim) RUN_SIM=1 ;;
        --prusa) PRUSA_DIR="$2"; shift ;;
        *) echo "usage: $0 [--sim] [--prusa DIR]" >&2; exit 1 ;;
    esac
    shift
done

WORK_DIR="$(mktemp -d -t indx_test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "=== hotend model unit test"
"$PYTHON" "$TEST_DIR/hotend_model_test.py"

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
    echo "=== screen test"
    "$PYTHON" "$TEST_DIR/screen_ui_test.py"

    echo "=== simulated head"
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
    # klippy's batch mode (no micro-controller, as in its regression tests)
    sed "s|@MCU_SERIAL@|/tmp/none|" "$TEST_DIR/sim.cfg" > "$SIM_DIR/batch.cfg"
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
        "$TEST_DIR/sim_toolchanger.cfg" > "$SIM_DIR/batch_tc.cfg"
    printf '%s\n' "dock0_position: 2.3, -29.2" "dock1_position: 37, -28.5" \
        >> "$SIM_DIR/batch_tc.cfg"
    printf '%s\n' "G28" "M104 T0 S200" "T0" "G1 X100 Y100 Z5 F6000" \
        "G1 E-1 F1800" "T1" "M109 S210" "INDX_TOOLCHANGER_STATUS" \
        "SET_INDX_TOOL_OFFSET TOOL=0 Z=0.1" "T0 S1 L0 D0" "P0" \
        "TURN_OFF_HEATERS" "INDX_HOTEND_MODEL_STATUS" \
        > "$SIM_DIR/batch_tc.gcode"
    "$PYTHON" "$REPO_DIR/klippy/klippy.py" "$SIM_DIR/batch_tc.cfg" \
        -i "$SIM_DIR/batch_tc.gcode" -o "$SIM_DIR/batch_tc.serial" \
        -d "$SIM_DIR/out/klipper.dict" -l "$SIM_DIR/batch_tc.log" \
        || { tail -n 30 "$SIM_DIR/batch_tc.log"; exit 1; }
    "$PYTHON" "$TEST_DIR/run_tool_offset_test.py" --print-config \
        | sed -e "s|@MCU_SERIAL@|/tmp/none|" -e "s|@STATE_FILE@|/tmp/none|" \
        -e "s|@VARS_FILE@|$SIM_DIR/batch_variables.cfg|" \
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
    echo "ok   batch mode"
    # Keep the logs of a failed run
    LOG_DIR="$(mktemp -d -t indx_sim_logs.XXXXXX)"
    "$PYTHON" "$TEST_DIR/run_sim_test.py" --mcu "$SIM_DIR/out/klipper.elf" \
        --python "$PYTHON" --workdir "$LOG_DIR"
    rm -rf "$LOG_DIR"
    echo "=== simulated machine"
    gcc -Wall -Werror -O2 -shared -fPIC "$TEST_DIR/gpio_sim.c" \
        -o "$SIM_DIR/gpio_sim.so" -ldl
    LOG_DIR="$(mktemp -d -t indx_toolchanger_logs.XXXXXX)"
    "$PYTHON" "$TEST_DIR/run_toolchanger_test.py" \
        --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
        --python "$PYTHON" --workdir "$LOG_DIR"
    rm -rf "$LOG_DIR"
    echo "=== simulated machine with tool offset sensor"
    LOG_DIR="$(mktemp -d -t indx_tool_offset_logs.XXXXXX)"
    "$PYTHON" "$TEST_DIR/run_tool_offset_test.py" \
        --mcu "$SIM_DIR/out/klipper.elf" --gpio-sim "$SIM_DIR/gpio_sim.so" \
        --python "$PYTHON" --workdir "$LOG_DIR"
    rm -rf "$LOG_DIR"
fi
echo "=== all passed"
