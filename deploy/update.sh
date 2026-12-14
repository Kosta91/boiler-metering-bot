#!/usr/bin/env bash
# Update a server deployment: back up the database, pull the code, rebuild and
# restart the bot. Run it from anywhere on the server:
#
#   /root/boiler-metering-bot/deploy/update.sh
#
# Environment:
#   BACKUP_DIR    where database dumps are kept (default: ~/backups)
#   BACKUP_KEEP   how many newest dumps to keep (default: 14)
set -euo pipefail

# Source files must stay readable for the non-root user in the container.
umask 022

cd "$(dirname "$0")/.."

BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
BACKUP_KEEP="${BACKUP_KEEP:-14}"

if [ ! -f .env ]; then
    echo "No .env here: copy .env.example to .env and fill it in first." >&2
    exit 1
fi

if [ -n "$(git status --porcelain)" ]; then
    echo "The checkout has local changes; refusing to update:" >&2
    git status --short >&2
    exit 1
fi

before="$(git rev-parse --short HEAD)"

# A dump is taken before every update: schema upgrades run on start-up.
if docker compose ps --status running --services 2>/dev/null | grep -qx db; then
    dump="$BACKUP_DIR/boiler-$(date +%Y%m%d-%H%M%S)-$before.sql.gz"
    # The restrictive umask is confined to this subshell. If it leaked into
    # "git pull", updated source files would become unreadable for the
    # non-root user inside the container and the bot would not start.
    (
        umask 077
        mkdir -p "$BACKUP_DIR"
        docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' | gzip > "$dump"
    )
    echo "Backup: $dump ($(du -h "$dump" | cut -f1))"
    # Rotate: keep only the newest dumps written by this script
    ls -1t "$BACKUP_DIR"/boiler-*.sql.gz 2>/dev/null | tail -n +"$((BACKUP_KEEP + 1))" | xargs -r rm -f
else
    echo "Database is not running: skipping the backup (first start?)."
fi

git pull --ff-only
after="$(git rev-parse --short HEAD)"

docker compose up -d --build

# The update counts as done only when the bot reports healthy, i.e. it has
# started and reached both the database and Telegram (see bot/health.py). A
# container that fails on start-up never gets there.
hide_token() { sed -E 's/[0-9]{8,}:[A-Za-z0-9_-]{30,}/<token>/g'; }
bot_health() {
    local id
    id="$(docker compose ps -q bot 2>/dev/null)"
    [ -n "$id" ] && docker inspect --format '{{.State.Health.Status}}' "$id" 2>/dev/null
}
started=""
for _ in $(seq 1 30); do
    sleep 4
    if [ "$(bot_health || true)" = healthy ]; then
        started=yes
        break
    fi
done

docker compose ps --format '{{.Service}}: {{.Status}}'
if [ -z "$started" ]; then
    docker compose logs --tail 30 bot 2>&1 | hide_token >&2
    echo "### FAILED: the bot did not start ($before -> $after). Database dump: ${dump:-none}" >&2
    exit 1
fi
docker compose logs --tail 2 bot 2>&1 | hide_token

echo "### Done: $before -> $after"
