#!/usr/bin/env bash
# Run from a deployed release using an off-host mount and an imported public key.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."

mount=${SF_BACKUP_MOUNT:?Set SF_BACKUP_MOUNT to the mounted off-host backup directory}
recipient=${SF_BACKUP_RECIPIENT:?Set SF_BACKUP_RECIPIENT to the GPG public key fingerprint}
if [[ "$mount" != /* ]] || ! mountpoint -q -- "$mount"; then
    echo 'The off-host backup mount is unavailable' >&2
    exit 1
fi
if [[ ! "$recipient" =~ ^([A-Fa-f0-9]{40}|[A-Fa-f0-9]{64})$ ]]; then
    echo 'Use the full GPG recipient fingerprint' >&2
    exit 2
fi
gpg --batch --list-keys "$recipient" > /dev/null

dump=$(sh scripts/backup.sh --print-path)
staging=$(mktemp -d)
temporary=''
trap 'rm -rf -- "$staging"; if [[ -n "$temporary" ]]; then rm -f -- "$temporary"; fi' EXIT
trap 'exit 1' HUP INT TERM
ln -s -- "$PWD/$dump" "$staging/database.dump"
ln -s -- "$PWD/.env" "$staging/deployment.env"
temporary=$(mktemp "$mount/.smart-finance.XXXXXX")
target="$mount/${dump##*/}.tar.gpg"
tar --dereference -C "$staging" -cf - database.dump deployment.env |
    gpg --batch --yes --trust-model always --recipient "$recipient" --output "$temporary" --encrypt
test -s "$temporary"
mv -- "$temporary" "$target"
printf 'Encrypted off-host backup saved: %s\n' "$target"
