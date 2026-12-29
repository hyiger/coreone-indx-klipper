#!/bin/bash
# Build only the Linux process MCU. No board or programmer is used.
set -euo pipefail
cd "$(dirname "$0")/../.."
out=$(realpath -m "${1:?pass a build directory}")
mkdir -p "$out"
cat > "$out/linux.config" <<'CONFIG'
CONFIG_LOW_LEVEL_OPTIONS=y
CONFIG_MACH_LINUX=y
CONFIG_WANT_INDX_HEAD=y
CONFIG_WANT_CANFD_PORT=y
CONFIG
opts=("KCONFIG_CONFIG=$out/linux.config" "OUT=$out/mcu/")
make "${opts[@]}" olddefconfig
make "${opts[@]}" -j2
# A late wake and a preemption while processing it can happen together.
# Leave 100 us of the 1 ms step deadline for dispatching buffered events.
# A userspace MCU needs more allowance for waking up than for a running task.
gcc -Wall -Werror -O2 -shared -fPIC -DWAKE_SLACK_NS=800000LL \
    -DRUN_SLACK_NS=100000LL coreone/test/indx/gpio_sim.c -o "$out/gpio_sim.so" -ldl
python3 -c "import sys; sys.path.insert(0,'klippy'); import chelper; chelper.get_ffi()"
