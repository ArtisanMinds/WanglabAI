#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
development_root="${LIBRARY_DEVELOPMENT_ROOT:-/home/SATA/WanglabAI/library-development}"
set -a
source "${development_root}/.env"
set +a
export CUDA_VISIBLE_DEVICES=0
export HF_HOME="${development_root}/cache/huggingface"
cd "${repo_root}"
exec "${LIBRARY_STRUCTURE_PYTHON:-${development_root}/runtime/bin/python}" \
  backend/open_webui/utils/library/structure_runtime.py serve \
  --models-root "${development_root}/data/library/models/doclayout-yolo" \
  --host "${LIBRARY_STRUCTURE_HOST:-172.17.0.1}" --port 5177 --idle-seconds 60
