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
wine "$TEST/python/python.exe" -I -X utf8 "$WIN_ROOT\\scripts\\windows\\smoke.py" "$WIN_ROOT"
if [[ "${O2N_TEST_GUI:-0}" = 1 ]]; then
    SCRIPT="$ROOT/build/windows/gui-smoke.txt"
    printf 'wait 1500\nshot windows\nquit\n' > "$SCRIPT"
    export O2N_UI_SCRIPT="$(winepath -w "$SCRIPT")"
    export O2N_UI_SHOTS="$(winepath -w "$ROOT/build/windows")"
    rm -f "$ROOT/build/windows/windows.ppm"
    if [[ "${O2N_TEST_SOFTWARE:-0}" = 1 ]]; then
        # Force the packaged native Mesa driver under Wine, and make the
        # first system-driver probe fail to exercise automatic fallback.
        export WINEDLLOVERRIDES="opengl32=n,b"
        export SDL_OPENGL_LIBRARY='Z:\o2n-missing-opengl-driver.dll'
    fi
    timeout 60s wine "$TEST/Ounce2NX.exe" > "$ROOT/build/windows/gui-smoke.log" 2>&1
    if [[ "${O2N_TEST_SOFTWARE:-0}" = 1 ]]; then
        grep -q 'sdl: GL Renderer: llvmpipe' "$ROOT/build/windows/gui-smoke.log"
    fi
    test -s "$ROOT/build/windows/windows.ppm"
    echo "Windows GUI startup, screenshot and exit: OK"
fi
