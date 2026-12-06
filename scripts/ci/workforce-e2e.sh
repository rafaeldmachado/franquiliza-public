#!/usr/bin/env bash
# Run a production frontend against a disposable loopback-only API, database and identity provider.
set -euo pipefail
cd "$(dirname "$0")/../.."
python=${WORKFORCE_PYTHON:-python3}
"$python" - <<'PY'
from socket import SO_REUSEADDR, SOL_SOCKET, socket

for port in (4310, 4311, 4312):
    with socket() as sock:
        sock.setsockopt(SOL_SOCKET, SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            sock.listen()
        except OSError as error:
            raise SystemExit(f"Workforce test port {port} is unavailable: {error}") from error
PY
run_dir=$(mktemp -d "${TMPDIR:-/tmp}/fq-workforce.XXXXXXXX")
namespace="fq-workforce-${run_dir##*.}"
postgres="$namespace-db"
keycloak="$namespace-auth"
api_pid=''
web_pid=''
cleanup() {
  local result=$?
  trap - EXIT
  for pid in "$web_pid" "$api_pid"; do
    if [[ -n "$pid" ]]; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
  if (( result != 0 )); then
    for log in "$run_dir/api.log" "$run_dir/web.log"; do
      if [[ -f "$log" ]]; then tail -n 60 "$log" >&2; fi
    done
    docker logs --tail 25 "$keycloak" >&2 2>/dev/null || true
    docker logs --tail 25 "$postgres" >&2 2>/dev/null || true
  fi
  docker rm -f -v "$keycloak" "$postgres" >/dev/null 2>&1 || true
  rm -rf -- "$run_dir"
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

export WORKFORCE_TEST_URL=http://127.0.0.1:4310
export API_URL=http://127.0.0.1:4311
export OIDC_ISSUER=http://127.0.0.1:4312/realms/franquiliza
export OIDC_JWKS_URL="$OIDC_ISSUER/protocol/openid-connect/certs"
export OIDC_AUDIENCE=franquiliza-api NEXT_PUBLIC_OIDC_AUTHORITY="$OIDC_ISSUER"
export POSTGRES_PASSWORD=workforce-test-only APP_DATABASE_PASSWORD=workforce-test-only
export ALLOW_DEMO_AUTH=false NEXT_PUBLIC_DEMO_TOKEN='' NEXT_TELEMETRY_DISABLED=1
export INTERNAL_API_KEY=workforce-test-only
export STOREFRONT_ANALYTICS_STORES=vitrine-atividade-e2e,consulta-atividade-e2e
export STOREFRONT_ANALYTICS_KEY=synthetic-workforce-storefront-proof-key
CREDENTIAL_KEY="$(openssl rand -base64 32 | tr '/+' '_-')"
export CREDENTIAL_KEY
export STOREFRONT_ANALYTICS_ORIGIN="$WORKFORCE_TEST_URL"
export STOREFRONT_IPSTACK_KEY='' STOREFRONT_POSTHOG_ENABLED=false STOREFRONT_POSTHOG_KEY=''
mkdir "$run_dir/import"
"$python" scripts/ci/workforce-fixture.py realm "$WORKFORCE_TEST_URL" > "$run_dir/import/franquiliza-realm.json"
chmod 755 "$run_dir/import"
chmod 644 "$run_dir/import/franquiliza-realm.json"
docker run -d --name "$postgres" -p 127.0.0.1::5432 \
  -e POSTGRES_USER=franquiliza -e POSTGRES_PASSWORD \
  -e POSTGRES_DB=franquiliza_workforce_test postgres:17-alpine >/dev/null
docker create --name "$keycloak" -p 127.0.0.1:4312:8080 \
  quay.io/keycloak/keycloak:26.2 start-dev --import-realm >/dev/null
docker cp "$run_dir/import" "$keycloak:/opt/keycloak/data/"
docker start "$keycloak" >/dev/null
for _ in {1..60}; do
  if docker exec "$postgres" pg_isready -h 127.0.0.1 -U franquiliza >/dev/null 2>&1; then break; fi
  sleep 1
done
pg_address=$(docker port "$postgres" 5432/tcp)
export DATABASE_URL="postgresql+psycopg://franquiliza:workforce-test-only@$pg_address/franquiliza_workforce_test"
PYTHONPATH=backend "$python" -m app.migrate
PYTHONPATH=backend "$python" scripts/ci/workforce-fixture.py seed
export DATABASE_URL="postgresql+psycopg://franquiliza_app:workforce-test-only@$pg_address/franquiliza_workforce_test"
(
  cd backend
  exec "$python" -m uvicorn app.main:app --host 127.0.0.1 --port 4311
) > "$run_dir/api.log" 2>&1 &
api_pid=$!

npm --prefix frontend run build
cp -R frontend/.next/static frontend/.next/standalone/.next/
if [[ -d frontend/public ]]; then cp -R frontend/public frontend/.next/standalone/; fi
HOSTNAME=127.0.0.1 PORT=4310 node frontend/.next/standalone/server.js > "$run_dir/web.log" 2>&1 &
web_pid=$!
wait_for_http() {
  local url=$1
  for _ in {1..90}; do
    if curl --noproxy '*' -fsS --max-time 2 "$url" >/dev/null 2>&1; then return; fi
    sleep 1
  done
  echo "Workforce stack did not become ready at $url" >&2
  return 1
}
wait_for_http "$OIDC_ISSUER/.well-known/openid-configuration"
# The health endpoint also probes DuckDB, which attendance does not use.
wait_for_http "$WORKFORCE_TEST_URL/api/v1/openapi.json"
(
  cd frontend
  npm exec -- playwright test --config playwright.workforce.config.ts --output test-results/workforce "$@"
)
