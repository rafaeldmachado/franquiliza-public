#!/usr/bin/env bash
# NET_ADMIN is granted only inside a disposable container's own network namespace.
set -euo pipefail
source_root=$(cd "$(dirname "$0")/../.." && pwd)
docker run --rm --user 0 --cap-add NET_ADMIN \
  -e DEBIAN_FRONTEND=noninteractive -e FQ_FIREWALL_TEST=isolated-container \
  -v "$source_root/infra/deploy/preview-firewall.nft:/policy.nft:ro" \
  -v "$source_root/scripts/deploy/apply-preview-firewall.sh:/apply.sh:ro" \
  -v "$source_root/scripts/ci/firewall-smoke.py:/test.py:ro" \
  -v "$source_root/scripts/ci/public_https_probe.py:/public_https_probe.py:ro" \
  --entrypoint bash "${FQ_CI_BACKEND_IMAGE:-franquiliza-ci-backend}" -euc '
    apt-get update -qq
    apt-get install -y -qq nftables >/dev/null
    python /test.py
  '
