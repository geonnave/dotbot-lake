#!/bin/sh
# Check that swarmit-nsc/cmse_veneers.o matches the veneer addresses of a
# swarmit bootloader release (default: the version of the installed swarmit
# Python package, which is the release `dotbot device flash swarmit-sandbox`
# flashes). Needs curl and rust-nm (cargo-binutils + llvm-tools).
#
#   scripts/verify-veneers.sh            # the installed swarmit version
#   scripts/verify-veneers.sh 0.12.0     # an explicit release tag
set -e
cd "$(dirname "$0")/.."
TAG=${1:-$(.venv/bin/python -c 'import importlib.metadata as m; print(m.version("swarmit"))')}
BOARD=${BOARD:-dotbot-v3}
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
curl -sSfL -o "$TMP/bl.map" \
  "https://github.com/DotBots/swarmit/releases/download/$TAG/bootloader-$BOARD.map"
# Release map: "0x0000ff10  swarmit_keep_alive" (veneer address, no Thumb bit).
# Import library: absolute symbols with the Thumb bit set, cleared here.
# (Python, not awk: strtonum is GNU-only and this also runs on macOS.)
rust-nm swarmit-nsc/cmse_veneers.o > "$TMP/implib.nm"
python3 - "$TMP" <<'PY'
import re, sys
d = sys.argv[1]
rel = re.findall(r"^\s+0x(0000ff[0-9a-f]{2})\s+(swarmit_\w+)\s*$", open(f"{d}/bl.map").read(), re.M)
imp = re.findall(r"^([0-9a-f]{8}) A (swarmit_\w+)$", open(f"{d}/implib.nm").read(), re.M)
for name, rows in (("release.txt", [(int(a, 16), n) for a, n in rel]),
                   ("implib.txt", [(int(a, 16) & ~1, n) for a, n in imp])):
    with open(f"{d}/{name}", "w") as f:
        f.writelines(f"{a:08x} {n}\n" for a, n in sorted(rows, key=lambda r: r[1]))
PY
if diff -u "$TMP/release.txt" "$TMP/implib.txt"; then
  echo "OK: cmse_veneers.o matches swarmit $TAG bootloader-$BOARD ($(wc -l < "$TMP/implib.txt") veneers)"
else
  echo "MISMATCH: regenerate cmse_veneers.o from swarmit $TAG (sample/cmse_implib.a)" >&2
  exit 1
fi
