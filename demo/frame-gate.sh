#!/usr/bin/env bash
set -euo pipefail
DEMO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -B "$DEMO_DIR/gate/frame_gate.py" --media "$DEMO_DIR/../docs/media" "$@"
