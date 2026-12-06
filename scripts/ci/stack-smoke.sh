#!/usr/bin/env bash
# Ephemeral local/CI runtime only. Never activates a hosted environment or publishes ports.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
project=franquiliza-pr-99999999
if [[ -n $(docker ps -aq --filter "label=com.docker.compose.project=$project") ]]; then echo 'Reserved CI stack already exists' >&2; exit 1; fi
root=$(mktemp -d)
created_network=false
release=''
compose() { docker compose -p "$project" --env-file "$root/stacks/pr-99999999/.env" --env-file "$release/release.env" -f "$release/compose.yml" "$@"; }
cleanup() {
  result=$?
  if [[ -n "$release" ]]; then
    if (( result != 0 )); then tail -n 40 /tmp/franquiliza-ci-backend-image.log /tmp/franquiliza-ci-web-image.log >&2 || true; compose logs --tail=80 api analytics keycloak >&2 || true; fi
    compose down --volumes --remove-orphans >/dev/null 2>&1 || true
  fi
  if [[ "$created_network" == true ]]; then docker network rm franquiliza-ci-edge >/dev/null 2>&1 || true; fi
  rm -rf -- "$root"
  exit "$result"
}
trap cleanup EXIT
if ! docker network inspect franquiliza-ci-edge >/dev/null 2>&1; then docker network create franquiliza-ci-edge >/dev/null;created_network=true;fi
sha=${GITHUB_SHA:-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa}
backend_image=${FQ_CI_BACKEND_IMAGE:-franquiliza-ci-backend}
web_image=${FQ_CI_WEB_IMAGE:-franquiliza-ci-web}
if [[ ${FQ_CI_PREBUILT_IMAGES:-false} == true ]]; then
  # Actions loads the cached builds into this runner; runtime checks still run.
  docker image inspect "$backend_image" "$web_image" >/dev/null
else
  docker build -t "$backend_image" backend > /tmp/franquiliza-ci-backend-image.log 2>&1
  docker build -t "$web_image" --build-arg RELEASE_SHA="$sha" --build-arg NEXT_PUBLIC_OIDC_AUTHORITY=https://auth.example.test/realms/franquiliza --build-arg NEXT_PUBLIC_DEMO_TOKEN= frontend > /tmp/franquiliza-ci-web-image.log 2>&1
fi
printf 'PREVIEW_OWNER_PASSWORD=ci-ephemeral-preview-password\n' > "$root/preview.defaults"
render_ci_release() {
  python3 scripts/deploy/render.py --root "$root" --source "$PWD" --scope pr-99999999 --app-domain app.example.test --auth-domain auth.example.test --backend "ghcr.io/test/backend@sha256:$(printf 'b%.0s' {1..64})" --web "ghcr.io/test/web@sha256:$(printf 'c%.0s' {1..64})" --sha "$sha" --generation "$1"
}
use_ci_network() {
  sed 's/^    name: franquiliza-edge$/    name: franquiliza-ci-edge/' "$release/compose.yml" > "$release/ci-compose.yml"
  mv "$release/ci-compose.yml" "$release/compose.yml"
}
release=$(render_ci_release 1)
use_ci_network
# The runtime structure is unchanged; only registry refs point at native CI-built images.
python3 - "$release/release.env" "$backend_image" "$web_image" <<'PYRELEASE'
from pathlib import Path
import re,sys
p=Path(sys.argv[1]);s=p.read_text()
s=re.sub(r'^BACKEND_IMAGE=.*$', lambda _: 'BACKEND_IMAGE='+sys.argv[2],s,flags=re.M)
s=re.sub(r'^WEB_IMAGE=.*$', lambda _: 'WEB_IMAGE='+sys.argv[3],s,flags=re.M)
p.write_text(s)
PYRELEASE
compose up -d --wait --wait-timeout 120 postgres
compose run --rm migrate
compose up -d analytics api worker web keycloak
compose exec -T api python - <<'PY'
import httpx,time
for i in range(120):
    try:
        ready=httpx.get('http://localhost:8000/api/v1/health',timeout=5)
        discovery=httpx.get('http://keycloak:8080/realms/franquiliza/.well-known/openid-configuration',timeout=5)
        ready.raise_for_status();discovery.raise_for_status()
        assert discovery.json()['issuer']=='https://auth.example.test/realms/franquiliza'
        assert httpx.get('http://localhost:8000/api/v1/me').status_code==401
        break
    except Exception:
        if i==119:raise
        time.sleep(3)
print('Production-mode services and OIDC discovery ready')
PY
seed_started=$SECONDS
bash scripts/deploy/seed-preview.sh "$root/stacks/pr-99999999" "$release" "$project" --smoke-fixture
printf 'CI timing: Smoke fixture and analytics warmup — %ss\n' "$(( SECONDS - seed_started ))"
# A second application release must retain the running identity service.
keycloak_before=$(compose ps -q keycloak)
previous_release=$release
release=$(render_ci_release 2)
use_ci_network
cp "$previous_release/release.env" "$release/release.env"
compose up -d --no-deps keycloak
[[ $(compose ps -q keycloak) == "$keycloak_before" ]] || { echo 'Application release recreated Keycloak' >&2; exit 1; }
echo 'Application release preserved the running Keycloak container'
# Password grant is enabled only in this disposable CI realm to obtain a real signed user JWT.
# The actual shipped client starts with the grant disabled; restore and assert that setting below.
# shellcheck disable=SC2016
compose exec -T keycloak bash -ec '/opt/keycloak/bin/kcadm.sh config credentials --config /tmp/ci-admin.config --server http://localhost:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null 2>&1'
client_id=$(compose exec -T keycloak /opt/keycloak/bin/kcadm.sh get clients --config /tmp/ci-admin.config -r franquiliza -q clientId=franquiliza-web --fields id,directAccessGrantsEnabled | python3 -c 'import json,sys; c=json.load(sys.stdin)[0];assert c["directAccessGrantsEnabled"] is False;print(c["id"])')
compose exec -T keycloak /opt/keycloak/bin/kcadm.sh update "clients/$client_id" --config /tmp/ci-admin.config -r franquiliza -s directAccessGrantsEnabled=true
compose exec -T api python - <<'PY'
import httpx,os
response=httpx.post('http://keycloak:8080/realms/franquiliza/protocol/openid-connect/token',data={'grant_type':'password','client_id':'franquiliza-web','username':'preview-owner','password':'ci-ephemeral-preview-password','scope':'openid profile email'},timeout=20)
response.raise_for_status()
headers={'Authorization':'Bearer '+response.json()['access_token']}
me=httpx.get('http://localhost:8000/api/v1/me',headers=headers,timeout=20)
me.raise_for_status()
assert me.json()['stores'][0]['id']=='preview-store'
assert me.json()['platform_admin'] is True
products=httpx.get('http://localhost:8000/api/v1/stores/preview-store/products',headers=headers)
assert products.status_code==200 and any(product['name']=='Produto de teste' for product in products.json())
catalog=httpx.get('http://localhost:8000/api/v1/stores/preview-store/bi/catalog',headers=headers)
catalog.raise_for_status()
source=next(item for item in catalog.json()['sources'] if item['status']=='fixture')
assert source['fixture']['start']=='2026-11-17' and source['fixture']['end']=='2026-11-18'
assert {'sales','cash','forecast'} <= {item['id'] for item in catalog.json()['topics']}
report=httpx.get('http://localhost:8000/api/v1/stores/preview-store/bi/sales',headers=headers,params={'start':source['fixture']['start'],'end':source['fixture']['end'],'connection_id':source['id']},timeout=30)
report.raise_for_status()
assert report.json()['meta']['connection_id']==source['id']
assert report.json()['meta']['fixture'] is True
assert next(item['value'] for item in report.json()['metrics'] if item['id']=='transactions')==1
assert httpx.get('http://localhost:8000/api/v1/health').json()['release']==os.environ['RELEASE_SHA']
head = httpx.head('http://localhost:8000/api/v1/health', timeout=5)
assert head.status_code == 200 and head.content == b''
storefront = httpx.post(
    'http://localhost:8000/api/v1/admin/tenants',
    headers=headers,
    json={
        'name': 'Negócio da vitrine de teste',
        'store_name': 'Vitrine de teste',
        'slug': 'vitrine-smoke',
        'owner_subject': me.json()['subject'],
        'owner_name': me.json()['name'],
    },
)
storefront.raise_for_status()
print('Real Keycloak JWT, issuer/audience validation and owner permissions verified')
PY
compose exec -T keycloak /opt/keycloak/bin/kcadm.sh update "clients/$client_id" --config /tmp/ci-admin.config -r franquiliza -s directAccessGrantsEnabled=false
compose exec -T keycloak /opt/keycloak/bin/kcadm.sh get "clients/$client_id" --config /tmp/ci-admin.config -r franquiliza --fields directAccessGrantsEnabled | python3 -c 'import json,sys;assert json.load(sys.stdin)["directAccessGrantsEnabled"] is False'
compose exec -T web node - "$sha" <<'JS'
const assert = require("node:assert/strict");
(async () => {
  const origin = "http://localhost:3000";
  const home = await fetch(origin);
  assert.equal(home.status, 200);
  assert.equal(home.headers.get("X-Franquiliza-Release"), process.argv[2]);
  const marker = 'data-fq-storefront-ready="true"';
  const catalog = await fetch(origin + "/lojas/vitrine-smoke");
  assert.equal(catalog.status, 200);
  assert.ok((await catalog.text()).includes(marker));
  const staleStock = await fetch(origin + "/lojas/loja-teste");
  const stalePage = await staleStock.text();
  assert.ok(stalePage.includes("Loja indisponível"));
  assert.ok(!stalePage.includes(marker));
  console.log("Frontend image release and storefront monitor marker verified");
})().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
JS
echo 'Ephemeral deployment runtime passed'
