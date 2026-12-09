#!/bin/sh
# Start of the klipper container: the serial port of the board comes
# over TCP (serial_bridge.py), then klippy.
set -e
DATA=/opt/printer_data
if [ ! -e "$DATA/config/printer.cfg" ]; then
    cp /opt/klipper/printer.cfg.example "$DATA/config/printer.cfg"
fi
python /opt/klipper/serial_bridge.py attach \
    "${MCU_ADDRESS:-host.docker.internal:5577}" /tmp/klipper_mcu &
exec python /opt/klipper/klippy/klippy.py "$DATA/config/printer.cfg" \
    -l "$DATA/logs/klippy.log" -a "$DATA/comms/klippy.sock" \
    -I "$DATA/comms/klippy.serial"
