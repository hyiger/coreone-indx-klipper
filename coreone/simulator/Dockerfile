# Build from the repository root for a 64-bit Raspberry Pi.
FROM debian:trixie-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-numpy python3-scipy ca-certificates libsodium23 iproute2 curl nginx \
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

# Dockside, the touchscreen page, for run.py --web.  The name of a branch takes
# its newest version at the time of the build; a commit takes that one.
FROM build AS dockside
ARG DOCKSIDE_REF=main
RUN git init -q /opt/dockside-src && cd /opt/dockside-src \
    && git fetch -q --depth 1 https://github.com/hyiger/dockside.git "$DOCKSIDE_REF" \
    && git checkout -q FETCH_HEAD \
    && mkdir /opt/dockside && cp -R app LICENSE /opt/dockside/ \
    && git rev-parse HEAD > /opt/dockside/REVISION

FROM base
ARG REVISION=local
LABEL org.opencontainers.image.title="Core One INDX simulator" \
      org.opencontainers.image.description="A simulated Prusa Core One with INDX: Klipper, Moonraker and Dockside, to try without a printer" \
      org.opencontainers.image.licenses="GPL-3.0-only" \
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
COPY --from=dockside /opt/dockside /opt/dockside
COPY COPYING ./
COPY coreone/config coreone/config
COPY coreone/macros coreone/macros
COPY coreone/bbf-puppies.py coreone/
COPY coreone/telemetry/klipper_telemetry.py coreone/telemetry/
COPY coreone/test/indx coreone/test/indx
COPY coreone/slicer/coreone-indx-klipper.ini coreone/slicer/LICENSE.AGPL-3.0 coreone/slicer/
COPY coreone/simulator coreone/simulator
ENV PATH="/opt/klipper/coreone/simulator:/opt/klippy/bin:${PATH}" HOME=/home/sim
USER sim
VOLUME ["/home/sim/coreone-sim-data"]
# (the start page, Dockside and Moonraker together, with --web only)
EXPOSE 8080
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --start-period=40s --timeout=10s CMD ["simctl","ready"]
ENTRYPOINT ["/opt/klippy/bin/python","coreone/simulator/run.py","--build","/opt/build","--moon-python","/opt/moon/bin/python"]
