#!/usr/bin/env bash
# BACKUP_RECIPIENT is an age public key. Keep its private key off the server.
set -euo pipefail
: "${BACKUP_RECIPIENT:?Set an age recipient public key}"
: "${BACKUP_BUCKET:?Set an s3:// bucket configured in AWS CLI}"
command -v age >/dev/null
command -v aws >/dev/null
backup_tmp=$(mktemp -d)
trap 'rm -rf "$backup_tmp"' EXIT
chmod 700 "$backup_tmp"
docker compose exec -T postgres pg_dump -U franquiliza -Fc franquiliza | age -r "$BACKUP_RECIPIENT" > "$backup_tmp/database.age"
aws s3 cp "$backup_tmp/database.age" "$BACKUP_BUCKET/$(date -u +%Y-%m-%dT%H-%M-%SZ).dump.age" --only-show-errors
