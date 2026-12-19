#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
    echo 'Usage: demo/make-placeholders.sh (requires env and a built capture image; no app startup)'
    exit 0
fi
[[ $# == 0 ]] || exit 2
require_env
mkdir -p "$DEMO_DIR/placeholders"
compose run --rm --no-deps --pull never --entrypoint python \
    -v "$DEMO_DIR/placeholders:/placeholders-out:rw" capture /placeholders/make_placeholders.py --output /placeholders-out
# All seven JPEGs (including P1J) were Noto-checked by the renderer.
# Hash computation uses precisely the import sanitizer; publish JSON only on success.
hashes="$(mktemp "$DEMO_DIR/placeholders/.sha256.XXXXXX")"
cleanup() { rm -f -- "$hashes"; }
trap cleanup EXIT
compose run --rm --no-deps --pull never --entrypoint python \
    capture /capture/photo_import.py placeholder-hashes > "$hashes"
mv "$hashes" "$DEMO_DIR/placeholders/sha256.json"
python3 "$DEMO_DIR/capture/make_notes.py" --placeholders
