#!/usr/bin/env bash
# Source only. All Docker Compose calls use these absolute, demo-only paths.
set -euo pipefail
DEMO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "$DEMO_DIR/.." && pwd)"
ENV_FILE="$DEMO_DIR/.data/env"
compose() {
    docker compose -p benchlens-demo -f "$DEMO_DIR/docker-compose.yml" --env-file "$ENV_FILE" "$@"
}
require_env() {
    [[ -s "$ENV_FILE" ]] || { echo 'Run demo/up.sh first.' >&2; exit 1; }
}
# Do not source .env or local deployment overrides.
