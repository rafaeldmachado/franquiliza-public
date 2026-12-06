#!/usr/bin/env bash
# Run browser → Next → FastAPI → PostgreSQL/Keycloak with disposable local services.
set -euo pipefail
cd "$(dirname "$0")/../.."
root="$PWD"
python_bin="${FQ_MEMBERS_PYTHON:-$root/backend/.venv/bin/python}"
state="$(mktemp -d)"
export FQ_MEMBERS_STATE="$state"
export FQ_MEMBERS_KEYCLOAK_PASSWORD=local-members-admin-password
export OIDC_MEMBERS_CLIENT_SECRET=local-members-service-secret
CREDENTIAL_KEY="$("$python_bin" -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export CREDENTIAL_KEY
export OIDC_ISSUER=http://127.0.0.1:58087/realms/franquiliza
export OIDC_ADMIN_BASE_URL=http://127.0.0.1:58087
export OIDC_JWKS_URL="$OIDC_ISSUER/protocol/openid-connect/certs"
export OIDC_AUDIENCE=franquiliza-api
export ALLOW_DEMO_AUTH=false NEXT_PUBLIC_DEMO_TOKEN='' NEXT_PUBLIC_OIDC_AUTHORITY="$OIDC_ISSUER"
export POSTGRES_PASSWORD=local-members-test APP_DATABASE_PASSWORD=local-members-app-test
pg_port="${FQ_MEMBERS_PG_PORT:-55487}"
export DATABASE_URL="postgresql+psycopg://fq_test:local-members-test@127.0.0.1:$pg_port/franquiliza_members_test"
export PYTHONPATH="$root/backend"
docker_cli=(docker)
if [[ -n "${FQ_MEMBERS_DOCKER_CONTEXT:-}" ]]; then
  docker_cli+=(--context "$FQ_MEMBERS_DOCKER_CONTEXT")
fi
containers=()
processes=()
network=""
cleanup() {
  local status=$?
  if [[ "$status" != 0 ]]; then
    for service in fixture api web; do
      if [[ -f "$state/$service.log" ]]; then tail -35 "$state/$service.log" >&2; fi
    done
  fi
  for pid in "${processes[@]+${processes[@]}}"; do kill "$pid" 2>/dev/null || true; done
  for id in "${containers[@]+${containers[@]}}"; do "${docker_cli[@]}" stop "$id" >/dev/null || true; done
  if [[ -n "$network" ]]; then "${docker_cli[@]}" network rm "$network" >/dev/null || true; fi
  rm -rf "$state"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

network="$("${docker_cli[@]}" network create "fq-members-e2e-$$")"
pg=$("${docker_cli[@]}" run --rm -d --network "$network" -p "127.0.0.1:$pg_port:5432" \
  -e POSTGRES_USER=fq_test -e POSTGRES_PASSWORD -e POSTGRES_DB=franquiliza_members_test postgres:17-alpine)
containers+=("$pg")
mail=$("${docker_cli[@]}" run --rm -d --network "$network" --network-alias fq-members-mail-test \
  -p 127.0.0.1:58026:8025 public.ecr.aws/supabase/mailpit:v1.22.3)
containers+=("$mail")
keycloak=$("${docker_cli[@]}" run --rm -d --network "$network" -p 127.0.0.1:58087:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=fqadmin -e KC_BOOTSTRAP_ADMIN_PASSWORD="$FQ_MEMBERS_KEYCLOAK_PASSWORD" \
  quay.io/keycloak/keycloak:26.2 start-dev --hostname=http://127.0.0.1:58087)
containers+=("$keycloak")

wait_for() {
  for _ in {1..120}; do
    if "$@" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  printf 'Timed out waiting for %s\n' "$*" >&2
  return 1
}
wait_for "${docker_cli[@]}" exec "$pg" pg_isready -U fq_test
wait_for curl -fsS http://127.0.0.1:58087/realms/master
(
  cd backend
  "$python_bin" -m app.migrate
)
"$python_bin" scripts/fixtures/members-e2e.py "$state" >"$state/fixture.log" 2>&1 &
processes+=("$!")
wait_for test -f "$state/ready"
DATABASE_URL="postgresql+psycopg://franquiliza_app:local-members-app-test@127.0.0.1:$pg_port/franquiliza_members_test" \
  "$python_bin" scripts/fixtures/members-e2e.py "$state" api >"$state/api.log" 2>&1 &
processes+=("$!")
wait_for curl -fsS http://127.0.0.1:58187/health
(
  cd frontend
  API_URL=http://127.0.0.1:58187 exec node node_modules/next/dist/bin/next dev --hostname 127.0.0.1 --port 53187
) >"$state/web.log" 2>&1 &
processes+=("$!")
wait_for curl -fsS http://127.0.0.1:53187
(cd frontend && node node_modules/@playwright/test/cli.js test --config playwright.members.config.ts "$@")
