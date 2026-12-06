#!/usr/bin/env bash
# Source this before selecting deployment paths or a Docker socket.
# Rootless accounts have a private profile; legacy dedicated hosts keep defaults.
profile="${HOME:?}/.config/franquiliza/runtime.env"
if [[ -z ${FQ_DEPLOY_ROOT:-} && -f "$profile" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$profile"
  set +a
fi
