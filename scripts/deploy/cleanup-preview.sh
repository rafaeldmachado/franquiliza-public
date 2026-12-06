#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/deploy/runtime.sh
source "$(dirname "$0")/runtime.sh"
scope=${1:?Pass pr-N}
[[ $# == 1 || ( $# == 2 && "$2" == --expired-only ) ]] || exit 2
[[ "$scope" =~ ^pr-[1-9][0-9]{0,7}$ ]] || { echo 'Refusing to clean up a non-preview scope' >&2; exit 2; }
root=${FQ_DEPLOY_ROOT:-/srv/franquiliza}
[[ -f "$root/.host-kind" && $(cat "$root/.host-kind") == preview ]] || exit 2
exec 9>"$root/.deployment.lock"
flock -w 1200 9
stack="$root/stacks/$scope"
[[ -d "$stack" ]] || exit 0
[[ -f "$stack/.preview" && $(cat "$stack/.preview") == "$scope" ]] || { echo 'Preview marker missing' >&2; exit 1; }
if [[ ${2:-} == --expired-only ]]; then
  # Recheck under the same lock as activation: an old timer cannot delete a renewed preview.
  if python3 "$root/tools/preview-expiry.py" check "$scope"; then
    :
  else
    result=$?
    [[ "$result" == 1 ]] && exit 0
    exit "$result"
  fi
fi
release=$(readlink -f "$stack/current" 2>/dev/null || true)
if [[ -z "$release" || ! -f "$release/compose.yml" ]]; then
  release=$(find "$stack/releases" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -1)
fi
[[ -n "$release" ]] || exit 0
docker compose -p "franquiliza-$scope" --env-file "$stack/.env" --env-file "$release/release.env" -f "$release/compose.yml" down --volumes --remove-orphans
rm -f "$root/edge/sites/$scope.caddy"
docker compose -p franquiliza-edge -f "$root/edge/compose.yml" exec -T caddy caddy reload --config /etc/caddy/Caddyfile
# The exact preview path was validated above; production paths never enter this command.
rm -rf -- "$stack" "$root/backups/$scope"
echo "Removed $scope and its disposable data"
