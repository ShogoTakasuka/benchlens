#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
case "${1:-}" in
    --help|-h) echo 'Usage: demo/reset-app.sh [--noai] (also reset/start the isolated no-AI service)'; exit 0 ;;
    ''|--noai) [[ $# -le 1 ]] || exit 2 ;;
    *) echo 'Usage: demo/reset-app.sh [--noai]' >&2; exit 2 ;;
esac
require_env
services=(benchlens)
[[ "${1:-}" != --noai ]] || services+=(benchlens-noai)
volumes=(app-data llm-homes)
[[ "${1:-}" != --noai ]] || volumes+=(app-data-noai)
compose rm -sf "${services[@]}"
for suffix in "${volumes[@]}"; do
    volume="benchlens-demo_$suffix"
    [[ "$volume" == benchlens-demo_* ]] || exit 1
    if docker volume inspect "$volume" >/dev/null 2>&1; then
        [[ "$(docker volume inspect --format '{{index .Labels "com.docker.compose.project"}}' "$volume")" == benchlens-demo ]]
        [[ "$(docker volume inspect --format '{{index .Labels "com.docker.compose.volume"}}' "$volume")" == "$suffix" ]]
        docker volume rm "$volume"
    fi
done
compose up -d --no-build --wait --wait-timeout 180 "${services[@]}"
