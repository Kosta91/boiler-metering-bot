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
    umask 077
    mkdir -p "$BACKUP_DIR"
    dump="$BACKUP_DIR/boiler-$(date +%Y%m%d-%H%M%S)-$before.sql.gz"
    docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' | gzip > "$dump"
    echo "Backup: $dump ($(du -h "$dump" | cut -f1))"
    # Rotate: keep only the newest dumps written by this script
    ls -1t "$BACKUP_DIR"/boiler-*.sql.gz 2>/dev/null | tail -n +"$((BACKUP_KEEP + 1))" | xargs -r rm -f
else
    echo "Database is not running: skipping the backup (first start?)."
fi

git pull --ff-only
after="$(git rev-parse --short HEAD)"

docker compose up -d --build

# Give the bot a moment to connect, then show that it is polling
sleep 8
docker compose ps --format '{{.Service}}: {{.Status}}'
docker compose logs --tail 3 bot | sed -E 's/[0-9]{8,}:[A-Za-z0-9_-]{30,}/<token>/g'

echo "### Done: $before -> $after"
