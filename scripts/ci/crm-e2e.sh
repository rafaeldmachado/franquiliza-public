#!/usr/bin/env bash
# Runs the signed-in CRM against disposable PostgreSQL and Keycloak.
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
python=${CRM_PYTHON:-"$root/backend/.venv/bin/python"}
web_port=${CRM_WEB_PORT:-3954}
api_port=${CRM_API_PORT:-48854}
idp_port=${CRM_IDP_PORT:-46154}
origin="http://localhost:$web_port"
authority="http://localhost:$idp_port/realms/franquiliza"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/fq-crm-e2e.XXXXXX")
suffix=${scratch##*.}
postgres="fq-crm-db-$suffix"
keycloak="fq-crm-auth-$suffix"
db=franquiliza_crm_browser_test
password=crm-fixture-only
api_pid=""
web_pid=""

cleanup() {
  status=$?
  if [[ -n "$web_pid" ]]; then kill "$web_pid" 2>/dev/null || true; fi
  if [[ -n "$api_pid" ]]; then kill "$api_pid" 2>/dev/null || true; fi
  if (( status != 0 )); then
    tail -n 40 "$scratch"/{api,web}.log >&2 2>/dev/null || true
    docker logs --tail 15 "$keycloak" >&2 2>/dev/null || true
  fi
  docker stop "$keycloak" "$postgres" >/dev/null 2>&1 || true
  rm -rf -- "$scratch"
}
trap cleanup EXIT

ready() {
  for ((attempt=0; attempt<90; attempt++)); do
    if "$@" >/dev/null 2>&1; then return; fi
    sleep 1
  done
  echo "The disposable CRM test service did not start." >&2
  return 1
}

fixture="$root/scripts/ci/crm-e2e-fixture.py"
"$python" "$fixture" realm "$scratch/realm.json" "$origin"
docker run --rm -d --name "$postgres" -p "127.0.0.1::5432" \
  -e "POSTGRES_PASSWORD=$password" -e "POSTGRES_DB=$db" postgres:17-alpine >/dev/null
docker run --rm -d --name "$keycloak" -p "127.0.0.1:$idp_port:8080" \
  -e "KC_HOSTNAME=http://localhost:$idp_port" \
  -v "$scratch/realm.json:/opt/keycloak/data/import/franquiliza-realm.json:ro" \
  quay.io/keycloak/keycloak:26.2 start-dev --import-realm >/dev/null
ready docker exec "$postgres" pg_isready -U postgres -d "$db"
pg_address=$(docker port "$postgres" 5432/tcp)
owner_dsn="postgresql+psycopg://postgres:$password@$pg_address/$db"
app_dsn="postgresql+psycopg://franquiliza_app:$password@$pg_address/$db"
export CREDENTIAL_KEY BDC_IDENTITY_KEY
CREDENTIAL_KEY=$("$python" -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')
BDC_IDENTITY_KEY=synthetic-crm-browser-identity-key-only
(
  cd "$root/backend"
  DATABASE_URL="$owner_dsn" POSTGRES_PASSWORD="$password" APP_DATABASE_PASSWORD="$password" "$python" -m app.migrate
)
DATABASE_URL="$owner_dsn" "$python" "$fixture" seed
DATABASE_URL="$app_dsn" ALLOW_DEMO_AUTH=false OIDC_AUDIENCE=franquiliza-api \
  OIDC_ISSUER="$authority" OIDC_JWKS_URL="$authority/protocol/openid-connect/certs" \
  CRM_API_PORT="$api_port" CRM_LLM_MODEL=synthetic CRM_LLM_API_KEY=synthetic \
  CRM_META_APP_ID=synthetic CRM_META_APP_SECRET=synthetic CRM_META_CONFIG_ID=synthetic \
  CRM_META_GRAPH_VERSION=v27.0 CRM_META_VERIFY_TOKEN=synthetic \
  "$python" "$fixture" api >"$scratch/api.log" 2>&1 &
api_pid=$!

cd "$root/frontend"
export API_URL="http://127.0.0.1:$api_port"
export NEXT_PUBLIC_OIDC_AUTHORITY="$authority"
export NEXT_PUBLIC_DEMO_TOKEN=""
npm run build
cp -R .next/static .next/standalone/.next/
cp -R public .next/standalone/
PORT="$web_port" HOSTNAME=127.0.0.1 node .next/standalone/server.js >"$scratch/web.log" 2>&1 &
web_pid=$!
ready curl --fail --silent --max-time 2 "$authority/.well-known/openid-configuration"
ready curl --fail --silent --max-time 2 "$API_URL/health"
ready curl --fail --silent --max-time 2 "$origin/crm"
CRM_TEST_URL="$origin" npx playwright test --config playwright.crm.config.ts
