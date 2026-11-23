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
mv -- "$temporary" "$backup_path"
if [ "${1-}" = --print-path ]; then
    printf '%s\n' "$backup_path"
    exit 0
fi
echo "Database backup saved: $backup_path"
echo "Also back up .env securely; ENCRYPTION_KEY is required to decrypt provider credentials."
