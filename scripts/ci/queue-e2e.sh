#!/usr/bin/env bash
# Uses synthetic records, isolated containers and loopback-only HTTP servers.
set -euo pipefail
cd "$(dirname "$0")/../.."
root=$PWD
python=${QUEUE_PYTHON:-"$root/backend/.venv/bin/python"}
web_port=${QUEUE_WEB_PORT:-3931}
api_port=${QUEUE_API_PORT:-48802}
idp_port=${QUEUE_IDP_PORT:-46092}
pg_port=${QUEUE_PG_PORT:-56429}
origin="http://localhost:$web_port"
authority="http://localhost:$idp_port/realms/franquiliza"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/fq-queue-e2e.XXXXXX")
suffix=${scratch##*.}
postgres="fq-queue-pg-$suffix"
keycloak="fq-queue-idp-$suffix"
db=franquiliza_queue_e2e_test
password=local-queue-e2e
owner_dsn="postgresql+psycopg://postgres:$password@127.0.0.1:$pg_port/$db"
app_dsn="postgresql+psycopg://franquiliza_app:$password@127.0.0.1:$pg_port/$db"
api_pid=""
web_pid=""

cleanup() {
  status=$?
  if [[ -n "$web_pid" ]]; then kill "$web_pid" 2>/dev/null || true; fi
  if [[ -n "$api_pid" ]]; then kill "$api_pid" 2>/dev/null || true; fi
  if (( status != 0 )); then
    tail -n 30 "$scratch"/{api,web}.log >&2 2>/dev/null || true
    docker logs --tail 20 "$keycloak" >&2 2>/dev/null || true
  fi
  docker stop "$keycloak" "$postgres" >/dev/null 2>&1 || true
  rm -rf -- "$scratch"
}
trap cleanup EXIT

ready() {
  for ((attempt=0; attempt<120; attempt++)); do
    if "$@" >/dev/null 2>&1; then return; fi
    sleep 1
  done
  echo "The disposable test service did not start." >&2
  return 1
}

"$python" scripts/ci/queue-e2e-fixture.py realm "$scratch/realm.json" "$origin"
docker run --rm -d --name "$postgres" -p "127.0.0.1:$pg_port:5432" \
  -e "POSTGRES_PASSWORD=$password" -e "POSTGRES_DB=$db" postgres:17-alpine >/dev/null
docker run --rm -d --name "$keycloak" -p "127.0.0.1:$idp_port:8080" \
  -e "KC_HOSTNAME=http://localhost:$idp_port" \
  -v "$scratch/realm.json:/opt/keycloak/data/import/franquiliza-realm.json:ro" \
  quay.io/keycloak/keycloak:26.2 start-dev --import-realm >/dev/null
ready docker exec "$postgres" pg_isready -h 127.0.0.1 -U postgres -d "$db"

cd "$root/backend"
DATABASE_URL="$owner_dsn" POSTGRES_PASSWORD="$password" APP_DATABASE_PASSWORD="$password" \
  "$python" -m app.migrate
DATABASE_URL="$owner_dsn" PYTHONPATH=. "$python" "$root/scripts/ci/queue-e2e-fixture.py" seed
DATABASE_URL="$app_dsn" ALLOW_DEMO_AUTH=false OIDC_AUDIENCE=franquiliza-api \
  OIDC_ISSUER="$authority" OIDC_JWKS_URL="$authority/protocol/openid-connect/certs" \
  "$python" -m uvicorn app.main:app --host 127.0.0.1 --port "$api_port" >"$scratch/api.log" 2>&1 &
api_pid=$!

cd "$root/frontend"
export API_URL="http://127.0.0.1:$api_port"
export NEXT_PUBLIC_OIDC_AUTHORITY="$authority"
export NEXT_PUBLIC_DEMO_TOKEN=""
npm run build
cp -R .next/static .next/standalone/.next/
PORT="$web_port" HOSTNAME=127.0.0.1 node .next/standalone/server.js >"$scratch/web.log" 2>&1 &
web_pid=$!
ready curl --fail --silent --max-time 2 "$authority/.well-known/openid-configuration"
ready curl --fail --silent --max-time 2 "$API_URL/health"
ready curl --fail --silent --max-time 2 "$origin/lista-da-vez/queue-e2e"
QUEUE_TEST_URL="$origin" npm run test:queue
