#!/usr/bin/env bash
# Run from the deployed release under a timer or external monitor.
set -euo pipefail
cd "$(dirname "$0")/.."

mount=${SF_BACKUP_MOUNT:?Set SF_BACKUP_MOUNT to the mounted off-host backup directory}
max_age=${SF_MAX_BACKUP_AGE_MINUTES:-1500}
if [[ ! "$max_age" =~ ^[1-9][0-9]*$ ]]; then
    echo 'SF_MAX_BACKUP_AGE_MINUTES must be a positive integer' >&2
    exit 2
fi

failed=0
if [[ "$mount" != /* ]] || ! mountpoint -q -- "$mount"; then
    echo 'The off-host backup mount is unavailable' >&2
    failed=1
elif ! latest=$(find "$mount" -maxdepth 1 -name 'finance-*.dump.tar.gpg' -type f -size +0c -mmin "-$max_age" -print -quit) \
        || [[ -z "$latest" ]]; then
    echo "No encrypted backup completed in the last $max_age minutes" >&2
    failed=1
fi

if ! workers=$(docker compose ps -q worker) || [[ -z "$workers" ]]; then
    echo 'The worker service is unavailable' >&2
    failed=1
else
    while IFS= read -r worker; do
        if ! health=$(docker inspect --format '{{.State.Health.Status}}' "$worker") || [[ "$health" != healthy ]]; then
            echo 'A worker container is not healthy' >&2
            failed=1
        fi
    done <<< "$workers"
fi

if (( failed == 0 )); then printf 'Recent encrypted backup and healthy worker verified.\n'; fi
exit "$failed"
