#!/bin/bash
# Which release coreone/install.sh takes when it is not told one: the last
# that is published and has its firmware file.  With lists of releases as
# GitHub gives them, from a file.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# The function alone, out of the script
sed -n '/^last_release() {$/,/^}$/p' "$HERE/../install.sh" > "$TMP/last_release.sh"
grep -q "^last_release" "$TMP/last_release.sh"
# shellcheck disable=SC1091
. "$TMP/last_release.sh"
# shellcheck disable=SC2034  # (for last_release)
RELEASES_URL="file://$TMP/releases.json"

# release <tag> <draft> <prerelease> <firmware file: uploaded, starter or none>
release() {
  local ASSET=""
  [ "$4" = none ] || ASSET="{\"name\": \"coreone-indx-klipper-$1.bbf\", \"state\": \"$4\"},"
  echo "{\"tag_name\": \"$1\", \"draft\": $2, \"prerelease\": $3, \"assets\": [
    $ASSET {\"name\": \"notes.txt\", \"state\": \"uploaded\"}]}"
}
expect() {
  local WANT="$1" WHAT="$2" GOT
  shift 2
  (IFS=,; echo "[$*]") > "$TMP/releases.json"
  GOT="$(last_release)"
  [ "$GOT" = "$WANT" ] || { echo "FAIL $WHAT: '$GOT' and not '$WANT'"; exit 1; }
  echo "ok   $WHAT: ${GOT:-none}"
}
ONE="$(release v0.13.0-indx.1 false true uploaded)"
expect "" "no release"
expect v0.13.0-indx.1 "one, marked as a prerelease" "$ONE"
expect v0.13.0-indx.1 "a newer one that is a draft" \
  "$(release v0.13.0-indx.2 true true uploaded)" "$ONE"
expect v0.13.0-indx.1 "a newer one without a firmware file" \
  "$(release v0.13.0-indx.2 false false none)" "$ONE"
expect v0.13.0-indx.1 "a newer one whose file is not there yet" \
  "$(release v0.13.0-indx.2 false false starter)" "$ONE"
expect v0.13.0-indx.2 "... and once it is published with it" \
  "$ONE" "$(release v0.13.0-indx.2 false false uploaded)"
expect v0.13.0-indx.10 "ten is more than nine" \
  "$(release v0.13.0-indx.9 false false uploaded)" \
  "$(release v0.13.0-indx.10 false false uploaded)"
expect v0.14.0-indx.1 "a newer Klipper" \
  "$(release v0.13.0-indx.10 false false uploaded)" \
  "$(release v0.14.0-indx.1 false false uploaded)"
expect v0.13.0-indx.1 "a tag of another kind" \
  "$(release v9.0.0-core-one.1 false false uploaded)" "$ONE"
# No answer, and one that is none (too many requests)
rm "$TMP/releases.json"
! last_release 2> /dev/null || { echo "FAIL no answer is taken for no release"; exit 1; }
echo '{"message": "API rate limit exceeded"}' > "$TMP/releases.json"
! last_release 2> /dev/null || { echo "FAIL a refusal is taken for no release"; exit 1; }
echo "ok   no answer is an error"
echo "PASSED"
