#!/usr/bin/env bash
set -euo pipefail
script_dir=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=scripts/deploy/runtime.sh
source "$script_dir/runtime.sh"
exec python3 "$script_dir/pull-release.py" "$@"
