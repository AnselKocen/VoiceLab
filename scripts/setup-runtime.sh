#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPYCACHEPREFIX="$ROOT/.runtime/pycache"
exec /usr/bin/python3 "$ROOT/scripts/install_runtime.py"
