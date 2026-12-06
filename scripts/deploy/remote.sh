#!/usr/bin/env bash
# GitHub runner -> preview host only; production pulls without a CI SSH key.
# Remote arguments are validated tokens; client-side interpolation is intentional.
# shellcheck disable=SC2029
set -euo pipefail
umask 077
: "${SSH_HOST:?}" "${SSH_USER:?}" "${SSH_PRIVATE_KEY:?}" "${SSH_KNOWN_HOSTS:?}" "${DEPLOY_SCOPE:?}" "${RUN_KEY:?}"
[[ "$RUN_KEY" =~ ^[0-9]+-[0-9]+$ && "$SSH_USER" =~ ^[a-z_][a-z0-9_-]*$ && "$SSH_HOST" =~ ^[a-zA-Z0-9.-]+$ ]] || exit 2
[[ "$DEPLOY_SCOPE" =~ ^pr-[1-9][0-9]{0,7}$ ]] || exit 2
mkdir -p "$HOME/.ssh"
printf '%s\n' "$SSH_PRIVATE_KEY" > "$HOME/.ssh/franquiliza"
printf '%s\n' "$SSH_KNOWN_HOSTS" > "$HOME/.ssh/known_hosts"
chmod 600 "$HOME/.ssh/franquiliza" "$HOME/.ssh/known_hosts"
ssh_options=(-i "$HOME/.ssh/franquiliza" -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=10)
deployment_log=$(mktemp)
trap 'rm -f "$HOME/.ssh/franquiliza" "$deployment_log"' EXIT
remote="$SSH_USER@$SSH_HOST"
incoming="/srv/franquiliza/incoming/$RUN_KEY"
ssh "${ssh_options[@]}" "$remote" "mkdir -p '$incoming'"
tar -czf /tmp/franquiliza-deployment.tar.gz infra/deploy infra/realm.json scripts/deploy
scp "${ssh_options[@]}" /tmp/franquiliza-deployment.tar.gz "$remote:$incoming/bundle.tar.gz"
ssh "${ssh_options[@]}" "$remote" "tar --no-same-owner --no-same-permissions -xzf '$incoming/bundle.tar.gz' -C '$incoming'"
if [[ ${DEPLOY_ACTION:-deploy} == cleanup ]]; then
  printf -v command '%q ' bash "$incoming/scripts/deploy/cleanup-preview.sh" "$DEPLOY_SCOPE"
else
  : "${BACKEND_IMAGE:?}" "${WEB_IMAGE:?}" "${APP_HOST:?}" "${AUTH_HOST:?}" "${RELEASE_SHA:?}" "${RELEASE_GENERATION:?}"
  [[ "$RELEASE_GENERATION" =~ ^[1-9][0-9]*$ ]] || exit 2
  attempt=${RUN_KEY##*-}
  (( attempt < 1000 )) || exit 2
  # Separate release directories for workflow retries without allowing an old run to overtake a newer one.
  RELEASE_GENERATION=$(( RELEASE_GENERATION * 1000 + attempt ))
  printf -v command '%q ' bash "$incoming/scripts/deploy/activate.sh" "$DEPLOY_SCOPE" "$BACKEND_IMAGE" "$WEB_IMAGE" "$APP_HOST" "$AUTH_HOST" "$RELEASE_SHA" "$RELEASE_GENERATION"
fi
ssh "${ssh_options[@]}" "$remote" "$command" | tee "$deployment_log"
if [[ ${DEPLOY_ACTION:-deploy} != cleanup ]]; then
  expires_at=$(sed -n 's/^FQ_PREVIEW_EXPIRES_AT=\([0-9][0-9]*\)$/\1/p' "$deployment_log" | tail -1)
  [[ "$expires_at" =~ ^[1-9][0-9]*$ ]] || { echo 'Host did not confirm preview expiry' >&2; exit 1; }
  printf 'expires_at=%s\n' "$expires_at" >> "${GITHUB_OUTPUT:?}"
fi
ssh "${ssh_options[@]}" "$remote" "rm -rf -- '$incoming'"
