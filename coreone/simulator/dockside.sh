#!/bin/bash
# Switch an installed Dockside kiosk to the isolated Moonraker, or restore it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
conf=/etc/dockside.conf
backup=$conf.before-coreone-sim
die() { echo "$*" >&2; exit 1; }
usage() { die "usage: $0 use [--data DIR | --docker] [--offline] | restore [--offline]"; }
[[ $EUID != 0 ]] || die 'Run as your normal login user. This script uses sudo when needed.'
[[ -f $conf ]] || die "No $conf. Install Dockside first."
action=${1:-}
[[ $action == use || $action == restore ]] || usage
shift
offline=no
container=no
data=""
while (( $# )); do
    case $1 in
        --offline) offline=yes ;;
        --docker) container=yes ;;
        --data) (( $# >= 2 )) && [[ -n $2 ]] || usage; data=$2; shift ;;
        *) usage ;;
    esac
    shift
done
case "$action" in
    use)
        [[ ! -e $backup ]] || die "Backup already exists. Restore first with $0 restore"
        if [[ $container == yes ]]; then
            [[ -z $data ]] || usage
            "$here/pi.sh" ready
        else
            "$here/simctl" --data "${data:-$HOME/coreone-sim-data}" ready
        fi
        tmp=$(mktemp)
        trap 'rm -f "$tmp"' EXIT
        python3 "$here/client.py" "$conf" use "$offline" > "$tmp"
        sudo cp -p "$conf" "$backup"
        sudo install -m 0644 "$tmp" "$conf"
        ;;
    restore)
        [[ -z $data && $container == no ]] || usage
        [[ -f $backup ]] || die "No original settings at $backup"
        result=$(python3 "$here/client.py" "$conf" restore "$offline")
        if [[ $result == already-restored ]]; then
            saved=$(sudo mktemp "$backup.saved.XXXXXXXX")
            sudo mv "$backup" "$saved"
            echo "Dockside already points elsewhere. Left $conf unchanged and saved the old backup at $saved."
            exit 0
        fi
        sudo mv "$backup" "$conf"
        ;;
esac
sudo systemctl restart dockside.service
echo "Dockside restarted using $conf"
