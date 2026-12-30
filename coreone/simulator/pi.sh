#!/bin/bash
# Run the ARM64 simulator alongside a native Dockside kiosk on Linux.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
image=coreone-indx-sim:1.0.0-arm64
name=coreone-sim
volume=coreone-sim-data
label=org.coreone.simulator
die() { echo "$*" >&2; exit 1; }
action=${1:-help}
if (( $# )); then shift; fi
case "$action" in
    help|-h|--help)
        echo "usage: $0 start [--fresh] | use [--offline] | restore [--offline]"
        echo "       $0 verify [--demo] | print FILE | demo | status | serial | forward | logs | stop"
        echo "       $0 <simctl command>   (for example, chamber 60 or clear-bed)"
        exit ;;
    use) exec "$here/dockside.sh" use --docker "$@" ;;
    restore) exec "$here/dockside.sh" restore "$@" ;;
esac
command -v docker >/dev/null || die 'Install Docker Engine on the 64-bit Pi first.'
engine=(docker)
if ! docker info >/dev/null 2>&1; then
    engine=(sudo docker)
    "${engine[@]}" info >/dev/null
fi
docker_cmd() { "${engine[@]}" "$@"; }
if docker_cmd container inspect "$name" >/dev/null 2>&1; then
    [[ $(docker_cmd inspect -f '{{index .Config.Labels "org.coreone.simulator"}}' "$name") == 1 ]] ||
        die "Existing $name container is not managed by this script."
    exists=yes
else
    exists=no
    [[ $action == start ]] || die "Run $0 start first."
fi
case "$action" in
    start)
        if [[ $# == 1 && $1 == --fresh ]]; then
            volume=coreone-sim-setup
        elif (( $# )); then
            die "usage: $0 start [--fresh]"
        fi
        file="$here/coreone-indx-sim-1.0.0-arm64.tar.gz"
        if ! id=$(docker_cmd image inspect -f '{{.Id}}' "$image" 2>/dev/null); then
            [[ -f $file ]] || die "Build $image or place $file beside pi.sh."
            docker_cmd load -i "$file"
            id=$(docker_cmd image inspect -f '{{.Id}}' "$image")
        fi
        if [[ -f $file ]]; then
            # Docker's classic store uses the config digest. Its containerd
            # store can use the OCI index or manifest digest for the same tag.
            python3 - "$file" "$id" "$image" <<'PY'
import json, pathlib, sys, tarfile
archive, current, tag = sys.argv[1:]
ids = set()
with tarfile.open(archive) as tar:
    for item in json.load(tar.extractfile("manifest.json")):
        if tag in (item.get("RepoTags") or []):
            ids.add("sha256:" + pathlib.Path(item["Config"]).stem)
    if ids and "index.json" in tar.getnames():
        for item in json.load(tar.extractfile("index.json"))["manifests"]:
            if item.get("annotations", {}).get("org.opencontainers.image.ref.name") == tag.split(":")[-1]:
                ids.add(item["digest"])
if current not in ids:
    raise SystemExit("The local image differs from the kit. To use the kit, run "
                     "docker load -i " + archive + ". For a local build, run pi.sh "
                     "from the source checkout without the archive.")
PY
        fi
        if [[ $exists == yes ]]; then
            current=$(docker_cmd inspect -f '{{range .Mounts}}{{.Name}}{{end}}' "$name")
            [[ $current == "$volume" ]] ||
                die "Container uses $current. See README.md to change profiles."
            [[ $(docker_cmd inspect -f '{{.Image}}' "$name") == "$id" ]] ||
                die "Container uses an older image. Restore Dockside, run $0 stop, docker rm $name, then start again. The named volume is retained."
            docker_cmd start "$name" >/dev/null
        else
            python3 - <<'PY'
import socket
with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", 17125))
    except OSError as exc:
        raise SystemExit("Port 17125 must be free on this Pi (%s)" % exc)
PY
            docker_cmd run -d --init --name "$name" --label "$label=1" \
                --platform linux/arm64 --network host --restart unless-stopped \
                --stop-timeout 25 --cap-drop ALL --security-opt no-new-privileges \
                --log-opt max-size=10m --log-opt max-file=3 \
                --mount "type=volume,src=$volume,dst=/home/sim/coreone-sim-data" \
                "$image" "$@"
        fi
        for _ in {1..60}; do
            if docker_cmd exec "$name" simctl ready 2>/dev/null; then exit; fi
            sleep 1
        done
        die "Startup failed. Check $0 status and $0 logs." ;;
    stop)
        if [[ $(docker_cmd inspect -f '{{.State.Running}}' "$name") == true ]]; then
            docker_cmd exec "$name" simctl can-stop
        fi
        docker_cmd stop "$name" ;;
    logs) docker_cmd logs --tail 60 "$name" ;;
    serial) exec python3 "$here/bridge.py" "${engine[@]}" ;;
    forward)
        docker_cmd exec "$name" simctl ready
        exec python3 "$here/bridge.py" --forward "${engine[@]}" ;;
    verify) docker_cmd exec "$name" verify.py "$@" ;;
    print)
        [[ $# == 1 && -f $1 ]] || die "usage: $0 print FILE"
        docker_cmd exec "$name" simctl idle
        # Stream to Moonraker on the same Pi. Keep large files out of RAM.
        python3 "$here/client.py" print "$1" ;;
    *) docker_cmd exec "$name" simctl "$action" "$@" ;;
esac
