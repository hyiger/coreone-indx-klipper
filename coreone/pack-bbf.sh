#!/usr/bin/env bash
# Pack the built Klipper bin into an unsigned Core One BBF the Prusa bootloader
# can install via USB. See ../docs/klipper_flash_procedure.md (strategy C).
#   COREONE => --printer-type 7 --printer-version 1 --printer-subversion 0
# The bootloader of a Core One with INDX expects printer version 10 (as Prusa's
# COREONE_INDX firmware has it) and refuses version 1 with error #36611.  The image of
# "build.sh indx" is packed with it; for another image ask for it:
#   ./pack-bbf.sh out/klipper-indx.bin
#   PRINTER_VERSION=10 ./pack-bbf.sh
# pack_fw.py needs the `ecdsa` package. Prefer a repo-root .venv; fall back to
# system python3. Set up once with:
#   python3 -m venv .venv && .venv/bin/pip install -r coreone/requirements.txt
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUDDY="$(cd "$HERE/.." && pwd)"
BIN="${1:-$HERE/out/klipper.bin}"
VERSION="${FW_VERSION:-1.0.0+1}"
case "$(basename "$BIN")" in
  klipper-indx.bin) PRINTER_VERSION="${PRINTER_VERSION:-10}" ;;
  *)                PRINTER_VERSION="${PRINTER_VERSION:-1}" ;;
esac
PY="$BUDDY/.venv/bin/python"
[ -x "$PY" ] || PY=python3

if ! "$PY" -c 'import ecdsa' 2>/dev/null; then
  echo "ERROR: $PY lacks the 'ecdsa' package that utils/pack_fw.py needs." >&2
  echo "  Set up a venv at the repo root:" >&2
  echo "    python3 -m venv .venv && .venv/bin/pip install -r coreone/requirements.txt" >&2
  exit 1
fi

"$PY" "$BUDDY/utils/pack_fw.py" "$BIN" \
    --version "$VERSION" \
    --printer-type 7 --printer-version "$PRINTER_VERSION" --printer-subversion 0 \
    --no-sign

# pack_fw.py writes <bin-basename>.bbf next to the input
BBF="${BIN%.bin}.bbf"
echo "BBF: $BBF"

# Self-verify the packed BBF against the bootloader contract (vector base @0x08020200,
# SHA over header+firmware, printer type 7, the printer version asked for). Fails loud rather than letting a silently
# bad BBF (wrong variant built, stale SHA) reach a flash attempt.
echo "=== verifying BBF ==="
python3 "$HERE/verify-bbf.py" "$BBF" "$PRINTER_VERSION"
