#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
require_env
[[ $# == 1 && ( "$1" == en || "$1" == ja ) ]] || { echo "Usage: seed.sh en|ja" >&2; exit 2; }
lang="$1"
python3 "$DEMO_DIR/seed/render.py" "$ENV_FILE" "$DEMO_DIR/.data/populate.yml" "$lang"
# read_only root: stdin -> private file on /run/elabftw (inside PHP open_basedir), with cleanup on failure.
# No bind-mounted credentials, compose cp, or write into the image filesystem.
compose exec -T elabftw-demo sh -eu -c '
    umask 077
    mkdir -p /run/elabftw
    file=$(mktemp /run/elabftw/benchlens-populate.XXXXXX)
    trap '\''rm -f "$file"'\'' EXIT HUP INT TERM
    cat > "$file"
    /elabftw/bin/init db:populate -y "$file"
' < "$DEMO_DIR/.data/populate.yml"
compose exec -T mysql sh -eu -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql --default-character-set=utf8mb4 -u "$MYSQL_USER" "$MYSQL_DATABASE"' < "$DEMO_DIR/seed/fix-owners.sql"
# Only whitelisted language literals reach this demo-only SQL client.
if [[ "$lang" == ja ]]; then user_lang=ja_JP; else user_lang=en_GB; fi
compose exec -T mysql sh -eu -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql --default-character-set=utf8mb4 -u "$MYSQL_USER" "$MYSQL_DATABASE"' <<SQL
UPDATE users SET lang = '$user_lang' WHERE email = 'demo@example.org';
SQL
compose run --rm --no-deps --entrypoint python capture /seed/verify.py "$lang"
