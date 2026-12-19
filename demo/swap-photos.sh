#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
    echo 'Usage: demo/swap-photos.sh (import inbox replacements, validate notes, recapture photo IDs in en/ja)'
    exit 0
fi
[[ $# == 0 ]] || exit 2
# Read-only preflight: require P1, P1J and P3–P7; reject stray files and placeholders.
python3 "$DEMO_DIR/capture/photo_import.py" layout
mkdir -p "$DEMO_DIR/photos-inbox"
selected="$(python3 "$DEMO_DIR/capture/photo_import.py" check)"
photo_ids="$(python3 "$DEMO_DIR/capture/ids.py" photo)"
python3 "$DEMO_DIR/capture/run.py" --ids "$photo_ids" --langs en,ja --matrix > /dev/null
if [[ -n "$selected" ]]; then
    require_env
    mkdir -p "$DEMO_DIR/.data" "$DEMO_DIR/photos"
    staging="$(mktemp -d "$DEMO_DIR/.data/photo-input.XXXXXX")"
    cleanup() { rm -rf -- "$staging"; }
    trap cleanup EXIT
    python3 "$DEMO_DIR/capture/photo_import.py" prepare \
        --archive "$DEMO_DIR/.data/photo-originals" --staging "$staging"
    compose run --rm --no-deps --pull never --entrypoint python \
        -v "$staging:/photo-input:ro" -v "$DEMO_DIR/photos:/photos-out:rw" \
        capture /capture/photo_import.py sanitize --photos /photos-out
    python3 "$DEMO_DIR/capture/photo_import.py" verify
    echo '写真の取り込みは完了しています。'
else
    echo 'inbox に差し替えはありません。取り込み済み写真を使います。'
fi
if ! python3 "$DEMO_DIR/capture/notes.py" --langs en,ja; then
    echo '写真は取り込み済みです。ノートの文を書き起こして notes.json を更新してください' >&2
    exit 3
fi
"$DEMO_DIR/make-media.sh" --ids "$photo_ids" --langs en,ja
cat <<'MESSAGE'
写真 id の再撮影が完了しました。
注意: demo/out/preview/ の仮素材は残っています。公開素材として使わないでください。
photo id 以外の stale は python3 demo/stale-ids.py で別途確認してください。
MESSAGE
