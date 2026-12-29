# Build from the repository root for a 64-bit Raspberry Pi.
FROM debian:trixie-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-numpy python3-scipy ca-certificates libsodium23 iproute2 curl \
    && rm -rf /var/lib/apt/lists/*
ENV OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/klipper

FROM base AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential git libffi-dev python3-dev python3-venv
COPY scripts/klippy-requirements.txt scripts/
RUN python3 -m venv --system-site-packages /opt/klippy \
    && /opt/klippy/bin/pip install --no-cache-dir -r scripts/klippy-requirements.txt \
    && python3 -m venv /opt/moon \
    && /opt/moon/bin/pip install --no-cache-dir moonraker==0.11.0
COPY Makefile ./
COPY src src
COPY scripts scripts
COPY lib lib
COPY klippy klippy
COPY coreone/test/indx/gpio_sim.c coreone/test/indx/
COPY coreone/simulator/build.sh coreone/simulator/
ARG REVISION=local
RUN echo "${REVISION}-INDX-simulator" > klippy/.version \
    && PATH=/opt/klippy/bin:$PATH coreone/simulator/build.sh /opt/build

FROM base
ARG REVISION=local
LABEL org.opencontainers.image.title="Core One INDX simulator" \
      org.opencontainers.image.version="1.0.0" \
      org.opencontainers.image.revision="$REVISION" \
      org.opencontainers.image.source="https://github.com/hyiger/coreone-indx-klipper"
RUN useradd --create-home --uid 10001 sim \
    && install -d -o sim -g sim -m 0700 /home/sim/coreone-sim-data \
    && mkdir docs config
COPY --from=build /opt/klippy /opt/klippy
COPY --from=build /opt/moon /opt/moon
COPY --from=build /opt/build/mcu/klipper.elf /opt/build/mcu/
COPY --from=build /opt/build/gpio_sim.so /opt/build/
COPY --from=build /opt/klipper/klippy klippy
COPY COPYING ./
COPY coreone/config coreone/config
COPY coreone/macros coreone/macros
COPY coreone/bbf-puppies.py coreone/
COPY coreone/telemetry/klipper_telemetry.py coreone/telemetry/
COPY coreone/test/indx coreone/test/indx
COPY coreone/simulator coreone/simulator
ENV PATH="/opt/klipper/coreone/simulator:/opt/klippy/bin:${PATH}" HOME=/home/sim
USER sim
VOLUME ["/home/sim/coreone-sim-data"]
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --start-period=40s --timeout=10s CMD ["simctl","ready"]
ENTRYPOINT ["/opt/klippy/bin/python","coreone/simulator/run.py","--build","/opt/build","--moon-python","/opt/moon/bin/python"]
