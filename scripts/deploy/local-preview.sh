#!/usr/bin/env bash
# Trusted main-branch control code only; this runner uses the preview account.
set -euo pipefail
umask 077
# shellcheck source=scripts/deploy/runtime.sh
source "$(dirname "$0")/runtime.sh"
: "${DEPLOY_SCOPE:?}" "${BACKEND_IMAGE:?}" "${WEB_IMAGE:?}" "${APP_HOST:?}" "${AUTH_HOST:?}" "${RELEASE_SHA:?}" "${RELEASE_GENERATION:?}" "${RUN_KEY:?}" "${GITHUB_OUTPUT:?}"
[[ "$DEPLOY_SCOPE" =~ ^pr-[1-9][0-9]{0,7}$ && "$RELEASE_GENERATION" =~ ^[1-9][0-9]*$ && "$RUN_KEY" =~ ^[0-9]+-[1-9][0-9]*$ ]] || exit 2
attempt=${RUN_KEY##*-}
(( attempt < 1000 )) || exit 2
generation=$(( RELEASE_GENERATION * 1000 + attempt ))
source_root=$(cd "$(dirname "$0")/../.." && pwd)
log=$(mktemp)
trap 'rm -f "$log"' EXIT
bash "$source_root/scripts/deploy/activate.sh" "$DEPLOY_SCOPE" "$BACKEND_IMAGE" "$WEB_IMAGE" "$APP_HOST" "$AUTH_HOST" "$RELEASE_SHA" "$generation" | tee "$log"
expires_at=$(sed -n 's/^FQ_PREVIEW_EXPIRES_AT=\([0-9][0-9]*\)$/\1/p' "$log" | tail -1)
[[ "$expires_at" =~ ^[1-9][0-9]*$ ]] || { echo 'Host did not confirm preview expiry' >&2; exit 1; }
printf 'expires_at=%s\n' "$expires_at" >> "$GITHUB_OUTPUT"
