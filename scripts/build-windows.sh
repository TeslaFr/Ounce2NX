#!/usr/bin/env bash
# Local Linux -> Windows x64 build. Outputs stay in build/windows/.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/scripts/build-windows.py" "$@"
