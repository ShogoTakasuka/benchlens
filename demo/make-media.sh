#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
# Only expose selection flags; --help/--list must never start Docker.
for argument in "$@"; do
    case "$argument" in
        -h|--help)
            echo 'Usage: ./demo/make-media.sh [--ids connect,...] [--langs en,ja] [--check] [--allow-env-change] [--fix]'
            echo 'Ollama is the configured default; only ai-off disabled stills use benchlens-noai.'
            echo 'ai-off also resets/starts benchlens-noai (reset-app.sh --noai).'
            echo '--fix lets the GIF gate remove failing frames and continue after a clean recheck.'
            echo 'Placeholder captures remain in demo/out/preview and are not inserted.'
            exit 0 ;;
        --list|--matrix)
            echo 'Use python3 demo/capture/run.py --list / --matrix instead.' >&2
            exit 2 ;;
    esac
done
# Keep argparse's existing validation of unknown arguments and selectors.
check=0
allow=0
fix=0
selectors=(--matrix)
for argument in "$@"; do
    case "$argument" in
        --check) check=1 ;;
        --allow-env-change) allow=1 ;;
        --fix) fix=1 ;;
        *) selectors+=("$argument") ;;
    esac
done
matrix="$(python3 "$DEMO_DIR/capture/run.py" "${selectors[@]}")"
# Host-only notes validation must precede every Docker call, including inspection.
if (( ! check )); then
    note_langs="$(awk '{print $2}' <<< "$matrix" | LC_ALL=C sort -u | paste -sd, -)"
    python3 "$DEMO_DIR/capture/notes.py" --langs "$note_langs"
fi
# Must precede every Docker call, including read-only inspection.
app_tree="$(python3 "$DEMO_DIR/app_tree.py")"
mkdir -p "$DEMO_DIR/out"
# A private file prevents a failed probe from reusing earlier JSON.
current_env="$(mktemp "$DEMO_DIR/out/capture-env.XXXXXX")"
matrix_file="$(mktemp "$DEMO_DIR/out/capture-matrix.XXXXXX")"
cleanup() { rm -f -- "$current_env" "$matrix_file"; }
trap cleanup EXIT
printf '%s\n' "$matrix" > "$matrix_file"
baseline="$REPO_DIR/docs/media/capture-env.json"
probe_env() {
    compose run --rm --no-deps --pull never --entrypoint python capture /capture/envinfo.py > "$current_env"
    local elab_container
    elab_container="$(compose ps -q elabftw-demo)" || elab_container=""
    local compare_args=(compare "$current_env" "$baseline" --elab-container "$elab_container")
    if (( allow && ! check )); then compare_args+=(--allow-env-change); fi
    python3 "$DEMO_DIR/capture_env.py" "${compare_args[@]}"
}
if (( check )); then
    # No build, pull, seed, reset, or service startup in check mode.
    # Compose's default build image name for this explicit project/service.
    docker image inspect benchlens-demo-capture >/dev/null 2>&1 || {
        echo 'Capture image benchlens-demo-capture is missing; build it before --check.' >&2
        exit 2
    }
    require_env
    probe_env
    exit 0
fi

snapshot() {
    # Read-only inspection of running containers: ID/name/StartedAt only.
    # No production names, credentials, networks, volumes, or logs are queried.
    local id project ids
    docker ps --no-trunc --format '{{.ID}} {{.Names}}' || return 1
    ids="$(docker ps -q --no-trunc)" || return 1
    for id in $ids; do
        project="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$id")" || return 1
        if [[ "$project" != benchlens-demo ]]; then
            docker inspect --format '{{.Id}} {{.Name}} {{.State.StartedAt}}' "$id" || return 1
        fi
    done | LC_ALL=C sort
}
# Keep the full docker ps and a comparable non-demo ID/start-time section.
record() {
    snapshot > "$1" || return 1
    sed -n '/^[0-9a-f]\{64\} \//p' "$1" > "$1.compare"
}
after() {
    local status=$?
    trap - EXIT
    if ! record "$DEMO_DIR/out/prod-check-after.txt"; then status=1; fi
    if ! diff -u "$DEMO_DIR/out/prod-check-before.txt.compare" "$DEMO_DIR/out/prod-check-after.txt.compare" > "$DEMO_DIR/out/prod-check.diff"; then
        echo 'Non-demo container IDs/start times changed; inspect demo/out/prod-check.diff.' >&2
        status=1
    fi
    cleanup
    exit "$status"
}
record "$DEMO_DIR/out/prod-check-before.txt"
trap after EXIT
"$DEMO_DIR/up.sh"
# up.sh builds capture; inspect it once before any seed/capture.
probe_env
cp "$current_env" "$DEMO_DIR/out/capture-env-current.json"
# Each reset starts BenchLens. Warm the host Ollama once before the matrix.
python3 "$DEMO_DIR/check-ai.py" warmup
frame_gate_args=()
while read -r ident lang; do
    # Every command inside this loop must not read the loop's stdin (the matrix).
    "$DEMO_DIR/seed.sh" "$lang" < /dev/null
    if [[ "$ident" == ai-off ]]; then
        "$DEMO_DIR/reset-app.sh" --noai < /dev/null
    else
        "$DEMO_DIR/reset-app.sh" < /dev/null
    fi
    # HealthResponse.version, queried inside BenchLens without publishing a port.
    app_version="$(compose exec -T benchlens python -c 'import json, urllib.request; print(json.load(urllib.request.urlopen("http://localhost:8081/health", timeout=30))["version"])' < /dev/null)"
    version="$app_version / tree ${app_tree:0:12}"
    compose run --rm --no-deps -e "DEMO_APP_VERSION=$version" -e "DEMO_DEBUG=${DEMO_DEBUG:-0}" capture --ids "$ident" --langs "$lang" < /dev/null
    # Use this take's declared outputs, never stale or unselected GIFs.
    gate_files="$(python3 -B - "$DEMO_DIR/out/capture-report.json" "$ident" "$lang" "$REPO_DIR" <<'PYFILES'
import json
from pathlib import Path
import sys
report, ident, lang, root = sys.argv[1:]
entry = next(r for r in json.loads(Path(report).read_text()) if (r['id'], r['lang']) == (ident, lang))
base = Path(root) / ('demo/out/preview' if entry['preview'] else 'docs/media') / lang
for name in entry['files']:
    if name.endswith('.gif'):
        print(base / name)
PYFILES
)"
    while IFS= read -r gate_file; do
        if [[ -n "$gate_file" ]]; then frame_gate_args+=(--only "$gate_file"); fi
    done <<< "$gate_files"
done <<< "$matrix"
# Last visual gate for every GIF produced in this matrix, including previews.
# Repair is opt-in. A clean gate (including a successful repair/recheck)
# continues with the safety check, insertion and baseline publication.
if (( ${#frame_gate_args[@]} )); then
    if (( fix )); then frame_gate_args+=(--fix); fi
    "$DEMO_DIR/frame-gate.sh" "${frame_gate_args[@]}" < /dev/null
fi
# Complete the existing non-demo safety check before publishing a new baseline.
trap - EXIT
if ! record "$DEMO_DIR/out/prod-check-after.txt"; then cleanup; exit 1; fi
if ! diff -u "$DEMO_DIR/out/prod-check-before.txt.compare" "$DEMO_DIR/out/prod-check-after.txt.compare" > "$DEMO_DIR/out/prod-check.diff"; then
    echo 'Non-demo container IDs/start times changed; inspect demo/out/prod-check.diff.' >&2
    cleanup
    exit 1
fi
trap cleanup EXIT
python3 "$DEMO_DIR/capture/insert_media.py" --public-matrix "$matrix_file"
if [[ ! -s "$matrix_file" ]]; then
    echo 'preview のため環境の基準と MEDIA.md も更新しない'
    exit 0
fi
while read -r ident lang; do
    python3 "$DEMO_DIR/capture/insert_media.py" --id "$ident" --lang "$lang" < /dev/null
done < "$matrix_file"
publish_args=(publish "$current_env" "$baseline" --matrix "$matrix_file")
if (( allow )); then publish_args+=(--allow-env-change); fi
python3 "$DEMO_DIR/capture_env.py" "${publish_args[@]}"
