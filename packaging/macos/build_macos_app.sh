#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

python3 scripts/build_icons.py
python3 scripts/build_lisa_rig.py

mkdir -p dist build/pyinstaller_mac
pyinstaller --noconfirm --clean \
  --distpath "$ROOT/dist" \
  --workpath "$ROOT/build/pyinstaller_mac" \
  packaging/macos/lisa_macos.spec

if [ ! -d "$ROOT/dist/LISA.app" ]; then
  echo "Expected macOS bundle missing: $ROOT/dist/LISA.app" >&2
  exit 1
fi

"$ROOT/dist/LISA.app/Contents/MacOS/LISA" --smoke-test --data-dir "$ROOT/build/mac_smoke"
echo "Built and verified macOS app bundle: $ROOT/dist/LISA.app"
