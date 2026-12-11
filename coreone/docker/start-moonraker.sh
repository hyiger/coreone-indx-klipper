#!/bin/sh
set -e
DATA=/opt/printer_data
if [ ! -e "$DATA/config/moonraker.conf" ]; then
    cp /opt/moonraker/moonraker.conf.example "$DATA/config/moonraker.conf"
fi
exec python -m moonraker -d "$DATA"
