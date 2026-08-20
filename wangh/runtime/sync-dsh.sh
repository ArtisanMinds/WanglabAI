#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
SYNCER="$ROOT/wangh/deploy/sync-wangh-upstreams.py"

[[ -f "$SYNCER" ]] || {
  echo "missing Wanglab upstream synchronizer: $SYNCER" >&2
  exit 1
}

# Keep the historical entry point while routing all source updates through the
# manifest-driven DSH/Terminals/Open Terminal synchronizer.
if [[ "${1:-}" == "--check" ]]; then
  shift
  exec python3 "$SYNCER" check "$@"
fi
if [[ "${1:-}" == "--dry-run" ]]; then
  shift
  exec python3 "$SYNCER" dry-run "$@"
fi
if [[ "${1:-}" == "--record" ]]; then
  shift
  exec python3 "$SYNCER" record --source dsh --yes "$@"
fi
if [[ "${1:-}" == "--update" ]]; then
  shift
  exec python3 "$SYNCER" update --source dsh --yes "$@"
fi
if [[ $# -eq 0 ]]; then
  exec python3 "$SYNCER" check
fi
if [[ "$1" == -* ]]; then
  exec python3 "$SYNCER" "$@"
fi

# A positional ref is retained for callers of the old DSH-only helper, but it
# is now a preview. Applying an upstream update requires the explicit
# ``--update`` flag above so a stale automation job cannot mutate the source.
exec python3 "$SYNCER" dry-run --source dsh --ref "$1"
