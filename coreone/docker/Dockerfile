# The Klipper host of this fork, and Moonraker, for docker-compose.yml
# (see README.md).  Build from the top of the repository:
#   docker compose -f coreone/docker/docker-compose.yml build
FROM python:3.12-slim-bookworm AS base
RUN useradd --create-home --uid 1000 klipper \
    && mkdir -p /opt/printer_data/config /opt/printer_data/logs \
                /opt/printer_data/comms /opt/printer_data/gcodes \
                /opt/klipper/config /opt/klipper/docs \
    && chown -R klipper:klipper /opt/printer_data
# (/opt/klipper/config and docs: Moonraker expects them where Klipper is)
ENV PYTHONUNBUFFERED=1

FROM base AS klipper
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev libffi-dev \
    && rm -rf /var/lib/apt/lists/*
COPY scripts/klippy-requirements.txt /tmp/klippy-requirements.txt
# numpy: resonance measurements and the load cell probe
RUN pip install --no-cache-dir -r /tmp/klippy-requirements.txt numpy
COPY klippy /opt/klipper/klippy
COPY coreone/docker/serial_bridge.py coreone/docker/start-klipper.sh \
     coreone/docker/printer.cfg.example /opt/klipper/
# "git describe --always --tags --long --dirty" of the checkout, to tell
# in klippy.log which host this is
ARG KLIPPER_VERSION=?
# Compile the C helper now, as the user that runs klippy cannot write it
RUN echo "$KLIPPER_VERSION" > /opt/klipper/klippy/.version \
    && python -c "import sys; sys.path.insert(0, '/opt/klipper/klippy'); \
import chelper; chelper.get_ffi()" \
    && chmod +x /opt/klipper/start-klipper.sh
USER klipper
CMD ["/opt/klipper/start-klipper.sh"]

FROM base AS moonraker
RUN apt-get update \
    && apt-get install -y --no-install-recommends libsodium23 iproute2 \
    && rm -rf /var/lib/apt/lists/*
ARG MOONRAKER_VERSION=0.11.0
RUN pip install --no-cache-dir "moonraker==$MOONRAKER_VERSION"
COPY coreone/docker/moonraker.conf.example coreone/docker/start-moonraker.sh \
     /opt/moonraker/
RUN chmod +x /opt/moonraker/start-moonraker.sh
USER klipper
CMD ["/opt/moonraker/start-moonraker.sh"]
