#!/usr/bin/env bash
# Dockside, the touchscreen page of this printer
# (https://github.com/hyiger/dockside), for a browser in the home network:
#
#   http://<name of the printer>.local/dockside/        may act on the printer
#   http://<name of the printer>.local/dockside/look    only shows it
#
# It gets the page into ~/dockside, at the version that belongs to this
# Klipper, and has the web server that serves Mainsail serve it too.  The
# page talks to Moonraker through that web server, as Mainsail does.
#
#   sudo coreone/host/dockside-web.sh             for the user that calls it
#   sudo coreone/host/dockside-web.sh --remove    the web server forgets it
#                                                 (~/dockside stays)
#   coreone/host/dockside-web.sh                  without sudo, as the user:
#                                                 only ~/dockside to this
#                                                 version.  Ends with 3 when
#                                                 the web server needs other
#                                                 lines, which needs sudo
#
#   --user <name>   another user's home
#   --image         in the build of an SD card image: nothing runs there
#
# The display on the Raspberry Pi itself is another thing: pi/install.sh of
# Dockside, see its README.  The SD card image has that run too
# (coreone/image/build.sh).
set -euo pipefail

DOCKSIDE_URL="https://github.com/hyiger/dockside.git"
# (the page sends the commands of the macros as they are at this version)
DOCKSIDE_COMMIT="ccab0dcbc4ddac52cafe2d818683fd023e3800d3"
# (for the tests: another repository, version and home)
DOCKSIDE_URL="${DOCKSIDE_TEST_URL:-$DOCKSIDE_URL}"
[ -z "${DOCKSIDE_TEST_COMMIT:-}" ] || DOCKSIDE_COMMIT="$DOCKSIDE_TEST_COMMIT"
SITE="${DOCKSIDE_SITE:-/etc/nginx/sites-available/mainsail}"

stop() { echo "ERROR: $*" >&2; exit 1; }
say()  { echo "=== $*"; }

NAME="${SUDO_USER:-}" IMAGE=0 REMOVE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --user)   [ $# -ge 2 ] || stop "--user needs a name"; NAME="$2"; shift ;;
    --image)  IMAGE=1 ;;
    --remove) REMOVE=1 ;;
    -h|--help) sed -n '2,25s/^# \{0,1\}//p' "$0"; exit 0 ;;
    *) stop "unknown: $1 (see --help)" ;;
  esac
  shift
done
ROOT=1
if [ "$(id -u)" != 0 ]; then
  ROOT=0
  [ "$IMAGE" = 0 ] && [ "$REMOVE" = 0 ] || stop "this needs root: sudo $0"
  [ -z "$NAME" ] || [ "$NAME" = "$(id -un)" ] || stop "another user's home needs root: sudo $0"
  NAME="$(id -un)"
fi
[ -n "$NAME" ] && [ "$NAME" != root ] \
  || stop "whose home? Run it with sudo as the user of Klipper, or with --user"
HOME_DIR="${DOCKSIDE_TEST_HOME:-$(getent passwd "$NAME" | cut -d: -f6)}"
[ -n "$HOME_DIR" ] && [ -d "$HOME_DIR" ] || stop "the user '$NAME' has no home"
DIR="$HOME_DIR/dockside"
[ -f "$SITE" ] || stop "$SITE is not there: this is for the web server of MainsailOS"
[ -d "$HOME_DIR/mainsail" ] || stop "$HOME_DIR/mainsail is not there: this is for MainsailOS"
as_user() { if [ "$ROOT" = 1 ]; then sudo -u "$NAME" -H "$@"; else "$@"; fi; }

# The lines for the web server, in the server of Mainsail, before its
# "location /".  Run again, they take the place of the ones that are there.
# edit_site add|remove <the file to write>
edit_site() {
  python3 - "$SITE" "$1" "$HOME_DIR/mainsail/../dockside" "$2" <<'PYEOF'
import re, sys
site, what, directory, out = sys.argv[1:5]
BEGIN = "    # >>> coreone/host/dockside-web.sh"
END = "    # <<< coreone/host/dockside-web.sh"
BLOCK = BEGIN + """
    # Dockside, the touchscreen page of the printer: /dockside/ may act on
    # it, /dockside/look only shows it.  The page is told to talk to
    # Moonraker through this server.
    location = /dockside {
        return 302 /dockside/;
    }
    location = /dockside/ {
        return 302 /dockside/app/?printer=$http_host&control=1;
    }
    location = /dockside/look {
        return 302 /dockside/app/?printer=$http_host;
    }
    # (by way of Mainsail's directory: MainsailOS gives the account of the
    # image the owner's name at the first start, and corrects that path)
    location /dockside/app/ {
        alias %s/app/;
        add_header Cache-Control "no-cache";
    }
""" % (directory,) + END + "\n\n"
with open(site) as f:
    data = f.read()
data = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n\n?", "",
              data, flags=re.S)
if what == "add":
    match = re.search(r"(?m)^[ \t]*location[ \t]+/[ \t]*\{", data)
    if match is None:
        sys.exit("no 'location /' in %s" % (site,))
    data = data[:match.start()] + BLOCK + data[match.start():]
with open(out, "w") as f:
    f.write(data)
PYEOF
}

# The file is replaced whole or not at all (by a copy of it, with its owner
# and mode), and the file as it was is put back if the web server does not
# take the new one
install_site() {
  local FILE
  FILE="$(readlink -f "$SITE")"
  if ! { cp -p "$FILE" "$SITE.before-dockside" && cp -p "$FILE" "$SITE.new" \
         && cat "$SITE.dockside" > "$SITE.new" && mv "$SITE.new" "$FILE"; }; then
    rm -f "$SITE.new" "$SITE.dockside" "$SITE.before-dockside"
    stop "$SITE could not be written: it is as it was"
  fi
  rm -f "$SITE.dockside"
  if ! nginx -t -q; then
    mv "$SITE.before-dockside" "$FILE"
    stop "the web server does not take the change: $SITE is as it was"
  fi
  rm -f "$SITE.before-dockside"
  [ "$IMAGE" = 1 ] || systemctl reload nginx
}

if [ "$REMOVE" = 1 ]; then
  edit_site remove "$SITE.dockside"
  install_site
  say "The web server does not serve Dockside any more. $DIR stays"
  exit 0
fi

if [ -e "$DIR" ]; then
  [ -d "$DIR/.git" ] || stop "$DIR is there and is no checkout of Dockside"
  [ -z "$(as_user git -C "$DIR" status --porcelain --untracked-files=no)" ] \
    || stop "files in $DIR were changed by hand ('git status' there lists them)"
  as_user git -C "$DIR" fetch -q "$DOCKSIDE_URL" main
else
  as_user git clone -q "$DOCKSIDE_URL" "$DIR"
fi
as_user git -C "$DIR" cat-file -e "$DOCKSIDE_COMMIT^{commit}" \
  || stop "the version $DOCKSIDE_COMMIT of Dockside is not to be had from $DOCKSIDE_URL"
as_user git -C "$DIR" checkout -q -B main "$DOCKSIDE_COMMIT"
[ -f "$DIR/app/index.html" ] || stop "$DIR has no app/index.html"
say "Dockside $(as_user git -C "$DIR" rev-parse --short HEAD) is in $DIR"

if [ "$ROOT" = 0 ]; then
  # (the user may read the site, not write it: is it right as it is?)
  WANT="$(mktemp)"
  trap 'rm -f "$WANT"' EXIT
  edit_site add "$WANT"
  if ! cmp -s "$WANT" "$SITE"; then
    echo "The web server needs other lines for Dockside: sudo $0" >&2
    exit 3
  fi
  say "The web server serves it as it is"
  exit 0
fi
edit_site add "$SITE.dockside"
install_site
say "Open http://<name of the printer>.local/dockside/ in a browser"
