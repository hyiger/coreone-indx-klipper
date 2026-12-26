#!/usr/bin/env bash
# An NFC reader on the Raspberry Pi of the printer: a spool with an
# OpenPrintTag (https://openprinttag.org) that is held to it is chosen for the
# load that asks for its filament.  The reader is an ACS ACR1552U, plugged
# into a USB port.
#
# Once, as root, with the reader plugged in or not:
#
#   sudo coreone/host/nfc-reader.sh install   the service for such readers
#                                             (pcscd, of Debian), and the right
#                                             to use it for the user of Klipper
#   sudo coreone/host/nfc-reader.sh remove    that right goes (pcscd stays)
#     --user <name>   for another user than the one that calls sudo
#
# Then as the user of Klipper, without sudo:
#
#   coreone/host/nfc-reader.sh test    says what is held to the reader, until
#                                      Ctrl-C; the printer does nothing by it
#
# What is read goes to Klipper through the bridge of Filament DB
# (filament_db_bridge.py, the service filament-db-bridge), which runs also
# while Filament DB is switched off; coreone/host/filament-db.sh installs it.
set -euo pipefail

GROUP=plugdev       # who may use it: MainsailOS has its user in there
BRIDGE=filament-db-bridge
RULE="${NFC_READER_RULE:-/etc/polkit-1/rules.d/60-coreone-nfc-reader.rules}"
BRIDGE_UNIT="${FILAMENT_DB_BRIDGE_UNIT:-/etc/systemd/system/$BRIDGE.service}"
HERE="$(cd "$(dirname "$0")" && pwd)"

stop() { echo "ERROR: $*" >&2; exit 1; }
say()  { echo "=== $*"; }
usage() { sed -n '2,/^set -euo/{/^#/s/^# \{0,1\}//p;}' "$0"; }

# pcscd lets in who sits at the machine, and nobody there is a service.  (By
# the group and not by the name of the user: MainsailOS gives the account
# another name at the first start.)
rule() {
  cat <<EOR
// Made by coreone/host/nfc-reader.sh: run it again rather than change this
// file.  The group $GROUP may use the NFC reader, also from a service.
polkit.addRule(function(action, subject) {
    if ((action.id == "org.debian.pcsc-lite.access_pcsc" ||
         action.id == "org.debian.pcsc-lite.access_card") &&
        subject.isInGroup("$GROUP")) {
        return polkit.Result.YES;
    }
});
EOR
}

# (dpkg -s knows a package that was removed too, by the settings that it left)
there() {
  [[ "$(dpkg-query -W -f '${Status}' "$1" 2> /dev/null)" == *"ok installed" ]]
}

install_reader() {
  local NAME="$1"
  id -u "$NAME" > /dev/null 2>&1 || stop "there is no user '$NAME'"
  if ! there pcscd || ! there libccid; then
    say "pcscd and libccid, of Debian (about 170 kB)"
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
      pcscd libccid
  fi
  say "$NAME may use the reader"
  id -nG "$NAME" | tr ' ' '\n' | grep -qx "$GROUP" || usermod -a -G "$GROUP" "$NAME"
  # (the folder is Debian's, which polkitd alone can read)
  [ -d "$(dirname "$RULE")" ] || stop "$(dirname "$RULE") is not there: is polkitd installed?"
  (umask 022; rule > "$RULE.new")
  mv "$RULE.new" "$RULE"
  systemctl enable --now pcscd.socket
  if [ -e "$BRIDGE_UNIT" ]; then
    # (it finds the reader by itself; this is for one of before an update)
    systemctl restart "$BRIDGE"
  else
    say "The bridge that gives the scans to the printer is not installed yet:"
    say "  sudo $HERE/filament-db.sh install"
  fi
  say "Installed. Try it without the printer: $HERE/nfc-reader.sh test"
}

remove_reader() {
  rm -f "$RULE" "$RULE.new"
  say "The reader is not used any more (pcscd stays: sudo apt-get remove pcscd libccid)"
}

# ----------------------------------------------------------------------------

CMD="${1:-}"
[ $# -gt 0 ] && shift
case "$CMD" in
  install|remove)
    NAME="${SUDO_USER:-}"
    while [ $# -gt 0 ]; do
      case "$1" in
        --user) [ $# -ge 2 ] || stop "--user needs a name"; NAME="$2"; shift ;;
        *) stop "unknown: $1 (see --help)" ;;
      esac
      shift
    done
    [ "$(id -u)" = 0 ] || stop "$CMD needs root: sudo $0 $CMD"
    if [ "$CMD" = remove ]; then remove_reader; exit 0; fi
    [ -n "$NAME" ] && [ "$NAME" != root ] \
      || stop "whose? Run it with sudo as the user of Klipper, or with --user"
    install_reader "$NAME"
    ;;
  test)
    [ $# = 0 ] || stop "test takes nothing more"
    exec python3 "$HERE/nfc_reader.py"
    ;;
  -h|--help) usage ;;
  *) usage >&2; exit 1 ;;
esac
