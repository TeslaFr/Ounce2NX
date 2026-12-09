#!/usr/bin/env bash
# Test in a dedicated Wine prefix; does not touch ~/.wine.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG="$(realpath "${1:-$ROOT/build/windows/Ounce2NX-windows-x86_64}")"
command -v wine >/dev/null || { echo "Install Wine: sudo pacman -S --needed wine" >&2; exit 1; }
export WINEPREFIX="$ROOT/build/windows/wine-prefix" WINEDEBUG=-all
TEST="$ROOT/build/windows/smoke/Ounce2NX test é"
mkdir -p "$(dirname "$TEST")"
# A copy exercises relocation, including spaces and non-ASCII paths.
python3 - "$PKG" "$TEST" <<'PY'
from pathlib import Path
import shutil, sys
src, dst = map(Path, sys.argv[1:])
if not (src / "Ounce2NX.exe").is_file():
    sys.exit("No Windows package at " + str(src))
if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(src, dst)
PY
wineboot -u > "$ROOT/build/windows/wineboot.log" 2>&1
WIN_ROOT="$(winepath -w "$TEST")"
SCRIPT="$(winepath -w "$ROOT/scripts/windows/smoke.py")"
PY="$TEST/share/ounce2nx/payload/python/python.exe"
wine "$PY" -I -X utf8 "$SCRIPT" "$WIN_ROOT"
if [[ "${O2N_TEST_GUI:-0}" = 1 ]]; then
    if [[ "${O2N_TEST_SOFTWARE:-0}" = 1 ]]; then
        export WINEDLLOVERRIDES="opengl32=n,b"
    fi
    ARGS=()
    if [[ "${O2N_TEST_SOFTWARE:-0}" = 1 ]]; then ARGS+=(--software); fi
    GUI="$(winepath -w "$ROOT/scripts/windows/gui_smoke.py")"
    OUT="$(winepath -w "$ROOT/build/windows/gui-checks")"
    wine "$PY" -I -X utf8 "$GUI" "$WIN_ROOT" --out "$OUT" "${ARGS[@]}"
fi
