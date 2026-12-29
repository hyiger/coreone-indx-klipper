#!/bin/bash
# Install a standalone Linux MCU, Klippy and Moonraker on Raspberry Pi OS.
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
here=$root/coreone/simulator
base=$HOME/.local/share/coreone-sim
unit=coreone-sim.service
die() { echo "$*" >&2; exit 1; }
[[ $EUID != 0 ]] || die 'Run as your normal login user. This script uses sudo when needed.'
[[ $(uname -s) = Linux && $(getconf LONG_BIT) = 64 ]] || die 'Use 64-bit Linux.'
[[ "$root$HOME" =~ ^[a-zA-Z0-9._/-]+$ ]] || die 'Use simple paths without spaces.'
prepare=no
offline=no
for arg in "$@"; do
    case "$arg" in
        --prepare-only) prepare=yes ;;  # Dependencies already installed, no systemd
        --offline) offline=yes ;;
        *) die "usage: $0 [--prepare-only] [--offline]" ;;
    esac
done
python3 "$here/client.py" /etc/dockside.conf install "$offline"
if [[ $prepare == no ]]; then
    if systemctl is-active --quiet "$unit"; then
        die "Stop the simulator before updating it with sudo systemctl stop $unit"
    fi
    sudo apt-get update
    sudo apt-get install -y --no-install-recommends build-essential git libffi-dev \
        python3-dev python3-venv python3-numpy python3-scipy libsodium23 iproute2 curl
fi
mkdir -p "$base"
/usr/bin/python3 -m venv --system-site-packages "$base/klippy"
"$base/klippy/bin/python" -m pip install -r scripts/klippy-requirements.txt
/usr/bin/python3 -m venv "$base/moon"
"$base/moon/bin/python" -m pip install moonraker==0.11.0
PATH="$base/klippy/bin:$PATH" "$here/build.sh" "$base/build"
cat > "$base/$unit" <<UNIT
[Unit]
Description=Core One INDX simulated printer (Moonraker on loopback port 17125)
After=network.target

[Service]
Type=simple
User=$(id -un)
WorkingDirectory=$root
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=OPENBLAS_NUM_THREADS=1
ExecStart=$base/klippy/bin/python $here/run.py --build $base/build --moon-python $base/moon/bin/python
Restart=on-failure
RestartSec=5
KillMode=mixed
TimeoutStopSec=25
NoNewPrivileges=yes
PrivateTmp=yes
DevicePolicy=closed
DeviceAllow=/dev/ptmx rw
DeviceAllow=char-pts rw
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT
if [[ $prepare == yes ]]; then
    echo "Prepared $base/$unit"
    exit
fi
sudo install -m 0644 "$base/$unit" "/etc/systemd/system/$unit"
sudo systemctl daemon-reload
sudo systemctl enable --now "$unit"
for _ in {1..60}; do
    if "$here/simctl" ready 2>/dev/null; then
        echo "Send a print with $here/simctl print path/to/file.gcode"
        exit
    fi
    sleep 1
done
die "Startup failed. Check journalctl -u $unit -b and ~/coreone-sim-data/logs/"
