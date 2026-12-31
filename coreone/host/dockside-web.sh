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
# (the page sends the commands of the macros as they are at this version:
# Dockside v0.2.0.  The commit and not the tag, which could be moved)
DOCKSIDE_COMMIT="dcad3590207584a319d7d1b645af481b26a253af"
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
in_dir() { as_user git -C "$DIR" "$@"; }

# A checkout can be cut off, by a full card, Ctrl-C or no power.  As in
# install.sh, which says more of it: it is noted in .git until all of it is on
# the card (the commit of before, and the one that it goes to)
MARK="$DIR/.git/coreone-checkout"
cut_off() {
  local CHANGED ITS
  WAS="" GOAL=""
  [ ! -e "$MARK" ] || read -r WAS GOAL < "$MARK" || true
  [ -n "$GOAL" ] || return 1
  case "$(in_dir rev-parse HEAD)" in "$WAS"|"$GOAL") ;; *) return 1 ;; esac
  CHANGED="$(in_dir diff --name-only --no-renames HEAD -- \
             && in_dir diff --name-only --no-renames --cached HEAD --)" \
    && ITS="$(in_dir diff --name-only --no-renames "$WAS" "$GOAL" --)" || return 1
  [ -z "$(comm -23 <(printf '%s\n' "$CHANGED" | sort -u) <(printf '%s\n' "$ITS" | sort))" ]
}
note() {
  echo "$1 $2" | as_user tee "$MARK.new" > /dev/null
  as_user mv "$MARK.new" "$MARK"
  sync
}
# check_out <commit> [-f], after its note
check_out() {
  # shellcheck disable=SC2015  # (stop is for either)
  in_dir checkout -q "${@:2}" -B main "$1" && in_dir diff --quiet HEAD -- \
    || stop "only a part of Dockside's new files is there. If the card is full, delete old print files in Mainsail (G-Code Files). Then run this again: it finishes it"
  sync
  as_user rm -f "$MARK"
}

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

HALF=0 FIRST=0
if [ -e "$DIR" ]; then
  [ -d "$DIR/.git" ] || stop "$DIR is there and is no checkout of Dockside"
  if [ ! -e "$DIR/.git/index" ]; then
    FIRST=1         # (git clone was cut off)
  elif cut_off; then
    HALF=1
    say "The last update of Dockside was cut off. This one finishes it first"
  else
    [ -z "$(in_dir status --porcelain --untracked-files=no)" ] \
      || stop "files in $DIR were changed by hand ('git status' there lists them)"
    as_user rm -f "$MARK"
  fi
  in_dir fetch -q "$DOCKSIDE_URL" main
  # (as install.sh for ~/klipper: the checkout below takes main off them.
  # FETCH_HEAD: what was fetched just now, which is under no name here)
  [ -z "$(in_dir log --oneline -n 1 HEAD --branches --not --remotes --tags FETCH_HEAD)" ] \
    || stop "there are commits in $DIR that are nowhere else: they would be lost"
else
  # (its files come below: git leaves half of them when the card is full)
  as_user git clone -q --no-checkout "$DOCKSIDE_URL" "$DIR"
  FIRST=1
fi
in_dir cat-file -e "$DOCKSIDE_COMMIT^{commit}" \
  || stop "the version $DOCKSIDE_COMMIT of Dockside is not to be had from $DOCKSIDE_URL"
# (a git that was killed leaves its lock)
if [ -e "$DIR/.git/index.lock" ]; then
  ! pgrep -x git > /dev/null || stop "git is at work in $DIR. Wait a minute, then run this again"
  as_user rm -f "$DIR/.git/index.lock"
fi
if [ "$FIRST" = 1 ]; then
  in_dir reset -q --soft "$DOCKSIDE_COMMIT"
  note "$(in_dir hash-object -t tree /dev/null)" "$DOCKSIDE_COMMIT"
  check_out "$DOCKSIDE_COMMIT" -f
else
  [ "$HALF" = 0 ] || check_out "$GOAL" -f
  in_dir read-tree -m -u -n HEAD "$DOCKSIDE_COMMIT" \
    || stop "a file in $DIR is in the way of the new version (its name is above). Move it, then run this again"
  note "$(in_dir rev-parse HEAD)" "$DOCKSIDE_COMMIT"
  check_out "$DOCKSIDE_COMMIT"
fi
[ -f "$DIR/app/index.html" ] || stop "$DIR has no app/index.html"
say "Dockside $(in_dir rev-parse --short HEAD) is in $DIR"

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
