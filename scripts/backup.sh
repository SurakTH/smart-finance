#!/bin/sh
set -eu
case "${1-}" in
    ''|--print-path) ;;
    *) echo 'Usage: sh scripts/backup.sh [--print-path]' >&2; exit 2;;
esac
umask 077
cd "$(dirname "$0")/.."
mkdir -p backups
timestamp=$(date -u +%Y%m%dT%H%M%SZ)
temporary=$(mktemp "backups/.finance-$timestamp.XXXXXX")
trap 'rm -f -- "$temporary"' EXIT
trap 'exit 1' HUP INT TERM
backup_path="backups/finance-$timestamp-${temporary##*.}.dump"
docker compose exec -T postgres pg_dump -U finance -d finance --format=custom > "$temporary"
test -s "$temporary"
docker compose exec -T postgres pg_restore --list < "$temporary" >/dev/null
mv -- "$temporary" "$backup_path"
retention_days="${BACKUP_RETENTION_DAYS:-14}"
case "$retention_days" in
    ''|*[!0-9]*) retention_days=14 ;;
esac
if [ "$retention_days" -gt 0 ]; then
    find backups -maxdepth 1 -name 'finance-*.dump' -type f -mtime "+$retention_days" ! -path "$backup_path" -delete 2>/dev/null || true
fi
if [ "${1-}" = --print-path ]; then
    printf '%s\n' "$backup_path"
    exit 0
fi
echo "Database backup saved: $backup_path"
echo "Also back up .env securely; ENCRYPTION_KEY is required to decrypt provider credentials."
