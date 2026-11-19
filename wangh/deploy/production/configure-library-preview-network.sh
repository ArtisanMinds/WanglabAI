#!/usr/bin/env bash
set -euo pipefail

# Keep campus HTTP replies out of the host's transparent proxy route.
# Only the Library preview bridge's TCP service port matches this rule.
preview_network_id="$(docker network inspect wanglabai-library-preview --format '{{.Id}}')"
preview_bridge="$(docker network inspect wanglabai-library-preview --format '{{index .Options "com.docker.network.bridge.name"}}')"
if [[ -z "$preview_bridge" ]]; then
  preview_bridge="br-${preview_network_id:0:12}"
fi

if ip -4 rule show | rg -F "to 10.0.0.0/8 iif $preview_bridge" | rg -q 'ipproto tcp sport 8080 lookup main'; then
  exit 0
fi

# Use the host's ip binary without installing tools or changing proxy settings.
docker run --rm --name wanglabai-library-route-fix --network host --cap-add NET_ADMIN \
  --mount type=bind,src=/usr,dst=/usr,readonly \
  --mount type=bind,src=/lib,dst=/lib,readonly \
  --mount type=bind,src=/lib64,dst=/lib64,readonly \
  --entrypoint /usr/sbin/ip ubuntu:22.04 \
  -4 rule add priority 8998 iif "$preview_bridge" to 10.0.0.0/8 \
  ipproto 6 sport 8080 lookup main
