#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
umask 077
mkdir -p "$DEMO_DIR/.data" "$DEMO_DIR/out" "$REPO_DIR/docs/media/en" "$REPO_DIR/docs/media/ja"

# The requested probe must not implicitly pull an image before measuring.
docker image inspect elabftw/elabimg:6.1.0 >/dev/null 2>&1 || {
    echo 'The preloaded eLabFTW 6.1.0 image is missing; cannot measure safely.' >&2
    exit 1
}
# This runs before any build/pull. Failure to measure also stops the run.
free_bytes="$(docker run --rm --entrypoint df elabftw/elabimg:6.1.0 -h / | awk '
    NR==2 {
        value=$4; unit=substr(value,length(value),1); number=value+0
        factor=1
        if (unit=="K") factor=1024
        else if (unit=="M") factor=1024^2
        else if (unit=="G") factor=1024^3
        else if (unit=="T") factor=1024^4
        else if (value !~ /^[0-9]+$/) exit 1
        printf "%.0f\n", number*factor
    }')"
[[ "$free_bytes" =~ ^[0-9]+$ ]] || { echo 'Cannot measure Docker free space.' >&2; exit 1; }
(( free_bytes >= 10000000000 )) || { echo 'Docker free space is below 10 GB; stopped.' >&2; exit 1; }

if [[ ! -e "$ENV_FILE" ]]; then
    # tools:genkey is assumed to print one 136-hex-character key (Defuse key, "def0000..." hex; checked at 6.0.9 on 2026-11-26), optionally
    # wrapped in a SECRET_KEY= assignment, quotes, ANSI color, or CLI prose.
    # Require exactly one whole 136-hex token; never save the surrounding text.
    raw_key="$(docker run --rm --entrypoint /elabftw/bin/init elabftw/elabimg:6.1.0 tools:genkey)"
    export DEMO_RAW_KEY="$raw_key"
    python3 "$DEMO_DIR/seed/create_env.py" "$ENV_FILE"
    unset DEMO_RAW_KEY raw_key
fi
require_env
compose up -d --wait --wait-timeout 240 mysql elabftw-demo
compose --profile capture build benchlens capture
