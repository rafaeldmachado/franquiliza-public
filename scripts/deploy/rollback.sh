#!/usr/bin/env bash
# Explicit application rollback. Never rewinds database data/schema.
set -euo pipefail
# shellcheck source=scripts/deploy/runtime.sh
source "$(dirname "$0")/runtime.sh"
root=${FQ_DEPLOY_ROOT:-/srv/franquiliza}
scope=${1:?Pass production or pr-N}
[[ "$scope" == production || "$scope" =~ ^pr-[1-9][0-9]{0,7}$ ]] || exit 2
exec 9>"$root/.deployment.lock"
flock -w 1200 9
stack="$root/stacks/$scope"
[[ -L "$stack/previous" && -L "$stack/current" ]] || { echo 'No previous successful release' >&2; exit 1; }
previous=$(readlink -f "$stack/previous")
current=$(readlink -f "$stack/current")
docker compose -p "franquiliza-$scope" --env-file "$stack/.env" --env-file "$previous/release.env" -f "$previous/compose.yml" up -d --remove-orphans api analytics worker web keycloak
cp "$previous/site.caddy" "$root/edge/sites/$scope.caddy"
docker compose -p franquiliza-edge -f "$root/edge/compose.yml" exec -T caddy caddy reload --config /etc/caddy/Caddyfile
readarray -t params < <(python3 - "$previous/release.json" <<'PY'
import json,sys
r=json.load(open(sys.argv[1]));print('https://'+r['app_domain']);print('https://'+r['auth_domain']);print(r['sha'])
PY
)
python3 "$(dirname "$0")/smoke.py" --app "${params[0]}" --auth "${params[1]}" --sha "${params[2]}" --attempts 60
ln -sfn "$previous" "$stack/current"
ln -sfn "$current" "$stack/previous"
echo 'Previous application release restored; database unchanged'
