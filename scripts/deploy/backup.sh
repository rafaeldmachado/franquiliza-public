#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/deploy/runtime.sh
source "$(dirname "$0")/runtime.sh"
: "${BACKUP_RECIPIENT:?Set the age public recipient}"
: "${BACKUP_BUCKET:?Set the s3:// backup destination}"
root=${FQ_DEPLOY_ROOT:-/srv/franquiliza}
scope=${1:-production}
[[ "$scope" == production || "$scope" =~ ^pr-[1-9][0-9]{0,7}$ ]] || exit 2
release=$(readlink -f "$root/stacks/$scope/current")
command -v age >/dev/null
command -v aws >/dev/null
aws_options=()
[[ -z ${BACKUP_ENDPOINT_URL:-} ]] || aws_options+=(--endpoint-url "$BACKUP_ENDPOINT_URL")
docker compose -p "franquiliza-$scope" --env-file "$root/stacks/$scope/.env" --env-file "$release/release.env" -f "$release/compose.yml" exec -T postgres pg_dump -U franquiliza -Fc franquiliza | age -r "$BACKUP_RECIPIENT" | aws "${aws_options[@]}" s3 cp - "$BACKUP_BUCKET/$scope/$(date -u +%Y-%m-%dT%H-%M-%SZ).dump.age" --only-show-errors
