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
# A whole image for that place in the flash?  (An image that was cut short
# gets a BBF that looks right otherwise: its SHA is of what is there.)
python3 "$HERE/firmware_image.py" "$BIN"

PY="$BUDDY/.venv/bin/python"
[ -x "$PY" ] || PY=python3

if ! "$PY" -c 'import ecdsa' 2>/dev/null; then
  echo "ERROR: $PY lacks the 'ecdsa' package that utils/pack_fw.py needs." >&2
  echo "  Set up a venv at the repo root:" >&2
  echo "    python3 -m venv .venv && .venv/bin/pip install -r coreone/requirements.txt" >&2
  exit 1
fi

# Packed next to the image, and put in its place once it is verified: a BBF
# that is there stays as it was when anything goes wrong.  (pack_fw.py writes
# <image>.bbf next to its input.)
BBF="${BIN%.bin}.bbf"
WORK="$(mktemp -d "$(dirname "$BIN")/.pack-bbf.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
cp "$BIN" "$WORK/image.bin"
echo "Packing $BIN"
"$PY" "$BUDDY/utils/pack_fw.py" "$WORK/image.bin" \
    --version "$VERSION" \
    --printer-type 7 --printer-version "$PRINTER_VERSION" --printer-subversion 0 \
    --no-sign

# Self-verify the packed BBF against the bootloader contract (vector base @0x08020200,
# SHA over header+firmware, printer type 7, the printer version asked for). Fails loud rather than letting a silently
# bad BBF (wrong variant built, stale SHA) reach a flash attempt.
echo "=== verifying BBF ==="
python3 "$HERE/verify-bbf.py" "$WORK/image.bbf" "$PRINTER_VERSION"
mv "$WORK/image.bbf" "$BBF"
echo "BBF: $BBF"
