#!/bin/bash
# Try the Klipper port for the Core One with INDX without a printer.  This
# gets the ready-made simulator, starts it and opens its page in the browser.
# Docker has to be installed; nothing else is needed.  Run it again to get
# the newest version: uploaded files and settings are kept.
#
#   try.sh            get the newest simulator and start it
#   try.sh stop       stop it (files and settings are kept)
#   try.sh remove     remove it, with its files and settings
#
# Without a checkout:
#   curl -fsSL https://raw.githubusercontent.com/hyiger/coreone-indx-klipper/main/coreone/simulator/try.sh | bash
#
# For a simulator beside the Dockside kiosk of a Raspberry Pi, see pi.sh.
set -euo pipefail
# (for tests: another image, port and name, and no browser)
image=${COREONE_SIM_IMAGE:-ghcr.io/hyiger/coreone-indx-sim:latest}
port=${COREONE_SIM_PORT:-17125}
name=${COREONE_SIM_NAME:-coreone-sim}
volume=$name-data
url=http://localhost:$port/
say() { printf '%s\n' "$*"; }
die() { printf '\n%s\n' "$*" >&2; exit 1; }

action=${1:-start}
case "$action" in
    start|stop|remove) ;;
    *) die "Use: try.sh [start | stop | remove]" ;;
esac

# Docker Desktop for Mac does not always put its command on the PATH
if ! command -v docker >/dev/null 2>&1; then
    for dir in /Applications/Docker.app/Contents/Resources/bin "$HOME/.docker/bin"; do
        if [[ -x $dir/docker ]]; then PATH=$PATH:$dir; break; fi
    done
fi
command -v docker >/dev/null 2>&1 || die "Docker isn't installed. Get Docker Desktop from
https://www.docker.com/products/docker-desktop/ and open it once. Then run this again."
if ! docker info >/dev/null 2>&1; then
    if [[ $(uname) == Darwin ]] && open -ga Docker 2>/dev/null; then
        say "Starting Docker Desktop. This can take a minute."
        for _ in {1..60}; do
            if docker info >/dev/null 2>&1; then break; fi
            sleep 2
        done
    fi
    docker info >/dev/null 2>&1 || die "Docker isn't running. Open Docker Desktop, wait until it has started, then run this again."
fi

exists() { docker container inspect "$name" >/dev/null 2>&1; }
running() { [[ $(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null) == true ]]; }
if exists; then
    [[ $(docker inspect -f '{{index .Config.Labels "org.coreone.simulator"}}' "$name") == 1 ]] ||
        die "Docker already has something named $name that isn't this simulator. Remove or rename it, then run this again."
    # pi.sh uses the same label, name and volume: only a simulator with the
    # one address (--web) is this script's to stop, replace or remove
    made=$(docker inspect -f '{{.Image}} {{join .Args " "}} {{json .HostConfig.PortBindings}}' "$name")
    if [[ $made != *" --web "* ]]; then
        [[ $action == start ]] ||
            die "This simulator was made by pi.sh, so it is left as it is. To stop it, use ./pi.sh stop."
        die "This computer has a simulator that pi.sh made. Stop it with ./pi.sh stop and remove it with
docker rm $name (its files and settings are kept). Then run this again."
    fi
fi
# A print that is cut off is lost: ask the simulated printer first.
idle() {
    ! running || docker exec "$name" simctl can-stop >/dev/null 2>&1 ||
        die "A simulated print is running or paused. Let it finish or cancel it in Dockside, then run this again."
}

case "$action" in
    stop)
        exists || die "There is no simulator to stop."
        idle
        docker stop "$name" >/dev/null
        say "The simulator is stopped. Its files and settings are kept."
        exit ;;
    remove)
        if exists; then
            idle
            docker rm -f "$name" >/dev/null
        fi
        docker volume rm "$volume" >/dev/null 2>&1 || true
        docker image rm "$image" >/dev/null 2>&1 || true
        say "The simulator is removed, with its files and settings."
        exit ;;
esac

say "Getting the newest simulator. The first time this is about 130 MB."
if ! docker pull "$image"; then
    docker image inspect "$image" >/dev/null 2>&1 ||
        die "The simulator could not be downloaded. Check the internet connection, then run this again."
    say "Could not look for a newer version. Using the one that is already here."
fi
id=$(docker image inspect -f '{{.Id}}' "$image")

busy="The simulator did not start. If something else uses port $port, for example
./pi.sh forward of an older setup, stop that first. Then run this again."
if exists; then
    if [[ $made == "$id "*"\"HostPort\":\"$port\""* ]]; then
        running || docker start "$name" >/dev/null || die "$busy"
    else
        idle
        say "Updating the simulator. Its files and settings are kept."
        docker rm -f "$name" >/dev/null
    fi
fi
if ! exists; then
    if ! docker run -d --init --name "$name" --label org.coreone.simulator=1 \
            -p "127.0.0.1:$port:8080" --stop-timeout 25 --cap-drop ALL \
            --security-opt no-new-privileges --log-opt max-size=10m --log-opt max-file=3 \
            --mount "type=volume,src=$volume,dst=/home/sim/coreone-sim-data" \
            "$image" --web >/dev/null; then
        # (Docker keeps what it could not start, under the same name)
        docker rm -f "$name" >/dev/null 2>&1 || true
        die "$busy"
    fi
fi

say "Waiting for the simulated printer."
for _ in {1..90}; do
    if docker exec "$name" simctl ready >/dev/null 2>&1; then
        say ""
        say "The simulated printer is ready: $url"
        say "To stop it, use the stop button next to $name in Docker Desktop,"
        say "or run: docker stop $name"
        if [[ -z ${COREONE_SIM_NO_BROWSER:-} ]]; then
            case $(uname) in
                Darwin) open "$url" ;;
                *) xdg-open "$url" >/dev/null 2>&1 || true ;;
            esac
        fi
        exit
    fi
    running || break
    sleep 1
done
docker logs --tail 20 "$name" >&2 || true
die "The simulated printer did not get ready. The lines above may say why."
