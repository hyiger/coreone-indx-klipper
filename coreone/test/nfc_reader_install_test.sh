#!/bin/bash
# coreone/host/nfc-reader.sh: what install does as root, and what remove
# takes away, with stand-ins for apt-get, dpkg, systemctl and the user.
# Needs no root, no reader and no network.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/../host/nfc-reader.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

ok()   { echo "ok   $*"; }
fail() { echo "FAIL $*"; cat "$TMP/out.txt" 2> /dev/null || true; exit 1; }

mkdir "$TMP/bin" "$TMP/rules.d"
export CALLS="$TMP/calls.txt" NFC_READER_RULE="$TMP/rules.d/60.rules" \
       FILAMENT_DB_BRIDGE_UNIT="$TMP/bridge.service" GROUPS_OF="someone plugdev" \
       AS=0 PCSCD="" LIBCCID=""
for NAME in apt-get usermod systemctl; do
  printf '#!/bin/sh\necho "%s $*" >> "$CALLS"\n' "$NAME" > "$TMP/bin/$NAME"
done
# (as Debian's: nothing and an error for a package that was never there)
cat > "$TMP/bin/dpkg-query" <<'EOS'
#!/bin/sh
for P; do :; done
case "$P" in pcscd) S="$PCSCD" ;; libccid) S="$LIBCCID" ;; *) S="" ;; esac
[ -n "$S" ] || exit 1
printf '%s' "$S"
EOS
# (it knows a package also after it was removed)
printf '#!/bin/sh\n[ -n "$PCSCD$LIBCCID" ]\n' > "$TMP/bin/dpkg"
cat > "$TMP/bin/id" <<'EOS'
#!/bin/sh
case "$*" in
  -u) echo "$AS" ;;
  "-u someone") echo 1000 ;;
  "-nG someone") echo "$GROUPS_OF" ;;
  *) exit 1 ;;
esac
EOS
chmod +x "$TMP/bin/"*
NFC() { : > "$CALLS"; env -u SUDO_USER PATH="$TMP/bin:$PATH" "$SCRIPT" "$@" > "$TMP/out.txt" 2>&1; }
calls() { tr '\n' ';' < "$CALLS"; }

# Who may run it, and for whom
! AS=1000 NFC install --user someone || fail "install without root"
grep -q "needs root" "$TMP/out.txt" || fail "install without root: no word of it"
! NFC install || fail "install for nobody"
! NFC install --user root || fail "install for root"
! NFC install --user nobody-here || fail "install for a user that is not there"
! NFC install --what || fail "an option that it does not know"
! NFC || fail "nothing at all"
[ -z "$(calls)" ] && [ -z "$(ls "$TMP/rules.d")" ] || fail "something was done: $(calls)"
ok "install needs root and a user, and does nothing else before"

# A new Raspberry Pi, without the bridge
NFC install --user someone || fail "install"
[ "$(calls)" = "apt-get update -q;apt-get install -y -q --no-install-recommends pcscd libccid;systemctl enable --now pcscd.socket;" ] \
  || fail "install did: $(calls)"
grep -q "filament-db.sh install" "$TMP/out.txt" || fail "no word of the bridge that is not there"
[ "$(ls "$TMP/rules.d")" = 60.rules ] || fail "the rule: $(ls "$TMP/rules.d")"
[ "$(stat -c '%a' "$NFC_READER_RULE" 2> /dev/null || stat -f '%Lp' "$NFC_READER_RULE")" = 644 ] \
  || fail "the rule is not readable for polkitd"
ok "install: the packages, the right and the service"

# The rule, as polkitd reads it: these two actions, this group, nothing else
if command -v node > /dev/null; then
  cat > "$TMP/rule.js" <<'EOS'
let rule = null;
const polkit = {addRule: f => { rule = f; }, Result: {YES: "yes"}};
eval(require("fs").readFileSync(process.argv[2], "utf8"));
const ask = (id, group) => rule({id}, {isInGroup: g => g === group});
const P = "org.debian.pcsc-lite.";
const got = [[P + "access_pcsc", "plugdev"], [P + "access_card", "plugdev"],
             [P + "access_card", "users"],
             ["org.freedesktop.systemd1.manage-units", "plugdev"]]
    .map(([id, group]) => ask(id, group) === "yes").join();
if (got !== "true,true,false,false") { console.log(got); process.exit(1); }
EOS
  node "$TMP/rule.js" "$NFC_READER_RULE" > "$TMP/out.txt" 2>&1 || fail "the rule"
  ok "the rule lets that group use a reader, and nothing more"
fi

# Again, with all of it there: nothing is downloaded, and the bridge starts
# again.  A user that is not in the group gets into it
touch "$FILAMENT_DB_BRIDGE_UNIT"
IS="install ok installed"
PCSCD="$IS" LIBCCID="$IS" GROUPS_OF="someone dialout plugdevs" NFC install --user someone || fail "install, again"
[ "$(calls)" = "usermod -a -G plugdev someone;systemctl enable --now pcscd.socket;systemctl restart filament-db-bridge;" ] \
  || fail "install, again, did: $(calls)"
ok "install, again: no download, the group, and the bridge is started again"

# Removed since, and their settings are still there: they are installed again.
# So too with one of the two
GONE="deinstall ok config-files"
for STATES in "$GONE|$GONE" "$IS|$GONE" "$GONE|$IS" "$IS|"; do
  PCSCD="${STATES%|*}" LIBCCID="${STATES#*|}" NFC install --user someone || fail "install after '$STATES'"
  [ "$(calls)" = "apt-get update -q;apt-get install -y -q --no-install-recommends pcscd libccid;systemctl enable --now pcscd.socket;systemctl restart filament-db-bridge;" ] \
    || fail "install after '$STATES' did: $(calls)"
done
ok "install after the packages were removed: they are installed again"

# remove: the right alone
touch "$TMP/rules.d/other.rules"
NFC remove || fail "remove"
[ "$(ls "$TMP/rules.d")" = other.rules ] && [ -z "$(calls)" ] || fail "remove did: $(calls)$(ls "$TMP/rules.d")"
ok "remove takes the right away, and nothing else"

NFC --help && grep -q "sudo coreone/host/nfc-reader.sh install" "$TMP/out.txt" || fail "--help"
echo "PASSED"
