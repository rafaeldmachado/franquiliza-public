#!/usr/bin/env bash
# Single quotes defer password expansion until inside the container.
# shellcheck disable=SC2016
set -euo pipefail
stack=${1:?} release=${2:?} project=${3:?}
[[ "$project" =~ ^franquiliza-pr-[1-9][0-9]{0,7}$ && -f "$stack/.preview" ]] || exit 2
shift 3
if (( $# > 0 )); then
  [[ $# == 1 && $1 == --smoke-fixture && $project == franquiliza-pr-99999999 ]] || exit 2
fi
compose() { docker compose -p "$project" --env-file "$stack/.env" --env-file "$release/release.env" -f "$release/compose.yml" "$@"; }
# Admin and preview passwords remain in container environment, never shell arguments or logs on the host.
compose exec -T keycloak bash -ec '
  /opt/keycloak/bin/kcadm.sh config credentials --config /tmp/preview-admin.config --server http://localhost:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null 2>&1
'
trap 'compose exec -T keycloak rm -f /tmp/preview-admin.config >/dev/null 2>&1 || true' EXIT
get_user() { compose exec -T keycloak /opt/keycloak/bin/kcadm.sh get users --config /tmp/preview-admin.config -r franquiliza -q username=preview-owner --fields id,username; }
subject=$(get_user | python3 -c 'import json,sys; print(next((u["id"] for u in json.load(sys.stdin) if u["username"]=="preview-owner"),""))')
if [[ -z "$subject" ]]; then
  compose exec -T keycloak /opt/keycloak/bin/kcadm.sh create users --config /tmp/preview-admin.config -r franquiliza -s username=preview-owner -s enabled=true >/dev/null
  subject=$(get_user | python3 -c 'import json,sys; print(next(u["id"] for u in json.load(sys.stdin) if u["username"]=="preview-owner"))')
fi
compose exec -T keycloak /opt/keycloak/bin/kcadm.sh update "users/$subject" --config /tmp/preview-admin.config -r franquiliza -s firstName=Preview -s lastName=Owner -s email=preview@example.invalid -s emailVerified=true >/dev/null
compose exec -T keycloak bash -ec '
  /opt/keycloak/bin/kcadm.sh set-password --config /tmp/preview-admin.config -r franquiliza --username preview-owner --new-password "$PREVIEW_OWNER_PASSWORD" >/dev/null
  /opt/keycloak/bin/kcadm.sh add-roles --config /tmp/preview-admin.config -r franquiliza --uusername preview-owner --rolename platform-admin >/dev/null
'
compose run --rm -e "PREVIEW_OWNER_SUBJECT=$subject" migrate python -m app.preview_seed "$@"

# Publish the fixture in the existing analytics writer before exposing
# the preview. Do not spend a user's 15-second report budget building a cold file.
compose exec -T api python - <<'PYWARM'
import httpx, os
response = httpx.post(
    os.environ["ANALYTICS_URL"].rstrip("/") + "/refresh",
    params={"tenant_id": "preview", "store_id": "preview-store"},
    headers={"X-Internal-Key": os.environ["INTERNAL_API_KEY"]},
    timeout=httpx.Timeout(120, connect=2),
)
response.raise_for_status()
assert response.json()["status"] == "ready"
print("Preview analytics ready")
PYWARM
