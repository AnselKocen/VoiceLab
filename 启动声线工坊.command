#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
if [ ! -x "$ROOT/dist/声线工坊.app/Contents/MacOS/VoiceLab" ]; then
  /bin/bash "$ROOT/scripts/build-app.sh"
fi
open "$ROOT/dist/声线工坊.app"
